// 球場詳情頁展示元件（Server Component 可用；無 client hooks）。
// 契約義務（VENUE_PARK1_CONTRACT §1.1/1.3）：樣本數與 low_sample 必須可見，
// 文案不得寫成因果斷言 —— 故 pfPhrase() 一律輸出「相對同隊他場基準的偏離幅度＋樣本」。
import type { FactorSplit, FactorStat, Factors } from "@/lib/api";
import { fixed } from "@/lib/format";

export const f3 = (v: number | null | undefined) => (v == null ? "—" : fixed(v, 3).replace(/^0\./, "."));
export const f2 = (v: number | null | undefined) => (v == null ? "—" : fixed(v, 2));
export const f1 = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(1)}%`);
export const num = (v: number | null | undefined) => (v == null ? "—" : Number(v).toLocaleString());

export const FACTOR_LABEL: Record<FactorStat, string> = {
  r: "得分",
  hr: "全壘打",
  xbh: "長打",
  h: "安打",
  bb: "保送",
  so: "三振",
};
export const FACTOR_HINT: Record<FactorStat, string> = {
  r: "雙方合計得分",
  hr: "全壘打",
  xbh: "二＋三壘安打（不含全壘打）",
  h: "安打",
  bb: "保送",
  so: "三振",
};

// PF 中性帶：±3% 內視為持平（單球場樣本本就小，不替雜訊命名方向）。
const NEUTRAL = 0.03;

/** 誠實文案：不寫「這球場不容易全壘打」，只描述相對基準的偏離幅度並附樣本。
 *  低樣本的警語在 Park Factor 標題旁的驚嘆號（#498 裁定取代「句子必須自帶警語」）；樣本留在句子裡。
 *  樣本＝實際納入估計的量：沒有隊被排除時就是場數；有排除時改講隊次（一場兩隊，⛔ 除以 2 當場數）。 */
export function pfPhrase(stat: FactorStat, split: FactorSplit): string {
  const pf = split.factors[stat].pf;
  if (pf == null) return `${FACTOR_LABEL[stat]}無法估計`;
  const tail = split.excluded_team_games ? `（納入 ${split.eligible_team_games} 隊次）` : `（${split.games} 場）`;
  const d = pf - 1;
  if (Math.abs(d) < NEUTRAL) return `${FACTOR_LABEL[stat]}與同隊他場基準持平${tail}`;
  return `${FACTOR_LABEL[stat]}產出${d > 0 ? "高" : "低"}於同隊他場基準 ${Math.round(Math.abs(d) * 100)}%${tail}`;
}

/** Park Factor 標題旁圖標的樣本說明：平常的補充一句、樣本少的原因一句（都可能沒有）。 */
export function pfSampleNotes({ games, eligible_team_games: used, excluded_team_games: out, low_sample }: FactorSplit): { info: string | null; limit: string | null } {
  const all = `一場算兩隊共 ${used + out} 隊次，`;
  if (low_sample) return { info: null, limit: out ? `${all}只有 ${used} 隊次能和其他球場比，數字起伏大。` : `只有 ${games} 場，數字起伏大。` };
  return { info: out ? `${all}有 ${out} 隊次沒有其他球場可比，沒算進來。` : null, limit: null };
}

/** PF 發散長條：中心＝1.00（同隊他場基準），右紅（down）＝放大、左藍（up）＝壓制。 */
export function PfBar({ stat, f, lowSample }: {
  stat: FactorStat;
  f: Factors[FactorStat];
  lowSample: boolean;
}) {
  const pf = f.pf;
  // 視覺尺規固定 0.5–1.5：跨球場可直接比長度；超界夾住（PF 極端值多為小樣本雜訊）。
  const clamped = pf == null ? 1 : Math.min(1.5, Math.max(0.5, pf));
  const half = Math.abs(clamped - 1) * 100; // 0.5 偏離 → 50% 寬（半邊滿格）
  const amplify = clamped > 1;
  return (
    <div className="flex items-center gap-3 py-1.5">
      <div className="w-16 shrink-0">
        <span className="text-xs font-medium text-ink" title={FACTOR_HINT[stat]}>{FACTOR_LABEL[stat]}</span>
      </div>
      <div className="relative h-4 flex-1 rounded bg-surface-2">
        <div className="absolute inset-y-0 left-1/2 w-px bg-line-strong" aria-hidden />
        {pf != null && (
          <div
            className={`absolute inset-y-0.5 rounded-sm ${amplify ? "bg-down" : "bg-up"} ${lowSample ? "opacity-40" : ""}`}
            style={amplify
              ? { left: "50%", width: `${half}%` }
              : { right: "50%", width: `${half}%` }}
          />
        )}
      </div>
      <div className="w-12 shrink-0 text-right font-mono text-sm tabular-nums font-semibold text-ink">
        {pf == null ? "—" : pf.toFixed(2)}
      </div>
      <div className="hidden w-28 shrink-0 text-right font-mono text-[11px] tabular-nums text-faint sm:block">
        {f.observed} / {f.expected}
      </div>
    </div>
  );
}

/** 低樣本短標（契約要求可見；原因在標題旁的驚嘆號）。#218 樣本限制用外框淡字章（.pm-st--sample）。 */
export const LowSample = ({ className = "" }: { className?: string }) => (
  <span
    className={`pm-st pm-st--sample pm-st--sm ${className}`}
  >
    樣本少
  </span>
);

/** 數值 + 與聯盟同年基準的差（描述性對照，非因果）。 */
export function VsLeague({ value, league, fmt, invert = false }: {
  value: number | null;
  league: number | null;
  fmt: (v: number | null | undefined) => string;
  invert?: boolean;   // true＝值越低越「投手友善」（SO% 不適用，僅供需要時）
}) {
  if (value == null) return <span className="text-faint">—</span>;
  const d = league == null ? null : value - league;
  const tone = d == null || Math.abs(d) < 1e-9 ? "text-faint"
    : (d > 0) !== invert ? "text-down" : "text-up";
  return (
    <span className="inline-flex items-baseline gap-1">
      <span className="font-mono tabular-nums text-ink">{fmt(value)}</span>
      {d != null && (
        <span className={`font-mono text-[10px] tabular-nums ${tone}`}>
          {d > 0 ? "+" : "−"}{fmt(Math.abs(d)).replace("%", "")}
        </span>
      )}
    </span>
  );
}
