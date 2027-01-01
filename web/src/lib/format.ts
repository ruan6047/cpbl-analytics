// 成績數字固定位數顯示，剛好 5 進位。給前端自己相除、還沒捨入過的值用：
// 內建 toFixed 看的是二進位近似值，4.725 會變 4.72。先收斂到小數 10 位去掉浮點誤差，
// 與後端 cpbl/rounding.py 同一個作法。
// ⛔ 不要餵已捨入到更多位數的值：3÷17＝.17647，API 給 .1765，再進位就錯成 .177；改用 battingRates。
export function fixed(v: number, digits: number): string {
  const [int, frac = ""] = Math.abs(v).toFixed(10).split(".");
  const kept = BigInt(int + frac.slice(0, digits)) + (frac[digits] >= "5" ? 1n : 0n);
  const s = String(kept).padStart(digits + 1, "0");
  const out = digits ? `${s.slice(0, -digits)}.${s.slice(-digits)}` : s;
  return v < 0 && kept > 0n ? `-${out}` : out;
}

// 打擊率值由計數算、還沒捨入，交給 fixed 一次捨入到顯示位數。OPS＝未捨入的上壘率加長打率。
type Count = number | string | null | undefined;
export type BattingCounts = { at_bats?: Count; hits?: Count; bb?: Count; hbp?: Count; sac_fly?: Count; total_bases?: Count };
export function battingRates(c: BattingCounts) {
  const [ab, h, bb, hbp, sf, tb] = [c.at_bats, c.hits, c.bb, c.hbp, c.sac_fly, c.total_bases].map((v) => Number(v ?? 0));
  const onBase = h + bb + hbp, chances = ab + bb + hbp + sf;
  return {
    avg: ab ? h / ab : null,
    obp: chances ? onBase / chances : null,
    slg: ab ? tb / ab : null,
    ops: ab ? onBase / chances + tb / ab : null,
  };
}

// 投球局數 [IP] 統一顯示為分數。
// CPBL 資料以 .1/.2 棒球記法儲存（.1=⅓局、.2=⅔局），顯示時轉成分數避免誤解為十進位。
export function fmtIP(ip: number | string | null | undefined): string {
  if (ip == null || ip === "") return "—";
  const v = typeof ip === "string" ? Number(ip) : ip;
  if (Number.isNaN(v)) return "—";
  const whole = Math.floor(v + 1e-9);
  const outs = Math.round((v - whole) * 10); // 0 / 1 / 2
  return outs === 0 ? `${whole}` : `${whole}${outs === 1 ? "⅓" : "⅔"}`;
}

// 逐場 box score 用兩欄（整數局 + 出局數 0/1/2）→ 分數顯示。
export function fmtIPParts(cnt: number | null | undefined, div3: number | null | undefined): string {
  if (cnt == null) return "—";
  const o = div3 ?? 0;
  return o === 0 ? `${cnt}` : `${cnt}${o === 1 ? "⅓" : "⅔"}`;
}
