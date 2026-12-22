import assert from "node:assert/strict";
import { test } from "node:test";
import { managerPostseasonText, managerRecordText } from "./manager-record.ts";

test("沒帶過比賽的新帥顯示「尚未出賽」，不顯示 0-0-0", () => {
  assert.equal(managerRecordText({ w: 0, t: 0, l: 0, notYetPlayed: true }), "尚未出賽");
  assert.equal(managerRecordText({ w: 57, t: 2, l: 61, notYetPlayed: false }), "57-2-61");
  assert.equal(managerRecordText({ w: null, t: null, l: null }), "0-0-0");
});

test("季後賽：沒資料是「—」，0 次是 0", () => {
  assert.equal(managerPostseasonText(null), "—");
  assert.equal(managerPostseasonText(undefined), "—");
  assert.equal(managerPostseasonText(0), "0");
  assert.equal(managerPostseasonText(3), "3");
});
