"""#512 部署時只套用指名的 migration；備份哪些表由 SQL 文字判斷，判斷不出來就全部備份。"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest

from cpbl import deploy_migrations as dm


@pytest.mark.parametrize(("sql", "tables"), [
    ("ALTER TABLE cpbl.games ADD COLUMN IF NOT EXISTS x int;", {"games"}),
    ("-- cpbl.old 只是註解\nCREATE TABLE IF NOT EXISTS cpbl.a (id int REFERENCES cpbl.\"b\");", {"a", "b"}),
    ("INSERT INTO cpbl.a VALUES (1) ON CONFLICT DO NOTHING;", {"a"}),
    ("INSERT INTO cpbl.a VALUES (1) ON CONFLICT (id)\nDO UPDATE SET x = 1;", {"a"}),
    ("CREATE TRIGGER t BEFORE UPDATE ON cpbl.a FOR EACH ROW EXECUTE FUNCTION cpbl.f();", {"a", "f"}),
    ("DO $$ BEGIN ALTER TABLE cpbl.a ADD x int; END $$;", None),
    ("DROP TABLE cpbl.a CASCADE;", None),
    ("SET search_path = cpbl; ALTER TABLE a ADD x int;", None),
    ("SELECT 1;", None),
])
def test_tables_to_back_up_are_read_from_the_sql(sql, tables):
    assert dm.mentioned_tables(sql) == tables


def test_every_existing_migration_is_classified():
    """用現有檔案當樣本：每支要嘛列得出表，要嘛明確落到「全部備份」。"""
    files = sorted(Path("migrations").glob("*.sql"))
    clear = [f.name for f in files if dm.mentioned_tables(f.read_text())]
    assert len(files) > 80 and len(clear) > len(files) / 2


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


@pytest.mark.parametrize("argv", [[], ["--help"], ["apply"], ["apply", "../x.sql"], ["apply", "082_a.sql;"], ["drop", "082_a.sql"]])
def test_other_arguments_do_nothing(argv, monkeypatch):
    monkeypatch.setattr(dm, "conn", lambda: pytest.fail("不該連資料庫"))
    assert dm.main(argv) == 64
