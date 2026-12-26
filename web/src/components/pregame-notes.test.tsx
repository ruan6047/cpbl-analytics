import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { cloneElement, isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { dots } from "../../test/markup.ts";
import { MainTabs } from "./hierarchical-tabs.tsx";
import { PregameNotes, TeamNotes } from "./pregame-notes.tsx";
import { matchupEmptyText, NOTES_COPY, savedProbabilityCard, type BullpenItem, type MatchupItem, type NotesResults, type NotesVersion, type PregameNotesResponse } from "@/lib/pregame-notes.ts";

// 真實歷史場次（2026 第 243 場）以隔離庫演練產生的回應。
const real = JSON.parse(readFileSync(new URL("../lib/__fixtures__/pregame_notes_2026-A-243.json", import.meta.url), "utf8")) as PregameNotesResponse;
const current = real.current as NotesVersion;
const card = savedProbabilityCard(real, current)!;
const percent = card.status === "available" ? card.probabilityText : "樣本沒有勝率";
const CARD = <p>現役勝率卡</p>;
const render = (data: PregameNotesResponse | null | undefined, started: boolean) =>
  renderToStaticMarkup(<PregameNotes data={data} started={started}>{CARD}</PregameNotes>);
const order = (html: string, parts: string[]) => {
  const at = parts.map((p) => html.indexOf(p));
  assert.ok(at.every((i) => i >= 0), `缺少區塊：${parts.filter((_, i) => at[i] < 0).join("、")}`);
  assert.deepEqual([...at].sort((a, b) => a - b), at, "區塊順序不符");
};

test("未開賽：順序為戰績 → 近況 → 牛棚 → 對決 → 勝率 → 版本列，且不出現賽後結果", () => {
  const html = render(real, false);
  order(html, ["本季戰績", "觀戰重點", "打者近況", "牛棚近期使用負荷", "投打對決", percent, "第 2 版"]);
  assert.ok(!html.includes("data-result"));
  assert.ok(!html.includes("本場結果"));
});

test("同一版號在開打前後顯示同一個勝率，都是這一版存下的；有版本就不顯示現役勝率卡", () => {
  const one = { ...real, earlier: [], results: null };
  const [before, after] = [render(one, false), render(one, true)];
  assert.match(percent, /^\d+%$/);
  for (const html of [before, after]) {
    assert.ok(html.includes("第 2 版") && html.includes(percent));
    assert.ok(!html.includes("現役勝率卡"));
  }
  // 沒取得勝率的版本：開打前也照實寫，不拿現在的數字頂替。
  const none = { ...one, current: { ...current, payload: { ...current.payload, win_probability: null } } };
  for (const started of [false, true]) {
    const html = render(none, started);
    assert.ok(html.includes("發布時沒有取得賽前勝率") && !html.includes("現役勝率卡"));
  }
});

test("#498 保存版勝率卡（含先前版本）的提示說當時用的模型，不說目前", () => {
  assert.ok(real.earlier.length > 0);
  type Saved = NonNullable<NotesVersion["payload"]["win_probability"]>;
  const as = (v: NotesVersion, degradation: Saved["degradation"]): NotesVersion =>
    ({ ...v, payload: { ...v.payload, win_probability: { ...v.payload.win_probability!, degradation } } });
  for (const [degradation, reason] of [
    ["version_mismatch", "當時用的模型不是最新回測的那一版。"], ["version_unknown", "無法確認當時的模型是不是最新一版。"],
  ] as const) for (const started of [false, true]) {
    const data = { ...real, current: as(current, degradation), earlier: real.earlier.map((v) => as(v, degradation)) };
    const tips = dots(render(data, started)).filter((d) => d.label.startsWith("賽前勝率說明"));
    assert.deepEqual(tips.map((d) => d.text), Array(1 + real.earlier.length).fill(`${reason} 由模型估算，模型資料到 2025 季。`));
  }
});

test("看點還在載入時不先放現役勝率卡，免得同一處先後出現兩個數字", () => {
  assert.ok(!render(undefined, false).includes("現役勝率卡"));
});

test("開打後：保存的看點旁並列結果，版本列在最上方", () => {
  const html = render(real, true);
  order(html, ["第 2 版", "本季戰績", "3 打數 3 安打、1 全壘打、1 保送"]);
  assert.ok(html.includes("本場對戰"));
});

test("#510 投打對決標題旁寫對戰資料到哪一天，是發布當下存的值；舊版本沒有這個值就不寫", () => {
  const saved = (sources?: { matchups_through?: string | null }): PregameNotesResponse =>
    ({ ...real, earlier: [], current: { ...current, payload: { ...current.payload, sources } } });
  for (const started of [false, true]) {
    const html = render(saved({ matchups_through: "2027-04-12" }), started);
    assert.match(html, /投打對決<span[^>]*>對戰資料到 2027\/4\/12<\/span>/);
    for (const none of [undefined, {}, { matchups_through: null }]) assert.ok(!render(saved(none), started).includes("對戰資料到"));
  }
  const pending = render({ ...saved({ matchups_through: "2027-04-12" }), lineup: { status: "not_announced", source: null, player_ids: [] } }, false);
  assert.match(pending, /對戰資料到 2027\/4\/12<\/span><span[^>]*>打線未公布/);
});

test("比賽進行中還沒有結果時寫賽後更新，不寫未上場", () => {
  const html = render({ ...real, results: null }, true);
  assert.ok(html.includes("本場結果：賽後更新"));
  assert.ok(!html.includes("未上場") && !html.includes("沒有對戰"));
});

test("沒有保存看點：開打前準備中並保留勝率卡；開打後說明不補做", () => {
  const none = { ...real, current: null, earlier: [] };
  assert.ok(render(none, false).includes("賽前看點準備中"));
  assert.ok(render(none, false).includes("現役勝率卡"));
  assert.ok(render(none, true).includes("不會事後補做"));
  assert.ok(!render(none, true).includes("打者近況"));
});

test("讀取失敗或非適用賽別不擋掉勝率卡", () => {
  assert.ok(render(null, false).includes("現役勝率卡"));
  const html = render({ ...real, applicable: false, current: null }, false);
  assert.equal(html, renderToStaticMarkup(CARD));
});

test("超過三組時先列三組，其餘收在「再看 N 組」且一組不少", () => {
  const base = current.payload.matchups.find((m) => m.items.length)!;
  const items: MatchupItem[] = Array.from({ length: 5 }, (_, i) => ({ ...base.items[0], player_id: `T${i}`, name: `測試打者${i}` }));
  const payload = { ...current.payload, matchups: [{ ...base, items }] };
  const html = render({ ...real, current: { ...current, payload } }, false);
  assert.ok(html.includes("再看 2 組"));
  assert.equal(html.match(/data-tier=/g)?.length, 5 + real.earlier.flatMap((v) => v.payload.matchups).flatMap((m) => m.items).length);
  assert.ok(html.indexOf("測試打者2") < html.indexOf("再看 2 組") && html.indexOf("測試打者3") > html.indexOf("再看 2 組"));
});

test("先發名單只標正式先發；未公布時寫打線未公布", () => {
  assert.ok(render(real, false).includes("data-starter"));
  const html = render({ ...real, lineup: { status: "not_announced", source: null, player_ids: [] } }, false);
  assert.ok(html.includes("打線未公布") && !html.includes("data-starter"));
  assert.ok(!teamHtml("home").includes("打線未公布"), "公布後只標打者，不再掛狀態");
});

test("不完整的一天寫問號，不寫成 0", () => {
  const team = current.payload.teams[0];
  const pitcher = { ...team.bullpen[0], load: { ...team.bullpen[0].load,
    days: [{ date: "2026-08-04", offset: 1, pitches: 0, appearances: 0, complete: false }] } };
  const payload = { ...current.payload, teams: [{ ...team, bullpen: [pitcher] }] };
  const html = render({ ...real, earlier: [], current: { ...current, payload } }, false);
  assert.match(html, /data-day="1".*?>\?<\/span>/);
});

test("先發公布前就定稿的版本：開打後不寫「公布後顯示」", () => {
  const html = render({ ...real, current: real.earlier[0], earlier: [] }, true);
  assert.ok(html.includes("發布時官方先發還沒公布"));
  assert.ok(!html.includes("官方先發公布後顯示"));
});

// ── 兩隊頁籤（需求方裁定 issuecomment-7947272841）──
type Side = "away" | "home";
const noop = () => {};
const teamHtml = (side: Side, version: NotesVersion = current, closed = false) => renderToStaticMarkup(
  <TeamNotes version={version} lineup={real.lineup} results={null} closed={closed} side={side} onSide={noop} />);
const namesOf = (side: Side, version: NotesVersion = current) => {
  const team = version.payload.teams.find((t) => t.side === side)!;
  const duel = version.payload.matchups.find((m) => m.pitcher_team_code === team.team_code)!;
  return { form: team.form.items.map((i) => i.name), bullpen: team.bullpen.map((b) => b.name ?? b.player_id),
    duel: duel.items.map((i) => i.name), pitcher: duel.pitcher.text };
};

test("一次只看一隊：近況、牛棚、對決三區同時換到所選球隊，對決歸先發投手那一隊", () => {
  for (const [side, other] of [["away", "home"], ["home", "away"]] as const) {
    const html = teamHtml(side);
    const own = namesOf(side), off = namesOf(other);
    assert.ok(own.bullpen.length > 0 && off.bullpen.length > 0, "樣本兩隊都要有牛棚");
    for (const name of [...own.form, ...own.bullpen, ...own.duel, own.pitcher]) assert.ok(html.includes(`>${name}<`), `${side} 缺 ${name}`);
    const mine = new Set([...own.form, ...own.bullpen, ...own.duel, own.pitcher]);
    for (const name of [...off.form, ...off.bullpen, ...off.duel, off.pitcher]) {
      if (!mine.has(name)) assert.ok(!html.includes(`>${name}<`), `${side} 混入 ${name}`);
    }
    order(html, ["觀戰重點", "role=\"tablist\"", "打者近況", "牛棚近期使用負荷", "投打對決"]);
  }
});

test("預設客隊；戰績與勝率在頁籤外，兩隊同時顯示", () => {
  const html = render({ ...real, earlier: [] }, false);
  const tabs = [...html.matchAll(/role="tab" aria-selected="(true|false)"[^>]*>([^<]+)</g)].map((m) => [m[1], m[2]]);
  assert.equal(tabs.length, 2);
  assert.deepEqual(tabs.map((t) => t[0]), ["true", "false"]);
  assert.match(tabs[0][1], /（客隊）$/);
  assert.match(tabs[1][1], /（主隊）$/);
  const record = html.slice(0, html.indexOf("role=\"tablist\""));
  for (const t of current.payload.teams) assert.ok(record.includes(`${t.record!.w}-${t.record!.l}`));
  assert.ok(html.indexOf(percent) > html.indexOf("role=\"tabpanel\""));
});

test("頁籤語意：每個版本各有一個面板，選中的頁籤與面板互相對應、id 不重複", () => {
  const html = render(real, true);
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map((m) => m[1]);
  assert.equal(new Set(ids).size, ids.length);
  assert.equal(html.match(/role="tabpanel"/g)?.length, 1 + real.earlier.length);
  for (const [, id, by] of html.matchAll(/role="tabpanel" id="([^"]+)" aria-labelledby="([^"]+)"/g)) {
    assert.match(html, new RegExp(`role="tab" aria-selected="true" id="${by}" aria-controls="${id}" tabindex="0"`));
  }
});

test("點選與左右方向鍵都會換隊，頭尾循環；其他按鍵不動作", () => {
  const picked: Side[] = [];
  // 沒有 DOM 測試環境：在真正的 render 內取出元件樹，直接呼叫實際掛上的事件處理。
  const mount = (side: Side) => {
    let list: ReactElement<{ onKeyDown: (e: unknown) => void; children: ReactElement<{ onClick: () => void }>[] }> | undefined;
    function Tabs(props: Parameters<typeof MainTabs<Side>>[0]) { return (list = MainTabs(props) as typeof list)!; }
    const swap = (node: ReactNode): ReactNode => {
      if (Array.isArray(node)) return node.map(swap);
      if (!isValidElement<{ children?: ReactNode }>(node)) return node;
      if (node.type === MainTabs) return <Tabs key="tabs" {...(node.props as unknown as Parameters<typeof MainTabs<Side>>[0])} />;
      const kids = swap(node.props.children);
      return kids === undefined ? node : Array.isArray(kids) ? cloneElement(node, {}, ...kids) : cloneElement(node, {}, kids);
    };
    renderToStaticMarkup(<>{swap(TeamNotes({ version: current, lineup: real.lineup, results: null, closed: false, side, onSide: (s) => picked.push(s) }))}</>);
    return list!.props;
  };
  let prevented = 0;
  const key = (k: string) => ({ key: k, preventDefault: () => { prevented += 1; } });
  mount("away").onKeyDown(key("ArrowRight"));
  mount("home").onKeyDown(key("ArrowRight"));
  mount("away").onKeyDown(key("ArrowLeft"));
  mount("home").onKeyDown(key("ArrowLeft"));
  assert.deepEqual(picked, ["home", "away", "home", "away"]);
  mount("away").onKeyDown(key("Enter"));
  assert.equal(picked.length, 4);
  assert.equal(prevented, 4);
  mount("away").children[1].props.onClick();
  assert.equal(picked.at(-1), "home");
});

test("空狀態跟著球隊走：一隊沒有內容時寫明，另一隊照常顯示", () => {
  const teams = current.payload.teams.map((t) => t.side === "home" ? { ...t, bullpen: [], form: { ...t.form, items: [], early_season: true } } : t);
  const homeCode = teams.find((t) => t.side === "home")!.team_code;
  const matchups = current.payload.matchups.map((m) => m.pitcher_team_code === homeCode ? { ...m, items: [], reason: "starter_pending" as const } : m);
  const version = { ...current, payload: { ...current.payload, teams, matchups } };
  const home = teamHtml("home", version);
  for (const text of [NOTES_COPY.formEarly, NOTES_COPY.bullpenEmpty, matchupEmptyText("starter_pending", false)]) assert.ok(home.includes(text), text);
  assert.ok(!home.includes(NOTES_COPY.formEmpty), "開季打席不足只留一句");
  assert.ok(!home.includes("data-level") && !home.includes("data-tier"));
  const away = teamHtml("away", version);
  assert.ok(away.includes("data-level") && !away.includes(NOTES_COPY.bullpenEmpty));
  // 另一隊都空時頁籤仍在，讀者切得過去也切得回來。
  assert.equal(home.match(/role="tab" /g)?.length, 2);
});

test("球數長條兩隊用同一把尺，切換後才能互相比較", () => {
  const load = (n: number) => ({ ...current.payload.teams[0].bullpen[0].load, days: [{ date: "2026-08-04", offset: 1, pitches: n, appearances: 1, complete: true }] });
  const teams = current.payload.teams.map((t) => ({ ...t, bullpen: [{ ...t.bullpen[0], load: load(t.side === "home" ? 40 : 20) }] }));
  const version = { ...current, payload: { ...current.payload, teams } };
  assert.ok(teamHtml("away", version).includes("height:10px"));
  assert.ok(teamHtml("home", version).includes("height:20px"));
});

// ── 不放說明文字（需求方裁定 issuecomment-7948106165）──
test("觀戰重點只有標題、結論與狀態：逐字列出整個面板的文字，多一句說明就會失敗", () => {
  const strip = (html: string) => html.replace(/<[^>]+>/g, "|").split("|").map((t) => t.trim()).filter(Boolean);
  const team = current.payload.teams.find((t) => t.side === "away")!;
  const duel = current.payload.matchups.find((m) => m.pitcher_team_code === team.team_code)!;
  const one = { ...current, payload: { ...current.payload,
    teams: current.payload.teams.map((t) => t === team ? { ...t, form: { ...t.form, items: t.form.items.slice(0, 1) }, bullpen: t.bullpen.slice(0, 1) } : t),
    matchups: current.payload.matchups.map((m) => m === duel ? { ...m, items: m.items.slice(0, 1) } : m) } };
  assert.deepEqual(strip(teamHtml("away", one)), [
    "觀戰重點", "樂天（客隊）", "台鋼（主隊）",
    "打者近況", "林政華", "變好", "近 10 場 OPS", ".924", "本季", ".647",
    "牛棚近期使用負荷", "3 天前", "前天", "昨天", "邱緯綸", "高負荷", "·", "·", "47",
    "投打對決", "陳克羿", "（先發）", "對 台鋼",
    "陳文杰", "17 打席", "線索弱", "先發", "略偏打者", "對戰 wOBA", ".599", "平常", ".302",
  ]);
  const html = render({ ...real, earlier: [] }, false);
  for (const word of ["不代表", "不是預測", "怎麼判斷", "截至", "依最近", "只當", "一次看一隊", "不足以"]) assert.ok(!html.includes(word), word);
});

test("負荷燈號只是文字，不能點開；沒有連到方法頁", () => {
  for (const side of ["away", "home"] as const) {
    const html = teamHtml(side);
    assert.equal(html.match(/<button/g)?.length, 2, "只有兩個球隊頁籤是按鈕");
    assert.ok(!html.includes("/methodology") && !html.includes("aria-describedby"));
  }
});

test("救援、中繼為 0 不顯示，兩者都 0 不占一行", () => {
  const base = current.payload.teams[0].bullpen[0];
  const make = (saves: number, holds: number) => ({ ...current, payload: { ...current.payload,
    teams: current.payload.teams.map((t) => ({ ...t, bullpen: [{ ...base, saves, holds }] })) } });
  assert.ok(teamHtml("away", make(0, 8)).includes(">中繼 8</p>"));
  const none = teamHtml("away", make(0, 0));
  assert.ok(!none.includes("救援") && !none.includes("中繼"));
  assert.doesNotMatch(none, /<p[^>]*><\/p>/, "不留空白行");
  assert.ok(none.includes("aria-label=\"球數："), "圖表的無障礙名稱要留著");
});

// ── 牛棚低負荷只列名字（需求方裁定 issuecomment-7948471276）──
type Day = [pitches: number, complete?: boolean];
const arm = (n: number, level: "high" | "medium" | "low" | "unknown", days: [Day, Day, Day]): BullpenItem => ({
  player_id: `B${n}`, name: `牛棚${n}`, saves: 1, holds: 2,
  load: { level, label: level, triggers: [], incomplete: [], unattributed: [],
    days: days.map(([pitches, complete = true], i) => ({ date: `2026-08-0${i + 2}`, offset: 3 - i, pitches, appearances: pitches ? 1 : 0, complete })) },
});
const REST: [Day, Day, Day] = [[0], [0], [0]];
const bullpenHtml = (bullpen: BullpenItem[], results: NotesResults | null = null) => {
  const teams = current.payload.teams.map((t) => ({ ...t, bullpen }));
  const html = renderToStaticMarkup(<TeamNotes version={{ ...current, payload: { ...current.payload, teams } }} lineup={real.lineup}
    results={results} closed={results !== null} side="away" onSide={noop} />);
  return html.slice(html.indexOf("牛棚近期使用負荷"), html.indexOf("投打對決"));
};
const count = (html: string, re: RegExp) => html.match(re)?.length ?? 0;

test("牛棚混合：中高負荷逐人列，低負荷集中一行只有名字，名字連到球員頁", () => {
  const html = bullpenHtml([arm(1, "high", [[0], [0], [47]]), arm(2, "medium", [[17], [0], [21]]), arm(3, "low", [[25], [0], [0]]), arm(4, "low", REST)]);
  assert.equal(count(html, /data-level=/g), 2);
  assert.equal(count(html, /role="img"/g), 2);
  assert.equal(count(html, /低負荷/g), 1);
  const low = html.slice(html.indexOf("data-bullpen-low"));
  assert.deepEqual(low.replace(/^[^>]*>/, "").replace(/<[^>]+>/g, "|").split("|").map((t) => t.trim()).filter(Boolean).slice(0, 3), ["低負荷", "牛棚3", "牛棚4"]);
  assert.ok(low.includes('href="/players/B3"') && low.includes('href="/players/B4"'));
  assert.ok(!low.includes("救援") && !low.includes("中繼") && !low.includes(">25<") && !low.includes("<details"));
  assert.ok(html.indexOf("牛棚2") < html.indexOf("牛棚3"));
});

test("整隊低負荷：只有一行名字，沒有球數圖也沒有日期欄名", () => {
  const html = bullpenHtml([arm(1, "low", [[12], [0], [0]]), arm(2, "low", REST)]);
  assert.equal(count(html, /低負荷/g), 1);
  assert.ok(!html.includes("role=\"img\"") && !html.includes("昨天") && !html.includes("data-level") && !html.includes(NOTES_COPY.bullpenEmpty));
});

test("未知：有已知球數或缺口照畫，三天都確定沒出賽就不畫", () => {
  const html = bullpenHtml([arm(1, "unknown", [[0], [14, false], [0]]), arm(2, "unknown", [[0], [0, false], [0]]), arm(3, "unknown", REST)]);
  assert.equal(count(html, /data-level="unknown"/g), 3);
  assert.equal(count(html, /role="img"/g), 2);
  assert.ok(html.includes(">14+?<") && html.includes(">?<"));
  assert.ok(html.includes("昨天"));
});

test("沒有人需要畫圖時日期欄名也不出現；欄名只放在有圖的那一欄，手機不重複", () => {
  assert.ok(!bullpenHtml([arm(1, "unknown", REST), arm(2, "medium", REST)]).includes("昨天"));
  assert.equal(count(bullpenHtml([arm(1, "high", [[0], [0], [30]]), arm(2, "unknown", REST)]), /昨天<\/span>/g), 1);
  const right = bullpenHtml([arm(1, "unknown", REST), arm(2, "high", [[0], [0], [30]])]);
  assert.ok(right.includes("昨天") && !right.includes("hidden md:block"), "左欄沒有欄名時，手機要看得到右欄的欄名");
  assert.ok(bullpenHtml([arm(1, "high", [[0], [0], [30]]), arm(2, "high", [[0], [0], [30]])]).includes("hidden md:block"));
});

test("賽後：中高負荷並列本場結果，低負荷那一行不並列", () => {
  const pitched = { pitches: 9, outs: 3, er: 0, started: false };
  const html = bullpenHtml([arm(1, "high", [[0], [0], [47]]), arm(2, "low", REST)],
    { ...real.results!, pitchers: { B1: pitched, B2: pitched } });
  assert.equal(count(html, /data-result/g), 1);
  assert.ok(html.indexOf("data-result") < html.indexOf("data-bullpen-low"));
  assert.ok(!bullpenHtml([arm(2, "low", REST)], real.results).includes("data-result"));
});
