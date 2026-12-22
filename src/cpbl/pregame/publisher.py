"""賽前看點的發布（#396）：選場 → 組 payload → 內容改變才新增一版。唯一寫入 ``cpbl.pregame_snapshots``。

- 正式入口沒有任何時鐘參數：現在時刻取自系統，發布時刻由資料庫時鐘決定，寫入語句要求它早於算出的凍結時刻、
  表檢查要求它早於官方目前的開賽時刻。
- :class:`Rehearsal` 是演練專用的注入點，只有 ``scripts/pregame_rehearsal.py`` 與測試使用；帶它寫入的列
  一定標 ``rehearsal: true``，而且只接受本機、庫名含 ``rehearsal`` 的連線。API 不顯示這種列。
- 先做輕量檢查（官方賽程、先發、勝率、輸入指紋），內容沒變就不載入對決母體。
- 寫入交易內重查選場、先發與 live 開打訊號（含同隊同日的另一場），和算內容時不同就不寫；同一次執行內只重算一次。
- 對決母體的上界是本季（``cpbl.api.season``，與 ``/matchups`` 相同），不是目標場的球季。兩者在開幕戰開打前不同；當季表那時就
  可能已有新球季的列，換季前後的內容會不一樣，所以本季是輸入指紋的一部分。
- 本程式是獨立行程，選到場次後自己讀一次各年首場日並取定本季，整次執行都用它。讀不到就不能確認本季：⛔ 不用依日期推定的
  年份發布，該發的場記 ``season_unknown``、退出碼 1，下一輪再試。
- ⛔ 不呼叫 ``migrate()``、不爬官網、不補發已知開打的比賽。
- 已知限制四項（R3-1 至 R3-4），需求方接受、不改行為：https://github.com/ruan6047/cpbl-analytics/issues/396#issuecomment-7966061863。
  R3-1 在 ``reader._same_day_games``、R3-2 在 ``rules.freeze_instant``、R3-3 在 :func:`_any_live_started`、
  R3-4 在 :func:`_publish_one`。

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
from typing import Any, LiteralString

from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from cpbl import db
from cpbl.api import season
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

#: 勝率端點用來核對「是不是這一場」的欄位；核對後不進 payload。
_MATCH_KEYS = ("game_date", "home", "away")
#: 選場內容中，寫入當下必須和算內容時相同的欄位。
_TARGET_KEYS = ("game_date", "away_team_code", "home_team_code", "start", "freeze")

_INSERT_SQL = """
    INSERT INTO cpbl.pregame_snapshots
           (year, kind_code, game_sno, version, target_game_date, scheduled_start_at, published_at,
            content_hash, payload)
    SELECT %(year)s, 'A', %(sno)s, %(version)s, %(target)s, %(start)s, t.at, %(digest)s, %(payload)s
      FROM (SELECT COALESCE(%(clock)s::timestamptz, clock_timestamp()) AS at) t
     WHERE t.at < %(freeze)s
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
    """現役賽前勝率 → ``{(球季, 場號): 比賽日、主客隊名＋當時輸出}``；讀不到回空（看點照發，勝率記為缺）。"""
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
        **{k: i.get(k) for k in _MATCH_KEYS}, **common, "home_win_probability": i["home_win_probability"],
        "model_interval_90": i.get("model_interval_90"), "signals": i.get("signals"),
    } for i in body.get("items") or []}


def _probability_of(found: Mapping[tuple[int, int], dict], target: dict) -> dict | None:
    """這一場的勝率。勝率特徵一天算一次，改期後可能還停在舊日期：比賽日與主客隊都相符才採用。"""
    output = found.get((target["year"], target["game_sno"]))
    if output is None or tuple(output.get(k) for k in _MATCH_KEYS) != (
            target["game_date"].isoformat(), target["home_team_name"], target["away_team_name"]):
        return None
    return {k: v for k, v in output.items() if k not in _MATCH_KEYS}


def _read_scalar(statement: LiteralString) -> Any:
    """``season.refresh`` 用的讀取：自成一個唯讀交易，失敗不影響其他查詢。"""
    with db.conn() as c, c.transaction():
        cur = c.cursor()
        cur.execute(READ_ONLY_TXN)
        cur.execute(statement)
        row = cur.fetchone()
    return row[0] if row else None


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _live_started(game: dict) -> bool:
    snapshot = get_public_live_snapshot(game["year"], reader.KIND, game["game_sno"])
    return snapshot is not None and snapshot.get("phase") not in _PREGAME_PHASES


def _any_live_started(target: dict, live_started: Callable[[dict], bool]) -> bool:
    """這一場，或同隊同日的另一場，已有 live 開打訊號。

    已知限制 R3-3（需求方接受，https://github.com/ruan6047/cpbl-analytics/issues/396#issuecomment-7966061863）：快照依球季、
    賽別、場號保存（預設最多留 48 小時），這裡只看階段、不看它屬於哪一天。另一場昨天保留、今天續賽時，昨天留下的
    快照會讓這一場被當成已開打：可能沒有看點，或停在先發更新前的內容。
    """
    return any(live_started({"year": target["year"], "game_sno": sno}) for sno in (target["game_sno"], *target["same_day"]))


def _insert(cur: Any, target: dict, *, version: int, digest: str, payload: dict, clock: datetime | None) -> bool:
    cur.execute(_INSERT_SQL, {
        "year": target["year"], "sno": target["game_sno"], "version": version, "target": target["game_date"],
        "start": target["start"], "freeze": target["freeze"], "digest": digest, "payload": Jsonb(payload),
        "clock": clock})
    return cur.rowcount == 1


def _unchanged_since(cur: Any, target: dict, starters: list[dict], *, now: datetime,
                     live_started: Callable[[dict], bool]) -> bool:
    """寫入交易內重查：這一場仍可發布，而且選場內容、兩隊先發都和算內容時相同，也沒有 live 開打訊號。"""
    fresh = next((t for t in reader.read_targets(cur, now)[0]
                  if (t["year"], t["game_sno"]) == (target["year"], target["game_sno"])), None)
    return (fresh is not None and all(fresh[k] == target[k] for k in _TARGET_KEYS)
            and reader.read_starters(cur, fresh) == starters and not _any_live_started(fresh, live_started))


def _publish_one(target: dict, *, now: datetime, this_season: int | None, rehearsal: Rehearsal | None,
                 fingerprint: Callable[[Any, int], str], probabilities: Callable[[], dict],
                 live_started: Callable[[dict], bool]) -> dict:
    """算一場並在內容改變時寫入一版。``this_season``＝這次執行取定的本季；None＝讀不到首場日，該發的場改記錯誤。

    已知限制 R3-4（需求方接受，https://github.com/ruan6047/cpbl-analytics/issues/396#issuecomment-7966061863）：對決母體在同一次
    執行內有快取，重算時指紋會重讀、母體不會。第一次計算後季表或生涯對戰剛好更新，又因賽程或先發變動而重算，存下的
    會是舊母體的內容配新指紋；下一輪判定「沒有改變」，看點可能停在舊內容，直到其他輸入再變或開打。
    """
    out = {"game_sno": target["game_sno"], "game_date": target["game_date"].isoformat()}
    gate = rules.publish_gate(now=now, start=target["freeze"], has_gaps=False)
    if gate != "publish":
        return {**out, "action": gate}
    if _any_live_started(target, live_started):
        return {**out, "action": "started"}
    probability = _probability_of(probabilities(), target)
    with db.conn() as c, c.transaction():
        cur = c.cursor()
        cur.execute(READ_ONLY_TXN)
        starters = reader.read_starters(cur, target)
        latest = reader.latest_version(cur, target)
        saved = latest if latest and latest["target_game_date"] == target["game_date"] else None
        prior = reader.read_prior_games(cur, target)
        gaps = rules.prior_gaps(prior, reader.teams_of(target))
        may_wait = saved is None and not any(s["player_id"] for s in starters)
        gate = rules.publish_gate(now=now, start=target["freeze"], has_gaps=may_wait and bool(gaps))
        if gate != "publish":
            return {**out, "action": gate, "gaps": len(gaps)}
        if this_season is None:
            log.error("場號 %s 不發布：讀不到各年首場日，無法確認本季", target["game_sno"])
            return {**out, "action": "error", "error": "season_unknown"}
        # 這一輪讀不到勝率而最新一版有：比對時沿用那一版的，免得一時讀不到就多出兩版。
        compared = probability or (saved["win_probability"] if saved else None)
        inputs = [rules.rules_manifest(), this_season, starters, gaps, fingerprint(cur, target["year"])]

        def mark(p: dict | None) -> str:
            """指紋＝規則＋本季＋先發＋缺口＋輸入表內容＋顯示用勝率；和最新一版相同就不重算（例外見 R3-4）。"""
            return _digest([*inputs, rules.shown_probability(p)])

        if saved and saved["input_fingerprint"] == mark(compared):
            return {**out, "action": "unchanged", "version": saved["version"]}
        content = reader.read_content(cur, target, prior, starters)
        # 共用的母體載入自己取本季，不收參數。本季只升不降，算完仍相同就證明母體用的是同一季；剛好跨過開幕日 00:00 就不寫。
        if season.current_season() != this_season:
            return {**out, "action": "season_changed"}
        sources = reader.read_sources(cur, target)
    payload = {"schema": rules.SCHEMA, "rules": rules.rules_manifest(), **content, "win_probability": probability}
    if rehearsal is not None:
        payload["rehearsal"] = True
    if not rules.needs_new_version(latest, target_game_date=target["game_date"],
                                   digest=rules.content_hash(payload | {"win_probability": compared})):
        return {**out, "action": "unchanged", "version": latest["version"] if latest else None}
    digest = rules.content_hash(payload)
    payload |= {"sources": sources, "input_fingerprint": mark(probability)}
    version = (latest["version"] if latest else 0) + 1
    with db.conn() as c:
        cur = c.cursor()
        if not _unchanged_since(cur, target, starters, now=now, live_started=live_started):
            return {**out, "action": "changed_before_write"}
        wrote = _insert(cur, target, version=version, digest=digest, payload=payload,
                        clock=rehearsal.now if rehearsal else None)
    # 沒寫進去只有兩種可能：剛好跨過凍結時刻，或另一個同時執行的程式先寫了這一版。兩者都不重試。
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

    this_season = season.current_season() if targets and season.refresh(_read_scalar) else None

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

    def publish(target: dict) -> dict:
        return _publish_one(target, now=now, this_season=this_season, rehearsal=rehearsal, fingerprint=fingerprint,
                            probabilities=probabilities, live_started=live_started or _live_started)

    def publish_with_one_retry(target: dict) -> dict:
        out = publish(target)
        if out["action"] != "changed_before_write":
            return out
        log.info("場號 %s 寫入前資料已變動，重算一次", target["game_sno"])
        marks.clear()
        with db.conn() as c, c.transaction():
            cur = c.cursor()
            cur.execute(READ_ONLY_TXN)
            fresh = [t for t in reader.read_targets(cur, now)[0]
                     if (t["year"], t["game_sno"]) == (target["year"], target["game_sno"])]
        return {**(publish(fresh[0]) if fresh else out), "changed_before_write": True}

    games = []
    for target in targets:
        try:
            games.append(publish_with_one_retry(target))
        except Exception as exc:  # noqa: BLE001 — 單場失敗記錄後繼續；整體退出碼為 1
            log.exception("賽前看點場號 %s 失敗", target["game_sno"])
            games.append({"game_sno": target["game_sno"], "game_date": target["game_date"].isoformat(),
                          "action": "error", "error": type(exc).__name__})
    failed = any(g["action"] == "error" for g in games)
    published = sum(g["action"] == "published" for g in games)
    action = "error" if failed else "published" if published else "unchanged" if games else "no_target"
    return int(failed), {"action": action, "published": published, "games": games, "skipped": skipped}
