// #532 前端自己相除的數字：剛好 5 一律進位。
import assert from "node:assert/strict";
import test from "node:test";
import { fixed } from "./format.ts";

test("剛好 5 一律進位，不受二進位近似值影響", () => {
  assert.equal(fixed((21 * 9) / 40, 2), "4.73"); // toFixed 得 4.72
  assert.equal(fixed(0.2345, 3), "0.235");       // toFixed 得 0.234
  assert.equal(fixed(5 / 16, 3), "0.313");
  assert.equal(fixed(1.005, 2), "1.01");
});

test("其他值、補零、進位到整數、負數", () => {
  assert.equal(fixed(4.7249, 2), "4.72");
  assert.equal(fixed(0, 3), "0.000");
  assert.equal(fixed(0.9995, 3), "1.000");
  assert.equal(fixed(12.5, 0), "13");
  assert.equal(fixed(-0.125, 2), "-0.13");
  assert.equal(fixed(-0.001, 2), "0.00");
});

test("防禦率與打擊率的所有組合都和整數算法相同", () => {
  for (let outs = 1; outs < 200; outs++) {
    for (let er = 0; er < 40; er++) {
      const want = Math.floor((2 * 27 * er * 100 + outs) / (2 * outs));
      assert.equal(fixed((er * 9) / (outs / 3), 2), `${Math.floor(want / 100)}.${String(want % 100).padStart(2, "0")}`);
    }
  }
  for (let ab = 1; ab < 200; ab++) {
    for (let h = 0; h <= ab; h++) {
      const want = Math.floor((2 * h * 1000 + ab) / (2 * ab));
      assert.equal(fixed(h / ab, 3), `${Math.floor(want / 1000)}.${String(want % 1000).padStart(3, "0")}`);
    }
  }
});
