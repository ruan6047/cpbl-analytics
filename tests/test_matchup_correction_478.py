"""#478 投打對戰的一次性補正：逐組規則、停止條件、只能套一次、還原後逐列相同（隔離 PostgreSQL）。

造的資料（年份、代號、隊伍都是假的）：1、3、6 號打者 2018 年起才出賽；2、5 號與投手 11 號更早。
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from cpbl import db
from cpbl.api.main import app
from cpbl.ingest import matchup_correction as correction
from cpbl.ingest import matchup_store as store
from tests.matchups_478 import dump, matchup, play, player, rows, run_handbook
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_vps_splits_correction_478 import _insert

CAREER, LAST = store.CAREER, correction.LAST
FETCHED = datetime(2026, 7, 14, 4, 0, tzinfo=UTC)


def _do(statement, *params):
    with db.conn() as c:
        c.execute(statement, params)


@pytest.fixture
def origin(isolated_db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(store, "exceptions", lambda: frozenset({(2020, "A", 1), (2027, "A", 9)}))
    with db.conn() as c:
        play(c, 2018, "A", 1, date(2018, 5, 1), (1, 11, "一安"), (1, 11, "三振"), (1, 11, "三振"), (2, 11, "一安"))
        play(c, 2019, "A", 1, date(2019, 5, 1), (4, 12, "四壞"), (5, 12, "一安"))
        play(c, 2020, "A", 1, date(2020, 5, 1), (6, 11, "三振"), (6, 11, "三振"), (7, 11, "三振"))
        # 清單上的場次：單場成績比逐打席多一個四壞
        c.execute("UPDATE cpbl.batting_gamelog SET plate_appearances = 3, bb = 1 WHERE year = 2020 AND hitter_acnt = %s", (player(6),))
        c.execute("UPDATE cpbl.pitching_gamelog SET plate_appearances = 4, bb = 1 WHERE year = 2020")
        play(c, 2026, "A", 1, date(2026, 6, 1), (1, 11, "一安"), (1, 11, "三振"))
        play(c, 2026, "A", 2, date(2026, 8, 1), (1, 11, "四壞"))
        play(c, 2026, "C", 1, date(2026, 10, 20), (1, 11, "一安"))

        def official(hitter, pitcher, outcomes, year=CAREER, kind="A"):
            matchup(c, store.TABLE, hitter, pitcher, outcomes, year=year, kind_code=kind, updated_at=FETCHED)

        official(1, 11, {"一安": 2, "三振": 3})                       # 抓取後又交手 1 次
        official(1, 13, {})                                           # 官方列出、沒有打席
        official(2, 11, {"一安": 4, "三振": 6})                       # 雙方都早於 2018，照用官方
        official(3, 12, {"三振": 1})                                  # 官方記錯人：逐打席沒有這個打席
        official(6, 11, {"三振": 2, "四壞": 1})                       # 沾到清單上的場次，不更正
        official(8, 11, {"一安": 1}, kind="D")
        official(1, 11, {"一安": 1, "三振": 1}, year=LAST)
        official(4, 11, {}, year=LAST)
        c.execute(f"UPDATE {store.TABLE} SET strike_pct = 61.5 WHERE year = %s", (LAST,))
        for hitter, seasons in {1: {2018: 3, 2026: 3}, 2: {2015: 9, 2018: 1}, 3: {2018: 0}, 4: {2019: 1}, 5: {2015: 39, 2019: 1},
                                6: {2020: 3}, 7: {2020: 1}}.items():
            for year, count in seasons.items():
                _insert(c, "batting_seasons", player_id=player(hitter), year=year, team_id="HHH011", pa=count)
        for pitcher, year in ((11, 2016), (12, 2016)):
            _insert(c, "pitching_seasons", player_id=player(pitcher), year=year, team_id="VVV011")
        count, latest = c.execute(f"SELECT count(*), max(updated_at) FROM {store.TABLE}").fetchone()
    return correction.Origin(count, latest.isoformat(), games=(2, 1, 0), official_pairs=(1, 0, 0))


def _plan(origin, **options):
    with db.conn() as c:
        return correction.plan(c, origin, **options)


def _apply(origin, expect=None):
    expect = expect or _plan(origin)["digest"]
    with db.conn() as c:
        return correction.apply(c, origin, expect)


def test_plan_writes_nothing_and_reports_every_check(origin):
    before = dump()
    result = _plan(origin)
    checks = result["checks"]
    assert (result["state"], result["reasons"]) == ("ready", []) and "names" not in result
    assert checks["1_sources"]["A"] == {"official": 2, "official_plus": 1, "computed": 3, "without_plays": 2, "total": 8}
    assert checks["1_sources"]["C"] == {"computed": 1, "without_plays": 0, "total": 1}
    assert checks["2_corrected"] == {"A": [[1, 0]], "C": [], "E": []}
    assert checks["3_playing_hitters"] == {"count": 1, "gaps": []}
    assert checks["4_hidden_hitters"] == {"count": 1, "played_postseason_since_2018": 0}
    assert checks["5_newly_listed"] == {"played_2026": 0, "others": 2}
    assert checks["6_listed_others_incomplete"] == 0
    assert checks["7_career_rows"] == {"A": 5, "C": 1, "E": 0}
    assert checks["8_computed_on_listed_game"]["A"] == {"pairs": 1, "with_mismatched_player": 1}
    assert checks["9_computed_both_before_2018"]["A"] == {"pairs": 0, "plate_appearances": 0}
    assert checks["10_rows_removed"]["A"] == {"career": 2, "season_2026": 1}
    assert checks["official_2026"]["A"] == {"pairs": 1, "own_pairs": 1, "different": 0, "without_plays": 1}
    assert dump() == before and dump(store.BASE) == []
    named = _plan(origin, names=True)["names"]
    assert named["hidden"] == {player(5): -39} and named["corrected"]["A"][0]["pair"] == [player(3), player(12)]
    assert player(5) not in json.dumps(result)


def test_apply_fills_the_career_from_the_three_rules(origin):
    before = {year: rows(year, "D") for year in (CAREER, LAST)}
    result = _apply(origin)
    assert result["state"] == "applied"
    # 抓取後補 1 次；官方照用 2 組；沒有官方列的 4、7 號自算；3 號更正成沒有打席、1 對 13 沒有打席：都不成列；5 號不顯示
    assert rows(CAREER) == {(1, 11): (6, 2, 3), (2, 11): (10, 4, 6), (6, 11): (3, 0, 2), (4, 12): (1, 0, 0), (7, 11): (1, 0, 1)}
    assert rows(CAREER, "C") == {(1, 11): (1, 1, 0)}
    assert rows(LAST) == {(1, 11): (3, 1, 1)} and rows(LAST, "C") == {(1, 11): (1, 1, 0)}
    assert {year: rows(year, "D") for year in (CAREER, LAST)} == before
    with db.conn() as c:
        assert dict(c.execute(f"SELECT hitter_acnt || pitcher_acnt, source FROM {store.BASE} WHERE kind_code = 'A'").fetchall()) == {
            player(1) + player(11): "official_plus", player(2) + player(11): "official", player(6) + player(11): "official",
            player(4) + player(12): "computed", player(5) + player(12): "computed", player(7) + player(11): "computed"}
        assert c.execute(f"SELECT count(*), count(strike_pct), count(DISTINCT updated_at) FROM {store.TABLE} "
                         "WHERE kind_code <> 'D'").fetchone() == (8, 0, 1)
        assert store.base_fingerprint(c) == result["matchup_base_sha256"]


def test_the_handbook_lists_every_other_change_before_a_restore(origin):
    """R2-F3：補正以外的變動要全部看得到，包括更新時間比補正還早的、被刪掉的。"""
    with db.conn() as c:
        for hitter in (21, 22, 23, 24):
            matchup(c, store.TABLE, hitter, 11, {"一安": 1}, year=CAREER, kind_code="D", updated_at=FETCHED)
        matchup(c, store.TABLE, 21, 11, {"一安": 1}, year=2025, kind_code="A", updated_at=FETCHED)
        count, latest = c.execute(f"SELECT count(*), max(updated_at) FROM {store.TABLE}").fetchone()
    _apply(correction.Origin(count, latest.isoformat(), games=origin.games, official_pairs=origin.official_pairs))
    with db.conn() as c:
        matchup(c, store.TABLE, 1, 11, {"一安": 1}, year=2027, kind_code="A")      # 每日更新自己的寫入不算
    title = "撤回前核對"
    assert run_handbook(title) == [[]]
    with db.conn() as c:
        matchup(c, store.TABLE, 25, 11, {"三振": 1}, year=CAREER, kind_code="D", updated_at=datetime(2026, 1, 1, tzinfo=UTC))
        c.execute(f"DELETE FROM {store.TABLE} WHERE kind_code = 'D' AND hitter_acnt = %s", (player(22),))
        c.execute(f"UPDATE {store.TABLE} SET hits = 0 WHERE hitter_acnt IN (%s, %s) AND year IN (%s, 2025)", (player(23), player(21), CAREER))
        c.execute(f"UPDATE {store.TABLE} SET updated_at = now() WHERE kind_code = 'D' AND hitter_acnt = %s", (player(24),))
    assert run_handbook(title) == [[(2025, "A", 0, 0, 1, 0), (CAREER, "D", 1, 1, 2, 1)]]
    with db.conn() as c:
        correction.restore(c)
    assert run_handbook(title) == [[]]


def test_apply_runs_once_and_restore_returns_every_row(origin):
    before = dump()
    digest = _plan(origin)["digest"]
    _apply(origin, digest)
    applied = dump()
    with db.conn() as c, pytest.raises(correction.Refused, match="already_applied"):
        correction.apply(c, origin, digest)
    with pytest.raises(correction.Refused, match="already_applied"):
        _plan(origin)
    assert dump() == applied and dump(correction.SNAPSHOT) == before
    with db.conn() as c:      # 補正後又寫了 2027，撤回時一起消失
        matchup(c, store.TABLE, 1, 11, {"一安": 1}, year=2027, kind_code="A")
        assert correction.restore(c) == {"state": "restored", "rows": len(before)}
    assert dump() == before and dump(store.BASE) == dump(store.HIDDEN) == [] and dump(correction.SNAPSHOT) == before


@pytest.mark.parametrize("change", [f"DELETE FROM {correction.SNAPSHOT} WHERE kind_code = 'D'",
                                    f"UPDATE {correction.SNAPSHOT} SET strike_pct = 1 WHERE year = {LAST}",
                                    f"DELETE FROM {correction.RECEIPT}"], ids=("少一列", "值被改過", "沒有收據"))
def test_restore_from_a_damaged_snapshot_is_refused(origin, change):
    """X-F5：快照和補正當下不同就不還原，主表、基底、名單都不動。"""
    _apply(origin)
    _do(change)
    before = [dump(table) for table in (store.TABLE, store.BASE, store.HIDDEN)]
    with db.conn() as c, pytest.raises(correction.Refused, match="snapshot_changed|no_correction_receipt"):
        correction.restore(c)
    assert [dump(table) for table in (store.TABLE, store.BASE, store.HIDDEN)] == before


def test_restore_works_from_a_connection_in_another_time_zone(origin):
    before = dump()
    _apply(origin)
    with db.conn() as c:
        c.execute("SET LOCAL TimeZone = 'America/New_York'")
        assert correction.restore(c)["state"] == "restored"
    assert dump() == before


def test_restore_clears_the_recorded_game_counts(origin):
    _apply(origin)
    _do(f"INSERT INTO {store.SEASON_GAMES} (year, kind_code, games) VALUES (2027, 'A', 5)")
    with db.conn() as c:
        correction.restore(c)
    assert dump(store.SEASON_GAMES) == []


def test_restore_without_a_snapshot_is_refused(origin):
    before = dump()
    with db.conn() as c, pytest.raises(correction.Refused, match="no_snapshot"):
        correction.restore(c)
    assert dump() == before


@pytest.mark.parametrize(("change", "reason"), [
    pytest.param(f"DELETE FROM {store.TABLE} WHERE kind_code = 'D'", "matchup_table_is_not_the_backup", id="少一列"),
    pytest.param(f"UPDATE {store.TABLE} SET updated_at = '2026-11-01' WHERE kind_code = 'D'", "matchup_table_is_not_the_backup", id="季後又寫過"),
    pytest.param(f"UPDATE {store.TABLE} SET hits = 2 WHERE year = 2026 AND plate_appearances > 0", "official_2026_rows_do_not_match", id="年度列對不上"),
    pytest.param("UPDATE cpbl.batting_gamelog SET hits = 3 WHERE year = 2018 AND hitter_acnt = '0000000001'", "game_checks_changed", id="多一場不符"),
    pytest.param("DO $$ BEGIN UPDATE cpbl.batting_gamelog SET plate_appearances = 2, bb = 0 WHERE year = 2020 AND "
                 "hitter_acnt = '0000000006'; UPDATE cpbl.pitching_gamelog SET plate_appearances = 3, bb = 0 WHERE year = 2020; END $$",
                 "game_checks_changed", id="清單上的場次變成相符"),
    pytest.param("DELETE FROM cpbl.games WHERE year = 2026 AND kind_code = 'C'", "season_2026_games_incomplete", id="季後賽少一場"),
    pytest.param("UPDATE cpbl.games SET game_date = '2030-01-01' WHERE year = 2020", "game_checks_changed", id="清單上的場次消失"),
    pytest.param("UPDATE cpbl.batting_seasons SET pa = 14 WHERE year = 2026", "active_hitters_incomplete", id="出賽打者少太多"),
    pytest.param("UPDATE cpbl.games SET game_date = '2026-07-14' WHERE year = 2026 AND game_sno = 2", "played_on_fetch_day", id="抓取當天有交手"),
])
def test_each_stop_condition_blocks_the_plan_and_the_write(origin, change, reason):
    digest = _plan(origin)["digest"]
    _do(change)
    before = dump()
    assert (_plan(origin)["state"], _plan(origin)["reasons"]) == ("blocked", [reason])
    with pytest.raises(correction.Refused, match=reason):
        _apply(origin, digest)
    assert dump() == before and dump(store.BASE) == dump(correction.SNAPSHOT) == []


@pytest.mark.parametrize("change", ["plate_appearances = 0", "year = 2025"], ids=("沒有打席", "整列不見"))
def test_a_smaller_official_population_is_not_a_match(origin, change):
    """X-F2：官方 2026 年度列與場次一起變少時兩邊仍然相符，要靠該有的組數才看得出來。"""
    _do(f"UPDATE {store.TABLE} SET {change} WHERE year = 2026 AND plate_appearances > 0")
    _do("DELETE FROM cpbl.games WHERE year = 2026 AND kind_code = 'A' AND game_sno = 1")
    result = _plan(origin)
    assert result["checks"]["official_2026"]["A"]["different"] == 0
    assert {"season_2026_games_incomplete", "official_2026_rows_do_not_match"} <= set(result["reasons"])


def test_the_expected_totals_are_the_ones_the_plan_approved():
    approved = correction.Origin()
    assert (approved.games, sum(approved.games), approved.official_pairs) == ((360, 6, 4), 370, (5901, 0, 0))
    assert len(store.exceptions()) == 10


def test_apply_needs_the_digest_of_the_current_plan(origin):
    before = dump()
    digest = _plan(origin)["digest"]
    _do("UPDATE cpbl.batting_seasons SET pa = 38 WHERE year = 2015 AND player_id = %s", player(5))      # 名單上的差額變了
    with pytest.raises(correction.Refused, match="plan_changed"):
        _apply(origin, digest)
    assert dump() == before and dump(correction.SNAPSHOT) == []


def test_a_failure_in_the_middle_of_apply_leaves_nothing_behind(origin, monkeypatch):
    before = dump()
    digest = _plan(origin)["digest"]

    def fails(_):
        raise RuntimeError("寫到最後一步")

    monkeypatch.setattr(correction, "_career_from_base", fails)
    with pytest.raises(RuntimeError):
        _apply(origin, digest)
    assert dump() == before and dump(store.BASE) == dump(store.HIDDEN) == dump(correction.SNAPSHOT) == []


def _publish_plays():
    """把逐打席發布成正式打席，隊別判定讀這份。"""
    with db.conn() as c:
        for year, kind, sno in c.execute("SELECT DISTINCT year, kind_code, game_sno FROM cpbl.game_livelog").fetchall():
            source = c.execute(
                "INSERT INTO cpbl.game_recap_source_revisions (year, kind_code, game_sno, source_kind, source_sha256, "
                "parser_version) VALUES (%s, %s, %s, 'livelog', %s, 'x') RETURNING id", (year, kind, sno, "0" * 64)).fetchone()[0]
            build = c.execute(
                "INSERT INTO cpbl.game_recap_builds (build_id, year, kind_code, game_sno, livelog_revision_id, builder_version, "
                "taxonomy_version, state) VALUES (gen_random_uuid(), %s, %s, %s, %s, 'x', 'x', 'published') "
                "RETURNING build_id", (year, kind, sno, source)).fetchone()[0]
            c.execute("""INSERT INTO cpbl.game_plate_appearances (pa_id, build_id, year, kind_code, game_sno, pa_index,
                           start_event_no, event_order_version, hitter_acnt, start_pitcher_acnt, end_pitcher_acnt, pre_state, state)
                         SELECT gen_random_uuid(), %s, year, kind_code, game_sno, row_number() OVER (ORDER BY main_event_no) - 1,
                           main_event_no, 'x', hitter_acnt, pitcher_acnt, pitcher_acnt, '{"half": "2"}', 'ready'
                         FROM cpbl.game_livelog WHERE (year, kind_code, game_sno) = (%s, %s, %s)""", (build, year, kind, sno))


def test_restored_pairs_keep_a_known_opponent_team_and_removed_pairs_disappear(origin):
    """#201：補回的配對判得出交手隊別；刪掉的配對在清單與單組詳情都不再出現，也不報錯。"""
    _publish_plays()
    client = TestClient(app)

    def listed(hitter, kind="A"):
        found = client.get(f"/api/v1/players/{player(hitter)}/matchups", params={"kind_code": kind})
        assert found.status_code == 200
        return {int(item["opp_id"]): (item["plate_appearances"], item.get("opp_team_status")) for item in found.json()["items"]}

    def pair(hitter, pitcher):
        found = client.get("/api/v1/matchups", params={"hitter": player(hitter), "pitcher": player(pitcher), "scope": "career"})
        assert found.status_code == 200
        return [item["plate_appearances"] for item in found.json()["items"]]

    assert listed(1) == {11: (5, "confirmed"), 13: (0, None)} and listed(1, "C") == {} and listed(3) == {12: (1, None)}
    _apply(origin)
    assert listed(1) == {11: (6, "confirmed")} and listed(1, "C") == {11: (1, "confirmed")}
    assert listed(2) == {11: (10, "partial")} and listed(4) == {12: (1, None)}      # 12 號近三年沒出賽，沿用官方隊碼的顯示
    assert listed(3) == listed(5) == {} and pair(3, 12) == pair(1, 13) == [] and pair(1, 11) == [6, 1]
