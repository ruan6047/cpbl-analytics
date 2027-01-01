"""#532 本季卡、排行、逐年表同一個人要一樣：率值都由計數現算，不用官方存值。"""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from cpbl.api.routers import leaders, players

PITCHER = "0000006001"
BATTER = "0000006002"


class _Cursor:
    """依 SQL 片段回固定資料列；沒列到的查詢直接失敗，避免測到空資料。"""

    def __init__(self, answers):
        self.answers, self._rows, self.description = answers, [], []

    def execute(self, sql, params=None):
        for needle, cols, rows in self.answers:
            if needle in " ".join(sql.split()):
                self.description, self._rows = [(c,) for c in cols], rows
                return self
        raise AssertionError(f"沒有預期的查詢：{sql}")

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


def _use(monkeypatch, answers):
    class _Conn:
        def cursor(self):
            return _Cursor(answers)

    @contextmanager
    def fake():
        yield _Conn()

    monkeypatch.setattr(players, "conn", fake)


#: 40 局、21 分自責＝4.725。官方存 4.72、K9 只存一位小數（#532 F-002 的形狀）。
P_COLS = ["player_id", "name", "ip", "er", "h", "bb", "so", "hr", "hbp", "era", "whip", "k9"]
P_ROW = (PITCHER, "投手甲", 40.0, 21, 45, 10, 31, 3, 2, 4.72, 1.37, 7.0)
#: 16 打數 5 安打＝.3125；官方存值刻意寫成別的數字，證明沒有被拿來用。
B_COLS = ["player_id", "name", "pa", "ab", "h", "bb", "hbp", "sf", "tb", "avg", "obp", "slg", "ops"]
B_ROW = (BATTER, "打者乙", 17, 16, 5, 1, 0, 0, 7, .999, .999, .999, .999)


def _first_team(b=(), p=()):
    return [
        ("SELECT * FROM cpbl.batting_current", B_COLS, list(b)),
        ("SELECT * FROM cpbl.pitching_current", P_COLS, list(p)),
        ("SELECT sum(ab), sum(h)", ["a"] * 6, [(1000, 250, 80, 10, 10, 380)]),
        ("SELECT ip, er, hr, bb, hbp, so FROM cpbl.pitching_current", ["a"] * 6, [(100.0, 40, 8, 30, 5, 70)]),
        ("SELECT ip, er FROM cpbl.pitching_current", ["ip", "er"], [(100.0, 40)]),
    ]


def test_first_team_pitching_card_is_computed_from_counts(monkeypatch):
    _use(monkeypatch, _first_team(p=[P_ROW]))
    got = players.player_season(PITCHER, season=2026, kind="A")["pitching"]
    assert (got["era"], got["whip"], got["k9"]) == (4.73, 1.38, 6.98)
    assert got["era_plus"] == 76                      # 100×3.60／4.73
    assert got["ip"] == 40.0


def test_first_team_batting_card_is_computed_from_counts(monkeypatch):
    _use(monkeypatch, _first_team(b=[B_ROW]))
    got = players.player_season(BATTER, season=2026, kind="A")["batting"]
    assert (got["avg"], got["obp"], got["slg"], got["ops"]) == (0.313, 0.353, 0.438, 0.791)


def test_batter_without_at_bats_has_no_average(monkeypatch):
    row = (BATTER, "打者乙", 1, 0, 0, 1, 0, 0, 0, 0.0, 1.0, 0.0, 1.0)
    _use(monkeypatch, _first_team(b=[row]))
    got = players.player_season(BATTER, season=2026, kind="A")["batting"]
    assert (got["avg"], got["slg"], got["ops"], got["ops_plus"]) == (None, None, None, None)
    assert got["obp"] == 1.0


@pytest.mark.parametrize("ip", [5 + 1 / 3, 12 + 2 / 3, 5])
def test_farm_card_equals_farm_leaderboard(monkeypatch, ip):
    """二軍本季卡曾把真實局數又換算一次（5⅓ 局當成 6 局），防禦率比排行低（F-008）。"""
    def rows(season, kind):
        return [{"player_id": PITCHER, "name": "投手甲", "ip": ip, "er": 4, "h": 7, "bb": 3, "so": 6}]

    monkeypatch.setattr(players, "_pitching_rows", rows)
    monkeypatch.setattr(players, "_batting_rows", lambda season, kind: [])
    monkeypatch.setattr(leaders, "_pitching_rows", rows)
    card = players.player_season(PITCHER, season=2026, kind="D")["pitching"]
    board = leaders.pitching_leaders.uncached(
        season=2026, sort="era", min_ip=0, limit=10, kind_code="D")["items"][0]
    for key in ("ip", "era", "whip", "k9"):
        assert card[key] == board[key], key
    assert card["era"] == pytest.approx(4 * 9 / ip, abs=0.0051)
