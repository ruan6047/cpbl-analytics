#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——Deploy 工作流程每次部署都呼叫；不要刪
"""依改動的檔案判斷部署規模：要不要部署、換哪一邊、有沒有 migration（#512）。

    python3 scripts/change_scale.py <改動前> <改動後>          # 給人看
    python3 scripts/change_scale.py <改動前> <改動後> --json   # 給部署流程

只看檔名，不看內容。表上沒有的路徑或比對失敗一律算「大」、兩邊都換。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys

SMALL, MEDIUM, LARGE = "小", "中", "大"
API, WEB = "後端", "前端"

# 由上往下，第一個符合的算數。第三欄是要換的容器。
RULES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (r"migrations/.*", LARGE, (API,)),
    (r"pyproject\.toml|uv\.lock|Dockerfile|\.dockerignore", LARGE, (API,)),
    (r"web/(package(-lock)?\.json|next\.config\.ts|Dockerfile|\.dockerignore)", LARGE, (WEB,)),
    (r"ops/deploy/compose\.yml", LARGE, (API, WEB)),
    # 部署流程自己：不在映像裡，不必換容器；主機程式要重跑 install.sh 才會更新。
    (r"ops/deploy/.*|\.github/workflows/deploy\.yml", LARGE, ()),
    (r"scripts/jobs\.py|src/cpbl/db\.py|src/cpbl/ingest/(run_)?live_[^/]*", LARGE, (API,)),
    (r"docs/.*|\.wf/.*|[^/]+\.md", SMALL, ()),
    (r"tests/.*|web/test/.*|web/src/.*\.test\.tsx?", SMALL, ()),
    (r"web/.*", MEDIUM, (WEB,)),
    (r"src/.*", MEDIUM, (API,)),
    # Dockerfile 複製進映像的其餘排程檔。
    (r"scripts/(refresh_status|schedule_watch|alert_watch|alert_ping)\.py|scripts/schedule-registry\.json",
     MEDIUM, (API,)),
    (r"scripts/.*|ops/.*|\.github/.*", SMALL, ()),
    # 兩個映像都不含的其他現有路徑。
    (r"(design|config|logs|\.basedpyright|\.codex|\.junie)/.*|\.env\.example|\.gitignore|docker-compose[^/]*\.yml",
     SMALL, ()),
)


def classify(changes: list[tuple[str, str]]) -> dict:
    """``changes`` 是 (git 狀態字母, 路徑)。"""
    order = (SMALL, MEDIUM, LARGE)
    scale, sides, why = SMALL, set(), []
    new_migrations, edited_migrations = [], []
    for status, path in changes:
        size, moves = next(((s, m) for pattern, s, m in RULES if re.fullmatch(pattern, path)), (LARGE, (API, WEB)))
        scale = max(scale, size, key=order.index)
        sides.update(moves)
        if size == LARGE:
            why.append(path)
        if re.fullmatch(r"migrations/[^/]+\.sql", path):
            (new_migrations if status == "A" else edited_migrations).append(path.removeprefix("migrations/"))
    return {"scale": scale, "api": API in sides, "web": WEB in sides, "large_because": why,
            "migrations": sorted(new_migrations), "edited_migrations": sorted(edited_migrations)}


def changed_files(before: str, after: str) -> list[tuple[str, str]]:
    out = subprocess.run(
        ["git", "diff", "--name-status", "--no-renames", "-z", before, after, "--"],
        capture_output=True, text=True, check=True).stdout.split("\0")
    return list(zip(out[0::2], out[1::2], strict=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="依改動的檔案判斷部署規模")
    parser.add_argument("before")
    parser.add_argument("after")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = classify(changed_files(args.before, args.after))
    except subprocess.CalledProcessError as error:
        print(error.stderr.strip(), file=sys.stderr)
        result = {**classify([("M", "")]), "large_because": ["比對失敗"]}
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    sides = "、".join(name for name, on in ((API, result["api"]), (WEB, result["web"])) if on)
    print(f"部署規模：{result['scale']}。{'要換：' + sides if sides else '不必部署'}。")
    for label, key in (("算大是因為", "large_because"), ("新增的 migration", "migrations"),
                       ("改到既有的 migration（不可部署）", "edited_migrations")):
        if result[key]:
            print(f"{label}：{'、'.join(result[key])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
