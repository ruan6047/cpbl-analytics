"""單場賽前看點（#396）：讀已保存的版本，並列賽後實際結果。唯讀，不計算、不補做。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from cpbl.api.live_cache import get_public_live_snapshot
from cpbl.api.season import current_season
from cpbl.db import conn
from cpbl.pregame.view import read_pregame

router = APIRouter()


@router.get("/api/v1/games/{game_sno}/pregame")
def game_pregame(
    game_sno: int,
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A", pattern="^(A|C|E|D)$"),
) -> dict:
    """``current``＝這個比賽日的最新一版（沒有就是 null）、``earlier``＝其餘版本、``results``＝賽後實際結果。

    只有一軍例行賽 A 有看點（``applicable``）；資料表還沒建立或沒有原看點時照常回 200、``current`` 為 null。
    """
    with conn() as c:
        return read_pregame(c.cursor(), season, kind_code, game_sno,
                            live_snapshot=lambda: get_public_live_snapshot(season, kind_code, game_sno))
