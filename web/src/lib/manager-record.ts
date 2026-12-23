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
