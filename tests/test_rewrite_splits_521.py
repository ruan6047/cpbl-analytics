"""#521：一次性重寫腳本的保護——雜湊不同就不寫、只動該動的列、每格仍是「基底＋2026＝生涯」；還原不得蓋掉較新的列。

還原檔由 ``psql`` 執行：CI 沒有這支程式就失敗，本機沒裝才略過那幾項。
需要 ``CPBL_ISOLATED_TEST_DSN``（隔離 PostgreSQL）；資料沿用 test_zero_pitch_pa_521 的假球季。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from psycopg_pool import ConnectionPool

from cpbl import db
from cpbl.ingest import splits_calc, splits_pa_merge
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_zero_pitch_pa_521 import _insert, _seed

HOME = Path(__file__).resolve().parents[1] / "docs" / "research" / "ISSUE-521"
_spec = importlib.util.spec_from_file_location("rewrite_splits_2026", HOME / "rewrite_splits_2026.py")
rewrite = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rewrite)

TABLES = ("batting_splits", "pitching_splits", "batting_vs_team", "pitching_vs_team", "batting_splits_career_base", "pitching_splits_career_base")


def _all():
    with db.conn() as c:
        return {table: sorted(json.dumps(row[0], sort_keys=True) for row in c.execute(f"SELECT to_jsonb(t) FROM cpbl.{table} t").fetchall())
                for table in TABLES}


@pytest.fixture
def before(isolated_db, monkeypatch):  # noqa: F811
    """現存列＝改前程式算的：零投球打席沒算、也沒有核對；另有舊年份、季後賽生涯與歷史基底。"""
    monkeypatch.setenv("PGOPTIONS", "")          # 腳本會設定這個環境變數，測試後復原
    _seed(("A", "D"))
    with db.conn() as c:
        for kind in "ADC":
            for side in ("batting", "pitching"):
                _insert(c, f"{side}_splits_career_base", kind_code=kind, acnt="H1", item_group_code="1", item_index=1,
                        item_name="主場", item_note="2", plate_appearances=30)
        _insert(c, "batting_splits", year=2025, kind_code="A", acnt="H1", item_group_code="1", item_index=1, item_name="主場", plate_appearances=9)
    with monkeypatch.context() as patch:
        patch.setattr(splits_calc, "_RESULT", re.compile("(?!)"))
        patch.setattr(splits_calc, "_check_official_seats", lambda *_: None)
        splits_calc.build_splits(2026)
        splits_calc.build_career(2026)
    return _all()


def _cli(capsys, *argv):
    code = rewrite.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _apply(capsys, planned, expect="x", kind="A"):
    return _cli(capsys, "apply", "--kind", kind, "--plan", planned["kinds"][kind]["plan"], "--expect", expect, "--show-diff")


def test_only_the_approved_difference_is_written(before, capsys):
    code, planned = _cli(capsys, "plan")
    assert code == 0 and _cli(capsys, "plan")[1]["kinds"] == planned["kinds"]

    code, refused = _apply(capsys, planned)
    assert (code, refused["reason"]) == (1, "diff_not_approved") and _all() == before

    code, done = _apply(capsys, planned, refused["diff"])
    assert (code, done["state"], done["changes"]) == (0, "applied", refused["changes"])
    # 只有補回的打者、對上的投手，以及同場排在後面的打者的棒次會動；生涯與當季動同樣的格
    touched = {year: {(item["table"], item["key"][1], item["key"][2]) for item in done["changes"] if item["key"][0] == year} for year in (2026, 9999)}
    assert touched[2026] == touched[9999] == {
        *(("batting_splits", "H2", group) for group in ("3", "4", "5", "6", "7", "10")), ("batting_splits", "H3", "10"),
        ("batting_splits", "H4", "10"), *(("pitching_splits", "P1", group) for group in ("3", "5", "6", "7", "8"))}
    orders = {(item["key"][1], item["key"][4]): tuple(row and row["plate_appearances"] for row in (item["before"], item["after"]))
              for item in done["changes"] if item["key"][:1] == [2026] and item["key"][2] == "10"}
    assert orders == {("H2", "第二棒"): (None, 2), ("H3", "第二棒"): (2, None), ("H3", "第三棒"): (None, 2),
                      ("H4", "第三棒"): (2, None), ("H4", "第四棒"): (None, 2)}
    after = _all()
    for table in TABLES[4:]:
        assert after[table] == before[table]
    keep = '"kind_code": "D"', '"kind_code": "C"', '"year": 2025'
    for table in TABLES[:4]:
        assert [row for row in after[table] if any(mark in row for mark in keep)] == [row for row in before[table] if any(mark in row for mark in keep)]

    code, again = _apply(capsys, planned, refused["diff"])
    assert (code, again["reason"]) == (1, "state_changed_since_plan")
    assert _cli(capsys, "plan")[1]["kinds"]["A"]["rows"] == done["after"] and _all() == after


def test_a_seat_that_differs_from_the_official_box_stops_the_rewrite(before, capsys):
    with db.conn() as c:
        c.execute("UPDATE cpbl.batting_gamelog SET plate_appearances = 5 WHERE (kind_code, game_sno, hitter_acnt) = ('A', 2, 'H4')")
    _, planned = _cli(capsys, "plan")
    code, refused = _apply(capsys, planned)
    assert (code, refused["reason"]) == (1, "rebuild_refused") and "場次 2 打者 H4 官方 5 自算 1" in refused["message"]
    assert _all() == before


@pytest.mark.parametrize(("damage", "reason"), [
    ("UPDATE cpbl.batting_splits SET hits = 8 WHERE year = 2025", "readback_outside_scope_changed"),
    ("DELETE FROM cpbl.batting_vs_team WHERE kind_code = 'D'", "readback_outside_scope_changed"),
    ("UPDATE cpbl.pitching_splits SET hits = 8 WHERE (year, kind_code) = (9999, 'C')", "readback_outside_scope_changed"),
    ("UPDATE cpbl.batting_splits_career_base SET hits = 8", "readback_outside_scope_changed"),
    ("UPDATE cpbl.batting_splits SET hits = 8 WHERE (year, kind_code, acnt, item_group_code) = (9999, 'A', 'H1', '1')", "readback_career_not_base_plus_season"),
    ("UPDATE cpbl.pitching_splits SET inning_pitched_div3 = 1 WHERE (year, kind_code, item_group_code) = (9999, 'A', '4')", "readback_career_not_base_plus_season"),
    ("DELETE FROM cpbl.batting_splits WHERE (year, kind_code, acnt, item_group_code) = (9999, 'A', 'H4', '5')", "readback_career_not_base_plus_season"),
    ("UPDATE cpbl.pitching_vs_team SET updated_at = now() - interval '1 day' WHERE kind_code = 'A'", "readback_rows_not_rewritten"),
], ids=["other-year", "other-kind", "postseason-career", "base", "career-cell", "career-innings", "career-row", "old-stamp"])
def test_an_unexpected_write_rolls_everything_back(before, capsys, monkeypatch, damage, reason):
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]["diff"]
    build = splits_calc.build_career

    def broken(*args, **kwargs):
        built = build(*args, **kwargs)
        with splits_calc._connection() as c:
            assert c.execute(damage).rowcount
        return built

    monkeypatch.setattr(splits_calc, "build_career", broken)
    code, refused = _apply(capsys, planned, approved)
    assert (code, refused["reason"]) == (1, reason) and _all() == before


@pytest.mark.parametrize("saved", [True, False], ids=["response-lost", "never-committed"])
def test_a_connection_lost_at_commit_is_reported_as_unknown(before, capsys, monkeypatch, saved):
    """斷線當下分不出有沒有寫進去：不得回報成功或失敗，並留下前後指紋，讓操作者用 ``plan`` 對照出是哪一種。"""
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]["diff"]
    commit, lost = psycopg.Connection.commit, []

    def drop(connection):
        if lost or not connection.execute("SELECT to_regclass('pg_temp.cpbl521_before')").fetchone()[0]:
            return commit(connection)                       # 其他連線，或斷線之後的對照
        lost.append(connection)
        if saved:
            commit(connection)
            connection.close()
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        with db.conn() as other:
            other.execute("SELECT pg_terminate_backend(%s)", (connection.info.backend_pid,))
        return commit(connection)

    monkeypatch.setattr(psycopg.Connection, "commit", drop)
    code, unknown = _apply(capsys, planned, approved)
    assert (code, unknown["state"], unknown["diff"], len(lost)) == (3, "commit_unknown", approved, 1)
    assert unknown["before"] == planned["kinds"]["A"]["rows"] and unknown["before"] != unknown["after"]
    assert _cli(capsys, "plan")[1]["kinds"]["A"]["rows"] == unknown["after" if saved else "before"]
    assert (_all() == before) is not saved


# ── 整份收據遺失：不靠提交回覆，也能判定現在是重寫前、重寫後或都不是 ─────────────────

def _check(capsys, approved, kind="A"):
    code, found = _cli(capsys, "check", "--kind", kind, "--before", approved["content"]["before"], "--after", approved["content"]["after"])
    return code, found["state"]


@pytest.mark.parametrize("saved", [True, False], ids=["committed", "not-committed"])
def test_the_result_is_known_without_any_receipt(before, capsys, monkeypatch, saved):
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]                          # 演練核准的結果；正式執行的輸出則整份沒收到
    assert approved["content"]["before"] == planned["kinds"]["A"]["content"] != approved["content"]["after"]
    assert _check(capsys, approved) == (4, "before")

    commit, lost = psycopg.Connection.commit, []

    def vanish(connection):
        if lost or not connection.execute("SELECT to_regclass('pg_temp.cpbl521_before')").fetchone()[0]:
            return commit(connection)
        lost.append(connection)
        if saved:
            commit(connection)
        raise KeyboardInterrupt                                    # 行程連同輸出一起消失

    monkeypatch.setattr(psycopg.Connection, "commit", vanish)
    with pytest.raises(KeyboardInterrupt):
        rewrite.main(["apply", "--kind", "A", "--plan", planned["kinds"]["A"]["plan"], "--expect", approved["diff"]])
    assert capsys.readouterr().out == "" and len(lost) == 1
    now = _all()
    assert _check(capsys, approved) == ((0, "after") if saved else (4, "before"))
    assert _all() == now and (now == before) is not saved          # 判定本身不寫入

    with db.conn() as c:                                           # 只有寫入時間不同仍是同一份內容；任何一格不同就都不是
        c.execute("UPDATE cpbl.pitching_vs_team SET updated_at = now()")
    assert _check(capsys, approved)[1] == ("after" if saved else "before")
    with db.conn() as c:
        c.execute("UPDATE cpbl.pitching_vs_team SET hits = hits + 1 WHERE kind_code = 'A'")
    assert _check(capsys, approved) == (5, "neither")


def test_the_check_refuses_two_identical_fingerprints(before, capsys):
    code, refused = _cli(capsys, "check", "--kind", "A", "--before", "x", "--after", "x")
    assert (code, refused["reason"]) == (1, "fingerprints_identical")


# ── 核對過的輸入就是重算讀到的輸入 ─────────────────────────────────────────────

SOURCES = ("games", "game_livelog", "batting_gamelog", "pitching_gamelog", "pitching_game_flags", "players")


@pytest.mark.parametrize("change", [
    "UPDATE cpbl.game_livelog SET content = coalesce(content, '') || '。' WHERE kind_code = 'A'",
    "UPDATE cpbl.players SET throws = '左投' WHERE id = (SELECT min(id) FROM cpbl.players WHERE throws IS DISTINCT FROM '左投')",
    "UPDATE cpbl.batting_splits SET updated_at = now() + interval '1 day' WHERE (year, kind_code) = (2026, 'A')",
], ids=["livelog", "player", "same-content-newer-row"])
def test_anything_changed_since_the_plan_still_stops_the_rewrite(before, capsys, change):
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]
    with db.conn() as c:
        assert c.execute(change).rowcount
    now = _all()
    code, refused = _apply(capsys, planned, approved["diff"])
    assert (code, refused["reason"]) == (1, "state_changed_since_plan") and _all() == now


@pytest.mark.parametrize("table", SOURCES)
def test_no_source_can_change_between_the_two_reads(before, isolated_db, capsys, monkeypatch, table):  # noqa: F811
    """代打合併另開連線讀逐打席；這時別人要是改得動來源，合併邊界就會來自沒核對過的版本。"""
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]["diff"]
    merge, outcome = splits_calc.merge_plan, []
    column = "name" if table == "players" else "kind_code"

    def racing(*args):
        with psycopg.connect(isolated_db, options="-c lock_timeout=200ms") as writer:
            try:
                writer.execute(f"UPDATE cpbl.{table} SET {column} = {column}")
                writer.commit()
                outcome.append("written")
            except psycopg.errors.LockNotAvailable:
                outcome.append("blocked")
        return merge(*args)

    monkeypatch.setattr(splits_calc, "merge_plan", racing)
    code, done = _apply(capsys, planned, approved)
    assert outcome == ["blocked"] and (code, done["state"], done["diff"]) == (0, "applied", approved)


def test_every_table_the_rebuild_reads_is_locked(before, capsys, monkeypatch):
    """交易讀過的表會留著讀取鎖到結束；兩條連線實際讀到的，都要在腳本擋寫入的清單裡。"""
    read = set()
    tables = ("SELECT 'cpbl.' || relname FROM pg_locks JOIN pg_class ON pg_class.oid = relation "
              "WHERE pid = pg_backend_pid() AND relkind = 'r' AND relnamespace = 'cpbl'::regnamespace AND mode = 'AccessShareLock'")
    career, opened = splits_calc.build_career, splits_pa_merge.conn

    def finished(*args, **kwargs):
        built = career(*args, **kwargs)
        with splits_calc._connection() as c:
            read.update(row[0] for row in c.execute(tables))
        return built

    @contextmanager
    def second():
        with opened() as c:
            yield c
            found = {row[0] for row in c.execute(tables)}
            assert found == {"cpbl.game_livelog"}
            read.update(found)

    _, planned = _cli(capsys, "plan")
    monkeypatch.setattr(splits_calc, "build_career", finished)
    monkeypatch.setattr(splits_pa_merge, "conn", second)
    assert _apply(capsys, planned)[1]["reason"] == "diff_not_approved"
    assert {f"cpbl.{table}" for table in SOURCES} <= read
    assert read == {f"cpbl.{table}" for table in (*rewrite.SOURCES, *rewrite.KEYS, *rewrite.BASES)}


@pytest.mark.parametrize("queued", [False, True], ids=["writer-holds-it", "exclusive-request-queued"])
def test_a_lock_that_cannot_be_had_stops_without_writing(before, isolated_db, capsys, monkeypatch, queued):  # noqa: F811
    """寫入者還沒提交：等不到鎖就停。別人排隊等獨占鎖：另開的那條連線會排在它後面，也要逾時停下，不能互相等。"""
    monkeypatch.setattr(rewrite, "LOCK_TIMEOUT", "500ms")
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]["diff"]
    # 正式執行時每條連線都是腳本啟動後才開的；這裡換一個新的連線池，不沿用測試準備資料時開的連線
    fresh = ConnectionPool(isolated_db, min_size=0, max_size=2, open=True, configure=db._configure)
    monkeypatch.setattr(db, "_pool", fresh)
    with fresh, psycopg.connect(isolated_db, options="-c lock_timeout=5s") as other:
        merge, waiting = splits_calc.merge_plan, []

        def behind(*args):
            waiting.append(threading.Thread(target=lambda: other.execute("LOCK TABLE cpbl.game_livelog IN ACCESS EXCLUSIVE MODE")))
            waiting[0].start()
            time.sleep(0.3)
            return merge(*args)

        if queued:
            monkeypatch.setattr(splits_calc, "merge_plan", behind)
        else:
            other.execute("UPDATE cpbl.game_livelog SET content = content")
        code, refused = _apply(capsys, planned, approved)
        for thread in waiting:
            thread.join()
        other.rollback()
        assert _all() == before
    assert (code, refused["reason"]) == (1, "database_error") and "LockNotAvailable" in refused["message"]


# ── 還原檔（由 psql 執行） ───────────────────────────────────────────────────

def _psql(dsn, sql, *variables):
    if not shutil.which("psql"):
        assert not os.environ.get("CI"), "CI 必須有 psql，還原檔的保護不得略過"
        pytest.skip("本機沒有 psql")
    options = [part for name in variables for part in ("-v", name)]
    done = subprocess.run(["psql", "-X", "-q", "-d", dsn, *options, "-f", "-"], input=sql, capture_output=True, text=True, timeout=60)
    return done.returncode, done.stdout, done.stderr


@pytest.fixture
def rewritten(before, isolated_db, capsys):  # noqa: F811
    """匯出還原檔之後，照核准的差異重寫完成。"""
    code, saved, error = _psql(isolated_db, (HOME / "export_restore_2026.sql").read_text(encoding="utf-8"), "kind=A")
    assert code == 0, error
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]
    assert _apply(capsys, planned, approved["diff"])[0] == 0
    return saved, planned, approved["content"]


def test_the_restore_brings_everything_back_once(before, rewritten, isolated_db, capsys):  # noqa: F811
    saved, planned, content = rewritten
    code, _, error = _psql(isolated_db, saved, f"expect={content['after']}")
    assert code == 0 and _all() == before, error
    assert _cli(capsys, "plan")[1]["kinds"] == planned["kinds"]
    code, _, error = _psql(isolated_db, saved, f"expect={content['after']}")
    assert code == 3 and "不是本次重寫留下的內容" in error and _all() == before


def test_the_restore_needs_the_expected_content(rewritten, isolated_db):  # noqa: F811
    saved, _, content = rewritten
    written = _all()
    for given, reason in (((), "ERROR:  要用 -v expect="), (("expect=",), "不是本次重寫留下的內容"), ((f"expect={content['before']}",), "不是本次重寫留下的內容")):
        code, _, error = _psql(isolated_db, saved, *given)
        assert code == 3 and reason in error and _all() == written, error


@pytest.mark.parametrize("change", ["UPDATE cpbl.{0} SET hits = hits + 1, updated_at = now()", "DELETE FROM cpbl.{0}"], ids=["corrected", "removed"])
@pytest.mark.parametrize("table", TABLES[:4])
def test_the_restore_never_replaces_a_newer_row(rewritten, isolated_db, table, change):  # noqa: F811
    """重寫之後又有合法更正：拒絕，較新的列原封不動。"""
    saved, _, content = rewritten
    with db.conn() as c:
        assert c.execute((change + " WHERE ctid = (SELECT ctid FROM cpbl.{0} WHERE (year, kind_code) = (2026, 'A') LIMIT 1)").format(table)).rowcount == 1
    newer = _all()
    code, _, error = _psql(isolated_db, saved, f"expect={content['after']}")
    assert code == 3 and "不是本次重寫留下的內容" in error and _all() == newer, error


def test_the_restore_refuses_after_the_base_moved(rewritten, isolated_db):  # noqa: F811
    saved, _, content = rewritten
    with db.conn() as c:
        c.execute("UPDATE cpbl.batting_splits_career_base SET hits = 1")
    now = _all()
    code, _, error = _psql(isolated_db, saved, f"expect={content['after']}")
    assert code == 3 and "基底" in error and _all() == now
