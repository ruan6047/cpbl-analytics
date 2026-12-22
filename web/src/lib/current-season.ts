// 伺服器端資料快取鍵用的本季（#490）。只給 api-cache.ts 用；頁面顯示的本季走 season-scope.ts。
//
// 為什麼要進鍵：不帶球季的請求，網址在開幕日前後相同；Next 資料快取過期後仍會先回一次舊內容，沒人造訪就
// 沒有時間上限。鍵含本季，切換後的下一次請求就是新鍵。
//   - 本季由 API 決定（/api/v1/seasons 的 current_season），⛔ 不用主機年份推。
//   - 行程內記 60 秒；台北日期一換就作廢，開幕日 00:00 不必等。
//   - 取不到不拋錯：沿用上次的值，10 秒內不重試（API 掛掉時不讓每個請求都多等一次逾時）；
//     從未取得時回 "unknown"（與任何回應的球季都不符，期間不共用，見 api-cache.ts），拿到後自然換鍵。
import { fetchApiJson } from "./fetch-result.ts";
import { taipeiDate } from "./taipei-date.ts";

const TTL_MS = 60_000;
const RETRY_MS = 10_000;
const TIMEOUT_MS = 2_000;

type Memo = { value: string; day: string; until: number };
const memos = new Map<string, Memo>();
const inflight = new Map<string, Promise<string>>();
let fixed: string | null = null;

async function load(base: string, day: string, now: number): Promise<string> {
  let value: string | null = null;
  try {
    const d = await fetchApiJson<{ years?: number[]; current_season?: number }>(base, "/api/v1/seasons?kind_code=A", TIMEOUT_MS);
    const season = d.current_season ?? d.years?.[0];
    if (season != null) value = String(season);
  } catch { /* 沿用上次的值，見檔頭 */ }
  const memo = { value: value ?? memos.get(base)?.value ?? "unknown", day, until: now + (value == null ? RETRY_MS : TTL_MS) };
  memos.set(base, memo);
  return memo.value;
}

export function cacheSeason(base: string, now = Date.now()): Promise<string> {
  if (fixed != null) return Promise.resolve(fixed);
  const day = taipeiDate(new Date(now));
  const memo = memos.get(base);
  if (memo && memo.day === day && now < memo.until) return Promise.resolve(memo.value);
  const key = `${base}|${day}`;
  let p = inflight.get(key);
  if (!p) {
    p = load(base, day, now).finally(() => inflight.delete(key));
    inflight.set(key, p);
  }
  return p;
}

/** 測試替身：固定本季，不發請求。產品程式不得呼叫。 */
export function setCacheSeasonForTest(value: string): void {
  fixed = value;
}

/** 清掉記憶與替身。產品程式不得呼叫。 */
export function resetCacheSeasonForTest(): void {
  fixed = null;
  memos.clear();
  inflight.clear();
}
