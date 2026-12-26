"""#510 對戰資料日期：每個賽別含到哪一天的比賽，由三支對戰 API 與賽前快照帶出（隔離 PostgreSQL；``CPBL_ISOLATED_TEST_DSN`` 未設即略過）。

``season`` 是補正後、2027 季中的庫；``origin`` 是補正前、只有 2018–2026 的庫。球員與數字都是假值。
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from cpbl import db
from cpbl.api import season as current
from cpbl.api.main import app
from cpbl.ingest import matchup_correction as correction
from cpbl.ingest import matchup_store as store
from cpbl.pregame import reader
from tests.matchups_478 import dump, play, player, run_handbook
from tests.season_clock_478 import TZ
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_matchup_correction_478 import _apply, origin  # noqa: F401
from tests.test_vps_season_matchups_478 import YEAR, _do, season  # noqa: F401

CLIENT = TestClient(app)
LIST = f"/api/v1/players/{player(1)}/matchups"
PAIR = "/api/v1/matchups"


@pytest.fixture
def on(monkeypatch):
    """把 API 的本季固定成某一年。"""
    def pin(year):
        monkeypatch.setattr(current, "_floor", None)
        monkeypatch.setattr(current, "_openings", {year: date(year, 3, 28)})
        monkeypatch.setattr(current, "_today", lambda: date(year, 11, 30))
    return pin


def _get(path, **params):
    found = CLIENT.get(path, params=params)
    assert found.status_code == 200, found.text
    return found.json()


def _lists(**params):
    return {kind: _get(LIST, kind_code=kind, **params)["data_through"] for kind in store.KINDS}


def _pair(**params):
    body = _get(PAIR, hitter=player(1), pitcher=player(11), **params)
    return {item["kind_code"]: item["data_through"] for item in body["items"]}


def _last_season():
    """2026 的最後一場：A 有比分就算完賽，C 要官方完賽；之後的一場沒打。"""
    with db.conn() as c:
        play(c, 2026, "A", 1, date(2026, 10, 4), (1, 11, "一安"), final=False)
        play(c, 2026, "C", 6, date(2026, 10, 25), (1, 11, "一安"))
        play(c, 2026, "C", 7, date(2026, 10, 27), (1, 11, "一安"), final=False)


def test_each_kind_follows_the_last_game_it_has_counted(season, on):  # noqa: F811
    on(YEAR)
    _last_season()
    assert _lists() == {"A": "2026-10-04", "C": "2026-10-25", "E": None}      # 2027 還沒算過任何一場
    season.run()
    assert _lists() == {"A": "2027-06-01", "C": "2026-10-25", "E": None}
    season.new_game()
    season.new_game(1, "C", date(YEAR, 6, 1), ((1, 11, "三振"),))
    season.run()
    assert _lists() == {"A": "2027-06-02", "C": "2027-06-01", "E": None}
    assert _pair() == {"A": "2027-06-02", "C": "2027-06-01", "D": None}     # 二軍對戰沒有每日更新，不標日期


def test_the_date_stays_while_a_kind_is_held(season, on):  # noqa: F811
    on(YEAR)
    season.run()
    season.new_game()
    season.new_game(1, "C", date(YEAR, 6, 2), ((1, 11, "三振"),))
    _do("UPDATE cpbl.batting_gamelog SET hits = hits + 1 WHERE kind_code = 'A' AND game_sno = 2")
    assert season.run()[0] == 69
    assert _lists() == {"A": "2027-06-01", "C": "2027-06-02", "E": None}
    _do("UPDATE cpbl.batting_gamelog SET hits = hits - 1 WHERE kind_code = 'A' AND game_sno = 2")
    assert season.run()[0] == 0 and _lists()["A"] == "2027-06-02"


def test_the_date_is_saved_when_only_the_game_day_changes(season, on):  # noqa: F811
    """場數沒變、日期變了（改期補登、舊紀錄還沒有日期）也要寫；都沒變就不寫。"""
    on(YEAR)
    season.run()
    _do("UPDATE cpbl.games SET game_date = %s WHERE year = %s", date(YEAR, 5, 31), YEAR)
    code, result = season.run()
    assert (code, result["A"]["state"], _lists()["A"]) == (0, "verified", "2027-05-31")
    kept = dump(store.SEASON_GAMES)
    assert season.run() == (0, {}) and dump(store.SEASON_GAMES) == kept
    _do(f"UPDATE {store.SEASON_GAMES} SET through_date = NULL")
    assert season.run()[0] == 0 and _lists()["A"] == "2027-05-31"


def test_reset_daily_goes_back_to_last_season_and_the_next_run_brings_it_back(season, on):  # noqa: F811
    on(YEAR)
    _last_season()
    season.run()
    with db.conn() as c:
        correction.reset_daily(c)
    assert _lists()["A"] == "2026-10-04"
    with db.conn() as c:
        assert c.execute(f"SELECT kind_code, games FROM {store.SEASON_GAMES}").fetchall() == [("A", 1)]
    season.run()
    assert _lists()["A"] == "2027-06-01"


def test_only_queries_that_reach_the_current_season_have_a_date(season, on):  # noqa: F811
    _last_season()
    season.run()
    on(YEAR)
    for shown in ({"scope": "career"}, {"scope": "season"}, {"scope": "season", "season": YEAR},
                  {"scope": "range", "from_year": 2026, "to_year": YEAR}):
        assert _lists(**shown)["A"] == "2027-06-01", shown
        assert _pair(**shown)["A"] == "2027-06-01", shown
        assert _get(f"{LIST}/insights", **shown)["data_through"] == "2027-06-01", shown
        assert _get(f"{LIST}/insights", kind_code="C", **shown)["data_through"] == "2026-10-25", shown
    for past in ({"scope": "season", "season": 2026}, {"scope": "range", "from_year": 2018, "to_year": 2026}):
        assert _lists(**past) == dict.fromkeys(store.KINDS), past
        assert _get(f"{LIST}/insights", **past)["data_through"] is None, past


def test_there_is_no_date_before_the_correction_or_after_it_is_withdrawn(origin, on):  # noqa: F811
    on(2026)
    nothing = dict.fromkeys(store.KINDS)
    assert _lists() == _lists(scope="season") == nothing and _pair() == {"A": None}
    _apply(origin)
    assert _lists() == _lists(scope="season") == {"A": "2026-08-01", "C": "2026-10-20", "E": None}
    assert _pair() == {"A": "2026-08-01", "C": "2026-10-20"}
    with db.conn() as c:
        correction.restore(c)
    assert _lists() == nothing


def test_the_handbook_check_before_deploying_shows_the_same_last_games(origin, on):  # noqa: F811
    """手冊〈一次性補正〉步驟 1 的 SQL：它列出的最後一場，就是補正後畫面上的日期。"""
    on(2026)
    [(rows, _)], games = run_handbook("部署前核對")
    assert rows == len(dump())
    _apply(origin)
    assert {kind: day.isoformat() for kind, _, day in games} == {kind: day for kind, day in _lists().items() if day}


def test_the_endpoints_work_before_the_migration(origin, on):  # noqa: F811
    on(2026)
    for table in (store.SEASON_GAMES, store.BASE):
        _do(f"DROP TABLE {table}")
    assert _lists() == dict.fromkeys(store.KINDS) and _pair() == {"A": None}


def test_the_migration_adds_the_column_to_a_table_made_by_an_earlier_draft(isolated_db):  # noqa: F811
    _do(f"ALTER TABLE {store.SEASON_GAMES} DROP COLUMN through_date")
    _do(f"INSERT INTO {store.SEASON_GAMES} (year, kind_code, games) VALUES (2027, 'A', 5)")
    text = (Path(__file__).parents[1] / "migrations/082_matchup_career_base.sql").read_text(encoding="utf-8")
    for _ in range(2):
        with db.conn() as c:
            c.execute(text)
    with db.conn() as c:
        assert c.execute(f"SELECT games, through_date FROM {store.SEASON_GAMES}").fetchall() == [(5, None)]


def test_the_pregame_snapshot_records_the_regular_season_date(season):  # noqa: F811
    season.run()
    season.new_game(1, "C", date(YEAR, 6, 2), ((1, 11, "三振"),))
    season.run()
    target = {"year": YEAR, "schedule_seen_at": datetime(YEAR, 6, 2, tzinfo=TZ), "schedule_hash": "x"}
    with db.conn() as c:
        assert reader.read_sources(c.cursor(), target)["matchups_through"] == "2027-06-01"
    _do(f"DELETE FROM {store.SEASON_GAMES}")
    with db.conn() as c:
        assert reader.read_sources(c.cursor(), target)["matchups_through"] is None      # 沒有值就是空的，不是舊日期
