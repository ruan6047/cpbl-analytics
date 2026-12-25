// 教練團奪冠紀錄（#470）：球員頁與教練個人頁共用。
// 刻意與「總冠軍 ×N」（球員身分＋總教練身分，championship_members）分開：教練團身分
// 不計入個人冠軍次數（需求方 #470 第 4 題）。資料為一次性人工產生的維基名單，不保證完整，
// 標題旁的圖標一律寫明資料截至年份與缺名單的年份（#498），來源寫在方法頁；只有單一來源的列逐列標示。
import Link from "next/link";
import type { ReactNode } from "react";
import { DataTable, type Column } from "@/components/table";
import { Tooltip } from "@/components/tooltip";
import { ENTITY_LINK_TEXT, InfoDot, TeamLogo, dotNotes } from "@/components/ui";

export type StaffChampionshipItem = {
  year: number;
  team_code: string;
  team_name: string | null;
  level: string;
  title: string | null;
  single_source: boolean;
  sources: { site: string; label: string; url: string }[];
  note: string | null;
};

export type StaffChampionships = {
  through_year: number;
  items: StaffChampionshipItem[];
  missing_years: number[];
  note: string | null;
};

/** 不重複的奪冠年份（同年同隊只算一次）。 */
export function staffChampionshipYears(d: StaffChampionships | null | undefined): number[] {
  return [...new Set((d?.items ?? []).map((i) => i.year))].sort((a, b) => a - b);
}

/** Hero 榮譽列的身分標籤：「教練團冠軍 ×N」，與「總冠軍 ×N」並列但分開。 */
export function StaffChampionshipTag({ data }: { data: StaffChampionships | null | undefined }) {
  const years = staffChampionshipYears(data);
  if (!years.length) return null;
  return (
    <Tooltip content={`教練團身分奪冠年份：${years.join("、")}（不計入總冠軍次數）`} suppressUnderline>
      {/* 標籤文字必須是單一字串（Tooltip 才把它當可及名稱）；::before 撐出 44px 點擊區，同 FarmChampionshipTag */}
      <span className="pm-tag relative cursor-help touch-manipulation !text-ink before:absolute before:inset-x-0 before:-inset-y-[11px] before:content-['']">{`教練團冠軍 ×${years.length}`}</span>
    </Tooltip>
  );
}

const CHIP = "rounded bg-surface-2 px-1 py-0.5 text-[10px] font-semibold text-faint";

export function StaffChampionshipsSection({ data, heading }: {
  data: StaffChampionships | null | undefined;
  heading: ReactNode;
}) {
  if (!data || !data.items.length) return null;
  const cols: Column<StaffChampionshipItem>[] = [
    // 年度為固定首欄：行動端寬表橫捲時鎖住（UI_UX_SYSTEM §1 原則 6、§7）
    { header: "年度", cell: (r) => String(r.year), nowrap: true, sticky: true },
    {
      header: "球隊",
      cell: (r) => (
        <Link href={`/teams/${r.team_code}`} className="group inline-flex items-center gap-1.5">
          <TeamLogo code={r.team_code} size={16} decorative />
          <span className={ENTITY_LINK_TEXT}>{r.team_name ?? r.team_code}</span>
        </Link>
      ),
      nowrap: true,
      className: "font-sans",
    },
    { header: "層級", cell: (r) => r.level, nowrap: true, className: "font-sans" },
    { header: "職稱", cell: (r) => r.title ?? "—", nowrap: true, className: "font-sans text-ink" },
    {
      header: "來源",
      cell: (r) => (
        <span className="flex flex-wrap items-center gap-1.5">
          {r.sources.map((s) => (
            <a key={`${s.site}-${s.url}`} href={s.url} target="_blank" rel="noopener noreferrer"
              className="text-accent hover:underline">{s.label}</a>
          ))}
          {r.single_source && (
            <span className={CHIP}>單一來源</span>
          )}
        </span>
      ),
      nowrap: true,
      className: "font-sans text-xs",
    },
    {
      header: "附註",
      cell: (r) => r.note ? <span className="text-xs text-muted">{r.note}</span> : "—",
      className: "font-sans min-w-[14rem]",
      headClassName: "whitespace-nowrap",
    },
  ];
  return (
    <section className="mb-6">
      <div className="mb-3 flex items-center gap-2">
        {heading}
        <InfoDot label="教練團奪冠說明" {...dotNotes(
          ["教練團身分，不計入總冠軍次數。", `資料到 ${data.through_year} 年，名單可能不完整。`],
          [data.missing_years.length > 0 && `${data.missing_years.join("、")} 年找不到教練團名單。`],
        )} />
      </div>
      <DataTable columns={cols} rows={data.items} rowKey={(r, i) => `${r.year}-${r.team_code}-${i}`} dense />
    </section>
  );
}
