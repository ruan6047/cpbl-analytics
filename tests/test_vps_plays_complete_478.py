"""#478：逐打席資料少了任何一格，都不能被當成「官方更正」而放掉分項鍵。

以官方原文的形狀造一場，逐列、逐欄設空（或整欄不給），以及在每一列後面插入一筆缺值的事件；走真的解析、寫表與重算。
分類讀到哪些欄位不是用列的：逐欄改動資料庫，看重算結果變不變（:func:`test_the_checked_columns_cover_everything_the_rebuild_reads`）。
需要 ``CPBL_ISOLATED_TEST_DSN``；球員、隊伍與數字都是假值。
"""

from __future__ import annotations

import gzip
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from cpbl import db
from cpbl.ingest import cpbl_gamelog as gamelog
from cpbl.ingest import splits_calc, vps_stats_canonical
from cpbl.ingest import vps_season_splits as lane
from cpbl.ingest import vps_www_residual as www
from cpbl.ingest.game_source_revisions import record_source_revision
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_vps_splits_correction_478 import HELD, LINE, YEAR, _insert, key_guard_alone  # noqa: F401

SNO = 7
OFFICIAL = {"InningSeq": 1, "VisitingHomeType": "2", "BattingOrder": 1, "OutCnt": 0, "BallCnt": 0, "StrikeCnt": 0, "PitchCnt": 0,
            "Content": "球", "ActionName": "一安", "BattingActionName": "一安", "DefendStationCode": "", "HitterAcnt": "K1",
            "HitterName": "測打", "PitcherAcnt": "Q1", "PitcherName": "測投", "CatcherAcnt": "C1", "CatcherName": "測捕",
            "FirstBase": "", "SecondBase": "", "ThirdBase": "", "IsStrike": "0", "IsBall": "0", "IsScoreCnt": "0",
            "IsChangePlayer": "0", "IsSpecialEvent": "0", "VisitingScore": 0, "HomeScore": 0}
BASES = ("FirstBase", "SecondBase", "ThirdBase")


def _events():
    """五個打席：一般、打席中途得分、中途換代打（合併成一個）、只有一球、兩人出局。"""
    ball, strike = {"IsBall": "1"}, {"IsStrike": "1"}
    strikeout = {"ActionName": "三振", "BattingActionName": "三振"}
    rows = [
        {**ball, "PitchCnt": 1, "BallCnt": 1}, {**strike, "PitchCnt": 2, "BallCnt": 1, "StrikeCnt": 1},
        {"HitterAcnt": "K2", "BattingOrder": 2, "FirstBase": "K1", **ball, "PitchCnt": 3, "BallCnt": 1},
        {"HitterAcnt": "K2", "BattingOrder": 2, "SecondBase": "K1", "PitchCnt": 3, "BallCnt": 1, "HomeScore": 1, "Content": "暴投得分"},
        {"HitterAcnt": "K2", "BattingOrder": 2, "SecondBase": "K1", **strike, "PitchCnt": 4, "BallCnt": 1, "StrikeCnt": 1, "HomeScore": 1},
        {"HitterAcnt": "K3", "BattingOrder": 3, "ThirdBase": "K1", **strike, **strikeout, "PitchCnt": 5, "StrikeCnt": 1, "HomeScore": 1},
        {"HitterAcnt": "K3", "BattingOrder": 3, "ThirdBase": "K1", **strike, **strikeout, "PitchCnt": 6, "StrikeCnt": 2, "HomeScore": 1},
        {"HitterAcnt": "K4", "BattingOrder": 3, "ThirdBase": "K1", **strikeout, "PitchCnt": 6, "StrikeCnt": 2, "HomeScore": 1,
         "IsChangePlayer": "1", "Content": "更換代打：測打"},
        {"HitterAcnt": "K4", "BattingOrder": 3, "ThirdBase": "K1", **strike, **strikeout, "PitchCnt": 7, "StrikeCnt": 3, "HomeScore": 1},
        {"HitterAcnt": "K5", "BattingOrder": 4, "OutCnt": 1, **strike, "PitchCnt": 8, "StrikeCnt": 1, "HomeScore": 1},
        {"HitterAcnt": "K6", "BattingOrder": 5, "OutCnt": 2, "InningSeq": 1, **ball, "PitchCnt": 9, "BallCnt": 1, "HomeScore": 1},
        {"HitterAcnt": "K6", "BattingOrder": 5, "OutCnt": 2, "InningSeq": 1, **strike, "PitchCnt": 10, "BallCnt": 1, "StrikeCnt": 1,
         "HomeScore": 1},
    ]
    return [{**OFFICIAL, **row, "MainEventNo": f"01{at:02d}000000"} for at, row in enumerate(rows, 1)]


PLATE = {"K1": 1, "K2": 1, "K3": 1, "K4": 0, "K5": 1, "K6": 1}


class Published(Exception):
    """走到提交了：這一次會寫進正式表。"""


class Plays:
    def __init__(self, monkeypatch):
        self.version, self.released = 0, []
        self.run_at = datetime.now().astimezone() + timedelta(minutes=9)
        with db.conn() as c:
            for kind in "AD":
                for side in ("batting", "pitching"):
                    _insert(c, f"{side}_splits_career_base", kind_code=kind, acnt="OLD", item_group_code="1", item_index=1,
                            item_name="主場", plate_appearances=3)
            _insert(c, "games", year=YEAR, kind_code="A", game_season_code="1", game_sno=SNO, game_date=date(YEAR, 7, 5), venue="大巨蛋",
                    home_team_code="H", home_team_name="主隊", away_team_code="V", away_team_name="客隊", home_score=1, away_score=2)
            for player in (*PLATE, "Q1"):
                _insert(c, "players", id=player, name=player, bats="右打", throws="右投", country="中華民國")
            for player, count in PLATE.items():
                _insert(c, "batting_gamelog", year=YEAR, kind_code="A", game_sno=SNO, hitter_acnt=player, visiting_home_type="2",
                        plate_appearances=count, **LINE)
            _insert(c, "pitching_gamelog", year=YEAR, kind_code="A", game_sno=SNO, pitcher_acnt="Q1", visiting_home_type="1",
                    role_type="先發", inning_pitched_cnt=9, inning_pitched_div3=0, plate_appearances=5, earned_runs=1, so=6)
        splits_calc.build_career(YEAR)
        with db.conn() as c:
            self.anchor = lane.career_base_fingerprint(c)
        self.official(_events())
        self.finish = lane._finish
        self.remember()
        release = lane._release

        def watch(*args):
            result = release(*args)
            self.released.append(result)
            return result

        def stop(*_):
            raise Published
        monkeypatch.setattr(lane, "_release", watch)
        monkeypatch.setattr(lane, "_finish", stop)

    def remember(self):
        """真的重算並提交一次，留下逐場紀錄；鍵的去留不在這裡判斷。"""
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(lane, "_finish", self.finish)
            patch.setattr(lane, "_release", lambda *_: {})
            self.memory = lane._rebuild(SimpleNamespace(retain_lock=False), YEAR, "A", self.anchor, None, self.run_at)["basis"]

    def official(self, events, *, stated=None):
        """照官方原文寫表並留下新的來源版本。``stated`` 指定來源紀錄裡「沒有明確給值的欄位」，預設用真的解析。"""
        self.version += 1
        sha = f"{self.version:08x}" * 8
        rows = gamelog._livelog_rows(YEAR, "A", SNO, events)
        missing = stated if stated is not None else getattr(gamelog, "unstated_fields", lambda _: [])(events)
        with db.conn() as c:
            c.execute("DELETE FROM cpbl.game_livelog WHERE (year, kind_code, game_sno) = (%s, 'A', %s)", (YEAR, SNO))
            c.cursor().executemany(f"INSERT INTO cpbl.game_livelog ({gamelog._LL_COLS}) VALUES "
                                   f"({','.join(['%s'] * len(gamelog._LL_COLS.split(',')))})", rows)
            revision = c.execute("INSERT INTO cpbl.game_recap_source_revisions (year, kind_code, game_sno, source_kind, source_sha256, "
                                 "parser_version) VALUES (%s, 'A', %s, 'livelog', %s, 'x') RETURNING id", (YEAR, SNO, sha)).fetchone()[0]
            c.execute("DELETE FROM cpbl.game_recap_builds WHERE (year, kind_code, game_sno) = (%s, 'A', %s)", (YEAR, SNO))
            c.execute("DELETE FROM cpbl.game_source_revisions WHERE source = 'livelog'")
            c.execute("INSERT INTO cpbl.game_recap_builds (build_id, year, kind_code, game_sno, livelog_revision_id, builder_version, "
                      "taxonomy_version, state) VALUES (gen_random_uuid(), %s, 'A', %s, %s, 'x', 'x', 'published')", (YEAR, SNO, revision))
            record_source_revision(year=YEAR, kind_code="A", game_sno=SNO, source="livelog", outcome="available", row_count=len(rows),
                                   source_version=sha, connection=c,
                                   detail={"livelog_manifest_sha256": sha, "livelog_residual_rows": 0, "unstated_fields": missing})

    def verdict(self):
        """重算這一次會怎樣：``same`` 沒有鍵消失、``released`` 放行、``held`` 擋下。交易一律回滾。"""
        self.released.clear()
        try:
            lane._rebuild(SimpleNamespace(retain_lock=False), YEAR, "A", self.anchor, self.memory, self.run_at)
        except Published:
            return "released" if self.released else "same"
        except ValueError as error:
            return "held" if str(error) in (HELD, "derived_splits_pitcher_missing") else str(error)
        raise AssertionError("沒有重算")


@pytest.fixture
def plays(isolated_db, monkeypatch):  # noqa: F811
    return Plays(monkeypatch)


def _changed(events, at, **fields):
    return [{**event, **fields} if index == at else event for index, event in enumerate(events)]


def _inserted(events, at, **fields):
    """在第 ``at`` 列之後多一筆官方補登的非投球事件，其餘內容照抄那一列。"""
    extra = {**events[at], "MainEventNo": events[at]["MainEventNo"][:-1] + "5", "IsStrike": "0", "IsBall": "0", "Content": "牽制", **fields}
    return [*events[:at + 1], extra, *events[at + 1:]]


def _correction(events):
    """真的官方更正：K5 那個打席是兩人出局，不是一人出局。"""
    return [{**event, "OutCnt": 2} if event["HitterAcnt"] == "K5" else event for event in events]


FIELDS = [name for name in OFFICIAL if name not in ("DefendStationCode", "HitterName", "PitcherName", "CatcherAcnt", "CatcherName",
                                                     "IsScoreCnt", "IsSpecialEvent")]


def test_the_corrected_game_is_released_when_nothing_is_missing(plays):
    plays.official(_events())
    assert plays.verdict() == "same"
    plays.official(_correction(_events()))
    assert plays.verdict() == "released"
    for at in range(len(_events())):                                     # 補登一筆完整的事件，更正照樣成立
        plays.official(_correction(_inserted(_events(), at)))
        assert plays.verdict() == "released", at


def test_the_reviewed_case_a_late_event_without_a_score(plays):
    """打席中途已經領先；之後補進一筆比分是空的事件，落在末球前面，比分分項就會退回打席開始時的「相同」。"""
    plays.official(_inserted(_events(), 3, VisitingScore=None, HomeScore=None))
    assert plays.verdict() == "held"


@pytest.mark.parametrize("make", [_changed, _inserted], ids=["blanked", "inserted"])
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.usefixtures("key_guard_alone")
def test_no_blank_value_is_ever_released(plays, field, make):
    """每一列、每一欄：官方沒給（或給空字串）時，只要有鍵消失就擋。壘包的空字串是官方明說沒有人，不算缺。"""
    for at in range(len(_events())):
        for value in (None,) if field in BASES else (None, ""):
            plays.official(make(_events(), at, **{field: value}))
            assert plays.verdict() in ("same", "held"), (at, value)


@pytest.mark.parametrize("make", [_changed, _inserted], ids=["blanked", "inserted"])
@pytest.mark.parametrize("field", FIELDS)
@pytest.mark.usefixtures("key_guard_alone")
def test_a_blank_value_elsewhere_stops_a_real_correction_too(plays, field, make):
    """同一場真的有更正，但有任何一格官方沒給：整場都不能當作證明。"""
    for at in range(len(_events())):
        plays.official(make(_correction(_events()), at, **{field: None}))
        assert plays.verdict() == "held", at


@pytest.mark.parametrize("field", [name for name in FIELDS if name not in BASES])
@pytest.mark.usefixtures("key_guard_alone")
def test_the_stored_rows_are_checked_as_well(plays, field):
    """來源紀錄說都有給值，但表裡那一格是空的：以表裡的為準，因為重算讀的是表。"""
    for at in range(len(_events())):
        plays.official(_changed(_correction(_events()), at, **{field: None}), stated=[])
        assert plays.verdict() == "held", at


def test_a_source_that_never_said_what_it_stated_proves_nothing(plays):
    """舊的來源紀錄沒有這一項：不知道有沒有缺，不能當成齊全。"""
    plays.official(_correction(_events()))
    with db.conn() as c:
        c.execute("UPDATE cpbl.game_source_revisions SET detail = detail - 'unstated_fields' WHERE source = 'livelog'")
    assert plays.verdict() == "held"


@pytest.mark.parametrize(("base", "at"), [("SecondBase", 4), ("ThirdBase", 8)])
def test_an_explicitly_empty_base_is_a_correction(plays, base, at):
    """官方把壘上的人拿掉（空字串）是明確的更正，要能放行，不然合法更正會讓分項一直停著。"""
    events = [{**event, base: ""} for event in _events()]
    assert events[at][base] == "" != _events()[at][base]
    plays.official(events)
    assert plays.verdict() == "released"


def test_a_score_read_from_the_wrong_row_is_not_proof(plays):
    """末球前一列的打者是空字串：那一列不屬於這個打席，比分就會讀到更前面一列，和實際的前一刻不同。"""
    events = _events()
    plays.official(_changed(events, 3, HitterAcnt=""))
    assert plays.verdict() == "held"
    plays.official(_correction(_changed(events, 3, HitterAcnt="", HomeScore=0)))     # 比分沒變的空列不影響
    assert plays.verdict() == "released"


def test_a_meeting_without_any_versus_split_is_still_a_meeting(plays):
    """打席中途換投：先投的那位對上打者，但打席不記在他身上。之後打者的投打別與國籍不見了，VS. 分項一項都沒有，
    不代表兩人沒有對上；同一場又有真的更正時，不能拿來解釋。"""
    def relieved(events):
        return [event if event["HitterAcnt"] == "K3" else {**event, "PitcherAcnt": "Q2"} for event in events]
    with db.conn() as c:
        _insert(c, "players", id="Q2", name="Q2", bats="右打", throws="右投", country="中華民國")
        c.execute("UPDATE cpbl.pitching_gamelog SET plate_appearances = 0 WHERE pitcher_acnt = 'Q1'")
        _insert(c, "pitching_gamelog", year=YEAR, kind_code="A", game_sno=SNO, pitcher_acnt="Q2", visiting_home_type="1",
                role_type="中繼", inning_pitched_cnt=9, inning_pitched_div3=0, plate_appearances=5, earned_runs=1, so=6)
    plays.official(relieved(_events()))
    plays.remember()
    plays.official(relieved(_correction(_events())))
    assert plays.verdict() == "released"
    with db.conn() as c:
        c.execute("UPDATE cpbl.players SET bats = NULL, country = NULL WHERE id = 'K3'")
    assert plays.verdict() == "held"


# ── 檢查的欄位＝重算實際讀的欄位 ─────────────────────────────────────────────

def _readings():
    support = splits_calc.Support()
    everyone = None
    tables = splits_calc.calc_t2(YEAR, "A", everyone, everyone, support)[:3]
    return ({key: dict(count) for table in tables for key, count in table.items()}, support.items, dict(support.plate))


def test_the_checked_columns_cover_everything_the_rebuild_reads(plays):
    """逐列逐欄把資料庫的值換掉或清空，看重算結果變不變；會變的欄位都必須在檢查清單裡。"""
    base, read = _readings(), set()
    with db.conn() as c:
        columns = c.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'cpbl' "
                            "AND table_name = 'game_livelog' AND column_name NOT IN ('year', 'kind_code', 'game_sno')").fetchall()
        events = [row[0] for row in c.execute("SELECT main_event_no FROM cpbl.game_livelog ORDER BY 1").fetchall()]
    other = {"integer": (2, 0), "boolean": (True, False), "text": ("三振", "K9", "1", "")}
    for column, kind in columns:
        for event in events:
            for value in (*other[kind], None):
                if column == "main_event_no" and value is None:
                    continue
                with db.conn() as c:
                    old = c.execute(f"SELECT {column} FROM cpbl.game_livelog WHERE main_event_no = %s", (event,)).fetchone()[0]
                    c.execute(f"UPDATE cpbl.game_livelog SET {column} = %s WHERE main_event_no = %s", (value, event))
                try:
                    if _readings() != base:
                        read.add(column)
                except KeyError:
                    read.add(column)                                     # 分項名稱查不到，也是讀了
                with db.conn() as c:
                    c.execute(f"UPDATE cpbl.game_livelog SET {column} = %s WHERE main_event_no = %s",
                              (old, value if column == "main_event_no" else event))
                if column in read:
                    break
            if column in read:
                break
    assert _readings() == base
    assert read <= set(gamelog.STATED), read - set(gamelog.STATED)
    assert read >= {"main_event_no", "inning_seq", "visiting_home_type", "out_cnt", "hitter_acnt", "pitcher_acnt", "is_strike", "is_ball",
                    "visiting_score", "home_score", "first_base", "second_base", "third_base", "batting_action_name", "batting_order",
                    "strike_cnt", "action_name", "is_change_player"}


def test_the_merge_step_reads_nothing_outside_the_list():
    """代打合併另外讀的欄位：直接看它的查詢；多讀一欄就要一起納入檢查。"""
    from cpbl.ingest import splits_pa_merge

    assert {name.strip() for name in splits_pa_merge._FETCH_COLS.split(",")} - {"game_sno"} == set(gamelog.STATED)


def test_each_listed_column_is_filled_from_the_field_it_names():
    names = gamelog._LL_COLS.split(",")
    event = _events()[3]
    base = dict(zip(names, gamelog._livelog_rows(YEAR, "A", SNO, [event])[0], strict=True))
    for column, field in gamelog.STATED.items():
        if column == "main_event_no":
            continue
        got = dict(zip(names, gamelog._livelog_rows(YEAR, "A", SNO, [{**event, field: "1" if column.startswith("is_") else "7"}])[0], strict=True))
        assert [name for name in names if got[name] != base[name]] == [column]


def test_unstated_fields_reads_the_official_text():
    events = _events()
    assert gamelog.unstated_fields(events) == []
    assert gamelog.unstated_fields(_changed(events, 2, FirstBase=None)) == ["first_base"]
    assert gamelog.unstated_fields([{key: value for key, value in event.items() if key != "SecondBase"} for event in events]) == ["second_base"]
    assert gamelog.unstated_fields(_changed(events, 2, FirstBase="")) == []
    assert gamelog.unstated_fields(_changed(events, 2, MainEventNo="")) == ["main_event_no"]     # 沒有事件號的列根本不會寫進表


# ── 兩個真正的寫入端都要留下這項紀錄 ─────────────────────────────────────────

@pytest.mark.parametrize("missing", [None, "FirstBase"])
def test_the_stats_writer_records_what_was_not_stated(plays, monkeypatch, missing):
    events = _events() if missing is None else _changed(_events(), 2, **{missing: None})
    monkeypatch.setattr(vps_stats_canonical.pa_build, "box_counts_from_pas", lambda *_: ({}, {}))
    pair = vps_stats_canonical._event_pair((YEAR, "A", SNO), {"LiveLog": events}, {"batting_gamelog": [], "pitching_gamelog": []},
                                           {"away_score": 0, "home_score": 1})
    assert _recorded(pair) == ([] if missing is None else ["first_base"])


@pytest.mark.parametrize("missing", [None, "ThirdBase"])
def test_the_official_site_writer_records_what_was_not_stated(plays, monkeypatch, missing):
    from cpbl.ingest import pi_www_residual, www_fetch

    events = [{**event, "Year": YEAR, "KindCode": "A", "GameSno": SNO} for event in
              (_events() if missing is None else _changed(_events(), 2, **{missing: None}))]
    monkeypatch.setattr(www_fetch, "read_response", lambda *_: json.dumps({"Success": True, "LiveLogJson": json.dumps(events)}).encode())
    at = datetime.now().astimezone()
    ticket = {"game": [YEAR, "A", SNO], "fields": {}, "event_pair": True, "reference_sha256": "0" * 64,
              "start": (at - timedelta(minutes=1)).isoformat(), "end": (at + timedelta(minutes=1)).isoformat()}
    index = {"entries": [{"http_status": 200, "require_ok": True}, {"http_status": 200, "at": at.isoformat()}]}
    pair = pi_www_residual.project_verified(ticket, "0" * 64, at, None, index)["event_pair"]
    assert _recorded(pair) == ([] if missing is None else ["third_base"])


def _recorded(pair):
    with db.conn() as c:
        c.execute("DELETE FROM cpbl.game_livelog WHERE game_sno = %s", (SNO,))
        assert www._pair(c, (YEAR, "A", SNO), pair, {"game_livelog": [], "game_livelog_extra": []}, None) == "verified"
        return c.execute("SELECT detail->'unstated_fields' FROM cpbl.game_source_revisions WHERE source_version = %s",
                         (pair["source_sha256"],)).fetchone()[0]


def test_a_packet_from_before_this_record_is_still_accepted(plays):
    """已經在主機上等著的收件沒有這一項：照收，只是不能拿來證明更正。"""
    pair = {"columns": {"game_livelog": gamelog._LL_COLS.split(","), "game_livelog_extra": gamelog._LL_EXTRA_COLS.split(",")},
            "data": {"game_livelog": [list(row) for row in gamelog._livelog_rows(YEAR, "A", SNO, _events())], "game_livelog_extra": []},
            "source_sha256": "a" * 64}
    assert _recorded(pair) is None


@pytest.mark.parametrize("name", ["2026-D-163", "2026-D-118", "2026-C-4"])
def test_real_responses_of_this_season_state_every_field(name):
    """官網真實回應（已留存的 2026 年場次）每一格都有給值；這項要求不會讓正常的場次永遠無法更正。"""
    path = Path(__file__).parent / "fixtures/livelog_357_www" / f"{name}.json.gz"
    found = json.loads(gzip.decompress(path.read_bytes()))["LiveLogJson"]
    assert gamelog.unstated_fields(json.loads(found) if isinstance(found, str) else found) == []
