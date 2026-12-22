"""#469：收官判定已確定冠軍、冠軍表缺該年 ⇒ 自動補上（只新增不覆蓋）＋ coverage 上界動態化。

收官值一律取自 #391 的真實樣本（``tests/test_season_close.py`` 的 2026 C 真實列推導：味全 AAA011、決勝
2026/C/6、亞軍中信兄弟 ACN011），⛔ 不自造冠軍判定。本檔不連 DB（假 cursor）；真 PostgreSQL 上的 SQL
契約在 ``tests/test_championship_autofill_db.py``（CI 資料基底才跑）。
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from cpbl import head_managers as hm
from cpbl import season_close as sc
from cpbl.ingest import championships as ch
from tests import test_season_close as real391

NOW = datetime(2026, 11, 29, 3, 10, tzinfo=UTC)
REAL_MAJOR_2026 = real391.major(real391.major_games())
# 決勝場 2026/C/6 的真實主客（tests/fixtures/ci_base/games.csv：主 味全 AAA011、客 中信兄弟 ACN011）。
DECISIVE_ROW = ("AAA011", "ACN011")
CLINCH_DATE = date(2026, 10, 26)  # 同一列的 game_date


@pytest.fixture(autouse=True)
def _repo_terms(monkeypatch):
    """釘住 2026 名單：之後需求方更新 ``head_managers.json`` 不該讓這裡的 2026 案例變動。"""
    monkeypatch.setattr(hm, "load_terms", lambda: (hm.Term("AAA011", "葉君璋", date(2026, 1, 1)),))


def test_real_2026_sample_is_decided_for_wei_chuan():
    """前提自證：下面的補列測試都建立在「2026 一軍真實推導＝味全、決勝 2026/C/6」上。"""
    assert REAL_MAJOR_2026.status == "decided"
    assert REAL_MAJOR_2026.champion_team_code == "AAA011"
    assert REAL_MAJOR_2026.decided_by == (2026, "C", 6)
    assert REAL_MAJOR_2026.season == 2026


# =========================================================================== 假 DB


class _Cur:
    """依 SQL 片段回應；記下每一句，讓測試看得到「寫了什麼／沒寫什麼」。"""

    def __init__(self, *, champion_row=None, manager_present=False, decisive=DECISIVE_ROW,
                 clinch_date=CLINCH_DATE, played=DECISIVE_ROW):
        self.champion_row, self.manager_present = champion_row, manager_present
        self.decisive, self.clinch_date = decisive, clinch_date
        self.played = set(played)  # 同年一軍例行賽（kind_code='A'）有出賽的隊碼
        self.sql: list[tuple[str, object]] = []
        self.rowcount = 0
        self._one = None
        self._all: list = []

    def execute(self, sql, params=None):
        self.sql.append((sql, params))
        self.rowcount = 0
        if sql.lstrip().startswith("INSERT"):
            self.rowcount = 1
        elif "FROM cpbl.championships" in sql:
            self._one, self._all = self.champion_row, []  # 成員重建的冠軍清單：空（只驗順序）
        elif "FROM cpbl.championship_managers" in sql:
            self._one = (1,) if self.manager_present else None
        elif "kind_code = 'A'" in sql and "FROM cpbl.games" in sql:
            assert isinstance(params, dict)
            self._all = [(c,) for c in params["codes"] if c in self.played]
        elif "SELECT game_date FROM cpbl.games" in sql:
            self._one = (self.clinch_date,) if self.clinch_date else None
        elif "FROM cpbl.games" in sql:
            self._one = self.decisive
        elif "FROM cpbl.coaches" in sql:
            raise AssertionError("⛔ 奪冠總教練不得再讀 cpbl.coaches（可能過期的快照，#476）")

    def fetchone(self):
        return self._one

    def fetchall(self):
        return self._all

    def inserts(self, table: str) -> list:
        return [p for s, p in self.sql if s.lstrip().startswith("INSERT") and f"cpbl.{table} " in s]


# =========================================================================== ensure 四情境


def test_decided_and_missing_year_inserts_champion_and_manager():
    cur = _Cur()

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "inserted" and out["year"] == 2026
    assert out["manager"] == "inserted"
    [champ] = cur.inserts("championships")
    assert champ == {
        "year": 2026, "champion": "AAA011", "runner_up": "ACN011", "franchise": "AAA011",
        "source_url": "https://www.cpbl.com.tw/box?year=2026&KindCode=C&gameSno=6", "verified_at": NOW,
    }
    [mgr] = cur.inserts("championship_managers")
    assert mgr["year"] == 2026 and mgr["manager_name"] == "葉君璋" and mgr["franchise"] == "AAA011"
    assert mgr["source_url"] == ch.HEAD_MANAGERS_URL and mgr["note"] == ch.HEAD_MANAGERS_NOTE
    assert ch.HEAD_MANAGERS_NOTE != ch.MANAGER_NOTE  # #469 回復程序靠舊 note 辨識 2026 那列
    assert mgr["verified_at"] == NOW
    # 只新增、不覆蓋：寫入一律 ON CONFLICT DO NOTHING，⛔ 不得有 UPDATE／DELETE。
    writes = [s for s, _ in cur.sql if not s.lstrip().startswith("SELECT")]
    assert writes and all("ON CONFLICT (year) DO NOTHING" in s for s in writes)


def test_decided_and_year_present_does_not_write():
    cur = _Cur(champion_row=("AAA011", "AAA011"), manager_present=True)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "present" and out["manager"] == "present"
    assert cur.inserts("championships") == [] and cur.inserts("championship_managers") == []


@pytest.mark.parametrize("status", ["undecided", "unknown", "no_data", "undecided_tie"])
def test_not_decided_never_writes(status):
    closure = replace(REAL_MAJOR_2026, closed=False, status=status, champion_team_code=None, decided_by=None)
    cur = _Cur()

    out = ch.ensure_season_champion(cur, closure, now=NOW, env={})

    assert out["action"] == "not_decided"
    assert cur.sql == []


@pytest.mark.parametrize("status", ["undecided", "unknown"])
def test_status_alone_gates_the_write(status):
    """只改 status（冠軍與決勝場照留）也不得寫：status 守衛要能單獨擋下。"""
    cur = _Cur()

    out = ch.ensure_season_champion(cur, replace(REAL_MAJOR_2026, status=status), now=NOW, env={})

    assert out["action"] == "not_decided"
    assert cur.sql == []


def test_league_alone_gates_the_write():
    """只把軍別換成二軍（其餘照留一軍真實值）也不得寫：league 守衛要能單獨擋下。"""
    cur = _Cur()

    out = ch.ensure_season_champion(cur, replace(REAL_MAJOR_2026, league=sc.FARM), now=NOW, env={})

    assert out["action"] == "not_decided"
    assert cur.sql == []


def test_kill_switch_writes_nothing_and_reads_nothing():
    cur = _Cur()

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={ch.AUTOFILL_ENV: "off"})

    assert out["action"] == "disabled"
    assert cur.sql == []


def test_override_open_or_reopened_still_counts_as_decided():
    """看 status 不看 closed：#392 切回／CPBL_SEASON_CLOSE=open 只讓爬蟲恢復，冠軍事實不變。"""
    for override in (sc.OVERRIDE_OPEN, sc.OVERRIDE_REOPENED):
        cur = _Cur()
        out = ch.ensure_season_champion(cur, replace(REAL_MAJOR_2026, closed=False, override=override),
                                        now=NOW, env={})
        assert out["action"] == "inserted"


def test_farm_closure_is_never_written_as_major_champion():
    farm = sc.tally_farm_series(2026, real391.farm_2026_from_raw())
    assert farm.status == "decided"
    cur = _Cur()

    assert ch.ensure_season_champion(cur, farm, now=NOW, env={})["action"] == "not_decided"
    assert cur.sql == []


@pytest.mark.parametrize("champion", [" ", "AAA011 ", " AAA011", "aaa011", "AAA"])
def test_unusable_closure_champion_code_never_writes(champion):
    """審核第 2 輪 finding 5 的同根因窮舉：收官判定的冠軍隊碼同樣要是可用的隊碼才寫（決勝場與它逐字比對、
    冠軍列與總教練查詢都用它）。決勝場給同一個不可用值時也不得補列。"""
    cur = _Cur(decisive=(champion, "ACN011"))

    out = ch.ensure_season_champion(cur, replace(REAL_MAJOR_2026, champion_team_code=champion), now=NOW, env={})

    assert out["action"] == "not_decided"
    assert cur.sql == []


@pytest.mark.parametrize(("code", "usable"), [
    ("AAA011", True), ("ACN011", True), ("AKP011", True),
    (None, False), ("", False), (" ", False), ("\t", False), (" AAA011", False), ("AAA011 ", False),
    ("aaa011", False), ("AAA01", False), ("AAA0111", False), ("AA0011", False), (11, False),
])
def test_usable_team_code_is_the_operating_code_shape(code, usable):
    assert ch.usable_team_code(code) is usable


@pytest.mark.parametrize("decisive", [
    None, ("AJL011", "ACN011"),
    # 審核第 1 輪 finding 4：games.home/away_team_code 可為 NULL（002_games.sql），冠軍在場但另一隊缺值
    # ⇒ 亞軍判不出，⛔ 不得寫成 runner_up NULL 的 verified 列。
    ("AAA011", None), (None, "AAA011"), ("AAA011", ""), ("", "AAA011"),
    # 審核第 2 輪 finding 5：只擋 NULL／空字串不夠；另一方必須是「可用的隊碼」（營運碼形狀 AAA011）。
    # 只含空白、前後帶空白、小寫、型別不是字串，都判不出亞軍 ⇒ ⛔ 不寫。
    ("AAA011", " "), (" ", "AAA011"), ("AAA011", "\t"), ("AAA011", " ACN011"), ("AAA011", "ACN011 "),
    ("AAA011", "acn011"), ("AAA011", "ACN"), ("AAA011", 11), ("AAA011 ", "ACN011"),
])
def test_decisive_game_missing_or_inconsistent_writes_nothing(decisive):
    cur = _Cur(decisive=decisive)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "no_decisive_game"
    assert cur.inserts("championships") == [] and cur.inserts("championship_managers") == []


# 規劃修訂 r3 §7 甲（需求方裁定 Q2 甲）：可用隊碼＝營運碼形狀，**且**同年一軍例行賽（``kind_code='A'``）以主或客
# 出現過。審核第 3 輪 finding 4 的構造值 ``ZZZ999``（形狀對、當年沒有一軍例行賽）不得寫成 verified 亞軍。
@pytest.mark.parametrize(("decisive", "played"), [
    (("AAA011", "ZZZ999"), DECISIVE_ROW),            # 亞軍：形狀對、當年沒出賽
    (("ZZZ999", "AAA011"), DECISIVE_ROW),            # 主客對調
    (("AAA011", "ACC011"), DECISIVE_ROW),            # 歷史碼（兄弟象），但當年沒有一軍例行賽
    (DECISIVE_ROW, ("ACN011",)),                     # 收官冠軍本身當年沒有一軍例行賽
    (DECISIVE_ROW, ()),                              # 兩隊都沒有
])
def test_team_without_regular_season_games_that_year_is_not_usable(decisive, played):
    cur = _Cur(decisive=decisive, played=played)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "no_decisive_game"
    assert cur.inserts("championships") == [] and cur.inserts("championship_managers") == []


def test_regular_season_check_covers_both_decisive_teams_of_that_year():
    """查詢對象＝決勝場兩隊（收官冠軍必在其中）、年份＝該季、只看一軍例行賽；在同一個 cursor（同一交易）。"""
    cur = _Cur()

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "inserted"
    [(sql, params)] = [(s, p) for s, p in cur.sql if "kind_code = 'A'" in s and "FROM cpbl.games" in s]
    assert sorted(params["codes"]) == ["AAA011", "ACN011"] and params["year"] == 2026
    write_at = next(i for i, (s, _) in enumerate(cur.sql) if s.lstrip().startswith("INSERT"))
    assert cur.sql.index((sql, params)) < write_at


def test_historical_code_that_played_that_year_is_usable():
    """歷史碼只要當年有一軍例行賽就可用（不靠固定清單；``team_dim`` 只有現役 6 碼）。"""
    cur = _Cur(decisive=("AAA011", "ACC011"), played=("AAA011", "ACC011"))

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "inserted" and out["runner_up_team_code"] == "ACC011"


def _terms(monkeypatch, *terms):
    monkeypatch.setattr(hm, "load_terms", lambda: tuple(hm.Term(*t) for t in terms))


@pytest.mark.parametrize(("change", "expected"), [
    (date(2026, 10, 26), "新帥"),   # 封王當天就任＝當天在任者
    (date(2026, 10, 27), "葉君璋"),  # 封王隔天才換：仍是帶隊封王的人
    (date(2026, 7, 1), "新帥"),     # 季中換帥年
])
def test_manager_is_whoever_was_in_charge_on_the_clinching_day(monkeypatch, change, expected):
    _terms(monkeypatch, ("AAA011", "葉君璋", date(2026, 1, 1)), ("AAA011", "新帥", change))
    cur = _Cur()

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["manager"] == "inserted"
    assert [m["manager_name"] for m in cur.inserts("championship_managers")] == [expected]


@pytest.mark.parametrize("case", ["team_not_listed", "clinch_date_missing"])
def test_manager_not_found_writes_champion_only(monkeypatch, case):
    if case == "team_not_listed":
        _terms(monkeypatch, ("ACN011", "平野惠一", date(2026, 1, 1)))
    cur = _Cur(clinch_date=None if case == "clinch_date_missing" else CLINCH_DATE)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "inserted" and out["manager"] == "missing"
    assert len(cur.inserts("championships")) == 1
    assert cur.inserts("championship_managers") == []


def _broken_terms():
    raise hm.HeadManagersError("broken")


def test_autofill_reports_error_when_the_list_is_unreadable(monkeypatch):
    """名單讀不到 ⇒ 報錯、整筆不提交，隔天重試；⛔ 不退回讀 ``cpbl.coaches``。"""
    _fake_conn(monkeypatch, _Cur())
    monkeypatch.setattr(hm, "load_terms", _broken_terms)

    code, out = ch.run_champion_autofill(now=NOW, env={}, read_closure=lambda: REAL_MAJOR_2026)

    assert code == 1
    assert (out["action"], out["stage"], out["error"]) == ("error", "autofill", "HeadManagersError")


def test_build_still_rebuilds_members_when_the_list_is_unreadable(monkeypatch):
    cur = _Cur()
    _fake_conn(monkeypatch, cur)
    monkeypatch.setattr(hm, "load_terms", _broken_terms)

    out = ch.build_championships(now=NOW, env={}, read_closure=lambda: REAL_MAJOR_2026)

    assert out["autofill"]["action"] == "error" and out["autofill"]["error"] == "HeadManagersError"
    assert any("TRUNCATE cpbl.championship_members" in s for s, _ in cur.sql)
    assert cur.inserts("championships") == []


def test_autofill_rebuilds_members_when_only_the_manager_is_backfilled(monkeypatch):
    """冠軍列先寫、總教練隔天才補上：成員也要重建，否則球員頁少那一年。"""
    cur = _Cur(champion_row=("AAA011", "AAA011"), manager_present=False)
    _fake_conn(monkeypatch, cur)

    code, out = ch.run_champion_autofill(now=NOW, env={}, read_closure=lambda: REAL_MAJOR_2026)

    assert code == 0 and (out["action"], out["manager"]) == ("present", "inserted")
    assert out["members"] == "rebuilt"
    assert any("TRUNCATE cpbl.championship_members" in s for s, _ in cur.sql)


def test_autofill_does_not_rebuild_members_when_nothing_was_written(monkeypatch):
    cur = _Cur(champion_row=("AAA011", "AAA011"), manager_present=True)
    _fake_conn(monkeypatch, cur)

    code, out = ch.run_champion_autofill(now=NOW, env={}, read_closure=lambda: REAL_MAJOR_2026)

    assert code == 0 and (out["action"], out["manager"]) == ("present", "present")
    assert not any("TRUNCATE" in s for s, _ in cur.sql)


def test_summary_carries_the_written_verified_at_for_rollback():
    """審核第 1 輪 finding 3：回復只刪「本次寫入」的列（plan-r2 §7：``verified_at``＝本次執行時刻）。
    摘要（journal 的那行 JSON）必須帶本次寫入的 ``verified_at``，回復才有可照字面比對的值。"""
    cur = _Cur()

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["verified_at"] == NOW.isoformat()
    assert cur.inserts("championships")[0]["verified_at"] == NOW
    assert cur.inserts("championship_managers")[0]["verified_at"] == NOW


def test_summary_carries_verified_at_when_only_the_manager_is_written():
    cur = _Cur(champion_row=("AAA011", "AAA011"), manager_present=False)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert (out["action"], out["manager"], out["verified_at"]) == ("present", "inserted", NOW.isoformat())


@pytest.mark.parametrize("cur_kwargs", [{"champion_row": ("AAA011", "AAA011"), "manager_present": True},
                                        {"champion_row": ("ACN011", "ACN011")}, {"decisive": None}])
def test_summary_has_no_verified_at_when_nothing_was_written(cur_kwargs):
    out = ch.ensure_season_champion(_Cur(**cur_kwargs), REAL_MAJOR_2026, now=NOW, env={})

    assert "verified_at" not in out


def test_present_champion_with_missing_manager_backfills_manager_only():
    cur = _Cur(champion_row=("AAA011", "AAA011"), manager_present=False)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "present" and out["manager"] == "inserted"
    assert cur.inserts("championships") == []
    assert len(cur.inserts("championship_managers")) == 1


def test_present_row_for_another_team_is_left_alone():
    """既有列與收官判定不一致：⛔ 不覆蓋、也不在不一致的列上掛總教練。"""
    cur = _Cur(champion_row=("ACN011", "ACN011"), manager_present=False)

    out = ch.ensure_season_champion(cur, REAL_MAJOR_2026, now=NOW, env={})

    assert out["action"] == "present_conflict"
    assert cur.inserts("championships") == [] and cur.inserts("championship_managers") == []


# =========================================================================== coverage 動態上界


def test_through_year_follows_latest_decided_major_season():
    assert ch.coverage_through_year(REAL_MAJOR_2026) == 2026
    undecided = replace(REAL_MAJOR_2026, status="undecided", champion_team_code=None, decided_by=None)
    assert ch.coverage_through_year(undecided) == 2025
    # 2027 開打、尚未封王 ⇒ 上界 2026（缺 2026 仍看得見）。
    assert ch.coverage_through_year(replace(undecided, season=2027)) == 2026
    # 判不出球季 ⇒ 不低於既有 canonical 上界。
    assert ch.coverage_through_year(sc.LeagueClosure(sc.MAJOR, None, False, "no_data")) == 2025
    assert ch.coverage_through_year(None) == 2025


def test_coverage_fails_closed_when_decided_year_is_missing():
    years = list(range(1990, 2026))

    cov = ch.championship_coverage(years, as_of=None, through_year=ch.coverage_through_year(REAL_MAJOR_2026))

    assert cov["through_year"] == 2026
    assert cov["complete"] is False and cov["missing_years"] == [2026]
    assert ch.championship_coverage([*years, 2026], as_of=None, through_year=2026)["complete"] is True


def test_coverage_reports_years_without_manager():
    years = list(range(1990, 2027))

    cov = ch.championship_coverage(years, as_of=None, through_year=2026, manager_years=range(1990, 2026))

    assert cov["complete"] is True
    assert cov["managers_missing_years"] == [2026]


# =========================================================================== 入口：autofill／build


class _Conn:
    def __init__(self, cur):
        self.cur = cur

    def cursor(self):
        return self.cur


def _fake_conn(monkeypatch, cur):
    @contextmanager
    def fake():
        yield _Conn(cur)
    monkeypatch.setattr(ch, "conn", fake)


def test_autofill_reads_major_closure_and_writes(monkeypatch):
    cur = _Cur()
    _fake_conn(monkeypatch, cur)

    code, out = ch.run_champion_autofill(now=NOW, env={}, read_closure=lambda: REAL_MAJOR_2026)

    assert code == 0 and out["action"] == "inserted"
    assert len(cur.inserts("championships")) == 1


def test_autofill_kill_switch_does_not_read_closure(monkeypatch):
    _fake_conn(monkeypatch, _Cur())

    code, out = ch.run_champion_autofill(now=NOW, env={ch.AUTOFILL_ENV: "off"},
                                         read_closure=lambda: pytest.fail("read closure while disabled"))

    assert code == 0 and out["action"] == "disabled"


def test_build_runs_ensure_before_truncate(monkeypatch):
    cur = _Cur()
    _fake_conn(monkeypatch, cur)

    out = ch.build_championships(now=NOW, env={}, read_closure=lambda: REAL_MAJOR_2026)

    assert out["autofill"]["action"] == "inserted"
    stmts = [s for s, _ in cur.sql]
    first_insert = next(i for i, s in enumerate(stmts) if "INSERT INTO cpbl.championships " in s)
    truncate = next(i for i, s in enumerate(stmts) if "TRUNCATE cpbl.championship_members" in s)
    assert first_insert < truncate


def test_build_still_rebuilds_members_when_closure_read_fails(monkeypatch):
    """補列失敗不得連坐成員重建（每日鏈其餘步驟照跑）；失敗寫進回傳值、不吞成成功。"""
    cur = _Cur()
    _fake_conn(monkeypatch, cur)

    def boom():
        raise RuntimeError("closure down")

    out = ch.build_championships(now=NOW, env={}, read_closure=boom)

    assert out["autofill"]["action"] == "error" and out["autofill"]["error"] == "RuntimeError"
    assert any("TRUNCATE cpbl.championship_members" in s for s, _ in cur.sql)
    assert cur.inserts("championships") == []


def test_cli_exits_nonzero_when_autofill_errors(monkeypatch):
    from cpbl.ingest import run_build_championships as cli

    monkeypatch.setattr(cli, "migrate", lambda: [])
    monkeypatch.setattr(cli, "build_championships",
                        lambda: {"autofill": {"action": "error", "error": "RuntimeError"}})
    monkeypatch.setattr("sys.argv", ["cpbl-build-championships"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1

    monkeypatch.setattr(cli, "build_championships", lambda: {"autofill": {"action": "inserted"}})
    assert cli.main() is None


# =========================================================================== API coverage


def test_records_coverage_uses_dynamic_upper_bound(monkeypatch):
    from cpbl.api.routers import leaders

    monkeypatch.setattr(leaders, "_major_closure", lambda: REAL_MAJOR_2026)
    seasons = [{"year": y, "manager_name": "x"} for y in range(1990, 2026)]

    cov = leaders._championship_coverage(seasons, *leaders._safe_major_closure())

    assert cov["through_year"] == 2026
    assert cov["complete"] is False and cov["missing_years"] == [2026]


def test_records_endpoint_reads_closure_before_borrowing_its_connection(monkeypatch):
    """⛔ 不在持有端點連線時巢狀借第二條（池上限 8，併發會互卡）。"""
    from cpbl.api.routers import leaders

    order = []

    @contextmanager
    def fake_conn():
        order.append("conn")
        raise RuntimeError("stop after ordering check")
        yield  # pragma: no cover

    monkeypatch.setattr(leaders, "_major_closure", lambda: order.append("closure") or REAL_MAJOR_2026)
    monkeypatch.setattr(leaders, "conn", fake_conn)
    with pytest.raises(RuntimeError):
        leaders.championships.__wrapped__(limit=10)
    assert order == ["closure", "conn"]


def test_records_coverage_fails_closed_when_closure_unreadable(monkeypatch):
    from cpbl.api.routers import leaders

    def boom():
        raise RuntimeError("closure down")

    monkeypatch.setattr(leaders, "_major_closure", boom)
    seasons = [{"year": y, "manager_name": "x"} for y in range(1990, 2027)]

    cov = leaders._championship_coverage(seasons, *leaders._safe_major_closure())

    assert cov["complete"] is False
    assert cov["reason"] == "closure_unavailable"
