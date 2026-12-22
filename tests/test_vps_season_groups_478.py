"""#478：lane 的當季 SABR 與二軍總冠軍賽球員列——選場、待補與寫入。

不連資料庫的部分用假物件；用 ``isolated_db`` 的測試只在 ``CPBL_ISOLATED_TEST_DSN`` 指到隔離庫時執行。
stats 回應是照官方結構寫的合成資料，沒有真實球員。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from cpbl import db, farm_championships
from cpbl.ingest import vps_farm_final as farm
from cpbl.ingest import vps_season_daily as daily
from cpbl.ingest import vps_season_pipeline as pipeline
from cpbl.ingest import vps_season_sabr as lane_sabr
from tests import test_vps_splits_correction_478 as season_data
from tests.season_clock_478 import Clock, install
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_vps_season_clock_478 import _official

TZ = ZoneInfo("Asia/Taipei")
YEAR = 2027
NOW = datetime(YEAR, 4, 5, 11, 10, tzinfo=TZ)


def _run(tmp_path, now=NOW):
    return SimpleNamespace(now=now, root=tmp_path, detail={}, retain_lock=False)


# ─────────────────────────────── 每日流程：各組互不牽連

def _policy(*groups):
    return {"year": YEAR, "daily": list(groups), "allow_stats": True, "models": {},
            "weekly": {"recent_days": 14, "max_games": 30}, "expires_at": NOW + timedelta(days=30)}


def test_policy_accepts_the_two_new_groups():
    assert {"sabr", "f_box"} <= pipeline.DAILY


def test_farm_final_never_enters_the_regular_work_list(monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: set())
    monkeypatch.setattr(daily, "_recent", lambda _y, kinds, _d: asked.append(tuple(kinds)) or [])
    daily.execute(_run(tmp_path), _policy("pa"), {}, lambda _: None)
    assert asked == [("A", "E", "C", "D")]


@pytest.mark.parametrize(("f_box", "sabr_state", "code"), [("pending", "verified", 69), ("verified", "pending", 69),
                                                           ("verified", "verified", 0)])
def test_new_groups_run_without_regular_games_and_after_both_leagues_close(monkeypatch, tmp_path, f_box, sabr_state, code):
    # 決勝場隔天二軍已收官、當天也沒有其他比賽：一般清單是空的，總冠軍賽與待補的 SABR 仍要處理。
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: {"major", "farm"})
    monkeypatch.setattr(farm, "execute", lambda *_: {"F-3": {"state": f_box}})
    monkeypatch.setattr(lane_sabr, "execute", lambda *_: {"state": sabr_state, "basis": "b", "reason": "r"})
    ledger, saves = {}, []
    assert daily.execute(_run(tmp_path), _policy("f_box", "sabr"), ledger, lambda d: saves.append(json.dumps(d))) == code
    assert ledger["f_box"]["F-3"]["state"] == f_box
    assert saves


def test_farm_final_failure_does_not_stop_the_other_groups(monkeypatch, tmp_path):
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: {"major", "farm"})

    def broken(*_):
        raise ValueError("farm_final_box")

    monkeypatch.setattr(farm, "execute", broken)
    monkeypatch.setattr(lane_sabr, "execute", lambda *_: {"state": "verified", "basis": "b"})
    run, ledger = _run(tmp_path), {}
    assert daily.execute(run, _policy("f_box", "sabr"), ledger, lambda _: None) == 69
    assert run.detail["held_lanes"] == {"f_box": "farm_final_box"}
    assert ledger["sabr"]["state"] == "verified"


def test_farm_final_needs_stats_permission(monkeypatch, tmp_path):
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: {"major", "farm"})
    monkeypatch.setattr(farm, "execute", lambda *_: pytest.fail("沒有授權仍發出請求"))
    run = _run(tmp_path)
    assert daily.execute(run, {**_policy("f_box"), "allow_stats": False}, {}, lambda _: None) == 69
    assert run.detail["f_box_state"] == "held_no_stats_authority"


# ─────────────────────────────── SABR

def _receipt(root, *, as_of="2027-04-05", state="published", tables=("batting_current", "pitching_current"), year=YEAR,
             name="r1", rows=None):
    directory = root / "daily-current-published"
    directory.mkdir(exist_ok=True)
    (directory / f"{name}.json").write_text(json.dumps({
        "version": 1, "state": state, "rows": dict.fromkeys(tables, 9) if rows is None else rows,
        "request": {"year": year, "as_of": as_of, "tables": list(tables)}}))


@pytest.mark.parametrize(("change", "ready"), [
    ({}, True),
    ({"state": "no_observations", "rows": {"batting_current": 0, "pitching_current": 0}}, False),
    ({"state": "no_observations"}, False),
    ({"rows": {"batting_current": 9, "pitching_current": 0}}, False),      # 有發布，但其中一張表是空的
    ({"rows": {"batting_current": 0, "pitching_current": 9}}, False),
    ({"rows": {"batting_current": 9}}, False),
    ({"rows": {}}, False),
    ({"as_of": "2027-04-04"}, False),            # 比賽當天早上那份：不含當晚的成績
    ({"tables": ("batting_current",)}, False),
    ({"year": 2026}, False),
    ({"state": "failed"}, False),
])
def test_season_totals_must_be_published_after_the_last_game(tmp_path, change, ready):
    _receipt(tmp_path, **change)
    assert lane_sabr.totals_published(tmp_path, YEAR, date(YEAR, 4, 4)) is ready


def test_missing_or_broken_receipts_mean_not_ready(tmp_path):
    assert not lane_sabr.totals_published(tmp_path, YEAR, date(YEAR, 4, 4))
    _receipt(tmp_path)
    (tmp_path / "daily-current-published" / "r0.json").write_text("{")
    (tmp_path / "daily-current-published" / "r2.json").write_text("[]")
    assert lane_sabr.totals_published(tmp_path, YEAR, date(YEAR, 4, 4))   # 壞檔不得蓋掉好的收據


@pytest.fixture
def sabr_inputs(monkeypatch, tmp_path):
    state = {"games": [(1, date(YEAR, 4, 3)), (2, date(YEAR, 4, 4))], "livelog": [1, 2], "basis": "b1", "built": [], "behind": {},
             "result": {"errors": [], "completed_games": 2}}
    monkeypatch.setattr(lane_sabr, "_inputs", lambda _y: (state["games"], state["livelog"], state["behind"], state["basis"]))
    monkeypatch.setattr(lane_sabr.sabr, "build_current_season", lambda y: state["built"].append(y) or state["result"])
    _receipt(tmp_path)
    return state


def test_sabr_builds_once_per_input_change(sabr_inputs, tmp_path):
    run, expiry = _run(tmp_path), datetime.now(TZ) + timedelta(minutes=5)
    first = lane_sabr.execute(run, YEAR, {}, expiry)
    assert (first["state"], sabr_inputs["built"]) == ("verified", [YEAR])
    assert lane_sabr.execute(run, YEAR, first, expiry) == first
    assert sabr_inputs["built"] == [YEAR]
    sabr_inputs["basis"] = "b2"
    assert lane_sabr.execute(run, YEAR, first, expiry)["basis"] == "b2"
    assert sabr_inputs["built"] == [YEAR, YEAR]


@pytest.mark.parametrize(("change", "reason"), [
    ({"livelog": [1]}, "derived_sabr_livelog_coverage"),
    ({"games": [(1, date(YEAR, 4, 4)), (2, date(YEAR, 4, 5))]}, "derived_sabr_season_totals_pending"),
    ({"behind": {"pitching_current": 1}}, "derived_sabr_season_totals_incomplete"),
])
def test_sabr_waits_instead_of_writing_partial_values(sabr_inputs, tmp_path, change, reason):
    sabr_inputs.update(change)
    got = lane_sabr.execute(_run(tmp_path), YEAR, {}, datetime.now(TZ) + timedelta(minutes=5))
    assert (got["state"], got["reason"], sabr_inputs["built"]) == ("pending", reason, [])


def _totals(**changes):
    """一場一軍比賽：兩隊各一名打者（另一名只上場守備）、各一名投手；當季投打表與它一致，再套用改動。"""
    with db.conn() as c:
        season_data._insert(c, "games", year=YEAR, kind_code="A", game_season_code="1", game_sno=1, game_date=date(YEAR, 4, 4),
                            home_team_code="H", away_team_code="V", home_score=1, away_score=2)
        _official(c, YEAR, "A", 1, date(YEAR, 4, 4))
        for sno, side in ((1, "1"), (1, "2")):
            for name, pa in ((f"B{side}", 4), (f"F{side}", 0)):
                season_data._insert(c, "batting_gamelog", year=YEAR, kind_code="A", game_sno=sno, hitter_acnt=name,
                                    visiting_home_type=side, plate_appearances=pa)
            season_data._insert(c, "pitching_gamelog", year=YEAR, kind_code="A", game_sno=sno, pitcher_acnt=f"P{side}",
                                visiting_home_type=side, plate_appearances=30)
        totals = {("batting_current", "B1"): 4, ("batting_current", "B2"): 4,
                  ("pitching_current", "P1"): 30, ("pitching_current", "P2"): 30, **changes.get("rows", {})}
        for (table, player), pa in totals.items():
            if pa is not None:
                season_data._insert(c, table, year=changes.get("year", YEAR), player_id=player, pa=pa)


@pytest.mark.parametrize(("changes", "behind"), [
    ({}, {}),
    ({"rows": {("batting_current", "B1"): 5}}, {}),                                   # 當天早上又多一場也可以
    ({"rows": {("pitching_current", "P2"): None}}, {"pitching_current": 1}),          # 少一隊的投手
    ({"rows": {("batting_current", "B2"): 3}}, {"batting_current": 1}),               # 那一隊停在前一天的累計
    ({"rows": {("batting_current", name): None for name in ("B1", "B2")}}, {"batting_current": 2}),
    ({"year": YEAR - 1}, {"batting_current": 2, "pitching_current": 2}),              # 只有去年的列
], ids=["complete", "ahead", "missing-player", "stale-player", "empty-table", "last-year"])
def test_season_totals_must_cover_every_player_who_has_played(isolated_db, monkeypatch, changes, behind):  # noqa: F811
    pool = install(monkeypatch, isolated_db, Clock(datetime(YEAR, 4, 5, 11, tzinfo=TZ)))
    try:
        _totals(**changes)
        games, _, found, _ = lane_sabr._inputs(YEAR)
        assert (games, found) == ([(1, date(YEAR, 4, 4))], behind)
    finally:
        pool.close()


def test_sabr_builder_errors_stay_pending_and_retry(sabr_inputs, tmp_path):
    sabr_inputs["result"] = {"errors": [{"builder": "re24", "error": "x"}], "completed_games": 2}
    run, expiry = _run(tmp_path), datetime.now(TZ) + timedelta(minutes=5)
    first = lane_sabr.execute(run, YEAR, {}, expiry)
    assert (first["state"], first["reason"]) == ("pending", "derived_sabr_builder_failed")
    sabr_inputs["result"] = {"errors": [], "completed_games": 2}
    assert lane_sabr.execute(run, YEAR, first, expiry)["state"] == "verified"


def test_sabr_is_silent_before_the_first_game(sabr_inputs, tmp_path):
    sabr_inputs.update(games=[], livelog=[])
    assert lane_sabr.execute(_run(tmp_path), YEAR, {}, datetime.now(TZ) + timedelta(minutes=5)) == {}
    assert sabr_inputs["built"] == []


# ─────────────────────────────── 二軍總冠軍賽球員列：合成 stats 回應

HOME, AWAY = "ACN022", "AEO022"


def _hitter(team, n, *, hits=0, runs=0):
    return {"HitterAcnt": f"T{team}H{n:02d}", "HitterName": f"測試{team}{n}", "Lineup": n, "PlateAppearances": 4,
            "HitCnt": 4, "HittingCnt": hits, "OneBaseHitCnt": hits, "TwoBaseHitCnt": 0, "ThreeBaseHitCnt": 0,
            "HomeRunCnt": 0, "RunBattedINCnt": runs, "ScoreCnt": runs, "DoublePlayBatCnt": 0, "SacrificeHitCnt": 0,
            "SacrificeFlyCnt": 0, "BasesONBallsCnt": 0, "IntentionalBasesONBallsCnt": 0, "HitBYPitchCnt": 0,
            "StrikeOutCnt": 1, "StealBaseOKCnt": 0, "StealBaseFailCnt": 0}


def _pitcher(team, n):
    return {"PitcherAcnt": f"T{team}P{n:02d}", "PitcherName": f"測投{team}{n}", "RoleType": "先發", "InningPitchedCnt": 9,
            "InningPitchedDiv3Cnt": 0, "PlateAppearances": 36, "PitchCnt": 120, "StrikeCnt": 80, "HittingCnt": 5,
            "HomeRunCnt": 0, "BasesONBallsCnt": 0, "IntentionalBasesONBallsCnt": 0, "HitBYPitchCnt": 0, "StrikeOutCnt": 9,
            "WildPitchCnt": 0, "BalkCnt": 0, "RunCnt": 1, "EarnedRunCnt": 1, "ReliefPointCnt": 0}


def _payload(sno, day, away, home):
    def side(team, score):
        return {"Team": {"Code": team, "Name": team}, "Score": score, "HittingCnt": score + 1,
                "Hitters": [_hitter(team, 1, hits=score, runs=score), _hitter(team, 2, hits=1)],
                "Pitchers": [_pitcher(team, 1)]}

    return {"GameId": f"{YEAR}-F-{sno}", "KindCode": "F", "GameSno": sno, "GameStatus": "FINISHED",
            "PreExeDate": f"{day}T18:05:00", "Visiting": side(AWAY, away), "Home": side(HOME, home)}


SERIES = [(1, date(YEAR, 10, 1), 1, 4), (2, date(YEAR, 10, 2), 2, 3), (3, date(YEAR, 10, 3), 0, 5)]
AFTER = datetime(YEAR, 10, 4, 11, 10, tzinfo=TZ)


@pytest.fixture
def stats(monkeypatch):
    source = {f"{YEAR}-F-{sno}": _payload(sno, day, a, h) for sno, day, a, h in SERIES}
    calls = []

    class Source:
        def __init__(self, _client):
            pass

        def fetch_game(self, game_id):
            calls.append(game_id)
            if source.get(game_id) is None:
                raise ValueError("stats single-game schema drift: Game 無識別欄位")
            if isinstance(source[game_id], Exception):
                raise source[game_id]
            return source[game_id]

    monkeypatch.setattr(farm, "StatsLiveSource", Source)
    return SimpleNamespace(source=source, calls=calls)


@pytest.mark.parametrize("damage", [
    lambda p: p["Home"].update(HittingCnt=99),
    lambda p: p.update(GameStatus="START"),
    lambda p: p["Visiting"].update(Score=7),
    lambda p: p["Home"].update(Hitters=[]),
    lambda p: p["Home"]["Hitters"].append(dict(p["Home"]["Hitters"][1], HittingCnt=0)),
    lambda p: p["Visiting"]["Pitchers"][0].pop("StrikeOutCnt"),
])
def test_unverified_box_is_never_projected(damage):
    payload = _payload(3, "2027-10-03", 0, 5)
    target = {"game_date": date(YEAR, 10, 3), "away_team_code": AWAY, "home_team_code": HOME, "away_score": 0, "home_score": 5}
    assert set(farm.project((YEAR, "F", 3), payload, target)) == {"batting_gamelog", "pitching_gamelog"}
    damage(payload)
    with pytest.raises(ValueError, match="^(stats_canonical|farm_final)_"):
        farm.project((YEAR, "F", 3), payload, target)


# ─────────────────────────────── 隔離 PostgreSQL

def _insert(c, table, **row):
    c.execute(f"INSERT INTO cpbl.{table} ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))


def _game(c, year, kind, sno, day, away, home, *, away_team=AWAY, home_team=HOME):
    _insert(c, "games", year=year, kind_code=kind, game_season_code="1", game_sno=sno, game_date=day,
            home_team_code=home_team, home_team_name="主隊", away_team_code=away_team, away_team_name="客隊",
            home_score=home, away_score=away)
    _insert(c, "game_schedule_status_revisions", year=year, kind_code=kind, game_season_code="1", game_sno=sno,
            raw_present_status=1, raw_game_result="0", raw_game_date=day, raw_pre_exe_date=day,
            payload_hash=f"{kind}{sno}", raw_payload="{}")


def _farm_view():
    with db.conn() as c:
        seasons = farm_championships.collect(c.cursor(), as_of=AFTER.date())["seasons"]
    return next(s for s in seasons if s["year"] == YEAR)


def _counts(table):
    with db.conn() as c:
        return c.execute(f"SELECT count(*), max(year) FROM cpbl.{table}").fetchone()


def _expiry():
    return datetime.now(TZ) + timedelta(minutes=5)


@pytest.mark.usefixtures("isolated_db")
def test_pg_day_after_the_deciding_game_fills_all_three_games(stats, tmp_path):
    with db.conn() as c:
        for sno, day, away, home in SERIES:
            _game(c, YEAR, "F", sno, day, away, home)
    assert _farm_view()["members"]["status"] == "pending"
    results = farm.execute(_run(tmp_path, AFTER), YEAR, {}, _expiry())
    assert {name: item["state"] for name, item in results.items()} == dict.fromkeys(("F-1", "F-2", "F-3"), "verified")
    # 冠軍＝主隊；客隊球員不得列入
    assert _farm_view()["members"] == {"status": "listed", "player_ids": [f"T{HOME}H01", f"T{HOME}H02", f"T{HOME}P01"]}
    assert farm.execute(_run(tmp_path, AFTER), YEAR, results, _expiry()) == {}
    assert len(stats.calls) == 3      # 到齊即停


@pytest.mark.usefixtures("isolated_db")
@pytest.mark.parametrize("answer", [None, httpx.ConnectError("x"), "unbalanced"])
def test_pg_one_missing_game_keeps_the_year_pending_until_next_day(stats, tmp_path, answer):
    good = stats.source[f"{YEAR}-F-2"]
    if answer == "unbalanced":
        answer = json.loads(json.dumps(good))
        answer["Home"]["HittingCnt"] = 40
    stats.source[f"{YEAR}-F-2"] = answer
    with db.conn() as c:
        for sno, day, away, home in SERIES:
            _game(c, YEAR, "F", sno, day, away, home)
    ledger = farm.execute(_run(tmp_path, AFTER), YEAR, {}, _expiry())
    assert [ledger[f"F-{n}"]["state"] for n in (1, 2, 3)] == ["verified", "pending", "verified"]
    assert _farm_view()["members"]["status"] == "pending"
    again = farm.execute(_run(tmp_path, AFTER), YEAR, ledger, _expiry())
    assert again["F-2"]["state"] == "pending" and len(stats.calls) == 3    # 同一天不再請求
    stats.source[f"{YEAR}-F-2"] = good
    ledger.update(farm.execute(_run(tmp_path, AFTER + timedelta(days=1)), YEAR, ledger, _expiry()))
    assert ledger["F-2"]["state"] == "verified" and _farm_view()["members"]["status"] == "listed"


@pytest.mark.usefixtures("isolated_db")
def test_pg_selection_window_and_request_cap(stats, tmp_path):
    with db.conn() as c:
        for sno in range(1, 11):
            _game(c, YEAR, "F", sno, date(YEAR, 10, 1), 1, 2)
        _game(c, YEAR, "F", 11, date(YEAR, 9, 1), 1, 2)          # 超過 21 天
        _game(c, YEAR, "F", 12, date(YEAR, 10, 5), 1, 2)         # 還沒打
        _game(c, YEAR, "D", 1, date(YEAR, 10, 1), 1, 2)
    farm.execute(_run(tmp_path, AFTER), YEAR, {}, _expiry())
    assert stats.calls == [f"{YEAR}-F-{n}" for n in range(1, 8)]


@pytest.mark.usefixtures("isolated_db")
def test_pg_conflicting_existing_row_is_left_alone(stats, tmp_path):
    with db.conn() as c:
        _game(c, YEAR, "F", 1, date(YEAR, 10, 1), 1, 4)
        _insert(c, "batting_gamelog", year=YEAR, kind_code="F", game_sno=1, hitter_acnt=f"T{HOME}H01",
                visiting_home_type="2", hits=9)
    got = farm.execute(_run(tmp_path, AFTER), YEAR, {}, _expiry())
    assert got["F-1"]["reason"] == "farm_final_existing_rows_differ"
    assert _counts("batting_gamelog")[0] == 1 and _counts("pitching_gamelog")[0] == 0


@pytest.mark.usefixtures("isolated_db")
def test_pg_sabr_writes_only_the_current_year(tmp_path):
    # 完賽判定用資料庫當天日期，所以這裡用今年已過去的日子。
    year = datetime.now(TZ).year
    day = datetime.now(TZ).date() - timedelta(days=2)
    with db.conn() as c:
        _game(c, year, "A", 1, day, 0, 1, away_team="AAA011", home_team="ACN011")
        for n, half in enumerate(("1", "1", "1", "2", "2", "2"), 1):
            _insert(c, "game_livelog", year=year, kind_code="A", game_sno=1, main_event_no=f"{n:07d}", inning_seq=1,
                    visiting_home_type=half, batting_order=n, out_cnt=(n - 1) % 3, hitter_acnt=f"H{n}", hitter_name=f"打{n}",
                    pitcher_acnt=f"P{half}", catcher_acnt=f"C{half}", pitch_cnt=n, content="三振", action_name="三振",
                    batting_action_name="三振", visiting_score=0, home_score=int(half == "2"))
        _insert(c, "batting_current", year=year, player_id="H1", team_code="AAA011", h=1, bb=0, sb=1, cs=0)
        _insert(c, "pitching_current", year=year, player_id="P1", team_code="ACN011", pa=30, h=5, hr=0, bb=1, so=3)
        for metric, value in (("run_sb", 0.2), ("run_cs", -0.4)):
            _insert(c, "sabr_run_values", span="2018-2025", kind_code="A", metric=metric, value=value)
        for bases in ("___", "1__", "_2_", "__3", "12_", "1_3", "_23", "123"):
            for outs in range(3):
                _insert(c, "run_expectancy", span="2018-2025", kind_code="A", bases=bases, outs=outs, re=0.5, samples=1)
        _insert(c, "team_der", year=year - 1, team_id="AAA", bf=1, h=1, hr=0, bb=0, hbp=0, so=0, der=0.5)
        _insert(c, "batter_wsb", year=year - 1, player_id="H1", sb=1, cs=0, opp=1, wsb=0.5)
    run = _run(tmp_path, datetime.now(TZ))
    assert lane_sabr.execute(run, year, {}, _expiry())["reason"] == "derived_sabr_season_totals_pending"
    _receipt(tmp_path, year=year, as_of=(day + timedelta(days=1)).isoformat())
    state = lane_sabr.execute(run, year, {}, _expiry())
    assert state["state"] == "verified", run.detail
    for table in ("team_der", "batter_wsb"):
        assert _counts(table) == (2, year)
    for table in ("fielding_innings", "batter_traits", "pitcher_traits", "batter_re24", "pitcher_re24"):
        assert _counts(table)[0] > 0, table
    assert lane_sabr.execute(run, year, state, _expiry()) is state
    with db.conn() as c:
        c.execute("UPDATE cpbl.pitching_current SET h=6")
    assert lane_sabr.execute(run, year, state, _expiry())["basis"] != state["basis"]
