# scripts/ 可執行入口清冊

> [!warning] 本檔由 `scripts/script_inventory.py` **自動產生**，勿手改。
> 重新產生：`uv run python scripts/script_inventory.py --write`
> 同步偵測器：`tests/test_script_inventory.py`（CI 於每個 PR 與 push main 執行）。

卡片：`DEV-SCRIPT-INVENTORY1`。射程＝三個入口面：`scripts/**`、`docs/research/**/*.py`、`pyproject [project.scripts]`。

## 分類：四類，各自回答「能不能跑、能不能刪」

| 分類 | 檔頭標記 | 應在的位置 | 可以刪嗎 | 可以跑嗎 |
|---|---|---|---|---|
| **常設工具** | `standing` | `scripts/` 頂層 | 不行 | **可以，這就是給你跑的** |
| **CI 繫結守衛** | `ci_guard` | `scripts/ci/` | 不行，刪了 CI 會紅 | **不必，CI 會跑** |
| **一次性產物** | `oneshot` | `docs/research/<CARD-ID>/` | 要需求方裁定 | **不要** |
| **待產品裁定** | `product_pending` | 不動 | 待裁 | 待裁 |

分類推導**與檔案現在放在哪無關**（否則不變式會變成恆真的廢話）：排程可達 → 常設；活文件給出可執行指令 → 常設；pytest 機械載入 → CI 繫結；綁卡且無上述訊號 → 一次性產物；**四項皆無 → fail closed，須具名改判**。

## 檔案系統上可分辨：檔頭標記（不變式 1）

`scripts/**` 的每一支都在檔頭帶一行 `LIFECYCLE:`，內容必須等於機械推導出來的分類：

```
# LIFECYCLE: oneshot · 卡片一次性產物——不要跑；刪除須需求方裁定（INGEST-DEEP-TM-BACKFILL1）
```

**新增腳本沒標、或標錯 → CI 紅。** `docs/research/<CARD-ID>/` 那一面靠**位置本身**分辨，不需要標記。

> [!note] 限度：檔頭標記 `ls` 看不到，要開檔才看得到。
> GitHub 在目錄列表直接渲染本檔（`scripts/README.md`），所以**瀏覽 `scripts/` 的人不必先知道清冊存在**——但在終端機 `ls` 的人仍看不出差別。

## 位置棘輪（不變式 2）——⚠️ 規劃階段的搬遷計畫被不變式 3 否決

規劃階段的方案是把一次性產物 `git mv` 進 `docs/research/<CARD-ID>/`、CI 繫結守衛移入 `scripts/ci/`。**引用完整性掃描一跑就否決了它**：

- 該搬的共 **26** 支；其中 **19** 支的活引用落在本卡射程（`scripts/` ＋ `tests/`）之外
- 阻擋的引用絕大多數是**凍結證據文件裡的重現指令**（`docs/research/<CARD>_RESULTS.md` 的「重現方法：`uv run python scripts/x.py …`」），另有 `src/` 的 docstring 與 3 張活卡的 spec 檔
- 搬走而不同步 ＝ **親手弄壞歷史證據的重現指令**，與 `data_tie_remedy1.py` 的 `FROZEN_FILES` 被抓到的是同一種傷害
- 只搬「免費的 7 支」會製造**更糟的假訊號**：一個只裝了部分成員的 `scripts/ci/`，會讓留在 `scripts/` 的其餘同類看起來像常設工具

**所以本輪零搬動。** 位置債逐支登記如下，**這個集合只能縮不能長**——新增的位置不符即 CI 紅。後續卡以正確射程（含 `docs/research/`、`src/`、他卡 spec）執行時，本表就是工單。

| 入口 | 分類 | 應在 | 射程外活引用（阻擋原因） |
|---|---|---|---|
| `audit_game_recap_data.py` | CI 繫結守衛 | `scripts/ci/` | `docs/research/GAME-RECAP-DATA1_RESULTS.md:29`、`docs/research/GAME-RECAP-DATA1_REVIEW.md:4` |
| `backfill_player_bio_gap1.py` | CI 繫結守衛 | `scripts/ci/` | `docs/archive/tasks/INGEST-PLAYER-BIO-GAP2.md:121`、`docs/research/INGEST-PLAYER-BIO-GAP1_DIAGNOSIS.md:180`、`docs/research/INGEST-PLAYER-BIO-GAP1_DIAGNOSIS.md:192`　…另 1 處 |
| `backfill_player_bio_gap2.py` | CI 繫結守衛 | `scripts/ci/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `check_scoreless_null_folding.py` | 一次性產物 | `docs/research/ML-PITCHER-SCORELESS1/` | `docs/research/ML-PITCHER-SCORELESS1_RESULTS.md:249` |
| `check_splits_pa_split1_results.py` | 一次性產物 | `docs/research/INGEST-SPLITS-PA-SPLIT1/` | `docs/archive/tasks/INGEST-SPLITS-PA-SPLIT1.md:65` |
| `compare_runless_vs_er_streak.py` | 一次性產物 | `docs/research/ML-PITCHER-RUNLESS1/` | `docs/research/ML-PITCHER-RUNLESS1/RESULTS.md:287`、`docs/research/ML-PITCHER-RUNLESS1/RESULTS.md:292`、`docs/research/ML-PITCHER-RUNLESS1/RESULTS.md:338`　…另 1 處 |
| `data_tie_remedy1.py` | CI 繫結守衛 | `scripts/ci/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `data_tz_boundary1.py` | 一次性產物 | `docs/research/DATA-TZ-BOUNDARY1/` | `docs/tasks/DOC-G4-FREEZE-STALE1.md:6` |
| `dryrun_game_tm_fullseason.py` | CI 繫結守衛 | `scripts/ci/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `g4_gate_report.py` | 一次性產物 | `docs/research/INGEST-GAME-TM-REFACTOR1-G4/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `g4_redline1_probe.py` | 一次性產物 | `docs/research/INGEST-GAME-TM-REFACTOR1-G4/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `ibb_ghost1_probe.py` | 一次性產物 | `docs/research/INGEST-SPLITS-IBB-GHOST1/` | `docs/research/INGEST-SPLITS-IBB-GHOST1_RESULTS.md:23`、`docs/research/INGEST-SPLITS-IBB-GHOST1_RESULTS.md:24`、`docs/research/INGEST-SPLITS-IBB-GHOST1_RESULTS.md:25`　…另 5 處 |
| `outcome_leak_compare.py` | 一次性產物 | `docs/research/ML-OUTCOME-LEAK1/` | `docs/research/ML-OUTCOME-LEAK1_RESULTS.md:39` |
| `outcome_simple_calibration_audit.py` | 一次性產物 | `docs/research/ML-OUTCOME-SIMPLE-LEAK2/` | `docs/research/ML-OUTCOME-SIMPLE-LEAK2_RESULTS.md:111`、`docs/research/ML-OUTCOME-SIMPLE-LEAK2_RESULTS.md:255`、`docs/research/ML-OUTCOME-SIMPLE-LEAK2_RESULTS.md:259`　…另 1 處 |
| `reconcile_game_tm.py` | 一次性產物 | `docs/research/INGEST-GAME-TM-REFACTOR1/` | `docs/research/GAME_TM_SHADOW_OBSERVATION.md:43`、`docs/tasks/INGEST-GAME-TM-REFACTOR1-G4.md:141`、`docs/tasks/INGEST-GAME-TM-REFACTOR1.md:62`　…另 1 處 |
| `reconcile_splits_recalc1.py` | 一次性產物 | `docs/research/INGEST-SPLITS-RECALC1/` | `docs/research/INGEST-SPLITS-IBB-GHOST1_RESULTS.md:184` |
| `rehearsal_pa_build.py` | 一次性產物 | `docs/research/GAME-RECAP-PA1-BUILD1/` | `docs/research/GAME-RECAP-PA1-BUILD1_HANDOFF.md:170`、`docs/research/GAME-RECAP-PA1-BUILD1_HANDOFF.md:215`、`docs/research/GAME-RECAP-PA1-BUILD1_HANDOFF.md:50` |
| `replay_schedule_branches.py` | 一次性產物 | `docs/research/INGEST-GAME-TM-REFACTOR1-G4/` | `docs/research/GAME_TM_SHADOW_OBSERVATION.md:141`、`docs/research/GAME_TM_SHADOW_OBSERVATION.md:146` |
| `report_pa_rebuild_fix1.py` | 一次性產物 | `docs/research/GAME-RECAP-PA1-FIX1/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `restate1_reconcile.py` | 一次性產物 | `docs/research/INGEST-SPLITS-IMPORT-RESTATE1/` | `.github/dependabot.yml:71`、`docs/REQUIREMENT_IDEAS.md:25`、`docs/archive/tasks/INGEST-SPLITS-IMPORT-RESTATE1.md:122`　…另 8 處 |
| `strength1_report_tables.py` | CI 繫結守衛 | `scripts/ci/` | `docs/research/GAME-RECAP-WP-STRENGTH1_RESULTS.md:368`、`docs/research/GAME-RECAP-WP-STRENGTH1_RESULTS.md:399`、`docs/research/GAME-RECAP-WP-STRENGTH1_RESULTS.md:49`　…另 1 處 |
| `team_style2_manager_pairs.py` | CI 繫結守衛 | `scripts/ci/` | `docs/research/TEAM-STYLE2_RESULTS.md:104`、`docs/research/TEAM-STYLE2_RESULTS.md:121` |
| `team_style_vectors.py` | 一次性產物 | `docs/research/TEAM-STYLE1/` | `docs/archive/tasks/UX-TEAM-STYLE1.md:49`、`docs/research/TEAM-STYLE1_RESULTS.md:100`、`docs/research/TEAM-STYLE1_RESULTS.md:101`　…另 2 處 |
| `verify_pa_build_fix1.py` | 一次性產物 | `docs/research/GAME-RECAP-PA1-FIX1/` | **無**——射程內可搬，但為避免部分搬動造成假訊號，本輪一併保留 |
| `verify_splits_pa_split1.py` | 一次性產物 | `docs/research/INGEST-SPLITS-PA-SPLIT1/` | `docs/archive/tasks/INGEST-SPLITS-PA-SPLIT1.md:65`、`docs/research/INGEST-SPLITS-PA-SPLIT1_RESULTS.md:19`、`src/cpbl/ingest/splits_pa_merge.py:12` |
| `wp_bio_prior1.py` | CI 繫結守衛 | `scripts/ci/` | `docs/archive/tasks/INGEST-PLAYER-BIO-GAP1.md:10`、`docs/archive/tasks/INGEST-PLAYER-BIO-GAP1.md:44`、`docs/archive/tasks/INGEST-PLAYER-BIO-GAP1.md:72`　…另 7 處 |

## 欄位語意（哪些有機械讀者，哪些沒有）

| 欄位 | 來源 | 過期時誰會知道 |
|---|---|---|
| `分類`／`檔頭標記` | 機械推導 | **CI**——集合漂移、標記與分類不符即紅 |
| `寫入` | W1 AST call-graph ＋ W2 正則 SQL 掃描交叉複算 | **CI**——新的判準不一致即紅 |
| `runnable` | 靜態 argv 守衛偵測（CLI 側沿用 `test_cli_help_guard.py` 的執行期證明） | **CI** |
| `purpose_declared` | module docstring 首句，機械抽取 | **CI**——與原始碼不符即紅 |
| `purpose_verified` | **人工維護** | ⚠️ **沒有機械讀者，會過期** |

> [!warning] `purpose_verified` 是人工欄：**沒有任何機器分得出它是否還為真**。
> 改了函式本體而不動 docstring 與參數，本清冊不會響。本欄只保證「有人在某個時點讀過碼」，不保證「現在仍為真」。

## 計數對帳

- `scripts/**`：**60**
- `docs/research/**/*.py`：**25**
- `pyproject [project.scripts]`：**53**
- **三面總和：138**

檔案面分類分佈：CI 繫結守衛 11、一次性產物 41、待產品裁定 1、常設工具 32

## 寫入面：兩套獨立判準交叉複算

- **W1（AST call-graph）**：從入口函式沿呼叫圖走，是否**可達**一個含寫入 SQL 的函式。跨 `src/cpbl/**` 模組傳遞。
- **W2（正則 SQL 掃描）**：入口的 import 閉包內，是否**存在**含寫入 SQL 動詞的字串字面。不看呼叫圖。

**不取聯集也不取交集**：聯集會把「只是 import 了一個含寫入函式的模組」誤判成寫入者；交集會漏掉「呼叫 `build_splits()` 但自己一行 SQL 都沒有」的真寫入者。不一致者逐支人工裁定，出現**未裁定的新不一致**即 CI 紅，**裁定條目過期**（兩判準已一致）也會 CI 紅——後者是刻意的，`roadmap_lines.py` 的 `GATE_OVERRIDES` 被 `#137` 判為缺陷的理由正是「沒有到期來源」。

- 兩判準皆適用：**127** 支，其中不一致 **36** 支（全部已裁定）
- **只有一套判準：11** 支（`.sh`／`.plist` 沒有 Python AST，W1 結構性不適用）——**這一格沒有交叉複算**，不假裝有
- 判定為寫入型：**63** 支（`scripts/**` 13、`docs/research/` 2、CLI 48）

> [!important] **W1 有一個結構性盲點。**
> `docs/research/ISSUE-383/replace_derived_tables.py` 以 `subprocess.run(['docker'|'ssh', …'psql'], input=sql)` 把 `DELETE` ＋ `COPY` 串進 psql——
> 寫入完全不經過 Python 的 DB cursor，**AST 呼叫圖看不到**，只有 W2 掃字面抓得到。
> 這就是「為什麼要兩套判準」的答案；#416 刪除的 `sync_deep_tm_prod.py` 也是同形。

### 不一致清單（逐支人工裁定）

| 入口 | W1 AST | W2 SQL | 裁定 | 理由 |
|---|---|---|---|---|
| `cpbl-backfill-season` | 唯讀 | 寫 | **寫** | #236：入口經 backfill_* → persist_season_records，以共用 cursor 的 executemany(_STATEMENTS[role], records) 寫入三季表；SQL 從模組常數傳入，W1 無法靜態解析該索引，但 W2 可見 INSERT/ON CONFLICT。 |
| `cpbl-check-livelog` | 唯讀 | 寫 | 唯讀 | #357：兩支 livelog 檢查只跑 SELECT；W2 命中的是 import 閉包 cpbl_gamelog／livelog_replay 的寫入 SQL，本入口只 import 其判定函式與原文讀取器 |
| `cpbl-research-umpire-impact` | 唯讀 | 寫 | 唯讀 | 唯讀研究，產物落檔案 |
| `cpbl-verify-splits` | 唯讀 | 寫 | 唯讀 | 唯讀驗證入口 |
| `docs/research/ISSUE-201/collect_matchup_pre2018.py` | 唯讀 | 寫 | 唯讀 | W2 命中的是 import 閉包 cpbl_fighting.py 的 INSERT；本檔只 import 其 `_token_in`，DB 連線強制 default_transaction_read_only、SQL 全是 SELECT，產物落 --workdir 與 src/cpbl/resources/ 的 JSON |
| `docs/research/ISSUE-383/replace_derived_tables.py` | 唯讀 | 寫 | **寫** | #383 段 2 P-B：W1 的結構性偽陰性（#416 刪除的 sync_deep_tm_prod.py 也是同形）——`replace --apply` 以 `subprocess.run(['docker'\|'ssh', … 'psql'], input=sql)` 送出單一交易的 `DELETE FROM cpbl.<11 表>` ＋ `COPY … FROM stdin`，不經 Python DB cursor。預設（不加 --apply）與 `export` 只走 default_transaction_read_only 的唯讀連線 |
| `docs/research/ISSUE-521/rewrite_splits_2026.py` | 唯讀 | 寫 | **寫** | #521：`apply` 經 `splits_calc.build_splits`／`build_career` 重寫 2026 一個賽別的四張分項表與生涯分項，差異雜湊不等於核准值就整筆回滾；`plan` 是唯讀交易 |
| `docs/research/ML-PITCHER-ER-REBUILD1/cases/build_cases.py` | 唯讀 | 寫 | 唯讀 | 唯讀取樣落 JSON |
| `docs/research/ML-PITCHER-ER-REBUILD1/rebuild_er.py` | 唯讀 | 寫 | 唯讀 | docstring 明寫「本檔只讀 DB、只寫 JSON 到本目錄，不改任何既有模組、不寫任何表」；檔內 `cur.execute` 全是 SELECT |
| `docs/research/ML-WP-VAL-RESAMPLE1/bin_stability.py` | 唯讀 | 寫 | 唯讀 | 唯讀重抽樣分析 |
| `docs/research/ML-WP-VAL-RESAMPLE1/census.py` | 唯讀 | 寫 | 唯讀 | 唯讀普查 |
| `docs/research/ML-WP-VERDICT-ROBUST1/budget_trace.py` | 唯讀 | 寫 | 唯讀 | 唯讀預算追蹤 |
| `docs/research/ML-WP-VERDICT-ROBUST1/compare_verdicts.py` | 唯讀 | 寫 | 唯讀 | 同一份資料同一份指標、只換判定規則的對照，不落表 |
| `docs/research/WP-DISCLOSURE-SYNC1/keyplay_garbage_time.py` | 唯讀 | 寫 | 唯讀 | 唯讀量測：SELECT cpbl.games 與已 published 的打席，算兩種關鍵打席選法各自選中垃圾時間打席的場次數與 \|ΔWP\| 分布；唯一寫入是同目錄的 JSON artifact，不碰 DB |
| `scripts/ability_snapshot.py` | 唯讀 | 寫 | 唯讀 | 唯讀抽驗：呼叫 API helper `_ability_card` 取快照 dump 成 JSON；W2 命中的是 cpbl.api 閉包裡別條路徑的寫入 |
| `scripts/capture_player_ia_fixtures.py` | 唯讀 | 寫 | 唯讀 | 唯讀：打 API 取 payload、截斷後落 web fixtures 檔 |
| `scripts/check_splits_pa_split1_results.py` | 唯讀 | 寫 | 唯讀 | 純讀 artifact JSON 與 RESULTS.md 對數字，完全不開 DB |
| `scripts/data_rules_audit1.py` | 唯讀 | 寫 | 唯讀 | 唯讀稽核；凍結在舊判準供重現當初數字 |
| `scripts/data_tie_remedy1.py` | 唯讀 | 寫 | 唯讀 | 唯讀；只讀 completion 與 games 算並列名次 |
| `scripts/dryrun_game_tm_fullseason.py` | 唯讀 | 寫 | 唯讀 | dry-run：只比對不寫入，卡面即以此為射程 |
| `scripts/g4_gate_report.py` | 唯讀 | 寫 | 唯讀 | 唯讀 Gate 報表 |
| `scripts/g4_phase_a_metrics.py` | 唯讀 | 寫 | 唯讀 | 唯讀觀測指標；凍結在舊判準 |
| `scripts/g4_redline1_probe.py` | 唯讀 | 寫 | 唯讀 | 唯讀探針 |
| `scripts/ibb_ghost1_probe.py` | 唯讀 | 寫 | 唯讀 | 唯讀探針 |
| `scripts/outcome_leak_compare.py` | 唯讀 | 寫 | 唯讀 | 唯讀回測對照，產物落檔案不落 DB |
| `scripts/outcome_simple_calibration_audit.py` | 唯讀 | 寫 | 唯讀 | 唯讀校準稽核 |
| `scripts/pa_transition_taxonomy.py` | 唯讀 | 寫 | 唯讀 | docstring 明宣告唯讀（db_scope=read）；產物是 JSON 與 md，不物化 PA |
| `scripts/pi_job_handoff.py` | 唯讀 | 寫 | 唯讀 | #393：Pi 私庫只做 SELECT、COPY TO 與 READ ONLY 快照核對；送件及狀態檔不寫資料庫 |
| `scripts/pi_night_source.py` | 唯讀 | 寫 | **寫** | #393：確認缺件或更正後，只寫 Pi 私庫 games、賽程異動及官方異動訊號 |
| `scripts/reconcile_game_tm.py` | 唯讀 | 寫 | 唯讀 | 唯讀對帳：比兩條 fetch path，不落表 |
| `scripts/replay_schedule_branches.py` | 唯讀 | 寫 | 唯讀 | Gate 3 補證：對歷史賽程**回放**既有分類邏輯，只讀不落表 |
| `scripts/schedule_watch.py` | 唯讀 | 寫 | 唯讀 | #393：監控讀日誌、收據與健康狀態；通知只寫監控狀態檔，無資料庫寫入 |
| `scripts/team_style2_manager_pairs.py` | 唯讀 | 寫 | 唯讀 | docstring 明寫「唯讀；描述性」——換教練混雜效應檢定 |
| `scripts/verify_pa_build_fix1.py` | 唯讀 | 寫 | 唯讀 | 唯讀驗證 |
| `scripts/verify_splits_pa_split1.py` | 唯讀 | 寫 | 唯讀 | 開頭即 `SET TRANSACTION READ ONLY`，物理上寫不了 |
| `scripts/wp_bio_prior1.py` | 唯讀 | 寫 | 唯讀 | 唯讀先驗分析 |

### 單一判準（`.sh`／`.plist`，無交叉複算）

| 入口 | W2 SQL | 裁定 | 說明 |
|---|---|---|---|
| `backup-prod-db.sh` | 寫 | 唯讀 | W2 命中的 `CREATE TABLE` 在 awk 樣式 `/^CREATE TABLE /{t++}` 裡——那是**數 dump 裡有幾張表**的內容門檻驗證，不是建表。本腳本對 DB 唯讀（`pg_dump`），寫的是本機備份檔。⚠️ 仍是高後果操作：不看 argv、連生產、跑完整 dump |
| `com.cpbl.schedule-watchdog.plist` | 唯讀 | 唯讀 | W2 單獨採信 |
| `com.cpbl.scrape-daily.plist` | 唯讀 | 唯讀 | W2 單獨採信 |
| `com.cpbl.weekly-box-revisions.plist` | 唯讀 | 唯讀 | W2 單獨採信 |
| `com.cpbl.weekly-game-pitches.plist` | 唯讀 | 唯讀 | W2 單獨採信 |
| `postseason-evening.sh` | 寫 | **寫** | W2 單獨採信 |
| `refresh-cpbl-prod.sh` | 寫 | **寫** | W2 單獨採信 |
| `schedule-watchdog.sh` | 唯讀 | 唯讀 | W2 單獨採信 |
| `scrape-daily.sh` | 寫 | **寫** | W2 單獨採信 |
| `weekly-box-revisions.sh` | 寫 | **寫** | W2 單獨採信 |
| `weekly-game-pitches.sh` | 寫 | **寫** | W2 單獨採信 |

## 引用完整性（不變式 3）

全庫 `scripts/<name>.<ext>` 字面路徑共 **1121** 處。**只有 `enforced` 那一面強制**——其餘的過期是歷史事實不是缺陷：

| 面別 | 處數 | 強制？ | 為什麼 |
|---|---:|---|---|
| `scan` | 363 | 回報 | 掃描器產物 JSON 是當時的快照 |
| `enforced` | 275 | ✅ 強制 | `scripts/`、`src/`、活契約與設計文件——壞了就是現在的缺陷 |
| `self` | 249 | 不適用 | 掃描器自身的說明範例 |
| `historical` | 163 | 回報 | `docs/archive/**` 與卡片交付產物＝凍結證據，**本卡射程外** |
| `fixture` | 71 | 不適用 | `tests/**` 的合成路徑；真實路徑壞掉 pytest 自己會紅（更強的機制） |

**壞路徑——歷史面（僅回報）（52）**：

- `docs/archive/REVIEW_GATE_CONTRACT.md:218 → scripts/review_prompt.py`
- `docs/archive/REVIEW_GATE_CONTRACT.md:222 → scripts/workflow_ledger.py`
- `docs/archive/REVIEW_GATE_CONTRACT.md:225 → scripts/review_gate_inventory.py`
- `docs/archive/REVIEW_GATE_CONTRACT.md:260 → scripts/workflow_ledger.py`
- `docs/archive/REVIEW_GATE_CONTRACT.md:284 → scripts/review_gate_preflight.py`
- `docs/archive/TASKS_ARCHIVE.md:66 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-BASELINE-GUARD-DECL1.md:44 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-BASELINE-GUARD-DECL1.md:9 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-CI-RED-OWNERSHIP1.md:9 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-CI-RED-OWNERSHIP1.md:9 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-EVENT-REPAIR-ANCHOR1.md:109 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-EVENT-REPAIR-ANCHOR1.md:9 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-EVENT-REPAIR-ANCHOR1.md:96 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-EVENT-SCHEMA-GUARD1.md:9 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-REVIEW-DEACCEPT-TRAIL1.md:11 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-REVIEW-DEACCEPT-TRAIL1.md:23 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-REVIEW-INDEP-FIELD1.md:67 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-INDEP-FIELD1.md:8 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-GATE1.md:13 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-GATE1.md:13 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-GATE1.md:14 → scripts/review_gate_inventory.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-GATE1.md:14 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-GATE1.md:14 → scripts/workflow_ledger.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-GATE1.md:87 → scripts/review_gate_inventory.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-SELFCHECK1.md:62 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PREFLIGHT-SELFCHECK1.md:8 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-BASE1.md:12 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-BASE1.md:9 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-GATE1.md:11 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-GATE1.md:8 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-GUARD1.md:15 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-GUARD1.md:72 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-GUARD1.md:8 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-REVIEW-PROMPT-GUARD1.md:80 → scripts/review_prompt.py`
- `docs/archive/tasks/DEV-TRAILER-GUARD-SCOPE1.md:78 → scripts/review_prompt.py`
- `docs/archive/tasks/DOC-WORKFLOW-ADOPT1.md:14 → scripts/review_prompt.py`
- `docs/archive/tasks/INGEST-DEEP-TM-BACKFILL1.md:49 → scripts/backup-cpbl-prod.sh`
- `docs/archive/tasks/OPS-CONTROL-PLANE-PR-GUARD1.md:55 → scripts/workflow_ledger.py`
- `docs/archive/tasks/OPS-PROCESS-GUARD1.md:9 → scripts/review_prompt.py`
- `docs/archive/tasks/OPS-REVIEW-BASELINE1.md:8 → scripts/review_prompt.py`
- `docs/archive/tasks/OPS-REVIEW-BASELINE1.md:9 → scripts/review_prompt.py`
- `docs/archive/tasks/OPS-STATE-PLANE-MIG1.md:32 → scripts/state_plane_migrate.py`
- `docs/archive/tasks/OPS-STATE-PLANE-MIG1.md:8 → scripts/state_plane_migrate.py`
- `docs/research/GAME-RECAP-PA1-BUILD1_HANDOFF.md:179 → scripts/backup-cpbl-prod.sh`
- `docs/research/OPS-STATE-PLANE-MIG1_field_mapping.md:107 → scripts/state_plane_migrate.py`
- `docs/research/OPS-STATE-PLANE-MIG1_field_mapping.md:177 → scripts/state_plane_migrate.py`
- `docs/research/OPS-STATE-PLANE-MIG1_field_mapping.md:180 → scripts/state_plane_migrate.py`
- `docs/research/OPS-STATE-PLANE-MIG1_field_mapping.md:3 → scripts/state_plane_migrate.py`
- `docs/research/OPS-STATE-PLANE-MIG1_reconciliation.md:3 → scripts/state_plane_migrate.py`
- `docs/tasks/DEV-ROADMAP-GATE-DERIVED1.md:13 → scripts/roadmap_lines.py`
- `docs/tasks/DEV-ROADMAP-LINES-SILENT-ZERO1.md:13 → scripts/roadmap_lines.py`
- `docs/tasks/DEV-VERIFY-TM-ASSERTS1.md:8 → scripts/verify_deep_tm_backfill.py`

> [!important] 這條不變式是被 `scripts/data_tie_remedy1.py` 的 `FROZEN_FILES` 逼出來的——它以**字面路徑**硬編兩支一次性產物，而 CI 只 import `_streaks_for` 碰不到 `is_frozen`。搬走那兩支會讓守衛靜默回 `False`，零訊號。
> **現在搬走它們會讓 CI 紅**，這就是那個缺陷的修法。

## 高後果必須 `--help` 安全（不變式 4）

判定為**高後果**的入口，argv 必須在主流程前被解析。**既有不合格者具名列入 allowlist**。

高後果 **78** 支（其中非寫入型 **15** 支）。

### 判準的形狀：出口目錄 ＋ 一台可達性引擎

判準**不認得任何一個特定的危險名字**，它問兩件事：

1. **什麼算出口** —— 由 `script_inventory.py` 的 `SINK_MODULES`／`RUNNER_PAYLOAD` **一張表**定義。損害＝這個行程對外部世界造成的改變，而通道是可窮舉的：DB driver、網路、破壞性檔案操作、以及把前三者外包出去的 shell。每條出口只有兩種形狀：**(a) 具名函式庫綁定**（import 了它、呼叫它就是那個效果）與 **(b) 泛用執行器的參數**（`subprocess`／`os.system`／`cursor.execute` 本身無害，效果由參數內容決定）。寫 DB 一直都是 (b) 的一個實例，HTTP 是 (a) 的一個實例。
2. **這個入口碰不碰得到** —— 由 `reachable_effects()` 沿 AST 呼叫圖回答，而它就是 W1（`writes_ast`）用的**同一台引擎**；`writes_ast` 現在只是 `reachable_effects(rel) ∋ db_write` 的別名。

| 效果 | 判準形狀 | 判定依據 |
|---|---|---|
| `db_write`（寫 DB） | W1／W2 交叉複算的**裁定結果**（見寫入面那節），不在此重算 | 呼叫路徑可達即成立 |
| `http`（對外發出網路請求） | (a) 函式庫綁定：`httpx`、`requests`、`urllib.request`、`urllib3`、`aiohttp`、`websockets`、`playwright`、`socket.socket`、`socket.create_connection`；(b) 執行器參數：`(?<![\w-])(curl|wget)(?![\w-])` | 呼叫路徑可達即成立 |
| `remote`（接觸遠端／生產主機） | (a) 函式庫綁定：`paramiko`、`fabric`；(b) 執行器參數：`(\bssh\b|\bscp\b|\brsync\b[^\n]*:|docker\s+exec\s+prod)` | 呼叫路徑可達即成立 |
| `fs_delete`（不可逆刪檔（rm -f／-rf／rmtree）） | (a) 函式庫綁定：`shutil.rmtree`、`os.remove`、`os.unlink`、`os.rmdir`、`os.removedirs`；(b) 執行器參數：`\brm\s+-[a-z]*[rf]` | 呼叫路徑可達即成立 |

> [!warning] **這條判準被改過兩次，兩次都是同一種病。**
> 第一次：只問「寫不寫 DB」，`backup-prod-db.sh` 掉出去——它 `pg_dump` 對 DB 唯讀，於是 `writes=False`、不變式根本不看它，但實測 `--help` 會 ssh 進生產跑整庫 dump、exit 0、產出備份、`rm -f` 掉輪替視窗最舊的那份。
> 第二次（`DEV-SCRIPT-INVENTORY1-R2-001`）：加寬後判準**名為**「接觸遠端」、**實作只認 SSH**，於是 `confirm_live_schema.py` 掉出去——它的 `--help` 會被當成 game ID 拼進 URL 對 `stats.cpbl.com.tw` 發真實請求。
> **兩次都不是「少寫了一條正則」，是「判準的名字承諾了一致性、實作沒有給」。**所以第二次的修法不是再加一條，是把「出口是什麼」與「碰不碰得到」拆開。

> [!important] **為什麼不掃 import 閉包**（W2 的射程，也是本判準改版前對 `.py` 用的射程）。
> `httpx` 在 `cpbl.*` 相依圖裡到處都是，掃閉包會把只 import 了一個常數的唯讀腳本判成打網路的。**現算的差額**（每次重生清冊時重新量，不寫死；母體限 `.py` 入口 127 支，`.sh` 沒有 import 圖故不在本對照內）：閉包法命中 **63** 支、呼叫圖法 **47** 支，閉包法多出來的 **16** 支即誤判面。
> 最刺眼的一支是 `check_splits_pa_split1_results.py`——它從 `cpbl.ingest.cpbl_player_detail` **只 import 了 `APART_COMBOS` 這個 list 常數**，閉包法照樣判它打網路。**誤判要靠 allowlist 消化，而每多一條 allowlist 就離 `roadmap_lines.py` 的 `GATE_OVERRIDES` 近一步**——這裡要的是精確，不是寬。

閉包法多判、呼叫圖法不判的 16 支：`cpbl-check-livelog`、`cpbl-classify-pitches-v2`、`cpbl-pregame-publish`、`cpbl-replay-livelog-extra`、`docs/research/DEV-CLI-HELP-GUARD1/audit_cli_help.py`、`docs/research/ISSUE-201/collect_matchup_pre2018.py`、`docs/research/ISSUE-521/rewrite_splits_2026.py`、`scripts/alert_ping.py`、`scripts/check_splits_pa_split1_results.py`、`scripts/data_tie_remedy1.py`、`scripts/g4_gate_report.py`、`scripts/g4_phase_a_metrics.py`、`scripts/ibb_ghost1_probe.py`、`scripts/pi_job_handoff.py`、`scripts/pi_night_source.py`、`scripts/verify_splits_pa_split1.py`

反向（呼叫圖判、閉包法不判）0 支——閉包法是呼叫圖法的**超集**，故精確度差額全在誤判方向。

> [!note] **限度**（逐條實測，不是宣稱）：
> - 出口若經由**型別靜態解析不了的值**抵達（`client.get(...)` 的 `client` 是傳進來的參數、`getattr` 呼叫、callback），呼叫圖看不到。本 repo 的慣用法是 `_client()` 先建再傳，建構點落在呼叫路徑上，故實測未產生假陰性——但這是**慣用法的性質，不是判準的保證**。
> - 跨模組只解析 `cpbl.*`；第三方套件內部的呼叫圖不展開。
> - `import cpbl.x`（不點名符號）退回整個模組效果的聯集，精確度降回閉包等級。
> - `.sh`／`.plist` 沒有 Python AST，退回對整份檔案跑同一張表的 payload 正則——**看得到出口在不在，看不到入口碰不碰得到**，與 W1 對 shell 不適用是同一個結構性事實。

原則上本卡只加不變式、不改既有腳本行為（那會讓本卡從盤點變成改一批腳本），但需求方對**排程 shell** 推翻了這個處置：`refresh-cpbl-prod.sh`／`scrape-daily.sh`／`weekly-game-pitches.sh` 與 `sync_deep_tm_prod.py`（#416 已刪）**同級**——探索動作即造成損害——而破壞半徑更大（後者 DROP 一張表，`refresh-cpbl-prod.sh` 是整條生產同步鏈）。`backup-prod-db.sh` 是判準加寬後補上的第四支。四支皆已加 argv 守衛並不列下表，證明見 `tests/test_shell_help_guard.py`。

### 一次性產物也要守衛（需求方裁定 2026-08-15：加守衛，不要留紀錄）

`R2-001` 修法後新納入射程的兩支（`confirm_live_schema.py`、`replay_schedule_branches.py`）**已加 argv 守衛，不列下表**。

執行者原本主張具名放行，理由是「一次性產物本來就沒人該跑，所以守衛買到的是對一個已被禁止的動作的保護」。**需求方推翻，三條理由：**

1. **`--help` 不是「跑它」，是「想知道它是什麼」**——那個前提不成立。本 repo 已有兩次 `--help` 觸發真實爬蟲的事故（`cpbl-scrape-pitches --help` 2026-08-05、`refresh-cpbl-prod.sh --help` 2026-08 本週），這會是同形狀的第三次。`replay_schedule_branches.py --help` 抓的是六個月賽程，直接踩到 `CLAUDE.md` 爬蟲紅線第 2 條（連續冷啟動會讓節流升級）。
2. **「標記＋位置就是防線」正是本 repo 反覆在修的那個病。** `OPS-BACKUP-EMPTY1` 的教訓逐字是「檢查看得見的標記，而非該成立的性質」（86 份 20-byte 空檔每一份都通過 `gzip -t`）。一行寫著「不要跑」的註解是**標記**，守衛才是**性質**——而本輪的主要成果正是把不變式 4 的判準從「命名危險」改成「問呼叫圖」，同一輪不該在隔壁段落主張註解可以當防線。
3. **成本有界而傷害沒有。** 執行者當時舉的成本是「加守衛會讓 `docs/research/TIME-SEMANTICS-CONTRACT1/inventory.json:84,96` 記的行號失準」——行號確實移動了（43／48 → 80／85），但**實測不觸發任何檢查**：引用完整性只認 `scripts/<name>.<ext>` 字面路徑，`docs/research/` 下的路徑不在觀測面內（該檔對 `confirm_live_schema.py` 零命中），而該 JSON 的引用面別是 `scan`＝快照，本表上方已明載「過期是歷史事實不是缺陷」。相對地，爬蟲節流升級的代價是整條每日鏈的可用性，且已經發生過。

⚠️ 執行者有一點沒被推翻、也確實成立：**守衛擋不住真正的覆寫路徑**——帶一個合法 gid 跑 `confirm_live_schema.py`，一樣會覆寫 `request_log.json`。那是另一個威脅模型（刻意 vs 意外），守衛關掉的是會發生的那一個。剩下那條由檔頭標記與位置承擔，並已寫進該支的 `--help` 用法「會寫什麼」段。

兩支的守衛走 `.py` 的判準（`argparse` 在主流程前 `parse_args`），不是 shell 的控制流；用法涵蓋「在做什麼／會寫什麼／怎麼呼叫」三段。執行期零請求由 `tests/test_script_inventory.py` 以**副本 ＋ 假 httpx 留痕**逐支證明，負控制（改回修法前的形狀）實測 `--help` 會走到 `httpx.Client()` ＋ `.get`。

目前沒有具名例外：高後果入口的 `--help` 不安全者已清零（#416）。

> [!note] 判準沿用 `tests/test_cli_help_guard.py`，不另立一套。
> CLI 側該檔以**執行期密封探針**證明（所有 I/O 出口 stub 化後才呼叫 `main()`）；
> `.py` 的 `scripts/` 側因本卡紅線**不得執行任何腳本**，改以**靜態**近似：「有 argparse 且入口在主流程前呼叫 `parse_args`」。
> **限度**：靜態判準證明不了「parse_args 之後才有副作用」，只證明 argv 有被解析。

### shell 的守衛：一份 canonical 控制流，四份 inline 逐字相同

shell 沒有 argparse，判準原本是一條寬鬆正則（「有 `getopts`／`case $1`／`usage` 就算 safe」）。**那條正則量不到一致性**，而一致性正是這裡出事的地方：四支的守衛由同一個執行者在同一天寫出（`4956546`、`3833638`），**幾小時內就漂成三個變體**——兩支一種、`weekly-game-pitches.sh` 拒絕訊息不同、`scrape-daily.sh` 少一個分支。這與不變式 4 的兩次失敗是同一種病：**名字承諾了一致性，實作沒有給**。

修法是把兩件本來就不同性質的事拆開：

| | 誰負責 | 要不要一致 |
|---|---|---|
| **`--help` 守衛**（控制流） | `script_inventory.SHELL_GUARD_CANONICAL` | ✅ 四份與 canonical **逐字相同**，不符即 CI 紅 |
| **位置參數契約**（拒絕與補救訊息） | 各腳本自己，排在守衛之後 | ❌ **應該**逐支不同——「不接受位置參數」vs「只接受 `fast`」、補救是環境變數 vs `YEAR=`，共用反而是錯的 |
| **`usage` 內容** | 各腳本自己 | ❌ 同上，且 `test_usage_bodies_are_pairwise_distinct` 釘住四份互不相同 |

一致性由 `help_safety()` 本身保證，不是靠一條額外的測試：**控制流與 canonical 不逐字相同就拿不到 `safe`**，於是掉進不變式 4 的射程、需要具名放行——CI 直接紅。形狀沿用 `#138` 的 `_SCHEDULE_SELECTION_KEYS`（一份來源、多個消費者派生），不是靠人記得對齊。

> [!warning] **刻意不做成 sourced library**（`. scripts/lib/argv_guard.sh`）。
> `source` 那一行跑在守衛之前：函式庫路徑錯或檔案不見時，腳本會**死在印出用法之前**，而那正是守衛要防的失敗模式；它也會破壞「守衛必須是第一件事」的靜態錨點。守衛必須實體留在檔案最前面、零執行期相依，由 `test_guard_is_inline_not_sourced` 釘住。

> [!note] **失效面**：canonical 只涵蓋「這個 repo 現行的那一種寫法」。`getopts` 風格的守衛在新判準下會被判 `unsafe`——這是刻意的取捨（一種寫法換來可逐字比對），代價是未來若真的需要第二種形狀，得先擴充 canonical 而不是各寫各的。另外，逐字比對證明的是**四份一樣**，不是**這一份是對的**；「對不對」由本節下方那組執行期證明（副本 ＋ 假樁）負責。

四支的 `--help` 零外部呼叫、零檔案產出，由 `tests/test_shell_help_guard.py` 以**副本 ＋ 假樁**逐支證明，並釘住「守衛之前不得有副作用」；該檔的 `test_every_safe_shell_is_covered_here` 使「清冊判 safe 卻沒人證明」直接 CI 紅。

## 清冊：`scripts/**`（60）

| 入口 | 分類 | 位置 | 應在 | 寫入 | runnable | 卡 | purpose_declared | purpose_verified |
|---|---|---|---|---|---|---|---|---|
| `audit_game_recap_data.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | 唯讀 | ✅ --help 安全 | GAME-RECAP-DATA1 | GAME-RECAP-DATA1：賽事復盤資料覆蓋與 canonical 打席契約唯讀稽核。 | ⚠️ 未查證 |
| `backfill_player_bio_gap1.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | **寫** | ✅ --help 安全 | INGEST-PLAYER-BIO-GAP1 | INGEST-PLAYER-BIO-GAP1：補齊 players 缺 country／birthday 的一次性 bio 重爬。 | ⚠️ 未查證 |
| `backfill_player_bio_gap2.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | **寫** | ✅ --help 安全 | INGEST-PLAYER-BIO-GAP2 | INGEST-PLAYER-BIO-GAP2：補齊 14 人的 handedness 與 batch 2 其餘 bio 欄。 | ⚠️ 未查證 |
| `data_tie_remedy1.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | 唯讀 | ✅ --help 安全 | DATA-TIE-REMEDY1 | DATA-TIE-REMEDY1：5 場 0:0 隱形和局的取證、補爬與影響評估。 | ⚠️ 未查證 |
| `dryrun_game_tm_fullseason.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | 唯讀 | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1-G4 | INGEST-GAME-TM-REFACTOR1-G4 Phase A：全季唯讀 dry-run 對帳（單場 API vs 正式表存量）。 | ⚠️ 未查證 |
| `strength1_report_tables.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | 唯讀 | ✅ --help 安全 | GAME-RECAP-WP-STRENGTH1 | 由 canonical artifact 產生 GAME-RECAP-WP-STRENGTH1 報告的數字區塊。 | ⚠️ 未查證 |
| `team_style2_manager_pairs.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | 唯讀 | ✅ --help 安全 | TEAM-STYLE2 | TEAM-STYLE2 換教練混雜效應檢定（唯讀；描述性）。 | ⚠️ 未查證 |
| `wp_bio_prior1.py` | CI 繫結守衛 | `scripts/` | ⚠️ `scripts/ci/` | 唯讀 | ✅ --help 安全 | ML-WP-BIO-PRIOR1 | ML-WP-BIO-PRIOR1：WP 賽前先驗 bio 方向研究 spike（唯讀；協定見預註冊 spec）。 | ⚠️ 未查證 |
| `check_scoreless_null_folding.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/ML-PITCHER-SCORELESS1/` | 唯讀 | ⚠️ --help 不安全 | ML-PITCHER-SCORELESS1 | 窮舉「把缺值折成有效值」的寫法（ML-PITCHER-SCORELESS1 紅線 2 的守衛）。 | ⚠️ 未查證 |
| `check_splits_pa_split1_results.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-SPLITS-PA-SPLIT1/` | 唯讀 | ⚠️ --help 不安全 | INGEST-SPLITS-PA-SPLIT1 | RESULTS 引用數字 ↔ artifact 一致性檢查（REVIEW-008 F1 的防再犯守衛）。 | ⚠️ 未查證 |
| `compare_runless_vs_er_streak.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/ML-PITCHER-RUNLESS1/` | 唯讀 | ✅ --help 安全 | ML-PITCHER-RUNLESS1 | ML-PITCHER-RUNLESS1：失分口徑 vs 自責分口徑的**逐人對照**與**媒體數字檢查點**。 | ⚠️ 未查證 |
| `data_rules_audit1.py` | 一次性產物 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | DATA-RULES-AUDIT1 | DATA-RULES-AUDIT1：規章→資料判讀的偽陽偽陰審計（**唯讀**）。 | ⚠️ 未查證 |
| `data_tz_boundary1.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/DATA-TZ-BOUNDARY1/` | 唯讀 | ✅ --help 安全 | DATA-TZ-BOUNDARY1 | DATA-TZ-BOUNDARY1：日期界線時區用點盤點（**唯讀**，artifact 由本腳本產生）。 | ⚠️ 未查證 |
| `g4_gate_report.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-GAME-TM-REFACTOR1-G4/` | 唯讀 | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1-G4 | INGEST-GAME-TM-REFACTOR1-G4 Phase A：gate 判定與凍結例外後的紅線 1 複判（唯讀）。 | ⚠️ 未查證 |
| `g4_phase_a_metrics.py` | 一次性產物 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1-G4 | INGEST-GAME-TM-REFACTOR1-G4 Phase A：唯讀量測三件套（全部產 artifact，不得人工轉述）。 | ⚠️ 未查證 |
| `g4_redline1_probe.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-GAME-TM-REFACTOR1-G4/` | 唯讀 | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1-G4 | INGEST-GAME-TM-REFACTOR1-G4 Phase A：紅線 1／3 的歸因探針（唯讀，產 artifact）。 | ⚠️ 未查證 |
| `ibb_ghost1_probe.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-SPLITS-IBB-GHOST1/` | 唯讀 | ✅ --help 安全 | INGEST-SPLITS-IBB-GHOST1 | INGEST-SPLITS-IBB-GHOST1 探針：零投球「故四」幽靈島的官方語意查證。 | ⚠️ 未查證 |
| `outcome_leak_compare.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/ML-OUTCOME-LEAK1/` | 唯讀 | ⚠️ --help 不安全 | ML-OUTCOME-LEAK1 | ML-OUTCOME-LEAK1 一次性留痕：跑走查回測但**不寫入** model_versions。 | ⚠️ 未查證 |
| `outcome_simple_calibration_audit.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/ML-OUTCOME-SIMPLE-LEAK2/` | 唯讀 | ⚠️ --help 不安全 | ML-OUTCOME-SIMPLE-LEAK2 | ML-OUTCOME-SIMPLE-LEAK2 留痕：校準斜率閘門重校的全部依據，**不寫入** DB／artifact。 | ⚠️ 未查證 |
| `reconcile_game_tm.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-GAME-TM-REFACTOR1/` | 唯讀 | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1 | INGEST-GAME-TM-REFACTOR1 Gate 2：單場 API vs 逐投手 logs 逐列等價對帳（唯讀，不寫 DB）。 | ⚠️ 未查證 |
| `reconcile_splits_recalc1.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-SPLITS-RECALC1/` | **寫** | ✅ --help 安全 | INGEST-SPLITS-RECALC1 | INGEST-SPLITS-RECALC1 重建對帳：diff 必須逐格等於已查核的預期 delta。 | ⚠️ 未查證 |
| `rehearsal_pa_build.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/GAME-RECAP-PA1-BUILD1/` | **寫** | ✅ --help 安全 | GAME-RECAP-PA1-BUILD1 | GAME-RECAP-PA1-BUILD1 production rehearsal：DB 層 reconciliation / atomic swap / 冪等。 | ⚠️ 未查證 |
| `replay_schedule_branches.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-GAME-TM-REFACTOR1-G4/` | 唯讀 | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1-G4 | Gate 3 條件 3 補證：對歷史賽程回放既有分類邏輯，證明延期/保留賽分支在真實資料上跑過。 | ⚠️ 未查證 |
| `report_pa_rebuild_fix1.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/GAME-RECAP-PA1-FIX1/` | 唯讀 | ✅ --help 安全 | GAME-RECAP-PA1-FIX1 | GAME-RECAP-PA1-FIX1 全庫重建驗收報告：對 DB 實際狀態窮舉（非 dry-run）。 | ⚠️ 未查證 |
| `restate1_reconcile.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-SPLITS-IMPORT-RESTATE1/` | **寫** | ✅ --help 安全 | INGEST-SPLITS-IMPORT-RESTATE1 | INGEST-SPLITS-IMPORT-RESTATE1：分項重建的前後快照與變動歸因對帳。 | ⚠️ 未查證 |
| `team_style_vectors.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/TEAM-STYLE1/` | 唯讀 | ✅ --help 安全 | TEAM-STYLE1 | TEAM-STYLE1 球隊球風向量計算（唯讀；描述性）。 | ⚠️ 未查證 |
| `verify_pa_build_fix1.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/GAME-RECAP-PA1-FIX1/` | 唯讀 | ✅ --help 安全 | GAME-RECAP-PA1-FIX1 | GAME-RECAP-PA1-FIX1 對帳：修正前後的打席切分與出局數，全母體窮舉。 | ⚠️ 未查證 |
| `verify_splits_pa_split1.py` | 一次性產物 | `scripts/` | ⚠️ `docs/research/INGEST-SPLITS-PA-SPLIT1/` | 唯讀 | ✅ --help 安全 | INGEST-SPLITS-PA-SPLIT1 | INGEST-SPLITS-PA-SPLIT1 查證（iteration 3）：`splits_calc` 重複計打席的範圍與選手層級影響。 | ⚠️ 未查證 |
| `capture_player_ia_fixtures.py` | 待產品裁定 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | UX-PLAYER-IA1 | 擷取球員頁 IA prototype 用的真實 fixture（UX-PLAYER-IA1）。 | ⚠️ 未查證 |
| `ability_snapshot.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ⚠️ --help 不安全 | ABILITY-2 | 能力值卡回歸快照：跨年代抽驗球員的各軸 PR/總評/組成 dump 成 JSON。 | 能力值卡回歸抽驗；docstring 明寫改前後各跑一次再 diff |
| `alert_ping.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | 外部心跳服務（healthchecks.io）的 ping／Management API 小模組（#358 WP1）。 | ⚠️ 未查證 |
| `alert_watch.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | FI-S4 | 本機告警 watcher（#358 WP6＋WP3'；launchd job `com.cpbl.alert-watch`，每 300 秒一次）。 | ⚠️ 未查證 |
| `backup-prod-db.sh` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | OPS-BACKUP-EMPTY1 | 備份並驗證整個 production 資料庫（alpha_db：cpbl schema ＋ 主站 public schema）； stdout 只輸出備份路徑。 | 備整庫並驗內容門檻（OPS-BACKUP-EMPTY1 的產物，已是常設） |
| `change_scale.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | 依改動的檔案判斷部署規模：要不要部署、換哪一邊、有沒有 migration（#512）。 | ⚠️ 未查證 |
| `com.cpbl.schedule-watchdog.plist` | 常設工具 | `scripts/` | ✅ | 唯讀 | — | — | — | ⚠️ 未查證 |
| `com.cpbl.scrape-daily.plist` | 常設工具 | `scripts/` | ✅ | 唯讀 | — | — | — | ⚠️ 未查證 |
| `com.cpbl.weekly-box-revisions.plist` | 常設工具 | `scripts/` | ✅ | 唯讀 | — | — | — | ⚠️ 未查證 |
| `com.cpbl.weekly-game-pitches.plist` | 常設工具 | `scripts/` | ✅ | 唯讀 | — | — | — | ⚠️ 未查證 |
| `compare_head_managers.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | 歷任總教練全面比對（#494）：正式站回應存檔，逐列比對兩頁、戰績、任期、冠軍數、球風標記與修正前後差異。 | ⚠️ 未查證 |
| `jobs.py` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | — | #393 Linux jobs：沿原業務入口直寫同一 DB；排程生命週期由主站承接。 | ⚠️ 未查證 |
| `pa_transition_taxonomy.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | GAME-RECAP-PA1-TAXONOMY1 | GAME-RECAP-PA1-TAXONOMY1：canonical PA 狀態機 transition taxonomy 唯讀稽核。 | canonical taxonomy 的產生器（唯讀）；產物勿手改，改了要重跑 |
| `pi_evening_handoff.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ⚠️ --help 不安全 | — | 由 jobs.py 的 Pi 晚間路徑發送 Box／PA 和評估 metadata，並點讀自己的回執。 | ⚠️ 未查證 |
| `pi_job_handoff.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ⚠️ --help 不安全 | — | 由 jobs.py 的 Pi 每日與週跑路徑唯讀封裝私庫資料，並送往既有收件端。 | ⚠️ 未查證 |
| `pi_night_results.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ⚠️ --help 不安全 | — | 由 jobs.py 的 Pi 晚間路徑封裝差異，待群組所有回執再推進本機狀態。 | ⚠️ 未查證 |
| `pi_night_source.py` | 常設工具 | `scripts/` | ✅ | **寫** | — | — | 由 jobs.py 的 Pi 晚間路徑按已驗欄位補取資料，只寫 Pi 私庫與本機狀態。 | ⚠️ 未查證 |
| `postseason-evening.sh` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | — | 常設的事件觸發晚間鏈（#268 WP3；#365 起全年安裝，A／E／C 有排定比賽的夜晚才動作，其餘喚醒 plan 回 quiet 即退出）。 | ⚠️ 未查證 |
| `pregame_rehearsal.py` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | — | 賽前看點歷史演練（#396 WP3）：在隔離庫把資料截到某一天之前，用注入的時鐘跑同一段發布程式。 | ⚠️ 未查證 |
| `prod_availability.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | 正式站可用性偵測器（#353 WP4）：每日鏈哨兵（sentinel）＋部署後首請求探針（probe）。 | ⚠️ 未查證 |
| `reconcile_scoreless_streak.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | ML-PITCHER-SCORELESS1 | 窮舉對帳：連續無自責分局數（ML-PITCHER-SCORELESS1）＋連續無失分局數（ML-PITCHER-RUNLESS1）。 | 窮舉對帳；AI_RUNBOOK:380 寫「改動演算法後必跑」，義務靠人記得 |
| `refresh-cpbl-prod.sh` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | — | CPBL 本機資料同步到正式站。 | 本機同步生產的主鏈；在 Mac 上除 ROSTER_ONLY=1 外一律拒絕（#517）；ROSTER_ONLY 的 v2 角色以 ROSTER_SCOPES 明示兩隊，schema不足在備份前拒絕；完整鏈呼叫 backup-prod-db.sh 與 verify_refresh_info.py |
| `refresh_status.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | OPS-SCHEDULE-FAILURE-BLIND1 | Write and inspect machine-readable daily refresh status files. 兩種產物，語意不同，不要混用： 1. `logs/last-*.json`（`start`／`finish` 寫）——**最近一次**執行的完整快照，供人／AI 接手診斷。 | 每日鏈的狀態記錄輔助（寫狀態／歷史 JSON）；launchd 觸發時另經 alert_ping.py 送 daily 心跳（#358，fail-open） |
| `results_check.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | 正式站缺賽果檢查（#477）：一軍比賽日過了還沒有賽果，就開一張 GitHub Issue 通知需求方。 | 預設只查、不寫；加 --create 會在 GitHub 開、指派 Issue 與留言（不寫資料庫），只給 results-check.yml 的排程用 |
| `schedule-watchdog.sh` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | OPS-SCHEDULE-FAILURE-BLIND1 | 排程偵測器的 launchd 入口（OPS-SCHEDULE-FAILURE-BLIND1／#132）。 | ⚠️ 未查證 |
| `schedule_watch.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | OPS-SCHEDULE-FAILURE-BLIND1 | 排程缺席／失敗偵測器（OPS-SCHEDULE-FAILURE-BLIND1／#132）。 | ⚠️ 未查證 |
| `scrape-daily.sh` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | YYYYMMDD-HHMM | 每日本機自動爬取（由 launchd 觸發，免手動 CLI）。 | launchd 每日 10:10 觸發，呼叫 refresh-cpbl-prod.sh 並用 refresh_status.py 記狀態 |
| `script_inventory.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | DEV-SCRIPT-INVENTORY1 | DEV-SCRIPT-INVENTORY1：可執行入口清冊的**產生器**。 | ⚠️ 未查證 |
| `season_reminders.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | 球季日期提醒（#478）：到了該有人處理的時候，自動開一張 GitHub Issue。 | ⚠️ 未查證 |
| `verify_refresh_info.py` | 常設工具 | `scripts/` | ✅ | 唯讀 | ✅ --help 安全 | — | Fail unless /api/info exposes a recent successful refresh marker. | 同步後打 /api/info 驗證，唯讀 |
| `weekly-box-revisions.sh` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | DATA-BOX-REVISION-SNAPSHOT1 | 每週一次的 box 深度重抓（DATA-BOX-REVISION-SNAPSHOT1 深度層）。 | ⚠️ 未查證 |
| `weekly-game-pitches.sh` | 常設工具 | `scripts/` | ✅ | **寫** | ✅ --help 安全 | INGEST-GAME-TM-REFACTOR1-G4 | 每週一次的逐球全季重跑（INGEST-GAME-TM-REFACTOR1-G4 Phase A）。 | ⚠️ 未查證 |

## 清冊：`docs/research/**/*.py`（25）

| 入口 | 分類 | 位置 | 應在 | 寫入 | runnable | 卡 | purpose_declared | purpose_verified |
|---|---|---|---|---|---|---|---|---|
| `audit_cli_help.py` | CI 繫結守衛 | `docs/research/DEV-CLI-HELP-GUARD1/` | ✅ | 唯讀 | ✅ --help 安全 | DEV-CLI-HELP-GUARD1 | DEV-CLI-HELP-GUARD1 盤點工具：掃描 pyproject `[project.scripts]` 全部入口的 --help 行為。 | ⚠️ 未查證 |
| `replace_derived_tables.py` | CI 繫結守衛 | `docs/research/ISSUE-383/` | ✅ | **寫** | ✅ --help 安全 | ISSUE-383 | #383 段 2 P-B：11 張衍生表的受守衛整表替換（PLAN-v4 §3.2 P-B、§4 S2-3a／S2-3、§6）。 | ⚠️ 未查證 |
| `rewrite_splits_2026.py` | CI 繫結守衛 | `docs/research/ISSUE-521/` | ✅ | **寫** | ✅ --help 安全 | ISSUE-521 | #521 一次性：在單一交易內重寫 2026 一個賽別的分項與生涯分項，差異必須等於演練核准的內容。 | ⚠️ 未查證 |
| `scan_g4_freeze.py` | 一次性產物 | `docs/research/DOC-G4-FREEZE-STALE1/` | ✅ | 唯讀 | ✅ --help 安全 | DOC-G4-FREEZE-STALE1 | DOC-G4-FREEZE-STALE1：全庫 G4 觀測凍結陳述盤點（唯讀）。 | ⚠️ 未查證 |
| `confirm_live_schema.py` | 一次性產物 | `docs/research/INGEST-SCORELESS-INNING-PITCHER1/` | ✅ | 唯讀 | ✅ --help 安全 | INGEST-SCORELESS-INNING-PITCHER1 | 單次確認請求：對一場「未落在 G4 保存樣本內」的完成場重取 schema。 | ⚠️ 未查證 |
| `probe_inning_pitcher.py` | 一次性產物 | `docs/research/INGEST-SCORELESS-INNING-PITCHER1/` | ✅ | 唯讀 | ✅ --help 安全 | INGEST-SCORELESS-INNING-PITCHER1 | INGEST-SCORELESS-INNING-PITCHER1：stats.cpbl 單場 API 逐局責任投手粒度查證。 | ⚠️ 未查證 |
| `collect_matchup_pre2018.py` | 一次性產物 | `docs/research/ISSUE-201/` | ✅ | 唯讀 | ✅ --help 安全 | ISSUE-201 | #201 一次性本機收集：首批缺口配對的 ≤2017 官方逐年投打對決列 → 唯讀 JSON 資源。 | ⚠️ 未查證 |
| `rebas_id_map.py` | 一次性產物 | `docs/research/ISSUE-457/` | ✅ | 唯讀 | ✅ --help 安全 | ISSUE-457 | #457 一次性：REBAS `playerId` ↔ 中職十碼 `acnt` 對照（2023–2026 一軍例行賽）。 | ⚠️ 未查證 |
| `build_cases.py` | 一次性產物 | `docs/research/ML-PITCHER-ER-REBUILD1/cases/` | ⚠️ `docs/research/ML-PITCHER-ER-REBUILD1/` | 唯讀 | ⚠️ --help 不安全 | ML-PITCHER-ER-REBUILD1 | `earned_rule_boundary` 分層討論案例集產生器（唯讀，不改任何計算碼）。 | ⚠️ 未查證 |
| `gate_ablation.py` | 一次性產物 | `docs/research/ML-PITCHER-ER-REBUILD1/` | ✅ | 唯讀 | ⚠️ --help 不安全 | ML-PITCHER-ER-REBUILD1 | 逐 fail-closed 閘門的消融對照（卡面紅線「fail-closed 不得雙向濫用」的證據產生器）。 | ⚠️ 未查證 |
| `rebuild_er.py` | 一次性產物 | `docs/research/ML-PITCHER-ER-REBUILD1/` | ✅ | 唯讀 | ✅ --help 安全 | ML-PITCHER-ER-REBUILD1 | ML-PITCHER-ER-REBUILD1：從 `cpbl.game_livelog` 逐事件重建每位投手每場的 自責分（earned runs）、失分（runs）與出局數（outs），並與官方 `cpbl.pitching_gamelog` **三維對帳**。 | ⚠️ 未查證 |
| `bin_stability.py` | 一次性產物 | `docs/research/ML-WP-VAL-RESAMPLE1/` | ✅ | 唯讀 | ✅ --help 安全 | ML-WP-VAL-RESAMPLE1 | ML-WP-VAL-RESAMPLE1：池化十分位「顯著性」對 bootstrap seed 的穩健度（唯讀）。 | ⚠️ 未查證 |
| `census.py` | 一次性產物 | `docs/research/ML-WP-VAL-RESAMPLE1/` | ✅ | 唯讀 | ✅ --help 安全 | ML-WP-VAL-RESAMPLE1 | ML-WP-VAL-RESAMPLE1：受影響打席母體的**逐季**普查（唯讀；由指令產生，非人工聲明）。 | ⚠️ 未查證 |
| `compare.py` | 一次性產物 | `docs/research/ML-WP-VAL-RESAMPLE1/` | ✅ | 唯讀 | ✅ --help 安全 | ML-WP-VAL-RESAMPLE1 | ML-WP-VAL-RESAMPLE1：VAL1 指標的三路對照（canonical / 今日舊讀法 / 今日修正）。 | ⚠️ 未查證 |
| `budget_trace.py` | 一次性產物 | `docs/research/ML-WP-VERDICT-ROBUST1/` | ✅ | 唯讀 | ✅ --help 安全 | ML-WP-VERDICT-ROBUST1 | ML-WP-VERDICT-ROBUST1 §A — 邊界分箱在 v2 與 v3 兩種讀法下的可重現性實測。 | ⚠️ 未查證 |
| `compare_verdicts.py` | 一次性產物 | `docs/research/ML-WP-VERDICT-ROBUST1/` | ✅ | 唯讀 | ✅ --help 安全 | ML-WP-VERDICT-ROBUST1 | ML-WP-VERDICT-ROBUST1 §C — 同一份資料、同一份指標，只換判定規則的逐 scope 對照。 | ⚠️ 未查證 |
| `measure_notification_delivery.py` | 一次性產物 | `docs/research/OPS-SCHEDULE-FAILURE-BLIND1/` | ✅ | 唯讀 | ✅ --help 安全 | OPS-SCHEDULE-FAILURE-BLIND1 | macOS 通知投遞的可重建量測（OPS-SCHEDULE-FAILURE-BLIND1／#132）。 | ⚠️ 未查證 |
| `analyze_gates.py` | 一次性產物 | `docs/research/RESEARCH-VERDICT-AUDIT1/` | ✅ | 唯讀 | ✅ --help 安全 | RESEARCH-VERDICT-AUDIT1 | RESEARCH-VERDICT-AUDIT1 §2 — 對否定判定的決定性閘門做「雜訊底線」重算。 | ⚠️ 未查證 |
| `audit_io.py` | 一次性產物 | `docs/research/RESEARCH-VERDICT-AUDIT1/` | ✅ | 唯讀 | ⚠️ --help 不安全 | RESEARCH-VERDICT-AUDIT1 | 本卡三支腳本共用的輸出／驗證入口。 | ⚠️ 未查證 |
| `build_verdict_list.py` | 一次性產物 | `docs/research/RESEARCH-VERDICT-AUDIT1/` | ✅ | 唯讀 | ✅ --help 安全 | RESEARCH-VERDICT-AUDIT1 | RESEARCH-VERDICT-AUDIT1 §3 — 把窮舉母體與逐檔處置合成裁決清單，並硬性檢查覆蓋。 | ⚠️ 未查證 |
| `scan_verdicts.py` | 一次性產物 | `docs/research/RESEARCH-VERDICT-AUDIT1/` | ✅ | 唯讀 | ✅ --help 安全 | RESEARCH-VERDICT-AUDIT1 | RESEARCH-VERDICT-AUDIT1 §1 — 否定判定的指令窮舉掃描。 | ⚠️ 未查證 |
| `r1_measure.py` | 一次性產物 | `docs/research/SCHED-TIMING-400/` | ✅ | 唯讀 | ⚠️ --help 不安全 | SCHED-TIMING-400 | #400 R1 唯讀量測：launchd 排程實際觸發／完成時間分布 vs 服務事件。 | ⚠️ 未查證 |
| `bases_outs_extraction_proof.py` | 一次性產物 | `docs/research/UX-HOME-LIVE-STRIP1/` | ✅ | 唯讀 | ⚠️ --help 不安全 | UX-HOME-LIVE-STRIP1 | UX-HOME-LIVE-STRIP1 取證工具：證明壘包圖上抽為共用元件後，賽況頁的渲染輸出沒有變。 | ⚠️ 未查證 |
| `keyplay_garbage_time.py` | 一次性產物 | `docs/research/WP-DISCLOSURE-SYNC1/` | ✅ | 唯讀 | ✅ --help 安全 | WP-DISCLOSURE-SYNC1 | WP-DISCLOSURE-SYNC1：關鍵打席選法 × 垃圾時間打席 的完整母體重測（唯讀）。 | ⚠️ 未查證 |
| `scan_time_semantics.py` | 常設工具 | `docs/research/TIME-SEMANTICS-CONTRACT1/` | ✅ | 唯讀 | ✅ --help 安全 | TIME-SEMANTICS-CONTRACT1 | TIME-SEMANTICS-CONTRACT1：時間語意用點盤點（**唯讀**，artifact 由本腳本產生）。 | ⚠️ 未查證 |

## 清冊：`pyproject [project.scripts]`（53）

| CLI | 寫入 | runnable | purpose_declared | purpose_verified |
|---|---|---|---|---|
| `cpbl-anchor-career` | **寫** | ✅ --help 安全 | CLI：錨定生涯分項基底（一次性/重錨用）。 | ⚠️ 未查證 |
| `cpbl-backfill` | **寫** | ✅ --help 安全 | CLI 入口：套用 migration + 從 cpbl-opendata 回填。 | ⚠️ 未查證 |
| `cpbl-backfill-season` | **寫** | ✅ --help 安全 | CLI：以官方 teamscore 回填某年的 season-level 彙總（opendata 未涵蓋年份，如 2025）。 | ⚠️ 未查證 |
| `cpbl-build-championships` | **寫** | ✅ --help 安全 | CLI：重建年度總冠軍成員表（不爬蟲，純由已入庫資料重建）。 | ⚠️ 未查證 |
| `cpbl-build-features` | **寫** | ✅ --help 安全 | CLI：建賽果預測特徵表（cpbl.game_features）。 | ⚠️ 未查證 |
| `cpbl-build-pa` | **寫** | ✅ --help 安全 | CLI：物化 canonical PA build 並回填（GAME-RECAP-PA1-BUILD1）。 | ⚠️ 未查證 |
| `cpbl-build-sabr` | **寫** | ✅ --help 安全 | CLI：重建 sabermetrics 打底表 + Phase A 進階指標（livelog 2018+ 推算 / 官方計數）。 | ⚠️ 未查證 |
| `cpbl-build-splits` | **寫** | ✅ --help 安全 | CLI：重算本季分項（splits + vs各隊）寫回四張官方表，取代本季 apart/vs-team 爬蟲。 | ⚠️ 未查證 |
| `cpbl-build-team-comparison` | **寫** | ✅ --help 安全 | cpbl-build-team-comparison：全年 A／兩隊 A 對戰背景摘要的本機離線 builder（#287 S06 WP2）。 | ⚠️ 未查證 |
| `cpbl-champion-autofill` | **寫** | ✅ --help 安全 | CLI：新球季冠軍自動補列（#469；不 migrate、不爬蟲）。 | ⚠️ 未查證 |
| `cpbl-check-coverage` | 唯讀 | ✅ --help 安全 | CLI：資料涵蓋率排查（唯讀、不爬網）——抓「應有卻缺漏」的場次。 | ⚠️ 未查證 |
| `cpbl-check-livelog` | 唯讀 | ✅ --help 安全 | CLI：livelog 同號多筆的兩支可重跑機械檢查（#357 WP2-c）。 | ⚠️ 未查證 |
| `cpbl-classify-pitches` | **寫** | ✅ --help 安全 | CLI：離線推算球種，寫回 pitch_tracking.pitch_type_pred。 | ⚠️ 未查證 |
| `cpbl-classify-pitches-v2` | **寫** | ✅ --help 安全 | 球種細分 v2（ML-PT2 Phase2）：MLB 標籤遷移 cluster-then-label。 | 手動觸發：球種細分 v2，未接排程（memory：二軍／生產未同步） |
| `cpbl-ingest-editorial` | **寫** | ✅ --help 安全 | CLI for validated Google Sheets editorial ingest. | ⚠️ 未查證 |
| `cpbl-live-game` | 唯讀 | ✅ --help 安全 | CLI【實驗】：賽況即時 TrackMan 單次探測（不寫 DB、不掛排程；等使用者下令實測）。 | ⚠️ 未查證 |
| `cpbl-live-worker` | **寫** | ✅ --help 安全 | 集中式 stats live worker；預設關閉，需 ``LIVE_GAME_WORKER_ENABLED=true``。 | ⚠️ 未查證 |
| `cpbl-pregame-publish` | **寫** | ✅ --help 安全 | CLI：一軍例行賽賽前看點發布（#396；不 migrate、不爬蟲）。 | ⚠️ 未查證 |
| `cpbl-reconcile-advanced` | **寫** | ✅ --help 安全 | CLI：一次性修復污染的 advanced_stats + 建立完整快照（INGEST-ADV-RECONCILE1）。 | ⚠️ 未查證 |
| `cpbl-refresh-box-deep` | **寫** | ✅ --help 安全 | CLI：深度重抓近 N 天已完成場的 box（DATA-BOX-REVISION-SNAPSHOT1 深度層）。 | ⚠️ 未查證 |
| `cpbl-refresh-recent` | **寫** | ✅ --help 安全 | CLI：抓昨天/今天比賽需更新的數值，並寫入刷新紀錄、偵測缺漏。 | 每日鏈主要寫入者；參數解析在任何副作用之前（#416），--plan 轉交 daily_gate |
| `cpbl-replay-livelog-extra` | **寫** | ✅ --help 安全 | CLI：用已存的 www 原文重放，只補 livelog 被吃掉的同號列（#357 WP2-e）。 | ⚠️ 未查證 |
| `cpbl-research-umpire-impact` | 唯讀 | ✅ --help 安全 | ML-UMP1 離線研究 CLI；不寫 production table，也不由 API 觸發。 | 632 行研究入口，零活引用；產物落檔案不落 DB |
| `cpbl-roster` | **寫** | ✅ --help 安全 | cpbl-roster：季後賽官方 32 人資格名單的本機 CLI（#284 S03；唯一會員 writer）。 | ⚠️ 未查證 |
| `cpbl-scrape-advanced` | **寫** | ✅ --help 安全 | CLI：全量抓本季官方進階 leaderboard 並原子晉升 current snapshot。 | ⚠️ 未查證 |
| `cpbl-scrape-awards` | **寫** | ✅ --help 安全 | CLI：抓官網年度獎項 → cpbl.player_awards（本機台灣 IP；一次性 + 手動刷新）。 | 手動觸發：官方獎項，卡台灣 IP 需本機探查 |
| `cpbl-scrape-bio` | **寫** | ✅ --help 安全 | CLI：爬選手 bio 細項（身高體重/初出場/學歷/出生地/選秀）寫回 players。 | ⚠️ 未查證 |
| `cpbl-scrape-coaches` | **寫** | ✅ --help 安全 | CLI：爬現役球團教練團（官網 /team/index）。 | ⚠️ 未查證 |
| `cpbl-scrape-coaches-history` | **寫** | ✅ --help 安全 | CLI 入口：爬取 TwBsBall 個人經歷節（教練／球員）並入庫 cpbl.person_history。 | 手動觸發：twbsball 隊史教練團，一次抓＋手動刷新 |
| `cpbl-scrape-detail` | **寫** | ✅ --help 安全 | CLI：爬本季登錄選手的「對戰各隊成績」+「分項成績」。 | ⚠️ 未查證 |
| `cpbl-scrape-field` | **寫** | ✅ --help 安全 | CLI：爬官網 /field 球場規格 enrich venue_dim（一次性 + 手動刷新）。 | ⚠️ 未查證 |
| `cpbl-scrape-fighting` | **寫** | ✅ --help 安全 | CLI：爬本季登錄打者的「投打對決」(batter-vs-pitcher)。 | ⚠️ 未查證 |
| `cpbl-scrape-game-pitches` | **寫** | ✅ --help 安全 | CLI：以「單場 API」為單位抓逐球 TrackMan（INGEST-GAME-TM-REFACTOR1）。 | ⚠️ 未查證 |
| `cpbl-scrape-gamelog` | **寫** | ✅ --help 安全 | CLI：回填本季每場賽況（逐局比分 + 逐打席事件流）。 | ⚠️ 未查證 |
| `cpbl-scrape-games` | **寫** | ✅ --help 安全 | CLI：爬官網逐場賽程/結果（一軍：例行賽 A + 總冠軍賽 C + 季後挑戰賽 E）。 | ⚠️ 未查證 |
| `cpbl-scrape-home-runs` | **寫** | ✅ --help 安全 | 低頻執行 /stats/hr 逐轟 audit ingest（只限本機白天）。 | 手動觸發：全壘打紀錄 |
| `cpbl-scrape-legends` | **寫** | ✅ --help 安全 | CLI：抓「退役傳奇／現任教練」的生涯分項成績（getapartscore 9999 A/C/E）。 | 手動觸發：退役／教練生涯分項 |
| `cpbl-scrape-managers` | **寫** | ✅ --help 安全 | CLI：抓維基百科歷任總教練 → cpbl.managers（一次性 + 手動刷新，不掛 cron）。 | ⚠️ 未查證 |
| `cpbl-scrape-overseas` | **寫** | ✅ --help 安全 | CLI：抓淡江棒球維基旅外列表 → cpbl.overseas（一次性 + 手動刷新，不掛 cron）。 | 手動觸發：旅外資料（twbsball query API） |
| `cpbl-scrape-pitches` | **寫** | ✅ --help 安全 | CLI：回填逐球 TrackMan 追蹤資料（stats.cpbl logs API）。 | ⚠️ 未查證 |
| `cpbl-scrape-retired` | **寫** | ✅ --help 安全 | CLI：抓維基各隊退休背號 → cpbl.retired_numbers（一次性 + 手動刷新，不掛 cron）。 | 手動觸發：退役名單 |
| `cpbl-scrape-roster` | **寫** | ✅ --help 安全 | CLI：爬官方球隊登錄名單（官網 /team/index 的 TeamPlayersList）。 | 手動觸發：登錄名單 |
| `cpbl-scrape-standings` | **寫** | ✅ --help 安全 | CLI：爬官方球隊戰績（含上下半季：和局/勝差/淘汰指數/H2H/主客場/連勝敗/近十場）。 | ⚠️ 未查證 |
| `cpbl-scrape-stats` | **寫** | ✅ --help 安全 | CLI：爬本季投手成績（ERA + 進階指標 + 名字）。 | ⚠️ 未查證 |
| `cpbl-scrape-transactions` | **寫** | ✅ --help 安全 | CLI：爬官網球員異動（升一軍/降二軍）→ player_transactions。 | ⚠️ 未查證 |
| `cpbl-scrape-wiki` | **寫** | ✅ --help 安全 | CLI：抓維基百科個人頁 infobox（所屬球隊／國際賽獎牌／獎項）→ cpbl.wiki_*。 | ⚠️ 未查證 |
| `cpbl-shadow-game-tm` | **寫** | ✅ --help 安全 | CLI：INGEST-GAME-TM-REFACTOR1 Gate 3 — shadow harness 觀測週期（每日手動觸發）。 | ⚠️ 未查證 |
| `cpbl-train` | **寫** | ✅ --help 安全 | 訓練與回測打擊成績預測：Marcel baseline vs LightGBM。 | ⚠️ 未查證 |
| `cpbl-train-outcome` | **寫** | ✅ --help 安全 | 賽事預測：時間切分回測對照（LightGBM vs 邏輯回歸 vs 全押主場 baseline）。 | ⚠️ 未查證 |
| `cpbl-train-outcome-simple` | **寫** | ✅ --help 安全 | 固定語意群賽前模型：離線回測、閘門、artifact 與 metrics 持久化。 | ⚠️ 未查證 |
| `cpbl-train-pa-sim` | **寫** | ✅ --help 安全 | 單一打席模型：覆蓋率、走查、artifact 與 metrics 持久化。 | ⚠️ 未查證 |
| `cpbl-train-pitching` | **寫** | ✅ --help 安全 | 訓練與回測投手成績預測：Marcel（投手版）baseline vs LightGBM。 | ⚠️ 未查證 |
| `cpbl-verify-splits` | 唯讀 | ✅ --help 安全 | CLI：驗證「重算分項」對照「官方爬取分項」——Phase 0 harness。 | ⚠️ 未查證 |

## 已知陷阱（疑似重複群組的裁定結果）

### TM 兩支：不是重複，但參數不一致

`reconcile_game_tm`（Gate 2：單場 API vs 逐投手 logs API）、`dryrun_game_tm_fullseason`（G4 Phase A：單場 API vs 正式表存量）——兩個不同的對照兩端，零重疊。

⚠️ **兩支都把年份預設釘在 2026**（argparse 預設），且 `reconcile_game_tm` 預設 `--kind A`、`dryrun_game_tm_fullseason` 預設 `--kinds A D`——**對同一批資料的預設母體不同，而差異沒寫在任何一支的 docstring 裡**。

### `reconcile_*` 字首同時指涉唯讀對帳與破壞性重建

`reconcile_game_tm` 與 `reconcile_scoreless_streak` 是**純唯讀**；`reconcile_splits_recalc1 --apply` 會**實際呼叫 `build_splits()` 重建 2018–2026 A/D**。檔名看不出這個差別——本清冊的「寫入」欄是唯一分得出來的地方。

### splits 三支：診斷 → 報告守衛 → 修復對帳，一條鏈的三段

`verify_splits_pa_split1`（`SET TRANSACTION READ ONLY` 診斷）→ `check_splits_pa_split1_results`（把 RESULTS.md 的數字對回 artifact）→ `reconcile_splits_recalc1`（`--apply` 重建）。不是重複。

### 無自責分三支：三個不同層

`reconcile_scoreless_streak`（窮舉對帳，全史 2018+、A＋D）、`compare_runless_vs_er_streak`（逐人對照，預設只 2026 一軍——差異有寫在 docstring 裡）、`check_scoreless_null_folding`（AST 靜態掃描，完全不碰 DB）。

⚠️ `check_scoreless_null_folding` 的 `TARGETS` 是**硬編三個檔案路徑**，新增的相關檔案不會自動納入，且它**未接上 pytest**——這個守衛從交付至今未被自動跑過。

### bio 兩支：寫入欄位零重疊

`backfill_player_bio_gap1` 補 `country`／`birthday`；`backfill_player_bio_gap2` 補 `bats`／`throws`／`height_cm`／`weight_kg`／`debut`／`education`／`birthplace`／`draft`。不是重複，但檔名 `gap1`／`gap2` 看不出補的是不同欄位。

### 三支自稱守衛但從未接上觸發器

`check_scoreless_null_folding`、`check_splits_pa_split1_results`、`ibb_ghost1_probe` 的 docstring 都自稱「防再犯守衛／不符即 exit 1」，但**沒有任何測試或排程載入它們**。它們的防護是名義上的——這是「告警沒有讀者等於沒有告警」在腳本層的同構物。

## 位置例外（分類正確但刻意不搬）

| 入口 | 理由 |
|---|---|
| `docs/research/DEV-CLI-HELP-GUARD1/audit_cli_help.py` | 推導判 CI 繫結（`tests/test_cli_help_guard.py::test_seal_surface_matches_audit_tool` 以硬編路徑載入它防兩份 seal 漂移），但它是 DEV-CLI-HELP-GUARD1 的**交付產物**、已住在自己卡的目錄裡。搬它要同時改 `tests/test_cli_help_guard.py` 的路徑常數與 `docs/research/DEV-CLI-HELP-GUARD1/cli-help-audit.md`——後者射程外 |
| `docs/research/ISSUE-383/replace_derived_tables.py` | 推導判 CI 繫結（`tests/test_replace_derived_tables.py` 以硬編路徑載入它，守住庫名守衛與 交易內 md5 斷言不被拿掉），但它是 #383 段 2 P-B 的**一次性交付產物**（S2-3a 演練、S2-3 由需求方 --apply），不是常設 CI 守衛；住在自己卡的目錄裡，同 DEV-CLI-HELP-GUARD1 前例 |
| `docs/research/ISSUE-521/rewrite_splits_2026.py` | 推導判 CI 繫結（`tests/test_rewrite_splits_521.py` 以路徑載入它，守住差異雜湊不同就不寫、範圍外不得變動），但它是 #521 的**一次性交付產物**，只用來重寫 2026 兩個賽別各一次；住在自己卡的目錄裡，同上例 |
| `docs/research/TIME-SEMANTICS-CONTRACT1/scan_time_semantics.py` | ⚠️ **本卡掃出來的既有不一致**：`docs/TIME_SEMANTICS_CONTRACT.md:243` 給了重跑指令（`uv run python docs/research/…/scan_time_semantics.py --verify`），依推導規則屬常設工具，卻住在 research 卡目錄。判準與位置真的不符，但它是 TIME-SEMANTICS-CONTRACT1 的交付產物，搬它要改活契約——射程外。列為交付報告的待裁項 |
| `scripts/data_rules_audit1.py` | scripts/data_tie_remedy1.py 的 FROZEN_FILES 以**字面路徑**硬編它，而 CI 只 import `_streaks_for` 碰不到 `is_frozen`——搬走會讓守衛靜默回 False。凍結理由是「必須能重現當初的數字」，動它會讓歷史證據不可重現 |
| `scripts/g4_phase_a_metrics.py` | 同上：FROZEN_FILES 字面路徑成員判定，凍結理由是「判準一換觀測就不可比」 |

## 觀測面限制

- **「未找到消費者」不等於「沒有消費者」**：本清冊的觀測面只有 **git 追蹤檔案**。本機執行歷史、需求方手動操作、封存前的口頭流程都不在裡面。用詞一律「未找到」。
- **本輪零刪除**。已用盡的只標記，刪除是需求方的獨立裁定。
- 位置不變式證明的是「位置與分類一致」，**不是「分類是對的」**。分類含具名人工改判，機器只驗一致性不驗真假。
- **分段路徑**（`"scripts/" + name` 這類靜態解析不了的組裝）共 131 處，引用完整性檢查涵蓋不到，逐處列出：`docs/research/TIME-SEMANTICS-CONTRACT1/scan_time_semantics.py:149`、`scripts/data_rules_audit1.py:761`、`scripts/data_tie_remedy1.py:322`、`scripts/script_inventory.py:72`、`scripts/script_inventory.py:404`、`scripts/script_inventory.py:408`、`scripts/script_inventory.py:1106`、`scripts/script_inventory.py:1360`、`scripts/script_inventory.py:2056`、`src/cpbl/ingest/starter_watch.py:246`、`tests/test_alert_ping.py:23`、`tests/test_alert_watch.py:33`、`tests/test_alert_watch.py:34`、`tests/test_alert_watch.py:36`、`tests/test_alert_watch.py:493`、`tests/test_alert_watch.py:494`、`tests/test_alert_watch.py:500`、`tests/test_backup_prod_db.py:16`、`tests/test_backup_prod_db.py:186`、`tests/test_backup_prod_db.py:202`、`tests/test_backup_prod_db.py:251`、`tests/test_bio_gap2_backfill.py:19`、`tests/test_bio_gap_backfill.py:27`、`tests/test_boxpa_sync_mode.py:30`、`tests/test_boxpa_sync_mode.py:129`、`tests/test_boxpa_sync_mode.py:132`、`tests/test_boxpa_sync_mode.py:154`、`tests/test_change_scale.py:13`、`tests/test_daily_gate.py:365`、`tests/test_daily_gate.py:379`、`tests/test_daily_gate.py:386`、`tests/test_daily_gate.py:394`、`tests/test_daily_gate.py:442`、`tests/test_daily_gate.py:451`、`tests/test_daily_gate.py:975`、`tests/test_evening_night_backup.py:31`、`tests/test_evening_night_backup.py:32`、`tests/test_evening_night_backup.py:135`、`tests/test_evening_night_backup.py:136`、`tests/test_evening_night_backup.py:137`、`tests/test_evening_night_backup.py:151`、`tests/test_evening_night_backup.py:152`、`tests/test_evening_night_backup.py:157`、`tests/test_evening_night_backup.py:307`、`tests/test_evening_night_backup.py:310`、`tests/test_evening_night_backup.py:314`、`tests/test_evening_tm_recheck.py:154`、`tests/test_evening_tm_recheck.py:156`、`tests/test_evening_tm_recheck.py:162`、`tests/test_game_features_sync_443.py:45`、`tests/test_gamelog_reconcile.py:519`、`tests/test_gamelog_reconcile.py:520`、`tests/test_gamelog_reconcile.py:578`、`tests/test_linux_jobs_393.py:25`、`tests/test_linux_jobs_393.py:27`、`tests/test_mac_cutover_guard_393.py:23`、`tests/test_pa_sync_shell_353.py:95`、`tests/test_postseason_boxpa_stage.py:30`、`tests/test_postseason_boxpa_stage.py:380`、`tests/test_postseason_boxpa_stage.py:385`、`tests/test_postseason_boxpa_stage.py:396`、`tests/test_postseason_evening_sync.py:32`、`tests/test_postseason_evening_sync.py:33`、`tests/test_postseason_evening_sync.py:48`、`tests/test_postseason_evening_sync.py:75`、`tests/test_postseason_evening_sync.py:119`、`tests/test_postseason_evening_sync.py:214`、`tests/test_postseason_evening_sync.py:219`、`tests/test_postseason_evening_sync.py:231`、`tests/test_prod_availability_353.py:19`、`tests/test_prod_availability_353.py:241`、`tests/test_prod_availability_353.py:301`、`tests/test_prod_availability_353.py:568`、`tests/test_prod_sync_revision_seq.py:33`、`tests/test_prod_sync_revision_seq.py:202`、`tests/test_prod_sync_revision_seq.py:203`、`tests/test_prod_sync_revision_seq.py:204`、`tests/test_prod_sync_revision_seq.py:244`、`tests/test_refresh_info_cache_wait_353.py:15`、`tests/test_refresh_pitch_ingest.py:26`、`tests/test_refresh_remote_train.py:20`、`tests/test_refresh_status.py:29`、`tests/test_refresh_status.py:30`、`tests/test_refresh_status.py:31`、`tests/test_refresh_status.py:32`、`tests/test_refresh_status_alert.py:26`、`tests/test_refresh_status_alert.py:27`、`tests/test_refresh_status_alert.py:98`、`tests/test_refresh_status_alert.py:100`、`tests/test_refresh_status_alert.py:121`、`tests/test_refresh_status_alert.py:264`、`tests/test_schedule_watch.py:24`、`tests/test_schedule_watch.py:25`、`tests/test_schedule_watch.py:293`、`tests/test_schedule_watch.py:366`、`tests/test_scrape_daily.py:77`、`tests/test_scrape_daily.py:78`、`tests/test_scrape_daily.py:104`、`tests/test_scrape_daily.py:197`、`tests/test_scrape_daily.py:214`、`tests/test_scrape_daily.py:238`、`tests/test_scrape_daily.py:392`、`tests/test_scrape_daily.py:494`、`tests/test_scrape_daily.py:639`、`tests/test_scrape_daily.py:753`、`tests/test_scrape_daily.py:754`、`tests/test_scrape_daily.py:769`、`tests/test_script_inventory.py:250`、`tests/test_script_inventory.py:714`、`tests/test_script_inventory.py:728`、`tests/test_script_inventory.py:736`、`tests/test_script_inventory.py:744`、`tests/test_script_inventory.py:756`、`tests/test_script_inventory.py:809`、`tests/test_script_inventory.py:867`、`tests/test_script_inventory.py:872`、`tests/test_script_inventory.py:873`、`tests/test_script_inventory.py:874`、`tests/test_script_inventory.py:1025`、`tests/test_season_close_schedule.py:187`、`tests/test_season_close_schedule.py:293`、`tests/test_season_reopen.py:341`、`tests/test_season_reopen_shell.py:42`、`tests/test_shell_help_guard.py:314`、`tests/test_shell_help_guard.py:386`、`tests/test_sync_table_column_guard.py:22`、`tests/test_team_comparison_only_mode.py:192`、`tests/test_team_comparison_only_mode.py:193`、`tests/test_verify_refresh_info.py:27`、`tests/wp6_393_support.py:219`、`tests/wp6_393_support.py:504`

