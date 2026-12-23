"""``GET /api/v1/games/{sno}/pregame`` 的讀取面（#396，唯讀）：已存的看點原樣＋賽後實際結果。

- 看點只從 ``cpbl.pregame_snapshots`` 讀，⛔ 不即時重算、不替沒有原看點的比賽補做。
- 表還沒建（部署先於建表）⇒ 視同沒有保存，不回錯誤。演練列（``rehearsal: true``）一律不顯示。
- 實際結果只並列、不判命中；box 沒進庫就是 ``results: null``（畫面寫「賽後更新」），⛔ 當成沒上場。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from cpbl.api.helpers import _dicts
from cpbl.completion import completed_games_sql_with_evidence

TABLE = "cpbl.pregame_snapshots"
_SUBSTITUTE_POSITIONS = frozenset({"PH", "PR"})
_DONE = completed_games_sql_with_evidence("g")

_GAME_SQL = f"""
    SELECT g.game_date, g.orig_date, g.delay_kind, COALESCE({_DONE}, FALSE) AS completed,
           (SELECT count(DISTINCT b.visiting_home_type) FROM cpbl.batting_gamelog b
             WHERE b.year = g.year AND b.kind_code = g.kind_code AND b.game_sno = g.game_sno) = 2
           AND (SELECT count(DISTINCT p.visiting_home_type) FROM cpbl.pitching_gamelog p
             WHERE p.year = g.year AND p.kind_code = g.kind_code AND p.game_sno = g.game_sno) = 2 AS box_ready
      FROM cpbl.games g WHERE g.year = %s AND g.kind_code = %s AND g.game_sno = %s
"""

_VERSIONS_SQL = f"""
    SELECT version, target_game_date, scheduled_start_at, published_at, payload FROM {TABLE}
     WHERE year = %s AND kind_code = %s AND game_sno = %s
       AND (%s OR COALESCE(payload->>'rehearsal', 'false') <> 'true')
     ORDER BY version DESC
"""

_BATTING_SQL = """
    SELECT hitter_acnt, role_type, plate_appearances AS pa, at_bats AS ab, hits AS h, home_runs AS hr, bb, hbp
      FROM cpbl.batting_gamelog WHERE year = %s AND kind_code = %s AND game_sno = %s
"""
_PITCHING_SQL = """
    SELECT pitcher_acnt, role_type, pitch_cnt AS pitches, inning_pitched_cnt, inning_pitched_div3, earned_runs AS er
      FROM cpbl.pitching_gamelog WHERE year = %s AND kind_code = %s AND game_sno = %s
"""
_PA_SQL = """
    SELECT COALESCE(p.end_hitter_acnt, p.hitter_acnt) AS hitter, p.end_pitcher_acnt AS pitcher, p.result_action
      FROM cpbl.game_plate_appearances p
      JOIN cpbl.game_recap_builds b ON b.build_id = p.build_id AND b.state = 'published'
     WHERE p.year = %s AND p.kind_code = %s AND p.game_sno = %s AND p.state = 'ready'
       AND p.result_action IS NOT NULL AND p.outcome_family IS DISTINCT FROM 'tiebreak_runner'
     ORDER BY p.pa_index
"""


def rehearsal_visible() -> bool:
    """正式一律 False。只有 ``scripts/pregame_rehearsal.py serve`` 在核對過隔離庫後於自己的行程內換掉。"""
    return False


def lineup_from_snapshot(snapshot: Mapping[str, Any] | None) -> dict:
    """賽中即時快照 → 兩隊正式先發打者；兩隊都公布 1–9 棒才算取得。

    官方名單含換上場的替補，同一棒次只有最先列出的那位是先發；代打代跑身分的不算。
    """
    ids: list[str] = []
    for side in ("away", "home"):
        lineup = ((snapshot or {}).get(side) or {}).get("lineup") or {}
        if lineup.get("availability") != "announced":
            return {"status": "not_announced", "source": None, "player_ids": []}
        first: dict[int, dict] = {}
        for item in lineup.get("items") or []:
            first.setdefault(int(item["batting_order"]), item)
        ids += [i["player_id"] for i in first.values() if i.get("position") not in _SUBSTITUTE_POSITIONS]
    return {"status": "announced", "source": "live", "player_ids": sorted(ids)}


def split_versions(rows: Sequence[dict], game: Mapping[str, Any]) -> tuple[dict | None, list[dict]]:
    """（本場的看點, 其餘版本新到舊）。只有比賽日相符的版本才算本場：延賽前的版本留在「先前版本」。"""
    day = game["orig_date"] if game["delay_kind"] == "保留" and game["orig_date"] else game["game_date"]
    current = next((r for r in rows if r["target_game_date"] == day), None)
    return current, [r for r in rows if r is not current]


def _outs(row: Mapping[str, Any]) -> int:
    return (row["inning_pitched_cnt"] or 0) * 3 + (row["inning_pitched_div3"] or 0)


def _referenced(versions: Iterable[dict]) -> tuple[set[str], set[str], set[tuple[str, str]]]:
    hitters: set[str] = set()
    pitchers: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    for v in versions:
        for team in v["payload"].get("teams") or []:
            hitters |= {i["player_id"] for i in team["form"]["items"]}
            pitchers |= {i["player_id"] for i in team["bullpen"]}
        for m in v["payload"].get("matchups") or []:
            pairs |= {(m["pitcher"]["player_id"], i["player_id"]) for i in m["items"]}
    return hitters, pitchers, pairs


def _results(cur, key: tuple, versions: Sequence[dict], batting: Sequence[dict]) -> dict:
    hitters, pitchers, pairs = _referenced(versions)
    cur.execute(_PITCHING_SQL, key)
    pitching = _dicts(cur)
    cur.execute(_PA_SQL, key)
    plate = _dicts(cur)
    seen: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in plate:
        seen[(r["pitcher"], r["hitter"])].append(r["result_action"])
    return {
        "hitters": {r["hitter_acnt"]: {k: r[k] or 0 for k in ("pa", "ab", "h", "hr", "bb", "hbp")}
                    for r in batting if r["hitter_acnt"] in hitters},
        "pitchers": {r["pitcher_acnt"]: {"pitches": r["pitches"], "outs": _outs(r), "er": r["er"],
                                         "started": r["role_type"] == "先發"}
                     for r in pitching if r["pitcher_acnt"] in pitchers},
        # 逐打席還沒建好時不能說「沒有對戰」。
        "matchups_available": bool(plate),
        "matchups": [{"pitcher_id": p, "hitter_id": h, "outcomes": seen[(p, h)]}
                     for p, h in sorted(pairs) if (p, h) in seen],
    }


def _version_json(row: dict) -> dict:
    payload = {k: v for k, v in row["payload"].items() if k != "input_fingerprint"}
    return {"version": row["version"], "target_game_date": row["target_game_date"].isoformat(),
            "scheduled_start_at": row["scheduled_start_at"].isoformat(),
            "published_at": row["published_at"].isoformat(), "payload": payload}


def read_pregame(cur, season: int, kind_code: str, game_sno: int, *, live_snapshot=None) -> dict:
    """``live_snapshot`` 是無參數函式，只在有看點、box 又還沒進庫時才呼叫。"""
    key = (season, kind_code, game_sno)
    out: dict[str, Any] = {
        "season": season, "kind_code": kind_code, "game_sno": game_sno, "applicable": kind_code == "A",
        "current": None, "earlier": [], "lineup": lineup_from_snapshot(None), "results": None}
    if kind_code != "A":
        return out
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (TABLE,))
    if not cur.fetchone()[0]:
        return out
    cur.execute(_GAME_SQL, key)
    games = _dicts(cur)
    cur.execute(_VERSIONS_SQL, (*key, rehearsal_visible()))
    versions = _dicts(cur)
    if not games or not versions:
        return out
    current, earlier = split_versions(versions, games[0])
    out["current"] = _version_json(current) if current else None
    out["earlier"] = [_version_json(v) for v in earlier]
    if games[0]["completed"] and games[0]["box_ready"]:
        cur.execute(_BATTING_SQL, key)
        batting = _dicts(cur)
        out["results"] = _results(cur, key, versions, batting)
        out["lineup"] = {"status": "announced", "source": "box",
                         "player_ids": sorted(r["hitter_acnt"] for r in batting if r["role_type"] == "先發")}
    elif live_snapshot is not None:
        out["lineup"] = lineup_from_snapshot(live_snapshot())
    return out
