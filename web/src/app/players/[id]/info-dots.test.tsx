import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import type { StatRow } from "@/lib/client";
import { AbilityCard } from "@/components/ability-card";
import { dots, plain, visibleMarkup } from "../../../../test/markup.ts";
import { FieldingSection } from "./fielding.tsx";
import { type Movement, MovementSection, TrackingSection } from "./tracking.tsx";
import type { Disc } from "./lib.ts";

// #498：球員頁各區的說明收進標題旁圖標。這裡驗「什麼條件出現哪一種」，數字是示意。

const field = (o: Partial<Record<string, unknown>>) => renderToStaticMarkup(
  <FieldingSection fielding={[{ g: 40, tc: 90, po: 80, a: 6, e: 4, dp: 1, fpct: 0.956, ...o } as unknown as StatRow]}
    fieldingCareer={[]} fieldFromYear={null} qualifyOuts={300} seasonKind="A" scope="season"
    league={{ 左外野手: { n: 12, a9: 0.3, dp9: 0.1, tc9: 2, fpct: 0.98 } }} />);

test("守備指標：外野手達標＝資訊圖標；不到 100 局＝驚嘆號且原因在前", () => {
  const paradox = "外野手：助殺少不等於臂力差，跑者可能不敢跑。";
  assert.deepEqual(dots(field({ pos: "左外野手", outs: 900 })),
    [{ kind: "info", label: "守備指標說明", text: paradox }]);
  const few = field({ pos: "左外野手", outs: 150 });
  assert.deepEqual(dots(few), [{ kind: "limited", label: "守備指標說明，數據有限", text: `守備不到 100 局，不和聯盟比較。 ${paradox}` }]);
  assert.match(plain(visibleMarkup(few)), /50 局/); // 局數留在畫面
});

test("守備指標：內野手達標沒有說明要放就不出現圖標；一壘與投手照舊用一句文字", () => {
  assert.deepEqual(dots(field({ pos: "二壘手", outs: 900 })), []);
  assert.match(plain(field({ pos: "一壘手", outs: 900 })), /一壘守備不評價，只列原始數據。/);
  assert.match(plain(field({ pos: "投手", outs: 100 })), /投手守備樣本少，不評價，只列原始數據。/);
});

test("守備指標：沒有守備局數時用一句文字，不出現圖標", () => {
  const none = field({ pos: "左外野手", outs: null });
  assert.match(plain(visibleMarkup(none)), /2018 年前沒有守備局數，只列累計數據。/);
  assert.deepEqual(dots(none), []);
});

const disc = (n: number) => ({
  points: Array.from({ length: n }, () => ({ x: 0, y: 0.7, pt: "速球", sw: false, wh: false, result: "ball" })),
  spray: [], batted: [], summary: { swing_pct: null }, quality: {}, quality_by_pt: {},
}) as unknown as Disc;

test("逐球追蹤：少於 50 球才出現驚嘆號，球數留在標題", () => {
  const few = renderToStaticMarkup(<TrackingSection disc={disc(32)} role="batting" seasonKind="A" />);
  assert.deepEqual(dots(few)[0], { kind: "limited", label: "逐球追蹤說明，數據有限", text: "只有 32 球有追蹤資料，分布和比率看個大概就好。" });
  assert.match(plain(visibleMarkup(few)), /逐球追蹤 本季 · 32 球/);
  const enough = renderToStaticMarkup(<TrackingSection disc={disc(50)} role="batting" seasonKind="A" />);
  assert.ok(!dots(enough).some((d) => d.kind === "limited"));
});

test("好球帶熱區：投手的提示分清投球分佈與其他圖的白色，畫面不留小字；打者只有本人平均", () => {
  const html = (role: "batting" | "pitching") =>
    renderToStaticMarkup(<TrackingSection disc={disc(60)} role={role} seasonKind="A" />);
  const zone = (role: "batting" | "pitching") => dots(html(role)).filter((d) => d.label === "好球帶熱區說明");
  assert.deepEqual(zone("pitching"), [{ kind: "info", label: "好球帶熱區說明",
    text: "投球分佈的白色是 13 區均勻，其他圖的白色是本人平均。 「—」是樣本不足。從捕手方向看。 場內球不含三振。" }]);
  assert.doesNotMatch(plain(visibleMarkup(html("pitching"))), /均勻/);
  assert.deepEqual(zone("batting"), [{ kind: "info", label: "好球帶熱區說明",
    text: "白色是本人平均，「—」是樣本不足。從捕手方向看。 場內球不含三振。" }]);
});

test("球種位移：左投才寫聯盟平均已換成左投方向；推定球種留在標題", () => {
  const mov = (throws: string): Movement => ({ throws, points: [{ pt: "速球", hb: 10, ivb: 30 }], summary: [],
    release: { points: [], summary: [], consistency_cm: null } });
  const left = renderToStaticMarkup(<MovementSection mov={mov("左投")} />);
  assert.match(dots(left)[0].text, /左投時，聯盟平均已換成左投方向。/);
  assert.match(plain(visibleMarkup(left)), /球種位移（推定球種・ 1 球）|球種位移（推定球種・1 球）/);
  assert.doesNotMatch(dots(renderToStaticMarkup(<MovementSection mov={mov("右投")} />))[0].text, /左投/);
});

test("能力值：打者的提示講明沒有合格守位時圖上落在中心，不代表最弱", () => {
  const card = { available: true, role: "batting", scope: "career",
    axes: [{ key: "defense", label: "守備", pr: null, grade: null, components: [], note: "守備樣本不足" }] };
  const [dot] = dots(renderToStaticMarkup(<AbilityCard card={card} />));
  assert.equal(dot.label, "能力值計算方式說明");
  assert.ok(dot.text.includes("以守備為主但無合格守位者則標示「守備樣本不足」，不以打擊值代填。圖上會落在中心，不代表最弱。"));
});

// 這區在用戶端取數，SSR 畫不出來，直接對原始碼的逐字文案
test("進階指標：越大越好只講 RE24 和 wSB，不套到捕手的 RA/9", () => {
  const src = readFileSync(new URL("./sabr.tsx", import.meta.url), "utf8");
  assert.ok(src.includes('"RE24 和 wSB 打者越大越好；投手的 RE24 越小越好。"'));
});
