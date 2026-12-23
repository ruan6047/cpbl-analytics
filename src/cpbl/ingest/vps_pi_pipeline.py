"""Automatically request and replay narrowly scoped WWW products on the original VPS writer."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import json
from datetime import datetime
from hashlib import sha256
from types import SimpleNamespace

from psycopg import DataError, IntegrityError

from cpbl.ingest import pi_www_scoped_broker as broker
from cpbl.ingest import vps_www_residual as box
from cpbl.ingest._job_source import job_source
from cpbl.ingest._replay import ReplayError
from cpbl.ingest.vps_derived import SHA, _need, _still_current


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


def _unseen(run,proof):
    used=getattr(run,"accepted_www_receipts",set())
    identifier=proof["index_sha256"]
    _need(identifier not in used,"www_receiver_duplicate_delivery")
    run.accepted_www_receipts=used
    return identifier


def _current_window(ticket,expiry):
    limit=min(datetime.fromisoformat(ticket["end"]),expiry)
    _still_current(limit)
    return {**ticket,"end":limit.isoformat()}


class Turns:
    """官網工作的隊伍：還缺資料的場次領號碼排隊，送過就重領一張排到隊尾。

    「送過」＝請求清單真的匯出給 Pi。號碼在匯出前一刻才換並存檔，所以時間不夠、還沒輪到、票做不出來都不會失去順位。
    每一輪的第一個位置給號碼最小（等最久）的。來源一報錯或時間不夠，同一輪後面的就不送了，所以能保證有人被送到的只有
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
        """清單即將匯出（或這一場在本機就送不出清單）：換到隊尾並存檔。"""
        self.last=name in self.tried
        self._move(name)
        self.state.pop("trying",None)
        self.save()


# 一場的資料或回應不合預期時會丟的錯。資料庫連不上、磁碟寫不進去不在內：那是整輪的事，照樣往上拋。
UNEXPECTED=(ValueError,TypeError,LookupError,DataError,IntegrityError)


def _reason(error):
    """只回自己寫的代碼；其他錯誤的訊息可能帶到資料內容，只留類別名稱。"""
    return str(error) if type(error) is ValueError and str(error).startswith(("www_","derived_")) else type(error).__name__


def _hold(run,name,error):
    """這一場自己的問題：記下來，別的場次照常。"""
    run.detail.setdefault("held_games",{}).setdefault("www",{})[name]=_reason(error)


def _send(run,limit,expiry,turns,eligible,ready,apply):
    """照隊伍的順序一場一場送出並套用，最多 ``limit`` 場。回傳 {場次: 結果}；沒有結果的場次留在隊伍裡。

    ``ready(name)`` 回票；回 ``None`` 表示這一場現在送不了，不占名額。
    夠不夠時間與次數只在匯出清單的地方判斷一次（``SourceSession._fetch``）：不夠就沒有送出，順位不變，下一輪先送。
    每一場都是 2 次操作，隊首送不出去時後面的也一樣送不出去，所以直接停。

    送出後只有兩種錯會停掉這一輪剩下的：來源報錯或回應讀不懂（官網不能連續重試）與授權到期。收據、寫入的錯只影響那一場。
    寫入結果不明（``retain_lock``）一律往上拋。
    """
    results,exported={},0
    try:
        with job_source(broker.TOPIC,run.root) as source:
            while exported<limit and (name:=turns.next(eligible)) is not None:
                if (ticket:=ready(name)) is None:
                    continue
                session=source.session()       # 設定有問題就在這裡停，不會有任何一場被記成送過
                raw,digest=_scope_encoded(ticket:=_current_window(ticket,expiry))
                turns.start(name)
                try:
                    packet=broker.execute(raw,digest,session,on_export=lambda name=name:turns.sent(name))
                except (ReplayError,*UNEXPECTED):
                    if turns.state.get("trying")==name:      # 沒有匯出
                        if session.short:
                            turns.keep()
                            raise ValueError("www_source_budget_exhausted") from None
                        turns.sent(name)                     # 其他原因再試也一樣，換別場先
                    raise
                exported+=1
                try:
                    identifier=_unseen(run,_exact_receipt(packet))
                    results[name]=apply(ticket,digest,packet)
                except UNEXPECTED as error:
                    if run.retain_lock:
                        raise
                    _hold(run,name,error)
                    continue
                run.accepted_www_receipts.add(identifier)
    except (ReplayError,*UNEXPECTED) as error:
        if run.retain_lock:
            raise
        run.detail.setdefault("held_lanes",{})["www"]=_reason(error)
    return results


def run_box(run,state,work,expiry,save,*,eligible,allowed,limit=2):
    """官網 box 補件。``work`` 是這一輪看過的場次；之前還缺的不必再出現在 ``work`` 也會排到。回 0 或 69。"""
    turns=Turns(state,save)
    verified=state.setdefault("verified",{})
    tickets={}

    def plan(games):
        planned,refused=box.plan_missing(run,games)
        for key,error in refused.items():
            _hold(run,key,error)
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
    results=_send(run,limit,expiry,turns,eligible,ready,apply)
    for name,row in results.items():
        if row["rc"]==0:
            # Only the successful, independently verified canonical commit advances this memory.
            verified[name]=row["reference"]
            turns.done(name)
    if results:
        run.detail["www_results"]=list(results.values())
    save()
    run.detail["still_queued"]={"www":len(turns.waiting)}
    held=any("www" in run.detail.get(where,{}) for where in ("held_games","held_lanes"))
    return 69 if held or any(row["rc"]!=0 for row in results.values()) else 0
