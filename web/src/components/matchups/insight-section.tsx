"use client";

// 隊伍對戰洞察區（UX-MATCHUP1）：ML-MATCHUP1 輸出的呈現層。
// fail-closed 四狀態是常態版面（藍圖 §5.9），各有獨立結構與文案；
// 統計判定全由 API 完成，此處只讀 API 明示欄位（T4 紅線）。
import { useId } from "react";
import { Card, dotNotes, InfoDot } from "@/components/ui";
import { fixed } from "@/lib/format";
import type { InsightItem, InsightsResponse, Role } from "./api";
import {
  INSIGHT_COPY,
  INSIGHT_LABELS,
  deriveInsightState,
  fmtDelta,
  insightNotes,
} from "./insight-state";
import OpponentTeamMark from "./opponent-team-mark";

const fmt3 = (v: number | null | undefined) =>
  v == null ? "—" : fixed(v, 3).replace(/^0\./, ".");
// wOBA 是模型輸出，API 已捨入到四位且沒有計數可重算，不套用剛好 5 進位（見 fixed 的說明）。
const fmtWoba = (v: number | null) => (v == null ? "—" : v.toFixed(3).replace(/^0\./, "."));

/** 覆蓋率量尺：以 API 回傳的 ratio/gate 畫刻度，不自創閾值。 */
function CoverageMeter({ ratio, gate, passed }: { ratio: number; gate: number; passed: boolean }) {
  const pct = Math.round(Math.min(ratio, 1) * 100);
  return (
    <div className="flex items-center gap-2 text-xs">
      <div className="relative h-2 w-36 overflow-hidden rounded-full bg-surface-2" aria-hidden>
        <div
          className={`h-full rounded-full ${passed ? "bg-ink/60" : "bg-down"}`}
          style={{ width: `${pct}%` }}
        />
        <div
          className="absolute top-0 h-full w-px bg-ink/70"
          style={{ left: `${Math.round(gate * 100)}%` }}
        />
      </div>
      <span className="font-mono tabular-nums text-muted">
        {pct}%<span className="text-faint">／門檻 {Math.round(gate * 100)}%</span>
      </span>
    </div>
  );
}

function OpportunityLabel({ role }: { role: Role }) {
  return <>{role === "batting" ? "打席" : "面對打席"}</>;
}

function CandidateCard({
  item,
  role,
  tone,
  onPick,
}: {
  item: InsightItem;
  role: Role;
  tone: "adv" | "dis";
  onPick: (id: string, name: string | null) => void;
}) {
  return (
    <li>
      <Card padding="p-3" className="h-full">
        <div className="flex items-center gap-2">
          <OpponentTeamMark
            status={item.opp_team_status}
            franchises={item.opp_franchises}
            fallbackCode={item.opp_franchise ?? item.opp_team_code}
            size={20}
          />
          <button
            type="button"
            onClick={() => onPick(item.opp_id, item.opp_name)}
            className="font-semibold text-ink hover:underline"
          >
            {item.opp_name ?? item.opp_id}
          </button>
          <span
            className={`ml-auto font-mono text-sm tabular-nums ${
              tone === "adv" ? "text-up" : "text-down"
            }`}
            title="經驗貝氏收縮後的 wOBA 差（主角視角，正＝有利主角）"
          >
            {fmtDelta(role, item.delta_shrunk)}
          </span>
        </div>
        <dl className="mt-2 grid grid-cols-3 gap-1.5 text-center text-xs">
          <div className="rounded bg-surface-2 px-1 py-1.5">
            <dt className="text-[10px] text-muted">
              <OpportunityLabel role={role} />
            </dt>
            <dd className="font-mono tabular-nums text-ink">{item.plate_appearances ?? item.opportunities}</dd>
          </div>
          <div className="rounded bg-surface-2 px-1 py-1.5">
            <dt className="text-[10px] text-muted">{role === "batting" ? "AVG／OPS" : "被打 AVG／OPS"}</dt>
            <dd className="font-mono tabular-nums text-ink">
              {fmt3(item.avg)}／{fmt3(item.ops)}
            </dd>
          </div>
          <div className="rounded bg-surface-2 px-1 py-1.5">
            <dt className="text-[10px] text-muted">可信度</dt>
            <dd className="font-mono tabular-nums text-ink">{Math.round(item.credibility * 100)}%</dd>
          </div>
        </dl>
        <p className="mt-1.5 text-[11px] leading-4 text-faint">
          wOBA 實際 {fmtWoba(item.observed_woba)}・預期 {fmtWoba(item.expected_woba)}
        </p>
      </Card>
    </li>
  );
}

/** fail-closed 共用外殼：各狀態自己的一句原因＋數字列。 */
function FailClosed({ reason, children }: { reason: string; children?: React.ReactNode }) {
  return (
    <Card padding="p-4">
      <p className="font-semibold text-ink">{reason}</p>
      {children}
    </Card>
  );
}

export default function InsightSection({
  data,
  role,
  teamFilterName,
  onPickOpponent,
  compact = false,
}: {
  data: InsightsResponse;
  role: Role;
  teamFilterName: string | null;
  onPickOpponent: (id: string, name: string | null) => void;
  /** 球員頁用：非 ok 態收合為一行可展開提示（洞察在球員頁是次要加值層）。 */
  compact?: boolean;
}) {
  const state = deriveInsightState(data);
  // 球員頁雙棲時本區會同時掛兩份（打擊／投球），標題 id 需唯一
  const headingId = useId();
  const notes = insightNotes(data);
  const dot = <InfoDot label="對戰洞察說明" {...dotNotes(notes.info, notes.limits)} />;
  const body = (
    <>
      {(state.kind === "no_baseline" || state.kind === "no_data") && (
        <FailClosed reason={INSIGHT_COPY[state.kind]} />
      )}

      {state.kind === "low_coverage" && (
        <FailClosed reason={INSIGHT_COPY.low_coverage}>
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5">
            <span className="text-xs text-muted">資料涵蓋率</span>
            <CoverageMeter ratio={state.ratio} gate={state.gate} passed={false} />
          </div>
          {data.coverage && (
            <p className="mt-1.5 text-xs text-muted">
              {data.coverage.sampled_opportunities.toLocaleString()}／官方{" "}
              {data.coverage.official_opportunities.toLocaleString()}{" "}
              <OpportunityLabel role={role} />
            </p>
          )}
        </FailClosed>
      )}

      {state.kind === "no_prior" && (
        <FailClosed reason={INSIGHT_COPY.no_prior}>
          <p className="mt-3 text-xs text-muted">
            可比較 <span className="font-mono tabular-nums text-ink">{data.method.pairs_used ?? 0}</span> 組
          </p>
        </FailClosed>
      )}

      {state.kind === "gated" && (
        <FailClosed reason={INSIGHT_COPY.gated}>
          <p className="mt-3 text-xs text-muted">
            候選 <span className="font-mono tabular-nums text-ink">{state.eligible + state.gatedOut}</span> 位・通過{" "}
            <span className="font-mono tabular-nums text-ink">{state.eligible}</span> 位
          </p>
        </FailClosed>
      )}

      {state.kind === "ok" && (
        <>
          {teamFilterName && (
            <p className="mb-2 text-xs text-muted">
              限 {teamFilterName}・{data.query_sample.opponents} 位・
              {data.query_sample.sampled_opportunities.toLocaleString()}{" "}
              <OpportunityLabel role={role} />
            </p>
          )}
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <h3 className="mb-2 text-sm font-semibold text-down">
                {INSIGHT_LABELS.disadvantages}
              </h3>
              {data.disadvantages.length === 0 ? (
                <p className="rounded-md bg-surface px-3 py-4 text-center text-xs text-faint">
                  此方向沒有通過閘門的候選
                </p>
              ) : (
                <ul className="grid gap-2">
                  {data.disadvantages.map((c) => (
                    <CandidateCard key={c.opp_id} item={c} role={role} tone="dis" onPick={onPickOpponent} />
                  ))}
                </ul>
              )}
            </div>
            <div>
              <h3 className="mb-2 text-sm font-semibold text-up">
                {INSIGHT_LABELS.advantages}
              </h3>
              {data.advantages.length === 0 ? (
                <p className="rounded-md bg-surface px-3 py-4 text-center text-xs text-faint">
                  此方向沒有通過閘門的候選
                </p>
              ) : (
                <ul className="grid gap-2">
                  {data.advantages.map((c) => (
                    <CandidateCard key={c.opp_id} item={c} role={role} tone="adv" onPick={onPickOpponent} />
                  ))}
                </ul>
              )}
            </div>
          </div>

          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-muted">
            {data.baseline?.woba != null && (
              <span>
                主角官方 baseline wOBA{" "}
                <span className="font-mono tabular-nums text-ink">{fmtWoba(data.baseline.woba)}</span>
              </span>
            )}
            {data.league && (
              <span>
                聯盟{" "}
                <span className="font-mono tabular-nums text-ink">{fmtWoba(data.league.woba)}</span>
              </span>
            )}
            {data.coverage && (
              <span className="flex items-center gap-2">
                資料涵蓋率
                <CoverageMeter
                  ratio={data.coverage.ratio}
                  gate={data.coverage.gate}
                  passed={data.coverage.passed}
                />
              </span>
            )}
          </div>
          <details className="mt-2 text-xs text-muted">
            <summary className="cursor-pointer select-none text-faint hover:text-muted">
              方法摘要（{data.method.metric}）
            </summary>
            <ul className="mt-1.5 list-inside list-disc space-y-0.5 leading-5">
              <li>baseline 來源：{data.method.baseline_source ?? "—"}</li>
              <li>對戰觀察來源：{data.method.observed_source ?? "—"}</li>
              <li>期望值：{data.method.expected ?? "—"}</li>
              <li>
                先驗：tau²={data.method.tau2 ?? "—"}、估計配對 {data.method.pairs_used ?? "—"}、
                可信度閘門 {Math.round(data.method.credibility_gate * 100)}%
              </li>
            </ul>
          </details>
        </>
      )}
    </>
  );

  // 球員頁（compact）：非 ok 態收合為一行可展開提示——洞察在此是次要加值層，
  // 多數球員此區為 fail-closed；ok 態（真有天敵／優勢，罕見但有價值）照常展開。
  // 摘要文案取各態專屬的那一句（INSIGHT_COPY[state.kind]），與展開內容同一份——
  // compact 只是收合外殼，不得把 no_data／no_baseline 等不同原因泛化為「樣本不足」，
  // 否則收合層會破壞 §5.9 四態契約（狀態判定仍唯一來自 deriveInsightState）。
  if (compact && state.kind !== "ok") {
    return (
      <section aria-label="對戰洞察" className="mt-8 flex items-start gap-1">
        {/* 圖標放在 summary 外：按鈕不能巢狀在可展開的標題列裡 */}
        <details className="min-w-0 flex-1 overflow-hidden rounded-md bg-surface">
          <summary className="cursor-pointer select-none px-4 py-2.5 text-sm text-muted hover:text-ink">
            <span className="font-semibold text-ink">對戰洞察</span>
            <span className="ml-2 text-xs text-faint">
              {INSIGHT_COPY[state.kind].replace(/。$/, "")}——點開看原因
            </span>
          </summary>
          <div className="border-t border-line p-4">{body}</div>
        </details>
        {dot}
      </section>
    );
  }

  return (
    <section aria-labelledby={headingId} className="mt-8">
      <div className="mb-1 flex flex-wrap items-center gap-x-1">
        <h2 id={headingId} className="text-lg font-bold tracking-[0.04em] text-ink">對戰洞察</h2>
        {dot}
      </div>
      {body}
    </section>
  );
}
