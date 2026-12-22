"""Recompute product splits with a pinned career anchor and without replacing other kinds.

重算後少了既有的鍵，原則上整個賽別不寫。唯一的例外是「有更正的場次」解釋得了的鍵（#478）：
場次改期、換球場、主客隊更正、投手角色更正或逐打席更正，會讓某球員的某個分項不再有任何一場支撐。
判斷要靠上次成功時記下的逐場值；沒有那份記憶（第一次執行、舊格式）就一律不放行。
"""

from datetime import date

from psycopg import sql

from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn
from cpbl.ingest import splits_calc
from cpbl.ingest.vps_derived import _digest, _finish, _need, _still_current, _transaction

KEYS = {
    "batting_splits": ("acnt","item_group_code","item_index","item_name"),
    "pitching_splits": ("acnt","item_group_code","item_index","item_name"),
    "batting_vs_team": ("acnt","fight_team_code"),
    "pitching_vs_team": ("acnt","fight_team_code"),
}
CAREER = 9999
MEMORY = 2  # ledger 內每個賽別記憶的格式版本；1 是單一指紋字串，沒有逐場值
# 各種更正能影響的分項群（代碼見 splits_calc._META）。月份與球場另外核對是不是更正前的那一個。
MONTH = {"batting": "8", "pitching": "9"}
VENUE = {"batting": "9", "pitching": "10"}
ROLE = {"batting": "3", "pitching": "4"}
ROLE_ITEMS = {"batting": set(splits_calc.ROLE_VS.values()), "pitching": set(splits_calc._ROLE_META)}
PLAY_GROUPS = {"batting": {"3","4","5","6","7","10"}, "pitching": {"3","5","6","7","8"}}
SPLIT_COLUMNS = {"batting": tuple(splits_calc._BSCB_COLS), "pitching": tuple(splits_calc._PSCB_COLS)}


def career_base_fingerprint(c):
    result={}
    for side in ("batting","pitching"):
        name=side+"_splits_career_base"
        query=sql.SQL("""SELECT to_jsonb(b) FROM {table} b WHERE kind_code IN ('A','D')
                         ORDER BY kind_code,acnt,item_group_code,item_index,item_name""").format(
            table=sql.Identifier("cpbl",name))
        rows=[row[0] for row in c.execute(query).fetchall()]
        _need({row["kind_code"] for row in rows}=={"A","D"},"derived_splits_career_base_absent")
        result[side]=rows
    return _digest(result)


def read_counts(c,year,kinds):
    """各鍵的計數欄；``year=None`` 讀生涯基底。NULL 視為 0，投球局數一律換成總出局數。"""
    result={}
    for side,cols in SPLIT_COLUMNS.items():
        def value(col):
            field=sql.SQL("COALESCE({},0)").format(sql.Identifier(col))
            if year is not None and col=="inning_pitched_div3":  # 主表拆成整數局與餘出局；基底已是總出局數
                return sql.SQL("COALESCE(inning_pitched_cnt,0)*3+{}").format(field)
            return field
        query=sql.SQL("""SELECT kind_code,acnt,item_group_code,item_index,item_name,{values} FROM {table}
                         WHERE kind_code=ANY(%s)""").format(
            values=sql.SQL(",").join(map(value,cols)),
            table=sql.Identifier("cpbl",side+("_splits_career_base" if year is None else "_splits")))
        params=[list(kinds)]
        if year is not None:
            query,params=query+sql.SQL(" AND year=%s"),[*params,year]
        result[side]={tuple(row[:5]):tuple(row[5:]) for row in c.execute(query,params).fetchall()}
    return result


def career_base_rolled(base,season,career):
    """現有生涯列必須等於「基底」（剛結轉、本季還沒有列）或「基底＋當年當季列」。

    兩者都不是，代表基底停在更早的球季：此時重算會讓中間那一季從生涯消失，而且不報錯。
    """
    for side in SPLIT_COLUMNS:
        if career[side]==base[side]:
            continue
        combined=dict(base[side])
        for key,row in season[side].items():
            combined[key]=tuple(map(sum,zip(combined[key],row,strict=True))) if key in combined else row
        if career[side]!=combined:
            return False
    return True


def _coverage(c,year,kind):
    done=completed_games_sql_with_evidence("g")
    rows=c.execute(f"""
        SELECT g.game_sno,
               (SELECT jsonb_agg(to_jsonb(b)-'updated_at' ORDER BY hitter_acnt) FROM cpbl.batting_gamelog b
                 WHERE (b.year,b.kind_code,b.game_sno)=(g.year,g.kind_code,g.game_sno)
                 HAVING bool_and(b.plate_appearances IS NOT NULL AND b.hits IS NOT NULL AND b.home_runs IS NOT NULL
                         AND b.total_bases IS NOT NULL AND b.bb IS NOT NULL AND b.so IS NOT NULL)),
               (SELECT jsonb_agg(to_jsonb(p)-'updated_at' ORDER BY pitcher_acnt) FROM cpbl.pitching_gamelog p
                 WHERE (p.year,p.kind_code,p.game_sno)=(g.year,g.kind_code,g.game_sno)
                 HAVING bool_and(p.plate_appearances IS NOT NULL AND p.inning_pitched_cnt IS NOT NULL
                         AND p.inning_pitched_div3 IS NOT NULL AND p.earned_runs IS NOT NULL AND p.so IS NOT NULL)),
               (SELECT r.source_version FROM cpbl.game_recap_builds pb
                 JOIN cpbl.game_recap_source_revisions pr ON pr.id=pb.livelog_revision_id AND pr.source_kind='livelog'
                 JOIN LATERAL (
                   SELECT detail,source_version FROM cpbl.game_source_revisions
                   WHERE (year,kind_code,game_sno)=(g.year,g.kind_code,g.game_sno)
                      AND source='livelog' AND outcome='available'
                   ORDER BY last_seen_at DESC,id DESC LIMIT 1
                 ) r ON r.detail->>'livelog_manifest_sha256'=pr.source_sha256
                    AND r.detail->>'livelog_residual_rows'='0'
                 WHERE (pb.year,pb.kind_code,pb.game_sno)=(g.year,g.kind_code,g.game_sno)
                   AND pb.state='published'
                 LIMIT 1)
          FROM cpbl.games g WHERE g.year=%s AND g.kind_code=%s AND {done}
         ORDER BY g.game_sno
         """,(year,kind)).fetchall()
    _need(bool(rows) and len({row[0] for row in rows})==len(rows)
          and all(bat and pit and source for _,bat,pit,source in rows),"derived_splits_canonical_coverage")
    return rows


def _keys(c,table,year,kind):
    identities=sql.SQL(",").join(map(sql.Identifier,KEYS[table]))
    query=sql.SQL("SELECT {keys} FROM {table} WHERE year=%s AND kind_code=%s").format(
        keys=identities,table=sql.Identifier("cpbl",table))
    return set(c.execute(query,(year,kind)).fetchall())


def _games(c,year,kind,observed):
    """每場的更正依據：[日期, 球場, 主隊, 客隊, 打者列數, 投手列數, 投手角色指紋, 逐打席來源]。"""
    schedule={row[0]:[row[1].isoformat(),*row[2:]] for row in c.execute(
        """SELECT game_sno,game_date,venue,home_team_code,away_team_code FROM cpbl.games
            WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)""",(year,kind,[row[0] for row in observed])).fetchall()}
    return {str(sno):[*schedule[sno],len(bat),len(pit),
                      _digest(sorted([row["pitcher_acnt"],row["role_type"]] for row in pit))[:16],source[:16]]
            for sno,bat,pit,source in observed}


def _corrections(c,year,kind,before,after):
    """上次成功後有更正的場次與更正種類；任何一場的逐場列變少就不承認任何更正（回空）。"""
    current={str(row[0]):[row[1].isoformat(),*row[2:]] for row in c.execute(
        """SELECT g.game_sno,g.game_date,g.venue,g.home_team_code,g.away_team_code,
                  (SELECT count(*) FROM cpbl.batting_gamelog b
                    WHERE (b.year,b.kind_code,b.game_sno)=(g.year,g.kind_code,g.game_sno)),
                  (SELECT count(*) FROM cpbl.pitching_gamelog p
                    WHERE (p.year,p.kind_code,p.game_sno)=(g.year,g.kind_code,g.game_sno)),
                  g.game_date>CURRENT_DATE
             FROM cpbl.games g WHERE g.year=%s AND g.kind_code=%s AND g.game_sno=ANY(%s)""",
        (year,kind,[int(name) for name in before])).fetchall()}
    result={}
    for name,old in before.items():
        now=current.get(name)
        if now is None or now[4]<old[4] or now[5]<old[5]:
            return {}
        changed={label for label,index in (("date",0),("venue",1),("home",2),("away",3)) if now[index]!=old[index]}
        if now[6]:
            # 延到未來的場次整場不計（重算只取今天以前）；日期沒變卻不計，就不是更正。
            changed=changed|{"postponed"} if "date" in changed else set()
        elif name in after:
            changed|={label for label,index in (("role",6),("plays",7)) if after[name][index]!=old[index]}
        else:
            changed=set()
        if changed:
            result[int(name)]=(old,changed)
    return result


def _explained(table,key,old,changed):
    """這一場的更正能不能解釋 ``key`` 消失；球員有沒有出賽由呼叫端先核對。"""
    side,_,measure=table.partition("_")
    if measure=="vs_team":
        return bool(changed & {"postponed","home","away"}) and key[1] in old[2:4]
    group,item=key[1],key[3]
    if group==MONTH[side]:
        return "date" in changed and item==splits_calc._month_of(date.fromisoformat(old[0]))
    if group==VENUE[side]:
        return bool(changed & {"postponed","venue"}) and item==splits_calc._venue(old[1])
    if "postponed" in changed:
        return True
    if group=="1":
        return bool(changed & {"home","away"})
    if group==ROLE[side] and item in ROLE_ITEMS[side] and "role" in changed:
        return True
    return "plays" in changed and group in PLAY_GROUPS[side]


def _release(c,year,kind,lost,before,after):
    """每個消失的鍵都要對到一場更正，而且該球員在那一場仍有逐場列；有一個對不到就整批不放行。"""
    corrections=_corrections(c,year,kind,before,after) if before else {}
    players={(side,sno,acnt) for side,player in (("batting","hitter_acnt"),("pitching","pitcher_acnt"))
             for sno,acnt in c.execute(
                 sql.SQL("SELECT game_sno,{player} FROM {table} WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)").format(
                     player=sql.Identifier(player),table=sql.Identifier("cpbl",side+"_gamelog")),
                 (year,kind,list(corrections))).fetchall()}
    used=set()
    for table,key in lost:
        games={sno for sno,(old,changed) in corrections.items()
               if (table.partition("_")[0],sno,key[0]) in players and _explained(table,key,old,changed)}
        _need(bool(games),"derived_splits_output_key_regression")
        used|=games
    return {"keys":len(lost),"games":sorted(used)}


def execute(run,year,kinds,anchor,previous,expiry):
    output={}
    for kind in kinds:
        try:
            _still_current(expiry)
            item=_rebuild(run,year,kind,anchor,previous.get(kind),expiry)
        except ValueError as error:
            if run.retain_lock:
                raise
            # 交易已回滾，舊值留著；另一個賽別照常處理。
            item={"state":"pending","reason":str(error)}
        if item is not None:
            output[kind]=item
            run.detail["splits_results"]=output
    return output


def _rebuild(run,year,kind,anchor,memory,expiry):
    """重算一個賽別；內容沒變回 ``None``。"""
    with conn() as c:
        _transaction(c)
        _need(career_base_fingerprint(c)==anchor,"derived_splits_career_base_changed")
        observed=_coverage(c,year,kind)
        games=_games(c,year,kind,observed)
        basis={"version":MEMORY,"digest":_digest({"games":observed,"anchor":anchor}),"games":games}
        if memory==basis:
            return None
        _need(career_base_rolled(*(read_counts(c,y,(kind,)) for y in (None,year,CAREER))),
              "derived_splits_career_base_not_rolled")
        checked=[(table,y) for table in KEYS for y in ((year,CAREER) if table.endswith("_splits") else (year,))]
        saved={(table,y):_keys(c,table,y,kind) for table,y in checked}
        with splits_calc.scoped_transaction(c):
            seasonal=splits_calc.build_splits(year,(kind,))
            career=splits_calc.build_career(year,(kind,),scoped=True)
        lost=[(table,key) for (table,y),before in saved.items() for key in before-_keys(c,table,y,kind)]
        result={"state":"verified","basis":basis,"season":seasonal,"career":career}
        if lost:
            known=memory["games"] if isinstance(memory,dict) and memory.get("version")==MEMORY else {}
            result["released"]=_release(c,year,kind,lost,known,games)
        _still_current(expiry)
        _finish(run,c)
        return result
