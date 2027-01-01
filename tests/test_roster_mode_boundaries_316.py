"""#316 放行回歸：純替身比較兩個既有模式與固定 main 基準；不連線、不寫 DB。"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_prod_sync_revision_seq import (
    FAKE_LOCAL_SEQ,
    FAKE_PROD_MAX,
    _build_harness,
    _write_exec,
)

ROOT = Path(__file__).parents[1]
BASE = "67269ad93339be6c775ac3ef473d53840aa71fb2"
SCRIPT = ROOT / "scripts/refresh-cpbl-prod.sh"


def _baseline():
    return subprocess.check_output(
        ["git", "show", f"{BASE}:scripts/refresh-cpbl-prod.sh"], cwd=ROOT
    )


def _outside_roster(data):
    start = data.index(b'if [ -n "${ROSTER_ONLY:-}" ]; then\n')
    end = data.index(b'if [ -n "${LINEUP_ONLY:-}" ]; then\n', start)
    # Include the exact prefix/header/help/global guards and suffix, with no whitespace normalization.
    return data[:start], data[end:]


# ROSTER_ONLY 區塊以外的位元組，以內容雜湊釘住「放行基準 BASE（67269ad9）＋ #293（PR #307）」的版本
# （需求方裁定 #293 issuecomment-6230423989：#293 在本卡調整比對基準，保護不減）。
# ⛔ 不改成「只比對 ROSTER_ONLY 區塊」：那會丟掉區塊以外的保護（減弱）。
# ⛔ 不釘某個分支 commit 的 SHA：合併方式若不是 merge commit，那個 SHA 不會留在 main 的歷史裡。
# 保護強度與原本相同：區塊以外任何一個位元組改變都會紅。日後有卡要合法改區塊以外，須在該卡更新這兩個值並說明。
# LINEUP_ONLY／POSTSEASON_RESULTS_ONLY 的行為仍由下方測試對 BASE 逐項比對（未改）。
# #344（需求方裁定 #344 issuecomment-6356772769：只改基準，保護不減）：區塊之後新增 mirror_table 與
# 五表同步呼叫，「區塊之後」基準由 0c0143d8…（57789 bytes）更新為下值；區塊之前未變。
# #364（#343 WP1，卡面授權改 refresh-cpbl-prod.sh 的 --help 文案、1/4 前與 4/4）：區塊之前新增
# DAILY_DAY_TYPE／DAILY_FORCE_FULL／TRAIN_GATE_STATE 說明（16517 → 17310 bytes）；區塊之後新增 §3.5
# 訓練閘門（1/4 build-features、3/4 game_features 鏡像、4/4 兩支 trainer 外包條件；62063 → 66835 bytes）。
# ROSTER_ONLY 區塊本身未動（下方 ROSTER_RESULT 比對照舊）。只改基準，保護不減。
# #364 exec-3（審核 F1：§3.5 基準改讀正式站 model_versions）：區塊之前 --help 拿掉 TRAIN_GATE_STATE
# 說明、改寫 DAILY_DAY_TYPE 說明（17310 → 17312 bytes）；區塊之後訓練閘門改以 ssh 唯讀查正式站
# model_versions、移除本機指紋記錄（66835 → 66596 bytes）。ROSTER_ONLY 區塊未動。已由需求方追認
# （#364 issuecomment-6367215710）。
# #364 exec-4（第 2 輪審核 F1：完成場集合含和局）：區塊之後的正式站唯讀查詢改為一次取 model_versions
# 與 game_features 各季完成數（66596 → 66905 bytes）；區塊之前未變。ROSTER_ONLY 區塊未動。待需求方裁定。
# #365（#343 WP2；需求方核定規劃 4 S3／S4，只改基準、保護不減）：區塊之前（usage 新增 REUSE_VERIFIED_BACKUP 等說明）
# 與區塊之後（evening_backup 函式、兩個晚間早退模式改呼叫它、BOXPA 場鍵正規式收 A）都改了；無沿用時兩個晚間
# 模式的命令、payload、順序、退出碼與輸出仍與 BASE 逐項相同（下方 test_existing_modes_… 未改、仍綠）。
# 舊值：區塊之前 8bb65a65…ae90（16517 bytes）、區塊之後 fd65aafa…2f94（62063 bytes）。
# #364＋#365 合併（兩卡各自更新基準後依本檔規則以合併後的 refresh-cpbl-prod.sh 重算；保護不減）。
# #353（核定規劃 r2 WP1／WP3／WP4a；只改基準、保護不減，待需求方追認）：區塊之前新增 --help 的
# PA_FULL_RESYNC／哨兵／離開碼說明、wait_api_info_cache_since 與哨兵函式、單一 EXIT trap
# （17778 → 21346 bytes）；區塊之後 sync_pa_build 改逐場增量＋全族對帳、PA_FULL_RESYNC 前置守衛、
# 完整鏈哨兵啟動、三道 freshness 比對前等快取換代（69032 → 71058 bytes）。ROSTER_ONLY 區塊未動。
# 舊值：區塊之前 938409e1…f1dd（17778 bytes）、區塊之後 b0995b12…b7aa（69032 bytes）。
# #353 審核 1 修正（同卡；只改基準、保護不減）：哨兵啟動錯誤隔離與有界等待（區塊之前 21346 → 22468 bytes）、
# 啟動呼叫加 `|| …` 兜底（區塊之後 71058 → 71135 bytes）。ROSTER_ONLY 區塊未動。
# #355 WP-S（需求方核定 #355 issuecomment-6371878740 第 2 項：只改「區塊之後」基準、保護不減）：區塊之後新增
# sync_box_source_revisions 與 POSTSEASON_BOXPA_ONLY 段送 box 時呼叫它（71135 → 76701 bytes）；區塊之前未變。
# 舊值：區塊之後 07984ad1…37d4（71135 bytes，origin/main 33a38248）。LINEUP_ONLY／RESULTS_ONLY 對 BASE 的
# 逐項比對（下方 test_existing_modes_…）未改、仍綠。
# #357 WP2-f（只改「區塊之後」基準、保護不減，待需求方追認）：區塊之後新增 sync_livelog_extra（附加表
# game_livelog_extra 整表鏡像、本機 0 列略過）並在完整鏈 sync_box_game_livelog 之後呼叫（76701 → 77968 bytes）；
# 區塊之前未變。舊值：區塊之後 714cfc0c…854e（76701 bytes，origin/main 53f0bd93）。ROSTER_ONLY 區塊未動。
# #353 規劃 r4（全量／超過一批的增量改逐批小交易＋限速；只改基準、保護不減，待需求方追認）：區塊之前 --help
# 新增 PA_BATCH_* 說明、PA_FULL_RESYNC 與離開碼改寫成逐批語意（22468 → 22949 bytes）；區塊之後 sync_pa_build
# 改呼叫 pa_incremental apply（逐批送出、批間暫停、中途失敗即停）、本機端 ssh 連線重用、上方註解改寫
# （77968 → 80410 bytes）。ROSTER_ONLY 區塊未動（下方第二個斷言仍以 #316 合併結果比對）。
# 舊值：區塊之前 2e54518d…ab92f（22468 bytes）、區塊之後 93b123af…682df（77968 bytes，origin/main d63ca987）。
# #398 WP1（只改「區塊之前」基準、保護不減，待需求方追認）：--help 新增 DAILY_SENTINEL_MARKER 說明、
# start_availability_sentinel 在變數存在時寫 marker（22949 → 23828 bytes）；區塊之後未變。
# 舊值：區塊之前 b8242332…0d51（22949 bytes，origin/main 14c0c6b4）。ROSTER_ONLY 區塊未動。
# #398 審核第 1 輪 F2 修正（同卡；只改「區塊之前」基準、保護不減，待需求方追認）：marker 改為啟動哨兵前寫、
# 寫入失敗不啟動，--help 說明同步改寫（23828 → 24241 bytes）；區塊之後未變。
# 舊值：區塊之前 fd979e90…dfd3（23828 bytes，cc3fd2e0；需求方 6543084495 追認）。ROSTER_ONLY 區塊未動。
# #393（已核 PLAN 驗收5／ops/jobs/CUTOVER.md 的共用標記防誤觸）：固定已審來源377f795c，
# 對原main d97bc828只有第117行help（114 bytes）及第145–150行guard（314 bytes）兩段新增；
# 逐段移除這兩段後，整支腳本與d97bc828逐位元組相同，沒有預設業務或ROSTER_ONLY變更。
# 區塊之前24241→24669 bytes；舊hash a12bc146ddcc1eed26852c620bc4ca67514bc831ca7eb25d260a74664f4682dd。
# suffix 80410 bytes及#316合併結果的ROSTER_ONLY 3906 bytes均不變。仍雜湊完整prefix，
# 包含help／guard及所有原業務位元組，不剝除、正規化或略過任何區段；其他模式逐項保護照舊。
# #443 WP-C（核定規劃 §2：game_features 同步改單一交易；只改基準、保護不減，待需求方追認）：區塊之前 --help
# 「會寫什麼」的 game_features 說明改寫、§3.5 訓練閘門註解改寫（24669 → 24717 bytes）；區塊之後拿掉獨立 ssh
# TRUNCATE、新增 _sync_table_exact 與 sync_table 的 SYNC_TABLE_EXACT 分派、game_features 呼叫與略過訊息改寫
# （80410 → 84894 bytes）。ROSTER_ONLY 區塊未動（下方 ROSTER_RESULT 比對照舊）。
# 舊值：區塊之前 14ca9e67…9ad7（24669 bytes）、區塊之後 51ecd63c…424b（80410 bytes，origin/main bef5ac60）。
# #392 WP2（核定規劃 §2：新增 SEASON_REOPEN_ONLY 單表早退模式；只改「區塊之前」基準、保護不減，待需求方追認）：
# 區塊之前 --help 新增該模式的呼叫、環境變數與離開碼說明，並在 POSTSEASON_BOXPA_ONLY 互斥檢查之後、
# TEAM_COMPARISON_ONLY 之前新增 SEASON_REOPEN_ONLY 段（24717 → 29543 bytes）；對 origin/main 5c8d725c 的 diff
# 純新增（72 行、刪除 0 行）。區塊之後 84894 bytes 未變、ROSTER_ONLY 區塊未動。
# 舊值：區塊之前 4cf7b059d22bdf4efdab4b09c5a2fea8dd613890dd2e837c6adb240511c3a876（24717 bytes，origin/main 5c8d725c）。
# #393 P1A 原席審核通過兩段 Mac 交接差異；#316 本體仍獨立逐位元組比對。
# #517（需求方裁定 #517 issuecomment-8084194573：Mac 手動同步預設拒絕、只留名單例外；只改「區塊之前」基準、保護不減）：
# 檔頭註解與 --help 補拒絕說明、停用標記檢查之前新增平台守衛（33893 → 34869 bytes）；區塊之後與 ROSTER_ONLY 區塊未動。
# 舊值：區塊之前 c618a084b27ea51d3aa82b3dc225dda1cf38d98958de039a3436d5c0473471f4（33893 bytes，origin/main c8dd3a43）。
# #478（需求方裁定 #478 issuecomment-8006635508：補正後不得把官方舊值寫回；只改「區塊之後」基準、保護不減）：
# sync_table 只對 batter_pitcher_matchups 多送一段在正式庫端判斷的 SQL，cpbl-scrape-fighting 回 78 時略過該步
# （86580 → 87836 bytes）；區塊之前與 ROSTER_ONLY 區塊未動。舊值：區塊之後 0b983ca6…37ef（origin/main 9f76a43a）。
# #510（正式審核第 1 輪 F1；只改「區塊之後」基準、保護不減，需求方 #510 issuecomment-8112723872 追認）：SYNC_TABLE_EXACT 分派加上「表名是 game_features」
# 與一行註解，讓對戰表不會繞過 #478 的保護（87836 → 88019 bytes）；區塊之前與 ROSTER_ONLY 區塊未動。
# 舊值：區塊之後 daa489f0…9fc4（本分支 c7a5a761）。
OUTSIDE_ROSTER_SHA256 = (
    "44c555444bf6342f00e085adf93f819f2f1973a0d40d9469e03656efa905535a",   # 區塊之前（34869 bytes）
    "51473f8297ef5bf1f8796dd54756490f3bcbe81302033ea83aeeb2e960d61e87",   # 區塊之後（88019 bytes）
)
# #316 的成果（ROSTER_ONLY 區塊本身）以 main 上合併後的版本為準：#293 不得改動它。
ROSTER_RESULT = "a473695dfca536e365b08c44aa2e85374e8f3e69"


def _roster_block(data):
    start = data.index(b'if [ -n "${ROSTER_ONLY:-}" ]; then\n')
    end = data.index(b'if [ -n "${LINEUP_ONLY:-}" ]; then\n', start)
    return data[start:end]


def test_refresh_bytes_outside_roster_only_are_identical_to_release_base():
    current = SCRIPT.read_bytes()
    prefix, suffix = _outside_roster(current)
    got = (hashlib.sha256(prefix).hexdigest(), hashlib.sha256(suffix).hexdigest())
    assert got == OUTSIDE_ROSTER_SHA256, "ROSTER_ONLY 區塊以外的位元組與放行基準（BASE＋#293）不同"
    roster_result = subprocess.check_output(
        ["git", "show", f"{ROSTER_RESULT}:scripts/refresh-cpbl-prod.sh"], cwd=ROOT)
    assert _roster_block(current) == _roster_block(roster_result), "ROSTER_ONLY 區塊與 #316 合併結果不同"


def _run(tmp_path, script_bytes, mode, scopes, failure):
    h = _build_harness(tmp_path)
    script = h["repo"] / "scripts/refresh-cpbl-prod.sh"
    script.unlink()
    script.write_bytes(script_bytes)
    audit = tmp_path / "ordered.jsonl"
    for name in ("docker", "ssh", "uv", "curl"):
        stub = h["bin"] / name
        original = stub.with_name(name + "-stub")
        stub.rename(original)
        _write_exec(stub, f'''#!{sys.executable}
import json, os, sys
with open(os.environ["BOUNDARY_AUDIT"], "a") as f:
    f.write(json.dumps([{name!r}, *sys.argv[1:]]) + "\\n")
os.execv({str(original)!r}, [{str(original)!r}, *sys.argv[1:]])
''')
    _write_exec(h["repo"] / "scripts/backup-prod-db.sh", f'''#!{sys.executable}
import json, os, sys
with open(os.environ["BOUNDARY_AUDIT"], "a") as f:
    f.write(json.dumps(["backup", os.environ.get("BACKUP_DIR"), os.environ.get("BACKUP_KEEP")]) + "\\n")
if os.environ["BOUNDARY_FAILURE"] == "backup": sys.exit(9)
print("/fixture-backup.sql.gz")
''')
    py = h["bin"] / "python3"
    _write_exec(py, f'''#!{sys.executable}
import json, os, sys
if len(sys.argv) > 1 and sys.argv[1].endswith("verify_refresh_info.py"):
    with open(os.environ["BOUNDARY_AUDIT"], "a") as f:
        f.write(json.dumps(["verify", *sys.argv[2:]]) + "\\n")
    sys.stdin.read()
    sys.exit(3 if os.environ["BOUNDARY_FAILURE"] == "verify" else 0)
os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])
''')
    env = {
        "PATH": f"{h['bin']}:/usr/bin:/bin", "HOME": str(tmp_path / "home"),
        "STUB_LOG_DIR": str(h["log"]), "STUB_HELPER_DIR": str(h["helpers"]),
        "STUB_LOCAL_SEQ": json.dumps(FAKE_LOCAL_SEQ), "STUB_PROD_MAX": json.dumps(FAKE_PROD_MAX),
        "VPS": "boundary.invalid", "LOCAL_DB": "boundary-db.invalid",
        "DEPLOY_PATH": "/fixture-deploy", "API_INFO_URL": "https://boundary.invalid/info",
        "BACKUP_DIR": str(tmp_path / "backup"), "BACKUP_KEEP": "3",
        "SKIP_SCRAPE": "1", mode: "1", "BOUNDARY_AUDIT": str(audit),
        "BOUNDARY_FAILURE": failure,
    }
    if scopes is not None:
        env["ROSTER_SCOPES"] = scopes
    result = subprocess.run(["/bin/bash", str(script)], env=env, capture_output=True,
                            text=True, timeout=20, stdin=subprocess.DEVNULL)
    ordered = audit.read_text() if audit.exists() else ""
    # Pipeline peers start concurrently: retain stage order while canonicalizing only
    # adjacent pg_dump/ssh and curl/verifier peers (never reorder sequential stages).
    actions = [json.loads(line) for line in ordered.splitlines()]
    # #353 WP3：data-only 比對前新增「等 /api/info 快取換代」的標頭探測（curl -D -，只讀回應標頭、
    # 不帶內容進 verify）。BASE 沒有這個呼叫；只剔除這一種 curl，其餘命令、payload、順序、退出碼仍逐項
    # 與 BASE 比對（保護不減）。剔除條件釘死在 `-D` 與 `-o /dev/null` 同時出現，不吃到 verify 用的 curl。
    actions = [a for a in actions
               if not (a[0] == "curl" and "-D" in a and "-o" in a and "/dev/null" in a)]
    for i in range(len(actions) - 1):
        left, right = actions[i:i + 2]
        names = {left[0], right[0]}
        dump_pair = names == {"docker", "ssh"} and "pg_dump" in str(left + right)
        if dump_pair or names == {"curl", "verify"}:
            actions[i:i + 2] = sorted([left, right], key=lambda call: call[0])
    ordered = "".join(json.dumps(a) + "\n" for a in actions)
    payloads = [json.loads(p.read_text()) for p in sorted((h["log"] / "ssh").glob("*.json"))]
    def normalize(value):
        return value.replace(str(tmp_path), "<fixture>")
    return result.returncode, normalize(ordered), payloads, result.stdout, result.stderr


@pytest.mark.parametrize("mode", ["LINEUP_ONLY", "POSTSEASON_RESULTS_ONLY"])
@pytest.mark.parametrize("scopes", [None, "2026:C:AAA011,2026:C:ACN011", "invalid scope"])
@pytest.mark.parametrize("failure", ["none", "backup", "verify"])
def test_existing_modes_match_base_commands_payload_order_and_exit(tmp_path, mode, scopes, failure):
    base = _run(tmp_path / "base", _baseline(), mode, scopes, failure)
    current = _run(tmp_path / "current", SCRIPT.read_bytes(), mode, scopes, failure)
    assert current == base
    expected = 9 if failure == "backup" else 68 if failure == "verify" and mode == "POSTSEASON_RESULTS_ONLY" else 0
    assert current[0] == expected, current[3:]
    actions = [json.loads(line) for line in current[1].splitlines()]
    names = [a[0] for a in actions]
    assert "backup" in names
    if failure == "backup":
        assert "ssh" not in names
    else:
        assert names.index("backup") < names.index("ssh")
        payload = "\n".join(p["stdin"] for p in current[2])
        tables = set(re.findall(r"INSERT INTO cpbl\.(\w+)", payload))
        if mode == "LINEUP_ONLY":
            assert tables == {"game_lineup_announcement_revisions"}
            assert "verify" not in names
            assert any("db.migrate" in str(a) for a in actions)
        else:
            assert tables == {"games", "game_schedule_status_revisions", "game_source_revisions", "official_change_signals"}
            assert "verify" in names
            assert not any("db.migrate" in str(a) for a in actions)
    assert not any(word in str(actions) for word in ("cpbl.rosters.sync", "cpbl-scrape", "cpbl-build-features", "cpbl-train", "refresh_log"))
