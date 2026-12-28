"""子專案契約：/api/info（主站 InfoPoller，永不拋錯）+ /healthz。

#353 WP3：metrics 改為行程內快取。背景執行緒每 :data:`CACHE_TTL_SECONDS` 用**一條連線**重算一次，
請求只讀最近一次的結果；uvicorn lifespan startup 先算一次（預熱，見 ``cpbl.api.main``）。
為什麼：每次請求原本各借一次連線、依序跑 14 個查詢（含 splits／matchups 大表 count）——連線池被
每日鏈的等鎖查詢占滿時 ``/api/info`` 跟著等不到連線；部署後首請求還要付冷連線＋冷頁快取（研究 1／2）。
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Response

from cpbl.api import season as season_rule
from cpbl.api.helpers import OFFICIAL_SCHEDULE_ORDER_BY, official_status
from cpbl.api.pool_yield import wait_until_idle
from cpbl.completion import (
    POSTSEASON_OFFICIAL_KINDS,
    TAIPEI_TODAY_SQL,
    completed_games_sql_with_evidence,
)
from cpbl.config import settings
from cpbl.coverage import UNRESOLVED_WINDOW_DAYS, results_overdue
from cpbl.db import conn

log = logging.getLogger(__name__)
router = APIRouter()

# `prod_sync_stalled` 的寬限（#477）：從比賽日台北 00:00 起算的時數，36＝隔天中午。樹莓派與 VPS 隔天上午才
# 把前一晚的賽果寫完，中午前沒有賽果是正常時差。這一欄給機器判讀（watchdog），寧可晚說也不可誤報。
#
# ⚠️ `prod_sync_*` 是主站契約的欄位名稱，保留；意思已經改了。`prod-sync` 標記由 Mac 的同步腳本寫，2026-10-30 起
# 沒有人寫（#393 改由 VPS／樹莓派寫正式庫，#517 停用 Mac 同步）。`prod_sync_last_at`、`prod_sync_age_hours`
# 照舊回報那個標記；`last_refresh` 是 `refresh_log` 所有成功列（不限 scope）的最大時間。都只供查閱，
# ⛔ 不要拿來判斷資料新舊。
PROD_SYNC_STALL_AFTER_HOURS = 36


# 快取 TTL：主站 InfoPoller 每 5 分鐘輪詢，metrics 的陳舊時間必須遠小於它（規劃 r2 §2.3）。
# 60 秒的理由：陳舊時間最多約 1 分鐘（＜ 5 分鐘的 1/5）。DB 負載「只降不增」只對 Dockerfile 成立：
# 其 HEALTHCHECK 每 30 秒打一次 /api/info（每分鐘 2 次全套 14 查詢），改成背景每 60 秒 1 次。
# 正式站 compose 的健康檢查走 readiness CLI、不打 /api/info（主站 DEPLOYMENT.md §4.2.1），⛔ 不得引此論證。
CACHE_TTL_SECONDS = 60.0
# 陳舊上限：背景重算連續失敗、最後一份成功值已超過一個 InfoPoller 週期 ⇒ 不再宣稱 running，
# 退回 maintenance（metrics 照帶）。等於舊版「DB 失敗就 maintenance」的語意，只是晚 5 分鐘生效。
CACHE_MAX_STALE_SECONDS = 300.0
# 還沒有任何成功快照時（例如部署當下預熱逾時）改用短間隔重試，避免 maintenance 掛滿一個 TTL。
CACHE_RETRY_SECONDS = 5.0
# 快取算出的時刻（epoch 秒）放在回應標頭，不放進 JSON（契約只有三鍵）。
# 讀者：scripts/refresh-cpbl-prod.sh 的 freshness 檢查，用它確認讀到的是同步之後才算的快取。
COMPUTED_AT_HEADER = "X-Cpbl-Info-Computed-At"
_THREAD_NAME = "cpbl-info-cache"

Scalar = Callable[..., Any]


def _scalar_on(c, sql: str, params: tuple = ()) -> Any:
    # 每個查詢各自一個（子）交易：refresh_log／model_versions 的獨立保護失敗時只回滾自己，
    # 不讓同一條連線上其後的查詢跟著 InFailedSqlTransaction。
    with c.transaction():
        cur = c.cursor()
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None


@contextmanager
def _open_scalar() -> Iterator[Scalar]:
    """借**一條**連線給整輪 metrics 使用（原本 14 個查詢各借還一次）。"""
    with conn() as c:
        yield lambda sql, params=(): _scalar_on(c, sql, params)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _wall() -> float:
    return time.time()


@dataclass(frozen=True)
class _Snapshot:
    computed_at: float           # epoch 秒（_wall）
    ok: bool                     # 這一輪沒有在 DB 讀取時拋錯
    status: str
    metrics: dict[str, Any]


def _collect(scalar: Scalar, metrics: dict[str, Any]) -> str:
    """算一輪 metrics 填進 ``metrics``、回傳 status；DB 錯誤往外拋（由 :func:`_compute` 轉成
    maintenance，已填的 metrics 照帶——與舊版「部分失敗仍回已算出的值」相同）。"""
    status = "running"
    # #490：順便更新各年首場日（同一條連線多一個查詢；失敗只記 log、沿用上次結果）。
    season_rule.refresh(scalar)
    season = season_rule.current_season()
    # 證據感知判準：0:0 真和局需外部證據才算完成（DATA-TIE-REMEDY1）
    completed_sql = completed_games_sql_with_evidence("games")
    games = scalar("SELECT count(*) FROM cpbl.games") or 0
    metrics["games_indexed"] = games
    metrics["seasons_covered"] = scalar("SELECT count(DISTINCT year) FROM cpbl.games") or 0
    metrics["current_season"] = season
    metrics["season_games_completed"] = scalar(
        f"SELECT count(*) FROM cpbl.games WHERE year = %s AND {completed_sql}", (season,)
    ) or 0
    metrics["teams_tracked"] = scalar(
        "SELECT count(*) FROM cpbl.team_current WHERE year = %s", (season,)
    ) or 0
    metrics["pitchers_tracked"] = scalar(
        "SELECT count(*) FROM cpbl.pitching_current WHERE year = %s", (season,)
    ) or 0
    metrics["batters_tracked"] = scalar(
        "SELECT count(*) FROM cpbl.batting_current WHERE year = %s", (season,)
    ) or 0
    metrics["matchups_indexed"] = scalar(
        "SELECT count(*) FROM cpbl.batter_pitcher_matchups"
    ) or 0
    metrics["player_splits_indexed"] = (
        (scalar("SELECT count(*) FROM cpbl.batting_splits") or 0)
        + (scalar("SELECT count(*) FROM cpbl.pitching_splits") or 0)
    )
    # 「今日待預測場次」＝排在今天且尚未有比分者。刻意**不**改用完成判準：
    # 母體限定當日，5 場歷史和局（2018–2025）不可能落入。
    #
    # 「今天」必須以**台北日**為準（DATA-TZ-BOUNDARY1／AUDIT1 C12）：DB timezone
    # 是 UTC，`CURRENT_DATE` 在台北 00:00–07:59 仍停在前一日，此處是全庫唯一的
    # **精確等值**日期界線，一偏移就整個指到錯誤的一天——該指標每日有 8 小時讀到
    # 昨天的場次數。上下界（<= / >=）頂多寬鬆或保守，等值沒有這種緩衝。
    metrics["predictions_today"] = scalar(
        "SELECT count(*) FROM cpbl.games "
        "WHERE year = %s AND home_score + away_score = 0 "
        f"AND game_date = {TAIPEI_TODAY_SQL}", (season,)
    ) or 0
    last_game = scalar(
        f"SELECT max(game_date) FROM cpbl.games WHERE {completed_sql}"
    )
    metrics["last_game_date"] = last_game.isoformat() if last_game else None
    try:  # refresh_log 可能尚未 migrate，獨立保護避免拖垮整個 info
        last_refresh = scalar("SELECT max(refreshed_at) FROM cpbl.refresh_log WHERE ok")
        metrics["last_refresh"] = last_refresh.isoformat() if last_refresh else None
    except Exception:  # noqa: BLE001
        metrics["last_refresh"] = None
    try:
        # 停用的標記，只回報時間（見 PROD_SYNC_STALL_AFTER_HOURS 的說明）；資料有沒有跟上由 `_fill_results` 判斷。
        last_sync = scalar(
            "SELECT max(refreshed_at) FROM cpbl.refresh_log WHERE scope = 'prod-sync' AND ok"
        )
        metrics["prod_sync_stall_after_h"] = PROD_SYNC_STALL_AFTER_HOURS
        metrics["prod_sync_last_at"] = last_sync.isoformat() if last_sync else None
        metrics["prod_sync_age_hours"] = None if last_sync is None else round(
            (_utcnow() - last_sync.astimezone(UTC)).total_seconds() / 3600.0, 2)
    except Exception:  # noqa: BLE001
        pass
    try:  # 賽事預測走查回測準確率（活的 ML 系統指標：模型 vs 全押主場）
        bt = scalar("SELECT cv_metrics FROM cpbl.model_versions WHERE task='outcome' "
                    "ORDER BY trained_at DESC LIMIT 1")
        if bt:
            acc = max(mm["accuracy"] for mm in bt["models"] if mm["name"] != "全押主場")
            base = next(mm["accuracy"] for mm in bt["models"] if mm["name"] == "全押主場")
            metrics["outcome_model_accuracy"] = round(acc, 4)
            metrics["outcome_baseline_accuracy"] = round(base, 4)
            metrics["outcome_backtest_games"] = bt["n_test"]
    except Exception:  # noqa: BLE001
        pass

    if games == 0:
        status = "maintenance"  # 尚未匯入任何賽事
    return status


# 最近沒有賽果的一軍場次與各自最新的官方狀態。完賽判準與選列規則都沿用唯一定義；平常是 0 筆。
_UNRESOLVED_SQL = f"""
SELECT json_agg(json_build_object(
         'year', g.year, 'kind_code', g.kind_code, 'game_sno', g.game_sno, 'game_date', g.game_date,
         'away_team_name', g.away_team_name, 'home_team_name', g.home_team_name,
         'delay_kind', g.delay_kind, 'orig_date', g.orig_date,
         'raw_present_status', r.raw_present_status, 'raw_game_result', r.raw_game_result))
FROM cpbl.games g
LEFT JOIN LATERAL (
    SELECT raw_present_status, raw_game_result FROM cpbl.game_schedule_status_revisions
    WHERE year = g.year AND kind_code = g.kind_code AND game_sno = g.game_sno
    ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY} LIMIT 1
) r ON TRUE
WHERE g.kind_code IN ('A', 'E', 'C')
  AND g.game_date < {TAIPEI_TODAY_SQL} AND g.game_date >= {TAIPEI_TODAY_SQL} - {UNRESOLVED_WINDOW_DAYS}
  AND {completed_games_sql_with_evidence("g")} IS NOT TRUE
"""


def _major_not_needed() -> frozenset:
    """一軍系列分勝負後取消的場次（如 2026/C/7）：不會有賽果，不算缺。"""
    from cpbl import season_close

    closures = season_close.league_closure(leagues=(season_close.MAJOR,), now=_utcnow())
    return season_close.not_needed_keys(closures)


# 缺賽果的四欄同時出現或同時不出現。查不到時不填 False 或 0：watchdog 把欄位缺席判成 B_UNAVAILABLE，
# GitHub 每日檢查則以失敗結束，都與「算過，一場都不缺」分開。讀的人不必、也不要自己再判一次缺不缺。
_RESULTS_KEYS = ("prod_sync_stalled", "results_pending_games", "results_pending_list", "results_checked_at")


def _unresolved_games(scalar: Scalar) -> list[dict] | None:
    """最近沒有賽果的場次，帶官方狀態；查不到回 None。"""
    try:
        return [{**r, "status": official_status([r])[0]} for r in scalar(_UNRESOLVED_SQL) or ()]
    except Exception as exc:  # noqa: BLE001 — 只少缺賽果那幾欄，其他 metrics 照常
        log.warning("/api/info 查不到未定案場次：%s", type(exc).__name__)
        return None


def _fill_results(metrics: dict[str, Any], games: list[dict], checked_at: datetime) -> None:
    """填 `_RESULTS_KEYS`（#477）。``checked_at`` 是查詢之前取的時刻：寬限用它算，也原樣回報，讓讀的人知道新舊。"""
    try:
        overdue = results_overdue(games, now=checked_at, grace_hours=PROD_SYNC_STALL_AFTER_HOURS)
        if any(g["kind_code"] in POSTSEASON_OFFICIAL_KINDS for g in overdue):
            skip = _major_not_needed()
            overdue = [g for g in overdue if (g["year"], g["kind_code"], g["game_sno"]) not in skip]
        listed = [{"season": g["year"], "kind_code": g["kind_code"], "game_sno": g["game_sno"],
                   "game_date": g["game_date"], "away_team_name": g["away_team_name"] or "未定",
                   "home_team_name": g["home_team_name"] or "未定"} for g in overdue]
    except Exception as exc:  # noqa: BLE001 — 分不出是不是取消場就不宣稱
        log.warning("/api/info 判不出是否缺賽果：%s", type(exc).__name__)
        return
    metrics.update(zip(_RESULTS_KEYS, (bool(listed), len(listed), listed, checked_at.isoformat()), strict=True))


def _compute() -> _Snapshot:
    """算一份快照；永不拋錯（info 端點不可拋錯，退化即可）。"""
    at = _wall()
    metrics: dict[str, Any] = {}
    try:
        checked_at = _utcnow()
        with _open_scalar() as scalar:
            status = _collect(scalar, metrics)
            unresolved = _unresolved_games(scalar)
        if unresolved is not None and metrics["games_indexed"]:   # 沒有任何賽程時不宣稱「0 場」
            _fill_results(metrics, unresolved, checked_at)   # 收官判定另借連線，等這一條歸還之後才做
        return _Snapshot(at, True, status, metrics)
    except Exception:  # noqa: BLE001
        return _Snapshot(at, False, "maintenance", metrics)


class _InfoCache:
    """單一快照＋背景重算執行緒。只有 :func:`start_cache`（lifespan）之後才啟用。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snapshot: _Snapshot | None = None
        self._active = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def get(self) -> _Snapshot | None:
        return self._snapshot

    @property
    def active(self) -> bool:
        return self._active

    def offer(self, snap: _Snapshot) -> None:
        """失敗的一輪不覆蓋上一份成功值；還沒有任何值時才收下（避免每個請求都打 DB）。"""
        with self._lock:
            if snap.ok or self._snapshot is None or not self._snapshot.ok:
                self._snapshot = snap

    def start(self, ttl: float) -> None:
        self.stop()
        self._active = True
        self._stop = threading.Event()
        self.offer(_compute())  # 預熱：startup 先算一次
        stop = self._stop

        def next_wait() -> float:
            snap = self._snapshot
            return ttl if snap is not None and snap.ok else min(ttl, CACHE_RETRY_SECONDS)

        def loop() -> None:
            while not stop.wait(next_wait()):
                # #442 G4：池忙（有請求在等池）時延後，直到池不忙才借連線；只改時機，TTL 與回應契約不變。
                # 回 False＝關機。⛔ 不設等待上限（審核 r1b F2）：快照因此可能更舊，超過
                # CACHE_MAX_STALE_SECONDS 時 _render 依既有規則退成 maintenance，仍回 200。
                if not wait_until_idle(stop):
                    break
                _refresh()

        self._thread = threading.Thread(target=loop, name=_THREAD_NAME, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._thread = None
        self._active = False
        self._snapshot = None


_CACHE = _InfoCache()
_SYNC_COMPUTE = threading.Lock()


def _refresh() -> None:
    _CACHE.offer(_compute())


def start_cache() -> None:
    """uvicorn lifespan startup 呼叫：預熱一次並啟動背景重算。"""
    _CACHE.start(CACHE_TTL_SECONDS)


def stop_cache() -> None:
    _CACHE.stop()


def _render(snap: _Snapshot) -> dict:
    metrics = dict(snap.metrics)
    # age 的語意是「現在距那個標記」：每次請求依快取的 last_at 重算。缺賽果判定照快取，過了陳舊上限就不帶。
    last_at = metrics.get("prod_sync_last_at")
    if last_at is not None and "prod_sync_age_hours" in metrics:
        age_hours = (_utcnow() - datetime.fromisoformat(last_at).astimezone(UTC)).total_seconds() / 3600.0
        metrics["prod_sync_age_hours"] = round(age_hours, 2)
    status = snap.status
    if _wall() - snap.computed_at > CACHE_MAX_STALE_SECONDS:
        status = "maintenance"
        # 判定是當時的資料算的，現在有沒有缺賽果已經不知道。上限內的短暫失敗沿用：判準以日為單位，差幾分鐘
        # 不會變，而每次池忙就撤下會讓欄位忽隱忽現。
        for key in _RESULTS_KEYS:
            metrics.pop(key, None)
    return {"status": status, "version": settings.app_version, "metrics": metrics}


def _current() -> _Snapshot:
    snap = _CACHE.get()
    if snap is not None:
        return snap
    if not _CACHE.active:
        # 未經 lifespan（單測直接呼叫、腳本 import）：行為同舊版，每次即時算、不寫快取。
        return _compute()
    # lifespan 已啟用但還沒有任何快照（預熱前即被打到）：只讓一個請求去算。
    with _SYNC_COMPUTE:
        snap = _CACHE.get()
        if snap is None:
            snap = _compute()
            _CACHE.offer(snap)
        return snap


@router.get("/api/info")
def info(response: Response = None) -> dict:  # type: ignore[assignment]
    """主站 InfoPoller 契約。永遠回 200；metrics 展示這個 live 資料產品的狀態。"""
    try:
        snap = _current()
        body = _render(snap)
    except Exception:  # noqa: BLE001 — info 端點不可拋錯
        return {"status": "maintenance", "version": settings.app_version, "metrics": {}}
    if response is not None:
        response.headers[COMPUTED_AT_HEADER] = str(int(snap.computed_at))
    return body


@router.get("/healthz")
def healthz() -> dict:
    return {"ok": True}
