"""教練團奪冠紀錄（#470；唯讀）。

資料來源是 repo 內版本化資料檔 ``resources/championship_staff.v1.json``：一次性人工查
兩個維基原文後直接編輯而成（需求方 #470 裁定：查證不寫程序；要補新冠軍年時人工直接改
這份檔，不重跑任何產生器；不進每日鏈、不寫 DB）。本模組只做載入、結構驗證、以正式庫
冠軍表過濾年份與讀取時歸戶。

刻意設計（⛔ 不得推出別的結論）：

- **不併入個人冠軍次數**：教練團奪冠是獨立欄位，``championship_members`` 與紀錄頁
  個人冠軍榜的計法（球員＋總教練）不受影響（需求方 #470 第 4 題）。
- **年份以正式庫 ``cpbl.championships`` verified 為準**：資料檔的冠軍隊碼與該年
  verified 隊碼不同、或該年未 verified 時，該年整筆不回（不靠資料檔自證）。
- **歸戶只歸唯一同名**：資料列的姓名＋別名（同一套正規化）在 players 中只對到一位球員，
  才歸到該球員頁；唯一性檢查與比對用同一規則（審核 #470 Finding 3）。資料檔有人工明填
  ``player_id`` 時只以 id 歸，不再以姓名歸到別人。同名多人時不歸戶——嚴禁腦補歸戶。
- **每筆紀錄只落在一種個人頁**：歸到球員頁的列（唯一同名或明填 id），以姓名定址的教練頁
  不再回；教練頁只回沒有球員頁（0 人）或同名歧義（≥2 人）的列（D1；審核 #470 Finding 4）。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from cpbl.franchises import franchise_of

RESOURCE = Path(__file__).resolve().parent.parent / "resources" / "championship_staff.v1.json"

LEVELS = frozenset({"一軍", "二軍", "未分層", "巡迴"})
STATUSES = frozenset({"listed", "missing"})
SOURCE_SITES = frozenset({"twbsball", "zhwiki"})
SOURCE_LABELS = {"twbsball": "台灣棒球維基館", "zhwiki": "中文維基百科"}

# 姓名正規化：只去掉排版差異（全形／半形空白、各種間隔號），不做模糊比對。
# 同一字元類也以參數傳給 SQL 的 regexp_replace，讓唯一性檢查與比對用同一規則
# （⛔ 不得改用 \s 之類兩邊語意可能不同的簡寫）。
# 空白涵蓋前版 Python \s 的 Unicode 空白（逐字列出、不用範圍：PostgreSQL 的範圍
# 依定序而定，兩邊可能不同）。
NAME_NOISE_CLASS = (
    "[ \t\n\r\f\v\x1c\x1d\x1e\x1f\x85\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
    "・·．‧•･]"
)
_NAME_NOISE = re.compile(NAME_NOISE_CLASS)


def norm_name(name: str | None) -> str:
    return _NAME_NOISE.sub("", name or "")


@lru_cache(maxsize=1)
def load(path: str | None = None) -> dict[str, Any]:
    p = Path(path) if path else RESOURCE
    return json.loads(p.read_text(encoding="utf-8"))


def validate(data: dict[str, Any]) -> list[str]:
    """結構驗證；回傳錯誤訊息清單（空＝通過）。"""
    errs: list[str] = []
    for k in ("schema_version", "through_year", "generated_at", "generator", "note", "team_years"):
        if k not in data:
            errs.append(f"top-level missing {k}")
    years = [ty.get("year") for ty in data.get("team_years", [])]
    if len(years) != len(set(years)):
        errs.append("duplicate team_year")
    for ty in data.get("team_years", []):
        y = ty.get("year")
        if ty.get("status") not in STATUSES:
            errs.append(f"{y}: bad status {ty.get('status')!r}")
        if not ty.get("champion_team_code"):
            errs.append(f"{y}: missing champion_team_code")
        sites = {s.get("site") for s in ty.get("sources", [])}
        for s in ty.get("sources", []):
            if s.get("site") not in SOURCE_SITES or not str(s.get("url", "")).startswith("https://"):
                errs.append(f"{y}: bad source {s!r}")
        if ty.get("status") == "listed" and not ty.get("staff"):
            errs.append(f"{y}: listed without staff")
        if ty.get("status") == "missing" and ty.get("staff"):
            errs.append(f"{y}: missing with staff")
        seen: set[str] = set()
        for p in ty.get("staff", []):
            nm = norm_name(p.get("name"))
            if not nm:
                errs.append(f"{y}: staff without name")
            if nm in seen:
                errs.append(f"{y}: duplicate staff {nm}")
            seen.add(nm)
            if p.get("level") not in LEVELS:
                errs.append(f"{y} {nm}: bad level {p.get('level')!r}")
            src = p.get("sources") or []
            if not src and not p.get("supplement_urls"):
                errs.append(f"{y} {nm}: no source")
            for s in src:
                if s not in sites:
                    errs.append(f"{y} {nm}: source {s!r} not in team-year sources")
            if p.get("single_source") != (len(set(src)) == 1):
                errs.append(f"{y} {nm}: single_source inconsistent")
            for u in p.get("supplement_urls") or []:
                if not str(u).startswith("https://"):
                    errs.append(f"{y} {nm}: bad supplement url {u!r}")
    return errs


def _item(ty: dict[str, Any], p: dict[str, Any]) -> dict[str, Any]:
    by_site = {s["site"]: s for s in ty.get("sources", [])}
    sources = [{"site": s, "label": SOURCE_LABELS.get(s, s), "url": by_site[s]["url"]}
               for s in p.get("sources") or [] if s in by_site]
    sources += [{"site": "supplement", "label": "補充來源", "url": u}
                for u in p.get("supplement_urls") or []]
    return {
        "year": ty["year"],
        "team_code": ty["champion_team_code"],
        "team_name": ty.get("team_name"),
        "level": p["level"],
        "title": p.get("title"),
        "single_source": bool(p.get("single_source")),
        "sources": sources,
        "note": p.get("note"),
    }


def _collect(data: dict[str, Any], verified: dict[int, str], match) -> dict[str, Any] | None:
    items: list[dict[str, Any]] = []
    missing: list[int] = []
    for ty in data.get("team_years", []):
        y = ty.get("year")
        if verified.get(y) != ty.get("champion_team_code"):
            continue
        if ty.get("status") == "missing":
            missing.append(y)
            continue
        items += [_item(ty, p) for p in ty.get("staff", []) if match(p)]
    if not items:
        return None
    items.sort(key=lambda i: i["year"], reverse=True)
    return {"through_year": data.get("through_year"), "items": items,
            "missing_years": sorted(missing), "note": data.get("note")}


def _names(p: dict[str, Any]) -> set[str]:
    return {norm_name(n) for n in [p.get("name"), *(p.get("aliases") or [])] if n}


Owners = dict[str, set[str]]
"""正規化姓名 → players 中正規化後同名的球員 id 集合。"""


def _owner_ids(p: dict[str, Any], owners: Owners) -> set[str]:
    ids: set[str] = set()
    for n in _names(p):
        ids |= owners.get(n, set())
    return ids


def staff_for_player(data: dict[str, Any], verified: dict[int, str], player_id: str,
                     owners: Owners) -> dict[str, Any] | None:
    """球員頁：明填 id 相等，或資料列姓名＋別名在 players 只對到這一位球員。"""

    def match(p: dict[str, Any]) -> bool:
        if p.get("player_id"):
            return p["player_id"] == player_id
        return _owner_ids(p, owners) == {player_id}

    return _collect(data, verified, match)


def staff_for_name(data: dict[str, Any], verified: dict[int, str], name: str,
                   owners: Owners) -> dict[str, Any] | None:
    """教練頁（以姓名定址）：只回不屬於任何球員頁的列（無明填 id，且對到 0 或 ≥2 位球員）。"""
    key = norm_name(name)

    def match(p: dict[str, Any]) -> bool:
        if not key or key not in _names(p) or p.get("player_id"):
            return False
        return len(_owner_ids(p, owners)) != 1

    return _collect(data, verified, match)


# ---------------------------------------------------------------------------
# DB 讀取薄層（唯讀；API 只呼叫這兩支）
# ---------------------------------------------------------------------------

_VERIFIED_SQL = ("SELECT year, champion_team_code FROM cpbl.championships "
                 "WHERE verification_status = 'verified'")

# 以與 norm_name 相同的字元類正規化 players.name 後比對（參數化，不拼接）。
_OWNERS_SQL = ("SELECT id, regexp_replace(name, %s, '', 'g') FROM cpbl.players "
               "WHERE regexp_replace(name, %s, '', 'g') = ANY(%s)")


def _verified(cur) -> dict[int, str]:
    cur.execute(_VERIFIED_SQL)
    return {int(y): code for y, code in cur.fetchall()}


def _owners(cur, data: dict[str, Any], key: str) -> Owners:
    """只查與 key 同一資料列的姓名＋別名（候選列以外的姓名不影響歸戶）。"""
    names: set[str] = set()
    for ty in data.get("team_years", []):
        for p in ty.get("staff", []):
            ns = _names(p)
            if key and key in ns:
                names |= ns
    return _owners_of(cur, names)


def _owners_of(cur, names: set[str]) -> Owners:
    if not names:
        return {}
    cur.execute(_OWNERS_SQL, (NAME_NOISE_CLASS, NAME_NOISE_CLASS, sorted(names)))
    out: Owners = {}
    for pid, n in cur.fetchall():
        out.setdefault(n, set()).add(pid)
    return out


def fetch_for_player(cur, player_id: str) -> dict[str, Any] | None:
    cur.execute("SELECT name FROM cpbl.players WHERE id = %s", (player_id,))
    row = cur.fetchone()
    data = load()
    owners = _owners(cur, data, norm_name(row[0])) if row else {}
    return staff_for_player(data, _verified(cur), player_id, owners)


def fetch_for_coach(cur, name: str) -> dict[str, Any] | None:
    data = load()
    return staff_for_name(data, _verified(cur), name, _owners(cur, data, norm_name(name)))


def champion_staff(cur, franchise: str, year: int) -> list[dict[str, Any]]:
    """球隊頁（#472）：該球團該年奪冠時的教練團名單；不是（已確認的）冠軍就是空的。歸戶規則同球員頁。"""
    data = load()
    ty = next((t for t in data.get("team_years", []) if t.get("year") == year), None)
    if ty is None or franchise_of(ty["champion_team_code"]) != franchise \
            or _verified(cur).get(year) != ty["champion_team_code"]:
        return []
    staff = ty.get("staff", [])
    owners = _owners_of(cur, {n for p in staff for n in _names(p)})
    out = []
    for p in staff:
        ids = {p["player_id"]} if p.get("player_id") else _owner_ids(p, owners)
        out.append({**p, "player_id": next(iter(ids)) if len(ids) == 1 else None})
    return out
