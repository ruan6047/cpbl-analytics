"""#532 姓名前的官網登錄標記不顯示，真的改過名的人不受影響。"""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from cpbl.api import matchups, rows
from cpbl.api.routers import players
from cpbl.models import pa_facts
from cpbl.player_names import clean_name, clean_name_sql

PID = "0000006001"


@pytest.mark.parametrize(("raw", "want"), [
    ("#高國麟", "高國麟"), ("*曹竣崵", "曹竣崵"), ("◎吳瑞璁", "吳瑞璁"), ("＃方建德", "方建德"),
    ("拿莫．伊漾", "拿莫．伊漾"), ("高國麟", "高國麟"), ("", ""), (None, None),
])
def test_clean_name(raw, want):
    assert clean_name(raw) == want


def test_clean_name_handles_every_name_in_play_text():
    raw = " 一壘跑者#邱智呈 因投手  傳一壘手失誤上三壘。更換投手：*林宗緯=>*江承峰。"
    assert clean_name(raw) == " 一壘跑者邱智呈 因投手  傳一壘手失誤上三壘。更換投手：林宗緯=>江承峰。"


def test_sql_version_strips_the_same_marks():
    assert clean_name_sql("p.name") == "regexp_replace(p.name, '^[*＊#＃◎●○◇]+', '')"


def test_play_by_play_and_matchup_names():
    assert pa_facts.player_names([{"hitter_acnt": "H", "hitter_name": "*全紹凱",
                                   "pitcher_acnt": "P", "pitcher_name": "◎黃偉晟"}]) == {"H": "全紹凱", "P": "黃偉晟"}
    assert matchups.display_name(None, None, "#高國麟") == "高國麟"
    assert matchups.display_name("魔力藍", None, "象魔力") == "魔力藍"


def test_leaderboard_rows(monkeypatch):
    class _Conn:
        def execute(self, sql, params=()):
            return self

        def fetchall(self):
            return [(PID, "#高國麟", "隊", *([0] * 20))]

    @contextmanager
    def fake():
        yield _Conn()

    monkeypatch.setattr(rows, "conn", fake)
    assert [r["name"] for r in rows._batting_rows(2026, "A")] == ["高國麟"]
    assert [r["name"] for r in rows._pitching_rows(2026, "A")] == ["高國麟"]


@pytest.mark.parametrize(("current", "past", "name", "former"), [
    ("#高國麟", ["高國麟"], "高國麟", []),              # 只有標記不同，不是改名
    ("魔力藍", ["魔力藍", "象魔力"], "魔力藍", ["象魔力"]),  # 真的改過名
    ("#新名", ["舊名"], "新名", ["舊名"]),
])
def test_profile_name_and_former_names(monkeypatch, current, past, name, former):
    class _Cursor:
        def __init__(self):
            self.rows = []

        def execute(self, sql, params=None):
            if "SELECT b.player_id, b.name" in sql:
                self.rows = [(PID, current, "隊")]
            elif "SELECT DISTINCT nm" in sql:
                self.rows = [(n,) for n in past]
            elif "EXISTS" in sql:
                self.rows = [(False, False)]
            else:
                self.rows = []

        def fetchone(self):
            return self.rows[0] if self.rows else None

        def fetchall(self):
            return self.rows

    class _Conn:
        def cursor(self):
            return _Cursor()

    @contextmanager
    def fake():
        yield _Conn()

    monkeypatch.setattr(players, "conn", fake)
    monkeypatch.setattr(players, "_roster_level", lambda *a: None)
    got = players.player_profile.uncached(PID, season=2026)["player"]
    assert (got["name"], got["former_names"]) == (name, former)
