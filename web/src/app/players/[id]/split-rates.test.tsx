// #532：畫面上的率值由計數一次捨入。API 的率值已捨入到四位，再縮成三位會多進一次。
import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import OpponentsTable from "@/components/matchups/opponents-table.tsx";
import PairCard from "@/components/matchups/pair-card.tsx";
import { plain } from "../../../../test/markup.ts";
import { FieldingSection } from "./fielding.tsx";
import { SplitsTable, VsTeamTable } from "./parts.tsx";

// 陳琥對劉基鴻（生涯）：17 打數 3 安打＝.17647，不是剛好 .1765
const counts = { plate_appearances: 17, at_bats: 17, hits: 3, bb: 0, hbp: 0, sac_fly: 0, total_bases: 3 };
const row = { ...counts, avg: 0.1765, obp: 0.1765, slg: 0.1765, ops: 0.353, goao: null, home_runs: 0, so: 5 };
const cells = (html: string) => [...html.matchAll(/<td[^>]*>(.*?)<\/td>/gs)].map((m) => plain(m[1]));

test("對戰清單與單組對戰卡", () => {
  const list = renderToStaticMarkup(<OpponentsTable rows={[{ ...row, opp_id: "1", opp_name: "甲" }] as never}
    role="pitching" sort="avg" order="desc" onSort={() => {}} onPick={() => {}} />);
  assert.deepEqual(cells(list).slice(1, 4), ["17", ".176", ".353"]);
  const card = plain(renderToStaticMarkup(<PairCard role="pitching" scopeLabel="生涯" data={{
    hitter: "1", pitcher: "2", items: [{ ...row, kind_code: "A" }], coverage: { career: true, annual_years: [] },
  } as never} />));
  assert.match(card, /被打 AVG \.176 被 OPS \.353 被上壘率 \.176 被長打率 \.176/);
});

test("球員分項與對各隊的 OPS；剛好 5 仍進位，沒有打數時照資料表的寫法", () => {
  const ops = (r: object) => {
    const split = cells(renderToStaticMarkup(<SplitsTable role="batting" rows={[{ item_name: "主場", ...r }]} />)).at(-1);
    const team = cells(renderToStaticMarkup(<VsTeamTable role="batting" items={[{ fight_team_name: "對手", ...r }]} />)).at(-1);
    assert.equal(split, team);
    return split;
  };
  const line = (ab: number, h: number, bb: number, tb: number, api: number | null) => ({ at_bats: ab, hits: h, bb, hbp: 0, sac_fly: 0, total_bases: tb, avg: null, ops: api });
  assert.equal(ops(line(8, 3, 3, 3, 0.9205)), ".920");    // 6/11＋3/8＝.92045
  assert.equal(ops(line(10, 4, 3, 4, 0.9385)), ".938");   // 7/13＋4/10＝.93846
  assert.equal(ops(line(16, 1, 0, 4, 0.3125)), ".313");   // 1/16＋4/16＝.3125，剛好 5
  assert.equal(ops(line(0, 0, 3, 0, 1)), "1.000");        // 只有四壞：OPS＝上壘率
  assert.equal(ops(line(0, 0, 0, 0, null)), "—");
});

test("守備每 9 局：剛好 5 進位", () => {
  // 三壘守備機會 42 次、400 出局＝2.835；toFixed 得 2.83
  const html = plain(renderToStaticMarkup(<FieldingSection fielding={[{ pos: "三壘手", g: 50, a: 0, dp: 0, tc: 42, fpct: 0.95, outs: 400 }]}
    fieldingCareer={[]} fieldFromYear={2018} league={{}} qualifyOuts={300} seasonKind="A" scope="season" />));
  assert.match(html, /守備機會 \/ 9局 2\.84/);
});
