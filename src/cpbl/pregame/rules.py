"""賽前看點的規則（#396，純函式；門檻由需求方 2026-12-22 核定）。

- 打者近況：近 10 場有打席的比賽至少 25 打席、本季至少 100 打席、OPS 差至少 .250，每隊最多 3 人。
- 牛棚：近 7 個日曆日（不含比賽日）有一軍後援出賽的投手；燈號沿用 :func:`watch_rules.bullpen_load`。
- 對決：可信度 0.60、覆蓋率 0.60、至少 10 打席（以統計用的機會數計，不含故意四壞與犧牲觸擊；
  畫面顯示的實際打席只會相等或更多）。⛔ 0.60 只用在本模組，``/matchups`` 仍是 0.75。
- 「較明確／線索弱」的分界直接引用 :data:`matchup_insights.CREDIBILITY_GATE`，⛔ 不複製數字。
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, time, timedelta
from fractions import Fraction
from typing import Any
from zoneinfo import ZoneInfo

from cpbl.models.matchup_insights import CREDIBILITY_GATE, WOBA_VERSION, InsightCandidate
from cpbl.playoffs.watch_rules import POLICY_VERSION

_TAIPEI = ZoneInfo("Asia/Taipei")

SCHEMA = "pregame-watch/v1"
RULES_VERSION = "pregame-rules/v1"

CANDIDATE_TEAM_GAMES = 5
FORM_GAMES = 10
FORM_MIN_PA = 25
SEASON_MIN_PA = 100
FORM_OPS_GAP = 0.250  # 二進位可精確表示，與 Fraction 比較沒有誤差
FORM_LIMIT = 3

BULLPEN_DAYS = 7
#: 畫面只列前三天；比賽當天恆為 0，不顯示。
BULLPEN_SHOWN_OFFSETS = (3, 2, 1)
_LEVEL_ORDER = {"high": 0, "medium": 1, "unknown": 2, "low": 3}

PREGAME_CREDIBILITY_GATE = 0.60
#: 與 ``cpbl.api.routers.players._COVERAGE_GATE`` 同值但各自獨立（測試核對相等）。
PREGAME_COVERAGE_GATE = 0.60
MATCHUP_MIN_OPPORTUNITIES = 10

PUBLISH_WINDOW = timedelta(hours=36)
#: 前面的比賽資料不齊時，首版最晚等到賽日這個時刻，或凍結時刻前 150 分鐘（取較早者）就照發並標缺口。
#: 150＝要保住的 120 分鐘＋timer 間隔 30 分鐘。
FIRST_PUBLISH_BY = time(12)
LATEST_FIRST_PUBLISH = timedelta(minutes=150)


def rules_manifest() -> dict:
    """寫進每一版 payload 的規則版本與門檻值。"""
    return {
        "version": RULES_VERSION,
        "candidates": {"team_games": CANDIDATE_TEAM_GAMES},
        "form": {"games": FORM_GAMES, "min_pa": FORM_MIN_PA, "season_min_pa": SEASON_MIN_PA,
                 "ops_gap": FORM_OPS_GAP, "limit": FORM_LIMIT},
        "bullpen": {"days": BULLPEN_DAYS, "policy_version": POLICY_VERSION},
        "matchup": {"credibility_gate": PREGAME_CREDIBILITY_GATE, "clear_gate": CREDIBILITY_GATE,
                    "coverage_gate": PREGAME_COVERAGE_GATE, "min_opportunities": MATCHUP_MIN_OPPORTUNITIES,
                    "woba_version": WOBA_VERSION},
    }


def _total(rows: Sequence[Mapping[str, Any]], key: str) -> int:
    return sum(int(r.get(key) or 0) for r in rows)


def batting_line(rows: Iterable[Mapping[str, Any]]) -> dict:
    """加總逐場打擊列 → 打席、打數、安打、全壘打與 OPS（整數計數組成的精確分數；分母為 0 ⇒ None）。"""
    rows = list(rows)
    ab, h, bb, hbp, sf = (_total(rows, k) for k in ("at_bats", "hits", "bb", "hbp", "sac_fly"))
    reach = ab + bb + hbp + sf
    ops = Fraction(h + bb + hbp, reach) + Fraction(_total(rows, "total_bases"), ab) if ab and reach else None
    return {"games": len(rows), "pa": _total(rows, "plate_appearances"), "ab": ab, "h": h,
            "hr": _total(rows, "home_runs"), "ops": ops}


def form_items(rows_by_hitter: Mapping[str, Sequence[Mapping[str, Any]]],
               names: Mapping[str, str]) -> dict:
    """候選打者（每人的列依時間舊到新）→ 列出的近況與「開季打席不足」註記。

    ``early_season``＝這隊沒有任何候選打者達到本季最低打席；畫面只在沒有人列出時才用它補一句說明。
    """
    found: list[tuple[Fraction, dict]] = []
    enough = False
    for pid, all_rows in rows_by_hitter.items():
        rows = [r for r in all_rows if (r.get("plate_appearances") or 0) > 0]
        season, recent = batting_line(rows), batting_line(rows[-FORM_GAMES:])
        if season["pa"] < SEASON_MIN_PA:
            continue
        enough = True
        if recent["pa"] < FORM_MIN_PA or season["ops"] is None or recent["ops"] is None:
            continue
        gap = recent["ops"] - season["ops"]
        if abs(gap) < FORM_OPS_GAP:  # ⛔ 不先四捨五入，也不用浮點差：剛好 .250 要留、.2496 要擋
            continue
        found.append((abs(gap), {
            "player_id": pid, "name": names.get(pid) or pid, "direction": "up" if gap > 0 else "down",
            "recent": {**recent, "ops": round(float(recent["ops"]), 3)},
            "season": {**season, "ops": round(float(season["ops"]), 3)},
        }))
    found.sort(key=lambda x: (-x[0], x[1]["player_id"]))
    return {"items": [item for _, item in found[:FORM_LIMIT]], "early_season": not enough}


_LOAD_FIELDS = ("level", "label", "complete", "triggers", "incomplete", "full_rest_days", "last_pitch_date",
                "rest_unknown_reason", "unattributed")


def bullpen_items(pitchers: Iterable[Mapping[str, Any]]) -> list[dict]:
    """``{player_id, name, saves, holds, load}`` → 排序後的牛棚列（高、中、未知、低；再依前三天球數）。"""
    out = []
    for p in pitchers:
        load = p["load"]
        days = [{k: d[k] for k in ("date", "offset", "pitches", "appearances", "complete")}
                for d in sorted(load["days"], key=lambda d: -d["offset"]) if d["offset"] in BULLPEN_SHOWN_OFFSETS]
        out.append({**{k: p[k] for k in ("player_id", "name", "saves", "holds")},
                    "load": {**{k: load.get(k) for k in _LOAD_FIELDS}, "days": days}})
    return sorted(out, key=lambda p: (_LEVEL_ORDER.get(p["load"]["level"], len(_LEVEL_ORDER)),
                                      -sum(d["pitches"] for d in p["load"]["days"]), p["player_id"]))


def matchup_items(candidates: Iterable[InsightCandidate], *, pitcher_coverage: float,
                  hitter_coverage: Mapping[str, float], plate_appearances: Mapping[str, int],
                  names: Mapping[str, str]) -> list[dict]:
    """通過本卡門檻的對決，可信度由高到低；全部保留，收合只在畫面。"""
    if pitcher_coverage < PREGAME_COVERAGE_GATE:
        return []
    kept = [c for c in candidates
            if c.shrunk.credibility >= PREGAME_CREDIBILITY_GATE and c.opportunities >= MATCHUP_MIN_OPPORTUNITIES
            and hitter_coverage.get(c.opponent_id, 0.0) >= PREGAME_COVERAGE_GATE]
    kept.sort(key=lambda c: (-c.shrunk.credibility, c.opponent_id))
    return [{
        "player_id": c.opponent_id, "name": names.get(c.opponent_id) or c.opponent_id,
        "plate_appearances": plate_appearances.get(c.opponent_id) or c.opportunities,
        "opportunities": c.opportunities,
        "observed": round(c.observed, 3), "expected": round(c.expected, 3),
        "delta_shrunk": round(c.shrunk.delta_shrunk, 4), "credibility": round(c.shrunk.credibility, 4),
        "tier": "clear" if c.shrunk.credibility >= CREDIBILITY_GATE else "weak",
        "favors": "hitter" if c.shrunk.delta_shrunk > 0 else "pitcher",
    } for c in kept]


#: 官方 GameResult：1＝延賽、2＝保留。改期後 games.game_date 會移到新日期；還沒移走時不該擋住後面的比賽。
_NOT_PLAYED_RESULTS = ("1", "2")


def prior_gaps(games: Iterable[Mapping[str, Any]], teams: Iterable[str]) -> list[dict]:
    """兩隊在比賽日之前排定、但結果或 box 還沒進庫的比賽。延賽與保留（未續賽）不算缺口。"""
    out = []
    games = list(games)
    for team in teams:
        for g in games:
            if team not in (g["away_team_code"], g["home_team_code"]) or (g["completed"] and g["box_ready"]):
                continue
            if not g["completed"] and str(g.get("raw_game_result") or "") in _NOT_PLAYED_RESULTS:
                continue
            out.append({"team_code": team, "game_sno": g["game_sno"], "game_date": g["game_date"].isoformat(),
                        "reason": "box_missing" if g["completed"] else "not_final"})
    return out


#: 看點以外的紀錄欄：單獨變動（每日更新改了時間戳）不構成新的看點。勝率只比看得到的部分。
_NOT_CONTENT = ("sources", "input_fingerprint", "win_probability")
#: 對決的內部統計量不顯示；母體每天微幅變動就會改到小數，不該因此多出畫面相同的一版。強弱與方向由
#: ``tier``／``favors`` 表達，仍在雜湊內。
_NOT_SHOWN = ("credibility", "delta_shrunk", "pitcher_coverage")


def _shown(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _shown(v) for k, v in value.items() if k not in _NOT_SHOWN}
    if isinstance(value, (list, tuple)):
        return [_shown(v) for v in value]
    return value


def _probability_text(value: float) -> str:
    """與前端 ``pregame-card.ts::formatProbability`` 同一規則；兩邊用同一份案例檔測試，⛔ 改一邊要一起改。"""
    percent = value * 100
    if percent > 99.5:
        return ">99%"
    if percent < 0.5:
        return "<1%"
    return f"{math.floor(percent + 0.5)}%"


def shown_probability(output: Mapping[str, Any] | None) -> dict | None:
    """勝率卡上會看到的部分：百分比文字、模型版本、降級狀態。其他小數變動看不到。"""
    if not output:
        return None
    return {"text": _probability_text(output["home_win_probability"]),
            "model_version": output.get("model_version"), "degradation": output.get("degradation")}


def content_hash(payload: Mapping[str, Any]) -> str:
    """看點內容的雜湊：含顯示用勝率；不含資料時間戳與輸入指紋，它們單獨變動不構成新版。"""
    content = _shown({k: v for k, v in payload.items() if k not in _NOT_CONTENT})
    content["win_probability"] = shown_probability(payload.get("win_probability"))
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def needs_new_version(latest: Mapping[str, Any] | None, *, target_game_date: date, digest: str) -> bool:
    """只和最新一版比：沒有版本、比賽日不同、或內容不同才出新版（A→B→A 會有三版）。"""
    return (latest is None or latest["target_game_date"] != target_game_date or latest["content_hash"] != digest)


def start_instant(value: Any) -> datetime | None:
    """官方 ``PreExeDate`` → 台北開賽時刻；缺漏、無法解析或 00:00（官方占位值）⇒ None。"""
    text = str(value or "").strip()
    if "T" not in text and " " not in text:
        return None
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        return None
    if at.time() == time(0):
        return None
    return at.replace(tzinfo=_TAIPEI) if at.tzinfo is None else at.astimezone(_TAIPEI)


def freeze_instant(rows: Iterable[Mapping[str, Any]], game_date: date) -> datetime | None:
    """這場自己的凍結時刻：``game_date`` 當天仍有效過的官方開賽時刻中最早的一個；沒有或分不清楚 ⇒ None。

    ``rows``＝官方賽程列，依官方選列規則排序。當天延後開打，仍凍結在原定時刻。

    修訂表每種內容只有一列，只記首次與最後看到的時間；同一內容再出現不會留下新的列，⛔ 不能當成逐次歷程。
    所以一個時刻只有在「最後一次看到之後、賽日 00:00 之前，同一比賽日的另一列有被看到」時，才當成賽日前已被取代
    而排除；其餘都算仍有效，取最早；其中有時刻不明的 ⇒ None。

    已知限制 R3-2（需求方接受，https://github.com/ruan6047/cpbl-analytics/issues/396#issuecomment-7966061863）：上面的「另一列」
    不分是不是官方當時的現行列。賽日前較晚看到一筆非現行的較晚時刻、賽日當天才真的延後，原定時刻會被誤排除，
    凍結偏晚，可能把開打後的內容存成「賽前」且永久保留；反過來，較晚看到的非現行 00:00 列會讓時刻已知的正常場次
    不發布。
    """
    rows = [r for r in rows if r["raw_game_date"] == game_date]
    midnight = datetime.combine(game_date, time(0), _TAIPEI)
    starts = []
    for i, row in enumerate(rows):
        if i and any(row["last_seen_at"] < seen < midnight for r in rows for seen in (r["fetched_at"], r["last_seen_at"])):
            continue
        start = start_instant(row["pre_exe_date"])
        if start is None or start.date() != game_date:
            return None
        starts.append(start)
    return min(starts, default=None)


def publish_gate(*, now: datetime, start: datetime, has_gaps: bool) -> str:
    """``publish``／``waiting``（首版資料未齊、還可以等）／``too_early``／``started``。

    ``start``＝凍結時刻。``has_gaps`` 只在「還沒有這個比賽日的版本、兩隊先發也都沒公布」時才給 True：
    缺口只能延後這種首版，⛔ 不擋先發公布或之後的更新。
    """
    if now >= start:
        return "started"
    if start - now > PUBLISH_WINDOW:
        return "too_early"
    by = min(datetime.combine(start.astimezone(_TAIPEI).date(), FIRST_PUBLISH_BY, _TAIPEI), start - LATEST_FIRST_PUBLISH)
    return "waiting" if has_gaps and now < by else "publish"
