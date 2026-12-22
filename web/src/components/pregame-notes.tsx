"use client";

import Link from "next/link";
import { useState, type ReactNode } from "react";

import { MainTabs, mainTabId, TabPanel } from "@/components/hierarchical-tabs";
import { dayLabel, levelDetail } from "@/components/playoffs/watch-load-strip";
import { PregameCard } from "@/components/pregame-card";
import { Tooltip } from "@/components/tooltip";
import { Notice, PlayerLink, Skeleton, TeamLogo } from "@/components/ui";
import { methodologyHref } from "@/lib/methodology-anchors";
import { LEVEL_TEXT, LEVEL_TONE } from "@/lib/playoffs-watch";
import {
  absentText, DIRECTION_TEXT, earlierText, favorsText, gapTexts, hitterResultText, matchupEmptyText,
  MATCHUP_PREVIEW, matchupResultText, NOTES_COPY, pitcherResultText, rateText, savedProbabilityCard, teamTabText,
  TIER_TEXT, versionText, type BullpenItem, type FormItem, type MatchupItem, type NotesMatchup, type NotesResults,
  type NotesTeam, type NotesVersion, type PregameNotesResponse,
} from "@/lib/pregame-notes";
import { teamShort } from "@/lib/teams";

// #396 例行賽賽前看點。順序是需求方核定的：本季戰績 → 觀戰重點（打者近況 → 牛棚 → 對決）→ 賽前勝率。
//
// - 未開賽：本元件就是主畫面，勝率用現役卡片（由呼叫端以 children 傳入）。
// - 開打後：放在「賽前」頁籤，內容是當時保存的原文，旁邊並列實際結果；勝率用當時存下的數字。
// - 觀戰重點用一組兩隊頁籤同時切換三區，一次看一隊（需求方裁定 issuecomment-7947272841）；對決歸先發投手那一隊。
//   戰績與勝率不分頁籤，兩隊同時顯示。
// - 對決標籤刻意用中性色：藍／紅是「好壞」，過去對戰偏哪邊不是好壞，⛔ 上色。

type Lineup = PregameNotesResponse["lineup"];
type Side = NotesTeam["side"];

const CARD = "rounded-md bg-surface px-4 py-4";

function Section({ title, caption, aside, children, note, className }: {
  title: string; caption?: string; aside?: ReactNode; children: ReactNode; note?: ReactNode; className?: string;
}) {
  return (
    <section className={className}>
      <h4 className="mb-3 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm font-bold text-ink">
        {title}
        {caption && <span className="text-xs font-normal text-muted">{caption}</span>}
        {aside}
      </h4>
      {children}
      {note && <p className="mt-3 text-xs leading-relaxed text-muted">{note}</p>}
    </section>
  );
}

function TeamHeading({ code, name }: { code: string; name: string }) {
  return (
    <h5 className="flex items-center gap-1.5 text-sm font-bold text-ink">
      <TeamLogo code={code} name={name} size={18} decorative />
      {teamShort(code) || name}
    </h5>
  );
}

/** 桌機把單隊名單排成左右兩欄（先左欄由上到下，再右欄），手機維持單欄；`head` 是每欄上方的欄名。 */
function Columns<T>({ items, row, head }: { items: readonly T[]; row: (item: T) => ReactNode; head?: ReactNode }) {
  const half = Math.ceil(items.length / 2);
  return (
    <div className="grid gap-x-8 md:grid-cols-2">
      {[items.slice(0, half), items.slice(half)].map((part, i) => part.length > 0 && (
        <div key={i} className={i ? "border-t border-line md:border-t-0" : undefined}>
          {head && <div aria-hidden className={i ? "hidden md:block" : undefined}>{head}</div>}
          <ul className="divide-y divide-line">{part.map(row)}</ul>
        </div>
      ))}
    </div>
  );
}

const DAY_HEAD = (
  <span className="flex justify-end gap-1 text-center text-[11px] text-muted">
    {[3, 2, 1].map((k) => <span key={k} className="w-10 whitespace-nowrap">{dayLabel(k)}</span>)}
  </span>
);

const Empty = ({ children }: { children: ReactNode }) => <p className="py-2 text-sm text-muted">{children}</p>;

/** 保存的看點下方並列的實際結果；左側線條把它和原文分開。 */
function Result({ label, children }: { label: string; children: ReactNode }) {
  return (
    <p data-result className="mt-1.5 border-l-2 border-line-strong pl-2 text-xs text-ink">
      <span className="mr-1.5 text-muted">{label}</span>{children}
    </p>
  );
}

function RecordRow({ team }: { team: NotesTeam }) {
  return (
    <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
      <TeamHeading code={team.team_code} name={team.team_name} />
      {team.record ? (
        <>
          <span className="font-mono text-lg font-bold tabular-nums text-ink">{team.record.w}-{team.record.l}</span>
          <span className="text-xs text-muted">近 10 場 <span className="font-mono tabular-nums">{team.record.form}</span></span>
        </>
      ) : <span className="text-sm text-muted">本季尚未出賽</span>}
    </div>
  );
}

function FormRow({ item, results }: { item: FormItem; results: NotesResults | null }) {
  return (
    <li className="py-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-bold text-ink"><PlayerLink pid={item.player_id} name={item.name} /></span>
        <span className={`text-xs font-bold ${item.direction === "up" ? "text-up" : "text-down"}`}>{DIRECTION_TEXT[item.direction]}</span>
      </div>
      <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted">
        <span>近 10 場 OPS <b className="font-mono tabular-nums text-ink">{rateText(item.recent.ops)}</b>（{item.recent.pa} 打席）</span>
        <span>本季 <span className="font-mono tabular-nums text-ink">{rateText(item.season.ops)}</span>（{item.season.pa} 打席）</span>
      </p>
      {results && <Result label={NOTES_COPY.result}>{hitterResultText(results.hitters[item.player_id])}</Result>}
    </li>
  );
}

/** 單日球數：完整日沒投寫「·」；不完整日寫「N+?」或「?」，⛔ 寫成 0。 */
function pitchText(d: BullpenItem["load"]["days"][number]): string {
  if (!d.complete) return d.pitches > 0 ? `${d.pitches}+?` : "?";
  return d.pitches > 0 ? String(d.pitches) : "·";
}

function BullpenRow({ item, scaleMax, results }: { item: BullpenItem; scaleMax: number; results: NotesResults | null }) {
  const tone = LEVEL_TONE[item.load.level];
  const days = [...item.load.days].sort((a, b) => b.offset - a.offset);
  const reason = levelDetail(item);
  const lamp = (
    <>
      <span aria-hidden className={`inline-block h-2 w-2 shrink-0 rounded-full ${tone.dot}`} />
      {LEVEL_TEXT[item.load.level]}
    </>
  );
  return (
    <li data-level={item.load.level} className="py-2 text-sm">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
            <span className="font-bold text-ink"><PlayerLink pid={item.player_id} name={item.name ?? item.player_id} /></span>
            {reason ? (
              <Tooltip content={reason} suppressUnderline>
                <button type="button" aria-label={`${LEVEL_TEXT[item.load.level]}：顯示理由`}
                  className={`relative inline-flex min-h-6 touch-manipulation items-center gap-1 rounded text-xs font-bold ${tone.text} before:absolute before:-inset-x-1 before:-inset-y-2.5 before:content-['']`}>
                  {lamp}
                </button>
              </Tooltip>
            ) : <span className={`inline-flex items-center gap-1 text-xs font-bold ${tone.text}`}>{lamp}</span>}
          </div>
          <p className="mt-0.5 text-xs text-muted">
            救援 <span className="font-mono tabular-nums">{item.saves}</span>
            <span className="ml-2.5">中繼 <span className="font-mono tabular-nums">{item.holds}</span></span>
          </p>
        </div>
        <div className="flex shrink-0 items-end gap-1" role="img"
          aria-label={`球數：${days.map((d) => `${dayLabel(d.offset)} ${d.complete ? `${d.pitches} 球` : d.pitches ? `已知 ${d.pitches} 球，另有未知` : "未知"}`).join("、")}`}>
          {days.map((d) => (
            <span key={d.date} data-day={d.offset} className="flex w-10 flex-col items-center">
              <span className="flex h-5 items-end">
                {d.pitches > 0 && <span className="w-3.5 rounded-t-sm bg-muted" style={{ height: `${Math.max(2, Math.round((d.pitches / scaleMax) * 20))}px` }} />}
              </span>
              <span className={`font-mono text-xs leading-4 tabular-nums ${d.pitches > 0 || !d.complete ? "text-ink" : "text-faint"}`}>{pitchText(d)}</span>
            </span>
          ))}
        </div>
      </div>
      {results && <Result label={NOTES_COPY.result}>{pitcherResultText(results.pitchers[item.player_id])}</Result>}
    </li>
  );
}

function MatchupRow({ item, pitcher, lineup, results }: {
  item: MatchupItem; pitcher: string | null; lineup: Lineup; results: NotesResults | null;
}) {
  return (
    <li data-tier={item.tier} className="py-2 text-sm">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="font-bold text-ink"><PlayerLink pid={item.player_id} name={item.name} /></span>
        <b className="font-mono text-xs tabular-nums text-ink">{item.plate_appearances} 打席</b>
        <span className={item.tier === "clear" ? "pm-st pm-st--sm" : "pm-st pm-st--sm pm-st--sample"}>{TIER_TEXT[item.tier]}</span>
        {lineup.status === "announced" && lineup.player_ids.includes(item.player_id)
          && <span data-starter className="pm-tag">{NOTES_COPY.starter}</span>}
      </div>
      <p className="mt-0.5 text-xs text-ink">{favorsText(item)}</p>
      <p className="mt-0.5 text-xs text-muted">
        對戰 wOBA <span className="font-mono tabular-nums">{rateText(item.observed)}</span>，依兩人平常表現估{" "}
        <span className="font-mono tabular-nums">{rateText(item.expected)}</span>
      </p>
      {results && <Result label={NOTES_COPY.matchupResult}>{matchupResultText(results, pitcher, item.player_id)}</Result>}
    </li>
  );
}

function MatchupSide({ side, lineup, results, closed }: {
  side: NotesMatchup; lineup: Lineup; results: NotesResults | null; closed: boolean;
}) {
  const row = (item: MatchupItem) => (
    <MatchupRow key={item.player_id} item={item} pitcher={side.pitcher.player_id} lineup={lineup} results={results} />
  );
  const rest = side.items.slice(MATCHUP_PREVIEW);
  return (
    <div>
      <h5 className="flex flex-wrap items-center gap-x-1.5 text-sm font-bold text-ink">
        <TeamLogo code={side.pitcher_team_code} size={18} decorative />
        {side.pitcher.player_id
          ? <><PlayerLink pid={side.pitcher.player_id} name={side.pitcher.text} /><span className="font-normal text-muted">（先發）</span></>
          : <span>{teamShort(side.pitcher_team_code)}先發</span>}
        <span className="font-normal text-muted">對 {teamShort(side.opponent_team_code)}</span>
      </h5>
      {side.items.length === 0 ? <Empty>{matchupEmptyText(side.reason, closed)}</Empty> : (
        <Columns items={side.items.slice(0, MATCHUP_PREVIEW)} row={row} />
      )}
      {rest.length > 0 && (
        <details>
          <summary className="flex min-h-11 cursor-pointer items-center text-sm font-semibold text-accent">再看 {rest.length} 組</summary>
          <Columns items={rest} row={row} />
        </details>
      )}
    </div>
  );
}

/** 觀戰重點：兩隊頁籤＋所選球隊的三區。選哪一隊由呼叫端決定。 */
export function TeamNotes({ version, lineup, results, closed, side, onSide }: {
  version: NotesVersion; lineup: Lineup; results: NotesResults | null; closed: boolean;
  side: Side; onSide: (side: Side) => void;
}) {
  const { teams, matchups } = version.payload;
  const team = teams.find((t) => t.side === side) ?? teams[0];
  if (!team) return null;
  const duel = matchups.find((m) => m.pitcher_team_code === team.team_code);
  const panelId = `pregame-team-v${version.version}`;
  // 兩隊共用同一把球數尺，切換後長條才能互相比較。
  const scaleMax = Math.max(1, ...teams.flatMap((t) => t.bullpen.flatMap((b) => b.load.days.map((d) => d.pitches))));
  return (
    <div>
      <div className="mb-2 flex flex-wrap items-baseline gap-x-2 pt-1">
        <h3 className="text-base font-bold tracking-[0.04em] text-ink">{NOTES_COPY.heading}</h3>
        <p className="text-xs text-muted">{NOTES_COPY.teamHint}</p>
      </div>
      <MainTabs label={NOTES_COPY.teamTabs} value={team.side} onChange={onSide} panelId={panelId}
        items={teams.map((t) => ({ value: t.side, label: teamTabText(t) }))} />
      <TabPanel id={panelId} labelledBy={mainTabId(panelId, team.side)}>
        {/* key：換隊就重建內容，「再看 N 組」不會把上一隊的展開狀態帶過來。 */}
        <div key={team.side} className="space-y-7">
          <Section title={NOTES_COPY.form} caption={NOTES_COPY.formCaption} note={NOTES_COPY.formNote}>
            {team.form.items.length
              ? <Columns items={team.form.items} row={(i) => <FormRow key={i.player_id} item={i} results={results} />} />
              : <Empty>{NOTES_COPY.formEmpty}{team.form.early_season && <span className="block text-xs">{NOTES_COPY.formEarly}</span>}</Empty>}
          </Section>
          <Section title={NOTES_COPY.bullpen} caption={NOTES_COPY.bullpenCaption} note={NOTES_COPY.bullpenNote}>
            {team.bullpen.length
              ? <Columns items={team.bullpen} head={DAY_HEAD}
                  row={(b) => <BullpenRow key={b.player_id} item={b} scaleMax={scaleMax} results={results} />} />
              : <Empty>{NOTES_COPY.bullpenEmpty}</Empty>}
          </Section>
          <Section title={NOTES_COPY.matchup}
            aside={(!closed || !!duel?.items.length)
              && <span className="pm-tag font-normal">{lineup.status === "announced" ? NOTES_COPY.lineupKnown : NOTES_COPY.lineupPending}</span>}
            note={<>{NOTES_COPY.matchupNote}{" "}
              <Link href={methodologyHref("matchup-credibility")} className="whitespace-nowrap underline decoration-line underline-offset-2 hover:text-accent">
                {NOTES_COPY.matchupMethod}
              </Link></>}>
            {duel ? <MatchupSide side={duel} lineup={lineup} results={results} closed={closed} />
              : <Empty>{NOTES_COPY.matchupEmpty}</Empty>}
          </Section>
        </div>
      </TabPanel>
    </div>
  );
}

/** 一個版本的看點原文；`results` 有值才並列實際結果；`closed`＝這一版不會再更新（已開打或先前版本）。
 *  `onSide` 有值＝由呼叫端控制球隊（本場看點）；沒有＝先前版本：先跟著 `side`，讀者在這一版自己切過後就各看各的，
 *  不回頭改動上方的本場看點（否則上方高度一變，正在讀的位置會跳走）。 */
function VersionBody({ version, lineup, results, closed, probability, side, onSide }: {
  version: NotesVersion; lineup: Lineup; results: NotesResults | null; closed: boolean; probability: ReactNode;
  side: Side; onSide?: (side: Side) => void;
}) {
  const [own, setOwn] = useState<Side | null>(null);
  const { teams } = version.payload;
  return (
    <div className="space-y-4">
      {gapTexts(version.payload).map((text) => <Notice key={text} label="資料缺口">{text}</Notice>)}
      <Section className={CARD} title={NOTES_COPY.record} caption={NOTES_COPY.recordCaption}>
        <div className="grid gap-x-8 gap-y-5 md:grid-cols-2">{teams.map((t) => <RecordRow key={t.team_code} team={t} />)}</div>
      </Section>
      <TeamNotes version={version} lineup={lineup} results={results} closed={closed}
        side={onSide ? side : own ?? side} onSide={onSide ?? setOwn} />
      {probability}
    </div>
  );
}

function savedProbability(data: PregameNotesResponse, v: NotesVersion): ReactNode {
  const model = savedProbabilityCard(data, v);
  const home = v.payload.teams.find((t) => t.side === "home")?.team_name;
  return model ? <PregameCard model={model} homeName={home} />
    : <p className="text-xs text-muted" role="note">{NOTES_COPY.probabilityMissing}</p>;
}

/** `data`：undefined＝載入中、null＝讀取失敗。`started`＝已開打（含完賽）。`children`＝未開賽時的現役勝率卡。 */
export function PregameNotes({ data, started, children }: {
  data: PregameNotesResponse | null | undefined; started: boolean; children?: ReactNode;
}) {
  if (data === undefined) return <><Skeleton className="h-40 rounded-md" />{children}</>;
  if (data !== null && !data.applicable) return <>{children}</>;
  if (data === null) return <><p role="note" className="text-sm text-muted">{NOTES_COPY.error}</p>{children}</>;
  return <Notes data={data} started={started}>{children}</Notes>;
}

function Notes({ data, started, children }: { data: PregameNotesResponse; started: boolean; children?: ReactNode }) {
  const [side, setSide] = useState<Side>("away"); // 全站先客後主
  const { current, earlier, lineup, results } = data;
  const status = current && <p data-testid="pregame-version" className="text-xs leading-relaxed text-muted">{versionText(current)}</p>;
  return (
    <section data-testid="pregame-notes" aria-label="賽前看點" className="space-y-4">
      {started && status}
      {started && current && !results && <p className="text-sm text-muted">{NOTES_COPY.result}：{NOTES_COPY.resultPending}</p>}
      {current ? (
        <VersionBody version={current} side={side} onSide={setSide} lineup={lineup} results={started ? results : null} closed={started}
          probability={started ? savedProbability(data, current) : children} />
      ) : (
        <>
          <p className="rounded-md bg-surface px-4 py-4 text-sm text-ink">{absentText(started)}</p>
          {children}
        </>
      )}
      {!started && status}
      {earlier.length > 0 && (
        <details>
          <summary className="flex min-h-11 cursor-pointer items-center text-sm font-semibold text-accent">{NOTES_COPY.earlier}（{earlier.length}）</summary>
          <div className="space-y-2">
            {earlier.map((v) => (
              <details key={v.version} className="rounded-md bg-surface-2 px-3">
                <summary className="flex min-h-11 cursor-pointer items-center text-sm text-ink">{earlierText(v, current)}</summary>
                <div className="pb-3"><VersionBody version={v} side={side} lineup={lineup} results={started ? results : null} closed probability={savedProbability(data, v)} /></div>
              </details>
            ))}
          </div>
        </details>
      )}
    </section>
  );
}
