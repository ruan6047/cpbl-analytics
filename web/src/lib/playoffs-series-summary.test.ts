import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  batterValueText,
  boardReady,
  coverageTag,
  mvpBadge,
  pitcherValueText,
  showSummary,
  signed1,
  summaryLimits,
  turningNote,
  type SeriesSummary,
  type SeriesSummaryBlock,
} from "./playoffs-series-summary.ts";

// 真實樣本：本機 DB 唯讀取得的 2026-10-16 series_summary（E1–E4 4/4 涵蓋、C 未開打；見 _provenance）。
const REAL = JSON.parse(readFileSync(new URL("./__fixtures__/playoffs-series-summary_2026-10-16.json", import.meta.url), "utf8")) as SeriesSummary;
const TURNING = { signal: "delta_wp", degraded: false, reason: null, min_abs: 0.03, scope: "full", degraded_games: [], items: [] };
const E = (change: Partial<SeriesSummaryBlock> = {}): SeriesSummaryBlock => ({ ...structuredClone(REAL).previous!, ...change });

test("真實樣本：C 0 場不渲染、E 照排；完整涵蓋時沒有「數據有限」的原因", () => {
  assert.equal(showSummary(REAL.current), false);
  assert.equal(showSummary(REAL.previous), true);
  assert.equal(boardReady(REAL.previous!), true);
  assert.deepEqual(summaryLimits(REAL.previous!), []);
  assert.equal(coverageTag(REAL.previous!), null);
});

test("沒涵蓋完：說算到幾場；還沒到與不完整分開說，短標留在畫面", () => {
  const partial = E({ status: "partial", games_covered: 3, missing_games: [2] });
  assert.deepEqual(summaryLimits(partial), ["只算到 3/4 場，第 2 場還沒到。"]);
  assert.equal(coverageTag(partial), "3/4 場");
  const excluded_games = [{ series_game_no: 4, reason: "terminal_event_missing" }];
  assert.deepEqual(summaryLimits(E({ status: "partial", games_covered: 2, missing_games: [2, 4], excluded_games })),
    ["只算到 2/4 場，第 2 場還沒到，第 4 場資料不完整。"]);
  const pending = E({ status: "pending_pa", games_covered: 0, missing_games: [1, 2, 3, 4], batters: [], pitchers: [] });
  assert.equal(boardReady(pending), false);
  assert.deepEqual(summaryLimits(pending), ["只算到 0/4 場，第 1、2、3、4 場還沒到。"]);
});

test("讀不到、責任投手無法判定、缺單場 MVP 各一句", () => {
  assert.deepEqual(summaryLimits(E({ status: "unavailable" })), ["累計榜暫時無法讀取，比分和官方 MVP 不受影響。"]);
  assert.deepEqual(summaryLimits(E({ pitcher_unattributed: 1, mvp_missing_games: [3] })),
    ["有 1 個打席無法判定責任投手，沒算進投手榜。", "第 3 場 MVP 還沒取得，次數沒算進去。"]);
});

test("轉折怎麼挑：每種狀態只說一種算法，範圍跟著小標", () => {
  const block = (turning: object, change: Partial<SeriesSummaryBlock> = {}) => { const b = E(change); b.turning_points = { ...TURNING, ...turning } as never; return b; };
  const wp = "增減都算，照時間排。勝率由模型推算，變化量受已知偏差影響較小。";
  assert.deepEqual([turningNote(block({})), summaryLimits(block({}))], [`三大轉折挑本系列勝率變化最大的打席，最多 3 個，${wp}`, []]);
  assert.equal(turningNote(block({ scope: "covered_only" }, { status: "partial" })), `轉折挑已算到的場次裡勝率變化最大的打席，最多 3 個，${wp}`);
  const both = block({ scope: "covered_only", degraded: true, signal: "delta_re24" }, { status: "partial", games_covered: 3, missing_games: [2] });
  assert.equal(turningNote(both), null);
  assert.deepEqual(summaryLimits(both), ["只算到 3/4 場，第 2 場還沒到。",
    "勝率資料不完整，轉折改挑已算到的場次裡得分期望變化最大的打席，最多 3 個，增減都算，照時間排。"]);
  for (const status of ["pending_pa", "unavailable"] as const) {
    const b = E({ status }); b.turning_points = null;
    assert.equal(turningNote(b), null);
  }
});

test("格式：一位小數帶號、-0.0 不出現；精簡數值與章", () => {
  assert.equal(signed1(2.4087), "+2.4");
  assert.equal(signed1(-0.31), "-0.3");
  assert.equal(signed1(-0.04), "0.0");
  assert.equal(batterValueText(1.6517), "+1.7 分");
  assert.equal(pitcherValueText(3.4458), "+3.4 分");
  assert.equal(mvpBadge(0), null);
  assert.equal(mvpBadge(2), "MVP ×2");
});
