#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——GitHub 排程工作流程每天呼叫；不要刪
"""正式站缺賽果檢查（#477）：一軍比賽日過了還沒有賽果，就開一張 GitHub Issue 通知需求方。

用法：
  python3 scripts/results_check.py                                  # 試跑：查正式站公開 API，只印出會做什麼
  python3 scripts/results_check.py --fixture FILE --now 2027-05-12T13:43+08:00   # 用假資料試跑，不連網
  python3 scripts/results_check.py --create                         # 真的開 Issue、留言、指派（只給工作流程用）

缺不缺由正式站判定（`src/cpbl/api/routers/info.py` 的 `_fill_results`），這裡只讀 `/api/info` 給的清單，不要在這裡加判準。
正式站算不出來、或算出來的結果太舊時不會給清單，這時算查詢失敗，不當成 0 場。

同一場（球季＋賽別＋場號）只通知一次：改期後又缺不再通知，需求方關掉的也不重開。只動自己開的 Issue，不會自動關閉。
查不到資料、回應不符、沒有指派成功，都以 1 結束讓工作流程變紅。讀取全部成功之後才開始動 Issue。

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
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path

INFO_URL = "https://cpbl.ruan-ruan.com/api/info"
GITHUB_API = "https://api.github.com"
USER_AGENT = "cpbl-analytics-results-check"
TAIPEI = timezone(timedelta(hours=8))
BOT = "github-actions[bot]"
TITLE = "[自動檢查] 正式站缺賽果"
MARK = "<!-- cpbl-results-check -->"      # 只有帶這個標記、又是 BOT 開的 Issue 才算自己的
KINDS = {"A": "例行賽", "E": "季後挑戰賽", "C": "台灣大賽"}
MAX_AGE = timedelta(minutes=10)          # 正式站每分鐘重算、超過 5 分鐘就不給清單；其餘留給兩邊時鐘的誤差
ATTEMPTS, RETRY_SECONDS, MAX_PAGES = 3, 20, 10
# 查不到或讀不懂的所有情況，重試與結束碼共用這一份。HTTPException 是標頭或本文傳到一半壞掉，不屬於 OSError；
# RecursionError 是巢狀過深的 JSON。
FAILURES = (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError, RecursionError)


def game_key(game: dict) -> str:
    return f"{game['season']}-{game['kind_code']}-{game['game_sno']}"


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"回應格式不符：{what}")


def missing_results(info: dict, now: datetime) -> list[dict]:
    """正式站說缺賽果的一軍場次。不能證明是剛剛算好的就拋錯。"""
    metrics = info["metrics"]
    games, count = metrics["results_pending_list"], metrics["results_pending_games"]
    checked_at = datetime.fromisoformat(metrics["results_checked_at"])
    _need(abs(now - checked_at) <= MAX_AGE, f"判定時刻不是現在：{checked_at}")
    _need(isinstance(games, list) and type(count) is int and count == len(games), f"場數與清單不符：{count!r}")
    for game in games:
        day = game["game_date"]
        _need(date.fromisoformat(day).isoformat() == day and type(game["season"]) is int
              and type(game["game_sno"]) is int and game["kind_code"] in tuple(KINDS)
              and all(isinstance(game[k], str) for k in ("away_team_name", "home_team_name")), f"場次：{game}")
    return games


@dataclass(frozen=True)
class Issue:
    number: int
    is_open: bool
    keys: frozenset[str]
    assigned: bool = True


def _lines(games: list[dict]) -> str:
    return "\n".join(f"- {game['game_date'][5:].replace('-', '/')} {KINDS[game['kind_code']]} No.{game['game_sno']} "
                     f"{game['away_team_name']} 對 {game['home_team_name']}（{game_key(game)}）" for game in games)


def _keys(text: str) -> set[str]:
    return set(re.findall(r"（(\d{4}-[AEC]-\d+)）", text))


def sync(games: list[dict], tracker) -> None:
    issues = tracker.mine()              # 只讀；失敗就在這裡離開，不動任何 Issue
    known = frozenset().union(*(issue.keys for issue in issues))
    fresh = [game for game in games if game_key(game) not in known]
    active = next((issue for issue in issues if issue.is_open), None)
    if not fresh:
        print(f"缺賽果 {len(games)} 場，沒有新的")
    elif active:
        tracker.comment(active, f"又有 {len(fresh)} 場缺賽果：\n\n{_lines(fresh)}")
    else:
        tracker.create(TITLE, (
            f"比賽日已過，正式站還沒有這 {len(fresh)} 場的賽果：\n\n{_lines(fresh)}\n\n"
            "請交專案 PM 查每日更新。這張不會自動關閉，補齊後請自行關閉。同一場只通知一次，改期後又缺也不再通知。\n\n"
            f"只檢查一軍賽果；逐球、打席、分項、進階數據停更不會通知。\n\n{MARK}\n"))
    for issue in issues:
        if issue.is_open and not issue.assigned:       # 上次開了卻沒指派成功，需求方收不到通知
            tracker.assign(issue.number)


def _request(url: str, headers: dict | None = None, payload: dict | None = None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(url, data=data, headers={
        "User-Agent": USER_AGENT, **({"Content-Type": "application/json"} if data else {}), **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as response:
        _need(data is not None or response.status == 200, f"HTTP {response.status}")      # 202 之類不是答案
        return json.loads(response.read())


class GitHubIssues:
    def __init__(self, repository: str, token: str, assignee: str, now: datetime) -> None:
        self.url = f"{GITHUB_API}/repos/{repository}/issues"
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        self.assignee = assignee
        # 查回去年元旦：球季不跨年，會列出的場次最早屬於去年（元旦時的 12 月場次），通知不會早於那一年的元旦。
        # GitHub 的 since 看最後更新時間，不會早於建立時間。
        self.since = f"{now.astimezone(TAIPEI).year - 1}-01-01T00:00:00Z"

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
        for row in self._pages(f"{self.url}?creator=github-actions%5Bbot%5D&state=all&since={self.since}"):
            # 不看標題：需求方改了標題也還是同一張。
            if row["user"]["login"] != BOT or MARK not in (row["body"] or ""):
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
        except FAILURES as error:
            print(f"第 {attempt} 次查不到需要的資料：{type(error).__name__}: {error}", file=sys.stderr)
            if attempt == ATTEMPTS:
                raise
            (wait or time.sleep)(RETRY_SECONDS)
    raise AssertionError("不會到這裡")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--create", action="store_true", help="真的動 Issue；需要 GITHUB_TOKEN 與 GITHUB_REPOSITORY")
    parser.add_argument("--fixture", type=Path, help="改讀這份 /api/info JSON（只能試跑）")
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
            games = patiently(lambda: missing_results(_request(INFO_URL), now))
        tracker = TrialRun() if not args.create else GitHubIssues(
            os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY_OWNER"], now)
        sync(games, tracker)
    except FAILURES as error:
        print(f"沒有完成檢查：{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
