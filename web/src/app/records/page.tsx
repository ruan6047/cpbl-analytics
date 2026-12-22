import Link from "next/link";
import { FarmChampionshipsTable } from "@/components/farm-championships";
import { DataTable, type Column } from "@/components/table";
import { ActivePill, GonePill, InfoDot, Notice, PlayerLink, SourceUnavailable, TeamBadge, TeamLogo } from "@/components/ui";
import { api } from "@/lib/api";
import { settle } from "@/lib/fetch-result";
import { teamFullName } from "@/lib/teams";
import { CareerLeaders } from "./career-leaders";
import { ChampionsPlayerTable, type ChampRow } from "./champions-player-table";
import { DynastyChart } from "./dynasty-chart";
import { SectionTabs } from "./section-tabs";

export const dynamic = "force-dynamic";
export const metadata = { title: "紀錄室" };

const f3 = (v: number | string | null) => (v == null ? "—" : Number(v).toFixed(3).replace(/^0/, ""));

type Records = Awaited<ReturnType<typeof api.records>>;
type Championships = Awaited<ReturnType<typeof api.championships>>;
type Franchises = Awaited<ReturnType<typeof api.franchises>>["items"];
type SeasonRec = { name: string; pid: string; year: number; val: number | string };
type CareerRec = { name: string; pid: string; val: number; active: boolean };
type Postseason = Awaited<ReturnType<typeof api.postseason>>["teams"][number];
type TeamRecord = Awaited<ReturnType<typeof api.teamRecords>>["records"][number];

type SeasonRow = { key: string; group: string; label: string; rec: SeasonRec; format?: "rate" };

function seasonRows(d: Records): SeasonRow[] {
  const defs: { group: string; key: string; label: string; rec?: SeasonRec[]; format?: "rate" }[] = [
    { group: "打者", key: "hr", label: "最多全壘打", rec: d.season_batting.hr },
    { group: "打者", key: "avg", label: "最高打擊率", rec: d.season_batting.avg, format: "rate" },
    { group: "打者", key: "rbi", label: "最多打點", rec: d.season_batting.rbi },
    { group: "打者", key: "sb", label: "最多盜壘", rec: d.season_batting.sb },
    { group: "投手", key: "w", label: "最多勝投", rec: d.season_pitching.w },
    { group: "投手", key: "sv", label: "最多救援", rec: d.season_pitching.sv },
    { group: "投手", key: "so", label: "最多三振", rec: d.season_pitching.so },
  ];
  return defs.flatMap((d) => d.rec?.[0] ? [{ key: `${d.group}-${d.key}`, group: d.group, label: d.label, rec: d.rec[0], format: d.format }] : []);
}


// 單季之最：打者／投手分開兩表（勿用「類別」欄把兩者黏在一起，語意不同看不清）。
const seasonColumns: Column<SeasonRow>[] = [
  { header: "紀錄", cell: (r) => r.label, sticky: true, nowrap: true, className: "font-sans font-medium text-ink" },
  { header: "球員", cell: (r) => <PlayerLink pid={r.rec.pid} name={r.rec.name} />, nowrap: true, className: "font-sans" },
  { header: "球季", cell: (r) => r.rec.year, align: "right", nowrap: true, className: "text-muted" },
  { header: "紀錄值", cell: (r) => r.format === "rate" ? f3(r.rec.val) : r.rec.val, align: "right", nowrap: true, className: "font-semibold text-accent" },
];

// 徽章色用當年隊名（nameMeta 全涵蓋含已解散隊）；季後賽表用短名故不補全名。
const teamRecordColumns: Column<TeamRecord>[] = [
  { header: "紀錄", cell: (r) => r.label, sticky: true, nowrap: true, className: "font-sans font-medium text-ink" },
  { header: "保持者", cell: (r) => <span className="inline-flex items-center gap-1.5 font-sans"><TeamLogo name={r.team} size={16} decorative /><span>{teamFullName(r.team)}</span></span>, nowrap: true },
  { header: "紀錄值", cell: (r) => <span className="font-bold text-accent">{r.value} <span className="text-[11px] font-normal text-muted">{r.unit}</span></span>, align: "right", nowrap: true },
  { header: "年度", cell: (r) => r.year, align: "right", nowrap: true, className: "text-muted" },
];

function PostseasonTeam({ name }: { name: string | null }) {
  if (!name) return null;
  return (
    <span className="inline-flex items-center gap-1.5">
      <TeamLogo name={name} size={16} decorative />
      <span>{name}</span>
    </span>
  );
}

const postseasonColumns: Column<Postseason>[] = [
  { header: "球團", cell: (r) => <PostseasonTeam name={r.team} />, sticky: true, nowrap: true, className: "font-sans font-medium text-ink" },
  { header: "亞軍", cell: (r) => r.runner_up, align: "right", nowrap: true, className: "font-semibold text-accent" },
  { header: "出賽", cell: (r) => `${r.appearances} 次`, align: "right", nowrap: true, className: "text-muted" },
  { header: "勝–敗", cell: (r) => `${r.w}–${r.l}`, align: "right", nowrap: true },
  { header: "勝率", cell: (r) => f3(r.win_pct), align: "right", nowrap: true, className: "font-semibold text-ink" },
  { header: "最長連霸", cell: (r) => r.streak >= 2 ? `${r.streak} 連霸（${r.streak_from}–${r.streak_to}）` : "—", nowrap: true, className: "text-muted" },
];

function FranchiseTable({ rows }: { rows: Franchises }) {
  const columns: Column<Franchises[number]>[] = [
    {
      header: "球團",
      // 外層 <Link> 與可點範圍維持原樣（logo 仍可點），底線只套名稱文字（linkStyle）。
      // 刻意**不**改用 `TeamBadge link`（會套 §9.3 的 isCurrentTeam gating）——本表含已解散
      // 球團（見「現況」欄 GonePill），而 teams/[code] 在有沿革資料時仍會渲染頁面
      // （`!team && eras.length === 0` 才 notFound），套 gating 會移除可用連結。
      // 查核者實測 /teams/ABB011、AFF011、AHH011、AII011 皆 HTTP 200，證實此判斷。
      cell: (r) => (
        <Link href={`/teams/${r.code}`} className="group font-medium">
          <TeamBadge code={r.code} name={r.name} linkStyle />
        </Link>
      ),
      sticky: true,
      nowrap: true,
      className: "font-sans",
    },
    { header: "現況", cell: (r) => r.active ? <ActivePill /> : <GonePill />, align: "center", nowrap: true, className: "font-sans" },
    { header: "年代", cell: (r) => `${r.from}–${r.to}`, align: "right", nowrap: true, className: "text-muted" },
    { header: "勝–和–敗", cell: (r) => `${r.w}–${r.t}–${r.l}`, align: "right", nowrap: true },
    { header: "勝率", cell: (r) => f3(r.win_pct), align: "right", nowrap: true, className: "font-semibold text-ink" },
    {
      header: "隊史沿革",
      cell: (r) => r.eras.map((e) => `${e.name}（${e.from}–${e.to}）`).join(" → "),
      nowrap: true,
      className: "font-sans text-muted",
    },
  ];
  return <DataTable columns={columns} rows={rows} rowKey={(r) => r.code} dense />;
}

export default async function RecordsPage() {
  // #441：五支來源各自 settle，任一失敗只降級依賴它的頁籤區塊；頁框與其他頁籤照常。
  // records → 生涯排行／單季之最；championships → 歷代總冠軍／個人冠軍榜；postseason → 季後賽紀錄；
  // teamRecords → 紀錄集錦；franchises → 歷代球隊，以及王朝榜的例行賽勝率欄與隊名補充。
  // farmChampionships → 二軍總冠軍（#471；與一軍冠軍分開的獨立來源）。
  const [dR, frR, chR, psR, trR, fcR] = await Promise.all([
    settle(api.records()), settle(api.franchises()), settle(api.championships()), settle(api.postseason()), settle(api.teamRecords()),
    settle(api.farmChampionships()),
  ]);
  const d = dR.ok ? dR.data : null;
  const fr = frR.ok ? frR.data : null;
  const ch = chR.ok ? chR.data : null;
  const seasons = d ? seasonRows(d) : [];
  const battingCareer = d && [
    { title: "生涯全壘打", rows: d.career_batting.hr },
    { title: "生涯安打", rows: d.career_batting.h },
    { title: "生涯打點", rows: d.career_batting.rbi },
    { title: "生涯打席", rows: d.career_batting.pa },
    { title: "生涯盜壘", rows: d.career_batting.sb },
  ];
  const pitchingCareer = d && [
    { title: "生涯勝投", rows: d.career_pitching.w },
    { title: "生涯三振", rows: d.career_pitching.so },
    { title: "生涯救援", rows: d.career_pitching.sv },
    { title: "生涯中繼", rows: d.career_pitching.hld },
    { title: "生涯局數", rows: d.career_pitching.ip },
  ];

  // 冠軍資料 coverage fail-closed：缺年時 API 不回傳 franchise/player_ranking，前端據此
  // 不呈現「歷史最多冠軍」累計結論（看板紅線：冠軍資料缺年不得公開歷史最多）。
  const covComplete = ch?.coverage.complete ?? false;
  const dynasties = ch?.franchise_ranking ?? [];
  const champPlayers = ch?.player_ranking ?? [];

  // 把奪冠年份解析成「當年隸屬球隊」徽章（含教練身分年份）。用**當年隊名**（era-accurate）：
  // 張泰山 2004/05 是興農牛奪冠（興農 franchise 今為富邦），顯示富邦是錯的；已解散隊
  // （三商虎/中信鯨）更沒有現役 franchise。依**當年隊碼**去重：同隊合併一枚，改過名的隊
  // （Lamigo→樂天桃猿 是不同碼）獨立列出。每枚帶自己的奪冠年份供 hover。
  const yearInfo = new Map((ch?.seasons ?? []).map((s) => [s.year, s]));
  const teamsOf = (years: number[]) => {
    const byCode = new Map<string, { code: string; name: string; years: number[] }>();
    for (const y of years) {
      const s = yearInfo.get(y);
      if (!s?.champion_team_code || !s.champion) continue;
      const e = byCode.get(s.champion_team_code);
      if (e) e.years.push(y);
      else byCode.set(s.champion_team_code, { code: s.champion_team_code, name: teamFullName(s.champion), years: [y] });
    }
    return [...byCode.values()].sort((a, b) => Math.min(...a.years) - Math.min(...b.years));
  };

  // 合併同一行：奪冠年份 + 狀態（現役/教練）皆相同的選手併成一列（如樂天/Lamigo 王朝
  // 群 7 冠現役球員）。champPlayers 已依 rk（冠軍次數 desc）排序，Map 保序 → 群仍由高到低。
  const champGroups = new Map<string, ChampRow>();
  for (const p of champPlayers) {
    const key = `${p.years.join(",")}|${p.active}|${p.is_manager}`;
    const g = champGroups.get(key);
    if (g) g.players.push({ pid: p.pid, name: p.name });
    else champGroups.set(key, {
      key, titles: p.titles, players: [{ pid: p.pid, name: p.name }],
      teams: teamsOf(p.years), active: p.active, isManager: p.is_manager,
    });
  }
  const champRows = [...champGroups.values()];

  // 例行賽勝率（全史 kind A）：現役球團依勝率排序，供王朝榜第三欄與冠軍分布對照。
  const regular = (fr?.items ?? [])
    .filter((t) => t.active)
    .map((t) => ({ code: t.code, name: t.name, win_pct: t.win_pct, w: t.w, l: t.l }))
    .sort((a, b) => (b.win_pct ?? 0) - (a.win_pct ?? 0));

  // 王朝榜隊名改用 franchise 全名（中信兄弟／統一7-ELEVEn獅…）；franchises 取不到時沿用冠軍回應自帶的隊名。
  const frName = new Map((fr?.items ?? []).map((t) => [t.code, t.name]));
  const dynastyRows = dynasties.map((r) => ({ ...r, team: frName.get(r.team_code) ?? r.team }));

  // 頁籤形式（UI 審 r7）：七大區改單層 tablist 一次看一區；區塊標題由頁籤承擔，
  // h2 轉 sr-only 保留語意。內容 server 一次備妥、切換不重打 API。
  const tabs = [
    {
      label: "歷代總冠軍",
      content: (
        <section aria-labelledby="dynasty">
          <h2 id="dynasty" className="sr-only">歷代總冠軍</h2>
          {!ch ? (
            <SourceUnavailable label="歷代總冠軍" />
          ) : covComplete && dynasties.length ? (
            <DynastyChart rows={dynastyRows} regular={regular} regularUnavailable={!fr} />
          ) : (
            <Notice>冠軍資料還沒補齊，暫不列累計排行。</Notice>
          )}
        </section>
      ),
    },
    {
      label: "二軍總冠軍",
      content: (
        <section aria-labelledby="farm-champions">
          {fcR.ok ? (
            <FarmChampionshipsTable data={fcR.data}
              heading={<h2 id="farm-champions" className="text-sm font-semibold text-ink">二軍歷年總冠軍</h2>} />
          ) : (
            <>
              <h2 id="farm-champions" className="sr-only">二軍歷年總冠軍</h2>
              <SourceUnavailable label="二軍總冠軍" />
            </>
          )}
        </section>
      ),
    },
    {
      label: "生涯排行",
      content: (
        <section aria-labelledby="career-records">
          <h2 id="career-records" className="sr-only">生涯排行</h2>
          {battingCareer && pitchingCareer
            ? <CareerLeaders batting={battingCareer} pitching={pitchingCareer} />
            : <SourceUnavailable label="生涯排行" />}
        </section>
      ),
    },
    {
      label: "季後賽紀錄",
      content: (
        <section aria-labelledby="postseason">
          <h2 id="postseason" className="sr-only">季後賽紀錄</h2>
          {psR.ok ? (
            <>
              <DataTable columns={postseasonColumns} rows={psR.data.teams} rowKey={(r) => r.team_code} dense />
              <p className="mt-2 text-[11px] text-faint">台灣大賽＋挑戰賽</p>
            </>
          ) : <SourceUnavailable label="季後賽紀錄" />}
        </section>
      ),
    },
    // 個人冠軍榜只在冠軍資料完整時出現；冠軍來源取不到時無從判斷，保留頁籤並標示暫時無法取得。
    ...(!ch || (covComplete && champPlayers.length > 0) ? [{
      label: "個人冠軍榜",
      content: (
        <section aria-labelledby="champ-players">
          <h2 id="champ-players" className="sr-only">個人冠軍次數榜</h2>
          {ch ? <ChampionsPlayerTable rows={champRows} /> : <SourceUnavailable label="個人冠軍榜" />}
        </section>
      ),
    }] : []),
    {
      label: "單季之最",
      content: (
        <section aria-labelledby="season-records">
          <h2 id="season-records" className="sr-only">單季之最</h2>
          {!d ? <SourceUnavailable label="單季之最" /> : (
          <div className="grid gap-4 lg:grid-cols-2">
            <div>
              <h3 className="mb-2 text-sm font-bold text-ink">打者紀錄</h3>
              <DataTable columns={seasonColumns} rows={seasons.filter((r) => r.group === "打者")} rowKey={(r) => r.key} dense />
            </div>
            <div>
              <h3 className="mb-2 text-sm font-bold text-ink">投手紀錄</h3>
              <DataTable columns={seasonColumns} rows={seasons.filter((r) => r.group === "投手")} rowKey={(r) => r.key} dense />
            </div>
          </div>
          )}
        </section>
      ),
    },
    {
      label: "紀錄集錦",
      content: (
        <section aria-labelledby="team-records">
          <h2 id="team-records" className="sr-only">例行賽紀錄集錦</h2>
          {trR.ok ? (
            <>
              <div className="mb-2 flex items-center gap-2 text-xs text-muted">
                <span>一軍例行賽全史</span>
                <InfoDot label="紀錄集錦說明" content="連勝、連敗、連續完封只算同一季；連勝、連敗遇和局中斷。" />
              </div>
              <DataTable columns={teamRecordColumns} rows={trR.data.records} rowKey={(r) => r.label} dense />
            </>
          ) : <SourceUnavailable label="紀錄集錦" />}
        </section>
      ),
    },
    {
      label: "歷代球隊",
      content: (
        <section aria-labelledby="franchise-history">
          <h2 id="franchise-history" className="sr-only">歷代球隊</h2>
          {fr ? <FranchiseTable rows={fr.items} /> : <SourceUnavailable label="歷代球隊" />}
        </section>
      ),
    },
  ];

  return (
    <div>
      <h1 className="mb-4 text-[24px] font-bold leading-tight tracking-[0.04em] text-ink md:text-[26px]">歷史紀錄室</h1>
      <SectionTabs label="紀錄分區" items={tabs} />
    </div>
  );
}
