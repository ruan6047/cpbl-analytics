"""#470 教練團奪冠紀錄：純函式（載入／驗證／過濾／歸戶）與資料檔結構測試（不碰 DB）。"""

from __future__ import annotations

import copy

import pytest

from cpbl.api.staff_championships import staff_for_name, staff_for_player, validate

VERIFIED = {2023: "AAA011", 2025: "AJL011"}


def _data() -> dict:
    tw = {"site": "twbsball", "title": "味全龍隊/味全龍隊的職棒十五年",
          "url": "https://twbsball.dils.tku.edu.tw/wiki/index.php/味全龍隊/味全龍隊的職棒十五年",
          "revid": 1, "timestamp": "2026-03-23T03:18:23Z"}
    zh = {"site": "zhwiki", "title": "Template:味全龍2023年中華職棒總冠軍",
          "url": "https://zh.wikipedia.org/wiki/Template:味全龍2023年中華職棒總冠軍",
          "revid": 2, "timestamp": "2025-10-28T04:45:13Z"}
    return {
        "schema_version": 1,
        "through_year": 2025,
        "generated_at": "2026-11-29T00:00:00+08:00",
        "generator": {"script": "fixture", "commit": "x"},
        "note": "名單不保證完整",
        "team_years": [
            {"year": 2023, "champion_team_code": "AAA011", "team_name": "味全龍",
             "status": "listed", "sources": [tw, zh],
             "staff": [
                 {"name": "張泰山", "wiki_title": "張泰山", "aliases": [], "level": "一軍",
                  "title": "打擊教練", "sources": ["twbsball", "zhwiki"], "single_source": False,
                  "supplement_urls": [], "note": None, "player_id": None},
                 {"name": "王昊", "wiki_title": "王昊", "aliases": [], "level": "一軍",
                  "title": None, "sources": ["twbsball"], "single_source": True,
                  "supplement_urls": [], "note": None, "player_id": None},
                 {"name": "賈西", "wiki_title": None, "aliases": ["賈　西"], "level": "二軍",
                  "title": "投手教練", "sources": ["twbsball", "zhwiki"], "single_source": False,
                  "supplement_urls": [], "note": "層級衝突", "player_id": None},
             ]},
            {"year": 2025, "champion_team_code": "AJL011", "team_name": "樂天桃猿",
             "status": "missing", "sources": [], "staff": []},
        ],
    }


def test_player_gets_staff_title_by_unique_name():
    out = staff_for_player(_data(), VERIFIED, "0000000486", {"張泰山": {"0000000486"}})
    assert out is not None
    assert out["through_year"] == 2025
    assert [(i["year"], i["team_code"], i["level"], i["title"]) for i in out["items"]] == [
        (2023, "AAA011", "一軍", "打擊教練")]
    item = out["items"][0]
    assert item["team_name"] == "味全龍"
    assert item["single_source"] is False
    assert {s["site"] for s in item["sources"]} == {"twbsball", "zhwiki"}
    assert all(s["url"].startswith("https://") for s in item["sources"])
    assert out["missing_years"] == [2025]


def test_player_ambiguous_name_not_attributed():
    assert staff_for_player(_data(), VERIFIED, "0000000486",
                            {"張泰山": {"0000000486", "X"}}) is None


def test_explicit_player_id_wins_over_name():
    d = _data()
    d["team_years"][0]["staff"][1]["player_id"] = "P1"
    # 明填 player_id：只歸該 id，不再以姓名歸到別人
    assert staff_for_player(d, VERIFIED, "P1", {})["items"][0]["year"] == 2023
    assert staff_for_player(d, VERIFIED, "P2", {"王昊": {"P2"}}) is None


def test_unverified_or_mismatched_year_filtered():
    assert staff_for_player(_data(), {2025: "AJL011"}, "x", {"張泰山": {"x"}}) is None
    assert staff_for_player(_data(), {2023: "ACN011"}, "x", {"張泰山": {"x"}}) is None


def test_coach_page_by_name_and_alias_normalised():
    out = staff_for_name(_data(), VERIFIED, "王昊", {})
    assert out["items"][0]["single_source"] is True
    # 全形空白／間隔號正規化，別名也命中
    assert staff_for_name(_data(), VERIFIED, "賈　西", {})["items"][0]["level"] == "二軍"
    assert staff_for_name(_data(), VERIFIED, "賈西", {})["items"][0]["note"] == "層級衝突"
    assert staff_for_name(_data(), VERIFIED, "無此人", {}) is None


def test_validate_accepts_fixture_and_rejects_bad_level():
    assert validate(_data()) == []
    bad = copy.deepcopy(_data())
    bad["team_years"][0]["staff"][0]["level"] = "三軍"
    assert validate(bad)
    bad = copy.deepcopy(_data())
    bad["team_years"][0]["staff"][0]["sources"] = ["nowhere"]
    assert validate(bad)


# ---------------------------------------------------------------------------
# 打包資料檔（resources/championship_staff.v1.json）的結構與驗收不變量
# ---------------------------------------------------------------------------


def test_resource_file_valid_and_has_zhang_taishan_2023():
    from cpbl.api.staff_championships import load

    data = load()
    assert validate(data) == []
    out = staff_for_player(data, {2023: "AAA011"}, "0000000486", {"張泰山": {"0000000486"}})
    assert out is not None
    assert any(i["year"] == 2023 and i["team_code"] == "AAA011" and i["level"] == "一軍"
               for i in out["items"])


class _Cur:
    """假 cursor：依 SQL 片段回固定列（不碰 DB）。"""

    def __init__(self, players: dict[str, str]):
        self.players = players
        self._rows: list = []

    def execute(self, sql, params=None):
        if "FROM cpbl.championships" in sql:
            self._rows = [(2023, "AAA011")]
        elif "WHERE id = %s" in sql:
            self._rows = [(self.players[params[0]],)] if params[0] in self.players else []
        elif "regexp_replace" in sql:
            # 模擬 SQL 端以同一正規化規則（params[0]＝字元類）比對姓名集合（params[-1]）
            import re

            pat = re.compile(params[0])
            self._rows = [(pid, pat.sub("", n)) for pid, n in self.players.items()
                          if pat.sub("", n) in set(params[-1])]
        else:  # pragma: no cover
            raise AssertionError(sql)

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


def test_fetch_wrappers_use_verified_years_and_unique_name():
    from cpbl.api.staff_championships import fetch_for_coach, fetch_for_player

    out = fetch_for_player(_Cur({"0000000486": "張泰山"}), "0000000486")
    assert out and out["items"][0]["year"] == 2023
    # 同名兩人 → 不歸戶
    assert fetch_for_player(_Cur({"A": "張泰山", "B": "張泰山"}), "A") is None
    assert fetch_for_coach(_Cur({}), "王昊")["items"][0]["single_source"] is True


@pytest.fixture
def fixture_data(monkeypatch):
    from cpbl.api import staff_championships as sc

    d = _data()
    monkeypatch.setattr(sc, "load", lambda: d)
    return d


def test_fetch_player_unique_check_uses_same_normalisation_as_match(fixture_data):
    """審核 Finding 3：原名各自唯一、正規化後相同的兩人，都不得歸戶。"""
    from cpbl.api.staff_championships import fetch_for_player

    cur = {"A": "張泰山", "B": "張　泰山"}
    assert fetch_for_player(_Cur(cur), "A") is None
    assert fetch_for_player(_Cur(cur), "B") is None


def test_norm_name_strips_unicode_spaces_like_previous_backslash_s():
    """審核第 2 輪非阻擋項：改成固定字元清單後不得比前版 \\s 涵蓋的空白少。"""
    from cpbl.api.staff_championships import fetch_for_player, norm_name

    spaces = [" ", *(chr(c) for c in range(0x2000, 0x200B)),
              " ", " ", " ", " ", "　", " "]
    for sp in spaces:
        assert norm_name(f"張{sp}泰山") == "張泰山", hex(ord(sp))
    cur = {"A": "張泰山", "B": "張 泰山"}
    assert fetch_for_player(_Cur(cur), "A") is None
    assert fetch_for_player(_Cur(cur), "B") is None


def test_fetch_player_alias_owned_by_another_player_not_attributed(fixture_data):
    """審核 Finding 3：同一資料列的姓名與別名分屬兩位球員時，兩人都不歸戶。"""
    from cpbl.api.staff_championships import fetch_for_player

    cur = {"A": "賈西", "B": "賈　西"}  # 資料列 name=賈西、aliases=[賈　西]
    assert fetch_for_player(_Cur(cur), "A") is None
    # 只有一人時照常歸戶
    assert fetch_for_player(_Cur({"A": "賈西"}), "A")["items"][0]["level"] == "二軍"


def test_fetch_coach_page_excludes_rows_owned_by_a_player_page(fixture_data):
    """審核 Finding 4：唯一對到球員頁的紀錄只在球員頁出現，教練頁不回（不開啟查無此教練的頁）。"""
    from cpbl.api.staff_championships import fetch_for_coach

    assert fetch_for_coach(_Cur({"0000000486": "張泰山"}), "張泰山") is None
    # 沒有球員頁（純教練）或同名歧義：留在教練頁
    assert fetch_for_coach(_Cur({}), "張泰山")["items"][0]["year"] == 2023
    assert fetch_for_coach(_Cur({"A": "張泰山", "B": "張泰山"}), "張泰山")["items"][0]["year"] == 2023


def test_fetch_coach_page_excludes_rows_with_explicit_player_id(fixture_data):
    """人工明填 player_id 的列屬於球員頁，以姓名定址的教練頁不重複顯示。"""
    from cpbl.api import staff_championships as sc

    fixture_data["team_years"][0]["staff"][1]["player_id"] = "P1"
    assert sc.fetch_for_coach(_Cur({}), "王昊") is None
    assert sc.fetch_for_player(_Cur({"P1": "王小昊"}), "P1")["items"][0]["year"] == 2023


def _seed(path: str, pattern: str) -> dict[int, str]:
    import re
    from pathlib import Path

    text = (Path(__file__).resolve().parent.parent / path).read_text(encoding="utf-8")
    return {int(m.group(1)): m.group(2) for m in re.finditer(pattern, text)}


def test_resource_covers_every_champion_year_with_matching_team():
    """驗收 3／年份錯置風險：每個冠軍年都在、隊碼等於 052 種子、有來源或明確標缺漏。"""
    from cpbl.api.staff_championships import load

    data = load()
    champs = _seed("migrations/052_championships.sql", r"\((\d{4}), '(\w+)',")
    by_year = {ty["year"]: ty for ty in data["team_years"]}
    assert set(range(1990, data["through_year"] + 1)) <= set(by_year)
    for y, code in champs.items():
        if y > data["through_year"]:
            continue
        ty = by_year[y]
        assert ty["champion_team_code"] == code, y
        if ty["status"] == "listed":
            assert any(s["site"] == "twbsball" for s in ty["sources"]), y
            assert ty["league_year_check"], y  # 以內文聯盟年核對，不用頁名換算


def test_resource_excludes_champion_manager_and_executives():
    """驗收 4：奪冠總教練（054）、領隊、副領隊不出現在教練團奪冠紀錄。"""
    from cpbl.api.staff_championships import load, norm_name

    managers = _seed("migrations/054_championship_managers.sql", r"\((\d{4}), '([^']+)',")
    for ty in load()["team_years"]:
        names = {norm_name(p["name"]) for p in ty["staff"]}
        assert norm_name(managers[ty["year"]]) not in names, ty["year"]
        for p in ty["staff"]:
            assert "領隊" not in (p["title"] or ""), (ty["year"], p["name"])


def test_resource_zhang_taishan_and_single_source_flags():
    from cpbl.api.staff_championships import load

    data = load()
    ty = next(t for t in data["team_years"] if t["year"] == 2023)
    zts = next(p for p in ty["staff"] if p["name"] == "張泰山")
    assert (zts["level"], zts["title"], zts["single_source"]) == ("一軍", "打擊教練", False)
    for t in data["team_years"]:
        for p in t["staff"]:
            assert p["single_source"] == (len(p["sources"]) == 1)


def test_resource_rows_cited_by_review_round1():
    """審核 #470 第 1 輪 Finding 1、2 指出的漏列／錯標，資料檔已依原文補正。"""
    from cpbl.api.staff_championships import load

    by = {(t["year"], p["name"]): p for t in load()["team_years"] for p in t["staff"]}
    # Finding 1：中文維基雙參數 Link-en
    assert by[(2015, "蘭斯父")]["title"] == "客座打擊教練"
    assert by[(2016, "馮喬許")]["title"] == "客座打擊教練"
    assert (by[(2020, "納瓦洛")]["single_source"], by[(2020, "納瓦洛")]["title"]) == (False, "投手教練")
    # Finding 2：年表首段以外的教練與異動原文
    for k in [(2005, "黃忠義"), (2013, "中島輝士"), (2013, "紀藤真琴"), (2013, "吳志峯")]:
        assert k in by and by[k]["note"], k
    assert by[(2013, "吳志峯")]["player_id"] == "0000003165"  # 與 2011 同一人工歸戶例外
    assert by[(2005, "闕樹木")]["single_source"] is False
    assert by[(2005, "飛勇")]["single_source"] is False
    assert "開季前三場被禁賽而代理" in by[(2013, "羅國璋")]["note"]
    assert "交出兵權，轉任兄弟象隊投捕教練" in by[(2001, "林百亨")]["note"]
    assert "寺岡暫代" in by[(1999, "寺岡孝")]["note"]
    assert "球員轉教練" in by[(2025, "許禹壕")]["note"]
    # 需求方尚未表示意見：羅敏卿 2007、2008 維持「二軍」（審核 Finding 8，不動）
    assert by[(2007, "羅敏卿")]["level"] == by[(2008, "羅敏卿")]["level"] == "二軍"
