#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——這就是給你跑的；不要刪
"""歷任總教練全面比對（#494）：正式站回應存檔，逐列比對兩頁、加總、任期年份與修正前後差異。

用法（步驟見 docs/AI_RUNBOOK.md §3〈總教練舊資料校正（#494）〉）：
  uv run python scripts/compare_head_managers.py fetch DIR             # 只做 HTTP GET，約 84 次，每次間隔 0.3 秒
  uv run python scripts/compare_head_managers.py check DIR             # 單一時點：兩頁一致、加總、沒執教的年份
  uv run python scripts/compare_head_managers.py diff BEFORE AFTER     # 修正前後：只有校正檔列的人可以變

唯讀：不連資料庫。``check``／``diff`` 只讀存檔與 repo 內的資源檔，不上網。
退出碼：0 全部符合；1 有不符（逐列印出）；2 參數錯或存檔不完整。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from cpbl import head_managers as hm

BASE_URL = "https://cpbl.ruan-ruan.com"
INTERVAL_SECONDS = 0.3
TEAMS = {code: short for short, code in hm.TEAM_CODES.items()}
# 任期中間沒有執教的年份（球團, 姓名）；逐年依據見 #494 規劃 §2。
NOT_COACHING: dict[tuple[str, str], tuple[int, ...]] = {
    ("AAA011", "徐生明"): (1994, 1995),
    ("ADD011", "羅國璋"): (2008, 2009, 2010, 2011, 2012),
    ("AEO011", "劉榮華"): (2007, 2009, 2010),
    ("AJL011", "蔡榮宗"): (2004, 2005, 2006, 2007, 2008, 2009),
    ("AJL011", "洪一中"): (2010,),
}
# 逐年數字只有維基一個來源（淡江棒球維基館沒有對應列）：一致與加總相符不代表核對過。
WIKI_ONLY = ("林家祥 1997、1998", "町田行彥 1997", "寺岡孝 1999", "榊原良行 2004", "大威 2014", "張建銘 2016",
             "許聖杰 2017", "高志綱 2022", "陳江和 2023")

Row = dict[str, Any]
Key = tuple[str, str, int]


def fetch(directory: Path, base_url: str = BASE_URL) -> int:
    """逐一 GET 存檔；已存在的檔案略過（中斷後可接續）。⛔ 要新的時點就用新目錄。"""
    (directory / "coach").mkdir(parents=True, exist_ok=True)
    count = 0

    def save(path: Path, url_path: str) -> Any:
        nonlocal count
        if not path.exists():
            request = urllib.request.Request(base_url + url_path, headers={"User-Agent": "generic-reader/1.0"})
            with urllib.request.urlopen(request, timeout=30) as response:
                body = response.read()
            json.loads(body)  # 不是 JSON 就不存檔
            path.write_bytes(body)
            count += 1
            time.sleep(INTERVAL_SECONDS)
        return json.loads(path.read_text(encoding="utf-8"))

    names: set[str] = set()
    for code in TEAMS:
        names |= {m["name"] for m in save(directory / f"players-{code}.json", f"/api/v1/teams/{code}/players")["managers"]}
        save(directory / f"style-{code}.json", f"/api/v1/teams/{code}/style")
    for name in sorted(names):
        save(directory / "coach" / f"{name}.json", f"/api/v1/people/coach/{urllib.parse.quote(name)}")
    print(f"GET {count} 次；{len(TEAMS)} 隊、{len(names)} 位總教練 → {directory}")
    return 0


def _row(code: str, name: str, first: int, last: int, r: Row, ties: str) -> Row:
    return {"team": code, "name": name, "from": first, "to": last, "g": r["g"], "w": r["w"], "l": r["l"],
            "t": r[ties], "win_pct": r["win_pct"], "postseason": r["postseason"], "championships": r["championships"],
            "unverified": r.get("record_unverified", False), "not_yet_played": r.get("not_yet_played", False)}


def load(directory: Path) -> tuple[dict[Key, Row], dict[Key, Row], dict[str, dict[int, str | None]]]:
    """（球隊頁列, 教練頁列, 球風標記）；前兩者以（球團, 姓名, 起始年）為鍵。"""
    def read(path: Path) -> Any:
        return json.loads(path.read_text(encoding="utf-8"))

    team: dict[Key, Row] = {}
    coach: dict[Key, Row] = {}
    for code in TEAMS:
        for m in read(directory / f"players-{code}.json")["managers"]:
            key = (code, m["name"], m["from"])
            if key in team:
                raise ValueError(f"球隊頁有重複列：{key}")
            team[key] = _row(code, m["name"], m["from"], m["to"], m, "t")
    for name in sorted({name for _, name, _ in team}):
        for e in read(directory / "coach" / f"{name}.json")["manager_eras"]:
            coach[e["team_code"], name, e["from_year"]] = _row(e["team_code"], name, e["from_year"], e["to_year"], e, "ties")
    styles = {code: {s["year"]: s["manager"] for s in read(directory / f"style-{code}.json")["seasons"]} for code in TEAMS}
    return team, coach, styles


def show(r: Row | None) -> str:
    if r is None:
        return "（沒有這一列）"
    record = "無法確認" if r["unverified"] else f"{r['w']}-{r['l']}-{r['t']}（{r['g']} 場，勝率 {r['win_pct']}）"
    return f"{r['from']}–{r['to']} {record} 季後賽 {r['postseason']} 冠軍 {r['championships']}"


def check(directory: Path) -> list[str]:
    team, coach, _ = load(directory)
    print(f"球隊頁 {len(team)} 列、教練頁 {len(coach)} 列、{len({k[:2] for k in team})} 組（球團, 姓名）")
    problems = [f"兩頁不同：{TEAMS[k[0]]} {k[1]}　球隊頁 {show(team.get(k))}　教練頁 {show(coach.get(k))}"
                for k in sorted(team.keys() | coach.keys()) if team.get(k) != coach.get(k)]
    for r in team.values():
        label = f"{TEAMS[r['team']]} {r['name']} {show(r)}"
        record = [r[k] for k in ("g", "w", "l", "t")]
        if r["unverified"]:
            print(f"無法確認（不顯示戰績）：{label}")
            if record != [None] * 4:
                problems.append(f"標了無法確認卻有戰績：{label}")
        elif None in record:
            problems.append(f"戰績是空的卻沒標無法確認：{label}")
        elif sum(record[1:]) != record[0]:
            problems.append(f"勝敗和相加 {sum(record[1:])} 不等於場數：{label}")
        if absent := [y for y in NOT_COACHING.get((r["team"], r["name"]), ()) if r["from"] <= y <= r["to"]]:
            problems.append(f"任期含沒執教的年份 {absent}：{label}")
    print("只有維基一個來源、沒有另外核對：" + "、".join(WIKI_ONLY))
    return problems


def diff(before: Path, after: Path) -> list[str]:
    old, _, old_styles = load(before)
    new, _, new_styles = load(after)
    want: dict[tuple[str, str], set[tuple]] = {}
    for c in hm.load_corrections():
        want.setdefault((c["team_code"], c["name"]), set()).add(
            (c["from_year"], c["to_year"], c["g"], c["w"], c["l"], c["ties"]))
    problems = []
    same = 0
    for person in sorted({k[:2] for k in old} | {k[:2] for k in new}):
        a = [r for k, r in sorted(old.items()) if k[:2] == person]
        b = [r for k, r in sorted(new.items()) if k[:2] == person]
        if a != b:
            print(f"{'預期要改' if person in want else '不該改'}：{TEAMS[person[0]]} {person[1]}")
            print("".join(f"  前 {show(r)}\n" for r in a) + "\n".join(f"  後 {show(r)}" for r in b))
            if person not in want:
                problems.append(f"不該改的人變了：{TEAMS[person[0]]} {person[1]}")
        else:
            same += len(a)
        if sum(r["championships"] for r in a) != sum(r["championships"] for r in b):
            problems.append(f"冠軍數總和變了：{TEAMS[person[0]]} {person[1]}")
        if person in want and {(r["from"], r["to"], r["g"], r["w"], r["l"], r["t"]) for r in b} != want[person]:
            problems.append(f"與校正檔不同：{TEAMS[person[0]]} {person[1]}")
    print(f"沒有變的列：{same}")
    for code, short in TEAMS.items():
        a, b = old_styles[code], new_styles[code]
        print(f"球風 {short}：" + "、".join(f"{y} {b.get(y) or '不標'}" for y in sorted(b)))
        problems += [f"球風 {short} {y} 變了：{a.get(y)} → {b.get(y)}" for y in sorted(a.keys() | b.keys())
                     if y < hm.FIRST_YEAR and (y in a, a.get(y)) != (y in b, b.get(y))]
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, args in (("fetch", ["dir"]), ("check", ["dir"]), ("diff", ["before", "after"])):
        p = sub.add_parser(name)
        for a in args:
            p.add_argument(a, type=Path)
    args = parser.parse_args(argv)
    if args.command == "fetch":
        return fetch(args.dir)
    try:
        problems = check(args.dir) if args.command == "check" else diff(args.before, args.after)
    except (OSError, ValueError, KeyError) as exc:
        print(f"存檔不完整或格式不符：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print("\n".join(f"不符：{p}" for p in problems) if problems else "結果：全部符合")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
