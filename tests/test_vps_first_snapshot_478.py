"""#478：新球季沒有任何進階數據快照時，lane 自己建立第一份。

需要 ``CPBL_ISOLATED_TEST_DSN`` 指到隔離庫（未設即 skip；CI 提供）；排行榜資料是合成的。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from cpbl import db
from cpbl.ingest import cpbl_advanced as advanced
from cpbl.ingest import vps_season_daily as daily
from tests.test_career_rollover_478 import _insert, isolated_db  # noqa: F401  沿用同一個隔離庫 fixture
from tests.test_vps_season_clock_478 import _at, _played, host  # noqa: F401

TZ = ZoneInfo("Asia/Taipei")
YEAR = 2027


def _counts(table):
    with db.conn() as c:
        return c.execute(f"SELECT count(*), max(year) FROM cpbl.{table}").fetchone()


def _expiry():
    return datetime.now(TZ) + timedelta(minutes=5)


@pytest.fixture
def leaderboard(monkeypatch):
    state = SimpleNamespace(players=30, calls=[])

    def merge(_client, search, kind, year, **_):
        state.calls.append((search, kind, year))
        report = advanced.ValidationReport(observed_rows=state.players * 3, accepted_rows=state.players)
        return advanced.ScalarFetch({f"P{n:03d}": {"pa": n, "woba": 0.3} for n in range(state.players)}, report)

    monkeypatch.setattr(advanced, "_merge_scalar", merge)
    return state


@pytest.mark.usefixtures("isolated_db")
def test_pg_first_snapshot_waits_for_enough_players_then_takes_the_usual_path(leaderboard):
    with db.conn() as c:
        _insert(c, "batting_gamelog", year=YEAR, kind_code="A", game_sno=1, hitter_acnt="P001", visiting_home_type="1")
        # 去年的快照：不得被動到
        c.execute("INSERT INTO cpbl.advanced_stats (year,kind_code,acnt,role,metrics) VALUES (2026,'A','OLD','batting','{}')")
    recent, run = [(YEAR, "A", 1)], SimpleNamespace(now=datetime(YEAR, 4, 5, 11, 10, tzinfo=TZ), detail={}, retain_lock=False)
    leaderboard.players = 29
    assert daily._advanced(run, YEAR, recent, {}, _expiry())["A-batting"]["state"] == "pending_first_snapshot"
    assert _counts("advanced_stats") == (1, 2026) and _counts("advanced_ingest_runs")[0] == 0
    leaderboard.players = 30
    first = daily._advanced(run, YEAR, recent, {}, _expiry())["A-batting"]
    assert first == {"state": "verified", "rows": 30, "first_snapshot": True}
    assert _counts("advanced_stats") == (31, YEAR)
    # 之後走原本的路：只更新當天出賽的人，不再建立快照
    assert daily._advanced(run, YEAR, recent, {}, _expiry())["A-batting"] == {"state": "verified", "rows": 1}
    assert _counts("advanced_ingest_runs")[0] == 1
    assert leaderboard.calls == [("batter", "A", YEAR)] * 3   # 每個指標每輪一次抓取，沒有多發請求
    # 待補名單還留著、快照卻已經有了，當天又沒有比賽：不必再抓
    assert daily._advanced(run, YEAR, [], {}, _expiry(), {"A-batting"}) == {} and len(leaderboard.calls) == 3


@pytest.mark.parametrize("first", ["too-few", "source-down"])
def test_first_snapshot_is_retried_the_next_day_even_without_games(host, leaderboard, monkeypatch, first):  # noqa: F811
    """首抓那天不成，接著兩天休兵：完整每日流程仍要每天再試，成了就停。"""
    policy = host.policy
    monkeypatch.setattr(host, "policy", lambda: {**policy(), "daily": ["advanced"], "career_base_sha256": None})
    with db.conn() as c:
        _played(c, "A", 1, date(YEAR, 4, 4))
    fetch = advanced._merge_scalar

    def down(*_args, **_kwargs):
        raise httpx.ConnectError("down")
    if first == "too-few":
        leaderboard.players = 29
    else:
        monkeypatch.setattr(advanced, "_merge_scalar", down)
    host.clock.at = _at(4, 5)
    code, detail = host.run()
    assert code == 69 and {item["state"] for item in detail["advanced_results"].values()} == {"pending_first_snapshot"}

    monkeypatch.setattr(advanced, "_merge_scalar", fetch)
    leaderboard.players, leaderboard.calls = 29, []
    host.clock.at = _at(4, 6)
    host.run()
    host.clock.at = _at(4, 7)                                               # 最近兩天沒有比賽
    assert host.run()[0] == 69 and leaderboard.calls[-2:] == [("batter", "A", YEAR), ("pitcher", "A", YEAR)]
    leaderboard.players, leaderboard.calls = 30, []
    host.clock.at = _at(4, 8)
    code, detail = host.run()
    assert code == 0 and {tag: item["state"] for tag, item in detail["advanced_results"].items()} == {
        "A-batting": "verified", "A-pitching": "verified"}
    leaderboard.calls = []
    host.clock.at = _at(4, 9)
    assert host.run() == (0, {"skipped": True, "reason": "no_recent_eligible_games"}) and leaderboard.calls == []
