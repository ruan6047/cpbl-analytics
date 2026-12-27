#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——GitHub 排程工作流程每天呼叫；不要刪
"""正式站缺賽果檢查（#477）：一軍比賽日過了還沒有賽果，就開一張 GitHub Issue 通知需求方。

用法：
  python3 scripts/results_check.py                                  # 試跑：查正式站公開 API，只印出會做什麼
  python3 scripts/results_check.py --fixture FILE --now 2027-05-12T13:43+08:00   # 用假資料試跑，不連網
  python3 scripts/results_check.py --create                         # 真的開、留言、關閉 Issue（只給工作流程用）

隔天台北中午還沒有賽果才算缺，讓當天上午的每日更新先跑完。延賽、保留、系列分勝負後取消的場次不算。
判準與 `cpbl.coverage.results_overdue` 相同（tests/test_results_check_477.py 逐例比對）；這裡只用標準庫，所以另寫一份。

同一場同一個比賽日只通知一次，需求方手動關掉的不會重開；改期後的新比賽日另外算。只動自己開的 Issue。
每一場都確認有賽果，或確認改期、延賽、保留、取消，才留言並關閉。首頁 API 只列最近 30 天，不在清單裡不代表補齊，
所以另查賽程與單場狀態；確認不了就留著。
查不到資料、回應格式不對、沒有指派成功，都以 1 結束讓工作流程變紅。讀取全部成功之後才開始動 Issue。

只看一軍賽果。逐球、打席、分項、進階數據、SABR 與二軍停更，這裡都看不到。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

SITE = "https://cpbl.ruan-ruan.com/api/v1"
GITHUB_API = "https://api.github.com"
USER_AGENT = "cpbl-analytics-results-check"
TAIPEI = timezone(timedelta(hours=8))
BOT = "github-actions[bot]"
TITLE = "[自動檢查] 正式站缺賽果"
MARK = "<!-- cpbl-results-check -->"      # 只有帶這個標記、又是 BOT 開的 Issue 才算自己的
KINDS = {"A": "例行賽", "E": "季後挑戰賽", "C": "台灣大賽"}
STATUSES = {"final", "scheduled", "postponed", "reserved", "unknown"}
WAITING = {"postponed": "官方公告延賽", "reserved": "官方公告保留"}
GRACE = timedelta(hours=36)              # 從比賽日 00:00 起算，即隔天中午
LOOKBACK = timedelta(days=45)            # 查多久以內關掉的 Issue；首頁 API 只列最近 30 天的未定案場次
ATTEMPTS, RETRY_SECONDS, MAX_PAGES = 3, 20, 10


def game_key(game: dict) -> str:
    """場次＋比賽日，例如 2027-A-90/05-11。帶日期，延賽後的補賽日才會重新通知。"""
    return f"{game['season']}-{game['kind_code']}-{game['game_sno']}/{game['game_date'][5:]}"


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"回應格式不符：{what}")


def _is_day(value: object) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value))


def _checked(summary: dict) -> dict:
    """確認首頁 API 的回應符合契約。格式不對時不能當成「沒有缺賽果」。"""
    _need(isinstance(summary, dict) and set(KINDS) <= set(summary["scope"]["kinds"]), "scope.kinds")
    # 正式站一列賽程都沒有時，清單也是空的。
    _need(summary["availability"]["schedule"]["status"] in ("available", "season_complete"), "availability.schedule")
    closure = summary["season_close"]
    _need(closure is None or isinstance(closure, dict), "season_close")
    freshness = summary["freshness"]
    _need(_is_day(freshness["as_of"]) and isinstance(freshness["unresolved_games"], list), "freshness")
    for game in freshness["unresolved_games"]:
        _need(type(game["season"]) is int and type(game["game_sno"]) is int
              and all(isinstance(game[k], str) and game[k] for k in ("kind_code", "away_team_name", "home_team_name"))
              and _is_day(game["game_date"]) and game["status"] in STATUSES
              and (game["delay_kind"] is None or isinstance(game["delay_kind"], str))
              and (game["orig_date"] is None or _is_day(game["orig_date"])), f"unresolved_games：{game}")
    return freshness


def missing_results(summary: dict, now: datetime) -> list[dict]:
    """缺賽果的一軍場次。資料不足以判斷時拋 ValueError。"""
    freshness = _checked(summary)
    if not 0 <= (now.astimezone(TAIPEI).date() - date.fromisoformat(freshness["as_of"])).days <= 1:
        raise ValueError(f"正式站回的日期不是今天或昨天：{freshness['as_of']}")
    missing = []
    for game in freshness["unresolved_games"]:
        if game["kind_code"] not in KINDS:
            continue
        day = date.fromisoformat(game["game_date"])
        waiting = game["delay_kind"] in ("延賽", "保留") and game["orig_date"] in (None, game["game_date"])
        if (now >= datetime(day.year, day.month, day.day, tzinfo=TAIPEI) + GRACE
                and game["status"] not in ("postponed", "reserved")
                and not (game["status"] == "unknown" and waiting)):
            missing.append(game)
    # 取消的季後場次由 API 依收官判定剔除；沒有收官判定就分不出是取消還是缺賽果。
    if any(game["kind_code"] != "A" for game in missing) and not (summary["season_close"] or {}).get("major"):
        raise ValueError("季後場次沒有賽果，但正式站沒有回收官判定")
    return missing


@dataclass(frozen=True)
class Issue:
    number: int
    is_open: bool
    keys: frozenset[str]
    assigned: bool = True


class Site:
    """正式站的公開 API。同一次執行內，同一季同一賽別的賽程只查一次。"""

    def __init__(self) -> None:
        self.calendars: dict[str, dict[int, dict]] = {}

    def _calendar(self, season: str, kind: str) -> dict[int, dict]:
        url = f"{SITE}/games/calendar?season={season}&kind_code={kind}"
        if url not in self.calendars:
            rows = _request(url)["items"]
            _need(isinstance(rows, list), "games/calendar")
            for row in rows:
                _need(type(row["game_sno"]) is int and _is_day(row["game_date"])
                      and type(row["completed"]) is bool and type(row["not_needed"]) is bool, f"games/calendar：{row}")
            self.calendars[url] = {row["game_sno"]: row for row in rows if row["kind_code"] == kind}
        return self.calendars[url]

    def settled(self, key: str) -> str | None:
        """這一場不必再等賽果的原因；確認不了回 None。"""
        game, day = key.split("/")
        season, kind, sno = game.split("-")
        row = self._calendar(season, kind).get(int(sno))
        if row is None:
            return None
        if row["completed"]:
            return "已有賽果"
        if row["not_needed"]:
            return "系列已分勝負，不用打"
        if row["game_date"][5:] != day:
            return f"改到 {row['game_date']}"
        status = _request(f"{SITE}/games/{sno}/status?season={season}&kind_code={kind}")["official_game_status"]["status"]
        _need(status in STATUSES, f"games/{sno}/status：{status}")
        return WAITING.get(status)


def _lines(games: list[dict]) -> str:
    return "\n".join(f"- {game['game_date'][5:].replace('-', '/')} {KINDS[game['kind_code']]} No.{game['game_sno']} "
                     f"{game['away_team_name']} 對 {game['home_team_name']}（{game_key(game)}）" for game in games)


def _keys(text: str) -> set[str]:
    return set(re.findall(r"（(\d{4}-[AEC]-\d+/\d{2}-\d{2})）", text))


def sync(games: list[dict], tracker, settled: Callable[[str], str | None]) -> None:
    keys = {game_key(game) for game in games}
    issues = tracker.mine()
    active, done = [], []
    for issue in issues:
        if not issue.is_open:
            continue
        reasons = {} if issue.keys & keys else {key: settled(key) for key in sorted(issue.keys)}
        if reasons and all(reasons.values()):
            done.append((issue, "\n".join(f"- {key}：{reason}" for key, reason in reasons.items())))
        else:
            active.append(issue)
    # 到這裡為止只讀不寫：確認途中出錯會直接離開，不動任何 Issue。
    for issue, reasons in done:
        tracker.close(issue, f"這裡列的場次都不用再等賽果，自動關閉。\n\n{reasons}")
    known = frozenset().union(*(issue.keys for issue in issues))
    fresh = [game for game in games if game_key(game) not in known]
    if not fresh:
        print(f"缺賽果 {len(games)} 場，沒有新的")
    elif active:
        tracker.comment(active[0], f"又有 {len(fresh)} 場缺賽果：\n\n{_lines(fresh)}")
    else:
        tracker.create(TITLE, (
            f"比賽日已過，正式站還沒有這 {len(fresh)} 場的賽果：\n\n{_lines(fresh)}\n\n"
            "請交專案 PM 查每日更新。每一場都確認有賽果，或改期、延賽、取消後，這張會自動關閉。\n\n"
            f"只檢查一軍賽果；逐球、打席、分項、進階數據停更不會通知。\n\n{MARK}\n"))
    for issue in active:
        if not issue.assigned:       # 上次開了卻沒指派成功，需求方收不到通知
            tracker.assign(issue.number)


def _request(url: str, headers: dict | None = None, payload: dict | None = None, method: str | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, method=method, headers={
        "User-Agent": USER_AGENT, **({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


class GitHubIssues:
    def __init__(self, repository: str, token: str, assignee: str, now: datetime) -> None:
        self.url = f"{GITHUB_API}/repos/{repository}/issues"
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        self.assignee = assignee
        self.since = (now - LOOKBACK).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _pages(self, url: str) -> list[dict]:
        rows: list[dict] = []
        for page in range(1, MAX_PAGES + 1):
            batch = _request(f"{url}&per_page=100&page={page}", self.headers)
            _need(isinstance(batch, list), "GitHub 清單")
            rows += batch
            if len(batch) < 100:
                return rows
        raise ValueError("既有 Issue 或留言超過可查範圍，不動作以免重複")

    def _is_assigned(self, row: dict) -> bool:
        return self.assignee.lower() in {user["login"].lower() for user in row["assignees"]}

    def mine(self) -> list[Issue]:
        issues = []
        # 還開著的不限時間，否則缺太久的那張會找不到、永遠不會關。
        mine = f"{self.url}?creator=github-actions%5Bbot%5D&state="
        for row in self._pages(f"{mine}open") + self._pages(f"{mine}closed&since={self.since}"):
            if row["user"]["login"] != BOT or row["title"] != TITLE or MARK not in (row["body"] or ""):
                continue
            keys = _keys(row["body"])
            if row["comments"]:
                for note in self._pages(f"{self.url}/{row['number']}/comments?"):
                    keys |= _keys(note["body"]) if note["user"]["login"] == BOT else set()
            issues.append(Issue(row["number"], row["state"] == "open", frozenset(keys), self._is_assigned(row)))
        return issues

    def create(self, title: str, body: str) -> None:
        row = _request(self.url, self.headers, {"title": title, "body": body, "assignees": [self.assignee]})
        print(f"已開：{row['html_url']}")
        if not self._is_assigned(row):
            self.assign(row["number"])

    def assign(self, number: int) -> None:
        """GitHub 指派失敗時不回錯誤，只是名單裡沒有人，所以要看回應。"""
        row = _request(f"{self.url}/{number}/assignees", self.headers, {"assignees": [self.assignee]})
        if not self._is_assigned(row):
            raise ValueError(f"#{number} 沒有指派成功，下次執行會再補")
        print(f"已補指派：#{number}")

    def comment(self, issue: Issue, body: str) -> None:
        _request(f"{self.url}/{issue.number}/comments", self.headers, {"body": body})
        print(f"已留言：#{issue.number}")

    def close(self, issue: Issue, body: str) -> None:
        self.comment(issue, body)
        _request(f"{self.url}/{issue.number}", self.headers, {"state": "closed", "state_reason": "completed"}, "PATCH")
        print(f"已關閉：#{issue.number}")


class TrialRun:
    def mine(self) -> list[Issue]:
        return []

    def create(self, title: str, body: str) -> None:
        print(f"試跑，不開 Issue：{title}\n{body}")


def patiently(look: Callable, wait: Callable[[float], None] | None = None):
    """重試幾次再放棄；最後一次的錯誤照樣往外拋。"""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return look()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            print(f"第 {attempt} 次查不到需要的資料：{type(error).__name__}: {error}", file=sys.stderr)
            if attempt == ATTEMPTS:
                raise
            (wait or time.sleep)(RETRY_SECONDS)
    raise AssertionError("不會到這裡")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--create", action="store_true", help="真的動 Issue；需要 GITHUB_TOKEN 與 GITHUB_REPOSITORY")
    parser.add_argument("--fixture", type=Path, help="改讀這份 daily/summary JSON（只能試跑）")
    parser.add_argument("--now", type=datetime.fromisoformat, help="假設現在是何時，要帶時區（只能試跑）")
    args = parser.parse_args(argv)
    if args.create and (args.fixture or args.now):
        parser.error("--create 不得搭配 --fixture 或 --now")
    if args.now and args.now.tzinfo is None:
        parser.error("--now 要帶時區，例如 2027-05-12T13:43+08:00")
    now = args.now or datetime.now(TAIPEI)
    try:
        if args.fixture:
            games = missing_results(json.loads(args.fixture.read_text(encoding="utf-8")), now)
        else:
            games = patiently(lambda: missing_results(_request(f"{SITE}/daily/summary"), now))
        tracker = TrialRun() if not args.create else GitHubIssues(
            os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY_OWNER"], now)
        site = Site()
        sync(games, tracker, lambda key: patiently(lambda: site.settled(key)))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"沒有完成檢查：{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
