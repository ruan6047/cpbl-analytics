"""#532 二軍歷年與一軍 2018–2025 排行的救援、中繼。"""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from cpbl.api import rows
from cpbl.models import pitcher_decisions as pd

LOG = ["game_sno", "main_event_no", "visiting_home_type", "pitcher_acnt",
       "first_base", "second_base", "third_base", "visiting_score", "home_score"]
PIT = ["game_sno", "pitcher_acnt", "visiting_home_type", "game_result", "relief_point",
       "inning_pitched_cnt", "inning_pitched_div3"]


class _Cursor:
    def __init__(self, answers):
        self.answers, self.sql, self._rows, self.description = answers, [], [], []

    def cursor(self):
        return self

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        for needle, cols, data in self.answers:
            if needle in sql:
                if params and "ANY" in sql:
                    data = [r for r in data if r[0] in params[-1]]
                self.description, self._rows = [(c,) for c in cols], data
                return self
        raise AssertionError(f"沒有預期的查詢：{sql}")

    def fetchall(self):
        return self._rows


def _game(sno, *, lead=2):
    """主隊 5:3 獲勝，主隊後援 R{sno} 在領先 lead 分時登板、投滿 1 局。"""
    log = [(sno, "1", "1", f"S{sno}", None, None, None, 0, 0),
           (sno, "2", "2", f"V{sno}", None, None, None, 0, 0),
           (sno, "90", "1", f"R{sno}", None, None, None, 5 - lead, 5)]
    pit = [(sno, f"S{sno}", "2", "勝", 0, 8, 0), (sno, f"V{sno}", "1", "敗", 0, 8, 0),
           (sno, f"R{sno}", "2", None, 0, 1, 0)]
    return log, pit


def _cursor(games, flags=()):
    logs, pits = [], []
    for sno, lead in ((1, 2), (2, 2), (3, 2), (4, 4)):
        log, pit = _game(sno, lead=lead)
        logs += log
        pits += pit
    return _Cursor([
        ("FROM cpbl.games", ["game_sno", "home_score", "away_score", "closer_id"], games),
        ("FROM cpbl.pitching_game_flags", ["game_sno", "pitcher_acnt", "is_save_ok"], list(flags)),
        ("FROM cpbl.pitching_gamelog", PIT, pits),
        ("FROM cpbl.game_livelog", LOG, logs),
    ])


def test_official_sources_come_first_and_inference_fills_the_rest():
    cur = _cursor([(1, 5, 3, "X"), (2, 5, 3, None), (3, 5, 3, None), (4, 5, 1, None)],
                  flags=[(2, "S2", False), (2, "R2", False)])
    # 1：官網 closer_id；2：官方旗標說沒有人救援，不得再推算；3：推算；4：領先 4 分登板不算
    assert pd.season_saves(cur, 2020, "D") == {"X": 1, "R3": 1}


def test_no_livelog_query_when_every_game_has_an_official_source():
    cur = _cursor([(1, 5, 3, "X"), (2, 5, 3, "X")])
    assert pd.season_saves(cur, 2026, "D") == {"X": 2}
    assert not [s for s, _ in cur.sql if "game_livelog" in s]


def _rows(monkeypatch, year, kind, answers):
    cur = _Cursor(answers)

    @contextmanager
    def fake():
        yield cur

    monkeypatch.setattr(rows, "conn", fake)
    return {r["player_id"]: r for r in rows._pitching_rows(year, kind)}


def _agg(pid, hld):
    return (pid, pid, "隊", 10, 0, 0, 0, 1, 1, 0, hld, 10.0, 8, 1, 3, 0, 0, 9, 4, 4)


@pytest.mark.parametrize("year", [2018, 2025])
def test_first_team_past_seasons_use_official_totals(monkeypatch, year):
    got = _rows(monkeypatch, year, "A", [
        ("WITH agg AS", [], [_agg("P1", 9), _agg("P2", 9)]),
        ("FROM cpbl.pitching_seasons", [], [("P1", 21, 2)]),
    ])
    assert (got["P1"]["sv"], got["P1"]["hld"]) == (21, 2)
    assert (got["P2"]["sv"], got["P2"]["hld"]) == (None, None)   # 官方沒有這個人：未知，不補 0


def test_farm_seasons_use_game_page_decisions(monkeypatch):
    monkeypatch.setattr(rows, "season_saves", lambda cur, year, kind: {"P1": 14})
    got = _rows(monkeypatch, 2020, "D", [("WITH agg AS", [], [_agg("P1", 3), _agg("P2", 5)])])
    assert (got["P1"]["sv"], got["P1"]["hld"]) == (14, 3)
    assert (got["P2"]["sv"], got["P2"]["hld"]) == (0, 5)
