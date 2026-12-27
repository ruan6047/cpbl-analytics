import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  applyLiveSnapshot,
  canShowPostgameConclusions,
  hasFinalResult,
  hasStartedPlay,
  officialCompletionOf,
  requiresOfficialCompletion,
  inningLabel,
  isTopHalf,
  liveCaptureCoverage,
  lineupMessage,
  liveScorebarScores,
  nextPollDelay,
  plateAppearancePitchCountLabel,
  resolveStatusSnapshot,
  shouldFetchLivePayload,
  officialLivePitchCall,
  trackingEmptyMessage,
  trackingPendingMessage,
  trackmanAvailability,
  type LiveApiResponse,
  type LiveSnapshot,
} from "./live-game.ts";

const snapshot = (overrides: Partial<LiveSnapshot> = {}): LiveSnapshot => ({
  game_id: "2026-A-231",
  game_sno: 231,
  kind_code: "A",
  phase: "live",
  raw_status: "START",
  inning: 1,
  half: "top",
  event_count: 2,
  tracking_count: 0,
  tracking_availability: "pending",
  poll_after_seconds: 12,
  freshness: "fresh",
  source_status: "ok",
  stale_after_seconds: 45,
  source: { fetched_at: "2026-07-30T13:00:00+00:00", version: "v1" },
  away: {
    team: { code: "AAA", name: "客隊" }, score: 1,
    inning_score: [{ Seq: 1, Score: "1" }],
    lineup: { availability: "announced", items: [], first_observed_at: null },
    hitters: [{ HitterAcnt: "11", HitterName: "客隊一棒", Avg: 0.3 }], pitchers: [],
    probable_pitcher: { availability: "not_announced" },
  },
  home: {
    team: { code: "BBB", name: "主隊" }, score: 0,
    inning_score: [{ Seq: 1, Score: "0" }],
    lineup: { availability: "partial", items: [], first_observed_at: null },
    hitters: [], pitchers: [], probable_pitcher: { availability: "not_announced" },
  },
  livelog: [
    { MainEventNo: "1", VisitingHomeType: "1", InningSeq: 1, VisitingScore: 0, HomeScore: 0,
      IsChangePlayer: "0", Content: "壞球。", HitterAcnt: "11", HitterName: "客隊一棒" },
    { MainEventNo: "2", VisitingHomeType: "1", InningSeq: 1, VisitingScore: 1, HomeScore: 0,
      IsChangePlayer: "0", Content: "適時安打。", HitterAcnt: "11", HitterName: "客隊一棒" },
  ],
  ...overrides,
});

const response = (liveSnapshot: LiveSnapshot | null): LiveApiResponse => ({
  game: { away_score: 0, home_score: 0, away_team_name: "舊客隊", home_team_name: "舊主隊" },
  scoreboard: [], livelog: [], batting: [], pitching: [], people: {}, records: {}, batter_avg: {},
  detail: null, decisions: {}, decision_counts: null, has_tracking: false, tracking: [], spray: [],
  live_snapshot: liveSnapshot,
});


// ───── #237 完賽投手表優先持久值（純合成：年份 2031、場號 901、選手與事件皆虛構，非實際來源觀測）─────
// IP 是原子 pair：inning_pitched_cnt＝整局、inning_pitched_div3＝餘數 0／1／2（不是總出局數）。
const finalPitchers = [
  { PitcherAcnt: "PA01", PitcherName: "虛構投手甲", InningPitchedCnt: 1, InningPitchedDiv3Cnt: 2, PitchCnt: 18 },
  { PitcherAcnt: "PB02", PitcherName: "虛構投手乙", InningPitchedCnt: 1, InningPitchedDiv3Cnt: 0, PitchCnt: 4 },
];
const finalEvent = (evt: string, content: string) => ({
  MainEventNo: evt, VisitingHomeType: "1", InningSeq: 2, VisitingScore: 1, HomeScore: 0,
  IsChangePlayer: "0", IsStrike: "1", PitchCnt: Number(evt), Content: content,
  HitterAcnt: "H03", HitterName: "虛構打者丙", PitcherAcnt: "PA01", PitcherName: "虛構投手甲",
});
const finalSnapshot = (overrides: Partial<LiveSnapshot> = {}): LiveSnapshot => snapshot({
  game_id: "2031-A-901", game_sno: 901, phase: "final", freshness: "final", poll_after_seconds: null,
  event_count: 3,
  home: { ...snapshot().home, pitchers: finalPitchers },
  livelog: [finalEvent("17", "好球。"), finalEvent("18", "三振，3人出局。"), finalEvent("18", "比賽結束。")],
  ...overrides,
});
const persistedGame: NonNullable<LiveApiResponse["game"]> = {
  year: 2031, kind_code: "A", game_sno: 901, away_score: 1, home_score: 0, completed: true,
};
const persistedPitching: LiveApiResponse["pitching"] = [
  { year: 2031, kind_code: "A", game_sno: 901, pitcher_acnt: "PA01", visiting_home_type: "2",
    inning_pitched_cnt: 2, inning_pitched_div3: 0, pitch_cnt: 18 },
  { year: 2031, kind_code: "A", game_sno: 901, pitcher_acnt: "PB02", visiting_home_type: "2",
    inning_pitched_cnt: 0, inning_pitched_div3: 0, pitch_cnt: 3 },
];
const applyFinal = (
  game: LiveApiResponse["game"], pitching: LiveApiResponse["pitching"], snap = finalSnapshot(),
): LiveApiResponse => applyLiveSnapshot({ ...response(snap), game, pitching });
const pitcherRow = (out: LiveApiResponse, acnt: string) =>
  out.pitching.find((row) => row.pitcher_acnt === acnt);
const ipOf = (out: LiveApiResponse, acnt: string) =>
  [pitcherRow(out, acnt)?.inning_pitched_cnt, pitcherRow(out, acnt)?.inning_pitched_div3];

test("#237 completed===true 且同場同隊同投手：投手表 IP pair／球數優先持久值，0 是有效已知值", () => {
  const snap = finalSnapshot();
  const out = applyFinal(persistedGame, persistedPitching, snap);
  assert.deepEqual(ipOf(out, "PA01"), [2, 0], "持久 2 局優先於即時 1 又 2/3 局");
  assert.equal(pitcherRow(out, "PA01")?.pitch_cnt, 18);
  assert.deepEqual(ipOf(out, "PB02"), [0, 0], "持久 0 局是已知值，不得退回即時值");
  assert.equal(pitcherRow(out, "PB02")?.pitch_cnt, 3);
  // 名單、順序、姓名沿用 snapshot；不丟 livelog，末事件出局敘述與結束公告都保留
  assert.deepEqual(out.pitching.map((row) => row.pitcher_acnt), ["PA01", "PB02"]);
  assert.equal(pitcherRow(out, "PA01")?.pitcher_name, "虛構投手甲");
  assert.deepEqual(out.livelog.map((row) => row.content), ["好球。", "三振，3人出局。", "比賽結束。"]);
  assert.equal(out.live_snapshot, snap);
});

test("#237 completed 非嚴格 true、snapshot 尚非 final：保留即時投手值（不以比分或 final 推定完整）", () => {
  const withoutCompleted = { year: 2031, kind_code: "A", game_sno: 901, away_score: 1, home_score: 0 };
  const games: LiveApiResponse["game"][] = [
    { ...persistedGame, completed: false }, { ...persistedGame, completed: null },
    { ...persistedGame, completed: "true" }, { ...persistedGame, completed: 1 }, withoutCompleted, null,
  ];
  for (const game of games) {
    const out = applyFinal(game, persistedPitching);
    assert.deepEqual(ipOf(out, "PA01"), [1, 2], JSON.stringify(game));
    assert.equal(pitcherRow(out, "PB02")?.pitch_cnt, 4, JSON.stringify(game));
  }
  // 持久 completed 為 true 但 snapshot 仍是賽中／未開打：兩來源矛盾，fail-closed 保留即時
  for (const phase of ["live", "scheduled"] as const) {
    const out = applyFinal(persistedGame, persistedPitching, finalSnapshot({ phase, freshness: "fresh" }));
    assert.deepEqual(ipOf(out, "PA01"), [1, 2], phase);
    assert.deepEqual(ipOf(out, "PB02"), [1, 0], phase);
  }
});

test("#237 身份不一致或持久列有歧義：不採持久值，fail-closed 保留即時", () => {
  const games: LiveApiResponse["game"][] = [
    { ...persistedGame, game_sno: 902 }, { ...persistedGame, kind_code: "E" }, { ...persistedGame, year: 2030 },
  ];
  for (const game of games) {
    assert.deepEqual(ipOf(applyFinal(game, persistedPitching), "PA01"), [1, 2], JSON.stringify(game));
  }
  const pa01 = (over: LiveApiResponse["pitching"][number] = {}) => ({ ...persistedPitching[0], pitch_cnt: 21, ...over });
  const pitchingCases: LiveApiResponse["pitching"][] = [
    [pa01({ pitcher_acnt: "PA99" })], [pa01({ visiting_home_type: "1" })],
    [pa01(), pa01({ inning_pitched_cnt: 3 })],
    [pa01({ year: 2030 })], [pa01({ kind_code: "E" })], [pa01({ game_sno: 902 })], [],
  ];
  for (const pitching of pitchingCases) {
    const out = applyFinal(persistedGame, pitching);
    assert.deepEqual(ipOf(out, "PA01"), [1, 2], JSON.stringify(pitching));
    assert.equal(pitcherRow(out, "PA01")?.pitch_cnt, 18, JSON.stringify(pitching));
  }
});

test("#237 IP pair 原子採用：任一半缺／無效就整對保留即時；球數逐欄獨立，0 有效", () => {
  const badValues: (number | string | null)[] = [null, "", "六", 5.5, -3, Number.NaN];
  for (const bad of badValues) {
    const out = applyFinal(persistedGame, [
      { pitcher_acnt: "PA01", visiting_home_type: "2", inning_pitched_cnt: bad, inning_pitched_div3: 0, pitch_cnt: 20 },
      { pitcher_acnt: "PB02", visiting_home_type: "2", inning_pitched_cnt: 0, inning_pitched_div3: 0, pitch_cnt: bad },
    ]);
    assert.deepEqual(ipOf(out, "PA01"), [1, 2], `整局=${String(bad)}`);
    assert.equal(pitcherRow(out, "PA01")?.pitch_cnt, 20);
    assert.deepEqual(ipOf(out, "PB02"), [0, 0]);
    assert.equal(pitcherRow(out, "PB02")?.pitch_cnt, 4, `球數=${String(bad)}`);
  }
  for (const div3 of [null, "", 3, -1, 1.5]) {
    const out = applyFinal(persistedGame, [
      { pitcher_acnt: "PA01", visiting_home_type: "2", inning_pitched_cnt: 2, inning_pitched_div3: div3, pitch_cnt: 0 },
    ]);
    assert.deepEqual(ipOf(out, "PA01"), [1, 2], `餘數=${String(div3)}：不得拼成持久整局＋即時餘數`);
    assert.equal(pitcherRow(out, "PA01")?.pitch_cnt, 0, "持久球數 0 是已知值");
  }
  const missing = applyFinal(persistedGame, [
    { pitcher_acnt: "PA01", visiting_home_type: "2", inning_pitched_cnt: 2, pitch_cnt: 20 },
  ]);
  assert.deepEqual(ipOf(missing, "PA01"), [1, 2], "缺餘數欄＝未知，不是 0，也不拼半對");
  assert.equal(pitcherRow(missing, "PA01")?.pitch_cnt, 20);
});

test("live 前景依 API 建議 12 秒輪詢，背景與 final 都停止 timer", () => {
  assert.equal(nextPollDelay(snapshot(), true), 12_000);
  assert.equal(nextPollDelay(snapshot(), false), null);
  assert.equal(nextPollDelay(snapshot({ phase: "final", poll_after_seconds: null }), true), null);
  assert.equal(nextPollDelay(snapshot({ phase: "scheduled", poll_after_seconds: null }), true), 60_000);
});

test("canonical half 同時接受 worker 的 1/2 與語意化 top/bottom", () => {
  assert.equal(isTopHalf("1"), true);
  assert.equal(isTopHalf(1), true);
  assert.equal(isTopHalf("top"), true);
  assert.equal(isTopHalf("2"), false);
  assert.equal(isTopHalf("bottom"), false);
});

test("status 只有事件數增加或尚無本地快照時才抓 full live payload", () => {
  assert.equal(shouldFetchLivePayload(null, snapshot()), true);
  assert.equal(shouldFetchLivePayload(snapshot(), snapshot()), false);
  assert.equal(shouldFetchLivePayload(snapshot(), snapshot({ event_count: 3 })), true);
  assert.equal(shouldFetchLivePayload(snapshot(), snapshot({ source_status: "error" })), false);
});

test("頂部記分條以 snapshot 累計比分為準，不被最後事件的滯後比分倒退", () => {
  assert.deepEqual(
    liveScorebarScores(
      { away_score: 5, home_score: 0 },
      { visiting_score: 4, home_score: 0 },
    ),
    { away: 5, home: 0 },
  );
  assert.deepEqual(
    liveScorebarScores({}, { visiting_score: 4, home_score: 0 }), { away: 4, home: 0 });
  assert.deepEqual(
    liveScorebarScores({ away_score: null }, { visiting_score: 4 }), { away: 4, home: 0 });
});

test("賽況 Hero 收納狀態、賽事脈絡與更新時間，頁面不再另設狀態卡或返回連結", () => {
  const board = readFileSync(new URL("../components/game-board.tsx", import.meta.url), "utf8");
  const page = readFileSync(new URL("../app/games/[sno]/game-live-page.tsx", import.meta.url), "utf8");
  assert.match(board, /phaseLabel\(snapshot\.phase\)/);
  assert.match(board, /最後更新/);
  // #218：日期／球場／場次改由頁頂小郵戳＋序號列承載（記分條狀態列不再重複），仍在頁首、不另設狀態卡。
  assert.match(page, /<Postmark date=\{date\}/);
  assert.match(page, /No\.\$\{sno\}/);
  assert.ok(page.indexOf("<GameHead") < page.indexOf("<GameBoard"), "頁頂（郵戳＋序號）必須在記分條上方");
  assert.ok(board.indexOf("<ScoreBar") < board.indexOf("{tabs}"), "Hero 必須在主頁籤上方");
  assert.doesNotMatch(page, /← 返回賽況列表/);
  assert.doesNotMatch(page, /最後更新 \{liveSnapshot\.source\.fetched_at/);
});

test("收合打席標示整個打席實際用球數，不標示隱藏球數", () => {
  assert.equal(plateAppearancePitchCountLabel(3), "（3 球）");
  assert.equal(plateAppearancePitchCountLabel(1), "（1 球）");
});

test("收合打席把總球數放在投打名稱後，而非結果行後", () => {
  // UX-GAME-PA1：逐打席改用共用打席卡後，球數由 game-board 算、由 play-card 排版，
  // 故守衛跨兩檔——意圖不變（球數黏在打者名後面，不落到結果敘述之後）。
  const board = readFileSync(new URL("../components/game-board.tsx", import.meta.url), "utf8");
  // #237：球數來自打席成員的投手累計 pitch_cnt（paPitchCount），不是來源列數；行為由 game-board.test 的 SSR 測試證明。
  assert.match(board, /const paCount = paPitchCount\(log, g\.idxs\);/);
  assert.match(board, /pitchCountLabel=\{paCount !== null && paCount > 1\s*\?\s*plateAppearancePitchCountLabel\(paCount\) : null\}/);
  assert.doesNotMatch(board, /plateAppearancePitchCountLabel\(g\.idxs\.length\)/, "不得退回以來源列數當球數");
  const card = readFileSync(new URL("../components/play-card.tsx", import.meta.url), "utf8");
  const nameAt = card.indexOf("<PlayerLink");
  const countAt = card.indexOf("{pitchCountLabel &&");
  const resultAt = card.indexOf("{(resultAction ?? \"\").trim()}");
  assert.ok(nameAt >= 0 && countAt > nameAt, "球數必須排在打者名之後");
  assert.ok(resultAt > countAt, "球數必須排在官方結果之前（不落到結果行後）");
});

test("live 即使已有比分也不得啟用賽後結論，只有 final 或歷史無 snapshot 場可啟用", () => {
  assert.equal(canShowPostgameConclusions(snapshot({ phase: "live" }), 2), false);
  assert.equal(canShowPostgameConclusions(snapshot({ phase: "reserved" }), 2), false);
  assert.equal(canShowPostgameConclusions(snapshot({ phase: "final" }), 2), true);
  assert.equal(canShowPostgameConclusions(null, 2), true);
  assert.equal(canShowPostgameConclusions(null, 0), false);
});

test("status 200 但 snapshot null 時保留 last-known-good 並標示來源中斷", () => {
  const previous = snapshot();
  assert.deepEqual(resolveStatusSnapshot(previous, null), {
    accepted: false,
    interrupted: true,
    snapshot: previous,
  });
  const next = snapshot({ event_count: 3 });
  assert.deepEqual(resolveStatusSnapshot(previous, next), {
    accepted: true,
    interrupted: false,
    snapshot: next,
  });
});

test("#237 完賽且從無即時快照：status 回 null 屬正常缺失，不顯示更新中斷", () => {
  // 純函式反例（非 production 取證）：完整 payload 成功且 game.completed === true、
  // live_snapshot 與 previous 皆 null；60 秒後 status 仍回 null。
  const completedRun = { completed: true };
  const first = resolveStatusSnapshot(null, null, completedRun);
  assert.deepEqual(first, { accepted: false, interrupted: false, snapshot: null });
  // 連續多輪 null 仍是正常缺失（不合成 snapshot、不累積成中斷）。
  assert.deepEqual(resolveStatusSnapshot(first.snapshot, null, completedRun),
    { accepted: false, interrupted: false, snapshot: null });
});

test("#237 completed 非嚴格 true（false／undefined／非布林）或只有比分，不得解除中斷警示", () => {
  // 先綁變數：帶比分欄的列直接寫物件字面量會被 tsc 超額屬性檢查擋下。
  const scoredNotCompleted = { completed: undefined, away_score: 3, home_score: 0 };
  const contexts = [{ completed: false }, {}, { completed: "true" }, { completed: 1 }, scoredNotCompleted];
  for (const context of contexts) {
    assert.deepEqual(resolveStatusSnapshot(null, null, context),
      { accepted: false, interrupted: true, snapshot: null }, JSON.stringify(context));
  }
  // 未傳 context＝原語意（中斷）。
  assert.deepEqual(resolveStatusSnapshot(null, null), { accepted: false, interrupted: true, snapshot: null });
});

test("#237 previous 有效時 incoming null 即使 completed=true 仍保留 last-good 並警示；error／stale 警示、有效快照恢復", () => {
  const completedRun = { completed: true };
  const previous = snapshot();
  assert.deepEqual(resolveStatusSnapshot(previous, null, completedRun),
    { accepted: false, interrupted: true, snapshot: previous });
  const errored = snapshot({ source_status: "error" });
  assert.deepEqual(resolveStatusSnapshot(previous, errored, completedRun),
    { accepted: true, interrupted: true, snapshot: errored });
  // 從無快照的完賽場，之後真的收到 error snapshot 仍須警示。
  assert.equal(resolveStatusSnapshot(null, errored, completedRun).interrupted, true);
  const stale = snapshot({ freshness: "stale" });
  assert.deepEqual(resolveStatusSnapshot(previous, stale, completedRun),
    { accepted: true, interrupted: true, snapshot: stale });
  const recovered = snapshot({ event_count: 3 });
  assert.deepEqual(resolveStatusSnapshot(stale, recovered, completedRun),
    { accepted: true, interrupted: false, snapshot: recovered });
});

test("#237 賽況頁以最近成功完整 payload 的 completed 傳入 status 判定，網路錯誤分支不變", () => {
  const page = readFileSync(new URL("../app/games/[sno]/game-live-page.tsx", import.meta.url), "utf8");
  // completed 只在 loadFull 成功後更新，且只認嚴格布林 true。
  const load = page.indexOf("const loadFull = async");
  const setCompleted = page.indexOf("completedRef.current = next.game?.completed === true;");
  assert.ok(load >= 0 && setCompleted > load, "completed 必須取自成功的完整 payload");
  // 容許多行排版與尾逗號；參數順序與 completed 來源仍逐字釘住。
  // #345 plan-2：context 另帶 DB 原始列比分（dbScoreRef，於 loadFull 取自覆蓋前的 raw.game）。
  assert.match(page,
    /resolveStatusSnapshot\(\s*previous,\s*status\.live_snapshot,\s*\{\s*completed:\s*completedRef\.current,\s*\.\.\.dbScoreRef\.current\s*\},?\s*\)/);
  assert.match(page, /dbScoreRef\.current = \{ away_score: raw\.game\?\.away_score, home_score: raw\.game\?\.home_score \};/);
  assert.match(page, /setRefreshIssue\(resolved\.interrupted \? "source" : null\)/);
  // 真正的網路錯誤仍標示 network／首次載入失敗仍顯示錯誤頁。
  assert.match(page, /if \(hasData\) setRefreshIssue\("network"\);\s*else setErr\(true\);/);
});

test("canonical snapshot 覆蓋每日 DB 的比分與事件，並正規化 raw 欄位", () => {
  const live = snapshot();
  live.away.inning_score = [{ Seq: 1, Score: "1" }, { Seq: 2, Score: "0" }];
  live.away.hitters = [{ HitterAcnt: "11", HitterName: "客隊一棒", HitCnt: 3, HittingCnt: 2, Avg: 0.3 }];
  const out = applyLiveSnapshot(response(live));
  assert.equal(out.game?.away_score, 1);
  assert.equal(out.game?.home_score, 0);
  assert.equal(out.game?.away_team_name, "客隊");
  assert.equal(out.livelog.length, 2);
  assert.equal(out.livelog[0].main_event_no, "1");
  assert.equal(out.livelog[0].is_change_player, false);
  assert.equal(out.livelog[1].is_score, true);
  assert.equal(out.scoreboard[0].visiting_home_type, "1");
  assert.equal(out.game?.away_hits, 2);
  assert.equal(out.scoreboard.every((row) => row.hitting_cnt === null && row.error_cnt === null), true);
  assert.equal(out.batting[0].hitter_acnt, "11");
  assert.deepEqual(out.batter_avg, {}, "A 賽別打擊率由 API 截至該場提供，不用快照 Avg（#394）");
  assert.equal(out.live_snapshot?.phase, "live");
});

test("賽中 TrackMan 缺資料的所有入口都使用中性整理中文案", () => {
  assert.match(trackingPendingMessage(snapshot()), /賽中逐球追蹤尚在整理/);
  assert.doesNotMatch(trackingPendingMessage(snapshot()), /未設置|無設備/);
  const boxTabs = readFileSync(new URL("../app/games/[sno]/box-tabs.tsx", import.meta.url), "utf8");
  assert.match(boxTabs, /trackingPendingMessage\(data\.live_snapshot\)/);
});

test("前端 union 對齊 backend 可輸出的賽前與 tracking availability", () => {
  assert.equal(nextPollDelay(snapshot({ phase: "probable_announced" }), true), 60_000);
  const pending = snapshot({ tracking_availability: "not_announced" });
  assert.equal(pending.tracking_availability, "not_announced");
});

test("stale 或 source error 仍保留 last-known-good 事件", () => {
  const stale = snapshot({ freshness: "stale", source_status: "error" });
  const out = applyLiveSnapshot(response(stale));
  assert.equal(out.livelog.length, 2);
  assert.equal(out.live_snapshot?.freshness, "stale");
  assert.equal(out.live_snapshot?.source_status, "error");
});

// 生產實測（2026-07-31）：worker 對 SCHEDULED 場回 inning=1／half=1／event_count=0 佔位，
// 對 FINISHED 場回 inning=9／half=2 真值。只判 inning truthy 會讓未開賽顯示「▲ 1 局」。
test("未開打場次不顯示局數，即使 worker 回 inning=1 佔位", () => {
  const pre = { inning: 1, half: "1", event_count: 0 } as const;
  for (const phase of ["scheduled", "probable_announced", "lineup_announced"] as const) {
    const s = snapshot({ phase, raw_status: "SCHEDULED", ...pre });
    assert.equal(hasStartedPlay(s), false, `${phase} 不應視為已開打`);
    assert.equal(inningLabel(s, "glyph"), null, `${phase} 不應顯示局數`);
    assert.equal(inningLabel(s, "text"), null, `${phase} 不應播報局數`);
  }
});

test("已開打場次照常顯示局數；上下半局對應 worker 的 1/2", () => {
  const live = snapshot({ phase: "live", inning: 4, half: "1", event_count: 12 });
  assert.equal(hasStartedPlay(live), true);
  assert.equal(inningLabel(live, "glyph"), "▲ 4 局");
  assert.equal(inningLabel(live, "text"), "上4局");

  const final = snapshot({ phase: "final", inning: 9, half: "2", event_count: 355 });
  assert.equal(inningLabel(final, "glyph"), "▼ 9 局");
  assert.equal(inningLabel(final, "text"), "下9局");
});

test("保留賽等非 live/final phase 以 event_count 認定是否已開打", () => {
  const played = snapshot({ phase: "reserved", inning: 5, half: "2", event_count: 180 });
  assert.equal(hasStartedPlay(played), true);
  assert.equal(inningLabel(played, "glyph"), "▼ 5 局");

  const rainedOut = snapshot({ phase: "postponed", inning: 1, half: "1", event_count: 0 });
  assert.equal(hasStartedPlay(rainedOut), false);
  assert.equal(inningLabel(rainedOut, "glyph"), null);
});

test("兩隊 lineup 可各自 partial，stale/error 不偽裝成未公布", () => {
  assert.equal(lineupMessage("announced", "fresh", "ok"), "已公布");
  assert.equal(lineupMessage("partial", "fresh", "ok"), "部分公布");
  assert.equal(lineupMessage("not_announced", "fresh", "ok"), "尚未公布");
  assert.equal(lineupMessage("announced", "stale", "ok"), "資料可能已過期（保留最近名單）");
  assert.equal(lineupMessage("announced", "fresh", "error"), "來源中斷（保留最近名單）");
});

// ── 官方既有欄位（LIVE-SNAPSHOT-FIELDS1）─────────────────────────────────
// fixture 為生產真實 payload。父卡與 FIX1 的漏網全出於手寫 mock 比真實資料更完整
// 更乾淨（自行補 ErrorCnt、把 RunBattedINCnt 拼成 RunBattedIncnt），
// 等於用對契約的想像驗證對契約的實作。

const realGame = JSON.parse(
  readFileSync(new URL("./__fixtures__/stats_game_2026-A-234.json", import.meta.url), "utf8"),
) as Record<string, never>;

// 把真實官方 payload 轉成 worker 產出的 snapshot 形狀（與 build_snapshot 對齊）
const realSnapshot = (overrides: Partial<LiveSnapshot> = {}): LiveSnapshot => {
  const g = realGame as Record<string, Record<string, never>>;
  const side = (key: "Visiting" | "Home") => {
    const s = g[key] as Record<string, never>;
    return {
      team: { code: (s.Team as Record<string, string>).Code, name: (s.Team as Record<string, string>).Name },
      score: Number(s.Score), hits: Number(s.HittingCnt), errors: Number(s.ErrorCnt),
      record: { w: null, l: null, t: null },
      inning_score: s.InningScore as unknown as Record<string, unknown>[],
      lineup: { availability: "announced" as const, items: [], first_observed_at: null },
      hitters: s.Hitters as unknown as Record<string, unknown>[],
      pitchers: s.Pitchers as unknown as Record<string, unknown>[],
      probable_pitcher: { availability: "not_announced" as const },
    };
  };
  const person = (k: string) => {
    const p = g[k] as unknown as { Acnt: string; Name: string; YearlyCount?: number } | undefined;
    if (!p?.Acnt) return null;
    return p.YearlyCount == null
      ? { player_id: p.Acnt, name: p.Name }
      : { player_id: p.Acnt, name: p.Name, yearly_count: p.YearlyCount };
  };
  return snapshot({
    phase: "final", raw_status: "FINISHED", inning: 9, half: "2",
    event_count: 260, away: side("Visiting"), home: side("Home"),
    decisions: {
      winning_pitcher: person("WinningPitcher"), losing_pitcher: person("LoserPitcher"),
      closer: person("Closer"), mvp: person("MVP"),
    },
    skip_trackman: false,
    ...overrides,
  });
};

/** 真實 stats payload → worker canonical 的逐球子集；不可另手寫官方欄位名稱。 */
const realLiveSnapshot = (mode: "available" | "empty" | "old" = "available"): LiveSnapshot => {
  const game = realGame as unknown as { LiveLog: Record<string, unknown>[] };
  const livelog = game.LiveLog.map((event) => {
    const raw = event.Trackman as Record<string, Record<string, Record<string, unknown>>> | null;
    const tag = raw?.Play?.PitchTag;
    const release = raw?.Pitch?.Release;
    const location = raw?.Pitch?.Location;
    const launch = raw?.Hit?.Launch;
    const landing = raw?.Hit?.LandingFlat;
    const row: Record<string, unknown> = {
      MainEventNo: event.MainEventNo, PitcherAcnt: event.PitcherAcnt, HitterAcnt: event.HitterAcnt,
      InningSeq: event.InningSeq, VisitingHomeType: event.VisitingHomeType,
      IsChangePlayer: event.IsChangePlayer, PitchCnt: event.PitchCnt,
      IsBall: event.IsBall, IsStrike: event.IsStrike, Content: event.Content,
    };
    if (mode !== "old") row.trackman = mode === "empty" || !raw ? null : {
      pitch_call: tag?.PitchCall ?? null, tagged_pitch_type: tag?.TaggedPitchType ?? null,
      rel_speed: release?.RelSpeed ?? null, plate_loc_side: location?.PlateLocSide ?? null,
      plate_loc_height: location?.PlateLocHeight ?? null, exit_speed: launch?.ExitSpeed ?? null,
      launch_angle: launch?.Angle ?? null, hit_spin_rate: launch?.HitSpinRate ?? null,
      hit_distance: landing?.Distance ?? null, hit_hang_time: landing?.HangTime ?? null,
    };
    return row;
  });
  return realSnapshot({
    phase: "live", raw_status: "START", freshness: "fresh",
    tracking_count: mode === "available" ? livelog.filter((row) => row.trackman).length : 0,
    livelog,
  });
};

test("真實官方 TrackMan fixture 在 live snapshot 產生逐球列；空、partial 與舊版均誠實降階", () => {
  const raw = (realGame as unknown as { LiveLog: Record<string, unknown>[] }).LiveLog;
  const rawTracked = raw.filter((row) => row.Trackman != null);
  assert.ok(rawTracked.length > 0, "fixture 必須含有官方 TrackMan 事件");

  const tracked = applyLiveSnapshot(response(realLiveSnapshot()));
  const tracking = tracked.tracking as {
    main_event_no: string; main_event_nos: string[]; rel_speed: number | null; pitch_call: string | null;
  }[];
  assert.equal(tracked.has_tracking, true);
  assert.equal(tracking.length, rawTracked.length);
  assert.equal(tracking[0].main_event_no, String(rawTracked[0].MainEventNo));
  assert.equal(tracking[0].rel_speed, (rawTracked[0].Trackman as { Pitch: { Release: { RelSpeed: number } } }).Pitch.Release.RelSpeed);
  // fixture 的首打席有五顆官方 TrackMan 球；點末球也必須取回整個打席，不能只剩選中那顆。
  const firstPa = tracking.filter((pitch) => pitch.main_event_nos.includes("0110005000"));
  assert.equal(firstPa.length, 5);
  assert.ok(firstPa.every((pitch) => pitch.main_event_nos.length === 5));
  assert.deepEqual(
    tracking.slice(0, 5).map((pitch) => pitch.pitch_call),
    ["FoulBallNotFieldable", "BallCalled", "StrikeSwinging", "BallCalled", "StrikeCalled"],
    "TrackMan 尚無 PitchCall 時，應以真實官方 IsBall／IsStrike／Content 顯示判決",
  );

  for (const mode of ["empty", "old"] as const) {
    const degraded = applyLiveSnapshot(response(realLiveSnapshot(mode)));
    assert.equal(degraded.has_tracking, false, `${mode} snapshot 不得捏造逐球資料`);
    assert.deepEqual(degraded.tracking, [], `${mode} snapshot 不得產生猜測 mapping`);
  }
});

test("API 推算的 pitch_type_est 帶進逐球 pitch_type_pred；缺值與舊快照維持 null（好球帶整打席退回官網分類）", () => {
  const snapshot = realLiveSnapshot();
  const rows = (snapshot as unknown as { livelog: { trackman?: Record<string, unknown> | null }[] }).livelog;
  let i = 0;
  for (const row of rows) if (row.trackman) row.trackman.pitch_type_est = i++ < 5 ? "四縫" : null;
  const tracking = applyLiveSnapshot(response(snapshot)).tracking as { pitch_type_pred: string | null }[];
  assert.deepEqual(tracking.slice(0, 5).map((pitch) => pitch.pitch_type_pred), ["四縫", "四縫", "四縫", "四縫", "四縫"]);
  assert.ok(tracking.slice(5).every((pitch) => pitch.pitch_type_pred === null));

  const old = applyLiveSnapshot(response(realLiveSnapshot())).tracking as { pitch_type_pred: string | null }[];
  assert.ok(old.length > 0 && old.every((pitch) => pitch.pitch_type_pred === null), "舊快照不得產生推算球種");
});

test("官方 live 判決不完整時 fail-closed，不猜測好壞球", () => {
  assert.equal(officialLivePitchCall({ IsBall: "1", IsStrike: "0", Content: "壞球。" }, null), "BallCalled");
  assert.equal(officialLivePitchCall({ IsBall: "0", IsStrike: "1", Content: "好球沒揮棒。" }, null), "StrikeCalled");
  assert.equal(officialLivePitchCall({ IsBall: "0", IsStrike: "1", Content: "擊出界外球。" }, null), "FoulBallNotFieldable");
  assert.equal(officialLivePitchCall({ IsBall: "0", IsStrike: "0", Content: "換投。" }, null), null);
});

test("擊出球展開使用原生 button、可讀名稱與 44px 觸控目標", () => {
  const board = readFileSync(new URL("../components/game-board.tsx", import.meta.url), "utf8");
  assert.match(board, /<button type="button"[^>]*min-h-11 min-w-11/);
  assert.match(board, /aria-label=.*擊出球數據/);
  assert.match(board, /aria-controls=/);
});

test("記分板 H/E 取官方隊伍層級真值；E 不再恆為 0", () => {
  const out = applyLiveSnapshot(response(realSnapshot()));
  assert.equal(out.game?.away_hits, 7);
  assert.equal(out.game?.home_hits, 7);
  assert.equal(out.game?.away_errors, 0);
  assert.equal(out.game?.home_errors, 1);   // 官方 Home.ErrorCnt=1，畫面曾印 0
  // 逐局 H/E 仍為 unknown（stats 站不供），不得由總計回填
  assert.ok(out.scoreboard.every((r) => r.hitting_cnt === null && r.error_cnt === null));
});

test("官方未供 H/E 時保持 null，不得回退成 0", () => {
  const bare = snapshot({ away: { ...snapshot().away, hits: null, errors: null, hitters: [] } });
  const out = applyLiveSnapshot(response(bare));
  assert.equal(out.game?.away_hits, null);
  assert.equal(out.game?.away_errors, null);
});

test("DB 未補資料時決勝改由 snapshot 供，有 DB 值則不倒退", () => {
  const out = applyLiveSnapshot(response(realSnapshot()));
  assert.equal(out.decisions?.["0000006906"], "W");   // 艾菩樂
  assert.equal(out.decisions?.["0000005731"], "L");   // 布雷克
  assert.equal(out.decisions?.["0000000941"], "SV");  // 陳冠宇

  const withDb = response(realSnapshot());
  withDb.decisions = { "9999999999": "W" };
  assert.deepEqual(applyLiveSnapshot(withDb).decisions, { "9999999999": "W" });
});

test("決勝資訊列所需的 game.*_id 與 people 也由 snapshot 補上", () => {
  const out = applyLiveSnapshot(response(realSnapshot()));
  assert.equal(out.game?.winning_pitcher_id, "0000006906");
  assert.equal(out.game?.losing_pitcher_id, "0000005731");
  assert.equal(out.game?.closer_id, "0000000941");
  assert.equal(out.game?.mvp_id, "0000006906");
  assert.equal(out.people["0000006906"], "艾菩樂");
  assert.equal(out.people["0000005731"], "布雷克");

  // DB 有決勝時不得由 snapshot 覆寫
  const withDb = response(realSnapshot());
  withDb.decisions = { "9999999999": "W" };
  const dbOut = applyLiveSnapshot(withDb);
  assert.equal(dbOut.game?.winning_pitcher_id, undefined);
});

test("MVP 由 snapshot 補 box 旗標與本季次數，DB 有值時不覆寫", () => {
  const out = applyLiveSnapshot(response(realSnapshot()));
  const mvpRow = out.pitching.find((r) => r.is_mvp) ?? out.batting.find((r) => r.is_mvp);
  assert.ok(mvpRow, "應在 box 列標出 MVP");
  assert.equal(String(mvpRow!.pitcher_acnt ?? mvpRow!.hitter_acnt), "0000006906");
  assert.equal((out.decision_counts as { mvp?: number }).mvp, 1);

  const withDb = response(realSnapshot());
  withDb.decisions = { "9999999999": "W" };
  const dbOut = applyLiveSnapshot(withDb);
  assert.equal(dbOut.batting.some((r) => r.is_mvp), false);
  assert.equal(dbOut.pitching.some((r) => r.is_mvp), false);
});

test("打點／觸身／盜壘的 alias 對得上真實欄位（曾整欄空白）", () => {
  const out = applyLiveSnapshot(response(realSnapshot()));
  const row = out.batting.find((r) => Number(r.at_bats) > 0)!;
  for (const key of ["rbi", "hbp", "sb"]) {
    assert.ok(key in row, `${key} 未由 alias 映射出來`);
  }
});

test("TrackMan 可用性以官方 skip_trackman 判定，未知不得說成沒有設備", () => {
  assert.equal(trackmanAvailability(null), "unknown");
  assert.equal(trackmanAvailability(snapshot()), "unknown");           // 舊 snapshot 無此欄位
  assert.equal(trackmanAvailability(snapshot({ skip_trackman: false })), "expected");
  assert.equal(trackmanAvailability(snapshot({ skip_trackman: true })), "unavailable");

  assert.ok(!/未配置|未設置/.test(trackingPendingMessage(snapshot())));
  assert.match(trackingPendingMessage(snapshot({ skip_trackman: true })), /未配置/);
});

// LIVE-SNAPSHOT-FIELDS1-F1（查核退回）：完賽且無逐球資料時，先前所有入口都硬編
// 「球場未設置 TrackMan 設備」，即使 snapshot 明確 skip_trackman=false 也照講。
// 三態必須分流，且只有 true 可宣稱未配置。
test("完賽空狀態依 skip_trackman 三態分流，false/null 不得宣稱未配置設備", () => {
  const finalWith = (skip: boolean | null) =>
    snapshot({ phase: "final", freshness: "final", ...(skip === null ? {} : { skip_trackman: skip }) });

  // true：唯一可以說未配置的情況
  const unavailable = trackingEmptyMessage(finalWith(true), "無擊球落點圖");
  assert.match(unavailable, /未配置/);
  assert.match(unavailable, /無擊球落點圖/);

  // false：場地有設備，只是尚未發布——不得說未配置
  const expected = trackingEmptyMessage(finalWith(false), "無主審判決分布");
  assert.doesNotMatch(expected, /未配置|未設置/);
  assert.match(expected, /尚未發布/);
  assert.match(expected, /無主審判決分布/);

  // null（舊 snapshot 或無 snapshot）：不得推測原因
  for (const s of [finalWith(null), null]) {
    const unknown = trackingEmptyMessage(s, "無擊球落點圖");
    assert.doesNotMatch(unknown, /未配置|未設置|尚未發布/);
    assert.match(unknown, /無逐球追蹤資料/);
  }
});

// #210 退回：完賽＋DB 無逐球＋carried 賽中快照時，分析／主審頁籤不得把「DB 未入庫」說成官方尚未發布。
test("carried 完賽快照的空狀態只陳述未入庫，不斷言官方發布狀態", () => {
  const carried = JSON.parse(readFileSync(
    new URL("./__fixtures__/live_snapshot_2026-A-227_final_carryover.json", import.meta.url), "utf8",
  )) as LiveSnapshot;
  assert.equal(carried.phase, "final");
  assert.equal(carried.skip_trackman, false);
  assert.ok(carried.tracking_carryover);
  for (const what of ["無擊球落點圖", "無主審判決分布"]) {
    const msg = trackingEmptyMessage(carried, what);
    assert.equal(msg, `本場正式逐球追蹤尚未入庫，${what}。`);
    assert.doesNotMatch(msg, /發布/);
  }
});

test("賽中三態：skip_trackman=true 仍講未配置，其餘走整理中文案", () => {
  assert.match(trackingEmptyMessage(snapshot({ skip_trackman: true }), "X"), /未配置/);
  assert.match(trackingEmptyMessage(snapshot({ skip_trackman: false }), "X"), /賽中逐球追蹤尚在整理/);
  assert.match(trackingEmptyMessage(snapshot(), "X"), /賽中逐球追蹤尚在整理/);
});

test("spray chart 與 umpire tab 的完賽空狀態都改走 trackingEmptyMessage", () => {
  const boxTabs = readFileSync(new URL("../app/games/[sno]/box-tabs.tsx", import.meta.url), "utf8");
  assert.match(boxTabs, /trackingEmptyMessage\(data\.live_snapshot \?\? null, "無擊球落點圖"\)/);
  assert.match(boxTabs, /trackingEmptyMessage\(data\.live_snapshot \?\? null, "無主審判決分布"\)/);
  const board = readFileSync(new URL("../components/game-board.tsx", import.meta.url), "utf8");
  assert.match(board, /trackingEmptyMessage\(data\.live_snapshot \?\? null/);
  // 三個檔案都不得再出現硬編的設備結論
  for (const src of [boxTabs, board]) {
    assert.doesNotMatch(src, /未設置 TrackMan|未設置 TrackMan 的球場/);
  }
});

// ── #210：完賽後 DB 尚無逐球時，改顯示賽中擷取的逐球 ──
// fixture 是 worker 對 A-227 真實轉換（最後 START → 第一份 FINISHED）的實際產出：
// 273 顆沿用逐球、291 列（含與最後一球同事件鍵的「比賽結束」）。
const carriedFinal = (): LiveSnapshot => ({
  ...(JSON.parse(readFileSync(
    new URL("./__fixtures__/live_snapshot_2026-A-227_final_carryover.json", import.meta.url), "utf8",
  )) as LiveSnapshot),
  freshness: "final", source_status: "ok", poll_after_seconds: null, stale_after_seconds: null,
});
const dbTracking = [{ main_event_no: "0110001000", pitch_cnt: 1, pitch_type_pred: "四縫" }];

test("四態①：完賽＋DB 無逐球＋快照有賽中擷取 → 顯示擷取逐球並揭露 N／M 與缺球打席 x／y", () => {
  const snap = carriedFinal();
  const applied = applyLiveSnapshot(response(snap));
  assert.equal(applied.tracking.length, 273);
  // has_tracking 維持 DB 值：分析頁籤的落點圖與主審判決分布不得吃到賽中擷取。
  assert.equal(applied.has_tracking, false);
  const capture = applied.live_capture;
  assert.ok(capture, "必須帶出覆蓋揭露");
  assert.equal(capture.captured, 273);
  // 290 列中投球事件 274（牽制／暫停／換人不算），同鍵「比賽結束」列不得重算成第 275 球。
  assert.equal(capture.pitches, 274);
  assert.equal(capture.incomplete_pas, 1);
  assert.ok(capture.pas > 1 && capture.pas < capture.pitches);
  // 唯一缺球的是 3 局上「擊出左外野平飛球」那一球：整個打席的事件都標缺 1 球。
  assert.equal(capture.missing_by_event["0310012000"], 1);
  assert.equal(Object.values(capture.missing_by_event).every((n) => n === 1), true);
  assert.equal(capture.captured_at, snap.tracking_carryover?.from_fetched_at);
  assert.deepEqual(liveCaptureCoverage(snap), capture);
});

test("四態②：完賽＋DB 有任何逐球 → 維持 DB 優先，不顯示賽中擷取", () => {
  const applied = applyLiveSnapshot({ ...response(carriedFinal()), has_tracking: true, tracking: dbTracking });
  assert.deepEqual(applied.tracking, dbTracking);
  assert.equal(applied.has_tracking, true);
  assert.equal(applied.live_capture, null);
});

test("四態③：賽中 → 照舊使用快照逐球，不出現完賽擷取揭露", () => {
  const before = applyLiveSnapshot(response(realLiveSnapshot()));
  assert.equal(before.has_tracking, true);
  assert.ok(before.tracking.length > 0);
  assert.equal(before.live_capture, null);
  // 賽中即使 DB 已有資料也不改來源（既有行為）。
  const withDb = applyLiveSnapshot({ ...response(realLiveSnapshot()), has_tracking: true, tracking: dbTracking });
  assert.deepEqual(withDb.tracking, before.tracking);
});

test("四態④：完賽＋無可用來源 → 維持既有空狀態，不補造逐球", () => {
  const noSource = realSnapshot({ phase: "final", skip_trackman: false });
  const applied = applyLiveSnapshot(response(noSource));
  assert.deepEqual(applied.tracking, []);
  assert.equal(applied.has_tracking, false);
  assert.equal(applied.live_capture, null);
  assert.equal(
    trackingEmptyMessage(noSource, "暫不呈現好球帶、球種與球速"),
    "本場逐球追蹤資料尚未發布，暫不呈現好球帶、球種與球速。",
  );
  // 快照有逐球但不是沿用來的（官方 final 自帶）→ 不在本卡射程，維持只用 DB。
  const officialFinal = { ...carriedFinal(), tracking_carryover: undefined };
  assert.deepEqual(applyLiveSnapshot(response(officialFinal)).tracking, []);
});

// ───────── #237：2026 起季後 E／C 的完賽只認官方 final／證據 ─────────
// E1 列抄自官方 2026-10-09 17:52 台北擷取：PresentStatus=1、GameResult=''、HomeScore=3、VisitingScore=0。
const E1 = { kind_code: "E", year: 2026, game_sno: 1, home_score: 3, away_score: 0 };

test("#237 管轄範圍：只有 2026 起的 E／C", () => {
  assert.equal(requiresOfficialCompletion("E", 2026), true);
  assert.equal(requiresOfficialCompletion("C", "2027"), true);
  for (const [k, y] of [["E", 2025], ["C", 2025], ["A", 2026], ["D", 2026], ["F", 2026], ["E", undefined], [undefined, 2026]]) {
    assert.equal(requiresOfficialCompletion(k, y), false, `${k}/${y}`);
  }
});

test("#237 snapshot=null 時 E／C 賽中部分比分 3:0 不得顯示賽後；官方 completed 才可", () => {
  // 反例本身：舊判準（未傳第三參數）會把 3:0 判成可顯示賽後。
  assert.equal(canShowPostgameConclusions(null, 3), true);
  assert.equal(canShowPostgameConclusions(null, 3, officialCompletionOf({ ...E1, completed: false })), false);
  assert.equal(canShowPostgameConclusions(null, 3, officialCompletionOf(E1)), false, "舊 API 沒有 completed＝未完賽");
  assert.equal(canShowPostgameConclusions(null, 3, officialCompletionOf({ ...E1, completed: true })), true);
  // 0:0 的官方 final 也算完賽（比分不作依據，雙向皆然）。先綁變數：API 列本來就帶比分欄，
  // 直接寫物件字面量會被 tsc 的超額屬性檢查擋下（npm test 只剝型別，抓不到）。
  const e1ScorelessFinal = { ...E1, home_score: 0, completed: true };
  assert.equal(canShowPostgameConclusions(null, 0, officialCompletionOf(e1ScorelessFinal)), true);
  // 有 snapshot 時仍以 snapshot phase 為準（既有語意）。
  assert.equal(canShowPostgameConclusions(snapshot({ phase: "live" }), 3, true), false);
  assert.equal(canShowPostgameConclusions(snapshot({ phase: "final" }), 3, false), true);
});

test("#237 A／D／歷史 E 不受影響：officialCompletionOf 回 undefined，沿用比分判斷", () => {
  for (const g of [{ ...E1, kind_code: "A" }, { ...E1, kind_code: "D" }, { ...E1, year: 2025 }, { ...E1, kind_code: "C", year: 2025 }]) {
    assert.equal(officialCompletionOf({ ...g, completed: false }), undefined);
    assert.equal(canShowPostgameConclusions(null, 3, officialCompletionOf({ ...g, completed: false })), true);
    assert.equal(hasFinalResult({ ...g, completed: false }), true, `${g.kind_code}/${g.year} 比分照舊顯示`);
  }
  assert.equal(hasFinalResult({ kind_code: "A", year: 2026, home_score: 0, away_score: 0, completed: true }), false);
});

test("#90 2026 年以前的一軍例行賽：後端 completed=true 的 0:0 算完賽，false 或缺欄仍看比分", () => {
  // 欄位抄自 2016/A/161（10-04 Lamigo @ 義大，官網 12 局 0:0 和局）。
  const tie = { kind_code: "A", year: 2016, game_sno: 161, home_score: 0, away_score: 0 };
  assert.equal(hasFinalResult({ ...tie, completed: true }), true);
  assert.equal(canShowPostgameConclusions(null, 0, officialCompletionOf({ ...tie, completed: true })), true);
  for (const g of [{ ...tie, completed: false }, tie]) {
    assert.equal(hasFinalResult(g), false);
    assert.equal(canShowPostgameConclusions(null, 0, officialCompletionOf(g)), false);
  }
  // 只限一軍例行賽 A：二軍 D 與季後 E／C 等賽別維持原行為（沒有結論、照舊看比分）。
  for (const kind_code of ["D", "E", "C", "F", undefined]) {
    const g = { ...tie, kind_code, completed: true };
    assert.equal(officialCompletionOf(g), undefined, kind_code);
    assert.equal(hasFinalResult(g), false, kind_code);
    assert.equal(canShowPostgameConclusions(null, 0, officialCompletionOf(g)), false, kind_code);
  }
});

test("#237 hasFinalResult：E／C 2026 只讀 completed", () => {
  assert.equal(hasFinalResult({ ...E1, completed: false }), false);
  assert.equal(hasFinalResult(E1), false);
  assert.equal(hasFinalResult({ ...E1, completed: true }), true);
});

// E1 snapshot 的 starts_at／venue 取自官方 2026-10-09 18:20:52 stats E schedule／game 擷取
// （PreExeDate "2026-10-09T17:05:00"、Field.Abbe 洲際）；比分 0:3、上五局為同次觀測值。
const e1LiveSnapshot = (overrides: Partial<LiveSnapshot> = {}) => snapshot({
  game_id: "2026-E-1", game_sno: 1, kind_code: "E", phase: "live", raw_status: "START",
  inning: 5, half: 1, starts_at: "2026-10-09T17:05:00", venue: "洲際", ...overrides,
});

test("#237 game:null＋E snapshot：日期與球場取 snapshot 官方值，不補 completed", () => {
  const out = applyLiveSnapshot({ ...response(e1LiveSnapshot()), game: null });
  assert.equal(out.game?.game_date, "2026-10-09");
  assert.equal(out.game?.venue, "洲際");
  assert.equal(out.game?.kind_code, "E");
  assert.equal(out.game?.year, 2026);
  assert.equal("completed" in (out.game ?? {}), false, "⛔ 不得從 snapshot 合成 completed");
  // 頁面完賽判定：無 completed＝未完賽；snapshot live 時也不可顯示賽後。
  assert.equal(officialCompletionOf(out.game ?? {}), false);
  assert.equal(canShowPostgameConclusions(out.live_snapshot, 3, officialCompletionOf(out.game ?? {})), false);
});

test("#237 DB 有日期／球場時一律優先；DB 欄空才退回 snapshot", () => {
  const withDb = { ...response(e1LiveSnapshot()), game: { game_date: "2026-10-10", venue: "亞太主" } };
  const out = applyLiveSnapshot(withDb);
  assert.equal(out.game?.game_date, "2026-10-10");
  assert.equal(out.game?.venue, "亞太主");
  const blankDb = { ...response(e1LiveSnapshot()), game: { game_date: null, venue: "" } };
  const filled = applyLiveSnapshot(blankDb);
  assert.equal(filled.game?.game_date, "2026-10-09");
  assert.equal(filled.game?.venue, "洲際");
});

test("#237 snapshot 沒有 starts_at／venue（舊 snapshot）或格式不符時維持 null，不猜", () => {
  // 帶時區的值不是官方現行形狀，前 10 字未必是台北日期 → 不猜。
  for (const starts of [undefined, null, "", "10/09 17:05", "2026-10-09T23:05:00Z", "2026-10-10T01:05:00+08:00"]) {
    const out = applyLiveSnapshot({ ...response(e1LiveSnapshot({ starts_at: starts, venue: undefined })), game: null });
    assert.equal(out.game?.game_date, null, String(starts));
    assert.equal(out.game?.venue, null);
  }
});

test("#237 snapshot=null 時 applyLiveSnapshot 原樣回傳，不寫入日期／球場", () => {
  const original = response(null);
  assert.equal(applyLiveSnapshot(original), original);
});

// #268 R2／N05（#273 盤點轉入）：正式站 /api/v1/games/calendar 與 daily summary 的 2026 C1 列都是
// away_team_code=ACN011、home_team_code=AAA011、兩隊名為空字串；單場頁 H1 因此只剩「對」。舊碼在沒有
// snapshot 時原樣回傳 payload（隊名仍空），有 snapshot 時抄 snapshot 的隊名（空也照抄），所以下面前兩段在
// 舊碼下失敗。下列 payload 為依上述形狀合成，不是官方原文。
test("#268 單場頁取數入口：官方空白隊名以現役隊碼補成顯示名；有名稱、不認得或歷史隊碼不動", () => {
  const blankC1 = { ...response(null), game: {
    year: 2026, kind_code: "C", game_sno: 1, game_date: "2026-10-17", venue: "大巨蛋",
    away_team_code: "ACN011", away_team_name: "", home_team_code: "AAA011", home_team_name: "  ",
    away_score: 0, home_score: 0, completed: false,
  } };
  const out = applyLiveSnapshot(blankC1);
  assert.equal(out.game?.away_team_name, "中信兄弟");
  assert.equal(out.game?.home_team_name, "味全龍");
  assert.equal(out.game?.away_team_code, "ACN011", "隊碼不改");
  assert.equal(blankC1.game.away_team_name, "", "不改呼叫端物件");

  // 有 snapshot 但 snapshot 的隊名也是空的（同一種官方空白）：疊完仍補。
  const snapBlank = snapshot({
    game_id: "2026-C-1", game_sno: 1, kind_code: "C", phase: "scheduled", event_count: 0, livelog: [],
    away: { ...snapshot().away, team: { code: "ACN011", name: "" } },
    home: { ...snapshot().home, team: { code: "AAA011", name: "" } },
  });
  const overlaid = applyLiveSnapshot({ ...blankC1, live_snapshot: snapBlank });
  assert.equal(overlaid.game?.away_team_name, "中信兄弟");
  assert.equal(overlaid.game?.home_team_name, "味全龍");

  // 不猜：不認得的隊碼、歷史隊碼（兄弟象≠中信兄弟）維持空白；已有名稱的一側原樣。
  const odd = applyLiveSnapshot({ ...response(null), game: {
    away_team_code: "ZZZ999", away_team_name: "", home_team_code: "ACC011", home_team_name: "",
  } });
  assert.equal(odd.game?.away_team_name, "");
  assert.equal(odd.game?.home_team_name, "");
  const named = { ...response(null), game: {
    away_team_code: "ACN011", away_team_name: "官方原名", home_team_code: "AAA011", home_team_name: "",
  } };
  const kept = applyLiveSnapshot(named);
  assert.equal(kept.game?.away_team_name, "官方原名");
  assert.equal(kept.game?.home_team_name, "味全龍");
  // 沒有可補的空白時原樣回傳同一個物件（既有 snapshot=null 向後相容）。
  const full = { ...response(null), game: { away_team_code: "ACN011", away_team_name: "中信兄弟",
    home_team_code: "AAA011", home_team_name: "味全龍" } };
  assert.equal(applyLiveSnapshot(full), full);
});

// ───── #394 打擊率：A 賽別以 API 為準，快照 Avg 不是任一種語意 ─────
/** 公開 API 真實擷取（2026 C-2 final）；hitters 形狀與 A 賽別同為官方 stats 原始列。 */
const realFinal = (): LiveApiResponse => JSON.parse(readFileSync(
  new URL("./__fixtures__/highlights-parity_2026-C2.json", import.meta.url), "utf8")).live;

test("#394 A 賽別完賽：API 的截至該場打擊率不被快照 Avg 覆蓋", () => {
  const raw = realFinal();
  const snap = raw.live_snapshot as LiveSnapshot;
  const id = String(snap.away.hitters[0].HitterAcnt);
  const out = applyLiveSnapshot({
    ...raw, batter_avg: { [id]: 0.321 }, live_snapshot: { ...snap, kind_code: "A" },
  });
  assert.deepEqual(out.batter_avg, { [id]: 0.321 });
  assert.ok(out.batting.some((row) => row.hitter_acnt === id), "box 仍由快照供，只有打擊率改由 API");
});

test("#394 A 賽別 API 沒給的打者維持空值，不退回快照 Avg", () => {
  const raw = realFinal();
  const snap = raw.live_snapshot as LiveSnapshot;
  const out = applyLiveSnapshot({ ...raw, batter_avg: {}, live_snapshot: { ...snap, kind_code: "A" } });
  assert.deepEqual(out.batter_avg, {});
});

test("#394 非 A 賽別維持現行：快照 Avg 仍疊在 API 值上", () => {
  const raw = realFinal();
  const snap = raw.live_snapshot as LiveSnapshot;
  const hitter = snap.away.hitters[0];
  const id = String(hitter.HitterAcnt);
  assert.equal(snap.kind_code, "C");
  const out = applyLiveSnapshot({ ...raw, batter_avg: { [id]: 0.321 } });
  assert.equal(out.batter_avg[id], Number(hitter.Avg));
});
