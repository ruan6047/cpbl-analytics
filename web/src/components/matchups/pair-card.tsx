"use client";

// 單組打者×投手對決卡：首屏只放核心結果，進階計數與比例主動展開。
// 單季由逐打席計算；生涯以官方紀錄為底，官方未列出的配對與 2027 年起的比賽由逐打席計算（#478）。
import Link from "next/link";
import { Card, EmptyState, ENTITY_LINK, InfoDot, StatGrid, TeamLogo } from "@/components/ui";
import { KIND_LABEL } from "@/lib/client";
import { fmtDay } from "@/lib/format";
import type { Kind, PairDetail, PairRow, Role, YearCoverage } from "./api";
import OpponentTeamMark from "./opponent-team-mark";

const fmt3 = (v: number | null) => (v == null ? "—" : v.toFixed(3).replace(/^0\./, "."));
const fmtPct = (v: number | null) => (v == null ? "—" : `${v.toFixed(1)}%`);
const KIND_ORDER: Kind[] = ["A", "E", "C"];

function coverageText(c: YearCoverage): string {
  const parts: string[] = [];
  if (c.career) parts.push("生涯");
  if (c.annual_years.length) parts.push(`${c.annual_years.join("、")} 年`);
  return parts.join("、");
}

function KindSection({ row, role }: { row: PairRow; role: Role }) {
  const batterView = role === "batting";
  // 逐打席算不出這些比例，只有補正前的官方單季列有值；整列都沒有時不佔版面，也不顯示成 0。
  const ratios: [string, React.ReactNode][] = [
    row.strike_pct,
    row.swing_pct,
    row.whiff_pct,
    row.first_pitch_swing_pct,
    row.gb_pct,
    row.ld_pct,
    row.fb_pct,
  ].every((value) => value == null)
    ? []
    : [
        ["好球率", fmtPct(row.strike_pct)],
        ["揮棒率", fmtPct(row.swing_pct)],
        ["揮空率", fmtPct(row.whiff_pct)],
        ["首球揮棒率", fmtPct(row.first_pitch_swing_pct)],
        ["滾地／平飛／飛球比例", [row.gb_pct, row.ld_pct, row.fb_pct].every((value) => value == null) ? "—" : `${fmtPct(row.gb_pct)}／${fmtPct(row.ld_pct)}／${fmtPct(row.fb_pct)}`],
      ];
  return (
    <section aria-label={KIND_LABEL[row.kind_code]} className="border-t border-line pt-3 first:border-t-0 first:pt-0">
      <h3 className="mb-2 flex flex-wrap items-baseline gap-x-2 text-sm font-bold text-ink">
        {KIND_LABEL[row.kind_code]}
        {row.data_through && <span className="text-xs font-normal text-muted">到 {fmtDay(row.data_through)}</span>}
      </h3>
      <StatGrid
        cols={4}
        items={[
          { label: "打席", value: row.plate_appearances },
          { label: "打數", value: row.at_bats },
          { label: batterView ? "AVG" : "被打 AVG", value: fmt3(row.avg) },
          { label: batterView ? "OPS" : "被 OPS", value: fmt3(row.ops) },
          { label: batterView ? "上壘率" : "被上壘率", value: fmt3(row.obp) },
          { label: batterView ? "長打率" : "被長打率", value: fmt3(row.slg) },
          { label: "三振", value: row.so },
          { label: batterView ? "全壘打" : "被全壘打", value: row.home_runs },
        ]}
      />
      <details className="mt-2">
        <summary className="cursor-pointer select-none text-xs text-faint hover:text-muted">
          {ratios.length ? "進階（計數與比例）" : "進階計數"}
        </summary>
        <div className="mt-2 grid grid-cols-2 gap-x-6 gap-y-1 text-xs sm:grid-cols-3">
          {(
            [
              ["安打", row.hits],
              ["一安／二安／三安", `${row.singles}／${row.doubles}／${row.triples}`],
              ["壘打數", row.total_bases],
              ["打點", row.rbi],
              ["四壞（故四）", `${row.bb}（${row.ibb}）`],
              ["觸身", row.hbp],
              ["犧短／犧飛", `${row.sac_hit}／${row.sac_fly}`],
              ["滾地出局／飛球出局", `${row.ground_out}／${row.fly_out}`],
              ["滾飛比", row.goao == null ? "—" : row.goao.toFixed(2)],
              ...ratios,
            ] as [string, React.ReactNode][]
          ).map(([label, value]) => (
            <div key={label} className="flex justify-between gap-2 border-b border-line/60 py-1">
              <span className="text-muted">{label}</span>
              <span className="font-mono tabular-nums text-ink">{value}</span>
            </div>
          ))}
        </div>
      </details>
    </section>
  );
}

export default function PairCard({
  data,
  role,
  scopeLabel,
  kind,
}: {
  data: PairDetail;
  role: Role;
  scopeLabel: string;
  /** 對手清單目前的賽事類型：頁首隊別取同一賽事類型的列，與清單標示一致。 */
  kind?: Kind;
}) {
  const rows = KIND_ORDER.map((k) => data.items.find((r) => r.kind_code === k)).filter(
    (r): r is PairRow => !!r,
  );
  const any = rows.find((r) => r.kind_code === kind) ?? rows[0] ?? data.items[0];
  // 主角側照舊；對手側與清單同一判定（生涯才有逐打席證據欄，#201）。
  const hitterLogo = <TeamLogo code={any?.hitter_franchise ?? any?.hitter_team_code} size={20} decorative />;
  const pitcherLogo = <TeamLogo code={any?.pitcher_franchise ?? any?.pitcher_team_code} size={20} decorative />;
  const hitterMark =
    role === "pitching" ? (
      <OpponentTeamMark
        status={any?.hitter_team_status}
        franchises={any?.hitter_franchises}
        fallbackCode={any?.hitter_franchise ?? any?.hitter_team_code}
        size={20}
      />
    ) : (
      hitterLogo
    );
  const pitcherMark =
    role === "batting" ? (
      <OpponentTeamMark
        status={any?.pitcher_team_status}
        franchises={any?.pitcher_franchises}
        fallbackCode={any?.pitcher_franchise ?? any?.pitcher_team_code}
        size={20}
      />
    ) : (
      pitcherLogo
    );
  return (
    <Card padding="p-4">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex items-center gap-1.5 text-base font-bold text-ink">
          {hitterMark}
          <Link href={`/players/${data.hitter}`} className={ENTITY_LINK}>
            {any?.hitter_name ?? data.hitter}
          </Link>
          <span className="text-xs font-normal text-muted">打者</span>
        </span>
        <span className="text-faint">vs</span>
        <span className="inline-flex items-center gap-1.5 text-base font-bold text-ink">
          {pitcherMark}
          <Link href={`/players/${data.pitcher}`} className={ENTITY_LINK}>
            {any?.pitcher_name ?? data.pitcher}
          </Link>
          <span className="text-xs font-normal text-muted">投手</span>
        </span>
        <InfoDot label="單組對決說明" content={[
          "列的是打者成績；查投手時，就是他被打的成績。",
          data.scope === "career"
            ? "生涯以官方紀錄為主；官方未列的配對從 2018 年起算，可能不含更早的交手。"
            : "單季由逐打席計算。",
        ]} />
        <span className="ml-auto rounded bg-surface-2 px-1.5 py-0.5 text-[11px] text-muted">
          {scopeLabel}
        </span>
      </div>

      {rows.length === 0 ? (
        <EmptyState>
          查無這組對決的資料。
          {/* 別的範圍有資料＝兩人交手過，不能說「可能沒有交手過」 */}
          {data.coverage.career || data.coverage.annual_years.length
            ? `有資料的範圍：${coverageText(data.coverage)}。`
            : "兩人可能沒有交手過。"}
        </EmptyState>
      ) : (
        <div className="mt-4 space-y-4">
          {rows.map((r) => (
            <KindSection key={r.kind_code} row={r} role={role} />
          ))}
        </div>
      )}
    </Card>
  );
}
