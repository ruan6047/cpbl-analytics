"""#512 deploy.yml 的判斷：取工作流程原文，用假的主機、網站與 git 執行。不連任何真的東西。"""
from __future__ import annotations

import json
import os
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
A, B = "a" * 40, "b" * 40


def step(name: str) -> str:
    text = (ROOT / ".github/workflows/deploy.yml").read_text()
    block = text.split(f"      - name: {name}\n")[1].split("\n      - ")[0]
    return textwrap.dedent(block.split("        run: |\n")[1])


@pytest.fixture
def shell(tmp_path):
    """回傳 run(步驟名, 主機現況, 假指令, 環境變數) → (結束碼, 輸出)。"""
    def run(name, status, fakes=None, **env):
        (tmp_path / "bin").mkdir(exist_ok=True)
        for command, body in {"sleep": "", **(fakes or {})}.items():
            path = tmp_path / "bin" / command
            path.write_text(f"#!/bin/bash\n{body}\n")
            path.chmod(0o755)
        (tmp_path / "status.json").write_text(json.dumps(status))
        (tmp_path / "output").write_text("")
        done = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step(name)], cwd=tmp_path, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "PATH": f"{tmp_path}/bin:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path),
                 "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"), "GITHUB_OUTPUT": str(tmp_path / "output"),
                 "GITHUB_RUN_ID": "1", "SITE": "https://example.test", "GH_TOKEN": "x", "T": str(tmp_path), **env})
        return done.returncode, done.stdout
    return run


# ---- 決定要更新什麼 ----

@pytest.fixture
def plan(shell, tmp_path):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=tmp_path,
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(path):
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("x")
        git("add", path)
        git("commit", "-qm", path)
        return git("rev-parse", "HEAD")

    git("init", "-q")
    (tmp_path / "scripts").symlink_to(ROOT / "scripts")
    versions = {name: commit(path) for name, path in (
        ("old", "migrations/081_a.sql"), ("sql", "migrations/082_b.sql"), ("web", "web/src/a.tsx"), ("docs", "docs/a.md"))}
    git("update-ref", "refs/remotes/origin/main", "HEAD")

    def run(live, *, fakes=None, busy=False, closed=False, **env):
        status = {"api": versions.get(live), "web": versions.get(live), "busy": busy, "closed_window": closed}
        code, out = shell("決定要更新什麼", status, fakes,
                          **{"WANT": "", "BASE": "", "ALLOW_MIGRATION": "false",
                             **{key: versions.get(value, value) for key, value in env.items()}})
        return code, out, dict(line.split("=", 1) for line in (tmp_path / "output").read_text().splitlines())
    run.versions = versions
    return run


def test_only_the_side_that_changed_is_deployed(plan):
    code, out, got = plan("sql", closed=True)  # 只換前端，不受更新時段限制
    assert code == 0, out
    assert (got["go"], got["api"], got["web"], got["migrations"]) == ("true", "-", plan.versions["docs"], "")


def test_nothing_to_deploy(plan):
    code, out, got = plan("web")
    assert (code, got) == (0, {}) and "不必部署" in out


def test_migration_needs_permission(plan):
    code, out, got = plan("old")
    assert (code, got) == (1, {}) and "082_b.sql" in out and "allow_migration" in out
    assert plan("old", ALLOW_MIGRATION="true")[2]["migrations"] == "082_b.sql"


def test_failed_git_diff_stops_instead_of_meaning_no_migration(plan):
    """祖先關係查得到，但比對差異失敗。"""
    real = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()
    code, out, got = plan("old", ALLOW_MIGRATION="true",
                          fakes={"git": f'[[ $1 != diff ]] || {{ echo broken >&2; exit 128; }}\nexec {real} "$@"'})
    assert (code, got) == (1, {}) and "沒有更新：比不出" in out


@pytest.mark.parametrize(("live", "options", "says"), [
    ("docs", {"WANT": "web"}, "比線上舊"),
    ("web", {"WANT": "abc"}, "40 碼"),
    ("sql", {"busy": True}, "正在部署"),
    ("old", {"ALLOW_MIGRATION": "true", "closed": True}, "更新時段"),
    (None, {}, "請在 base 填"),
])
def test_other_reasons_to_stop(plan, live, options, says):
    code, out, got = plan(live, **options)
    assert (code, got) == (1, {}) and says in out


def test_first_switch_replaces_both(plan):
    got = plan(None, BASE="web")[2]
    assert got["api"] == got["web"] == plan.versions["docs"]


# ---- 主機換版並從外部核對 ----

HOST = r"""
[[ $2 == status ]] || cat > /dev/null
echo "$2" >> "$T/sent"
case $2 in
  status) at=2; [[ $LOST != nothing ]] || at=1
    echo "{\"busy\":false,\"last\":{\"at\":$at,\"status\":\"updated\",\"step\":\"完成\",\"message\":\"m\",\"api\":\"$A\",\"web\":\"$B\"}}" ;;
  deploy*) [[ -z $LOST ]] || exit 255
    echo "{\"status\":\"$SAYS\",\"step\":\"等寫入鎖\",\"message\":\"主機說的話\",\"at\":2,\"api\":\"$A\",\"web\":\"$B\"}" ;;
  rollback*) echo '{"status":"updated","step":"完成","message":"m","at":3,"api":null,"web":null}' ;;
esac
"""
SITE = r"""
broken() { [[ -n $BROKEN ]] && { [[ $BROKEN == always ]] || ! grep -q rollback "$T/sent"; }; }
case "$*" in
  */api/info*) if [[ $BROKEN == http-500 ]]; then [[ $* == *-fsS* ]] && exit 22; echo '{"version":"0.1.0"}'; exit; fi
    if broken; then exit 22; fi; echo "{\"version\":\"$A\"}" ;;
  */version.txt*) echo "$B" ;;
  *) printf 200 ;;
esac
"""


@pytest.fixture
def host(shell, tmp_path):
    def run(mode="deploy", *, status=None, **env):
        (tmp_path / "sent").write_text("")
        code, out = shell("主機換版並從外部核對", status or {"api": "c" * 40, "web": None, "last": {"at": 1}},
                          {"ssh": HOST, "curl": SITE},
                          **{"MODE": mode, "API": A, "WEB": "-", "MIGRATIONS": "", "A": A, "B": B, "LOST": "",
                             "SAYS": "updated", "BROKEN": "", **env})
        return code, out, [line for line in (tmp_path / "sent").read_text().splitlines() if line != "status"]
    return run


def test_success(host):
    assert host(MIGRATIONS="082_b.sql")[::2] == (0, [f"deploy {A} - 082_b.sql"])
    assert host("restart")[::2] == (0, ["deploy - -"])
    assert host("rollback")[::2] == (0, [f"rollback {'c' * 40} -"])


def test_host_refusal_says_where_it_stopped(host):
    code, out, _ = host(SAYS="not_changed")
    assert code == 1 and "停在「等寫入鎖」：主機說的話" in out


def test_lost_connection_asks_for_the_result(host):
    assert host(LOST="connection")[0] == 0
    code, out, _ = host(LOST="nothing")
    assert code == 1 and "主機沒有收到指令" in out


def test_site_broken_from_outside_rolls_back(host):
    code, out, sent = host(BROKEN="until-rollback")
    assert sent == [f"deploy {A} -", f"rollback {A} {B}"]
    assert code == 1 and "已自動換回上一版" in out
    assert host(BROKEN="until-rollback", LOST="connection")[::2] == (1, sent)  # 斷線後才取到結果也一樣
    code, out, _ = host(BROKEN="always")
    assert code == 1 and "退回後仍沒恢復正常" in out and "主機回報：m" in out and "可能停擺" not in out


def test_rollback_to_the_old_site_needs_a_successful_response(host):
    """主站舊版沒有版本可比，但 /api/info 回 HTTP 500 不能當成正常。"""
    code, out, _ = host("rollback", BROKEN="http-500")
    assert code == 1 and "從外面看不對" in out


def test_restart_never_rolls_back_to_another_version(host):
    code, out, sent = host("restart", BROKEN="always")
    assert (code, sent) == (1, ["deploy - -"]) and "從外面看不對" in out

