"""#494：``scripts/compare_head_managers.py`` 的判準——每一類不符都要抓得到，也不誤報（不上網、不連 DB）。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from cpbl import head_managers as hm
from cpbl.api.team_style import season_managers
from scripts import compare_head_managers as script
from tests.test_head_managers import OPENING_2026, TERMS_2026, FakeDB, wiki_rows


def _save(directory: Path) -> Path:
    """把兩頁的讀取結果存成 ``fetch`` 會留下的檔案。"""
    db = FakeDB(wiki_rows())
    (directory / "coach").mkdir(parents=True)
    names = set()
    for code in hm.TEAM_CODES.values():
        rows = hm.team_eras(db, code)
        names |= {r["name"] for r in rows}
        managers = [{**r, "from": r["from_year"], "to": r["to_year"], "t": r["ties"]} for r in rows]
        (directory / f"players-{code}.json").write_text(json.dumps({"managers": managers}), encoding="utf-8")
        marks = {r["year"]: r["main_manager"] for r in season_managers() if r["franchise"] == code}
        style = {"seasons": [{"year": y, "manager": m} for y, m in {**marks, **hm.season_main_managers(db, code)}.items()]}
        (directory / f"style-{code}.json").write_text(json.dumps(style), encoding="utf-8")
    for name in names:
        (directory / "coach" / f"{name}.json").write_text(
            json.dumps({"manager_eras": hm.eras_for_name(db, name)}), encoding="utf-8")
    return directory


@pytest.fixture()
def dirs(monkeypatch, tmp_path) -> tuple[Path, Path]:
    monkeypatch.setattr(hm, "load_terms", lambda: TERMS_2026)
    with monkeypatch.context() as m:
        m.setattr(hm, "corrections_for_pages", lambda: ())
        before = _save(tmp_path / "before")
    return before, _save(tmp_path / "after")


def _edit(path: Path, change) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data), encoding="utf-8")


def _edit_team_row(directory: Path, code: str, name: str, **kv) -> None:
    _edit(directory / f"players-{code}.json",
          lambda d: next(m for m in d["managers"] if m["name"] == name).update(kv))


def _edit_both_pages(directory: Path, code: str, name: str, first: int, **kv) -> None:
    """兩頁一起改同一列：只比「兩頁是否一致」抓不到。"""
    _edit(directory / f"players-{code}.json", lambda d: next(
        m for m in d["managers"] if (m["name"], m["from"]) == (name, first)).update(kv))
    _edit(directory / "coach" / f"{name}.json", lambda d: next(
        e for e in d["manager_eras"] if (e["team_code"], e["from_year"]) == (code, first)).update(kv))


def _mark(directory: Path, code: str, year: int, manager: str | None) -> None:
    _edit(directory / f"style-{code}.json",
          lambda d: next(s for s in d["seasons"] if s["year"] == year).update(manager=manager))


def test_corrected_pages_pass(dirs, capsys):
    before, after = dirs

    assert script.main(["check", str(after)]) == 0
    assert script.main(["diff", str(before), str(after)]) == 0
    out = capsys.readouterr().out
    # 校正檔共 14 組；大石彌太郎的維基數字本來就對，錯在球隊頁已移除的重算，所以這裡不變
    assert out.count("預期要改：") == 13 and "統一 大石彌太郎" not in out and "不該改：" not in out


def test_uncorrected_pages_fail(dirs):
    before, _ = dirs
    problems = "\n".join(script.check(before))

    assert problems.count("任期含沒執教的年份") == 5
    assert problems.count("不等於場數") == 6  # 曾紀恩、江仲豪、林百亨、王光輝、陳瑞振、陳連宏
    assert "與校正檔不同" in "\n".join(script.diff(before, before))


@pytest.mark.parametrize(("change", "message"), [
    ({"w": 1, "g": 6}, "兩頁不同"),
    ({"g": None, "w": None, "l": None, "t": None}, "戰績是空的卻沒標無法確認"),
    ({"record_unverified": True}, "標了無法確認卻有戰績"),
    ({"championships": 1}, "兩頁不同"),
])
def test_check_catches_a_bad_row(dirs, change, message):
    _, after = dirs
    _edit_team_row(after, "AAA011", "寺岡孝", **change)

    assert message in "\n".join(script.check(after))


def _failed(dirs) -> tuple[int, int]:
    """部署後照 Runbook 跑的兩條指令的退出碼。"""
    before, after = dirs
    return script.main(["check", str(after)]), script.main(["diff", str(before), str(after)])


@pytest.mark.parametrize("key", ["managers", "seasons"])
@pytest.mark.parametrize("codes", [["AAA011"], list(hm.TEAM_CODES.values())], ids=["缺一隊", "六隊全空"])
def test_empty_snapshots_are_not_a_pass(dirs, key, codes):
    """兩個時點同樣是空的：沒有差異不等於符合。"""
    for directory in dirs:
        for code in codes:
            _edit(directory / f"{'players' if key == 'managers' else 'style'}-{code}.json", lambda d: d.update({key: []}))

    assert _failed(dirs) == (2, 2)


def test_a_row_missing_at_both_times_is_reported(dirs):
    for directory in dirs:
        _edit(directory / "players-AAA011.json",
              lambda d: d.update(managers=[m for m in d["managers"] if m["name"] != "寺岡孝"]))

    assert _failed(dirs) == (1, 1)
    assert "沒有這一列：味全 寺岡孝 1999" in script.check(dirs[1])


def test_missing_current_manager_is_reported(dirs):
    """名單讀不到時頁面只剩 2025 以前：兩頁一致、加總也對，仍要抓到。"""
    for directory in dirs:
        _edit_both_pages(directory, "AKP011", "洪一中", 2022, to=2025, to_year=2025)

    assert _failed(dirs) == (1, 1)


def test_duplicate_term_on_the_coach_page_is_reported(dirs):
    _edit(dirs[1] / "coach" / "劉榮華.json", lambda d: d["manager_eras"].append(d["manager_eras"][0]))

    assert _failed(dirs) == (2, 2)


@pytest.mark.parametrize(("code", "name", "first"), [
    ("AEO011", "劉榮華", 2011), ("AEO011", "劉榮華", 2004), ("ACN011", "曾紀恩", 1990), ("AAA011", "寺岡孝", 1999)])
def test_same_wrong_winning_percentage_on_both_pages_is_reported(dirs, code, name, first):
    _edit_both_pages(dirs[1], code, name, first, win_pct=.511)

    assert _failed(dirs) == (1, 1)


def _run_into_2027(directory: Path) -> None:
    """2027 開打後的存檔：六位現任者的任期延到 2027，球風還沒有 2027 這一季（開季初的正常情形）。"""
    for code, name in OPENING_2026.items():
        first = next(m["from"] for m in json.loads((directory / f"players-{code}.json").read_text(encoding="utf-8"))["managers"]
                     if m["name"] == name and m["to"] == 2026)
        _edit_both_pages(directory, code, name, first, to=2027, to_year=2027)


@pytest.mark.parametrize("into_2027", [False, True], ids=["2026 休季", "2027 開打後"])
@pytest.mark.parametrize("change", [
    lambda d, code: _mark(d, code, 2026, None),
    lambda d, code: _mark(d, code, 2026, "別人"),
    lambda d, code: _edit(d / f"style-{code}.json", lambda s: s["seasons"].pop()),
], ids=["沒有標記", "標錯人", "整季不見"])
def test_missing_or_wrong_2026_marks_are_reported(dirs, change, into_2027):
    for directory in dirs:
        if into_2027:
            _run_into_2027(directory)
        for code in OPENING_2026:
            change(directory, code)

    assert _failed(dirs) == (1, 1)
    assert "\n".join(script.check(dirs[1])).count("2026 標記不符") == 6


@pytest.mark.parametrize("marks_2027", [None, "", "別人"], ids=["沒有這一季", "沒有標記", "標別人"])
def test_seasons_after_2026_are_not_checked(dirs, monkeypatch, marks_2027):
    """核對範圍只到 2026（需求方 2026-12-22 裁定）：2027 起的球季與新帥都不判對錯，要人工核對。"""
    monkeypatch.setattr(hm, "load_terms", lambda: (*TERMS_2026, hm.Term("AAA011", "新", date(2027, 2, 1))))
    for directory in dirs:
        _run_into_2027(directory)
        for code in OPENING_2026:
            if marks_2027 is not None:
                _edit(directory / f"style-{code}.json",
                      lambda d: d["seasons"].append({"year": 2027, "manager": marks_2027 or None}))

    assert _failed(dirs) == (0, 0)


def test_season_with_two_managers_is_left_to_a_person(dirs, capsys):
    """季中換帥：存檔沒有逐季場數，判不出誰帶最多場。標成其中一人或不標都不算不符，但要印出來請人核對。"""
    _, after = dirs
    row = {"era": "", "name": "代理", "from": 2026, "to": 2026, "g": 1, "w": 1, "l": 0, "t": 0, "win_pct": 1.0,
           "postseason": 0, "championships": 0}
    _edit(after / "players-AAA011.json", lambda d: d["managers"].append(row))
    (after / "coach" / "代理.json").write_text(json.dumps({"manager_eras": [
        {**row, "team_code": "AAA011", "from_year": 2026, "to_year": 2026, "ties": 0}]}), encoding="utf-8")

    for manager, problems in (("葉君璋", 0), ("代理", 0), (None, 0), ("別人", 1)):
        _mark(after, "AAA011", 2026, manager)
        assert len(script.check(after)) == problems
        assert "請人工核對：球風 味全 2026" in capsys.readouterr().out


def test_titles_moved_between_split_terms_are_reported(dirs):
    """洪一中 1＋6 對調成 6＋1，兩頁一起錯：總和不變也要抓到。"""
    _edit_both_pages(dirs[1], "AJL011", "洪一中", 2004, championships=6)
    _edit_both_pages(dirs[1], "AJL011", "洪一中", 2011, championships=1)

    assert _failed(dirs) == (1, 1)
    assert "\n".join(script.check(dirs[1])).count("冠軍數應為") == 2


def test_diff_catches_changes_outside_the_corrections(dirs):
    before, after = dirs
    _edit_team_row(after, "AAA011", "寺岡孝", championships=1)

    problems = "\n".join(script.diff(before, after))
    assert "不該改的人變了：味全 寺岡孝" in problems and "冠軍數總和變了：味全 寺岡孝" in problems
    _mark(after, "AAA011", 2025, "乙")
    assert "球風 味全 2025 變了" in "\n".join(script.diff(before, after))


def test_incomplete_snapshot_is_not_a_pass(dirs):
    _, after = dirs
    (after / "coach" / "寺岡孝.json").unlink()

    assert script.main(["check", str(after)]) == 2
