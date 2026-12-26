// #472：教練頁的顯示條件。API 有 has_page 就照它；舊 API 沒有這一欄時，沿用原本四項來源任一有資料的判斷。
import assert from "node:assert/strict";
import test from "node:test";

import { coachPageAvailable } from "./coach-page.ts";

const none = { roles: [], manager_eras: [], staff_championships: null, farm_championships: null };

test("新 API：照 has_page", () => {
  assert.equal(coachPageAvailable({ ...none, has_page: true }), true);
  assert.equal(coachPageAvailable({ ...none, roles: [{}], has_page: false }), false);
});

test("舊 API 沒有 has_page：四項都空就不顯示，任一有資料才顯示", () => {
  assert.equal(coachPageAvailable(none), false);
  assert.equal(coachPageAvailable({ roles: [], manager_eras: [] }), false);
  assert.equal(coachPageAvailable({ ...none, staff_championships: { items: [] }, farm_championships: { items: [] } }), false);
  assert.equal(coachPageAvailable({ ...none, roles: [{}] }), true);
  assert.equal(coachPageAvailable({ ...none, manager_eras: [{}] }), true);
  assert.equal(coachPageAvailable({ ...none, staff_championships: { items: [{}] } }), true);
  assert.equal(coachPageAvailable({ ...none, farm_championships: { items: [{}] } }), true);
});
