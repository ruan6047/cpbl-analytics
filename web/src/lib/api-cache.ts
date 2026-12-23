// 伺服器端 API 成功資料的跨請求快取（#441 規劃 v2 §4.1）。只給 Server Component／server 模組用。
//
// 原則：成功共享、失敗不共享、live 語意保留。
//   - 只有「成功取得且成功解析」的 JSON 會寫入快取，依原端點 TTL 跨請求共用（保留 7e9c55c1 的請求量）。
//   - HTTP 非 2xx、斷線、逾時、壞 JSON 一律在被快取函式內拋 ApiError → 不寫入快取；轉成區塊降級
//     （settle／SourceUnavailable／metadata 中性標題）全部在快取外處理。⛔ 不可在被快取函式內 catch 後回傳
//     null／空陣列／錯誤值，否則降級結果會被保存，API 恢復後下一次請求仍顯示錯誤（違反驗收 3）。
//   - 內層 fetch 是 no-store（fetchApi）：防止 Next 另存一份原始 HTTP 回應（例如 HTTP 200 的壞 JSON），
//     那份會繞過上述「只存成功解析」的規則。
//   - 只存標頭 `X-Cpbl-Season` 與鍵的本季相同的回應（#490）：查本季與查資料可能由不同 API 行程回答，存了會讓
//     舊球季內容留在新球季的鍵裡。沒有標頭（舊版 API）等於不知道是哪一季，同樣不存。內容照常回給這次請求。
//   - 即時端點不走這裡（api.ts 的 getLive／live journey）。
import { unstable_cache } from "next/cache";
import { cacheSeason } from "./current-season.ts";
import { fetchApi } from "./fetch-result.ts";

/** 快取格式版本：改變快取內容形狀或鍵的組成時要遞增，避免讀到舊格式。 */
export const API_CACHE_FORMAT = "cpbl-490-v3-json-1";

export type SharedCache = <T>(load: () => Promise<T>, key: string[], ttlSeconds: number) => Promise<T>;

const nextDataCache: SharedCache = (load, key, ttlSeconds) =>
  unstable_cache(load, key, { revalidate: ttlSeconds })();

let sharedCache: SharedCache = nextDataCache;

/** 測試替身：node:test 沒有 Next 的 incrementalCache，以記憶體實作取代（null 還原為 Next 資料快取）。
 *  產品程式不得呼叫。 */
export function setSharedCacheForTest(impl: SharedCache | null): void {
  sharedCache = impl ?? nextDataCache;
}

/** 快取鍵：格式版本＋API 基底＋完整路徑與 query＋TTL＋本季（#490，理由見 current-season.ts）。不含任何每次請求不同的值、headers 或 cookies。 */
export const apiCacheKey = (base: string, path: string, ttlSeconds: number, season: string) =>
  [API_CACHE_FORMAT, base, path, `ttl=${ttlSeconds}`, `season=${season}`];

/** 取 API JSON，成功結果依 TTL 跨請求共用；失敗拋 ApiError、不進快取。球季不符或沒有標頭時回資料但不共用。 */
export async function cachedApiJson<T>(base: string, path: string, ttlSeconds: number): Promise<T> {
  const season = await cacheSeason(base);
  const unshared: T[] = [];
  try {
    return await sharedCache(async () => {
      const r = await fetchApi<T>(base, path);
      if (r.season === season) return r.data;
      unshared.push(r.data);
      throw new Error(`season mismatch: key=${season} response=${r.season ?? "none"} ${path}`); // 拋錯是唯一不寫入的方式
    }, apiCacheKey(base, path, ttlSeconds, season), ttlSeconds);
  } catch (error) {
    if (unshared.length > 0) return unshared[0];
    throw error;
  }
}
