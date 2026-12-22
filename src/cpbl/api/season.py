"""本季 [current season]：API 全站唯一來源（#490）。

規則：一軍例行賽（``kind_code='A'``）某年的首場日到了（台北日期）才換到那一年。首場日＝該年所有列
``game_date`` 與 ``orig_date`` 中最早的一天。賽程匯入本身、熱身賽、二軍先開打都不會切換。

- 取 ``orig_date`` 是刻意的：開幕日全部延賽時，隔天（即使重啟）仍判為已開幕，不會跳回去年。代價是官方若在
  開季前延後開幕、列上又留著舊原定日，會在舊日期切換；要在原定日前更正賽程（需求方裁定，#490 規劃取捨 3）。
- 各年首場日放在行程記憶體，由 ``/api/info`` 的背景重算每 60 秒順便更新（``routers/info.py``）。
  :func:`current_season` 只讀記憶體、每次呼叫都比對當下的台北日期，所以開幕日 00:00 直接切換，不用重啟。
- ⛔ :func:`current_season` 不得做 I/O：它是 ``Query(default_factory=...)``，FastAPI 在 event loop 執行緒呼叫。
- 不跳回：開幕日當天（含）以後讀到的賽程仍寫著已開幕，本行程就鎖定那一年，之後延賽也不降。⛔ 不得在
  :func:`current_season` 裡鎖：開幕日 00:00 比對的可能是午夜前讀的舊賽程；若原定日前已改期，下一次讀取
  （約 60 秒）要能改正回去年。
- 資料庫讀不到時沿用上一次讀到的首場日，照樣比對日期（會切換，但未鎖定）。
- 從未讀到任何首場日（啟動後庫一直不可達、空庫）：1–3 月取去年、4–12 月取今年。這個值不鎖定，讀到就改正。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger("cpbl.api.season")

# 明算台北日期，不靠主機時區（CI 與部分容器是 UTC）。
_TAIPEI = ZoneInfo("Asia/Taipei")

# 單一純量（jsonb 物件 {年: 首場日}），才能沿用 info 那條連線的 scalar 介面。
# 年份不符的列（日期年 ≠ year）視為壞資料忽略；沒有任何可用列時回 NULL。
OPENINGS_SQL = """
SELECT jsonb_object_agg(year, first_day) FROM (
  SELECT g.year, min(d.day) AS first_day
  FROM cpbl.games g CROSS JOIN LATERAL (VALUES (g.game_date), (g.orig_date)) AS d(day)
  WHERE g.kind_code = 'A' AND extract(year FROM d.day) = g.year
  GROUP BY g.year
) s
"""

_lock = threading.Lock()
_openings: dict[int, date] = {}
_floor: int | None = None  # 已由「開幕日當天以後的讀取」確認的最大本季（只升不降）
_fallback_logged = False


def _today() -> date:
    return datetime.now(UTC).astimezone(_TAIPEI).date()


def season_on(openings: dict[int, date], today: date) -> int | None:
    """首場日不晚於 ``today`` 的最大年份；沒有就回 None。"""
    return max((y for y, first in openings.items() if first <= today), default=None)


def _parse(raw: Any) -> dict[int, date]:
    if not isinstance(raw, dict):
        return {}
    return {int(y): date.fromisoformat(d) for y, d in raw.items()}


def refresh(scalar: Callable[..., Any]) -> bool:
    """讀一次各年首場日。``scalar(sql)`` 回第一列第一欄。

    永不拋錯：失敗、空結果或形狀不對時保留上一次的值並回 False。
    """
    global _openings, _floor
    today = _today()  # 取在查詢之前：跨過 00:00 的讀取算前一天，寧可晚一輪才鎖定
    try:
        found = _parse(scalar(OPENINGS_SQL))
    except Exception as exc:  # noqa: BLE001 — /api/info 契約：這個查詢失敗不得影響其他 metrics
        log.warning("season: 讀取首場日失敗，沿用上次結果 err=%s", type(exc).__name__)
        return False
    if not found:
        return False
    with _lock:
        _openings = found
        confirmed = season_on(found, today)
        if confirmed is not None:
            _floor = confirmed if _floor is None else max(_floor, confirmed)
    return True


def current_season() -> int:
    """現在的本季。⛔ 不做 I/O、不拋錯。"""
    global _fallback_logged
    today = _today()
    with _lock:
        known = [y for y in (season_on(_openings, today), _floor) if y is not None]
        if known:
            return max(known)
        first_fallback, _fallback_logged = not _fallback_logged, True
    fallback = today.year if today.month >= 4 else today.year - 1
    if first_fallback:
        log.warning("season: 尚未讀到任何一軍首場日，暫以日期推定本季 %d", fallback)
    return fallback


class SeasonHeaderMiddleware:
    """每個回應帶 ``X-Cpbl-Season``：這個行程處理該請求時的本季。

    前端的跨請求快取鍵含本季，但查本季與查資料是兩個請求，可能由不同行程回答（部署新舊容器交替、各行程
    更新時間不同）。前端只在標頭與鍵一致時才存（``web/src/lib/api-cache.ts``）。處理途中換季時回
    ``舊-新``，刻意不等於任何鍵。純 ASGI，不改內容與狀態碼。
    """

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        before = current_season()

        async def send_with_season(message: Any) -> None:
            if message["type"] == "http.response.start":
                after = current_season()
                value = str(after) if after == before else f"{before}-{after}"
                headers = [*message.get("headers", []), (b"x-cpbl-season", value.encode("ascii"))]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_season)


def reset_for_test() -> None:
    """清掉行程狀態。產品程式不得呼叫。"""
    global _openings, _floor, _fallback_logged
    with _lock:
        _openings, _floor, _fallback_logged = {}, None, False
