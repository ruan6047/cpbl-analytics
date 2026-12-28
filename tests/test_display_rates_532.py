"""#532 球場選手差距與洞察卡：率值由計數一次捨入到顯示的三位，不先捨入到四位。"""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from cpbl.api.routers import players, venues

# (打數, 安打, 壘打, 四壞, 觸身, 高飛犧牲打)：6/11＋3/8＝.92045；先取四位會變 .9205 → .921
LINE = (8, 3, 3, 3, 0, 0)


def test_venue_ops_is_rounded_once_and_ranked_before_rounding(monkeypatch):
    def row(pid, venue, career):
        return (pid, pid, 100, 1, 0.3, *venue, 900, *career)

    class _Conn:
        def execute(self, sql, params=None):
            return self

        def fetchall(self):
            return [row("A", LINE, (10, 4, 4, 3, 0, 0)),       # .92045 − .93846 ＝ −.01801
                    row("B", (1000, 300, 300, 0, 0, 0), (1000, 309, 309, 0, 0, 0)),    # −.018
                    row("C", (0, 0, 0, 5, 0, 0), LINE)]        # 沒有打數：不列

    @contextmanager
    def fake():
        yield _Conn()

    monkeypatch.setattr(venues, "conn", fake)
    best = venues.venue_players("嘉義市", "batting", 100, 90, 8)["best"]
    assert [(r["player_id"], r["venue_ops"], r["career_ops"], r["delta_ops"]) for r in best] == [
        ("B", 0.6, 0.618, -0.018), ("A", 0.92, 0.938, -0.018)]   # 捨入後同值，順序仍看未捨入的差


def test_venue_environment_ops_is_rounded_once(monkeypatch):
    # 大巨蛋 2024 的同型：四位值 .6425 會進成 .643，實際是 .6424…
    ab, h, tb, bb, hbp, sf = LINE
    row = (2024, 11, ab, h, 0, 0, 0, tb, bb, hbp, 0, sf, 0, 0)
    empty = (2025, 3, 0, 0, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0)

    @contextmanager
    def fake():
        yield SimpleNamespace(execute=lambda *a: SimpleNamespace(fetchall=lambda: [row, empty]))

    monkeypatch.setattr(venues, "conn", fake)
    assert [r["ops"] for r in venues.venue_stats("嘉義市", 2024, 2025)["seasons"]] == [0.92, None]


def test_insight_card_rates_are_rounded_once():
    candidate = SimpleNamespace(opponent_id="P", opportunities=11, observed=0.3, expected=0.3,
                                opponent_baseline_opportunities=11,
                                shrunk=SimpleNamespace(delta_shrunk=0.0, credibility=0.5))
    ab, h, tb, bb, hbp, sf = LINE
    counts = {"at_bats": ab, "hits": h, "total_bases": tb, "bb": bb, "hbp": hbp, "sac_fly": sf}
    item = players._insight_item(candidate, {"P": {**counts, "avg": 0.375, "ops": 0.9205}})
    assert (item["avg"], item["ops"]) == (0.375, 0.92)
    item = players._insight_item(candidate, {"P": {**counts, "at_bats": 17, "avg": 0.1765}})
    assert item["avg"] == 0.176                                 # 3/17＝.17647
    item = players._insight_item(candidate, {})
    assert (item["avg"], item["ops"]) == (None, None)
