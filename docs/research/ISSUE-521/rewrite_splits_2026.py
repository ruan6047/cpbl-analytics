"""#521 一次性：在單一交易內重寫 2026 一個賽別的分項與生涯分項，差異必須等於演練核准的內容。

只做「鎖表、比對、呼叫既有重算函式、讀回」；不抓資料、不改基底、不自動重試。用完即廢，不是每日工作的一部分。
在已部署的後端容器內執行，程式就是映像裡的版本，本檔由標準輸入送進去（先核對本檔 SHA256）::

    docker exec -i prod_cpbl_api python - plan < rewrite_splits_2026.py
    docker exec -i prod_cpbl_api python - apply --kind D --plan <plan 雜湊> --expect <核准差異雜湊> < rewrite_splits_2026.py
    docker exec -i prod_cpbl_api python - check --kind D --before <重寫前內容> --after <重寫後內容> < rewrite_splits_2026.py

- ``plan`` 唯讀：各賽別的現存列、基底、輸入資料與程式檔的指紋。每個賽別合成一個雜湊，須與隔離演練完全相同。
- ``apply`` 會重算並比對；任一項不符就整筆回滾、把原因與實際差異雜湊印出來。演練時先給一個假的 ``--expect``，
  就能拿到差異（``--show-diff``）而不留下任何寫入。
- ``check`` 唯讀：現存四張表的內容是重寫前、重寫後，還是都不是。兩個指紋取自演練 ``apply`` 輸出的 ``content``，
  不含更新時間，所以不靠正式執行的輸出；輸出整份遺失時用它判定有沒有寫進去。還原檔的 ``expect`` 用同一個 ``after``。
- ``apply`` 從取快照前到提交，擋住別人寫入輸出表、基底與重算會讀的來源表（``SOURCES``），網站照常讀。代打合併會另開連線讀
  逐打席；來源不能變，它讀到的就是核對過的那一份。任一個鎖等不到就停，資料不變。
- 正式庫執行前，操作者要先取得主機上的寫入鎖、匯出原資料（``export_restore_2026.sql``），且不早於 2027-01-01；
  本檔不檢查這三件事。

結束碼：0＝完成（``check``：重寫後）；1＝被擋下，資料庫未變更；3＝提交時斷線，結果不明——不得重跑，先用 ``check`` 判定；
``check`` 另有 4＝重寫前、5＝都不是。沒有收到輸出時一律當作 3。
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
from collections import Counter
from hashlib import md5, sha256
from pathlib import Path

import psycopg

from cpbl import imports
from cpbl.db import conn
from cpbl.ingest import pa_build, splits_calc, splits_pa_merge
from cpbl.ingest.vps_season_splits import KEYS, SPLIT_COLUMNS
from cpbl.models import pitcher_decisions

YEAR, CAREER, KINDS = 2026, 9999, ("D", "A")
BASES = tuple(f"{side}_splits_career_base" for side in SPLIT_COLUMNS)
# 重算會讀、但不寫的表；測試用實際讀過的表核對這份清單。
SOURCES = ("games", "game_livelog", "batting_gamelog", "pitching_gamelog", "pitching_game_flags", "players")
LOCK_TIMEOUT, STATEMENT_TIMEOUT = "5s", "120s"
PROGRAMS = (splits_calc, splits_pa_merge, pa_build, imports, pitcher_decisions)
# 重算讀到的資料；更新時間不影響結果，所以不算。球員只取分項會用到的欄位。
INPUTS = {
    **{table: f"SELECT to_jsonb(s) - 'updated_at' FROM cpbl.{table} s WHERE year = {YEAR} AND kind_code = %(kind)s"
       for table in ("games", "game_livelog", "batting_gamelog", "pitching_gamelog", "pitching_game_flags")},
    "players": "SELECT jsonb_build_array(id, bats, throws, country) FROM cpbl.players",
}


class Refused(Exception):
    """不符合寫入條件；交易回滾。"""

    def __init__(self, reason: str, **detail):
        super().__init__(reason)
        self.detail = {"reason": reason, **detail}


def _need(condition: bool, reason: str, **detail) -> None:
    if not condition:
        raise Refused(reason, **detail)


def _sha(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _mark(c, rows: str, kind: str) -> str:
    """一組列的指紋：列數加逐列雜湊的和。與順序、定序規則無關，也不必在記憶體組出整份內容。

    ``export_restore_2026.sql`` 用同一個算法；改這裡要一起改。
    """
    count, *halves = c.execute(
        "SELECT count(*), coalesce(sum(('x' || substr(h, 1, 15))::bit(60)::bigint::numeric), 0), "
        "coalesce(sum(('x' || substr(h, 17, 15))::bit(60)::bigint::numeric), 0) "
        f"FROM (SELECT md5(r::text) FROM ({rows}) q(r)) m(h)", {"kind": kind}).fetchone()
    return ":".join(str(part) for part in (count, *halves))


def _scope(table: str) -> str:
    """本次會被整批換掉的列。"""
    return f"kind_code = %(kind)s AND year IN ({YEAR}, {CAREER})" if table.endswith("_splits") else f"kind_code = %(kind)s AND year = {YEAR}"


def _whole(table: str, where: str = "true") -> str:
    return f"SELECT to_jsonb(s) FROM cpbl.{table} s WHERE {where}"


def _content(c, kind: str) -> str:
    """四張表現存內容的指紋，不含更新時間：同樣的資料在演練庫與正式庫、第一次與再次重寫都相同。

    ``export_restore_2026.sql`` 還原前用同一個算法與同樣的表順序；改這裡要一起改。
    """
    return md5(",".join(_mark(c, f"SELECT to_jsonb(s) - 'updated_at' FROM cpbl.{table} s WHERE {_scope(table)}", kind)
                        for table in ("batting_splits", "pitching_splits", "batting_vs_team", "pitching_vs_team")).encode()).hexdigest()


def observe(c, kind: str) -> dict:
    seen = {
        "programs": {module.__name__: sha256(Path(module.__file__).read_bytes()).hexdigest() for module in PROGRAMS},
        "rows": {table: _mark(c, _whole(table, _scope(table)), kind) for table in KEYS},
        "base": {table: _mark(c, _whole(table), kind) for table in BASES},
        "inputs": {name: _mark(c, rows, kind) for name, rows in INPUTS.items()},
    }
    return {"plan": _sha(seen), "content": _content(c, kind), **seen}


def _outside(c, kind: str) -> dict:
    """不該被動到的列：其他年份、另一個賽別、季後賽的生涯列，以及整份基底。"""
    return {**{table: _mark(c, _whole(table, f"NOT ({_scope(table)})"), kind) for table in KEYS},
            **{table: _mark(c, _whole(table), kind) for table in BASES}}


def _current() -> str:
    return " UNION ALL ".join(
        f"SELECT '{table}' AS name, jsonb_build_array(year, {', '.join(keys)}) AS key, to_jsonb(s) - 'updated_at' AS row "
        f"FROM cpbl.{table} s WHERE {_scope(table)}" for table, keys in KEYS.items())


def _changes(c, kind: str) -> list[dict]:
    """逐格差異；新增或消失的列列出整列。只有更新時間不同的列不算。"""
    found = []
    for name, key, old, new in c.execute(
            f"SELECT name, key, b.row, a.row FROM cpbl521_before b FULL JOIN ({_current()}) a USING (name, key) "
            "WHERE b.row IS DISTINCT FROM a.row", {"kind": kind}).fetchall():
        if old is not None and new is not None:
            columns = [col for col in new if old[col] != new[col]]
            old, new = ({col: row[col] for col in columns} for row in (old, new))
        found.append({"table": name, "key": key, "before": old, "after": new})
    return sorted(found, key=lambda item: json.dumps([item["table"], item["key"]], ensure_ascii=False))


def _summary(changes: list[dict]) -> dict:
    found = Counter()
    for item in changes:
        what = "added" if item["before"] is None else "removed" if item["after"] is None else "changed"
        group = f"-{item['key'][2]}" if item["table"].endswith("_splits") else ""
        found[f"{item['table']}-{item['key'][0]}{group} {what}"] += 1
    return dict(sorted(found.items()))


def _unequal(c, kind: str) -> int:
    """「基底＋2026＝生涯」不成立的列數；只存在某一邊的列也算。"""
    wrong = 0
    for side, columns in SPLIT_COLUMNS.items():
        def values(sign: str, base: bool) -> str:
            return ", ".join(sign + ("(coalesce(inning_pitched_cnt, 0) * 3 + coalesce(inning_pitched_div3, 0))"
                                     if col == "inning_pitched_div3" and not base else f"coalesce({col}, 0)") + f" AS {col}"
                             for col in columns)
        key = "acnt, item_group_code, item_index, item_name"
        wrong += c.execute(
            f"SELECT count(*) FROM (SELECT 1 FROM ("
            f"SELECT {key}, 0 AS career, {values('', True)} FROM cpbl.{side}_splits_career_base WHERE kind_code = %(kind)s UNION ALL "
            f"SELECT {key}, 0, {values('', False)} FROM cpbl.{side}_splits WHERE kind_code = %(kind)s AND year = {YEAR} UNION ALL "
            f"SELECT {key}, 1, {values('-', False)} FROM cpbl.{side}_splits WHERE kind_code = %(kind)s AND year = {CAREER}) u "
            f"GROUP BY {key} HAVING sum(career) <> 1 OR count(*) < 2 OR {' OR '.join(f'sum({col}) <> 0' for col in columns)}) w",
            {"kind": kind}).fetchone()[0]
    return wrong


def _stale(c, kind: str) -> int:
    """不是這一筆交易寫出來的列數。"""
    return sum(c.execute(f"SELECT count(*) FROM cpbl.{table} WHERE {_scope(table)} AND updated_at IS DISTINCT FROM now()",
                         {"kind": kind}).fetchone()[0] for table in KEYS)


def _open(c, *, write: bool) -> None:
    c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    c.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
    c.execute(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")
    if write:     # 取得快照之前先擋住其他寫入者；網站照常讀，重算另開的連線也只需要讀
        c.execute(f"LOCK TABLE {', '.join(f'cpbl.{table}' for table in SOURCES)} IN SHARE MODE")
        c.execute(f"LOCK TABLE {', '.join(f'cpbl.{table}' for table in (*KEYS, *BASES))} IN SHARE ROW EXCLUSIVE MODE")
    else:
        c.execute("SET TRANSACTION READ ONLY")


def plan() -> dict:
    with conn() as c:
        _open(c, write=False)
        return {"state": "planned", "database": c.info.dbname, "kinds": {kind: observe(c, kind) for kind in KINDS}}


def check(kind: str, before: str, after: str) -> dict:
    _need(before != after, "fingerprints_identical")
    with conn() as c:
        _open(c, write=False)
        content = _content(c, kind)
        return {"state": {before: "before", after: "after"}.get(content, "neither"), "database": c.info.dbname, "kind": kind, "content": content}


def apply(kind: str, planned: str, expect: str, *, show_diff: bool = False) -> dict:
    with conn() as c:
        _open(c, write=True)
        seen = observe(c, kind)
        _need(seen["plan"] == planned, "state_changed_since_plan", seen=seen)
        outside = _outside(c, kind)
        c.execute(f"CREATE TEMP TABLE cpbl521_before ON COMMIT DROP AS {_current()}", {"kind": kind})
        with splits_calc.scoped_transaction(c):
            try:
                built = {"season": splits_calc.build_splits(YEAR, (kind,)), "career": splits_calc.build_career(YEAR, (kind,), scoped=True)}
            except ValueError as error:
                raise Refused("rebuild_refused", message=str(error)) from error
        changes = _changes(c, kind)
        found = {"diff": _sha(changes), "summary": _summary(changes), "content": {"before": seen["content"], "after": _content(c, kind)}, **({"changes": changes} if show_diff else {})}
        _need(_outside(c, kind) == outside, "readback_outside_scope_changed", **found)
        unequal = _unequal(c, kind)
        _need(not unequal, "readback_career_not_base_plus_season", rows=unequal, **found)
        stale = _stale(c, kind)
        _need(not stale, "readback_rows_not_rewritten", rows=stale, **found)
        _need(found["diff"] == expect, "diff_not_approved", **found)
        after = {table: _mark(c, _whole(table, _scope(table)), kind) for table in KEYS}
        try:
            c.commit()
        except psycopg.Error as error:
            return {"state": "commit_unknown", "message": str(error), "before": seen["rows"], "after": after, **found}
        return {"state": "applied", "before": seen["rows"], "after": after, "built": built, **found}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rewrite_splits_2026.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="唯讀：印出各賽別的指紋")
    command = commands.add_parser("apply", help="重算、比對、寫入一個賽別")
    command.add_argument("--kind", choices=KINDS, required=True)
    command.add_argument("--plan", required=True, help="演練核准的 plan 雜湊（該賽別）")
    command.add_argument("--expect", required=True, help="演練核准的差異雜湊")
    command.add_argument("--show-diff", action="store_true", help="輸出逐格差異")
    command = commands.add_parser("check", help="唯讀：一個賽別現在是重寫前、重寫後，還是都不是")
    command.add_argument("--kind", choices=KINDS, required=True)
    command.add_argument("--before", required=True, help="演練核准的重寫前內容指紋")
    command.add_argument("--after", required=True, help="演練核准的重寫後內容指紋")
    args = parser.parse_args(argv)
    # 每條連線都要有逾時，包括重算另開的那條：別人排隊等獨占鎖時，它會排在後面，而那個人又在等本交易。
    os.environ["PGOPTIONS"] = f"-c lock_timeout={LOCK_TIMEOUT} -c statement_timeout={STATEMENT_TIMEOUT}"
    result: dict
    try:
        if args.command == "plan":
            result = plan()
        elif args.command == "check":
            result = check(args.kind, args.before, args.after)
        else:
            result = apply(args.kind, args.plan, args.expect, show_diff=args.show_diff)
    except Refused as refused:
        result = {"state": "refused", **refused.detail}
    except psycopg.Error as error:      # 等不到鎖、逾時、斷線：都在提交之前，交易已回滾
        result = {"state": "refused", "reason": "database_error", "message": f"{type(error).__name__}: {error}"}
    result["max_rss"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss      # Linux 為 KiB
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return {"planned": 0, "applied": 0, "after": 0, "commit_unknown": 3, "before": 4, "neither": 5}.get(result["state"], 1)


if __name__ == "__main__":
    sys.exit(main())
