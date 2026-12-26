"""#499：個人「總冠軍」年份＝球員身分奪冠 ∪ 當年登記的奪冠總教練（``championship_managers``）。

跑在 CI 資料基底（``tests/ci_base.py``）上：``championship_members`` 收的是整張表，本身就含
``role='manager'`` 的錯列（羅國璋 2007–2013 等），不必自造錯誤資料。單一交易內做、結束 ROLLBACK；
不是 CI 基底一律 skip（⛔ 不對本機主庫寫入）。
"""

from __future__ import annotations

import contextlib

import psycopg
import pytest

from cpbl.api.routers import leaders, players
from cpbl.config import settings
from cpbl.ingest import championships as ch
from tests.test_championship_autofill_db import _on_ci_base

LO, HUNG = "0000002474", "0000000549"
# 逐年依據見 #499 卡面：前四位的移除年份，當年都不是球員、也不是登記的奪冠總教練。
EXPECTED = {
    LO: [1995, 1996, 2000],                   # 羅國璋：移除 2007、2008、2009、2011、2013
    "0000000169": [],                         # 陳威成：移除 2004
    "0000000567": [1992, 1993, 1994, 2000],   # 陳琦豐：移除 2010
    "0000000591": [1992, 1993, 1994],         # 林百亨：移除 2001
    "0000000276": [2004, 2005, 2016],         # 張建銘：三年都是球員身分
    HUNG: [1992, 1993, 1994, 2006, 2012, 2014, 2015, 2017, 2018, 2019],  # 洪一中：球員 3＋總教練 7
    "0000000551": [1990, 1992, 1993, 1994, 2001, 2002, 2003],            # 林易增：2001 球員兼總教練只算一次
    "0000002483": [1991, 1995, 1996, 2000],   # 曾智偵：2000 球員兼總教練只算一次
}


@pytest.fixture()
def cur(monkeypatch):
    if not _on_ci_base():
        pytest.skip("主 DSN 不是 CI 資料基底")
    with psycopg.connect(settings.database_url, connect_timeout=5) as c:
        assert c.execute("SELECT current_database()").fetchone()[0].startswith("cpbl_ci_base")

        @contextlib.contextmanager
        def same_transaction():
            yield c

        for module in (players, leaders):
            monkeypatch.setattr(module, "conn", same_transaction)
        # 基底有 2026 賽果但沒有 2026 冠軍列；固定讀到「未收官」，累計排行才會回傳。
        monkeypatch.setattr(leaders, "_safe_major_closure", lambda: (None, True))
        try:
            yield c.cursor()
        finally:
            c.rollback()


def _page(player_id: str) -> list[int]:
    out = players.player_career.uncached(player_id)["championships"]
    if out is None:
        return []
    assert out["count"] == len(out["years"])
    return out["years"]


def _board() -> dict[str, list[int]]:
    """個人冠軍榜全部的人（直接呼叫端點函式，不受 HTTP 的 limit 上限）。"""
    rows = leaders.championships.uncached(limit=100_000)["player_ranking"]
    assert all(r["titles"] == len(r["years"]) for r in rows)
    return {r["pid"]: r["years"] for r in rows}


def _expected_from_sources(cur) -> dict[str, list[int]]:
    """由兩個來源表在 Python 端重算，不沿用受測的 SQL。"""
    years: dict[str, set[int]] = {}
    cur.execute("SELECT player_id, year FROM cpbl.championship_members WHERE role = 'player'")
    for pid, year in cur.fetchall():
        years.setdefault(pid, set()).add(year)
    cur.execute("SELECT id, name FROM cpbl.players")
    ids: dict[str, list[str]] = {}
    for pid, name in cur.fetchall():
        ids.setdefault(name, []).append(pid)
    cur.execute("SELECT manager_name, year FROM cpbl.championship_managers WHERE verification_status = 'verified'")
    for name, year in cur.fetchall():
        if len(ids.get(name, [])) == 1:
            years.setdefault(ids[name][0], set()).add(year)
    return {pid: sorted(ys) for pid, ys in years.items()}


@pytest.mark.parametrize("player_id", EXPECTED)
def test_player_page_years(cur, player_id):
    assert _page(player_id) == EXPECTED[player_id]


def test_board_covers_everyone_and_matches_the_sources(cur):
    expected = _expected_from_sources(cur)
    assert len(expected) > 700  # 整張表，不是切片
    assert _board() == expected


def test_player_page_agrees_with_the_board(cur):
    """有總教練列的人、登記的奪冠總教練全數比對；只有球員身分的人每 20 位抽 1 位。"""
    board = _board()
    cur.execute("SELECT player_id FROM cpbl.championship_members WHERE role = 'manager' "
                "UNION SELECT p.id FROM cpbl.championship_managers m JOIN cpbl.players p ON p.name = m.manager_name")
    ids = {r[0] for r in cur.fetchall()}
    assert set(EXPECTED) - {"0000000276"} <= ids
    for pid in sorted(ids | set(sorted(board)[::20])):
        assert _page(pid) == board.get(pid, []), pid


def test_rebuild_brings_wrong_rows_back_but_the_page_ignores_them(cur):
    """驗收 6：下次重建仍會依任期寫回錯列，頁面不受影響。"""
    cur.execute("INSERT INTO cpbl.managers (team_code, era_name, name, from_year, to_year) "
                "VALUES ('ADD011', '統一獅', '羅國璋', 2007, 2011)")
    # 基底沒有這些年份的球員逐年檔，補一筆球員身分來對照。
    cur.execute("INSERT INTO cpbl.batting_seasons (player_id, year, team_id) VALUES (%s, 1995, 'ADD')", (LO,))

    ch._rebuild_members(cur, None)

    cur.execute("SELECT year, role FROM cpbl.championship_members WHERE player_id = %s ORDER BY year", (LO,))
    assert cur.fetchall() == [(1995, "player"), *((y, "manager") for y in (2007, 2008, 2009, 2011))]
    assert _page(LO) == [1995]
    assert _page(HUNG) == [2006, 2012, 2014, 2015, 2017, 2018, 2019]


def test_ambiguous_manager_name_is_not_attributed_to_anyone(cur):
    """登記的奪冠總教練對到兩位同名球員 ⇒ 都不算（同 #476）；球員身分的年份以 id 認人，不受影響。"""
    cur.execute("INSERT INTO cpbl.players (id, name) VALUES ('T499000001', '洪一中')")

    assert _page(HUNG) == [1992, 1993, 1994]
    assert _page("T499000001") == []
    board = _board()
    assert board[HUNG] == [1992, 1993, 1994] and "T499000001" not in board
