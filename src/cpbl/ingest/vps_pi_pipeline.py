"""Automatically request and replay narrowly scoped WWW products on the original VPS writer."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import json
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace

from psycopg import sql
from psycopg.rows import dict_row

from cpbl.db import conn
from cpbl.ingest import cpbl_fighting as career
from cpbl.ingest import pa_build
from cpbl.ingest import pi_www_scoped_broker as broker
from cpbl.ingest import vps_www_residual as box
from cpbl.ingest._job_source import job_source
from cpbl.ingest._replay import ReplayError
from cpbl.ingest.vps_derived import (
    SHA,
    _digest,
    _finish,
    _need,
    _still_current,
    _transaction,
)

FIELDS = tuple(name.strip() for name in career._COLS.split(","))
KEYS = FIELDS[:4]
COUNTERS = frozenset({"plate_appearances","at_bats","hits","singles","doubles","triples","home_runs",
                      "bb","ibb","so","hbp","total_bases"})


def _scope_encoded(ticket):
    raw=(json.dumps(ticket,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)+"\n").encode()
    return raw,sha256(raw).hexdigest()


def _exact_receipt(result):
    proof=result.pop("broker_proof")
    _need(type(proof) is dict and set(proof)=={"manifest_id","manifest_sha256","index_sha256",
         "raw_batch_waited","raw_batch_rc"} and proof["raw_batch_waited"] is True
         and type(proof["raw_batch_rc"]) is int and proof["raw_batch_rc"]==0
         and all(type(proof[name]) is str and SHA.fullmatch(proof[name])  # pyright: ignore[reportArgumentType, reportCallIssue]
                 for name in ("manifest_sha256","index_sha256")),
         "www_receiver_broker_proof")
    return proof


def _career_ticket(c, game, start, end):
    build=c.execute("""SELECT build_id::text FROM cpbl.game_recap_builds
                        WHERE (year,kind_code,game_sno)=(%s,%s,%s) AND state='published'""",game).fetchone()
    if not build:
        return None,None
    ticket=broker.make_career_ticket(c,game,published_build_id=build[0],reference_sha256="0"*64,start=start,end=end)
    return (json.loads(ticket),build[0]) if ticket else (None,None)


def _wanted(ticket):
    return {(career.YEAR_CAREER,ticket["game"][1],pair["hitter_acnt"],pitcher)
            for pair in ticket["pairs"] for pitcher in pair["pitcher_acnts"]}


def _career_basis(c,ticket):
    rows={}
    select=sql.SQL("SELECT {} FROM cpbl.batter_pitcher_matchups "
                   "WHERE (year,kind_code,hitter_acnt,pitcher_acnt)=(%s,%s,%s,%s)").format(
        sql.SQL(",").join(map(sql.Identifier,FIELDS[4:])))
    for key in sorted(_wanted(ticket)):
        row=c.execute(select,key).fetchone()
        if row:
            # Numeric driver types are normalized to the declared snapshot values.
            rows[key]={col:float(value) if type(value).__name__=="Decimal" else value
                       for col,value in zip(FIELDS[4:],row,strict=True)}
    return _digest([[list(key),value] for key,value in rows.items()]),rows


def _career_apply(run,ticket,digest,packet):
    game=tuple(ticket["game"])
    bound={"version":1,"source_id":"pi-www","task":"career_matchup","game":list(game),
           "ticket_sha256":digest,"reference_sha256":ticket["reference_sha256"]}
    _need(all(packet.get(name)==value for name,value in bound.items()),"www_receiver_career_binding")
    began,end,observed=map(datetime.fromisoformat,(ticket["start"],ticket["end"],packet["observed_at"]))
    _need(began<=observed<=datetime.now(UTC)<end,"www_receiver_career_window")
    _need(type(packet["residual_rows"]) is dict and set(packet["residual_rows"])=={"batter_pitcher_matchups"}
          and type(packet["response_sha256"]) is dict and bool(packet["response_sha256"])
          and all(type(h) is str and SHA.fullmatch(h) for h in packet["response_sha256"].values()),
          "www_receiver_career_observation")
    approved=_wanted(ticket)
    seen=set()
    changed=held=0
    with conn() as c:
        _transaction(c)
        cur=c.cursor(row_factory=dict_row)
        pa_build.lock_game_for_build(cur,*game)
        rebound,_build=_career_ticket(c,game,began,end)
        _need(rebound is not None and rebound["pairs"]==ticket["pairs"],"www_receiver_career_participants_changed")
        reference,before=_career_basis(c,ticket)
        _need(reference==ticket["reference_sha256"],"www_receiver_career_reference_changed")
        for entry in packet["residual_rows"]["batter_pitcher_matchups"]:
            key=tuple(entry["key"])
            values=entry["values"]
            _need(key in approved and key not in seen and type(values) is dict and values
                  and set(values)<=set(FIELDS[4:]) and all(type(v) in (int,float,str) for v in values.values()),
                  "www_receiver_career_fields")
            seen.add(key)
            old=before.get(key,{})
            if any(name in values and type(old.get(name)) in (int,float) and
                   (type(values[name]) not in (int,float) or values[name]<old[name]) for name in COUNTERS):
                held+=1
                continue
            if not any(old.get(name)!=value for name,value in values.items()):
                continue
            cols=(*KEYS,*values)
            query=sql.SQL("""INSERT INTO cpbl.batter_pitcher_matchups ({cols}) VALUES ({params})
                             ON CONFLICT (year,kind_code,hitter_acnt,pitcher_acnt)
                             DO UPDATE SET {changes},updated_at=now()""").format(
                cols=sql.SQL(",").join(map(sql.Identifier,cols)),params=sql.SQL(",").join(sql.Placeholder()*len(cols)),
                changes=sql.SQL(",").join(sql.SQL("{0}=EXCLUDED.{0}").format(sql.Identifier(name)) for name in values))
            changed+=c.execute(query,(*key,*values.values())).rowcount
        _still_current(end)
        _finish(run,c)
    return {"changed":changed,"held":held,"unobserved_pairs":len(approved-seen)}


def _unseen(run,proof):
    used=getattr(run,"accepted_www_receipts",set())
    identifier=proof["index_sha256"]
    _need(identifier not in used,"www_receiver_duplicate_delivery")
    run.accepted_www_receipts=used
    return identifier


def _current_window(ticket,run,expiry):
    limit=min(datetime.fromisoformat(ticket["end"]),expiry)
    _still_current(limit)
    return {**ticket,"end":limit.isoformat()}


def turn(games,tried,limit):
    """這一輪送哪幾場：沒送過的先（舊場次在前），另留一半名額給送過仍沒補好的，最久沒送的先。

    任一邊不夠時名額讓給另一邊，所以前面幾場一直失敗、或每天都有新場次，兩邊都還是輪得到。
    """
    names={f"{game[1]}-{game[2]}":game for game in games}
    fresh=sorted((name for name in names if name not in tried),key=lambda name:(names[name][2],names[name][1]))
    again=sorted((name for name in names if name in tried),key=lambda name:tried[name])
    chosen=fresh[:limit-min(len(again),limit//2)]
    return chosen+again[:limit-len(chosen)]


def note_try(tried,name):
    """記下「剛送過」；``tried`` 的值只用來比先後。"""
    tried[name]=max(tried.values(),default=0)+1


def run_box(run,tickets,expiry,*,on_try=lambda _name:None):
    """``on_try`` 在每一張送出之前呼叫：來源報錯會停掉同一輪後面的，下一輪要從沒送到的接下去。"""
    result=[]
    if not tickets:
        return result
    with job_source("weekly-box-revisions",run.root) as source:
        for ticket in tickets:
            bound=_current_window(ticket,run,expiry)
            on_try(f"{bound['game'][1]}-{bound['game'][2]}")
            raw,digest=_scope_encoded(bound)
            data=broker.execute(raw,digest,source.session(),task="box")
            identifier=_unseen(run,_exact_receipt(data))
            # Broker checks the acquisition time (current clock, not scheduler invocation time).
            # Refresh run.now only for receipt validation, without altering the job's history start.
            execution=SimpleNamespace(now=datetime.now(run.now.tzinfo),detail={},retain_lock=False)
            try:
                code=box.apply_bound(execution,bound,digest,data)
            finally:
                if execution.retain_lock:
                    run.retain_lock=True
            run.accepted_www_receipts.add(identifier)
            result.append({"game":bound["game"],"rc":code,"reference":bound["reference_sha256"],
                           **execution.detail["www_result"]})
    return result


def run_career(run,games,expiry,verified,*,tried,on_try,pending=None,limit=3):
    pending=pending if pending is not None else set()
    pending.update(f"{key[1]}-{key[2]}" for key in games if key[1] in ("A","D"))
    result={}
    ready={}
    for key in games:
        if key[1] not in ("A","D"):
            continue
        name=f"{key[1]}-{key[2]}"
        with conn() as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            ticket,build=_career_ticket(c,key,run.now,expiry)
            if not ticket:
                continue
            if verified.get(name)==build:
                pending.discard(name)
                continue
            ready[name]=(key,ticket,build)
    if not ready:
        return result
    with job_source("scrape-daily",run.root) as source:
        for name in turn([key for key,_,_ in ready.values()],tried,limit):
            _,ticket,build=ready[name]
            # 只替真的要送的場次算對照值；送出前才算，前一場剛寫進去的同組對戰才不會讓這一場對不上。
            with conn() as c:
                c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                ticket["reference_sha256"],_=_career_basis(c,ticket)
            on_try(name)
            raw,digest=_scope_encoded(ticket)
            packet=broker.execute(raw,digest,source.session(),task="career_matchup")
            identifier=_unseen(run,_exact_receipt(packet))
            result[name]=_career_apply(run,ticket,digest,packet)
            run.accepted_www_receipts.add(identifier)
            if not result[name]["held"] and not result[name]["unobserved_pairs"]:
                verified[name]=build
                pending.discard(name)
            run.detail["career_results"]=result
    return result


def hold_on_broker_error(run,lane,action):
    try:
        return action()
    except (ValueError,ReplayError) as error:
        if run.retain_lock:
            raise
        run.detail.setdefault("held_lanes",{})[lane] = (
            str(error) if type(error) is ValueError and str(error).startswith("www_") else type(error).__name__)
        return None
