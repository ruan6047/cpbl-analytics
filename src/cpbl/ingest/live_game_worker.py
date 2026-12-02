"""stats.cpbl 單場資料的 canonical live snapshot 與集中式 polling worker。

本模組先把外部 payload 正規化成 fail-closed contract；網路、cache 與排程於後續 slice
接在同一 contract 上。官方 raw status 未觀測過時一律保留為 ``unknown``。
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx

from cpbl.completion import POSTSEASON_OFFICIAL_KINDS, requires_official_completion
from cpbl.ingest.stats_payload import stats_json

log = logging.getLogger("cpbl.liveworker.source")

_STATUS_PHASE = {
    "START": "live",
    "FINISHED": "final",
    "POSTPONED": "postponed",
    "RESERVED": "reserved",
}
_TAIPEI = ZoneInfo("Asia/Taipei")
_BASE = "https://stats.cpbl.com.tw"
_UA = "cpbl-analytics/0.1 (https://cpbl.ruan-ruan.com)"
_RELEASE_LOCK = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
end
return 0
"""
_LIVELOG_FIELDS = {
    "MainEventNo", "InningSeq", "VisitingHomeType", "BattingOrder", "OutCnt",
    "BallCnt", "StrikeCnt", "PitchCnt", "IsBall", "IsStrike", "Content", "ActionName", "BattingActionName",
    "HitterAcnt", "HitterName", "PitcherAcnt", "PitcherName", "FirstBase", "SecondBase",
    "ThirdBase", "VisitingScore", "HomeScore", "IsChangePlayer", "IsSpecialEvent",
}


def _trackman_snapshot(raw: Any) -> dict[str, Any] | None:
    """保留賽中 UI 必要的官方直接值；缺欄維持 None，絕不推算。"""
    if not isinstance(raw, dict):
        return None
    play = raw.get("Play") if isinstance(raw.get("Play"), dict) else {}
    tag = play.get("PitchTag") if isinstance(play.get("PitchTag"), dict) else {}
    pitch = raw.get("Pitch") if isinstance(raw.get("Pitch"), dict) else {}
    release = pitch.get("Release") if isinstance(pitch.get("Release"), dict) else {}
    location = pitch.get("Location") if isinstance(pitch.get("Location"), dict) else {}
    hit = raw.get("Hit") if isinstance(raw.get("Hit"), dict) else {}
    launch = hit.get("Launch") if isinstance(hit.get("Launch"), dict) else {}
    landing = hit.get("LandingFlat") if isinstance(hit.get("LandingFlat"), dict) else {}
    snapshot = {
        "pitch_call": tag.get("PitchCall"),
        "tagged_pitch_type": tag.get("TaggedPitchType"),
        "rel_speed": release.get("RelSpeed"),
        "plate_loc_side": location.get("PlateLocSide"),
        "plate_loc_height": location.get("PlateLocHeight"),
        "exit_speed": launch.get("ExitSpeed"),
        "launch_angle": launch.get("Angle"),
        "hit_spin_rate": launch.get("HitSpinRate"),
        "hit_distance": landing.get("Distance"),
        "hit_hang_time": landing.get("HangTime"),
    }
    if not any(value is not None for value in snapshot.values()):
        return None
    # 賽中推算球種的輸入（需求方 2026-09-24）：仍是官方直接值，worker 本身不推算；由 API 以
    # `cpbl.models.pitch_type_live` 推算後把軌跡三欄拿掉再回前端。刻意不納入上面的「可呈現」
    # 判定——只有這幾欄的球不能讓 UI 以為有逐球資料。
    flight = pitch.get("Flight") if isinstance(pitch.get("Flight"), dict) else {}
    polyfit = flight.get("PolyFit") if isinstance(flight.get("PolyFit"), dict) else {}
    traj = polyfit.get("PitchTrajectory") if isinstance(polyfit.get("PitchTrajectory"), dict) else {}
    snapshot.update({
        "spin_rate": release.get("SpinRate"),
        "zone_time": location.get("ZoneTime"),
        "traj_y": traj.get("Y") if isinstance(traj.get("Y"), list) else None,
        "traj_z": traj.get("Z") if isinstance(traj.get("Z"), list) else None,
    })
    return snapshot


# 賽中→完賽沿用逐球時，事件鍵以外必須逐欄吻合的身分欄位（#210）。
_CARRYOVER_IDENTITY = ("InningSeq", "VisitingHomeType", "HitterAcnt", "PitcherAcnt", "PitchCnt")


def _carry_live_trackman(livelog: list[dict], previous: dict) -> int:
    """官方第一份 final 完全沒有 TrackMan 時，沿用上一份 live 快照已取得的逐球（in-place）。

    實測（A-227）官方 FINISHED 當下 LiveLog 的 Trackman 全數清空，隔日才重新發布；worker
    又在 final 後停抓，逐球在空窗內整段消失。只沿用 previous 裡事件鍵與身分欄位都吻合的
    球，每筆 live 球最多對一列——完賽 payload 會多一列與最後一球同事件鍵的「比賽結束」，
    該列不得再掛同一顆球。回傳沿用筆數；呼叫端負責只在 live→final 且 final 無逐球時呼叫。
    """
    pending: dict[str, list[dict]] = {}
    for row in previous.get("livelog") or []:
        if isinstance(row, dict) and row.get("trackman") is not None:
            pending.setdefault(str(row.get("MainEventNo")), []).append(row)
    carried = 0
    for row in livelog:
        candidates = pending.get(str(row.get("MainEventNo")))
        if not candidates:
            continue
        match = next((
            candidate for candidate in candidates
            if all(candidate.get(key) == row.get(key) for key in _CARRYOVER_IDENTITY)
        ), None)
        if match is None:
            continue
        candidates.remove(match)
        row["trackman"] = dict(match["trackman"])
        carried += 1
    return carried


class SnapshotCache(Protocol):
    def is_killed(self) -> bool: ...

    def acquire_lock(self) -> bool: ...

    def release_lock(self) -> None: ...

    def get_snapshot(self, year: int, kind: str, sno: int) -> dict | None: ...

    def set_snapshot(self, snapshot: dict) -> None: ...

    def record_source_error(self, year: int, kind: str, sno: int, *,
                            observed_at: datetime, error_type: str) -> None: ...


class RedisLiveGameCache:
    """Redis JSON cache；鎖以 SET NX EX 取得、Lua token compare 後釋放。"""

    def __init__(self, client: Any, *, prefix: str = "cpbl:live",
                 snapshot_ttl_seconds: int = 172_800, lock_ttl_seconds: int = 300,
                 token_factory: Callable[[], str] | None = None) -> None:
        self.client = client
        self.prefix = prefix.rstrip(":")
        self.snapshot_ttl_seconds = snapshot_ttl_seconds
        self.lock_ttl_seconds = lock_ttl_seconds
        self.token_factory = token_factory or (lambda: uuid4().hex)
        self._lock_token: str | None = None

    @property
    def lock_key(self) -> str:
        return f"{self.prefix}:lock"

    def _key(self, year: int, kind: str, sno: int) -> str:
        return f"{self.prefix}:{year}:{kind}:{sno}"

    def _health_key(self, year: int, kind: str, sno: int) -> str:
        return f"{self._key(year, kind, sno)}:health"

    def acquire_lock(self) -> bool:
        token = self.token_factory()
        acquired = bool(self.client.set(
            self.lock_key, token, nx=True, ex=self.lock_ttl_seconds,
        ))
        if acquired:
            self._lock_token = token
        return acquired

    def is_killed(self) -> bool:
        raw = self.client.get(f"{self.prefix}:kill")
        if isinstance(raw, bytes):
            raw = raw.decode()
        return str(raw or "").lower() in {"1", "true", "on"}

    def release_lock(self) -> None:
        if self._lock_token is None:
            return
        self.client.eval(_RELEASE_LOCK, 1, self.lock_key, self._lock_token)
        self._lock_token = None

    def get_snapshot(self, year: int, kind: str, sno: int) -> dict | None:
        raw = self.client.get(self._key(year, kind, sno))
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode()
        value = json.loads(raw)
        if not isinstance(value, dict):
            return None
        health_raw = self.client.get(self._health_key(year, kind, sno))
        if health_raw is not None:
            if isinstance(health_raw, bytes):
                health_raw = health_raw.decode()
            health = json.loads(health_raw)
            if isinstance(health, dict):
                value["source"] = {**(value.get("source") or {}), **health}
        return value

    def set_snapshot(self, snapshot: dict) -> None:
        identity = _identity({"GameId": snapshot.get("game_id")})
        if identity is None:
            raise ValueError("snapshot game_id 格式錯誤")
        year, kind, sno = identity
        self.client.set(
            self._key(year, kind, sno),
            json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
            ex=self.snapshot_ttl_seconds,
        )
        self.client.delete(self._health_key(year, kind, sno))

    def record_source_error(self, year: int, kind: str, sno: int, *,
                            observed_at: datetime, error_type: str) -> None:
        self.client.set(
            self._health_key(year, kind, sno),
            json.dumps({
                "last_error_at": _iso(observed_at),
                "last_error_type": error_type,
            }, separators=(",", ":")),
            ex=self.snapshot_ttl_seconds,
        )


def _trusted_stats_response(response, path, query):
    target = response.url
    return (not response.history and target.scheme == "https"
            and target.host == "stats.cpbl.com.tw" and target.port in (None, 443)
            and target.path == path and sorted(target.params.multi_items()) == sorted(query.items()))


class StatsLiveSource:
    """已驗證的 stats schedule + single-game JSON endpoints。"""

    def __init__(self, client: httpx.Client | None = None) -> None:
        # #332：壓縮 ``Games or []`` 前的原始 JSON 觀測點；None＝原行為。回呼例外一律吞掉，
        # ⛔ 不得影響本方法的回傳值或例外。
        self.payload_observer: Callable[[str, int, int, Any], None] | None = None
        self.trusted_schedule_observer: Callable[[str, int, int, Any], None] | None = None
        self.trusted_game_observer: Callable[[str, dict], None] | None = None
        self.client = client or httpx.Client(
            base_url=_BASE,
            timeout=20.0,
            follow_redirects=True,
            headers={"User-Agent": _UA},
        )

    def close(self) -> None:
        self.client.close()

    def fetch_schedule(self, year: int, month: int, kind_code: str = "A") -> list[dict]:
        # #237：E 的 schedule 形狀與 A 相同（2026-10-09 18:20 實測）；C 當時回 200＋空清單，
        # 空清單只代表「該月沒觀測到列」，⛔ 不得據此自造 C 場次。
        response = self.client.get(
            f"{_BASE}/api/proxy/v1/games/schedule",
            params={"kindCode": kind_code, "year": str(year), "month": str(month)},
        )
        response.raise_for_status()
        payload = stats_json(response)
        if self.payload_observer is not None:
            try:
                self.payload_observer(kind_code, year, month, payload)
            except Exception:  # noqa: BLE001 — 觀測失敗由 observer 自行記為 unknown
                pass
        auth = self.trusted_schedule_observer
        expected = {"kindCode": kind_code, "year": str(year), "month": str(month)}
        if auth is not None and _trusted_stats_response(response, "/api/proxy/v1/games/schedule", expected):
            try:
                auth(kind_code, year, month, payload)
            except (OSError, ValueError) as error:
                log.warning("trusted schedule facts unavailable (%s)", type(error).__name__)
        games = (payload.get("Data") or {}).get("Games") or []
        if not isinstance(games, list):
            raise ValueError("stats schedule schema drift: Games 不是 list")
        return games

    def fetch_game(self, game_id: str) -> dict:
        response = self.client.get(f"{_BASE}/api/proxy/v1/games/{game_id}")
        response.raise_for_status()
        game = (stats_json(response).get("Data") or {}).get("Game") or {}
        if not isinstance(game, dict) or not game.get("GameId"):
            raise ValueError("stats single-game schema drift: Game 無識別欄位")
        auth = self.trusted_game_observer
        if auth is not None and _trusted_stats_response(response, f"/api/proxy/v1/games/{game_id}", {}):
            try:
                auth(game_id, game)
            except (OSError, ValueError) as error:
                log.warning("trusted official final score unavailable (%s)", type(error).__name__)
        return game


def _iso(value: datetime) -> str:
    return value.isoformat()


def _int_or_none(value: Any) -> int | None:
    """缺值必須是 None 而非 0——記分板要能區分「沒有資料」與「值為零」。"""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _person(raw: object) -> dict | None:
    """官方 {Acnt, Name[, YearlyCount]} → canonical；缺席或無 Acnt 一律 None。"""
    if not isinstance(raw, dict) or not raw.get("Acnt"):
        return None
    person = {"player_id": raw.get("Acnt"), "name": raw.get("Name")}
    if raw.get("YearlyCount") is not None:
        person["yearly_count"] = _int_or_none(raw.get("YearlyCount"))
    return person


def _team_snapshot(raw: dict, fetched_at: datetime, previous: dict | None) -> dict:
    pitchers = raw.get("Pitchers") if isinstance(raw.get("Pitchers"), list) else []
    # A-226～228 的跨時點觀測證實 Pitchers[] 僅在 START 後出現，屬 box
    # 投手資料，不能倒推為賽前預告先發。真正來源完成 Design Gate 前保持 fail closed。
    probable = {
        "availability": "not_announced",
        "player_id": None,
        "name": None,
        "first_observed_at": None,
    }

    hitters = raw.get("Hitters") if isinstance(raw.get("Hitters"), list) else []
    items = [
        {
            "batting_order": h.get("Lineup"),
            "player_id": h.get("HitterAcnt"),
            "name": h.get("HitterName"),
            "position": h.get("DefendStation"),
        }
        for h in hitters
        if h.get("Lineup") is not None and h.get("HitterAcnt")
    ]
    items.sort(key=lambda row: int(row["batting_order"]))
    orders = {int(row["batting_order"]) for row in items}
    availability = "announced" if set(range(1, 10)) <= orders else (
        "partial" if items else "not_announced"
    )
    lineup_first = None
    if items:
        previous_lineup = (previous or {}).get("lineup") or {}
        lineup_first = previous_lineup.get("first_observed_at") or _iso(fetched_at)

    team = raw.get("Team") if isinstance(raw.get("Team"), dict) else {}
    record = raw.get("AccumulationScore") if isinstance(raw.get("AccumulationScore"), dict) else {}
    return {
        "team": {"code": team.get("Code"), "name": team.get("Name")},
        "score": raw.get("Score"),
        # 隊伍層級 H/E：記分板 R/H/E 欄的唯一來源。stats 站的 InningScore 只有
        # {Seq, Score}，逐局 H/E 只有主站 box/getlive 才有，故本 snapshot 不供逐局值。
        "hits": _int_or_none(raw.get("HittingCnt")),
        "errors": _int_or_none(raw.get("ErrorCnt")),
        "record": {
            "w": _int_or_none(record.get("W")),
            "l": _int_or_none(record.get("L")),
            "t": _int_or_none(record.get("T")),
        },
        "probable_pitcher": probable,
        "lineup": {
            "availability": availability,
            "items": items,
            "first_observed_at": lineup_first,
        },
        "inning_score": raw.get("InningScore") if isinstance(raw.get("InningScore"), list) else [],
        "hitters": hitters,
        "pitchers": pitchers,
    }


def _phase(raw_status: str, away: dict, home: dict) -> str:
    mapped = _STATUS_PHASE.get(raw_status)
    if mapped:
        return mapped
    if raw_status != "SCHEDULED":
        return "unknown"
    if any(side["lineup"]["availability"] != "not_announced" for side in (away, home)):
        return "lineup_announced"
    if any(side["probable_pitcher"]["availability"] == "announced" for side in (away, home)):
        return "probable_announced"
    return "scheduled"


def build_snapshot(raw_game: dict[str, Any], *, fetched_at: datetime,
                   previous: dict | None = None) -> dict[str, Any]:
    """把 stats ``Data.Game`` 轉為前後端共用的 canonical snapshot。"""
    raw_status = str(raw_game.get("GameStatus") or "")
    away = _team_snapshot(
        raw_game.get("Visiting") if isinstance(raw_game.get("Visiting"), dict) else {},
        fetched_at,
        (previous or {}).get("away"),
    )
    home = _team_snapshot(
        raw_game.get("Home") if isinstance(raw_game.get("Home"), dict) else {},
        fetched_at,
        (previous or {}).get("home"),
    )
    raw_livelog = raw_game.get("LiveLog") if isinstance(raw_game.get("LiveLog"), list) else []
    livelog = []
    for event in raw_livelog:
        row = {key: value for key, value in event.items() if key in _LIVELOG_FIELDS}
        row["trackman"] = _trackman_snapshot(event.get("Trackman"))
        livelog.append(row)
    # 只有可呈現的官方直接值才算可用；空 Trackman 物件不能把 UI 誤導成有逐球資料。
    tracked = sum(1 for row in livelog if row["trackman"] is not None)
    phase = _phase(raw_status, away, home)
    # final 只要有任何一顆官方逐球就完全採 final，不與 live 混用（#210 方案 A）。
    carryover = None
    if phase == "final" and not tracked and (previous or {}).get("phase") == "live":
        carried = _carry_live_trackman(livelog, previous)
        if carried:
            tracked = carried
            previous_source = previous.get("source") or {}
            carryover = {
                "carried": carried,
                "from_fetched_at": previous_source.get("fetched_at"),
                "from_version": previous_source.get("version"),
            }
    previous_count = int((previous or {}).get("event_count") or 0)
    if (
        (previous or {}).get("phase") in {"live", "final"}
        and len(livelog) < previous_count
    ):
        raise ValueError(f"LiveLog regressed from {previous_count} to {len(livelog)}")
    if tracked:
        tracking = "available"
    elif phase in {"live", "final"}:
        tracking = "pending"
    elif phase in {"scheduled", "probable_announced", "lineup_announced"}:
        tracking = "not_announced"
    else:
        tracking = "unknown"

    decisions = {
        "winning_pitcher": _person(raw_game.get("WinningPitcher")),
        "losing_pitcher": _person(raw_game.get("LoserPitcher")),
        "closer": _person(raw_game.get("Closer")),
        "mvp": _person(raw_game.get("MVP")),
    }
    # #237：2026 起的 E／C 在官方 FINISHED 前，頂層 WinningPitcher／LoserPitcher 是賽中當下的
    # 「責任投手」（2026-E-1 START 時實測非空），不是勝敗投決定 → 一律不輸出。
    # 刻意只套 2026+ E／C：A／D 與更早球季的快照形狀與值維持原樣。
    identity = _identity({"GameId": raw_game.get("GameId")})
    if (
        identity is not None
        and requires_official_completion(identity[1], identity[0])
        and phase != "final"
    ):
        decisions = dict.fromkeys(decisions)

    canonical = json.dumps(raw_game, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    snapshot = {
        "game_id": raw_game.get("GameId"),
        "game_sno": raw_game.get("GameSno"),
        "kind_code": raw_game.get("KindCode"),
        "starts_at": raw_game.get("PreExeDate"),
        "phase": phase,
        "raw_status": raw_status or None,
        "inning": raw_game.get("InningSeq"),
        "half": raw_game.get("VisitingHomeType"),
        "away": away,
        "home": home,
        # 決勝：官方頂層本來就給，缺席時整個為 None（不可用空 dict 冒充「沒有決勝」）。
        "decisions": decisions,
        "venue": (raw_game.get("Field") or {}).get("Abbe")
        if isinstance(raw_game.get("Field"), dict) else None,
        "umpires": [
            {"job": u.get("Job"), "name": u.get("Name")}
            for u in (raw_game.get("Referee") or [])
            if isinstance(u, dict) and u.get("Name")
        ],
        # 官方權威的球場設備旗標；不再由 tracking_count 推測球場有無 TrackMan。
        "skip_trackman": raw_game.get("SkipTrackman"),
        "livelog": livelog,
        "event_count": len(livelog),
        "tracking_count": tracked,
        "tracking_availability": tracking,
        "source": {
            "fetched_at": _iso(fetched_at),
            "version": hashlib.sha256(canonical.encode()).hexdigest(),
        },
    }
    # 只在實際沿用時出現：前端靠它標「賽中擷取」，一般快照形狀不變。
    if carryover:
        snapshot["tracking_carryover"] = carryover
    return snapshot


def _starts_at(row: dict) -> datetime | None:
    raw = row.get("PreExeDate")
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return parsed.replace(tzinfo=_TAIPEI) if parsed.tzinfo is None else parsed


def _identity(row: dict) -> tuple[int, str, int] | None:
    game_id = str(row.get("GameId") or "")
    parts = game_id.split("-")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]), parts[1], int(parts[2])
    except ValueError:
        return None


def _select_candidates(rows: list[dict], now: datetime) -> list[dict]:
    latest: dict[tuple[int, str, int], dict] = {}
    for row in sorted(rows, key=lambda item: str(item.get("PreExeDate") or "")):
        identity, starts = _identity(row), _starts_at(row)
        if identity is None or starts is None or not _within_observation_window(starts, now):
            continue
        latest[identity] = row
    return list(latest.values())


def _within_observation_window(starts_at: datetime, now: datetime) -> bool:
    local_now = now.astimezone(_TAIPEI)
    return local_now - timedelta(hours=8) <= starts_at <= local_now + timedelta(hours=30)


def poll_interval_seconds(*, now: datetime, phases: set[str],
                          next_start: datetime | None) -> int:
    """回傳無 jitter 的 base interval；CLI loop 再加 bounded jitter。"""
    if "live" in phases:
        return 12
    if next_start is not None:
        delta = next_start - now
        if delta <= timedelta(minutes=90):
            return 60
        if delta <= timedelta(hours=30):
            return 600
    return 1800


def next_delay_seconds(result: dict, *, failures: int,
                       jitter: Callable[[], float]) -> int:
    """將 cycle result 轉成 sleep；正常 bounded jitter，錯誤指數退避至 5 分鐘。"""
    state = result.get("state")
    if state == "ok":
        base = int(result.get("next_poll_seconds") or 1800)
        return max(1, round(base * min(1.1, max(0.9, jitter()))))
    if state == "locked":
        return 5
    return min(300, 5 * (2 ** max(0, failures - 1)))


class LiveGameWorker:
    """單 cycle worker；loop／sleep 與 Redis 實作保持在 I/O adapter。"""

    def __init__(
        self,
        *,
        cache: SnapshotCache,
        fetch_schedule: Callable[[int, int], list[dict]],
        fetch_game: Callable[[str], dict],
        enabled: bool = True,
        max_games_per_cycle: int = 8,
        postseason_kinds: tuple[str, ...] = (),
        observation_sink: Callable[[str, dict, datetime], Any] | None = None,
        observation_clock: Callable[[], datetime] | None = None,
        readiness_observer: Any | None = None,
    ) -> None:
        self.cache = cache
        # #332：同程序就緒觀測；None＝原行為。hook 只讀，例外吞掉並記 fault。
        self.readiness_observer = readiness_observer
        self.fetch_schedule = fetch_schedule
        self.fetch_game = fetch_game
        self.enabled = enabled
        self.max_games_per_cycle = max_games_per_cycle
        self.observation_sink = observation_sink
        self.observation_clock = observation_clock or (lambda: datetime.now(UTC))
        # #237 Phase B：額外追蹤的季後賽別（只接受 2026+ 須官方完賽判定的 E／C）。預設空＝
        # 原 A-only 行為逐字不變；開啟時 fetch_schedule 須接受第三個參數 kind_code。
        unsupported = [k for k in postseason_kinds if k not in POSTSEASON_OFFICIAL_KINDS]
        if unsupported:
            raise ValueError(f"postseason_kinds 只接受 E／C：{unsupported}")
        self.postseason_kinds = tuple(postseason_kinds)

    def _observe(self, name: str, *args: Any) -> None:
        observer = self.readiness_observer
        if observer is None:
            return
        try:
            getattr(observer, name)(*args)
        except Exception:  # noqa: BLE001 — 觀測不得改變 worker 行為
            try:
                observer.mark_fault(name)
            except Exception:  # noqa: BLE001
                pass

    def _postseason_rows(
        self, month_keys: set[tuple[int, int]], errors: list[dict[str, Any]],
    ) -> tuple[list[dict], int]:
        """E／C schedule：逐 (kind, 月) 各抓一次，失敗只記帳不外拋（不連坐 A）。

        只保留 GameId 解析出的 (year, kind) 與請求一致、且 KindCode 欄位（若有）相符的列；
        其餘列計入 rejected 並丟棄——後續 fetch_game 只會打 schedule 實際回傳的 GameId。
        """
        rows: list[dict] = []
        rejected = 0
        for kind in self.postseason_kinds:
            for year, month in sorted(month_keys):
                if not requires_official_completion(kind, year):
                    continue
                self._observe("partition_requested", kind, year, month)
                try:
                    fetched = self.fetch_schedule(year, month, kind)
                except (OSError, ValueError, httpx.HTTPError) as exc:
                    errors.append({"kind": kind, "year": year, "month": month,
                                   "error_type": type(exc).__name__})
                    self._observe("partition_failed", kind, year, month, type(exc).__name__)
                    continue
                for row in fetched:
                    identity = _identity(row) if isinstance(row, dict) else None
                    if (
                        identity is None
                        or identity[:2] != (year, kind)
                        or row.get("KindCode", kind) != kind
                    ):
                        rejected += 1
                        continue
                    rows.append(row)
        return rows, rejected

    def run_cycle(self, now: datetime) -> dict[str, Any]:
        if not self.enabled:
            return {"state": "disabled"}
        if self.cache.is_killed():
            return {"state": "killed"}
        if not self.cache.acquire_lock():
            return {"state": "locked"}

        try:
            local = now.astimezone(_TAIPEI)
            month_keys = {(local.year, local.month)}
            edge = local + timedelta(hours=30)
            month_keys.add((edge.year, edge.month))
            schedule_rows = []
            for year, month in sorted(month_keys):
                self._observe("partition_requested", "A", year, month)
                schedule_rows.extend(self.fetch_schedule(year, month))
            schedule_errors: list[dict[str, Any]] = []
            postseason_rows, rejected_rows = self._postseason_rows(month_keys, schedule_errors)
            # A 候選排在前面：季後列再多也不能把 A 擠出 max_games_per_cycle。
            candidates = (
                _select_candidates(schedule_rows, now)
                + _select_candidates(postseason_rows, now)
            )
            selected = candidates[: self.max_games_per_cycle]
            self._observe("candidates_selected",
                          [str(row.get("GameId")) for row in candidates],
                          [str(row.get("GameId")) for row in selected])
            phases: Counter[str] = Counter()
            game_summaries: list[dict[str, Any]] = []
            cached = errors = skipped_final = 0
            announcement_observed = 0
            announcement_errors: list[dict[str, str]] = []
            starts: list[datetime] = []
            for row in selected:
                identity = _identity(row)
                if identity is None:
                    continue
                year, kind, sno = identity
                game_id = f"{year}-{kind}-{sno}"
                try:
                    previous = self.cache.get_snapshot(year, kind, sno)
                    if (previous or {}).get("phase") == "final":
                        self._observe("game_reused_final", game_id, previous)
                        skipped_final += 1
                        phases["final"] += 1
                        continue
                    raw_game = self.fetch_game(game_id)
                    self._observe("game_payload", game_id, raw_game)
                    if kind in self.postseason_kinds and (
                        raw_game.get("GameId") != game_id
                        or raw_game.get("KindCode") != kind
                    ):
                        # 身分不符的 payload 不得寫進別場的 cache key（A 沿用原行為不檢）。
                        raise ValueError("stats single-game identity mismatch")
                    if self.observation_sink is not None and year == 2026 and kind in ("E", "C"):
                        try:
                            # 只在2026 E/C明示保存模式，回應後取得UTC；clock錯也不能破cache。
                            received_at = self.observation_clock()
                            self.observation_sink(game_id, raw_game, received_at)
                        except Exception as exc:  # noqa: BLE001 — 明示獨立保存邊界，保原cache流程。
                            announcement_errors.append(
                                {"game_id": game_id, "error_type": type(exc).__name__}
                            )
                        else:
                            announcement_observed += 1
                    detail_starts_at = _starts_at(raw_game)
                    if (
                        detail_starts_at is None
                        or not _within_observation_window(detail_starts_at, now)
                    ):
                        self._observe("game_time_unknown" if detail_starts_at is None
                                      else "game_moved_out", game_id)
                        continue
                    snapshot = build_snapshot(
                        raw_game,
                        fetched_at=now,
                        previous=previous,
                    )
                    self.cache.set_snapshot(snapshot)
                    self._observe("game_written", game_id, snapshot)
                except (OSError, ValueError, httpx.HTTPError) as exc:
                    self._observe("game_failed", game_id, type(exc).__name__)
                    self.cache.record_source_error(
                        year, kind, sno,
                        observed_at=now,
                        error_type=type(exc).__name__,
                    )
                    errors += 1
                    continue
                starts.append(detail_starts_at.astimezone(now.tzinfo))
                cached += 1
                phases[snapshot["phase"]] += 1
                game_summaries.append({
                    "game_id": snapshot["game_id"],
                    "phase": snapshot["phase"],
                    "raw_status": snapshot["raw_status"],
                    "away_probable": snapshot["away"]["probable_pitcher"]["availability"],
                    "home_probable": snapshot["home"]["probable_pitcher"]["availability"],
                    "away_lineup": snapshot["away"]["lineup"]["availability"],
                    "home_lineup": snapshot["home"]["lineup"]["availability"],
                    "event_count": snapshot["event_count"],
                    "tracking_count": snapshot["tracking_count"],
                })
            next_start = min((start for start in starts if start >= now), default=None)
            extra: dict[str, Any] = {}
            if self.postseason_kinds:
                # 只在開啟季後追蹤時出現，A-only 的 cycle 結果形狀不變。
                extra = {"schedule_errors": schedule_errors, "rejected_rows": rejected_rows}
            if self.observation_sink is not None:
                extra.update(
                    announcement_observed=announcement_observed,
                    announcement_errors=announcement_errors,
                )
            return {
                **extra,
                "state": "ok",
                "selected": len(selected),
                "cached": cached,
                "errors": errors,
                "skipped_final": skipped_final,
                "phases": dict(phases),
                "games": game_summaries,
                "next_poll_seconds": poll_interval_seconds(
                    now=now, phases=set(phases), next_start=next_start,
                ),
            }
        finally:
            self.cache.release_lock()
