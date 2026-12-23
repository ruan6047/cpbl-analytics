// #490：資料快取鍵用的本季。60 秒記憶、台北日期一換即作廢、取不到沿用上次值且不拋錯。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import { cachedApiJson, setSharedCacheForTest } from "./api-cache.ts";
import { memorySharedCache } from "./api-cache.testkit.ts";
import { cacheSeason, resetCacheSeasonForTest } from "./current-season.ts";

const BASE = "http://api";
const realFetch = globalThis.fetch;
let calls: string[] = [];
let season: number | "down" = 2026;

beforeEach(() => {
  calls = []; season = 2026; resetCacheSeasonForTest();
  globalThis.fetch = (async (url: string) => {
    calls.push(String(url));
    if (season === "down") throw new TypeError("fetch failed");
    return new Response(JSON.stringify({ years: [2026], current_season: season }));
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; resetCacheSeasonForTest(); setSharedCacheForTest(null); });

const at = (iso: string) => new Date(iso).getTime();

test("60 秒內只問一次 API；同時多個請求共用同一次", async () => {
  const t = at("2027-01-15T12:00:00+08:00");
  assert.deepEqual(await Promise.all([cacheSeason(BASE, t), cacheSeason(BASE, t)]), ["2026", "2026"]);
  await cacheSeason(BASE, t + 59_000);
  assert.equal(calls.length, 1);
  await cacheSeason(BASE, t + 60_000);
  assert.equal(calls.length, 2);
});

test("台北 00:00 一過立即重問，不等 60 秒", async () => {
  assert.equal(await cacheSeason(BASE, at("2027-03-26T23:59:59+08:00")), "2026");
  season = 2027;
  assert.equal(await cacheSeason(BASE, at("2027-03-27T00:00:00+08:00")), "2027");
});

test("取不到：沿用上次的值、短暫不重試，恢復後切換；從未取得時為 unknown", async () => {
  const t = at("2027-03-26T23:59:00+08:00");
  season = "down";
  assert.equal(await cacheSeason(BASE, t), "unknown");
  season = 2026;
  assert.equal(await cacheSeason(BASE, t + 10_000), "2026");
  season = "down";
  assert.equal(await cacheSeason(BASE, t + 70_000), "2026");
  const n = calls.length;
  await cacheSeason(BASE, t + 75_000);
  assert.equal(calls.length, n, "失敗後 10 秒內不重試，頁面不必每次等逾時");
  season = 2027;
  assert.equal(await cacheSeason(BASE, t + 80_000), "2027");
});

test("舊版 API 沒有 current_season：退回清單第一筆", async () => {
  globalThis.fetch = (async () => new Response(JSON.stringify({ years: [2026, 2025] }))) as typeof fetch;
  assert.equal(await cacheSeason(BASE, 0), "2026");
});

test("本季改變後，不帶球季的同一路徑換鍵、不再拿到舊季內容", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: at("2027-03-26T23:59:00+08:00") });
  const shared = memorySharedCache();
  setSharedCacheForTest(shared.impl);
  type S = { current_season: number };
  assert.equal((await cachedApiJson<S>(BASE, "/api/v1/standings", 600)).current_season, 2026);
  season = 2027;
  t.mock.timers.setTime(at("2027-03-27T00:00:00+08:00"));
  assert.equal((await cachedApiJson<S>(BASE, "/api/v1/standings", 600)).current_season, 2027);
  assert.deepEqual(shared.keys.map((k) => k[4]), ["season=2026", "season=2027"]);
});

// ── 審核 r1 F2：查本季與查資料可能由不同 API 行程回答（部署交替、各行程更新時間不同）──────────
/** 查本季回 asked；查資料回 answered()，標頭由 header 決定（回 null＝舊版 API，沒有標頭）。 */
function splitApi(asked: number, answered: () => number, header = (s: number): string | null => String(s)) {
  globalThis.fetch = (async (url: string) => {
    if (String(url).includes("/api/v1/seasons")) return new Response(JSON.stringify({ years: [2026], current_season: asked }));
    calls.push(String(url));
    const s = answered(), h = header(s);
    return new Response(JSON.stringify({ current_season: s }), { headers: h == null ? {} : { "X-Cpbl-Season": h } });
  }) as typeof fetch;
}
const readStandings = () => cachedApiJson<{ current_season: number }>(BASE, "/api/v1/standings", 600);

test("資料由還沒切季的行程回答：照常顯示、不存進新球季的鍵，之後拿到新球季", async () => {
  const shared = memorySharedCache();
  setSharedCacheForTest(shared.impl);
  let answered = 2026;
  splitApi(2027, () => answered);
  assert.equal((await readStandings()).current_season, 2026);
  assert.equal(shared.store.size, 0);
  answered = 2027;
  assert.equal((await readStandings()).current_season, 2027);
  assert.equal(shared.store.size, 1);
  await readStandings();
  assert.equal(calls.length, 2, "球季一致的回應照常共用");
});

test("回應途中切季：與任何鍵都不相符，不存", async () => {
  const shared = memorySharedCache();
  setSharedCacheForTest(shared.impl);
  splitApi(2026, () => 2027, () => "2026-2027");
  await readStandings();
  assert.equal(shared.store.size, 0);
});

test("沒有球季標頭的回應：照常顯示、不存；之後拿到有標頭的新球季才存（審核 r2 F3）", async () => {
  const shared = memorySharedCache();
  setSharedCacheForTest(shared.impl);
  let answered = 2026;
  splitApi(2027, () => answered, (s) => (s === 2027 ? "2027" : null));
  assert.equal((await readStandings()).current_season, 2026);
  assert.equal(shared.store.size, 0);
  answered = 2027;
  assert.equal((await readStandings()).current_season, 2027);
  assert.equal(shared.store.size, 1);
});

test("沒有球季標頭：內容與鍵同一季也不存，每次都向 API 取", async () => {
  const shared = memorySharedCache();
  setSharedCacheForTest(shared.impl);
  splitApi(2026, () => 2026, () => null);
  await readStandings();
  await readStandings();
  assert.deepEqual([calls.length, shared.store.size], [2, 0]);
});
