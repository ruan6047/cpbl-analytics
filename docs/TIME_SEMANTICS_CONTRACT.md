# 時間語意契約 [time semantics contract]

中職只在台灣比賽：比賽日期一律用台北日，時刻一律存 UTC 的 `timestamptz`，只在邊界轉一次。做法是連線與容器都設台北時區（`src/cpbl/db.py`、`Dockerfile`）。不改 `prod_pg` 的全域時區，那會影響主站。

## 1. 三個型別

| 型別 | 是什麼 | 規則 |
|---|---|---|
| `instant` | 絕對時點（寫入、觀測時刻） | `timestamptz`；欄位 `DEFAULT now()` 合法 |
| `business_date` | 台北曆日（比賽日） | `instant.astimezone(Asia/Taipei).date()`，要明示來源時點 |
| `season` | 目前球季 | 由 `src/cpbl/api/season.py` 每次請求取值，定義見 Runbook §5「本季」；不是曆年 |

## 2. 時鐘放在哪裡

「今天」由 Python 算好當參數傳進查詢，測試可注入、歷史可重算。前端不自行推導今天，用 API 回傳的日期。

新程式不要用：

- `date.today()`、`datetime.today()`、不帶時區的 `datetime.now()`、`datetime.utcnow()`
- `date.today().year` 當球季
- 模組載入時就算好的「今天」或「本季」，它會凍結到行程重啟
- SQL 內的 `CURRENT_DATE`，或在 SQL 內把 `now()` 轉成日期

既有程式仍有上述用法，改到時再處理。

繞過連線池的查詢（例如 `docker exec psql`）不吃連線時區，SQL 要自己帶時區。

## 3. 差一天的影響看方向

- 上界（`<= 今天`）差一天是晚一點看到資料，較安全。
- 下界（`>= 今天`）與精確等於差一天會直接給錯答案，優先修。

## 4. 測試

CI 的時區維持 UTC，不得改成 `Asia/Taipei`：殘留的日界問題在 UTC 會每次失敗，不會只在某幾個小時失敗。測試用注入的日期，不依賴執行當天。
