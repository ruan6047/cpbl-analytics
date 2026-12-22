import assert from "node:assert/strict";
import test from "node:test";
import type { ReactElement } from "react";
import { renderToStaticMarkup as render } from "react-dom/server";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
const router={back(){},forward(){},push(){},replace(){},refresh(){},hmrRefresh(){},prefetch(){},bfcacheId:"test"};
const renderToStaticMarkup=(node:ReactElement)=>render(<AppRouterContext.Provider value={router}>{node}</AppRouterContext.Provider>);

import { dots } from "../../test/markup.ts";
import { PostseasonOverview } from "./postseason-overview.tsx";
import { POSTSEASON_2026, type TeamSlot } from "@/lib/postseason-announcement.ts";
import { buildPostseasonJourney, type JourneyRow, type SeriesGame, type SummarySeries } from "@/lib/postseason-journey.ts";

// #237 當季季後總覽：挑戰賽與台灣大賽分開兩個分頁（需求方 2026-10-08），每頁只有一套進度與賽程，
// 同一資訊只出現在一個位置。判準落在讀者看得到的字、次數與連結上。

const LION = "ADD011";
const BRO = "ACN011";
const NAMES: Record<string, string> = { ADD011: "統一7-ELEVEn獅", ACN011: "中信兄弟", AAA011: "味全龍" };
const nameOf = (c: string | null) => (c ? NAMES[c] ?? c : "");
const seedOf = (c: string | null) => (c === BRO ? "下半季冠軍" : c === LION ? "外卡・全年 #2" : c ? "上半季冠軍" : "");

function text(node: ReactElement): string {
  return renderToStaticMarkup(node)
    .replace(/<[^>]*>/g, " ")
    .replace(/&#x27;/g, "'").replace(/&quot;/g, '"')
    .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
    .replace(/\s+/g, " ")
    .trim();
}
const count = (t: string, s: string) => t.split(s).length - 1;

function eGame(n: number, winner: string): SeriesGame {
  const s = POSTSEASON_2026.slots.find((x) => x.key === `E${n}`)!;
  const codeOf = (t: TeamSlot | null) => (t && "code" in t ? t.code : "");
  const away = codeOf(s.away);
  const home = codeOf(s.home);
  return {
    game_no: n, game_sno: n, date: s.date, away_code: away, home_code: home,
    away_score: winner === away ? 4 : 1, home_score: winner === home ? 4 : 1,
  };
}

function build(winners: string[], nowIso: string, rows: JourneyRow[] | null = null) {
  const summary: SummarySeries[] = winners.length
    ? [{ kind_code: "E", team1_code: LION, team2_code: BRO, games: winners.map((w, i) => eGame(i + 1, w)) }]
    : [];
  return buildPostseasonJourney({
    announcement: POSTSEASON_2026, summary, rows, nowMs: Date.parse(nowIso), dataAsOf: "2026-10-04",
  });
}
const view = (j: ReturnType<typeof build>, active?: string) =>
  <PostseasonOverview journey={j} nameOf={nameOf} seedOf={seedOf} active={active} />;

test("開打前預設挑戰賽分頁：進度（規則勝另註）、晉級關係、只列挑戰賽四場；不稱形勢預測、沒有假連結", () => {
  const j = build([], "2026-10-08T12:00:00+08:00");
  const html = renderToStaticMarkup(view(j));
  const t = text(view(j));
  assert.doesNotMatch(t, /形勢預測/);
  assert.match(html, /aria-current="page"[^>]*href="\/standings\?seg=3&amp;ps=E"|href="\/standings\?seg=3&amp;ps=E"[^>]*aria-current="page"/);
  assert.match(t, /季後挑戰賽 5 戰 3 勝 中信兄弟/);
  assert.equal(count(t, "晉級台灣大賽"), 1, "門檻與去向只在晉級關係句說一次");
  assert.match(t, /中信兄弟 下半季冠軍 實際勝 0＋規則勝 1 ，合計 1 還差 2 勝/);
  assert.match(t, /統一獅 外卡・全年 #2 0 還差 3 勝/);
  // text() 以 \s+ 正規化空白（含全形空白 U+3000），圖例間的全形空白在此讀成一般空白。
  assert.match(t, /● 實際勝場 ■ 規則勝：兄弟依規則先得 1 勝，不是實際比賽/);
  assert.match(t, /先拿 3 勝晉級台灣大賽，10\/17（六） 起對味全。 看台灣大賽 →/);
  assert.match(t, /G1 10\/09（五） 17:05 下一場 統一獅（客） 對 中信兄弟（主） ・洲際/);
  assert.match(t, /G3 10\/11（日） 17:05 如有必要/);
  assert.doesNotMatch(t, /10\/23|大巨蛋/, "台灣大賽賽程不出現在挑戰賽分頁");
  assert.doesNotMatch(html, /href="\/games\/\d/);
  assert.match(html, /href="\/games\?month=2026-10"/);
});

test("台灣大賽分頁：G5–G7 為挑戰賽勝隊（客）對味全龍（主）、大巨蛋、如有必要；G3／G4 球場分支只寫一次；補賽日排入賽程", () => {
  const j = build([], "2026-10-08T12:00:00+08:00");
  const html = renderToStaticMarkup(view(j, "C"));
  const t = text(view(j, "C"));
  assert.match(t, /台灣大賽 7 戰 4 勝 味全龍/);
  assert.match(t, /味全龍 上半季冠軍・直接晉級 0 還差 4 勝/);
  assert.match(t, /挑戰賽勝隊 挑戰賽分出勝負後確定 0 待定/);
  assert.match(t, /味全直接晉級，對手由季後挑戰賽決定；先拿 4 勝奪得總冠軍。 看季後挑戰賽 →/);
  for (const [g, day] of [["G5", "10/23（五） 18:35"], ["G6", "10/24（六） 17:05"], ["G7", "10/25（日） 17:05"]]) {
    assert.match(t, new RegExp(`${g} ${day} 如有必要 挑戰賽勝隊（客） 對 味全龍（主） ・大巨蛋`));
  }
  assert.match(t, /G3 10\/20（二） 18:35 味全龍（客） 對 挑戰賽勝隊（主） ・球場待定/);
  assert.equal(count(t, "兄弟晉級→大巨蛋／統一晉級→亞太主"), 1, "G3／G4 球場分支只在清單下方說一次");
  assert.match(t, /G3、G4 球場 ：依挑戰賽勝隊而定：兄弟晉級→大巨蛋／統一晉級→亞太主/);
  assert.match(t, /G2 10\/18（日） 17:05 .*10\/19（一） 移動補賽日（遇延賽才用） G3 10\/20/);
  assert.doesNotMatch(t, /本站未取得|統一獅（客）/, "不出現挑戰賽場次列");
  assert.doesNotMatch(html, /href="\/games\/\d/, "沒有官方台灣大賽場號，不建單場連結");
});

test("去重：每個分頁只有一處資訊截至、一處「如有必要」定義、一個下一場標記；沒有另一系列的清單", () => {
  const j = build([], "2026-10-08T12:00:00+08:00");
  const e = text(view(j, "E"));
  const c = text(view(j, "C"));
  for (const t of [e, c]) {
    assert.equal(count(t, "賽果紀錄至"), 1);
    assert.equal(count(t, "＝系列尚未分出勝負才進行"), 1);
    assert.equal(count(t, "官方公告的安排"), 1, "只在標題旁的圖標說一次，場次列不逐列掛徽章");
  }
  assert.equal(count(e, "下一場"), 1);
  assert.equal(count(c, "下一場"), 0, "下一場在挑戰賽，台灣大賽分頁不重複");
  assert.equal(count(e, "如有必要"), 3);
  assert.equal(count(c, "如有必要"), 4);
});

test("必要回歸：獅贏 E1–E2 → 統一 2、兄弟 1，兩隊都還沒晉級；完賽列連回原場", () => {
  const j = build([LION, LION], "2026-10-10T23:00:00+08:00");
  const html = renderToStaticMarkup(view(j));
  const t = text(view(j));
  assert.match(t, /中信兄弟 下半季冠軍 實際勝 0＋規則勝 1 ，合計 1 還差 2 勝/);
  assert.match(t, /統一獅 外卡・全年 #2 2 還差 1 勝/);
  assert.equal(count(t, "實際勝 "), 1, "只有帶規則勝的兄弟分列；獅的合計就是實際勝場，不重複列");
  assert.doesNotMatch(t, /統一晉級|兄弟晉級|統一獅 外卡・全年 #2 2 晉級/);
  assert.match(t, /G1 10\/09（五） 17:05 終場 統一獅（客） 4：1 中信兄弟（主）/);
  assert.match(html, /href="\/games\/1\?kind=E&amp;year=2026"/);
  assert.match(html, /href="\/games\/2\?kind=E&amp;year=2026"/);
  assert.match(t, /G3 10\/11（日） 17:05 下一場 如有必要/);
});

test("挑戰賽分出勝負：預設改到台灣大賽分頁、對手與 G3／G4 球場填入；挑戰賽分頁標晉級與不需進行", () => {
  const j = build([BRO, BRO], "2026-10-10T23:00:00+08:00");
  const c = text(view(j));
  assert.match(c, /中信兄弟 季後挑戰賽勝隊 0 還差 4 勝/);
  assert.match(c, /味全直接晉級，對手為兄弟；先拿 4 勝奪得總冠軍。/);
  assert.match(c, /G3 10\/20（二） 18:35 味全龍（客） 對 中信兄弟（主） ・大巨蛋/);
  assert.doesNotMatch(c, /球場待定|G3、G4 球場/);
  assert.match(c, /G1 10\/17（六） 17:05 下一場/);
  const e = text(view(j, "E"));
  // R1 F1 回歸：兄弟實際贏 2 場，要直接讀到「實際勝 2」，不必由合計 3 減規則勝 1。
  assert.match(e, /中信兄弟 下半季冠軍 實際勝 2＋規則勝 1 ，合計 3 晉級/);
  assert.doesNotMatch(c, /實際勝 /, "台灣大賽沒有規則勝，不分列");
  assert.match(e, /兄弟晉級台灣大賽，10\/17（六） 起對味全。/);
  assert.match(e, /G3 10\/11（日） 17:05 依條件不需進行/);
});

test("已過開賽時間仍無賽果：該列標賽果待更新與截至；有資料庫列時可點進單場", () => {
  const row: JourneyRow = {
    year: 2026, kind_code: "E", game_sno: 1, game_date: "2026-10-09", venue: "洲際",
    away_team_code: LION, home_team_code: BRO, away_score: 0, home_score: 0,
  };
  const j = build([], "2026-10-09T20:00:00+08:00", [row]);
  const html = renderToStaticMarkup(view(j));
  const t = text(view(j));
  assert.match(html, /href="\/games\/1\?kind=E&amp;year=2026"/);
  assert.match(t, /G1 10\/09（五） 17:05 賽果待更新 .*已過預定時間・尚無賽果/);
  assert.match(t, /G2 10\/10（六） 17:05 下一場/);
});

// 登錄名單（需求方 2026-10-09 自 #238 轉入）：挑戰賽與台灣大賽各自一版；官方未核實前只放標「二手報導」的外部連結，
// 不轉成名單資料。判準落在讀者看得到的那一行與連結屬性。
const UDN = "https://udn.com/news/story/7001/9803100";
const rosterLine = (html: string) => {
  const m = html.match(/<p data-roster-lead[^>]*>([\s\S]*?)<\/p>/);
  assert.ok(m, "賽程卡下方有登錄名單一行");
  return { html: m[0], text: text(<div dangerouslySetInnerHTML={{ __html: m[1] }} />) };
};

test("登錄名單來源版本：挑戰賽一筆 UDN 二手報導（10/08）、台灣大賽沒有；不帶球員欄位", () => {
  assert.deepEqual(POSTSEASON_2026.series.E.rosterLeads, [
    { url: UDN, label: "UDN", publishedOn: "2026-10-08", kind: "二手報導" },
  ]);
  assert.deepEqual(POSTSEASON_2026.series.C.rosterLeads, []);
});

test("挑戰賽分頁：登錄名單一行＝二手報導・UDN・日期，新分頁且 noopener noreferrer、點擊區 44px；不是先發名單的提醒在標題旁圖標", () => {
  const j = build([], "2026-10-09T12:00:00+08:00");
  const html = renderToStaticMarkup(view(j, "E"));
  const line = rosterLine(html);
  assert.equal(line.text, "登錄名單 ： 二手報導・UDN 10/08 （另開新分頁） 。");
  assert.deepEqual(dots(html).map((d) => d.text),
    ["還沒有比分的場次是官方公告的安排，本站還沒有正式紀錄。 登錄名單不是先發名單，球員不一定出賽。"]);
  assert.deepEqual(dots(renderToStaticMarkup(view(j, "C"))).map((d) => d.text), ["還沒有比分的場次是官方公告的安排，本站還沒有正式紀錄。"], "台灣大賽還沒有名單來源，不提登錄名單");
  assert.equal(count(html, `href="${UDN}"`), 1, "整個總覽只有這一個名單連結");
  assert.match(line.html, new RegExp(`<a href="${UDN}" target="_blank" rel="noopener noreferrer" class="[^"]*min-h-11`));
  assert.doesNotMatch(line.text, /官方|\d+\s*人|投手|捕手|內野|外野/, "不宣稱官方、不呈現人數或守位");
  // 名單行在賽程卡之後、清單說明之前（同一套資訊只出現一處）。
  assert.ok(html.indexOf("data-roster-lead") > html.indexOf("季後挑戰賽賽程"));
  assert.ok(html.indexOf("data-roster-lead") < html.indexOf("＝系列尚未分出勝負才進行"));
});

test("台灣大賽分頁：登錄名單寫本站尚未取得，不沿用挑戰賽的 UDN 連結；挑戰賽分出勝負後仍同", () => {
  for (const j of [build([], "2026-10-09T12:00:00+08:00"), build([BRO, BRO], "2026-10-10T23:00:00+08:00")]) {
    const html = renderToStaticMarkup(view(j, "C"));
    assert.equal(rosterLine(html).text, "登錄名單 ：本站尚未取得台灣大賽登錄名單。");
    assert.doesNotMatch(html, /udn\.com/);
    assert.doesNotMatch(html, /二手報導|官方未公布/);
  }
});


test("專頁首頁可達最新完賽報告，保留單場 kind/year 並標清所屬系列", () => {
  const journey = build([LION, LION], "2026-10-11T12:00:00+08:00");
  for (const active of ["E", "C"]) {
    const html = renderToStaticMarkup(view(journey, active));
    assert.match(html, /href="\/playoffs\?year=2026&amp;series=E&amp;game=2#watch"/);
    assert.doesNotMatch(html, /href="\/games\/[13]\/report/);
    assert.match(html, /本場詳情/);
    assert.match(html, /季後挑戰賽.*G2/);
  }
  assert.match(renderToStaticMarkup(view(journey, "E")), /href="\/games\/2\?kind=E&amp;year=2026"/);
  assert.doesNotMatch(renderToStaticMarkup(view(build([], "2026-10-08T12:00:00+08:00"), "E")), /\/report\?/);
});

test("下一場有既存正式列：入口改為下一場詳情連 Y 獨立頁；公告場無正式列維持本場詳情、不造 ID", () => {
  const rows: JourneyRow[] = [
    { year: 2026, kind_code: "E", game_sno: 1, game_date: "2026-10-09", venue: "洲際",
      away_team_code: LION, home_team_code: BRO, away_score: 4, home_score: 1 },
    { year: 2026, kind_code: "E", game_sno: 2, game_date: "2026-10-10", venue: "洲際",
      away_team_code: BRO, home_team_code: LION, away_score: 0, home_score: 0 },
  ];
  const j = build([LION], "2026-10-09T23:00:00+08:00", rows);
  assert.equal(j.next?.row?.game_sno, 2, "合成前提：E2 有正式列且為下一場");
  for (const active of ["E", "C"]) {
    const html = renderToStaticMarkup(view(j, active));
    assert.match(html, /href="\/playoffs\?year=2026&amp;series=E&amp;game=2#watch"/);
    assert.match(html, /下一場詳情 →/);
    assert.match(html, /季後挑戰賽 · G2 開賽前背景/);
    assert.doesNotMatch(html, /本場詳情|\/report\?/);
  }
  const announced = build([LION], "2026-10-09T23:00:00+08:00");
  assert.equal(announced.next?.row ?? null, null);
  const html = renderToStaticMarkup(view(announced, "E"));
  assert.match(html, /href="\/playoffs\?year=2026&amp;series=E&amp;game=1#watch"/);
  assert.match(html, /本場詳情/);
  assert.doesNotMatch(html, /\/preview\?|下一場詳情/);
});
