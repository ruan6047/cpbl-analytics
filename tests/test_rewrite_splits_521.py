"""#521：一次性重寫腳本的保護——雜湊不同就不寫、只動該動的列、每格仍是「基底＋2026＝生涯」。

需要 ``CPBL_ISOLATED_TEST_DSN``（隔離 PostgreSQL）；資料沿用 test_zero_pitch_pa_521 的假球季。
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import psycopg
import pytest

from cpbl import db
from cpbl.ingest import splits_calc
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_zero_pitch_pa_521 import _insert, _seed

HOME = Path(__file__).resolve().parents[1] / "docs" / "research" / "ISSUE-521"
_spec = importlib.util.spec_from_file_location("rewrite_splits_2026", HOME / "rewrite_splits_2026.py")
rewrite = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rewrite)

TABLES = ("batting_splits", "pitching_splits", "batting_vs_team", "pitching_vs_team", "batting_splits_career_base", "pitching_splits_career_base")


def _all():
    with db.conn() as c:
        return {table: sorted(json.dumps(row[0], sort_keys=True) for row in c.execute(f"SELECT to_jsonb(t) FROM cpbl.{table} t").fetchall())
                for table in TABLES}


@pytest.fixture
def before(isolated_db, monkeypatch):  # noqa: F811
    """現存列＝改前程式算的：零投球打席沒算、也沒有核對；另有舊年份、季後賽生涯與歷史基底。"""
    _seed(("A", "D"))
    with db.conn() as c:
        for kind in "ADC":
            for side in ("batting", "pitching"):
                _insert(c, f"{side}_splits_career_base", kind_code=kind, acnt="H1", item_group_code="1", item_index=1,
                        item_name="主場", item_note="2", plate_appearances=30)
        _insert(c, "batting_splits", year=2025, kind_code="A", acnt="H1", item_group_code="1", item_index=1, item_name="主場", plate_appearances=9)
    with monkeypatch.context() as patch:
        patch.setattr(splits_calc, "_RESULT", re.compile("(?!)"))
        patch.setattr(splits_calc, "_check_official_seats", lambda *_: None)
        splits_calc.build_splits(2026)
        splits_calc.build_career(2026)
    return _all()


def _cli(capsys, *argv):
    code = rewrite.main(list(argv))
    return code, json.loads(capsys.readouterr().out)


def _apply(capsys, planned, expect="x", kind="A"):
    return _cli(capsys, "apply", "--kind", kind, "--plan", planned["kinds"][kind]["plan"], "--expect", expect, "--show-diff")


def test_only_the_approved_difference_is_written(before, capsys):
    code, planned = _cli(capsys, "plan")
    assert code == 0 and _cli(capsys, "plan")[1]["kinds"] == planned["kinds"]

    code, refused = _apply(capsys, planned)
    assert (code, refused["reason"]) == (1, "diff_not_approved") and _all() == before

    code, done = _apply(capsys, planned, refused["diff"])
    assert (code, done["state"], done["changes"]) == (0, "applied", refused["changes"])
    # 只有補回的打者、對上的投手，以及同場排在後面的打者的棒次會動；生涯與當季動同樣的格
    touched = {year: {(item["table"], item["key"][1], item["key"][2]) for item in done["changes"] if item["key"][0] == year} for year in (2026, 9999)}
    assert touched[2026] == touched[9999] == {
        *(("batting_splits", "H2", group) for group in ("3", "4", "5", "6", "7", "10")), ("batting_splits", "H3", "10"),
        ("batting_splits", "H4", "10"), *(("pitching_splits", "P1", group) for group in ("3", "5", "6", "7", "8"))}
    orders = {(item["key"][1], item["key"][4]): tuple(row and row["plate_appearances"] for row in (item["before"], item["after"]))
              for item in done["changes"] if item["key"][:1] == [2026] and item["key"][2] == "10"}
    assert orders == {("H2", "第二棒"): (None, 2), ("H3", "第二棒"): (2, None), ("H3", "第三棒"): (None, 2),
                      ("H4", "第三棒"): (2, None), ("H4", "第四棒"): (None, 2)}
    after = _all()
    for table in TABLES[4:]:
        assert after[table] == before[table]
    keep = '"kind_code": "D"', '"kind_code": "C"', '"year": 2025'
    for table in TABLES[:4]:
        assert [row for row in after[table] if any(mark in row for mark in keep)] == [row for row in before[table] if any(mark in row for mark in keep)]

    code, again = _apply(capsys, planned, refused["diff"])
    assert (code, again["reason"]) == (1, "state_changed_since_plan")
    assert _cli(capsys, "plan")[1]["kinds"]["A"]["rows"] == done["after"] and _all() == after


def test_a_seat_that_differs_from_the_official_box_stops_the_rewrite(before, capsys):
    with db.conn() as c:
        c.execute("UPDATE cpbl.batting_gamelog SET plate_appearances = 5 WHERE (kind_code, game_sno, hitter_acnt) = ('A', 2, 'H4')")
    _, planned = _cli(capsys, "plan")
    code, refused = _apply(capsys, planned)
    assert (code, refused["reason"]) == (1, "rebuild_refused") and "場次 2 打者 H4 官方 5 自算 1" in refused["message"]
    assert _all() == before


@pytest.mark.parametrize(("damage", "reason"), [
    ("UPDATE cpbl.batting_splits SET hits = 8 WHERE year = 2025", "readback_outside_scope_changed"),
    ("DELETE FROM cpbl.batting_vs_team WHERE kind_code = 'D'", "readback_outside_scope_changed"),
    ("UPDATE cpbl.pitching_splits SET hits = 8 WHERE (year, kind_code) = (9999, 'C')", "readback_outside_scope_changed"),
    ("UPDATE cpbl.batting_splits_career_base SET hits = 8", "readback_outside_scope_changed"),
    ("UPDATE cpbl.batting_splits SET hits = 8 WHERE (year, kind_code, acnt, item_group_code) = (9999, 'A', 'H1', '1')", "readback_career_not_base_plus_season"),
    ("UPDATE cpbl.pitching_splits SET inning_pitched_div3 = 1 WHERE (year, kind_code, item_group_code) = (9999, 'A', '4')", "readback_career_not_base_plus_season"),
    ("DELETE FROM cpbl.batting_splits WHERE (year, kind_code, acnt, item_group_code) = (9999, 'A', 'H4', '5')", "readback_career_not_base_plus_season"),
    ("UPDATE cpbl.pitching_vs_team SET updated_at = now() - interval '1 day' WHERE kind_code = 'A'", "readback_rows_not_rewritten"),
], ids=["other-year", "other-kind", "postseason-career", "base", "career-cell", "career-innings", "career-row", "old-stamp"])
def test_an_unexpected_write_rolls_everything_back(before, capsys, monkeypatch, damage, reason):
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]["diff"]
    build = splits_calc.build_career

    def broken(*args, **kwargs):
        built = build(*args, **kwargs)
        with splits_calc._connection() as c:
            assert c.execute(damage).rowcount
        return built

    monkeypatch.setattr(splits_calc, "build_career", broken)
    code, refused = _apply(capsys, planned, approved)
    assert (code, refused["reason"]) == (1, reason) and _all() == before


@pytest.mark.parametrize("saved", [True, False], ids=["response-lost", "never-committed"])
def test_a_connection_lost_at_commit_is_reported_as_unknown(before, capsys, monkeypatch, saved):
    """斷線當下分不出有沒有寫進去：不得回報成功或失敗，並留下前後指紋，讓操作者用 ``plan`` 對照出是哪一種。"""
    _, planned = _cli(capsys, "plan")
    approved = _apply(capsys, planned)[1]["diff"]
    commit, lost = psycopg.Connection.commit, []

    def drop(connection):
        if lost or not connection.execute("SELECT to_regclass('pg_temp.cpbl521_before')").fetchone()[0]:
            return commit(connection)                       # 其他連線，或斷線之後的對照
        lost.append(connection)
        if saved:
            commit(connection)
            connection.close()
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        with db.conn() as other:
            other.execute("SELECT pg_terminate_backend(%s)", (connection.info.backend_pid,))
        return commit(connection)

    monkeypatch.setattr(psycopg.Connection, "commit", drop)
    code, unknown = _apply(capsys, planned, approved)
    assert (code, unknown["state"], unknown["diff"], len(lost)) == (3, "commit_unknown", approved, 1)
    assert unknown["before"] == planned["kinds"]["A"]["rows"] and unknown["before"] != unknown["after"]
    assert _cli(capsys, "plan")[1]["kinds"]["A"]["rows"] == unknown["after" if saved else "before"]
    assert (_all() == before) is not saved
