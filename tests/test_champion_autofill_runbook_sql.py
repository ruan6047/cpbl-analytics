"""#469 Runbook〈首次安裝與回復程序〉的 SQL 區塊，在真 PostgreSQL 上逐字執行（規劃修訂 r3 §5「加」、C5）。

取 SQL 的方式：**直接從 ``docs/AI_RUNBOOK.md`` 該小節取出** ``-- runbook:<名>`` 開頭的 ```` ```sql ```` 區塊，
用 ``_run_block`` 照 psql 的方式逐句送進 psycopg（``:'變數'`` 代入字面值、``\\copy`` 改走 ``COPY … TO STDOUT``／
``FROM STDIN``、輸出照 ``psql -At`` 一列一行）。Runbook 的 SQL 一改，這裡跑的就是改過的 SQL；Runbook「通過」寫的
期望行若與 SQL 實際輸出不一致，``test_runbook_states_*`` 或 DB 測試會失敗。

共用基底不留提交：CI 主 DSN 是共用的 ``cpbl_ci_base``（xdist 複本 ``cpbl_ci_base_gwN``），所以區塊裡的
``BEGIN``／``COMMIT`` 改成 ``SAVEPOINT``／``RELEASE``，區塊內出錯就 ``ROLLBACK TO SAVEPOINT``（等同 psql
``ON_ERROR_STOP=1`` 中止時整筆交易回滾）；整支測試在一個外層交易內跑、結束 ROLLBACK（同
``tests/test_championship_autofill_db.py``）。因此**沒驗到**：步驟 1／5 的 ``REPEATABLE READ READ ONLY``
隔離等級與唯讀（savepoint 不能改隔離等級）、真正的 COMMIT 持久化（N4）、psql 本身與容器內 ``\\copy`` 路徑。

CI（``GITHUB_ACTIONS=true``）上主 DSN 不是資料基底就**失敗**而不是 skip：這支測試的價值就在 CI 上實跑。
"""

from __future__ import annotations

import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cpbl.ingest import championships as ch
from tests import test_season_close as real391
from tests.test_championship_autofill_db import _on_ci_base

RUNBOOK = Path(__file__).resolve().parents[1] / "docs" / "AI_RUNBOOK.md"
SECTION_HEAD = "#### 首次安裝與回復程序（#469 WP3"
NOW = datetime(2026, 11, 29, 3, 10, tzinfo=UTC)
REAL_MAJOR_2026 = real391.major(real391.major_games())
COPY_FILES = ("championships.copy", "championship_managers.copy", "championship_members.copy")

# 步驟 5「通過」逐字列出的兩行（種子值＝plan.md §10；入口常數取自程式，不另抄一份）。
EXPECTED_CHAMPION = ("champion|2026|AAA011|ACN011|AAA011|"
                     f"{ch.BOX_URL.format(year=2026, kind='C', sno=6)}|verified|1")
EXPECTED_MANAGER = (f"manager|2026|葉君璋|AAA011|{ch.TEAM_PAGE_URL.format(code='AAA011')}|verified|"
                    f"{ch.MANAGER_NOTE}|1")


# =========================================================================== 取區塊與執行器


def _section() -> str:
    text = RUNBOOK.read_text(encoding="utf-8")
    start = text.index(SECTION_HEAD)
    end = text.index("\n### ", start)
    return text[start:end]


_BLOCK_RE = re.compile(r"^(?P<indent>[ \t]*)```sql\n(?P<body>.*?)^(?P=indent)```[ \t]*$", re.M | re.S)


def runbook_blocks() -> dict[str, str]:
    blocks: dict[str, str] = {}
    for m in _BLOCK_RE.finditer(_section()):
        indent = m.group("indent")
        lines = [ln[len(indent):] if ln.startswith(indent) else ln for ln in m.group("body").splitlines()]
        head = re.fullmatch(r"-- runbook:(?P<name>[a-z0-9-]+)( .*)?", lines[0])
        assert head, f"SQL 區塊第一行必須是 `-- runbook:<名>`：{lines[0]!r}"
        assert head.group("name") not in blocks, f"重複的區塊 {head.group('name')}"
        blocks[head.group("name")] = "\n".join(lines) + "\n"
    return blocks


class RunbookSQLError(RuntimeError):
    pass


_VAR_RE = re.compile(r":'([A-Za-z_][A-Za-z0-9_]*)'")
_COPY_TO_RE = re.compile(r"\\copy \((?P<query>.+)\) TO '(?P<path>[^']+)'")
_COPY_FROM_RE = re.compile(r"\\copy (?P<table>[a-z_.]+) FROM '(?P<path>[^']+)'")


def _literal(value: str) -> str:
    assert "\\" not in value, value  # standard_conforming_strings：只需把單引號加倍
    return "'" + value.replace("'", "''") + "'"


def _run_block(cur, text: str, *, variables: dict[str, str] | None = None,
               files: dict[str, bytes] | None = None) -> list[str]:
    """照 ``psql -X -q -At -v ON_ERROR_STOP=1`` 的語意逐句執行一個 Runbook SQL 區塊，回傳輸出行。

    只支援 Runbook 區塊實際用到的寫法：純 SQL（以行尾 ``;`` 結束、``$$`` 內不切）、``:'變數'``、
    ``\\copy (查詢) TO '路徑'``／``\\copy 表 FROM '路徑'``；其他 ``\\`` 指令一律拒絕（區塊寫法超出這裡＝測試失敗）。"""
    variables = variables or {}
    files = files if files is not None else {}
    out: list[str] = []
    buf: list[str] = []
    in_tx = False

    def substitute(stmt: str) -> str:
        def rep(m: re.Match) -> str:
            if m.group(1) not in variables:
                raise RunbookSQLError(f"未提供 psql 變數 {m.group(1)}")
            return _literal(variables[m.group(1)])
        return _VAR_RE.sub(rep, stmt)

    try:
        for line in text.splitlines():
            stripped = line.strip()
            if not buf and (not stripped or stripped.startswith("--")):
                continue
            if not buf and stripped.startswith("\\"):
                if m := _COPY_TO_RE.fullmatch(stripped):
                    with cur.copy(f"COPY ({m.group('query')}) TO STDOUT") as cp:
                        files[m.group("path")] = b"".join(bytes(chunk) for chunk in cp)
                elif m := _COPY_FROM_RE.fullmatch(stripped):
                    if m.group("path") not in files:
                        raise RunbookSQLError(f"\\copy 來源不存在：{m.group('path')}")
                    with cur.copy(f"COPY {m.group('table')} FROM STDIN") as cp:
                        cp.write(files[m.group("path")])
                else:
                    raise RunbookSQLError(f"不支援的 psql 指令：{stripped}")
                continue
            buf.append(line)
            stmt = "\n".join(buf)
            if not stripped.endswith(";") or stmt.count("$$") % 2:
                continue
            buf = []
            head = stmt.split()[0].upper().rstrip(";")
            if head == "BEGIN":
                if in_tx:
                    raise RunbookSQLError("區塊內重複 BEGIN")
                cur.execute("SAVEPOINT runbook_block")
                in_tx = True
            elif head in {"COMMIT", "END"}:
                if not in_tx:
                    raise RunbookSQLError("COMMIT 前沒有 BEGIN")
                cur.execute("RELEASE SAVEPOINT runbook_block")
                in_tx = False
            else:
                cur.execute(substitute(stmt))
                if cur.description is not None:
                    out.extend("|".join("" if v is None else str(v) for v in row) for row in cur.fetchall())
        if buf:
            raise RunbookSQLError(f"區塊結尾有未結束的敘述：{buf!r}")
        if in_tx:
            raise RunbookSQLError("區塊結束時交易未 COMMIT")
    except BaseException:
        if in_tx:
            cur.execute("ROLLBACK TO SAVEPOINT runbook_block")
        raise
    return out


def _fill(text: str, **placeholders: str) -> str:
    for key, value in placeholders.items():
        text = text.replace(f"<{key}>", value)
    assert "<" not in re.sub(r"<>|<=|>=", "", "\n".join(
        ln for ln in text.splitlines() if not ln.lstrip().startswith("--"))), "區塊還有沒換掉的 <佔位>"
    return text


def _lines(out: list[str], kind: str) -> list[str]:
    return [ln for ln in out if ln.split("|", 1)[0] == kind]


def _counts(out: list[str]) -> dict[str, str]:
    return {ln.split("|")[1]: ln.split("|")[2] for ln in _lines(out, "count")}


# =========================================================================== 不需 DB：區塊與期望行


def test_runbook_has_exactly_the_three_sql_blocks():
    assert sorted(runbook_blocks()) == ["wp3-1", "wp3-5", "wp3-r2"]


def test_runbook_states_the_seed_lines_the_readback_produces():
    """步驟 5「通過」寫的期望行＝這裡斷言的行（DB 測試再證明 SQL 實際產出它們）：兩邊任一改動就失敗。"""
    section = _section()
    assert f"`{EXPECTED_CHAMPION}`" in section
    assert f"`{EXPECTED_MANAGER}`" in section
    # R2 刪總教練列用的 note 是入口常數本身（不是另抄一份）。
    assert f"note = '{ch.MANAGER_NOTE}'" in runbook_blocks()["wp3-r2"]


class _RecordingCur:
    """只記錄送出的敘述，用來在沒有 DB 時驗區塊能被執行器完整解析（不驗語意）。"""

    def __init__(self):
        self.sent: list[str] = []
        self.description = None

    def execute(self, stmt):
        self.sent.append(stmt)

    def copy(self, stmt):
        cur = self

        class _Copy:
            def __enter__(self):
                cur.sent.append(stmt)
                return self

            def __exit__(self, *exc):
                return False

            def __iter__(self):
                return iter([b""])

            def write(self, data):
                pass

        return _Copy()


def test_runbook_blocks_parse_into_supported_statements():
    blocks = runbook_blocks()
    files = {f"/tmp/cpbl469-r2-r2/{n}": b"" for n in COPY_FILES}
    variables = {"va": NOW.isoformat(), "base_championships": "1", "base_managers": "1", "base_members": "1"}
    for name, ph in (("wp3-1", {"ts": "t"}), ("wp3-5", {}), ("wp3-r2", {"ts2": "r2"})):
        cur = _RecordingCur()
        _run_block(cur, _fill(blocks[name], **ph), variables=variables, files=files)
        assert cur.sent[0] == "SAVEPOINT runbook_block" and cur.sent[-1 if name != "wp3-r2" else -2] == \
            "RELEASE SAVEPOINT runbook_block", (name, cur.sent)
        assert not any(_VAR_RE.search(s) for s in cur.sent), name


def test_runner_rejects_unsupported_psql_commands():
    with pytest.raises(RunbookSQLError):
        _run_block(_RecordingCur(), "\\gset\n")


# =========================================================================== CI PostgreSQL


@pytest.fixture()
def cur():
    if not _on_ci_base():
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI 上主 DSN 不是資料基底：Runbook SQL 測試必須在 CI 實跑")
        pytest.skip("主 DSN 不是 CI 資料基底：Runbook SQL 只在拋棄式基底上跑")
    import psycopg

    from cpbl.config import settings

    with psycopg.connect(settings.database_url, connect_timeout=5) as c:
        assert c.execute("SELECT current_database()").fetchone()[0].startswith("cpbl_ci_base")
        try:
            yield c.cursor()
        finally:
            c.rollback()


def _through_step5(cur):
    """步驟 1 備份 → 步驟 4（入口的同一交易：補列＋成員重建）→ 步驟 5 讀回。回傳 (步驟 1 輸出, files, 步驟 5 輸出)。"""
    cur.execute("SELECT count(*) FROM cpbl.championships WHERE year = 2026")
    if cur.fetchone()[0]:
        pytest.skip("基底已有 2026 冠軍列（重產基底後請改用尚無冠軍列的年份）")
    blocks = runbook_blocks()
    files: dict[str, bytes] = {}

    out1 = _run_block(cur, _fill(blocks["wp3-1"], ts="a"), files=files)
    assert "rows2026|0|0" in out1
    assert sorted(_counts(out1)) == ["championship_managers", "championship_members", "championships"]
    for name in COPY_FILES:  # 「wc -l＝count」：COPY 檔行數等於同一快照的 count
        assert files[f"/tmp/cpbl469-wp3-a/{name}"].count(b"\n") == int(_counts(out1)[name.removesuffix(".copy")])

    result = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})
    assert (result["action"], result["manager"]) == ("inserted", "inserted")
    # 2026 那列是 #469 首次執行（#476 之前的程式）寫的；現行程式改寫 HEAD_MANAGERS_*。回復程序要辨識的是
    # 歷史那一列，所以把來源與備註還原成當時的值再驗。
    cur.execute("UPDATE cpbl.championship_managers SET source_url = %s, note = %s WHERE year = 2026",
                (ch.TEAM_PAGE_URL.format(code="AAA011"), ch.MANAGER_NOTE))
    ch._rebuild_members(cur, REAL_MAJOR_2026)

    out5 = _run_block(cur, blocks["wp3-5"], variables={"va": result["verified_at"]})
    return out1, files, out5


def _r2_vars(out1: list[str], va: str, **override: str) -> dict[str, str]:
    counts = _counts(out1)
    return {"va": va, "base_championships": counts["championships"],
            "base_managers": counts["championship_managers"], "base_members": counts["championship_members"],
            **override}


def _stage_for_r2(files: dict[str, bytes], ts: str = "a", ts2: str = "r2") -> None:
    """R2 的 ``docker cp``：備份目錄原樣複製到容器內新目錄。"""
    for name in COPY_FILES:
        files[f"/tmp/cpbl469-r2-{ts2}/{name}"] = files[f"/tmp/cpbl469-wp3-{ts}/{name}"]


def _export(cur, files: dict[str, bytes], ts: str) -> tuple[list[str], dict[str, bytes]]:
    out = _run_block(cur, _fill(runbook_blocks()["wp3-1"], ts=ts), files=files)
    return out, {n: files[f"/tmp/cpbl469-wp3-{ts}/{n}"] for n in COPY_FILES}


def test_step5_readback_shows_the_seed_and_unchanged_history(cur):
    out1, _files, out5 = _through_step5(cur)

    assert _lines(out5, "champion") == [EXPECTED_CHAMPION]
    assert _lines(out5, "manager") == [EXPECTED_MANAGER]
    assert _lines(out5, "history") == _lines(out1, "history") and len(_lines(out1, "history")) == 2
    members = {int(ln.split("|")[1]): int(ln.split("|")[2]) for ln in _lines(out5, "members")}
    assert members.get(2026, 0) > 0
    # F2：結果不明時以讀回的 verified_at 當 va 再讀回一次，同樣要對得上本次寫入。
    va_lines = _lines(out5, "verified_at")
    assert va_lines == ["verified_at|championships|2026-11-29T03:10:00.000000+00:00",
                        "verified_at|championship_managers|2026-11-29T03:10:00.000000+00:00"]
    again = _run_block(cur, runbook_blocks()["wp3-5"], variables={"va": va_lines[0].split("|")[2]})
    assert _lines(again, "champion") == [EXPECTED_CHAMPION]
    # 步驟 4 明確失敗／結果不明時的判定讀回（va 用 1970）：列存在就看得到，且不會被誤認成本次。
    unknown = _run_block(cur, runbook_blocks()["wp3-5"], variables={"va": "1970-01-01T00:00:00+00:00"})
    assert _lines(unknown, "champion") == [EXPECTED_CHAMPION.removesuffix("|1") + "|0"]


def test_rollback_restores_the_three_tables_to_the_backup(cur):
    """C5／F7 (a)：R2 正常回復後，R3（再做一次步驟 1）匯出的三表逐位元＝備份。"""
    out1, files, _out5 = _through_step5(cur)
    backup = {n: files[f"/tmp/cpbl469-wp3-a/{n}"] for n in COPY_FILES}
    _stage_for_r2(files)

    out_r2 = _run_block(cur, _fill(runbook_blocks()["wp3-r2"], ts2="r2"),
                        variables=_r2_vars(out1, NOW.isoformat()), files=files)

    assert out_r2[-1] == "R2-COMMITTED"
    out3, after = _export(cur, files, "b")
    assert after == backup
    assert _lines(out3, "count") == _lines(out1, "count")
    assert _lines(out3, "history") == _lines(out1, "history")
    assert "rows2026|0|0" in out3


@pytest.mark.parametrize("which", ["base_championships", "base_managers", "base_members"])
def test_rollback_commits_nothing_when_counts_differ(cur, which):
    """C5／F7 (b)：交易內列數與備份不符 ⇒ RAISE、整筆不提交（2026 兩列與重建後的成員原樣留著）。"""
    import psycopg

    out1, files, _out5 = _through_step5(cur)
    _stage_for_r2(files)
    _before_out, before = _export(cur, files, "pre")
    wrong = str(int(_r2_vars(out1, "")[which]) + 1)

    with pytest.raises(psycopg.errors.RaiseException, match="row counts differ from the backup"):
        _run_block(cur, _fill(runbook_blocks()["wp3-r2"], ts2="r2"),
                   variables=_r2_vars(out1, NOW.isoformat(), **{which: wrong}), files=files)

    out_after, after = _export(cur, files, "post")
    assert after == before
    assert "rows2026|1|1" in out_after


def test_rollback_check_is_what_refuses_mismatched_counts(cur):
    """負對照：把 R2 的 DO 檢查拿掉，同樣錯的列數就會提交——證明擋下的是那段檢查，不是別的巧合。"""
    out1, files, _out5 = _through_step5(cur)
    _stage_for_r2(files)
    block = _fill(runbook_blocks()["wp3-r2"], ts2="r2")
    mutated = re.sub(r"DO \$\$.*?END \$\$;\n", "", block, flags=re.S)
    assert mutated != block

    out = _run_block(cur, mutated, variables=_r2_vars(out1, NOW.isoformat(), base_members="999999"), files=files)

    assert out[-1] == "R2-COMMITTED"


@pytest.mark.parametrize("case", ["verified_at_differs", "manager_note_differs"])
def test_rollback_deletes_only_rows_of_this_run(cur, case):
    """C5 (c)：只刪 ``verified_at``（總教練再加 ``note``）相符的列；對不上 ⇒ 刪不掉 ⇒ 整筆回滾、一列都不刪。"""
    import psycopg

    out1, files, _out5 = _through_step5(cur)
    _stage_for_r2(files)
    va = NOW.isoformat()
    if case == "verified_at_differs":
        va = (NOW + timedelta(seconds=1)).isoformat()
    else:
        cur.execute("UPDATE cpbl.championship_managers SET note = '人工改過' WHERE year = 2026")
    _before_out, before = _export(cur, files, "pre")

    with pytest.raises((psycopg.errors.RaiseException, psycopg.errors.ForeignKeyViolation)):
        _run_block(cur, _fill(runbook_blocks()["wp3-r2"], ts2="r2"), variables=_r2_vars(out1, va), files=files)

    out_after, after = _export(cur, files, "post")
    assert after == before and "rows2026|1|1" in out_after
    # 負對照：拿掉 verified_at／note 條件就會刪到別次的列並提交——證明條件是承重的。
    block = _fill(runbook_blocks()["wp3-r2"], ts2="r2")
    mutated = (block.replace(f" AND verified_at = :'va' AND note = '{ch.MANAGER_NOTE}';", ";")
               .replace("WHERE year = 2026 AND verified_at = :'va';", "WHERE year = 2026;"))
    assert mutated.count("WHERE year = 2026;") == 2
    out = _run_block(cur, mutated, variables=_r2_vars(out1, va), files=files)
    assert out[-1] == "R2-COMMITTED"
