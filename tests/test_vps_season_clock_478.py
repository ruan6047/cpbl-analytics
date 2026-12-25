"""#478 V2：把時鐘撥到 2027 年，跑每日與每週流程的選場、寫入範圍與收尾碼。

逐場資料由替身提供（官方單場回應的解析另有測試）；選場、收官判定、分項重算、進度檔與 SQL 都是真的。
需要 ``CPBL_ISOLATED_TEST_DSN``；球員、隊伍與比分都是假值。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from cpbl import db, season_close, season_reopen
from cpbl.ingest import (
    splits_calc,
    vps_derived,
    vps_farm_final,
    vps_pitch_weekly,
    vps_season_splits,
    vps_stats_canonical,
)
from cpbl.ingest import vps_season_pipeline as pipeline
from tests import test_vps_splits_correction_478 as season_data
from tests.season_clock_478 import TZ, Clock, install
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行

YEAR = 2027
OPENING = date(YEAR, 3, 27)


def _at(month, day, hour=11, minute=10):
    return datetime(YEAR, month, day, hour, minute, tzinfo=TZ)


def _official(c, year, kind, sno, day):
    """官方賽程狀態：這一場已打完。"""
    season_data._insert(c, "game_schedule_status_revisions", year=year, kind_code=kind, game_season_code="1", game_sno=sno,
                        raw_present_status=1, raw_game_result="0", raw_game_date=day, raw_pre_exe_date=day,
                        payload_hash=f"{kind}{sno}", raw_payload="{}")


def _played(c, kind, sno, day):
    season_data._game(c, kind, sno, day)
    _official(c, YEAR, kind, sno, day)


class Host:
    def __init__(self, clock, root):
        self.clock, self.root, self.offered = clock, root, []

    def policy(self):
        with db.conn() as c:
            anchor = vps_season_splits.career_base_fingerprint(c)
        return {"year": YEAR, "daily": ["canonical", "splits", "sabr", "f_box"], "allow_stats": True, "models": {},
                "weekly": {"recent_days": 14, "max_games": 30}, "career_base_sha256": anchor,
                "expires_at": datetime(YEAR, 12, 31, 23, 59, tzinfo=TZ)}

    def run(self, lane="daily"):
        run = SimpleNamespace(now=self.clock.at, root=self.root, detail={}, retain_lock=False)
        self.offered = []
        execute = pipeline.execute_daily if lane == "daily" else pipeline.execute_weekly
        code = execute(run, self.policy())
        assert run.retain_lock is False
        return code, run.detail

    def files(self):
        return {path.name: json.loads(path.read_bytes()) for path in self.root.glob("vps-season-*.json")}


@pytest.fixture
def host(isolated_db, monkeypatch, tmp_path):  # noqa: F811
    """2026 兩軍都已收官、基底已結轉的庫；2027 還沒有任何列。"""
    clock = Clock(_at(1, 15))
    # 授權到期（vps_derived）是拿當下時刻比；不一起換的話，真實日期過了這裡的 2027 年日期就全部變成過期
    pool = install(monkeypatch, isolated_db, clock, vps_derived)
    host = Host(clock, tmp_path)
    major = season_close.read_major

    def read_major(cur, season, *, as_of):  # 2026 台灣大賽與戰績不是這裡要驗的，直接給結果
        if season == 2026:
            return season_close.LeagueClosure("major", 2026, True, "decided", champion_team_code="H")
        return major(cur, season, as_of=as_of)

    monkeypatch.setattr(season_close, "read_major", read_major)

    def canonical(_run, _policy, work, _previous):
        host.offered = list(work)
        return {}

    monkeypatch.setattr(vps_stats_canonical, "execute", canonical)

    def no_request(*_):
        raise AssertionError("這個情境不該對外發出請求")

    monkeypatch.setattr(vps_farm_final.StatsLiveSource, "fetch_game", no_request)
    monkeypatch.setattr(season_data, "YEAR", 2026)
    with db.conn() as c:
        for kind in "AD":
            season_data._game(c, kind, 1, date(2026, 7, 5))
            for side in ("batting", "pitching"):
                season_data._insert(c, f"{side}_splits_career_base", kind_code=kind, acnt="OLD", item_group_code="1",
                                    item_index=1, item_name="主場", plate_appearances=3)
        for sno in (1, 2, 3):
            day = date(2026, 10, sno)
            season_data._insert(c, "games", year=2026, kind_code="F", game_season_code="1", game_sno=sno, game_date=day,
                                home_team_code="H2", home_team_name="主隊", away_team_code="V2", away_team_name="客隊",
                                home_score=5, away_score=1)
            _official(c, 2026, "F", sno, day)
    splits_calc.build_splits(2026)
    splits_calc.build_career(YEAR)
    monkeypatch.setattr(season_data, "YEAR", YEAR)
    yield host
    pool.close()


def _closed(host):
    return season_close.closed_leagues(season_close.league_closure(now=host.clock.at, env={}))


def _years(year=None):
    """每張有年份的表：該年（或 2027 以外）的列數與雜湊；生涯列 9999 會跟著當季更新，不算在內。"""
    with db.conn() as c:
        tables = [row[0] for row in c.execute(
            "SELECT table_name FROM information_schema.columns JOIN information_schema.tables USING (table_schema, table_name) "
            "WHERE table_schema='cpbl' AND column_name='year' AND table_type='BASE TABLE' ORDER BY 1").fetchall()]
        where = "year = 2027" if year == YEAR else "year NOT IN (2027, 9999)"
        found = {table: c.execute(f"SELECT count(*), md5(coalesce(string_agg(t::text, chr(10) ORDER BY t::text), '')) "
                                  f"FROM cpbl.{table} t WHERE {where}").fetchone() for table in tables}
    return {table: value for table, value in found.items() if value[0]}


def test_january_without_a_schedule_does_nothing(host):
    assert _closed(host) == {"major", "farm"}
    before = _years()
    for lane in ("daily", "weekly"):
        code, detail = host.run(lane)
        assert code == 0 and detail["skipped"] is True, detail
    assert _years() == before and _years(YEAR) == {}


def test_schedule_alone_does_not_start_the_season(host):
    """賽程先匯入、還沒開打：2026 仍是收官狀態，也不會有任何寫入。"""
    with db.conn() as c:
        for sno in (1, 2):
            season_data._insert(c, "games", year=YEAR, kind_code="A", game_season_code="1", game_sno=sno, game_date=OPENING,
                                home_team_code="H", home_team_name="主隊", away_team_code="V", away_team_name="客隊")
    before = _years(YEAR)
    for at in (_at(3, 20), _at(3, 27)):       # 開幕日白天，比賽還沒打
        host.clock.at = at
        assert host.run()[0] == 0 and host.offered == []
        assert _closed(host) == {"major", "farm"}
    assert _years(YEAR) == before


def test_farm_opening_first_then_the_major_league(host):
    before = _years()
    host.clock.at = _at(3, 10)
    with db.conn() as c:
        _played(c, "D", 1, date(YEAR, 3, 9))
    code, detail = host.run()
    assert (code, host.offered) == (0, [(YEAR, "D", 1)])
    assert {kind: item["state"] for kind, item in detail["splits_results"].items()} == {"D": "verified"}
    assert _closed(host) == {"major"}                       # 一軍還停在 2026，沒有被二軍帶著切換
    assert season_data._names("D", "H1", "8", year=YEAR) == ["三月"] and season_data._names("A", "H1", "8", year=YEAR) == []

    host.clock.at = _at(3, 28)                          # 一軍開幕隔天
    with db.conn() as c:
        _played(c, "A", 1, OPENING)
    code, detail = host.run()
    assert host.offered == [(YEAR, "A", 1)] and _closed(host) == set()
    assert detail["splits_results"]["A"]["state"] == "verified"
    assert season_data._names("A", "H1", "8", year=YEAR) == ["三月"]
    # 當季總計要等開幕日之後那份發布收據，這一輪只會是待補，不得寫半套
    assert code == 69 and detail["held_lanes"] == {"sabr": "derived_sabr_season_totals_pending"}
    assert "team_der" not in _years(YEAR)

    assert _years() == before, "2027 的流程不得改到其他年份"
    assert set(host.files()) == {"vps-season-daily-2027.json"}


def test_career_rows_carry_2026_into_2027(host):
    host.clock.at = _at(3, 28)
    with db.conn() as c:
        _played(c, "A", 1, OPENING)
        season_data._insert(c, "batting_splits_career_base", kind_code="A", acnt="H1", item_group_code="8", item_index=7,
                            item_name="七月", plate_appearances=4)
    splits_calc.build_career(YEAR)
    host.run()
    assert season_data._names("A", "H1", "8", year=9999) == ["七月", "三月"]


def test_a_full_monday_checks_thirty_games_and_leaves_the_rest_for_next_week(host, monkeypatch):
    seen = []

    def reconcile(_c, game, **_):
        seen.append(game)
        return {"state": "verified", "game": list(game), "canonical_sha256": "a" * 64, "raw_sha256": "b" * 64,
                "observed_at": host.clock.at.isoformat(), "tracking_equipment": "supported"}

    monkeypatch.setattr(vps_pitch_weekly, "reconcile_game", reconcile)
    host.clock.at = _at(5, 10)
    with db.conn() as c:
        for sno in range(1, 37):                        # 兩週 36 場：一軍 22、二軍 14
            kind = "A" if sno <= 22 else "D"
            season_data._insert(c, "games", year=YEAR, kind_code=kind, game_season_code="1", game_sno=sno, home_score=1,
                                game_date=date(YEAR, 5, 9) - timedelta(days=sno % 12), away_score=2, home_team_code="H",
                                home_team_name="主隊", away_team_code="V", away_team_name="客隊")
            _official(c, YEAR, kind, sno, date(YEAR, 5, 9))
    assert host.run("weekly")[0] == 0
    first = list(seen)
    assert len(first) == len(set(first)) == 30
    seen.clear()
    host.clock.at = _at(5, 11)                          # 名額滿了的下一輪：先補沒查過的 6 場
    assert host.run("weekly")[0] == 0
    assert len(set(seen[:6]) - set(first)) == 6 and {game[0] for game in first + seen} == {YEAR}
    assert set(host.files()) == {"vps-season-weekly-2027.json"}


# ── 首頁切回與撤銷（#392 的工具，2027 開季用法）

ROWS = (("major", 2026), ("farm", 2026))


def test_reopening_and_revoking_only_change_the_closed_state(host):
    host.clock.at = _at(3, 26, 14)
    before = _years()
    for action, closed in (("apply", set()), ("apply", set()), ("revoke", {"major", "farm"}), ("apply", set())):
        with db.conn() as c:
            season_reopen.write_local(c, action, ROWS)
        assert _closed(host) == closed, action
        code, _ = host.run()                              # 每日流程不靠切回；沒有比賽就不寫
        assert code == 0 and host.offered == [] and _years() == before


def test_reopening_wears_off_and_the_new_season_closes_as_usual(host):
    with db.conn() as c:
        season_reopen.write_local(c, "apply", ROWS)
        _played(c, "D", 1, date(YEAR, 3, 9))
    host.clock.at = _at(3, 10)
    closures = season_close.league_closure(now=host.clock.at, env={})
    assert (closures["farm"].season, closures["farm"].override) == (2027, None)        # 二軍已走到 2027，不再靠紀錄
    assert (closures["major"].season, closures["major"].override) == (2026, "reopened")
    with db.conn() as c:
        for sno in (1, 2, 3):
            day = date(YEAR, 10, sno)
            season_data._insert(c, "games", year=YEAR, kind_code="F", game_season_code="1", game_sno=sno, game_date=day,
                                home_team_code="H2", home_team_name="主隊", away_team_code="V2", away_team_name="客隊",
                                home_score=5, away_score=1)
            _official(c, YEAR, "F", sno, day)
    host.clock.at = _at(10, 4)
    assert "farm" in _closed(host), "2026 的切回紀錄不得擋住 2027 收官"
