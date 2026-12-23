"""#478：官網 box 補件與對戰每輪只處理兩、三場；前面幾場一直失敗時，後面的場次仍要輪得到。

以真的每日／每週流程連跑多輪，記錄實際送出的場次順序。選場、製票、票的檢查都是真的；清單、額度與收條也是真的；只有 Pi 的回覆與最後寫入是替身。
需要 ``CPBL_ISOLATED_TEST_DSN``；球員與比分都是假值。
"""

from __future__ import annotations

import json
import os
import random
import re
import stat
from collections import Counter
from contextlib import contextmanager, nullcontext, suppress
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from psycopg import DataError

from cpbl import db
from cpbl.ingest import (
    _job_source,
    pi_www_residual,
    pi_www_scoped_broker,
    vps_derived,
    vps_pi_pipeline,
    vps_pitch_weekly,
    vps_season_daily,
    vps_www_residual,
    www_fetch,
)
from cpbl.ingest._replay import ReplayError
from tests import test_vps_splits_correction_478 as season_data
from tests.season_clock_478 import Clock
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


def _published_plate(c, sno, pitcher, hitters):
    """已發布的打席，對戰的票只從這裡來；每位打者一個事件。"""
    build = c.execute("SELECT build_id FROM cpbl.game_recap_builds WHERE (year, kind_code, game_sno) = (%s, 'A', %s) "
                      "AND state = 'published'", (YEAR, sno)).fetchone()[0]
    c.execute("DELETE FROM cpbl.game_livelog WHERE (year, kind_code, game_sno) = (%s, 'A', %s)", (YEAR, sno))
    row = c.execute("INSERT INTO cpbl.game_plate_appearances (pa_id, build_id, year, kind_code, game_sno, pa_index, start_event_no, "
                    "event_order_version, state) VALUES (gen_random_uuid(), %s, %s, 'A', %s, 0, '1001', 'x', 'ready') "
                    "RETURNING pa_row_id, pa_id", (build, YEAR, sno)).fetchone()
    for at in range(hitters):
        event = f"1{at + 1:03d}"
        season_data._insert(c, "game_livelog", year=YEAR, kind_code="A", game_sno=sno, main_event_no=event, inning_seq=1,
                            visiting_home_type="2", hitter_acnt=f"T{at:09d}" if at else HITTER, pitcher_acnt=pitcher)
        season_data._insert(c, "game_pa_events", pa_row_id=row[0], pa_id=row[1], year=YEAR, kind_code="A", game_sno=sno, event_no=event,
                            event_position=at, event_fingerprint="x")


SECONDS = 1.2     # 官網一次操作的時間；清單規定每次至少隔一秒


class Pi:
    """Pi 那一端的替身：看到清單檔就送回一包回應。``bad`` 內的場次在 ``mode`` 那一點失敗。

    清單怎麼產生、額度（次數、秒數）、收條與回應的核對都是真的；``asked`` 只記真的匯出清單、向官網送出的場次。
    """

    def __init__(self, host, monkeypatch, folder):  # noqa: F811
        self.host, self.mode, self.bad, self.asked = host, "source", set(), []
        self.groups, self.operations, self.before_matchups = ["www"], [], 0
        self.tickets, self.seen, self.ticket = [], set(), None
        self.requests, self.inbox = folder / "requests", folder / "inbox"
        self.requests.mkdir()
        self.requests.chmod(0o2750)
        (self.inbox / "incoming").mkdir(parents=True)
        native = Path.stat

        def linux_stat(path, *args, **kwargs):                # macOS 的暫存目錄不保留 setgid
            found = native(path, *args, **kwargs)
            return os.stat_result([found[0] | stat.S_ISGID, *list(found)[1:]]) if path == self.requests else found
        monkeypatch.setattr(Path, "stat", linux_stat)
        overlay = (Path(__file__).parents[1] / "ops/vps/season-lane/compose.season-pi-source.yml").read_text()
        for name in ("CPBL_JOBS_SOURCE_MAX_OPERATIONS", "CPBL_JOBS_SOURCE_MAX_SECONDS"):
            monkeypatch.setenv(name, re.search(rf'{name}: "(\d+)"', overlay)[1])       # 正式的額度
        monkeypatch.setenv("CPBL_JOBS_REQUESTS_ROOT", str(self.requests))
        monkeypatch.setenv("CPBL_JOBS_INBOX_ROOT", str(self.inbox))
        clock = SimpleNamespace(monotonic=lambda: host.clock.at.timestamp(), sleep=self.wait)
        for module in (_job_source, pi_www_scoped_broker):
            monkeypatch.setattr(module, "time", clock)
        for module in (_job_source, pi_www_scoped_broker, vps_pi_pipeline, vps_derived):
            monkeypatch.setattr(module, "datetime", host.clock.python())
        policy = host.policy
        monkeypatch.setattr(host, "policy", lambda: {**policy(), "daily": self.groups, "allow_www": True,
                                                     "career_base_sha256": None})
        execute, rows = pi_www_scoped_broker.execute, pi_www_scoped_broker._career_rows
        project = pi_www_residual.project_verified

        def receipt(raw, *args, **kwargs):
            self.ticket = json.loads(raw)
            packet = execute(raw, *args, **kwargs)
            if self.fails(packet["game"], "receipt"):
                packet["broker_proof"]["raw_batch_rc"] = 1
            return packet

        def garble(run):
            def parse(ticket, *args):
                if self.fails(ticket["game"], "garbled"):
                    raise KeyError("PitcherAcnt")
                return run(ticket, *args)
            return parse

        def apply_box(execution, bound, _digest, _data):
            if self.fails(bound["game"], "writer"):
                raise ValueError("www_receiver_reference_changed")
            if self.fails(bound["game"], "values"):
                raise DataError("value too long")
            execution.detail["www_result"] = {}
            if self.fails(bound["game"], "held"):
                return 69
            _fill(bound["game"][2])
            return 0

        def apply_career(_run, ticket, _digest, _packet):
            if self.fails(ticket["game"], "writer"):
                raise ValueError("www_receiver_career_reference_changed")
            if self.fails(ticket["game"], "values"):
                raise DataError("value too long")
            return {"changed": 0, "held": int(self.fails(ticket["game"], "held")), "unobserved_pairs": 0}

        capture, basis = vps_www_residual.capture_reference, vps_pi_pipeline._career_basis

        def reference(c, ticket):
            if self.fails(ticket["game"], "ticket"):
                raise ValueError("www_receiver_reference_unreadable")
            if self.fails(ticket["game"], "shape"):
                raise TypeError("unreadable")
            return capture(c, ticket)

        def career_reference(c, ticket):
            if self.fails(ticket["game"], "reference"):
                raise ValueError("www_receiver_career_reference_unreadable")
            return basis(c, ticket)

        career = vps_pi_pipeline.run_career

        def later(*args, **kwargs):                            # 對戰之前的其他組已經用掉的時間
            host.clock.at += timedelta(seconds=self.before_matchups)
            return career(*args, **kwargs)

        monkeypatch.setattr(pi_www_scoped_broker, "execute", receipt)
        monkeypatch.setattr(pi_www_scoped_broker, "_career_rows", garble(rows))
        monkeypatch.setattr(pi_www_residual, "project_verified", garble(project))
        monkeypatch.setattr(vps_pi_pipeline.box, "apply_bound", apply_box)
        monkeypatch.setattr(vps_pi_pipeline, "_career_apply", apply_career)
        monkeypatch.setattr(vps_www_residual, "capture_reference", reference)
        monkeypatch.setattr(vps_pi_pipeline, "_career_basis", career_reference)
        monkeypatch.setattr(vps_pi_pipeline, "run_career", later)

    def fails(self, game, mode):
        return self.mode == mode and game[2] in self.bad

    def wait(self, seconds):
        """等收條的那段時間：第一次看到新的清單就送出並交付；來源不回應時，時間照樣過去。"""
        self.host.clock.at += timedelta(seconds=seconds)
        raw = max(self.requests.glob("*.json"), key=lambda path: path.stat().st_mtime_ns).read_bytes()
        manifest = www_fetch.parse_manifest(raw)
        game = self.ticket["game"]
        if manifest["manifest_id"] not in self.seen:
            self.seen.add(manifest["manifest_id"])
            self.tickets.append(self.ticket)
            self.asked[-1].append(game[2])
            self.operations[-1] += len(manifest["requests"])
        if self.fails(game, "source"):
            return
        self.host.clock.at += timedelta(seconds=SECONDS * len(manifest["requests"]))
        broken = self.fails(game, "response")

        class Driver:
            def page(self, *_):
                return None, ('<input name="__RequestVerificationToken" value="hidden">'
                              "getFightingScore: function() { RequestVerificationToken: 'score' }")

            def post(self, *_):
                return 200, json.dumps({"Success": not broken, "FightingScore": "[]"})

            def observation(self):
                return {}

            def close(self):
                pass

        start = datetime.fromisoformat(manifest["window"]["start"])
        www_fetch.run(raw, self.inbox / "incoming", driver_factory=Driver, now=lambda: start, sleep=lambda _: None)
        bundle = self.inbox / "incoming" / manifest["manifest_id"]
        (bundle / "delivery.json").write_text(json.dumps({
            "manifest_id": manifest["manifest_id"], "manifest_sha256": www_fetch.digest(raw), "raw_batch_rc": 0, "raw_batch_waited": True,
            "index_sha256": www_fetch.digest((bundle / "index.json").read_bytes())}))

    def play(self, *numbers, day=FIRST, hitters=1):
        with db.conn() as c:
            for sno in numbers:
                _played(c, "A", sno, day)
                wrong = sno in self.bad and self.groups == ["matchups"]
                # 真的資料錯：投手代碼不合格式，或主客隊同一隊；製票時由授權檢查擋下
                _published_plate(c, sno, "P9" if wrong and self.mode == "ticket" else PITCHER, hitters)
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
            self.operations.append(0)
            self.code, self.detail = self.host.run(lane)
        return self.asked[first:]

    def queue(self, lane="daily"):
        return self.host.files()[f"vps-season-{lane}-{YEAR}.json"]["www_queue" if self.groups == ["www"] else "career_queue"]


@pytest.fixture
def pi(host, monkeypatch, tmp_path_factory):  # noqa: F811
    return Pi(host, monkeypatch, tmp_path_factory.mktemp("pi"))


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
        assert arrivals == "bad" or served == list(range(10, 34))            # 沒送出去的不占名額，新的當輪就送完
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
    assert pi.detail["held_lanes"] == {group: {
        "source": "ReplayError", "garbled": "KeyError",
        "response": "www_residual_source_shape" if group == "www" else "www_career_response_shape"}[mode]}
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

    def die(_seconds):
        pi.asked[-1].append(pi.ticket["game"][2])
        raise SystemExit("killed")
    monkeypatch.setattr(_job_source.time, "sleep", die)
    for start in range(1, 5):
        with pytest.raises(SystemExit):
            pi.rounds(1, start=start)
    assert pi.asked == [[1], [2], [3], [1]]


# ── 額度：每輪 90 次操作、210 秒；對戰一場＝每位打者 2 次，正常 40～54 次 ─────────────────────────

def test_a_game_the_budget_cannot_cover_keeps_its_place(pi):
    """審核反例：兩場各 48 次操作，第一場送得出去但永遠補不齊。第二場放不下時沒有送出，就不能算送過。"""
    pi.groups, pi.mode, pi.bad = ["matchups"], "held", {1}
    pi.play(1, 2, hitters=24)
    assert pi.rounds(4) == [[1], [2], [1], [1]]
    assert max(pi.operations) <= 90 and set(pi.queue()["waiting"]) == {"A-1"}


@pytest.mark.parametrize("mode", ["source", "held", "writer"])
def test_real_game_sizes_all_get_sent(pi, mode):
    """大小不一、壞的也不少：真的送出的次數平均分給每一場，一輪不超過額度。"""
    pi.groups, pi.mode, pi.bad = ["matchups"], mode, {1, 2, 4, 6}
    for sno, hitters in enumerate((21, 27, 20, 24, 22, 23, 25, 21), 1):
        pi.play(sno, hitters=hitters)
    turns = pi.rounds(16)
    counted = Counter(sno for turn in turns for sno in turn)
    assert set(counted) == set(range(1, 9)) and all(turns), turns
    assert all(counted[sno] == 1 for sno in (3, 5, 7, 8)) and max(pi.operations) <= 90
    failing = [counted[sno] for sno in pi.bad]
    assert min(failing) >= 2 and max(failing) - min(failing) <= 2, turns


def test_a_game_larger_than_a_whole_round_is_reported_and_blocks_nobody(pi):
    """46 位打者要 92 次操作，任何一輪都送不出去：留在隊伍、每輪回報，但不占位置。"""
    pi.groups, pi.mode = ["matchups"], "held"
    pi.play(1, hitters=46)
    pi.play(2, 3, hitters=22)
    assert pi.rounds(2) == [[2, 3], []] and pi.code == 69
    assert pi.detail["held_games"] == {"matchups": {"A-1": "www_source_budget_per_game"}}
    assert pi.queue()["waiting"] == {"A-1": 1} and pi.queue()["tried"] == []


@pytest.mark.parametrize("left", [-1, 5, 10, 40], ids=lambda left: f"{left}s-left")
def test_time_used_by_other_groups_moves_nobody(pi, left):
    """整輪十分鐘是共用的。剩下的時間連清單規定的間隔都不夠（48 次至少 47 秒、另留 10 秒收尾）就不送，下一輪從同一場開始。"""
    pi.groups, pi.before_matchups = ["matchups"], 600 - left
    pi.play(1, 2, hitters=24)
    pi.mode, pi.bad = "held", {1, 2}
    assert pi.rounds(3) == [[], [], []] and pi.code == 69 and list(pi.detail["held_lanes"]) == ["matchups"]
    assert pi.queue()["tried"] == [] and pi.queue()["waiting"] == {"A-1": 1, "A-2": 2}
    pi.before_matchups = 0
    assert pi.rounds(3, start=4) == [[1], [2], [1]]


def test_the_first_place_is_not_lost_to_a_slow_day(pi):
    """第二場排得進名額，但第一場把時間用完了：第二場保留順位，下一輪就是第一個。"""
    pi.groups, pi.before_matchups = ["matchups"], 600 - 70
    pi.play(1, 2, 3, hitters=20)
    pi.mode, pi.bad = "held", {1, 2, 3}
    assert pi.rounds(4) == [[1], [2], [3], [1]]


@pytest.mark.parametrize("group", GROUPS)
@pytest.mark.parametrize("at", ["before-export", "after-export"])
def test_a_run_that_always_dies_on_one_game_reaches_the_others(pi, monkeypatch, group, at):
    """程序每次都死在 A-1（匯出清單之前或之後）：下一輪換別場，A-1 不會一直占著第一個位置。"""
    pi.groups = [group]
    pi.play(1, 2, 3)
    execute, wait = pi_www_scoped_broker.execute, _job_source.time.sleep

    def die(raw, *args, **kwargs):
        if at == "before-export" and json.loads(raw)["game"][2] == 1:
            raise SystemExit("killed")
        return execute(raw, *args, **kwargs)

    def die_waiting(seconds):
        if at == "after-export" and pi.ticket["game"][2] == 1:
            raise SystemExit("killed")
        wait(seconds)
    monkeypatch.setattr(pi_www_scoped_broker, "execute", die)
    monkeypatch.setattr(_job_source.time, "sleep", die_waiting)
    for start in range(1, 5):
        with suppress(SystemExit):
            pi.rounds(1, start=start)
    assert {sno for turn in pi.asked for sno in turn} >= {2, 3}


@pytest.mark.parametrize("group", GROUPS)
def test_a_local_failure_that_is_not_the_budget_does_not_hold_the_first_place(pi, monkeypatch, group):
    """清單寫不出去、但額度還夠：不是額度的問題，再試也一樣，換別場先。"""
    pi.groups = [group]
    pi.play(1, 2)
    parse = www_fetch.parse_manifest

    def broken(raw):
        if pi.ticket["game"][2] == 1:
            raise www_fetch.ManifestError("invalid_operation")
        return parse(raw)
    monkeypatch.setattr(www_fetch, "parse_manifest", broken)
    assert pi.rounds(2) == [[], [2]]


def test_a_game_whose_reference_cannot_be_read_keeps_its_place(pi):
    """對照值讀不出來就沒有送出：順位與號碼不變，也不算送過；別場照送。"""
    pi.groups, pi.mode, pi.bad = ["matchups"], "reference", {1}
    pi.play(1, 2)
    assert pi.rounds(1) == [[2]] and pi.queue()["waiting"] == {"A-1": 1} and pi.queue()["tried"] == []
    pi.bad = set()
    pi.play(3, day=FIRST + timedelta(days=1))
    assert pi.rounds(1, start=2) == [[1, 3]]


@pytest.mark.parametrize(("count", "remaining", "allowed"), [
    (1, 10.0, False), (1, 10.1, True), (90, 200.0, True), (91, 200.0, False), (90, 5.0, False)])
def test_the_source_budget_rule_itself(count, remaining, allowed):
    """送出前先看的與匯出前擋下的是同一條規則：次數不超過上限，而且要留 10 秒收尾。"""
    session = Budget(Clock(_at(4, 1)), [], None)
    assert session.room(count, remaining) is allowed


@pytest.mark.parametrize("group", GROUPS)
def test_a_problem_before_anything_is_sent_moves_nobody(pi, monkeypatch, group):
    """來源設定錯、授權到期是整輪的事：沒有任何一場被記成送過。"""
    pi.groups = [group]
    pi.play(1, 2, 3)
    monkeypatch.setenv("CPBL_JOBS_SOURCE_MAX_SECONDS", "1")
    assert pi.rounds(1) == [[]] and pi.code == 69 and pi.queue()["tried"] == []
    monkeypatch.setenv("CPBL_JOBS_SOURCE_MAX_SECONDS", "210")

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


def test_a_closed_league_leaves_the_places_to_the_other_one():
    """一軍收官後，隊伍裡一軍的舊名稱不送、不占名額，也不會擋住二軍。"""
    state = {"waiting": {"A-1": 1, "A-2": 2, "D-1": 3, "D-2": 4}, "tried": ["A-1"]}
    queue, eligible = vps_pi_pipeline.Turns(state, lambda: None), vps_season_daily._eligible(YEAR, ["D"])
    assert [queue.next(eligible) for _ in range(3)] == ["D-1", "D-2", None] and "A-1" in state["waiting"]


class Budget(_job_source.SourceSession):
    """只換掉傳輸：次數、秒數與夠不夠送的判斷都是正式的那一份。"""

    def __init__(self, clock, sent, die):
        self.clock, self.sent, self.die = clock, sent, die
        self.max_ops, self.budget, self.operations, self.short = 90, 210.0, 0, False
        self.deadline = clock.at.timestamp() + self.budget

    def _fetch(self, requests, on_export=None):
        remaining = self.deadline - self.clock.at.timestamp()
        self.short = not self.room(len(requests), remaining)
        assert not self.short                                                # 送出前就該看出來，不該走到這裡才發現
        if self.die == "before":
            raise SystemExit
        if self.die == "local":
            raise ReplayError("source_batch_failed")
        self.operations += len(requests)
        on_export()
        self.sent.append(len(requests))
        assert (len(requests) - 1) * 1.0 <= remaining - 10 and self.operations <= 90
        self.clock.at += timedelta(seconds=len(requests) * 1.2)
        if self.die == "after":
            raise SystemExit
        if self.die == "source":
            raise ReplayError("source_batch_failed")


@pytest.mark.parametrize("seed", range(60))
def test_waiting_is_bounded_for_any_mix_of_failures(monkeypatch, tmp_path, seed):
    """任意到來順序、大小、壞場、剩餘時間與停掉的位置，只算真的匯出的清單：

    額度夠送最久那一場的輪次，第一個送的一定是它；不夠的輪次，誰都不送、誰的順位都不變。
    所以每一場最多等「入隊時前面能送的人數」個這樣的輪次。
    """
    pick = random.Random(seed)
    clock = Clock(_at(4, 1))
    for module in (pi_www_scoped_broker, vps_pi_pipeline, vps_derived):
        monkeypatch.setattr(module, "datetime", clock.python())
    monkeypatch.setattr(pi_www_scoped_broker, "time", SimpleNamespace(monotonic=lambda: clock.at.timestamp()))
    state, broken, size, bound, real = {}, set(), {}, {}, 0
    monkeypatch.setattr(pi_www_scoped_broker, "operations", lambda raw, _digest, task: size[json.loads(raw)["name"]])

    def execute(raw, _digest, session, *, task, on_export):
        name = json.loads(raw)["name"]
        order.append(name)
        session._fetch([None] * size[name], on_export)
        return {"name": name}
    monkeypatch.setattr(pi_www_scoped_broker, "execute", execute)
    monkeypatch.setattr(vps_pi_pipeline, "_exact_receipt", lambda packet: packet)
    monkeypatch.setattr(vps_pi_pipeline, "_unseen", lambda *_: "x")

    for turn in range(150):
        saved = []
        queue = vps_pi_pipeline.Turns(state, lambda: saved.append(json.dumps(state)))
        if turn < 100:
            arrived = {f"{pick.choice('AD')}-{pick.randrange(1, 400)}" for _ in range(pick.randrange(4))} - {*state["waiting"]}
            broken |= {name for name in arrived if pick.random() < 0.2}
            size |= {name: pick.choice((2, 38, 44, 46, 50, 54, 91, 120)) for name in arrived}
            queue.wait(arrived)
        left = pick.choice((600, 600, 600, 150, 60, 45, 20, 5))
        expiry = clock.at + timedelta(seconds=left)
        line = [name for name in sorted(state["waiting"], key=state["waiting"].get) if name not in broken and size[name] <= 90]
        enough = bool(line) and size[line[0]] - 1 <= left - 10
        for ahead, name in enumerate(line):
            assert real <= bound.setdefault(name, real + ahead), name
        before, order, sent = dict(state["waiting"]), [], []
        session = Budget(clock, sent, pick.choice((None,) * 6 + ("before", "after", "local", "source")))
        monkeypatch.setattr(vps_pi_pipeline, "job_source", lambda *_: nullcontext(SimpleNamespace(session=lambda s=session: s)))
        run = SimpleNamespace(root=tmp_path, detail={}, retain_lock=False, accepted_www_receipts=set())
        died = False
        try:
            results = vps_pi_pipeline._send(
                run, "matchups", "scrape-daily", "career_matchup", pick.choice((1, 2, 3)), expiry, queue, lambda _: True,
                lambda name: None if name in broken else {"name": name, "end": expiry.isoformat()}, lambda ticket: ticket,
                lambda *_: {})
        except SystemExit:
            died, results = True, {}
        assert order[:1] == (line[:1] if enough else []) and len(set(order)) == len(order)
        untouched = {name for name in before if name not in order}
        assert all(state["waiting"][name] == before[name] for name in untouched)       # 沒送的，順位一律不變
        if not died:
            assert enough or not line or run.detail["held_lanes"] or size[line[0]] > 90
        real += enough
        for name in order:
            bound.pop(name)
        for name in results:
            if pick.random() < 0.4:
                queue.done(name)
        state = json.loads(saved[-1] if died else json.dumps(state))                   # 死掉時只剩最後一次存檔
        if died and session.die == "before":
            assert state["trying"] == order[-1]
        clock.at += timedelta(days=1)
    assert set(state["tried"]) <= set(state["waiting"])


@pytest.mark.parametrize("limit", [2, 3])
def test_other_places_alternate_between_new_games_and_earlier_failures(limit):
    """第一個位置給等最久的，其餘在兩組間輪流：舊的失敗場次再多，新場次當輪就有位置。看過而沒送的不影響輪流。"""
    state = {"waiting": {f"A-{sno}": sno for sno in range(1, 41)}, "tried": [f"A-{sno}" for sno in range(1, 41)]}
    queue = vps_pi_pipeline.Turns(state, lambda: None)
    queue.wait(["A-50", "A-51"])
    sent = []
    while len(sent) < limit:
        name = queue.next(lambda name: name != "A-1")
        if name in ("A-2", "A-50"):                                          # 這兩場現在送不了
            continue
        queue.sent(name)
        sent.append(name)
    assert sent == ["A-3", "A-51", "A-4"][:limit]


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
