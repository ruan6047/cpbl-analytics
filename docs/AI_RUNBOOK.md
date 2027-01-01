# AI_RUNBOOK — cpbl-analytics 操作事實單一來源

> 給 AI/維護者的**操作手冊**：進來先讀這份，省去重新摸索。
> 分工：[`CLAUDE.md`](../CLAUDE.md) = 準則與紅線（為什麼）；本檔 = 怎麼做、跑什麼、有什麼坑（事實）。
> 兩者衝突時，以**現實 + 本檔**為準，並回頭修正過時的那份。最後核實：2026-06-22。

---

## 1. 一分鐘心智模型

- **雙軌 ML**：(1) **成績預測** [projection]：打擊 rate stat，離線 `cpbl-train`（Marcel vs LightGBM 時間切分回測）；**2026-07-14 已下架公開 `/projections` 瀏覽頁（移除前端路由與導覽），API（`/api/v1/projections/*`）、訓練／回測、資料表與 `/api/info` 指標保留為研究資產**；(2) **賽果預測** [outcome]：單場主隊勝率，API request 時即時 fit 使用者選的特徵子集（**不離線訓練**）。
- **資料雙來源**：歷史**逐年**彙總來自 `ldkrsi/cpbl-opendata`(MIT)；**逐場/逐打席/逐球**由官網爬蟲補足。計數型季彙總仍受逐年粒度限制。
- **部署形態**：獨立 repo、自己部署（§7.3），已上線 https://cpbl.ruan-ruan.com 。與主站 `PersonalWebsite` 同一台主機，**共用同一 PostgreSQL**（schema `cpbl`）與 Redis；主站的 nginx 轉送網域流量。

---

## 2. 環境與服務

### pytest 證據位置

每次 `pytest` 都會輸出 `pytest location` 三行：絕對 cwd、Git HEAD 短 SHA 與分支名。
預設模式使用 pytest 標頭；`-q` 會隱藏 pytest 的標頭，故改由 terminal reporter 輸出相同內容。
審閱測試證據時，以 cwd 與 SHA 判讀實際受測 worktree；**不可用收集數或子模組狀態
推斷測試位置**。非 Git 目錄時，HEAD 會顯示 `unavailable`，分支顯示 `detached`。

| 場景 | DB | API | Web |
|---|---|---|---|
| **本機** | docker compose `db`（PG 17，**port 5433**） | `uvicorn cpbl.api.main:app --port 4001` | `web/` Next.js `:3000`（**兩個** env：`API_URL` 給 SSR、`NEXT_PUBLIC_API_URL` 給瀏覽器；預設皆 `:4001`） |
| **生產**（VPS Vultr `root@45.76.100.29`） | 容器 `prod_pg`（與主站共用，schema `cpbl`） | 容器 `prod_cpbl_api`（內網 `http://cpbl-api:4001`） | 容器 `prod_cpbl_web` |

- 本機設定：`cp .env.example .env`；關鍵鍵 `DATABASE_URL`（本機預設 `postgresql://cpbl:cpbl@localhost:5433/cpbl`）。
- 生產部署：在本 repo 手動觸發〈Deploy〉（§7.3）。容器設定在 `ops/deploy/compose.yml`，帳密讀主站的 `.env`。

---

## 3. 資料流與「本機爬 → 同步生產」（重要）

**現況（#517）**：正式資料由 VPS／樹莓派寫入，Mac 只更新本機庫，不再同步正式站；唯一例外是季後 32 人名單。
本節與 §10 凡是寫 Mac 會備份、同步或寫入正式站的地方，都是停用前的行為。規則與原因見〈同步流程（本機 → 生產；Mac 已停用）〉。

<a id="architecture-reference"></a>

### 架構參考：已核版本、目標與現況差距（2026-10-25 文件整合）

本段是執行位置、資料流與直接依賴的主要架構落點；元件／目錄、現役與保留模型及主站介面仍引用 [`AGENTS.md`](../AGENTS.md)「核心定位與邊界」「專案結構」「賽果預測 — 現役模型與舊互動探索器」「子專案契約」，DB 技術與寫入安全沿 [`DATABASE_CONTRACT.md`](DATABASE_CONTRACT.md) §1 及其直接相關段落，不另建架構總綱或假稱 DB 契約已有下述發布新條文。

**來源與效力**：需求目標沿 [ROADMAP 的 2026-10-24／25 本次對話確認集合](ROADMAP.md#confirmed-direction-20261025)，本次沒有 Issue／新的 GitHub 裁定留言，文檔採納待本固定版本審核。以下技術摘要沿用 10/24 已存的指定來源讀碼、依賴盤點、全晚門檻／歷史保存核對及正式有限觀測，非 10/25 新查正式機。來源版本與程式定位一併保留，既有各卡裁定／已接受證據／#358 擱置不變；本段不授權取源、寫入、安裝、搬移、改排程或部署。

| 證據基準 | 可聲稱的範圍／限制 |
|---|---|
| 本機 CPBL `906ba269b53a6d74f948078564bcbec70ca5b6ba` | 以下 C／D 串接、讀端與資料依賴的讀碼基準，不代表正式運行逐行相同。本次隔離文件分支取得官方 main 仍為此版。 |
| 主站本機 HEAD `0ba058ece432f0fc1e7eef99da0b1c0a2a9e4e3b`、CPBL 子模組指標 [gitlink] `00a4f48825ae2f4c2c69ea060f12ddea9bba1b1d` | 主站設定與部署來源定位；主站 SHA 不是 CPBL SHA，也不是正式部署證明。 |
| 正式有限觀測：2026-10-24 台北 23:11–23:12，主站 `e08218a7`、CPBL gitlink／repo HEAD `ddc29a79` | 未核映像內原始碼雜湊與 repo HEAD 等同。當時篩到 API／web／worker／Redis／nginx running/healthy；6 項有界唯讀 SELECT 共 17 列，只證指定 metadata 可讀，不證全表完整或所有 PG 容器健康。 |

#### 已核版本的執行位置與資料流

```mermaid
flowchart LR
  M["Mac：launchd／每日與晚間入口"] --> WWW["www 瀏覽器取得"]
  WWW --> B["本機 DB 與計算"]
  OD["歷史 cpbl-opendata／backfill"] --> B
  O["Mac：有限公告 owner／stats HTTP"] --> B
  B --> S["有限或完整資料同步"] --> D["正式 PG"]
  W["正式 stats live worker"] --> R["Redis 快照"]
  D --> A["正式 API"]
  R --> A
  A --> V["web／公開讀端"]
  S -->|"依模式／訓練條件"| T["API 容器內模型訓練"]
```

圖是已盤點版本的責任映射，非唯一寫入順序；原一般表／局部原子群組不可讀成全庫同一交易。下方原操作段落與命令繼續保留適用政策，舊整庫 dump 圖不作為所有現行同步模式的描述。

| 執行位置／既有單元 | 直接來源定位與資料流 | 已知限制 |
|---|---|---|
| Mac 觸發、取源、本機 DB | `scripts/com.cpbl.scrape-daily.plist` → `scripts/scrape-daily.sh`；`ops/launchd/com.cpbl.postseason-evening.plist` → `scripts/postseason-evening.sh`，另有 weekly plist；www 經 `src/cpbl/ingest/_browser.py`。 | plist 存在不證今天已安裝／運行；本機取得與計算是已盤點的 Mac 依賴。 |
| Mac 有限公告 owner | `config/launchd/com.cpbl.lineup-announcements.plist`、`src/cpbl/ingest/run_live_game_worker.py` 額外保存／同步模式；stats HTTP JSON → E／C 公告 → 有限同步。 | 模式限制本機 DB／Redis，未證正式 worker 已開公告 owner；HTTP 取得不等於歷史保存已脫 Mac。 |
| 正式供應與賽中 worker | `ops/deploy/compose.yml`（#512 起，原在主站）的 API／web、`cpbl-live-worker`、模型持久卷，及主站的共享 PG／Redis；`run_live_game_worker.py` → `live_game_worker.py` 的 StatsLiveSource → Redis；API／web 依 DB／快取契約讀取。 | worker 健康不證本次來源成功；Redis 快照不等於正式 PA／季累計已更新，未核所有容器／整庫。 |
| 本機計算／同步與正式讀端 | `src/cpbl/ingest/run_refresh_recent.py`、`pa_build.py` → `scripts/refresh-cpbl-prod.sh` → 正式；`src/cpbl/api/routers/games.py`、`web/src/lib/live-game.ts` 消費 DB／published／映射及快照。 | 原始列存在、正式可讀及整鏈成功分開；本機版本不能冒稱正式 `ddc29a79` 映像逐行已驗。 |
| 模型與部署交界 | 同步腳本在 API 容器內訓練；本 repo 的〈Deploy〉換後端時會重建 API／worker（§7.3）。主站部署不動 CPBL 容器，只重建自己的 nginx。 | 不是已證獨立 trainer 服務；持久卷不會自動續跑被重建終止的程序。CPBL CI／merge、部署、資料同步是不同事實與授權。 |

**有限可行性觀測**：10/24 普通 VPS stats 單場 GET 得 403 後即停；www 首頁 200 不證完整資料取得或瀏覽器路徑可行，API／worker 未裝 Playwright／Chromium。來源網路／IP／CDN 與容量是兩軸，升規格不解前者；403 不證永久封鎖，200 不證全鏈成功。既有短容量樣本只見記憶體／swap 壓力及有限磁碟餘量，未量 Chromium／訓練峰值，不能證必須擴容或現資源必足。未新量容量或查 worker 來源成功日誌；HostConfig 的局部觀測也不能推論所有層都沒有資源隔離，現有安全暫停／續跑能力尚未證實。

#### 局部一致性、逐場發布與現行耦合

| 資料群／現行安排 | 必須成立的條件與精確界線 |
|---|---|
| PA 家族與逐球映射 | 來源修訂／build／PA／映射及 published build 相容；現有五表家族與目標場 PA 同步有局部原子契約。原始逐球可先存在，無精確映射不能假稱已配對；不是所有 raw tracking、所有場次及全部讀端同一交易。讀碼定位：`pa_build.py:1695–1704,1897–1918`、`refresh-cpbl-prod.sh:580–637,1006–1041`。 |
| 進階快照 | 父 run、三類資料與 state/current_run_id 共五表，先資料後指標指向 [pointer]、同交易保持外鍵與可見性；只限該來源 run 範圍。季別／排行榜 run 不能因單場 final 晉升為單場累計，未證所有進階資料有逐場快照。定位：`refresh-cpbl-prod.sh:541–577,1266–1268`。 |
| 正式比分／基本 box、季累計／戰績 | 場次、來源範圍、可靠完賽 [final] 與必要欄位齊備；0:0 不靠比分猜完賽，保留未完成不當終場或併累計。季累計需可信完賽集合及必要跨場基準，不能以 Redis 有比分代替官方累計已更新。一般表逐表提交，不是整場／全庫同交易。 |
| 衍生指標 | 同指標來源／時點相容；守備局數直接影響捕手 RA9，traits／RE24 等已有局部容錯，成功表可保留；不宣稱全部綁死、全部能單場增量或都須逐球重算。定位：`src/cpbl/models/sabr.py:810–872`、`run_refresh_recent.py:1120–1147,1185–1200`。 |
| 特徵／同步／訓練與成功標記 | 本機 C 在 `RUN_OUTCOME=1` 時將 features 建置放完整同步前，D 在同步後遠端訓練再到 freshness/prod-sync 與整鏈 sync_ok；light／sync_only 已可跳訓練。失敗可能阻同步或只截斷同步後標記，不能一概說資料未寫；成功亦不證每欄齊全。定位：`refresh-cpbl-prod.sh:1048–1088,1111–1175,1231–1241,1303–1395`。 |

**全晚門檻 [gate] 的原目的保留**：A 的全季取得＋games 整表同步＋舊 A 完賽讀端交互作用，可能把其他仍進行中場次的部分比分當完賽。因此原卡在不改共享判準／API／前端／同步範圍下接受先結束者延後，保留場交隔日；E／C 與 stats 不一律受此 gate，這也不證官網只能全晚發布。原來源：[#343 Q1](https://github.com/ruan6047/cpbl-analytics/issues/343#issuecomment-6361673244)、[保留分支](https://github.com/ruan6047/cpbl-analytics/issues/343#issuecomment-6362085657)；本機定位 `src/cpbl/ingest/postseason_evening.py:493–527,1341–1375,1707–1735,2114–2118`。本輪不接管 #365 或撤銷原接受取捨。

逐場已齊先提供是已確認目標：**場次／來源／時間 → 該群條件（正式賽果／季累計依可靠 final） → 必要計算與群組就緒 → 對外一致可讀**，不是唯一程式寫入順序，必要賽中快照不等 final。取得範圍、寫入範圍與讀端完賽判定須共同維持等價防污染保護，不能只刪 gate、換觸發或改成功標記；單場與跨場摘要對同場完賽事實／可用範圍一致，不要求全局同交易。無直接相依者先供，未齊短標「待更新」；有效相容前版可保留並標時點，但未證已有自動替代機制。官方修訂影響 mapping／指標時，須維持相依重算及局部發布契約，具體觸發方法仍待規劃。

#### 已確認的五項目標責任（尚未整體落地）

這是邏輯責任，不是現有五個服務、固定容器或新 writer 制度；與上表既有單元對照，不把目標當目前已接線。

| 責任 | 已確認目標與真正等待條件 |
|---|---|
| 取得／保存 | 辨別來源、場次、取得／實際發布時點及修訂，保存必要依據與原看點；官方名單後才指定對決。缺一來源只影響直接相依內容，不以舊資料冒稱最新；不新增任意遠端 crawler 權限。 |
| 計算 | 以相容輸入／時點／場次範圍計算，缺輸入只停直接相依結果；正式累計依可靠完賽。必要賽中／單場計算不一律等無賽日或 10:10，讀取需求不等於所有衍生逐球重算。 |
| 發布 | 該群必要資料、published 版本／映射與局部原子群組就緒後，確認對外實際可讀；未齊不拖無關有效成果，核心發布不等模型特徵或重訓。 |
| 賽中讀取 | API／web 從可用 DB／快取提供可信賽況與已支持分析，不等待整批取得／重算／模型；有效舊資料標時點／過期，無有效資料如實缺項，readiness 不證完整或全部新鮮。 |
| 輔助模型 | 例行重訓／回測與版本評估有需要時放休戰日，賽前必要特徵更新及有效相容模型推論獨立處理；連續有賽可沿用相容有效模型，不要求每個休戰日重訓。失效／不相容如實標未更新或暫不供預測，不拖核心資料；現有同步耦合仍待調整。 |

**橫向目標與未選方法**：賽前、賽中、賽後及 10:10 所需取得、計算、同步與發布都不依賴個人 Mac 開機、連網或人工維持，優先集中現有正式主機、必要時擴容，外部非個人取源為條件式備選。10:10 以晚發布、補漏、更正、相依重算與對帳為目標，現鏈仍有首度取得責任，不能現在停掉。部署重建與正在取得／計算／寫入的生命週期分開，維持 §7.3 原操作及授權。儲存／schema／queue、新服務、CLI／狀態平台、觸發時刻／計算頻率、CPU／RAM 配額與退讓方式未選定；必要核心修復／補校不一律低優先，同機分程序／容器不自動保證隔離，不以未證安全暫停／續跑推論能力不存在。

<a id="history-retention-target"></a>

#### 已確認的保存與歷史時間口徑（方法待規劃）

需求方 2026-10-25 確認：對外發布時保留當時內容及可還原必要依據，事後重算作補充、不取代原稿；已發布看點與必要依據隨該場歷史頁服務保留，不先定固定年限。包括正式打線前兩隊近況及確認名單後對決，可有多個時點版本，不指定版本數或每場全庫快照。

| 最低內容集合 | 保留或可可靠連回的內容 |
|---|---|
| 場次與分析範圍 | game 身分、賽別／類型、目標時點、截止場次及實際樣本，不混後續出賽。 |
| 實際發布成果 | 原看點／結構化重點、必要視覺資料、重點數值與當時缺項說明，不要求截整頁。 |
| 時間與來源版本 | 來源觀測、內容產生、實際發布時點與來源引用／版本；觀測不是官方公布時間。 |
| 必要輸入與方法 | 實際用到的輸入、統計範圍、方法／規則版本；不可變來源的引用實體仍可還原才可只連回，若會覆寫須保存必要值。只保存實際參與該看點的模型版本，不讓模型訓練成所有內容前置。 |
| 修訂與結果對照 | 原稿／依據與後續更正、重算及實際結果的關聯；不以事後資訊覆寫原判斷，也不把已知錯誤當最新事實。 |

被引用來源實體須隨必要依據可用，不能被短期 raw／中間物清理破壞還原；頁面暫隱或改版不等於底層可刪。這不等於全部 raw 永久保存、永不清理或零成本；未被引用且不影響還原／既有證據的中間物、重複取得與操作 log，保留期及清理條件仍待規劃。保存、公開展示與備份分責，不宣稱已具可還原備份。

**既有保存缺口仍在**：S09 看點快照已停，完賽讀端不支援歷史，不證所有歷史皆不存在；有限 E／C 公告投影、賽程歷程、PA build／manifest 與投手 box 修訂只證啟用後有限內容。上述正式 17 列僅含 E4 兩筆 START 公告片段、有限賽程、A285 一個 published build 及投打 facts 存在，不證原賽前保存、完整窗口或全部歷史時點可重建。raw 可覆寫、僅引用 ID 不一定可還原，Redis 48h 快取／覆寫鍵及 first/last seen 不等歷史封存；搬 host 或保留卷不會補回未存原判斷。按場次截止用目前修訂資料重算不等「當時已知版本」；缺原看點仍可做有依據回顧、短標限制，不事後補造原稿。

#### 以下既有操作的適用界線

本段目標未替代原只能本機取源、有限來源允許範圍、寫入安全、全晚門檻或 10:10 操作；以下命令未因本次文件整合改動。原 2026-06 網路結果保留當時效力，不當永久不可取代證明。§1 的舊即時訓練描述與 AGENTS 現役離線模型不同，§7.1 舊控制平面亦不作現行指示，模型與流程依 AGENTS／已安裝 wfx 及各卡正式來源；遇實質衝突先停受影響操作並回報，不從舊描述自行推權限。

**鐵則：`www.cpbl.com.tw` 爬蟲只能在本機跑，不能在 VPS 跑。** VPS 機房 IP 打 www
回 **404**（Cloudflare 擋資料中心 IP；2026-06-22 實測 `prod_cpbl_api` 內
`cpbl-scrape-games` 全 kind 404），住宅 IP 正常。`stats.cpbl.com.tw` 雖已實測可由 VPS
直連，但仍只能由通過 T4 查核、具 allowlist／request budget／kill switch 的隔離
observer／production worker 使用；不得把「stats 可連」擴張成任意 VPS crawler 權限。
詳見記憶 `data-sync-local-to-prod`。

### 官網反爬（Playwright；2026-06 起）

主站有 HiNet CDN JS 挑戰，純 httpx 回 428 → 爬蟲走 **Playwright**（`ingest/_browser.py`
單例 session：開頁過挑戰 + page context 內 fetch 發 AJAX）。依賴：
`uv sync --group scrape && uv run playwright install chromium`。

- 挑戰**機率性**觸發；`_browser.py` 內建重載退避自癒（`page_html(require=)`/`post()`/`_goto()`）。
- **失敗勿立刻重跑**：連續冷啟動會讓 HiNet 節流升級（token 時好時壞→fetch 全掛→重定向迴圈，
  2026-07-03 實測）。先冷卻 **15–20 分鐘**再單次重試。
- 端點/token/解析錨點/改版排查 → **[`CPBL_SITE_MAP.md`](CPBL_SITE_MAP.md)**（爬蟲事實單一來源）。

### VPS 隔離 live observer（OPS-LIVE-SHADOW1；**已退役，勿再啟動**）

暫時 observer 於 2026-07-30 00:00（Asia/Taipei）硬截止後 clean exit，service 已由
PersonalWebsite protected main `3bee24c` 自 `docker-compose.prod.yml` 移除，該卡 2026-08-03 結案。
截止時間釘在 versioned code，`src/cpbl/ingest/live_shadow_observer.py` 保留為 dormant 產物：
任何啟動都會在發出 network request 前 exit 0，**不能靠它蒐集新資料**，需要即時來源請走
下一節的 live worker。

evidence volume `cpbl_live_shadow_evidence` 與 network `cpbl_live_shadow_egress` **刻意保留在
主站 compose**（原始 raw gzip 與 manifest 已完成 T4 對帳，`LIVE-GAME-BACKEND1` 已據此結案）；
刪除 volume 是不可回復資料操作，須 ruan6047 明示，**嚴禁 `docker compose down -v`**。

### Live game worker（LIVE-GAME-BACKEND1；**已 production cutover，2026-07-30**）

live worker 只打 VPS 可直連的 `stats.cpbl.com.tw`，不走 VPS 回 404 的 www 主站。它是獨立
process：寫 Redis JSON cache，API 只讀 cache 並在 Redis 失效時退回既有 PostgreSQL；不違反
API 唯讀契約。

**生產現況**：`ops/deploy/compose.yml` 的 `cpbl-live-worker`（container `prod_cpbl_live_worker`、
`restart: unless-stopped`、主站的 backend network）以
`LIVE_GAME_WORKER_ENABLED=true` 常駐運行；2026-07-30 由 `LIVE-GAME-BACKEND1` 完成 cutover
（主站 merge `30d81b4f`、Deploy run `30544781295`、真實 live canary `2026-A-231`）。
**碼內預設仍是 `LIVE_GAME_WORKER_ENABLED=false`**——啟用只發生在生產 compose 的 env，
本機／CI 不會誤啟動。回滾路徑為 kill switch key `cpbl:live:kill` 或停掉該 service，兩者皆
經 T4 查核與 production compose 查核確認（下方指令為本機 compose 版本；生產端需在 VPS 以
主站 `REDIS_PASSWORD` 連 `prod_redis`，此處不放未實測的指令列）。

```bash
docker compose up -d --build redis live-worker      # 本機持續 shadow
docker compose run --rm live-worker cpbl-live-worker --once   # 單 cycle canary（compose 網路內的隔離 redis）
docker compose logs -f live-worker

# 即時 kill switch（1=停止抓取；DEL=恢復）
docker compose exec redis redis-cli SET cpbl:live:kill 1
docker compose exec redis redis-cli DEL cpbl:live:kill
```

> ⚠️ one-shot 不要用 `REDIS_URL=redis://localhost:6379/0` 在 host 直跑：compose 的 redis
> **沒有發布 host port**，host 的 6379 是主站 `personal_website_redis`——會把 `cpbl:live:*`
> 寫進別的專案的 Redis（T4 查核實測踩中）。一律走 `docker compose run` 進 compose 網路。

- polling base：live 12 秒、T-90m 內 60 秒、T-30h 內 10 分鐘、其餘 30 分鐘；正常值另加
  0.9–1.1 jitter，錯誤指數退避最多 5 分鐘，每 cycle 最多 8 場。
- `START` 依官方 raw status，不看比分；兩隊 lineup 可各自 partial。A-226～228 證實
  `Pitchers[]` 僅在 START 後出現且帶 box 統計，正式 probable starter 來源在 Design Gate
  定案前一律 fail closed，不得由 `RoleType=先發` 倒推。
  （適用範圍：本條指 **stats 單場 API 的 `Pitchers[]`／`RoleType`** 不得倒推先發；官網 www
  getgamedatas 的官方先發欄位 `HomePitcherAcnt`／`VisitingPitcherAcnt` 是另一來源，賽前送達見 §10
  〈先發查核時點〉，#292 S11。）
- final 後 TrackMan 可能延遲（2026-07-26 A-224／225 完賽當下仍 0），0 筆只標 pending。
- 觀測矩陣與 canary evidence：[`research/LIVE_GAME_BACKEND1_OBSERVATION.md`](research/LIVE_GAME_BACKEND1_OBSERVATION.md)。

### 有限先發打線公告保存（#238；預設關閉）

`cpbl-live-worker --persist-announcements` 在既有 stats 單場回應後，將 **2026 E/C** 的公告投影保存至 `cpbl.game_lineup_announcement_revisions`。它不增加資料請求、不補造歷史公告、不用完賽 box 倒填；一般 worker 不帶此旗標時保持原 Redis 更新行為。啟用前須完成 migration 074，並確認本機 DB／Redis 的單 writer 與資源窗口；不是在 production 開啟新的採集 writer。

```bash
# 必須在已授本機採集／DB／Redis窗口內；單 cycle 的公告寫入失敗會 exit 1。
uv run cpbl-live-worker --once --persist-announcements
```

**在 Mac 上不能再同步到正式站**：`LINEUP_ONLY=1 SKIP_SCRAPE=1 ./scripts/refresh-cpbl-prod.sh` 會回 78（#517，見〈同步流程〉），
所以這個工具在本機保存的公告只留在本機。下一段的有限同步是 Mac 停止寫入前的行為說明。

內容或官方狀態改變會追加版本片段；同片段重觀測只延長 `last_seen_at`，自然鍵衝突不能覆寫既有原證。有限同步沿既有 production 備份與 migration 入口，於單一交易以自然鍵追加並合併較晚的 `last_seen_at`；不爬取、不同步其他資料表、不重建特徵或訓練，也不宣告整條 freshness 更新成功。對同自然鍵不同原證會整筆回滾。

報告 GET 只讀已保存版本；表尚未部署、無正面賽前證據、公告撤回／不完整、來源時間不確定時保持「未核」。已開始後的資料不能倒填先發公告；九人名單與正式完整母體是不同證據。這個模式不會恢復原本未保存的歷史。

### 季後 32 人資格名單（#284 S03；手動、需授權）

官方 32 人名單由需求方整理成 PRD v2「輸入格式」（[`design/PLAYOFFS_PRD_V2.md`](design/PLAYOFFS_PRD_V2.md)「名單解析與不可變提交」）後，在本機以 `cpbl-roster` 提交；它是三表 `series_roster`／`series_roster_member`／`roster_annotation_revision`（migration 076）唯一的會員 writer。正式站不建提交端點。

```bash
# 寫本機共享 cpbl 前須另登記資源租用；真實名單提交前由需求方人工核對 preview 的 32 人身份與官方來源（P3）。
uv run cpbl-roster preview roster.txt                       # 唯讀；草稿／規則違反非零退出、不寫 DB
uv run cpbl-roster submit roster.txt --confirm-hash <preview 的 membership_hash>
uv run cpbl-roster annotate roster.txt                      # 只改戰術角色，另存新版；會員不動
uv run cpbl-roster show --year 2026 --series C --team ACN011
```

#316多重角色使用獨立`roles-v2` JSON package，舊文字單值輸入保留。核准表與manifest不覆寫；姓名／ID／官方守位須在已提交會員內唯一核對，兩隊各32列，會員／來源hash完全相同。package包含預期最新版/hash及逐角色來源；角色固定順序只供序列化，不分主次。正式寫入前另依資源與唯一writer窗口核准，不把本機預覽當正式資料已更新。

```bash
uv run cpbl-roster preview approved-roles-v2.json --format roles-v2 --json --out role-preview.json
uv run cpbl-roster annotate approved-roles-v2.json --format roles-v2 --confirm-approval-hash <核准表SHA-256>
# 回復前以prewrite完整快照核對兩隊基準，package的expected版/hash須反映目前最新。
uv run cpbl-roster annotate restore-input.json --format roles-v2 --confirm-approval-hash <核准表SHA-256> \
  --restore-version <roster_id1>:<prewrite版本1> --restore-version <roster_id2>:<prewrite版本2>
```

v2在同一交易鎖兩隊後追加；任一隊失敗全rollback，同內容重送unchanged。`show`同時回annotation_version／role_format_version／revision_hash與完整陣列。資料回復只能追加完整v1/v2版本，再走名單專用同步對帳，之後才退程式；不可刪歷史、關閉不可變守衛或down migration。v1 hash與會員／來源hash不變。API v2舊scalar固定null，所有本專案消費端使用角色陣列；外部scalar消費者不等同支援多重角色。

`cpbl.rosters.sync`含v2歷史時要求兩次明確`--scope YEAR:KIND:TEAM`；plan／apply／reconcile必須使用同一兩隊allowlist。scoped模式只准兩端既有名單追加revision，交易內再驗scope，不插入會員或名單頭；未知格式／缺角色欄拒絕。正式入口仍只有ROSTER_ONLY鏈，不能用模組直接對正式寫入。入口以`ROSTER_SCOPES=2026:C:AAA011,2026:C:ACN011`明示兩隊，搭配`ROSTER_ONLY=1 SKIP_SCRAPE=1 BACKUP_DIR=<獨立絕對路徑>`；此變數只在該模式使用，其他模式維持原行為。plan的schema預檢不過回69，在備份與寫入前停止，不由同步執行migration；apply內部事後對帳沿用同一allowlist。

- **不可變**：每 (year, series, team) 一份；三表 UPDATE／DELETE／TRUNCATE 由觸發器拒絕，sync_table 式 `ON CONFLICT DO UPDATE` 也會被擋；每份恰 32 人由延遲約束在提交時保證。同內容重送回原 `roster_id`、不重算提交時間；不同內容拒絕並列差異。錯匯⛔ 不 routine 修改：停止對外宣稱已核，交需求方例外裁定、另卡處理。
- **身分**：`@id=` 或同年同隊（team_roster／一軍出賽／已提交名單）範圍內唯一精確姓名才解析；⛔ 不模糊比對、⛔ 不創假 ID。外籍三態：`players.country` 缺＝身分未知，不猜成本土，摘要標「外籍資格檢查不完整」；已核洋將 > 3 拒絕。參賽隊只驗 team_dim 存在，系列參賽資格需人工確認（S02 契約未核定）。
- **資格≠可用**：名單與角色不代表先發、當場 28 人登錄或可用；`show` 的本季 A 出賽以 LEFT JOIN 取得，沒有就是「無」，不是 0。
- **生產同步**：只走獨立 insert-only 路徑 `cpbl.rosters.sync`（先唯讀比對：無變更不備份不寫、內容不同 exit 70 拒絕不重試；有待插入才備份＋單交易插入＋事後雜湊對帳）。⛔ 不進 sync_table 清單、⛔ 不掛每日鏈；schema 只隨部署窗口套用（同步本身不 migrate）。每次同步須另取需求方授權。生產入口只有 `ROSTER_ONLY=1 SKIP_SCRAPE=1 BACKUP_DIR=<非每日預設的獨立目錄，絕對路徑> scripts/refresh-cpbl-prod.sh`（#284 T2；mock 證據 `tests/test_roster_only_mode.py`），⛔ 不得改用其他方式對生產執行。這是同步腳本在 Mac 上唯一放行的模式（#517），不能和其他模式一起用。

**每日刷新現況（最後驗證 2026-07-19）**：本機 launchd 10:10 已成功完成爬取與 production 同步（`sync_ok=true`）。仍必須每天以 `refresh_status.py check --scheduled` 檢查；成功同步不等於資料語意正確——目前 `BUG-HELD-GAME-FRESHNESS1` 已證實未完成保留賽會污染 `last_game_date`，修復前不得僅以 freshness gate 判定資料正確。

### jobs 單次賽果特徵建置（#393）

既有每日入口的 `scripts/scrape-daily.sh --jobs-features` 在 Mac 控制操作前，直接執行
`python -m cpbl.features.run_build_features --jobs`。jobs 只委派原
`cpbl.features.outcome.materialize()`：由既有正式來源表重建一軍例行賽的全史賽果特徵
`cpbl.game_features`（原函式在交易內 TRUNCATE＋INSERT），不是季打擊 projection。
不執行 migrate、取源、Mac→VPS 同步、備份、重訓／走查回測、狀態檔或 ping。
無參數／`fast` 的 Mac 每日鏈、無 `--jobs` 的特徵 CLI 與手動訓練語義不變。

jobs 接線介面（#393 當時的約定；現在的部署見 §7.3，排程見 `ops/jobs/README.md`）：

- 命令：映像內 `python -m cpbl.features.run_build_features --jobs`；有原每日腳本的來源環境可用
  `bash scripts/scrape-daily.sh --jobs-features`，兩者是同一路徑。現有 API Dockerfile 不封裝
  `scripts/`；若使用 shell 命令，另提供與套件同版的唯讀腳本，不能退回 Mac 同步鏈。
- 設定：由受保護環境注入明確 `DATABASE_URL`；工作目錄不得有 `.env`，不接受程式先前載入的
  不同 DB 設定。沿 `cpbl.db.conn()`，不自行建庫、套 schema 或修權限。
- 前置：部署完成與本來源版本相容的 schema／特徵來源資料；DB 角色需既有來源表的 SELECT
  與 `game_features` 的 TRUNCATE／INSERT／UPDATE 權限。調度端須序列化同表 writer；本入口
  不取 Mac 共享鎖。正式執行仍依核定資源租用，不沿用其他操作窗口。
- 輸出：單行 JSON，scope 固定 `game_features`、stage、row_count、errors、ok；只有步驟及關池
  成功且 errors 空才 rc0，其餘 rc1。失敗可能發生於特徵交易提交後的關池，不宣稱整體回滾。
- 消費方：既有 `/api/v1/outcome/pregame` 與每日摘要沿 `load_outcome_rows()` 讀新特徵，
  使用 `ARTIFACT_DIR/outcome_simple.joblib` 在請求時推論；API 保持既有 serving／降級語義。
  特徵 job 不讀寫模型工件、不因工件缺席自動訓練；API 端仍需相容的受信任唯讀工件。
  特徵成功只代表該步完成，推論可讀／發布與正式切換仍須對部署版本留下端到端收據。

### 本機每日爬取（launchd 每日觸發，時刻見 `docs/SCHEDULE_TIMELINE.md`；手動為 fallback）

**Mac 不再同步正式站（#517）**：本節提到的 production 備份與同步，在 Mac 上會被拒絕，以下是停用前的行為；退出碼見本節末。
**本排程已停用（#393）**：登記表是 `expected_installed: false`，載回來會被 schedule-watchdog 報 `REGISTRY_CONFLICT`。下面的安裝指令只供回復。
要在本機更新資料，用 `SYNC_PROD=0`（見本節末的手動 fallback）。

launchd 在使用者登入態每日觸發 `scripts/scrape-daily.sh`（時刻以 `scripts/schedule-registry.json` 為準，說明見 `docs/SCHEDULE_TIMELINE.md` §1.1）；腳本先寫
`state=running`，本機爬成功後才備份並同步 production。每日鏈（非 `fast`）另會整季重算
球種推算（v1＋v2，一二軍；2026-09-23 起），失敗記為退出碼 69（其餘照跑、仍會同步）。**時段紅線**：勿改到深夜／凌晨，
官網挑戰深夜加嚴會硬封鎖新訪客（SITE_MAP §2）。OrbStack 與本機 DB 必須已啟動；否則
狀態會是 `failed_phase=scrape`、`exit=127`，不會嘗試 production sync。

安裝／重建排程：

```bash
ln -sf "$PWD/scripts/com.cpbl.scrape-daily.plist" ~/Library/LaunchAgents/com.cpbl.scrape-daily.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cpbl.scrape-daily.plist   # 啟用
launchctl kickstart -k gui/$(id -u)/com.cpbl.scrape-daily                             # 立即測跑
launchctl bootout gui/$(id -u)/com.cpbl.scrape-daily                                  # 停用
```

**AI 接手失敗的契約**（三個訊號源，由輕到重）：
1. `logs/last-status.json` — 最近一次手動或排程執行；含 `state`、`trigger`、
   `failed_phase=scrape|sync`、兩階段 exit code 與 log tail。`logs/last-launchd-status.json`
   只由 launchd 更新，不會被手動 fallback 覆蓋。
2. `logs/refresh-YYYYMMDD-HHMMSS.log` — 該次完整輸出（last-status.json 的 `log` 指向它）。
3. `SELECT * FROM cpbl.refresh_log WHERE ok=false ORDER BY refreshed_at DESC LIMIT 1` — app 層失敗（含 `note`、`detail.error`）。

Fail-fast：

```bash
python3 scripts/refresh_status.py check                 # 最近一次完整流程
python3 scripts/refresh_status.py check --scheduled     # 今日過了 --deadline（預設值見 refresh_status.py）仍無 launchd 觸發即失敗
docker compose exec -T db psql -U cpbl -d cpbl -c \
  "SELECT refreshed_at, ok, note, detail->>'error' AS error FROM cpbl.refresh_log ORDER BY refreshed_at DESC LIMIT 3"
```

檢查器 exit code：`0` 成功、`2` 排程未觸發／過期、`3` 爬取失敗、`4` 同步失敗、
`5` 狀態檔無效、`6` 尚在執行、`7` 執行超過 180 分鐘而視為死亡／停滯。手動與 launchd
共用 `/private/tmp/cpbl-analytics-refresh.lock` 互斥；已有執行時第二次啟動回 `75`，且不覆寫狀態檔。
`exit=127` = 本機 DB 容器沒開；token 抽不到 = 官網挑戰／改版（見
`cpbl_site._new_session`）。手動 fallback 用 `SYNC_PROD=0 scripts/scrape-daily.sh`
（預設 `trigger=manual`），只更新本機庫。Mac 不再同步正式站（#517），不帶 `SYNC_PROD=0` 時：
- 略過日（`skip`）不呼叫同步，照常結束。爬取失敗（69 以外的非零）也不呼叫，回爬取自己的退出碼。
- 有呼叫同步的那次會被拒絕，狀態檔 `sync_exit_code` 記 78。前面都成功時整體回 78；爬取部分失敗（69）時整體仍回 69。

同步的 78 不用重試，爬得完不完整看爬取的退出碼；**不可因為 78 再次冷啟動 crawler**。

### 聯盟收官（#391）：總冠軍確定後自動切到球季結束

- **判定只有一處**：`src/cpbl/season_close.py`（唯讀；`uv run python -m cpbl.season_close` 印兩軍狀態、`… closed-leagues` 印一行）。
  一軍＝`postseason_contract` 的台灣大賽 `series_status=decided`（§63／§60；2027 起規則 `sourced_assumed`，R1 甲）；
  二軍＝二軍總冠軍賽 F 完賽列先達 3 勝、無和局（有和局＝`undecided_tie` 不切，等人判斷）；判不出來一律不切（繼續爬）。
  決勝後仍未完賽的列（如 2026/C/7）＝`not_needed`：首頁／月曆／季後頁／單場頁與今日賽程檔都不當成待打或待更新。
- **球季**＝該軍已有完賽例行賽的最大年份（不是今天的年份）⇒ 跨年不會自動解除；收官維持到新球季第一場例行賽完賽，或需求方先執行〈開季切回（#392）〉。
- **排程**：每日鏈 `decide` 印 `CLOSED_LEAGUES=` → `DAILY_CLOSED_LEAGUES` 讓 `cpbl-refresh-recent` 略過該軍爬蟲（`--plan` 會列出略過／照跑清單）；
  兩軍皆收官時日型不探測 stats、不套「上次 J1 未成功 → 乙型重試」，依未同步寫入走 `sync_only`／`skip`（`skip` 日狀態照寫成功、照 ping）。
  週跑（box 深抓、全季逐球）略過已收官的 kind。晚間鏈：同步成功後重算收官（`league_closed`，只對同一晚）→ 同晚後續喚醒 quiet；
  二軍 F 夜抓見 §10。補缺 gamelog、季後 E／C 明細補齊、總冠軍成員重建、衍生、同步、備份**照跑**（R3）。
- **休賽期人工指示更新**：`SYNC_PROD=0 DAILY_FORCE_FULL=1 scripts/scrape-daily.sh`（不判日型、不帶收官；只更新本機庫，見〈本機每日爬取〉）；週跑／其他唯讀判定可用 `CPBL_SEASON_CLOSE=open` 暫時視為未收官。

### 新球季冠軍自動補列（#469）

- **做什麼**：一軍收官判定 `status=decided`（看 status 不看 closed；#392 切回與 `CPBL_SEASON_CLOSE=open` 不影響）且 `cpbl.championships` 缺該年 ⇒ 補一列：
  冠軍＝收官判定、亞軍＝決勝場另一隊、franchise＝`franchise_of(冠軍)`、來源＝官方封王戰 box（`/box?year=Y&KindCode=C&gameSno=N`），直接 `verified`（需求方裁定 R1）。
  奪冠總教練＝站方總教練名單（`head_managers.json`，見下方〈總教練名單更新（#476）〉）中**封王那場比賽日期**的在任者；查無 ⇒ 不寫、隔天重試，名單讀不到 ⇒ 報錯且整筆不寫。
  （#476 起取代原裁定 R2 的 `cpbl.coaches` 快照；2026 那列是舊程式寫的，`note` 仍是 `MANAGER_NOTE`，下方回復程序靠它辨識。）
  寫入一律 `ON CONFLICT (year) DO NOTHING`：⛔ 不覆蓋、不刪既有列；既有列冠軍與判定不符只記 warning（`present_conflict`）。實作：`src/cpbl/ingest/championships.py`。
- **寫入者（新增）**：正式站 VPS 主機 timer `cpbl469-champion-autofill.timer`（每日 12:10 Asia/Taipei，`Persistent=true`）→
  `cpbl469-champion-autofill.service` → `docker exec prod_cpbl_api cpbl-champion-autofill`（unit 檔版本化在 `ops/vps/`）。
  首次安裝的首次執行由 WP3 執行者經 SSH 直接 `docker exec` 同一入口（下方步驟 4），之後由 timer 執行。
  入口 ⛔ **不呼叫 `migrate()`**；有寫入（`action=inserted`，或冠軍列已在、只補上總教練的 `manager=inserted`）才重建 `championship_members`，補列與重建在**同一筆交易**（重建失敗就一起回滾、隔天重試）；結果印一行 JSON 進 journal；任何錯誤退出碼 1。
  程式隨 CPBL 部署（§7.3）送到，timer 裝一次即可、不分年份；**不屬 #393 lane**（不動 `/var/lib/cpbl393-*`、`cpbl393-*` timer），
  也不登記在 `scripts/schedule-registry.json`（該表只描述 Mac launchd，由 `scripts/schedule_watch.py` 以 plist 對帳，表達不了 VPS systemd）。
  另：`cpbl-refresh-recent` 內呼叫的 `build_championships()` 同樣先補列，補列失敗不連坐成員重建（回傳 `autofill.action="error"`）。
- **⛔ `cpbl-build-championships` 不得用在正式庫**：它會先呼叫 `migrate()`；正式庫沒有 `cpbl.schema_migrations`，`migrate()` 會把全部 migration 重跑
  （含 052／054 的 `ON CONFLICT (year) DO UPDATE` 把 1990–2025 的 `source_url`／`verified_at` 改回種子值，以及 037／038 大表主鍵重建）。正式庫一律用 `cpbl-champion-autofill`。
- **站上可見**：`/api/v1/records/championships` 的 `coverage.through_year`＝最新 decided 一軍球季（未 decided ⇒ 前一年，下限 2025）；已確定冠軍卻缺列 ⇒ `complete=false`、`missing_years` 列出、累計排行不回傳。
  收官判定讀不到 ⇒ `complete=false`＋`reason="closure_unavailable"`。`coverage.managers_missing_years`＝有冠軍列卻缺已驗證總教練的年份（只揭露）。
- **時效**：決勝場入正式庫、收官判定 decided 後，下一次 timer（≤24 小時）即補；失敗隔天重試（例如撞上部署重建容器）；API／前端快取最多約 30 分鐘後全站可見。
  沒有告警通道：失敗只留在 `journalctl -u cpbl469-champion-autofill.service`，站上只有 `/records` 會 fail-closed。
- **安裝與首次執行**：照下一小節〈首次安裝與回復程序〉由授權的 WP3 執行者逐步做、每步讀輸出判斷；⛔ 不跳步、⛔ 停下後不續做。
- **殺開關**：`systemctl disable --now cpbl469-champion-autofill.timer`（主要；只擋後續觸發，⛔ 不會停掉已在跑的那一次——要停就照回復 R1）；備用 `CPBL_CHAMPION_AUTOFILL=off`（入口不讀判定、不寫；要在 `ops/deploy/compose.yml` 的 `cpbl-api` 加上這個變數並部署）。
- **回復**：照下一小節 R1–R3。只刪「本次寫入」的列：以首次執行 JSON 的 `verified_at`（總教練再加 `note`）辨識，⛔ 不以年份當刪除條件；⛔ 不用 `cpbl-build-championships` 重建成員（理由見上）。程式回復＝照 §7.3 退回上一版（需求方授權）。
- **已知限制**：名單沒在封王後下一次 12:10 補列**之前**更新並部署，就會寫進前任，之後只能人工改正式庫；Mac 的整條同步已停用（#517，救援變數也不放行）；日後若恢復，它會以 `mirror_table` 覆蓋 `championship_members`，本機庫缺該年冠軍時會蓋掉正式站成員。

#### 首次安裝與回復程序（#469 WP3；需求方授權後由 WP3 執行者經 SSH 逐步執行）

**執行形式**（規劃修訂 r3 §2；需求方裁定 Q1 甲）：授權的 WP3 執行者經 SSH 以 root 到 VPS，**一次送一條指令、讀完輸出、對照該步的「通過」**。
「通過」列出的輸出**全部出現**才算通過；其他一律是「停」——指令非零、沒有輸出、輸出缺一項或與期望不符，都是停（F1）。

- **任何一步停下＝本次 WP3 結束**：照該步的「停止後」處理、回報 PM。⛔ 不續做、⛔ 不跳步、⛔ 不在同一個備份目錄接著做；下一次一律從步驟 1 用新目錄重來。
- ⛔ VPS 上不留通過標記、嘗試計數或逐次紀錄檔，也不用它們判斷進度；歸屬與能不能重試只看 DB 實況（步驟 5 的讀回）。VPS 上只留備份目錄（三個 COPY 檔）。
- 步驟紀錄＝執行者的全程呼叫紀錄（JSONL）。步驟 1 的 `count`／`history`／`members` 行、三個 sha256 與步驟時刻要寫進**本機交付報告**（離開主機）；回復時以交付報告的值為準。
- 執行者的 SSH 寫入被工具守門擋下 ⇒ 停在該步、回報 PM（由需求方決定親口授權或改由需求方執行，執行者照樣讀輸出判斷）。
- 全程不改 `/var/lib/cpbl393-*`、不動 #393 timer、不改 `.env`、不重建容器；不與 #470／#471 的正式寫入同窗；避開 VPS 11:10、週一 13:10、主站與 CPBL 部署，裝好後避開本 timer 的 12:10。
- 次數上限（#480 規劃 r3 §5；需求方裁定 Q7）：SSH 18（前進 ≤11、含回復 ≤17）、DB 連線 11（前進 ≤7、含回復 ≤9）、正式站公開 GET 20。
  計法：步驟 4 含重送最多 2 次；步驟 4 的「停寫確認＋讀回」全程最多 2 次（含停寫確認不過時的再送、`migrate` 路徑取 `va`）；R1、R2 各分成兩條指令；R1a 的 `docker top` 重查計 1 次診斷。
  步驟 6 啟用 timer 時若 `Persistent=true` 另補觸發一次入口（不經 SSH），計入後 DB 前進 8、含回復 10，仍 ≤11。
- **核對與改變狀態分開送**：一條指令裡的關鍵指令以 `&&` 串接（有結尾標記的就印標記，例如 `R1A-STOPPED`），任一失敗整條非零、不印標記、後面不執行；
  只有退出碼本身就是判讀對象時才用 `;`，並把它印出來（步驟 4 的 `exec-rc=`、步驟 5b 的 `start-rc=`、R1a 與停寫確認的 `docker-top-rc=`），⛔ 不讓後面的成功蓋掉前面的失敗；
  需要執行者判讀的核對（sha256、列數、程序清單）與它把關的寫入（安裝、刪除 unit、回復交易）是兩條指令，**判讀通過才送下一條**。

**SQL 區塊怎麼送**：下方每個 ```` ```sql ```` 區塊由執行者**逐字**存成本機檔，只把 `<ts>` 換成步驟 1 的時間戳，經 SSH 的 stdin 交給 VPS 上的 psql：
`ssh <vps> '<該步 VPS 指令>' < <本機 SQL 檔>`。區塊只用純 SQL、psql 的 `:'變數'`（由 `-v` 傳入）與 `\copy`（psql 在 `prod_pg` 容器內，所以 `\copy` 的路徑是容器內 `/tmp`）。
`tests/test_champion_autofill_runbook_sql.py` 在 CI 的 PostgreSQL 上**逐字執行這些區塊**（`BEGIN`／`COMMIT` 換成 savepoint、外層交易最後回滾）：改區塊時那支測試要跟著過。
第一行是 `# runbook:<名>` 的 bash 區塊（該行只供測試定位，送出時不含）由 `tests/test_champion_autofill_runbook_shell.py` 以替身指令實跑：關鍵指令失敗時整條非零且不印結尾標記，核對指令與它把關的寫入不在同一條。
下文 `PSQL` 指這條連線（U3：容器名與 `.env` 變數名若不對，步驟 1 就會停）：

```bash
( cd /opt/personal-website && set -a && . ./.env && set +a && exec docker exec -i prod_pg psql -X -q -At -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" <該步的 -v 參數> )
```

**故障模型**（規劃修訂 r3 §3；審核以此為終點）。要防的狀態與處理它的步驟：

| 代號 | 狀態 | 處理它的步驟 |
|---|---|---|
| F1 | 檢查指令非零、沒輸出、輸出與期望不符 | 全部步驟：只認「通過」列出的正面輸出，其他一律停 |
| F2 | 首次執行結果不明（沒有 `exec-rc=`、沒拿到或拿到不只一行 JSON、JSON 無法解析、退出碼與 JSON 不一致、SSH 斷線或逾時） | 步驟 4「結果不明」：⛔ 不直接重試，先停寫確認＋讀回，照讀回歸屬規則 |
| F3 | 首次執行明確失敗（`exec-rc` 非零，且恰一行 JSON `action=error`，同時成立） | 步驟 4「明確失敗」：停寫確認＋讀回確認 2026 兩表都沒有才重試 1 次；重試後不是「通過」⇒ 停、回報（不回復） |
| F4 | 讀回與種子不符、1990–2025 兩表有變、1990–2025 某年成員變成 0 | 步驟 5：不啟用 timer，進回復 R1→R2→R3 |
| F5 | 步驟 5b unit 試跑不通過；啟用 timer 後狀態不符 | 步驟 5b、步驟 6：不啟用（或停用）timer，進回復 R1 |
| F6 | 回復時寫入可能仍在跑 | R1a：停用與停止都成功（`R1A-STOPPED`）、兩者 inactive、容器內沒有入口程序，判定通過才送 R1b 與 R2 |
| F7 | 回復時備份不完整或被改 | R2a：三檔 sha256 逐一等於交付報告值（恰三項）且列數相符，判定通過才另送 R2b 交易；刪除、TRUNCATE、COPY、列數核對同一筆交易 |

**明確不防**（需求方裁定 Q1 甲接受為殘餘風險）：N1 中斷後在同一備份目錄續做（不支援；首次執行其實已提交時，新目錄的備份含 2026 ⇒ 步驟 1 停，回復一律用「不含 2026 的那份」最早備份，由執行者回報、PM 確認目錄後再做）；
N2 主機備份檔與本機交付報告的 sha256 同時被改；N3 窗口內有未知的第二個寫入者（步驟 5 的差異會停下，但不追查是誰）；N4 PostgreSQL／systemd／Docker 的行為與文件不符；N5 執行者誤讀輸出（不做機械防護，以呼叫紀錄留痕、PM 事後對照）。

**歸屬**（取代逐次紀錄檔）：步驟 1 的備份必須不含 2026 列；之後正式庫出現的 2026 冠軍與總教練列只可能是本入口寫的。回復時的刪除條件＝`year = 2026`、`verified_at`＝步驟 4 JSON 的值（總教練再加 `note`＝入口常數），且該值晚於步驟 1 時刻。
步驟 4 通過時的 JSON 取自本步指令自己的輸出；F2／`migrate` 路徑依步驟 4 的讀回歸屬規則取值。

##### 步驟

0. **事前**（本機，不連 VPS）：記下 PR 合併後 main 的 SHA；算兩個 unit 檔的 sha256 寫進交付報告（`pipefail`：`git show` 失敗時整條非零，不會把空內容的雜湊當成結果）：
   ```bash
   # runbook:step0
   set -o pipefail && git show <SHA>:ops/vps/cpbl469-champion-autofill.service | shasum -a 256 && git show <SHA>:ops/vps/cpbl469-champion-autofill.timer | shasum -a 256
   ```
   **通過**：退出 0；恰兩行 `<64 位十六進位>  -`，兩個值不同，且都不是空內容的 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。**停止後**：回報（尚未連 VPS）。
   把下方 `wp3-1`、`wp3-5`、`wp3-r2` 三個 SQL 區塊逐字存成本機檔。

1. **備份**（DB 連線 1）。先決定 `<ts>`（例如 `20261201-1215`），`wp3-1` 區塊的 `<ts>` 換成同一個值。VPS 指令（stdin＝`wp3-1`）：
   ```bash
   docker exec prod_pg mkdir -m 700 /tmp/cpbl469-wp3-<ts> && PSQL && mkdir -m 700 /root/cpbl469-wp3-<ts> && docker cp prod_pg:/tmp/cpbl469-wp3-<ts>/. /root/cpbl469-wp3-<ts>/ && cd /root/cpbl469-wp3-<ts> && ls && wc -l championships.copy championship_managers.copy championship_members.copy && sha256sum championships.copy championship_managers.copy championship_members.copy
   ```
   ```sql
   -- runbook:wp3-1 備份三表（一條連線、同一快照、唯讀）
   BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
   \copy (SELECT * FROM cpbl.championships ORDER BY year) TO '/tmp/cpbl469-wp3-<ts>/championships.copy'
   \copy (SELECT * FROM cpbl.championship_managers ORDER BY year) TO '/tmp/cpbl469-wp3-<ts>/championship_managers.copy'
   \copy (SELECT * FROM cpbl.championship_members ORDER BY player_id, year) TO '/tmp/cpbl469-wp3-<ts>/championship_members.copy'
   SELECT concat_ws('|', 'count', 'championships', count(*)) FROM cpbl.championships;
   SELECT concat_ws('|', 'count', 'championship_managers', count(*)) FROM cpbl.championship_managers;
   SELECT concat_ws('|', 'count', 'championship_members', count(*)) FROM cpbl.championship_members;
   SELECT concat_ws('|', 'rows2026', (SELECT count(*) FROM cpbl.championships WHERE year = 2026), (SELECT count(*) FROM cpbl.championship_managers WHERE year = 2026));
   SELECT concat_ws('|', 'history', 'championships', count(*), md5(string_agg(t::text, E'\n' ORDER BY t.year))) FROM cpbl.championships t WHERE t.year <= 2025;
   SELECT concat_ws('|', 'history', 'championship_managers', count(*), md5(string_agg(t::text, E'\n' ORDER BY t.year))) FROM cpbl.championship_managers t WHERE t.year <= 2025;
   SELECT concat_ws('|', 'members', year, count(*)) FROM cpbl.championship_members GROUP BY year ORDER BY year;
   COMMIT;
   ```
   **通過**：兩個 `mkdir` 都成功（目錄已存在就會失敗 ⇒ 停，換新的 `<ts>`）；`count|championships|N`、`count|championship_managers|N`、`count|championship_members|N` 三行，
   且 `wc -l` 的三個行數逐一等於對應的 N；`rows2026|0|0`；`history|championships|…`、`history|championship_managers|…` 兩行；`members|<年>|<數>` 各年；`sha256sum` 三行。
   **之後**：把上列各行、三個 sha256、步驟時刻寫進交付報告。**停止後**：不寫任何東西，回報（`rows2026` 不是 `0|0` ⇒ 見 N1）。

2. **入口存在**（新映像已部署）：
   ```bash
   docker exec prod_cpbl_api sh -c 'command -v cpbl-champion-autofill'
   ```
   **通過**：印出一個以 `/` 開頭、以 `/cpbl-champion-autofill` 結尾的路徑。**停止後**：回 WP2（新映像沒上），不往下。

3. **裝 unit 檔，不啟用 timer**：兩條指令，3a 核對、3b 安裝，**3a 判定通過才送 3b**。兩個 sha256＝步驟 0 的值。主機上的舊原始碼目錄已沒有人更新，不可用；先從審過的 commit 送檔：`git archive <SHA> ops/vps | ssh <vps> 'mkdir -m 700 /root/cpbl469-units && tar -x -C /root/cpbl469-units'`。
   3a 核對（不改任何東西）：
   ```bash
   # runbook:step3a
   cd /root/cpbl469-units/ops/vps && ls -l cpbl469-champion-autofill.service cpbl469-champion-autofill.timer && printf '%s  %s\n' <service 的 sha256> cpbl469-champion-autofill.service <timer 的 sha256> cpbl469-champion-autofill.timer | sha256sum -c - && echo STEP3A-CHECKED
   ```
   **通過**：退出 0；`ls` 列出兩個檔；恰兩行 `cpbl469-champion-autofill.service: OK`、`cpbl469-champion-autofill.timer: OK`；最後一行 `STEP3A-CHECKED`。
   **停止後**：沒裝任何檔。目錄或檔不在 ⇒ 回報 PM；sha256 不符或 `OK` 不是恰兩行 ⇒ 回報。
   3b 安裝（只在 3a 通過後送）：
   ```bash
   # runbook:step3b
   cd /root/cpbl469-units/ops/vps && install -m 0644 cpbl469-champion-autofill.service cpbl469-champion-autofill.timer /etc/systemd/system/ && systemctl daemon-reload && systemctl show -p Id -p LoadState -p UnitFileState cpbl469-champion-autofill.service cpbl469-champion-autofill.timer && echo STEP3B-INSTALLED
   ```
   **通過**：退出 0；service 區段 `LoadState=loaded`；timer 區段 `LoadState=loaded` 且 `UnitFileState=disabled`；最後一行 `STEP3B-INSTALLED`。
   **停止後**：照 R1（R1a→R1b）移除 unit（沒有寫入，不做 R2、R3），回報。

4. **首次執行**（DB 連線 1；經 SSH 直接 `docker exec` 入口，不經 unit）：
   ```bash
   /usr/bin/docker exec prod_cpbl_api cpbl-champion-autofill; echo "exec-rc=$?"
   ```
   「這一次」＝本條指令自己的輸出：入口的 JSON（stdout）與記錄行（stderr）只經這次 `docker exec` 回到本條 SSH 指令，timer 或先前嘗試的輸出不會出現在這裡。
   本步不用 `systemctl start`、不讀 journal、不比時間、不數行；沒有 systemd 逾時，卡住屬「結果不明」（SSH 逾時或斷線）。
   已知限制：本條指令沒有執行期限；入口卡住而 SSH 仍連著時，只能等外部中止或斷線，之後才以「結果不明」處理。
   依據：入口輸出形狀＝#469 結案唯讀 SSH 輸出 `closeout-journal.txt`（SHA256 `7761d76b2123c894853d3fecf45184955df5c45bcea276bdfd35f0553508098c`）第 3 行（記錄行）、第 4 行（`inserted` JSON）、第 8 行（`present` JSON）的內容部分；
   `docker exec` 經 SSH（無 TTY）轉回容器內 stdout／stderr 並傳回退出碼＝#480 WP0 T1（2026-12-02 唯讀實測：`probe-stdout`、`probe-stderr` 兩行都回來，`exec-rc=3`）；
   停寫確認的 `docker top prod_cpbl_api -eo pid,args` 形狀＝#480 WP0 T2 補跑（2026-12-02 以本指令原文唯讀實測：`docker-top-rc=0`、表頭含 `PID`、2 列程序、無入口程序）；先前那次 T2 多了 `lstart` 欄（`-eo pid,lstart,args`），不作為本依據。
   「JSON 行」＝以 `{` 開頭的行；「恰一行 JSON 且能解析」＝JSON 行恰好一行，且整行能解析成一個 JSON 物件。判定**由上往下，取第一個符合的**：
   1. **有 `migrate` 字樣**（輸出任一行）：與前提不符。照 R1（R1a→R1b）停寫並移除 unit，之後 R2→R3。
      R2 的 `va`：本次輸出同時「`exec-rc=0`、恰一行 JSON 且能解析、下方「通過」的六個鍵值都相符、`verified_at` 存在且以 `+00:00` 結尾」⇒ 用該值；
      否則在 R1a 通過後做「停寫確認＋讀回」，照讀回歸屬規則：「未提交」⇒ `va`＝`1970-01-01T00:00:00+00:00`（R2 只還原成員）；「用該值」⇒ 用該值；「停」⇒ 做完 R1 就停、回報（⛔ 不做 R2）。
      R2b 的列數護欄擋下（例如極短窗內的晚提交）⇒ 整筆已回滾，停、回報。
   2. **通過**（全部成立）：`exec-rc=0`；恰一行 JSON 且能解析；其中 `"action": "inserted"`、`"manager": "inserted"`、`"members": "rebuilt"`、`"year": 2026`、`"champion_team_code": "AAA011"`、`"runner_up_team_code": "ACN011"`；
      `"verified_at"` 存在且以 `+00:00` 結尾。**之後**：把 `verified_at` 的原值寫進交付報告（步驟 5 與 R2 的 `va`）。
   3. **明確失敗**（F3；三項同時成立）：`exec-rc` 非零；恰一行 JSON 且能解析；`"action": "error"`。
      ⇒ 停寫確認＋讀回（`va`＝`1970-01-01T00:00:00+00:00`）：「未提交」（兩表都沒有 2026）⇒ 可**重送本步一次**；有任一列 ⇒ 停、回報。
      重送後只要不是「通過」（不論落 F3、F2、其他動作或有 `migrate` 字樣）⇒ 停、回報：⛔ 不走「用該值」往下、⛔ 不回復（是否回復由 PM 交需求方決定）。
   4. **其他動作**（三項同時成立）：`exec-rc=0`；恰一行 JSON 且能解析；`action` 是 `present`／`present_conflict`／`no_decisive_game`／`not_decided`／`disabled`。⇒ 停、回報（⛔ 不回復）。
   5. **結果不明**（F2）＝以上都不是的任何情況，例如：沒有 `exec-rc=` 行（SSH 斷線、逾時）、沒有 JSON 或 JSON 不只一行、JSON 無法解析、`exec-rc` 非零但 JSON 不是 `error`、JSON 是 `error` 但 `exec-rc=0`。
      ⇒ ⛔ 不直接重試；停寫確認＋讀回（`va` 同上），照讀回歸屬規則：「未提交」⇒ 可重送本步一次；「用該值」⇒ 以它當 `va` 照步驟 5 再讀回判定（通過則往下、不通過則 F4 回復）；「停」⇒ 停、回報（⛔ 不回復）。

   **重送**：全程最多一次。首次落 F3 而重送：照上方第 3 類，重送後不是「通過」就停、回報。
   首次落 F2 而重送：重送的輸出照同一組五類判定；再落 F3 ⇒ 停、回報；再落 F2 ⇒ 停寫確認＋讀回，只有「用該值」照上往下，「未提交」或「停」⇒ 停、回報（⛔ 不再重送）。

   **停寫確認＋讀回**（一條 SSH；DB 連線 1）：VPS 指令＝`docker top prod_cpbl_api -eo pid,args; echo "docker-top-rc=$?"; PSQL`，`PSQL` 參數 `-v va=1970-01-01T00:00:00+00:00`，stdin＝`wp3-5`。
   讀回是唯讀、不是被把關的寫入，所以可與核對同一條（上方「核對與改變狀態分開送」管的是核對＋寫入）。
   **讀回歸屬規則**（由上往下，取第一個符合的）：
   - **停寫確認不過**（停寫確認通過＝與 R1a 相同的二擇一：`docker-top-rc=0`、表頭 `PID`、至少一列、沒有任何一列含 `cpbl-champion-autofill`；或 `docker-top-rc=` 非零且錯誤是 No such container）
     ⇒ 本次讀回作廢；可在次數內再送一次；仍不過 ⇒ 停、回報。讀回本身失敗（`PSQL` 報錯或沒有輸出）⇒ 停、回報。
   - 沒有 `champion|2026|…`、也沒有 `manager|2026|…` ⇒ **「未提交」**。
   - 有 `champion|2026|…`；沒有 `manager|2026|…`，或兩行 `verified_at|…` 的值相同；且 `verified_at|championships|…` 的值晚於步驟 1 時刻 ⇒ **「用該值」**（＝冠軍列的 `verified_at`）。
     只有冠軍列是入口的合法結果（總教練 `missing`／`ambiguous` 時只補冠軍列，見 `championships.py`）；此時 R2b 刪總教練 0 列、刪冠軍 1 列，列數護欄仍成立。
   - 其他（只有總教練列、兩值不同、冠軍列的值不晚於步驟 1）⇒ **「停」**。

   歸屬為何可信：步驟 1 已確認 `rows2026|0|0`；之後 timer 是 disabled（3b），每次重送前都先停寫確認，所以讀到的 2026 列只可能是本次安裝的入口寫的。

5. **讀回**（DB 連線 1，唯讀）。VPS 指令＝`PSQL`，參數 `-v va=<步驟 4 的 verified_at>`，stdin＝`wp3-5`：
   ```sql
   -- runbook:wp3-5 讀回（唯讀；va＝步驟 4 JSON 的 verified_at）
   BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
   SELECT concat_ws('|', 'champion', year, champion_team_code, runner_up_team_code, franchise_code, source_url, verification_status, (verified_at = :'va')::int) FROM cpbl.championships WHERE year = 2026;
   SELECT concat_ws('|', 'manager', year, manager_name, franchise_code, source_url, verification_status, note, (verified_at = :'va')::int) FROM cpbl.championship_managers WHERE year = 2026;
   SELECT concat_ws('|', 'verified_at', 'championships', to_char(verified_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"')) FROM cpbl.championships WHERE year = 2026;
   SELECT concat_ws('|', 'verified_at', 'championship_managers', to_char(verified_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"+00:00"')) FROM cpbl.championship_managers WHERE year = 2026;
   SELECT concat_ws('|', 'history', 'championships', count(*), md5(string_agg(t::text, E'\n' ORDER BY t.year))) FROM cpbl.championships t WHERE t.year <= 2025;
   SELECT concat_ws('|', 'history', 'championship_managers', count(*), md5(string_agg(t::text, E'\n' ORDER BY t.year))) FROM cpbl.championship_managers t WHERE t.year <= 2025;
   SELECT concat_ws('|', 'members', year, count(*)) FROM cpbl.championship_members GROUP BY year ORDER BY year;
   COMMIT;
   ```
   **通過**（全部成立）：
   - 恰有這一行：`champion|2026|AAA011|ACN011|AAA011|https://www.cpbl.com.tw/box?year=2026&KindCode=C&gameSno=6|verified|1`
   - 恰有這一行：`manager|2026|葉君璋|AAA011|https://www.cpbl.com.tw/team/index?teamNo=AAA011|verified|自動補上（#469）：官網球隊頁現任一軍總教練（cpbl.coaches 快照）|1`
   - 兩行 `history|…` 與步驟 1 交付報告的兩行逐字相同（1990–2025 兩表逐列沒變）。
   - `members|2026|<數>` 的數 >0；步驟 1 時 >0 的每一年，這裡仍 >0（各年增減列進交付報告，不作停止條件：重建是核定機制）。

   **停止後**（F4）：⛔ 不啟用 timer，照 R1→R2→R3 回復。

   **5b. unit 試跑**（步驟 5 通過後、步驟 6 之前；DB 連線 1；預期不寫入）：
   ```bash
   systemctl start cpbl469-champion-autofill.service; echo "start-rc=$?"
   ```
   用途：步驟 4 沒經過 unit，這步確認 unit 能執行入口。此時 2026 兩列已在 ⇒ 入口回 `present`、不寫入、不重建成員。不讀 journal、不取 JSON。
   **通過**：`start-rc=0`。
   **停止後**（F5）：⛔ 不啟用 timer；照 R1（R1a→R1b）停寫並移除 unit，回報（資料已在步驟 5 驗過，是否再做 R2、R3 由 PM 交需求方決定，與步驟 6 停止後相同）。

6. **啟用 timer**：
   ```bash
   systemctl enable --now cpbl469-champion-autofill.timer && systemctl is-enabled cpbl469-champion-autofill.timer && systemctl list-timers --all --no-pager cpbl469-champion-autofill.timer
   ```
   **通過**：`is-enabled` 印 `enabled`；`list-timers` 有 `cpbl469-champion-autofill.timer` 那一列，且 NEXT 欄是一個時間（不是 `n/a`、不是空的）。
   **停止後**（F5；timer 可能已啟用）：照 R1 停寫並移除 unit，回報（資料已在步驟 5 驗過，是否再做 R2、R3 由 PM 交需求方決定）。

7. **站上驗收**（不連 VPS）：等快取 ≥30 分鐘，逐一 GET 驗收 1–4 的端點並存原文（含其他五球團計數）。
   **停止後**：不符 ⇒ 回報 PM，是否回復由需求方決定（資料已在步驟 5 驗過，差異多半在快取或讀取端）。

##### 回復（可單獨執行；基準＝步驟 1 那份不含 2026 的備份與交付報告的值）

誰做：WP3 執行者，同一租用；任何一步不通過 ⇒ 停、回報，⛔ 不往下。程式回復照 §7.3 退回上一版。

- **R1 停寫並移除 unit**（F6）：兩條指令，R1a 停寫並確認、R1b 移除 unit，**R1a 判定通過才送 R1b**。
  R1a（停用 timer、停止 service、查狀態與容器內程序）：
  ```bash
  # runbook:r1a
  systemctl disable --now cpbl469-champion-autofill.timer && systemctl stop cpbl469-champion-autofill.service && systemctl show -p Id -p ActiveState cpbl469-champion-autofill.timer cpbl469-champion-autofill.service && echo R1A-STOPPED && { docker top prod_cpbl_api -eo pid,args; echo "docker-top-rc=$?"; }
  ```
  停用、停止、查狀態以 `&&` 串接：任一失敗整條非零、不印 `R1A-STOPPED`、`docker top` 不執行。`docker top` 的退出碼另印成 `docker-top-rc=`（容器不在是可往下的結果，所以不併進 `&&`）。
  **通過**：退出 0；兩個 `ActiveState` 都是 `inactive` 或 `failed`；有 `R1A-STOPPED`；且二擇一：`docker-top-rc=0`、印出表頭 `PID` 與至少一列程序、沒有任何一列含 `cpbl-champion-autofill`；
  或 `docker-top-rc=` 非零且錯誤是 No such container（容器不在＝也沒有寫入者，記錄後可往下）。
  **停止後**：退出非零或沒有 `R1A-STOPPED`（停用或停止失敗）、容器內仍有入口程序、`docker top` 因其他原因失敗、或狀態不符 ⇒ ⛔ 不送 R1b、⛔ 不做 R2，回報（可在診斷次數內再單獨查一次 `docker top prod_cpbl_api -eo pid,args`）。
  R1b（只在 R1a 通過後送）：
  ```bash
  # runbook:r1b
  rm -f /etc/systemd/system/cpbl469-champion-autofill.service /etc/systemd/system/cpbl469-champion-autofill.timer && systemctl daemon-reload && systemctl show -p Id -p LoadState cpbl469-champion-autofill.timer cpbl469-champion-autofill.service && echo R1B-REMOVED
  ```
  **通過**：退出 0；兩個 `LoadState=not-found`；最後一行 `R1B-REMOVED`。**停止後**：⛔ 不做 R2，回報。

- **R2 驗備份再還原**（F7）：兩條指令，R2a 核對備份、R2b 送回復交易；**R2a 的輸出由執行者判定通過後才送 R2b**，R2a 不連 DB、不送任何 SQL。`<ts>` 照步驟 1，`<ts2>` 用新的時間戳；三個 sha256、三個 count、`va` 都取自交付報告。
  R2a（把備份複製進 `prod_pg` 容器並核對；psql 之後讀的就是這份複製品）：
  ```bash
  # runbook:r2a
  docker exec prod_pg mkdir -m 700 /tmp/cpbl469-r2-<ts2> && docker cp /root/cpbl469-wp3-<ts>/. prod_pg:/tmp/cpbl469-r2-<ts2>/ && printf '%s  %s\n' <championships 的 sha256> championships.copy <championship_managers 的 sha256> championship_managers.copy <championship_members 的 sha256> championship_members.copy | docker exec -i -w /tmp/cpbl469-r2-<ts2> prod_pg sha256sum -c - && docker exec -w /tmp/cpbl469-r2-<ts2> prod_pg wc -l championships.copy championship_managers.copy championship_members.copy && echo R2A-CHECKED
  ```
  **通過**（全部成立）：退出 0；恰三行 `championships.copy: OK`、`championship_managers.copy: OK`、`championship_members.copy: OK`；
  `wc -l` 三個檔的行數逐一等於交付報告中步驟 1 的 `count|championships|N`、`count|championship_managers|N`、`count|championship_members|N`；最後一行 `R2A-CHECKED`。
  **停止後**：⛔ 不送 R2b（一句 SQL 都還沒送、DB 沒動），回報（見 N1、N2）。
  R2b（DB 連線 1；只在 R2a 通過後送）：VPS 指令＝`PSQL`，參數 `-v va=<步驟 4 的 verified_at> -v base_championships=<count> -v base_managers=<count> -v base_members=<count>`，stdin＝`wp3-r2`；
  `wp3-r2` 區塊的 `<ts2>` 換成 R2a 的同一個值。
  ```sql
  -- runbook:wp3-r2 回復交易（一筆交易；列數與備份不符就 RAISE，整筆回滾）
  BEGIN;
  SELECT set_config('cpbl469.base_championships', :'base_championships', true);
  SELECT set_config('cpbl469.base_managers', :'base_managers', true);
  SELECT set_config('cpbl469.base_members', :'base_members', true);
  DELETE FROM cpbl.championship_managers WHERE year = 2026 AND verified_at = :'va' AND note = '自動補上（#469）：官網球隊頁現任一軍總教練（cpbl.coaches 快照）';
  DELETE FROM cpbl.championships WHERE year = 2026 AND verified_at = :'va';
  TRUNCATE cpbl.championship_members;
  \copy cpbl.championship_members FROM '/tmp/cpbl469-r2-<ts2>/championship_members.copy'
  DO $$
  BEGIN
    IF (SELECT count(*) FROM cpbl.championships) <> current_setting('cpbl469.base_championships')::bigint
       OR (SELECT count(*) FROM cpbl.championship_managers) <> current_setting('cpbl469.base_managers')::bigint
       OR (SELECT count(*) FROM cpbl.championship_members) <> current_setting('cpbl469.base_members')::bigint THEN
      RAISE EXCEPTION 'R2: row counts differ from the backup; nothing is committed';
    END IF;
  END $$;
  COMMIT;
  SELECT 'R2-COMMITTED';
  ```
  **通過**：最後一行 `R2-COMMITTED`，沒有 `ERROR`。
  **停止後**：交易報錯（列數不符、2026 列的 `verified_at`／`note` 對不上而刪不掉、外鍵擋下）⇒ 整筆已回滾、一列都沒刪，回報。

- **R3 讀回**（DB 連線 1）：照步驟 1 再做一次（新的 `<ts>`），最後接 `&& systemctl show -p Id -p LoadState cpbl469-champion-autofill.timer cpbl469-champion-autofill.service`。
  **通過**：三個 `count|…`、兩個 `history|…` 與三個 sha256 都等於交付報告中步驟 1 的值；`rows2026|0|0`；兩個 `LoadState=not-found`。**停止後**：回報。

##### 以後年份

timer 裝一次即可、不分年份；每年冠軍確定後下一次 12:10 自動補列。要停用：`systemctl disable --now cpbl469-champion-autofill.timer`（只擋後續觸發），或殺開關 `CPBL_CHAMPION_AUTOFILL=off`（入口不讀不寫；要在 `ops/deploy/compose.yml` 的 `cpbl-api` 加上這個變數並部署，另需授權）。
以後年份補錯時沒有不 migrate 的成員重建入口（規劃修訂 r3 K12）：停用後要人工刪列並另找重建方式，⛔ 不用 `cpbl-build-championships`。

### 總教練名單更新（#476）：開季前與每次換帥，由需求方手動改一次

- **為什麼手動**：2026 起誰在任只看 `src/cpbl/resources/head_managers.json`；戰績由 `cpbl.games` 逐場自動算（`src/cpbl/head_managers.py`），不用填。
  2025 以前沿用 `cpbl.managers`（維基）加人工校正檔（見下一節 #494），⛔ 不再更新。影響頁面：球隊頁「歷任總教練」與「現役教練團」的總教練、教練個人頁、球員頁、球隊頁「球風」2026 起的總教練標記（該季帶最多場例行賽的人，場數相同不標）；另供 #469 奪冠總教練自動補列。
- **不需要** SSH 或資料庫權限；需要本 repo 的寫入權。

**步驟**

1. 在 GitHub 網頁編輯 `src/cpbl/resources/head_managers.json`：在清單**最後加一行**（前一行結尾補逗號），⛔ 不要改掉原本那行。選「開新分支並建立 PR」。

   ```json
   {"team": "富邦", "name": "新總教練姓名", "from": "2027-05-20"}
   ```

   - `team`：味全、兄弟、統一、富邦、樂天、台鋼。
   - `name`：與球員資料同一寫法，不含空格。
   - `from`：**新帥帶第一場比賽的日期**；那天的比賽全部算新帥（同日兩場由不同人帶時無法拆開）。休季先登記就填就任日。
   - 代理也一樣加一行；原總教練回任時再加一行。
2. 等 CI 綠後合併。填錯時 `api` 會紅在 `test_repo_list_is_valid`，訊息指出第幾筆、哪一欄。
   擋得住：JSON 格式、隊名、日期格式、早於 2026-01-01、同隊日期沒有遞增、連續兩筆同名、少了某隊、改掉第一筆、姓名空白或含空格。**擋不住：姓名錯字、日期差幾天。**
3. 部署：照 §7.3 按一次 Deploy（可請 AI 代跑；**部署授權仍由需求方給**）。按之前先看會一起上線哪些變更，有未授權部署的內容就停。

4. 球隊頁有兩層各 600 秒快取，**部署完最多約 20 分鐘可見**（教練頁直接讀 API；球員頁有一層 API 快取）。開該隊球隊頁核對：姓名、任期年份、前任戰績沒有跑到新帥名下。

**逐場怎麼算**：延賽算實際開打日；保留賽算**打完那天**的總教練；和局計入和局、不進勝率；季後賽不計入勝敗，只計「季後賽」次數。
休季登記的新帥顯示隔年「尚未出賽」，上一季戰績留在前任；封王後沒打的備用場不算剩餘賽程，封王當天起就算休季。
同一人離隊滿一整季再回來會分成兩列，同季被代理打斷仍是一列。休季回任的人先多一列隔年「尚未出賽」，開幕戰打完才與相連的上一段併成一列。

**期限**：換帥若遇上封王，要在封王後下一次 12:10 自動補列**之前**部署，否則會寫進前任（`championship_managers` 自動流程不改既有列）。

**名單故障時**：頁面退回只顯示 2025 以前並記 log（`cpbl.head_managers`），不會整頁失敗；自動補列退出碼 1、不寫，隔天重試。

### 總教練舊資料校正（#494）：2025 以前的任期或戰績有誤時

- **改哪裡**：`src/cpbl/resources/head_manager_corrections.json`（人工校正檔）。⛔ 不改 `cpbl.managers`：維基爬蟲每次整隊重寫，改了會被蓋掉。
- **怎麼生效**：`src/cpbl/head_managers.py` 讀取維基列時，把校正檔列出的「球隊＋姓名」在該隊的列**整組換掉**，沒列出的人照維基。
  球隊頁、教練頁、球員頁共用這條路。重跑爬蟲不會蓋掉，也不會重複套用；要改回維基就把那個人的列刪掉。
- **同隊同名要列全**：只想改其中一段，也要把這個人在該隊的其他段一起列（例：劉榮華 2018 年那段與維基相同，仍在檔裡）。
- **沒執教的年份要標明**：維基把中斷的任期併成一列。維基任期內沒有校正列的年份，要寫進檔案最前面的 `not_coaching`：`{"team", "name", "years"}`，例：劉榮華 2007、2009、2010。

**欄位**（一列一段任期；中間沒執教就拆成多列）

- `team`：味全、兄弟、統一、富邦、樂天、台鋼；`era_name`：當時隊名，例：興農牛、第一金剛、La New熊、Lamigo桃猿、兄弟象、富邦悍將。球隊頁顯示在姓名旁，球員頁顯示在「執教時期」（空的顯示「—」），教練頁不顯示；只影響顯示，不影響分組、排序與戰績。
  味全、統一填 `""`：這兩隊的列在站上都沒有時期名稱。沒列在校正檔的人照維基顯示（興農時期是「興農熊&興農牛」，樂天的列是空的），所以同一頁會並存。
- `from_year`、`to_year`：1990–2025。2026 起不在這裡改，見上一節。
- `g`、`w`、`l`、`t`：場、勝、敗、和，相加必須等於場數。勝率由程式算。
- `unverified`：來源互相矛盾、找不到第三個來源時填 `true`，並把上面四欄填 `null`；三頁會顯示「—（戰績無法確認）」。⛔ 不自行選一邊。
- `postseason`：只有兄弟、統一填次數，其他隊填 `null`（來源沒有這項資料）。總冠軍數不用填，由 `championship_managers` 依年份歸屬。
- `sources`：至少一個 `{"url", "revision"}`；`note`：錯在哪、為什麼採這個數字。

**檢查**：改錯時 CI 的 `api` 會紅在 `test_repo_corrections_are_valid`，訊息指出第幾筆、哪一欄。
擋得住：欄位缺漏、年份顛倒或重疊、加總不符、沒有來源、姓名與球隊對不到現有列、同隊同名漏列（維基任期內每一年都要有校正列或標明沒執教，頭、尾、中間漏掉都會擋）。
**擋不住**：數字抄錯但加總剛好相符；把有執教的年份誤標成沒執教；同一年帶過兩段卻只列一段（檢查以年為單位）；整個人從檔案刪掉（會退回維基列，由下面的逐列對照表擋）。
同時要更新 `tests/test_head_manager_corrections.py` 的 `CORRECTED`（逐列對照表）與 `NOT_COACHING`。
「維基現有列」指 `tests/fixtures/managers_wiki_through_2025.json`（檢查器測試與下面的比對腳本共用）；重跑維基爬蟲後若列有增減，要一起更新。

**上線前後比對**

比對腳本只適用於部署前、部署後兩份存檔都沒有 2027 起的任期、戰績或球季的時候。任一份有，`check` 與 `diff` 不論回 0 或非 0、結束訊息寫什麼，都不能採信（需求方裁定，見 #494）：正常的 2027 變動會回 1，2027 的錯誤也可能回 0。
新帥在休季登記後會顯示隔年「尚未出賽」，所以 2027 開打前也可能已經有 2027 的任期。

**第 1 步：部署前**抓一份（只做 HTTP GET，約 84 次）：

```bash
uv run python scripts/compare_head_managers.py fetch <部署前目錄>
```

**第 2 步：部署後**等 20 分鐘再抓一份，用新目錄。兩次抓取都要離正式站上次更新比分 20 分鐘以上，否則球隊頁還是快取的舊場數，會和教練頁對不上：

```bash
uv run python scripts/compare_head_managers.py fetch <部署後目錄>
```

**第 3 步：判斷並比對**。這一個指令先查兩份存檔，都沒有 2027 起的內容才會接著跑 `diff`（`diff` 會先對部署後那一份做 `check`）：

```bash
uv run python - <部署前目錄> <部署後目錄> <<'PY'
import sys
from pathlib import Path
from scripts.compare_head_managers import TEAMS, load, main

before, after = map(Path, sys.argv[1:])
total = 0
for d in (before, after):
    team, coach, styles = load(d)  # 照六隊隊碼逐一讀檔，缺一隊或隊碼不對就停
    found = [f"{page} {TEAMS[r['team']]} {r['name']} {r['from']}–{r['to']}"
             for page, rows in (("球隊頁", team), ("教練頁", coach)) for r in rows.values() if r["to"] >= 2027]
    found += [f"球風 {TEAMS[code]} {year}" for code, years in styles.items() for year in years if year >= 2027]
    print(f"{d}：2027 起的內容 {len(found)} 筆", *found, sep="\n  ")
    total += len(found)
if total:
    sys.exit("停：有 2027 起的內容，沒有執行比對，改做「人工核對」")
sys.exit(main(["diff", str(before), str(after)]))
PY
```

看印出的訊息，不要只看退出碼：

- 「結果：2026 以前全部符合」且退出碼 0：通過。有印「請人工核對」的還要照做。
- 逐列印「不符：」：資料不符，退出碼 1。
- 「停：」：改做下面的「人工核對」，不要再單獨跑 `check`、`diff`。
- 其他錯誤（traceback、「存檔不完整或格式不符」、參數用法）：沒有比對結果。存檔有問題就重抓到新目錄；校正檔、名單或參數有問題要先改正，重抓沒有用。
  單獨跑 `check`、`diff` 時，參數打錯、缺檔、不是合法 JSON、缺欄位、某隊沒有任期或球風、有重複列、校正檔或名單不合格式會回 2；其他格式錯誤（例：該是清單的欄位是 `null`）會印 traceback 並回 1。第 3 步在判斷時遇到存檔錯誤，也是 traceback、回 1。

`rc=0` 的意思（只在兩份存檔都沒有 2027 起的內容時有效）：

- `check`：六隊都有資料，2025 以前該有的列都在，每隊 2026 年最後一任有到 2026 的任期，任期沒有重複列；兩頁的年份、場、勝、敗、和、勝率、季後賽、總冠軍、無法確認、尚未出賽這幾欄相同；勝敗和相加等於場數、勝率與勝敗相符，無法確認的列五欄全空；任期不含沒執教的年份；2025 以前各段冠軍數與 migration 054 相同；球風 2025 以前與研究判定相同；2026 六隊都有這一季，標的是該季帶過比賽的人。那一季只有一位總教練時不能沒有標記。
- `diff`：上面全部，加上校正檔沒列的人前後完全相同、列到的人年份、戰績與季後賽和校正檔相同、各人冠軍數總和不變、球風 2025 以前不變。
- **不包含**：數字是否符合史實（沒校正的列只比前後與加總）；上面沒列的欄位（例：時期名稱、資料來源、球員連結）；2026 的戰績數字；2026 的冠軍歸屬（只查最多多一座）。
- **2026 同一季有兩位以上總教練**：會印「請人工核對」，標其中任一人或不標都算 `rc=0`，要照下面「人工核對」的球風那一點確認。

**人工核對**（任一份存檔有 2027 起的內容時，取代 `check` 與 `diff`；逐列看並回報）

判準是部署後那一份對得上來源。要求前後相同的只有校正檔沒列的人在 2025 以前的列，和 2025 以前的球風標記；2026 起的內容前後可以不同。

- **迄年 2025 以前的列**：校正檔列的人與校正檔相同；其他人前後完全相同，一列不多、一列不少。
- **迄年 2026 以後的列**：用部署後那一版的 `head_managers.json`，把 2026 起到抓取時已完賽的例行賽，依比賽日當天的在任者逐場分給各任總教練，再對到各自的列（規則見上一節「逐場怎麼算」）。⛔ 不用全隊完賽場數。
  - 場、勝、敗、和＝分到的場次；從 2025 以前連續帶下來的列，再加上那個人 2025 以前的部分（校正檔；沒列的看上面說的「維基現有列」）。
  - 起訖年＝帶過比賽（含季後賽）的第一季到最後一季；還沒帶過比賽的在任者是 0 場、「尚未出賽」，年份為登記當年，當年賽程已結束就是隔年；沒帶過比賽就卸任的人沒有列。
  - 季後賽＝2025 以前的次數，加上 2026 起帶過季後賽的球季數；味全、富邦、樂天、台鋼從 2025 以前連續帶下來的列是空的。
  - 前後不同時要說得出原因（例：兩次抓取之間完賽的比賽、名單變更、比分更正），說不出的要查清楚。
  - 逐場結果看正式站 `/api/v1/games/calendar?season=<年>` 的 `game_date`、比分與 `completed`；只算 `kind_code` 是 `A` 的，`E`、`C` 是季後賽。
- **每一列**：兩頁相同；勝敗和相加等於場數；勝率＝勝÷（勝＋敗），取三位小數，沒有勝敗時是空的；無法確認的列五欄全空；任期不含校正檔 `not_coaching` 的年份。
- **總冠軍數**：每列＝任期內的奪冠次數。2025 以前對 migration 054；2026 起看當年冠軍隊與封王當天的總教練，自動補列跑完前少一座屬正常。
- **球風**：2025 以前的標記前後相同。2026 起逐隊逐季，標的是照上面分法帶最多場例行賽的人，場數相同不標。該隊已有完賽例行賽的球季就要有；只有開季初資料還沒齊時，網站先不顯示那一季才屬正常。

**校正檔故障時**：頁面退回維基原列（會露出舊錯）並記 log（`cpbl.head_managers`），不會整頁失敗。

### 每年開季（#478）：每年要人做的事

每日 11:10、週一 13:10 的賽季寫入 lane 與二軍賽程發布端都只認當年的授權，年份一換就不寫也不報錯：
lane 照樣啟動、印出 `held_no_policy` 並回 0；二軍發布端是 systemd 條件不成立，整個 unit 略過（journal 是 condition 訊息，沒有 `held_no_policy`）。
所以每年開季前要人做一次下面的步驟。檔案與主機位置見 `ops/vps/README.md`〈賽季寫入 lane〉。

**先分清楚是哪一種**：

- **2027 開季是首次安裝**：正式站還沒有 `lane-478/`，跑的仍是舊映像與舊 unit。下面的步驟 1～7 之外，還要做〈首次安裝（只有 2027）〉；
  只放授權檔與啟用檔不夠，會繼續啟動舊版程式。
- **2028 起是年度更新**：首次安裝完成之後才適用。只做步驟 1～7，不需要改程式、重建映像、部署或改 unit。

提醒由 `.github/workflows/season-reminders.yml` 自動開 Issue（2 月年度授權、3 月賽程未進站、12 月下旬是否暫停賽程）。

**投打對戰**：本季與生涯由同一條 lane 的 `matchups` 組更新，但 2027 開季前要先做一次性補正（見下方〈投打對戰的一次性補正〉），拿到基底指紋才能放進授權檔。之後每年不用結轉，指紋沿用前一年授權檔裡的那個值。
lane 有三個需求方已接受的限制：官網單場補件可能白排一次、情境分項可能分錯、當季 SABR 可能照舊數字算，條件與影響見 `ops/vps/README.md`〈賽季寫入 lane〉的「已知限制」。

**前提**：已過 1 月 1 日；需求方核准；依 vNext 取得正式庫與 VPS 的資源租用；避開 VPS 10:05–13:30 與主站、CPBL 部署。以下 `<年>` 是新球季、`<上季>` 是前一年。
需求方只核准與告知球場已公布，操作都由該卡執行者做。

**2027 年的日期**（一軍開幕 2027-03-27）：

- 03-15：球場仍未公布，就回問需求方要不要先匯入賽程。
- 03-20：最晚這天，正式站要有 2027 一軍賽程，並查過場數與最早日期。
- 03-26：執行者在取得需求方授權後切回首頁（步驟 7）。
- 03-27 00:00 前後：不改正式站的一軍賽程。

**結轉工具在哪裡跑**（步驟 2 與〈2026 併入基底〉的每一條 `python -m cpbl.ingest.career_rollover …`）：在 VPS 主機上，用已部署的 API 容器執行，
也就是 `docker exec prod_cpbl_api python -m cpbl.ingest.career_rollover …`。名單走標準輸入（`--acnt-file -`）時要加 `-i`：
`docker exec -i prod_cpbl_api python -m … --acnt-file - < <私有名單檔>`；少了 `-i` 工具讀到的是空名單。不在 Mac 上連正式庫跑，工具也不呼叫 `migrate()`。

1. **備份**：整庫備份並驗證；另存兩張 `*_splits_career_base`、`year=9999` 的 A、D 生涯列與 `<上季>` 當季列，連同雜湊。
2. **生涯基底結轉**：把上一季併進基底。不做的話，lane 會以 `derived_splits_career_base_not_rolled` 擋下新球季的生涯分項並回 69。
   ```bash
   python -m cpbl.ingest.career_rollover plan  --from-season <上季>                    # 唯讀；reasons 必須是空的
   python -m cpbl.ingest.career_rollover apply --from-season <上季> --expect <plan 的 digest>
   ```
   - `reasons` 不是空的就停，不要硬套：`fix-stale` 只處理 2026 已知的過期列（做法見下方〈2026 併入基底〉），其他年份出現時先查原因。
   - 出現 `unexplained_old_rows` 或 `batch_check_mixed`：有列的更新時間比同組其他列舊、又沒有解釋。停下，把清單交規劃判定，不自行刪。
   - `apply` 後站上的生涯數字一列都不變；重跑只會回報已完成。輸出的新指紋給下一步用。
3. **產生授權**：在私有暫存目錄執行，輸出不得提交到 repo。
   ```bash
   python3 -I ops/vps/season-lane/render_policy.py --year <年> --model-root <模型資料目錄> \
     --career-base-sha256 <步驟 2 的新指紋> --matchup-base-sha256 <投打對戰補正輸出的指紋> --dest <新的暫存目錄>
   ```
   還沒做投打對戰補正就不要給 `--matchup-base-sha256`，那一組會整個關著，其他組照常。
   得到兩份授權檔（`approved.json`、`daily-approved.json`）與三個啟用檔，產出時五個都是 0600、擁有者是執行的人。
4. **安裝**：擁有者與權限要換成下面的樣子，內容一個位元組都不能動（啟用檔綁授權檔的 SHA-256）。權限不對時 lane 印 `held`、回 78。
   ```bash
   # 在主機上以 root 執行；<暫存> 是步驟 3 的輸出目錄，<根> 是 /var/lib/cpbl393-scoped-publish
   install -o root -g 999 -m 0440 <暫存>/approved.json <暫存>/daily-approved.json <根>/lane-478/
   sha256sum <根>/lane-478/approved.json <根>/lane-478/daily-approved.json   # 要等於啟用檔裡的 policy_sha256
   install -o root -g root -m 0600 <暫存>/daily-pitches-vps-<年>-writer-go <暫存>/weekly-pitches-vps-<年>-writer-go <根>/enabled/
   ```
   授權檔核對過後，**最後才放** `enabled/` 的啟用檔：
   `daily-pitches-vps-<年>-writer-go`、`weekly-pitches-vps-<年>-writer-go`；
   `non-a-results-<年>-writer-go`（二軍賽程）等二軍球場公布且 Pi 能抓新球季時再放。
5. **零寫入驗證**：手動啟動 daily、weekly 各一次。必須是「沒有可處理的場次」、退出碼 0、資料庫沒有新列；不是就移走啟用檔。
6. **一軍賽程**：球場公布前若要暫停發布，停 `cpbl393-feature-publish.path` 並把 `/var/lib/cpbl393-feature-publish/enabled` 改名；
   公布後改回檔名、啟動 `.path`，隔天 10:10 自然匯入，再查正式站賽程的場數與缺球場場數。
   Pi 從 1 月 1 日起就會抓新年份，要暫停必須在 12 月 31 日前做。**恢復最晚不要晚於開幕前一週**：全站靠賽程的首場日期切換球季，沒有賽程就停在去年。
7. **首頁切回**：開幕前一天，由執行者在取得需求方授權後做，見下一節〈開季切回（#392）〉。

**首次安裝（只有 2027）**：這裡是順序與每一步的停止條件；**執行時必須同時照 #478 規劃 WP6 全文做**（次數上限、回復方式在那裡），兩邊不一致就停下回報。
順序是：a、b → 步驟 1（備份）→ c → 步驟 2（含〈2026 併入基底〉）→ d → e～h → 步驟 5～7。步驟 3、4 併在 g、h 裡做。
〈投打對戰的一次性補正〉要在 g 之前做完，可以早於整個首次安裝，和步驟 2 的結轉互不影響；趕不上就先不給它的指紋，其他照裝。

a. **開工前的檢查**（WP6 步驟 0，唯讀）：
   - 已取得正式庫與 VPS 的資源租用；主站與 CPBL 都沒有部署在跑，而且線上後端已是含這一版程式的版本（`/api/info` 的 `version`）；`locks/` 下沒有任何鎖、沒有 `cpbl393-` 開頭的容器。有不認得的鎖就停，不刪。
   - 找出主機上寫死 2026 的檔：`<根>` 的各子目錄（不含 `weekly-pitches-vps/`、`lane-478/`）、各發布端環境檔指到的檔、`/var/lib/cpbl393-feature-publish/vps-code*`、
     對戰摘要的 `vps-code*`，列出含 `2026` 的檔與行，各檔雜湊對本機副本。
     主機掛載檔裡有寫死年份的判斷式：二軍啟用檔先不放，該檔修好再放，lane 與一軍照做；在共用映像裡：那個發布端的步驟停下，回規劃。
b. **確認記憶體夠**（唯讀，任何一項不夠就停下回規劃，不要先裝了再說）。整季資料的演練峰值是 519–537 MiB；上限 512 MiB 跑得完、400 MiB 會被強制終止；
   之後改版的逐場產生紀錄估計再多約 30 MiB（用假資料估算，沒有在容器裡重量）。
   開季初期只用 242–342 MiB，所以上限不足要到季中後段才會發作。
   ```bash
   # lane 用的是共用 compose.yml 的 publish 服務。只印上限，不印其他設定（環境變數含連線字串）
   docker compose --project-name cpbl393-scoped-publish --env-file <根>/weekly-pitches-vps/weekly-pitches.env \
     -f <根>/compose.yml --profile scoped-publish config --format json publish | python3 -I -c 'import json, sys; text = sys.stdin.read(); text.strip() or sys.exit("設定解析失敗（原因在上面 docker 的訊息）：停，不能當成沒設上限"); s = json.loads(text)["services"]["publish"]; limits = {"mem_limit": s.get("mem_limit"), "deploy": s.get("deploy", {}).get("resources", {}).get("limits", {}).get("memory"), "memswap_limit": s.get("memswap_limit")}; print({k: int(v) // 2**20 for k, v in limits.items() if v is not None} or "publish 沒有設上限", "（MiB）")'
   free -m; swapon --show        # 主機可用記憶體與 swap；在 11:10 前後看，才是 lane 會遇到的情況
   ```
   看到數字：要在 600 以上。看到「publish 沒有設上限」：以主機可用量為準。看到「設定解析失敗」或任何其他錯誤：停，先修好再量，不算通過。
   主機可用記憶體加上剩餘 swap 也要大於 600 MiB，而且不能擠掉網站本身。
   **要開投打對戰（`matchups` 組）時，上面兩個 600 都改成 700**：那一組在本機演練，一個行程只跑一輪（和每天一樣）、三個賽別、季末整季的資料，最大常駐記憶體是 298 MiB；
   同一個行程連跑幾十輪、還含演練自己的核對時會超過 1 GiB，那不是每天的用法，不拿來當門檻。沒有在主機上量過，所以門檻留餘裕用 700。f 放好疊加檔之後，用 lane 實際的組合再量一次（指令在 f）。
c. **重看自動編號有沒有落後**（WP6 步驟 2，備份之後）：各序列的下一號要大於表裡最大的編號。有任何一個落後就停，回報。
d. **建首頁切回要用的表**（WP6 步驟 6，備份與步驟 2 都完成之後）：對正式庫**只套** `migrations/080_season_reopen.sql` 這一支，不執行整套 migrate。
   套完讀回：`cpbl.season_reopen` 存在、5 個欄位（`league`、`season`、`reopened_at`、`revoked_at`、`note`）與主鍵（`league`、`season`）相符、**沒有任何列**。
   套之前表就已存在但結構不同：停，不刪表，回報。切回紀錄這時不寫，03-26 才寫（步驟 7）。
e. **取 lane 映像**：不另外建，直接用線上的後端映像，另取一個固定標籤，之後部署清舊映像時才不會被刪。共用 `compose.yml` 釘的發布端映像不動。磁碟可用少於 10 GB 就停。
   ```bash
   docker tag "$(docker inspect -f '{{.Image}}' prod_cpbl_api)" cpbl-season-lane:<年>
   docker image inspect -f '{{.Id}}' cpbl-season-lane:<年>       # 寫進 image-id 的值
   docker inspect -f '{{.Config.Image}}' prod_cpbl_api           # 標籤就是來源 commit，要核對
   ```
f. **建 `lane-478/`** 並放入 `ops/vps/season-lane/` 的 `run.py`、`compose.season*.yml`、`model-data/` 與 `image-id`（新映像的編號），逐檔核對雜湊；
   用 `docker compose … config` 確認 lane 指到新映像、發布端仍是舊映像、共用 `compose.yml` 的雜湊沒變。再量一次上限：把 b 的指令改成下面的開頭，後面不變。
   ```bash
   VPS_SEASON_IMAGE=$(cat <根>/lane-478/image-id) VPS_SEASON_JOB=check VPS_SEASON_POLICY_SHA256=check VPS_SEASON_POLICY_FILE=/dev/null \
   docker compose --project-name cpbl393-scoped-publish --env-file <根>/weekly-pitches-vps/weekly-pitches.env \
     -f <根>/compose.yml -f <根>/lane-478/compose.season.yml -f <根>/lane-478/compose.season-models.yml \
     -f <根>/lane-478/compose.season-pi-source.yml --profile scoped-publish config --format json publish | python3 -I -c '…'
   ```
g. 步驟 3 產生授權檔、步驟 4 放授權檔；**安裝三個 unit**（舊檔另存）並 `systemctl daemon-reload`；**把 `enabled/daily-sabr` 移走**，當季 SABR 改由 lane 寫，兩邊都寫會互相覆蓋。
h. **最後才放** 2027 的啟用檔（步驟 4 後半）。

**lane 被強制終止之後（退出碼 137、143，或 journal 有 OOM、逾時）**：每日與每週兩個 lane 共用同一把鎖，兩邊都要看。正常結束時程式會自己清鎖，被強制終止就不會。`locks/refresh.lock` 留在原地，
之後 lane 與共用這把鎖的發布端每次都回 75、不寫任何資料，也沒有人會收到通知。鎖不會自動清，照下面做，一步不符就停下回報：

1. **確認沒有人還在跑**。逾時只殺掉前面的指令，容器可能還活著：
   ```bash
   docker ps --filter name=cpbl393-                 # 要是空的
   systemctl list-units 'cpbl393-*' --state=activating,active --type=service    # 沒有正在跑的寫入工作
   ```
   CPBL 正在部署也算有人在跑：這時 `refresh.lock` 是指向 `cpbl-deploy` 的連結，不是目錄。部署中斷留下的，下一次按 Deploy 的 `restart` 或 `rollback` 會自己清掉（§7.3），不要手動移。
2. **看鎖是誰的**：鎖在共用 `compose.yml` 掛到 `/app/logs` 的主機目錄下的 `locks/refresh.lock`。
   ```bash
   ls -lan --time-style=full-iso <狀態目錄>/locks/refresh.lock; cat <狀態目錄>/locks/refresh.lock/kind
   ```
   - `kind` 要是 `com.cpbl.vps-season-daily` 或 `com.cpbl.vps-season-weekly`，目錄時間要對得上被終止的那一次。
   - `pid` 是容器內的編號，不能拿去主機上查程序。
   - 沒有 `kind`、是空目錄，或 `kind` 是別的工作：不是這種情況，不動它，找那個工作的負責人。
3. **確認是被強制終止，不是程式刻意留鎖**：依步驟 2 的 `kind` 看對應的那一個 journal，時間要對得上：
   ```bash
   journalctl -u cpbl393-vps-season-daily.service --since '<日期>'      # kind 是 com.cpbl.vps-season-daily
   journalctl -u cpbl393-vps-weekly-pitches.service --since '<日期>'    # kind 是 com.cpbl.vps-season-weekly
   ```
   | 那一次的退出碼 | 意思 | 怎麼做 |
   |---|---|---|
   | 137、143，或 systemd 記 `timeout`、`oom-kill` | 被強制終止，沒有機會清鎖 | 繼續步驟 4 |
   | 79 | 提交時斷線，**寫進去了沒有不確定**，程式刻意留鎖 | 停。先查資料庫實際內容，由規劃決定，不適用這裡的步驟 |
   | 1 等其他值而鎖還在，或發布端印出 `"lock_retained": true` | 同 79：程式自己結束卻沒清鎖 | 同 79 |
   | 75 | 只是遇到鎖，不是留鎖的那一次 | 往前找 |
   | 0、69、78 | 正常結束，鎖已清 | 這把鎖不是它的，回步驟 2 |
4. **確認資料庫沒有殘留的交易**：`pg_stat_activity` 沒有 `application_name='cpbl-jobs'` 的連線。
5. **取得需求方授權後，由該卡執行者把鎖改名移開**，不直接刪（留著查原因）：
   `mv <狀態目錄>/locks/refresh.lock <狀態目錄>/refresh.lock.<日期>`。移之前再看一次 `kind` 與時間沒變。
6. **不必補資料**：每一段各自一筆交易，被終止的那段不是整段寫完就是整段沒寫；下一輪 11:10 會接著做。若原因是記憶體不足，先回規劃處理上限，否則下一輪會再被終止。

**2026 併入基底（只有 2027 開季這一次）**：第一輪 `plan` 必定被擋，因為二軍打擊留有 5 筆過期的當季列。預期與處置（數字來自 2026-12-22 用正式庫備份的演練）：

1. `plan` 的 `reasons` 恰為 `equation_mismatch`、`stale_season_rows`；`equation` 是 4 鍵 11 格；`gamelog_check` 是過期 5 筆、解釋不了 0 筆；`batch_check` 解釋不了 0 筆。任何一個數字不同就停，回報。
2. 名單只放 **4 名**球員：`equation.first` 列出的那 4 個鍵的球員代號，每行一個。第 5 筆只出現在 `gamelog_check.stale`，它的等式是對的，放進名單會被拒（`pinned_rows_not_four`）；工具會一併刪掉它。
   名單放在私有暫存檔或由標準輸入給，不進 repo、不貼到留言。
   ```bash
   python -m cpbl.ingest.career_rollover fix-stale --from-season 2026 --expect <plan 的 digest> --acnt-file -   # 名單走標準輸入，docker exec 要加 -i
   ```
   預期：刪 5 筆當季列、只重建二軍的生涯列（打擊 11,552 列變 11,551 列）。工具在同一筆交易內核對，不符就整筆回滾。
3. **再跑一次 `plan`**，`state` 必須是 `ready`。用這一次的 digest 執行 `apply`；修正前的 digest 會被拒絕。
4. `apply` 後基底是打擊 24,364 列、投球 19,268 列。新指紋每次執行都不同（含寫入時間），步驟 3 的授權檔只能用這一次正式輸出的指紋，不能抄演練的。

**開幕日 00:00 前後不得改正式站的一軍賽程**（#490 需求方裁定；規則與風險見〈本季 [current season]（#490）〉）。

**官方延後開幕**：要在原定開幕日**前一天的白天**就把正式站賽程更正好。本季看的是 `game_date` 與 `orig_date` 中最早的一天，
所以更正後一定要查該年一軍這兩欄的最早日期，不能只看比賽日期有沒有改。

| 情況 | 自動更正的結果 | 要做的事 |
|---|---|---|
| 前一天 10:10 之前公布，官方直接改日期 | 當天早上那一輪就改好，`orig_date` 是空的 | 查最早日期已是新日期 |
| 前一天 10:10 之前公布，官方保留延賽歷程 | `game_date` 改了，但 `orig_date` 仍是原定日，**全站照樣在原定日切換** | 當時就告知需求方，由需求方決定要不要授權改正式庫 |
| 前一天 10:10 之後才公布 | 開幕日 00:00 前沒有任何一輪會跑 | 同上 |

- 保留原定日就照原定日切換，是 #490 刻意的規則；需求方已裁定維持，程式不改。那則裁定不包含改正式庫或暫停發布的授權，每次都要另外問。
- 補不了的原因：發布端每個來源一天只收一份內容，當天再送不同的內容會被拒絕；晚間鏈隨 Mac 排程停用，而且只在當晚有排定比賽時動作；
  `scripts/refresh-cpbl-prod.sh` 在 Mac 上一律回 78（#517）；二軍賽程發布端不收一軍。
- 隔天 10:10 那一輪會更正賽程，但 API 行程在開幕日當天讀過舊賽程後就鎖定新球季，不會因此退回。
- 要更早處理只能另外取得需求方授權直接改正式庫，沒有現成工具。改 `orig_date` 時還要先暫停一軍賽程發布（步驟 6），
  否則下一輪 10:10 會用官方的延賽歷程把它寫回去。不要為此新增抓官網的路徑。

**停用與回復**：把當年啟用檔移出 `enabled/`，下一輪就不寫；正在跑的那一輪讓它結束。生涯基底由步驟 1 的備份還原。刪除或還原正式資料要另外授權。

### 投打對戰的一次性補正（#478；只做一次，2027 第一場例行賽前）

官方對戰清單 2026 季末後不再更新，也漏了一部分配對與季後賽。補正把 2018 年起的逐打席補進生涯列、把 2026 年度列補到季末，並留下「到 2026 季末」的基底，2027 起每日更新在上面累加。
**硬性期限**：2027 第一場例行賽的打席寫入前做完。最晚操作日是 2027-03-19，到這天還沒完成 `apply` 就停下回報需求方，並通知 #396。做不完就先不開 `matchups` 組，資料維持現況，站上的說明文字要照〈這個時段內做不完〉處理。

**部署和補正排在同一個維護時段**：站上與 API 的來源說明是固定文字，程式一部署就寫著「單季由逐打席計算」「官方未列的配對從 2018 年起算」，補正做完才是事實。
所以部署完接著做到步驟 8，中間不隔夜；數字本身不會錯，錯的只有來源說明。
**合併也排在維護時段當天**：程式帶著 082，合併後別的卡按 Deploy 會被要求勾選 `allow_migration`，一勾就把這一版連同說明文字帶上線。從合併到步驟 8 做完，請共同協調暫停其他 CPBL Deploy。

步驟 5、6 與下面的回復、重算指令，都在已部署的 API 容器執行：`docker exec prod_cpbl_api python -m cpbl.ingest.matchup_correction …`。工具不呼叫 `migrate()`、不連官網。
**前提**：需求方授權部署（註明含 082）與寫入正式庫（寫明 digest）；已取得正式庫資源租用。本機演練時整段約 20 秒、最多用約 350 MiB，主機會慢得多，先看 `free -m`。

**避開其他寫入**（`apply`、`restore`、`reset-daily`、`season` 都照這裡）：這四個指令不拿每日更新的寫入鎖 `refresh.lock`，只在資料庫裡鎖對戰表與五張新表。
表鎖擋得住每日更新的 `matchups` 組與官方對戰爬蟲；寫來源表的程式擋不住，但 `plan` 之後來源變了，`apply` 會以 `plan_changed` 拒絕，不會寫錯。

- 時間：台北 13:30 之後、23:00 之前，不選週一（每週逐球更新 13:10 起跑），當天的每日更新已經結束。Deploy 換後端本來就避開 09:45–12:30、週一到 13:30（§7.3）。
- 當天沒有任何賽別正在比賽，也沒有兩小時內要開打的。開季前自然成立，開季後要看賽程。
- 執行前確認三件：`locks/` 下沒有鎖；沒有 `cpbl393-` 開頭的容器在跑；`pg_stat_activity` 沒有 `application_name='cpbl-jobs'` 的連線。有就等它自己結束，不要終止。
- Deploy 的 `status` 是 `busy: false`。
- 等不到表鎖會在 5 秒後失敗，資料庫沒有變。最多重試 1 次，仍失敗就停下查是誰在寫。

**唯讀查詢怎麼送**：SQL 存成檔，在主機上執行 `docker exec -i prod_pg sh -c 'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < <SQL 檔>`。帳號與庫名用容器自己的設定，和部署程式備份時相同；下面每一段 SQL 都自帶唯讀交易。

1. **部署前核對**（唯讀；維護時段之前做，結果不同就不進時段）：正式庫和演練用的 2026-12-21 備份一不一樣。
   ```sql
   -- 部署前核對：對戰表沒有再被寫過，2026 三個賽別的場數沒有變
   BEGIN READ ONLY;
   SELECT count(*), max(updated_at) AT TIME ZONE 'UTC' FROM cpbl.batter_pitcher_matchups;
   SELECT kind_code, count(*), max(game_date) FROM cpbl.games
   WHERE year = 2026 AND kind_code IN ('A', 'C', 'E') AND home_score + away_score > 0 GROUP BY kind_code ORDER BY kind_code;
   ROLLBACK;
   ```
   要是 62,353 列、`2026-10-07 04:19:51.938239`；A 360 場到 2026-10-06、C 6 場到 2026-10-26、E 4 場到 2026-10-12。
   這只比最外層的數字，抓不到逐打席、單場成績與季表的變動。補正做完之前不重爬歷年季表。
2. **合併**：當天做，暫停其他 Deploy。下面有一項不成立就停，不合併：
   - 線上前後端版本（查法在 §7.3〈怎麼按〉）都等於現在的 `origin/main`。先記下這個版本，步驟 3 要用。還有別的改動沒上線就停：這時合併，部署會把它們一起帶上去。
     Deploy 只換有改的那一邊，所以某一邊停在較舊的版本不一定是漏了部署。一樣先停，用 `python3 scripts/change_scale.py <那一邊的線上版本> origin/main` 查還差什麼，連同結果交 PM 決定。
   - main 沒有別的 082；演練之後沒有人改過 `splits_calc.py`、`splits_pa_merge.py`，改過就要在新版本重做演練。
   - `gh pr update-branch` 之後 CI 全部通過，而且合併出來的檔案樹等於審核時的預期合併樹（比 `git rev-parse <版本>^{tree}`）。用 `gh pr merge --merge --match-head-commit <核對過的 head>` 合併。
3. **部署**（§7.3）：先按 `status`（`gh workflow run deploy.yml -f mode=status`），現況印在那次 run 的〈連線主機〉那一步。**下面有一項不成立就停，不按 `deploy`**，回報 PM：
   - **版本**：`api` 和 `web` 都等於步驟 2 記下的合併前 main。
   - **健康**：`health` 的 `cpbl-api`、`cpbl-web`、`cpbl-live-worker` 三個都是 `healthy`。
   - **時間**：`busy` 是 `false`、`closed_window` 是 `false`、`writer_lock` 是 `null`。
   - **這次只帶本 PR**：先 `git fetch -q origin`。`git log --oneline --first-parent <合併前 main>..origin/main` 只有一行，就是本 PR 的合併。
   - **migration 只有 082**：`python3 scripts/change_scale.py <合併前 main> origin/main --json` 的 `migrations` 恰好是 `["082_matchup_career_base.sql"]`，`edited_migrations` 是 `[]`。

   版本和「只帶本 PR」這兩項也是做不完時能按 `rollback` 的前提：帶了別的改動，退回會把它們一起退掉。
   都成立才按 `deploy`，填 `sha` 為剛才核對的 `origin/main`、勾 `allow_migration`，只按 1 次。失敗先讀結果，不重按。部署程式會先備份整個 `cpbl` schema 並確認可讀，再只跑新增的 migration，然後換容器。不另外手動套 082。
   記下備份檔名與大小；主機只留 3 份，之後別的卡帶 migration 部署會把它擠掉。
4. **部署後核對與單表匯出**：`/api/info` 與三支對戰端點回 200，`data_through` 是 `null`。五張新表都存在、都沒有任何列：
   `cpbl.batter_pitcher_matchup_career_base`（基底）、`…_career_hidden`（不顯示名單）、`…_correction`（補正收據）、`…_season_games`（2027 起各賽別上次成功的場數與最後一場的日期）、
   `cpbl.batter_pitcher_matchups_official_snapshot`（快照）。有列就停，不刪表，按 `rollback` 並回報。
   另外匯出 `cpbl.batter_pitcher_matchups` 單表並記雜湊，放在不會被輪替刪掉的地方。
5. **`plan`**（唯讀，最多 2 次）：`state` 必須是 `ready`、`reasons` 是空的。把 `checks` 給 PM 看過。加 `--names` 會列出球員代號，只留在主機，不貼到留言。
   `reasons` 有任何一項就停，不要硬套：`matchup_table_is_not_the_backup` 對戰表在 2026-12-21 備份之後被寫過；`season_2026_games_incomplete` 2026 完賽場數不是 A 360、C 6、E 4；
   `official_2026_rows_do_not_match` 自算和官方 2026 年度列不同，或官方有打席的配對不是 5,901 組；`game_checks_changed` 缺來源，或逐場核對不符的場次不是恰好已知那 10 場（多、少、消失都算）；`active_hitters_incomplete` 2026 出賽打者少太多打席；`played_on_fetch_day` 官方抓取當天有交手，無法判斷有沒有算進去。
   **套用之前先比演練**：`digest` 要等於 `8546158ba7ef2431f7554ea61f7fd7d802fdfb8fddc9a8859e1e15c8e8b5e434`，`checks.games` 的 2018 年起場數要是 A 2,700、C 48、E 21。
   不同就停在這裡，還沒有寫入任何東西：代表正式庫的逐打席、單場成績或季表和 2026-12-21 備份不同，把兩份 `checks` 的差異交給 PM，查出原因、用新的備份重做演練、核可新的數字之後才能套用。
6. **`apply --expect <plan 的 digest>`**：一筆交易內存快照、建基底、換 2026 年度列、寫回生涯列。記下輸出的 `matchup_base_sha256`，給 `render_policy.py` 用。再跑一次會被拒（`already_applied`）。
7. **核對**：2026-12-21 備份的演練結果是基底 A 32,665、C 1,814、E 953 組，寫回生涯列 A 27,123、C 1,615、E 793 列，2026 年度列 A 8,630、C 167、E 157 列，不顯示生涯對戰的打者 711 人。正式庫應該相同。
   指紋也應該相同：`eb2484f71cbe67e4bacdfe956f731ca589d0f61d940a346e2b332ebb1551bf23`。
   digest 相同而這裡不同：資料已經提交，先不要放授權檔，停下回報；要撤回就照下面的 `restore`。
8. **看頁面**：球員頁與對戰頁各抽幾位，含一位補回季後賽生涯的球員，用一次隊伍篩選。`data_through` 是步驟 1 的三個日期。2026 總冠軍賽第 1 場的報告，「對下一場先發」來源日期變成補正當天、打席變多。做完通知共同協調解除暫停。
9. **把指紋交給每日更新**（可以隔天以後做，要在 2027-03-27 前完成）：還沒做〈首次安裝〉就把指紋交給 #478，由那一次一起安裝。
   已經裝過就要重取映像標籤、帶 `--matchup-base-sha256` 重產授權檔，並換掉所有已啟用的啟用檔（同下面回復的第 1 項）；記憶體門檻照〈首次安裝〉b 的 700 MiB 重量。第一場例行賽的隔天看 `data_through` 有沒有變成開幕日。

**這個時段內做不完、`plan` 被擋又排除不了，或之後執行了 `restore`**：同一時段把說明文字退回去，要授權：

- **先按 `rollback`**：前提是上一次 Deploy 只帶這個 PR。它只能回到上一版；資料庫不倒退，082 的空表留著，舊程式照常跑。中間已經有別的 Deploy，就用下一種。
- **要拖好幾天才能重來**：main 仍含這一版，別的卡一部署就會把說明文字帶上線。開一個 PR 只還原說明文字再部署，位置是 `web/src/components/matchups/pair-card.tsx`、
  `web/src/components/matchups/insight-state.ts`、`web/src/lib/methodology-content.ts`、`src/cpbl/api/routers/players.py` 的來源說明。之後補正做成了再放回來。

**補正會連帶改變兩處畫面**：還沒開打的賽前看點會用補正後的生涯數字多出一個新版本，已開打的不變，`restore` 也一樣，做之前通知 #396；
2026 季後賽報告的「對下一場先發」讀的是 2026 年度列，原本只到 7 月中，補正後含整季，有些配對會從沒有資料變成有數字。

**回復**（都要另外授權；每一條各自一筆交易）。動手前先做完這三件，時間也照上面〈避開其他寫入〉：

1. **停掉新的寫入**：重產授權檔、不給 `--matchup-base-sha256`，換上授權檔與啟用檔（〈每年開季〉步驟 3、4 的做法）。重產會換掉 daily 授權檔的雜湊，所以**現在已啟用的**每一個啟用檔都要換成同一次產出的：
   daily、weekly，以及二軍賽程的 `non-a-results-<年>-writer-go`（它也綁 daily 授權檔）。原本沒放在 `enabled/` 的不要順手放進去，那等於啟用一個還沒核准的發布端。
2. **等已經在跑的結束**：`locks/` 下沒有鎖、沒有 `cpbl393-` 開頭的容器在跑，`pg_stat_activity` 沒有 `application_name='cpbl-jobs'` 的連線。有就等它自己結束，不要終止。
3. **確認回復來源還完整**：工具會先比對補正當下存的收據（快照的列數與指紋、基底的指紋），不同就拒絕，什麼都不寫：`snapshot_changed`、`career_base_changed`、`no_correction_receipt`。
   被拒就停，改用步驟 3、4 留下的備份與匯出檔處理，不要改收據去遷就。執行前另存一份 `cpbl.batter_pitcher_matchups` 單表匯出檔。

| 情況 | 做法 | 回到 |
|---|---|---|
| 每日更新寫壞了 | `reset-daily`：刪 2027 起的年度列、生涯列回到基底；各季場數紀錄留著，資料日期清掉 | 補正剛完成時（更新時間是重設當天，資料日期回到 2026 最後一場） |
| 補正本身要撤回 | `restore`：整張表換回快照，清掉基底、不顯示名單與場數紀錄，畫面不再顯示資料日期；接著照上面處理說明文字 | 補正之前，逐列相同 |
| 程式要撤回 | 剛部署完用 `rollback`，之後用還原 PR 再部署；新表留著不影響舊程式 | 部署前 |

- **`restore` 撤回的是整張主表**：二軍（D）和其他年度在補正之後的任何變動也會一起退回，不只一軍的生涯列。執行前先拿主表和快照逐列比，看補正以外還有哪些變動會被退回；有任何一列就把範圍寫進授權請求。
  不能用 `updated_at` 判斷：同步腳本帶進來的二軍列保留本機的更新時間，可能比補正還早，被刪掉的列也查不到。用上面〈唯讀查詢怎麼送〉的寫法執行；沒有任何輸出列＝沒有其他變動。
  ```sql
  -- 撤回前核對：補正與每日更新以外的列（二軍全部年度、一軍 2025 以前），主表和快照的差異
  BEGIN READ ONLY;
  SELECT year, kind_code,
         count(*) FILTER (WHERE s.hitter_acnt IS NULL) AS added,
         count(*) FILTER (WHERE m.hitter_acnt IS NULL) AS deleted,
         count(*) FILTER (WHERE to_jsonb(m) - 'updated_at' <> to_jsonb(s) - 'updated_at') AS changed,
         count(*) FILTER (WHERE to_jsonb(m) - 'updated_at' = to_jsonb(s) - 'updated_at') AS only_updated_at
  FROM cpbl.batter_pitcher_matchups m
  FULL JOIN cpbl.batter_pitcher_matchups_official_snapshot s USING (year, kind_code, hitter_acnt, pitcher_acnt)
  WHERE (kind_code NOT IN ('A', 'C', 'E') OR year < 2026) AND to_jsonb(m) IS DISTINCT FROM to_jsonb(s)
  GROUP BY year, kind_code ORDER BY year, kind_code;
  ROLLBACK;
  ```
- **`reset-daily` 之後若 `matchups` 組一直關著**：生涯列的更新時間變成重設當天，數字卻只到 2026 季末，2027 交手過的配對可能被標成「隊別未知」，用隊伍篩選時也會漏掉；統計數字不受影響。2027 年內重新啟用、跑過一輪後恢復。
- **跨年之後的 `reset-daily`**：它刪的是 2027 起**全部**年度列，每日更新只補當年，之前各年不會自己回來，生涯也會一直少那幾年。重設後、重新啟用前，從 2027 到今年逐年各跑一次 `season --year <年>`，再用下面的 SQL 核對。
  重設前先跑一次、留下第一段的結果：重算後各年各賽別的組數與打席要和重設前相同（官方更正過的除外）；`pairs` 是 0 而 `games` 不是 0，就是那一年還沒重算。第二段的 `different` 都要是 0。
  只看第二段不夠：少了一整年時，生涯和表內剩下的年度仍然加得起來。
  ```sql
  -- 重設後核對：各年各賽別都回來了，生涯列等於基底加 2027 起各年
  BEGIN READ ONLY;
  SELECT g.year, g.kind_code, g.games, count(m.hitter_acnt) AS pairs, coalesce(sum(m.plate_appearances), 0) AS plate_appearances
  FROM cpbl.batter_pitcher_matchup_season_games g LEFT JOIN cpbl.batter_pitcher_matchups m USING (year, kind_code)
  GROUP BY g.year, g.kind_code, g.games ORDER BY g.year, g.kind_code;
  WITH parts AS (
    SELECT kind_code, hitter_acnt, pitcher_acnt, plate_appearances, at_bats, hits, bb, so FROM cpbl.batter_pitcher_matchup_career_base
    UNION ALL
    SELECT kind_code, hitter_acnt, pitcher_acnt, plate_appearances, at_bats, hits, bb, so FROM cpbl.batter_pitcher_matchups
    WHERE kind_code IN ('A', 'C', 'E') AND year BETWEEN 2027 AND 9998
  ), expected AS (
    SELECT kind_code, hitter_acnt, pitcher_acnt, ROW(sum(plate_appearances), sum(at_bats), sum(hits), sum(bb), sum(so))::text AS total
    FROM parts WHERE hitter_acnt NOT IN (SELECT hitter_acnt FROM cpbl.batter_pitcher_matchup_career_hidden)
    GROUP BY kind_code, hitter_acnt, pitcher_acnt
  ), career AS (
    SELECT kind_code, hitter_acnt, pitcher_acnt, ROW(plate_appearances, at_bats, hits, bb, so)::text AS total
    FROM cpbl.batter_pitcher_matchups WHERE kind_code IN ('A', 'C', 'E') AND year = 9999
  )
  SELECT kind_code, count(*) AS pairs, count(*) FILTER (WHERE e.total IS DISTINCT FROM c.total) AS different
  FROM expected e FULL JOIN career c USING (kind_code, hitter_acnt, pitcher_acnt) GROUP BY kind_code ORDER BY kind_code;
  ROLLBACK;
  ```
- 快照表與收據在 2027 球季結束前不刪。`restore` 之後兩者還在，要再補正一次得先取得授權清空它們。
- **再補正一次也有期限**：只能在 2027 第一場例行賽的資料寫入前做，和第一次的期限相同。過了就停下來找需求方，不要清空快照與收據，也不要套用：核對用的官方季表沒有截止年度，會把 2027 的打席算進去，
  正常的資料也會被擋（`active_hitters_incomplete`），不顯示名單與 digest 也可能和演練不同。
- **官方舊值寫回：程式會擋**。判準是「被寫入的那個資料庫」的生涯基底有沒有資料：補正後有，就不再寫一軍（A、C、E）的對戰列；082 還沒建、還沒補正、或已經 `restore`，就照舊可寫，不用另外開關。二軍（D）一直照舊。

  | 入口 | 補正後的行為 |
  |---|---|
  | `cpbl-scrape-fighting` | 直接拒絕，不連官網，結束碼 78 |
  | `cpbl-refresh-recent` | 略過一軍對戰並記警告，`matchup_rows` 是 0，其他步驟照跑 |
  | `scripts/refresh-cpbl-prod.sh` 帶 `WITH_DETAIL` | 在正式庫那一端判斷：只同步二軍的對戰，印出略過幾列，其他表照同步。Mac 切換後這支一律回 78，走不到這裡 |

  **還擋不到的**：用這一版之前的程式或映像跑上面三個入口；手動下 SQL、把備份或對戰表匯出檔灌回去；補正沒做過的本機庫照舊會被寫（同步時不會帶到正式庫）；
  基底表被整張清空或刪掉時，程式會當成還沒補正而放行。正常操作只有 `restore` 會清空它；不是撤回卻發現基底是空的，先不要跑上面三個入口，停下回報。這時每日更新會因 `matchups_career_base_absent` 停住，可以當作警訊。
  真的被蓋掉時，每日更新只重寫當季有交手的配對，其他列不會自己改正。補救要另外授權：先 `reset-daily`（生涯列全部回到基底），再照上面「跨年之後的 `reset-daily`」逐年重算並核對；
  2026 年度列這兩個指令救不回來，要用備份處理。
- **季後官方才更正**：當年由每日更新自己跟上。跨年後 lane 不再算去年，用 `season --year <年>` 手動重算那一季，不寫的條件和每日更新相同，也比同一份場數紀錄；只收 2027 到今年。2026 以前的更正不會跟上。
  不要在當年的比賽當天晚上手動跑：當天交手的配對會變成「部分證實」，到下次交手才恢復。
- **`matchups_completed_games_decreased` 一直不消**：`games` 的兩個數字是上次與這次的場數。先查是哪一場不見（改期、比分或官方狀態變了），通常等官方資料補回就會自己恢復。
  確定是官方真的撤銷了一場完賽，才在取得授權後把紀錄改成現在的場數；要剛好改到一列，下一輪就會照新的場次寫，資料日期也一起更正：
  ```sql
  UPDATE cpbl.batter_pitcher_matchup_season_games SET games = <這次的場數>, updated_at = now()
  WHERE (year, kind_code, games) = (<年>, '<賽別>', <上次的場數>);
  ```
- **`matchups_games_baseline_absent`**：表內有那一季的年度列，卻沒有場數紀錄，代表那些列不是每日更新寫的，或紀錄被刪了。停，先查誰寫的，不要自己補一個數字。

**已知限制**（隨補正上線）：

1. 滾地、飛球出局：失誤上壘的球型分不出來，年度列約 0.3% 的配對差 1。
2. 揮棒率、滾地球率等 8 個比例欄沒有值；2026 年度列原本的值只留在快照表。
3. 官方沒列出的配對只含 2018 年起的交手。顯示中的 2026 打者例行賽總共最多少 4 個打席；季後賽沒有總數可以核對。
4. 2018–2025 有 10 場逐打席和官方單場成績不符。沾到又有官方列的配對照用官方數字；沒有官方列的用自算，可能差 1 個打席。
5. 雙方都在 2018 年前就出賽、又有官方列的配對，官方當時有沒有漏記看不出來。
6. 一組代打的打席，官方對戰頁記給被換下的打者；這裡依官方單場成績記給代打者，和官網對戰頁差 1 個打席。
7. 4 位 2026 打者的例行賽合計和官方季表差 1 到 4 個打席（−4、−1、−1、+1）。
8. 711 位打者不顯示生涯對戰（現在本來就沒有），回鍋後只有年度列。
9. 2018 年前就出賽的打者，季後賽的生涯合計沒有總數可以核對；投手那一側的生涯清單沒有另外檢查完整性。
10. 二軍對戰停在 2026-09-29，不顯示。
11. 官網列出、但沒有完成任何打席的配對不顯示。
12. 總冠軍決勝場打完隔天一軍就收官，其他組不再補那一場的逐打席。若當時還沒入庫，`matchups` 組會每天回報 `matchups_source_missing`，該年總冠軍的年度列與生涯列少那一場；
    跨年後 `season --year` 也會因同樣的條件被拒。要有人把那一場的逐打席補進來才會算進去。
13. 保留賽要等官方標示完賽才整場計入。等待中的場次列在結果的 `not_final`；官方一直沒有改成完賽，那一場就一直不計入，不算失敗、不回 69。
    `not_final` 只列看得出打過的：任一隊有得分、或官方已標完賽卻沒有日期。沒有得分的（例如 0:0 時中止）和延賽、沒打的預留場次分不開，不列。

### 開季切回（#392）：執行者取得需求方授權後，一條指令切回賽季中

不自動切回（需求方裁定 #9／#12）。執行者在開幕前一天（2027 年是 03-26）取得需求方授權後執行：先備份，再 `apply`，讀回後看首頁。切回只影響首頁：新球季第一場比賽的資料進站前，首頁要顯示「賽季中」還是「球季結束」。
VPS 的賽季寫入 lane 不需要切回，第一場完賽列進庫後自動解除收官。

**現行做法（Mac 排程停用之後）**：只用工具的 `remote` 內部入口寫正式庫。`apply`（整條）與 `revoke`（整條）會經過 `refresh-cpbl-prod.sh`，
在 Mac 上一律回 78，`CPBL_MAC_RESCUE=1` 也不放行（#517）。不要為此拿掉守衛：這支腳本會呼叫 `migrate()`，在正式庫不得執行（理由見〈新球季冠軍自動補列（#469）〉）。

```bash
# 第一次要先建表：備份後，只對正式庫套這一支（CREATE TABLE IF NOT EXISTS，可重複執行）
#   migrations/080_season_reopen.sql
# <psql> 是能連正式庫、從標準輸入讀腳本的 psql 指令；--rows 填剛結束的那一季
python -m cpbl.season_reopen remote --action apply  --rows major:<上季>,farm:<上季> --target-psql "<psql>"
python -m cpbl.season_reopen remote --action revoke --rows major:<上季>,farm:<上季> --target-psql "<psql>"   # 撤銷
```

驗證：正式站 `GET /api/v1/daily/summary` 的 `season_close.major.closed=false`、`override="reopened"`。重跑結果相同。

| 原工具的步驟 | 現況 | 現在怎麼做 |
|---|---|---|
| 1 讀本機庫算計畫 | Mac 排程已停，本機資料過期 | 不用；直接指定 `--rows` |
| 2 寫正式站（經 `refresh-cpbl-prod.sh`） | 在 Mac 上一律回 78，救援變數也不放行 | 改用 `remote` |
| 3 寫本機庫 | 沒有排程讀它 | 不做 |
| 4 恢復兩個先發旗標 | Mac 晚間鏈已停，沒有執行者 | 不做 |
| 5 驗證 | 正式站那一半仍適用 | 照做 |
| VPS lane | 自動解除 | 不需動作 |
| 年度授權、生涯結轉、賽程匯入 | 工具沒有涵蓋 | 見上一節〈每年開季〉 |

- **失效規則**：紀錄只對「被切回的那一季」有效——該軍新球季例行賽第一場完賽後最新球季前進，舊紀錄自然失效，下一季台灣大賽／二軍總冠軍賽決勝時照常收官。⛔ 不需要清除；指定舊季的查詢（月曆、`?season=`）維持歷史值。
- **revoke**：把指定球季的紀錄填 `revoked_at`（列保留成歷史），回到 #391 推導。
- **退出碼**：0 成功 · 64 參數錯 · 69 正式站尚無表 · 71 讀回不符 · 72 正式站 psql／ssh 失敗。
- **與逃生閥的關係**：`CPBL_SEASON_CLOSE=open` 仍在切回紀錄之後套用（env 讀到即回未收官）；`DAILY_FORCE_FULL=1` 不變。切回工具不刪 `cpbl.games`、不改 #391 判準（只寫 `cpbl.season_reopen`）。
- 不帶子命令只印計畫（零寫入）；它讀的是本機庫，資料過期時不可當成正式站的狀態。

### 官方 box 逐投手快照：每週深度重抓近 30 天（DATA-BOX-REVISION-SNAPSHOT1）

`cpbl.box_pitching_revisions`（append-only、與**該場該投手最近一次觀測**比較的內容
雜湊去重——**不是全域去重**，見下方 BOX-REVISION-R1-001）記錄每次抓 box 時逐投手的
outs／runs／earned_runs，讓「官方賽後修正判決」vs「livelog 漏記」從不可證偽變成可量測
（源起 #107 ML-PITCHER-ER-REBUILD1 spec 基線 §7.6「假設(c)不可證偽」；該研究文件
在其他分支進行中，本卡不碰）。每日窗只重抓 `[昨天,今天]`
2 天，一場比賽被抓過一次後不會再被自動排程碰到；本排程每週把**近 30 天已完成場**的
box 重抓一次，讓 30 天內的修正收斂進快照。**30 天是保守選擇、不是量測結果**——目前不知
道官方改判的延遲分布（那正是本卡要累積出來的資料），累積出第一批 `days_since_game`
分布後應回頭檢視這個窗要不要調整（見 `run_refresh_box_deep` 模組 docstring）。

**本排程已停用（#393）**：登記表是 `expected_installed: false`，以下是停用前的做法。

與每日窗完全分開，不改 `_incremental_detail` 的 2 天窗邏輯；獨立 CLI
（`cpbl-refresh-box-deep`）+ 獨立 launchd job + 獨立狀態檔，落地方式比照上一節的
逐球每週全季重跑：共用 refresh lock 且**忙碌即跳過**、失敗**不自動重試**（下週用同一個
「近 30 天」窗從頭跑，不需要斷點續傳）、排在休兵日並與 weekly-game-pitches.sh 錯開（降低撞期整週跳過的機率；
時刻與理由見 `docs/SCHEDULE_TIMELINE.md` §1.3）。

```bash
ln -sf "$PWD/scripts/com.cpbl.weekly-box-revisions.plist" ~/Library/LaunchAgents/com.cpbl.weekly-box-revisions.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cpbl.weekly-box-revisions.plist
launchctl kickstart -k gui/$(id -u)/com.cpbl.weekly-box-revisions   # 立即測跑
cat logs/last-weekly-box-revisions.json                              # 狀態（ok/skipped/failed）
```

實測成本（2026-08-08，本機真實跑 `cpbl-refresh-box-deep 2026 A 2` 與
`... D 2`，非估算）：Playwright 瀏覽器啟動 ~7–9 秒（每次 CLI 呼叫各付一次）＋每場
~1.4 秒（`--delay 1.2` 的請求間隔＋實際請求耗時），4 場 A 級耗時 14.2 秒、4 場 D 級
11.1 秒；同窗重跑驗證冪等（79 列不變、`seen_count` 遞增）。今日量測近 30 天窗
A=50 場、D=38 場，線性外推整週實跑約 **2–2.5 分鐘**（≈139 秒）——這是外推不是實測整窗，
且會隨球季推進而變。

**這個機制目前只能看見「近 30 天內」的修正**：30 天以外發生的官方改判不會被本快照觀測到
（歷史場次亦無回溯快照，只有部署日起才開始累積）。

**BOX-REVISION-R1-001（跨家族查核 2026-08-08，已修，migration 072）**：071 原本的
`UNIQUE(year, kind_code, game_sno, pitcher_acnt, content_hash)` 是**全域**內容去重，
不是「與最近一次觀測比較」。後果是 A→B→A 這種回改（聯盟推翻後又推翻回來，或抓取
瞬間看到中間態）——第三次觀測的 content_hash 會撞回第一次那列，只被當成「重複」
+seen_count，B→A 這次真實發生的改判會直接從快照消失，`pitcher_er_revision_report()`
答不出「改過幾次」。已改為「只與該 (year, kind_code, game_sno, pitcher_acnt) 最近
一次觀測比較」，冪等改由 `record_box_pitching_revisions()` 的寫入邏輯保證（INSERT
... WHERE NOT EXISTS 最近一列同 hash）。既有 79 筆快照（修法前寫入）逐一查過：
每個 (year,kind_code,game_sno,pitcher_acnt) 都只有 1 列，尚未出現過第 2 版，
更談不上 A→B→A——這批資料只累積了不到一天，改判需要時間發生，故確認沒有已經
遺失的回改事件。

**BOX-REVISION-R2-001（跨家族查核 2026-08-08，已修）**：R1-001 修完後的第一版
docstring 曾宣稱「只有兩個呼叫端、都受同一把 refresh lock 互斥保護」——這句話
是錯的，查核在 `run_scrape_gamelog.py`（手動 `cpbl-scrape-gamelog <year>` CLI）
找到第三個完全沒鎖的呼叫端。完整盤點：`cpbl_gamelog.scrape_gamelogs` 有 3 個
呼叫點在 `run_refresh_recent.py`（同一 process，受 `scrape-daily.sh` 的
`/private/tmp/cpbl-analytics-refresh.lock` 保護）、1 個在 `run_refresh_box_deep.py`
（週深度重抓，受 `weekly-box-revisions.sh` 的同一把 lock 保護）、1 個在
`run_scrape_gamelog.py`（手動全季回填 CLI，**沒有 lock**）。「讀最近列→決定
INSERT/UPDATE」本身不是原子操作，UNIQUE 約束拿掉後這段完全依賴呼叫端自律——
而呼叫端盤點剛剛才錯過一次，不該把正確性建立在「記得幫每個新呼叫端上鎖」這件
事上。已改為在 `record_box_pitching_revisions()` 內對每個 PK 取
`pg_advisory_xact_lock`（雜湊 `year:kind_code:game_sno:pitcher_acnt` 當 key），
把整段序列化——用 advisory lock 而非 `SELECT ... FOR UPDATE`，是為了不用另外
處理「這個 PK 第一次寫入、還沒有列可鎖」的邊界（advisory lock 鎖的是任意 key，
不需要先有列存在）。正確性因此不再依賴呼叫端盤點是否完整；下次有人加第四個
呼叫端，就算又忘記上鎖，advisory lock 一樣會保護。

**BOX-REVISION-R2-002（跨家族查核 2026-08-08，non-blocking，已揭露）**：
`pitcher_er_revision_report()` 的回傳型別從 `list[dict]` 改成 `dict[str, Any]`
（`{"revisions": [...], "caveat": ...}`）——這是**破壞性回傳契約變更**，不是「單純
新增 caveat 欄位」。截至本卡交付當下，repo 內唯一消費者是測試檔（已同步）；未來
新 consumer 須讀 `result["revisions"]`。

> **零觀測不代表官方沒有改判**（BOX-REVISION-R1-002）：這份資料只涵蓋（1）部署本
> 功能之後才抓到的場次（2018–2026 既有歷史場次無回溯快照）且（2）目前抓取窗口內
> （每日近 2 天、週深度重抓近 30 天）實際觀測到的版本。官方改判的真實發生率未知，
> 30 天以外或部署前發生的修正即使真的存在也不會出現在這裡——**查不到修正只代表
> 「這個窗口沒看到」，不能當作「沒有發生過」的證據**。這句話同時寫進
> `pitcher_er_revision_report()` 的回傳值（`caveat` 欄位），讀數字的人不必回頭
> 翻這份文件才知道限制在哪。

### 逐球 TrackMan：抓取維度 flag 與每週全季重跑（INGEST-GAME-TM-REFACTOR1-G4 Phase A）

refresh 鏈的逐球抓取維度由 `CPBL_PITCH_INGEST` 控制（pydantic-settings）：

| 值 | 路徑 | 請求量 | 用途 |
|---|---|---|---|
| `game`（預設） | 單場 API `/api/proxy/v1/games/{y}-{k}-{sno}` | 每場 1 請求 | 正式路徑；不受球員名冊異動的 acnt 對帳漏損 |
| `pitcher` | 逐投手 logs `/api/proxy/v1/players/logs` | 每投手 1 請求 | **回滾**路徑（紅線 5 觸發時使用） |

值打錯會在啟動時直接拋 `ValidationError`（Literal 型別）——回滾控制桿不得靜默落回預設，
否則「已回退」的宣稱不成立。兩條路徑共用同一組落後場判準（`_lagging_pitch_games`）、
同一 pure parser 與同一冪等 UPSERT，切換只改請求維度、不改入庫語意。

`_lagging_pitch_games` 的**設備判準是近期感知**：某球場最近 **10** 場完成場中至少一場達
`pitches >= 50 AND tracked >= pitches * 0.80`。這兩個常數是**需求方 2026-08-04 裁定的營運
政策**（非資料推導），改動須先有需求方 event——`tests/test_refresh_pitch_ingest.py` 有
字面 pin 住，改了會紅。舊的「本季曾達」判準是 recency-blind 的，已被實測推翻
（大巨蛋 2026-03 覆蓋 98.4%、06-02 起連續全零，舊判準會讓它永久通過而被每日重抓）。

**每週全季重跑**（`scripts/weekly-game-pitches.sh`；時刻見 `docs/SCHEDULE_TIMELINE.md` §1.2）：官方可在任何時點做賽後
修正，每日增量只看近幾天窗口不會回頭，故每週把全季完成場重跑一次使修正最遲七天內收斂。
排程失敗**不得中斷每日 refresh**，落地方式三層：獨立 launchd job 與狀態檔（每日鏈不讀）、
共用 refresh lock 且**忙碌即跳過**（不等待不搶佔）、排在休兵日且遠離每日鏈。

**安裝現況**：已停用（#393），`scripts/schedule-registry.json` 是 `expected_installed: false`；正式站的逐球週跑改由 VPS 的
`cpbl393-vps-weekly-pitches.timer` 執行。下面的安裝指令只供回復。忙碌跳過時 **exit 75**（不是 0，launchd 才分得出跳過與成功）；
每次執行寫 `logs/schedule-history/com.cpbl.weekly-game-pitches.jsonl`。

```bash
ln -sf "$PWD/scripts/com.cpbl.weekly-game-pitches.plist" ~/Library/LaunchAgents/com.cpbl.weekly-game-pitches.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cpbl.weekly-game-pitches.plist
launchctl kickstart -k gui/$(id -u)/com.cpbl.weekly-game-pitches   # 立即測跑
cat logs/last-weekly-pitches.json                                  # 狀態（ok/skipped/failed）
```

**凍結例外清單**（`cpbl_pitch_tracking.FROZEN_GAMES`）：經三方比對證實**兩支官方端點
互相矛盾且單場 API 為較差來源**的場次，由需求方逐場核入；凍結場次**任何寫入路徑都跳過
不寫**（增量、每週全季重跑、手動 CLI、logs 回退路徑皆然）。fail-closed 為雙層——
`_upsert` 在唯一寫入口過濾，`scrape_game_pitches` 另外連請求都不發。

首例 `2026-D-180`（07-30 澄清湖）：logs 端點現值 vs 正式表 0/109 不一致（排除正式表過期）、
vs 單場 API 100/100 不一致，且單場 API 全 105 列缺 `PitchTag`、軌跡係數全異、少 4 列。

> ⚠️ **執行者／AI 不得自行擴充此清單**。新增一律需求方明示核入並留 event，且必須先有
> 三方比對證據證明單場 API 較差——「兩邊不一樣」本身不是核入理由。
> 兩向端對端測試見 `tests/test_refresh_pitch_ingest.py`（清單外照常寫、清單內任何路徑都不觸碰）。

### 同步流程（本機 → 生產；Mac 已停用）

**Mac 不再同步正式站（#517）**。正式資料由 VPS／樹莓派寫入（#393），Mac 的本機庫是舊資料。
在 Mac 上執行 `scripts/refresh-cpbl-prod.sh` 會在連線、備份、寫入之前回 78；不需要 `mac-jobs-disabled` 標記，`CPBL_MAC_RESCUE=1` 也不放行。
唯一例外是季後 32 人名單 `ROSTER_ONLY=1`，每次都要需求方授權（見〈季後 32 人資格名單〉）。
要恢復由 Mac 寫入，先看 [`ops/jobs/CUTOVER.md`](../ops/jobs/CUTOVER.md)〈生效、回復與未驗〉。

以下是停用前的整條同步做法，保留供回復與對照；其中正式庫備份的還原方式仍適用。

每日同步採逐表冪等 upsert，且只動 `cpbl` schema；禁止在 VPS 爬官網。標準入口已內建
production 備份、gzip 完整性檢查、migration、upsert、模型重建，以及真實賽事指標與本機
對帳。只有 `/api/info.metrics.last_game_date` 與 `season_games_completed` 都吻合後才寫入
`prod-sync` refresh marker，最後再檢查 `/api/info.metrics.last_refresh` 的 15 分鐘 freshness gate：

```bash
SKIP_SCRAPE=1 WITH_DETAIL=1 scripts/refresh-cpbl-prod.sh   # 在 Mac 上會回 78
```

每次執行都會先在
`~/Library/Application Support/cpbl-analytics/backups/cpbl-prod-YYYYMMDD-HHMMSS-<pid>.sql.gz`
產生完整備份，驗證後才晉升，預設保留最近 7 份（可用 `BACKUP_DIR`／`BACKUP_KEEP` 覆蓋）；
看見「已驗證備份」前不得進 production migration。回復時只還原該 `cpbl` schema 備份，
不碰主站其他 schema：

```bash
gunzip -c "$HOME/Library/Application Support/cpbl-analytics/backups/cpbl-prod-<timestamp>-<pid>.sql.gz" | \
  ssh root@45.76.100.29 \
  'cd /opt/personal-website && set -a && . ./.env && docker exec -i prod_pg psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME"'
```

production migration 只由 CPBL 部署執行（§7.3）：在新版映像的一次性容器內，只跑這次新增的檔。local main 已有新 migration、
正式站還沒部署時，先停止同步並完成部署，不得跳過 migration 或臨時改 DB。

> **#357 `game_livelog_extra`（migration 079）**：本機寫入端每場先刪後寫；它是本機衍生、
> 正式站無獨立 writer。2026-10 當時的上線順序（紀錄，不是現行步驟；現行見 §7.3）：本機先套 079 → 合併 → **下一次每日鏈前完成主站部署**
> → 部署成功後主 checkout 才跟上 main（主 checkout 一跟上，寫入端就寫附加表；正式站的表要等
> 已部署映像在同步時建立）。同步：完整鏈（WITH_DETAIL）在 `game_livelog` 之後以 `mirror_table`
> 整表鏡像（`sync_livelog_extra`）；本機 0 列時略過、**不清空 prod**（本機刻意清空要人工處理）；
> 目標場模式（POSTSEASON_BOXPA_ONLY）不含本表，附加列等下一次完整鏈。

---

## 4. CLI 速查（`uv run <cmd>`；皆冪等 UPSERT）

| 指令 | 做什麼 | 何時用 |
|---|---|---|
| `cpbl-backfill` | migrate + opendata 逐年回填(1990–2024) | 初始化 / 改 migration 後 |
| `cpbl-backfill-season <year>` | 官方 teamscore 回填某年 season 彙總(opendata 未涵蓋年) | 補新年度季彙總 |
| `cpbl-scrape-games <from> <to>` | 逐場賽程/比分/先發/勝敗投(A 例行+C 總冠軍+E 季後) | 補當季比分（**逐打席的前提**）；重抓 1991 或 2012 年會蓋回兩場已更正的比分，抓完要重套 `migrations/083_early_tie_corrections.sql`（#90） |
| `cpbl-scrape-gamelog [year]` | 每場逐局比分 + 逐打席事件流(box/getlive)；同號非主列（結束標記等）寫 `game_livelog_extra`（#357，見 GLOSSARY「同號多筆」） | 補賽況頁資料；需比分先就緒 |
| `cpbl-check-livelog [--year] [--kind] [--raw-dir [--sha256sums]] [--require-verifiable]` | 唯讀兩支檢查：每場最後事件非結束標記（結束標記自佔事件號且有原文證據者豁免）、主表＋附加表＝原文帶事件號列數；違反回 1 | #357 回補前後取證；每日鏈只對當次寫入場次跑同一檢查 |
| `cpbl-replay-livelog-extra --raw-dir DIR [--sha256sums S] [--ledger L] [--apply --restore-out R]` | 用已存 www 原文只補被吃掉的同號列；**預設 dry-run**；逐場三態前態判定（舊態整列比對、整列改寫），不符不寫；寫前存復原檔 | #357 WP5 回補（需授權與 `db:local` 租用） |
| `cpbl-refresh-box-deep [year] [kind] [days_back] [--delay]` | 深度重抓近 N 天（預設 30）已完成場的 box（等同對該窗重跑 `scrape_gamelogs`）；**只寫**逐投手 append-only 快照 `cpbl.box_pitching_revisions`（既有表照常冪等 UPSERT，非本卡新增行為） | DATA-BOX-REVISION-SNAPSHOT1 深度層：每日窗只看昨/今 2 天，一場抓過一次後不會再被自動排程碰到；每週跑一次收斂近 N 天內的官方賽後修正 |
| `cpbl-scrape-stats <from> <to>` | 投打進階 + 團隊累計(ERA/WHIP/K9/OPS…) | 當季累計刷新 |
| `cpbl-scrape-standings <year>` | 官方戰績(含上下半季/勝差/H2H/近十場) | 戰績刷新 |
| `cpbl-scrape-pitches [delay]` | 逐球 TrackMan（**投手中心** logs API，全投手→自動涵蓋所有場次）；**現行每日 refresh 的唯一正式 writer** | 逐球刷新 |
| `cpbl-scrape-game-pitches [year] [kind] [snos…\|近N天]` | 逐球 TrackMan（**比賽中心**，單場 API `/games/{y}-{k}-{sno}` 的 LiveLog；與 logs 路徑共用 pure parser、冪等對接同表）；一場一請求、免名冊、實測 ~88% 少請求 | INGEST-GAME-TM-REFACTOR1 Gate 1-2 落地；**尚未切為 refresh 正式路徑**（Gate 3 shadow／Gate 4 cutover 待做） |
| `cpbl-shadow-game-tm [year] [kind] [window_days]` / `--report` | Gate 3 shadow harness：抓賽程 shadow（`games/schedule`，GameStatus 分桶）+ 只對 FINISHED 場打單場 API，寫隔離 `cpbl.game_tm_shadow_*` 表並唯讀對帳正式 `pitch_tracking`；`--report` 只印最近一次 run 摘要 | 14 天觀測窗期間每日手動跑；**不寫** `cpbl.pitch_tracking`、不影響正式 refresh |
| `cpbl-live-worker [--once]` | stats 單場 API → Redis canonical snapshot；集中式 lock／kill switch／adaptive polling | **已 production cutover（2026-07-30）**，生產以 `prod_cpbl_live_worker` 常駐；碼內預設 `LIVE_GAME_WORKER_ENABLED=false`，本機須顯式開啟 |
| `cpbl-scrape-advanced` | 官方進階 + 官方 PR(stats.cpbl) | 進階數據刷新 |
| `cpbl-scrape-detail` / `cpbl-scrape-fighting` | 選手對戰各隊/分項 / 投打對決 | **分項/vs各隊已改重算停爬**（見 build-splits）；detail 僅剩季後 C/E 生涯補抓、fighting 是補正前的官方來源，補正過的資料庫會直接拒絕（結束碼 78） |
| `cpbl-refresh-recent [fast]` | 抓昨天/今天：games+累計+(增量)對戰/逐球 + **重算分項寫回**，寫 `refresh_log` | 每日增量（本機跑）。投打對戰補正過的資料庫：略過一軍對戰（官方舊值），其他步驟照跑 |
| `cpbl-build-splits [year] [kinds]` | **重算**本季 splits+vs各隊四表並寫回 + 生涯(base+本季)（純 DB 不爬，**生產可自跑**） | 已含於 refresh；手動重建分項 |
| `cpbl-anchor-career <season> <csv_dir>` | 錨定生涯基底（官方生涯−官方本季同刻相減，一次性/重錨） | 只在需要重錨時用；跨年結轉改用 `python -m cpbl.ingest.career_rollover`（〈每年開季〉） |
| `cpbl-ingest-editorial` | 私有 Google Sheet → 嚴格驗證 → append-only 編輯內容 revisions（公開 API 仍唯讀） | **暫停（2026-07-19）**：不得執行 ingest 或 production migration；待其他項目完成後重新規劃。歷史契約見 [`EDITORIAL_DATA_PIPELINE.md`](EDITORIAL_DATA_PIPELINE.md)。 |
| `cpbl-verify-splits [year] [kind]` | 分項重算 vs 官方爬值逐格對照 harness | 只對「新爬的官方值」有意義（寫回後即自比） |
| `cpbl-build-championships` | 先依收官判定補缺的新球季冠軍列（#469，只新增），再由 `championships` canonical dataset 決定冠軍→標該年一軍球員+總教練（物化 `championship_members`，純 DB 不爬）。**會先 `migrate()`：⛔ 不得用在正式庫** | 本機改冠軍資料／成員邏輯後（已含於 refresh-recent） |
| `cpbl-champion-autofill` | 收官判定 decided 且冠軍表缺該年才補列，補了才重建成員；**不 migrate**；印 JSON、錯誤退出碼 1（#469，見 §3） | 正式站由 VPS timer 每日在 `prod_cpbl_api` 內執行 |
| `cpbl-build-features` | 賽果預測特徵表(leakage-safe) | 改賽果特徵後 |
| `cpbl-roster {preview,submit,annotate,show,import-official-population}` | 季後 32 人資格名單：解析→預覽→帶 `--confirm-hash` 的單交易提交；**insert-only、提交後不可變**（不是 UPSERT） | 需求方貼官方名單後（見 §3「季後 32 人資格名單」） |
| `cpbl-train` | 成績預測訓練+回測（**需 LightGBM → 容器內跑**） | 改成績模型/特徵後 |

**補多天缺口的正確順序**（`refresh-recent` 只補昨/今，補不了更早）：
`cpbl-scrape-games 2026 2026` → `cpbl-scrape-gamelog 2026` → `cpbl-scrape-stats 2026 2026` → `cpbl-scrape-standings 2026` → `cpbl-scrape-pitches` →（同步見 §3）。

### macOS LightGBM
host 缺 `libomp.dylib`。**勿 `brew install libomp` 污染 host**；需 LightGBM 的步驟（`cpbl-train`）在容器內跑：`docker compose run --rm api cpbl-train`。`backfill`/爬蟲不需 LightGBM，host 直接跑。

---

## 5. API 地圖（FastAPI，唯讀；`src/cpbl/api/`）

`main.py` 只做 app 組裝；路由按領域拆在 `routers/`（info/projections/leaders/outcome/standings/players/games/ability/tracking/trend/teams），共用工具在 `helpers.py`（局數換算等純函式）與 `rows.py`（跨路由季成績列 SQL）。新端點加進對應 router 後，記得更新 `tests/test_route_snapshot.py` 的 EXPECTED。

| 群組 | 端點 |
|---|---|
| 契約/健康 | `/api/info`（主站 InfoPoller，**永不拋錯**）、`/healthz` |
| 成績預測 | `/api/v1/projections/batting`、`/season/batting-leaders`、`/season/pitching-leaders`、`/season/fielding` |
| 賽果預測 | `/outcome/pregame`、`/outcome/pregame/serving`、`/outcome/pregame/backtest`、`/outcome/backtest`、`/outcome/plate-appearance`（舊探索器的 features／evaluate／teams／matchups／simulate 已於 #405 移除） |
| 戰績 | `/season/standings`、`/standings` |
| 球員頁 | `/players/{id}/batting|pitching|season|profile|fielding|vs-team|splits|matchups|advanced|discipline|arsenal|pitch-mix|trend`、`/players/roster`、`/matchups` |
| 賽況 | `/games/recent`、`/games/{sno}/live`（含 records/batter_avg/has_tracking/tracking） |
| 紀錄室 | `/records`、`/records/championships`、`/records/postseason`、`/records/team` |

**資料有沒有跟上，看這幾欄（#477）**

- `/api/info` 的 `prod_sync_stalled`：有一軍場次（例行賽與季後）過了隔天中午還沒有賽果時為 `true`；`results_pending_games` 是場數，`results_pending_list` 是哪幾場（球季、賽別、場號、日期、隊名），`results_checked_at` 是判定的時刻。延賽、保留、系列分勝負後取消的場次不算。只看最近 30 天。
- 這四欄同時出現或同時不出現。查不到、或資料庫沒有任何賽程時都不出現，端點仍回 200；背景查詢連續失敗時沿用上一份結果最多 5 分鐘，之後四欄拿掉、`status` 變 `maintenance`。所以「清單是空的」就是算過、一場都不缺；「沒有清單」是不知道。
- 缺不缺只在這裡判定。schedule-watchdog 與 GitHub 的 `Results check` 都讀這幾欄，不要在別處再寫一份判準。
- `/api/info` 的 `prod_sync_last_at`、`prod_sync_age_hours`：來自 `refresh_log` 的 `prod-sync` 成功標記。
- `/api/info` 的 `last_refresh`：`refresh_log` 所有成功列（不限 scope）的最大時間。`/api/v1/daily/summary` 的 `freshness.last_refresh`：`refresh_log` 最新一列（不限 scope，含失敗）。
- 上面這幾欄在 2026-12-27 實測都是同一筆 2026-10-30 的 `prod-sync`：VPS 與樹莓派的更新沒有寫正式庫的這張表。不能拿來判斷新舊，首頁不顯示。
- `/api/v1/daily/summary` 的 `freshness.coverage`：首頁用這一格，沒有中午的寬限，當晚確認打完還沒入庫就會提示。`status` 是 `unknown`（官方狀態查不到，無法確認）時首頁不提示，要從 API 看。
- 這些欄位只看得到缺賽果。逐球、打席、分項、進階數據、SABR、二軍停更都看不出來。

### 本季 [current season]（#490）

- **唯一規則在 `src/cpbl/api/season.py`**：一軍例行賽（`kind_code='A'`）某年的首場日到了（台北日期）才換到那一年；首場日＝該年
  `game_date`／`orig_date` 中最早的一天。賽程匯入、熱身賽、二軍先開打都不會切換。⛔ API 與前端不得用今天的年份當本季。
- **更新**：首場日由 `/api/info` 的背景重算每 60 秒讀進記憶體；每次請求只比對日期（不查庫），所以開幕日 00:00 直接切、不用重啟。
- **使用**：端點預設值寫 `Query(default_factory=current_season)`（`tests/test_default_season_routes_490.py` 會擋 import 時固定的年份）；前端讀
  `/api/v1/seasons` 的 `current_season`（`web/src/lib/season-scope.ts`），⛔ 不用 `years[0]`。
- **指定 2026 的來源不隨本季變**：`rows.py` 對 2026 起的一軍一律讀 `*_current`，⛔ 新球季寫入不得清掉舊年份的列。
- **切換後多久一致**：API 立即；server 頁下一次請求（快取鍵含本季，web 行程記 60 秒、台北換日即作廢）；瀏覽器取數的頁重新載入；
  `/api/info` 約 60 秒；已開著的分頁不會自動變。當天才匯入或更正首場日時，API 與 web 各再加最多約 60 秒（池忙時 API 的更新會延後，沒有上限）。
  球員頁例外：切換範圍、頁籤、身分或層級，或改投打對決條件時，會重新確認本季，換季就整頁一起換；閒置畫面仍不自動變（#478）。
  已知限制（需求方接受，#478）：開幕日前已開著的球員頁，跨過 00:00 後繼續操作，年份確認回來前可能短暫把上一季成績顯示在新年份標題下，
  投打對決的對手人數與涵蓋資訊也可能短暫是舊條件的，重新整理即正常；換季後查無球員時可能保留舊的球隊或守位，要重新整理。
- **`X-Cpbl-Season` 標頭**：值是「回答這個請求的 API 行程當時的本季」，⛔ 不保證內容屬於那一季，不能單獨拿來判斷切換完成：
  `/api/info` 的內容是快照，00:00 後可能標頭已是新球季、`metrics.current_season` 還是舊的；明確指定歷史年份時標頭仍是本季；
  內容也可能是切換前後重算的舊快取（下方已接受風險 2）；未處理的 500 不一定有標頭。
- **web 共用快取**（`web/src/lib/api-cache.ts`）：只存標頭與快取鍵本季相同的成功回應；標頭不同或沒有標頭時照常顯示、不存。這擋的是多個 API
  行程（部署新舊容器交替等）回不同年份，擋不住標頭相符但內容錯季的情況。
- **新版 web 配沒有標頭的舊版 API**（#490 第一次部署，或只把 API 退回舊版）：這段期間 web 共用快取不寫入新內容，但不等於每次開頁都打 API：
  - 沒有同鍵的舊內容（第一次部署時鍵的格式是新的，都屬這種）：每次開頁都向 API 取，屬預期。
  - 已有同鍵的內容（只退 API 時可能有）：沒過期就直接命中、不打 API；過期後照樣先回舊內容，背景重取因為沒有標頭而存不進去，
    所以會一直回舊內容，到 API 恢復標頭後重取成功為止（讀碼，未實測）。web log 此時可能有 `season mismatch`，是預期的。
  - API 換回有標頭的版本後，不用清快取或重啟 web，但要**標頭與鍵的本季相同**才會寫入、之後才共用。web 行程的本季最多記 60 秒，
    剛換版或正在切季時可能暫時不符；一直不符就比對 `/api/v1/seasons` 的 `current_season` 與該回應的標頭。
- **故障行為**：讀不到庫 → 沿用上次的首場日；啟動後從未讀到（log「尚未讀到任何一軍首場日」）→ 台北 1–3 月取去年、4 月起取今年，讀到就改正。
  前端單獨取不到年度端點時：對戰頁年度範圍用 2026，季後賽頁省略年份由端點決定，不依日期推定。首場日前賽程沒進正式站 → 停在去年，匯入後約 60 秒自動切。
- **延賽**：開幕日全延仍算已開幕：保留 `orig_date` 時重啟也不變；沒保留時，開幕日當天讀過賽程的行程維持新球季，重啟後會回到去年，直到新日期。
- **開季前宣布延後開幕**：要在原定日前更正賽程列（含 `orig_date`），否則會在舊日期切換並鎖定。若更正趕在 00:00 前但 API 還沒重讀，
  會先切到新球季，之後成功讀到更正後的賽程才改回，而且依本季決定的內容可能較晚才對（下方已接受風險 2）。
- **⛔ 開幕日前後半夜不要改一軍賽程**：前一晚到開幕日清晨不匯入、不更正 `kind_code='A'` 的列；要改就提早在前一天白天改完。
  下面兩項風險都由這段時間的更正引起。
- **已接受的風險**（需求方 2026-12-22 裁定，不修：[第 1 項](https://github.com/ruan6047/cpbl-analytics/issues/490#issuecomment-7946809621)、
  [第 2 項](https://github.com/ruan6047/cpbl-analytics/issues/490#issuecomment-7947404555)）：
  1. 開幕日全部延賽、賽程沒留原定日期，而且 API 從 00:00 到改期前一次都沒讀到資料庫：沒重啟的行程也可能從新球季退回去年，直到新日期。
  2. 開幕日午夜前後才更正一軍賽程：**任何依本季決定內容的 API 回應與頁面**都可能暫時是錯的球季，各處也可能不一致。例如年份選單
     （`/api/v1/seasons`）仍以新球季為本季；球隊頁現役名單（`/api/v1/teams/{code}/players` 的 `roster`）出現新球季人員，或一軍名單變空。
     持續時間沒有實測。看到時回報處理：公開回應沒辦法單獨證明 API 已重讀賽程；重啟 API 要另取授權。
- **開幕日檢查**：看內容、不看標頭：`/api/info` 的 `metrics.current_season` 與 `/api/v1/seasons` 的 `current_season` 都是新球季；戰績、排行在首場完賽前是空的，屬正常。

### 連續無自責分局數 contract（`/records/earned-run-free-streak`：端點已於 #443 下線，演算法由對帳腳本沿用）

- **不是「連續無失分」**：失誤造成的非自責失分不中斷本指標。前端文案必須帶「自責」二字，
  回應的 `note` 是該說明的單一來源。實例：呂彥青 2026-07-26 時點無自責分 28.1 局、無失分僅 9.0 局。
- 自責分一律讀官方 `pitching_gamelog.earned_runs`，**專案不重建自責分**（規則 9.16 不可行，
  理由見 `docs/tasks/ML-PITCHER-SCORELESS1.md` 背景節）。本指標**完全不讀 `game_livelog`**。
- **只計例行賽局數**（`kinds_counted=['A']`，不用 `KIND_GROUPS`）；跨季時中間的季後賽出賽
  ER=0 跳過、ER>0 中斷，被跳過者列在 `skipped_postseason_games`。需求方裁定 2026-07-28，
  理由與實例見 `docs/research/ML-PITCHER-SCORELESS1_RESULTS.md` §1.6。
- 所有不確定一律往「中斷」解讀 → 回傳值是**下界**。口徑與保守性規則的單一來源是
  `src/cpbl/models/scoreless_streak.py` 的模組 docstring。
- **尾段走 `pigeonhole_tail_outs()`**：以官方逐局比分（`game_scoreboard`，取**對手打擊側**）
  界定「零得分後綴」，取鴿籠下界 `官方出局數 − 3 × 前綴局數`。故與投手更替、規則 5.10(d)
  再入賽、牽制出局皆無關。**採計前必驗逐局比分完整**：逐局總和須等於 `games` 的官方終場
  對手得分（官方對官方），不等即尾段 0——`game_scoreboard` 是逐列 UPSERT、無完整性
  constraint，缺一個得分局就會高估。**`score_cnt` 的 NULL 不得正規化為 0**（NULL＝這一局
  得幾分不知道，非 0 分；折成 0 會讓官方終場 0 分的比賽以 `0 == 0` 通過對帳），載入層保留
  `None`、見到即 fail-closed。`DATA_FROM_YEAR`（SQL ＋ 核心函式兩層）仍 enforce；
  `kind_code` 鎖 `^(A|D)$`。
- **尾段採計率低是方法邊界不是缺陷**：一軍 343 個尾段查詢只有 24 個（7%）採得到，因為
  官方逐局比分只知道某局有沒有得分、不知道那分是誰掉的（先發退場後後援掉分會吃掉整個
  後綴）。細節與實例見模組 docstring「方法邊界」節。
- **不要再用逐打席資料推導出局數歸屬**（七輪查核的結論）：`pitch_cnt` 與 `main_event_no`
  主序號**都不是列的唯一鍵**（68,372 組重複投球序號；2,457 個事件序號槽含多列，其中 204 個
  同時含換人列與比賽列），且不消耗投球的出局事件只以「列」存在——**列的缺席偵測不到**。
  任何「以看得見的量設界再證明資料完整」的修法都會被同一類反例打穿。
- **以棒球規則為前提前，先查 `docs/reference/棒球規則.txt`**：我曾自稱「投手換下後不得
  再入賽」，而 5.10(d) 原註明文允許 P→守備位置→P，整個設計因此作廢。
- 窮舉對帳：`uv run python scripts/reconcile_scoreless_streak.py`（全母體、零例外才 exit 0；
  改動演算法後必跑）。交付報告見 `docs/research/ML-PITCHER-SCORELESS1_RESULTS.md`。

### 投打對決查詢 contract

- `/players/roster`：帶 `role=batting|pitching&q=&season=&limit=` 時回有限筆 `items`；未帶
  `role` 暫保留舊 `/matchups` 頁需要的完整 `batters`／`pitchers` 雙名單。
- `data_through`：對戰數字含到哪一天的比賽，`YYYY-MM-DD` 或 `null`，每個賽別各自計算。`/players/{id}/matchups` 與 `/matchups/insights` 放在頂層，`/matchups` 放在每個賽別的 item。
  來源是每日更新成功寫入時記下的最後一場比賽日；還沒有時，補正後是 2026 該賽別最後一場完賽日。某賽別被擋下，它的日期就停在上次成功那天。
  範圍只到過去球季、還沒補正、已經 `restore`，或是二軍時是 `null`，畫面整句不顯示。賽前看點把發布當下的一軍例行賽日期存在 `payload.sources.matchups_through`。
- `/players/{id}/matchups`：`scope=career|season|range`；`range` 必帶 `from_year`＋
  `to_year`。可用 `opponent_team`（自動展開歷史 franchise 隊碼）、`opponent_id`、`limit`、
  `sort`、`order` 篩選。跨年只加總原始計數再重算 rate；無可加總分母的逐年百分比回 `null`。
- `/matchups?hitter=&pitcher=`：同樣支援 scope／年度與 `kind_code`，保留單組進階欄位。
- `year=9999` 是生涯列的保留值：補正後以官方紀錄為主，加上逐打席計算的配對與 2027 年起各年。年度 scope 永不 fallback 到 9999；response 的 `coverage`
  會分開回報 `career` 與 `annual_years`。年度列從 2026 年開始，全部由逐打席自算：2026 年由一次性補正寫入，
  2027 年起由賽季寫入 lane 的 `matchups` 組每日重算（〈投打對戰的一次性補正〉）；不再用 `cpbl-scrape-fighting` 補年度列。

---

## 6. 前端地圖（`web/`，Next.js 15 App Router + Tailwind v4 + recharts）

- 路由：`/`(戰績) `/predict`(賽果卡) `/players/[id]`(旗艦) `/games`+`/games/[sno]`(賽況狀態板) `/batters` `/pitchers` `/matchups`。
- 大頁採同目錄模組拆分：`players/[id]/` 的 `page.tsx` 只留 state+抓取+組裝，區塊 UI 在 `hero/season/tracking/trend/fielding/detail.tsx`、共用在 `lib.ts`/`parts.tsx`；`teams/[code]/` 同法（`parts.tsx`）。
- `lib/`：`client.ts`(Client fetch) `api.ts`(Server) `teams.ts`(隊色/字母徽章)。
- 元件：`game-board.tsx`(ESPN 狀態板) `spray-chart` `zone-scatter` `perf-heatmap` `la-ev-scatter` `leaderboard` `ui.tsx`(Card/StatTile/TeamLogo/PercentileBar)。
- 設計：日間 Navy+白；token 在 `globals.css @theme`；百分位藍↔紅發散。

---

## 7. 驗證與部署

### 7.1 多 AI 控制平面（remote coordination + local resource lock）

- **新任務入口**：GitHub Issue＋[user Project #10「cpbl-analytics vNext 任務看板」](https://github.com/users/ruan6047/projects/10)（`.wf/config.json`）；開卡／關卡由 PM 以 `gh` 執行。在本 repo 工作樹內直接用 `wfx` 獨立 venv 的 console script 取當下規則（不依賴 PATH；venv 不在 `~/.venvs/wfx` 就換成你的位置；該檔不存在依下方安裝段排查，`python -m wfx` 只作診斷；自動注入 `.wf/*.md`）：`"$HOME/.venvs/wfx/bin/wfx" --project-root "$(git rev-parse --show-toplevel)" brief --task 193 --role 執行者 --stage 執行`（Issue 號、角色、階段依任務替換，值域見 `wfx/rules/core/values.md`）。`wfx` 只提供 `brief`／`facts`／`write`（`write` 須依 `facts` 基準寫入），⛔ 不開卡／關卡。改動共享資源（本機 DB、服務、排程、既有 worktree）須依 vNext 規則取得資源租用。
- **舊卡凍結**：Project #4 舊卡已凍結——停止舊流程派工與 `wfcli` 寫入，後續逐張研究、承接或判定無需續做後才關閉。本節下方「⛔ 歷史唯讀」標記以下的 `wfcli`／Project #4／claim／lease 程序只供歷史查閱，⛔ 不得執行。
- **`wfx` 安裝（獨立環境）**：`wfx` 是 wheel `ai-workflow-vnext`（採用驗證版本 0.1.0，`requires-python >=3.14`），裝進**獨立的 Python 3.14 venv**；本專案 `uv` 環境維持 Python 3.12（`.python-version`），⛔ 不把 `wfx` 裝進本專案 `.venv`。⛔ 不以 `PYTHONPATH` 指向來源樹或來源樹 egg-info 充當安裝——必須是 `pip install` 該 wheel。安裝步驟以 wheel 內附的 `wfx/docs/ADOPTION.md` §1 為準：

  ```bash
  WFX_VENV="$HOME/.venvs/wfx"                              # 任選 repo 外的固定位置
  WFX_WHEEL="ai_workflow_vnext-0.1.0-py3-none-any.whl"     # 取得的 wheel 檔路徑
  python3.14 -m venv "$WFX_VENV"
  "$WFX_VENV/bin/python" -m pip install "$WFX_WHEEL"
  ls -l "$WFX_VENV/bin/wfx"                                # 安裝驗證：console script 必須存在
  "$WFX_VENV/bin/wfx" --project-root "$(git rev-parse --show-toplevel)" facts --adopt   # 採用檢查（不依賴 PATH）
  ```

  `command -v wfx` 為空但 `$WFX_VENV/bin/wfx` 存在＝只是 PATH 未設定（可 `source "$WFX_VENV/bin/activate"`），不是安裝缺陷；`$WFX_VENV/bin/wfx` 不存在才是安裝不完整，排查見 `wfx/docs/ADOPTION.md` §1。

> **⛔ 歷史唯讀（至 §7.2 前）**：以下為 Project #4 舊流程程序（`wfcli`、claim／lease、Ledger、`review_prompt.py`，契約見 [`CONTROL_PLANE_CONTRACT.md`](CONTROL_PLANE_CONTRACT.md)），已隨舊卡凍結停用，只供歷史查閱。舊制度的 Coordinator 規則（本機 Coordinator 為 ruan6047；未經使用者明確指派，AI 不得自行派工、認領或釋放其他卡）僅適用舊卡；vNext 下 PM 已獲授權管理流程與選卡。

- **Remote coordination（既有舊卡）**：舊卡 current-state 的唯一事實來源是 GitHub Issues＋[user Project #4「cpbl-analytics 任務看板」](https://github.com/users/ruan6047/projects/4)；Issue timeline 的結構化 comment 是 lifecycle 留痕。狀態寫入只可經 PM 祕書的 `wfcli`，不得直接改 GitHub UI。[`control-plane/events.jsonl`](control-plane/events.jsonl) 與 [`TASKS.md`](TASKS.md) 已於 cutover 封存唯讀，僅供歷史稽核。
- **lifecycle 寫入與分支（cutover 後）**：claim／handoff／review／merge／release 由 `wfcli` 寫入 Issue／Project，不跟執行分支走；執行分支不得改動 `docs/control-plane/**` 或封存的 `docs/TASKS.md`。merge 時這些路徑衝突以 main 為準；push 前使用 `git pull --ff-only`。
- **Local resource lock**：鎖根目錄固定為 `/private/tmp/cpbl-analytics-control-plane`（不進 git）；`mkdir` 的原子成功／失敗只保護暫時資源，**不得改 card state**。每個 claim 目錄保存 `card_id`、owner、worktree、`claimed_at`、`lease_expires_at`、`resources`；預設 lease 4 小時，可續約。共享可寫資源須逐一宣告，例如 `file:<path>`、`port:<n>`、`container:<name>`、`db:local:schema`、`db:production:schema`。

```bash
# Coordinator：先確認 event projection、依賴、WIP 與無有效 owner，追加 claim event 後才建立 local lease。
mkdir -p /private/tmp/cpbl-analytics-control-plane
mkdir /private/tmp/cpbl-analytics-control-plane/<CARD_ID>  # 已存在即 claim 失敗，停止
# 建立 lease.json（不得含 secret），再建 worktree。
# worktree 位置統一（2026-07-17 起）：.claude/worktrees/<card_id小寫>-execution；
# 查核進駐副本用 <card_id小寫>-review[-rN]。鎖根目錄仍在 /private/tmp（鎖≠worktree）。
git -C ~/Dev/cpbl-analytics worktree add .claude/worktrees/<card_id小寫>-execution -b ai/<model>/<CARD_ID>

# claim／handoff／review／merge／release 前後：對帳所有活卡與 worktree。
git worktree list
find /private/tmp/cpbl-analytics-control-plane -mindepth 1 -maxdepth 1 -type d
# workflow_ledger.py --check／--live（已於 #405 隨舊制工具鏈移除，原檔對照用 `git show e3bfc02:scripts/<name>`）

# 交付後要查核：從最新 handoff event + 卡片驗收條件自動產生查核提示詞（不必向執行者索取）
# ⚠️ 2026-08-17 起【僅服務 2026-08-04 cutover 之前的卡】——見下方警示，新卡跑它會得到錯誤答案
# review_prompt.py <CARD_ID>（已於 #405 隨舊制工具鏈移除，原檔對照用 `git show e3bfc02:scripts/<name>`）
```

> ⚠️ **`review_prompt.py` 對 cutover 後的卡失效，而且是靜默的。** 它讀 `docs/control-plane/events.jsonl`，
> 而該檔已於 2026-08-04（`8271d7c`）宣告封存唯讀；此後的 handoff 由 `wfcli` 寫進 GitHub Issue，
> **不進那個檔**。對新卡執行它會回報「尚未交付查核——查無任何 handoff event」，**那是工具讀錯地方，
> 不是卡沒交付**。實測：`ML-UMP2`（cutover 前）正常運作並正確拒絕；`WP-DISCLOSURE-SYNC1` 與
> `OPS-SCHEDULE-FAILURE-BLIND1`（cutover 後）皆誤報查無 handoff。
>
> **新卡的派審詞目前只能手寫。** 這不是慣例而是缺口——根治見
> [`ai-workflow#66 WF-DISPATCH-FROM-HANDOFF1`](https://github.com/ruan6047/ai-workflow/issues/66)
> （核心痛點即「handoff 與手寫派審詞雙來源必然漂移」）。本註記只是止血。
>
> ⚠️ 這個缺口從 cutover 到 2026-08-17 無人發現，因為期間沒有人跑過這支被指定「就是給你跑的」工具。

- 遠端 event 的 `state_version` 由 1 單調遞增；handoff、review、merge、release 必填 source SHA 與 evidence。`occurred_at` 取寫入當下系統時鐘（先 `date`，禁估算／沿用——WF-18）。逾期前可由 owner 續約；回收前 Coordinator 必須檢查 worktree 的未提交變更，禁止靜默刪除工作內容。
- **release 必以終態落地**（WF-18）：免部署卡 release 即 `🏁完成`、需部署卡 `✅已驗證` 後才 release；結案五步（終態事件→封存→Ledger→lease／分支清理→對帳）見舊 canonical [`worktree-lifecycle.md` @ `f207d2e`](https://github.com/ruan6047/ai-workflow/blob/f207d2ecf80556d6b90beeb0438bf648288a5fd9/templates/worktree-lifecycle.md)，代 Coordinator 結案的查核者同樣適用。
- **查核通過即 merge**（2026-07-25 起）：APPROVE 且零阻塞 finding 時 Coordinator 直接 merge，不再逐卡請示；merge 後把 merge_sha 與後續待辦回傳原執行者，由執行者向需求方確認部署。例外（blocking finding、需 rebase 重驗、`db_scope` 為 schema／data-migration、卡面要求 sign-off）仍須停下請示。全文見 [`CONTROL_PLANE_CONTRACT.md`](CONTROL_PLANE_CONTRACT.md)「交付→查核→合併慣例」。
- 同一卡族（原卡及 `<CARD_ID>-FIX<n>`）共用一個 worktree。merge 者在卡族全數結案後依序移除 worktree、刪本地分支、刪遠端分支。
- 對 DB 的 claim 另依 [`DATABASE_CONTRACT.md`](DATABASE_CONTRACT.md) 取得資源 lease；schema 與 data migration 不可並行。

### 7.2 測試與驗證

**push 前必過**（`CLAUDE.md` 驗證清單的事實層；實測基線 2026-07-26：pytest 479+ tests ~9s、web 165 tests ~0.3s）：

```bash
uv run ruff check                 # 後端 lint
uv run pytest                     # 後端（44 檔中 39 檔零 DB 依賴，整套 <10s）
cd web && npx tsc --noEmit        # 前端型別
cd web && npm test                # 前端契約測試（node:test + strip-types，零框架依賴）
uv run --locked --group typecheck --group scrape basedpyright   # 型別檢查（#414）：只擋 baseline 外的新錯誤
# 改成績模型還要：容器內 cpbl-train 看回測對照表未退化
```

- **路由快照**：新增 API 端點須同步更新 `tests/test_route_snapshot.py` 的 EXPECTED。
- **bug 修復**：修復測試必須先對缺陷版本**跑紅**再轉綠，紅證據記入交付。統計／ML 變更「先跑紅」不適用，改依規劃寫明的紅線（違反即退回）驗證。
- **新 worktree**：先 `cd web && npm install`，否則 tsc／npm test 全紅是缺 node_modules 假象非缺陷；後端 `uv run` 會自動建 venv。
- **型別檢查（#414）**：basedpyright basic 對 `src/`（設定在 `pyproject.toml` `[tool.basedpyright]`），既有錯誤凍結在 `.basedpyright/baseline.json`，只有不在 baseline 的新錯誤會 rc≠0。**一律用上面那行的兩個 `--group`**：baseline 是在 uv.lock 的 dev＋scrape＋typecheck 環境產生的，少了 scrape（playwright）結果會不同（542 vs 540）。時間（2026-11-02 實測）：本機約 26–28 秒（Linux x86_64、4 vCPU 容器，比對 3 次）；CI `typecheck` job 29 秒，其中 basedpyright 20 秒、`uv sync` 2 秒（[run 41414779519](https://github.com/ruan6047/cpbl-analytics/actions/runs/41414779519)），與 api job 並行。**非 required check**：依 #414 裁定先當一般 CI job，穩定一個月後另裁（§7.2.1）。
  - 本機修掉 baseline 內的錯誤時，工具會自動縮小 baseline（輸出 `went down by N`），連同修正一起 commit。新程式遇第三方存根誤報，用逐行 `# pyright: ignore[<規則>]` 並附理由，⛔ 不全域關規則。
  - **漂移重產**（basedpyright 或依賴升版，含 Dependabot 群組 PR）：在**不改 `src/` 的 commit** 單獨跑 `uv run --locked --group typecheck --group scrape basedpyright --writebaseline`，只 commit baseline，body 記工具輸出的 `went up/down by N` 與規則數變化。⛔ 不在含程式改動的 commit 重產、⛔ 不用重產吞掉新程式碼的錯誤。程序見 §7.2.2。
- **CI**（`.github/workflows/ci.yml`）：api job 跑 ruff＋pytest，web job 跑 tsc＋npm test，typecheck job 跑上面的型別檢查（非 required）。只在 PR 上跑，依改動決定跑哪些（§7.2.1）；CI 不部署（部署見 §7.3）。

**DB 契約測試（預設 skip，改對應 ingest 前必須手動實跑一次）**：

三個整合測試以 `skipif` 綁環境變數，未設即 skip——**CI 與日常 pytest 都不會執行**。動 `ingest/editorial.py`、`ingest/cpbl_advanced.py` 快照晉升／回收路徑或其 migration 時，照下列程序在 CARD_ID 隔離 database 實跑（依 [`DATABASE_CONTRACT.md`](DATABASE_CONTRACT.md)；隔離名寫死在測試內，不可自訂）：

| 測試 | 環境變數 | 隔離 database 名（測試強制驗證） |
|---|---|---|
| `tests/test_editorial_ingest.py`（1 個整合） | `EDITORIAL_TEST_DATABASE_URL` | `cpbl_data_editorial1` |
| `tests/test_advanced_snapshot_schema.py`（2 個整合） | `ADV_SCHEMA_TEST_DATABASE_URL` | `cpbl_ingest_adv_expand1` |

```bash
docker compose up -d db   # 本機 PG（host port 5433）；在 worktree 內 compose 抓不到服務，改用容器名
docker exec cpbl-analytics-db-1 psql -U cpbl -d postgres -c "CREATE DATABASE cpbl_data_editorial1"
DATABASE_URL=postgresql://cpbl:cpbl@localhost:5433/cpbl_data_editorial1 \
  uv run python -c "from cpbl.db import migrate; print(len(migrate()),'migrations')"   # 先套 schema
EDITORIAL_TEST_DATABASE_URL=postgresql://cpbl:cpbl@localhost:5433/cpbl_data_editorial1 \
  uv run pytest tests/test_editorial_ingest.py -q
```

（advanced 同法：database 名換 `cpbl_ingest_adv_expand1`、env 換 `ADV_SCHEMA_TEST_DATABASE_URL`。實測 2026-07-26：editorial 16 passed、advanced 3 passed，皆含原 skip 的整合測試。用完可 `DROP DATABASE` 回收。）

**術語**：kind_code、island、幽靈島、GO/FO、保留賽等跨檔語意見 [`reference/GLOSSARY.md`](reference/GLOSSARY.md)，勿依單檔註解腦補。

### 7.2.1 合併到 main

main 的 ruleset `main must be green`（id `21194141`）要求 `api`、`web` 兩個檢查通過，而且分支要先跟上 main。沒有人可以略過，包含需求方。

- **CI 只在 PR 上跑**，測的是「合併到 main 之後的結果」。沒開 PR 的分支不會跑；要先看結果就開草稿 PR。
- **main 的檢查依據就是那個 PR**：分支沒跟上 main 不能合併，所以合併後的 main 等於測過的內容。合併後不再跑一次，main 的 commit 上沒有檢查紀錄是正常的。
- **只跑和改動有關的檢查**。由 `changes` 工作執行 `scripts/change_scale.py` 判斷；判斷失敗、遇到不認得的路徑，或改到 `ci.yml`、`change_scale.py` 自己時，全部照跑。

| 工作 | 什麼時候跑 | 合併必要 |
|---|---|---|
| `api` | 一律跑。只改文件或前端時，後端測試只跑會讀 `docs`、`web`、`.wf` 與根目錄文件的檔案（當場搜尋，不維護名單）；其他改動跑全部 | 是 |
| `web` | 改到 `web/`。沒跑時顯示略過 [skipped]，GitHub 視為通過 | 是 |
| `typecheck` | 改到後端或型別檢查的基準檔 | 否 |
| `image-build` | 改到後端映像、套件、Dockerfile 或部署程式 | 否 |
| `secret-scan` | 一律跑 | 否 |

`api`、`web` 兩個名稱不可改，也不可改成用路徑條件觸發整個 workflow：檢查沒有出現時，PR 會一直等。

合併一律用 PR，每次都要需求方授權（[2026-12-25 裁定](https://github.com/ruan6047/cpbl-analytics/issues/512#issuecomment-8062774087)）。更新分支後 head 會變，要先核對新的 head 只多了 main 的內容，再用新 SHA 合併。

```bash
gh pr update-branch <PR>          # 落後 main 時才需要；會多一個 commit，檢查重跑
gh pr checks <PR> --watch
gh pr merge <PR> --merge --match-head-commit <審過的 head SHA>
gh pr view <PR> --json state,mergeCommit    # 看到 MERGED 才算，不看上一個指令的退出碼
```

合併後把停在 `main` 的主 checkout 快轉：`git -C ~/Dev/cpbl-analytics pull --ff-only`。由合併那張卡的任務 PM 在結案前做，請求合併授權時一併問需求方；有未提交的差異或不能快轉就停下（規則見 [`.wf/cpbl-local.md`](../.wf/cpbl-local.md)〈工作樹與共用資源〉）。

舊的直推 main 做法要求 PR 上的 `api`、`web` 都是 success；現在純文件或純後端的 PR，`web` 會是 skipped，照舊步驟會卡住，所以不再使用。原文見 `git show 350310b3:docs/AI_RUNBOOK.md`。

### 7.2.2 Dependabot 月更 PR 操作清單（#418）

決策邊界（誰接、三類最低要求、失敗處置、major 分流、不設 auto-merge）見 `.wf/cpbl-local.md`「Dependabot 月更 PR」，
本節只放步驟與指令。合、關、留言、本機冒煙與容器回測都由需求方在 Mac 執行；雲端角色只做盤點、定位、設定變更與紀錄。

**0 · 盤點**（月更卡開卡時；全部唯讀）：

```bash
REPO=ruan6047/cpbl-analytics
gh api "repos/$REPO/pulls?state=open&per_page=50" \
  --jq '.[] | select(.user.login=="dependabot[bot]") | "#\(.number)\t\(.head.sha[0:7])\t\(.head.ref)\t\(.title)"'
SHA=<head sha>
gh api "repos/$REPO/commits/$SHA/check-runs?per_page=50" \
  --jq '.check_runs[] | select(.name=="api" or .name=="web" or .name=="typecheck" or .name=="secret-scan") | "\(.name)\t\(.conclusion)\t\(.html_url)"'
```

**1 · 分類**：標題含「bump the … group」＝群組 PR（步驟 2–5）；`github-actions` 的個別 major＝CI 綠即合（步驟 5）；
npm／uv 的個別 major＝程式相依 major（步驟 6 留言 ignore＋步驟 8 yml 條目＋候選登記 `docs/REQUIREMENT_IDEAS.md`）。

**2 · 群組驗證**（在該分支的獨立 worktree 做：`git fetch origin && git worktree add ../cpbl-dep-<n> <branch>`；主 checkout 停 main）：

| 群組 | CI 條件 | 本機指令 | 證據 |
|---|---|---|---|
| `python-minor-and-patch` | `api`、`typecheck` 綠 | 無（CI 即證據） | check-runs 連結 |
| `python-ml` | 同上 | `docker compose build api && docker compose run --rm api cpbl-train`，在 main 的 worktree 以同指令再跑一次對照回測表（LightGBM 仍勝 Marcel、MAE 未惡化）。⚠️ 會寫本機 `cpbl.model_versions`／`cpbl.projections`：先依 `rules/core/github.md` §6 取得租用與寫入授權，記下寫入的 `model_version` 供回復 | 兩份回測表摘要＋`model_version` |
| `python-scraper` | 同上 | `uv sync --group scrape && uv run playwright install chromium`，再 `uv run python -c "from cpbl.ingest.cpbl_site import fetch_year; print(len(fetch_year(2026)))"`（過挑戰＋取整年賽程，不寫 DB）。失敗依「爬蟲紅線」冷卻 15–20 分鐘後只重試一次，仍失敗＝該套件不合（步驟 4） | 筆數輸出或錯誤訊息 |
| `web-minor-and-patch` | `web` 綠 | `cd web && npm ci && npm run build:check` | rc 與輸出尾段 |

**3 · typecheck baseline 漂移**（每張要合的 uv 群組 PR，對最終 head 跑）：

```bash
uv sync --locked --group typecheck --group scrape
uv run --locked --group typecheck --group scrape basedpyright                   # rc=0 且無 went up/down ⇒ 記「無漂移」
uv run --locked --group typecheck --group scrape basedpyright --writebaseline   # 有漂移才跑；git status 只能有 .basedpyright/baseline.json
git commit -m "chore: regenerate basedpyright baseline for <dep> bump"          # body 記 went up/down by N 與規則數；推到 Dependabot 分支
```

**4 · 失敗定位**：讀紅 job 的 log（`gh api repos/$REPO/actions/jobs/<job_id>/logs`）→ 失敗步驟與測試名 → 推定套件（群組 diff 裡
只有它碰該路徑者優先）→ scratch 探針複現（`uv venv .venv && uv pip install -p .venv/bin/python "<dep>==<舊版>"`、再換 `<新版>`，各跑一次
最小複現腳本）→ 處置二選一：
- 套件行為變更或缺陷 ⇒ 群組 PR 留言 `@dependabot ignore <dep> <major|minor|patch> version`（立即關閉並存後端條件；不含它的群組 PR 由
  下次 run 重開）＋步驟 8 的 yml 條目。
- 根因在本專案型別標註／測試抓法 ⇒ 在 Dependabot 分支推一個不改行為的獨立 commit（先在 main 的 worktree 套同改法確認也綠），CI 轉綠後
  照步驟 2 驗、步驟 5 合。

**5 · 合併**：沿 §7.2.1 程序。分支落後 main
（PR 的 `mergeable_state` 為 `behind`）先在 PR 留言 `@dependabot rebase`、等 check 重綠；兩張都改 `ci.yml` 的 actions PR 一張合完、等另一張
rebase 綠再合。

**6 · 關 PR**：
- 程式相依 major：`gh pr comment <n> --repo "$REPO" --body "@dependabot ignore this major version"`（立即關閉＋後端條件；留言可指向月更卡與
  yml 條目）。⛔ 不用 `gh pr close` 代替：原生關閉不建 ignore 條件，下次排程可能重開。
- 群組內要排除的套件：同上，指令換 `@dependabot ignore <dep> major version`（或 `minor`／`patch`）。
- 只有「紅的群組 PR，等依新設定重開」才用原生 `gh pr close <n> --repo "$REPO" --comment "依 #<月更卡> 重新分群，待新設定重開"`。
- 留言後 PR 未關閉、或 Dependabot 回覆不認得指令 ⇒ 停該張回報（指令集會變動）；查後端條件用 `@dependabot show <dep> ignore conditions`。

**7 · 紀錄**：每張一行「#n｜動作（合／關／留言 ignore）｜head SHA｜check-runs 連結｜本機／容器證據摘要」交 PM 登記在月更卡；漂移演練寫
「#n head <sha>：basedpyright rc=0，baseline 不變」或「went up by N → commit <sha>」。

**8 · 改 `dependabot.yml`**：先做完步驟 5／6 清場（既有 Dependabot PR 都合或關），再合設定 PR——合併即觸發一次 Dependabot run，依新
groups／ignore 從零開 PR。ignore 條目寫法（理由與回看月份只寫在這裡）：

```yaml
      - dependency-name: <dep>
        update-types: [version-update:semver-major]
        # 理由：<失敗現象或綁定關係，附 PR 號>；回看 YYYY-MM
```

群組名一經命名⛔ 不改（改名會讓既有群組 PR 永遠不被 refresh）。合併後一個工作日內沒出現新 PR ⇒ repo 頁 Insights → Dependency graph →
Dependabot → 該生態系「Check for updates」（備援；未實測，第一次用過把結果寫回本小節）；仍沒有 ⇒ 等下月排程，月更卡紀錄如實寫
「本月以關結案、新分群下月驗證」。

### 7.3 部署（#512）

部署只有一個入口：本 repo 的 GitHub Actions〈Deploy〉，手動觸發。合併不會自動部署；主站部署也不會更新或重啟 CPBL。**按之前要有需求方授權。**

**怎麼按**

1. 看這次會一起上線什麼。線上版本就在這兩個網址裡，前後端可以不同版：
   ```bash
   curl -s https://cpbl.ruan-ruan.com/api/info | jq -r .version     # 後端
   curl -s https://cpbl.ruan-ruan.com/version.txt                   # 前端
   git fetch -q origin
   git log --oneline --first-parent <線上版本>..origin/main
   python3 scripts/change_scale.py <線上版本> origin/main            # 規模、要換哪一邊、有沒有 migration
   ```
2. GitHub 網頁 → Actions → Deploy → Run workflow，欄位都不用改，按下去就是把 main 最新版上線。指令版：`gh workflow run deploy.yml`。
3. 看那次 run 的摘要，**綠色也要看**。成功時會寫「已更新」與線上的前後端版本；「不必部署」代表什麼都沒動。後面還有別的話就照做，尤其是「寫入鎖可能還沒放掉」。紅字就照〈失敗怎麼看〉。

流程自己比對線上與目標：只換有改的那一邊，沒差別就不部署。第一次切換從開始到完成約 3 分鐘；有 migration 時要先備份，估計再多 2 到 3 分鐘。

**四種模式**（`mode`）

- `deploy`：更新。`sha` 空白＝main 最新。有 migration 時要勾 `allow_migration`，沒勾會停下並列出檔名。`base` 只有第一次切換用過，留空。
- `rollback`：換回上一版。
- `restart`：同一版重開三個容器。主站 `.env` 的資料庫或 Redis 帳密換過之後要按一次，否則容器仍用舊的。
- `status`：只看現況，不動任何東西。看得到線上版本、上一版、容器健康、寫入鎖是誰的，以及上一次結果。

**什麼時候不能按**

- 台北 09:45–12:30（週一到 13:30）是每日更新時段：要換後端的 `deploy` 與 `restart` 會被擋下。`rollback` 不擋，但可能讓當天更新少跑一次，出事才用。只換前端不受限。
- 主站或 CPBL 正在部署：會被擋下，約 5 分鐘後再按。
- 有人正從 Mac 直接寫正式庫：程式擋不住，要先確認沒有。
- 主站部署也請避開同一個時段：它會先備份整個資料庫（約 150 秒），更新裡「清空重建」的步驟要等備份做完，備份也可能拍到更新做到一半的資料。

**失敗怎麼看**

**部署出問題時，只有兩種情況按 `rollback`，其他一律先按 `status`。** `status` 要等 `busy` 是 `false` 才算數，部署進行中看到的不是結果。

- (a) 主機的訊息（run 裡的，或 `status` 的 `last.message`）明確叫你按，例如「網站可能停擺…rollback」「部署途中被中斷」。照著按卻被擋下、訊息說「再按一次」，也算。
- (b) 這次 run 是 `deploy`，網站不正常，而且線上是這次剛裝的新版、`previous` 是裝之前的版本。

(b) 要拿這次 run 核對：〈決定要更新什麼〉那一步印的「線上 → 目標」（前 7 碼），有換的那一邊，目標要等於 `status` 的 `api` 或 `web`，線上要等於 `previous` 的同一欄；`last.at`（`date -r <整數秒>` 換成時間）要在這次 run 開始之後（run 被取消或逾時時，主機仍會自己做完，時間可能比 run 結束還晚）。有一項對不上就不按。按 `restart` 或 `rollback` 之後網站不正常，不適用 (b)，找人處理。

由上往下，對到第一列就照做：

| 看到 | 網站 | 做什麼 |
|---|---|---|
| 「網站可能停擺」「部署途中被中斷」 | 可能停了 | 規則 (a) |
| 「已自動換回原本的版本」 | 停在按之前那版 | 修好原因，或在 main 撤銷改動，再 `deploy` |
| 「已自動換回上一版」 | 照常 | 修好再 `deploy` |
| 「仍沒恢復正常」「從外面看不對」「不知道結果」，或 run 被取消、逾時 | 不確定 | 先開網站、按 `status`，再照規則；不符合規則而網站不正常，就找人處理 |
| 其他「沒有更新」「停在…」「沒有收到指令」 | 和按之前一樣 | 照訊息做；「再按一次」就是用同一個 mode |

**「寫入鎖可能還沒放掉」綠色的 run 也會出現**，會擋住每日更新和賽前看點，要照訊息處理。之後按 `status`：`writer_lock` 開頭的名稱還是 `cpbl-deploy`，就是還沒放掉（部署進行中除外）。

公開的 run 不含細節。原因在主機的 `/opt/cpbl/deploy.log`（前一次是 `deploy.log.old`），起不來的容器紀錄在 `/opt/cpbl/failed-logs/`。

**退回**

- 按 `rollback` 回到上一版，不用重建映像。主機只留目前與上一版；再按一次會換回來。
- `rollback` 從第二次換版之後才有版本可退：2026-12-25 第一次切換的上一版在主站，已經移除。沒有版本可退時，就在 main 撤銷改動再 `deploy`。新版起不來時的自動換回，與部署中斷後的 `rollback`，不受影響。
- 一次部署多張卡，退回時會一起退。只想退其中一張，就在 main 撤銷那張再 `deploy`。
- 資料庫不會倒退，所以 **migration 只能新增檔案，而且舊版程式在新結構上也要能跑**。刪欄位、改型別、大量改資料要獨立開卡。
- 改資料庫前會先備份整個 `cpbl` schema，放主機 `/opt/cpbl/backups`，留最近 3 份。要不要還原由需求方決定並另外授權，程式不會自己還原。

**改過 `ops/deploy/cpbl-deploy`**：合併後要由需求方在 Mac 的主 checkout 執行 `bash ops/deploy/install.sh`，主機才會換成新的。不碰網站，可以重跑。沒重跑時，Deploy 會出現「主機上的部署程式和 main 不同」的警告。

**已接受的風險**（需求方裁定：[一](https://github.com/ruan6047/cpbl-analytics/issues/512#issuecomment-8049304894)、[二](https://github.com/ruan6047/cpbl-analytics/issues/512#issuecomment-8050968301)、[三](https://github.com/ruan6047/cpbl-analytics/issues/512#issuecomment-8053273423)）。都要部署程式剛好在那一刻被砍掉（主機重開、記憶體不足、強制結束）才會發生：

1. 換後端前的準備階段被砍：網站照常，但賽前看點與每日更新會一直失敗。按 `rollback` 恢復。
2. 舊容器剛刪、新容器還沒建時被砍：網站停到有人處理。按 `rollback` 恢復。
3. 退版可能裝回壞的那版：新版在主機上看似正常、從外面看不正常而退版，又剛好在記下結果前被砍，再按 `rollback` 時舊版也起不來。網站會停在有問題的新版，`rollback` 沒有用；在 main 撤銷那次改動再 `deploy`。

另外，換後端的那段時間，剛好排到的賽前看點或補冠軍會失敗一次，下一次排程會自己補上。

純前端的版面微調，累積到滿意再一次上線。

---

## 8. 已知陷阱（踩過的，勿重蹈）

| 陷阱 | 事實 / 對策 |
|---|---|
| **部署失敗** | 要不要按 `rollback` 只看 §7.3〈失敗怎麼看〉開頭的規則；不符合就先按 `status`。按錯可能把壞的新版裝回去。綠色的 run 也要看摘要。 |
| **VPS 來源邊界** | `www.cpbl.com.tw` 機房 IP 被擋，只能從台灣住宅 IP 抓；Mac 抓的只進本機庫，不再同步正式站（#517）。stats 只有經 T4 核可且 exact allowlist 的隔離 observer／worker 可在 VPS 執行（§3），不可泛化為任意官網爬蟲。 |
| **爬蟲失敗連續重跑** | HiNet 節流會升級，症狀惡化。冷卻 15–20 分再單次重試；排查照 `CPBL_SITE_MAP.md` §5 |
| **「找不到 token」偶發** | 多半是挑戰未過（機率性），非官網改版；`page_html(require=)` 會自癒。冷卻後仍 100% 失敗才是改版 |
| **pitch_tracking 覆蓋隨時間變動** | TrackMan 是球場端設備，**設備狀態隨時間變動**：同一球場可某段期間整場 0、其他期間正常，不得以固定球場名單判「無設備」。源頭沒有時兩支官方端點（單場 API `LiveLog`、逐投手 logs）都回投球事件但 `Trackman=null`（`_record` 不收）。本機整場 0 的可能原因有兩類：「當時沒抓到」（可補），或「源頭沒有／尚未發布」；只看本機無法區分，須事後重抓：兩支官方端點對該場皆有投球事件但 Trackman 非空為 0，且每週全季重跑 log 仍為 `→ 0 球`，才判「源頭沒有」；任一端點有 Trackman 即屬可補。逐球場逐月覆蓋查詢口徑：`SELECT g.venue, date_trunc('month', g.game_date)::date AS month, count(*) AS completed_games, count(*) FILTER (WHERE EXISTS (SELECT 1 FROM cpbl.pitch_tracking p WHERE p.year = g.year AND p.kind_code = g.kind_code AND p.game_sno = g.game_sno)) AS games_with_pitches FROM cpbl.games g WHERE g.year = <年> AND g.kind_code = 'A' AND COALESCE(g.home_score,0) + COALESCE(g.away_score,0) > 0 AND g.game_date <= CURRENT_DATE GROUP BY 1, 2 ORDER BY 1, 2;`（已完成場＝比分和>0 且日期不晚於今日；`kind_code='A'` 必加，見下一列）。官方有的指標一律用官方全季值，勿用逐球重算。 |
| **pitch_tracking 含二軍** | 有 `kind_code='D'`；逐球查詢**必須加 `kind_code='A'`** |
| **pitch_tracking `pitcher_name` 亂碼** | 編碼問題；比對一律用 `*_acnt`，勿用 name |
| **衍生欄恆 NULL** | `ops_plus/era_plus/fip` DB 永遠 NULL，由 API 即時算。記憶 `derived-stats-computed-live` |
| **`team_current` 是當前半季口徑** | 存官網 `/standings/season` 頁預設範圍＝**當前半季**，勿當全年資料（TEAM-STYLE1 §4 實證：全季聚合對帳全 FAIL、`game_season_code='2'` 聚合 5/6 隊逐位吻合）。`batting_current`／`pitching_current` 已實證為**全年**；`fielding_current` 已排除半季（全年未逐值對帳）。四表口徑對照與證據見 [`reference/GLOSSARY.md`](reference/GLOSSARY.md)；全年團隊數據由 gamelog 聚合（先例 `/api/v1/season/team-split`） |
| **分項主鍵** | `*_splits` 主鍵含 `item_name`（mig 022）；前端分類用 item_name 內容非 group_code |
| **官網 token** | `/schedule` inline JS 抽 `RequestVerificationToken`，放 **header**；不是 hidden input 的 `__RequestVerificationToken`（會 500） |
| **前端 env** | **兩個都在用，不可互相取代**：`API_URL` → Server Component 取資料（`web/src/lib/api.ts:7`，全站 SSR 幾乎都走這支）；`NEXT_PUBLIC_API_URL` → 瀏覽器端（`web/src/lib/client.ts:5`，球員頁等 client component）。兩者預設皆 `http://localhost:4001`，故 **API 開在預設埠時兩個都不必設**；一旦改埠（例如同時跑兩個分支的 API）**必須兩個一起設**，只設一個會出現「SSR 拿到 A 的資料、client 拿到 B 的資料」或整區靜默空白。**此格原記「用 `NEXT_PUBLIC_API_URL`，`API_URL` 會連不到」是錯的**，已於 2026-08-02 更正——當時的誤記曾害人把非預設埠的 SSR 資料誤判為功能缺失。 |
| **同年多隊** | 球員一年多列(多 team_id)，季彙總查詢要 `GROUP BY player_id, year` 加總 |
| **build 污染 dev 快取** | `next build` 與 `next dev` 共用 `web/.next` → dev 跑著時跑 build，dev 讀到對不上的 `./NNN.js`／`Internal Server Error`。**已有 `prebuild` 守衛**（`web/scripts/guard-build.mjs`）：偵測 :3000 有 dev 就中止 `npm run build`。**驗證一律用 `npm run build:check`**（獨立 `.next-check`，守衛不擋、不影響 dev）。萬一仍中招：停 dev → `rm -rf web/.next` → 重啟 dev |

---

## 9. DB schema 重點（`cpbl`，migrations 001–022）

- season/ML：`*_seasons`、`projections`、`model_versions`。
- 歷史冠軍：`championships`（1990–2025 逐年官方來源＋franchise；2026 起由收官判定自動補列，見 §3〈新球季冠軍自動補列（#469）〉）→ `championship_members`（離線重建成員）。
  `championship_members` 的 `role='manager'` 在 2025 以前由任期推得、含錯列，⛔ 不可當依據；球員頁與個人冠軍榜都只取 `role='player'` 加 `championship_managers`（#499）。
- 逐場：`games`、`game_scoreboard`、`game_livelog`、`batting_gamelog`、`pitching_gamelog`、`game_features`、
  `pitching_game_flags`（migration 073：stats.cpbl 單場 API 逐投手官方旗標，救援成功／失敗等）。
- 當季累計：`batting_current`、`pitching_current`、`team_current`、`fielding_current`。**口徑不一致**：`team_current`＝當前半季，batting/pitching＝全年（fielding 已排除半季）——見 §8 陷阱與 [`reference/GLOSSARY.md`](reference/GLOSSARY.md)。
- 對戰/分項：`batter_pitcher_matchups`（生涯列＝`batter_pitcher_matchup_career_base` ＋ 2027 起各年；`batter_pitcher_matchup_career_hidden` 列的打者沒有生涯列；`batter_pitcher_matchup_season_games` 是各季上次成功的場數）、`vs_team_splits`、`batting_splits`、`pitching_splits`。
- 進階：`advanced_stats`、`pitch_tracking`、`team_standings`、`refresh_log`。
- 慣例：無 ORM、psycopg3 參數化(`%s`)、走 `cpbl.db.conn()`；新 migration `00X_*.sql` 須 `IF NOT EXISTS`（migrate() 每次全跑）；player_id 10 碼字串對齊 opendata。

## 10. 晚間事件鏈（#268 WP3；#365 起**常設**：A／E／C 有排定比賽的夜晚才動作）

官方完賽或公告新賽程後，首頁／季後頁／日曆要在**同一晚**反映（需求方裁定，含 23:30 以後才公布的資料；**沒有鐘點截止**）。
#365（#343 WP2）起涵蓋一軍 A（例行賽也同晚送達；⛔ 不含 D，D 隔日由每日鏈處理），全年安裝，休賽季與無賽日靠**動作條件**靜默。
**Mac 不再同步正式站（#517）**：本節寫到的正式站同步都是停用前的行為。
在 Mac 上走到同步時會被拒絕，本鏈會停機並需人工清除 `halted`；不要在 Mac 上手動跑它來補正式站。
**本排程已停用（#393）**：登記表是 `expected_installed: false`（#477）。本節寫「常設」「全年安裝」的地方是停用前的做法，保留供回復。
名稱仍是 `postseason_*`（job、腳本、狀態檔）：已不準確，但改名會連坐登記表、plist、本節與 #358 的 check 名，刻意保留。
重新安裝（bootstrap）、清 `halted`、晚間 prod 資料還原仍屬共享操作，須需求方授權。

- 入口：`bash scripts/postseason-evening.sh --help`（只印用法）；邏輯在 `src/cpbl/ingest/postseason_evening.py`。
- launchd 樣板：`ops/launchd/com.cpbl.postseason-evening.plist`（`StartInterval` 見 `docs/SCHEDULE_TIMELINE.md` §1.5；留在 `ops/` 不改變清冊對 `scripts/` 排程的分類）。
  已登記於 `scripts/schedule-registry.json`（cadence `interval`）：偵測器只對帳 plist、安裝狀態與狀態檔 `halted`，不做週期缺席判定。
  #365 到 #477 之間登記為**長期** `expected_installed=true`（授權：#365 需求完成卡 6361271444、Q4 裁定 6361900121）；不再有「系列結束 bootout、改回 `false`」的例行步驟。
  與 #293 A7 的先後（#365 規劃 4 §5.4）：**分支 A**（#365 先於 A7 合併）＝不 bootout、不重新 bootstrap，`effective_from` 維持 2026-10-14，A7 不翻回休眠、只收尾；
  **分支 B**（A7 先於 #365 合併）＝A7 照原授權 bootout 並翻回休眠，#365 合併後在授權窗口重新 bootstrap，登記翻回 `true`、`effective_from`＝重新安裝日。
  休賽季狀態檔可能很久不更新（plan 回 `quiet` 不寫檔），偵測器不因此告警。
- 聯盟收官（#391，見 §3〈聯盟收官〉）：今日賽程檔 `closed_leagues` 與狀態檔 `league_closed`（同一晚）所含軍的賽別不算排定場；
  `record-sync` 成功後重算收官。**二軍總冠軍賽 F 夜抓**（R2）：該晚今日賽程檔有 F 列、二軍未收官 → 台北 23:00 起（沿用 #342 的 23:00 常數）
  以 `_farm_final_games_step` 抓一次 F（www，`WWW_REQ card=391`）→ 結果同步 → 重算收官；每晚成功一次即止，失敗 ≤3 次、間隔 ≥20 分，
  共用讓位 10:10／挑戰停。F ⛔ 不探 stats、⛔ 不寫異動訊號；晚間告警對 F 不武裝（R4）。
- 賽別：`POSTSEASON_EVENING_KINDS`（預設 `A,E,C`；只收不重複的 A／E／C，含 D 或其他值 exit 64）。晚間 scrape 讀它，⛔ 不讀 plist 的 `REFRESH_POSTSEASON_KINDS`（那是每日鏈／live worker 的設定，plist 裡保留不動）。
- 每次喚醒：
  0. **動作條件**（#365）：「一晚」＝台北 12:00 起到次日 09:45（延長賽跨 24:00 仍屬同一晚；09:45–12:00 不屬任何一晚）。
     讀 #364 J1 寫的今日賽程檔 `POSTSEASON_TODAY_SCHEDULE`（預設 `logs/daily-schedule-today.json`；只認 `schema_version == 1`、`stage` ∈ decide／after_scrape、`date`＝該晚；排定場＝`games[]` 中晚間賽別且 `game_date == date`，**不看 `present_status`**，其他欄位忽略）：
     該晚有晚間賽別的排定場，或狀態檔有待辦（`halted`、`pending_sync`、`signals_unsynced`、未結事件、目標窗內未終態的 box／PA）→ 照下列流程跑；
     兩者皆無 → `plan → quiet`：**不寫狀態檔、不連 DB、不連 stats、不取鎖**，連 `boxpa-plan --dry` 都不跑，log 只留這一行。
     賽程檔缺、壞、日期不是該晚 → `fallback_db`：連本機 DB 查該晚 `cpbl.games` 有無晚間賽別的場（⛔ 不判 quiet，避免 J1 沒跑時連坐晚間鏈）。
     判定與理由記在狀態檔 `gate`，log 另有「動作條件：…」一行；`plan --dry` 另印 `gate`、`kinds`、`targets`（該晚目標場）。
  1. `plan`：不取鎖；到期才以 httpx **唯讀**讀 `stats.cpbl.com.tw/api/proxy/v1/games/schedule`（**只查該晚有排定的賽別**∪待辦所屬賽別 × 上月／本月／下月＋未結事件所在月份；跨月界不放掉前月，stats 沒回到的場次不當作已解決），與本機 DB 比對。
     事件只有三類：stats `FINISHED` 但本機未完成、stats 有本機沒有的 `(year, kind, sno)`、日期或主客異動。沒有事件就結束，**不連 www**。
     stats 資料不寫賽程／狀態表、不作完賽依據（判準仍是 `cpbl.completion`）；唯一例外是 #268 D1 待更新訊號：新場次／異動寫本機 `cpbl.official_change_signals`（migration 075），同步對帳通過或偵測不再成立才寫 `resolved_at`，首頁／季後頁／日曆據此標「賽程待更新」（`official_change_not_ingested`）。此表隨三表一起同步到 prod（每日鏈與晚間鏈共用 `sync_postseason_results`，需求方裁定 6142744045）；本機表變了而三表沒變（www／同步失敗、對帳通過後才解決）時，晚間鏈另走一次**僅訊號變動**的同步（plan／sync-due 回 `signals`；同一條已驗證備份→同步→對帳路徑，同樣受 halted／68 停當晚／讓位 10:10 約束）。⚠️ prod 須先部署含 075 的映像，否則同步在此表失敗（同 073 前例）。
  2. 有事件：取 refresh lock，E／C 跑既有 `_postseason_games_step`、A 直呼既有 `scrape_games(year, year, "A")`（www getgamedatas），只抓冷卻已過的賽別（請求以賽別為單位，冷卻亦以賽別計）。每事件最多 3 次、間隔 ≥20 分鐘；
     挑戰類失敗第 2 次即停止當晚所有 www（`www_blocked_at`，隔日 12:00 後才解除）；10:10 前後（09:45–10:15）讓位給每日鏈。
     **`P-A-FETCH-GATE`**（#343 裁定 6361673244 第 1 項；放行集合依 #365 規劃 4、#343 PLAN-r6 §3.8）：該晚**每一場** A 的 stats 狀態都在放行白名單 `{FINISHED, POSTPONED}` 才對 A 發 www；
     `RESERVED`（保留賽可能帶非零比分）、`START`、`SCHEDULED`（含尚未開賽）、未知字、缺值、任一 A 列的 `PreExeDate` 不是嚴格 `YYYY-MM-DDTHH:MM:SS` 有效日期時刻（週日期、基本格式、時區尾碼等都不收）、最近一次 stats 讀取失敗一律擋
     （reason `a_reserved`／`a_in_progress_or_pending`／`a_status_unknown`／`a_date_unknown`／`probe_unavailable`）。閘門讀 stats 的**未去重原始 A 列**（狀態檔 `a_stats_rows`）：
     每列只解析一次，同一場取最新 `PreExeDate`（與回傳順序無關）、當晚判定都用這個解析值（不讀 `game_date` 字串），同時刻多筆時任一筆非放行即擋。stats 回應必須是明確的 `Data.Games` list（`[]`＝合法空月份）；
     `{}`、缺 `Data`／`Games`、`null` 都算讀取失敗（不會清空賽程）。擋下時結果抓取、box／PA 明細、先發時點都不抓 A（記 `a_fetch_gate`，不計次、不寫冷卻帳本）。
     保留賽那晚的 A 交隔日每日鏈。⚠️ 閘門只管 www 抓取，不管同步：該晚若本機已有其他待同步變化或待同步的異動訊號（`pending_sync`／`signals_unsynced`），
     既有的 `POSTSEASON_RESULTS_ONLY` 同步仍會照常執行並整表帶上 `games`（上游已接受的殘餘風險：手動或他卡路徑寫入的部分比分會隨之同步）。
     只擋 A；E／C 與 stats 逐球重抓不受影響；沒有關閉開關。代價（需求方已接受）：同晚多場時先結束者延到最後一場終局後送達；手動或他卡在賽中抓 A 仍會寫入部分比分。
     晚間鏈內部的 A 完賽判定用每日鏈判準 `daily_chain_completed_games_sql`（官方 final 或證據；比分不作依據），E／C 不變。
  3. 本機有變化：`POSTSEASON_RESULTS_ONLY=1 SKIP_SCRAPE=1 BACKUP_DIR=<晚間專用> bash scripts/refresh-cpbl-prod.sh`
     ＝已驗證備份 → 只同步 `games`／`game_schedule_status_revisions`／`game_source_revisions`／`official_change_signals` → `/api/info` data-only 對帳。
     不訓練、不 build-features、不 migration、不同步 074 公告表、**不寫 prod refresh 標記**。
- **每晚首次同步前備份一次**（#365，P-EVENING-BACKUP；需求方裁定 #343 6361011713 第 2 項、6361069621）：同一晚第一次寫 prod 的同步
  （`POSTSEASON_RESULTS_ONLY` 或 `POSTSEASON_BOXPA_ONLY`）照常備份並驗證，路徑＋sha256 記進狀態檔 `night_backup`；同晚之後的同步由
  `backup-plan` 判可沿用時帶 `REUSE_VERIFIED_BACKUP`／`_SHA256`，`refresh-cpbl-prod.sh` 在同一行程、緊接同步前重驗（存在、位於本次 BACKUP_DIR、sha256 相符）
  才略過備份，log 記 `沿用 night_backup=<路徑>`；任一不符就照常重備（fail closed）。09:45–12:00 的同步一律重備；首次備份在驗證前失敗不記，下一次仍算首次。
  每次喚醒的使用紀錄（結果同步與 box／PA 同步都算）寫進 `last-postseason-evening.json` 的 `backup_uses`；結果鏈有嘗試、或只有 box／PA 同步用到備份時，
  另寫本機 `refresh_log`（detail 的 `backup`：「沿用 night_backup=…」／「新備份 …」）。refresh_log 寫入失敗時紀錄保留在狀態檔，**下次執行到 `finish` 時**才補寫（`plan → quiet`、或結果鏈與 box／PA 都 idle 而提前退出的喚醒不會執行 finish，補寫可能延後；紀錄不會遺失）。
  回退：`touch logs/postseason-evening-backup-per-sync.enabled`＝每次同步都備份（`POSTSEASON_BACKUP_PER_SYNC_FLAG` 可改路徑；下次喚醒生效、不需重新 bootstrap），`rm` 即回每晚一次。
  代價（需求方已接受）：還原粒度變粗——同晚後面的同步若寫壞，只能退回該晚首次同步前。
- 備份範圍：`backup-prod-db.sh` 備的是**整庫**（cpbl schema＋主站 public）。晚間鏈用獨立的 `POSTSEASON_BACKUP_DIR`（預設
  `~/Library/Application Support/cpbl-analytics/backups-postseason-evening`，保留 3 份），**不輪替掉每日鏈的 7 份**；
  備份腳本自身在參數守衛後設 `umask 077`：新建目錄 0700、檔案 0600（每日與晚間共用；既有備份權限不回頭處理）。
  資料寫錯時只考慮還原 **cpbl schema**，⛔ 不還原主站 public；還原屬破壞性 prod 寫入，發生時交需求方決定。
- 排他：與每日／每週排程共用 `/private/tmp/cpbl-analytics-refresh.lock`。公告 owner 持有時有界等待；其他一律 exit 75，**不刪、不搶**（即使 pid 已死）。
- 紀錄：`logs/postseason-evening-state.json`（跨次狀態）、`logs/last-postseason-evening.json`（最終狀態與時點）、`logs/postseason-evening-YYYYMMDD.log`；
  本機 `refresh_log` 只在嘗試 www／同步時寫一列（scope `postseason-evening`）。
- 時點：T1＝stats 首次觀測（官方發佈的上界近似）、T2＝本機狀態修訂表首見、T3＝三表（＋訊號表）同步＋對帳完成、T4＝使用者可見（只能以正式 Chrome 抽樣）。
  跨過 24:00 照實記錄實際日期時刻，不改寫成賽事日；由隔日每日鏈補上的事件記 `unreached`（`resolved_outside_evening_chain`），**不算同晚達成**。
- 錯誤即停：data-only 對帳不等（refresh 回 68）→ 記失敗並**停止當晚**（`sync_blocked_at`，隔日 12:00 後重試未同步的變化）；
  其他同步非零（64–67、psql／schema 錯誤、備份失敗）→ 狀態檔 `halted`，launchd 觸發時另 `launchctl bootout`；之後每次喚醒直接退出，
  直到人工檢視後把 `logs/postseason-evening-state.json` 與 `logs/last-postseason-evening.json` 兩檔的 `halted` 都改回 `null`（偵測器讀後者，閒置喚醒不重寫它）。www 成功但本機 C 列仍為 0 → 只停該項（`needs_owner_decision`），交需求方，不換工具、不繞道。
- 晚間跑過後隔日每日鏈若出現挑戰類失敗：具名本機角色 bootout 本 job 並回報（以 `logs/last-launchd-status.json` 核對；本鏈不自動判讀它）。
- **TM 重抓**（#365，P-TM-RECHECK）：本機首見完賽（`finished_first_seen` 的 `finished_at`，沒有時用 `first_seen_finished_at`）後滿 `POSTSEASON_TM_RECHECK_MIN`
  分（預設 45；非正整數 exit 64）→ 目標窗內已送達（或更正待同步）的場以 `reopened_tm_recheck` 重開，每場只做一次（box／PA 紀錄 `tm_recheck {due_at, fetched_at, outcome}`，
  outcome ∈ changed／unchanged／failed／quota_exhausted），跑一次既有 `boxpa-tracking`（只打 stats、不連 www、
  不寫冷卻帳本），之後照既有 PA build → sync（同步額度仍以場計 2 次，不新增重試）。晚間鏈**沒有** E／C 進階 leaderboard 重抓（P-LB-RECHECK 已刪，#343 裁定 6361673244 第 2 項）。
- 回復（各自可單獨執行）：排程＝`launchctl bootout gui/$(id -u)/com.cpbl.postseason-evening` 並移除 LaunchAgents 連結；
  程式＝revert 本卡 PR（主 checkout fast-forward 後下一次喚醒即回舊碼；舊碼載入新狀態檔時多出的 `night_backup`／`gate`／`a_fetch_gate`／`backup_uses`／`tm_recheck` 原樣保留不讀；
  A7 之後才 revert 時，bootout 與 revert 授權一起向需求方請示，⛔ 不預先執行）；
  只退備份規則＝per-sync 旗標（見上）；資料＝見上方備份範圍（晚間出錯時先複製保全該晚 `night_backup` 再做任何操作）。
- 常設前提（恢復安裝時才適用）：Mac 晚間保持喚醒且登入（不改個人電源設定，只記錄）、登記表 `expected_installed=true` 且主 checkout 在含它的 main；
  因停止條件停用前先處置本機未解決的 `official_change_signals`（否則每日鏈會持續把它鏡像成公站「賽程待更新」）。

### 先發 23:00 時點（#342；旗標預設關，啟用另需授權）

依中職「官網於比賽前一天公布先發」慣例，每場前一天 23:00 固定抓官網一次、只更新先發投手並同步正式站（需求方裁定 #342 6405678916／6405698649）。邏輯在 `src/cpbl/ingest/starter_watch.py`，接線在 `postseason_evening`（plan／scrape／record-sync），⛔ 不新增 launchd job。

- 時點：每場 `F＝開賽前一天 23:00`（S＝狀態檔 stats `PreExeDate`；改期後新 S 的 F 自動成為新時點）。F 起第一次喚醒抓該賽別 getgamedatas 一次（同晚同賽別合併）；只對 stats `SCHEDULED` 的 A／E／C 場（⛔ 不含 D）；本機 games 已有先發**不算**已處理（可能是改期前舊日期的），每個 F 都抓一次、結局看這次抓到的目前賽前 entry。待抓期間最新賽程已改期或不再是 `SCHEDULED` ⇒ 記 `superseded`（不抓、不通知，新 S 的 F 另起一筆）。同晚 A 有事件／#292 時點時，A 也只走本路徑（既有晚間 A 抓取會在 `www_marker` 失敗，#365 既有行為）。共用賽別冷卻 20 分、挑戰停、`halted`、68 停當晚；被擋只延後、不計次，最遲 01:00，過了記 `missed`。休兵日也會醒（狀態檔賽程，或 23:00–01:00 唯讀查本機 `games` 當場比賽日）。
- 只寫先發：目標場 `games.home_starter_id`／`away_starter_id` 設成目前賽前 entry 的值（與 `upsert_games` 對這兩欄同語意：官網空就寫空；本機已有比分或 `delay_kind='保留'` 的列不動、不新增列），修訂表只記目標場賽前 entry（同組有終局／保留／非零比分整組不碰）。因此不受 `P-A-FETCH-GATE` 約束（閘門判定未改）；有變化才走既有 `POSTSEASON_RESULTS_ONLY` 同步。
- 失敗通知：抓取失敗（`failed`）、抓完先發仍空（`empty`）、01:00 前沒抓成（`missed`）、寫入後同步失敗（`sync_failed`）⇒ 本機通知（重用 `scripts/schedule_watch.py` 的 `notify`；⚠️ osascript rc=0 不是送達證據）＋持久檔 `logs/starter-watch-alert.json`（開賽後不再列）；由隔日每日鏈補上。紀錄在狀態檔 `starter_watch`。
- log 辨識：本路徑寫進 `logs/postseason-evening-*.log` 的行以 `starter-watch ` 開頭；www 導頁記 `WWW_REQ card=342`／`WWW_NAV card=342`（src=342）。shell 既有的 `plan → scrape`、`scrape → changed`、`sync exit=` 等行照舊，`plan` 的理由為 `starter_watch` 時由 `starter-watch plan …` 行標出。
- 旗標：`logs/starter-watch.enabled`（`POSTSEASON_STARTER_WATCH_FLAG` 改路徑；持久檔 `POSTSEASON_STARTER_WATCH_ALERT`）。存在＝開，`touch`／`rm` 下次喚醒生效。`plan --dry` 另印 `starter_watch`（`enabled`、此刻的 23:00 目標，不查 DB）。
- 已知未解：開賽前 1 小時才公布等例外不處理（需求方 6405678916）。重播證據：`uv run python tests/starter_watch_replay_harness.py --out <報告.json>`（#342 exec-1 REPLAY）。
- 回復：`rm logs/starter-watch.enabled`（行為回到 #365 基準）；撤碼以 revert 合併 commit。

### 先發查核時點（#292 S11 A1；旗標預設關，啟用另需授權）

官方先發投手（www getgamedatas `HomePitcherAcnt`／`VisitingPitcherAcnt` → `games.home_starter_id`／`away_starter_id`，原始 payload 進 `game_schedule_status_revisions`）
除每日鏈之外，由晚間鏈在下列時點再查一次（需求方裁定 #292 6184111089；容許窗 D9、重送 D2，規劃確認 6184976448）。邏輯在 `src/cpbl/ingest/starter_checkpoints.py`，接線在 `postseason_evening.plan`。

- 時點（S＝狀態檔中最近一次 stats `PreExeDate`；F＝本機觀測到該場「未完賽→完賽」轉變的時刻；**首次看到時就已完賽的場次沒有 F、不產生 F+60**，狀態檔 `finished_first_seen` 的舊字串值也不當錨點）：
  `S-60`（最遲 S−40，失敗不重送）、`S-30`（須早於開賽，開賽整點不算；失敗於 ≥20 分後重送 1 次，同樣須早於開賽）、`F+60`（最遲 F+90，失敗於 ≥20 分後重送 1 次）。
  launchd 依晚間鏈的間隔喚醒（見 `docs/SCHEDULE_TIMELINE.md` §1.5），實際執行通常晚 0 到一個間隔；挑戰類失敗不重送；鎖被占、冷卻、讓位 10:10 只延後不計次；超過最遲時刻記 `missed`（被挑戰停／對帳停擋下記 `blocked`），⛔ 事後補打。
  S−60／S−30 只對未開打場次（stats 狀態 `START`／`FINISHED`／`POSTPONED`／`RESERVED` 以外）；取不到 S ⇒ `start_time_unknown`；延賽／保留 ⇒ F+60 記 `no_final`，改期後依新 S 產生新時點，舊錨點的待辦一看到新時程即結清（`rescheduled`），⛔ 再以舊時刻抓取。www `GameDateTimeS` 只並列記錄（`www_start_raw`／`start_mismatch`），以 stats 為準。
- 抓取與送達都沿用既有路徑：plan 回 `scrape`（理由 `starter_checkpoint`；與同賽別事件合併成一次），只抓目標賽別，共用 www 冷卻帳本、挑戰停、`halted`／68 停當晚。
  本機 E／C 指紋（`local_signature`）含兩隊先發欄位與「每場目前觀測版本」（依 `last_seen_at` 的 payload_hash 集合），修正、撤回、**改回舊值（A→B→A）**都會觸發既有 `POSTSEASON_RESULTS_ONLY` 同步；同內容重抓不觸發。
- 旗標：`logs/postseason-starter-checkpoints.enabled`（可用 `POSTSEASON_STARTER_FLAG` 改路徑）。**存在＝開**：`touch` 開、`rm` 關，下次喚醒生效、不需重新 bootstrap；開啟前已到點的時點不補建。
  預覽（不連網、不碰 DB、不寫狀態）：`uv run python -m cpbl.ingest.postseason_evening plan --dry [--now 2026-10-17T12:00:00]`。
  輸出既有三鍵 `now`／`starter_enabled`／`points` 不變；#365 另加 `gate`（`decision`／`reason`）、`kinds`、`targets`（該晚目標場；賽程檔不可用時 dry 不查 DB、`targets` 為空）。
  #365 起 A 也會產生時點，但 `P-A-FETCH-GATE` 的放行集合只有 `FINISHED`／`POSTPONED`（`SCHEDULED` 不放行）：**A 的 S−60／S−30 在開賽前一律被擋**
  （記 `a_fetch_gate`、不計次，過最遲時刻記 `missed`），實際上抓不到 A 的賽前先發；A 的 F+60 要等該晚每一場 A 都 `FINISHED`／`POSTPONED` 才會放行。
  ⇒ A 的賽前先發公告若要同晚取得，須另案（#342），⛔ 不得以關閉閘門達成。
- 紀錄：狀態檔 `starter_checkpoints`（每時點 `key／point／phase／due_at／deadline_at／fired_at／attempts[]／outcome／sync_code`）、`finished_first_seen`；`last-postseason-evening.json` 的 `starter_checkpoints` 為摘要。
  outcome ∈ `changed／unchanged／failed／missed／blocked／start_time_unknown／no_final`；`phase`：S 兩點 `pregame`、F+60 `postgame`（**開賽後觀測，⛔ 不是賽前公告**）。
- ⚠️ 時間語意：`fired_at`、修訂列 `fetched_at`（首見）／`last_seen_at`（最後一次看到）都是**本機觀測時刻**，⛔ 不是官方公布時刻；任何層都不得產生或宣稱「公布時刻」。`last_seen_at` 只留最後一次，不能重建每次查詢歷史——查詢歷史以時點紀錄為準。
- 同步的提交邊界（演練見 #292 E4）：四表各自一次 `--single-transaction`、逐表提交。寫入前的參數／目錄（64）、本機 freshness 基準（65）、已驗證備份失敗 ⇒ 四表都未寫；第 k 表的寫入前檢查（欄位守衛、序列名 66、payload 斷言 67、序列遙測）或交易失敗 ⇒ 前 k−1 表已提交（`games` 投影可能先於修訂證據更新；舊修訂列不刪不改，下一次成功同步收斂）；68 ⇒ 四表已寫入。
- 正式站讀取（C-1 以 E-4 為錨點）：`GET /api/v1/games/4/report?season=2026&kind_code=E&context_only=true` 取 `journey_context.context_hash` →
  `GET /api/v1/games/4/report?season=2026&kind_code=E&next_kind=C&next_sno=1&context_hash=<hash>`，讀 `comparison.game.{away,home}_starter`；C-2 起錨點改前一場 C、讀 `next_game.*_starter`。另 `/api/v1/games/calendar` 的 `home_starter`／`away_starter`。
  已知限制（D7，A2 修）：A→B→A 時 report 的賽前選版仍依 `max(fetched_at)` 選到 B；日曆依 `games` 顯示 A。
- 停止與恢復（晚間鏈被時點連坐停止時）：① 先 `rm` 旗標；② 讀 `logs/postseason-evening-YYYYMMDD.log` 與同步 log 判斷失敗類別，production 狀態未明先停、交 PM，⛔ 盲目重跑；
  ③ 依上方〈錯誤即停〉把兩份狀態檔的 `halted` 改回 `null`；④ 若已 bootout：`launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cpbl.postseason-evening.plist`（避開 09:30–10:30、21:00–21:15）；
  ⑤ 確認下一次喚醒 log `plan → idle`／`scrape`、`launchctl list | grep postseason-evening` 有載入、`last-postseason-evening.json` 的 halted 為 null、schedule-watchdog 未報 FAILED；⑥ 68（停當晚）不需人工，隔日 12:00 後自動重試，不調時段補洞。各步由具名本機角色在需求方授權下執行。

## 11. 外部告警（#358；healthchecks.io，信件推播到手機）

每日鏈、晚間鏈與本機服務（DB／redis 容器）出事時，要有 **Mac 以外、Mac 睡著時也收得到**的訊號（#358 驗收 1、5）。
做法是「沉默就告警」：Mac 端只送 ping，告警由外部服務在**期限到還沒收到成功**時發出（需求方裁定 6348735853 第 1、2 項），
通知目的地與 #353 共用同一個信箱（同裁定第 3 項；偵測器不共用）。模組：`scripts/alert_ping.py`（stdlib、相容系統 Python 3.9）。

- **金鑰**：只放主 checkout 的 `.env`（已在 `.gitignore`），由需求方親自填（裁定第 8 項；⛔ AI 不經手）：
  `CPBL_HC_PING_KEY`（專案 ping key，網址形狀 `<ping-base>/<ping-key>/<check 名>`）、`CPBL_HC_API_KEY`（Management API，可寫；晚間鏈武裝用）。
  選填：`CPBL_HC_PING_BASE`、`CPBL_HC_API_BASE`、`CPBL_HC_TIMEOUT_SECONDS`（預設 10 秒，最多 3 次）。⛔ 不從行程環境讀金鑰。
- **檢查設定**（只印 set／missing，不印值、不連網）：`python3 scripts/alert_ping.py status`
- **fail-open**（驗收 6，6429229525）：ping 逾時、斷網、服務錯誤、金鑰缺席都只在 stderr 留一行遮罩過的摘要，⛔ 不改呼叫端的退出碼與狀態寫入。
  ping 遺失只會變成稍晚的期限告警，不會變成假成功。只送狀態與 exit code，⛔ 不送 log 內容。
- **check 名**：`daily`、`evening`、`services`、`test`（故障注入專用）。故障注入時以行程環境 `CPBL_ALERT_SLUG_OVERRIDE=test`
  把所有 ping／API 改道到 `test`，⛔ 不碰正式 check。

### 正式站沒更新時，誰會知道（#477）

會收到通知：

- **一軍缺賽果**：隔天下午 GitHub 的 `Results check` 開一張 Issue 指派給需求方。同一場只通知一次，改期後又缺也不再通知；不會自動關閉，補齊後由需求方自己關。沒有指派成功時工作流程變紅，隔天再補（`docs/SCHEDULE_TIMELINE.md` §1.9）。Mac 開著並登入時，schedule-watchdog 也會報「正式站缺賽果」。
- **正式站連不上，或算不出有沒有缺賽果**：`Results check` 變紅，GitHub 通知；schedule-watchdog 報 `B_UNREACHABLE` 或 `B_UNAVAILABLE`。
- **Mac 上的資料庫或 redis 停了**：alert-watch 送 healthchecks `services`。這不影響正式站。

收不到通知：

- **打席、逐球、分項、進階數據、SABR 停更**。VPS 每日更新停擺時，只要賽果還有進來，就沒有任何通知。要查就看 VPS 的 `cpbl393-vps-season-daily` journal。
- **二軍停更、賽程沒進站**。例外是 3 月還沒有新球季一軍賽程時，日期提醒會開 Issue。
- **休季停擺**。沒有比賽就沒有缺賽果，要到開季後才看得出來。
- **檢查自己沒跑**。repo 連續 60 天沒有活動時 GitHub 會停用排程，不會另外開 Issue。

限制：GitHub 的信件或推播要看需求方的通知設定，沒有核對過。

### 11.1 每日鏈（check `daily`）

- **現況**：Mac 每日鏈停用後，沒有程式會送這個 check。healthchecks 端目前是暫停還是逾期，沒有查過。以下是停用前的設定。
- 服務端（需求方設定）：cron、時區、grace 與完成期限見 `docs/SCHEDULE_TIMELINE.md` §1.1；預期值登記在 `scripts/schedule-registry.json` 的 `alert` 段（`.alert.schedule`、`.alert.tz`、`.alert.grace_minutes`、`.alert.deadline`；裁定 6348735853 第 4 項）。
- 接線：`scripts/refresh_status.py` 的 `start` 送 `/start?rid=`，`finish` 送 `/<exit code>?rid=`（同一個 rid，由 `started_at` 決定）；**只在 `--trigger launchd` 且 label 是 `com.cpbl.scrape-daily`** 時送，手動 fallback 不送。
  狀態檔與歷史**先寫完才 ping**；`scripts/scrape-daily.sh` 本身不送 `daily` 的 ping。甲型略過日照樣是 `succeeded`，送 `/0`。
- 正式站可用性 check（`cpbl-prod-availability`，#353／#398）在非同步日的來源：同步日由 `refresh-cpbl-prod.sh` 的收尾哨兵送；
  鏈有跑但沒走到那一步（甲型 skip、爬取失敗、DB 容器沒開、`SYNC_PROD=0`、refresh 在啟動哨兵前結束、start 寫入失敗 70、可攔到的訊號）時，
  `scrape-daily.sh` 的 EXIT trap 在狀態檔寫完後以同一支 `prod_availability.py sentinel` 補跑一次（約 2 分鐘、判準相同），log 有「可用性補位」一行。
  兩者以 refresh 寫的 marker（`DAILY_SENTINEL_MARKER`）互斥：refresh 寫成功才啟動自己的哨兵、寫不進去就交給補位，同一次執行只送一個；
  補位等待上限 240 秒：逾時送 SIGTERM（哨兵以偵測器失敗告警），寬限 20 秒仍未結束就 SIGKILL（該次沒有告警，由 check 逾時涵蓋），最壞持鎖約 4.5 分鐘；不改離開碼與狀態檔。75／64／`--help` 不補位（鏈本身沒執行）。
  **現況（#512 查證）**：Mac 每日鏈停用、主站部署後的探針也隨 CPBL 移出主站而移除後，repo 內已沒有任何會自動執行的程式回報這個 check。部署流程自己會從外面核對網站，不靠它。
- 四類對應：失敗（exit 非 0）立即 down；中斷（有 start、沒有結束）與整天沒跑在期限（registry `.alert.deadline`，見 `docs/SCHEDULE_TIMELINE.md` §1.1）down；延後＝期限先 down，之後成功 ping 到達時服務端再寄一則恢復通知。
- 已知盲區：取鎖失敗（75）、參數錯誤（64）、start 寫入失敗（70）都發生在 `start` 之前，不立即送，由 `.alert.deadline` 期限涵蓋（規劃 2 §4.1）。
  ping 的結果只寫一行到 launchd stderr（`alert ping:<訊號> check=daily ok|failed|skipped`），金鑰與 URL 已遮罩。

### 11.2 本機服務（check `services`）與晚間鏈（check `evening`）

**現況**：晚間鏈與每日鏈停用後，今日賽程檔不再更新，`evening` 不會被武裝；`services` 照常。

兩者都由本機 watcher `scripts/alert_watch.py`（launchd job `com.cpbl.alert-watch`，`StartInterval` 見 `docs/SCHEDULE_TIMELINE.md` §1.6，樣板 `ops/launchd/com.cpbl.alert-watch.plist`）處理；
走系統 `/usr/bin/python3`，⛔ 不取 refresh lock、不連 DB、不動容器、⛔ 不改晚間鏈檔。本機狀態只寫 `logs/alert-watch/state.json`，ping／武裝結果一行一筆寫 `logs/launchd-alert-watch.out.log`（遮罩過）。

- **安裝**（D4，6429157634：合併後由需求方親自 bootstrap；⛔ AI 不動 launchd）：
  `ln -sf "$PWD/ops/launchd/com.cpbl.alert-watch.plist" ~/Library/LaunchAgents/com.cpbl.alert-watch.plist` 後 `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.cpbl.alert-watch.plist`。
  登記表 `expected_installed=true`：合併到安裝之間 schedule-watchdog 會報 `JOB_NOT_INSTALLED`，那是刻意的提醒。
- **本機服務停擺**（驗收 5；6418264766、D1／D2）：每次觀測讀 `pmset -g systemstate`、`sysctl -n kern.sleeptime`、`docker inspect`（兩個容器各一次，逾時 15 秒）。
  送 `/fail`（附「哪個容器什麼狀態」或「Docker 無回應」，不含 log）的條件：本次與上次都**完全喚醒**（能力清單含 `Graphics`）、`kern.sleeptime` 相同（中間沒睡）、間隔 4–15 分、兩次都停擺。
  停擺＝不是 `running`（`exited`／`created`／`restarting`／`paused`／`dead`／查無此容器），以及 Docker daemon 無回應（D1）。仍停擺時每次都再送；服務端只在狀態轉換時寄信。
  恢復或距上次成功滿 60 分時送成功 ping。睡眠、DarkWake、剛醒的第一次觀測都**不送**，所以 Mac 睡著不會誤報；最壞約 10 分鐘內響。
  服務端（需求方設定）：`services` 的 period／grace 設到允許的上限，只認明確的 `/fail`。上限實測為 31536000 秒（365 天），超過回 400（#358 exec-2a §1.4）。
- **晚間鏈**（門檻＝今晚最晚開賽加 registry `.evening_alert.deadline_after_start_minutes`，見 `docs/SCHEDULE_TIMELINE.md` §1.6；6348735853 第 5 項；plan FATAL 不立即送，第 6 項）：
  - 武裝：今日賽程檔（`logs/daily-schedule-today.json`；判法同 §10 動作條件，`date`＝今晚、排定場＝A／E／C 且 `game_date == date`，不看 `present_status`）有場，
    就以 Management API 把 `evening` 設成只對今天生效的 cron `MM HH D M *`（`Asia/Taipei`，grace＝`.evening_alert.deadline_after_start_minutes`）。晚間狀態檔 `schedule[].starts_at` 還沒有今晚每一場的開賽時刻時，
    先以 registry `.evening_alert.fallback_deadline` 為期限（D3），取得後改成開賽加 `.evening_alert.deadline_after_start_minutes`；每晚最多**成功**武裝一次、改正一次；API 失敗就在下一次喚醒再試，沒有放棄上限（#358 審核第 1 輪 blocking 2）；每次 `arm_schedule` 是查詢（GET ?slug=）＋更新（POST）兩個請求，各自最多試 3 次（10 秒逾時＋退避），最壞約 66 秒，仍短於喚醒間隔（registry `cadence`）。「今晚」＝台北 09:45 起到次日 09:45 前。
  - 成功：今晚每一場在狀態檔是 `FINISHED`／`POSTPONED`、`pending_sync` 為 `false`、狀態檔有 `halted` 欄且為空、兩份狀態檔都沒有 halted、`events` 每一筆都是物件且 `state` ∈ {`synced`, `unreached`}（`open`、`ingested`＝已入庫未同步、缺 `state`、格式錯、不認得的值都不算），才送成功（每晚一次）。
    欄位缺失一律不送（fail closed，結果是期限告警；#358 審核第 1 輪 blocking 1）。保留賽（`RESERVED`）不算終態，該晚會在期限告警。
  - halted：`logs/postseason-evening-state.json` 或 `logs/last-postseason-evening.json` 有 `halted` 時立即送 `/69`（同一原因每晚一次）。
  - 已知限制：系列已封王但官方仍列 `SCHEDULED` 的場（例：C-7 2026-10-27）分不出「不會進行」，會被武裝並在期限誤報（每季約 2 次）；需求方已裁定**接受誤報**、不加人工通知（#358 issuecomment-6430106528）。
    每日鏈延後或失敗時今日賽程檔不會更新，晚間鏈就不會被武裝——這種情況由 `daily` 告警涵蓋（連帶盲區）。
    晚間鏈完成後 Mac 隨即入睡時，成功 ping 會延到醒來才送，可能造成假的延後告警。
- **故障注入**（規劃 2 §7；只打 `test`、不停正式容器）：
  `CPBL_ALERT_SLUG_OVERRIDE=test /usr/bin/python3 scripts/alert_watch.py --only services --containers cpbl358-fi-redis --state <暫存檔>`
  （容器以 `docker create` 建、不啟動；daemon 無回應以只對該行程設 `DOCKER_HOST=unix:///nonexistent` 模擬）。
- **watchdog**：`scripts/schedule_watch.py` 對登記了 `alert`／`evening_alert` 段的 job 做兩件事——段落與 cadence 不一致報 `REGISTRY_INVALID`；
  主 checkout `.env` 缺金鑰報 `ALERT_NOT_CONFIGURED`（退出碼 10；「沒設定」不當成健康）。watchdog 核對不到 healthchecks 端的設定（殘餘風險）。
- 殘餘風險：watcher 沒裝或壞掉時沒有遠端訊號（本機 schedule-watchdog 報 `JOB_NOT_INSTALLED`；Mac 整天沒醒原本由 `daily` 的沉默告警涵蓋，每日鏈停用後沒有替代）；
  `pmset` 判準已以 FI-S4 一夜取樣驗證（#358 exec-2c）：落在 DarkWake 的 18 筆取樣 systemstate 都是 `CPU Network`、判 not_awake、零 ping；限制是取樣由使用者程序觸發、非 launchd，且單夜／單機／AC。

### 11.3 輪換、止血與回復

- 輪換：在 healthchecks 重新產生 key，需求方改主 checkout `.env` 的值即可；每次執行都重讀 `.env`，不需重新 bootstrap。
- 立即止血：需求方清空 `.env` 的兩個金鑰 → 所有 hook 不再動作，排程照舊執行。
- 服務端：需求方在 healthchecks 暫停或刪除 check。
- 殘餘風險（規劃 1 §8）：第三方服務中斷時沒有告警；服務端排程設定與 `scripts/schedule-registry.json` 的 `alert` 段可能漂移（本機核對不到 SaaS 端）；
  「服務端通知送不出去」不在沉默告警涵蓋內。
