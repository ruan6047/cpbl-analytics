"""#476：球隊頁、教練頁、球員頁三個端點對 2026 總教練的讀法一致（CI 資料基底 ``tests/ci_base.py``）。

全部在單一交易內做、結束 ROLLBACK：把 2025 以前的維基任期（固定資料）與正式站現況的兩種 2026 殘留列放進
``cpbl.managers``，三個端點改用同一條連線讀。⛔ 不是 CI 基底就 skip（CI 上則失敗，避免靜默略過）。
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import UTC, date, datetime

import pytest

from cpbl import head_managers as hm
from cpbl import season_close
from cpbl.api import response_cache, team_style
from cpbl.api.routers import people, players, teams
from cpbl.completion import completed_games_sql_with_evidence
from cpbl.models import team_style as style_axes
from tests.test_championship_autofill_db import _on_ci_base
from tests.test_head_manager_corrections import CORRECTED
from tests.test_head_managers import EXPECTED, OPENING_2026, TERMS_2026, wiki_rows

PLAYER_IDS = {"葉君璋": "0000000476", "曾豪駒": "0000000041", "洪一中": "0000000549", "林岳平": "0000002609"}


@pytest.fixture()
def db(monkeypatch):
    if not _on_ci_base():
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI 上主 DSN 不是資料基底：總教練端點測試必須在 CI 實跑")
        pytest.skip("主 DSN 不是 CI 資料基底")
    import psycopg

    from cpbl.config import settings

    with psycopg.connect(settings.database_url, connect_timeout=5) as c:
        assert c.execute("SELECT current_database()").fetchone()[0].startswith("cpbl_ci_base")
        c.execute("SET timezone TO 'Asia/Taipei'")
        c.execute("DELETE FROM cpbl.managers")
        rows = [{**r, "champs": 0} for r in wiki_rows()]
        # 正式站現況：味全葉君璋 to_year=2026（勝敗只到 2025）、富邦後藤光尊 2026 的 0 場列。
        for r in rows:
            if (r["team_code"], r["name"]) == ("AAA011", "葉君璋"):
                r["to_year"] = 2026
        rows.append({"team_code": "AEO011", "era_name": "富邦悍將", "name": "後藤光尊", "from_year": 2026,
                     "to_year": 2026, "g": 0, "w": 0, "l": 0, "ties": 0, "win_pct": None, "postseason": 0,
                     "champs": 0})
        c.cursor().executemany(
            "INSERT INTO cpbl.managers (team_code, era_name, name, from_year, to_year, g, w, l, t, win_pct, "
            "postseason, championships) VALUES (%(team_code)s, %(era_name)s, %(name)s, %(from_year)s, "
            "%(to_year)s, %(g)s, %(w)s, %(l)s, %(ties)s, %(win_pct)s, %(postseason)s, %(champs)s)", rows)
        _ensure_2026_title(c)

        @contextmanager
        def shared():
            yield c

        for module in (people, players, teams):
            monkeypatch.setattr(module, "conn", shared)
        monkeypatch.setattr(hm, "load_terms", lambda: TERMS_2026)
        try:
            yield c
        finally:
            c.rollback()


def _ensure_2026_title(c) -> None:
    now = datetime(2026, 11, 29, 3, 10, tzinfo=UTC)
    c.execute("INSERT INTO cpbl.championships (year, champion_team_code, runner_up_team_code, franchise_code, "
              "source_url, verification_status, verified_at) VALUES (2026, 'AAA011', 'ACN011', 'AAA011', 'x', "
              "'verified', %s) ON CONFLICT (year) DO NOTHING", (now,))
    c.execute("INSERT INTO cpbl.championship_managers (year, manager_name, franchise_code, source_url, "
              "verification_status, verified_at) VALUES (2026, '葉君璋', 'AAA011', 'x', 'verified', %s) "
              "ON CONFLICT (year) DO NOTHING", (now,))


def _team(code: str) -> dict:
    return teams.team_players.__wrapped__(code)


def _spans(rows, name=None) -> list[tuple]:
    """三個端點的欄名不同（from／from_year、t／ties），收斂成同一形狀比對。"""
    return [(r.get("from", r.get("from_year")), r.get("to", r.get("to_year")), r["w"], r["l"], r.get("t", r.get("ties")))
            for r in rows if name in (None, r.get("name"))]


@pytest.mark.parametrize(("team", "name"), list(EXPECTED))
def test_three_endpoints_agree_on_2026(db, team, name):
    _assert_three_endpoints(team, name)


def _assert_three_endpoints(team: str, name: str) -> None:
    team_rows = [r for r in _team(team)["managers"] if r["name"] == name]
    coach_rows = [r for r in people.coach_profile(name)["manager_eras"] if r["team_code"] == team]

    assert _spans(team_rows) == _spans(coach_rows) == EXPECTED[team, name]
    fields = ("g", "win_pct", "postseason", "championships", "not_yet_played")
    assert [[r[f] for f in fields] for r in team_rows] == [[r[f] for f in fields] for r in coach_rows]
    if name in PLAYER_IDS:
        stats = players.player_career.__wrapped__(PLAYER_IDS[name])["manager_stats"]
        assert stats == people.coach_profile(name)["manager_eras"]


def test_segments_sum_to_the_2026_team_record(db):
    """每一隊：2026 總教練列扣掉 2025 以前＝全隊 2026 例行賽戰績（另寫一份直接統計的 SQL 對照）。"""
    for team in hm.TEAM_CODES.values():
        w, lo, t = db.execute(
            "SELECT count(*) FILTER (WHERE mine > theirs), count(*) FILTER (WHERE mine < theirs), "
            "count(*) FILTER (WHERE mine = theirs) FROM (SELECT "
            "CASE WHEN home_team_code = %(t)s THEN home_score ELSE away_score END AS mine, "
            "CASE WHEN home_team_code = %(t)s THEN away_score ELSE home_score END AS theirs FROM cpbl.games g "
            f"WHERE year = 2026 AND kind_code = 'A' AND %(t)s IN (home_team_code, away_team_code) "
            f"AND {completed_games_sql_with_evidence('g')}) x", {"t": team}).fetchone()
        [stint] = hm.team_stints(TERMS_2026, team, hm._team_games(db.cursor(), {team})[team])
        assert (stint.w, stint.l, stint.t) == (w, lo, t)


def test_championship_column_matches_the_canonical_table(db):
    shown = sorted((r["name"], team, r["championships"]) for team in hm.TEAM_CODES.values()
                   for r in _team(team)["managers"] if r["championships"])
    canonical = db.execute("SELECT manager_name, franchise_code, count(*) FROM cpbl.championship_managers "
                           "WHERE verification_status = 'verified' GROUP BY 1, 2").fetchall()

    totals: dict[tuple[str, str], int] = {}
    for name, team, n in shown:
        totals[name, team] = totals.get((name, team), 0) + n
    assert totals == {(n, t): c for n, t, c in canonical}
    assert sum(totals.values()) == 37


def test_mid_season_change_reserved_game_and_scoreless_tie(db, monkeypatch):
    """真 SQL：續賽日決定歸屬（⛔ 不看原訂日）、同日兩場、有證據的 0:0 算和局；沒證據的 0:0 不算。"""
    change = date(2026, 7, 1)
    terms = (*(t for t in TERMS_2026 if t.team_code != "AAA011"), hm.Term("AAA011", "葉君璋", date(2026, 1, 1)),
             hm.Term("AAA011", "測試新帥", change))
    monkeypatch.setattr(hm, "load_terms", lambda: terms)

    def new() -> tuple:
        [r] = [r for r in _team("AAA011")["managers"] if r["name"] == "測試新帥"]
        return r["w"], r["l"], r["t"]

    before = new()
    extra = [(9001, change, date(2026, 5, 1), 3, 2),  # 保留賽：5/1 開打、7/1 打完
             (9002, change, None, 1, 4), (9003, change, None, 0, 0), (9004, change, None, 0, 0)]
    for sno, day, orig, home, away in extra:
        db.execute("INSERT INTO cpbl.games (year, kind_code, game_season_code, game_sno, game_date, orig_date, "
                   "home_team_code, away_team_code, home_score, away_score) "
                   "VALUES (2026, 'A', '1', %s, %s, %s, 'AAA011', 'ACN011', %s, %s)", (sno, day, orig, home, away))
    db.execute("INSERT INTO cpbl.game_completion_evidence (year, kind_code, game_sno, evidence_kind) "
               "VALUES (2026, 'A', 9003, 'official_box_final')")

    assert new() == (before[0] + 1, before[1] + 1, before[2] + 1)


def test_offseason_registration_for_a_former_player(db, monkeypatch):
    """新帥只在名單裡（不在 coaches／managers）：球隊頁、教練頁、球員頁都看得到 0 場，前任 2026 不變。"""
    db.execute("INSERT INTO cpbl.players (id, name) VALUES ('T476000001', '測試新帥')")
    db.execute("INSERT INTO cpbl.coaches (year, team_code, name, pos) VALUES (2026, 'AEO011', '後藤光尊', '一軍總教練')")
    monkeypatch.setattr(hm, "load_terms", lambda: (*TERMS_2026, hm.Term("AEO011", "測試新帥", date(2026, 12, 1))))
    monkeypatch.setattr(hm, "taipei_today", lambda: date(2026, 12, 2))

    page = _team("AEO011")

    assert _spans(page["managers"], "後藤光尊") == [(2026, 2026, 59, 61, 0)]
    [row] = [r for r in page["managers"] if r["name"] == "測試新帥"]
    assert (row["from"], row["g"], row["not_yet_played"], row["era"]) == (2027, 0, True, "富邦悍將")
    assert [c["name"] for c in page["coaches"] if c["pos"] == "一軍總教練"] == ["測試新帥"]
    [era] = people.coach_profile("測試新帥")["manager_eras"]
    assert (era["from_year"], era["g"], era["not_yet_played"], era["team_name"]) == (2027, 0, True, "富邦")
    assert players.player_career.__wrapped__("T476000001")["manager_stats"] == [era]


def test_coach_card_lists_the_manager_without_a_coaches_snapshot(db):
    """基底的 ``cpbl.coaches`` 沒有富邦（空快照）：「現役教練團」仍照名單顯示現任；轉賣前的舊隊碼不顯示。"""
    db.execute("DELETE FROM cpbl.coaches WHERE team_code IN ('AEO011', 'AEM011')")

    assert [(c["pos"], c["name"], c["uniform_no"]) for c in _team("AEO011")["coaches"]] == [
        ("一軍總教練", "後藤光尊", None)]
    assert _team("AEM011")["coaches"] == []


@pytest.mark.parametrize(("today", "first_season"), [
    (date(2026, 10, 25), 2026),  # 3 勝 2 敗：10/27 的第 7 戰還可能打
    (date(2026, 10, 26), 2027), (date(2026, 10, 27), 2027), (date(2026, 10, 28), 2027),
])
def test_unneeded_final_game_does_not_keep_the_season_open(db, monkeypatch, today, first_season):
    """真 SQL＋真的收官判定：封王後沒打的 2026/C/7 不算剩餘賽程，10/27 就任的新帥當天就是 2027。"""
    monkeypatch.setattr(hm, "taipei_today", lambda: today)
    monkeypatch.setattr(hm, "load_terms", lambda: (*TERMS_2026, hm.Term("AAA011", "測試新帥", date(2026, 10, 27))))

    [row] = [r for r in _team("AAA011")["managers"] if r["name"] == "測試新帥"]

    assert (row["from"], row["to"], row["g"], row["not_yet_played"]) == (first_season, first_season, 0, True)
    [era] = people.coach_profile("測試新帥")["manager_eras"]
    assert (era["from_year"], era["g"], era["not_yet_played"]) == (first_season, 0, True)


def test_closure_sql_error_does_not_take_the_endpoints_down(db, monkeypatch, caplog):
    """真 SQL 錯誤（收官判定要讀的 ``team_standings`` 不見了）：三個端點仍回 200，整份回應與判定「不明」時相同。

    同一交易內排在它後面的查詢（奪冠、履歷、名單…）也要照常，所以比對整份 JSON，不只比總教練列。"""
    from fastapi.testclient import TestClient

    from cpbl.api.main import app
    from cpbl.api.response_cache import CACHE

    monkeypatch.setattr(hm, "taipei_today", lambda: date(2026, 10, 26))  # 封王當天：2026/C/7 還沒過日期
    monkeypatch.setattr(hm, "load_terms", lambda: (*TERMS_2026, hm.Term("AAA011", "測試新帥", date(2026, 10, 27))))
    client = TestClient(app, raise_server_exceptions=False)
    paths = ("/api/v1/teams/AAA011/players", "/api/v1/people/coach/葉君璋",
             f"/api/v1/players/{PLAYER_IDS['葉君璋']}/career")

    def get() -> list[tuple[int, dict | str]]:
        CACHE.clear()
        try:
            replies = [client.get(p) for p in paths]
            return [(r.status_code, r.json() if r.status_code == 200 else r.text) for r in replies]
        finally:
            CACHE.clear()

    with monkeypatch.context() as m:
        m.setattr(season_close, "read_major", lambda *_, **__: season_close.LeagueClosure(
            season_close.MAJOR, 2026, False, "unknown"))
        unknown = get()
    assert [status for status, _ in unknown] == [200, 200, 200]
    db.execute("ALTER TABLE cpbl.team_standings RENAME TO team_standings_gone")

    failed = get()

    assert [status for status, _ in failed] == [200, 200, 200]
    assert failed == unknown
    page, coach, player = (body for _, body in failed)
    assert _spans(page["managers"], "測試新帥") == [(2026, 2026, 0, 0, 0)]
    assert _spans(page["managers"], "葉君璋") == _spans([r for r in coach["manager_eras"] if r["team_code"] == "AAA011"]) \
        == EXPECTED["AAA011", "葉君璋"]
    assert player["manager_stats"] == coach["manager_eras"]
    assert "UndefinedTable" in caplog.text


def test_returning_manager_gets_a_separate_unplayed_row(db, monkeypatch):
    """帶過部分 2026 的人休季回任：三個端點都多一列 2027「尚未出賽」，2019–2026 只算他自己帶的場次。"""
    monkeypatch.setattr(hm, "taipei_today", lambda: date(2026, 12, 2))
    monkeypatch.setattr(hm, "load_terms", lambda: (*TERMS_2026, hm.Term("AAA011", "代理", date(2026, 9, 1)),
                                                   hm.Term("AAA011", "葉君璋", date(2026, 12, 1))))

    page = {name: _spans(_team("AAA011")["managers"], name) for name in ("葉君璋", "代理")}
    eras = people.coach_profile("葉君璋")["manager_eras"]

    before, waiting = page["葉君璋"]
    [interim] = page["代理"]
    assert before[:2] == (2019, 2026) and waiting == (2027, 2027, 0, 0, 0)
    assert tuple(a + b for a, b in zip(before[2:], interim[2:], strict=True)) == EXPECTED["AAA011", "葉君璋"][0][2:]
    assert [r["not_yet_played"] for r in eras if r["team_code"] == "AAA011"] == [False, True]
    assert _spans([r for r in eras if r["team_code"] == "AAA011"]) == page["葉君璋"]
    assert players.player_career.__wrapped__(PLAYER_IDS["葉君璋"])["manager_stats"] == eras


def test_wiki_row_without_an_end_year_is_read_through_2025(db):
    """結束年是 NULL 的既有列：真 SQL 截到 2025 再接 2026，三個端點一致。"""
    db.execute("UPDATE cpbl.managers SET to_year = NULL WHERE team_code = 'ACN011' AND name = '平野惠一'")

    _assert_three_endpoints("ACN011", "平野惠一")


def test_unreadable_list_keeps_the_pages_up(db, monkeypatch):
    def broken():
        raise hm.HeadManagersError("broken")

    monkeypatch.setattr(hm, "load_terms", broken)

    assert _spans(_team("AAA011")["managers"], "葉君璋") == [(2019, 2025, 282, 304, 14)]
    assert people.coach_profile("後藤光尊")["manager_eras"] == []


@pytest.mark.parametrize(("team", "name"), list(CORRECTED))
def test_corrected_terms_agree_on_all_three_pages(db, team, name):
    """#494：校正過的人在球隊頁、教練頁、球員頁的任期與戰績相同；無法確認的戰績三頁都是空值加註記。"""
    db.execute("INSERT INTO cpbl.players (id, name) SELECT 'T494000001', %s "
               "WHERE NOT EXISTS (SELECT 1 FROM cpbl.players WHERE name = %s)", (name, name))
    team_rows = [r for r in _team(team)["managers"] if r["name"] == name]
    eras = people.coach_profile(name)["manager_eras"]
    coach_rows = [r for r in eras if r["team_code"] == team]

    assert _spans(team_rows) == _spans(coach_rows) == [(a, b, w, lo, t) for a, b, _g, w, lo, t in CORRECTED[team, name]]
    fields = ("g", "win_pct", "postseason", "championships", "record_unverified")
    assert [[r[f] for f in fields] for r in team_rows] == [[r[f] for f in fields] for r in coach_rows]
    ids = [i for (i,) in db.execute("SELECT id FROM cpbl.players WHERE name = %s", (name,)).fetchall()]
    if len(ids) == 1:  # 同名多人時球員頁刻意不歸戶
        assert players.player_career.__wrapped__(ids[0])["manager_stats"] == eras


def test_style_marks_come_from_the_list(db):
    """真 SQL：六隊 2026 標名單上的總教練（球季結束後仍在）。"""
    assert {team: hm.season_main_managers(db.cursor(), team) for team in OPENING_2026} == {
        team: {2026: name} for team, name in OPENING_2026.items()}


def test_style_page_is_not_bounded_by_the_research_sample(db, monkeypatch):
    """真 SQL：研究樣本終點早於最新球季時，球風頁仍列出最新球季與名單上的總教練（2027 起就是這個情形）。"""
    [(home, away)] = db.execute(
        "SELECT DISTINCT g.home_team_code, g.away_team_code FROM cpbl.games g JOIN cpbl.batting_gamelog b "
        "USING (year, kind_code, game_sno) WHERE g.year = 2026 AND g.kind_code = 'A'").fetchall()

    @contextmanager
    def shared():
        yield db

    monkeypatch.setattr(team_style, "conn", shared)
    monkeypatch.setattr(style_axes, "YEAR_TO", 2025)
    for team in (home, away):
        response_cache.CACHE.clear()
        try:
            seasons = team_style.team_style_payload(team)["seasons"]
        finally:
            response_cache.CACHE.clear()
        assert (seasons[-1]["year"], seasons[-1]["manager"]) == (2026, OPENING_2026[team])
