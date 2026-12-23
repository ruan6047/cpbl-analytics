"""#478 投打對戰的每日更新：走真正的每日流程、計算與寫入（隔離 PostgreSQL；``CPBL_ISOLATED_TEST_DSN`` 未設即略過）。

時間撥到 2027 季中。每個不寫條件都驗「舊值一列不變」與「修好後隔天自動補上」。
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest

from cpbl import db
from cpbl.ingest import matchup_correction as correction
from cpbl.ingest import matchup_store as store
from cpbl.ingest import vps_season_daily as daily
from cpbl.ingest import vps_season_matchups as lane
from cpbl.ingest import vps_season_splits
from tests.matchups_478 import dump, matchup, play, player, rows
from tests.season_clock_478 import TZ, Clock, install
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_vps_splits_correction_478 import _insert

YEAR = 2027
CAREER = store.CAREER


def _do(statement, *params):
    with db.conn() as c:
        c.execute(statement, params)


class Season:
    """2027 季中：基底有 1 對 11、2 對 11；9 號打者不顯示生涯。1 號場已打完，還沒算過。"""

    def __init__(self, clock):
        self.clock, self.ledger, self.detail = clock, {}, {}
        with db.conn() as c:
            matchup(c, store.BASE, 1, 11, {"一安": 3, "三振": 7}, kind_code="A", source="official")
            matchup(c, store.BASE, 2, 11, {"三振": 5}, kind_code="A", source="computed")
            c.execute(f"INSERT INTO {store.HIDDEN} VALUES (%s, -40)", (player(9),))
            correction._career_from_base(c)
            matchup(c, store.TABLE, 1, 11, {"一安": 1}, year=CAREER, kind_code="D")
            play(c, YEAR, "A", 1, date(YEAR, 6, 1), (1, 11, "一安"), (3, 11, "四壞"), (9, 11, "三振"), (1, 12, "三振"))
            self.anchor = store.base_fingerprint(c)
            c.execute(f"INSERT INTO {correction.RECEIPT} (snapshot_rows, snapshot_sha256, base_sha256) VALUES (1, 'x', %s)", (self.anchor,))

    def rebuild(self, year=YEAR):
        with db.conn() as c:
            return correction.rebuild_season(c, year)["kinds"]

    def run(self, day=1):
        self.clock.at += timedelta(days=day)
        run = SimpleNamespace(now=self.clock.at, detail={}, retain_lock=False)
        policy = {"year": YEAR, "daily": ["matchups"], "allow_stats": True, "models": {}, "matchup_base_sha256": self.anchor,
                  "expires_at": datetime(YEAR, 12, 31, tzinfo=TZ)}
        saved = [json.dumps(self.ledger)]
        code = daily.execute(run, policy, json.loads(saved[0]), lambda data: saved.append(json.dumps(data)))
        self.ledger, self.detail = json.loads(saved[-1]), run.detail
        return code, run.detail.get("matchup_results", {})

    def new_game(self, sno=2, kind="A", day=date(YEAR, 6, 2), turns=((2, 11, "一安"), (4, 12, "四壞"))):
        with db.conn() as c:
            play(c, YEAR, kind, sno, day, *turns)


@pytest.fixture
def season(isolated_db, monkeypatch):  # noqa: F811
    clock = Clock(datetime(YEAR, 6, 1, 11, 10, tzinfo=TZ))
    pool = install(monkeypatch, isolated_db, clock)
    monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: set())
    yield Season(clock)
    pool.close()


FIRST_YEAR = {(1, 11): (1, 1, 0), (3, 11): (1, 0, 0), (9, 11): (1, 0, 1), (1, 12): (1, 0, 1)}
FIRST_CAREER = {(1, 11): (11, 4, 7), (2, 11): (5, 0, 5), (3, 11): (1, 0, 0), (1, 12): (1, 0, 1)}


def test_the_season_is_added_to_the_base_and_hidden_hitters_only_get_season_rows(season):
    code, result = season.run()
    assert (code, result) == (0, {"A": {"state": "verified", "games": 1, "pairs": 4, "hidden_hitters": [player(9)], "not_final": []}})
    assert rows(YEAR) == FIRST_YEAR
    assert rows(CAREER) == FIRST_CAREER      # 基底沒有的配對（3 對 11、1 對 12）從 0 開始；9 號只有年度列
    assert rows(CAREER, "D") == {(1, 11): (1, 1, 0)}
    with db.conn() as c:
        assert c.execute(f"SELECT count(*) FROM {store.TABLE} WHERE coalesce(strike_pct, ball_pct, swing_pct, "
                         "first_pitch_swing_pct, whiff_pct, gb_pct, ld_pct, fb_pct) IS NOT NULL").fetchone() == (0,)
        names = c.execute(f"SELECT hitter_name, hitter_team_no, avg, ops FROM {store.TABLE} WHERE year = %s AND kind_code = 'A' "
                          "AND hitter_acnt = %s AND pitcher_acnt = %s", (CAREER, player(1), player(11))).fetchone()
    assert names == ("打者1", "HHH011", 0.364, 0.7272)      # 姓名與隊碼取最近一次交手，比率由合計重算


def test_running_again_writes_nothing(season):
    season.run()
    before = dump()
    assert season.run() == (0, {})
    assert dump() == before and season.detail["reason"] == "no_recent_eligible_games"


def test_an_official_correction_moves_a_plate_appearance_and_drops_pairs_that_never_met(season):
    season.run()
    for table in ("game_livelog", "batting_gamelog"):
        _do(f"UPDATE cpbl.{table} SET hitter_acnt = %s WHERE hitter_acnt = %s", player(5), player(3))
    assert season.run()[0] == 0
    assert (3, 11) not in rows(YEAR) and (3, 11) not in rows(CAREER)
    assert rows(YEAR)[5, 11] == rows(CAREER)[5, 11] == (1, 0, 0)
    # 基底裡有的配對，這一季的交手被更正掉之後回到基底值
    _do("UPDATE cpbl.game_livelog SET hitter_acnt = %s WHERE hitter_acnt = %s AND pitcher_acnt = %s", player(6), player(1), player(11))
    _do("UPDATE cpbl.batting_gamelog SET plate_appearances = 1, at_bats = 1, hits = 0, singles = 0, total_bases = 0 "
        "WHERE hitter_acnt = %s", player(1))
    with db.conn() as c:
        c.execute("INSERT INTO cpbl.batting_gamelog SELECT (jsonb_populate_record(b, jsonb_build_object('hitter_acnt', %s::text, "
                  "'hits', 1, 'singles', 1, 'total_bases', 1, 'so', 0))).* FROM cpbl.batting_gamelog b WHERE hitter_acnt = %s",
                  (player(6), player(1)))
    assert season.run()[0] == 0
    assert rows(CAREER)[1, 11] == (10, 3, 7) and rows(CAREER)[6, 11] == (1, 1, 0)


def _unknown_word():
    _do("UPDATE cpbl.game_livelog SET batting_action_name = '沒看過的詞' WHERE game_sno = 2 AND hitter_acnt = %s", player(4))
    return lambda: _do("UPDATE cpbl.game_livelog SET batting_action_name = '四壞' WHERE game_sno = 2 AND hitter_acnt = %s", player(4))


def _take_away(table):
    def broken():
        with db.conn() as c:
            c.execute(f"CREATE TABLE cpbl.kept_{table} AS SELECT * FROM cpbl.{table} WHERE game_sno = 2")
            c.execute(f"DELETE FROM cpbl.{table} WHERE game_sno = 2")

        def repaired():
            _do(f"INSERT INTO cpbl.{table} SELECT * FROM cpbl.kept_{table}")
            _do(f"DROP TABLE cpbl.kept_{table}")
        return repaired
    return broken


def _set(table, column, wrong, right, who):
    side = "hitter" if table == "batting_gamelog" else "pitcher"

    def broken():
        change = f"UPDATE cpbl.{table} SET {column} = %s WHERE game_sno = 2 AND {side}_acnt = %s"
        _do(change, wrong, player(who))
        return lambda: _do(change, right, player(who))
    return broken


def _nobody_pitching():
    _do("UPDATE cpbl.game_livelog SET pitcher_acnt = NULL WHERE game_sno = 2 AND pitcher_acnt = %s", player(12))
    return lambda: _do("UPDATE cpbl.game_livelog SET pitcher_acnt = %s WHERE game_sno = 2 AND pitcher_acnt IS NULL", player(12))


@pytest.mark.parametrize(("broken", "reason"), [
    pytest.param(_unknown_word, "matchups_outcome_unknown", id="沒看過的結果詞"),
    pytest.param(_take_away("game_livelog"), "matchups_source_missing", id="缺逐打席"),
    pytest.param(_take_away("batting_gamelog"), "matchups_source_missing", id="缺打者單場成績"),
    pytest.param(_take_away("pitching_gamelog"), "matchups_source_missing", id="缺投手單場成績"),
    pytest.param(_set("batting_gamelog", "hits", 0, 1, 2), "matchups_box_mismatch", id="打者單場成績不同"),
    pytest.param(_set("pitching_gamelog", "bb", 2, 1, 12), "matchups_box_mismatch", id="投手單場成績不同"),
    pytest.param(_set("batting_gamelog", "rbi", None, 0, 2), "matchups_box_mismatch", id="單場成績有空值"),
    pytest.param(_nobody_pitching, "matchups_box_mismatch", id="打席沒有投手"),
])
def test_an_incomplete_source_keeps_the_old_rows_until_it_is_repaired(season, broken, reason):
    season.run()
    before = dump()
    season.new_game()
    repair = broken()
    code, result = season.run()
    assert code == 69 and result["A"]["state"] == "pending" and result["A"]["games"][reason] == [2]
    assert dump() == before
    repair()
    code, result = season.run()
    assert (code, result["A"]["games"]) == (0, 2)
    assert rows(YEAR)[2, 11] == (1, 1, 0) and rows(CAREER)[2, 11] == (6, 1, 5) and rows(CAREER)[4, 12] == (1, 0, 0)


def test_fewer_completed_games_than_last_time_keeps_the_old_rows(season):
    season.new_game()
    season.run()
    before = dump()
    _do("UPDATE cpbl.games SET game_date = %s WHERE game_sno = 2", date(YEAR, 8, 1))    # 已算過的一場被改到未來
    code, result = season.run()
    assert (code, result["A"]["reason"]) == (69, "matchups_completed_games_decreased") and dump() == before
    assert result["A"]["games"] == {"matchups_completed_games_decreased": [2, 1]}
    _do("UPDATE cpbl.games SET game_date = %s WHERE game_sno = 2", date(YEAR, 6, 2))
    assert season.run() == (0, {}) and dump() == before


def test_one_kind_held_does_not_stop_the_others(season):
    season.new_game(1, "C", date(YEAR, 6, 1), ((1, 11, "一安"),))
    _do("UPDATE cpbl.batting_gamelog SET hits = 3 WHERE kind_code = 'A'")
    code, result = season.run()
    assert code == 69 and (result["A"]["state"], result["C"]["state"]) == ("pending", "verified")
    assert rows(YEAR) == {} and rows(CAREER, "C") == {(1, 11): (1, 1, 0)}


def test_a_confirmed_exception_stops_blocking(season, monkeypatch):
    season.run()
    season.new_game()
    _do("UPDATE cpbl.batting_gamelog SET hits = 0 WHERE game_sno = 2")
    assert season.run()[0] == 69
    monkeypatch.setattr(store, "exceptions", lambda: frozenset({(YEAR, "A", 2)}))
    assert season.run()[0] == 0 and rows(YEAR)[2, 11] == (1, 1, 0)


@pytest.mark.parametrize("change", [f"UPDATE {store.BASE} SET hits = hits + 1 WHERE hitter_acnt = '0000000002'",
                                    f"DELETE FROM {store.HIDDEN}", f"DELETE FROM {store.BASE}"], ids=("基底改了", "名單改了", "沒有基底"))
def test_a_base_that_is_not_the_approved_one_is_not_used(season, change):
    before = dump()
    _do(change)
    code, result = season.run()
    assert code == 69 and result["A"]["reason"] in ("matchups_career_base_changed", "matchups_career_base_absent")
    assert dump() == before


def test_a_failure_while_writing_rolls_everything_back(season, monkeypatch):
    season.run()
    before = dump()
    season.new_game()
    write = store.write_rows

    def fails_on_career(c, year, *args):
        write(c, year, *args)
        if year == CAREER:
            raise ValueError("寫到一半")

    monkeypatch.setattr(store, "write_rows", fails_on_career)
    assert season.run()[0] == 69 and dump() == before
    monkeypatch.setattr(store, "write_rows", write)
    assert season.run()[0] == 0 and rows(CAREER)[2, 11] == (6, 1, 5)


def test_the_deciding_postseason_game_is_counted_after_the_league_closes(season, monkeypatch):
    season.run()
    monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: {"major", "farm"})
    season.new_game(7, "C", date(YEAR, 6, 2), ((1, 11, "三振"),))
    code, result = season.run()
    assert (code, set(result)) == (0, {"C"}) and rows(CAREER, "C") == {(1, 11): (1, 0, 1)}


def test_a_second_season_adds_up_from_the_same_base(season):
    season.run()
    with db.conn() as c:
        play(c, YEAR + 1, "A", 1, date(YEAR, 6, 3), (1, 11, "三振"))
    season.clock.at += timedelta(days=5)
    with db.conn() as c:
        store.refresh_season(c, YEAR + 1, "A")
    assert rows(CAREER)[1, 11] == (12, 4, 8) and rows(YEAR) == FIRST_YEAR


def test_reset_daily_returns_to_the_base(season):
    before = rows(CAREER)
    season.run()
    with db.conn() as c:
        assert correction.reset_daily(c)["season_rows_removed"] == 4
    assert rows(YEAR) == {} and rows(CAREER) == before and rows(CAREER, "D") == {(1, 11): (1, 1, 0)}
    assert season.run()[0] == 0 and rows(CAREER) == FIRST_CAREER      # 之後恢復每日更新，結果相同


def test_reset_daily_keeps_the_count_so_missing_games_are_still_noticed(season):
    season.new_game()
    season.run()
    with db.conn() as c:
        correction.reset_daily(c)
    before = dump()
    _hide("A", 2)
    assert season.run()[1]["A"]["reason"] == "matchups_completed_games_decreased" and dump() == before


@pytest.mark.parametrize("change", [f"DELETE FROM {store.BASE} WHERE hitter_acnt = '0000000002'", f"UPDATE {store.BASE} SET hits = hits + 1",
                                    f"DELETE FROM {store.HIDDEN}"], ids=("少一組", "值被改過", "名單少了"))
def test_a_damaged_base_is_not_used_by_hand_either(season, change):
    """X-F5：基底和補正當下不同，重設與手動重算都不做。"""
    season.run()
    _do(change)
    before = dump()
    for action in (correction.reset_daily, lambda c: correction.rebuild_season(c, YEAR)):
        with db.conn() as c, pytest.raises(correction.Refused, match="career_base_changed"):
            action(c)
    assert dump() == before


def test_a_manual_rebuild_uses_the_same_rules(season):
    assert season.rebuild()["A"]["games"] == 1
    assert rows(CAREER) == FIRST_CAREER
    season.new_game()
    season.clock.at += timedelta(days=2)
    _do("DELETE FROM cpbl.pitching_gamelog WHERE game_sno = 2")
    with pytest.raises(correction.Refused, match="matchups_source_missing"):
        season.rebuild()
    assert rows(CAREER) == FIRST_CAREER


@pytest.mark.parametrize(("year", "reason"), [(2026, "season_is_in_the_career_base"), (YEAR + 1, "season_has_not_started"),
                                              (9998, "season_has_not_started"), (CAREER, "season_has_not_started")])
def test_a_manual_rebuild_only_takes_seasons_from_2027_to_this_year(season, year, reason):
    season.run()
    before = dump()
    with pytest.raises(correction.Refused, match=reason):
        season.rebuild(year)
    with db.conn() as c, pytest.raises(ValueError, match="matchups_season_out_of_range"):
        store.refresh_season(c, CAREER, "A")
    assert dump() == before


def test_a_manual_rebuild_before_the_first_game_is_refused(season):
    _do("UPDATE cpbl.games SET game_date = %s", date(YEAR, 9, 1))
    with pytest.raises(correction.Refused, match="no_completed_games"):
        season.rebuild()
    assert rows(YEAR) == {} and dump(store.SEASON_GAMES) == []


def _hide(kind, *games):
    """場次從已完賽清單消失：被改到未來，逐打席與單場成績都還在。"""
    _do("UPDATE cpbl.games SET game_date = %s WHERE kind_code = %s AND game_sno = ANY(%s)", date(YEAR, 12, 1), kind, list(games))


@pytest.mark.parametrize("gone", [("A", 2), ("C", 1, 2), ("E", 2)], ids=("A 少一場", "C 全部消失", "E 少一部分"))
def test_a_manual_rebuild_with_fewer_games_than_last_time_is_refused(season, gone):
    """X-F1：手動重算和每日更新比同一份場數；少一場、整個賽別消失都不寫。"""
    season.new_game()
    for kind in "CE":
        season.new_game(1, kind)
        season.new_game(2, kind)
    season.run()
    before = dump()
    _hide(*gone)
    with pytest.raises(correction.Refused, match="matchups_completed_games_decreased"):
        season.rebuild()
    assert dump() == before


def test_rows_without_a_recorded_game_count_are_not_replaced(season):
    """有年度列卻沒有場數紀錄：沒有可以比的基準，每日與手動都不寫。"""
    season.run()
    _do(f"DELETE FROM {store.SEASON_GAMES}")
    before = dump()
    season.new_game()
    code, result = season.run()
    assert (code, result["A"]["reason"]) == (69, "matchups_games_baseline_absent")
    with pytest.raises(correction.Refused, match="matchups_games_baseline_absent"):
        season.rebuild()
    assert dump() == before


def test_a_withdrawn_game_is_accepted_only_after_the_count_is_lowered_by_hand(season):
    """官方真的撤銷一場完賽：手冊的作法是核准後把場數改成現值，下一輪就照新的場次寫。"""
    season.new_game()
    season.run()
    _hide("A", 2)
    assert season.run()[0] == 69
    _do(f"UPDATE {store.SEASON_GAMES} SET games = 1 WHERE (year, kind_code, games) = (%s, 'A', 2)", YEAR)
    assert season.run()[0] == 0 and rows(YEAR) == FIRST_YEAR
    _hide("A", 1)                                       # 連唯一的一場也撤銷：場數是 0，不是沒有紀錄
    _do(f"UPDATE {store.SEASON_GAMES} SET games = 0 WHERE year = %s", YEAR)
    assert season.run()[0] == 0 and rows(YEAR) == {} and rows(CAREER)[1, 11] == (10, 3, 7)


def test_the_count_is_saved_even_when_no_row_changes(season):
    season.new_game()
    season.run()
    before = dump()
    _do(f"UPDATE {store.SEASON_GAMES} SET games = 1 WHERE year = %s", YEAR)
    code, result = season.run()
    assert code == 0 and dump() == before
    assert result["A"]["state"] == "verified"       # 有寫入，要經過提交前的檢查並列進結果
    with db.conn() as c:
        assert c.execute(f"SELECT kind_code, games FROM {store.SEASON_GAMES}").fetchall() == [("A", 2)]


def _count_is_kept(season, before):
    """上一輪寫完就中斷；之後少了一場，下一輪必須擋下。"""
    assert rows(YEAR)[2, 11] == (1, 1, 0) and dump() != before
    kept = dump()
    _hide("A", 2)
    code, result = season.run()
    assert (code, result["A"]["reason"]) == (69, "matchups_completed_games_decreased") and dump() == kept


def test_the_count_survives_a_crash_in_the_next_kind(season, monkeypatch):
    """X-F3：A 已提交，C 丟出資料庫錯誤，進度檔沒存。"""
    season.run()
    before = dump()
    season.new_game()
    refresh = store.refresh_season

    def breaks_on_c(c, year, kind, **more):
        if kind == "C":
            raise psycopg.OperationalError("斷線")
        return refresh(c, year, kind, **more)

    monkeypatch.setattr(store, "refresh_season", breaks_on_c)
    with pytest.raises(psycopg.OperationalError):
        season.run()
    monkeypatch.setattr(store, "refresh_season", refresh)
    _count_is_kept(season, before)


def test_the_count_survives_an_unsaved_ledger(season):
    season.run()
    before, ledger = dump(), season.ledger
    season.new_game()
    season.run()
    season.ledger = ledger      # 進度檔沒寫成功，下一輪讀到的還是舊的
    _count_is_kept(season, before)


def test_the_count_survives_a_lost_commit_reply(season, monkeypatch):
    """提交成功、回應遺失：這一輪停下並留著鎖；資料與場數都已經寫進去。"""
    season.run()
    before = dump()
    season.new_game()
    finish = lane._finish

    def reply_lost(run, c):
        finish(run, c)
        run.retain_lock = True
        raise ValueError("回應遺失")

    monkeypatch.setattr(lane, "_finish", reply_lost)
    with pytest.raises(ValueError, match="回應遺失"):
        season.run()
    monkeypatch.setattr(lane, "_finish", finish)
    _count_is_kept(season, before)


def test_a_day_without_games_keeps_the_count(season):
    season.new_game()
    season.run()
    assert season.run(day=30) == (0, {}) and season.detail["reason"] == "no_recent_eligible_games"      # 沒有比賽的日子不存進度檔
    before = dump()
    _hide("A", 2)
    assert season.run()[0] == 69 and dump() == before


def test_a_database_error_stops_the_round_like_the_splits_group(season, monkeypatch):
    """C-F9：資料庫錯誤一路往外丟，同一輪後面的當季 SABR 也不跑；分項組遇到同樣的錯誤行為相同。"""
    ran = []

    def disconnected(*_, **__):
        raise psycopg.OperationalError("斷線")

    monkeypatch.setattr(daily, "_sabr", lambda *_: ran.append("sabr") or 0)
    run = SimpleNamespace(now=season.clock.at, detail={}, retain_lock=False)
    policy = {"year": YEAR, "allow_stats": True, "models": {}, "matchup_base_sha256": season.anchor, "career_base_sha256": "0" * 64,
              "expires_at": datetime(YEAR, 12, 31, tzinfo=TZ)}
    monkeypatch.setattr(store, "refresh_season", disconnected)
    monkeypatch.setattr(vps_season_splits, "_rebuild", disconnected)
    for group in ("matchups", "splits"):
        with pytest.raises(psycopg.OperationalError):
            daily.execute(run, {**policy, "daily": [group, "sabr"]}, {}, lambda _: None)
    assert ran == []


def _official(sno, result, day, seen):
    """官方賽程多觀測到一列。``result``：'2' 保留、空字串 尚未開打、'0' 完賽。"""
    with db.conn() as c:
        _insert(c, "game_schedule_status_revisions", year=YEAR, kind_code="A", game_season_code="1", game_sno=sno, raw_present_status=1,
                raw_game_result=result, raw_game_date=day, raw_pre_exe_date=day, payload_hash=f"{sno}{result}{seen}", raw_payload="{}",
                fetched_at=datetime(YEAR, 6, seen, tzinfo=TZ), last_seen_at=datetime(YEAR, 6, seen, tzinfo=TZ))


def test_a_suspended_game_waits_until_it_is_finished_and_counts_once(season):
    """X-F4：保留賽停在有比分的中止狀態，三份來源也相符，仍不計入；續完後整場只算一次。"""
    season.run()
    before = dump()
    with db.conn() as c:
        play(c, YEAR, "A", 2, date(YEAR, 6, 2), (2, 11, "一安"), final=False)
    _official(2, "2", date(YEAR, 6, 2), 2)
    code, result = season.run()
    assert code == 0 and result["A"] == {"state": "unchanged", "games": 1, "not_final": [2]} and dump() == before
    # 排定續賽日，當天還沒打完：比分仍是中止時的
    _do("UPDATE cpbl.games SET game_date = %s WHERE game_sno = 2", date(YEAR, 6, 5))
    _official(2, "", date(YEAR, 6, 5), 4)
    season.clock.at = datetime(YEAR, 6, 5, 11, 10, tzinfo=TZ)
    assert season.run(day=0)[1]["A"]["not_final"] == [2] and dump() == before
    # 續完：整場的逐打席與單場成績都到齊
    with db.conn() as c:
        for table in ("games", "game_livelog", "batting_gamelog", "pitching_gamelog"):
            c.execute(f"DELETE FROM cpbl.{table} WHERE game_sno = 2")
        play(c, YEAR, "A", 2, date(YEAR, 6, 5), (2, 11, "一安"), (4, 11, "三振"), (2, 11, "三振"), final=False)
    _official(2, "0", date(YEAR, 6, 5), 6)
    code, result = season.run()
    assert (code, result["A"]["games"], result["A"]["not_final"]) == (0, 2, [])
    assert rows(YEAR)[2, 11] == (2, 1, 1) and rows(CAREER)[2, 11] == (7, 1, 6)
    after = dump()
    assert season.run() == (0, {}) and dump() == after


@pytest.mark.parametrize("evidence", [False, True], ids=("官方完賽", "完賽證據"))
def test_a_scoreless_finished_game_is_counted(season, evidence):
    with db.conn() as c:
        play(c, YEAR, "A", 2, date(YEAR, 6, 2), (2, 11, "一安"), final=not evidence)
        c.execute("UPDATE cpbl.games SET home_score = 0, away_score = 0 WHERE game_sno = 2")
        if evidence:
            _insert(c, "game_completion_evidence", year=YEAR, kind_code="A", game_sno=2, evidence_kind="official_box_final")
    assert season.run()[1]["A"]["games"] == 2 and rows(YEAR)[2, 11] == (1, 1, 0)
