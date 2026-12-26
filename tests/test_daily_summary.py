"""首頁每日入口聚合契約（API-DAILY-SUMMARY1）。

邊界情境（休兵日、延賽、刷新落後、pending、unknown、source_error）以腳本化 cursor
餵假列驗證，不寫 DB（本卡 db_scope=read）；另有一組整合測試打本機真實 DB。
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from cpbl.api.main import app
from cpbl.api.routers import daily
from cpbl.api.routers.daily import refresh_status

_GAME_COLS = ["season", "kind_code", "game_sno", "game_date", "venue",
              "away_team_code", "away_team_name", "away_score",
              "home_team_code", "home_team_name", "home_score",
              "has_evidence", "official_final", "delay_kind", "orig_date"]
# cpbl.game_schedule_status_revisions 的查詢欄位（未定案場次的官方狀態）。
# `payload_hash` 是選列規則的最終決勝鍵（DATA-OFFICIAL-STATUS-TIEBREAK1）；假 cursor 的
# description 必須跟著真實投影走，否則這裡餵出來的列會少一個判定用得到的欄位。
_REVISION_COLS = ["year", "kind_code", "game_sno", "raw_present_status", "raw_game_result",
                  "raw_game_date", "payload_hash", "fetched_at", "last_seen_at"]
# cpbl.official_change_signals 未解決列（#268 D1，`cpbl.change_signals.UNRESOLVED_SQL` 的投影）。
_SIGNAL_COLS = ["year", "kind_code", "game_sno", "field", "official_value", "detected_at",
                "local_game_date"]
# 測試基準時鐘。**刻意是固定常數，不得取牆鐘**：受測碼有兩個日界——`_today_local()`＝
# 容器本地日（`as_of` 用）、`taipei_today(_now())`＝台北日（`today` 區塊用）。舊版這裡寫
# `date.today()`，等於讓假資料綁在「跑測試那台機器的時區」上：本機在台北時兩個日界重合、
# 永遠綠，UTC runner 在台北 00:00–08:00 兩者差一天、必定紅（一天紅 8 小時，見 #124 痛點）。
# 固定常數之後，測試在任何時區、任何牆鐘時刻都給同一個答案。
#
# 取 2026-08-07 14:00+08（＝UTC 06:00）：季中有比賽的日子，且**刻意落在台北日界窗外**，
# 讓「一般情境」與「日界窗內」分屬兩組明示的 case（窗內由 `now=`／`today_local=` 明著注入，
# 見 test_today_block_uses_taipei_day_when_container_clock_is_utc）。
_TODAY = date(2026, 8, 7)
_NOW = datetime(2026, 8, 7, 6, 0, tzinfo=UTC)


def _revision(sno: int, present: int, result: str, day: date, *, kind: str = "A",
              seen: datetime | None = None, payload_hash: str | None = None) -> tuple:
    """一列 cpbl.game_schedule_status_revisions。

    `payload_hash` 預設由該列內容決定：真實資料裡它就是整筆 raw entry 的 SHA-256，同內容
    同雜湊、異內容異雜湊。寫死成同一個常數會讓「打平時靠雜湊收尾」這件事在測試裡失真。
    """
    stamp = seen or datetime(2026, 7, 20, 2, 10, tzinfo=UTC)
    return (2026, kind, sno, present, result, day,
            payload_hash or f"{abs(hash((kind, sno, present, result, day))):064x}"[:64],
            stamp, stamp)


def _game(sno: int, day: date, *, home: int | None = None, away: int | None = None,
          kind: str = "A", delay: str | None = None, orig: date | None = None,
          evidence: bool = False, official_final: bool = False) -> tuple:
    """一列 cpbl.games（投影同 `daily._GAME_COLUMNS`）。

    比分不給＝DB 裡的 0–0 佔位。**完成與否由受測碼自己用 `is_completed_game` 算**，
    所以這裡不再餵「已完成」旗標——舊版第 12 欄是 `has_score`（`home is not None`），
    等於測試自己先替受測碼下了一半的判定；現在餵的是 `has_evidence`，是判準的**輸入
    事實**（`cpbl.game_completion_evidence` 有沒有這一場），不是結論。

    `evidence=True` ＋ 不給比分＝**真和局**：0:0 但有官方 box 取證。全庫 5 場。
    `official_final=True` ＋ 不給比分＝官方排程 final 的 0:0（#213，如 2026/D/234）。
    """
    return (2026, kind, sno, day, "洲際", "ADD011", "統一7-ELEVEn獅", away or 0,
            "ACN011", "中信兄弟", home or 0, evidence, official_final, delay, orig)


class _Cursor:
    """腳本化 cursor：依 execute 出現順序回下一組 (description, rows)。

    refresh_log 那一輪允許以 Exception 代替 rows，模擬缺表 → source_error。
    """

    def __init__(self, script: list):
        self._script = list(script)
        self.description = None
        self._rows: list[tuple] = []
        self.queries: list[str] = []

    def execute(self, sql, params=None):
        self.queries.append(" ".join(str(sql).split()))
        cols, rows = self._script.pop(0)
        if isinstance(rows, Exception):
            raise rows
        self.description = [(name,) for name in cols]
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class _Conn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _snapshot(sno: int, phase: str, *, away: int = 0, home: int = 0, inning: int | None = None,
              half: str = "2", outs: int | None = None, bases: tuple[bool, bool, bool] = (),
              events: int = 0, fetched_at: datetime | None = None,
              freshness: str = "fresh", source_status: str = "ok",
              decisions: dict | None = None, starts_at: str | None = None) -> dict:
    """一份 canonical live snapshot（`live_cache.public_snapshot` 之後的公開形狀）。"""
    first, second, third = (bases or (False, False, False))
    log = [{"OutCnt": outs, "FirstBase": "王一" if first else None,
            "SecondBase": "李二" if second else None, "ThirdBase": "張三" if third else None}]
    return {
        "game_id": f"2026-A-{sno}", "game_sno": sno, "kind_code": "A",
        "phase": phase, "raw_status": phase.upper(),
        "starts_at": starts_at or f"2026-08-07T18:{35 if sno % 2 else 5:02d}:00+08:00",
        "inning": inning if inning is not None else 1,
        "half": half,
        "away": {"score": away}, "home": {"score": home},
        "livelog": log if events else [],
        "event_count": events,
        "freshness": freshness,
        "stale_after_seconds": 45 if phase == "live" else (None if phase == "final" else 1200),
        "source_status": source_status,
        # **刻意用真實牆鐘、不是 `_NOW`**：snapshot 的年齡由 `live_view` 拿
        # `now or datetime.now(UTC)` 去減（daily.py:214），而 `_today_block` 呼叫它時沒有
        # 傳 now（daily.py:399）——也就是這一格讀的是真實時鐘，且**不經過可注入的
        # `_now()`**。本卡不得改 src/，所以測試這邊必須跟著它錨在同一個時鐘，否則
        # 固定基準日會被算成 6 天前 → interrupt 變 blackout。
        # 這不會把時區缺陷帶回來：`datetime.now(UTC)` 是 aware UTC，量的是「相對年齡」，
        # 與容器 TZ 無關（本卡要殺的是 `date.today()` 那種**本地日**依賴）。
        # live_view 讀不到注入時鐘一事已寫進交付報告，交 PM 併入時間語意契約後續批次。
        "source": {"fetched_at": (fetched_at or datetime.now(UTC)).isoformat()},
        "decisions": decisions,
    }


def _run(monkeypatch, script, *, artifact=None, query="", snapshots=None,
         now=_NOW, today_local=_TODAY, closure=None) -> tuple[dict, _Cursor]:
    cursor = _Cursor(script)
    monkeypatch.setattr(daily, "conn", lambda: _Conn(cursor))
    # #391：收官判定另開唯讀交易；腳本化測試一律注入（預設 None＝讀不到＝舊行為），不得碰本機 DB。
    monkeypatch.setattr(daily, "_season_closure", lambda season: closure)
    # 時鐘與容器本地日**一律注入**（預設 `_NOW`／`_TODAY`），不是「有給才注入」：
    # 受測碼讀兩個不同日界，任何一個漏注入就等於把該日界綁回跑測試那台機器的時區，
    # 於是同一份程式在台北綠、在 UTC runner 的台北凌晨紅。要測日界窗內就明著把
    # `now=`／`today_local=` 傳成分岔的一組（見 test_today_block_uses_taipei_day_...）。
    monkeypatch.setattr(daily, "_now", lambda: now)
    monkeypatch.setattr(daily, "_today_local", lambda: today_local)
    # 契約測試一律與本機 Redis 隔離：`snapshots=None`＝未設定 REDIS_URL（本機／CI 預設），
    # 要驗即時態就明著給一組假 snapshot。開發者本機恰好有 Redis 時測試不得跟著變。
    monkeypatch.setattr(daily.settings, "redis_url",
                        "redis://test/0" if snapshots is not None else None)
    monkeypatch.setattr(daily, "get_public_live_snapshot",
                        lambda season, kind, sno: (snapshots or {}).get(sno))
    monkeypatch.setattr(daily, "_pregame_source",
                        lambda: artifact or (None, {"status": "unavailable",
                                                    "reason": "測試未載入 artifact",
                                                    "fault": "artifact_missing",
                                                    "serving_version": None,
                                                    "backtest_version": None,
                                                    "backtest_deployable": None,
                                                    "trained_through": None, "signals": None}))
    response = TestClient(app).get(f"/api/v1/daily/summary{query}")
    assert response.status_code == 200
    return response.json(), cursor


def _script(*, latest: date | None, next_day: date | None, scoped: int, games: list[tuple],
            unresolved: list[tuple] | None = None, revisions: list[tuple] | object = None,
            refresh=("ok",), signals: list[tuple] | object = ()) -> list:
    refresh_rows: object
    if refresh == ("ok",):
        # 相對**注入的**基準時刻，不是牆鐘：freshness 由受測碼拿 `_now()` 去減，
        # 兩邊必須錨在同一個時刻，否則固定基準日會被真實牆鐘算成 stale。
        refresh_rows = [(_NOW - timedelta(hours=2), True, "recent-games")]
    else:
        refresh_rows = refresh
    script = [
        (["latest", "next", "scoped"], [(latest, next_day, scoped)]),
        (_GAME_COLS, games),
        (_GAME_COLS, unresolved or []),
    ]
    # 官方狀態查詢**只在有未定案場次時才發生**（見 `_unresolved_statuses`）；沒有未定案場次
    # 卻在腳本裡放這一輪，會讓後面的 refresh_log 讀到錯的那一組，測試就測不到它想測的東西。
    if unresolved:
        script.append((_REVISION_COLS, revisions if revisions is not None else []))
    script.append((["refreshed_at", "ok", "scope"], refresh_rows))
    # #268 D1：範圍含 E／C 時最後一支是官方異動訊號（二軍範圍不查，這一輪留著也不會被讀到）。
    script.append((_SIGNAL_COLS, signals))
    return script


# --- 純函式：refresh 狀態字彙 -------------------------------------------------

def test_refresh_status_without_any_log_is_unknown_not_fresh():
    """**紅線**：沒有刷新紀錄＝沒有證據，必須 fail closed 為 unknown，不得預設新鮮。"""
    assert refresh_status(None, None, _NOW) == ("unknown", None)


def test_refresh_status_marks_failed_run_even_when_recent():
    status, hours = refresh_status(_NOW - timedelta(hours=1), False, _NOW)
    assert status == "failed"
    assert hours == 1.0


def test_an_old_marker_says_nothing_about_the_data():
    """#477：標記已經沒有人寫。舊的成功標記不代表資料落後，也不代表資料是新的。"""
    assert refresh_status(_NOW - timedelta(hours=23), True, _NOW)[0] == "fresh"
    assert refresh_status(_NOW - timedelta(hours=25), True, _NOW) == ("unknown", 25.0)


# --- 契約：語意紅線 -----------------------------------------------------------

def test_unplayed_games_never_report_zero_zero(monkeypatch):
    """**紅線**：未開打場次的比分必須是 null。DB 的 0–0 是佔位，不是賽果。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=4), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=2, away=1),
               _game(2, _TODAY + timedelta(days=4))],
    ))

    played = body["latest_game_day"]["games"][0]
    upcoming = body["next_slate"]["games"][0]
    assert (played["home_score"], played["away_score"], played["completed"]) == (2, 1, True)
    assert upcoming["home_score"] is None and upcoming["away_score"] is None
    assert upcoming["completed"] is False


def test_rest_day_keeps_latest_result_and_reports_distance(monkeypatch):
    """休兵日：不是「今天沒比賽」的空白，而是最近比賽日 + 幾天後的下一批。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=4), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=5, away=3),
               _game(2, _TODAY + timedelta(days=4))],
    ))

    assert body["latest_game_day"]["game_date"] == (_TODAY - timedelta(days=1)).isoformat()
    assert body["next_slate"]["days_from_as_of"] == 4
    assert body["availability"]["schedule"]["status"] == "available"
    assert body["availability"]["results"]["status"] == "available"


def test_postponed_game_moved_forward_is_a_scheduled_game_not_a_result(monkeypatch):
    """延賽：官網把場次改到新日期並保留 orig_date；它屬於下一批賽事，比分仍是 null。"""
    new_day = _TODAY + timedelta(days=7)
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=2), next_day=new_day, scoped=2,
        games=[_game(1, _TODAY - timedelta(days=2), home=1, away=0),
               _game(2, new_day, delay="延賽", orig=_TODAY - timedelta(days=30))],
    ))

    game = body["next_slate"]["games"][0]
    assert game["delay_kind"] == "延賽"
    assert game["orig_date"] == (_TODAY - timedelta(days=30)).isoformat()
    assert game["home_score"] is None


def test_future_dated_game_with_a_score_is_never_the_latest_game_day(monkeypatch):
    """**紅線**：二軍保留賽在 cpbl.games 帶著比分卻排在未來的補賽時段（全史 4 筆，
    如 D#117 game_date=2026-08-30／orig_date=2026-06-14）。只看「比分 > 0」會讓
    最近比賽日跳到未來；日期不在未來才是可證明的判準。"""
    suspended = _TODAY + timedelta(days=44)
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=suspended, scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=2, away=1),
               _game(2, suspended, home=1, away=4, kind="D", delay="保留",
                     orig=_TODAY - timedelta(days=33))],
    ))

    assert body["latest_game_day"]["game_date"] < body["scope"]["as_of"]
    held = body["next_slate"]["games"][0]
    assert held["completed"] is False
    assert held["home_score"] is None and held["away_score"] is None
    assert held["delay_kind"] == "保留"


def _unresolved_body(monkeypatch, revisions, *, delay: str | None = "延賽"):
    """一場過去日期仍 0–0 的未定案場次（A#3），官方排程列由呼叫端指定。"""
    stale_day = _TODAY - timedelta(days=3)
    body, cursor = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=3,
        games=[_game(1, _TODAY - timedelta(days=1), home=4, away=2),
               _game(2, _TODAY + timedelta(days=1))],
        unresolved=[_game(3, stale_day, delay=delay)],
        revisions=revisions,
    ))
    return body, cursor, stale_day


def test_unresolved_past_game_is_not_silently_dropped(monkeypatch):
    """過去日期仍 0–0 → 必須列為 fail-fast 訊號，且不得混進最近比賽日的賽果。"""
    body, _, _ = _unresolved_body(monkeypatch, [])

    unresolved = body["freshness"]["unresolved_games"]
    assert len(unresolved) == 1
    assert unresolved[0]["home_score"] is None
    assert [g["game_sno"] for g in body["latest_game_day"]["games"]] == [1]


def test_unresolved_never_contains_a_game_it_also_calls_completed(monkeypatch):
    """`unresolved_games` 與 `completed` 不得自相矛盾（DAILY-MIXED-DAY-UX1 第 8 項的連帶）。

    未定案查詢的 SQL 側只撈得到「比分為 0」的候選——它便宜、但**不是判準**。真和局
    （0:0 有取證）會落進這個候選集，若不再過濾一次，同一列會既是「仍無賽果」又是
    `completed: true`。這裡餵兩場過去日期的 0:0，只有一場有證據，斷言它被濾掉。

    這一格今天在真實資料上是空的（5 場真和局最近一場 2025-08-01，落在 30 天窗外），
    所以只有腳本化 cursor 測得到——真跑本機 DB 會恆綠而測不出東西。
    """
    stale_day = _TODAY - timedelta(days=3)
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=None, scoped=3,
        games=[_game(1, _TODAY - timedelta(days=1), home=4, away=2)],
        unresolved=[_game(8, stale_day, evidence=True),   # 真和局：0:0 但有取證
                    _game(9, stale_day)],                 # 真的沒有賽果
        revisions=[],
    ))

    unresolved = body["freshness"]["unresolved_games"]
    assert [g["game_sno"] for g in unresolved] == [9]
    assert all(g["completed"] is False for g in unresolved), \
        "被列為未定案的場次不得同時宣稱已完成"


def test_evidence_backed_tie_is_a_result_not_a_pending_game(monkeypatch):
    """0:0 有取證＝真和局：算完成場、比分照送 0，**不得**被清成 null。

    這是第 8 項的痛點在端點層的樣子——改判準之前，這一場會與旁邊的延賽場長得一模一樣
    （`completed: false`、比分 null），於是前端把一場打完的和局畫成「無賽果紀錄」。
    """
    day = _TODAY - timedelta(days=1)
    body, _ = _run(monkeypatch, _script(
        latest=day, next_day=None, scoped=2,
        games=[_game(1, day, home=4, away=2), _game(2, day, evidence=True)],
    ))

    tie = next(g for g in body["latest_game_day"]["games"] if g["game_sno"] == 2)
    assert tie["completed"] is True
    assert (tie["home_score"], tie["away_score"]) == (0, 0)


def test_official_final_scoreless_game_is_a_result(monkeypatch):
    """#213：0:0 且官方排程 final（2026/D/234 形狀，無證據列）＝完成場、比分照送 0；
    同日 0:0 非 final 者仍待判讀。對齊 `_DONE_AS_OF` 的官方 final 分支，免得該日被選為
    最近比賽日、場次卻標成無賽果。"""
    day = _TODAY - timedelta(days=1)
    body, _ = _run(monkeypatch, _script(
        latest=day, next_day=None, scoped=2,
        games=[_game(234, day, kind="D", official_final=True), _game(9, day, kind="D")],
    ))

    games = {g["game_sno"]: g for g in body["latest_game_day"]["games"]}
    assert games[234]["completed"] is True
    assert (games[234]["home_score"], games[234]["away_score"]) == (0, 0)
    assert "official_final" not in games[234]
    assert games[9]["completed"] is False


def test_scoreless_game_without_evidence_stays_pending(monkeypatch):
    """0:0 **無**證據＝隔離為待判讀：不算完成場，比分必須是 null。

    與上一條成對——少了這一條，把 `has_evidence` 直接當 `completed` 用（或索性讓
    0:0 一律完成）也會過。全庫 288 場 0:0 中只有 5 場為真，多數路徑是這一條。
    """
    day = _TODAY - timedelta(days=1)
    body, _ = _run(monkeypatch, _script(
        latest=day, next_day=None, scoped=2,
        games=[_game(1, day, home=4, away=2), _game(2, day)],
    ))

    pending = next(g for g in body["latest_game_day"]["games"] if g["game_sno"] == 2)
    assert pending["completed"] is False
    assert pending["home_score"] is None and pending["away_score"] is None


def test_unresolved_game_reports_the_official_status_not_a_hardcoded_unknown(monkeypatch):
    """**本卡的串接義務**：`cpbl.games` 只看得到 0–0，分不出「官方已宣告延賽」與「我們刷新
    落後」。這一格改讀官方排程狀態後才分得開——A#254／255（2026-08-09 實測 `(1,'1')`、
    `delay_kind='延賽'`）是 postponed，沒有人需要做事。"""
    stale_day = _TODAY - timedelta(days=3)
    body, _, _ = _unresolved_body(
        monkeypatch, [_revision(3, 1, "1", stale_day)])

    assert body["freshness"]["unresolved_games"][0]["status"] == "postponed"


def test_officially_final_but_still_zero_zero_is_the_one_that_needs_a_human(monkeypatch):
    """`final`＝官方說打完了、我們卻還是 0–0，這是唯一真的刷新落後的一格。它必須與
    postponed／reserved 分開，否則長期非零、然後沒有人再看它。"""
    stale_day = _TODAY - timedelta(days=3)
    body, _, _ = _unresolved_body(
        monkeypatch, [_revision(3, 1, "0", stale_day)], delay=None)

    assert body["freshness"]["unresolved_games"][0]["status"] == "final"


def test_unresolved_status_falls_closed_when_official_rows_are_absent(monkeypatch):
    """查得到表但那一場沒有排程列 → unknown，不猜。"""
    body, _, _ = _unresolved_body(monkeypatch, [])

    assert body["freshness"]["unresolved_games"][0]["status"] == "unknown"


def test_unresolved_status_survives_a_missing_revisions_table(monkeypatch):
    """表尚未 migrate／權限不足時整批退回 unknown，首頁照常回 200——同 `_last_refresh`
    的立場：缺證據就別宣稱，但也別讓首頁掛掉。"""
    body, _, _ = _unresolved_body(monkeypatch, RuntimeError("relation does not exist"))

    assert body["freshness"]["unresolved_games"][0]["status"] == "unknown"


def test_official_status_is_not_queried_when_nothing_is_unresolved(monkeypatch):
    """常態（0 筆未定案）不得多花一次查詢。腳本裡沒有那一輪，多查就會讀到 refresh_log
    的那一組而使 `last_refresh` 失真——這個斷言直接檢查送出的 SQL。"""
    _, cursor = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=4, away=2)],
    ))

    # 完成場判準本身含官方 final 子查詢（#213），那不是另一次查詢，先剔除再檢查。
    from cpbl.completion import official_final_sql

    def _strip(q: str) -> str:
        return q.replace(official_final_sql("games"), "").replace(official_final_sql("g"), "")

    assert not [q for q in cursor.queries if "game_schedule_status_revisions" in _strip(q)]


def test_daily_and_game_status_share_one_official_verdict(monkeypatch):
    """daily 與 games 必須用**同一份**判定。同一組排程列餵進兩條路徑，結論不得分歧——
    分歧就等於同一場比賽在首頁與單場頁有兩種官方狀態。"""
    from cpbl.api.routers.games import _build_game_status

    stale_day = _TODAY - timedelta(days=3)
    for present, result in ((1, "0"), (1, ""), (1, "1"), (1, "2"), (0, "1"), (0, "9")):
        rows = [_revision(3, present, result, stale_day)]
        body, _, _ = _unresolved_body(monkeypatch, rows)
        from_daily = body["freshness"]["unresolved_games"][0]["status"]
        from_games = _build_game_status(
            [dict(zip(_REVISION_COLS, rows[0], strict=True))], {},
        )["official_game_status"]["status"]

        assert from_daily == from_games, f"({present}, {result!r}) 兩側判定分歧"


def test_refresh_log_missing_table_degrades_to_source_error(monkeypatch):
    """refresh_log 尚未 migrate：freshness 顯示 source_error，賽事資料照常回傳。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=3, away=2),
               _game(2, _TODAY + timedelta(days=1))],
        refresh=RuntimeError("relation cpbl.refresh_log does not exist"),
    ))

    assert body["freshness"]["last_refresh"]["status"] == "source_error"
    assert body["freshness"]["last_refresh"]["at"] is None
    assert body["latest_game_day"]["games"]


def test_never_refreshed_is_unknown_and_does_not_claim_freshness(monkeypatch):
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=None, scoped=1,
        games=[_game(1, _TODAY - timedelta(days=1), home=3, away=2)],
        refresh=[],
    ))

    assert body["freshness"]["last_refresh"]["status"] == "unknown"


# --- 契約：availability 正交 --------------------------------------------------

def test_availability_axes_are_independent(monkeypatch):
    """賽程／結果／賽前模型各自有 status 與 reason，不共用同一句文案。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
    ))

    availability = body["availability"]
    assert set(availability) == {"schedule", "results", "pregame_model"}
    assert availability["schedule"]["status"] == "available"
    # 模型層級狀態用 serving 字彙（serving_current／serving_previous／unavailable）；
    # 逐場欄位另有自己的字彙，兩者刻意不共用（ML-OUTCOME-SIMPLE-LEAK2 紅線 5）。
    assert availability["pregame_model"]["status"] == "unavailable"
    assert availability["pregame_model"]["fault"] == "artifact_missing"
    assert availability["pregame_model"]["reason"]


def test_season_complete_is_distinct_from_missing_schedule(monkeypatch):
    """有賽程但沒有未來場次＝球季結束，與「查不到賽程」必須是不同的 status。"""
    done, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=None, scoped=140,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0)],
    ))
    empty, _ = _run(monkeypatch, _script(latest=None, next_day=None, scoped=0, games=[]))

    assert done["availability"]["schedule"]["status"] == "season_complete"
    assert done["next_slate"] is None
    assert empty["availability"]["schedule"]["status"] == "source_missing"
    assert empty["availability"]["results"]["status"] == "source_missing"
    assert empty["latest_game_day"] is None


def test_preseason_reports_not_started_instead_of_empty(monkeypatch):
    body, _ = _run(monkeypatch, _script(
        latest=None, next_day=_TODAY + timedelta(days=2), scoped=120,
        games=[_game(1, _TODAY + timedelta(days=2))],
    ))

    assert body["availability"]["results"]["status"] == "not_started"
    assert body["latest_game_day"] is None
    assert body["next_slate"]["games"]


# --- 契約：賽前模型不阻塞賽程 -------------------------------------------------

def _fake_artifact(monkeypatch, rows):
    """假 artifact：model.predict 回固定機率；load_outcome_rows 回指定的 game_features 列。"""
    class _Model:
        def predict(self, rows):
            return [0.25 + 0.1 * index for index in range(len(rows))]

    monkeypatch.setattr(daily, "load_outcome_rows", lambda completed_only=True: rows)
    return {"trained_through": 2025, "signals": {"strength": "winrate_diff",
                                                 "suppression": "starter_era_diff"},
            "model": _Model()}


def test_pregame_matches_games_by_season_and_sno_only(monkeypatch):
    """**紅線**：game_features 只有一軍例行賽，(season, game_sno) 才是唯一鍵。
    同號的二軍場次不得吃到一軍的機率。"""
    OutcomeRow = pytest.importorskip("cpbl.models.outcome_simple").OutcomeRow
    rows = [OutcomeRow(season=2026, game_date=_TODAY, home_win=0,
                       features={"winrate_diff": 0.1, "starter_era_diff": -0.5},
                       game_sno=211, home="中信兄弟", away="統一7-ELEVEn獅")]
    artifact = _fake_artifact(monkeypatch, rows)

    result = daily._pregame_by_game(artifact, [
        {"season": 2026, "game_sno": 211, "kind_code": "A"},
        {"season": 2026, "game_sno": 211, "kind_code": "D"},  # 同號二軍場次
    ])

    assert set(result) == {(2026, 211)}
    assert result[(2026, 211)]["home_win_probability"] == 0.25


def test_pregame_signal_direction_follows_model_orientation(monkeypatch):
    """訊號方向由模型的 ORIENT 決定：ERA 差是越低越有利主隊，不可一律「高＝好」。"""
    OutcomeRow = pytest.importorskip("cpbl.models.outcome_simple").OutcomeRow
    rows = [OutcomeRow(season=2026, game_date=_TODAY, home_win=0,
                       features={"winrate_diff": 0.1, "starter_era_diff": -0.5},
                       game_sno=211, home="中信兄弟", away="統一7-ELEVEn獅")]
    artifact = _fake_artifact(monkeypatch, rows)

    signals = daily._pregame_by_game(
        artifact, [{"season": 2026, "game_sno": 211, "kind_code": "A"}])[(2026, 211)]["signals"]

    assert signals["strength"] == {"key": "winrate_diff", "raw": 0.1,
                                   "direction": "higher_favors_home"}
    assert signals["suppression"]["direction"] == "lower_favors_home"


def test_missing_artifact_still_returns_schedule_without_fake_probability(monkeypatch):
    """**紅線**：模型缺席時回賽程，pregame 為 artifact_missing，且不補 50% 假數字。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
    ))

    pregame = body["next_slate"]["games"][0]["pregame"]
    assert pregame["status"] == "artifact_missing"
    assert pregame["home_win_probability"] is None


def test_postseason_game_is_unsupported_by_the_regular_season_model(monkeypatch):
    """game_features 只有一軍例行賽；季後賽場次必須說 unsupported，不可外插。"""
    artifact = ({"trained_through": 2025, "signals": {"strength": "winrate_diff"}, "model": None},
                {"status": "available", "reason": None, "trained_through": 2025,
                 "signals": {"strength": "winrate_diff"}})
    monkeypatch.setattr(daily, "_pregame_by_game", lambda *_: {})
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1), kind="C")],
    ), artifact=artifact)

    assert body["next_slate"]["games"][0]["pregame"]["status"] == "unsupported"


def test_game_without_features_is_no_features_not_fifty_percent(monkeypatch):
    artifact = ({"trained_through": 2025, "signals": {"strength": "winrate_diff"}, "model": None},
                {"status": "available", "reason": None, "trained_through": 2025,
                 "signals": {"strength": "winrate_diff"}})
    monkeypatch.setattr(daily, "_pregame_by_game", lambda *_: {})
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
    ), artifact=artifact)

    pregame = body["next_slate"]["games"][0]["pregame"]
    assert pregame["status"] == "no_features"
    assert pregame["home_win_probability"] is None


def test_home_payload_never_exposes_model_interval(monkeypatch):
    """§5.1：區間不進首頁（退到賽事頁／方法頁，且固定稱模型敏感度區間）。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
    ))

    assert "interval" not in repr(body)


# --- 契約：今日賽事三態（UX-HOME-LIVE-STRIP1）---------------------------------
#
# 十種情境的後端側；呈現端的擇一渲染、兩階降級與輪詢節奏在
# `web/src/lib/daily-summary.test.ts`（同一份 payload 形狀）。


def _today_script(games: list[tuple], *, latest=None, next_day=None) -> list:
    """今天有場次的一組腳本；latest 預設昨天、next 預設今天。"""
    return _script(
        latest=latest if latest is not None else _TODAY - timedelta(days=1),
        next_day=next_day if next_day is not None else _TODAY,
        scoped=len(games) + 1,
        games=[_game(90, _TODAY - timedelta(days=1), home=4, away=2), *games],
    )


def test_rest_day_has_no_today_block_at_all(monkeypatch):
    """情境 1｜今天無場次：`today` 必須是 None，不得回空陣列。

    空陣列會被呈現端讀成「有今日賽事區塊、只是沒有比賽」＝驗收條件禁止的空容器。
    """
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=3), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=2, away=1),
               _game(2, _TODAY + timedelta(days=3))],
    ), snapshots={})

    assert body["today"] is None


def test_today_before_lineup_is_not_started(monkeypatch):
    """情境 2｜賽前（未達 lineup）：`started` 為假，主位仍該留在上一個比賽日。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                   snapshots={247: _snapshot(247, "scheduled"),
                              248: _snapshot(248, "probable_announced")})

    assert body["today"]["started"] is False
    assert [g["live"]["phase"] for g in body["today"]["games"]] == \
        ["scheduled", "probable_announced"]


def test_single_lineup_announcement_flips_the_day_boundary(monkeypatch):
    """情境 3｜任一場 lineup_announced 觸發切換。**單邊打線公布即算**——worker 的
    `_phase` 已把「任一隊 lineup availability ≠ not_announced」判為 lineup_announced，
    這裡不再加第二套判準。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                   snapshots={247: _snapshot(247, "scheduled"),
                              248: _snapshot(248, "lineup_announced")})

    assert body["today"]["started"] is True


def test_live_game_exposes_only_the_facts_the_card_shows(monkeypatch):
    """情境 4｜單場 live：局數／比分／壘包／出局數／最後更新齊備，且**沒有任何 WP 欄位**、
    沒有逐球與球數。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY)]),
                   snapshots={247: _snapshot(247, "live", away=3, home=4, inning=5,
                                             half="2", outs=1, bases=(True, False, True),
                                             events=180)})

    live = body["today"]["games"][0]["live"]
    assert (live["inning"], live["half"], live["outs"]) == (5, "2", 1)
    assert live["bases"] == {"first": True, "second": False, "third": True}
    assert (live["away_score"], live["home_score"]) == (3, 4)
    assert live["fetched_at"] and live["freshness"] == "fresh"
    assert live["stale_after_seconds"] == 45
    assert live["interrupt"] == "none"
    # **紅線**：本卡不得引入任何 WP／WPA／leverage 欄位（場中 WP 修復是另一張卡）。
    for banned in ("wp", "wpa", "leverage", "win_prob", "ball_cnt", "strike_cnt", "livelog"):
        assert banned not in live, f"live view 不得帶 {banned}"


def test_three_concurrent_live_games_are_all_returned(monkeypatch):
    """情境 5｜三場 live：聯盟結構上限就是 3，全部回傳，不截斷、不摺疊。"""
    games = [_game(sno, _TODAY) for sno in (247, 248, 249)]
    body, _ = _run(monkeypatch, _today_script(games), snapshots={
        sno: _snapshot(sno, "live", away=1, home=2, inning=3, outs=0, events=60)
        for sno in (247, 248, 249)
    })

    assert [g["game_sno"] for g in body["today"]["games"]] == [247, 248, 249]
    assert body["today"]["live_source"] == {"status": "ok", "reason": None,
                                            "snapshots": 3, "games": 3}


def test_unstarted_game_placeholder_inning_is_never_reported(monkeypatch):
    """**紅線**：worker 對未開打場次仍回 `inning=1`，只判 truthy 會讓首頁顯示「▲ 1 局」。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY)]),
                   snapshots={247: _snapshot(247, "lineup_announced", inning=1, events=0)})

    live = body["today"]["games"][0]["live"]
    assert live["inning"] is None and live["half"] is None
    assert live["bases"] is None and live["outs"] is None


def test_final_game_carries_official_decisions_the_same_night(monkeypatch):
    """情境 9｜final 當晚：官方 MVP／勝投直接來自 snapshot `decisions`，不等隔日爬蟲。"""
    decisions = {"winning_pitcher": {"player_id": "AAA", "name": "投手甲"},
                 "losing_pitcher": None, "closer": None,
                 "mvp": {"player_id": "BBB", "name": "打者乙", "yearly_count": 3}}
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY)]),
                   snapshots={247: _snapshot(247, "final", away=2, home=6, inning=9,
                                             events=300, freshness="final",
                                             decisions=decisions)})

    game = body["today"]["games"][0]
    assert body["today"]["started"] is True
    assert game["live"]["decisions"]["mvp"]["name"] == "打者乙"
    assert (game["live"]["away_score"], game["live"]["home_score"]) == (2, 6)
    # DB 仍是 0–0（隔日爬蟲才補），比分只能來自 snapshot——這正是 16 小時盲區的修法。
    assert game["completed"] is False and game["home_score"] is None


def test_started_games_lose_the_pregame_field_entirely(monkeypatch):
    """**紅線**（fail closed）：已開打場次連 `pregame` 欄位都不存在，呈現端沒有素材
    可以把賽前勝率畫回一場 5 局下的比賽旁邊。

    同時釘住日界線與「已開打」是**兩個**判準：`lineup_announced` 會把主區塊移到今天，
    但那一場仍是賽前態，賽前卡必須留著。"""
    artifact = ({"trained_through": 2025, "signals": {"strength": "winrate_diff"}, "model": None},
                {"status": "serving_current", "reason": None, "trained_through": 2025,
                 "signals": {"strength": "winrate_diff"}, "degradation": None})
    monkeypatch.setattr(daily, "_pregame_by_game", lambda *_: {})
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY),
                                              _game(249, _TODAY)]),
                   artifact=artifact,
                   snapshots={247: _snapshot(247, "live", inning=5, events=99),
                              248: _snapshot(248, "lineup_announced"),
                              249: _snapshot(249, "final", away=1, home=0, events=280)})

    underway, upcoming, done = body["today"]["games"]
    assert "pregame" not in underway
    assert "pregame" not in done
    assert upcoming["pregame"]["status"] == "no_features"
    assert body["today"]["started"] is True


def test_reserved_game_is_started_and_loses_its_pregame_probability(monkeypatch):
    """裁定 1｜保留賽＝**已開賽後中止**（GLOSSARY：官網 GameResult=2），與延賽不同。

    兩個後果：(a) 那是今天發生的事，日界線該切到今天；(b) 它已經開打，賽前機率必須跟
    live／final 一樣被收掉——一場 3:2 中止的比賽旁邊掛賽前勝率是同一個誤導的另一種樣子。
    """
    artifact = ({"trained_through": 2025, "signals": {"strength": "winrate_diff"}, "model": None},
                {"status": "serving_current", "reason": None, "trained_through": 2025,
                 "signals": {"strength": "winrate_diff"}, "degradation": None})
    monkeypatch.setattr(daily, "_pregame_by_game", lambda *_: {})
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                   artifact=artifact,
                   snapshots={247: _snapshot(247, "reserved", away=3, home=2, inning=5,
                                             events=140),
                              248: _snapshot(248, "postponed")})

    reserved, postponed = body["today"]["games"]
    assert body["today"]["started"] is True, "保留賽是今天發生的事，主區塊該切過來"
    assert "pregame" not in reserved
    assert (reserved["live"]["away_score"], reserved["live"]["home_score"]) == (3, 2)
    # 延賽根本沒開打：不觸發日界線，賽前欄位照掛（呈現端自己不畫）。
    assert postponed["live"]["phase"] == "postponed"
    assert postponed["pregame"]["status"] == "no_features"


def test_postponed_alone_does_not_move_the_main_block(monkeypatch):
    """全場延賽的日子沒有任何新賽況可看，主位必須留在上一個比賽日。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                   snapshots={247: _snapshot(247, "postponed"),
                              248: _snapshot(248, "postponed")})

    assert body["today"]["started"] is False


def test_worker_unavailable_degrades_silently_and_signals_the_maintainer(monkeypatch):
    """情境 8｜worker 不可用：`started` 為假（訪客面因此退回純日期版面），
    `live_source` 留給維護者訊號，且**不宣稱** Redis 或 worker 壞掉——API 這一側
    分不出「Redis 不通」「worker 沒跑」「不在抓取窗口」，講死任何一個都超出證據。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                   snapshots={})

    today = body["today"]
    assert today["started"] is False
    assert today["live_source"]["status"] == "unavailable"
    assert today["live_source"]["snapshots"] == 0
    assert today["live_source"]["games"] == 2
    assert all(g["live"] is None for g in today["games"])


def test_partial_snapshots_are_reported_as_partial_not_ok(monkeypatch):
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                   snapshots={247: _snapshot(247, "live", inning=2, events=30)})

    assert body["today"]["live_source"]["status"] == "partial"


def test_live_source_disabled_when_redis_not_configured(monkeypatch):
    """本機／CI 預設沒有 REDIS_URL。這與「有設定但拿不到資料」是不同的狀態，
    判別碼不得共用（blueprint §8.1：不同語意不共用同一句空態）。"""
    body, _ = _run(monkeypatch, _today_script([_game(247, _TODAY)]))

    assert body["today"]["live_source"]["status"] == "disabled"
    assert body["today"]["games"][0]["live"] is None


def test_live_source_reason_never_leaks_implementation_vocabulary():
    """**紅線**：`reason` 是訪客也收得到的 payload，不得出現元件名、環境變數名或成因
    宣稱。要分辨「未啟用」與「啟用了但拿不到」看的是 `status` 這個機器可讀的判別碼。

    窮舉四種輸入組合，而不是只抽驗異常那一支——上一版的斷言只蓋到 `unavailable`，
    而洩漏實作字彙的其實是沒被蓋到的 `disabled` 分支。
    """
    banned = ("Redis", "REDIS", "redis", "worker", "Worker", "當機", "掛掉", "錯誤", "URL")
    cases = [(False, 0, 3), (True, 3, 3), (True, 0, 3), (True, 1, 3), (True, 0, 0)]
    reasons = [daily.live_source_status(*case)[1] for case in cases]

    assert any(reason for reason in reasons), "至少要有一種情形給得出 reason，否則本測試空轉"
    for reason in reasons:
        for word in banned:
            assert word not in (reason or ""), f"reason 洩漏實作字彙 {word}：{reason}"


def test_today_query_is_scoped_to_the_requested_season():
    """**回歸**：`as_of` 是外部給的日期，不像 latest／next 那樣自帶球季。

    `latest_day`／`next_day` 是在 season 範圍內推導出來的，所以「只用日期查」隱含就選中
    了正確的球季；`as_of` 沒有這個保護。少了 season 條件，`?season=2020` 會讓 today 區塊
    裝進今天的 2026 場次，與同一份 response 的 `scope.season` 自相矛盾。

    本測試釘的是查詢本身（腳本化 cursor 不會真的過濾），因為缺陷在 SQL 而不在後續邏輯。
    """
    import inspect

    # #448：端點本體搬進到達後合併的 `_daily_summary`（端點函式只轉呼叫），查詢 SQL 在那裡。
    source = inspect.getsource(daily._daily_summary)
    per_day = source[source.index("WHERE g.kind_code = ANY(%s) AND g.game_date = ANY(%s)"):]
    per_day = per_day[:per_day.index("ORDER BY")]

    assert "g.year = %s" in per_day, "逐日場次查詢必須帶 season 條件（as_of 不自帶球季）"


def test_live_source_status_separates_no_games_from_unavailable(monkeypatch):
    """裁決 B｜「今天沒有場次」與「今日即時來源不可用」必須是兩個可分辨的狀態。

    後端這一側的分界是 `today` 本身：今天沒有排定場次時整塊為 None（呈現端據此說
    「今日無賽程」），有場次卻一份快照都拿不到才是 `unavailable`。兩者在訪客面都會
    退回純日期版面，長得一模一樣——分辨得靠這裡的結構差異，不能靠畫面。
    """
    rest_day, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=3), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=2, away=1),
               _game(2, _TODAY + timedelta(days=3))],
    ), snapshots={})
    source_down, _ = _run(monkeypatch, _today_script([_game(247, _TODAY), _game(248, _TODAY)]),
                          snapshots={})

    assert rest_day["today"] is None
    assert source_down["today"]["live_source"]["status"] == "unavailable"


def test_db_completed_today_game_counts_as_started_without_any_snapshot(monkeypatch):
    """情境 10 的另一半｜隔日爬蟲補完後 worker 早已不再供該場：DB 有比分即算已開始，
    賽前機率同樣不得回來。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY, next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(247, _TODAY, home=6, away=2), _game(250, _TODAY + timedelta(days=1))],
    ), snapshots={})

    game = body["today"]["games"][0]
    assert body["today"]["started"] is True
    assert game["completed"] is True and game["home_score"] == 6
    assert "pregame" not in game


def test_today_block_is_independent_of_latest_and_next_day(monkeypatch):
    """情境 10｜跨日回退：今天的場次早已入庫（latest=今天、next=明天）時，
    `today` 仍必須出現——它既不是「最近比賽日」也不是「下一批」。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY, next_day=_TODAY + timedelta(days=1), scoped=3,
        games=[_game(247, _TODAY, home=3, away=1), _game(250, _TODAY + timedelta(days=1))],
    ), snapshots={})

    assert body["today"]["game_date"] == _TODAY.isoformat()
    assert [g["game_sno"] for g in body["today"]["games"]] == [247]
    assert body["next_slate"]["game_date"] == (_TODAY + timedelta(days=1)).isoformat()


# --- 契約：今日區塊走台北日界（追加裁定 A）-----------------------------------

def test_taipei_today_crosses_the_day_before_utc_does():
    """純函式：台北比 UTC 早 8 小時，故 UTC 的 16:00 起就已經是台北的隔天。"""
    assert daily.taipei_today(datetime(2026, 8, 7, 18, 0, tzinfo=UTC)) == date(2026, 8, 8)
    assert daily.taipei_today(datetime(2026, 8, 7, 15, 59, tzinfo=UTC)) == date(2026, 8, 7)
    # 台北 00:00 整（UTC 前一日 16:00）已算新的一天。
    assert daily.taipei_today(datetime(2026, 8, 7, 16, 0, tzinfo=UTC)) == date(2026, 8, 8)


def test_today_block_uses_taipei_day_when_container_clock_is_utc(monkeypatch):
    """**回歸**（追加裁定 A）：容器 TZ 未設（生產實測落後台北 8 小時）時，台北凌晨
    `date.today()` 會回前一天，於是首頁把**昨天**標成「今日賽事」。

    情境：UTC 2026-08-07 18:00 ＝ 台北 2026-08-08 02:00。容器本地日還是 08-07，
    但「今日賽事」必須是台北的 08-08。

    同一份 response 裡 `as_of` 仍是容器本地日——那是刻意的，不是漏改：`as_of` 屬
    upper bound 用法，DATA-TZ-BOUNDARY1 盤點後明確擱置到 REMEDY1 Phase 2
    （見 `cpbl.completion` 模組註解與 `daily.taipei_today` 的說明）。
    """
    utc_now = datetime(2026, 8, 7, 18, 0, tzinfo=UTC)
    container_day, taipei_day = date(2026, 8, 7), date(2026, 8, 8)
    body, _ = _run(monkeypatch, _script(
        latest=date(2026, 8, 6), next_day=taipei_day, scoped=3,
        games=[_game(240, date(2026, 8, 6), home=4, away=2),
               _game(246, container_day, home=1, away=0),   # UTC 的「今天」
               _game(247, taipei_day), _game(248, taipei_day)],
    ), snapshots={}, now=utc_now, today_local=container_day)

    assert body["today"]["game_date"] == "2026-08-08", "今日區塊必須用台北日"
    assert [g["game_sno"] for g in body["today"]["games"]] == [247, 248]
    assert 246 not in [g["game_sno"] for g in body["today"]["games"]], \
        "UTC 的『今天』（台北的昨天）不得被當成今日賽事"
    # as_of 語意一字不改——兩個日界並存是本卡的刻意設計。
    assert body["scope"]["as_of"] == "2026-08-07"


def test_today_block_is_unchanged_when_container_runs_taipei(monkeypatch):
    """對照組：容器本來就在台北時區時，兩個日界重合，行為與修改前完全相同。
    這也是為什麼本機審不出上面那個缺陷。"""
    taipei_now = datetime(2026, 8, 8, 2, 0, tzinfo=ZoneInfo("Asia/Taipei"))
    same_day = date(2026, 8, 8)
    body, _ = _run(monkeypatch, _script(
        latest=date(2026, 8, 7), next_day=same_day, scoped=2,
        games=[_game(240, date(2026, 8, 7), home=4, away=2), _game(247, same_day)],
    ), snapshots={}, now=taipei_now, today_local=same_day)

    assert body["today"]["game_date"] == body["scope"]["as_of"] == "2026-08-08"


# --- 純函式：live view 與來源狀態 ---------------------------------------------

def test_live_source_status_never_claims_health_it_cannot_observe():
    assert daily.live_source_status(False, 0, 3)[0] == "disabled"
    assert daily.live_source_status(True, 3, 3) == ("ok", None)
    assert daily.live_source_status(True, 0, 3)[0] == "unavailable"
    assert daily.live_source_status(True, 1, 3)[0] == "partial"
    # 今天沒有場次時「零份快照」不是異常。
    assert daily.live_source_status(True, 0, 0) == ("ok", None)


def test_live_interrupt_is_two_staged_and_fails_closed():
    """兩階降級的後端側。首屏只有這一格可用（呈現端在 SSR 不能碰瀏覽器時鐘）。"""
    stage = lambda age: daily.live_interrupt("live", age, 45, "fresh", "ok")  # noqa: E731
    assert stage(10) == "none"
    assert stage(60) == "degraded"
    assert stage(179) == "degraded"
    assert stage(181) == "blackout"
    # 無 fetched_at＝無從證明新鮮 → fail closed 收掉數字。
    assert stage(None) == "blackout"
    # 來源自陳錯誤即使很新也算一階。
    assert daily.live_interrupt("live", 5, 45, "fresh", "error") == "degraded"
    # final 是不可變快照，不因時間經過被誤標。
    assert daily.live_interrupt("final", 86_400, None, "final", "ok") == "none"
    # 賽前場次不套 3 分鐘黑幕（後端門檻 20 分鐘，卡上也沒有會變的數字）。
    assert daily.live_interrupt("lineup_announced", 300, 1200, "fresh", "ok") == "none"


def test_live_view_reads_bases_from_the_last_event_only_while_live():
    log = [{"OutCnt": 0, "FirstBase": None, "SecondBase": None, "ThirdBase": None},
           {"OutCnt": 2, "FirstBase": "王一", "SecondBase": None, "ThirdBase": "張三"}]
    live = daily.live_view({**_snapshot(1, "live", inning=7, events=2), "livelog": log})

    assert live["outs"] == 2
    assert live["bases"] == {"first": True, "second": False, "third": True}

    final = daily.live_view({**_snapshot(1, "final", inning=9, events=2), "livelog": log})
    assert final["bases"] is None and final["outs"] is None


# --- 契約：唯讀與查詢預算 -----------------------------------------------------

def test_summary_is_read_only_and_within_query_budget(monkeypatch):
    """§8.4：聚合取代十餘組請求；本端點固定 4 次唯讀查詢，且不得出現寫入。

    #268 D1（需求方裁定 6142259348「daily.py 各多一次查詢」）：範圍含季後 E／C（一軍 A 含 E／C）時
    多 1 次官方異動訊號查詢＝5 次；二軍範圍維持 4 次。仍全是唯讀。"""
    _, cursor = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
    ))

    assert len(cursor.queries) == 5
    assert "official_change_signals" in cursor.queries[-1]
    _, farm = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0, kind="D"),
               _game(2, _TODAY + timedelta(days=1), kind="D")],
    ), query="?kind_code=D")
    assert len(farm.queries) == 4
    assert not [q for q in farm.queries if "official_change_signals" in q]
    assert all(q.lstrip().upper().startswith(("SELECT", "WITH")) for q in cursor.queries)
    forbidden = ("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "ALTER")
    assert not any(word in q.upper() for q in cursor.queries for word in forbidden)


def test_scope_echoes_year_and_kind_range(monkeypatch):
    """年份與 kind 範圍必須明確：A 層級含季後 E／C。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=None, scoped=1,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0)],
    ), query="?season=2026&kind_code=A")

    assert body["scope"] == {"season": 2026, "kind_code": "A", "kinds": ["A", "E", "C"],
                             "as_of": _TODAY.isoformat()}


# --- 整合：本機真實 DB --------------------------------------------------------

def _live(query: str = "") -> dict:
    try:
        response = TestClient(app).get(f"/api/v1/daily/summary{query}")
    except Exception as exc:  # noqa: BLE001 — 無 DB 時跳過（CI 無 Postgres）
        pytest.skip(f"需本機 DB：{exc}")
    if response.status_code != 200:
        pytest.skip(f"需本機 DB（{response.status_code}）")
    return response.json()


@pytest.mark.parametrize("kind_code", ["A", "D"])
def test_live_latest_game_day_is_never_in_the_future(kind_code):
    """**紅線**（真實資料）：二軍保留賽帶比分卻排在未來，最近比賽日不得跳過去。"""
    body = _live(f"?kind_code={kind_code}")
    if body["latest_game_day"] is None:
        pytest.skip(f"本機 DB 的 {kind_code} 無已完成場次")

    assert body["latest_game_day"]["game_date"] <= body["scope"]["as_of"]
    if body["next_slate"] is not None:
        assert body["latest_game_day"]["game_date"] <= body["next_slate"]["game_date"]


def test_live_summary_matches_contract_shape():
    body = _live()

    # season_close：#391 起 API 一定回這個鍵（讀不到收官狀態時為 null）；本檔第 1535 行附近的
    # 收官測試也直接斷言它。這條契約集合當時沒同步，而它需要 DB、CI 永遠 skip，所以一直沒紅。
    assert set(body) == {"scope", "today", "latest_game_day", "next_slate",
                         "freshness", "availability", "season_close"}
    assert set(body["availability"]) == {"schedule", "results", "pregame_model"}
    for day in (body["latest_game_day"], body["next_slate"]):
        if day is not None:
            assert day["games"], "有比賽日就必須有場次，不得回空陣列"


def test_live_latest_game_day_is_a_day_not_a_result_list():
    """（原名 ``test_live_latest_game_day_only_contains_finished_games``；
    DAILY-MIXED-DAY-UX1 隨混合日的產品裁定改寫斷言，**未動 API 行為**。）

    舊斷言要求 ``latest_game_day`` 每一場都 ``completed``。那從來就不是這支端點的契約——
    ``latest_day`` 取 ``max(game_date) WHERE completed``（**日期**），接著把**那一天的
    全部場次**送出（`daily_summary` 的 ``by_day.get(latest_day)``）。同一天既有完賽又有
    延賽時，未完成場本來就會在列表裡；舊斷言之所以長期是綠的，只是因為在 2026-08-09
    之前碰巧沒遇上混合日，不是因為程式保證了那件事。

    所以這不是把標準放寬：**是把一條沒有實作根據的斷言，換成實作真正保證的那三條。**
    真正該被守住的是語意紅線（未完成場不得以 0–0 冒充賽果），下面第三條就是它，
    而舊斷言反而測不到——它在遇到未完成場時直接失敗，根本走不到比分那一步。
    """
    body = _live()
    if body["latest_game_day"] is None:
        pytest.skip("本機 DB 無已完成場次")

    day = body["latest_game_day"]
    for game in day["games"]:
        # 1. 這一天的場次全部屬於這一天（列表是「一天」不是「一批結果」）。
        assert game["game_date"] == day["game_date"]
        # 2. 有賽果就必須兩隊比分俱全，不得只有一半。
        if game["completed"]:
            assert game["home_score"] is not None and game["away_score"] is not None
        else:
            # 3. **語意紅線**：沒有賽果的場次比分必須是 null，不得送 0 讓前端讀成 0–0。
            assert game["home_score"] is None and game["away_score"] is None

    # 4. 這一天必須落在 as_of 之內（保留賽帶比分卻排未來，見上面那條紅線測試）。
    assert day["game_date"] <= body["scope"]["as_of"]


def test_completed_matches_the_canonical_predicate_for_every_game():
    """**本卡的判準**（DAILY-MIXED-DAY-UX1 Design Gate 第 8 項）：`daily.py` 對**全庫每一場**
    的 `completed` 判定，必須逐場等於 `cpbl.completion` 的證據感知判準。

    為什麼要跑全庫而不是抽樣：這條測試防的不是「判準選錯了」——那由 `_completed` 直接
    呼叫 `is_completed_game` 保證——而是 `_EVIDENCE_EXISTS` 那段相關子查詢**關聯錯了**。
    該 helper 的 docstring 記錄過這個 footgun：未限定的欄名會解析到內層表、EXISTS 恆真，
    症狀是「每一場 0:0 都變完成場」（實測 318 場而非 5 場）。這種錯只有把兩邊放在同一份
    全庫結果上逐列比對才看得見；抽樣抽到的多半是正比分場次，兩種寫法怎麼錯都一樣。

    比對的右手邊刻意是 **SQL** 版 `completed_games_sql_with_evidence` 而不是再呼叫一次
    `is_completed_game`——後者會與受測碼共用同一個 Python 判準與同一份 `has_evidence`，
    等於拿自己驗自己。
    """
    from cpbl.api.helpers import _dicts
    from cpbl.completion import completed_games_sql_with_evidence
    from cpbl.db import conn

    as_of = daily._today_local()
    try:
        with conn() as c:
            cur = c.cursor()
            cur.execute(
                f"""
                SELECT {daily._GAME_COLUMNS},
                       -- NULL 折成 FALSE：`home_score` 可為 NULL（schema 允許），此時 SQL
                       -- 條件整體為 NULL 而 `is_completed_game` 走 `(x or 0)` 得 False。
                       -- WHERE 子句對 NULL 的行為本來就是「不符合」，所以折成 FALSE 才是
                       -- 兩邊真正的同語意，不是為了讓測試變綠。
                       COALESCE({completed_games_sql_with_evidence("g", "%(as_of)s")}, false)
                           AS canonical
                FROM cpbl.games g
                """,
                {"as_of": as_of},
            )
            rows = _dicts(cur)
    except Exception as exc:  # noqa: BLE001 — 無 DB 時跳過（CI 無 Postgres）
        pytest.skip(f"需本機 DB：{exc}")

    assert len(rows) > 1000, f"全庫對帳只讀到 {len(rows)} 列，樣本不足以稱為全庫"
    mismatches = [
        (r["season"], r["kind_code"], r["game_sno"], r["game_date"],
         r["home_score"], r["away_score"], got, r["canonical"])
        for r in rows
        if (got := daily._serialize(r, as_of)["completed"]) is not r["canonical"]
    ]
    assert mismatches == [], (
        f"daily.py 與 cpbl.completion 判定不一致 {len(mismatches)} 場："
        f"{mismatches[:10]}")


def test_evidence_backed_scoreless_ties_are_completed_games():
    """真和局（0:0 且有官方 box 取證）必須判為完成場——**這是第 8 項要改對的那一格**。

    不寫死那 5 場的清單：清單會隨取證增加而變，而測試要釘的是「有證據的 0:0 算完成」
    這條規則。改以「證據表裡的 0:0 場次」為母體，逐場斷言。母體為空時 fail 而不是 skip
    ——`cpbl.completion` 的 docstring 明說全庫有 5 場，一場都撈不到代表環境不對，
    靜默跳過會讓這條測試變成裝飾。
    """
    from cpbl.api.helpers import _dicts
    from cpbl.db import conn

    as_of = daily._today_local()
    try:
        with conn() as c:
            cur = c.cursor()
            cur.execute(
                f"""
                SELECT {daily._GAME_COLUMNS}
                FROM cpbl.games g
                WHERE g.home_score + g.away_score = 0 AND g.game_date <= %(as_of)s
                  AND {daily._EVIDENCE_EXISTS}
                ORDER BY g.year, g.kind_code, g.game_sno
                """,
                {"as_of": as_of},
            )
            ties = _dicts(cur)
    except Exception as exc:  # noqa: BLE001 — 無 DB 時跳過（CI 無 Postgres）
        pytest.skip(f"需本機 DB：{exc}")

    assert ties, "證據表裡沒有任何 0:0 場次——環境與 cpbl.completion 記載不符"
    for row in ties:
        game = daily._serialize(dict(row), as_of)
        assert game["completed"] is True, f"{game['season']}/{game['kind_code']}/{game['game_sno']}"
        # 判定為完成的和局，比分照送 0——那是真正的賽果，不是「還沒有結果」的佔位。
        assert game["home_score"] == 0 and game["away_score"] == 0


def test_live_next_slate_is_not_in_the_past():
    body = _live()
    if body["next_slate"] is None:
        pytest.skip("本機 DB 無未來場次")

    assert body["next_slate"]["days_from_as_of"] >= 0
    assert body["next_slate"]["game_date"] >= body["scope"]["as_of"]
    for game in body["next_slate"]["games"]:
        assert game["completed"] is False
        assert game["pregame"]["status"] in {"available", "artifact_missing", "unsupported",
                                             "no_features", "error"}
        # serving 狀態語彙屬模型層級，不得外洩到逐場欄位。
        assert not game["pregame"]["status"].startswith("serving_")


# --- #237：2026 起的季後 E／C 只認官方 final／證據 --------------------------------
#
# E1 的比分與狀態抄自官方 2026-10-09 17:52 台北擷取：HomeScore=3、VisitingScore=0、
# (PresentStatus=1, GameResult='')——比賽中途的部分比分。日期改用本檔固定基準日 `_TODAY`
# （假 cursor 只認注入的日界）。

def _e1(*, official_final: bool = False, day: date = _TODAY, kind: str = "E",
        season: int = 2026) -> tuple:
    row = _game(1, day, home=3, away=0, kind=kind, official_final=official_final)
    return (season, *row[1:])


def _today_only(monkeypatch, row: tuple):
    return _run(monkeypatch, _script(latest=None, next_day=_TODAY, scoped=1, games=[row]))


def test_postseason_2026_partial_score_is_not_a_result(monkeypatch):
    body, _ = _today_only(monkeypatch, _e1())

    game = body["today"]["games"][0]
    assert game["kind_code"] == "E" and game["completed"] is False
    assert game["home_score"] is None and game["away_score"] is None, \
        "賽中部分比分不得以終場比分送出"
    assert body["today"]["started"] is False
    assert game["pregame"]["status"] == "unsupported"


def test_postseason_2026_official_final_is_a_result(monkeypatch):
    body, _ = _today_only(monkeypatch, _e1(official_final=True))

    game = body["today"]["games"][0]
    assert game["completed"] is True
    assert (game["home_score"], game["away_score"]) == (3, 0)
    assert body["today"]["started"] is True


@pytest.mark.parametrize(("kind", "season"), [("A", 2026), ("D", 2026), ("E", 2025), ("C", 2025)])
def test_same_partial_score_keeps_the_prior_rule_outside_2026_postseason(monkeypatch, kind, season):
    body, _ = _today_only(monkeypatch, _e1(kind=kind, season=season))

    game = body["today"]["games"][0]
    assert game["completed"] is True and game["home_score"] == 3


def test_postseason_2026_partial_score_past_date_is_listed_as_unresolved(monkeypatch):
    stale_day = _TODAY - timedelta(days=1)
    body, cursor = _run(monkeypatch, _script(
        latest=None, next_day=_TODAY, scoped=2,
        games=[_game(2, _TODAY, kind="E")],
        unresolved=[_e1(day=stale_day)],
        revisions=[_revision(1, 1, "", stale_day, kind="E")],
    ))

    unresolved = body["freshness"]["unresolved_games"]
    assert [(g["kind_code"], g["game_sno"]) for g in unresolved] == [("E", 1)]
    assert unresolved[0]["completed"] is False and unresolved[0]["home_score"] is None
    # 官方 (1,'') 照官方字面回 scheduled——不推論成 live，也不推論成 final。
    assert unresolved[0]["status"] == "scheduled"
    from cpbl.completion import official_completion_scope_sql
    assert official_completion_scope_sql("g") in cursor.queries[2]


# --- #268：freshness.coverage（已涵蓋最新完賽）與 last_refresh（刷新成功）分軸 ------------
#
# 場景依 #268 反例：10/12 E4 統一 2:8 兄弟（官方 final），首頁卻停在 10/11 E3 並標「資料為最新」。
# 時鐘一律注入（台北 22:00＝UTC 14:00；台北 00:40＝前一天 UTC 16:40）。場次為合成形狀，
# 不是正式資料；比分／隊伍只用來辨識列，判準由受測碼自己算。

_E3_DAY = date(2026, 10, 11)
_E4_DAY = date(2026, 10, 12)
_C1_DAY = date(2026, 10, 17)


def _ps(kind: str, sno: int, day: date, *, away: str = "ADD011", home: str = "ACN011",
        away_score: int = 0, home_score: int = 0, official_final: bool = False) -> tuple:
    return (2026, kind, sno, day, "洲際", away, "隊A", away_score, home, "隊B", home_score,
            False, official_final, None, None)


def _ps_script(*, latest, next_day, games, unresolved=(), revisions=None, refresh=None,
               signals=()) -> list:
    """季後版腳本：官方狀態查詢是否發生由呼叫端明示（日界缺口也會觸發它）。"""
    script = [
        (["latest", "next", "scoped"], [(latest, next_day, 400)]),
        (_GAME_COLS, list(games)),
        (_GAME_COLS, list(unresolved)),
    ]
    if revisions is not None:
        script.append((_REVISION_COLS, revisions))
    script.append((["refreshed_at", "ok", "scope"],
                   refresh if refresh is not None else [(_NOW, True, "recent-games")]))
    script.append((_SIGNAL_COLS, list(signals)))
    return script


def test_coverage_live_final_same_night_is_pending_update_not_latest(monkeypatch):
    """台北 10/12 22:00：即時來源 E4 已 final，正式判準尚未成立 → pending_update。
    即時 final 只是訊號：比分不得因此入帳，completed 仍為 False。"""
    now = datetime(2026, 10, 12, 14, 0, tzinfo=UTC)
    body, cursor = _run(monkeypatch, _ps_script(
        latest=_E3_DAY, next_day=_E4_DAY,
        games=[_ps("E", 3, _E3_DAY, away_score=1, home_score=5, official_final=True),
               _ps("E", 4, _E4_DAY, away_score=2, home_score=8)],
    ), snapshots={4: _snapshot(4, "final", away=2, home=8, inning=9, events=60)},
        now=now, today_local=_E4_DAY)

    coverage = body["freshness"]["coverage"]
    assert coverage["status"] == "pending_update"
    assert coverage["taipei_date"] == "2026-10-12"
    assert [(g["kind_code"], g["game_sno"], g["reason"]) for g in coverage["pending_games"]] == [
        ("E", 4, "live_final_not_ingested")]
    e4 = body["today"]["games"][0]
    assert e4["completed"] is False and e4["home_score"] is None
    # 刷新軸照舊獨立：最後刷新成功，不因 coverage 改寫。
    assert body["freshness"]["last_refresh"]["ok"] is True
    assert not [q for q in cursor.queries if q.startswith("INSERT") or q.startswith("UPDATE")]


def test_coverage_crosses_midnight_in_a_utc_container(monkeypatch):
    """台北 10/13 00:40（UTC 容器的 `as_of` 仍是 10/12）：E4 仍未完成 → pending_update。
    舊版的 unresolved 查詢以 `< as_of` 為界，這一場在日界窗內完全不會被說成落後。"""
    now = datetime(2026, 10, 12, 16, 40, tzinfo=UTC)
    body, cursor = _run(monkeypatch, _ps_script(
        latest=_E3_DAY, next_day=_E4_DAY,
        games=[_ps("E", 3, _E3_DAY, away_score=1, home_score=5, official_final=True),
               _ps("E", 4, _E4_DAY, away_score=2, home_score=8)],
        revisions=[_revision(4, 1, "", _E4_DAY, kind="E")],
    ), now=now, today_local=_E4_DAY)

    coverage = body["freshness"]["coverage"]
    assert body["scope"]["as_of"] == "2026-10-12", "as_of 語意不改（REMEDY1 Phase 2）"
    assert coverage["taipei_date"] == "2026-10-13"
    assert coverage["status"] == "pending_update"
    assert [(g["game_sno"], g["official_status"], g["reason"]) for g in coverage["pending_games"]] == [
        (4, "scheduled", "past_game_without_result")]
    # 日界缺口與 unresolved 共用一次官方狀態查詢，不另起查詢。
    assert sum("game_schedule_status_revisions" in q and "unnest" in q for q in cursor.queries) == 1


def test_coverage_crosses_midnight_in_a_taipei_container(monkeypatch):
    """同一刻、容器跑台北：E4 落在 unresolved（`< as_of`），本站官方狀態仍非 final → pending_update。
    （本站的官方狀態列只隨本站抓取更新；尚未抓到官方 final 正是「待更新」。）"""
    now = datetime(2026, 10, 12, 16, 40, tzinfo=UTC)
    body, _ = _run(monkeypatch, _ps_script(
        latest=_E3_DAY, next_day=None,
        games=[_ps("E", 3, _E3_DAY, away_score=1, home_score=5, official_final=True)],
        unresolved=[_ps("E", 4, _E4_DAY, away_score=2, home_score=8)],
        revisions=[_revision(4, 1, "", _E4_DAY, kind="E")],
    ), now=now, today_local=date(2026, 10, 13))

    coverage = body["freshness"]["coverage"]
    assert coverage["status"] == "pending_update"
    assert coverage["pending_games"][0]["reason"] == "past_game_without_result"
    assert body["freshness"]["unresolved_games"][0]["game_sno"] == 4


def test_coverage_turns_covered_once_official_final_lands_and_next_is_c1(monkeypatch):
    """官方 final 入帳後：E4 為最近完賽、coverage=covered、下一批是真 C1（2026/C/1）。"""
    now = datetime(2026, 10, 13, 2, 30, tzinfo=UTC)
    body, _ = _run(monkeypatch, _ps_script(
        latest=_E4_DAY, next_day=_C1_DAY,
        games=[_ps("E", 4, _E4_DAY, away_score=2, home_score=8, official_final=True),
               _ps("C", 1, _C1_DAY, away="ACN011", home="AAA011")],
    ), now=now, today_local=date(2026, 10, 13))

    assert body["freshness"]["coverage"] == {
        "status": "covered", "taipei_date": "2026-10-13", "pending_games": []}
    assert body["latest_game_day"]["games"][0]["completed"] is True
    c1 = body["next_slate"]["games"][0]
    assert (c1["kind_code"], c1["game_sno"], c1["away_team_code"], c1["home_team_code"]) == (
        "C", 1, "ACN011", "AAA011")
    assert body["availability"]["schedule"]["status"] == "available"


def test_coverage_ignores_officially_postponed_games(monkeypatch):
    """官方已宣告延賽：資料沒有落後，coverage 不得因此喊待更新。"""
    body, _, _ = _unresolved_body(monkeypatch, [_revision(3, 1, "1", _TODAY - timedelta(days=3))])

    assert body["freshness"]["coverage"]["status"] == "covered"


def test_coverage_is_unknown_when_official_status_cannot_be_read(monkeypatch):
    """讀不到官方狀態 → unknown（不得說成 covered，也不臆測成待更新）。"""
    body, _, _ = _unresolved_body(monkeypatch, RuntimeError("relation does not exist"))

    coverage = body["freshness"]["coverage"]
    assert coverage["status"] == "unknown"
    assert coverage["pending_games"][0]["reason"] == "official_status_unknown"


def test_coverage_never_claims_latest_when_tonight_cannot_be_observed(monkeypatch):
    """台北 10/12 22:00、E4 未入帳：即時來源取不到（無快照）或已二階中斷時 → unknown，
    不得在午夜前一直標 covered（＝首頁的「資料為最新」）。"""
    now = datetime(2026, 10, 12, 14, 0, tzinfo=UTC)
    script = lambda: _ps_script(  # noqa: E731 — 每次執行要新腳本
        latest=_E3_DAY, next_day=_E4_DAY,
        games=[_ps("E", 3, _E3_DAY, away_score=1, home_score=5, official_final=True),
               _ps("E", 4, _E4_DAY, away_score=2, home_score=8)])

    absent, _ = _run(monkeypatch, script(), snapshots={}, now=now, today_local=_E4_DAY)
    assert absent["freshness"]["coverage"]["status"] == "unknown"
    assert absent["freshness"]["coverage"]["pending_games"][0]["reason"] == "live_status_unavailable"

    old = datetime.now(UTC) - timedelta(minutes=10)
    stale, _ = _run(monkeypatch, script(),
                    snapshots={4: _snapshot(4, "live", inning=8, events=40, fetched_at=old)},
                    now=now, today_local=_E4_DAY)
    assert stale["freshness"]["coverage"]["status"] == "unknown"

    fresh, _ = _run(monkeypatch, script(),
                    snapshots={4: _snapshot(4, "live", inning=8, events=40)},
                    now=now, today_local=_E4_DAY)
    assert fresh["freshness"]["coverage"]["status"] == "covered", "仍在比賽、觀測正常：沒有落後"


def test_coverage_ignores_today_games_officially_postponed(monkeypatch):
    """今天官方延賽（delay_kind，無快照）：不是觀測缺口，不得因此改判 unknown。"""
    now = datetime(2026, 10, 12, 14, 0, tzinfo=UTC)
    postponed = (*_ps("E", 4, _E4_DAY)[:13], "延賽", _E4_DAY)
    body, _ = _run(monkeypatch, _ps_script(latest=_E3_DAY, next_day=_E4_DAY, games=[
        _ps("E", 3, _E3_DAY, away_score=1, home_score=5, official_final=True), postponed]),
        snapshots={}, now=now, today_local=_E4_DAY)
    assert body["freshness"]["coverage"]["status"] == "covered"


def test_coverage_still_unknown_for_a_makeup_game_rescheduled_to_today(monkeypatch):
    """延賽後改期到今天的補賽（delay_kind 仍是延賽、orig_date≠今天）：今天要打，無快照仍是觀測缺口 → unknown。"""
    now = datetime(2026, 10, 12, 14, 0, tzinfo=UTC)
    makeup = (*_ps("E", 4, _E4_DAY)[:13], "延賽", _E3_DAY)
    body, _ = _run(monkeypatch, _ps_script(latest=_E3_DAY, next_day=_E4_DAY, games=[
        _ps("E", 3, _E3_DAY, away_score=1, home_score=5, official_final=True), makeup]),
        snapshots={}, now=now, today_local=_E4_DAY)
    coverage = body["freshness"]["coverage"]
    assert coverage["status"] == "unknown"
    assert [(g["game_sno"], g["reason"]) for g in coverage["pending_games"]] == [(4, "live_status_unavailable")]


def test_coverage_is_covered_on_an_ordinary_day_without_extra_queries(monkeypatch):
    """常態（沒有未定案、沒有日界缺口、沒有異動訊號）：covered；查詢＝基本 4 次＋D1 訊號 1 次。"""
    body, cursor = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
    ))

    assert body["freshness"]["coverage"]["status"] == "covered"
    assert len(cursor.queries) == 5


# --- #268 D1：官方賽程異動訊號（cpbl.official_change_signals）併入 coverage --------------------

def test_official_change_signal_makes_coverage_pending_without_touching_games(monkeypatch):
    """E4 已入帳、C1 尚未入庫但晚間鏈已偵測到官方新場次（訊號）＋本站 C2 改期未反映：
    coverage=pending_update、reason official_change_not_ingested；刷新軸照舊；不造 C1 列、不改下一批。"""
    now = datetime(2026, 10, 13, 12, 0, tzinfo=UTC)   # 台北 10/13 20:00
    detected = datetime(2026, 10, 13, 11, 50, tzinfo=UTC)
    body, cursor = _run(monkeypatch, _ps_script(
        latest=_E4_DAY, next_day=date(2026, 10, 18),
        games=[_ps("E", 4, _E4_DAY, away_score=2, home_score=8, official_final=True),
               _ps("C", 2, date(2026, 10, 18), away="ACN011", home="AAA011")],
        signals=[(2026, "C", 1, "game", "2026-10-17T17:05:00", detected, None),
                 (2026, "C", 2, "date", "2026-10-19", detected, date(2026, 10, 18)),
                 (2026, "C", 2, "venue", "大巨蛋", detected, date(2026, 10, 18))],
    ), now=now, today_local=date(2026, 10, 13))

    coverage = body["freshness"]["coverage"]
    assert coverage["status"] == "pending_update"
    assert [(g["kind_code"], g["game_sno"], g["game_date"], g["reason"])
            for g in coverage["pending_games"]] == [
        ("C", 1, "2026-10-17", "official_change_not_ingested"),
        ("C", 2, "2026-10-19", "official_change_not_ingested")], "每場一筆、官方新日期優先"
    assert body["freshness"]["last_refresh"]["ok"] is True
    assert [(g["kind_code"], g["game_sno"]) for g in body["next_slate"]["games"]] == [("C", 2)]
    assert body["next_slate"]["game_date"] == "2026-10-18", "訊號不改正式賽程"
    signal_sql = cursor.queries[-1]
    assert "official_change_signals" in signal_sql and "resolved_at IS NULL" in signal_sql
    assert not [q for q in cursor.queries if q.startswith(("INSERT", "UPDATE", "DELETE"))]


def test_change_signal_query_failure_never_breaks_the_homepage(monkeypatch):
    """訊號表尚未 migrate／權限不足：首頁照常、coverage 不受影響（與 D1 之前同樣的資訊量）。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=_TODAY + timedelta(days=1), scoped=2,
        games=[_game(1, _TODAY - timedelta(days=1), home=1, away=0),
               _game(2, _TODAY + timedelta(days=1))],
        signals=RuntimeError("relation cpbl.official_change_signals does not exist"),
    ))
    assert body["freshness"]["coverage"]["status"] == "covered"
    assert body["freshness"]["last_refresh"]["ok"] is True


# --- #391 聯盟收官 ------------------------------------------------------------

def _closure_g7() -> dict:
    """真實 2026/C/7（G6 已決勝後的未舉行列）＝not_needed；其餘欄位照 season_close 的形狀。"""
    from cpbl import season_close as sc

    major = sc.LeagueClosure("major", 2026, True, "decided", champion_team_code="AAA011",
                             decided_by=(2026, "C", 6), decided_game_date=date(2026, 10, 26),
                             not_needed_keys=frozenset({(2026, "C", 7)}), basis="§63/§60")
    farm = sc.LeagueClosure("farm", 2026, False, "no_data", basis="farm_first_to_3", reason="no_f_rows")
    return {"major": major, "farm": farm}


def _g7(day: date) -> tuple:
    row = list(_game(7, day, kind="C"))
    row[6], row[8] = "中信兄弟", "味全龍"   # 名稱欄只為可讀；判定只看鍵
    return tuple(row)


def test_not_needed_g7_is_neither_unresolved_nor_pending(monkeypatch):
    """#391 驗收 1：G6 決勝後的 G7（日期已過、0:0、官方仍 scheduled）不得出現在待更新／coverage。"""
    g7_day = _TODAY - timedelta(days=2)
    script = _script(latest=_TODAY - timedelta(days=3), next_day=None, scoped=7,
                     games=[_game(6, _TODAY - timedelta(days=3), home=6, away=0, kind="C", official_final=True)],
                     unresolved=[_g7(g7_day)],
                     revisions=[_revision(7, 1, "", g7_day, kind="C")])
    # 收官時 G7 被排除 ⇒ 沒有未定案場次 ⇒ 官方狀態那一輪不會被查：從腳本拿掉，免得後面錯位。
    script = [step for step in script if step[0] is not _REVISION_COLS]
    body, _ = _run(monkeypatch, script, closure=_closure_g7())
    assert body["freshness"]["unresolved_games"] == []
    assert body["freshness"]["coverage"]["status"] == "covered"
    assert body["season_close"]["major"]["closed"] is True
    assert body["season_close"]["major"]["not_needed"] == [{"year": 2026, "kind_code": "C", "game_sno": 7}]


def test_without_closure_the_same_g7_stays_pending(monkeypatch):
    """收官判定讀不到（None）＝舊行為：G7 照舊是待更新（fail-open，不吞掉真的待更新）。"""
    g7_day = _TODAY - timedelta(days=2)
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=3), next_day=None, scoped=7,
        games=[_game(6, _TODAY - timedelta(days=3), home=6, away=0, kind="C", official_final=True)],
        unresolved=[_g7(g7_day)], revisions=[_revision(7, 1, "", g7_day, kind="C")]))
    assert [g["game_sno"] for g in body["freshness"]["unresolved_games"]] == [7]
    assert body["freshness"]["coverage"]["status"] == "pending_update"
    assert body["season_close"] is None


def test_not_needed_g7_on_today_is_not_a_today_game(monkeypatch):
    """G7 排在今天（10/27 情境）：收官後今天沒有比賽，today 區塊為 None、不輪詢。"""
    body, _ = _run(monkeypatch, _script(
        latest=_TODAY - timedelta(days=1), next_day=None, scoped=7,
        games=[_game(6, _TODAY - timedelta(days=1), home=6, away=0, kind="C", official_final=True), _g7(_TODAY)],
    ), closure=_closure_g7())
    assert body["today"] is None
    assert body["freshness"]["coverage"]["status"] == "covered"
