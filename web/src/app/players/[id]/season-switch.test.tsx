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
  if (path.endsWith("/career")) return {};
  if (path.endsWith("/vs-team")) return { items: [{ fight_team_name: "對手", hits: url.searchParams.get("role") === "batting" ? 111 : 777 }] };
  if (path.endsWith("/traits")) return { traits: null, league: {} };
  return { items: [], coverage: { career: true, annual_years: [] } };
}

beforeEach(() => {
  restoreDom = installMiniDom();
  [sent, server, effective, hold, held] = [[], 2026, 2026, null, []];
  globalThis.fetch = (async (input: string) => {
    const url = new URL(String(input), "http://localhost");
    sent.push(url);
    const reply = url.pathname === "/api/v1/seasons"
      ? (server == null ? new Response("{}", { status: 503 }) : Response.json({ years: [2026, 2025], current_season: server }))
      : /\/(insights|discipline|movement)$/.test(url.pathname) ? new Response("{}", { status: 404 }) : Response.json(body(url));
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
const SEASONAL = ["/season", "/advanced", "/trend", "/discipline", "/pitch-mix", "/arsenal", "/movement", "/vs-team", "/splits", "/traits", "/ability-card", "/fielding"];
const seasonal = () => sent.filter((u) => u.pathname.startsWith("/api/v1/players/1/") && SEASONAL.some((s) => u.pathname.endsWith(s))
  && u.searchParams.get("scope") !== "career" && u.searchParams.get("year") !== "9999");
const yearOf = (u: URL) => u.searchParams.get("season") ?? u.searchParams.get("year");

test("本季各頁籤實際送出的年份都是 API 的本季（F2）", async () => {
  openingDay();
  const page = await mount(<Host search="scope=season&view=overview&level=A" />);
  for (const tab of ["逐球追蹤", "分項對戰", "守備", "投球", "逐球追蹤", "總覽", "分項對戰"]) await page.click(tab);
  assert.deepEqual([...new Set(seasonal().map(yearOf))], ["2027"], seasonal().map(String).join("\n"));
  for (const s of SEASONAL) assert.ok(seasonal().some((u) => u.pathname.endsWith(s)), `沒有送出 ${s}`);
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
  assert.ok(sent.some((u) => u.pathname.endsWith("/profile")), "登錄層級等個人資料也要跟著換季");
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
