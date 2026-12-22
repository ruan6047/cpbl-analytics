// #476 總教練任期三個表格（球隊頁、教練頁、球員頁）共用的顯示規則。

/** 勝-和-敗；已登記但還沒帶過比賽（例：休季先登記的新帥）⇒「尚未出賽」；null＝沒有可用的戰績 ⇒「—」。 */
export function managerRecordText(m: { w: number | null; t: number | null; l: number | null; notYetPlayed?: boolean }): string {
  if (m.notYetPlayed) return "尚未出賽";
  if (m.w == null || m.t == null || m.l == null) return "—";
  return `${m.w}-${m.t}-${m.l}`;
}

/** 季後賽次數：null＝來源沒有這項資料，顯示「—」；0 是真的 0 次。 */
export const managerPostseasonText = (n: number | null | undefined): string => (n == null ? "—" : String(n));

/** 戰績的資料來源說明（球隊頁滑過提示）。 */
export function managerSourceText(source: "db" | "wiki" | "mixed" | undefined): string {
  if (source === "db") return "本站逐場一軍資料計算";
  if (source === "mixed") return "2025 年以前為維基百科數據，2026 年起由本站逐場計算";
  return "維基百科數據";
}
