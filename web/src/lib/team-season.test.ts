// #490：開幕日 00:00 起本季戰績榜是空的，現役六隊不得被標「已解散」，年份選單也要有本季。
import assert from "node:assert/strict";
import test from "node:test";

import { isActiveTeam, pastStaffYear, teamSeasonYears } from "./team-season.ts";

const SIX = ["AAA011", "ACN011", "ADD011", "AEO011", "AJL011", "AKP011"];

test("本季戰績成功但沒有這隊（開幕日、或只有部分球隊進榜）：現役六隊仍是現役", () => {
  for (const code of SIX) assert.equal(isActiveTeam(code, { inStandings: false, standingsOk: true }), true, code);
});

test("已解散與歷史隊碼維持原判定：戰績成功且不在榜上＝非現役", () => {
  for (const code of ["ABB011", "AJK011", "ACC011", "AEG011", "AAA022"]) {
    assert.equal(isActiveTeam(code, { inStandings: false, standingsOk: true }), false, code);
  }
});

test("戰績取不到時沿用原規則（靜態隊碼表）", () => {
  assert.equal(isActiveTeam("AAA011", { inStandings: false, standingsOk: false }), true);
  assert.equal(isActiveTeam("ABB011", { inStandings: false, standingsOk: false }), false);
});

test("年份選單：現役隊補上還沒有隊史列的本季；空窗年與非現役隊不補", () => {
  const eras = [{ from: 1990, to: 1999 }, { from: 2021, to: 2026 }];
  assert.deepEqual(teamSeasonYears(eras, 2026, 2018, true), [2026, 2025, 2024, 2023, 2022, 2021]);
  assert.deepEqual(teamSeasonYears(eras, 2027, 2018, true), [2027, 2026, 2025, 2024, 2023, 2022, 2021]);
  assert.deepEqual(teamSeasonYears([{ from: 1990, to: 1999 }], 2027, 2018, false), []);
});

test("歷年教練團只在所選年度早於當季時顯示；年度或當季未知、等於當季都不顯示（#472）", () => {
  assert.equal(pastStaffYear(2024, 2026), 2024);
  assert.equal(pastStaffYear(2026, 2026), null);
  assert.equal(pastStaffYear(null, 2026), null);
  assert.equal(pastStaffYear(2024, null), null);
});
