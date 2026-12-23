"""#478 驗收 2：跨年後「本季」相關查詢取對年份（對戰洞察母體、非一軍例行賽的打者打擊率）。

本季一律由 ``cpbl.api.season`` 決定（#490），這裡設定「今天」與已知首場日，執行實際 SQL。
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import date

import pytest

from cpbl.api import matchups, season
from cpbl.api.routers import games

ONLY_2026 = {"2026": "2026-03-28"}
BOTH = {"2026": "2026-03-28", "2027": "2027-03-27"}


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
    monkeypatch.setattr(matchups, "_universe_cache", {})
    season.reset_for_test()
    yield
    season.reset_for_test()


def _at(monkeypatch, day: date, openings: dict[str, str] | None) -> None:
    monkeypatch.setattr(season, "_today", lambda: day)
    if openings is not None:
        assert season.refresh(lambda sql, params=(): openings)


class _Cursor:
    """把 psycopg 參數寫法換成 SQLite 可執行的寫法，其餘照原 SQL 執行。"""

    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def execute(self, sql, params=None):
        if isinstance(params, dict):
            self.result = self.db.execute(re.sub(r"%\((\w+)\)s", r":\1", sql), params)
        else:
            sql = sql.replace("= ANY(%s)", "IN (SELECT value FROM json_each(?))").replace("%s", "?")
            self.result = self.db.execute(
                sql, tuple(json.dumps(p) if isinstance(p, list) else p for p in params or ()))
        return self

    def fetchall(self):
        return self.result.fetchall()


@pytest.fixture
def db():
    con = sqlite3.connect(":memory:")
    con.execute("ATTACH DATABASE ':memory:' AS cpbl")
    con.executescript("""
        CREATE TABLE cpbl.batting_seasons(player_id TEXT, year INT, ab INT, h INT, b2 INT, b3 INT,
            hr INT, bb INT, ibb INT, hbp INT, sf INT);
        CREATE TABLE cpbl.batting_current AS SELECT *, 0.0 AS avg FROM cpbl.batting_seasons WHERE 0;
        CREATE TABLE cpbl.pitching_seasons(player_id TEXT, year INT, bf INT, h INT, hr INT,
            bb INT, ibb INT, hbp INT);
        CREATE TABLE cpbl.pitching_current(player_id TEXT, year INT, pa INT, h INT, hr INT,
            bb INT, ibb INT, hbp INT);
        CREATE TABLE cpbl.batter_pitcher_matchups(hitter_acnt TEXT, pitcher_acnt TEXT, kind_code TEXT,
            year INT, at_bats INT, singles INT, doubles INT, triples INT, home_runs INT, bb INT,
            ibb INT, hbp INT, sac_fly INT);
    """)
    # 正式庫 2026-12-22 的形狀：兩張永久季表已有 2026，投球當季表另留 2025。
    for year, ab in ((2025, 100), (2026, 200)):
        con.execute("INSERT INTO cpbl.batting_seasons VALUES ('1',?,?,30,0,0,0,0,0,0,0)", (year, ab))
        con.execute("INSERT INTO cpbl.pitching_seasons VALUES ('2',?,?,30,0,0,0,0)", (year, ab))
        con.execute("INSERT INTO cpbl.pitching_current VALUES ('2',?,?,30,0,0,0,0)", (year, ab))
    con.execute("INSERT INTO cpbl.batting_current VALUES ('1',2026,200,30,0,0,0,0,0,0,0,0.150)")
    yield con
    con.close()


def _start_2027(con: sqlite3.Connection) -> None:
    con.execute("INSERT INTO cpbl.batting_current VALUES ('1',2027,40,20,0,0,0,0,0,0,0,0.500)")
    con.execute("INSERT INTO cpbl.pitching_current VALUES ('2',2027,40,20,0,0,0,0)")


def _opps(con, from_year: int = 9999, to_year: int = 9999) -> tuple[int, int]:
    u = matchups.load_insight_universe(_Cursor(con), "A", from_year, to_year)
    return u.hitter_opps["1"], u.pitcher_opps["2"]


# ---------------------------------------------------------------- 對戰洞察母體
def test_career_pool_in_january_is_through_2026(monkeypatch, db) -> None:
    _at(monkeypatch, date(2027, 1, 15), ONLY_2026)
    assert _opps(db) == (300, 300)


def test_career_pool_ignores_rows_beyond_the_current_season(monkeypatch, db) -> None:
    """開幕前就算當季表先出現 2027 的列，生涯母體上界仍是本季 2026。"""
    _at(monkeypatch, date(2027, 3, 26), BOTH)
    _start_2027(db)
    assert _opps(db) == (300, 300)


def test_career_pool_includes_2027_once_the_season_has_games(monkeypatch, db) -> None:
    _at(monkeypatch, date(2027, 3, 28), BOTH)
    _start_2027(db)
    assert _opps(db) == (340, 340)
    assert _opps(db, 2027, 2027) == (40, 40)   # 指定 2027 也要有母體
    assert _opps(db, 2026, 2026) == (200, 200)  # 指定 2026 不受影響、也不重複計


def test_career_pool_cache_does_not_outlive_the_season_switch(monkeypatch, db) -> None:
    _at(monkeypatch, date(2027, 3, 26), BOTH)
    _start_2027(db)
    assert _opps(db) == (300, 300)
    monkeypatch.setattr(season, "_today", lambda: date(2027, 3, 27))
    assert _opps(db) == (340, 340)


def test_career_pool_when_the_season_was_never_loaded(monkeypatch, db) -> None:
    """取不到首場日：沿用 #490 的日期推定（1–3 月取去年）。"""
    _at(monkeypatch, date(2027, 1, 15), None)
    assert _opps(db) == (300, 300)


# ---------------------------------------------------------------- 單場打者打擊率（非一軍例行賽）
class _LiveCursor(_Cursor):
    """``game_live`` 的其餘查詢回固定列；只有讀 ``batting_current`` 的那一支真的執行。"""

    def __init__(self, db, year: int, kind: str):
        super().__init__(db)
        self.game = (year, kind, 1, f"{year}-10-20", "V", "H", True)

    def execute(self, sql, params=None):
        self.description, self.rows = [("x",)], []
        if "batting_current" in sql:
            self.rows = super().execute(sql, params).result.fetchall()
        elif "FROM cpbl.games WHERE" in sql:
            self.description = [(c,) for c in ("year", "kind_code", "game_sno", "game_date",
                                               "away_team_code", "home_team_code", "completed")]
            self.rows = [self.game]
        elif "FROM cpbl.game_livelog WHERE" in sql:
            self.description, self.rows = [("hitter_acnt",), ("main_event_no",)], [("1", 1)]
        elif "EXISTS" in sql:
            self.rows = [(False,)]
        return self

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


def _batter_avg(monkeypatch, db, year: int, kind: str) -> dict:
    @contextmanager
    def factory():
        class _C:
            def cursor(self):
                return _LiveCursor(db, year, kind)
        yield _C()

    monkeypatch.setattr(games, "conn", factory)
    monkeypatch.setattr(games.pitcher_decisions, "game_decisions", lambda *_: {})
    monkeypatch.setattr(games, "_decision_counts", lambda *_: None)
    monkeypatch.setattr(games.matchup, "team_stats", lambda *_: {})
    monkeypatch.setattr(games, "get_public_live_snapshot", lambda *_: None)
    return games.game_live(1, season=year, kind_code=kind)["batter_avg"]


@pytest.mark.parametrize("kind", ["C", "E", "D"])
def test_live_batter_avg_reads_the_season_of_the_game(monkeypatch, db, kind) -> None:
    for first in (2026, 2027):  # 兩種插入順序都要對，不靠列的先後
        db.execute("DELETE FROM cpbl.batting_current")
        for year in (first, 4053 - first):
            db.execute("INSERT INTO cpbl.batting_current(player_id,year,avg) VALUES ('1',?,?)",
                       (year, {2026: 0.150, 2027: 0.500}[year]))
        assert _batter_avg(monkeypatch, db, 2026, kind) == {"1": 0.150}
        assert _batter_avg(monkeypatch, db, 2027, kind) == {"1": 0.500}


def test_live_batter_avg_is_absent_when_that_season_has_no_row(monkeypatch, db) -> None:
    """2027 還沒有打擊列時不拿 2026 的打擊率充數（缺則不放）。"""
    assert _batter_avg(monkeypatch, db, 2027, "D") == {}
