// #490：「本季不寫進網址」要看 API 的本季，不能看清單第一筆（二軍先開打時第一筆是 2027）。
import assert from "node:assert/strict";
import test from "node:test";

import { yearParam } from "./year-select";

test("本季不寫進網址；其他年份都寫，包括比本季新的年份", () => {
  assert.equal(yearParam(2026, 2026), null);
  assert.equal(yearParam(2027, 2026), "2027");
  assert.equal(yearParam(2026, 2027), "2026");
});

test("年度未知（0）不寫；本季未知時保留所選年份", () => {
  assert.equal(yearParam(0, 2026), null);
  assert.equal(yearParam(2025, null), "2025");
});
