"""#512 部署時只套用指名的 migration。"""
from __future__ import annotations

from contextlib import contextmanager

import psycopg
import pytest

from cpbl import deploy_migrations as dm


def test_apply_runs_only_named_files_in_one_transaction(monkeypatch):
    ran = []

    class Connection:
        def execute(self, sql):
            ran.append(sql)
            if sql == "bad":
                raise psycopg.errors.DivisionByZero("x")

    @contextmanager
    def conn():
        ran.append("begin")
        try:
            yield Connection()
        except Exception:
            ran.append("rollback")
            raise
        ran.append("commit")

    monkeypatch.setattr(dm, "conn", conn)
    dm.apply({"082_a.sql": "one", "083_b.sql": "two"})
    assert ran == ["begin", "SET LOCAL lock_timeout = '5s'", "one", "two", "commit"]
    ran.clear()
    with pytest.raises(psycopg.Error):
        dm.apply({"082_a.sql": "one", "083_b.sql": "bad"})
    assert ran[-1] == "rollback" and "commit" not in ran


@pytest.mark.parametrize("argv", [[], ["--help"], ["../x.sql"], ["082_a.sql;"], ["082_a.sql", "x"]])
def test_other_arguments_do_nothing(argv, monkeypatch):
    monkeypatch.setattr(dm, "conn", lambda: pytest.fail("不該連資料庫"))
    assert dm.main(argv) == 64
