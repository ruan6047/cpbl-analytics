"use client";

import type { ReactNode } from "react";
import { Tooltip } from "./tooltip";

// 說明圖標（#498，規則見 UI_UX_SYSTEM §3.6）：全站說明文字的唯一出口。
// - `kind="info"`＝圓圈 i：不看會讀錯數字的一般說明。
// - `kind="limited"`＝實心方塊驚嘆號：數據不足或改用退一階資料。可及名稱自動補「，數據有限」。
// 一個區塊最多一個，放標題旁；多則說明用陣列合在同一個提示（空值略過，全空就不出現）。
//
// 看得到的是 16px；可點範圍由 `::before` 撐開、不影響排版：滑鼠 24px（WCAG 2.5.8），
// 觸控裝置 44px。同一行有多個圖標或緊貼其他可點元素時用 `dense`，觸控也維持 24px，免得互相蓋住。
// `label` 必須寫出對象（如「逐球追蹤說明」），不得省略。
// 內容由 `Tooltip` 的 `describe` 常駐成描述，螢幕閱讀器聚焦就讀得到。
//
// 必須是用戶端元件：在伺服器元件裡組好按鈕再傳給 Tooltip，RSC 可能把按鈕變成延遲載入的物件，
// Tooltip 的 `Children.only` 會拋錯、整頁 500（#498 球隊頁實測）。單元測試只跑 SSR，抓不到。
const DOT_ICON = {
  info: (
    <>
      <circle cx="8" cy="8" r="7.2" fill="none" stroke="currentColor" strokeWidth="1.4" />
      <circle cx="7.9" cy="4.7" r=".97" fill="currentColor" />
      <path d="M6.5 7.3h1.6v4M6.2 11.4h3.7" fill="none" stroke="currentColor" strokeWidth="1.35" />
    </>
  ),
  limited: (
    <>
      <rect x=".5" y=".5" width="15" height="15" rx="3.2" fill="currentColor" />
      <path d="M8 3.9v4.7" fill="none" stroke="var(--color-surface)" strokeWidth="2" strokeLinecap="round" />
      <circle cx="8" cy="11.9" r="1.2" fill="var(--color-surface)" />
    </>
  ),
};

export function InfoDot({ label, content, kind = "info", dense = false, hiddenBelowMd }: {
  label: string;
  /** 一段內容，或多則說明（每則一段；空值略過）。 */
  content: ReactNode | readonly ReactNode[];
  kind?: "info" | "limited";
  dense?: boolean;
  /** 熱區卡的原始用法：<768px 次要數據常駐顯示（單欄有空間），≥768px 才換成
   * 這顆觸發鈕，兩者互斥（見 focus-section.tsx CardDetail）。預設一律顯示。 */
  hiddenBelowMd?: boolean;
}) {
  const lines = (Array.isArray(content) ? content : [content]).filter((l) => l != null && l !== false && l !== "");
  if (!lines.length) return null;
  const body = lines.map((l, i) => <span key={i} className={`block text-pretty ${i ? "mt-1" : ""}`}>{l}</span>);
  const display = hiddenBelowMd ? "hidden md:inline-grid" : "inline-grid";
  return (
    <Tooltip content={body} suppressUnderline interactive describe>
      <button type="button" data-kind={kind} aria-label={kind === "limited" ? `${label}，數據有限` : label}
        className={`relative ${display} h-4 w-4 shrink-0 cursor-help touch-manipulation place-items-center rounded-[4px] text-muted before:absolute before:-inset-1 before:content-[''] ${dense ? "" : "pointer-coarse:before:-inset-3.5"} hover:text-ink focus-visible:text-ink`}>
        <svg viewBox="0 0 16 16" className="block h-4 w-4" aria-hidden="true">{DOT_ICON[kind]}</svg>
      </button>
    </Tooltip>
  );
}
