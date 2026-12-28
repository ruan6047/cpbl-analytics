"""個人經歷（``cpbl.person_history``）的讀取端判斷：任期起訖、職稱、層級，與某隊某年的教練團（#472；唯讀）。

球隊頁、教練頁、球員頁都走這裡，⛔ 不要在各頁另寫一份。資料庫欄位是爬蟲一次抓取的解析結果，
有兩種已知缺漏，一律用同一列的原文 ``raw_text`` 在讀取時補回，不改資料庫：

- 結束日沒重寫年份（「2016年01月～02月」）時 ``to_year`` 是空的，和真的仍在任（「2024年～」）分不出來。
- 「兼任跑壘教練」的「兼」被清掉，存成「任跑壘教練」。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from cpbl import farm_championships, head_managers
from cpbl.api import staff_championships
from cpbl.api.helpers import _dicts
from cpbl.franchises import FRANCHISE_MAP, franchise_of

STAFF_FROM_YEAR = 2018  # 球隊頁歷年教練團的範圍下限（#472 卡面）


def _plain(raw_text: str) -> str:
    """去掉 wiki 連結與粗體標記。"""
    return re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", raw_text).replace("'''", "")


_YEAR = r"(\d{4})(?=\D|$|\d{2}月)"  # 有的原文漏寫「年」：「201501月」
_ONGOING = re.compile("迄今|至今|現在|目前")


def _read_range(text: str) -> tuple[int | None, int | None, bool] | None:
    """「起～訖」→（起, 訖, 仍在任）。分隔符要緊鄰日期：「小聯盟～大聯盟，2004年」的波浪號隔的是層級。"""
    sep = "~〜" if re.search("[~〜]", text) else "—―–−-"
    m = (re.search(rf"(?<!\d)(\d{{4}})[^,;、。{sep}]*[{sep}]+", text)
         or re.search(rf"()[{sep}]+(?=\d)", text))
    if m is None:
        return None
    end = re.split("[,;、。]", text[m.end():])[0]  # 標點之後是附註（背號、兼職說明…），不參與判斷
    year = re.match(_YEAR, end)
    return int(m[1]) if m[1] else None, int(year[1]) if year else None, not end or bool(_ONGOING.match(end))


def _read_single(text: str) -> tuple[int | None, int | None, bool] | None:
    """沒有分隔符的單一日期＝只有那一年；寫「2024年起」才是仍在任。"""
    m = re.search(rf"(?:^|,){_YEAR}年?", text)
    return m and (int(m[1]), None, bool(re.match("起|以來", text[m.end():]) or _ONGOING.match(text[m.end():])))


def _tenure(raw_text: str) -> tuple[str | None, tuple[int | None, int | None, bool] | None]:
    """（任期括號原文, 讀到的起訖）。有多個括號時取最後一個寫著任期的，和爬蟲存檔的起始年同一段。"""
    groups = re.findall(r"[（(]([^（）()]*)[）)]", _plain(raw_text))[::-1]
    for read in (_read_range, _read_single):
        for g in groups:
            # 全形轉半形、去掉空白後才判斷；顯示仍用原文。
            if found := read(re.sub(r"\s", "", unicodedata.normalize("NFKC", g))):
                return g.strip(), found
    return next((g.strip() for g in groups if re.search(r"\d{4}", g)), None), None


def period(raw_text: str) -> str | None:
    """任期原文，例如「2024年03月～12月」；原文沒寫日期就是 ``None``。"""
    return _tenure(raw_text)[0]


def tenure_years(raw_text: str, from_year: int | None, to_year: int | None) -> tuple[int | None, int | None]:
    """任期（起, 訖）；訖為 ``None``＝仍在任。資料庫已有結束年就照用。

    仍在任要有原文依據：分隔符右側沒有內容，或寫明「迄今」之類。右側只寫月日＝和起始同一年；
    ⛔ 右側有內容但認不出日期時也只算到起始年，那是原文唯一能證明的年份。"""
    if to_year is not None:
        return from_year, to_year
    start, end, ongoing = _tenure(raw_text)[1] or (None, None, False)
    start = start or from_year or end
    return start, end or (None if ongoing else start)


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


def _staff_names(staff: Mapping[str, Any]) -> set[str]:
    return {staff_championships.norm_name(n) for n in (staff["name"], *(staff.get("aliases") or []))}


def _same_person(person: Mapping[str, Any], staff: Mapping[str, Any]) -> bool:
    """冠軍隊名單的一筆是不是經歷裡的這個人。

    兩邊都有 ID（待查列用候選 ID）就比 ID。冠軍列有 ID 而經歷待查又沒有候選，⛔ 不當成同一人，否則已知是誰的
    成員會被擋掉。其餘比姓名；沒有 ID 又非待查的經歷是「球員表沒有這個人」，身分沒有疑問，所以比姓名。"""
    if staff["player_id"] and (person["_id"] or person["needs_review"]):
        return person["_id"] == staff["player_id"]
    return not person["_names"].isdisjoint(_staff_names(staff))


def _with_page_owner(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """改名的人（陳彥夆→陳雁風），爬蟲用新舊姓名把同一個條目各存一份，只有一份對得到球員 ID。

    整份經歷（``page``）逐字相同才歸給那個 ID；⛔ 只有幾列相同不算，同隊同職稱的兩個人也會那樣。"""
    rows = list(rows)
    owners: dict[str, set[str]] = {}
    for r in rows:
        if r["player_id"] and not r["needs_review"]:
            owners.setdefault(r["page"], set()).add(r["player_id"])
    out = []
    for r in rows:
        ids = owners.get(r["page"], set())
        copy = r["player_id"] is None and not r["needs_review"] and len(ids) == 1
        out.append({**r, "copy": copy, "player_id": next(iter(ids)) if copy else r["player_id"]})
    return out


def roster(rows: Iterable[Mapping[str, Any]], champion_staff: Iterable[Mapping[str, Any]],
           year: int) -> list[dict[str, Any]]:
    """該年任何時間在任的人，一人一筆。``champion_staff`` 是人工整理的冠軍隊名單，只補經歷裡沒有的人。

    同一人的判準是球員 ID，沒有 ID 才用姓名；待查的列 ⛔ 不和非待查的列併成一人。
    仍在任的任期只算到資料抓取那一年：⛔ 不拿 2026 年抓的「2024年～」證明 2027 年還在任。"""
    rows = _with_page_owner(rows)
    people: dict[tuple[Any, ...], dict[str, Any]] = {}
    for r in sorted(rows, key=lambda r: (r["copy"], r["id"])):
        start, end = tenure_years(r["raw_text"], r["from_year"], r["to_year"])
        if start is None or not start <= year <= (end if end is not None else r["updated_at"].year):
            continue
        # 行尾帶譯名的列，存檔職稱連任期一起存進去了。
        role = title(r["raw_text"], r["pos"].split("（")[0] if r["pos"] and r["phase"] == "note" else r["pos"])
        name = staff_championships.norm_name(r["name"])
        person = people.setdefault((r["needs_review"], r["player_id"] or name), {
            "name": r["name"], "needs_review": r["needs_review"],
            "player_id": None if r["needs_review"] else r["player_id"], "roles": [],
            "_id": r["player_id"], "_names": set()})  # 底線開頭的只供補人比對，回傳前拿掉
        person["_names"].add(name)
        entry = {"title": role, "level": level(role), "period": period(r["raw_text"]), "_from": start}
        if entry not in person["roles"]:
            person["roles"].append(entry)
    for p in people.values():
        p["roles"].sort(key=lambda role: role.pop("_from"))
    out = list(people.values())
    for s in champion_staff:
        if not any(_same_person(p, s) for p in out):
            out.append({
                "name": s["name"], "needs_review": False, "player_id": s["player_id"],
                "roles": [{"title": s.get("title"), "level": None if s["level"] == "未分層" else s["level"], "period": None}],
                "_id": s["player_id"], "_names": _staff_names(s)})
    for p in out:
        del p["_id"], p["_names"]
    return sorted(out, key=_rank)


def past_staff(cur, code: str, year: int) -> dict[str, Any] | None:
    """某現役球團某年的教練團（不讀 ``cpbl.team_year_staff`` 表）；``code`` 不是現役隊碼回 ``None``。

    沒有球員頁、教練頁也沒有內容的人，``coach_page`` 為 false（前端不連結）。"""
    if cur.execute("SELECT 1 FROM cpbl.team_dim WHERE team_code = %s AND active", (code,)).fetchone() is None:
        return None
    fc = franchise_of(code)
    cur.execute(
        "WITH staff AS (SELECT id, name, player_id, phase, pos, raw_text, from_year, to_year, needs_review, updated_at "
        "FROM cpbl.person_history "
        "WHERE league = '中華職棒' AND team_code = ANY(%s) "
        # 行尾多了「（譯名：…）」的教練列，爬蟲當成敘事列存（phase='note'、沒有年份）。
        "AND (phase = 'coach' OR (phase = 'note' AND pos ~ '教練（' AND raw_text ~ '（譯名：[^）]*）\\s*$'))) "
        "SELECT staff.*, page FROM staff JOIN ("
        "  SELECT name, md5(string_agg(raw_text, chr(10) ORDER BY raw_text)) AS page FROM cpbl.person_history "
        "  WHERE name IN (SELECT name FROM staff) GROUP BY name) p USING (name)",
        ([c for c in (*FRANCHISE_MAP, fc) if franchise_of(c) == fc],),
    )
    rows = _dicts(cur)
    people = roster(rows, staff_championships.champion_staff(cur, fc, year), year)
    for p in people:
        p["coach_page"] = p["player_id"] is None and has_coach_page(cur, p["name"])
    return {"code": code, "season": year, "items": people,
            "as_of": max((r["updated_at"].date() for r in rows), default=None)}
