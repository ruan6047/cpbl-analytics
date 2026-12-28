"""年度總冠軍：補上新球季冠軍列（#469）＋離線重建 cpbl.championship_members。

冠軍隊由 cpbl.championships canonical dataset 決定；該表逐年保留 CPBL 官方來源，
包含未進行總冠軍賽的 1992／1994／1995。對每個冠軍 (year, team_code)：
  - 球員：該年一軍有成績者。pre-2018 用 season 表(team_id=隊碼前三碼)；
    2018+（含 season 表缺漏的 2025）改用 gamelog，以 visiting_home_type 判隊
    （'2'=主、'1'=客）。投打 season/gamelog 全 UNION 去重。
  - 總教練：2025 以前 managers 表（姓名→players.id，任期涵蓋冠軍年）；2026 起 championship_managers
    （姓名只對到一位球員才寫，#476）。

冪等：每次 TRUNCATE 後重建。總冠軍總教練僅限 managers 姓名能對到 players.id 者。

**新球季自動補列（#469）**：``ensure_season_champion`` 只讀 #391 收官判定（``season_close``，⛔ 不改判定），
一軍 ``status == "decided"`` 且 ``championships`` 缺該年 ⇒ 由官方賽果補一列（冠軍＝收官判定、亞軍＝決勝場另一隊、
來源＝官方封王戰 box，與 1990–2025 同型態），直接 ``verified``（需求方裁定 R1）。奪冠總教練＝站方名單
（``head_managers.json``，#476）中**封王那場比賽日期**的在任者；查無 ⇒ 標缺、隔天重試，名單讀不到 ⇒ 報錯、
整筆不寫。⛔ 不退回讀 ``cpbl.coaches``（可能過期的快照）。寫入一律
``ON CONFLICT (year) DO NOTHING``：⛔ 不覆蓋、不刪任何既有列。看 ``status`` 不看 ``closed``：#392 切回與
``CPBL_SEASON_CLOSE=open`` 只恢復爬蟲，冠軍事實不變。殺開關 ``CPBL_CHAMPION_AUTOFILL=off``＝不讀不寫。
寫入者：``run_champion_autofill``（``cpbl-champion-autofill``，正式站 VPS timer 在 ``prod_cpbl_api`` 內每日執行，
⛔ 不 migrate）、``build_championships``（``cpbl-refresh-recent`` 與 ``cpbl-build-championships``；後者會 migrate，
⛔ 不得用在正式庫）。
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime
from typing import TypeGuard

from cpbl import head_managers
from cpbl.db import conn
from cpbl.franchises import franchise_of

log = logging.getLogger("cpbl.champ")

CANONICAL_FROM_YEAR = 1990
#: migration 052 播種的最後一年；動態上界（``coverage_through_year``）的下限。
CANONICAL_THROUGH_YEAR = 2025

AUTOFILL_ENV = "CPBL_CHAMPION_AUTOFILL"
AUTOFILL_OFF = "off"
BOX_URL = "https://www.cpbl.com.tw/box?year={year}&KindCode={kind}&gameSno={sno}"
TEAM_PAGE_URL = "https://www.cpbl.com.tw/team/index?teamNo={code}"
#: #469 首次執行寫入 2026 那列時用的來源與備註。程式不再寫這兩個值，但 ⛔ 不得刪改：Runbook 的 #469 回復程序
#: 與 ``tests/test_champion_autofill_runbook_sql.py`` 靠它辨識那一列。
MANAGER_NOTE = "自動補上（#469）：官網球隊頁現任一軍總教練（cpbl.coaches 快照）"
HEAD_MANAGERS_URL = ("https://github.com/ruan6047/cpbl-analytics/blob/main/"
                     "src/cpbl/resources/head_managers.json")
HEAD_MANAGERS_NOTE = "自動補上（#476）：站方總教練名單（head_managers.json）中封王日的在任者"
#: 可用隊碼的第一條件＝CPBL 官網營運碼形狀（三個大寫英文字母＋三位數字，如 ``AAA011``；``team_dim`` 主鍵同型）；
#: 第二條件＝同年一軍例行賽有出賽（``_played_regular_season``，要查 DB）。
_TEAM_CODE_RE = re.compile(r"[A-Z]{3}[0-9]{3}")


def usable_team_code(value: object) -> TypeGuard[str]:
    """隊碼是否可用：字串且整串符合營運碼形狀。

    ``games.home/away_team_code`` 是 ``TEXT``、可為 NULL，賽程匯入照抄來源（審核第 1 輪 finding 4、第 2 輪
    finding 5）：NULL、空字串、只含空白、前後帶空白、小寫都「不是可用的隊碼」。⛔ 不 strip／不轉大寫後
    再用——判不出就不寫（fail-closed），由 ``/records`` 的 coverage 揭露缺年。"""
    return isinstance(value, str) and _TEAM_CODE_RE.fullmatch(value) is not None


def coverage_through_year(closure) -> int:
    """coverage 上界＝最新 decided 的一軍球季；該季未 decided ⇒ 前一年。⛔ 不低於 052 的 2025。

    ``closure``＝``season_close.LeagueClosure``（一軍）；``None``／判不出球季 ⇒ 既有上界。"""
    season = getattr(closure, "season", None)
    if season is None:
        return CANONICAL_THROUGH_YEAR
    through = season if getattr(closure, "status", None) == "decided" else season - 1
    return max(CANONICAL_THROUGH_YEAR, through)


def championship_coverage(
    years: Iterable[int], *, as_of: datetime | None,
    through_year: int = CANONICAL_THROUGH_YEAR,
    manager_years: Iterable[int] | None = None,
) -> dict[str, object]:
    """回傳 canonical 歷史範圍的完整性；範圍外年份不影響判定。

    ``manager_years``（選填）＝有已驗證奪冠總教練的年份；給了就多回 ``managers_missing_years``
    （範圍內有冠軍列卻缺總教練的年份；只揭露、不影響 ``complete``）。"""
    expected = set(range(CANONICAL_FROM_YEAR, through_year + 1))
    years = set(years)
    present = expected.intersection(years)
    missing = sorted(expected - present)
    out: dict[str, object] = {
        "from_year": CANONICAL_FROM_YEAR,
        "through_year": through_year,
        "complete": not missing,
        "missing_years": missing,
        "as_of": as_of,
    }
    if manager_years is not None:
        out["managers_missing_years"] = sorted(present - set(manager_years))
    return out


def autofill_disabled(env: Mapping[str, str] | None = None) -> bool:
    return (os.environ if env is None else env).get(AUTOFILL_ENV, "").strip().lower() == AUTOFILL_OFF


def read_major_closure():
    """一軍收官判定（#391 唯一判定來源；唯讀交易）。"""
    from cpbl import season_close

    return season_close.league_closure(leagues=(season_close.MAJOR,))[season_close.MAJOR]


_EXISTING_SQL = "SELECT champion_team_code, franchise_code FROM cpbl.championships WHERE year = %s"
_DECISIVE_SQL = ("SELECT home_team_code, away_team_code FROM cpbl.games "
                 "WHERE year = %s AND kind_code = %s AND game_sno = %s")
# 可用隊碼的第二條件（規劃修訂 r3 §7 甲／需求方裁定 Q2 甲）：同年一軍例行賽以主或客出現過。
_REGULAR_SEASON_TEAMS_SQL = """
SELECT t.code FROM unnest(%(codes)s::text[]) AS t(code)
WHERE EXISTS (SELECT 1 FROM cpbl.games g
              WHERE g.year = %(year)s AND g.kind_code = 'A'
                AND (g.home_team_code = t.code OR g.away_team_code = t.code))
"""
_INSERT_CHAMP_SQL = """
INSERT INTO cpbl.championships (
    year, champion_team_code, runner_up_team_code, franchise_code,
    source_url, verification_status, verified_at
) VALUES (%(year)s, %(champion)s, %(runner_up)s, %(franchise)s, %(source_url)s, 'verified', %(verified_at)s)
ON CONFLICT (year) DO NOTHING
"""
_MANAGER_PRESENT_SQL = "SELECT 1 FROM cpbl.championship_managers WHERE year = %s"
_CLINCH_DATE_SQL = "SELECT game_date FROM cpbl.games WHERE year = %s AND kind_code = %s AND game_sno = %s"
_INSERT_MANAGER_SQL = """
INSERT INTO cpbl.championship_managers (
    year, manager_name, franchise_code, source_url, verification_status, verified_at, note
) VALUES (%(year)s, %(manager_name)s, %(franchise)s, %(source_url)s, 'verified', %(verified_at)s, %(note)s)
ON CONFLICT (year) DO NOTHING
"""


def _played_regular_season(cur, year: int, codes: Iterable[str]) -> bool:
    """``codes`` 每一個都在 ``year`` 的一軍例行賽（``games.kind_code='A'``）以主或客出現過（呼叫端交易內）。

    與形狀（``usable_team_code``）合起來＝「可用隊碼」：形狀對但不存在、或當年沒參賽的碼（如 ``ZZZ999``、
    已解散球團的歷史碼）不寫（fail-closed，``/records`` coverage 揭露缺年）。資料導出、不靠固定清單：
    新加盟球團打了例行賽就可用。不防：決勝場本身登錄成另一支當年有參賽的錯誤球隊（與 #391 信任同一份
    ``games``；規劃修訂 r3 §7）。"""
    wanted = set(codes)
    cur.execute(_REGULAR_SEASON_TEAMS_SQL, {"codes": sorted(wanted), "year": year})
    return {row[0] for row in cur.fetchall()} == wanted


def _ensure_manager(cur, year: int, franchise: str, decided_by: tuple, now: datetime) -> str:
    """缺該年奪冠總教練 ⇒ 寫入封王日的在任者。名單讀不到 ⇒ 拋 ``HeadManagersError``（呼叫端整筆回滾）。"""
    cur.execute(_MANAGER_PRESENT_SQL, (year,))
    if cur.fetchone():
        return "present"
    terms = head_managers.load_terms()
    cur.execute(_CLINCH_DATE_SQL, decided_by)
    row = cur.fetchone()
    name = head_managers.manager_on(terms, franchise, row[0]) if row and row[0] else None
    if name is None:
        log.warning("%s 年奪冠總教練查無在任者（球團 %s、決勝場 %s）：不寫", year, franchise, decided_by)
        return "missing"
    cur.execute(_INSERT_MANAGER_SQL, {
        "year": year, "manager_name": name, "franchise": franchise,
        "source_url": HEAD_MANAGERS_URL, "verified_at": now, "note": HEAD_MANAGERS_NOTE,
    })
    return "inserted" if cur.rowcount else "present"


def ensure_season_champion(cur, closure, *, now: datetime | None = None,
                           env: Mapping[str, str] | None = None) -> dict:
    """收官判定 decided 且冠軍表缺該年 ⇒ 補一列（只新增）。回傳動作摘要；⛔ 不 commit（交呼叫端交易）。

    ``action``：``disabled``／``not_decided``／``no_decisive_game``／``present``／``present_conflict``／``inserted``；
    ``manager``：``inserted``／``present``／``missing``／``None``（未處理）。"""
    if autofill_disabled(env):
        return {"action": "disabled", "year": None, "manager": None}
    from cpbl.season_close import MAJOR

    season = getattr(closure, "season", None)
    decided_by = getattr(closure, "decided_by", None)
    raw_champion = getattr(closure, "champion_team_code", None)
    champion = raw_champion if usable_team_code(raw_champion) else None  # 不可用的隊碼＝判不出冠軍
    if (getattr(closure, "league", None) != MAJOR or getattr(closure, "status", None) != "decided"
            or season is None or not champion or not decided_by
            or decided_by[0] != season or decided_by[1] != "C"):
        return {"action": "not_decided", "year": season, "manager": None,
                "status": getattr(closure, "status", None)}
    now = now or datetime.now(UTC)
    year = int(season)
    cur.execute(_EXISTING_SQL, (year,))
    existing = cur.fetchone()
    if existing:
        if existing[0] != champion:
            log.warning("championships %s 既有冠軍 %s ≠ 收官判定 %s：不覆蓋", year, existing[0], champion)
            return {"action": "present_conflict", "year": year, "manager": None}
        manager = _ensure_manager(cur, year, existing[1], decided_by, now)
        out = {"action": "present", "year": year, "manager": manager}
        if manager == "inserted":
            out["verified_at"] = now.isoformat()
        return out
    cur.execute(_DECISIVE_SQL, decided_by)
    row = cur.fetchone()
    # 兩隊都要是可用的隊碼：形狀（``usable_team_code``；NULL／空字串／空白都判不出亞軍，審核第 1 輪 finding 4、
    # 第 2 輪 finding 5）＋同年一軍例行賽有出賽（``_played_regular_season``；審核第 3 輪 finding 4）。收官冠軍
    # 必須是其中一隊，所以冠軍也經同一判定。亞軍、冠軍比對與寫入都只用這兩個已確認可用的值。
    if not row or len(row) != 2 or not all(usable_team_code(code) for code in row) \
            or champion not in row or row[0] == row[1]:
        log.warning("決勝場 %s 找不到或與冠軍 %s 不符（%s）：不補列", decided_by, champion, row)
        return {"action": "no_decisive_game", "year": year, "manager": None}
    if not _played_regular_season(cur, year, row):
        log.warning("決勝場 %s 的隊碼 %s 不是 %s 年一軍例行賽的參賽隊：不補列", decided_by, row, year)
        return {"action": "no_decisive_game", "year": year, "manager": None}
    runner_up = row[1] if row[0] == champion else row[0]
    franchise = franchise_of(champion)
    cur.execute(_INSERT_CHAMP_SQL, {
        "year": year, "champion": champion, "runner_up": runner_up, "franchise": franchise,
        "source_url": BOX_URL.format(year=year, kind=decided_by[1], sno=decided_by[2]), "verified_at": now,
    })
    if not cur.rowcount:  # 並行寫入者先補了：視同已存在，⛔ 不覆蓋
        return {"action": "present", "year": year, "manager": None}
    manager = _ensure_manager(cur, year, franchise, decided_by, now)
    log.info("championships 補上 %s：冠軍 %s、亞軍 %s、總教練 %s", year, champion, runner_up, manager)
    # ``verified_at``＝本次寫入兩列的時刻：WP3 回復以它（＋總教練 ``note``）辨識「本次寫入」，⛔ 不以年份當刪除條件。
    return {"action": "inserted", "year": year, "manager": manager,
            "champion_team_code": champion, "runner_up_team_code": runner_up,
            "verified_at": now.isoformat()}


def run_champion_autofill(*, now: datetime | None = None, env: Mapping[str, str] | None = None,
                          read_closure: Callable | None = None) -> tuple[int, dict]:
    """``cpbl-champion-autofill`` 的主體（VPS 每日 timer 在 ``prod_cpbl_api`` 內執行；#469 規劃修訂 r2）。

    補列 → 這次有寫入（補了冠軍列，或冠軍列已在、只補上總教練，#476）才重建 ``championship_members``，**兩者在同一筆交易**（plan-r2 §7
    「單交易」）：成員重建失敗 ⇒ 冠軍／總教練列一起回滾，隔日重試仍會 ``inserted``＋重建。⛔ 不要拆成兩筆
    提交——拆開後冠軍列已提交、成員失敗，重試只看到 ``present`` 而永不重建（審核第 1 輪 finding 1）。
    回傳 ``(退出碼, 摘要)``：任何例外 ⇒ 1，``action="error"``＋``stage``（``closure``／``autofill``／``members``），
    該次寫入全數未提交（⛔ 不吞成成功）。

    ⛔ 刻意不呼叫 ``migrate()``：正式庫沒有 ``cpbl.schema_migrations``，``migrate()`` 會把全部 migration
    重跑（含 052／054 的 DO UPDATE 與 037／038 主鍵重建）。需要 migrate 的 ``cpbl-build-championships``
    因此不得用在正式庫。"""
    if autofill_disabled(env):
        return 0, {"action": "disabled", "year": None, "manager": None}
    stage = "closure"
    try:
        closure = (read_closure or read_major_closure)()  # 讀判定在借寫入連線之前（唯讀、各自交易）
        stage = "autofill"
        with conn() as c:
            cur = c.cursor()
            result = ensure_season_champion(cur, closure, now=now, env=env)
            if "inserted" not in (result.get("action"), result.get("manager")):
                return 0, result
            stage = "members"
            built = _rebuild_members(cur, closure)
    except Exception as exc:  # noqa: BLE001 — 交給退出碼與 JSON 摘要；conn() 已回滾整筆交易
        log.exception("champion autofill failed at %s (rolled back)", stage)
        return 1, {"action": "error", "stage": stage, "error": type(exc).__name__, "manager": None}
    return 0, {**result, "members": "rebuilt", "player_rows": built["player_rows"],
               "manager_rows": built["manager_rows"]}


# 各年已驗證冠軍。team_code 形如 AAA011，前三碼對 season 表 team_id；
# franchise_code 對 managers 與未來球團累積排行。
_CHAMP_SQL = """
SELECT year, champion_team_code, franchise_code, verified_at
FROM cpbl.championships
WHERE verification_status = 'verified'
ORDER BY year
"""

# 冠軍隊該年一軍球員：season 表(team_id) + gamelog(vht 判隊)，投打全 UNION。
_PLAYERS_SQL = """
INSERT INTO cpbl.championship_members (player_id, year, team_code, role)
SELECT DISTINCT pid, %(year)s, %(code)s, 'player' FROM (
    SELECT player_id AS pid FROM cpbl.batting_seasons  WHERE year = %(year)s AND team_id = %(tid)s
    UNION SELECT player_id FROM cpbl.pitching_seasons   WHERE year = %(year)s AND team_id = %(tid)s
    UNION
    SELECT bg.hitter_acnt FROM cpbl.batting_gamelog bg
      JOIN cpbl.games g ON g.year = bg.year AND g.kind_code = bg.kind_code AND g.game_sno = bg.game_sno
     WHERE bg.year = %(year)s AND bg.kind_code = 'A'
       AND ((bg.visiting_home_type = '2' AND g.home_team_code = %(code)s)
         OR (bg.visiting_home_type = '1' AND g.away_team_code = %(code)s))
    UNION
    SELECT pg.pitcher_acnt FROM cpbl.pitching_gamelog pg
      JOIN cpbl.games g ON g.year = pg.year AND g.kind_code = pg.kind_code AND g.game_sno = pg.game_sno
     WHERE pg.year = %(year)s AND pg.kind_code = 'A'
       AND ((pg.visiting_home_type = '2' AND g.home_team_code = %(code)s)
         OR (pg.visiting_home_type = '1' AND g.away_team_code = %(code)s))
) s
WHERE pid IS NOT NULL
ON CONFLICT (player_id, year) DO NOTHING
"""

# 總教練（2025 以前）：managers 姓名對 players.id，任期涵蓋冠軍年（球員已先插入，衝突則保留 player）。
# 代理或中途換帥的人會多算，⛔ 不可當奪冠依據；頁面不讀 role='manager'（#499，見 api/rows.py）。
_MANAGER_SQL = """
INSERT INTO cpbl.championship_members (player_id, year, team_code, role)
SELECT DISTINCT p.id, %(year)s, %(code)s, 'manager'
FROM cpbl.managers m JOIN cpbl.players p ON p.name = m.name
WHERE m.team_code = %(fcode)s AND %(year)s BETWEEN m.from_year AND m.to_year
ON CONFLICT (player_id, year) DO NOTHING
"""

# 總教練（2026 起，#476）：managers 只到 2025，改取該年已驗證的奪冠總教練；同名多位球員 ⇒ 不歸戶。
_LISTED_MANAGER_SQL = """
INSERT INTO cpbl.championship_members (player_id, year, team_code, role)
SELECT min(p.id), %(year)s, %(code)s, 'manager'
FROM cpbl.championship_managers cm JOIN cpbl.players p ON p.name = cm.manager_name
WHERE cm.year = %(year)s AND cm.franchise_code = %(fcode)s AND cm.verification_status = 'verified'
HAVING count(*) = 1
ON CONFLICT (player_id, year) DO NOTHING
"""


def build_championships(*, now: datetime | None = None, env: Mapping[str, str] | None = None,
                        read_closure: Callable | None = None) -> dict:
    """先補新球季冠軍列（#469），再 TRUNCATE 重建成員。

    補列失敗（收官判定讀不到等）⛔ 不連坐成員重建與每日鏈其餘步驟：記進回傳的 ``autofill``
    （``action="error"``），CLI 據此非零退出。"""
    if autofill_disabled(env):
        closure, autofill = None, {"action": "disabled", "year": None, "manager": None}
    else:
        try:
            closure, autofill = (read_closure or read_major_closure)(), None
            head_managers.load_terms()  # 先驗名單：壞掉就在這裡轉成 autofill error，不讓它中斷下面的成員重建
        except Exception as exc:  # noqa: BLE001 — 判不出就不補，失敗如實回報
            log.exception("讀取收官判定或總教練名單失敗：本次不補冠軍列")
            closure, autofill = None, {"action": "error", "error": type(exc).__name__, "manager": None}
    with conn() as c:
        cur = c.cursor()
        if autofill is None:
            autofill = ensure_season_champion(cur, closure, now=now, env=env)
        out = {**_rebuild_members(cur, closure), "autofill": autofill}
    log.info("championship_members rebuilt: %s", out)
    return out


def _rebuild_members(cur, closure) -> dict:
    """在呼叫端交易內 TRUNCATE＋重建 ``championship_members``（⛔ 不 commit）。"""
    cur.execute(_CHAMP_SQL)
    champs = cur.fetchall()
    cur.execute("TRUNCATE cpbl.championship_members")
    n_player = n_mgr = 0
    for year, code, franchise_code, _verified_at in champs:
        args = {"year": year, "code": code, "fcode": franchise_code, "tid": code[:3]}
        cur.execute(_PLAYERS_SQL, args)
        n_player += cur.rowcount
        cur.execute(_MANAGER_SQL if year <= head_managers.WIKI_THROUGH_YEAR else _LISTED_MANAGER_SQL, args)
        n_mgr += cur.rowcount
    verified_at = max((row[3] for row in champs), default=None)
    coverage = championship_coverage([row[0] for row in champs], as_of=verified_at,
                                     through_year=coverage_through_year(closure))
    return {"champions": len(champs),
            "years": [row[0] for row in champs],
            "coverage": coverage,
            "player_rows": n_player, "manager_rows": n_mgr}
