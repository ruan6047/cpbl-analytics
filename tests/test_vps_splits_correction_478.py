"""#478：場次更正使某個分項鍵不再有任何一場支撐時，每日分項要能繼續；沒有原因的消失仍要擋。

全部走真正的每日流程與重算函式（隔離 PostgreSQL；``CPBL_ISOLATED_TEST_DSN`` 未設即 skip，CI 提供）。
球員、隊伍與數字皆為假值；日期用 2026 年七、八月，因為完賽判定看資料庫當天的日期。
"""

from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path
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
            detail=json.dumps({"livelog_manifest_sha256": sha, "livelog_residual_rows": "0", "unstated_fields": []}))


def _game(c, kind, sno, day, *, hitters=("H1", "H2"), pitcher="P1", venue="大巨蛋", outs=0):
    """每位打者恰好一個打席（依序第一棒、第二棒…），逐場表與逐打席的打席數一致。"""
    _insert(c, "games", year=YEAR, kind_code=kind, game_season_code="1", game_sno=sno, game_date=day, venue=venue,
            home_team_code="H", home_team_name="主隊", away_team_code="V", away_team_name="客隊", home_score=1, away_score=2)
    for at, hitter in enumerate(hitters, 1):
        _insert(c, "batting_gamelog", year=YEAR, kind_code=kind, game_sno=sno, hitter_acnt=hitter, visiting_home_type="2",
                plate_appearances=1, **LINE)
        _insert(c, "game_livelog", year=YEAR, kind_code=kind, game_sno=sno, main_event_no=f"1{at:03d}", inning_seq=1,
                visiting_home_type="2", hitter_acnt=hitter, pitcher_acnt=pitcher, batting_order=at, out_cnt=outs,
                batting_action_name="一安", is_strike=True, visiting_score=0, home_score=0, content="安打", **REST)
    _insert(c, "pitching_gamelog", year=YEAR, kind_code=kind, game_sno=sno, pitcher_acnt=pitcher, visiting_home_type="1",
            role_type="先發", inning_pitched_cnt=9, inning_pitched_div3=0, plate_appearances=len(hitters), earned_runs=1, so=6)
    _source(c, kind, sno, 1)


# 官方原文每一格都有明確的值；少了就不能當成更正（見 test_vps_plays_complete_478.py）。
REST = {"is_ball": False, "is_change_player": False, "ball_cnt": 0, "strike_cnt": 1, "pitch_cnt": 1, "action_name": "一安"}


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


# ── 掉資料時的兩道守衛 ───────────────────────────────────────────────────────

@pytest.fixture
def key_guard_alone(monkeypatch):
    """關掉寫表前的官方打席核對（#521），才測得到它後面那一道「分項鍵不得無故消失」。

    這些案例掉的資料會讓逐打席與官方打席數不同，正常情形下先被核對擋住；核對本身由
    :func:`test_plays_that_differ_from_the_box_are_held_before_the_key_guard` 與 test_zero_pitch_pa_521 檢查。
    """
    monkeypatch.setattr(splits_calc, "_check_official_seats", lambda *_: None)


@pytest.mark.parametrize("loss", ["box", "plays"])
def test_plays_that_differ_from_the_box_are_held_before_the_key_guard(season, loss):
    memory, before = json.loads(json.dumps(season.ledger["splits"]["A"])), _names("A", "H1", "8")
    _do("DELETE FROM cpbl.batting_gamelog WHERE (year, kind_code, game_sno, hitter_acnt) = (%s, 'A', 1, 'H1')" if loss == "box" else
        "DELETE FROM cpbl.game_livelog WHERE (year, kind_code, game_sno, hitter_acnt) = (%s, 'A', 1, 'H1')", YEAR)
    season.new_game()
    season.new_game(kind="D")
    for _ in range(2):                                                       # 每次都擋，不會因為擋過一次就放行
        code, result = season.run()
        assert code == 69 and result["A"].endswith("共 1 筆）：場次 1 打者 H1 官方 " + ("沒有這位打者 自算 1" if loss == "box" else "1 自算 0"))
        assert season.ledger["splits"]["A"] == memory and _names("A", "H1", "8") == before
    assert _names("D", "H9", "8") == ["八月"]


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


@pytest.mark.usefixtures("key_guard_alone")
def test_cleared_box_row_is_held_on_every_run(season):
    _clear_box()
    _held(season)
    _held(season)


@pytest.mark.usefixtures("key_guard_alone")
def test_cleared_box_row_is_held_even_if_that_game_was_also_corrected(season):
    _clear_box()
    _set_game(game_date=date(YEAR, 8, 1))
    _held(season)


@pytest.mark.usefixtures("key_guard_alone")
def test_cleared_box_row_elsewhere_blocks_every_release(season):
    # 兩場同月同球場：1 號場延期說得通，但 H1 在 4 號場的列同時不見，分不出鍵是因為哪一邊消失
    with db.conn() as c:
        _game(c, "A", 4, date(YEAR, 7, 20))
    assert season.run() == (0, {"A": "verified"})
    _set_game(game_date=FUTURE)
    _clear_box(sno=4)
    _held(season)


@pytest.mark.usefixtures("key_guard_alone")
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


@pytest.mark.usefixtures("key_guard_alone")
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
@pytest.mark.usefixtures("key_guard_alone")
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
@pytest.mark.usefixtures("key_guard_alone")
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


# ── 放行只認完整主鍵與「當時產生它的原因」 ──────────────────────────────────

PLAYER_KEYS = [(table, player) for table in ("batting_splits", "pitching_splits", "batting_vs_team", "pitching_vs_team")
               for player in (("H1", "H2") if table.startswith("batting") else ("P1",))]


def _bio(player, **changes):
    _do("INSERT INTO cpbl.players (id, name, bats, throws, country) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE SET "
        "bats = excluded.bats, throws = excluded.throws, country = excluded.country",
        player, player, *({"bats": "右打", "throws": "右投", "country": "中華民國"} | changes).values())


@pytest.fixture
def known(season):
    """球員資料齊全的球季：每一位都有投打別與身分，所以 VS. 分項全部都有。"""
    for player in ("H1", "P1", "P2"):
        _bio(player)
    _bio("H2", bats="左打", country="美國")
    season.ledger = {}
    assert season.run() == (0, {"A": "verified", "D": "verified"})
    return season


def _rows(table, player):
    names = lane.KEYS[table]
    with db.conn() as c:
        return [dict(zip(names, row, strict=True)) for row in c.execute(
            f"SELECT {', '.join(names)} FROM cpbl.{table} WHERE (year, kind_code, acnt) = (%s, 'A', %s)", (YEAR, player)).fetchall()]


def test_the_players_below_have_keys_in_every_group(known):
    """下一個測試逐鍵檢查；先確定兩側每一個分項群都真的有鍵可查。"""
    for side, catalogue in lane.CATALOGUE.items():
        found = {row["item_group_code"] for table, player in PLAYER_KEYS if table == side + "_splits" for row in _rows(table, player)}
        assert found == {key[0] for key in catalogue}


@pytest.mark.parametrize(("table", "player"), PLAYER_KEYS)
def test_every_dropped_key_must_match_the_whole_key(known, table, player):
    """每一個真的由 1 號場產生的鍵，配一個同名、只有序號不同（對戰球隊則是隊碼不同）的假鍵：延期解釋得了真的，解釋不了假的。"""
    _set_game(sno=2, game_date=FUTURE - timedelta(days=1))
    _set_game(game_date=FUTURE)
    index = lane.KEYS[table].index("fight_team_code" if table.endswith("vs_team") else "item_index")
    before = lane._recall(known.ledger["splits"]["A"])
    now = {sno: game._replace(place=[FUTURE.isoformat(), *game.place[1:]], future=True) for sno, game in before.items()}
    keys = [tuple(row.values()) for row in _rows(table, player)]
    assert keys
    for key in keys:
        assert lane._release([(table, key)], before, now)["keys"] == 1
        twin = (*key[:index], "X" if isinstance(key[index], str) else key[index] + 50, *key[index + 1:])
        with pytest.raises(ValueError, match=f"^{HELD}$"):
            lane._release([(table, key), (table, twin)], before, now)


@pytest.mark.parametrize("source", ["same", "newer"])
@pytest.mark.parametrize(("table", "player"), PLAYER_KEYS)
def test_a_game_whose_facts_did_not_change_explains_nothing(known, table, player, source):
    """逐場事實都沒變、打席數又對不上時，不論打席內容改了沒有，任何一個鍵都不能放行。"""
    before = lane._recall(known.ledger["splits"]["A"])
    now = {sno: game._replace(**({"source": "f" * 16, "plays": "f" * 16} if source == "newer" else {}), batting={
        acnt: line._replace(box=2, plate=1) for acnt, line in game.batting.items()}) for sno, game in before.items()}
    for row in _rows(table, player):
        with pytest.raises(ValueError, match=f"^{HELD}$"):
            lane._release([(table, tuple(row.values()))], before, now)


@pytest.mark.parametrize("blank", [{"role": None}, {"side": None}, {"box": None}], ids=str)
@pytest.mark.parametrize(("table", "player"), PLAYER_KEYS)
def test_a_fact_that_went_blank_is_not_a_correction(known, table, player, blank):
    """欄位變空是掉資料，不是更正；打席內容也改過，讓其他條件都成立。"""
    before = lane._recall(known.ledger["splits"]["A"])
    def blanked(lines):
        return {acnt: line._replace(**{"box": 1, "plate": 1} | blank) for acnt, line in lines.items()}
    now = {sno: game._replace(source="f" * 16, plays="f" * 16, batting=blanked(game.batting), pitching=blanked(game.pitching))
           for sno, game in before.items()}
    for row in _rows(table, player):
        key = tuple(row.values())
        if blank == {"role": None} and not (key[1] == "4" and side_of(table) == "pitching" or str(key[-1]) in splits_calc.ROLE_VS.values()):
            continue                                                       # 角色只決定這兩種鍵
        with pytest.raises(ValueError, match=f"^{HELD}$"):
            lane._release([(table, key)], before, now)


def side_of(table):
    return table.partition("_")[0]


def test_a_key_the_recorded_facts_do_not_account_for_is_held(known):
    """紀錄說這一場產生過「客場」，但當時的事實是主場：主客隊再怎麼更正也解釋不了它。"""
    before = lane._recall(known.ledger["splits"]["A"])
    line = before[1].batting["H1"]
    away = lane.BIT["batting"]["1", 2, "客場"]
    before[1].batting["H1"] = line._replace(bits=line.bits | away)
    now = {1: before[1]._replace(place=[*before[1].place[:2], "V", "H"])}
    with pytest.raises(ValueError, match=f"^{HELD}$"):
        lane._release([("batting_splits", ("H1", "1", 2, "客場"))], before, now)


@pytest.mark.parametrize(("table", "player"), [("batting_gamelog", "hitter_acnt"), ("pitching_gamelog", "pitcher_acnt")])
def test_a_flipped_side_without_a_corrected_fixture_is_held(season, table, player):
    """主客隊沒改，只有球員那一列的主客反過來：對戰球隊跟著換，但沒有賽程更正支持。"""
    _do(f"UPDATE cpbl.{table} SET visiting_home_type = CASE visiting_home_type WHEN '1' THEN '2' ELSE '1' END "
        "WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", YEAR)
    _held(season)


def test_any_change_to_the_classification_rules_retires_the_memory(tmp_path):
    assert lane.MEMORY == lane._version(lane.RULES)
    for at, path in enumerate(lane.RULES):
        changed = tmp_path / f"{at}.py"
        changed.write_bytes(Path(path).read_bytes() + b"#")
        assert lane._version([*lane.RULES[:at], changed, *lane.RULES[at + 1:]]) != lane.MEMORY


@pytest.mark.parametrize(("table", "player"), PLAYER_KEYS)
def test_a_new_source_version_with_the_same_plays_explains_nothing(known, table, player):
    """逐球晚到：來源換了版本、也核對過、打席數全對，但打席內容一樣。真的重算一次，拿前後兩份紀錄問每一個鍵。"""
    before = lane._recall(known.ledger["splits"]["A"])
    _late_pitches()
    known.off_day()
    assert known.run()[0] == 0
    after = lane._recall(known.ledger["splits"]["A"])
    now = {sno: game._replace(**{side: {acnt: line._replace(box=1, plate=1) for acnt, line in getattr(game, side).items()}
                                 for side in lane.SIDES}, faced={}) for sno, game in after.items()}
    assert known.ledger["splits"]["A"]["digest"] and {sno: game.plays for sno, game in after.items()} == {
        sno: game.plays for sno, game in before.items()}
    for row in _rows(table, player):
        with pytest.raises(ValueError, match=f"^{HELD}$"):
            lane._release([(table, tuple(row.values()))], before, now)


def _twin(table, year, of, to):
    """照一筆真的列（含數值）多放一列，只改主鍵裡的一欄。"""
    names, player = lane.KEYS[table], "H1" if table.startswith("batting") else "P1"
    (name, value), (changed, other) = *of.items(), *to.items()
    with db.conn() as c:
        row = c.execute(f"SELECT to_jsonb(t) FROM cpbl.{table} t WHERE (year, kind_code, acnt, {name}) = (%s, 'A', %s, %s)",
                        (year, player, value)).fetchone()[0]
        assert set(names) <= set(row)
        c.execute(f"INSERT INTO cpbl.{table} SELECT * FROM jsonb_populate_record(NULL::cpbl.{table}, %s)",
                  (json.dumps(row | {changed: other}),))


@pytest.mark.parametrize(("table", "of", "to", "change"), [
    ("batting_splits", {"item_name": "七月"}, {"item_index": 77}, lambda: _set_game(game_date=date(YEAR, 8, 1))),
    ("batting_splits", {"item_name": "臺北大巨蛋"}, {"item_index": 77}, lambda: _set_game(venue="洲際")),
    ("batting_splits", {"item_name": "無人出局"}, {"item_index": 77}, _correct_plays),
    ("batting_splits", {"item_name": "VS. 先發"}, {"item_index": 77}, _demote_starter),
    ("batting_splits", {"item_name": "第一局"}, {"item_index": 77}, lambda: _set_game(game_date=FUTURE)),
    ("pitching_splits", {"item_name": "先發"}, {"item_index": 77}, _demote_starter),
    ("pitching_splits", {"item_name": "七月"}, {"item_index": 77}, lambda: _set_game(game_date=date(YEAR, 8, 1))),
    ("batting_vs_team", {"fight_team_code": "V"}, {"fight_team_code": "X"}, _swap_teams),
    ("pitching_vs_team", {"fight_team_code": "H"}, {"fight_team_code": "X"}, _swap_teams),
], ids=["month", "venue", "outs", "role-seen", "inning", "role", "pitcher-month", "batter-opponent", "pitcher-opponent"])
def test_a_key_with_the_same_name_but_another_identity_is_held(season, table, of, to, change):
    for year in (YEAR,) if table.endswith("vs_team") else (YEAR, 9999):
        _twin(table, year, of, to)
    change()
    season.off_day()
    code, result = season.run()
    assert (code, result["A"]) == (69, HELD)


def _late_pitches(version=2):
    """逐球晚到：同一個打席前面多出兩顆球，打席內容一樣，但來源版本變了。"""
    with db.conn() as c:
        for event, is_ball in (("0998", True), ("0999", False)):
            _insert(c, "game_livelog", year=YEAR, kind_code="A", game_sno=1, main_event_no=event, inning_seq=1,
                    visiting_home_type="2", hitter_acnt="H1", pitcher_acnt="P1", batting_order=1, out_cnt=0,
                    is_strike=not is_ball, visiting_score=0, home_score=0, content="球", batting_action_name="一安",
                    **{**REST, "is_ball": is_ball})
        _source(c, "A", 1, version)


def test_a_corrected_batting_order_alone_is_a_real_change(season):
    """官方更正兩位打者的先後：局數、出局、壘包、比分與結果都沒變，只有棒次換了。"""
    assert _names("A", "H1", "10") != _names("A", "H2", "10")
    before = {player: set(_names("A", player, "10")) for player in ("H1", "H2")}
    with db.conn() as c:
        c.execute("UPDATE cpbl.game_livelog SET hitter_acnt = CASE hitter_acnt WHEN 'H1' THEN 'H2' ELSE 'H1' END "
                  "WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", (YEAR,))
        _source(c, "A", 1, 2)
    season.off_day()
    assert season.run() == (0, {"A": "verified"}) and set(_names("A", "H1", "10")) != before["H1"]
    _assert_current()


def test_late_pitches_alone_change_nothing(known):
    before = _rows("batting_splits", "H1")
    _late_pitches()
    known.off_day()
    assert known.run() == (0, {"A": "verified"})
    assert "released" not in known.detail["splits_results"]["A"] and _rows("batting_splits", "H1") == before


def _drop_play(player="H1", version=3):
    with db.conn() as c:
        c.execute("DELETE FROM cpbl.game_livelog WHERE (year, kind_code, game_sno, hitter_acnt) = (%s, 'A', 1, %s)", (YEAR, player))
        if version:
            _source(c, "A", 1, version)


def _blank_play(column, version=3):
    with db.conn() as c:
        c.execute(f"UPDATE cpbl.game_livelog SET {column} = NULL WHERE (year, kind_code, game_sno, hitter_acnt) = (%s, 'A', 1, 'H1')",
                  (YEAR,))
        _source(c, "A", 1, version)


LOSSES = {
    "batter-row": _clear_box,
    "pitcher-row": lambda: _do("DELETE FROM cpbl.pitching_gamelog WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", YEAR),
    "batter-replaced": lambda: _replace_box_row(1, "batting_gamelog", "hitter_acnt", "H1", "H7"),
    "pitcher-replaced": lambda: _replace_box_row(1, "pitching_gamelog", "pitcher_acnt", "P1", "P8"),
    "play-new-source": _drop_play,
    "play-same-source": lambda: _drop_play(version=0),
    "batter-bio": lambda: _bio("H1", bats="", throws="", country=""),
    "pitcher-bio": lambda: _bio("P1", bats="", throws="", country=""),
    "outs-blank": lambda: _blank_play("out_cnt"),
}
CORRECTIONS = {
    "none": lambda: None,
    "late-pitches": _late_pitches,
    "plays": _correct_plays,
    "month": lambda: _set_game(game_date=date(YEAR, 8, 1)),
    "venue": lambda: _set_game(venue="洲際"),
    "teams": _swap_teams,
    "role": _demote_starter,
    "postponed": lambda: _set_game(game_date=FUTURE),
}


@pytest.mark.parametrize("loss", LOSSES)
@pytest.mark.parametrize("correction", CORRECTIONS)
@pytest.mark.usefixtures("key_guard_alone")
def test_no_correction_covers_a_loss_in_the_same_game(known, correction, loss):
    """任何一種更正配任何一種資料掉失：掉失讓鍵不見，就不能靠更正放行。"""
    CORRECTIONS[correction]()
    LOSSES[loss]()
    known.new_game()
    code, result = known.run()
    if correction == "postponed" and loss not in ("batter-row", "pitcher-row", "batter-replaced", "pitcher-replaced"):
        assert (code, result["A"]) == (0, "verified")      # 整場已經不計，逐打席與球員資料的缺漏影響不到任何數字
        _assert_current()
        return
    assert code == 69 and result["A"] in (HELD, "derived_splits_canonical_coverage"), result
    assert "七月" in _names("A", "H1", "8")


@pytest.mark.parametrize("correction", [name for name in CORRECTIONS if name != "none"])
def test_the_same_corrections_pass_without_a_loss(known, correction):
    CORRECTIONS[correction]()
    known.new_game()
    assert known.run() == (0, {"A": "verified"})
    _assert_current()


@pytest.mark.usefixtures("key_guard_alone")
def test_another_players_missing_play_does_not_explain_a_moved_batting_order(season):
    """H1 的打席不見，H2 就從第二棒變成第一棒：H2 自己的打席一個都沒少，但那不是更正。"""
    with db.conn() as c:
        _game(c, "A", 4, date(YEAR, 7, 20), hitters=("H1",))                     # H1 的鍵都還有別場支撐
    assert season.run() == (0, {"A": "verified"})
    assert _names("A", "H2", "10") == ["第一棒", "第二棒"]
    _drop_play("H1")
    _held(season)
    assert _names("A", "H2", "10") == ["第一棒", "第二棒"]


def test_a_changed_nationality_with_the_same_opponent_is_held(known):
    """球員資料改了，對手卻沒變：分不出是更正還是掉資料，留給人看。"""
    _bio("P1", throws="左投")
    known.new_game()
    code, result = known.run()
    assert (code, result["A"]) == (69, HELD)


def _face(pitcher, *, version):
    with db.conn() as c:
        _insert(c, "pitching_gamelog", year=YEAR, kind_code="A", game_sno=1, pitcher_acnt=pitcher, visiting_home_type="1",
                role_type="中繼", inning_pitched_cnt=1, inning_pitched_div3=0, plate_appearances=1, earned_runs=0, so=0)
        c.execute("UPDATE cpbl.pitching_gamelog SET plate_appearances = 1 WHERE (year, kind_code, game_sno, pitcher_acnt) = "
                  "(%s, 'A', 1, 'P1')", (YEAR,))
        c.execute("UPDATE cpbl.game_livelog SET pitcher_acnt = %s WHERE (year, kind_code, game_sno, hitter_acnt) = "
                  "(%s, 'A', 1, 'H1')", (pitcher, YEAR))
        if version:
            _source(c, "A", 1, version)


@pytest.mark.parametrize("version", [2, 0], ids=["new-source", "same-source"])
def test_a_corrected_opponent_needs_a_new_source(known, version):
    _bio("P9", throws="左投", country="美國")
    _face("P9", version=version)
    known.new_game(sno=5)
    code, result = known.run()
    if version:
        assert (code, result["A"]) == (0, "verified")
        assert _names("A", "H1", "3") == ["VS. 中繼", "VS. 外籍投手", "VS. 左投"]
        _assert_current()
    else:
        assert (code, result["A"]) == (69, HELD)


def test_plays_and_box_that_disagree_on_the_pitcher_prove_nothing(known):
    """逐打席把這個打席記到另一位投手，逐場表的投手打席數卻沒跟著改：打者的打席數都對，投手的對不上。"""
    _bio("P9", throws="左投", country="美國")
    _face("P9", version=2)
    _do("UPDATE cpbl.pitching_gamelog SET plate_appearances = CASE pitcher_acnt WHEN 'P1' THEN 2 ELSE 0 END "
        "WHERE (year, kind_code, game_sno) = (%s, 'A', 1)", YEAR)
    known.new_game(sno=5)
    code, result = known.run()
    assert (code, result["A"]) == (69, HELD)


@pytest.mark.usefixtures("key_guard_alone")
def test_a_teammates_missing_row_makes_the_whole_game_unproven(season):
    """H2 在 1 號場的列不見（他的鍵都有別場支撐，自己不會觸發）；同一場的月份更正不能因此照樣放行。"""
    with db.conn() as c:
        _game(c, "A", 4, date(YEAR, 7, 20), hitters=("H9", "H2"))
    assert season.run() == (0, {"A": "verified"})
    _clear_box(player="H2")
    _set_game(game_date=date(YEAR, 8, 1), venue="洲際")
    _held(season)


# ── 產生紀錄的涵蓋範圍＝重算實際讀的來源 ─────────────────────────────────────

def test_keys_from_a_game_that_is_not_final_yet_are_remembered(season):
    """重算會讀進還沒有比分的場次；那一場的更正一樣要能觸發重算，也一樣解釋得了它自己的鍵。"""
    with db.conn() as c:
        _game(c, "A", 6, date(YEAR, 6, 10), hitters=("H6",), pitcher="P6")
        c.execute("UPDATE cpbl.games SET home_score = NULL, away_score = NULL WHERE (year, kind_code, game_sno) = (%s, 'A', 6)", (YEAR,))
    season.new_game()
    assert season.run() == (0, {"A": "verified"}) and _names("A", "H6", "8") == ["六月"]
    _set_game(sno=6, game_date=date(YEAR, 5, 10))
    season.off_day()
    assert season.run() == (0, {"A": "verified"}) and _names("A", "H6", "8") == ["五月"]


@pytest.mark.usefixtures("key_guard_alone")
def test_a_player_seen_only_in_the_plays_is_remembered_but_not_released(season):
    """逐場表沒有這位球員，鍵由逐打席產生：紀錄裡要有，但他的資料不完整，不能放行。"""
    with db.conn() as c:
        _insert(c, "game_livelog", year=YEAR, kind_code="A", game_sno=1, main_event_no="1009", inning_seq=1, visiting_home_type="2",
                hitter_acnt="G1", pitcher_acnt="P1", batting_order=3, out_cnt=0, batting_action_name="一安", is_strike=True,
                visiting_score=0, home_score=0, content="安打")
        _source(c, "A", 1, 2)
    season.off_day()
    assert season.run() == (0, {"A": "verified"}) and _names("A", "G1", "8") == ["七月"]
    _set_game(game_date=date(YEAR, 8, 1))
    _held(season)


@pytest.mark.parametrize("group", ["1", "3", "VT"])
def test_an_unrecorded_source_stops_the_write(season, monkeypatch, group):
    """有任何一個寫進表的鍵沒有產生紀錄，就不寫：否則下一次會拿不完整的紀錄判斷。"""
    add = splits_calc.Support.add
    monkeypatch.setattr(splits_calc.Support, "add", lambda self, *row: None if row[3] == group else add(self, *row))
    season.new_game()
    code, result = season.run()
    assert (code, result["A"]) == (69, "derived_splits_support_incomplete") and _names("A", "H9", "8") == []


def test_memory_of_a_full_season_fits_the_ledger():
    """兩軍滿季、每場 28 名打者與 11 名投手、90 組對戰，每人的分項隨機（實際更集中、壓得更小）。"""
    pick = random.Random(478)
    players = {side: [f"0000{pick.randrange(1000, 9999):06d}" for _ in range(count)] for side, count in (("bat", 220), ("pit", 170))}
    plays = {side: [bit for key, bit in bits.items() if key[0] != lane.VERSUS] for side, bits in lane.BIT.items()}
    versus = {side: [bit for key, bit in bits.items() if key[0] == lane.VERSUS] for side, bits in lane.BIT.items()}
    memory = {}
    for kind, count in (("A", 360), ("D", 300)):
        games = {}
        for sno in range(1, count + 1):
            box = {"batting": pick.sample(players["bat"], 28), "pitching": pick.sample(players["pit"], 11)}
            lines = [{acnt: lane.Line(pick.choice("12"), 4, 4, "中繼" if side == "pitching" else None,
                                      sum(pick.sample(plays[side], pick.randrange(4, 26))), "AKP011")
                      for acnt in box[side]} for side in lane.SIDES]
            faced = {(pick.choice(box["batting"]), pick.choice(box["pitching"])):
                     (sum(pick.sample(versus["batting"], 3)), sum(pick.sample(versus["pitching"], 2))) for _ in range(90)}
            games[sno] = lane.Game([f"2027-{pick.randrange(3, 11):02d}-{pick.randrange(1, 29):02d}", "皇鷹學院", "AKP011", "ACN011"],
                                   False, *(f"{pick.getrandbits(64):016x}" for _ in range(2)), *lines, faced)
        memory[kind] = {"version": lane.MEMORY, "digest": "0" * 64, "games": lane._remember(games)}
        kept = lane._recall(memory[kind])
        assert lane._written(kept) == lane._written(games)
        assert {sno: (game.place, game.source, game.plays, game.faced) for sno, game in kept.items()} == {
            sno: (game.place, game.source, game.plays, game.faced) for sno, game in games.items()}
    size = len(json.dumps(memory))
    assert size < pipeline.LEDGER_LIMIT // 2, size
