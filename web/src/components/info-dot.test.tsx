import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { dots, plain, visibleMarkup } from "../../test/markup.ts";
import { isKeyboardActivation } from "./tooltip.tsx";
import { InfoDot, dotNotes } from "./ui.tsx";

// #498：全站說明圖標。資訊＝圓圈 i；數據有限＝實心方塊驚嘆號。形狀與可及名稱都不同，不只靠顏色。

const html = (el: Parameters<typeof renderToStaticMarkup>[0]) => renderToStaticMarkup(el);

test("兩種圖標：圖形不同，可及名稱不同；limited 會讀出「數據有限」", () => {
  const info = html(<InfoDot label="勝率變化說明" content="說明" />);
  const limited = html(<InfoDot kind="limited" label="勝率變化說明" content="說明" />);
  assert.match(info, /data-kind="info"/);
  assert.match(info, /aria-label="勝率變化說明"/);
  assert.match(info, /<circle/);
  assert.doesNotMatch(info, /<rect/);
  assert.match(limited, /data-kind="limited"/);
  assert.match(limited, /aria-label="勝率變化說明，數據有限"/);
  assert.match(limited, /<rect/);
  for (const out of [info, limited]) assert.match(out, /<svg[^>]*aria-hidden="true"/);
});

// 伺服器元件把按鈕傳給 Tooltip 時，RSC 可能送出延遲載入的物件，`Children.only` 會讓整頁 500。
// 這裡只跑 SSR、重現不了，所以守住「圖標本身是用戶端元件」這個前提。
test("圖標是用戶端元件，伺服器元件的頁面才能安全使用", () => {
  assert.match(readFileSync(new URL("./info-dot.tsx", import.meta.url), "utf8"), /^"use client";/);
});

test("提示內容常駐供螢幕閱讀器描述：按鈕的 aria-describedby 指到同一段文字，平常畫面看不到", () => {
  const out = html(<InfoDot kind="limited" label="範圍說明" content={["第一句。", "第二句。"]} />);
  const id = out.match(/<button[^>]*aria-describedby="([^"]+)"/)?.[1];
  assert.ok(id, "按鈕要有 aria-describedby");
  assert.ok(out.includes(`<span hidden="" id="${id}">`));
  assert.deepEqual(dots(out), [{ kind: "limited", label: "範圍說明，數據有限", text: "第一句。 第二句。" }]);
  assert.equal(plain(visibleMarkup(out)), "");
});

test("點擊範圍：預設在觸控裝置擴到 44px；dense 維持 24px", () => {
  assert.match(html(<InfoDot label="a" content="b" />), /before:-inset-1\b.*pointer-coarse:before:-inset-3\.5/);
  const dense = html(<InfoDot dense label="a" content="b" />);
  assert.match(dense, /before:-inset-1\b/);
  assert.doesNotMatch(dense, /pointer-coarse/);
});

test("多則說明：空的略過；全部都空就不出現圖標", () => {
  assert.equal(html(<InfoDot label="a" content={[null, false, undefined, ""]} />), "");
  assert.match(html(<InfoDot label="a" content={[null, "只有這句。"]} />), /只有這句。/);
});

test("dotNotes：有限制時換成驚嘆號且原因排第一行；沒有限制就是一般說明", () => {
  assert.deepEqual(dotNotes(["平常說明。"], [null, "只有 32 球。"]), { kind: "limited", content: ["只有 32 球。", "平常說明。"] });
  assert.deepEqual(dotNotes(["平常說明。"], [null, false]), { kind: "info", content: ["平常說明。"] });
  assert.deepEqual(dotNotes([], [null]), { kind: "info", content: [] });
});

test("鍵盤 Enter／Space 觸發的 click 能重新打開提示；滑鼠與觸控不算", () => {
  assert.equal(isKeyboardActivation(null, 0), true);
  assert.equal(isKeyboardActivation(null, 1), false);
  assert.equal(isKeyboardActivation("mouse", 1), false);
  assert.equal(isKeyboardActivation("touch", 0), false); // iOS 觸控序列照 #300／#305 的判斷走
});
