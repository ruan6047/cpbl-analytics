// #476 總教練任期三個表格（球隊頁、教練頁、球員頁）共用的顯示規則。

/** 勝-和-敗；已登記但還沒帶過比賽（例：休季先登記的新帥）⇒「尚未出賽」。 */
export function managerRecordText(m: { w: number | null; t: number | null; l: number | null; notYetPlayed?: boolean }): string {
  if (m.notYetPlayed) return "尚未出賽";
  return `${m.w ?? 0}-${m.t ?? 0}-${m.l ?? 0}`;
}

/** 季後賽次數：null＝來源沒有這項資料，顯示「—」；0 是真的 0 次。 */
export const managerPostseasonText = (n: number | null | undefined): string => (n == null ? "—" : String(n));
