"""#478：生涯分項基底跨年結轉——判定、定點修正、寫入與「未結轉就拒絕寫」的防護。

情境用記憶體庫（``Store``）跑完整流程，球員代號與數字皆為假值；失敗時由 ``attempt`` 還原，等同交易回滾。
檔尾的 PostgreSQL 測試需要 ``CPBL_ISOLATED_TEST_DSN``（未設即 skip；CI 提供），驗 SQL 與真正的重算函式。
"""

from __future__ import annotations

import copy
import io
import json
import os
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import psycopg
import pytest
from psycopg_pool import ConnectionPool

from cpbl import db
from cpbl.ingest import career_rollover as cr
from cpbl.ingest import splits_calc, vps_season_splits

BAT, PIT = splits_calc._BSCB_COLS, splits_calc._PSCB_COLS
OLD = datetime(2026, 8, 22, 2, 19, tzinfo=UTC)
NEW = datetime(2026, 10, 29, 9, 58, tzinfo=UTC)
CLOSED = frozenset({"major", "farm"})
AUGUST = ("8", 8, "八月")
PINNED = ("F1", "F2", "F3", "F4")


def bat(pa, **more):
    values = {"plate_appearances": pa, "at_bats": pa, **more}
    return tuple(values.get(col, 0) for col in BAT)


def pit(outs, **more):
    values = {"inning_pitched_div3": outs, "plate_appearances": outs, **more}
    return tuple(values.get(col, 0) for col in PIT)


def add(left, right):
    return tuple(a + b for a, b in zip(left, right, strict=True))


class Store:
    """記憶體版的庫：與 ``PgStore`` 同介面。gamelog 是逐場列重算結果，分項由它建出。"""

    def __init__(self):
        self.base = {"batting": {}, "pitching": {}}
        self.season = {"batting": {}, "pitching": {}}
        self.career = {"batting": {}, "pitching": {}}
        self.stamp = {}
        self.gamelog = {(side, kind): {} for side in self.base for kind in "AD"}
        self.later, self.frozen, self.writes = 0, "ce", []

    def seed(self, side, key, base=None, season=None, *, gamelog=True):
        """一個鍵的歷史基底與當季值；生涯＝兩者相加。逐打席群（gamelog=False）不進逐場重算。"""
        kind, acnt, group, _, item = key
        if base is not None:
            self.base[side][key] = base
        if season is not None:
            self.season[side][key] = season
            self.stamp[side, "season", key] = NEW
            if gamelog:
                cols = BAT if side == "batting" else PIT
                self.gamelog[side, kind][acnt, group, item] = Counter(dict(zip(cols, season, strict=True)))
        self.career[side][key] = base if season is None else season if base is None else add(base, season)
        self.stamp[side, "career", key] = NEW

    def stale(self, side, key, value, *, in_career, career_at=NEW):
        """留在當季表、逐場列已經沒有的過期列；``in_career``＝生涯列也是用它算出來的。

        正式資料的那一筆沒有歷史基底：之後的生涯重算不會再寫到它，所以生涯列也停在舊時間（``career_at=OLD``）。
        """
        self.season[side][key] = value
        self.stamp[side, "season", key] = OLD
        if in_career:
            self.career[side][key] = add(self.career[side].get(key, (0,) * len(value)), value)
            self.stamp[side, "career", key] = career_at

    # -- PgStore 介面
    def later_rows(self):
        return self.later

    def state(self):
        rows = [{side: {key: row for key, row in table.items() if key[0] in "AD"} for side, table in part.items()}
                for part in (self.base, self.season, self.career)]
        stamps = {(side, scope): {key: ts for (s, sc, key), ts in self.stamp.items() if (s, sc) == (side, scope)}
                  for side in self.base for scope in ("season", "career")}
        return cr.State(*rows, stamps)

    def recomputed(self):
        return self.gamelog

    def vs_team_batches(self):
        return {}

    def guards(self):
        return {"career": repr(sorted(self.career.items())), "frozen_base": self.frozen}

    def fingerprint(self):
        return repr(sorted(self.base.items()))

    def delete_season(self, side, keys):
        self.writes.append(("delete", side, sorted(keys)))
        for key in keys:
            del self.season[side][key], self.stamp[side, "season", key]
        return len(keys)

    def rebuild_career(self, kind):
        self.writes.append(("rebuild", kind))
        for side in self.career:
            for key in [k for k in self.career[side] if k[0] == kind]:
                del self.career[side][key], self.stamp[side, "career", key]
            for key in {k for k in (*self.base[side], *self.season[side]) if k[0] == kind}:
                parts = [rows[side][key] for rows in (self.base, self.season) if key in rows[side]]
                self.career[side][key] = parts[0] if len(parts) == 1 else add(*parts)
                self.stamp[side, "career", key] = NEW + timedelta(days=60)

    def roll_base(self):
        self.writes.append(("roll",))
        self.base = copy.deepcopy(self.career)


def healthy():
    store = Store()
    for kind in "AD":
        for acnt, history in (("P1", 100), ("P2", None)):  # P2＝今年才出現，沒有歷史基底
            for group, index, item in (("1", 1, "主場"), AUGUST, ("9", 3, "甲球場")):
                store.seed("batting", (kind, acnt, group, index, item), bat(history, hits=30) if history else None,
                           bat(7, hits=2, ground_outs=3))
            store.seed("batting", (kind, acnt, "3", 1, "左投"), bat(40) if history else None, bat(7), gamelog=False)
        store.seed("batting", (kind, "OLD1", "1", 1, "主場"), bat(900, hits=250))  # 退役：只有基底
        for group, index, item in (("1", 1, "主場"), ("4", 1, "先發"), ("9", 8, "八月"), ("10", 3, "甲球場")):
            store.seed("pitching", (kind, "T1", group, index, item), pit(200, earned_runs=9), pit(17, earned_runs=2))
        store.seed("pitching", (kind, "T1", "3", 1, "左打"), pit(0, hits=5), pit(0, hits=1), gamelog=False)
    return store


def with_known_stale_rows():
    """正式庫的已知形狀：二軍打擊「八月」多 4 筆 1 打席，生涯列與基底是對的。"""
    store = healthy()
    for acnt in PINNED:
        store.seed("batting", ("D", acnt, *AUGUST), bat(28))
        store.seed("batting", ("D", acnt, "1", 1, "主場"), bat(28), bat(9))
        store.seed("batting", ("D", acnt, "8", 7, "七月"), None, bat(9))
        store.seed("batting", ("D", acnt, "9", 3, "甲球場"), None, bat(9))
        store.stale("batting", ("D", acnt, *AUGUST), bat(1), in_career=False)
    return store


def attempt(store, action, *args, **kwargs):
    """被拒時還原，如同交易回滾；回傳拒絕原因。"""
    before = copy.deepcopy(store.__dict__)
    with pytest.raises(cr.Refused) as caught:
        action(store, *args, **kwargs)
    changed = {name for name in ("base", "season", "career") if store.__dict__[name] != before[name]}
    store.__dict__.update(before)
    return caught.value, changed


def digest(store):
    return cr.plan(store, 2026, CLOSED)["digest"]


# ------------------------------------------------------------------ 結轉

def test_rollover_moves_career_into_the_base_without_changing_a_single_career_row():
    store = healthy()
    career = copy.deepcopy(store.career)
    report = cr.plan(store, 2026, CLOSED)
    assert report["state"] == "ready" and store.writes == []
    result = cr.apply(store, 2026, CLOSED, report["digest"])
    assert result["state"] == "rolled" and result["career_base_sha256"] == store.fingerprint()
    assert store.base == career == store.career
    assert store.base["pitching"]["A", "T1", "4", 1, "先發"] == pit(217, earned_runs=11)


def test_second_apply_writes_nothing():
    store = healthy()
    expect = digest(store)
    cr.apply(store, 2026, CLOSED, expect)
    base, store.writes = copy.deepcopy(store.base), []
    for value in (expect, "0" * 64):
        assert cr.apply(store, 2026, CLOSED, value)["state"] == "already_rolled"
    assert cr.plan(store, 2026, CLOSED)["state"] == "already_rolled"
    assert store.writes == [] and store.base == base


def test_wrong_innings_conversion_is_caught_before_commit():
    """生涯列拆成整數局與餘出局，基底存總出局數；換算漏乘 3 時核對必須失敗並回滾。"""
    store = healthy()

    def broken():
        store.base = copy.deepcopy(store.career)
        slot = PIT.index("inning_pitched_div3")
        for key, row in store.base["pitching"].items():
            store.base["pitching"][key] = (*row[:slot], row[slot] // 3 + row[slot] % 3, *row[slot + 1:])

    store.roll_base = broken
    refused, _ = attempt(store, cr.apply, 2026, CLOSED, digest(store))
    assert refused.reason == "readback_base_differs"


@pytest.mark.parametrize("touch", ["career", "frozen"])
def test_apply_refuses_when_rows_outside_the_target_move(touch):
    store = healthy()

    def roll():
        store.base = copy.deepcopy(store.career)
        if touch == "career":
            store.career["batting"]["C", "P1", "1", 1, "主場"] = bat(1)
        else:
            store.frozen = "changed"

    store.roll_base = roll
    assert attempt(store, cr.apply, 2026, CLOSED, digest(store))[0].reason == "readback_outside_scope_changed"


@pytest.mark.parametrize(("prepare", "reason"), [
    (lambda s: setattr(s, "later", 1), "later_season_rows_present"),
    (lambda s: s.season.update(batting={}, pitching={}), "season_rows_absent"),
])
def test_preconditions_block_plan_and_apply(prepare, reason):
    store = healthy()
    expect = digest(store)
    prepare(store)
    report = cr.plan(store, 2026, CLOSED)
    assert report["state"] == "blocked" and reason in report["reasons"]
    refused, changed = attempt(store, cr.apply, 2026, CLOSED, expect)
    assert reason in refused.reasons and not changed


def test_open_season_and_changed_state_are_refused():
    store = healthy()
    expect = digest(store)
    assert "season_not_closed" in attempt(store, cr.apply, 2026, frozenset({"major"}), expect)[0].reasons
    key = ("A", "P1", "3", 1, "左投")  # 等式與檢查都仍成立，但已不是 plan 看過的狀態
    store.season["batting"][key], store.career["batting"][key] = bat(8), bat(48)
    refused, changed = attempt(store, cr.apply, 2026, CLOSED, expect)
    assert refused.reason == "state_changed_since_plan" and not changed


@pytest.mark.parametrize(("side", "col"), [(s, c) for s, cols in (("batting", BAT), ("pitching", PIT)) for c in cols])
def test_every_column_must_reconcile(side, col):
    store = healthy()
    key = next(k for k in store.season[side] if k[2] == "3")
    cols = BAT if side == "batting" else PIT
    row = list(store.career[side][key])
    row[cols.index(col)] += 1
    store.career[side][key] = tuple(row)
    report = cr.plan(store, 2026, CLOSED)
    assert report["state"] == "blocked" and "equation_mismatch" in report["reasons"]
    assert report["equation"]["cells"] == 1 and report["equation"]["first"][0]["column"] == col


@pytest.mark.parametrize("missing", ["career", "base_and_season"])
def test_one_sided_keys_do_not_pass_as_zero(missing):
    store = healthy()
    key = ("A", "ZERO", "3", 1, "左投")
    if missing == "career":
        store.base["batting"][key] = bat(0)
    else:
        store.career["batting"][key], store.stamp["batting", "career", key] = bat(0), NEW
    assert "equation_mismatch" in cr.plan(store, 2026, CLOSED)["reasons"]


# ------------------------------------------------------------------ 檢查甲與檢查乙

@pytest.mark.parametrize("career_at", [NEW, OLD])
def test_row_stale_in_both_season_and_career_is_caught_by_the_gamelog_check(career_at):
    """「0＋1＝1」：沒有歷史基底時等式照樣成立，只有逐場加總看得出來。"""
    store = healthy()
    key = ("D", "P2", "8", 7, "七月")
    store.stale("batting", key, bat(1), in_career=True, career_at=career_at)
    report = cr.plan(store, 2026, CLOSED)
    assert report["equation"]["cells"] == 0
    assert report["state"] == "blocked" and report["reasons"] == ["stale_season_rows"]
    assert [row["key"] for row in report["gamelog_check"]["stale"]] == [["batting", *key]]
    assert attempt(store, cr.apply, 2026, CLOSED, report["digest"])[0].reason == "stale_season_rows"


@pytest.mark.parametrize("side", ["batting", "pitching"])
def test_old_row_in_a_plate_appearance_group_is_listed_and_never_deleted(side):
    store = healthy()
    key = ("D", "P1" if side == "batting" else "T1", "3", 2, "右側")
    store.stale(side, key, bat(1) if side == "batting" else pit(0, hits=1), in_career=True)
    report = cr.plan(store, 2026, CLOSED)
    assert report["reasons"] == ["unexplained_old_rows"]
    assert [row["key"] for row in report["batch_check"]["unexplained"]] == [[side, *key]]
    refused, changed = attempt(store, cr.fix_stale, 2026, CLOSED, report["digest"], PINNED)
    assert "unexplained_old_rows" in refused.reasons and not changed


def test_group_total_wrong_without_a_removable_row_is_unexplained():
    store = healthy()
    store.gamelog["batting", "A"]["P1", "1", "主場"]["hits"] += 1
    report = cr.plan(store, 2026, CLOSED)
    assert report["reasons"] == ["gamelog_unexplained"] and not report["gamelog_check"]["stale"]


@pytest.mark.parametrize("side", ["batting", "pitching"])
@pytest.mark.parametrize("where", ["gamelog", "splits"])
def test_player_must_exist_on_both_sides(side, where):
    store = healthy()
    if where == "gamelog":
        cols, item = (BAT, "主場") if side == "batting" else (PIT, "主場")
        store.gamelog[side, "A"]["NEWB", "1", item] = Counter(dict.fromkeys(cols, 0))
    else:
        store.seed(side, ("A", "NEWB", "3", 1, "左側"), None, bat(3) if side == "batting" else pit(3), gamelog=False)
    report = cr.plan(store, 2026, CLOSED)
    assert report["reasons"] == ["gamelog_unexplained"]
    assert report["gamelog_check"]["unexplained"][0]["acnt"] == "NEWB"


def test_ground_and_fly_outs_are_outside_the_gamelog_check():
    """這兩欄來自逐打席資料；逐場重算沒有它們，不能算成差異。"""
    store = healthy()
    for table in store.gamelog.values():
        for counts in table.values():
            counts.pop("ground_outs", None)
    assert cr.plan(store, 2026, CLOSED)["state"] == "ready"


def test_batch_check_is_dropped_only_when_no_group_has_a_dominant_batch():
    store = healthy()
    for n, entry in enumerate(sorted(store.stamp, key=repr)):
        store.stamp[entry] = NEW + timedelta(seconds=n)
    report = cr.plan(store, 2026, CLOSED)
    assert report["batch_check"]["usable"] is False and report["state"] == "ready"
    for entry in store.stamp:  # 只剩一組零散：推論對其他組成立，不能整體放棄
        if entry[:2] != ("batting", "career"):
            store.stamp[entry] = NEW
    report = cr.plan(store, 2026, CLOSED)
    assert report["reasons"] == ["batch_check_mixed", "unexplained_old_rows"]


def _stamped(times):
    """八組各十列（十名球員各一列）；``times(n)`` 給第 n 列的更新時間。"""
    keys = [("P%d" % n, "3", 1, "左投") for n in range(10)]
    rows = {side: {(kind, *key): bat(1) if side == "batting" else pit(1) for kind in "AD" for key in keys}
            for side in ("batting", "pitching")}
    stamps = {(side, scope): {(kind, *key): times(n) for kind in "AD" for n, key in enumerate(keys)}
              for side in rows for scope in ("season", "career")}
    return cr.State(rows, rows, rows, stamps)


@pytest.mark.parametrize(("times", "old"), [
    (lambda n: NEW if n == 0 else OLD, 9),                                             # 九舊一新
    (lambda n: NEW if n == 0 else OLD + timedelta(days=n % 3), 9),                     # 沒有哪一批過半，但一批寫了好幾名球員
    (lambda n: NEW if n < 4 else OLD, 6),
], ids=["nine-old-one-new", "three-old-batches", "six-old-four-new"])
def test_small_newest_batch_is_not_proof_that_times_are_naturally_scattered(times, old):
    """最新一批很小，也可能是整批重算之後又有一次局部更新；分不出來就停，並列出舊列。"""
    usable, groups, listed = cr.batch_check(_stamped(times), ())
    assert len(groups) == 8 and usable is True and len(listed) == 8 * old


def test_scattered_times_need_every_batch_to_belong_to_one_player():
    """逐人寫入：每個時間只涵蓋一名球員，才是「本來就有很多時間」。"""
    assert cr.batch_check(_stamped(lambda n: NEW + timedelta(minutes=n)), ())[::2] == (False, [])
    paired = cr.batch_check(_stamped(lambda n: NEW + timedelta(minutes=n // 2)), ())    # 同一刻寫了兩人＝整批寫入
    assert paired[0] is True and len(paired[2]) == 8 * 8


# ------------------------------------------------------------------ 定點修正

def test_known_four_rows_are_removed_and_career_stays():
    store = with_known_stale_rows()
    career, base = copy.deepcopy(store.career), copy.deepcopy(store.base)
    report = cr.plan(store, 2026, CLOSED)
    assert set(report["reasons"]) == {"equation_mismatch", "stale_season_rows"}
    assert report["equation"]["keys"] == 4
    result = cr.fix_stale(store, 2026, CLOSED, report["digest"], PINNED)
    assert result["state"] == "fixed" and result["deleted"] == 4 and result["rebuilt_kinds"] == []
    assert store.writes == [("delete", "batting", [("D", acnt, *AUGUST) for acnt in PINNED])]
    assert store.career == career and store.base == base
    after = cr.plan(store, 2026, CLOSED)
    assert after["state"] == "ready"
    assert cr.apply(store, 2026, CLOSED, after["digest"])["state"] == "rolled"
    assert store.base["batting"]["D", "F1", *AUGUST] == bat(28)


@pytest.mark.parametrize("career_at", [NEW, OLD])
def test_career_is_rebuilt_once_when_the_removed_row_was_counted_in_it(career_at):
    store = with_known_stale_rows()
    key = ("D", "P2", "8", 7, "七月")
    store.stale("batting", key, bat(1), in_career=True, career_at=career_at)
    result = cr.fix_stale(store, 2026, CLOSED, digest(store), PINNED)
    assert result["deleted"] == 5 and result["rebuilt_kinds"] == ["D"]
    assert key not in store.career["batting"] and cr.plan(store, 2026, CLOSED)["state"] == "ready"


def test_old_career_row_that_the_rebuild_does_not_reach_rolls_back():
    """刪掉過期的當季列之後，同鍵的生涯列若仍是舊的又沒有重建到，就不算處理完。"""
    store = with_known_stale_rows()
    store.stamp["batting", "career", ("D", "F1", *AUGUST)] = OLD
    refused, _ = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), PINNED)
    assert refused.reasons == ("readback_unexplained_old_rows",)


@pytest.mark.parametrize(("side", "key"), [
    ("batting", ("D", "P2", "1", 1, "主場")),    # 同一名球員、別的分項
    ("batting", ("D", "P1", *AUGUST)),           # 別的球員、同一個分項
    ("batting", ("A", "P2", "8", 7, "七月")),    # 同一名球員、同一個分項、別的賽別
    ("batting", ("D", "P2", "3", 1, "左投")),    # 逐打席群：沒有逐場加總可比
    ("batting", ("D", "OLD1", "1", 1, "主場")),  # 只有基底、當季沒有列
    ("pitching", ("D", "T1", "9", 8, "八月")),
    ("pitching", ("D", "T1", "3", 1, "左打")),
])
def test_other_old_career_rows_still_block(side, key):
    """只有「同鍵的當季列已判定過期」才算有解釋；其餘停在舊時間的生涯列照樣擋下，也不會順手被修正。"""
    store = with_known_stale_rows()
    store.stale("batting", ("D", "P2", "8", 7, "七月"), bat(1), in_career=True, career_at=OLD)
    store.seed("batting", ("A", "P2", "8", 7, "七月"), bat(5))
    assert not cr.plan(store, 2026, CLOSED)["batch_check"]["unexplained"]
    store.stamp[side, "career", key] = OLD
    report = cr.plan(store, 2026, CLOSED)
    assert [(row["scope"], row["key"]) for row in report["batch_check"]["unexplained"]] == [("career", [side, *key])]
    assert "unexplained_old_rows" in report["reasons"]
    for action, extra in ((cr.fix_stale, (PINNED,)), (cr.apply, ())):
        refused, changed = attempt(store, action, 2026, CLOSED, report["digest"], *extra)
        assert "unexplained_old_rows" in refused.reasons and not changed


def test_two_kinds_needing_a_rebuild_stop():
    store = with_known_stale_rows()
    for kind in "AD":
        store.stale("batting", (kind, "P2", "8", 7, "七月"), bat(1), in_career=True)
    refused, _ = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), PINNED)
    assert refused.reason == "rebuild_exceeds_one_kind"


@pytest.mark.parametrize(("extra", "allowed"), [(16, True), (17, False)])
def test_at_most_twenty_rows_may_be_removed(extra, allowed):
    store = with_known_stale_rows()
    for n in range(extra):
        acnt = f"X{n}"
        for group, index, item in (("1", 1, "主場"), AUGUST, ("9", 3, "甲球場")):
            store.seed("batting", ("D", acnt, group, index, item), None, bat(5))
        store.stale("batting", ("D", acnt, "8", 7, "七月"), bat(1), in_career=True)
    if allowed:
        assert cr.fix_stale(store, 2026, CLOSED, digest(store), PINNED)["deleted"] == 20
    else:
        refused, changed = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), PINNED)
        assert refused.reason == "too_many_stale_rows" and not changed


def _drop_one(store):
    store.season["batting"].pop(("D", "F4", *AUGUST))
    store.stamp.pop(("batting", "season", ("D", "F4", *AUGUST)))


def _two_plate_appearances(store):
    store.season["batting"]["D", "F4", *AUGUST] = bat(2)


def _recent(store):
    store.stamp["batting", "season", ("D", "F4", *AUGUST)] = datetime(2026, 10, 1, tzinfo=UTC)


@pytest.mark.parametrize("change", [_drop_one, _two_plate_appearances, _recent])
def test_pinned_rows_must_match_exactly_four(change):
    store = with_known_stale_rows()
    change(store)
    refused, changed = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), PINNED)
    assert refused.reason == "pinned_rows_not_four" and not changed


@pytest.mark.parametrize("acnts", [PINNED[:3], (*PINNED, "F5"), (*PINNED[:3], "P1"), (*PINNED[:3], PINNED[0])])
def test_pinned_player_list_must_name_exactly_those_four(acnts):
    store = with_known_stale_rows()
    refused, changed = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), acnts)
    assert refused.reason == "pinned_rows_not_four" and not changed


def test_pinned_rows_must_be_the_ones_that_break_the_equation():
    """正式資料有五筆同形狀的過期列，其中一筆等式照樣成立；名單拿它頂替已知四筆之一就不收。"""
    store = with_known_stale_rows()
    del store.season["batting"]["D", "P2", *AUGUST], store.career["batting"]["D", "P2", *AUGUST]
    del store.stamp["batting", "season", ("D", "P2", *AUGUST)], store.stamp["batting", "career", ("D", "P2", *AUGUST)]
    del store.gamelog["batting", "D"]["P2", "8", "八月"]
    store.seed("batting", ("D", "P2", "8", 7, "七月"), None, bat(7, hits=2, ground_outs=3))
    store.stale("batting", ("D", "P2", *AUGUST), bat(1), in_career=True, career_at=OLD)
    assert cr.plan(store, 2026, CLOSED)["gamelog_check"]["stale_count"] == 5
    refused, changed = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), (*PINNED[:3], "P2"))
    assert refused.reason == "mismatch_is_not_the_pinned_rows" and not changed
    assert cr.fix_stale(store, 2026, CLOSED, digest(store), PINNED)["deleted"] == 5


def test_correction_is_for_2026_only_and_needs_the_planned_state():
    store = with_known_stale_rows()
    assert attempt(store, cr.fix_stale, 2027, CLOSED, digest(store), PINNED)[0].reason == "pinned_fix_is_2026_only"
    assert attempt(store, cr.fix_stale, 2026, CLOSED, "0" * 64, PINNED)[0].reason == "state_changed_since_plan"


def test_mismatch_not_caused_by_a_stale_row_blocks_the_correction():
    store = with_known_stale_rows()
    store.career["batting"]["A", "P1", "3", 1, "左投"] = bat(46)
    refused, changed = attempt(store, cr.fix_stale, 2026, CLOSED, digest(store), PINNED)
    assert refused.reason == "mismatch_is_not_the_pinned_rows" and not changed


# ------------------------------------------------------------------ lane 防護

def _lane_view(store, kind):
    pick = lambda rows: {side: {k: v for k, v in table.items() if k[0] == kind} for side, table in rows.items()}  # noqa: E731
    return pick(store.base), pick(store.career)


def _season_rows(store, kind):
    return {side: {k: v for k, v in table.items() if k[0] == kind} for side, table in store.season.items()}


NOTHING = {"batting": {}, "pitching": {}}


def test_guard_refuses_the_new_season_until_the_base_is_rolled():
    store = healthy()
    for kind in "AD":
        base, career = _lane_view(store, kind)
        assert vps_season_splits.career_base_rolled(base, NOTHING, career) is False  # 2027 首批、忘了結轉
        # 2026 當季列就是「當年」時可以重算。
        assert vps_season_splits.career_base_rolled(base, _season_rows(store, kind), career) is True
    cr.apply(store, 2026, CLOSED, digest(store))
    for kind in "AD":
        base, career = _lane_view(store, kind)
        assert vps_season_splits.career_base_rolled(base, NOTHING, career) is True


@pytest.mark.parametrize("side", ["batting", "pitching"])
def test_guard_needs_both_sides(side):
    store = healthy()
    base, career = _lane_view(store, "A")
    mixed = {**career, side: base[side]}  # 只有一側結轉過
    assert vps_season_splits.career_base_rolled(mixed, NOTHING, career) is False


class _Cursorless:
    """只夠 ``execute`` 走到防護點的連線替身；唯一會直接下的查詢是「有沒有投手不明的投球」，這裡沒有逐打席，所以查無此列。"""

    def __enter__(self):
        return self

    def execute(self, query, _params):
        assert "pitcher_acnt IS NULL" in query
        return SimpleNamespace(fetchone=lambda: None)

    def __exit__(self, *exc):
        return False


def _run_lane(monkeypatch, base, season, career):
    built = []
    monkeypatch.setattr(vps_season_splits, "conn", _Cursorless)
    monkeypatch.setattr(vps_season_splits, "_transaction", lambda c: None)
    monkeypatch.setattr(vps_season_splits, "_still_current", lambda expiry: None)
    monkeypatch.setattr(vps_season_splits, "career_base_fingerprint", lambda c: "anchor")
    monkeypatch.setattr(vps_season_splits, "_coverage", lambda c, year, kind: [(1, [], [], "v1")])
    monkeypatch.setattr(vps_season_splits, "_schedule", lambda c, year, kind: [])
    monkeypatch.setattr(vps_season_splits, "_record", lambda *a, **k: {})
    monkeypatch.setattr(vps_season_splits, "_keys", lambda c, table, year, kind: set())
    monkeypatch.setattr(vps_season_splits, "_finish", lambda run, c: built.append("commit"))
    monkeypatch.setattr(vps_season_splits, "read_counts",
                        lambda c, year, kinds: {None: base, 2027: season, 9999: career}[year])
    monkeypatch.setattr(splits_calc, "build_splits", lambda *a, **k: built.append("season") or {})
    monkeypatch.setattr(splits_calc, "build_career", lambda *a, **k: built.append("career") or {})
    run = type("Run", (), {"detail": {}, "retain_lock": False})()
    return vps_season_splits.execute(run, 2027, ("A",), "anchor", {}, None), built


def test_lane_leaves_an_unrolled_kind_pending_without_writing(monkeypatch):
    store = healthy()
    base, career = _lane_view(store, "A")
    output, built = _run_lane(monkeypatch, base, NOTHING, career)
    assert output == {"A": {"state": "pending", "reason": "derived_splits_career_base_not_rolled"}}
    assert built == []


def test_lane_recomputes_once_the_base_is_rolled(monkeypatch):
    store = healthy()
    cr.apply(store, 2026, CLOSED, digest(store))
    base, career = _lane_view(store, "A")
    output, built = _run_lane(monkeypatch, base, NOTHING, career)
    assert output["A"]["state"] == "verified" and built == ["season", "career", "commit"]


# ------------------------------------------------------------------ PostgreSQL：SQL 與真正的重算函式


@pytest.fixture
def isolated_db(monkeypatch):
    dsn = os.environ.get("CPBL_ISOLATED_TEST_DSN")
    if not dsn:
        pytest.skip("未設 CPBL_ISOLATED_TEST_DSN（自行擁有的隔離 Postgres）")
    with psycopg.connect(dsn, autocommit=True) as c:
        if c.execute("SELECT to_regclass('cpbl.games')").fetchone()[0] is not None:
            pytest.fail("隔離庫已有 cpbl.games：拒絕在疑似真實資料庫上跑")
    pool = ConnectionPool(dsn, min_size=0, max_size=2, open=True, configure=db._configure)
    monkeypatch.setattr(db, "_pool", pool)
    try:
        db.migrate()
        yield dsn
    finally:
        pool.close()
        with psycopg.connect(dsn, autocommit=True) as c:
            c.execute("DROP SCHEMA IF EXISTS cpbl CASCADE")


def _insert(c, table, **row):
    c.execute(f"INSERT INTO cpbl.{table} ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})",
              list(row.values()))


def _seed_2026():
    """兩軍各一場七月完賽；一名投手 5.2 局、有歷史基底（總出局數 100），另有季後賽基底一列。"""
    box = {"at_bats": 4, "hits": 1, "singles": 1, "total_bases": 1, "home_runs": 0, "bb": 0, "so": 1}
    with db.conn() as c:
        for kind in "AD":
            _insert(c, "games", year=2026, kind_code=kind, game_season_code="1", game_sno=1,
                    game_date=date(2026, 7, 5), venue="臺北大巨蛋", home_team_code="H", home_team_name="主隊",
                    away_team_code="V", away_team_name="客隊", home_score=1, away_score=2)
            for acnt in ("P1", *PINNED):
                _insert(c, "batting_gamelog", year=2026, kind_code=kind, game_sno=1, hitter_acnt=acnt,
                        visiting_home_type="2", plate_appearances=4, **box)
            _insert(c, "pitching_gamelog", year=2026, kind_code=kind, game_sno=1, pitcher_acnt="T1",
                    visiting_home_type="1", role_type="先發", inning_pitched_cnt=5, inning_pitched_div3=2,
                    plate_appearances=20, earned_runs=1, so=6)
            for seat, (action, acnt) in enumerate((action, acnt) for action in ("一安", "三振", "二滾", "二滾") for acnt in ("P1", *PINNED)):
                _insert(c, "game_livelog", year=2026, kind_code=kind, game_sno=1, main_event_no=f"{seat:04d}", inning_seq=1 + seat // 5,
                        visiting_home_type="2", hitter_acnt=acnt, pitcher_acnt="T1", batting_order=1 + seat % 5, out_cnt=0,
                        batting_action_name=action, is_strike=True, visiting_score=0, home_score=0, content="球")
            for acnt in ("P1", *PINNED):
                _insert(c, "batting_splits_career_base", kind_code=kind, acnt=acnt, item_group_code="8",
                        item_index=8, item_name="八月", item_note="8", plate_appearances=28, at_bats=28)
            _insert(c, "pitching_splits_career_base", kind_code=kind, acnt="T1", item_group_code="4",
                    item_index=1, item_name="先發", item_note="先發", inning_pitched_div3=100)
        _insert(c, "batting_splits_career_base", kind_code="C", acnt="P1", item_group_code="1",
                item_index=1, item_name="主場", plate_appearances=3)
    splits_calc.build_splits(2026)
    splits_calc.build_career(2026)


def _cli(monkeypatch, capsys, *argv, stdin=""):
    monkeypatch.setattr(cr, "_closed", lambda season: CLOSED)
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = cr.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _rows(query):
    with db.conn() as c:
        return c.execute(query).fetchall()


CAREER_ROWS = {side: f"SELECT * FROM cpbl.{side}_splits WHERE year = 9999 ORDER BY 2, 3, 4, 5, 6"
               for side in ("batting", "pitching")}


def test_postgres_fix_then_rollover_then_repeat(isolated_db, monkeypatch, capsys):
    _seed_2026()
    with db.conn() as c:
        for acnt in PINNED:
            c.execute("INSERT INTO cpbl.batting_splits (year, kind_code, acnt, item_group_code, item_index, item_name, "
                      "item_note, plate_appearances, at_bats, updated_at) "
                      "VALUES (2026, 'D', %s, '8', 8, '八月', '8', 1, 1, %s)", (acnt, OLD))
        for year in (2026, 9999):
            c.execute("INSERT INTO cpbl.batting_splits (year, kind_code, acnt, item_group_code, item_index, item_name, "
                      "item_note, plate_appearances, at_bats, updated_at) "
                      "VALUES (%s, 'D', 'P1', '8', 9, '九月', '9', 1, 1, %s)", (year, OLD))
    before = {side: _rows(query) for side, query in CAREER_ROWS.items()}
    season = ("--from-season", "2026")

    code, report = _cli(monkeypatch, capsys, "plan", *season)
    assert code == 1 and set(report["reasons"]) == {"equation_mismatch", "stale_season_rows"}
    assert (report["equation"]["keys"], report["gamelog_check"]["stale_count"]) == (4, 5)
    code, refused = _cli(monkeypatch, capsys, "apply", *season, "--expect", report["digest"])
    assert code == 1 and refused["state"] == "refused"
    code, fixed = _cli(monkeypatch, capsys, "fix-stale", *season, "--expect", report["digest"], "--acnt-file", "-",
                       stdin="\n".join(PINNED))
    assert code == 0 and (fixed["deleted"], fixed["rebuilt_kinds"]) == (5, ["D"])
    after = {side: _rows(query) for side, query in CAREER_ROWS.items()}
    gone = [row[:-1] for row in before["batting"] if row[:-1] not in {kept[:-1] for kept in after["batting"]}]
    assert [row[1:6] for row in gone] == [("D", "P1", "8", 9, "九月")]              # 生涯只少掉那一筆假的，其餘數字不變
    assert len(after["batting"]) == len(before["batting"]) - 1
    assert [row[:-1] for row in after["pitching"]] == [row[:-1] for row in before["pitching"]]

    code, report = _cli(monkeypatch, capsys, "plan", *season)
    assert (code, report["state"]) == (0, "ready")
    with db.conn() as c:  # 未結轉：2027 沒有任何列時，兩式都不成立
        assert not vps_season_splits.career_base_rolled(
            *(vps_season_splits.read_counts(c, year, ("D",)) for year in (None, 2027, 9999)))
    code, rolled = _cli(monkeypatch, capsys, "apply", *season, "--expect", report["digest"])
    assert (code, rolled["state"]) == (0, "rolled")
    assert {side: _rows(query) for side, query in CAREER_ROWS.items()} == after
    assert _rows("SELECT inning_pitched_div3 FROM cpbl.pitching_splits_career_base "
                 "WHERE item_group_code = '4' ORDER BY kind_code") == [(117,), (117,)]
    assert _rows("SELECT acnt, plate_appearances FROM cpbl.batting_splits_career_base WHERE kind_code = 'C'") == [("P1", 3)]
    with db.conn() as c:
        assert vps_season_splits.career_base_fingerprint(c) == rolled["career_base_sha256"]
        assert vps_season_splits.career_base_rolled(
            *(vps_season_splits.read_counts(c, year, ("D",)) for year in (None, 2027, 9999)))
    code, again = _cli(monkeypatch, capsys, "apply", *season, "--expect", report["digest"])
    assert (code, again["state"], again["career_base_sha256"]) == (0, "already_rolled", rolled["career_base_sha256"])


def test_postgres_refused_apply_rolls_back(isolated_db, monkeypatch, capsys):
    _seed_2026()
    before = _rows("SELECT * FROM cpbl.pitching_splits_career_base ORDER BY 1, 2, 3, 4, 5")
    _, report = _cli(monkeypatch, capsys, "plan", "--from-season", "2026")
    real = cr.PgStore.roll_base

    def broken(store):
        real(store)
        store.c.execute("UPDATE cpbl.pitching_splits_career_base SET inning_pitched_div3 = inning_pitched_div3 / 3 "
                        "WHERE kind_code = 'A'")

    monkeypatch.setattr(cr.PgStore, "roll_base", broken)
    code, refused = _cli(monkeypatch, capsys, "apply", "--from-season", "2026", "--expect", report["digest"])
    assert code == 1 and refused["reasons"] == ["readback_base_differs"]
    assert _rows("SELECT * FROM cpbl.pitching_splits_career_base ORDER BY 1, 2, 3, 4, 5") == before
