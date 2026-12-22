"""#469：冠軍補列 SQL 在真 PostgreSQL（CI 資料基底 ``tests/ci_base.py``）上的契約。

只在主 DSN 是已載入的 CI 基底時跑（``ci_base.active()``，或連線目標庫名為 ``cpbl_ci_base`` 或其 xdist 複本
``cpbl_ci_base_gwN``——CI 首輪實測 ``active()`` 在本檔讀到 False，原因未查明，故以庫名補判）；⛔ 本機正式庫或其他庫一律 skip。
全部在單一交易內做、結束 ROLLBACK，基底不留任何列。

驗假 cursor 驗不到的事：
1. 欄位名／型別／CHECK（``verified`` 須帶 ``verified_at``）／FK（``championship_managers`` → ``championships``）真的吃得下。
2. 亞軍取自真實決勝場列（基底收了 2026/C/6：主 味全、客 中信兄弟）。
3. 第二次呼叫不改任何列；1990–2025 既有列逐欄不變。
4. ``read_major_closure`` 在真 schema 上讀得出一軍判定（不拋錯；值不斷言，基底不保證收齊判定所需的戰績）。
"""

from __future__ import annotations

from datetime import UTC, datetime

import ci_base
import pytest

from cpbl.ingest import championships as ch
from tests import test_season_close as real391

NOW = datetime(2026, 11, 29, 3, 10, tzinfo=UTC)
REAL_MAJOR_2026 = real391.major(real391.major_games())
HISTORY_SQL = "SELECT * FROM cpbl.championships WHERE year BETWEEN 1990 AND 2025 ORDER BY year"


def _on_ci_base() -> bool:
    import re

    from psycopg import conninfo

    from cpbl.config import settings

    dbname = conninfo.conninfo_to_dict(settings.database_url).get("dbname") or ""
    return ci_base.active() or re.fullmatch(r"cpbl_ci_base(_gw\d+)?", dbname) is not None


@pytest.fixture()
def cur():
    if not _on_ci_base():
        pytest.skip("主 DSN 不是 CI 資料基底：冠軍補列的寫入契約只在拋棄式基底上跑")
    import psycopg

    from cpbl.config import settings

    with psycopg.connect(settings.database_url, connect_timeout=5) as c:
        assert c.execute("SELECT current_database()").fetchone()[0].startswith("cpbl_ci_base")
        try:
            yield c.cursor()
        finally:
            c.rollback()


def test_autofill_sql_inserts_once_and_never_touches_history(cur):
    cur.execute("SELECT count(*) FROM cpbl.championships WHERE year = 2026")
    if cur.fetchone()[0]:
        pytest.skip("基底已有 2026 冠軍列（重產基底後請改用尚無冠軍列的年份）")
    cur.execute(HISTORY_SQL)
    before = cur.fetchall()
    assert len(before) == 36

    first = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})
    second = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert (first["action"], first["manager"]) == ("inserted", "inserted")
    assert (second["action"], second["manager"]) == ("present", "present")
    cur.execute("SELECT champion_team_code, runner_up_team_code, franchise_code, source_url, "
                "verification_status, verified_at FROM cpbl.championships WHERE year = 2026")
    assert cur.fetchall() == [("AAA011", "ACN011", "AAA011",
                               "https://www.cpbl.com.tw/box?year=2026&KindCode=C&gameSno=6", "verified", NOW)]
    cur.execute("SELECT manager_name, franchise_code, source_url, verification_status, verified_at, note "
                "FROM cpbl.championship_managers WHERE year = 2026")
    assert cur.fetchall() == [("葉君璋", "AAA011", ch.HEAD_MANAGERS_URL, "verified", NOW, ch.HEAD_MANAGERS_NOTE)]
    cur.execute(HISTORY_SQL)
    assert cur.fetchall() == before


def _manager_members(cur, year: int) -> list[str]:
    cur.execute("SELECT player_id FROM cpbl.championship_members WHERE year = %s AND role = 'manager'", (year,))
    return [r[0] for r in cur.fetchall()]


@pytest.mark.parametrize("namesakes", [1, 2])
def test_backfilled_manager_reaches_members_only_when_the_name_is_unique(cur, namesakes):
    """#476：2026 起成員表的總教練取自 championship_managers；同名多位球員 ⇒ 不歸戶。既有年份成員不變。"""
    cur.execute("SELECT count(*) FROM cpbl.championships WHERE year = 2026")
    if cur.fetchone()[0]:
        pytest.skip("基底已有 2026 冠軍列")
    cur.execute("SELECT id FROM cpbl.players WHERE name = '葉君璋'")
    ids = [r[0] for r in cur.fetchall()]
    for i in range(namesakes - len(ids)):
        cur.execute("INSERT INTO cpbl.players (id, name) VALUES (%s, '葉君璋') RETURNING id", (f"T47600000{i}",))
        ids.append(cur.fetchone()[0])
    assert len(ids) == namesakes

    ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})
    # 成員重建會 TRUNCATE；基底沒有 1990–2024 的球員逐年檔，這裡只驗 2026 的總教練列。
    ch._rebuild_members(cur, REAL_MAJOR_2026)

    assert _manager_members(cur, 2026) == (ids if namesakes == 1 else [])


def test_regular_season_teams_sql_on_real_games(cur):
    """可用隊碼第二條件（規劃修訂 r3 §7 甲）在真 ``games`` 上：當年一軍例行賽有出賽才算；歷史碼看它那一年。"""
    assert ch._played_regular_season(cur, 2026, ["AAA011", "ACN011"]) is True
    assert ch._played_regular_season(cur, 2026, ["AAA011", "ZZZ999"]) is False  # 形狀對、不存在
    assert ch._played_regular_season(cur, 2026, ["ACC011"]) is False            # 歷史碼（兄弟象），2026 沒參賽
    assert ch._played_regular_season(cur, 2013, ["ACC011"]) is True             # 同一個歷史碼在它的年份
    assert ch._played_regular_season(cur, 2026, ["ZZZ999"]) is False


@pytest.mark.parametrize("runner_up", ["ZZZ999", "ACC011"])
def test_autofill_refuses_runner_up_without_regular_season_that_year(cur, runner_up):
    """審核第 3 輪 finding 4 在真 PG 上：決勝場另一隊形狀對、但當年沒有一軍例行賽 ⇒ 不補任何列。"""
    cur.execute("SELECT count(*) FROM cpbl.championships WHERE year = 2026")
    if cur.fetchone()[0]:
        pytest.skip("基底已有 2026 冠軍列")
    cur.execute("UPDATE cpbl.games SET away_team_code = %s WHERE year = 2026 AND kind_code = 'C' AND game_sno = 6",
                (runner_up,))
    assert cur.rowcount == 1

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "no_decisive_game"
    cur.execute("SELECT (SELECT count(*) FROM cpbl.championships WHERE year = 2026)"
                " + (SELECT count(*) FROM cpbl.championship_managers WHERE year = 2026)")
    assert cur.fetchone()[0] == 0


def test_read_major_closure_runs_on_real_schema():
    if not _on_ci_base():
        pytest.skip("主 DSN 不是 CI 資料基底")

    closure = ch.read_major_closure()

    assert closure.league == "major"
    assert ch.coverage_through_year(closure) >= ch.CANONICAL_THROUGH_YEAR
