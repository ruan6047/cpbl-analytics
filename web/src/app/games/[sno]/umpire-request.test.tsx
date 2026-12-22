// #478 F2：主審頁籤實際送出的球季＝該場年份；沒有年份時不帶，由端點用本季。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime.js";

import { installMiniDom, mount } from "../../../../test/mini-dom.ts";
import BoxTabs from "./box-tabs.tsx";

const realFetch = globalThis.fetch;
let restoreDom = () => {};
let sent: string[] = [];
beforeEach(() => {
  restoreDom = installMiniDom();
  sent = [];
  globalThis.fetch = (async (url: string) => {
    sent.push(String(url).replace(/^https?:\/\/[^/]+/, ""));
    return new Response("{}", { status: 404 });
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; restoreDom(); });

const live = (year: number | null) => ({
  game: { game_sno: 5, kind_code: "A", year, away_team_code: "AAA011", home_team_code: "ACN011", away_team_name: "客", home_team_name: "主" },
  detail: { head_umpire: "測試主審" }, batting: [], pitching: [], livelog: [], scoreboard: [], tracking: [],
}) as never;

for (const [year, want] of [
  [2027, "/api/v1/games/5/umpire?kind_code=A&season=2027"],
  [2025, "/api/v1/games/5/umpire?kind_code=A&season=2025"],
  [null, "/api/v1/games/5/umpire?kind_code=A"],
] as const) {
  test(`主審頁籤：該場年份 ${year ?? "未知"}`, async () => {
    const page = await mount(
      <SearchParamsContext.Provider value={new URLSearchParams() as never}><BoxTabs data={live(year)} tab="umpire" /></SearchParamsContext.Provider>);
    assert.deepEqual(sent, [want]);
    await page.unmount();
  });
}
