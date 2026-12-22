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
