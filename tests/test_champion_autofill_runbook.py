"""#469 Runbook〈首次安裝與回復程序〉的停止點與回復條件（審核第 1 輪 finding 2／3、第 2 輪 finding 1–4）。

第 2 輪三項被判「同一根因仍在」：**檢查指令本身失敗（非零、輸出為空、檔案不在、``docker exec`` 失敗）時被當成通過**。
上一輪只修了審核者舉出的那幾個實例，所以這一版改的是寫法，守衛也照寫法與窮舉兩層檢查：

1. 靜態寫法規則（``test_shell_rule_*``）：⛔ ``|| true``／``2>/dev/null``／``test -z``；``$(…)`` 只能是單獨賦值；
   ``if``／``while`` 條件只放 ``[ … ]``；``||`` 後只接 ``stop``；每個 ``case`` 都有 ``*) stop``。
2. 逐呼叫失敗注入（``test_every_single_call_failure_blocks_the_step``）：先跑一次正常路徑記下該步每一次外部呼叫，
   再對**每一次**呼叫各注入一次「非零退出」（外部系統的呼叫另注入「成功但沒輸出」），該步都不得印出 ``PASS``、
   不得寫出通過標記。這是根因的窮舉檢查，不依賴想得到哪些失敗情境。
3. 審核者重現過的情境逐一點名（``test_reviewer_r2_*``）。

替身：docker／systemctl／journalctl／install／psql（``pg``）換成 shell 函式；awk／cat／wc／cmp／sha256sum 等真工具
包一層只做計數與注入。⛔ 不連 VPS、不連 DB、不執行任何 ``cpbl-*`` 入口；只在暫存目錄寫檔。
R2／R3 的 psql ``\\if`` 交易邏輯需要真 PostgreSQL，本檔只做靜態檢查（未實跑）。
"""

from __future__ import annotations

import ast
import functools
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from cpbl.ingest import championships as ch

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNBOOK = REPO_ROOT / "docs" / "AI_RUNBOOK.md"
SECTION_HEAD = "### 新球季冠軍自動補列（#469）"
INSTALL = [f"WP3-{n}" for n in range(7)]
ROLLBACK = [f"ROLLBACK-{n}" for n in range(1, 5)]
STEPS = INSTALL[1:] + ROLLBACK
# 每步的通過標記（上一步的標記＝下一步的第一個檢查）。
MARKERS = {"WP3-1": "1-backup.ok", "WP3-2": "2-entry.ok", "WP3-3": "3-units.ok", "WP3-4": "4-run.ok",
           "WP3-5": "5-readback.ok", "WP3-6": "6-timer.ok", "ROLLBACK-1": "r1-stopped.ok",
           "ROLLBACK-2": "r2-deleted.ok", "ROLLBACK-3": "r3-members.ok", "ROLLBACK-4": "r4-verified.ok"}
GATES = {"WP3-2": "1-backup.ok", "WP3-3": "2-entry.ok", "WP3-4": "3-units.ok", "WP3-5": "4-run.ok",
         "WP3-6": "5-readback.ok", "ROLLBACK-1": "1-backup.ok", "ROLLBACK-2": "r1-stopped.ok",
         "ROLLBACK-3": "r2-deleted.ok", "ROLLBACK-4": "r3-members.ok"}
PASS = {t: f"PASS {t[4:]}" if t.startswith("WP3-") else f"PASS R{t[-1]}" for t in STEPS}
# 每步之前要先成功走過的步驟（回復演練＝首次執行成功之後回復）。
CHAINS = {
    "WP3-1": [], "WP3-2": INSTALL[1:2], "WP3-3": INSTALL[1:3], "WP3-4": INSTALL[1:4],
    "WP3-5": INSTALL[1:5], "WP3-6": INSTALL[1:6],
    "ROLLBACK-1": INSTALL[1:5], "ROLLBACK-2": INSTALL[1:5] + ROLLBACK[:1],
    "ROLLBACK-3": INSTALL[1:5] + ROLLBACK[:2], "ROLLBACK-4": INSTALL[1:5] + ROLLBACK[:3],
}

# 審核第 1 輪受審版本（9f9fff9b）的安裝區塊原文：負控制用。
OLD_INSTALL_BLOCK = """\
install -m 0644 ops/vps/cpbl469-champion-autofill.service ops/vps/cpbl469-champion-autofill.timer /etc/systemd/system/
systemctl daemon-reload
docker exec prod_cpbl_api sh -c 'command -v cpbl-champion-autofill'   # 入口存在（新映像已部署）才往下
systemctl start cpbl469-champion-autofill.service && journalctl -u cpbl469-champion-autofill.service -n 20 --no-pager
systemctl enable --now cpbl469-champion-autofill.timer && systemctl list-timers cpbl469-champion-autofill.timer
"""


def _section() -> str:
    text = RUNBOOK.read_text(encoding="utf-8")
    start = text.index(SECTION_HEAD)
    end = text.find("\n### ", start + len(SECTION_HEAD))
    return text[start:end if end != -1 else len(text)]


def _blocks() -> dict[str, str]:
    """``# WP3-n``／``# ROLLBACK-n`` 開頭的 bash 區塊，去掉 fence 縮排（＝操作者實際貼上的內容）。"""
    out: dict[str, str] = {}
    for m in re.finditer(r"^( *)```bash\n(.*?)\n\1```", _section(), re.S | re.M):
        indent = len(m.group(1))
        lines = [ln[indent:] if ln.startswith(" " * indent) else ln for ln in m.group(2).split("\n")]
        body = "\n".join(lines)
        tag = re.match(r"# (WP3-\d|ROLLBACK-\d)\n", body)
        if tag:
            assert tag.group(1) not in out, f"區塊標籤重複：{tag.group(1)}"
            out[tag.group(1)] = body
    return out


def _shell_only(body: str) -> str:
    """去掉 heredoc 內容（SQL）與單引號字串（python 程式、字面值），只留 shell 語法本身。"""
    body = re.sub(r"<<'(\w+)'\n.*?\n\s*\1\n", "<<HEREDOC\n", body, flags=re.S)
    return re.sub(r"'[^']*'", "''", body, flags=re.S)


# =========================================================================== 靜態：結構


def test_install_and_rollback_steps_are_separate_blocks_in_plan_order():
    blocks = _blocks()
    assert list(blocks) == INSTALL + ROLLBACK


@pytest.mark.parametrize("tag", STEPS)
def test_each_step_is_an_errexit_subshell_gated_on_the_previous_marker(tag):
    body = _blocks()[tag].split("\n", 1)[1].lstrip()
    assert body.startswith("( set -euo pipefail"), f"{tag} 必須是 set -euo pipefail 子 shell"
    if tag in GATES:
        first = body.split("\n", 1)[0]
        assert f'test -f "$BK/{GATES[tag]}"' in first, f"{tag} 第一行必須檢查上一步標記 {GATES[tag]}"
    tail = body.rstrip().rsplit("\n", 1)[-1]
    assert f'touch "$BK/{MARKERS[tag]}"' in tail and tail.endswith(f'echo "{PASS[tag]}" )'), \
        f"{tag} 最後一行才寫自己的標記並印 {PASS[tag]}"


def test_only_the_last_step_enables_the_timer_and_only_after_readback():
    blocks = _blocks()
    enabling = [t for t, b in blocks.items() if re.search(r"systemctl enable\b", b)]
    starting = [t for t, b in blocks.items() if re.search(r"systemctl start\b", b)]
    assert enabling == ["WP3-6"] and starting == ["WP3-4"]
    assert GATES["WP3-6"] == MARKERS["WP3-5"]


def test_runbook_literals_match_the_code_constants():
    """讀回種子與 R2 刪除條件用的 ``note`` 必須和程式寫入的值逐字相同（否則讀回永遠不符／刪除永遠 0 列）。"""
    blocks = _blocks()
    assert f"NOTE='{ch.MANAGER_NOTE}'" in blocks["WP3-0"]
    assert blocks["WP3-5"].count(ch.MANAGER_NOTE) == 1
    assert '-v note="$NOTE"' in blocks["ROLLBACK-2"]
    assert ch.BOX_URL.format(year=2026, kind="C", sno=6) in blocks["WP3-5"]
    assert ch.TEAM_PAGE_URL.format(code="AAA011") in blocks["WP3-5"]


def test_embedded_python_compiles():
    """區塊裡的 ``python -c '…'``（摘要解析、容器程序掃描）語法要對：替身不執行掃描程式。"""
    found = 0
    for tag, body in _blocks().items():
        for code in re.findall(r"python -c '(.*?)'", body, re.S):
            ast.parse(code, filename=tag)
            found += 1
    assert found == 2


def test_rollback_deletes_only_rows_written_by_this_run_and_requires_the_backup_counts():
    r2 = _blocks()["ROLLBACK-2"]
    deletes = re.findall(r"DELETE FROM cpbl\.(\w+) WHERE ([^)]*?) RETURNING", r2)
    assert sorted(t for t, _ in deletes) == ["championship_managers", "championships"]
    for table, where in deletes:
        assert "year = 2026" in where and "verified_at = :'va'" in where, f"{table} 刪除條件缺 verified_at：{where}"
    assert "note = :'note'" in dict(deletes)["championship_managers"]
    # 第 2 輪 finding 3：只看刪除列數，歸屬紀錄遺失（預期 0）而 2026 列還在時會照樣「通過」。
    # 提交條件必須同時要求刪完後兩表列數＝備份。
    ok = re.search(r"SELECT \((.*?)\)::int AS ok \\gset", r2, re.S)
    assert ok, "R2 缺提交條件"
    cond = " ".join(ok.group(1).split())
    assert cond == (":m = :exp_m AND :c = :exp_c AND (SELECT count(*) FROM cpbl.championships) = :base_c "
                    "AND (SELECT count(*) FROM cpbl.championship_managers) = :base_m")
    assert r2.index("\\if :ok") < r2.index("COMMIT;") < r2.index("\\else") < r2.index("ROLLBACK;") \
        < r2.index("RAISE EXCEPTION") < r2.index("\\endif")
    assert re.search(r"case \"\$out\" in \*R2-COMMITTED\*\) ;; \*\) stop ", r2), "R2 必須看到提交字樣才算通過"


def test_r3_verifies_the_backup_before_sending_any_sql():
    """第 2 輪 finding 4：還原前先核對備份（sha256 清單＋列數），之後才送出 TRUNCATE。"""
    r3 = _blocks()["ROLLBACK-3"]
    assert r3.index('sha256sum -c sha256.txt') < r3.index('test "$n" -eq "$want"') < r3.index("TRUNCATE")
    assert re.search(r"case \"\$out\" in \*R3-COMMITTED\*\) ;; \*\) stop ", r3)


# =========================================================================== 靜態：寫法規則（根因）

BANNED = {
    r"\|\|\s*(true|:)(\s|;|\)|$)": "|| true／|| : 會把失敗吞成成功",
    r"[0-9&]?>\s*/dev/null": "丟掉輸出或錯誤訊息",
    r"\btest\s+-z\b|\[\s+-z\b": "「沒有輸出」不是通過的證據",
    r"\bset\s+\+e\b": "關掉 errexit",
    r"\|\|\s*(echo|break|continue|return\s+0)\b": "失敗後照常往下",
    r"\bdiff\b": "diff 的錯誤只在 stderr、退出碼 2；改用 cmp 或檔案比對",
}


@pytest.mark.parametrize("tag", INSTALL + ROLLBACK)
def test_shell_rule_no_failure_masking_constructs(tag):
    sh = _shell_only(_blocks()[tag])
    hits = [(why, m.group(0)) for pat, why in BANNED.items() for m in re.finditer(pat, sh, re.M)]
    assert not hits, f"{tag}：{hits}"


@pytest.mark.parametrize("tag", INSTALL + ROLLBACK)
def test_shell_rule_command_substitution_only_as_a_plain_assignment(tag):
    """``x=$(cmd)``：cmd 失敗 ⇒ 賦值失敗 ⇒ errexit 中止。``test "$(cmd)"``／``case $(cmd)``／``echo "$(cmd)"``：
    cmd 失敗被吞掉（審核第 2 輪 finding 1 的 ``test -z "$(diff …)"`` 就是這個形狀）。"""
    sh = _shell_only(_blocks()[tag])
    bad = []
    for m in re.finditer(r"\$\((?!\()", sh):
        line_start = sh.rfind("\n", 0, m.start()) + 1
        before = sh[line_start:m.start()]
        if not re.search(r"(^|[\s;(])[A-Za-z_][A-Za-z0-9_]*=$", before) \
                or re.search(r"\b(local|export|readonly|declare)\s+[A-Za-z_][A-Za-z0-9_]*=$", before):
            bad.append(sh[line_start:sh.find("\n", m.start())].strip())
    assert not bad, f"{tag}：$(…) 不是單獨賦值：{bad}"
    # 內容只能是單一指令或管線：bash（含 3.2 與未開 inherit_errexit 的 5.x）不把 errexit 帶進 ``$(…)``，
    # ``$({ a; b; })`` 裡 a 失敗、b 成功 ⇒ 整體成功（R3 曾以這個形狀吞掉讀備份失敗，由逐呼叫注入抓到）。
    for m in re.finditer(r"\$\((?!\()", sh):
        depth, i = 1, m.end()
        while depth:
            depth += {"(": 1, ")": -1}.get(sh[i], 0)
            i += 1
        inner = sh[m.end():i - 1]
        assert not re.search(r"[;{}\n]|&&|\|\|", inner), f"{tag}：$(…) 內不是單一指令／管線：{inner!r}"


# 唯一允許在條件裡跑指令的地方：步驟 4 記下 service 的退出碼，之後 ``test "$rc" -eq 0 || stop``。
COND_WHITELIST = {'systemctl start "$UNIT.service"'}


@pytest.mark.parametrize("tag", INSTALL + ROLLBACK)
def test_shell_rule_conditions_only_test_files_and_strings(tag):
    """``if cmd``／``while cmd``：cmd 失敗與「條件不成立」走同一條路（第 2 輪 finding 2 的 ``if alive``）。"""
    sh = _shell_only(_blocks()[tag])
    bad = []
    for m in re.finditer(r"\b(if|elif|while|until)\s+(.*?);\s*(then|do)\b", sh):
        cond = m.group(2).strip()
        if cond == ":" or cond in COND_WHITELIST:
            continue
        rest = re.sub(r"\[ [^]]* \]", "T", cond)
        if not re.fullmatch(r"T(\s*(&&|\|\|)\s*T)*", rest):
            bad.append(cond)
    assert not bad, f"{tag}：條件裡有會失敗的指令：{bad}"
    if tag == "WP3-4":
        assert 'if systemctl start "$UNIT.service"; then rc=0; else rc=$?; fi' in sh
        assert sh.index("rc=$?") < sh.index('test "$rc" -eq 0 || stop')


@pytest.mark.parametrize("tag", INSTALL + ROLLBACK)
def test_shell_rule_or_and_lists_only_stop_or_join_tests(tag):
    """``a || b``／``a && b``：a 失敗時 errexit 不中止。``||`` 只能接 ``stop``；``&&`` 只能出現在
    ``(cd … && …)`` 子 shell（失敗由子 shell 的退出碼傳出）或兩個 ``[ … ]`` 之間。"""
    sh = _shell_only(_blocks()[tag])
    bad = []
    for m in re.finditer(r"\|\||&&", sh):
        line_start = sh.rfind("\n", 0, m.start()) + 1
        line = sh[line_start:sh.find("\n", m.start())]
        before, after = sh[line_start:m.start()], sh[m.end():]
        if m.group(0) == "||" and re.match(r"\s*stop\b", after):
            continue
        if re.search(r"\]\s*$", before) and re.match(r"\s*\[ ", after):
            continue
        if m.group(0) == "&&" and re.search(r"\(cd [^()]*$", before):
            continue
        bad.append(line.strip())
    assert not bad, f"{tag}：{bad}"


@pytest.mark.parametrize("tag", INSTALL + ROLLBACK)
def test_shell_rule_every_case_has_a_stopping_default(tag):
    sh = _shell_only(_blocks()[tag])
    cases = re.findall(r"\bcase\b.*?\besac\b", sh, re.S)
    for c in cases:
        assert re.search(r"\*\)\s*stop\b", c), f"{tag}：case 沒有 *) stop：{c}"


def test_no_negated_command_relies_on_errexit():
    """bash：``! cmd`` 失敗時 ``set -e`` 不會中止（反轉回傳值的指令豁免）。"""
    for tag, body in _blocks().items():
        assert not re.search(r"^\s*! ", body, re.M), f"{tag} 有 '! cmd'：set -e 不會因它停下"


# =========================================================================== 替身演練（實跑 bash）

needs_bash = pytest.mark.skipif(shutil.which("bash") is None, reason="需要 bash")

SEED_CHAMP = ("AAA011|ACN011|AAA011|" + ch.BOX_URL.format(year=2026, kind="C", sno=6) + "|verified|1")
SEED_MGR = ("葉君璋|AAA011|" + ch.TEAM_PAGE_URL.format(code="AAA011") + "|verified|" + ch.MANAGER_NOTE + "|1")
VA = "2026-12-01T04:10:00.000001+00:00"


def _snapshot(*, after: bool, champ: str = SEED_CHAMP, other_write: bool = False) -> str:
    hist_c, hist_m = "2025\tAJL011", "2025\t某教練"
    hist_p = ["P1\t2025\tAJL011\tplayer", "P3\t2025\tAJL011\tplayer"]
    rows_c = [hist_c] + (["2026\tAAA011"] if after else [])
    rows_m = [hist_m] + (["2026\t葉君璋"] if after else [])
    rows_p = hist_p + (["P2\t2026\tAAA011\tplayer"] if after else [])
    tup = ["championships|" + ("2" if after else "1"), "games|" + ("9" if other_write else "5")]
    parts = ["@@championships.copy", *rows_c, "@@championship_managers.copy", *rows_m,
             "@@championship_members.copy", *rows_p, "@@counts.txt",
             f"championships|{len(rows_c)}", f"championship_managers|{len(rows_m)}",
             f"championship_members|{len(rows_p)}", "@@tup.txt", *tup,
             "@@champion-2026.txt", *([champ] if after else []),
             "@@manager-2026.txt", *([SEED_MGR] if after else []),
             "@@members-2026.txt", "1" if after else "0", "@@end"]
    return "\n".join(parts) + "\n"


STUBS = r"""
log() { printf '%s\n' "$*" >> "$LOG"; }
_hit() {  # 計數＋注入。回 0＝照常、97＝注入失敗、98＝注入「成功但沒輸出」
  local k a
  case " ${FAIL_CMD:-} " in *" $1 "*) return 97 ;; esac
  if [ ! -e "$STATE/armed" ]; then return 0; fi
  read -r k < "$STATE/calln"; k=$((k + 1)); printf '%s\n' "$k" > "$STATE/calln"
  a="$*"; printf '%s\t%s\n' "$k" "${a//$'\n'/ }" >> "$STATE/calls"
  if [ "$k" = "${FAULT_AT:-0}" ]; then
    if [ "${FAULT_MODE:-fail}" = empty ]; then return 98; fi
    return 97
  fi
  return 0
}
_real() { local n=$1 p; shift; p=$(PATH=$REAL_PATH; type -P "$n"); "$p" "$@"; }  # 替身自己用真工具（不計數）
sleep() { local r=0; _hit sleep "$@" || r=$?; if [ "$r" = 97 ]; then return 1; fi; }
rm() {
  local r=0 a; _hit rm "$@" || r=$?
  if [ "$r" = 97 ]; then echo "injected: rm failed" >&2; return 1; fi
  for a in "$@"; do case "$a" in /etc/systemd/*) log "rm $a"; _real rm -f "$STATE/etc/${a##*/}" ;; esac; done
}
install() {
  local r=0 a; _hit install "$@" || r=$?
  log "install $*"
  if [ "$r" = 97 ]; then return 1; fi
  shift 2
  while [ "$#" -gt 1 ]; do _real touch "$STATE/etc/${1##*/}"; shift; done
}
docker() {
  local r=0; _hit docker "$@" || r=$?
  log "docker $*"
  case $r in 97) echo "injected: docker failed" >&2; return "${DOCKER_FAIL_RC:-1}" ;; 98) return 0 ;; esac
  if [ "$1 $2 $3 $4 $5" = "exec -i prod_cpbl_api python -c" ]; then "$PY" -c "$6"; return; fi
  if [ "$1 $2 $3" = "exec prod_cpbl_api sh" ]; then
    if [ -n "${FAIL_ENTRY:-}" ]; then return 1; fi
    echo /app/.venv/bin/cpbl-champion-autofill; return 0
  fi
  if [ "$1 $2 $3 $4" = "exec prod_cpbl_api python -c" ]; then  # 容器程序掃描
    if [ -n "${SCAN_RC:-}" ]; then echo "OCI runtime exec failed" >&2; return "$SCAN_RC"; fi
    if [ -n "${SCAN_OUT+x}" ]; then printf '%s' "$SCAN_OUT"; return 0; fi
    echo "SCAN-OK hits=${HITS:-0}"; return 0
  fi
  echo "unexpected docker $*" >&2; return 1
}
systemctl() {
  local r=0; _hit systemctl "$@" || r=$?
  log "systemctl $*"
  case $r in 97) echo "injected: systemctl failed" >&2; return 1 ;; 98) return 0 ;; esac
  case " ${FAIL_SYSTEMCTL:-} " in *" $1 "*) echo "Failed to $1" >&2; return 1 ;; esac
  case "$1" in
    daemon-reload|stop) return 0 ;;
    start)
      if [ -n "${FAIL_START:-}" ]; then echo error > "$STATE/journal.mode"; return 1; fi
      _real cp "$STATE/after.txt" "$STATE/db.txt"; echo ok > "$STATE/journal.mode"; return 0 ;;
    show)
      f="$STATE/etc/$5"
      case "$3" in
        LoadState) if [ -e "$f" ]; then echo loaded; else echo not-found; fi ;;
        UnitFileState) if [ ! -e "$f" ]; then echo; elif [ -e "$STATE/enabled" ]; then echo enabled; else echo disabled; fi ;;
        ActiveState)
          case "$5" in
            *.timer) if [ -e "$STATE/enabled" ]; then echo active; else echo inactive; fi ;;
            *) echo "${SERVICE_STATE:-inactive}" ;;
          esac ;;
        InvocationID) echo inv-1 ;;
        *) echo "unexpected show $3" >&2; return 1 ;;
      esac ;;
    enable) _real touch "$STATE/enabled" ;;
    disable) _real rm -f "$STATE/enabled" ;;
    list-timers) echo "NEXT  LEFT  LAST  PASSED  UNIT                           ACTIVATES" ;;
    *) echo "unexpected systemctl $*" >&2; return 1 ;;
  esac
}
journalctl() {
  local r=0; _hit journalctl "$@" || r=$?
  log "journalctl $*"
  case $r in 97) echo "injected: journalctl failed" >&2; return 1 ;; 98) return 0 ;; esac
  echo "2026-12-01 INFO cpbl.champ | start"
  if [ -n "${MIGRATE:-}" ]; then echo "2026-12-01 INFO cpbl.db | migrate(): applying 001_init.sql"; fi
  if [ -n "${JOURNAL_NO_JSON:-}" ]; then return 0; fi
  if [ "$(_real cat "$STATE/journal.mode")" = error ]; then
    echo '{"action": "error", "error": "RuntimeError", "manager": null, "stage": "members"}'
  else
    echo "{\"action\": \"inserted\", \"manager\": \"inserted\", \"members\": \"rebuilt\", \"verified_at\": \"$VA\", \"year\": 2026}"
  fi
}
"""

PG_STUB = r"""
pg() {
  local r=0 input; _hit pg "$@" || r=$?
  log "pg $*"
  input=$(_real cat)
  printf '%s\n----\n' "$input" >> "$LOG.pgin"
  case $r in 97) echo "psql: error: connection failed" >&2; return 2 ;; 98) return 0 ;; esac
  case "$input" in
    *"@@championships.copy"*)
      if [ -n "${PG_TRUNCATE:-}" ]; then _real awk '/^@@champion-2026/ { exit } { print }' "$STATE/db.txt"; return 0; fi
      _real cat "$STATE/db.txt" ;;
    *"DELETE FROM"*)
      if [ -n "${R2_REFUSE:-}" ]; then echo "refused"; echo "ERROR:  rows are not from this run" >&2; return 3; fi
      echo "R2-COMMITTED managers=1 championships=1" ;;
    *TRUNCATE*) _real cp "$STATE/before.txt" "$STATE/db.txt"; echo "R3-COMMITTED" ;;
    *) echo "unexpected pg input" >&2; return 1 ;;
  esac
}
"""


REAL_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
BASH = shutil.which("bash") or "bash"
# PATH 上**每一個**外部指令都換成同一支 shim：計數、依 FAULT_AT 注入失敗，再 exec 真指令。
# ⛔ 不列舉「會用到哪些工具」——列舉就會漏（第 2 輪 finding 1 的 diff 就是名單外的指令）。
SHIM = r"""#!/bin/bash
name=${0##*/}
case " ${FAIL_CMD:-} " in *" $name "*) echo "injected: $name failed" >&2; exit 2 ;; esac
if [ -n "${STATE:-}" ] && [ -e "$STATE/armed" ]; then
  read -r k < "$STATE/calln"; k=$((k + 1)); printf '%s\n' "$k" > "$STATE/calln"
  a="$name $*"; printf '%s\t%s\n' "$k" "${a//$'\n'/ }" >> "$STATE/calls"
  if [ "$k" = "${FAULT_AT:-0}" ]; then
    if [ "${FAULT_MODE:-fail}" = empty ]; then exit 0; fi
    echo "injected: call $k ($name) failed" >&2; exit 2
  fi
fi
export PATH="$REAL_PATH"
exec "$name" "$@"
"""


@functools.cache
def _shim_dir() -> Path:
    d = Path(tempfile.mkdtemp(prefix="cpbl469-shims-"))
    shim = d / ".shim"
    shim.write_text(SHIM, encoding="utf-8")
    shim.chmod(0o755)
    for directory in REAL_PATH.split(":"):
        p = Path(directory)
        if not p.is_dir():
            continue
        for exe in p.iterdir():
            if not (d / exe.name).exists() and os.access(exe, os.X_OK) and not exe.is_dir():
                (d / exe.name).symlink_to(shim)
    return d


def _drill(tmp_path: Path, prior: list[str], target: list[str] | None = None, *,
           env_extra: dict[str, str] | None = None, after: str | None = None,
           with_setup: bool = True, between: str = "") -> tuple[str, Path, Path]:
    """``prior`` 各區塊照常跑，``target`` 各區塊在計數／注入開啟下跑。回傳（輸出、BK、STATE）。"""
    state, bk, log = tmp_path / "state", tmp_path / "bk", tmp_path / "log"
    (state / "etc").mkdir(parents=True)
    (state / "before.txt").write_text(_snapshot(after=False), encoding="utf-8")
    (state / "after.txt").write_text(after if after is not None else _snapshot(after=True), encoding="utf-8")
    (state / "db.txt").write_text(_snapshot(after=False), encoding="utf-8")
    (state / "calln").write_text("0\n", encoding="utf-8")
    (state / "journal.mode").write_text("none\n", encoding="utf-8")
    blocks = _blocks()
    setup = [STUBS, blocks["WP3-0"], PG_STUB] if with_setup else [STUBS]
    armed = ['_real touch "$STATE/armed"', *(target or []), '_real rm -f "$STATE/armed"']
    script = "\n".join(setup + prior + [between] + armed) + "\n"
    env = {"PATH": str(_shim_dir()), "REAL_PATH": REAL_PATH, "HOME": str(tmp_path), "LOG": str(log),
           "STATE": str(state), "BK": str(bk), "PY": sys.executable, "VA": VA, "LC_ALL": "C.UTF-8",
           **(env_extra or {})}
    proc = subprocess.run([BASH, "--noprofile", "--norc", "-c", script], env=env, capture_output=True,
                          text=True, timeout=120, check=False)
    calls = log.read_text(encoding="utf-8") if log.exists() else ""
    return calls + "\n#STDOUT\n" + proc.stdout + "\n#STDERR\n" + proc.stderr, bk, state


def _b(*tags: str) -> list[str]:
    blocks = _blocks()
    return [blocks[t] for t in tags]


def _stdout(out: str) -> list[str]:
    return out.split("\n#STDOUT\n", 1)[1].split("\n#STDERR\n", 1)[0].split("\n")


def _pgin(tmp_path: Path) -> str:
    p = tmp_path / "log.pgin"
    return p.read_text(encoding="utf-8") if p.exists() else ""


@needs_bash
def test_drill_happy_path_reaches_the_timer_once(tmp_path):
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:]))

    assert out.count("systemctl enable") == 1, out
    assert all((bk / MARKERS[t]).exists() for t in INSTALL[1:]), out
    assert (bk / "written-1").read_text(encoding="utf-8").split() == [VA, "1", "1"]


@needs_bash
def test_drill_happy_rollback_after_the_first_run(tmp_path):
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:5], *ROLLBACK))

    assert (bk / "r4-verified.ok").exists(), out
    assert f'pg -v va={VA} -v exp_c=1 -v exp_m=1 -v base_c=1 -v base_m=1 -v note={ch.MANAGER_NOTE}' in out, out
    assert "TRUNCATE cpbl.championship_members;\nCOPY cpbl.championship_members FROM STDIN;\n" \
           "P1\t2025\tAJL011\tplayer\nP3\t2025\tAJL011\tplayer\n\\.\n" in _pgin(tmp_path)


@needs_bash
@pytest.mark.parametrize(("env_extra", "after", "reached"), [
    ({"FAIL_ENTRY": "1"}, None, "2-entry.ok"),
    ({"FAIL_START": "1"}, None, "4-run.ok"),
    ({"MIGRATE": "1"}, None, "4-run.ok"),
    ({}, _snapshot(after=True, champ="AAA011||AAA011|x|verified|1"), "5-readback.ok"),
    ({}, _snapshot(after=True, other_write=True), "5-readback.ok"),
], ids=["entry-missing", "service-fails", "migrate-in-output", "readback-mismatch", "other-table-written"])
def test_drill_pasting_every_step_at_once_never_enables_the_timer_after_a_failure(tmp_path, env_extra, after, reached):
    """第 1 輪審核者的重現形狀：整段一次貼上、中間某步失敗。"""
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:]), env_extra=env_extra, after=after)

    assert "systemctl enable" not in out, out
    assert not (bk / "6-timer.ok").exists()
    assert not (bk / reached).exists(), f"失敗的那一步不得寫出 {reached}"
    if "FAIL_ENTRY" in env_extra:
        assert "systemctl start" not in out and "install " not in out, out


@needs_bash
def test_drill_negative_control_old_block_enables_the_timer_despite_failures(tmp_path):
    """負控制：第 1 輪受審版本的單一區塊在入口檢查與首次執行都失敗時，仍會啟用 timer。"""
    out, _, _ = _drill(tmp_path, [OLD_INSTALL_BLOCK], env_extra={"FAIL_ENTRY": "1", "FAIL_START": "1"},
                       with_setup=False)

    assert "systemctl start" in out and "systemctl enable --now" in out, out


@needs_bash
def test_drill_service_retry_is_capped_at_one(tmp_path):
    step4 = _blocks()["WP3-4"]
    out, bk, _ = _drill(tmp_path, _b("WP3-1", "WP3-2", "WP3-3") + [step4, step4, step4],
                        env_extra={"FAIL_START": "1"})

    assert out.count("systemctl start") == 2, out
    assert (bk / "run.attempts").read_text(encoding="utf-8").strip() == "2"
    assert [(bk / f"written-{n}").read_text(encoding="utf-8").strip() for n in (1, 2)] == ["- 0 0", "- 0 0"]


@needs_bash
def test_drill_failed_first_run_then_rollback_deletes_nothing_but_still_checks(tmp_path):
    """步驟 4 失敗（交易已回滾）後照 R1–R4 回復：R2 以「預期 0 列＋兩表等於備份」照樣核對，⛔ 不刪任何列。"""
    out, bk, _ = _drill(tmp_path, _b("WP3-1", "WP3-2", "WP3-3", "WP3-4", *ROLLBACK), env_extra={"FAIL_START": "1"})

    assert not (bk / "4-run.ok").exists() and (bk / "r4-verified.ok").exists(), out
    assert "-v va=1970-01-01T00:00:00+00:00 -v exp_c=0 -v exp_m=0 -v base_c=1 -v base_m=1" in out, out


# ------------------------------------------------------------------ 逐呼叫失敗注入（根因的窮舉）


def _is_evidence_call(call: str) -> bool:
    """外部系統的呼叫：可能「成功但沒輸出」，所以另注入空輸出。本機確定性工具（awk、wc…）只注入失敗。"""
    name = call.split("\t", 1)[1].split(" ", 1)[0]
    return name in {"docker", "pg", "journalctl"} or call.split("\t", 1)[1].startswith("systemctl show")


@needs_bash
@pytest.mark.parametrize("tag", STEPS)
def test_every_single_call_failure_blocks_the_step(tmp_path, tag):
    """對該步**每一次**外部呼叫各注入一次失敗（＋外部系統的空輸出），該步都不得通過。

    這是第 2 輪三項「同一根因」的窮舉守衛：任何一個檢查只要在指令失敗時會放行，這裡就有一個注入點會印出 PASS。"""
    prior, target = _b(*CHAINS[tag]), _b(tag)
    out, bk, state = _drill(tmp_path / "happy", prior, target)
    assert PASS[tag] in _stdout(out) and (bk / MARKERS[tag]).exists(), out
    calls = (state / "calls").read_text(encoding="utf-8").strip().split("\n")
    assert len(calls) >= 2, calls  # 至少有檢查本身＋寫標記（WP3-2 就只有這兩次）

    leaks = []
    for call in calls:
        k = call.split("\t", 1)[0]
        for mode in ["fail"] + (["empty"] if _is_evidence_call(call) else []):
            run = tmp_path / f"k{k}-{mode}"
            out, bk, _ = _drill(run, prior, target, env_extra={"FAULT_AT": k, "FAULT_MODE": mode})
            if PASS[tag] in _stdout(out) or (bk / MARKERS[tag]).exists():
                leaks.append(f"{mode} @ {call}")
    assert not leaks, f"{tag}：注入後仍通過：{leaks}"


# ------------------------------------------------------------------ 審核第 2 輪點名的情境


@needs_bash
def test_reviewer_r2_f1_readback_compare_error_does_not_enable_the_timer(tmp_path):
    """finding 1：讀回比對的指令本身出錯（退出 2、只在 stderr 報錯）⇒ ⛔ 走不到 enable。"""
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:5]), _b("WP3-5", "WP3-6"), env_extra={"FAIL_CMD": "cmp"})

    assert "systemctl enable" not in out, out
    assert not (bk / "5-readback.ok").exists() and "PASS 5" not in _stdout(out)


@needs_bash
@pytest.mark.parametrize("env_extra", [
    {"SCAN_RC": "126"}, {"SCAN_RC": "1"}, {"SCAN_OUT": ""}, {"SCAN_OUT": "Traceback (most recent call last)"},
    {"FAIL_SYSTEMCTL": "disable"}, {"FAIL_SYSTEMCTL": "stop"}, {"SERVICE_STATE": "deactivating"},
], ids=["exec-126", "scan-raises", "scan-empty", "scan-garbage", "disable-fails", "stop-fails", "still-active"])
def test_reviewer_r2_f2_unknown_container_state_is_not_treated_as_stopped(tmp_path, env_extra):
    """finding 2：容器檢查失敗、timer／service 停不下來 ⇒ 不知道寫入停了沒 ⇒ R1 不得通過、⛔ 不刪 unit 檔、不碰 DB。"""
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:5]), _b(*ROLLBACK), env_extra=env_extra)

    assert not (bk / "r1-stopped.ok").exists() and "PASS R1" not in _stdout(out), out
    assert "rm /etc/systemd/" not in out
    assert "DELETE" not in _pgin(tmp_path) and "TRUNCATE" not in _pgin(tmp_path)


@needs_bash
def test_reviewer_r2_f2_entry_still_running_blocks_rollback(tmp_path):
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:5]), _b(*ROLLBACK), env_extra={"HITS": "1"})

    assert not (bk / "r1-stopped.ok").exists(), out
    assert out.count("docker exec prod_cpbl_api python -c") == 66, "每 5 秒查一次、最多 66 次"
    assert "DELETE" not in _pgin(tmp_path)


@needs_bash
def test_reviewer_r2_f3_lost_summary_after_commit_blocks_retry_and_rollback(tmp_path):
    """finding 3：首次執行已提交、但 journal 取不到 JSON ⇒ 沒有歸屬紀錄。步驟 4 不得通過、不得重試；
    R2 不得當成「沒寫入」略過刪除，也不得進到 R3 還原成員（冠軍列還在、成員卻回到舊版）。"""
    step4 = _blocks()["WP3-4"]
    out, bk, _ = _drill(tmp_path, _b("WP3-1", "WP3-2", "WP3-3"), [step4, step4, *_b(*ROLLBACK)],
                        env_extra={"JOURNAL_NO_JSON": "1"})

    assert out.count("systemctl start") == 1, "沒有紀錄就不得重試"
    assert not (bk / "written-1").exists() and not (bk / "4-run.ok").exists()
    assert (bk / "r1-stopped.ok").exists() and not (bk / "r2-deleted.ok").exists(), out
    assert "DELETE" not in _pgin(tmp_path) and "TRUNCATE" not in _pgin(tmp_path)


@needs_bash
@pytest.mark.parametrize("record", ["", "garbage\n", f"{VA} 1\n"], ids=["empty", "garbage", "truncated"])
def test_reviewer_r2_f3_unusable_record_blocks_rollback(tmp_path, record):
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:5], "ROLLBACK-1"), _b("ROLLBACK-2", "ROLLBACK-3"),
                        between=f'printf %s "{record.strip()}" > "$BK/written-1"')

    assert not (bk / "r2-deleted.ok").exists(), out
    assert "DELETE" not in _pgin(tmp_path) and "TRUNCATE" not in _pgin(tmp_path)


@needs_bash
@pytest.mark.parametrize("tamper", [
    'head -n 1 "$BK/before/championship_members.copy" > "$BK/t" && mv "$BK/t" "$BK/before/championship_members.copy"',
    'printf "P9\\t2025\\tAJL011\\tplayer\\n" >> "$BK/before/championship_members.copy"',
    'command rm "$BK/before/sha256.txt"',
    'awk \'NR == 1 { $0 = "P8\\t2025\\tAJL011\\tplayer" } 1\' "$BK/before/championship_members.copy" > "$BK/t"'
    ' && mv "$BK/t" "$BK/before/championship_members.copy"',
    'head -n 1 "$BK/before/championship_members.copy" > "$BK/t" && mv "$BK/t" "$BK/before/championship_members.copy"'
    ' && (cd "$BK/before" && command sha256sum championships.copy championship_managers.copy'
    ' championship_members.copy > sha256.txt)',
], ids=["truncated-but-valid", "appended", "manifest-missing", "modified-same-count", "manifest-regenerated"])
def test_reviewer_r2_f4_damaged_backup_is_never_restored(tmp_path, tamper):
    """finding 4：備份在步驟 1 之後被截短（仍是合法 COPY 資料）⇒ R3 ⛔ 不得送出 TRUNCATE。"""
    out, bk, _ = _drill(tmp_path, _b(*INSTALL[1:5], "ROLLBACK-1", "ROLLBACK-2"), _b("ROLLBACK-3"), between=tamper)

    assert (bk / "r2-deleted.ok").exists(), out
    assert not (bk / "r3-members.ok").exists() and "PASS R3" not in _stdout(out), out
    assert "TRUNCATE" not in _pgin(tmp_path)


@needs_bash
def test_step1_refuses_to_overwrite_an_existing_baseline(tmp_path):
    step1 = _blocks()["WP3-1"]
    out, _, _ = _drill(tmp_path, [step1], [step1])

    assert _stdout(out).count("PASS 1") == 1, out
    assert "already exists" in out


@needs_bash
def test_snapshot_with_truncated_output_is_not_a_backup(tmp_path):
    """psql 成功退出但輸出不完整（沒有 ``@@end``）⇒ 步驟 1 不得通過（三表 COPY 本身看起來完整也一樣）。"""
    out, bk, _ = _drill(tmp_path, [], _b("WP3-1"), env_extra={"PG_TRUNCATE": "1"})

    assert not (bk / "1-backup.ok").exists() and "PASS 1" not in _stdout(out), out
    assert "no @@end" in out


# ------------------------------------------------------------------ 容器程序掃描（R1）的 python 實跑

SCAN_HARNESS = r"""
import builtins, io, os, sys
listing, me, files = eval(sys.argv[2])
real_open = builtins.open
def fake_listdir(path):
    if path != "/proc":
        raise OSError(path)
    return list(listing)
def fake_open(path, mode="r", *a, **k):
    if str(path).startswith("/proc/"):
        v = files[path]
        if isinstance(v, str):
            raise getattr(builtins, v)(path)
        return io.BytesIO(v)
    return real_open(path, mode, *a, **k)
os.listdir = fake_listdir
os.getpid = lambda: me
builtins.open = fake_open
exec(compile(sys.argv[1], "scan", "exec"), {"__name__": "__main__"})
"""

ENTRY = b"/app/.venv/bin/python\0/app/.venv/bin/cpbl-champion-autofill\0"


def _scan_code() -> str:
    codes = re.findall(r"python -c '(.*?)'", _blocks()["ROLLBACK-1"], re.S)
    assert len(codes) == 1
    return codes[0]


@pytest.mark.parametrize(("listing", "files", "rc", "stdout"), [
    (["1", "7", "9", "self"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": b"uvicorn\0"}, 0, "SCAN-OK hits=0"),
    (["1", "7", "9"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": ENTRY}, 0, "SCAN-OK hits=1"),
    (["1", "7", "9"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": "FileNotFoundError"}, 0, "SCAN-OK hits=0"),
    (["1", "7", "9"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": "ProcessLookupError"}, 0, "SCAN-OK hits=0"),
    # 讀不到程序資訊（權限等）＝不知道 ⇒ 不得回 hits=0（第 2 輪 finding 2：舊版吞掉 OSError）。
    (["1", "7", "9"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": "PermissionError"}, 1, ""),
    (["1", "7", "9"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": "OSError"}, 1, ""),
    # 列舉不到自己＝列舉不完整 ⇒ 不得回 hits=0。
    (["1", "7"], {"/proc/1/cmdline": b"sleep\0", "/proc/7/cmdline": b"x\0"}, 1, ""),
    (["9"], {}, 1, ""),
], ids=["none", "entry-running", "exited-after-listing", "exited-lookup", "permission", "oserror", "self-missing",
        "only-self"])
def test_container_scan_reports_hits_only_with_positive_evidence(listing, files, rc, stdout):
    proc = subprocess.run([sys.executable, "-c", SCAN_HARNESS, _scan_code(), repr((listing, 9, files))],
                          capture_output=True, text=True, timeout=30, check=False)

    assert proc.returncode == rc, proc.stderr
    assert proc.stdout.strip() == stdout
