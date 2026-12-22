"""#494：``scripts/compare_head_managers.py`` 的判準——每一類不符都要抓得到，也不誤報（不上網、不連 DB）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from cpbl import head_managers as hm
from scripts import compare_head_managers as script
from tests.test_head_managers import TERMS_2026, FakeDB, wiki_rows


def _save(directory: Path, *, style_2025: str = "甲") -> Path:
    """把兩頁的讀取結果存成 ``fetch`` 會留下的檔案。"""
    db = FakeDB(wiki_rows())
    (directory / "coach").mkdir(parents=True)
    names = set()
    for code in hm.TEAM_CODES.values():
        rows = hm.team_eras(db, code)
        names |= {r["name"] for r in rows}
        managers = [{**r, "from": r["from_year"], "to": r["to_year"], "t": r["ties"]} for r in rows]
        (directory / f"players-{code}.json").write_text(json.dumps({"managers": managers}), encoding="utf-8")
        style = {"seasons": [{"year": 2025, "manager": style_2025}, {"year": 2026, "manager": None}]}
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


def _edit_team_row(directory: Path, code: str, name: str, **kv) -> None:
    path = directory / f"players-{code}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    next(m for m in data["managers"] if m["name"] == name).update(kv)
    path.write_text(json.dumps(data), encoding="utf-8")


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


def test_diff_catches_changes_outside_the_corrections(dirs, tmp_path):
    before, after = dirs
    _edit_team_row(after, "AAA011", "寺岡孝", championships=1)

    problems = "\n".join(script.diff(before, after))
    assert "不該改的人變了：味全 寺岡孝" in problems and "冠軍數總和變了：味全 寺岡孝" in problems
    assert "球風 味全 2025 變了" in "\n".join(script.diff(before, _save(tmp_path / "style", style_2025="乙")))


def test_incomplete_snapshot_is_not_a_pass(dirs):
    _, after = dirs
    (after / "coach" / "寺岡孝.json").unlink()

    assert script.main(["check", str(after)]) == 2
