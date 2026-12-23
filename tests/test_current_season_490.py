"""#490：本季規則、不重啟切換、失敗處置（T1／T2／T7）與首場日 SQL（T4，只在隔離庫）。"""

from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from datetime import UTC, date, datetime

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cpbl import db
from cpbl.api import prewarm, response_cache, season
from cpbl.api.main import app
from cpbl.api.routers import info, standings, teams
from cpbl.api.ttl_cache import SWRCache

D = date
R26 = {2026: D(2026, 3, 28)}
BOTH = {**R26, 2027: D(2027, 3, 27)}
JSON_BOTH = {"2026": "2026-03-28", "2027": "2027-03-27"}


def _load(raw) -> bool:
    return season.refresh(lambda sql, params=(): raw)


def _set_today(monkeypatch, day: date) -> None:
    monkeypatch.setattr(season, "_today", lambda: day)


# ---------------------------------------------------------------- T1 規則
@pytest.mark.parametrize("openings,today,want", [
    (R26, D(2027, 1, 15), 2026),                                # 跨年、沒有 2027 賽程
    (BOTH, D(2027, 3, 26), 2026),                               # 賽程已匯入、開幕前一天
    (BOTH, D(2027, 3, 27), 2027),                               # 開幕日當天
    (R26, D(2027, 5, 1), 2026),                                 # 賽程一直沒匯入
    ({**R26, 2027: D(2027, 4, 2)}, D(2027, 3, 28), 2026),       # 只匯入部分賽程：晚切、不早切
    ({}, D(2027, 1, 15), None),
])
def test_season_on(openings, today, want) -> None:
    assert season.season_on(openings, today) == want


@pytest.mark.parametrize("today,want", [
    (D(2026, 12, 31), 2026), (D(2027, 1, 15), 2026), (D(2027, 3, 31), 2026), (D(2027, 4, 1), 2027),
])
def test_never_loaded_falls_back_by_month(monkeypatch, today, want) -> None:
    _set_today(monkeypatch, today)
    assert season.current_season() == want


def test_fallback_is_not_locked_in(monkeypatch) -> None:
    """推定值不鎖定：4 月讀不到庫先推 2027，讀到「2027 沒匯入」後要改回 2026。"""
    _set_today(monkeypatch, D(2027, 4, 10))
    assert season.current_season() == 2027
    assert _load({"2026": "2026-03-28"})
    assert season.current_season() == 2026


def test_never_goes_back_within_the_process(monkeypatch) -> None:
    """開幕日全延、列上又沒留原定日：開幕日當天讀過賽程（正式每 60 秒一次）的行程仍維持 2027。"""
    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 3, 27))
    assert season.current_season() == 2027
    _load(JSON_BOTH)
    _load({"2026": "2026-03-28", "2027": "2027-03-30"})
    _set_today(monkeypatch, D(2027, 3, 28))
    assert season.current_season() == 2027


def test_opening_day_read_locks_even_without_requests(monkeypatch) -> None:
    """開幕日當天讀到的賽程就算數，不必剛好有請求進來。"""
    _set_today(monkeypatch, D(2027, 3, 27))
    _load(JSON_BOTH)
    _load({"2026": "2026-03-28", "2027": "2027-03-30"})
    assert season.current_season() == 2027


def test_reschedule_before_the_old_opening_day_is_not_locked_out(monkeypatch) -> None:
    """審核 r1 F1：原定日前已改期並移除原定日，但 00:00 時記憶體還是舊的；下一次讀到新日期就要改正。"""
    _set_today(monkeypatch, D(2027, 3, 26))
    _load(JSON_BOTH)
    assert season.current_season() == 2026
    _set_today(monkeypatch, D(2027, 3, 27))
    season.current_season()  # 改期後第一次重讀之前的請求
    _load({"2026": "2026-03-28", "2027": "2027-04-02"})
    assert season.current_season() == 2026
    _set_today(monkeypatch, D(2027, 4, 2))
    assert season.current_season() == 2027


def test_read_started_before_midnight_does_not_lock(monkeypatch) -> None:
    """讀取跨過 00:00：查到的可能是午夜前的賽程，不能當成「開幕日當天仍是這天」。"""
    _set_today(monkeypatch, D(2027, 3, 26))

    def scalar(sql, params=()):
        _set_today(monkeypatch, D(2027, 3, 27))
        return JSON_BOTH

    season.refresh(scalar)
    season.current_season()
    _load({"2026": "2026-03-28", "2027": "2027-04-02"})
    assert season.current_season() == 2026


def test_today_is_the_taipei_date(monkeypatch) -> None:
    """切換點是台北 00:00（UTC 前一天 16:00），與主機時區無關。"""
    class _Clock(datetime):
        at = datetime(2027, 3, 26, 15, 59, 59, tzinfo=UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.at.astimezone(tz)

    monkeypatch.setattr(season, "datetime", _Clock)
    _load(JSON_BOTH)
    assert season.current_season() == 2026
    _Clock.at = datetime(2027, 3, 26, 16, 0, 0, tzinfo=UTC)
    assert season.current_season() == 2027


# ---------------------------------------------------------------- T7 失敗處置
@pytest.mark.parametrize("raw", [None, {}, 1, "x", [1], {"abc": "2027-03-27"}, {"2027": "bad"}, {"2027": None}])
def test_bad_results_keep_the_last_good_openings(monkeypatch, raw) -> None:
    _load(JSON_BOTH)
    assert _load(raw) is False
    _set_today(monkeypatch, D(2027, 3, 27))
    assert season.current_season() == 2027


def test_db_error_keeps_the_last_good_openings(monkeypatch) -> None:
    def boom(sql, params=()):
        raise psycopg.errors.QueryCanceled("statement timeout")

    _load(JSON_BOTH)
    assert season.refresh(boom) is False
    _set_today(monkeypatch, D(2027, 3, 27))
    assert season.current_season() == 2027


class _FakeDb:
    def __init__(self, openings) -> None:
        self.openings, self.season_params = openings, []

    @contextmanager
    def open_scalar(self):
        def scalar(sql, params=()):
            if sql == season.OPENINGS_SQL:
                if isinstance(self.openings, Exception):
                    raise self.openings
                return self.openings
            if params:
                self.season_params.append(params[0])
            return None if "max(" in sql or "cv_metrics" in sql else 10
        yield scalar


def test_info_stays_running_when_only_the_openings_query_fails(monkeypatch) -> None:
    fake = _FakeDb(RuntimeError("timeout"))
    monkeypatch.setattr(info, "_open_scalar", fake.open_scalar)
    _set_today(monkeypatch, D(2027, 1, 15))
    res = TestClient(app).get("/api/info")
    assert res.status_code == 200
    assert res.json()["status"] == "running"
    assert res.json()["metrics"]["current_season"] == 2026
    assert res.json()["metrics"]["batters_tracked"] == 10


# ---------------------------------------------------------------- T2 不重啟切換
class _Rows(list):
    def fetchall(self):
        return list(self)

    def fetchone(self):
        return self[0] if self else None


def _years_conn(years):
    @contextmanager
    def conn():
        class _C:
            def execute(self, *_a, **_k):
                return _Rows((y,) for y in years)
        yield _C()
    return conn


def test_switches_at_opening_day_without_restart(monkeypatch) -> None:
    """同一行程把今天由 03-26 換到 03-27：端點預設、年份清單、/api/info 都變 2027。"""
    fake = _FakeDb(JSON_BOTH)
    monkeypatch.setattr(info, "_open_scalar", fake.open_scalar)
    monkeypatch.setattr(db, "configure_api_timeouts", lambda **kw: None)
    monkeypatch.setattr(standings, "conn", _years_conn([2026, 2025]))
    monkeypatch.setattr(teams, "upcoming_records", lambda code, season: {"season": season})
    _set_today(monkeypatch, D(2027, 3, 26))
    with TestClient(app) as client:
        def seen() -> dict:
            info._refresh()  # 背景重算（正式每 60 秒）
            return {
                "info": client.get("/api/info").json()["metrics"]["current_season"],
                "seasons": client.get("/api/v1/seasons").json(),
                "farm": client.get("/api/v1/seasons?kind_code=D").json(),
                "default": client.get("/api/v1/teams/AAA011/upcoming-records").json()["season"],
                "explicit": client.get("/api/v1/teams/AAA011/upcoming-records?season=2026").json()["season"],
            }

        assert seen() == {
            "info": 2026, "default": 2026, "explicit": 2026,
            "seasons": {"years": [2026, 2025], "current_season": 2026},
            "farm": {"years": [2026, 2025], "current_season": 2026},
        }
        _set_today(monkeypatch, D(2027, 3, 27))
        assert seen() == {
            "info": 2027, "default": 2027, "explicit": 2026,
            "seasons": {"years": [2027, 2026, 2025], "current_season": 2027},
            "farm": {"years": [2026, 2025], "current_season": 2027},
        }
    assert set(fake.season_params) == {2026, 2027}


def test_farm_opening_first_does_not_switch(monkeypatch) -> None:
    """二軍先開打：二軍清單多出 2027，本季仍是 2026。"""
    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 3, 26))
    monkeypatch.setattr(standings, "conn", _years_conn([2027, 2026]))
    assert standings.seasons(kind_code="D") == {"years": [2027, 2026], "current_season": 2026}


def test_cache_key_changes_for_endpoints_without_a_season_param(monkeypatch) -> None:
    calls = []

    @response_cache.cached
    def no_season_param() -> int:
        calls.append(1)
        return season.current_season()

    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 3, 26))
    assert [no_season_param(), no_season_param()] == [2026, 2026]
    _set_today(monkeypatch, D(2027, 3, 27))
    assert no_season_param() == 2027
    assert len(calls) == 2


def test_refresher_rolls_prewarm_to_the_new_season(monkeypatch) -> None:
    cache = SWRCache(600)
    r = response_cache.Refresher(cache)
    stop, runs = threading.Event(), []

    def warm(_stop) -> None:
        y = season.current_season()
        runs.append(y)
        cache.get(("k", y), lambda: y, pin=True)

    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 3, 26))
    assert r.roll_season(warm, stop) is True   # 首次（尚未記錄本季）
    assert r.roll_season(warm, stop) is False
    _set_today(monkeypatch, D(2027, 3, 27))
    assert r.roll_season(warm, stop) is True
    assert runs == [2026, 2027]
    assert {k: e.pinned for k, e in cache._data.items()} == {("k", 2027): True}


def test_season_correction_does_not_serve_content_computed_in_the_wrong_season(monkeypatch) -> None:
    """F1 連帶：短暫切到 2027 時，背景會用 2027 重算 2026 的鍵；改回 2026 後不得再拿到那份內容。"""
    r = response_cache.Refresher(response_cache.CACHE)
    stop = threading.Event()

    @response_cache.cached
    def no_season_param() -> int:
        return season.current_season()

    _set_today(monkeypatch, D(2027, 3, 26))
    _load(JSON_BOTH)
    r.roll_season(None, stop)
    assert no_season_param() == 2026
    _set_today(monkeypatch, D(2027, 3, 27))
    r.roll_season(None, stop)
    for key in list(response_cache.CACHE._data):
        response_cache.CACHE.refresh_key(key)
    _load({"2026": "2026-03-28", "2027": "2027-04-02"})
    assert no_season_param() == 2026


# ---------------------------------------------------------------- 回應標頭（前端快取綁定，審核 r1 F2）
def _season_app(handler) -> TestClient:
    a = FastAPI()
    a.get("/x")(handler)
    a.add_middleware(season.SeasonHeaderMiddleware)
    return TestClient(a)


def test_every_response_says_which_season_answered(monkeypatch) -> None:
    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 3, 26))
    client = _season_app(lambda: {})
    assert client.get("/x").headers["x-cpbl-season"] == "2026"
    _set_today(monkeypatch, D(2027, 3, 27))
    assert client.get("/x").headers["x-cpbl-season"] == "2027"


def test_response_spanning_the_switch_matches_neither_season(monkeypatch) -> None:
    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 3, 26))

    def slow() -> dict:
        _set_today(monkeypatch, D(2027, 3, 27))
        return {}

    assert _season_app(slow).get("/x").headers["x-cpbl-season"] == "2026-2027"


def test_real_app_sends_the_season_header(monkeypatch) -> None:
    _load(JSON_BOTH)
    _set_today(monkeypatch, D(2027, 1, 15))
    monkeypatch.setattr(standings, "conn", _years_conn([2026]))
    r = TestClient(app).get("/api/v1/seasons")
    assert (r.json()["current_season"], r.headers.get("x-cpbl-season")) == (2026, "2026")


def test_prewarm_jobs_use_the_season_at_call_time(monkeypatch) -> None:
    seen = []
    monkeypatch.setattr(prewarm, "_active_teams", lambda: ["AAA011"])
    monkeypatch.setattr(teams.team_upcoming_records, "warm", lambda **kw: seen.append(kw["season"]))
    _load(JSON_BOTH)
    for day in (D(2027, 3, 26), D(2027, 3, 27)):
        _set_today(monkeypatch, day)
        dict(prewarm.jobs())["upcoming-records AAA011"]()
    assert seen == [2026, 2027]


# ---------------------------------------------------------------- T4 首場日 SQL（隔離 Postgres）
def test_openings_sql_on_postgres() -> None:
    dsn = os.environ.get("CPBL_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("未設 CPBL_ISOLATED_TEST_DSN（自行擁有的隔離 Postgres）")
    rows = [
        (2026, "A", "2026-03-28", None),
        (2026, "A", "2026-03-29", None),
        (2027, "A", "2027-08-01", "2027-03-27"),   # 開幕戰延賽，保留原定日
        (2027, "A", "2027-03-28", None),
        (2027, "A", None, None),                   # 缺日期
        (2027, "A", "2026-12-01", None),           # 日期年份與球季不符
        (2027, "D", "2027-03-20", None),           # 二軍先開打
        (2027, "G", "2027-03-01", None),           # 熱身賽
        (2028, "A", None, None),                   # 整年都沒有可用日期
    ]
    with psycopg.connect(dsn) as c:
        def scalar(sql, params=()):
            return c.execute(sql, params).fetchone()[0]

        if scalar("SELECT to_regclass('cpbl.games')") is not None:
            pytest.fail("隔離庫已有 cpbl.games：拒絕在疑似真實資料庫上建表寫列")
        # 全部在一個交易內，結束時回滾，不留東西。
        c.execute("CREATE SCHEMA IF NOT EXISTS cpbl")
        c.execute("CREATE TABLE cpbl.games (year int, kind_code text, game_date date, orig_date date)")
        assert scalar(season.OPENINGS_SQL) is None, "空表回 NULL，不是例外"
        c.cursor().executemany("INSERT INTO cpbl.games VALUES (%s,%s,%s,%s)", rows)
        assert scalar(season.OPENINGS_SQL) == JSON_BOTH
        assert season.refresh(scalar) is True
        c.rollback()
    assert season.season_on(season._openings, D(2027, 3, 26)) == 2026
    assert season.season_on(season._openings, D(2027, 3, 27)) == 2027
