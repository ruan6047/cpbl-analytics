import assert from "node:assert/strict";
import test from "node:test";
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { dots } from "../../test/markup.ts";
import {
  StaffChampionshipTag,
  StaffChampionshipsSection,
  staffChampionshipYears,
  type StaffChampionships,
} from "./staff-championships.tsx";

// #470：值取自資料檔 2023 味全龍列（張泰山 打擊教練、兩來源；王昊 單一來源）。
const DATA: StaffChampionships = {
  through_year: 2025,
  note: "名單不保證完整",
  missing_years: [],
  items: [
    {
      year: 2023, team_code: "AAA011", team_name: "味全龍", level: "一軍", title: "打擊教練",
      single_source: false, note: null,
      sources: [
        { site: "twbsball", label: "台灣棒球維基館", url: "https://twbsball.dils.tku.edu.tw/wiki/index.php/x" },
        { site: "zhwiki", label: "中文維基百科", url: "https://zh.wikipedia.org/wiki/y" },
      ],
    },
  ],
};

function text(node: ReactElement): string {
  return renderToStaticMarkup(node).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

test("tag counts distinct years and stays separate from 總冠軍", () => {
  assert.equal(text(<StaffChampionshipTag data={DATA} />), "教練團冠軍 ×1");
  const two = { ...DATA, items: [...DATA.items, { ...DATA.items[0], level: "二軍" }] };
  assert.deepEqual(staffChampionshipYears(two), [2023]);
  assert.equal(renderToStaticMarkup(<StaffChampionshipTag data={null} />), "");
});

// 說明收進標題旁的圖標（#498）：平常是資訊圖標，有年份缺名單才換成驚嘆號。
const sectionDots = (d: StaffChampionships) =>
  dots(renderToStaticMarkup(<StaffChampionshipsSection data={d} heading={<h2>教練團奪冠</h2>} />));

test("section shows row, level, title, sources and through-year note", () => {
  const t = text(<StaffChampionshipsSection data={DATA} heading={<h2>教練團奪冠</h2>} />);
  assert.match(t, /教練團奪冠/);
  assert.match(t, /2023 味全龍 一軍 打擊教練 台灣棒球維基館 中文維基百科/);
  assert.doesNotMatch(t, /單一來源/);
  assert.deepEqual(sectionDots(DATA), [{ kind: "info", label: "教練團奪冠說明",
    text: "教練團身分，不計入總冠軍次數。 資料到 2025 年，名單可能不完整。" }]);
});

test("single source flagged and missing years listed", () => {
  const d: StaffChampionships = {
    ...DATA,
    missing_years: [1994],
    items: [{ ...DATA.items[0], title: null, single_source: true, sources: [DATA.items[0].sources[0]] }],
  };
  const t = text(<StaffChampionshipsSection data={d} heading={<h2>h</h2>} />);
  assert.match(t, /單一來源/);
  assert.match(t, /一軍 — 台灣棒球維基館/);
  assert.deepEqual(sectionDots(d), [{ kind: "limited", label: "教練團奪冠說明，數據有限",
    text: "1994 年找不到教練團名單。 教練團身分，不計入總冠軍次數。 資料到 2025 年，名單可能不完整。" }]);
});

test("year column is sticky on wide-table scroll (UI_UX_SYSTEM §1-6, §7)", () => {
  const html = renderToStaticMarkup(<StaffChampionshipsSection data={DATA} heading="h" />);
  // 表頭與每列首欄（年度）都要套 sticky-col，行動端橫捲時鎖住
  assert.match(html, /<th[^>]*class="[^"]*sticky-col[^"]*"[^>]*>年度<\/th>/);
  assert.match(html, /<td[^>]*class="[^"]*sticky-col[^"]*"[^>]*>2023<\/td>/);
});

test("renders nothing without items", () => {
  assert.equal(renderToStaticMarkup(<StaffChampionshipsSection data={{ ...DATA, items: [] }} heading="h" />), "");
});
