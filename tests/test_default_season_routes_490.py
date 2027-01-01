"""#490：預設球季不得在 import 時凍結；指定 2026 永遠讀 ``*_current``（零 DB）。

- T5：掃描全部路由的 ``season``／``year``／``to_year`` 預設值——任何寫死或 import 時算好的年份都會紅，
  並確認它們跟著本季變。
- T3：``rows.py`` 的來源選擇只看年份，不看「本季是哪一年」。
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pytest
from fastapi.params import Param
from fastapi.routing import APIRoute

from cpbl.api import rows, season
from cpbl.api.main import app
from tests.api_routes_support import MIN_EXPECTED_ROUTES

SEASON_PARAMS = {"season", "year", "to_year"}
OPENINGS = {"2026": "2026-03-28", "2027": "2027-03-27"}


def _all_routes(routes):
    for r in routes:
        if isinstance(r, APIRoute):
            yield r
        elif getattr(r, "original_router", None) is not None:
            yield from _all_routes(r.original_router.routes)


def _season_params() -> list[tuple[str, str, Param]]:
    out, n = [], 0
    for route in _all_routes(app.routes):
        n += 1
        for f in route.dependant.query_params:
            if f.name in SEASON_PARAMS:
                out.append((route.path, f.name, f.field_info))
    assert n >= MIN_EXPECTED_ROUTES, "路由列舉失效，掃描等於空轉"
    return out


def test_no_route_freezes_a_season_default_at_import() -> None:
    frozen = [(path, name, info.default) for path, name, info in _season_params()
              if info.default_factory is None and isinstance(info.default, int)]
    assert frozen == [], "這些端點的預設球季在 import 時就固定了"


def test_every_season_default_follows_the_current_season(monkeypatch) -> None:
    season.refresh(lambda sql, params=(): OPENINGS)
    dynamic = [(p, n, i) for p, n, i in _season_params() if i.default_factory is not None]
    assert len(dynamic) >= 45, "預設取本季的端點數異常少，掃描可能失效"
    for today, want in ((date(2027, 1, 15), 2026), (date(2027, 3, 26), 2026), (date(2027, 3, 27), 2027)):
        monkeypatch.setattr(season, "_today", lambda today=today: today)
        got = {(p, n): i.get_default(call_default_factory=True) for p, n, i in dynamic}
        assert {k: v for k, v in got.items() if v != want} == {}, today


class _Capture:
    """記下 SQL；每個查詢都回空結果。"""

    def __init__(self) -> None:
        self.sql: list[str] = []

    @contextmanager
    def conn(self):
        yield self

    def cursor(self):
        return self

    def execute(self, sql, params=()):
        self.sql.append(sql)
        return self

    def fetchall(self):
        return []


@pytest.mark.parametrize("fn,current,history", [
    (rows._batting_rows, "cpbl.batting_current", "cpbl.batting_gamelog"),
    (rows._pitching_rows, "cpbl.pitching_current", "cpbl.pitching_gamelog"),
    (rows._primary_positions, "cpbl.fielding_current", "cpbl.fielding_seasons"),
])
@pytest.mark.parametrize("today", [date(2026, 12, 22), date(2027, 1, 15), date(2027, 3, 27)])
def test_source_table_depends_on_year_only(monkeypatch, fn, current, history, today) -> None:
    """跨年（1/15）與開幕（3/27，本季已是 2027）後，指定 2026 都不得改走逐場彙整；2025 維持原路。"""
    season.refresh(lambda sql, params=(): OPENINGS)
    monkeypatch.setattr(season, "_today", lambda: today)

    def tables(year: int, kind: str) -> str:
        cap = _Capture()
        monkeypatch.setattr(rows, "conn", cap.conn)
        fn(year, kind)
        return " ".join(cap.sql)

    assert current in tables(2026, "A")
    assert current in tables(2027, "A")
    for sql in (tables(2025, "A"), tables(2026, "D")):
        assert history in sql and current not in sql
