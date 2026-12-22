"""#478：場次更正使某個分項鍵不再有任何一場支撐時，每日分項要能繼續；沒有原因的消失仍要擋。

全部走真正的每日流程與重算函式（隔離 PostgreSQL；``CPBL_ISOLATED_TEST_DSN`` 未設即 skip，CI 提供）。
球員、隊伍與數字皆為假值；日期用 2026 年七、八月，因為完賽判定看資料庫當天的日期。
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from cpbl import db
from cpbl.ingest import splits_calc
from cpbl.ingest import vps_season_daily as daily
from cpbl.ingest import vps_season_pipeline as pipeline
from cpbl.ingest import vps_season_splits as lane
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行

YEAR = 2026
HELD = "derived_splits_output_key_regression"
LINE = {"at_bats": 4, "hits": 1, "singles": 1, "total_bases": 1, "home_runs": 0, "bb": 0, "so": 1}


def _insert(c, table, **row):
    c.execute(f"INSERT INTO cpbl.{table} ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))


def _source(c, kind, sno, version):
    """一份已核對的逐打席來源，以及由它發布的打席。"""
    sha = f"{ord(kind):02x}{sno:02x}{version:04x}" * 8
    revision = c.execute(
        "INSERT INTO cpbl.game_recap_source_revisions (year, kind_code, game_sno, source_kind, source_sha256, parser_version) "
        "VALUES (%s, %s, %s, 'livelog', %s, 'x') RETURNING id", (YEAR, kind, sno, sha)).fetchone()[0]
    c.execute("UPDATE cpbl.game_recap_builds SET state = 'superseded' WHERE (year, kind_code, game_sno) = (%s, %s, %s)",
              (YEAR, kind, sno))
    c.execute("INSERT INTO cpbl.game_recap_builds (build_id, year, kind_code, game_sno, livelog_revision_id, builder_version, "
              "taxonomy_version, state) VALUES (gen_random_uuid(), %s, %s, %s, %s, 'x', 'x', 'published')",
              (YEAR, kind, sno, revision))
    _insert(c, "game_source_revisions", year=YEAR, kind_code=kind, game_sno=sno, source="livelog", source_version=sha,
            outcome="available", last_seen_at=datetime.now().astimezone() + timedelta(seconds=version),
            detail=json.dumps({"livelog_manifest_sha256": sha, "livelog_residual_rows": "0"}))


def _game(c, kind, sno, day, *, hitters=("H1", "H2"), pitcher="P1", venue="大巨蛋", outs=0):
    _insert(c, "games", year=YEAR, kind_code=kind, game_season_code="1", game_sno=sno, game_date=day, venue=venue,
            home_team_code="H", home_team_name="主隊", away_team_code="V", away_team_name="客隊", home_score=1, away_score=2)
    for hitter in hitters:
        _insert(c, "batting_gamelog", year=YEAR, kind_code=kind, game_sno=sno, hitter_acnt=hitter, visiting_home_type="2",
                plate_appearances=4, **LINE)
    _insert(c, "pitching_gamelog", year=YEAR, kind_code=kind, game_sno=sno, pitcher_acnt=pitcher, visiting_home_type="1",
            role_type="先發", inning_pitched_cnt=9, inning_pitched_div3=0, plate_appearances=30, earned_runs=1, so=6)
    _insert(c, "game_livelog", year=YEAR, kind_code=kind, game_sno=sno, main_event_no="1001", inning_seq=1,
            visiting_home_type="2", hitter_acnt=hitters[0], pitcher_acnt=pitcher, batting_order=1, out_cnt=outs,
            batting_action_name="一安", is_strike=True, visiting_score=0, home_score=0, content="安打")
    _source(c, kind, sno, 1)


def _do(statement, *params):
    with db.conn() as c:
        c.execute(statement, params)


def _set_game(sno=1, kind="A", **changes):
    columns = ", ".join(f"{name} = %s" for name in changes)
    _do(f"UPDATE cpbl.games SET {columns} WHERE (year, kind_code, game_sno) = (%s, %s, %s)", *changes.values(), YEAR, kind, sno)


def _names(kind, player, group, *, year=YEAR, table="batting_splits"):
    with db.conn() as c:
        return [row[0] for row in c.execute(
            f"SELECT item_name FROM cpbl.{table} WHERE (year, kind_code, acnt, item_group_code) = (%s, %s, %s, %s) ORDER BY 1",
            (year, kind, player, group)).fetchall()]


class Season:
    """已結轉、已算過一次的球季：1 號場在七月，2 號場在八月、沒有 H1 與 P1。"""

    def __init__(self, monkeypatch):
        self.ledger, self.detail, self.recent = {}, {}, [(YEAR, "A", 1), (YEAR, "D", 1)]
        monkeypatch.setattr(daily, "_recent", lambda *_: list(self.recent))
        monkeypatch.setattr(daily.season_close, "league_closure", lambda **_: {})
        monkeypatch.setattr(daily.season_close, "closed_leagues", lambda _: set())
        with db.conn() as c:
            for kind in "AD":
                for side in ("batting", "pitching"):
                    _insert(c, f"{side}_splits_career_base", kind_code=kind, acnt="OLD", item_group_code="1", item_index=1,
                            item_name="主場", plate_appearances=3)
                _game(c, kind, 1, date(YEAR, 7, 5))
                _game(c, kind, 2, date(YEAR, 8, 2), hitters=("H2",), pitcher="P2", venue="新莊", outs=1)
        splits_calc.build_career(YEAR)

    def run(self):
        run = SimpleNamespace(now=datetime.now().astimezone(), detail={}, retain_lock=False)
        with db.conn() as c:
            anchor = lane.career_base_fingerprint(c)
        policy = {"year": YEAR, "daily": ["splits"], "allow_stats": True, "models": {}, "career_base_sha256": anchor,
                  "expires_at": run.now + timedelta(minutes=9)}
        saved = [json.dumps(self.ledger)]                                    # 下一輪只看得到真的存下來的內容
        code = daily.execute(run, policy, json.loads(saved[0]), lambda data: saved.append(json.dumps(data)))
        self.ledger, self.detail = json.loads(saved[-1]), run.detail
        return code, {kind: item.get("reason", item["state"]) for kind, item in run.detail.get("splits_results", {}).items()}

    def off_day(self):
        self.recent = []

    def new_game(self, kind="A", sno=3, day=date(YEAR, 8, 20)):
        with db.conn() as c:
            _game(c, kind, sno, day, hitters=("H9",), pitcher="P9")
        self.recent = [(YEAR, kind, sno)]


@pytest.fixture
def season(isolated_db, monkeypatch):  # noqa: F811
    season = Season(monkeypatch)
    assert season.run() == (0, {"A": "verified", "D": "verified"})
    return season


def _assert_current(kind="A"):
    """寫出來的當季與生涯＝從頭重算的結果，沒有留下舊鍵。"""
    def snapshot():
        with db.conn() as c:
            return {table: c.execute(f"SELECT to_jsonb(t) - 'updated_at' FROM cpbl.{table} t WHERE kind_code = %s "
                                     "ORDER BY to_jsonb(t)::text", (kind,)).fetchall() for table in lane.KEYS}
    written = snapshot()
    splits_calc.build_splits(YEAR, (kind,))
    splits_calc.build_career(YEAR, (kind,), scoped=True)
    assert snapshot() == written


# ── 有更正的場次：放行，而且沒有新比賽的日子也會重算 ───────────────────────────

FUTURE = date.today() + timedelta(days=30)


def _demote_starter():
    _do("UPDATE cpbl.pitching_gamelog SET role_type = '中繼' WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", YEAR)


def _swap_teams():
    _set_game(home_team_code="V", home_team_name="客隊", away_team_code="H", away_team_name="主隊")


def _correct_plays():
    with db.conn() as c:
        c.execute("UPDATE cpbl.game_livelog SET out_cnt = 2 WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", (YEAR,))
        _source(c, "A", 1, 2)


@pytest.mark.parametrize(("change", "player", "group", "table", "before", "after"), [
    (lambda: _set_game(game_date=date(YEAR, 8, 1)), "H1", "8", "batting_splits", ["七月"], ["八月"]),
    (lambda: _set_game(venue="洲際"), "H1", "9", "batting_splits", ["臺北大巨蛋"], ["台中洲際棒球場"]),
    (lambda: _set_game(game_date=FUTURE), "H1", "8", "batting_splits", ["七月"], []),
    (_demote_starter, "P1", "4", "pitching_splits", ["先發"], ["中繼"]),
    (_demote_starter, "H1", "3", "batting_splits", ["VS. 先發"], ["VS. 中繼"]),
    (_correct_plays, "H1", "5", "batting_splits", ["無人出局"], ["二出局"]),
], ids=["S1-month", "S2-venue", "S3-postponed", "S5-role", "S5-role-seen-by-batter", "plays"])
@pytest.mark.parametrize("day", ["off-day", "game-day"])
def test_corrected_game_may_drop_its_own_keys(season, change, player, group, table, before, after, day):
    assert _names("A", player, group, table=table) == before
    change()
    season.off_day() if day == "off-day" else season.new_game()
    assert season.run() == (0, {"A": "verified"})
    for year in (YEAR, 9999):
        assert _names("A", player, group, year=year, table=table) == after
    _assert_current()
    season.off_day()
    assert season.run() == (0, {}) and season.detail["skipped"] is True      # 沒有變動就不再寫


def test_swapped_teams_are_rebuilt_against_the_new_opponent(season):
    def opponents():
        with db.conn() as c:
            return [row[0] for row in c.execute("SELECT fight_team_code FROM cpbl.batting_vs_team WHERE (year, kind_code, acnt) "
                                                "= (%s, 'A', 'H1')", (YEAR,)).fetchall()]
    assert opponents() == ["V"]
    _swap_teams()
    season.off_day()
    assert season.run() == (0, {"A": "verified"}) and opponents() == ["H"]


@pytest.mark.parametrize("change", [lambda: _set_game(game_date=date(YEAR, 7, 9)), lambda: _set_game(game_date=date(YEAR, 8, 1))],
                         ids=["S4-same-month", "S6-other-game-keeps-the-month"])
def test_corrections_that_drop_nothing_still_pass(season, change):
    with db.conn() as c:
        _game(c, "A", 4, date(YEAR, 7, 20))
    assert season.run() == (0, {"A": "verified"})
    change()
    assert season.run() == (0, {"A": "verified"})
    assert "七月" in _names("A", "H1", "8")
    _assert_current()


def test_released_keys_are_reported_with_their_games(season):
    _set_game(game_date=date(YEAR, 8, 1))
    season.run()
    released = season.detail["splits_results"]["A"]["released"]
    assert released["games"] == [1] and released["keys"] > 0


def test_base_holding_the_same_key_does_not_matter(isolated_db, monkeypatch):  # noqa: F811
    season = Season(monkeypatch)                                              # S8
    with db.conn() as c:
        _insert(c, "batting_splits_career_base", kind_code="A", acnt="H1", item_group_code="8", item_index=7,
                item_name="七月", plate_appearances=9)
    splits_calc.build_career(YEAR)
    season.run()
    _set_game(game_date=date(YEAR, 8, 1))
    assert season.run() == (0, {"A": "verified"})
    assert _names("A", "H1", "8") == ["八月"] and _names("A", "H1", "8", year=9999) == ["七月", "八月"]


# ── 沒有原因的消失：照擋 ─────────────────────────────────────────────────────

def _held(season, kind="A"):
    before = _names(kind, "H1", "8"), _names(kind, "H1", "9")
    ledger = season.ledger.get("splits", {}).get(kind)
    code, result = season.run()
    assert code == 69 and result[kind] == HELD
    assert (_names(kind, "H1", "8"), _names(kind, "H1", "9")) == before       # 舊值留著
    assert season.ledger.get("splits", {}).get(kind) == ledger                # 記憶不前進，隔天仍看得到原因


def _clear_box(sno=1, player="H1"):
    _do("DELETE FROM cpbl.batting_gamelog WHERE (year, kind_code, game_sno, hitter_acnt) = (%s, 'A', %s, %s)", YEAR, sno, player)


def test_cleared_box_row_is_held_on_every_run(season):
    _clear_box()
    _held(season)
    _held(season)


def test_cleared_box_row_is_held_even_if_that_game_was_also_corrected(season):
    _clear_box()
    _set_game(game_date=date(YEAR, 8, 1))
    _held(season)


def test_cleared_box_row_elsewhere_blocks_every_release(season):
    # 兩場同月同球場：1 號場延期說得通，但 H1 在 4 號場的列同時不見，分不出鍵是因為哪一邊消失
    with db.conn() as c:
        _game(c, "A", 4, date(YEAR, 7, 20))
    assert season.run() == (0, {"A": "verified"})
    _set_game(game_date=FUTURE)
    _clear_box(sno=4)
    _held(season)


def test_cleared_plays_without_a_new_source_are_held(season):
    _do("DELETE FROM cpbl.game_livelog WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", YEAR)
    _set_game(venue="洲際")                                                   # 球場更正解釋不了局數、出局數的鍵
    _held(season)


def _extra_key(group, index, name):
    """替 H1 加一個沒有任何一場支撐的鍵（當季與生涯都有），下次重算就會消失。"""
    for year in (YEAR, 9999):
        _do("INSERT INTO cpbl.batting_splits (year, kind_code, acnt, item_group_code, item_index, item_name, plate_appearances) "
            "VALUES (%s, 'A', 'H1', %s, %s, %s, 1)", year, group, index, name)


@pytest.mark.parametrize(("key", "change"), [
    # 八月確實是 2 號場更正前的月份，但 H1 沒有在 2 號場出賽
    (("8", 8, "八月"), lambda: _set_game(sno=2, game_date=date(YEAR, 9, 2))),
    # H1 出賽的 1 號場有更正，但消失的不是更正前的月份、球場
    (("8", 6, "六月"), lambda: _set_game(game_date=date(YEAR, 8, 1))),
    (("9", 99, "桃園"), lambda: _set_game(venue="洲際")),
], ids=["player-not-in-that-game", "other-month", "other-venue"])
def test_a_correction_explains_only_its_own_keys(season, key, change):
    _extra_key(*key)
    change()
    code, result = season.run()
    assert (code, result["A"]) == (69, HELD)


@pytest.mark.parametrize(("key", "change"), [
    # 同一位球員、同一分項群、那一場也真的更正了，但消失的鍵從來不是那一場產生的
    (("5", 2, "一出局"), _correct_plays),
    (("5", 2, "一出局"), lambda: _set_game(game_date=FUTURE)),
    (("1", 2, "客場"), lambda: _set_game(game_date=FUTURE)),
    (("3", 7, "VS. 救援"), lambda: _demote_starter()),
], ids=["plays", "postponed-plays", "postponed-side", "role"])
def test_an_unrelated_key_of_the_same_player_and_group_is_held(season, key, change):
    _extra_key(*key)
    change()
    _held(season)


def _replace_box_row(sno, table, column, old, new):
    _do(f"UPDATE cpbl.{table} SET {column} = %s WHERE (year, kind_code, game_sno, {column}) = (%s, 'A', %s, %s)", new, YEAR, sno, old)


def test_a_replaced_batter_elsewhere_is_not_covered_by_a_postponement(season):
    # 兩場同月：1 號場延期說得通，4 號場的 H1 卻被換成別人，列數一樣多
    with db.conn() as c:
        _game(c, "A", 4, date(YEAR, 7, 20))
    assert season.run() == (0, {"A": "verified"})
    _set_game(game_date=FUTURE)
    _replace_box_row(4, "batting_gamelog", "hitter_acnt", "H1", "H7")
    _held(season)


@pytest.mark.parametrize("change", [_correct_plays, lambda: _set_game(game_date=date(YEAR, 8, 1)), lambda: _set_game(game_date=FUTURE)],
                         ids=["plays", "month", "postponed"])
def test_a_replaced_batter_in_the_corrected_game_is_held(season, change):
    _replace_box_row(1, "batting_gamelog", "hitter_acnt", "H1", "H7")
    change()
    _held(season)


def test_a_replaced_pitcher_is_not_a_role_correction(season):
    _replace_box_row(1, "pitching_gamelog", "pitcher_acnt", "P1", "P8")       # H1 的「VS. 先發」因此消失
    _held(season)


@pytest.mark.parametrize("memory", [None, "0" * 64], ids=["no-memory", "older-format"])
def test_without_the_previous_games_nothing_is_released(season, memory):
    season.ledger = {} if memory is None else {"splits": {"A": memory, "D": memory}}
    _set_game(game_date=date(YEAR, 8, 1))
    _held(season)


def test_memory_written_under_another_item_catalogue_is_not_trusted(season):
    """分項目錄改過之後，舊位元對應的分項已經不同；內容看起來完好也不能採信。"""
    for memory in season.ledger["splits"].values():
        memory["version"] = "3-000000000000"
    _set_game(game_date=date(YEAR, 8, 1))
    _held(season)


def test_older_memory_format_is_replaced_once_when_no_key_is_lost(season):
    current = season.ledger["splits"]["A"]
    season.ledger["splits"] = {"A": "0" * 64, "D": "0" * 64}
    assert season.run() == (0, {"A": "verified", "D": "verified"})
    assert season.ledger["splits"]["A"] == current
    assert season.run() == (0, {})


# ── 兩個賽別互不拖累 ─────────────────────────────────────────────────────────

@pytest.mark.parametrize(("broken", "healthy"), [("A", "D"), ("D", "A")], ids=["S9", "S9-reversed"])
def test_one_league_held_does_not_stop_the_other(season, broken, healthy):
    _do("DELETE FROM cpbl.batting_gamelog WHERE (year, kind_code, game_sno, hitter_acnt) = (%s, %s, 1, 'H1')", YEAR, broken)
    season.new_game(kind=healthy)
    assert season.run() == (69, {broken: HELD, healthy: "verified"})
    assert _names(healthy, "H9", "8") == ["八月"]
    assert season.run() == (69, {broken: HELD})                              # 好的那邊已記住，不重寫


def test_farm_only_correction_leaves_the_major_league_alone(season):          # S7
    _set_game(kind="D", game_date=date(YEAR, 8, 1))
    season.new_game()
    assert season.run() == (0, {"A": "verified", "D": "verified"})
    assert _names("A", "H1", "8") == ["七月"] and _names("D", "H1", "8") == ["八月"]


def test_unknown_commit_result_still_stops_the_whole_run(season, monkeypatch):
    def lost(run, _connection):
        run.retain_lock = True
        raise ValueError("commit_response_lost")
    monkeypatch.setattr(lane, "_finish", lost)
    season.new_game()
    with pytest.raises(ValueError, match="commit_response_lost"):
        season.run()


def test_off_days_before_the_first_result_stay_quiet(isolated_db, monkeypatch):  # noqa: F811
    season = Season(monkeypatch)
    season.off_day()
    assert season.run() == (0, {}) and season.detail["reason"] == "no_recent_eligible_games"


def test_expired_window_holds_both_leagues_and_keeps_the_memory(season, monkeypatch):
    memory = json.loads(json.dumps(season.ledger["splits"]))
    season.new_game()

    def expired(_expiry):
        raise ValueError("derived_scope_expired")
    monkeypatch.setattr(lane, "_still_current", expired)
    assert season.run() == (69, {"A": "derived_scope_expired", "D": "derived_scope_expired"})
    assert season.ledger["splits"] == memory


def test_memory_of_a_full_season_fits_the_ledger():
    """兩軍滿季、每場 28 名打者與 11 名投手，每人的分項隨機（實際更集中、壓得更小）。"""
    pick = random.Random(478)
    players = {side: [f"0000{pick.randrange(1000, 9999):06d}" for _ in range(count)] for side, count in (("bat", 220), ("pit", 170))}
    memory = {}
    for kind, count in (("A", 360), ("D", 300)):
        games, support = {}, set()
        for sno in range(1, count + 1):
            box = {"bat": pick.sample(players["bat"], 28), "pit": pick.sample(players["pit"], 11)}
            games[sno] = ([f"2027-{pick.randrange(3, 11):02d}-{pick.randrange(1, 29):02d}", "皇鷹學院", "AKP011", "ACN011"],
                          f"{pick.getrandbits(64):016x}", {acnt: pick.choice("12") for acnt in box["bat"]},
                          {acnt: (pick.choice("12"), "中繼") for acnt in box["pit"]})
            for side, name in lane.SIDES.items():
                for acnt in box[name]:
                    support |= {(sno, name, acnt, *item) for item in pick.sample(list(lane.PLAY_BITS[side]), pick.randrange(4, 26))}
        memory[kind] = {"version": lane.MEMORY, "digest": "0" * 64, "games": lane._remember(games, support)}
        kept = lane._recall(memory[kind])
        assert len(kept) == count and all(kept[sno][:4] == games[sno][0] for sno in games)
    assert len(json.dumps(memory)) < pipeline.LEDGER_LIMIT // 4
