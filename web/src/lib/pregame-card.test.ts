import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { PREGAME_FIXTURES } from "./pregame-card-fixtures.ts";
import {
  PREGAME_COPY,
  formatProbability,
  pickPrimarySignal,
  pregameModelNote,
  pregameServingLimit,
  resolvePregameCard,
} from "./pregame-card.ts";

// —— 五態狀態機（驗收條件 2）——

test("五個 fixture 各解出對應狀態，缺模型不阻塞也不擲錯", () => {
  assert.equal(resolvePregameCard(PREGAME_FIXTURES.available).status, "available");
  assert.equal(
    resolvePregameCard(PREGAME_FIXTURES.artifact_missing).status,
    "missing_artifact"
  );
  assert.equal(resolvePregameCard(PREGAME_FIXTURES.unsupported).status, "unsupported");
  assert.equal(resolvePregameCard(PREGAME_FIXTURES.pending).status, "pending");
  assert.equal(resolvePregameCard(PREGAME_FIXTURES.error).status, "error");
});

test("不可用三態＋error 均不含機率欄位——嚴禁補 50% 假數字", () => {
  for (const name of ["artifact_missing", "unsupported", "pending", "error"] as const) {
    const model = resolvePregameCard(PREGAME_FIXTURES[name]);
    assert.equal("homeWinProbability" in model, false, `${name} 不得帶機率`);
    assert.equal("probabilityText" in model, false, `${name} 不得帶機率文字`);
    assert.equal(
      JSON.stringify(model).includes("50%"),
      false,
      `${name} 文案不得出現 50%`
    );
    assert.ok(("message" in model && model.message.length > 0), `${name} 需給說明文案`);
  }
});

test("unsupported 判定看賽別而非 response：二軍場即使 API 有資料也不渲染機率", () => {
  const model = resolvePregameCard(PREGAME_FIXTURES.unsupported);
  assert.equal(model.status, "unsupported");
});

test("#273 R2：季後賽（E／C）不支援時說明原因，二軍維持原文案", () => {
  for (const kind_code of ["E", "C"]) {
    const model = resolvePregameCard({ ...PREGAME_FIXTURES.unsupported, game: { ...PREGAME_FIXTURES.unsupported.game, kind_code } });
    assert.ok(model.status === "unsupported" && model.message === PREGAME_COPY.unsupportedPostseason);
  }
  const farm = resolvePregameCard(PREGAME_FIXTURES.unsupported);
  assert.ok(farm.status !== "available" && farm.message === PREGAME_COPY.unsupported);
});

// —— 點機率＋1 個主要訊號（驗收條件 1）——

test("available 只有一個點機率，view model 不含任何區間欄位", () => {
  const model = resolvePregameCard(PREGAME_FIXTURES.available);
  assert.equal(model.status, "available");
  assert.ok(model.status === "available");
  assert.equal(model.probabilityText, "62%");
  // API payload 帶 model_interval_90，但 view model 任何 key/值都不得夾帶區間。
  const dump = JSON.stringify(model).toLowerCase();
  assert.equal(/interval/.test(dump), false, "view model 不得含 interval 欄位");
  assert.equal(dump.includes("0.541"), false, "區間端點值不得洩入 view model");
  assert.equal(dump.includes("0.688"), false, "區間端點值不得洩入 view model");
});

test("主訊號採固定群優先序：suppression 有值時優先", () => {
  const model = resolvePregameCard(PREGAME_FIXTURES.available);
  assert.ok(model.status === "available");
  assert.equal(model.primarySignal?.key, "starter_era_diff");
  assert.equal(model.primarySignal?.label, "先發投手ERA差");
  assert.equal(model.primarySignal?.valueText, "-0.84");
  // starter_era_diff 是 lower_favors_home：主隊先發 ERA 低 0.84 → 利主隊。
  assert.equal(model.primarySignal?.favors, "home");
  assert.equal(model.primarySignal?.favorsText, PREGAME_COPY.favorsHome);
});

test("suppression 缺值（先發未公布）時主訊號退位到 strength", () => {
  const model = resolvePregameCard(PREGAME_FIXTURES.available_no_starter);
  assert.ok(model.status === "available");
  assert.equal(model.primarySignal?.key, "winrate_diff");
  assert.equal(model.primarySignal?.valueText, "+0.058");
  assert.equal(model.primarySignal?.favors, "home");
});

test("訊號全缺值時 primarySignal 為 null，仍保留點機率、不造假訊號", () => {
  const signal = pickPrimarySignal({
    strength: { key: "winrate_diff", raw: null, direction: "higher_favors_home" },
    suppression: { key: "starter_era_diff", raw: null, direction: "lower_favors_home" },
  });
  assert.equal(signal, null);
});

test("raw=0 判為兩隊持平；higher_favors_home 負值判利客隊", () => {
  const even = pickPrimarySignal({
    schedule: { key: "rest_days_diff", raw: 0, direction: "higher_favors_home" },
  });
  assert.equal(even?.favors, "even");
  assert.equal(even?.favorsText, PREGAME_COPY.favorsEven);
  const away = pickPrimarySignal({
    strength: { key: "winrate_diff", raw: -0.1, direction: "higher_favors_home" },
  });
  assert.equal(away?.favors, "away");
});

// —— 機率顯示（整數 %，不給假精度，極端值不顯示 100%/0%）——

test("點機率顯示為整數百分比，極端值退為 >99% / <1%", () => {
  assert.equal(formatProbability(0.617), "62%");
  assert.equal(formatProbability(0.5), "50%");
  assert.equal(formatProbability(0.999), ">99%");
  assert.equal(formatProbability(0.001), "<1%");
});

test("顯示百分比與發布端的版本判定用同一份邊界案例", () => {
  const cases: [number, string][] = JSON.parse(readFileSync(new URL("./__fixtures__/win_probability_text.json", import.meta.url), "utf8"));
  assert.ok(cases.length > 10);
  for (const [value, text] of cases) assert.equal(formatProbability(value), text, String(value));
});

// —— 文案紅線（驗收條件 1／3）——

test("卡片文案表整體不得出現「信賴區間」與任何區間敘述", () => {
  const copy = JSON.stringify(PREGAME_COPY);
  assert.equal(copy.includes("信賴區間"), false);
  assert.equal(copy.includes("區間"), false, "區間敘述只屬賽事頁／方法頁");
});

test("方法頁連結固定指向 /methodology#pregame（anchor 契約單一來源）", () => {
  for (const fixture of Object.values(PREGAME_FIXTURES)) {
    const model = resolvePregameCard(fixture);
    assert.equal(model.methodologyHref, "/methodology#pregame");
  }
});

test("標題旁圖標的平常說明帶實際訓練截止年；讀不到就只留前半句", () => {
  const model = resolvePregameCard(PREGAME_FIXTURES.available);
  assert.ok(model.status === "available");
  assert.equal(model.modelNote, "由模型估算，模型資料到 2025 季。");
  assert.equal(pregameModelNote(null), "由模型估算。");
});

// —— serving 降級揭露（ML-OUTCOME-SIMPLE-LEAK2 紅線 5：所有渲染賽前勝率的介面）——

function availableWithServing(serving: Record<string, unknown> | undefined) {
  const base = PREGAME_FIXTURES.available;
  return resolvePregameCard({
    ...base,
    response: { ...base.response!, serving } as typeof base.response,
  });
}

test("賽況頁卡片：三種 degradation 各自的短句與首頁相同，不把版本問題說成沒過檢查", () => {
  const gateFailed = availableWithServing({
    status: "serving_previous",
    degradation: "gate_failed",
    serving_version: "outcome-simple-1",
    backtest_version: "outcome-simple-2",
    backtest_deployable: false,
  });
  const unknown = availableWithServing({
    status: "serving_previous",
    degradation: "version_unknown",
    serving_version: null,
    backtest_version: "outcome-simple-2",
    backtest_deployable: true,
  });
  const mismatch = availableWithServing({
    status: "serving_previous",
    degradation: "version_mismatch",
    serving_version: "outcome-simple-3",
    backtest_version: "outcome-simple-2",
    backtest_deployable: true,
  });

  assert.ok(gateFailed.status === "available" && gateFailed.servingNotice);
  assert.equal(gateFailed.servingNotice, "目前用的模型不是最新回測的那一版。");
  // 三種都不是「正在用的模型沒過檢查」，不得說成那樣。
  assert.ok(unknown.status === "available" && unknown.servingNotice);
  assert.equal(unknown.servingNotice, "無法確認目前的模型是不是最新一版。");
  assert.ok(mismatch.status === "available" && mismatch.servingNotice);
  assert.equal(mismatch.servingNotice, "目前用的模型不是最新回測的那一版。");
  assert.equal(pregameServingLimit({ status: "serving_previous", degradation: "gate_failed" }), gateFailed.servingNotice);
});

test("賽況頁卡片：serving_gate_failed 的 status 是 serving_current，照樣要出告示", () => {
  const model = availableWithServing({
    status: "serving_current",
    degradation: "serving_gate_failed",
    serving_version: "outcome-simple-2",
    backtest_version: "outcome-simple-2",
    backtest_deployable: false,
  });

  assert.ok(model.status === "available" && model.servingNotice, "不得因 status 正常就靜默");
  assert.equal(model.servingNotice, "這個模型沒有通過上線檢查，機率可能不準。");
  assert.ok(Number.isFinite(model.homeWinProbability), "降級是揭露，不是把卡片降成不可用");
});

test("賽況頁卡片：backtest_unknown 要揭露，但不得宣稱閘門通過或失敗", () => {
  const model = availableWithServing({
    status: "serving_previous",
    degradation: "backtest_unknown",
    serving_version: "outcome-simple-3",
    backtest_version: "outcome-simple-2",
    backtest_deployable: null,
  });

  assert.ok(model.status === "available" && model.servingNotice);
  assert.equal(model.servingNotice.includes("通過"), false, "未知不得被講成 PASS 或 FAIL");
  assert.ok(model.servingNotice.includes("無法確認"));
  assert.equal(model.status === "available" && Number.isFinite(model.homeWinProbability), true);
});

test("賽況頁卡片：version_mismatch 只有在 backtest_deployable 為 true 時才敢說回測通過", () => {
  for (const deployable of [null, false] as const) {
    const model = availableWithServing({
      status: "serving_previous",
      degradation: "version_mismatch",
      serving_version: "outcome-simple-3",
      backtest_version: "outcome-simple-2",
      backtest_deployable: deployable,
    });

    assert.ok(model.status === "available" && model.servingNotice);
    assert.equal(model.servingNotice.includes("已通過閘門"), false, `deployable=${deployable}`);
  }
});

test("賽況頁卡片：未知判別碼走中性文案，不得沿用 version_unknown 的說法", () => {
  const model = availableWithServing({
    status: "serving_previous",
    degradation: "some_future_code",
    serving_version: "outcome-simple-3",
    backtest_version: "outcome-simple-2",
    backtest_deployable: true,
  });

  assert.ok(model.status === "available" && model.servingNotice);
  assert.equal(model.servingNotice.includes("未記錄版本"), false);
  assert.equal(model.servingNotice.includes("通過"), false);
});

test("serving 正常或缺欄位時卡片不加註（不得製造噪音，也不得因缺欄位就報降級）", () => {
  const current = availableWithServing({
    status: "serving_current",
    degradation: null,
    serving_version: "outcome-simple-2",
    backtest_version: "outcome-simple-2",
    backtest_deployable: true,
  });
  const absent = availableWithServing(undefined);

  assert.ok(current.status === "available" && current.servingNotice === null);
  assert.ok(absent.status === "available" && absent.servingNotice === null);
});

test("降級時仍照常給點機率——降級是揭露，不是把卡片降成不可用", () => {
  const model = availableWithServing({
    status: "serving_previous",
    degradation: "version_unknown",
    serving_version: null,
    backtest_version: "outcome-simple-2",
    backtest_deployable: true,
  });

  assert.equal(model.status, "available");
  assert.ok(model.status === "available" && Number.isFinite(model.homeWinProbability));
});
