"""#476：總教練名單檢查器、逐場歸屬、任期切分與冠軍計數（純函式，不連 DB）。

固定資料：2025 以前的任期列＝``fixtures/managers_wiki_through_2025.json``（維基六隊條目的解析結果）；2026 比賽＝
CI 基底的真實 ``games.csv``。SQL 與三個端點在 ``tests/test_head_managers_db.py``（CI 資料基底才跑）。
"""

from __future__ import annotations

import csv
import json
from copy import deepcopy
from datetime import date
from pathlib import Path

import pytest

from cpbl import head_managers as hm
from cpbl.franchises import franchise_of
from tests.test_championship_managers import _manager_rows

FIXTURES = Path(__file__).parent / "fixtures"
TITLES = [*((n, f, y) for y, (n, f, _s) in _manager_rows().items()), ("葉君璋", "AAA011", 2026)]
# 2026 開季在任者（釘住；之後需求方更新名單不影響這裡的 2026 案例）。
OPENING_2026 = {"AAA011": "葉君璋", "ACN011": "平野惠一", "ADD011": "林岳平",
                "AEO011": "後藤光尊", "AJL011": "曾豪駒", "AKP011": "洪一中"}
TERMS_2026 = tuple(hm.Term(code, name, date(2026, 1, 1)) for code, name in OPENING_2026.items())
# 規劃 §2.4：（隊, 姓名）→ 該隊該人所有列的（起, 訖, 勝, 敗, 和）。
EXPECTED = {
    ("AAA011", "葉君璋"): [(2019, 2026, 349, 357, 14)],
    ("ACN011", "平野惠一"): [(2024, 2026, 196, 162, 2)],
    ("ADD011", "林岳平"): [(2020, 2026, 424, 396, 14)],
    ("AEO011", "後藤光尊"): [(2026, 2026, 59, 61, 0)],
    ("AJL011", "曾豪駒"): [(2020, 2023, 245, 224, 11), (2026, 2026, 57, 61, 2)],
    ("AKP011", "洪一中"): [(2022, 2026, 162, 194, 4)],
}


def wiki_rows(team: str | None = None) -> list[dict]:
    data = json.loads((FIXTURES / "managers_wiki_through_2025.json").read_text(encoding="utf-8"))
    rows = [dict(zip(data["columns"], r, strict=True)) for r in data["rows"]]
    for r in rows:
        r["ties"] = r.pop("t")
        del r["championships"]
    return [r for r in rows if team in (None, r["team_code"])]


def real_2026_games(team: str) -> list[hm.TeamGame]:
    out = []
    with (FIXTURES / "ci_base" / "games.csv").open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["year"] != "2026" or r["kind_code"] not in "AEC":
                continue
            hs, as_ = int(r["home_score"] or 0), int(r["away_score"] or 0)
            for code, mine, theirs in ((r["home_team_code"], hs, as_), (r["away_team_code"], as_, hs)):
                if franchise_of(code) == team:
                    result = None if hs + as_ == 0 else "W" if mine > theirs else "L" if theirs > mine else "T"
                    out.append(hm.TeamGame(2026, r["kind_code"], date.fromisoformat(r["game_date"]), result))
    return out


def eras(team: str, terms=TERMS_2026, games=None) -> list[dict]:
    rows = hm.combine(team, wiki_rows(team),
                      hm.team_stints(terms, team, real_2026_games(team) if games is None else games), era_name="")
    hm.count_championships(rows, TITLES)
    return rows


def g(day: str, result: str | None = "W", kind: str = "A", *, upcoming: bool = False) -> hm.TeamGame:
    d = date.fromisoformat(day)
    return hm.TeamGame(d.year, kind, d, result, upcoming)


def stints(changes: list[tuple[str, str]], games: list[hm.TeamGame]) -> list[tuple]:
    terms = [hm.Term("AAA011", name, date.fromisoformat(d)) for name, d in changes]
    return [(s.name, s.from_year, s.to_year, s.w, s.l, s.t, s.not_yet_played)
            for s in hm.team_stints(terms, "AAA011", games)]


# =========================================================================== 名單檔與檢查器


def test_repo_list_is_valid():
    """需求方在 PR 改錯格式時，CI 紅在這裡；訊息會列出第幾筆、哪一欄。"""
    errors = hm.validate(json.loads(hm.RESOURCE.read_text(encoding="utf-8")))

    assert not errors, "總教練名單有誤：\n" + "\n".join(errors)


def _valid() -> dict:
    return {"schema_version": 1,
            "terms": [{"team": t, "name": f"教練{i}", "from": "2026-01-01"} for i, t in enumerate(hm.TEAM_CODES)]}


def _append(**row):
    return lambda d: d["terms"].append(row)


def _set(i: int, **kv):
    return lambda d: d["terms"][i].update(kv)


BAD_LISTS = [
    ("隊名不在六隊", _append(team="味全龍", name="新帥", **{"from": "2027-01-01"}), "第 7 筆 team"),
    ("日期格式錯", _append(team="味全", name="新帥", **{"from": "2027/3/1"}), "第 7 筆 from：日期必須是 YYYY-MM-DD"),
    ("日期不存在", _append(team="味全", name="新帥", **{"from": "2027-02-30"}), "第 7 筆 from：日期必須是 YYYY-MM-DD"),
    ("早於起點", _set(0, **{"from": "2025-12-31"}), "第 1 筆 from：不可早於 2026-01-01"),
    ("同隊日期沒有遞增", _append(team="味全", name="新帥", **{"from": "2026-01-01"}), "第 7 筆 from：味全的日期必須晚於第 1 筆"),
    ("連續兩筆同名", _append(team="味全", name="教練0", **{"from": "2027-01-01"}), "第 7 筆 name：味全連續兩筆是同一人"),
    ("少了某隊", lambda d: d["terms"].pop(5), "缺少球隊：台鋼"),
    ("姓名空白", _append(team="味全", name="", **{"from": "2027-01-01"}), "第 7 筆 name：姓名不可空白或含空格"),
    ("姓名含空格", _append(team="味全", name="新 帥", **{"from": "2027-01-01"}), "第 7 筆 name：姓名不可空白或含空格"),
    ("姓名尾端全形空格", _append(team="味全", name="新帥\u3000", **{"from": "2027-01-01"}), "第 7 筆 name：姓名不可空白或含空格"),
    ("改掉原本那筆而不是加一筆", _set(0, name="新帥", **{"from": "2026-12-01"}), "第 1 筆 from：味全的第一筆必須是 2026-01-01"),
    ("少欄", _append(team="味全", name="新帥"), "第 7 筆：必須恰有"),
    ("最外層形狀錯", lambda d: d.pop("terms"), "最外層必須是"),
]


@pytest.mark.parametrize(("mutate", "message"), [b[1:] for b in BAD_LISTS], ids=[b[0] for b in BAD_LISTS])
def test_checker_rejects_each_kind_of_mistake(mutate, message):
    data = _valid()
    assert hm.validate(data) == []
    mutate(data)

    errors = hm.validate(data)

    assert len(errors) == 1 and message in errors[0]


@pytest.mark.parametrize("content", [None, "{", '{"schema_version": 1, "terms": []}'])
def test_unreadable_list_raises_for_autofill_and_degrades_for_pages(monkeypatch, tmp_path, content):
    path = tmp_path / "head_managers.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setattr(hm, "RESOURCE", path)

    with pytest.raises(hm.HeadManagersError):
        hm.load_terms()
    assert hm.terms_for_pages() == ()


def test_pages_without_the_list_show_only_2025_and_earlier():
    [ye] = [r for r in eras("AAA011", terms=()) if r["name"] == "葉君璋"]

    assert (ye["from_year"], ye["to_year"], ye["w"], ye["l"], ye["ties"]) == (2019, 2025, 282, 304, 14)
    assert not any(r["name"] == "後藤光尊" for r in eras("AEO011", terms=()))


# =========================================================================== 六隊對照（規劃 §2.4；驗收 1、3）


@pytest.mark.parametrize(("team", "name"), list(EXPECTED))
def test_six_teams_match_the_plan(team, name):
    rows = [r for r in eras(team) if r["name"] == name]

    assert [(r["from_year"], r["to_year"], r["w"], r["l"], r["ties"]) for r in rows] == EXPECTED[team, name]
    for r in rows:
        assert r["g"] == r["w"] + r["l"] + r["ties"]
        assert r["win_pct"] == round(r["w"] / (r["w"] + r["l"]), 3)


def test_rakuten_terms_no_longer_cover_the_manager_in_between():
    spans = {(r["name"], r["from_year"], r["to_year"]) for r in eras("AJL011")}

    assert {("曾豪駒", 2020, 2023), ("古久保健二", 2024, 2025), ("曾豪駒", 2026, 2026)} <= spans
    assert not any(n == "曾豪駒" and a <= 2024 <= b for n, a, b in spans)


# =========================================================================== 冠軍欄（驗收 2）


def test_all_37_titles_land_on_exactly_one_row():
    rows = [r for team in hm.TEAM_CODES.values() for r in eras(team)]
    hits = {(name, team, year): sum(r["name"] == name and r["team_code"] == team
                                    and r["from_year"] <= year <= r["to_year"] for r in rows)
            for name, team, year in TITLES}

    assert len(TITLES) == 37 and set(hits.values()) == {1}
    assert sum(r["championships"] for r in rows) == 37


def test_titles_previously_shown_as_zero():
    got = {(r["team_code"], r["name"], r["from_year"]): r["championships"]
           for team in ("AAA011", "AJL011", "AEO011") for r in eras(team) if r["championships"]}

    assert got == {("AAA011", "宋宦勳", 1990): 1, ("AAA011", "徐生明", 1991): 3, ("AAA011", "葉君璋", 2019): 2,
                   ("AJL011", "洪一中", 2004): 7, ("AJL011", "古久保健二", 2024): 1,
                   ("AEO011", "劉榮華", 2004): 2, ("AEO011", "葉君璋", 2015): 1}


# =========================================================================== 季後賽欄（裁定 1）


def test_postseason_column():
    """兄弟、統一接著維基次數加計；其他四隊含 2025 以前的列＝沒資料（None），純 2026 起的列照實計。"""
    po = {(r["team_code"], r["name"], r["from_year"]): r["postseason"]
          for team in hm.TEAM_CODES.values() for r in eras(team)}

    assert po["ACN011", "平野惠一", 2024] == 3 and po["ADD011", "林岳平", 2020] == 6
    assert po["AAA011", "葉君璋", 2019] is None and po["AKP011", "洪一中", 2022] is None
    assert po["AJL011", "曾豪駒", 2020] is None and po["AJL011", "曾豪駒", 2026] == 0
    assert po["AEO011", "後藤光尊", 2026] == 0


def test_postseason_games_never_count_as_regular_wins():
    [s] = hm.team_stints([hm.Term("AAA011", "甲", date(2026, 1, 1))], "AAA011",
                         [g("2026-09-01"), g("2026-10-09", "W", "E"), g("2026-10-17", "L", "C")])

    assert (s.w, s.l, s.t, s.postseason_years) == (1, 0, 0, {2026})


# =========================================================================== 逐場歸屬（驗收 1、4）


@pytest.mark.parametrize("team", list(OPENING_2026))
def test_mid_season_segments_add_up_to_the_team_record(team):
    """A→代理→A：各段相加＝全隊戰績，A 仍是一列、只算自己帶的場次。"""
    games = real_2026_games(team)
    name = OPENING_2026[team]
    [whole] = hm.team_stints(TERMS_2026, team, games)
    terms = (hm.Term(team, name, date(2026, 1, 1)), hm.Term(team, "代理", date(2026, 6, 10)),
             hm.Term(team, name, date(2026, 7, 5)))

    main, interim = hm.team_stints(terms, team, games)

    assert (main.name, interim.name) == (name, "代理")
    assert [main.w + interim.w, main.l + interim.l, main.t + interim.t] == [whole.w, whole.l, whole.t]
    assert interim.w + interim.l + interim.t == sum(
        x.kind_code == "A" and x.result is not None and date(2026, 6, 10) <= x.game_date < date(2026, 7, 5)
        for x in games) > 0


def test_start_day_doubleheader_and_scoreless_tie_go_to_the_new_manager():
    games = [g("2026-06-30"), g("2026-07-01", "L"), g("2026-07-01", "W"), g("2026-07-02", "T")]

    assert stints([("舊", "2026-01-01"), ("新", "2026-07-01")], games) == [
        ("舊", 2026, 2026, 1, 0, 0, False), ("新", 2026, 2026, 1, 1, 1, False)]


def test_unfinished_games_are_not_counted():
    assert stints([("甲", "2026-01-01")], [g("2026-05-01"), g("2026-05-02", None), g("2027-05-02", None, upcoming=True)]) \
        == [("甲", 2026, 2026, 1, 0, 0, False)]


def test_a_full_season_away_splits_the_term_but_an_interim_does_not():
    games = [g("2026-05-01"), g("2027-05-01", "L"), g("2028-05-01")]

    assert stints([("甲", "2026-01-01"), ("乙", "2027-01-01"), ("甲", "2028-01-01")], games) == [
        ("甲", 2026, 2026, 1, 0, 0, False), ("乙", 2027, 2027, 0, 1, 0, False), ("甲", 2028, 2028, 1, 0, 0, False)]
    assert stints([("甲", "2026-01-01"), ("乙", "2027-04-01"), ("甲", "2027-04-20")], games) == [
        ("甲", 2026, 2028, 2, 1, 0, False)]  # 乙已卸任且沒帶過比賽：不列


# =========================================================================== 休季與跨年（驗收 6）

SEASON_2026 = [g("2026-09-30", "L"), g("2026-10-26", "W", "C"), g("2026-10-27", None, "C")]  # 最後一場不必打


def test_new_manager_registered_in_the_offseason_starts_next_year_with_zero_games():
    changes = [("舊", "2026-01-01"), ("新", "2026-12-01")]
    before = ("舊", 2026, 2026, 0, 1, 0, False)

    assert stints(changes, SEASON_2026) == [before, ("新", 2027, 2027, 0, 0, 0, True)]
    # 2027 賽程已匯入、還沒開打：不變；首戰之後才開始累計，前任 2026 不動。
    scheduled = [*SEASON_2026, g("2027-03-28", None, upcoming=True)]
    assert stints(changes, scheduled) == [before, ("新", 2027, 2027, 0, 0, 0, True)]
    opened = [*SEASON_2026, g("2027-03-28", "W")]
    assert stints(changes, opened) == [before, ("新", 2027, 2027, 1, 0, 0, False)]


def test_registration_before_a_phantom_unplayed_game_still_starts_next_year():
    """10/26 封王、10/27 排了但不必打：10/27 就任不算 2026 的人。"""
    assert stints([("舊", "2026-01-01"), ("新", "2026-10-27")], SEASON_2026)[1] == ("新", 2027, 2027, 0, 0, 0, True)


def test_first_season_when_the_schedule_is_missing_or_still_running():
    assert stints([("舊", "2026-01-01"), ("新", "2027-01-15")], SEASON_2026)[1][:3] == ("新", 2027, 2027)
    running = [g("2026-06-01"), g("2026-08-01", None, upcoming=True)]
    assert stints([("舊", "2026-01-01"), ("新", "2026-07-01")], running)[1] == ("新", 2026, 2026, 0, 0, 0, True)


def test_current_manager_term_does_not_grow_without_games():
    assert stints([("甲", "2026-01-01")], [*SEASON_2026, g("2027-03-28", None, upcoming=True)]) == [
        ("甲", 2026, 2026, 0, 1, 0, False)]


def test_offseason_registration_keeps_real_2026_records():
    terms = (*TERMS_2026, hm.Term("AEO011", "新帥", date(2026, 12, 1)))

    rows = [r for r in eras("AEO011", terms) if r["from_year"] >= 2026]

    assert [(r["name"], r["from_year"], r["w"], r["l"], r["ties"], r["not_yet_played"]) for r in rows] == [
        ("後藤光尊", 2026, 59, 61, 0, False), ("新帥", 2027, 0, 0, 0, True)]
    assert rows[1]["win_pct"] is None and rows[1]["championships"] == 0


# =========================================================================== 在任者與現役教練團卡片（裁定 2）


def test_manager_on_uses_the_start_day():
    terms = [hm.Term("AAA011", "舊", date(2026, 1, 1)), hm.Term("AAA011", "新", date(2026, 7, 1))]

    assert hm.manager_on(terms, "AAA011", date(2026, 6, 30)) == "舊"
    assert hm.manager_on(terms, "AAA011", date(2026, 7, 1)) == "新"
    assert hm.manager_on(terms, "AAA011", date(2025, 12, 31)) is None
    assert hm.manager_on(terms, "ACN011", date(2026, 7, 1)) is None


COACHES = [{"pos": "一軍總教練", "name": "舊", "uniform_no": "9"},
           {"pos": "一軍首席教練", "name": "升任", "uniform_no": "8"},
           {"pos": "一軍打擊教練", "name": "打擊", "uniform_no": "7"}]


@pytest.mark.parametrize(("name", "expected"), [
    ("舊", COACHES),
    (None, COACHES),
    ("外聘", [{"pos": "一軍總教練", "name": "外聘", "uniform_no": None}, *COACHES[1:]]),
    ("升任", [{"pos": "一軍總教練", "name": "升任", "uniform_no": "8"}, COACHES[2]]),
])
def test_coach_card_follows_the_list(name, expected):
    assert hm.with_current_head(deepcopy(COACHES), name) == expected


def test_coach_card_shows_the_listed_manager_without_a_snapshot():
    """快照是空的（新球季還沒抓、或該隊漏抓）也要照名單顯示現任總教練；名單也沒有這一隊才整塊不顯示。"""
    assert hm.with_current_head([], "外聘") == [{"pos": "一軍總教練", "name": "外聘", "uniform_no": None}]
    assert hm.with_current_head([], None) == []
