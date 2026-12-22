// 二軍歷年總冠軍（#471）：紀錄頁表格、球員頁身分標籤、教練頁段落共用。
// 刻意與一軍「總冠軍 ×N」分開：二軍冠軍不計入一軍隊史與個人總冠軍次數，2020 味全龍、
// 2023 台鋼雄鷹雖是一軍隊碼，當年以只打二軍的身分奪得二軍冠軍（不得讀成一軍冠軍）。
// 賽制一律標「賽制未經官方核對」（需求方 2026-11-29 裁定）；總教練與成員查不到時寫「待確認」，
// 不補推測值。
import type { ReactNode } from "react";
import { DataTable, type Column } from "@/components/table";
import { Tooltip } from "@/components/tooltip";
import { InfoDot, TeamLogo } from "@/components/ui";

export type FarmChampionshipSeason = {
  year: number;
  origin: "resource" | "live";
  champion_team_code: string;
  champion_team_name: string | null;
  runner_up_team_code: string;
  runner_up_team_name: string | null;
  wins: number;
  losses: number;
  ties: number;
  games: number;
  final_game_sno: number;
  final_game_date: string | null;
  source_url: string;
  source_check: { status: "pending" | "opened" | "unavailable"; checked_at?: string | null; evidence?: string | null };
  format_official: false;
  name_sources: { team_code: string; name: string; url: string; note?: string | null }[];
  manager: { name: string | null; status: "listed" | "pending"; source_urls: string[] };
  members: { status: "listed" | "pending"; count: number | null };
};

export type FarmChampionshipsResponse = {
  through_year: number;
  note: string | null;
  format_note: string;
  undecided_years: number[];
  seasons: FarmChampionshipSeason[];
};

/** 球員頁：冠軍賽出賽成員年份 ∪ 名字唯一對到本人的二軍冠軍總教練年份。 */
export type PlayerFarmChampionships = { count: number; years: number[]; manager_years: number[] };

/** 教練頁：以二軍冠軍隊總教練身分奪冠的年份。 */
export type CoachFarmChampionships = {
  count: number;
  items: { year: number; team_code: string; team_name: string | null; sources: string[] }[];
};

const CHIP = "rounded bg-surface-2 px-1 py-0.5 text-[10px] font-semibold text-faint";
const PENDING = <span className="text-faint">待確認</span>;

// 代訓藍隊（ZZZ001）不屬任何球團、沒有隊徽可解析，TeamLogo 會退化成「?」字母章，故只寫隊名。
const NO_LOGO = new Set(["ZZZ001"]);

function Team({ code, name }: { code: string; name: string | null }) {
  return (
    <span className="inline-flex items-center gap-1.5">
      {!NO_LOGO.has(code) && <TeamLogo code={code} name={name} size={16} decorative />}
      <span>{name ?? code}</span>
    </span>
  );
}

function sourceLabel(url: string): string {
  return url.startsWith("https://twbsball.dils.tku.edu.tw/") ? "台灣棒球維基館" : "來源";
}

// 來源連結觸控熱區 ≥44px（UI_UX_SYSTEM §7、§11.4 的 min-h-11）。-my-3 抵銷多出的高度，
// 密表列高不變（同 daily-hub 的寫法）；編號連結另給 min-w-11，避免兩個編號擠在一起點錯。
const LINK = "-my-3 inline-flex min-h-11 items-center text-accent hover:underline";
const NUM_LINK = `${LINK} min-w-11 justify-center`;

// 多個來源同站時只寫一次站名，連結以編號並排（單行，避免表格列被撐高）。
function Sources({ urls }: { urls: string[] }) {
  if (!urls.length) return null;
  if (urls.length === 1) {
    return <a href={urls[0]} target="_blank" rel="noopener noreferrer" className={LINK}>{sourceLabel(urls[0])}</a>;
  }
  return (
    <span className="inline-flex items-center whitespace-nowrap">
      <span className="text-faint">{sourceLabel(urls[0])}</span>
      {urls.map((u, i) => (
        <a key={u} href={u} target="_blank" rel="noopener noreferrer" className={NUM_LINK}
          aria-label={`${sourceLabel(u)}來源 ${i + 1}`}>{i + 1}</a>
      ))}
    </span>
  );
}

function score(r: FarmChampionshipSeason): string {
  return `${r.wins}–${r.losses}${r.ties ? `（${r.ties} 和）` : ""}`;
}

export function FarmChampionshipsTable({ data }: { data: FarmChampionshipsResponse }) {
  const cols: Column<FarmChampionshipSeason>[] = [
    // 年度為固定首欄：行動端寬表橫捲時鎖住（UI_UX_SYSTEM §1 原則 6、§7）
    { header: "年度", cell: (r) => String(r.year), nowrap: true, sticky: true },
    { header: "冠軍", cell: (r) => <Team code={r.champion_team_code} name={r.champion_team_name} />,
      nowrap: true, className: "font-sans font-medium text-ink" },
    { header: "對手", cell: (r) => <Team code={r.runner_up_team_code} name={r.runner_up_team_name} />,
      nowrap: true, className: "font-sans" },
    { header: "系列", cell: (r) => score(r), align: "right", nowrap: true, className: "font-semibold text-accent" },
    {
      header: "總教練",
      cell: (r) => (r.manager.status === "listed" && r.manager.name
        ? <span className="inline-flex items-center gap-1.5">{r.manager.name}<Sources urls={r.manager.source_urls} /></span>
        : PENDING),
      nowrap: true,
      className: "font-sans text-xs",
    },
    {
      header: "冠軍賽出賽成員",
      cell: (r) => (r.members.status === "listed" && r.members.count != null ? `${r.members.count} 人` : PENDING),
      align: "right",
      nowrap: true,
    },
    {
      header: "來源",
      cell: (r) => (
        <span className="inline-flex flex-wrap items-center gap-1.5">
          <a href={r.source_url} target="_blank" rel="noopener noreferrer" className={LINK}>
            封王戰 box score
          </a>
          {r.source_check.status === "pending" && (
            <span className={CHIP}>待核對</span>
          )}
          {r.source_check.status === "unavailable" && (
            <span className={CHIP}>官網取不到</span>
          )}
          {r.name_sources.length > 0 && (
            <span title={r.name_sources.map((n) => n.note ?? "").filter(Boolean).join("；") || undefined}
              className="inline-flex items-center gap-1">
              <span className={CHIP}>當年隊名</span>
              <Sources urls={[...new Set(r.name_sources.map((n) => n.url))]} />
            </span>
          )}
        </span>
      ),
      nowrap: true,
      className: "font-sans text-xs",
    },
  ];
  return (
    <>
      {/* 「賽制未經官方核對」是 #471 裁定要標示的短標，留在畫面；其餘說明收進圖標（#498） */}
      <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted">
        <span>{data.format_note}</span>
        <InfoDot label="二軍總冠軍說明" content={["二軍冠軍不計入一軍次數。", "冠軍依實際勝場認定；總教練和隊名來自台灣棒球維基館。"]} />
        {data.undecided_years.length > 0 && <span>{data.undecided_years.join("、")} 年系列尚未分出勝負。</span>}
      </div>
      <DataTable columns={cols} rows={data.seasons} rowKey={(r) => r.year} dense />
    </>
  );
}

/** 球員頁 Hero 榮譽列：「二軍總冠軍 ×N」，與一軍「總冠軍 ×N」並列但分開。
 *
 * 年份放在共用 Tooltip（點一下／Tab 聚焦即顯示），⛔ 不得退回原生 title：觸控無效、鍵盤到不了
 * （UI_UX_SYSTEM §3.4；#471 審核第 1 輪 finding 2）。標籤文字必須是單一字串，Tooltip 才把它當
 * 可及名稱，否則會被換成「顯示說明」。 */
export function FarmChampionshipTag({ data }: { data: PlayerFarmChampionships | null | undefined }) {
  if (!data || !data.count) return null;
  const mgr = data.manager_years.length ? `（總教練身分：${data.manager_years.join("、")}）` : "";
  return (
    <Tooltip content={`二軍總冠軍年份：${data.years.join("、")}${mgr}（不計入一軍總冠軍次數）`} suppressUnderline>
      {/* 點擊區 ≥44px（UI_UX_SYSTEM §1、§7、§11.4）：.pm-tag 本體約 22px 高，以自身 ::before 往上下各延伸
          11px 當熱區，不改共用 .pm-tag、不撐高 Hero 列（同 playoffs/watch-section 的 before:-inset-y 寫法）。 */}
      <span className="pm-tag relative cursor-help touch-manipulation !text-ink before:absolute before:inset-x-0 before:-inset-y-[11px] before:content-['']">{`二軍總冠軍 ×${data.count}`}</span>
    </Tooltip>
  );
}

export function CoachFarmChampionshipsSection({ data, heading }: {
  data: CoachFarmChampionships | null | undefined;
  heading: ReactNode;
}) {
  if (!data || !data.items.length) return null;
  const cols: Column<CoachFarmChampionships["items"][number]>[] = [
    { header: "年度", cell: (r) => String(r.year), nowrap: true, sticky: true },
    { header: "球隊", cell: (r) => <Team code={r.team_code} name={r.team_name} />, nowrap: true, className: "font-sans" },
    { header: "來源", cell: (r) => <Sources urls={r.sources} />, nowrap: true, className: "font-sans text-xs" },
  ];
  return (
    <section className="mb-8">
      <div className="mb-3 flex items-center gap-2">
        {heading}
        <InfoDot label="二軍總教練奪冠說明" content="二軍總教練身分，不計入一軍總冠軍次數。" />
      </div>
      <p className="mb-2 text-sm font-semibold text-ink">二軍總冠軍 ×{data.count}</p>
      <DataTable columns={cols} rows={data.items} rowKey={(r) => r.year} dense />
    </section>
  );
}
