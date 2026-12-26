import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import type { TeamStaffResponse } from "@/lib/api";
import { dots, plain, visibleMarkup } from "../../../../test/markup.ts";
import { TeamStaffSection } from "./staff-section.tsx";

const person = (name: string, roles: [string | null, string | null, string | null][], more: object = {}) => ({
  name, player_id: null, coach_page: false, needs_review: false,
  roles: roles.map(([title, level, period]) => ({ title, level, period })), ...more,
});
const render = (items: TeamStaffResponse["items"]) => renderToStaticMarkup(
  <TeamStaffSection year={2024} data={{ code: "ACN011", season: 2024, as_of: "2026-07-14", items }} />);

test("歷年教練團：職稱與任期照原文；全是二軍職務才放二軍組；人工名單補層級並寫明任期未註明", () => {
  const html = render([
    person("示意甲", [["總教練", null, "2024年～"]], { player_id: "0000000001" }),
    person("示意乙", [["二軍投手教練", "二軍", "2024年01月～06月"], ["投手教練", null, "2024年07月～12月"]], { coach_page: true }),
    person("示意丙", [["二軍總教練", "二軍", "2024年"]]),
    person("示意丁", [[null, "二軍", null]]),
    person("示意戊", [["投手教練", "一軍", null]]),
  ]);
  const seen = plain(visibleMarkup(html));
  assert.match(seen, /一軍與未註明層級（3） 示意甲 總教練 2024年～ 示意乙 二軍投手教練 2024年01月～06月 投手教練 2024年07月～12月 示意戊 一軍・投手教練 任期未註明/);
  assert.match(seen, /二軍（2） 示意丙 二軍總教練 2024年 示意丁 二軍・職稱未註明 任期未註明/);
  assert.match(seen, /維基資料・到 2026-07・可能不全/);
  assert.equal(dots(html)[0]?.kind, "limited");
  assert.match(dots(html)[0]?.text ?? "", /台灣棒球維基館.*可能漏人/);
});

test("歷年教練團：有球員頁連球員頁、有教練頁連教練頁，都沒有就不連", () => {
  const html = render([
    person("示意甲", [["教練", null, "2024年"]], { player_id: "0000000001" }),
    person("示意乙", [["教練", null, "2024年"]], { coach_page: true }),
    person("示意丙", [["教練", null, "2024年"]]),
  ]);
  assert.deepEqual([...html.matchAll(/href="([^"]+)"/g)].map((m) => m[1]),
    ["/players/0000000001", `/people/coach/${encodeURIComponent("示意乙")}`]);
});

test("歷年教練團：同名的兩個人各自一張卡、各連自己的球員頁", () => {
  const html = render([
    person("示意甲", [["打擊教練", null, "2024年"]], { player_id: "0000000001" }),
    person("示意甲", [["投手教練", null, "2024年"]], { player_id: "0000000002" }),
  ]);
  assert.deepEqual([...html.matchAll(/href="([^"]+)"/g)].map((m) => m[1]), ["/players/0000000001", "/players/0000000002"]);
});

test("歷年教練團：沒有資料與讀取失敗是兩種文字", () => {
  assert.match(plain(render([])), /沒有 2024 年的教練團資料。/);
  assert.match(renderToStaticMarkup(<TeamStaffSection year={2024} data={null} />), /data-source-unavailable="教練團"/);
});
