"""個人經歷（``cpbl.person_history``）的讀取端判斷：任期起訖、職稱、層級，與某隊某年的教練團（#472；唯讀）。

球隊頁、教練頁、球員頁都走這裡，⛔ 不要在各頁另寫一份。資料庫欄位是爬蟲一次抓取的解析結果，
有兩種已知缺漏，一律用同一列的原文 ``raw_text`` 在讀取時補回，不改資料庫：

- 結束日沒重寫年份（「2016年01月～02月」）時 ``to_year`` 是空的，和真的仍在任（「2024年～」）分不出來。
- 「兼任跑壘教練」的「兼」被清掉，存成「任跑壘教練」。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from cpbl import farm_championships, head_managers
from cpbl.api import staff_championships
from cpbl.api.helpers import _dicts
from cpbl.franchises import FRANCHISE_MAP, franchise_of

_YEAR = re.compile(r"(?<!\d)\d{4}(?=\D|$|\d{2}月)")  # 有的原文漏寫「年」：「201501月」
_TRANSLATED = re.compile(r"\s*[（(]譯名：[^）)]*[）)]\s*$")
_PERIOD = re.compile(r"[（(]([^（）()]*)[）)]\s*$")


def _plain(raw_text: str) -> str:
    """去掉 wiki 連結與粗體標記；行尾的「（譯名：…）」不是任期，也去掉。"""
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", raw_text).replace("'''", "")
    return _TRANSLATED.sub("", text)


def period(raw_text: str) -> str | None:
    """行尾括號裡的任期原文，例如「2024年03月～12月」。"""
    m = _PERIOD.search(_plain(raw_text))
    return m.group(1).strip() if m else None


def tenure_years(raw_text: str, from_year: int | None, to_year: int | None) -> tuple[int | None, int | None]:
    """任期（起, 訖）；訖為 ``None``＝原文沒有結束日（仍在任）。資料庫已有結束年就照用。"""
    text = period(raw_text)
    if to_year is not None or not text:
        return from_year, to_year
    # 取最後一個波浪號：「小聯盟～大聯盟，2004年01月～07月」前面那個隔的是層級。
    head, sep, tail = re.sub(r"[~—–-]", "～", text).rpartition("～")
    ends = _YEAR.findall(tail)
    known = [y for y in (from_year, *map(int, _YEAR.findall(head)[-1:])) if y]
    start = min(known) if known else (int(ends[0]) if ends else None)
    if ends:
        return start, int(ends[-1])
    # 結束日只寫月、日或「年底」＝和起始同一年。
    return start, start if not sep or re.search(r"\d|年底", tail) else None


def title(raw_text: str, pos: str) -> str:
    """職稱原文：存檔值開頭的「兼」被清掉時，原文確實寫「兼任…」才補回。"""
    return f"兼{pos}" if pos.startswith("任") and f"兼{pos}" in _plain(raw_text) else pos


def level(title_text: str) -> str | None:
    """職稱裡寫明的層級；沒寫就是 ``None``，⛔ 不推測成一軍。"""
    if re.search(r"一、?二軍", title_text):
        return "一二軍"
    return next((lv for lv in ("二軍", "一軍") if lv in title_text), None)


def history_for_name(cur, name: str) -> list[dict[str, Any]]:
    """教練頁與球員頁的「生涯歷程」。"""
    cur.execute(
        "SELECT phase, league, team_raw, team_code, pos, from_year, to_year, needs_review, raw_text "
        "FROM cpbl.person_history "
        "WHERE name = %s AND phase != 'note' "
        "ORDER BY from_year DESC NULLS LAST, to_year DESC NULLS LAST, id DESC",
        (name,),
    )
    rows = _dicts(cur)
    for r in rows:
        raw = r.pop("raw_text")
        r["from_year"], r["to_year"] = tenure_years(raw, r["from_year"], r["to_year"])
        r["pos"] = title(raw, r["pos"])
    return rows


# --------------------------------------------------------------------------- 教練個人頁有沒有內容

def coach_roles(cur, name: str) -> list[dict[str, Any]]:
    """官網教練名單（``cpbl.coaches``）上的歷年職務。"""
    cur.execute(
        "SELECT c.year, c.team_code, t.short AS team_name, c.pos, c.uniform_no "
        "FROM cpbl.coaches c LEFT JOIN cpbl.team_dim t ON t.team_code = c.team_code "
        "WHERE c.name = %s ORDER BY c.year DESC, c.team_code",
        (name,),
    )
    return _dicts(cur)


def page_available(*sources: Any) -> bool:
    """教練頁的顯示條件（官網職務、總教練戰績、教練團奪冠、二軍冠軍任一有資料）。

    教練頁照這個結果顯示或回「查無此教練」，球隊頁也用它決定要不要給連結。"""
    return any(bool(s.get("items")) if isinstance(s, Mapping) else bool(s) for s in sources)


def has_coach_page(cur, name: str) -> bool:
    """來源與 ``people.coach_profile`` 傳給 :func:`page_available` 的四項相同，查到一項就停。"""
    return any(page_available(read()) for read in (
        lambda: farm_championships.coach_field(name),
        lambda: coach_roles(cur, name),
        lambda: staff_championships.fetch_for_coach(cur, name),
        lambda: head_managers.eras_for_name(cur, name),
    ))


# --------------------------------------------------------------------------- 某隊某年的教練團

# 排序：總教練、代理、首席、其他、客座（「代理總教練」含「總教練」，所以先比對）。
_TITLE_RANK = (("代理總教練", 1), ("總教練", 0), ("首席", 2), ("客座", 4))


def _rank(person: Mapping[str, Any]) -> tuple[int, bool]:
    """取最前面的職稱；同名次時二軍職稱排後面。"""
    return min((next((n for word, n in _TITLE_RANK if word in (r["title"] or "")), 3), r["level"] == "二軍")
               for r in person["roles"])


def roster(rows: Iterable[Mapping[str, Any]], champion_staff: Iterable[Mapping[str, Any]],
           year: int) -> list[dict[str, Any]]:
    """該年任何時間在任的人，一人一筆。``champion_staff`` 是人工整理的冠軍隊名單，只補經歷裡沒有的人。

    仍在任的任期只算到資料抓取那一年：⛔ 不拿 2026 年抓的「2024年～」證明 2027 年還在任。"""
    people: dict[str, dict[str, Any]] = {}
    for r in sorted(rows, key=lambda r: r["id"]):
        start, end = tenure_years(r["raw_text"], r["from_year"], r["to_year"])
        if start is None or not start <= year <= (end if end is not None else r["updated_at"].year):
            continue
        # 行尾帶譯名的列，存檔職稱連任期一起存進去了。
        role = title(r["raw_text"], r["pos"].split("（")[0] if r["phase"] == "note" else r["pos"])
        person = people.setdefault(staff_championships.norm_name(r["name"]), {
            "name": r["name"], "needs_review": r["needs_review"],
            "player_id": None if r["needs_review"] else r["player_id"], "roles": []})
        person["roles"].append({"title": role, "level": level(role), "period": period(r["raw_text"]), "_from": start})
    for p in people.values():
        p["roles"].sort(key=lambda role: role.pop("_from"))
    for s in champion_staff:
        keys = [staff_championships.norm_name(n) for n in (s["name"], *(s.get("aliases") or []))]
        if not any(k in people for k in keys):
            people[keys[0]] = {
                "name": s["name"], "needs_review": False, "player_id": s["player_id"],
                "roles": [{"title": s.get("title"), "level": None if s["level"] == "未分層" else s["level"], "period": None}]}
    return sorted(people.values(), key=_rank)


def past_staff(cur, code: str, year: int) -> dict[str, Any]:
    """某球團某年的教練團（不讀 ``cpbl.team_year_staff`` 表）。沒有球員頁、教練頁也沒有內容的人，``coach_page`` 為 false（前端不連結）。"""
    fc = franchise_of(code)
    cur.execute(
        "SELECT id, name, player_id, phase, pos, raw_text, from_year, to_year, needs_review, updated_at "
        "FROM cpbl.person_history "
        "WHERE league = '中華職棒' AND team_code = ANY(%s) "
        # 行尾多了「（譯名：…）」的教練列，爬蟲當成敘事列存（phase='note'、沒有年份）。
        "AND (phase = 'coach' OR (phase = 'note' AND pos ~ '教練（' AND raw_text ~ '（譯名：[^）]*）\\s*$'))",
        ([c for c in (*FRANCHISE_MAP, fc) if franchise_of(c) == fc],),
    )
    rows = _dicts(cur)
    people = roster(rows, staff_championships.champion_staff(cur, fc, year), year)
    for p in people:
        p["coach_page"] = p["player_id"] is None and has_coach_page(cur, p["name"])
    return {"code": code, "season": year, "items": people,
            "as_of": max((r["updated_at"].date() for r in rows), default=None)}
