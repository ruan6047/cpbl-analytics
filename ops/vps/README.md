# ops/vps：正式站 VPS 主機排程（版本化在本 repo，⛔ 不會自動安裝）

本目錄的 unit 檔只是 repo 內的版本化副本；安裝、啟用、停用都要需求方授權。`cpbl469-*` 的程序見
`docs/AI_RUNBOOK.md` §3〈新球季冠軍自動補列（#469）〉；`cpbl396-*` **尚未安裝**，安裝程序與排程登記在上線時才補。

| 檔案 | 作用 |
|---|---|
| `cpbl469-champion-autofill.service` | `docker exec prod_cpbl_api cpbl-champion-autofill`：收官判定 decided 且冠軍表缺該年才補列；⛔ 不 migrate |
| `cpbl469-champion-autofill.timer` | 每日 12:10（Asia/Taipei），避開 #393 每日 11:10 與週一 13:10；`Persistent=true` |
| `cpbl396-pregame-publish.service` | `docker exec prod_cpbl_api timeout 240 cpbl-pregame-publish`：一軍例行賽賽前看點，內容改變才新增一版；⛔ 不 migrate、不爬蟲 |
| `cpbl396-pregame-publish.timer` | 每小時 05、35 分（Asia/Taipei）；`Persistent=true` |

- 程式隨 CPBL 部署（`docs/AI_RUNBOOK.md` §7.3）送到；timer 裝一次後不用跟著換版。主機上的舊原始碼目錄已沒有人更新，裝 unit 要從審過的 commit 複製檔案並核對雜湊。
- 換後端時容器會先改名，剛好排到的工作會失敗一次，下一次排程補上。
- 冠軍補列與賽前看點都不屬 #393 lane（`/var/lib/cpbl393-*`、`cpbl393-*` timer），也不登記在 `scripts/schedule-registry.json`
  （該表只描述 Mac launchd job，由 `scripts/schedule_watch.py` 以 plist 對帳）。
- 靜態契約測試：`tests/test_champion_autofill_units.py`、`tests/test_pregame_publish_entry.py`。

## 賽季寫入 lane（`season-lane/`，#393 建立、#478 納入版控）

每日 11:10 與週一 13:10 由 systemd timer 啟動 `run.py`，以 lane 專用映像跑
`/app/jobs/jobs.py vps-season-daily|weekly`，寫逐場、逐球、打席、分項、進階、當季 SABR 與二軍總冠軍賽球員列。

| 檔案 | 主機位置 | 作用 |
|---|---|---|
| `run.py` | `/var/lib/cpbl393-scoped-publish/lane-478/` | 核對當年啟用檔與授權檔後 `docker compose run`；沒有當年啟用檔就回 `held_no_policy`、不寫 |
| `compose.season*.yml` | 同上 | 疊加在共用 `compose.yml` 之上：lane 映像、授權檔、模型資料、Pi 來源請求目錄 |
| `cpbl393-vps-season-daily.*`、`cpbl393-vps-weekly-pitches.*` | `/etc/systemd/system/` | 兩個 lane 的 service 與 timer |
| `cpbl393-scoped-non-a-results.service.d/20-df-authority.conf` | 同名目錄 | 二軍賽程發布端的當年核准條件 |
| `render_policy.py` | 不安裝，在暫存目錄執行 | `--year <年>` 產生兩份授權檔與三個啟用檔 |

- **只在主機、不得提交**：授權檔、啟用檔、`image-id`（一行 `sha256:<64 碼>`，root:root 0600）、
  `model-data/`、環境檔（沿用 `weekly-pitches-vps/weekly-pitches.env`）。
- **年份**：啟用檔名與內容都帶年份，程式以台北今年比對；授權檔在當年 12-31 到期。去年的檔留在原地不會生效。
- **權限**：`render_policy.py` 產出的檔都是 0600。安裝時兩份授權檔要改成 root:999、0440，啟用檔是 root:root、0600；
  不符時 `run.py` 印 `held`、回 78，不啟動容器。內容不得重排或改換行，啟用檔綁的是授權檔的 SHA-256。
- **沒有當年啟用檔**：兩個 lane 由 `run.py` 印 `held_no_policy`、回 0。二軍賽程發布端則是 systemd `ExecCondition` 不成立、整個 unit 略過，
  不會印 `held_no_policy`；那個條件只看檔名、能不能解析與 `year`，不核對 `scope`、`version` 與授權檔雜湊。
- **映像**：用線上後端映像另取固定標籤，不另外建（取法見 `docs/AI_RUNBOOK.md`〈每年開季〉首次安裝的步驟 e）。只由 `image-id` 決定；共用 `compose.yml` 釘的映像屬於各發布端，換 lane 映像時不動它。
  疊加檔不得 bind 主機上的程式檔，否則會蓋掉映像內的新版。
- **待補**：缺輸入的組不寫資料、整輪回 69、下一輪再試。
  進階數據的第一份快照要湊到既有人數下限，沒湊到就每天再試，休兵日也試；總冠軍賽球員列每場每天只問一次來源。
- **當季 SABR 的到齊判定**：當季投打表要在最後一場比賽之後發布過、兩張表都真的有列（看 `daily-current-published/` 的收據），
  每一場都有逐場成績與逐打席（缺就是 `derived_sabr_game_coverage`），而且 SABR 用到的每一欄都逐人不少於逐場合計。
  打者看打席、安打、二三壘打、全壘打、保送、故意四壞、觸身、盜壘、盜壘刺，投手看面對打席、安打、全壘打、保送、觸身、三振；
  沒有打席但有盜壘的人也算。差的人數在 `sabr_totals_behind`。
  官方下修數字時逐場表不會跟著改，差額會一直在：官方有那一列、每一欄都有數字、出賽數已經蓋住每一場，而且同樣的差額在更晚一天的收據裡還在，
  就視為官方數字，照算並列在 `sabr_official_differences`。其餘都是「不知道」，過多久都不會變成官方數字，會一直等。
- **當季 SABR 一直待補時怎麼看**：每一輪回 69，`held_lanes.sabr` 是 `derived_sabr_season_totals_incomplete`，`sabr_waiting` 有從哪一天開始等（`since`）與各原因的人數：
  `fewer` 有列有數字但比較少，隔一天會自己解決；`games` 出賽數不足；`team` 投手隊碼對不上；`unlisted` 官方沒有這個人；`blank` 官方那一列有空格；`box_blank` 逐場表有空格。
  等的時候八表整組停在上次成功的內容，不會寫錯，但會過期。`since` 超過三天就要有人看：先查官網球隊成績頁有沒有這個人、是不是空格。
  最可能的情況是整季只代跑、有盜壘而沒有打席的人，官方名單沒有列他；他第一次有打席、官方列出來之後就自動補算。
  要在官方沒有列的情況下放行，得由需求方決定，程式不會自己放。
- **沒有逐球**：官方這一輪確認已完賽、逐球 0 筆、也沒標示略過，就先建打席與分項，打席標 `source_missing`，不代表球場沒設備。
  該場仍列待補（`derived_tracking_pending`）、每天再抓（每輪最多請求 8 場）；待補場次先排，最多用一輪名額的一半，沒排到的列在 `still_waiting`，
  只要還有待補就回 69。逐球到了，打席與分項各重算一次（分項不讀逐球，數字不變），之後不再重寫。
  抓取失敗、未完賽、官方給了逐球卻讀不出來（`final_unreadable_pending`）或標示略過卻有逐球，都不算 0 筆，照舊不建。
- **官網 box 補件的名額**：每輪最多 2 場。還缺的場次排成一列（進度檔的 `www_queue`），請求清單匯出給 Pi 的前一刻才換到隊尾。
  每輪第一個位置給等最久的，第二個在「沒送過」與「送過仍沒補好」之間輪流；補好就離開隊伍。隊伍長度在 `still_queued`。
  一場固定 2 次操作（開頁、取資料），一輪最多 4 次。上限是每個來源工作階段 90 次、210 秒，box 每輪只開一個，每日與每週各自計算；另外還受整輪十分鐘（從這一輪開始算）限制。
  時間只在匯出清單的地方判斷一次：剩下的時間扣掉 10 秒收尾，要大於清單規定的間隔（兩次操作 1 秒），也就是還剩超過 11 秒才送。
  不夠就到此為止，那一場順位不變、下一輪先送，`held_lanes` 記 `www_source_budget_exhausted`。這是最低限度，不含 Pi 取件與官網回應的時間：剩十幾秒時送得出去，但可能逾時，那一場會排到隊尾。
  判斷之後到清單真的匯出之前還要寫檔，這段時間不再重新判斷，所以剩餘時間剛過門檻時也可能送出一份來不及抓的清單（見下面的已知限制）。
  來源報錯會停掉同一輪剩下的，但下一輪由別的場次開頭；程式在匯出前後被中斷也一樣。單場製票、收據或寫入失敗只留住那一場，原因在 `held_games`；整組停下的原因在 `held_lanes`。
- **投打對戰（`matchups` 組）**：排在分項之後，用已入庫的逐打席重算當年一軍 A、C、E 的對戰，再把生涯列更新成「到 2026 季末的基底＋2027 起各年合計」。不連官網、不連 stats。
  - 授權檔有這一組，就一定要有 `matchup_base_sha256`（投打對戰生涯基底的指紋，和分項的 `career_base_sha256` 是兩回事）。`render_policy.py` 給了 `--matchup-base-sha256` 才會寫這一組；
    一次性補正還沒做、或要停掉這一組時，就不要給。
  - 選場只認官方完賽或完賽證據，比分不算數：保留賽停在中止比分時不計入，續完後整場算一次。官方已標完賽但比分沒抓到的場次照樣計入並核對。
    日期已到、任一隊有得分而官方還沒標完賽的，以及官方已標完賽卻沒有日期的，列在結果的 `not_final`，不算失敗。
  - 每個賽別各自一筆交易。下列情況那個賽別不寫、保留舊值、回 69，下一輪再試，原因與場次在 `matchup_results`：
    `matchups_source_missing` 已完賽的場次缺逐打席、打者或投手單場成績；`matchups_outcome_unknown` 出現沒看過的結果詞；
    `matchups_box_mismatch` 逐打席合計和單場成績不同；`matchups_completed_games_decreased` 已完賽場數比上次成功時少（`games` 是上次與這次的場數）；
    `matchups_games_baseline_absent` 表內有當季資料卻沒有場數紀錄；
    `matchups_career_base_changed` 基底和授權檔綁的不同。
  - 上次成功的場數與最後一場的比賽日存在 `cpbl.batter_pitcher_matchup_season_games`，和資料同一筆交易寫入，不在進度檔；手動重算也比同一份。
    比賽日就是畫面上的「對戰資料到」：被擋下的賽別停在上次成功那天，各賽別互不影響。場數真的該變少時的處理見 `docs/AI_RUNBOOK.md`〈投打對戰的一次性補正〉。
  - 資料庫錯誤（等鎖逾時、斷線）和分項組一樣讓整輪失敗，後面的當季 SABR 這一輪也不跑；已提交的賽別留著，下一輪重跑。
  - `matchups_box_mismatch` 連續多天卡在同一場：先看官方單場成績是不是還沒更正。確認是來源本身就不一致、不會再改，就把那一場加進
    `src/cpbl/resources/matchup_game_exceptions.v1.json`（寫原因與依據），隨下一次映像上線後恢復更新。
  - 不看收官：總冠軍決勝場隔天一軍已收官，這一組仍會檢查。但那一場的逐打席若沒有人補進來，會一直回報 `matchups_source_missing`。
  - 不顯示生涯對戰的打者只寫年度列，代號列在結果的 `hidden_hitters`。
  - 這條 lane 不寫、也不同步 `cpbl.pregame_snapshots`；那張表只由 #396 的賽前看點發布寫入。
- **已知限制**（需求方 2026-12-23 接受：[第一次](https://github.com/ruan6047/cpbl-analytics/issues/478#issuecomment-7983351019)、[擴大範圍](https://github.com/ruan6047/cpbl-analytics/issues/478#issuecomment-7988497271)）：
  - **官網單場補件可能白排一次**。發生條件：判斷時間夠用之後、清單匯出之前，寫檔花掉的時間讓剩餘時間掉到最低需求以下。影響：那一場照樣送出、來不及抓完，又排到隊尾，可能延後補到；
    同樣的條件若每輪都發生，會一直補不到。資料不會寫錯。多久發生一次沒有量過。
  - **分項可能分錯**。發生條件：同一個半局裡，官方逐打席的事件號位數不一樣（例如 1、2 之後補了 10）。分項依文字順序排事件，正式打席依數字順序排，
    末球前的比分就可能取到別筆，該打席被分到錯的比分類別（領先、相同、落後），鍵消失的檢查也看不出來。
    影響不只「依比分」：打者與投手的壘包、出局數，還有打者的棒次也會分錯（審核用假資料各重現過一次）；打席被拆開、錯合或換了責任投手時，對手類別、局數與滾飛出局數可能跟著錯。
    當季與生涯都會，而且球員的打席總數可能仍然正確，所以逐人核對打席數不一定看得出來。正式打席與投打對戰依數字順序排，不受影響。
    抽查正式站 31 場、9,300 筆事件，事件號都是 10 位數，兩種順序沒有不同；這是抽樣，不是官方保證。
  - **SABR 可能照舊數字算**。發生條件要同時成立：官方當天的當季表漏列某位球員、資料庫因此留著他之前的數字、他的出賽數已經蓋住每一場、逐場合計比那個數字多，而且同樣的差額在更晚一天的收據裡還在。
    程式只知道整張表有發布，不知道這位球員當天有沒有被列出，會把舊數字當成官方下修。影響：打者與投手的當季表都可能，指標偏高偏低都有可能，看少算的是哪一欄。
    例如打者少算盜壘失敗，他的 wSB 會偏高；投手少算被安打，那一隊的 DER 會偏高；聯盟的率也會跟著偏。官方再列出他之後，會用新數字重算。
    這種情況會算進結果的 `sabr_official_differences`（只有每張表的人數，沒有名字，和真的官方下修分不出來）。這一欄只在當輪真的做了這項判斷時才有：
    上次已經算成功、輸入又沒變時直接沿用上次結果；缺場次資料，或還沒有新一天的當季表收據時，更早就停下。這幾種情況都不寫這一欄，所以某一輪沒看到不代表差額已經消失。
- **分項鍵消失**：重算後少了既有的鍵，該賽別整組不寫、留著舊值。進度檔記著上次成功時每一場、每位球員的主客、球場、角色、對手與逐打席產生的分項鍵。
  少掉的每一個鍵（含項目序號，對各隊的分項含對手）都要找得到當時產生它的場次，而且每一場都要能說明現在為何不再產生：
  那個條件真的改了（改期、換球場、主客隊、投手角色），或逐打席重抓過、核對過、打席內容真的改了，
  而且全場每個人的打席數都和逐場成績相符、重算讀的每一格官方都有明確給值（來源紀錄的 `unstated_fields` 是空的，表裡也沒有空格；
  壘上沒人是官方給的空字串，算有給）。這項紀錄從 #478 起才有，之前抓的場次要重抓過才有，沒有就不能拿來解釋。逐球晚到只換來源版本、打席內容沒變，不算理由。放行了哪些場次記在結果的 `released`。
  球員列少了任何一位的場次不能拿來解釋；沒有上次的記憶（第一次執行、舊格式，或映像換版改到分項的計算程式）也不放行，要人看過原因再處理。
  一軍與二軍分開算，一邊被擋不影響另一邊；當天沒有比賽也會檢查已算過的場次有沒有更正。
- 靜態與行為測試：`tests/test_vps_season_lane_478.py`、`tests/test_vps_season_groups_478.py`、
  `tests/test_vps_splits_correction_478.py`、`tests/test_vps_plays_complete_478.py`、`tests/test_vps_zero_pitch_478.py`、`tests/test_vps_fair_queue_478.py`、
  `tests/test_vps_season_matchups_478.py`。
