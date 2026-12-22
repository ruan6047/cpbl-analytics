"""UX-TEAM-STYLE1 API view 塑形單元測試（不碰 DB）。

軸計算數學性質在 tests/test_team_style.py；本檔測 view 層：
軸級語意標注、教練時間標記資源（TEAM-STYLE2 判定的機械抽取）、
build_team_style 的排名／franchise 折疊／退化保護。
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from cpbl import head_managers
from cpbl.api import response_cache, team_style
from cpbl.api.team_style import (
    AXIS_SEMANTICS,
    SEMANTICS_VALUES,
    axis_counts,
    build_team_style,
    managers_of,
    season_managers,
)
from cpbl.models.team_style import AXES, BAT_KEYS, PIT_KEYS
from tests.test_head_managers import OPENING_2026, TERMS_2026, FakeDB, real_games

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 軸級語意標注（設計約束 3：判定在後端做一次）
# ---------------------------------------------------------------------------


def test_semantics_covers_all_axes_with_valid_values():
    assert set(AXIS_SEMANTICS) == set(AXES)
    assert set(AXIS_SEMANTICS.values()) <= SEMANTICS_VALUES


def test_semantics_frozen_assignments():
    """研究定案（TEAM-STYLE1_RESULTS §2）：逐軸語意不得改判。"""
    assert AXIS_SEMANTICS["discipline"] == "cross_season_stable"  # 唯一可標跨季延續
    assert AXIS_SEMANTICS["starter_ip"] == "current_season_only"  # 必標「本季」
    assert AXIS_SEMANTICS["pitch_k"] == "current_season_only"
    assert AXIS_SEMANTICS["defense"] == "numbers_only"            # 零形容詞
    for axis in ("speed", "smallball", "power"):
        assert AXIS_SEMANTICS[axis] == "usable"


def test_defense_counts_empty():
    """守備效率列只有數字與排名：不提供額外計數欄。"""
    agg = dict.fromkeys(BAT_KEYS + PIT_KEYS, 1)
    assert axis_counts("defense", agg) == {}


# ---------------------------------------------------------------------------
# 教練時間標記資源（直接取 TEAM-STYLE2 artifact 判定，不重新發明規則）
# ---------------------------------------------------------------------------


def test_managers_resource_matches_style2_artifact():
    """打包資源必須是 TEAM-STYLE2 artifact season_managers 的機械抽取。"""
    artifact = json.loads(
        (REPO / "docs/research/team_style2_metrics.json").read_text(encoding="utf-8"))
    expected = [
        {"franchise": r["franchise"], "year": r["year"],
         "main_manager": r["main_manager"], "detail": r["detail"]}
        for r in artifact["season_managers"]
    ]
    assert list(season_managers()) == expected
    assert len(expected) == 39


def test_managers_of_excludes_undetermined_and_out_of_coverage():
    add = managers_of("ADD011")
    assert 2019 not in add                    # 場數平手 → 不可判定 → 不標
    assert add[2018] == "黃甘霖"
    assert add[2020] == "林岳平"
    assert managers_of("ACN011")[2023] == "彭政閔"  # 季中換帥：場數最多者
    assert 2026 not in managers_of("AAA011")  # 覆蓋外年份不標
    assert managers_of("AJL011")[2018] == "洪一中"  # Lamigo 年併入樂天 franchise


def test_payload_joins_the_frozen_seasons_and_the_list(monkeypatch):
    """2025 以前＝STYLE2 判定；2026 起＝總教練名單。球季是否進行中不影響標記，名單沒有的季不標。"""
    by_team = {(y, t): [_game(sb=n)] for y in (2019, 2024, 2025, 2026) for n, t in enumerate(("ADD011", "AAA011"))}
    monkeypatch.setattr(team_style, "conn", lambda: nullcontext(SimpleNamespace(cursor=lambda: None)))

    def marks(listed: dict[int, str], in_progress: set[int]) -> dict[int, str | None]:
        monkeypatch.setattr(team_style.response_cache.CACHE, "get", lambda *_, **__: (by_team, {}, in_progress))
        monkeypatch.setattr(team_style.head_managers, "season_main_managers", lambda _cur, _team: listed)
        return {s["year"]: s["manager"] for s in team_style.team_style_payload("ADD011")["seasons"]}

    before = {2019: None, 2024: "林岳平", 2025: "林岳平"}
    assert marks({2026: "林岳平"}, set()) == marks({2026: "林岳平"}, {2026}) == {**before, 2026: "林岳平"}
    assert marks({}, set()) == marks({}, {2026}) == {**before, 2026: None}


def test_frozen_seasons_end_before_the_list_starts():
    """兩個來源的年份不重疊，合併時不會有誰蓋掉誰。"""
    assert max(r["year"] for r in season_managers()) < head_managers.FIRST_YEAR


class StyleDB(FakeDB):
    """球風端點用的假連線：每年一場六隊互打的逐場計數，年份上下限照查詢參數截（同 SQL 的 ``BETWEEN``）。"""

    YEARS = (2018, 2025, 2026, 2027)
    PAIRS = (("AAA011", "ACN011"), ("ADD011", "AEO011"), ("AJL011", "AKP011"))

    def __init__(self):
        opening = [(2027, "A", n, date(2027, 3, 28), home, away, 3, 2) for n, (home, away) in enumerate(self.PAIRS, 1)]
        super().__init__(games=[*real_games(), *opening])

    def execute(self, sql, params=None):
        def rows(years, make):
            return [make(y, n, t) for y in self.YEARS if years[0] <= y <= years[1]
                    for n, pair in enumerate(self.PAIRS, 1) for t in pair]

        if "cpbl.batting_gamelog" in sql:
            self.rows = rows(params, lambda y, n, t: (y, t, n, date(y, 3, 28), "1", *(_game()[k] for k in BAT_KEYS)))
        elif "cpbl.pitching_gamelog" in sql:
            self.rows = rows(params, lambda y, n, t: (y, t, n, date(y, 3, 28), *(_game()[k] for k in PIT_KEYS)))
        elif "home_team_name" in sql:
            self.rows = rows(params, lambda y, _n, t: (y, t, f"{t} {y}"))
        elif "count(*) FILTER" in sql:
            self.rows = [(y, int(y == 2027)) for y in self.YEARS if params[0] <= y <= params[1]]
        else:
            super().execute(sql, params)
        return self

    def cursor(self):
        return self


def test_style_endpoint_keeps_going_after_2026(monkeypatch):
    """正式入口（HTTP）：2027 開打後就有 2027 逐季列、進行中標記與名單上的總教練；研究樣本年份不是上限。"""
    from fastapi.testclient import TestClient

    from cpbl.api.main import app

    monkeypatch.setattr(team_style, "conn", lambda: nullcontext(StyleDB()))
    monkeypatch.setattr(head_managers, "load_terms",
                        lambda: (*TERMS_2026, head_managers.Term("AEO011", "測試新帥", date(2026, 12, 1))))

    def seasons(code: str, today: date) -> list[tuple]:
        monkeypatch.setattr(head_managers, "taipei_today", lambda: today)
        response_cache.CACHE.clear()
        try:
            reply = TestClient(app).get(f"/api/v1/teams/{code}/style")
        finally:
            response_cache.CACHE.clear()
        assert reply.status_code == 200
        return [(s["year"], s["team_name"], s["in_progress"], s["manager"]) for s in reply.json()["seasons"]]

    for code, name in OPENING_2026.items():
        marks = managers_of(code)
        past = [(y, f"{code} {y}", False, marks.get(y)) for y in (2018, 2025)] + [(2026, f"{code} 2026", False, name)]
        assert seasons(code, date(2026, 12, 31)) == past
        new = "測試新帥" if code == "AEO011" else name
        assert seasons(code, date(2027, 6, 1)) == [*past, (2027, f"{code} 2027", True, new)]


# ---------------------------------------------------------------------------
# build_team_style：排名／franchise 折疊／退化保護（合成資料）
# ---------------------------------------------------------------------------


def _game(**kw) -> dict:
    """一場合成隊場計數（預設值使所有軸分母非 0）。"""
    base = {
        "pa": 40, "ab": 34, "h": 9, "singles": 6, "tb": 14, "sh": 1, "sf": 1,
        "bb": 4, "hbp": 1, "so": 8, "sb": 1, "cs": 1,
        "outs": 27, "starter_outs": 18, "pa_against": 38, "h_a": 8, "hr_a": 1,
        "bb_a": 3, "hbp_a": 1, "so_a": 7,
        "game_date": "2024-04-01", "game_sno": 1,
    }
    base.update(kw)
    return base


def _fixture() -> dict[tuple[int, str], list[dict]]:
    return {
        # 2019：AJK011（Lamigo 舊碼）盜壘企圖遠多於對手 → speed 排第 1
        (2019, "AJK011"): [_game(sb=9, cs=3)],
        (2019, "ACN011"): [_game(sb=0, cs=0)],
        # 2024：三隊，AJL011 居中
        (2024, "AJL011"): [_game(sb=4, cs=2)],
        (2024, "ACN011"): [_game(sb=9, cs=3)],
        (2024, "AAA011"): [_game(sb=0, cs=0)],
        # 2025：ACN011 打擊 pa=0 → 退化 → 整季不出
        (2025, "AJL011"): [_game()],
        (2025, "ACN011"): [_game(pa=0, ab=0, singles=0, bb=0, hbp=0)],
    }


def test_build_ranks_and_franchise_folding():
    names = {(2019, "AJK011"): "Lamigo", (2024, "AJL011"): "樂天桃猿"}
    out = build_team_style(
        "AJL011", _fixture(), names,
        in_progress_years={2024}, managers={2019: "洪一中"})
    assert out["franchise"] == "AJL011"
    assert out["scope"] == "full_season"
    assert [a["key"] for a in out["axes"]] == list(AXES)
    years = [s["year"] for s in out["seasons"]]
    assert years == [2019, 2024]              # 2025 退化整季不出；折疊含 AJK011
    s19, s24 = out["seasons"]
    assert s19["team_code"] == "AJK011" and s19["team_name"] == "Lamigo"
    assert s19["axes"]["speed"]["rank"] == 1 and s19["n_teams"] == 2
    assert s19["manager"] == "洪一中" and s24["manager"] is None
    assert s24["axes"]["speed"]["rank"] == 2 and s24["n_teams"] == 3
    assert s24["in_progress"] is True and s19["in_progress"] is False
    # z 為季內聯盟標準化：兩隊時互為相反數
    assert abs(s19["axes"]["speed"]["z"] - 1.0) < 1e-9
    # counts 與 raw 同源（speed 明細＝盜壘企圖組成）
    assert s19["axes"]["speed"]["counts"] == {"sb": 9, "cs": 3}
    # defense 無額外計數（設計約束 3）
    assert s24["axes"]["defense"]["counts"] == {}
    # discipline 是複合軸，無單一 raw；其餘軸 raw 皆給
    assert s24["axes"]["discipline"]["raw"] is None
    assert s24["axes"]["power"]["raw"] is not None
    # 聯盟平均 raw＝z 計算裡的同一個均值（同季全隊算術平均）；discipline 無
    assert s24["axes"]["discipline"]["league_raw_mean"] is None
    sba = [(9 + 3), (4 + 2), (0 + 0)]  # 2024 三隊盜壘企圖
    den = 6 + 4 + 1  # singles+bb+hbp（_game 預設）
    expected_mean = sum(a / den for a in sba) / 3
    assert abs(s24["axes"]["speed"]["league_raw_mean"] - expected_mean) < 1e-6
    # z=0（聯盟平均）的隊，其 raw 不必等於平均，但平均必落在該季各隊 raw 區間內
    assert min(a / den for a in sba) <= s24["axes"]["speed"]["league_raw_mean"] <= max(a / den for a in sba)
