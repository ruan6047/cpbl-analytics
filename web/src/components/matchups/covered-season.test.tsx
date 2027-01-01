// #510：「資料涵蓋」只有確定知道本季是哪一年時才寫「本季」，不知道就寫年份。掛載球員頁與對戰頁真正的外殼。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime.js";
import { PathnameContext, SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime.js";

import { installMiniDom, mount } from "../../../test/mini-dom.ts";
import { setSharedCacheForTest } from "../../lib/api-cache.ts";
import { memorySharedCache } from "../../lib/api-cache.testkit.ts";
import { resetCacheSeasonForTest, setCacheSeasonForTest } from "../../lib/current-season.ts";
import { PlayerMatchupsSection } from "../../app/players/[id]/matchups-section.tsx";
import MatchupsPage from "../../app/matchups/page.tsx";

const realFetch = globalThis.fetch;
let restoreDom = () => {};
let years: number[] = [];
/** `/api/v1/seasons` 回的本季；null＝失敗。 */
let server: number | null = null;

beforeEach(() => {
  restoreDom = installMiniDom();
  globalThis.fetch = (async (input: string) => {
    const { pathname } = new URL(String(input), "http://localhost");
    if (pathname === "/api/v1/seasons") {
      return server ? Response.json({ years: [2026, 2025], current_season: server }) : new Response("{}", { status: 503 });
    }
    if (pathname.endsWith("/insights")) return new Response("{}", { status: 503 });
    if (pathname === "/api/v1/players/1/matchups") {
      return Response.json({ coverage: { career: true, annual_years: years }, available_count: 5, data_through: null, items: [] });
    }
    return Response.json({ items: [] });
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; setSharedCacheForTest(null); resetCacheSeasonForTest(); restoreDom(); });

const covered = (text: string) => /5 位對手・資料涵蓋 (.*?生涯)/.exec(text)?.[1];

async function player(scope: "season" | "career", season: { year: number | null } | undefined, annual: number[]) {
  years = annual;
  const page = await mount(<PlayerMatchupsSection id="1" role="batting" name="測試球員" scope={scope} season={season} onQuery={() => {}} />);
  const text = page.text();
  await page.unmount();
  return covered(text);
}

async function matchups(current: number | null, annual: number[], search = "pid=1") {
  [server, years] = [current, annual];
  setSharedCacheForTest(memorySharedCache().impl);
  setCacheSeasonForTest("unknown");
  const client = (await MatchupsPage()).props.children;
  const page = await mount(
    <AppRouterContext.Provider value={{ replace() {}, push() {} } as never}>
      <PathnameContext.Provider value="/matchups">
        <SearchParamsContext.Provider value={new URLSearchParams(search) as never}>{client}</SearchParamsContext.Provider>
      </PathnameContext.Provider>
    </AppRouterContext.Provider>,
  );
  const text = page.text();
  await page.unmount();
  return text;
}

test("球員頁本季：確認到哪一年，就只有那一年寫「本季」", async () => {
  assert.equal(await player("season", { year: 2027 }, [2026, 2027]), "2026 年、本季、生涯");
  assert.equal(await player("season", { year: 2027 }, [2026]), "2026 年、生涯", "2027 還沒有資料時，2026 不是本季");
  assert.equal(await player("season", { year: 2026 }, [2026]), "本季、生涯", "2026 年內和現在一樣");
});

test("球員頁不知道本季（生涯範圍不看本季、確認失敗）：一律寫年份", async () => {
  assert.equal(await player("career", undefined, [2026, 2027]), "2026 年、2027 年、生涯");
  assert.equal(await player("season", { year: null }, [2026, 2027]), "2026 年、2027 年、生涯");
});

test("對戰頁：知道本季時和原本一樣，查年度範圍也不受影響", async () => {
  assert.equal(covered(await matchups(2027, [2026, 2027])), "2026 年、本季、生涯");
  assert.equal(covered(await matchups(2026, [2026])), "本季、生涯");
  assert.equal(covered(await matchups(2027, [2026, 2027], "pid=1&scope=range&from=2025&to=2026")), "2026 年、本季、生涯");
});

test("對戰頁取不到本季：一律寫年份；年度選單仍從 2026 開始", async () => {
  assert.equal(covered(await matchups(null, [2026, 2027])), "2026 年、2027 年、生涯");
  const range = await matchups(null, [2026], "pid=1&scope=range&from=2023&to=2024");
  assert.match(range, /從202620252024.*到202620252024/);
  assert.match(await matchups(null, [2026], "pid=1&scope=range"), /2025–2026 年・/);
});

/** 對手球隊選單的替身：例行賽只和甲隊交手、總冠軍賽只和乙隊交手；`hold` 扣住指定的清單請求。 */
function clubs(hold: (url: URL) => Promise<void> | null = () => null) {
  const club = (code: string, name: string) => ({ code, name, active: true, from: 1990, to: 2027 });
  const base = globalThis.fetch;
  globalThis.fetch = (async (input: string) => {
    const url = new URL(String(input), "http://localhost");
    if (url.pathname === "/api/v1/franchises") return Response.json({ items: [club("X", "甲隊"), club("Y", "乙隊"), club("Z", "丙隊")] });
    if (url.pathname !== "/api/v1/players/1/matchups") return base(input);
    await hold(url);
    const code = url.searchParams.get("kind_code") === "C" ? "Y" : "X";
    return Response.json({ coverage: { career: false, annual_years: [] }, available_count: 1, data_through: null,
      items: [{ opp_id: "9", opp_name: "對手", opp_team_status: "known", opp_franchises: [code], opp_franchise: code, plate_appearances: 1 }] });
  }) as typeof fetch;
}
const options = (text: string) => ["甲隊", "乙隊", "丙隊"].filter((name) => text.includes(name)).join("、");
const section = (season: { year: number } | "pending") =>
  <PlayerMatchupsSection id="1" role="batting" name="打者" scope="season" season={season} onQuery={() => {}} />;

test("球員頁換季：對手球隊選單不沿用上一季交手過的球隊", async () => {
  let gate: Promise<void> | null = null;
  let release = () => {};
  clubs((url) => url.searchParams.get("season") === "2027" ? gate : null);
  const page = await mount(section({ year: 2026 }));
  assert.equal(options(page.text()), "甲隊");
  gate = new Promise((r) => { release = r; });
  await page.render(section({ year: 2027 }));
  assert.equal(options(page.text()), "甲隊、乙隊、丙隊", "新一季的交手球隊還不知道，先列全部");
  release();
  await page.render(section({ year: 2027 }));
  assert.equal(options(page.text()), "甲隊");
  await page.unmount();
});

test("球員頁換賽別、本季還在確認：對手球隊選單不照上一個賽別篩，確認後照新的篩", async () => {
  clubs();
  const answer = { year: 2027 };
  const page = await mount(section(answer));
  assert.equal(options(page.text()), "甲隊");
  await page.render(section("pending"));
  assert.equal(options(page.text()), "甲隊", "條件沒變時，確認期間維持原本的篩選");
  await page.select("X");
  assert.equal(options(page.text()), "甲隊", "選球隊不影響可選的球隊");
  await page.select("all");
  await page.select("C");
  assert.equal(options(page.text()), "甲隊、乙隊、丙隊");
  await page.render(section(answer));
  assert.equal(options(page.text()), "乙隊");
  await page.unmount();
});
