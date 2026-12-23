import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { SAVED_PREGAME_OUTPUT } from "./pregame-card-fixtures.ts";
import {
  absentText, earlierText, favorsText, gamePageTabs, gapTexts, hitterResultText, matchupEmptyText, matchupResultText, NOTES_COPY,
  pitcherResultText, rateText, reliefText, savedProbabilityCard, versionText, type NotesVersion, type PregameNotesResponse,
} from "./pregame-notes.ts";

// 真實歷史場次（2026 第 243 場）以隔離庫演練產生的回應，不是手寫樣本。
const real = JSON.parse(readFileSync(new URL("./__fixtures__/pregame_notes_2026-A-243.json", import.meta.url), "utf8")) as PregameNotesResponse;
const current = real.current as NotesVersion;

test("對決用語：較明確才直說，線索弱只說略偏，都只有一句", () => {
  assert.equal(favorsText({ tier: "clear", favors: "hitter" }), "打者表現較好");
  assert.equal(favorsText({ tier: "clear", favors: "pitcher" }), "投手表現較好");
  assert.equal(favorsText({ tier: "weak", favors: "pitcher" }), "略偏投手");
});

test("全部文案不含誇大或預測用語", () => {
  const all = JSON.stringify(NOTES_COPY) + (["clear", "weak"] as const).flatMap((tier) =>
    (["hitter", "pitcher"] as const).map((favors) => favorsText({ tier, favors }))).join("");
  for (const word of ["剋星", "天敵", "吃定", "火燙", "看好", "命中", "必", "今天會贏"]) assert.ok(!all.includes(word), word);
});

test("救援、中繼為 0 不顯示，兩者都 0 是空字串", () => {
  assert.equal(reliefText({ saves: 6, holds: 16 }), "救援 6　中繼 16");
  assert.equal(reliefText({ saves: 0, holds: 8 }), "中繼 8");
  assert.equal(reliefText({ saves: 20, holds: 0 }), "救援 20");
  assert.equal(reliefText({ saves: 0, holds: 0 }), "");
});

test("率值省略個位 0", () => {
  assert.deepEqual([0.647, 1.342, 0, 0.9].map(rateText), [".647", "1.342", ".000", ".900"]);
});

test("版本列只寫發布時間與第幾版；先前版本標題另帶先發狀態與原定日期", () => {
  assert.equal(versionText(current), "08/05 12:05 發布・第 2 版");
  assert.equal(earlierText(real.earlier[0], current), "第 1 版・08/05 09:35 發布・先發公布前");
  assert.ok(earlierText(real.earlier[0], { ...current, target_game_date: "2026-08-20" }).endsWith("・原定 08/05 比賽"));
  assert.ok(earlierText(real.earlier[0], null).endsWith("・原定 08/05 比賽"));
});

test("沒有看點：開打前是準備中，開打後是沒有保存", () => {
  assert.equal(absentText(false), "賽前看點準備中");
  assert.match(absentText(true), /沒有保存賽前看點.*不會事後補做/);
  assert.equal(matchupEmptyText("starter_pending", false), "官方先發公布後顯示");
  assert.equal(matchupEmptyText("starter_pending", true), "發布時官方先發還沒公布");
  for (const r of [null, "coverage_low", "prior_unavailable"] as const) assert.equal(matchupEmptyText(r, true), "目前沒有符合條件的對位");
});

test("缺口寫明是哪一隊哪一天", () => {
  assert.deepEqual(gapTexts(current.payload), []);
  const p = { ...current.payload, gaps: [{ team_code: "AJL011", game_sno: 240, game_date: "2026-08-04", reason: "box_missing" }] };
  assert.deepEqual(gapTexts(p), ["發布時缺樂天桃猿 08/04 的比賽資料"]);
});

test("結果只陳述：打者、投手、對戰", () => {
  const results = real.results!;
  assert.equal(hitterResultText(results.hitters["0000006235"]), "4 打數 0 安打");
  assert.equal(hitterResultText(results.hitters["0000007076"]), "3 打數 3 安打、1 全壘打、1 保送");
  assert.equal(hitterResultText(undefined), "未上場");
  assert.equal(hitterResultText({ pa: 0, ab: 0, h: 0, hr: 0, bb: 0, hbp: 0 }), "有上場，沒有打席");
  assert.equal(pitcherResultText(results.pitchers["0000005372"]), "14 球、1 局、自責 0");
  assert.equal(pitcherResultText({ pitches: 20, outs: 2, er: 3, started: false }), "20 球、⅔ 局、自責 3");
  assert.equal(pitcherResultText({ pitches: 20, outs: 4, er: 0, started: false }), "20 球、1⅓ 局、自責 0");
  assert.equal(pitcherResultText({ pitches: 5, outs: 0, er: 0, started: false }), "5 球、0 局、自責 0");
  assert.equal(pitcherResultText(undefined), "未出賽");
  assert.equal(matchupResultText(results, "0000002679", "0000002286"), "刺殺、刺殺、刺殺");
  assert.equal(matchupResultText(results, "0000002679", "0000000000"), "沒有對戰");
  assert.equal(matchupResultText({ ...results, matchups_available: false }, "0000002679", "0000002286"), "賽後更新");
});

test("勝率卡只用發布當時存下的數字", () => {
  assert.equal(savedProbabilityCard(real, { ...current, payload: { ...current.payload, win_probability: null } }), null);
  const v = { ...current, payload: { ...current.payload, win_probability: SAVED_PREGAME_OUTPUT } };
  const card = savedProbabilityCard(real, v)!;
  assert.equal(card.status === "available" && card.probabilityText, "57%");
});

test("#498 保存版一律說「當時」的模型，不說「目前」；正常時沒有這句", () => {
  const notice = (degradation: typeof SAVED_PREGAME_OUTPUT.degradation) => {
    const card = savedProbabilityCard(real, { ...current, payload: { ...current.payload, win_probability: { ...SAVED_PREGAME_OUTPUT, degradation } } })!;
    return card.status === "available" ? card.servingNotice : "沒有勝率";
  };
  for (const d of ["gate_failed", "version_mismatch"] as const) assert.equal(notice(d), "當時用的模型不是最新回測的那一版。");
  for (const d of ["version_unknown", "backtest_unknown"] as const) assert.equal(notice(d), "無法確認當時的模型是不是最新一版。");
  assert.equal(notice(null), null);
});

// ── 頁籤清單（#396 F5）──
const page = { kind: "A", started: false, completed: false, hasLivelog: false, hasBox: false, hasUmpire: false, away: "樂天", home: "台鋼" };
const labels = (over: Partial<typeof page>) => gamePageTabs({ ...page, ...over }).map((t) => t.label);

test("一軍例行賽沒有逐打席：賽中與完賽都有總覽、賽前兩個頁籤", () => {
  assert.deepEqual(labels({ started: true }), ["總覽", "賽前"]);
  assert.deepEqual(labels({ completed: true, hasBox: true, hasUmpire: true }), ["總覽", "賽前"]);
});

test("有逐打席：頁籤與原本相同，賽前緊接在總覽之後", () => {
  assert.deepEqual(labels({ started: true, hasLivelog: true }), ["比賽總覽", "賽前", "逐打席"]);
  assert.deepEqual(labels({ completed: true, hasLivelog: true, hasBox: true, hasUmpire: true }),
    ["賽後戰報", "賽前", "逐打席", "樂天", "台鋼", "分析", "主審判決"]);
  assert.deepEqual(labels({ kind: "C", completed: true, hasLivelog: true, hasBox: true }), ["賽後戰報", "逐打席", "樂天", "台鋼", "分析"]);
});

test("未開賽、二軍與季後賽沒有逐打席時不出現頁籤", () => {
  assert.deepEqual(labels({}), []);
  for (const kind of ["C", "D", "E", "F"]) assert.deepEqual(labels({ kind, started: true, completed: true }), []);
});
