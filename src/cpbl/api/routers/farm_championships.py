"""二軍歷年總冠軍（#471；唯讀）。口徑與刻意設計見 :mod:`cpbl.farm_championships`。

⛔ 與一軍冠軍分開：不讀 ``cpbl.championships`` 系列表，不影響 ``/api/v1/records/championships``
的一軍各年冠軍、球團排行與個人冠軍榜（驗收 7）。
"""

from __future__ import annotations

from fastapi import APIRouter

from cpbl import farm_championships as fc
from cpbl.api.response_cache import cached
from cpbl.db import conn

router = APIRouter()


@router.get("/api/v1/records/farm-championships")
@cached
def farm_championships() -> dict:
    """逐年二軍總冠軍：冠軍、對手、系列比數、封王場 box 來源、總教練（或待確認）、成員狀態。

    資料檔（2005–2026）以後的年份，正式庫 ``games`` 一有該年 F 系列且收官判定已決，即時列出；
    成員依該年 F box 列推導，沒有 box 列時為待確認；總教練一律待確認直到資料檔補上。"""
    with conn() as c:
        cur = c.cursor()
        return fc.public_payload(fc.collect(cur))
