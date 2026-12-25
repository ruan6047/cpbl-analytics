// 元件測試共用（#498）：把「畫面上看得到的字」和「收進 InfoDot 圖標的說明」分開。
// `Tooltip describe` 會把說明以 `<span hidden id="…-desc">` 留在標記裡給螢幕閱讀器，畫面上看不到，
// 所以驗「平常畫面」要先去掉它；驗「收進圖標」則反過來讀它。

const OPEN = /<span hidden="" id="([^"]+)-desc">/g;

/** `start` 是內容起點；回傳配對的 `</span>` 之前的位置。 */
function closeOf(html: string, start: number): number {
  const tag = /<(\/?)span\b[^>]*>/g;
  tag.lastIndex = start;
  for (let depth = 1, m = tag.exec(html); m; m = tag.exec(html)) {
    depth += m[1] ? -1 : 1;
    if (depth === 0) return m.index;
  }
  throw new Error("隱藏說明的 <span> 沒有關閉");
}

export const plain = (html: string) => html.replace(/<[^>]*>/g, " ").replace(/&#x27;/g, "'").replace(/&quot;/g, '"')
  .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&").replace(/\s+/g, " ").trim();

/** 平常畫面：去掉只給螢幕閱讀器的說明。 */
export function visibleMarkup(html: string): string {
  let out = "", at = 0;
  for (const m of html.matchAll(OPEN)) {
    out += html.slice(at, m.index);
    at = closeOf(html, m.index + m[0].length) + "</span>".length;
  }
  return out + html.slice(at);
}

export type Dot = { kind: string; label: string; text: string };

/** 畫面上所有說明圖標：種類、可及名稱、提示文字（各行以空白相連）。 */
export function dots(html: string): Dot[] {
  return [...html.matchAll(OPEN)].map((m) => {
    const start = m.index + m[0].length;
    const btn = html.slice(0, m.index).lastIndexOf("<button");
    const tag = /<button[^>]*>/.exec(html.slice(btn))?.[0] ?? "";
    return {
      kind: /data-kind="([^"]*)"/.exec(tag)?.[1] ?? "",
      label: plain(/aria-label="([^"]*)"/.exec(tag)?.[1] ?? ""),
      text: plain(html.slice(start, closeOf(html, start))),
    };
  });
}
