/**
 * 球員頁「目前是哪一季」的唯一來源（#478）。
 *
 * 每次操作（網址或投打對決條件改變）都是一個新的 `op`，並向 API 重問一次本季：
 *   - 新操作一開始就沒有答案（`answer` 是 undefined），所以手上沒有舊年份可拿去送請求；
 *   - 答案要帶著自己的 `op` 才收，被後來操作取代的答案進不來。
 * 送請求只看 `answer`；`shown` 是上一個答案，只給頁首標示用。
 */
import { useCallback, useEffect, useState } from "react";
import { detail } from "@/lib/client";

/** 一次確認的結果；year 為 null＝查不到。同一季沿用同一個物件，因此用 `===` 就能判斷「還是同一個答案」。 */
export type SeasonAnswer = { year: number | null };
export type SeasonState = { op: number; visit: string; answer?: SeasonAnswer; shown?: SeasonAnswer };

export const askSeason = (s: SeasonState, visit = s.visit): SeasonState => ({ op: s.op + 1, visit, shown: s.shown });

export function answerSeason(s: SeasonState, op: number, year: number | null): SeasonState {
  if (op !== s.op || s.answer) return s;
  // 查不到時一律是新物件：沒帶年份的資料只在同一次操作內有效，不跨操作沿用。
  const answer = year != null && s.shown?.year === year ? s.shown : { year };
  return { ...s, answer, shown: answer };
}

/** `visit` 改變就是一次新操作；不改網址的操作自己呼叫 `ask()`。 */
export function useSeasonAnswer(visit: string) {
  const [state, setState] = useState<SeasonState>({ op: 0, visit });
  // 在 render 期間就換成新操作，effect 看不到「新網址配舊答案」的組合。
  if (state.visit !== visit) setState(askSeason(state, visit));
  const { op, answer, shown } = state;
  useEffect(() => {
    detail.currentSeason().catch(() => null).then((year) => setState((s) => answerSeason(s, op, year)));
  }, [op]);
  const ask = useCallback(() => setState((s) => askSeason(s)), []);
  return { answer, shown, ask };
}

/**
 * 本季資料的載入登記：同組同 key 且同一個答案才沿用。回傳
 *   - null：手上的就是要的（或還在確認，先留著），不動；
 *   - "clear"：手上的不適用、答案又還沒回來，先清掉、不送請求；
 *   - 其他：現在去抓。`live()` 為 false 代表已被更新的請求取代，回應要丟掉；`drop()` 讓下次操作再抓一次。
 * `eager`：不等年份就先抓（個人資料、生涯累計，首屏需要），之後年份變了才重抓。
 */
export function createSeasonLoader() {
  const held = new Map<string, { key: string; answer?: SeasonAnswer }>();
  return (group: string, key: string, answer: SeasonAnswer | undefined, eager = false) => {
    const mine = held.get(group);
    if (mine?.key === key && (!answer || !mine.answer || mine.answer === answer)) {
      mine.answer ??= answer;
      return null;
    }
    if (!answer && !eager) {
      held.delete(group);
      return "clear" as const;
    }
    const next = { key, answer };
    held.set(group, next);
    const live = () => held.get(group) === next;
    return { live, drop: () => { if (live()) held.delete(group); } };
  };
}
