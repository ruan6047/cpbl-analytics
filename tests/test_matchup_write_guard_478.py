"""#478：投打對戰補正完成後，舊入口不得再把官方舊值寫進一軍（A、C、E）的對戰列；二軍（D）照舊。

判斷看「被寫入的那個資料庫」的生涯基底有沒有資料。三個入口都不真的執行：爬蟲換掉連官網的那一段，
同步腳本只取真腳本送往正式庫的 SQL，拿到隔離庫上跑（``CPBL_ISOLATED_TEST_DSN`` 未設即略過）。
"""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import time

import psycopg
import pytest

from cpbl import db
from cpbl.ingest import cpbl_fighting as fighting
from cpbl.ingest import matchup_correction as correction
from cpbl.ingest import matchup_store as store
from cpbl.ingest import run_scrape_fighting as entry
from tests import test_prod_sync_revision_seq as chain
from tests import test_sync_table_column_guard as shell
from tests.matchups_478 import matchup, player, rows
from tests.test_career_rollover_478 import isolated_db  # noqa: F401  只在 CPBL_ISOLATED_TEST_DSN 指到隔離庫時執行
from tests.test_matchup_correction_478 import _apply, origin  # noqa: F401

CAREER = store.CAREER
NEW_TABLES = (store.BASE, store.HIDDEN, store.SEASON_GAMES, correction.SNAPSHOT, correction.RECEIPT)


def _do(statement, *params):
    with db.conn() as c:
        c.execute(statement, params)


def _record(kind, pa=99):
    """官方對戰清單的一列（打者 1 對投手 11），數字和表內的都不同。"""
    return fighting._to_record({"HitterAcnt": player(1), "PitcherAcnt": player(11), "PlateAppearances": pa, "HittingCnt": 0, "StrikeOutCnt": 0},
                               CAREER, kind)


@pytest.fixture
def table(isolated_db):  # noqa: F811
    """還沒補正：A、D 各一列。"""
    with db.conn() as c:
        for kind in "AD":
            matchup(c, store.TABLE, 1, 11, {"一安": 1}, year=CAREER, kind_code=kind)
    return isolated_db


def _correct():
    with db.conn() as c:
        matchup(c, store.BASE, 1, 11, {"一安": 1}, kind_code="A", source="official")


def _pa(kind):
    return rows(CAREER, kind).get((1, 11), (None,))[0]


@pytest.mark.parametrize("state", ["沒有新表", "還沒補正"])
def test_every_kind_is_written_before_the_correction(table, state):
    if state == "沒有新表":
        _do(f"DROP TABLE {', '.join(NEW_TABLES)}")
    assert fighting.corrected_reason() is None
    assert fighting.upsert_matchups([_record(kind) for kind in "ACED"]) == 4
    assert [_pa(kind) for kind in "ACED"] == [99] * 4


def test_only_farm_rows_are_written_after_the_correction(table, caplog):
    _correct()
    with caplog.at_level(logging.WARNING):
        assert fighting.upsert_matchups([_record(kind) for kind in "ACED"]) == 1
    assert [_pa(kind) for kind in "ACED"] == [1, None, None, 99]
    assert "不寫入 3 列一軍對戰" in caplog.text


def test_restore_makes_the_table_writable_again(origin):  # noqa: F811
    _apply(origin)
    fighting.upsert_matchups([_record("A")])
    assert _pa("A") == 6        # 補正後的值沒有被蓋掉
    with db.conn() as c:
        correction.restore(c)
    assert fighting.upsert_matchups([_record("A")]) == 1 and _pa("A") == 99


def test_a_write_that_overlaps_the_correction_waits_and_then_sees_it(table):
    """補正還沒提交時就開始寫：要等它提交，再看補正做了沒有。"""
    blocker = psycopg.connect(table)
    blocker.execute(f"LOCK TABLE {store.TABLE} IN SHARE ROW EXCLUSIVE MODE")
    matchup(blocker, store.BASE, 1, 11, {"一安": 1}, kind_code="A", source="official")
    wrote = []
    writer = threading.Thread(target=lambda: wrote.append(fighting.upsert_matchups([_record("A")])))
    writer.start()
    time.sleep(1)
    assert wrote == []
    blocker.commit()
    blocker.close()
    writer.join(20)
    assert wrote == [0] and _pa("A") == 1


class Site:
    """代替官網：記下問了哪些賽別，每個都回一列。"""

    asked: list[str] = []

    def __init__(self, acnt, delay):
        pass

    def teams_faced(self, year, kind):
        return ["T"]

    def vs_team(self, year, kind, team):
        Site.asked.append(kind)
        return [{"HitterAcnt": player(1), "PitcherAcnt": player(11), "PlateAppearances": 99}]

    def close(self):
        pass


@pytest.fixture
def site(monkeypatch):
    monkeypatch.setattr(fighting, "_Session", Site)
    monkeypatch.setattr(Site, "asked", [])
    return Site


def _daily(kind):
    """``cpbl-refresh-recent`` 的呼叫方式：一軍與二軍各一次。"""
    return fighting.scrape_matchups([CAREER], delay=0, batter_ids=[player(1)], day_targets={player(1): [(kind, "T")]})


def test_the_daily_refresh_skips_first_team_matchups_and_goes_on(table, site, caplog):
    assert (_daily("A"), _daily("D"), site.asked) == (1, 1, ["A", "D"])
    _correct()
    _do(f"UPDATE {store.TABLE} SET plate_appearances = 1")
    site.asked.clear()
    with caplog.at_level(logging.WARNING):
        assert (_daily("A"), _daily("D")) == (0, 1)      # 回 0 列、不丟例外，後面的步驟照跑
    assert site.asked == ["D"] and (_pa("A"), _pa("D")) == (1, 99)
    assert caplog.text.count("已做過投打對戰補正") == 1


def test_a_full_scan_only_asks_for_farm_games_after_the_correction(table, site):
    _correct()
    assert fighting.scrape_matchups([CAREER], ["A", "D"], delay=0, batter_ids=[player(1)]) == 1
    assert site.asked == ["D"] and _pa("A") == 1


def test_the_matchup_scraper_refuses_before_doing_anything(table, site, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["cpbl-scrape-fighting", "9999", "0"])
    monkeypatch.setattr(entry, "migrate", lambda: None)
    monkeypatch.setattr(fighting, "_current_batters", lambda: [player(1)])
    entry.main()
    assert site.asked == ["A", "C", "E"] and _pa("A") == 99
    _correct()
    _do(f"UPDATE {store.TABLE} SET plate_appearances = 1")
    site.asked.clear()
    monkeypatch.setattr(entry, "migrate", lambda: pytest.fail("拒絕之前不得動資料庫"))
    with pytest.raises(SystemExit) as stopped:
        entry.main()
    assert stopped.value.code == entry.EXIT_CORRECTED == 78 and "已做過投打對戰補正" in capsys.readouterr().err
    assert site.asked == [] and _pa("A") == 1


def _sync_payload(tmp_path, monkeypatch, dsn, **extra_env):
    """用真腳本的 ``sync_table`` 與真的欄位清單，產生送往正式庫的整段 SQL；本機庫的內容是 A、C、E、D 各一列舊值。"""
    script = shell.SCRIPT.read_text(encoding="utf-8")
    call = re.search(r"^  sync_table (batter_pitcher_matchups (?:.*\\\n)*.*)\n", script, re.M)
    assert call
    table_name, key, *columns = call.group(1).replace("\\\n", " ").replace('"', "").split()
    with psycopg.connect(dsn, autocommit=True) as c:
        c.execute(f"CREATE TABLE cpbl.local_copy AS SELECT * FROM {store.TABLE} WHERE false")
        for kind in "ACED":
            c.execute(f"INSERT INTO cpbl.local_copy ({fighting._COLS}, updated_at) VALUES ({', '.join(['%s'] * 38)}, now())", _record(kind))
        names = ", ".join(row[0] for row in c.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'cpbl' AND table_name = 'local_copy' ORDER BY ordinal_position"))
        with c.cursor().copy(f"COPY cpbl.local_copy ({names}) TO STDOUT") as copy:
            data = b"".join(copy).decode()
        exact = ", ".join([*key.split(","), *columns])      # 「與本機一致」那條路徑自己排欄位順序
        with c.cursor().copy(f"COPY (SELECT {exact} FROM cpbl.local_copy) TO STDOUT") as copy:
            (tmp_path / "exact.txt").write_bytes(b"".join(copy))
        c.execute("DROP TABLE cpbl.local_copy")
    dump = tmp_path / "dump.sql"
    dump.write_text(f"COPY {store.TABLE} ({names}) FROM stdin;\n{data}\\.\n", encoding="utf-8")
    monkeypatch.setattr(shell, "_DOCKER", f"""#!/bin/sh
case "$*" in
  *information_schema.columns*) printf '%s\\n' $STUB_COLUMNS ;;
  *pg_dump*) cat '{dump}' ;;
  *"SELECT count("*) echo 4 ;;
  *" -X"*) cat '{tmp_path / "exact.txt"}' ;;
esac
""")
    result, payload = shell._run(tmp_path, [*key.split(","), *columns], table_name, key, columns, extra_env=extra_env)
    assert result.returncode == 0 and payload, result.stderr
    return payload


def _run_on_production(dsn, payload):
    """照 ``psql --single-transaction`` 的方式在隔離庫（當成正式庫）執行，回傳警告。"""
    before, rest = payload.split(" FROM stdin;\n", 1)
    data, after = rest.split("\n\\.\n", 1)
    notices = []
    with psycopg.connect(dsn) as c:
        c.add_notice_handler(lambda notice: notices.append(notice.message_primary))
        create, copy_into = before.rsplit("\n", 1)
        c.execute(create)
        with c.cursor().copy(f"{copy_into} FROM STDIN") as copy:
            copy.write(data + "\n")
        c.execute(after)
    return notices


@pytest.mark.parametrize("state", ["沒有新表", "還沒補正", "已補正"])
def test_the_sync_script_decides_from_the_production_side(table, tmp_path, monkeypatch, state):
    payload = _sync_payload(tmp_path, monkeypatch, table)
    if state == "沒有新表":
        _do(f"DROP TABLE {', '.join(NEW_TABLES)}")
    if state == "已補正":
        _correct()
    notices = _run_on_production(table, payload)
    if state == "已補正":
        assert [_pa(kind) for kind in "ACED"] == [1, None, None, 99]
        assert notices == ["正式庫已做過投打對戰補正：略過本機 3 列一軍對戰，只同步二軍"]
        _do(f"DELETE FROM {store.BASE}")          # restore 會清空基底
        assert _run_on_production(table, payload) == []
    assert [_pa(kind) for kind in "ACED"] == [99] * 4


def _own_pairs():
    """正式庫自算才有、本機沒有的配對：一軍與二軍各一組。"""
    with db.conn() as c:
        for kind in "AD":
            matchup(c, store.TABLE, 2, 12, {"一安": 1}, year=CAREER, kind_code=kind)


def _all_rows(kinds):
    with db.conn() as c:
        return c.execute(f"SELECT to_jsonb(m) FROM {store.TABLE} m WHERE kind_code = ANY(%s) ORDER BY 1", (list(kinds),)).fetchall()


def test_a_leftover_exact_setting_cannot_bypass_the_guard(table, tmp_path, monkeypatch):
    """``SYNC_TABLE_EXACT`` 是 game_features 專用的；就算這個變數一路帶到函式裡，對戰表仍走有保護的那條。"""
    payload = _sync_payload(tmp_path, monkeypatch, table, SYNC_TABLE_EXACT="1")
    _correct()
    _own_pairs()
    first_team = _all_rows("ACE")
    notices = _run_on_production(table, payload)
    assert _all_rows("ACE") == first_team                               # 一軍一列都沒變，自算才有的配對也還在
    assert rows(CAREER, "D").keys() == {(1, 11), (2, 12)} and _pa("D") == 99     # 二軍照寫，正式庫獨有的不刪
    assert notices == ["正式庫已做過投打對戰補正：略過本機 3 列一軍對戰，只同步二軍"]


@pytest.fixture(scope="module")
def full_chain(tmp_path_factory):
    return chain._run_refresh(tmp_path_factory.mktemp("chain"))


def _sent(run):
    """整條同步送出的內容；每次執行都不同的批次編號與時間遮掉。"""
    result, calls = run
    assert result.returncode == 0, result.stderr[-2000:]
    return [re.sub(r"[0-9a-f]{8}-[0-9a-f-]{27}|\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d\S*", "…", call["stdin"]) for call in calls]


@pytest.mark.parametrize("name", ["SYNC_TABLE_EXACT", "SYNC_SCOPE_KEYS_SQL"])
def test_settings_from_outside_change_nothing_in_the_full_chain(full_chain, tmp_path, name):
    """跑整支真腳本：外部帶進來的兩個內部變數，不改變任何一張表送出的內容。"""
    value = {"SYNC_TABLE_EXACT": "1", "SYNC_SCOPE_KEYS_SQL": "(year,kind_code,game_sno) IN ((2026,'A',1))"}[name]
    normal, leaked = _sent(full_chain), _sent(chain._run_refresh(tmp_path, **{name: value}))
    assert leaked == normal
    [matchups] = [sent for sent in leaked if "INSERT INTO cpbl.batter_pitcher_matchups " in sent]
    assert "DELETE FROM _stg WHERE kind_code IN ('A', 'C', 'E')" in matchups
    assert "DELETE FROM cpbl.batter_pitcher_matchups" not in matchups
    [features] = [sent for sent in leaked if "INSERT INTO cpbl.game_features " in sent]
    assert "DELETE FROM cpbl.game_features AS tgt WHERE NOT EXISTS" in features      # 原本的用法照舊


def test_the_guard_is_only_sent_for_the_matchup_table(tmp_path):
    result, payload = shell._run(tmp_path, ["id", "a"], "games", "id", ["a"])
    assert result.returncode == 0 and "matchup" not in (payload or "")


@pytest.mark.parametrize(("code", "expected"), [(0, (0, True)), (78, (0, True)), (1, (1, False)), (69, (69, False))])
def test_the_chain_goes_on_only_when_the_scraper_refuses(code, expected):
    """完整鏈的那一段：本機庫補正過（78）時略過投打對決、其餘照跑；其他失敗照舊中止。"""
    script = shell.SCRIPT.read_text(encoding="utf-8")
    found = re.search(r"^    fighting_rc=0\n.*?^    uv run --group scrape cpbl-scrape-detail 1\.2\n", script, re.S | re.M)
    assert found
    stub = f'uv() {{ case "$*" in *cpbl-scrape-fighting*) return {code} ;; *) echo detail ;; esac; }}\n'
    result = subprocess.run(["/bin/bash", "-c", "set -euo pipefail\n" + stub + found.group(0)], capture_output=True, text=True, check=False)
    assert (result.returncode, "detail" in result.stdout) == expected
