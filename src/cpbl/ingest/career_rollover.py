"""生涯分項基底跨年結轉（#478）：把上一季併進 ``*_splits_career_base``，每年開季前做一次。

為什麼要做：生涯列（``year=9999``）＝基底＋當季列，lane 只重算「當年」。跨年不結轉，新球季會算成
「舊基底＋新球季」，上一季整季從生涯消失而且不報錯。結轉的作法是以**現有生涯列**作為新基底
（投球局數換回總出局數），所以站上的生涯數字一列都不變；一軍（A）與二軍（D）以外的賽別不動。

一次性離線工具，直接以模組執行，不得呼叫 ``migrate()``、不登記 console script::

    python -m cpbl.ingest.career_rollover plan --from-season 2026
    python -m cpbl.ingest.career_rollover fix-stale --from-season 2026 --expect <plan 的 digest> --acnt-file -
    python -m cpbl.ingest.career_rollover apply --from-season 2026 --expect <plan 的 digest>

``plan`` 唯讀。寫入前的三項檢查（``apply`` 會在同一筆交易內重跑，不信任先前的 plan）：

1. 等式：每一鍵每一欄「基底＋上一季＝生涯」，零容忍。
2. 逐場檢查：直接由逐場列加總的分項群，各群合計必須等於逐場列重算。抓「當季列與生涯列一起過期」
   ——沒有歷史基底時 0＋1＝1，等式照樣成立。
3. 批次檢查：同一次重算寫出的列更新時間相同，不是最新一批的列就是沒被重算到的舊列。涵蓋所有群。
   前提是同步會保留更新時間；若每一組都沒有過半的同一批，表示前提不成立，本項不作判準並在輸出寫明。

``fix-stale`` 只處理 2026 已知的 4 筆二軍打擊「八月」過期列（條件寫死，球員代號由執行者輸入、不進 repo），
連同第 2 項另外抓到的列；其他年度或形狀一律拒絕。名單必須正好是等式不符的那 4 筆，等式成立的過期列不列入。
第 3 項列出而第 2 項解釋不了的列不自動刪。

結束碼：0＝可結轉／已完成；1＝被擋下（原因在輸出的 ``reasons``），資料庫未變更。
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256

from cpbl.db import conn
from cpbl.ingest import splits_calc
from cpbl.ingest.vps_derived import _transaction
from cpbl.ingest.vps_season_splits import (
    CAREER,
    SPLIT_COLUMNS,
    career_base_fingerprint,
    read_counts,
)

KINDS = ("A", "D")
SHOWN = 20
MAX_DELETE = 20
MAX_REBUILD_KINDS = 1
# 由逐場列直接加總、每場各算一次的分項群（splits_calc.calc_*_t1）；其餘各群來自逐打席資料，不能這樣比。
GAMELOG_GROUPS = {"batting": ("1", "8", "9"), "pitching": ("1", "4", "9", "10")}
# 滾地、飛球出局在這幾群也是由逐打席資料補上的，逐場列沒有。
GAMELOG_COLUMNS = {
    "batting": tuple(col for col in SPLIT_COLUMNS["batting"] if col not in ("ground_outs", "fly_outs")),
    "pitching": tuple(SPLIT_COLUMNS["pitching"]),
}
PINNED_SEASON = 2026
PINNED_ROWS = 4
PINNED_KEY = ("D", "8", 8, "八月")
PINNED_BEFORE = datetime.fromisoformat("2026-10-01T00:00:00+08:00")

Key = tuple[str, str, str, int, str]  # (賽別, 球員, 分項群, 序, 名稱)
Rows = dict[str, dict[Key, tuple[int, ...]]]  # 打擊／投球 → 鍵 → 各欄（投球局數一律為總出局數）


class Refused(Exception):
    """不符合寫入條件；呼叫端必須讓交易回滾。"""

    def __init__(self, *reasons: str):
        super().__init__(", ".join(reasons))
        self.reasons = reasons
        self.reason = reasons[0]


@dataclass(frozen=True)
class State:
    base: Rows
    season: Rows
    career: Rows
    stamps: Mapping[tuple[str, str], Mapping[Key, datetime]]  # (側, "season"|"career") → 鍵 → updated_at


@dataclass
class Assessment:
    season: int
    digest: str
    rolled: bool
    blockers: list[str]  # 與資料內容無關的前提
    mismatches: list[tuple[str, Key, str, int, int, int]]
    stale: list[tuple[str, Key]]
    unexplained: list[dict]
    batches_usable: bool | None  # None＝有的組成立、有的不成立
    batches: list[dict]
    old_rows: list[tuple[str, str, Key]]
    vs_team: dict = field(default_factory=dict)

    @property
    def reasons(self) -> list[str]:
        found = [*self.blockers]
        for reason, present in (
            ("gamelog_unexplained", self.unexplained),
            ("batch_check_mixed", self.batches_usable is None),
            ("unexplained_old_rows", self.old_rows),
            ("stale_season_rows", self.stale),
            ("equation_mismatch", self.mismatches),
        ):
            if present:
                found.append(reason)
        return found

    def report(self) -> dict:
        return {
            "state": "already_rolled" if self.rolled else "blocked" if self.reasons else "ready",
            "season": self.season,
            "reasons": [] if self.rolled else self.reasons,
            "digest": self.digest,
            "equation": {
                "cells": len(self.mismatches), "keys": len({(side, key) for side, key, *_ in self.mismatches}),
                "first": [{"key": [side, *key], "column": col, "base": b, "season": s, "career": c}
                          for side, key, col, b, s, c in self.mismatches[:SHOWN]]},
            "gamelog_check": {
                "stale_count": len(self.stale), "stale": [{"key": [side, *key]} for side, key in self.stale[:SHOWN]],
                "unexplained_count": len(self.unexplained), "unexplained": self.unexplained[:SHOWN]},
            "batch_check": {
                "usable": self.batches_usable, "groups": self.batches,
                "unexplained_count": len(self.old_rows),
                "unexplained": [{"key": [side, *key], "scope": scope} for side, scope, key in self.old_rows[:SHOWN]]},
            "vs_team_batches": self.vs_team,
        }


def equation_mismatches(state: State) -> list[tuple[str, Key, str, int, int, int]]:
    """「基底＋當季＝生涯」不成立的格；只存在某一邊的鍵也算（以 ``row_exists`` 欄表示）。"""
    found = []
    for side, cols in SPLIT_COLUMNS.items():
        base, season, career = state.base[side], state.season[side], state.career[side]
        zero = (0,) * len(cols)
        for key in sorted({*base, *season, *career}):
            if (key in base or key in season) != (key in career):
                found.append((side, key, "row_exists", int(key in base), int(key in season), int(key in career)))
                continue
            for col, b, s, c in zip(cols, base.get(key, zero), season.get(key, zero), career[key], strict=True):
                if b + s != c:
                    found.append((side, key, col, b, s, c))
    return found


def gamelog_check(season: Rows, recomputed) -> tuple[list[tuple[str, Key]], list[dict]]:
    """回傳（可確定為過期的當季列, 解釋不了的差異）。

    過期列的判定：逐場重算沒有這個項目，而且拿掉後該群合計恰好相等。其他差異一律不猜。
    """
    stale: list[tuple[str, Key]] = []
    unexplained: list[dict] = []
    for (side, kind), table in sorted(recomputed.items()):
        cols = GAMELOG_COLUMNS[side]
        take = [SPLIT_COLUMNS[side].index(col) for col in cols]
        groups: dict[tuple[str, str], dict[Key, tuple[int, ...]]] = {}
        for key, row in season[side].items():
            if key[0] == kind:
                groups.setdefault((key[1], key[2]), {})[key] = tuple(row[i] for i in take)
        expected: dict[tuple[str, str], Counter] = {}
        items: dict[tuple[str, str], set[str]] = {}
        for (acnt, group, item), counts in table.items():
            expected.setdefault((acnt, group), Counter()).update({col: counts[col] for col in cols})
            items.setdefault((acnt, group), set()).add(item)
        in_splits, in_gamelog = {acnt for acnt, _ in groups}, {acnt for acnt, _ in expected}
        for acnt in sorted(in_splits ^ in_gamelog):
            unexplained.append({"side": side, "kind": kind, "acnt": acnt,
                                "only_in": "splits" if acnt in in_splits else "gamelog"})
        for acnt in sorted(in_splits & in_gamelog):
            for group in GAMELOG_GROUPS[side]:
                rows = groups.get((acnt, group), {})
                want = tuple(expected.get((acnt, group), Counter())[col] for col in cols)
                have = _total(rows.values(), len(cols))
                if have == want:
                    continue
                extra = [key for key in rows if key[4] not in items.get((acnt, group), set()) and any(rows[key])]
                rest = _total((row for key, row in rows.items() if key not in extra), len(cols))
                if extra and rest == want:
                    stale.extend((side, key) for key in sorted(extra))
                else:
                    unexplained.append({"side": side, "kind": kind, "acnt": acnt, "group": group,
                                        "columns": [col for col, h, w in zip(cols, have, want, strict=True) if h != w]})
    return stale, unexplained


def _total(rows: Iterable[tuple[int, ...]], width: int) -> tuple[int, ...]:
    total = [0] * width
    for row in rows:
        total = [a + b for a, b in zip(total, row, strict=True)]
    return tuple(total)


def _scattered(mine: Mapping[Key, datetime]) -> bool:
    """這一組是不是「本來就有很多時間」：每個時間只涵蓋一名球員，而且沒有哪個時間占到一半。

    重算是整個賽別一次寫完，同一刻會寫到許多球員；只要有一個時間涵蓋兩名以上球員，就表示這組曾經整批寫入，
    其他時間的列便需要解釋。只看「最新一批很小」不夠：整批重算之後的一次局部更新也長那樣。
    """
    owners: dict[datetime, set[str]] = {}
    for key, ts in mine.items():
        owners.setdefault(ts, set()).add(key[1])
    return (all(len(acnts) == 1 for acnts in owners.values())
            and max(Counter(mine.values()).values()) * 2 < len(mine))


def batch_check(state: State, explained: Collection[tuple[str, Key]]):
    """回傳（可否作為判準, 各組的更新時間分布, 不屬於最新一批又沒有解釋的列）。

    ``explained``＝逐場檢查已判定過期的當季列。沒有歷史基底時，同鍵的生涯列是由它算出來的，之後的重算也不會
    再寫到，所以兩邊都停在舊時間；修正後的複查會再確認它真的消失或重建了。
    只有每一組都是 :func:`_scattered` 才不作判準；證明不了就照列舊列，由 ``plan`` 擋下。
    """
    scattered, groups, old = [], [], []
    for (side, scope), stamps in sorted(state.stamps.items()):
        for kind in KINDS:
            mine = {key: ts for key, ts in stamps.items() if key[0] == kind}
            if not mine:
                continue
            batches = Counter(mine.values())
            latest = max(batches)
            scattered.append(_scattered(mine))
            groups.append({"side": side, "scope": scope, "kind": kind, "rows": len(mine), "batches": len(batches),
                           "newest": [[ts.isoformat(), batches[ts]] for ts in sorted(batches, reverse=True)[:5]]})
            old.extend((side, scope, key) for key, ts in sorted(mine.items())
                       if ts != latest and (side, key) not in explained)
    if scattered and all(scattered):
        return False, groups, []
    return (None if any(scattered) else True), groups, old


def assess(store, season: int, closed: Collection[str]) -> Assessment:
    state = store.state()
    has_season = any(state.season.values())
    rolled = has_season and state.base == state.career
    blockers = [reason for reason, present in (
        ("later_season_rows_present", store.later_rows()),
        ("season_rows_absent", not has_season),
        ("season_not_closed", not {"major", "farm"} <= set(closed)),
    ) if present]
    stale, unexplained = gamelog_check(state.season, store.recomputed())
    usable, batches, old = batch_check(state, set(stale))
    return Assessment(season, _state_digest(store, season, state), rolled, blockers, equation_mismatches(state),
                      stale, unexplained, usable, batches, old, store.vs_team_batches())


def _state_digest(store, season: int, state: State) -> str:
    """plan 看到的狀態；寫入前重算，不同就拒絕。逐列餵入，不在記憶體組出整份內容。"""
    seen = sha256(f"{season}\n{store.fingerprint()}\n".encode())
    for scope, rows in (("season", state.season), ("career", state.career)):
        for side in sorted(rows):
            stamps = state.stamps[side, scope]
            for key in sorted(rows[side]):
                stamp = stamps.get(key)
                seen.update(repr((scope, side, key, rows[side][key], stamp and stamp.timestamp())).encode())
    return seen.hexdigest()


# ------------------------------------------------------------------ 三個動作


def plan(store, season: int, closed: Collection[str]) -> dict:
    return assess(store, season, closed).report()


def apply(store, season: int, closed: Collection[str], expect: str) -> dict:
    """單筆交易內核對、寫入、讀回；任何一項不符就丟 :class:`Refused`，由呼叫端回滾。"""
    found = assess(store, season, closed)
    if found.rolled:
        return {"state": "already_rolled", "season": season, "career_base_sha256": store.fingerprint()}
    if found.reasons:
        raise Refused(*found.reasons)
    _require(found.digest == expect, "state_changed_since_plan")
    outside = store.guards()
    store.roll_base()
    after = store.state()
    _require(after.base == after.career, "readback_base_differs")
    _require(store.guards() == outside, "readback_outside_scope_changed")
    return {"state": "rolled", "season": season, "career_base_sha256": store.fingerprint(),
            "rows": {side: len(rows) for side, rows in after.base.items()}}


def fix_stale(store, season: int, closed: Collection[str], expect: str, acnts: Collection[str]) -> dict:
    """刪掉過期的當季列；只有被刪的鍵造成等式不符時，才為那一個賽別重建生涯列。"""
    _require(season == PINNED_SEASON, "pinned_fix_is_2026_only")
    found = assess(store, season, closed)
    unfixable = [reason for reason in found.reasons if reason not in ("stale_season_rows", "equation_mismatch")]
    if found.rolled or unfixable:
        raise Refused(*(unfixable or ["already_rolled"]))
    _require(found.digest == expect, "state_changed_since_plan")
    state = store.state()
    stale = set(found.stale)
    pinned = {("batting", key) for key, row in state.season["batting"].items()
              if (key[0], *key[2:]) == PINNED_KEY and key[1] in acnts
              and row[SPLIT_COLUMNS["batting"].index("plate_appearances")] == 1
              and state.stamps["batting", "season"][key] < PINNED_BEFORE}
    _require(len(acnts) == len(set(acnts)) == PINNED_ROWS and len(pinned) == PINNED_ROWS and pinned <= stale,
             "pinned_rows_not_four")
    _require({(side, key) for side, key, *_ in found.mismatches} == pinned, "mismatch_is_not_the_pinned_rows")
    _require(len(stale) <= MAX_DELETE, "too_many_stale_rows")

    fingerprint = store.fingerprint()
    for side in sorted({side for side, _ in stale}):
        keys = sorted(key for owner, key in stale if owner == side)
        _require(store.delete_season(side, keys) == len(keys), "deleted_row_count")
    left = {(side, key) for side, key, *_ in equation_mismatches(store.state())}
    _require(left <= stale, "readback_mismatch_after_delete")
    kinds = sorted({key[0] for _, key in left})
    _require(len(kinds) <= MAX_REBUILD_KINDS, "rebuild_exceeds_one_kind")
    for kind in kinds:
        store.rebuild_career(kind)
    after = assess(store, season, closed)
    if after.reasons:
        raise Refused(*(f"readback_{reason}" for reason in after.reasons))
    _require(store.fingerprint() == fingerprint, "readback_base_changed")
    return {"state": "fixed", "season": season, "deleted": len(stale), "rebuilt_kinds": kinds, "digest": after.digest}


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise Refused(reason)


# ------------------------------------------------------------------ PostgreSQL

_IDENTITY = "kind_code, acnt, item_group_code, item_index, item_name"
_TABLES = tuple(f"{side}_{table}" for side in SPLIT_COLUMNS for table in ("splits", "vs_team"))


class PgStore:
    """上面各動作需要的讀寫；一律用呼叫端的連線與交易。表名與欄名只來自本模組常數。"""

    def __init__(self, c, season: int):
        self.c, self.season = c, season

    def later_rows(self) -> int:
        return sum(self.c.execute(
            f"SELECT count(*) FROM cpbl.{table} WHERE year > %s AND year <> %s",  # noqa: S608
            (self.season, CAREER)).fetchone()[0] for table in _TABLES)

    def state(self) -> State:
        stamps = {}
        for side in SPLIT_COLUMNS:
            for scope, year in (("season", self.season), ("career", CAREER)):
                stamps[side, scope] = {tuple(row[:5]): row[5] for row in self.c.execute(
                    f"SELECT {_IDENTITY}, updated_at FROM cpbl.{side}_splits "  # noqa: S608
                    "WHERE year = %s AND kind_code = ANY(%s)", (year, list(KINDS))).fetchall()}
        return State(read_counts(self.c, None, KINDS), read_counts(self.c, self.season, KINDS),
                     read_counts(self.c, CAREER, KINDS), stamps)

    def recomputed(self):
        with splits_calc.scoped_transaction(self.c):
            return {(side, kind): calc(self.season, kind, None)[0]  # pyright: ignore[reportArgumentType]
                    for side, calc in (("batting", splits_calc.calc_batting_t1),
                                       ("pitching", splits_calc.calc_pitching_t1)) for kind in KINDS}

    def vs_team_batches(self) -> dict:
        """只列印供人判讀，不參與判準。"""
        return {f"{side}_vs_team": [[kind, stamp.isoformat(), count] for kind, stamp, count in self.c.execute(
            f"SELECT kind_code, updated_at, count(*) FROM cpbl.{side}_vs_team WHERE year = %s "  # noqa: S608
            "GROUP BY 1, 2 ORDER BY 1, 2 DESC LIMIT 20", (self.season,)).fetchall()] for side in SPLIT_COLUMNS}

    def guards(self) -> dict:
        """不該被結轉動到的內容：全部生涯列，以及 A、D 以外的基底。"""
        found = {}
        for side in SPLIT_COLUMNS:
            for name, table, where, params in (
                ("career", f"{side}_splits", "year = %s", (CAREER,)),
                ("frozen_base", f"{side}_splits_career_base", "NOT kind_code = ANY(%s)", (list(KINDS),)),
            ):
                found[name, side] = self.c.execute(
                    f"SELECT count(*), md5(string_agg(to_jsonb(t)::text, '|' ORDER BY {_IDENTITY})) "  # noqa: S608
                    f"FROM cpbl.{table} t WHERE {where}", params).fetchone()
        return found

    def fingerprint(self) -> str:
        return career_base_fingerprint(self.c)

    def delete_season(self, side: str, keys: list[Key]) -> int:
        deleted = 0
        for key in keys:
            deleted += self.c.execute(
                f"DELETE FROM cpbl.{side}_splits WHERE year = %s "  # noqa: S608
                f"AND ({_IDENTITY}) = (%s, %s, %s, %s, %s)", (self.season, *key)).rowcount
        return deleted

    def rebuild_career(self, kind: str) -> None:
        with splits_calc.scoped_transaction(self.c):
            splits_calc.build_career(self.season, (kind,), scoped=True)

    def roll_base(self) -> None:
        for side, cols in SPLIT_COLUMNS.items():
            values = ", ".join(
                "COALESCE(inning_pitched_cnt, 0) * 3 + COALESCE(inning_pitched_div3, 0)"
                if col == "inning_pitched_div3" else f"COALESCE({col}, 0)" for col in cols)
            self.c.execute(f"DELETE FROM cpbl.{side}_splits_career_base WHERE kind_code = ANY(%s)",  # noqa: S608
                           (list(KINDS),))
            self.c.execute(
                f"INSERT INTO cpbl.{side}_splits_career_base ({_IDENTITY}, item_note, {', '.join(cols)}) "  # noqa: S608
                f"SELECT {_IDENTITY}, item_note, {values} FROM cpbl.{side}_splits "
                "WHERE year = %s AND kind_code = ANY(%s)", (CAREER, list(KINDS)))


def _open(c, *, write: bool) -> None:
    _transaction(c)
    if write:
        # 取得快照之前先擋住其他寫入者（讀取不受影響）；等不到鎖就在 lock_timeout 後失敗。
        c.execute("LOCK TABLE cpbl.batting_splits, cpbl.pitching_splits, cpbl.batting_splits_career_base, "
                  "cpbl.pitching_splits_career_base IN SHARE ROW EXCLUSIVE MODE")
    else:
        c.execute("SET TRANSACTION READ ONLY")


def _closed(season: int) -> frozenset[str]:
    """只看賽程與比分推導；不受環境變數覆蓋與開季切回紀錄影響。"""
    from cpbl.season_close import closed_leagues, league_closure

    return closed_leagues(league_closure(season, env={}, reopen=False))


def main(argv: list[str] | None = None) -> int:
    from cpbl.ingest._cli import cli_parser

    parser = cli_parser("python -m cpbl.ingest.career_rollover", __doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "fix-stale", "apply"):
        command = commands.add_parser(name, allow_abbrev=False)
        command.add_argument("--from-season", type=int, required=True, help="要併進基底的上一季")
        if name != "plan":
            command.add_argument("--expect", required=True, help="plan 輸出的 digest")
        if name == "fix-stale":
            command.add_argument("--acnt-file", required=True, help="已知過期列的球員代號，每行一個；- 為標準輸入")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    acnts: list[str] = []
    if args.command == "fix-stale":
        if args.acnt_file == "-":
            text = sys.stdin.read()
        else:
            with open(args.acnt_file, encoding="utf-8") as handle:
                text = handle.read()
        acnts = text.split()
    closed = _closed(args.from_season)
    try:
        with conn() as c:
            _open(c, write=args.command != "plan")
            store = PgStore(c, args.from_season)
            if args.command == "plan":
                result = plan(store, args.from_season, closed)
            elif args.command == "fix-stale":
                result = fix_stale(store, args.from_season, closed, args.expect, acnts)
            else:
                result = apply(store, args.from_season, closed, args.expect)
    except Refused as refused:
        result = {"state": "refused", "season": args.from_season, "reasons": list(refused.reasons)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["state"] in ("blocked", "refused") else 0


if __name__ == "__main__":
    raise SystemExit(main())
