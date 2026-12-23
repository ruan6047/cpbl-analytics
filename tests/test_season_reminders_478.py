"""#478：開季與二軍總冠軍賽的自動提醒——該不該開、開什麼標題、同一件事只開一次。全程假資料，不連網、不開 Issue。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from scripts import season_reminders as sr

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "season-reminders.yml"
CLOSED_ON = date(2027, 10, 3)


def farm(status="pending", year=2027, final="2027-10-03"):
    return {"undecided_years": [], "seasons": [
        {"year": year, "final_game_date": final, "members": {"status": status, "count": None}},
        # 往年刻意留在待確認：只提醒今年的
        {"year": 2026, "final_game_date": "2026-10-04", "members": {"status": "pending", "count": None}}]}


def calendar(*kinds):
    return {"season": 2027, "items": [{"kind_code": kind} for kind in kinds]}


def due(day, *, championships=None, schedule=None):
    asked = []

    def fetch(path):
        asked.append(path)
        return championships if "farm-championships" in path else schedule

    return [item.title for item in sr.due(day, fetch)], asked


@pytest.mark.parametrize(("day", "expected"), [
    (date(2027, 10, 5), []),
    (date(2027, 10, 6), ["[自動提醒] 2027 二軍總冠軍賽成員未進站（第 3 天，期限第 7 天）"]),
    (date(2027, 10, 12), ["[自動提醒] 2027 二軍總冠軍賽成員未進站（第 9 天，期限第 7 天）"]),
])
def test_members_missing_three_days_after_the_final(day, expected):
    assert due(day, championships=farm())[0] == expected


@pytest.mark.parametrize("payload", [farm("listed"), {"undecided_years": [2027], "seasons": farm()["seasons"][1:]}])
def test_no_members_reminder_when_listed_or_undecided(payload):
    assert due(date(2027, 10, 20), championships=payload)[0] == []


@pytest.mark.parametrize("day", [date(2027, 8, 31), date(2027, 12, 1), date(2028, 1, 15)])
def test_outside_the_windows_nothing_is_even_fetched(day):
    assert due(day) == ([], [])


@pytest.mark.parametrize(("schedule", "expected"), [
    (calendar(), ["[自動提醒] 2027 一軍賽程尚未進站"]), (calendar("E"), ["[自動提醒] 2027 一軍賽程尚未進站"]), (calendar("A"), [])])
def test_march_checks_that_the_major_schedule_arrived(schedule, expected):
    assert due(date(2027, 3, 1), schedule=schedule)[0] == expected


def test_yearly_dates_open_from_the_2028_season_on():
    # 2027 這一季由 #478 自己處理，不重複提醒
    assert due(date(2026, 12, 25))[0] == [] and due(date(2027, 2, 1))[0] == []
    assert due(date(2027, 12, 20))[0] == ["[自動提醒] 2028 一軍賽程：球場公布前要不要暫停發布"]
    assert due(date(2028, 2, 1))[0] == ["[自動提醒] 2028 年度授權更新"]
    assert due(date(2028, 2, 9))[0] == ["[自動提醒] 2028 年度授權更新"]      # 排程漏跑一天仍補得到


class Tracker:
    def __init__(self, *titles):
        self.titles, self.created = list(titles), []

    def existing(self):
        return self.titles

    def create(self, reminder):
        self.created.append(reminder.title)


def test_one_issue_per_event_even_though_the_day_count_moves():
    day3 = sr.due(date(2027, 10, 6), lambda _: farm())
    day4 = sr.due(date(2027, 10, 7), lambda _: farm())
    tracker = Tracker()
    sr.open_missing(day3, tracker)
    assert len(tracker.created) == 1
    again = Tracker(*tracker.created)
    sr.open_missing(day4, again)          # 標題的天數不同，仍是同一件事
    assert again.created == []


def _fixtures(tmp_path, payload):
    (tmp_path / "farm-championships.json").write_text(json.dumps(payload))
    (tmp_path / "calendar.json").write_text(json.dumps(calendar()))
    return ["--fixture-dir", str(tmp_path)]


def test_trial_run_with_fixtures_never_reaches_the_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sr.urllib.request, "urlopen", lambda *_a, **_k: pytest.fail("連網了"))
    assert sr.main(["--today", "2027-10-06", *_fixtures(tmp_path, farm())]) == 0
    assert "試跑，不開 Issue：[自動提醒] 2027 二軍總冠軍賽成員未進站（第 3 天，期限第 7 天）" in capsys.readouterr().out
    with pytest.raises(SystemExit):       # 假資料不得真的開 Issue
        sr.main(["--create", "--today", "2027-10-06", *_fixtures(tmp_path, farm())])


@pytest.mark.parametrize("payload", [{}, {"seasons": [{"year": 2027}]}, []])
def test_unreadable_answers_fail_loudly(tmp_path, payload, capsys):
    assert sr.main(["--today", "2027-10-06", *_fixtures(tmp_path, payload)]) == 1
    assert "查不到" in capsys.readouterr().err


def test_github_requests_use_only_the_issue_endpoints(monkeypatch):
    sent = []

    class Response:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return json.dumps(self.body).encode()

    def urlopen(request, timeout):
        sent.append((request.get_method(), request.full_url, request.data and json.loads(request.data)))
        return Response([{"title": "舊", "pull_request": {}}, {"title": "[自動提醒] x"}] if request.data is None else {"html_url": "u"})

    monkeypatch.setattr(sr.urllib.request, "urlopen", urlopen)
    tracker = sr.GitHubIssues("o/r", "t", "o")
    assert tracker.existing() == ["舊", "[自動提醒] x"]
    tracker.create(sr.Reminder("k", "標題", "內文"))
    assert [item[:2] for item in sent] == [
        ("GET", "https://api.github.com/repos/o/r/issues?state=all&creator=github-actions%5Bbot%5D&per_page=100&page=1"),
        ("POST", "https://api.github.com/repos/o/r/issues")]
    assert sent[1][2] == {"title": "標題", "body": "內文", "assignees": ["o"]}


def test_workflow_uses_least_privilege_and_only_the_schedule_creates():
    text = WORKFLOW.read_text(encoding="utf-8")
    flow = yaml.safe_load(text)
    assert flow["permissions"] == {"contents": "read", "issues": "write"}
    triggers = flow[True]                 # YAML 1.1 把 on 讀成 True
    assert set(triggers) == {"schedule", "workflow_dispatch"} and len(triggers["schedule"]) == 1
    steps = flow["jobs"]["remind"]["steps"]
    runs = {step["if"]: step["run"] for step in steps if "run" in step}
    assert runs == {"github.event_name == 'schedule'": "python3 scripts/season_reminders.py --create",
                    "github.event_name != 'schedule'": "python3 scripts/season_reminders.py"}
    assert "secrets." not in text
