// #498：防止說明文字再散寫到畫面上（規則見 docs/design/UI_UX_SYSTEM.md §3.6）。
//
// 做法：讀每支 `.tsx`，元件裡直屬的文字（含條件式裡的字串）超過 14 個中文字，又不在 `InfoDot`、
// `EmptyState`、`ErrorState`、`Notice` 等本來就放一句話的元件內，就失敗。
// 抓不到：寫在 `lib/*.ts` 常數再引用的句子、後端給的句子。那部分靠規範與審核，⛔ 不要為此加更大的機制。
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import ts from "typescript";

const SRC = fileURLToPath(new URL("..", import.meta.url));
const MAX = 14;
/** 方法頁、懶人包報告本來就是文章；dev／demo 不公開。 */
const SKIP = /\.test\.|testkit|^app\/(dev|demo|methodology)\/|\/report\/|report-team-style/;
const HOLDS_SENTENCE = /^(InfoDot|EmptyState|ErrorState|Notice|Tooltip|StatAbbr|details|button|a|Link|th|label|title|option|table)$/;

/** 既有的合理長句（狀態、空狀態、結論一句話）：檔案 → 允許處數。⛔ 只能減少，新句子請收進 InfoDot。 */
const ALLOWED: Record<string, number> = {
  "app/games/[sno]/box-tabs.tsx": 1,
  "app/games/[sno]/game-live-page.tsx": 2,
  "app/games/[sno]/overview.tsx": 1,
  "app/layout.tsx": 1,
  "app/not-found.tsx": 1,
  "app/opengraph-image.tsx": 1,
  "app/players/[id]/fielding.tsx": 1,
  "app/players/[id]/tracking.tsx": 1,
  "app/standings/page.tsx": 2,
  "app/venues/[venue]/page.tsx": 2,
  "components/ability-card.tsx": 7,
  "components/field-diagram.tsx": 1,
  "components/live-game-lineups.tsx": 1,
  "components/matchups/explorer.tsx": 1,
  "components/playoffs/watch-area.tsx": 1,
  "components/playoffs/watch-load-strip.tsx": 1,
  "components/playoffs/watch-section.tsx": 2,
  "components/postseason-overview.tsx": 3,
  "components/postseason-refresh-hint.tsx": 1,
};

type Hit = { file: string; line: number; text: string };

export function longNotes(file: string, source: string): Hit[] {
  const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const hits: Hit[] = [];
  const literal = (x: ts.Node): string => {
    if (ts.isStringLiteral(x) || ts.isNoSubstitutionTemplateLiteral(x)) return x.text;
    if (ts.isTemplateExpression(x)) return [x.head.text, ...x.templateSpans.map((s) => s.literal.text)].join("");
    if (ts.isConditionalExpression(x)) return literal(x.whenTrue) + literal(x.whenFalse);
    if (ts.isBinaryExpression(x)) return literal(x.left) + literal(x.right);
    return ts.isParenthesizedExpression(x) ? literal(x.expression) : "";
  };
  const visit = (n: ts.Node): void => {
    if (ts.isJsxElement(n) || ts.isJsxFragment(n)) {
      if (ts.isJsxElement(n)) {
        if (HOLDS_SENTENCE.test(n.openingElement.tagName.getText()) || /sr-only/.test(n.openingElement.getText())) return;
      }
      const text = n.children.map((c) => (ts.isJsxText(c) ? c.text : ts.isJsxExpression(c) && c.expression ? literal(c.expression) : "")).join("");
      if ((text.match(/[\u3400-\u9fff]/g) ?? []).length > MAX) {
        hits.push({ file, line: tree.getLineAndCharacterOfPosition(n.getStart()).line + 1, text: text.replace(/\s+/g, " ").trim() });
      }
    }
    ts.forEachChild(n, visit);
  };
  visit(tree);
  return hits;
}

const files = (readdirSync(SRC, { recursive: true }) as string[]).filter((f) => f.endsWith(".tsx") && !SKIP.test(f)).sort();

test("判斷方式：直屬長句與條件式字串算，圖標、空狀態、隱藏標題與分成多段的短字不算", () => {
  const n = (jsx: string) => longNotes("x.tsx", `const X = () => ${jsx};`).length;
  const long = "這一句是故意寫在畫面上的長篇數據說明文字";
  assert.equal(n(`<p>${long}</p>`), 1);
  assert.equal(n(`<p>{a ? "${long}" : ""}</p>`), 1);
  assert.equal(n(`<><b>短</b>${long}</>`), 1);
  assert.equal(n(`<div><InfoDot label="說明" content="${long}" /><EmptyState>${long}</EmptyState></div>`), 0);
  assert.equal(n(`<h2 className="sr-only">${long}</h2>`), 0);
  assert.equal(n("<p><span>近 10 場打擊率</span><span>本季打擊率</span></p>"), 0);
});

test("畫面上的長說明只能減少；新的說明收進 InfoDot", () => {
  const byFile = new Map<string, Hit[]>();
  for (const f of files) {
    const hits = longNotes(f, readFileSync(join(SRC, f), "utf8"));
    if (hits.length) byFile.set(f, hits);
  }
  const problems: string[] = [];
  for (const [f, hits] of byFile) {
    if (hits.length > (ALLOWED[f] ?? 0)) problems.push(...hits.map((h) => `${f}:${h.line} ${h.text.slice(0, 60)}`));
  }
  assert.deepEqual(problems, [], `畫面直接寫了超過 ${MAX} 個中文字的說明。會看錯數字的收進 InfoDot（docs/design/UI_UX_SYSTEM.md §3.6），不影響判讀的刪掉或寫進方法頁「數據說明」`);
  const loose = Object.entries(ALLOWED).filter(([f, n]) => (byFile.get(f)?.length ?? 0) < n).map(([f]) => f);
  assert.deepEqual(loose, [], "這些檔案的長句變少了，請把允許處數一起調低");
});
