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
    assert lane_sabr.totals_published(tmp_path, YEAR, date(YEAR, 4, 4)) == (date(YEAR, 4, 5) if ready else None)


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
    ({"livelog": [1]}, "derived_sabr_game_coverage"),
    ({"games": [(1, date(YEAR, 4, 4)), (2, date(YEAR, 4, 5))]}, "derived_sabr_season_totals_pending"),
    ({"behind": {"pitching_current": {"P1": {"missing": {"pa": 1}, "why": ["games"]}}}}, "derived_sabr_season_totals_incomplete"),
    ({"behind": {"batting_current": {"B1": {"missing": {"h": 1}, "why": []}}}}, "derived_sabr_season_totals_incomplete"),
])
def test_sabr_waits_instead_of_writing_partial_values(sabr_inputs, tmp_path, change, reason):
    sabr_inputs.update(change)
    got = lane_sabr.execute(_run(tmp_path), YEAR, {}, datetime.now(TZ) + timedelta(minutes=5))
    assert (got["state"], got["reason"], sabr_inputs["built"]) == ("pending", reason, [])


# 兩場比賽，每位球員兩場都出賽。B1、B2 是先發打者；R1 只代跑（零打席）；F1 只上場守備（全零）；P1、P2 是投手。
LINES = {"B1": {"plate_appearances": 5, "hits": 4, "doubles": 1, "triples": 1, "home_runs": 1, "bb": 1, "ibb": 1, "hbp": 1, "sb": 1, "cs": 1},
         "B2": {"plate_appearances": 5, "hits": 4, "doubles": 1, "triples": 1, "home_runs": 1, "bb": 1, "ibb": 1, "hbp": 1, "sb": 1, "cs": 1},
         "R1": {"sb": 1, "cs": 1}, "F1": {}}
STAFF = {name: {"plate_appearances": 30, "hits": 5, "home_runs": 1, "bb": 2, "hbp": 1, "so": 6} for name in ("P1", "P2")}
EVERY = [("batting_current", player, column) for player in LINES for column, source in lane_sabr.USED["batting_current"].items()
         if LINES[player].get(source)] + [("pitching_current", player, column) for player in STAFF
                                          for column in lane_sabr.USED["pitching_current"]]


@pytest.fixture
def ledgered(isolated_db, monkeypatch, tmp_path):  # noqa: F811
    """真的逐場表與當季表；重建函式用替身，只記有沒有被呼叫。時鐘可以往後撥。"""
    clock = Clock(datetime(YEAR, 4, 6, 11, tzinfo=TZ))
    pool = install(monkeypatch, isolated_db, clock)
    built = []
    monkeypatch.setattr(lane_sabr.sabr, "build_current_season", lambda y: built.append(y) or {"errors": []})
    state = SimpleNamespace(clock=clock, root=tmp_path, built=built, memory={}, detail={}, games=0)

    def game(day, box=(LINES, STAFF)):
        state.games += 1
        sno = state.games
        with db.conn() as c:
            season_data._insert(c, "games", year=YEAR, kind_code="A", game_season_code="1", game_sno=sno, game_date=day,
                                home_team_code="AAA011", away_team_code="BBB011", home_score=1, away_score=2)
            _official(c, YEAR, "A", sno, day)
            season_data._insert(c, "game_livelog", year=YEAR, kind_code="A", game_sno=sno, main_event_no="1001", inning_seq=1,
                                visiting_home_type="1", hitter_acnt="B1", pitcher_acnt="P1", out_cnt=0, content="安打")
            for table, player, rows, used in (("batting_gamelog", "hitter_acnt", box[0], lane_sabr.USED["batting_current"]),
                                              ("pitching_gamelog", "pitcher_acnt", box[1], lane_sabr.USED["pitching_current"])):
                for name, line in rows.items():
                    season_data._insert(c, table, year=YEAR, kind_code="A", game_sno=sno, visiting_home_type="1",
                                        **{player: name}, **(dict.fromkeys(used.values(), 0) | line))

    def publish(day, name=None):
        """官方當季表：照目前的逐場合計寫滿，並留一份 ``day`` 的收據。"""
        with db.conn() as c:
            for table, (box, player) in lane_sabr.BOX.items():
                used = lane_sabr.USED[table]
                c.execute(f"DELETE FROM cpbl.{table} WHERE year = %s", (YEAR,))
                c.execute(f"INSERT INTO cpbl.{table} (year, player_id, team_code, g, {', '.join(used)}) SELECT year, {player}, 'AAA011', "
                          f"count(*), {', '.join(f'sum({value})' for value in used.values())} FROM cpbl.{box} "
                          f"WHERE year = %s AND kind_code = 'A' GROUP BY year, {player}", (YEAR,))
        receipt(day, name)

    def receipt(day, name=None):
        _receipt(tmp_path, as_of=day.isoformat(), name=name or day.isoformat())

    def run():
        lane = _run(tmp_path, clock.at)
        result = lane_sabr.execute(lane, YEAR, state.memory, datetime.now(TZ) + timedelta(minutes=5))
        state.memory, state.detail = json.loads(json.dumps(result)), lane.detail
        return result.get("reason", result.get("state"))

    state.game, state.publish, state.receipt, state.run = game, publish, receipt, run
    game(date(YEAR, 4, 4))
    game(date(YEAR, 4, 5))
    publish(date(YEAR, 4, 6))
    yield state
    pool.close()


BEHIND = "derived_sabr_season_totals_incomplete"


def _set(table, player, **changes):
    with db.conn() as c:
        assert c.execute(f"UPDATE cpbl.{table} SET {', '.join(f'{name} = %s' for name in changes)} WHERE (year, player_id) = (%s, %s)",
                         (*changes.values(), YEAR, player)).rowcount == 1


def _less(table, player, column):
    with db.conn() as c:
        value = c.execute(f"SELECT {column} FROM cpbl.{table} WHERE (year, player_id) = (%s, %s)", (YEAR, player)).fetchone()[0]
    _set(table, player, **{column: value - 1})


def test_complete_totals_are_built_once(ledgered):
    assert ledgered.run() == "verified" and ledgered.run() == "verified"
    assert ledgered.built == [YEAR] and "differences" not in ledgered.memory


@pytest.mark.parametrize("after_success", [False, True], ids=["first-run", "after-a-verified-run"])
@pytest.mark.parametrize(("table", "player", "column"), EVERY)
def test_every_used_column_must_reach_the_box_total(ledgered, table, player, column, after_success):
    """逐人逐欄：少一就不算；上一次成功的指紋也不能略過。"""
    if after_success:
        assert ledgered.run() == "verified"
    built = list(ledgered.built)
    _less(table, player, column)
    assert ledgered.run() == BEHIND and ledgered.detail["sabr_totals_behind"] == {table: 1}
    assert ledgered.built == built


@pytest.mark.parametrize(("table", "player", "column"), EVERY)
def test_a_blank_column_is_a_shortfall_not_a_zero(ledgered, table, player, column):
    _set(table, player, **{column: None})
    assert ledgered.run() == BEHIND and ledgered.built == []


@pytest.mark.parametrize(("table", "player"), [("batting_current", name) for name in ("B1", "B2", "R1")]
                         + [("pitching_current", name) for name in STAFF])
def test_every_player_who_counts_must_be_listed(ledgered, table, player):
    with db.conn() as c:
        c.execute(f"DELETE FROM cpbl.{table} WHERE (year, player_id) = (%s, %s)", (YEAR, player))
    assert ledgered.run() == BEHIND and ledgered.detail["sabr_totals_behind"] == {table: 1} and ledgered.built == []


def test_a_player_whose_whole_line_is_zero_does_not_have_to_be_listed(ledgered):
    with db.conn() as c:
        c.execute("DELETE FROM cpbl.batting_current WHERE player_id = 'F1'")
    assert ledgered.run() == "verified"


def test_last_years_totals_never_count(ledgered):
    with db.conn() as c:
        for table in lane_sabr.SOURCES:
            c.execute(f"UPDATE cpbl.{table} SET year = %s", (YEAR - 1,))
    assert ledgered.run() == BEHIND and ledgered.detail["sabr_totals_behind"] == {"batting_current": 3, "pitching_current": 2}


@pytest.mark.parametrize("code", [None, "", "ZZZ011"])
def test_a_pitcher_without_a_real_team_would_vanish_from_the_team_total(ledgered, code):
    _set("pitching_current", "P2", team_code=code)
    assert ledgered.run() == BEHIND
    ledgered.receipt(date(YEAR, 4, 7))
    assert ledgered.run() == BEHIND                          # 隊碼不對不是官方差額，不會因為時間過去就放行


def test_totals_ahead_of_the_box_are_fine(ledgered):
    for table, player, column in EVERY:
        with db.conn() as c:
            c.execute(f"UPDATE cpbl.{table} SET {column} = {column} + 2 WHERE player_id = %s", (player,))
    assert ledgered.run() == "verified"


@pytest.mark.parametrize("table", ["batting_gamelog", "pitching_gamelog", "game_livelog"])
def test_a_game_without_its_own_rows_cannot_be_checked(ledgered, table):
    with db.conn() as c:
        c.execute(f"DELETE FROM cpbl.{table} WHERE game_sno = 2")
    assert ledgered.run() == "derived_sabr_game_coverage" and ledgered.built == []


# 官方下修：比賽都算進去了，只有數字比逐場表少

def test_an_official_reduction_is_accepted_once_a_later_receipt_repeats_it(ledgered):
    _less("batting_current", "B1", "h")
    assert ledgered.run() == BEHIND
    assert ledgered.run() == BEHIND                          # 同一份收據看再多次都不算第二次
    ledgered.receipt(date(YEAR, 4, 6), "same-day-again")
    assert ledgered.run() == BEHIND
    ledgered.receipt(date(YEAR, 4, 7))
    assert ledgered.run() == "verified" and ledgered.detail["sabr_official_differences"] == {"batting_current": 1}
    assert ledgered.run() == "verified" and ledgered.built == [YEAR]


def test_an_accepted_reduction_does_not_hold_later_games(ledgered):
    _less("pitching_current", "P1", "pa")
    ledgered.run()
    ledgered.receipt(date(YEAR, 4, 7))
    assert ledgered.run() == "verified"
    ledgered.clock.at += timedelta(days=2)
    ledgered.game(date(YEAR, 4, 7))
    assert ledgered.run() == "derived_sabr_season_totals_pending"
    ledgered.publish(date(YEAR, 4, 8))
    _less("pitching_current", "P1", "pa")
    assert ledgered.run() == "verified" and ledgered.built == [YEAR, YEAR]


def test_a_different_shortfall_starts_waiting_again(ledgered):
    _less("batting_current", "B1", "sb")
    ledgered.run()
    ledgered.receipt(date(YEAR, 4, 7))
    _less("batting_current", "B1", "sb")
    assert ledgered.run() == BEHIND
    ledgered.receipt(date(YEAR, 4, 8))
    assert ledgered.run() == "verified"


@pytest.mark.parametrize("player", ["B1", "R1"])
def test_a_missing_game_is_never_an_official_reduction(ledgered, player):
    """出賽數少一場＝那一場還沒算進去；收據再多份也不能當成下修。"""
    for column in ("g", "sb"):
        _less("batting_current", player, column)
    for day in (6, 7, 8, 9):
        ledgered.receipt(date(YEAR, 4, day))
        assert ledgered.run() == BEHIND
    assert ledgered.built == []


def _hide(table, player):
    with db.conn() as c:
        assert c.execute(f"DELETE FROM cpbl.{table} WHERE (year, player_id) = (%s, %s)", (YEAR, player)).rowcount == 1


def _never_settles(ledgered):
    """同樣的內容在更晚的收據裡一再出現，也一直只是待補。"""
    for day in range(6, 12):
        ledgered.receipt(date(YEAR, 4, day))
        assert ledgered.run() == BEHIND
    assert ledgered.built == [] and "sabr_official_differences" not in ledgered.detail


@pytest.mark.parametrize(("table", "player"), [("batting_current", name) for name in ("B1", "B2", "R1")]
                         + [("pitching_current", name) for name in STAFF])
def test_a_missing_row_never_becomes_an_official_number(ledgered, table, player):
    """官方名單沒有這個人，就沒有「官方數字」可言；沒有打席、只有盜壘的人也一樣。"""
    _hide(table, player)
    _never_settles(ledgered)
    assert ledgered.detail["sabr_waiting"] == {"since": f"{YEAR}-04-06", table: {"unlisted": 1}}


@pytest.mark.parametrize(("table", "player", "column"), [
    (table, player, column) for table, players in (("batting_current", LINES), ("pitching_current", STAFF))
    for player in players for column in lane_sabr.USED[table]])
def test_a_blank_number_never_becomes_an_official_number(ledgered, table, player, column):
    """逐人逐欄設空，逐場合計是 0 的欄位與全零的守備替補也算：公式會把空值當 0，但官方沒有說它是 0。"""
    _set(table, player, **{column: None})
    _never_settles(ledgered)
    assert ledgered.detail["sabr_waiting"][table] == {"blank": 1}


@pytest.mark.parametrize("table", lane_sabr.SOURCES)
def test_a_blank_number_of_someone_without_box_rows_waits_too(ledgered, table):
    """公式讀整張當季表，不只讀有逐場成績的人。"""
    used = lane_sabr.USED[table]
    with db.conn() as c:
        season_data._insert(c, table, year=YEAR, player_id="X1", team_code="AAA011", g=1, **(dict.fromkeys(used, 0) | {"bb": None}))
    _never_settles(ledgered)


@pytest.mark.parametrize(("table", "player", "column"), EVERY)
def test_a_blank_box_number_proves_nothing(ledgered, table, player, column):
    """逐場表那一格是空的，合計就少算了；官方少了同樣的數字也看不出來。"""
    box, name = lane_sabr.BOX[table]
    with db.conn() as c:
        c.execute(f"UPDATE cpbl.{box} SET {lane_sabr.USED[table][column]} = NULL WHERE (year, game_sno, {name}) = (%s, 2, %s)", (YEAR, player))
    _less(table, player, column)
    _never_settles(ledgered)


@pytest.mark.parametrize("change", ["row", "blank"])
def test_a_repeated_reduction_does_not_carry_a_gap_along(ledgered, change):
    """同一個人已確認過官方下修；之後列不見或欄位變空，要重新等。"""
    _less("batting_current", "B1", "h")
    ledgered.run()
    ledgered.receipt(date(YEAR, 4, 7))
    assert ledgered.run() == "verified"
    _hide("batting_current", "B1") if change == "row" else _set("batting_current", "B1", h=None)
    for day in (8, 9, 10):
        ledgered.receipt(date(YEAR, 4, day))
        assert ledgered.run() == BEHIND
    assert ledgered.built == [YEAR]


@pytest.mark.parametrize(("table", "player", "column"), EVERY)
def test_every_explicit_lower_number_is_accepted_on_a_later_day(ledgered, table, player, column):
    """有列、有數字、出賽數完整：只有這種才是官方下修，每一欄都要能放行。"""
    _less(table, player, column)
    assert ledgered.run() == BEHIND
    ledgered.receipt(date(YEAR, 4, 7))
    assert ledgered.run() == "verified" and ledgered.detail["sabr_official_differences"] == {table: 1}


def test_waiting_shows_since_when_until_the_player_is_listed(ledgered):
    """代跑者一直沒列：每一輪都看得到從哪一天開始等；官方一列出來就補算。"""
    _hide("batting_current", "R1")
    for day in (6, 7, 8):
        ledgered.clock.at = datetime(YEAR, 4, day, 11, tzinfo=TZ)
        ledgered.receipt(date(YEAR, 4, day))
        assert ledgered.run() == BEHIND and ledgered.detail["sabr_waiting"]["since"] == f"{YEAR}-04-06"
    ledgered.publish(date(YEAR, 4, 9))
    assert ledgered.run() == "verified" and "since" not in ledgered.memory


def test_a_failed_run_keeps_the_differences_seen_so_far(ledgered, monkeypatch):
    _less("batting_current", "B1", "h")
    ledgered.run()
    seen = ledgered.memory["differences"]
    ledger = {"sabr": ledgered.memory}
    monkeypatch.setattr(lane_sabr, "execute", lambda *_: (_ for _ in ()).throw(ValueError("derived_scope_expired")))
    daily._sabr(_run(ledgered.root), {"year": YEAR, "expires_at": NOW}, ledger, lambda _: None)
    assert ledger["sabr"] == {"state": "pending", "reason": "derived_scope_expired", "differences": seen, "since": f"{YEAR}-04-06"}


@pytest.mark.parametrize(("table", "output"), [("batting_current", "batter_wsb"), ("pitching_current", "team_der")])
def test_the_checked_columns_are_exactly_the_ones_the_builders_read(ledgered, table, output):
    """逐欄改動當季表，看真的重建函式的輸出變不變；會變的欄位就是必須核對的欄位。"""
    from cpbl.models import sabr

    def result():
        with db.conn() as c:
            c.execute("INSERT INTO cpbl.sabr_run_values (span, kind_code, metric, value, samples) VALUES ('x', 'A', 'run_sb', 0.2, 1), "
                      "('x', 'A', 'run_cs', -0.4, 1) ON CONFLICT DO NOTHING")
        sabr.build_wsb("x", YEAR) if output == "batter_wsb" else sabr.build_team_der(YEAR)
        with db.conn() as c:
            return c.execute(f"SELECT to_jsonb(t) FROM cpbl.{output} t WHERE year = %s ORDER BY 1", (YEAR,)).fetchall()

    with db.conn() as c:
        columns = c.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'cpbl' AND table_name = %s "
                            "AND column_name NOT IN ('year', 'player_id')", (table,)).fetchall()
    base, read = result(), set()
    assert base
    for column, kind in columns:
        with db.conn() as c:
            before = c.execute(f"SELECT player_id, {column} FROM cpbl.{table} WHERE year = %s", (YEAR,)).fetchall()
            c.execute(f"UPDATE cpbl.{table} SET {column} = %s WHERE (year, player_id) = (%s, %s)",
                      ("CCC011" if kind == "text" else 9, YEAR, "B1" if table == "batting_current" else "P1"))
        if result() != base:
            read.add(column)
        with db.conn() as c:
            c.cursor().executemany(f"UPDATE cpbl.{table} SET {column} = %s WHERE year = {YEAR} AND player_id = %s",
                                   [(value, player) for player, value in before])
    assert result() == base
    checked = set(lane_sabr.USED[table])
    assert read == (checked - {"pa"} if table == "batting_current" else checked | {"team_code"})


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
        bat, pit = (dict.fromkeys(lane_sabr.USED[name], 0) for name in lane_sabr.SOURCES)
        boxed = {name: {value: 0 for value in used.values()} for name, used in lane_sabr.USED.items()}
        _insert(c, "batting_gamelog", year=year, kind_code="A", game_sno=1, hitter_acnt="H1", visiting_home_type="1",
                **boxed["batting_current"] | {"sb": 1})
        _insert(c, "pitching_gamelog", year=year, kind_code="A", game_sno=1, pitcher_acnt="P1", visiting_home_type="2",
                **boxed["pitching_current"] | {"so": 3})
        _insert(c, "batting_current", year=year, player_id="H1", team_code="AAA011", g=1, **bat | {"h": 1, "sb": 1})
        _insert(c, "pitching_current", year=year, player_id="P1", team_code="ACN011", g=1, **pit | {"pa": 30, "h": 5, "bb": 1, "so": 3})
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


@pytest.mark.parametrize(("table", "player", "column"), EVERY)
def test_a_box_correction_after_success_is_noticed(ledgered, table, player, column):
    """上次成功之後只有逐場表被更正：當季表、比分、逐打席都沒變，短少仍要看得到。"""
    assert ledgered.run() == "verified"
    box, acnt = lane_sabr.BOX[table]
    with db.conn() as c:
        source = lane_sabr.USED[table][column]
        c.execute(f"UPDATE cpbl.{box} SET {source} = {source} + 1 WHERE game_sno = 2 AND {acnt} = %s", (player,))
    assert ledgered.run() == BEHIND and ledgered.built == [YEAR]


def test_a_missing_quiet_game_is_not_an_official_reduction(ledgered):
    """官方少算的那一場他全是零：數字看不出少一場，但出賽數不足，差額就不能當成官方下修。"""
    ledgered.clock.at += timedelta(days=2)
    ledgered.game(date(YEAR, 4, 7), ({**LINES, "B2": {}}, STAFF))
    ledgered.publish(date(YEAR, 4, 8))
    _set("batting_current", "B2", g=2)
    _less("batting_current", "B2", "sb")
    for day in (8, 9, 10):
        ledgered.receipt(date(YEAR, 4, day))
        assert ledgered.run() == BEHIND
    _set("batting_current", "B2", g=3)
    assert ledgered.run() == BEHIND
    ledgered.receipt(date(YEAR, 4, 11))
    assert ledgered.run() == "verified"


def test_too_few_games_is_a_shortfall_even_when_the_numbers_add_up(ledgered):
    """官方上修了別場的數字，剛好補過少算的那一場。"""
    _set("batting_current", "B1", g=1)
    assert ledgered.run() == BEHIND and ledgered.built == []
