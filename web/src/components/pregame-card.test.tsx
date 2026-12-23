// #498 H1／G1：賽前勝率的模型說明收在標題旁圖標；首頁整頁一顆，單場卡片一顆。
import assert from "node:assert/strict";
import test from "node:test";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";

import { dots, plain, visibleMarkup } from "../../test/markup.ts";
import DailyHub from "./daily-hub.tsx";
import { PregameCard } from "./pregame-card.tsx";
import type { DailySummary, PregameServingMeta } from "@/lib/daily-summary.ts";
import { PREGAME_FIXTURES } from "@/lib/pregame-card-fixtures.ts";
import { resolvePregameCard } from "@/lib/pregame-card.ts";

const router = { back() {}, forward() {}, push() {}, replace() {}, refresh() {}, hmrRefresh() {}, prefetch() {}, bfcacheId: "test" };
const render = (node: ReactElement) => renderToStaticMarkup(<AppRouterContext.Provider value={router}>{node}</AppRouterContext.Provider>);
const NOTE = "由模型估算，模型資料到 2025 季。";
const LIMITS: [PregameServingMeta["degradation"], string][] = [
  ["serving_gate_failed", "這個模型沒有通過上線檢查，機率可能不準。"],
  ["gate_failed", "目前用的模型不是最新回測的那一版。"],
  ["version_mismatch", "目前用的模型不是最新回測的那一版。"],
  ["version_unknown", "無法確認目前的模型是不是最新一版。"],
  ["backtest_unknown", "無法確認目前的模型是不是最新一版。"],
];

const input = PREGAME_FIXTURES.available;
const single = (serving: PregameServingMeta, noSignal = false) => {
  const response = { ...input.response!, serving };
  if (noSignal) response.items = response.items!.map((it) => ({ ...it, signals: {} }));
  return render(<PregameCard model={resolvePregameCard({ ...input, response })} homeName="樂天桃猿" />);
};

test("單場卡片：平常一句；降級與缺主要訊號時換驚嘆號，原因在前", () => {
  const ok = single({ status: "serving_current", degradation: null });
  assert.deepEqual(dots(ok), [{ kind: "info", label: "賽前勝率說明", text: NOTE }]);
  assert.doesNotMatch(plain(visibleMarkup(ok)), /模型資料|估算/);
  assert.match(plain(visibleMarkup(ok)), /模型方法/);
  for (const [degradation, reason] of LIMITS) {
    const html = single({ status: degradation === "serving_gate_failed" ? "serving_current" : "serving_previous", degradation });
    assert.deepEqual(dots(html), [{ kind: "limited", label: "賽前勝率說明，數據有限", text: `${reason} ${NOTE}` }]);
  }
  assert.equal(dots(single({ status: "serving_current", degradation: null }, true))[0].text, `這場資料不足，列不出主要依據。 ${NOTE}`);
});

const home = (serving: PregameServingMeta, pregame: unknown, trained: number | null = 2025, second = pregame) => render(<DailyHub calendar={null} postseason={null} summary={{
  scope: { season: 2026, kind_code: "A", kinds: ["A"], as_of: "2026-07-17" }, today: null, latest_game_day: null,
  next_slate: { game_date: "2026-07-18", days_from_as_of: 1, games: [198, 199].map((game_sno) => ({
    season: 2026, kind_code: "A", game_sno, game_date: "2026-07-18", venue: "桃園", away_team_code: "ACN011", away_team_name: "中信兄弟", away_score: null,
    home_team_code: "AJL011", home_team_name: "樂天桃猿", home_score: null, completed: false, delay_kind: null, orig_date: null, pregame: game_sno === 199 ? second : pregame })) },
  freshness: {
    as_of: "2026-07-17", last_completed_game_date: "2026-07-16",
    last_refresh: { at: null, ok: null, scope: null, hours_ago: null, status: "unknown", reason: null },
    coverage: { status: "covered", taipei_date: "2026-07-17", pending_games: [] }, unresolved_games: [],
  },
  availability: {
    schedule: { status: "ok", reason: null }, results: { status: "ok", reason: null },
    pregame_model: { reason: null, trained_through: trained, signals: null, ...serving },
  },
} as unknown as DailySummary} />);
const AVAILABLE = { status: "available", home_win_probability: 0.62, signals: {} };
const homeDots = (html: string) => dots(html).filter((d) => d.label.startsWith("賽前勝率說明"));

test("首頁：兩場都有勝率也只有一顆圖標，說明不重複寫在每張票券", () => {
  const html = home({ status: "serving_current", degradation: null }, AVAILABLE);
  assert.deepEqual(homeDots(html), [{ kind: "info", label: "賽前勝率說明", text: `賽前勝率${NOTE}` }]);
  assert.equal(plain(visibleMarkup(html)).split("62%").length - 1, 2);
  assert.doesNotMatch(plain(visibleMarkup(html)), /模型資料|球數需資料支援/);
  assert.equal(homeDots(home({ status: "serving_current" }, AVAILABLE, null))[0].text, "賽前勝率由模型估算。");
});

test("首頁：沒有一張票券顯示勝率就不出圖標，模型降級也一樣；有一張就出", () => {
  const missing = [null, { status: "unsupported" }, { status: "artifact_missing" }, { status: "no_features" }, { status: "error" },
    { status: "available", home_win_probability: null, signals: {} }];
  for (const pregame of missing) {
    for (const serving of [{ status: "serving_current", degradation: null }, { status: "serving_previous", degradation: "gate_failed" }] as PregameServingMeta[]) {
      const html = home(serving, pregame);
      assert.deepEqual(homeDots(html), [], JSON.stringify(pregame));
      assert.match(plain(visibleMarkup(html)), /中信兄弟/);
    }
  }
  assert.equal(homeDots(home({ status: "serving_current", degradation: null }, AVAILABLE, 2025, null)).length, 1);
});

test("首頁：降級換驚嘆號且原因在前", () => {
  for (const [degradation, reason] of LIMITS) {
    const html = home({ status: "serving_previous", degradation }, AVAILABLE);
    assert.deepEqual(homeDots(html), [{ kind: "limited", label: "賽前勝率說明，數據有限", text: `${reason} 賽前勝率${NOTE}` }]);
    assert.ok(!plain(visibleMarkup(html)).includes(reason));
  }
});
