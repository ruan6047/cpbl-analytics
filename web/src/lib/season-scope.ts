import type { Fetched } from "./fetch-result.ts";
import { taipeiDate } from "./taipei-date.ts";

/** 年度清單（`/api/v1/seasons`）結果 → 頁面的年度脈絡（#441）。
 *
 *  清單取得成功：當季＝API 的 `current_season`（#490，全站唯一規則在 src/cpbl/api/season.py）。
 *  ⛔ 不用清單第一筆判斷：二軍先開打時第一筆是新球季，開幕日到首場打完之間則還沒有新球季；只有舊版 API
 *  沒有這一欄時才退回第一筆。選單缺本季時補上，否則 <select> 會顯示成別的年份。
 *  清單取不到：`currentYear` 為 null（未知）。網址沒指定年份時，呼叫端應省略 season，讓端點回
 *  正式預設年，再以成功回應的 season 呈現；網址有指定年份時照原合法化規則使用該年。
 *  ⛔ 不用主機今年或硬編年份冒充 API 當季，也⛔ 不把未知判成歷史年。 */
export type SeasonScope = {
  years: number[];
  yearsFailed: boolean;
  /** 當季；null＝年度清單取不到而無從得知。 */
  currentYear: number | null;
  /** 所選年份；null＝未指定且當季未知（呼叫端省略 season）。 */
  selectedYear: number | null;
  /** 是否為當季。未知時只在「未指定年份」成立（端點省略 season 即回當季）。 */
  isCurrentYear: boolean;
  /** 當季與否是否確定；不確定時頁面不應寫出「本季／歷年」這類判斷。 */
  currentKnown: boolean;
};

export type SeasonsPayload = { years: number[]; current_season?: number };

export function seasonScope(yearsR: Fetched<SeasonsPayload>, yearParam: string | undefined): SeasonScope {
  const explicit = yearParam ? Number(yearParam) : null;
  if (yearsR.ok) {
    const listed = yearsR.data.years;
    const currentYear = yearsR.data.current_season ?? listed[0] ?? null;
    if (currentYear != null) {
      const years = listed.includes(currentYear) ? listed : [...listed, currentYear].sort((a, b) => b - a);
      const selectedYear = explicit ?? currentYear;
      return { years, yearsFailed: false, currentYear, selectedYear, isCurrentYear: selectedYear === currentYear, currentKnown: true };
    }
  }
  return {
    years: [], yearsFailed: !yearsR.ok, currentYear: null, selectedYear: explicit,
    isCurrentYear: explicit == null, currentKnown: explicit == null,
  };
}

/** 一定要有年份才能取數的頁面（季後賽、對戰年度範圍）用：API 取不到本季時依日期推定，與後端從未讀到
 *  首場日時同一規則（台北 1–3 月取去年、4 月起取今年）。⛔ 取得到本季時不得使用。 */
export function seasonOrFallback(current: number | null, now: Date | number = Date.now()): number {
  if (current != null) return current;
  const [year, month] = taipeiDate(now).split("-").map(Number);
  return month >= 4 ? year : year - 1;
}
