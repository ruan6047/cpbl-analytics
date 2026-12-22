import assert from "node:assert/strict";
import { test } from "node:test";
import { managerPostseasonText, managerRecordText, managerSourceText } from "./manager-record.ts";

test("沒帶過比賽的新帥顯示「尚未出賽」，不顯示 0-0-0", () => {
  assert.equal(managerRecordText({ w: 0, t: 0, l: 0, notYetPlayed: true }), "尚未出賽");
  assert.equal(managerRecordText({ w: 57, t: 2, l: 61, notYetPlayed: false }), "57-2-61");
  // 沒有可用的戰績（維基彙總拆不出 2025 以前）⇒「—」，⛔ 不顯示 0-0-0。
  assert.equal(managerRecordText({ w: null, t: null, l: null }), "—");
});

test("季後賽：沒資料是「—」，0 次是 0", () => {
  assert.equal(managerPostseasonText(null), "—");
  assert.equal(managerPostseasonText(undefined), "—");
  assert.equal(managerPostseasonText(0), "0");
  assert.equal(managerPostseasonText(3), "3");
});

test("來源說明分得出維基、本站與兩者相接", () => {
  assert.equal(managerSourceText("db"), "本站逐場一軍資料計算");
  assert.equal(managerSourceText("wiki"), "維基百科數據");
  assert.match(managerSourceText("mixed"), /2025 年以前.*2026 年起/);
});
