import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { METHODOLOGY_SECTIONS } from "./methodology-anchors.ts";
import {
  DATA_NOTES,
  METHODOLOGY_CONTENT,
  NOT_ON_SITE,
  SECTION_IDS,
} from "./methodology-content.ts";

test("內容覆蓋 anchor 契約的全部五段，不多不少", () => {
  assert.deepEqual(Object.keys(METHODOLOGY_CONTENT), Object.keys(METHODOLOGY_SECTIONS));
  assert.deepEqual(SECTION_IDS, Object.keys(METHODOLOGY_SECTIONS));
});

test("每段六欄齊備且非空（§5.14：問題／期間／baseline／validation／限制／版本）", () => {
  for (const [id, entry] of Object.entries(METHODOLOGY_CONTENT)) {
    assert.ok(entry.question.length > 0, `${id} 缺回答的問題`);
    assert.ok(entry.period.length > 0, `${id} 缺資料期間`);
    assert.ok(entry.baseline.length > 0, `${id} 缺 baseline`);
    assert.ok(entry.validation.length > 0, `${id} 缺 validation`);
    assert.ok(entry.limits.length > 0, `${id} 缺限制`);
    assert.ok(entry.version.length > 0, `${id} 缺版本`);
  }
});

test("區間紅線：全文只允許以否定句「並非統計信賴區間」提及信賴區間", () => {
  const corpus = JSON.stringify(METHODOLOGY_CONTENT) + JSON.stringify(NOT_ON_SITE);
  const stripped = corpus.replaceAll("並非統計信賴區間", "");
  assert.equal(stripped.includes("信賴區間"), false);
  // 賽前勝率的區間必須以固定名稱「模型敏感度區間」出現（與 pregame-card 紅線一致）。
  assert.ok(JSON.stringify(METHODOLOGY_CONTENT.pregame).includes("模型敏感度區間"));
});

test("no-go 邊界：未上線模型不得出現能力暗示字眼", () => {
  const corpus = JSON.stringify(NOT_ON_SITE);
  for (const banned of ["即將", "敬請期待", "coming soon", "預計上線"]) {
    assert.equal(corpus.includes(banned), false, `不得出現「${banned}」`);
  }
});

test("天敵禁詞：與 /matchups 紅線一致，methodology 全文（含 no-go 段）不得出現「天敵」斷言", () => {
  // /matchups insight-state.test.ts 已禁「天敵」；對戰 credibility 一律用
  // 「對戰劣勢／優勢候選」的描述性語氣，方法頁不得例外。
  const corpus = JSON.stringify(METHODOLOGY_CONTENT) + JSON.stringify(NOT_ON_SITE);
  assert.equal(corpus.includes("天敵"), false);
});

test("靜態內容不得寫死 training instance id：每次重訓都會換號，寫死必定失真", () => {
  // trainer 以 int(time.time()) 鑄版本號，且上線程序要求部署後立即 refresh。
  // 實際版本一律由 /api/v1/outcome/pregame/serving 與回測面板即時呈現。
  const corpus = JSON.stringify(METHODOLOGY_CONTENT) + JSON.stringify(NOT_ON_SITE);
  assert.equal(
    /outcome-simple-\d+/.test(corpus),
    false,
    "methodology 靜態文案不得出現 outcome-simple-<epoch> 這種訓練實例編號",
  );
});

test("#478：WP 驗證段寫明只驗到 2026-08-07 的 240 場，不承諾季末重跑或隨賽季更新", () => {
  const entry = METHODOLOGY_CONTENT["winprob-validation"];
  assert.equal(
    entry.period,
    "一軍例行賽逐打席；訓練資料 2018 年起，逐季驗證 2021–2026（2026 年只驗證到 2026-08-07 的 240 場，之後的場次不在驗證範圍）。",
  );
  const all = JSON.stringify(entry);
  assert.ok(all.includes("母體固定在資料截止日（as-of 2026-08-07），不隨賽季更新。"));
  for (const stale of ["季末須重跑", "進行中賽季", "持續增加", "數字變動是正常狀態"]) {
    assert.equal(all.includes(stale), false, `不得出現「${stale}」`);
  }
});

test("#498 數據說明：從頁面刪掉的來源與算法各有落點", () => {
  const body = (id: string) => DATA_NOTES.find((n) => n.id === id)?.body ?? "";
  for (const [no, id, text] of [
    ["N102", "ds-tracking", "由球場設備收集"],
    ["N119", "ds-source", "逐打席與守備局數 2018 年起（二軍同）"],
    ["N246", "ds-source", "球場頁的選手差距用官方生涯分項，含 2018 年以前"],
    ["N142", "ds-style", "速度戰＝上壘後啟動盜壘的頻率"],
    ["N144", "ds-style", "選球紀律是合成項目，沒有單一原始值，歷年圖改畫和聯盟的差距"],
    ["N150", "ds-roster", "一軍取自當季成績，二軍取自二軍逐場"],
    ["N155", "ds-roster", "教練取自官方現役名單，總教練由本站維護"],
    ["N157", "ds-champion", "中文維基百科"],
    ["N240", "ds-park", "該季沒有其他球場場次可比的隊不計入"],
    ["N240", "ds-park", "該季在這裡的場數，乘上在其他球場的場均，加總成期望值"],
    ["N060", "ds-rebuild", "先發名單（依第一輪打席）"],
    ["N065", "ds-rebuild", "首球好球率、揮空率"],
  ]) assert.ok(body(id).includes(text), `${no} 在 ${id} 找不到「${text}」`);
  // N123：二軍各年度排行已有救援、中繼（#532），不再寫成限制
  assert.equal(body("ds-source").includes("二軍的救援、中繼只有"), false);
  assert.equal(new Set(DATA_NOTES.map((n) => n.id)).size, 7);
});

test("#498 球風七項的名稱與順序和球風頁相同（對照 API 真實回應的軸名）", () => {
  const { style_axes } = JSON.parse(readFileSync(new URL("./__fixtures__/playoffs_comparison_2026-C.json", import.meta.url), "utf8")) as
    { style_axes: { label: string }[] };
  const body = DATA_NOTES.find((n) => n.id === "ds-style")!.body;
  assert.deepEqual([...body.matchAll(/(?:^|；)([^＝；]+)＝/g)].map((m) => m[1]), style_axes.map((a) => a.label));
});
