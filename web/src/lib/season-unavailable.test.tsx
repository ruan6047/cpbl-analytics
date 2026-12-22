// 審核 r1 F3：年度端點單獨逾時時，對戰頁與季後賽頁用哪一年。
// 直接呼叫 page 元件並看它傳給 client 元件的 props；時間固定在 2027-04-15，日期推定的寫法會露出 2027。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import type { ReactElement } from "react";

import MatchupsPage from "../app/matchups/page.tsx";
import PlayoffsPage from "../app/playoffs/page.tsx";
import { setSharedCacheForTest } from "./api-cache.ts";
import { memorySharedCache } from "./api-cache.testkit.ts";
import { resetCacheSeasonForTest, setCacheSeasonForTest } from "./current-season.ts";

const realFetch = globalThis.fetch;
let calls: string[] = [];
let overview: object | null = null;

beforeEach(() => {
  calls = []; overview = null;
  setSharedCacheForTest(memorySharedCache().impl);
  setCacheSeasonForTest("unknown");
  globalThis.fetch = (async (url: string) => {
    calls.push(String(url).replace(/^https?:\/\/[^/]+/, ""));
    if (!String(url).includes("/playoffs/overview") || overview == null) throw new DOMException("timeout", "TimeoutError");
    return new Response(JSON.stringify(overview));
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; setSharedCacheForTest(null); resetCacheSeasonForTest(); });

type El = ReactElement<Record<string, unknown>>;
const playoffs = async (query: Record<string, string> = {}) =>
  (await PlayoffsPage({ searchParams: Promise.resolve(query) })) as El;

test("對戰頁：取不到本季時用 2026，不看日期（規劃 §7）", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: new Date("2027-04-15T12:00:00+08:00") });
  const page = (await MatchupsPage()) as El;
  assert.equal((page.props.children as El).props.currentSeason, 2026);
});

test("季後賽頁：取不到本季時不帶年份，由端點決定並用它回的年份", async (t) => {
  t.mock.timers.enable({ apis: ["Date"], now: new Date("2027-04-15T12:00:00+08:00") });
  overview = { contract: "playoffs-overview/v1", year: 2026 };
  const page = await playoffs();
  assert.equal(calls.at(-1), "/api/v1/playoffs/overview");
  assert.deepEqual([page.props.year, page.props.yearParam], [2026, null]);
  await playoffs({ series: "E" });
  assert.equal(calls.at(-1), "/api/v1/playoffs/overview?series=E");
});

test("季後賽頁：兩支都取不到就說讀取失敗，不猜年份", async () => {
  const page = await playoffs();
  assert.equal(page.props.year, undefined);
  assert.match(JSON.stringify(page.props), /暫時|失敗|無法/);
});

test("季後賽頁：網址指定年份不受影響", async () => {
  const page = await playoffs({ year: "2025" });
  assert.deepEqual([page.props.year, page.props.yearParam], [2025, 2025]);
  assert.deepEqual(calls, ["/api/v1/playoffs/overview?season=2025"]);
});
