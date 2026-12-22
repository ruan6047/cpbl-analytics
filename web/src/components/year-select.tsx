"use client";
import { useRouter } from "next/navigation";

/** 網址的 `year` 參數：本季（與年度未知的 0）不寫。⛔ 不用清單第一筆當本季（#490）。 */
export const yearParam = (year: number, currentYear: number | null) =>
  year && year !== currentYear ? String(year) : null;

// 年份原生 select（§4.2 選擇族；圓角統一 control `rounded-lg`，conformance H8）。
// params：切換年份時要一併保留的頁面主軸參數（如 standings 的 seg、排行的 view）。
export function YearSelect({ years, value, currentYear, kind = "A", basePath = "/", params }: {
  years: number[]; value: number; currentYear: number | null; kind?: string; basePath?: string;
  params?: Record<string, string | undefined>;
}) {
  const router = useRouter();
  return (
    <select
      value={value}
      onChange={(e) => {
        const y = yearParam(Number(e.target.value), currentYear);
        const p = new URLSearchParams();
        if (kind === "D") p.set("kind", "D");
        if (y) p.set("year", y);
        for (const [k, v] of Object.entries(params ?? {})) if (v) p.set(k, v);
        const qs = p.toString();
        router.push(qs ? `${basePath}?${qs}` : basePath);
      }}
      className="min-h-11 rounded-md border border-line-strong bg-paper px-3 py-1 text-sm text-ink focus:border-accent"
      aria-label="選擇球季年份"
    >
      {years.map((y) => (
        <option key={y} value={y}>{y} 球季</option>
      ))}
    </select>
  );
}
