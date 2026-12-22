"""#396 賽前看點的保存、發布與讀取：只在**自行擁有的隔離 Postgres** 執行。

以 ``CPBL_ISOLATED_TEST_DSN`` 的伺服器另建一個庫名含 ``rehearsal`` 的拋棄式資料庫（演練注入時鐘只接受這種庫），
以真實 ``migrations/`` 建表，結束時整庫刪除；⛔ 不連共用本機庫或正式庫。未設 ⇒ skip（skip 不算通過）。

球員、比賽與成績都是**合成資料**，只驗截止條件、版本規則、不可變、讀取形狀與 ``/matchups`` 不受影響；
歷史場次的名單對照在 WP3 演練，⛔ 不以本檔代替。
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import conninfo, sql
from psycopg_pool import ConnectionPool

from cpbl import db
from cpbl.models.matchup_insights import CREDIBILITY_GATE
from cpbl.pregame import publisher, rules
from cpbl.pregame.publisher import Rehearsal, run_publish

TPE = ZoneInfo("Asia/Taipei")
ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "migrations" / "081_pregame_snapshots.sql"
AWAY, HOME, OTHER = "AAA011", "ACN011", "ADD011"
DAY = date(2026, 8, 10)
START = datetime(2026, 8, 10, 18, 35, tzinfo=TPE)
NOON = datetime(2026, 8, 10, 12, 5, tzinfo=TPE)
SNO = 100
HIT = {t: [f"{n}{i:09d}" for i in range(12)] for t, n in ((AWAY, 1), (HOME, 2))}
PIT = {AWAY: ["3000000000", "3000000001"], HOME: ["4000000000", "4000000001"]}
RELIEF = {AWAY: "3000000009", HOME: "4000000009"}


@pytest.fixture(scope="module")
def dsn():
    base = os.environ.get("CPBL_ISOLATED_TEST_DSN")
    if not base:
        pytest.skip("未設 CPBL_ISOLATED_TEST_DSN（自行擁有的隔離 Postgres）")
    name = f"cpbl396_rehearsal_test_{os.getpid()}"
    maintenance = conninfo.make_conninfo(base, dbname="postgres")
    with psycopg.connect(maintenance, autocommit=True) as c:
        c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield conninfo.make_conninfo(base, dbname=name)
    finally:
        with psycopg.connect(maintenance, autocommit=True) as c:
            c.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="module")
def migrated(dsn):
    with ConnectionPool(dsn, min_size=0, max_size=4, timeout=5, configure=db._configure) as p:
        old, db._pool = db._pool, p
        try:
            db.migrate()
        finally:
            db._pool = old
    return dsn


@pytest.fixture
def pg(migrated, monkeypatch):
    from cpbl.api import matchups

    with ConnectionPool(migrated, min_size=0, max_size=4, timeout=5, configure=db._configure) as p:
        monkeypatch.setattr(db, "_pool", p)
        monkeypatch.setattr(db.settings, "database_url", migrated)
        monkeypatch.setattr(matchups, "_universe_cache", {})
        with db.conn() as c:
            c.execute("SET session_replication_role = replica")
            c.execute("""TRUNCATE cpbl.games, cpbl.batting_gamelog, cpbl.pitching_gamelog, cpbl.pitching_game_flags,
                         cpbl.game_schedule_status_revisions, cpbl.batter_pitcher_matchups, cpbl.batting_seasons,
                         cpbl.pitching_seasons, cpbl.batting_current, cpbl.pitching_current, cpbl.game_livelog,
                         cpbl.game_plate_appearances, cpbl.game_recap_builds, cpbl.players, cpbl.game_completion_evidence,
                         cpbl.pregame_snapshots, cpbl.game_features CASCADE""")
            c.execute("SET session_replication_role = origin")
            _seed(c)
        yield p


# —— 合成資料 ————————————————————————————————————————————————


def _schedule(c, sno, day, *, away=AWAY, home=HOME, at="18:35:00", result="", starters=("", ""), seen=NOON, tag="",
              present=1, play_ball="N", last=None, kind="A"):
    payload = {"PreExeDate": f"{day}T{at}", "IsPlayBall": play_ball, "VisitingTeamCode": away, "HomeTeamCode": home,
               "VisitingPitcherAcnt": starters[0], "HomePitcherAcnt": starters[1]}
    c.execute("INSERT INTO cpbl.game_schedule_status_revisions (year, kind_code, game_sno, raw_present_status, "
              "raw_game_result, raw_game_date, payload_hash, raw_payload, fetched_at, last_seen_at) "
              "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
              (day.year, kind, sno, present, result, day, f"h{sno}{day}{at}{result}{starters}{play_ball}{home}{tag}", json.dumps(payload), seen, last or seen))


def _game(c, sno, day, *, away=AWAY, home=HOME, score=(0, 0), delay=None, orig=None, kind="A"):
    c.execute("INSERT INTO cpbl.games (year, kind_code, game_season_code, game_sno, game_date, away_team_code, "
              "away_team_name, home_team_code, home_team_name, away_score, home_score, delay_kind, orig_date) "
              "VALUES (%s,%s,'2',%s,%s,%s,'客隊',%s,'主隊',%s,%s,%s,%s)",
              (day.year, kind, sno, day, away, home, *score, delay, orig))


def _box(c, sno, *, hits=1, relief_pitches=12, roles=None, year=2026):
    for vht, team in (("1", AWAY), ("2", HOME)):
        for i, pid in enumerate(HIT[team]):
            role = (roles or {}).get(pid, "先發" if i < 9 else "代打")
            c.execute("INSERT INTO cpbl.batting_gamelog (year, kind_code, game_sno, hitter_acnt, hitter_name, "
                      "visiting_home_type, role_type, plate_appearances, at_bats, hits, singles, total_bases, home_runs, "
                      "bb, hbp, sac_fly) VALUES (%s,'A',%s,%s,%s,%s,%s,4,4,%s,%s,%s,0,0,0,0)",
                      (year, sno, pid, f"打者{pid[0]}-{i}", vht, role, hits, hits, hits))
        for pid, role, n in ((PIT[team][0], "先發", 90), (RELIEF[team], "最後一任", relief_pitches)):
            c.execute("INSERT INTO cpbl.pitching_gamelog (year, kind_code, game_sno, pitcher_acnt, pitcher_name, "
                      "visiting_home_type, role_type, pitch_cnt, inning_pitched_cnt, inning_pitched_div3, earned_runs, "
                      "relief_point) VALUES (%s,'A',%s,%s,%s,%s,%s,%s,1,1,0,%s)",
                      (year, sno, pid, f"投手{pid[0]}{pid[-1]}", vht, role, n, int(role != "先發")))


def _seed(c):
    """8 場完賽（8/1–8/8）＋目標場 100（8/10，先發未公布）＋足以估計先驗的對戰母體。"""
    for d in range(1, 9):
        _game(c, d, date(2026, 8, d), score=(3, 2) if d % 2 else (1, 4))
        _schedule(c, d, date(2026, 8, d), result="0")
        _box(c, d, hits=4 if d <= 4 else 0)
    c.execute("INSERT INTO cpbl.pitching_game_flags (year, kind_code, game_sno, pitcher_acnt, is_save_ok) "
              "VALUES (2026,'A',2,%s,TRUE)", (RELIEF[HOME],))
    _game(c, SNO, DAY)
    _schedule(c, SNO, DAY, seen=NOON - timedelta(days=1))
    for team, foe in ((AWAY, HOME), (HOME, AWAY)):
        for i, h in enumerate(HIT[team]):
            c.execute("INSERT INTO cpbl.players (id, name) VALUES (%s,%s)", (h, f"球員{h[0]}-{i}"))
            c.execute("INSERT INTO cpbl.batting_seasons (player_id, year, team_id, ab, h, b2, b3, hr, bb, ibb, hbp, sf) "
                      "VALUES (%s,2025,%s,130,36,0,0,0,0,0,0,0)", (h, team[:3]))
            for j, p in enumerate(PIT[foe]):
                hits = 15 + ((i * 7 + j * 5) % 11 - 5) * (1 + j)  # 第一位投手差距小，會落在 0.60–0.75
                c.execute("INSERT INTO cpbl.batter_pitcher_matchups (year, kind_code, hitter_acnt, pitcher_acnt, "
                          "hitter_name, pitcher_name, plate_appearances, at_bats, hits, singles, doubles, triples, "
                          "home_runs, total_bases, bb, ibb, hbp, sac_fly, sac_hit) "
                          "VALUES (9999,'A',%s,%s,'x','y',56,55,%s,%s,0,0,0,%s,0,0,0,0,1)", (h, p, hits, hits, hits))
        for p in PIT[team]:
            c.execute("INSERT INTO cpbl.players (id, name) VALUES (%s,%s)", (p, f"先發{p[0]}{p[-1]}"))
            c.execute("INSERT INTO cpbl.pitching_seasons (player_id, year, team_id, bf, h, hr, bb, ibb, hbp) "
                      "VALUES (%s,2025,%s,700,180,0,0,0,0)", (p, team[:3]))


def _probability(p=0.51, *, season=2026, sno=SNO, day=DAY, home="主隊", away="客隊", **output):
    """現役勝率端點一場的輸出（``fetch_win_probabilities`` 的形狀）。"""
    return {(season, sno): {"game_date": day.isoformat(), "home": home, "away": away, "home_win_probability": p, **output}}


def _run(now=NOON, probabilities=None, live_started=lambda _t: False):
    from cpbl.api import matchups

    matchups._universe_cache.clear()  # 正式每次是新行程；測試同行程要自己清
    code, out = run_publish(rehearsal=Rehearsal(now), env={}, live_started=live_started,
                            fetch_probabilities=lambda: probabilities or {})
    assert code == 0, out
    return next((g for g in out["games"] if g["game_sno"] == SNO), None) or next(
        (s for s in out["skipped"] if s["game_sno"] == SNO), None)


def _content(target, wrap=lambda cur: cur):
    """不經過選場，直接算這一場的內容。"""
    from cpbl.api import matchups

    matchups._universe_cache.clear()
    with db.conn() as c:
        cur = wrap(c.cursor())
        prior = publisher.reader.read_prior_games(cur, target)
        return publisher.reader.read_content(cur, target, prior, publisher.reader.read_starters(c.cursor(), target))


def _versions():
    with db.conn() as c:
        return c.execute("SELECT version, target_game_date, content_hash, payload, published_at "
                         "FROM cpbl.pregame_snapshots WHERE game_sno = %s ORDER BY version", (SNO,)).fetchall()


def _exec(statement, params=()):
    with db.conn() as c:
        c.execute(statement, params)


def _announce(starters, *, minutes=0, tag=""):
    with db.conn() as c:
        _schedule(c, SNO, DAY, starters=starters, seen=NOON + timedelta(minutes=minutes), tag=tag)


def _get(monkeypatch=None, sno=SNO, **params):
    from cpbl.api.main import app

    r = TestClient(app).get(f"/api/v1/games/{sno}/pregame", params={"season": 2026, "kind_code": "A", **params})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def visible(monkeypatch):
    """測試用時鐘寫入的列都是演練列；要驗讀取形狀時才打開。"""
    from cpbl.pregame import view

    monkeypatch.setattr(view, "rehearsal_visible", lambda: True)


# —— 表 ——————————————————————————————————————————————————————


def test_migration_is_idempotent(pg):
    with db.conn() as c:
        for _ in range(2):
            c.execute(MIGRATION.read_text(encoding="utf-8"))
    _run()
    with db.conn() as c:
        c.execute(MIGRATION.read_text(encoding="utf-8"))
    assert len(_versions()) == 1


@pytest.mark.parametrize("statement", [
    "UPDATE cpbl.pregame_snapshots SET payload = '{}'",
    "DELETE FROM cpbl.pregame_snapshots",
    "TRUNCATE cpbl.pregame_snapshots",
    """INSERT INTO cpbl.pregame_snapshots SELECT * FROM cpbl.pregame_snapshots
       ON CONFLICT (year, kind_code, game_sno, version) DO UPDATE SET payload = '{}'""",
])
def test_published_rows_cannot_change(pg, statement):
    _run()
    before = _versions()
    with pytest.raises(psycopg.errors.RestrictViolation):
        _exec(statement)
    assert _versions() == before


@pytest.mark.parametrize(("kind", "published"), [("C", NOON), ("A", START), ("A", START + timedelta(hours=1))])
def test_table_rejects_other_kinds_and_rows_at_or_after_start(pg, kind, published):
    with pytest.raises(psycopg.errors.CheckViolation):
        _exec("INSERT INTO cpbl.pregame_snapshots (year, kind_code, game_sno, version, target_game_date, "
              "scheduled_start_at, published_at, content_hash, payload) VALUES (2026,%s,1,1,%s,%s,%s,%s,'{}')",
              (kind, DAY, START, published, "a" * 64))


def test_database_clock_blocks_a_started_game_without_a_rehearsal_clock(pg):
    """正式寫入不帶時鐘：2026-08 的場次以資料庫現在時刻看早已開打，一列都寫不進去。"""
    target = {"year": 2026, "game_sno": SNO, "game_date": DAY, "start": START, "freeze": START}
    with db.conn() as c:
        assert publisher._insert(c.cursor(), target, version=1, digest="a" * 64, payload={}, clock=None) is False
    assert _versions() == []


def test_write_condition_uses_the_freeze_instant_not_the_official_start(pg):
    """當天延後 30 分鐘：官方開賽時刻還沒到，但已過原定時刻，一列都寫不進去。"""
    target = {"year": 2026, "game_sno": SNO, "game_date": DAY, "start": START + timedelta(minutes=30), "freeze": START}
    with db.conn() as c:
        for clock, wrote in ((START, False), (START - timedelta(seconds=1), True)):
            assert publisher._insert(c.cursor(), target, version=1, digest="a" * 64, payload={}, clock=clock) is wrote


# —— 內容與截止條件 ————————————————————————————————————————————


def test_first_version_content_before_starters(pg):
    out = _run(probabilities=_probability(0.51))
    assert (out["action"], out["version"]) == ("published", 1)
    p = _versions()[0][3]
    away, home = p["teams"]
    assert (away["record"], home["record"]) == ({"w": 4, "l": 4, "form": "4-4"}, {"w": 4, "l": 4, "form": "4-4"})
    assert p["data_through"] == "2026-08-08" and p["gaps"] == []
    assert len(away["candidates"]) == 12 and away["candidates"][0]["name"].startswith("球員")
    assert away["form"] == {"items": [], "early_season": True}  # 8 場 × 4 打席，還不到 100
    assert [(b["player_id"], b["saves"], b["holds"]) for b in home["bullpen"]] == [(RELIEF[HOME], 1, 8)]
    assert [d["offset"] for d in home["bullpen"][0]["load"]["days"]] == [3, 2, 1]
    assert [m["reason"] for m in p["matchups"]] == ["starter_pending", "starter_pending"]
    assert p["win_probability"] == {"home_win_probability": 0.51}
    assert p["rules"]["matchup"]["credibility_gate"] == 0.60 and p["rehearsal"] is True


def test_results_on_or_after_game_day_do_not_change_the_content(pg):
    """驗收 1：加進比賽日當天與之後的比賽，看點逐字相同（真實會發生：同日雙重賽、晚到的舊排程）。"""
    _announce((PIT[AWAY][0], PIT[HOME][0]))
    with db.conn() as c:
        target = publisher.reader.read_targets(c.cursor(), NOON)[0][0]
    before = _content(target)
    with db.conn() as c:
        for sno, d in ((8001, DAY), (8002, DAY + timedelta(days=1)), (8003, DAY + timedelta(days=30))):
            _schedule(c, sno, d, result="0")
            _game(c, sno, d, score=(20, 0))
            _box(c, sno, hits=4, relief_pitches=70)
    assert _content(target) == before
    assert _run()["reason"] == "same_day_game_started"  # 而且同日另一場已有結果，這一場根本不發


def test_bullpen_window_is_seven_days_before_the_game(pg):
    late = "3000000077"
    for sno, expected in ((3, True), (2, False)):  # 8/3＝7 天前；8/2＝8 天前
        with db.conn() as c:
            c.execute("UPDATE cpbl.pitching_gamelog SET pitcher_acnt = %s WHERE game_sno = %s AND pitcher_acnt = %s",
                      (late, sno, RELIEF[AWAY]))
        _run()
        ids = [b["player_id"] for b in _versions()[-1][3]["teams"][0]["bullpen"]]
        assert (late in ids) is expected
        _exec("UPDATE cpbl.pitching_gamelog SET pitcher_acnt = %s WHERE pitcher_acnt = %s", (RELIEF[AWAY], late))


@pytest.mark.parametrize(("result", "level"), [("1", "low"), ("", "unknown")])
def test_a_rained_out_day_counts_as_rest_but_an_unexplained_one_does_not(pg, result, level):
    """延賽宣告後、補賽日公布前，比賽日期仍停在原定日。"""
    with db.conn() as c:
        _game(c, 9, date(2026, 8, 9))
        _schedule(c, 9, date(2026, 8, 9), result=result)
    _run(START - timedelta(minutes=110))
    assert {b["load"]["level"] for b in _versions()[0][3]["teams"][0]["bullpen"]} == {level}


def test_official_name_marks_are_not_shown(pg):
    _exec("INSERT INTO cpbl.batting_current (year, player_id, name) VALUES (2026,%s,'#球員甲')", (HIT[AWAY][0],))
    _run()
    assert _versions()[0][3]["teams"][0]["candidates"][0]["name"] == "球員甲"


# —— 對決與 /matchups ————————————————————————————————————————————


def test_weak_pairs_appear_only_in_the_pregame_notes(pg):
    """同一組 0.60–0.75 的對位：賽前看點有列，``/matchups`` 端點沒列，端點門檻仍是 0.75。"""
    from cpbl.api.main import app

    _announce((PIT[AWAY][0], PIT[HOME][0]))
    _run()
    side = _versions()[-1][3]["matchups"][0]
    weak = [i for i in side["items"] if i["tier"] == "weak"]
    assert weak and all(0.60 <= i["credibility"] < CREDIBILITY_GATE for i in weak)
    assert all(i["plate_appearances"] == 56 and i["opportunities"] == 55 for i in side["items"])
    creds = [i["credibility"] for i in side["items"]]
    assert creds == sorted(creds, reverse=True) and min(creds) >= rules.PREGAME_CREDIBILITY_GATE

    r = TestClient(app).get(f"/api/v1/players/{side['pitcher']['player_id']}/matchups/insights",
                            params={"role": "pitching", "limit": 5})
    body = r.json()
    listed = {c["opp_id"] for c in body["advantages"] + body["disadvantages"]}
    assert body["method"]["credibility_gate"] == 0.75
    assert listed.isdisjoint(i["player_id"] for i in weak)


# —— 版本規則 ————————————————————————————————————————————————


def test_starters_announced_changed_and_retracted_make_new_versions(pg):
    """驗收 2：未公布 → 客隊先公布 → 兩隊 → 更換 → 撤回；每次一版，舊版逐字相同。"""
    a0, a1, h0 = PIT[AWAY][0], PIT[AWAY][1], PIT[HOME][0]
    stages = [None, (a0, ""), (a0, h0), (a1, h0), ("", h0)]
    kept: list = []
    for i, starters in enumerate(stages):
        if starters:
            _announce(starters, minutes=i)
        assert _run(NOON + timedelta(minutes=30 * i))["action"] == "published"
        rows = _versions()
        assert rows[:-1] == kept
        kept = rows
    pitchers = [[(m["pitcher"]["player_id"], m["pitcher"]["classification"], m["reason"]) for m in r[3]["matchups"]]
                for r in kept]
    assert pitchers[1] == [(a0, "announced", None), (None, "pending", "starter_pending")]
    assert pitchers[3][0] == (a1, "changed", None)
    assert pitchers[4][0] == (None, "retracted", "starter_pending")
    assert kept[4][3]["matchups"][0]["items"] == []
    assert _run(NOON + timedelta(hours=3))["action"] == "unchanged"


def test_a_b_a_makes_three_versions(pg):
    _run()
    _exec("UPDATE cpbl.pitching_gamelog SET pitch_cnt = 60 WHERE game_sno = 8 AND pitcher_acnt = %s", (RELIEF[AWAY],))
    _run()
    _exec("UPDATE cpbl.pitching_gamelog SET pitch_cnt = 12 WHERE game_sno = 8 AND pitcher_acnt = %s", (RELIEF[AWAY],))
    _run()
    rows = _versions()
    assert [r[0] for r in rows] == [1, 2, 3]
    assert rows[0][2] == rows[2][2] != rows[1][2]


def test_rerun_without_changes_skips_the_heavy_path(pg, monkeypatch):
    _run()

    def boom(*_a, **_k):
        raise AssertionError("內容沒變時不該重算")

    monkeypatch.setattr(publisher.reader, "read_content", boom)
    assert _run(NOON + timedelta(minutes=30)) == {"game_sno": SNO, "game_date": "2026-08-10", "action": "unchanged",
                                                  "version": 1}


def test_timestamps_alone_do_not_make_a_new_version(pg):
    _run()
    _exec("UPDATE cpbl.batter_pitcher_matchups SET updated_at = now() + interval '1 hour'")
    assert _run()["action"] == "unchanged"
    # 內容真的動了但看不到：重算後雜湊相同，也不出新版。
    _exec("UPDATE cpbl.batting_gamelog SET rbi = 9 WHERE game_sno = 1")
    assert _run()["action"] == "unchanged"
    assert len(_versions()) == 1


def _lose_last_box():
    """前一場（8/8）的主隊投手 box 沒進庫：兩隊都有缺口。"""
    _exec("DELETE FROM cpbl.pitching_gamelog WHERE game_sno = 8 AND visiting_home_type = '2'")


def test_gap_waits_only_until_noon_on_game_day(pg, visible):
    _lose_last_box()
    noon = START.replace(hour=12, minute=0)
    assert _run(noon - timedelta(minutes=1))["action"] == "waiting"
    assert _versions() == []
    assert _run(noon)["action"] == "published"
    p = _versions()[0][3]
    assert [(g["team_code"], g["game_sno"], g["reason"]) for g in p["gaps"]] == [
        (AWAY, 8, "box_missing"), (HOME, 8, "box_missing")]
    assert p["data_through"] == "2026-08-07"
    assert {b["load"]["level"] for b in p["teams"][1]["bullpen"]} == {"unknown"}


def test_announced_starter_is_not_held_back_by_a_gap(pg):
    """先發一公布就發，缺口照標；只有一隊公布也一樣。"""
    _lose_last_box()
    _announce((PIT[AWAY][0], ""), minutes=-180)
    assert _run(NOON - timedelta(minutes=150))["action"] == "published"
    p = _versions()[0][3]
    assert [m["pitcher"]["player_id"] for m in p["matchups"]] == [PIT[AWAY][0], None] and len(p["gaps"]) == 2


def test_gap_does_not_hold_back_updates_after_the_first_version(pg):
    assert _run(NOON - timedelta(minutes=150))["action"] == "published"
    _lose_last_box()
    assert _run(NOON - timedelta(minutes=120))["version"] == 2
    assert len(_versions()[1][3]["gaps"]) == 2


@pytest.mark.parametrize("box", [True, False])
def test_suspended_game_with_partial_score_is_not_a_result(pg, box):
    """合成資料：第 8 場中止、只有部分比分，續賽日公布前比賽日仍是原日期。⛔ 不算勝負，也不算缺口。"""
    with db.conn() as c:
        _schedule(c, 8, date(2026, 8, 8), result="2", seen=NOON)
        c.execute("UPDATE cpbl.games SET away_score = 1, home_score = 0 WHERE game_sno = 8")
        if not box:
            for table in ("batting_gamelog", "pitching_gamelog"):
                c.execute(f"DELETE FROM cpbl.{table} WHERE game_sno = 8")
    assert _run(NOON - timedelta(minutes=150))["action"] == "published"
    p = _versions()[0][3]
    assert [t["record"] for t in p["teams"]] == [{"w": 4, "l": 3, "form": "4-3"}, {"w": 3, "l": 4, "form": "3-4"}]
    assert p["gaps"] == [] and p["data_through"] == "2026-08-07"
    pen = p["teams"][1]["bullpen"][0]
    assert pen["holds"] == 7
    # 中止那天的球數只有一部分：燈號是未知，已知的球數照列。
    assert [(d["offset"], d["complete"], d["pitches"]) for d in pen["load"]["days"]] == [
        (3, True, 12), (2, False, 12 if box else 0), (1, True, 0)]
    assert {b["load"]["level"] for t in p["teams"] for b in t["bullpen"]} == {"unknown"}


def test_pitcher_seen_only_in_a_suspended_game_is_listed_as_unknown(pg):
    """合成資料：只在中止那一場投過球的後援投手要列出並標未知；續賽日公布、比賽日移到之後也一樣。"""
    late = "4000000077"
    with db.conn() as c:
        _schedule(c, 8, date(2026, 8, 8), result="2", seen=NOON)
        c.execute("UPDATE cpbl.games SET away_score = 1, home_score = 0 WHERE game_sno = 8")
        c.execute("UPDATE cpbl.pitching_gamelog SET pitcher_acnt = %s WHERE game_sno = 8 AND pitcher_acnt = %s",
                  (late, RELIEF[HOME]))
    _run()
    with db.conn() as c:
        _schedule(c, 8, DAY + timedelta(days=9), result="2", seen=NOON + timedelta(minutes=1))
        c.execute("UPDATE cpbl.games SET game_date = %s, orig_date = '2026-08-08', delay_kind = '保留' WHERE game_sno = 8",
                  (DAY + timedelta(days=9),))
    _run(NOON + timedelta(minutes=30))
    for row in _versions():
        pen = {b["player_id"]: b for b in row[3]["teams"][1]["bullpen"]}
        assert late in pen, row[0]
        assert (pen[late]["load"]["level"], pen[late]["holds"]) == ("unknown", 0)


@pytest.mark.parametrize(("result", "level"), [("0", "low"), ("2", "unknown")])
def test_suspended_farm_game_makes_the_load_unknown(pg, result, level):
    """負荷也看二軍登板：二軍那場保留時同樣是未知。"""
    farm = AWAY[:-3] + "022"
    with db.conn() as c:
        _game(c, 7001, date(2026, 8, 9), away=farm, home=OTHER, score=(1, 0), kind="D")
        _schedule(c, 7001, date(2026, 8, 9), away=farm, home=OTHER, result=result, kind="D")
        for vht in ("1", "2"):
            c.execute("INSERT INTO cpbl.pitching_gamelog (year, kind_code, game_sno, pitcher_acnt, pitcher_name, "
                      "visiting_home_type, role_type, pitch_cnt) VALUES (2026,'D',7001,%s,'二軍',%s,'先發',50)",
                      (f"500000000{vht}", vht))
    _run()
    assert {b["load"]["level"] for b in _versions()[0][3]["teams"][0]["bullpen"]} == {level}


def test_resumed_result_arriving_after_the_box_makes_a_new_version(pg):
    """比分與 box 先進庫，官方稍後才把前一場由保留改成完成：下一場要補進那一場。"""
    with db.conn() as c:
        _schedule(c, 8, date(2026, 8, 8), result="2", seen=NOON)
    _run()
    assert _versions()[0][3]["teams"][0]["record"]["form"] == "4-3"
    with db.conn() as c:
        _schedule(c, 8, date(2026, 8, 8), result="0", seen=NOON + timedelta(minutes=5), tag="後來完成")
    assert _run(NOON + timedelta(minutes=30))["version"] == 2
    assert _versions()[1][3]["teams"][0]["record"]["form"] == "4-4"


@pytest.mark.parametrize("change", [
    lambda: _exec("INSERT INTO cpbl.game_completion_evidence (year, kind_code, game_sno, evidence_kind) "
                  "VALUES (2026,'A',9,'official_box_final')"),
    lambda: _exec("UPDATE cpbl.players SET name = '新名字' WHERE id = %s", (HIT[AWAY][0],)),
    lambda: _exec("UPDATE cpbl.pitching_seasons SET h = 260 WHERE player_id = %s", (PIT[AWAY][0],)),
    lambda: _exec("UPDATE cpbl.batting_seasons SET h = 60 WHERE player_id = %s", (HIT[HOME][0],)),
], ids=["completion_evidence", "player_name", "pitching_seasons", "batting_seasons"])
def test_every_kind_of_input_change_is_noticed(pg, change):
    with db.conn() as c:  # 8/9 是 0:0、官方狀態不明的一場：只有完賽證據能讓它算數
        _game(c, 9, date(2026, 8, 9))
        _schedule(c, 9, date(2026, 8, 9), present=0)
        _box(c, 9)
    _announce((PIT[AWAY][0], PIT[HOME][0]))
    assert _run()["version"] == 1
    change()
    assert _run(NOON + timedelta(minutes=30))["version"] == 2


def test_fingerprint_covers_every_table_the_content_reads(pg):
    """算內容時讀到的每一張表都要在輸入指紋裡；以後多讀一張而忘了加，這裡會失敗。"""
    seen = set()

    class Recorder:
        def __init__(self, cur):
            self._cur = cur

        def execute(self, query, params=None):
            seen.update(re.findall(r"cpbl\.(\w+)", query))
            return self._cur.execute(query, params)

        def __getattr__(self, name):
            return getattr(self._cur, name)

    _announce((PIT[AWAY][0], PIT[HOME][0]))
    with db.conn() as c:
        target = publisher.reader.read_targets(c.cursor(), NOON)[0][0]
    _content(target, Recorder)
    content, seen = set(seen), set()
    with db.conn() as c:
        publisher.reader.read_fingerprint(Recorder(c.cursor()), 2026)
    assert {"games", "game_schedule_status_revisions", "batter_pitcher_matchups", "pitching_seasons"} <= content
    assert content - seen == set()


# —— 勝率：同一版只有一個數字，而且屬於這一場 ————————————————————————————


@pytest.mark.parametrize("other", [{"day": DAY - timedelta(days=1)}, {"home": "別隊"}, {"away": "別隊"}])
def test_probability_of_another_date_or_matchup_is_not_saved(pg, other):
    """改到隔天的比賽，當晚的特徵還是舊日期：勝率只比場號會存到別場的數字。"""
    assert _run(probabilities=_probability(0.8, **other))["action"] == "published"
    assert _versions()[0][3]["win_probability"] is None


def test_probability_recovery_makes_a_new_version(pg):
    _run()
    assert _versions()[0][3]["win_probability"] is None
    out = _run(NOON + timedelta(minutes=30), _probability(0.54, model_version="m1"))
    assert (out["action"], out["version"]) == ("published", 2)
    assert _versions()[1][3]["win_probability"]["home_win_probability"] == 0.54


def test_probability_outage_does_not_make_a_new_version(pg):
    """一時讀不到勝率不出新版；其他內容真的變了才照發並記沒取得，恢復後補一版。"""
    known = _probability(0.54, model_version="m1")
    _run(probabilities=known)
    assert _run(NOON + timedelta(minutes=30))["action"] == "unchanged"
    assert _run(NOON + timedelta(minutes=60), known)["action"] == "unchanged"
    _announce((PIT[AWAY][0], ""), minutes=61)
    assert _run(NOON + timedelta(minutes=90))["version"] == 2
    assert _versions()[1][3]["win_probability"] is None
    assert _run(NOON + timedelta(minutes=120))["action"] == "unchanged"
    assert _run(NOON + timedelta(minutes=150), known)["version"] == 3
    assert _versions()[2][3]["win_probability"]["home_win_probability"] == 0.54


def test_only_the_shown_probability_makes_a_new_version(pg):
    _run(probabilities=_probability(0.541, model_version="m1", signals={"x": 1}))
    assert _run(probabilities=_probability(0.539, model_version="m1", signals={"x": 2}))["action"] == "unchanged"
    assert _run(probabilities=_probability(0.551, model_version="m1"))["version"] == 2
    assert _run(probabilities=_probability(0.551, model_version="m2"))["version"] == 3
    assert _run(probabilities=_probability(0.551, model_version="m2", degradation="stale"))["version"] == 4


@pytest.mark.parametrize(("before", "after", "action"), [
    (0.995, 0.9951, "published"), (0.9951, 0.999, "unchanged"), (0.0049, 0.005, "published"), (0.001, 0.0049, "unchanged"),
])
def test_probability_versions_follow_the_text_on_the_card(pg, before, after, action):
    _run(probabilities=_probability(before))
    assert _run(probabilities=_probability(after))["action"] == action


# —— 凍結時刻與寫入前重查 ————————————————————————————————————————


def test_same_day_delay_stays_frozen_at_the_original_start(pg):
    """合成資料：賽日當天 18:35 改 19:05，18:35 之後就不再出版本；存下的開賽時刻仍是官方目前的。"""
    with db.conn() as c:
        _schedule(c, SNO, DAY, at="19:05:00", seen=START - timedelta(minutes=15))
    assert _run(START + timedelta(minutes=5))["action"] == "started"
    assert _versions() == []
    assert _run(START - timedelta(minutes=1))["action"] == "published"
    with db.conn() as c:
        assert c.execute("SELECT scheduled_start_at FROM cpbl.pregame_snapshots").fetchone()[0] == START.replace(
            hour=19, minute=5)


def test_second_game_of_a_doubleheader_freezes_when_the_first_starts(pg):
    """合成資料：同隊同日第一場 14:05、第二場 18:35。"""
    first = START.replace(hour=14, minute=5)
    with db.conn() as c:
        _game(c, 99, DAY, away=OTHER)
        _schedule(c, 99, DAY, away=OTHER, at="14:05:00")
    assert _run(first)["action"] == "started"
    assert _run(first + timedelta(hours=3))["action"] == "started"
    assert _versions() == []
    assert _run(first - timedelta(minutes=1))["action"] == "published"


def test_second_game_is_held_when_the_first_has_no_start_time_but_not_when_postponed(pg):
    with db.conn() as c:
        _game(c, 99, DAY, away=OTHER)
        _schedule(c, 99, DAY, away=OTHER, at="00:00:00")
    assert _run()["reason"] == "same_day_game_time_unknown"
    with db.conn() as c:
        _schedule(c, 99, DAY, away=OTHER, at="14:05:00", result="1", seen=NOON + timedelta(minutes=1))
    assert _run(START - timedelta(hours=1))["action"] == "published"


def test_a_start_time_that_comes_back_still_freezes_at_the_earlier_one(pg):
    """合成資料：賽日前 18:35→19:05→18:35，賽日又改回 19:05；同內容重現時入庫只更新最後看到時間。"""
    with db.conn() as c:
        c.execute("UPDATE cpbl.game_schedule_status_revisions SET fetched_at = %s, last_seen_at = %s WHERE game_sno = %s",
                  (START - timedelta(days=4), START - timedelta(days=1), SNO))
        _schedule(c, SNO, DAY, at="19:05:00", seen=START - timedelta(days=3), last=START - timedelta(minutes=15))
    assert _run(START + timedelta(minutes=5))["action"] == "started"
    assert _versions() == []
    assert _run(START - timedelta(minutes=1))["action"] == "published"


def _other_game(*, score=(0, 0), day=DAY, delay=None, orig=None, **schedule):
    """同日同隊另一場（客隊不同、主隊相同），官方排 14:05。"""
    with db.conn() as c:
        _game(c, 99, day, away=OTHER, score=score, delay=delay, orig=orig)
        if schedule.pop("listed", True):
            _schedule(c, 99, DAY, away=OTHER, **({"at": "14:05:00"} | schedule))


def _other_row(table):
    column = {"game_livelog": "main_event_no", "batting_gamelog": "hitter_acnt", "pitching_gamelog": "pitcher_acnt"}[table]
    _exec(f"INSERT INTO cpbl.{table} (year, kind_code, game_sno, {column}) VALUES (2026,'A',99,'1')")


#: 同日另一場的每一種狀態 → 12:05 時這一場該怎麼辦（另一場排 14:05，這一場 18:35）。
SAME_DAY = {
    "scheduled": (lambda: _other_game(), "published"),
    "later_game": (lambda: _other_game(at="20:05:00"), "published"),
    "play_ball": (lambda: _other_game(play_ball="Y"), "same_day_game_started"),
    "play_ball_then_back": (lambda: (_other_game(play_ball="Y", seen=NOON - timedelta(hours=1)), _reseen()), "same_day_game_started"),
    "score": (lambda: _other_game(score=(1, 0)), "same_day_game_started"),
    "livelog": (lambda: (_other_game(), _other_row("game_livelog")), "same_day_game_started"),
    "batting_box": (lambda: (_other_game(), _other_row("batting_gamelog")), "same_day_game_started"),
    "pitching_box": (lambda: (_other_game(), _other_row("pitching_gamelog")), "same_day_game_started"),
    "final": (lambda: _other_game(result="0"), "same_day_game_started"),
    "suspended_today": (lambda: _other_game(result="2"), "same_day_game_started"),
    "suspended_and_moved": (lambda: _other_game(result="2", at="00:00:00", present=0, day=DAY + timedelta(days=9),
                                                delay="保留", orig=DAY), "same_day_game_started"),
    "suspended_today_and_marked": (lambda: _other_game(result="2", score=(1, 0), delay="保留", orig=DAY), "same_day_game_started"),
    "suspended_without_original_date": (lambda: _other_game(result="2", score=(1, 0), delay="保留"), "same_day_game_started"),
    "resumes_today": (lambda: _other_game(result="2", score=(1, 0), delay="保留", orig=DAY - timedelta(days=9)), "published"),
    "resumes_today_and_started": (lambda: _other_game(result="2", play_ball="Y", score=(1, 0), delay="保留",
                                                      orig=DAY - timedelta(days=9)), "same_day_game_started"),
    "postponed": (lambda: _other_game(result="1", at="00:00:00"), "published"),
    "postponed_later_row": (lambda: (_other_game(seen=NOON - timedelta(hours=1)), _reseen(result="1", present=0)), "published"),
    "time_unknown": (lambda: _other_game(at="00:00:00"), "same_day_game_time_unknown"),
    "no_official_row": (lambda: _other_game(listed=False), "same_day_game_time_unknown"),
    "games_not_moved_yet": (lambda: _other_game(day=DAY + timedelta(days=9), play_ball="Y"), "same_day_game_started"),
    "past_start": (lambda: _other_game(at="12:05:00"), "started"),
    "delayed_past_start": (lambda: (_other_game(at="12:05:00", seen=NOON - timedelta(hours=3)), _reseen(at="16:05:00")), "started"),
}


def _reseen(**change):
    with db.conn() as c:
        _schedule(c, 99, DAY, away=OTHER, seen=NOON - timedelta(minutes=1), **({"at": "14:05:00"} | change))


@pytest.mark.parametrize("state", SAME_DAY)
def test_every_state_of_another_game_on_the_same_day(pg, state):
    arrange, expected = SAME_DAY[state]
    arrange()
    out = _run()
    assert out.get("action") or out["reason"]
    assert (out.get("reason") or out["action"]) == expected
    assert len(_versions()) == (expected == "published")


def test_live_signal_of_another_game_on_the_same_day_counts(pg, monkeypatch):
    """選場時沒有、寫入前才出現的開打訊號，同日另一場也要看。"""
    _other_game()
    assert _run(live_started=lambda g: g["game_sno"] == 99)["action"] == "started"
    started = set()
    real = publisher.reader.read_content

    def content(cur, target, *a):
        if target["game_sno"] == SNO:
            started.add(99)
        return real(cur, target, *a)

    monkeypatch.setattr(publisher.reader, "read_content", content)
    out = _run(live_started=lambda g: g["game_sno"] in started)
    assert out.get("changed_before_write") is True and _versions() == []


def test_postponed_game_on_the_same_day_is_not_asked_for_live_signals(pg):
    _other_game(result="1")
    assert _run(live_started=lambda g: g["game_sno"] == 99)["action"] == "published"


def test_another_game_starting_while_computing_blocks_the_write(pg, monkeypatch):
    _other_game()
    _while_computing(monkeypatch, lambda: _reseen(play_ball="Y"))
    assert _run()["action"] == "changed_before_write"
    assert _versions() == []


def _while_computing(monkeypatch, change):
    """算內容的當下，由另一條連線寫入一次變化。"""
    real, left = publisher.reader.read_content, [change]

    def content(*a, **k):
        out = real(*a, **k)
        if left:
            left.pop()()
        return out

    monkeypatch.setattr(publisher.reader, "read_content", content)


def _reschedule(**change):
    with db.conn() as c:
        _schedule(c, SNO, DAY, seen=NOON + timedelta(minutes=1), **change)


@pytest.mark.parametrize("change", [
    lambda: _reschedule(result="1"),
    lambda: _reschedule(play_ball="Y"),
    lambda: _exec("INSERT INTO cpbl.game_livelog (year, kind_code, game_sno, main_event_no) "
                  "VALUES (2026,'A',%s,'1')", (SNO,)),
    lambda: _reschedule(starters=(PIT[AWAY][1], PIT[HOME][0])),
], ids=["postponed", "play_ball", "livelog", "starter_changed"])
def test_state_change_after_reading_blocks_the_write(pg, monkeypatch, request, change):
    _announce((PIT[AWAY][0], PIT[HOME][0]))
    _while_computing(monkeypatch, change)
    out = _run()
    saved = [r[3]["matchups"][0]["pitcher"]["player_id"] for r in _versions()]
    if "starter_changed" in request.node.name:  # 同一次執行內重算一次，寫出的是新先發
        assert (saved, out["action"]) == ([PIT[AWAY][1]], "published")
    else:
        assert (saved, out["action"]) == ([], "changed_before_write")
    assert out["changed_before_write"] is True


def test_second_change_waits_for_the_next_run(pg, monkeypatch):
    real, left = publisher.reader.read_content, [PIT[AWAY][1], PIT[AWAY][0]]

    def content(*a, **k):
        out = real(*a, **k)
        if left:
            _announce((left[-1], ""), minutes=5 - len(left))
            left.pop()
        return out

    monkeypatch.setattr(publisher.reader, "read_content", content)
    assert _run()["action"] == "changed_before_write"
    assert _versions() == []
    assert _run(NOON + timedelta(minutes=30))["action"] == "published"


def test_live_signal_is_checked_again_before_writing(pg):
    answers = iter([False, True, True])
    out = _run(live_started=lambda _t: next(answers))
    assert out["action"] == "started" and _versions() == []


# —— 演練工具 ————————————————————————————————————————————————


def test_rehearsal_truncate_rebuilds_probability_features(pg):
    """截斷後的勝率特徵要由截斷後的資料重建；⛔ 留著最終資料算出的先發差距。"""
    spec = importlib.util.spec_from_file_location("pregame_rehearsal", ROOT / "scripts/pregame_rehearsal.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    _announce((PIT[AWAY][0], ""), minutes=-1)
    with db.conn() as c:
        c.execute("UPDATE cpbl.games SET away_score = 3, home_starter_id = %s, away_starter_id = %s "
                  "WHERE game_sno = %s", (PIT[HOME][1], PIT[AWAY][1], SNO))
        c.execute("INSERT INTO cpbl.game_features (year, kind_code, game_season_code, game_sno, game_date, season, "
                  "home_team_code, away_team_code, home_team_name, away_team_name, home_win, completed, "
                  "starter_era_diff) VALUES (2026,'A','2',%s,%s,2026,%s,%s,'主隊','客隊',1,TRUE,-9.99)",
                  (SNO, DAY, HOME, AWAY))
    tool.truncate(DAY, NOON)
    with db.conn() as c:
        era, completed = c.execute("SELECT starter_era_diff, completed FROM cpbl.game_features WHERE game_sno = %s",
                                   (SNO,)).fetchone()
        starters = c.execute("SELECT away_starter_id, home_starter_id FROM cpbl.games WHERE game_sno = %s",
                             (SNO,)).fetchone()
    assert completed is False and era is not None and float(era) != -9.99
    assert starters == (PIT[AWAY][0], None)


def test_postponed_game_keeps_the_old_version_and_publishes_again_on_the_new_date(pg, visible):
    _run()
    first = _versions()
    new_day = DAY + timedelta(days=10)
    with db.conn() as c:
        _schedule(c, SNO, DAY, result="1", present=0, seen=NOON + timedelta(hours=8))
        _schedule(c, SNO, new_day, seen=NOON + timedelta(hours=9))
        c.execute("UPDATE cpbl.games SET game_date = %s, orig_date = %s, delay_kind = '延賽' WHERE game_sno = %s",
                  (new_day, DAY, SNO))
    body = _get()
    assert body["current"] is None and [v["target_game_date"] for v in body["earlier"]] == ["2026-08-10"]
    assert _run(NOON + timedelta(days=10))["action"] == "published"
    rows = _versions()
    assert rows[0] == first[0] and [r[1] for r in rows] == [DAY, new_day]
    body = _get()
    assert body["current"]["version"] == 2 and [v["version"] for v in body["earlier"]] == [1]


def test_suspended_game_freezes_and_reads_back_the_version_before_it_started(pg, visible):
    _run()
    resume = DAY + timedelta(days=15)
    with db.conn() as c:
        _schedule(c, SNO, resume, result="2", seen=NOON + timedelta(hours=9))
        c.execute("UPDATE cpbl.games SET game_date = %s, orig_date = %s, delay_kind = '保留', away_score = 1 "
                  "WHERE game_sno = %s", (resume, DAY, SNO))
    assert _run(NOON + timedelta(days=15))["reason"] == "already_played"
    _exec("UPDATE cpbl.games SET away_score = 0 WHERE game_sno = %s", (SNO,))
    assert _run(NOON + timedelta(days=15))["reason"] == "suspended_game"
    assert len(_versions()) == 1 and _get()["current"]["version"] == 1


@pytest.mark.parametrize(("change", "reason"), [
    ({"at": "00:00:00"}, "start_time_unknown"),
    ({"result": "1"}, "official_postponed"),
    ({"result": "0"}, "already_played"),  # 官方標完賽的 0:0：共用完成判定先擋下
    ({"play_ball": "Y"}, "already_started"),
    ({"play_ball": "Y", "seen": NOON - timedelta(hours=2)}, "already_started"),  # 之後看到的又是 N
    ({"home": OTHER}, "schedule_mismatch"),
])
def test_games_that_must_not_be_published(pg, change, reason):
    with db.conn() as c:
        if "seen" in change:
            _schedule(c, SNO, DAY, seen=NOON, tag="後來")
        _schedule(c, SNO, DAY, **({"seen": NOON} | change))
    assert _run()["reason"] == reason
    assert _versions() == []


def test_scoreless_tie_with_completion_evidence_is_played(pg):
    _exec("INSERT INTO cpbl.game_completion_evidence (year, kind_code, game_sno, evidence_kind) "
          "VALUES (2026, 'A', %s, 'official_box_final')", (SNO,))
    assert _run()["reason"] == "already_played"
    assert _versions() == []


def test_partial_score_moved_to_tomorrow_is_not_an_unplayed_game(pg):
    """保留賽帶著部分比分改排到明天：完成判定的日期界線若停在今天，會被當成未開賽。"""
    tomorrow = DAY + timedelta(days=1)
    with db.conn() as c:
        _schedule(c, SNO, tomorrow, seen=NOON)
        c.execute("UPDATE cpbl.games SET game_date = %s, away_score = 1 WHERE game_sno = %s", (tomorrow, SNO))
    assert _run()["reason"] == "already_played"
    assert _versions() == []


def test_nothing_is_published_after_the_game_starts(pg):
    assert _run(START)["action"] == "started"
    assert _run(START + timedelta(hours=1))["action"] == "started"
    code, out = run_publish(rehearsal=Rehearsal(NOON), env={}, live_started=lambda _t: True)
    assert (code, out["games"][0]["action"]) == (0, "started")
    _exec("INSERT INTO cpbl.game_livelog (year, kind_code, game_sno, main_event_no) VALUES (2026,'A',%s,'1')", (SNO,))
    assert _run()["reason"] == "already_played"
    assert _versions() == []


def test_kill_switch_reads_and_writes_nothing(pg, monkeypatch):
    def boom(*_a, **_k):
        raise AssertionError("停用時不得連庫")

    monkeypatch.setattr(db, "conn", boom)
    assert run_publish(env={publisher.PUBLISH_ENV: "off"}) == (0, {"action": "disabled", "published": 0, "games": []})


def test_one_failed_game_exits_nonzero_but_does_not_stop_the_others(pg, monkeypatch):
    with db.conn() as c:
        _game(c, SNO + 1, DAY)
        _schedule(c, SNO + 1, DAY)
    real = publisher.reader.read_content

    def flaky(cur, target, *a):
        if target["game_sno"] == SNO:
            raise ValueError("壞資料")
        return real(cur, target, *a)

    monkeypatch.setattr(publisher.reader, "read_content", flaky)
    code, out = run_publish(rehearsal=Rehearsal(NOON), env={}, live_started=lambda _t: False,
                            fetch_probabilities=dict)
    assert code == 1 and [g["action"] for g in out["games"]] == ["error", "published"]


@pytest.mark.parametrize("dsn_", ["postgresql://u:p@127.0.0.1:5433/cpbl", "postgresql://u:p@db.example.test/x_rehearsal"])
def test_rehearsal_clock_refuses_other_databases(dsn_):
    with pytest.raises(RuntimeError):
        publisher.assert_rehearsal_database(dsn_)


# —— 讀取 ————————————————————————————————————————————————————


def test_missing_table_reads_as_nothing_saved(pg):
    _exec("ALTER TABLE cpbl.pregame_snapshots RENAME TO pregame_snapshots_away")
    try:
        body = _get()
    finally:
        _exec("ALTER TABLE cpbl.pregame_snapshots_away RENAME TO pregame_snapshots")
    assert (body["applicable"], body["current"], body["earlier"]) == (True, None, [])


def test_rehearsal_rows_never_reach_the_public_api(pg):
    _run()
    assert len(_versions()) == 1
    body = _get()
    assert (body["current"], body["earlier"]) == (None, [])


def test_other_kinds_are_not_applicable(pg, visible):
    _run()
    for kind in ("C", "E", "D"):
        body = _get(kind_code=kind)
        assert (body["applicable"], body["current"]) == (False, None)


def test_results_are_listed_next_to_the_original_notes(pg, visible):
    """驗收 4：賽後並列實際結果；看點原文不變，box 沒進庫前是 null。"""
    _announce((PIT[AWAY][0], PIT[HOME][0]))
    _run()
    before = _get()
    assert before["results"] is None and before["lineup"]["status"] == "not_announced"
    assert "input_fingerprint" not in before["current"]["payload"]
    items = before["current"]["payload"]["matchups"][0]["items"]
    faced, benched = items[0]["player_id"], items[1]["player_id"]
    with db.conn() as c:
        c.execute("UPDATE cpbl.games SET away_score = 5, home_score = 1 WHERE game_sno = %s", (SNO,))
        _box(c, SNO, hits=2, roles={benched: "代打"})
        c.execute("DELETE FROM cpbl.pitching_gamelog WHERE game_sno = %s AND pitcher_acnt = %s", (SNO, RELIEF[HOME]))
    mid = _get()
    assert mid["results"]["matchups_available"] is False
    with db.conn() as c:
        bid = "00000000-0000-0000-0000-000000000001"
        c.execute("SET session_replication_role = replica")
        _build(c, bid)
        for i, (hitter, action) in enumerate(((faced, "一壘安打"), (faced, "三振"))):
            c.execute("INSERT INTO cpbl.game_plate_appearances (pa_id, build_id, year, kind_code, game_sno, pa_index, "
                      "start_event_no, end_event_no, event_order_version, hitter_acnt, start_pitcher_acnt, "
                      "end_pitcher_acnt, pre_state, post_state, result_action, outcome_family, state) "
                      "VALUES (gen_random_uuid(),%s,2026,'A',%s,%s,'1','1','v',%s,%s,%s,'{}','{}',%s,'x','ready')", (bid, SNO, i, hitter, PIT[AWAY][0], PIT[AWAY][0], action))
        c.execute("SET session_replication_role = origin")
    after = _get()
    assert after["current"] == before["current"]
    r = after["results"]
    assert r["matchups_available"] is True
    assert r["matchups"] == [{"pitcher_id": PIT[AWAY][0], "hitter_id": faced, "outcomes": ["一壘安打", "三振"]}]
    assert r["pitchers"] == {RELIEF[AWAY]: {"pitches": 12, "outs": 4, "er": 0, "started": False}}
    assert after["lineup"]["source"] == "box"
    assert faced in after["lineup"]["player_ids"] and benched not in after["lineup"]["player_ids"]


def _build(c, bid):
    cols = {r[0]: r[1] for r in c.execute(
        "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema='cpbl' "
        "AND table_name='game_recap_builds' AND is_nullable='NO' AND column_default IS NULL AND is_identity='NO'")}
    fixed = {"build_id": bid, "year": 2026, "kind_code": "A", "game_sno": SNO, "state": "published"}
    values = {k: fixed.get(k, "{}" if t == "jsonb" else NOON if t.startswith("timestamp") else 1 if "int" in t else "x")
              for k, t in cols.items()} | {"state": "published"}
    c.execute(sql.SQL("INSERT INTO cpbl.game_recap_builds ({}) VALUES ({})").format(
        sql.SQL(",").join(map(sql.Identifier, values)), sql.SQL(",").join(sql.Placeholder() * len(values))),
        list(values.values()))


# —— 跨球季（#490：本季由首場日決定，不是今天的年份）——————————————————————————


OPENER = date(2027, 3, 27)


def _run_2027(day):
    """day 中午跑一次，只回 2027 的那幾場。"""
    from cpbl.api import matchups

    matchups._universe_cache.clear()
    now = datetime(day.year, day.month, day.day, 12, 5, tzinfo=TPE)
    code, out = run_publish(rehearsal=Rehearsal(now), env={}, live_started=lambda _t: False,
                            fetch_probabilities=lambda: _probability(0.1, sno=1, day=OPENER)
                            | _probability(0.6, season=2027, sno=1, day=OPENER))
    assert code == 0, out
    return {g["game_sno"]: g for g in out["games"]}


def _saved_2027(sno):
    with db.conn() as c:
        return c.execute("SELECT payload FROM cpbl.pregame_snapshots WHERE year = 2027 AND game_sno = %s "
                         "ORDER BY version DESC LIMIT 1", (sno,)).fetchone()[0]


def test_opening_day_does_not_borrow_last_season(pg):
    """2027 開幕戰與 2026 場號相同：戰績、近況、牛棚都從零開始，⛔ 不混進去年同場號或去年的成績。"""
    with db.conn() as c:
        _game(c, 1, OPENER)
        _schedule(c, 1, OPENER, starters=(PIT[AWAY][0], PIT[HOME][0]), seen=datetime(2027, 3, 27, 10, tzinfo=TPE))
    assert _run_2027(OPENER)[1]["action"] == "published"
    p = _saved_2027(1)
    assert p["game"]["year"] == 2027 and p["data_through"] is None and p["gaps"] == []
    for team in p["teams"]:
        assert team["record"] is None and team["bullpen"] == []
        assert team["form"] == {"items": [], "early_season": True}
    assert [m["items"] for m in p["matchups"]] == [[], []]
    assert p["win_probability"]["home_win_probability"] == 0.6


def test_early_2027_uses_only_2027_games(pg):
    with db.conn() as c:
        _game(c, 1, OPENER, score=(1, 4))
        _schedule(c, 1, OPENER, result="0")
        _box(c, 1, relief_pitches=21, year=2027)
        _game(c, 2, OPENER + timedelta(days=1))
        _schedule(c, 2, OPENER + timedelta(days=1), starters=(PIT[AWAY][0], PIT[HOME][0]),
                  seen=datetime(2027, 3, 28, 10, tzinfo=TPE))
    assert _run_2027(OPENER + timedelta(days=1))[2]["action"] == "published"
    p = _saved_2027(2)
    home = next(t for t in p["teams"] if t["side"] == "home")
    assert (home["record"]["w"], home["record"]["l"]) == (1, 0)
    assert p["data_through"] == "2027-03-27"
    assert [(b["saves"], b["holds"]) for b in home["bullpen"]] == [(0, 1)]  # 2026 同場號的救援旗標不算進來
    assert [d["pitches"] for d in home["bullpen"][0]["load"]["days"] if d["offset"] == 1] == [21]
    assert any(m["items"] for m in p["matchups"])  # 生涯對戰跨季沿用


def _publish_entry(monkeypatch, capsys, day, hour=12):
    """從 ``cpbl-pregame-publish`` 的 ``main`` 跑一次新行程：只換時鐘與外部端點，⛔ 不替它載入首場日。"""
    from functools import partial

    import cpbl.ingest.run_pregame_publish as cli
    from cpbl.api import matchups, season

    season.reset_for_test()
    matchups._universe_cache.clear()
    monkeypatch.setattr(season, "_today", lambda: day)
    monkeypatch.setattr("sys.argv", ["cpbl-pregame-publish"])
    monkeypatch.setattr(cli, "run_publish", partial(
        run_publish, rehearsal=Rehearsal(datetime(day.year, day.month, day.day, hour, 5, tzinfo=TPE)), env={},
        live_started=lambda _t: False, fetch_probabilities=dict))
    capsys.readouterr()
    code = 0
    try:
        cli.main()
    except SystemExit as exc:
        code = exc.code
    return code, json.loads(capsys.readouterr().out)


def _opening(opener, *, target, official=True):
    """某年首場日 ``opener``；目標場在 ``target``。``official``＝新球季已有官方投手成績。"""
    with db.conn() as c:
        if target != opener:
            _game(c, 1, opener, score=(1, 4))
            _schedule(c, 1, opener, result="0")
        _game(c, 2, target)
        _schedule(c, 2, target, starters=(PIT[AWAY][0], PIT[HOME][0]),
                  seen=datetime(target.year, target.month, target.day, tzinfo=TPE) - timedelta(days=2))
    if official:
        _official_season(opener.year)


def _official_season(year, faced=100):
    with db.conn() as c:
        for t in (AWAY, HOME):
            c.execute("INSERT INTO cpbl.pitching_current (player_id, year, team_code, pa, h, hr, bb, ibb, hbp) "
                      "VALUES (%s,%s,%s,%s,25,0,0,0,0)", (PIT[t][0], year, t, faced))


def _coverages(year, sno=2):
    with db.conn() as c:
        rows = c.execute("SELECT payload FROM cpbl.pregame_snapshots WHERE year = %s AND game_sno = %s ORDER BY version",
                         (year, sno)).fetchall()
    return [{m["pitcher_coverage"] for m in r[0]["matchups"]} for r in rows]


#: 配對 660 個機會；官方只到去年是 700，含新球季的 100 是 800。
LAST_YEAR_ONLY, WITH_NEW_SEASON = {round(660 / 700, 4)}, {round(660 / 800, 4)}


@pytest.mark.parametrize(("opener", "target"), [
    (date(2027, 3, 27), date(2027, 3, 27)),
    (date(2027, 3, 27), date(2027, 3, 28)),
    (date(2027, 3, 27), date(2027, 3, 31)),
    (date(2027, 4, 3), date(2027, 4, 3)),
    (date(2027, 4, 3), date(2027, 4, 4)),
    (date(2028, 3, 25), date(2028, 3, 26)),
], ids=["march-opening-day", "march-next-day", "march-last-day", "april-opening-day", "april-next-day", "another-year"])
def test_matchups_use_the_new_season_from_opening_day(pg, monkeypatch, capsys, opener, target):
    """發布是獨立行程：不自己讀首場日的話，1–3 月會把本季當成去年，新球季的官方成績進不了對決母體。"""
    _opening(opener, target=target)
    code, out = _publish_entry(monkeypatch, capsys, target)
    assert code == 0 and [g["action"] for g in out["games"] if g["game_sno"] == 2] == ["published"], out
    assert _coverages(target.year) == [WITH_NEW_SEASON]


#: 球季判斷的有限表格。各欄：執行日、前一版（無／同季時發的／換季前發的）、當季表何時有新球季的列 → 保存的各版母體。
#: L＝官方只到去年；N＝含新球季（500 個打席，覆蓋率 0.55，低於 0.60，畫面上看得到）。
#: 首場日讀不到或回空時，每一格都改成：不發、``season_unknown``、退出碼 1，前一版原樣保留。
_L, _N = LAST_YEAR_ONLY, {round(660 / 1200, 4)}
SEASON_TABLE = [
    ("eve", "none", "never", [_L]), ("eve", "none", "now", [_L]),
    ("eve", "same", "never", [_L]), ("eve", "same", "now", [_L]), ("eve", "same", "before", [_L]),
    ("opening", "none", "never", [_L]), ("opening", "none", "now", [_N]),
    ("opening", "same", "never", [_L]), ("opening", "same", "now", [_L, _N]), ("opening", "same", "before", [_N]),
    ("opening", "earlier", "never", [_L]), ("opening", "earlier", "now", [_L, _N]),
    ("opening", "earlier", "before", [_L, _N]),  # 資料列完全相同，只有本季變了（R4-1）
    ("next", "none", "never", [_L]), ("next", "none", "now", [_N]),
    ("next", "same", "never", [_L]), ("next", "same", "now", [_L, _N]), ("next", "same", "before", [_N]),
]
BROKEN_OPENINGS = {"error": "SELECT 1 / 0", "empty": "SELECT NULL::jsonb"}


@pytest.mark.parametrize("opener", [date(2027, 3, 27), date(2027, 4, 3)], ids=["march", "april"])
@pytest.mark.parametrize("openings", ["read", *BROKEN_OPENINGS])
@pytest.mark.parametrize(("day", "prior", "rows", "expected"), SEASON_TABLE, ids=["-".join(r[:3]) for r in SEASON_TABLE])
def test_season_table(pg, monkeypatch, capsys, opener, openings, day, prior, rows, expected):
    from cpbl.api import season

    today = opener + timedelta(days={"eve": -1, "opening": 0, "next": 1}[day])
    _opening(opener, target=max(today, opener), official=False)
    if rows == "before":
        _official_season(opener.year, faced=500)
    if prior != "none":
        first = _publish_entry(monkeypatch, capsys, *((today, 9) if prior == "same" else (opener - timedelta(days=1),)))
        assert first[1]["published"] == 1, first
    if rows == "now":
        _official_season(opener.year, faced=500)
    kept = _coverages(opener.year)
    if openings != "read":
        monkeypatch.setattr(season, "OPENINGS_SQL", BROKEN_OPENINGS[openings])
    code, out = _publish_entry(monkeypatch, capsys, today)
    games = [(g["game_sno"], g["action"], g.get("error")) for g in out["games"] if g["game_sno"] == 2]
    if openings != "read":
        assert (code, games) == (1, [(2, "error", "season_unknown")])
        assert _coverages(opener.year) == kept and len(kept) == (prior != "none")
        return
    assert (code, games) == (0, [(2, "published" if len(expected) > len(kept) else "unchanged", None)])
    assert _coverages(opener.year) == expected


@pytest.mark.parametrize("broken", BROKEN_OPENINGS.values(), ids=BROKEN_OPENINGS)
@pytest.mark.parametrize("day", [date(2027, 3, 28), date(2027, 4, 2)], ids=["march", "april"])
def test_publishing_resumes_once_the_opening_dates_are_readable(pg, monkeypatch, capsys, day, broken):
    """讀不到首場日就不能確認本季：任何月份都不發（4 月推定的年份剛好對也一樣），讀得到後的下一輪補發。"""
    from cpbl.api import season

    good = season.OPENINGS_SQL
    _opening(date(2027, 3, 27), target=day)
    monkeypatch.setattr(season, "OPENINGS_SQL", broken)
    code, out = _publish_entry(monkeypatch, capsys, day)
    assert (code, out["action"], out["games"][0]["error"]) == (1, "error", "season_unknown")
    assert _coverages(2027) == []
    monkeypatch.setattr(season, "OPENINGS_SQL", good)
    assert _publish_entry(monkeypatch, capsys, day)[0] == 0
    assert _coverages(2027) == [WITH_NEW_SEASON]


def test_unknown_season_is_not_an_error_for_games_that_would_not_publish_yet(pg, monkeypatch, capsys):
    """首場日讀不到時，還沒到發布時間窗、已開打、或還在等前一日資料的場，照舊回報原因，⛔ 不記成錯誤。"""
    from cpbl.api import season

    _opening(OPENER, target=OPENER)
    monkeypatch.setattr(season, "OPENINGS_SQL", BROKEN_OPENINGS["error"])
    code, out = _publish_entry(monkeypatch, capsys, OPENER - timedelta(days=1), hour=3)
    assert (code, [g["action"] for g in out["games"]]) == (0, ["too_early"])
    code, out = _publish_entry(monkeypatch, capsys, OPENER, hour=20)
    assert (code, [g["action"] for g in out["games"]]) == (0, ["started"])
    with db.conn() as c:
        _game(c, 3, OPENER + timedelta(days=1))
        _schedule(c, 3, OPENER + timedelta(days=1), seen=datetime(2027, 3, 26, tzinfo=TPE))
        c.execute("DELETE FROM cpbl.game_schedule_status_revisions WHERE year = 2027 AND game_sno = 2")
        _schedule(c, 2, OPENER, result="0")  # 官方已完成而比分還沒進站：次日那場的缺口
    code, out = _publish_entry(monkeypatch, capsys, OPENER + timedelta(days=1), hour=9)
    assert (code, [(g["game_sno"], g["action"]) for g in out["games"]]) == (0, [(3, "waiting")]), out


def test_season_switch_during_a_run_writes_nothing(pg, monkeypatch, capsys):
    """指紋與母體用同一個本季：算到一半跨過開幕日 00:00 就不寫，下一輪用新的本季算。"""
    from cpbl.api import season
    from cpbl.pregame import reader

    _opening(OPENER, target=OPENER, official=False)
    _official_season(2027, faced=500)
    real = reader.read_content

    def crossing(*args):
        monkeypatch.setattr(season, "_today", lambda: OPENER)
        return real(*args)

    monkeypatch.setattr(reader, "read_content", crossing)
    code, out = _publish_entry(monkeypatch, capsys, OPENER - timedelta(days=1))
    assert (code, [g["action"] for g in out["games"]], _coverages(2027)) == (0, ["season_changed"], [])
    monkeypatch.setattr(reader, "read_content", real)
    assert _publish_entry(monkeypatch, capsys, OPENER)[1]["published"] == 1
    assert _coverages(2027) == [_N]


@pytest.mark.parametrize(("day", "expected"), [(OPENER - timedelta(days=1), _L), (OPENER, _N)], ids=["eve", "opening"])
def test_rehearsal_season_follows_the_rehearsal_clock(pg, monkeypatch, day, expected):
    """演練的本季取自演練時鐘，不是執行演練那台主機的日期（R4-3）。"""
    from cpbl.api import season

    spec = importlib.util.spec_from_file_location("pregame_rehearsal", ROOT / "scripts/pregame_rehearsal.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    _opening(OPENER, target=OPENER, official=False)
    _official_season(2027, faced=500)
    host = {OPENER: date(2026, 12, 23)}.get(day, date(2028, 6, 1))
    monkeypatch.setattr(season, "_today", lambda: host)
    code, out = tool.publish(datetime(day.year, day.month, day.day, 12, 5, tzinfo=TPE), None)
    assert (code, out["published"], _coverages(2027)) == (0, 1, [expected])


def test_publishing_and_reading_around_the_season_switch(pg, visible, monkeypatch):
    """開幕前一天「本季」仍是 2026：發布只看場次自己的球季；不帶 season 的讀取與單場頁其他端點一起在 00:00 切換。"""
    from cpbl.api import season
    from cpbl.api.main import app

    eve = OPENER - timedelta(days=1)
    with db.conn() as c:
        _game(c, 1, OPENER)
        _schedule(c, 1, OPENER, seen=datetime(2027, 3, 26, 10, tzinfo=TPE))
    monkeypatch.setattr(season, "_today", lambda: eve)
    with db.conn() as c:
        assert season.refresh(lambda q: c.execute(q).fetchone()[0])
    client = TestClient(app)
    assert season.current_season() == 2026
    assert _run_2027(eve)[1]["action"] in {"published", "too_early"}
    assert client.get("/api/v1/games/1/pregame").json()["season"] == 2026
    monkeypatch.setattr(season, "_today", lambda: OPENER)
    assert _run_2027(OPENER)[1]["action"] in {"published", "unchanged"}
    body = client.get("/api/v1/games/1/pregame").json()
    assert body["season"] == 2027 and body["current"]["target_game_date"] == "2027-03-27"
    assert client.get("/api/v1/games/1/live").json()["game"]["year"] == 2027
    assert client.get("/api/v1/games/1/pregame", params={"season": 2026}).json()["current"] is None
