import Link from "next/link";
import { notFound } from "next/navigation";
import { ActivePill, Card, EraBadge, SourceUnavailable, StatTile, TeamLogo } from "@/components/ui";
import { DataTable, type Column } from "@/components/table";
import { Tabs } from "@/components/tabs";
import { type FieldCells, type FieldPosition } from "@/components/field-diagram";
import type { Metadata } from "next";
import { RosterBoard, type RosterGroup } from "@/components/roster-board";
import { api } from "@/lib/api";
import { dataOf, notFoundResult, settle, unavailableCopy } from "@/lib/fetch-result";
import { isActiveTeam, pastStaffYear, teamSeasonYears } from "@/lib/team-season";
import { nameMeta, teamColor, teamName3 } from "@/lib/teams";
import { streakZh } from "@/lib/team-streak";
import { CoachGrid, GROUPS, ManagersTable, RetiredNumbers, RosterChips, RosterTable, f2, f3 } from "./parts";
import { TeamFocusSection } from "./focus-section";
import { TeamRecordsSection } from "./records-section";
import { TeamStaffSection } from "./staff-section";
import { TeamStyleSection } from "./style-section";
import { SEASON_GROUP, TeamTabs, type TeamGroup } from "./team-tabs";

export const dynamic = "force-dynamic";

export async function generateMetadata({ params }: { params: Promise<{ code: string }> }): Promise<Metadata> {
  const code = (await params).code;
  return { title: teamName3(code) ? `${teamName3(code)}｜球隊` : "球隊資料" };
}

// 攻守概覽 OPS/ERA/WHIP 由逐場 gamelog 聚合，僅 2018+ 有逐場個人資料（[[data-coverage-by-year]]）。
const MIN_SPLIT_YEAR = 2018;

/** 這三區只有全年資料（官方個人與特殊戰績沒有上下半季），切到半季時不跟著變。 */
function YearScope() {
  return <span className="ml-2 rounded bg-surface-2 px-1.5 py-0.5 align-middle text-[10px] font-medium tracking-normal text-muted">全年</span>;
}

export default async function TeamPage({ params, searchParams }: {
  params: Promise<{ code: string }>;
  searchParams: Promise<{ year?: string }>;
}) {
  const { code } = await params;
  const rawYear = Number((await searchParams).year) || undefined;

  // Hero＝當季身分橫幅（永遠當季）；賽季 tab 內容＝所選年度（UX-TEAM-SPLIT-SCOPE1）。
  // #441：每支來源各自 settle，只降級依賴它的區塊。當季戰績取不到時，隊史／名單等能獨立查詢的請求照發；
  // 當季型端點在年度未知時省略 season（取正式預設年），⛔ 不以主機年份冒充當季。
  const currentStdR = await settle(api.officialStandings(0));
  const currentStd = dataOf(currentStdR);
  const season = currentStd?.season ?? null;
  const year = season != null
    ? (rawYear && rawYear >= MIN_SPLIT_YEAR && rawYear <= season ? rawYear : season)
    : (rawYear && rawYear >= MIN_SPLIT_YEAR ? rawYear : null);
  const yearArg = year ?? undefined;
  const team = currentStd?.items.find((t) => t.team_code === code);
  // 現役與否：開幕日當天本季戰績榜是空的，不在榜上不等於已解散（#490，判準見 team-season.ts；不據此推任何戰績）。
  const isActive = isActiveTeam(code, { inStandings: !!team, standingsOk: currentStdR.ok });
  const staffYear = isActive ? pastStaffYear(year, season) : null;

  const [splitR, specialR, gamesR, calR, batR, pitR, fieldR, erasR, rosterR, derR, yearStdR, styleR, hotZoneR, pregameR, upcomingRecordsR, staffR] = await Promise.all([
    settle(api.teamSplit(yearArg)),
    settle(api.specialRecords(yearArg)),
    settle(api.gamesRecent(200)),         // 近日焦點：當季近期賽事
    settle(api.gamesCalendar()),          // 近日焦點：下一場未開打
    settle(api.battingLeaders("ops", { limit: 500, minPa: 0, year: yearArg })),
    settle(api.pitchingLeaders("ip", { limit: 500, minIp: 0, year: yearArg })),
    settle(api.fielding("g", { limit: 1000, season: yearArg })),
    settle(api.teamEras(code)),
    settle(api.teamPlayers(code)),
    settle(api.teamDer(code)),
    // 所選年即當季（或年度未知、同一支端點同一組參數）時沿用當季那份結果。
    year === season ? Promise.resolve(currentStdR) : settle(api.officialStandings(0, yearArg)),
    settle(api.teamStyle(code)),  // 球風（UX-TEAM-STYLE1）
    // 近日焦點・近期球員熱區（UX-TEAM-HOTZONE1）：一律當季（不帶 year），與「近日焦點＝當季近況」語意一致。
    settle(api.teamHotZone(code)),
    settle(api.outcomePregame(60)),  // 失敗時 NextGameCard 走 resolvePregameCard 的 fetchFailed 分支
    // 近日焦點・即將挑戰的紀錄（UX-TEAM-RECORDS1）：一律當季。
    settle(api.teamUpcomingRecords(code)),
    staffYear != null ? settle(api.teamStaff(code, staffYear)) : Promise.resolve(null),
  ]);
  const eras = dataOf(erasR);
  const roster = dataOf(rosterR);
  const yearStd = dataOf(yearStdR);
  const split = dataOf(splitR);
  const special = dataOf(specialR);
  const games = dataOf(gamesR);
  const cal = dataOf(calR);
  const bat = dataOf(batR);
  const pit = dataOf(pitR);
  const field = dataOf(fieldR);
  const der = dataOf(derR);
  const style = dataOf(styleR);
  const hotZone = dataOf(hotZoneR);
  const pregame = dataOf(pregameR);
  const upcomingRecords = dataOf(upcomingRecordsR);

  // 已解散球隊不在現役 standings，但仍有 franchise 隊史；只有「當季戰績成功且查無此隊」加上
  // 「隊史成功且為空（或明確 404）」才是不存在的證據（D2）。⛔ API 故障不轉 404。
  if (currentStdR.ok && !team && (erasR.ok ? erasR.data.eras.length === 0 : notFoundResult(erasR))) notFound();

  const yearTeam = yearStd?.items.find((t) => t.team_code === code);   // 賽季 tab 該年度隊資料
  const coaches = roster?.coaches ?? [];
  const managers = roster?.managers ?? [];
  const rst = roster?.roster ?? { first_batters: [], first_pitchers: [], farm: [] };
  const retired = roster?.retired ?? [];
  const eraList = eras?.eras ?? [];
  const lastEra = eraList[eraList.length - 1];
  const displayName = team?.team_name ?? lastEra?.name ?? (teamName3(code) || code);
  // 攻守概覽三範圍走同一 gamelog+games 聚合路徑（/api/v1/season/team-split）；名次同範圍內比。
  const teamN = split?.scopes[0]?.teams.length ?? 0;
  const derNow = der?.items.find((d) => d.year === (year ?? split?.season));
  // 年度選擇器可選年：2018–當季 ∩ 該 franchise 活躍年（依 eras 區間；含改名/回歸空窗）；現役隊一律含當季。降冪＝當季在前。
  // 當季或隊史取不到時無從列出（不憑空補年份），選擇器不顯示。
  const availableYears = season != null && eras
    ? teamSeasonYears(eraList, season, MIN_SPLIT_YEAR, isActive)
    : [];

  // 歷史/已解散隊：以隊名取 era-correct 隊色(如 三商虎 水藍)；現役 fallback 到 franchise 色。
  const _bd = nameMeta(displayName);
  const color = _bd.letter !== "?" ? _bd.color : teamColor(code);

  // 下一場（近日焦點用；由 <TeamFocusSection> 的對戰卡呈現，見下方 upcoming）。當季。
  const pad2 = (n: number) => String(n).padStart(2, "0");
  const now = new Date();
  const todayStr = `${now.getFullYear()}-${pad2(now.getMonth() + 1)}-${pad2(now.getDate())}`;
  const isTeamGame = (g: { home_team_code: string; away_team_code: string }) => g.home_team_code === code || g.away_team_code === code;
  const upcoming = isActive && cal ? cal.items
    .filter((g) => isTeamGame(g) && g.home_score + g.away_score === 0 && g.game_date >= todayStr)
    .sort((a, b) => a.game_date.localeCompare(b.game_date))[0] : undefined;
  const teamCompleted = isActive && games ? games.items
    .filter(isTeamGame)
    .sort((a, b) => b.game_date.localeCompare(a.game_date)) : [];
  // 近期賽事（近日焦點）：只放已完賽場次，固定 6 場。下一場已由對戰卡呈現，此處不再重複
  // 放一格「未開打」（原本 upcoming ? 5 : 6 是為了讓一格給它，UX-TEAM-FOCUS2 需求方回饋後移除）。
  const teamGames = teamCompleted.slice(0, 6);
  // Hero 近況：近 8 場勝負（舊→新，最新在右）。當季。
  const form = teamCompleted.slice(0, 8).map((g) => {
    const home = g.home_team_code === code;
    const us = home ? g.home_score : g.away_score;
    const them = home ? g.away_score : g.home_score;
    const opp = home ? g.away_team_name : g.home_team_name;
    return { r: us > them ? "W" : us === them ? "T" : "L", title: `${g.game_date.slice(5)} ${home ? "主" : "客"} vs ${opp} ${us}-${them}` };
  }).reverse();

  // ── 賽季 tab：主力選手（依所選年度該隊名稱過濾逐年排行）──
  // 該年戰績取不到且所選年即當季（含年度未知＝當季）時，以隊史最後一個時期的隊名過濾（#441 審核修訂輪 1 同類修正）。
  const yearName = yearTeam?.team_name ?? team?.team_name
    ?? (year == null || year === season ? lastEra?.name : undefined);
  const opponents = (yearStd?.items ?? []).filter((t) => t.team_code !== code);
  const POS_ZH_TO_FIELD: Record<string, FieldPosition> = {
    "左外野手": "LF", "中外野手": "CF", "右外野手": "RF",
    "三壘手": "3B", "游擊手": "SS", "二壘手": "2B", "一壘手": "1B", "捕手": "C",
  };
  const teamBat = yearName && bat ? bat.items.filter((b) => b.team === yearName) : [];
  const teamPit = yearName && pit ? pit.items.filter((p) => p.team === yearName) : [];
  const teamField = yearName && field ? field.items.filter((f) => f.team === yearName) : [];
  // 主力選手依「該年隊名」過濾個人排行；隊名來自該年戰績，取不到就無從過濾（#441 就地標示）。
  const lineupNameUnknown = !yearName && !yearStdR.ok;
  const opsPlusById = new Map(teamBat.map((b) => [b.player_id, b.ops_plus]));
  const opsSub = (id: string, fallback: string) => {
    const op = opsPlusById.get(id);
    return op != null ? `OPS+ ${op}` : fallback;
  };

  // 每人守備總出賽（判 DH 用）+ 各守位主力（守備出賽最多者）
  const fieldTotG = new Map<string, number>();
  for (const f of teamField) fieldTotG.set(f.player_id, (fieldTotG.get(f.player_id) ?? 0) + (f.g ?? 0));
  const byPos = new Map<FieldPosition, { id: string; name: string; g: number }>();
  for (const f of teamField) {
    const fp = POS_ZH_TO_FIELD[f.pos];
    if (!fp) continue;
    const g = f.g ?? 0;
    const cur = byPos.get(fp);
    if (!cur || g > cur.g) byPos.set(fp, { id: f.player_id, name: f.name ?? "—", g });
  }
  const lineupCells: FieldCells = {};
  for (const [fp, v] of byPos) lineupCells[fp] = { main: v.name, sub: opsSub(v.id, `${v.g} 場`), href: `/players/${v.id}` };
  const starterIds = new Set([...byPos.values()].map((v) => v.id));
  // 每人主守位（守備出賽最多的守位）→ 替補卡徽章；無守備者標「DH」
  const primaryPosById = new Map<string, string>();
  {
    const bestByPlayer = new Map<string, { pos: string; g: number }>();
    for (const f of teamField) {
      const fp = POS_ZH_TO_FIELD[f.pos];
      if (!fp) continue;
      const g = f.g ?? 0;
      const cur = bestByPlayer.get(f.player_id);
      if (!cur || g > cur.g) bestByPlayer.set(f.player_id, { pos: fp, g });
    }
    for (const [id, v] of bestByPlayer) primaryPosById.set(id, v.pos);
  }

  // 指定打擊：守備出賽≤打擊出賽半數（主要 DH）、打席最多者
  // 指定打擊與替補野手都由守備出賽推導；守備來源取不到時不推（否則會把先發野手誤列為 DH／替補），就地標示（#441）。
  const dh = !fieldR.ok ? undefined : teamBat
    .filter((b) => (b.pa ?? 0) >= 80 && (fieldTotG.get(b.player_id) ?? 0) * 2 <= (b.g ?? 0))
    .sort((a, b) => (b.pa ?? 0) - (a.pa ?? 0))[0];
  const dhCell = dh ? { main: dh.name ?? "—", sub: dh.ops_plus != null ? `OPS+ ${dh.ops_plus}` : `${dh.pa} 打席`, href: `/players/${dh.player_id}` } : null;

  // 主要替補：非各守位主力、非 DH，達 30 打席者，依打席取前 6
  const bench = !fieldR.ok ? [] : teamBat
    .filter((b) => !starterIds.has(b.player_id) && b.player_id !== dh?.player_id && (b.pa ?? 0) >= 30)
    .sort((a, b) => (b.pa ?? 0) - (a.pa ?? 0))
    .slice(0, 6);

  // 投手分工：先發（先發過半）／後援（救援>中繼）／中繼（其餘後援投手，依中繼場次）
  const isStarter = (p: typeof teamPit[number]) => (p.gs ?? 0) * 2 >= (p.g ?? 0) && (p.gs ?? 0) >= 1;
  const startersP = teamPit.filter(isStarter).sort((a, b) => (b.ip ?? 0) - (a.ip ?? 0)).slice(0, 5);
  const relievers = teamPit.filter((p) => !isStarter(p));
  const closers = relievers.filter((p) => (p.sv ?? 0) > (p.hld ?? 0)).sort((a, b) => (b.sv ?? 0) - (a.sv ?? 0)).slice(0, 3);
  const closerIds = new Set(closers.map((p) => p.player_id));
  const setup = relievers.filter((p) => !closerIds.has(p.player_id))
    .sort((a, b) => (b.hld ?? 0) - (a.hld ?? 0) || (b.g ?? 0) - (a.g ?? 0)).slice(0, 5);
  const eraPlusSub = (p: typeof teamPit[number]) => (p.era_plus != null ? `ERA+ ${p.era_plus}` : f2(p.era) ?? "—");
  const pitcherGroups = [
    { label: "先發投手", code: "SP", players: startersP },
    { label: "中繼投手", code: "RP", players: setup },
    { label: "後援投手", code: "CL", players: closers },
  ].filter((g) => g.players.length > 0);
  const rosterGroups: RosterGroup[] = [
    ...pitcherGroups.map((g) => ({
      label: g.label,
      cells: g.players.map((p) => ({ id: p.player_id, name: p.name, badge: g.code, stat: eraPlusSub(p) })),
    })),
    ...(bench.length > 0 ? [{
      label: "替補野手",
      divider: true,
      cells: bench.map((b) => ({
        id: b.player_id, name: b.name,
        badge: primaryPosById.get(b.player_id) ?? "DH",
        stat: b.ops_plus != null ? `OPS+ ${b.ops_plus}` : `${b.pa} 打席`,
      })),
    }] : []),
  ];

  const sp = special?.items.find((s) => s.team_code === code);
  const yearLabel = year == null || year === season ? "本季" : `${year} 年`;

  // ── 賽季 tab 的支撐區塊（攻守概覽以下；隨年度、不隨半季）：主力選手 / 對戰各隊 / 戰績分項 ──
  const seasonSupporting = isActive ? (
    // key：跨 RSC→client 邊界傳入 TeamTabs 的節點會被視為 list child，需 key 以免 React 警告。
    <div key="season-supporting" className="space-y-5">
      <section key="lineup">
        <h2 className="mb-3 text-xl font-bold tracking-[0.04em]">主力選手<YearScope /></h2>
        {lineupNameUnknown ? <SourceUnavailable label="主力選手" /> : (
          <>
            <RosterBoard fieldCells={lineupCells} designatedHitter={dhCell} groups={rosterGroups}
              caption={`${displayName}${yearLabel}各守位主力`}
              emptyField={!fieldR.ok ? unavailableCopy("守位主力、指定打擊與替補野手")
                : year == null || year >= 2025 ? "尚無守備資料。" : `${year} 年守備位置圖尚未提供（歷史守備待補）。`} />
            {!batR.ok && <SourceUnavailable label="打者主力（指定打擊、替補野手、OPS+）" className="py-2" />}
            {!pitR.ok && <SourceUnavailable label="投手主力" className="py-2" />}
          </>
        )}
      </section>

      {staffYear != null && staffR && <TeamStaffSection key="staff" data={dataOf(staffR)} year={staffYear} />}

      <section key="h2h">
        <h2 className="mb-3 text-xl font-bold tracking-[0.04em]">對戰各隊<YearScope /></h2>
        {!yearStdR.ok ? <SourceUnavailable label="對戰各隊" /> : (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {opponents.map((o) => (
            <Card key={o.team_code} teamColor={teamColor(o.team_code)} className="flex items-center gap-2 p-3">
              <TeamLogo code={o.team_code} size={22} />
              <span className="text-sm text-muted">{o.team_name}</span>
              <span className="ml-auto font-mono text-sm">{yearTeam?.h2h?.[o.team_code] ?? "—"}</span>
            </Card>
          ))}
        </div>
        )}
      </section>

      <section key="splits">
        <h2 className="mb-3 text-xl font-bold tracking-[0.04em]">戰績分項<YearScope /></h2>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Card teamColor={color} className="p-4">
            <div className="mb-2 text-sm font-semibold text-ink">主客場</div>
            {!yearStdR.ok ? <SourceUnavailable label="主客場戰績" className="py-2" /> : (
            <dl className="space-y-1.5">
              <div className="flex items-center justify-between text-sm">
                <dt className="text-muted">主場</dt>
                <dd className="font-mono tabular-nums">{yearTeam?.home_record ?? "—"}</dd>
              </div>
              <div className="flex items-center justify-between text-sm">
                <dt className="text-muted">客場</dt>
                <dd className="font-mono tabular-nums">{yearTeam?.away_record ?? "—"}</dd>
              </div>
            </dl>
            )}
          </Card>
          {!specialR.ok && (
            <Card teamColor={color} className="p-4">
              <div className="mb-2 text-sm font-semibold text-ink">特殊戰績</div>
              <SourceUnavailable label="特殊戰績分項" className="py-2" />
            </Card>
          )}
          {sp && GROUPS.map((grp) => (
            <Card key={grp.title} teamColor={color} className="p-4">
              <div className="mb-2 text-sm font-semibold text-ink">{grp.title}</div>
              <dl className="space-y-1.5">
                {grp.rows.map((r) => (
                  <div key={r.label} className="flex items-center justify-between text-sm">
                    <dt className="text-muted">{r.label}</dt>
                    <dd className="font-mono tabular-nums">{r.render(sp)}</dd>
                  </div>
                ))}
              </dl>
            </Card>
          ))}
        </div>
      </section>
    </div>
  ) : null;

  // ── 頂層群組（順序即頁籤順序，第一個為落地預設）：近日焦點 → 賽季 → 現役陣容 → 歷屆成員 → 隊史 ──
  const groups: TeamGroup[] = [];

  // 近期賽事（UX-TEAM-HOTZONE1 桌機不用捲軸改版）：不再另起整幅一列，改塞進
  // TeamFocusSection 右欄、疊在熱區卡下方——右欄裝了 INFO/hover 收斂後的熱區卡
  // 還有大量餘裕（實測右欄 252px vs 左欄「下一場＋即將挑戰的紀錄」562px），
  // 移進來完全落在既有餘裕內，不必再擠壓任何內容。
  //
  // 網格斷點原本 `sm:grid-cols-2 md:grid-cols-3 lg:grid-cols-6` 是為「這份清單
  // 佔頁面全寬」設計（viewport 斷點，同 RECORD_GRID 的陷阱）——搬進右欄後 lg
  // 仍會觸發卻只剩約半寬，6 欄會把每張比分卡片擠到不到 100px。改
  // `sm:grid-cols-2 lg:grid-cols-3`（上限 3 欄）：右欄實測寬度約 540px，
  // 3 欄每卡約 175px，logo+比分+日期還撐得開；手機 <640px 仍是原本的單欄。
  const recentGamesSection = !gamesR.ok ? (
    <section key="recent-games">
      <h2 className="mb-1 text-xl font-bold tracking-[0.04em]">近期賽事</h2>
      <SourceUnavailable label="近期賽事" />
    </section>
  ) : teamGames.length > 0 ? (
    <section key="recent-games">
      <h2 className="mb-3 text-xl font-bold tracking-[0.04em]">近期賽事</h2>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
        {teamGames.map((g) => {
          const [gy, gm, gd] = g.game_date.split("-").map(Number);
          const wd = "日一二三四五六"[new Date(gy, gm - 1, gd).getDay()];
          const winner = g.home_score !== g.away_score ? (g.home_score > g.away_score ? "home" : "away") : null;
          const scoreCls = (side: "away" | "home") =>
            `w-6 shrink-0 text-center font-mono text-lg tabular-nums ${winner === side ? "font-bold text-ink" : "text-muted"}`;
          return (
            <Link key={`${g.kind_code}-${g.game_sno}`} href={`/games/${g.game_sno}?kind=${g.kind_code}&year=${g.year}`}
              className="flex items-center gap-1.5 rounded-md bg-surface px-2 py-2 transition-colors hover:bg-surface-2">
              <TeamLogo code={g.away_team_code} name={g.away_team_name} size={26} />
              <span className={scoreCls("away")}>{g.away_score}</span>
              <div className="flex-1 text-center leading-tight">
                <div className="whitespace-nowrap font-mono text-xs text-faint tabular-nums">{g.game_date.slice(5)}</div>
                <div className="text-[10px] text-faint">（{wd}）</div>
              </div>
              <span className={scoreCls("home")}>{g.home_score}</span>
              <TeamLogo code={g.home_team_code} name={g.home_team_name} size={26} />
            </Link>
          );
        })}
      </div>
    </section>
  ) : null;

  if (isActive) {
    groups.push({ value: "focus", label: "近日焦點", content: (
      <div key="focus">
        <TeamFocusSection upcoming={upcoming} pregame={pregame} hotZone={hotZone}
          upcomingUnavailable={!calR.ok}
          records={<TeamRecordsSection data={upcomingRecords} unavailable={!upcomingRecordsR.ok} />} recentGames={recentGamesSection} />
      </div>
    ) });
  }

  // 賽季佔位：內容（攻守概覽＋半季子頁籤＋支撐區塊）由 TeamTabs 接手渲染。
  if (isActive) groups.push({ value: SEASON_GROUP, label: "賽季", content: null });

  // 球風：獨立頁籤（UX-TEAM-STYLE1，需求方 2026-07-27 裁定改獨立頁籤）。
  // 全年口徑：本群組無子頁籤，結構上不受賽季 group 的半季切換影響；季切換在頁籤內
  // client 端做（API 一次回全部季，不經 ?year= 重抓）。無 2018+ 資料（如已解散隊）不出頁籤。
  if (style && style.seasons.length > 0) {
    groups.push({ value: "style", label: "球風", content: (
      <TeamStyleSection key="style" data={style} defaultYear={year ?? style.seasons[style.seasons.length - 1]?.year} />
    ) });
  } else if (!styleR.ok && isActive) {
    // 現役隊一定有 2018+ 資料，來源取不到時保留頁籤並就地標示；已解散隊無從判斷是否適用，不憑空新增。
    groups.push({ value: "style", label: "球風", content: <SourceUnavailable key="style" label="球風" className="py-8" /> });
  }

  if (isActive && !rosterR.ok) {
    groups.push({ value: "roster", label: "現役陣容", content: <SourceUnavailable key="roster" label="現役陣容" className="py-8" /> });
  } else if (isActive && (rst.first_batters.length > 0 || rst.first_pitchers.length > 0 || rst.farm.length > 0 || coaches.length > 0)) {
    groups.push({ value: "roster", label: "現役陣容", content: (
      <div key="roster" className="space-y-8">
        {(rst.first_batters.length > 0 || rst.first_pitchers.length > 0 || rst.farm.length > 0) && (
          <section key="players">
            <h2 className="mb-3 text-xl font-bold tracking-[0.04em]">現役球員</h2>
            <div className="space-y-4">
              <RosterChips label="一軍打者" players={rst.first_batters} color={color} />
              <RosterChips label="一軍投手" players={rst.first_pitchers} color={color} />
              <RosterChips label="二軍" players={rst.farm} color={color} dim />
            </div>
          </section>
        )}
        <CoachGrid key="coaches" coaches={coaches} color={color} />
      </div>
    ) });
  }

  if (!roster) {
    groups.push({ value: "legends", label: "歷屆成員", content: <SourceUnavailable key="legends" label="歷屆成員" className="py-8" /> });
  } else if (roster.batters.length > 0 || roster.pitchers.length > 0 || managers.length > 0) {
    groups.push({ value: "legends", label: "歷屆成員", content: (
      <section key="legends">
        <h2 className="mb-1 text-xl font-bold tracking-[0.04em]">歷代成員</h2>
        <p className="mb-3 text-xs text-muted">含前身球隊</p>
        {(() => {
          const tabs = [] as { label: string; content: React.ReactNode }[];
          if (roster.batters.length) tabs.push({ label: `打者 (${roster.batters.length})`, content: (
            <RosterTable rows={roster.batters.map((p) => ({
              id: p.player_id, name: p.name, active: p.active, span: `${p.from}–${p.to}`,
              a: `${p.g} 場`, b: `${p.h} 安 ${p.hr} 轟` }))} cols={["球員", "年代", "出賽", "打擊"]} />
          ) });
          if (roster.pitchers.length) tabs.push({ label: `投手 (${roster.pitchers.length})`, content: (
            <RosterTable rows={roster.pitchers.map((p) => ({
              id: p.player_id, name: p.name, active: p.active, span: `${p.from}–${p.to}`,
              a: `${p.g} 場`, b: `${p.w}勝 ${p.sv}救` }))} cols={["球員", "年代", "出賽", "投球"]} />
          ) });
          if (managers.length) tabs.push({ label: `教練 (${managers.length})`, content: (
            <ManagersTable managers={managers} />
          ) });
          return <Tabs items={tabs} />;
        })()}
      </section>
    ) });
  }

  if (!eras) {
    // 隊史（eras）取不到只降級隊史紀錄與沿革；退休背號來自名單（players）來源，照常呈現（#441 審核 F3）。
    groups.push({ value: "eras", label: "隊史", content: (
      <div key="eras" className="space-y-8">
        <section key="records">
          <h2 className="mb-1 text-xl font-bold tracking-[0.04em]">隊史紀錄</h2>
          <SourceUnavailable label="隊史紀錄與球隊沿革" />
        </section>
        {roster ? <RetiredNumbers key="retired" retired={retired} color={color} /> : <SourceUnavailable key="retired" label="退休背號" />}
      </div>
    ) });
  } else if (eras.eras.length >= 1) {
    groups.push({ value: "eras", label: "隊史", content: (
      <div key="eras" className="space-y-8">
        <section key="records">
          <h2 className="mb-1 text-xl font-bold tracking-[0.04em]">隊史紀錄</h2>
          <p className="mb-3 text-xs text-muted">含前身・一軍例行賽</p>
          {eras.championship_count > 0 && (
            <div className="mb-3 rounded-md bg-surface p-3">
              <div className="flex items-baseline gap-1.5">
                <span className="text-sm font-bold text-ink">隊史總冠軍</span>
                <span className="font-[family-name:var(--font-wide)] text-2xl font-black tabular-nums text-ink [font-stretch:75%]">{eras.championship_count}</span>
                <span className="text-xs text-muted">座</span>
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {eras.championships.map((y) => (
                  <span key={y} className="pm-tag font-mono tabular-nums !text-ink">{y}</span>
                ))}
              </div>
            </div>
          )}
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <StatTile label="隊史總戰績" value={`${eras.total.w}-${eras.total.t}-${eras.total.l}`} accent />
            <StatTile label="隊史勝率" value={f3(eras.total.win_pct)} />
            <StatTile label="最長連勝" value={`${eras.longest_win_streak} 場`} />
            <StatTile label="最長連敗" value={`${eras.longest_lose_streak} 場`} />
            <StatTile label="最佳單季"
              value={eras.best_season ? `${eras.best_season.year}・${f3(eras.best_season.win_pct)}` : "—"} />
          </div>
          {eras.worst_season && (
            <p className="mt-2 text-[11px] text-faint">
              最差單季：{eras.worst_season.year}（{eras.worst_season.name}）勝率 {f3(eras.worst_season.win_pct)}
            </p>
          )}
        </section>

        {roster ? <RetiredNumbers key="retired" retired={retired} color={color} /> : <SourceUnavailable key="retired" label="退休背號" />}

        {eras.eras.length > 1 && (
          <section key="timeline">
            <h2 className="mb-3 text-xl font-bold tracking-[0.04em]">球隊沿革</h2>
            <DataTable
              columns={[
                { header: "時期", cell: (e, i) => <span className="inline-flex items-center gap-1.5 font-medium"><EraBadge name={e.name} code={e.code} size={18} />{e.name}{isActive && i === eras.eras.length - 1 && <ActivePill className="ml-0.5 font-normal" />}</span>, nowrap: true, className: "font-sans" },
                { header: "年代", cell: (e) => (e.from === e.to ? e.from : `${e.from}–${e.to}`), className: "text-muted" },
                { header: "勝-和-敗", cell: (e) => `${e.w}-${e.t}-${e.l}` },
                { header: "勝率", cell: (e) => (e.win_pct == null ? "—" : f3(e.win_pct)), className: "font-bold text-ink" },
              ] satisfies Column<(typeof eras.eras)[number]>[]}
              rows={eras.eras}
              rowKey={(e) => `${e.code}-${e.from}`}
              dense
            />
          </section>
        )}
      </div>
    ) });
  }

  return (
    // space-y-8→5（UX-TEAM-HOTZONE1 桌機不用捲軸需求）：Hero 與頁籤列間距單純是留白，
    // 不是資訊，收緊不影響任何 tab 的內容完整性。
    <div className="space-y-5">
      {/* Hero：當季身分橫幅（永遠當季戰績與近況；賽季 tab 才隨年度切換）。
          p-6→4／mt-4→3／pt-3.5→3（同上，純壓縮留白，字級/內容不動）。*/}
      {/* #218 球隊頁首：紙色卡面＋大號隊伍印記，隊色只留在印記（不鋪大面積），名次用大數字。 */}
      <div className="rounded-md bg-surface px-4 py-4 md:px-5">
        <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-4 gap-y-2">
          <TeamLogo code={code} name={displayName} size={60} decorative />
          <div className="min-w-0">
            <h1 className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[24px] font-black leading-tight tracking-[0.04em] text-ink md:text-[26px]">
              {displayName}
              {!isActive && eraList.length > 0 && <span className="pm-tag">已解散</span>}
            </h1>
            <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-muted">
              {team ? (
                <>
                  <span><b className="mr-1 font-[family-name:var(--font-wide)] text-lg font-extrabold text-ink [font-stretch:80%]">{team.w}-{team.t}-{team.l}</b>勝-和-敗</span>
                  <span><b className="mr-1 font-[family-name:var(--font-wide)] text-lg font-extrabold text-ink [font-stretch:80%]">{f3(team.win_pct)}</b>勝率</span>
                  <span><b className="mr-1 font-[family-name:var(--font-wide)] text-lg font-extrabold text-ink [font-stretch:80%]">{team.gb && team.gb > 0 ? String(team.gb) : "—"}</b>勝差</span>
                </>
              ) : isActive && currentStdR.ok ? (
                // 現役隊、戰績讀取成功但本季還沒有這隊的列（開幕日到首場戰績進站前，#490）：是沒有資料，不是讀取失敗。
                <span>{season} 球季尚無戰績</span>
              ) : isActive ? (
                // 現役隊但當季戰績取不到（#441）：身分照常，戰績數字就地標示。
                <span role="alert" data-source-unavailable="當季戰績" className="text-down">{unavailableCopy("當季戰績")}</span>
              ) : eras && eraList.length > 0 ? (
                <>
                  <span>{`${eraList[0]?.from}–${lastEra?.to} · 已退出一軍`}</span>
                  <span><b className="mr-1 font-[family-name:var(--font-wide)] text-lg font-extrabold text-ink [font-stretch:80%]">{eras.total.w}-{eras.total.t}-{eras.total.l}</b>隊史戰績</span>
                  <span><b className="mr-1 font-[family-name:var(--font-wide)] text-lg font-extrabold text-ink [font-stretch:80%]">{f3(eras.total.win_pct)}</b>隊史勝率</span>
                </>
              ) : (
                // 隊史取不到，或當季戰績取不到而隊史為空：身分無從確認，⛔ 不標「已解散」也不推 404（D2）。
                <span role="alert" data-source-unavailable="球隊身分與戰績" className="text-down">{unavailableCopy("球隊身分與戰績")}</span>
              )}
            </div>
          </div>
          {team && (
            <div className="text-right" aria-label={`${season} 球季第 ${team.rank} 名`}>
              <span className="pm-big text-ink" aria-hidden="true">{team.rank}</span>
              <span className="ml-0.5 text-[13px] font-bold text-ink" aria-hidden="true">名</span>
              <div className="text-xs text-muted" aria-hidden="true">{season} 球季</div>
            </div>
          )}
        </div>

        {/* 連勝敗／淘汰指數來自當季戰績；近況來自近期賽事。兩者獨立，當季戰績取不到時近況照常（#441 審核同類修正）。 */}
        {(team || (isActive && (form.length > 0 || !gamesR.ok))) && (
          <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-3 rounded-md bg-surface-2 px-3 py-2.5">
            {(team ? [
              { label: "", value: streakZh(team.streak) },
              { label: "淘汰指數", value: team.elim && team.elim !== "" ? team.elim : "—" },
            ] : []).map((s, i) => (
              <div key={s.label || i} className="flex items-baseline gap-1.5">
                {s.label && <span className="text-xs text-muted">{s.label}</span>}
                <span className="font-mono text-base font-bold tabular-nums text-ink">{s.value}</span>
              </div>
            ))}
            {!gamesR.ok && (
              <div className="ml-auto flex items-center gap-2">
                <span className="text-xs text-muted">近況</span>
                <span role="alert" data-source-unavailable="近況" className="text-xs text-down">暫時無法取得</span>
              </div>
            )}
            {form.length > 0 && (
              <div className="ml-auto flex items-center gap-2">
                <span className="text-xs text-muted">近況</span>
                <div className="flex items-center gap-1">
                  {form.map((f, i) => (
                    <span key={i} title={f.title}
                      className={`grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] font-bold ${
                        f.r === "W" ? "bg-ink text-paper" : f.r === "T" ? "bg-band text-ink" : "text-muted shadow-[inset_0_0_0_1.5px_var(--color-line-strong)]"}`}>
                      {f.r === "W" ? "勝" : f.r === "T" ? "和" : "敗"}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {isActive ? (
        <TeamTabs
          code={code}
          teamN={teamN}
          scopes={split?.scopes ?? []}
          scopesUnavailable={!splitR.ok}
          der={derNow ? { value: Number(derNow.der).toFixed(3), rank: derNow.rnk ?? null } : null}
          derUnavailable={!derR.ok}
          seasonSupporting={seasonSupporting}
          groups={groups}
          year={year ?? split?.season ?? 0}
          years={availableYears}
          currentYear={season}
          landOnSeason={!!rawYear}
        />
      ) : (
        // 已解散球隊：無賽季 tab（未 push 佔位），只呈現隊史等有內容的群組。
        <Tabs items={groups.filter((g) => g.content).map((g) => ({ label: g.label, content: g.content }))} />
      )}
    </div>
  );
}
