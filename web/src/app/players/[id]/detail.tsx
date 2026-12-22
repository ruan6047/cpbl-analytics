"use client";

// 明細區。IA 分層（UX-PLAYER-IA1）後拆為兩塊：
// SplitsSection 的 scope 由球員頁全域導覽控制；本區只保留生涯賽事類型篩選。
import { useEffect, useRef, useState } from "react";
import { type StatRow, detail } from "@/lib/client";
import { EmptyState, ErrorState, TableSkeleton } from "@/components/ui";
import { type Role, SPLIT_CATS, splitCat } from "./lib";
import { CareerTable, SplitsTable } from "./parts";
import type { PlayerScope } from "./layers";
import { type SeasonAnswer, createSeasonLoader } from "@/lib/season-answer";

/** 生涯分項固定是 9999 那一列，不看本季。 */
const CAREER: SeasonAnswer = { year: 9999 };

export function SplitsSection({ id, role, seasonKind, scope, answer }: {
  id: string;
  role: Role;
  seasonKind: "A" | "D";
  scope: PlayerScope;
  /** 這次操作確認到的本季（season-answer.ts）；undefined＝還在確認。 */
  answer: SeasonAnswer | undefined;
}) {
  const [kinds, setKinds] = useState<string[]>(["A"]);
  const [splits, setSplits] = useState<StatRow[] | null>(null);
  const target = scope === "career" ? CAREER : answer;
  const loader = useRef(createSeasonLoader());
  // 重抓（切 role／scope／鏡頭）時本區會退回骨架，高度大幅縮水會改變文件高度、
  // 讓瀏覽器把捲動位置往回夾（REVIEW-005 P1）。記住上次實際高度，載入中沿用為下限。
  const bodyRef = useRef<HTMLDivElement>(null);
  const lastHeight = useRef(0);
  useEffect(() => {
    if (splits && bodyRef.current) lastHeight.current = bodyRef.current.offsetHeight;
  }, [splits]);

  useEffect(() => {
    // 本季分項依一/二軍鏡頭(seasonKind)；生涯分項用 kind 頁籤(A/C/E)
    const k = scope === "season" ? seasonKind : (kinds.length ? kinds.join(",") : "A");
    const next = loader.current("splits", `${id}-${role}-${scope}-${k}`, target);
    if (!next) return;
    setSplits(null);
    if (next === "clear" || target?.year == null) return; // 還在確認或查不到：不猜年份、不送請求
    detail.splits(id, role, target.year, k)
      .then((d) => { if (next.live()) setSplits(d.items); })
      .catch(() => { if (next.live()) setSplits([]); });
  }, [id, role, scope, target, kinds, seasonKind]);

  return (
    <section className="mb-6">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <h2 className="text-lg font-bold tracking-[0.04em] text-ink">分項明細</h2>
        {scope === "career" && (
          <div className="inline-flex flex-wrap gap-2">
            {([["A", "例行賽"], ["C", "總冠軍"], ["E", "季後賽"]] as const).map(([k, label]) => {
              const on = kinds.includes(k);
              return (
                <button key={k} onClick={() => setKinds(on ? (kinds.length > 1 ? kinds.filter((x) => x !== k) : kinds) : [...kinds, k])}
                  className={`rounded-full px-3 py-1 text-xs transition ${on ? "bg-ink font-bold text-paper" : "bg-surface-2 text-muted hover:text-ink"}`}>
                  {label}
                </button>
              );
            })}
          </div>
        )}
      </div>
      <div ref={bodyRef} style={!splits && lastHeight.current ? { minHeight: lastHeight.current } : undefined}>
      {target?.year === null ? <ErrorState>分項資料載入失敗，請稍後重新整理。</ErrorState>
        : !splits ? <TableSkeleton rows={4} cols={role === "batting" ? 10 : 9} />
        : splits.length === 0 ? (
          <EmptyState>
            {scope === "season" ? "本季此範圍無分項資料（未出賽或該層級無樣本）。" : "生涯此範圍無分項資料。"}
          </EmptyState>
        ) : (() => {
          const groups = [...SPLIT_CATS, { key: "other", label: "其他" }]
            .map((cat) => ({ cat, rows: (splits ?? []).filter((r) => splitCat(String(r.item_name)) === cat.key) }))
            .filter((g) => g.rows.length > 0);
          return (
            <div className="space-y-2">
              {groups.map((g, gi) => (
                <details key={g.cat.key} open={gi === 0} className="overflow-hidden rounded-md bg-surface">
                  <summary className="cursor-pointer select-none px-4 py-2.5 text-sm font-medium text-ink hover:bg-surface-2">
                    {g.cat.label}<span className="ml-2 text-xs font-normal text-faint">{g.rows.length}</span>
                  </summary>
                  <div className="border-t border-line"><SplitsTable rows={g.rows} role={role} /></div>
                </details>
              ))}
            </div>
          );
        })()}
      </div>
    </section>
  );
}

export function CareerYearlySection({ career, role }: { career: StatRow[] | null; role: Role }) {
  return (
    <section className="mb-6">
      <h2 className="mb-3 text-lg font-bold tracking-[0.04em] text-ink">生涯逐年</h2>
      {career === null ? <TableSkeleton rows={5} cols={role === "batting" ? 10 : 9} />
        : career.length === 0 ? <EmptyState>無生涯逐年紀錄（來源 cpbl-opendata 不含當季）。</EmptyState>
        : <CareerTable seasons={career} role={role} />}
    </section>
  );
}
