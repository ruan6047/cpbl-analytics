"""投打對戰自算：把已入庫的逐打席算成「打者 × 投手」的計數（#478）。

純函式，不連資料庫、不決定寫不寫。只管每個打席記在誰身上、算成什麼；生涯基底與寫入條件不在這裡。
切界、代打合併、責任投手與結果詞對照都沿用分項重算（``splits_pa_merge``、``splits_calc``）。

與分項刻意不同的地方（官方對戰列與官方單場成績的口徑，分項輸出不跟著改）：

1. 零投球的故意四壞計 1 打席、1 四壞、1 故四。分項把沒有投球列的島一律略過。
2. 打席中換投而結果是四壞，一律套 9.16(h)(1) 決定責任投手。分項只在代打合併的打席套用。
3. 有犧牲觸擊的打席不計滾地。分項的對照表把犧牲觸擊同時計入滾地。

事件順序用正式打席的數值順序（``pa_build.event_sort_key``），分項用文字順序。事件號位數相同時兩者一致；
位數不同時對戰跟正式打席走，因為合併邊界本來就是用數值順序判定的。
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cpbl.ingest.pa_build import event_sort_key
from cpbl.ingest.splits_calc import _RBI, PA_OUTCOME, _bat_rates
from cpbl.ingest.splits_pa_merge import (
    _FETCH_COLS,
    _disposition,
    _legacy_islands,
    merge_plan_rows,
    responsible_pitcher,
)

Row = Mapping[str, Any]

LIVELOG_COLUMNS = f"{_FETCH_COLS}, hitter_name, pitcher_name"

# 結果詞對照的縮寫 → batter_pitcher_matchups 欄名
_COLUMN = {"pa": "plate_appearances", "ab": "at_bats", "h": "hits", "singles": "singles",
           "doubles": "doubles", "triples": "triples", "home_runs": "home_runs",
           "tb": "total_bases", "sh": "sac_hit", "sf": "sac_fly", "bb": "bb", "ibb": "ibb",
           "hbp": "hbp", "so": "so", "go": "ground_out", "fo": "fly_out"}
# 官方單場成績也有的欄位，逐場核對用
BATTING_BOX_FIELDS: tuple[str, ...] = ("plate_appearances", "at_bats", "hits", "rbi", "singles", "doubles",
                                       "triples", "home_runs", "total_bases", "sac_hit", "sac_fly",
                                       "bb", "ibb", "hbp", "so")
PITCHING_BOX_FIELDS: tuple[str, ...] = ("plate_appearances", "hits", "home_runs", "sac_hit",
                                        "sac_fly", "bb", "ibb", "hbp", "so")
COUNT_FIELDS: tuple[str, ...] = (*BATTING_BOX_FIELDS, "ground_out", "fly_out")
RATE_FIELDS: tuple[str, ...] = ("avg", "obp", "slg", "ops", "goao")
IDENTITY_FIELDS: tuple[str, ...] = ("hitter_name", "pitcher_name", "hitter_team_no", "pitcher_team_no")


@dataclass(frozen=True)
class PlateAppearance:
    game_sno: int
    half: str  # '1'＝上半局，客隊打擊；'2'＝下半局
    hitter_acnt: str
    pitcher_acnt: str
    hitter_name: str | None
    pitcher_name: str | None
    outcome: str
    counts: Mapping[str, int]


def plate_appearances(rows: Iterable[Row]) -> tuple[list[PlateAppearance], Counter]:
    """逐打席列（``LIVELOG_COLUMNS``）→（打席, 對照表沒有的結果詞與次數）。未知結果詞的打席不計，由呼叫端決定怎麼處理。"""
    ordered = sorted((dict(r) for r in rows), key=lambda r: (r["game_sno"], event_sort_key(r)))
    _, notes = merge_plan_rows(ordered, PA_OUTCOME)
    by_game: dict[int, list[dict]] = {}
    for row in ordered:
        by_game.setdefault(row["game_sno"], []).append(row)

    out: list[PlateAppearance] = []
    unknown: Counter = Counter()
    for sno, game_rows in by_game.items():
        names: dict[str, str] = {}
        for row in game_rows:
            for side in ("hitter", "pitcher"):
                if row[f"{side}_acnt"] and row[f"{side}_name"]:
                    names[row[f"{side}_acnt"]] = row[f"{side}_name"]
        for island, note in _merged_islands(sno, game_rows, notes):
            why, outcome = _disposition(island, PA_OUTCOME)
            if outcome is None:
                continue
            if why == "unknown_action":
                unknown[outcome] += 1
            if why == "counted":
                pitcher, _ = responsible_pitcher(island, outcome)
            elif why == "ghost_island_no_pitch" and (called := _intentional_walk(island)):
                pitcher = called["pitcher_acnt"]
            else:
                continue
            hitter: str = (note["charged_hitter"] if note else None) or island[0]["hitter_acnt"]
            out.append(PlateAppearance(
                sno, str(island[0]["visiting_home_type"]), hitter, pitcher,
                names.get(hitter), names.get(pitcher), outcome, _counts(island, outcome)))
    return out, unknown


def _merged_islands(
    sno: int, game_rows: list[dict], notes: Mapping[tuple[Any, Any], dict],
) -> list[tuple[list[dict], dict | None]]:
    """單場的打席列組；同一打席中途換代打的兩段併成一組，附上歸屬。"""
    out: list[tuple[list[dict], dict | None]] = []
    for island in _legacy_islands(game_rows):
        note = notes.get((sno, island[0]["main_event_no"]))
        if note and out:
            out[-1] = (out[-1][0] + island, note)
        else:
            out.append((island, None))
    return out


def _intentional_walk(island: list[dict]) -> dict | None:
    """沒有投球列的島裡，實際宣告故意四壞的那一列。換人公告列會預先帶上結果詞，不算。"""
    return next((r for r in reversed(island)
                 if r["batting_action_name"] == "故四" and r["action_name"] == "故意四壞球"
                 and not r["is_change_player"]), None)


def _counts(island: list[dict], outcome: str) -> dict[str, int]:
    counts = dict.fromkeys(COUNT_FIELDS, 0)
    for key, value in PA_OUTCOME[outcome].items():
        counts[_COLUMN[key]] = value
    if counts["sac_hit"]:
        counts["ground_out"] = 0
    counts["rbi"] = sum(int(m.group(1)) for r in island for m in _RBI.finditer(r["content"] or ""))
    return counts


def pair_rows(
    appearances: Iterable[PlateAppearance], games: Mapping[int, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """打席 → 每組打者與投手一列。只計 ``games`` 裡的場次，呼叫端只給已完賽的場次。

    ``games[場次]`` 要有 ``game_date``、``home_team_code``、``away_team_code``。姓名與隊碼取最近一次交手當時的值。
    比率由合計重算，分母為 0 時記 0，與官方原本的列一致。8 個逐球比例欄自算不出來，不在輸出裡。
    """
    totals: dict[tuple[str, str], Counter] = {}
    latest: dict[tuple[str, str], tuple[tuple, PlateAppearance]] = {}
    for pa in appearances:
        if pa.game_sno not in games:
            continue
        pair = (pa.hitter_acnt, pa.pitcher_acnt)
        totals.setdefault(pair, Counter()).update(pa.counts)
        when = (games[pa.game_sno]["game_date"], pa.game_sno)
        if pair not in latest or when >= latest[pair][0]:
            latest[pair] = (when, pa)

    out = []
    for pair, total in sorted(totals.items()):
        pa = latest[pair][1]
        away, home = games[pa.game_sno]["away_team_code"], games[pa.game_sno]["home_team_code"]
        batting, pitching = (away, home) if pa.half == "1" else (home, away)
        out.append({
            "hitter_acnt": pair[0], "pitcher_acnt": pair[1],
            "hitter_name": pa.hitter_name, "pitcher_name": pa.pitcher_name,
            "hitter_team_no": batting, "pitcher_team_no": pitching,
            **{field: total[field] for field in COUNT_FIELDS},
            **_rates(total),
        })
    return out


def combine(rows: Sequence[Row]) -> dict[str, Any]:
    """同一組配對的多列（由舊到新）→ 一列：計數相加、比率重算，姓名與隊碼取最新的一列。"""
    total = Counter({field: sum(row[field] for row in rows) for field in COUNT_FIELDS})
    return {**{name: rows[-1][name] for name in ("hitter_acnt", "pitcher_acnt", *IDENTITY_FIELDS)},
            **{field: total[field] for field in COUNT_FIELDS}, **_rates(total)}


def _rates(total: Counter) -> dict[str, float]:
    rates = _bat_rates(total + Counter({"ground_outs": total["ground_out"], "fly_outs": total["fly_out"]}))
    return {name: value or 0 for name, value in rates.items()}


def box_mismatches(
    appearances: Iterable[PlateAppearance],
    batting: Iterable[Row],
    pitching: Iterable[Row],
) -> list[tuple[int, str, str, str, int | None, int]]:
    """自算逐場合計對官方單場成績，列出（場次, 側, 球員, 欄位, 官方值, 自算值）。官方值是空值也算不符。"""
    appearances = list(appearances)
    out: list[tuple[int, str, str, str, int | None, int]] = []
    for side, box, fields in (("hitter", batting, BATTING_BOX_FIELDS),
                              ("pitcher", pitching, PITCHING_BOX_FIELDS)):
        own: dict[tuple[int, str], Counter] = {}
        for pa in appearances:
            own.setdefault((pa.game_sno, getattr(pa, f"{side}_acnt")), Counter()).update(pa.counts)
        official = {(r["game_sno"], r[f"{side}_acnt"]): r for r in box}
        for key in sorted(own.keys() | official.keys()):
            row = official.get(key, dict.fromkeys(fields, 0))
            mine = own.get(key, Counter())
            out += [(key[0], side, key[1], f, row[f], mine[f]) for f in fields if row[f] != mine[f]]
    return out
