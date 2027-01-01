"""#521：沒有投球列的一段，要有打擊結果敘述才算打席；寫分項前逐場逐人和官方單場打席核對。

- 真實樣本 ``tests/fixtures/zero_pitch_521.json``：正式站 ``/live`` 回應縮減（有投球的段只留最後一球，
  零投球段全留，官方單場打席逐人保留）。含 #58 研究的全部 10 個判準例外，與 2 場來源本身和官方差一席的場次。
- 寫表部分需要 ``CPBL_ISOLATED_TEST_DSN``（隔離 PostgreSQL），球員與數字為假值。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date, timedelta
from itertools import product
from pathlib import Path
from types import SimpleNamespace

import pytest

from cpbl import db
from cpbl.ingest import splits_calc
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行

SAMPLE = json.loads((Path(__file__).parent / "fixtures" / "zero_pitch_521.json").read_text(encoding="utf-8"))
SNO = 7

# 每場補回的打席：(事件號, 結果)。沒列到的零投球段都要排除。
RESCUED = {
    # #58 的 10 個例外：前 9 場是「投手牽制」掛在被換下的打者名下，最後一場漏收「教練暫停＋故意四壞」同列
    "2019-A-68": [], "2020-D-80": [], "2021-A-153": [], "2021-A-78": [], "2021-D-21": [], "2022-D-85": [],
    "2024-A-204": [], "2024-A-214": [], "2026-A-12": [],
    "2023-A-99": [("1010010000", "故四"), ("1120006000", "故四")],
    # 不是故意四壞的真打席，以及同一段夾著教練暫停、換人的
    "2019-A-83": [("0920002000", "一安")],
    "2025-A-151": [("0420022000", "雙殺"), ("0810026000", "故四")],
    "2025-A-240": [("0910014000", "故四")],
}
SOURCE_DIFFERS = {"2018-A-116": ("0000003551", 1), "2021-A-38": ("0000006501", -1)}


def _calc(monkeypatch, rows, *, day=date(2026, 7, 5)):
    """calc_t2 讀到的逐打席就是 ``rows``；其餘查詢給最小內容。"""
    order = ("inning_seq", "visiting_home_type", "main_event_no", "hitter_acnt", "pitcher_acnt", "batting_order", "out_cnt",
             "first_base", "second_base", "third_base", "batting_action_name", "is_strike", "is_ball", "visiting_score",
             "home_score", "is_change_player", "content")
    assert order == tuple(SAMPLE["columns"])

    def execute(sql, _params=None):
        data = []
        if "FROM cpbl.games" in sql:
            data = [(SNO, day, "大巨蛋")]
        elif "game_livelog" in sql:
            data = [(SNO, *row) for row in rows]
        return SimpleNamespace(fetchall=lambda: data)

    @contextmanager
    def fake():
        yield SimpleNamespace(execute=execute)

    monkeypatch.setattr(splits_calc, "conn", fake)
    monkeypatch.setattr(splits_calc, "_load_bio", dict)
    monkeypatch.setattr(splits_calc, "merge_plan", lambda *_: (frozenset(), {}))
    return splits_calc.calc_t2(2026, "A", None, None)


def _seats(table, group):
    found = Counter()
    for (acnt, grp, _), counts in table.items():
        if grp == group:
            found[acnt] += counts["plate_appearances"]
    return +found


def _rescued(diag):
    return [(item["event"], item["outcome"]) for item in diag["zero_pitch_pa"]]


# ── 判準：真實樣本 ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", RESCUED)
def test_real_games_match_the_official_box_player_by_player(monkeypatch, name):
    game = SAMPLE["games"][name]
    bat, _pit, _gofo, diag = _calc(monkeypatch, game["rows"])
    assert _rescued(diag) == RESCUED[name]
    official = +Counter(game["plate_appearances"])
    assert _seats(bat, "4") == official
    assert +Counter({acnt: n for (_, acnt), n in diag["pa_by_batter"].items()}) == official


@pytest.mark.parametrize("name", SOURCE_DIFFERS)
def test_games_whose_source_differs_stay_visible(monkeypatch, name):
    """來源本身和官方差一席：不補、不藏，差在哪一位看得出來。"""
    game = SAMPLE["games"][name]
    _bat, _pit, _gofo, diag = _calc(monkeypatch, game["rows"])
    mine = Counter({acnt: n for (_, acnt), n in diag["pa_by_batter"].items()})
    official = Counter(game["plate_appearances"])
    acnt, extra = SOURCE_DIFFERS[name]
    assert {who: mine[who] - official[who] for who in mine | official if mine[who] != official[who]} == {acnt: extra}


def test_a_rescued_seat_moves_the_batting_order_on(monkeypatch):
    """獨立於官方打席數的佐證：先發打者整場只會在同一個棒次。"""
    game = SAMPLE["games"]["2025-A-151"]
    bat, *_ = _calc(monkeypatch, game["rows"])
    slots = defaultdict(set)
    for acnt, group, item in bat:
        if group == "10":
            slots[acnt].add(item)
    assert {acnt for acnt, items in slots.items() if len(items) > 1} == set()


# ── 補回的打席取哪一列 ────────────────────────────────────────────────────────

def _row(event, hitter, *, inning=1, half="2", pitcher="P1", order=1, outs=0, bases=(None, None, None), action="", strike=False,
         ball=False, score=(0, 0), change=False, content=""):
    return [inning, half, event, hitter, pitcher, order, outs, *bases, action, strike, ball, *score, change, content]


def _pitched(event, hitter, action="一安", **kw):
    return _row(event, hitter, action=action, strike=True, **kw)


def test_the_result_row_decides_the_situation(monkeypatch):
    """換人與教練暫停那幾列的出局、壘包、投手還停在前一刻；比分取結果列的前一列。"""
    rows = [
        _pitched("001", "H1", score=(0, 0)),
        _row("002", "H2", pitcher="P1", outs=0, action="故四", score=(0, 1), change=True, content="更換投手：甲=>乙。"),
        _row("003", "H2", pitcher="P1", outs=0, action="故四", score=(3, 1), content="教練暫停"),
        _row("004", "H2", pitcher="P2", outs=1, bases=(None, "1", None), action="故四", score=(3, 4), content="故意四壞球上壘。1分打點。"),
        _row("005", "H2", pitcher="P3", outs=2, action="故四", score=(9, 9), content="投手牽制二壘跑者"),
        _pitched("006", "H3", order=3, score=(9, 9)),
    ]
    bat, pit, _gofo, diag = _calc(monkeypatch, rows)
    assert diag["zero_pitch_pa"] == [{"sno": SNO, "event": "004", "outcome": "故四", "hitter": "H2", "pitcher": "P2", "outs": 1}]
    mine = {(group, item): counts for (acnt, group, item), counts in bat.items() if acnt == "H2"}
    assert set(mine) == {("4", "跑者二壘"), ("5", "一出局"), ("6", "第一局"), ("7", "比分落後"), ("10", "第二棒")}
    assert all((c["plate_appearances"], c["bb"], c["ibb"], c["rbi"]) == (1, 1, 1, 1) for c in mine.values())
    theirs = {(group, item): counts for (acnt, group, item), counts in pit.items() if acnt == "P2"}
    assert set(theirs) == {("5", "跑者二壘"), ("6", "一出局"), ("7", "第一局"), ("8", "比分領先")}
    assert all((c["plate_appearances"], c["ibb"], c["pitch_cnt"], c["strikes"], c["balls"]) == (1, 1, 0, 0, 0) for c in theirs.values())
    assert ("H3", "10", "第三棒") in bat


def test_an_unknown_sentence_or_an_announcement_is_not_a_seat(monkeypatch):
    rows = [
        _row("001", "H1", action="故四", change=True, content="更換代打：甲=>乙。故意四壞球上壘。"),     # 換人列上的敘述不是這一段自己的結果
        _row("002", "H2", action="三振", content="沒看過的句子"),
        _row("003", "H3", action="", content="突破僵局上二壘。"),
        _pitched("004", "H4"),
    ]
    bat, _pit, _gofo, diag = _calc(monkeypatch, rows)
    assert diag["zero_pitch_pa"] == [] and diag["skipped_no_pitch"] == Counter({"故四": 1, "三振": 1}) and diag["skipped_no_outcome"] == 1
    assert ("H4", "10", "第一棒") in bat and {acnt for acnt, *_ in bat} == {"H4"}


def test_a_game_moved_to_the_future_is_not_counted(monkeypatch):
    rows = [_row("001", "H1", action="故四", outs=None, content="故意四壞球上壘。")]
    bat, _pit, _gofo, diag = _calc(monkeypatch, rows, day=date.today() + timedelta(days=3))
    assert (bat, diag["zero_pitch_pa"], diag["pa_by_batter"]) == ({}, [], Counter())


# ── 寫表前的核對（真的寫表）────────────────────────────────────────────────────

TABLES = ("batting_splits", "pitching_splits", "batting_vs_team", "pitching_vs_team")
PLAYED = {1: date(2026, 7, 5), 2: date(2026, 8, 2)}


def _insert(c, table, **row):
    c.execute(f"INSERT INTO cpbl.{table} ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))


def _seed(kinds=("A",)):
    """每個賽別兩場各四個打席：H1 安打、H2 零投球故意四壞、H3 與 H4 三振；官方單場打席完全相符。"""
    with db.conn() as c:
        for player in ("H1", "H2", "H3", "H4", "P1"):
            _insert(c, "players", id=player, name=player, bats="右打", throws="右投", country="中華民國")
        for kind, (sno, day) in product(kinds, PLAYED.items()):
            _insert(c, "games", year=2026, kind_code=kind, game_season_code="1", game_sno=sno, game_date=day, venue="大巨蛋",
                    home_team_code="H", home_team_name="主隊", away_team_code="V", away_team_name="客隊", home_score=1, away_score=2)
            for at, (hitter, action, content) in enumerate(
                    (("H1", "一安", "擊出安打"), ("H2", "故四", "故意四壞球上壘。"), ("H3", "三振", "三振"), ("H4", "三振", "三振")), 1):
                pitch = action != "故四"
                _insert(c, "game_livelog", year=2026, kind_code=kind, game_sno=sno, main_event_no=f"1{at:03d}", inning_seq=1,
                        visiting_home_type="2", hitter_acnt=hitter, pitcher_acnt="P1", batting_order=at, out_cnt=max(0, at - 3),
                        batting_action_name=action, action_name=action, is_strike=pitch, is_ball=False, is_change_player=False,
                        visiting_score=0, home_score=0, ball_cnt=0, strike_cnt=int(pitch), pitch_cnt=at, content=content)
                _insert(c, "batting_gamelog", year=2026, kind_code=kind, game_sno=sno, hitter_acnt=hitter, visiting_home_type="2",
                        plate_appearances=1, at_bats=int(pitch), hits=int(at == 1), singles=int(at == 1), total_bases=int(at == 1),
                        home_runs=0, bb=int(not pitch), ibb=int(not pitch), so=int(at > 2))
            _insert(c, "pitching_gamelog", year=2026, kind_code=kind, game_sno=sno, pitcher_acnt="P1", visiting_home_type="1",
                    role_type="先發", inning_pitched_cnt=1, inning_pitched_div3=0, plate_appearances=4, earned_runs=0, so=2, bb=1, ibb=1)


def _do(statement, *params):
    with db.conn() as c:
        c.execute(statement, params)


def _written():
    with db.conn() as c:
        return {table: c.execute(f"SELECT to_jsonb(t) FROM cpbl.{table} t ORDER BY to_jsonb(t)::text").fetchall() for table in TABLES}


@pytest.fixture
def season(isolated_db):  # noqa: F811
    _seed()
    splits_calc.build_splits(2026, ("A",))


def _group(table, acnt, group):
    with db.conn() as c:
        return dict(c.execute(f"SELECT item_name, plate_appearances FROM cpbl.{table} WHERE (acnt, item_group_code) = (%s, %s)",
                              (acnt, group)).fetchall())


def test_a_rescued_walk_reaches_both_sides(season):
    assert _group("batting_splits", "H2", "3") == {"VS. 右投": 2, "VS. 本土投手": 2, "VS. 先發": 2}
    assert _group("batting_splits", "H2", "10") == {"第二棒": 2} and _group("batting_splits", "H3", "10") == {"第三棒": 2}
    assert _group("pitching_splits", "P1", "3") == {"VS. 右打": 8, "VS. 本土打者": 8}


BOX = "UPDATE cpbl.batting_gamelog SET plate_appearances = %s WHERE (game_sno, hitter_acnt) = (%s, %s)"


@pytest.mark.parametrize(("break_it", "named"), [
    (lambda: _do(BOX, 2, 1, "H3"), ["場次 1 打者 H3 官方 2 自算 1"]),
    (lambda: _do(BOX, 0, 2, "H2"), ["場次 2 打者 H2 官方 0 自算 1"]),
    (lambda: _do("DELETE FROM cpbl.batting_gamelog WHERE (game_sno, hitter_acnt) = (1, 'H4')"), ["場次 1 打者 H4 官方 沒有這位打者 自算 1"]),
    (lambda: _do(BOX, None, 1, "H1"), ["場次 1 打者 H1 官方 空值 自算 1"]),
    (lambda: _do("DELETE FROM cpbl.game_livelog WHERE (game_sno, hitter_acnt) = (2, 'H3')"), ["場次 2 打者 H3 官方 1 自算 0"]),
    # 一多一少、跨場次互抵：合計相同，仍要指出是誰、在哪一場
    (lambda: (_do(BOX, 2, 1, "H3"), _do(BOX, 0, 1, "H4")), ["場次 1 打者 H3 官方 2 自算 1", "場次 1 打者 H4 官方 0 自算 1"]),
    (lambda: (_do(BOX, 2, 1, "H3"), _do(BOX, 0, 2, "H3")), ["場次 1 打者 H3 官方 2 自算 1", "場次 2 打者 H3 官方 0 自算 1"]),
], ids=["one-short", "one-extra", "no-official-row", "official-null", "plays-missing", "offset-in-game", "offset-across-games"])
def test_any_difference_from_the_official_box_stops_before_writing(season, break_it, named):
    before = _written()
    break_it()
    with pytest.raises(ValueError, match="2026 A") as caught:
        splits_calc.build_splits(2026, ("A",))
    assert all(line in str(caught.value) for line in named) and f"共 {len(named)} 筆" in str(caught.value)
    assert _written() == before


@pytest.mark.parametrize(("column", "value"), [("out_cnt", None), ("out_cnt", 3), ("pitcher_acnt", None), ("pitcher_acnt", "")])
def test_a_rescued_seat_without_its_situation_stops_before_writing(season, column, value):
    before = _written()
    _do(f"UPDATE cpbl.game_livelog SET {column} = %s WHERE (game_sno, hitter_acnt) = (2, 'H2')", value)
    with pytest.raises(ValueError, match="場次 2 事件 1002 打者 H2"):
        splits_calc.build_splits(2026, ("A",))
    assert _written() == before


def test_rows_that_mean_no_seat_are_not_a_difference(season):
    """官方列了代跑、守備替補（打席 0 或空值）而我方沒有他的打席；延到未來的場次兩邊都不算。"""
    with db.conn() as c:
        for hitter, seats in (("R1", 0), ("R2", None)):
            _insert(c, "batting_gamelog", year=2026, kind_code="A", game_sno=1, hitter_acnt=hitter, visiting_home_type="2",
                    plate_appearances=seats)
    _do("UPDATE cpbl.games SET game_date = %s WHERE game_sno = 2", date.today() + timedelta(days=30))
    _do(BOX, 9, 2, "H1")
    splits_calc.build_splits(2026, ("A",))
    assert _group("batting_splits", "H2", "10") == {"第二棒": 1}


def test_a_long_list_is_cut_but_the_total_is_kept(season):
    with db.conn() as c:
        for at in range(25):
            _insert(c, "batting_gamelog", year=2026, kind_code="A", game_sno=1, hitter_acnt=f"X{at:02d}", visiting_home_type="2",
                    plate_appearances=1)
    with pytest.raises(ValueError, match="共 25 筆") as caught:
        splits_calc.build_splits(2026, ("A",))
    assert str(caught.value).count("場次 ") == 20
