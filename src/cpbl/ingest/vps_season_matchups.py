"""賽季寫入 lane 的投打對戰（#478）：用已入庫的逐打席重算當年對戰，並更新生涯列。

每個賽別一筆交易；來源不完整或對不上時那個賽別不寫、保留舊值，下一輪再試。計算與寫入在 ``matchup_store``。
"""

from __future__ import annotations

from cpbl.db import conn
from cpbl.ingest import matchup_store as store
from cpbl.ingest.vps_derived import _finish, _need, _still_current, _transaction


def execute(run, year, anchor, previous, expiry):
    """``previous``：賽別 → 上次成功時的已完賽場數。內容沒變的賽別不寫，也不記進這次的結果。"""
    output = {}
    for kind in store.KINDS:
        try:
            _still_current(expiry)
            item = _refresh(run, year, kind, anchor, previous.get(kind, 0), expiry)
        except ValueError as error:
            if run.retain_lock:
                raise
            # 交易已回滾，舊值留著；其他賽別照常處理。
            item = {"state": "pending", "reason": str(error),
                    **({"games": error.problems} if isinstance(error, store.Held) else {})}
        output[kind] = item
        if item["state"] != "unchanged":
            run.detail.setdefault("matchup_results", {})[kind] = item
    return output


def _refresh(run, year, kind, anchor, games_before, expiry):
    with conn() as c:
        _transaction(c)
        _need(store.base_fingerprint(c) == anchor, "matchups_career_base_changed")
        result = store.refresh_season(c, year, kind, games_before=games_before)
        if not result.pop("changed"):
            return {"state": "unchanged", "games": result["games"]}
        _still_current(expiry)
        _finish(run, c)
        return {"state": "verified", **result}
