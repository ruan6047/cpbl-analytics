// #478 單組對戰卡：來源說明與比例欄空白時的呈現。數字與代號都是假值。
import assert from "node:assert/strict";
import test from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { dots, plain, visibleMarkup } from "../../../test/markup.ts";
import type { PairRow, Scope } from "./api.ts";
import PairCard from "./pair-card.tsx";

const RATIO_LABELS = /好球率|揮棒率|揮空率|滾地／平飛／飛球比例/;

const render = (row: Partial<PairRow>, scope: Scope = "season") =>
  renderToStaticMarkup(
    <PairCard
      data={{
        hitter: "0000000001",
        pitcher: "0000000011",
        kind_code: null,
        scope,
        from_year: 2027,
        to_year: 2027,
        coverage: { career: true, annual_years: [2026, 2027] },
        items: [
          {
            kind_code: "A", hitter_name: "打者甲", pitcher_name: "投手乙", plate_appearances: 12, at_bats: 10, hits: 3,
            singles: 3, doubles: 0, triples: 0, total_bases: 3, rbi: 1, bb: 2, ibb: 0, hbp: 0, sac_hit: 0, sac_fly: 0, so: 2,
            home_runs: 0, ground_out: 4, fly_out: 2, avg: 0.3, obp: 0.417, slg: 0.3, ops: 0.717, goao: 2, strike_pct: null,
            swing_pct: null, first_pitch_swing_pct: null, whiff_pct: null, gb_pct: null, ld_pct: null, fb_pct: null, ...row,
          } as PairRow,
        ],
      }}
      role="batting"
      scopeLabel="本季"
      kind="A"
    />,
  );

test("比例欄整列空白：整塊不顯示，也不顯示成 0% 或破折號", () => {
  const card = render({});
  assert.doesNotMatch(card, RATIO_LABELS);
  assert.doesNotMatch(card, /%|—/);
  assert.match(card, /進階計數/);
  assert.match(card, /滾飛比<\/span><span[^>]*>2\.00/, "計數與滾飛比照常顯示");
});

test("比例欄有值：照常顯示，個別空格用破折號；真的 0 不當成空白", () => {
  const card = render({ strike_pct: 61.54, whiff_pct: 0 });
  assert.match(card, RATIO_LABELS);
  assert.match(card, /61\.5%/);
  assert.match(card, /揮空率<\/span><span[^>]*>0\.0%/);
  assert.match(card, /首球揮棒率<\/span><span[^>]*>—/);
  assert.match(card, /進階（計數與比例）/);
});

test("比例欄只有平飛、飛球有值：整塊照常顯示，有值的不變成破折號", () => {
  const card = render({ ld_pct: 20, fb_pct: 40 });
  assert.match(card, /滾地／平飛／飛球比例<\/span><span[^>]*>—／20\.0%／40\.0%/);
  assert.match(card, /好球率<\/span><span[^>]*>—/);
  assert.match(render({ ld_pct: 20 }), /—／20\.0%／—/);
  assert.match(render({ fb_pct: 40 }), /—／—／40\.0%/);
});

test("賽別小標旁寫資料到哪一天；沒有值就什麼都不寫", () => {
  assert.match(plain(render({ data_through: "2027-04-12" })), /例行賽\s*到 2027\/4\/12/);
  for (const none of [null, undefined]) assert.doesNotMatch(plain(render({ data_through: none })), /到 |資料到|undefined|null/);
});

test("來源說明在圖標裡，跟著查詢範圍換；畫面上沒有長句", () => {
  const career = render({}, "career");
  assert.equal(dots(career).length, 1);
  assert.match(plain(career), /生涯以官方紀錄為主；官方未列的配對從 2018 年起算，可能不含更早的交手。/);
  assert.match(plain(render({})), /單季由逐打席計算。/);
  assert.doesNotMatch(plain(render({})), /2018/);
  assert.doesNotMatch(plain(visibleMarkup(career)), /官方紀錄為主/);
});
