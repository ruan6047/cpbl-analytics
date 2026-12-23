"""Recompute product splits with a pinned career anchor and without replacing other kinds.

重算後少了既有的鍵，原則上整個賽別不寫。唯一的例外是「有更正的場次」解釋得了的鍵（#478）：
場次改期、換球場、主客隊更正、投手角色更正或逐打席更正，會讓某球員的某個分項不再有任何一場支撐。

判準只有一條：上次成功時產生這個鍵的每一場，當時產生它的「原因」現在都不成立了，而且那位球員在那一場的資料還是完整的。
原因就是決定分項的那個事實：日期、球場、對手隊、主客、角色、對上的那位對手，或那個打席本身（見 :func:`_explained`）。
產生紀錄由重算函式在寫表的同時記下，鍵是資料表的完整主鍵；寫完再核對「紀錄的鍵＝表裡的鍵」，所以涵蓋範圍不會比實際來源少。
沒有上次的紀錄、紀錄裡沒有任何一場產生過它、原因還在、或球員的資料少了，都不放行。
"""

import base64
import json
import zlib
from datetime import date
from functools import reduce
from hashlib import sha256
from operator import and_
from pathlib import Path
from typing import NamedTuple

from psycopg import sql

from cpbl import imports
from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn
from cpbl.ingest import splits_calc, splits_pa_merge
from cpbl.ingest.cpbl_gamelog import STATED
from cpbl.ingest.vps_derived import _digest, _finish, _need, _still_current, _transaction

KEYS = {
    "batting_splits": ("acnt","item_group_code","item_index","item_name"),
    "pitching_splits": ("acnt","item_group_code","item_index","item_name"),
    "batting_vs_team": ("acnt","fight_team_code"),
    "pitching_vs_team": ("acnt","fight_team_code"),
}
CAREER = 9999
BASES = ("first_base","second_base","third_base")
SIDES = {"batting": "bat", "pitching": "pit"}
# 分項群代碼見 splits_calc._META。主客、月份、球場與投手角色由逐場表得出，其餘由逐打席得出。
MONTH = {"batting": "8", "pitching": "9"}
VENUE = {"batting": "9", "pitching": "10"}
VERSUS = "3"    # 「VS.」分項：由對手決定，所以連對手一起記
# 記憶用位元表示分項；一個位元＝一個完整的主鍵（群、序號、名稱）。
CATALOGUE = {side: [(group,index,name) for group,items in sorted(splits_calc._META[code].items(),key=lambda item: int(item[0]))
                    for name,(index,_) in items.items()] for side,code in SIDES.items()}
BIT = {side: {key: 1<<at for at,key in enumerate(keys)} for side,keys in CATALOGUE.items()}
VERSUS_AT = {side: min(at for at,key in enumerate(keys) if key[0]==VERSUS) for side,keys in CATALOGUE.items()}
# 分類規則（目錄、球場別名、角色對照、打席切界、本土洋將認定）一改，鍵會因為程式而不是更正消失，所以程式檔的指紋是格式版本的一部分。
RULES = tuple(module.__file__ for module in (splits_calc,splits_pa_merge,imports))


def _version(paths):
    return "5-"+sha256(b"\0".join(Path(path).read_bytes() for path in paths)).hexdigest()[:12]


MEMORY = _version(RULES)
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
               -- 官方原文每一格都有明確給值時才是 true；舊紀錄沒有這一項就是 false
               (SELECT jsonb_build_array(r.source_version,COALESCE(r.detail->'unstated_fields'='[]'::jsonb,false))
                  FROM cpbl.game_recap_builds pb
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


def _schedule(c,year,kind):
    """有球員列或逐打席的每一場（重算讀的就是這些場次，不只已完賽的）；任何一場更正都要觸發重算。"""
    return [[row[0],[row[1].isoformat(),*row[2:]]] for row in c.execute(
        """SELECT g.game_sno,g.game_date,g.venue,g.home_team_code,g.away_team_code FROM cpbl.games g
            WHERE g.year=%s AND g.kind_code=%s
              AND (EXISTS (SELECT 1 FROM cpbl.batting_gamelog b WHERE (b.year,b.kind_code,b.game_sno)=(g.year,g.kind_code,g.game_sno))
                OR EXISTS (SELECT 1 FROM cpbl.pitching_gamelog p WHERE (p.year,p.kind_code,p.game_sno)=(g.year,g.kind_code,g.game_sno))
                OR EXISTS (SELECT 1 FROM cpbl.game_livelog l WHERE (l.year,l.kind_code,l.game_sno)=(g.year,g.kind_code,g.game_sno)))
            ORDER BY g.game_sno""",(year,kind)).fetchall()]


class Line(NamedTuple):
    """一位球員在一場裡的列與產生過的鍵。``side`` 是 ``None`` 表示逐場表沒有他（只在逐打席出現）。"""

    side: str | None
    box: int | None          # 逐場表的打席數
    plate: int               # 逐打席重建出的打席數
    role: str | None
    bits: int                # 產生過的分項（VS. 以外）
    opponent: str | None     # 產生過的對戰球隊


class Game(NamedTuple):
    """``place``＝[日期, 球場, 主隊碼, 客隊碼]；``source``＝逐打席來源（未核對過是 ``None``）；``plays``＝打席內容的指紋；``faced``＝誰對上誰、因而產生哪些 VS. 分項。

    ``whole``＝重算讀到的每一格都有官方明確給的值；只看現在這一次，不進記憶。
    """

    place: list
    future: bool
    source: str | None
    plays: str | None
    batting: dict[str, Line]
    pitching: dict[str, Line]
    faced: dict[tuple[str, str], tuple[int, int]]
    whole: bool = False


def _record(c,year,kind,observed,support,also=()):
    """重算剛產生的鍵，配上每一場現在的事實。``also``＝另外要看現況的場次（上次記過、這次沒有產生任何鍵的）。"""
    bits,opponent={},{}
    faced: dict[int, dict[tuple[str, str], tuple[int, int]]]={sno:{pair:(0,0) for pair in pairs} for sno,pairs in support.met.items()}
    for (sno,code,acnt),rows in support.items.items():
        side="batting" if code=="bat" else "pitching"
        bits[sno,side,acnt]=0
        for group,item,against in rows:
            if group=="VT":
                opponent[sno,side,acnt]=item
                continue
            bit=BIT[side][group,splits_calc._META[code][group][item][0],item]
            if group==VERSUS:
                pair=(acnt,against) if side=="batting" else (against,acnt)
                hit,pitched=faced[sno].get(pair,(0,0))
                faced[sno][pair]=(hit|bit,pitched) if side=="batting" else (hit,pitched|bit)
            else:
                bits[sno,side,acnt]|=bit
    snos=sorted({key[0] for key in support.items}|{row[0] for row in observed}|set(also))
    source={sno:version[:16] for sno,_,_,(version,_) in observed}
    # 來源紀錄說都有給值，表裡也真的都有值，而且分得出哪一隊打擊；壘包的 NULL 是「沒有人」，只能靠來源紀錄分辨。
    empty=sql.SQL(" OR ").join(sql.SQL("{} IS NULL").format(sql.Identifier(name)) for name in STATED if name not in BASES)
    gaps={row[0] for row in c.execute(sql.SQL(
        "SELECT DISTINCT game_sno FROM cpbl.game_livelog WHERE year=%s AND kind_code=%s "
        "AND ({empty} OR visiting_home_type NOT IN ('1','2'))").format(empty=empty),
        (year,kind)).fetchall()}
    whole={sno for sno,_,_,(_,stated) in observed if stated}-gaps-support.blank
    plays={sno:found.hexdigest()[:16] for sno,found in support.plays.items()}
    box={}
    for table,side,player,role in (("batting_gamelog","batting","hitter_acnt",sql.SQL("NULL")),
                                   ("pitching_gamelog","pitching","pitcher_acnt",sql.Identifier("role_type"))):
        for sno,acnt,which,pa,position in c.execute(sql.SQL(
                "SELECT game_sno,{player},visiting_home_type,plate_appearances,{role} FROM {table} "
                "WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)").format(
                    player=sql.Identifier(player),role=role,table=sql.Identifier("cpbl",table)),
                (year,kind,snos)).fetchall():
            box[sno,side,acnt]=(None if which is None else str(which),pa,position)
    games={}
    for sno,day,venue,home,away,future in c.execute(
            """SELECT game_sno,game_date,venue,home_team_code,away_team_code,game_date>CURRENT_DATE FROM cpbl.games
                WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)""",(year,kind,snos)).fetchall():
        games[sno]=Game([day.isoformat(),venue,home,away],future,source.get(sno),plays.get(sno),{},{},faced.get(sno,{}),sno in whole)
    for sno,side,acnt in sorted({*bits,*box}):
        if sno not in games:    # 賽程列不見、逐場列還在：沒有這一場的事實，等同沒有這一場
            continue
        which,pa,role=box.get((sno,side,acnt),(None,None,None))
        getattr(games[sno],side)[acnt]=Line(which,pa,support.plate[sno,SIDES[side],acnt],role,bits.get((sno,side,acnt),0),
                                            opponent.get((sno,side,acnt)))
    return games


def _written(games):
    """紀錄裡所有場次產生過的完整主鍵；要與表裡的鍵一模一樣，否則就是有來源沒記到。"""
    keys={table:set() for table in KEYS}
    for side in SIDES:
        union={}
        for game in games.values():
            for acnt,line in getattr(game,side).items():
                union[acnt]=union.get(acnt,0)|line.bits
                if line.opponent is not None:
                    keys[side+"_vs_team"].add((acnt,line.opponent))
            for pair,masks in game.faced.items():
                acnt=pair[0 if side=="batting" else 1]
                union[acnt]=union.get(acnt,0)|masks[0 if side=="batting" else 1]
        keys[side+"_splits"]={(acnt,*key) for acnt,mask in union.items() for key,bit in BIT[side].items() if mask&bit}
    return keys


def _remember(games):
    """存進進度檔的紀錄。多數球員同場共用的分項（月份、球場…）抽成一份，其餘逐人記；對手用名單裡的位置。"""
    kept={}
    for sno,game in games.items():
        if game.future:
            continue
        sides=[]
        for lines in (game.batting,game.pitching):
            shared=reduce(and_,(line.bits for line in lines.values() if line.side is not None),-1)
            shared=0 if shared<0 else shared
            sides.append([shared,{acnt:[line.side,line.role,line.opponent,line.bits^shared] for acnt,line in lines.items()}])
        order=[{acnt:at for at,acnt in enumerate(sorted(lines))} for lines in (game.batting,game.pitching)]
        faced=[number for (hitter,pitcher),masks in sorted(game.faced.items())
               for number in (order[0].get(hitter,hitter),order[1].get(pitcher,pitcher),*(mask>>VERSUS_AT[side]
                              for side,mask in zip(SIDES,masks,strict=True)))]
        kept[str(sno)]=[game.place,game.source,game.plays,*sides,faced]
    raw=json.dumps(kept,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    return base64.b64encode(zlib.compress(raw,9)).decode()


def _recall(memory):
    """上次成功時的逐場紀錄；格式不同就是沒有。"""
    if not isinstance(memory,dict) or memory.get("version")!=MEMORY:
        return {}
    games={}
    for sno,(place,source,plays,*sides,faced) in json.loads(zlib.decompress(base64.b64decode(memory["games"]))).items():
        lines=[{acnt:Line(side,None,0,role,own^shared,opponent) for acnt,(side,role,opponent,own) in people.items()}
               for shared,people in sides]
        order=[sorted(people) for people in lines]
        pairs={}
        for at in range(0,len(faced),4):
            hitter,pitcher,*masks=faced[at:at+4]
            pairs[hitter if isinstance(hitter,str) else order[0][hitter],pitcher if isinstance(pitcher,str) else order[1][pitcher]]=(
                masks[0]<<VERSUS_AT["batting"],masks[1]<<VERSUS_AT["pitching"])
        games[int(sno)]=Game(place,False,source,plays,lines[0],lines[1],pairs)
    return games


def _causes(table,key,game):
    """這一場有沒有產生過 ``key``（完整主鍵）：沒有是 ``None``；VS. 分項回傳當時的對手，其餘回傳空集合。"""
    side,_,measure=table.partition("_")
    acnt=key[0]
    line=getattr(game,side).get(acnt)
    if measure=="vs_team":
        return set() if line is not None and line.opponent==key[1] else None
    bit=BIT[side].get(tuple(key[1:]),0)
    if key[1]==VERSUS:
        me=0 if side=="batting" else 1
        return {pair[1-me] for pair,masks in game.faced.items() if pair[me]==acnt and masks[me]&bit} or None
    return set() if line is not None and line.bits&bit else None


def _fact(side,group,game,line):
    """由逐場事實決定的分項，在這一場的值。"""
    if group==MONTH[side]:
        return splits_calc._month_of(date.fromisoformat(game.place[0]))
    if group==VENUE[side]:
        return splits_calc._venue(game.place[1])
    if group=="1":
        return "主場" if line.side=="2" else "客場"
    if group=="VT":
        return game.place[3] if line.side=="2" else game.place[2]
    return line.role


def _replayed(old,now):
    """這一場重抓過且核對過，打席內容真的改了，而且完整：重算讀的每一格都有官方明確的值，每一位球員重建出的打席數都等於逐場表。

    只換來源版本（逐球晚到）或只有資料庫裡的內容變了（沒有重抓）都不算。

    要看整場，不能只看那一位：棒次由全隊的打席順序推出，別人少一個打席就會讓他的棒次改變。
    """
    return (now.whole and now.source is not None and now.source!=old.source and now.plays!=old.plays
            and all(line.side is not None and line.box==line.plate for lines in (now.batting,now.pitching) for line in lines.values()))


def _explained(table,key,old,now):
    """產生過 ``key`` 的這一場，當時的原因現在是不是不成立了，而且看得出是更正、不是資料掉了。

    1. 原有的球員列一位都不能少（列數一樣多、被換成別人也算少），這位球員也要還在。
    2. 延到未來：整場不計，它產生過的鍵都說明得了。
    3. 逐場事實（月份、球場、主客、對戰球隊、角色）：當時的值就是這個鍵，現在有值而且不是。主客與對戰球隊另要主客隊真的改過。
    4. VS. 分項：當時的每一位對手，現在都沒有再對上；還有對上的，只能是那位投手的角色改了。
    5. 其餘是打席當下的狀況。4 的「沒有再對上」與 5 都要靠逐打席證明（:func:`_replayed`）：打席一個都沒少、只是不再屬於
       這個分項。逐球晚到只換來源版本，打席內容沒變，所以什麼都說明不了；若掉了打席，打席數就對不上。
    """
    if now is None or any(line.side is not None and (acnt not in current or current[acnt].side is None)
                          for lines,current in ((old.batting,now.batting),(old.pitching,now.pitching))
                          for acnt,line in lines.items()):
        return False
    side,_,measure=table.partition("_")
    acnt=key[0]
    line,current=getattr(old,side).get(acnt),getattr(now,side).get(acnt)
    if line is None or line.side is None or current is None or current.side is None:
        return False
    if now.future:
        return True     # 記憶裡只有當時已到日期的場次，現在在未來就一定是改過日期
    group,item=("VT",key[1]) if measure=="vs_team" else (key[1],key[3])
    if group in ("1","VT",MONTH[side],VENUE[side]) or (side=="pitching" and group=="4"):
        return (_fact(side,group,old,line)==item and _fact(side,group,now,current) not in (item,None,"")
                and (group not in ("1","VT") or now.place[2:]!=old.place[2:]))
    if group!=VERSUS:
        return _replayed(old,now)
    for against in _causes(table,key,old) or ():
        if ((acnt,against) if side=="batting" else (against,acnt)) not in now.faced:
            if not _replayed(old,now):
                return False
        elif not (side=="batting" and against in old.pitching and against in now.pitching
                  and splits_calc.ROLE_VS.get(old.pitching[against].role)==item
                  and splits_calc.ROLE_VS.get(now.pitching[against].role) not in (item,None)):
            return False
    return True


def _release(lost,before,now):
    """每個消失的鍵都要找得到當初產生它的場次，而且每一場都說明得了；有一個不行就整批不放行。"""
    used=set()
    for table,key in lost:
        sources={sno for sno,old in before.items() if _causes(table,key,old) is not None}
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
        digest=_digest({"games":observed,"schedule":_schedule(c,year,kind),"anchor":anchor})
        if isinstance(memory,dict) and (memory.get("version"),memory.get("digest"))==(MEMORY,digest):
            return None
        _need(career_base_rolled(*(read_counts(c,y,(kind,)) for y in (None,year,CAREER))),
              "derived_splits_career_base_not_rolled")
        # 有投球卻不知道投手是誰：重算寫不出投手分項。這裡就停，不要讓它在半途丟出別的錯、連另一個賽別一起停掉。
        _need(not c.execute("""SELECT 1 FROM cpbl.game_livelog WHERE year=%s AND kind_code=%s AND pitcher_acnt IS NULL
                                AND hitter_acnt<>'' AND (is_strike OR is_ball) LIMIT 1""",(year,kind)).fetchone(),
              "derived_splits_pitcher_missing")
        checked=[(table,y) for table in KEYS for y in ((year,CAREER) if table.endswith("_splits") else (year,))]
        saved={(table,y):_keys(c,table,y,kind) for table,y in checked}
        support=splits_calc.Support()
        with splits_calc.scoped_transaction(c):
            seasonal=splits_calc.build_splits(year,(kind,),support=support)
            career=splits_calc.build_career(year,(kind,),scoped=True)
        after={(table,y):_keys(c,table,y,kind) for table,y in checked}
        before=_recall(memory)
        games=_record(c,year,kind,observed,support,also=before)
        _need(_written(games)=={table:after[table,year] for table in KEYS},"derived_splits_support_incomplete")
        lost=[(table,key) for (table,y),keys in saved.items() for key in keys-after[table,y]]
        result={"state":"verified","basis":{"version":MEMORY,"digest":digest,"games":_remember(games)},
                "season":seasonal,"career":career}
        if lost:
            result["released"]=_release(lost,before,games)
        _still_current(expiry)
        _finish(run,c)
        return result
