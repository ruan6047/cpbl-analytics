import Link from "next/link";
import { YearSelect } from "@/components/year-select";

const LEVELS = [{ v: "A", label: "一軍" }, { v: "D", label: "二軍" }];

// 一軍/二軍 + 年份選擇器：全站 kind＋year 基底軸的共用件（§4.3；戰績/排行/賽況共用）。
// 輸出裸 controls（置於導覽欄 controls 插槽）；層級走路由切換語彙（Link + aria-current，§4.1）。
// params：切換層級/年份時要一併保留的頁面主軸參數（如 seg/view）；年份清單隨 kind 不同，切層級時重置年份。
// years 為空＝年度清單來源暫時無法取得（#441）：層級切換照常，年份處只標示暫時無法取得，⛔ 不憑空補年份。
export function LevelYearNav({ kind, years, selectedYear, currentYear, base, params }: {
  kind: string; years: number[]; selectedYear: number; currentYear: number | null; base: string;
  params?: Record<string, string | undefined>;
}) {
  const hrefFor = (lv: string) => {
    const p = new URLSearchParams();
    if (lv === "D") p.set("kind", "D");
    for (const [k, v] of Object.entries(params ?? {})) if (v) p.set(k, v);
    const qs = p.toString();
    return qs ? `${base}?${qs}` : base;
  };
  // 視覺對齊球員頁 ContextSwitcher（switch 造型：圓形軌道＋滑塊、active 凸起）；
  // 因跨路由仍用 Link + aria-current（§4.1 路由切換 nav 的 a11y 語意）。
  return (
    <>
      <span className="flex items-center gap-1.5">
        <span className="whitespace-nowrap text-xs text-muted">層級</span>
        {/* switch 瘦身：軌道 h-8、滑塊內層 span；Link 維持 min-h-11 觸控熱區（同 ContextSwitcher）。 */}
        <span role="group" aria-label="層級" className="flex h-8 items-center rounded-md bg-band px-0.5">
          {LEVELS.map((lv) => {
            const active = (lv.v === "D") === (kind === "D");
            return (
              <Link key={lv.v} href={hrefFor(lv.v)} aria-current={active ? "page" : undefined}
                className="inline-flex min-h-11 touch-manipulation items-center whitespace-nowrap px-0.5 text-xs font-medium transition">
                <span className={`inline-flex items-center rounded-sm px-2.5 py-1 transition-colors ${
                  active ? "bg-ink font-bold text-paper" : "text-muted hover:text-ink"}`}>
                  {lv.label}
                </span>
              </Link>
            );
          })}
        </span>
      </span>
      {years.length > 0 ? (
        <YearSelect years={years} value={selectedYear} currentYear={currentYear} kind={kind} basePath={base} params={params} />
      ) : (
        <span role="status" data-source-unavailable="年度選單" className="whitespace-nowrap text-xs text-down">年度選單資料暫時無法取得</span>
      )}
    </>
  );
}
