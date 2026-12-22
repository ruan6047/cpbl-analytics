"""當季 SABR 八表：在當日逐場資料寫完後重建當年列（#478）。

``team_der``、``batter_wsb`` 的來源是另一個發布端寫的當季投打表。那兩張表沒有時間欄，只能看發布端的收據：
收據的資料日期要晚於最後一場完賽日，否則會用舊累計算出新一天的數字而看不出來。發布成功不等於資料到齊，
所以另外逐人逐欄核對：SABR 用到的每一欄都要不少於逐場合計（欄位見 ``USED``；清單由測試對著 ``models/sabr.py`` 核對）。

少於逐場合計有兩種可能：當季表還沒到齊，或官方下修了那個數字、逐場表沒有跟著改（逐場表只補空值、不覆寫）。
分法是看出賽數和時間：官方那一列的出賽數已經蓋住逐場表的每一場，代表比賽都算進去了；此時同樣的差額在更晚一份
收據裡還在，就是官方數字，照算並回報。第一次看到、或差額變了，一律先等。出賽數不足永遠是還沒到齊。
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from psycopg import sql

from cpbl.completion import daily_chain_completed_games_sql
from cpbl.db import conn
from cpbl.ingest.vps_derived import _digest, _still_current
from cpbl.models import sabr

SOURCES = ("batting_current", "pitching_current")
RECEIPTS = "daily-current-published"
_GAMES = ("SELECT g.game_sno,g.game_date,g.away_score,g.home_score,left(g.away_team_code,3),left(g.home_team_code,3) FROM cpbl.games g "
          f"WHERE g.year=%s AND g.kind_code='A' AND {daily_chain_completed_games_sql('g')} ORDER BY g.game_sno")
_LIVELOG = """SELECT l.game_sno,md5(string_agg(md5(l::text),'' ORDER BY l.main_event_no))
                FROM cpbl.game_livelog l WHERE l.year=%s AND l.kind_code='A' AND l.game_sno=ANY(%s)
               GROUP BY l.game_sno ORDER BY l.game_sno"""
_TOTALS = {name: f"SELECT md5(string_agg(t::text,'|' ORDER BY t.player_id)) FROM cpbl.{name} t WHERE t.year=%s"
           for name in SOURCES}
# 當季表欄位 → 逐場表欄位。打者側的 pa 不進公式，但它是「這一列算到哪一場」最直接的證據。
BOX = {"batting_current": ("batting_gamelog", "hitter_acnt"), "pitching_current": ("pitching_gamelog", "pitcher_acnt")}
USED = {
    "batting_current": {"pa": "plate_appearances", "h": "hits", "b2": "doubles", "b3": "triples", "hr": "home_runs",
                        "bb": "bb", "ibb": "ibb", "hbp": "hbp", "sb": "sb", "cs": "cs"},
    "pitching_current": {"pa": "plate_appearances", "h": "hits", "hr": "home_runs", "bb": "bb", "hbp": "hbp", "so": "so"},
}


def totals_published(root: Path, year: int, last_game: date) -> date | None:
    """「最後一場完賽日之後」發布成功、且當季投打兩張表都真的有列的收據裡，最新一份的資料日期；沒有就是 ``None``。"""
    directory = root / RECEIPTS
    if not directory.is_dir() or directory.is_symlink():
        return None
    days = []
    for path in directory.glob("*.json"):
        try:
            receipt = json.loads(path.read_bytes())
            request = receipt["request"]
            day = date.fromisoformat(request["as_of"])
            if (receipt["state"] == "published" and request["year"] == year and day > last_game
                    and all(name in request["tables"] and receipt["rows"][name] > 0 for name in SOURCES)):
                days.append(day)
        except (OSError, ValueError, TypeError, KeyError):
            continue  # 壞掉的收據不算數，也不得擋住其他收據
    return max(days, default=None)


def _shortfalls(c, table: str, year: int, snos: list[int], teams: set[str]) -> dict[str, dict]:
    """逐人比對當季表與逐場合計，回傳有短少的人：``missing`` 是各欄差額，``complete`` 是官方那一列有沒有蓋住每一場。

    逐場表任一欄有數字（或缺值，無從得知）的人都要核對，不只有打席的：代跑盜壘、只上場投球沒面對完打者的也會進公式。
    """
    (box, player), used = BOX[table], USED[table]
    values = [sql.Identifier("b", name) for name in used.values()]
    query = sql.SQL("""
        WITH played AS (
            SELECT {player} AS player_id, count(*) AS games,
                   count(*) FILTER (WHERE ({total}) IS DISTINCT FROM 0) AS counted, {sums}
              FROM cpbl.{box} b WHERE b.year=%s AND b.kind_code='A' AND b.game_sno=ANY(%s) GROUP BY 1)
        SELECT p.player_id,p.games,p.counted,t.player_id IS NOT NULL,t.g,left(t.team_code,3),{pairs}
          FROM played p LEFT JOIN cpbl.{current} t ON t.year=%s AND t.player_id=p.player_id
         WHERE p.counted>0 ORDER BY p.player_id""").format(
        player=sql.Identifier("b", player), box=sql.Identifier(box), current=sql.Identifier(table),
        total=sql.SQL("+").join(sql.SQL("abs({})").format(value) for value in values),
        sums=sql.SQL(",").join(sql.SQL("coalesce(sum({}),0) AS {}").format(value, sql.Identifier(name))
                               for name, value in zip(used, values, strict=True)),
        pairs=sql.SQL(",").join(sql.SQL("p.{0}-coalesce(t.{0},0)").format(sql.Identifier(name)) for name in used))
    found = {}
    for acnt, games, counted, listed, official, team, *gaps in c.execute(query, (year, snos, year)).fetchall():
        missing = {name: int(gap) for name, gap in zip(used, gaps, strict=True) if gap > 0}
        if not listed:
            # 官方名單沒有他。沒有打席的人，官方可能本來就不列；有打席的一定要等到有。
            missing, complete = missing | {"row": 1}, "pa" not in missing
        else:
            if (official or 0) < counted:
                missing["g"] = counted - (official or 0)
            if table == "pitching_current" and team not in teams:
                missing["team_code"] = 1       # 隊碼不對，這一列會從全隊加總裡無聲消失
            complete = (official or 0) >= games and not {"g", "team_code"} & set(missing)
        if missing:
            found[acnt] = {"missing": missing, "complete": complete}
    return found


def _inputs(year: int):
    with conn() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        games = c.execute(_GAMES, (year,)).fetchall()  # pyright: ignore[reportArgumentType]  SQL 只由模組常數組成
        snos = [row[0] for row in games]
        events = c.execute(_LIVELOG, (year, snos)).fetchall()
        boxed = [{row[0] for row in c.execute(sql.SQL(
            "SELECT DISTINCT game_sno FROM cpbl.{} WHERE year=%s AND kind_code='A' AND game_sno=ANY(%s)").format(sql.Identifier(box)),
            (year, snos)).fetchall()} for box, _ in BOX.values()]
        totals = [c.execute(query, (year,)).fetchone() for query in _TOTALS.values()]  # pyright: ignore[reportArgumentType]  同上
        behind = {name: found for name in SOURCES
                  if (found := _shortfalls(c, name, year, snos, {code for row in games for code in row[4:]}))}
    # 核對結果也算輸入：上次成功之後才出現的短少，不得因為其他輸入沒變而略過。
    basis = _digest({"games": [[sno, day.isoformat(), away, home] for sno, day, away, home, *_ in games],
                     "events": [list(row) for row in events], "totals": [row and row[0] for row in totals], "behind": behind,
                     "boxed": [sorted(found) for found in boxed]})
    # 沒有逐場成績的場次無從核對當季表，視同逐打席缺場。
    covered = [row[0] for row in events if all(row[0] in found for found in boxed)]
    return [(row[0], row[1]) for row in games], covered, behind, basis


def _settle(behind: dict, known: dict, as_of: date) -> tuple[dict, dict, dict]:
    """把短少分成「還在等」與「官方數字就是如此」。回傳 (要記住的差額, 還在等的人數, 官方差額的人數)。"""
    kept, waiting, official = {}, {}, {}
    for table, players in behind.items():
        for acnt, item in players.items():
            if not item["complete"]:
                waiting[table] = waiting.get(table, 0) + 1
                continue
            before = known.get(table, {}).get(acnt, {})
            since = before["since"] if before.get("missing") == item["missing"] else as_of.isoformat()
            kept.setdefault(table, {})[acnt] = {"missing": item["missing"], "since": since}
            group = official if date.fromisoformat(since) < as_of else waiting
            group[table] = group.get(table, 0) + 1
    return kept, waiting, official


def execute(run, year: int, previous: dict, expiry) -> dict:
    """輸入沒變就不重算；缺任何一項輸入就待補。八表各自是可重做的單年重寫，下一輪會整組補齊。"""
    games, covered, behind, basis = _inputs(year)
    if not games:
        return {}
    if previous.get("state") == "verified" and previous.get("basis") == basis:
        return previous
    known = previous.get("differences", {})
    waiting_for = {"state": "pending", **({"differences": known} if known else {})}
    if [sno for sno, _ in games] != covered:
        return {**waiting_for, "reason": "derived_sabr_game_coverage"}
    as_of = totals_published(run.root, year, max(day for _, day in games))
    if as_of is None:
        return {**waiting_for, "reason": "derived_sabr_season_totals_pending"}
    known, waiting, official = _settle(behind, known, as_of)
    remembered = {"differences": known} if known else {}
    if official:
        run.detail["sabr_official_differences"] = official
    if waiting:
        run.detail["sabr_totals_behind"] = waiting
        return {"state": "pending", "reason": "derived_sabr_season_totals_incomplete", **remembered}
    _still_current(expiry)
    built = sabr.build_current_season(year)
    run.detail["sabr_results"] = built
    if built["errors"]:
        return {"state": "pending", "reason": "derived_sabr_builder_failed", **remembered}
    return {"state": "verified", "basis": basis, **remembered}
