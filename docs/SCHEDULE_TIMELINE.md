# 排程時間線（Mac launchd、VPS、GitHub）

本文件說明各排程服務什麼事件、為什麼落在現在的時刻、占用哪些資源，以及任務什麼時候真的需要等排程。來源卡：[#400](https://github.com/ruan6047/cpbl-analytics/issues/400)。#393 把排程搬到 VPS 之後，改的也是這一份，不另開新檔。

> **Mac 不再同步正式站（#517）**：下文 `com.cpbl.*` 各排程寫到「同步正式站」「寫正式站」「反映到正式站」的地方，都是停用前的行為。
> 現在在 Mac 上執行每日鏈或晚間鏈，不論手動或 `launchctl kickstart`，資料最多只寫進本機庫；走到同步時會被拒絕。每日鏈的退出碼見 Runbook §3〈本機每日爬取〉；晚間鏈走到同步時會停機並需人工清除，不要在 Mac 上手動跑它來補正式站。
> 正式站資料由 VPS／樹莓派寫入（1.7），不要等或觸發 Mac 排程來更新正式站。
>
> **Mac 上還在跑的只有 `schedule-watchdog`（1.4）與 `alert-watch`（1.6）。** 每日鏈、兩個週跑與晚間鏈（1.1、1.2、1.3、1.5）已停用（#393），registry 登記為 `expected_installed: false`；那四節保留停用前的行為，供回復與對照。
> 正式站沒更新時誰會知道，見 Runbook §11〈正式站沒更新時，誰會知道〉。

## 0. 用途與單一來源規則

- **時刻只住一處**：launchd 的觸發時刻、間隔與 healthchecks 期限，一律以 `scripts/schedule-registry.json`（下稱 registry）為準；registry 以外的程式內時窗，以程式常數為準。
- **VPS 與 GitHub 的時刻**：賽季寫入 lane 以 `ops/vps/season-lane/*.timer` 的 `OnCalendar` 為準，GitHub 的檢查與提醒以 `.github/workflows/season-reminders.yml`、`results-check.yml` 的 `cron` 為準；都不登記在 registry（見 1.7–1.9）。
- **本文件不寫數值**：每個排程只寫 registry 欄位路徑（例：`jobs[label=com.cpbl.scrape-daily].cadence`）或常數名稱（例：`src/cpbl/ingest/postseason_evening.py::DAILY_GUARD`）。可以出現的數字只有研究量到的觀測值，而且必須附 R1／R2 的固定版本連結；那些是歷史證據，不是排程設定。
- **其他文件只引用本文件**：`docs/AI_RUNBOOK.md` 的排程段、`.wf/cpbl-local.md`、Claude 記憶都不再自己寫排程時刻。Runbook 中的程式內時窗屬於行為規格，保留原文（[#400 裁定 D3](https://github.com/ruan6047/cpbl-analytics/issues/400#issuecomment-6543888486)）。
- **證據來源**（固定版本）：
  - R1 排程實際分布：[R1_schedule_timing.md](https://github.com/ruan6047/cpbl-analytics/blob/10148f5f8e0494871c1d6041e606e31dbd894f1c/docs/research/SCHED-TIMING-400/R1_schedule_timing.md)，量測輸出 [R1_measurements.md](https://github.com/ruan6047/cpbl-analytics/blob/10148f5f8e0494871c1d6041e606e31dbd894f1c/docs/research/SCHED-TIMING-400/R1_measurements.md)（下文〔M#〕指它的節）
  - R2 排程卡住任務的案例：[R2_blocked_tasks.md](https://github.com/ruan6047/cpbl-analytics/blob/10148f5f8e0494871c1d6041e606e31dbd894f1c/docs/research/SCHED-TIMING-400/R2_blocked_tasks.md)
  - 優化項目 O1–O12：[PLAN_400.md §2](https://github.com/ruan6047/cpbl-analytics/blob/ad70a289875c68ee642878b82570695cb0402a2e/docs/research/SCHED-TIMING-400/PLAN_400.md)

**查現值**（只讀 registry，不執行任何 `cpbl-*` 或 `scripts/*.sh`；在 repo 根目錄執行）：

```bash
python3 -I -c "import json;[print(j['label'],j['cadence'],j.get('alert',{}).get('deadline',''),j.get('evening_alert',{}).get('fallback_deadline','')) for j in json.load(open('scripts/schedule-registry.json'))['jobs']]"
```

程式內時窗的現值（只讀原始碼）：

```bash
grep -nE '^(DAILY_GUARD|BLOCK_RELEASE_AT|NIGHT_START|EVENING_GRACE|FALLBACK_DEADLINE|FIRE_AT|FIRE_END|RETRY_AFTER) ' src/cpbl/ingest/postseason_evening.py scripts/alert_watch.py src/cpbl/ingest/starter_watch.py src/cpbl/ingest/starter_checkpoints.py
```

共用名詞：
- **refresh lock**：`/private/tmp/cpbl-analytics-refresh.lock`。每日鏈、兩個週跑、晚間鏈的 www／同步步驟共用；拿不到鎖的排程 job 退出碼 75、不等待、不搶佔。
- **本機 DB**：本機 PostgreSQL 容器（OrbStack）。容器沒開時，每日鏈 exit 127，週跑也會失敗。

---

## 1. 賽季

每個排程固定五欄：registry 欄位路徑、服務的事件、選這個時刻的理由、資源足跡、失敗或缺席時誰會看見。事件代號 E1–E6 見 R1 §3。

### 1.1 `com.cpbl.scrape-daily`（每日鏈；已停用）

- **registry 欄位**：`jobs[label=com.cpbl.scrape-daily].cadence`；外部期限 `.alert.schedule`、`.alert.grace_minutes`、`.alert.deadline`。
- **服務的事件**：前一晚的完賽、box／livelog、stats 累計與逐球入庫，並同步正式站（E1–E3；同步已停用，見檔首）。開頭依日型閘門（`src/cpbl/ingest/daily_gate.py`，#364）分流 full／light／sync_only／skip；聯盟收官後略過已收官軍別的爬蟲（#391，`src/cpbl/season_close.py`）。
- **選這個時刻的理由**：時刻不受官方發布綁住。主要資料在終場後數分鐘到約半小時內就齊了（R1 §3 E2、E3〔M4〕），晚發布的 TrackMan 與賽後修訂以天、週計（E4、E5），每日鏈改到哪個時刻都抓不到它們，由週跑負責。實際約束有三個：Mac 醒著、本機 DB 容器開著、Runbook §3 的「時段紅線：勿改到深夜／凌晨」（官網深夜加嚴）（R1 §4.1）。
- **資源足跡**：取 refresh lock；連本機 DB；full／light 日爬 www（Playwright）與 stats，sync_only 日只同步；同步日寫正式站（已停用，見檔首）。日型與各型做什麼以 `daily_gate.py` 為準。
  - 歷史觀測（R1，#399 合併前）：skip 日判完日型即結束（R1 §4.1〔M2b〕）。
  - 現行程序（#399 起）：鏈有跑但沒走到同步收尾哨兵時（含 skip、爬取失敗、DB 容器沒開等），`scripts/scrape-daily.sh` 的 EXIT trap（`on_exit` → `availability_fallback`）會在狀態檔寫完後補跑一次 `scripts/prod_availability.py sentinel`，連正式站 `/api/info` 並送 healthchecks 的正式站可用性 check；補位跑完（或逾 `FALLBACK_WAIT_MAX`／`DAILY_SENTINEL_WAIT_MAX` 加 `FALLBACK_KILL_GRACE` 被終止）**之後才釋放 refresh lock**。所以 skip 日仍會持鎖一段時間並有網路活動；補位與同步哨兵以 `DAILY_SENTINEL_MARKER` 互斥（Runbook §11.1）。
  - 正在忙的訊號：refresh lock 存在；`logs/last-launchd-status.json`（只由 launchd 更新）或 `logs/last-status.json` 的 `state=running`。
- **誰會看見失敗**：healthchecks check `daily`（registry `.alert`；失敗立即、缺席或延後在 `.alert.deadline`）；`schedule-watchdog` 依 `logs/schedule-history/com.cpbl.scrape-daily.jsonl` 判週期缺席。手動 fallback 不送 `daily` ping（Runbook §11.1）。

### 1.2 `com.cpbl.weekly-game-pitches`（逐球週跑；已停用）

- **registry 欄位**：`jobs[label=com.cpbl.weekly-game-pitches].cadence`。
- **服務的事件**：stats 逐球的晚發布與賽後修正（E4）；每週全季重跑一次，使修正最遲在一個週期內收斂（腳本檔頭）。
- **選這個時刻的理由**：晚發布以天計，時刻與官方事件無關。`cadence.weekday` 落在中職固定休兵日（沒有新完賽場），時刻只用來避開每日鏈，並與 box 週跑錯開（R1 §4.2〔M9〕）。
- **資源足跡**：取 refresh lock（忙碌即跳過，exit 75）；連本機 DB；連 stats（無反爬），不連 www。
  - 正在忙的訊號：refresh lock；`logs/last-weekly-pitches.json`。
- **誰會看見失敗**：`schedule-watchdog`（`logs/schedule-history/com.cpbl.weekly-game-pitches.jsonl`）。registry 沒有 healthchecks 段。

### 1.3 `com.cpbl.weekly-box-revisions`（box 週跑；已停用）

- **registry 欄位**：`jobs[label=com.cpbl.weekly-box-revisions].cadence`。
- **服務的事件**：www box 在賽後數天以上才出現的官方修正，也是 box、livelog、scoreboard 晚期修訂的主要觀測者（E5〔M6〕〔M7〕）。深抓窗的長度見 `run_refresh_box_deep` 模組 docstring。
- **選這個時刻的理由**：週頻率就是偵測延遲的上限，時刻本身與官方無關（R1 §4.3）。`cadence.weekday` 同逐球週跑落在休兵日；時刻與逐球週跑錯開，降低兩者撞鎖、其中一個整週跳過的機率（`scripts/weekly-box-revisions.sh` 檔頭）。
- **資源足跡**：取 refresh lock（忙碌即跳過，exit 75）；連本機 DB；連 www（Playwright）。
  - 正在忙的訊號：refresh lock；`logs/last-weekly-box-revisions.json`。
- **誰會看見失敗**：`schedule-watchdog`（`logs/schedule-history/com.cpbl.weekly-box-revisions.jsonl`）。registry 沒有 healthchecks 段。

### 1.4 `com.cpbl.schedule-watchdog`（缺席偵測）

- **registry 欄位**：`jobs[label=com.cpbl.schedule-watchdog].cadence`；plist 另有 RunAtLoad（registry `effective_from_evidence`）。
- **服務的事件**：判定登記為要安裝的 job「上一個週期跑了沒」，並核對停用的四支沒有被載回來（載回來報 `REGISTRY_CONFLICT`）；另讀正式站 `/api/info` 有沒有缺賽果（報 `B_STALLED`）。它判的是週期，不是時刻（`scripts/schedule_watch.py` 檔頭）。
- **開機後有沒有自動跑**（`RUNATLOAD_NOT_HONORED`，結束碼 9）：從開機後第一次登入起算 30 分鐘，因為 LaunchAgent 登入後才載入。下一次開機後的執行不能抵前一次的缺跑。查不到登入時間時從開機起算並照樣回報。
- **選這個時刻的理由**：時刻不影響判定正確性，只決定「異常當天多久被看見」（R1 §4.4〔M10〕）。它不是用來等前面的排程跑完；若目標 job 仍在 running，依設計不指控，隔天再判。
- **資源足跡**：不取 refresh lock、不連 www、不連本機 DB（R1 §8）；讀 registry、plist、`launchctl`、狀態檔與歷史，送 macOS 通知。
  - 執行紀錄：`logs/schedule-watchdog/last-run.json`、`logs/schedule-history/com.cpbl.schedule-watchdog.jsonl`。
- **誰會看見失敗**：自己寫歷史供「開機了但偵測器沒跑」的自證；通知被專注模式擋下時，`logs/schedule-alert.json` 會印在每次 pytest header（registry `expected_installed_reason`）。

### 1.5 `com.cpbl.postseason-evening`（晚間鏈；已停用）

- **registry 欄位**：`jobs[label=com.cpbl.postseason-evening].cadence`（`kind=interval`，不做週期缺席判定）。
- **服務的事件**：A／E／C 有排定場的夜晚，官方完賽或新賽程要在同一晚反映到正式站（Runbook §10；同步已停用，見檔首）。「一晚」的界線由 `postseason_evening.night_of` 決定，沿用 `DAILY_GUARD` 起點與 `BLOCK_RELEASE_AT`。
- **選這個時刻的理由**：固定間隔輪詢 stats，同步延遲主要由輪詢間隔構成。觀測：C 戰 stats 完賽在終場後約 3–6 分出現，正式站同步在終場後約 5–8 分完成（乾淨樣本 n=4，A 夜沒有樣本）（[R1](https://github.com/ruan6047/cpbl-analytics/blob/10148f5f8e0494871c1d6041e606e31dbd894f1c/docs/research/SCHED-TIMING-400/R1_schedule_timing.md) §3 E2〔M4〕、§4.5）。
- **資源足跡**：
  - `plan → quiet`（沒有排定場也沒有待辦）：不寫狀態檔、不連 DB、不連 stats、不取鎖，只短暫啟動一次 `uv run python -m cpbl.ingest.postseason_evening plan`（R1 §4.5；`scripts/postseason-evening.sh` 檔頭）。
  - 有事時：plan 連本機 DB 與 stats，不取鎖；www 抓取與同步步驟取 refresh lock、寫正式站（R1 §8；寫正式站已停用，見檔首）。進入 `DAILY_GUARD` 時段讓位每日鏈。
  - 正在忙的訊號：refresh lock；`logs/last-postseason-evening.json`、`logs/postseason-evening-state.json`。⚠️ 以「有沒有 postseason_evening 程序」判斷會誤命中 quiet 的短暫程序，前置核對以 lock 檔與狀態檔為準（PLAN O2、O4(a)）。
- **誰會看見失敗**：healthchecks check `evening`（由 alert-watch 武裝，見 1.6）；`schedule-watchdog` 只讀狀態檔的 `halted` 報 FAILED。

### 1.6 `com.cpbl.alert-watch`（本機告警 watcher）

- **registry 欄位**：`jobs[label=com.cpbl.alert-watch].cadence`；`.alert`（check `services`：`.alert.interval_seconds`、`.alert.confirmations`）；`.evening_alert`（check `evening`：`.evening_alert.deadline_after_start_minutes`、`.evening_alert.fallback_deadline`）。
- **服務的事件**：本機服務（DB／redis 容器、Docker daemon）停擺偵測；晚間鏈的武裝、成功與 halted 告警（#358）。晚間期限＝今晚最晚一場開賽加 `.evening_alert.deadline_after_start_minutes`；開賽時刻解析不到時退回 `.evening_alert.fallback_deadline`（R1 §4.5）。
- **選這個時刻的理由**：固定間隔觀測；`services` 只有在 Mac 完全醒著、兩次觀測之間沒睡、連續確認時才送 `/fail`，所以 Mac 睡著不誤報（registry `.alert.note`）。
- **資源足跡**：不取 refresh lock、不連 DB、不動容器、不改晚間鏈檔（Runbook §11.2）；讀 `pmset`、`sysctl`、`docker inspect`，對 healthchecks 送 ping 與 Management API 請求。
  - 狀態：`logs/alert-watch/state.json`；`logs/launchd-alert-watch.out.log`。
- **誰會看見失敗**：watcher 本身沒裝或壞掉時沒有遠端訊號；`schedule-watchdog` 報 `JOB_NOT_INSTALLED`，Mac 整天沒醒原本由 `daily` 的沉默告警涵蓋，每日鏈停用後沒有替代（Runbook §11.2 殘餘風險）。

### 1.7 `cpbl393-vps-season-daily`、`cpbl393-vps-weekly-pitches`（VPS 賽季寫入 lane，#393／#478）

- **時刻欄位**：`ops/vps/season-lane/cpbl393-vps-season-daily.timer`、`cpbl393-vps-weekly-pitches.timer` 的 `OnCalendar`；`Persistent=false`，錯過不補跑。
- **服務的事件**：前一晚完賽的逐場、打席、分項、進階與當季 SABR（投打對戰不在內，已移出 #478，由 [#510](https://github.com/ruan6047/cpbl-analytics/issues/510) 決定）；二軍總冠軍賽的球員列（每場完賽隔天起，每天檢查最近 21 天內缺球員列的完賽場，到齊即停；驗收期限是賽後七天，多出的天數只給重試）；每週補查最近的逐球修正。
- **選這個時刻的理由**：每日排在 Pi 的賽程與當季總計發布之後，因為完賽判定與 SABR 都要先有那兩份。每週落在固定休兵日，並排在當天的每日 lane 之後。
- **資源足跡**：寫正式庫，與其他發布端共用同一個寫入鎖；連 stats，不連 www（官網 box 由 Pi 送件）。每次執行的時間上限見兩個 `.service` 的 `TimeoutStartSec`。
- **避開**：這段時間不換 CPBL 後端，由部署程式擋下（`ops/deploy/cpbl-deploy` 的 `WINDOW`；Runbook §7.3），因為拿不到寫入鎖的更新是跳過、不是排隊。主站部署也請避開：它會先備份整個資料庫，更新裡清空重建的步驟要等它。主站那邊沒有程式擋。
- **誰會看見失敗**：沒有主動告警。結果在該 unit 的 journal：退出碼 69 表示有資料待補、下一輪再試（比賽沒有逐球時打席與分項照樣更新，但在逐球到達前每天都會是 69，所以要看待補原因與各組結果，不能只看退出碼）；`held_no_policy` 表示沒有當年授權。二軍賽程發布端沒有當年啟用檔時不印這個字，是 systemd 條件不成立、整個 unit 略過。
- **每年**：授權在當年 12 月 31 日到期，開季前的步驟見 Runbook §3〈每年開季〉。

### 1.8 `season-reminders`（GitHub Actions 日期提醒，#478）

- **時刻欄位**：`.github/workflows/season-reminders.yml` 的 `cron`。要做的四件事與日期區間在 `scripts/season_reminders.py`。
- **服務的事件**：年度授權、開季賽程未進站、是否暫停賽程、二軍總冠軍賽成員待確認。
- **選這個時刻的理由**：在 VPS 每日更新之後，才不會把當天會補上的資料當成缺漏。每件事給一段日期，GitHub 延後或漏跑一天不影響。
- **資源足跡**：只讀正式站公開 API；到期時開一張 Issue，同一件事只開一次。
- **誰會看見失敗**：查不到資料時工作流程變紅，由 GitHub 通知。repo 連續 60 天沒有活動時，GitHub 會停用排程，要人手動恢復。

### 1.9 `results-check`（GitHub Actions 缺賽果檢查，#477）

- **時刻欄位**：`.github/workflows/results-check.yml` 的 `cron`。缺不缺由正式站判定（`src/cpbl/api/routers/info.py`），`scripts/results_check.py` 只讀清單和開 Issue。
- **服務的事件**：一軍比賽（例行賽與季後）過了隔天中午，正式站還沒有賽果。延賽、保留、系列分勝負後取消的場次不算。
- **選這個時刻的理由**：在 VPS 每日更新與中午的寬限之後，並與日期提醒錯開。
- **部署順序**：清單來自 `/api/info` 的 `results_pending_list`，要先部署 #524 再合併 #526。沒有這一欄時每天都會變紅，不會退回舊的查法。
- **資源足跡**：只讀正式站公開 API。缺賽果時開一張 Issue 指派給 repo 擁有者；已有開著的就在那張留言。同一場（球季＋賽別＋場號）只通知一次，改期後又缺、或那張已被關掉，都不再通知。不會自動關閉，補齊後由需求方自己關。只動自己開的 Issue。
- **誰會看見失敗**：查不到資料、正式站算不出來、判定時刻離現在超過 10 分鐘、或沒有指派成功時，工作流程變紅，由 GitHub 通知。60 天停用的限制同 1.8。
- **看不到的**：逐球、打席、分項、進階數據、SABR、二軍與賽程停更。

---

## 2. 休季

休季的行為都來自動作條件與收官判定，不靠 bootout（registry `_readme`；#365）。收官判定只在 `src/cpbl/season_close.py`（#391），會一直維持到新球季第一場比賽完賽，或需求方先執行開季切回（#392，做法見 Runbook §3〈開季切回〉）。

VPS 的賽季寫入 lane 休季時照常觸發，沒有可處理的場次就不寫、退出碼 0；沒有當年授權則回 `held_no_policy`。
GitHub 的缺賽果檢查休季時照常執行，沒有未定案的場次就不開 Issue。

下表的每日鏈、兩個週跑與晚間鏈是停用前的行為；現在只有 `schedule-watchdog` 與 `alert-watch` 會跑。

| 排程 | 休季行為 | 告警語意 |
|---|---|---|
| `com.cpbl.scrape-daily` | 兩軍都收官時日型不探 stats，依有無未同步寫入走 `sync_only` 或 `skip`；`skip` 日狀態照寫成功（R1 §4.1〔M2b〕） | skip 日照樣送 `daily` 成功 ping；skip 日的正式站可用性回報由 #398 處理 |
| `com.cpbl.weekly-game-pitches` | 已收官的 kind 略過，狀態照寫成功（`scripts/weekly-game-pitches.sh`；依程式碼推論，尚無休季週期的實測，R1 §4.2、G1） | 照常寫歷史，watchdog 不會報缺席 |
| `com.cpbl.weekly-box-revisions` | 同上；深抓窗在二軍結束後已經空了（R1 §4.3〔M9〕、G1） | 同上 |
| `com.cpbl.schedule-watchdog` | 照常執行；skip 日照寫歷史，判定仍有意義（R1 §4.4） | 同賽季 |
| `com.cpbl.postseason-evening` | 每次喚醒都是 `plan → quiet`；Mac 整天醒著時的喚醒次數見 R1 §4.5〔M11〕；單次 quiet 的成本未量（G8） | 沒有排定場就沒有期限，`evening` 不武裝 |
| `com.cpbl.alert-watch` | 只送 `services` 心跳；evening 段不啟動（R1 §4.6〔M12〕） | 語意正確：服務心跳全年都該有 |

休季要人工指示更新時，依 Runbook §3〈聯盟收官〉的寫法（`DAILY_FORCE_FULL=1`、`CPBL_SEASON_CLOSE=open`），本文件不另寫指令。

---

## 3. 隱含耦合（改時刻或搬遷時必須一起改）

每日鏈已停用；要恢復或改時刻時仍照本節。每日鏈的時刻至少和以下幾處耦合，改其中一處就要在同一個變更裡改其他處（PLAN O5）：

- plist `scripts/com.cpbl.scrape-daily.plist` 的 `StartCalendarInterval`（`schedule_watch.py` 會逐欄比對，不一致即 `REGISTRY_INVALID`）。
- registry `jobs[label=com.cpbl.scrape-daily].cadence`、`.alert.schedule`、`.alert.grace_minutes`、`.alert.deadline`。
- healthchecks 服務端的 `daily` 排程與 grace（需求方在 SaaS 端設定，本機核對不到；registry `.alert.note`）。
- `src/cpbl/ingest/postseason_evening.py::DAILY_GUARD`（晚間鏈讓位每日鏈的時段；它的起點也是 `night_of` 的「一晚」終點）。
- `scripts/alert_watch.py::NIGHT_START`（alert-watch 的「今晚」起點）。
- `scripts/refresh_status.py` 的 `check --deadline` 預設值（`check --scheduled` 判「今日排程未觸發」的期限）。

其他兩兩對應、要一起改的位置：

- 晚間告警期限：registry `.evening_alert.deadline_after_start_minutes`、`.evening_alert.fallback_deadline` 與 `scripts/alert_watch.py::EVENING_GRACE`、`FALLBACK_DEADLINE`。
- 兩個週跑：registry 各自的 `cadence` 與各自 plist 的 `StartCalendarInterval`；兩者的相對間隔是 box 週跑檔頭寫明的設計前提。
- 各腳本檔頭註解也寫了時刻（例：`scripts/weekly-box-revisions.sh`、`scripts/weekly-game-pitches.sh`）。不影響行為，但改時刻時要一起修，避免讀者被舊註解誤導。

registry 以外的程式內時窗（行為規格，不在 registry；Runbook §10 保留原文）：

- `src/cpbl/ingest/postseason_evening.py`：`DAILY_GUARD`、`BLOCK_RELEASE_AT`、`night_of`。
- `scripts/alert_watch.py`：`NIGHT_START`、`EVENING_GRACE`、`FALLBACK_DEADLINE`。
- `src/cpbl/ingest/starter_watch.py`：`FIRE_AT`、`FIRE_END`（#342 先發時點；旗標預設關）。
- `src/cpbl/ingest/starter_checkpoints.py`：`POINTS`、`RETRY_AFTER`（#292 先發查核；旗標預設關）。

---

## 4. 任務要不要等排程

原則：需求方已裁定「不要等排程時間」（[#344 6360646281](https://github.com/ruan6047/cpbl-analytics/issues/344#issuecomment-6360646281)）。R2 的等時刻型案例中，多數等的是每日鏈（R2 §3.2-1）；需求方多次以「沒比賽、資料不會變」質疑休季時的等待（R2 §3.3）。

**手動等價入口**（只引用 Runbook 現有寫法，本文件不新增指令）：

- 每日鏈：Runbook §3〈本機每日爬取〉的手動 fallback（`SYNC_PROD=0 scripts/scrape-daily.sh`，預設 `trigger=manual`）與 `launchctl kickstart -k gui/$(id -u)/com.cpbl.scrape-daily`。兩者都不更新正式站（#517）；只更新本機庫用 `SYNC_PROD=0`。
- 兩個週跑：Runbook §3 各節的 `launchctl kickstart -k`。
- 晚間鏈、watchdog、alert-watch：Runbook 沒有列手動觸發入口，本文件不新增。
- 缺賽果檢查：`python3 scripts/results_check.py`，或在 GitHub 手動執行 `Results check`；兩者都只試跑，不動 Issue。

**手動觸發仍要遵守**：

- 資源租用：本機 DB、服務、排程都是共用資源（`.wf/cpbl-local.md`〈工作樹與共用資源〉）。
- 爬蟲紅線：失敗勿連續重跑，先冷卻再單次重試（CLAUDE.md〈爬蟲紅線〉；Runbook §3）。
- 日型閘門：手動觸發每日鏈同樣先判日型，skip 日只會跳過；休季要強制完整鏈須依 Runbook §3〈聯盟收官〉。
- 手動 fallback 不送 healthchecks `daily` ping（Runbook §11.1），驗收若需要外部告警的證據，要另外說明。

**只有以下情形才需要等排程**：

1. 驗收本身就是「排程自然執行後仍然正確」。
2. 步驟只由某條排程鏈執行（例：本機庫的衍生資料由每日鏈重建；正式站的 migration 與資料寫入不屬於 Mac 排程，見檔首）。這時要的是「那條鏈跑一次」，不是「等到那個時刻」；能不能以手動觸發同一條鏈代替，依該卡授權決定（R2 B3 即由需求方改成手動 kickstart）。

**判斷「排程正在忙」**：用 §1 各排程的「正在忙的訊號」（refresh lock、狀態檔 `state`），不要用固定時段。共同主 PM 窗口規則中的固定時段在避什麼，待共同主 PM 說明（[#400 裁定 D2](https://github.com/ruan6047/cpbl-analytics/issues/400#issuecomment-6543888486)）；本文件不改協調規則。

---

## 5. 未納入 launchd 的現況（只標記，不分析）

- VPS 的 `prod_cpbl_live_worker`：常駐容器，休季行為未查。
- `config/launchd/com.cpbl.lineup-announcements.plist`：未安裝，registry 沒有登記。
- 樹莓派取源（#393 WP3）：實測中，沒有排程。
- VPS 與樹莓派各一支 `cpbl491-heartbeat.timer`（#491）：停擺通知與映像檔指紋比對，單元檔在 `ops/backup/`，見 `docs/AI_RUNBOOK.md` §11.4。

---

## 6. 合理性結論與證據

2026 季 Mac 現行排程的合理性結論（賽季、休季分開，有日期的快照）見 [`docs/research/SCHED-TIMING-400/CONCLUSIONS.md`](research/SCHED-TIMING-400/CONCLUSIONS.md)。證據見 §0 列出的 R1、R2 固定版本。#393 搬遷後改寫本文件時，該結論檔保留為歷史快照，不跟著改。

---

## 7. 最後核對

- 日期：2026-12-26（#477）。核對範圍：§0、§1 的安裝狀態、§1.4、§1.9 與 §2；其餘沿用 2026-10-31（#400）的核對。
- registry 改版後，請重新核對 §1 的欄位路徑仍存在，並更新本節。核對當下的版本用 `git log -1 --format=%h -- scripts/schedule-registry.json` 查。
