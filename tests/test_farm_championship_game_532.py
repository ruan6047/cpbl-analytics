"""#532 二軍總冠軍賽（F）單場頁：端點要收，但不掛一軍的戰績與打擊率。"""

from __future__ import annotations

import re
from contextlib import contextmanager
from datetime import date

import pytest
from fastapi.testclient import TestClient

from cpbl.api.main import app
from cpbl.api.routers import games

GAME = {"year": 2025, "kind_code": "F", "game_sno": 2, "game_date": date(2025, 9, 28), "venue": "斗六",
        "away_team_name": "客二軍", "away_team_code": "ACN022", "away_score": 3,
        "home_team_name": "主二軍", "home_team_code": "AEO022", "home_score": 5,
        "home_starter_id": "P1", "away_starter_id": "P2", "winning_pitcher_id": "P1",
        "losing_pitcher_id": "P9", "closer_id": "P3", "mvp_id": None, "delay_kind": None,
        "orig_date": None, "present_status": 1, "completed": True}


class _Cursor:
    """games 主列、主檔姓名與逐場登錄名各回固定資料；其他表都沒有這場的資料。"""

    def __init__(self, log):
        self.log, self.rows, self.description = log, [], []

    def execute(self, sql, params=None):
        sql = " ".join(sql.split())
        self.log.append(sql)
        self.rows, self.description = [], [("x",)]
        if "FROM cpbl.games WHERE year = %s" in sql:
            self.description, self.rows = [(k,) for k in GAME], [tuple(GAME.values())]
        elif "FROM cpbl.players WHERE id = ANY" in sql:
            self.rows = [(i, f"投手{i}") for i in ("P1", "P2", "P3")]
        elif "FROM cpbl.pitching_gamelog WHERE pitcher_acnt = ANY" in sql:
            assert params == {"ids": ["P9"]}      # 只查主檔缺的人
            self.rows = [("P9", "#李斯特")]
        elif "SELECT EXISTS" in sql:
            self.rows = [(False,)]
        elif "SELECT player_id, avg FROM cpbl.batting_current" in sql:
            raise AssertionError("二軍總冠軍賽不得查一軍打擊率")
        return self

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


@pytest.fixture
def client(monkeypatch):
    log: list[str] = []

    class _Conn:
        def cursor(self):
            return _Cursor(log)

    @contextmanager
    def fake():
        yield _Conn()

    def no_first_team_records(season):
        raise AssertionError("二軍總冠軍賽不得取一軍戰績")

    monkeypatch.setattr(games, "conn", fake)
    monkeypatch.setattr(games, "get_public_live_snapshot", lambda *a: None)
    monkeypatch.setattr(games.matchup, "team_stats", no_first_team_records)
    monkeypatch.setattr(games.pitcher_decisions, "game_decisions", lambda *a: {})
    monkeypatch.setattr(games.pitch_type_live, "annotate", lambda snapshot, season: snapshot)
    return TestClient(app)   # 不進 with：不跑 lifespan


def test_live_returns_score_and_pitchers_without_first_team_numbers(client):
    r = client.get("/api/v1/games/2/live?season=2025&kind_code=F")
    assert r.status_code == 200
    body = r.json()
    assert (body["game"]["away_score"], body["game"]["home_score"]) == (3, 5)
    assert body["people"] == {"P1": "投手P1", "P2": "投手P2", "P3": "投手P3", "P9": "李斯特"}
    assert (body["records"], body["batter_avg"], body["decision_counts"]) == ({}, {}, None)


@pytest.mark.parametrize("path", ["status", "live", "winprob", "milestones"])
def test_all_four_endpoints_accept_f_and_still_reject_unknown_kinds(path):
    spec = app.openapi()["paths"][f"/api/v1/games/{{game_sno}}/{path}"]["get"]["parameters"]
    pattern = next(p for p in spec if p["name"] == "kind_code")["schema"]["pattern"]
    assert re.match(pattern, "F")
    assert not re.match(pattern, "X")
