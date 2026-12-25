import assert from "node:assert/strict";
import { test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import { dots, plain, visibleMarkup } from "../../test/markup.ts";
import Leaderboard from "./leaderboard.tsx";

// #498：「沒到門檻不列名次」收進標題旁圖標，只在依率值排序時出現。數字是示意。
const rows = [{ player_id: "1", name: "甲", pa: 400, ops: 0.9, hr: 10 }, { player_id: "2", name: "乙", pa: 5, ops: 1.5, hr: 1 }];
const board = (defaultSort: string, qualKey = "pa") => renderToStaticMarkup(
  <Leaderboard title={{ id: "t", text: "完整排名" }} rows={rows} defaultSort={defaultSort} qualKey={qualKey} qualMin={360}
    cols={[{ key: "name", label: "球員" }, { key: "ops", label: "OPS", fmt: "f3", rate: true }, { key: "hr", label: "HR", fmt: "int" }] as Parameters<typeof Leaderboard>[0]["cols"]} />);

test("依率值排序：標題旁說明沒到門檻的不列名次；依計數排序不出現", () => {
  assert.deepEqual(dots(board("ops")), [{ kind: "info", label: "完整排名說明", text: "沒到規定打席的排在後面，不列名次。" }]);
  assert.match(plain(visibleMarkup(board("ops"))), /^完整排名 共 2 人/);
  assert.equal(dots(board("ops", "ip"))[0].text, "沒到規定局數的排在後面，不列名次。");
  assert.deepEqual(dots(board("hr")), []);
});
