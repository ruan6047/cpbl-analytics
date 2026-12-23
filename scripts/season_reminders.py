#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——GitHub 排程工作流程每天呼叫；不要刪
"""球季日期提醒（#478）：到了該有人處理的時候，自動開一張 GitHub Issue。

用法：
  python3 scripts/season_reminders.py                       # 試跑：查正式站公開 API，只印出會開什麼
  python3 scripts/season_reminders.py --fixture-dir DIR --today 2027-10-06   # 用假資料試跑，不連網
  python3 scripts/season_reminders.py --create              # 真的開 Issue（只給工作流程用）

提醒四件事：
  1. 二軍總冠軍賽打完滿 3 天，成員仍待確認（9–11 月）。期限是第 7 天，第 3 天開才有時間補救。
  2. 新球季的一軍賽程還沒進站（3 月）。全站要靠賽程的首場日期切換到新球季。
  3. 年度授權更新（2 月）。沒有授權，每日更新會停在原地而不報錯。
  4. 球場公布前要不要暫停一軍賽程發布（12 月下旬）。
2027 這一季的 3、4 由 #478 自己處理，所以從 2028 球季開始提醒。

每件事都給一段日期而不是單一天：GitHub 排程可能延後或漏跑。同一件事只開一次，已關閉的也算。
查不到資料就以 1 結束讓工作流程變紅，不當成沒事。只用標準庫，不需要安裝本專案。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

SITE = "https://cpbl.ruan-ruan.com"
GITHUB_API = "https://api.github.com"
USER_AGENT = "cpbl-analytics-season-reminders"
TAIPEI = timezone(timedelta(hours=8))
MARK = "[自動提醒]"
FARM = "/api/v1/records/farm-championships"
CALENDAR = "/api/v1/games/calendar?season={year}&kind_code=A"
MEMBERS_AFTER_DAYS = 3
MEMBERS_DEADLINE_DAYS = 7
FIRST_YEARLY_SEASON = 2028
MAX_PAGES = 10

Fetch = Callable[[str], dict]


@dataclass(frozen=True)
class Reminder:
    key: str     # 標題開頭；用來判斷同一件事是否開過（標題尾端的天數每天不同，不能拿整個標題比）
    title: str
    body: str


def _farm_members(today: date, fetch: Fetch) -> Iterable[Reminder]:
    if not 9 <= today.month <= 11:
        return
    for season in fetch(FARM)["seasons"]:
        if season["year"] != today.year or season["members"]["status"] != "pending":
            continue
        days = (today - date.fromisoformat(season["final_game_date"])).days
        if days >= MEMBERS_AFTER_DAYS:
            key = f"{MARK} {today.year} 二軍總冠軍賽成員未進站"
            yield Reminder(key, f"{key}（第 {days} 天，期限第 {MEMBERS_DEADLINE_DAYS} 天）", (
                f"{today.year} 二軍總冠軍已確定，但冠軍隊出賽成員還沒進站，紀錄頁顯示待確認。\n\n"
                f"- 封王日：{season['final_game_date']}；期限是封王後第 {MEMBERS_DEADLINE_DAYS} 天。\n"
                "- 每日更新會自動補，通常是來源還沒登錄球員數據。\n"
                "- 請專案 PM 查每日更新的 `f_box` 結果；來源到期限仍沒有資料時，改用其他取得方式（需另外授權）。\n"))


def _major_schedule(today: date, fetch: Fetch) -> Iterable[Reminder]:
    if today.month != 3:
        return
    if not any(game["kind_code"] == "A" for game in fetch(CALENDAR.format(year=today.year))["items"]):
        key = f"{MARK} {today.year} 一軍賽程尚未進站"
        yield Reminder(key, key, (
            f"正式站還沒有任何 {today.year} 一軍例行賽賽程。全站靠賽程的首場日期切換到新球季，沒有賽程就會停在去年。\n\n"
            "- 若一軍賽程發布仍在暫停，請恢復，並確認隔天有匯入。\n"
            "- 請在 3 月 20 日前完成，留時間處理失敗。\n"))


def _yearly(today: date, _fetch: Fetch) -> Iterable[Reminder]:
    if today.month == 12 and today.day >= 20 and today.year + 1 >= FIRST_YEARLY_SEASON:
        season = today.year + 1
        key = f"{MARK} {season} 一軍賽程：球場公布前要不要暫停發布"
        yield Reminder(key, key, (
            f"1 月 1 日起，{season} 一軍賽程會自動匯入正式站，球場還沒公布時會先出現沒有球場的比賽。\n\n"
            "- 要等球場公布：請在 12 月 31 日前告訴專案 PM 暫停；公布後再說一聲恢復。\n"
            "- 不介意先看到沒有球場的賽程：直接關閉這張 Issue。\n"))
    if today.month == 2 and today.year >= FIRST_YEARLY_SEASON:
        key = f"{MARK} {today.year} 年度授權更新"
        yield Reminder(key, key, (
            f"{today.year} 開季前要核准一次年度更新。沒有核准，正式站的每日數據不會寫入，也不會報錯。\n\n"
            "- 需求方：回覆同意即可。\n"
            "- 執行者：依 `docs/AI_RUNBOOK.md` 的開季步驟備份、結轉生涯分項、產生當年授權，並做零寫入驗證。\n"
            "- 請在一、二軍開打前完成。\n"))


CHECKS = (_farm_members, _major_schedule, _yearly)


def due(today: date, fetch: Fetch) -> list[Reminder]:
    return [reminder for check in CHECKS for reminder in check(today, fetch)]


def open_missing(reminders: Iterable[Reminder], tracker) -> None:
    reminders = list(reminders)
    if not reminders:
        return
    titles = tracker.existing()
    for reminder in reminders:
        if any(title.startswith(reminder.key) for title in titles):
            print(f"已開過：{reminder.key}")
        else:
            tracker.create(reminder)


def _get_json(url: str, headers: dict | None = None, data: bytes | None = None):
    request = urllib.request.Request(url, data=data, headers={"User-Agent": USER_AGENT, **(headers or {})})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read())


class GitHubIssues:
    def __init__(self, repository: str, token: str, assignee: str) -> None:
        self.url = f"{GITHUB_API}/repos/{repository}/issues"
        self.headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"}
        self.assignee = assignee

    def existing(self) -> list[str]:
        titles: list[str] = []
        for page in range(1, MAX_PAGES + 1):
            rows = _get_json(f"{self.url}?state=all&creator=github-actions%5Bbot%5D&per_page=100&page={page}", self.headers)
            titles += [row["title"] for row in rows]
            if len(rows) < 100:
                return titles
        raise ValueError("既有 Issue 超過可查範圍，不開新的以免重複")

    def create(self, reminder: Reminder) -> None:
        payload = {"title": reminder.title, "body": reminder.body, "assignees": [self.assignee]}
        created = _get_json(self.url, {**self.headers, "Content-Type": "application/json"}, json.dumps(payload).encode())
        print(f"已開：{reminder.title} {created['html_url']}")


class TrialRun:
    def existing(self) -> list[str]:
        return []

    def create(self, reminder: Reminder) -> None:
        print(f"試跑，不開 Issue：{reminder.title}\n{reminder.body}")


def _fixtures(directory: Path) -> Fetch:
    return lambda path: json.loads((directory / ("calendar.json" if "calendar" in path else "farm-championships.json")).read_text())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--create", action="store_true", help="真的開 Issue；需要 GITHUB_TOKEN 與 GITHUB_REPOSITORY")
    parser.add_argument("--today", type=date.fromisoformat, help="假設今天是哪一天（只能試跑）")
    parser.add_argument("--fixture-dir", type=Path, help="改讀這個目錄的 farm-championships.json、calendar.json（只能試跑）")
    args = parser.parse_args(argv)
    if args.create and (args.today or args.fixture_dir):
        parser.error("--create 不得搭配 --today 或 --fixture-dir")
    fetch: Fetch = _fixtures(args.fixture_dir) if args.fixture_dir else (lambda path: _get_json(SITE + path))
    today = args.today or datetime.now(TAIPEI).date()
    try:
        reminders = due(today, fetch)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"查不到需要的資料：{type(error).__name__}: {error}", file=sys.stderr)
        return 1
    if not reminders:
        print(f"{today} 沒有需要提醒的事")
    if args.create:
        tracker = GitHubIssues(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"],
                               os.environ["GITHUB_REPOSITORY_OWNER"])
    else:
        tracker = TrialRun()
    open_missing(reminders, tracker)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
