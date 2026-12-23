# CPBL_SITE_MAP — 中職官網架構地圖（爬蟲事實單一來源）

> 涵蓋兩個站台：**www.cpbl.com.tw**（主站）與 **stats.cpbl.com.tw**（官方進階數據站）。
> 目的：官網改版 / 反爬升級時，照「§5 改版排查 SOP」快速定位要修哪裡，不必重新逆向。
> 所有事實皆實測確認；更新本檔時同步更新對應模組 docstring。最後核實：2026-10-29。

---

## 1. 兩站總覽

| | www.cpbl.com.tw（主站） | stats.cpbl.com.tw（進階站） |
|---|---|---|
| 技術棧 | Vue SPA + ASP.NET MVC（AJAX action） | Next.js App Router（RSC 串流） |
| 反爬 | **HiNet CDN Anti-DDoS JS 挑戰**（2026-06 起；純 httpx 回 428） | 無挑戰（純 httpx 可用）；部分 API 經 gated proxy |
| 我方 client | **Playwright**（`ingest/_browser.py` 單例 session） | httpx 直連 |
| IP 限制 | VPS 機房 IP 被擋（404）→ **只能本機爬** | 台灣住宅 IP 正常 |
| token | 三種（見 §3） | 無 token |

---

## 2. 主站反爬層（`_browser.py`，所有主站爬蟲的地基）

**機制**：Playwright 開頁讓 HiNet 挑戰 JS 跑完 → 同一 page context 內用
`page.evaluate(fetch)` 發 AJAX（cookie/指紋一致才 200；cookie 交接給 httpx 不行）。
模組級單例：一個爬蟲 run 共用一個 browser context，挑戰過一次全程有效。

**挑戰是機率性的**，且對「短時間連續冷啟動」會**升級節流**（2026-07-03 實測）。
內建三層自癒（都會 log warning，重試退避 2s/6s/15s）：

| 症狀 | 自癒手段 | 對應方法 |
|---|---|---|
| 首載回挑戰頁（缺 token） | 重載頁面退避重試 | `page_html(require=…)` |
| in-page fetch 被攔（status=-1 / 428） | 重載頁面退避重試 | `post()` |
| cookie 壞掉→重定向迴圈（TOO_MANY_REDIRECTS） | 換乾淨 context 重試 | `_goto()` |

**操作紅線**：CLI 整輪失敗時**勿立刻重跑**——連續冷啟動會讓 HiNet 節流升級成
「token 時好時壞→fetch 全掛→重定向迴圈」的惡化循環。**先冷卻 15–20 分鐘**再單次重試。
**排程紅線**：每日自動爬掛 **10:10 白天時段**，勿排深夜/凌晨（深夜加嚴，見下）。
**斷路器**（2026-07-04 起）：批次迴圈（fighting/detail）連續 3 位選手失敗即拋錯中止
整輪（`_browser.check_circuit`，門檻 `CPBL_SCRAPE_CIRCUIT` 可調）——單人偶發失敗照舊
略過，連續失敗＝節流訊號，不再讓剩餘名單持續打站。
深度節流（重打多輪後）會進一步供**快取頁變體**（頁面完整但無 session token，見 §5），
此時 15–20 分不夠，需 **2 小時以上**深度冷卻；診斷探測本身也算打站，一次失敗後
最多再探 1 次就必須停手。

### 已驗證安全下界（#382，2026-10-28／29）

> ⚠️ 這是**下界，不是觸發點**；只在白天驗證過，兩個因素都是**單次觀察（n=1 段）**。
> 寫的是量到「沒出事」的條件，不保證超過就會被擋，也不保證低於就一定安全。

做法：獨立探測器（headless Chromium、固定 UA、`--disable-blink-features=AutomationControlled`，
同一 page context 內 in-page fetch POST `/box/getlive`，`redirect: manual`），**單線**
（上一個回應回來才送下一個），出現第一個前兆就停、不重試。前兆判準 S1–S6 見 #382 PLAN §3。

- **請求間隔**：單線開始到開始間隔 **0.5 s**（實測中位數 0.513 s、最小 0.5 s，n=200）未觸發。
  - 2026-10-28 11:22:48–11:33:57 CST 一段內依序跑 0.8／0.6／0.5／0.4 s 各階（每階預定 200 POST，0.4 s 階
    實際只送了 174 個即停；階間停 60 s），約 11 分鐘、累計第 **774** 個 POST 時，在 0.4 s 階被**轉址一次**
    （in-page fetch 回 `opaqueredirect`，狀態碼不可見、未證實是 302；S3，n=1）。
  - 0.4 s 階的實際間隔中位數仍是 0.5125 s（被回應耗時撐住），與 0.5 s 階的差別只在短間隔尾端
    （最小 0.402 s）、依請求開始時間任意 60 秒內最多 POST 數
    （118 對 114）與累計量（774 對 600）；**無法區分是哪一項觸發**。
  - **0.5 s 是保守取值，不是量出來的門檻**。「0.4 s 會被擋」「約 775 次會被擋」「約 11 分鐘會被擋」都不成立。
  - 對照 #357（2026-10-27 15:53–16:20）：≥1 s 間隔 1,481 場全部 200、無挑戰／428／重定向。
- **連續冷啟動**：2026-10-29 10:34:15–10:46:02 CST，連續 **12 次**冷啟動（每次開新瀏覽器、
  開頁取 token 後送 3 個 POST 間隔 10 s、關閉後 30 s 再開；每次循環約 60 s）**沒有任何訊號**。
  - **12 是探測上限（PLAN 預設），不是門檻**；本次沒有往上探。
  - 觀察（原因未知，n=12）：開頁耗時分兩群，約 6 s（8 次）與約 12 s（4 次）；token、轉址、POST 都正常。
- **兩種延遲狀態**（觀察，原因未知）：POST 耗時有約 170 ms 與約 450 ms 兩群，兩段量測都看過；
  約 450 ms 狀態下跑過數百個 POST 沒有其他訊號；**沒有證據顯示約 450 ms 是節流前兆**，
  成因未證實（延遲狀態切換也會觸發 S6）。
- **限制**：
  - 每次請求間隔**不保證**：單線下實際間隔＝max(目標, 回應耗時)，回應變慢時間隔會被拉長。
    本次 0.4 s 階實測中位數仍為 0.5125 s（最小 0.402 s）；這是本次回應耗時下的結果，
    不是單線的固定下限（回應約 170 ms 時應可更短，推論、未量）。
  - 節流是否以 **IP 為單位是假設**，未驗證；本機住宅 IP 量到的，不代表別的出口 IP。
  - 只驗證過白天（10:31–11:34）；**未驗證深夜**（深夜加嚴，見下節）、**未驗證併發請求**。
  - 只適用上述做法；與 `_browser.py` 有細節差（無自癒重試、固定 UA、不讀 `CPBL_SCRAPE_*`）。
  - 與其他排程打站的重疊：**既有檢查未發現重疊，仍有觀測限制**。
    - 探測器每個請求前檢查每日鏈鎖、其他爬蟲程序（只比對程式名稱與腳本路徑，
      `zsh -c "…"` 形式擋不到）與晚間鏈 `WWW_REQ` 計數；probe-log 只記段開頭計數（各段皆 0）。
    - 段內與段後 `WWW_REQ=0` 是**執行者事後核對**的結果，來源為
      `logs/postseason-evening-20261028.log`、`logs/postseason-evening-20261029.log`
      的 `WWW_REQ card=293` 行數（兩檔全日皆 0 行）。
    - 每日鏈本身打 www 的請求數 log 讀不到，不能排除 log 沒記到的請求。
- **證據**（本機，不在 repo）：
  - `~/.wf-evidence/cpbl-analytics/382/probe-log.jsonl`（1,474 行，sha256
    `a63a26448318d30d779ff07a4f1e82aee9582fb7cf9fdaae0153210aaa27f5ba`）：間隔段第 619–1404 行、
    冷啟動段第 1405–1474 行。
  - 探測器 `probe.py`：間隔段用 sha256 `f1af26f37b1abc4ede0cab928b626a5c1caf2e1bb2fcfe24a8f165a65b802f44`，
    冷啟動段用 `81acb6bdb7343e7a6069d5beb23b0bb64f35bbff9e42e8cf3c67dbb218af0757`
    （只多一次性每日鏈覆寫旗標，判準不變）。判讀見 `382/exec-1/wp3/WP3-DRAFT.md`。
  - #357 對照：`~/.wf-evidence/cpbl-analytics/357/exec-wp1/fetch-log.jsonl`（sha256
    `595909ba9473e634d8e40bc1022fe3f00df60b588a4d4446cc78456ca1d08fb2`，3,905 場完成）。

依賴：`uv sync --group scrape && uv run playwright install chromium`（只在本機）。

### 深度封鎖狀態（2026-07-04 凌晨實測，重要）

挑戰在**深夜/重打後**會進入「**針對新訪客的重定向迴圈**」硬封鎖，特徵與對策：

- **瞬間** `ERR_TOO_MANY_REDIRECTS`（<1s，未進挑戰）；**2 小時冷卻無效**（非單純速率節流）。
- 同 IP 同時刻：使用者**既有 session 的真 Chrome 暢通**、**Safari（壞 cookie）也迴圈**、
  **所有 Playwright 變體全滅**（headless／headed／`channel=chrome` 真二進位／+stealth `--disable-blink-features=AutomationControlled`／+注入真 cookie 皆然）。
- 注入真 Chrome cookie 可讓**首頁**載入（不迴圈），但 **/schedule 深連結仍不放行**——
  差別在真瀏覽器走 **SPA 內部導航**（點賽程＝Vue 換頁+AJAX，不重載不重挑戰）。
- **反證**：本 session 稍早（未重打前）冷啟動 **6/6 連過** → 平時可用，深夜是站台加嚴狀態。
- **可調環境變數**（`_browser.py`）：`CPBL_SCRAPE_HEADED=1`、`CPBL_SCRAPE_CHANNEL=chrome`、
  `CPBL_SCRAPE_PROFILE=<dir>`（持久化 cookie）、`CPBL_SCRAPE_UA=default`。深夜實測皆未破解。
- **對策**：**改白天時段重試**（站台非加嚴狀態）；勿在深夜/加嚴期繼續打，只會延長封鎖。
  真要深夜出資料，唯一確定可行是**驅動使用者既有 session 的真 Chrome**（CDP 被 Chrome 136
  預設 profile 安全限制擋住，需 profile-copy 方案，尚未實作）。

---

## 3. 主站 token 三態（改版時先分清是哪一種）

| 型態 | 取法 | 用法 | 正規表式 |
|---|---|---|---|
| **A. header-token** | 頁面 inline JS 抽 `RequestVerificationToken: '…'` | 放 **HTTP header** `RequestVerificationToken` | `RequestVerificationToken:\s*'([^']+)'` |
| **B. hidden-input** | `<input name="__RequestVerificationToken" value>` | 隨**表單 body** 提交（或放 header，依 endpoint） | `name="__RequestVerificationToken"[^>]*value="([^"]+)"` |
| **C. function-block** | 頁面 JS 特定函式區塊（如 `getFighterScore: function`）內的 token | 放 header，**每個 endpoint 各自的 token** | `_token_in(html, marker)` |

⚠️ A 與 B **不可互換**：getgamedatas 用 B 會 500。

## 4. 端點對照表（模組 × 頁面 × endpoint × token × 回傳）

### 主站 www.cpbl.com.tw

| 模組 | 過挑戰頁（token 來源） | endpoint / 解析目標 | token | 回傳 / 解析錨點 |
|---|---|---|---|---|
| `cpbl_site` | `/schedule` | POST `/schedule/getgamedatas`（calendar+location+kindCode） | A | `{"Success":true,"GameDatas":"<JSON字串>"}`，需**二次** json.loads |
| `cpbl_gamelog` | `/box?year=&KindCode=&gameSno=` | POST `/box/getlive`；box 頁本身解析賽事明細 | B | `ScoreboardJson`（逐局）+ `LiveLogJson`（逐打席）；一個 token 重用多場 |
| `cpbl_stats`（投打進階） | `/stats/recordall` | POST `/stats/recordallaction` | B（**表單欄位**） | HTML 表格；選手 id 錨點 `/team/person?acnt=(\d+)` |
| `cpbl_stats`（團隊/名單/守備） | `/team/teamscore?ClubNo=` | POST `/team/teamscoreaction`（Position=01 打者/03 守備） | B | HTML `<tr>` 解析；同上錨點 |
| `cpbl_standings` | `/standings/season` | POST `/standings/seasonaction`（Year+KindCode+SeasonCode） | A | HTML 表格（含勝差/H2H/近十場/淘汰指數） |
| `cpbl_fighting`（投打對決） | `/team/fighting?Acnt=` | POST `/team/getfightingoptsaction` + `/team/getfightingscore` | C×2（opts/score 各一） | JSON；score **只給 fightingTeamNo 不給 fightingAcnt**（給了會空） |
| `cpbl_player_detail`（對戰各隊/分項） | `/team/person?acnt=` + `/team/apart?Acnt=` | POST `/team/getfighterscore` + `/team/getapartscore` | C×2（各自頁面） | JSON；vs-team **無 kindCode**（二軍不可用）、apart 有 |
| `cpbl_transactions`（升降） | `/player/trans` | POST `/player/trans`（傳統表單：Year+Month+ClubNo+…+token） | B（body） | HTML 表格事件列 |
| `cpbl_awards` | `/stats/yearaward` | POST `/stats/yearawardaction` | B | HTML；得主錨點 `/team/person?acnt=` |
| `cpbl_player_bio` | `/team/person?acnt=`（純頁面） | 無 AJAX；解析 `<dd class="…">` | — | SSR HTML（可用 `domcontentloaded` 快載） |
| `cpbl_coaches` | `/team/index?teamNo=`（純頁面） | 無 AJAX；解析教練區塊 | — | SSR HTML |
| `run_scrape_legends`（退役生涯分項） | 同 `cpbl_player_detail`（apart 端點，year=9999、kind A/C/E） | 同上 | C | 名單=現任教練前球員 + 7 生涯榜 top10 |
| `cpbl_site.lineup_acnts` | ⚠️ **純 httpx** GET `/box` + POST `/box/getlive` | 當日上場名單（BattingJson/PitchingJson） | B | **例外：此路徑 httpx 目前可直連**（2026-07-04 實測 200；挑戰未覆蓋或機率性）。若日後回 428 → 改走 `_browser` 即可 |

> **getlive `LiveLogJson` 的同一事件號多列**（#357）：`MainEventNo` **不是**列唯一鍵。每場最後一個
> 事件號下，實際打席／事件之後跟一筆同號的「比賽結束」或「主審裁定比賽結束」（2026 全 608 場；
> 原文陣列依事件號遞增、標記全在同號組最後）。兩列只差 `Content`、`Pkno`、`IsSpecialEvent`（＋少數
> `Rowstamp`）。`Pkno` 是英數字串（如 `Z063OE5D`），2026 逐列唯一、不可當整數排序；2018–2025 未證。
> `IsSpecialEvent` 值域不只 0/1（主列見過 `"2"`／`"3"`，現行 `_b()` 轉成 false）。入庫拆法見 GLOSSARY「同號多筆」。

> **getgamedatas 的官方先發欄位**（#292 S11）：每場 entry 的 `HomePitcherAcnt`／`VisitingPitcherAcnt`
> （另有 `*PitcherName`）是官方公布的預定先發，`cpbl_site.upsert_games` 寫進 `games.home_starter_id`／
> `away_starter_id`（原地覆寫），原始 entry 另存 `game_schedule_status_revisions.raw_payload`（內容相同只更新
> `last_seen_at`）。空字串＝官方尚未填（入庫為 NULL），不是「沒有先發」。開賽時刻另有 `GameDateTimeS`（鐘點字串）。
> 賽後 entry 的同欄位是官方最後的值，須與賽前觀測分開看（`IsPlayBall`／`GameResult` 判開賽後）。
> 這兩欄**沒有公布時刻**：`fetched_at`／`last_seen_at` 只是本站觀測時刻，⛔ 不可當官方公布時刻。
> 與 stats 單場 API `Pitchers[]`（START 後才出現、不可倒推先發，Runbook §3）是不同來源。

> ⚠️ `cpbl_season_backfill.py` **已壞**（遺留）：仍以舊 httpx 簽名呼叫
> `_teamscore_token(client)`，但 `cpbl_stats` 遷移 Playwright 後簽名已改為無參數，
> 一執行即 TypeError。要再用（回填 opendata 未涵蓋年份）須先改接 `_browser` 版 helpers。

### 進階站 stats.cpbl.com.tw（httpx 直連，無挑戰）

| 模組 | endpoint | 解析 | 改版訊號 |
|---|---|---|---|
| `cpbl_advanced` | GET `/api/proxy/v1/leaderboards/{pr-table,exit-velocity,batted-ball,pitch-tracking}` | 官方 JSON；以 `searchType=batter|pitcher`、`gameKind`、`year` 查詢。⚠️ `pitch-tracking` 一人多個 `PitchType`，不得只按 acnt 壓平 | HTTP 非 200／natural key 重複或 schema 變 |
| `cpbl_pitch_tracking`（logs 路徑） | GET `/api/proxy/v1/players/logs`（**公開 JSON API**） | `Data.Logs[].Trackman.{Play,Pitch,Hit}`；`Trackman=null`＝該筆沒有 TrackMan，不收；單筆 null 不足以證明整場／球場無設備 | HTTP 非 200 / schema 變 |
| `cpbl_pitch_tracking`（單場路徑，`scrape_game_pitches`） | GET `/api/proxy/v1/games/{year}-{kind}-{sno}` | `Data.Game.LiveLog[]`；每筆與 logs 逐球**同 schema**（同欄位名＋同 `Trackman.{Play,Pitch,Hit}` 巢狀），故共用同一 pure parser。牽制／換投／暫停等非投球事件 `Trackman=null`，同樣不收 | HTTP 非 200 / schema 變 |

> `cpbl_advanced` 與逐球主流程目前皆走 JSON API；player page RSC helpers 只留 legacy／診斷用途。
> 逐球含二軍（kindCode D）——查詢一軍**必須**過濾 `kind_code='A'`。

## 4b. 未爬資源盤點（擴充時查這裡，不用重新逆向）

> 2026-07-04 實測盤點。標註「已爬 ✅ / 未爬 ⬜ / △ 部分或間接」與擴充提示。
>
> ⚠️ **本節兩張表的 ✅／⬜ 受機械對帳**（`tests/test_sitemap_reconcile.py`，DEV-SITEMAP-RECONCILE1）：
> 標記必須與 `src/cpbl/ingest/*.py` 的 **module docstring 宣告**一致，改錯會讓 `uv run pytest` 轉紅。
> 手動查看用 `uv run python tests/test_sitemap_reconcile.py`。
> ⚠️ **對帳只驗「有沒有在爬」，不驗「爬回來的對不對」**——標 ✅ 不代表該端點回傳的資料正確
> （反例見下方 `/standings/season` 一列與 `#154`）。

### 進階站 stats.cpbl.com.tw（httpx 直連，全站無挑戰）

站台路由（首頁 nav 實測）：`/players`、`/players/{acnt}`、`/rankings`、`/schedule`、
`/schedule/{year}-{kind}-{sno}`（單場頁）、`/news/{google-docs-id}`。2026-09-23 重抽另見
`/contact-us`、`/legal/privacy`（靜態頁，無資料）。

**已觀測 API 面**（2026-07-22 重新掃描 30 個 `_next` JS chunks；2026-09-23 再掃首頁／排行／選手／
賽程／單場共 6 頁的 39 個 chunks，唯一新增的是下表 `/v1/games/schedule/{date}`；fetch wrapper 統一打
`/api/proxy` + 路徑）。這是站台當刻 client 使用介面，不宣稱官方永久 public contract：

| 端點 | 狀態 | 內容 / 已驗證事實 |
|---|---|---|
| `/api/proxy/v1/players/logs` | ✅ 已爬（`cpbl_pitch_tracking`） | 逐球 TrackMan；支援 kindCode A/C/D/E |
| `/api/proxy/v1/players/{acnt}` | ⬜ | 只回 bio（Basic：身高體重／異動 Rmk／守位）；個人進階彙總改由 leaderboard JSON API 取得，不再依賴 player page RSC |
| `/api/proxy/v1/games/{year}-{kind}-{sno}` | ✅ 完賽逐球已落地（`cpbl_pitch_tracking.scrape_game_pitches`，Gate 1-2）；`LIVE-GAME-BACKEND1` live shadow 進行中 | 單場物件 `Data.Game`：隊伍／狀態／投手線／`LiveLog[]`；`LiveLog[]` 每筆與 logs 逐球同 schema。2026-A-99 完賽逐球實測與逐投手 logs **逐列等價**（32 場 8992 列 0 差異）；Gate 3 bootstrap（2026-07-24，近 5 天窗口 6 場、1184 列）對正式 `pitch_tracking` 亦 0 差異。2026-07-26 三場 `START` 實測 `LiveLog` 可隨賽況增加，stats 一度領先 www 2 事件並於約 10 秒後追平；三場賽中非空 TrackMan 均為 0（⚠️ **已過時**：2026-09-07 20:07:49 賽中實抓 A-304 140 球、A-306 141 球，與當時 LiveLog 140／134 列同步——賽中 TrackMan 可用，見記憶 pitch-tracking-venue-coverage）。完賽後 A-223 已有 249 球，A-224／225 仍為 0，故 `final + 0` 仍只可判 pending。2026-A-226～228 的 T-30h／T-90m／T-60m／T-30m 觀測未出現獨立 probable starter key；兩隊 `Pitchers[]` 皆只在 `START` 後非空並帶 box 統計，不得由 `RoleType=先發` 倒推為預告先發。 2026-09-23 實抽 `Data.Game` 頂層：`GameId`／`SkipTrackman`／`GameStatus`／`Visiting`・`Home`（`Team`、`Score`、`AccumulationScore`、`HittingCnt`、`ErrorCnt`、`Hitters[]`、`Pitchers[]`、`InningScore[]`）／`Field`／`KindCode`／`GameSno`／`PreExeDate`／`Week`／`InningSeq`／`VisitingHomeType`／`LiveLog[]`／`WinningPitcher`／`LoserPitcher`／`Closer`／`MVP`／`Referee[]`。`Pitchers[]` 每人帶 `IsSaveOK`／`IsSaveFail`（字串 `'0'`／`'1'`，⚠️ 以 truthy 判斷會全部成立；已由 `scrape_game_pitches` 同請求寫入 `pitching_game_flags`，migration 073）、`RoleType`（先發／中繼／最後一任）、`ReliefPointCnt`；近 20 場（A-324～343）救援成功 6 次、失敗 5 次。⚠️ 對帳兩表時 `real`(float4) 欄位與 shadow 全精度 float64 值須先做 float4 round-trip再比對，否則儲存精度截斷會讓每列都假陽性不一致。 |
| `/api/proxy/v1/games/schedule` | ✅ Gate 3 shadow、隔離 live observer 與 live worker 使用 | `kindCode`＋`year`＋`month`；回 `Data.Games[]`，單筆含 `GameId`（`"{year}-{kind}-{sno}"`）、`GameStatus`、`SkipTrackman`、`KindCode`、`GameSno`、`PreExeDate`、`Visiting/Home.Score`、`Field.Abbe`、勝敗投／裁判等。`SkipTrackman=true` 只可作單向 skip 證據，false 不保證資料完整。**`GameStatus` 已實測值域：`FINISHED`／`SCHEDULED`／`POSTPONED`（延期）／`RESERVED`（保留賽）／`START`（進行中；2026-07-26 三場一軍例行賽）**；`START` 必須依 raw status 判定，0-0 仍可能已開賽。`RESERVED` 與 `SCHEDULED` 皆 `Score` 恆 0-0、`WinningPitcher=null`，**不能用比分分辨，只能看 `GameStatus`**。⚠️ **同一 `GameSno` 可能在月回應內出現多筆**（延期/保留賽改期各留一筆歷史記錄，`PreExeDate` 不同；實測 `2026-A-151`：`POSTPONED@06-09`→`RESERVED@06-25`→`FINISHED@06-28` 三筆並存），需以最新 `PreExeDate` 者為現況判定，不可用 `{GameSno: row}` 直接覆寫（覆寫順序取決於 API 回傳序，可能讓 FINISHED 被舊記錄蓋掉）。 |
| `/api/proxy/v1/games/schedule/{YYYY-MM-DD}` | ⬜（與月賽程重疊，低價值） | 2026-09-23 新發現：單日賽程，一次回當日一二軍全部場次（2026-09-22 → 5 場），單筆欄位同月賽程並多 `Week`／`InningSeq`／`VisitingHomeType`。路徑參數只接受 `YYYY-MM-DD`，帶 `GameId` 或 `YYYYMMDD` 回 404。 |
| `/api/proxy/v1/leaderboards/pr-table` | ✅ `cpbl_advanced` | 官方 PR 排行榜（各進階指標全聯盟百分位表） |
| `/api/proxy/v1/leaderboards/exit-velocity` | ✅ `cpbl_advanced` | 擊球初速排行 |
| `/api/proxy/v1/leaderboards/batted-ball` | ✅ `cpbl_advanced` | 擊球型態排行 |
| `/api/proxy/v1/leaderboards/pitch-tracking` | △ 已抓但資料契約待修 | 一位球員多列 `PitchType=fastball|breakingball`；現行 acnt merge 會覆寫，見 `OFFICIAL_DATA_GAP1_RESULTS.md`。⚠️ **2026-09-23 實測**：帶 `searchType=pitcher` 回 **0 列**，不帶 `searchType` 回 336 列（投手 × fastball／breakingball），此端點實為投手專屬、不分 searchType。7/23 入庫的 `role=batting` 285 列與 `role=pitching` **逐列相同且 acnt 全為投手**＝錯標。全量快照（本表與 `advanced_league_summary` 唯一寫入路徑）**無任何排程**，兩表停在 2026-07-23；兩表在 API／模型／前端**零讀取端**。需求方 2026-09-23 裁定暫不修，網站要用時再處理。 |
| `/api/proxy/v1/leaderboards/summary` | ✅ `cpbl_advanced`（→ `advanced_league_summary`） | 官方聯盟 BattedBall／ExitVelocity／PrTable／分球種 PitchTracking 基準；參數 `gameKind`＋`year` |
| `/api/proxy/v1/home?TeamRecordsYear=` | ⬜（低價值聚合） | 首頁賽程、戰績與排行榜整包；多與既有來源重複，不建議另存一份 |
| `/api/proxy/v1/players/autocomplete` | ⬜ | 選手搜尋（低價值） |

- **2026-09-23 排行頁實抽參數組**（前端 chunk 內的組裝函式，非腦補）：`searchType`、`gameKind`、`year`、
  `month`、`teamCode`、`opponentTeamCode`、`defendStationCode`、`batSide`、`pitchHand`、`fieldAbbe`、
  `pitchType`、`playerAcnt`（`minEvents` 為前端本地過濾）。實測 `pitchHand=L|R`、`month`、`opponentTeamCode`
  皆回不同數值（郭天信 0000005549：全季 468 PA／wOBA .322、對左投 121 PA／.226、對右投 355 PA／.353；
  ⚠️ 對左＋對右＝476 ≠ 全季 468，差 8 原因未查）。`fieldAbbe` 以中文「大巨蛋」查回 0 人，正確值域未知。
  **這些分項維度目前全未入庫。**
- leaderboards 現行 ingest 的基本查詢參數已確認為 `searchType=batter|pitcher`、`gameKind`、
  `year`；頁面其他守位篩選仍須以 DevTools 實測，不得由 chunk 字串腦補。
- `/rankings` 頁仍可能內嵌 RSC 資料，但正式 ingest 應走已確認的 JSON API；RSC 僅作改版診斷／交叉驗證，避免維護兩份 parser。

### 主站 www.cpbl.com.tw 全站導覽盤點（2026-07-04 實抽 nav）

robots.txt/sitemap.xml 被挑戰擋（307）；以下是 `/schedule` 頁導覽選單實抽的全站路由。
另有 `/sitenav`（官方網站導覽頁）可再展開子頁清單。

| 路由 | 內容 | 狀態 / 擴充提示 |
|---|---|---|
| `/schedule`、`/box` | 賽程、單場 box/逐打席 | ✅ `cpbl_site`、`cpbl_gamelog` |
| `/standings/season` | 當季戰績 | ✅ `cpbl_standings`。⚠️ **端點回傳錯誤資料**：POST `/standings/seasonaction` **忽略 `Year` 參數恆回當季**，爬蟲把請求年份直接蓋章寫入，已污染 `team_standings` 的 2025 共 12 列（見 `#154`）。⚠️ 此類缺陷**機械對帳看不出來**（它有爬、docstring 也宣告了） |
| `/standings/history` | **歷年戰績總表** | ✅ `cpbl_standings`（`cpbl-scrape-standings <year> --history`，`#154` 新增；該頁**遵守 `Year`**，是已完賽球季的正確來源，不像 `/standings/seasonaction`）。⚠️ 只接受 `cpbl_standings.HISTORY_SUPPORTED` 內的 `(year, kind_code)`（目前只有 `2025/A`）；該限制在**寫入路徑**（`_parse_history_table`）不在 CLI 參數，擋 CLI 擋不住其他呼叫端。⚠️ 該頁**沒有 `elim`／`streak`／`last10` 三欄**，一律寫 NULL（需求方裁定：錯值比缺值危險） |
| `/standings/special` | **官方特殊紀錄**（連勝、單月…） | ⬜ 我們的特殊戰績是自算（記憶 `special-records-feature`）；此頁可對帳 |
| `/stats/recordall` | 當季投打成績總表 | ✅ `cpbl_stats` |
| `/stats/yearaward` | 年度獎項 | ✅ `cpbl_awards` |
| `/stats/toplist` | **生涯累計 Top 榜** | ⬜ legends 爬蟲已覆蓋 7 榜 top10；全量在此頁 |
| `/stats/hr` | **全壘打大事紀**（逐轟紀錄） | ✅ `cpbl_home_runs`（低頻 audit ingest，`cpbl-scrape-home-runs`；不在每日 refresh 內） |
| `/stats/mvp` | **單場 MVP 名單** | ⬜ games.mvp_acnt 已有每場 MVP；此頁是彙總視角 |
| `/player`（index） | 現役選手總名單 | △ 名單由 teamscore 取得；此頁有分隊瀏覽 |
| `/player/trans` | 升降/異動 | ✅ `cpbl_transactions` |
| `/team/*`（person/apart/fighting/teamscore/index） | 選手頁系 | ✅ 多模組（見 §4） |
| `/field` | **球場介紹**（座位/外野距離/草皮） | ✅ `cpbl_field`（2026-07-04：24 座全入 venue_dim，含歷史/二軍場；`/field/cont?SId=` 內頁 label/desc 對；官網亞太主左中右填反已防呆） |
| `/teamhistory` | **球隊沿革**（隊史/更名） | ⬜ team_dim 硬編歷史；此頁可校驗 |
| `/sitenav` 文件區（棒球規則/規則補述/聯盟規章 PDF） | 官方規則文件 | ✅ 已建檔 `docs/reference/RULES_REFERENCE.md`（2026-07-04；含全文 txt 可 grep + 資料語意對照）。⚠️ 此列的 ✅ 是**一次性人工下載建檔**，無 ingest 模組、無排程，故在對帳中列為豁免（`EXEMPT_ROWS`） |
| `/news`、`/about/*`、`/contactus`、`/xmdoc` | 新聞/關於/文件 | 非數據，不爬 |

> 二軍無獨立專區：賽程/成績走同 endpoint 的 `kindCode=D`；季後/總冠軍賽同理（E/C）。

## 4c. UI 分頁/下拉 ↔ 參數值域對照（前端切換的資料面真相）

> 官網的「標籤分頁/下拉選單」分兩種：**(a) 換參數重打同一 endpoint**（多數）、
> **(b) 純前端切換**（資料已在同一包 JSON，Vue 換 tab 不發請求）。爬蟲只需窮舉 (a) 的
> 參數值域；(b) 一包全收。標「⚠️待實測」= 值域尚未在官網下拉逐一核對，勿腦補。

### 共用參數值域（跨端點，程式碼 + 入庫實資料佐證）

| 參數 | 值域 | 佐證 |
|---|---|---|
| `kindCode` / `KindCode` | `A` 一軍例行（1990–）/ `C` 總冠軍賽（1990–）/ `D` 二軍例行（2005–）/ `E` 季後挑戰賽（1998–） | games 表 13,411 列實資料；⚠️待實測：官網下拉是否還有明星賽等其他值 |
| `SeasonCode` | `0` 全季 / `1` 上半季 / `2` 下半季 | standings 頁「上/下半季」分頁即此參數 |
| `Position`（teamscore 分頁） | `01` 打擊 / `02` 投球 / `03` 守備 | `cpbl_stats` 三個 fetch |
| `position`（apart） | `01` 打者 / `02` 投手 | `cpbl_player_detail` |
| `defendStation`（getfighterscore） | `""` 打擊 vs 各隊 / `"投手"` 投球 vs 各隊（**中文字串**） | `cpbl_player_detail`（vs-team 僅本季 A、逐年，**不支援 9999**） |
| `year` | 西元年；`9999` = 生涯累計（apart / fighting 支援） | `run_scrape_legends`、`cpbl_fighting` |
| `ClubNo` | 6 隊 3 碼（`AAA` 味全…見 `CLUB_NOS`）；team_code = ClubNo+`011` | `cpbl_stats` / `team_dim` |
| trans `KindCode` | `01` 升一軍 / `02` 降二軍 | `cpbl_transactions.LEVEL_KINDS`；⚠️待實測：下拉另有交易/註銷等類別 |
| `Month` / `location` / `Keyword` | 空字串 = 全部（爬蟲一律傳空、一次全收） | 各模組 |

### 頁面 → 分頁/下拉行為對照

| 頁面 | UI 元件 | 型態 | 對應 |
|---|---|---|---|
| `/schedule` | 月曆/列表切換 | (b) 前端 | getgamedatas 一包回**整年**該賽別 |
| `/schedule` | 賽別/球場下拉 | (a) | `kindCode` / `location` |
| `/box` | 逐局/打序/投手 tabs | (b) 前端 | getlive 一包含 Scoreboard+LiveLog+Batting+PitchingJson |
| `/standings/season` | 上/下半季分頁 | (a) | `SeasonCode` 0/1/2（爬蟲三個都抓） |
| `/team/teamscore` | 打擊/投球/守備 tabs | (a) | `Position` 01/02/03 |
| `/team/apart` | 年度/賽別下拉 | (a) | `year`（含 9999 生涯）× `kindCode` |
| `/team/fighting` | 年度/賽別/對手/投手下拉 | (a) | **選項本身由 API 回**（getfightingoptsaction = 下拉資料源；score 只可帶 fightingTeamNo） |
| `/player/trans` | 年/月/隊/類別下拉 | (a) | Year/Month/ClubNo/KindCode（傳空=全部） |
| `/stats/recordall` | 打者/投手 tabs + 各欄排序 | (a)+(b) | recordallaction 回 HTML 片段；排序前端做 |
| stats.cpbl `/rankings` | 指標/守位/年份篩選 | (a) | leaderboards API `year/gameKind/playerType/defendStationCode/position`（⚠️組合待 DevTools 實測，見 §4b）；整包也內嵌 RSC 可直接解析 |

### 外部資料源（非官網，一次性/手動，不受台灣 IP / HiNet 挑戰限制）

| 模組 | 來源 | 內容 |
|---|---|---|
| `cpbl_managers` | zh.wikipedia API（球隊條目「歷屆總教練」表） | 歷任總教練任期戰績（rowspan 展開；僅部分球隊條目有）。**只收 2025 以前**（#476）：2026 起由 `head_managers.json`＋逐場比賽計算，見 AI_RUNBOOK §3〈總教練名單更新（#476）〉；2025 以前有誤的人由 `head_manager_corrections.json` 在讀取時整組替換（#494） |
| `cpbl_retired` | zh.wikipedia API（球隊條目「退休背號」段） | 各隊引退背號（wikitext 段落解析，格式跨隊變異） |
| `cpbl_wiki` | zh.wikipedia API（`{{Infobox CPBL player}}` 個人頁） | 教練所屬球隊紀錄/國際賽獎牌/舊聯盟獎項；birthdate+左右打投高信心比對；429 → maxlag+退避 |
| `cpbl_overseas` | twbsball `api.php`（query&prop=revisions 取 wikitext，**繞 Anubis 挑戰**） | 旅外經歷（各聯盟列表模板） |
| opendata | `ldkrsi/cpbl-opendata` CSV | 逐年成績回填（1990–2024，不再變動） |

詳見記憶 `wiki-data-sources`。

---

## 5. 改版排查 SOP（症狀 → 原因 → 修哪裡）

| 症狀 | 最可能原因 | 排查/修法 |
|---|---|---|
| `找不到 RequestVerificationToken`（**偶發**，重跑會過） | HiNet 挑戰頁未過（機率性） | 已由 `page_html(require=)` 自癒；連續失敗＝節流→**冷卻 15–20 分** |
| 同上（**冷卻後仍 100% 失敗**） | 官網改版：token 改名/搬家 | 手動 dump 頁面 HTML（`page_html` 存檔）→ 找新 token 樣式 → 改 §3 對應 regex |
| 頁面**完整**（title/nav 正常、50KB+）但 **inline A 型 token 消失、只剩 hidden-input** | **深度節流：CDN 供快取頁變體**（per-session inline token 不會在快取副本裡；其內嵌 hidden token 對本 session 無效，POST 仍被攔）| 2026-07-04 凌晨實測。**這不是改版**——判別法：深度冷卻（2h+）後 A 型 token 回來＝節流變體；仍只有 B 型＝真改版才改 code |
| `POST … TypeError: Failed to fetch` / 428 | fetch 被挑戰攔截 | 已由 `post()` 重載退避自癒；持續＝節流，冷卻 |
| `ERR_TOO_MANY_REDIRECTS` | 挑戰 cookie 壞掉 | 已由 `_goto()` 換 context 自癒 |
| getgamedatas 回 500 | 用錯 token 型態（B 代 A） | 檢查是否誤用 hidden-input token |
| `Success=false` 或空 GameDatas | 參數格式變（calendar/kindCode） | 開瀏覽器 DevTools 看官網自己怎麼發 |
| stats.cpbl `_summary_object` 抓不到 | RSC payload 結構變 | dump `__next_f` 串接結果，重找 `wobaPr` 錨點所在物件 |
| VPS 上全部 404 | 機房 IP 被擋（**非改版**） | 正常現象；只能本機爬（記憶 `data-sync-local-to-prod`） |
| `exit=127`（launchd 每日爬） | 本機 DB 容器沒開（OrbStack 未啟動） | 起 OrbStack + `docker compose up -d db` |

**dump 頁面快速指令**（診斷用，寫進 scratchpad 勿入 repo）：

```python
from cpbl.ingest._browser import session
html = session().page_html("/schedule")   # 需要時加 require=None 看原始挑戰頁
open("/tmp/dump.html", "w").write(html)
```

---

## 6. 與其他文件的分工

- 本檔：**官網結構事實**（endpoint/token/解析錨點/改版排查）。
- `docs/AI_RUNBOOK.md`：操作流程（跑哪個 CLI、同步生產、每日排程）。
- `CLAUDE.md`：準則紅線（為什麼）；爬蟲細節一律指向本檔。
- 各 `ingest/*.py` docstring：該模組的最小契約摘要（與本檔衝突時以實測為準並回修）。
