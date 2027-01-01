// #510 審核第 2 輪：對戰頁掛載真的外殼，網址換掉（上一頁／下一頁）時看畫面上每一項是不是屬於現在的查詢。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { useLayoutEffect, useMemo, useRef } from "react";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime.js";
import { PathnameContext, SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime.js";

import { installMiniDom, mount, settleEffects } from "../../../test/mini-dom.ts";
import MatchupsClient from "../../app/matchups/matchups-client.tsx";
import { FIXTURE_LOW_COVERAGE } from "./insight-fixtures.ts";
import { FIXTURE_OK_NEUTRAL } from "./pa-sim-fixtures.ts";

const realFetch = globalThis.fetch;
let restoreDom = () => {};
let hold: ((url: URL) => boolean) | null = null;
let held: { url: URL; release: () => void }[] = [];
let broken: ((url: URL) => boolean) | null = null;
let insights: object | null = null;
let sent: URL[] = [];
/** 每次換網址後第一個畫出來的內容：這時新的查詢還沒送出。 */
let frames: string[] = [];

const NAME: Record<string, string> = { a: "球員甲", b: "球員乙", x: "對手丙", y: "對手丁" };
const row = { plate_appearances: 5, at_bats: 5, hits: 1, avg: 0.2, ops: 0.4, home_runs: 0, so: 1 };
const profile = (id: string) => (url: URL) => url.pathname === `/api/v1/players/${id}/profile`;
const pathEnds = (end: string) => (url: URL) => url.pathname.endsWith(end);

function body(url: URL): unknown {
  const [, id, tail] = /^\/api\/v1\/players\/(\w+)\/(.*)$/.exec(url.pathname) ?? [];
  const q = (k: string) => url.searchParams.get(k);
  if (tail === "profile") return { player: { name: NAME[id] } };
  if (tail === "matchups/insights") return insights;
  if (tail === "matchups") return { coverage: { career: true, annual_years: [2027] }, available_count: id === "a" ? 53 : 9, data_through: null,
    items: [{ ...row, opp_id: "x", opp_name: `${NAME[id]}在${q("scope")}的對手`, opp_team: null, plate_appearances: id === "a" ? 53 : 9 }] };
  if (url.pathname === "/api/v1/matchups") return { coverage: { career: true, annual_years: [2027] },
    items: [{ ...row, kind_code: "A", hitter_name: NAME[q("hitter")!], pitcher_name: NAME[q("pitcher")!], data_through: null }] };
  if (url.pathname === "/api/v1/outcome/plate-appearance") return { ...FIXTURE_OK_NEUTRAL, state: { ...FIXTURE_OK_NEUTRAL.state, half: q("half") } };
  if (url.pathname === "/api/v1/players/roster") return { items: [{ id: q("role") === "batting" ? "a" : "x", name: `名單${q("role")}`, team: null }] };
  return { items: [] };
}

beforeEach(() => {
  restoreDom = installMiniDom();
  [hold, held, broken, insights, sent, frames] = [null, [], null, null, [], []];
  globalThis.fetch = (async (input: string) => {
    const url = new URL(String(input), "http://localhost");
    sent.push(url);
    const data = broken?.(url) ? null : body(url);
    if (hold?.(url)) await new Promise<void>((release) => held.push({ url, release }));
    return data ? Response.json(data) : new Response("{}", { status: 503 });
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; restoreDom(); });

function App({ search, push }: { search: string; push?: (href: string) => void }) {
  const params = useMemo(() => new URLSearchParams(search), [search]);
  const router = useMemo(() => ({ push, replace: push }), [push]);
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { frames.push(box.current?.textContent ?? ""); }, [search]);
  return (
    <AppRouterContext.Provider value={router as never}>
      <PathnameContext.Provider value="/matchups">
        <SearchParamsContext.Provider value={params as never}>
          <div ref={box}><MatchupsClient currentSeason={2027} seasonKnown /></div>
        </SearchParamsContext.Provider>
      </PathnameContext.Provider>
    </AppRouterContext.Provider>
  );
}

const open = async (search: string) => {
  const page = await mount(<App search={search} />);
  return { ...page, go: (next: string) => page.render(<App search={next} />) };
};
const release = async (match: (url: URL) => boolean) => {
  for (const one of held.filter((h) => match(h.url))) one.release();
  held = held.filter((h) => !match(h.url));
  await settleEffects();
};
/** 目前畫面，加上換網址後的第一格，都不能出現。 */
const never = (page: { text: () => string }, pattern: RegExp) => {
  assert.doesNotMatch(frames.at(-1)!, pattern, "換網址後的第一格");
  assert.doesNotMatch(page.text(), pattern);
};

test("甲換到乙、乙的姓名較慢：清單先到時標題不寫甲，姓名到了才寫乙", async () => {
  const page = await open("pid=a");
  assert.match(page.text(), /球員甲✕.*球員甲：對戰投手基礎實績.*53 位對手/);
  hold = profile("b");
  await page.go("pid=b");
  assert.match(page.text(), /9 位對手/);
  never(page, /球員甲/);
  await release(profile("b"));
  assert.match(page.text(), /球員乙✕.*球員乙：對戰投手基礎實績.*9 位對手/);
  await page.unmount();
});

test("甲換到乙、乙的姓名失敗：一直不寫甲，清單照常；回到甲又正確", async () => {
  const page = await open("pid=a");
  broken = profile("b");
  await page.go("pid=b");
  assert.match(page.text(), /…：對戰投手基礎實績.*9 位對手/);
  never(page, /球員甲/);
  await page.go("pid=a");
  assert.match(page.text(), /球員甲：對戰投手基礎實績.*53 位對手/);
  never(page, /9 位對手/);
  await page.unmount();
});

test("甲、乙的姓名回應順序顛倒：後到的甲不蓋掉乙", async () => {
  hold = pathEnds("/profile");
  const page = await open("pid=a");
  await page.go("pid=b");
  await release(profile("b"));
  assert.match(page.text(), /球員乙：對戰/);
  await release(profile("a"));
  assert.match(page.text(), /球員乙：對戰/);
  never(page, /球員甲/);
  await page.unmount();
});

test("甲→乙→甲：乙的回應全部晚到也不影響甲，而且不會停在載入中", async () => {
  const page = await open("pid=a");
  hold = (url) => url.pathname.includes("/players/b/");
  await page.go("pid=b");
  never(page, /球員甲|53 位對手/);
  await page.go("pid=a");
  await release(() => true);
  assert.match(page.text(), /球員甲：對戰投手基礎實績.*53 位對手/);
  never(page, /球員乙|9 位對手/);
  await page.unmount();
});

test("搜尋選人：不等姓名回應就顯示選到的名字", async () => {
  let href = "";
  const page = await mount(<App search="" push={(to) => { href = to; }} />);
  hold = pathEnds("/profile");
  await page.type("搜尋打者", "名單");
  await new Promise((r) => setTimeout(r, 300));
  await settleEffects();
  await page.press("?名單batting");
  assert.equal(href, "/matchups?pid=a");
  await page.render(<App search="pid=a" />);
  assert.match(frames.at(-1)!, /名單batting✕.*名單batting：對戰投手基礎實績/);
  await page.unmount();
});

test("單組失敗後換範圍、換對手：失敗訊息不留到下一個查詢，仍會載入完成", async () => {
  broken = (url) => url.pathname === "/api/v1/matchups" && url.searchParams.get("scope") === "season";
  const page = await open("pid=a&opp=x");
  assert.match(page.text(), /對決資料載入失敗/);
  await page.go("pid=a&opp=x&scope=career");
  never(page, /載入失敗/);
  assert.match(page.text(), /對手丙/);
  await page.go("pid=a&opp=x");
  assert.match(page.text(), /對決資料載入失敗/, "再查一次又失敗，要說失敗，不能停在載入中");
  broken = null;
  await page.go("pid=a&opp=y");
  never(page, /載入失敗|對手丙/);
  assert.match(page.text(), /對手丁/);
  await page.unmount();
});

test("洞察失敗後換賽別：失敗訊息不留到下一個查詢", async () => {
  broken = pathEnds("/insights");
  const page = await open("pid=a");
  assert.match(page.text(), /洞察服務暫時無法載入/);
  [broken, hold, insights] = [null, pathEnds("/insights"), FIXTURE_LOW_COVERAGE];
  await page.go("pid=a&kind=C");
  never(page, /洞察服務/);
  await release(() => true);
  assert.match(page.text(), /資料涵蓋率/);
  await page.unmount();
});

test("洞察成功後換賽別或換人：上一份洞察不留到下一個查詢", async () => {
  insights = FIXTURE_LOW_COVERAGE;
  const page = await open("pid=a");
  assert.match(page.text(), /資料涵蓋率/);
  hold = pathEnds("/insights");
  for (const next of ["pid=a&kind=C", "pid=b"]) {
    await page.go(next);
    never(page, /資料涵蓋率/);
    await release(() => true);
    assert.match(page.text(), /資料涵蓋率/);
  }
  await page.unmount();
});

test("模擬分頁開著時換對手：不拿上一組的機率配新的姓名", async () => {
  const page = await open("pid=a&opp=x");
  await page.click("如果現在對決");
  assert.match(page.text(), /球員甲 對 對手丙.*此情境的起點/);
  await page.go("pid=a&opp=y");
  never(page, /此情境的起點/);
  assert.match(page.text(), /對手丁/);
  await page.unmount();
});

test("模擬分頁換上下半局、新結果還沒到：舊結果照它自己的上下半局換算與標示", async () => {
  // 替身兩個半局回同一組主隊勝率 52.8%：上半打者方是客隊 47.2%，下半是主隊 52.8%，三振的影響正負相反。
  const top = /打者方（客隊）目前勝率/, bottom = /打者方（主隊）目前勝率/;
  const shown = (text: string) => [/([\d.]+%)打者方（(.)隊）目前勝率/.exec(text)?.slice(1).join(), /三振：.*?打者方勝率 (.\d+\.\d) pt/.exec(text)?.[1]];
  const page = await open("pid=a&opp=x");
  await page.click("如果現在對決");
  const upper = shown(page.text());
  assert.deepEqual(upper, ["47.2%,客", "−2.1"]);
  hold = pathEnds("/plate-appearance");
  await page.select("2", { label: "打者所屬" });
  await settleEffects();
  assert.match(page.text(), /打者此時屬主隊/, "輸入的情境立刻換成下半");
  assert.match(page.text(), top);
  assert.deepEqual(shown(page.text()), upper);
  await release(() => true);
  const lower = shown(page.text());
  assert.match(page.text(), bottom);
  assert.deepEqual(lower, ["52.8%,主", "+2.1"]);
  await page.select("1", { label: "打者所屬" });
  assert.match(page.text(), /打者此時屬客隊/);
  assert.deepEqual(shown(page.text()), lower);
  await release(() => true);
  assert.deepEqual(shown(page.text()), upper);
  await page.unmount();
});

test("找特定對手：換範圍後不列上一個範圍的打席數", async () => {
  const page = await open("pid=a&pick=1");
  await page.type("搜尋對手投手", "球員甲");
  await new Promise((r) => setTimeout(r, 300));
  await settleEffects();
  assert.match(page.text(), /球員甲在season的對手已交手 53 打席/);
  hold = pathEnds("/matchups");
  await page.go("pid=a&pick=1&scope=career");
  never(page, /已交手 53 打席/);
  await release(() => true);
  await new Promise((r) => setTimeout(r, 300));
  await settleEffects();
  assert.match(page.text(), /球員甲在career的對手已交手 53 打席/);
  await page.unmount();
});

test("搜尋主角：換視角後不列另一個視角的名單，也不留失敗訊息", async () => {
  const page = await open("");
  await page.type("搜尋打者", "名單");
  await new Promise((r) => setTimeout(r, 300));
  await settleEffects();
  assert.match(page.text(), /名單batting/);
  broken = pathEnds("/roster");
  await page.go("role=pitching");
  never(page, /名單batting/);
  await new Promise((r) => setTimeout(r, 300));
  await settleEffects();
  assert.match(page.text(), /搜尋失敗/);
  broken = null;
  await page.go("");
  never(page, /搜尋失敗|名單pitching/);
  await new Promise((r) => setTimeout(r, 300));
  await settleEffects();
  assert.match(page.text(), /名單batting/);
  await page.unmount();
});
