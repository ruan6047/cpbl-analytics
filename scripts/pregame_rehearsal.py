# LIFECYCLE: standing · 常設工具——這就是給你跑的；不要刪
"""賽前看點歷史演練（#396 WP3）：在隔離庫把資料截到某一天之前，用注入的時鐘跑同一段發布程式。

    export DATABASE_URL=postgresql://…@127.0.0.1:<自己的埠>/<庫名含 rehearsal>
    uv run python scripts/pregame_rehearsal.py truncate --before 2026-08-05 --at 2026-08-05T12:05:00
    uv run python scripts/pregame_rehearsal.py publish --at 2026-08-05T12:05:00
    uv run python scripts/pregame_rehearsal.py set-starters --game 243 --at 2026-08-05T14:00:00 --away <acnt>
    uv run python scripts/pregame_rehearsal.py restore --source <同一台伺服器上的完整庫>
    uv run python scripts/pregame_rehearsal.py serve --port 4396 --today 2026-08-05

三道界線：每個子命令先核對連線是本機、庫名含 ``rehearsal``；寫出的看點一律帶 ``rehearsal: true``；正式 API
不顯示這種列（只有本工具的 ``serve`` 行程會顯示）。⛔ 不得把演練列匯出到任何同步路徑。

截斷做的事：比賽日在界線當天或之後的比賽還原成未開打；延賽場還原成當時官方賽程上的日期；官方賽程修訂只留
當時已抓到的列；先發欄設成當時官方賽程上的值；生涯對戰扣掉界線之後的打席；球季總表改用截至前一天的逐場
累計；勝率特徵由截斷後的資料整份重建。無法還原：事後更正過的
內容、當時的登錄名單、保留賽中止時的部分成績（整場當作沒有成績）。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime
from zoneinfo import ZoneInfo

import psycopg
from psycopg import conninfo, sql

from cpbl import db
from cpbl.api import season
from cpbl.api.helpers import OFFICIAL_SCHEDULE_ORDER_BY
from cpbl.config import settings
from cpbl.features import outcome as outcome_features
from cpbl.pregame import publisher

TPE = ZoneInfo("Asia/Taipei")
YEAR = 2026
_COUNTS = ("at_bats", "singles", "doubles", "triples", "home_runs", "bb", "ibb", "hbp", "sac_fly")
_KEEP = ("games", "game_schedule_status_revisions", "pregame_snapshots", "game_features")


def _instant(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    return at.replace(tzinfo=TPE) if at.tzinfo is None else at


def _per_game_tables(c) -> list[str]:
    rows = c.execute("""
        SELECT c.table_name FROM information_schema.columns c
          JOIN information_schema.tables t USING (table_schema, table_name)
         WHERE c.table_schema = 'cpbl' AND t.table_type = 'BASE TABLE'
           AND c.column_name IN ('year', 'kind_code', 'game_sno')
         GROUP BY c.table_name HAVING count(*) = 3 ORDER BY 1""").fetchall()
    return [t for (t,) in rows if t not in _KEEP]


def _plate_event(family: str | None, action: str) -> dict[str, int] | None:
    """逐打席結果 → 生涯對戰的計數欄（與官方 2026 全季九項總計逐項相等，見規劃 plan-2 §3）。"""
    if family is None or family == "tiebreak_runner":
        return None
    r = dict.fromkeys(_COUNTS, 0)
    if family == "walk":
        r["bb"], r["ibb"] = 1, int(action.startswith("故意"))
    elif family == "hbp":
        r["hbp"] = 1
    elif family == "interference" or action.startswith("犧牲短打"):
        pass
    elif action.startswith(("犧牲飛球", "犧牲界外")):
        r["sac_fly"] = 1
    else:
        r["at_bats"] = 1
        if family == "hit":
            r["home_runs" if "全壘打" in action else "triples" if action.startswith("三壘")
              else "doubles" if action.startswith("二壘") else "singles"] = 1
    return r


def _rewind_matchups(c, before: date) -> dict:
    """生涯對戰快照扣掉界線當天起、而且快照已包含的打席；扣成負數的以 0 計並回報組數。"""
    minus: dict[tuple[str, str], list] = defaultdict(list)
    for h, p, family, action, day in c.execute("""
            SELECT COALESCE(p.end_hitter_acnt, p.hitter_acnt), p.end_pitcher_acnt, p.outcome_family,
                   p.result_action, g.game_date
              FROM cpbl.game_plate_appearances p
              JOIN cpbl.game_recap_builds b ON b.build_id = p.build_id AND b.state = 'published'
              JOIN cpbl.games g ON g.year = p.year AND g.kind_code = p.kind_code AND g.game_sno = p.game_sno
             WHERE p.year = %s AND p.kind_code = 'A' AND p.state = 'ready' AND g.game_date >= %s""", (YEAR, before)):
        event = _plate_event(family, action or "")
        if event is not None:
            minus[(h, p)].append((day, event))
    changed = negative = 0
    cols = sql.SQL(", ").join(map(sql.Identifier, _COUNTS))
    rows = c.execute(sql.SQL("SELECT hitter_acnt, pitcher_acnt, plate_appearances, updated_at, {} "
                             "FROM cpbl.batter_pitcher_matchups WHERE year = 9999 AND kind_code = 'A'").format(cols))
    updates = []
    for h, p, pa, updated, *counts in rows.fetchall():
        if (h, p) not in minus:
            continue
        seen = updated.astimezone(TPE)
        events = [e for day, e in minus[(h, p)] if day < seen.date() or (day == seen.date() and seen.hour >= 22)]
        if not events:
            continue
        left = [int(v or 0) - sum(e[k] for e in events) for k, v in zip(_COUNTS, counts, strict=True)]
        negative += min(left) < 0
        changed += 1
        updates.append((max(0, (pa or 0) - len(events)), *(max(0, v) for v in left), h, p))
    sets = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in ("plate_appearances", *_COUNTS))
    with c.cursor() as cur:
        cur.executemany(sql.SQL("UPDATE cpbl.batter_pitcher_matchups SET {} WHERE year = 9999 AND kind_code = 'A' "
                                "AND hitter_acnt = %s AND pitcher_acnt = %s").format(sets), updates)
    return {"pairs_rewound": changed, "pairs_negative": negative}


_REBUILD_SEASON = """
    DELETE FROM cpbl.batting_seasons WHERE year >= %(year)s;
    DELETE FROM cpbl.pitching_seasons WHERE year >= %(year)s;
    CREATE TEMP TABLE bat_ ON COMMIT DROP AS
      SELECT b.hitter_acnt AS id, max(b.hitter_name) AS name, sum(at_bats) ab, sum(hits) h, sum(doubles) b2,
             sum(triples) b3, sum(home_runs) hr, sum(bb) bb, sum(ibb) ibb, sum(hbp) hbp, sum(sac_fly) sf,
             sum(plate_appearances) pa
        FROM cpbl.batting_gamelog b WHERE b.year = %(year)s AND b.kind_code = 'A' GROUP BY 1;
    CREATE TEMP TABLE pit_ ON COMMIT DROP AS
      SELECT p.pitcher_acnt AS id, max(p.pitcher_name) AS name, sum(plate_appearances) pa, sum(hits) h,
             sum(home_runs) hr, sum(bb) bb, sum(ibb) ibb, sum(hbp) hbp
        FROM cpbl.pitching_gamelog p WHERE p.year = %(year)s AND p.kind_code = 'A' GROUP BY 1;
    UPDATE bat_ t SET name = c.name FROM cpbl.batting_current c WHERE c.year = %(year)s AND c.player_id = t.id;
    UPDATE pit_ t SET name = c.name FROM cpbl.pitching_current c WHERE c.year = %(year)s AND c.player_id = t.id;
    DELETE FROM cpbl.batting_current WHERE year = %(year)s;
    DELETE FROM cpbl.pitching_current WHERE year = %(year)s;
    INSERT INTO cpbl.batting_current (year, player_id, name, pa, ab, h, b2, b3, hr, bb, ibb, hbp, sf)
      SELECT %(year)s, id, name, pa, ab, h, b2, b3, hr, bb, ibb, hbp, sf FROM bat_;
    INSERT INTO cpbl.pitching_current (year, player_id, name, pa, h, hr, bb, ibb, hbp)
      SELECT %(year)s, id, name, pa, h, hr, bb, ibb, hbp FROM pit_;
"""


def truncate(before: date, at: datetime) -> dict:
    """把隔離庫截到 ``before`` 之前；官方賽程只留 ``at`` 之前抓到的列。"""
    with db.conn() as c:
        c.execute("SET LOCAL session_replication_role = replica")
        out = _rewind_matchups(c, before)
        c.execute("DELETE FROM cpbl.game_schedule_status_revisions WHERE fetched_at > %s", (at,))
        c.execute("UPDATE cpbl.game_schedule_status_revisions SET last_seen_at = LEAST(last_seen_at, %s)", (at,))
        for table in _per_game_tables(c):
            c.execute(sql.SQL("DELETE FROM cpbl.{} t USING cpbl.games g WHERE g.year = t.year "
                              "AND g.kind_code = t.kind_code AND g.game_sno = t.game_sno AND g.game_date >= %s")
                      .format(sql.Identifier(table)), (before,))
        out["games_reset"] = c.execute("""
            UPDATE cpbl.games SET home_score = 0, away_score = 0, home_starter_id = NULL, away_starter_id = NULL,
                   winning_pitcher_id = NULL, losing_pitcher_id = NULL, closer_id = NULL, mvp_id = NULL
             WHERE game_date >= %s""", (before,)).rowcount
        # 改期場回到當時官方賽程上的日期（沒有修訂列就用原定日）；界線之後才延賽或中止的，連改期註記一起還原。
        # 必須排在刪資料之後：刪除依最終日期判斷。
        out["dates_restored"] = c.execute(f"""
            UPDATE cpbl.games g SET game_date = COALESCE((
                     SELECT r.raw_game_date FROM cpbl.game_schedule_status_revisions r
                      WHERE r.year = g.year AND r.kind_code = g.kind_code AND r.game_sno = g.game_sno
                      ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY} LIMIT 1),
                     CASE WHEN g.orig_date >= %(before)s THEN g.orig_date ELSE g.game_date END),
                   delay_kind = CASE WHEN g.orig_date < %(before)s THEN g.delay_kind END,
                   orig_date = CASE WHEN g.orig_date < %(before)s THEN g.orig_date END
             WHERE g.year = %(year)s AND g.orig_date IS NOT NULL AND g.game_date >= %(before)s""",
                                          {"year": YEAR, "before": before}).rowcount
        # 勝率特徵讀 games 的先發欄：設成當時官方已公布的值，沒公布就留空。
        c.execute(f"""
            UPDATE cpbl.games g SET away_starter_id = s.away, home_starter_id = s.home
              FROM (SELECT DISTINCT ON (year, kind_code, game_sno) year, kind_code, game_sno,
                           NULLIF(btrim(raw_payload->>'VisitingPitcherAcnt'), '') AS away,
                           NULLIF(btrim(raw_payload->>'HomePitcherAcnt'), '') AS home
                      FROM cpbl.game_schedule_status_revisions
                     ORDER BY year, kind_code, game_sno, {OFFICIAL_SCHEDULE_ORDER_BY}) s
             WHERE s.year = g.year AND s.kind_code = g.kind_code AND s.game_sno = g.game_sno
               AND g.game_date >= %s""", (before,))
        for statement in _REBUILD_SEASON.split(";"):
            if statement.strip():
                c.execute(statement, {"year": YEAR})
        out["latest_result"] = str(c.execute(
            "SELECT max(game_date) FROM cpbl.games WHERE home_score + away_score > 0").fetchone()[0])
    out["features_rebuilt"] = outcome_features.materialize()  # 自開連線，要等上面的交易提交
    return out


def publish(at: datetime, probability_url: str | None) -> tuple[int, dict]:
    season._today = lambda: at.astimezone(TPE).date()  # 本季也跟著演練時鐘，不取執行演練那天的日期
    fetch = (lambda: publisher.fetch_win_probabilities(probability_url)) if probability_url else dict
    return publisher.run_publish(env={}, rehearsal=publisher.Rehearsal(at), live_started=lambda _t: False,
                                 fetch_probabilities=fetch)


def set_starters(game: int, at: datetime, away: str | None, home: str | None) -> dict:
    """**人造情境**：照抄目前的官方賽程列、只換先發，當成 ``at`` 抓到的新一列（空字串＝撤回）。"""
    with db.conn() as c:
        row = c.execute(f"""
            SELECT id, raw_payload FROM cpbl.game_schedule_status_revisions
             WHERE year = %s AND kind_code = 'A' AND game_sno = %s
             ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY} LIMIT 1""", (YEAR, game)).fetchone()
        payload = dict(row[1])
        for key, value in (("VisitingPitcherAcnt", away), ("HomePitcherAcnt", home)):
            if value is not None:
                payload[key] = value
        c.execute("""
            INSERT INTO cpbl.game_schedule_status_revisions (id, year, kind_code, game_season_code, game_sno,
                   raw_present_status, raw_game_result, raw_game_date, raw_pre_exe_date, payload_hash, raw_payload,
                   fetched_at, last_seen_at) OVERRIDING SYSTEM VALUE
            SELECT (SELECT max(id) + 1 FROM cpbl.game_schedule_status_revisions), year, kind_code, game_season_code, game_sno, raw_present_status, raw_game_result, raw_game_date,
                   raw_pre_exe_date, 'rehearsal-artificial-' || %s, %s, %s, %s
              FROM cpbl.game_schedule_status_revisions WHERE id = %s""",
                  (at.isoformat(), json.dumps(payload), at, at, row[0]))
    return {"game_sno": game, "artificial": True, "away": payload["VisitingPitcherAcnt"],
            "home": payload["HomePitcherAcnt"]}


def restore(source: str) -> dict:
    """把同一台伺服器上完整庫的資料放回來；``pregame_snapshots`` 不動（驗證賽後並列用）。"""
    dsn = conninfo.make_conninfo(settings.database_url, dbname=source)
    publisher.assert_rehearsal_database(dsn)
    copied = 0
    with psycopg.connect(dsn) as src, db.conn() as dst:
        dst.execute("SET LOCAL session_replication_role = replica")
        tables = [t for (t,) in src.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'cpbl' "
            "AND table_type = 'BASE TABLE' AND table_name NOT IN ('pregame_snapshots', 'schema_migrations')")]
        for table in tables:
            name = sql.Identifier(table)
            cols = sql.SQL(",").join(sql.Identifier(r[0]) for r in src.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'cpbl' AND table_name = %s "
                "AND is_generated = 'NEVER' ORDER BY ordinal_position", (table,)))
            dst.execute(sql.SQL("DELETE FROM cpbl.{}").format(name))
            with src.cursor().copy(sql.SQL("COPY cpbl.{} ({}) TO STDOUT").format(name, cols)) as out, \
                    dst.cursor().copy(sql.SQL("COPY cpbl.{} ({}) FROM STDIN").format(name, cols)) as into:
                for block in out:
                    into.write(block)
            copied += 1
    return {"tables_restored": copied}


def serve(port: int, today: date | None) -> None:
    """只在本機本行程顯示演練列；``--today`` 讓勝率端點把該日的比賽當成未來場次。"""
    import uvicorn

    from cpbl.api.main import app
    from cpbl.api.routers import outcome
    from cpbl.pregame import view

    view.rehearsal_visible = lambda: True
    if today is not None:
        outcome.date = type("RehearsalDate", (date,), {"today": classmethod(lambda _cls: today)})
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("truncate")
    p.add_argument("--before", type=date.fromisoformat, required=True)
    p.add_argument("--source", help="先從這個完整庫放回全部資料再截（重播到較晚的時點用）")
    p.add_argument("--at", type=_instant, required=True)
    p = sub.add_parser("publish")
    p.add_argument("--at", type=_instant, required=True)
    p.add_argument("--probability-url")
    p = sub.add_parser("set-starters")
    p.add_argument("--game", type=int, required=True)
    p.add_argument("--at", type=_instant, required=True)
    p.add_argument("--away")
    p.add_argument("--home")
    p = sub.add_parser("restore")
    p.add_argument("--source", required=True)
    p = sub.add_parser("serve")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--today", type=date.fromisoformat)
    args = parser.parse_args(argv)
    publisher.assert_rehearsal_database(settings.database_url)
    code = 0
    if args.command == "truncate":
        out = (restore(args.source) if args.source else {}) | truncate(args.before, args.at)
    elif args.command == "publish":
        code, out = publish(args.at, args.probability_url)
    elif args.command == "set-starters":
        out = set_starters(args.game, args.at, args.away, args.home)
    elif args.command == "restore":
        out = restore(args.source)
    else:
        serve(args.port, args.today)
        return 0
    print(json.dumps(out, ensure_ascii=False, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())
