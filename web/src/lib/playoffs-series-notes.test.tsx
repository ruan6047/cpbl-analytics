import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import type { ReactElement } from "react";
import { renderToStaticMarkup as render } from "react-dom/server";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";

import { SeriesSection } from "@/components/playoffs/series-section";
import { dots, plain, visibleMarkup } from "../../test/markup.ts";
import { SERIES_COPY } from "./playoffs-series-view.ts";
import type { PlayoffsOverview } from "./playoffs-types.ts";

// #498：比分可能落後時，原因在系列比分標題旁的圖標；畫面只留短狀態，比分已齊時沒有圖標。

const REAL = JSON.parse(readFileSync(new URL("./__fixtures__/playoffs-overview_2026-10-15.json", import.meta.url), "utf8")) as PlayoffsOverview;
const router = { back() {}, forward() {}, refresh() {}, push() {}, replace() {}, prefetch() {} };
const html = (node: ReactElement) => render(<AppRouterContext.Provider value={router as never}>{node}</AppRouterContext.Provider>);

test("系列比分：只有更新中或完整度不明才出現驚嘆號", () => {
  const want = {
    covered: { reason: null, short: null },
    pending_update: { reason: "最新比賽結果還在更新，比分可能慢一點。", short: SERIES_COPY.pendingUpdate },
    unknown: { reason: "無法確認資料是否完整，比分以本站目前收到的為準。", short: SERIES_COPY.coverageUnknown },
  } as const;
  for (const [coverage, { reason, short }] of Object.entries(want)) {
    const out = html(<SeriesSection overview={{ ...structuredClone(REAL), coverage: coverage as PlayoffsOverview["coverage"] }} />);
    const score = dots(out).filter((d) => d.label.startsWith("系列比分說明"));
    assert.deepEqual(score, reason ? [{ kind: "limited", label: "系列比分說明，數據有限", text: reason }] : [], coverage);
    const seen = plain(visibleMarkup(out));
    if (short) assert.ok(seen.includes(short));
    if (reason) assert.ok(!seen.includes(reason));
  }
});
