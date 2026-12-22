import assert from "node:assert/strict";
import { test } from "node:test";
import { managerGamesText, managerPostseasonText, managerRecordText, managerSourceText } from "./manager-record.ts";

test("沒帶過比賽的新帥顯示「尚未出賽」，不顯示 0-0-0", () => {
  assert.equal(managerRecordText({ w: 0, t: 0, l: 0, notYetPlayed: true }), "尚未出賽");
  assert.equal(managerRecordText({ w: 57, t: 2, l: 61, notYetPlayed: false }), "57-2-61");
});

test("無法確認的戰績：顯示「—」並註明，不出現 null 或 0-0-0", () => {
  const unknown = "—（戰績無法確認）";
  assert.equal(managerRecordText({ w: null, t: null, l: null, unverified: true }), unknown);
  assert.equal(managerRecordText({ w: null, t: null, l: null }), unknown);
  assert.equal(managerRecordText({ w: 12, t: null, l: 24 }), unknown);
  assert.equal(managerGamesText(null), "—");
  assert.equal(managerGamesText(undefined), "—");
  assert.equal(managerGamesText(0), "0");
  assert.equal(managerGamesText(203), "203");
});

test("「尚未出賽」優先於「無法確認」", () => {
  assert.equal(managerRecordText({ w: null, t: null, l: null, notYetPlayed: true, unverified: true }), "尚未出賽");
});

test("季後賽：沒資料是「—」，0 次是 0", () => {
  assert.equal(managerPostseasonText(null), "—");
  assert.equal(managerPostseasonText(undefined), "—");
  assert.equal(managerPostseasonText(0), "0");
  assert.equal(managerPostseasonText(3), "3");
});

test("來源說明分得出維基、人工校正、本站與兩者相接", () => {
  assert.match(managerSourceText("corrected"), /台灣棒球維基館.*非官方/);
  assert.equal(managerSourceText("db"), "本站逐場一軍資料計算");
  assert.equal(managerSourceText("wiki"), "維基百科數據");
  assert.match(managerSourceText("mixed"), /2025 年以前.*2026 年起.*合計/);
});
