"""賽季寫入 lane 的投打對戰（#478）：用已入庫的逐打席重算當年對戰，並更新生涯列。

每個賽別一筆交易；來源不完整或對不上時那個賽別不寫、保留舊值，下一輪再試。計算與寫入在 ``matchup_store``。
上次成功的場數和資料一起存在資料庫，不靠進度檔，所以寫完後才中斷也不會用到舊的場數。

資料庫錯誤（等鎖逾時、斷線）不在這裡接：和分項組一樣讓整輪失敗，已提交的賽別留著，下一輪重跑。
"""

from __future__ import annotations

from cpbl.db import conn
from cpbl.ingest import matchup_store as store
from cpbl.ingest.vps_derived import _finish, _need, _still_current, _transaction


def execute(run, year, anchor, expiry):
    """內容沒變的賽別不寫，也不記進這次的結果；有場次還在等官方完賽時仍會列出。"""
    output = {}
    for kind in store.KINDS:
        try:
            _still_current(expiry)
            item = _refresh(run, year, kind, anchor, expiry)
        except ValueError as error:
            if run.retain_lock:
                raise
            # 交易已回滾，舊值留著；其他賽別照常處理。
            item = {"state": "pending", "reason": str(error),
                    **({"games": error.problems} if isinstance(error, store.Held) else {})}
        output[kind] = item
        if item["state"] != "unchanged" or item["not_final"]:
            run.detail.setdefault("matchup_results", {})[kind] = item
    return output


def _refresh(run, year, kind, anchor, expiry):
    with conn() as c:
        _transaction(c)
        _need(store.base_fingerprint(c) == anchor, "matchups_career_base_changed")
        result = store.refresh_season(c, year, kind)
        if not result.pop("changed"):
            return {"state": "unchanged", "games": result["games"], "not_final": result["not_final"]}
        _still_current(expiry)
        _finish(run, c)
        return {"state": "verified", **result}
