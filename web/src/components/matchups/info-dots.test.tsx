import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { dots, plain, visibleMarkup } from "../../../test/markup.ts";
import type { PairDetail } from "./api.ts";
import { FIXTURE_LOW_COVERAGE, FIXTURE_OK_BATTING } from "./insight-fixtures.ts";
import InsightSection from "./insight-section.tsx";
import PairCard from "./pair-card.tsx";

// #498：對戰頁的說明收進標題旁圖標；沒有結論時用一句話說原因。

const insight = (data: typeof FIXTURE_OK_BATTING, compact = false) =>
  renderToStaticMarkup(<InsightSection data={data} role="batting" teamFilterName={null} onPickOpponent={() => {}} compact={compact} />);

test("對戰洞察：一區一顆圖標，後端說明句與 API 註記不再出現在畫面", () => {
  for (const compact of [false, true]) {
    for (const data of [FIXTURE_OK_BATTING, FIXTURE_LOW_COVERAGE]) {
      const html = insight(data, compact);
      assert.equal(dots(html).length, 1);
      assert.match(dots(html)[0].label, /^對戰洞察說明/);
      assert.doesNotMatch(html, /經驗貝氏收縮後的 wOBA 差），不代表|API 註記/);
    }
  }
  assert.match(plain(visibleMarkup(insight(FIXTURE_LOW_COVERAGE))), /對戰資料涵蓋率不足。.*門檻 60%/);
});

test("對戰洞察收合時，圖標不放在可展開的標題列裡（按鈕不巢狀）", () => {
  const summary = /<summary[\s\S]*?<\/summary>/.exec(insight(FIXTURE_LOW_COVERAGE, true))![0];
  assert.doesNotMatch(summary, /<button/);
  assert.match(summary, /對戰資料涵蓋率不足——點開看原因/);
});

const pair = (coverage: PairDetail["coverage"]) => plain(visibleMarkup(renderToStaticMarkup(
  <PairCard data={{ hitter: "1", pitcher: "2", items: [], coverage } as unknown as PairDetail} role="batting" scopeLabel="本季" />)));

test("單組空態：別的範圍有資料時不說兩人沒有交手過", () => {
  assert.match(pair({ career: false, annual_years: [] }), /查無這組對決的資料。兩人可能沒有交手過。/);
  const other = pair({ career: true, annual_years: [2024] });
  assert.match(other, /有資料的範圍：生涯、2024 年。/);
  assert.doesNotMatch(other, /沒有交手過/);
});
