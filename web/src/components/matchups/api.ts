// 對戰查詢 API 取用層（UX-MATCHUP1；UX-MATCHUP2 抽離為共用模組）。
// 只消費 MATCHUP-DATA1／ML-MATCHUP1 已核可端點；統計判定一律由 API 計算，
// 前端不得重做（紅線）。/matchups 與球員頁「分項與對戰」共用。
import { clientGet } from "@/lib/client";

export type Role = "batting" | "pitching";
export type Kind = "A" | "C" | "E";
export type Scope = "career" | "season" | "range";
export type SortKey = "plate_appearances" | "avg" | "ops" | "home_runs" | "so";
/** 生涯對手交手隊別的可信度（#201）：逐打席證據對上官方打席＝confirmed。 */
export type TeamStatus = "confirmed" | "partial" | "unknown";

/** 僅 scope=career 且首批配對時由 API 帶出；非首批與本季／區間沒有這兩欄，沿用官方隊號。 */
type OpponentTeamEvidence = {
  opp_franchises?: string[];
  opp_team_status?: TeamStatus;
};

/** 對戰資料的年度涵蓋：2026 年起每年一列，加上生涯列。 */
export type YearCoverage = { career: boolean; annual_years: number[] };

export type RosterHit = {
  id: string;
  name: string | null;
  team_code: string | null;
  team: string | null;
  franchise: string | null;
};

export type MatchupRow = OpponentTeamEvidence & {
  opp_id: string;
  opp_name: string | null;
  opp_team_code: string | null;
  opp_team: string | null;
  opp_franchise: string | null;
  plate_appearances: number;
  at_bats: number;
  hits: number;
  rbi: number;
  singles: number;
  doubles: number;
  triples: number;
  home_runs: number;
  total_bases: number;
  sac_hit: number;
  sac_fly: number;
  bb: number;
  ibb: number;
  hbp: number;
  so: number;
  ground_out: number;
  fly_out: number;
  avg: number | null;
  obp: number | null;
  slg: number | null;
  ops: number | null;
  goao: number | null;
  source_rows: number;
  from_year: number | null;
  to_year: number | null;
  strike_pct: number | null;
  ball_pct: number | null;
  swing_pct: number | null;
  first_pitch_swing_pct: number | null;
  whiff_pct: number | null;
  gb_pct: number | null;
  ld_pct: number | null;
  fb_pct: number | null;
};

export type MatchupList = {
  player_id: string;
  role: Role;
  kind_code: Kind;
  scope: Scope;
  from_year: number;
  to_year: number;
  source: string;
  /** 對戰資料含到哪一天的比賽；只查過去球季或說不出來時是 null。 */
  data_through: string | null;
  coverage: YearCoverage;
  filters: { opponent_team: string | null; opponent_id: string | null };
  sort: string;
  order: string;
  available_count: number;
  items: MatchupRow[];
};

export type PairRow = Omit<
  MatchupRow,
  | "opp_id"
  | "opp_name"
  | "opp_team_code"
  | "opp_team"
  | "opp_franchise"
  | "opp_franchises"
  | "opp_team_status"
> & {
  kind_code: Kind;
  data_through: string | null;
  hitter_name: string | null;
  pitcher_name: string | null;
  hitter_team_code: string | null;
  pitcher_team_code: string | null;
  hitter_franchise: string | null;
  pitcher_franchise: string | null;
  /** 僅 scope=career 且首批（投手 2024–2026 一／二軍有出賽）：雙方各自的交手隊別判定（#201）。 */
  hitter_franchises?: string[];
  hitter_team_status?: TeamStatus;
  pitcher_franchises?: string[];
  pitcher_team_status?: TeamStatus;
};

export type PairDetail = {
  hitter: string;
  pitcher: string;
  kind_code: Kind | null;
  scope: Scope;
  from_year: number;
  to_year: number;
  coverage: YearCoverage;
  items: PairRow[];
};

// ---- ML-MATCHUP1 洞察契約 ----

export type InsightItem = OpponentTeamEvidence & {
  opp_id: string;
  opp_name: string | null;
  opp_team_code: string | null;
  opp_franchise: string | null;
  plate_appearances: number | null;
  opportunities: number;
  avg: number | null;
  ops: number | null;
  observed_woba: number;
  expected_woba: number;
  delta_shrunk: number;
  credibility: number;
  opponent_official_opportunities: number;
};

/** 樣本覆蓋率閘門（全 scope 評估，與 query_sample 分開；勿與年度涵蓋混淆）。 */
export type InsightCoverage = {
  scope: "all_opponents";
  sampled_opportunities: number;
  official_opportunities: number;
  ratio: number;
  gate: number;
  passed: boolean;
};

export type InsightMethod = {
  metric: string;
  baseline_source?: string;
  observed_source?: string;
  expected?: string;
  sigma2?: number;
  tau2?: number | null;
  prior_strength?: number | null;
  credibility_gate: number;
  prior_available?: boolean;
  pairs_used?: number;
};

export type Sensitivity = {
  stable: boolean;
  reference_members: string[];
  variants: Record<string, string[]>;
} | null;

export type InsightsResponse = {
  player_id: string;
  role: Role;
  kind_code: Kind;
  scope: Scope;
  from_year: number;
  to_year: number;
  baseline: { woba: number | null; official_opportunities: number } | null;
  league: { woba: number; source: string } | null;
  coverage: InsightCoverage | null;
  query_sample: {
    opponent_team: string | null;
    opponents: number;
    sampled_opportunities: number;
  };
  advantages: InsightItem[];
  disadvantages: InsightItem[];
  eligible: number;
  gated_out: number;
  sample_note: string | null;
  sensitivity: Sensitivity;
  method: InsightMethod;
  disclaimer: string;
};

export type FranchiseInfo = {
  code: string;
  name: string;
  active: boolean;
  from: number;
  to: number;
};

// ---- ML-SIM1 模式 B（pa_sim）單一打席結果分布契約 ----
// 端點：GET /api/v1/outcome/plate-appearance（唯讀，request 時以既有 artifact 推論）。
// 七種互斥結果由 models/pa_sim.py 的 OUTCOMES 定義；機率為經驗貝氏收縮後的
// 打者×投手估計，win_probability／delta_wp 由經驗 next-state 轉移核加權而得。
export type PaOutcomeKey =
  | "K"
  | "BB_HBP"
  | "1B"
  | "XBH"
  | "HR"
  | "BIP_OUT"
  | "OTHER_REACH";

export type PaOutcome = {
  probability: number;
  win_probability: number;
  /** 該結果發生後的主隊勝率變化（主隊視角；呈現層才翻成打者方視角）。 */
  delta_wp: number;
  transition_level: string;
  transition_samples: number;
  /** 常態近似的模型敏感度範圍——非統計信賴區間（ml-sim1-review 殘餘風險 3）。 */
  probability_interval_90: [number, number];
};

/** 打席情境（API 的 GameState；half="1" 上半＝客隊進攻、"2" 下半＝主隊進攻）。 */
export type PaState = {
  inning: number;
  half: "1" | "2";
  bases: string;
  outs: number;
  away_score: number;
  home_score: number;
};

export type PaSimOk = {
  available: true;
  trained_through: number;
  wp_span: string;
  uncertainty_method: string;
  sample: {
    hitter_pa: number;
    pitcher_pa: number;
    direct_pa: number;
    low_sample: boolean;
    shrinkage_weight: { hitter: number; pitcher: number; direct: number };
  };
  state: PaState;
  current_win_probability: number;
  /** 各結果勝率的機率加權值；與 current 實質等效，不得當成整場預測（P2-2）。 */
  weighted_win_probability: number;
  outcomes: Record<PaOutcomeKey, PaOutcome>;
};

/** artifact 未建置／損毀／無法定位打席時的 fail-closed 回應（API 一律 200）。 */
export type PaSimUnavailable = { available: false; reason: string };

export type PaSimResponse = PaSimOk | PaSimUnavailable;

// ---- 查詢參數（唯一事實來源：deep-link 與 fetch 共用） ----

export type MatchupQuery = {
  role: Role;
  kind: Kind;
  scope: Scope;
  fromYear: number | null;
  toYear: number | null;
  /** scope=season 用的球季；沒有就由 API 的本季決定。 */
  season?: number | null;
};

function scopeParams(q: MatchupQuery): string {
  // host 已向 API 確認過本季就帶上（球員頁）；沒有就不帶，交給 API 的本季（src/cpbl/api/season.py）。
  if (q.scope === "season") return `scope=season${q.season ? `&season=${q.season}` : ""}`;
  if (q.scope === "career") return "scope=career";
  return `scope=range&from_year=${q.fromYear}&to_year=${q.toYear}`;
}

export const matchupApi = {
  searchRoster: (role: Role, q: string, limit = 12) =>
    clientGet<{ items: RosterHit[] }>(
      `/api/v1/players/roster?role=${role}&q=${encodeURIComponent(q)}&limit=${limit}`,
    ),
  list: (
    pid: string,
    q: MatchupQuery,
    opts: { team?: string | null; sort?: SortKey; order?: "asc" | "desc" } = {},
  ) => {
    let url =
      `/api/v1/players/${pid}/matchups?role=${q.role}&kind_code=${q.kind}` +
      `&${scopeParams(q)}&limit=200&sort=${opts.sort ?? "plate_appearances"}` +
      `&order=${opts.order ?? "desc"}`;
    if (opts.team) url += `&opponent_team=${opts.team}`;
    return clientGet<MatchupList>(url);
  },
  insights: (pid: string, q: MatchupQuery, team?: string | null) => {
    let url =
      `/api/v1/players/${pid}/matchups/insights?role=${q.role}` +
      `&kind_code=${q.kind}&${scopeParams(q)}&limit=3`;
    if (team) url += `&opponent_team=${team}`;
    return clientGet<InsightsResponse>(url);
  },
  pair: (hitter: string, pitcher: string, q: MatchupQuery) =>
    clientGet<PairDetail>(
      `/api/v1/matchups?hitter=${hitter}&pitcher=${pitcher}&${scopeParams(q)}`,
    ),
  franchises: () =>
    clientGet<{ items: FranchiseInfo[] }>("/api/v1/franchises"),
  /** 單一打席結果分布；情境為使用者輸入的假設狀態，非真實比賽中的打席。 */
  plateAppearance: (hitter: string, pitcher: string, state: PaState) =>
    clientGet<PaSimResponse>(
      `/api/v1/outcome/plate-appearance?hitter=${hitter}&pitcher=${pitcher}` +
        `&inning=${state.inning}&half=${state.half}&bases=${state.bases}` +
        `&outs=${state.outs}&away_score=${state.away_score}&home_score=${state.home_score}`,
    ),
  playerName: async (pid: string): Promise<string | null> => {
    const d = await clientGet<{ player: { name: string | null } | null }>(
      `/api/v1/players/${pid}/profile`,
    );
    return d.player?.name ?? null;
  },
};
