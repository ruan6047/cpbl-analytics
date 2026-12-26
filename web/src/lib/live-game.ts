import { gameTeamName } from "./teams.ts";

export type StatRow = Record<string, number | string | string[] | boolean | null | undefined>;
export type CanonicalPhase =
  | "scheduled" | "probable_announced" | "lineup_announced" | "live" | "final"
  | "postponed" | "reserved" | "unknown";
export type Availability = "not_announced" | "partial" | "announced" | "source_error" | "stale";

export type CanonicalLineup = {
  availability: Availability;
  items: { batting_order: number; player_id: string; name: string; position: string }[];
  first_observed_at?: string | null;
};

export type LivePerson = { player_id: string; name: string; yearly_count?: number | null };

export type LiveSide = {
  team: { code: string; name: string };
  score: number;
  // 隊伍層級 H/E。null = 官方未供（與「值為零」不同），舊 snapshot 也可能整個缺欄位。
  hits?: number | null;
  errors?: number | null;
  record?: { w: number | null; l: number | null; t: number | null } | null;
  inning_score: Record<string, unknown>[];
  lineup: CanonicalLineup;
  hitters: Record<string, unknown>[];
  pitchers: Record<string, unknown>[];
  probable_pitcher: { availability: "not_announced" };
};

export type LiveDecisions = {
  winning_pitcher: LivePerson | null;
  losing_pitcher: LivePerson | null;
  closer: LivePerson | null;
  mvp: LivePerson | null;
};

export type LiveTrackman = {
  pitch_call: string | null; tagged_pitch_type: string | null;
  rel_speed: number | null; plate_loc_side: number | null; plate_loc_height: number | null;
  exit_speed: number | null; launch_angle: number | null; hit_spin_rate: number | null;
  hit_distance: number | null; hit_hang_time: number | null;
  /** API 賽中推算的細分球種（cpbl.models.pitch_type_live）；樣本不足或輸入缺欄為 null。舊快照不帶此欄。 */
  pitch_type_est?: string | null; spin_rate?: number | null;
};

export type LiveSnapshot = {
  game_id: string;
  game_sno: number;
  kind_code: string;
  phase: CanonicalPhase;
  raw_status: string | null;
  starts_at?: string | null;
  inning: number | null;
  half: string | number | null;
  event_count: number;
  tracking_count: number;
  tracking_availability: "not_announced" | "pending" | "available" | "unknown";
  poll_after_seconds: number | null;
  freshness: "fresh" | "stale" | "final";
  source_status: "ok" | "error";
  stale_after_seconds: number | null;
  source: { fetched_at: string | null; version?: string | null; last_error_at?: string | null };
  away: LiveSide;
  home: LiveSide;
  livelog: (Record<string, unknown> & { trackman?: LiveTrackman | null })[];
  // 以下為 LIVE-SNAPSHOT-FIELDS1 additive 欄位；舊 snapshot 可能整個缺，故全為 optional。
  decisions?: LiveDecisions | null;
  venue?: string | null;
  umpires?: { job: string; name: string }[];
  // 官方權威旗標：true = 該球場不配置 TrackMan。undefined = 舊 snapshot 未帶。
  skip_trackman?: boolean | null;
  /** 完賽快照的逐球沿用自最後一份賽中快照時才出現（#210）；官方 final 自帶逐球時不會有。 */
  tracking_carryover?: {
    carried: number; from_fetched_at: string | null; from_version?: string | null;
  } | null;
};

/** 完賽後 DB 尚無逐球、改顯示賽中擷取逐球時的覆蓋揭露（#210）。 */
export type LiveCaptureCoverage = {
  /** 已取得 TrackMan 的球數 N。 */
  captured: number;
  /** LiveLog 中的投球事件數 M（同事件鍵只算一次，「比賽結束」列不重算）。 */
  pitches: number;
  /** 至少缺一球的打席數 x。 */
  incomplete_pas: number;
  /** 有投球事件的打席數 y。 */
  pas: number;
  /** 缺球打席內每個事件鍵 → 該打席缺幾球；供逐球面板就地標示。 */
  missing_by_event: Record<string, number>;
  /** 沿用來源：最後一份賽中快照的擷取時間。 */
  captured_at: string | null;
};

export type LiveApiResponse = {
  game: StatRow | null;
  scoreboard: StatRow[];
  livelog: StatRow[];
  batting: StatRow[];
  pitching: StatRow[];
  people: Record<string, string>;
  records: Record<string, { w: number; l: number; form: string }>;
  batter_avg: Record<string, number>;
  detail: StatRow | null;
  decisions?: Record<string, "W" | "L" | "SV" | "HLD">;
  decision_counts?: unknown;
  has_tracking: boolean;
  tracking: unknown[];
  spray?: unknown[];
  live_snapshot: LiveSnapshot | null;
  /** 僅在完賽＋DB 無逐球＋快照有賽中擷取逐球時存在；此時 `tracking` 來自快照、
   *  `has_tracking` 仍是 DB 值，分析與主審頁籤因此維持只用 DB。 */
  live_capture?: LiveCaptureCoverage | null;
};

export type GameStatusResponse = {
  canonical_phase: CanonicalPhase;
  live_snapshot: LiveSnapshot | null;
};

const PHASE_LABEL: Record<CanonicalPhase, string> = {
  scheduled: "未開賽",
  probable_announced: "賽前資訊已更新",
  lineup_announced: "先發名單已公布",
  live: "比賽進行中",
  final: "比賽結束",
  postponed: "延期",
  reserved: "保留比賽",
  unknown: "狀態確認中",
};

export const phaseLabel = (phase: CanonicalPhase) => PHASE_LABEL[phase];

export const isTopHalf = (half: LiveSnapshot["half"]): boolean => half === "top" || String(half) === "1";

// 2026 起的季後 E／C 比分不能自證完賽（#237）：2026/E/1 官方 17:52 回 (PresentStatus=1,
// GameResult='')、HomeScore=3，是比賽中途的部分比分。⛔ 與後端 `cpbl.completion` 的
// `POSTSEASON_OFFICIAL_KINDS`／`DAILY_CHAIN_FINAL_FROM_YEAR` 同一組值，勿單邊改。
const OFFICIAL_COMPLETION_KINDS = new Set(["E", "C"]);
const OFFICIAL_COMPLETION_FROM_YEAR = 2026;

export const requiresOfficialCompletion = (kind: unknown, year: unknown): boolean =>
  OFFICIAL_COMPLETION_KINDS.has(String(kind ?? "")) && Number(year) >= OFFICIAL_COMPLETION_FROM_YEAR;

/** 受官方判準管轄的場次回後端 `completed`（官方 final／完賽證據）；舊 API 沒有該欄＝
 *  未完賽（寧可少顯示一場賽果，也不把賽中比分畫成終場）。不受管轄者回 `undefined`＝
 *  呼叫端沿用比分判斷。
 *  例外（#90）：2026 年以前的非季後場次，後端說完賽就算完賽，讓有證據的 0:0 和局顯示得出來；
 *  刻意只加不減，`false`／缺欄仍看比分。季後 E／C 刻意不含：單場頁以 `=== true` 決定要不要
 *  載入「下一場觀戰報告」，納入會讓所有舊季後賽都去載入。 */
export const officialCompletionOf = (
  g: { kind_code?: unknown; year?: unknown; completed?: unknown },
): boolean | undefined => {
  if (requiresOfficialCompletion(g.kind_code, g.year)) return g.completed === true;
  const historical = Number(g.year) < OFFICIAL_COMPLETION_FROM_YEAR
    && !OFFICIAL_COMPLETION_KINDS.has(String(g.kind_code ?? ""));
  return historical && g.completed === true ? true : undefined;
};

/** 列表類（月曆／首頁右欄／季後資訊截至）的「有賽果」判定：先看 `officialCompletionOf`，
 *  它沒有結論時沿用原本的比分 > 0。 */
export const hasFinalResult = (
  g: { kind_code?: unknown; year?: unknown; completed?: unknown; away_score?: unknown; home_score?: unknown },
): boolean => officialCompletionOf(g) ?? (Number(g.away_score) || 0) + (Number(g.home_score) || 0) > 0;

/** 完賽結論可否顯示。`officialCompleted` 只在受官方判準管轄時傳（見 `officialCompletionOf`）：
 *  沒有 snapshot 時以它為準、比分不作依據；未傳＝原本的比分判斷。 */
export const canShowPostgameConclusions = (
  snapshot: LiveSnapshot | null,
  scoreTotal: number,
  officialCompleted?: boolean,
): boolean => snapshot === null && officialCompleted !== undefined
  ? officialCompleted
  : scoreTotal > 0 && (snapshot === null || snapshot.phase === "final");

/** #345：DB 列與即時快照對同一場「是否終場、比分多少」說法不一時，單場頁採哪一邊。
 *  來源優先序：**DB 已完賽時終場比分以 DB 為準**；快照只有 phase=final 且比分與 DB 完全相同才疊加。
 *  - `db_final`：DB `completed === true`（官方 final／證據）而快照不是 final（G4 2026-10-21：DB 4:5 完賽、
 *    快照停在 live 4:4 下11局約 21 分鐘），或快照 final 但比分與 DB 不同（plan-2：DB 補成 6:0、快照仍 0:0）。
 *    不疊快照，走 DB 完賽路徑。
 *  - `final_pending`：終場比分未經證實——快照 final 0:0 而 DB 未完賽（G3 形狀），或 DB 完賽但 DB 比分缺值。
 *    頁面顯示「已結束、資料更新中」，⛔ 不畫比分。
 *  - `as_is`：其餘一律照舊；DB 完賽 0:0（有證據的真和局）與快照一致或無快照時也是 as_is，⛔ 不轉待確認。
 *  只管轄 2026 起 E／C（`requiresOfficialCompletion`；有快照以快照身分判管轄，否則用 DB 列）；
 *  A／D／歷史年份永遠 `as_is`。⛔ 不另立完賽規則：完賽只讀 DB `completed` 嚴格 true，比分只決定顯示哪一邊。
 *  `game` 必須是 `applyLiveSnapshot` 覆蓋**前**的 DB 原始列。 */
export type SnapshotReconciliation = "db_final" | "final_pending" | "as_is";

export function reconcileLiveSnapshot(
  game: { completed?: unknown; away_score?: unknown; home_score?: unknown; kind_code?: unknown; year?: unknown }
    | null | undefined,
  snapshot: LiveSnapshot | null | undefined,
): SnapshotReconciliation {
  const [kind, year] = snapshot
    ? [snapshot.kind_code, snapshot.game_id.slice(0, 4)] : [game?.kind_code, game?.year];
  if (!requiresOfficialCompletion(kind, year)) return "as_is";
  if (game?.completed === true) {
    const away = knownCount(game?.away_score);
    const home = knownCount(game?.home_score);
    if (away === null || home === null) return "final_pending";
    if (!snapshot) return "as_is";
    return snapshot.phase === "final" && knownCount(snapshot.away.score) === away
      && knownCount(snapshot.home.score) === home ? "as_is" : "db_final";
  }
  if (snapshot?.phase === "final"
      && (Number(snapshot.away.score) || 0) + (Number(snapshot.home.score) || 0) === 0) return "final_pending";
  return "as_is";
}

/** 快照停更（stale／來源錯誤）或終場比分待確認時，開著的頁面重抓完整 `/live` 的最短間隔。
 *  `/status` 只帶快照，快照不動時看不到 DB 已完賽（#345 G4），故須定期重抓 DB 列。 */
export const LIVE_REFETCH_MS = 60_000;

export function liveRefetchDue(
  snapshot: LiveSnapshot | null,
  finalPending: boolean,
  lastFullAtMs: number,
  nowMs: number,
): boolean {
  const stalled = snapshot !== null && snapshot.phase !== "final"
    && (snapshot.freshness === "stale" || snapshot.source_status === "error");
  return (finalPending || stalled) && nowMs - lastFullAtMs >= LIVE_REFETCH_MS;
}

/** 局數是否為真值。worker 對未開打場次仍回 `inning=1／half=1` 佔位（生產實測
 *  SCHEDULED 場 inning=1、event_count=0；FINISHED 場 inning=9、half=2 為真值），
 *  故不可只判 `inning` truthy，否則未開賽會顯示「▲ 1 局」。判準＝比賽確實打過：
 *  live／final 一律成立，其餘 phase（保留賽等可能已打數局）改以 event_count 認定。 */
export const hasStartedPlay = (snapshot: LiveSnapshot): boolean =>
  snapshot.phase === "live" || snapshot.phase === "final" || snapshot.event_count > 0;

/** 狀態列與 aria-live 共用的局數文案；未開打回 null 讓呼叫端顯示「等待賽況」。 */
export const inningLabel = (
  snapshot: LiveSnapshot,
  style: "glyph" | "text",
): string | null => {
  if (!hasStartedPlay(snapshot) || !snapshot.inning) return null;
  const top = isTopHalf(snapshot.half);
  return style === "glyph"
    ? `${top ? "▲" : "▼"} ${snapshot.inning} 局`
    : `${top ? "上" : "下"}${snapshot.inning}局`;
};

/** status 輪詢的 snapshot 決策。`incoming` 為 null 時一般視為來源中斷並保留 last-known-good；
 *  唯一例外（#237）是最近成功的完整 payload 明確 `completed === true` 且本頁從未取得 snapshot
 *  （`previous === null`）——完賽場本就沒有即時快照，屬正常缺失而非中斷。
 *  ⛔ 只認嚴格布林 true，不以比分／時間推斷完賽，也不合成 snapshot。
 *  #345：DB 已完賽時收到非 final 或比分與 DB 不同的快照（`db_final`）一律不接回，也不算中斷——
 *  頁面已走 DB 完賽路徑，停更或比分未更新的快照不得再把它拉回「進行中」或舊比分。
 *  `context` 帶 DB 原始列的 `completed`／`away_score`／`home_score`（覆蓋前）。 */
export function resolveStatusSnapshot(
  previous: LiveSnapshot | null,
  incoming: LiveSnapshot | null,
  context: { completed?: unknown; away_score?: unknown; home_score?: unknown } = {},
) {
  if (!incoming) {
    const expectedAbsence = previous === null && context.completed === true;
    return { accepted: false, interrupted: !expectedAbsence, snapshot: previous };
  }
  if (reconcileLiveSnapshot(context, incoming) === "db_final") {
    return { accepted: false, interrupted: false, snapshot: previous };
  }
  return {
    accepted: true,
    interrupted: incoming.source_status === "error" || incoming.freshness === "stale",
    snapshot: incoming,
  };
}

/** 逐球追蹤缺資料的文案。實測 TrackMan 是賽後才發布（2026-A-234 完賽當下 0/260，
 *  約四小時後 249/260），故賽中缺資料是常態、不是球場沒設備。只有官方 `skip_trackman`
 *  明確為 true 時才可說該場地不提供；未知一律用中性文案。 */
export const trackingPendingMessage = (snapshot: LiveSnapshot | null): string =>
  trackingEmptyMessage(snapshot, "無進壘點、球種與球速");

/** 逐球追蹤缺資料時的文案，`what` 描述因此看不到什麼。
 *
 *  三態必須分流，因為「沒有資料」的原因不同、能說的話也不同：
 *  - `unavailable`（官方 skip_trackman=true）：唯一可以說「場地未配置設備」的情況。
 *  - `expected`（skip_trackman=false）：場地有設備，只是還沒發布——實測 TrackMan 是
 *    賽後才補（2026-A-234 完賽當下 0/260、約四小時後 249/260），完賽當下沒有是常態。
 *  - `unknown`（舊 snapshot 或無 snapshot）：不得推測原因，只陳述沒有資料。 */
export const trackingEmptyMessage = (
  snapshot: LiveSnapshot | null,
  what: string,
): string => {
  const availability = trackmanAvailability(snapshot);
  if (availability === "unavailable") return `本場地未配置逐球追蹤設備，${what}。`;
  if (snapshot && snapshot.phase !== "final") {
    return `賽中逐球追蹤尚在整理，${what}；完賽資料補齊後再顯示。`;
  }
  // carried 賽中快照是不可變的 final：它只證明擷取當下沒有官方逐球，顯示期間官方可能已發布、
  // 只是 DB 尚未入庫，⛔ 故此處只陳述本頁資料庫的狀態，不斷言官方目前的發布狀態。
  if (snapshot?.tracking_carryover) return `本場正式逐球追蹤尚未入庫，${what}。`;
  if (availability === "expected") return `本場逐球追蹤資料尚未發布，${what}。`;
  return `本場無逐球追蹤資料，${what}。`;
};

export function lineupMessage(
  availability: Availability,
  freshness: LiveSnapshot["freshness"],
  sourceStatus: LiveSnapshot["source_status"],
): string {
  if (sourceStatus === "error") return "來源中斷（保留最近名單）";
  if (freshness === "stale") return "資料可能已過期（保留最近名單）";
  if (availability === "announced") return "已公布";
  if (availability === "partial") return "部分公布";
  if (availability === "source_error") return "來源中斷";
  if (availability === "stale") return "資料可能已過期";
  return "尚未公布";
}

/** `finalPending`（#345）：快照 final 但終場比分待確認時不停輪詢，改每 `LIVE_REFETCH_MS` 一次。 */
export function nextPollDelay(snapshot: LiveSnapshot | null, visible: boolean, finalPending = false): number | null {
  if (!visible) return null;
  if (finalPending) return LIVE_REFETCH_MS;
  if (snapshot?.phase === "final") return null;
  if (snapshot?.phase === "live") return Math.max(10, snapshot.poll_after_seconds ?? 12) * 1_000;
  return 60_000;
}

export function shouldFetchLivePayload(current: LiveSnapshot | null, next: LiveSnapshot | null): boolean {
  if (!next) return false;
  if (!current) return true;
  return next.event_count !== current.event_count
    || next.tracking_count !== current.tracking_count
    || next.phase !== current.phase
    || next.source.version !== current.source.version;
}

/**
 * 頂部記分條顯示的是「現在」的總比分，必須以 canonical snapshot 的隊伍累計分數為準。
 * LiveLog 的 VisitingScore／HomeScore 屬於單一事件的歷程欄位，官方可能先更新逐局／累計
 * 分數、稍後才回填事件列；直接拿最後一列會把即時比分倒退。靜態舊 payload 沒有總分時，
 * 才安全降階到該事件的比分。
 */
export function liveScorebarScores(
  game: { away_score?: unknown; home_score?: unknown },
  event: { visiting_score?: unknown; home_score?: unknown },
): { away: number; home: number } {
  const score = (current: unknown, fallback: unknown) => {
    const value = current === null || current === undefined || current === "" ? NaN : Number(current);
    return Number.isFinite(value) ? value : Number(fallback) || 0;
  };
  return {
    away: score(game.away_score, event.visiting_score),
    home: score(game.home_score, event.home_score),
  };
}

/** 收合打席顯示整個打席的實際用球數，而非目前藏起來的球數。 */
export const plateAppearancePitchCountLabel = (pitchCount: number): string => `（${pitchCount} 球）`;

const snake = (key: string) => key
  .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
  .replace(/([A-Z]+)([A-Z][a-z])/g, "$1_$2")
  .toLowerCase();

const bool = (value: unknown) => value === true || value === 1 || value === "1" || value === "true";

function normalized(row: Record<string, unknown>): StatRow {
  const result: StatRow = {};
  for (const [key, value] of Object.entries(row)) {
    const normalizedKey = snake(key);
    result[normalizedKey] = key.startsWith("Is") ? bool(value) : value as StatRow[string];
  }
  return result;
}

// key 必須等於 snake() 對官方欄位的實際輸出。曾把 RunBattedINCnt 手寫成
// run_batted_incnt（少一個底線），使打點／觸身／盜壘整欄空白且測試靜默通過；
// tests/test_live_game_backend.py 以真實 payload 的 key 集合守住這件事。
//
// 註：滿貫（GrandSlamHomerunCnt）、致勝打點（GameWinningRbiCnt）、背號
// （HitterUniformNo）、個人失誤、IsMvp、RoleType 是主站 box/getlive 專有，
// stats 站永遠不供，故賽中算不出來——不列 alias，由呼叫端 fail-closed。
const BATTER_ALIASES: Record<string, string> = {
  hit_cnt: "at_bats", hitting_cnt: "hits", run_batted_in_cnt: "rbi", score_cnt: "runs",
  one_base_hit_cnt: "singles", two_base_hit_cnt: "doubles", three_base_hit_cnt: "triples",
  home_run_cnt: "home_runs", double_play_bat_cnt: "gidp",
  sacrifice_hit_cnt: "sac_hit", sacrifice_fly_cnt: "sac_fly", bases_on_balls_cnt: "bb",
  intentional_bases_on_balls_cnt: "ibb", hit_by_pitch_cnt: "hbp", strike_out_cnt: "so",
  steal_base_ok_cnt: "sb", steal_base_fail_cnt: "cs",
};

// 投手側同理：GameResult／IsCompleteGame／IsShoutOut／GameHigherSpeedPitch 主站專有，
// 故完投、完封、最速球賽中不可得（保留 alias 供 DB 路徑沿用同一組正規化）。
const PITCHER_ALIASES: Record<string, string> = {
  inning_pitched_div3_cnt: "inning_pitched_div3", hitting_cnt: "hits", home_run_cnt: "home_runs",
  sacrifice_hit_cnt: "sac_hit", sacrifice_fly_cnt: "sac_fly", bases_on_balls_cnt: "bb",
  intentional_bases_on_balls_cnt: "ibb", hit_by_pitch_cnt: "hbp", strike_out_cnt: "so",
  wild_pitch_cnt: "wild_pitch", balk_cnt: "balk", run_cnt: "runs", earned_run_cnt: "earned_runs",
  relief_point_cnt: "relief_point", game_higher_speed_pitch: "max_speed",
  pitcher_uniform_no: "uniform_no", is_shout_out: "is_shutout",
};

function aliases(row: StatRow, mapping: Record<string, string>): StatRow {
  const result = { ...row };
  for (const [from, to] of Object.entries(mapping)) if (from in row) result[to] = row[from];
  return result;
}

function boxRows(side: "1" | "2", rows: Record<string, unknown>[], kind: "batter" | "pitcher"): StatRow[] {
  const mapping = kind === "batter" ? BATTER_ALIASES : PITCHER_ALIASES;
  return rows.map((row) => ({ ...aliases(normalized(row), mapping), visiting_home_type: side } as StatRow));
}

function lineupPositions(snapshot: LiveSnapshot) {
  return new Map([
    ...snapshot.away.lineup.items.map((item) => [item.player_id, item.position] as const),
    ...snapshot.home.lineup.items.map((item) => [item.player_id, item.position] as const),
  ]);
}

function liveLog(snapshot: LiveSnapshot): StatRow[] {
  const positions = lineupPositions(snapshot);
  let away = 0;
  let home = 0;
  return snapshot.livelog.map((raw) => {
    const row = normalized(raw);
    const nextAway = Number(row.visiting_score ?? away);
    const nextHome = Number(row.home_score ?? home);
    const scored = nextAway > away || nextHome > home || bool(row.is_score_cnt);
    away = nextAway;
    home = nextHome;
    const content = String(row.content ?? "");
    return {
      ...row,
      defend_station_code: row.defend_station_code
        ?? positions.get(String(row.hitter_acnt ?? "")) ?? null,
      is_score: scored,
      is_ball: bool(row.is_ball) || /壞球/.test(content),
      is_strike: bool(row.is_strike) || /好球|揮空|界外/.test(content),
    };
  });
}

/** 記分板 R/H/E 的 H、E。
 *
 *  官方在隊伍層級就給 `HittingCnt`／`ErrorCnt`，直接採用。舊做法從 hitters 加總，
 *  但 stats 站的打者列**沒有** error 欄位（個人失誤是主站 box 專有），故 E 恆為 0——
 *  實測 2026-A-234 統一官方 ErrorCnt=1、畫面卻印 0。缺值回 null 讓呈現端顯示「—」，
 *  不可回退成 0，否則「未知」會被寫成「沒有失誤」。 */
function teamTotals(side: LiveSide, hitters: StatRow[]) {
  const summedHits = hitters.reduce((sum, row) => sum + Number(row.hits ?? 0), 0);
  return {
    hits: side.hits ?? (hitters.length ? summedHits : null),
    errors: side.errors ?? null,
  };
}

function scoreRows(side: "1" | "2", rows: Record<string, unknown>[]): StatRow[] {
  return rows.map((raw) => {
    const row = normalized(raw);
    return {
      visiting_home_type: side,
      inning_seq: Number(row.seq ?? 0),
      score_cnt: Number(row.score ?? 0),
      // canonical snapshot 只有全場 box totals，沒有逐局 H/E；unknown 不可偽造成第一局數值。
      hitting_cnt: null,
      error_cnt: null,
    };
  });
}

const present = (value: unknown) => value !== null && value !== undefined && value !== "";

/** 官方 PreExeDate 是台北當地無時區字串（實測 "2026-10-09T17:05:00"），取日期段即賽事日期。
 *  只收這種無時區形狀：帶 Z／offset 時前 10 字可能是別的時區的日期，回 null 不猜、也不換算。 */
function snapshotGameDate(snapshot: LiveSnapshot): string | null {
  const match = /^(\d{4}-\d{2}-\d{2})(T\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$/.exec(snapshot.starts_at ?? "");
  return match ? match[1] : null;
}

/** 非負整數（0 是有效已知值）；null／undefined／空字串／非整數／負數／NaN 一律回 null＝未知。
 *  字串只收純數字（官方欄位可能以字串傳），不做任何四捨五入。 */
export const knownCount = (value: unknown): number | null => {
  const n = typeof value === "number" ? value
    : typeof value === "string" && /^\d+$/.test(value.trim()) ? Number(value) : Number.NaN;
  return Number.isInteger(n) && n >= 0 ? n : null;
};

/** #237：完賽投手表優先 DB 持久值（IP pair 與球數），其餘欄位、名單、順序沿用 snapshot。
 *
 *  只在三件事同時成立時採用：後端 `game.completed` 嚴格為 true、snapshot 已是 final、且 DB 的
 *  年／賽別／場號與 snapshot 相同（帶 year／kind_code／game_sno 的持久列也必須相符）。投手以
 *  `pitcher_acnt`＋`visiting_home_type`（1 客／2 主）唯一配對，歧義（0 或多列）不採。
 *  IP 是原子 pair（`inning_pitched_cnt` 整局＋`inning_pitched_div3` 餘數 0..2）：兩欄皆有效才整對
 *  採用，絕不拼出「持久整局＋即時餘數」；球數獨立判定。無效＝保留即時值，不造數。 */
function preferPersistedPitching(response: LiveApiResponse, snapshot: LiveSnapshot, rows: StatRow[]): StatRow[] {
  const game = response.game;
  const year = Number(snapshot.game_id.slice(0, 4));
  if (!game || game.completed !== true || snapshot.phase !== "final" || Number(game.year) !== year
      || String(game.kind_code ?? "") !== snapshot.kind_code || Number(game.game_sno) !== snapshot.game_sno) {
    return rows;
  }
  const persisted = response.pitching.filter((p) =>
    (!present(p.year) || Number(p.year) === year)
    && (!present(p.kind_code) || String(p.kind_code) === snapshot.kind_code)
    && (!present(p.game_sno) || Number(p.game_sno) === snapshot.game_sno));
  return rows.map((row) => {
    const id = String(row.pitcher_acnt ?? "");
    const matches = id ? persisted.filter((p) => String(p.pitcher_acnt ?? "") === id
      && String(p.visiting_home_type ?? "") === String(row.visiting_home_type)) : [];
    if (matches.length !== 1) return row;
    const [p] = matches;
    const whole = knownCount(p.inning_pitched_cnt);
    const div3 = knownCount(p.inning_pitched_div3);
    const pitches = knownCount(p.pitch_cnt);
    return {
      ...row,
      ...(whole !== null && div3 !== null && div3 <= 2
        ? { inning_pitched_cnt: whole, inning_pitched_div3: div3 } : {}),
      ...(pitches !== null ? { pitch_cnt: pitches } : {}),
    };
  });
}

/** #268 R2：單場頁的隊名走與首頁、日曆**同一條**顯示規則（`teams.ts` 的 `gameTeamName`）。
 *  官方對未開打的台灣大賽 C 列給空白隊名、隊碼正確；首頁與日曆在取數入口補名，單場頁的入口
 *  （本函式）原本沒有，於是 H1 只剩「對」。只補**空白**的一側：有名稱的一律原樣（不改寫官方名），
 *  不認得的隊碼仍為空（不猜）；沒有可補時回傳同一個物件。 */
function withBlankTeamNames(response: LiveApiResponse): LiveApiResponse {
  const game = response.game;
  if (!game) return response;
  const fill = (codeKey: string, nameKey: string): Record<string, string> => {
    const name = game[nameKey];
    if (typeof name === "string" ? name.trim() !== "" : name != null) return {};
    const code = game[codeKey];
    const shown = gameTeamName(typeof code === "string" ? code : null, "");
    return shown ? { [nameKey]: shown } : {};
  };
  const patch = { ...fill("away_team_code", "away_team_name"), ...fill("home_team_code", "home_team_name") };
  return Object.keys(patch).length ? { ...response, game: { ...game, ...patch } } : response;
}

/** 將 Redis canonical snapshot 疊到既有 DB payload；沒有 snapshot 時只補空白隊名（見上），其餘完全向後相容。
 *  #345：DB 已完賽而快照非 final（`db_final`）時丟棄快照，頁面與 #337 焦點檢查都走 DB 完賽路徑。 */
export function applyLiveSnapshot(response: LiveApiResponse): LiveApiResponse {
  const snapshot = response.live_snapshot;
  if (!snapshot) return withBlankTeamNames(response);
  if (reconcileLiveSnapshot(response.game, snapshot) === "db_final") {
    return withBlankTeamNames({ ...response, live_snapshot: null });
  }
  return withBlankTeamNames(overlaySnapshot(response, snapshot));
}

/** #345 修正前的疊加（不對帳，有快照就疊）：只給 W3 負控用，⛔ 頁面不得呼叫。 */
export function applyLiveSnapshotUnreconciled(response: LiveApiResponse): LiveApiResponse {
  const snapshot = response.live_snapshot;
  return withBlankTeamNames(snapshot ? overlaySnapshot(response, snapshot) : response);
}

/** 單場頁頂部對這一場陳述的事實（#345 W3 機械檢查用）：逐條照 game-live-page.tsx 的分支——
 *  終場比分待確認（`final_pending`）→ 頁面完賽判定（`canShowPostgameConclusions`）→ 快照 phase。
 *  `overlay` 只給負控換成修正前的疊加函式，證明檢查抓得到原缺陷。 */
export type GamePageStatus =
  | { kind: "final_pending"; label: string }
  | { kind: "final" | "live" | "other"; label: string; away: number; home: number; interrupted: boolean };

export const FINAL_PENDING_LABEL = "已結束、資料更新中";

export function gamePageStatus(
  raw: LiveApiResponse,
  overlay: (response: LiveApiResponse) => LiveApiResponse = applyLiveSnapshot,
  reconcile: typeof reconcileLiveSnapshot = reconcileLiveSnapshot,
): GamePageStatus {
  const data = overlay(raw);
  const snapshot = data.live_snapshot ?? null;
  if (reconcile(raw.game, snapshot) === "final_pending") return { kind: "final_pending", label: FINAL_PENDING_LABEL };
  const g = data.game ?? {};
  const away = Number(g.away_score) || 0;
  const home = Number(g.home_score) || 0;
  const interrupted = snapshot?.freshness === "stale" || snapshot?.source_status === "error";
  const completed = canShowPostgameConclusions(snapshot, away + home, officialCompletionOf(g));
  // 有快照時記分條狀態章照快照 phase 寫（game-board ScoreBar）；完賽而無快照時中央格寫「終場」。
  const kind = snapshot?.phase === "final" || (completed && !snapshot) ? "final"
    : snapshot?.phase === "live" ? "live" : "other";
  const label = snapshot ? phaseLabel(snapshot.phase) : completed ? "終場" : "—";
  return { kind, label, away, home, interrupted };
}

function overlaySnapshot(response: LiveApiResponse, snapshot: LiveSnapshot): LiveApiResponse {
  const awayBatting = boxRows("1", snapshot.away.hitters, "batter");
  const homeBatting = boxRows("2", snapshot.home.hitters, "batter");
  const batting = [...awayBatting, ...homeBatting];
  const awayTotals = teamTotals(snapshot.away, awayBatting);
  const homeTotals = teamTotals(snapshot.home, homeBatting);
  // DB 尚未補資料時，決勝改由 snapshot 供；DB 有值一律以 DB 為準（不倒退）。
  const fromDb = Object.keys(response.decisions ?? {}).length > 0;
  const decisions = fromDb ? response.decisions : snapshotDecisions(snapshot);
  // 決勝資訊列讀的是 game.*_pitcher_id + people，與上面的 acnt→代碼 map 是兩條路徑，
  // 兩邊都要接，否則賽後頁面「勝投／敗投／救援／MVP」整列空白。
  const decisionIds = fromDb ? {} : snapshotDecisionIds(snapshot);
  const decisionPeople = fromDb ? {} : snapshotPeople(snapshot);
  // MVP 卡沿用既有的 is_mvp 掃描（box 旗標是主站專有，stats 站不供），這裡以 snapshot
  // 的 MVP acnt 在 box 列上補旗標，讓成績行與本季次數不必另寫一套呈現路徑。
  const mvpId = fromDb ? null : snapshot.decisions?.mvp?.player_id ?? null;
  const markMvp = (rows: StatRow[], key: "hitter_acnt" | "pitcher_acnt") =>
    mvpId ? rows.map((row) => (String(row[key]) === mvpId ? { ...row, is_mvp: true } : row)) : rows;
  // #237：完賽且身份一致時 IP／球數優先 DB 持久值（見 preferPersistedPitching）。
  const pitching = preferPersistedPitching(response, snapshot, [
    ...boxRows("1", snapshot.away.pitchers, "pitcher"),
    ...boxRows("2", snapshot.home.pitchers, "pitcher"),
  ]);
  // A 賽別由 API 回截至該場（含入庫前的本場）。快照 Avg 有時是賽前值、有時已含本場，不疊（#394）。
  const batterAvg = snapshot.kind_code === "A" ? {} : Object.fromEntries(batting.flatMap((row) => {
    const id = String(row.hitter_acnt ?? "");
    return id && row.avg != null ? [[id, Number(row.avg)]] : [];
  }));

  return {
    ...response,
    game: {
      ...(response.game ?? {}),
      // 頁首郵戳（日期＋球場）：DB 無列或該欄空（#237 E1 尚未導入）時改用 snapshot 的官方
      // PreExeDate／Field.Abbe；DB 有值一律優先。⛔ snapshot 也沒有就維持 null，不補 completed。
      game_date: present(response.game?.game_date) ? response.game?.game_date : snapshotGameDate(snapshot),
      venue: present(response.game?.venue) ? response.game?.venue : snapshot.venue || null,
      year: Number(snapshot.game_id.slice(0, 4)),
      kind_code: snapshot.kind_code,
      game_sno: snapshot.game_sno,
      away_team_code: snapshot.away.team.code,
      away_team_name: snapshot.away.team.name,
      away_score: snapshot.away.score,
      away_hits: awayTotals.hits,
      away_errors: awayTotals.errors,
      home_team_code: snapshot.home.team.code,
      home_team_name: snapshot.home.team.name,
      home_score: snapshot.home.score,
      home_hits: homeTotals.hits,
      home_errors: homeTotals.errors,
      ...decisionIds,
    },
    livelog: liveLog(snapshot),
    batting: markMvp(batting, "hitter_acnt"),
    pitching: markMvp(pitching, "pitcher_acnt"),
    // 官方 MVP.YearlyCount＝本季第 N 次；DB 未補資料時沿用它顯示「本季第 N 次」。
    decision_counts: fromDb || snapshot.decisions?.mvp?.yearly_count == null
      ? response.decision_counts
      : { ...(response.decision_counts as object ?? {}), mvp: snapshot.decisions.mvp.yearly_count },
    scoreboard: [
      ...scoreRows("1", snapshot.away.inning_score),
      ...scoreRows("2", snapshot.home.inning_score),
    ],
    batter_avg: { ...response.batter_avg, ...batterAvg },
    people: { ...response.people, ...decisionPeople },
    decisions,
    ...trackingSource(response, snapshot),
  };
}

/** 逐球來源：DB 有任何逐球一律優先；賽中用快照；完賽 DB 無逐球時才用賽中擷取的沿用逐球。
 *  沿用時 `has_tracking` 刻意保留 DB 值——分析頁籤的落點圖與主審判決分布只吃 DB。 */
function trackingSource(response: LiveApiResponse, snapshot: LiveSnapshot) {
  if (snapshot.phase !== "final") {
    const tracking = liveTracking(snapshot);
    return { tracking, has_tracking: tracking.length > 0, live_capture: null };
  }
  const captured = response.has_tracking || !snapshot.tracking_carryover ? [] : liveTracking(snapshot);
  if (captured.length === 0) {
    return { tracking: response.tracking, has_tracking: response.has_tracking, live_capture: null };
  }
  return {
    tracking: captured, has_tracking: response.has_tracking, live_capture: liveCaptureCoverage(snapshot),
  };
}

/**
 * TrackMan 尚未發布 PitchCall 時，使用同一筆官方 LiveLog 的直接判決欄位降階。
 * 回傳值只供既有逐球 UI 的顏色／文案共用；不是把官方 IsBall／IsStrike 偽裝成 TrackMan
 * PitchCall。任何無法明確判定的事件一律保持 null。
 */
export function officialLivePitchCall(event: Record<string, unknown>, trackmanCall: string | null): string | null {
  if (trackmanCall) return trackmanCall;
  const content = String(event.Content ?? "");
  // 擊出事件的 IsStrike 通常也為 1，故必須先保留官方文字所表達的界外／場內差異。
  if (content.includes("界外")) return "FoulBallNotFieldable";
  if (content.includes("擊出")) return "InPlay";
  if (bool(event.IsBall)) return "BallCalled";
  if (bool(event.IsStrike)) return content.includes("揮棒落空") ? "StrikeSwinging" : "StrikeCalled";
  return null;
}

function plateAppearanceGroups(snapshot: LiveSnapshot): LiveSnapshot["livelog"][] {
  const groups: LiveSnapshot["livelog"][] = [];
  for (const event of snapshot.livelog) {
    const previous = groups.at(-1);
    const samePa = previous && !bool(event.IsChangePlayer)
      && String(previous[0].HitterAcnt ?? "") === String(event.HitterAcnt ?? "")
      && String(previous[0].PitcherAcnt ?? "") === String(event.PitcherAcnt ?? "")
      && String(previous[0].InningSeq ?? "") === String(event.InningSeq ?? "")
      && String(previous[0].VisitingHomeType ?? "") === String(event.VisitingHomeType ?? "");
    if (samePa) previous.push(event); else groups.push([event]);
  }
  return groups;
}

/** 賽中擷取逐球的覆蓋：N／M 球與缺球打席 x／y。
 *
 *  投球事件＝有 TrackMan，或官方判決欄位／文字足以判出一球（與 officialLivePitchCall 同一判準；
 *  牽制、暫停、換人皆不算）。同一事件鍵只算一次：完賽 payload 在最後一球後多一列同鍵的
 *  「比賽結束」，重算會把 M 灌大一球。A-227 實測 290 列中投球 274、TrackMan 273。 */
export function liveCaptureCoverage(snapshot: LiveSnapshot): LiveCaptureCoverage {
  const seen = new Set<string>();
  let captured = 0, pitches = 0, pas = 0, incompletePas = 0;
  const missingByEvent: Record<string, number> = {};
  for (const group of plateAppearanceGroups(snapshot)) {
    let groupPitches = 0, groupCaptured = 0;
    for (const event of group) {
      const key = String(event.MainEventNo ?? "");
      if (seen.has(key)) continue;
      seen.add(key);
      if (event.trackman) groupCaptured++;
      if (event.trackman || officialLivePitchCall(event, null)) groupPitches++;
    }
    if (groupPitches === 0) continue;
    pas++; pitches += groupPitches; captured += groupCaptured;
    if (groupCaptured < groupPitches) {
      incompletePas++;
      for (const event of group) missingByEvent[String(event.MainEventNo ?? "")] = groupPitches - groupCaptured;
    }
  }
  return {
    captured, pitches, incomplete_pas: incompletePas, pas, missing_by_event: missingByEvent,
    captured_at: snapshot.tracking_carryover?.from_fetched_at ?? null,
  };
}

/** live TrackMan 與官方 MainEventNo 綁定，避免同局同投打重複對戰時誤配。 */
export function liveTracking(snapshot: LiveSnapshot): StatRow[] {
  const groups = plateAppearanceGroups(snapshot);
  return groups.flatMap((group) => group.flatMap((event) => {
    const trackman = event.trackman;
    if (!trackman) return [];
    return [{
      main_event_no: String(event.MainEventNo ?? ""),
      main_event_nos: group.map((member) => String(member.MainEventNo ?? "")),
      pitcher_acnt: String(event.PitcherAcnt ?? ""), hitter_acnt: String(event.HitterAcnt ?? ""),
      inning_seq: Number(event.InningSeq ?? 0), pitch_cnt: Number(event.PitchCnt ?? 0),
      // 自家即時模型（UX-LIVE-TRACKMAN1 Design Gate 列為後續卡，需求方 2026-09-24 裁定做）：
      // API 推算的 pitch_type_est。null 時好球帶元件整打席退回官網分類（不混用來源）。
      pitch_type_pred: trackman.pitch_type_est ?? null,
      ...trackman,
      pitch_call: officialLivePitchCall(event, trackman.pitch_call),
    }];
  }));
}

/** snapshot 的決勝 → 既有 `decisions` 形狀（acnt → W/L/SV）。無資料回 `{}`。
 *
 *  DB 每日爬蟲補齊前，賽後頁面的決勝一度全空，使「問天」把勝投寫成「無關勝負」。
 *  官方頂層本來就給 WinningPitcher／LoserPitcher／Closer，接上即可。 */
function snapshotDecisions(snapshot: LiveSnapshot): Record<string, "W" | "L" | "SV" | "HLD"> {
  const out: Record<string, "W" | "L" | "SV" | "HLD"> = {};
  const map = [
    ["winning_pitcher", "W"], ["losing_pitcher", "L"], ["closer", "SV"],
  ] as const;
  for (const [key, code] of map) {
    const person = snapshot.decisions?.[key];
    if (person?.player_id) out[person.player_id] = code;
  }
  return out;
}

/** snapshot 決勝 → `game.*_id` 欄位（決勝資訊列與 MVP 卡讀這組）。 */
function snapshotDecisionIds(snapshot: LiveSnapshot): StatRow {
  const d = snapshot.decisions;
  if (!d) return {};
  const out: StatRow = {};
  if (d.winning_pitcher) out.winning_pitcher_id = d.winning_pitcher.player_id;
  if (d.losing_pitcher) out.losing_pitcher_id = d.losing_pitcher.player_id;
  if (d.closer) out.closer_id = d.closer.player_id;
  if (d.mvp) out.mvp_id = d.mvp.player_id;
  return out;
}

/** snapshot 決勝 → `people`（id → 姓名）；決勝資訊列以此顯示姓名。 */
function snapshotPeople(snapshot: LiveSnapshot): Record<string, string> {
  const out: Record<string, string> = {};
  for (const person of Object.values(snapshot.decisions ?? {})) {
    if (person?.player_id && person.name) out[person.player_id] = person.name;
  }
  return out;
}

/** 該場是否可能有逐球追蹤。官方 `skip_trackman` 是權威旗標；未帶（舊 snapshot）回 null
 *  表示未知——未知不得被說成「球場沒有設備」。 */
export const trackmanAvailability = (
  snapshot: LiveSnapshot | null,
): "unavailable" | "expected" | "unknown" => {
  if (!snapshot || snapshot.skip_trackman == null) return "unknown";
  return snapshot.skip_trackman ? "unavailable" : "expected";
};
