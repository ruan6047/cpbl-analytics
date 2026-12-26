// 球隊頁「是不是現役」與可選年份（#490）。
import { isCurrentTeam, teamPageCode } from "./teams.ts";

/** 現役與否。開幕日 00:00 到戰績第一次進站前，本季戰績榜是空的（之後也可能只有部分球隊），
 *  所以「不在榜上」不能單獨當成已解散：現役六隊的隊碼本身一律算現役。
 *  ⛔ 不可改用 isCurrentTeam(code)：它對歷史隊碼（AJK011 等，對應到現役隊）也回 true。
 *  戰績取不到時沿用靜態隊碼表（#441）。 */
export function isActiveTeam(code: string, { inStandings, standingsOk }: { inStandings: boolean; standingsOk: boolean }): boolean {
  return inStandings || teamPageCode(code) === code || (!standingsOk && isCurrentTeam(code));
}

/** 可選年份（降冪）：minYear–本季 ∩ 隊史活躍年；現役隊一律含本季（隊史要等第一場完賽才有這一年）。 */
export function teamSeasonYears(eras: { from: number; to: number }[], season: number, minYear: number, active: boolean): number[] {
  return Array.from({ length: Math.max(0, season - minYear + 1) }, (_, i) => season - i)
    .filter((y) => (active && y === season) || eras.some((e) => y >= e.from && y <= e.to));
}

/** 要顯示歷年教練團的年份（#472）：當季已知、且所選年度早於當季才有；當季看「現役陣容」，不重複。 */
export function pastStaffYear(year: number | null, season: number | null): number | null {
  return year != null && season != null && year < season ? year : null;
}
