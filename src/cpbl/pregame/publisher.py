"""賽前看點的發布（#396）：選場 → 組 payload → 內容改變才新增一版。唯一寫入 ``cpbl.pregame_snapshots``。

- 正式入口沒有任何時鐘參數：現在時刻取自系統，發布時刻與「早於開賽」由資料庫時鐘決定（寫入語句條件＋表檢查）。
- :class:`Rehearsal` 是演練專用的注入點，只有 ``scripts/pregame_rehearsal.py`` 與測試使用；帶它寫入的列
  一定標 ``rehearsal: true``，而且只接受本機、庫名含 ``rehearsal`` 的連線。API 不顯示這種列。
- 先做輕量檢查（官方賽程、先發、輸入指紋），內容沒變就不載入對決母體。
- ⛔ 不呼叫 ``migrate()``、不爬官網、不補發已開打的比賽。

payload（``pregame-watch/v1``）：``game``、``data_through``、``teams``（戰績、近況、牛棚、引用的候選打者）、
``matchups``（官方先發與通過門檻的對決）、``gaps``、``win_probability``（當時輸出）、``rules``、``sources``、
``input_fingerprint``。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from cpbl import db
from cpbl.api.live_cache import get_public_live_snapshot
from cpbl.pregame import reader, rules

log = logging.getLogger("cpbl.pregame.publish")

PUBLISH_ENV = "CPBL_PREGAME_PUBLISH"
_OFF = frozenset({"off", "0", "false", "no"})

#: 當時勝率改讀同一容器內的現役 API，⛔ 不另載模型（VPS 記憶體吃緊）。
PREGAME_API_URL = "http://127.0.0.1:4001/api/v1/outcome/pregame?limit=60"
_API_TIMEOUT = 20

READ_ONLY_TXN = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"
_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
#: 快照階段屬於這些才算還沒開打；其他階段（含未知）一律不發布。
_PREGAME_PHASES = frozenset({"scheduled", "probable_announced", "lineup_announced"})

_INSERT_SQL = """
    INSERT INTO cpbl.pregame_snapshots
           (year, kind_code, game_sno, version, target_game_date, scheduled_start_at, published_at,
            content_hash, payload)
    SELECT %(year)s, 'A', %(sno)s, %(version)s, %(target)s, %(start)s, t.at, %(digest)s, %(payload)s
      FROM (SELECT COALESCE(%(clock)s::timestamptz, clock_timestamp()) AS at) t
     WHERE t.at < %(start)s
    ON CONFLICT (year, kind_code, game_sno, version) DO NOTHING
"""


@dataclass(frozen=True)
class Rehearsal:
    """演練專用：注入的現在時刻。"""

    now: datetime


def publish_disabled(env: Mapping[str, str] | None = None) -> bool:
    return (os.environ if env is None else env).get(PUBLISH_ENV, "").strip().lower() in _OFF


def assert_rehearsal_database(dsn: str) -> None:
    """演練只准寫本機、庫名含 ``rehearsal`` 的資料庫。"""
    info = conninfo_to_dict(dsn)
    if info.get("host") not in _LOCAL_HOSTS or "rehearsal" not in str(info.get("dbname") or ""):
        raise RuntimeError("演練只接受本機、庫名含 rehearsal 的資料庫")


def fetch_win_probabilities(url: str = PREGAME_API_URL) -> dict[tuple[int, int], dict]:
    """現役賽前勝率 → ``{(球季, 場號): 當時輸出}``；讀不到回空（看點照發，勝率記為缺）。"""
    try:
        with urllib.request.urlopen(url, timeout=_API_TIMEOUT) as r:  # noqa: S310 — 固定的容器內網址
            body = json.load(r)
    except (OSError, ValueError) as exc:
        log.warning("賽前勝率暫時讀不到：%s", type(exc).__name__)
        return {}
    if not body.get("available"):
        return {}
    common = {"model_version": body.get("version"), "trained_through": body.get("trained_through"),
              "degradation": (body.get("serving") or {}).get("degradation")}
    return {(i["season"], i["game_sno"]): {
        **common, "home_win_probability": i["home_win_probability"],
        "model_interval_90": i.get("model_interval_90"), "signals": i.get("signals"),
    } for i in body.get("items") or []}


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _live_started(target: dict) -> bool:
    snapshot = get_public_live_snapshot(target["year"], reader.KIND, target["game_sno"])
    return snapshot is not None and snapshot.get("phase") not in _PREGAME_PHASES


def _insert(target: dict, *, version: int, digest: str, payload: dict, clock: datetime | None) -> bool:
    with db.conn() as c:
        cur = c.execute(_INSERT_SQL, {
            "year": target["year"], "sno": target["game_sno"], "version": version, "target": target["game_date"],
            "start": target["start"], "digest": digest, "payload": Jsonb(payload), "clock": clock})
        return cur.rowcount == 1


def _publish_one(target: dict, *, now: datetime, rehearsal: Rehearsal | None, fingerprint: Callable[[Any, int], str],
                 probabilities: Callable[[], dict], live_started: Callable[[dict], bool]) -> dict:
    out = {"game_sno": target["game_sno"], "game_date": target["game_date"].isoformat()}
    if rules.publish_gate(now=now, start=target["start"], has_gaps=False) != "publish":
        return {**out, "action": rules.publish_gate(now=now, start=target["start"], has_gaps=False)}
    if live_started(target):
        return {**out, "action": "started"}
    with db.conn() as c, c.transaction():
        cur = c.cursor()
        cur.execute(READ_ONLY_TXN)
        prior = reader.read_prior_games(cur, target)
        gaps = rules.prior_gaps(prior, reader.teams_of(target))
        gate = rules.publish_gate(now=now, start=target["start"], has_gaps=bool(gaps))
        if gate != "publish":
            return {**out, "action": gate, "gaps": len(gaps)}
        starters = reader.read_starters(cur, target)
        latest = reader.latest_version(cur, target)
        # 指紋＝規則＋先發＋缺口＋全部輸入表內容；和最新一版相同就不必重算。
        mark = _digest([rules.rules_manifest(), starters, gaps, fingerprint(cur, target["year"])])
        if latest and latest["input_fingerprint"] == mark and latest["target_game_date"] == target["game_date"]:
            return {**out, "action": "unchanged", "version": latest["version"]}
        content = reader.read_content(cur, target, prior, starters)
        sources = reader.read_sources(cur, target)
    payload = {"schema": rules.SCHEMA, "rules": rules.rules_manifest(), **content}
    if rehearsal is not None:
        payload["rehearsal"] = True
    digest = rules.content_hash(payload)
    if not rules.needs_new_version(latest, target_game_date=target["game_date"], digest=digest):
        return {**out, "action": "unchanged", "version": latest["version"] if latest else None}
    payload |= {"sources": sources, "input_fingerprint": mark,
                "win_probability": probabilities().get((target["year"], target["game_sno"]))}
    version = (latest["version"] if latest else 0) + 1
    wrote = _insert(target, version=version, digest=digest, payload=payload,
                    clock=rehearsal.now if rehearsal else None)
    # 沒寫進去只有兩種可能：剛好跨過開賽時刻，或另一個同時執行的程式先寫了這一版。兩者都不重試。
    return {**out, "action": "published" if wrote else "not_written", "version": version,
            "matchups": sum(len(m["items"]) for m in content["matchups"]), "gaps": len(gaps)}


def run_publish(*, env: Mapping[str, str] | None = None, rehearsal: Rehearsal | None = None,
                fetch_probabilities: Callable[[], dict] | None = None,
                live_started: Callable[[dict], bool] | None = None) -> tuple[int, dict]:
    """``cpbl-pregame-publish`` 的主體 → ``(退出碼, 摘要)``。單場失敗不影響其他場，但退出碼為 1。"""
    if publish_disabled(env):
        return 0, {"action": "disabled", "published": 0, "games": []}
    if rehearsal is not None:
        assert_rehearsal_database(db.settings.database_url)
    now = rehearsal.now if rehearsal else datetime.now(UTC)
    try:
        with db.conn() as c, c.transaction():
            cur = c.cursor()
            cur.execute(READ_ONLY_TXN)
            targets, skipped = reader.read_targets(cur, now)
    except Exception as exc:  # noqa: BLE001 — 交給退出碼與 JSON 摘要
        log.exception("賽前看點選場失敗")
        return 1, {"action": "error", "error": type(exc).__name__, "published": 0, "games": []}
    for s in skipped:
        log.info("略過 %s 場號 %s：%s", s["game_date"], s["game_sno"], s["reason"])

    marks: dict[int, str] = {}
    fetched: list[dict] = []

    def fingerprint(cur: Any, year: int) -> str:
        if year not in marks:
            marks[year] = reader.read_fingerprint(cur, year)
        return marks[year]

    def probabilities() -> dict:
        if not fetched:
            fetched.append((fetch_probabilities or fetch_win_probabilities)())
        return fetched[0]

    games, failed = [], False
    for target in targets:
        try:
            games.append(_publish_one(target, now=now, rehearsal=rehearsal, fingerprint=fingerprint,
                                      probabilities=probabilities, live_started=live_started or _live_started))
        except Exception as exc:  # noqa: BLE001 — 單場失敗記錄後繼續；整體退出碼為 1
            log.exception("賽前看點場號 %s 失敗", target["game_sno"])
            failed = True
            games.append({"game_sno": target["game_sno"], "game_date": target["game_date"].isoformat(),
                          "action": "error", "error": type(exc).__name__})
    published = sum(g["action"] == "published" for g in games)
    action = "error" if failed else "published" if published else "unchanged" if games else "no_target"
    return int(failed), {"action": action, "published": published, "games": games, "skipped": skipped}
