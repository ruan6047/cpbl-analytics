"""#478 匯入的 VPS lane 模組：不連資料庫、不發請求的既有行為（移植自 #393 當時的 lane 測試）。

需要真 PostgreSQL 的部分（進階合併、www 補欄、分項重算）由隔離演練驗證，不在這裡重建。
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from cpbl.ingest import vps_season_daily as daily
from cpbl.ingest import vps_season_pipeline as pipeline
from cpbl.ingest import vps_stats_canonical

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def now():
    """每個測試開始時才取：程式拿授權到期時間比對當下時刻，匯入時就取的話，整套測試跑久了會先過期。"""
    return datetime.now(ZoneInfo("Asia/Taipei"))


def _policy(now, **overrides):
    return {"year": now.year, "daily": ["labels", "pa", "advanced"], "allow_stats": True, "models": {},
            "expires_at": now + timedelta(minutes=10), **overrides}


def test_offseason_stops_before_any_database_or_http_access(monkeypatch, now):
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: {"major", "farm"})
    monkeypatch.setattr(daily, "conn", lambda: pytest.fail("開了資料庫連線"))
    monkeypatch.setattr(daily.httpx, "Client", lambda **_: pytest.fail("建立了 stats 連線"))
    run = SimpleNamespace(now=now, detail={})
    assert daily.execute(run, _policy(now), {}, lambda _: pytest.fail("寫了進度")) == 0
    assert run.detail["reason"] == "no_recent_eligible_games"


def test_known_pending_does_not_block_independent_pa(monkeypatch, now):
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily, "_recent", lambda *_: [(now.year, "A", 2)])
    monkeypatch.setattr(daily, "_changed_inputs", lambda *_a, **_kw: (
        {"labels": {"A-2": "a"}, "pa": {"A-2": "b"}}, {"A-1": "not_ready"}))

    def labels(*_a, **_kw):
        raise ValueError("derived_model_digest")

    def pa(run, *_a, **_kw):
        run.detail["pa_results"] = {"A-2": {"build_state": "published"}}
        return 0

    monkeypatch.setattr(daily.derived, "_labels", labels)
    monkeypatch.setattr(daily.derived, "_pa", pa)
    run, state = SimpleNamespace(now=now, detail={}, retain_lock=False), {}
    assert daily.execute(run, _policy(now, daily=["labels", "pa"]), state, lambda _: None) == 69
    assert state["pa"] == {"A-2": "b"} and state["pending"] == {"A-1": "not_ready"}
    assert state.get("labels", {}) == {}
    assert run.detail["held_lanes"] == {"labels": "derived_model_digest"}


def test_progress_ledger_is_private_and_untouched_when_unchanged(tmp_path, now):
    path = pipeline.ledger_path(SimpleNamespace(root=tmp_path), "daily", now.year)
    assert pipeline.load_ledger(path) == {}
    pipeline.save_ledger(path, {"pa": {"A-1": "abc"}})
    first = path.stat().st_ino
    pipeline.save_ledger(path, {"pa": {"A-1": "abc"}})
    assert path.stat().st_ino == first and path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_bytes()) == {"pa": {"A-1": "abc"}}


def test_weekly_does_not_record_progress_when_the_commit_result_is_unknown(tmp_path, monkeypatch, now):
    run = SimpleNamespace(now=now, root=tmp_path, detail={}, retain_lock=False)

    @contextmanager
    def conn():
        yield object()

    def unknown(run, _):
        run.retain_lock = True
        raise OSError("commit lost")

    monkeypatch.setattr(pipeline.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(pipeline, "_transaction", lambda _: None)
    monkeypatch.setattr(pipeline, "conn", conn)
    monkeypatch.setattr(pipeline, "_finish", unknown)
    monkeypatch.setattr(pipeline.vps_pitch_weekly, "execute", lambda *_a, **_kw: {
        "state": "reconciled", "games": [{"state": "verified", "game": [now.year, "A", 1]}],
        "next_state": {"verified": {}}})
    with pytest.raises(OSError, match="commit lost"):
        pipeline.execute_weekly(run, _policy(now, weekly={"recent_days": 14, "max_games": 30}))
    assert run.retain_lock and not any(tmp_path.iterdir())


def test_archived_stats_game_verifies_common_values_and_holds_partial_events():
    doc = json.loads((ROOT / "tests/fixtures/stats_game_2026-A-234.json").read_bytes())
    authority = {"game_date": date.fromisoformat(doc["PreExeDate"][:10]),
                 "away_team_code": doc["Visiting"]["Team"]["Code"], "away_score": doc["Visiting"]["Score"],
                 "home_team_code": doc["Home"]["Team"]["Code"], "home_score": doc["Home"]["Score"]}
    rows, events, pending = vps_stats_canonical.project((2026, "A", 234), doc, authority)
    assert {table: len(value) for table, value in rows.items()} == {
        "game_scoreboard": 18, "batting_gamelog": 22, "pitching_gamelog": 6}
    assert all("error_cnt" not in row for row in rows["game_scoreboard"])
    assert events is None and pending == ["stats_canonical_final_event_score"]
