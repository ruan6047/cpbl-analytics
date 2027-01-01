# Ruan's CPBL Lab

中華職棒數據網站：賽中觀賽、賽後分析、本季數據與單場賽前勝率。已上線 https://cpbl.ruan-ruan.com ，是 [PersonalWebsite](https://github.com/ruan6047/PersonalWebsite) 的子專案。

技術：Python（FastAPI、psycopg3、LightGBM）、PostgreSQL 17、Redis、Next.js。

## 快速開始（本機）

```bash
uv sync
docker compose up -d db
cp .env.example .env
uv run cpbl-backfill                      # 套 migration、回填 1990–2024 逐年資料

# 本季資料：官網爬蟲要先裝瀏覽器
uv sync --group scrape && uv run playwright install chromium
SYNC_PROD=0 scripts/scrape-daily.sh       # 只更新本機庫

uv run uvicorn cpbl.api.main:app --reload --port 4001   # http://localhost:4001/api/info
cd web && npm install && npm run dev                    # http://localhost:3000
```

macOS 訓練模型要在容器內跑：`docker compose run --rm api cpbl-train`。

## 去哪裡看

- 方向：[`docs/ROADMAP.md`](docs/ROADMAP.md)；產品設計：[`docs/PRODUCT_UX_BLUEPRINT.md`](docs/PRODUCT_UX_BLUEPRINT.md)
- 架構、指令、更新、部署與陷阱：[`docs/AI_RUNBOOK.md`](docs/AI_RUNBOOK.md)
- 程式準則：[`AGENTS.md`](AGENTS.md)

## 資料來源

歷史逐年資料來自 [`ldkrsi/cpbl-opendata`](https://github.com/ldkrsi/cpbl-opendata)（MIT），其餘由官網取得。本專案僅供學習與個人作品集用途。
