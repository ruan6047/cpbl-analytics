"""當季 SABR 八表：在當日逐場資料寫完後重建當年列（#478）。

``team_der``、``batter_wsb`` 的來源是另一個發布端寫的當季投打表。那兩張表沒有時間欄，只能看發布端的收據：
收據的資料日期要晚於最後一場完賽日，否則會用舊累計算出新一天的數字而看不出來。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from cpbl.completion import daily_chain_completed_games_sql
from cpbl.db import conn
from cpbl.ingest.vps_derived import _digest, _still_current
from cpbl.models import sabr

SOURCES = ("batting_current", "pitching_current")
RECEIPTS = "daily-current-published"
_GAMES = ("SELECT g.game_sno,g.game_date,g.away_score,g.home_score FROM cpbl.games g "
          f"WHERE g.year=%s AND g.kind_code='A' AND {daily_chain_completed_games_sql('g')} ORDER BY g.game_sno")
_LIVELOG = """SELECT l.game_sno,md5(string_agg(md5(l::text),'' ORDER BY l.main_event_no))
                FROM cpbl.game_livelog l WHERE l.year=%s AND l.kind_code='A' AND l.game_sno=ANY(%s)
               GROUP BY l.game_sno ORDER BY l.game_sno"""
_TOTALS = {name: f"SELECT md5(string_agg(t::text,'|' ORDER BY t.player_id)) FROM cpbl.{name} t WHERE t.year=%s"
           for name in SOURCES}


def totals_published(root: Path, year: int, last_game: date) -> bool:
    """有沒有一份「最後一場完賽日之後」發布成功、且含當季投打表的收據。"""
    directory = root / RECEIPTS
    if not directory.is_dir() or directory.is_symlink():
        return False
    for path in directory.glob("*.json"):
        try:
            receipt = json.loads(path.read_bytes())
            request = receipt["request"]
            if (receipt["state"] in ("published", "no_observations") and request["year"] == year
                    and set(SOURCES) <= set(request["tables"])
                    and date.fromisoformat(request["as_of"]) > last_game):
                return True
        except (OSError, ValueError, TypeError, KeyError):
            continue  # 壞掉的收據不算數，也不得擋住其他收據
    return False


def _inputs(year: int):
    with conn() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        games = c.execute(_GAMES, (year,)).fetchall()  # pyright: ignore[reportArgumentType]  SQL 只由模組常數組成
        events = c.execute(_LIVELOG, (year, [row[0] for row in games])).fetchall()
        totals = [c.execute(query, (year,)).fetchone() for query in _TOTALS.values()]  # pyright: ignore[reportArgumentType]  同上
    basis = _digest({"games": [[sno, day.isoformat(), away, home] for sno, day, away, home in games],
                     "events": [list(row) for row in events], "totals": [row and row[0] for row in totals]})
    return [(row[0], row[1]) for row in games], [row[0] for row in events], basis


def execute(run, year: int, previous: dict, expiry) -> dict:
    """輸入沒變就不重算；缺任何一項輸入就待補。八表各自是可重做的單年重寫，下一輪會整組補齊。"""
    games, with_events, basis = _inputs(year)
    if not games:
        return {}
    if previous.get("state") == "verified" and previous.get("basis") == basis:
        return previous
    if [sno for sno, _ in games] != with_events:
        return {"state": "pending", "reason": "derived_sabr_livelog_coverage"}
    if not totals_published(run.root, year, max(day for _, day in games)):
        return {"state": "pending", "reason": "derived_sabr_season_totals_pending"}
    _still_current(expiry)
    built = sabr.build_current_season(year)
    run.detail["sabr_results"] = built
    if built["errors"]:
        return {"state": "pending", "reason": "derived_sabr_builder_failed"}
    return {"state": "verified", "basis": basis}
