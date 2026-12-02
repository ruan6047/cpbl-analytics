"""#471 二軍歷年總冠軍：資料檔載入、系列結果、成員推導、即時推導與歸戶（唯讀）。

資料怎麼來（#471 已核定規劃甲案；0 支 migration、0 次正式庫寫入、0 個新 writer）：

- **2005–2026（資料檔）**：repo 內版本化資料檔 ``resources/farm_championships.json``，隨一般部署送到。
  冠軍／對手／比數／封王場取自正式站 ``postseason-summary`` F 系列（#471 研究 R3 已存原始回應），
  由本模組 ``series`` 子命令產生；總教練、當年隊名與其來源是人工依研究 R2／R3 填寫；
  冠軍賽出賽成員由 ``members`` 子命令從補抓後的隔離暫存庫推導（WP3），未推導前一律 ``pending``。
- **資料檔以後的年份（即時推導，驗收 6）**：正式庫 ``cpbl.games`` 一有該年 F 系列，冠軍取
  :func:`cpbl.season_close.read_farm` 的二軍收官判定（唯讀引用，⛔ 不改 #391 規則）；成員讀該年
  F 的 ``batting_gamelog``∪``pitching_gamelog``；總教練一律「待確認」直到資料檔補上。
  正式庫目前沒有任何 F box 供料（#471 研究 R1），所以 2027 起成員在供料接上前會是待確認；
  供料不在本卡（需求方 2026-11-29 裁定轉 #478）。

刻意設計（⛔ 不得推出別的結論）：

- **與一軍完全隔離**：不讀也不寫 ``cpbl.championships``／``championship_members``／
  ``championship_managers``（一年一列的主鍵放不下二軍；2015、2021 一二軍同球團雙冠）。
  二軍冠軍 ⛔ 不併入一軍隊史冠軍次數，2020 ``AAA011``、2023 ``AKP011`` 也一樣。
- **系列勝負只看實際完賽場**：和局不計勝敗（2011 第 3 戰），勝方＝勝場較多者，封王場＝依日期
  最後一場完賽列（⛔ 不取最大 ``game_sno``：2024 封王場是 ``gameSno=2``）。歷史年份 ⛔ 不用
  ``season_close.tally_farm_series`` 回推（它固定先達 3 勝、遇和局回 ``undecided_tie``）。
- **成員不以部分場次湊**：任一場完賽場冠軍方沒有 box 列，該年成員整年 ``pending``（顯示待確認），
  ⛔ 不以整年二軍成績或其他推論代替（卡面限制「不用推測補值」）。
- **賽制一律未經官方核對**（需求方 2026-11-29 裁定衝突 2）：``format_official`` 恆為 false。
- **總教練只有 ``listed`` 才歸戶**；2007 依裁定顯示待確認、不歸給任何人。球員頁比照一軍，
  名字（正規化後）在 players 只對到一位球員時，總教練年份也計入該球員的二軍冠軍次數（裁定衝突 5）；
  教練頁以姓名定址，照列。教練頁 **只讀資料檔、不查正式庫**：即時推導年份的總教練恆為待確認，
  查庫也不會多出任何一筆（#471 審核第 1 輪 finding 1）。
- **二軍欄位故障不連坐既有頁**：球員 ``/career`` 與教練頁的二軍欄位經 :func:`player_field`／
  :func:`coach_field` 讀取；資料檔缺失或二軍查詢出錯 ⇒ 該欄回 ``None`` 並記 warning，一軍冠軍與
  其他生涯欄位照常回應。球員端以 savepoint 包住二軍查詢，出錯只回滾到 savepoint，同一連線後續
  查詢不會因中止的交易失敗。⛔ 不得把這兩個呼叫改回直接呼叫 :func:`for_player`／:func:`for_coach`。
  紀錄頁端點 ``/api/v1/records/farm-championships`` 刻意照常拋錯（前端以來源不可用提示呈現）。

CLI（只讀本機檔案或已標記的隔離暫存庫；⛔ 不連官網）::

    python -m cpbl.farm_championships series --ps-dir <R3 raw/prod 目錄> [--write]
    DATABASE_URL=<隔離暫存庫> python -m cpbl.farm_championships members --ps-dir <R3 raw/prod 目錄> [--write]
    python -m cpbl.farm_championships check

``members`` 經 :func:`cpbl.db.conn` 連 ``DATABASE_URL``（規劃 §7：``DATABASE_URL`` 只指向暫存庫），
並**只接受資料庫註解等於** :data:`SCRATCH_MARKER` 的庫——建暫存庫時要另跑
``COMMENT ON DATABASE <庫名> IS 'cpbl471-scratch'``。以庫內標記而非比對連線字串辨識身分：
同一個共享庫可以有無數種等價 DSN 寫法，字串比對擋不住（審核第 1 輪 finding 3）；共享本機庫與正式庫
都沒有這個標記，所以不論 ``DATABASE_URL`` 怎麼寫，指到它們一律在讀任何資料前拒絕。
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

RESOURCE = Path(__file__).resolve().parent / "resources" / "farm_championships.json"

FIRST_YEAR = 2005
KIND = "F"
FORMAT_NOTE = "賽制未經官方核對"
MEMBER_STATUSES = frozenset({"listed", "pending"})
MANAGER_STATUSES = frozenset({"listed", "pending"})
SOURCE_CHECK_STATUSES = frozenset({"pending", "opened", "unavailable"})
BOX_URL = "https://www.cpbl.com.tw/box?year={year}&KindCode=F&gameSno={sno}"
# members CLI 只接受資料庫註解等於此值的庫（見模組說明；⛔ 不得改成比對 DSN 字串）。
SCRATCH_MARKER = "cpbl471-scratch"

# 球員方：gamelog.visiting_home_type '2'＝主隊、'1'＝客隊（同一軍 ingest/championships.py 判隊）。
HOME, AWAY = "2", "1"


def box_url(year: int, sno: int) -> str:
    return BOX_URL.format(year=year, sno=sno)


@lru_cache(maxsize=1)
def _load_cached(path: str) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load() -> dict[str, Any]:
    return _load_cached(str(RESOURCE))


# =========================================================================== 系列結果（純函式）

@dataclass(frozen=True)
class FinalGame:
    """一列二軍總冠軍賽 F（``cpbl.games`` 或 postseason-summary 原文）。"""
    game_sno: int
    game_date: date | None
    away_team_code: str
    home_team_code: str
    away_score: int | None
    home_score: int | None
    completed: bool


@dataclass(frozen=True)
class SeriesResult:
    champion: str
    runner_up: str
    wins: int
    losses: int
    ties: int
    games: int
    final_game_sno: int
    final_game_date: date | None


def _done(games: Iterable[FinalGame]) -> list[FinalGame]:
    rows = [g for g in games if g.completed and g.home_score is not None and g.away_score is not None]
    return sorted(rows, key=lambda g: (g.game_date or date.max, g.game_sno))


def series_result(games: Iterable[FinalGame]) -> SeriesResult | None:
    """完賽場的系列結果；判不出來（無完賽列、非兩隊、勝場相同）回 None。"""
    done = _done(games)
    if not done:
        return None
    teams = {t for g in done for t in (g.away_team_code, g.home_team_code)}
    if len(teams) != 2:
        return None
    wins = dict.fromkeys(teams, 0)
    ties = 0
    for g in done:
        if g.home_score == g.away_score:
            ties += 1
            continue
        wins[g.home_team_code if g.home_score > g.away_score else g.away_team_code] += 1  # type: ignore[operator]
    a, b = sorted(teams)
    if wins[a] == wins[b]:
        return None
    champ, opp = (a, b) if wins[a] > wins[b] else (b, a)
    last = done[-1]
    return SeriesResult(champ, opp, wins[champ], wins[opp], ties, len(done), last.game_sno, last.game_date)


# =========================================================================== 成員（純函式）

def members_from_rows(champion: str, games: Iterable[FinalGame],
                      rows: Iterable[tuple[int, str, str | None]]) -> dict[str, Any]:
    """冠軍隊在該年 F 系列任一完賽場有 box 列的球員。

    ``rows``＝(game_sno, player_id, visiting_home_type)，打者與投手列合併傳入。任一完賽場冠軍方
    沒有列 ⇒ ``pending``（⛔ 不以部分場次湊成員）。"""
    done = _done(games)
    side = {g.game_sno: (HOME if g.home_team_code == champion else AWAY if g.away_team_code == champion else None)
            for g in done}
    if not done or any(v is None for v in side.values()):
        return {"status": "pending", "player_ids": []}
    seen: dict[int, set[str]] = {sno: set() for sno in side}
    for sno, pid, vht in rows:
        if sno in side and pid and vht == side[sno]:
            seen[sno].add(pid)
    if any(not s for s in seen.values()):
        return {"status": "pending", "player_ids": []}
    return {"status": "listed", "player_ids": sorted(set().union(*seen.values()))}


# =========================================================================== 資料檔驗證

_TOP_KEYS = ("schema_version", "generated_at", "generator", "note", "seasons")
_SEASON_KEYS = ("year", "champion_team_code", "champion_team_name", "runner_up_team_code",
                "runner_up_team_name", "wins", "losses", "ties", "games", "final_game_sno",
                "final_game_date", "source_url", "source_check", "format_official",
                "name_sources", "manager", "members")


def validate(data: Mapping[str, Any]) -> list[str]:
    """結構驗證；回傳錯誤訊息清單（空＝通過）。"""
    errs = [f"top-level missing {k}" for k in _TOP_KEYS if k not in data]
    years = [s.get("year") for s in data.get("seasons", [])]
    if years != sorted(set(years)):
        errs.append("seasons must be unique and ascending by year")
    for s in data.get("seasons", []):
        y = s.get("year")
        errs += [f"{y}: missing {k}" for k in _SEASON_KEYS if k not in s]
        if not isinstance(y, int) or y < FIRST_YEAR:
            errs.append(f"{y}: bad year")
            continue
        if s.get("champion_team_code") == s.get("runner_up_team_code"):
            errs.append(f"{y}: champion equals runner-up")
        if not (isinstance(s.get("wins"), int) and isinstance(s.get("losses"), int)
                and s["wins"] > s["losses"]):
            errs.append(f"{y}: wins must exceed losses")
        if s.get("source_url") != box_url(y, s.get("final_game_sno")):  # type: ignore[arg-type]
            errs.append(f"{y}: source_url must be the final-game box url")
        if s.get("format_official") is not False:
            errs.append(f"{y}: format_official must be false (裁定：賽制未經官方核對)")
        if (s.get("source_check") or {}).get("status") not in SOURCE_CHECK_STATUSES:
            errs.append(f"{y}: bad source_check")
        for n in s.get("name_sources") or []:
            if not str(n.get("url", "")).startswith("https://") or not n.get("team_code") or not n.get("name"):
                errs.append(f"{y}: bad name_source {n!r}")
        m = s.get("manager") or {}
        if m.get("status") not in MANAGER_STATUSES:
            errs.append(f"{y}: bad manager status")
        elif m["status"] == "listed" and (not m.get("name") or not m.get("source_urls")
                                          or not all(str(u).startswith("https://") for u in m["source_urls"])):
            errs.append(f"{y}: listed manager needs name and https sources")
        elif m["status"] == "pending" and m.get("name"):
            errs.append(f"{y}: pending manager must not carry a name")
        mem = s.get("members") or {}
        if mem.get("status") not in MEMBER_STATUSES:
            errs.append(f"{y}: bad members status")
        elif mem["status"] == "listed" and not mem.get("player_ids"):
            errs.append(f"{y}: listed members without player_ids")
        elif mem["status"] == "pending" and mem.get("player_ids"):
            errs.append(f"{y}: pending members must be empty")
    return errs


# =========================================================================== 即時推導＋讀取（唯讀）

_LIVE_YEARS_SQL = ("SELECT DISTINCT g.year FROM cpbl.games g "
                   "WHERE g.kind_code = 'F' AND g.year > %(after)s ORDER BY g.year")

# 同一軍 ingest/championships.py：以 visiting_home_type 對 games 主客隊判隊；打投合併。
_BOX_ROWS_SQL = """
SELECT game_sno, hitter_acnt, visiting_home_type FROM cpbl.batting_gamelog
 WHERE year = %(year)s AND kind_code = 'F'
UNION ALL
SELECT game_sno, pitcher_acnt, visiting_home_type FROM cpbl.pitching_gamelog
 WHERE year = %(year)s AND kind_code = 'F'
"""

_TEAM_NAMES_SQL = """
SELECT code, name FROM (
  SELECT home_team_code AS code, home_team_name AS name FROM cpbl.games
   WHERE year = %(year)s AND kind_code = 'F'
  UNION ALL
  SELECT away_team_code, away_team_name FROM cpbl.games
   WHERE year = %(year)s AND kind_code = 'F') t
WHERE code IS NOT NULL AND name IS NOT NULL
GROUP BY code, name
"""


def _live_season(cur, year: int, as_of: date) -> dict[str, Any] | None:
    from cpbl import season_close

    closure = season_close.read_farm(cur, year, as_of=as_of)
    if not closure.closed or closure.decided_by is None or not closure.champion_team_code:
        return None
    cur.execute(season_close.FARM_GAMES_SQL, {"year": year, "as_of": as_of})
    games = [FinalGame(int(sno), d, away, home, a, h, bool(done))
             for _y, sno, d, away, home, a, h, done, _final in cur.fetchall()]
    res = series_result(games)
    if res is None or res.champion != closure.champion_team_code:
        return None
    cur.execute(_BOX_ROWS_SQL, {"year": year})
    members = members_from_rows(res.champion, games, cur.fetchall())
    cur.execute(_TEAM_NAMES_SQL, {"year": year})
    names: dict[str, str] = {}
    for code, name in cur.fetchall():
        names.setdefault(code, name)
    sno = closure.decided_by[2]
    return {
        "year": year, "origin": "live",
        "champion_team_code": res.champion, "champion_team_name": names.get(res.champion),
        "runner_up_team_code": res.runner_up, "runner_up_team_name": names.get(res.runner_up),
        "wins": res.wins, "losses": res.losses, "ties": res.ties, "games": res.games,
        "final_game_sno": sno,
        "final_game_date": closure.decided_game_date.isoformat() if closure.decided_game_date else None,
        "source_url": box_url(year, sno),
        "source_check": {"status": "pending"},
        "format_official": False, "name_sources": [],
        "manager": {"name": None, "status": "pending", "source_urls": []},
        "members": members,
    }


def collect(cur, *, as_of: date | None = None) -> dict[str, Any]:
    """資料檔年份＋正式庫即時推導年份（新年份在後）。成員保留完整 player_ids（內部用）。"""
    as_of = as_of or _taipei_today()
    data = load()
    seasons = [{**s, "origin": "resource"} for s in data["seasons"]]
    last = max((s["year"] for s in seasons), default=FIRST_YEAR - 1)
    cur.execute(_LIVE_YEARS_SQL, {"after": last})
    undecided: list[int] = []
    for (y,) in cur.fetchall():
        live = _live_season(cur, int(y), as_of)
        if live is None:
            undecided.append(int(y))
        else:
            seasons.append(live)
    return {"through_year": last, "note": data.get("note"), "seasons": seasons,
            "undecided_years": undecided}


def public_payload(collected: Mapping[str, Any]) -> dict[str, Any]:
    """端點回應：新年份在前；成員只回狀態與人數（名單在球員頁）。"""
    out = []
    for s in sorted(collected["seasons"], key=lambda x: x["year"], reverse=True):
        mem = s["members"]
        row = {k: v for k, v in s.items() if k != "members"}
        row["members"] = {"status": mem["status"],
                          "count": len(mem.get("player_ids") or []) if mem["status"] == "listed" else None}
        row["manager"] = {"name": s["manager"].get("name"), "status": s["manager"]["status"],
                          "source_urls": list(s["manager"].get("source_urls") or [])}
        out.append(row)
    return {"through_year": collected["through_year"], "note": collected.get("note"),
            "format_note": FORMAT_NOTE, "undecided_years": list(collected.get("undecided_years") or []),
            "seasons": out}


# 以與 staff_championships.norm_name 相同的字元類正規化 players.name 後比對（參數化，不拼接）。
_OWNERS_SQL = ("SELECT id, regexp_replace(name, %s, '', 'g') FROM cpbl.players "
               "WHERE regexp_replace(name, %s, '', 'g') = ANY(%s)")


def _manager_name_owners(cur, names: set[str]) -> dict[str, set[str]]:
    """正規化姓名 → players 中正規化後同名的球員 id（與 #470 相同的正規化規則）。"""
    from cpbl.api.staff_championships import NAME_NOISE_CLASS

    if not names:
        return {}
    cur.execute(_OWNERS_SQL, (NAME_NOISE_CLASS, NAME_NOISE_CLASS, sorted(names)))
    out: dict[str, set[str]] = {}
    for pid, n in cur.fetchall():
        out.setdefault(n, set()).add(pid)
    return out


def for_player(cur, player_id: str, *, as_of: date | None = None) -> dict[str, Any] | None:
    """球員頁：冠軍賽出賽成員年份 ∪ 名字唯一對到本人的總教練年份（同年只算一次）。"""
    from cpbl.api.staff_championships import norm_name

    seasons = collect(cur, as_of=as_of)["seasons"]
    member_years = {s["year"] for s in seasons
                    if s["members"]["status"] == "listed" and player_id in (s["members"].get("player_ids") or [])}
    cur.execute("SELECT name FROM cpbl.players WHERE id = %s", (player_id,))
    row = cur.fetchone()
    key = norm_name(row[0]) if row else ""
    manager_years: set[int] = set()
    if key:
        mine = [s for s in seasons if s["manager"]["status"] == "listed"
                and norm_name(s["manager"].get("name")) == key]
        if mine and _manager_name_owners(cur, {key}).get(key) == {player_id}:
            manager_years = {s["year"] for s in mine}
    years = sorted(member_years | manager_years)
    if not years:
        return None
    return {"count": len(years), "years": years, "manager_years": sorted(manager_years)}


def for_coach(name: str) -> dict[str, Any] | None:
    """教練頁（以姓名定址）：以二軍冠軍隊總教練身分奪冠的年份。

    只讀資料檔：即時推導年份（:func:`_live_season`）的總教練恆為 ``pending``，不會被列出，
    所以不必也 ⛔ 不得為此查正式庫（審核第 1 輪 finding 1）。"""
    from cpbl.api.staff_championships import norm_name

    key = norm_name(name)
    if not key:
        return None
    items = [{"year": s["year"], "team_code": s["champion_team_code"], "team_name": s.get("champion_team_name"),
              "sources": list(s["manager"].get("source_urls") or [])}
             for s in load()["seasons"]
             if s["manager"]["status"] == "listed" and norm_name(s["manager"].get("name")) == key]
    if not items:
        return None
    items.sort(key=lambda i: i["year"], reverse=True)
    return {"count": len(items), "items": items}


def player_field(c, player_id: str) -> dict[str, Any] | None:
    """球員 ``/career`` 的二軍欄位：故障只讓本欄回 ``None``，不讓既有生涯回應失敗。

    ``c`` 是呼叫端 :func:`cpbl.db.conn` 借出的連線；``c.transaction()`` 在已開啟的交易內是
    savepoint，二軍查詢出錯只回滾到 savepoint，呼叫端其後的查詢照常（見模組說明）。"""
    try:
        with c.transaction():
            return for_player(c.cursor(), player_id)
    except Exception:  # noqa: BLE001 — 二軍欄位是附加資訊，⛔ 不得連坐既有球員頁
        log.warning("farm championships unavailable for player %s", player_id, exc_info=True)
        return None


def coach_field(name: str) -> dict[str, Any] | None:
    """教練頁的二軍欄位：資料檔讀取或結構故障只讓本欄回 ``None``（不查庫，見 :func:`for_coach`）。"""
    try:
        return for_coach(name)
    except Exception:  # noqa: BLE001 — 同 player_field
        log.warning("farm championships unavailable for coach %s", name, exc_info=True)
        return None


def _taipei_today() -> date:
    from cpbl.coverage import taipei_date

    return taipei_date(datetime.now(UTC))


# =========================================================================== CLI（產生／定版資料檔）

def _ps_games(payload: Mapping[str, Any]) -> list[FinalGame]:
    series = [s for s in payload.get("series", []) if s.get("kind_code") == KIND]
    if len(series) != 1:
        raise ValueError(f"{payload.get('season')}: expected exactly one F series, got {len(series)}")
    return [FinalGame(int(g["game_sno"]), date.fromisoformat(g["date"]), g["away_code"], g["home_code"],
                      int(g["away_score"]), int(g["home_score"]), True) for g in series[0]["games"]]


def _ps_names(payload: Mapping[str, Any]) -> dict[str, str]:
    s = next(x for x in payload["series"] if x.get("kind_code") == KIND)
    return {s["team1_code"]: s["team1_name"], s["team2_code"]: s["team2_name"]}


def _blank_source_check() -> dict[str, Any]:
    return {"status": "pending", "checked_at": None, "evidence": None}


def _blank_season(year: int) -> dict[str, Any]:
    return {"year": year, "source_check": _blank_source_check(),
            "format_official": False, "name_sources": [],
            "manager": {"name": None, "status": "pending", "source_urls": [], "note": None},
            "members": {"status": "pending", "player_ids": [], "names": {}}}


def cmd_series(data: dict[str, Any], ps_dir: Path) -> list[str]:
    """以 postseason-summary 原文重算各年系列欄位；人工欄位（總教練、當年隊名、成員）保留。"""
    by_year = {s["year"]: s for s in data["seasons"]}
    log: list[str] = []
    for p in sorted(ps_dir.glob("ps_*.json")):
        payload = json.loads(p.read_text(encoding="utf-8"))
        year = int(payload["season"])
        games = _ps_games(payload)
        res = series_result(games)
        if res is None:
            raise ValueError(f"{year}: series undecided in {p.name}")
        names = _ps_names(payload)
        s = by_year.setdefault(year, _blank_season(year))
        lanew = {n["team_code"]: n["name"] for n in s.get("name_sources") or []}
        new = {"champion_team_code": res.champion,
               "champion_team_name": lanew.get(res.champion, names[res.champion]),
               "runner_up_team_code": res.runner_up,
               "runner_up_team_name": lanew.get(res.runner_up, names[res.runner_up]),
               "wins": res.wins, "losses": res.losses, "ties": res.ties, "games": res.games,
               "final_game_sno": res.final_game_sno,
               "final_game_date": res.final_game_date.isoformat() if res.final_game_date else None,
               "source_url": box_url(year, res.final_game_sno)}
        changed = {k: (s.get(k), v) for k, v in new.items() if s.get(k) != v}
        if "source_url" in changed:
            # 封王場改了：舊 source_check 的證據屬於舊場次，⛔ 不得沿用到新連結（finding 6）
            s["source_check"] = _blank_source_check()
        s.update(new)
        log.append(f"{year} {res.champion} {res.wins}:{res.losses}" + (f" ties={res.ties}" if res.ties else "")
                   + f" final=sno{res.final_game_sno}" + (f" changed={sorted(changed)}" if changed else ""))
    data["seasons"] = [by_year[y] for y in sorted(by_year)]
    return log


_BOX_NAMES_SQL = """
SELECT game_sno, hitter_acnt, visiting_home_type, hitter_name FROM cpbl.batting_gamelog
 WHERE year = %(year)s AND kind_code = 'F'
UNION ALL
SELECT game_sno, pitcher_acnt, visiting_home_type, pitcher_name FROM cpbl.pitching_gamelog
 WHERE year = %(year)s AND kind_code = 'F'
"""


_FETCHED_SQL = """
SELECT year, game_sno, max(last_seen_at) FROM cpbl.game_source_revisions
 WHERE kind_code = 'F' AND source = 'scoreboard' AND outcome = 'available'
 GROUP BY year, game_sno
"""


# apply_members 與資料檔逐欄比對的系列欄位（冠軍、對手、比數、封王場）。
_SERIES_KEYS = ("champion_team_code", "runner_up_team_code", "wins", "losses", "ties", "games",
                "final_game_sno", "final_game_date")


def _series_fields(res: SeriesResult) -> tuple[Any, ...]:
    return (res.champion, res.runner_up, res.wins, res.losses, res.ties, res.games, res.final_game_sno,
            res.final_game_date.isoformat() if res.final_game_date else None)


def apply_members(data: dict[str, Any], games_by_year: Mapping[int, list[FinalGame]],
                  box_by_year: Mapping[int, list[tuple[int, str, str | None, str | None]]],
                  *, fetched: Mapping[tuple[int, int], str] | None = None) -> list[str]:
    """WP3 定版（純函式）：場次取自 postseason-summary 原文，box 列取自隔離暫存庫。

    任一年原文推出的冠軍、對手、比數（勝／敗／和／場數）或封王場與資料檔不一致 ⇒ ``ValueError``
    （規劃 §8：與 R3 表不一致即停回報；資料檔這些欄位由 ``series`` 從 R3 原文產生，並由
    ``test_resource_matches_r3_golden_table`` 釘住等於 R3 §2.1）。某年完賽場缺 box ⇒ 該年
    ``pending``，不停。``box_by_year`` 列＝(game_sno, player_id, vht, name)。

    ``fetched``＝{(year, game_sno): 抓取時刻}，取自暫存庫 ``game_source_revisions``（補抓當下官網
    ``/box/getlive`` 回應可解析的紀錄）。封王場**同時**有抓取紀錄與 box 列才標 ``opened``；
    本次無法確認時，舊的 ``opened`` 退回 ``pending``（證據只屬於產生它的那次推導，finding 6）；
    ``unavailable`` 是人工核對結果，維持原狀。⛔ 不因沒抓到就標 ``unavailable``——沒抓不等於官網沒有。"""
    log: list[str] = []
    for s in data["seasons"]:
        y = s["year"]
        games = games_by_year.get(y)
        res = series_result(games or [])
        got = _series_fields(res) if res is not None else None
        want = tuple(s.get(k) for k in _SERIES_KEYS)
        if res is None or got != want:
            raise ValueError(f"{y}: postseason-summary games disagree with resource "
                             f"({dict(zip(_SERIES_KEYS, got, strict=True)) if got else None} vs "
                             f"{dict(zip(_SERIES_KEYS, want, strict=True))})")
        rows = box_by_year.get(y, [])
        m = members_from_rows(res.champion, games or [], [(sno, pid, vht) for sno, pid, vht, _n in rows])
        ids = set(m["player_ids"])
        names = {pid: n for _sno, pid, _vht, n in rows if pid in ids and n}
        s["members"] = {**m, "names": dict(sorted(names.items()))}
        final = s["final_game_sno"]
        n_final = sum(1 for sno, *_ in rows if sno == final)
        at = (fetched or {}).get((y, final))
        if at and n_final:
            s["source_check"] = {"status": "opened", "checked_at": at,
                                 "evidence": f"官網 /box/getlive（year={y}、KindCode=F、GameSno={final}）"
                                             f"回應含 box 列 {n_final} 筆（打擊＋投球）"}
        elif s["source_check"].get("status") == "opened":
            s["source_check"] = _blank_source_check()
        log.append(f"{y} {s['champion_team_code']} members={m['status']} n={len(ids)} "
                   f"games={len(games or [])} box_rows={len(rows)} source={s['source_check']['status']}")
    return log


_MARKER_SQL = ("SELECT shobj_description(d.oid, 'pg_database') FROM pg_database d "
               "WHERE d.datname = current_database()")


def cmd_members(data: dict[str, Any], ps_dir: Path) -> list[str]:
    """WP3：經 :func:`cpbl.db.conn` 唯讀讀取 ``DATABASE_URL``，且該庫必須帶 :data:`SCRATCH_MARKER` 註解。

    標記檢查在讀任何 box 列之前；沒有標記（共享本機庫、正式庫）⇒ ``ValueError``。"""
    from zoneinfo import ZoneInfo

    from cpbl.db import conn

    games_by_year = {int(json.loads(p.read_text(encoding="utf-8"))["season"]):
                     _ps_games(json.loads(p.read_text(encoding="utf-8")))
                     for p in sorted(ps_dir.glob("ps_*.json"))}
    box_by_year: dict[int, list[tuple[int, str, str | None, str | None]]] = {}
    with conn() as c:
        cur = c.cursor()
        cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(_MARKER_SQL)
        row = cur.fetchone()
        if not row or row[0] != SCRATCH_MARKER:
            raise ValueError(f"DATABASE_URL 指向的庫沒有 {SCRATCH_MARKER!r} 註解：只接受 #471 隔離暫存庫"
                             "（⛔ 共享本機庫、正式庫）")
        for s in data["seasons"]:
            cur.execute(_BOX_NAMES_SQL, {"year": s["year"]})
            box_by_year[s["year"]] = [(int(sno), pid, vht, n) for sno, pid, vht, n in cur.fetchall()]
        cur.execute(_FETCHED_SQL)
        tpe = ZoneInfo("Asia/Taipei")
        fetched = {(int(y), int(sno)): at.astimezone(tpe).isoformat(timespec="seconds")
                   for y, sno, at in cur.fetchall()}
    return apply_members(data, games_by_year, box_by_year, fetched=fetched)


def main(argv: list[str] | None = None) -> int:
    from cpbl.ingest._cli import cli_parser

    parser = cli_parser("python -m cpbl.farm_championships", __doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p_series = sub.add_parser("series", help="由 postseason-summary 原文重算系列欄位")
    p_series.add_argument("--ps-dir", type=Path, required=True)
    p_series.add_argument("--write", action="store_true", help="寫回資料檔（預設只印差異）")
    p_mem = sub.add_parser("members", help="由 DATABASE_URL 指向且已標記的隔離暫存庫推導成員（WP3）")
    p_mem.add_argument("--ps-dir", type=Path, required=True, help="postseason-summary 原文目錄（場次與主客隊）")
    p_mem.add_argument("--write", action="store_true")
    sub.add_parser("check", help="驗證資料檔結構")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    data = json.loads(RESOURCE.read_text(encoding="utf-8"))
    if args.command == "check":
        errs = validate(data)
        print("\n".join(errs) or "ok")
        return 1 if errs else 0
    log = cmd_series(data, args.ps_dir) if args.command == "series" else cmd_members(data, args.ps_dir)
    print("\n".join(log))
    errs = validate(data)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 1
    if args.write:
        RESOURCE.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
