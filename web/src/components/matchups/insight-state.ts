// 洞察區版面狀態判定（UX-MATCHUP1）。
// fail-closed 是常態版面契約（PRODUCT_UX_BLUEPRINT §5.9）：四種狀態各有獨立
// 版面與文案，不得合併為泛用「資料不足」。本檔只做「呈現層判定」——所有統計
// 判定（閘門、收縮、排名）都由 API 完成，前端不得重做（T4 紅線）。
import type { InsightsResponse, Role } from "./api";

/**
 * 洞察區狀態。
 * - no_baseline：C–E 無同賽事類型官方 baseline（fail-closed #4）
 * - no_data：該範圍無官方季彙總或無對戰紀錄（洞察不適用，基礎查詢照常）
 * - low_coverage：全 scope 樣本覆蓋率未過閘門（fail-closed #1）
 * - no_prior：可用配對不足，先驗（tau²）無法估計（fail-closed #2）
 * - gated：有資料但候選未過 credibility 閘門（fail-closed #3）
 * - ok：通過全部閘門，顯示候選卡
 */
export type InsightState =
  | { kind: "no_baseline"; note: string }
  | { kind: "no_data"; note: string }
  | { kind: "low_coverage"; ratio: number; gate: number; note: string }
  | { kind: "no_prior"; note: string }
  | { kind: "gated"; eligible: number; gatedOut: number; note: string }
  | { kind: "ok"; note: string | null };

/** 四種 fail-closed 狀態（＋no_data）的說明，各一句、不共用（#498）。禁止確定語氣（無「天敵」）。 */
export const INSIGHT_COPY = {
  no_baseline: "季後賽沒有可比較的官方基準。",
  no_data: "這個範圍沒有可用的對戰資料。",
  low_coverage: "對戰資料涵蓋率不足。",
  no_prior: "可比較的對戰太少。",
  gated: "差距不夠明確，可能只是巧合。",
} as const;

/**
 * 洞察標題旁的說明（#498）：API 的 disclaimer 是後端用語，前端改用自己的短句。
 * 涵蓋率的分母依查詢範圍而變（後端 `load_insight_universe` 只取該範圍的官方季彙總），
 * 所以「官方生涯」這一句只在生涯範圍出現；其他範圍看畫面上的涵蓋率量尺。
 * 對戰的來源（#478）同樣只在生涯範圍說明：單季全部由逐打席計算，沒有缺 2018 年前交手的問題。
 */
export function insightNotes(r: InsightsResponse): { info: string[]; limits: string[] } {
  const info = ["描述過去的對戰，不是預測。右上角的差距，樣本少的已往平均拉近。"];
  if (r.scope === "career" && r.coverage) {
    info.push("對戰以官方紀錄為主；未列的配對與 2027 年起由逐打席算，可能不含 2018 年前交手。");
    info.push(`現有對戰資料只涵蓋官方生涯的 ${Math.round(Math.min(r.coverage.ratio, 1) * 100)}%。`);
  }
  return { info, limits: r.sensitivity && !r.sensitivity.stable ? ["換個算法，名單就可能不同。"] : [] };
}

/** 洞察卡標題：候選語氣（描述性），不用斷言式「天敵」。 */
export const INSIGHT_LABELS = {
  disadvantages: "對戰劣勢候選",
  advantages: "對戰優勢候選",
} as const;

/**
 * 由 API 回應判定洞察區狀態。判定依據全部來自 API 明示欄位
 * （kind_code／coverage.passed／method.prior_available／候選清單），
 * 前端不引入任何自創閾值。
 */
export function deriveInsightState(r: InsightsResponse): InsightState {
  const note = r.sample_note ?? "";
  if (r.kind_code !== "A") return { kind: "no_baseline", note };
  if (r.coverage === null) return { kind: "no_data", note };
  if (!r.coverage.passed) {
    return {
      kind: "low_coverage",
      ratio: r.coverage.ratio,
      gate: r.coverage.gate,
      note,
    };
  }
  if (r.method.prior_available === false) return { kind: "no_prior", note };
  if (r.advantages.length === 0 && r.disadvantages.length === 0) {
    return { kind: "gated", eligible: r.eligible, gatedOut: r.gated_out, note };
  }
  return { kind: "ok", note: r.sample_note };
}

/**
 * 把 API 的 delta（號向固定「正＝有利打者」）翻成「主角視角」：
 * 正＝有利於查詢主角。投手視角取負號，保證角色翻轉時同組對戰
 * |delta| 不變、優劣標籤鏡像（對稱性由 API 建構保證，這裡只翻呈現號向）。
 */
export function subjectDelta(role: Role, deltaShrunk: number): number {
  return role === "batting" ? deltaShrunk : -deltaShrunk;
}

/** wOBA 差顯示：主角視角帶正負號、千分位三位。 */
export function fmtDelta(role: Role, deltaShrunk: number): string {
  const v = subjectDelta(role, deltaShrunk);
  const s = v >= 0 ? "+" : "−";
  return `${s}${Math.abs(v).toFixed(3)}`;
}
