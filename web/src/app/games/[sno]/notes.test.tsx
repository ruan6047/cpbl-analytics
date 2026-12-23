// #498：單場頁的說明收進標題旁圖標；畫面只留短標記，數據不足時圖標換驚嘆號。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { SearchParamsContext } from "next/dist/shared/lib/hooks-client-context.shared-runtime.js";

import { dots, plain, visibleMarkup } from "../../../../test/markup.ts";
import { WinProbChart, type WpPoint } from "@/components/win-prob-chart.tsx";
import { WpSwingBadge } from "@/components/wp-swing-badge.tsx";
import { installMiniDom } from "../../../../test/mini-dom.ts";
import type { PaFact } from "@/lib/game-facts.ts";
import BoxTabs from "./box-tabs.tsx";
import { DataStateNotice } from "./parts/data-state-notice.tsx";
import { JumpLinks } from "./recap/jump-links.tsx";
import { KeyPlays } from "./recap/key-plays.tsx";

const seen = (html: string) => plain(visibleMarkup(html));
const PLAY = {
  pa_id: "x", pa_index: 1, state: "ready", inning: 8, half: "2", outs_before: 1, bases_before: ["1"],
  away_score_before: 1, home_score_before: 1, away_score_after: 1, home_score_after: 3,
  hitter: { player_id: "1", name: "甲" }, end_hitter: null, pitcher: { player_id: "2", name: "乙" },
  result_action: "全壘打", outcome_family: null, start_event_no: "1", end_event_no: "1", member_event_nos: ["1"],
  runs_on_play: 2, delta_re24: 1.5, delta_wp: 0.3, wp_before: 0.55, wp_after: 0.85, unavailable_reason: null, garbage_time: false,
} as unknown as PaFact;
const WP = "勝率由模型推算，很高或很低時可能差 4–6 個百分點；變化量受影響較小。";
const keyPlays = (signal: "delta_wp" | "delta_re24", plays = [PLAY]) => renderToStaticMarkup(
  <KeyPlays plays={plays} selection={{ signal, min_abs: 0.03, degraded: signal === "delta_re24", reason: null }}
    homeName="中信兄弟" awayName="味全龍" homeCode="ACN011" awayCode="AAA011" />);

test("關鍵打席：怎麼挑收在圖標；無法依勝率挑選時標題留「依得分期望」並換驚嘆號", () => {
  const normal = keyPlays("delta_wp");
  assert.deepEqual(dots(normal), [{ kind: "info", label: "關鍵打席說明", text: `挑勝率變化最大的打席，增減都算，照時間排。 ${WP}` }]);
  assert.match(seen(normal), /選取方法/);
  assert.doesNotMatch(seen(normal), /依得分期望|挑勝率變化|百分點|選出/);

  const degraded = keyPlays("delta_re24", [{ ...PLAY, delta_wp: null } as PaFact]);
  assert.deepEqual(dots(degraded), [{ kind: "limited", label: "關鍵打席說明，數據有限", text: "無法依勝率挑選，改挑得分期望變化最大的打席，增減都算，照時間排。" }]);
  assert.match(seen(degraded), /關鍵打席 依得分期望 選取方法/);
});

test("關鍵打席沒有入選：依哪個準則、降級短標與方法入口都還在", () => {
  const normal = keyPlays("delta_wp", []);
  assert.equal(seen(normal), "關鍵打席 選取方法 本場沒有明顯的關鍵打席。");
  assert.deepEqual(dots(normal), [{ kind: "info", label: "關鍵打席說明", text: `挑勝率變化最大的打席，增減都算，變化太小的不列。 ${WP}` }]);
  const degraded = keyPlays("delta_re24", []);
  assert.equal(seen(degraded), "關鍵打席 依得分期望 選取方法 本場沒有明顯的關鍵打席。");
  assert.deepEqual(dots(degraded), [{ kind: "limited", label: "關鍵打席說明，數據有限",
    text: "無法依勝率挑選，改挑得分期望變化最大的打席，增減都算，變化太小的不列。" }]);
});

test("關鍵打席降級、同一場曲線仍有勝率：提示只說挑選方式，不說整場沒有勝率", () => {
  // 兩區各自取數：關鍵打席可能因二軍分布未建置、沒有可評分的打席等原因降級，曲線照樣畫得出來。
  const items = Array.from({ length: 5 }, (_, i): WpPoint => ({ evt: String(i), inning: i + 1, half: "1", hitter: "甲", away: 0, home: i, wp: 0.5 + i / 10 }));
  const curve = renderToStaticMarkup(<WinProbChart items={items} homeName="中信兄弟" awayName="味全龍" homeColor="#000" onSelect={() => {}} />);
  for (const [plays, tail] of [[[{ ...PLAY, delta_wp: null } as PaFact], "照時間排"], [[], "變化太小的不列"]] as const) {
    const page = keyPlays("delta_re24", [...plays]) + curve;
    assert.match(seen(page), /關鍵打席 依得分期望 選取方法 .*勝率變化 中信兄弟 視角/);
    const [key, wp] = dots(page);
    assert.deepEqual([key.label, wp.label], ["關鍵打席說明，數據有限", "勝率變化說明"]);
    assert.doesNotMatch(key.text, /這場|整場|本場|沒有勝率|勝率資料/);
    assert.equal(key.text, `無法依勝率挑選，改挑得分期望變化最大的打席，增減都算，${tail}。`);
  }
});

test("勝率變化：限制收在曲線標題旁；擺動數字不再帶原生 title", () => {
  const items = Array.from({ length: 5 }, (_, i): WpPoint => ({ evt: String(i), inning: 1, half: "1", hitter: "甲", away: 0, home: 0, wp: 0.5 }));
  const html = renderToStaticMarkup(<WinProbChart items={items} homeName="中信兄弟" awayName="味全龍" homeColor="#000" onSelect={() => {}} />);
  assert.deepEqual(dots(html), [{ kind: "info", label: "勝率變化說明",
    text: "依局數、上下半局、比分、壘包、出局數和主場優勢推算，沒算進兩隊戰力和先發投手。 勝率很高或很低時，可能差 4–6 個百分點。" }]);
  assert.equal(seen(html), "勝率變化 中信兄弟 視角");
  const badge = renderToStaticMarkup(<WpSwingBadge value={0.3} homeName="中信兄弟" awayName="味全龍" homeColor="#000" awayColor="#111" />);
  assert.doesNotMatch(badge, /title=/);
});

test("資料核對中、等官方：一句話講完原因", () => {
  const notice = (state: "reconciling" | "stale_live", reason: string | null) => seen(renderToStaticMarkup(<DataStateNotice state={state} reason={reason} />));
  assert.match(notice("reconciling", "score_mismatch"), /關鍵打席暫不顯示：即時來源的比分與逐打席推導不一致。核對完會自動補上。/);
  assert.match(notice("stale_live", null), /官方還沒宣告比賽結束，戰報稍後顯示。/);
  assert.doesNotMatch(seen(renderToStaticMarkup(<JumpLinks onPlayByPlay={() => {}} />)), /記分板/);
});

// ── 分析與主審判決（主審要等 fetch 回來，故實際掛載） ──
const live = {
  game: { game_sno: 5, kind_code: "A", year: 2026, away_team_code: "AAA011", home_team_code: "ACN011", away_team_name: "客", home_team_name: "主" },
  detail: { head_umpire: "測試主審" }, batting: [], pitching: [], livelog: [], scoreboard: [], tracking: [], batter_avg: {}, has_tracking: true, spray: [],
} as never;
const wrap = (node: ReactNode) => <SearchParamsContext.Provider value={new URLSearchParams() as never}>{node}</SearchParamsContext.Provider>;

test("分析：進攻與投手效率共用一顆圖標，欄位不再帶小註", () => {
  const html = renderToStaticMarkup(wrap(<BoxTabs data={live} tab="ana" />));
  assert.deepEqual(dots(html), [{ kind: "info", label: "進攻與投手效率說明",
    text: "只有一場，數字起伏大。粗體是較好的一方。 得分效率＝得分÷上壘人次；揮空率＝揮空÷揮擊。" }]);
  assert.match(seen(html), /投手用球 實色好球・淡色壞球/);
  assert.doesNotMatch(seen(html), /越低越|小樣本|重建|著色|÷/);
});

const realFetch = globalThis.fetch;
let restoreDom = () => {};
beforeEach(() => { restoreDom = installMiniDom(); });
afterEach(() => { globalThis.fetch = realFetch; restoreDom(); });

test("主審判決：非官方與好球帶說明合成一顆圖標，頁尾註記移除", async () => {
  const { mount } = await import("../../../../test/mini-dom.ts");
  globalThis.fetch = (async () => new Response(JSON.stringify({
    season: 2026, zone: { half_width: 0.22, top: 1, bot: 0.5 }, summary: { called: 1, called_strikes: 1, called_balls: 0 },
    pitches: [{ side: 0, height: 0.8, called_strike: true, inning_seq: 1, ball_cnt: 0, strike_cnt: 0 }],
  }), { status: 200 })) as typeof fetch;
  const page = await mount(wrap(<BoxTabs data={live} tab="umpire" />));
  const all = page.text();
  assert.equal(all.split("由逐球追蹤推算，非官方，也不評判判決對錯。").length - 1, 1);
  assert.equal(all.split("方框是固定大小的好球帶，沒有依打者身高調整。").length - 1, 1);
  assert.doesNotMatch(all, /推算、非官方|\* 註|22\.0 cm|僅作空間參考/);
  await page.unmount();
});
