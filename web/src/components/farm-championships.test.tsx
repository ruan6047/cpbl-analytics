import assert from "node:assert/strict";
import test from "node:test";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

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
  const html = renderToStaticMarkup(<FarmChampionshipsTable data={DATA} />);
  const t = text(<FarmChampionshipsTable data={DATA} />);
  assert.match(t, /2011 .*Lamigo二軍.*興農二軍.*4–2（1 和）.*郭建霖/);
  assert.match(t, /2007 .*代訓藍隊.*La New二軍.*4–1.*待確認/);
  // 每年都有封王戰 box 來源連結
  for (const s of DATA.seasons) assert.ok(html.includes(`href="${s.source_url.replace(/&/g, "&amp;")}"`), String(s.year));
  // 賽制標示與「二軍冠軍不計入一軍」說明（2020 味全龍是一軍隊碼，避免誤讀）
  assert.match(t, /賽制未經官方核對/);
  assert.match(t, /不計入一軍/);
  // 成員：有名單顯示人數、沒有顯示待確認
  assert.match(t, /31 人/);
});

test("player tag shows farm count separately from 總冠軍", () => {
  assert.equal(text(<FarmChampionshipTag data={{ count: 2, years: [2011, 2015], manager_years: [2011, 2015] }} />),
    "二軍總冠軍 ×2");
  assert.equal(renderToStaticMarkup(<FarmChampionshipTag data={null} />), "");
});

test("coach section lists manager years with sources", () => {
  const t = text(<CoachFarmChampionshipsSection heading={<h2>二軍</h2>} data={{
    count: 2, items: [
      { year: 2015, team_code: "AJK022", team_name: "Lamigo二軍", sources: [TW] },
      { year: 2011, team_code: "AJK022", team_name: "Lamigo二軍", sources: [TW] },
    ] }} />);
  assert.match(t, /二軍總冠軍 ×2/);
  assert.match(t, /2015 .*Lamigo二軍.*台灣棒球維基館/);
  assert.equal(renderToStaticMarkup(<CoachFarmChampionshipsSection heading={null} data={null} />), "");
});
