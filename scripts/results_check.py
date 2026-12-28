#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——GitHub 排程工作流程每天呼叫；不要刪
"""正式站缺賽果檢查（#477）：一軍比賽日過了還沒有賽果，就開一張 GitHub Issue 通知需求方。

用法：
  python3 scripts/results_check.py                                  # 試跑：查正式站公開 API，只印出會做什麼
  python3 scripts/results_check.py --fixture FILE --now 2027-05-12T13:43+08:00   # 用假資料試跑，不連網
  python3 scripts/results_check.py --create                         # 真的開 Issue、留言、指派（只給工作流程用）

隔天台北中午還沒有賽果才算缺，讓當天上午的每日更新先跑完。延賽、保留、系列分勝負後取消的場次不算。
判準與 `cpbl.coverage.results_overdue` 相同（tests/test_results_check_477.py 逐例比對）；這裡只用標準庫，所以另寫一份。

同一場（球季＋賽別＋場號）只通知一次：改期後又缺不再通知，需求方關掉的也不重開。只動自己開的 Issue，不會自動關閉。
正式站的回應有任何一欄不符合契約就不採信（見 `_checked`）。查不到資料、回應不符、沒有指派成功，都以 1 結束讓
工作流程變紅。讀取全部成功之後才開始動 Issue。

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
from pathlib import Path

SUMMARY_URL = "https://cpbl.ruan-ruan.com/api/v1/daily/summary"
GITHUB_API = "https://api.github.com"
USER_AGENT = "cpbl-analytics-results-check"
TAIPEI = timezone(timedelta(hours=8))
BOT = "github-actions[bot]"
TITLE = "[自動檢查] 正式站缺賽果"
MARK = "<!-- cpbl-results-check -->"      # 只有帶這個標記、又是 BOT 開的 Issue 才算自己的
KINDS = {"A": "例行賽", "E": "季後挑戰賽", "C": "台灣大賽"}
STATUSES = {"final", "scheduled", "postponed", "reserved", "unknown"}
DELAYS = ("延賽", "保留")
CLOSE_STATUSES = {"decided", "undecided", "undecided_tie", "unknown", "no_data"}
GRACE = timedelta(hours=36)              # 從比賽日 00:00 起算，即隔天中午
WINDOW_DAYS = 30                         # 首頁 API 只列最近這麼多天的未定案場次
ATTEMPTS, RETRY_SECONDS, MAX_PAGES = 3, 20, 10


def game_key(game: dict) -> str:
    return f"{game['season']}-{game['kind_code']}-{game['game_sno']}"


def _need(ok: bool, what: str) -> None:
    if not ok:
        raise ValueError(f"回應格式不符：{what}")


def _day(value: object, what: str) -> date:
    _need(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)), f"{what}：{value!r}")
    return date.fromisoformat(value)         # 不存在的日期在這裡拋 ValueError


def _checked(summary: dict, today: date) -> tuple[list[dict], dict | None]:
    """逐欄確認首頁 API 的回應，回傳（未定案場次，一軍收官判定）。「缺賽果 0 場」靠這些欄位成立，少一項都不能算數。

    欄位由 `src/cpbl/api/routers/daily.py` 的 `_daily_summary` 產生，收官判定來自 `season_close.LeagueClosure.to_json`。
    """
    # 問的是全部球季的一軍，回的也要是。
    scope = summary["scope"]
    _need(scope["season"] is None and scope["kind_code"] == "A" and scope["kinds"] == list(KINDS), f"scope：{scope}")
    freshness = summary["freshness"]
    as_of = _day(freshness["as_of"], "as_of")
    _need(scope["as_of"] == freshness["as_of"], "scope.as_of")
    # 正式站的日期可能以 UTC 計，台北早上八點前是前一天。
    _need(0 <= (today - as_of).days <= 1, f"as_of 不是今天或昨天：{as_of}")

    # 正式站沒有任何賽程或任何賽果時，未定案清單也是空的。
    availability = summary["availability"]
    _need(availability["schedule"]["status"] in ("available", "season_complete"), "availability.schedule")
    _need(availability["results"]["status"] == "available", "availability.results")
    # 球季不跨年。開季前最近一場完賽是去年的，所以去年或今年都對；到底開季了沒，從這裡看不出來。
    latest = _day(freshness["last_completed_game_date"], "last_completed_game_date")
    _need(latest <= as_of and latest.year >= as_of.year - 1, f"last_completed_game_date：{latest}")

    # 收官判定會把取消的季後場次從清單剔除。正式站讀不到時回 null，那時一場都不剔除。
    major = None
    if summary["season_close"] is not None:
        major = summary["season_close"]["major"]
        _need(type(major["season"]) is int and major["season"] == latest.year, "season_close.major.season")
        _need(major["status"] in CLOSE_STATUSES and type(major["closed"]) is bool
              and (major["status"] == "decided" or not major["closed"]), "season_close.major")
        _need(isinstance(major["not_needed"], list) and all(
            type(g["year"]) is int and g["year"] == latest.year and g["kind_code"] in ("E", "C")
            and type(g["game_sno"]) is int and g["game_sno"] > 0 for g in major["not_needed"]),
            "season_close.major.not_needed")

    games = freshness["unresolved_games"]
    _need(isinstance(games, list), "unresolved_games")
    for game in games:
        day = _day(game["game_date"], "game_date")
        orig = game["orig_date"]
        _need(type(game["season"]) is int and game["season"] == day.year and 1 <= (as_of - day).days <= WINDOW_DAYS
              and game["kind_code"] in tuple(KINDS) and type(game["game_sno"]) is int and game["game_sno"] > 0
              and game["status"] in STATUSES and game["completed"] is False
              and (game["delay_kind"] is None if orig is None else
                   game["delay_kind"] in DELAYS and _day(orig, "orig_date").year == day.year)
              and all(isinstance(game[k], str) and game[k] for k in ("away_team_name", "home_team_name")),
              f"unresolved_games：{game}")
    return games, major


def missing_results(summary: dict, now: datetime) -> list[dict]:
    """缺賽果的一軍場次。資料不足以判斷時拋 ValueError。"""
    games, major = _checked(summary, now.astimezone(TAIPEI).date())
    missing = []
    for game in games:
        day = date.fromisoformat(game["game_date"])
        waiting = game["delay_kind"] is not None and game["orig_date"] == game["game_date"]
        if (now >= datetime(day.year, day.month, day.day, tzinfo=TAIPEI) + GRACE
                and game["status"] not in ("postponed", "reserved")
                and not (game["status"] == "unknown" and waiting)):
            missing.append(game)
    # 取消的季後場次由 API 依收官判定剔除；沒有那一季的收官判定就分不出是取消還是缺賽果。
    if any(game["kind_code"] != "A" and (major is None or major["season"] != game["season"]) for game in missing):
        raise ValueError("季後場次沒有賽果，但正式站沒有回那一季的收官判定")
    return missing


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
            games = patiently(lambda: missing_results(_request(SUMMARY_URL), now))
        tracker = TrialRun() if not args.create else GitHubIssues(
            os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY_OWNER"], now)
        sync(games, tracker)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"沒有完成檢查：{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
