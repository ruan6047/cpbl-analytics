import type { PlayerFarmChampionships } from "@/components/farm-championships";
import type { StaffChampionships } from "@/components/staff-championships";
import type { PregameNotesResponse } from "./pregame-notes";
import type { PregameResponse } from "./pregame-card";
import type { GameFacts } from "./game-facts";
import type { GameStatusResponse, LiveApiResponse } from "./live-game";
import { type SeasonsPayload, seasonScope } from "./season-scope.ts";

// 瀏覽器端 API base。prod 同源(經 nginx)→ 可留空走相對路徑；dev 指向 FastAPI。
export const CLIENT_API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:4001";

export type FeatureMeta = { key: string; label: string; desc?: string; group?: string; corr?: string | null };

export type EvalResult = {
  features: string[];
  n_train: number;
  n_test: number;
  test_season: number;
  accuracy: number;
  baseline_home_always: number;
  brier: number;
  log_loss: number;
  coefficients: Record<string, number>;
};

export type UpcomingGame = {
  game_date: string;
  home: string;
  away: string;
  home_win_prob: number;
};

export async function clientGet<T>(path: string): Promise<T> {
  const res = await fetch(`${CLIENT_API}${path}`);
  if (!res.ok) throw new Error(`${path} → ${res.status}`);
  return res.json() as Promise<T>;
}

// ---- 賽果預測：對戰卡 ----

export type OutcomeModel = {
  features: string[];
  weights: Record<string, number>;
  accuracy: number;
  baseline: number;
  n_train: number;
  test_season: number;
};

export type Factor = {
  key: string;
  label: string;
  home_val: number | null;
  away_val: number | null;
  favored: "home" | "away" | "even";
};

export type Starter = { pid?: string | null; name: string | null; era: number | null } | null;

export type TeamSide = {
  code: string;
  name: string;
  win_pct: number;
  rs_pg: number;
  ra_pg: number;
  form: string;
  record: string;
  starter?: Starter;
};

export type Matchup = {
  game_date: string | null;
  home: TeamSide;
  away: TeamSide;
  h2h_home: number;
  factors: Factor[];
  z: Record<string, number>;
  home_win_prob: number;
};

export type MatchupsResponse = { model: OutcomeModel; items: Matchup[] };
export type SimulateResponse = { model: OutcomeModel; matchup: Matchup };
export type Team = { code: string; name: string };

// 全特徵走查回測對照（LightGBM vs 邏輯回歸 vs 全押主場）
export type BacktestModel = { name: string; accuracy: number; brier: number; log_loss: number };
export type Backtest = {
  available: boolean;
  trained_at?: string;
  test_seasons?: (number | null)[];
  n_test?: number;
  home_rate_test?: number;
  models?: BacktestModel[];
  best?: string;
  beats_baseline?: boolean;
  importance?: { key: string; label: string; gain: number }[];
};

// 前端用 z + 使用者調整後的權重即時重算主勝率：p = sigmoid(Σ wₖ·zₖ)
export function winProb(z: Record<string, number>, weights: Record<string, number>): number {
  let logit = 0;
  for (const k in z) logit += (weights[k] ?? 0) * z[k];
  return 1 / (1 + Math.exp(-logit));
}

// ---- 投打對決 / 對戰各隊 / 分項 ----

export type RosterPlayer = { id: string; name: string | null; team: string | null };
export type Roster = { season: number; batters: RosterPlayer[]; pitchers: RosterPlayer[] };

// 各表欄位眾多，統一以寬鬆 record 表示，由頁面挑欄位呈現。
export type StatRow = Record<string, number | string | null>;
export type MatchupsData = { hitter: string; pitcher: string; items: StatRow[] };
export type VsTeamData = { player_id: string; role: string; items: StatRow[] };
export type SplitsData = { player_id: string; role: string; year: number; kind_code: string; items: StatRow[] };

export const KIND_LABEL: Record<string, string> = {
  A: "一軍例行賽",
  C: "總冠軍賽",
  E: "季後挑戰賽",
};

export type PlayerProfile = {
  id: string;
  name: string | null;
  team: string | null;
  is_batter: boolean;
  is_pitcher: boolean;
  was_batter?: boolean;
  was_pitcher?: boolean;
  farm_batter?: boolean;
  farm_pitcher?: boolean;
  roster_level?: "一軍" | "二軍" | null;
  roster_days?: { first: number; farm: number } | null;
  bats: string | null;
  throws: string | null;
  former_names: string[];
  pitcher_role?: string | null;
  primary_position?: string | null;
  country?: string | null;
  import_status?: "local" | "import" | "loree" | "nagata";
  import_label?: string | null;
  birthday?: string | null;
  height_cm?: number | null;
  weight_kg?: number | null;
  debut?: string | null;
  education?: string | null;
  birthplace?: string | null;
  draft?: string | null;
};
export type ProfileData = { player: PlayerProfile | null };
export type PlayerMatchupsData = {
  player_id: string;
  role: string;
  kind_code: string;
  items: StatRow[];
};

/** 球季參數；未知時省略，由端點用本季。 */
const seasonQs = (season?: number) => (season ? `&season=${season}` : "");

export const detail = {
  /** 本季（#490，API 的 current_season）；瀏覽器取數的頁用。請求失敗會拋出，由呼叫端當成「取不到」。 */
  currentSeason: () => clientGet<SeasonsPayload>("/api/v1/seasons?kind_code=A")
    .then((data) => seasonScope({ ok: true, data }, undefined).currentYear),
  roster: () => clientGet<Roster>("/api/v1/players/roster"),
  matchups: (hitter: string, pitcher: string) =>
    clientGet<MatchupsData>(`/api/v1/matchups?hitter=${hitter}&pitcher=${pitcher}`),
  vsTeam: (id: string, role: "batting" | "pitching", year?: number) =>
    clientGet<VsTeamData>(`/api/v1/players/${id}/vs-team?role=${role}${year ? `&year=${year}` : ""}`),
  splits: (id: string, role: "batting" | "pitching", year: number, kind = "A") =>
    clientGet<SplitsData>(`/api/v1/players/${id}/splits?role=${role}&year=${year}&kind_code=${kind}`),
  profile: (id: string, season?: number) =>
    clientGet<ProfileData>(`/api/v1/players/${id}/profile${season ? `?season=${season}` : ""}`),
  playerMatchups: (id: string, role: "batting" | "pitching", kind = "A") =>
    clientGet<PlayerMatchupsData>(`/api/v1/players/${id}/matchups?role=${role}&kind_code=${kind}`),
  season: (id: string, kind: "A" | "D" = "A", season?: number) =>
    clientGet<{ batting: StatRow | null; pitching: StatRow | null }>(`/api/v1/players/${id}/season?kind=${kind}${seasonQs(season)}`),
  trend: (id: string, role: "batting" | "pitching", season?: number) =>
    clientGet<{ items: StatRow[] }>(`/api/v1/players/${id}/trend?role=${role}${seasonQs(season)}`),
  trendCareer: (id: string, role: "batting" | "pitching", bucket = "half") =>
    clientGet<{ items: StatRow[] }>(`/api/v1/players/${id}/trend-career?role=${role}&bucket=${bucket}`),
  fielding: (id: string, scope: "season" | "career" = "season", kind: "A" | "D" = "A", season?: number) =>
    clientGet<{
      items: StatRow[];
      from_year?: number;
      // 同守位聯盟中位數（每 9 局率）與合格人數；scope=season 才有。
      league?: Record<string, { n: number; a9: number | null; dp9: number | null;
        tc9: number | null; fpct: number | null }>;
      qualify_outs?: number;
    }>(`/api/v1/players/${id}/fielding?scope=${scope}&kind_code=${kind}${seasonQs(season)}`),
  career: (id: string, role: "batting" | "pitching") =>
    clientGet<{ seasons: StatRow[] }>(`/api/v1/players/${id}/${role}`),
  careerStats: (id: string) =>
    clientGet<{
      batting: (Record<string, number | null> & { seasons: number }) | null;
      best: Record<string, { year: number; value: number } | null>;
      milestones: { first_hit: string | null; first_hr: string | null };
      rank: { hr: number; h: number; sb: number } | null;
      pitching?: (Record<string, number | null> & { seasons: number; ip: string }) | null;
      best_p?: Record<string, { year: number; value: number } | null>;
      rank_p?: { w: number; sv: number; so: number } | null;
      championships?: { count: number; years: number[] } | null;
      /** #470 教練團奪冠（獨立於 championships，不計入總冠軍次數）。 */
      staff_championships?: StaffChampionships | null;
      /** #471 二軍總冠軍（冠軍賽出賽成員＋唯一同名的二軍冠軍總教練年份；不計入 championships）。 */
      farm_championships?: PlayerFarmChampionships | null;
      teams?: { code: string; name: string; from: number; to: number }[];
      overseas?: { league: string; team: string | null; year: number }[];
      awards?: { year: number; category: string; award: string }[];
      wiki_awards?: { award: string; years: number[]; note: string | null }[];
      coach_tenures?: { team: string; role: string | null; from: number | null; to: number | null }[];
      exec_tenures?: { team: string; role: string | null; from: number | null; to: number | null }[];
      medals?: { color: string; competition: string | null; event: string | null; year: number | null }[];
      official_coach_tenures?: { year: number; team_code: string; team_name: string | null; pos: string; uniform_no: string | null }[];
      manager_stats?: { team_code: string; team_name: string | null; era_name: string | null; from_year: number | null; to_year: number | null; g: number | null; w: number | null; l: number | null; ties: number | null; win_pct: number | null; postseason: number | null; championships: number | null; not_yet_played?: boolean; record_unverified?: boolean }[];
      coach_ambiguous?: boolean;
      coach_history?: { phase: string; league: string | null; team_raw: string; team_code: string | null; pos: string; from_year: number | null; to_year: number | null; needs_review: boolean }[];
    }>(`/api/v1/players/${id}/career`),
  traits: (id: string, role: "batting" | "pitching", season?: number) =>
    clientGet<{
      season: number; role: string;
      traits: Record<string, number | string | null> | null;
      league: { p_pa: number | null; go_fo: number | null; two_strike_k_pct: number | null };
    }>(`/api/v1/players/${id}/traits?role=${role}${seasonQs(season)}`),
  advanced: (id: string, kind: "A" | "D" = "A", season?: number) =>
    clientGet<{ batting: StatRow | null; pitching: StatRow | null }>(`/api/v1/players/${id}/advanced?kind_code=${kind}${seasonQs(season)}`),
  pregame: () =>
    clientGet<PregameResponse>("/api/v1/outcome/pregame"),
  milestones: (sno: number, kind = "A", year?: number) =>
    clientGet<{ items: { player: string; text: string }[] }>(
      `/api/v1/games/${sno}/milestones?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  winprob: (sno: number, kind = "A", year?: number) =>
    clientGet<{
      span: string; completed: boolean;
      items: { evt: string | null; inning: number | null; half: string | null;
        hitter: string | null; away: number; home: number; wp: number }[];
    }>(`/api/v1/games/${sno}/winprob?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  sabr: (id: string, role: "batting" | "pitching") =>
    clientGet<{
      player_id: string; role: string;
      years: { year: number; pa?: number | null; bf?: number | null; re24: string | null;
        rnk: number | null; n: number | null; sb?: number | null; cs?: number | null; wsb?: string | null }[];
      catcher?: { year: number; runs: number; games: number; outs: number; ra9: string | null;
        cs: number | null; sba: number | null; cs_pct: number | null }[];
    }>(`/api/v1/players/${id}/sabr?role=${role}`),
  abilityCard: (id: string, season?: number) =>
    clientGet<{
      player_id: string;
      batting: { career: import("@/components/ability-card").Card; season: import("@/components/ability-card").Card };
      pitching: { career: import("@/components/ability-card").Card; season: import("@/components/ability-card").Card };
    }>(`/api/v1/players/${id}/ability-card${season ? `?season=${season}` : ""}`),
  discipline: (id: string, role: "batting" | "pitching", kind: "A" | "D" = "A", season?: number) =>
    clientGet<{
      summary: Record<string, number | null>;
      quality: Record<string, number | null>;
      quality_by_pt: Record<string, Record<string, number | null>>;
      points: { x: number; y: number; sw: boolean; wh: boolean; result: string; ev: number | null; la: number | null; pt: string | null }[];
      spray: { dir: number; dist: number; ev: number | null; la: number | null; result: string; pt: string | null }[];
      batted: { la: number; ev: number; result: string }[];
    }>(`/api/v1/players/${id}/discipline?role=${role}&kind_code=${kind}${seasonQs(season)}`),
  pitchMix: (id: string, role: "batting" | "pitching", kind: "A" | "D" = "A", season?: number) =>
    clientGet<{ items: { bucket: string; n: number; mix: { pitch_type: string; pct: number }[] }[] }>(
      `/api/v1/players/${id}/pitch-mix?role=${role}&kind_code=${kind}${seasonQs(season)}`,
    ),
  movement: (id: string, kind: "A" | "D" = "A", season?: number) =>
    clientGet<{
      throws: string | null;
      points: { pt: string; hb: number; ivb: number }[];
      summary: { pt: string; n: number; usage: number; speed: number | null; spin: number | null;
        ivb: number | null; hb: number | null;
        lg: { speed: number | null; spin: number | null; ivb: number | null; hb: number | null } }[];
      release: {
        points: { pt: string; x: number; y: number }[];
        summary: { pt: string; n: number; x: number | null; y: number | null; spread_cm: number | null }[];
        consistency_cm: number | null;
      };
    }>(`/api/v1/players/${id}/movement?kind_code=${kind}${seasonQs(season)}`),
  arsenal: (id: string, role: "batting" | "pitching", season?: number) =>
    clientGet<{ items: { pitch_type: string; n: number; usage: number; avg_speed: number | null;
      avg_spin: number | null; whiff_pct: number | null; avg_ev: number | null }[] }>(
      `/api/v1/players/${id}/arsenal?role=${role}${seasonQs(season)}`,
    ),
  gameLive: (sno: number, kind = "A", year?: number) =>
    clientGet<LiveApiResponse>(`/api/v1/games/${sno}/live?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  gameStatus: (sno: number, kind = "A", year?: number) =>
    clientGet<GameStatusResponse>(`/api/v1/games/${sno}/status?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  // 例行賽賽前看點（#396）：開賽前保存的版本＋賽後實際結果
  gamePregame: (sno: number, kind = "A", year?: number) =>
    clientGet<PregameNotesResponse>(`/api/v1/games/${sno}/pregame?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  // 打席事實流（recap 五塊／linescore 展開／逐打席換底共用；ΔRE24 由後端算）
  // 單場主審判決分布；年份未知時省略，由端點用本季。
  umpireCard: <T>(sno: number, kind = "A", year?: number) =>
    clientGet<T>(`/api/v1/games/${sno}/umpire?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  gameFacts: (sno: number, kind = "A", year?: number) =>
    clientGet<GameFacts>(`/api/v1/games/${sno}/facts?kind_code=${kind}${year ? `&season=${year}` : ""}`),
  // 全聯盟本季母體（算百分位 PR 用）
  leaders: (role: "batting" | "pitching") =>
    clientGet<{ items: StatRow[] }>(
      role === "batting"
        ? "/api/v1/season/batting-leaders?sort=ops&limit=400&min_pa=0"
        : "/api/v1/season/pitching-leaders?sort=era&limit=400&min_ip=0",
    ),
};
