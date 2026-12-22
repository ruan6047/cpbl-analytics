import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { PregameNotes } from "./pregame-notes.tsx";
import type { MatchupItem, NotesVersion, PregameNotesResponse } from "@/lib/pregame-notes.ts";

// 真實歷史場次（2026 第 243 場）以隔離庫演練產生的回應。
const real = JSON.parse(readFileSync(new URL("../lib/__fixtures__/pregame_notes_2026-A-243.json", import.meta.url), "utf8")) as PregameNotesResponse;
const current = real.current as NotesVersion;
const CARD = <p>現役勝率卡</p>;
const render = (data: PregameNotesResponse | null | undefined, started: boolean) =>
  renderToStaticMarkup(<PregameNotes data={data} started={started}>{CARD}</PregameNotes>);
const order = (html: string, parts: string[]) => {
  const at = parts.map((p) => html.indexOf(p));
  assert.ok(at.every((i) => i >= 0), `缺少區塊：${parts.filter((_, i) => at[i] < 0).join("、")}`);
  assert.deepEqual([...at].sort((a, b) => a - b), at, "區塊順序不符");
};

test("未開賽：順序為戰績 → 近況 → 牛棚 → 對決 → 勝率 → 版本列，且不出現賽後結果", () => {
  const html = render(real, false);
  order(html, ["本季戰績", "觀戰重點", "打者近況", "牛棚近期使用負荷", "投打對決", "現役勝率卡", "第 2 版"]);
  assert.ok(!html.includes("data-result"));
  assert.ok(!html.includes("本場結果"));
});

test("開打後：保存的看點旁並列結果，勝率不拿現在的頂替，版本列在最上方", () => {
  const html = render(real, true);
  order(html, ["第 2 版", "本季戰績", "3 打數 3 安打、1 全壘打、1 保送"]);
  assert.ok(html.includes("本場對戰"));
  assert.ok(html.includes("發布時沒有取得賽前勝率"));
  assert.ok(!html.includes("現役勝率卡"));
});

test("比賽進行中還沒有結果時寫賽後更新，不寫未上場", () => {
  const html = render({ ...real, results: null }, true);
  assert.ok(html.includes("本場結果：賽後更新"));
  assert.ok(!html.includes("未上場") && !html.includes("沒有對戰"));
});

test("沒有保存看點：開打前準備中並保留勝率卡；開打後說明不補做", () => {
  const none = { ...real, current: null, earlier: [] };
  assert.ok(render(none, false).includes("賽前看點準備中"));
  assert.ok(render(none, false).includes("現役勝率卡"));
  assert.ok(render(none, true).includes("不會事後補做"));
  assert.ok(!render(none, true).includes("打者近況"));
});

test("讀取失敗或非適用賽別不擋掉勝率卡", () => {
  assert.ok(render(null, false).includes("現役勝率卡"));
  const html = render({ ...real, applicable: false, current: null }, false);
  assert.equal(html, renderToStaticMarkup(CARD));
});

test("超過三組時先列三組，其餘收在「再看 N 組」且一組不少", () => {
  const base = current.payload.matchups.find((m) => m.items.length)!;
  const items: MatchupItem[] = Array.from({ length: 5 }, (_, i) => ({ ...base.items[0], player_id: `T${i}`, name: `測試打者${i}` }));
  const payload = { ...current.payload, matchups: [{ ...base, items }] };
  const html = render({ ...real, current: { ...current, payload } }, false);
  assert.ok(html.includes("再看 2 組"));
  assert.equal(html.match(/data-tier=/g)?.length, 5 + real.earlier.flatMap((v) => v.payload.matchups).flatMap((m) => m.items).length);
  assert.ok(html.indexOf("測試打者2") < html.indexOf("再看 2 組") && html.indexOf("測試打者3") > html.indexOf("再看 2 組"));
});

test("先發名單只標正式先發；未公布時寫打線未公布", () => {
  assert.ok(render(real, false).includes("data-starter"));
  const html = render({ ...real, lineup: { status: "not_announced", source: null, player_ids: [] } }, false);
  assert.ok(html.includes("打線未公布") && !html.includes("data-starter"));
});

test("不完整的一天寫問號，不寫成 0", () => {
  const team = current.payload.teams[0];
  const pitcher = { ...team.bullpen[0], load: { ...team.bullpen[0].load,
    days: [{ date: "2026-08-04", offset: 1, pitches: 0, appearances: 0, complete: false }] } };
  const payload = { ...current.payload, teams: [{ ...team, bullpen: [pitcher] }] };
  const html = render({ ...real, earlier: [], current: { ...current, payload } }, false);
  assert.match(html, /data-day="1".*?>\?<\/span>/);
});

test("先發公布前就定稿的版本：開打後不寫「公布後顯示」，也不掛先發名單標籤", () => {
  const html = render({ ...real, current: real.earlier[0], earlier: [] }, true);
  assert.ok(html.includes("發布時官方先發還沒公布"));
  assert.ok(!html.includes("官方先發公布後顯示") && !html.includes("已標出正式先發打者"));
});
