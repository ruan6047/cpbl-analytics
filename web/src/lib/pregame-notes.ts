// 例行賽賽前看點（#396）：GET /api/v1/games/{sno}/pregame 的型別、文案與純顯示函式。
//
// - 看點是開賽前保存的版本，前端只排字：⛔ 不重算、不替沒有原看點的比賽補內容、不判斷命中與否。
// - 對決是「過去對戰紀錄」，⛔ 不寫成今天的預測；用語由測試整表掃描。
// - 需求方裁定（#396 issuecomment-7948106165）：觀戰重點不放說明文字。⛔ 不要加回資料口徑、前提條件、
//   「不代表今天…」「不是預測」或「怎麼判斷」，也不改放 ⓘ；這裡只留結論、必要狀態與結果。

import { resolveSavedPregameCard, type PregameCardModel, type SavedPregameOutput } from "./pregame-card.ts";
import { shortDate, taipeiTime, type Load, type StarterClassification } from "./playoffs-watch.ts";
import { teamShort } from "./teams.ts";

export type FormWindow = { games: number; pa: number; ab: number; h: number; hr: number; ops: number };
export type FormItem = { player_id: string; name: string; direction: "up" | "down"; recent: FormWindow; season: FormWindow };
export type BullpenItem = {
  player_id: string; name: string | null; saves: number; holds: number;
  load: Pick<Load, "level" | "label" | "triggers" | "incomplete" | "unattributed"> & {
    days: { date: string; offset: number; pitches: number; appearances: number; complete: boolean }[];
  };
};
export type NotesTeam = {
  side: "away" | "home"; team_code: string; team_name: string;
  record: { w: number; l: number; form: string } | null;
  form: { items: FormItem[]; early_season: boolean };
  bullpen: BullpenItem[];
};
export type MatchupItem = {
  player_id: string; name: string; plate_appearances: number; observed: number; expected: number;
  tier: "clear" | "weak"; favors: "hitter" | "pitcher";
};
export type NotesMatchup = {
  pitcher_team_code: string; opponent_team_code: string;
  pitcher: { player_id: string | null; name: string | null; text: string; classification: StarterClassification };
  items: MatchupItem[];
  reason: null | "starter_pending" | "prior_unavailable" | "coverage_low";
};
export type NotesPayload = {
  data_through: string | null;
  teams: NotesTeam[];
  matchups: NotesMatchup[];
  gaps: { team_code: string; game_sno: number; game_date: string; reason: string }[];
  win_probability: SavedPregameOutput | null;
  /** 發布當下的資料時間；``matchups_through`` 從 #510 開始存，更早的版本沒有。 */
  sources?: { matchups_through?: string | null };
};
export type NotesVersion = { version: number; target_game_date: string; published_at: string; payload: NotesPayload };
export type HitterResult = { pa: number; ab: number; h: number; hr: number; bb: number; hbp: number };
export type PitcherResult = { pitches: number | null; outs: number; er: number | null; started: boolean };
export type NotesResults = {
  hitters: Record<string, HitterResult>;
  pitchers: Record<string, PitcherResult>;
  matchups_available: boolean;
  matchups: { pitcher_id: string; hitter_id: string; outcomes: string[] }[];
};
export type PregameNotesResponse = {
  season: number; kind_code: string; game_sno: number; applicable: boolean;
  current: NotesVersion | null; earlier: NotesVersion[];
  lineup: { status: "announced" | "not_announced"; source: "live" | "box" | null; player_ids: string[] };
  results: NotesResults | null;
};

export const NOTES_COPY = {
  tab: "賽前",
  record: "本季戰績",
  heading: "觀戰重點",
  teamTabs: "切換球隊",
  form: "打者近況",
  formEmpty: "目前沒有明顯變化",
  formEarly: "開季打席數還不夠比較",
  bullpen: "牛棚近期使用負荷",
  bullpenEmpty: "近 7 天沒有後援出賽",
  matchup: "投打對決",
  matchupEmpty: "目前沒有符合條件的對位",
  starterPending: "官方先發公布後顯示",
  starterNeverSaved: "發布時官方先發還沒公布",
  lineupPending: "打線未公布",
  starter: "先發",
  preparing: "賽前看點準備中",
  missing: "這場比賽沒有保存賽前看點。賽前看點從 2027 球季開始保存，不會事後補做。",
  error: "賽前看點暫時讀不到，請稍後再看。",
  earlier: "看先前版本",
  result: "本場結果",
  matchupResult: "本場對戰",
  resultPending: "賽後更新",
  probabilityMissing: "發布時沒有取得賽前勝率",
} as const;

export const TIER_TEXT = { clear: "較明確", weak: "線索弱" } as const;
export const DIRECTION_TEXT = { up: "變好", down: "變差" } as const;

/** 每側先顯示的組數；其餘收在「再看 N 組」，不刪資料。 */
export const MATCHUP_PREVIEW = 3;

/** 對決結論一句：較明確才直說表現較好，線索弱只說略偏哪邊（強弱由旁邊的標籤表達）。 */
export function favorsText(m: Pick<MatchupItem, "tier" | "favors">): string {
  const who = m.favors === "hitter" ? "打者" : "投手";
  return m.tier === "clear" ? `${who}表現較好` : `略偏${who}`;
}

/** 兩隊頁籤：隊名＋主客。 */
export function teamTabText(t: Pick<NotesTeam, "side" | "team_code" | "team_name">): string {
  return `${teamShort(t.team_code) || t.team_name}（${t.side === "away" ? "客隊" : "主隊"}）`;
}

/** 率值：小於 1 省略個位 0（.647），其餘保留（1.342）。 */
export function rateText(v: number): string {
  const s = v.toFixed(3);
  return s.startsWith("0") ? s.slice(1) : s;
}

/** 開打後不會再補，故「公布後顯示」只用在未開賽。 */
export function matchupEmptyText(reason: NotesMatchup["reason"], started: boolean): string {
  if (reason !== "starter_pending") return NOTES_COPY.matchupEmpty;
  return started ? NOTES_COPY.starterNeverSaved : NOTES_COPY.starterPending;
}

/** 救援、中繼次數：0 不顯示，兩者都 0 回空字串（不占一行）。 */
export function reliefText(p: Pick<BullpenItem, "saves" | "holds">): string {
  return ([["救援", p.saves], ["中繼", p.holds]] as const).filter(([, n]) => n > 0).map(([t, n]) => `${t} ${n}`).join("　");
}

/** 近三天有登板或資料不完整才畫球數圖；三天都確定沒出賽就不畫。 */
export function hasRecentWork(p: Pick<BullpenItem, "load">): boolean {
  return p.load.days.some((d) => !d.complete || d.pitches > 0 || d.appearances > 0);
}

/** 先發公布狀態（先前版本標題用）：只看保存內容，不看現在的狀態。 */
function starterStage(p: NotesPayload): string {
  const known = p.matchups.filter((m) => m.pitcher.player_id !== null).length;
  return known >= 2 ? "先發公布後" : known === 1 ? "一隊先發公布後" : "先發公布前";
}

/** 版本列：發布時間與第幾版。 */
export function versionText(v: NotesVersion): string {
  return `${taipeiTime(v.published_at) ?? "—"} 發布・第 ${v.version} 版`;
}

/** 先前版本的標題；比賽日和目前看點不同（延賽前發布）就寫明原定日期。 */
export function earlierText(v: NotesVersion, current: NotesVersion | null): string {
  const moved = current?.target_game_date !== v.target_game_date;
  return `第 ${v.version} 版・${taipeiTime(v.published_at) ?? "—"} 發布・${starterStage(v.payload)}`
    + (moved ? `・原定 ${shortDate(v.target_game_date)} 比賽` : "");
}

/** 發布時還缺哪幾場的資料；沒有缺口回空陣列。 */
export function gapTexts(p: NotesPayload): string[] {
  const names = new Map(p.teams.map((t) => [t.team_code, t.team_name]));
  return p.gaps.map((g) => `發布時缺${names.get(g.team_code) ?? ""} ${shortDate(g.game_date)} 的比賽資料`);
}

/** 沒有本場看點時的說明：還沒開打＝準備中；已開打＝沒有保存（⛔ 不補做）。 */
export function absentText(started: boolean): string {
  return started ? NOTES_COPY.missing : NOTES_COPY.preparing;
}

export function hitterResultText(r: HitterResult | undefined): string {
  if (!r) return "未上場";
  if (!r.pa) return "有上場，沒有打席";
  const extra = [[r.hr, "全壘打"], [r.bb, "保送"], [r.hbp, "觸身球"]] as const;
  return [`${r.ab} 打數 ${r.h} 安打`, ...extra.filter(([n]) => n > 0).map(([n, t]) => `${n} ${t}`)].join("、");
}

function inningsText(outs: number): string {
  const whole = Math.floor(outs / 3);
  const part = ["", "⅓", "⅔"][outs % 3];
  return `${whole || !part ? whole : ""}${part} 局`;
}

export function pitcherResultText(r: PitcherResult | undefined): string {
  if (!r) return "未出賽";
  return `${r.pitches ?? "—"} 球、${inningsText(r.outs)}、自責 ${r.er ?? "—"}${r.started ? "（本場先發）" : ""}`;
}

export function matchupResultText(results: NotesResults, pitcher: string | null, hitter: string): string {
  if (!results.matchups_available) return NOTES_COPY.resultPending;
  const hit = results.matchups.find((m) => m.pitcher_id === pitcher && m.hitter_id === hitter);
  return hit ? hit.outcomes.join("、") : "沒有對戰";
}

/** 發布當時的勝率 → 既有勝率卡的 view model；沒存到就回 null（⛔ 拿現在的機率頂替）。 */
export function savedProbabilityCard(r: PregameNotesResponse, v: NotesVersion): PregameCardModel | null {
  const p = v.payload.win_probability;
  if (!p) return null;
  return resolveSavedPregameCard(p, { season: r.season, game_sno: r.game_sno, kind_code: r.kind_code });
}

export type GamePageTab = "overview" | "pregame" | "pbp" | "away" | "home" | "ana" | "umpire";

/** 單場頁有哪些頁籤；空陣列＝這一頁不分頁籤。一軍例行賽只要已開打或完賽就有「賽前」，不等逐打席進來。 */
export function gamePageTabs(s: {
  kind: string; started: boolean; completed: boolean; hasLivelog: boolean; hasBox: boolean; hasUmpire: boolean;
  away: string; home: string;
}): { value: GamePageTab; label: string }[] {
  const pregame = s.kind === "A" ? [{ value: "pregame" as const, label: NOTES_COPY.tab }] : [];
  if (!s.hasLivelog) {
    return pregame.length && (s.started || s.completed) ? [{ value: "overview", label: "總覽" }, ...pregame] : [];
  }
  return [
    { value: "overview", label: s.completed ? "賽後戰報" : "比賽總覽" }, ...pregame, { value: "pbp", label: "逐打席" },
    ...(s.hasBox ? [{ value: "away" as const, label: s.away }, { value: "home" as const, label: s.home },
      { value: "ana" as const, label: "分析" }] : []),
    ...(s.hasBox && s.hasUmpire ? [{ value: "umpire" as const, label: "主審判決" }] : []),
  ];
}
