"""部署時只套用這次新增的 migration（#512）。

正式庫沒有 ``cpbl.schema_migrations`` 紀錄，跑整套 :func:`cpbl.db.migrate` 會重跑全部檔案，
所以由主機的 ``cpbl-deploy`` 比對新舊映像後指名檔案，在新版映像的一次性容器內呼叫本模組。
本模組只跑那幾支，單一交易，也不寫紀錄表::

    python -m cpbl.deploy_migrations 082_x.sql
"""

from __future__ import annotations

import re
import sys

import psycopg

from cpbl.db import _migrations_dir, conn

_FILE = re.compile(r"\d{3}_[a-z0-9_]+\.sql")


def apply(files: dict[str, str]) -> None:
    with conn() as c:
        # 等不到鎖就放棄，不讓後面的網站查詢一直排隊。
        c.execute("SET LOCAL lock_timeout = '5s'")
        for name, sql in files.items():
            print(name, file=sys.stderr, flush=True)
            c.execute(sql)  # type: ignore[arg-type]


def main(names: list[str]) -> int:
    if not names or not all(_FILE.fullmatch(name) for name in names):
        print("用法：python -m cpbl.deploy_migrations NNN_xxx.sql ...", file=sys.stderr)
        return 64
    try:
        apply({name: (_migrations_dir() / name).read_text(encoding="utf-8") for name in sorted(names)})
    except psycopg.Error as error:
        print(f"{type(error).__name__} {error.sqlstate}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
