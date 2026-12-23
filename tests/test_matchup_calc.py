"""投打對戰自算（#478）：打席歸屬、三條對戰專屬規則、每組合計、單場核對。無 DB。

夾具是 13 個真實半局去識別化後的逐打席：代號、姓名、場次、比分都換過，文字只留計算會讀的標記。
夾具的 ``game_sno`` 是案例編號，對應 ``cases``。
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from cpbl.ingest import matchup_store, splits_calc, splits_pa_merge
from cpbl.ingest.matchup_calc import (
    COUNT_FIELDS,
    box_mismatches,
    pair_rows,
    plate_appearances,
)

_RAW = json.loads(
    (Path(__file__).parent / "fixtures" / "matchups_livelog_478.json").read_text(encoding="utf-8"))
ROWS = [dict(zip(_RAW["columns"], r, strict=True)) for r in _RAW["rows"]]
CASE = {name: n for n, name in enumerate(_RAW["cases"], 1)}


def _case(name: str) -> list[dict]:
    return [dict(r) for r in ROWS if r["game_sno"] == CASE[name]]


def _brief(rows: list[dict]) -> list[tuple[str, str, str]]:
    return [(p.hitter_acnt, p.pitcher_acnt, p.outcome) for p in plate_appearances(rows)[0]]


def _nonzero(pa) -> dict[str, int]:
    return {k: v for k, v in pa.counts.items() if v}


# ── 對戰專屬規則 ──────────────────────────────────────────────────────────────
def test_intentional_walk_without_a_pitch_counts_as_a_plate_appearance() -> None:
    pas, _ = plate_appearances(_case("零投球故意四壞"))
    assert [(p.hitter_acnt, p.outcome) for p in pas] == [
        ("H003", "故四"), ("H004", "犧短"), ("H005", "故四"), ("H006", "二滾")]
    assert _nonzero(pas[0]) == {"plate_appearances": 1, "bb": 1, "ibb": 1}
    assert pas[0].pitcher_acnt == "P002"


def test_announcement_rows_that_only_carry_the_next_result_are_not_plate_appearances() -> None:
    # H046 只有換人公告列，結果詞是代打者的；公告列上的「故四」也一樣不算
    assert _brief(_case("換人公告列")) == [
        ("H048", "P047", "界飛"), ("H049", "P047", "界飛"), ("H050", "P047", "右飛")]
    rows = _case("零投球故意四壞")
    announced = [{**r, "is_change_player": True} if r["hitter_acnt"] == "H003" else r for r in rows]
    assert "H003" not in {h for h, _, _ in _brief(announced)}


def test_walk_after_a_mid_batter_pitching_change_goes_to_the_pitcher_who_fell_behind() -> None:
    # 3-0 換投後四壞：記前任投手（9.16(h)(1)）
    walk = [p for p in _brief(_case("四壞，優勢球數接手")) if p[0] == "H010"]
    assert walk == [("H010", "P008", "四壞")]


def test_walk_after_a_change_at_an_even_count_goes_to_the_reliever() -> None:
    # 1-0 換投後四壞：記後援投手
    walk = [p for p in _brief(_case("四壞，非優勢球數接手")) if p[0] == "H021"]
    assert walk == [("H021", "P022", "四壞")]


def test_other_results_after_a_pitching_change_go_to_the_last_pitcher() -> None:
    assert _brief(_case("打席中換投後安打"))[0] == ("H056", "P058", "二安")


@pytest.mark.parametrize(("case", "hitter", "expected"), [
    ("犧牲觸擊", "H037", {"plate_appearances": 1, "sac_hit": 1}),
    ("犧牲觸擊失誤與故意四壞", "H054", {"plate_appearances": 1, "sac_hit": 1}),
])
def test_sacrifice_bunt_is_not_a_ground_out(case: str, hitter: str, expected: dict) -> None:
    pas = {p.hitter_acnt: p for p in plate_appearances(_case(case))[0]}
    assert _nonzero(pas[hitter]) == expected


# ── 共用切界與歸屬 ────────────────────────────────────────────────────────────
def test_strikeout_completed_by_a_pinch_hitter_is_one_plate_appearance_of_the_original_hitter() -> None:
    assert _brief(_case("代打接替後三振")) == [
        ("H025", "P027", "三振"), ("H028", "P027", "三振"), ("H030", "P027", "三振")]
    assert [h for h, _, _ in _brief(_case("代打接替後三振之二"))] == ["H065", "H038", "H068"]


def test_walk_completed_by_a_pinch_hitter_belongs_to_the_pinch_hitter() -> None:
    assert [h for h, _, _ in _brief(_case("代打接替後四壞"))] == ["H031", "H019", "H033", "H034"]


def test_other_outcomes() -> None:
    interference = {p.hitter_acnt: p for p in plate_appearances(_case("妨礙打擊"))[0]}["H042"]
    assert _nonzero(interference) == {"plate_appearances": 1}
    fly = {p.hitter_acnt: p for p in plate_appearances(_case("犧牲飛球"))[0]}["H064"]
    assert _nonzero(fly) == {"plate_appearances": 1, "rbi": 1, "sac_fly": 1, "fly_out": 1}
    # 突破僵局的跑者沒有結果詞，比賽結束時的打席也沒有結果詞，都不算
    assert _brief(_case("未完成打席")) == [("H043", "P045", "全打")]
    assert "H055" not in {h for h, _, _ in _brief(_case("犧牲觸擊失誤與故意四壞"))}


def test_unknown_outcome_is_reported_and_not_counted() -> None:
    rows = [{**r, "batting_action_name": "沒看過"} if r["hitter_acnt"] == "H037" else r
            for r in _case("犧牲觸擊")]
    pas, unknown = plate_appearances(rows)
    assert unknown == Counter({"沒看過": 1})
    assert "H037" not in {p.hitter_acnt for p in pas}


def test_events_follow_numeric_order_even_when_their_numbers_differ_in_length() -> None:
    # 第二位打者的事件號多一位數，文字順序會把它排到前面、把第一位打者的打席切成兩段
    first, second = [r for r in _case("犧牲觸擊") if r["hitter_acnt"] in ("H016", "H038")]
    rows = [{**first, "main_event_no": "9"}, {**first, "main_event_no": "11"},
            {**second, "main_event_no": "100"}]
    assert [h for h, _, _ in _brief(rows)] == ["H016", "H038"]
    assert _brief(list(reversed(rows))) == _brief(rows)


# ── 每組合計 ──────────────────────────────────────────────────────────────────
def _games(*days: int) -> dict[int, dict]:
    return {n: {"game_date": date(2030, 4, d), "home_team_code": f"主{n}", "away_team_code": f"客{n}"}
            for n, d in enumerate(days, 1)}


def test_pair_rows_add_up_counts_and_recompute_rates() -> None:
    single, fly = ([r for r in _case("犧牲觸擊") if r["hitter_acnt"] == h] for h in ("H035", "H016"))
    fly = [{**r, "hitter_acnt": "H035", "hitter_name": "名H035新", "game_sno": 2,
            "visiting_home_type": "2"} for r in fly]
    pas, _ = plate_appearances([{**r, "game_sno": 1} for r in single] + fly)
    (row,) = pair_rows(pas, _games(9, 10))
    assert {k: row[k] for k in COUNT_FIELDS if row[k]} == {
        "plate_appearances": 2, "at_bats": 2, "hits": 1, "singles": 1, "total_bases": 1, "fly_out": 1}
    assert (row["avg"], row["obp"], row["slg"], row["ops"], row["goao"]) == (0.5, 0.5, 0.5, 1.0, 0)
    # 姓名與隊碼取最近一次交手：第 2 場、下半局、主隊打擊
    assert (row["hitter_name"], row["hitter_team_no"], row["pitcher_team_no"]) == ("名H035新", "主2", "客2")
    # 日期決定先後，不看場次編號
    (row,) = pair_rows(pas, _games(10, 9))
    assert (row["hitter_name"], row["hitter_team_no"], row["pitcher_team_no"]) == ("名H035", "客1", "主1")


def test_games_left_out_by_the_caller_are_not_counted() -> None:
    pas, _ = plate_appearances(ROWS)
    kept = _games(*range(1, 14))
    del kept[CASE["妨礙打擊"]]
    total = sum(r["plate_appearances"] for r in pair_rows(pas, kept))
    assert total == len(pas) - sum(p.game_sno == CASE["妨礙打擊"] for p in pas) > 0


def test_a_pair_with_only_walks_has_zero_rates_not_missing_ones() -> None:
    pas = [p for p in plate_appearances(_case("零投球故意四壞"))[0] if p.hitter_acnt == "H003"]
    (row,) = pair_rows(pas, _games(1))
    assert (row["avg"], row["obp"], row["slg"], row["ops"], row["goao"]) == (0, 1.0, 0, 1.0, 0)


# ── 單場核對 ──────────────────────────────────────────────────────────────────
def _boxes(pas) -> tuple[list[dict], list[dict]]:
    bat, pit = {}, {}
    for p in pas:
        for side, out in (("hitter_acnt", bat), ("pitcher_acnt", pit)):
            out.setdefault((p.game_sno, getattr(p, side)), Counter()).update(p.counts)
    return tuple([{"game_sno": k[0], side: k[1], **{f: v[f] for f in COUNT_FIELDS}} for k, v in t.items()]
                 for side, t in (("hitter_acnt", bat), ("pitcher_acnt", pit)))


def test_box_check_names_every_difference() -> None:
    pas, _ = plate_appearances(ROWS)
    bat, pit = _boxes(pas)
    assert box_mismatches(pas, bat, pit) == []
    game = CASE["犧牲飛球"]
    fly = next(r for r in bat if r["hitter_acnt"] == "H064")
    assert box_mismatches(pas, [r if r is not fly else {**r, "rbi": 2} for r in bat], pit) == [
        (game, "hitter", "H064", "rbi", 2, 1)]
    assert box_mismatches(pas, [r if r is not fly else {**r, "hbp": None} for r in bat], pit) == [
        (game, "hitter", "H064", "hbp", None, 0)]
    # 官方漏一位球員、或多一位有成績的球員，都要列出來
    assert {m[2:4] for m in box_mismatches(pas, [r for r in bat if r is not fly], pit)} == {
        ("H064", "plate_appearances"), ("H064", "rbi"), ("H064", "sac_fly")}
    extra = {**dict.fromkeys(COUNT_FIELDS, 0), "game_sno": game, "pitcher_acnt": "P999", "so": 1}
    assert box_mismatches(pas, bat, [*pit, extra]) == [(game, "pitcher", "P999", "so", 1, 0)]


# ── 分項輸出不變 ──────────────────────────────────────────────────────────────
class _Connection:
    def execute(self, sql: str, _params=None):
        cols = ("game_sno", "inning_seq", "visiting_home_type", "main_event_no", "hitter_acnt",
                "pitcher_acnt", "batting_order", "out_cnt", "first_base", "second_base",
                "third_base", "batting_action_name", "is_strike", "is_ball", "visiting_score",
                "home_score", "is_change_player", "content")
        players = sorted({r[k] for r in ROWS for k in ("hitter_acnt", "pitcher_acnt")})
        if "cpbl.players" in sql:
            data = [(p, "右打", "左投" if n % 2 else "右投", "中華民國") for n, p in enumerate(players)]
        elif "pitching_gamelog" in sql:
            data = sorted({(r["game_sno"], r["pitcher_acnt"], "中繼") for r in ROWS})
        elif "cpbl.games" in sql:
            data = [(n, date(2026, 5, n), "天母") for n in CASE.values()]
        else:
            data = [tuple(r[c] for c in cols) for r in ROWS]
        return SimpleNamespace(fetchall=lambda: data)


def test_splits_output_is_the_same_as_before_matchups_shared_the_boundaries(monkeypatch) -> None:
    """黃金值在基準 f969fff4（還沒有對戰計算）產生。夾具含三條對戰專屬規則會改到的打席，規則滲進分項就會不同。"""
    monkeypatch.setattr(splits_pa_merge, "_fetch", lambda _y, _k: [dict(r) for r in ROWS])

    @contextmanager
    def connection():
        yield _Connection()

    monkeypatch.setattr(splits_calc, "conn", connection)
    bat, pit, gofo, diag = splits_calc.calc_t2(2026, "A", None, None)
    cells = [sorted((k, sorted(v.items())) for k, v in t.items()) for t in (bat, pit, gofo)]
    assert (diag["pa"], sum(diag["skipped_no_pitch"].values()), [len(t) for t in cells]) == GOLDEN_COUNTS
    assert hashlib.sha256(json.dumps(cells, ensure_ascii=False).encode()).hexdigest() == GOLDEN_SHA256


GOLDEN_COUNTS = (44, 6, [340, 126, 125])
GOLDEN_SHA256 = "bf572621b08919e1049ed59f873c0b58cda28cf90f56f6f3e07d71bcd90ab977"


def test_every_accepted_game_is_listed_once_with_a_reason() -> None:
    listed = json.loads(matchup_store.EXCEPTIONS.read_text(encoding="utf-8"))["games"]
    assert len(matchup_store.exceptions()) == len(listed) and all(g["reason"] and g["source"] for g in listed)
    # 2026 以前就是建立基底時核對過的那 10 場；之後新增的只影響每日更新
    assert sum(g["year"] < matchup_store.FIRST_SEASON for g in listed) == 10
