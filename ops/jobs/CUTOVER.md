# #393 原驗收5：連線標籤與Mac入口防誤觸

這是808之後的獨立候選，只補原PLAN的切換契約；本候選不建立真標記、不停用launchd、不修改主checkout或實際連線。

## jobs 的 application_name 有效設定點

`cpbl.db.pool()` 把 `settings.database_url` 原樣交 `ConnectionPool`，沒有另外覆寫application_name；
`_configure` 只處理既有時區及API時限，不改標籤。由WP5僅在jobs服務的受保護 `DATABASE_URL`
明設唯一的 libpq `application_name=cpbl-jobs`：URI query參數或keyword DSN皆可，保留原身份／host／DB／schema。
例如URI使用 `…?application_name=cpbl-jobs`；已有query則作一個query參數，不保留相反的重複application_name。
不得把此jobs專用覆寫套到主站/API共用env。

既有 `PGAPPNAME=cpbl-jobs` 是libpq在未顯式給application_name時的fallback，jobs.py也只為未設值補預設；
因此只看到env不能證明實際DSN沒覆成別名。這不需修改DB角色／schema／SQL，也不需修改db.py。
標籤不是排他權限或唯一writer證據，WP7核發後的pg_stat_activity取樣仍另留實際收據。

## Mac舊入口的候選guard

共用標記固定在 `$HOME/Library/Application Support/cpbl-analytics/mac-jobs-disabled`。
它不依repo相對logs或當前worktree定位，所以同一Mac使用者在其他工作樹呼叫舊入口也看到同一標記。
入口只查存在，不讀內容、不建立／移除；一般檔、目錄或symlink（含dangling）存在都拒跑，退出78並印明示救援方式。

覆蓋原六工作入口：scrape-daily.sh、postseason-evening.sh、weekly-box-revisions.sh、weekly-game-pitches.sh、
schedule-watchdog.sh及alert_watch.py舊CLI；另涵蓋可直接手動同步的refresh-cpbl-prod.sh。
guard位於help/參數解析之後、舊業務初始化／受保護.env讀取／log與lock／Docker/DB/HTTP/healthchecks/launchd之前。
`--help` 仍零業務成功退出；原Linux `--jobs` 及daily的既有jobs專用入口在此前分流，Linux jobs.py直接入口不因Mac標記停用。
這是指定舊入口的防誤觸，並非所有Python CLI的DB授權機制；直接執行其他維護CLI仍須原租用。

標記存在時，只接受單次明示環境 `CPBL_MAC_RESCUE=1` 才允許原入口繼續；不自動刪標記、不bootstrap或啟動其他工作。
此flag只表達明示救援，不代替writer／DB／服務租用。只在核定的單次手動救援使用，
不得寫進.env、plist、常駐環境或launchctl setenv，避免重新允許自動工作。

**例外：`scripts/refresh-cpbl-prod.sh`（#517）**。它在 Mac 上不看標記就回78，`CPBL_MAC_RESCUE=1` 也不放行；
只有 `ROSTER_ONLY=1`（季後名單）能通過，而且標記存在時仍要照上段帶救援變數。其他入口維持本節原行為。

## 生效、回復與未驗

標記未建立時，入口維持原預設，候選本身不會停掉Mac的首度取得。
只有WP6／替代新路徑正式驗證、原切換前提滿足且WP7明核切換後，核定actor才可建立私有父目錄0700／標記0600，
再依原計畫停用六launchd並留證據；建立標記及bootout的具體次序／退出／排他，由同次切換租用明列，本文件不先操作。
原計畫回復為先確認VPS jobs停止／無衝突writer，經回復授權才移除標記並bootstrap原plist；
不得在VPS尚活躍時僅靠救援flag讓兩端並寫。
要恢復由Mac寫正式站，還要先還原 #517 的 PR，否則每日鏈與晚間鏈的同步步驟都會回78；還原前先做完下一節的評估。
本機只用假HOME與業務邊界樁核拒跑／明示救援，沒有執行真舊工作、建立真marker或讀真launchd；不代替切換後唯一writer取樣。

## 恢復由 Mac 寫入前要重新評估的保護（#517）

主資料夾舊本機版的 `refresh-cpbl-prod.sh` 有以下保護，#517 沒有合回 main，main 也沒有程式讀前四項的標記。
備份在本機 `~/.wf-evidence/cpbl-analytics/main-checkout-local-edit/`。

- **D/F 賽程不由 Mac 送**（`mac-non-a-df-external`，手動與排程都適用）：`games`、`game_schedule_status_revisions`，以及 `game_source_revisions` 的賽程來源列，不送標記所載年度的 D/F。標記內容不對，或缺下面的狀態表編號標記，就回78。
- **本季表不由 Mac 送**（`mac-daily-current-external`，只在排程觸發時）：`pitching_current`、`batting_current`、`team_current`、`fielding_current`、`team_standings`、`player_transactions` 的當年交接範圍。
- **來源軌跡表的編號由正式庫配**（`mac-game-source-target-allocator`）：一般軌跡同步與目標場 Box 兩條路徑，都在送出前移除序列重設；內容不符預期就停。
- **賽程狀態軌跡表的編號由正式庫配**（`mac-game-schedule-status-target-allocator`）：一般軌跡同步同上。
- **D/F 共用軌跡表的交易鎖**：D/F 已交接時，一般軌跡同步與目標場 Box 同步都先鎖表，再校正序列與寫入，避免和 VPS 同時寫入時把序列倒退。
  main 的一般軌跡同步只在排程觸發且有 A 賽程或 Box／PA 交接標記時鎖；目標場 Box 只看 A 賽程交接。
- **D/F 交接後的 freshness 對帳**：本機基準先排除已交接的 A 與 D/F 範圍，那部分的最近比賽日與完賽數改查正式庫再合併。main 只處理排程觸發時的 A 範圍。
- **開季切回時不套用本季表與 SABR 的排除**；SABR 的排除只在2026年生效。main 的 SABR 排除沒有這兩個條件。

反過來，main 有舊本機版沒有的 Box／PA 交接保護（`mac-boxpa-chain-external`），所以不能直接用備份覆蓋 main 版。
