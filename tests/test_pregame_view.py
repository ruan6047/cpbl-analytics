"""#396 讀取面的純函式：賽中先發名單與版本歸屬。不連 DB。"""

from __future__ import annotations

from datetime import date

from cpbl.pregame.view import lineup_from_snapshot, split_versions


def _side(items, availability="announced"):
    return {"lineup": {"availability": availability, "items": [
        {"batting_order": o, "player_id": p, "position": pos} for o, p, pos in items]}}


def _nine(prefix):
    return [(o, f"{prefix}{o}", "CF") for o in range(1, 10)]


def test_lineup_needs_both_teams_announced():
    full, partial = _side(_nine("a")), _side(_nine("h")[:4], "partial")
    empty = {"status": "not_announced", "source": None, "player_ids": []}
    assert lineup_from_snapshot(None) == empty
    assert lineup_from_snapshot({"away": full, "home": partial}) == empty
    assert lineup_from_snapshot({"away": full, "home": _side([], "not_announced")}) == empty


def test_lineup_keeps_only_the_first_player_of_each_slot():
    away = _nine("a")
    away.insert(4, (4, "sub", "PH"))  # 第 4 棒換上的代打排在原先發之後
    got = lineup_from_snapshot({"away": _side(away), "home": _side(_nine("h"))})
    assert (got["status"], got["source"]) == ("announced", "live")
    assert got["player_ids"] == sorted([f"a{i}" for i in range(1, 10)] + [f"h{i}" for i in range(1, 10)])


def test_lineup_never_marks_a_pinch_hitter_as_starter():
    away = [(1, "sub", "PH"), *_nine("a")[1:]]
    assert "sub" not in lineup_from_snapshot({"away": _side(away), "home": _side(_nine("h"))})["player_ids"]


def _v(version, day):
    return {"version": version, "target_game_date": day}


def test_versions_belong_to_the_game_day_or_the_original_day_of_a_suspended_game():
    aug, octo = date(2026, 8, 19), date(2026, 10, 6)
    rows = [_v(3, octo), _v(2, aug), _v(1, aug)]
    assert split_versions(rows, {"game_date": octo, "orig_date": aug, "delay_kind": "延賽"}) == (
        rows[0], rows[1:])
    assert split_versions(rows[1:], {"game_date": octo, "orig_date": aug, "delay_kind": "延賽"}) == (None, rows[1:])
    assert split_versions(rows[1:], {"game_date": octo, "orig_date": aug, "delay_kind": "保留"}) == (
        rows[1], rows[2:])
    assert split_versions([], {"game_date": octo, "orig_date": None, "delay_kind": None}) == (None, [])
