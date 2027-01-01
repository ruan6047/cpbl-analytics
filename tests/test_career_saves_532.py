"""#532 生涯救援＝逐年加總：逐場官方來源會漏，季累計會晚更新，取大的。"""

from __future__ import annotations

import pytest

from cpbl.api.routers.players import _career_pitching_per_year, _sum_pitching_career


def _year(year, sv, hld=0):
    #      g  gs w  l  sv  hld  rip   so  h   bb er
    return (year, 50, 0, 2, 3, sv, hld, 48.0, 40, 45, 12, 20)


class _Cursor:
    def __init__(self, seasons, by_game, current):
        self.answers = {"pitching_seasons": seasons, "pitching_gamelog": by_game, "pitching_current": current}
        self.rows = []

    def execute(self, sql, params=None):
        self.rows = next(v for k, v in self.answers.items() if f"FROM cpbl.{k}" in sql)

    def fetchall(self):
        return self.rows


@pytest.mark.parametrize(("season", "by_game", "current", "want"), [
    (21, 20, None, 21),     # 2025：逐場漏一場（陳韻文的形狀）
    (3, 5, 4, 5),           # 季中：季累計還沒更新
    (None, 5, 6, 6),        # 本季還沒寫進歷年表，本季表比逐場多
    (0, 0, None, 0),
])
def test_season_saves_take_the_largest_official_source(season, by_game, current, want):
    cur = _Cursor([_year(2024, 30)] + ([_year(2025, season)] if season is not None else []),
                  [_year(2025, by_game, hld=7)],
                  [(2025, current)] if current is not None else [])
    per = _career_pitching_per_year(cur, "P1")
    total = _sum_pitching_career(per)
    assert total["sv"] == 30 + want
    assert total["hld"] == 7            # 其他欄仍以逐場為準
    assert total["g"] == 100
