"""賽前看點發布端的唯讀查詢（#396；只 SELECT，呼叫端已開好 REPEATABLE READ READ ONLY 交易）。

截止條件：本模組所有比賽資料都以 ``game_date < target_date`` 為界（同日雙重賽的第二場也不含第一場），
⛔ 不依賴「現在庫裡剛好還沒有」。唯一沒有日期欄的來源是生涯對戰、球季總表與勝率——正式發布讀的是當下現況，
靠「同隊同日另一場有開打的證據、或到了它的開賽時刻，這一場就不再發布」來維持只含賽日之前的資料；歷史演練
必須先把這幾張表截到該日（``scripts/pregame_rehearsal.py``）。

⛔ 這個停止條件有已知漏洞，不能當成「讀到的必為賽日之前的資料」的保證。需求方接受四項已知限制、不改行為
（裁定：https://github.com/ruan6047/cpbl-analytics/issues/396#issuecomment-7966061863）：
R3-1 見 :func:`_same_day_games`、R3-2 見 ``rules.freeze_instant``、R3-3 見 ``publisher._any_live_started``、
R3-4 見 ``publisher._publish_one``。

完賽條件：戰績、近況、缺口、救援中繼與牛棚覆蓋都用 :data:`_DONE` 的口徑（官方目前標保留的不算）。只有兩處刻意
不同：列出後援投手與讀登板球數只問「有沒有投過」，完整與否由覆蓋判定標示。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from cpbl.api.helpers import OFFICIAL_SCHEDULE_ORDER_BY, _dicts, official_status
from cpbl.api.matchups import load_insight_universe
from cpbl.completion import completed_games_sql_with_evidence
from cpbl.coverage import taipei_date
from cpbl.ingest.matchup_store import data_through
from cpbl.models.as_of import accumulate_records
from cpbl.models.matchup_insights import evaluate_pairs
from cpbl.playoffs import watch_reader as wr
from cpbl.playoffs.watch_rules import Appearance, bullpen_load
from cpbl.pregame import rules

KIND = "A"
#: 負荷含二軍登板；列名只看一軍例行賽。
LOAD_KINDS = ("A", "D")
#: 生涯對戰母體（與 ``/matchups`` 的 career 範圍相同）。
_CAREER = 9999

#: 官方目前標「保留」（中止、還沒續完）。
_SUSPENDED = f"""COALESCE((SELECT r.raw_game_result FROM cpbl.game_schedule_status_revisions r
             WHERE r.year = g.year AND r.kind_code = g.kind_code AND r.game_sno = g.game_sno
             ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY} LIMIT 1), '') = '2'"""
#: 共用完成判定會把保留賽的部分比分當成結果（續賽日公布前比賽日仍是原日期），這裡另外排除。
_DONE = f"""({completed_games_sql_with_evidence("g", "%(as_of)s")} AND NOT {_SUSPENDED})"""
#: 有比分、box 或逐打席。用同一套完成判定，日期界線刻意放到選場上限：保留賽帶著部分比分改排到明天，也算已開打。
_PLAYED = f"""(COALESCE({completed_games_sql_with_evidence("g", "%(hi)s")}, FALSE)
             OR EXISTS (SELECT 1 FROM cpbl.batting_gamelog b
                         WHERE b.year = g.year AND b.kind_code = g.kind_code AND b.game_sno = g.game_sno)
             OR EXISTS (SELECT 1 FROM cpbl.pitching_gamelog p
                         WHERE p.year = g.year AND p.kind_code = g.kind_code AND p.game_sno = g.game_sno)
             OR EXISTS (SELECT 1 FROM cpbl.game_livelog l
                         WHERE l.year = g.year AND l.kind_code = g.kind_code AND l.game_sno = g.game_sno))"""

# 選場：還沒有比分、box、逐打席的一軍例行賽。官方狀態與開賽時刻另由 :func:`read_targets` 判。
_TARGET_SQL = f"""
    SELECT g.year, g.kind_code, g.game_sno, g.game_date, g.venue, g.delay_kind,
           g.away_team_code, g.away_team_name, g.home_team_code, g.home_team_name,
           {_PLAYED} AS played
      FROM cpbl.games g
     WHERE g.kind_code = 'A' AND g.game_date BETWEEN %(lo)s AND %(hi)s
     ORDER BY g.game_date, g.game_sno
"""

_SCHEDULE_SQL = f"""
    SELECT raw_present_status, raw_game_result, raw_game_date, payload_hash, fetched_at, last_seen_at,
           raw_payload->>'PreExeDate' AS pre_exe_date, raw_payload->>'IsPlayBall' AS is_play_ball,
           raw_payload->>'VisitingTeamCode' AS visiting_team_code,
           raw_payload->>'HomeTeamCode' AS home_team_code
      FROM cpbl.game_schedule_status_revisions
     WHERE year = %(year)s AND kind_code = %(kind)s AND game_sno = %(sno)s
     ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY}
"""

# 同隊同日的其他場：比賽日是當天、保留賽在當天開打過，或官方已改到當天而 games 還沒更新。
_SAME_DAY_SQL = f"""
    SELECT g.game_sno, g.game_date, g.orig_date, g.delay_kind, {_PLAYED} AS played FROM cpbl.games g
     WHERE g.year = %(year)s AND g.kind_code = 'A' AND g.game_sno <> %(sno)s
       AND (g.away_team_code = ANY(%(teams)s) OR g.home_team_code = ANY(%(teams)s))
       AND (g.game_date = %(target)s OR (g.delay_kind = '保留' AND g.orig_date = %(target)s)
            OR (SELECT r.raw_game_date FROM cpbl.game_schedule_status_revisions r
                 WHERE r.year = g.year AND r.kind_code = g.kind_code AND r.game_sno = g.game_sno
                 ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY} LIMIT 1) = %(target)s)
     ORDER BY g.game_sno
"""

_PRIOR_SQL = f"""
    SELECT g.game_sno, g.game_date, g.away_team_code, g.home_team_code, g.away_score, g.home_score,
           COALESCE({_DONE}, FALSE) AS completed, s.raw_game_result,
           (SELECT count(DISTINCT p.visiting_home_type) FROM cpbl.pitching_gamelog p
             WHERE p.year = g.year AND p.kind_code = g.kind_code AND p.game_sno = g.game_sno) = 2
           AND (SELECT count(DISTINCT b.visiting_home_type) FROM cpbl.batting_gamelog b
             WHERE b.year = g.year AND b.kind_code = g.kind_code AND b.game_sno = g.game_sno) = 2 AS box_ready
      FROM cpbl.games g
      LEFT JOIN LATERAL (
           SELECT raw_game_result FROM cpbl.game_schedule_status_revisions r
            WHERE r.year = g.year AND r.kind_code = g.kind_code AND r.game_sno = g.game_sno
            ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY} LIMIT 1) s ON TRUE
     WHERE g.year = %(year)s AND g.kind_code = 'A' AND g.game_date < %(target)s
       AND (g.away_team_code = ANY(%(teams)s) OR g.home_team_code = ANY(%(teams)s))
     ORDER BY g.game_date, g.game_sno
"""

_BATTING_SQL = f"""
    SELECT b.hitter_acnt, b.hitter_name, b.visiting_home_type, b.game_sno, g.game_date,
           b.plate_appearances, b.at_bats, b.hits, b.bb, b.hbp, b.sac_fly, b.total_bases, b.home_runs
      FROM cpbl.batting_gamelog b
      JOIN cpbl.games g ON g.year = b.year AND g.kind_code = b.kind_code AND g.game_sno = b.game_sno
     WHERE b.year = %(year)s AND b.kind_code = 'A' AND g.game_date < %(target)s AND {_DONE}
       AND (b.game_sno = ANY(%(snos)s) OR b.hitter_acnt = ANY(%(ids)s))
     ORDER BY g.game_date, g.game_sno
"""

# 列名只看「投過沒有」：保留賽中止前投過的人也要列出，那天的覆蓋會讓他標未知。
_RELIEF_SQL = """
    SELECT p.pitcher_acnt, p.pitcher_name,
           CASE p.visiting_home_type WHEN '1' THEN g.away_team_code ELSE g.home_team_code END AS team_code
      FROM cpbl.pitching_gamelog p
      JOIN cpbl.games g ON g.year = p.year AND g.kind_code = p.kind_code AND g.game_sno = p.game_sno
     WHERE p.year = %(year)s AND p.kind_code = 'A' AND p.role_type IS DISTINCT FROM '先發'
       AND ((g.game_date < %(target)s AND g.game_date >= %(lo)s)
            OR (g.delay_kind = '保留' AND g.orig_date < %(target)s AND g.orig_date >= %(lo)s))
       AND (g.away_team_code = ANY(%(teams)s) OR g.home_team_code = ANY(%(teams)s))
     ORDER BY g.game_date, g.game_sno
"""

# 救援取官方逐場旗標（⛔ 不用 games.closer_id：2026 少 4 次）；中繼取 box 的中繼點。
_SAVES_HOLDS_SQL = f"""
    SELECT p.pitcher_acnt, count(*) FILTER (WHERE f.is_save_ok) AS saves,
           COALESCE(sum(p.relief_point), 0) AS holds
      FROM cpbl.pitching_gamelog p
      JOIN cpbl.games g ON g.year = p.year AND g.kind_code = p.kind_code AND g.game_sno = p.game_sno
      LEFT JOIN cpbl.pitching_game_flags f ON f.year = p.year AND f.kind_code = p.kind_code
           AND f.game_sno = p.game_sno AND f.pitcher_acnt = p.pitcher_acnt
     WHERE p.year = %(year)s AND p.kind_code = 'A' AND p.pitcher_acnt = ANY(%(ids)s)
       AND g.game_date < %(target)s AND {_DONE}
     GROUP BY p.pitcher_acnt
"""

_PAIR_PA_SQL = """
    SELECT hitter_acnt, sum(plate_appearances) FROM cpbl.batter_pitcher_matchups
     WHERE kind_code = 'A' AND year = %(year)s AND pitcher_acnt = %(pitcher)s
     GROUP BY hitter_acnt
"""

# 姓名：本季登錄名 → players 主檔（與 /matchups、球員頁同一順序）；都沒有才用逐場列的名字。
# 官方季表會在名字前加 ``#``／``*`` 註記（例：已註銷登錄），不是名字的一部分，顯示前去掉。
_NAMES_SQL = """
    SELECT a.id, COALESCE(
             (SELECT name FROM cpbl.batting_current WHERE year = %(year)s AND player_id = a.id
                 AND name IS NOT NULL LIMIT 1),
             (SELECT name FROM cpbl.pitching_current WHERE year = %(year)s AND player_id = a.id
                 AND name IS NOT NULL LIMIT 1),
             (SELECT name FROM cpbl.players WHERE id = a.id)) AS name
      FROM unnest(%(ids)s::text[]) AS a(id)
"""

#: 輸入指紋的來源：(名稱, 列來源與條件, 計入的內容)。內容沒變就不重算、不載入對決母體；時間戳一律不計。
#: ⛔ 算內容時多讀一張表就要加進來，漏了會讓舊版一路留到開打。測試只核對表名，不核對列範圍，也不保證內容真的
#: 是用這一刻的資料算的（對決母體有行程內快取，見 ``publisher._publish_one`` 的已知限制 R3-4）。
_FINGERPRINT_SOURCES = (
    ("games", "cpbl.games t WHERE year = %(year)s AND kind_code IN ('A', 'D')", "to_jsonb(t)"),
    # 只取完賽判定用得到的官方目前狀態；列的內容不變、只是換成另一列生效時也看得出來。
    ("official_status", f"""(SELECT DISTINCT ON (kind_code, game_sno) kind_code, game_sno, raw_present_status, raw_game_result
                               FROM cpbl.game_schedule_status_revisions
                              WHERE year = %(year)s AND kind_code IN ('A', 'D')
                              ORDER BY kind_code, game_sno, {OFFICIAL_SCHEDULE_ORDER_BY}) t""", "to_jsonb(t)"),
    ("game_completion_evidence", "cpbl.game_completion_evidence t WHERE year = %(year)s AND kind_code IN ('A', 'D')",
     "jsonb_build_array(kind_code, game_sno)"),
    ("batting_gamelog", "cpbl.batting_gamelog t WHERE year = %(year)s AND kind_code = 'A'", "to_jsonb(t)"),
    ("pitching_gamelog", "cpbl.pitching_gamelog t WHERE year = %(year)s AND kind_code IN ('A', 'D')", "to_jsonb(t)"),
    ("pitching_game_flags", "cpbl.pitching_game_flags t WHERE year = %(year)s AND kind_code = 'A'",
     "to_jsonb(t) - 'source_fetched_at'"),
    ("batting_current", "cpbl.batting_current t WHERE year = %(year)s", "to_jsonb(t)"),
    ("pitching_current", "cpbl.pitching_current t WHERE year = %(year)s", "to_jsonb(t)"),
    ("batter_pitcher_matchups", "cpbl.batter_pitcher_matchups t WHERE year = 9999 AND kind_code = 'A'",
     "to_jsonb(t) - 'updated_at'"),
    ("batting_seasons", "cpbl.batting_seasons t", "to_jsonb(t)"),
    ("pitching_seasons", "cpbl.pitching_seasons t", "to_jsonb(t)"),
    ("players", "cpbl.players t", "jsonb_build_array(id, name)"),
)


def _index(rows: Iterable[tuple]) -> dict:
    return {r[0]: r[1] for r in rows}


# —— 選場 ————————————————————————————————————————————————————


def _official_rows(cur, year: int, kind: str, sno: int) -> list[dict]:
    cur.execute(_SCHEDULE_SQL, {"year": year, "kind": kind, "sno": sno})
    return _dicts(cur)


def _same_day_games(cur, game: dict, hi: date) -> list[dict]:
    """同隊同日其他場 → ``{game_sno, started, freeze}``；官方標延賽的那天沒打，不列。

    ⛔ 不猜哪一場先打：任一場已有開打的證據，這一場的資料就可能含當天結果。
    今天是續賽日時，先前的部分比分與「保留」是上次留下的，不是今天開打的證據。

    已知限制 R3-1（需求方接受，https://github.com/ruan6047/cpbl-analytics/issues/396#issuecomment-7966061863）：是否延賽只看
    當天最後看到的列，不分是不是官方目前那列，而且先於開打證據判斷。另一場已開打，但又較晚看到一筆非現行的
    當天延賽列時，整場會被略過，它的凍結時刻與 live 都不再查；這一場可能在另一場開打後仍發布，把開打後的內容
    存成「賽前」且永久保留。只在同隊同日兩場時會發生。
    """
    day = game["game_date"]
    cur.execute(_SAME_DAY_SQL, _params(game, sno=game["game_sno"], hi=hi))
    out = []
    for g in _dicts(cur):
        rows = [r for r in _official_rows(cur, game["year"], game["kind_code"], g["game_sno"]) if r["raw_game_date"] == day]
        newest = max((r["last_seen_at"] for r in rows), default=None)
        results = {str(r["raw_game_result"] or "") for r in rows if r["last_seen_at"] == newest}
        if results == {"1"}:
            continue
        resuming = g["delay_kind"] == "保留" and g["game_date"] == day and (g["orig_date"] or day) < day
        played = g["played"] or g["delay_kind"] == "保留" or "2" in results
        started = _play_ball(rows) or "0" in results or (played and not resuming)
        out.append({"game_sno": g["game_sno"], "started": started, "freeze": rules.freeze_instant(rows, day)})
    return out


def _play_ball(rows: Iterable[dict]) -> bool:
    """官方曾標開打；之後又看到「未開打」的列也算（分不清先後時當成已開打）。"""
    return any(r["is_play_ball"] == "Y" for r in rows)


def read_targets(cur, now: datetime) -> tuple[list[dict], list[dict]]:
    """→ (可發布的候選場, 略過的場與原因)。只做輕量查詢；時間窗與開賽與否由 ``rules.publish_gate`` 判。

    ``start``＝官方目前的開賽時刻（只保存）；``freeze``＝凍結時刻，發布與寫入都以它為界：這一場當天有效過的
    最早開賽時刻，與同隊同日其他場的凍結時刻，取最早的一個。``same_day``＝同隊同日其他場的場號（呼叫端連同這一場
    一起查 live 開打訊號）。
    """
    today = taipei_date(now)
    hi = today + timedelta(days=2)
    cur.execute(_TARGET_SQL, {"lo": today, "hi": hi})
    targets, skipped = [], []
    for g in _dicts(cur):
        rows = _official_rows(cur, g["year"], g["kind_code"], g["game_sno"])
        status, row = official_status(rows)
        start = rules.start_instant((row or {}).get("pre_exe_date"))
        freezes: list[datetime | None] = []
        others: list[dict] = []
        reason = None
        if g["played"]:
            reason = "already_played"
        elif g["delay_kind"] == "保留":
            reason = "suspended_game"
        elif status != "scheduled" or row is None:
            reason = f"official_{status}"
        elif _play_ball(r for r in rows if r["raw_game_date"] == g["game_date"]):
            reason = "already_started"
        elif row["raw_game_date"] != g["game_date"] or [row["visiting_team_code"], row["home_team_code"]] != [
                g["away_team_code"], g["home_team_code"]]:
            reason = "schedule_mismatch"
        elif start is None or start.date() != g["game_date"]:
            reason = "start_time_unknown"
        else:
            own = rules.freeze_instant(rows, g["game_date"])
            others = _same_day_games(cur, g, hi)
            freezes = [own, *(o["freeze"] for o in others)]
            if own is None:
                reason = "start_time_unknown"
            elif any(o["started"] for o in others):
                reason = "same_day_game_started"
            elif None in freezes:
                reason = "same_day_game_time_unknown"
        if reason or row is None:
            skipped.append({"game_sno": g["game_sno"], "game_date": g["game_date"].isoformat(), "reason": reason})
            continue
        targets.append({**g, "start": start, "freeze": min(f for f in freezes if f),
                        "same_day": [o["game_sno"] for o in others], "schedule_hash": row["payload_hash"],
                        "schedule_seen_at": row["last_seen_at"]})
    return targets, skipped


def read_prior_games(cur, target: dict) -> list[dict]:
    cur.execute(_PRIOR_SQL, _params(target))
    return _dicts(cur)


def read_starters(cur, target: dict) -> list[dict]:
    """官方先發（客、主）；狀態、更換與撤回的判定全部重用季後賽同一套規則。⛔ 不讀 ``games.*_starter_id``。"""
    cur.execute(wr.OFFICIAL_SCHEDULE_SQL, {"year": target["year"], "kind": KIND, "sno": target["game_sno"]})
    rows = _dicts(cur)
    _, current = official_status(rows)
    ids = [a for a in ((current or {}).get("visiting_pitcher_acnt"), (current or {}).get("home_pitcher_acnt")) if a]
    names: dict[str, dict] = {}
    if ids:
        cur.execute(wr.STARTER_NAMES_SQL, {"ids": ids})
        names = {r["acnt"]: r for r in _dicts(cur)}
    return wr.official_starters(rows, target_date=target["game_date"], teams=teams_of(target), names=names)[0]


def read_fingerprint(cur, year: int) -> str:
    """全部輸入表的內容摘要。與場次無關，同一次執行只算一次。"""
    parts = []
    for name, source, body in _FINGERPRINT_SOURCES:
        cur.execute(f"SELECT count(*), COALESCE(sum(hashtextextended(({body})::text, 0)::numeric), 0) FROM {source}",
                    {"year": year})
        n, digest = cur.fetchone()
        parts.append(f"{name}:{n}:{digest}")
    return "|".join(parts)


def latest_version(cur, target: dict) -> dict | None:
    cur.execute("""SELECT version, target_game_date, content_hash, payload->>'input_fingerprint' AS input_fingerprint,
                          payload->'win_probability' AS win_probability
                     FROM cpbl.pregame_snapshots
                    WHERE year = %s AND kind_code = %s AND game_sno = %s ORDER BY version DESC LIMIT 1""",
                (target["year"], KIND, target["game_sno"]))
    rows = _dicts(cur)
    return rows[0] if rows else None


# —— 內容 ————————————————————————————————————————————————————


def teams_of(target: dict) -> list[str]:
    return [target["away_team_code"], target["home_team_code"]]


def _params(target: dict, **extra: Any) -> dict:
    day: date = target["game_date"]
    return {"year": target["year"], "target": day, "as_of": day - timedelta(days=1), "teams": teams_of(target),
            **extra}


def _team_of(row: dict, games: dict[int, dict]) -> str:
    g = games[row["game_sno"]]
    return g["away_team_code"] if row["visiting_home_type"] == "1" else g["home_team_code"]


def read_names(cur, year: int, ids: Iterable[str]) -> dict[str, str]:
    cur.execute(_NAMES_SQL, {"year": year, "ids": sorted(set(ids))})
    return {pid: name.lstrip("#*") for pid, name in cur.fetchall() if name}


def read_hitters(cur, target: dict, prior: Sequence[dict]) -> dict[str, dict[str, list[dict]]]:
    """每隊候選打者（球隊近 5 場完賽有打席者）→ 該員本季在比賽日之前的逐場列，舊到新、跨隊合計。"""
    done = [g for g in prior if g["completed"]]
    recent = {t: [g for g in done if t in (g["away_team_code"], g["home_team_code"])][-rules.CANDIDATE_TEAM_GAMES:]
              for t in teams_of(target)}
    games = {g["game_sno"]: g for games in recent.values() for g in games}
    cur.execute(_BATTING_SQL, _params(target, snos=list(games), ids=[]))
    who: dict[str, dict[str, None]] = {t: {} for t in recent}
    for r in _dicts(cur):
        if (r["plate_appearances"] or 0) > 0:
            team = _team_of(r, games)
            if team in who and games[r["game_sno"]] in recent[team]:
                who[team][r["hitter_acnt"]] = None
    ids = sorted({p for members in who.values() for p in members})
    cur.execute(_BATTING_SQL, _params(target, snos=[], ids=ids))
    by_hitter: dict[str, list[dict]] = defaultdict(list)
    for r in _dicts(cur):
        by_hitter[r["hitter_acnt"]].append(r)
    return {t: {p: by_hitter[p] for p in members} for t, members in who.items()}


def read_bullpens(cur, target: dict) -> dict[str, dict]:
    """每隊 → ``{pitchers, days}``：近 7 日曆日有一軍後援出賽者與其燈號（登板與覆蓋都截到前一天）。"""
    day: date = target["game_date"]
    teams = teams_of(target)
    cur.execute(_RELIEF_SQL, _params(target, lo=day - timedelta(days=rules.BULLPEN_DAYS)))
    who: dict[str, dict[str, str]] = {t: {} for t in teams}
    for r in _dicts(cur):
        if r["team_code"] in who:
            who[r["team_code"]][r["pitcher_acnt"]] = r["pitcher_name"]
    ids = sorted({p for members in who.values() for p in members})

    cur.execute(_SAVES_HOLDS_SQL, _params(target, ids=ids))
    counts = {r["pitcher_acnt"]: r for r in _dicts(cur)}
    cur.execute(wr.APPEARANCES_SQL, {"year": target["year"], "kinds": list(LOAD_KINDS), "ids": ids})
    apps: dict[str, list[Appearance]] = defaultdict(list)
    for r in _dicts(cur):
        a = wr.appearance_of(r)
        if _before(a, day):
            apps[r["pitcher_acnt"]].append(a)
    codes = [c for t in teams for c in (t, wr.farm_code(t)) if c]
    cur.execute(wr.WINDOW_GAMES_SQL, {"kinds": list(LOAD_KINDS), "teams": codes, "as_of": day - timedelta(days=1),
                                      "lo": day - timedelta(days=3), "hi": day - timedelta(days=1)})
    window = [g for g in (_as_done(cur, g) for g in _dicts(cur)) if not _rained_out(cur, g)]
    names = read_names(cur, target["year"], ids)
    out = {}
    for t in teams:
        cov = {day - timedelta(days=k): wr.day_coverage(
            t, day - timedelta(days=k), window, target_key=(target["year"], KIND, target["game_sno"]),
            target_date=day, target_status="scheduled") for k in range(4)}
        out[t] = rules.bullpen_items(
            {"player_id": p, "name": names.get(p) or n, "saves": int((counts.get(p) or {}).get("saves") or 0),
             "holds": int((counts.get(p) or {}).get("holds") or 0), "load": bullpen_load(day, apps[p], cov)}
            for p, n in who[t].items())
    return out


def _as_done(cur, game: dict) -> dict:
    """窗口場次由季後賽共用的查詢讀出，保留賽的部分比分在那裡算完賽；改成與 :data:`_DONE` 相同的口徑。"""
    if game["completed"]:
        _, row = official_status(_official_rows(cur, game["year"], game["kind_code"], game["game_sno"]))
        return {**game, "completed": str((row or {}).get("raw_game_result") or "") != "2"}
    return game


def _rained_out(cur, game: dict) -> bool:
    """官方已宣告延賽、沒有任何投球紀錄 ⇒ 那天沒打，是有證據的 0。

    補賽日公布前，``games`` 的日期仍停在原定日；不排除的話兩隊整天會變成「未知」。
    """
    if game["completed"] or game["box_away"] or game["box_home"]:
        return False
    return official_status(_official_rows(cur, game["year"], game["kind_code"], game["game_sno"]))[0] == "postponed"


def _before(a: Appearance, day: date) -> bool:
    """這筆登板可能發生在比賽日之前。日期可信時直接比；保留賽看候選日；完全沒有日期證據的保留給規則層判未知。"""
    if a.date_trusted and a.date is not None:
        return a.date < day
    return not a.possible_dates or min(a.possible_dates) < day


def read_matchups(cur, target: dict, starters: Sequence[dict], hitters: dict[str, dict],
                  names: dict[str, str]) -> list[dict]:
    """客隊先發對主隊候選打者、主隊先發對客隊候選打者。先發未公布的一側只留狀態；沒有任何先發就不載入母體。"""
    away, home = teams_of(target)
    out = []
    universe = None
    by_pitcher: dict[str, list] = defaultdict(list)
    hitter_seen: Counter[str] = Counter()
    for starter, opponent in zip(starters, (home, away), strict=True):
        side = {"pitcher_team_code": starter["team_code"], "opponent_team_code": opponent,
                "pitcher": {k: starter[k] for k in ("player_id", "name", "text", "status", "classification")},
                "pitcher_coverage": None, "items": [], "reason": None}
        out.append(side)
        pid = starter["player_id"]
        if pid is None:
            side["reason"] = "starter_pending"
            continue
        if universe is None:
            universe = load_insight_universe(cur, KIND, _CAREER, _CAREER)
            for pair in universe.pairs:
                by_pitcher[pair.pitcher_id].append(pair)
                hitter_seen[pair.hitter_id] += pair.line.opportunities
        if universe.hyper is None:  # 先驗無法可靠估計 ⇒ 不列任何組合（與 /matchups 同樣 fail-closed）
            side["reason"] = "prior_unavailable"
            continue
        official = universe.pitcher_opps.get(pid, 0)
        coverage = sum(p.line.opportunities for p in by_pitcher[pid]) / official if official else 0.0
        side["pitcher_coverage"] = round(coverage, 4)
        if coverage < rules.PREGAME_COVERAGE_GATE:
            side["reason"] = "coverage_low"
            continue
        pairs = [p for p in by_pitcher[pid] if p.hitter_id in hitters[opponent]]
        cur.execute(_PAIR_PA_SQL, {"year": _CAREER, "pitcher": pid})
        side["items"] = rules.matchup_items(
            evaluate_pairs(pairs, role="pitching", contexts=universe.contexts, hyper=universe.hyper),
            pitcher_coverage=coverage,
            hitter_coverage={p.hitter_id: hitter_seen[p.hitter_id] / total
                             for p in pairs if (total := universe.hitter_opps.get(p.hitter_id, 0))},
            plate_appearances={h: int(n) for h, n in _index(cur.fetchall()).items() if n}, names=names)
    return out


def read_sources(cur, target: dict) -> dict:
    """各來源的資料時間（只供稽核與畫面標示，不參與版本判定）。"""
    cur.execute("""SELECT (SELECT max(refreshed_at) FROM cpbl.refresh_log WHERE ok) AS last_refresh_at,
                          (SELECT max(updated_at) FROM cpbl.batter_pitcher_matchups
                            WHERE year = 9999 AND kind_code = 'A') AS matchups_updated_at,
                          (SELECT max(source_fetched_at) FROM cpbl.pitching_game_flags
                            WHERE year = %(year)s AND kind_code = 'A') AS pitching_flags_fetched_at""",
                {"year": target["year"]})
    row = _dicts(cur)[0]
    through = data_through(cur).get(KIND)  # 例行賽對戰含到哪一天的比賽；發布當下的值，之後不變
    return {**{k: v.isoformat() if v else None for k, v in row.items()},
            "matchups_through": through.isoformat() if through else None,
            "schedule_seen_at": target["schedule_seen_at"].isoformat() if target["schedule_seen_at"] else None,
            "schedule_hash": target["schedule_hash"]}


def read_content(cur, target: dict, prior: Sequence[dict], starters: Sequence[dict]) -> dict:
    """組出看點內容（不含時間戳、指紋、勝率與規則版本）。"""
    teams = teams_of(target)
    hitters = read_hitters(cur, target, prior)
    snapshot_names = {p: rows[-1]["hitter_name"] for members in hitters.values() for p, rows in members.items()}
    names = snapshot_names | read_names(cur, target["year"], snapshot_names)
    # 與其他欄位同一批已完賽比賽：同日雙重賽的第一場、還沒續完的保留賽都不計。
    records = accumulate_records([(g["home_team_code"], g["away_team_code"], g["home_score"], g["away_score"])
                                  for g in prior if g["completed"]], teams)
    bullpens = read_bullpens(cur, target)
    out_teams = []
    for side, code in zip(("away", "home"), teams, strict=True):
        done = [g for g in prior if g["completed"] and g["box_ready"]
                and code in (g["away_team_code"], g["home_team_code"])]
        out_teams.append({
            "side": side, "team_code": code, "team_name": target[f"{side}_team_name"],
            "record": records.get(code),
            "data_through": {"game_date": done[-1]["game_date"].isoformat(), "game_sno": done[-1]["game_sno"]}
            if done else None,
            "candidates": [{"player_id": p, "name": names.get(p) or p} for p in sorted(hitters[code])],
            "form": rules.form_items(hitters[code], names),
            "bullpen": bullpens[code],
        })
    return {
        "game": {"year": target["year"], "kind_code": KIND, "game_sno": target["game_sno"],
                 "game_date": target["game_date"].isoformat()},
        "data_through": max((t["data_through"]["game_date"] for t in out_teams if t["data_through"]), default=None),
        "teams": out_teams,
        "matchups": read_matchups(cur, target, starters, hitters, names),
        "gaps": rules.prior_gaps(prior, teams),
    }
