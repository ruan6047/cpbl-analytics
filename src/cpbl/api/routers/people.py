"""個人頁（無 acnt 身分）：純教練 / 裁判（UX-7C，Person Hub 甲案雙軌）。

有 acnt 的人走 /players/{id}（canonical 不動）；本 router 服務無 acnt 個體，
以「kind + 中文名」定址（kind 隔離同名；教練 ~25、裁判 ~30，規模可控）。
裁判記分卡沿 umpires router 的固定規則帶與剔除規則（單一事實來源：常數共用）。
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from cpbl import farm_championships
from cpbl.api import staff_championships
from cpbl.api.helpers import _dicts
from cpbl.api.routers.umpires import _CALLED, HALF_W, Z_BOT, Z_TOP
from cpbl.api.rows import _MANAGER_ERAS_SQL
from cpbl.api.season import current_season
from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn

router = APIRouter()

# 完成場判準（證據感知）：外層 games 的別名是 `g`，限定詞是正確性要求——
# 相關子查詢內未限定的欄名會解析到證據表自身而使 EXISTS 恆真。
_DONE_G = completed_games_sql_with_evidence("g")


@router.get("/api/v1/people/coach/{name}")
def coach_profile(name: str) -> dict:
    """教練個人資料：歷年職務（coaches）＋總教練 era 戰績（managers）。
    若名字唯一對應到球員 acnt，附 player_id 供前端連回球員頁（多對應＝歧義，不附）。"""
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            "SELECT c.year, c.team_code, t.short AS team_name, c.pos, c.uniform_no "
            "FROM cpbl.coaches c LEFT JOIN cpbl.team_dim t ON t.team_code = c.team_code "
            "WHERE c.name = %s ORDER BY c.year DESC, c.team_code",
            (name,),
        )
        roles = _dicts(cur)
        cur.execute(_MANAGER_ERAS_SQL, (name,))
        manager_eras = _dicts(cur)
        cur.execute(
            "SELECT phase, league, team_raw, team_code, pos, from_year, to_year, needs_review "
            "FROM cpbl.person_history "
            "WHERE name = %s AND phase != 'note' "
            "ORDER BY from_year DESC NULLS LAST, to_year DESC NULLS LAST, id DESC",
            (name,),
        )
        history = _dicts(cur)
        # 同名守門：唯一對應才附 player_id（嚴禁腦補歸戶）
        cur.execute("SELECT id FROM cpbl.players WHERE name = %s", (name,))
        ids = [r[0] for r in cur.fetchall()]
        staff_champs = staff_championships.fetch_for_coach(cur, name)
    # 二軍總冠軍（#471）：只讀資料檔、不佔用上面的連線；故障只讓本欄回 None（見 coach_field）
    farm_champs = farm_championships.coach_field(name)
    return {
        "name": name,
        "roles": roles,
        "manager_eras": manager_eras,
        "history": history,
        "player_id": ids[0] if len(ids) == 1 else None,
        "player_ambiguous": len(ids) > 1,
        # 教練團奪冠（#470）：與總教練戰績（manager_eras）分開
        "staff_championships": staff_champs,
        # 二軍總冠軍（#471）：以二軍冠軍隊總教練身分奪冠的年份，與一軍 manager_eras 分開
        "farm_championships": farm_champs,
    }


@router.get("/api/v1/people/umpire/{name}")
def umpire_profile(name: str, season: int = Query(default_factory=current_season),
                   kind_code: str = Query("A")) -> dict:
    """裁判個人頁：各崗位執法場次＋主審好壞球判決**分布**（僅 TrackMan 場，描述性）＋近期主審場列表。

    ⚠️ NO-GO 邊界（§5.12）：**只回中性分布**（tracked_games 覆蓋、called、好/壞球計數），
    **不回**準確率、誤判計數或方向性評判。樣本誠實：tracked_games 隨分布回傳供前端揭露。"""
    with conn() as c:
        cur = c.cursor()
        # 各崗位執法場次（全季、不限 TrackMan）
        cur.execute(
            """
            SELECT count(*) FILTER (WHERE head_umpire = %(n)s)  AS head,
                   count(*) FILTER (WHERE first_umpire = %(n)s)  AS first,
                   count(*) FILTER (WHERE second_umpire = %(n)s) AS second,
                   count(*) FILTER (WHERE third_umpire = %(n)s)  AS third,
                   count(*) FILTER (WHERE left_umpire = %(n)s OR right_umpire = %(n)s) AS lines
            FROM cpbl.game_detail d
            JOIN cpbl.games g ON g.year = d.year AND g.kind_code = d.kind_code
                             AND g.game_sno = d.game_sno
            WHERE d.year = %(season)s AND d.kind_code = %(kind)s
            """,
            {"n": name, "season": season, "kind": kind_code},
        )
        positions = _dicts(cur)[0]
        # 主審好壞球判決分布（描述性，沿 umpires router 母體/追蹤異常剔除規則）：
        # 只算中性計數（覆蓋、called、好/壞球），不算對錯／準確率（§5.12 NO-GO）。
        cur.execute(
            f"""
            WITH called AS ({_CALLED}),
            judged AS (
              SELECT c2.*
              FROM called c2
              JOIN cpbl.game_detail d ON d.year = %(season)s AND d.kind_code = %(kind)s
                                     AND d.game_sno = c2.game_sno
              WHERE d.head_umpire = %(n)s
                AND NOT (c2.called_strike AND NOT c2.in_zone
                         AND (abs(c2.side) > %(hw)s + 0.5
                              OR c2.height < %(zb)s - 0.5 OR c2.height > %(zt)s + 0.5)))
            SELECT count(DISTINCT game_sno) AS tracked_games,
                   count(*) AS called,
                   count(*) FILTER (WHERE called_strike) AS called_strikes,
                   count(*) FILTER (WHERE NOT called_strike) AS called_balls
            FROM judged
            """,
            {"n": name, "season": season, "kind": kind_code,
             "hw": HALF_W, "zb": Z_BOT, "zt": Z_TOP},
        )
        distribution = _dicts(cur)[0]
        # 近期主審場（含比分；有無 TrackMan 由前端以 called>0 判斷 → 這裡直接附 called 數）
        # ⚠️ 完成場判準走 canonical helper：這裡是 `ORDER BY game_date DESC LIMIT 15`，
        # 手寫的 `score > 0` 既漏掉 0:0 真和局、又缺日期界線（帶中止比分的未來日保留賽
        # 會直接佔第一名，而非被稀釋進彙總）。
        cur.execute(
            f"""
            SELECT g.game_sno, g.game_date, g.venue,
                   g.away_team_name, g.away_team_code, g.away_score,
                   g.home_team_name, g.home_team_code, g.home_score,
                   (SELECT count(*) FROM cpbl.pitch_tracking t
                     WHERE t.year = g.year AND t.kind_code = g.kind_code
                       AND t.game_sno = g.game_sno
                       AND t.pitch_call IN ('StrikeCalled','BallCalled')) AS called
            FROM cpbl.game_detail d
            JOIN cpbl.games g ON g.year = d.year AND g.kind_code = d.kind_code
                             AND g.game_sno = d.game_sno
            WHERE d.year = %(season)s AND d.kind_code = %(kind)s AND d.head_umpire = %(n)s
              AND {_DONE_G}
            ORDER BY g.game_date DESC LIMIT 15
            """,
            {"n": name, "season": season, "kind": kind_code},
        )
        recent = _dicts(cur)
    return {"name": name, "season": season, "positions": positions,
            "distribution": distribution, "recent_games": recent}
