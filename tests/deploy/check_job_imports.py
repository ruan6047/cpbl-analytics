"""在後端映像裡執行（CI 的 image-build）：載入每日、每週更新會用到的模組，包括函式內才 import 的。"""
import ast
import importlib
import sys

sys.path.insert(0, "/app/jobs")
entries = ["jobs", *(f"cpbl.ingest.{name}" for name in (
    "vps_derived", "vps_season_daily", "vps_season_matchups", "vps_season_pipeline", "vps_weekly_pitches", "vps_www_residual"))]
wanted = set()
for entry in entries:
    with open(importlib.import_module(entry).__file__) as file:
        for node in ast.walk(ast.parse(file.read())):
            if isinstance(node, ast.Import):
                wanted.update((alias.name, None) for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                wanted.update((node.module, alias.name) for alias in node.names)
# jobs.py 的 pi_* 是樹莓派上的晚間送件工具，本來就不在這個映像裡，每日、每週更新也不用。
wanted = {(module, name) for module, name in wanted if not module.startswith("pi_")}
for module, name in sorted(wanted, key=str):
    loaded = importlib.import_module(module)
    if name and not hasattr(loaded, name):
        importlib.import_module(f"{module}.{name}")
print(f"每日、每週更新用到的 {len(wanted)} 個匯入都成功")
