import assert from "node:assert/strict";
import { test } from "node:test";

import { type SeasonState, answerSeason, askSeason, createSeasonLoader } from "./season-answer.ts";

const start: SeasonState = { op: 0, visit: "a" };

test("新操作一開始沒有答案；標示沿用上一個答案（#478）", () => {
  const known = answerSeason(start, 0, 2026);
  const asked = askSeason(known, "b");
  assert.equal(asked.answer, undefined);
  assert.equal(asked.shown?.year, 2026);
  assert.equal(askSeason(asked, "a").answer, undefined, "回到同一個網址也是新操作");
  assert.equal(askSeason(known).answer, undefined, "網址不變的操作也一樣");
});

test("答案只收目前操作的那一個，不論早到或晚到", () => {
  const second = askSeason(answerSeason(start, 0, 2026), "b");
  assert.equal(answerSeason(second, 0, 2026), second);
  const answered = answerSeason(second, 1, 2027);
  assert.equal(answered.answer?.year, 2027);
  assert.equal(answerSeason(answered, 0, 2026), answered);
  assert.equal(answerSeason(answered, 1, 2026), answered, "同一次操作只收第一個答案");
});

test("同一季沿用同一個物件；查不到每次都是新物件，不沿用上次年份", () => {
  const a = answerSeason(start, 0, 2026);
  const b = answerSeason(askSeason(a), 1, 2026);
  assert.equal(a.answer, b.answer);
  const lost = answerSeason(askSeason(b), 2, null);
  assert.deepEqual([lost.answer?.year, lost.shown?.year], [null, null]);
  assert.notEqual(answerSeason(askSeason(lost), 3, null).answer, lost.answer);
});

const Y26 = { year: 2026 };
const Y27 = { year: 2027 };
type Next = { live: () => boolean; drop: () => void };

test("載入登記：同答案沿用，換季重抓；確認期間不送，過時的回應作廢", () => {
  const load = createSeasonLoader();
  assert.equal(load("season", "1-A", undefined), "clear");
  const old = load("season", "1-A", Y26) as Next;
  assert.ok(old.live());
  assert.equal(load("season", "1-A", undefined), null); // 確認期間留著已載入的
  assert.equal(load("season", "1-A", Y26), null);
  const next = load("season", "1-A", Y27) as Next;
  assert.deepEqual([old.live(), next.live()], [false, true]);
  old.drop(); // 過時的請求失敗不影響目前的
  assert.ok(next.live());
  assert.equal(load("season", "1-D", undefined), "clear"); // 換層級但年份還沒確認
  assert.equal(next.live(), false);
  assert.ok((load("season", "1-A", Y27) as Next).live());
});

test("載入登記 eager：先抓一次，第一個答案直接認領，換季才重抓；drop 後同一答案也會再抓", () => {
  const load = createSeasonLoader();
  assert.ok((load("profile", "1", undefined, true) as Next).live());
  assert.equal(load("profile", "1", Y26, true), null);
  assert.equal(load("profile", "1", undefined, true), null);
  const next = load("profile", "1", Y27, true) as Next;
  next.drop();
  assert.ok((load("profile", "1", Y27, true) as Next).live());
});
