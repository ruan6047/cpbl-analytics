import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { dots, plain, visibleMarkup } from "../../test/markup.ts";
import {
  CoachFarmChampionshipsSection,
  FarmChampionshipTag,
  FarmChampionshipsTable,
  type FarmChampionshipsResponse,
} from "./farm-championships.tsx";

// #471：值取自 src/cpbl/resources/farm_championships.json 的 2007、2011、2020 三列
// （2007 總教練待確認、2011 含和局、2020 冠軍隊碼為一軍碼 AAA011）。
const TW = "https://twbsball.dils.tku.edu.tw/wiki/index.php/中華職棒大聯盟二軍總冠軍賽";
const row = (o: Partial<FarmChampionshipsResponse["seasons"][number]>): FarmChampionshipsResponse["seasons"][number] => ({
  year: 2011, origin: "resource",
  champion_team_code: "AJK022", champion_team_name: "Lamigo二軍",
  runner_up_team_code: "AEG022", runner_up_team_name: "興農二軍",
  wins: 4, losses: 2, ties: 1, games: 7, final_game_sno: 7, final_game_date: "2011-10-07",
  source_url: "https://www.cpbl.com.tw/box?year=2011&KindCode=F&gameSno=7",
  source_check: { status: "pending" }, format_official: false, name_sources: [],
  manager: { name: "郭建霖", status: "listed", source_urls: [TW] },
  members: { status: "pending", count: null },
  ...o,
});

const DATA: FarmChampionshipsResponse = {
  through_year: 2026, note: "冠軍、對手與比數取自官網", format_note: "賽制未經官方核對", undecided_years: [],
  seasons: [
    row({ year: 2020, champion_team_code: "AAA011", champion_team_name: "味全龍", runner_up_team_code: "ACN022",
      runner_up_team_name: "中信兄弟二軍", wins: 3, losses: 1, ties: 0, games: 4, final_game_sno: 4,
      source_url: "https://www.cpbl.com.tw/box?year=2020&KindCode=F&gameSno=4",
      manager: { name: "葉君璋", status: "listed", source_urls: [TW] }, members: { status: "listed", count: 31 } }),
    row({}),
    row({ year: 2007, champion_team_code: "ZZZ001", champion_team_name: "代訓藍隊", runner_up_team_code: "AJK022",
      runner_up_team_name: "La New二軍", wins: 4, losses: 1, ties: 0, games: 5, final_game_sno: 5,
      source_url: "https://www.cpbl.com.tw/box?year=2007&KindCode=F&gameSno=5",
      manager: { name: null, status: "pending", source_urls: [TW] } }),
  ],
};

function text(node: ReactElement): string {
  return renderToStaticMarkup(node).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

test("records table lists champion, runner-up, series score with ties, manager or 待確認", () => {
  const html = renderToStaticMarkup(<FarmChampionshipsTable heading={<h2>二軍歷年總冠軍</h2>} data={DATA} />);
  const t = text(<FarmChampionshipsTable heading={null} data={DATA} />);
  assert.match(t, /2011 .*Lamigo二軍.*興農二軍.*4–2（1 和）.*郭建霖/);
  assert.match(t, /2007 .*代訓藍隊.*La New二軍.*4–1.*待確認/);
  // 每年都有封王戰 box 來源連結
  for (const s of DATA.seasons) assert.ok(html.includes(`href="${s.source_url.replace(/&/g, "&amp;")}"`), String(s.year));
  // 賽制標示與「二軍冠軍不計入一軍」說明（2020 味全龍是一軍隊碼，避免誤讀）收在標題旁同一顆圖標（#498 裁定）
  assert.doesNotMatch(plain(visibleMarkup(html)), /賽制未經官方核對/);
  assert.match(html, /<h2>二軍歷年總冠軍<\/h2><button[^>]*aria-label="二軍總冠軍說明"/);
  assert.deepEqual(dots(html), [{ kind: "info", label: "二軍總冠軍說明",
    text: "二軍冠軍不計入一軍次數。 賽制未經官方核對，冠軍依實際勝場認定；總教練和隊名來自台灣棒球維基館。" }]);
  // 成員：有名單顯示人數、沒有顯示待確認
  assert.match(t, /31 人/);
});

test("records table keeps the undecided-series line on screen", () => {
  const seen = (undecided_years: number[]) =>
    plain(visibleMarkup(renderToStaticMarkup(<FarmChampionshipsTable heading={null} data={{ ...DATA, undecided_years }} />)));
  assert.match(seen([2026]), /2026 年系列尚未分出勝負。/);
  assert.doesNotMatch(seen([]), /尚未分出勝負/);
});

test("player tag shows farm count separately from 總冠軍", () => {
  assert.equal(text(<FarmChampionshipTag data={{ count: 2, years: [2011, 2015], manager_years: [2011, 2015] }} />),
    "二軍總冠軍 ×2");
  assert.equal(renderToStaticMarkup(<FarmChampionshipTag data={null} />), "");
});

// #471 審核第 1 輪 finding 2：年份不能只放原生 title（觸控無效、鍵盤到不了）。
test("player tag years are reachable by keyboard and touch (Tooltip, not native title)", () => {
  const html = renderToStaticMarkup(
    <FarmChampionshipTag data={{ count: 2, years: [2011, 2015], manager_years: [2015] }} />);
  assert.ok(!/\stitle=/.test(html), "不得用原生 title 承載年份");
  assert.match(html, /tabindex="0"/);            // 可用 Tab 聚焦，聚焦即顯示年份
  assert.ok(!html.includes('aria-label="顯示說明"'), "可及名稱應是標籤文字本身");
  const el = FarmChampionshipTag({ data: { count: 2, years: [2011, 2015], manager_years: [2015] } }) as ReactElement<{ content: string }>;
  assert.equal(el.props.content, "二軍總冠軍年份：2011、2015（總教練身分：2015）（不計入一軍總冠軍次數）");
});

// 審核第 2 輪 finding 2：年份觸發元素本身（.pm-tag 約 22px 高）點擊區要 ≥44px。
// 以觸發元素自己的 ::before 往上下各延伸 11px（22＋11×2＝44），不改共用 .pm-tag 樣式與版面。
test("player tag trigger has a 44px tall hit area without changing shared .pm-tag", () => {
  const html = renderToStaticMarkup(
    <FarmChampionshipTag data={{ count: 2, years: [2011, 2015], manager_years: [] }} />);
  const cls = (html.match(/<span [^>]*class="([^"]*pm-tag[^"]*)"/)?.[1] ?? "").replace(/&#x27;/g, "'");
  for (const c of ["relative", "before:absolute", "before:-inset-y-[11px]", "before:inset-x-0", "before:content-['']"]) {
    assert.ok(cls.split(/\s+/).includes(c), `${c} in ${cls}`);
  }
});

// finding 7：來源連結觸控熱區 ≥44px（UI_UX_SYSTEM §7、§11.4 的 min-h-11）。
test("source links have 44px touch targets", () => {
  const html = renderToStaticMarkup(<FarmChampionshipsTable heading={null} data={DATA} />)
    + renderToStaticMarkup(<CoachFarmChampionshipsSection heading={null} data={{
      count: 1, items: [{ year: 2015, team_code: "AJK022", team_name: "Lamigo二軍", sources: [TW, `${TW}#2`] }] }} />);
  const anchors = html.match(/<a [^>]*>/g) ?? [];
  assert.ok(anchors.length >= 5);
  for (const a of anchors) assert.match(a, /min-h-11/, a);
});

test("coach section lists manager years with sources", () => {
  const t = text(<CoachFarmChampionshipsSection heading={<h2>二軍</h2>} data={{
    count: 2, items: [
      { year: 2015, team_code: "AJK022", team_name: "Lamigo二軍", sources: [TW] },
      { year: 2011, team_code: "AJK022", team_name: "Lamigo二軍", sources: [TW] },
    ] }} />);
  assert.match(t, /二軍總冠軍 ×2/);
  assert.match(t, /二軍總教練身分，不計入一軍總冠軍次數。/);
  assert.match(t, /2015 .*Lamigo二軍.*台灣棒球維基館/);
  assert.equal(renderToStaticMarkup(<CoachFarmChampionshipsSection heading={null} data={null} />), "");
});

test("紀錄室・紀錄集錦：和局中斷只講連勝、連敗，不套到連續完封", () => {
  const src = readFileSync(new URL("../app/records/page.tsx", import.meta.url), "utf8");
  assert.ok(src.includes('content="連勝、連敗、連續完封只算同一季；連勝、連敗遇和局中斷。"'));
});
