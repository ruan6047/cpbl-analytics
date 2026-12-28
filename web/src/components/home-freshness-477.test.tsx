import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup as render } from "react-dom/server";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";

import DailyHub from "./daily-hub.tsx";
import type { Coverage, DailySummary, RefreshStatus } from "@/lib/daily-summary.ts";

// #477 首頁新鮮度：不說刷新狀態與刷新時間，只在缺賽果時說缺哪一場。四個案例與後端
// tests/test_results_overdue_477.py 的 CASES 相同；標記都停在 2026-10-30。
const router = { back() {}, forward() {}, push() {}, replace() {}, refresh() {}, hmrRefresh() {}, prefetch() {}, bfcacheId: "test" };

type Case = { asOf: string; lastDone: string; pending: Coverage["pending_games"] };

function summary({ asOf, lastDone, pending }: Case, refresh: RefreshStatus = "unknown"): DailySummary {
  return {
    scope: { season: null, kind_code: "A", kinds: ["A", "E", "C"], as_of: asOf },
    today: null, latest_game_day: null, next_slate: null,
    freshness: {
      as_of: asOf, last_completed_game_date: lastDone,
      last_refresh: { at: "2026-10-30T10:16:58+08:00", ok: true, scope: "prod-sync", hours_ago: 1371.45,
                      status: refresh, reason: null },
      coverage: { status: pending.length ? "pending_update" : "covered", taipei_date: asOf, pending_games: pending },
      unresolved_games: [],
    },
    season_close: null,
    availability: {
      schedule: { status: "ok", reason: null }, results: { status: "ok", reason: null },
      pregame_model: { status: "serving_current", reason: null, trained_through: null, signals: null },
    },
  } as DailySummary;
}

function home(s: DailySummary) {
  const page = render(<AppRouterContext.Provider value={router}>
    <DailyHub summary={s} calendar={null} postseason={null} />
  </AppRouterContext.Provider>);
  return { warn: page.includes("pm-fresh--stale"), text: page.replace(/<[^>]*>/g, " ").replace(/\s+/g, " ") };
}

const CASES: Record<string, Case> = {
  "休季": { asOf: "2026-12-26", lastDone: "2026-10-26", pending: [] },
  "賽季正常": { asOf: "2027-05-12", lastDone: "2027-05-11", pending: [] },
  "賽季缺賽果": { asOf: "2027-05-12", lastDone: "2027-05-10", pending: [
    { year: 2027, kind_code: "A", game_sno: 90, game_date: "2027-05-11", official_status: "final",
      reason: "official_final_not_ingested" }] },
  "2027 開季、標記停在 2026-10-30、賽果齊全": { asOf: "2027-03-29", lastDone: "2027-03-28", pending: [] },
};
const REFRESH_WORDS = /刷新|資料為最新|落後排程|10:16/;

for (const [name, c] of Object.entries(CASES)) {
  test(`首頁・${name}`, () => {
    const { warn, text } = home(summary(c));
    const [, month, day] = c.lastDone.split("-");
    assert.match(text, new RegExp(`資料更新至 ${month}/${day}`));
    assert.doesNotMatch(text, REFRESH_WORDS);
    assert.equal(warn, c.pending.length > 0, "只有缺賽果時亮警示");
    if (c.pending.length) assert.match(text, /1 場賽果待更新 05\/11 例行賽 No\.90/);
    else assert.doesNotMatch(text, /待更新|待確認/);
  });
}

test("無法確認是否涵蓋最新賽果：首頁不提示；確定缺的照樣說", () => {
  const unsure = summary(CASES["賽季正常"]);
  const game = { ...CASES["賽季缺賽果"].pending[0], reason: "official_status_unknown" as const };
  unsure.freshness.coverage = { status: "unknown", taipei_date: "2027-05-12", pending_games: [game] };
  const page = home(unsure);
  assert.match(page.text, /資料更新至 05\/11/);
  assert.doesNotMatch(page.text, /待確認|待更新/);
  assert.equal(page.warn, false);

  const both = summary({ ...CASES["賽季缺賽果"], pending: [...CASES["賽季缺賽果"].pending, { ...game, game_sno: 91 }] });
  assert.match(home(both).text, /1 場賽果待更新 05\/11 例行賽 No\.90/);
});

test("官方改期而本站還沒更新：首頁照樣顯示賽程待更新", () => {
  const change = { ...CASES["賽季缺賽果"].pending[0], reason: "official_change_not_ingested" as const };
  const { warn, text } = home(summary({ ...CASES["賽季正常"], pending: [change] }));
  assert.match(text, /1 場賽程待更新 05\/11 例行賽 No\.90 賽程異動/);
  assert.equal(warn, true);
});

test("刷新標記是任何狀態都不影響首頁文字", () => {
  const states: RefreshStatus[] = ["fresh", "failed", "unknown", "source_error"];
  const pages = states.map((s) => home(summary(CASES["休季"], s)));
  for (const page of pages) assert.deepEqual(page, pages[0]);
  assert.equal(pages[0].warn, false);
});
