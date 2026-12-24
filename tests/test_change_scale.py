"""#512 部署分級：哪些檔要部署、換哪一邊、migration 怎麼認。"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("change_scale", ROOT / "scripts" / "change_scale.py")
change_scale = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(change_scale)


@pytest.mark.parametrize(("path", "scale", "api", "web"), [
    ("docs/AI_RUNBOOK.md", "小", False, False),
    ("README.md", "小", False, False),
    ("tests/test_x.py", "小", False, False),
    ("web/src/lib/x.test.ts", "小", False, False),
    ("ops/vps/season-lane/run.py", "小", False, False),
    ("scripts/season_reminders.py", "小", False, False),
    (".github/workflows/ci.yml", "小", False, False),
    (".basedpyright/baseline.json", "小", False, False),
    ("web/src/app/page.tsx", "中", False, True),
    ("src/cpbl/api/main.py", "中", True, False),
    ("scripts/alert_ping.py", "中", True, False),
    ("scripts/jobs.py", "大", True, False),
    ("src/cpbl/ingest/live_worker.py", "大", True, False),
    ("uv.lock", "大", True, False),
    ("web/package-lock.json", "大", False, True),
    ("ops/deploy/compose.yml", "大", True, True),
    ("ops/deploy/cpbl-deploy", "大", False, False),
    (".github/workflows/deploy.yml", "大", False, False),
    ("沒列到的新目錄/x", "大", True, True),
])
def test_each_path_has_one_answer(path, scale, api, web):
    got = change_scale.classify([("M", path)])
    assert (got["scale"], got["api"], got["web"]) == (scale, api, web)


def test_several_files_take_the_largest_and_both_sides():
    got = change_scale.classify([("M", "docs/a.md"), ("M", "web/src/a.tsx"), ("M", "src/cpbl/a.py")])
    assert (got["scale"], got["api"], got["web"]) == ("中", True, True)
    assert change_scale.classify([])["scale"] == "小"


def test_only_added_migrations_can_be_applied():
    got = change_scale.classify([("A", "migrations/082_b.sql"), ("A", "migrations/081_a.sql"),
                                 ("M", "migrations/001_init.sql"), ("D", "migrations/002_x.sql")])
    assert got["migrations"] == ["081_a.sql", "082_b.sql"]
    assert got["edited_migrations"] == ["001_init.sql", "002_x.sql"]


def test_unknown_commit_counts_as_everything(capsys):
    assert change_scale.main(["0" * 40, "HEAD", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert (got["scale"], got["api"], got["web"]) == ("大", True, True)


def test_every_file_copied_into_the_api_image_triggers_a_deploy():
    """新檔加進 Dockerfile 卻沒加進分級表時，改了它也不會部署；在這裡就擋下。"""
    sources = [word for line in re.findall(r"^COPY (?!--from)(.+)$", (ROOT / "Dockerfile").read_text(), re.M)
               for word in line.split()[:-1]]
    assert "scripts/jobs.py" in sources and "ops/deploy/compose.yml" in sources
    for source in sources:
        if source == "README.md":  # 只是打包需要，不影響執行
            continue
        path = f"{source}/x.py" if (ROOT / source).is_dir() else source
        assert change_scale.classify([("M", path)])["api"], source


def test_moving_a_file_counts_on_both_ends(tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path, check=True,
                       capture_output=True)
    monkeypatch.chdir(tmp_path)
    git("init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n" * 20)
    git("add", ".")
    git("commit", "-qm", "1")
    (tmp_path / "docs").mkdir()
    git("mv", "src/a.py", "docs/a.py")
    git("commit", "-qm", "2")
    assert sorted(change_scale.changed_files("HEAD~1", "HEAD")) == [("A", "docs/a.py"), ("D", "src/a.py")]
