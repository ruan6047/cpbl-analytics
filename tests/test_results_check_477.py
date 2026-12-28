"""#477：GitHub 每日缺賽果檢查——只採信剛算好的清單、同一場只通知一次、只動自己的 Issue。全程假資料，不連網、不動 Issue。

缺不缺由正式站判定，寬限、延賽、取消場的案例在 tests/test_results_overdue_477.py。"""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from cpbl.api.main import app
from cpbl.api.routers import info
from scripts import results_check as rc

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "results-check.yml"
NOW = datetime(2027, 5, 12, 13, 43, tzinfo=rc.TAIPEI)


def game(sno=90, *, kind="A", day="2027-05-11") -> dict:
    return {"season": int(day[:4]), "kind_code": kind, "game_sno": sno, "game_date": day,
            "away_team_name": "統一7-ELEVEn獅", "home_team_name": "樂天桃猿"}


def site(*games, at=NOW, **changes) -> dict:
    """正式站 /api/info 的回應裡，這支檢查會用到的部分。"""
    return {"status": "running", "version": "0.1.0", "metrics": {
        "results_pending_games": len(games), "results_pending_list": list(games),
        "results_checked_at": at.astimezone(UTC).isoformat(), **changes}}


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


# ---------------------------------------------------------------- 查不到不當成沒事

def test_the_notice_lists_the_games_and_says_who_closes_it():
    tracker = Tracker()
    rc.sync(rc.missing_results(site(game()), NOW), tracker)
    [(action, title, body)] = tracker.actions
    assert (action, title) == ("create", "[自動檢查] 正式站缺賽果")
    assert "- 05/11 例行賽 No.90 統一7-ELEVEn獅 對 樂天桃猿（2027-A-90）" in body
    assert "@" not in body and rc.MARK in body and rc._keys(body) == {"2027-A-90"}
    assert "補齊後請自行關閉" in body


def test_a_temporary_failure_is_retried_and_a_lasting_one_gives_up():
    waits = []
    answers = [OSError("502"), {"metrics": {}}, site(game())]

    def fetch():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return rc.missing_results(answer, NOW)
    assert len(rc.patiently(fetch, waits.append)) == 1 and waits == [rc.RETRY_SECONDS] * 2
    with pytest.raises(KeyError):
        rc.patiently(lambda: rc.missing_results({"metrics": {}}, NOW), waits.append)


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
    """回應 `_request` 的每一次呼叫。正式站只准讀 /api/info；GitHub 只准開單、留言、指派。"""

    def __init__(self, monkeypatch, *, now=NOW, body=None, assign="ok") -> None:
        self.body = site(at=now) if body is None else body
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
            assert payload is None and url == "https://cpbl.ruan-ruan.com/api/info"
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


# ---------------------------------------------------------------- 只採信剛算好、形狀正確的清單

def without(*keys) -> dict:
    body = site()
    for key in keys:
        del body["metrics"][key]
    return body


@pytest.mark.parametrize("body", [
    None, [], {}, {"metrics": None},
    without("results_pending_list", "results_pending_games", "results_checked_at"),          # 正式站算不出來
    without("results_pending_list"), without("results_pending_games"), without("results_checked_at"),
    site(at=NOW - timedelta(days=1)),                                                         # 昨天的回應
    site(at=NOW - timedelta(minutes=11)), site(at=NOW + timedelta(minutes=11)),
    site(results_checked_at="2027-05-12T13:43:00"), site(results_checked_at=None),            # 沒有時區
    site(results_pending_games=1), site(game(), results_pending_games=0),                     # 場數與清單對不上
    site(results_pending_games=False), site(results_pending_games="0"),
    site(results_pending_list=None), site(results_pending_list={}), site(results_pending_list=""),
    *(site({**game(), **wrong}) for wrong in (
        {"season": "2027"}, {"game_sno": None}, {"kind_code": "D"}, {"kind_code": ["A"]}, {"game_date": "20270511"},
        {"game_date": "2027-02-30"}, {"game_date": None}, {"away_team_name": None})),
    site({k: v for k, v in game().items() if k != "home_team_name"}), site("2027-A-90"),
])
def test_an_unproven_answer_exits_red_and_writes_nothing(monkeypatch, body):
    world = World(monkeypatch)
    world.body = body
    world.open_issue(line(), assignees=())                               # 平常會補指派；回應不可信時也不做
    assert world.run() == 1 and world.writes == []


@pytest.mark.parametrize("age", [timedelta(), timedelta(minutes=5), timedelta(minutes=-2)])
def test_a_fresh_empty_list_means_nothing_is_missing(monkeypatch, capsys, age):
    world = World(monkeypatch, body=site(at=NOW - age))
    assert world.run() == 0 and world.writes == []
    assert "缺賽果 0 場" in capsys.readouterr().out


@pytest.mark.parametrize(("status", "code"), [(200, 0), (202, 1), (203, 1), (206, 1)])
def test_only_http_200_is_an_answer(monkeypatch, status, code):
    """內容形狀正確也一樣：202 代表還沒處理完。"""
    class Response(io.BytesIO):
        pass

    def urlopen(request, timeout):
        response = Response(json.dumps(site(at=datetime.now(UTC))).encode())
        response.status = status
        return response
    monkeypatch.setattr(rc.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(rc.time, "sleep", lambda _s: None)
    assert rc.main([]) == code


@pytest.mark.skipif(not hasattr(info, "_fill_results"), reason="PR #524 還沒合併，正式站沒有這份清單")
@pytest.mark.parametrize(("case", "code", "writes", "keys"), [
    ("0 場", 0, [], set()),
    ("有缺", 0, [""], {"2027-A-90", "2027-C-3"}),
    ("查不到", 1, [], set()),
    ("過期", 1, [], set()),
])
def test_the_real_site_output_drives_the_check(monkeypatch, case, code, writes, keys):
    """真的跑一次 /api/info 的組裝程式，把回應原封不動交給檢查，從頭跑到開 Issue。"""
    from tests.test_results_overdue_477 import _candidate, _InfoDb

    waiting = _candidate(91, present=None, result=None, delay="延賽")      # 有延賽註記、沒有原定日：不算缺
    rows = {"0 場": [waiting], "有缺": [waiting, _candidate(90), _candidate(3, kind="C"), _candidate(7, kind="C")],
            "查不到": RuntimeError("no such table"), "過期": [waiting]}[case]
    monkeypatch.setattr(info, "_open_scalar", _InfoDb(rows).open_scalar)
    monkeypatch.setattr(info, "_major_not_needed", lambda: frozenset({(2027, "C", 7)}))
    monkeypatch.setattr(info, "_CACHE", info._InfoCache())
    monkeypatch.setattr(info, "_utcnow", lambda: NOW.astimezone(UTC))
    monkeypatch.setattr(info, "_wall", NOW.timestamp)
    info._refresh()
    late = timedelta(seconds=info.CACHE_MAX_STALE_SECONDS + 1 if case == "過期" else 60)
    monkeypatch.setattr(info, "_wall", (NOW + late).timestamp)
    response = TestClient(app).get("/api/info")
    assert response.status_code == 200

    world = World(monkeypatch, now=NOW + late, body=response.json())
    assert (world.run(), world.writes) == (code, writes)
    assert {key for row in world.issues for key in rc._keys(row["body"])} == keys


# ---------------------------------------------------------------- Issue 的讀寫

def line(sno=90, day="2027-05-11"):
    return rc._lines([game(sno, day=day)])


def test_a_malformed_issue_list_is_not_read_as_no_issues(monkeypatch):
    world = World(monkeypatch, body=site(game()))
    listed = world.request
    monkeypatch.setattr(rc, "_request", lambda url, headers=None, payload=None:
                        {} if payload is None and url.startswith(ISSUES) else listed(url, headers, payload))
    assert world.run() == 1 and world.writes == []


def test_an_unassigned_notice_is_red_and_repaired_next_time_without_a_second_issue(monkeypatch):
    world = World(monkeypatch, body=site(game()), assign="never")
    assert world.run() == 1                                          # 開了，但沒有人會收到
    assert world.writes == ["", "/100/assignees"]
    assert world.run() == 1                                          # 還是指派不了：繼續紅，不重複開
    assert world.writes == ["/100/assignees"]
    world.assign = "later"
    assert world.run() == 0
    assert world.writes == ["/100/assignees"]
    assert world.run() == 0 and world.writes == []


def test_a_notice_assigned_on_the_second_try_is_fine(monkeypatch):
    world = World(monkeypatch, body=site(game()), assign="later")
    assert world.run() == 0
    assert world.writes == ["", "/100/assignees"]


@pytest.mark.parametrize("state", ["open", "closed"])
def test_a_rescheduled_game_is_not_notified_again(monkeypatch, state):
    now = datetime(2027, 10, 2, 13, 43, tzinfo=rc.TAIPEI)               # 開季時通知過，十月補賽又缺
    world = World(monkeypatch, now=now, body=site(game(day="2027-09-30"), at=now))
    world.open_issue(rc._lines([game(day="2027-03-30")]), state=state)
    assert world.run() == 0 and world.writes == []


@pytest.mark.parametrize(("now", "since"), [
    (datetime(2027, 11, 20, 13, 43, tzinfo=rc.TAIPEI), "2026-01-01T00:00:00Z"),
    (datetime(2028, 1, 1, 6, 0, tzinfo=rc.TAIPEI), "2027-01-01T00:00:00Z"),       # 這時還可能看到 2027 年 12 月的場次
])
def test_closed_issues_are_searched_back_to_the_start_of_last_season(now, since):
    """正式站只列最近 30 天的場次，球季不跨年；同一場的通知不會早於那一年的元旦。"""
    assert rc.GitHubIssues("o/r", "t", "o", now).since == since


# ---------------------------------------------------------------- 試跑與工作流程

def test_trial_run_prints_but_never_writes(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: pytest.fail("試跑假資料不得連網"))
    path = tmp_path / "info.json"
    path.write_text(json.dumps(site(game())), encoding="utf-8")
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
