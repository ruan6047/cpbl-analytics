"""#478 V11：發布端收 2027 年封包——賽程與特徵、當季總計、二軍等非一軍例行賽賽果。

走正式的 ``scripts/jobs.py`` 進入點與真正的收件、寫入與收據，只有時鐘是假的；需要 ``CPBL_ISOLATED_TEST_DSN``。
場次、隊名與球員代號都是假值。
"""

from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import psycopg
import pytest

from cpbl import db
from cpbl.features import handoff, outcome
from cpbl.ingest import cpbl_site, daily_current_handoff, vps_season_sabr
from tests.season_clock_478 import TZ, Clock, install
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行

ROOT = Path(__file__).parents[1]
SOURCE = "fixture-pi"
TEAMS = [("AAA011", "甲隊"), ("BBB011", "乙隊"), ("CCC011", "丙隊"), ("DDD011", "丁隊")]
OPENING = date(2027, 3, 27)


def _entry(year, sno, day, *, kind="A", score=None, field="假球場", home=0, away=1):
    return {"Year": str(year), "KindCode": kind, "GameSeasonCode": "1", "GameSno": sno, "GameDate": f"{day}T18:35:00",
            "PreExeDate": f"{day}T18:35:00", "PresentStatus": 1 if score else 0, "GameResult": "0" if score else "",
            "FieldAbbe": field, "HomeTeamCode": TEAMS[home][0], "HomeTeamName": TEAMS[home][1],
            "VisitingTeamCode": TEAMS[away][0], "VisitingTeamName": TEAMS[away][1],
            "HomeScore": score and score[0], "VisitingScore": score and score[1]}


def _schedule(year=2027):
    return [_entry(year, n + 1, OPENING.replace(year=year) + timedelta(days=n // 2), home=n % 2 * 2, away=n % 2 * 2 + 1)
            for n in range(8)]


@pytest.fixture
def lane(isolated_db, monkeypatch, tmp_path):  # noqa: F811
    """已有 2026 資料的庫，加上收件匣；時鐘停在 2027-03-01 10:20。"""
    spec = importlib.util.spec_from_file_location("cpbl_jobs_2027", ROOT / "scripts/jobs.py")
    jobs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(jobs)
    clock = Clock(datetime(2027, 3, 1, 10, 20, tzinfo=TZ))
    pool = install(monkeypatch, isolated_db, clock, jobs, handoff, outcome)
    monkeypatch.setattr(jobs, "_close_pool", lambda _run: None)  # 連線池由本 fixture 管理
    inbox, root = tmp_path.resolve() / "inbox", tmp_path / "state"
    inbox.mkdir()
    root.mkdir(mode=0o700)
    monkeypatch.setenv("CPBL_JOBS_INBOX_ROOT", str(inbox))
    monkeypatch.setenv("CPBL_FEATURE_SOURCE_ID", SOURCE)
    old = [_entry(2026, n + 1, date(2026, 4, 1) + timedelta(days=n), score=(3 + n % 2, 3 - n % 2 + n % 3)) for n in range(6)]
    cpbl_site.upsert_games(old)
    cpbl_site.upsert_games([_entry(2026, 1, date(2026, 4, 1), kind="D", score=(2, 1))])
    with db.conn() as c:
        outcome.publish_feature_rows(c, outcome.build_game_features())
        for table in ("batting_current", "pitching_current"):
            c.execute(f"INSERT INTO cpbl.{table} (year,player_id,name,team_code) VALUES (2026,'P1','假球員','AAA011')")

    class Lane:
        def __init__(self):
            self.jobs, self.clock, self.inbox, self.root = jobs, clock, inbox, root

        def call(self, job, capsys, **options):
            run = jobs.Run(job, root, "jobs", clock.at)
            args = jobs.argparse.Namespace(wait_lock=0)
            code = (jobs._features_only(run, verify_only=False, include_games=True, **options) if job == "features-only"
                    else jobs._scoped_publish(run, args))
            result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
            assert result["exit_code"] == code
            return result

        def notice(self, namespace, name, raw):
            notify = inbox / "incoming" / namespace
            notify.mkdir(parents=True, exist_ok=True)
            (notify / f"{name}.ready").write_text(json.dumps(
                {"version": 1, "run_id": name, "response_sha256": hashlib.sha256(raw).hexdigest()}))

        def features(self, schedule):
            """Pi 端：在會還原的交易裡先放賽程、再算特徵，等同 Pi 的私有庫。"""
            day = clock.at.date()
            with psycopg.connect(isolated_db, cursor_factory=clock.cursor()) as c:
                cpbl_site.upsert_games(schedule, connection=c)

                class Same:
                    def __enter__(self):
                        return c

                    def __exit__(self, *_):
                        return False

                rows = outcome.build_game_features(connect=Same)
                c.rollback()
            records = [[handoff._value_to_wire(row[k]) for k in outcome.FEATURE_COLUMNS] for row in rows]
            blob = gzip.compress(json.dumps(records, ensure_ascii=False).encode(), mtime=0)
            raw_schedule = json.dumps(schedule, ensure_ascii=False).encode()
            name = handoff.run_id(SOURCE, day)
            at = (clock.at - timedelta(minutes=5)).isoformat()
            manifest = {
                "version": 1, "source_id": SOURCE, "run_id": name, "as_of": day.isoformat(), "refresh_finished_at": at,
                "snapshot_at": at, "algorithm_sha256": handoff.algorithm_sha256(), "input_sha256": "0" * 64,
                "result_sha256": hashlib.sha256(blob).hexdigest(), "result_bytes": len(blob), "row_count": len(records),
                "schedule_bytes": len(raw_schedule), "schedule_sha256": hashlib.sha256(raw_schedule).hexdigest()}
            root_dir = inbox / "incoming" / "features"
            handoff._publish_files(root_dir, name, blob, manifest, raw_schedule)
            self.notice("feature-notify", name, (root_dir / name / "response.json").read_bytes())

        def scoped(self, namespace, tables, *, year=None):
            day = clock.at.date()
            name = handoff.run_id(SOURCE, day)
            columns = {table: daily_current_handoff.TABLE_LAYOUTS[table][1].split() for table in tables}
            raw = json.dumps({"columns": columns, "data": {
                table: [[row.get(col) for col in columns[table]] for row in rows] for table, rows in tables.items()}}).encode()
            response = json.dumps({
                "version": 1, "source_id": SOURCE, "run_id": name, "as_of": day.isoformat(), "year": year or day.year,
                "tables": sorted(tables), "snapshot_sha256": hashlib.sha256(raw).hexdigest(), "snapshot_bytes": len(raw),
            }).encode()
            directory = inbox / "incoming" / namespace / name
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "snapshot.json").write_bytes(raw)
            (directory / "response.json").write_bytes(response)
            self.notice(f"{namespace}-notify", name, response)

    yield Lane()
    pool.close()


TABLES = ("games", "game_features", "batting_current", "pitching_current", "game_schedule_status_revisions",
          "game_source_revisions")


def _state(year=None):
    """每表的列數與內容雜湊；``year`` 只看該年。"""
    where = "WHERE year=%s" if year else ""
    with db.conn() as c:
        return {table: c.execute(f"SELECT count(*), md5(coalesce(string_agg(t::text, chr(10) ORDER BY t::text), '')) "
                                 f"FROM cpbl.{table} t {where}", (year,) if year else None).fetchone() for table in TABLES}


def _totals(year=2027):
    return {"batting_current": [{"year": year, "player_id": "P1", "name": "假球員", "team_code": "AAA011", "pa": 4, "h": 1}],
            "pitching_current": [{"year": year, "player_id": "P2", "name": "假投手", "team_code": "BBB011", "ip": 6, "pa": 24}]}


def _farm_result(year=2027, *, kind="D"):
    day = date(year, 3, 9)
    game = {"year": year, "kind_code": kind, "game_season_code": "1", "game_sno": 1, "game_date": f"{day}",
            "present_status": 1, "venue": "假球場", "home_team_code": "AAA022", "home_team_name": "甲隊二軍",
            "away_team_code": "BBB022", "away_team_name": "乙隊二軍", "home_score": 4, "away_score": 1}
    revision = {"year": year, "kind_code": kind, "game_season_code": "1", "game_sno": 1, "payload_hash": "a" * 64,
                "raw_present_status": 1, "raw_game_result": "0", "raw_game_date": f"{day}", "raw_pre_exe_date": f"{day}",
                "raw_payload": {}, "fetched_at": f"{day}T22:00:00+08:00", "last_seen_at": f"{day}T22:00:00+08:00",
                "seen_count": 1}
    return {"games": [game], "game_schedule_status_revisions": [revision]}


def test_2027_schedule_and_features_are_published_once(lane, capsys):
    before = _state(2026)
    lane.features(_schedule())
    assert lane.call("features-only", capsys)["state"] == "published"
    after = _state(2027)
    assert (after["games"][0], after["game_features"][0]) == (8, 8)
    assert _state(2026) == before, "2026 的列不得變動"
    assert lane.call("features-only", capsys)["state"] == "already_published"
    assert _state(2027) == after


def test_postponed_opening_overwrites_the_original_dates(lane, capsys):
    """開幕日前一天的白天那一輪就能更正：新封包以官方現況覆蓋原日期，延期紀錄一併留下。"""
    lane.features(_schedule())
    assert lane.call("features-only", capsys)["exit_code"] == 0
    lane.clock.at = datetime(2027, 3, 26, 10, 20, tzinfo=TZ)
    moved = _schedule()
    delayed = {**moved[0], "GameResult": "1"}
    moved[0] = {**moved[0], "GameDate": "2027-04-20T18:35:00", "PreExeDate": "2027-04-20T18:35:00"}
    lane.features([delayed, *moved])
    assert lane.call("features-only", capsys)["state"] == "published"
    with db.conn() as c:
        rows = c.execute("SELECT game_sno,game_date,delay_kind,orig_date FROM cpbl.games WHERE year=2027 AND kind_code='A' "
                         "ORDER BY game_sno LIMIT 2").fetchall()
    assert rows == [(1, date(2027, 4, 20), "延賽", OPENING), (2, OPENING, None, None)]


@pytest.mark.parametrize(("listed_as_delay", "first_day"), [(False, date(2027, 4, 20)), (True, OPENING)],
                         ids=["dates-moved", "kept-as-delay"])
def test_the_day_before_correction_moves_the_season_switch_only_without_a_delay_record(
        lane, capsys, listed_as_delay, first_day):
    """全站本季看 game_date 與 orig_date 的最早一天（#490）；官方保留延賽歷程時，自動更正擋不住原定日切換。"""
    from cpbl.api import season

    lane.features(_schedule())
    assert lane.call("features-only", capsys)["exit_code"] == 0
    lane.clock.at = datetime(2027, 3, 26, 10, 20, tzinfo=TZ)
    moved = [{**game, "GameDate": "2027-04-20T18:35:00", "PreExeDate": "2027-04-20T18:35:00"} for game in _schedule()]
    history = [{**game, "GameResult": "1"} for game in _schedule()] if listed_as_delay else []
    lane.features([*history, *moved])
    assert lane.call("features-only", capsys)["state"] == "published"
    with db.conn() as c:
        assert c.execute("SELECT min(game_date) FROM cpbl.games WHERE year=2027 AND kind_code='A'").fetchone()[0] == date(2027, 4, 20)
        assert c.execute(season.OPENINGS_SQL).fetchone()[0]["2027"] == first_day.isoformat()


def test_season_totals_receipt_unlocks_the_sabr_group(lane, capsys):
    before = _state(2026)
    lane.clock.at = datetime(2027, 3, 28, 10, 20, tzinfo=TZ)
    assert not vps_season_sabr.totals_published(lane.root, 2027, OPENING)
    lane.scoped("daily-current", _totals())
    result = lane.call("daily-current-only", capsys)
    assert (result["state"], result["rows"]) == ("published", {"batting_current": 1, "pitching_current": 1})
    assert _state(2026) == before
    assert vps_season_sabr.totals_published(lane.root, 2027, OPENING)
    assert not vps_season_sabr.totals_published(lane.root, 2027, date(2027, 3, 28)), "當天早上的收據不含當晚比賽"
    assert lane.call("daily-current-only", capsys)["state"] == "already_published"


@pytest.mark.parametrize(("empty", "state"), [(("batting_current", "pitching_current"), "no_observations"),
                                              (("pitching_current",), "published"), (("batting_current",), "published")])
def test_an_empty_table_never_unlocks_the_sabr_group(lane, capsys, empty, state):
    """發布端收到空表照樣成功、照樣留收據；那不是資料到齊。"""
    lane.clock.at = datetime(2027, 3, 28, 10, 20, tzinfo=TZ)
    lane.scoped("daily-current", {name: [] if name in empty else rows for name, rows in _totals().items()})
    assert lane.call("daily-current-only", capsys)["state"] == state
    assert not vps_season_sabr.totals_published(lane.root, 2027, OPENING)


def test_farm_results_reach_the_games_table(lane, capsys):
    before = _state(2026)
    lane.clock.at = datetime(2027, 3, 10, 10, 20, tzinfo=TZ)
    lane.scoped("non-a-results", _farm_result())
    assert lane.call("non-a-results-only", capsys)["rows"] == {"games": 1, "game_schedule_status_revisions": 1}
    assert _state(2026) == before and _state(2027)["games"][0] == 1


@pytest.mark.parametrize(("stamp", "reason"), [
    (2026, "current_snapshot_batch_year"),       # 封包標成 2026
    (2027, "current_snapshot_year_scope"),       # 標成 2027，內容卻是 2026
])
@pytest.mark.parametrize(("job", "namespace", "build", "read"), [
    ("daily-current-only", "daily-current", _totals, daily_current_handoff.read_current),
    ("non-a-results-only", "non-a-results", _farm_result, daily_current_handoff.read_results),
])
def test_last_years_rows_are_refused_in_2027(lane, capsys, job, namespace, build, read, stamp, reason):
    before = _state()
    lane.scoped(namespace, build(2026), year=stamp)
    with pytest.raises(ValueError, match=f"^{reason}$"):
        read(lane.inbox, SOURCE, lane.clock.at.date())
    result = lane.call(job, capsys)
    assert (result["exit_code"], result["error"], result["lock_retained"]) == (1, "ValueError", False)
    assert _state() == before


def test_first_team_games_are_refused_on_the_other_path(lane, capsys):
    before = _state()
    lane.scoped("non-a-results", _farm_result(kind="A"))
    with pytest.raises(ValueError, match="^current_snapshot_kind_scope$"):
        daily_current_handoff.read_results(lane.inbox, SOURCE, lane.clock.at.date())
    assert lane.call("non-a-results-only", capsys)["exit_code"] == 1
    assert _state() == before


@pytest.mark.parametrize(("schedule", "reason"), [
    (_schedule(2026), "payload_scope_mismatch"), ([], "empty_schedule"),
    ([*_schedule(), _entry(2026, 1, date(2026, 4, 1))], "payload_scope_mismatch"),
], ids=["last-year", "empty", "mixed"])
def test_schedule_of_another_year_is_refused(lane, capsys, schedule, reason):
    before = _state()
    lane.features(schedule)
    with pytest.raises(ValueError, match=f"^{reason}$"):
        handoff.read_incoming_response(lane.inbox, SOURCE, lane.clock.at.date(), include_games=True)
    assert lane.call("features-only", capsys)["exit_code"] == 1
    assert _state() == before


def test_yesterdays_packets_are_not_published_today(lane, capsys):
    lane.clock.at = datetime(2026, 12, 31, 10, 20, tzinfo=TZ)
    lane.scoped("daily-current", _totals(2026))
    lane.features(_schedule(2026))
    before = _state()
    lane.clock.at = datetime(2027, 1, 1, 10, 20, tzinfo=TZ)
    assert lane.call("daily-current-only", capsys)["exit_code"] == 1
    assert lane.call("features-only", capsys)["exit_code"] == 1
    assert _state() == before
