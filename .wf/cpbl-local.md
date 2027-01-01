# CPBL 專案注意事項

只寫 CPBL 特有、框架沒有的規定。程式準則見 `AGENTS.md`，操作步驟見 `docs/AI_RUNBOOK.md`。

## 專案位置與責任

- 新卡開在 GitHub Issues 與 user Project #10（`.wf/config.json`）。
- 專案 PM：「cpbl 的專案 PM」對話（Claude Code），替補是「cpbl 的共同協調」。來源：[裁定](https://github.com/ruan6047/cpbl-analytics/issues/462#issuecomment-7151611415)、[需求確認](https://github.com/ruan6047/cpbl-analytics/issues/462#issuecomment-7151741133)。
- 共同協調：「cpbl 的共同協調」對話（Claude Code），替補是「cpbl 的專案 PM」。來源：[#465](https://github.com/ruan6047/cpbl-analytics/issues/465)。
- 已知限制：兩者都在 Claude 上，額度用完時同時不可用，這時只停新案、拆分與方向提案，已開的卡照常進行。
- 方向看 `docs/ROADMAP.md`；產品設計看 `docs/PRODUCT_UX_BLUEPRINT.md` 適用段落；架構看 Runbook §3「架構參考」。設計定案不代表已交付。

## 工作樹與本機資源

- 主 checkout `~/Dev/cpbl-analytics` 必須停在 `main`：本機排程直接從它執行。分支工作一律開獨立 worktree。
- PR 合併後，任務 PM 在結案前把主 checkout 快轉到 `origin/main`（Runbook §7.2.1），並在請求合併授權時一併問需求方。有未提交差異或不能快轉就停下交共同協調，不 stash、不覆蓋。
- 本機 DB、服務、排程與既有 worktree 由多個對話共用。任務是否要等排程，見 `docs/SCHEDULE_TIMELINE.md`；時刻以 `scripts/schedule-registry.json` 為準。
- **worktree 不等於 DB 隔離**：沒設 `DATABASE_URL` 也沒有 `.env` 時，pytest 可能連上共享 `cpbl` 並寫入。沒有 DB 授權的測試要把 `DATABASE_URL` 設成不可達，並如實列出略過項（`docs/DATABASE_CONTRACT.md` §2；[#358](https://github.com/ruan6047/cpbl-analytics/issues/358#issuecomment-6462486937)、[#353](https://github.com/ruan6047/cpbl-analytics/issues/353#issuecomment-6464593800)）。
- 派工指定的 worktree 無法寫入時停下回報 PM，不要改到其他使用中的 worktree 交付（[#383](https://github.com/ruan6047/cpbl-analytics/issues/383#issuecomment-6467687412)）。

## DB 寫入與 migration

- 同一環境的 `cpbl` schema 同時只有一個 migration 寫入者；schema 與 data migration 不並行，互相依賴的依序合併。
- 破壞性 DDL 或大量資料轉換要獨立卡，並取得需求方授權。
- 正式庫的 migration 只由本 repo 的部署流程執行，只跑這次新增的檔，先備份整個 `cpbl` schema 並確認可讀。不得在正式庫跑整套 `migrate()`，也不臨時手改。已核定的單檔程序（#396 的 081、#478 的 080）照原程序，同樣先有已驗證備份。
- 新程式讀新欄位或新表時，備份與 migration 要先於新程式上線；API 啟動不會自動 migrate。`/api/info` 成功不能代替受影響端點的驗證（[#357](https://github.com/ruan6047/cpbl-analytics/issues/357#issuecomment-6462181389)）。

## 部署與資料刷新

- 產品變更、部署、資料刷新是三件事，分別授權與驗證。合併不等於部署。
- 部署只有一個入口：本 repo 的〈Deploy〉（Runbook §7.3），需需求方授權。
- 新卡在需求階段寫一行「部署規模：不部署／小／中／大，理由」，這是預估，不是授權。驗收時執行 `python3 scripts/change_scale.py <合併前> <合併後>`，以程式結果為準，不同就寫一句原因；實際較大時，部署前告訴需求方。
  - 不部署／小：線上程式沒變。中：只換前端、後端或兩者。大：migration、正式資料、套件、Dockerfile、部署設定、寫入鎖、賽中更新程式。
  - 改正式資料不在檔案裡，要人工寫「大」。
- 卡面沒寫的正式資料寫入不做。同步、冷卻與止損見 Runbook §3。
- 本機資料對齊與正式寫入是兩個授權，不能由其中一個推得另一個（[#316](https://github.com/ruan6047/cpbl-analytics/issues/316#issuecomment-6230391915)）。

## 產品交付完成判定

- 資料產品的卡，需求與規劃要寫清楚：內容來自哪個正式資料、經哪條更新鏈到哪個頁面、多久內要反映新資料，並列入驗收。
- 承接正式站成果的卡，要在真實正式資料下證明一般點擊進入、重新載入、資料更新後都正常。CI、合併、部署成功或 fixture 測試不能代替。
- 產品、部署、資料、設定需要分別授權時，在需求或規劃階段就講明。只完成一段時說明剩下哪段，不稱整體已修復。

## 專案規範

- AGENTS.md：修改程式、資料呈現或主站介接時，對照「修改程式碼的準則」「子專案契約」「給 AI 的工作備忘」。
- docs/design/UI_UX_SYSTEM.md：修改 web UI 時，對照 §1、§2、§4、§5、§6、§7、§10 的適用契約；建議不等於已核定，遇衝突先停該項回報。
- docs/design/GAME-PAGE-THREE-STATES.md：修改完賽態記分條時，只依已核可的 §1.1.1；其餘待人工審的章節沒有核定效力。
- docs/AI_RUNBOOK.md：處理 Dependabot PR 時，照 §7.2.2 的決策邊界與步驟。
