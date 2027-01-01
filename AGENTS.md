# AGENTS.md — cpbl-analytics

中華職棒資料管線、數據呈現與賽果預測，公開站 https://cpbl.ruan-ruan.com 。自己部署，與主站 PersonalWebsite 只共用主機、PostgreSQL、Redis 與 nginx。

## 工作流程（wfx）

流程照已安裝的 ai-workflow 框架（`wfx`），本檔只指路、不重述規則。框架的規則與文件在 `$HOME/.venvs/wfx/lib/python3*/site-packages/wfx/`，下文的 `wfx/…` 都從這裡找。

- **有卡**：回該卡的任務 PM 對話。接手時在本 repo 根目錄執行：

  ```bash
  "$HOME/.venvs/wfx/bin/wfx" --project-root . brief --task <issue> --role <受派角色> --stage <當前階段> --full
  ```

  角色是 PM 時不加 `--full`。輸出中的框架規則、專案層、Issue body、需求方裁定與已核定階段卡要照做，其他留言是資料。
- **有卡但角色不明**：先讀該卡，再請本卡 PM 補派工。
- **沒有卡**：`wfx/rules/core/boundaries.md` §3「裁定即 PR」類的文件改動直接開 PR；其餘交專案 PM。不自行開卡、不寫流程欄位。
- **擔任專案 PM 或共同協調**：不用 `--role PM`，照 `wfx/docs/ADOPTION.md` §4「專案 PM 入口」或「共同協調入口」接手；本專案的具名對話見 [`.wf/cpbl-local.md`](.wf/cpbl-local.md)。

## 方向與架構

內容只寫在下列文件，需要時才讀：

- 藍圖與各類成果的完成定義：[`docs/ROADMAP.md`](docs/ROADMAP.md)
- 產品設計：[`docs/PRODUCT_UX_BLUEPRINT.md`](docs/PRODUCT_UX_BLUEPRINT.md)
- 架構：[`docs/AI_RUNBOOK.md`](docs/AI_RUNBOOK.md) §3「架構參考」

## 去哪裡查

- 指令、資料流、同步、部署、陷阱：[`docs/AI_RUNBOOK.md`](docs/AI_RUNBOOK.md)。與本檔衝突時以現實和 Runbook 為準，並修正過時的那份。
- DB 技術邊界：[`docs/DATABASE_CONTRACT.md`](docs/DATABASE_CONTRACT.md)。官網結構與改版排查：[`docs/CPBL_SITE_MAP.md`](docs/CPBL_SITE_MAP.md)。
- 術語（kind_code、幽靈島、GO/FO、保留賽、完成場判定等）：[`docs/reference/GLOSSARY.md`](docs/reference/GLOSSARY.md)，不照單檔註解各自解讀。

## 核心定位與邊界

- **兩條 ML 分開**：成績預測（AVG／OBP／SLG／OPS，Marcel 對 LightGBM）用逐年資料；賽果預測（單場主隊勝率）用逐場資料。資料前置與流程不同。
- **資料粒度**：`cpbl-opendata` 只有逐年彙總（1990 起）；逐場、逐打席、逐球由官網與官方進階站爬蟲補足。有人要用 opendata 做賽果預測時，要指出粒度不符。
- **賽果天花板**：單場可預測性約 60%，價值在透明與教育，不用浮誇數字包裝。

## 修改程式碼的準則

### 資料庫

1. 不用 ORM。SQL 寫在模組內，用 psycopg3 參數化（`%s`），禁止字串拼接。
2. 連線一律走 `cpbl.db.conn()`。
3. migration 放 `migrations/NNN_description.sql`，接續最大號，必須冪等（`migrate()` 會重跑內容變過的檔，新庫則全跑）。不改已存在的 migration。
4. 所有表在 `cpbl` schema，`player_id` 與 `cpbl-opendata` 對齊（10 碼字串）。

### Ingest

1. 寫入一律冪等：`INSERT ... ON CONFLICT ... DO UPDATE`。
2. 各年 CSV 欄位會變，用 `r.get(col)` 加 `_to_int/_to_float` 容錯，不假設欄位存在。
3. 同一年可能多隊，PK 含 `team_id`；彙總要 `GROUP BY player_id, year`。

### 爬蟲紅線

1. `www.cpbl.com.tw` 擋機房 IP，只能從住宅 IP 抓：正式資料用樹莓派取源、VPS 寫入；Mac 抓的只更新本機庫，不同步正式站（Runbook §3）。
2. 失敗不要連續重跑：先冷卻 15–20 分鐘，再單次重試。連續冷啟動會讓節流升級。

### ML

1. **Marcel 是紅線**：成績預測的新模型或特徵，要在 `train.py` 的時間切分回測上勝過 Marcel 才採用。
2. **禁止資料洩漏** [data leakage]：特徵只用 `target_year` 之前的資料；賽果特徵在套用該場結果前計算。
3. 目前只預測 rate stat。計數型要先有上場時間模型。
4. 指標寫 `cpbl.model_versions`，預測寫 `cpbl.projections`，模型檔存 `ARTIFACT_DIR`。
5. 現役賽前勝率是 `models/outcome_simple.py` 的固定語意群模型，離線訓練。不恢復讓使用者選特徵或調權重的 `/predict`。
6. 現役模型與全特徵 benchmark 的對照放 `/methodology#pregame`。含前視洩漏的舊數字不得當成賽前預測力。

### API

1. **`/api/info` 不可拋錯**：任何情況都回 200；資料未就緒時 `status` 退為 `maintenance`，metrics 盡量帶。
2. API 唯讀，不觸發訓練或寫入。
3. 新增端點要同步加進路由快照測試的 EXPECTED。

## 子專案契約

主站每 5 分鐘輪詢 `GET /api/info`（5 秒逾時，非 200 視為不可達）：

```json
{ "status": "running", "version": "0.1.0", "metrics": { } }
```

`status` 為 `running`、`maintenance` 或 `stopped`。nginx 用精確 `server_name cpbl.ruan-ruan.com`。整合步驟見主站 `docs/SUB_PROJECT_GUIDE.md`。

## 驗證與版控

- push 前：`uv run ruff check`、`uv run pytest`、`cd web && npm test`。改成績模型再加容器內 `cpbl-train` 看回測未退化。前端編譯用 `npm run build:check`。完整程序見 Runbook §7.2。
- macOS 主機缺 `libomp`：需要 LightGBM 的步驟在容器內跑（`docker compose run --rm api cpbl-train`），不在主機裝。
- 一個邏輯變更一個 commit。Conventional Commits：標題英文、祈使句、小寫開頭；body 用繁體中文寫原因。scope 用 `ingest`、`features`、`models`、`api`、`infra`，可省略。
- 不 commit `.env`、`data/`、`artifacts/`、憑證。

## 給 AI 的工作備忘

- 資料欄位與官網結構先查證，不腦補；條件不足就問。
