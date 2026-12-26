"""#517：在 Mac 上執行 refresh-cpbl-prod.sh 一律拒絕，唯一例外是季後名單 ROSTER_ONLY=1。

全部在暫存副本＋假指令下跑；不連正式庫。平台以假 `uname` 決定，所以 Linux CI 也驗得到 Mac 的行為。
名單例外在 Mac 上照常運作，另見 tests/test_roster_only_mode.py（整檔以 Darwin 執行）。
"""
from __future__ import annotations

import platform
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from cpbl.rosters import sync

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/refresh-cpbl-prod.sh"
MARKER = "Library/Application Support/cpbl-analytics/mac-jobs-disabled"
STUBS = ("docker", "ssh", "scp", "rsync", "uv", "curl", "psql", "pg_dump", "python3", "git")

# 每個模式都給齊合法參數：被拒必須是因為平台，不是因為參數錯。
MODES = {
    "full": {},
    "detail": {"SKIP_SCRAPE": "1", "WITH_DETAIL": "1"},
    "daily": {"SKIP_SCRAPE": "1", "WITH_DETAIL": "1", "DAILY_DAY_TYPE": "full"},
    "lineup": {"LINEUP_ONLY": "1", "SKIP_SCRAPE": "1"},
    "results": {"POSTSEASON_RESULTS_ONLY": "1", "SKIP_SCRAPE": "1"},
    "boxpa": {"POSTSEASON_BOXPA_ONLY": "1", "SKIP_SCRAPE": "1", "POSTSEASON_BOXPA_GAMES": "2026-C-2"},
    "team-comparison": {"TEAM_COMPARISON_ONLY": "1", "SKIP_SCRAPE": "1"},
    "season-reopen": {"SEASON_REOPEN_ONLY": "1", "SKIP_SCRAPE": "1", "SEASON_REOPEN_ACTION": "apply",
                      "SEASON_REOPEN_ROWS": "major:2026"},
}


def _exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def _run(tmp_path: Path, *, uname: str | None = "echo Darwin", argv=(), marker=False, **extra):
    """回 (結果, 被呼叫的假指令, 多出來的檔案)。uname=None＝不放假 uname，用這台機器真的。"""
    scripts, bins, home = tmp_path / "repo/scripts", tmp_path / "bin", tmp_path / "home"
    for d in (scripts, bins, home):
        d.mkdir(parents=True)
    script = scripts / SCRIPT.name
    shutil.copy(SCRIPT, script)
    calls = tmp_path / "calls.txt"
    calls.touch()
    record = f'#!/bin/sh\necho "$(basename "$0") $*" >> "{calls}"\nexit 99\n'
    for name in STUBS:
        _exec(bins / name, record)
    _exec(scripts / "backup-prod-db.sh", record)
    if uname is not None:
        _exec(bins / "uname", f"#!/bin/sh\n{uname}\n")
    if marker:
        (home / MARKER).parent.mkdir(parents=True)
        (home / MARKER).touch()
    env = {"PATH": f"{bins}:/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(tmp_path),
           "VPS": "refused.invalid", "LOCAL_DB": "refused-db.invalid", "DEPLOY_PATH": "/not-a-deploy-path",
           "API_INFO_URL": "https://refused.invalid/api/info",
           "BACKUP_DIR": str(tmp_path / "own-backups"), "BOXPA_MANIFEST": str(tmp_path / "manifest.json"), **extra}
    before = set(tmp_path.rglob("*"))
    result = subprocess.run(["/bin/bash", str(script), *argv], env=env, capture_output=True, text=True,
                            timeout=20, stdin=subprocess.DEVNULL, check=False)
    return result, calls.read_text().splitlines(), set(tmp_path.rglob("*")) - before


def _assert_refused(run) -> None:
    result, calls, created = run
    assert result.returncode == 78, (result.stdout, result.stderr)
    assert "ROSTER_ONLY=1" in result.stderr and "CPBL_MAC_RESCUE" in result.stderr
    assert result.stdout == "" and calls == [] and created == set()


@pytest.mark.parametrize("extra", [{}, {"REFRESH_TRIGGER": "launchd"}, {"CPBL_MAC_RESCUE": "1"},
                                   {"CPBL_MAC_RESCUE": "1", "REFRESH_TRIGGER": "launchd"}],
                         ids=["manual", "launchd", "rescue", "rescue-launchd"])
@pytest.mark.parametrize("mode", MODES)
def test_mac_refuses_every_mode_before_any_side_effect(tmp_path, mode, extra):
    _assert_refused(_run(tmp_path, **MODES[mode], **extra))


@pytest.mark.parametrize("value", ["", "0", "yes", " 1", "11"])
def test_only_exact_roster_flag_is_the_exception(tmp_path, value):
    _assert_refused(_run(tmp_path, ROSTER_ONLY=value, SKIP_SCRAPE="1"))


@pytest.mark.parametrize("uname", ["exit 1", ":", "echo FreeBSD", "echo linux"])
def test_unknown_platform_is_refused(tmp_path, uname):
    _assert_refused(_run(tmp_path, uname=uname))


@pytest.mark.skipif(platform.system() != "Darwin", reason="只有在真的 Mac 上才驗得到真 uname")
def test_real_mac_refuses_without_any_stubbed_platform(tmp_path):
    _assert_refused(_run(tmp_path, uname=None))


@pytest.mark.parametrize("mode", MODES)
def test_same_invocations_get_past_the_guard_on_linux(tmp_path, mode):
    """負控：同樣的呼叫在 Linux 會往下跑到假指令，證明上面的拒絕來自平台判斷。"""
    result, calls, _ = _run(tmp_path, uname="echo Linux", **MODES[mode])
    assert result.returncode != 78, result.stderr
    assert calls, "沒有任何假指令被呼叫，無法證明真的過了守衛"


@pytest.mark.parametrize("mode", [m for m in MODES if m not in ("full", "daily")])
def test_roster_exception_cannot_carry_another_mode(tmp_path, mode):
    result, calls, created = _run(tmp_path, **{**MODES[mode], "ROSTER_ONLY": "1", "SKIP_SCRAPE": "1"})
    assert result.returncode == 64, result.stderr
    assert calls == [] and created == set()


@pytest.mark.parametrize("rescue", [False, True])
def test_marker_still_applies_to_the_roster_exception(tmp_path, rescue):
    """停用標記存在時，名單也要救援變數才放行（原行為）；放行後第一步是名單比對。"""
    result, calls, _ = _run(tmp_path, marker=True, ROSTER_ONLY="1", SKIP_SCRAPE="1",
                            **({"CPBL_MAC_RESCUE": "1"} if rescue else {}))
    if rescue:
        assert result.returncode != 78 and calls
    else:
        assert result.returncode == 78 and calls == []


def test_help_still_works_on_mac(tmp_path):
    result, calls, created = _run(tmp_path, argv=("--help",))
    assert result.returncode == 0 and calls == [] and created == set()
    assert "在 Mac 上執行一律拒絕" in result.stdout and "ROSTER_ONLY=1" in result.stdout


def test_roster_sync_writes_exactly_the_three_roster_tables():
    script = sync.apply_script({"rosters": [], "members": [], "revisions": []})
    assert set(re.findall(r"INSERT INTO\s+(\S+)", script)) == {
        "cpbl.series_roster", "cpbl.series_roster_member", "cpbl.roster_annotation_revision"}
    assert not re.search(r"\b(UPDATE|DELETE|TRUNCATE|ALTER)\b", script)
