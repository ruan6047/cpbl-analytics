"""投打對戰自算的讀取與寫入（#478）：每日更新與一次性補正共用這一份。

一季一個賽別為單位：讀已完賽場次的逐打席 → ``matchup_calc`` 計算 → 核對來源 → 整批換年度列 →
更新受影響配對的生涯列（基底＋2027 起各年年度列合計）。不自己開交易、不 commit，由呼叫端決定。

二軍（D）不在範圍內：沒有讀取端，表內既有的列原樣保留。
"""
from __future__ import annotations

import json
from collections import Counter
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from psycopg.rows import dict_row

from cpbl.completion import (
    TAIPEI_TODAY_SQL,
    completed_games_sql,
    completed_games_sql_with_evidence,
    daily_chain_completed_games_sql,
)
from cpbl.ingest import matchup_calc as calc
from cpbl.ingest.vps_derived import _digest, _need

TABLE = "cpbl.batter_pitcher_matchups"
BASE = "cpbl.batter_pitcher_matchup_career_base"
HIDDEN = "cpbl.batter_pitcher_matchup_career_hidden"
SEASON_GAMES = "cpbl.batter_pitcher_matchup_season_games"
KINDS = ("A", "C", "E")
CAREER = 9999
FIRST_SEASON = 2027  # 這一季起由年度列累加；之前的都在基底裡
VALUES = (*calc.IDENTITY_FIELDS, *calc.COUNT_FIELDS, *calc.RATE_FIELDS)
PAIR = ("hitter_acnt", "pitcher_acnt")
EXCEPTIONS = Path(__file__).resolve().parents[1] / "resources" / "matchup_game_exceptions.v1.json"

Pair = tuple[str, str]
Row = Mapping[str, Any]


@dataclass
class Season:
    """一季一個賽別的計算結果。``problems`` 不是空的就不能寫。"""
    games: dict[int, dict[str, Any]]
    not_final: list[int] = field(default_factory=list)                # 還不能算、但看得出打過的場次，只供回報（見 _waiting_games）
    appearances: list[calc.PlateAppearance] = field(default_factory=list)
    problems: dict[str, list[int]] = field(default_factory=dict)      # 原因 → 場次
    mismatches: list[tuple] = field(default_factory=list)             # box_mismatches 的輸出，含清單內的場次
    box_hitters: dict[int, set[tuple[str, str]]] = field(default_factory=dict)    # 場次 → {(打者, 主客)}
    box_pitchers: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    box_appearances: Counter = field(default_factory=Counter)         # 打者 → 單場成績的打席合計

    def rows(self, games: Collection[int] | None = None) -> dict[Pair, dict[str, Any]]:
        chosen = self.games if games is None else {sno: self.games[sno] for sno in games}
        return by_pair(calc.pair_rows(self.appearances, chosen))


def by_pair(rows: Iterable[dict[str, Any]]) -> dict[Pair, dict[str, Any]]:
    return {(row["hitter_acnt"], row["pitcher_acnt"]): row for row in rows}


def exceptions() -> frozenset[tuple[int, str, int]]:
    """逐打席與單場成績不符、已由人確認的場次。"""
    return frozenset((g["year"], g["kind_code"], g["game_sno"])
                     for g in json.loads(EXCEPTIONS.read_text(encoding="utf-8"))["games"])


def read_season(c, year: int, kind: str) -> Season:
    """逐場讀取，不一次載入整季的逐打席原文。未完賽的場次不讀。

    2027 起三個賽別都只認官方完賽或完賽證據，完全不看比分：保留賽停在中止比分時，三份來源可能剛好相符，要等續完才整場計入；
    反過來，官方已標完賽而比分沒抓到的場次也要進來核對，不能無聲略過。
    2026 以前沿用全站判準（一軍例行賽有比分就算），基底與 370 場核對都是用它算的。
    """
    cur = c.cursor(row_factory=dict_row)
    completed = (daily_chain_completed_games_sql if year >= FIRST_SEASON else completed_games_sql_with_evidence)("g")
    season = Season({g["game_sno"]: g for g in cur.execute(
        f"""SELECT game_sno, game_date, home_team_code, away_team_code FROM cpbl.games g
            WHERE year = %s AND kind_code = %s AND {completed} ORDER BY game_sno""", (year, kind)).fetchall()})
    if year >= FIRST_SEASON:
        season.not_final = _waiting_games(c, year, kind, season.games)
    accepted = exceptions()
    for sno in season.games:
        key = (year, kind, sno)
        plays, batting, pitching = (cur.execute(
            f"SELECT {columns} FROM cpbl.{table} WHERE (year, kind_code, game_sno) = (%s, %s, %s)", key).fetchall()
            for table, columns in (
                ("game_livelog", calc.LIVELOG_COLUMNS),
                ("batting_gamelog", f"game_sno, hitter_acnt, visiting_home_type, {', '.join(calc.BATTING_BOX_FIELDS)}"),
                ("pitching_gamelog", f"game_sno, pitcher_acnt, visiting_home_type, {', '.join(calc.PITCHING_BOX_FIELDS)}")))
        season.box_hitters[sno] = {(row["hitter_acnt"], str(row["visiting_home_type"])) for row in batting}
        season.box_pitchers[sno] = {(row["pitcher_acnt"], str(row["visiting_home_type"])) for row in pitching}
        season.box_appearances.update({row["hitter_acnt"]: row["plate_appearances"] or 0 for row in batting})
        if not (plays and batting and pitching):
            season.problems.setdefault("matchups_source_missing", []).append(sno)
            continue
        found, unknown = calc.plate_appearances(plays)
        if unknown:
            season.problems.setdefault("matchups_outcome_unknown", []).append(sno)
        whole = [pa for pa in found if pa.hitter_acnt and pa.pitcher_acnt]
        wrong = calc.box_mismatches(whole, batting, pitching)
        season.appearances += whole
        season.mismatches += wrong
        # 認不出打者或投手的打席記不到任何人身上，和對不上單場成績一樣不能寫。
        if (wrong or len(whole) != len(found)) and key not in accepted:
            season.problems.setdefault("matchups_box_mismatch", []).append(sno)
    return season


def _waiting_games(c, year: int, kind: str, counted: Collection[int]) -> list[int]:
    """沒有計入、但看得出打過的場次：日期已到、任一隊有得分而官方還沒標完賽；或官方已標完賽卻沒有日期。

    只供回報，不影響計算。日期已到而沒有得分、官方也沒標完賽的不列：延賽和沒打的預留場次都是這個樣子。
    """
    official, by_score = daily_chain_completed_games_sql("g"), completed_games_sql(TAIPEI_TODAY_SQL)
    return [sno for (sno,) in c.execute(
        f"""SELECT game_sno FROM (SELECT year, kind_code, game_sno, coalesce(game_date, DATE '-infinity') AS game_date,
                                         coalesce(home_score, 0) AS home_score, coalesce(away_score, 0) AS away_score FROM cpbl.games) g
            WHERE year = %s AND kind_code = %s AND ({official} OR ({by_score}))
            ORDER BY game_sno""", (year, kind)).fetchall() if sno not in counted]


def base_fingerprint(c) -> str:
    """生涯基底與不顯示名單合在一起的指紋；授權檔綁這個值。"""
    base = [row[0] for row in c.execute(
        f"SELECT to_jsonb(b) FROM {BASE} b ORDER BY kind_code, hitter_acnt, pitcher_acnt").fetchall()]
    _need(bool(base), "matchups_career_base_absent")
    return _digest({"base": base, "hidden": sorted(hidden_hitters(c).items())})


def corrected(c) -> bool:
    """這個資料庫做過一次性補正（基底有資料）。082 還沒建、還沒補正，或已經 ``restore`` 時是 ``False``。"""
    if c.execute("SELECT to_regclass(%s)", (BASE,)).fetchone()[0] is None:
        return False
    return c.execute(f"SELECT EXISTS (SELECT 1 FROM {BASE})").fetchone()[0]


def data_through(c) -> dict[str, date]:
    """每個賽別的對戰資料含到哪一天的比賽；說不出來的賽別不在裡面，由畫面略過不寫。

    先看每日更新記下的日期；還沒有的，補正後是基底最後一季的最後一場完賽日（判定和補正相同）。
    ⛔ 不用 ``updated_at``：那是程式哪天跑過，補正與重設都會把它變成當天。
    """
    found: dict[str, date] = {}
    if c.execute("SELECT to_regclass(%s)", (SEASON_GAMES,)).fetchone()[0]:
        found = dict(c.execute(f"SELECT kind_code, max(through_date) FROM {SEASON_GAMES} "
                               "WHERE through_date IS NOT NULL GROUP BY kind_code").fetchall())
    if len(found) < len(KINDS) and corrected(c):
        found = dict(c.execute(
            f"""SELECT kind_code, max(game_date) FROM cpbl.games g
                WHERE year = %s AND kind_code = ANY(%s) AND {completed_games_sql_with_evidence("g")} GROUP BY kind_code""",
            (FIRST_SEASON - 1, list(KINDS))).fetchall()) | found
    return found


def hidden_hitters(c) -> dict[str, int]:
    return dict(c.execute(f"SELECT hitter_acnt, pa_difference FROM {HIDDEN}").fetchall())


def read_base(c, kind: str, hitters: Collection[str]) -> dict[Pair, dict[str, Any]]:
    return by_pair(c.cursor(row_factory=dict_row).execute(
        f"SELECT {', '.join((*PAIR, *VALUES))} FROM {BASE} WHERE kind_code = %s AND hitter_acnt = ANY(%s)",
        (kind, sorted(hitters))).fetchall())


def read_rows(c, year: int, kind: str) -> dict[Pair, dict[str, Any]]:
    return by_pair(c.cursor(row_factory=dict_row).execute(
        f"""SELECT {', '.join((*PAIR, *VALUES))} FROM {TABLE} WHERE year = %s AND kind_code = %s""",
        (year, kind)).fetchall())


def career_rows(
    c, kind: str, year: int, current: Mapping[Pair, Row], pairs: Collection[Pair],
) -> dict[Pair, dict[str, Any]]:
    """``pairs`` 的生涯列：基底＋2027 起各年年度列。``current`` 代替 ``year`` 那一年表內的列。

    不在基底的配對從 0 開始；加起來什麼都沒有的配對不在輸出裡。
    """
    parts: dict[Pair, list[Row]] = {
        pair: [row] for pair, row in read_base(c, kind, {pair[0] for pair in pairs}).items() if pair in pairs}
    seasons = [y for (y,) in c.execute(
        f"SELECT DISTINCT year FROM {TABLE} WHERE kind_code = %s AND year BETWEEN %s AND %s",
        (kind, FIRST_SEASON, CAREER - 1)).fetchall()]
    for season in sorted({*seasons, year}):
        for pair, row in (current if season == year else read_rows(c, season, kind)).items():
            if pair in pairs:
                parts.setdefault(pair, []).append(row)
    return {pair: dict(rows[0]) if len(rows) == 1 else calc.combine(rows) for pair, rows in parts.items()}


def insert_rows(c, table: str, columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> int:
    count = 0
    with c.cursor().copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(row)
            count += 1
    return count


def write_rows(c, year: int, kind: str, rows: Mapping[Pair, Row], pairs: Collection[Pair] | None = None) -> None:
    """換掉這一年這個賽別的列；``pairs`` 有給時只換那幾組。比例欄一律空白，更新時間是這次交易的時間。"""
    if pairs is None:
        c.execute(f"DELETE FROM {TABLE} WHERE year = %s AND kind_code = %s", (year, kind))
    else:
        c.cursor().executemany(
            f"DELETE FROM {TABLE} WHERE (year, kind_code, hitter_acnt, pitcher_acnt) = (%s, %s, %s, %s)",
            [(year, kind, *pair) for pair in sorted(pairs)])
    insert_rows(c, TABLE, ("year", "kind_code", *PAIR, *VALUES),
                ((year, kind, *(row[name] for name in (*PAIR, *VALUES)))
                 for pair, row in sorted(rows.items()) if pairs is None or pair in pairs))


def refresh_season(c, year: int, kind: str) -> dict[str, Any]:
    """重算一季一個賽別並寫入年度列、生涯列、場數與最後一場的比賽日。來源不完整時丟 :class:`Held`，什麼都不寫。

    上次成功時的場數和資料在同一筆交易寫入，所以不管上次是誰寫的、寫完後有沒有中斷，比的都是表內現有資料的場數。
    內容沒變時不寫，``changed`` 為 ``False``。
    """
    _need(FIRST_SEASON <= year < CAREER, "matchups_season_out_of_range")
    season, before = read_season(c, year, kind), read_rows(c, year, kind)
    games, through = len(season.games), max((game["game_date"] for game in season.games.values()), default=None)
    found = c.execute(f"SELECT games, through_date FROM {SEASON_GAMES} WHERE (year, kind_code) = (%s, %s)", (year, kind)).fetchone()
    counted, dated = found or (0, None)
    if before and not found:
        season.problems["matchups_games_baseline_absent"] = []
    if games < counted:
        season.problems["matchups_completed_games_decreased"] = [counted, games]
    if season.problems:
        raise Held(season.problems)
    now = season.rows()
    hidden = hidden_hitters(c)
    met = {pair for pair in now.keys() | before.keys() if pair[0] not in hidden}    # 含更正後不再有交手的
    career, existing = career_rows(c, kind, year, now, met), read_rows(c, CAREER, kind)
    touched = {pair for pair in met if career.get(pair) != existing.get(pair)}
    result = {"games": games, "pairs": len(now), "changed": bool(now != before or touched or games != counted or through != dated),
              "hidden_hitters": sorted({pair[0] for pair in now} & hidden.keys()), "not_final": season.not_final}
    if now != before:
        write_rows(c, year, kind, now)
    if touched:
        write_rows(c, CAREER, kind, career, touched)
    if games != counted or through != dated:
        c.execute(f"""INSERT INTO {SEASON_GAMES} (year, kind_code, games, through_date) VALUES (%s, %s, %s, %s)
                      ON CONFLICT (year, kind_code) DO UPDATE SET games = EXCLUDED.games, through_date = EXCLUDED.through_date,
                          updated_at = now()""", (year, kind, games, through))
    return result


class Held(ValueError):
    """來源不完整或對不上：這個賽別不寫，保留舊值。``problems`` 是原因 → 場次；場數變少時是 [上次, 這次]。"""

    def __init__(self, problems: Mapping[str, list[int]]):
        super().__init__(",".join(sorted(problems)))
        self.problems = dict(problems)
