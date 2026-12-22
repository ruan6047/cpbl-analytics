"""#478：官方已完賽、逐球 0 筆、也沒標示略過的場次，先建打席與分項；逐球到了再重建打席。

官方單場回應是照真實結構寫的合成資料；解析、入庫、打席、分項與進度檔都走真的每日流程。
資料庫部分需要 ``CPBL_ISOLATED_TEST_DSN``。
"""

from __future__ import annotations

import copy
import json
from datetime import UTC, date, datetime, timedelta

import httpx
import pytest

from cpbl import db
from cpbl.ingest import vps_derived, vps_pitch_reconcile, vps_season_daily, vps_stats_canonical
from cpbl.ingest import vps_season_pipeline as pipeline
from tests import test_vps_splits_correction_478 as season_data
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_vps_season_clock_478 import YEAR, _at, _official, _years, host  # noqa: F401

CANONICAL = vps_stats_canonical.execute
WAITING = "derived_tracking_pending"
OFF, ON, TEAMS = "0", "1", {"1": "AEO011", "2": "ACN011"}


def _event(kind, sno, half, order, n, count, *, score, action):
    side, other = TEAMS[half], TEAMS["2" if half == "1" else "1"]
    name = {"三振": "三振", "全壘打": "全打"}[action]
    return {"Year": str(YEAR), "KindCode": kind, "GameSno": sno, "MainEventNo": f"01{half}0{n:03d}000", "InningSeq": 1,
            "VisitingHomeType": half, "BattingOrder": order, "HitterLineup": order, "PitchCnt": n, "BallCnt": 0,
            "StrikeCnt": min(count, 3), "OutCnt": 0, "IsBall": OFF, "IsStrike": ON, "ActionName": action,
            "BattingActionName": name, "IsScoreCnt": ON if score else OFF, "VisitingScore": 0, "HomeScore": score,
            "IsChangePlayer": OFF, "IsSpecialEvent": OFF, "FirstBase": "", "SecondBase": "", "ThirdBase": "",
            "Content": "全壘打。1分打點。" if action == "全壘打" else "揮棒落空。", "HitterAcnt": f"{side}H{order}",
            "HitterName": f"測試{order}", "PitcherAcnt": f"{other}P1", "PitcherName": "測投", "CatcherAcnt": f"{other}C1",
            "CatcherName": "測捕", "DefendStationCode": "DH", "HitterDefendStation": OFF, "Trackman": None}


def _official_game(kind, sno, day):
    """一局的比賽：客隊三上三下，主隊第一棒全壘打後三次三振，1 比 0。"""
    events = [_event(kind, sno, "1", order, 3 * order + ball - 3, ball, score=0, action="三振")
              for order in (1, 2, 3) for ball in (1, 2, 3)]
    events.append(_event(kind, sno, "2", 1, 1, 0, score=1, action="全壘打"))
    events += [_event(kind, sno, "2", order, 3 * order + ball - 5, ball, score=1, action="三振")
               for order in (2, 3, 4) for ball in (1, 2, 3)]
    for event in events:
        event["OutCnt"] = event["BattingOrder"] - (1 if event["VisitingHomeType"] == "1" else 2)
    for event in events[9:10]:
        event["OutCnt"] = 0

    def hitter(half, order):
        homer = int(half == "2" and order == 1)
        zero = dict.fromkeys(("OneBaseHitCnt", "TwoBaseHitCnt", "ThreeBaseHitCnt", "DoublePlayBatCnt", "SacrificeHitCnt",
                              "SacrificeFlyCnt", "BasesONBallsCnt", "IntentionalBasesONBallsCnt", "HitBYPitchCnt",
                              "StealBaseOKCnt", "StealBaseFailCnt"), 0)
        return {**zero, "HitterAcnt": f"{TEAMS[half]}H{order}", "HitterName": f"測試{order}", "Lineup": order,
                "PlateAppearances": 1, "HitCnt": 1, "HittingCnt": homer, "HomeRunCnt": homer, "RunBattedINCnt": homer,
                "ScoreCnt": homer, "StrikeOutCnt": 1 - homer}

    def pitcher(half):
        given = int(half == "1")
        zero = dict.fromkeys(("BasesONBallsCnt", "IntentionalBasesONBallsCnt", "HitBYPitchCnt", "WildPitchCnt", "BalkCnt",
                              "ReliefPointCnt", "InningPitchedDiv3Cnt"), 0)
        return {**zero, "PitcherAcnt": f"{TEAMS[half]}P1", "PitcherName": "測投", "RoleType": "先發", "InningPitchedCnt": 1,
                "PlateAppearances": 3 + given, "PitchCnt": 9 + given, "StrikeCnt": 9 + given, "HittingCnt": given,
                "HomeRunCnt": given, "StrikeOutCnt": 3, "RunCnt": given, "EarnedRunCnt": given, "IsSaveOK": OFF,
                "IsSaveFail": OFF}

    def team(half, score, hitters):
        return {"Team": {"Code": TEAMS[half], "Name": TEAMS[half]}, "Score": score, "HittingCnt": score,
                "InningScore": [{"Seq": 1, "Score": str(score)}], "Hitters": [hitter(half, n) for n in hitters],
                "Pitchers": [pitcher(half)]}

    return {"GameId": f"{YEAR}-{kind}-{sno}", "KindCode": kind, "GameSno": sno, "GameStatus": "FINISHED", "SkipTrackman": False,
            "PreExeDate": f"{day}T18:05:00", "Visiting": team("1", 0, (1, 2, 3)), "Home": team("2", 1, (1, 2, 3, 4)),
            "LiveLog": events}


def _track(payload, upto=None, **damage):
    """補上逐球；``upto`` 只補前幾球，``damage`` 弄壞帶逐球的事件。"""
    payload = copy.deepcopy(payload)
    for event in payload["LiveLog"][:upto]:
        event["Trackman"] = {"Play": {"PitchTag": {"PitchCall": "StrikeSwinging", "TaggedPitchType": "Fastball"}},
                             "Pitch": {"Release": {"RelSpeed": 140.5}, "Location": {"PlateLocSide": 0.1, "PlateLocHeight": 0.8}}}
        event.update(damage)
    return payload


# ── 官方回應算不算「0 筆」：不連資料庫

def _state(payload):
    raw = json.dumps(payload).encode()
    seen = vps_pitch_reconcile.OfficialGame(raw, vps_pitch_reconcile._sha(raw), datetime.now(UTC))
    return vps_pitch_reconcile._official((YEAR, payload["KindCode"], payload["GameSno"]), seen)[0]


def test_only_a_finished_game_without_any_tracking_counts_as_zero():
    game = _official_game("D", 1, date(YEAR, 4, 1))
    assert _state(game) == "final_zero_pending"
    assert _state({**game, "SkipTrackman": None}) == "final_zero_pending"
    assert _state({**game, "SkipTrackman": True}) == "official_no_equipment"
    assert _state({**game, "GameStatus": "START"}) == "not_final"
    assert _state(_track(game)) == "final_observed"


@pytest.mark.parametrize("skip", [False, True])
@pytest.mark.parametrize("damage", [{"PitchCnt": None}, {"PitcherAcnt": ""}, {"GameSno": None}])
def test_tracking_that_cannot_be_read_is_not_zero(damage, skip):
    game = _track(_official_game("D", 1, date(YEAR, 4, 1)), 1, **damage)
    assert _state({**game, "SkipTrackman": skip}) == "final_unreadable_pending"


# ── 每日流程

class Lane:
    def __init__(self, host):  # noqa: F811
        self.host, self.served, self.asked = host, {}, []

    def play(self, kind, sno, day, *, tracked=False):
        payload = _official_game(kind, sno, day)
        with db.conn() as c:
            season_data._insert(c, "games", year=YEAR, kind_code=kind, game_season_code="1", game_sno=sno, game_date=day,
                                venue="新莊", home_team_code=TEAMS["2"], home_team_name="主隊", away_team_code=TEAMS["1"],
                                away_team_name="客隊", home_score=1, away_score=0)
            _official(c, YEAR, kind, sno, day)
        self.served[payload["GameId"]] = _track(payload) if tracked else payload
        return payload

    def serve(self, answer, game=None):
        self.served[(game or answer)["GameId"]] = answer

    def day(self, month, day):
        """跑一輪，回 (退出碼, 各場打席動作, 各賽別分項結果, 覆蓋待補)。"""
        self.host.clock.at, self.asked = _at(month, day), []
        code, self.detail = self.host.run()
        return (code, {name: item["action"] for name, item in self.detail.get("pa_results", {}).items()},
                {kind: item["state"] for kind, item in self.detail.get("splits_results", {}).items()},
                self.detail.get("coverage_pending", {}))


@pytest.fixture
def lane(host, monkeypatch):  # noqa: F811
    lane, policy = Lane(host), host.policy
    for module in (vps_derived, vps_stats_canonical, vps_pitch_reconcile):
        monkeypatch.setattr(module, "datetime", host.clock.python())
    monkeypatch.setattr(host, "policy", lambda: {**policy(), "daily": ["canonical", "pa", "labels", "splits"]})

    class Source:
        def __init__(self, _client):
            pass

        def fetch_game(self, game_id):
            lane.asked.append(game_id)
            if isinstance(lane.served[game_id], Exception):
                raise lane.served[game_id]
            return copy.deepcopy(lane.served[game_id])

    def canonical(*args):
        found = CANONICAL(*args)
        with db.conn() as c:     # 壘打數平時由官網 box 補，stats 沒有
            c.execute("UPDATE cpbl.batting_gamelog SET total_bases = 4 * home_runs WHERE total_bases IS NULL")
        return found

    monkeypatch.setattr(vps_stats_canonical, "StatsLiveSource", Source)
    monkeypatch.setattr(vps_stats_canonical, "execute", canonical)
    return lane


def _plate(kind, sno):
    """現行打席：(建置代號, 各種逐球狀態的打席數)。"""
    with db.conn() as c:
        rows = c.execute("SELECT b.build_id::text, p.tracking_availability, count(*) FROM cpbl.game_recap_builds b "
                         "JOIN cpbl.game_plate_appearances p USING (build_id) WHERE (b.year, b.kind_code, b.game_sno) = (%s, %s, %s) "
                         "AND b.state = 'published' GROUP BY 1, 2", (YEAR, kind, sno)).fetchall()
    assert len({row[0] for row in rows}) <= 1
    return (rows[0][0], {row[1]: row[2] for row in rows}) if rows else (None, {})


def _season():
    """2027 各表的列數與雜湊；重抓會更新「看過幾次、最後看到的時間」，那兩欄不算重寫。"""
    with db.conn() as c:
        seen = c.execute("SELECT jsonb_agg(to_jsonb(t) - '{last_seen_at,seen_count}'::text[] ORDER BY id) FROM cpbl.game_source_revisions t "
                         "WHERE year = %s", (YEAR,)).fetchone()
    return {**_years(YEAR), "game_source_revisions": seen}


def _splits(kind):
    with db.conn() as c:
        return c.execute("SELECT count(*), md5(string_agg((to_jsonb(t) - 'updated_at')::text, chr(10) ORDER BY t::text)) FROM cpbl.batting_splits t "
                         "WHERE (year, kind_code) = (%s, %s)", (YEAR, kind)).fetchone()


@pytest.mark.parametrize("kind", ["A", "D"])
def test_builds_first_then_rebuilds_once_when_tracking_arrives(lane, kind):
    past, name = _years(), f"{kind}-1"
    game = lane.play(kind, 1, date(YEAR, 4, 1))

    assert lane.day(4, 2) == (69, {name: "publish"}, {kind: "verified"}, {name: WAITING})
    first, tracked = _plate(kind, 1)
    assert tracked == {"source_missing": 7}
    splits = _splits(kind)
    assert splits[0] > 0
    with db.conn() as c:                         # 逐場加總的群（1、8、9）與逐打席重建的群都要有
        groups = {row[0] for row in c.execute("SELECT DISTINCT item_group_code FROM cpbl.batting_splits "
                                              "WHERE (year, kind_code) = (%s, %s)", (YEAR, kind)).fetchall()}
    assert groups >= {"1", "8", "9", "4", "5", "6", "7"}

    # 逐球還沒到：每天再抓、每天回報待補，打席與分項都不重寫。
    before = _season()
    for day in (3, 6, 20):
        assert lane.day(4, day) == (69, {}, {}, {name: WAITING})
        assert lane.asked == [f"{YEAR}-{name}"]
    assert _season() == before and _plate(kind, 1)[0] == first

    lane.serve(_track(game))
    code, built, again, waiting = lane.day(4, 21)
    assert (built, waiting) == ({name: "publish"}, {name: "tracking_coverage_pending"}) and code == 69   # 球數不足 50，球種組仍待補
    second, tracked = _plate(kind, 1)
    assert second != first and tracked == {"available": 7}
    assert again == {kind: "verified"} and _splits(kind) == splits      # 分項重算一次；不讀逐球，所以數字相同

    before = _season()
    assert lane.day(4, 22)[1] == {} and _season() == before
    assert _years() == past              # 2026 以前的列


@pytest.mark.parametrize("kind", ["A", "D"])
def test_other_games_of_the_day_are_not_held(lane, kind):
    lane.play(kind, 1, date(YEAR, 4, 1))
    lane.play(kind, 2, date(YEAR, 4, 1), tracked=True)
    assert lane.day(4, 2)[1:3] == ({f"{kind}-1": "publish", f"{kind}-2": "publish"}, {kind: "verified"})
    assert _plate(kind, 1)[1] == {"source_missing": 7} and _plate(kind, 2)[1] == {"available": 7}
    lane.play(kind, 3, date(YEAR, 4, 2), tracked=True)      # 隔天的新比賽，分項照常更新
    assert lane.day(4, 3)[1:3] == ({f"{kind}-3": "publish"}, {kind: "verified"})


def _unreadable(game):
    return _track(game, 1, PitchCnt=None)


def _unfinished(game):
    return {**game, "GameStatus": "START"}


@pytest.mark.parametrize("answer", [
    lambda _: httpx.ConnectError("refused"), _unreadable, _unfinished,
    lambda game: {**_track(game), "SkipTrackman": True},
], ids=["fetch-failed", "unreadable", "not-finished", "marked-skipped-but-has-tracking"])
@pytest.mark.parametrize("kind", ["A", "D"])
def test_anything_but_a_confirmed_zero_is_still_held(lane, kind, answer):
    game = lane.play(kind, 1, date(YEAR, 4, 1))
    lane.serve(answer(game), game)
    code, built, _, waiting = lane.day(4, 2)
    assert code == 69 and built == {} and f"{kind}-1" in waiting and _plate(kind, 1) == (None, {})
    lane.serve(game)                                       # 隔天確認真的是 0 筆，才建
    assert lane.day(4, 3)[1:3] == ({f"{kind}-1": "publish"}, {kind: "verified"})


def test_yesterdays_zero_does_not_count_when_todays_fetch_fails(lane):
    """前一天確認過 0 筆但打席當時建不起來；今天抓不到就不能沿用昨天的結論。"""
    game = lane.play("D", 1, date(YEAR, 4, 1))
    short = copy.deepcopy(game)
    short["LiveLog"] = short["LiveLog"][:-1]               # 逐打席少一球：與 box 對不上，不入庫
    short["LiveLog"][-1]["HomeScore"] = 0
    lane.serve(short)
    assert lane.day(4, 2)[1] == {}
    lane.serve(game)
    with db.conn() as c:
        detail = vps_stats_canonical.publish(c, (YEAR, "D", 1), game)       # 逐打席改由別的來源補齊
        c.execute("UPDATE cpbl.batting_gamelog SET total_bases = 4 * home_runs WHERE total_bases IS NULL")
    assert detail["state"] == "verified"
    lane.serve(httpx.ConnectError("refused"), game)
    assert lane.day(4, 3)[1::2] == ({}, {"D-1": WAITING})
    lane.serve(game)
    assert lane.day(4, 4)[1] == {"D-1": "publish"}


def test_partial_tracking_keeps_its_existing_holds(lane):
    """只到一部分：不當成 0 筆，也不進球種；補齊後打席更新。"""
    game = lane.play("A", 1, date(YEAR, 4, 1))
    lane.serve(_track(game, 4))
    code, built, _, waiting = lane.day(4, 2)
    assert (code, waiting) == (69, {"A-1": "tracking_coverage_pending"}) and built == {"A-1": "publish"}
    assert "source_missing" not in _plate("A", 1)[1] and "mapping_failed" in _plate("A", 1)[1]


def test_tracking_that_lands_between_check_and_write_is_not_overwritten(lane, monkeypatch):
    """判定 0 筆之後、寫入之前逐球剛好到了：這一輪放棄，下一輪用有逐球的資料建。"""
    game, name = lane.play("D", 1, date(YEAR, 4, 1)), "D-1"
    original = vps_derived._pa

    def landed(*args, **kwargs):
        raw = json.dumps(_track(game)).encode()
        seen = vps_pitch_reconcile.OfficialGame(raw, vps_pitch_reconcile._sha(raw), lane.host.clock.at)
        with db.conn() as c:
            vps_pitch_reconcile.reconcile_game(c, (YEAR, "D", 1), approved_games={(YEAR, "D", 1)}, cached=seen)
        return original(*args, **kwargs)

    monkeypatch.setattr(vps_derived, "_pa", landed)
    assert lane.day(4, 2)[1] == {} and lane.detail["held_lanes"]["pa"] == "derived_pa_input_changed"
    monkeypatch.setattr(vps_derived, "_pa", original)
    lane.serve(_track(game))
    assert lane.day(4, 3)[1] == {name: "publish"} and _plate("D", 1)[1] == {"available": 7}


def test_waiting_game_keeps_being_fetched_for_weeks(lane):
    """離開最近兩天的範圍後，仍靠待補清單每天再抓，不會變成靜默。"""
    lane.play("D", 1, date(YEAR, 4, 1))
    for offset in range(0, 40, 13):
        day = date(YEAR, 4, 2) + timedelta(days=offset)
        code, _, _, waiting = lane.day(day.month, day.day)
        assert (code, waiting, lane.asked) == (69, {"D-1": WAITING}, [f"{YEAR}-D-1"])


def test_waiting_game_is_not_buried_under_the_seasons_checked_games(lane, monkeypatch):
    """季中查過的場次比一輪的名額多，缺逐球的仍要每天排到；真的排不到的那天也要回報。"""
    for sno in range(1, 21):
        lane.play("D", sno, date(YEAR, 4, 1), tracked=True)
    for _ in range(3):
        lane.day(4, 2)
    seen = json.loads((lane.host.root / f"vps-season-daily-{YEAR}.json").read_text())["canonical"]
    assert {item["tracking"]["state"] for item in seen.values()} == {"verified"} and len(seen) == 20
    pipeline.save_ledger(lane.host.root / f"vps-season-weekly-{YEAR}.json",
                         {"verified": {name: item["tracking"] for name, item in seen.items()}})
    monkeypatch.setattr(vps_derived, "MAX_GAMES", 6)
    for sno in (200, 201):
        lane.play("D", sno, date(YEAR, 4, 7))
    lane.day(4, 8)
    checked, changed = set(), vps_season_daily._changed_inputs

    def recorded(work, *args, **kwargs):
        checked.update(key[2] for key in work)
        return changed(work, *args, **kwargs)

    monkeypatch.setattr(vps_season_daily, "_changed_inputs", recorded)
    for day in range(10, 16):
        assert lane.day(4, day)[0] == 69 and lane.asked == [f"{YEAR}-D-200", f"{YEAR}-D-201"]
    assert checked == {*range(1, 21), 200, 201}                    # 其他場次照樣輪得到
    monkeypatch.setattr(vps_derived, "MAX_GAMES", 2)               # 名額很少時各半：一場待補輪一次、一場其他
    turns = []
    for day in (17, 18):
        checked.clear()
        assert lane.day(4, day)[0] == 69 and len(checked) == 2 and len(checked & {200, 201}) == 1
        turns += checked & {200, 201}
    assert sorted(turns) == [200, 201]
    monkeypatch.setattr(vps_derived, "MAX_GAMES", 1)               # 沒有名額追它們的日子
    policy = lane.host.policy
    monkeypatch.setattr(lane.host, "policy", lambda: {**policy(), "daily": ["canonical", "pa", "splits"]})
    code, _, _, waiting = lane.day(4, 19)
    assert (code, lane.asked, waiting, lane.detail["still_waiting"]) == (69, [], {}, ["D-200", "D-201"])
