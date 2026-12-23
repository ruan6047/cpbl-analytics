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


class Turns:
    """官網工作的隊伍：還缺資料的場次領號碼排隊，送過就重領一張排到隊尾。

    「送過」＝請求清單真的匯出給 Pi。號碼在匯出前一刻才換並存檔，所以額度或時間不夠、還沒輪到、票做不出來都不會失去順位。
    每一輪的第一個位置給號碼最小（等最久）的。來源一報錯或額度用完，同一輪後面的就不送了，所以能保證有人被送到的只有
    第一個位置：送過的一定離開隊首，排在前面的人只會變少，任何一場最多等「前面的人數＋1」個真的有送出的輪次。
    其餘名額在「沒送過」與「送過仍沒補好」之間輪流給，新場次才不必等完所有舊的失敗場次。

    ``state`` 是進度檔裡的一段：``waiting`` 是 {場次: 號碼}，``tried`` 是其中送過的，``trying`` 是動手了還沒匯出的那一場。
    程序若死在那中間，下一輪看得到 ``trying`` 還在，就先把它移到隊尾，不讓它每次都帶著整輪一起死。
    """

    def __init__(self,state,save):
        self.state,self.save=state,save
        self.waiting=state.setdefault("waiting",{})
        self.tried=state.setdefault("tried",[])
        self.passed=set()      # 這一輪已經看過的
        self.last=None         # 這一輪上一個送出的是不是「送過仍沒補好」那一組
        if (stuck:=state.pop("trying",None)) in self.waiting:
            self._move(stuck)

    def _number(self):
        return max(self.waiting.values(),default=0)+1

    def _move(self,name):
        self.waiting[name]=self._number()
        if name not in self.tried:
            self.tried.append(name)

    def wait(self,names):
        """這些場次還缺資料；已經在隊伍裡的號碼不變。"""
        for name in sorted({*names}-{*self.waiting},key=lambda name:(int(name.partition("-")[2]),name)):
            self.waiting[name]=self._number()

    def done(self,name):
        """不再缺了：離開隊伍，不留紀錄。"""
        self.waiting.pop(name,None)
        if name in self.tried:
            self.tried.remove(name)

    def next(self,eligible):
        """這一輪下一個要看的場次；看過而沒送出的不影響輪流的順序。沒有了回 ``None``。"""
        line=sorted((name for name in self.waiting if name not in self.passed and eligible(name)),
                    key=lambda name:(self.last is not None and (name in self.tried)==self.last,self.waiting[name]))
        if not line:
            return None
        self.passed.add(line[0])
        return line[0]

    def start(self,name):
        """準備動手；從這裡到匯出之間程序若死掉，下一輪就換別場。"""
        self.state["trying"]=name
        self.save()

    def keep(self):
        """沒有送出，而且不是這一場的問題：順位不變。"""
        self.state.pop("trying",None)

    def sent(self,name):
        """清單即將匯出（或這一場在本機就做不出清單）：換到隊尾並存檔。"""
        self.last=name in self.tried
        self._move(name)
        self.state.pop("trying",None)
        self.save()


# 一場的資料或回應不合預期時會丟的錯。資料庫連不上、磁碟寫不進去不在內：那是整輪的事，照樣往上拋。
UNEXPECTED=(ValueError,TypeError,LookupError,DataError,IntegrityError)


def _reason(error):
    """只回自己寫的代碼；其他錯誤的訊息可能帶到資料內容，只留類別名稱。"""
    return str(error) if type(error) is ValueError and str(error).startswith(("www_","derived_")) else type(error).__name__


def _hold(run,lane,name,error):
    """這一場自己的問題：記下來，別的場次照常。"""
    run.detail.setdefault("held_games",{}).setdefault(lane,{})[name]=_reason(error)


def _send(run,lane,job,task,limit,expiry,turns,eligible,ready,prepare,apply):
    """照隊伍的順序一場一場送出並套用，最多 ``limit`` 場。回傳 {場次: 結果}；沒有結果的場次留在隊伍裡。

    ``ready(name)`` 回票；回 ``None`` 表示這一場現在送不了，不占名額。票做不出來、單場就超過整輪額度的也一樣，另外記下原因。
    送出前先看這一輪剩下的額度與時間：不夠就到此為止，那一場順位不變，下一輪先送。

    送出後只有兩種錯會停掉這一輪剩下的：來源報錯或回應讀不懂（官網不能連續重試）與授權到期。收據、寫入的錯只影響那一場。
    寫入結果不明（``retain_lock``）一律往上拋。
    """
    results,exported={},0
    try:
        with job_source(job,run.root) as source:
            while exported<limit and (name:=turns.next(eligible)) is not None:
                if (ticket:=ready(name)) is None:
                    continue
                _still_current(expiry)
                session=source.session()       # 設定有問題就在這裡停，不會有任何一場被記成送過
                try:
                    count=broker.operations(*_scope_encoded(ticket),task=task)
                    _need(session.fits(count),"www_source_budget_per_game")
                except UNEXPECTED as error:
                    _hold(run,lane,name,error)
                    continue
                if not broker.affords(session,min(datetime.fromisoformat(ticket["end"]),expiry),count):
                    _need(exported>0,"www_source_budget_exhausted")
                    break
                turns.start(name)
                try:
                    raw,digest=_scope_encoded(ticket:=prepare(ticket))
                except UNEXPECTED as error:
                    turns.keep()
                    _hold(run,lane,name,error)
                    continue
                try:
                    packet=broker.execute(raw,digest,session,task=task,on_export=lambda name=name:turns.sent(name))
                except (ReplayError,*UNEXPECTED):
                    if turns.state.get("trying")==name:
                        # 沒有匯出。額度剛好在這中間用完就保留順位；其他原因再試也一樣，換別場先。
                        turns.keep() if session.short else turns.sent(name)
                    raise
                exported+=1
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


def _unfinished(run,lane,turns):
    """這一輪有沒有哪一場或整組停下來；順便記隊伍還有幾場。"""
    run.detail.setdefault("still_queued",{})[lane]=len(turns.waiting)
    return any(lane in run.detail.get(where,{}) for where in ("held_games","held_lanes"))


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
    results=_send(run,"www","weekly-box-revisions","box",limit,expiry,turns,eligible,ready,
                  lambda ticket:_current_window(ticket,run,expiry),apply)
    for name,row in results.items():
        if row["rc"]==0:
            # Only the successful, independently verified canonical commit advances this memory.
            verified[name]=row["reference"]
            turns.done(name)
    if results:
        run.detail["www_results"]=list(results.values())
    save()
    return 69 if _unfinished(run,"www",turns) or any(row["rc"]!=0 for row in results.values()) else 0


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

    results=_send(run,"matchups","scrape-daily","career_matchup",limit,expiry,turns,eligible,ready,prepare,
                  lambda ticket,digest,packet:_career_apply(run,ticket,digest,packet))
    for name,row in results.items():
        if not row["held"] and not row["unobserved_pairs"]:
            verified[name]=builds[name]
            turns.done(name)
    if results:
        run.detail["career_results"]=results
    save()
    return 69 if _unfinished(run,"matchups",turns) or any(row["held"] or row["unobserved_pairs"] for row in results.values()) else 0
