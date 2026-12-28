"""#477：GitHub 每日缺賽果檢查——什麼算缺、回應要符合契約、同一場只通知一次、只動自己的 Issue。全程假資料，不連網、不動 Issue。"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import pytest
import yaml

from scripts import results_check as rc

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "results-check.yml"
NOW = datetime(2027, 5, 12, 13, 43, tzinfo=rc.TAIPEI)


def game(sno=90, *, kind="A", day="2027-05-11", status="scheduled", delay=None, orig=None) -> dict:
    return {"season": int(day[:4]), "kind_code": kind, "game_sno": sno, "game_date": day, "status": status,
            "completed": False, "delay_kind": delay, "orig_date": orig,
            "away_team_name": "統一7-ELEVEn獅", "home_team_name": "樂天桃猿"}


def major(season=2027, **changes) -> dict:
    return {"major": {"season": season, "closed": False, "status": "undecided", "not_needed": [], **changes}}


def summary(*games, as_of="2027-05-12", latest=None, closure=None) -> dict:
    """首頁 API 的回應裡，這支檢查會用到的部分。"""
    latest = latest or as_of
    return {"scope": {"season": None, "kind_code": "A", "kinds": ["A", "E", "C"], "as_of": as_of},
            "availability": {"schedule": {"status": "available"}, "results": {"status": "available"}},
            "freshness": {"as_of": as_of, "last_completed_game_date": latest, "unresolved_games": list(games)},
            "season_close": major(int(latest[:4])) if closure is None else closure}


class Tracker:
    def __init__(self, *issues) -> None:
        self.issues, self.actions = list(issues), []

    def mine(self):
        return self.issues

    def create(self, title, body):
        self.actions.append(("create", title, body))

    def comment(self, issue, body):
        self.actions.append(("comment", issue.number, body))

    def assign(self, number):
        self.actions.append(("assign", number))


def issue(number, *keys, is_open=True, assigned=True):
    return rc.Issue(number, is_open, frozenset(keys), assigned)


# ---------------------------------------------------------------- 什麼算缺

@pytest.mark.parametrize(("name", "now", "games", "missing"), [
    ("休季", datetime(2026, 12, 26, 13, 43, tzinfo=rc.TAIPEI), [], 0),
    ("賽季正常", NOW, [], 0),
    ("賽季缺賽果", NOW, [game()], 1),
    ("2027 開季、標記停在 2026-10-30、賽果齊全", datetime(2027, 3, 29, 13, 43, tzinfo=rc.TAIPEI), [], 0),
])
def test_only_missing_results_open_an_issue(name, now, games, missing):
    tracker = Tracker()
    rc.sync(rc.missing_results(summary(*games, as_of=now.date().isoformat()), now), tracker)
    assert [a[:2] for a in tracker.actions] == [("create", "[自動檢查] 正式站缺賽果")] * missing, name
    if missing:
        body = tracker.actions[0][2]
        assert "- 05/11 例行賽 No.90 統一7-ELEVEn獅 對 樂天桃猿（2027-A-90）" in body
        assert "@" not in body and rc.MARK in body and rc._keys(body) == {"2027-A-90"}
        assert "補齊後請自行關閉" in body


BOUNDARY = [
    (game(), NOW.replace(hour=11, minute=59), False),                # 每日更新的寬限
    (game(), NOW.replace(hour=12, minute=0), True),
    (game(status="final"), NOW, True),
    (game(status="unknown"), NOW, True),
    (game(status="postponed"), NOW, False),
    (game(status="reserved"), NOW, False),
    (game(status="unknown", delay="延賽", orig="2027-05-11"), NOW, False),
    (game(status="unknown", delay="保留", orig="2027-05-11"), NOW, False),
    (game(status="unknown", delay="延賽", orig="2027-04-01"), NOW, True),   # 補賽日也過了
]


@pytest.mark.parametrize(("row", "now", "expected"), BOUNDARY)
def test_boundaries_match_the_site_rule(row, now, expected):
    assert bool(rc.missing_results(summary(row), now)) is expected
    # 同一套判準有兩份（這支腳本不能依賴本專案的套件），所以逐例比對。
    from cpbl import coverage
    if hasattr(coverage, "results_overdue"):
        assert bool(coverage.results_overdue([{**row, "year": row["season"]}], now=now)) is expected


# ---------------------------------------------------------------- 查不到不當成沒事

def test_unusable_data_is_an_error_after_three_tries():
    waits = []
    with pytest.raises(KeyError):
        rc.patiently(lambda: rc.missing_results({}, NOW), waits.append)
    assert waits == [rc.RETRY_SECONDS] * 2


def test_a_temporary_failure_is_retried():
    answers = [OSError("502"), summary(game())]

    def fetch():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert len(rc.patiently(lambda: rc.missing_results(fetch(), NOW), lambda _s: None)) == 1


def test_a_postseason_gap_needs_the_series_state_of_the_same_season():
    """取消的季後場次由 API 依收官判定剔除；沒有那一季的判定就分不出是取消還是缺賽果。"""
    assert len(rc.missing_results(summary(game(kind="C")), NOW)) == 1
    body = summary(game(kind="C"))
    body["season_close"] = None
    with pytest.raises(ValueError):
        rc.missing_results(body, NOW)
    with pytest.raises(ValueError):
        rc.missing_results(summary(game(kind="C"), latest="2026-10-26"), NOW)
    body = summary(game())                    # 例行賽沒有這個問題
    body["season_close"] = None
    assert len(rc.missing_results(body, NOW)) == 1


def test_a_failed_lookup_exits_red_without_touching_issues(monkeypatch, capsys):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    monkeypatch.setattr(rc.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rc, "GitHubIssues", lambda *a: pytest.fail("查不到時不得碰 Issue"))
    assert rc.main(["--create"]) == 1
    assert "沒有完成檢查" in capsys.readouterr().err


# ---------------------------------------------------------------- 同一場只通知一次

@pytest.mark.parametrize(("games", "issues", "actions"), [
    ([game(90)], [issue(1, "2027-A-90")], []),                                       # 已有開著的
    ([game(90)], [issue(1, "2027-A-90", is_open=False)], []),                        # 需求方關掉的不重開
    ([game(90), game(91)], [issue(1, "2027-A-90")], [("comment", 1)]),               # 新場次補在同一張
    ([game(91)], [issue(1, "2027-A-90", is_open=False)], [("create", rc.TITLE)]),
    ([], [issue(1, "2027-A-90")], []),                                               # 補齊了也不自動關
    ([game(91)], [issue(1, "2027-A-90")], [("comment", 1)]),
    ([game(90, day="2027-06-10")], [issue(1, "2027-A-90")], []),                     # 改期後又缺，不再通知
    ([game(90, day="2027-06-10")], [issue(1, "2027-A-90", is_open=False)], []),
    ([], [], []),
])
def test_one_notice_per_game(games, issues, actions):
    tracker = Tracker(*issues)
    rc.sync(games, tracker)
    assert [a[:2] for a in tracker.actions] == actions


def test_comments_list_only_the_new_games():
    tracker = Tracker(issue(1, "2027-A-90"))
    rc.sync([game(90), game(91)], tracker)
    assert rc._keys(tracker.actions[0][2]) == {"2027-A-91"}


# ---------------------------------------------------------------- 只動自己的 Issue

def _row(number, *, login=rc.BOT, title=rc.TITLE, body=f"（2027-A-90）{rc.MARK}", state="open", comments=0):
    return {"number": number, "user": {"login": login}, "title": title, "body": body, "state": state, "comments": comments,
            "assignees": [{"login": "o"}]}


def test_only_our_own_marked_issues_are_considered(monkeypatch):
    calls = []

    def request(url, headers=None, payload=None):
        calls.append(("POST" if payload else "GET", url, payload))
        if "/comments?" in url:
            return [{"user": {"login": rc.BOT}, "body": "（2027-A-91）"}, {"user": {"login": "someone"}, "body": "（2027-A-92）"}]
        return [_row(1, comments=2), _row(2, login="ruan6047"), _row(3, title="需求方改過標題", body=f"（2027-A-93）{rc.MARK}"),
                _row(4, body="（2027-A-90）"), _row(5, body=None), _row(6, state="closed")]
    monkeypatch.setattr(rc, "_request", request)
    tracker = rc.GitHubIssues("o/r", "t", "o", NOW)
    assert tracker.mine() == [issue(1, "2027-A-90", "2027-A-91"), issue(3, "2027-A-93"), issue(6, "2027-A-90", is_open=False)]
    assert [u for _, u, _ in calls if "/comments?" not in u] == [
        "https://api.github.com/repos/o/r/issues?creator=github-actions%5Bbot%5D&state=all"
        "&since=2026-01-01T00:00:00Z&per_page=100&page=1"]

    calls.clear()
    rc.sync([game(94)], tracker)
    assert [(m, u.removeprefix("https://api.github.com/repos/o/r/issues")) for m, u, _ in calls if m != "GET"] == [
        ("POST", "/1/comments")]


def test_too_many_issues_stops_instead_of_duplicating(monkeypatch):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: [_row(1)] * 100)
    with pytest.raises(ValueError):
        rc.GitHubIssues("o/r", "t", "o", NOW).mine()


# ---------------------------------------------------------------- 從頭到尾跑一次（假的正式站與假的 GitHub）

ISSUES = "https://api.github.com/repos/o/r/issues"


class World:
    """回應 `_request` 的每一次呼叫。正式站只准讀首頁 API；GitHub 只准開單、留言、指派。"""

    def __init__(self, monkeypatch, *, now=NOW, body=None, assign="ok") -> None:
        self.body = summary(as_of=now.date().isoformat()) if body is None else body
        self.assign = assign
        self.issues: list[dict] = []
        self.writes: list[tuple] = []

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)
        monkeypatch.setattr(rc, "datetime", Clock)
        monkeypatch.setattr(rc.time, "sleep", lambda _s: None)
        monkeypatch.setattr(rc, "_request", self.request)
        for name, value in (("REPOSITORY", "o/r"), ("TOKEN", "t"), ("REPOSITORY_OWNER", "Owner")):
            monkeypatch.setenv(f"GITHUB_{name}", value)

    def open_issue(self, *lines, number=7, assignees=("Owner",), state="open"):
        self.issues.append({**_row(number, body="\n".join(lines) + rc.MARK, state=state),
                            "assignees": [{"login": a} for a in assignees]})

    def request(self, url, headers=None, payload=None):
        if not url.startswith(ISSUES):
            assert payload is None and url == "https://cpbl.ruan-ruan.com/api/v1/daily/summary"
            return self.body
        path = url.removeprefix(ISSUES)
        if payload is None:
            return [] if "/comments?" in path else self.issues
        self.writes.append(path)
        if path == "":
            self.open_issue(payload["body"], number=len(self.issues) + 100,
                            assignees=payload["assignees"] if self.assign == "ok" else [])
            return {**self.issues[-1], "html_url": "https://github.com/o/r/issues/100"}
        row = next(r for r in self.issues if path.startswith(f"/{r['number']}/"))
        if path.endswith("/assignees") and self.assign != "never":
            row["assignees"] = [{"login": a.lower()} for a in payload["assignees"]]
        return row

    def run(self) -> int:
        self.writes.clear()
        return rc.main(["--create"])


# ---------------------------------------------------------------- 回應的每一欄都要符合契約

GAME = "freshness.unresolved_games.0."
WRONG = {
    # 欄位：錯誤的型別與不合理的值。每一欄另外都測「整欄不見」。
    "scope": [None, []],
    "scope.season": [2026, 2027, "2027"],                               # 我們沒有指定球季
    "scope.kind_code": ["D", None, ["A"]],
    "scope.kinds": [{"A": 0, "E": 0, "C": 0}, "AEC", ["A"], ["D", "F"], ["A", "E", "C", "D"], None],
    "scope.as_of": ["2027-05-11", None],                                # 與 freshness.as_of 對不上
    "availability": [None, []],
    "availability.schedule.status": ["source_missing", None, True, ["available"]],
    "availability.results.status": ["source_missing", "not_started", None, ["available"]],
    "freshness": [None, []],
    "freshness.as_of": [None, 20270512, "20270512", "2027-05-12T00:00:00", "2027-02-30", "2027-05-10", "2027-05-13"],
    "freshness.last_completed_game_date": [None, 20270511, "2027-13-01", "2027-05-13", "2026-10-26", "2025-10-30"],
    "freshness.unresolved_games": [{}, "", None, 0, [[]], ["2027-A-90"], [None]],
    GAME + "season": [None, "2027", 2027.0, True, 2026, 2028],
    GAME + "kind_code": [None, "D", "F", "a", "", 1, ["A"]],
    GAME + "game_sno": [None, "90", 90.0, True, 0, -1],
    GAME + "game_date": [None, 20270511, "20270511", "2027-02-29", "2027-99-99", "2027-05-12", "2027-04-11", "2026-05-11"],
    GAME + "status": [None, "", "cancelled", 1, ["final"]],
    GAME + "completed": [True, None, 0],
    GAME + "delay_kind": [1, "", "取消", ["延賽"], "延賽"],               # 最後一個：有註記卻沒有原定日
    GAME + "orig_date": ["昨天", "2027-02-30", 20270401, "2026-04-01", "2027-04-01"],     # 最後一個：有原定日卻沒有註記
    GAME + "away_team_name": [None, "", 1],
    GAME + "home_team_name": [None, "", 1],
    "season_close": [[], "closed", {}, {"farm": {}}],
    "season_close.major": [None, []],
    "season_close.major.season": [None, "2027", 2027.0, True, 2026, 2025, 2028],
    "season_close.major.closed": [None, 0, "false", True],              # 最後一個：說收官了，狀態卻是未分勝負
    "season_close.major.status": [None, "", "done", ["decided"]],
    "season_close.major.not_needed": [
        None, {}, [None], [{"kind_code": "C", "game_sno": 7}], [{"year": "2027", "kind_code": "C", "game_sno": 7}],
        [{"year": 2026, "kind_code": "C", "game_sno": 7}], [{"year": 2027, "kind_code": "A", "game_sno": 7}],
        [{"year": 2027, "kind_code": "C", "game_sno": "7"}], [{"year": 2027, "kind_code": "C", "game_sno": 0}]],
}
GONE = object()


def broken(path, value) -> dict:
    # 一場延賽中的比賽：不算缺。所以每一種壞法都是「看起來 0 場」，舊寫法最容易放過。
    body = json.loads(json.dumps(summary(game(status="postponed"))))
    *parents, last = [int(k) if k.isdigit() else k for k in path.split(".")]
    node = body
    for key in parents:
        node = node[key]
    if value is GONE:
        del node[last]
    else:
        assert last in node
        node[last] = value
    return body


@pytest.mark.parametrize(("path", "value"), [
    pytest.param(path, value, id=f"{path}={'缺漏' if value is GONE else value!r}")
    for path, values in WRONG.items() for value in (*values, GONE)])
def test_a_field_outside_the_contract_exits_red_and_writes_nothing(monkeypatch, path, value):
    world = World(monkeypatch, body=broken(path, value))
    world.open_issue(line(), assignees=())                               # 平常會補指派；回應不可信時也不做
    assert world.run() == 1 and world.writes == []


@pytest.mark.parametrize("body", [
    summary(as_of="2027-05-10"), summary(as_of="2027-05-13"),                               # 舊的回應；未來的回應
    summary(latest="2025-10-30"),                                                           # 前年之後就沒有賽果
    summary(game(status="postponed", delay="延賽", orig="2026-05-11")),                      # 原定日在別的球季
    summary(game(status="postponed", delay="延賽", orig="2027-02-30")),
    summary(game(status="postponed", delay="取消", orig="2027-05-11")),
])
def test_consistent_but_unreasonable_answers_exit_red(monkeypatch, body):
    """各欄彼此對得上，值仍不合理。"""
    world = World(monkeypatch, body=body)
    assert world.run() == 1 and world.writes == []


@pytest.mark.parametrize("body", [None, [], "", 0])
def test_a_body_that_is_not_an_object_exits_red(monkeypatch, body):
    world = World(monkeypatch)
    world.body = body
    assert world.run() == 1 and world.writes == []


def test_the_table_covers_every_field_the_check_reads():
    """`summary()` 只放檢查會讀的欄位；兩邊要一樣多，加讀一欄就要補一列。"""
    body = summary(game(status="postponed"))

    def paths(node, prefix=""):
        for key, value in node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ():
            yield f"{prefix}{key}"
            yield from paths(value, f"{prefix}{key}.")
    assert rc.missing_results(broken("scope.season", None), NOW) == []   # 沒壞的時候是 0 場
    needed = {p for p in paths(body) if not p.rsplit(".", 1)[-1].isdigit()}
    assert needed == set(WRONG) | {"availability.schedule", "availability.results"}       # 這兩個由下一層的 status 涵蓋


@pytest.mark.parametrize(("name", "now", "latest", "closure"), [
    ("賽季中", NOW, "2027-05-11", major()),
    ("當天剛有完賽", NOW, "2027-05-12", major()),
    ("封王後", datetime(2026, 10, 28, 13, 43, tzinfo=rc.TAIPEI), "2026-10-26", major(
        2026, closed=True, status="decided", not_needed=[{"year": 2026, "kind_code": "C", "game_sno": 7}])),
    ("切回未收官", datetime(2026, 12, 28, 13, 43, tzinfo=rc.TAIPEI), "2026-10-26", major(2026, status="decided")),
    ("跨年當天", datetime(2027, 1, 1, 13, 43, tzinfo=rc.TAIPEI), "2026-10-26", major(2026, closed=True, status="decided")),
    ("開季前一天", datetime(2027, 3, 27, 13, 43, tzinfo=rc.TAIPEI), "2026-10-26", major(2026, closed=True, status="decided")),
    ("開季隔天", datetime(2027, 3, 29, 13, 43, tzinfo=rc.TAIPEI), "2027-03-28", major(2027)),
    ("收官判定讀不到", NOW, "2027-05-11", None),
])
def test_normal_answers_through_the_year_are_accepted(monkeypatch, name, now, latest, closure):
    body = summary(as_of=now.date().isoformat(), latest=latest, closure=closure or {})
    if closure is None:
        body["season_close"] = None
    world = World(monkeypatch, now=now, body=body)
    assert world.run() == 0 and world.writes == [], name


def test_the_server_may_still_be_on_the_previous_day(monkeypatch):
    """正式站的日期可能以 UTC 計：台北清晨，或元旦清晨，回的是前一天。"""
    now = datetime(2027, 1, 1, 6, 0, tzinfo=rc.TAIPEI)
    world = World(monkeypatch, now=now, body=summary(as_of="2026-12-31", latest="2026-10-26"))
    assert world.run() == 0


def test_the_real_endpoint_output_is_accepted(monkeypatch):
    """契約的另一端：真的跑一次首頁 API 的組裝程式，輸出要能通過檢查，而且數得出缺的那一場。"""
    from cpbl.season_close import LeagueClosure
    from tests import test_daily_summary as api

    today = api._TODAY
    past = date.fromordinal(today.toordinal() - 3)
    closure = {"major": LeagueClosure("major", today.year, False, "undecided"),
               "farm": LeagueClosure("farm", None, False, "no_data")}
    rows = [api._game(sno, past, kind=kind, delay=delay, orig=orig) for sno, kind, delay, orig in (
        (90, "A", None, None), (91, "A", "延賽", past), (3, "C", None, None))]
    body, _ = api._run(monkeypatch, api._script(latest=past, next_day=None, scoped=360, games=[], unresolved=rows),
                       closure=closure)
    now = datetime(today.year, today.month, today.day, 13, 43, tzinfo=rc.TAIPEI)
    assert [rc.game_key(g) for g in rc.missing_results(body, now)] == [f"{today.year}-A-90", f"{today.year}-C-3"]


def test_the_allowed_values_match_the_api_code():
    from cpbl import coverage, season_close
    from cpbl.api import helpers
    from cpbl.api.routers import daily

    assert list(rc.KINDS) == helpers.kinds_of("A")
    assert rc.STATUSES == {*helpers._OFFICIAL_STATUS_BY_RAW.values(), "unknown"}
    assert rc.WINDOW_DAYS == daily.UNRESOLVED_WINDOW_DAYS
    if hasattr(coverage, "_DELAY_KINDS"):                    # PR #524 才加
        assert set(rc.DELAYS) == coverage._DELAY_KINDS
    assert season_close.MAJOR == "major"


# ---------------------------------------------------------------- Issue 的讀寫

def line(sno=90, day="2027-05-11"):
    return rc._lines([game(sno, day=day)])


def test_a_malformed_issue_list_is_not_read_as_no_issues(monkeypatch):
    world = World(monkeypatch, body=summary(game()))
    listed = world.request
    monkeypatch.setattr(rc, "_request", lambda url, headers=None, payload=None:
                        {} if payload is None and url.startswith(ISSUES) else listed(url, headers, payload))
    assert world.run() == 1 and world.writes == []


def test_an_unassigned_notice_is_red_and_repaired_next_time_without_a_second_issue(monkeypatch):
    world = World(monkeypatch, body=summary(game()), assign="never")
    assert world.run() == 1                                          # 開了，但沒有人會收到
    assert world.writes == ["", "/100/assignees"]
    assert world.run() == 1                                          # 還是指派不了：繼續紅，不重複開
    assert world.writes == ["/100/assignees"]
    world.assign = "later"
    assert world.run() == 0
    assert world.writes == ["/100/assignees"]
    assert world.run() == 0 and world.writes == []


def test_a_notice_assigned_on_the_second_try_is_fine(monkeypatch):
    world = World(monkeypatch, body=summary(game()), assign="later")
    assert world.run() == 0
    assert world.writes == ["", "/100/assignees"]


@pytest.mark.parametrize("state", ["open", "closed"])
def test_a_rescheduled_game_is_not_notified_again(monkeypatch, state):
    now = datetime(2027, 10, 2, 13, 43, tzinfo=rc.TAIPEI)               # 開季時通知過，十月補賽又缺
    world = World(monkeypatch, now=now, body=summary(game(day="2027-09-30"), as_of="2027-10-02"))
    world.open_issue(rc._lines([game(day="2027-03-30")]), state=state)
    assert world.run() == 0 and world.writes == []


@pytest.mark.parametrize(("now", "since"), [
    (datetime(2027, 11, 20, 13, 43, tzinfo=rc.TAIPEI), "2026-01-01T00:00:00Z"),
    (datetime(2028, 1, 1, 6, 0, tzinfo=rc.TAIPEI), "2027-01-01T00:00:00Z"),       # 這時還可能看到 2027 年 12 月的場次
])
def test_closed_issues_are_searched_back_to_the_start_of_last_season(now, since):
    """首頁 API 只列最近 30 天的場次，球季不跨年；同一場的通知不會早於那一年的元旦。"""
    assert rc.GitHubIssues("o/r", "t", "o", now).since == since


# ---------------------------------------------------------------- 試跑與工作流程

def test_trial_run_prints_but_never_writes(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: pytest.fail("試跑假資料不得連網"))
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(summary(game())), encoding="utf-8")
    assert rc.main(["--fixture", str(path), "--now", NOW.isoformat()]) == 0
    assert "試跑，不開 Issue：[自動檢查] 正式站缺賽果" in capsys.readouterr().out


@pytest.mark.parametrize("extra", [["--fixture", "x.json"], ["--now", "2027-05-12T13:43+08:00"]])
def test_create_refuses_fake_input(extra):
    with pytest.raises(SystemExit):
        rc.main(["--create", *extra])


def test_workflow_uses_least_privilege_and_only_the_schedule_writes():
    """手動試跑拿不到寫 Issue 的權限。"""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow[True]
    assert triggers["schedule"] == [{"cron": "43 5 * * *"}] and set(triggers) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    assert set(jobs) == {"check", "trial"}
    assert jobs["check"]["if"] == "github.event_name == 'schedule'"
    assert jobs["check"]["permissions"] == {"contents": "read", "issues": "write"}
    assert jobs["trial"]["if"] == "github.event_name != 'schedule'" and "permissions" not in jobs["trial"]
    commands = {name: [s["run"] for s in job["steps"] if "run" in s] for name, job in jobs.items()}
    assert commands == {"check": ["python3 scripts/results_check.py --create"],
                        "trial": ["python3 scripts/results_check.py"]}
    assert all("GITHUB_TOKEN" not in str(s) for s in jobs["trial"]["steps"])
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
