"""#477：「缺賽果」判準，以及 ``/api/info`` 與首頁聚合在四種情況下的表示。零 DB、零網路。

``prod-sync`` 標記自 2026-10-30 起沒有人寫，它的新舊不能代表資料有沒有跟上。四個案例的標記都停在
同一個舊時刻，只有「賽季缺賽果」可以提示。首頁文字的對應案例在
``web/src/components/home-freshness-477.test.tsx``。
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from cpbl.api.main import app
from cpbl.api.routers import daily, info
from cpbl.coverage import results_overdue
from cpbl.season_close import LeagueClosure
from tests.test_daily_summary import _GAME_COLS, _REVISION_COLS, _SIGNAL_COLS, _revision, _run

TAIPEI = timezone(timedelta(hours=8))
MARKER = datetime(2026, 10, 30, 10, 16, 58, tzinfo=TAIPEI)
DAY = date(2027, 5, 11)
NEXT_NOON = datetime(2027, 5, 12, 12, 0, tzinfo=TAIPEI)


def _row(sno=1, *, kind="A", day=DAY, status="scheduled", delay=None, orig=None) -> dict:
    return {"year": day.year, "kind_code": kind, "game_sno": sno, "game_date": day.isoformat(),
            "status": status, "delay_kind": delay, "orig_date": orig and orig.isoformat()}


# ---------------------------------------------------------------- 純函式

@pytest.mark.parametrize(("now", "count"), [
    (datetime(2027, 5, 11, 23, 0, tzinfo=TAIPEI), 0),      # 當晚剛打完
    (NEXT_NOON - timedelta(seconds=1), 0),                 # 隔天的每日更新還在寬限內
    (NEXT_NOON, 1),
    (NEXT_NOON.astimezone(UTC), 1),                        # 同一瞬間，與時區寫法無關
])
def test_a_missing_result_counts_from_the_next_day_noon(now, count):
    assert len(results_overdue([_row()], now=now)) == count


@pytest.mark.parametrize("row", [
    _row(status="postponed"),
    _row(status="reserved"),
    _row(status="unknown", delay="延賽"),                   # 官方狀態讀不到，但賽程已註記延賽
    _row(status="unknown", delay="保留", orig=DAY),
])
def test_postponed_and_suspended_games_are_not_missing(row):
    assert results_overdue([row], now=NEXT_NOON) == []


@pytest.mark.parametrize("row", [
    _row(status="final"),                                   # 官方說打完了、本站沒有
    _row(status="unknown"),                                 # 讀不到官方狀態不等於沒事
    _row(status="scheduled", delay="延賽", orig=date(2027, 4, 1)),   # 補賽日也過了
    _row(status="unknown", delay="延賽", orig=date(2027, 4, 1)),
])
def test_games_that_should_have_a_result_are_missing(row):
    assert results_overdue([row], now=NEXT_NOON) == [row]


# ---------------------------------------------------------------- /api/info 與 summary 的四個案例

class _InfoDb:
    def __init__(self, candidates) -> None:
        self.candidates, self.queries, self.games = candidates, [], 1

    @contextmanager
    def open_scalar(self):
        def scalar(sql, params=()):
            self.queries.append(sql)
            if "json_agg" in sql and "game_schedule_status_revisions" in sql:
                if isinstance(self.candidates, Exception):
                    raise self.candidates
                return self.candidates
            if "refresh_log" in sql:
                return MARKER
            if sql == "SELECT count(*) FROM cpbl.games":
                return self.games
            return None if "max(" in sql or "cv_metrics" in sql else 1
        yield scalar


def _candidate(sno=1, *, kind="A", day=DAY, present=1, result="", delay=None, orig=None) -> dict:
    return {"year": day.year, "kind_code": kind, "game_sno": sno, "game_date": day.isoformat(),
            "away_team_name": "統一7-ELEVEn獅", "home_team_name": "中信兄弟",
            "delay_kind": delay, "orig_date": orig and orig.isoformat(),
            "raw_present_status": present, "raw_game_result": result}


RESULT_FIELDS = {"prod_sync_stalled", "results_pending_games", "results_pending_list", "results_checked_at"}


def _info(monkeypatch, candidates, now, *, closure=None) -> dict:
    db = _InfoDb(candidates)
    monkeypatch.setattr(info, "_open_scalar", db.open_scalar)
    monkeypatch.setattr(info, "_utcnow", lambda: now.astimezone(UTC))

    def major_not_needed():
        if closure is None:
            raise AssertionError("沒有季後候選場次時不得另查收官判定")
        if isinstance(closure, Exception):
            raise closure
        return closure
    monkeypatch.setattr(info, "_major_not_needed", major_not_needed)
    response = TestClient(app).get("/api/info")
    assert response.status_code == 200
    return response.json()["metrics"]


def _summary(monkeypatch, now, *, latest, unresolved=(), revisions=()) -> dict:
    script = [(["latest", "next", "scoped"], [(latest, None, 360)]),
              (_GAME_COLS, []), (_GAME_COLS, list(unresolved))]
    if unresolved:
        script.append((_REVISION_COLS, list(revisions)))
    script += [(["refreshed_at", "ok", "scope"], [(MARKER, True, "prod-sync")]), (_SIGNAL_COLS, [])]
    body, _ = _run(monkeypatch, script, now=now.astimezone(UTC), today_local=now.date())
    return body["freshness"]


def _db_game(sno, day) -> tuple:
    return (day.year, "A", sno, day, "洲際", "ADD011", "統一7-ELEVEn獅", 0, "ACN011", "中信兄弟", 0,
            False, False, None, None)


CASES = {
    # 名稱：(現在, 最近完賽日, 缺賽果的場次)
    "休季": (datetime(2026, 12, 26, 13, 43, tzinfo=TAIPEI), date(2026, 10, 26), []),
    "賽季正常": (datetime(2027, 5, 12, 13, 43, tzinfo=TAIPEI), DAY, []),
    "賽季缺賽果": (datetime(2027, 5, 12, 13, 43, tzinfo=TAIPEI), date(2027, 5, 10), [90]),
    "2027 開季、標記停在 2026-10-30、賽果齊全":
        (datetime(2027, 3, 29, 13, 43, tzinfo=TAIPEI), date(2027, 3, 28), []),
}


@pytest.mark.parametrize("name", CASES)
def test_only_the_season_with_missing_results_is_reported(monkeypatch, name):
    now, latest, missing = CASES[name]

    metrics = _info(monkeypatch, [_candidate(s) for s in missing] or None, now)
    assert metrics["prod_sync_stalled"] is bool(missing)
    assert metrics["results_pending_games"] == len(missing)
    assert metrics["results_pending_list"] == [
        {"season": 2027, "kind_code": "A", "game_sno": s, "game_date": "2027-05-11",
         "away_team_name": "統一7-ELEVEn獅", "home_team_name": "中信兄弟"} for s in missing]
    assert datetime.fromisoformat(metrics["results_checked_at"]) == now
    # 主站契約：舊欄位都在，值仍是那個停用的標記
    assert metrics["prod_sync_last_at"] == MARKER.isoformat()
    assert metrics["prod_sync_age_hours"] > 36
    assert metrics["prod_sync_stall_after_h"] == 36

    freshness = _summary(monkeypatch, now, latest=latest,
                         unresolved=[_db_game(s, DAY) for s in missing],
                         revisions=[(DAY.year, *_revision(s, 1, "", DAY)[1:]) for s in missing])
    assert freshness["last_refresh"]["status"] == "unknown"
    assert freshness["last_refresh"]["at"] == MARKER.isoformat()
    assert "coverage" in freshness["last_refresh"]["reason"]
    assert freshness["coverage"]["status"] == ("pending_update" if missing else "covered")
    assert [g["game_sno"] for g in freshness["unresolved_games"]] == missing


def test_cancelled_series_game_is_not_missing(monkeypatch):
    """系列已分勝負後取消的場次（2026/C/7）永遠不會有賽果。"""
    day = date(2026, 10, 27)
    now = datetime(2026, 11, 5, 13, 0, tzinfo=TAIPEI)
    rows = [_candidate(7, kind="C", day=day)]
    cancelled = _info(monkeypatch, rows, now, closure=frozenset({(2026, "C", 7)}))
    assert (cancelled["prod_sync_stalled"], cancelled["results_pending_games"]) == (False, 0)
    assert cancelled["results_pending_list"] == []
    real_gap = _info(monkeypatch, rows, now, closure=frozenset())
    assert (real_gap["prod_sync_stalled"], real_gap["results_pending_games"]) == (True, 1)
    assert [g["game_sno"] for g in real_gap["results_pending_list"]] == [7]


def test_an_undecided_series_never_excuses_a_final_series_game(monkeypatch):
    """真的跑收官判定：台灣大賽還沒分勝負時，沒有賽果的 C 場次一律算缺，不會被當成取消。"""
    from cpbl import season_close
    from tests.test_season_close import major, major_games

    closure = major([replace(g, completed=False, official_status="scheduled")
                     if g.kind_code == "C" and g.game_sno >= 6 else g for g in major_games()])
    assert closure.status == "undecided"
    monkeypatch.setattr(season_close, "league_closure", lambda *a, **k: {"major": closure})
    skip = info._major_not_needed()
    metrics = _info(monkeypatch, [_candidate(7, kind="C", day=date(2026, 10, 27))],
                    datetime(2026, 11, 5, 13, 0, tzinfo=TAIPEI), closure=skip)
    assert [g["game_sno"] for g in metrics["results_pending_list"]] == [7]


def test_a_postponed_game_without_an_original_date_does_not_hide_a_real_gap(monkeypatch):
    rows = [_candidate(90, present=None, result=None, delay="延賽"), _candidate(91)]
    metrics = _info(monkeypatch, rows, NEXT_NOON)
    assert [g["game_sno"] for g in metrics["results_pending_list"]] == [91]


def test_a_game_without_team_names_is_still_listed(monkeypatch):
    row = {**_candidate(), "away_team_name": None, "home_team_name": None}
    game = _info(monkeypatch, [row], NEXT_NOON)["results_pending_list"][0]
    assert (game["away_team_name"], game["home_team_name"]) == ("未定", "未定")


def test_an_empty_database_makes_no_claim(monkeypatch):
    """沒有任何賽程時當然也查不到缺賽果，不能說成 0 場。"""
    db = _InfoDb(None)
    monkeypatch.setattr(db, "games", 0)
    monkeypatch.setattr(info, "_open_scalar", db.open_scalar)
    body = TestClient(app).get("/api/info").json()
    assert body["status"] == "maintenance" and not RESULT_FIELDS & set(body["metrics"])


def test_the_check_time_is_taken_before_the_query_and_used_for_the_grace(monkeypatch):
    """查詢途中跨過中午：回應說的時刻要和判定用的一致，不能宣稱查過了中午之後的狀態。"""
    clock = [NEXT_NOON - timedelta(seconds=1)]
    db = _InfoDb([_candidate()])

    @contextmanager
    def slow():
        with db.open_scalar() as scalar:
            yield scalar
        clock[0] = NEXT_NOON + timedelta(seconds=30)
    monkeypatch.setattr(info, "_open_scalar", slow)
    monkeypatch.setattr(info, "_utcnow", lambda: clock[0].astimezone(UTC))
    first, second = (TestClient(app).get("/api/info").json()["metrics"] for _ in range(2))
    assert datetime.fromisoformat(first["results_checked_at"]) == NEXT_NOON - timedelta(seconds=1)
    assert (first["results_pending_games"], second["results_pending_games"]) == (0, 1)


@pytest.mark.parametrize(("candidates", "closure"), [
    (RuntimeError("no such table"), None),                              # 候選場次查不到
    ("not a list", None),                                               # 形狀不符
    ([_candidate(7, kind="C", day=date(2027, 5, 1))], RuntimeError("closure")),  # 分不出是不是取消場
])
def test_unknown_is_left_out_instead_of_reported_as_healthy(monkeypatch, candidates, closure):
    metrics = _info(monkeypatch, candidates, NEXT_NOON, closure=closure)
    assert not RESULT_FIELDS & set(metrics)
    assert metrics["prod_sync_last_at"] == MARKER.isoformat()


@pytest.mark.parametrize("candidates", [None, [_candidate()]], ids=["原本正常", "原本缺賽果"])
def test_an_expired_snapshot_stops_claiming_the_results_verdict(monkeypatch, candidates):
    """背景查詢持續失敗：上限內沿用上一份，過了上限就不再說有沒有缺賽果（#477 審核第 1 輪）。"""
    db = _InfoDb(candidates)
    monkeypatch.setattr(info, "_open_scalar", db.open_scalar)
    monkeypatch.setattr(info, "_utcnow", lambda: NEXT_NOON.astimezone(UTC))
    monkeypatch.setattr(info, "_CACHE", info._InfoCache())
    good = info._compute()
    assert good.ok
    info._CACHE.offer(good)

    @contextmanager
    def down():
        raise RuntimeError("db down")
        yield
    monkeypatch.setattr(info, "_open_scalar", down)

    def after(seconds):
        monkeypatch.setattr(info, "_wall", lambda: good.computed_at + seconds)
        info._CACHE.offer(info._compute())          # 這一輪又失敗，不蓋掉上一份成功的
        response = TestClient(app).get("/api/info")
        assert response.status_code == 200
        return response.json()
    recent, expired = after(info.CACHE_MAX_STALE_SECONDS), after(info.CACHE_MAX_STALE_SECONDS + 1)
    assert recent["status"] == "running" and recent["metrics"]["prod_sync_stalled"] is bool(candidates)
    assert recent["metrics"]["results_pending_games"] == len(recent["metrics"]["results_pending_list"]) == len(candidates or [])
    assert expired["status"] == "maintenance"
    assert expired["metrics"] == {k: v for k, v in recent["metrics"].items() if k not in RESULT_FIELDS}


def test_missing_results_closure_reads_only_the_major_league(monkeypatch):
    seen = {}

    def closure(season=None, *, leagues, now):
        seen["leagues"] = tuple(leagues)
        return {"major": LeagueClosure("major", 2026, True, "decided", not_needed_keys=frozenset({(2026, "C", 7)}))}
    monkeypatch.setattr("cpbl.season_close.league_closure", closure)
    assert info._major_not_needed() == frozenset({(2026, "C", 7)})
    assert seen["leagues"] == ("major",)


# ---------------------------------------------------------------- 只有一邊有比分

@pytest.mark.parametrize(("home", "away", "evidence", "final", "completed"), [
    (None, 3, False, False, False), (3, None, False, False, False), (None, None, False, False, False),
    (None, 3, False, True, False),                          # 官方 final 只補 0:0，SQL 版也一樣
    (None, 3, True, False, True),                           # 有完賽證據就算
    (0, 3, False, False, True), (0, 0, False, True, True),
])
def test_summary_treats_a_null_score_like_the_sql_rule(home, away, evidence, final, completed):
    row = {"home_score": home, "away_score": away, "game_date": DAY, "has_evidence": evidence,
           "official_final": final, "kind_code": "A", "season": 2027}
    assert daily._completed(row, date(2027, 5, 12)) is completed


def test_a_game_with_only_one_score_is_listed_on_the_home_page(monkeypatch):
    game = list(_db_game(90, DAY))
    game[7] = 3                                             # 客隊 3 分
    game[10] = None                                         # 主隊沒有比分
    freshness = _summary(monkeypatch, NEXT_NOON, latest=date(2027, 5, 10), unresolved=[tuple(game)],
                         revisions=[(DAY.year, *_revision(90, 1, "", DAY)[1:])])
    assert [g["game_sno"] for g in freshness["unresolved_games"]] == [90]
    assert freshness["coverage"]["status"] == "pending_update"


# ---------------------------------------------------------------- 真 SQL（只在 CI 的拋棄式資料基底跑；整筆回滾）

def test_the_query_returns_only_past_major_games_without_a_result(monkeypatch):
    from cpbl.db import conn
    from tests.test_championship_autofill_db import _on_ci_base

    if not _on_ci_base():
        pytest.skip("需 CI 資料基底：會寫入測試列再回滾，不碰本機主庫")
    today = datetime.now(TAIPEI).date()
    games = [  # 場號, 賽別, 幾天前, 主隊比分（或主客兩隊）, 官方結果（None＝沒有官方列）, 完賽證據
        (1, "A", 1, 0, None, False), (2, "A", 2, 0, "", False), (3, "A", 2, 0, "1", False),
        (4, "A", 2, 5, "0", False), (5, "A", 2, 0, "", True), (6, "A", 0, 0, "", False),
        (7, "A", 31, 0, "", False), (8, "D", 2, 0, "", False), (9, "E", 2, 3, "", False),
        (10, "A", 2, None, "", False),                      # 比分是 NULL，不是 0
        (11, "A", 2, (None, 3), "", False), (12, "A", 2, (3, None), "", False),    # 只有一邊有比分
        (13, "A", 2, (None, 3), "", True)]
    with conn() as c, c.transaction(force_rollback=True):
        cur = c.cursor()
        for sno, kind, ago, score, result, evidence in games:
            day = today - timedelta(days=ago)
            home, away = score if isinstance(score, tuple) else (score, 0)
            cur.execute("INSERT INTO cpbl.games (year, kind_code, game_season_code, game_sno, game_date, home_score,"
                        " away_score) VALUES (2099, %s, '0', %s, %s, %s, %s)", (kind, sno, day, home, away))
            if result is not None:
                cur.execute("INSERT INTO cpbl.game_schedule_status_revisions (year, kind_code, game_sno,"
                            " raw_present_status, raw_game_result, raw_game_date, payload_hash, raw_payload)"
                            " VALUES (2099, %s, %s, 1, %s, %s, 'x', '{}')", (kind, sno, result, day))
            if evidence:
                cur.execute("INSERT INTO cpbl.game_completion_evidence (year, kind_code, game_sno, evidence_kind)"
                            " VALUES (2099, %s, %s, 'official_box_final')", (kind, sno))
        # 同一場有多筆官方修訂：後看到的那筆（延賽）才算
        cur.execute("INSERT INTO cpbl.game_schedule_status_revisions (year, kind_code, game_sno, raw_present_status,"
                    " raw_game_result, raw_game_date, payload_hash, raw_payload, last_seen_at)"
                    " VALUES (2099, 'A', 10, 1, '1', %s, 'y', '{}', now() + interval '1 hour')",
                    (today - timedelta(days=2),))
        rows = info._unresolved_games(lambda sql, params=(): info._scalar_on(c, sql, params))
        # 首頁聚合在同一批資料上要列出同樣的場次與狀態
        monkeypatch.setattr(daily, "conn", lambda: nullcontext(c))
        monkeypatch.setattr(daily, "_season_closure", lambda season: None)
        monkeypatch.setattr(daily, "_pregame_source", lambda: (None, {}))
        monkeypatch.setattr(daily.settings, "redis_url", None)
        summary = daily._daily_summary(season=2099, kind_code="A")
    got = {(r["kind_code"], r["game_sno"]): r["status"] for r in rows if r["year"] == 2099}
    assert got == {("A", 1): "unknown", ("A", 2): "scheduled", ("A", 3): "postponed", ("E", 9): "scheduled",
                   ("A", 10): "postponed", ("A", 11): "scheduled", ("A", 12): "scheduled"}
    assert {(g["kind_code"], g["game_sno"]): g["status"] for g in summary["freshness"]["unresolved_games"]} == got
    noon = datetime.combine(today, datetime.min.time(), TAIPEI) + timedelta(hours=12)
    overdue = results_overdue([r for r in rows if r["year"] == 2099], now=noon)
    assert sorted((r["kind_code"], r["game_sno"]) for r in overdue) == [
        ("A", 1), ("A", 2), ("A", 11), ("A", 12), ("E", 9)]
