"""二軍總冠軍賽（F）逐場球員列：由官方 stats 單場資料補 ``batting_gamelog``／``pitching_gamelog``（#478）。

與每日一般工作清單刻意分開：F 不得流進打席、球種、分項、進階與對戰，所以有自己的場次鍵 ``F-<場號>``
與自己的進度欄位。選場不看二軍是否收官——決勝場隔天二軍已收官，正是最需要補列的時候。
"""

from __future__ import annotations

import json
from datetime import date, timedelta

import httpx
from psycopg.rows import dict_row

from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn
from cpbl.ingest import vps_pitch_reconcile as raw
from cpbl.ingest import vps_stats_canonical as canonical
from cpbl.ingest import vps_www_residual as www
from cpbl.ingest.cpbl_pitch_tracking import UA
from cpbl.ingest.live_game_worker import StatsLiveSource
from cpbl.ingest.vps_derived import _finish, _need, _still_current, _transaction

KIND = "F"
LOOKBACK_DAYS = 21  # 需求期限是比賽後 7 天；多留的天數只給重試
MAX_GAMES = 7
TABLES = ("batting_gamelog", "pitching_gamelog")
_DONE = completed_games_sql_with_evidence("g", "%(day)s::date")
# 兩張表都要主客兩側有列才算到齊。
_MISSING = f"""
    SELECT g.game_sno,g.game_date,g.away_team_code,g.home_team_code,g.away_score,g.home_score
      FROM cpbl.games g
     WHERE g.year=%(year)s AND g.kind_code='F' AND g.game_date>=%(since)s::date AND {_DONE}
       AND ((SELECT count(DISTINCT b.visiting_home_type) FROM cpbl.batting_gamelog b
              WHERE (b.year,b.kind_code,b.game_sno)=(g.year,g.kind_code,g.game_sno))<2
         OR (SELECT count(DISTINCT p.visiting_home_type) FROM cpbl.pitching_gamelog p
              WHERE (p.year,p.kind_code,p.game_sno)=(g.year,g.kind_code,g.game_sno))<2)
     ORDER BY g.game_date,g.game_sno LIMIT {MAX_GAMES}
"""


def _missing(c, year: int, day: date) -> dict[int, dict]:
    params = {"year": year, "day": day, "since": day - timedelta(days=LOOKBACK_DAYS)}
    rows = c.cursor(row_factory=dict_row).execute(_MISSING, params).fetchall()  # pyright: ignore[reportArgumentType]  SQL 只由模組常數組成
    return {row["game_sno"]: row for row in rows}


def project(game: tuple[int, str, int], payload: dict, target: dict) -> dict[str, list[dict]]:
    """沿用一般場次的身分、比分與加總核對；任一側不過就整場不寫。"""
    canonical._identity(payload, game, target)
    planned: dict[str, list[dict]] = {table: [] for table in TABLES}
    for name, side in (("Visiting", "1"), ("Home", "2")):
        for table, rows in canonical._box_side(game, payload[name], side).items():
            planned[table] += rows
    for table, rows in planned.items():
        keys = www._names(table)
        _need(len({www._record_key(row, keys) for row in rows}) == len(rows), "farm_final_duplicate")
    return planned


def _publish(c, game, payload, target) -> dict[str, int]:
    planned = project(game, payload, target)
    for table, rows in planned.items():
        aligned, _ = canonical._fill(c, table, game, rows)
        _need(aligned, "farm_final_existing_rows_differ")
    return {table: len(rows) for table, rows in planned.items()}


def execute(run, year: int, previous: dict, expiry) -> dict[str, dict]:
    """補齊缺列的場次；每場每天最多一次請求。回傳本輪仍缺或剛補上的場次狀態。"""
    today = run.now.date()
    with conn() as c:
        c.execute("SET TRANSACTION READ ONLY")
        missing = _missing(c, year, today)
    results: dict[str, dict] = {}
    if not missing:
        return results
    with httpx.Client(headers={"User-Agent": UA}, timeout=20.0, follow_redirects=False) as client:
        fetch = raw.stats_observer(StatsLiveSource(client))
        for sno in missing:
            name = f"{KIND}-{sno}"
            earlier = previous.get(name, {})
            if earlier.get("checked_on") == today.isoformat():
                results[name] = earlier
                continue
            _still_current(expiry)
            game = (year, KIND, sno)
            entry: dict = {"state": "pending", "checked_on": today.isoformat()}
            results[name] = entry
            try:
                payload = json.loads(fetch(f"{year}-{KIND}-{sno}").raw)
            except (httpx.HTTPError, ValueError) as error:
                entry["reason"] = f"farm_final_source_{type(error).__name__}"
                continue
            try:
                with conn() as c:
                    _transaction(c)
                    target = _missing(c, year, today).get(sno)
                    _need(target is not None, "farm_final_target_changed")
                    entry["rows"] = _publish(c, game, payload, target)
                    _still_current(expiry)
                    _finish(run, c)
                    entry["state"] = "verified"
            except ValueError as error:
                entry.pop("rows", None)
                entry["reason"] = str(error)
            run.detail["f_box_results"] = results
    return results
