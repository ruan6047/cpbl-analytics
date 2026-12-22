"use client";

// 球員旗艦頁：scope、role、view、level 四軸分離，URL 為單一事實來源。
import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { type PlayerProfile, type StatRow, detail } from "@/lib/client";
import { EmptyState } from "@/components/ui";
import { ContextSwitcher, HierarchicalTabs, TabPanel, type HierarchicalTabGroup } from "@/components/hierarchical-tabs";
import { StickyNavBar } from "@/components/sticky-nav-bar";
import { TraitsContent, type TraitsData } from "@/components/traits-content";
import { codeFromName, teamColor } from "@/lib/teams";
import { type Ability, type CareerStats, type Disc, type Role } from "./lib";
import {
  type PlayerLevel, type PlayerScope, type PlayerView, type SeasonCheck, createLoadTracker, createSeasonLoader,
  loadGroup, playerNavFromParams, roleLabel, seasonChecked, viewsFor,
} from "./layers";
import { CareerYearlySection, SplitsSection } from "./detail";
import { type FieldLeague, FieldingSection } from "./fielding";
import { PlayerMatchupsSection } from "./matchups-section";
import { PlayerHero } from "./hero";
import { SabrSection } from "./sabr";
import { CareerSummary, SeasonSection } from "./season";
import { BattedMixSection, MovementSection, type Movement, QualitySection, TrackingSection } from "./tracking";
import { CareerTrendCard, SeasonTrendCard, VsTeamCard } from "./trend";

const VIEW_LABEL: Record<PlayerView, string> = {
  overview: "總覽",
  tracking: "逐球追蹤",
  yearly: "逐年成績",
  splits: "分項對戰",
  fielding: "守備",
  value: "進階價值",
};

const PLAYER_TAB_GROUPS: readonly HierarchicalTabGroup<PlayerScope, PlayerView>[] = (["season", "career"] as const)
  .map((scope) => ({
    value: scope,
    label: scope === "season" ? "本季" : "生涯",
    items: viewsFor(scope).map((view) => ({ value: view, label: VIEW_LABEL[view] })),
  }));

/** 依身分抓的資料各存一份：載入快取按身分分組，共用一格會在打擊↔投球來回時顯示成另一個身分的資料。 */
function useByRole<T>(role: Role): [T | null, (role: Role, value: T | null) => void] {
  const [held, setHeld] = useState<Partial<Record<Role, T | null>>>({});
  const set = useCallback((r: Role, value: T | null) => setHeld((prev) => ({ ...prev, [r]: value })), []);
  return [held[role] ?? null, set];
}

export default function PlayerPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();

  const [profile, setProfile] = useState<PlayerProfile | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [season, setSeason] = useState<{ batting: StatRow | null; pitching: StatRow | null } | null>(null);
  const [advanced, setAdvanced] = useState<{ batting: StatRow | null; pitching: StatRow | null } | null>(null);
  const [mov, setMov] = useState<Movement | null>(null);
  const [fielding, setFielding] = useState<StatRow[] | null>(null);
  const [fieldingCareer, setFieldingCareer] = useState<StatRow[] | null>(null);
  const [fieldFromYear, setFieldFromYear] = useState<number | null>(null);
  const [fieldLeague, setFieldLeague] = useState<FieldLeague | undefined>();
  const [qualifyOuts, setQualifyOuts] = useState<number | undefined>();
  const [career, setCareer] = useState<StatRow[] | null>(null);
  const [careerMonthly, setCareerMonthly] = useState<StatRow[] | null>(null);
  const [careerStats, setCareerStats] = useState<CareerStats | null>(null);
  const [ability, setAbility] = useState<Ability | null>(null);

  // 本季年份（#478）：每次操作都重新確認，頁首標示與所有本季請求共用同一個答案。
  // currentSeason：undefined＝從未查到，null＝這次查不到；checking 期間仍是上一次的答案，只供顯示、不得拿去送請求。
  const visit = `${id}?${params.toString()}`;
  const [check, setCheck] = useState<SeasonCheck | null>(null);
  const checking = check?.visit !== visit;
  const currentSeason = check?.season;
  const switches = check?.switches ?? 0;
  useEffect(() => {
    let stale = false;
    detail.currentSeason().catch(() => null).then((s) => {
      if (!stale) setCheck((prev) => seasonChecked(prev, visit, s));
    });
    return () => { stale = true; };
  }, [visit]);
  // 投打對決區改條件不換網址，請求也不帶年份：另外確認一次。查不到就維持現狀，不為一次篩選清掉整頁。
  const rechecks = useRef(0);
  const recheck = () => {
    const mine = ++rechecks.current;
    detail.currentSeason().then((s) => {
      if (s != null && mine === rechecks.current) setCheck((prev) => (prev?.visit === visit ? seasonChecked(prev, visit, s) : prev));
    }).catch(() => {});
  };

  useEffect(() => {
    setNotFound(false);
    setProfile(null);
    detail.profile(id).then((d) => d.player ? setProfile(d.player) : setNotFound(true))
      .catch(() => setNotFound(true));
    detail.careerStats(id).then(setCareerStats).catch(() => setCareerStats(null));
  }, [id]);

  // 換季後，個人資料（登錄層級、守位）與生涯累計也要更新；不先清空，失敗就留著原本的。
  useEffect(() => {
    if (switches === 0) return;
    let stale = false;
    detail.profile(id).then((d) => { if (!stale && d.player) setProfile(d.player); }).catch(() => {});
    detail.careerStats(id).then((d) => { if (!stale) setCareerStats(d); }).catch(() => {});
    return () => { stale = true; };
  }, [id, switches]);

  const roles: Role[] = [];
  if (profile?.is_batter || profile?.was_batter || profile?.farm_batter) roles.push("batting");
  if (profile?.is_pitcher || profile?.was_pitcher || profile?.farm_pitcher) roles.push("pitching");
  const isRetired = !!profile && !profile.roster_level;
  const nav = playerNavFromParams({
    scope: params.get("scope"),
    view: params.get("view"),
    role: params.get("role"),
    level: params.get("level"),
    sec: params.get("sec"),
  }, roles, isRetired, profile?.roster_level);
  const [disc, setDisc] = useByRole<Disc>(nav.role);
  const [pitchMix, setPitchMix] = useByRole<{ bucket: string; n: number; mix: { pitch_type: string; pct: number }[] }[]>(nav.role);
  const [arsenal, setArsenal] = useByRole<{ pitch_type: string; n: number; usage: number;
    avg_speed: number | null; avg_spin: number | null; whiff_pct: number | null; avg_ev: number | null }[]>(nav.role);
  const [vsTeam, setVsTeam] = useByRole<StatRow[]>(nav.role);
  const [trend, setTrend] = useByRole<StatRow[]>(nav.role);
  const [traits, setTraits] = useByRole<TraitsData>(nav.role);

  const replaceNav = (patch: Partial<{ scope: PlayerScope; view: PlayerView; role: Role; level: PlayerLevel }>) => {
    const next = new URLSearchParams(params.toString());
    const scope = patch.scope ?? nav.scope;
    const requestedView = patch.view ?? nav.view;
    const view = viewsFor(scope).includes(requestedView) ? requestedView : "overview";
    next.set("scope", scope);
    next.set("view", view);
    next.set("role", patch.role ?? nav.role);
    if (scope === "season") next.set("level", patch.level ?? nav.level);
    else next.delete("level");
    next.delete("sec");
    router.replace(`${pathname}?${next.toString()}`, { scroll: false });
  };

  const tracker = useRef(createLoadTracker());
  const once = (group: string, key: string, run: () => void) => {
    if (tracker.current(group, key)) run();
  };
  // 本季資料一律走這裡：帶同一個確認過的年份（查不到就不帶，由 API 決定），換季就重抓，過時的回應丟掉。
  const seasonLoader = useRef(createSeasonLoader());
  const loadSeason = useCallback((group: string, key: string, clear: () => void,
    run: (year: number | undefined, fresh: <T>(set: (v: T) => void) => (v: T) => void) => void) => {
    const next = seasonLoader.current(group, key, checking, currentSeason);
    if (!next) return;
    clear();
    if (next !== "clear") run(currentSeason ?? undefined, (set) => (v) => { if (next()) set(v); });
  }, [checking, currentSeason]);

  useEffect(() => {
    loadSeason("ability", id, () => setAbility(null), (year, fresh) => {
      detail.abilityCard(id, year).then(fresh(setAbility)).catch(fresh(() => setAbility(null)));
    });
  }, [id, loadSeason]);

  // 本季資料只在本季 scope 載入；生涯畫面不再背景載入或渲染本季總覽。
  useEffect(() => {
    if (!profile || nav.scope !== "season") return;
    loadSeason(loadGroup("season"), `${id}-${nav.level}`, () => setSeason(null), (year, fresh) => {
      detail.season(id, nav.level, year).then(fresh(setSeason)).catch(fresh(() => setSeason(null)));
    });
    if (nav.view === "overview" || nav.view === "tracking") {
      loadSeason(loadGroup("advanced"), `${id}-${nav.level}`, () => setAdvanced(null), (year, fresh) => {
        detail.advanced(id, nav.level, year).then(fresh(setAdvanced)).catch(fresh(() => setAdvanced(null)));
      });
    }
  }, [id, nav.scope, nav.view, nav.level, profile, loadSeason]);

  useEffect(() => {
    if (!profile || nav.scope !== "season" || nav.view !== "overview") return;
    loadSeason(loadGroup("trend", nav.role), `${id}-${nav.role}`, () => setTrend(nav.role, null), (year, fresh) => {
      detail.trend(id, nav.role, year).then(fresh((d) => setTrend(nav.role, d.items))).catch(fresh(() => setTrend(nav.role, [])));
    });
    if (isRetired) return;
    loadSeason(loadGroup("traits", nav.role), `${id}-${nav.role}`, () => setTraits(nav.role, null), (year, fresh) => {
      detail.traits(id, nav.role, year).then(fresh((d) => setTraits(nav.role, d))).catch(fresh(() => setTraits(nav.role, null)));
    });
  }, [id, nav.scope, nav.view, nav.role, profile, isRetired, loadSeason, setTrend, setTraits]);

  useEffect(() => {
    if (!profile || nav.scope !== "season" || nav.view !== "tracking") return;
    loadSeason(loadGroup("tracking", nav.role), `${id}-${nav.role}-${nav.level}`, () => {
      setDisc(nav.role, null);
      setPitchMix(nav.role, null);
      setArsenal(nav.role, null);
    }, (year, fresh) => {
      detail.discipline(id, nav.role, nav.level, year).then(fresh((d) => setDisc(nav.role, d as Disc))).catch(fresh(() => setDisc(nav.role, null)));
      detail.pitchMix(id, nav.role, nav.level, year).then(fresh((d) => setPitchMix(nav.role, d.items))).catch(fresh(() => setPitchMix(nav.role, [])));
      if (nav.level === "A") detail.arsenal(id, nav.role, year).then(fresh((d) => setArsenal(nav.role, d.items))).catch(fresh(() => setArsenal(nav.role, [])));
      else setArsenal(nav.role, []);
    });
    if (nav.role === "pitching") {
      loadSeason(loadGroup("movement"), `${id}-${nav.level}`, () => setMov(null), (year, fresh) => {
        detail.movement(id, nav.level, year).then(fresh(setMov)).catch(fresh(() => setMov(null)));
      });
    }
  }, [id, nav.scope, nav.view, nav.role, nav.level, profile, loadSeason, setDisc, setPitchMix, setArsenal]);

  useEffect(() => {
    if (!profile || nav.view !== "splits") return;
    if (nav.scope === "season") {
      loadSeason(loadGroup("splits", nav.role), `${id}-${nav.role}`, () => setVsTeam(nav.role, null), (year, fresh) => {
        detail.vsTeam(id, nav.role, year).then(fresh((d) => setVsTeam(nav.role, d.items))).catch(fresh(() => setVsTeam(nav.role, [])));
      });
    }
  }, [id, nav.scope, nav.view, nav.role, profile, loadSeason, setVsTeam]);

  useEffect(() => {
    if (!profile || nav.scope !== "career" || nav.view !== "overview") return;
    once(loadGroup("trend", nav.role) + ":career", `${id}-${nav.role}`, () => {
      setCareerMonthly(null);
      detail.trendCareer(id, nav.role, "week").then((d) => setCareerMonthly(d.items))
        .catch(() => setCareerMonthly([]));
    });
  }, [id, nav.scope, nav.view, nav.role, profile]);

  useEffect(() => {
    if (!profile || nav.view !== "fielding") return;
    if (nav.scope === "career") {
      once(loadGroup("fielding") + ":career", id, () => {
        setFieldingCareer(null);
        detail.fielding(id, "career").then((d) => {
          setFieldingCareer(d.items);
          setFieldFromYear(d.from_year ?? null);
        }).catch(() => setFieldingCareer([]));
      });
      return;
    }
    loadSeason(loadGroup("fielding"), `${id}-${nav.level}`, () => setFielding(null), (year, fresh) => {
      detail.fielding(id, "season", nav.level, year).then(fresh((d) => {
        setFielding(d.items);
        setFieldLeague(d.league);
        setQualifyOuts(d.qualify_outs);
      })).catch(fresh(() => setFielding([])));
    });
    if (nav.level === "D") {
      once(loadGroup("fielding") + ":career", id, () => {
        setFieldingCareer(null);
        detail.fielding(id, "career").then((d) => {
          setFieldingCareer(d.items);
          setFieldFromYear(d.from_year ?? null);
        }).catch(() => setFieldingCareer([]));
      });
    }
  }, [id, nav.scope, nav.view, nav.level, profile, loadSeason]);

  useEffect(() => {
    if (!profile || nav.scope !== "career" || nav.view !== "yearly") return;
    once(loadGroup("career", nav.role), `${id}-${nav.role}`, () => {
      setCareer(null);
      detail.career(id, nav.role).then((d) => setCareer(d.seasons)).catch(() => setCareer([]));
    });
  }, [id, nav.scope, nav.view, nav.role, profile]);

  if (notFound) return <p className="text-sm text-muted">查無此球員。</p>;
  if (!profile) return <EmptyState>載入中…</EmptyState>;

  const seasonRow = nav.role === "batting" ? season?.batting ?? null : season?.pitching ?? null;
  const ongoingCoach = careerStats?.coach_tenures?.find((t) => t.to == null) ?? null;
  const primaryTeam = (careerStats?.teams ?? []).length
    ? [...(careerStats?.teams ?? [])].sort((a, b) => (b.to - b.from) - (a.to - a.from))[0]
    : null;
  const tc = profile.team ? codeFromName(profile.team)
    : ongoingCoach ? codeFromName(ongoingCoach.team)
    : (primaryTeam?.code ?? null);
  const color = teamColor(tc);
  const hasLevelChoice = !!(profile.farm_batter || profile.farm_pitcher || profile.roster_level === "二軍" || profile.roster_days?.farm);

  return (
    <div style={{ "--hover-color": color } as React.CSSProperties}>
      <PlayerHero profile={profile} careerStats={careerStats} ability={ability} role={nav.role}
        s={seasonRow} scope={nav.scope} currentSeason={currentSeason} />

      <PlayerNavigation nav={nav} roles={roles} hasLevelChoice={hasLevelChoice}
        onScope={(scope) => replaceNav({ scope, view: "overview" })}
        onRole={(role) => replaceNav({ role })}
        onLevel={(level) => replaceNav({ level })}
        onView={(view) => replaceNav({ view })} />

      <TabPanel label={`${nav.scope === "season" ? "本季" : "生涯"}・${VIEW_LABEL[nav.view]}`} className="mb-6">
        {nav.scope === "season" && nav.view === "overview" && (
          isRetired ? (
            <EmptyState>本季無登錄紀錄（已退役／轉任教練）；可切換「生涯」查看完整表現。</EmptyState>
          ) : (
            <section aria-label="本季總覽" className="mb-6">
              <SeasonSection profile={profile} s={seasonRow} role={nav.role}
                seasonKind={nav.level} advanced={advanced} />
              <TraitsContent data={traits} role={nav.role} />
              <div className="mt-5">
                <SeasonTrendCard trend={trend} role={nav.role} isRetired={isRetired} />
              </div>
            </section>
          )
        )}

        {nav.scope === "season" && nav.view === "tracking" && (
          isRetired ? <EmptyState>本季無逐球追蹤資料（未登錄球員名單）。</EmptyState> : (
            <>
              <TrackingSection key={`${id}-${nav.role}-${nav.level}`} disc={disc} role={nav.role} seasonKind={nav.level} />
              <QualitySection advanced={advanced} role={nav.role} />
              {nav.role === "pitching" && <MovementSection mov={mov} />}
              <BattedMixSection pitchMix={pitchMix} arsenal={arsenal} role={nav.role} />
            </>
          )
        )}

        {nav.view === "splits" && (
          <>
            {nav.scope === "season" && (
              <section className="mb-6"><VsTeamCard vsTeam={vsTeam} role={nav.role} /></section>
            )}
            <SplitsSection key={`splits-${id}-${nav.scope}-${nav.role}`} id={id} role={nav.role}
              seasonKind={nav.level} scope={nav.scope} currentSeason={checking ? undefined : currentSeason} />
            <PlayerMatchupsSection key={`matchups-${id}-${nav.scope}-${nav.role}`} id={id}
              role={nav.role} name={profile.name} scope={nav.scope} switches={switches} onQuery={recheck} />
          </>
        )}

        {nav.view === "fielding" && (
          <FieldingSection fielding={fielding} fieldingCareer={fieldingCareer} fieldFromYear={fieldFromYear}
            league={fieldLeague} qualifyOuts={qualifyOuts} seasonKind={nav.level} scope={nav.scope} />
        )}

        {nav.scope === "career" && nav.view === "overview" && (
          <>
            <CareerSummary careerStats={careerStats} role={nav.role} />
            <section className="mb-6"><CareerTrendCard careerMonthly={careerMonthly} role={nav.role} /></section>
          </>
        )}
        {nav.scope === "career" && nav.view === "yearly" && (
          <CareerYearlySection career={career} role={nav.role} />
        )}
        {nav.scope === "career" && nav.view === "value" && <SabrSection id={id} role={nav.role} />}
      </TabPanel>

      <details className="mb-6 rounded-md bg-surface">
        <summary className="cursor-pointer select-none px-4 py-2.5 text-sm font-medium text-muted hover:text-ink">
          資料說明與名詞解釋
        </summary>
        <div className="space-y-1.5 px-4 pb-3 pt-1 text-xs leading-relaxed text-muted">
          <p>· <span className="font-bold text-ink">能力值卡</span>：各軸為多項指標綜合的全聯盟百分位 [PR]（本季 打 AB≥50／投 IP≥20；生涯 AB≥300／IP≥100）。本季納官方進階（初速／強擊球%／Barrel%／揮空率／wOBA，覆蓋稀疏，無則退回傳統指標）；等級 S–G 由 PR 換算，皆客觀自算。滑鼠移到軸名看組成與權重。</p>
          <p>· <span className="font-bold text-ink">官方進階 · PR</span>：stats.cpbl 官方 TrackMan 全季值；條長＝聯盟百分位，石油藍＝PR 90 以上（越高越好，方向沿用官方）。打者為進攻、投手為被打數值。</p>
          <p>· <span className="font-bold text-ink">生涯／史上排名</span>：一軍例行賽各季合計（近兩季由逐場補）；史上排名以官方歷年累計、近兩季另計。生涯逐年源 cpbl-opendata（不含當季）。</p>
          <p>· <span className="font-bold text-ink">逐球追蹤</span>：部分球場未配置設備、涵蓋場次少於全季，與官方進階全季值會有差異。</p>
          <p>· <span className="font-bold text-ink">一／二軍</span>：本季主要登錄層級由官網升降事件重建登錄天數判定。主守位＝本季出賽最多的守位或指定打擊（DH 由打擊出賽扣守備推算）。</p>
          <p>· <span className="font-bold text-ink">守備指標</span>：每 9 局率以守備局數為分母（局數自 2018 年起重建，更早年度僅顯示累計）；聯盟對照僅納入該守位達 100 局者。外野助殺少不等於臂力差——跑者可能因忌憚傳球而不敢進壘。</p>
          <p>· <span className="font-bold text-ink">進階指標（推算）</span>：RE24／wSB／捕手 RA9 以自建 CPBL 得分期望矩陣（逐打席 2018–25，經外部資料交叉驗證）與官方計數推算，非官方數據。RE24 名次為該年 PA≥200／BF≥200 合格者；捕手 RA/9 含非自責分（非 cERA）；跨年代比較受得分環境影響。</p>
        </div>
      </details>
    </div>
  );
}

function PlayerNavigation({ nav, roles, hasLevelChoice, onScope, onRole, onLevel, onView }: {
  nav: { scope: PlayerScope; view: PlayerView; role: Role; level: PlayerLevel };
  roles: Role[];
  hasLevelChoice: boolean;
  onScope: (scope: PlayerScope) => void;
  onRole: (role: Role) => void;
  onLevel: (level: PlayerLevel) => void;
  onView: (view: PlayerView) => void;
}) {
  return (
    <StickyNavBar label="球員資料導覽" flush>
      <HierarchicalTabs label="資料範圍" groups={PLAYER_TAB_GROUPS}
        activeGroup={nav.scope} activeItem={nav.view} onGroupChange={onScope} onItemChange={onView}
        controls={(roles.length > 1 || (nav.scope === "season" && hasLevelChoice)) ? <>
          {roles.length > 1 && (
            <ContextSwitcher label="身分" values={roles} value={nav.role}
              render={roleLabel} onChange={onRole} />
          )}
          {nav.scope === "season" && hasLevelChoice && (
            <ContextSwitcher label="層級" values={["A", "D"] as const} value={nav.level}
              render={(v) => v === "A" ? "一軍" : "二軍"} onChange={onLevel} />
          )}
        </> : undefined} />
    </StickyNavBar>
  );
}
