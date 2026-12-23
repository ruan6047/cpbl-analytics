// #476 總教練任期三個表格（球隊頁、教練頁、球員頁）共用的顯示規則。

/** 勝-和-敗；已登記但還沒帶過比賽（例：休季先登記的新帥）⇒「尚未出賽」。
 *  來源互相矛盾而無法確認（API 給空值，#494）⇒「—」並註明，⛔ 不把空值當 0。 */
export function managerRecordText(m: {
  w: number | null; t: number | null; l: number | null; notYetPlayed?: boolean; unverified?: boolean;
}): string {
  if (m.notYetPlayed) return "尚未出賽";
  if (m.unverified || m.w == null || m.t == null || m.l == null) return "—（戰績無法確認）";
  return `${m.w}-${m.t}-${m.l}`;
}

/** 場數：無法確認時 API 給空值，顯示「—」；0 是真的 0 場。 */
export const managerGamesText = (g: number | null | undefined): string => (g == null ? "—" : String(g));

/** 季後賽次數：null＝來源沒有這項資料，顯示「—」；0 是真的 0 次。 */
export const managerPostseasonText = (n: number | null | undefined): string => (n == null ? "—" : String(n));

/** 戰績的資料來源說明（球隊頁滑過提示）。 */
export function managerSourceText(source: "db" | "wiki" | "corrected" | "mixed" | undefined): string {
  if (source === "db") return "本站逐場一軍資料計算";
  if (source === "mixed") return "2025 年以前為維基百科數據，2026 年起由本站逐場計算，兩段合計";
  if (source === "corrected") return "維基百科數據有誤或任期中斷，依台灣棒球維基館（非官方）等來源校正";
  return "維基百科數據";
}
