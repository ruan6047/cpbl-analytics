"""#268 WP3：事件觸發的晚間鏈（A7）；#365（#343 WP2）起**常設**：涵蓋一軍 A，A／E／C 有排定比賽的夜晚才動作。

名稱刻意保留 ``postseason_*``（改名會連坐登記表、plist、Runbook §10、#358 check 名）。安裝狀態由
``scripts/schedule-registry.json`` 長期宣告（``expected_installed=true``）；重新 bootstrap 仍需授權。

用法（由 ``scripts/postseason-evening.sh`` 依序呼叫；一般不需手動跑）::

    python -m cpbl.ingest.postseason_evening --help
    python -m cpbl.ingest.postseason_evening plan          # 動作條件→讀狀態檔、必要時唯讀讀 stats、決定下一步
    python -m cpbl.ingest.postseason_evening plan --dry    # 列先發查核時點＋動作條件＋今晚目標場（不連網、不碰 DB、不寫）
    python -m cpbl.ingest.postseason_evening scrape        # E／C 既有 _postseason_games_step、A 既有 scrape_games（www）
    python -m cpbl.ingest.postseason_evening backup-plan   # #365：同步前印 reuse <sha256> <path> 或 backup
    python -m cpbl.ingest.postseason_evening sync-due      # 三表沒變時，異動訊號表是否仍需同步
    python -m cpbl.ingest.postseason_evening record-sync --code N
    python -m cpbl.ingest.postseason_evening finish
    # #293 S12：結果鏈之後的目標場 box／PA 階段（見「#293 目標場 box／PA 階段」一節）
    python -m cpbl.ingest.postseason_evening boxpa-plan [--dry]
    python -m cpbl.ingest.postseason_evening boxpa-detail --games 2026-C-2
    python -m cpbl.ingest.postseason_evening boxpa-tracking --games 2026-C-2
    python -m cpbl.ingest.postseason_evening boxpa-prepare --games 2026-C-2
    python -m cpbl.ingest.postseason_evening boxpa-record --games 2026-C-2 --code N --manifest F --elapsed S
    python -m cpbl.ingest.postseason_evening boxpa-status

#365 常設化（#343 PLAN-r4 §3.3；#365 規劃 3）：

* **動作條件**（:func:`evening_gate`）：今晚（:func:`night_of`，12:00～次日 09:45）沒有 A／E／C 的排定場、也沒有
  待辦 → ``plan`` 印 ``quiet``，不寫狀態檔、不連 DB、不連 stats；stats 只查該晚有排定的賽別。
* **A**：``P-A-FETCH-GATE``（:func:`a_fetch_blocked`）——該晚每一場 A 都 FINISHED／POSTPONED 才對 A 發 www；晚間 A 完賽判定
  用每日鏈判準（:func:`evening_completed_sql`）。
* **每晚首次同步前備份一次**（:func:`backup_plan`／:func:`apply_backup_record`；refresh-cpbl-prod.sh 同一行程重驗）。
* **P-TM-RECHECK**（:func:`boxpa_tm_recheck_due`）：首見完賽後 45 分再抓一次逐球；⛔ 沒有進階排行（P-LB）重抓。

設計（核定規劃 revision4 §4）：

* **偵測不寫賽程**：只以 httpx 唯讀讀官方 ``stats.cpbl.com.tw`` 賽程 API（無挑戰、不帶憑證），與本機
  DB 比對。stats 資料**不寫進賽程／狀態表**、不作完賽依據——判準仍是 ``cpbl.completion``（官方 final／
  完賽證據），唯一賽程寫入來源仍是 www getgamedatas（既有 ``_postseason_games_step``）。唯一例外是
  #268 D1（需求方裁定 6142259348）的**待更新訊號**：新場次／異動寫進本機
  ``cpbl.official_change_signals``，同步對帳通過或偵測不再成立後寫 ``resolved_at``（見 :func:`signal_rows`）。
  本表隨季後三表一起同步到正式站；本機表變了而三表沒變時，另走一次「僅訊號變動」的同步
  （#268 B1，需求方裁定 6142744045；見 :func:`signals_sync_due`）。
* **只在事件發生時連 www**：三類事件——stats FINISHED 但本機未完成；stats 有本機沒有的
  ``(year, kind, sno)``；日期或主客異動。沒有事件就不 import 爬蟲模組、不碰 www。
* **沒有鐘點截止**：:func:`probe_due` 與 :func:`www_decision` 不含任何「幾點以後不做」的條件；
  跨過 24:00 照常處理，四個時點（T1 官方發佈上界／T2 本站首見／T3 同步完成／T4 使用者可見）
  以實際日期時刻記錄，不改寫成賽事日。唯一的時刻規則是**讓位給每日 10:10 鏈**
  （:data:`DAILY_GUARD`）：那是避免與既有排程搶同一把鎖，不是縮短晚間要求。
* **www 次數上限與冷卻**：每事件最多 3 次、間隔至少 20 分鐘；挑戰類失敗第二次即停止當晚所有
  www 嘗試（``blocked``）。www 請求以賽別為單位，冷卻也以賽別計，只抓冷卻已過的賽別（:func:`www_kinds`）。
* **跨月界**：偵測窗口含上月與未結事件月份；stats 沒回到的場次不視為已解決（:func:`apply_detection`）。
* **錯誤即停**（核定規劃 §4.3）：data-only 對帳不等（refresh 回 68）→ 記失敗並停止當晚
  （``sync_blocked_at``，隔日 12:00 後才再試）；其他同步非零（64–67、psql／schema 錯誤、備份失敗）
  → ``halted``，之後每次喚醒都直接退出，直到人工清除狀態檔的 ``halted``；不調時段補洞。
* **先發查核時點**（#292 A1，旗標檔預設不存在＝關）：開啟時另在開賽前 1h／0.5h、終場後 1h 以同一個
  ``scrape`` 動作抓目標賽別（與事件同賽別合併成一次，共用冷卻／挑戰停／讓位／錯誤即停）。時點規則見
  :mod:`cpbl.ingest.starter_checkpoints`；旗標關時行為與 #268 基準相同。

#391 聯盟收官（判定只在 :mod:`cpbl.season_close`）：

* **動作條件排除已收官的軍**：今日賽程檔的 ``closed_leagues``（每日鏈寫入）與狀態檔 ``league_closed``（本晚同步後重算，
  只對同一晚有效）所含的軍，其賽別不算「排定場」；待辦（box／PA、未結事件、待同步）照常讓鏈醒——決勝場當晚的
  box／PA／同步不受影響。
* **當晚切換**：``record-sync`` 成功後重算收官，新收官的軍記進 ``league_closed``，同晚後續喚醒即 quiet。
* **二軍總冠軍賽 F 夜抓**（R2 裁定）：今日賽程檔該晚有 F 列、二軍未收官 → 台北 23:00 起以既有
  ``_farm_final_games_step``（www getgamedatas kind=F，一次）更新 games，接既有結果同步，同步後重算收官。
  共用讓位 10:10／挑戰停／錯誤即停；每晚成功一次即止，失敗依同一組上限（≤3 次、間隔 ≥20 分）。www 標記 ``card=391``。
  ⛔ F 不進 stats 探測、⛔ 不寫異動訊號（074–076 的表只收 E／C）；晚間告警對 F 不武裝（R4）。

狀態檔（預設 ``logs/postseason-evening-state.json``）是唯一的跨次記憶；最終狀態另寫
``logs/last-postseason-evening.json``。prod 不寫任何 refresh 標記；本機 ``refresh_log`` 以 scope
``postseason-evening`` 記一列（只在實際嘗試 www 或同步時）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cpbl.ingest import starter_checkpoints as sc
from cpbl.ingest import starter_watch as sw
from cpbl.ingest._cli import cli_parser

log = logging.getLogger("cpbl.postseason_evening")

TAIPEI = ZoneInfo("Asia/Taipei")
STATS_BASE = "https://stats.cpbl.com.tw"
SCHEDULE_PATH = "/api/proxy/v1/games/schedule"
USER_AGENT = "cpbl-analytics/0.1 (https://cpbl.ruan-ruan.com)"   # 同 live_game_worker
# #365 S1（P-EVENING-KINDS）：晚間鏈涵蓋的賽別，預設 A、E、C。可用環境變數
# ``POSTSEASON_EVENING_KINDS`` 縮小（見 :func:`parse_evening_kinds`），⛔ 不收 D（D 隔日由每日鏈處理）。
# 另寫一支、不用 ``config.parse_postseason_kinds``：那支只收 E、C，且同時管每日鏈與 live worker。
EVENING_KINDS = ("A", "E", "C")
EVENING_KINDS_ENV = "POSTSEASON_EVENING_KINDS"

# —— 節奏參數（設計值，實測後交需求方；不是量測結果）——
GAME_HOT_AFTER = timedelta(minutes=90)        # 當日場次 PreExeDate＋90 分鐘起每次喚醒都讀 stats
IDLE_PROBE_EVERY = timedelta(minutes=15)      # 窗口內一般輪詢
AFTER_SEASON_PROBE_EVERY = timedelta(minutes=60)
PROBE_SLACK = timedelta(seconds=30)           # launchd 喚醒抖動
WWW_MAX_ATTEMPTS = 3
WWW_COOLDOWN = timedelta(minutes=20)
CHALLENGE_LIMIT = 2                            # 挑戰類失敗第 2 次即停當晚
PROBE_UNAVAILABLE_AFTER = 3                    # stats 連續 3 次取不到
# 讓位給每日 10:10 鏈：10:10 前 25 分鐘到 10:15 不取鎖、不連 www（只讓位，不影響晚間）。
DAILY_GUARD = (time(9, 45), time(10, 15))
# 被挑戰擋下後，等到隔日中午（每日鏈已跑過）才重新允許 www；不是晚間截止。
BLOCK_RELEASE_AT = time(12, 0)

CHALLENGE_MARKERS = ("反爬", "挑戰", "REDIRECT", "428", "token")
# D1 訊號只收「官方賽程異動」兩類；完賽未入庫已由 coverage 的完賽軸處理（過日／即時 final）。
SIGNAL_EVENT_TYPES = ("new_game", "schedule_changed")


# =========================================================================== 資料形狀

@dataclass(frozen=True)
class StatsGame:
    """stats 賽程 API 的一列（只取偵測需要的欄位；**不寫入**任何表）。"""
    year: int
    kind_code: str
    game_sno: int
    status: str                 # SCHEDULED／START／FINISHED／POSTPONED／RESERVED…（官方原字）
    starts_at: str | None       # PreExeDate（台北無時區字串）
    game_date: str | None
    away_code: str | None
    home_code: str | None
    venue: str | None

    @property
    def key(self) -> str:
        return f"{self.year}-{self.kind_code}-{self.game_sno}"


@dataclass(frozen=True)
class LocalGame:
    year: int
    kind_code: str
    game_sno: int
    game_date: str | None
    away_code: str | None
    home_code: str | None
    venue: str | None
    completed: bool              # 晚間判準（:func:`evening_completed_sql`；A 用每日鏈判準）

    @property
    def key(self) -> str:
        return f"{self.year}-{self.kind_code}-{self.game_sno}"


@dataclass(frozen=True)
class Event:
    type: str                    # final_not_ingested／new_game／schedule_changed
    key: str
    game_date: str | None
    detail: tuple[str, ...] = field(default_factory=tuple)
    # 異動欄位的官方新值（D1 訊號用）：new_game → (("game", 開賽時刻),)；schedule_changed → 逐欄。
    official: tuple[tuple[str, str | None], ...] = field(default_factory=tuple)


class ProbeUnavailable(RuntimeError):
    """stats 讀取失敗（逾時、非 200、形狀漂移）。fail closed：當次不判任何事件。"""


# =========================================================================== stats 唯讀偵測

def _team_code(side: object) -> str | None:
    if not isinstance(side, Mapping):
        return None
    team = side.get("Team")
    if isinstance(team, Mapping) and team.get("Code"):
        return str(team["Code"])
    return str(side["Code"]) if side.get("Code") else None


def parse_stats_games(rows: Iterable[Mapping], year: int,
                      kinds: Iterable[str] = EVENING_KINDS) -> list[StatsGame]:
    """``Data.Games[]`` → :class:`StatsGame`。身分以 ``GameId``（``YYYY-K-SNO``）為準，與
    ``KindCode``／``GameSno`` 不一致的列**整列略過**（不猜）。主客隊碼取不到時為 None，
    偵測端就不比主客（不把未知當異動）。"""
    kinds = tuple(kinds)
    out: list[StatsGame] = []
    for row in rows:
        if not isinstance(row, Mapping):
            raise ProbeUnavailable("stats schedule schema drift: 列不是物件")
        parts = str(row.get("GameId") or "").split("-")
        try:
            gid = (int(parts[0]), parts[1], int(parts[2])) if len(parts) == 3 else None
            sno = int(row.get("GameSno"))
        except (TypeError, ValueError):
            continue
        kind = str(row.get("KindCode") or "")
        if gid is None or gid != (year, kind, sno) or kind not in kinds:
            continue
        starts = row.get("PreExeDate")
        starts = str(starts) if starts else None
        venue = row.get("Field")
        out.append(StatsGame(
            year=year, kind_code=kind, game_sno=sno,
            status=str(row.get("GameStatus") or ""),
            starts_at=starts,
            game_date=starts[:10] if starts and len(starts) >= 10 else None,
            away_code=_team_code(row.get("Visiting")),
            home_code=_team_code(row.get("Home")),
            venue=str(venue["Abbe"]) if isinstance(venue, Mapping) and venue.get("Abbe") else None,
        ))
    return out


Fetcher = Callable[[str, dict], Mapping]


def _httpx_fetch(timeout: float) -> Fetcher:
    def fetch(path: str, params: dict) -> Mapping:
        import httpx

        from cpbl.ingest.stats_payload import stats_json

        with httpx.Client(base_url=STATS_BASE, timeout=timeout, follow_redirects=True,
                          headers={"User-Agent": USER_AGENT}) as client:
            response = client.get(path, params=params)
            response.raise_for_status()
            return stats_json(response)
    return fetch


def stats_probe(year: int, months: Iterable[int], *, kinds: Iterable[str] = EVENING_KINDS,
                fetch: Fetcher | None = None, timeout: float = 10.0) -> list[StatsGame]:
    """唯讀讀 stats 賽程（``kinds`` × 指定月份）。任一請求失敗即整批 :class:`ProbeUnavailable`——
    半套結果會讓「這場不在 stats」被誤讀成取消，故 fail closed；每次只送 GET、不重試。

    #365 S2：``kinds`` 由呼叫端傳「當晚有排定的賽別」（:func:`evening_gate`），不再固定查全部賽別。

    #365 審核 F1／F2（review-1）：
    * 只有**明確的** ``Data.Games`` list 才算讀到（``[]`` 是合法的空月份）；``{}``、``Data`` 缺、``Games`` 缺或
      ``null`` 都是結構缺失 → :class:`ProbeUnavailable`（同 ``readiness_checks.inspect_partition`` 的 explicit_list 慣例）。
      ⛔ 不折成空清單——那會清空狀態檔賽程，下一輪 A 閘門就看不到任何未終局的 A 而放行。
    * 同一場多筆列（延賽／保留改期的歷史列會同時出現）**不再依回傳順序覆寫**：回傳值以最新 ``PreExeDate`` 為準
      去重（同時刻以狀態字串排序取最後一筆，與回傳順序無關），完整的原始列另存在 ``.all_rows``，供 A 閘門
      逐列判斷（:func:`a_fetch_blocked`：同時刻衝突、缺日期都擋）。"""
    kinds = tuple(kinds)
    fetch = fetch or _httpx_fetch(timeout)
    all_rows: list[StatsGame] = []
    for kind in kinds:
        for month in months:
            try:
                body = fetch(SCHEDULE_PATH, {"kindCode": kind, "year": str(year), "month": str(month)})
            except ProbeUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001 — 逾時／HTTP／JSON 一律 fail closed
                raise ProbeUnavailable(f"{kind}/{month}: {type(exc).__name__}") from exc
            data = body.get("Data") if isinstance(body, Mapping) else None
            rows = data.get("Games") if isinstance(data, Mapping) else None
            if not isinstance(rows, list):
                raise ProbeUnavailable(f"stats schedule schema drift: {kind}/{month} Data.Games 不是 list")
            all_rows.extend(parse_stats_games(rows, year, kinds))
    latest: dict[str, StatsGame] = {}
    for g in sorted(all_rows, key=lambda g: (g.starts_at or "", g.status)):
        latest[g.key] = g
    return ProbeRows(sorted(latest.values(), key=lambda g: (g.starts_at or "", g.kind_code, g.game_sno)),
                     all_rows=all_rows)


class ProbeRows(list):
    """:func:`stats_probe` 的回傳：去重後的場次（list 本身），另帶未去重的原始列 ``all_rows``。"""

    def __init__(self, games: Iterable[StatsGame], *, all_rows: Iterable[StatsGame]):
        super().__init__(games)
        self.all_rows = list(all_rows)


def detect_events(stats: Iterable[StatsGame], local: Mapping[str, LocalGame]) -> list[Event]:
    """純函式：stats 與本機的差 → 事件。stats 沒有列不代表取消（不產生事件）。

    異動依核定規劃比日期、主客、球場三項；任一側缺值就不比（不把未知當異動）。球場只去前後
    空白後逐字比——stats ``Field.Abbe`` 與本機 ``venue`` 在公開資料上同為短名（大巨蛋／洲際），
    若實測出現命名不一致，代價受每事件 3 次 www 上限約束，並在時點紀錄中可見。"""
    events: list[Event] = []
    for g in stats:
        loc = local.get(g.key)
        if loc is None:
            events.append(Event("new_game", g.key, g.game_date,
                                official=(("game", g.starts_at or g.game_date),)))
            continue
        if g.status == "FINISHED" and not loc.completed:
            events.append(Event("final_not_ingested", g.key, g.game_date or loc.game_date))
        changed = []
        if g.game_date and loc.game_date and g.game_date != loc.game_date:
            changed.append("date")
        if g.away_code and g.home_code and loc.away_code and loc.home_code and (
                (g.away_code, g.home_code) != (loc.away_code, loc.home_code)):
            changed.append("teams")
        if g.venue and loc.venue and g.venue.strip() != loc.venue.strip():
            changed.append("venue")
        if changed:
            values = {"date": g.game_date, "teams": f"{g.away_code}@{g.home_code}", "venue": g.venue}
            events.append(Event("schedule_changed", g.key, g.game_date, tuple(changed),
                                official=tuple((f, values[f]) for f in changed)))
    return events


# =========================================================================== 狀態與節奏（純函式）

def _now() -> datetime:
    return datetime.now(UTC)


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    at = datetime.fromisoformat(ts)
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _iso(at: datetime | None) -> str | None:
    return at.astimezone(UTC).isoformat() if at else None


def taipei(at: datetime) -> datetime:
    return at.astimezone(TAIPEI)


def empty_state() -> dict[str, Any]:
    return {"version": 1, "last_probe_at": None, "probe_failures": 0, "probe_status": "ok",
            "schedule": [], "events": {}, "challenge_failures": [], "www_blocked_at": None,
            "pending_sync": False, "sync_blocked_at": None, "halted": None,
            "needs_owner_decision": None, "last_run": None,
            "detected_changes": [], "signals_dirty": False, "signals_error": None,
            "signals_unsynced": False, "www_requests": {}, "scrape_kinds": [],
            # #292 A1：先發查核時點紀錄、F 近似（本機首見 FINISHED）、旗標開啟起點、本次喚醒要查的紀錄。
            "starter_checkpoints": {}, "finished_first_seen": {}, "starter_enabled_since": None,
            "starter_inflight": [],
            # #365：動作條件判定、A 閘門、每晚一次備份（舊狀態檔沒有這些鍵 ⇒ load_state 以此補上；
            # revert 後舊碼載入時原樣保留不讀）。每場 box／PA 的 tm_recheck 在紀錄內，缺＝尚未排。
            "gate": None, "a_fetch_gate": None, "night_backup": None, "backup_uses": [],
            "a_stats_rows": None,
            # #342：先發 23:00 時點（旗標 logs/starter-watch.enabled；見 starter_watch 模組）。舊碼載入時原樣保留不讀。
            "starter_watch": {},
            # #391：本晚同步後重算出的已收官軍（只對同一晚有效）、二軍總冠軍賽 F 夜抓紀錄。舊碼載入時原樣保留不讀。
            "league_closed": None, "farm_final": None}


def _starts(g: Mapping) -> datetime | None:
    raw = g.get("starts_at")
    if not raw:
        return None
    try:
        at = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return at.replace(tzinfo=TAIPEI) if at.tzinfo is None else at


def open_events(state: Mapping) -> dict[str, dict]:
    return {k: e for k, e in (state.get("events") or {}).items() if e.get("state") == "open"}


def in_daily_guard(now: datetime) -> bool:
    t = taipei(now).time()
    return DAILY_GUARD[0] <= t < DAILY_GUARD[1]


def night_of(now: datetime) -> date | None:
    """#365 S1（P-NIGHT-WINDOW）：``now`` 屬於哪一晚（台北日期）。

    台北 12:00 起到次日 09:45 前屬於「該日的夜」——延長賽跨過 24:00 的處理仍是同一晚；
    09:45–12:00 不屬於任何一晚（回 None）。兩個界線沿用既有常數 :data:`DAILY_GUARD` 起點與
    :data:`BLOCK_RELEASE_AT`，不另立常數。動作條件（:func:`evening_gate`）與每晚一次備份
    （:func:`backup_plan`）共用這一支。"""
    local = taipei(now)
    t = local.time()
    if t >= BLOCK_RELEASE_AT:
        return local.date()
    if t < DAILY_GUARD[0]:
        return local.date() - timedelta(days=1)
    return None


def parse_evening_kinds(raw: str | None) -> tuple[str, ...]:
    """``POSTSEASON_EVENING_KINDS``（逗號分隔）→ 依 :data:`EVENING_KINDS` 排序的賽別。

    空值＝預設 A、E、C。只收 A、E、C 且不得重複；含 D 或其他值即 ``ValueError``（CLI 轉 exit 64，
    fail loud）——⛔ 不靜默略過，否則「設了 D 卻沒抓 D」會被誤讀成 D 已涵蓋。"""
    if raw is None or not raw.strip():
        return EVENING_KINDS
    parts = [p.strip() for p in raw.split(",")]
    if any(p not in EVENING_KINDS for p in parts) or len(set(parts)) != len(parts):
        raise ValueError(f"{EVENING_KINDS_ENV} 只接受不重複的 A、E、C：{raw!r}")
    return tuple(k for k in EVENING_KINDS if k in parts)


def probe_due(state: Mapping, now: datetime) -> tuple[bool, str]:
    """這一次喚醒要不要讀 stats。**不含任何晚間鐘點截止**。

    * halted → 不讀（等人工）。
    * 有未結事件、或本機已有變化尚未同步 → 每次喚醒都讀（hot）。
    * 今天（台北日）有場次且已過 PreExeDate＋90 分鐘、而當天場次仍有未結 → 每次喚醒都讀。
    * 已知賽程全部過去、沒有未結事件 → 每 60 分鐘（只為了接住改期／新公告）。
    * 其他 → 每 15 分鐘。
    """
    if state.get("halted"):
        return False, "halted"
    last = _parse(state.get("last_probe_at"))
    schedule = state.get("schedule") or []
    if last is None or not schedule:
        return True, "bootstrap"
    today = taipei(now).date()
    if open_events(state) or state.get("pending_sync"):
        return True, "hot_open_events"
    for g in schedule:
        starts = _starts(g)
        if starts and starts.date() == today and now >= starts + GAME_HOT_AFTER and g.get("status") != "FINISHED":
            return True, "hot_game_day"
    last_day = max((_starts(g).date() for g in schedule if _starts(g)), default=None)
    every = AFTER_SEASON_PROBE_EVERY if last_day is not None and last_day < today else IDLE_PROBE_EVERY
    return (now - last >= every - PROBE_SLACK), ("after_season" if every == AFTER_SEASON_PROBE_EVERY else "idle")


def www_blocked(state: Mapping, now: datetime) -> bool:
    blocked = _parse(state.get("www_blocked_at"))
    if blocked is None:
        return False
    local = taipei(blocked)
    release_day = local.date() + timedelta(days=0 if local.time() < BLOCK_RELEASE_AT else 1)
    release = datetime.combine(release_day, BLOCK_RELEASE_AT, tzinfo=TAIPEI)
    return now < release


def _kind_of(key: str) -> str:
    return key.split("-")[1]


def www_kinds(state: Mapping, now: datetime) -> tuple[str, ...]:
    """這次可以抓的賽別（#268 審核 F2）。

    www 的實際請求單位是**賽別**（既有 ``_postseason_games_step(year, kinds)`` 對每個賽別抓整年，
    不能只抓單場），所以冷卻也以賽別計：某賽別上一次請求（或該賽別任一未結事件的上一次嘗試）未滿
    20 分鐘，整個賽別都不得再抓——否則新事件會讓同賽別仍在冷卻的舊事件被再抓一次。賽別內至少要有
    一個未結且未用盡 3 次的事件。不同賽別互不連坐（E 冷卻中，C 的新公告仍可立即抓 C）。"""
    out = []
    for kind in EVENING_KINDS:
        evs = [e for e in open_events(state).values() if _kind_of(e["key"]) == kind]
        if not any(len(e.get("attempts") or []) < WWW_MAX_ATTEMPTS for e in evs):
            continue
        if not kind_cooled(state, kind, now):
            continue
        out.append(kind)
    return tuple(out)


def kind_cooled(state: Mapping, kind: str, now: datetime) -> bool:
    """賽別冷卻帳本（事件與 #292 先發時點共用一份）：該賽別上次請求與其未結事件的上次嘗試都已滿 20 分鐘。"""
    requests = state.get("www_requests") or {}
    evs = [e for e in open_events(state).values() if _kind_of(e["key"]) == kind]
    stamps = [_parse(requests.get(kind))] + [_parse(a) for e in evs for a in e.get("attempts") or []]
    stamps = [s for s in stamps if s is not None]
    return not stamps or now - max(stamps) >= WWW_COOLDOWN


# #365 S3（P-A-FETCH-GATE，需求方裁定 #343 6361673244 第 1 項＝甲；放行集合依 #365 規劃 4 §12 第 1 項、
# #343 PLAN-r6 §3.8）：A 在賽中抓 www 會把部分比分寫進 games（2026-A-304 於 09-07 19:50 被寫成 3：2）。
# **放行集合是白名單**：該晚每一場 A 都在集合內才放行。⛔ 不放 RESERVED——保留賽可能帶非零比分，放行後
# 整年抓取會把它整表送上正式站並被讀端判成完賽（#343 第 1 輪審核 F1）。START／SCHEDULED（含尚未開賽）、
# 未知字串、缺值、stats 讀取失敗一律擋（fail closed：只會讓 A 延到隔日 J1）。⛔ 不改寫成黑名單。
A_FETCH_RELEASE_STATUSES = frozenset({"FINISHED", "POSTPONED"})


# #365 審核 review-3 F2-R2（需求方裁定 6371248157）：A 列的 PreExeDate 只認 ``YYYY-MM-DDTHH:MM:SS``（stats 與
# docs/CPBL_SITE_MAP.md 觀測到的唯一格式），且須為有效日期時刻；⛔ 不支援 ISO 週日期（2026-W37-1…）、基本格式
# （20260907T183500）、時區尾碼等其他寫法——``fromisoformat`` 都會接受，但那樣「驗有效」與「判當晚」會用兩套解讀。
# 閘門的有效性檢查、同場取最新、當晚判定與排序**全部用這一個解析結果**，不再拿原字串或其切片。
# review-4（需求方裁定 6371670410）：只認 ASCII 數字。``\d`` 與 ``strptime`` 都會接受 Unicode 十進位數字
# （全形 ２０２６、阿拉伯文 ٢٠٢٦），所以用 ``[0-9]``＋``re.ASCII``，在 strptime 之前就擋下。
A_PRE_EXE_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}", re.ASCII)
A_PRE_EXE_FORMAT = "%Y-%m-%dT%H:%M:%S"


def _a_starts(g: Mapping) -> datetime | None:
    """A 列 ``starts_at``（PreExeDate，台北無時區字串）的嚴格解析；格式不符或不是有效日期時刻回 None。"""
    raw = g.get("starts_at")
    if not isinstance(raw, str) or not A_PRE_EXE_RE.fullmatch(raw):
        return None
    try:
        return datetime.strptime(raw, A_PRE_EXE_FORMAT)
    except ValueError:
        return None


def _latest_rows_per_game(rows: Iterable[tuple[Mapping, datetime]]) -> list[tuple[Mapping, datetime]]:
    """同一場多筆 stats 列時取最新 PreExeDate 那筆（比照 game_tm_shadow.dedupe_latest_per_game；比的是
    :func:`_a_starts` 的解析值）。同一時刻多筆時保留全部——呼叫端「任一筆非放行即擋」。"""
    by_key: dict[str, list[tuple[Mapping, datetime]]] = {}
    for g, at in rows:
        by_key.setdefault(f"{g.get('year')}-{g.get('kind_code')}-{g.get('game_sno')}", []).append((g, at))
    out: list[tuple[Mapping, datetime]] = []
    for group in by_key.values():
        latest = max(at for _, at in group)
        out.extend((g, at) for g, at in group if at == latest)
    return out


def a_fetch_blocked(state: Mapping, now: datetime) -> tuple[bool, str]:
    """該晚是否要擋下 A 的 www（結果、box／PA 明細、先發時點都算）。只讀狀態檔，不連網、不連 DB。

    reason：``probe_unavailable``（最近一次 stats 讀取失敗或已判不可用）／``a_date_unknown``（任一 A 列的
    PreExeDate 不是嚴格 ``YYYY-MM-DDTHH:MM:SS`` 有效日期時刻，見 :func:`_a_starts`：判不出它屬於哪一晚，
    #365 審核 F2／F2-R／F2-R2）／``a_reserved``／``a_in_progress_or_pending``（START、SCHEDULED）／
    ``a_status_unknown``（其他字串或缺值），後接場鍵與原字。

    讀的是 stats 的**原始** A 列（狀態檔 ``a_stats_rows``；舊狀態檔沒有時退回已去重的 ``schedule``）。每列只解析
    一次，同場取最新、當晚判定（解析值的日期＝該晚）與排序都用這個解析值；⛔ 不讀 ``game_date`` 字串。
    同時刻多筆時任一筆非放行即擋（:func:`_latest_rows_per_game`；#365 審核 F1）。
    只擋 A；E／C 與 stats 逐球重抓（``boxpa-tracking``）不受影響。⛔ 不提供關閉開關（卡面：⛔ 關閉
    P-A-FETCH-GATE 作為營運設定）；測試要比對無閘門行為時以 monkeypatch 換掉本函式。"""
    if int(state.get("probe_failures") or 0) > 0 or state.get("probe_status") == "probe_unavailable":
        return True, "probe_unavailable"
    night = night_of(now) or taipei(now).date()
    source = state.get("a_stats_rows")
    parsed: list[tuple[Mapping, datetime]] = []
    for g in (source if source is not None else state.get("schedule") or []):
        if g.get("kind_code") != "A":
            continue
        at = _a_starts(g)
        if at is None:
            return True, f"a_date_unknown:{g.get('year')}-A-{g.get('game_sno')}:{g.get('status') or '?'}"
        parsed.append((g, at))
    tonight = [(g, at) for g, at in _latest_rows_per_game(parsed) if at.date() == night]
    for g, _ in sorted(tonight, key=lambda r: (r[1], int(r[0].get("game_sno") or 0))):
        status = str(g.get("status") or "")
        if status in A_FETCH_RELEASE_STATUSES:
            continue
        why = ("a_reserved" if status == "RESERVED" else
               "a_in_progress_or_pending" if status in ("START", "SCHEDULED") else "a_status_unknown")
        return True, f"{why}:{g.get('year')}-A-{g.get('game_sno')}:{status or '?'}"
    return False, ""


def www_decision(state: Mapping, now: datetime) -> tuple[bool, str]:
    """有未結事件時，這次喚醒能不能連 www（每事件 ≤3 次、間隔 ≥20 分鐘、挑戰兩次停當晚）。
    可抓的賽別見 :func:`www_kinds`。"""
    if state.get("halted"):
        return False, "halted"
    if in_daily_guard(now):
        return False, "yield_to_daily"
    if www_blocked(state, now):
        return False, "blocked"
    if not www_kinds(state, now):
        return False, "cooldown_or_exhausted" if open_events(state) else "no_events"
    return True, "event"


def apply_detection(state: dict, events: list[Event], now: datetime,
                    local_first_seen: Mapping[str, str | None] | None = None, *,
                    resolved_by_chain: bool = False,
                    observed_keys: Iterable[str] | None = None,
                    chain_kinds: Iterable[str] | None = None) -> dict:
    """偵測結果併入狀態：新事件記 T1（stats 首次觀測＝官方發佈上界）；不再被偵測到的
    未結事件依來源結清。

    ``resolved_by_chain=True`` 只在**本鏈剛跑完 www** 之後的那次比對使用：此時消失的事件
    是本鏈處理的 → ``ingested``（等同步補 T3）。其他時候（下一次 plan 才發現消失）代表是
    別的路徑（例如隔日 10:10）補上的 → ``unreached``／``resolved_outside_evening_chain``，
    **不得算成同晚達成**，即使本鏈先前試過 www。

    ``observed_keys``＝本次 stats 實際回了哪些場次（#268 審核 F3）。「這一場這次沒被看到」不等於
    「差異已消失」：只有 stats 看得到該場、且不再報差異，才算結清；看不到的場次事件維持原狀、其異動
    訊號也保留上一輪的值（不因查詢窗口或來源漏列而被結清）。``None``＝呼叫端不提供（視同全部看得到）。
    ``chain_kinds``＝本鏈這次實際抓的賽別（F2）：只有這些賽別的事件可記為本鏈 ``ingested``。"""
    events_state = state.setdefault("events", {})
    current = {f"{e.type}:{e.key}": e for e in events}
    observed = None if observed_keys is None else set(observed_keys)
    # D1：本次偵測仍成立的異動（含已記未達者）＝應維持開啟的訊號；見 signal_rows。
    # 本次沒看到的場次沿用上一輪的異動（F3）。
    carried = [] if observed is None else [
        c for c in state.get("detected_changes") or [] if c["key"] not in observed]
    state["detected_changes"] = carried + [
        {"key": e.key, "field": f, "official_value": v}
        for e in events if e.type in SIGNAL_EVENT_TYPES for f, v in e.official]
    state["signals_dirty"] = True
    for ident, e in current.items():
        if ident in events_state and events_state[ident].get("state") == "open":
            events_state[ident]["official"] = dict(e.official)
        if ident not in events_state or events_state[ident].get("state") != "open":
            if ident in events_state and events_state[ident].get("state") in ("unreached",):
                continue  # 已記未達的事件不重開，避免同一事件無限重試
            events_state[ident] = {"type": e.type, "key": e.key, "game_date": e.game_date,
                                   "detail": list(e.detail), "official": dict(e.official),
                                   "state": "open",
                                   "t1_stats_first_seen": _iso(now), "t2_local_first_seen": None,
                                   "t3_synced": None, "attempts": [], "reason": None}
    for ident, rec in events_state.items():
        if rec.get("state") != "open" or ident in current:
            continue
        if observed is not None and rec["key"] not in observed:
            continue   # 本次 stats 沒有這一場：無從判斷差異是否消失，維持未結（F3）
        rec["t2_local_first_seen"] = (local_first_seen or {}).get(rec["key"]) or rec.get("t2_local_first_seen")
        by_chain = resolved_by_chain and (chain_kinds is None or _kind_of(rec["key"]) in set(chain_kinds))
        if by_chain and rec.get("attempts"):
            rec["state"] = "ingested"
        else:
            rec["state"] = "unreached"
            rec["reason"] = "resolved_outside_evening_chain"
    for rec in open_events(state).values():
        if len(rec.get("attempts") or []) >= WWW_MAX_ATTEMPTS:
            rec["state"] = "unreached"
            rec["reason"] = "www_no_final_after_max_attempts"
    return state


def plan(state: dict, now: datetime, *, probe: Callable[[], list[StatsGame]],
         load_local: Callable[[], dict[str, LocalGame]],
         local_first_seen: Callable[[], dict[str, str | None]] = dict,
         starter_enabled: bool = False,
         www_starts: Callable[[], Mapping[str, str | None]] = dict,
         watch_enabled: bool = False) -> tuple[str, str]:
    """一次喚醒的決策。回 (action, reason)；action ∈ idle／halted／scrape／sync。

    **沒有事件就不會回 scrape**（＝不連 www）；stats 讀不到時也不回 scrape（fail closed）。
    原本會閒置、但本機異動訊號表待同步時回 ``("sync", "signals_only")``（B1；不連 www）。
    唯一例外是 #292 A1 先發查核時點（``starter_enabled``，旗標檔）：到點即以同一個 scrape 動作
    抓該賽別，受同一組閘門約束（見 :func:`starter_kinds`）。
    #342 先發 23:00 時點（``watch_enabled``，旗標檔）同理：每場前一天 23:00 起抓一次（:func:`watch_kinds`），寫入只走
    只寫先發的寫入器，所以⛔ 不受 P-A-FETCH-GATE 約束，其餘閘門相同。
    """
    if state.get("halted"):
        return "halted", state["halted"].get("reason", "halted")
    due, why = probe_due(state, now)
    probe_failed = False
    if due:
        try:
            stats = probe()
        except ProbeUnavailable as exc:
            state["probe_failures"] = int(state.get("probe_failures") or 0) + 1
            state["last_probe_at"] = _iso(now)
            if state["probe_failures"] >= PROBE_UNAVAILABLE_AFTER:
                state["probe_status"] = "probe_unavailable"
            log.warning("stats 讀取失敗（第 %s 次）：%s", state["probe_failures"], exc)
            stats, probe_failed = None, True
        if stats is not None:
            state["probe_failures"] = 0
            state["probe_status"] = "ok"
            state["last_probe_at"] = _iso(now)
            state["schedule"] = [asdict(g) for g in stats]
            # #365 審核 F1：A 閘門要看未去重的原始列（同場同時刻衝突、缺日期都擋）；只存 A，舊碼不讀此鍵。
            state["a_stats_rows"] = [asdict(g) for g in getattr(stats, "all_rows", stats) if g.kind_code == "A"]
            apply_detection(state, detect_events(stats, load_local()), now, local_first_seen(),
                            observed_keys=[g.key for g in stats])
            sc.note_finished(state.setdefault("finished_first_seen", {}), state["schedule"], now)
    starter_due = refresh_starter_checkpoints(state, now, starter_enabled, www_starts)
    watch = refresh_starter_watch(state, now, watch_enabled)
    cps = state.get("starter_checkpoints") or {}
    # 對帳不等已停止當晚：只記錄偵測（T1），不再連 www、不再同步。
    if sync_blocked(state, now):
        sc.note_wait(cps, starter_due, "sync_blocked")
        return "idle", "sync_blocked_tonight"
    # 本機已變、尚未同步：不需要再碰 www，可直接同步（仍讓位 10:10）。
    if state.get("pending_sync") and not in_daily_guard(now):
        sc.note_wait(cps, starter_due, "pending_sync")
        return "sync", "pending_sync"
    if probe_failed:
        sc.note_wait(cps, starter_due, "probe_unavailable")
        return with_signal_sync(state, now, "idle", "probe_unavailable")   # 讀不到 stats 就不連 www
    # #365 P-A-FETCH-GATE：該晚不是每一場 A 都 FINISHED／POSTPONED → 這次不對 A 發 www（事件與先發時點都不抓 A）。
    # 擋下不計次、不寫 www_requests：全部終局後才抓，之後的重試照現行上限。
    a_blocked, a_why = a_fetch_blocked(state, now)
    state["a_fetch_gate"] = {"at": _iso(now), "reason": a_why} if a_blocked else None
    starter = starter_kinds(state, now, starter_due, blocked=("A",) if a_blocked else ())
    watch = watch_kinds(state, now, watch)
    ok, reason = www_decision(state, now) if open_events(state) else (False, "no_events")
    event_kinds = set(www_kinds(state, now) if ok else ())
    if a_blocked and "A" in event_kinds:
        event_kinds.discard("A")
        if not event_kinds:
            ok, reason = False, "a_fetch_gate"
    if ok or starter or watch:
        # 能連 www 就先抓（之後同一次喚醒的同步會一併帶上訊號表）；事件與時點同賽別合併成一次。
        kinds = event_kinds | starter | watch
        state["scrape_kinds"] = [k for k in EVENING_KINDS if k in kinds]   # scrape 只抓這些賽別（F2）
        state["starter_inflight"] = [i for i in starter_due if sc.kind_of(i) in kinds]
        if watch:
            # #342：23:00 抓取的賽別；不在事件／時點裡的（watch_only）由 scrape 走只寫先發的寫入器。A 一律走只寫先發
            # （審核 review-1 #3）：同晚 A 有事件／#292 時點時，既有 A 抓取會在 www_marker 失敗（#365 既有行為，本卡不改），
            # 所以這次喚醒的 A 只走 #342 路徑；A 的事件／時點這次不計次、照既有規則之後再抓。
            state["starter_watch"]["inflight"] = sorted(watch)
            state["starter_watch"]["watch_only"] = sorted(watch - ((event_kinds | starter) - {"A"}))
        return "scrape", reason if ok else "starter_checkpoint" if starter else "starter_watch"
    if open_events(state):
        return with_signal_sync(state, now, "idle", reason)
    return with_signal_sync(state, now, "idle", why if not due else "no_events")


def refresh_starter_checkpoints(state: dict, now: datetime, enabled: bool,
                                www_starts: Callable[[], Mapping[str, str | None]] = dict) -> list[str]:
    """#292 A1：旗標開啟時依狀態檔賽程產生已到點的時點紀錄、結清逾時者，回此刻應查的紀錄 id。
    旗標關 ⇒ 清掉開啟起點（之後再開只從新起點算，不補打關閉期間的時點），回空。"""
    state["starter_inflight"] = []
    if not enabled:
        state["starter_enabled_since"] = None
        return []
    since = _parse(state.get("starter_enabled_since"))
    if since is None:
        since = now
        state["starter_enabled_since"] = _iso(now)
    cps = state.setdefault("starter_checkpoints", {})
    try:
        starts = www_starts()
    except Exception:  # noqa: BLE001 — www 開賽鐘點只作並列紀錄；讀不到記 None，不擋時點
        log.exception("讀本機 www GameDateTimeS 失敗（只影響並列紀錄）")
        starts = {}
    sc.materialize(cps, state.get("schedule") or [], state.get("finished_first_seen") or {},
                   now, since, starts)
    sc.expire(cps, now)
    return sc.due(cps, now)


def refresh_starter_watch(state: dict, now: datetime, enabled: bool) -> set[str]:
    """#342：旗標開啟時把狀態檔賽程中已到 23:00 的目標併進紀錄、依最新賽程結清失效待辦，回此刻該抓的賽別（未過閘門）。
    不查本機 DB：本機已有先發不算已處理（可能是改期前的舊先發；審核 review-1 #1）。"""
    rec = state.get("starter_watch")
    if isinstance(rec, dict) and (rec.get("inflight") or rec.get("watch_only")):
        rec["inflight"], rec["watch_only"] = [], []   # 上一次的 23:00 抓取不得被這次 scrape 誤用
    if not enabled:
        return set()
    schedule = state.get("schedule") or []
    sw.refresh(state, now, sw.candidates(schedule, now, configured_evening_kinds()), schedule)
    return sw.due_kinds(state)


def watch_kinds(state: dict, now: datetime, due: Iterable[str]) -> set[str]:
    """#342 23:00 抓取的閘門：讓位 10:10、挑戰停（隔日 12:00）、賽別冷卻 20 分（共用帳本）。擋下只記原因、不計次。
    ⛔ 不看 P-A-FETCH-GATE：寫入器只寫先發與賽前修訂（:func:`starter_watch.write_starters`）。"""
    due = set(due)
    if not due:
        return set()
    if in_daily_guard(now) or www_blocked(state, now):
        sw.note_wait(state, due, "yield_to_daily" if in_daily_guard(now) else "www_blocked")
        return set()
    cooled = {k for k in due if kind_cooled(state, k, now)}
    sw.note_wait(state, due - cooled, "cooldown")
    return cooled


def starter_kinds(state: dict, now: datetime, due_ids: list[str],
                  blocked: Iterable[str] = ()) -> set[str]:
    """到點的先發時點此刻可抓的賽別。閘門與事件相同：讓位 10:10、挑戰停（隔日 12:00）、賽別冷卻
    20 分鐘（共用帳本）。擋下的只記等待原因、不計次（逾時才結清，見 :func:`starter_checkpoints.expire`）。

    ``blocked``＝#365 P-A-FETCH-GATE 此刻擋下的賽別（A）：與 ``yield_to_daily`` 同形，只記等待、不計次。"""
    blocked = set(blocked)
    cps = state.get("starter_checkpoints") or {}
    if not due_ids:
        return set()
    if in_daily_guard(now):
        sc.note_wait(cps, due_ids, "yield_to_daily")
        return set()
    if www_blocked(state, now):
        sc.note_wait(cps, due_ids, "www_blocked")
        return set()
    kinds = set()
    for kind in EVENING_KINDS:
        ids = [i for i in due_ids if sc.kind_of(i) == kind]
        if not ids:
            continue
        if kind in blocked:
            sc.note_wait(cps, ids, "a_fetch_gate")
        elif kind_cooled(state, kind, now):
            kinds.add(kind)
        else:
            sc.note_wait(cps, ids, "cooldown")
    return kinds


def signals_sync_due(state: Mapping, now: datetime) -> bool:
    """#268 B1：本機異動訊號表已與上次成功同步時不同，且此刻允許同步。

    與三表同一條路徑（已驗證備份→限定同步→data-only 對帳），也同樣受錯誤即停約束：halted 不做、
    對帳不等後當晚不做、讓位 10:10。``signals_unsynced`` 只由 :func:`publish_signals`（實際寫出變動）
    設定、由 :func:`record_sync`（同步成功）清除。"""
    return (bool(state.get("signals_unsynced")) and not state.get("halted")
            and not sync_blocked(state, now) and not in_daily_guard(now))


def with_signal_sync(state: Mapping, now: datetime, action: str, reason: str) -> tuple[str, str]:
    """閒置的決定遇上「訊號表待同步」→ 改為一次僅訊號變動的同步；其他決定原樣回傳。"""
    if action == "idle" and signals_sync_due(state, now):
        return "sync", "signals_only"
    return action, reason


def note_challenge(state: dict, now: datetime, errors: Iterable[Mapping]) -> bool:
    """挑戰類失敗入帳（結果鏈 www 與 #293 box／PA 明細 www 共用同一個「當晚兩次即停」計數）。"""
    challenge = any(_is_challenge(e) for e in errors)
    if challenge:
        state.setdefault("challenge_failures", []).append(_iso(now))
        # 「當晚」＝尚未到該次失敗的釋放時刻（隔日中午）的那幾次。
        tonight = [t for t in state["challenge_failures"] if www_blocked({"www_blocked_at": t}, now)]
        state["challenge_failures"] = tonight
        if len(tonight) >= CHALLENGE_LIMIT:
            state["www_blocked_at"] = _iso(now)
    return challenge


def record_scrape(state: dict, now: datetime, *, errors: list[dict], changed: bool,
                  stats_has_c: bool, local_c_rows: int, kinds: Iterable[str] = EVENING_KINDS) -> str:
    """一次 www 嘗試的結果入帳。回 changed／unchanged／failed。

    ``kinds``＝這次實際抓的賽別：只有這些賽別的未結事件記一次嘗試，並記賽別的請求時刻
    （:func:`www_kinds` 據此冷卻；#268 審核 F2）。沒抓到的賽別事件不記、不耗次數。

    「www 抓取成功（C 無錯）但本機 C 列仍為 0」依規劃 §4.6 **只停該項**：C 的 new_game 事件
    記未達並標 ``needs_owner_decision``，不換工具、不繞道，也不連坐 E 或同步。"""
    kinds = tuple(kinds)
    requests = state.setdefault("www_requests", {})
    for kind in kinds:
        requests[kind] = _iso(now)
    for rec in open_events(state).values():
        if _kind_of(rec["key"]) in kinds:
            rec.setdefault("attempts", []).append(_iso(now))
    note_challenge(state, now, errors)
    if changed:
        state["pending_sync"] = True
    c_error = any(e.get("kind") == "C" for e in errors)
    if "C" in kinds and stats_has_c and not c_error and local_c_rows == 0:   # 這次真的抓了 C 才算
        for rec in open_events(state).values():
            if rec["type"] == "new_game" and rec["key"].split("-")[1] == "C":
                rec["state"] = "unreached"
                rec["reason"] = "c_rows_still_zero_after_www_success"
        state["needs_owner_decision"] = {"at": _iso(now), "reason": "c_rows_still_zero_after_www_success"}
    if errors:
        return "failed"
    return "changed" if changed else "unchanged"


def _is_challenge(error: Mapping) -> bool:
    return any(m.lower() in str(error.get("error", "")).lower() for m in CHALLENGE_MARKERS)


def scrape_failures(errors: Iterable[Mapping], kinds: Iterable[str]) -> tuple[set[str], set[str]]:
    """#292 A1：這次抓取失敗的賽別與其中挑戰類失敗的賽別。沒帶賽別的錯誤視同所抓賽別全失敗。"""
    kinds = tuple(kinds)
    failed: set[str] = set()
    challenged: set[str] = set()
    for e in errors:
        hit = {str(e["kind"])} if e.get("kind") else set(kinds)
        failed |= hit
        if _is_challenge(e):
            challenged |= hit
    return failed, challenged


SYNC_RECONCILE_MISMATCH = 68   # refresh-cpbl-prod.sh POSTSEASON_RESULTS_ONLY 的 data-only 對帳不等


def sync_blocked(state: Mapping, now: datetime) -> bool:
    """對帳不等後「停止當晚」：與挑戰類封鎖同一個釋放時刻（隔日 12:00，每日鏈已跑過）。"""
    return www_blocked({"www_blocked_at": state.get("sync_blocked_at")}, now)


def record_sync(state: dict, now: datetime, code: int) -> str:
    """同步結果入帳（核定規劃 §4.3 錯誤即停）。

    * 0 → 補 T3、結清 pending。
    * 68（data-only 對帳不等）→ 記失敗並**停止當晚**（``blocked``）；pending 保留，隔日 12:00 後重試。
    * 其他非零（64–67、psql／schema 錯誤、備份失敗…）→ ``halted``：立即停、bootout、交人工。
    """
    if code == SYNC_RECONCILE_MISMATCH:
        state["sync_blocked_at"] = _iso(now)
        return "blocked"
    if code != 0:
        state["halted"] = {"at": _iso(now), "reason": f"sync_exit_{code}"}
        return "halted"
    state["pending_sync"] = False
    # B1：這次同步已把當下的本機訊號表帶到正式站。下一行的解決若再改動本機表，會由
    # publish_signals 重新標記，下次喚醒再走一次僅訊號變動的同步（對帳通過才解決＝裁定 D1 的順序）。
    state["signals_unsynced"] = False
    for rec in (state.get("events") or {}).values():
        if rec.get("state") == "ingested" and not rec.get("t3_synced"):
            rec["t3_synced"] = _iso(now)
            rec["state"] = "synced"
    state["signals_dirty"] = True   # 同步對帳通過：本鏈入庫的異動訊號在這一刻解決（D1）
    return "synced"


def signal_rows(state: Mapping) -> list[dict]:
    """D1：應維持「未解決」的官方異動訊號（純函式；其餘由 ``change_signals.write_signals`` 解決）。

    * 最近一次偵測仍成立的新場次／異動——包括已記未達（www 次數用盡、C 列仍為 0）者：官方已變、
      本站仍未反映，頁面就必須說待更新。
    * 本鏈已把它抓進本機、但同步對帳尚未通過（``ingested``）者：正式站還沒有，等 :func:`record_sync`
      回 synced 才解決（需求方裁定：同步對帳通過寫 resolved_at）。

    其他（已 synced、或由隔日 10:10 等其他路徑補上而偵測不再成立）都不在集合內＝解決。
    """
    rows: dict[tuple[str, str], str | None] = {}
    for change in state.get("detected_changes") or []:
        rows[(change["key"], change["field"])] = change.get("official_value")
    for rec in (state.get("events") or {}).values():
        if rec.get("state") == "ingested" and rec.get("type") in SIGNAL_EVENT_TYPES:
            for fld, value in (rec.get("official") or {}).items():
                rows.setdefault((rec["key"], fld), value)
    out = []
    for (key, fld), value in sorted(rows.items()):
        _, kind, sno = key.split("-")
        out.append({"kind_code": kind, "game_sno": int(sno), "field": fld, "official_value": value})
    return out


def timeline(state: Mapping) -> list[dict]:
    """狀態檔的四時點摘要（T4 需正式 Chrome 抽樣，這裡恆為 None）。日期照實，不改寫成賽事日。"""
    out = []
    for rec in (state.get("events") or {}).values():
        out.append({"key": rec["key"], "type": rec["type"], "game_date": rec.get("game_date"),
                    "state": rec.get("state"), "reason": rec.get("reason"),
                    "t1_stats_first_seen": rec.get("t1_stats_first_seen"),
                    "t2_local_first_seen": rec.get("t2_local_first_seen"),
                    "t3_synced": rec.get("t3_synced"), "t4_user_visible": None,
                    "www_attempts": len(rec.get("attempts") or [])})
    return sorted(out, key=lambda r: (r["t1_stats_first_seen"] or "", r["key"]))


# =========================================================================== #365 動作條件（純函式）
#
# 晚間鏈常設化後，每次喚醒先看「今晚有沒有事」：今日賽程檔（WP1／#364 的 J1 每日寫出；只讀檔，⛔ 不
# import cpbl.db／httpx）有晚間賽別的排定場，或狀態檔有待辦 → 照現行鏈跑；兩者皆無 → ``quiet``（不寫狀態檔、
# 不連 DB、不連 stats）。賽程檔缺、壞、日期不是該晚 → 退回連本機 DB 判定（``fallback_db``），⛔ 不判 quiet：
# J1 沒跑（例：Mac 睡過 10:10）不得連坐晚間鏈。「今晚」用 :func:`night_of`（一晚＝12:00～次日 09:45），
# 延長賽跨過 24:00、隔天又無賽時，00:00 後仍屬同一晚（照日曆日判會在 00:00 後 quiet、漏掉該場終局）。

TODAY_SCHEDULE_ENV = "POSTSEASON_TODAY_SCHEDULE"
# #364（WP1，J1 每日鏈）寫出的今日賽程檔；介面依 #365 規劃 4 §5.1（#364 exec-1 交付、尚未經審核）。
# 只認 ``schema_version == 1``、``stage`` ∈ decide／after_scrape；排定場＝``games[]`` 中晚間賽別且 ``game_date == date``，
# ⛔ 不看 ``present_status``（延賽／保留由 stats 與 P-A-FETCH-GATE 處理）；其他欄位忽略。不符一律 fallback_db。
TODAY_SCHEDULE_DEFAULT = "logs/daily-schedule-today.json"
TODAY_SCHEDULE_VERSION = 1
TODAY_SCHEDULE_STAGES = ("decide", "after_scrape")


@dataclass(frozen=True)
class ScheduledGame:
    year: int
    kind_code: str
    game_sno: int
    game_date: str

    @property
    def key(self) -> str:
        return f"{self.year}-{self.kind_code}-{self.game_sno}"


@dataclass(frozen=True)
class TodaySchedule:
    date: str
    games: tuple[ScheduledGame, ...]
    closed_leagues: tuple[str, ...] = ()   # #391：每日鏈判定的已收官軍（缺鍵＝無）


def today_schedule_path() -> Path:
    return Path(os.environ.get(TODAY_SCHEDULE_ENV) or TODAY_SCHEDULE_DEFAULT)


def read_today_schedule(path: Path) -> tuple[TodaySchedule | None, str]:
    """純讀檔。回 ``(schedule, problem)``；檔案缺或形狀不符 → ``(None, "schedule_missing"／"schedule_invalid")``。

    形狀不符（含 ``schema_version`` 不是 1、``stage`` 不認得）一律整檔作廢（不挑能用的列）：半套清單會讓
    「這場不在檔裡」被誤讀成今晚沒有比賽。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "schedule_missing"
    except (OSError, ValueError):
        return None, "schedule_invalid"
    try:
        version = raw["schema_version"]
        if isinstance(version, bool) or version != TODAY_SCHEDULE_VERSION:
            return None, "schedule_invalid"
        if raw.get("stage") not in TODAY_SCHEDULE_STAGES:
            return None, "schedule_invalid"
        day = date.fromisoformat(str(raw["date"])).isoformat()
        rows = raw["games"]
        if not isinstance(rows, list):
            return None, "schedule_invalid"
        games = []
        for g in rows:
            sno, year = g["game_sno"], g.get("year", int(day[:4]))
            if isinstance(sno, bool) or not isinstance(sno, int) or isinstance(year, bool) or not isinstance(year, int):
                return None, "schedule_invalid"
            games.append(ScheduledGame(year, str(g["kind_code"]), sno,
                                       date.fromisoformat(str(g["game_date"])).isoformat()))
        closed = raw.get("closed_leagues", [])
        if not isinstance(closed, list) or any(c not in ("major", "farm") for c in closed):
            return None, "schedule_invalid"
    except (KeyError, TypeError, ValueError):
        return None, "schedule_invalid"
    return TodaySchedule(day, tuple(games), tuple(closed)), ""


def _kind_order(kinds: Iterable[str]) -> tuple[str, ...]:
    kinds = set(kinds)
    return tuple(k for k in EVENING_KINDS if k in kinds)


def pending_work(state: Mapping, now: datetime) -> tuple[list[str], set[str]]:
    """狀態檔裡跨次留下、還要晚間鏈處理的待辦（純函式）：回 ``(原因, 所屬賽別)``。

    halted／pending_sync／signals_unsynced 照現行規則處理（halted 由 plan 回 halted）；未結事件；目標窗內
    （:func:`boxpa_window`）未到終態的 box／PA 紀錄。過窗的 box／PA 紀錄不算待辦：它們下一次被讀到就會記
    ``handed_to_daily_chain``，不該讓休賽季每次喚醒都連 DB。"""
    reasons: list[str] = []
    kinds: set[str] = set()
    for flag in ("halted", "pending_sync", "signals_unsynced"):
        if state.get(flag):
            reasons.append(flag)
    events = open_events(state)
    if events:
        reasons.append("open_events")
        kinds |= {_kind_of(e["key"]) for e in events.values()}
    boxpa = [k for k, r in (state.get("boxpa") or {}).items()
             if r.get("state") not in BOXPA_TERMINAL and boxpa_window(r.get("game_date"), now)]
    if boxpa:
        reasons.append("boxpa_open")
        kinds |= {_kind_of(k) for k in boxpa}
    return reasons, kinds


def closed_tonight(state: Mapping, schedule: TodaySchedule | None, night: date | None) -> frozenset[str]:
    """#391：該晚已收官的軍＝今日賽程檔 ``closed_leagues``（日期須是該晚）∪ 狀態檔 ``league_closed``（同一晚才算）。"""
    if night is None:
        return frozenset()
    closed: set[str] = set()
    if schedule is not None and schedule.date == night.isoformat():
        closed |= set(schedule.closed_leagues)
    rec = state.get("league_closed") or {}
    if isinstance(rec, Mapping) and rec.get("night") == night.isoformat():
        closed |= set(rec.get("leagues") or ())
    return frozenset(closed)


def _open_evening_kinds(kinds: Iterable[str], closed: Iterable[str]) -> set[str]:
    from cpbl.season_close import KIND_LEAGUE

    closed = set(closed)
    return {k for k in kinds if KIND_LEAGUE.get(k) not in closed}


def evening_gate(state: Mapping, now: datetime, schedule: TodaySchedule | None, *,
                 problem: str = "", kinds: Iterable[str] = EVENING_KINDS,
                 db_lookup: Callable[[date], set[str]] | None = None) -> tuple[str, str, tuple[str, ...]]:
    """#365 S2 動作條件：回 ``(decision, reason, kinds)``；decision ∈ ``quiet``／``run``／``fallback_db``。

    * ``kinds``（回傳）＝該晚有排定的晚間賽別 ∪ 待辦所屬賽別，供 stats 只查這些賽別（驗收 c）。
      有待辦而沒有可歸屬的賽別（例：只有 pending_sync）時回全部晚間賽別（＝現行行為）。
    * ``db_lookup``＝賽程檔不可用時查本機 DB 的函式（``None``＝不查；``plan --dry`` 用）。"""
    allowed = _kind_order(kinds)
    night = night_of(now)
    reasons, pending_kinds = pending_work(state, now)
    pending_kinds &= set(allowed)

    def run(decision: str, why: str, scheduled: set[str]) -> tuple[str, str, tuple[str, ...]]:
        if not scheduled and not reasons:
            return "quiet", why, ()
        out = _kind_order(scheduled | pending_kinds) or allowed
        detail = ",".join(([f"scheduled:{''.join(_kind_order(scheduled))}"] if scheduled else []) + reasons)
        return decision, f"{why}；{detail}", out

    if night is None:
        return run("run", "outside_night", set())
    if schedule is not None and schedule.date != night.isoformat():
        schedule, problem = None, "schedule_stale"
    # #391：已收官軍的賽別不算排定場（G6 決勝後的 G7 殘留列、收官後的同晚喚醒）；待辦照常讓鏈醒。
    closed = closed_tonight(state, schedule, night)
    scheduled_ok = _open_evening_kinds(allowed, closed)
    note = f"（收官：{','.join(sorted(closed))}）" if closed else ""
    if schedule is not None:
        scheduled = {g.kind_code for g in schedule.games
                     if g.kind_code in scheduled_ok and g.game_date == night.isoformat()}
        return run("run", f"schedule {schedule.date}{note}", scheduled)
    problem = problem or "schedule_missing"
    if db_lookup is None:
        return "fallback_db", f"{problem}；dry 不查 DB", _kind_order(pending_kinds)
    return run("fallback_db", f"{problem}；本機 DB {night.isoformat()}{note}", set(db_lookup(night)) & scheduled_ok)


def gate_targets(schedule: TodaySchedule | None, now: datetime,
                 kinds: Iterable[str] = EVENING_KINDS) -> list[str]:
    """``plan --dry`` 的目標場：賽程檔中該晚有排定、屬晚間賽別的場鍵（依 A、E、C 與場次排序）。"""
    night = night_of(now)
    if schedule is None or night is None or schedule.date != night.isoformat():
        return []
    allowed = _kind_order(kinds)
    games = [g for g in schedule.games if g.kind_code in allowed and g.game_date == night.isoformat()]
    return [g.key for g in sorted(games, key=lambda g: (allowed.index(g.kind_code), g.game_sno))]


# =========================================================================== #391 二軍總冠軍賽 F 夜抓＋當晚收官

FARM_FINAL_KIND = "F"
# R2 裁定「晚間鏈 23:00 抓一次 F」：沿用既有 #342 先發 23:00 時點（同一常數，不另設鐘點）。這是**起點**不是截止：
# 23:00 之後到該晚結束（次日 09:45）都可抓（失敗依上限重試）。
FARM_FINAL_FETCH_AT = sw.FIRE_AT


def farm_final_due(state: Mapping, now: datetime, schedule: TodaySchedule | None, *,
                   db_lookup: Callable[[date], bool] | None = None) -> tuple[bool, str]:
    """這次喚醒要不要抓 F（純函式；``db_lookup``＝賽程檔不可用時查本機該晚有無 F 列）。

    條件：該晚（:func:`night_of`）台北 23:00 起、該晚有 F 排定、二軍未收官、本晚尚未成功抓過、嘗試 < 3 次且距上次 ≥20 分；
    並受讓位 10:10、挑戰停、對帳不等停、halted 約束。"""
    night = night_of(now)
    if night is None:
        return False, "outside_night"
    if taipei(now) < datetime.combine(night, FARM_FINAL_FETCH_AT, tzinfo=TAIPEI):
        return False, "before_23"
    if "farm" in closed_tonight(state, schedule, night):
        return False, "farm_closed"
    if schedule is not None and schedule.date == night.isoformat():
        has_f = any(g.kind_code == FARM_FINAL_KIND and g.game_date == night.isoformat() for g in schedule.games)
    elif db_lookup is not None:
        try:
            has_f = bool(db_lookup(night))
        except Exception:  # noqa: BLE001 — 退路讀不到 DB：這次不抓（隔日 10:10 每日鏈照抓 F），不讓晚間鏈 exit 70
            log.warning("F 夜抓退路查本機失敗（這次不抓）", exc_info=True)
            return False, "schedule_lookup_error"
    else:
        return False, "schedule_unavailable"
    if not has_f:
        return False, "no_f_tonight"
    rec = state.get("farm_final") or {}
    same = isinstance(rec, Mapping) and rec.get("night") == night.isoformat()
    attempts = [a for a in (rec.get("attempts") or []) if a] if same else []
    if same and rec.get("done_at"):
        return False, "done_tonight"
    if len(attempts) >= WWW_MAX_ATTEMPTS:
        return False, "attempts_exhausted"
    if state.get("halted"):
        return False, "halted"
    if sync_blocked(state, now):
        return False, "sync_blocked"
    if in_daily_guard(now):
        return False, "yield_to_daily"
    if www_blocked(state, now):
        return False, "www_blocked"
    last = max((_parse(a) for a in attempts), default=None)
    if last is not None and now - last < WWW_COOLDOWN:
        return False, "cooldown"
    return True, "farm_final_23"


def mark_farm_final_inflight(state: dict, now: datetime) -> None:
    night = night_of(now)
    rec = state.get("farm_final") or {}
    if not isinstance(rec, dict) or rec.get("night") != (night.isoformat() if night else None):
        rec = {"night": night.isoformat() if night else None, "attempts": [], "done_at": None}
    rec["inflight"] = True
    state["farm_final"] = rec


def record_farm_final(state: dict, now: datetime, *, errors: list[dict], changed: bool) -> str:
    """一次 F 夜抓入帳。回 changed／unchanged／failed。挑戰類失敗與結果鏈共用「當晚兩次即停」。"""
    rec = state.get("farm_final") or {}
    rec.setdefault("attempts", []).append(_iso(now))
    rec["inflight"] = False
    state["farm_final"] = rec
    note_challenge(state, now, errors)
    state.setdefault("www_requests", {})[FARM_FINAL_KIND] = _iso(now)
    if errors:
        rec["last_error"] = str(errors[0].get("error"))[:200]
        return "failed"
    rec["done_at"] = _iso(now)
    if changed:
        state["pending_sync"] = True
        return "changed"
    return "unchanged"


def note_league_closed(state: dict, now: datetime, closure: Mapping | None) -> list[str]:
    """同步成功後重算的收官入帳（只對同一晚有效）：同晚後續喚醒的動作條件據此排除該軍賽別。回本晚已收官的軍。"""
    night = night_of(now)
    if night is None or not closure:
        return []
    from cpbl.season_close import LEAGUES, closed_leagues

    closed = closed_leagues(closure)
    rec = state.get("league_closed") or {}
    prev = set(rec.get("leagues") or ()) if isinstance(rec, Mapping) and rec.get("night") == night.isoformat() else set()
    leagues = [lg for lg in LEAGUES if lg in closed | prev]
    if leagues:
        state["league_closed"] = {"night": night.isoformat(), "leagues": leagues,
                                  "at": rec.get("at") if prev else _iso(now)}
    return leagues


def read_closure(now: datetime | None = None) -> dict | None:
    """:func:`cpbl.season_close.league_closure`；讀不到 ⇒ None（fail open：不切）。"""
    from cpbl import season_close

    try:
        return season_close.league_closure(now=now)
    except Exception:  # noqa: BLE001 — 收官判定失敗不得讓晚間鏈 exit 70；方向＝不切
        log.exception("聯盟收官判定讀不到（視為未收官）")
        return None


def local_farm_final_scheduled(night: date) -> bool:
    """F 夜抓的退路（賽程檔不可用時，且只在 23:00 後問）：本機該晚有無 F 列（唯讀）。"""
    from cpbl.db import conn

    with conn() as c:
        rows = c.execute("SELECT 1 FROM cpbl.games WHERE kind_code = ANY(%s) AND game_date = %s LIMIT 1",
                         ([FARM_FINAL_KIND], night)).fetchall()
    return bool(rows)


# =========================================================================== #365 每晚首次同步前備份一次（P-EVENING-BACKUP）
#
# 需求方裁定 #343 6361011713 第 2 項（6361069621：A／E／C 一律適用）：同一晚只在第一次寫正式站的同步前做整庫備份，
# 之後的同步沿用該晚「已驗證」的備份。不變量（PLAN-r4 §3.3 4a）：
#   * 一晚＝:func:`night_of`；09:45–12:00 不屬任何一晚 ⇒ 一律重備。
#   * 沿用的前提：狀態檔 ``night_backup`` 的 night 等於此刻的晚、檔案仍在、sha256 相符；任一不成立就重備（fail closed）。
#     refresh-cpbl-prod.sh 在**同一行程**、緊接同步之前再驗一次（存在／位於本次 BACKUP_DIR／sha256），才是最後一道。
#   * 首次備份在驗證前就失敗 ⇒ 不會產生紀錄、不記 ``night_backup``，下一次同步仍算「首次」。
# 回退（PLAN-r4 §6.2）：旗標檔 :func:`backup_per_sync_flag` 存在＝每次同步都備份（下次喚醒生效，不需重新 bootstrap）。

BACKUP_PER_SYNC_FLAG_ENV = "POSTSEASON_BACKUP_PER_SYNC_FLAG"
BACKUP_RECORD_ENV = "POSTSEASON_BACKUP_RECORD"


def backup_per_sync_flag() -> Path:
    return Path(os.environ.get(BACKUP_PER_SYNC_FLAG_ENV) or "logs/postseason-evening-backup-per-sync.enabled")


def file_sha256(path: str | Path) -> str | None:
    """檔案的 sha256（不存在或讀不到 → None）。"""
    import hashlib

    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return None
    return digest.hexdigest()


def backup_plan(state: Mapping, now: datetime, *, per_sync: bool = False,
                sha_of: Callable[[str], str | None] = file_sha256) -> tuple[str, str, str]:
    """這次同步前要不要備份：回 ``("reuse", sha256, path)`` 或 ``("backup", "", "")``（純判斷，不寫）。"""
    night = night_of(now)
    nb = state.get("night_backup") or {}
    path, want = str(nb.get("path") or ""), str(nb.get("sha256") or "")
    if (per_sync or night is None or nb.get("night") != night.isoformat() or not path or not want
            or sha_of(path) != want):
        return "backup", "", ""
    return "reuse", want, path


def apply_backup_record(state: dict, now: datetime, record: Path | None) -> str | None:
    """refresh-cpbl-prod.sh 寫的備份紀錄（一行 ``new|reuse <sha256> <path>``）入帳；回 mode 或 None。

    ``new`` ⇒ 記 ``night_backup``（該晚＝:func:`night_of`；09:45–12:00 不記，下一次照樣重備）。紀錄缺或格式不符 ⇒
    不記（備份在驗證前失敗就不會有紀錄＝下一次仍算首次）。每次使用另記 ``backup_uses``，``finish`` 寫進本機
    refresh_log 後清空（「沿用 night_backup=…」／「新備份」，PLAN-r4 4a 第 3 點）。"""
    if record is None or not record.exists():
        return None
    parts = record.read_text(encoding="utf-8").strip().split(" ", 2)
    if len(parts) != 3 or parts[0] not in ("new", "reuse") or len(parts[1]) != 64 or not parts[2]:
        log.warning("備份紀錄格式不符，不入帳：%r", parts)
        return None
    mode, sha, path = parts
    night = night_of(now)
    if mode == "new" and night is not None:
        state["night_backup"] = {"night": night.isoformat(), "path": path, "sha256": sha, "at": _iso(now)}
    state.setdefault("backup_uses", []).append({"at": _iso(now), "mode": mode, "path": path})
    return mode


def _backup_record_path() -> Path | None:
    raw = os.environ.get(BACKUP_RECORD_ENV)
    return Path(raw) if raw else None


# =========================================================================== #293 目標場 box／PA 階段（純函式）
#
# 結果鏈（上面）只同步 games／狀態軌跡／訊號表；本段在其後對「本機已完賽、box 或 PA 尚未送達
# production」的目標場做兩步（核定規劃 PLAN r2 §5 WP3）：
#   1. 明細 www（既有 _postseason_detail_step）：每場每晚 ≤3 次、間隔 ≥20 分鐘；挑戰類失敗與結果鏈共用
#      「當晚兩次即停」（note_challenge）；讓位 10:10（DAILY_GUARD）。
#      ⭐ 賽別冷卻也與結果鏈／#292 先發時點共用同一本帳（kind_cooled／www_requests；需求方裁定 C2，
#      #293 issuecomment-6186074916）：同賽別任兩次 www 冷啟動間隔 ≥20 分鐘，不論是誰發的。
#   2. 本機明細到齊 → PA build（既有 build_scope）→ **之後**才決定這次送哪些來源 → scoped 同步
#      （refresh-cpbl-prod.sh POSTSEASON_BOXPA_ONLY）。剛 build 出的 PA 與 box 在同一次同步送出
#      （#293 再審 R1）。額度**以場計**（需求方裁定 6196379928）：每場每晚最多 2 次 production 同步
#      （1 次同步＋1 次重送），重送只送尚未送達的來源。
# 錯誤語意沿操作包 v2：psql／schema／備份／本機自檢失敗 → halted（與結果鏈同一個 halted，bootout 交人工）；
# 對帳不等在重送後仍不等 → 只把該場該來源記 delivered_conflict，不擋結果鏈。
# 目標場只取「台北今日」的場，以及「昨日、且尚未到 DAILY_GUARD」的場；過了 09:45 仍未終態的場交給
# 隔日 10:10 每日鏈（handed_to_daily_chain，照實記同晚未達）。沒有鐘點截止：24:00 後照常處理。

BOXPA_WWW_MAX_ATTEMPTS = WWW_MAX_ATTEMPTS        # 每場每晚 www 明細 ≤3 次（A2 上限）
BOXPA_WWW_COOLDOWN = WWW_COOLDOWN                # 間隔 ≥20 分鐘
BOXPA_MAX_SENDS = 2                              # 每場每晚 production 同步 1 次＋1 次重送（以場計）
BOXPA_RESEND_CODES = (68, 72)                    # 對帳不等／ssh 連線失敗
BOXPA_NOT_FINAL = 73                             # production 尚未完賽：不算一次嘗試
BOXPA_MAX_SECONDS = 20 * 60                      # scoped 同步超過 20 分鐘即停（PLAN §13 停止條件 4）
# 逐球晚到的重抓間隔（#293 fix-5）：沿用明細的 20 分鐘節奏。只打 stats 單場端點（無 HiNet 挑戰），
# ⛔ 不連 www、不寫 C2 賽別冷卻帳本、不佔明細 www 的 3 次額度；次數不另設上限，由目標窗（隔日 09:45
# 讓位每日鏈）收尾。
BOXPA_TRACKING_POLL = BOXPA_WWW_COOLDOWN
# #365 S5（P-TM-RECHECK，需求方裁定 #343 6361011713 第 3 項；其中進階排行的部分已由 6361673244 第 2 項撤回）：
# 本機首見完賽後滿 N 分（預設 45）再向 stats 抓一次逐球——官方 TrackMan 晚到時，第一次明細抓到的是不完整版本。
# 只走既有 boxpa-tracking（只打 stats、不連 www、不寫 C2 帳本，不受 P-A-FETCH-GATE 影響）；之後照既有
# PA build → plan → sync，同步額度仍是 BOXPA_MAX_SENDS（不新增重試）。A 借用同一參數（PLAN-r4 §3.3 步驟 4）。
TM_RECHECK_ENV = "POSTSEASON_TM_RECHECK_MIN"
TM_RECHECK_DEFAULT_MIN = 45
BOXPA_TERMINAL = ("delivered", "correction_pending", "conflict", "unreached")
# 來源同晚又變時可重新打開的終態（#293 fix-4，需求方裁定 6204889879「本機記『更正待同步』」）。
BOXPA_REOPENABLE = ("delivered", "correction_pending")
_NEEDS_SEND = ("no_prod_evidence", "not_synced", "reconcile_mismatch_retrying", "local_changed_since_sync")


def tm_recheck_minutes(raw: str | None = None) -> int:
    """``POSTSEASON_TM_RECHECK_MIN``（正整數分鐘；空＝45）。其他值 ``ValueError``（CLI 轉 exit 64）。"""
    raw = os.environ.get(TM_RECHECK_ENV) if raw is None else raw
    if raw is None or not raw.strip():
        return TM_RECHECK_DEFAULT_MIN
    if not raw.strip().isdigit() or int(raw) <= 0:
        raise ValueError(f"{TM_RECHECK_ENV} 必須是正整數分鐘：{raw!r}")
    return int(raw)


def tm_recheck_due(anchor: datetime | None, now: datetime, minutes: int, done: bool) -> bool:
    """首見完賽 ``anchor`` 後滿 ``minutes`` 分、且尚未在那之後抓過逐球 → 該重抓（純函式）。"""
    return not done and anchor is not None and now >= anchor + timedelta(minutes=minutes)


def tm_anchor(state: Mapping, key: str) -> datetime | None:
    """TM 重抓錨點＝本機首見完賽：``finished_first_seen`` 的 ``finished_at``，沒有時用 ``first_seen_finished_at``
    （首次看到就已完賽；#292 的 F+60 刻意不用它，這裡用途不同——只決定何時再抓一次逐球）。舊版字串值同義。"""
    rec = (state.get("finished_first_seen") or {}).get(key)
    if isinstance(rec, str):
        return _parse(rec)
    if isinstance(rec, Mapping):
        return _parse(rec.get("finished_at") or rec.get("first_seen_finished_at"))
    return None


def boxpa_tm_recheck_due(state: Mapping, rec: Mapping, now: datetime, minutes: int | None = None) -> bool:
    """這一場的 P-TM-RECHECK 是否到期：錨點後滿 N 分，且尚未排過（``tm_recheck`` 紀錄存在＝已排／已做，只做一次）。"""
    anchor = tm_anchor(state, rec["key"])
    minutes = tm_recheck_minutes() if minutes is None else minutes
    return tm_recheck_due(anchor, now, minutes, done=rec.get("tm_recheck") is not None)


def boxpa_tm_recheck_pending(rec: Mapping) -> bool:
    """已到期、還沒真的抓（:func:`boxpa_plan` 對它回 ``tracking``）。"""
    tm = rec.get("tm_recheck") or {}
    return bool(tm) and tm.get("fetched_at") is None


def _tm_recheck_settle(rec: dict) -> None:
    """抓過之後依重算的分類記 outcome（只記一次）：來源有變且仍有額度 → changed；有變但額度已用完 →
    quota_exhausted（不第三次同步，交隔日每日鏈）；沒變 → unchanged。``failed`` 由 :func:`boxpa_record_tracking` 記。"""
    tm = rec.get("tm_recheck") or {}
    if not tm.get("fetched_at") or tm.get("outcome"):
        return
    changed = [x for x in ("box", "pa") if ((rec.get("sources") or {}).get(x) or {}).get("reason") in _NEEDS_SEND]
    tm["outcome"] = ("unchanged" if not changed else "changed" if boxpa_game_can_sync(rec) else "quota_exhausted")


def boxpa_window(game_date: str | None, now: datetime) -> bool:
    """這場是不是今晚的目標（台北今日；或昨日且尚未到 10:10 讓位窗）。"""
    if not game_date:
        return False
    local = taipei(now)
    today = local.date()
    d = datetime.fromisoformat(game_date).date()
    return d == today or (d == today - timedelta(days=1) and local.time() < DAILY_GUARD[0])


def _boxpa_rec(state: dict, key: str, game_date: str | None) -> dict:
    return state.setdefault("boxpa", {}).setdefault(key, {
        "key": key, "game_date": game_date, "state": "open", "reason": None,
        "detail_attempts": [], "tracking_attempts": [], "sends": [], "manifest": None, "final_prod_at": None,
        "sources": None})


def boxpa_sends(rec: Mapping, source: str) -> list[dict]:
    return [s for s in rec.get("sends") or [] if source in s.get("sources", ()) and s.get("code") != BOXPA_NOT_FINAL]


def boxpa_syncs(rec: Mapping) -> list[dict]:
    """這一場今晚實際發生的 production 同步（73＝production 未完賽、未備份未寫入，不算）。"""
    return [s for s in rec.get("sends") or [] if s.get("code") != BOXPA_NOT_FINAL]


def boxpa_exhausted(rec: Mapping) -> set[str]:
    """額度以場計：該場兩次同步都用了，仍未送達的來源就不會再送。"""
    return {"box", "pa"} if len(boxpa_syncs(rec)) >= BOXPA_MAX_SENDS else set()


def boxpa_game_can_sync(rec: Mapping) -> bool:
    syncs = boxpa_syncs(rec)
    if not syncs:
        return True
    if len(syncs) >= BOXPA_MAX_SENDS:
        return False
    return syncs[-1].get("code") in (0, *BOXPA_RESEND_CODES)


def boxpa_can_send(rec: Mapping, source: str) -> bool:
    """相容舊呼叫：額度以場計，與來源無關。"""
    return boxpa_game_can_sync(rec)


def boxpa_wants(rec: Mapping) -> list[str]:
    """這一場此刻要送的來源（尚未送達者）；該場同步額度（1 次＋1 次重送，以場計）用完就回空。"""
    if not boxpa_game_can_sync(rec):
        return []
    src = rec.get("sources") or {}
    return [s for s in ("box", "pa") if (src.get(s) or {}).get("reason") in _NEEDS_SEND]


def boxpa_box_ready(rec: Mapping) -> bool:
    """本機 box 核心表已到齊（不論是否已送達）；未完賽或缺表都不是。"""
    reason = str(((rec.get("sources") or {}).get("box") or {}).get("reason") or "")
    return bool(rec.get("sources")) and not reason.startswith("local_box_incomplete") and reason != "not_final"


def boxpa_pa_build_candidates(open_recs: Mapping[str, Mapping]) -> list[str]:
    """這次喚醒要交給既有 PA builder 的場：今晚開著、box 已到齊的**所有**目標場（#293 再審 G1）。

    ⛔ 不得只挑「尚無 published」的場：已 published 的場在 box 更新（livelog 官方更正、tracking 晚到）後，
    要由 builder 自己判斷是 republish 還是記 reconciliation_required（``_pa_build_targets`` 的當日窗不論
    published 一律重選，正是為此）。builder 對來源未變的場冪等略過。不看同步額度：額度用完也要讓分類照實。"""
    return [k for k, r in sorted(open_recs.items()) if boxpa_box_ready(r)]


def boxpa_needs_pa_build(rec: Mapping) -> bool:
    """plan 的 build 動作：box 已到齊而本機還沒有 published PA、且仍有同步額度——沒有來源要送時仍值得喚醒
    builder。實際交給 builder 的場見 :func:`boxpa_pa_build_candidates`（範圍更大）。"""
    pa = ((rec.get("sources") or {}).get("pa") or {})
    return boxpa_game_can_sync(rec) and pa.get("reason") == "no_local_published_build" and boxpa_box_ready(rec)


def _final_prod_at(state: Mapping, rec: Mapping) -> str | None:
    """production 完賽時刻：scoped 自檢通過的時刻，或結果鏈對該場的 T3（取較早者）。"""
    stamps = [rec.get("final_prod_at")]
    stamps += [e.get("t3_synced") for e in (state.get("events") or {}).values() if e.get("key") == rec["key"]]
    parsed = [_parse(s) for s in stamps if s]
    return _iso(min(parsed)) if parsed else None


def boxpa_refresh(state: dict, now: datetime, local: Mapping[str, LocalGame],
                  facts: Mapping[str, Any], *, tm_minutes: int | None = None) -> dict[str, dict]:
    """把今晚目標場併進狀態並重算三來源分類；過窗未終態者交給隔日每日鏈。回傳仍開著的紀錄。

    #365 P-TM-RECHECK：目標窗內已送達的場若 TM 重抓到期（:func:`boxpa_tm_recheck_due`）→ 以
    ``reopened_tm_recheck`` 重開，等 :func:`boxpa_plan` 回 ``tracking``；抓過之後依原分類回終態。"""
    from cpbl.postseason_sources import as_dict, classify

    for key, g in local.items():
        if g.completed and boxpa_window(g.game_date, now):
            _boxpa_rec(state, key, g.game_date)
    out = {}
    for key, rec in (state.get("boxpa") or {}).items():
        if key in facts:
            m = rec.get("manifest")
            rec["sources"] = as_dict(classify(facts[key], m, now, exhausted=boxpa_exhausted(rec),
                                              final_prod_at=_final_prod_at(state, rec)))
        # 已送達（或已記更正待同步）的場若某來源同晚又有新版本（新的 published PA、box 列數變），一律
        # 重新打開（#293 審核席 1 F2；fix-4 B1）。仍有同步額度 → 照常送；額度已用完（A3 以場計）→ 不再同步
        # production，只讓本機 PA builder 重判，狀態記「來源已變、待隔日 10:10 每日鏈補上」——⛔ 不得停在已送達。
        changed = [x for x in ("box", "pa")
                   if ((rec.get("sources") or {}).get(x) or {}).get("reason") in _NEEDS_SEND]
        if rec["state"] in BOXPA_REOPENABLE and changed and boxpa_window(rec.get("game_date"), now):
            rec["state"] = "open"
            rec["reason"] = ("reopened_source_changed" if boxpa_game_can_sync(rec)
                             else "source_changed_after_quota")
        # 逐球晚到（#293 fix-5）：已記送達的場若逐球仍落後（例：舊碼判的 delivered）→ 打開等逐球。
        elif (rec["state"] in BOXPA_REOPENABLE and boxpa_tracking_pending(rec)
              and boxpa_window(rec.get("game_date"), now)):
            rec["state"], rec["reason"] = "open", "reopened_tracking_pending"
        # 仍開著（逐球待更新等）而額度已用完時來源才變：同樣照實記「待隔日每日鏈補上」（6204889879）。
        elif rec["state"] == "open" and changed and not boxpa_game_can_sync(rec):
            rec["reason"] = "source_changed_after_quota"
        # #365 P-TM-RECHECK：在終態 continue 之前判；到期＋窗內＋未做 → 記 due 並重開（只重開已送達／更正待同步）。
        in_window = boxpa_window(rec.get("game_date"), now)
        if in_window and boxpa_tm_recheck_due(state, rec, now, tm_minutes) and (
                rec["state"] in BOXPA_REOPENABLE or rec["state"] == "open"):
            anchor = tm_anchor(state, key)
            minutes = tm_recheck_minutes() if tm_minutes is None else tm_minutes
            rec["tm_recheck"] = {"due_at": _iso(anchor + timedelta(minutes=minutes)), "fetched_at": None,
                                 "outcome": None}
            if rec["state"] in BOXPA_REOPENABLE:
                rec["state"], rec["reason"] = "open", "reopened_tm_recheck"
        _tm_recheck_settle(rec)
        tm_due = in_window and boxpa_tm_recheck_pending(rec)
        if rec["state"] in BOXPA_TERMINAL:
            continue
        if not boxpa_window(rec.get("game_date"), now):
            rec["state"], rec["reason"] = "unreached", "handed_to_daily_chain"
            continue
        # 終態在這裡就定（#293 fix-4 終態時序）：最後一次同步後，下一次喚醒的 `boxpa-plan --dry` 不寫
        # 狀態檔、shell 隨即退出，若只在 plan 裡定終態，送達的場會一直停在 open、隔天被誤記成未達。
        # boxpa_refresh 由 boxpa-record／boxpa-prepare 呼叫並存檔，所以同步一入帳就轉終態。
        if not boxpa_wants(rec) and _boxpa_done(rec) and not tm_due:
            rec["state"] = _boxpa_terminal_state(rec)
            continue
        out[key] = rec
    return out


def boxpa_tracking_pending(rec: Mapping) -> bool:
    """box 核心已送達、但逐球依既有覆蓋判準仍落後（``postseason_sources`` 的 ``tracking_pending``）。"""
    return ((rec.get("sources") or {}).get("box") or {}).get("reason") == "tracking_pending"


def boxpa_tracking_due(rec: Mapping, now: datetime) -> bool:
    """逐球待更新的場是否該再向 stats 重抓：距上次明細或逐球重抓已滿 ``BOXPA_TRACKING_POLL``。"""
    if not boxpa_tracking_pending(rec):
        return False
    stamps = [_parse(a) for a in (rec.get("detail_attempts") or []) + (rec.get("tracking_attempts") or [])]
    return not stamps or now - max(stamps) >= BOXPA_TRACKING_POLL


def _boxpa_terminal_state(rec: Mapping) -> str:
    src = rec.get("sources") or {}
    if any((src.get(s) or {}).get("status") == "delivered_conflict" for s in ("box", "pa")):
        return "conflict"
    if (src.get("pa") or {}).get("reason") == "official_correction_pending":
        return "correction_pending"   # 更正待同步：本機已判出官方更正，交隔日每日鏈
    return "delivered"


def boxpa_plan(state: dict, now: datetime,
               open_recs: Mapping[str, dict]) -> tuple[str, list[str], list[str]]:
    """回 ``(action, keys, parts)``；action ∈ idle／detail／sync／tracking／build。**不連 www、不寫 DB**。

    ``parts``＝這次 scoped 同步實際要送的來源（``box``／``pa``；#293 審核席 1 F3）：只放尚未送達的來源
    （該場額度以場計），shell 照它決定跑不跑 box 七表、PA 五表；同一次只合併「要送的來源相同」的場。
    ``build``＝box 已到齊但本機還沒有 published PA：shell 先跑 PA build 再重新判斷（#293 再審 R1）。
    shell 的次序是 plan →（detail）→ PA build → plan → sync，所以真正決定 parts 的那次 plan 已看得到剛
    build 出的 PA。

    * detail：本機 box 核心表仍缺、且該場 www 次數未用盡、該場與該賽別共用帳本的冷卻都已過、
      當晚未被挑戰封鎖；A 場另須通過 #365 P-A-FETCH-GATE（:func:`a_fetch_blocked`）。
    * sync：本機 box 已到齊（或 PA 已 published）而該來源尚未送達、且仍可送（1＋1 重送）。
    * 已用盡 www 次數而 box 仍缺 → 記 unreached（www_detail_incomplete_after_max_attempts）。
    * tracking：box 核心已送達但逐球仍落後（#293 fix-5）、距上次明細／逐球重抓已滿 20 分鐘，或 #365
      P-TM-RECHECK 到期（首見完賽後滿 45 分）→ 只向 stats 重抓逐球（不連 www）；shell 之後照常 PA build → plan → sync，逐球與重建的 PA 映射同一次送出。
      不看同步額度：額度用完後才到的逐球照 6204889879（範圍 6205405581）只在本機重建、記待更新、交隔日。
    """
    if state.get("halted") or in_daily_guard(now):
        return "idle", [], []
    detail: list[str] = []
    tracking: list[str] = []
    build: list[str] = []
    sync: list[tuple[str, list[str]]] = []
    a_blocked = a_fetch_blocked(state, now)[0]   # #365 P-A-FETCH-GATE：A 的明細 www 同樣要等全部終局
    for key, rec in sorted(open_recs.items()):
        src = rec.get("sources") or {}
        box = src.get("box") or {}
        box_missing = str(box.get("reason") or "").startswith("local_box_incomplete")
        if box_missing:
            attempts = [_parse(a) for a in rec.get("detail_attempts") or []]
            if len(attempts) >= BOXPA_WWW_MAX_ATTEMPTS:
                rec["state"], rec["reason"] = "unreached", "www_detail_incomplete_after_max_attempts"
                continue
            if www_blocked(state, now):
                continue
            if attempts and now - max(attempts) < BOXPA_WWW_COOLDOWN:
                continue
            if not kind_cooled(state, _kind_of(key), now):   # C2：與結果鏈／先發時點共用賽別冷卻
                continue
            if a_blocked and _kind_of(key) == "A":         # 擋下不計 detail_attempts（不耗 3 次額度）
                continue
            detail.append(key)
            continue
        if boxpa_tracking_due(rec, now) or boxpa_tm_recheck_pending(rec):   # #365 P-TM-RECHECK
            tracking.append(key)
        wants = boxpa_wants(rec)
        # build：(a) box 到齊而 PA 尚未 published；(b) 有來源變了但該場同步額度已用完——不再送，但仍讓
        # builder 判斷官方更正，分類才照實（#293 fix-3 組合矩陣 m9）。
        changed = [x for x in ("box", "pa") if (src.get(x) or {}).get("reason") in _NEEDS_SEND]
        if boxpa_needs_pa_build(rec) or (changed and not wants and boxpa_box_ready(rec)):
            build.append(key)
        if wants:
            sync.append((key, wants))
    # 次序：detail > sync > tracking > build。sync 優先於 build：PA build 沒產出 published 時 box 仍照送；
    # shell 在任何非 idle 動作後都先跑 PA build 再重新 plan，所以決定 parts 的那次已看得到新 PA（R1）。
    if detail:
        return "detail", detail, []
    if sync:
        parts = sync[0][1]
        return "sync", [k for k, w in sync if w == parts], parts
    if tracking:
        return "tracking", tracking, []
    if build:
        return "build", build, []
    return "idle", [], []


def _boxpa_done(rec: Mapping) -> bool:
    """box 與 PA 都到終態（送達／衝突），或 PA 停在需人工的官方更正。PA 尚未 published 不是終態。"""
    src = rec.get("sources") or {}
    terminal = ("delivered", "delivered_conflict")
    box = (src.get("box") or {}).get("status") in terminal
    pa = src.get("pa") or {}
    return box and (pa.get("status") in terminal or pa.get("reason") == "official_correction_pending")


def boxpa_record_detail(state: dict, now: datetime, keys: Iterable[str], errors: list[dict]) -> str:
    keys = list(keys)
    requests = state.setdefault("www_requests", {})
    for kind in {_kind_of(k) for k in keys}:
        requests[kind] = _iso(now)   # C2：寫進共用賽別冷卻帳本，結果鏈與先發時點據此冷卻
    for key in keys:
        state["boxpa"][key].setdefault("detail_attempts", []).append(_iso(now))
    note_challenge(state, now, errors)
    return "failed" if errors else "ok"


def boxpa_record_tracking(state: dict, now: datetime, keys: Iterable[str], errors: list[dict]) -> str:
    """逐球重抓入帳（#293 fix-5）：只記該場 ``tracking_attempts``。⛔ 不寫 ``www_requests``（C2 帳本只記 www）、
    ⛔ 不計挑戰（stats 無 HiNet 挑戰）、⛔ 不佔 ``detail_attempts``（明細 www 的 3 次額度）。"""
    failed = {str(e.get("key") or "") for e in errors}
    for key in keys:
        rec = state["boxpa"][key]
        rec.setdefault("tracking_attempts", []).append(_iso(now))
        if boxpa_tm_recheck_pending(rec):   # #365：這次就是 TM 重抓；失敗也算做過（只做一次，不新增重試）
            rec["tm_recheck"]["fetched_at"] = _iso(now)
            if errors and (not failed - {""} or key in failed):
                rec["tm_recheck"]["outcome"] = "failed"
    return "failed" if errors else "ok"


def boxpa_record_sync(state: dict, now: datetime, keys: Iterable[str], code: int,
                      manifest: Mapping | None, elapsed: float,
                      parts: Iterable[str] = ("box", "pa")) -> str:
    """scoped 同步結果入帳。回 ``ok``／``retry``／``waiting``／``halted``。

    * 0／68／72：記一次送出，來源＝這次**實際送出**的 ``parts``（#293 審核席 1 F3；manifest 顯示
      PA 未送的場不記 PA）；0／68 代表 production 自檢已通過（已完賽）。
    * manifest 依來源合併：沒送的來源保留上一次的對帳結果與時刻（``box_at``／``pa_at``）。
    * 73：production 尚未完賽，不算嘗試，等下一次喚醒。
    * 其他非零（64／67／74、備份、psql／schema）或耗時超過 20 分鐘 → halted（bootout 交人工）。
    """
    keys = list(keys)
    if elapsed > BOXPA_MAX_SECONDS:
        state["halted"] = {"at": _iso(now), "reason": f"boxpa_sync_over_{BOXPA_MAX_SECONDS}s"}
        return "halted"
    if code not in (0, BOXPA_NOT_FINAL, *BOXPA_RESEND_CODES):
        state["halted"] = {"at": _iso(now), "reason": f"boxpa_sync_exit_{code}"}
        return "halted"
    games = (manifest or {}).get("games") or {}
    parts = [p for p in ("box", "pa") if p in set(parts)]
    synced_at = (manifest or {}).get("at") or _iso(now)
    for key in keys:
        rec = state["boxpa"][key]
        game = games.get(key)
        sent = [p for p in parts if not (p == "pa" and game is not None and not game.get("pa_sent"))]
        rec.setdefault("sends", []).append({"at": _iso(now), "code": code, "elapsed": round(elapsed, 1),
                                            "sources": sent})
        if code in (0, SYNC_RECONCILE_MISMATCH) and not rec.get("final_prod_at"):
            rec["final_prod_at"] = _iso(now)
        if game is not None:
            rec["manifest"] = _merge_manifest(rec.get("manifest"), game, sent, synced_at)
        if code == 72 and len(boxpa_syncs(rec)) >= BOXPA_MAX_SENDS:
            rec["state"], rec["reason"] = "unreached", "sync_transient_failure_after_resend"
    if code == BOXPA_NOT_FINAL:
        return "waiting"
    return "ok" if code == 0 else "retry"


_BOX_MANIFEST_KEYS = ("box", "box_ok")
_PA_MANIFEST_KEYS = ("pa", "pa_ok", "pa_sent", "published_build_local", "published_build_prod")


def _merge_manifest(old: Mapping | None, game: Mapping, sent: list[str], at: str) -> dict:
    """依來源合併 manifest：這次送的來源取新結果與時刻，沒送的保留舊的（沒有舊的就照新結果，不帶時刻）。"""
    out = dict(old or {})
    for part, keys in (("box", _BOX_MANIFEST_KEYS), ("pa", _PA_MANIFEST_KEYS)):
        if part in sent or not old:
            out.update({k: game.get(k) for k in keys})
            if part in sent:
                out[f"{part}_at"] = at
            else:
                out[f"{part}_ok"] = None     # 本次沒送這個來源：不得把對帳結果當成已送達
    out["at"] = at
    return out


def boxpa_timeline(state: Mapping) -> list[dict]:
    out = []
    for rec in (state.get("boxpa") or {}).values():
        src = rec.get("sources") or {}
        out.append({"key": rec["key"], "game_date": rec.get("game_date"), "state": rec.get("state"),
                    "reason": rec.get("reason"), "detail_attempts": rec.get("detail_attempts") or [],
                    "sends": rec.get("sends") or [],
                    **{f"{s}_{f}": (src.get(s) or {}).get(f) for s in ("final", "box", "pa")
                       for f in ("status", "reason", "local_at", "prod_at", "same_night")}})
    return sorted(out, key=lambda r: r["key"])


# =========================================================================== 本機 DB（唯讀＋本機 refresh_log）

def configured_evening_kinds() -> tuple[str, ...]:
    """這次執行設定的晚間賽別（``POSTSEASON_EVENING_KINDS``；main 啟動時已驗過格式）。"""
    return parse_evening_kinds(os.environ.get(EVENING_KINDS_ENV))


def _kinds_list(kinds: Iterable[str] | None) -> list[str]:
    """本機 SQL 的賽別參數（``kind_code = ANY(%s)``；⛔ 不拼字串）。None＝設定的晚間賽別。"""
    return list(configured_evening_kinds() if kinds is None else kinds)


# —— #293 box／PA 階段的本機 DB 讀寫（明細／PA build 寫本機；同步由 shell 呼叫 refresh-cpbl-prod.sh）——

def _keys_tuple(keys: Iterable[str]) -> list[tuple[int, str, int]]:
    out = []
    for key in keys:
        y, k, sno = key.split("-")
        out.append((int(y), k, int(sno)))
    return out


def boxpa_load_facts(keys: Iterable[str]) -> dict:
    from cpbl.db import conn
    from cpbl.postseason_sources import load_local_facts

    with conn() as c:
        return load_local_facts(c.cursor(), _keys_tuple(keys))


def _boxpa_prepare_state(state: dict, now: datetime, year: int) -> dict[str, dict]:
    local = load_local_games(year, now)
    keys = {k for k, g in local.items() if g.completed and boxpa_window(g.game_date, now)}
    keys |= {k for k, r in (state.get("boxpa") or {}).items() if r.get("state") not in BOXPA_TERMINAL}
    return boxpa_refresh(state, now, local, boxpa_load_facts(keys))


def boxpa_detail(year: int, keys: list[str], state: Mapping | None = None, *, delay: float = 1.2,
                 www_only: bool = False) -> dict:
    """只對傳入的目標場抓明細（#293 審核席 1 F1）：gamelog＋觀眾裁判時長（www）＋逐球（stats）。

    ⛔ 不呼叫 ``_postseason_detail_step``：那支是每日補洞用，候選＝賽事日完賽場 ∪ 全賽別缺明細的完賽場，
    會把非目標的歷史場一起抓、一起寫。這裡改為逐場呼叫它內部用的同一批葉函式（``scrape_gamelogs``、
    ``scrape_game_details``、``scrape_game_pitches``、``_postseason_detail_gaps``），場次只來自 ``keys``；
    逐球也不帶入 ``_lagging_pitch_games``。判定與錯誤形狀與 ``_postseason_detail_step`` 相同。

    www 標記（PLAN r3.1 §16.1）：每場一個 ``www_marker`` 區塊＝一次邏輯抓取；區塊內第一個導頁記
    ``box``（該場本晚已抓過則 ``retry``），其後的導頁記 ``retry``。"""
    from cpbl.ingest import run_refresh_recent as rr
    from cpbl.ingest._browser import www_marker
    from cpbl.ingest.cpbl_pitch_tracking import is_frozen, scrape_game_pitches

    recs = (state or {}).get("boxpa") or {}
    out: dict[str, Any] = {"games": {}, "errors": []}
    for y, kind, sno in _keys_tuple(keys):
        key = f"{y}-{kind}-{sno}"
        if kind not in EVENING_KINDS:
            raise ValueError(f"晚間賽別只接受 A／E／C：{kind!r}")
        issues: list[str] = []
        summary: dict[str, Any] = {}
        try:
            first = "retry" if (recs.get(key) or {}).get("detail_attempts") else "box"
            with www_marker(first, "293", f"{y}/{kind}/{sno}"):
                gamelog = rr._tolerate_gamelog_gap(
                    rr.scrape_gamelogs(y, [sno], kind, allow_partial=True),
                    f"季後明細 gamelog kind={kind}")
                for part in ("scoreboard", "livelog", "batting_box", "pitching_box"):
                    if gamelog.get(part, 0) == 0:
                        issues.append(f"{key}:gamelog.{part}=0")
                detail_rows = rr.scrape_game_details(y, [sno], kind)
                if detail_rows < 1:
                    issues.append(f"{key}:game_details={detail_rows}")
            summary = {"gamelog": gamelog, "detail_rows": detail_rows}
            if www_only:
                summary["pitches"] = {"skipped": "authoritative_www_only"}
            elif is_frozen(y, kind, sno):
                summary["pitches"] = {"skipped_frozen": 1}
            else:
                pitches = scrape_game_pitches([(y, kind, sno)], delay=delay)
                summary["pitches"] = pitches
                if pitches.get("games", 0) < 1:
                    issues.append(f"{key}:pitch_games=0")
                elif not pitches.get("pitcher_flags"):
                    issues.append(f"{key}:pitcher_flags=0")
            # E／C 沿用每日鏈同一支（含季後賽別守衛）；A（#365）走同一段對帳 SQL、不帶季後守衛。
            gaps_of = rr._detail_gaps if kind == "A" else rr._postseason_detail_gaps
            required = rr._POSTSEASON_CORE_DETAIL_TABLES
            if www_only:
                required = tuple(t for t in required if t not in ("pitch_tracking", "pitching_game_flags"))
            gaps = gaps_of(y, kind, [sno], required)
            summary["missing"] = gaps.get(sno, [])
            if gaps:
                out["errors"].append({"kind": kind, "stage": "detail_missing",
                                      "error": f"{sno}:{'/'.join(gaps[sno])}"})
            if issues:
                out["errors"].append({"kind": kind, "stage": "detail_source", "error": "；".join(issues)})
        except Exception as exc:  # noqa: BLE001 — 單場失敗照實記錄，不連坐其他目標場
            log.exception("季後 box 明細失敗 %s", key)
            out["errors"].append({"kind": kind, "stage": "detail", "error": str(exc)})
        out["games"][key] = summary
    return out


def boxpa_tracking(year: int, keys: list[str], *, delay: float = 1.2) -> dict:
    """逐球晚到的重抓（#293 fix-5）：只對傳入的目標場打 stats 單場逐球端點（既有 ``scrape_game_pitches``，
    冪等 UPSERT）。⛔ 不連 www（沒有 gamelog／觀眾裁判時長）、不帶入 ``_lagging_pitch_games`` 的其他場；
    凍結例外場照既有紅線略過。"""
    from cpbl.ingest.cpbl_pitch_tracking import is_frozen, scrape_game_pitches

    out: dict[str, Any] = {"games": {}, "errors": []}
    for y, kind, sno in _keys_tuple(keys):
        key = f"{y}-{kind}-{sno}"
        if kind not in EVENING_KINDS:
            raise ValueError(f"晚間賽別只接受 A／E／C：{kind!r}")
        if is_frozen(y, kind, sno):
            out["games"][key] = {"skipped_frozen": 1}
            continue
        try:
            out["games"][key] = scrape_game_pitches([(y, kind, sno)], delay=delay)
        except Exception as exc:  # noqa: BLE001 — 單場失敗照實記錄，不連坐其他目標場
            log.exception("季後逐球重抓失敗 %s", key)
            out["errors"].append({"kind": kind, "stage": "tracking", "error": str(exc)})
    return out


def scrape_marker_args(state: Mapping, kind: str) -> tuple[str, str]:
    """#293 r3（PLAN r3.1 §16.1）：一次賽別賽程抓取的 (kind, src)。

    * 該賽別有未結事件 → src=293；任一事件先前已試過 www → ``retry``，否則 ``event``。
    * 沒有未結事件（只由 #292 先發時點觸發）→ ``other``／src=292。"""
    evs = [e for e in open_events(state).values() if _kind_of(e["key"]) == kind]
    if not evs:
        return "other", "292"
    return ("retry" if any(e.get("attempts") for e in evs) else "event"), "293"


@contextmanager
def marking_scrape_games(state: Mapping, year: int) -> Iterator[None]:
    """呼叫期間把 ``run_refresh_recent.scrape_games`` 換成「每個賽別一個 www 標記區塊
    （``<year>/<kind>/-``）」的包裝，結束後原樣還原。模組沒有 ``scrape_games``（測試替身）就不包。"""
    import importlib

    from cpbl.ingest._browser import www_marker

    rr = importlib.import_module("cpbl.ingest.run_refresh_recent")
    original = getattr(rr, "scrape_games", None)
    if original is None:
        yield
        return

    def call(start_year: int, end_year: int, kind_code: str = "A"):
        kind, src = scrape_marker_args(state, kind_code)
        with www_marker(kind, src, f"{year}/{kind_code}/-"):
            return original(start_year, end_year, kind_code)

    rr.scrape_games = call
    try:
        yield
    finally:
        rr.scrape_games = original


def evening_games_step(year: int, kinds: Iterable[str]) -> dict[str, Any]:
    """晚間結果抓取（只有 ``scrape`` 子命令會呼叫；這裡才 import 爬蟲）。

    E／C 照舊走每日鏈的 ``_postseason_games_step``（季後守衛、官方完賽範圍）；A（#365）直接呼叫既有
    ``scrape_games(year, year, "A")``——``_postseason_games_step`` 對 A 會 raise。錯誤形狀相同
    （``{"kind", "error"}``，單一賽別失敗不連坐），``record_scrape``／``scrape_failures`` 不需改。
    經 ``run_refresh_recent.scrape_games`` 屬性呼叫，:func:`marking_scrape_games` 的 www 標記同樣包得到 A。"""
    import importlib

    rr = importlib.import_module("cpbl.ingest.run_refresh_recent")   # 同 marking_scrape_games：照 sys.modules 取

    kinds = tuple(kinds)
    out: dict[str, Any] = {"games": {}, "errors": []}
    ec = tuple(k for k in kinds if k in ("E", "C"))
    if ec:
        result = rr._postseason_games_step(year, ec)
        out["games"].update(result.get("games") or {})
        out["errors"].extend(result.get("errors") or [])
    if "A" in kinds:
        try:
            out["games"]["A"] = rr.scrape_games(year, year, "A")
        except Exception as exc:  # noqa: BLE001 — 單一賽別失敗不連坐，同 _postseason_games_step
            log.exception("晚間賽程更新失敗 kind=A")
            out["errors"].append({"kind": "A", "error": str(exc)})
    return out


def scrape_farm_final(state: dict, now: datetime, year: int) -> str:
    """#391 F 夜抓（只有 ``scrape`` 子命令會呼叫；這裡才 import 爬蟲）：既有 ``_farm_final_games_step``，
    www 標記 ``card=391``（區塊內第一個導頁記 event，本晚已試過則 retry）。回 changed／unchanged／failed。"""
    import importlib

    from cpbl.ingest._browser import www_marker

    rr = importlib.import_module("cpbl.ingest.run_refresh_recent")
    rec = state.get("farm_final") or {}
    first = "retry" if rec.get("attempts") else "event"
    before = local_signature(year, (FARM_FINAL_KIND,))
    try:
        with www_marker(first, "391", f"{year}/{FARM_FINAL_KIND}/-", card="391"):
            res = rr._farm_final_games_step(year)
    except Exception as exc:  # noqa: BLE001 — 失敗照實入帳，不連坐結果鏈
        log.exception("二軍總冠軍賽 F 夜抓失敗")
        res = {"errors": [{"kind": FARM_FINAL_KIND, "error": str(exc)}]}
    errors = list(res.get("errors") or [])
    after = local_signature(year, (FARM_FINAL_KIND,)) if not errors else before
    outcome = record_farm_final(state, now, errors=errors, changed=before != after)
    state["farm_final"]["errors_last"] = errors
    log.info("二軍總冠軍賽 F 夜抓：%s（games=%s）", outcome, res.get("games"))
    return outcome


def boxpa_game_dates(keys: Iterable[str]) -> list[str]:
    from cpbl.db import conn

    out = []
    with conn() as c:
        for y, k, sno in _keys_tuple(keys):
            row = c.execute("SELECT game_date FROM cpbl.games WHERE year = %s AND kind_code = %s AND game_sno = %s",
                            (y, k, sno)).fetchone()
            if row and row[0]:
                out.append(row[0].isoformat())
    return out


def boxpa_pa_build(year: int, keys: list[str]) -> dict:
    """既有 PA builder：以 _pa_build_targets 的守衛（只收官方 final 等）選場，再與目標場取交集。"""
    from datetime import date as _date

    from cpbl.ingest.pa_build import build_scope
    from cpbl.ingest.run_refresh_recent import _pa_build_targets

    kinds = sorted({k.split("-")[1] for k in keys})
    days = sorted({_date.fromisoformat(d) for d in boxpa_game_dates(keys)})
    wanted = set(_keys_tuple(keys))
    games = [g for g in _pa_build_targets(year, kinds, days) if g in wanted]
    if not games:
        return {"games": 0, "skipped": "no_build_target"}
    result = build_scope(year, year, kinds, only_games=games)
    return {"games": result.get("games"), "actions": result.get("actions"),
            "build_states": result.get("build_states"), "errors": result.get("errors")}


def evening_completed_sql() -> str:
    """#365 P-EVENING-A-COMPLETION（裁定 6361673244 第 1 項）：晚間鏈內部的本機完賽判準。

    A 用每日鏈判準 ``daily_chain_completed_games_sql``（2026+ 只認官方 final 或完賽證據，比分不作依據）——
    讀端判準對 A 用比分自證，賽中被寫進的部分比分（2026-A-304 的 3：2）會被判成完賽，事件偵測就不再抓終場、
    box／PA 就送半場明細。E／C 維持 ``completed_games_sql_with_evidence``（2026 起走官方 final 分支，結果不變）。
    兩支 helper 只呼叫、⛔ 不修改（讀端 API、前端、每日鏈共用）。不設開關（PLAN-r4 §3.8）。"""
    from cpbl.completion import completed_games_sql_with_evidence, daily_chain_completed_games_sql

    return (f"(CASE WHEN g.kind_code = 'A' THEN {daily_chain_completed_games_sql('g', '%(as_of)s')} "
            f"ELSE {completed_games_sql_with_evidence('g', '%(as_of)s')} END)")


def load_local_games(year: int, now: datetime,
                     kinds: Iterable[str] | None = None) -> dict[str, LocalGame]:
    """本機晚間賽別的場次與完賽判定（:func:`evening_completed_sql`）；事件偵測、box／PA 選場共用這一支。"""
    from cpbl.coverage import taipei_date
    from cpbl.db import conn

    done = evening_completed_sql()
    with conn() as c:
        rows = c.execute(
            f"""SELECT g.year, g.kind_code, g.game_sno, g.game_date, g.away_team_code,
                       g.home_team_code, g.venue, COALESCE({done}, FALSE)
                FROM cpbl.games g WHERE g.year = %(year)s AND g.kind_code = ANY(%(kinds)s)""",
            {"year": year, "as_of": taipei_date(now), "kinds": _kinds_list(kinds)},
        ).fetchall()
    out = {}
    for y, k, s, d, away, home, venue, completed in rows:
        g = LocalGame(int(y), k, int(s), d.isoformat() if d else None, away, home, venue, bool(completed))
        out[g.key] = g
    return out


def local_scheduled_kinds(night: date, kinds: Iterable[str] | None = None) -> set[str]:
    """#365 動作條件的退路：本機 ``cpbl.games`` 在該晚（台北日期）有排定場的晚間賽別。

    #391：已收官軍的賽別不算排定場（與今日賽程檔同一語意）；收官判定讀不到 ⇒ 不排除（fail open）。
    not_needed 列只出現在已 decided 的系列：C decided＝一軍已收官（整軍排除）；E decided 而 C 未決時 E 殘留列
    仍會讓鏈醒（C 也在進行，無額外成本）。"""
    from cpbl import season_close
    from cpbl.db import conn

    closure = read_closure()
    closed = season_close.closed_leagues(closure) if closure else frozenset()
    wanted = [k for k in _kinds_list(kinds) if season_close.KIND_LEAGUE.get(k) not in closed]
    with conn() as c:
        rows = c.execute(
            "SELECT DISTINCT kind_code FROM cpbl.games WHERE game_date = %s AND kind_code = ANY(%s)",
            (night, wanted)).fetchall()
    return {r[0] for r in rows}


def local_watch_kinds(now: datetime, kinds: Iterable[str] | None = None) -> set[str]:
    """#342 動作條件的退路：此刻（23:00～01:00）對應的比賽日，本機 games 有排定場的晚間賽別（唯讀；只在旗標開啟、
    狀態檔賽程不知道時呼叫）。⛔ 不以「本機已有先發」排除：那可能是改期前舊日期的先發，每場 F 都要抓一次
    （審核 review-2；內層同理，見 :func:`refresh_starter_watch`）。"""
    from cpbl.db import conn

    with conn() as c:
        rows = c.execute(
            """SELECT DISTINCT kind_code FROM cpbl.games
               WHERE kind_code = ANY(%s) AND game_date = %s""",
            (_kinds_list(kinds), sw.fire_game_date(now))).fetchall()
    return {r[0] for r in rows}


def local_first_seen(year: int, kinds: Iterable[str] | None = None) -> dict[str, str | None]:
    """T2：本機狀態修訂表首次出現 final 列（沒有 final 時取首次出現任一列）的 fetched_at。"""
    from cpbl.db import conn

    with conn() as c:
        rows = c.execute(
            """SELECT year, kind_code, game_sno,
                      min(fetched_at) FILTER (WHERE raw_present_status = 1 AND raw_game_result = '0'),
                      min(fetched_at)
               FROM cpbl.game_schedule_status_revisions
               WHERE year = %s AND kind_code = ANY(%s) GROUP BY 1, 2, 3""", (year, _kinds_list(kinds)),
        ).fetchall()
    return {f"{y}-{k}-{s}": _iso(final or first) for y, k, s, final, first in rows}


def local_signature(year: int, kinds: Iterable[str] | None = None) -> str:
    """本機晚間賽別（#365 起含 A：A 不在指紋內時抓完永遠判 unchanged、不會同步）的可同步狀態指紋：games 列（含兩隊先發）＋各場狀態修訂筆數、最新取得時刻，
    以及**目前觀測版本**＝最近一次看到的 payload_hash 集合（依 ``last_seen_at``）。

    #292 A1：回到舊值（A→B→A）不會新增修訂列、只更新舊列 ``last_seen_at``，只看筆數與
    ``max(fetched_at)`` 會漏掉這種變化而不同步；加入目前觀測版本與先發欄位後，修正、撤回、
    回復都會改變指紋。``last_seen_at`` 本身不入指紋（同內容重抓每次都會更新它，不是變化）。"""
    import hashlib

    from cpbl.db import conn

    with conn() as c:
        games = c.execute(
            """SELECT year, kind_code, game_sno, game_date, venue, away_team_code, home_team_code,
                      away_score, home_score, present_status, delay_kind, orig_date,
                      away_starter_id, home_starter_id
               FROM cpbl.games WHERE year = %s AND kind_code = ANY(%s)
               ORDER BY 1, 2, 3""", (year, _kinds_list(kinds))).fetchall()
        revs = c.execute(
            """SELECT year, kind_code, game_sno, count(*), max(fetched_at),
                      array_agg(payload_hash ORDER BY payload_hash) FILTER (WHERE is_current)
               FROM (SELECT year, kind_code, game_sno, payload_hash, fetched_at,
                            last_seen_at = max(last_seen_at)
                                OVER (PARTITION BY year, kind_code, game_sno) AS is_current
                     FROM cpbl.game_schedule_status_revisions
                     WHERE year = %s AND kind_code = ANY(%s)) r
               GROUP BY 1, 2, 3 ORDER BY 1, 2, 3""",
            (year, _kinds_list(kinds))).fetchall()
    return hashlib.sha256(repr((games, revs)).encode()).hexdigest()


def local_www_starts(year: int, kinds: Iterable[str] | None = None) -> dict[str, str | None]:
    """#292 A1：每場最近一次 www payload 的 ``GameDateTimeS``（原字串，只作與 stats 開賽時刻並列）。"""
    from cpbl.db import conn

    with conn() as c:
        rows = c.execute(
            """SELECT DISTINCT ON (year, kind_code, game_sno) year, kind_code, game_sno,
                      NULLIF(raw_payload->>'GameDateTimeS', '')
               FROM cpbl.game_schedule_status_revisions
               WHERE year = %s AND kind_code = ANY(%s)
               ORDER BY year, kind_code, game_sno, last_seen_at DESC, fetched_at DESC""",
            (year, _kinds_list(kinds))).fetchall()
    return {f"{y}-{k}-{s}": start for y, k, s, start in rows}


def log_local_refresh(state: Mapping, ok: bool, note: str | None) -> None:
    """只寫**本機** refresh_log（scope postseason-evening）；prod 不寫任何標記。

    #365：detail 另記這次喚醒的備份使用（``backup``：「沿用 night_backup=<路徑>」或「新備份 <路徑>」）。"""
    from cpbl.db import conn

    with conn() as c:
        c.execute(
            """INSERT INTO cpbl.refresh_log (scope, from_date, to_date, detail, ok, note)
               VALUES ('postseason-evening', %s, %s, %s::jsonb, %s, %s)""",
            (taipei(_now()).date(), taipei(_now()).date(),
             json.dumps({"timeline": timeline(state), "halted": state.get("halted"),
                         "www_blocked_at": state.get("www_blocked_at"),
                         "backup": [f"沿用 night_backup={u['path']}" if u["mode"] == "reuse"
                                    else f"新備份 {u['path']}" for u in state.get("backup_uses") or []]}),
             ok, note),
        )


def publish_signals(state: dict, year: int, now: datetime, *, direct: bool = False) -> None:
    """D1：把 :func:`signal_rows` 寫成本機 ``cpbl.official_change_signals`` 的現況（只在狀態有變時）。

    寫入失敗不改變本次動作的結果（賽程鏈本身比訊號重要），但照實記在狀態檔 ``signals_error``、
    保留 dirty 旗標下次再寫——⛔ 不吞成成功。"""
    if not state.get("signals_dirty"):
        return
    from cpbl.change_signals import write_signals
    from cpbl.db import conn

    try:
        pi = os.environ.get("CPBL_JOBS_PI_HANDOFF") == "1"
        options = {"write_kinds": ("C", "E")} if pi else {}
        with conn() as c:
            changed = write_signals(c.cursor(), year, signal_rows(state), now, **options)
    except Exception as exc:  # noqa: BLE001 — 見 docstring
        log.exception("official_change_signals 寫入失敗")
        state["signals_error"] = {"at": _iso(now), "error": type(exc).__name__}
        return
    state["signals_dirty"] = False
    state["signals_error"] = None
    if changed:
        state["signals_unsynced"] = not direct  # jobs 已直寫同 DB，不再排 Mac→prod 訊號同步。


# =========================================================================== 狀態檔 I/O

def state_path() -> Path:
    return Path(os.environ.get("POSTSEASON_STATE", "logs/postseason-evening-state.json"))


def status_path() -> Path:
    return Path(os.environ.get("POSTSEASON_STATUS", "logs/last-postseason-evening.json"))


def load_state(path: Path) -> dict:
    if not path.exists():
        return empty_state()
    return {**empty_state(), **json.loads(path.read_text(encoding="utf-8"))}


def save_json(path: Path, data: Mapping) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def _season_year(now: datetime) -> int:
    return int(os.environ.get("POSTSEASON_YEAR") or taipei(now).year)


def _months(now: datetime, state: Mapping | None = None) -> list[int]:
    """stats 偵測窗口（月份）。當月、下月（公告新場次）、**上月**，以及任何未結／待同步事件的賽事月份。

    #268 審核 F3：原本只查當月／下月，10/31 深夜未完成的事件在 11/1 00:00 起就不在查詢結果中，
    被誤當成「已由其他路徑解決」；月末深夜才公布的前月終場也會漏偵測。不設截止＝跨過月界也要
    繼續看前月。只限同一季年度（1 月不回頭查前一年 12 月）。"""
    m = taipei(now).month
    months = {m}
    if m < 12:
        months.add(m + 1)
    if m > 1:
        months.add(m - 1)
    for rec in ((state or {}).get("events") or {}).values():
        day = str(rec.get("game_date") or "")
        if rec.get("state") in ("open", "ingested") and len(day) >= 7 and day[5:7].isdigit():
            months.add(int(day[5:7]))
    return sorted(months)


# =========================================================================== CLI

def _parser():
    p = cli_parser("python -m cpbl.ingest.postseason_evening", __doc__)
    sub = p.add_subparsers(dest="command", required=True)
    pl = sub.add_parser("plan", help="讀狀態、必要時唯讀讀 stats，印出 quiet／idle／halted／scrape／sync")
    pl.add_argument("--dry", action="store_true",
                    help="#292 A1：只依狀態檔賽程列出先發查核時點；#365 另列動作條件與今晚目標場"
                         "（不連網、不碰 DB、不寫狀態）")
    pl.add_argument("--now", help="只配 --dry：以此時刻（ISO，無時區視為台北）預覽")
    sub.add_parser("scrape", help="既有 _postseason_games_step（www）；印 changed／unchanged／failed／halted")
    sub.add_parser("sync-due", help="印 signals（本機異動訊號表待同步且允許）或 no；唯讀狀態檔")
    sub.add_parser("backup-plan", help="#365：這次同步前印 reuse <sha256> <path>（沿用當晚已驗證備份）或 backup；"
                                       "唯讀狀態檔")
    rs = sub.add_parser("record-sync", help="記錄 refresh-cpbl-prod.sh 的結果")
    rs.add_argument("--code", type=int, required=True)
    rs.add_argument("--pi-result-group", action="store_true", help="verify locally recorded Pi receipts before the original transition")
    sub.add_parser("finish", help="寫最終狀態檔（與必要時的本機 refresh_log）")
    bp = sub.add_parser("boxpa-plan", help="#293：印 idle／detail <場>／sync <場>（不連 www）")
    bp.add_argument("--dry", action="store_true", help="只判斷不寫狀態檔（取鎖前的預檢）")
    bd = sub.add_parser("boxpa-detail", help="#293：目標場明細 www（既有 _postseason_detail_step）")
    bd.add_argument("--games", required=True)
    bd.add_argument("--www-only", action="store_true")
    bt = sub.add_parser("boxpa-tracking", help="#293 fix-5：逐球晚到，只向 stats 重抓目標場逐球（不連 www）")
    bt.add_argument("--games", required=True)
    bb = sub.add_parser("boxpa-prepare", help="#293：目標場 PA build（既有 builder；不連網）")
    bb.add_argument("--games", default="", help="省略＝今晚開著、box 已到齊的所有場（含已 published）")
    br = sub.add_parser("boxpa-record", help="#293：記錄 POSTSEASON_BOXPA_ONLY 同步結果")
    br.add_argument("--games", required=True)
    br.add_argument("--code", type=int, required=True)
    br.add_argument("--manifest", required=True)
    br.add_argument("--elapsed", type=float, required=True)
    br.add_argument("--parts", required=True, help="這次實際交給 scoped 同步的來源（box,pa／box／pa）")
    sub.add_parser("boxpa-status", help="#293：印目標場 box／PA 時間線（唯讀狀態檔）")
    return p


def main(argv: list[str] | None = None, *, jobs: bool = False) -> int:
    args = _parser().parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
    now = _now()
    year = _season_year(now)
    try:
        evening_kinds = configured_evening_kinds()
        tm_recheck_minutes()   # #365 S5：參數錯 fail loud（exit 64），不留到 box／PA 階段才炸
    except ValueError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 64
    path = state_path()
    state = load_state(path)

    def publish():
        if not jobs:
            publish_signals(state, year, now)
        elif os.environ.get("CPBL_JOBS_PI_HANDOFF") != "1":
            publish_signals(state, year, now, direct=True)

    if args.command == "plan" and args.dry:
        at = now
        if args.now:
            at = datetime.fromisoformat(args.now)
            at = at.replace(tzinfo=TAIPEI) if at.tzinfo is None else at
        # #365：新增 gate／kinds／targets；既有 now／starter_enabled／points 三鍵是 #292 契約（Runbook §10），只增不改。
        today, problem = read_today_schedule(today_schedule_path())
        decision, why, gate_kinds = evening_gate(state, at, today, problem=problem, kinds=evening_kinds)
        print(json.dumps({"now": taipei(at).isoformat(), "starter_enabled": sc.flag_path().exists(),
                          "points": sc.preview(state.get("schedule") or [],
                                               state.get("finished_first_seen") or {}, at),
                          "gate": {"decision": decision, "reason": why}, "kinds": list(gate_kinds),
                          "targets": gate_targets(today, at, evening_kinds),
                          # #342：只增鍵；此刻 23:00 目標＝狀態檔賽程推算（不查 DB，本機已有先發者也列出）。
                          "starter_watch": {"enabled": sw.flag_path().exists(),
                                            "targets": sorted(sw.candidates(state.get("schedule") or [], at,
                                                                            evening_kinds))}},
                         ensure_ascii=False, indent=2))
        return 0
    if args.command == "plan":
        # #365 動作條件：quiet ⇒ 不寫狀態檔、不連 DB、不連 stats，直接結束（postseason-evening.sh 隨即 exit 0）。
        today, problem = read_today_schedule(today_schedule_path())
        decision, why, gate_kinds = evening_gate(
            state, now, today, problem=problem, kinds=evening_kinds,
            db_lookup=lambda night: local_scheduled_kinds(night, evening_kinds))
        watch_enabled = sw.flag_path().exists()
        # #342：23:00～01:00 有尚未處理的目標 ⇒ 該賽別今晚要醒（休兵日但隔日有場）；stats 一併查這些賽別。
        # 狀態檔賽程不知道（休兵日沒有 probe、或從未查過該賽別）時才唯讀查本機 DB（PLAN 1 §6.1 退路；只在這兩小時）。
        wk = sw.gate_kinds(state, now, evening_kinds) if watch_enabled else set()
        if watch_enabled and not wk and sw.in_fire_hours(now):
            try:
                wk = local_watch_kinds(now, evening_kinds)
            except Exception:  # noqa: BLE001 — 退路讀不到 DB 不得讓整條晚間鏈 exit 70；照原動作條件
                sw.say("gate_db_error（這次不擴充動作條件）")
                wk = set()
        if wk:
            if decision == "quiet":
                decision, why = "run", f"starter_watch:{''.join(_kind_order(wk))}"
            gate_kinds = _kind_order(set(gate_kinds) | wk)
        # #391：二軍總冠軍賽 F 夜抓（23:00 起；F ⛔ 不進動作條件的 stats 賽別）。
        farm_due, farm_why = farm_final_due(state, now, today, db_lookup=local_farm_final_scheduled)
        if decision == "quiet" and not farm_due:
            print("quiet")
            return 0
        if decision == "quiet":
            # 只有 F 要抓：不讀 stats、不跑 plan()；清掉上一次喚醒殘留的抓取目標，避免 scrape 誤抓其他賽別。
            log.info("動作條件：farm_final（%s）", farm_why)
            state["gate"] = {"at": _iso(now), "decision": "farm_final", "reason": farm_why, "kinds": []}
            state["scrape_kinds"], state["starter_inflight"] = [], []
            if isinstance(state.get("starter_watch"), dict):
                state["starter_watch"]["inflight"], state["starter_watch"]["watch_only"] = [], []
            action, reason = "idle", "farm_final_only"
        else:
            log.info("動作條件：%s（%s）stats 賽別=%s", decision, why, ",".join(gate_kinds))
            state["gate"] = {"at": _iso(now), "decision": decision, "reason": why, "kinds": list(gate_kinds)}
            enabled = sc.flag_path().exists()
            action, reason = plan(
                state, now,
                probe=lambda: stats_probe(year, _months(now, state), kinds=gate_kinds),
                load_local=lambda: load_local_games(year, now),
                local_first_seen=lambda: local_first_seen(year),
                starter_enabled=enabled,
                www_starts=lambda: local_www_starts(year),
                watch_enabled=watch_enabled,
            )
        if farm_due and action in ("idle", "scrape"):
            # 結果鏈閒置時 F 自成一次 scrape；結果鏈本來就要抓時併在同一次（同鎖、同冷卻帳本）。
            if action == "idle":
                state["scrape_kinds"] = []
                action, reason = "scrape", "farm_final"
            mark_farm_final_inflight(state, now)
            log.info("二軍總冠軍賽 F 夜抓：%s", farm_why)
        elif isinstance(state.get("farm_final"), dict):
            state["farm_final"]["inflight"] = False
        if watch_enabled:
            if (state.get("starter_watch") or {}).get("inflight"):
                sw.say(f"plan {action} inflight={','.join(state['starter_watch']['inflight'])} "
                       f"watch_only={','.join(state['starter_watch'].get('watch_only') or []) or '-'}")
            sw.notify_problems(state, now)
        publish()
        # 本次偵測剛改動本機訊號表、而這次本來只會閒置（www 不能連）→ 同一次喚醒就送出（B1）。
        action, reason = with_signal_sync(state, now, action, reason)
        state["last_run"] = {"at": _iso(now), "action": action, "reason": reason}
        save_json(path, state)
        print(action)
        return 0

    if args.command == "backup-plan":
        mode, sha, bpath = backup_plan(state, now, per_sync=backup_per_sync_flag().exists())
        print(f"reuse {sha} {bpath}" if mode == "reuse" else "backup")
        return 0

    if args.command == "sync-due":
        # scrape 之後由 postseason-evening.sh 詢問：三表沒變（或 www 失敗）時，訊號表是否仍需同步（B1）。
        print("signals" if signals_sync_due(state, now) else "no")
        return 0

    if args.command == "scrape":
        # #365：晚間 scrape 讀晚間賽別（POSTSEASON_EVENING_KINDS），⛔ 不再經 parse_postseason_kinds
        # （它只收 E、C，且管每日鏈與 live worker）。F2：只抓 plan 判定冷卻已過、未被 A 閘門擋下的賽別。
        kinds = tuple(k for k in evening_kinds if k in (state.get("scrape_kinds") or ()))
        cps = state.setdefault("starter_checkpoints", {})
        inflight = state.get("starter_inflight") or []
        farm_inflight = bool((state.get("farm_final") or {}).get("inflight"))
        if not kinds and not farm_inflight:
            sc.note_wait(cps, inflight, "kind_not_configured")   # #292 A1：沒抓就不計次
            state["last_run"] = {"at": _iso(now), "action": "scrape", "outcome": "unchanged", "errors": []}
            save_json(path, state)
            print("unchanged")
            return 0
        # #342：23:00 抓取但不在事件／時點裡的賽別（watch_only）只走只寫先發的寫入器；其餘照既有抓取。
        watch = state.get("starter_watch") or {}
        watch_only = tuple(k for k in kinds if k in (watch.get("watch_only") or ()))
        regular = tuple(k for k in kinds if k not in watch_only)
        before = local_signature(year)
        result: dict[str, Any] = {"games": {}, "errors": []}
        if regular:
            # #293 r3：每個賽別的賽程抓取包一層 www 標記（src／kind 見 scrape_marker_args）；
            # 呼叫介面不變，只在這次呼叫期間包住 run_refresh_recent.scrape_games。
            with marking_scrape_games(state, year):
                result = evening_games_step(year, regular)
        found: set[str] = set()
        if watch_only:
            targets = [k for k in sw.pending_keys(state) if sw.kind_of(k) in watch_only]
            extra = sw.fetch_step(year, watch_only, targets)
            found |= {k for v in extra["games"].values() for k in v.get("with_starters") or ()}
            result["games"].update({f"starter_watch:{k}": v for k, v in extra["games"].items()})
            result["errors"] = (result.get("errors") or []) + extra["errors"]
        after = local_signature(year)
        farm_outcome = None
        if farm_inflight:
            farm_outcome = scrape_farm_final(state, now, year)
            result["errors"] = (result.get("errors") or []) + (state["farm_final"].get("errors_last") or [])
        stats_has_c = any(g.get("kind_code") == "C" for g in state.get("schedule") or [])
        local_c = sum(1 for k in load_local_games(year, now) if k.split("-")[1] == "C")
        errors = result.get("errors") or []
        regular_errors = [e for e in errors if e.get("kind") != FARM_FINAL_KIND]
        outcome = record_scrape(state, now, errors=regular_errors,
                                changed=before != after, stats_has_c=stats_has_c,
                                local_c_rows=local_c, kinds=regular)
        if farm_outcome is not None:
            # 任一邊有變化就同步；兩邊都沒變而有一邊失敗才算 failed。
            outcome = ("changed" if "changed" in (outcome, farm_outcome)
                       else "failed" if "failed" in (outcome, farm_outcome) else "unchanged")
        for kind in watch_only:   # 共用賽別冷卻帳本（未結事件不計嘗試：23:00 抓取不處理事件）
            state.setdefault("www_requests", {})[kind] = _iso(now)
        # #292 A1：本次抓取併入的先發時點入帳。
        failed, challenged = scrape_failures(regular_errors, kinds)
        sc.record_attempt(cps, [i for i in inflight if sc.kind_of(i) in regular], now,
                          changed=before != after, failed_kinds=failed, challenge_kinds=challenged)
        if watch.get("inflight"):
            # 既有抓取（E／C 與事件／時點同晚）走 upsert_games，兩隊先發照目前賽前 entry 覆寫，所以本機值＝這次抓到的值。
            overlap = [k for k in sw.pending_keys(state) if sw.kind_of(k) in watch["inflight"]
                       and sw.kind_of(k) in regular]
            found |= sw.local_starters(year, overlap)
            sw.record_fetch(state, now, watch["inflight"], failed, found)
        schedule = [StatsGame(**g) for g in state.get("schedule") or []]
        apply_detection(state, detect_events(schedule, load_local_games(year, now)),
                        now, local_first_seen(year), resolved_by_chain=True,
                        observed_keys=[g.key for g in schedule], chain_kinds=regular)
        state["last_run"] = {"at": _iso(now), "action": "scrape", "outcome": outcome,
                             "errors": result.get("errors") or []}
        publish()
        save_json(path, state)
        print(outcome)
        return 0

    if args.command == "boxpa-status":
        print(json.dumps(boxpa_timeline(state), ensure_ascii=False, indent=2))
        return 0

    if args.command == "boxpa-plan":
        open_recs = _boxpa_prepare_state(state, now, year)
        action, keys, parts = boxpa_plan(state, now, open_recs)
        if not args.dry:
            state["boxpa_last"] = {"at": _iso(now), "action": action, "games": keys, "parts": parts}
            save_json(path, state)
        print(" ".join(x for x in (action, ",".join(keys), ",".join(parts)) if x))
        return 0

    if args.command == "boxpa-detail":
        keys = [k for k in args.games.split(",") if k]
        try:
            options = {"www_only": True} if args.www_only else {}
            result = boxpa_detail(year, keys, state, **options)
            errors = result.get("errors") or []
        except Exception as exc:  # noqa: BLE001 — www 失敗照實記錄、不吞成成功
            log.exception("box／PA 明細失敗")
            result, errors = {"error": str(exc)}, [{"stage": "detail", "error": str(exc)}]
        outcome = boxpa_record_detail(state, now, keys, errors)
        state["boxpa_last"] = {"at": _iso(now), "action": "detail", "games": keys, "outcome": outcome,
                               "errors": errors}
        save_json(path, state)
        print(outcome)
        return 0

    if args.command == "boxpa-tracking":
        keys = [k for k in args.games.split(",") if k]
        try:
            result = boxpa_tracking(year, keys)
            errors = result.get("errors") or []
        except Exception as exc:  # noqa: BLE001 — 失敗照實記錄、不吞成成功
            log.exception("box／PA 逐球重抓失敗")
            result, errors = {"error": str(exc)}, [{"stage": "tracking", "error": str(exc)}]
        outcome = boxpa_record_tracking(state, now, keys, errors)
        state["boxpa_last"] = {"at": _iso(now), "action": "tracking", "games": keys, "outcome": outcome,
                               "errors": errors}
        save_json(path, state)
        print(outcome)
        return 0

    if args.command == "boxpa-prepare":
        # 未給 --games：今晚仍開著、box 已到齊的所有場（含已有 published 者；#293 再審 G1）。shell 在決定
        # 這次送哪些來源之前先跑本步驟（R1）。
        if args.games:
            keys = [k for k in args.games.split(",") if k]
        else:
            keys = boxpa_pa_build_candidates(_boxpa_prepare_state(state, now, year))
        if not keys:
            print(json.dumps({"games": 0, "skipped": "no_pa_build_candidate"}))
            return 0
        try:
            result = boxpa_pa_build(year, keys)
        except Exception as exc:  # noqa: BLE001 — PA build 失敗不擋 box 同步（PA 照實維持 pending）
            log.exception("box／PA 階段 PA build 失敗")
            result = {"error": str(exc)}
        state["boxpa_last"] = {"at": _iso(now), "action": "prepare", "games": keys, "pa_build": result}
        save_json(path, state)
        print(json.dumps(result, ensure_ascii=False, default=str))
        return 0

    if args.command == "boxpa-record":
        keys = [k for k in args.games.split(",") if k]
        mpath = Path(args.manifest)
        manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else None
        _boxpa_prepare_state(state, now, year)          # 先以送出前的分類決定「這次送了哪些來源」
        parts = [p for p in args.parts.split(",") if p]
        if not jobs:
            apply_backup_record(state, now, _backup_record_path())  # #365 Mac 同步備份入帳
        outcome = boxpa_record_sync(state, now, keys, args.code, manifest, args.elapsed, parts)
        _boxpa_prepare_state(state, now, year)          # 再以新 manifest 重算分類
        state["boxpa_last"] = {"at": _iso(now), "action": "sync", "games": keys, "code": args.code,
                               "outcome": outcome, "elapsed": args.elapsed, "manifest": str(mpath)}
        save_json(path, state)
        print(outcome)
        return 0

    if args.command == "record-sync":
        if args.pi_result_group:
            group = state.get("pi_result_group")
            if (not jobs or os.environ.get("CPBL_JOBS_PI_HANDOFF") != "1" or args.code != 0
                    or not group or not group.get("batch_ids")
                    or not set(group["batch_ids"]) <= (state.get("boxpa_receipts") or {}).keys()):
                return 78
        if not jobs:
            apply_backup_record(state, now, _backup_record_path())  # #365 Mac 同步備份入帳
        outcome = record_sync(state, now, args.code)
        if outcome == "synced":
            # #391 當晚切換：同步成功後重算收官，新收官的軍記進 league_closed（同晚後續喚醒即排除其賽別）。
            closed = note_league_closed(state, now, read_closure(now))
            if closed:
                log.info("聯盟收官（本晚）：%s", ",".join(closed))
        sc.record_sync(state.setdefault("starter_checkpoints", {}),
                       state.get("starter_inflight") or [], args.code)   # #292 A1
        sw.record_sync(state, now, args.code)                             # #342：先發送達時刻
        if sw.flag_path().exists():
            sw.notify_problems(state, now)
        state["last_run"] = {"at": _iso(now), "action": "sync", "outcome": outcome, "code": args.code}
        if args.pi_result_group and outcome == "synced":
            state["pi_result_baseline"] = group["next_baseline"]
            state.pop("pi_result_group")
            state.pop("pi_result_field_scope", None)
        publish()
        save_json(path, state)
        print(outcome)
        return 0

    # finish
    last = state.get("last_run") or {}
    attempted = last.get("action") in ("scrape", "sync")
    # #365 審核 F3：結果鏈 idle、只有 box／PA 實際同步時也要把這次的備份使用（新備份／沿用）寫進本機 refresh_log。
    # backup_uses 只由本次喚醒的同步入帳（finish 寫完即清），所以它非空＝這次真的有同步用到備份。
    boxpa_last = state.get("boxpa_last") or {}
    boxpa_only = not attempted and (bool(state.get("backup_uses"))
                                   or (jobs and boxpa_last.get("action") == "sync"))
    summary = {"finished_at": _iso(now), "last_run": last, "halted": state.get("halted"),
               "www_blocked_at": state.get("www_blocked_at"), "probe_status": state.get("probe_status"),
               "sync_blocked_at": state.get("sync_blocked_at"),
               "needs_owner_decision": state.get("needs_owner_decision"),
               "signals_error": state.get("signals_error"),
               "pending_sync": state.get("pending_sync"), "timeline": timeline(state),
               "starter_checkpoints": sc.timeline(state.get("starter_checkpoints") or {}),
               "boxpa": boxpa_timeline(state), "boxpa_last": state.get("boxpa_last")}
    summary["night_backup"] = state.get("night_backup")
    summary["backup_uses"] = state.get("backup_uses") or []
    save_json(status_path(), summary)
    logged = False
    if attempted or boxpa_only:
        if attempted:
            ok = bool(not state.get("halted") and last.get("outcome") in ("changed", "unchanged", "synced"))
            note = None if ok else str(last.get("outcome"))
        else:
            ok = bool(not state.get("halted") and boxpa_last.get("action") == "sync"
                      and boxpa_last.get("outcome") == "ok")
            note = None if ok else f"boxpa_{boxpa_last.get('outcome')}"
        try:
            log_local_refresh(state, ok, note)
            logged = True
        except Exception:  # noqa: BLE001 — 本機紀錄失敗不改變結果；狀態檔已寫
            log.exception("本機 refresh_log 寫入失敗")
    if state.get("backup_uses") and logged:
        # 已寫進 last-postseason-evening.json 與 refresh_log；下次喚醒重新累計。寫 refresh_log 失敗時保留，
        # 下一次 finish 再寫（⛔ 不在沒寫進資料庫紀錄時清空）。
        state["backup_uses"] = []
        save_json(path, state)
    print("halted" if state.get("halted") else "ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
