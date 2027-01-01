"""#476 總教練名單（手動）與任期戰績（讀取時計算）。

資料分工（分界固定在 2025／2026，⛔ 不隨球季前進）：

- **2025 以前**：``cpbl.managers``（中文維基百科的逐年拆分）。讀取端略過 ``from_year`` 在 2026 以後的列、
  把 ``to_year`` 截到 2025；維基爬蟲也只收 2025 以前。兩邊都要擋，少一邊就會重複計算 2026。
  截年份不會改戰績：既有列的合計若已含 2026 會重複計入，讀取端刻意不還原、不偵測（需求方裁定），靠部署前查核。
  其中有誤或任期中斷的人改用 ``resources/head_manager_corrections.json``（#494，人工校正）：檔裡列出的「球隊＋姓名」
  把該人在該隊的維基列**整組換掉**。⛔ 不改寫 ``cpbl.managers``——爬蟲每次整隊重寫，改在那裡會被蓋掉；
  ⛔ 也不用站方比賽重算這一段——早年漏了 0:0 和局，也分不出代理場次。
- **2026 起**：``resources/head_managers.json``（球隊、姓名、起始日期，由需求方手動更新）決定誰在任，
  勝敗由 ``cpbl.games`` 逐場算。更新步驟見 ``docs/AI_RUNBOOK.md`` §3〈總教練名單更新（#476）〉。

逐場歸屬：一場比賽算給 ``games.game_date`` 當天的在任者——起始日期**當天**起算新任；延賽算實際開打日；
保留賽算打完那天（``game_date`` 是續賽日，⛔ 不看 ``orig_date``）。戰績只計例行賽（A）；季後賽（E／C）只用來算
「季後賽」次數與判斷是否帶過比賽。完成場判準與球隊頁相同（``completed_games_sql_with_evidence``）。

``2026-01-01`` 是「由站方計算的起點」，不是到任日。每隊第一筆固定是這一天：換帥是**加一筆**，把原本那筆
改掉會讓 2026 起的舊戰績沒有人認領，所以檢查器擋下。

名單讀不到時：頁面（:func:`terms_for_pages`）退回只顯示 2025 以前並記 log，⛔ 不讓整頁失敗；
自動補列（``ingest/championships.py``）用 :func:`load_terms`，直接拋錯、不寫。
校正檔讀不到時：頁面退回維基原列並記 log（:func:`corrections_for_pages`）。
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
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
from cpbl.rounding import round_half_up

log = logging.getLogger("cpbl.head_managers")

RESOURCE = Path(__file__).resolve().parent / "resources" / "head_managers.json"
CORRECTIONS = RESOURCE.with_name("head_manager_corrections.json")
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
_RECORD_KEYS = ("g", "w", "l", "t")
_CORRECTION_KEYS = ("team", "era_name", "name", "from_year", "to_year", *_RECORD_KEYS, "postseason", "unverified",
                    "sources", "note")
_NOT_COACHING_KEYS = ("team", "name", "years")
FIRST_CPBL_YEAR = 1990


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


# =========================================================================== 2025 以前的人工校正（#494）


def _is_count(value: object) -> bool:
    return type(value) is int and value >= 0  # ⛔ 不用 isinstance：True 也是 int


def _correction_errors(row: Mapping[str, Any]) -> list[str]:
    """單筆檢查（欄位齊全、隊名合法之後）；訊息不含「第幾筆」。"""
    errors = []
    name, first, last = row["name"], row["from_year"], row["to_year"]
    if not isinstance(name, str) or not name or re.search(r"\s", name):
        errors.append(f" name：姓名不可空白或含空格（{name!r}）")
    if not isinstance(row["era_name"], str):
        errors.append(" era_name：必須是文字（沒有時期名稱就填空字串）")
    if not (_is_count(first) and _is_count(last) and FIRST_CPBL_YEAR <= first <= last <= WIKI_THROUGH_YEAR):
        errors.append(f" from_year／to_year：必須是 {FIRST_CPBL_YEAR}–{WIKI_THROUGH_YEAR} 且起不晚於訖（{first!r}–{last!r}）")
    record = [row[k] for k in _RECORD_KEYS]
    if row["unverified"] is True:
        if record != [None] * 4:
            errors.append("：unverified 是 true 時，場、勝、敗、和都必須是 null")
    elif row["unverified"] is not False or not all(map(_is_count, record)):
        errors.append("：場、勝、敗、和必須是 0 以上的整數；無法確認時四欄都填 null 並把 unverified 設為 true")
    elif sum(record[1:]) != record[0]:
        errors.append(f"：勝＋敗＋和（{sum(record[1:])}）不等於場數（{record[0]}）")
    if TEAM_CODES[row["team"]] in _WIKI_POSTSEASON_TEAMS:
        if not _is_count(row["postseason"]):
            errors.append(f" postseason：{row['team']}必須填次數（{row['postseason']!r}）")
    elif row["postseason"] is not None:
        errors.append(f" postseason：{row['team']}沒有這項資料，必須是 null（{row['postseason']!r}）")
    sources = row["sources"]
    if not isinstance(sources, list) or not sources or not all(
            isinstance(s, dict) and set(s) == {"url", "revision"} and isinstance(s["url"], str)
            and s["url"].startswith("https://") and isinstance(s["revision"], str) and s["revision"] for s in sources):
        errors.append(" sources：至少一個來源，各含 https 網址 url 與版本 revision")
    return errors


def validate_corrections(data: object, known: Iterable[tuple[str, str, int, int]] | None = None) -> list[str]:
    """回傳校正檔的所有問題（空清單＝合格）。

    ``known``＝維基列的（隊碼, 姓名, 起, 訖）：給了才查「姓名與球隊對得到現有列」與「整組替換沒有漏列」。
    讀取時不查這兩項：對不到的校正不會套用（:func:`apply_corrections`），⛔ 不因此讓其他人的校正一起失效。

    維基把中斷的任期併成一列，只看得到起訖年；所以維基任期內的**每一年**都要有校正列，或在 ``not_coaching``
    標明沒執教。⛔ 不只比對起訖年：漏掉中間一段，那幾場會從三頁一起消失。"""
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION \
            or not isinstance(data.get("rows"), list) or not isinstance(data.get("not_coaching"), list):
        return [f"最外層必須是 schema_version={SCHEMA_VERSION} 加上 not_coaching、rows 兩個清單"]
    errors: list[str] = []
    seen: dict[tuple[str, str], list[tuple[int, int, int]]] = {}
    for i, row in enumerate(data["rows"], start=1):
        if not isinstance(row, dict) or set(row) != set(_CORRECTION_KEYS):
            errors.append(f"第 {i} 筆：必須恰有 {'、'.join(_CORRECTION_KEYS)} 各欄")
            continue
        if not isinstance(row["team"], str) or row["team"] not in TEAM_CODES:
            errors.append(f"第 {i} 筆 team：必須是 {'、'.join(TEAM_CODES)} 之一（{row['team']!r}）")
            continue
        if problems := _correction_errors(row):
            errors += [f"第 {i} 筆{p}" for p in problems]
            continue
        spans = seen.setdefault((row["team"], row["name"]), [])
        errors += [f"第 {i} 筆：與第 {no} 筆年份重疊（同隊同名）" for no, first, last in spans
                   if row["from_year"] <= last and first <= row["to_year"]]
        spans.append((i, row["from_year"], row["to_year"]))
    absent: dict[tuple[str, str], set[int]] = {}
    for i, row in enumerate(data["not_coaching"], start=1):
        if not isinstance(row, dict) or set(row) != set(_NOT_COACHING_KEYS) \
                or not isinstance(row["team"], str) or not isinstance(row["name"], str) \
                or not isinstance(row["years"], list) or not all(map(_is_count, row["years"])):
            errors.append(f"not_coaching 第 {i} 筆：必須恰有 {'、'.join(_NOT_COACHING_KEYS)} 各欄，years 是年份清單")
            continue
        spans = seen.get((row["team"], row["name"]), [])
        if not spans:
            errors.append(f"not_coaching 第 {i} 筆：rows 裡沒有{row['team']}的{row['name']}")
        errors += [f"not_coaching 第 {i} 筆：{y} 年已有第 {no} 筆" for y in row["years"]
                   for no, first, last in spans if first <= y <= last]
        absent.setdefault((row["team"], row["name"]), set()).update(row["years"])
    if known is None or errors:
        return errors
    existing: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for code, name, first, last in known:
        existing.setdefault((code, name), []).append((first, last))
    for (team, name), spans in seen.items():
        rows = existing.get((TEAM_CODES[team], name))
        if rows is None:
            errors.append(f"第 {spans[0][0]} 筆：維基名單裡沒有{team}的{name}")
            continue
        accounted = {y for _, a, b in spans for y in range(a, b + 1)} | absent.get((team, name), set())
        errors += [f"{team}的{name}：維基有 {first}–{last}，其中 {'、'.join(map(str, gap))} 年沒有校正列、"
                   "也沒有在 not_coaching 標明沒執教（同隊同名的列會整組換掉，要一起列）"
                   for first, last in rows if (gap := [y for y in range(first, last + 1) if y not in accounted])]
    return errors


@lru_cache(maxsize=1)
def _read_corrections(path: str) -> dict[str, Any]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HeadManagersError(f"總教練校正檔讀不到或不是合法 JSON：{exc}") from exc
    if errors := validate_corrections(data):
        raise HeadManagersError("總教練校正檔不合格式：\n" + "\n".join(errors))
    return data


def load_corrections() -> tuple[dict[str, Any], ...]:
    """校正列，欄位同 :func:`_wiki_rows`。讀不到或不合格式 ⇒ :class:`HeadManagersError`。"""
    return tuple({"team_code": TEAM_CODES[r["team"]], "era_name": r["era_name"], "name": r["name"],
                  "from_year": r["from_year"], "to_year": r["to_year"],
                  "g": r["g"], "w": r["w"], "l": r["l"], "ties": r["t"],
                  "win_pct": None if r["unverified"] else _win_pct(r["w"], r["l"]),
                  "postseason": r["postseason"], "source": "corrected"} for r in _read_corrections(str(CORRECTIONS))["rows"])


def load_not_coaching() -> dict[tuple[str, str], tuple[int, ...]]:
    """（隊碼, 姓名）→ 任期中間沒有執教的年份；例外同 :func:`load_corrections`。"""
    return {(TEAM_CODES[r["team"]], r["name"]): tuple(r["years"])
            for r in _read_corrections(str(CORRECTIONS))["not_coaching"]}


def corrections_for_pages() -> tuple[dict[str, Any], ...]:
    """頁面用：校正檔故障時回空清單並記 log（頁面退回維基原列），⛔ 不連坐整頁。"""
    try:
        return load_corrections()
    except HeadManagersError:
        log.exception("總教練校正檔無法使用：%s 以前退回維基原列", WIKI_THROUGH_YEAR)
        return ()


def apply_corrections(rows: Iterable[Mapping[str, Any]],
                      corrections: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """校正檔列出的（球隊, 姓名）整組換掉 ``rows`` 裡的同一人；其他列原樣、原順序。

    整組替換而不是加減，重複讀取、重跑爬蟲結果都一樣。``rows`` 沒有的人不會因校正檔多出來。"""
    fixed: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for c in corrections:
        fixed.setdefault((c["team_code"], c["name"]), []).append(c)
    out: list[dict[str, Any]] = []
    done: set[tuple[str, str]] = set()
    for r in rows:
        key = (r["team_code"], r["name"])
        if key not in fixed:
            out.append(dict(r))
        elif key not in done:
            done.add(key)
            out += [dict(c) for c in fixed[key]]
    return out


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
    資料庫沒有該隊該年賽程 ⇒ 當年。⛔ 不看 API 的本季（``cpbl.api.season``）或資料表的最大年份（跳年不同步會誤判）。"""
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
        regular = [g.result for g in done if g.kind_code == "A"]
        stint = Stint(term.name, min(seasons), max(seasons),
                      regular.count("W"), regular.count("L"), regular.count("T"),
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


def _win_pct(w: int, lo: int) -> float | None:
    return round_half_up(w / (w + lo), 3) if w + lo else None


def combine(team_code: str, wiki: Iterable[Mapping[str, Any]], stints: Iterable[Stint],
            *, era_name: str) -> list[dict[str, Any]]:
    """2025 以前的列（維基，或人工校正）接上 2026 起的任期；同名且球季相連（2025→2026）才併成一列。
    2026 還沒帶過比賽 ⇒ 各自成列，⛔ 不相加。

    ``postseason`` 為 ``None``＝來源沒有這項資料（四隊含 2025 以前的列），⛔ 不補 0、不只給 2026 起的部分次數。
    ``source``：``wiki``／``corrected``（人工校正檔）／``db``（本站逐場，只有 2026 起）／``mixed``（2025 以前＋本站 2026 起）。
    ``record_unverified``：場、勝、敗、和任一為空＝戰績無法確認，連同勝率五欄一律回空值（⛔ 不留剩下的數字），
    頁面顯示「—」；⛔ 空值不當 0，接上 2026 也維持空值。"""
    rows = []
    for r in wiki:
        unverified = None in (r["g"], r["w"], r["l"], r["ties"])
        rows.append({**r, **(dict.fromkeys(("g", "w", "l", "ties", "win_pct")) if unverified else {}),
                     "source": r.get("source", "wiki"), "not_yet_played": False, "record_unverified": unverified,
                     "postseason": r["postseason"] if team_code in _WIKI_POSTSEASON_TEAMS else None})
    for s in stints:
        po = len(s.postseason_years)
        base = None
        if s.from_year == FIRST_YEAR and not s.not_yet_played:
            base = max((r for r in rows if r["name"] == s.name and r["to_year"] == WIKI_THROUGH_YEAR),
                       key=lambda r: r["from_year"], default=None)
        if base is None:
            rows.append({"team_code": team_code, "era_name": era_name, "name": s.name,
                         "from_year": s.from_year, "to_year": s.to_year,
                         "g": s.w + s.l + s.t, "w": s.w, "l": s.l, "ties": s.t,
                         "win_pct": _win_pct(s.w, s.l), "postseason": po,
                         "source": "db", "not_yet_played": s.not_yet_played, "record_unverified": False})
            continue
        base.update(to_year=s.to_year, source="mixed")
        if not base["record_unverified"]:
            w, lo, t = base["w"] + s.w, base["l"] + s.l, base["ties"] + s.t
            base.update(g=w + lo + t, w=w, l=lo, ties=t, win_pct=_win_pct(w, lo))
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
SELECT team_code, era_name, name, from_year, LEAST(COALESCE(to_year, %(through)s), %(through)s) AS to_year,
       g, w, l, t AS ties, win_pct, postseason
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
    cur.execute(_WIKI_SQL, {"through": WIKI_THROUGH_YEAR, "team": team, "name": name})
    cols = [d.name for d in cur.description]
    return apply_corrections([dict(zip(cols, r, strict=True)) for r in cur.fetchall()], corrections_for_pages())


def _not_needed_keys(cur, year: int, today: date) -> frozenset[season_close.GameKey]:
    """系列賽分出勝負後不用打的場次。讀取失敗 ⇒ 記 log、回空集合（同判定「不明」：照日期算剩餘賽程）。

    這是頁面主資料以外的查詢：用 SAVEPOINT 隔離，⛔ 不讓它的 SQL 錯誤使整筆請求的交易作廢。"""
    try:
        with cur.connection.transaction():
            return season_close.read_major(cur, year, as_of=today).not_needed_keys
    except Exception:  # noqa: BLE001 — 任何失敗都只降級這一項；連線本身斷掉時，後面的主查詢會自己報錯
        log.exception("%s 收官判定讀取失敗：未打的季後賽場次照日期算剩餘賽程", year)
        return frozenset()


def _team_games(cur, teams: Iterable[str]) -> dict[str, list[TeamGame]]:
    teams = set(teams)
    codes = sorted(teams | {c for c in FRANCHISE_MAP if franchise_of(c) in teams})
    today = taipei_today()
    cur.execute(_GAMES_SQL, {"first_year": FIRST_YEAR, "codes": codes, "as_of": today})
    games = cur.fetchall()
    # 系列賽分出勝負後，沒打的備用場仍留在賽程裡、官方也沒有取消欄位：交給唯一的收官判定（season_close）。
    # 只有「季後賽有未完成且日期未過的場次」時才查，平常不多花查詢。
    unneeded: set[season_close.GameKey] = set()
    for year in sorted({g[0] for g in games if g[1] != "A" and not g[-1] and g[3] >= today}):
        unneeded |= _not_needed_keys(cur, year, today)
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


def team_eras(cur, team_code: str) -> list[dict[str, Any]]:
    """球隊頁：該球團歷任總教練。戰績與教練頁走同一條路，⛔ 不在球隊頁另外重算。"""
    terms = terms_for_pages()
    rows = _with_terms(cur, _wiki_rows(cur, team=team_code), terms, {t.team_code for t in terms if t.team_code == team_code})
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


def season_main_managers(cur, team_code: str) -> dict[int, str]:
    """2026 起每一季帶最多場**已完成例行賽**的總教練（球風區塊的時間標記）；場數相同的季不入 dict＝不標。

    只看名單與逐場歸屬，⛔ 不看球季是否進行中，也不用任期年份範圍或前一季推算。"""
    terms = [t for t in terms_for_pages() if t.team_code == team_code]
    if not terms:
        return {}
    games: dict[int, Counter[str]] = {}
    for g in _team_games(cur, {team_code})[team_code]:
        if g.kind_code == "A" and g.result and (name := manager_on(terms, team_code, g.game_date)):
            games.setdefault(g.year, Counter())[name] += 1
    out: dict[int, str] = {}
    for year, counts in games.items():
        (name, most), *rest = counts.most_common(2)
        if not rest or rest[0][1] < most:
            out[year] = name
    return out
