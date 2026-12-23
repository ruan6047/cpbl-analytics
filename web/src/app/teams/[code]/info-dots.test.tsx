import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import type { TeamHotZoneResponse, TeamSplitScope } from "@/lib/api";
import { dots, plain, visibleMarkup } from "../../../../test/markup.ts";
import { TeamFocusSection } from "./focus-section.tsx";
import { ManagersTable } from "./parts.tsx";
import { TeamScopeOverview } from "./scope-overview.tsx";

// #498：球隊頁的說明收進標題旁圖標。這裡驗「什麼條件出現哪一種」，數字是示意。

const scope = (g: number) => ({ teams: [{ code: "AAA011", g, ops: 0.7, era: 3.5, whip: 1.2, rs_pg: 4, ra_pg: 4, run_diff: 0 }] }) as unknown as TeamSplitScope;
const overview = (g: number, half: "full" | "first" | "second") =>
  renderToStaticMarkup(<TeamScopeOverview teamCode="AAA011" scope={scope(g)} teamN={6} half={half} />);

test("攻守概覽：半季不到 25 場才出現驚嘆號，場數留在畫面", () => {
  const few = overview(18, "second");
  assert.deepEqual(dots(few), [{ kind: "limited", label: "攻守概覽說明，數據有限", text: "這半季只打了 18 場，數字起伏大。" }]);
  assert.match(plain(visibleMarkup(few)), /^18 場/);
  assert.deepEqual(dots(overview(25, "second")), []);
  assert.deepEqual(dots(overview(18, "full")), [], "全年不標");
});

const hot = (untracked: number) => ({
  available: true, window: { start: "2026-10-01", end: "2026-10-14" },
  coverage: { games_in_window: 12, untracked_games: untracked },
  batters: { min_bip: 5, items: [{ player_id: "1", name: "示意打者", bip: 8, avg_ev: 140, max_ev: 165 }] },
  pitchers: { min_pitches: 20, items: [] },
}) as unknown as TeamHotZoneResponse;
const focus = (untracked: number) =>
  renderToStaticMarkup(<TeamFocusSection upcoming={undefined} pregame={null} hotZone={hot(untracked)} records={null} recentGames={null} />);

test("近期熱區：有場次無追蹤時同一顆換成驚嘆號、原因排第一行；場數留在畫面", () => {
  const usual = "依平均擊球初速（投手依揮空率）排序，只用 2026 年起的官方逐球追蹤。";
  assert.deepEqual(dots(focus(0))[0], { kind: "info", label: "近期球員熱區說明", text: usual });
  assert.doesNotMatch(plain(visibleMarkup(focus(0))), /場無追蹤/);
  const gap = focus(3);
  assert.deepEqual(dots(gap)[0], { kind: "limited", label: "近期球員熱區說明，數據有限", text: `沒有追蹤的比賽不算進來，名次可能和實際不同。 ${usual}` });
  assert.match(plain(visibleMarkup(gap)), /3 場無追蹤/);
});

// 六種列（#494 之後）：標 ●（本站逐場，只有 2026 起）、維基、人工校正、跨 2025／2026 的合計、無法確認、還沒出賽的新任者。
const manager = (name: string, from: number, to: number, source: "db" | "wiki" | "corrected" | "mixed", more: object = {}) => ({
  era: "", name, from, to, g: 3, w: 2, l: 1, t: 0, win_pct: 0.667, postseason: null, championships: 0, source, player_id: null, ...more,
});

test("歷任總教練：說明收進標題旁圖標（定稿逐字），畫面不留段落、不用原生 title；● 只標本站逐場的列", () => {
  const html = renderToStaticMarkup(<ManagersTable managers={[
    manager("示意甲", 2026, 2026, "db"), manager("示意乙", 1991, 1999, "wiki"),
    manager("示意丙", 2020, 2026, "mixed"), manager("示意丁", 2027, 2027, "db", { not_yet_played: true }),
    manager("示意戊", 2007, 2009, "corrected"),
    manager("示意己", 2011, 2012, "corrected", { g: null, w: null, l: null, t: null, win_pct: null, record_unverified: true }),
  ]} />);
  assert.deepEqual(dots(html), [{ kind: "info", label: "歷任總教練說明",
    text: "標 ● 的戰績由本站逐場計算；沒標的，2025 年以前來自維基百科、台灣棒球維基館等來源。 季後賽「—」表示來源沒有資料。" }]);
  assert.match(html, /歷任總教練<\/h2><button/);
  const seen = plain(visibleMarkup(html));
  assert.doesNotMatch(seen, /維基|逐場|互相矛盾/);
  assert.doesNotMatch(html, /\stitle=/);
  assert.match(seen, /示意甲 2026 2-0-1 ?●/);
  assert.match(seen, /示意丁 2027 尚未出賽/);
  assert.match(seen, /示意己 2011–2012 —（戰績無法確認） — /); // #494：空值不當 0，勝率也是「—」
  assert.equal(seen.split("●").length - 1, 1);
});
