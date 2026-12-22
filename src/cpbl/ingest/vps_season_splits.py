"""Recompute product splits with a pinned career anchor and without replacing other kinds.

重算後少了既有的鍵，原則上整個賽別不寫。唯一的例外是「有更正的場次」解釋得了的鍵（#478）：
場次改期、換球場、主客隊更正、投手角色更正或逐打席更正，會讓某球員的某個分項不再有任何一場支撐。
判斷靠上次成功時記下的「哪一場替哪位球員產生過哪些分項」：當時產生這個鍵的每一場，都要有自己的更正
說明為什麼不再產生它。沒有那份記憶（第一次執行、舊格式）、或記憶裡沒有任何一場產生過它，一律不放行。
"""

import base64
import json
import zlib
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
SIDES = {"batting": "bat", "pitching": "pit"}
# 分項群代碼見 splits_calc._META。主客、月份、球場與投手角色由逐場表得出，其餘由逐打席得出。
MONTH = {"batting": "8", "pitching": "9"}
VENUE = {"batting": "9", "pitching": "10"}
PLAY_GROUPS = {"batting": ("3","4","5","6","7","10"), "pitching": ("3","5","6","7","8")}
# 逐打席分項在記憶裡是位元；順序一變，舊記憶的位元就對不上，所以目錄的指紋是格式版本的一部分。
PLAY_BITS = {side: {(group,item): 1<<at for at,(group,item) in enumerate(
                (group,item) for group in groups for item in splits_calc._META[SIDES[side]][group])}
             for side,groups in PLAY_GROUPS.items()}
MEMORY = "3-"+_digest([[*map(list,PLAY_BITS[side])] for side in ("batting","pitching")])[:12]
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


def _schedule(c,year,kind,snos):
    return {row[0]:([row[1].isoformat(),*row[2:5]],row[5]) for row in c.execute(
        """SELECT game_sno,game_date,venue,home_team_code,away_team_code,game_date>CURRENT_DATE FROM cpbl.games
            WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)""",(year,kind,snos)).fetchall()}


def _remember(games,support):
    """逐場記憶：[日期, 球場, 主隊, 客隊, 逐打席來源, {打者: [主客, 分項位元]}, {投手: [主客, 分項位元, 角色]}]。"""
    bits={}
    for sno,side,acnt,group,item in support:
        name="batting" if side=="bat" else "pitching"
        bits[sno,name,acnt]=bits.get((sno,name,acnt),0)|PLAY_BITS[name][group,item]
    kept={str(sno):[*place,source,
                    {acnt:[side,bits.get((sno,"batting",acnt),0)] for acnt,side in batters.items()},
                    {acnt:[side,bits.get((sno,"pitching",acnt),0),role] for acnt,(side,role) in pitchers.items()}]
          for sno,(place,source,batters,pitchers) in games.items()}
    raw=json.dumps(kept,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return base64.b64encode(zlib.compress(raw,9)).decode()


def _recall(memory):
    """上次成功時的逐場記憶；格式不同就是沒有。"""
    if not isinstance(memory,dict) or memory.get("version")!=MEMORY:
        return {}
    return {int(sno):game for sno,game in json.loads(zlib.decompress(base64.b64decode(memory["games"]))).items()}


def _games(c,year,kind,observed):
    """每場現況：(日期／球場／主客隊, 逐打席來源, {打者: 主客}, {投手: (主客, 角色)})。"""
    schedule=_schedule(c,year,kind,[row[0] for row in observed])
    return {sno:(schedule[sno][0],source[:16],
                 {row["hitter_acnt"]:str(row["visiting_home_type"]) for row in bat},
                 {row["pitcher_acnt"]:(str(row["visiting_home_type"]),row["role_type"]) for row in pit})
            for sno,bat,pit,source in observed}


def _produced(table,key,game):
    """更正前，這一場有沒有替這位球員產生過 ``key``。"""
    side,_,measure=table.partition("_")
    row=game[5 if side=="batting" else 6].get(key[0])
    if row is None:
        return False
    if measure=="vs_team":
        return key[1]==(game[3] if row[0]=="2" else game[2])
    group,item=key[1],key[3]
    if group=="1":
        return item==("主場" if row[0]=="2" else "客場")
    if group==MONTH[side]:
        return item==splits_calc._month_of(date.fromisoformat(game[0]))
    if group==VENUE[side]:
        return item==splits_calc._venue(game[1])
    if side=="pitching" and group=="4":
        return item==row[2]
    return bool(row[1] & PLAY_BITS[side].get((group,item),0))


def _explained(table,key,old,now):
    """產生過 ``key`` 的這一場，現在有沒有更正說明它為什麼不再產生。

    ``now`` 是 (日期／球場／主客隊, 逐打席來源, 打者, 投手)；延到未來、整場不計的場次來源是 ``None``。
    原有的球員列少了任何一位（列數可以一樣多：被換成別人），這一場就不能說明任何鍵。
    """
    if now is None or not (old[5].keys()<=now[2].keys() and old[6].keys()<=now[3].keys()):
        return False
    place,source,_,pitchers=now
    changed={label for label,index in (("date",0),("venue",1),("home",2),("away",3)) if place[index]!=old[index]}
    if source is None:
        return "date" in changed
    side,_,measure=table.partition("_")
    if measure=="vs_team" or key[1]=="1":
        return bool(changed & {"home","away"})
    group,item=key[1],key[3]
    if group==MONTH[side]:
        return "date" in changed
    if group==VENUE[side]:
        return "venue" in changed
    if side=="pitching" and group=="4":
        return pitchers[key[0]][1]!=old[6][key[0]][2]
    if side=="batting" and any(splits_calc.ROLE_VS.get(role)==item and pitchers[acnt][1]!=role
                               and vht!=old[5][key[0]][0] for acnt,(vht,_,role) in old[6].items()):
        return True
    return source!=old[4]


def _postponed(c,year,kind,snos):
    """記憶裡有、現在不計的場次之中，日期在未來的那些（重算只取今天以前）。其餘不計的原因都不是更正。"""
    schedule={sno:place for sno,(place,future) in _schedule(c,year,kind,snos).items() if future}
    box={}
    for table,player in (("batting_gamelog","hitter_acnt"),("pitching_gamelog","pitcher_acnt")):
        query=sql.SQL("SELECT game_sno,{player} FROM {table} WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)").format(
            player=sql.Identifier(player),table=sql.Identifier("cpbl",table))
        for sno,acnt in c.execute(query,(year,kind,list(schedule))).fetchall():
            box.setdefault((sno,table),{})[acnt]=None
    return {sno:(place,None,box.get((sno,"batting_gamelog"),{}),box.get((sno,"pitching_gamelog"),{}))
            for sno,place in schedule.items()}


def _release(c,year,kind,lost,before,games):
    """每個消失的鍵都要找得到當初產生它的場次，而且每一場都說明得了；有一個不行就整批不放行。"""
    now={**_postponed(c,year,kind,[sno for sno in before if sno not in games]),**games}
    used=set()
    for table,key in lost:
        sources={sno for sno,old in before.items() if _produced(table,key,old)}
        _need(bool(sources) and all(_explained(table,key,before[sno],now.get(sno)) for sno in sources),
              "derived_splits_output_key_regression")
        used|=sources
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
        schedule=[[sno,place] for sno,(place,*_) in games.items()]
        digest=_digest({"games":observed,"schedule":schedule,"anchor":anchor})
        if isinstance(memory,dict) and (memory.get("version"),memory.get("digest"))==(MEMORY,digest):
            return None
        _need(career_base_rolled(*(read_counts(c,y,(kind,)) for y in (None,year,CAREER))),
              "derived_splits_career_base_not_rolled")
        checked=[(table,y) for table in KEYS for y in ((year,CAREER) if table.endswith("_splits") else (year,))]
        saved={(table,y):_keys(c,table,y,kind) for table,y in checked}
        support=set()
        with splits_calc.scoped_transaction(c):
            seasonal=splits_calc.build_splits(year,(kind,),support=support)
            career=splits_calc.build_career(year,(kind,),scoped=True)
        lost=[(table,key) for (table,y),before in saved.items() for key in before-_keys(c,table,y,kind)]
        result={"state":"verified","basis":{"version":MEMORY,"digest":digest,"games":_remember(games,support)},
                "season":seasonal,"career":career}
        if lost:
            result["released"]=_release(c,year,kind,lost,_recall(memory),games)
        _still_current(expiry)
        _finish(run,c)
        return result
