#!/usr/bin/env python3
# LIFECYCLE: standing · 常設工具——Deploy 與 CI 工作流程每次都呼叫；不要刪
"""依改動的檔案判斷部署規模：要不要部署、換哪一邊、有沒有 migration（#512）。

    python3 scripts/change_scale.py <改動前> <改動後>          # 給人看
    python3 scripts/change_scale.py <改動前> <改動後> --json   # 給部署流程
    python3 scripts/change_scale.py <改動前> <改動後> --ci     # 給 CI：哪些工作要跑

只看檔名，不看內容。表上沒有的路徑一律算「大」、兩邊都換。比對失敗就以錯誤結束，不猜。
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


def ci_jobs(paths: list[str]) -> dict[str, bool]:
    """CI 各工作要不要跑。CI 設定或本檔有改、沒有改動可看，就全部照跑。"""
    scale = classify([("M", path) for path in paths])
    everything = not paths or bool({".github/workflows/ci.yml", "scripts/change_scale.py"} & set(paths))
    return {
        # 完整後端測試。只改文件或前端時，api 仍會跑讀得到這些檔案的測試。
        "tests": everything or not all(re.fullmatch(r"docs/.*|\.wf/.*|[^/]+\.md|web/.*", path) for path in paths),
        "web": everything or scale["web"] or any(path.startswith("web/") for path in paths),
        "typecheck": everything or scale["api"] or any(path.startswith(".basedpyright/") for path in paths),
        # 建映像並演練部署。
        "image": everything or scale["api"] or scale["scale"] == LARGE
        or any(path.startswith("tests/deploy/") for path in paths),
    }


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
    parser.add_argument("--ci", action="store_true")
    args = parser.parse_args(argv)
    try:
        changes = changed_files(args.before, args.after)
    except subprocess.CalledProcessError as error:
        print(error.stderr.strip(), file=sys.stderr)
        return 1
    if args.ci:
        for job, needed in ci_jobs([path for _, path in changes]).items():
            print(f"{job}={str(needed).lower()}")
        return 0
    result = classify(changes)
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
