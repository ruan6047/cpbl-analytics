"""FastAPI 服務：app 組裝。路由按領域拆在 routers/，共用工具在 helpers.py / rows.py。

/api/info 是主站 InfoPoller 每 5 分鐘輪詢的端點（routers/info.py，永不拋錯）。
API 唯讀契約：只提供 GET（tests/test_route_snapshot.py 守門）。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from cpbl import __version__, db
from cpbl.api import prewarm, response_cache
from cpbl.api.routers import (
    ability,
    daily,
    facts,
    farm_championships,
    games,
    info,
    leaders,
    outcome,
    people,
    players,
    playoffs,
    playoffs_comparison,
    playoffs_highlights,
    playoffs_roster,
    playoffs_watch,
    pregame,
    projections,
    recap,
    report,
    standings,
    teams,
    tracking,
    trend,
    umpires,
    venues,
)
from cpbl.api.season import SeasonHeaderMiddleware
from cpbl.api.timing import RequestTimingMiddleware, configure_access_log
from cpbl.config import settings


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """只在 uvicorn 起 app 時執行——這就是「API 行程」的界線（#353）。

    1. WP2：讀端逾時。⛔ 不放在 import 時：migrate／訓練／ingest CLI 也會 import cpbl 套件，
       它們合法地跑超過 statement_timeout（``tests/test_api_db_timeouts_353.py`` 守門）。
    2. WP3：``/api/info`` 快取預熱＋背景重算。預熱受 1 的逾時約束，不會無限期擋住 startup。
    3. #442 G2：唯讀端點回應快取的預熱＋背景刷新，跑在背景執行緒（不擋 startup、fail-open），
       依序執行、一次只借 1 條連線；見 ``cpbl.api.response_cache``／``cpbl.api.prewarm``。
    """
    db.configure_api_timeouts(
        pool_timeout_s=settings.api_db_pool_timeout_seconds,
        statement_timeout_ms=settings.api_db_statement_timeout_ms,
        lock_timeout_ms=settings.api_db_lock_timeout_ms,
    )
    await asyncio.to_thread(info.start_cache)
    response_cache.start(prewarm.jobs)
    try:
        yield
    finally:
        await asyncio.to_thread(response_cache.stop)
        await asyncio.to_thread(info.stop_cache)


app = FastAPI(title="Ruan's CPBL Lab API", version=__version__, lifespan=lifespan)

# 公開唯讀 API；dev 時前端跨埠(:3000→:4001)需 CORS。prod 同源(經 nginx)不受影響。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET"],
    allow_headers=["*"],
)
# 前端快取用它確認回應屬於哪一季（#490，cpbl.api.season）。
app.add_middleware(SeasonHeaderMiddleware)
# 最後加的 middleware 在最外層：計時涵蓋 CORS 與路由的全部處理時間（cpbl.api.timing）。
app.add_middleware(RequestTimingMiddleware)
# uvicorn 預設 logging 不會放行 cpbl.api.access 的 INFO；這裡給它 stdout handler，容器 CMD 關掉 uvicorn access log。
configure_access_log()

for _mod in (info, projections, leaders, outcome, standings, players, games, daily,
             ability, tracking, trend, teams, umpires, people, venues, recap, facts, report,
             playoffs, playoffs_watch, playoffs_comparison, playoffs_roster, playoffs_highlights,
             farm_championships, pregame):
    app.include_router(_mod.router)
