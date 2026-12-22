import Link from "next/link";
import { StandingsSeries } from "@/components/playoffs/standings-series";
import { ENTITY_LINK_TEXT, SourceUnavailable, StatAbbr, TeamBadge, TeamLogo, divBg, prColor } from "@/components/ui";
import { DataTable, type Column } from "@/components/table";
import { StandingsTrend } from "@/components/standings-trend";
import { StandingsNav } from "./nav";
import { SectionTitle } from "@/components/postmark";
import { SeriesCard, displayTeamName, type SeriesSide } from "@/components/postseason-series";
import { PostseasonOverview } from "@/components/postseason-overview";
import { api } from "@/lib/api";
import { SKIPPED, dataOf, settle } from "@/lib/fetch-result";
import { seasonScope } from "@/lib/season-scope";
import type { OfficialStanding, OfficialStandingsResponse, SpecialRecord, WL } from "@/lib/api";
import { announcementFor } from "@/lib/postseason-announcement";
import { postseasonJourneyFromContext, type PostseasonJourney, type SeriesGame } from "@/lib/postseason-journey";
import { scheduleChanges, withScheduleChanges, type WithScheduleChanges } from "@/lib/daily-summary";
import { teamPageCode, teamShort } from "@/lib/teams";

export const dynamic = "force-dynamic";
export const metadata = { title: "戰績" };

const SEGS = [
  { v: 0, label: "全年" },
  { v: 1, label: "上半季" },
  { v: 2, label: "下半季" },
  { v: 3, label: "季後賽" },
];

// §4.3 C 定案：seg 項目隨 kind 動態——二軍無上下半季（賽制見 postseason-format-rules），
// 僅「全年／總冠軍（二軍總冠軍賽）」；當前 seg 失效時由頁面 fallback 回全年。
const segsFor = (kind: string) =>
  kind === "D" ? [{ v: 0, label: "全年" }, { v: 3, label: "總冠軍" }] : SEGS;

// 球隊徽章連到各隊獨立頁；改名/轉賣的歷史隊連到現役 franchise 頁；已解散隊不連
function LinkedTeam({ code, name }: { code: string; name: string }) {
  const tc = teamPageCode(code);
  const shown = displayTeamName(name);
  if (!tc) return <TeamBadge code={code} name={shown} />;
  // 保留外層 <Link> 的完整可點範圍（logo 仍可點進同頁），只把 ENTITY_LINK 的視覺
  // 套在名稱文字上（linkStyle，不自建 <a>）。§3.5 要的是「只有文字帶底線」，
  // 不是「只有文字可點」——iteration 0 誤把視覺規範當結構規範，經查核 F1 退回。
  return (
    <Link href={`/teams/${tc}`} className="group">
      <TeamBadge code={code} name={shown} linkStyle />
    </Link>
  );
}

// W-L 配對：依勝率上色（>.5 藍、<.5 紅），方便跨隊一覽
function WLCell({ p }: { p?: WL }) {
  if (!p) return <span className="text-faint">—</span>;
  const [w, l] = p;
  const tot = w + l;
  if (tot === 0) return <span className="text-faint">0-0</span>;
  const pct = w / tot;
  const cls = pct > 0.5 ? "text-up" : pct < 0.5 ? "text-down" : "text-muted";
  return <span className={cls}>{w}-{l}</span>;
}

// 正-負 數對（如 再見勝-被再見、橫掃-被橫掃、最大連勝-連敗）：好值綠、壞值紅，中性灰。
function NumPairCell({ good, bad }: { good: number; bad: number }) {
  if (!good && !bad) return <span className="text-faint">0-0</span>;
  return (
    <span className="tabular-nums">
      <span className={good > bad ? "text-up" : "text-muted"}>{good}</span>
      <span className="text-faint">-</span>
      <span className={bad > good ? "text-down" : "text-muted"}>{bad}</span>
    </span>
  );
}

// 特殊戰績跨隊對照（UX-SPECIAL-COMPARE1）：把高訊號隊級特殊戰績收成單一精簡表，
// 補回 UX-STANDINGS-FOCUS1 移出後的跨隊比較（不重現舊 8 張密表；細項留球隊頁）。
// 沿用 WLCell/NumPairCell 色階 → 「哪隊最會逆轉／再見」5 秒可讀。
// 跨隊比較表只需要隊碼與隊名；主戰績取不到時可改用其他成功來源的隊伍清單（#441）。
type TeamRow = Pick<OfficialStanding, "team_code" | "team_name">;

function SpecialCompareTable({ rows, sp }: { rows: TeamRow[]; sp: Map<string, SpecialRecord> }) {
  const columns: Column<TeamRow>[] = [
    { header: "球隊", cell: (t) => <LinkedTeam code={t.team_code} name={t.team_name} />, nowrap: true, className: "font-sans", sticky: true },
    { header: <span title="曾落後仍逆轉獲勝 - 曾領先卻被逆轉">逆轉 勝-被</span>, cell: (t) => <WLCell p={sp.get(t.team_code)?.comeback} />, nowrap: true },
    { header: <span title="最終局下半超前致勝 - 客場吞再見敗">再見 勝-被</span>, cell: (t) => { const s = sp.get(t.team_code); return <NumPairCell good={s?.walkoff ?? 0} bad={s?.walked_off ?? 0} />; }, nowrap: true },
    { header: <span title="最終分差 1 分的勝 - 敗">一分差</span>, cell: (t) => <WLCell p={sp.get(t.team_code)?.one_run} />, nowrap: true },
    { header: <span title="完封對手 - 被完封">完封 勝-被</span>, cell: (t) => <WLCell p={sp.get(t.team_code)?.shutout} />, nowrap: true },
    { header: <span title="本季最長連勝 - 最長連敗場數">最長 連勝-連敗</span>, cell: (t) => { const s = sp.get(t.team_code); return <NumPairCell good={s?.max_win_streak ?? 0} bad={s?.max_lose_streak ?? 0} />; }, nowrap: true },
    { header: <span title="三連戰橫掃(3-0) - 被橫掃(0-3)">橫掃 勝-被</span>, cell: (t) => { const s = sp.get(t.team_code); return <NumPairCell good={s?.sweeps ?? 0} bad={s?.swept ?? 0} />; }, nowrap: true },
  ];
  return (
    <section className="mb-6">
      <h3 className="mb-2 text-sm font-bold text-ink">
        特殊戰績對照
        <span className="ml-2 text-[11px] font-normal text-faint">高訊號隊級戰績跨隊比較；更多細項見各隊球隊頁</span>
      </h3>
      <DataTable columns={columns} rows={rows} rowKey={(t) => t.team_code} dense />
    </section>
  );
}

function MonthsTable({ rows, sp }: { rows: TeamRow[]; sp: Map<string, SpecialRecord> }) {
  const monthSet = new Set<number>();
  sp.forEach((s) => Object.keys(s.months).forEach((m) => monthSet.add(Number(m))));
  const months = [...monthSet].sort((a, b) => a - b);
  if (months.length === 0) return null;
  const columns: Column<TeamRow>[] = [
    { header: "球隊", cell: (t) => <LinkedTeam code={t.team_code} name={t.team_name} />, nowrap: true, className: "font-sans" },
    ...months.map((m) => ({
      header: `${m} 月`,
      cell: (t: TeamRow) => <WLCell p={sp.get(t.team_code)?.months[String(m)]} />,
      nowrap: true,
    })),
  ];
  return (
    <section className="mb-6">
      <h3 className="mb-2 text-sm font-bold text-ink">月份趨勢</h3>
      <DataTable columns={columns} rows={rows} rowKey={(t) => t.team_code} dense />
    </section>
  );
}

// H2H 「勝-和-敗」字串 → 勝率底色（無對戰不上色）
function h2hBg(rec: string | null | undefined): React.CSSProperties | undefined {
  if (!rec) return undefined;
  const [w, , l] = rec.split("-").map(Number);
  if (!Number.isFinite(w) || !Number.isFinite(l) || w + l === 0) return undefined;
  return { background: prColor((w / (w + l)) * 100).replace("rgb", "rgba").replace(")", ",0.3)") };
}

// 連勝/連敗標籤（資料格式 '勝3'/'敗3'）：綠連勝、紅連敗。取代獨立欄位，貼在隊名旁。
function StreakBadge({ streak }: { streak: string | null }) {
  if (!streak) return null;
  const win = streak.startsWith("勝");
  const lose = streak.startsWith("敗");
  const cls = win ? "text-up" : lose ? "text-down" : "text-muted";
  return <span className={`ml-1 text-xs font-bold tabular-nums ${cls}`}>{streak}</span>;
}

// 近十場（資料格式 'W-T-L'，如 '3-0-7'）：W-L 文字 + 勝率迷你條（數字不裸列）。
function L10({ s }: { s: string | null }) {
  if (!s) return <span className="text-faint">—</span>;
  const [w, , l] = s.split("-").map(Number);
  if (!Number.isFinite(w) || !Number.isFinite(l)) return <span className="text-faint">—</span>;
  const tot = w + l;
  const wpct = tot ? (w / tot) * 100 : 0;
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="tabular-nums text-muted">{w}-{l}</span>
      <span className="inline-block h-1.5 w-10 overflow-hidden rounded-full bg-down/30" aria-hidden>
        <span className="block h-full rounded-full bg-up" style={{ width: `${wpct}%` }} />
      </span>
    </span>
  );
}

// 戰績主表隊名格（手機用縮寫避免撐爆版面；桌機全名）＋連結各隊頁
function TeamNameCell({ code, name }: { code: string; name: string }) {
  const tc = teamPageCode(code);
  const shown = displayTeamName(name);
  // 底線只跟名稱文字，但整塊（含 logo）維持可點——外層 <Link> 不動，
  // 名稱文字改套 ENTITY_LINK_TEXT。未連結時不套底線。
  const nameSpans = (
    <>
      <span className="hidden font-medium lg:inline">{shown}</span>
      <span className="font-medium lg:hidden">{teamShort(code) || shown}</span>
    </>
  );
  const inner = (linked: boolean) => (
    <span className="inline-flex items-center gap-1.5">
      <TeamLogo code={code} name={name} size={20} decorative />
      {linked ? <span className={ENTITY_LINK_TEXT}>{nameSpans}</span> : nameSpans}
    </span>
  );
  // aria-label 保留全名，避免手機縮寫成為無障礙名稱。
  return tc
    ? <Link href={`/teams/${tc}`} className="group" aria-label={shown}>{inner(true)}</Link>
    : inner(false);
}

// 勝差欄（#218 戰績主表：排名、勝-和-敗、勝率、勝差、近十場）：領先隊寫「—」。
function gbText(gb: number | null): string {
  return gb ? gb.toFixed(1) : "—";
}

// 淘汰指數（魔術數字）是否已「點亮」：官方僅在賽季末段（剩餘場次逼近淘汰指數）才填值。
function elimActive(elim: string | null): boolean {
  if (!elim) return false;
  const s = elim.trim();
  return s !== "" && s !== "-" && s !== "—";
}

// 淘汰指數標籤（取代獨立欄）：官方值為 'E' 代表已淘汰 → 標「E」（紅）；數字則為魔術數字 → 標「M{n}」（琥珀）。
function ElimTag({ elim }: { elim: string | null }) {
  if (!elimActive(elim)) return null;
  const eliminated = elim!.trim().toUpperCase() === "E";
  if (eliminated) {
    return (
      <span
        className="pm-st pm-st--hold pm-st--sm"
        title="已淘汰：本區間無法取得季後賽資格"
      >
        E
      </span>
    );
  }
  return (
    <span
      className="pm-tag font-bold tabular-nums !text-ink"
      title="魔術數字（M）：再拿下幾場即確保晉級"
    >
      M{elim}
    </span>
  );
}

// 戰績細項：主客場（團隊攻守回主戰績表，便於快速判讀）。
function TeamStatsTable({ rows }: { rows: OfficialStanding[] }) {
  const columns: Column<OfficialStanding>[] = [
    { header: "球隊", cell: (t) => <LinkedTeam code={t.team_code} name={t.team_name} />, nowrap: true, className: "font-sans" },
    { header: "主場", cell: (t) => <span className="text-muted">{t.home_record ?? "—"}</span>, nowrap: true },
    { header: "客場", cell: (t) => <span className="text-muted">{t.away_record ?? "—"}</span>, nowrap: true },
  ];
  return (
    <section className="mb-6">
      <h3 className="mb-2 text-sm font-bold tracking-[0.04em] text-ink">主客場</h3>
      <DataTable columns={columns} rows={rows} rowKey={(t) => t.team_code} dense />
    </section>
  );
}

// 對戰各隊 H2H 矩陣：自主戰績表移出（原本塞在主表使窄螢幕水平爆版），改於進階展開呈現。
// 首欄 sticky，橫向捲動時鎖住隊名。
function H2HTable({ rows }: { rows: OfficialStanding[] }) {
  const columns: Column<OfficialStanding>[] = [
    { header: "球隊", cell: (t) => <LinkedTeam code={t.team_code} name={t.team_name} />, nowrap: true, className: "font-sans", sticky: true },
    ...rows.map((col) => ({
      header: <span className="inline-flex flex-col items-center" title={`對 ${col.team_name}`}><TeamLogo code={col.team_code} name={col.team_name} size={20} decorative /></span>,
      cell: (t: OfficialStanding) => col.team_code === t.team_code ? <span className="text-faint">—</span> : (t.h2h?.[col.team_code] ?? "—"),
      cellStyle: (t: OfficialStanding) => col.team_code === t.team_code ? undefined : h2hBg(t.h2h?.[col.team_code]),
      align: "center" as const,
      nowrap: true,
    })),
  ];
  return (
    <section className="mb-6">
      <h3 className="mb-2 text-sm font-bold tracking-[0.04em] text-ink">對戰各隊</h3>
      <DataTable columns={columns} rows={rows} rowKey={(t) => t.team_code} dense />
    </section>
  );
}

// ── 季後賽 bracket（淘汰賽專屬圖表；規則見 memory postseason-format-rules / 聯盟規章 60-63）──
type PostSeries = {
  kind_code: string; kind_name: string;
  team1_code: string; team1_name: string; team1_wins: number;
  team2_code: string; team2_name: string; team2_wins: number;
  games?: SeriesGame[];
};

function PostseasonBracket({ isCurrent, h0, h1, h2, series, journey, activeSeries, seedsUnavailable = false }: {
  isCurrent: boolean;
  /** #441：半季／全年戰績取不到。已有實際系列資料時照常呈現系列，只少種子標記（頁面另行標示）。 */
  seedsUnavailable?: boolean;
  h0: OfficialStandingsResponse | null;
  h1: OfficialStandingsResponse | null;
  h2: OfficialStandingsResponse | null;
  series: PostSeries[];
  /** 當季且有官方公告時的共用旅程模型（#237）；其他年份為 null，走原路徑。帶官方賽程異動見 #268 B2。 */
  journey: WithScheduleChanges<PostseasonJourney> | null;
  /** 當季季後總覽的系列分頁（網址 `ps=E|C`）；其他年份不用。 */
  activeSeries?: string;
}) {
  const full = h0?.items ?? [];
  const nameMap = new Map<string, string>();
  for (const t of full) nameMap.set(t.team_code, t.team_name);
  for (const t of h1?.items ?? []) nameMap.set(t.team_code, t.team_name);
  for (const t of h2?.items ?? []) nameMap.set(t.team_code, t.team_name);
  const nameOf = (c: string | null) => (c ? nameMap.get(c) ?? c : "");
  const pct = new Map(full.map((t) => [t.team_code, t.win_pct ?? 0]));

  const h1c = h1?.half?.champion_code ?? h1?.items?.[0]?.team_code ?? null;
  const h2c = h2?.half?.champion_code ?? h2?.items?.[0]?.team_code ?? null;
  const h1Clinched = !!h1?.half?.champion_code;
  const h2Clinched = !!h2?.half?.champion_code;
  const projected = isCurrent || !h1Clinched || !h2Clinched;
  const sameChamp = h1c === h2c;
  const rankOf = new Map(full.map((t, i) => [t.team_code, i + 1]));
  const seedLabel = (code: string | null): string => {
    if (!code) return "";
    if (sameChamp && code === h1c) return "上下半季雙冠";
    if (code === h1c) return "上半季冠軍";
    if (code === h2c) return "下半季冠軍";
    const r = rankOf.get(code);
    return r ? `全年 #${r}` : "";
  };
  // 當季有官方公告：組合與讓勝已定，不再稱「形勢預測」；讓勝固定歸公告指定隊（#237）。
  if (journey) {
    const wild = (code: string | null) => {
      if (!code) return "";
      const base = seedLabel(code);
      return code === h1c || code === h2c ? base : base ? `外卡・${base}` : "外卡";
    };
    return <PostseasonOverview journey={journey} nameOf={nameOf} seedOf={wild} active={activeSeries} />;
  }
  if ((!h1c || !h2c || full.length < 3) && !(seedsUnavailable && series.length > 0)) {
    return <p className="text-sm text-faint">此年度尚無季後賽資料（半季冠軍未產生）。</p>;
  }
  const totalGames = series.reduce((n, s) => n + (s.games?.length ?? 0), 0);
  if (!isCurrent && totalGames === 0) {
    return <p className="text-sm text-faint">此年度無季後賽對戰資料（可能由半季冠軍直接封王，或當年無此賽制）。</p>;
  }
  const heading = (
    <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h2 className="text-xl font-bold tracking-[0.04em] text-ink">季後賽</h2>
      {projected ? (
        <span className="pm-st pm-st--sample">形勢預測・未定案</span>
      ) : (
        <span className="text-[12.5px] text-muted">依實際對戰結果</span>
      )}
    </div>
  );

  // ── 歷史年：依實際存在的系列（E/C）與參賽隊呈現，不用現行規則反推 ──
  // 季後挑戰賽 2022 起才對「不同半季冠軍」實施；更早的不同冠軍年由兩半季冠軍直接打台灣大賽。
  if (series.length > 0) {
    const chal = series.find((s) => s.kind_code === "E");
    const tw = series.find((s) => s.kind_code === "C");
    // 讓一勝由資料反推：勝隊 game 勝場＝需求−1 → 該隊曾先勝 1 場（跨賽制皆準）。
    const build = (s: PostSeries, needed: number): { a: SeriesSide; b: SeriesSide } => {
      const winnerGW = Math.max(s.team1_wins, s.team2_wins);
      const winner = s.team1_wins > s.team2_wins ? s.team1_code : s.team2_wins > s.team1_wins ? s.team2_code : null;
      const handicapCode = winner && winnerGW === needed - 1 ? winner : null;
      const label = (code: string, oppCode: string): string => {
        const inChal = !!chal && (chal.team1_code === code || chal.team2_code === code);
        const bye = s.kind_code === "C" && !!chal && (code === h1c || code === h2c) && !inChal;
        let base: string;
        if (sameChamp && code === h1c) base = "上下半季雙冠";
        else if (code === h1c) base = "上半季冠軍";
        else if (code === h2c) base = "下半季冠軍";
        else {
          const r = rankOf.get(code);
          // 現行制挑戰賽＝半季冠軍 vs 外卡：僅當對手是半季冠軍時才標「外卡」，否則單純以全年名次示之。
          const oppIsChamp = oppCode === h1c || oppCode === h2c;
          base = s.kind_code === "E" && oppIsChamp
            ? (r ? `外卡・全年 #${r}` : "外卡")
            : (r ? `全年 #${r}` : "");
        }
        return bye ? (base ? `${base}・直接晉級` : "直接晉級") : base;
      };
      return {
        a: { code: s.team1_code, seed: label(s.team1_code, s.team2_code), handicap: s.team1_code === handicapCode },
        b: { code: s.team2_code, seed: label(s.team2_code, s.team1_code), handicap: s.team2_code === handicapCode },
      };
    };
    const chalSides = chal ? build(chal, 3) : null;
    const twSides = tw ? build(tw, 4) : null;
    return (
      <section>
        {heading}
        {chal && tw && chalSides && twSides ? (
          <div className="grid items-center gap-4 lg:grid-cols-[minmax(0,1fr)_2.5rem_minmax(0,1fr)]">
            <SeriesCard title="季後挑戰賽" format="5 戰 3 勝" sideA={chalSides.a} sideB={chalSides.b} games={chal.games ?? []} needed={3} nameOf={nameOf} />
            <div className="hidden items-center justify-center text-2xl text-faint lg:flex" aria-hidden>→</div>
            <SeriesCard title="台灣大賽" format="7 戰 4 勝" sideA={twSides.a} sideB={twSides.b} games={tw.games ?? []} needed={4} crownWinner nameOf={nameOf} />
          </div>
        ) : (
          <div className="lg:max-w-xl">
            {tw && twSides && <SeriesCard title="台灣大賽" format="7 戰 4 勝" sideA={twSides.a} sideB={twSides.b} games={tw.games ?? []} needed={4} crownWinner nameOf={nameOf} />}
            {chal && !tw && chalSides && <SeriesCard title="季後挑戰賽" format="5 戰 3 勝" sideA={chalSides.a} sideB={chalSides.b} games={chal.games ?? []} needed={3} nameOf={nameOf} />}
          </div>
        )}
        <p className="mt-3 text-xs leading-relaxed text-muted">
          {chal
            ? "季後挑戰賽勝隊晉級台灣大賽。"
            : "此年度由上、下半季冠軍直接進行台灣大賽（該賽季無季後挑戰賽）。"}
          {" "}表內數字為各場得分、勝方加粗；「讓」欄為依規則先勝 1 場（已計入大比分）。
        </p>
      </section>
    );
  }

  // 上方守衛已保證走到這裡時半季冠軍皆有值（seedsUnavailable 只放行有系列資料的歷史路徑）。
  if (!h1c || !h2c) return null;
  // ── 當季進行中（尚無對戰資料）：依現行制（2022+）預測 bracket 席位 ──
  let byeCode: string, challHomeCode: string | null, challAwayCode: string | null;
  let handicapSlot: "challenge" | "taiwan";
  if (sameChamp) {
    byeCode = h1c;
    const others = full.filter((t) => t.team_code !== byeCode);
    challHomeCode = others[0]?.team_code ?? null;
    challAwayCode = others[1]?.team_code ?? null;
    handicapSlot = "taiwan";
  } else {
    const higherIsH1 = (pct.get(h1c) ?? 0) >= (pct.get(h2c) ?? 0);
    byeCode = higherIsH1 ? h1c : h2c;
    challHomeCode = higherIsH1 ? h2c : h1c;
    challAwayCode = full.find((t) => t.team_code !== h1c && t.team_code !== h2c)?.team_code ?? null;
    handicapSlot = "challenge";
  }
  const sideChallHome: SeriesSide = { code: challHomeCode, seed: seedLabel(challHomeCode), handicap: handicapSlot === "challenge" };
  const sideChallAway: SeriesSide = { code: challAwayCode, seed: challAwayCode ? `外卡・${seedLabel(challAwayCode)}` : "外卡", handicap: false };
  const sideBye: SeriesSide = { code: byeCode, seed: `${seedLabel(byeCode)}・直接晉級`, handicap: handicapSlot === "taiwan" };
  const sideTwOpp: SeriesSide = { code: null, seed: "挑戰賽勝隊", handicap: false };
  return (
    <section>
      {heading}
      <div className="grid items-center gap-4 lg:grid-cols-[minmax(0,1fr)_2.5rem_minmax(0,1fr)]">
        <SeriesCard title="季後挑戰賽" format="5 戰 3 勝" sideA={sideChallHome} sideB={sideChallAway} games={[]} needed={3} nameOf={nameOf} />
        <div className="hidden items-center justify-center text-2xl text-faint lg:flex" aria-hidden>→</div>
        <SeriesCard title="台灣大賽" format="7 戰 4 勝" sideA={sideBye} sideB={sideTwOpp} games={[]} needed={4} crownWinner nameOf={nameOf} />
      </div>
      <p className="mt-3 text-xs leading-relaxed text-muted">
        現行制（2022 起）：
        {sameChamp
          ? "同隊包辦上下半季 → 全年 #2、#3 打挑戰賽，勝隊與雙冠隊爭冠（雙冠隊先勝 1 場）。"
          : "全年勝率較高的半季冠軍直接晉級台灣大賽；較低者與外卡打挑戰賽並先勝 1 場。"}
        （聯盟規章第 60–63 條）
      </p>
    </section>
  );
}

// 二軍季後賽＝單一「二軍總冠軍賽」系列（無半季/挑戰賽）；用同一 SeriesCard 計分表呈現。
function FarmChampion({ isCurrent, series, standings }: {
  isCurrent: boolean; series: PostSeries[]; standings: OfficialStanding[];
}) {
  const champ = series.find((s) => s.kind_code === "F");
  if (!champ) {
    return <p className="text-sm text-faint">{isCurrent ? "本季二軍總冠軍賽尚未進行。" : "此年度無二軍總冠軍賽對戰資料。"}</p>;
  }
  const nameMap = new Map(standings.map((t) => [t.team_code, t.team_name]));
  const rankOf = new Map(standings.map((t, i) => [t.team_code, i + 1]));
  const nameOf = (c: string | null) => (c ? nameMap.get(c) ?? c : "");
  const seed = (code: string) => { const r = rankOf.get(code); return r ? `全年 #${r}` : ""; };
  // 賽制逐年不同（五/七戰）→ 由勝隊勝場反推所需勝場（系列已完成，勝隊勝場＝門檻）。
  const needed = Math.max(champ.team1_wins, champ.team2_wins);
  return (
    <section>
      <div className="mb-3 flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h2 className="text-xl font-bold tracking-[0.04em] text-ink">二軍總冠軍賽</h2>
        <span className="text-[12.5px] text-muted">依實際對戰結果</span>
      </div>
      <div className="lg:max-w-xl">
        <SeriesCard
          title="二軍總冠軍賽"
          format={`${needed * 2 - 1} 戰 ${needed} 勝`}
          sideA={{ code: champ.team1_code, seed: seed(champ.team1_code), handicap: false }}
          sideB={{ code: champ.team2_code, seed: seed(champ.team2_code), handicap: false }}
          games={champ.games ?? []}
          needed={needed}
          crownWinner
          nameOf={nameOf}
        />
      </div>
    </section>
  );
}

export default async function Standings({ searchParams }: { searchParams: Promise<{ seg?: string; year?: string; kind?: string; ps?: string }> }) {
  const { seg = "0", year: yearParam, kind: kindParam, ps } = await searchParams;
  const kind = kindParam === "D" ? "D" : "A";
  const isMinor = kind === "D";
  // 分頁列：一軍＝全年/上半季/下半季/季後賽；二軍無半季/挑戰賽，只有全年＋總冠軍。
  // URL 上的 seg 若不在當前 kind 的有效項目（如二軍 seg=1），fallback 回全年（§4.3 C）。
  const segTabs = segsFor(kind);
  const rawSeg = Number(seg) || 0;
  const segCode = segTabs.some((s) => s.v === rawSeg) ? rawSeg : 0;
  // #441：所有來源各自 settle，只降級依賴失敗來源的區塊。年度清單取不到時，未指定年份就省略 season
  // 讓端點回正式預設年（不以主機年份冒充當季、不把未知當成歷年），選單處標示暫時無法取得。
  const scope = seasonScope(await settle(api.seasons(kind)), yearParam);
  const { years, currentYear } = scope;
  // 一軍季後頁只需正式系列比分；一般戰績與二軍仍使用原有取數分支。
  if (!isMinor && segCode === 3) {
    const summaryR = await settle(api.postseasonSummary(scope.selectedYear ?? undefined, kind, { live: true }));
    const year = scope.selectedYear ?? (summaryR.ok ? summaryR.data.season : null);
    return <div><header className="mb-4"><SectionTitle as="h1" date={year ?? undefined}>季後賽戰績</SectionTitle></header>
      <StandingsNav kind={kind} years={years} selectedYear={year ?? 0} currentYear={currentYear} seg={segCode} segs={segTabs}>
        {summaryR.ok && year != null
          ? <StandingsSeries year={year} context={summaryR.data.series_context} />
          : <SourceUnavailable label="季後賽系列" className="py-8" />}
      </StandingsNav></div>;
  }
  // selectedYear 只在「年度清單取不到且網址未指定」時為 undefined：端點一律省略 season，取正式預設年。
  const selectedYear = scope.selectedYear ?? undefined;
  // 官方 rich view（半季冠軍判定/即時 OPS/近十場/連勝連敗）只在「一軍當季」；二軍與歷年皆由 games 即時算
  const useOfficial = !isMinor && scope.isCurrentYear;
  // 季後賽分頁（seg=3）：一軍＝挑戰賽/台灣大賽 bracket；二軍＝二軍總冠軍賽單一系列。
  const isPostseason = segCode === 3;
  // 季後賽為全年概念 → officialStandings 強制 seg=0（0/1/2 才是有效 season_code）。
  const effSeg = isPostseason ? 0 : segCode;
  // 半季資料（一軍專屬）：供 bracket 判半季冠軍 + 種子上色（含歷史年）。
  const needPlayoffData = !isMinor;
  // 進階展開的「月份趨勢」需 special-records（一軍；端點吃 season、由 games+scoreboard 即時算，
  // <2018 無 livelog 的類型自然退化為空）。對戰各隊/主客場來自 standings 本體，不另抓。
  const needAdvanced = !isMinor && !isPostseason;
  // 季後賽系列大比分：歷年有結果、或當季開了季後賽分頁；一軍抓 E/C、二軍抓 F。
  // 年度未知時無從判斷是否為歷年（#441）：只在季後賽分頁取，⛔ 不把未知當成歷年。
  const needPostseasonSummary = (selectedYear != null && currentYear != null && selectedYear < currentYear) || isPostseason;
  // 當季一軍且有官方公告（#237）：季後總覽改用與首頁、日曆共用的旅程模型；
  // 另讀既有 calendar 端點取正式 E／C 場次（含未完賽）以建單場連結。歷史年份與二軍不變。
  const announcement = !isMinor && isPostseason && selectedYear != null && selectedYear === currentYear ? announcementFor(selectedYear) : null;
  // 旅程的兩個輸入不走跨請求快取，避免同一頁組到不同時間的快照（api.ts journeyGet）；歷史與二軍照舊快取。
  const live = { live: announcement !== null };
  const skip = Promise.resolve(SKIPPED);
  const [mainR, derivedR, specialR, trendR, h1R, h2R, h0R, postseasonR, calendarR, dailyR] = await Promise.all([
    settle(api.officialStandings(effSeg, useOfficial ? undefined : selectedYear, kind)),
    !isMinor ? settle(api.standings(selectedYear)) : skip,
    needAdvanced ? settle(api.specialRecords(selectedYear)) : skip,
    settle(api.standingsTrend(useOfficial ? undefined : selectedYear, kind, effSeg)),
    needPlayoffData ? settle(api.officialStandings(1, selectedYear, kind)) : skip,
    needPlayoffData ? settle(api.officialStandings(2, selectedYear, kind)) : skip,
    needPlayoffData ? settle(api.officialStandings(0, selectedYear, kind)) : skip,
    needPostseasonSummary ? settle(api.postseasonSummary(selectedYear, kind, live)) : skip,
    // calendar 失敗不擋季後總覽：旅程模型退回只用 summary 的完賽場（就近標示）。
    announcement ? settle(api.gamesCalendar(selectedYear, "A", live)) : skip,
    // #268 B2：與首頁同一支既有 daily summary（no-store），只取 coverage 的官方賽程異動；失敗就近標示，不擋頁。
    announcement ? settle(api.dailySummary()) : skip,
  ]);
  const main = dataOf(mainR);
  const season = main?.season ?? selectedYear;
  const items = main?.items ?? [];
  const half = main?.half;
  const derived = dataOf(derivedR);
  const special = dataOf(specialR);
  const trend = dataOf(trendR);
  const h1r = dataOf(h1R);
  const h2r = dataOf(h2R);
  const h0r = dataOf(h0R);
  const postseason = dataOf(postseasonR);
  const calendar = dataOf(calendarR);
  const daily = dataOf(dailyR);
  // 季後分頁（一軍）的對戰區需要三段戰績＋季後摘要；任一取不到就整區標示，不以殘缺資料推「形勢預測」。
  // 季後對戰區：系列比分來自季後摘要；半季／全年戰績只供種子標記。已有實際系列時種子缺了照常呈現系列（#441 審核同類修正），
  // 只有「摘要取不到」或「沒有系列、需要戰績推形勢」時才整區標示。
  const seedsUnavailable = !h0R.ok || !h1R.ok || !h2R.ok;
  const hasSeries = (postseason?.series.length ?? 0) > 0;
  const bracketUnavailable = !postseasonR.ok || (seedsUnavailable && !hasSeries);
  // 系列事實只讀 API 的 series_context（#283）；calendar 只供「本站賽果紀錄至」。
  const baseJourney = announcement && postseason && postseason.season === selectedYear
    ? postseasonJourneyFromContext(postseason.series_context, calendar?.items ?? null)
    : null;
  const journey = baseJourney && withScheduleChanges(baseJourney, scheduleChanges(daily, baseJourney.year));
  const hasPlayoffPanel = !!(h0r?.items?.length && h1r?.items?.length && h2r?.items?.length);
  const half1Champ = h1r?.half?.champion_code ?? null;
  const half2Champ = h2r?.half?.champion_code ?? null;
  // 年度總冠軍＝台灣大賽(C)／二軍總冠軍賽(F)系列的勝隊；僅歷年（有 postseason）才有值。
  const twSeries = (postseason?.series ?? []).find((s) => s.kind_code === "C" || s.kind_code === "F");
  const championCode = twSeries
    ? (twSeries.team1_wins > twSeries.team2_wins ? twSeries.team1_code : twSeries.team2_code)
    : null;
  // 季後賽系列大比分改由「季後賽」分頁的 bracket 呈現；隊名旁只留簡短種子章。
  // 團隊 OPS/ERA/WHIP 來自即時彙整端點，依 code 併入
  const adv = new Map((derived?.standings ?? []).map((d) => [d.code, d]));
  const sp = new Map((special?.items ?? []).map((s) => [s.team_code, s]));
  // 主戰績表發散上色比較基準（勝率與團隊攻守）
  const pcts = items.map((x) => x.win_pct);
  // 進階展開與走勢不依賴主戰績本身：主戰績取不到時，隊伍清單改取自團隊攻守或特殊戰績的成功回應（#441 審核 F1）。
  const teamRows: TeamRow[] = mainR.ok ? items
    : derived?.standings.length ? derived.standings.map((d) => ({ team_code: d.code, team_name: d.name }))
    : (special?.items ?? []).map((x) => ({ team_code: x.team_code, team_name: x.team_name }));
  const opsVals = teamRows.map((r) => adv.get(r.team_code)?.ops);
  const eraVals = teamRows.map((r) => adv.get(r.team_code)?.era);
  const whipVals = teamRows.map((r) => adv.get(r.team_code)?.whip);

  const levelLabel = isMinor ? "二軍" : "";
  const subtitle = isMinor ? `${levelLabel}戰績` : useOfficial ? "本季戰績" : "歷年戰績";

  // 走勢與進階展開（#441 審核 F1）：主戰績成功或失敗都要照常呈現，只依各自來源降級。
  const supportingBlocks = (
    <>
          {trend && trend.points.length > 0 && (
            <section className="mt-8">
              <h2 className="mb-1 text-xl font-bold tracking-[0.04em]">戰績走勢</h2>
              <div className="rounded-md p-4">
                <StandingsTrend teams={trend.teams} points={trend.points} names={trend.names} />
              </div>
            </section>
          )}
          {!trendR.ok && (
            <section className="mt-8">
              <h2 className="mb-1 text-xl font-bold tracking-[0.04em]">戰績走勢</h2>
              <SourceUnavailable label="戰績走勢" />
            </section>
          )}

          {/* 進階展開：把對戰各隊/主客場/月份收合，首屏聚焦競爭位置（§5.4）。
              原生 <details> 免 client island、SSR 友善、鍵盤可及。 */}
          <details className="mt-8 rounded-md bg-surface">
            <summary className="cursor-pointer select-none px-4 py-3 text-sm font-semibold text-ink marker:text-faint">
              進階展開：團隊攻守・對戰各隊・主客場{sp.size > 0 ? "・特殊戰績對照・月份趨勢" : ""}
            </summary>
            <div className="px-4 pt-2">
              {/* #218 戰績主表精簡：OPS／ERA／WHIP 移到展開區，發散色好／差語意不變 */}
              <section className="mb-6">
                <h3 className="mb-2 text-sm font-bold tracking-[0.04em] text-ink">團隊攻守</h3>
                {!derivedR.ok ? <SourceUnavailable label="團隊攻守" /> : (
                <DataTable
                  columns={[
                    { header: "球隊", cell: (t) => <LinkedTeam code={t.team_code} name={t.team_name} />, nowrap: true, className: "font-sans", sticky: true },
                    {
                      header: <StatAbbr abbr="OPS" />,
                      cell: (t) => { const v = adv.get(t.team_code)?.ops; return v == null ? "—" : v.toFixed(3).replace(/^0/, ""); },
                      cellStyle: (t) => divBg(adv.get(t.team_code)?.ops, opsVals), className: "text-ink", nowrap: true, align: "right",
                    },
                    {
                      header: <StatAbbr abbr="ERA" />,
                      cell: (t) => { const v = adv.get(t.team_code)?.era; return v == null ? "—" : v.toFixed(2); },
                      cellStyle: (t) => divBg(adv.get(t.team_code)?.era, eraVals, true), className: "text-ink", nowrap: true, align: "right",
                    },
                    {
                      header: <StatAbbr abbr="WHIP" />,
                      cell: (t) => { const v = adv.get(t.team_code)?.whip; return v == null ? "—" : v.toFixed(2); },
                      cellStyle: (t) => divBg(adv.get(t.team_code)?.whip, whipVals, true), className: "text-ink", nowrap: true, align: "right",
                    },
                  ] satisfies Column<TeamRow>[]}
                  rows={teamRows} rowKey={(t) => t.team_code} dense />
                )}
              </section>
              {/* 對戰各隊／主客場來自主戰績本身；主戰績取不到時已在上方標示，這裡不重複。 */}
              {mainR.ok && <H2HTable rows={items} />}
              {mainR.ok && <TeamStatsTable rows={items} />}
              {sp.size > 0 && <SpecialCompareTable rows={teamRows} sp={sp} />}
              {sp.size > 0 && <MonthsTable rows={teamRows} sp={sp} />}
              {!specialR.ok && <SourceUnavailable label="特殊戰績對照・月份趨勢" className="pb-4" />}
            </div>
          </details>

          {!isMinor && (
            <p className="mt-6 text-xs leading-relaxed text-muted">
              進階展開的「特殊戰績對照」列出高訊號隊級戰績跨隊比較；場地／賽況軌跡／對手先發／
              系列賽等更多細項，見各隊球隊頁（點上方球隊名進入）。
            </p>
          )}
    </>
  );

  return (
    <div>
      <header className="mb-4">
        <SectionTitle as="h1" date={season}>{subtitle}</SectionTitle>
      </header>

      {/* 一體式多軸導覽欄（§4.3 A2）：seg 主分頁帶＋kind/year 情境 controls（同列靠右；窄螢幕另列帶下方），
          以下內容接在同色 TabPanel 裡。
          特殊戰績（場地/比分型/逆轉/再見…）已移出：per-team 版見各隊球隊頁。 */}
      <StandingsNav kind={kind} years={years} selectedYear={selectedYear ?? season ?? 0} currentYear={currentYear} seg={segCode} segs={segTabs}>

      {/* 季後總覽的補充來源（#441）：月曆只供「本站賽果紀錄至」與單場連結、daily 只供官方賽程異動。 */}
      {isPostseason && journey && !calendarR.ok && <SourceUnavailable label="季後場次補充（賽果紀錄至、單場連結）" className="py-2" />}
      {isPostseason && journey && !dailyR.ok && <SourceUnavailable label="官方賽程異動核實" className="py-2" />}
      {isPostseason && !isMinor && (journey || hasSeries) && seedsUnavailable && <SourceUnavailable label="種子標記與隊名補充" className="py-2" />}
      {isPostseason && isMinor && postseasonR.ok && !mainR.ok && <SourceUnavailable label="種子標記" className="py-2" />}
      {!isPostseason && mainR.ok && !isMinor && (!h0R.ok || !h1R.ok || !h2R.ok) && segCode === 0 && (
        <SourceUnavailable label="半季冠軍標記" className="py-2" />
      )}
      {/* 總冠軍章需要季後摘要；摘要取不到，或年度清單取不到而無從判斷所選年是否已打完季後（不取以免把進行中系列當冠軍），都就近標示。 */}
      {!isPostseason && mainR.ok && segCode === 0
        && (!postseasonR.ok || (currentYear == null && selectedYear != null)) && (
        <SourceUnavailable label="年度總冠軍標記" className="py-2" />
      )}

      {isPostseason ? (
        isMinor ? (
          !postseasonR.ok
            ? <SourceUnavailable label="二軍總冠軍賽" className="py-8" />
            : <FarmChampion isCurrent={useOfficial} series={postseason?.series ?? []} standings={items} />
        ) : bracketUnavailable && !journey ? (
          <SourceUnavailable label="季後賽對戰" className="py-8" />
        ) : (
          <PostseasonBracket
            isCurrent={useOfficial}
            h0={h0r}
            h1={h1r}
            h2={h2r}
            series={postseason?.series ?? []}
            journey={journey}
            activeSeries={ps}
            seedsUnavailable={seedsUnavailable}
          />
        )
      ) : !mainR.ok ? (
        <>
          <SourceUnavailable label="戰績表" className="py-8" />
          {supportingBlocks}
        </>
      ) : items.length === 0 ? (
        <p className="text-sm text-faint">此區間尚無戰績（下半季可能未開始）。</p>
      ) : (
        <>
          <DataTable
            columns={[
              { header: "#", cell: (t) => <span className="text-faint">{t.rank}</span>, nowrap: true, className: "w-10" },
              {
                header: "球隊",
                cell: (t) => {
                  // 只留簡短的種子章（上冠/下冠）標記席位；系列大比分見「季後賽」分頁。
                  const playoffTags: string[] = [];
                  if (hasPlayoffPanel && segCode === 0) {
                    if (t.team_code === half1Champ) playoffTags.push("上冠");
                    if (t.team_code === half2Champ) playoffTags.push("下冠");
                  }
                  const isChampion = segCode === 0 && t.team_code === championCode;
                  return (
                    // 手機：標籤折到隊名下一行；桌機：隊名/標籤固定雙欄，讓標籤起點對齊。
                    <span className="grid grid-cols-1 items-start gap-0.5 md:grid-cols-[8.5rem_auto] md:items-center md:gap-1.5">
                      <span className="min-w-0">
                        <TeamNameCell code={t.team_code} name={t.team_name} />
                      </span>
                      <span className="inline-flex flex-wrap items-center gap-1 md:justify-start">
                        {/* #218：🏆👑 改文字身分標籤；連勝敗保留 up／down 語意色。 */}
                        {isChampion && (
                          <span title="年度總冠軍（台灣大賽勝隊）" className="pm-tag font-bold !text-ink">總冠軍</span>
                        )}
                        <StreakBadge streak={t.streak} />
                        <ElimTag elim={t.elim} />
                        {playoffTags.map((tag) => (
                          <span key={tag} className="pm-tag !text-ink">{tag}</span>
                        ))}
                        {t.is_champion && (
                          <span
                            title={`${SEGS.find((s) => s.v === segCode)?.label}冠軍${half?.finalized ? "" : "（提前封王）"}`}
                            className="pm-tag font-bold !text-ink"
                          >
                            {SEGS.find((s) => s.v === segCode)?.label}冠軍
                          </span>
                        )}
                      </span>
                    </span>
                  );
                },
                sticky: true,
                nowrap: true,
                className: "font-sans",
              },
              { header: "勝-和-敗", cell: (t) => `${t.w}-${t.t}-${t.l}`, nowrap: true },
              {
                header: "勝率",
                cell: (t) => <span className="font-medium text-ink">{t.win_pct != null ? t.win_pct.toFixed(3).replace(/^0/, "") : "—"}</span>,
                cellStyle: (t) => divBg(t.win_pct, pcts),
                nowrap: true,
              },
              { header: "勝差", cell: (t) => <span className="tabular-nums">{gbText(t.gb)}</span>, nowrap: true, align: "right" },
              ...(useOfficial ? [{ header: "近十場", cell: (t: OfficialStanding) => <L10 s={t.last10} />, nowrap: true }] : []),
            ] satisfies Column<OfficialStanding>[]}
            rows={items}
            rowKey={(t) => t.team_code}
            dense
          />
          {supportingBlocks}
        </>
      )}

      {(segCode === 1 || segCode === 2) && items.length > 0 && half && (
        <p className="mt-2 text-xs text-muted">
          {half.champion_code
            ? `${SEGS.find((s) => s.v === segCode)?.label}冠軍${half.finalized ? "已定案" : "勝場數已無人能追平，提前封王"}。半季冠軍取得季後賽資格；兩半季冠軍中全年勝率較高者直接晉級台灣大賽，另一隊與外卡打季後挑戰賽（同隊包辦上下半季則該隊直接晉級、由全年第 2、3 名爭挑戰賽）。`
            : "半季冠軍取得季後賽資格；本半季冠軍尚未產生（賽程進行中）。"}
        </p>
      )}
      </StandingsNav>
    </div>
  );
}
