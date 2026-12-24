"""部署時只套用這次新增的 migration（#512）。

正式庫沒有 ``cpbl.schema_migrations`` 紀錄，跑整套 :func:`cpbl.db.migrate` 會重跑全部檔案，
所以由部署流程指名檔案，本模組只跑那幾支，也不寫紀錄表。由主機的 ``cpbl-deploy`` 在新版映像的
一次性容器內呼叫::

    python -m cpbl.deploy_migrations tables 082_x.sql   # 印出部署前要備份的表
    python -m cpbl.deploy_migrations apply 082_x.sql    # 單一交易套用
"""

from __future__ import annotations

import re
import sys

import psycopg

from cpbl.db import _migrations_dir, conn

_FILE = re.compile(r"\d{3}_[a-z0-9_]+\.sql")
_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.S)
_TABLE = re.compile(r'\bcpbl\."?([a-z_][a-z0-9_]*)', re.I)
# 看不出會改到哪些表的寫法：匿名區塊、動態 SQL、連帶影響、改搜尋路徑。
_UNCLEAR = re.compile(
    r"\bDO\s*(\$|'|LANGUAGE\b)|\bEXECUTE\s+(?!FUNCTION\b|PROCEDURE\b)|\bCASCADE\b|\bCALL\b|\bsearch_path\b", re.I)


def mentioned_tables(sql: str) -> set[str] | None:
    """SQL 提到的 ``cpbl.`` 名稱；判斷不出來回 None（＝整個 schema 都要備份）。"""
    body = _COMMENT.sub(" ", sql)
    names = {name.lower() for name in _TABLE.findall(body)}
    return None if _UNCLEAR.search(body) or not names else names


def tables_to_back_up(sqls: list[str]) -> list[str]:
    """已存在、部署前要備份的表與序列。"""
    found = [mentioned_tables(sql) for sql in sqls]
    with conn() as c:
        existing = {row[0] for row in c.execute(
            "SELECT relname FROM pg_class WHERE relnamespace = to_regnamespace('cpbl') AND relkind IN ('r', 'S')")}
    if None in found:
        return sorted(existing)
    return sorted(existing & set().union(*(names or set() for names in found)))


def apply(files: dict[str, str]) -> None:
    with conn() as c:
        # 等不到鎖就放棄，不讓後面的網站查詢一直排隊。
        c.execute("SET LOCAL lock_timeout = '5s'")
        for name, sql in files.items():
            print(name, file=sys.stderr, flush=True)
            c.execute(sql)  # type: ignore[arg-type]


def main(argv: list[str]) -> int:
    action, *names = argv or [""]
    if action not in ("tables", "apply") or not names or not all(_FILE.fullmatch(n) for n in names):
        print("用法：python -m cpbl.deploy_migrations tables|apply NNN_xxx.sql ...", file=sys.stderr)
        return 64
    files = {name: (_migrations_dir() / name).read_text(encoding="utf-8") for name in sorted(names)}
    try:
        if action == "tables":
            print(" ".join(tables_to_back_up(list(files.values()))))
        else:
            apply(files)
    except psycopg.Error as error:
        print(f"{type(error).__name__} {error.sqlstate}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
