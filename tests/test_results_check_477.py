"""#477：GitHub 每日缺賽果檢查——什麼算缺、同一場只通知一次、只動自己的 Issue。全程假資料，不連網、不動 Issue。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import yaml

from scripts import results_check as rc

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "results-check.yml"
NOW = datetime(2027, 5, 12, 13, 43, tzinfo=rc.TAIPEI)


def game(sno=90, *, kind="A", day="2027-05-11", status="scheduled", delay=None, orig=None) -> dict:
    return {"season": int(day[:4]), "kind_code": kind, "game_sno": sno, "game_date": day, "status": status,
            "delay_kind": delay, "orig_date": orig, "away_team_name": "統一7-ELEVEn獅", "home_team_name": "樂天桃猿"}


def summary(*games, as_of="2027-05-12", closure=None) -> dict:
    return {"scope": {"kinds": ["A", "E", "C"]}, "availability": {"schedule": {"status": "available"}},
            "freshness": {"as_of": as_of, "unresolved_games": list(games)}, "season_close": closure}


class Tracker:
    def __init__(self, *issues) -> None:
        self.issues, self.actions = list(issues), []

    def mine(self):
        return self.issues

    def create(self, title, body):
        self.actions.append(("create", title, body))

    def comment(self, issue, body):
        self.actions.append(("comment", issue.number, body))

    def close(self, issue, body):
        self.actions.append(("close", issue.number, body))

    def assign(self, number):
        self.actions.append(("assign", number))


def settled(_key):
    return "已有賽果"


def issue(number, *keys, is_open=True, assigned=True):
    return rc.Issue(number, is_open, frozenset(f"{key}/05-11" for key in keys), assigned)


# ---------------------------------------------------------------- 什麼算缺

@pytest.mark.parametrize(("name", "now", "games", "missing"), [
    ("休季", datetime(2026, 12, 26, 13, 43, tzinfo=rc.TAIPEI), [], 0),
    ("賽季正常", NOW, [], 0),
    ("賽季缺賽果", NOW, [game()], 1),
    ("2027 開季、標記停在 2026-10-30、賽果齊全", datetime(2027, 3, 29, 13, 43, tzinfo=rc.TAIPEI), [], 0),
])
def test_only_missing_results_open_an_issue(name, now, games, missing):
    tracker = Tracker()
    rc.sync(rc.missing_results(summary(*games, as_of=now.date().isoformat()), now), tracker, settled)
    assert [a[:2] for a in tracker.actions] == [("create", "[自動檢查] 正式站缺賽果")] * missing, name
    if missing:
        body = tracker.actions[0][2]
        assert "- 05/11 例行賽 No.90 統一7-ELEVEn獅 對 樂天桃猿（2027-A-90/05-11）" in body
        assert "@" not in body and rc.MARK in body and rc._keys(body) == {"2027-A-90/05-11"}


BOUNDARY = [
    (game(), NOW.replace(hour=11, minute=59), False),                # 每日更新的寬限
    (game(), NOW.replace(hour=12, minute=0), True),
    (game(status="final"), NOW, True),
    (game(status="unknown"), NOW, True),
    (game(status="postponed"), NOW, False),
    (game(status="reserved"), NOW, False),
    (game(status="unknown", delay="延賽"), NOW, False),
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


def test_farm_games_are_out_of_scope():
    assert rc.missing_results(summary(game(kind="D"), game(kind="F")), NOW) == []


# ---------------------------------------------------------------- 查不到不當成沒事

@pytest.mark.parametrize("payload", [
    {}, {"freshness": {"as_of": "2027-05-12"}}, summary(as_of="2027-05-10"), summary(as_of="2027-05-13"),
    summary({"kind_code": "A"}), summary(game(kind="C")), [],
])
def test_unusable_data_is_an_error_after_three_tries(payload):
    waits = []
    with pytest.raises((ValueError, KeyError, TypeError)):
        rc.patiently(lambda: rc.missing_results(payload, NOW), waits.append)
    assert waits == [rc.RETRY_SECONDS] * 2


def test_a_temporary_failure_is_retried():
    answers = [OSError("502"), summary(game())]

    def fetch():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert len(rc.patiently(lambda: rc.missing_results(fetch(), NOW), lambda _s: None)) == 1


def test_a_postseason_gap_counts_once_the_series_state_is_known():
    assert len(rc.missing_results(summary(game(kind="C"), closure={"major": {"closed": False}}), NOW)) == 1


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
    ([], [issue(1, "2027-A-90"), issue(2, "2027-A-80", is_open=False)], [("close", 1)]),
    ([game(91)], [issue(1, "2027-A-90")], [("close", 1), ("create", rc.TITLE)]),     # 舊的補齊，另有新的
    ([game(90)], [issue(1, "2027-A-90", "2027-A-91")], []),                          # 還差一場就不關
    ([], [], []),
])
def test_one_notice_per_game(games, issues, actions):
    tracker = Tracker(*issues)
    rc.sync(games, tracker, settled)
    assert [a[:2] for a in tracker.actions] == actions


def test_comments_list_only_the_new_games():
    tracker = Tracker(issue(1, "2027-A-90"))
    rc.sync([game(90), game(91)], tracker, settled)
    assert rc._keys(tracker.actions[0][2]) == {"2027-A-91/05-11"}


# ---------------------------------------------------------------- 只動自己的 Issue

def _row(number, *, login=rc.BOT, title=rc.TITLE, body=f"（2027-A-90/05-11）{rc.MARK}", state="open", comments=0):
    return {"number": number, "user": {"login": login}, "title": title, "body": body, "state": state, "comments": comments,
            "assignees": [{"login": "o"}]}


def test_only_our_own_marked_issues_are_considered(monkeypatch):
    calls = []

    def request(url, headers=None, payload=None, method=None):
        calls.append((method or ("POST" if payload else "GET"), url, payload))
        if "/comments?" in url:
            return [{"user": {"login": rc.BOT}, "body": "（2027-A-91/05-11）"}, {"user": {"login": "someone"}, "body": "（2027-A-92/05-11）"}]
        rows = [_row(1, comments=2), _row(2, login="ruan6047"), _row(3, title="[自動提醒] 別的"),
                _row(4, body="（2027-A-90/05-11）"), _row(5, body=None), _row(6, state="closed")]
        return [r for r in rows if f"state={r['state']}" in url]
    monkeypatch.setattr(rc, "_request", request)
    tracker = rc.GitHubIssues("o/r", "t", "o", NOW)
    assert tracker.mine() == [issue(1, "2027-A-90", "2027-A-91"), issue(6, "2027-A-90", is_open=False)]
    lists = [u for _, u, _ in calls if "/comments?" not in u]
    assert all("creator=github-actions%5Bbot%5D" in u for u in lists) and len(lists) == 2
    assert ["since=2027-03-28T05:43:00Z" in u for u in lists] == [False, True]     # 只限制已關閉的

    calls.clear()
    rc.sync([], tracker, settled)
    writes = [(m, u.removeprefix("https://api.github.com/repos/o/r/issues"), p) for m, u, p in calls if m != "GET"]
    assert [w[:2] for w in writes] == [("POST", "/1/comments"), ("PATCH", "/1")]
    assert writes[1][2] == {"state": "closed", "state_reason": "completed"}


def test_too_many_issues_stops_instead_of_duplicating(monkeypatch):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: [_row(1)] * 100)
    with pytest.raises(ValueError):
        rc.GitHubIssues("o/r", "t", "o", NOW).mine()


# ---------------------------------------------------------------- 從頭到尾跑一次（假的正式站與假的 GitHub）

ISSUES = "https://api.github.com/repos/o/r/issues"


class World:
    """回應 `_request` 的每一次呼叫。`calendar` 是賽程端點的列；`status` 是單場官方狀態。"""

    def __init__(self, monkeypatch, *, now=NOW, body=None, calendar=(), status="scheduled", assign="ok") -> None:
        self.body = summary(as_of=now.date().isoformat()) if body is None else body
        self.calendar = list(calendar) if isinstance(calendar, tuple) else calendar
        self.status, self.assign = status, assign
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

    def request(self, url, headers=None, payload=None, method=None):
        if not url.startswith(ISSUES):
            assert payload is None and url.startswith("https://cpbl.ruan-ruan.com/api/v1/")
            answer = (self.body if url.endswith("/daily/summary") else
                      self.calendar if "/games/calendar?" in url else self.status)
            if isinstance(answer, Exception):
                raise answer
            if "/games/calendar?" in url and isinstance(answer, list):
                return {"season": 2027, "items": answer}
            return {"official_game_status": {"status": answer}} if isinstance(answer, str) else answer
        path = url.removeprefix(ISSUES)
        if payload is None:
            if "/comments?" in path:
                return []
            return [r for r in self.issues if "state=all" in path or f"state={r['state']}" in path]
        self.writes.append((method or "POST", path, payload))
        if path == "":
            self.open_issue(payload["body"], number=len(self.issues) + 100,
                            assignees=payload["assignees"] if self.assign == "ok" else [])
            return {**self.issues[-1], "html_url": "https://github.com/o/r/issues/100"}
        row = next(r for r in self.issues if path.startswith(f"/{r['number']}"))
        if path.endswith("/assignees") and self.assign != "never":
            row["assignees"] = [{"login": a.lower()} for a in payload["assignees"]]
        if method == "PATCH":
            row.update(payload)
        return row

    def run(self) -> int:
        self.writes.clear()
        return rc.main(["--create"])

    def did(self) -> list[tuple]:
        return [w[:2] for w in self.writes]


def day_row(sno=90, day="2027-05-11", *, completed=False, not_needed=False, kind="A") -> dict:
    return {"year": 2027, "kind_code": kind, "game_sno": sno, "game_date": day,
            "completed": completed, "not_needed": not_needed}


def line(sno=90, day="2027-05-11"):
    return rc._lines([game(sno, day=day)])


JUNE = datetime(2027, 6, 12, 13, 43, tzinfo=rc.TAIPEI)     # 5/11 的比賽已移出首頁 API 的 30 天範圍


@pytest.mark.parametrize(("name", "calendar", "status", "closed"), [
    ("移出查詢範圍但仍沒有賽果", [day_row()], "scheduled", False),
    ("官方說打完了、本站還沒有", [day_row()], "final", False),
    ("官方狀態不明", [day_row()], "unknown", False),
    ("賽程找不到這一場", [day_row(91, completed=True)], "scheduled", False),
    ("已有賽果", [day_row(completed=True)], "final", True),
    ("系列分勝負後取消", [day_row(not_needed=True)], "scheduled", True),
    ("改期", [day_row(day="2027-07-01")], "scheduled", True),
    ("官方公告延賽", [day_row()], "postponed", True),
    ("官方公告保留", [day_row()], "reserved", True),
])
def test_an_issue_closes_only_when_every_game_is_confirmed(monkeypatch, name, calendar, status, closed):
    world = World(monkeypatch, now=JUNE, calendar=calendar, status=status)
    world.open_issue(line())
    assert world.run() == 0, name
    assert world.did() == ([("POST", "/7/comments"), ("PATCH", "/7")] if closed else []), name


def test_one_confirmed_game_does_not_close_an_issue_with_two(monkeypatch):
    world = World(monkeypatch, now=JUNE, calendar=[day_row(completed=True), day_row(91)])
    world.open_issue(line(), line(91))
    assert world.run() == 0 and world.writes == []


@pytest.mark.parametrize("broken", [
    {"calendar": OSError("502")}, {"calendar": {"items": {}}}, {"calendar": [{**day_row(), "completed": "yes"}]},
    {"calendar": [day_row()], "status": OSError("502")}, {"calendar": [day_row()], "status": {}},
    {"calendar": [day_row()], "status": {"official_game_status": {"status": "cancelled"}}},
])
def test_a_failed_confirmation_exits_red_and_writes_nothing(monkeypatch, broken):
    world = World(monkeypatch, body=summary(game(95)), **broken)
    world.open_issue(line())
    assert world.run() == 1 and world.writes == []


@pytest.mark.parametrize("body", [
    {**summary(), "freshness": {"as_of": "2027-05-12", "unresolved_games": {}}},
    {**summary(), "freshness": {"as_of": "2027-05-12", "unresolved_games": ""}},
    {**summary(), "freshness": {"as_of": "2027-05-12", "unresolved_games": None}},
    {k: v for k, v in summary().items() if k != "season_close"},
    {**summary(), "season_close": []},
    {**summary(), "scope": {"kinds": ["D", "F"]}},                              # 不是一軍的回應
    {**summary(), "availability": {"schedule": {"status": "source_missing"}}},  # 正式站沒有任何賽程列
    summary({**game(), "kind_code": None}), summary({**game(), "game_sno": "90"}), summary({**game(), "game_sno": True}),
    summary({**game(), "season": None}), summary({**game(), "status": "cancelled"}), summary({**game(), "status": None}),
    summary({**game(), "delay_kind": 1}), summary({**game(), "orig_date": "昨天"}), summary({**game(), "game_date": "20270511"}),
    summary({**game(), "home_team_name": None}), summary({k: v for k, v in game().items() if k != "delay_kind"}),
])
def test_a_malformed_summary_exits_red_and_writes_nothing(monkeypatch, body):
    world = World(monkeypatch, body=body, calendar=[day_row(completed=True)])
    world.open_issue(line())
    assert world.run() == 1 and world.writes == []


def test_a_malformed_issue_list_is_not_read_as_no_issues(monkeypatch):
    world = World(monkeypatch, body=summary(game()))
    listed = world.request
    monkeypatch.setattr(rc, "_request", lambda url, headers=None, payload=None, method=None:
                        {} if payload is None and url.startswith(ISSUES) else listed(url, headers, payload, method))
    assert world.run() == 1 and world.writes == []


def test_an_unassigned_notice_is_red_and_repaired_next_time_without_a_second_issue(monkeypatch):
    world = World(monkeypatch, body=summary(game()), calendar=[day_row()], assign="never")
    assert world.run() == 1                                          # 開了，但沒有人會收到
    assert world.did() == [("POST", ""), ("POST", "/100/assignees")]
    assert world.run() == 1                                          # 還是指派不了：繼續紅，不重複開
    assert world.did() == [("POST", "/100/assignees")]
    world.assign = "later"
    assert world.run() == 0
    assert world.did() == [("POST", "/100/assignees")]
    assert world.run() == 0 and world.writes == []


def test_a_notice_assigned_on_the_second_try_is_fine(monkeypatch):
    world = World(monkeypatch, body=summary(game()), assign="later")
    assert world.run() == 0
    assert world.did() == [("POST", ""), ("POST", "/100/assignees")]


def test_a_makeup_game_without_a_result_is_a_new_notice(monkeypatch):
    """延賽已關掉的那張不能讓補賽日的缺漏變成「已經通知過」。"""
    world = World(monkeypatch, now=JUNE, body=summary(game(day="2027-06-10"), as_of="2027-06-12"))
    world.open_issue(line(), state="closed")
    assert world.run() == 0 and world.did() == [("POST", "")]


def test_an_open_issue_is_found_however_old_it_is(monkeypatch):
    world = World(monkeypatch, now=datetime(2027, 9, 1, 13, 43, tzinfo=rc.TAIPEI), calendar=[day_row(completed=True)])
    world.open_issue(line())
    urls = []
    listed = world.request
    monkeypatch.setattr(rc, "_request", lambda url, *a, **k: (urls.append(url), listed(url, *a, **k))[1])
    assert world.run() == 0
    assert [u for u in urls if "state=open" in u and "since=" not in u]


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
    assert rc.LOOKBACK > timedelta(days=30) + rc.GRACE
