"""#494：2025 以前總教練任期的人工校正檔，與 2026 起的球風標記（純函式，不連 DB）。

維基列＝``fixtures/managers_wiki_through_2025.json``（六隊全部 89 列）。真 SQL 與三個端點在 ``test_head_managers_db.py``。
"""

from __future__ import annotations

import json
from copy import deepcopy
from datetime import date

import pytest

from cpbl import head_managers as hm
from tests.test_head_managers import OPENING_2026, TERMS_2026, FakeDB, g, wiki_rows

NA = (None,) * 4
# （隊, 姓名）→ 該人在該隊 2025 以前全部的列：起, 訖, 場, 勝, 敗, 和。依據見規劃 §2、§3 與需求方 2026-12-22 裁定。
CORRECTED = {
    # 任期中斷，拆列
    ("AAA011", "徐生明"): [(1991, 1993, 270, 135, 118, 17), (1996, 1999, 387, 200, 176, 11)],
    ("ADD011", "羅國璋"): [(2007, 2007, 33, 23, 10, 0), (2013, 2013, 3, 2, 1, 0)],
    ("AEO011", "劉榮華"): [(2004, 2006, 221, 113, 99, 9), (2008, 2008, 17, 7, 10, 0), (2011, 2012, *NA),
                         (2018, 2018, 3, 1, 2, 0)],
    ("AJL011", "蔡榮宗"): [(2003, 2003, 68, 13, 47, 8), (2010, 2010, 120, 55, 62, 3)],
    ("AJL011", "洪一中"): [(2004, 2009, 554, 295, 245, 14), (2011, 2019, 1076, 589, 472, 15)],
    # 戰績存疑，有第三來源
    ("ACN011", "曾紀恩"): [(1990, 1991, 180, 72, 98, 10)],
    ("ACN011", "江仲豪"): [(1996, 1998, 301, 130, 156, 15)],
    ("ADD011", "大石彌太郎"): [(1994, 1996, 290, 170, 111, 9)],
    ("ACN011", "林百亨"): [(2000, 2001, 96, 39, 53, 4)],
    ("ACN011", "林易增"): [(2001, 2005, 471, 259, 190, 22)],
    ("ACN011", "王光輝"): [(2007, 2009, 224, 108, 111, 5)],
    ("ACN011", "陳瑞振"): [(2010, 2012, 358, 180, 174, 4)],
    ("ADD011", "陳連宏"): [(2013, 2015, 283, 134, 138, 11)],
    # 無法確認
    ("AEO011", "張文宗"): [(2011, 2012, *NA)],
}
NOT_COACHING = {("AAA011", "徐生明"): {1994, 1995}, ("ADD011", "羅國璋"): set(range(2008, 2013)),
                ("AEO011", "劉榮華"): {2007, 2009, 2010}, ("AJL011", "蔡榮宗"): set(range(2004, 2010)),
                ("AJL011", "洪一中"): {2010}}
KNOWN = [(r["team_code"], r["name"], r["from_year"], r["to_year"]) for r in wiki_rows()]


def _record(r: dict) -> tuple:
    return r["from_year"], r["to_year"], r["g"], r["w"], r["l"], r["ties"]


def _by_person(rows: list[dict]) -> dict[tuple, list[dict]]:
    out: dict[tuple, list[dict]] = {}
    for r in rows:
        out.setdefault((r["team_code"], r["name"]), []).append(r)
    return out


@pytest.fixture()
def pages(monkeypatch):
    """兩頁實際走的讀取函式；2026 名單釘住。"""
    monkeypatch.setattr(hm, "load_terms", lambda: TERMS_2026)

    def read(wiki: list[dict] | None = None) -> tuple[dict, dict]:
        db = FakeDB(wiki_rows() if wiki is None else wiki)
        team = [r for code in hm.TEAM_CODES.values() for r in hm.team_eras(db, code)]
        coach = [{k: v for k, v in r.items() if k != "team_name"}
                 for name in sorted({r["name"] for r in team}) for r in hm.eras_for_name(db, name)]
        return _by_person(team), _by_person(coach)
    return read


# =========================================================================== 校正檔與檢查器


def _repo_file() -> dict:
    return json.loads(hm.CORRECTIONS.read_text(encoding="utf-8"))


def test_repo_corrections_are_valid():
    errors = hm.validate_corrections(_repo_file(), known=KNOWN)

    assert not errors, "總教練校正檔有誤：\n" + "\n".join(errors)


def _edit(i: int, **kv):
    return lambda d: d["rows"][i].update(kv)


BAD_FILES = [
    ("最外層形狀錯", lambda d: d.pop("rows"), "最外層必須是"),
    ("沒有沒執教年份清單", lambda d: d.pop("not_coaching"), "最外層必須是"),
    ("沒執教年份少欄", lambda d: d["not_coaching"][0].pop("years"), "not_coaching 第 1 筆：必須恰有"),
    ("沒執教年份卻有列", lambda d: d["not_coaching"][0]["years"].append(1996), "not_coaching 第 1 筆：1996 年已有第 2 筆"),
    ("沒執教年份對不到人", lambda d: d["not_coaching"][0].update(name="徐生名"), "not_coaching 第 1 筆：rows 裡沒有味全的徐生名"),
    ("少欄", lambda d: d["rows"][0].pop("note"), "第 1 筆：必須恰有"),
    ("隊名不在六隊", _edit(0, team="味全龍"), "第 1 筆 team"),
    ("姓名含空格", _edit(2, name="曾 紀恩"), "第 3 筆 name：姓名不可空白或含空格"),
    ("年份顛倒", _edit(2, from_year=1991, to_year=1990), "第 3 筆 from_year／to_year"),
    ("年份超過 2025", _edit(2, to_year=2026), "第 3 筆 from_year／to_year"),
    ("勝敗和不等於場數", _edit(2, l=88), "第 3 筆：勝＋敗＋和（170）不等於場數（180）"),
    ("戰績只填一半", _edit(2, l=None), "第 3 筆：場、勝、敗、和必須是"),
    ("戰績空白卻沒標無法確認", _edit(2, g=None, w=None, l=None, t=None), "第 3 筆：場、勝、敗、和必須是"),
    ("標無法確認卻填了戰績", _edit(2, unverified=True), "第 3 筆：unverified"),
    ("有季後賽欄的隊沒填", _edit(2, postseason=None), "第 3 筆 postseason"),
    ("沒有季後賽資料的隊填了次數", _edit(0, postseason=0), "第 1 筆 postseason"),
    ("沒有來源", _edit(2, sources=[]), "第 3 筆 sources"),
    ("來源沒有版本", _edit(2, sources=[{"url": "https://example.org", "revision": ""}]), "第 3 筆 sources"),
    ("同一人年份重疊", _edit(10, from_year=2007, to_year=2007), "第 11 筆：與第 10 筆年份重疊"),
    ("姓名打錯，對不到現有的人", _edit(2, name="曾記恩"), "第 3 筆：維基名單裡沒有兄弟的曾記恩"),
    ("整組替換漏掉一列", lambda d: d["rows"].pop(15), "富邦的劉榮華：維基有 2018–2018"),
    ("整組替換漏掉中間一段", lambda d: d["rows"].pop(13), "富邦的劉榮華：維基有 2004–2012，其中 2008 年"),
    ("任期縮短一年", _edit(12, to_year=2005), "富邦的劉榮華：維基有 2004–2012，其中 2006 年"),
]


@pytest.mark.parametrize(("mutate", "message"), [b[1:] for b in BAD_FILES], ids=[b[0] for b in BAD_FILES])
def test_checker_rejects_each_kind_of_mistake(mutate, message):
    data = _repo_file()
    mutate(data)

    errors = hm.validate_corrections(data, known=KNOWN)

    assert len(errors) == 1 and message in errors[0]


def test_dropping_any_term_of_a_split_manager_is_rejected():
    """拆成多列的人，不論漏掉頭、尾或中間哪一段，都要被擋下（整組替換會讓那段從三頁消失）。"""
    rows = _repo_file()["rows"]
    people = [(r["team"], r["name"]) for r in rows]
    accepted = []
    for i, person in enumerate(people):
        data = _repo_file()
        del data["rows"][i]
        if people.count(person) > 1 and not hm.validate_corrections(data, known=KNOWN):
            accepted.append((*person, rows[i]["from_year"]))

    assert accepted == []


@pytest.mark.parametrize("content", [None, "{", '{"schema_version": 1, "rows": [{}]}'])
def test_broken_file_falls_back_to_the_wiki_rows(monkeypatch, tmp_path, caplog, content, pages):
    path = tmp_path / "head_manager_corrections.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(hm, "CORRECTIONS", path)

    team, coach = pages()

    assert team == coach
    assert [_record(r) for r in team["AAA011", "徐生明"]] == [(1991, 1999, 657, 335, 294, 28)]
    assert "總教練校正檔無法使用" in caplog.text


# =========================================================================== 兩頁（驗收 1–4）


def test_corrected_terms_and_records(pages):
    team, coach = pages()

    assert {k: [_record(r) for r in team[k]] for k in CORRECTED} == CORRECTED
    assert {k: [_record(r) for r in coach[k]] for k in CORRECTED} == CORRECTED
    for key, years in NOT_COACHING.items():
        assert not any(r["from_year"] <= y <= r["to_year"] for r in team[key] for y in years)


def test_corrected_terms_carry_the_team_name_of_the_time(pages):
    """時期名稱用當時隊名。味全、統一的列在站上都沒有時期名稱，校正列同樣留空。"""
    team, coach = pages()

    for rows in (team, coach):
        assert {(name, r["from_year"]): r["era_name"] for code, name in CORRECTED for r in rows[code, name]
                if code in ("AEO011", "AJL011")} == {
            ("劉榮華", 2004): "興農牛", ("劉榮華", 2008): "興農牛", ("劉榮華", 2011): "興農牛", ("劉榮華", 2018): "富邦悍將",
            ("張文宗", 2011): "興農牛",
            ("蔡榮宗", 2003): "第一金剛", ("蔡榮宗", 2010): "La New熊",
            ("洪一中", 2004): "La New熊", ("洪一中", 2011): "Lamigo桃猿"}
        assert {code: {r["era_name"] for c, name in CORRECTED if c == code for r in rows[c, name]}
                for code in ("AAA011", "ACN011", "ADD011")} == {"AAA011": {""}, "ACN011": {"兄弟象"}, "ADD011": {""}}


def test_both_pages_agree_and_records_add_up_for_every_manager(pages):
    """六隊全部的列：兩頁逐欄相同；勝＋敗＋和＝場數，否則就是標了無法確認的空值。"""
    team, coach = pages()

    assert team == coach
    rows = [r for person in team.values() for r in person]
    assert len(rows) == 91 + 6  # 部署前 91 列；5 位拆列共多 6 列
    assert [(r["name"], r["from_year"]) for r in rows if r["record_unverified"]] == [("劉榮華", 2011), ("張文宗", 2011)]
    for r in rows:
        if r["record_unverified"]:
            assert [r[k] for k in ("g", "w", "l", "ties", "win_pct")] == [None] * 5
        else:
            assert r["g"] == r["w"] + r["l"] + r["ties"]


@pytest.mark.parametrize("missing", ["g", "w", "l", "ties"])
def test_a_partly_empty_record_shows_no_numbers_at_all(pages, missing):
    """``cpbl.managers`` 容許只有部分戰績欄是空的：標成無法確認就五欄全空，接上 2026 的列也一樣。"""
    wiki = wiki_rows()
    for r in wiki:
        if r["name"] in ("寺岡孝", "葉君璋") and r["team_code"] == "AAA011":
            r[missing] = None
    team, coach = pages(wiki)

    assert team == coach
    for name, last in (("寺岡孝", 1999), ("葉君璋", 2026)):
        [r] = team["AAA011", name]
        assert (r["to_year"], r["record_unverified"]) == (last, True)
        assert [r[k] for k in ("g", "w", "l", "ties", "win_pct")] == [None] * 5


def test_everyone_else_is_untouched(monkeypatch, pages):
    corrected, _ = pages()
    monkeypatch.setattr(hm, "corrections_for_pages", lambda: ())
    original, _ = pages()

    assert {k: v for k, v in corrected.items() if k not in CORRECTED} == {
        k: v for k, v in original.items() if k not in CORRECTED}
    assert set(corrected) == set(original)
    for key in CORRECTED:  # 冠軍數、季後賽次數拆列後總和不變
        for col in ("championships", "postseason"):
            assert sum(r[col] or 0 for r in corrected[key]) == sum(r[col] or 0 for r in original[key]), (key, col)


def test_corrections_survive_a_wiki_rescrape_and_repeated_reads(pages):
    """爬蟲整隊重寫 ``cpbl.managers``（數字變了、或維基自己改好了）：結果仍以校正檔為準，重讀不累加。"""
    first = pages()
    rescraped = wiki_rows()
    for r in rescraped:
        if (r["team_code"], r["name"]) in CORRECTED:
            r.update(g=1, w=1, l=0, ties=0, win_pct=1.0)

    assert pages() == first
    assert {k: v for k, v in pages(rescraped)[0].items() if k in CORRECTED} == {
        k: v for k, v in first[0].items() if k in CORRECTED}


def test_corrections_do_not_invent_people(pages):
    """``cpbl.managers`` 沒有那個人（空表、姓名打錯）：不因校正檔多出一列。"""
    team, _ = pages([])

    assert set(team) == {(code, name) for code, name in OPENING_2026.items()}


def test_apply_corrections_leaves_its_input_alone():
    rows = wiki_rows("AAA011")
    before = deepcopy(rows)
    hm.apply_corrections(rows, hm.load_corrections())

    assert rows == before


def test_source_never_claims_our_own_calculation_before_2026(pages):
    team, _ = pages()
    rows = [r for person in team.values() for r in person]

    assert {r["source"] for r in rows if r["to_year"] <= 2025} == {"wiki", "corrected"}
    assert {(r["team_code"], r["name"]) for r in rows if r["source"] == "corrected"} == set(CORRECTED)
    assert {r["name"] for r in rows if r["source"] == "db"} == {"後藤光尊", "曾豪駒"}


# =========================================================================== 球風標記：每季帶最多例行賽的人（驗收 5）


def main_managers(monkeypatch, changes: list[tuple[str, str]], games: list[hm.TeamGame]) -> dict[int, str]:
    monkeypatch.setattr(hm, "load_terms",
                        lambda: tuple(hm.Term("AAA011", n, date.fromisoformat(d)) for n, d in changes))
    monkeypatch.setattr(hm, "_team_games", lambda _cur, teams: {t: games for t in teams})
    return hm.season_main_managers(None, "AAA011")


def test_real_2026_marks(monkeypatch):
    monkeypatch.setattr(hm, "load_terms", lambda: TERMS_2026)

    assert {t: hm.season_main_managers(FakeDB(), t) for t in OPENING_2026} == {
        t: {2026: n} for t, n in OPENING_2026.items()}


def test_mid_season_change_marks_whoever_managed_more_games(monkeypatch):
    changes = [("甲", "2026-01-01"), ("乙", "2026-06-01")]
    games = [g("2026-05-01"), g("2026-05-02", "L"), g("2026-05-03", "T"), g("2026-06-01"), g("2026-06-02")]

    assert main_managers(monkeypatch, changes, games) == {2026: "甲"}
    # 進行中：顯示到目前為止帶最多場的人；未完成與季後賽都不算
    more = [*games, g("2026-06-03"), g("2026-06-04")]
    assert main_managers(monkeypatch, changes, more) == {2026: "乙"}
    ignored = [*games, g("2026-06-05", None, upcoming=True), g("2026-10-01", kind="E"), g("2026-10-20", kind="C")]
    assert main_managers(monkeypatch, changes, ignored) == {2026: "甲"}


def test_same_number_of_games_is_not_marked(monkeypatch):
    changes = [("甲", "2026-01-01"), ("乙", "2026-06-01")]

    assert main_managers(monkeypatch, changes, [g("2026-05-01"), g("2026-06-01")]) == {}


def test_returning_manager_adds_up_both_spells(monkeypatch):
    changes = [("甲", "2026-01-01"), ("乙", "2026-06-01"), ("甲", "2026-07-01")]
    games = [g("2026-05-01"), g("2026-06-01"), g("2026-06-02"), g("2026-07-01"), g("2026-07-02")]

    assert main_managers(monkeypatch, changes, games) == {2026: "甲"}


def test_seasons_are_independent_and_unopened_ones_are_absent(monkeypatch):
    changes = [("甲", "2026-01-01"), ("乙", "2026-12-01")]
    season_2026 = [g("2026-05-01")]
    scheduled = [*season_2026, g("2027-03-28", None, upcoming=True)]

    assert main_managers(monkeypatch, changes, scheduled) == {2026: "甲"}
    assert main_managers(monkeypatch, changes, [*season_2026, g("2027-03-28")]) == {2026: "甲", 2027: "乙"}


def test_unreadable_list_leaves_the_marks_out(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(hm, "RESOURCE", tmp_path / "missing.json")

    assert hm.season_main_managers(FakeDB(), "AAA011") == {}
    assert "總教練名單無法使用" in caplog.text
