"use client";

// 個人頁（UX-7C，Person Hub 甲案雙軌）：無 acnt 身分（純教練/裁判）。
// 有 acnt 的人走 /players/[id]（canonical）；教練若名字唯一對應球員，附「球員時期 →」連結。
// 裁判判決分布為描述性推算（TrackMan 逐球）：只呈現出賽/覆蓋/中性好壞球計數，
// 不呈現準確率、誤判或方向性評判（§5.12 NO-GO）。樣本誠實：一律帶追蹤場數。
import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import { clientGet } from "@/lib/client";
import { Card, EmptyState, Eyebrow, StatTile, TeamLogo } from "@/components/ui";
import { DataTable, type Column } from "@/components/table";
import { managerGamesText, managerPostseasonText, managerRecordText } from "@/lib/manager-record";
import { CoachFarmChampionshipsSection, type CoachFarmChampionships } from "@/components/farm-championships";
import { StaffChampionshipsSection, type StaffChampionships } from "@/components/staff-championships";

type CoachData = {
  name: string;
  roles: { year: number; team_code: string; team_name: string | null; pos: string; uniform_no: string | null }[];
  manager_eras: { team_code: string; team_name: string | null; era_name: string; from_year: number; to_year: number;
    g: number | null; w: number | null; l: number | null; ties: number | null; win_pct: number | null; postseason: number | null; championships: number;
    not_yet_played?: boolean; record_unverified?: boolean }[];
  history: { phase: string; league: string | null; team_raw: string; team_code: string | null; pos: string;
    from_year: number | null; to_year: number | null; needs_review: boolean }[];
  player_id: string | null;
  player_ambiguous: boolean;
  staff_championships?: StaffChampionships | null;
  /** #471 二軍冠軍隊總教練身分的奪冠年份（與一軍 manager_eras 分開）。 */
  farm_championships?: CoachFarmChampionships | null;
};
type UmpData = {
  name: string; season: number;
  positions: { head: number; first: number; second: number; third: number; lines: number };
  distribution: { tracked_games: number; called: number; called_strikes: number; called_balls: number };
  recent_games: { game_sno: number; game_date: string; venue: string | null;
    away_team_name: string; away_team_code: string; away_score: number;
    home_team_name: string; home_team_code: string; home_score: number; called: number }[];
};

function CoachView({ d }: { d: CoachData }) {
  const cur = d.roles[0];
  const cols: Column<CoachData["history"][number]>[] = [
    {
      header: "期間",
      cell: (r) => {
        if (r.from_year && r.to_year) {
          return r.from_year === r.to_year ? String(r.from_year) : `${r.from_year}–${r.to_year}`;
        }
        if (r.from_year) return `${r.from_year}–`;
        return "—";
      },
      align: "right",
      nowrap: true,
    },
    {
      header: "類別",
      cell: (r) => {
        const labels: Record<string, string> = {
          player: "球員",
          coach: "教練",
          amateur: "業餘",
          other: "行政",
        };
        return labels[r.phase] ?? r.phase;
      },
      nowrap: true,
    },
    { header: "聯盟/層級", cell: (r) => r.league ?? "—", nowrap: true },
    {
      header: "球隊/單位",
      cell: (r) => (
        <span className="flex items-center gap-1.5 font-sans">
          {r.team_code && <TeamLogo code={r.team_code} name={r.team_raw} size={16} />}
          {r.team_raw}
        </span>
      ),
      nowrap: true,
    },
    {
      header: "職務/身分",
      cell: (r) => (
        <span className="flex items-center gap-1.5">
          {r.pos}
          {r.needs_review && (
            <span title="來源未經生日核對，可能為同名者資料"
              className="rounded bg-surface-2 px-1 py-0.5 text-[10px] font-semibold text-faint">待查</span>
          )}
        </span>
      ),
      nowrap: true,
      className: "font-sans text-ink",
    },
  ];
  const historyNeedsReview = d.history.some((r) => r.needs_review);
  const mcols: Column<CoachData["manager_eras"][number]>[] = [
    { header: "球隊", cell: (r) => <span className="flex items-center gap-1.5 font-sans"><TeamLogo code={r.team_code} name={r.team_name} size={16} />{r.team_name ?? r.team_code}</span>, nowrap: true },
    { header: "任期", cell: (r) => (r.from_year === r.to_year ? String(r.from_year) : `${r.from_year}–${r.to_year}`), nowrap: true },
    { header: "場次", cell: (r) => managerGamesText(r.g), align: "right" },
    { header: "戰績", cell: (r) => managerRecordText({ w: r.w, t: r.ties, l: r.l, notYetPlayed: r.not_yet_played, unverified: r.record_unverified }), align: "right", nowrap: true },
    { header: "勝率", cell: (r) => (r.win_pct != null ? Number(r.win_pct).toFixed(3).replace(/^0/, "") : "—"), align: "right" },
    { header: "季後賽", cell: (r) => managerPostseasonText(r.postseason), align: "right" },
    { header: "冠軍", cell: (r) => (r.championships ? `總冠軍 ×${r.championships}` : "—"), align: "right" },
  ];
  return (
    <div>
      <header className="mb-6">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-[24px] font-bold leading-tight tracking-[0.04em] text-ink md:text-[26px]">{d.name}</h1>
          {cur && (
            <span className="flex items-center gap-1.5 rounded-full bg-surface-2 px-2.5 py-1 text-xs font-semibold text-muted">
              <TeamLogo code={cur.team_code} name={cur.team_name} size={15} decorative />{cur.year} {cur.pos}
            </span>
          )}
          {d.player_id && (
            <Link href={`/players/${d.player_id}`} className="text-xs text-accent hover:underline">球員時期資料 →</Link>
          )}
        </div>
        {d.player_ambiguous && (
          <p className="mt-1.5 text-xs text-faint">（有多位同名球員，暫不歸戶球員資料）</p>
        )}
      </header>
      {d.manager_eras.length > 0 && (
        <section className="mb-8">
          <Eyebrow className="mb-3">總教練戰績</Eyebrow>
          <DataTable columns={mcols} rows={d.manager_eras} rowKey={(r, i) => `${r.team_code}-${i}`} dense />
        </section>
      )}
      <CoachFarmChampionshipsSection data={d.farm_championships}
        heading={<Eyebrow className="mb-3">二軍總冠軍（總教練）</Eyebrow>} />
      <StaffChampionshipsSection data={d.staff_championships}
        heading={<Eyebrow className="mb-3">教練團奪冠</Eyebrow>} />
      <section className="mb-8">
        <Eyebrow className="mb-3">生涯歷程</Eyebrow>
        <DataTable columns={cols} rows={d.history} rowKey={(r, i) => `${r.from_year}-${r.to_year}-${r.team_raw}-${i}`} dense
          emptyText="無生涯歷程紀錄" />
        {historyNeedsReview && (
          <p className="mt-2 text-xs text-faint">
            標「待查」的列來自台灣棒球維基館，未能以出生日期核對身分（同名者可能混入），尚待人工複查。
          </p>
        )}
      </section>
    </div>
  );
}

function UmpireView({ d }: { d: UmpData }) {
  const dist = d.distribution;
  const tracked = Number(dist.tracked_games) || 0;
  const pos: [string, number][] = [
    ["主審", d.positions.head], ["一壘", d.positions.first], ["二壘", d.positions.second],
    ["三壘", d.positions.third], ["外線", d.positions.lines],
  ];
  const gcols: Column<UmpData["recent_games"][number]>[] = [
    { header: "日期", cell: (r) => r.game_date, nowrap: true },
    {
      header: "對戰", nowrap: true, className: "font-sans",
      cell: (r) => (
        <span className="flex items-center gap-1.5">
          <TeamLogo code={r.away_team_code} name={r.away_team_name} size={15} />
          <span className="font-mono tabular-nums">{r.away_score}:{r.home_score}</span>
          <TeamLogo code={r.home_team_code} name={r.home_team_name} size={15} />
          <span className="text-xs text-faint">{r.venue ?? ""}</span>
        </span>
      ),
    },
    {
      header: "判決分布", align: "right",
      cell: (r) => (r.called > 0
        ? <Link href={`/games/${r.game_sno}?tab=umpire&year=${d.season}`} className="text-accent hover:underline">看單場 →</Link>
        : <span className="text-faint">無追蹤</span>),
    },
  ];
  return (
    <div>
      <header className="mb-6">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-[24px] font-bold leading-tight tracking-[0.04em] text-ink md:text-[26px]">{d.name}</h1>
          <span className="rounded-full bg-surface-2 px-2.5 py-1 text-xs font-semibold text-muted">裁判 · {d.season} 球季</span>
        </div>
        <p className="mt-1.5 text-sm text-muted">好壞球判決分布為描述性推算（TrackMan 逐球），僅涵蓋有設備場次；非評判、非官方。</p>
      </header>
      <section className="mb-8 grid gap-4 lg:grid-cols-2">
        <Card>
          <Eyebrow className="mb-3">執法場次（{d.season}）</Eyebrow>
          <div className="grid grid-cols-5 gap-2">
            {pos.map(([l, v]) => <StatTile key={l} label={l} value={String(v)} />)}
          </div>
        </Card>
        <Card>
          <Eyebrow className="mb-3">主審判決分布 <span className="font-normal normal-case text-faint">（{tracked} 場追蹤 · {dist.called} 球）</span></Eyebrow>
          {tracked > 0 ? (
            <>
              <div className="grid grid-cols-3 gap-2">
                <StatTile label="判決球數" value={String(dist.called)} />
                <StatTile label="判好球" value={String(dist.called_strikes)} />
                <StatTile label="判壞球" value={String(dist.called_balls)} />
              </div>
              <p className="mt-2 text-[11px] text-faint">
                中性計數（僅有 TrackMan 設備的場次），非準確率、非評判。
                {tracked < 5 && ` 追蹤樣本僅 ${tracked} 場，涵蓋有限。`}
              </p>
            </>
          ) : (
            <EmptyState>本季無 TrackMan 追蹤場次，無判決分布資料。</EmptyState>
          )}
        </Card>
      </section>
      <section className="mb-8">
        <Eyebrow className="mb-3">近期主審場次</Eyebrow>
        <DataTable columns={gcols} rows={d.recent_games} rowKey={(r) => r.game_sno} dense
          emptyText="本季無主審場次" />
      </section>
    </div>
  );
}

export default function PersonPage() {
  const { kind, name } = useParams<{ kind: string; name: string }>();
  const decoded = decodeURIComponent(name);
  const [coach, setCoach] = useState<CoachData | null>(null);
  const [ump, setUmp] = useState<UmpData | null>(null);
  const [err, setErr] = useState(false);

  useEffect(() => {
    setCoach(null); setUmp(null); setErr(false);
    if (kind === "coach") {
      clientGet<CoachData>(`/api/v1/people/coach/${encodeURIComponent(decoded)}`)
        .then(setCoach).catch(() => setErr(true));
    } else if (kind === "umpire") {
      clientGet<UmpData>(`/api/v1/people/umpire/${encodeURIComponent(decoded)}`)
        .then(setUmp).catch(() => setErr(true));
    } else {
      setErr(true);
    }
  }, [kind, decoded]);

  if (err) return <EmptyState>查無此人（kind 僅支援 coach / umpire）。</EmptyState>;
  if (kind === "coach" && coach) {
    // #470：有教練團奪冠紀錄者（含退役純教練）也顯示個人頁；入口維持不變（D1）。
    // API 只回不屬於任何球員頁的列（已歸到球員頁者在此為 null），故此條件不會開啟有球員頁者的教練頁。
    if (!coach.roles.length && !coach.manager_eras.length && !coach.staff_championships?.items.length
      && !coach.farm_championships?.items.length) {
      return <EmptyState>查無此教練。</EmptyState>;
    }
    return <CoachView d={coach} />;
  }
  if (kind === "umpire" && ump) {
    const hasAny = Object.values(ump.positions).some((v) => Number(v) > 0);
    if (!hasAny) return <EmptyState>查無此裁判（本季無執法紀錄）。</EmptyState>;
    return <UmpireView d={ump} />;
  }
  return <EmptyState>載入中…</EmptyState>;
}
