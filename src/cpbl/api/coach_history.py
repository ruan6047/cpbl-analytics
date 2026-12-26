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

STAFF_FROM_YEAR = 2018  # 球隊頁歷年教練團的範圍下限（#472 卡面）

# 任期只認「日期～日期」本身：結束日必須緊接分隔符，後面的附註（背號、兼職說明…）不參與判斷。
_START = r"(?<!\d)(?P<start>\d{4})年?(?:\d{1,2}[月日]?底?)*"
_END = r"(?P<end>\d{4})(?=\D|$|\d{2}月)|(?P<same_year>年?\d{1,2}[月日]|年底)"  # 只寫月、日＝和起始同一年
_SEP = r"\s*[～~—–-]\s*"
_RANGE = re.compile(rf"{_START}{_SEP}(?:{_END})?|{_SEP}(?:{_END.replace('?P<', '?P<only_')})")
_POINT = re.compile(rf"(?:^|[，,])\s*{_START}(?=\s*(?:$|[，,。；;、]))")  # 沒有分隔符的單一日期


def _plain(raw_text: str) -> str:
    """去掉 wiki 連結與粗體標記。"""
    return re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", raw_text).replace("'''", "")


def _tenure(raw_text: str) -> tuple[str | None, re.Match[str] | None]:
    """（任期括號內文, 日期比對結果）。一列可有多個括號，取寫著任期日期的那一個；

    都不是「日期～日期」或單一日期時（「2010年季末」），內文取最後一個寫有年份的括號，不拿來判斷起訖。"""
    groups = re.findall(r"[（(]([^（）()]*)[）)]", _plain(raw_text))
    for pattern in (_RANGE, _POINT):
        for g in groups:
            if m := pattern.search(g):
                return g.strip(), m
    return next((g.strip() for g in reversed(groups) if re.search(r"\d{4}", g)), None), None


def period(raw_text: str) -> str | None:
    """任期原文，例如「2024年03月～12月」；原文沒寫日期就是 ``None``。"""
    return _tenure(raw_text)[0]


def tenure_years(raw_text: str, from_year: int | None, to_year: int | None) -> tuple[int | None, int | None]:
    """任期（起, 訖）；訖為 ``None``＝原文沒有結束日（仍在任）。資料庫已有結束年就照用。"""
    m = _tenure(raw_text)[1]
    if to_year is not None or m is None:
        return from_year, to_year
    d = m.groupdict()
    end = d.get("end") or d.get("only_end")
    start = int(d["start"]) if d["start"] else from_year or (int(end) if end else None)
    if end:
        return start, int(end)
    same_year = m.re is _POINT or d.get("same_year") or d.get("only_same_year")
    return start, start if same_year else None


def title(raw_text: str, pos: str | None) -> str | None:
    """職稱原文：存檔值開頭的「兼」被清掉時，原文確實寫「兼任…」才補回。``pos`` 可為空。"""
    return f"兼{pos}" if pos and pos.startswith("任") and f"兼{pos}" in _plain(raw_text) else pos


def level(title_text: str | None) -> str | None:
    """職稱裡寫明的層級；兩個都寫是「一二軍」，沒寫就是 ``None``，⛔ 不推測成一軍。"""
    text = title_text or ""
    farm = "二軍" in text
    # 「一二軍」「一、二軍」也算寫了一軍；「統一二軍」的「一」是隊名。
    first = "一軍" in text or re.search(r"(?<!統)一[、，,／/及和與]?二軍", text) is not None
    return "一二軍" if first and farm else "二軍" if farm else "一軍" if first else None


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


def _same_person(person: Mapping[str, Any], staff: Mapping[str, Any]) -> bool:
    """冠軍隊名單的一筆是不是名單上的這個人：兩邊都有球員 ID 就比 ID，否則才比姓名（含別名）。"""
    if person["player_id"] and staff["player_id"]:
        return person["player_id"] == staff["player_id"]
    norm = staff_championships.norm_name
    return norm(person["name"]) in {norm(n) for n in (staff["name"], *(staff.get("aliases") or []))}


def roster(rows: Iterable[Mapping[str, Any]], champion_staff: Iterable[Mapping[str, Any]],
           year: int) -> list[dict[str, Any]]:
    """該年任何時間在任的人，一人一筆。``champion_staff`` 是人工整理的冠軍隊名單，只補經歷裡沒有的人。

    同一人的判準是已確認的球員 ID；沒有 ID 或待查的列才用姓名，且 ⛔ 不併進同名但已確認 ID 的人。
    仍在任的任期只算到資料抓取那一年：⛔ 不拿 2026 年抓的「2024年～」證明 2027 年還在任。"""
    people: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in sorted(rows, key=lambda r: r["id"]):
        start, end = tenure_years(r["raw_text"], r["from_year"], r["to_year"])
        if start is None or not start <= year <= (end if end is not None else r["updated_at"].year):
            continue
        # 行尾帶譯名的列，存檔職稱連任期一起存進去了。
        role = title(r["raw_text"], r["pos"].split("（")[0] if r["pos"] and r["phase"] == "note" else r["pos"])
        confirmed = None if r["needs_review"] else r["player_id"]
        key = (confirmed,) if confirmed else (staff_championships.norm_name(r["name"]), r["player_id"])
        person = people.setdefault(key, {
            "name": r["name"], "needs_review": r["needs_review"], "player_id": confirmed, "roles": []})
        person["roles"].append({"title": role, "level": level(role), "period": period(r["raw_text"]), "_from": start})
    for p in people.values():
        p["roles"].sort(key=lambda role: role.pop("_from"))
    out = list(people.values())
    for s in champion_staff:
        if not any(_same_person(p, s) for p in out):
            out.append({
                "name": s["name"], "needs_review": False, "player_id": s["player_id"],
                "roles": [{"title": s.get("title"), "level": None if s["level"] == "未分層" else s["level"], "period": None}]})
    return sorted(out, key=_rank)


def past_staff(cur, code: str, year: int) -> dict[str, Any] | None:
    """某現役球團某年的教練團（不讀 ``cpbl.team_year_staff`` 表）；``code`` 不是現役隊碼回 ``None``。

    沒有球員頁、教練頁也沒有內容的人，``coach_page`` 為 false（前端不連結）。"""
    if cur.execute("SELECT 1 FROM cpbl.team_dim WHERE team_code = %s AND active", (code,)).fetchone() is None:
        return None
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
