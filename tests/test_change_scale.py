"""#512 部署分級：哪些檔要部署、換哪一邊、migration 怎麼認。"""
from __future__ import annotations

import importlib.util
import os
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


def test_failed_comparison_is_an_error_not_an_answer(capsys):
    """比不出來時不能回「沒有 migration」。"""
    assert change_scale.main(["0" * 40, "HEAD", "--json"]) == 1
    assert capsys.readouterr().out == ""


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


# ---- CI 分級（.github/workflows/ci.yml）----

CI = (ROOT / ".github/workflows/ci.yml").read_text()
EVERYTHING = {"api", "full-tests", "web", "typecheck", "image-build"}


def jobs_run(outputs: dict[str, str]) -> set[str]:
    """照 ci.yml 寫的條件，看這組輸出會讓哪些工作跑。沒有輸出時 GitHub 給空字串。"""
    ran = set()
    for name in ("api", "web", "typecheck", "image-build"):
        block = re.split(r"\n  \S", CI.split(f"\n  {name}:\n")[1])[0]
        assert f"\n    name: {name}\n" in block and "\n    needs: changes\n" in block
        condition = re.search(r"\n    if: \$\{\{ (.+) \}\}\n", block)[1]
        parts = condition.split(" && ")
        assert parts[0] == "!cancelled()"  # 少了它，changes 失敗時後面會全部略過
        outs = [re.fullmatch(r"needs\.changes\.outputs\.(\w+) != 'false'", part)[1] for part in parts[1:]]
        if all(outputs.get(out, "") != "false" for out in outs):
            ran.add(name)
    if outputs.get("tests", "") != "false":
        ran.add("full-tests")
    return ran


@pytest.mark.parametrize(("paths", "expected"), [
    (["docs/a.md", ".wf/cpbl-local.md", "README.md"], {"api"}),
    (["web/src/app/page.tsx", "docs/a.md"], {"api", "web"}),
    (["web/src/lib/x.test.ts"], {"api", "web"}),
    (["web/package-lock.json"], {"api", "web", "image-build"}),
    (["src/cpbl/api/main.py"], {"api", "full-tests", "typecheck", "image-build"}),
    (["src/cpbl/api/main.py", "web/src/app/page.tsx"], EVERYTHING),
    (["migrations/082_b.sql"], {"api", "full-tests", "typecheck", "image-build"}),
    (["tests/test_x.py"], {"api", "full-tests"}),
    (["tests/deploy/scenarios.sh"], {"api", "full-tests", "image-build"}),
    (["ops/deploy/cpbl-deploy"], {"api", "full-tests", "image-build"}),
    ([".basedpyright/baseline.json"], {"api", "full-tests", "typecheck"}),
    ([".github/workflows/ci.yml"], EVERYTHING),
    (["scripts/change_scale.py"], EVERYTHING),
    (["沒列到的新目錄/x"], EVERYTHING),
    ([], EVERYTHING),
])
def test_ci_runs_only_what_the_change_needs(paths, expected):
    assert jobs_run({job: str(on).lower() for job, on in change_scale.ci_jobs(paths).items()}) == expected


def test_ci_runs_everything_when_the_comparison_fails(tmp_path):
    """取 ci.yml 的原文，在沒有前一版可比的目錄執行。"""
    script = CI.split("      - id: scale\n        run: |\n")[1].split("\n\n")[0]
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    output = tmp_path / "output"
    output.write_text("")
    done = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, capture_output=True, text=True,
                          env={**os.environ, "GITHUB_OUTPUT": str(output)})
    assert done.returncode != 0 and output.read_text() == ""
    assert jobs_run({}) == EVERYTHING


def test_ci_runs_only_for_pull_requests():
    """main 的 push 若又產生同名的 api／web，同一個 commit 會有兩份結論可能相反的必要檢查。"""
    assert "\non:\n  pull_request:\n\n" in CI
