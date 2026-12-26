"""#284 E19：refresh-cpbl-prod.sh ROSTER_ONLY=1 的 mock harness；假 ssh／docker／uv／backup，絕不連真生產。

ROSTER_SCRIPT 指向要驗的 refresh-cpbl-prod.sh（預設 repo 內那支）。
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = Path(os.environ.get("ROSTER_SCRIPT", ROOT / "scripts/refresh-cpbl-prod.sh"))

SHIM = r"""#!/usr/bin/env python3
import json,os,pathlib,sys
name=pathlib.Path(sys.argv[0]).name
with open(os.environ["R_CALLS"],"a") as f:f.write(json.dumps([name,*sys.argv[1:]])+"\n")
mode=os.environ.get("R_MODE","insert")
if name=="uv" and sys.argv[1:4]==["run","python","-m"] and sys.argv[4]=="cpbl.rosters.sync":
    action=sys.argv[5]
    if action=="plan":
        if mode=="reject": print("✗ 內容不同",file=sys.stderr); raise SystemExit(70)
        if mode=="notable": raise SystemExit(69)
        print("ROSTER_SYNC_PLAN="+("no-change" if mode=="nochange" else "insert-pending"))
    elif action=="apply":
        print("ROSTER_SYNC_PLAN=insert-pending"); print("ROSTER_SYNC_RECONCILE=ok")
    else: raise SystemExit(99)
else: raise SystemExit(99)
"""


def harness(tmp_path, mode="insert", platform="Darwin", **extra):
    # #517：名單是 Mac 上唯一放行的模式，故整檔預設以假 `uname`＝Darwin 執行。
    scripts = tmp_path / "repo/scripts"
    scripts.mkdir(parents=True)
    script = scripts / "refresh-cpbl-prod.sh"
    shutil.copy(SCRIPT, script)
    calls = tmp_path / "calls.jsonl"
    backup = scripts / "backup-prod-db.sh"
    backup.write_text('#!/bin/sh\necho "[\\"backup\\",\\"$BACKUP_DIR\\",\\"$BACKUP_KEEP\\"]" >> "$R_CALLS"\n'
                      '[ "${R_BACKUP_FAIL:-}" != 1 ] || exit 9\necho /fixture-backup.sql.gz\n')
    backup.chmod(0o755)
    bins = tmp_path / "bin"
    bins.mkdir()
    for name in ["docker", "ssh", "uv", "curl"]:
        (bins / name).write_text(SHIM)
        (bins / name).chmod(0o755)
    (bins / "uname").write_text(f"#!/bin/sh\necho {platform}\n")
    (bins / "uname").chmod(0o755)
    env = {**os.environ, "PATH": f"{bins}{os.pathsep}{os.environ['PATH']}",
           "LOCAL_DB": "r-fixture-db.invalid", "VPS": "r-fixture.invalid",
           "DEPLOY_PATH": "/not-a-deploy-path", "API_INFO_URL": "https://r-fixture.invalid/info",
           "ROSTER_ONLY": "1", "SKIP_SCRAPE": "1", "BACKUP_DIR": str(tmp_path / "roster-backups"),
           "R_CALLS": str(calls), "R_MODE": mode, **extra}
    r = subprocess.run(["bash", str(script)], env=env, capture_output=True, text=True, timeout=20)
    actions = [json.loads(ln) for ln in calls.read_text().splitlines()] if calls.exists() else []
    return r, actions


def _sync_calls(actions):
    return [a for a in actions if a[0] == "uv"]


def test_insert_pending_backs_up_then_applies_only_roster_sync(tmp_path):
    r, actions = harness(tmp_path)
    assert r.returncode == 0, r.stderr
    assert [a[0] for a in actions] == ["uv", "backup", "uv"]
    assert [a[5] for a in _sync_calls(actions)] == ["plan", "apply"]
    assert actions[1][1].endswith("roster-backups") and actions[1][2] == "3"
    flat = json.dumps(actions, ensure_ascii=False)
    for banned in ("cpbl-scrape", "cpbl-build-features", "cpbl-train", "migrate", "sync_table",
                   "pg_dump", "refresh-marker", "game_features"):
        assert banned not in flat
    plan = _sync_calls(actions)[0]
    local = plan[plan.index("--local-psql") + 1]
    target = plan[plan.index("--target-psql") + 1]
    assert local == "docker exec -i r-fixture-db.invalid psql -U cpbl -d cpbl"
    argv = shlex.split(target)
    assert argv[:4] == ["ssh", "-o", "BatchMode=yes", "r-fixture.invalid"]
    assert argv[4] == ('cd /not-a-deploy-path && set -a && . ./.env && docker exec -i prod_pg '
                       'psql -U "$DB_USER" -d "$DB_NAME"')


def test_no_change_skips_backup_and_write(tmp_path):
    r, actions = harness(tmp_path, mode="nochange")
    assert r.returncode == 0 and "無變更" in r.stdout
    assert [a[0] for a in actions] == ["uv"] and actions[0][5] == "plan"


@pytest.mark.parametrize(("mode", "code"), [("reject", 70), ("notable", 69)])
def test_reject_or_missing_table_stops_before_backup(tmp_path, mode, code):
    r, actions = harness(tmp_path, mode=mode)
    assert r.returncode == code
    assert [a[0] for a in actions] == ["uv"]


def test_backup_failure_stops_before_write(tmp_path):
    r, actions = harness(tmp_path, R_BACKUP_FAIL="1")
    assert r.returncode != 0
    assert [a[0] for a in actions] == ["uv", "backup"]


@pytest.mark.parametrize("extra", [
    {"SKIP_SCRAPE": ""}, {"ROSTER_ONLY": "yes", "platform": "Linux"}, {"WITH_DETAIL": "1"}, {"LINEUP_ONLY": "1"},
    {"POSTSEASON_RESULTS_ONLY": "1"}, {"BACKUP_DIR": ""},
])
def test_guards_exit_64_without_side_effects(tmp_path, extra):
    r, actions = harness(tmp_path, **extra)
    assert r.returncode == 64, (extra, r.stdout, r.stderr)
    assert actions == []


def test_default_backup_dir_rejected(tmp_path):
    r, actions = harness(tmp_path, BACKUP_DIR=f"{os.environ['HOME']}/Library/Application Support/cpbl-analytics/backups")
    assert r.returncode == 64 and actions == []


DAILY = "Library/Application Support/cpbl-analytics/backups"


@pytest.mark.parametrize("variant", ["{d}/", "{d}/.", "{d}//", "{d}/../backups", "{link}", "{link}/"])
def test_equivalent_daily_backup_paths_rejected(tmp_path, variant):
    """#284 R1 F1 負控制：字串不同但實際是每日鏈目錄（會被輪替刪檔）一律 64、零副作用。"""
    home = tmp_path / "home"
    daily = home / DAILY
    daily.mkdir(parents=True)
    link = tmp_path / "alias-of-daily"
    link.symlink_to(daily)
    backup_dir = variant.format(d=daily, link=link)
    r, actions = harness(tmp_path, HOME=str(home), BACKUP_DIR=backup_dir)
    assert r.returncode == 64, (backup_dir, r.stdout, r.stderr)
    assert actions == []


@pytest.mark.parametrize("backup_dir", ["roster-backups", "./roster-backups"])
def test_relative_backup_dir_rejected(tmp_path, backup_dir):
    r, actions = harness(tmp_path, BACKUP_DIR=backup_dir)
    assert r.returncode == 64 and actions == []


def test_backup_receives_canonical_dir(tmp_path):
    r, actions = harness(tmp_path, BACKUP_DIR=f"{tmp_path}/roster-backups/./")
    assert r.returncode == 0, r.stderr
    assert actions[1][0] == "backup"
    assert actions[1][1] == os.path.realpath(tmp_path / "roster-backups")


def test_two_roster_scopes_pass_unchanged_to_plan_and_atomic_apply(tmp_path):
    scopes = "2026:C:AAA011,2026:C:ACN011"
    r, actions = harness(tmp_path, ROSTER_SCOPES=scopes)
    assert r.returncode == 0, r.stderr
    for call in _sync_calls(actions):
        indexes = [i for i, arg in enumerate(call) if arg == "--scope"]
        assert [call[i + 1] for i in indexes] == scopes.split(",")


@pytest.mark.parametrize("scopes", ["2026:C:AAA011", "2026:C:AAA011,2026:C:AAA011",
    "2026:A:AAA011,2026:C:ACN011", "2026:C:AAA011,2026:C:ACN011,",
    "2026:C:AAA011,2026:C:ACN011,2026:E:ADD011", "2026:C:AAA011, 2026:C:ACN011"])
def test_bad_scope_allowlist_stops_before_any_external_action(tmp_path, scopes):
    r, actions = harness(tmp_path, ROSTER_SCOPES=scopes)
    assert r.returncode == 64 and actions == []


def test_roster_scope_does_not_change_non_roster_mode(tmp_path):
    # 要在 Linux 比：Mac 兩邊都會先被 #517 拒絕，相等就沒有意義。
    r, actions = harness(tmp_path / "scoped", platform="Linux", ROSTER_ONLY="",
                         ROSTER_SCOPES="2026:C:AAA011,2026:C:ACN011")
    baseline, original = harness(tmp_path / "baseline", platform="Linux", ROSTER_ONLY="", ROSTER_SCOPES="")
    assert r.returncode == baseline.returncode and actions == original and original


@pytest.mark.parametrize("mode", ["nochange", "notable"])
def test_scoped_no_change_or_missing_v2_schema_never_backs_up(tmp_path, mode):
    r, actions = harness(tmp_path, mode=mode, ROSTER_SCOPES="2026:C:AAA011,2026:C:ACN011")
    assert r.returncode == (0 if mode == "nochange" else 69)
    assert [a[0] for a in actions] == ["uv"]


@pytest.mark.parametrize("other", ["TEAM_COMPARISON_ONLY", "LINEUP_ONLY", "POSTSEASON_RESULTS_ONLY"])
def test_scoped_mode_remains_exclusive(tmp_path, other):
    r, actions = harness(tmp_path, ROSTER_SCOPES="2026:C:AAA011,2026:C:ACN011", **{other: "1"})
    assert r.returncode == 64 and actions == []
