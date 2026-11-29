"""#469 Runbook〈首次安裝與回復程序〉的單步 shell 指令：以替身指令實跑，守兩種形狀（審核第 4 輪 finding 1、2）。

1. **前面的失敗被後面的成功蓋掉**：關鍵指令以 ``;`` 接續時，停用或停止失敗整條仍回 0、輸出與成功相同。
   守法：每個標了 ``# runbook:<名>`` 的區塊，讓其中任一關鍵指令「安靜地」退出 1（不印任何錯誤），
   整條必須非零、不印結尾標記、之後的指令一個都不執行。
2. **判讀還沒確認就送出下一個改變狀態的動作**：備份核對與回復交易（或 unit 核對與安裝、停寫確認與刪 unit）
   串在同一條指令，核對結果要等整條跑完才由人判讀。守法：核對區塊（``step3a``、``r1a``、``r2a``）
   即使全部成功，也不會呼叫它把關的寫入（``install``、``rm``、``daemon-reload``、``PSQL``／psql）。

替身只記錄呼叫並依 ``FAIL`` 環境變數安靜失敗；不碰 ``/etc``、不連 DB、不連 VPS。
**沒驗到**：真實 systemd、Docker、``sha256sum``、psql 在 VPS 上的行為（N4）。步驟 0 用真的 ``git``／``shasum``。
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = ROOT / "docs" / "AI_RUNBOOK.md"
SECTION_HEAD = "#### 首次安裝與回復程序（#469 WP3"
VPS_REPO = "/opt/personal-website/apps/subprojects/cpbl-analytics"
EMPTY_SHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
UNITS = ("cpbl469-champion-autofill.service", "cpbl469-champion-autofill.timer")

# 區塊名 → (結尾標記, 依序會被呼叫的關鍵指令；任一安靜失敗都必須讓整條停下)
GUARDED = {
    "step3a": ("STEP3A-CHECKED", ["ls", "sha256sum"]),
    "step3b": ("STEP3B-INSTALLED", ["install", "daemon-reload", "show"]),
    "r1a": ("R1A-STOPPED", ["disable", "stop", "show"]),
    "r1b": ("R1B-REMOVED", ["rm", "daemon-reload", "show"]),
    "r2a": ("R2A-CHECKED", ["mkdir", "cp", "sha256sum", "wc"]),
}
# 核對區塊 → 它把關、因此⛔ 不得出現在同一條指令裡的寫入
GATE_MUST_NOT_CALL = {
    "step3a": {"install", "daemon-reload", "rm", "PSQL", "psql"},
    "r1a": {"rm", "daemon-reload", "PSQL", "psql"},
    "r2a": {"PSQL", "psql", "rm"},
}


def _section() -> str:
    text = RUNBOOK.read_text(encoding="utf-8")
    start = text.index(SECTION_HEAD)
    return text[start:text.index("\n### ", start)]


_BLOCK_RE = re.compile(r"^(?P<indent>[ \t]*)```bash\n(?P<body>.*?)^(?P=indent)```[ \t]*$", re.M | re.S)


def shell_blocks() -> dict[str, str]:
    """``# runbook:<名>`` 開頭的 bash 區塊 → 指令本體（標記行不送出，所以去掉）。"""
    blocks: dict[str, str] = {}
    for m in _BLOCK_RE.finditer(_section()):
        indent = m.group("indent")
        lines = [ln[len(indent):] if ln.startswith(indent) else ln for ln in m.group("body").splitlines()]
        head = re.fullmatch(r"# runbook:(?P<name>[a-z0-9-]+)", lines[0])
        if not head:
            continue
        assert head.group("name") not in blocks, f"重複的區塊 {head.group('name')}"
        body = [ln for ln in lines[1:] if ln.strip()]
        assert len(body) == 1, f"{head.group('name')} 必須是一條指令：{body!r}"
        blocks[head.group("name")] = body[0]
    return blocks


# =========================================================================== 替身

_STUB_COMMON = """#!/usr/bin/env bash
log() { printf '%s\\n' "$*" >> "$LOG"; }
fail_if() { if [ "$FAIL" = "$1" ]; then exit 1; fi; }
"""

STUBS = {
    "systemctl": _STUB_COMMON + r"""
log "systemctl $*"
case "$1" in
  disable|stop|daemon-reload) fail_if "$1"; exit 0 ;;
  show)
    fail_if show
    shift; props=(); units=()
    while [ $# -gt 0 ]; do if [ "$1" = -p ]; then props+=("$2"); shift 2; else units+=("$1"); shift; fi; done
    for u in "${units[@]}"; do
      for p in "${props[@]}"; do
        case "$p" in
          Id) echo "Id=$u" ;;
          ActiveState) echo "ActiveState=inactive" ;;
          LoadState) echo "LoadState=${LOADSTATE:-not-found}" ;;
          UnitFileState) echo "UnitFileState=disabled" ;;
        esac
      done
      echo
    done ;;
  *) exit 2 ;;
esac
""",
    "docker": _STUB_COMMON + r"""
log "docker $*"
case "$1" in
  top)
    if [ -n "$NO_CONTAINER" ]; then echo "Error: No such container: $2" >&2; exit 1; fi
    fail_if top; echo "PID ARGS"; echo "1 /usr/local/bin/uvicorn cpbl.api.main:app" ;;
  cp) fail_if cp ;;
  exec)
    shift
    while [ "${1#-}" != "$1" ]; do if [ "$1" = -w ]; then shift 2; else shift; fi; done
    shift  # 容器名
    case "$1" in
      mkdir) log mkdir; fail_if mkdir ;;
      sha256sum) log sha256sum; fail_if sha256sum; while read -r _h f; do [ -n "$f" ] && echo "$f: OK"; done ;;
      wc) log wc; fail_if wc; shift 2; for f in "$@"; do echo "36 $f"; done ;;
      psql) log psql ;;
      *) exit 2 ;;
    esac ;;
  *) exit 2 ;;
esac
exit 0
""",
    "sha256sum": _STUB_COMMON + r"""
log sha256sum; fail_if sha256sum
while read -r _h f; do [ -n "$f" ] && echo "$f: OK"; done
exit 0
""",
    "install": _STUB_COMMON + 'log "install $*"; fail_if install\n',
    "rm": _STUB_COMMON + 'log "rm $*"; fail_if rm\n',
    "ls": _STUB_COMMON + 'log "ls $*"; fail_if ls; for f in "$@"; do [ "${f#-}" = "$f" ] && echo "-rw-r--r-- 1 root root 1 $f"; done; exit 0\n',
    "PSQL": _STUB_COMMON + 'log PSQL\n',
}


@pytest.fixture()
def standin(tmp_path):
    """回傳 run(名, fail=None, **env) → (rc, stdout, 呼叫紀錄)。"""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in STUBS.items():
        p = bindir / name
        p.write_text(body)
        p.chmod(0o755)
    vps_dir = tmp_path / "vps-repo" / "ops" / "vps"
    vps_dir.mkdir(parents=True)
    for unit in UNITS:
        (vps_dir / unit).write_text("x\n")
    log = tmp_path / "calls.log"
    blocks = shell_blocks()

    def run(name: str, fail: str | None = None, **extra: str):
        cmd = fill(blocks[name]).replace(VPS_REPO, str(tmp_path / "vps-repo"))
        log.write_text("")
        env = {"PATH": f"{bindir}:{os.environ['PATH']}", "LOG": str(log), "FAIL": fail or "", **extra}
        r = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True, text=True, cwd=ROOT)
        return r.returncode, r.stdout, log.read_text().splitlines()

    return run


def fill(cmd: str) -> str:
    cmd = re.sub(r"<[^<>]*sha256>", "0" * 64, cmd)
    cmd = cmd.replace("<ts2>", "t2").replace("<ts>", "t1").replace("<SHA>", "HEAD")
    assert "<" not in cmd, f"還有沒換掉的佔位：{cmd}"
    return cmd


def _called(calls: list[str], op: str) -> bool:
    return any(re.search(rf"(^|\s){re.escape(op)}(\s|$)", c) for c in calls)


# =========================================================================== 結構

def test_guarded_blocks_are_exactly_these():
    assert sorted(shell_blocks()) == sorted([*GUARDED, "step0"])


def test_no_semicolon_chaining_except_explicit_exit_code_echo():
    """形狀 1：除了 ``; echo "<名>-rc=$?"`` 這種把退出碼印出來的寫法，區塊內不得以 ``;`` 接續指令。"""
    for name, cmd in shell_blocks().items():
        stripped = re.sub(r'; echo "[a-z0-9-]+-rc=\$\?";', "", cmd)
        assert ";" not in stripped, (name, cmd)


def test_r2b_is_a_separate_command_after_r2a():
    """形狀 2：回復交易（``PSQL`` stdin＝``wp3-r2``）是 R2b 自己一條，R2a 不含它。"""
    section = _section()
    r2a_at = section.index("# runbook:r2a")
    r2b_at = section.index("R2b（DB 連線 1；只在 R2a 通過後送）：VPS 指令＝`PSQL`")
    assert r2a_at < r2b_at < section.index("-- runbook:wp3-r2")
    assert "PSQL" not in shell_blocks()["r2a"] and "psql" not in shell_blocks()["r2a"]


# =========================================================================== 替身實跑

@pytest.mark.parametrize("name", list(GUARDED))
def test_block_succeeds_and_prints_end_marker(standin, name):
    rc, out, calls = standin(name)
    marker, ops = GUARDED[name]
    assert rc == 0, (name, out)
    assert marker in out.splitlines(), (name, out)
    for op in ops:
        assert _called(calls, op), (name, op, calls)


@pytest.mark.parametrize(("name", "op"), [(n, op) for n, (_m, ops) in GUARDED.items() for op in ops])
def test_quiet_failure_of_any_key_command_stops_the_whole_command(standin, name, op):
    """形狀 1：關鍵指令安靜退出 1（不印錯誤）⇒ 整條非零、沒有結尾標記、後面的關鍵指令都沒被呼叫。"""
    rc, out, calls = standin(name, fail=op)
    marker, ops = GUARDED[name]
    assert rc != 0, (name, op, out)
    assert marker not in out, (name, op, out)
    for later in ops[ops.index(op) + 1:]:
        assert not _called(calls, later), (name, op, later, calls)
    if name == "r1a":  # 停用或停止失敗時連程序查詢都不跑：輸出不會「看起來像通過」
        assert not _called(calls, "top"), calls


@pytest.mark.parametrize("name", list(GATE_MUST_NOT_CALL))
def test_check_blocks_never_send_the_write_they_gate(standin, name):
    """形狀 2：核對全部成功時也不會送出它把關的寫入——寫入要等執行者判讀後另一條指令送。"""
    rc, _out, calls = standin(name)
    assert rc == 0
    for op in GATE_MUST_NOT_CALL[name]:
        assert not _called(calls, op), (name, op, calls)


def test_r1a_reports_docker_top_exit_code_when_container_is_missing(standin):
    rc, out, _calls = standin("r1a", NO_CONTAINER="1")
    assert rc == 0 and "R1A-STOPPED" in out and "docker-top-rc=1" in out.splitlines()
    rc, out, _calls = standin("r1a")
    assert "docker-top-rc=0" in out.splitlines()


def test_step0_hashes_the_unit_files_and_fails_on_a_bad_sha():
    cmd = shell_blocks()["step0"]
    good = subprocess.run(["bash", "-c", fill(cmd)], cwd=ROOT, capture_output=True, text=True)
    assert good.returncode == 0, good.stderr
    want = [hashlib.sha256(subprocess.run(["git", "show", f"HEAD:ops/vps/{u}"], cwd=ROOT, capture_output=True,
                                          check=True).stdout).hexdigest() + "  -" for u in UNITS]
    assert good.stdout.splitlines() == want
    assert EMPTY_SHA256 not in good.stdout

    bad = subprocess.run(["bash", "-c", cmd.replace("<SHA>", "0" * 40)], cwd=ROOT, capture_output=True, text=True)
    assert bad.returncode != 0
