// #478 F1／F2：掛載真的球員頁，看它實際送出哪些請求。重點是同一個頁面實例跨過開幕日 00:00。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { useMemo, useState } from "react";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime.js";
import { PathParamsContext, PathnameContext, SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime.js";

import { installMiniDom, mount, settleEffects } from "../../../../test/mini-dom.ts";
import PlayerPage from "./page.tsx";

const realFetch = globalThis.fetch;
let restoreDom = () => {};
let sent: URL[] = [];
/** 伺服器現在的本季；null＝`/api/v1/seasons` 失敗。沒帶年份的端點照正式行為用伺服器當下的本季。 */
let server: number | null = 2026;
let effective = 2026;
/** 收到就扣住、之後才放行的請求（測慢回應）。 */
let hold: ((url: URL) => boolean) | null = null;
let held: (() => void)[] = [];
/** 這個端點回 503。 */
let broken: string | null = null;

const AVG: Record<number, number> = { 2026: 0.226, 2027: 0.327 };
const card = (year: number) => ({ available: true, axes: [], overall: { pr: year - 2000, grade: "A" } });

function body(url: URL): unknown {
  const path = url.pathname;
  const year = Number(url.searchParams.get("season") ?? url.searchParams.get("year") ?? effective);
  if (path.endsWith("/profile")) return { player: { id: "1", name: "測試球員", team: null, is_batter: true, is_pitcher: true,
    farm_batter: true, roster_level: effective === 2027 ? "二軍" : "一軍", former_names: [] } };
  if (path.endsWith("/season")) return { batting: { avg: AVG[year], obp: 0.4, slg: 0.5, ops: 0.9 }, pitching: { era: year / 1000, w: 1, l: 1, ip: 10 } };
  if (path.endsWith("/ability-card")) return { batting: { season: card(year), career: card(1990) }, pitching: { season: card(year), career: card(1990) } };
  if (path.endsWith("/splits")) return { items: [{ item_name: `甲${year}隊`, pa: 1 }] };
  if (path.endsWith("/career")) return { coach_tenures: effective === 2027 ? [{ team: "甲", role: "總教練", from: 2027, to: null }] : [] };
  if (path.endsWith("/vs-team")) return { items: [{ fight_team_name: "對手", hits: url.searchParams.get("role") === "batting" ? 111 : 777 }] };
  if (path.endsWith("/players/1/matchups")) return { coverage: { career: true, annual_years: [year] }, available_count: 2,
    items: [["2", "測試對手"], ["3", "另一對手"]].map(([opp_id, opp_name]) => ({ opp_id, opp_name, opp_team: "x", plate_appearances: 5, at_bats: 5, hits: 1 })) };
  if (path.endsWith("/traits")) return { traits: null, league: {} };
  return { items: [], coverage: { career: true, annual_years: [] } };
}

beforeEach(() => {
  restoreDom = installMiniDom();
  [sent, server, effective, hold, held, broken] = [[], 2026, 2026, null, [], null];
  globalThis.fetch = (async (input: string) => {
    const url = new URL(String(input), "http://localhost");
    sent.push(url);
    const reply = url.pathname === "/api/v1/seasons"
      ? (server == null ? new Response("{}", { status: 503 }) : Response.json({ years: [2026, 2025], current_season: server }))
      : /\/(insights|discipline|movement)$/.test(url.pathname) || (broken && url.pathname.endsWith(broken)) ? new Response("{}", { status: 404 }) : Response.json(body(url));
    if (hold?.(url)) await new Promise<void>((r) => held.push(r));
    return reply;
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; restoreDom(); });

function Host({ search }: { search: string }) {
  const [url, setUrl] = useState(search);
  const params = useMemo(() => new URLSearchParams(url), [url]);
  const router = useMemo(() => ({
    replace: (href: string) => setUrl(href.split("?")[1] ?? ""), push() {}, back() {}, forward() {}, refresh() {}, prefetch() {},
  }), []);
  return (
    <AppRouterContext.Provider value={router as never}>
      <PathnameContext.Provider value="/players/1">
        <PathParamsContext.Provider value={{ id: "1" }}>
          <SearchParamsContext.Provider value={params as never}><PlayerPage /></SearchParamsContext.Provider>
        </PathParamsContext.Provider>
      </PathnameContext.Provider>
    </AppRouterContext.Provider>
  );
}

const openingDay = () => { server = 2027; effective = 2027; };
const years = (suffix: string) => sent.filter((u) => u.pathname.endsWith(suffix)).map((u) => u.searchParams.get("season") ?? u.searchParams.get("year"));
/** 本季資料的請求（不含年份來源、生涯與沒有球季的端點）。 */
const SEASONAL = ["/season", "/advanced", "/trend", "/discipline", "/pitch-mix", "/arsenal", "/movement", "/vs-team", "/splits", "/traits", "/ability-card", "/fielding",
  "/players/1/matchups", "/matchups/insights", "/v1/matchups"];
const seasonal = () => sent.filter((u) => SEASONAL.some((s) => u.pathname.endsWith(s))
  && u.searchParams.get("scope") !== "career" && u.searchParams.get("year") !== "9999");
const yearOf = (u: URL) => u.searchParams.get("season") ?? u.searchParams.get("year");

test("本季各頁籤實際送出的年份都是 API 的本季（F2）", async () => {
  openingDay();
  const page = await mount(<Host search="scope=season&view=overview&level=A" />);
  for (const tab of ["逐球追蹤", "分項對戰", "守備", "投球", "逐球追蹤", "總覽", "分項對戰"]) await page.click(tab);
  assert.deepEqual([...new Set(seasonal().map(yearOf))], ["2027"], seasonal().map(String).join("\n"));
  for (const s of SEASONAL.filter((x) => x !== "/v1/matchups")) assert.ok(seasonal().some((u) => u.pathname.endsWith(s)), `沒有送出 ${s}`);
  await page.unmount();
});

test("開幕日前開生涯頁，00:00 後切本季再開分項：不再送 2026，頁首、成績、能力、分項同一季（F1）", async () => {
  const page = await mount(<Host search="scope=career&view=overview" />);
  openingDay();
  sent = [];
  await page.click("本季");
  await page.click("分項對戰");
  assert.deepEqual([...new Set(seasonal().map(yearOf))], ["2027"], seasonal().map(String).join("\n"));
  assert.deepEqual(years("/splits"), ["2027"]);
  assert.match(page.text(), /2027 本季.*2027 本季能力/);
  assert.match(page.text(), /\.327/);
  assert.match(page.text(), /甲2027隊/);
  assert.doesNotMatch(page.text(), /2026|\.226/);
  await page.unmount();
});

test("本季頁跨開幕日：已載入的 2026 資料在下一次操作後全部換掉，回到看過的頁籤也一樣（F1）", async () => {
  const page = await mount(<Host search="scope=season&view=overview" />);
  assert.match(page.text(), /2026 本季.*\.226/);
  await page.click("分項對戰");
  openingDay();
  sent = [];
  await page.click("總覽");
  assert.match(page.text(), /2027 本季.*\.327.*2027 本季能力/);
  assert.doesNotMatch(page.text(), /2026|\.226/);
  for (const s of ["/season", "/ability-card", "/advanced", "/trend", "/traits"]) assert.deepEqual(years(s), ["2027"], s);
  assert.deepEqual(years("/profile"), ["2027"], "登錄層級等個人資料也要跟著換季");
  await page.unmount();
});

test("年份沒變：切回看過的頁籤不重抓本季資料，也不清空畫面", async () => {
  const page = await mount(<Host search="scope=season&view=overview" />);
  await page.click("守備");
  sent = [];
  await page.click("總覽", { wait: false });
  assert.match(page.text(), /2026 本季.*\.226/);
  await settleEffects();
  assert.deepEqual(sent.map((u) => u.pathname), ["/api/v1/seasons"]);
  await page.unmount();
});

test("換季後重新確認失敗：不沿用 2026，標示只寫「本季」、分項顯示載入失敗；下一次操作恢復（§4.10）", async () => {
  const page = await mount(<Host search="scope=season&view=overview" />);
  openingDay();
  server = null;
  sent = [];
  await page.click("分項對戰");
  assert.deepEqual(years("/splits"), []);
  assert.deepEqual([...new Set(seasonal().map(yearOf))], [null], "其他端點不帶年份，由 API 決定");
  assert.doesNotMatch(page.text(), /20\d\d 本季/);
  assert.match(page.text(), /分項資料載入失敗/);
  server = 2027;
  await page.click("二軍");
  assert.match(page.text(), /2027 本季/);
  assert.deepEqual(years("/splits"), ["2027"]);
  await page.unmount();
});

test("查不到年份時生涯分項照常送 9999", async () => {
  server = null;
  const page = await mount(<Host search="scope=career&view=splits" />);
  assert.deepEqual(years("/splits"), ["9999"]);
  await page.unmount();
});

test("換季前送出、換季後才回來的舊回應不得蓋掉新球季", async () => {
  hold = (u) => u.pathname.endsWith("/1/season") && yearOf(u) !== "2027";
  const page = await mount(<Host search="scope=season&view=overview" />);
  openingDay();
  await page.click("守備");
  held.forEach((release) => release());
  await settleEffects();
  assert.match(page.text(), /\.327/);
  assert.doesNotMatch(page.text(), /\.226/);
  await page.unmount();
});

test("投打對決區換賽別也重新確認年份，換季後整頁一致（F1）", async () => {
  const page = await mount(<Host search="scope=season&view=splits" />);
  openingDay();
  sent = [];
  await page.select("E");
  assert.ok(sent.some((u) => u.pathname === "/api/v1/seasons"));
  assert.match(page.text(), /2027 本季/);
  assert.deepEqual([...new Set(seasonal().map(yearOf))], ["2027"]);
  await page.unmount();
});

test("打擊↔投球來回：不重抓，也不把另一個身分的資料當成自己的；確認年份途中切回也不會卡在空白", async () => {
  const page = await mount(<Host search="scope=season&view=splits" />);
  assert.match(page.text(), /111/);
  await page.click("投球");
  sent = [];
  await page.click("打擊");
  assert.match(page.text(), /111/);
  assert.doesNotMatch(page.text(), /777/);
  assert.deepEqual(years("/vs-team"), []);
  await page.click("二軍");
  await page.click("一軍", { wait: false });
  await page.click("二軍", { wait: false });
  await page.click("一軍");
  assert.match(page.text(), /\.226/);
  await page.unmount();
});

test("停在分項頁籤只切層級時換季：投打對決區也重抓，年份沒變則不重抓（F1）", async () => {
  const matchups = () => sent.filter((u) => u.pathname.endsWith("/players/1/matchups")).length;
  const page = await mount(<Host search="scope=season&view=splits&level=A" />);
  assert.ok(matchups() > 0);
  sent = [];
  await page.click("二軍");
  assert.equal(matchups(), 0);
  openingDay();
  sent = [];
  await page.click("一軍");
  assert.ok(matchups() > 0);
  await page.unmount();
});

// ---- 操作 × 回應順序（第 2 輪審核）----
// 每個操作都從「本季・分項對戰・一軍・打擊」出發；back 回到出發時的狀態。
type Page = Awaited<ReturnType<typeof mount>>;
const NO_WAIT = { wait: false };
const START = "scope=season&view=splits&role=batting&level=A";
const OPS: Record<string, { go: (p: Page) => Promise<void>; back: (p: Page) => Promise<void> }> = {
  頁籤: { go: (p) => p.click("總覽", NO_WAIT), back: (p) => p.click("分項對戰", NO_WAIT) },
  層級: { go: (p) => p.click("二軍", NO_WAIT), back: (p) => p.click("一軍", NO_WAIT) },
  身分: { go: (p) => p.click("投球", NO_WAIT), back: (p) => p.click("打擊", NO_WAIT) },
  範圍: { go: (p) => p.click("生涯", NO_WAIT), back: async (p) => { await p.click("本季", NO_WAIT); await p.click("分項對戰", NO_WAIT); } },
  投打對決條件: { go: (p) => p.select("E", NO_WAIT), back: (p) => p.select("A", NO_WAIT) },
};
const isCheck = (u: URL) => u.pathname === "/api/v1/seasons";
/** 只扣住年份確認，依送出順序放行。 */
const holdChecks = () => { held = []; hold = isCheck; };
const release = async (i: number) => { held[i](); await settleEffects(); };
const sentYears = () => [...new Set(seasonal().map(yearOf))];

for (const [name, op] of Object.entries(OPS)) {
  test(`${name}｜先到：確認回來前不送本季請求，回來後全部是新球季`, async () => {
    const page = await mount(<Host search={START} />);
    openingDay();
    holdChecks();
    sent = [];
    await op.go(page);
    await settleEffects();
    assert.deepEqual(sentYears(), []);
    await release(0);
    assert.deepEqual(sentYears(), ["2027"], seasonal().map(String).join("\n"));
    if (name !== "範圍") assert.match(page.text(), /2027 本季/);
    assert.doesNotMatch(page.text(), /2026 本季|\.226|甲2026隊/);
    await page.unmount();
  });

  test(`${name}｜切走切回：兩次確認都還沒回來時不送去年；較舊的答案先到也無效`, async () => {
    const page = await mount(<Host search={START} />);
    holdChecks();
    await op.go(page); // 這次確認在開幕前就產生，答案是 2026
    await settleEffects();
    openingDay();
    sent = [];
    await op.back(page);
    await settleEffects();
    assert.ok(held.length >= 2);
    assert.deepEqual(sentYears(), []);
    for (let i = 0; i < held.length - 1; i++) await release(i);
    assert.deepEqual(sentYears(), [], "較舊的答案不得讓任何本季請求送出");
    await release(held.length - 1);
    assert.deepEqual(sentYears(), ["2027"], seasonal().map(String).join("\n"));
    assert.deepEqual(years("/splits"), ["2027"]);
    assert.match(page.text(), /2027 本季.*甲2027隊/);
    await page.unmount();
  });

  test(`${name}｜晚到：之後的操作已確認 2027，較舊的 2026 才回來`, async () => {
    const page = await mount(<Host search={START} />);
    holdChecks();
    await op.go(page);
    await settleEffects();
    openingDay();
    hold = null;
    // 投打對決條件不再改，只切頁籤：第 2 輪審核 R2-F2 的情境
    if (name !== "投打對決條件") await op.back(page);
    await settleEffects();
    await page.click("守備");
    await page.click("分項對戰");
    sent = [];
    await release(0);
    assert.deepEqual(sent.map(String), []);
    assert.match(page.text(), /2027 本季.*甲2027隊/);
    await page.unmount();
  });

  test(`${name}｜失敗：不沿用去年，標示只寫「本季」；下一次操作恢復`, async () => {
    const page = await mount(<Host search={START} />);
    openingDay();
    server = null;
    sent = [];
    await op.go(page);
    await settleEffects();
    assert.deepEqual(sentYears(), [null], seasonal().map(String).join("\n"));
    assert.deepEqual(years("/splits").filter((y) => y !== "9999"), []);
    assert.doesNotMatch(page.text(), /20\d\d 本季/);
    if (name !== "頁籤" && name !== "範圍") assert.match(page.text(), /分項資料載入失敗/);
    server = 2027;
    sent = [];
    await op.back(page);
    await settleEffects();
    assert.deepEqual(sentYears(), ["2027"], seasonal().map(String).join("\n"));
    assert.match(page.text(), /2027 本季.*甲2027隊/);
    await page.unmount();
  });
}

test("投打對決：選對手、換排序也帶確認過的年份；年份沒變時改條件只重抓投打對決", async () => {
  const page = await mount(<Host search={START} />);
  sent = [];
  await page.select("E");
  assert.deepEqual([...new Set(sent.map((u) => u.pathname))].sort(),
    ["/api/v1/players/1/matchups", "/api/v1/players/1/matchups/insights", "/api/v1/seasons"]);
  assert.deepEqual(sentYears(), ["2026"]);
  openingDay();
  sent = [];
  await page.click("OPS", NO_WAIT);
  await settleEffects();
  assert.deepEqual(sentYears(), ["2027"]);
  sent = [];
  await page.click("?測試對手");
  assert.deepEqual(seasonal().map((u) => u.pathname), ["/api/v1/matchups"]);
  assert.deepEqual(sentYears(), ["2027"]);
  await page.unmount();
});

test("年份來源連續失敗：沒帶年份的資料不跨操作沿用（午夜前後會是不同季）", async () => {
  server = null;
  const page = await mount(<Host search={START} />);
  effective = 2027;
  sent = [];
  await page.click("守備");
  assert.ok(sent.some((u) => u.pathname.endsWith("/1/season")));
  assert.match(page.text(), /\.327/);
  await page.unmount();
});

test("生涯累計：首次的慢回應不得蓋掉換季後的新資料", async () => {
  hold = (u) => u.pathname.endsWith("/players/1/career");
  const page = await mount(<Host search={START} />);
  hold = null;
  openingDay();
  await page.click("總覽");
  assert.match(page.text(), /總教練/);
  held.forEach((r) => r());
  await settleEffects();
  assert.match(page.text(), /總教練/);
  await page.unmount();
});

test("換季時個人資料重抓失敗：畫面保留，下一次操作再試", async () => {
  const page = await mount(<Host search={START} />);
  openingDay();
  broken = "/profile";
  await page.click("總覽");
  assert.match(page.text(), /測試球員.*一軍選手/);
  broken = null;
  await page.click("守備");
  assert.match(page.text(), /二軍選手/);
  await page.unmount();
});

test("投打對決：還在確認本季時，不把上一個條件的結果掛在新條件下；條件沒變就留著", async () => {
  const page = await mount(<Host search={START} />);
  assert.match(page.text(), /測試對手/);
  holdChecks();
  sent = [];
  await page.click("二軍", NO_WAIT);
  await settleEffects();
  assert.match(page.text(), /測試對手/);
  await release(0);
  assert.ok(!sent.some((u) => u.pathname.endsWith("/matchups")), "只切層級且年份沒變，不重抓投打對決");
  await page.select("E", NO_WAIT);
  await settleEffects();
  assert.doesNotMatch(page.text(), /測試對手/);
  await release(1);
  assert.match(page.text(), /測試對手/);
  await page.unmount();
});

test("投打對決：連續改條件只送最後一次的條件", async () => {
  const page = await mount(<Host search={START} />);
  holdChecks();
  sent = [];
  await page.select("E", NO_WAIT);
  await page.select("C", NO_WAIT);
  await settleEffects();
  await release(0);
  await release(1);
  assert.deepEqual([...new Set(sent.filter((u) => u.pathname.includes("/matchups")).map((u) => u.searchParams.get("kind_code")))], ["C"]);
  await page.unmount();
});

test("投打對決：確認途中換對手，不顯示上一位的對決", async () => {
  const page = await mount(<Host search={START} />);
  await page.click("?測試對手");
  const result = /查無/;
  assert.match(page.text(), result);
  holdChecks();
  await page.click("← 返回對手清單", NO_WAIT);
  await page.click("?另一對手", NO_WAIT);
  await settleEffects();
  assert.doesNotMatch(page.text(), result);
  await release(1);
  assert.match(page.text(), result);
  assert.equal(sent.at(-1)?.searchParams.get("pitcher"), "3");
  await page.unmount();
});
