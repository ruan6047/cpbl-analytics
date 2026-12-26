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
    return {"freshness": {"as_of": as_of, "unresolved_games": list(games)}, "season_close": closure}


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


def issue(number, *keys, is_open=True):
    return rc.Issue(number, is_open, frozenset(keys))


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
        rc.check(lambda: payload, NOW, waits.append)
    assert waits == [rc.RETRY_SECONDS] * 2


def test_a_temporary_failure_is_retried():
    answers = [OSError("502"), summary(game())]

    def fetch():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert len(rc.check(fetch, NOW, lambda _s: None)) == 1


def test_a_postseason_gap_counts_once_the_series_state_is_known():
    assert len(rc.missing_results(summary(game(kind="C"), closure={"major": {"closed": False}}), NOW)) == 1


def test_a_failed_lookup_exits_red_without_touching_issues(monkeypatch, capsys):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    monkeypatch.setattr(rc.time, "sleep", lambda _s: None)
    monkeypatch.setattr(rc, "check", lambda fetch, now: fetch())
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
    rc.sync(games, tracker)
    assert [a[:2] for a in tracker.actions] == actions


def test_comments_list_only_the_new_games():
    tracker = Tracker(issue(1, "2027-A-90"))
    rc.sync([game(90), game(91)], tracker)
    assert rc._keys(tracker.actions[0][2]) == {"2027-A-91"}


# ---------------------------------------------------------------- 只動自己的 Issue

def _row(number, *, login=rc.BOT, title=rc.TITLE, body=f"（2027-A-90）{rc.MARK}", state="open", comments=0):
    return {"number": number, "user": {"login": login}, "title": title, "body": body, "state": state, "comments": comments}


def test_only_our_own_marked_issues_are_considered(monkeypatch):
    calls = []

    def request(url, headers=None, payload=None, method=None):
        calls.append((method or ("POST" if payload else "GET"), url, payload))
        if "/comments?" in url:
            return [{"user": {"login": rc.BOT}, "body": "（2027-A-91）"}, {"user": {"login": "someone"}, "body": "（2027-A-92）"}]
        return [_row(1, comments=2), _row(2, login="ruan6047"), _row(3, title="[自動提醒] 別的"),
                _row(4, body="（2027-A-90）"), _row(5, body=None), _row(6, state="closed")]
    monkeypatch.setattr(rc, "_request", request)
    tracker = rc.GitHubIssues("o/r", "t", "o", NOW)
    assert tracker.mine() == [issue(1, "2027-A-90", "2027-A-91"), issue(6, "2027-A-90", is_open=False)]
    assert "since=2027-03-28T05:43:00Z" in calls[0][1] and "creator=github-actions%5Bbot%5D" in calls[0][1]

    calls.clear()
    rc.sync([], tracker)
    writes = [(m, u.removeprefix("https://api.github.com/repos/o/r/issues"), p) for m, u, p in calls if m != "GET"]
    assert [w[:2] for w in writes] == [("POST", "/1/comments"), ("PATCH", "/1")]
    assert writes[1][2] == {"state": "closed", "state_reason": "completed"}


def test_too_many_issues_stops_instead_of_duplicating(monkeypatch):
    monkeypatch.setattr(rc, "_request", lambda *a, **k: [_row(1)] * 100)
    with pytest.raises(ValueError):
        rc.GitHubIssues("o/r", "t", "o", NOW).mine()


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
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow[True]
    assert triggers["schedule"] == [{"cron": "43 5 * * *"}] and set(triggers) == {"schedule", "workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read", "issues": "write"}
    steps = workflow["jobs"]["check"]["steps"]
    assert [s["if"] for s in steps if "--create" in s.get("run", "")] == ["github.event_name == 'schedule'"]
    assert "secrets." not in WORKFLOW.read_text(encoding="utf-8")
    assert rc.LOOKBACK > timedelta(days=30) + rc.GRACE
