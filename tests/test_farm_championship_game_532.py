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


# ── 日後補上資料時的兩種狀態：有個人成績沒有逐局、逐局也有 ──────────────────────────
_KEY = {"year": 2025, "kind_code": "F", "game_sno": 2}
BATTING = [{**_KEY, "visiting_home_type": "1", "hitter_acnt": "H1", "hitter_name": "客打者", "at_bats": 4, "hits": 1},
           {**_KEY, "visiting_home_type": "2", "hitter_acnt": "H2", "hitter_name": "主打者", "at_bats": 4, "hits": 2}]
PITCHING = [{**_KEY, "visiting_home_type": side, "pitcher_acnt": acnt, "pitcher_name": f"投手{acnt}",
             "game_result": result, "relief_point": hold, "inning_pitched_cnt": ip, "inning_pitched_div3": 0}
            for side, acnt, result, hold, ip in (("2", "P1", "勝", None, 7), ("2", "P4", None, 1, 1),
                                                 ("2", "P3", None, None, 1), ("1", "P9", "敗", None, 8))]
SCOREBOARD = [{**_KEY, "visiting_home_type": side, "inning_seq": 1, "score_cnt": n} for side, n in (("1", 3), ("2", 5))]


def _event(no, inning, half, hitter, pitcher, away, home):
    return {**_KEY, "main_event_no": str(no), "inning_seq": inning, "visiting_home_type": half, "batting_order": 1,
            "out_cnt": 0, "is_change_player": False, "hitter_acnt": hitter, "hitter_name": f"*{hitter}",
            "pitcher_acnt": pitcher, "pitcher_name": f"*{pitcher}", "catcher_name": None, "content": "一壘安打。",
            "first_base": None, "second_base": None, "third_base": None, "visiting_score": away, "home_score": home}


LIVELOG = [_event(1, 1, "1", "H1", "P1", 0, 0), _event(2, 1, "2", "H2", "P9", 0, 0),
           _event(3, 8, "1", "H1", "P4", 3, 5), _event(4, 9, "1", "H1", "P3", 3, 5)]   # P3 九局領先 2 分登板


class _FilledCursor(_Cursor):
    """補上明細的 F：各表回同一場的假資料，其餘沿用上面的空資料。"""

    def __init__(self, log, tables, closer):
        super().__init__(log)
        self.tables, self.closer = tables, closer

    def execute(self, sql, params=None):
        super().execute(sql, params)
        flat = " ".join(sql.split())
        if "SELECT home_score, away_score, closer_id FROM cpbl.games" in flat:
            self.rows = [(5, 3, self.closer)]
        elif "SELECT home_score, away_score, COALESCE" in flat:
            self.rows = [(5, 3, True)]
        elif "FROM cpbl.games WHERE year = %s" in flat:
            self.rows = [tuple({**GAME, "closer_id": self.closer}.values())]
        else:
            for table, data in self.tables.items():
                if f"FROM cpbl.{table} WHERE year" in flat and data:
                    cols = list(data[0]) if "SELECT *" in flat else [
                        c.strip() for c in flat.split("SELECT ")[1].split(" FROM")[0].split(",")]
                    self.description, self.rows = [(c,) for c in cols], [tuple(r[c] for c in cols) for r in data]
        return self


@pytest.fixture
def filled(client, monkeypatch):
    """回一支函式：給定有哪些表、官方救援投手，回傳各端點的內容。戰績與打擊率的防線沿用 `client`。"""
    from cpbl.models import pitcher_decisions, winprob

    def get(tables, closer):
        class _Conn:
            def cursor(self):
                return _FilledCursor([], tables, closer)

        @contextmanager
        def fake():
            yield _Conn()

        monkeypatch.setattr(games, "conn", fake)
        monkeypatch.setattr(pitcher_decisions, "conn", fake)
        monkeypatch.setattr(games.pitcher_decisions, "game_decisions", REAL_DECISIONS)
        monkeypatch.setattr(games, "_wp_tables", lambda span, kind: (None, None, None))
        monkeypatch.setattr(winprob, "wp_state", lambda *a: 0.5)
        out = {}
        for path in ("status", "live", "winprob", "milestones"):
            r = client.get(f"/api/v1/games/2/{path}?season=2025&kind_code=F")
            assert r.status_code == 200, path
            out[path] = r.json()
        return out

    return get


REAL_DECISIONS = games.pitcher_decisions.game_decisions
BOX = {"batting_gamelog": BATTING, "pitching_gamelog": PITCHING}
PLAYS = {**BOX, "game_scoreboard": SCOREBOARD, "game_livelog": LIVELOG}


def _no_first_team_numbers(live):
    assert (live["records"], live["batter_avg"], live["decision_counts"]) == ({}, {}, None)
    assert (live["game"]["away_score"], live["game"]["home_score"]) == (3, 5)


def test_box_without_play_by_play(filled):
    out = filled(BOX, "P3")
    live = out["live"]
    _no_first_team_numbers(live)
    assert (len(live["batting"]), len(live["pitching"]), live["livelog"], live["scoreboard"]) == (2, 4, [], [])
    assert live["decisions"] == {"P1": "W", "P9": "L", "P4": "HLD", "P3": "SV"}
    assert (out["winprob"]["items"], out["milestones"]["items"]) == ([], [])


def test_box_without_play_by_play_does_not_guess_a_save(filled):
    live = filled(BOX, None)["live"]
    assert live["game"]["closer_id"] is None
    assert live["decisions"] == {"P1": "W", "P9": "L", "P4": "HLD"}


@pytest.mark.parametrize("closer", ["P3", None])      # 官方有登錄；沒有登錄時有逐局才推算
def test_box_with_play_by_play(filled, closer):
    out = filled(PLAYS, closer)
    live = out["live"]
    _no_first_team_numbers(live)              # 有逐局才會去查打擊率，這裡不得查一軍
    assert (len(live["livelog"]), len(live["scoreboard"])) == (4, 2)
    assert {r["pitcher_name"] for r in live["livelog"]} == {"P1", "P3", "P4", "P9"}
    assert live["decisions"] == {"P1": "W", "P9": "L", "P4": "HLD", "P3": "SV"}
    assert [i["hitter"] for i in out["winprob"]["items"]] == ["H1", "H2", "H1", "H1", None]
    assert out["winprob"]["items"][-1]["wp"] == 1.0
    assert out["milestones"]["items"] == []
