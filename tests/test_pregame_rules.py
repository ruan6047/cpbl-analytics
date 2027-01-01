"""#396 賽前看點規則（純函式）：核定門檻的邊界、排序、版本與發布時機。不連 DB。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from cpbl.models import matchup_insights as mi
from cpbl.pregame import rules

TPE = ZoneInfo("Asia/Taipei")


# —— 打者近況 ————————————————————————————————————————————————


def _games(n: int, pa: int, ab: int, singles: int) -> list[dict]:
    """n 場相同成績；沒有保送，所以 OPS＝2 × 打擊率。"""
    return [{"plate_appearances": pa, "at_bats": ab, "hits": singles, "bb": 0, "hbp": 0, "sac_fly": 0,
             "total_bases": singles, "home_runs": 0} for _ in range(n)]


def _hot(recent_hits: int, recent_ab: int, season_ops_x1000: int) -> list[dict]:
    """近 10 場合計 recent_hits/recent_ab，整季（含近 10 場）OPS 恰為指定值。"""
    total_ab = 2000
    old_hits = season_ops_x1000 * total_ab // 2000 - recent_hits
    old = [{"plate_appearances": total_ab - recent_ab, "at_bats": total_ab - recent_ab, "hits": old_hits, "bb": 0,
            "hbp": 0, "sac_fly": 0, "total_bases": old_hits, "home_runs": 0}]
    recent = _games(9, 1, 1, 0)
    recent.append({"plate_appearances": recent_ab - 9, "at_bats": recent_ab - 9, "hits": recent_hits, "bb": 0,
                   "hbp": 0, "sac_fly": 0, "total_bases": recent_hits, "home_runs": 0})
    return old + recent


def test_batting_line_uses_the_standard_ops_formula():
    line = rules.batting_line([
        {"plate_appearances": 5, "at_bats": 4, "hits": 2, "bb": 1, "hbp": 0, "sac_fly": 0, "total_bases": 5,
         "home_runs": 1},
        {"plate_appearances": 4, "at_bats": 2, "hits": 0, "bb": 0, "hbp": 1, "sac_fly": 1, "total_bases": 0,
         "home_runs": None},
    ])
    assert (line["pa"], line["ab"], line["h"], line["hr"]) == (9, 6, 2, 1)
    assert line["ops"] == pytest.approx((2 + 1 + 1) / (6 + 1 + 1 + 1) + 5 / 6)
    assert rules.batting_line([])["ops"] is None


@pytest.mark.parametrize(("season", "listed"), [(550, True), (551, False)])
def test_form_gap_boundary_is_250_points(season, listed):
    """近 10 場 OPS .800：本季 .550 差 .250 列出，本季 .551 差 .249 不列。"""
    out = rules.form_items({"p1": _hot(16, 40, season)}, {"p1": "甲"})
    assert bool(out["items"]) is listed
    if listed:
        item = out["items"][0]
        assert (item["name"], item["direction"], item["recent"]["ops"], item["season"]["ops"]) == (
            "甲", "up", 0.8, 0.55)


def test_form_gap_uses_unrounded_ops():
    """近 10 場 8/23、12 壘打、2 犧牲觸擊；本季 28/100、34 壘打：原值差 .249565…，四捨五入才是 .250。"""
    def row(pa, ab, h, tb):
        return {"plate_appearances": pa, "at_bats": ab, "hits": h, "total_bases": tb}

    rows = [row(77, 77, 20, 22), *[row(1, 1, 0, 0)] * 9, row(16, 14, 8, 12)]
    season, recent = rules.batting_line(rows), rules.batting_line(rows[-10:])
    assert (season["pa"], season["ab"], recent["pa"], recent["ab"]) == (102, 100, 25, 23)
    assert round(float(recent["ops"] - season["ops"]), 6) == 0.249565
    assert rules.form_items({"p1": rows}, {})["items"] == []


@pytest.mark.parametrize(("recent_pa", "listed"), [(24, False), (25, True)])
def test_form_needs_25_recent_plate_appearances(recent_pa, listed):
    out = rules.form_items({"p1": _hot(0, recent_pa, 700)}, {})
    assert bool(out["items"]) is listed


@pytest.mark.parametrize(("season_pa", "listed"), [(99, False), (100, True)])
def test_form_needs_100_season_plate_appearances(season_pa, listed):
    rows = _games(1, season_pa - 30, season_pa - 30, season_pa - 30) + _games(10, 3, 3, 0)
    out = rules.form_items({"p1": rows}, {"p1": "甲"})
    assert bool(out["items"]) is listed
    assert out["early_season"] is (not listed)


def test_form_ignores_games_without_a_plate_appearance():
    """代跑出賽不占近 10 場的名額。"""
    rows = _games(20, 5, 5, 5) + _games(10, 4, 4, 0)
    rows += [{"plate_appearances": 0, "at_bats": 0}] * 3
    item = rules.form_items({"p1": rows}, {})["items"][0]
    assert item["recent"]["pa"] == 40 and item["recent"]["games"] == 10


def test_form_keeps_three_largest_gaps_in_order():
    data = {f"p{i}": _hot(0, 40, 600 + 20 * i) for i in range(5)}
    items = rules.form_items(data, {})["items"]
    assert [i["player_id"] for i in items] == ["p4", "p3", "p2"]
    assert {i["direction"] for i in items} == {"down"}


def test_no_change_with_enough_plate_appearances_is_not_early_season():
    out = rules.form_items({"p1": _games(40, 4, 4, 1)}, {})
    assert out == {"items": [], "early_season": False}
    assert rules.form_items({}, {})["early_season"] is True


# —— 牛棚 ————————————————————————————————————————————————————


def _load(level, pitches=(0, 0, 0, 0)):
    return {"level": level, "label": level, "complete": level != "unknown", "triggers": [], "incomplete": [],
            "days": [{"offset": o, "date": "2026-08-01", "pitches": p, "appearances": int(p > 0), "complete": True,
                      "live": False} for o, p in zip((3, 2, 1, 0), pitches, strict=True)]}


def test_bullpen_orders_by_level_then_recent_pitches_and_drops_game_day():
    rows = [{"player_id": pid, "name": pid, "saves": 1, "holds": 2, "load": _load(level, pitches)}
            for pid, level, pitches in (("low1", "low", (0, 0, 5, 0)), ("low2", "low", (20, 0, 5, 0)),
                                        ("unk", "unknown", (0, 0, 0, 0)), ("mid", "medium", (0, 0, 16, 0)),
                                        ("high", "high", (0, 0, 40, 0)))]
    out = rules.bullpen_items(rows)
    assert [r["player_id"] for r in out] == ["high", "mid", "unk", "low2", "low1"]
    assert [d["offset"] for d in out[0]["load"]["days"]] == [3, 2, 1]
    assert (out[0]["saves"], out[0]["holds"]) == (1, 2)


# —— 投打對決 ————————————————————————————————————————————————


def _cand(pid, credibility, opportunities=30, delta=0.01):
    return mi.InsightCandidate(
        opponent_id=pid, opportunities=opportunities, observed=0.4, expected=0.3,
        shrunk=mi.ShrunkDelta(delta_raw=0.1, delta_shrunk=delta, posterior_sd=0.02, credibility=credibility))


def _items(cands, *, pitcher_coverage=0.9, hitter_coverage=None, pa=None):
    cov = {c.opponent_id: 0.9 for c in cands} | (hitter_coverage or {})
    return rules.matchup_items(cands, pitcher_coverage=pitcher_coverage, hitter_coverage=cov,
                               plate_appearances=pa or {}, names={})


@pytest.mark.parametrize(("credibility", "tier"), [(0.599, None), (0.60, "weak"), (0.749, "weak"), (0.75, "clear")])
def test_matchup_credibility_boundaries(credibility, tier):
    out = _items([_cand("h", credibility)])
    assert [i["tier"] for i in out] == ([tier] if tier else [])


@pytest.mark.parametrize(("opportunities", "listed"), [(9, False), (10, True)])
def test_matchup_needs_ten_opportunities(opportunities, listed):
    assert bool(_items([_cand("h", 0.9, opportunities)])) is listed


def test_matchup_coverage_gate_applies_to_both_sides():
    assert _items([_cand("h", 0.9)], pitcher_coverage=0.5999) == []
    assert _items([_cand("h", 0.9)], hitter_coverage={"h": 0.5999}) == []
    assert len(_items([_cand("h", 0.9)], pitcher_coverage=0.60, hitter_coverage={"h": 0.60})) == 1


def test_matchups_sorted_by_credibility_and_keep_every_pair_with_actual_plate_appearances():
    out = _items([_cand("a", 0.61, delta=-0.01), _cand("b", 0.8), _cand("c", 0.7), _cand("d", 0.65)],
                 pa={"a": 32})
    assert [i["player_id"] for i in out] == ["b", "c", "d", "a"]
    assert (out[-1]["favors"], out[0]["favors"]) == ("pitcher", "hitter")
    assert (out[-1]["plate_appearances"], out[-1]["opportunities"]) == (32, 30)


def test_gates_do_not_leak_into_the_matchups_page():
    from cpbl.api.routers import players

    assert rules.PREGAME_CREDIBILITY_GATE == 0.60
    assert mi.CREDIBILITY_GATE == 0.75 and mi.GATE_SCAN == (0.70, 0.75, 0.80)
    assert rules.PREGAME_COVERAGE_GATE == players._COVERAGE_GATE
    assert rules.rules_manifest()["matchup"]["clear_gate"] == mi.CREDIBILITY_GATE


# —— 資料缺口 ————————————————————————————————————————————————


def _prior(sno, day, *, completed=True, box=True, result="0", away="AAA011", home="ACN011"):
    return {"game_sno": sno, "game_date": date(2026, 8, day), "away_team_code": away, "home_team_code": home,
            "completed": completed, "box_ready": box, "raw_game_result": result}


def test_prior_gaps_list_unfinished_and_missing_box_games_per_team():
    gaps = rules.prior_gaps([
        _prior(1, 1), _prior(2, 2, completed=False, box=False, result=""), _prior(3, 3, box=False),
        _prior(4, 3, completed=False, box=False, result="", away="AEO011", home="AJL011"),
    ], ["AAA011", "ADD011"])
    assert [(g["game_sno"], g["team_code"], g["reason"]) for g in gaps] == [
        (2, "AAA011", "not_final"), (3, "AAA011", "box_missing")]


@pytest.mark.parametrize("result", ["1", "2"])
def test_postponed_and_suspended_games_are_not_gaps(result):
    assert rules.prior_gaps([_prior(5, 2, completed=False, box=False, result=result)], ["AAA011"]) == []


# —— 版本 ————————————————————————————————————————————————————


def _payload(**over):
    base = {"schema": rules.SCHEMA, "rules": rules.rules_manifest(), "teams": [{"team_code": "AAA011"}],
            "matchups": [], "gaps": [], "data_through": "2026-08-04",
            "sources": {"matchups_updated_at": "x", "matchups_through": "2026-08-04"}, "input_fingerprint": "f1",
            "win_probability": {"home_win_probability": 0.5}}
    return base | over


def test_hash_ignores_timestamps_but_not_content_or_the_shown_probability():
    base = rules.content_hash(_payload())
    assert len(base) == 64
    assert rules.content_hash(_payload(sources={"matchups_updated_at": "y"}, input_fingerprint="f2",
                                       win_probability={"home_win_probability": 0.504, "signals": {}})) == base
    assert rules.content_hash(_payload(sources={"matchups_updated_at": "x", "matchups_through": "2026-08-05"})) == base
    for shown in (None, {"home_win_probability": 0.51}, {"home_win_probability": 0.5, "model_version": "m2"},
                  {"home_win_probability": 0.5, "degradation": "stale"}):
        assert rules.content_hash(_payload(win_probability=shown)) != base
    assert rules.content_hash(_payload(teams=[{"team_code": "ACN011"}])) != base
    assert rules.content_hash(_payload(gaps=[{"game_sno": 1}])) != base
    assert rules.content_hash(_payload(rules={"version": "next"})) != base


PROBABILITY_TEXT = json.loads((Path(__file__).resolve().parents[1] / "web/src/lib/__fixtures__/win_probability_text.json")
                              .read_text(encoding="utf-8"))


@pytest.mark.parametrize(("value", "text"), PROBABILITY_TEXT)
def test_shown_probability_is_the_text_on_the_card(value, text):
    """案例檔與前端 ``formatProbability`` 的測試共用；⛔ 不在這裡另寫預期。"""
    assert rules.shown_probability({"home_win_probability": value})["text"] == text


def test_hash_ignores_internal_statistics_but_not_the_shown_tier():
    def with_item(**over):
        item = {"player_id": "h", "tier": "weak", "credibility": 0.7001, "delta_shrunk": 0.01} | over
        return rules.content_hash(_payload(matchups=[{"pitcher_coverage": 0.9, "items": [item]}]))

    assert with_item() == with_item(credibility=0.7002, delta_shrunk=0.0101)
    assert with_item() != with_item(tier="clear")


def test_new_version_only_against_the_latest_one():
    d = date(2026, 8, 5)
    latest = {"target_game_date": d, "content_hash": "b"}
    assert rules.needs_new_version(None, target_game_date=d, digest="a") is True
    assert rules.needs_new_version(latest, target_game_date=d, digest="b") is False
    assert rules.needs_new_version(latest, target_game_date=d, digest="a") is True  # A→B→A 的第三版
    assert rules.needs_new_version(latest, target_game_date=d + timedelta(days=48), digest="b") is True


# —— 開賽時刻與發布時機 ————————————————————————————————————————


@pytest.mark.parametrize("value", [None, "", "2026-08-05", "2026-08-05T00:00:00", "garbage"])
def test_unknown_start_time_is_rejected(value):
    assert rules.start_instant(value) is None


def test_start_time_is_read_as_taipei():
    assert rules.start_instant("2026-08-05T18:35:00") == datetime(2026, 8, 5, 18, 35, tzinfo=TPE)


START = datetime(2026, 8, 5, 18, 35, tzinfo=TPE)


@pytest.mark.parametrize(("now", "gaps", "expected"), [
    (START - timedelta(hours=36, seconds=1), False, "too_early"),
    (START - timedelta(hours=36), False, "publish"),
    (START.replace(hour=11, minute=59), True, "waiting"),
    (START.replace(hour=12, minute=0), True, "publish"),
    (START.replace(hour=11, minute=59), False, "publish"),
    (START - timedelta(seconds=1), True, "publish"),
    (START, False, "started"),
    (START + timedelta(hours=1), False, "started"),
])
def test_publish_gate(now, gaps, expected):
    assert rules.publish_gate(now=now, start=START, has_gaps=gaps) == expected


def test_every_start_time_publishes_two_hours_ahead_on_the_timer():
    """缺口一直補不齊時，每小時 05、35 分的觸發在每一種開賽時刻都要早兩小時以上、且不晚於 12:05 發出首版。"""
    ticks = [START.replace(hour=h, minute=m) for h in range(24) for m in (5, 35)]
    late = {}
    for m in range(12 * 60 + 5, 19 * 60 + 6, 5):
        start = START.replace(hour=m // 60, minute=m % 60)
        first = next(t for t in ticks if rules.publish_gate(now=t, start=start, has_gaps=True) == "publish")
        if start - first < timedelta(hours=2) or first > START.replace(hour=12, minute=5):
            late[f"{start:%H:%M}"] = f"{first:%H:%M}"
    assert late == {}


# —— 凍結時刻 ————————————————————————————————————————————————


def _revision(at, fetched, *, seen=None, day=date(2026, 8, 5)):
    return {"raw_game_date": day, "pre_exe_date": f"{day}T{at}", "fetched_at": fetched, "last_seen_at": seen or fetched}


_MIDNIGHT = datetime(2026, 8, 5, tzinfo=TPE)


@pytest.mark.parametrize(("rows", "expected"), [
    ([_revision("18:35:00", _MIDNIGHT - timedelta(days=3))], "18:35"),
    # 賽日當天延後：凍結在原定時刻。
    ([_revision("19:05:00", _MIDNIGHT + timedelta(hours=18)), _revision("18:35:00", _MIDNIGHT - timedelta(days=3))], "18:35"),
    # 賽日當天提前：用新的。
    ([_revision("17:05:00", _MIDNIGHT + timedelta(hours=9)), _revision("18:35:00", _MIDNIGHT - timedelta(days=3))], "17:05"),
    # 賽日之前就改好的舊時刻不算。
    ([_revision("18:35:00", _MIDNIGHT - timedelta(seconds=1)), _revision("17:05:00", _MIDNIGHT - timedelta(days=3))], "18:35"),
    ([_revision("18:35:00", _MIDNIGHT), _revision("17:05:00", _MIDNIGHT - timedelta(days=3))], "17:05"),
    # 別的比賽日不算；一個都沒有就是 None。
    ([_revision("18:35:00", _MIDNIGHT), _revision("17:05:00", _MIDNIGHT + timedelta(hours=1), day=date(2026, 8, 4))], "18:35"),
    ([_revision("00:00:00", _MIDNIGHT)], None),
    ([], None),
    # 修訂表只記首次與最後看到。賽日前 18:35→19:05→18:35，賽日 19:05 重現：18:35 仍跨進了賽日。
    ([_revision("19:05:00", _MIDNIGHT - timedelta(days=3), seen=_MIDNIGHT + timedelta(hours=18)),
      _revision("18:35:00", _MIDNIGHT - timedelta(days=4), seen=_MIDNIGHT - timedelta(hours=2))], "18:35"),
    # 同樣的重現，方向相反：賽日變回較早的時刻。
    ([_revision("18:35:00", _MIDNIGHT - timedelta(days=4), seen=_MIDNIGHT + timedelta(hours=9)),
      _revision("19:05:00", _MIDNIGHT - timedelta(days=3), seen=_MIDNIGHT - timedelta(hours=2))], "18:35"),
    # 賽日前就換好，之後一直看到新的：證明得了，用新的。
    ([_revision("19:05:00", _MIDNIGHT - timedelta(days=2), seen=_MIDNIGHT + timedelta(hours=9)),
      _revision("18:35:00", _MIDNIGHT - timedelta(days=4), seen=_MIDNIGHT - timedelta(days=3))], "19:05"),
    # 只看得到兩列在同一次抓取都還在：分不出來，取較早。
    ([_revision("19:05:00", _MIDNIGHT - timedelta(days=3)), _revision("18:35:00", _MIDNIGHT - timedelta(days=3))], "18:35"),
    # 時刻不明的舊列：賽日前已被取代就不管，證明不了就是不明。
    ([_revision("18:35:00", _MIDNIGHT - timedelta(days=2), seen=_MIDNIGHT + timedelta(hours=9)),
      _revision("00:00:00", _MIDNIGHT - timedelta(days=4), seen=_MIDNIGHT - timedelta(days=3))], "18:35"),
    ([_revision("18:35:00", _MIDNIGHT + timedelta(hours=9)), _revision("00:00:00", _MIDNIGHT - timedelta(days=4))], None),
])
def test_freeze_instant_is_the_earliest_start_still_in_force_on_game_day(rows, expected):
    got = rules.freeze_instant(rows, date(2026, 8, 5))
    assert (got and f"{got:%H:%M}") == expected
