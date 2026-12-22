"""Automatically request and replay narrowly scoped WWW products on the original VPS writer."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import json
from datetime import UTC, datetime
from hashlib import sha256
from types import SimpleNamespace

from psycopg import DataError, IntegrityError, sql
from psycopg.rows import dict_row

from cpbl.db import conn
from cpbl.ingest import cpbl_fighting as career
from cpbl.ingest import pa_build, pi_www_residual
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


class Turns:
    """官網工作的隊伍：還缺資料的場次領號碼排隊，送過就重領一張排到隊尾。

    每一輪的第一個位置給號碼最小（等最久）的。來源一報錯，同一輪後面的就不送了，所以能保證有人被送到的只有第一個位置：
    送過的一定離開隊首，排在前面的人只會變少，任何一場最多等「前面的人數＋1」輪。每天都有新場次、第一場又總是報錯也一樣。
    其餘名額在「沒送過」與「送過仍沒補好」之間輪流給，新場次才不必等完所有舊的失敗場次。

    ``state`` 是進度檔裡的一段：``waiting`` 是 {場次: 號碼}，``tried`` 是其中送過的。送出前就換號碼並存檔，
    程序中途被中斷，下一輪一樣輪到別人。
    """

    def __init__(self,state,save):
        self.save=save
        self.waiting=state.setdefault("waiting",{})
        self.tried=state.setdefault("tried",[])

    def _number(self):
        return max(self.waiting.values(),default=0)+1

    def wait(self,names):
        """這些場次還缺資料；已經在隊伍裡的號碼不變。"""
        for name in sorted({*names}-{*self.waiting},key=lambda name:(int(name.partition("-")[2]),name)):
            self.waiting[name]=self._number()

    def done(self,name):
        """不再缺了：離開隊伍，不留紀錄。"""
        self.waiting.pop(name,None)
        if name in self.tried:
            self.tried.remove(name)

    def sent(self,name):
        """準備送出這一場；在送出之前呼叫。"""
        self.waiting[name]=self._number()
        if name not in self.tried:
            self.tried.append(name)
        self.save()

    def pick(self,ready,limit,eligible=lambda _name:True):
        """選這一輪要送的場次。``ready(name)`` 回票；回 ``None`` 表示這一場現在送不了，不占名額也不換號碼。"""
        line=sorted(filter(eligible,self.waiting),key=self.waiting.__getitem__)
        chosen,seen=[],set()

        def next_of(names):
            for name in names:
                if name not in seen:
                    seen.add(name)
                    if (ticket:=ready(name)) is not None:
                        chosen.append((name,ticket))
                        return True
            return False

        groups=[[name for name in line if name not in self.tried],[name for name in line if name in self.tried]]
        if next_of(line) and chosen[0][0] in groups[0]:
            groups.reverse()
        while len(chosen)<limit and (next_of(groups[0]) or next_of(groups[1])):
            groups.reverse()
        return chosen


# 一場的資料或回應不合預期時會丟的錯。資料庫連不上、磁碟寫不進去不在內：那是整輪的事，照樣往上拋。
UNEXPECTED=(ValueError,TypeError,LookupError,DataError,IntegrityError)


def _reason(error):
    """只回自己寫的代碼；其他錯誤的訊息可能帶到資料內容，只留類別名稱。"""
    return str(error) if type(error) is ValueError and str(error).startswith(("www_","derived_")) else type(error).__name__


def _hold(run,lane,name,error):
    """這一場自己的問題：記下來，別的場次照常。"""
    run.detail.setdefault("held_games",{}).setdefault(lane,{})[name]=_reason(error)


def _send(run,lane,job,task,picked,expiry,turns,prepare,apply):
    """依序送出並套用。回傳 {場次: 結果}；沒有結果的場次留在隊伍裡。

    只有兩種錯會停掉這一輪剩下的：來源報錯或回應讀不懂（官網不能連續重試）與授權到期。製票、收據、寫入的錯只影響那一場。
    寫入結果不明（``retain_lock``）一律往上拋。
    """
    results={}
    try:
        with job_source(job,run.root) as source:
            session=source.session()       # 設定有問題就在這裡停，不會有任何一場被記成送過
            for name,ticket in picked:
                _still_current(expiry)
                turns.sent(name)
                try:
                    raw,digest=_scope_encoded(ticket:=prepare(ticket))
                except UNEXPECTED as error:
                    _hold(run,lane,name,error)
                    continue
                packet=broker.execute(raw,digest,session,task=task)
                try:
                    identifier=_unseen(run,_exact_receipt(packet))
                    results[name]=apply(ticket,digest,packet)
                except UNEXPECTED as error:
                    if run.retain_lock:
                        raise
                    _hold(run,lane,name,error)
                    continue
                run.accepted_www_receipts.add(identifier)
    except (ReplayError,*UNEXPECTED) as error:
        if run.retain_lock:
            raise
        run.detail.setdefault("held_lanes",{})[lane]=_reason(error)
    return results


def run_box(run,state,work,expiry,save,*,eligible,allowed,limit=2):
    """官網 box 補件。``work`` 是這一輪看過的場次；之前還缺的不必再出現在 ``work`` 也會排到。回 0 或 69。"""
    turns=Turns(state,save)
    verified=state.setdefault("verified",{})
    tickets={}

    def plan(games):
        planned,refused=box.plan_missing(run,games)
        for key,error in refused.items():
            _hold(run,"www",key,error)
        tickets.update({f"{ticket['game'][1]}-{ticket['game'][2]}":ticket for ticket in planned})
        return refused

    refused=plan(work)
    for key in work:
        name=f"{key[1]}-{key[2]}"
        if name not in tickets and name not in refused:
            turns.done(name)               # 查過了，不缺
    turns.wait([*tickets,*refused])
    missing=bool(tickets or refused)

    def ready(name):
        if name not in tickets:
            key=(run.now.year,name.partition("-")[0],int(name.partition("-")[2]))
            if key in work or name in plan([key]):
                return None
            if name not in tickets:
                turns.done(name)
                return None
        ticket=tickets[name]
        if verified.get(name)==ticket["reference_sha256"]:
            return None                    # 補過了，來源給不出更多
        try:
            raw,digest=_scope_encoded(ticket)
            pi_www_residual.make_manifest(raw,digest,run.now)
        except UNEXPECTED as error:
            _hold(run,"www",name,error)
            return None
        return ticket

    def apply(ticket,digest,packet):
        # Broker checks the acquisition time (current clock, not scheduler invocation time).
        # Refresh run.now only for receipt validation, without altering the job's history start.
        execution=SimpleNamespace(now=datetime.now(run.now.tzinfo),detail={},retain_lock=False)
        try:
            code=box.apply_bound(execution,ticket,digest,packet)
        finally:
            if execution.retain_lock:
                run.retain_lock=True
        return {"game":ticket["game"],"rc":code,"reference":ticket["reference_sha256"],**execution.detail["www_result"]}

    if not allowed:
        save()
        if missing:
            run.detail["www_state"]="held_no_pi_source_authority"
        return 69 if missing else 0
    picked=turns.pick(ready,limit,eligible)
    results=_send(run,"www","weekly-box-revisions","box",picked,expiry,turns,
                  lambda ticket:_current_window(ticket,run,expiry),apply) if picked else {}
    for name,row in results.items():
        if row["rc"]==0:
            # Only the successful, independently verified canonical commit advances this memory.
            verified[name]=row["reference"]
            turns.done(name)
    if results:
        run.detail["www_results"]=list(results.values())
    save()
    held=run.detail.get("held_games",{}).get("www")
    return 69 if held or len(results)<len(picked) or any(row["rc"]!=0 for row in results.values()) else 0


def run_career(run,state,work,expiry,save,*,eligible,limit=3):
    """生涯對戰。一場的對戰以已發布的打席為準；``verified`` 記每場上次核對完的打席版本。回 0 或 69。"""
    turns=Turns(state,save)
    verified=state.setdefault("verified",{})
    turns.wait(f"{key[1]}-{key[2]}" for key in work if key[1] in ("A","D"))
    builds={}

    def ready(name):
        key=(run.now.year,name.partition("-")[0],int(name.partition("-")[2]))
        try:
            with conn() as c:
                c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                ticket,build=_career_ticket(c,key,run.now,expiry)
            if ticket is None:
                return None                # 還沒完賽或打席還沒建好，之後再看
            if verified.get(name)==build:
                turns.done(name)
                return None
            raw,digest=_scope_encoded(ticket)
            broker._career_ticket(raw,digest,run.now)
        except UNEXPECTED as error:
            _hold(run,"matchups",name,error)
            return None
        builds[name]=build
        return ticket

    def prepare(ticket):
        # 送出前才算對照值，前一場剛寫進去的同組對戰才不會讓這一場對不上。
        with conn() as c:
            c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            return {**ticket,"reference_sha256":_career_basis(c,ticket)[0]}

    picked=turns.pick(ready,limit,eligible)
    results=_send(run,"matchups","scrape-daily","career_matchup",picked,expiry,turns,prepare,
                  lambda ticket,digest,packet:_career_apply(run,ticket,digest,packet)) if picked else {}
    for name,row in results.items():
        if not row["held"] and not row["unobserved_pairs"]:
            verified[name]=builds[name]
            turns.done(name)
    if results:
        run.detail["career_results"]=results
    save()
    held=run.detail.get("held_games",{}).get("matchups")
    return 69 if held or len(results)<len(picked) or any(row["held"] or row["unobserved_pairs"] for row in results.values()) else 0
