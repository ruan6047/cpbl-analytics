// #490：本季由 API 的 current_season 決定，不再用「清單第一筆」或主機年份推。
import assert from "node:assert/strict";
import test from "node:test";

import { seasonScope } from "./season-scope.ts";

const ok = <T,>(data: T) => ({ ok: true as const, data });

test("開幕前：本季是 current_season，不受主機年份影響", () => {
  const s = seasonScope(ok({ years: [2026, 2025], current_season: 2026 }), undefined);
  assert.deepEqual([s.years, s.currentYear, s.selectedYear, s.isCurrentYear], [[2026, 2025], 2026, 2026, true]);
});

test("開幕日：清單還沒有 2027 完賽年，本季仍是 2027 且選單補上這一年", () => {
  const s = seasonScope(ok({ years: [2026, 2025], current_season: 2027 }), undefined);
  assert.deepEqual([s.years, s.currentYear, s.isCurrentYear], [[2027, 2026, 2025], 2027, true]);
  const past = seasonScope(ok({ years: [2026, 2025], current_season: 2027 }), "2026");
  assert.deepEqual([past.selectedYear, past.isCurrentYear], [2026, false]);
});

test("二軍先開打：清單第一筆是 2027，本季仍是 2026", () => {
  const s = seasonScope(ok({ years: [2027, 2026], current_season: 2026 }), undefined);
  assert.deepEqual([s.years, s.currentYear, s.selectedYear], [[2027, 2026], 2026, 2026]);
});

test("舊版 API 沒有 current_season：退回清單第一筆", () => {
  const s = seasonScope(ok({ years: [2026, 2025] }), undefined);
  assert.deepEqual([s.years, s.currentYear], [[2026, 2025], 2026]);
});

test("清單取不到：本季未知，未指定年份時省略 season", () => {
  const s = seasonScope({ ok: false, failure: "network", status: 0 }, undefined);
  assert.deepEqual([s.currentYear, s.selectedYear, s.isCurrentYear, s.yearsFailed], [null, null, true, true]);
});

test("空清單又沒有本季：本季未知，不拿主機年份冒充", () => {
  const s = seasonScope(ok({ years: [] }), undefined);
  assert.deepEqual([s.currentYear, s.selectedYear, s.yearsFailed], [null, null, false]);
});
