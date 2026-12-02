"""#471 二軍歷年總冠軍：純函式、資料檔結構、即時推導與歸戶（不碰 DB；DB 一律以假 cursor 代替）。

真實樣本：
- ``tests/fixtures/getgamedatas_F_2026_raw.json``：2026 F 官網 getgamedatas 原始回應（#391）。
- ``tests/fixtures/season_close_391_real.json`` 的 ``farm.2011``：2011 F 真實列（含第 3 戰 7:7 和局）。
- 其餘年份的冠軍／比數／封王場黃金值抄自 #471 研究 R3 §2.1（正式站 postseason-summary，
  2026-11-28 讀值；R3 answer.md SHA256 2d7dd331…），⛔ 不得改成由資料檔反推。
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from cpbl import farm_championships as fc
from cpbl import season_close as sc

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RAW_F_2026 = json.loads((FIXTURES / "getgamedatas_F_2026_raw.json").read_text(encoding="utf-8"))
REAL = json.loads((FIXTURES / "season_close_391_real.json").read_text(encoding="utf-8"))
NOW = datetime(2026, 10, 29, 4, 0, tzinfo=UTC)

# R3 §2.1：年 → (冠軍, 對手, 冠軍勝, 冠軍敗, 和, 封王場 game_sno, 封王日)
R3_GOLDEN: dict[int, tuple[str, str, int, int, int, int, str]] = {
    2005: ("ZZZ001", "AJK022", 3, 1, 0, 4, "2005-12-23"),
    2006: ("ZZZ001", "AJK022", 4, 3, 0, 7, "2006-10-01"),
    2007: ("ZZZ001", "AJK022", 4, 1, 0, 5, "2007-10-13"),
    2008: ("AHH022", "AJK022", 4, 3, 0, 7, "2008-09-30"),
    2009: ("AJK022", "ADD022", 4, 0, 0, 4, "2009-09-30"),
    2010: ("ADD022", "AEG022", 4, 3, 0, 7, "2010-09-30"),
    2011: ("AJK022", "AEG022", 4, 2, 1, 7, "2011-10-07"),
    2012: ("ACC022", "ADD022", 4, 1, 0, 5, "2012-09-30"),
    2013: ("AEM022", "AJK022", 4, 2, 0, 6, "2013-10-08"),
    2014: ("ADD022", "ACN022", 3, 2, 0, 5, "2014-10-05"),
    2015: ("AJK022", "ACN022", 3, 1, 0, 4, "2015-09-26"),
    2016: ("ACN022", "AJK022", 3, 2, 0, 5, "2016-09-26"),
    2017: ("ACN022", "AEO022", 3, 1, 0, 4, "2017-09-30"),
    2018: ("ACN022", "AJK022", 3, 1, 0, 4, "2018-09-29"),
    2019: ("ACN022", "AEO022", 3, 0, 0, 3, "2019-10-01"),
    2020: ("AAA011", "ACN022", 3, 1, 0, 4, "2020-10-03"),
    2021: ("ACN022", "AJL022", 3, 2, 0, 5, "2021-11-21"),
    2022: ("AEO022", "ACN022", 3, 1, 0, 4, "2022-10-22"),
    2023: ("AKP011", "AEO022", 3, 0, 0, 3, "2023-10-20"),
    2024: ("AAA022", "ADD022", 3, 2, 0, 2, "2024-10-07"),
    2025: ("AKP022", "AEO022", 3, 2, 0, 5, "2025-10-05"),
    2026: ("AEO022", "AKP022", 3, 0, 0, 3, "2026-10-02"),
}


def _g(sno, day, away, home, a, h, done=True):
    return fc.FinalGame(sno, date.fromisoformat(day), away, home, a, h, done)


def _raw_2026() -> list[fc.FinalGame]:
    entries = json.loads(json.loads(RAW_F_2026["body"])["GameDatas"])
    out = []
    for e in entries:
        day = date.fromisoformat(e["GameDate"][:10])
        a, h = int(e["VisitingScore"]), int(e["HomeScore"])
        out.append(fc.FinalGame(int(e["GameSno"]), day, e["VisitingTeamCode"], e["HomeTeamCode"],
                                a, h, a + h > 0 and day <= NOW.date()))
    return out


# ============================================================ 系列結果（純函式）

def test_series_2011_tie_not_counted_champion_reaches_four():
    games = [fc.FinalGame(sno, date.fromisoformat(d), away, home, a, h, done)
             for sno, d, away, home, a, h, done, _final in REAL["farm"]["2011"]]
    r = fc.series_result(games)
    assert r is not None
    assert (r.champion, r.runner_up, r.wins, r.losses, r.ties) == ("AJK022", "AEG022", 4, 2, 1)
    assert r.final_game_sno == 7 and r.final_game_date == date(2011, 10, 7)


def test_series_2024_final_game_is_last_by_date_not_max_sno():
    games = [_g(1, "2024-10-01", "ADD022", "AAA022", 4, 0), _g(3, "2024-10-04", "AAA022", "ADD022", 2, 3),
             _g(4, "2024-10-05", "AAA022", "ADD022", 5, 4), _g(5, "2024-10-06", "ADD022", "AAA022", 2, 5),
             _g(2, "2024-10-07", "ADD022", "AAA022", 5, 6)]
    r = fc.series_result(games)
    assert (r.champion, r.wins, r.losses, r.final_game_sno) == ("AAA022", 3, 2, 2)
    assert r.final_game_date == date(2024, 10, 7)


def test_series_four_win_year_and_zzz001_champion():
    # 2006：七戰四勝制打滿 7 場（4:3），代訓藍隊 ZZZ001 奪冠
    seq = ["ZZZ001", "AJK022", "ZZZ001", "AJK022", "ZZZ001", "AJK022", "ZZZ001"]
    games = [_g(i + 1, f"2006-09-{20 + i}", "AJK022", "ZZZ001", *((0, 1) if w == "ZZZ001" else (1, 0)))
             for i, w in enumerate(seq)]
    r = fc.series_result(games)
    assert (r.champion, r.runner_up, r.wins, r.losses, r.ties, r.final_game_sno) == ("ZZZ001", "AJK022", 4, 3, 0, 7)


def test_series_undecided_or_malformed_returns_none():
    assert fc.series_result([]) is None
    # 勝場相同：判不出來
    assert fc.series_result([_g(1, "2026-10-01", "A", "B", 1, 0), _g(2, "2026-10-02", "A", "B", 0, 1)]) is None
    # 三隊：不是一組系列
    assert fc.series_result([_g(1, "2026-10-01", "A", "B", 1, 0), _g(2, "2026-10-02", "C", "B", 1, 0)]) is None
    # 未完賽列不計
    r = fc.series_result([_g(1, "2026-10-01", "A", "B", 1, 0), _g(2, "2026-10-02", "A", "B", 0, 0, done=False)])
    assert (r.champion, r.wins, r.losses, r.final_game_sno) == ("A", 1, 0, 1)


def test_box_url_shape():
    assert fc.box_url(2024, 2) == "https://www.cpbl.com.tw/box?year=2024&KindCode=F&gameSno=2"


# ============================================================ 成員推導（純函式）

GAMES_2 = [_g(1, "2027-10-01", "BBB022", "AAA022", 1, 2), _g(2, "2027-10-02", "AAA022", "BBB022", 3, 0)]


def test_members_union_of_champion_side_rows_across_games():
    rows = [  # (game_sno, player_id, visiting_home_type)：'2' 主隊、'1' 客隊
        (1, "P1", "2"), (1, "P2", "2"), (1, "X1", "1"),
        (2, "P1", "1"), (2, "P3", "1"), (2, "X2", "2"),
    ]
    m = fc.members_from_rows("AAA022", GAMES_2, rows)
    assert m == {"status": "listed", "player_ids": ["P1", "P2", "P3"]}


def test_members_pending_when_any_completed_game_has_no_box():
    rows = [(1, "P1", "2"), (1, "X1", "1")]  # 第 2 場沒有任何 box 列
    assert fc.members_from_rows("AAA022", GAMES_2, rows) == {"status": "pending", "player_ids": []}
    # 冠軍方在某場沒有列也算缺（⛔ 不以部分場次湊成員）
    rows = [(1, "P1", "2"), (2, "X2", "2")]
    assert fc.members_from_rows("AAA022", GAMES_2, rows)["status"] == "pending"
    assert fc.members_from_rows("AAA022", [], [])["status"] == "pending"


# ============================================================ 打包資料檔

def test_resource_valid_and_covers_2005_to_2026():
    data = fc.load()
    assert fc.validate(data) == []
    assert [s["year"] for s in data["seasons"]] == list(range(2005, 2027))


def test_resource_matches_r3_golden_table():
    by_year = {s["year"]: s for s in fc.load()["seasons"]}
    for y, (champ, opp, w, losses, t, sno, day) in R3_GOLDEN.items():
        s = by_year[y]
        got = (s["champion_team_code"], s["runner_up_team_code"], s["wins"], s["losses"], s["ties"],
               s["final_game_sno"], s["final_game_date"])
        assert got == (champ, opp, w, losses, t, sno, day), y
        assert s["source_url"] == fc.box_url(y, sno), y


def test_resource_format_unverified_and_members_pending_until_wp3():
    for s in fc.load()["seasons"]:
        assert s["format_official"] is False, s["year"]
        assert s["members"]["status"] in fc.MEMBER_STATUSES
        assert s["source_check"]["status"] in fc.SOURCE_CHECK_STATUSES


# WP3 定版（#471，2026-11-30 補抓隔離暫存庫推導）：逐年冠軍賽出賽成員人數黃金值。
WP3_MEMBER_COUNTS = {2005: 22, 2006: 32, 2007: 23, 2008: 24, 2009: 25, 2010: 27, 2011: 29,
                     2012: 21, 2013: 26, 2014: 27, 2015: 25, 2016: 24, 2017: 31, 2018: 27,
                     2019: 22, 2020: 27, 2021: 36, 2022: 27, 2023: 18, 2024: 33, 2025: 33, 2026: 27}


def test_resource_members_frozen_by_wp3():
    by_year = {s["year"]: s for s in fc.load()["seasons"]}
    assert {y: len(s["members"]["player_ids"]) for y, s in by_year.items()} == WP3_MEMBER_COUNTS
    for y, s in by_year.items():
        m = s["members"]
        assert m["status"] == "listed", y
        assert all(len(pid) == 10 for pid in m["player_ids"]), y
        assert set(m["names"]) <= set(m["player_ids"]), y
        sc = s["source_check"]
        assert sc["status"] == "opened" and sc["checked_at"], y
        assert f"GameSno={s['final_game_sno']}" in sc["evidence"], y


def test_resource_managers_follow_ruling_3():
    by_year = {s["year"]: s for s in fc.load()["seasons"]}
    listed = {y for y, s in by_year.items() if s["manager"]["status"] == "listed"}
    assert listed == set(range(2005, 2027)) - {2007}
    assert by_year[2007]["manager"]["status"] == "pending" and by_year[2007]["manager"]["name"] is None
    assert by_year[2005]["manager"]["name"] == "李來發"
    for y in listed:
        urls = by_year[y]["manager"]["source_urls"]
        assert urls and all(u.startswith("https://twbsball.dils.tku.edu.tw/") for u in urls), y


def test_resource_lanew_display_name_2005_2009_with_source():
    by_year = {s["year"]: s for s in fc.load()["seasons"]}
    for y in range(2005, 2010):
        s = by_year[y]
        side = "champion" if s["champion_team_code"] == "AJK022" else "runner_up"
        assert s[f"{side}_team_name"] == "La New二軍", y
        assert any(n["team_code"] == "AJK022" and n["url"].startswith("https://") for n in s["name_sources"]), y
    assert by_year[2011]["champion_team_name"] == "Lamigo二軍"


def test_validate_rejects_bad_rows():
    data = fc.load()
    bad = copy.deepcopy(data)
    bad["seasons"][0]["format_official"] = True
    assert fc.validate(bad)
    bad = copy.deepcopy(data)
    bad["seasons"][0]["members"] = {"status": "listed", "player_ids": []}
    assert fc.validate(bad)
    bad = copy.deepcopy(data)
    bad["seasons"][0]["manager"] = {"name": "某人", "status": "listed", "source_urls": []}
    assert fc.validate(bad)
    bad = copy.deepcopy(data)
    bad["seasons"][1]["year"] = 2005
    assert fc.validate(bad)


# ============================================================ 2026 對 season_close（驗收 3）

def test_2026_resource_row_equals_season_close_decision_on_official_raw():
    raw = _raw_2026()
    closure = sc.tally_farm_series(2026, [
        sc.FarmGame(2026, g.game_sno, g.game_date, g.away_team_code, g.home_team_code,
                    g.away_score, g.home_score, g.completed, True) for g in raw])
    assert closure.closed and closure.champion_team_code == "AEO022"
    row = next(s for s in fc.load()["seasons"] if s["year"] == 2026)
    assert row["champion_team_code"] == closure.champion_team_code
    assert row["final_game_sno"] == closure.decided_by[2]
    assert row["final_game_date"] == closure.decided_game_date.isoformat()
    r = fc.series_result(raw)
    assert (r.champion, r.final_game_sno) == ("AEO022", closure.decided_by[2])


# ============================================================ 即時推導（驗收 6 程式部分）

class _Cur:
    """假 cursor：依 SQL 片段回固定列；記下每支 SQL 供隔離斷言。"""

    def __init__(self, *, f_years=(), farm_games=None, box_rows=None, players=None, names=None):
        self.f_years = list(f_years)
        self.farm_games = farm_games or {}
        self.box_rows = box_rows or {}
        self.players = players or {}      # id → name
        self.names = names or {}          # (year, code) → name
        self.sqls: list[str] = []
        self._rows: list = []

    def execute(self, sql, params=None):
        self.sqls.append(sql)
        if "SELECT DISTINCT g.year" in sql:
            self._rows = [(y,) for y in self.f_years if y > params["after"]]
        elif "COALESCE" in sql and "official_final" in sql:   # season_close.FARM_GAMES_SQL
            self._rows = self.farm_games.get(params["year"], [])
        elif "batting_gamelog" in sql:
            self._rows = self.box_rows.get(params["year"], [])
        elif "team_name" in sql and "cpbl.games" in sql:
            y = params["year"]
            self._rows = [(c, n) for (yy, c), n in self.names.items() if yy == y]
        elif "WHERE id = %s" in sql:
            self._rows = [(self.players[params[0]],)] if params[0] in self.players else []
        elif "regexp_replace" in sql:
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


def _farm_rows_2027(final=True):
    # season_close.FARM_GAMES_SQL 的欄序：year, sno, date, away, home, a, h, completed, official_final
    return [(2027, 1, date(2027, 10, 1), "BBB022", "AAA022", 1, 2, True, True),
            (2027, 2, date(2027, 10, 2), "AAA022", "BBB022", 3, 0, True, True),
            (2027, 3, date(2027, 10, 3), "BBB022", "AAA022", 0, 5, True, final),
            (2027, 4, date(2027, 10, 4), "AAA022", "BBB022", 0, 0, False, False)]


LIVE_BOX = {2027: [(1, "P1", "2"), (1, "X", "1"), (2, "P2", "1"), (2, "X", "2"), (3, "P1", "2"), (3, "X", "1")]}
NAMES = {(2027, "AAA022"): "甲二軍", (2027, "BBB022"): "乙二軍"}


def test_live_year_shows_champion_and_members_manager_pending():
    cur = _Cur(f_years=[2026, 2027], farm_games={2027: _farm_rows_2027()}, box_rows=LIVE_BOX, names=NAMES)
    out = fc.collect(cur, as_of=date(2027, 10, 5))
    s = next(x for x in out["seasons"] if x["year"] == 2027)
    assert s["origin"] == "live"
    assert (s["champion_team_code"], s["runner_up_team_code"], s["wins"], s["losses"]) == ("AAA022", "BBB022", 3, 0)
    assert s["champion_team_name"] == "甲二軍" and s["runner_up_team_name"] == "乙二軍"
    assert s["final_game_sno"] == 3 and s["source_url"] == fc.box_url(2027, 3)
    assert s["members"] == {"status": "listed", "player_ids": ["P1", "P2"]}
    assert s["manager"]["status"] == "pending" and s["manager"]["name"] is None
    assert s["format_official"] is False
    # 資料檔年份不被即時推導覆蓋，仍為 2005–2026
    assert [x["year"] for x in out["seasons"] if x["origin"] == "resource"] == list(range(2005, 2027))


def test_live_year_without_box_rows_members_pending():
    cur = _Cur(f_years=[2027], farm_games={2027: _farm_rows_2027()}, box_rows={}, names=NAMES)
    s = next(x for x in fc.collect(cur, as_of=date(2027, 10, 5))["seasons"] if x["year"] == 2027)
    assert s["members"]["status"] == "pending"


def test_live_year_not_yet_decided_is_listed_as_undecided_not_shown():
    cur = _Cur(f_years=[2027], farm_games={2027: _farm_rows_2027(final=False)}, box_rows=LIVE_BOX, names=NAMES)
    out = fc.collect(cur, as_of=date(2027, 10, 5))
    assert all(x["year"] != 2027 for x in out["seasons"])
    assert out["undecided_years"] == [2027]


def test_farm_queries_never_touch_first_team_championship_tables():
    cur = _Cur(f_years=[2027], farm_games={2027: _farm_rows_2027()}, box_rows=LIVE_BOX, names=NAMES,
               players={"P1": "甲"})
    fc.collect(cur, as_of=date(2027, 10, 5))
    fc.for_player(cur, "P1", as_of=date(2027, 10, 5))
    fc.for_coach("郭建霖")
    assert cur.sqls and not any("championship" in q for q in cur.sqls)


def test_endpoint_payload_hides_member_ids():
    cur = _Cur(f_years=[2027], farm_games={2027: _farm_rows_2027()}, box_rows=LIVE_BOX, names=NAMES)
    out = fc.public_payload(fc.collect(cur, as_of=date(2027, 10, 5)))
    s = next(x for x in out["seasons"] if x["year"] == 2027)
    assert s["members"] == {"status": "listed", "count": 2}
    assert out["format_note"] == "賽制未經官方核對"
    assert out["seasons"][0]["year"] == 2027  # 新年份在前


# ============================================================ 歸戶（球員頁／教練頁）

def _fixture_data() -> dict:
    data = copy.deepcopy(fc.load())
    for s in data["seasons"]:
        if s["year"] == 2015:
            s["members"] = {"status": "listed", "player_ids": ["P1", "P2"], "names": {"P1": "甲", "P2": "乙"}}
        if s["year"] == 2016:
            s["members"] = {"status": "listed", "player_ids": ["P1"], "names": {"P1": "甲"}}
    return data


@pytest.fixture
def fixture_resource(monkeypatch):
    d = _fixture_data()
    monkeypatch.setattr(fc, "load", lambda: d)
    return d


def test_player_member_years(fixture_resource):
    cur = _Cur(players={"P1": "甲"})
    out = fc.for_player(cur, "P1", as_of=date(2026, 11, 29))
    assert out == {"count": 2, "years": [2015, 2016], "manager_years": []}
    assert fc.for_player(_Cur(players={"P9": "丙"}), "P9", as_of=date(2026, 11, 29)) is None


def test_player_page_counts_manager_years_when_name_unique(fixture_resource):
    # 衝突 5 裁定：比照一軍，名字唯一對到球員的二軍冠軍總教練，其年份計入球員頁
    cur = _Cur(players={"K1": "郭建霖"})
    out = fc.for_player(cur, "K1", as_of=date(2026, 11, 29))
    assert out == {"count": 2, "years": [2011, 2015], "manager_years": [2011, 2015]}
    # 同名兩人：不歸戶
    cur = _Cur(players={"K1": "郭建霖", "K2": "郭　建霖"})
    assert fc.for_player(cur, "K1", as_of=date(2026, 11, 29)) is None


def test_player_member_and_manager_same_year_counted_once(fixture_resource):
    fixture_resource["seasons"][10]["members"] = {"status": "listed", "player_ids": ["K1"], "names": {}}
    assert fixture_resource["seasons"][10]["year"] == 2015
    out = fc.for_player(_Cur(players={"K1": "郭建霖"}), "K1", as_of=date(2026, 11, 29))
    assert out["count"] == 2 and out["years"] == [2011, 2015]


def test_coach_page_counts_by_name_and_skips_pending_2007():
    out = fc.for_coach("郭建霖")
    assert out["count"] == 2 and [i["year"] for i in out["items"]] == [2015, 2011]
    assert all(i["sources"] for i in out["items"])
    assert out["items"][0]["team_code"] == "AJK022"
    assert fc.for_coach("林百亨") is None
    assert fc.for_coach("葉君璋")["items"][0]["team_code"] == "AAA011"
    assert fc.for_coach("無此人") is None


# ============================================================ WP3 定版工具（純函式＋防呆）

def _ps_games_2026() -> list[fc.FinalGame]:
    return [g for g in _raw_2026() if g.completed]


def _games_2025() -> list[fc.FinalGame]:
    # 與資料檔 2025 列一致：AKP022 3:2、封王場 sno 5（客 AEO022、主 AKP022）
    return [_g(i, f"2025-10-0{i}", "AEO022", "AKP022", *s)
            for i, s in zip(range(1, 6), [(0, 1), (1, 0), (0, 1), (1, 0), (1, 5)], strict=True)]


def _two_year_data() -> dict:
    data = copy.deepcopy(fc.load())
    data["seasons"] = [s for s in data["seasons"] if s["year"] in (2025, 2026)]
    return data


def test_apply_members_listed_pending_and_names():
    data = _two_year_data()
    g26 = _ps_games_2026()
    champ_side = {g.game_sno: ("2" if g.home_team_code == "AEO022" else "1") for g in g26}
    box = {2026: [(g.game_sno, "P1", champ_side[g.game_sno], "甲") for g in g26]
           + [(g26[0].game_sno, "X", "1" if champ_side[g26[0].game_sno] == "2" else "2", "敵")]}
    fc.apply_members(data, {2025: _games_2025(), 2026: g26}, box)
    by = {s["year"]: s for s in data["seasons"]}
    assert by[2026]["members"] == {"status": "listed", "player_ids": ["P1"], "names": {"P1": "甲"}}
    assert by[2025]["members"]["status"] == "pending"  # 2025 沒有任何 box 列
    assert fc.validate(data) == []


def _pending_source(data: dict) -> dict:
    for s in data["seasons"]:  # 資料檔定版後已是 opened；測試從未核對狀態起算
        s["source_check"] = {"status": "pending", "checked_at": None, "evidence": None}
    return data


def test_apply_members_marks_source_opened_only_when_final_game_has_box_rows():
    data = _pending_source(_two_year_data())
    g26 = _ps_games_2026()
    final26 = next(s for s in data["seasons"] if s["year"] == 2026)["final_game_sno"]
    box = {2026: [(g.game_sno, "P1", "2" if g.home_team_code == "AEO022" else "1", "甲") for g in g26],
           2025: [(1, "Q1", "2", "乙")]}  # 2025 封王場 sno 5 沒有 box 列
    fetched = {(2026, final26): "2026-11-30T04:50:17+08:00", (2025, 5): "2026-11-30T04:53:00+08:00"}
    fc.apply_members(data, {2025: _games_2025(), 2026: g26}, box, fetched=fetched)
    by = {s["year"]: s for s in data["seasons"]}
    sc = by[2026]["source_check"]
    assert sc["status"] == "opened" and sc["checked_at"] == "2026-11-30T04:50:17+08:00"
    assert f"GameSno={final26}" in sc["evidence"]
    assert by[2025]["source_check"]["status"] == "pending"  # 封王場無 box 列 ⇒ 不標已開啟
    assert fc.validate(data) == []


def test_apply_members_without_fetch_record_keeps_source_pending():
    data = _pending_source(_two_year_data())
    g26 = _ps_games_2026()
    box = {2026: [(g.game_sno, "P1", "2" if g.home_team_code == "AEO022" else "1", "甲") for g in g26]}
    fc.apply_members(data, {2025: _games_2025(), 2026: g26}, box)  # 沒有抓取紀錄
    assert all(s["source_check"]["status"] == "pending" for s in data["seasons"])


def test_apply_members_stops_when_games_disagree_with_resource():
    data = _two_year_data()
    # 只對調比分（隊伍不動）⇒ 勝方翻成 AKP022，與資料檔 2026 冠軍 AEO022 不一致
    flipped = [fc.FinalGame(g.game_sno, g.game_date, g.away_team_code, g.home_team_code,
                            g.home_score, g.away_score, g.completed) for g in _ps_games_2026()]
    with pytest.raises(ValueError, match="2025"):
        fc.apply_members(data, {2025: [], 2026: _ps_games_2026()}, {})
    with pytest.raises(ValueError, match="2026"):
        fc.apply_members(data, {2025: _games_2025(), 2026: flipped}, {})



# ============================================================ 審核第 1 輪修正（#471 exec-r2）

import contextlib  # noqa: E402

import psycopg  # noqa: E402


class _TxCur:
    """模擬 PostgreSQL 交易語意的假 cursor：一支 SQL 出錯後整個交易中止，後續查詢一律
    ``InFailedSqlTransaction``，直到外層 savepoint 回滾（``_TxConn.transaction``）。"""

    def __init__(self, conn, *, fail_on=(), rows=None):
        self.conn = conn
        self.fail_on = tuple(fail_on)
        self.rows_for = rows or {}
        self.sqls: list[str] = []
        self._rows: list = []
        self.description: list = []

    def execute(self, sql, params=None):
        self.sqls.append(sql)
        if self.conn.aborted:
            raise psycopg.errors.InFailedSqlTransaction("current transaction is aborted")
        if any(f in sql for f in self.fail_on):
            self.conn.aborted = True
            raise psycopg.errors.UndefinedTable("模擬二軍讀取故障")
        self._rows = next((list(v(params) if callable(v) else v) for k, v in self.rows_for.items() if k in sql), [])
        return self

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _TxConn:
    def __init__(self, **kw):
        self.aborted = False
        self.savepoints = 0
        self.cur = _TxCur(self, **kw)

    def cursor(self):
        return self.cur

    def execute(self, sql, params=None):
        return self.cur.execute(sql, params)

    @contextlib.contextmanager
    def transaction(self):
        self.savepoints += 1
        before = self.aborted
        try:
            yield self
        except BaseException:
            self.aborted = before  # ROLLBACK TO SAVEPOINT：交易回到 savepoint 前的狀態
            raise


def _patch_conn(monkeypatch, module, conn):
    @contextlib.contextmanager
    def fake():
        yield conn
    monkeypatch.setattr(module, "conn", fake)


# ---- finding 1：二軍讀取故障不得讓既有球員／教練 API 失敗

def test_player_career_survives_farm_query_failure(monkeypatch):
    from cpbl.api.routers import players

    c = _TxConn(fail_on=("g.year > %(after)s",), rows={"championship_members": [(2019,)]})
    _patch_conn(monkeypatch, players, c)
    out = players.player_career.uncached("P1")
    assert out["championships"] == {"count": 1, "years": [2019]}  # 既有一軍欄位照常
    assert out["farm_championships"] is None


def test_player_career_survives_missing_resource(monkeypatch):
    from cpbl.api.routers import players

    def boom():
        raise FileNotFoundError("farm_championships.json")
    monkeypatch.setattr(fc, "load", boom)
    _patch_conn(monkeypatch, players, _TxConn(rows={"championship_members": [(2019,)]}))
    out = players.player_career.uncached("P1")
    assert out["championships"] == {"count": 1, "years": [2019]}
    assert out["farm_championships"] is None


def test_farm_failure_is_isolated_in_savepoint_so_later_queries_still_run():
    c = _TxConn(fail_on=("g.year > %(after)s",))
    assert fc.player_field(c, "P1") is None
    assert c.savepoints == 1
    c.execute("SELECT 1")  # 同一連線後續查詢不得因二軍故障而 InFailedSqlTransaction


def test_coach_profile_survives_missing_resource(monkeypatch):
    from cpbl.api.routers import people

    def boom():
        raise FileNotFoundError("farm_championships.json")
    monkeypatch.setattr(fc, "load", boom)
    _patch_conn(monkeypatch, people, _TxConn(rows={"FROM cpbl.players WHERE name": [("K1",)]}))
    out = people.coach_profile("郭建霖")
    assert out["name"] == "郭建霖" and out["player_id"] == "K1"
    assert out["farm_championships"] is None


def test_coach_profile_farm_section_reads_no_database(monkeypatch):
    # 教練歸戶只看資料檔 listed 總教練；即時推導年份的總教練恆為待確認，故不需查正式庫。
    from cpbl.api.routers import people

    c = _TxConn(fail_on=("g.year > %(after)s", "official_final", "batting_gamelog"))
    _patch_conn(monkeypatch, people, c)
    out = people.coach_profile("郭建霖")
    assert out["farm_championships"]["count"] == 2
    assert not c.aborted


# ---- finding 3：members 只接受標記為 #471 隔離暫存庫的資料庫，且經 cpbl.db.conn()

class _MarkerConn(_TxConn):
    def __init__(self, marker):
        super().__init__(rows={"shobj_description": [(marker,)]})


def test_members_cli_refuses_database_without_scratch_marker(monkeypatch):
    import cpbl.db

    c = _MarkerConn(None)  # 共享本機庫：沒有暫存庫標記（不論 DSN 怎麼寫）
    _patch_conn(monkeypatch, cpbl.db, c)
    with pytest.raises(ValueError, match="隔離暫存庫"):
        fc.cmd_members(_two_year_data(), FIXTURES)
    assert not any("batting_gamelog" in q for q in c.cur.sqls)  # 沒讀任何 box 列就停


def test_members_cli_reads_marked_scratch_read_only_via_db_conn(monkeypatch, tmp_path):
    import cpbl.db

    c = _MarkerConn(fc.SCRATCH_MARKER)
    _patch_conn(monkeypatch, cpbl.db, c)
    data = _two_year_data()
    for y, games in ((2025, _games_2025()), (2026, _ps_games_2026())):
        (tmp_path / f"ps_{y}.json").write_text(json.dumps(_ps_payload(y, games)), encoding="utf-8")
    fc.cmd_members(data, tmp_path)
    assert c.cur.sqls[0] == "SET TRANSACTION READ ONLY"
    assert "shobj_description" in c.cur.sqls[1]


def _ps_payload(year, games, names=None):
    teams = sorted({t for g in games for t in (g.away_team_code, g.home_team_code)})
    names = names or {t: t for t in teams}
    return {"season": year, "series": [{
        "kind_code": "F", "team1_code": teams[0], "team1_name": names[teams[0]],
        "team2_code": teams[1], "team2_name": names[teams[1]],
        "games": [{"game_sno": g.game_sno, "date": g.game_date.isoformat(), "away_code": g.away_team_code,
                   "home_code": g.home_team_code, "away_score": g.away_score, "home_score": g.home_score}
                  for g in games]}]}


# ---- finding 4：WP3 對冠軍、對手、比數與資料檔（＝R3 表）任一不一致即停

def test_apply_members_stops_when_runner_up_differs():
    data = _two_year_data()
    other = [fc.FinalGame(g.game_sno, g.game_date,
                          "ZZZ999" if g.away_team_code == "AKP022" else g.away_team_code,
                          "ZZZ999" if g.home_team_code == "AKP022" else g.home_team_code,
                          g.away_score, g.home_score, g.completed) for g in _ps_games_2026()]
    with pytest.raises(ValueError, match="2026"):
        fc.apply_members(data, {2025: _games_2025(), 2026: other}, {})


def test_apply_members_stops_when_series_score_differs():
    data = _two_year_data()
    g = _ps_games_2026()
    # 3–0 改成 2–1：第一場改判對手勝，勝方與封王場不變
    first = g[0]
    champ_home = first.home_team_code == "AEO022"
    a, h = (9, 0) if champ_home else (0, 9)
    changed = [fc.FinalGame(first.game_sno, first.game_date, first.away_team_code, first.home_team_code,
                            a, h, True)] + g[1:]
    r = fc.series_result(changed)
    assert (r.champion, r.wins, r.losses, r.final_game_sno) == ("AEO022", 2, 1, 3)
    with pytest.raises(ValueError, match="2026"):
        fc.apply_members(data, {2025: _games_2025(), 2026: changed}, {})


def test_apply_members_accepts_r3_raw_for_all_22_years_when_available():
    raw = Path.home() / ".wf-evidence/cpbl-analytics/471/research-history/work/raw/prod"
    if not raw.is_dir():
        pytest.skip("R3 原文只在開發機證據目錄")
    data = copy.deepcopy(fc.load())
    games = {int(p.stem[3:]): fc._ps_games(json.loads(p.read_text(encoding="utf-8")))
             for p in raw.glob("ps_*.json")}
    fc.apply_members(data, games, {})  # 不得因較嚴格的比對而停在已定版的 22 年


# ---- finding 6：opened 證據只屬於本次推導確認的封王場

def test_apply_members_drops_stale_opened_when_this_run_cannot_confirm():
    data = _two_year_data()
    by = {s["year"]: s for s in data["seasons"]}
    assert by[2026]["source_check"]["status"] == "opened"  # 資料檔定版值
    fc.apply_members(data, {2025: _games_2025(), 2026: _ps_games_2026()}, {}, fetched={})
    assert by[2026]["source_check"] == {"status": "pending", "checked_at": None, "evidence": None}


def test_series_change_of_final_game_resets_source_check(tmp_path):
    data = _two_year_data()
    s25 = next(s for s in data["seasons"] if s["year"] == 2025)
    assert s25["source_check"]["status"] == "opened" and s25["final_game_sno"] == 5
    # 更正：2025 系列只有 4 場、第 4 場封王（封王場改動）
    games = [_g(i, f"2025-10-0{i}", "AEO022", "AKP022", *sc_)
             for i, sc_ in zip(range(1, 5), [(0, 1), (1, 0), (0, 1), (0, 1)], strict=True)]
    (tmp_path / "ps_2025.json").write_text(json.dumps(_ps_payload(2025, games)), encoding="utf-8")
    fc.cmd_series(data, tmp_path)
    assert s25["final_game_sno"] == 4
    assert s25["source_check"] == {"status": "pending", "checked_at": None, "evidence": None}


# ---- finding 5：2020 味全／2023 台鋼的二軍冠軍不進一軍輸出（規劃 §9）

_SEED_052 = Path(__file__).resolve().parents[1] / "migrations" / "052_championships.sql"


def _first_team_seed() -> dict[int, tuple[str, str]]:
    import re
    rows = re.findall(r"\((\d{4}), '([^']+)', (?:'[^']+'|NULL)\s*,\s*'([^']+)'",
                      _SEED_052.read_text(encoding="utf-8"))
    return {int(y): (champ, franchise) for y, champ, franchise in rows}


def test_first_team_franchise_titles_exclude_farm_2020_and_2023(monkeypatch):
    from cpbl.api.routers import teams

    farm = {s["year"]: s["champion_team_code"] for s in fc.load()["seasons"]}
    assert (farm[2020], farm[2023]) == ("AAA011", "AKP011")  # 前提：資料檔確有這兩年的一軍隊碼二軍冠軍
    seed = _first_team_seed()
    assert seed[2020][0] == "ADD011" and seed[2023][0] == "AAA011"

    def champ_years(params):
        return [(y,) for y, (_c, fr) in sorted(seed.items()) if fr == params[0]]
    for code, farm_year in (("AAA011", 2020), ("AKP011", 2023)):
        _patch_conn(monkeypatch, teams, _TxConn(rows={"FROM cpbl.championships": champ_years}))
        out = teams.team_eras.uncached(code)
        expected = [y for y, (_c, fr) in sorted(seed.items()) if fr == code]
        assert out["championships"] == expected and out["championship_count"] == len(expected)
        assert farm_year not in out["championships"]


def test_player_first_team_championships_exclude_farm_2020_and_2023(monkeypatch):
    from cpbl.api.routers import players

    s = {x["year"]: x for x in fc.load()["seasons"]}
    wc, tsg = s[2020]["members"]["player_ids"][0], s[2023]["members"]["player_ids"][-1]
    # wc：2020 二軍冠軍成員；一軍冠軍成員表只有 2023（味全一軍）⇒ 一軍只算 2023
    first = {wc: [(2023,)], tsg: []}
    for pid, farm_year in ((wc, 2020), (tsg, 2023)):
        _patch_conn(monkeypatch, players, _TxConn(rows={"championship_members": first[pid]}))
        out = players.player_career.uncached(pid)
        first_years = [y for (y,) in first[pid]]
        if first_years:
            # 一軍年份與次數兩個公開欄位都要釘住（Hero 直接讀 count，審核第 2 輪 finding 5）
            assert out["championships"] == {"count": len(first_years), "years": first_years}
        else:
            assert out["championships"] is None  # 只有二軍冠軍 ⇒ 一軍欄位不存在，次數不被二軍撐出來
        assert farm_year in out["farm_championships"]["years"]
        assert out["farm_championships"]["count"] == len(out["farm_championships"]["years"])
