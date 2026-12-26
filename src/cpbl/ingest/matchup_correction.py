"""投打對戰的一次性補正、還原與手動重算（#478）。

官方對戰清單在 2026 季末後不再更新，而且有缺漏。這支工具把 2018 年起已入庫的逐打席補進去，
做成「到 2026 季末」的生涯基底；2027 起由每日更新在基底上累加。直接以模組執行，不呼叫 ``migrate()``::

    python -m cpbl.ingest.matchup_correction plan [--names]     # 唯讀，輸出核對項與 digest
    python -m cpbl.ingest.matchup_correction apply --expect <plan 的 digest>
    python -m cpbl.ingest.matchup_correction restore            # 撤回補正：整張表回到補正前
    python -m cpbl.ingest.matchup_correction reset-daily        # 撤回每日更新：回到補正剛完成時
    python -m cpbl.ingest.matchup_correction season --year 2027 # 手動重算一季（季後才更正時）

基底逐組規則（A、C、E 相同）：

1. 有官方生涯列 → 官方列，加上抓取日（含）以後的自算。
2. 有官方生涯列、可以核對，而規則 1 與自算的 15 個計數欄不同 → 用自算。可以核對＝打者或投手任一方 2018 年起才
   出賽，而且這組沒有沾到 ``matchup_game_exceptions`` 的場次。
3. 沒有官方生涯列 → 自算。

沒有打席的配對不成列。打者沒有官方生涯列、而且例行賽合計與季表生涯打席不同時，不顯示他的生涯對戰
（``batter_pitcher_matchup_career_hidden``），基底照留。

``apply`` 在一筆交易內重算、核對、寫入，任何一步失敗就整筆回滾；只能做一次（補正用的表已有資料就拒絕）。
``restore``、``reset-daily``、``season`` 先核對快照或基底和補正當下的指紋相同，不同就拒絕。
輸出預設只有數字；``--names`` 會列出球員代號，只留在執行的機器上，不貼到公開的地方。

結束碼：0＝可套用／已完成；1＝被擋下（原因在 ``reasons``），資料庫未變更。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from psycopg.rows import dict_row

from cpbl.completion import TAIPEI_TODAY_SQL
from cpbl.db import conn
from cpbl.ingest import matchup_calc as calc
from cpbl.ingest import matchup_store as store
from cpbl.ingest.vps_derived import _digest, _transaction

SEASONS = range(2018, store.FIRST_SEASON)
LAST = store.FIRST_SEASON - 1
SNAPSHOT = "cpbl.batter_pitcher_matchups_official_snapshot"
RECEIPT = "cpbl.batter_pitcher_matchup_correction"
WRITTEN = (SNAPSHOT, store.BASE, store.HIDDEN, RECEIPT, store.SEASON_GAMES)   # 補正前必須全空
MAX_DIFFERENCE = 10      # 2026 出賽打者與季表的差額上限（打席）
MAX_INCOMPLETE = 0.05    # 同上，不完整人數的上限（占比）
_RATIOS = ("strike_pct", "ball_pct", "swing_pct", "first_pitch_swing_pct", "whiff_pct", "gb_pct", "ld_pct", "fb_pct")
_COLUMNS = ", ".join(("year", "kind_code", *store.PAIR, *store.VALUES, *_RATIOS, "updated_at"))
_FETCH_DAY = "(updated_at AT TIME ZONE 'Asia/Taipei')::date"

Pair = store.Pair


@dataclass(frozen=True)
class Origin:
    """補正只能套在這一份資料上：2026-12-21 正式站整庫備份。

    場數與配對數是該有的總數，不能從讀到的資料推：少一場的時候，只核對讀到的場次看不出來。
    """
    rows: int = 62353
    latest_update: str = "2026-10-07 04:19:51.938239+00:00"
    games: tuple[int, ...] = (360, 6, 4)             # 2026 完賽場數，依 store.KINDS 的順序
    official_pairs: tuple[int, ...] = (5901, 0, 0)   # 官方 2026 年度列有打席的配對數，同上


@dataclass
class Kind:
    """一個賽別的基底。"""
    base: dict[Pair, dict[str, Any]] = field(default_factory=dict)      # 含 source；只有有打席的配對
    empty: int = 0                                                      # 算出來沒有打席、不成列的配對數
    season: dict[Pair, dict[str, Any]] = field(default_factory=dict)    # 2026 年度列
    official: dict[Pair, dict[str, Any]] = field(default_factory=dict)  # 官方生涯列
    corrected: list[dict[str, Any]] = field(default_factory=list)
    tainted: set[Pair] = field(default_factory=set)
    off_by_player: set[Pair] = field(default_factory=set)               # 沾到的那一場，自算與單場成績不同的就是這組的打者或投手
    same_day: list[Pair] = field(default_factory=list)
    problems: dict[str, list[str]] = field(default_factory=dict)
    box: Counter = field(default_factory=Counter)                       # 打者 → 2018 起單場成績打席合計
    box_last: Counter = field(default_factory=Counter)                  # 同上，只有 2026
    games: int = 0
    games_last: int = 0
    annual: dict[str, Any] = field(default_factory=dict)


class Refused(Exception):
    def __init__(self, *reasons: str):
        super().__init__(", ".join(reasons))
        self.reasons = reasons


def _own(rows: Mapping[Pair, Mapping[str, Any]], pair: Pair) -> list[int]:
    return [rows[pair][name] if pair in rows else 0 for name in calc.COUNT_FIELDS]


def _build(c, kind: str, first_year: Mapping[str, int], accepted) -> Kind:
    out, own, last = Kind(), {}, None
    for year in SEASONS:
        season = store.read_season(c, year, kind)
        for reason, games in season.problems.items():
            out.problems.setdefault(reason, []).extend(f"{year}/{kind}/{sno}" for sno in games)
        out.games += len(season.games)
        for pair, row in season.rows().items():
            own[pair] = calc.combine([own[pair], row]) if pair in own else row
        out.box.update(season.box_appearances)
        named = {sno for y, k, sno in accepted if (y, k) == (year, kind)}
        listed = named & season.games.keys()
        if gone := named - listed:
            out.problems.setdefault("listed_game_missing", []).extend(f"{year}/{kind}/{sno}" for sno in sorted(gone))
        wrong = {(sno, side, player) for sno, side, player, *_ in season.mismatches}
        if gone := listed - {sno for sno, *_ in wrong}:
            out.problems.setdefault("listed_game_now_matches", []).extend(f"{year}/{kind}/{sno}" for sno in sorted(gone))
        for sno in listed:
            for hitter, side in season.box_hitters[sno]:
                for pitcher, other in season.box_pitchers[sno]:
                    if side != other:
                        out.tainted.add((hitter, pitcher))
                        if (sno, "hitter", hitter) in wrong or (sno, "pitcher", pitcher) in wrong:
                            out.off_by_player.add((hitter, pitcher))
        last = season
    assert last is not None
    out.season, out.games_last, out.box_last = last.rows(), len(last.games), last.box_appearances
    fetched = {}
    for row in c.cursor(row_factory=dict_row).execute(
            f"""SELECT {', '.join((*store.PAIR, *store.VALUES))}, {_FETCH_DAY} AS day FROM {store.TABLE}
                WHERE year = %s AND kind_code = %s""", (store.CAREER, kind)).fetchall():
        pair = (row["hitter_acnt"], row["pitcher_acnt"])
        fetched[pair] = row.pop("day")
        out.official[pair] = row
    met: dict[Pair, dict[date, list[calc.PlateAppearance]]] = {}
    for pa in last.appearances:
        met.setdefault((pa.hitter_acnt, pa.pitcher_acnt), {}).setdefault(
            last.games[pa.game_sno]["game_date"], []).append(pa)

    for pair in own.keys() | out.official.keys():
        row, source = own.get(pair), "computed"
        if pair in out.official:
            days = met.get(pair, {})
            day = fetched[pair]
            if day in days:
                out.same_day.append(pair)
            later = [pa for when, found in days.items() if when >= day for pa in found]
            row, source = out.official[pair], "official"
            if later:
                row, source = calc.combine([row, *calc.pair_rows(later, last.games)]), "official_plus"
            mine, checked = _own(own, pair), any(first_year.get(player, 0) >= SEASONS[0] for player in pair)
            if checked and pair not in out.tainted and any(
                    row[name] != value for name, value in zip(calc.BATTING_BOX_FIELDS, mine, strict=False)):
                out.corrected.append({"pair": list(pair), "before": row["plate_appearances"], "after": mine[0]})
                row, source = own.get(pair), "corrected"
        if row is None or not row["plate_appearances"]:
            out.empty += 1
        else:
            out.base[pair] = {**row, "source": source}
    out.annual = _compare_annual(c, kind, last)
    return out


def _compare_annual(c, kind: str, season: store.Season) -> dict[str, Any]:
    """官方 2026 年度列（有打席的）對同一截止點的自算：配對集合與 15 個計數欄。"""
    official = store.read_rows(c, LAST, kind)
    if not official:
        return {"pairs": 0, "different": 0}
    (days,) = c.execute(f"SELECT array_agg(DISTINCT {_FETCH_DAY}) FROM {store.TABLE} WHERE year = %s AND kind_code = %s",
                        (LAST, kind)).fetchone()
    until = {sno for sno, game in season.games.items() if game["game_date"] < min(days)}
    mine = season.rows(until)
    with_plays = {pair: row for pair, row in official.items() if row["plate_appearances"]}
    different = [pair for pair in with_plays.keys() | mine.keys()
                 if pair not in with_plays or pair not in mine
                 or any(with_plays[pair][name] != mine[pair][name] for name in calc.BATTING_BOX_FIELDS)]
    return {"pairs": len(with_plays), "own_pairs": len(mine), "different": len(different) if len(days) == 1 else -1,
            "without_plays": len(official) - len(with_plays)}


@dataclass
class Correction:
    kinds: dict[str, Kind]
    hidden: dict[str, int]
    reasons: list[str]
    checks: dict[str, Any]
    names: dict[str, Any]

    @property
    def digest(self) -> str:
        return _digest({"hidden": sorted(self.hidden.items()),
                        "kinds": {kind: {part: [[*pair, *(rows[pair].get(name) for name in (*store.VALUES, "source"))]
                                                for pair in sorted(rows)]
                                         for part, rows in (("base", k.base), ("season", k.season))}
                                  for kind, k in self.kinds.items()}})

    def report(self, state: str, *, names: bool) -> dict[str, Any]:
        return {"state": state, "reasons": self.reasons, "digest": self.digest, "checks": self.checks,
                **({"names": self.names} if names else {})}


def compute(c, origin: Origin) -> Correction:
    """重算基底並做全部核對。唯讀。"""
    reasons = []
    rows, latest = c.execute(f"SELECT count(*), max(updated_at) FROM {store.TABLE}").fetchone()
    if (rows, latest) != (origin.rows, datetime.fromisoformat(origin.latest_update)):
        reasons.append("matchup_table_is_not_the_backup")
    first_year = dict(c.execute(
        """SELECT player_id, min(year) FROM (SELECT player_id, year FROM cpbl.batting_seasons
           UNION ALL SELECT player_id, year FROM cpbl.pitching_seasons) s GROUP BY 1""").fetchall())
    season_pa = dict(c.execute("SELECT player_id, sum(pa)::int FROM cpbl.batting_seasons GROUP BY 1").fetchall())
    accepted = frozenset(key for key in store.exceptions() if key[0] <= LAST)
    kinds = {kind: _build(c, kind, first_year, accepted) for kind in store.KINDS}
    regular = kinds["A"]

    total: dict[str, Counter] = {}
    for kind, k in kinds.items():
        total[kind] = Counter()
        for (hitter, _), row in k.base.items():
            total[kind][hitter] += row["plate_appearances"]
    listed = {hitter for hitter, _ in regular.official}
    difference = {hitter: total["A"][hitter] - (season_pa.get(hitter) or 0)
                  for hitter in total["A"].keys() | season_pa.keys()}
    hidden = {hitter: gap for hitter, gap in sorted(difference.items()) if gap and hitter not in listed}
    playing = {hitter for hitter, count in regular.box_last.items() if count}
    gaps = {hitter: difference.get(hitter, 0) for hitter in playing if difference.get(hitter)}

    if tuple(k.games_last for k in kinds.values()) != origin.games:
        reasons.append("season_2026_games_incomplete")
    if any(k.annual["different"] for k in kinds.values()) or tuple(k.annual["pairs"] for k in kinds.values()) != origin.official_pairs:
        reasons.append("official_2026_rows_do_not_match")
    if any(k.problems for k in kinds.values()):
        reasons.append("game_checks_changed")
    if any(abs(gap) > MAX_DIFFERENCE for gap in gaps.values()) or len(gaps) > MAX_INCOMPLETE * len(playing):
        reasons.append("active_hitters_incomplete")
    if any(k.same_day for k in kinds.values()):
        reasons.append("played_on_fetch_day")

    before_2018 = {player for player, year in first_year.items() if year < SEASONS[0]}
    own_only = {kind: {pair: row for pair, row in k.base.items() if row["source"] == "computed"} for kind, k in kinds.items()}
    old_pairs = {kind: [row["plate_appearances"] for pair, row in rows.items()
                        if before_2018.issuperset(pair) and pair[0] not in hidden] for kind, rows in own_only.items()}
    shown = {hitter for hitter, _ in regular.base} - hidden.keys()
    postseason = {hitter for kind in ("C", "E") for hitter, count in kinds[kind].box.items() if count}
    no_season = sorted(hitter for hitter in postseason if hitter not in season_pa)
    late = {kind: [hitter for hitter, count in kinds[kind].box.items() if count and first_year.get(hitter, 0) >= SEASONS[0]]
            for kind in ("C", "E")}
    off = {kind: sum(total[kind][hitter] != kinds[kind].box[hitter] for hitter in hitters) for kind, hitters in late.items()}
    checks = {
        "games": {kind: {"since_2018": k.games, "last_season": k.games_last} for kind, k in kinds.items()},
        "problems": {kind: k.problems for kind, k in kinds.items() if k.problems},
        "official_2026": {kind: k.annual for kind, k in kinds.items()},
        "1_sources": {kind: {**Counter(row["source"] for row in k.base.values()), "without_plays": k.empty,
                             "total": len(k.base) + k.empty} for kind, k in kinds.items()},
        "2_corrected": {kind: [[item["before"], item["after"]] for item in k.corrected] for kind, k in kinds.items()},
        "3_playing_hitters": {"count": len(playing), "gaps": sorted(gaps.values())},
        "4_hidden_hitters": {"count": len(hidden), "played_postseason_since_2018": len(hidden.keys() & postseason)},
        "5_newly_listed": {"played_2026": len((shown & playing) - listed), "others": len(shown - playing - listed)},
        "6_listed_others_incomplete": sum(1 for hitter in listed - playing if difference.get(hitter)),
        "7_career_rows": {kind: sum(pair[0] not in hidden for pair in k.base) for kind, k in kinds.items()},
        "8_computed_on_listed_game": {kind: {"pairs": len(own_only[kind].keys() & k.tainted),
                                             "with_mismatched_player": len(own_only[kind].keys() & k.off_by_player)}
                                      for kind, k in kinds.items()},
        "9_computed_both_before_2018": {kind: {"pairs": len(rows), "plate_appearances": sum(rows)}
                                        for kind, rows in old_pairs.items()},
        "10_rows_removed": {kind: {"career": sum(pair not in k.base or pair[0] in hidden for pair in k.official),
                                   "season_2026": k.annual.get("without_plays", 0)} for kind, k in kinds.items()},
        "11_postseason_hitters_without_season_table": len(no_season),
        "postseason_hitters_since_2018": {kind: {"count": len(hitters), "different": off[kind]}
                                          for kind, hitters in late.items()},
    }
    names = {"corrected": {kind: k.corrected for kind, k in kinds.items()}, "playing_hitter_gaps": gaps, "hidden": hidden,
             "newly_listed": sorted(shown - listed), "postseason_hitters_without_season_table": no_season}
    return Correction(kinds, hidden, reasons, checks, names)


def _filled(c, table: str) -> bool:
    return c.execute(f"SELECT EXISTS (SELECT 1 FROM {table})").fetchone()[0]


def _snapshot_fingerprint(c) -> tuple[int, str]:
    """快照的列數與指紋，在資料庫裡算，不把整張表讀進來。更新時間換成秒數，不受連線時區影響。"""
    return c.execute(f"""SELECT count(*), encode(sha256(convert_to(coalesce(string_agg(
                             (to_jsonb(s) || jsonb_build_object('updated_at', extract(epoch FROM updated_at)))::text, E'\\n'
                           ORDER BY year, kind_code, hitter_acnt, pitcher_acnt), ''), 'UTF8')), 'hex') FROM {SNAPSHOT} s""").fetchone()


def _receipt(c) -> tuple[int, str, str]:
    found = c.execute(f"SELECT snapshot_rows, snapshot_sha256, base_sha256 FROM {RECEIPT}").fetchone()
    if found is None:
        raise Refused("no_correction_receipt")
    return found


def _need_intact_base(c) -> None:
    """重設與手動重算都從基底長出生涯列；基底和補正當下不同就不做，否則會把缺損帶進主表。"""
    if not _filled(c, store.BASE):
        raise Refused("no_career_base")
    if store.base_fingerprint(c) != _receipt(c)[2]:
        raise Refused("career_base_changed")


def plan(c, origin: Origin, *, names: bool = False) -> dict[str, Any]:
    if any(_filled(c, table) for table in WRITTEN):
        raise Refused("already_applied")
    result = compute(c, origin)
    return result.report("blocked" if result.reasons else "ready", names=names)


def apply(c, origin: Origin, expect: str, *, names: bool = False) -> dict[str, Any]:
    if any(_filled(c, table) for table in WRITTEN):
        raise Refused("already_applied")
    result = compute(c, origin)
    if result.reasons:
        raise Refused(*result.reasons)
    if result.digest != expect:
        raise Refused("plan_changed")
    c.execute(f"INSERT INTO {SNAPSHOT} ({_COLUMNS}) SELECT {_COLUMNS} FROM {store.TABLE}")
    columns = (*store.PAIR, *store.VALUES, "source")
    for kind, k in result.kinds.items():
        store.insert_rows(c, store.BASE, ("kind_code", *columns),
                          ((kind, *(k.base[pair][name] for name in columns)) for pair in sorted(k.base)))
        store.write_rows(c, LAST, kind, k.season)
    store.insert_rows(c, store.HIDDEN, ("hitter_acnt", "pa_difference"), sorted(result.hidden.items()))
    _career_from_base(c)
    anchor = store.base_fingerprint(c)
    c.execute(f"INSERT INTO {RECEIPT} (snapshot_rows, snapshot_sha256, base_sha256) VALUES (%s, %s, %s)",
              (*_snapshot_fingerprint(c), anchor))
    return {**result.report("applied", names=names), "matchup_base_sha256": anchor}


def _career_from_base(c) -> None:
    """A、C、E 的生涯列整批換成基底值；不顯示的打者沒有列。"""
    c.execute(f"DELETE FROM {store.TABLE} WHERE year = %s AND kind_code = ANY(%s)", (store.CAREER, list(store.KINDS)))
    columns = ", ".join(("kind_code", *store.PAIR, *store.VALUES))
    c.execute(f"""INSERT INTO {store.TABLE} (year, {columns}) SELECT %s, {columns} FROM {store.BASE} b
                  WHERE NOT EXISTS (SELECT 1 FROM {store.HIDDEN} h WHERE h.hitter_acnt = b.hitter_acnt)""",
              (store.CAREER,))


def restore(c) -> dict[str, Any]:
    """撤回補正：整張表（含二軍與各年度）換回快照，清掉基底、名單與場數。快照與收據留著。"""
    if not _filled(c, SNAPSHOT):
        raise Refused("no_snapshot")
    if _snapshot_fingerprint(c) != _receipt(c)[:2]:
        raise Refused("snapshot_changed")
    c.execute(f"DELETE FROM {store.TABLE}")
    c.execute(f"INSERT INTO {store.TABLE} ({_COLUMNS}) SELECT {_COLUMNS} FROM {SNAPSHOT}")
    c.execute(f"DELETE FROM {store.BASE}")
    c.execute(f"DELETE FROM {store.HIDDEN}")
    c.execute(f"DELETE FROM {store.SEASON_GAMES}")
    (different,) = c.execute(
        f"""SELECT count(*) FROM (SELECT {_COLUMNS} FROM {store.TABLE} EXCEPT SELECT {_COLUMNS} FROM {SNAPSHOT}) a""").fetchone()
    (rows, saved) = c.execute(f"SELECT (SELECT count(*) FROM {store.TABLE}), (SELECT count(*) FROM {SNAPSHOT})").fetchone()
    if different or rows != saved:
        raise Refused("restore_does_not_match_snapshot")
    return {"state": "restored", "rows": rows}


def reset_daily(c) -> dict[str, Any]:
    """撤回每日更新：刪掉 2027 起的年度列，生涯列回到基底。

    場數留著，之後重算時少了場次一樣會被擋下；資料日期清掉，資料已經回到基底，畫面不能還停在 2027。
    """
    _need_intact_base(c)
    removed = c.execute(f"DELETE FROM {store.TABLE} WHERE year BETWEEN %s AND %s AND kind_code = ANY(%s)",
                        (store.FIRST_SEASON, store.CAREER - 1, list(store.KINDS))).rowcount
    _career_from_base(c)
    c.execute(f"UPDATE {store.SEASON_GAMES} SET through_date = NULL")
    return {"state": "reset", "season_rows_removed": removed}


def rebuild_season(c, year: int) -> dict[str, Any]:
    """手動重算一季：和每日更新同一個計算、同樣的不寫條件，三個賽別一起成功或一起不寫。"""
    if year < store.FIRST_SEASON:
        raise Refused("season_is_in_the_career_base")
    if year > c.execute(f"SELECT extract(year FROM {TAIPEI_TODAY_SQL})::int").fetchone()[0]:
        raise Refused("season_has_not_started")
    _need_intact_base(c)
    try:
        kinds = {kind: store.refresh_season(c, year, kind) for kind in store.KINDS}
    except store.Held as held:
        raise Refused(*(f"{reason}: {games}" for reason, games in held.problems.items())) from held
    if not kinds["A"]["games"]:
        raise Refused("no_completed_games")
    return {"state": "rebuilt", "kinds": kinds}


def main(argv: list[str] | None = None) -> int:
    from cpbl.ingest._cli import cli_parser

    parser = cli_parser("python -m cpbl.ingest.matchup_correction", __doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "apply", "restore", "reset-daily", "season"):
        command = commands.add_parser(name, allow_abbrev=False)
        if name in ("plan", "apply"):
            command.add_argument("--names", action="store_true", help="一併列出球員代號")
        if name == "apply":
            command.add_argument("--expect", required=True, help="plan 輸出的 digest")
        if name == "season":
            command.add_argument("--year", type=int, required=True)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        with conn() as c:
            _open(c, write=args.command != "plan")
            result = {"plan": lambda: plan(c, Origin(), names=args.names),
                      "apply": lambda: apply(c, Origin(), args.expect, names=args.names),
                      "restore": lambda: restore(c), "reset-daily": lambda: reset_daily(c),
                      "season": lambda: rebuild_season(c, args.year)}[args.command]()
    except Refused as refused:
        result = {"state": "refused", "reasons": list(refused.reasons)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result["state"] in ("blocked", "refused") else 0


def _open(c, *, write: bool) -> None:
    _transaction(c)
    if write:
        # 取得快照之前先擋住其他寫入者（讀取不受影響）；等不到鎖就在 lock_timeout 後失敗。
        c.execute(f"LOCK TABLE {', '.join((store.TABLE, *WRITTEN))} IN SHARE ROW EXCLUSIVE MODE")
    else:
        c.execute("SET TRANSACTION READ ONLY")


if __name__ == "__main__":
    raise SystemExit(main())
