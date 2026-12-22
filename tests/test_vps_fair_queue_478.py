"""#478：官網 box 補件與對戰每輪只處理兩、三場；前面幾場一直失敗時，後面的場次仍要輪得到。

以真的每日／每週流程連跑多輪，記錄實際送出的場次順序。選場、製票、票的檢查都是真的；只有 Pi 來源的回覆與最後寫入是替身。
需要 ``CPBL_ISOLATED_TEST_DSN``；球員與比分都是假值。
"""

from __future__ import annotations

import json
import random
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import httpx
import pytest
from psycopg import DataError

from cpbl import db
from cpbl.ingest import (
    pi_www_residual,
    vps_derived,
    vps_pi_pipeline,
    vps_pitch_weekly,
    vps_season_daily,
    vps_www_residual,
)
from cpbl.ingest._replay import ReplayError
from tests import test_vps_splits_correction_478 as season_data
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_vps_season_clock_478 import YEAR, _at, _played, host  # noqa: F401

FIRST = date(YEAR, 4, 1)


def _fill(sno):
    """官網補齊了這一場的所有欄位。"""
    with db.conn() as c:
        season_data._insert(c, "game_detail", year=YEAR, kind_code="A", game_sno=sno)
        for table, fields in pi_www_residual.FIELDS.items():
            c.execute(f"UPDATE cpbl.{table} SET {', '.join(f"{name} = '0'" for name in sorted(fields))} "
                      "WHERE (year, kind_code, game_sno) = (%s, 'A', %s)", (YEAR, sno))


HITTER, PITCHER = "0000000478", "0000000479"
GROUPS = ("www", "matchups")
LIMIT = {"www": 2, "matchups": 3}
# 一場可能出錯的每一個點。source／response 是來源那邊的錯，會停掉這一輪剩下的；其餘都只能影響那一場。
STOPS = ("source", "response", "garbled")
COMMON = (*STOPS, "receipt", "held", "writer", "values", "ticket")
FAILS = {"www": (*COMMON, "shape"), "matchups": (*COMMON, "teams", "reference")}
CASES = [(group, mode) for group in GROUPS for mode in FAILS[group]]
UNSENT = ("ticket", "shape", "teams", "reference")       # 這幾種在送出之前就失敗


def _published_plate(c, sno, pitcher):
    """已發布的打席，對戰的票只從這裡來。"""
    build = c.execute("SELECT build_id FROM cpbl.game_recap_builds WHERE (year, kind_code, game_sno) = (%s, 'A', %s) "
                      "AND state = 'published'", (YEAR, sno)).fetchone()[0]
    c.execute("UPDATE cpbl.game_livelog SET hitter_acnt = %s, pitcher_acnt = %s WHERE (year, kind_code, game_sno) = (%s, 'A', %s)",
              (HITTER, pitcher, YEAR, sno))
    row = c.execute("INSERT INTO cpbl.game_plate_appearances (pa_id, build_id, year, kind_code, game_sno, pa_index, start_event_no, "
                    "event_order_version, state) VALUES (gen_random_uuid(), %s, %s, 'A', %s, 0, '1001', 'x', 'ready') "
                    "RETURNING pa_row_id, pa_id", (build, YEAR, sno)).fetchone()
    season_data._insert(c, "game_pa_events", pa_row_id=row[0], pa_id=row[1], year=YEAR, kind_code="A", game_sno=sno, event_no="1001",
                        event_position=0, event_fingerprint="x")


class Pi:
    """記下每一輪實際送出的場次。``bad`` 內的場次在 ``mode`` 那一點失敗。"""

    def __init__(self, host, monkeypatch):  # noqa: F811
        self.host, self.mode, self.bad, self.asked, self.receipts, self.tickets = host, "source", set(), [], 0, []
        self.groups, self.settings = ["www"], None
        policy = host.policy
        monkeypatch.setattr(host, "policy", lambda: {**policy(), "daily": self.groups, "allow_www": True,
                                                     "career_base_sha256": None})

        def fails(game, mode):
            return self.mode == mode and game[2] in self.bad

        @contextmanager
        def source(*_):
            def session():
                if self.settings:
                    raise self.settings
            yield SimpleNamespace(session=session)

        def execute(raw, _digest, _session, *, task):
            ticket = json.loads(raw)
            self.tickets.append(ticket)
            self.asked[-1].append(ticket["game"][2])
            if fails(ticket["game"], "source"):
                raise ReplayError("source_batch_failed")
            if fails(ticket["game"], "response"):
                raise ValueError("www_career_response_shape")
            if fails(ticket["game"], "garbled"):
                raise KeyError("PitcherAcnt")
            self.receipts += 1
            return {"broker_proof": {"manifest_id": "x", "manifest_sha256": "0" * 64, "index_sha256": f"{self.receipts:064x}",
                                     "raw_batch_waited": True, "raw_batch_rc": 1 if fails(ticket["game"], "receipt") else 0}}

        def apply_box(execution, bound, _digest, _data):
            if fails(bound["game"], "writer"):
                raise ValueError("www_receiver_reference_changed")
            if fails(bound["game"], "values"):
                raise DataError("value too long")
            execution.detail["www_result"] = {}
            if fails(bound["game"], "held"):
                return 69
            _fill(bound["game"][2])
            return 0

        def apply_career(_run, ticket, _digest, _packet):
            if fails(ticket["game"], "writer"):
                raise ValueError("www_receiver_career_reference_changed")
            if fails(ticket["game"], "values"):
                raise DataError("value too long")
            return {"changed": 0, "held": int(fails(ticket["game"], "held")), "unobserved_pairs": 0}

        capture, basis = vps_www_residual.capture_reference, vps_pi_pipeline._career_basis

        def reference(c, ticket):
            if fails(ticket["game"], "ticket"):
                raise ValueError("www_receiver_reference_unreadable")
            if fails(ticket["game"], "shape"):
                raise TypeError("unreadable")
            return capture(c, ticket)

        def career_reference(c, ticket):
            if fails(ticket["game"], "reference"):
                raise ValueError("www_receiver_career_reference_unreadable")
            return basis(c, ticket)

        monkeypatch.setattr(vps_pi_pipeline, "job_source", source)
        monkeypatch.setattr(vps_pi_pipeline.broker, "execute", execute)
        monkeypatch.setattr(vps_pi_pipeline.box, "apply_bound", apply_box)
        monkeypatch.setattr(vps_pi_pipeline, "_career_apply", apply_career)
        monkeypatch.setattr(vps_www_residual, "capture_reference", reference)
        monkeypatch.setattr(vps_pi_pipeline, "_career_basis", career_reference)

    def play(self, *numbers, day=FIRST):
        with db.conn() as c:
            for sno in numbers:
                _played(c, "A", sno, day)
                wrong = sno in self.bad and self.groups == ["matchups"]
                # 真的資料錯：投手代碼不合格式，或主客隊同一隊；製票時由授權檢查擋下
                _published_plate(c, sno, "P9" if wrong and self.mode == "ticket" else PITCHER)
                if wrong and self.mode == "teams":
                    c.execute("UPDATE cpbl.games SET away_team_code = home_team_code WHERE (year, kind_code, game_sno) = (%s, 'A', %s)",
                              (YEAR, sno))

    def rounds(self, count, *, start=1, lane="daily", before=lambda _: None):
        first = len(self.asked)
        for offset in range(count):
            when = FIRST + timedelta(days=(start + offset) * (7 if lane == "weekly" else 1))
            before(when)
            self.host.clock.at = _at(when.month, when.day)
            self.asked.append([])
            self.code, self.detail = self.host.run(lane)
        return self.asked[first:]

    def queue(self, lane="daily"):
        return self.host.files()[f"vps-season-{lane}-{YEAR}.json"]["www_queue" if self.groups == ["www"] else "career_queue"]


@pytest.fixture
def pi(host, monkeypatch):  # noqa: F811
    return Pi(host, monkeypatch)


@pytest.mark.parametrize(("group", "mode"), CASES)
def test_later_games_get_their_turn_whatever_the_first_ones_fail_at(pi, group, mode):
    pi.groups, pi.mode, pi.bad = [group], mode, {1, 2, 3, 4, 5}
    pi.play(*range(1, 8))
    turns = pi.rounds(12)
    assert all(len(turn) <= LIMIT[group] for turn in turns)
    counted = Counter(sno for turn in turns for sno in turn)
    assert counted[6] == counted[7] == 1, turns                              # 補好的送一次就夠
    if mode in UNSENT:
        assert set(counted) == {6, 7}                                        # 票不合格的，任何一輪都沒有送出去
        assert pi.code == 69 and set(pi.detail["held_games"][group]) <= {f"A-{sno}" for sno in pi.bad}
        return
    failing = [counted[sno] for sno in pi.bad]
    assert min(failing) >= 1 and max(failing) - min(failing) <= 1, turns     # 一直失敗的也輪流，不是只試前幾場


@pytest.mark.parametrize(("group", "mode"), CASES)
@pytest.mark.parametrize("arrivals", ["good", "bad"])
def test_new_games_every_round_starve_nobody(pi, group, mode, arrivals):
    """每一輪都有新場次，而且第一場就出錯：舊的失敗場次與新場次都要在有限輪內送到。"""
    pi.groups, pi.mode, pi.bad = [group], mode, {1, 2, 3} | (set(range(10, 60)) if arrivals == "bad" else set())
    pi.play(1, 2, 3)
    pi.rounds(4)
    fresh = iter(range(10, 60))
    turns = pi.rounds(12, start=5, before=lambda day: pi.play(next(fresh), next(fresh), day=day - timedelta(days=1)))
    counted = Counter(sno for turn in turns for sno in turn)
    served = [sno for sno in dict.fromkeys(sno for turn in turns for sno in turn) if sno >= 10]
    if mode in UNSENT:
        assert not set(counted) & pi.bad
        # 製不出票的不占名額，新的當輪就送完；對照值在送出前才算，會用掉一個位置，但照樣換人
        assert arrivals == "bad" or served == list(range(10, 10 + (24 if mode != "reference" else len(served)))) and len(served) >= 12
        return
    assert min(counted[sno] for sno in (1, 2, 3)) >= 1, turns
    assert served == sorted(served) and len(served) >= 6, turns              # 新場次先來先送
    if mode in STOPS and arrivals == "bad":
        assert all(len(turn) == 1 for turn in turns), turns                  # 來源報錯就不再打官網


@pytest.mark.parametrize(("group", "mode"), [case for case in CASES if case[1] not in STOPS])
def test_one_games_own_problem_does_not_stop_the_same_round(pi, group, mode):
    pi.groups, pi.mode, pi.bad = [group], mode, {1}
    pi.play(1, 2, 3)
    assert set(range(2, LIMIT[group] + 1)) <= set(pi.rounds(1)[0]) and pi.code == 69
    assert "held_lanes" not in pi.detail


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("mode", STOPS)
def test_results_before_a_source_error_are_kept(pi, group, mode):
    pi.groups, pi.mode, pi.bad = [group], mode, {2}
    pi.play(1, 2, 3)
    assert pi.rounds(1) == [[1, 2]] and pi.code == 69
    assert pi.detail["held_lanes"] == {group: {"source": "ReplayError", "response": "www_career_response_shape", "garbled": "KeyError"}[mode]}
    assert set(pi.queue()["waiting"]) == {"A-2", "A-3"} and "A-1" in pi.queue()["verified"]


@pytest.mark.parametrize("group", GROUPS)
def test_a_game_leaves_no_trace_in_the_queue_once_it_is_done(pi, group):
    pi.groups, pi.mode, pi.bad = [group], "held", {1, 2, 3}
    pi.play(1, 2, 3)
    pi.rounds(3)
    assert set(pi.queue()["tried"]) == set(pi.queue()["waiting"]) == {"A-1", "A-2", "A-3"}
    pi.bad = set()
    pi.rounds(3, start=4)
    assert pi.queue()["waiting"] == {} and pi.queue()["tried"] == []


def test_a_game_filled_by_someone_else_leaves_the_queue_without_being_sent(pi):
    pi.mode, pi.bad = "held", {1}
    pi.play(1)
    pi.rounds(1)
    _fill(1)
    assert pi.rounds(1, start=2) == [[]] and pi.code == 0
    assert pi.queue()["waiting"] == {} and pi.queue()["tried"] == []


@pytest.mark.parametrize("group", GROUPS)
def test_order_survives_a_run_that_dies_midway(pi, monkeypatch, group):
    """第一場讓整個程序中斷：記過才送，所以下一輪從別場開始；第一個位置也照樣換人。"""
    pi.groups = [group]
    pi.play(1, 2, 3)

    def die(*args, **_kwargs):
        pi.asked[-1].append(json.loads(args[0])["game"][2])
        raise OSError("killed")
    monkeypatch.setattr(vps_pi_pipeline.broker, "execute", die)
    for start in range(1, 5):
        with pytest.raises(OSError):
            pi.rounds(1, start=start)
    assert pi.asked == [[1], [2], [3], [1]]


@pytest.mark.parametrize("group", GROUPS)
def test_a_problem_before_anything_is_sent_moves_nobody(pi, monkeypatch, group):
    """來源設定錯、授權到期是整輪的事：沒有任何一場被記成送過。"""
    pi.groups = [group]
    pi.play(1, 2, 3)
    pi.settings = ReplayError("source_configuration")
    assert pi.rounds(1) == [[]] and pi.code == 69 and pi.queue()["tried"] == []
    pi.settings = None

    def expired(_expiry):
        raise ValueError("derived_scope_expired")
    monkeypatch.setattr(vps_pi_pipeline, "_still_current", expired)
    assert pi.rounds(1, start=2) == [[]] and pi.detail["held_lanes"] == {group: "derived_scope_expired"}
    assert pi.queue()["tried"] == []


@pytest.mark.parametrize("group", GROUPS)
def test_an_unknown_commit_result_stops_everything(pi, monkeypatch, group):
    pi.groups = [group]
    pi.play(1, 2, 3)

    def lost(first, *_):
        first.retain_lock = True
        raise ValueError("www_receiver_commit_unknown")
    monkeypatch.setattr(vps_pi_pipeline.box, "apply_bound", lost)
    monkeypatch.setattr(vps_pi_pipeline, "_career_apply", lost)
    with pytest.raises(ValueError, match="www_receiver_commit_unknown"):
        pi.rounds(1)
    assert pi.asked == [[1]]


def test_only_pairs_from_the_published_plays_are_ever_sent(pi):
    """失敗隔離沒有放寬授權：送出去的票，球員、對手隊伍、場次都還是由已發布的打席推出。"""
    pi.groups, pi.mode, pi.bad = ["matchups"], "ticket", {1, 3}
    pi.play(1, 2, 3, 4)
    pi.rounds(3)
    assert [ticket["game"] for ticket in pi.tickets] == [[YEAR, "A", 2], [YEAR, "A", 4]]
    assert all(ticket["pairs"] == [{"hitter_acnt": HITTER, "opponent_team_no": "V", "pitcher_acnts": [PITCHER]}]
               for ticket in pi.tickets)
    assert pi.detail["held_games"]["matchups"] == {"A-1": "www_career_pair_authority", "A-3": "www_career_pair_authority"}


def test_weekly_box_requests_take_turns_even_when_the_checked_games_rotate(pi, monkeypatch):
    """每週查的場次會輪換；上次查到還缺、這次沒查到的場次，一樣在隊伍裡。"""
    pi.play(*range(1, 13))
    pi.mode, pi.bad = "source", set(range(1, 11))
    halves = iter([range(1, 7), range(7, 13)] * 20)
    monkeypatch.setattr(vps_pitch_weekly, "execute", lambda *_a, **_k: {
        "state": "reconciled", "games": [{"state": "verified", "game": [YEAR, "A", sno]} for sno in next(halves)], "next_state": {}})
    turns = pi.rounds(24, lane="weekly")
    counted = Counter(sno for turn in turns for sno in turn)
    assert set(counted) == set(range(1, 13)) and counted[11] == counted[12] == 1, turns


def test_weekly_drops_a_queued_game_that_was_filled_meanwhile(pi, monkeypatch):
    """這週沒查到、但早已補好的場次：排到它時重查，不缺就離開隊伍，不送出。"""
    pi.mode, pi.bad = "held", {1}
    pi.play(1, 2)
    checked = iter([[1], [2]])
    monkeypatch.setattr(vps_pitch_weekly, "execute", lambda *_a, **_k: {
        "state": "reconciled", "games": [{"state": "verified", "game": [YEAR, "A", sno]} for sno in next(checked)], "next_state": {}})
    assert pi.rounds(1, lane="weekly") == [[1]]
    _fill(1)
    assert pi.rounds(1, start=2, lane="weekly") == [[2]] and pi.queue("weekly")["waiting"] == {}


@pytest.mark.parametrize("group", GROUPS)
def test_a_closed_league_leaves_the_places_to_the_other_one(pi, group):
    """一軍收官後，隊伍裡一軍的舊名稱不送、不占名額，也不會擋住二軍。"""
    state = {"waiting": {"A-1": 1, "A-2": 2, "D-1": 3, "D-2": 4}, "tried": ["A-1"]}
    queue = vps_pi_pipeline.Turns(state, lambda: None)
    chosen = queue.pick(lambda name: name, LIMIT[group], vps_season_daily._eligible(YEAR, ["D"]))
    assert [name for name, _ in chosen] == ["D-1", "D-2"] and "A-1" in state["waiting"]


@pytest.mark.parametrize("seed", range(40))
def test_waiting_is_bounded_for_any_mix_of_failures(seed):
    """任意到來順序、任意壞場、任意一點停掉：每一場能送的，最多等「入隊時前面能送的人數＋1」輪。"""
    pick = random.Random(seed)
    state, broken, bound = {}, set(), {}
    for turn in range(150):
        queue = vps_pi_pipeline.Turns(state, lambda: None)
        if turn < 100:
            arrived = {f"{pick.choice('AD')}-{pick.randrange(1, 400)}" for _ in range(pick.randrange(4))} - {*state["waiting"]}
            broken |= {name for name in arrived if pick.random() < 0.3}
            queue.wait(arrived)
        line = [name for name in sorted(state["waiting"], key=state["waiting"].get) if name not in broken]
        for ahead, name in enumerate(line):
            assert turn <= bound.setdefault(name, turn + ahead), name
        picked = [name for name, _ in queue.pick(lambda name: None if name in broken else name, pick.choice((1, 2, 3)))]
        assert len(set(picked)) == len(picked) and picked[:1] == line[:1]
        for name in picked[:pick.randrange(1, 4)]:             # 來源在第幾場停掉都有可能
            queue.sent(name)
            del bound[name]
            if pick.random() < 0.4:
                queue.done(name)
        state = json.loads(json.dumps(state))
    assert set(state["tried"]) <= set(state["waiting"])


@pytest.mark.parametrize("limit", [2, 3])
def test_other_places_alternate_between_new_games_and_earlier_failures(limit):
    """第一個位置給等最久的，其餘在兩組間輪流：舊的失敗場次再多，新場次當輪就有位置。"""
    state = {"waiting": {f"A-{sno}": sno for sno in range(1, 41)}, "tried": [f"A-{sno}" for sno in range(1, 41)]}
    queue = vps_pi_pipeline.Turns(state, lambda: None)
    queue.wait(["A-50", "A-51"])
    assert [name for name, _ in queue.pick(lambda name: name, limit)] == ["A-1", "A-50", "A-2"][:limit]


def test_weekly_pitches_move_past_a_game_the_source_never_answers(host, monkeypatch):  # noqa: F811
    with db.conn() as c:
        for sno in (1, 2, 3):
            _played(c, "A", sno, FIRST)
    asked = []

    def observe(_source):
        def fetch(game_id):
            asked[-1].append(int(game_id.rsplit("-", 1)[1]))
            raise httpx.ConnectError("down")
        return fetch
    monkeypatch.setattr(vps_pitch_weekly, "stats_observer", observe)
    monkeypatch.setattr(vps_pitch_weekly, "reconcile_game", lambda _c, game, *, observe, **_k: (
        observe(f"{YEAR}-A-{game[2]}") if observe else {"state": "pending", "reason": "vps_pitch_source_absent", "game": list(game)}))
    policy = host.policy
    monkeypatch.setattr(host, "policy", lambda: {**policy(), "daily": []})
    for week in range(3):
        asked.append([])
        host.clock.at = _at(4, 2 + week)
        host.run("weekly")
    assert sorted(sno for turn in asked for sno in turn) == [1, 2, 3], asked


def test_one_game_that_cannot_be_built_does_not_stop_the_rest(monkeypatch):
    """打席逐場建；第一場每天都失敗時，後面的場次仍要建，錯誤照樣往上報。"""
    built = []

    @contextmanager
    def conn():
        yield SimpleNamespace(cursor=lambda **_: None, execute=lambda *_: None, commit=lambda: None)
    monkeypatch.setattr(vps_derived, "conn", conn)
    monkeypatch.setattr(vps_derived, "pa_basis", lambda _cur, key, **_: "sha")
    monkeypatch.setattr(vps_derived.pa_build, "lock_game_for_build", lambda *_: None)

    def build(_cur, _year, _kind, sno):
        built.append(sno)
        return SimpleNamespace(action="skip_no_events" if sno == 1 else "publish", build_state="published")
    monkeypatch.setattr(vps_derived.pa_build, "build_game", build)
    run = SimpleNamespace(detail={}, retain_lock=False)
    with pytest.raises(ValueError, match="derived_pa_no_events"):
        vps_derived._pa(run, YEAR, {"A-1": "sha", "A-2": "sha"})
    assert built == [1, 2] and list(run.detail["pa_results"]) == ["A-2"]
