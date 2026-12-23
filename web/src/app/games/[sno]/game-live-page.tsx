"use client";

// 單場賽況頁的**殼**（UX-GAME-RECAP1 重構）：只負責「取數 + 輪詢 + 三態路由 + 頁籤狀態」。
//
// 三態設計原則＝**恆定骨架 ＋ 主區塊置換**（設計稿 `docs/design/GAME-PAGE-THREE-STATES.md`）：
//   * 賽前：一軍例行賽先看賽前看點（#396）→ 賽前勝率卡 → 先發打線；其他賽別維持先發打線 + 勝率說明
//   * 賽中：ESPN 板（`GameBoard`）——**不動**，僅逐打席分組換底到打席事實流
//   * 賽後：`<RecapMain>` recap 五塊
//
// 焦點／決勝／賽事資訊的**純計算**已抽到 `game-summary.ts`（原本內嵌在本檔 721 行內）。
//
// 完賽觸發雙層（brief §端到端檢視補充，把 `canShowPostgameConclusions` 形式化）：
//   * 頁面層＝`snapshot.phase === "final"`（當晚即可切賽後態）
//   * 資料層＝後端 `is_completed_game`（證據感知；隔日權威源）
// 兩層皆不成立時**停在賽中態**，嚴禁以時間推斷硬切完賽。

import Link from "next/link";
import { playoffsGameHref } from "@/lib/playoffs-selection";
import { recapReportLink } from "@/lib/between-games";
import { arrangedSlotForGame, POSTSEASON_COPY, slotWhen } from "@/lib/postseason-journey";
import { reportEntry } from "@/lib/postseason-game-name";
import type { PostseasonSummaryResponse } from "@/lib/api";
import { useParams, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { clientGet, detail } from "@/lib/client";
import GameBoard, { type Live } from "@/components/game-board";
import { Card, Notice, Skeleton, ErrorState, EmptyState, PlayerLink, ENTITY_LINK, StatusBadge } from "@/components/ui";
import { Postmark, Scoreline, Serial } from "@/components/postmark";
import { phaseTone, taipeiTime } from "@/lib/daily-summary";
import BoxTabs, { type BoxTab } from "./box-tabs";
import { WinProbChart, type WpPoint } from "@/components/win-prob-chart";
import { PregameCard } from "@/components/pregame-card";
import { PregameNotes } from "@/components/pregame-notes";
import { gamePageTabs, type GamePageTab, type PregameNotesResponse } from "@/lib/pregame-notes";
import { teamColor, teamShort } from "@/lib/teams";
import { resolvePregameCard, type PregameCardModel } from "@/lib/pregame-card";
import { GameOverview } from "./overview";
import { methodologyHref } from "@/lib/methodology-anchors";
import { StartingLineups } from "@/components/starting-lineups";
import { LiveGameLineups } from "@/components/live-game-lineups";
import { MainTabs, mainTabId, TabPanel } from "@/components/hierarchical-tabs";
import { StickyNavBar } from "@/components/sticky-nav-bar";
import { ProvisionalBadge } from "./parts/data-state-notice";
import { RecapMain } from "./states/recap-main";
import {
  buildDecisions, buildMilestoneChips, delayNoteOf, num, summaryLine,
} from "./game-summary";
import { gameHighlightsSource } from "@/lib/game-highlights-source";
import { liveViewFor } from "@/lib/not-needed-game";
import { isProvisional, isRecapReady, type GameFacts } from "@/lib/game-facts";
import {
  applyLiveSnapshot,
  canShowPostgameConclusions,
  FINAL_PENDING_LABEL,
  hasStartedPlay,
  liveRefetchDue,
  nextPollDelay,
  officialCompletionOf,
  phaseLabel,
  reconcileLiveSnapshot,
  resolveStatusSnapshot,
  shouldFetchLivePayload,
  type LiveSnapshot,
} from "@/lib/live-game";


// 層級標記（例行賽一軍／二軍；季後：C＝台灣大賽、E＝季後挑戰賽、F＝二軍季後）。
const KIND_LABEL: Record<string, string> = { A: "一軍", D: "二軍", C: "台灣大賽", E: "季後挑戰賽", F: "二軍季後" };

/** 頁頂（#218 live.html）：賽況頁唯一一枚小郵戳（日期＋球場）＋序號列（場次・層級）＋對戰標題。
 *  日期與球場只在這裡出現一次，記分條狀態列不再重複。 */
function GameHead({ g, sno, kind, children }: {
  g: Record<string, unknown>; sno: string; kind: string; children?: React.ReactNode;
}) {
  const date = String(g.game_date ?? "");
  return (
    <div className="mb-4 mt-1 flex items-center gap-4">
      {date && <Postmark date={date} venue={g.venue ? String(g.venue) : null} size="sm" bg="paper" />}
      <div className="grid min-w-0 gap-1">
        <Serial items={[{ text: `No.${sno}`, kind: "lead" }, { text: KIND_LABEL[kind] ?? kind }]} />
        <h1 className="m-0 text-xl font-bold leading-snug tracking-[0.04em] text-ink md:text-2xl">
          {String(g.away_team_name ?? "")} 對 {String(g.home_team_name ?? "")}
        </h1>
        {children}
      </div>
    </div>
  );
}

export default function GameLivePage() {
  const { sno } = useParams<{ sno: string }>();
  const sp = useSearchParams();
  const kind = sp.get("kind") || "A";
  const year = sp.get("year") ? Number(sp.get("year")) : undefined;
  const [data, setData] = useState<Live | null>(null);
  // #337：snapshot 覆蓋**前**的原始回應，只給「本場焦點」用（與 /playoffs 同一份 DB 列；見 game-highlights-source）。
  const [dbRows, setDbRows] = useState<Live | null>(null);
  const [err, setErr] = useState(false);
  const [refreshIssue, setRefreshIssue] = useState<"network" | "source" | null>(null);
  const snapshotRef = useRef<LiveSnapshot | null>(null);
  // 最近一次**成功**完整 payload 的 game.completed 是否嚴格為 true（#237；見 resolveStatusSnapshot）。
  // 只用來區分「完賽場本無即時快照」的正常缺失，不作任何完賽推斷。
  const completedRef = useRef(false);
  // #345：快照 final 但終場比分待確認（`final_pending`）；與最近一次完整 /live 的時刻（定期重抓用）。
  const finalPendingRef = useRef(false);
  const lastFullAtRef = useRef(0);
  // #391：false＝本場依條件不需進行，停止即時輪詢（由 series_context 推得後更新；見下方 effect）。
  const pollRef = useRef(true);
  // #345 plan-2：DB 原始列（覆蓋前）的比分；輪詢時比分與 DB 不同的 final 快照不接回。
  const dbScoreRef = useRef<{ away_score?: unknown; home_score?: unknown }>({});
  const [idx, setIdx] = useState(0);
  // 頁面預設「比賽總覽」；逐打席為進階操作視圖
  const [view, setView] = useState<GamePageTab>("overview");
  const [wp, setWp] = useState<WpPoint[] | null>(null);
  const [pregame, setPregame] = useState<PregameCardModel | null>(null);
  // #396 賽前看點：undefined＝載入中、null＝讀取失敗；只有一軍例行賽 A 會讀。
  const [notes, setNotes] = useState<PregameNotesResponse | null | undefined>(undefined);
  const [milestones, setMilestones] = useState<{ player: string; text: string }[]>([]);
  const [facts, setFacts] = useState<GameFacts | null>(null);
  // undefined＝下一場目標尚在解析（#273 N38：解析前不畫連結，避免載入中換字換去向）；null＝沒有可靠下一場。
  const [previewHref, setPreviewHref] = useState<string | null | undefined>(undefined);
  // #283：季後公告安排只讀 API 的 series_context（取不到＝沒有場序與「如有必要」，不猜）。
  const [seriesContext, setSeriesContext] = useState<PostseasonSummaryResponse["series_context"]>(null);

  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let hasData = false;
    completedRef.current = false;  // 換場時不得沿用上一場的完賽狀態
    finalPendingRef.current = false;
    dbScoreRef.current = {};

    const clearTimer = () => {
      if (timer) clearTimeout(timer);
      timer = null;
    };

    const loadFull = async () => {
      lastFullAtRef.current = Date.now();
      const raw = await detail.gameLive(Number(sno), kind, year);
      if (disposed) return;
      setDbRows(raw as unknown as Live);
      const next = applyLiveSnapshot(raw);
      finalPendingRef.current = reconcileLiveSnapshot(raw.game, raw.live_snapshot) === "final_pending";
      dbScoreRef.current = { away_score: raw.game?.away_score, home_score: raw.game?.home_score };
      const dd = next as unknown as Live;
      const nextSnapshot = next.live_snapshot;
      snapshotRef.current = nextSnapshot;
      completedRef.current = next.game?.completed === true;
      setRefreshIssue(nextSnapshot?.source_status === "error" ? "source" : null);
      setData((previous) => {
        const previousLength = previous?.livelog.length ?? 0;
        setIdx((current) => previous === null || current >= Math.max(0, previousLength - 1)
          ? Math.max(0, dd.livelog.length - 1)
          : current);
        return dd;
      });
      hasData = true;

      // 未開賽（無逐打席）→ 固定語意的賽前勝率，不再使用可選特徵對戰 API。
      if (!dd.livelog.length && dd.game) {
        const game = dd.game;
        detail.pregame()
          .then((response) => setPregame(resolvePregameCard({
            response,
            game: {
              season: Number(game.year),
              game_sno: Number(game.game_sno),
              kind_code: String(game.kind_code),
            },
          })))
          .catch(() => setPregame(resolvePregameCard({
            response: null,
            fetchFailed: true,
            game: {
              season: Number(game.year),
              game_sno: Number(game.game_sno),
              kind_code: String(game.kind_code),
            },
          })));
      }
    };

    const schedule = () => {
      clearTimer();
      // #391：依條件不需進行的場次不會再有賽況，⛔ 不再排即時輪詢（liveViewFor 的 poll=false）。
      if (!pollRef.current) return;
      const delay = nextPollDelay(snapshotRef.current, document.visibilityState === "visible", finalPendingRef.current);
      if (delay !== null) timer = setTimeout(() => void refresh(false), delay);
    };

    const refresh = async (initial: boolean) => {
      clearTimer();
      if (document.visibilityState !== "visible") return;
      // #391：series_context 晚於首次 /live 到達時，先前排下的那一次輪詢在這裡作廢（不發 /status）。
      if (!initial && !pollRef.current) return;
      try {
        if (initial) {
          await loadFull();
        } else {
          const status = await detail.gameStatus(Number(sno), kind, year);
          if (disposed) return;
          const previous = snapshotRef.current;
          const resolved = resolveStatusSnapshot(
            previous, status.live_snapshot, { completed: completedRef.current, ...dbScoreRef.current },
          );
          setRefreshIssue(resolved.interrupted ? "source" : null);
          if (resolved.accepted) snapshotRef.current = resolved.snapshot;
          // #345：快照停更或終場比分待確認時 /status 看不到 DB 完賽，至多每 60 秒重抓完整 /live。
          const refetch = liveRefetchDue(
            snapshotRef.current, finalPendingRef.current, lastFullAtRef.current, Date.now(),
          );
          if ((resolved.accepted && shouldFetchLivePayload(previous, resolved.snapshot)) || refetch) {
            await loadFull();
            void loadFacts();
          } else if (resolved.accepted) {
            setData((current) => current ? ({ ...current, live_snapshot: resolved.snapshot } as Live) : current);
          }
        }
      } catch {
        if (!disposed) {
          if (hasData) setRefreshIssue("network");
          else setErr(true);
        }
      } finally {
        if (!disposed) schedule();
      }
    };

    // 打席事實流：recap 五塊、linescore 展開、逐打席換底三個消費者共用。
    // 失敗不阻塞賽況（三態骨架與 box 都不依賴它）——降級為「無事實流」。
    const loadFacts = async () => {
      try {
        const payload = await detail.gameFacts(Number(sno), kind, year);
        if (!disposed) setFacts(payload);
      } catch {
        if (!disposed) setFacts(null);
      }
    };

    const onVisibilityChange = () => {
      clearTimer();
      if (document.visibilityState === "visible") void refresh(false);
    };
    document.addEventListener("visibilitychange", onVisibilityChange);
    void refresh(true);
    void loadFacts();

    detail.winprob(Number(sno), kind, year).then((d) => setWp(d.items)).catch(() => setWp([]));
    detail.milestones(Number(sno), kind, year).then((d) => setMilestones(d.items)).catch(() => setMilestones([]));
    return () => {
      disposed = true;
      clearTimer();
      document.removeEventListener("visibilitychange", onVisibilityChange);
    };
  }, [sno, kind, year]);

  useEffect(() => {
    setSeriesContext(null);
    if (!year || !["E", "C"].includes(kind)) return;
    let disposed = false;
    clientGet<PostseasonSummaryResponse>(`/api/v1/postseason-summary?kind_code=A&season=${year}`)
      .then((body) => { if (!disposed) setSeriesContext(body.series_context ?? null); })
      .catch(() => { if (!disposed) setSeriesContext(null); });
    return () => { disposed = true; };
  }, [kind, year]);

  // #396：看點是保存好的內容，不跟著賽況輪詢；只在換場與階段改變（先發／打線公布、開打、完賽）時重讀。
  const notesPhase = (data as (Live & { live_snapshot?: LiveSnapshot | null }) | null)?.live_snapshot?.phase ?? null;
  useEffect(() => { setNotes(undefined); }, [sno, kind, year]);
  useEffect(() => {
    if (kind !== "A") return;
    let disposed = false;
    detail.gamePregame(Number(sno), kind, year)
      .then((body) => { if (!disposed) setNotes(body); })
      .catch(() => { if (!disposed) setNotes((current) => current ?? null); });
    return () => { disposed = true; };
  }, [sno, kind, year, notesPhase]);

  // #391：series_context 推得本場 not_needed 後停止即時輪詢（與呈現同一支 liveViewFor 判定）。
  const notNeededSlot = (kind === "E" || kind === "C")
    && arrangedSlotForGame(seriesContext, kind, Number(sno))?.display_status === "not_needed";
  useEffect(() => {
    pollRef.current = liveViewFor(notNeededSlot, null, null).poll;
  }, [notNeededSlot]);

  // 「下一場觀戰報告」只在可靠 Y（既有 journey 正式列且定位回本場）時取代場間報告入口；無 target 不顯示。
  const backendFinal = data?.game ? officialCompletionOf(data.game) === true : false;
  useEffect(() => {
    setPreviewHref(undefined);
    if (!backendFinal || !year || !["E", "C"].includes(kind)) return;
    let disposed = false;
    fetch(`/games/${sno}/preview-target?${new URLSearchParams({ kind, year: String(year) })}`, { cache: "no-store" })
      .then((res) => res.ok ? (res.json() as Promise<{ href?: unknown }>) : { href: null })
      .then((body) => { if (!disposed) setPreviewHref(typeof body.href === "string" ? body.href : null); })
      .catch(() => { if (!disposed) setPreviewHref(null); });
    return () => { disposed = true; };
  }, [sno, kind, year, backendFinal]);

  if (err) return <ErrorState>載入賽況失敗。</ErrorState>;
  // 載入骨架：對齊記分條(rounded-2xl)＋linescore＋總覽雙卡的量體，避免 CLS
  if (!data) return (
    <div className="mt-2 space-y-4">
      <Skeleton className="h-28 rounded-2xl" />
      <Skeleton className="h-24 rounded-xl" />
      <div className="grid gap-4 lg:grid-cols-2">
        <Skeleton className="h-40 rounded-xl" /><Skeleton className="h-40 rounded-xl" />
      </div>
    </div>
  );
  if (!data.game) return <EmptyState>查無此場比賽。</EmptyState>;

  const g = data.game;
  const gameKind = String(g.kind_code ?? kind);
  const season = Number(g.year ?? year);
  const postseasonSlot = (gameKind === "E" || gameKind === "C")
    ? arrangedSlotForGame(seriesContext, gameKind, Number(sno)) : null;
  // #391：系列已 decided 後仍未完賽的列（後端 `display_status=not_needed`，§63 剩餘比賽取消）——不是「尚未開賽」。
  // 這種場次的即時快照（開賽前觀測窗留下、可能已停更）不得再決定狀態章、更新中斷提示與先發名單（liveViewFor）。
  const notNeeded = postseasonSlot?.display_status === "not_needed";
  const liveView = liveViewFor(notNeeded, (data as Live & { live_snapshot?: LiveSnapshot | null }).live_snapshot ?? null,
    refreshIssue);
  const liveSnapshot = liveView.snapshot;
  const liveInterrupted = liveView.interrupted;
  const hs = num(g.home_score);
  const aw = num(g.away_score);
  // 頁面層完賽觸發（既有語意，形式化進 spec）；資料層由後端 facts 的 render_state 表達。
  // 2026 起的季後 E／C 沒有 snapshot 時只認後端 `completed`（官方 final／證據，#237）。
  const officialCompleted = officialCompletionOf(g);
  const completed = canShowPostgameConclusions(liveSnapshot, hs + aw, officialCompleted);
  // #345：終場比分未經證實（快照 final 0:0 而 DB 未完賽；或 DB 完賽但 DB 比分缺值），⛔ 不畫比分。
  const finalPending = reconcileLiveSnapshot(dbRows?.game, liveSnapshot) === "final_pending";
  // 官方未定案卻已有比分＝已開打、但本站沒有可證實的賽況階段：不說「尚未開賽」也不說終場。
  const unconfirmedStarted = !liveSnapshot && officialCompleted === false && hs + aw > 0;
  // 賽後主區塊只在事實流可用時置換；否則沿用既有總覽（不留白、不硬切）
  const showRecap = completed && isRecapReady(facts);
  // 導航模型（2026-08-06 需求方人工審定案）：
  //   * 逐打席是**獨立頁籤**（賽中／賽後皆然）——逐球等操作資訊不混進賽後戰報總覽。
  //   * 賽後戰報總覽裡的記分板是**純顯示**（不標選中局），但**可點**：一次點擊即跳到逐打席
  //     頁籤並定位該半局（保住「進頁籤還要再點一次」的解法）。
  //   * 逐打席頁籤內部的記分板保留選中標示——那裡它是導航器，標示有功能意義。
  //   * 「賽前」頁籤（#396）同樣是閱讀頁，記分板比照總覽。
  const gameStarted = unconfirmedStarted || (liveSnapshot != null && hasStartedPlay(liveSnapshot));
  const pageTabs = gamePageTabs({
    kind: gameKind, started: gameStarted, completed, hasLivelog: data.livelog.length > 0,
    hasBox: data.batting.length > 0, hasUmpire: !!data.detail?.head_umpire,
    away: teamShort(String(g.away_team_code ?? "")), home: teamShort(String(g.home_team_code ?? "")),
  });
  const tab = pageTabs.some((t) => t.value === view) ? view : "overview";  // 選中的頁籤不在清單就退回總覽
  const plainLinescore = completed && (tab === "overview" || tab === "pregame");

  // 關鍵打席／得分事實鏈／勝率曲線 → 切到逐打席頁籤並捲到該打席（與點記分板同語意）。
  const jumpToPa = (evt: string) => {
    const i = data.livelog.findIndex((e) => String(e.main_event_no) === evt);
    if (i < 0) return;
    setIdx(i);
    setView("pbp");
    requestAnimationFrame(() =>
      document.getElementById("pbp-section")?.scrollIntoView({ behavior: "smooth", block: "start" }));
  };

  // #337：焦點只吃覆蓋前的 DB 列；未到齊顯示「待更新」，與 /playoffs 同一判準、同一函式。
  // 判決標籤（#338，#285 批次 G）由後端 /facts 判定，作為第三參數併進同一個 buildHighlights 排字。
  const highlightSource = gameHighlightsSource(dbRows, completed, facts?.umpire_call ?? null);
  const visibleHighlights = highlightSource.tags;
  const highlightsPending = highlightSource.status === "pending";
  const { items: decisionItems, mvp } = buildDecisions(data, completed);
  const milestoneItems = buildMilestoneChips(data, milestones);

  // 賽事資訊（渲染於總覽右卡／recap 兩隊表現行）：天氣/觀眾/時長併一列，裁判獨立一列
  const info: [string, React.ReactNode][] = [];
  const overview = summaryLine(data.detail);
  if (overview) info.push(["概況", overview]);
  if (data.detail) {
    const d = data.detail;
    const umps = [["主審", d.head_umpire], ["一壘", d.first_umpire], ["二壘", d.second_umpire],
      ["三壘", d.third_umpire], ["左審", d.left_umpire], ["右審", d.right_umpire]]
      .filter(([, v]) => v) as [string, string][];
    if (umps.length) {
      info.push([
        "裁判",
        <span key="umps" className="flex flex-wrap gap-x-1.5 gap-y-0.5">
          {umps.map(([l, v], idx2) => (
            <span key={l}>
              {idx2 > 0 && "、"}
              <span className="text-muted">{l}</span>{" "}
              <Link href={`/people/umpire/${encodeURIComponent(v)}`} className={ENTITY_LINK}>
                {v}
              </Link>
            </span>
          ))}
        </span>
      ]);
    }
  }
  // 延賽/保留說明：放進賽事資訊卡（裁判下方）；歷史無總覽場走頁面下方 Notice fallback
  const delayNote = delayNoteOf(g);
  if (delayNote) info.push([String(g.delay_kind), delayNote]);

  // #273 R2／N36：季後未開賽頁講清楚何時、何地、可能不舉行，並給觀戰報告入口（落點由報告頁自己核實是否為下一場）。
  // gameKind／season／postseasonSlot／notNeeded 於上方（快照呈現之前）算好。
  const startText = taipeiTime(liveSnapshot?.starts_at ?? null) ?? postseasonSlot?.start ?? null;
  const postseasonInfo = (gameKind === "E" || gameKind === "C") && Number.isInteger(season) ? (
    <div data-testid="postseason-pregame-info" className="space-y-1.5 rounded-md bg-surface px-4 py-3 text-sm text-ink">
      <p className="font-bold">
        {KIND_LABEL[gameKind]}{postseasonSlot ? ` G${postseasonSlot.seq}` : ""}
        <span className="ml-2 font-normal">{g.game_date ? slotWhen({ date: String(g.game_date), start: null }) : "日期未取得"} {startText ? `${startText} 開打` : "開賽時間未取得"}{g.venue ? ` · ${String(g.venue)}` : ""}</span>
      </p>
      {notNeeded
        ? <p data-testid="postseason-not-needed" className="text-muted">系列已分出勝負，依規章「剩餘比賽取消」，這一場不舉行。</p>
        : postseasonSlot?.conditional && <p className="text-muted"><b className="font-bold text-ink">如有必要</b>：系列若提前分出勝負，這一場就不舉行。</p>}
      <Link href={playoffsGameHref(season, gameKind, Number(sno))} className="inline-flex min-h-11 items-center font-semibold text-accent underline">季後賽專頁：本場詳情 →</Link>
    </div>
  ) : null;

  const entry = reportEntry({ recapHref: recapReportLink(completed, sno, kind, g.year), backendFinal, kind, year, previewHref });

  const boxTab: BoxTab | null = tab === "away" || tab === "home" || tab === "ana" || tab === "umpire" ? tab : null;
  const pregameCard = pregame && !unconfirmedStarted && !notNeeded
    ? <PregameCard model={pregame} homeName={String(g.home_team_name)} /> : null;
  const hasNotes = gameKind === "A";  // 二軍、季後賽不出現賽前看點與頁籤

  // 沒有逐打席時的終場比分、狀態與打線；一軍例行賽放進「總覽」頁籤，其他賽別直接顯示。
  const finalScore = (
    /* 已完賽但無逐打席（歷史場）：終場比分（共用比分元件；完整句子給螢幕閱讀器） */
    <div className={pageTabs.length ? "" : "mb-6 rounded-md bg-surface px-4 py-4"}
      aria-label={`終場：${String(g.away_team_name)}（客）${aw} 比 ${hs} ${String(g.home_team_name)}（主）`}>
      <div className="mb-2 text-xs font-bold tracking-[0.06em] text-muted">終場・左客右主</div>
      <Scoreline away={{ code: String(g.away_team_code ?? ""), name: String(g.away_team_name ?? ""), score: aw }}
        home={{ code: String(g.home_team_code ?? ""), name: String(g.home_team_name ?? ""), score: hs }} />
    </div>
  );
  const statusLine = (
    <p className="flex items-center gap-2 text-sm text-muted">
      {liveSnapshot
        ? <StatusBadge tone={phaseTone(liveSnapshot.phase)}>{phaseLabel(liveSnapshot.phase)}</StatusBadge>
        : notNeeded
          ? <StatusBadge tone="done">{POSTSEASON_COPY.status.not_needed}</StatusBadge>
          : unconfirmedStarted
          ? <StatusBadge tone={phaseTone("unknown")}>{phaseLabel("unknown")}</StatusBadge>
          : <span>尚未開賽</span>}
    </p>
  );
  // 沒有總覽頁內容可併入的場次（歷史無逐打席、逐打席還沒進來）才在比分或狀態下方另列。
  const tail = data.livelog.length === 0 && (
    <>
      {/* 延賽/保留：有總覽場已併入賽事資訊卡（裁判下方）；歷史無總覽場在此 fallback */}
      {/* 狀態章只用官方 `delay_kind` 原文、不寫成因（全庫沒有任何欄位存得下延賽理由；
          原「因雨」與 ☔ 依 #218 emoji 處置改為紅字狀態章）。 */}
      {g.delay_kind && delayNote && (
        <Notice className="mb-6" tone="hold" label={String(g.delay_kind)}>{delayNote}</Notice>
      )}

      {/* 決勝資訊已併入總覽焦點卡；僅歷史無逐打席場次（無總覽）時在此顯示 */}
      {completed && (decisionItems.length > 0 || mvp) && (
        <Card padding="px-4 py-3" className="mb-6 flex flex-wrap gap-x-5 gap-y-1.5 text-sm">
          {decisionItems.map((d) => (
            <span key={d.label}><span className="text-muted">{d.label}</span>{" "}
              <span className="font-medium text-ink">{d.pid ? <PlayerLink pid={d.pid} name={d.value} /> : d.value}</span>
              {d.note ? <span className="ml-1 text-xs text-muted">{d.note}</span> : null}</span>
          ))}
          {data.people[String(g.mvp_id)] && (
            <span><span className="text-muted">MVP</span>{" "}
              <span className="font-medium text-ink"><PlayerLink pid={String(g.mvp_id ?? "")} name={String(data.people[String(g.mvp_id)])} /></span>
              {data.decision_counts?.mvp ? <span className="ml-1 text-xs text-muted">本季第 {data.decision_counts.mvp} 次</span> : null}</span>
          )}
        </Card>
      )}
    </>
  );

  return (
    <div>
      <GameHead g={g} sno={sno} kind={String(g.kind_code ?? kind)} />
      {/* #273 N38：下一場目標解析完成前只保留同高空位，連結出現後文字與去向一次定案。 */}
      {entry && <div className="mb-4 flex min-h-11 justify-end">{entry.pending
        ? <span aria-hidden="true" data-testid="report-link-pending" className="min-h-11" />
        : <Link href={entry.href} className="min-h-11 py-3 text-sm font-semibold text-accent underline">{entry.text}</Link>}</div>}
      {liveInterrupted && (
        <Notice className="mb-3" label="更新中斷">
          即時更新暫時中斷；畫面保留最後一次成功賽況，恢復連線後會自動續接。
        </Notice>
      )}

      {finalPending ? (
        <div data-testid="final-pending" className="mb-8 space-y-4">
          <p className="flex flex-wrap items-center gap-2 text-sm text-muted">
            <StatusBadge tone={phaseTone("final")}>{FINAL_PENDING_LABEL}</StatusBadge>
            <span>終場比分確認中，資料到齊後自動顯示。</span>
          </p>
          {liveSnapshot && <LiveGameLineups snapshot={liveSnapshot} />}
        </div>
      ) : data.livelog.length > 0 ? (
        <section className="mb-8 space-y-4">
          <GameBoard data={data} idx={idx} setIdx={setIdx} view={tab === "pbp" ? "pbp" : "overview"} wp={wp ?? undefined} gameSno={sno}
            onNavigate={() => setView("pbp")}
            facts={facts?.plate_appearances ?? null}
            highlightSelection={!plainLinescore}
            tabs={<StickyNavBar label="賽況檢視" flush>
              <MainTabs label="賽況檢視" value={tab} onChange={setView} items={pageTabs} panelId="game-panel" />
            </StickyNavBar>}
            panelId="game-panel" panelLabelledBy={mainTabId("game-panel", tab)}>
          {tab === "overview" && (
            <>
              {isProvisional(facts) && showRecap && (
                <div className="flex justify-end px-1"><ProvisionalBadge /></div>
              )}
              {showRecap ? (
                <RecapMain facts={facts} decisions={decisionItems} mvp={mvp}
                  highlights={visibleHighlights} highlightsPending={highlightsPending}
                  milestones={milestoneItems} info={info}
                  onJump={jumpToPa} onPlayByPlay={() => setView("pbp")} />
              ) : (
                <GameOverview wp={wp ?? []} log={data.livelog}
                  homeName={String(g.home_team_name)} awayName={String(g.away_team_name)}
                  homeColor={teamColor(String(g.home_team_code ?? ""))}
                  awayColor={teamColor(String(g.away_team_code ?? ""))}
                  onJump={jumpToPa} highlights={visibleHighlights} highlightsPending={highlightsPending}
                  milestones={milestoneItems} info={info}
                  mvp={completed ? mvp : null} decisions={decisionItems} />
              )}
              {liveSnapshot
                ? <LiveGameLineups snapshot={liveSnapshot} />
                : <StartingLineups game={g} log={data.livelog} pitching={data.pitching} />}
              <WinProbChart items={wp ?? []}
                homeName={String(g.home_team_name)} awayName={String(g.away_team_name)}
                homeColor={teamColor(String(g.home_team_code ?? ""))} onSelect={jumpToPa} />
              {/* WP 曲線誠實註記（UX-WP-DISCLOSURE1）：文案事實基準凍結於卡面，
                  數字出自 GAME-RECAP-WP-VAL1/CAL1 時間外驗證；連結至方法頁對應節。 */}
              {(wp?.length ?? 0) >= 4 && (
                <p className="-mt-2 px-1 text-xs leading-relaxed text-muted">
                  局面勝率：僅依比分・壘位・出局數與歷史主場優勢推算，未含兩隊戰力與先發投手；
                  領先／落後方極端區間有已知 ±4–6 個百分點偏差。
                  <Link href={methodologyHref("winprob-validation")}
                    className="ml-1 whitespace-nowrap underline decoration-line underline-offset-2 hover:text-accent">
                    驗證與已知限制 →
                  </Link>
                </p>
              )}
            </>
          )}
          {tab === "pregame" && <PregameNotes data={notes} started />}
          {boxTab && (
            <BoxTabs data={data} tab={boxTab} onTabChange={setView} showTabs={false} />
          )}
          </GameBoard>
        </section>
      ) : pageTabs.length > 0 ? (
        /* 一軍例行賽已開打或完賽、但沒有逐打席：總覽放比分或狀態與打線，看點在「賽前」。 */
        <section className="mb-8">
          <StickyNavBar label="賽況檢視" flush>
            <MainTabs label="賽況檢視" value={tab} onChange={setView} items={pageTabs} panelId="game-panel" />
          </StickyNavBar>
          <TabPanel id="game-panel" labelledBy={mainTabId("game-panel", tab)}>
            {tab === "pregame"
              ? <PregameNotes data={notes} started>{!completed && pregameCard}</PregameNotes>
              : (
                <div className="space-y-4">
                  {completed ? finalScore : statusLine}
                  {!completed && liveSnapshot && <LiveGameLineups snapshot={liveSnapshot} />}
                  {tail}
                </div>
              )}
          </TabPanel>
        </section>
      ) : completed ? finalScore : (
        /* 未開賽：固定語意的賽前勝率 */
        <div className="mb-8 space-y-4">
          {postseasonInfo}
          {statusLine}
          {/* 一軍例行賽順序（#396 核定）：本季戰績 → 觀戰重點 → 賽前勝率 → 先發名單；其他賽別維持先發名單 → 勝率說明。 */}
          {hasNotes && <PregameNotes data={notes} started={false}>{pregameCard}</PregameNotes>}
          {liveSnapshot && <LiveGameLineups snapshot={liveSnapshot} />}
          {!hasNotes && pregameCard}
        </div>
      )}

      {pageTabs.length === 0 && tail}
    </div>
  );
}
