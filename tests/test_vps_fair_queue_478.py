"""#478：官網 box 補件與對戰每輪只處理兩、三場；前面幾場一直失敗時，後面的場次仍要輪得到。

以真的每日／每週流程連跑多輪，記錄實際送出的場次順序；只有 Pi 來源的回覆與寫入是替身。
需要 ``CPBL_ISOLATED_TEST_DSN``；球員與比分都是假值。
"""

from __future__ import annotations

import json
from collections import Counter
from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import httpx
import pytest

from cpbl import db
from cpbl.ingest import pi_www_residual, vps_derived, vps_pi_pipeline, vps_pitch_weekly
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


class Pi:
    """記下每一輪實際送出的場次。``bad`` 內的場次照 ``mode`` 失敗。"""

    def __init__(self, host, monkeypatch, mode):  # noqa: F811
        self.host, self.mode, self.bad, self.asked, self.receipts = host, mode, set(), [], 0
        policy = host.policy
        self.groups = ["www"]
        monkeypatch.setattr(host, "policy", lambda: {**policy(), "daily": self.groups, "allow_www": True,
                                                     "career_base_sha256": None})

        @contextmanager
        def source(*_):
            yield SimpleNamespace(session=lambda: None)

        def execute(raw, _digest, _session, *, task):
            game = json.loads(raw)["game"]
            self.asked[-1].append(game[2])
            if self.mode == "error" and game[2] in self.bad:
                raise ValueError("www_broker_refused")
            self.receipts += 1
            return {"broker_proof": {"manifest_id": "x", "manifest_sha256": "0" * 64, "index_sha256": f"{self.receipts:064x}",
                                     "raw_batch_waited": True, "raw_batch_rc": 0}}

        def apply_box(execution, bound, _digest, _data):
            execution.detail["www_result"] = {}
            if bound["game"][2] in self.bad:
                return 69
            _fill(bound["game"][2])
            return 0

        def apply_career(_run, ticket, _digest, _packet):
            return {"changed": 0, "held": int(ticket["game"][2] in self.bad), "unobserved_pairs": 0}

        def ticket(_c, game, start, end):
            return {"game": list(game), "start": start.isoformat(), "end": end.isoformat(), "pairs": []}, f"build-{game[2]}"

        monkeypatch.setattr(vps_pi_pipeline, "job_source", source)
        monkeypatch.setattr(vps_pi_pipeline.broker, "execute", execute)
        monkeypatch.setattr(vps_pi_pipeline.box, "apply_bound", apply_box)
        monkeypatch.setattr(vps_pi_pipeline, "_career_apply", apply_career)
        monkeypatch.setattr(vps_pi_pipeline, "_career_ticket", ticket)

    def play(self, *numbers, day=FIRST):
        with db.conn() as c:
            for sno in numbers:
                _played(c, "A", sno, day)

    def rounds(self, count, *, start=1, lane="daily", before=lambda _: None):
        first = len(self.asked)
        for offset in range(count):
            when = FIRST + timedelta(days=(start + offset) * (7 if lane == "weekly" else 1))
            before(when)
            self.host.clock.at = _at(when.month, when.day)
            self.asked.append([])
            self.host.run(lane)
        return self.asked[first:]


@pytest.fixture(params=["error", "held"])
def pi(host, monkeypatch, request):  # noqa: F811
    return Pi(host, monkeypatch, request.param)


@pytest.mark.parametrize("group", ["www", "matchups"])
def test_later_games_get_their_turn_while_the_first_ones_keep_failing(pi, group):
    pi.groups = [group]
    pi.play(*range(1, 8))
    pi.bad = {1, 2, 3, 4, 5}
    turns = pi.rounds(12)
    limit = 2 if group == "www" else 3
    assert all(0 < len(turn) <= limit for turn in turns)
    counted = Counter(sno for turn in turns for sno in turn)
    assert set(counted) == set(range(1, 8)), turns
    assert counted[6] == counted[7] == 1                                     # 補好的不再送
    failing = [counted[sno] for sno in pi.bad]
    assert min(failing) >= 1 and max(failing) - min(failing) <= 1, turns     # 一直失敗的也輪流，不是只試前幾場


@pytest.mark.parametrize("pi", ["held"], indirect=True)          # 來源直接報錯時同一輪不再送下一場，看不出各半
@pytest.mark.parametrize("group", ["www", "matchups"])
def test_old_failures_and_new_games_share_every_round(pi, group):
    """每天都有新的場次要補時，舊的失敗場次不會被擠掉；反過來也一樣。"""
    pi.groups = [group]
    pi.play(1, 2, 3)
    pi.bad = {1, 2, 3}
    pi.rounds(3)
    fresh = iter(range(10, 40))
    turns = pi.rounds(9, start=4, before=lambda day: pi.play(next(fresh), next(fresh), next(fresh), day=day - timedelta(days=1)))
    counted = Counter(sno for turn in turns for sno in turn)
    assert [counted[sno] for sno in (1, 2, 3)] == [3, 3, 3], turns
    served = [sno for turn in turns for sno in turn if sno >= 10]
    assert served == sorted(served) and len(served) == (9 if group == "www" else 18)


def test_order_survives_a_run_that_dies_midway(pi, monkeypatch):
    """第一場讓整個程序中斷：記過才送，所以下一輪從別場開始。"""
    pi.play(1, 2, 3)

    def die(*_args, **_kwargs):
        pi.asked[-1].append(json.loads(_args[0])["game"][2])
        raise RuntimeError("killed")
    monkeypatch.setattr(vps_pi_pipeline.broker, "execute", die)
    for start in (1, 2, 3):
        with pytest.raises(RuntimeError):
            pi.rounds(1, start=start)
    assert sorted(sno for turn in pi.asked for sno in turn) == [1, 2, 3]


def test_weekly_box_requests_take_turns_too(pi, monkeypatch):
    pi.play(*range(1, 8))
    pi.bad = {1, 2, 3, 4, 5}
    games = [{"state": "verified", "game": [YEAR, "A", sno]} for sno in range(1, 8)]
    monkeypatch.setattr(vps_pitch_weekly, "execute",
                        lambda *_a, **_k: {"state": "reconciled", "games": games, "next_state": {}})
    turns = pi.rounds(12, lane="weekly")
    counted = Counter(sno for turn in turns for sno in turn)
    assert set(counted) == set(range(1, 8)) and counted[6] == counted[7] == 1, turns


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
