// #498：Park Factor 的樣本說明以「實際納入估計的隊次」為準，不拿總場數冒充。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime.js";

import { dots, plain, visibleMarkup } from "../../../../test/markup.ts";
import { FACTOR_STATS } from "@/lib/api.ts";
import { setSharedCacheForTest } from "@/lib/api-cache.ts";
import VenuePage from "./page.tsx";

const realFetch = globalThis.fetch;
beforeEach(() => setSharedCacheForTest((load) => load()));
afterEach(() => { globalThis.fetch = realFetch; setSharedCacheForTest(null); });
const router = { back() {}, forward() {}, refresh() {}, push() {}, replace() {}, prefetch() {} };
const factors = Object.fromEntries(FACTOR_STATS.map((s) => [s, { observed: 110, expected: 100, pf: 1.1 }]));

async function page(eligible: number, excluded: number, low: boolean) {
  const split = { games: (eligible + excluded) / 2, eligible_team_games: eligible, excluded_team_games: excluded, low_sample: low, factors };
  const line = { year: 2024, pa: 1, ab: 1, h: 1, hr: 0, doubles: 0, triples: 0, avg: 0.2, obp: 0.3, slg: 0.3, ops: 0.6, hr_pct: 0, so_pct: 0, bb_pct: 0, go: 10, fo: 10, go_ao: 1 };
  const batter = { player_id: "1", name: "甲", delta_ops: 0.1, pa: 100, ops: 0.8, career_ops: 0.7 };
  const reply = (u: string) => u.includes("/factors") ? { venue: "嘉義市", kind_code: "A", from_year: 2018, to_year: 2026, method: "", method_note: "", data_floor_note: "", seasons: [{ year: 2024, ...split }], pooled: split, excluded_team_games: excluded }
    : u.includes("/stats") ? { venue: "嘉義市", item_name: "嘉義市", kind_code: "A", seasons: [line], league: [line], note: "" }
    : u.includes("role=batting") ? { best: [batter], worst: [], thresholds: { min_pa: 50 } }
    : u.includes("/players") ? { best: [], worst: [], thresholds: { min_outs: 90 } } : { items: [] };
  globalThis.fetch = (async (u: string | URL) => new Response(JSON.stringify(reply(String(u))), { status: 200 })) as typeof fetch;
  const html = renderToStaticMarkup(<AppRouterContext.Provider value={router as never}>{await VenuePage({ params: Promise.resolve({ venue: "嘉義市" }) })}</AppRouterContext.Provider>);
  return { dot: (label: string) => dots(html).find((d) => d.label.startsWith(label))!, seen: plain(visibleMarkup(html)) };
}
const USUAL = "大於 1 表示這裡比其他球場容易發生。拿同一批球隊在別的球場的成績來比，只算 2018 年起。";

test("Park Factor：全部納入時照講場數；樣本少才換驚嘆號", async () => {
  const enough = await page(240, 0, false);
  assert.deepEqual(enough.dot("Park Factor"), { kind: "info", label: "Park Factor 說明", text: USUAL });
  assert.match(enough.seen, /高於同隊他場基準 10%（120 場）/);
  const low = await page(48, 0, true);
  assert.deepEqual(low.dot("Park Factor"), { kind: "limited", label: "Park Factor 說明，數據有限", text: `只有 24 場，數字起伏大。 ${USUAL}` });
});

test("Park Factor：有隊沒有其他球場可比時，說實際算進幾隊次，結論句的樣本也換成納入數", async () => {
  const low = await page(31, 17, true);
  assert.equal(low.dot("Park Factor").text, `一場算兩隊共 48 隊次，只有 31 隊次能和其他球場比，數字起伏大。 ${USUAL}`);
  assert.match(low.seen, /高於同隊他場基準 10%（納入 31 隊次）/);
  assert.doesNotMatch(low.dot("Park Factor").text, /只有 24 場/);
  const enough = await page(200, 4, false);
  assert.deepEqual(enough.dot("Park Factor"), { kind: "info", label: "Park Factor 說明",
    text: `${USUAL} 一場算兩隊共 204 隊次，有 4 隊次沒有其他球場可比，沒算進來。` });
});

test("GO/AO 講的是沒形成安打的球；選手差距說清楚生涯範圍", async () => {
  const p = await page(240, 0, false);
  assert.match(p.dot("逐年打擊數據").text, /GO\/AO 越高，沒形成安打的球裡滾地球越多。/);
  assert.match(p.dot("選手差距").text, /^和自己生涯成績的差距，生涯含 2018 年以前。樣本還少，不代表適不適應這裡。/);
});
