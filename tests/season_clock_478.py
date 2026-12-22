"""#478 演練用的假時鐘：把程式與 SQL 的「今天」一起換成指定日期。

選場、完賽判定與分項重算都用資料庫的 ``CURRENT_DATE``，只換 Python 時鐘的話，2027 年的場次會全部被當成未來。
作法是在測試的連線上換掉 SQL 文字裡的「今天」，不動資料庫主機的時間，也不改受測程式。
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import psycopg
from psycopg import sql
from psycopg_pool import ConnectionPool

from cpbl import db
from cpbl.completion import TAIPEI_TODAY_SQL, UTC_TODAY_SQL
from cpbl.ingest import splits_calc

TZ = ZoneInfo("Asia/Taipei")


class Clock:
    """``at`` 可以在測試途中往後撥。"""

    def __init__(self, at: datetime):
        self.at = at

    def python(self):
        clock = self

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.at.astimezone(tz) if tz else clock.at.replace(tzinfo=None)

        return Frozen

    def day(self):
        clock = self

        class Frozen(date):
            @classmethod
            def today(cls):
                return clock.at.astimezone(TZ).date()

        return Frozen

    def cursor(self):
        clock = self

        class Today(psycopg.Cursor):
            def execute(self, query, params=None, **kwargs):
                text = query.as_string(self) if isinstance(query, sql.Composable) else query
                today = f"DATE '{clock.at.astimezone(TZ).date().isoformat()}'"
                for name in (TAIPEI_TODAY_SQL, UTC_TODAY_SQL):
                    text = text.replace(name, today)
                return super().execute(text, params, **kwargs)

        return Today


def install(monkeypatch, dsn: str, clock: Clock, *modules) -> ConnectionPool:
    """換掉連線池（SQL 的今天）與指定模組的 ``datetime``（Python 的今天）。"""
    pool = ConnectionPool(dsn, min_size=0, max_size=4, open=True, configure=db._configure,
                          kwargs={"cursor_factory": clock.cursor()})
    monkeypatch.setattr(db, "_pool", pool)
    # 逐打席分項會略過「還沒到的場次」；不換掉的話 2027 的打席全被略過，而且不報錯。
    monkeypatch.setattr(splits_calc, "date", clock.day())
    for module in modules:
        monkeypatch.setattr(module, "datetime", clock.python())
    return pool
