// #510：切換查詢時，標題列與單組卡只顯示屬於目前查詢的資料，不拿上一份的日期、對手數、資料涵蓋頂著。
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";
import { useLayoutEffect, useRef, useState } from "react";

import { installMiniDom, mount, settleEffects } from "../../../test/mini-dom.ts";
import { DEFAULT_CONTROLS, type MatchupControls } from "./controls.ts";
import MatchupExplorer from "./explorer.tsx";

const realFetch = globalThis.fetch;
let restoreDom = () => {};
/** 收到就扣住、之後才放行的請求（測延遲回應）。 */
let hold: ((url: URL) => boolean) | null = null;
let held: { url: URL; release: () => void }[] = [];
let broken: ((url: URL) => boolean) | null = null;
/** 每次條件改變後第一個畫到畫面上的內容：這時新查詢還沒送出。 */
let frames: string[] = [];

const THROUGH: Record<string, string> = { A: "2027-10-06", C: "2027-10-21", E: "2027-10-12" };
const COUNT: Record<string, number> = { A: 53, C: 7, E: 9 };
const row = { plate_appearances: 5, at_bats: 5, hits: 1, avg: 0.2, ops: 0.4, home_runs: 0, so: 1 };

function body(url: URL): unknown {
  const kind = url.searchParams.get("kind_code") ?? "";
  const past = url.searchParams.get("scope") === "range";
  const coverage = past ? { career: false, annual_years: [2026] } : { career: true, annual_years: [2026, 2027] };
  if (url.pathname === "/api/v1/players/1/matchups") return { coverage, available_count: past ? 3 : COUNT[kind],
    data_through: past ? null : THROUGH[kind], items: [{ ...row, opp_id: `opp-${kind}`, opp_name: `對手${kind}` }] };
  if (url.pathname === "/api/v1/matchups") return { coverage, items: ["A", "C"].map((k) => ({ ...row, kind_code: k,
    hitter_name: "打者", pitcher_name: "投手", data_through: past ? null : THROUGH[k] })) };
  return { items: [] };
}

beforeEach(() => {
  restoreDom = installMiniDom();
  [hold, held, broken, frames] = [null, [], null, []];
  globalThis.fetch = (async (input: string) => {
    const url = new URL(String(input), "http://localhost");
    const reply = url.pathname.endsWith("/insights") || broken?.(url) ? new Response("{}", { status: 503 }) : Response.json(body(url));
    if (hold?.(url)) await new Promise<void>((release) => held.push({ url, release }));
    return reply;
  }) as typeof fetch;
});
afterEach(() => { globalThis.fetch = realFetch; restoreDom(); });

function Host({ start }: { start: Partial<MatchupControls> }) {
  const [controls, setControls] = useState<MatchupControls>({ ...DEFAULT_CONTROLS, ...start });
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => { frames.push(box.current?.textContent ?? ""); }, [controls]);
  return (
    <div ref={box}>
      <MatchupExplorer pid="1" role="batting" subjectName="測試球員" controls={controls} currentSeason={2027}
        onPatch={(patch) => setControls((c) => ({ ...c, ...patch }))} />
    </div>
  );
}

const release = async (match: (url: URL) => boolean) => {
  for (const one of held.filter((h) => match(h.url))) one.release();
  held = held.filter((h) => !match(h.url));
  await settleEffects();
};
const isKind = (kind: string) => (url: URL) => url.searchParams.get("kind_code") === kind;
const isRange = (url: URL) => url.searchParams.get("scope") === "range";
/** 上一份清單的任何痕跡：日期、對手數、資料涵蓋。 */
const LIST_FACTS = /資料到|位對手|資料涵蓋/;
const LATEST_C = /7 位對手・資料涵蓋 2026 年、本季、生涯・對戰資料到 2027\/10\/21/;

test("換賽別、回應還沒到：不顯示上一個賽別的日期、對手數與涵蓋；到了才顯示新的", async () => {
  const page = await mount(<Host start={{ kind: "C" }} />);
  assert.match(page.text(), LATEST_C);
  hold = isKind("A");
  await page.select("A");
  assert.match(page.text(), /本季・一軍例行賽/);
  assert.doesNotMatch(page.text(), LIST_FACTS);
  assert.doesNotMatch(frames.at(-1)!, LIST_FACTS, "查詢送出前的那一格也不能有");
  assert.doesNotMatch(frames.at(-1)!, /對手C/);
  await release(isKind("A"));
  assert.match(page.text(), /53 位對手・資料涵蓋 2026 年、本季、生涯・對戰資料到 2027\/10\/6/);
  await page.unmount();
});

test("切到只查過去球季：等待中與回應後都沒有日期，回應後有對手數與涵蓋", async () => {
  const page = await mount(<Host start={{ kind: "C", fromYear: 2025, toYear: 2026 }} />);
  assert.match(page.text(), LATEST_C);
  hold = isRange;
  await page.select("range");
  assert.match(page.text(), /2025–2026 年・/);
  for (const shown of [page.text(), frames.at(-1)!]) assert.doesNotMatch(shown, LIST_FACTS);
  await release(isRange);
  assert.match(page.text(), /3 位對手・資料涵蓋 2026 年/);
  assert.doesNotMatch(page.text(), /資料到/);
  await page.unmount();
});

test("連換兩次、較早的回應最後才到：維持最後一次查詢的資料", async () => {
  const page = await mount(<Host start={{ kind: "C" }} />);
  hold = isKind("A");
  await page.select("A");
  await page.select("E");
  assert.match(page.text(), /9 位對手.*對戰資料到 2027\/10\/12/);
  await release(isKind("A"));
  assert.match(page.text(), /9 位對手.*對戰資料到 2027\/10\/12/);
  assert.doesNotMatch(page.text(), /2027\/10\/6|2027\/10\/21/);
  await page.unmount();
});

test("換賽別後請求失敗：只有失敗訊息；換回去又恢復", async () => {
  const page = await mount(<Host start={{ kind: "C" }} />);
  broken = isKind("A");
  await page.select("A");
  assert.match(page.text(), /對戰資料載入失敗，請重試。/);
  assert.doesNotMatch(page.text(), LIST_FACTS);
  await page.select("C");
  assert.match(page.text(), LATEST_C);
  assert.doesNotMatch(frames.at(-1)!, /載入失敗/, "失敗訊息也不能留到下一個查詢");
  await page.unmount();
});

test("單組卡換資料範圍：新的回應到之前不顯示上一份的各賽別日期", async () => {
  const page = await mount(<Host start={{ opp: "2", fromYear: 2025, toYear: 2026 }} />);
  assert.match(page.text(), /到 2027\/10\/6.*到 2027\/10\/21/);
  hold = isRange;
  await page.select("range");
  for (const shown of [page.text(), frames.at(-1)!]) assert.doesNotMatch(shown, /到 2027/);
  await release(isRange);
  assert.match(page.text(), /投手/);
  assert.doesNotMatch(page.text(), /到 2027/);
  await page.unmount();
});
