"""個人經歷的讀取端判斷（#472）：任期起訖、職稱、層級、隊年名單。樣本都是 person_history 的真實原文。"""

from __future__ import annotations

from datetime import datetime

import pytest

from cpbl.api import coach_history as ch
from tests.test_coaches_history import _api_get


@pytest.mark.parametrize("raw, stored, expected", [
    # 同年只寫月日 → 只算那一年
    ("[[中華職棒]][[義大犀牛隊]]客座[[跑壘教練]]（[[2016年]]01月～02月）", (2016, None), (2016, 2016)),
    ("[[中華職棒]][[興農牛隊]][[投捕教練]]（[[1999年]]～6月）", (1999, None), (1999, 1999)),
    ("[[中華職棒]][[La New熊隊]]（[[2006年]]08月29日～年底）", (2006, None), (2006, 2006)),
    ("[[桃園航空城棒球隊]]（[[2010年]]07月～年12月）", (2010, None), (2010, 2010)),
    # 波浪號隔的是層級，不是日期
    ("[[美國職棒]][[紐約大都會隊]]（[[小聯盟]]～[[大聯盟]]，[[2004年]]）", (2004, None), (2004, 2004)),
    # 只有結束日；年份漏寫「年」
    ("[[中華職棒]][[統一獅隊]][[投手教練]]（～[[1998年]]）", (1998, None), (1998, 1998)),
    ("[[中華職棒]][[中信鯨隊]][[體能教練]]（[[2006]]～[[2008年]]11月11日）", (2008, None), (2006, 2008)),
    ("[[哥倫比亞職業棒球聯盟]]Tigres de Cartagena [[總教練]]（[[2014年]]11月～[[2015]]01月）", (2014, None), (2014, 2015)),
    # 真的仍在任，不得改
    ("[[中華職棒]][[中信兄弟隊]][[總教練]]（[[2024年]]～）", (2024, None), (2024, None)),
    ("[[中華職棒]][[統一7-ELEVEn獅隊]]兼任[[跑壘教練]]（[[2023年]]12月～）", (2023, None), (2023, None)),
    ("[[美國職棒]][[紐約大都會隊]]（[[小聯盟]]～[[大聯盟]]，[[2025年]]～）", (2025, None), (2025, None)),
    ("IMG Academy總教練([[2021年]]~)", (2021, None), (2021, None)),
    ("[[台灣飛躍棒球發展協會]]秘書長（[[2012年]]10月02日～迄今）", (2012, None), (2012, None)),
    ("道奇隊多明尼加學校Field Coordinator（[[2008年]]～。）", (2008, None), (2008, None)),
    # 已解析出結束年的列照存檔值
    ("[[中華職棒]][[中信兄弟隊]][[總教練]]（[[2020年]]12月07日～[[2023年]]05月10日）", (2020, 2023), (2020, 2023)),
    # 行尾多了譯名：年份沒存進庫，由原文補
    ("[[中華職棒]][[統一7-ELEVEn獅隊]]客座[[投捕教練]]（[[2018年]]01月～[[2018年]]04月）（譯名：'''安德魯'''）",
     (None, None), (2018, 2018)),
    ("[[中華職棒]][[統一7-ELEVEn獅隊]]客座[[投手教練]]（[[2024年]]）（譯名：[[霍斯曼V.H|霍斯曼]]）",
     (None, None), (2024, 2024)),
])
def test_tenure_years(raw, stored, expected):
    assert ch.tenure_years(raw, *stored) == expected


def test_title_restores_concurrent_prefix_only_when_source_has_it():
    assert ch.title("[[中華職棒]][[中信兄弟隊]]兼任[[中信兄弟二軍|二軍]][[首席教練]]（[[2024年]]～[[2025年]]）",
                    "任二軍首席教練") == "兼任二軍首席教練"
    assert ch.title("任職於首都客運擔任職業大客車駕駛員（[[2013年]]11月～）",
                    "任職於首都客運擔任職業大客車駕駛員") == "任職於首都客運擔任職業大客車駕駛員"
    assert ch.title("[[中華職棒]][[中信兄弟隊]][[總教練]]（[[2024年]]～）", "總教練") == "總教練"


def test_level_reads_the_title_only():
    assert [ch.level(t) for t in ("二軍打擊教練", "一軍總教練", "一二軍投手教練", "總教練", "農場助理教練")] \
        == ["二軍", "一軍", "一二軍", None, None]


def _row(id_, name, title, period, years, *, player_id=None, phase="coach", needs_review=False):
    return {"id": id_, "name": name, "player_id": player_id, "phase": phase, "pos": title,
            "raw_text": f"[[中華職棒]][[中信兄弟隊]]{title}（{period}）", "from_year": years[0], "to_year": years[1],
            "needs_review": needs_review, "updated_at": datetime(2026, 7, 14)}


ROWS = [
    _row(1, "示意甲", "二軍打擊教練", "2023年～2024年06月", (2023, 2024), player_id="0000000001"),
    _row(2, "示意甲", "打擊教練", "2024年07月～", (2024, None), player_id="0000000001"),
    _row(3, "示意乙", "總教練", "2024年～", (2024, None)),
    _row(4, "示意丙", "客座投手教練", "2023年10月～11月", (2023, None)),
    _row(5, "示意惠", "投手教練", "2024年", (2024, 2024), player_id="0000000005", needs_review=True),
]


def _staff(name, *aliases, **more):
    return {"name": name, "aliases": list(aliases), "level": "二軍", "title": None, "player_id": None, **more}


def test_roster_covers_every_tenure_touching_the_year_once_per_person():
    people = ch.roster(ROWS, [], 2024)
    assert [p["name"] for p in people] == ["示意乙", "示意甲", "示意惠"]
    assert people[1]["roles"] == [
        {"title": "二軍打擊教練", "level": "二軍", "period": "2023年～2024年06月"},
        {"title": "打擊教練", "level": None, "period": "2024年07月～"}]
    assert people[1]["player_id"] == "0000000001"
    assert people[2]["player_id"] is None and people[2]["needs_review"]  # 待查的不連球員頁
    assert [p["name"] for p in ch.roster(ROWS, [], 2023)] == ["示意甲", "示意丙"]


def test_open_tenure_stops_at_the_year_the_source_was_captured():
    assert {p["name"] for p in ch.roster(ROWS, [], 2026)} == {"示意甲", "示意乙"}
    assert ch.roster(ROWS, [], 2027) == []


def test_champion_list_only_adds_people_missing_from_histories():
    people = ch.roster(ROWS, [_staff("示意恵", "示意惠"), _staff("示意 甲"), _staff("示意丁", player_id="0000000009"),
                              _staff("示意戊", level="未分層", title="教練")], 2024)
    added = {p["name"]: p for p in people if p["name"] in ("示意恵", "示意 甲", "示意丁", "示意戊")}
    assert set(added) == {"示意丁", "示意戊"}
    assert added["示意丁"]["roles"] == [{"title": None, "level": "二軍", "period": None}]
    assert added["示意丁"]["player_id"] == "0000000009"
    assert added["示意戊"]["roles"] == [{"title": "教練", "level": None, "period": None}]


def test_page_available_matches_every_kind_of_source():
    assert not ch.page_available([], [], None, {"items": []})
    assert ch.page_available([{"year": 2026}], [], None, None)
    assert ch.page_available([], [], {"items": [{"year": 2024}]}, None)


def test_team_staff_api():
    """CI 資料基底有丘昌榮的經歷：2018 年在中信代理總教練，2017 年沒有他的總教練職務。"""
    data = _api_get("/api/v1/teams/ACN011/staff?season=2018").json()
    person = next(p for p in data["items"] if p["name"] == "丘昌榮")
    assert "代理總教練" in [r["title"] for r in person["roles"]]
    assert data["season"] == 2018 and data["as_of"]
    assert _api_get("/api/v1/people/coach/丘昌榮").json()["has_page"] is True
