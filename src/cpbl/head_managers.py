"""#476 總教練名單（手動）與任期戰績（讀取時計算）。

資料分工（分界固定在 2025／2026，⛔ 不隨球季前進）：

- **2025 以前**：``cpbl.managers``（中文維基百科的逐年拆分）。讀取端略過 ``from_year`` 在 2026 以後的列；
  結束年超過 2025 的列是整段合計，可能已含 2026，⛔ 不能只改年份，由 :func:`settle_wiki` 還原到 2025 或標成不明。
  維基爬蟲也只收 2025 以前。兩邊都要擋，少一邊就會重複計算 2026。
- **2026 起**：``resources/head_managers.json``（球隊、姓名、起始日期，由需求方手動更新）決定誰在任，
  勝敗由 ``cpbl.games`` 逐場算。更新步驟見 ``docs/AI_RUNBOOK.md`` §3〈總教練名單更新（#476）〉。

逐場歸屬：一場比賽算給 ``games.game_date`` 當天的在任者——起始日期**當天**起算新任；延賽算實際開打日；
保留賽算打完那天（``game_date`` 是續賽日，⛔ 不看 ``orig_date``）。戰績只計例行賽（A）；季後賽（E／C）只用來算
「季後賽」次數與判斷是否帶過比賽。完成場判準與球隊頁相同（``completed_games_sql_with_evidence``）。

``2026-01-01`` 是「由站方計算的起點」，不是到任日。每隊第一筆固定是這一天：換帥是**加一筆**，把原本那筆
改掉會讓 2026 起的舊戰績沒有人認領，所以檢查器擋下。

名單讀不到時：頁面（:func:`terms_for_pages`）退回只顯示 2025 以前並記 log，⛔ 不讓整頁失敗；
自動補列（``ingest/championships.py``）用 :func:`load_terms`，直接拋錯、不寫。
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cpbl import season_close
from cpbl.completion import completed_games_sql_with_evidence
from cpbl.franchises import FRANCHISE_MAP, franchise_of

log = logging.getLogger("cpbl.head_managers")

RESOURCE = Path(__file__).resolve().parent / "resources" / "head_managers.json"
SCHEMA_VERSION = 1
WIKI_THROUGH_YEAR = 2025
FIRST_YEAR = WIKI_THROUGH_YEAR + 1
FIRST_DATE = date(FIRST_YEAR, 1, 1)
HEAD_COACH_POS = "一軍總教練"  # cpbl.coaches.pos（官網球隊頁的職稱）

TEAM_CODES = {
    "味全": "AAA011", "兄弟": "ACN011", "統一": "ADD011",
    "富邦": "AEO011", "樂天": "AJL011", "台鋼": "AKP011",
}
# 維基總教練表有「季後賽」欄的球團；其他四隊在 ``cpbl.managers.postseason`` 的 0 是「沒有這一欄」，不是 0 次。
_WIKI_POSTSEASON_TEAMS = frozenset({"ACN011", "ADD011"})
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_TERM_KEYS = ("team", "name", "from")


class HeadManagersError(ValueError):
    """名單讀不到或不合格式；訊息逐行列出每個問題。"""


@dataclass(frozen=True)
class Term:
    team_code: str
    name: str
    start: date


# =========================================================================== 名單：檢查與讀取


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def validate(data: object) -> list[str]:
    """回傳所有問題（空清單＝合格）。訊息指出第幾筆、哪一欄。

    ⛔ 擋不住：姓名打錯字、日期差幾天。那兩種只能靠更新後看該隊頁面。"""
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION \
            or not isinstance(data.get("terms"), list):
        return [f"最外層必須是 schema_version={SCHEMA_VERSION} 加上 terms 清單"]
    errors: list[str] = []
    last: dict[str, tuple[int, object, date | None]] = {}
    for i, row in enumerate(data["terms"], start=1):
        if not isinstance(row, dict) or set(row) != set(_TERM_KEYS):
            errors.append(f"第 {i} 筆：必須恰有 {'、'.join(_TERM_KEYS)} 三欄")
            continue
        team, name, raw = row["team"], row["name"], row["from"]
        if not isinstance(name, str) or not name or re.search(r"\s", name):
            errors.append(f"第 {i} 筆 name：姓名不可空白或含空格（{name!r}）")
        start = _parse_date(raw)
        if start is None:
            errors.append(f"第 {i} 筆 from：日期必須是 YYYY-MM-DD 的有效日期（{raw!r}）")
        elif start < FIRST_DATE:
            errors.append(f"第 {i} 筆 from：不可早於 {FIRST_DATE}（{raw}）")
        if not isinstance(team, str) or team not in TEAM_CODES:
            errors.append(f"第 {i} 筆 team：必須是 {'、'.join(TEAM_CODES)} 之一（{team!r}）")
            continue
        prev = last.get(team)
        if prev is None:
            if start is not None and start > FIRST_DATE:
                errors.append(f"第 {i} 筆 from：{team}的第一筆必須是 {FIRST_DATE}；換帥請加一筆，不要改掉原本那筆")
        else:
            prev_no, prev_name, prev_start = prev
            if start is not None and prev_start is not None and start <= prev_start:
                errors.append(f"第 {i} 筆 from：{team}的日期必須晚於第 {prev_no} 筆（{prev_start}）")
            if name == prev_name:
                errors.append(f"第 {i} 筆 name：{team}連續兩筆是同一人（第 {prev_no} 筆也是{name}）")
        last[team] = (i, name, start)
    errors += [f"缺少球隊：{team}" for team in TEAM_CODES if team not in last]
    return errors


@lru_cache(maxsize=1)
def _load(path: str) -> tuple[Term, ...]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HeadManagersError(f"總教練名單讀不到或不是合法 JSON：{exc}") from exc
    if errors := validate(data):
        raise HeadManagersError("總教練名單不合格式：\n" + "\n".join(errors))
    return tuple(Term(TEAM_CODES[r["team"]], r["name"], date.fromisoformat(r["from"]))
                 for r in data["terms"])


def load_terms() -> tuple[Term, ...]:
    """名單（依檔案順序；同隊日期遞增）。讀不到或不合格式 ⇒ :class:`HeadManagersError`。"""
    return _load(str(RESOURCE))


def terms_for_pages() -> tuple[Term, ...]:
    """頁面用：名單故障時回空名單並記 log（頁面只剩 2025 以前），⛔ 不連坐整頁。"""
    try:
        return load_terms()
    except HeadManagersError:
        log.exception("總教練名單無法使用：頁面只顯示 %s 以前", WIKI_THROUGH_YEAR)
        return ()


def manager_on(terms: Iterable[Term], team_code: str, day: date) -> str | None:
    """``day`` 當天該球團的在任者；早於第一筆或沒有這一隊 ⇒ ``None``。"""
    current = None
    for t in terms:
        if t.team_code == team_code and t.start <= day:
            current = t.name
    return current


def taipei_today() -> date:
    return datetime.now(ZoneInfo("Asia/Taipei")).date()


# =========================================================================== 任期切分（純函式）


@dataclass(frozen=True)
class TeamGame:
    """一場比賽從某一隊看。``result``＝``W``／``L``／``T``，未完成為 ``None``；
    ``upcoming``＝還會打：未完成、日期未過，且不是系列賽分出勝負後取消的場次（見 :func:`_team_games`）。"""

    year: int
    kind_code: str
    game_date: date
    result: str | None
    upcoming: bool = False


@dataclass
class Stint:
    """同隊同名、球季相連的一段任期。"""

    name: str
    from_year: int
    to_year: int
    w: int = 0
    l: int = 0
    t: int = 0
    postseason_years: set[int] = field(default_factory=set)
    not_yet_played: bool = False


def _first_season(start: date, games: Sequence[TeamGame]) -> int:
    """還沒帶過比賽的人從哪一季開始算：起始日期之後該年還有比賽 ⇒ 當年；該年賽程都已結束 ⇒ 隔年；
    資料庫沒有該隊該年賽程 ⇒ 當年。⛔ 不看 ``DEFAULT_SEASON`` 或資料表的最大年份（跳年不同步會誤判）。"""
    season = [g for g in games if g.year == start.year]
    if not season or any(g.game_date >= start and (g.result or g.upcoming) for g in season):
        return start.year
    return start.year + 1


def team_stints(terms: Iterable[Term], team_code: str, games: Sequence[TeamGame]) -> list[Stint]:
    """把一隊 2026 起的比賽依起始日期切給各任總教練，再把同名且球季相連的段落併成一列。

    還在任（或已排定比賽）但沒帶過比賽 ⇒ 0 場、``not_yet_played``；已卸任且從沒帶過比賽 ⇒ 不列。
    回任者的新球季還沒開打 ⇒ 自成一列「尚未出賽」，⛔ 不併進上一段（會拿舊戰績冒充新球季）；開打後才併。"""
    mine = [t for t in terms if t.team_code == team_code]
    out: list[Stint] = []
    for i, term in enumerate(mine):
        end = mine[i + 1].start if i + 1 < len(mine) else None
        window = [g for g in games if g.game_date >= term.start and (end is None or g.game_date < end)]
        done = [g for g in window if g.result]
        if done:
            seasons = {g.year for g in done}
        elif end is None or any(g.upcoming for g in window):
            seasons = {_first_season(term.start, games)}
        else:
            continue
        stint = Stint(term.name, min(seasons), max(seasons), *_wlt(done),
                      {g.year for g in done if g.kind_code != "A"}, not done)
        prev = next((s for s in reversed(out) if s.name == term.name), None)
        # 沒帶過比賽的段落只在同一球季內併（季中回任、下一場還沒打）；跨球季要等開打。
        if prev is None or stint.from_year > prev.to_year + (0 if stint.not_yet_played else 1):
            out.append(stint)
            continue
        prev.to_year = max(prev.to_year, stint.to_year)
        prev.w, prev.l, prev.t = prev.w + stint.w, prev.l + stint.l, prev.t + stint.t
        prev.postseason_years |= stint.postseason_years
        prev.not_yet_played = prev.not_yet_played and stint.not_yet_played
    return out


def _wlt(games: Iterable[TeamGame]) -> tuple[int, int, int]:
    """例行賽（勝, 敗, 和）。"""
    results = [g.result for g in games if g.kind_code == "A"]
    return results.count("W"), results.count("L"), results.count("T")


def _spills_over(row: Mapping[str, Any]) -> bool:
    """維基列的結束年超過 2025（或沒填）⇒ 那個合計可能已含 2026。"""
    return row["to_year"] is None or row["to_year"] > WIKI_THROUGH_YEAR


def settle_wiki(rows: Sequence[dict[str, Any]], games: Sequence[TeamGame]) -> None:
    """就地把結束年超過 2025 的維基列還原到 2025 為止。``rows``＝同一隊**全部**維基列；``games``＝該隊歷年比賽。

    維基只留整段合計，看不出含了多少 2026。改由「全隊 − 同期其他總教練」求出這個人 2025 以前的戰績：先把任期
    重疊的列圈成一段，該段每場比賽必屬其中一人。尾端年份若全由別人帶完，結束年也往前收（同名併成一列時，
    中間換人的年份會被蓋住）。原合計與求得數字的差必須落在 0 到該隊 2026 全季之間，才採用。

    圈不開（同段有兩列都超過 2025）、站方缺那幾年比賽、或差額說不通 ⇒ 場數與戰績一律 ``None``（頁面「—」），
    ⛔ 不顯示原合計，也不接上 2026。"""
    spilled = [r for r in rows if _spills_over(r)]
    for r in spilled:
        r["to_year"] = WIKI_THROUGH_YEAR
    for r in spilled:
        others = [o for o in rows if o is not r]

        def his(since: int, others=others) -> tuple[int, ...] | None:
            """``since``–2025 屬於這個人的（勝, 敗, 和）；有別人的任期橫跨 ``since`` 或同樣超過 2025 ⇒ ``None``。"""
            peers = [o for o in others if o["to_year"] >= since]
            if any(o["from_year"] < since or any(o is x for x in spilled) for o in peers):
                return None
            team = _wlt(g for g in games if since <= g.year <= WIKI_THROUGH_YEAR)
            return tuple(n - sum(o[k] or 0 for o in peers) for n, k in zip(team, ("w", "l", "ties"), strict=True))

        start = r["from_year"]
        while earlier := [o["from_year"] for o in others if o["from_year"] < start <= o["to_year"]]:
            start = min(earlier)
        r["to_year"] = min((y - 1 for y in range(r["from_year"] + 1, WIKI_THROUGH_YEAR + 1)
                            if his(y) == (0, 0, 0) and any(o["to_year"] >= y for o in others)),
                           default=WIKI_THROUGH_YEAR)
        # 圈出的段落若從這個人之前開始，前面那幾年都屬別人，差額不受影響。
        own = his(start)
        y2026 = _wlt(g for g in games if g.year == FIRST_YEAR)
        total = (r["w"] or 0, r["l"] or 0, r["ties"] or 0)
        # 有比賽的年份必須一路連到 2025：中間缺一年會被誤當成「多出來的 2026」。
        played = {g.year for g in games if g.result and start <= g.year <= WIKI_THROUGH_YEAR}
        if own is None or min(own) < 0 or not sum(own) \
                or not played.issuperset(range(min(played), WIKI_THROUGH_YEAR + 1)) \
                or not all(0 <= a - b <= c for a, b, c in zip(total, own, y2026, strict=True)):
            r.update(g=None, w=None, l=None, ties=None, win_pct=None, postseason=None)
            log.warning("維基總教練列 %s %s %s 起的合計無法拆出 %s 以前：不顯示戰績",
                        r["team_code"], r["name"], r["from_year"], WIKI_THROUGH_YEAR)
            continue
        w, lo, t = own
        r.update(g=w + lo + t, w=w, l=lo, ties=t, win_pct=_win_pct(w, lo))
        po = {g.year for g in games if g.result and g.kind_code != "A"}
        own_po = sum(r["from_year"] <= y <= r["to_year"] for y in po)
        if r["postseason"] in (own_po, own_po + (FIRST_YEAR in po)):
            r["postseason"] = own_po
        else:
            r["postseason"] = None


def _win_pct(w: int, lo: int) -> float | None:
    return round(w / (w + lo), 3) if w + lo else None


def combine(team_code: str, wiki: Iterable[Mapping[str, Any]], stints: Iterable[Stint],
            *, era_name: str) -> list[dict[str, Any]]:
    """2025 以前的維基列接上 2026 起的任期；同名且球季相連（2025→2026）才併成一列。
    2026 還沒帶過比賽、或維基那段戰績不明（:func:`settle_wiki`）⇒ 各自成列，⛔ 不相加。

    ``postseason`` 為 ``None``＝來源沒有這項資料（四隊含 2025 以前的列），⛔ 不補 0、不只給 2026 起的部分次數。
    ``source``：``wiki``／``db``（本站逐場）／``mixed``（維基段＋本站 2026 起）。"""
    rows = [{**r, "source": r.get("source", "wiki"), "not_yet_played": False,
             "postseason": r["postseason"] if team_code in _WIKI_POSTSEASON_TEAMS else None}
            for r in wiki]
    for s in stints:
        po = len(s.postseason_years)
        base = None
        if s.from_year == FIRST_YEAR and not s.not_yet_played:
            base = max((r for r in rows if r["name"] == s.name and r["to_year"] == WIKI_THROUGH_YEAR
                        and r["w"] is not None),
                       key=lambda r: r["from_year"], default=None)
        if base is None:
            rows.append({"team_code": team_code, "era_name": era_name, "name": s.name,
                         "from_year": s.from_year, "to_year": s.to_year,
                         "g": s.w + s.l + s.t, "w": s.w, "l": s.l, "ties": s.t,
                         "win_pct": _win_pct(s.w, s.l), "postseason": po,
                         "source": "db", "not_yet_played": s.not_yet_played})
            continue
        w, lo, t = (base["w"] or 0) + s.w, (base["l"] or 0) + s.l, (base["ties"] or 0) + s.t
        base.update(to_year=s.to_year, g=w + lo + t, w=w, l=lo, ties=t, win_pct=_win_pct(w, lo),
                    source="db" if base["source"] == "db" else "mixed")
        if base["postseason"] is not None:
            base["postseason"] += po
    return rows


def count_championships(rows: Iterable[dict[str, Any]], titles: Iterable[tuple[str, str, int]]) -> None:
    """就地填 ``championships``：``titles``＝``championship_managers`` 已驗證列的（姓名, 球團, 年）。

    ⛔ 不用 ``managers.championships``（維基來源，漏記多筆）；季中換帥年由該表定案。"""
    titles = list(titles)
    for r in rows:
        r["championships"] = sum(1 for name, team, year in titles
                                 if name == r["name"] and team == r["team_code"]
                                 and r["from_year"] <= year <= r["to_year"])


def with_current_head(coaches: list[dict[str, Any]], name: str | None) -> list[dict[str, Any]]:
    """「現役教練團」卡片的總教練跟名單走（其他教練仍是 ``cpbl.coaches`` 快照）。

    名單沒有這一隊 ⇒ 原樣；快照是空的（新球季還沒抓、該隊漏抓）仍列出名單上的總教練。
    背號只在快照本來就有這個人時才帶。"""
    if name is None:
        return coaches
    uniform_no = next((c["uniform_no"] for c in coaches if c["name"] == name), None)
    return [{"pos": HEAD_COACH_POS, "name": name, "uniform_no": uniform_no},
            *(c for c in coaches if c["pos"] != HEAD_COACH_POS and c["name"] != name)]


# =========================================================================== 讀 DB（呼叫端的 cursor，唯讀）

_WIKI_SQL = """
SELECT team_code, era_name, name, from_year, to_year, g, w, l, t AS ties, win_pct, postseason
FROM cpbl.managers
WHERE from_year <= %(through)s AND (team_code = %(team)s OR name = %(name)s)
ORDER BY from_year, name
"""
_ERA_NAME_SQL = """
SELECT DISTINCT ON (team_code) team_code, era_name FROM cpbl.managers
WHERE from_year <= %s AND team_code = ANY(%s) ORDER BY team_code, from_year DESC, name
"""
_GAMES_SQL = f"""
SELECT g.year, g.kind_code, g.game_sno, g.game_date, g.home_team_code, g.away_team_code, g.home_score, g.away_score,
       {completed_games_sql_with_evidence("g", "%(as_of)s")} AS done
FROM cpbl.games g
WHERE g.year >= %(first_year)s AND g.kind_code IN ('A', 'E', 'C') AND g.game_date IS NOT NULL
  AND (g.home_team_code = ANY(%(codes)s) OR g.away_team_code = ANY(%(codes)s))
"""
_TITLES_SQL = """
SELECT manager_name, franchise_code, year FROM cpbl.championship_managers
WHERE verification_status = 'verified' AND (franchise_code = %(team)s OR manager_name = %(name)s)
"""


def _wiki_rows(cur, *, team: str | None = None, name: str | None = None) -> list[dict[str, Any]]:
    """2025 以前的維基列（整隊或某人）；結束年超過 2025 的已由 :func:`settle_wiki` 還原。"""
    cur.execute(_WIKI_SQL, {"through": WIKI_THROUGH_YEAR, "team": team, "name": name})
    cols = [d.name for d in cur.description]
    rows = [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]
    spilled = {r["team_code"] for r in rows if _spills_over(r)}
    if not spilled:
        return rows
    if team is None:  # 還原要看同隊的所有總教練
        return [r for r in rows if r["team_code"] not in spilled] + [
            r for t in sorted(spilled) for r in _wiki_rows(cur, team=t) if r["name"] == name]
    settle_wiki(rows, _team_games(cur, {team}, first_year=min(r["from_year"] for r in rows))[team])
    return rows


def _team_games(cur, teams: Iterable[str], *, first_year: int = FIRST_YEAR) -> dict[str, list[TeamGame]]:
    teams = set(teams)
    codes = sorted(teams | {c for c in FRANCHISE_MAP if franchise_of(c) in teams})
    today = taipei_today()
    cur.execute(_GAMES_SQL, {"first_year": first_year, "codes": codes, "as_of": today})
    games = cur.fetchall()
    # 系列賽分出勝負後，沒打的備用場仍留在賽程裡、官方也沒有取消欄位：交給唯一的收官判定（season_close）。
    # 只有「季後賽有未完成且日期未過的場次」時才查，平常不多花查詢。
    unneeded: set[tuple[int, str, int]] = set()
    for year in sorted({g[0] for g in games if g[1] != "A" and not g[-1] and g[3] >= today}):
        unneeded |= season_close.read_major(cur, year, as_of=today).not_needed_keys
    out: dict[str, list[TeamGame]] = {t: [] for t in teams}
    for year, kind, sno, day, home, away, hs, as_, done in games:
        upcoming = not done and day >= today and (year, kind, sno) not in unneeded
        for code, mine, theirs in ((home, hs, as_), (away, as_, hs)):
            team = franchise_of(code or "")
            if team in out:
                result = None if not done or mine is None or theirs is None \
                    else "W" if mine > theirs else "L" if theirs > mine else "T"
                out[team].append(TeamGame(year, kind, day, result, upcoming))
    return out


def _with_terms(cur, wiki: list[dict[str, Any]], terms: Sequence[Term], teams: set[str]) -> list[dict[str, Any]]:
    """把 ``teams`` 的 2026 起任期接到 ``wiki`` 列上（``wiki`` 可含別隊，原樣保留）。"""
    if teams:
        cur.execute(_ERA_NAME_SQL, (WIKI_THROUGH_YEAR, sorted(teams)))
        era_names = dict(cur.fetchall())
        games = _team_games(cur, teams)
    rows: list[dict[str, Any]] = []
    for team in sorted({r["team_code"] for r in wiki} | teams):
        stints = team_stints(terms, team, games[team]) if team in teams else []
        rows += combine(team, [r for r in wiki if r["team_code"] == team], stints,
                        era_name=(era_names.get(team) or "") if team in teams else "")
    return sorted(rows, key=lambda r: r["from_year"])


def team_eras(cur, team_code: str, *, recompute=None) -> list[dict[str, Any]]:
    """球隊頁：該球團歷任總教練。``recompute(rows)``＝呼叫端對 2025 以前的列就地重算（接上 2026 之前）。"""
    terms = terms_for_pages()
    wiki = _wiki_rows(cur, team=team_code)
    if recompute:
        recompute(wiki)
    rows = _with_terms(cur, wiki, terms, {t.team_code for t in terms if t.team_code == team_code})
    cur.execute(_TITLES_SQL, {"team": team_code, "name": None})
    count_championships(rows, cur.fetchall())
    return rows


def eras_for_name(cur, name: str) -> list[dict[str, Any]]:
    """教練頁／球員頁：同一人在各球團的總教練任期。"""
    terms = terms_for_pages()
    rows = [r for r in _with_terms(cur, _wiki_rows(cur, name=name), terms,
                                   {t.team_code for t in terms if t.name == name}) if r["name"] == name]
    cur.execute(_TITLES_SQL, {"team": None, "name": name})
    count_championships(rows, cur.fetchall())
    cur.execute("SELECT team_code, short FROM cpbl.team_dim")
    short = dict(cur.fetchall())
    return [{**r, "team_name": short.get(r["team_code"])} for r in rows]


def is_listed(name: str) -> bool:
    """2026 起的名單裡有沒有這個人（新帥還沒進 ``cpbl.managers``／``cpbl.coaches`` 時，球員頁靠它判斷）。"""
    return any(t.name == name for t in terms_for_pages())
