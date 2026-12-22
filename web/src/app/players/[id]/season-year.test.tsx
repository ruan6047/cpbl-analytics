// #478：球員頁的年份來自 /api/v1/seasons 的本季（#490），不寫死。
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { renderToStaticMarkup } from "react-dom/server";

import type { PlayerProfile, StatRow } from "@/lib/client";
import { detail } from "@/lib/client";
import { SplitsSection } from "./detail.tsx";
import { PlayerHero } from "./hero.tsx";
import { splitsYear } from "./layers.ts";
import type { Ability, Role } from "./lib";

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

const PROFILE = { id: "1", name: "測試球員", team: null, former_names: [] } as unknown as PlayerProfile;
const ROW = { avg: 0.3, obp: 0.4, slg: 0.5, ops: 0.9, era: 2.5, w: 3, l: 1, ip: 40 } as unknown as StatRow;
const CARD = { available: true, axes: [], overall: null };
const ABILITY = { batting: { season: CARD, career: CARD }, pitching: { season: CARD, career: CARD } } as unknown as Ability;

const hero = (currentSeason: number | null | undefined, role: Role = "batting", scope: "season" | "career" = "season") =>
  renderToStaticMarkup(<PlayerHero profile={PROFILE} careerStats={{ batting: ROW, pitching: ROW } as never} ability={ABILITY}
    role={role} s={ROW} scope={scope} currentSeason={currentSeason} />);
const splits = (currentSeason: number | null | undefined, scope: "season" | "career" = "season") =>
  renderToStaticMarkup(<SplitsSection id="1" role="batting" seasonKind="A" scope={scope} currentSeason={currentSeason} />);
/** 畫面文字＋朗讀文字（去掉標籤，避開 class 與圖形座標裡的數字）。 */
const words = (html: string) => [...html.matchAll(/aria-label="([^"]*)"/g)].map((m) => m[1]).join(" ") + html.replace(/<[^>]+>/g, " ");
const count = (html: string, text: string) => html.split(text).length - 1;

test("頁首：年份跟著本季走（休季 2026、開幕日 2027），三處都換", () => {
  for (const year of [2026, 2027]) {
    const bat = hero(year);
    assert.equal(count(bat, `${year} 本季`), 3, "打者：朗讀文字、數值標題、能力圖標題");
    assert.match(bat, new RegExp(`aria-label="${year} 本季打擊率 \\.300`));
    assert.match(bat, new RegExp(`>${year} 本季能力<`));
    assert.equal(count(hero(year, "pitching"), `${year} 本季`), 2, "投手：數值標題、能力圖標題");
  }
});

test("頁首：取不到或還在查年份時只寫「本季」，不補任何年份", () => {
  for (const season of [null, undefined]) for (const role of ["batting", "pitching"] as const) {
    const html = hero(season, role);
    assert.match(html, />本季<\/div>/);
    assert.match(html, />本季能力</);
    assert.doesNotMatch(words(html), /20\d\d/);
  }
});

test("頁首：生涯不帶年份", () => {
  assert.doesNotMatch(words(hero(2027, "batting", "career")), /20\d\d|本季/);
});

test("分項：本季用 API 的年份，生涯固定 9999，不受年份取不到影響", () => {
  assert.deepEqual([splitsYear("season", 2026), splitsYear("season", 2027)], [2026, 2027]);
  assert.deepEqual([splitsYear("season", null), splitsYear("season", undefined)], [null, undefined]);
  assert.deepEqual([splitsYear("career", 2027), splitsYear("career", null), splitsYear("career", undefined)], [9999, 9999, 9999]);
});

test("分項：年份取不到顯示載入失敗，還在查則維持骨架；生涯照常載入", () => {
  assert.match(splits(null), /role="alert">分項資料載入失敗/);
  assert.doesNotMatch(splits(undefined), /載入失敗|無分項資料/);
  assert.match(splits(undefined), /animate-pulse/);
  assert.doesNotMatch(splits(null, "career"), /載入失敗/);
});

test("本季來源：讀 /api/v1/seasons 的 current_season，不用清單第一筆；請求失敗會拋出", async () => {
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => {
    urls.push(String(url).replace(/^https?:\/\/[^/]+/, ""));
    return new Response(JSON.stringify({ years: [2027, 2026], current_season: 2026 }));
  }) as typeof fetch;
  assert.equal(await detail.currentSeason(), 2026);
  assert.deepEqual(urls, ["/api/v1/seasons?kind_code=A"]);
  globalThis.fetch = (async () => new Response("{}", { status: 503 })) as typeof fetch;
  await assert.rejects(detail.currentSeason());
});

test("主審判決分布：沒有年份時省略 season，由端點用本季", async () => {
  const urls: string[] = [];
  globalThis.fetch = (async (url: string) => {
    urls.push(String(url).replace(/^https?:\/\/[^/]+/, ""));
    return new Response("{}");
  }) as typeof fetch;
  await detail.umpireCard(5, "A", 2027);
  await detail.umpireCard(5, "A");
  assert.deepEqual(urls, ["/api/v1/games/5/umpire?kind_code=A&season=2027", "/api/v1/games/5/umpire?kind_code=A"]);
});
