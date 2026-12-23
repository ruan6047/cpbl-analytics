"""Apply authenticated, exact WWW Box supplements under the shared VPS writer fence."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from cpbl.db import conn
from cpbl.ingest import pa_build, pi_www_residual
from cpbl.ingest.cpbl_pitch_tracking import is_frozen
from cpbl.ingest.daily_derived_handoff import _apply
from cpbl.ingest.game_source_revisions import record_source_revision
from cpbl.ingest.vps_derived import SHA, _assert_complete, _digest, _finish, _need, _transaction
from cpbl.ingest.vps_weekly_pitches import _document
from cpbl.ingest.weekly_box_handoff import TABLES

PAIR = ("game_livelog","game_livelog_extra")
SCOPE = ("year","kind_code","game_sno")


def _names(table):
    if table == "game_detail":
        return SCOPE
    count,names = TABLES[table]
    return tuple(names.split(","))[:count]


def _selected(connection, table, game, columns=None):
    keys = _names(table)
    query=sql.SQL("SELECT {cols} FROM {table} WHERE (year,kind_code,game_sno)=(%s,%s,%s) ORDER BY {keys}").format(
        cols=sql.SQL(",").join(map(sql.Identifier,columns)) if columns else sql.SQL("*"),
        table=sql.Identifier("cpbl",table), keys=sql.SQL(",").join(map(sql.Identifier,keys)))
    cur=connection.cursor(row_factory=dict_row)
    cur.execute(query,game)
    return cur.fetchall()


def capture_reference(connection, ticket):
    """Fingerprint canonical target fields/rows, before the trusted party binds the Pi ticket."""
    game=tuple(ticket["game"])
    out={}
    for table, fields in ticket["fields"].items():
        out[table]=_selected(connection,table,game,(*_names(table),*fields))
    if ticket["event_pair"]:
        for table in PAIR:
            fields=TABLES[table][1].split(",")
            out[table]=_selected(connection,table,game,fields)
    return _digest(out),out


def _record_key(row, keys):
    return tuple(row[key] for key in keys)


def _scalar(connection, game, allowed, rows, previous):
    wrote=held=unobserved=0
    for table, fields in allowed.items():
        entries=rows.get(table,[])
        _need(table in allowed and type(entries) is list,"www_receiver_table")
        keys=_names(table)
        base={_record_key(row,keys):row for row in previous[table]}
        seen=set()
        wanted={(key,field) for key,row in base.items() for field in fields if row[field] is None
                and field not in ("left_umpire","right_umpire")}
        if table=="game_detail" and not base:
            wanted|={(game,field) for field in fields if field not in ("left_umpire","right_umpire")}
        for row in entries:
            _need(type(row) is dict and set(row)=={"key","values"} and type(row["key"]) is list,
                  "www_receiver_row")
            values=row["values"]
            key=tuple(row["key"])
            _need(len(key)==len(keys) and key[:3]==game and key not in seen and
                  all(type(value) in (str,int) for value in key) and type(values) is dict
                  and values and set(values)<=set(fields)
                  and all(type(value) in (str,int,bool,float) for value in values.values()),"www_receiver_scope")
            seen.add(key)
            wanted.difference_update((key,field) for field in values)
            if key not in base:
                if table!="game_detail":
                    held+=len(values)
                    continue
                # An authenticated ticket can seed a metadata row for this already validated game.
                # Every column is still observed and admitted solely by the ticket field mask.
                columns=(*keys,*values)
                insert=sql.SQL("""INSERT INTO cpbl.game_detail ({fields}) VALUES ({args})
                                  ON CONFLICT (year,kind_code,game_sno) DO NOTHING""").format(
                    fields=sql.SQL(",").join(map(sql.Identifier,columns)),
                    args=sql.SQL(",").join(sql.Placeholder()*len(columns)))
                _need(connection.execute(insert,(*key,*values.values())).rowcount==1,
                      "www_receiver_reference_changed")
                wrote+=len(values)
                continue
            for field,value in values.items():
                old=base[key][field]
                if old is not None:
                    held+=int(old!=value)
                    continue
                where=sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(name)) for name in keys)
                q=sql.SQL("UPDATE {table} SET {field}=%s WHERE {where} AND {field} IS NULL").format(
                    table=sql.Identifier("cpbl",table),field=sql.Identifier(field),where=where)
                _need(connection.execute(q,(value,*key)).rowcount==1,"www_receiver_reference_changed")
                wrote+=1
        unobserved+=len(wanted)
    return {"filled":wrote,"held":held,**({"unobserved":unobserved} if unobserved else {})}


def _typed(connection, table, raw, fields, game):
    keys=_names(table)
    records={}
    for row in raw:
        _need(type(row) in (list,tuple) and len(row)==len(fields),"www_receiver_event_row")
        obj=dict(zip(fields,row,strict=True))
        key=_record_key(obj,keys)
        _need(key[:3]==game and all(type(value) in (int,str) for value in key)
              and key not in records,"www_receiver_event_key")
        records[key]=obj
    ident=sql.SQL(",").join(map(sql.Identifier,fields))
    q=sql.SQL("SELECT {cols} FROM jsonb_populate_recordset(NULL::{table}, %s)").format(
        cols=ident,table=sql.Identifier("cpbl",table))
    cur=connection.cursor(row_factory=dict_row)
    cur.execute(q,(Jsonb(list(records.values())),))
    typed={_record_key(row,keys):row for row in cur.fetchall()}
    _need(set(typed)==set(records),"www_receiver_event_cast")
    return typed


def _pair(connection, game, block, previous, correction_source):
    _need(type(block) is dict and set(block)-{"unstated_fields"}=={"columns","data","source_sha256"}
          and all(type(block[name]) is dict and set(block[name])==set(PAIR) for name in ("columns","data"))  # pyright: ignore[reportArgumentType]
          and type(block["source_sha256"]) is str and SHA.fullmatch(block["source_sha256"]),
          "www_receiver_event_shape")
    typed={}
    drift=False
    for table in PAIR:
        fields=TABLES[table][1].split(",")
        _need(block["columns"][table]==fields and type(block["data"][table]) is list,"www_receiver_event_layout")  # pyright: ignore[reportIndexIssue]
        typed[table]=_typed(connection,table,block["data"][table],fields,game)  # pyright: ignore[reportIndexIssue]
        keys=_names(table)
        for row in previous[table]:
            found=typed[table].get(_record_key(row,keys))
            if found is None or any(val is not None and found[key]!=val for key,val in row.items()):
                drift=True
    _need(bool(typed[PAIR[0]]) and all(key[:4] in typed[PAIR[0]] for key in typed[PAIR[1]]),
          "www_receiver_event_pair")
    if drift and correction_source != block["source_sha256"]:
        return "held_unapproved_correction"
    if drift:
        connection.execute("DELETE FROM cpbl.game_livelog_extra WHERE (year,kind_code,game_sno)=(%s,%s,%s)",game)
    _need(set(typed[PAIR[0]]) >= {_record_key(row,_names(PAIR[0])) for row in previous[PAIR[0]]},
          "www_receiver_primary_deletion")
    for table in PAIR:
        count,declared=TABLES[table]
        _apply(connection,table,declared.split(","),count,list(typed[table].values()),insert=True)
        fields=declared.split(",")
        persisted={_record_key(row,_names(table)):row for row in _selected(connection,table,game,fields)}
        _need(persisted==typed[table],"www_receiver_event_readback")
    cur=connection.cursor(row_factory=dict_row)
    sha,num,_=pa_build._livelog_manifest(pa_build._fetch_events(cur,*game))
    record_source_revision(year=game[0],kind_code=game[1],game_sno=game[2],source="livelog",
                           outcome="available",row_count=num,source_version=block["source_sha256"],  # pyright: ignore[reportArgumentType]
                           detail={"livelog_manifest_sha256":sha,"livelog_manifest_rows":num,
                                   "livelog_residual_rows":0,"livelog_writer":pa_build.LIVELOG_WRITER_VERSION,
                                   # 改版前產生的收件沒有這一項：照收，只是之後不能拿來證明更正。
                                   **{key:block[key] for key in ("unstated_fields",) if key in block}},
                           connection=connection)
    return "verified"


def execute(run,args):
    ticket_raw=_document(Path(args.ticket),args.ticket_sha256,8192)
    payload=_document(Path(args.packet),args.packet_sha256,16*1024*1024)
    ticket=pi_www_residual.read_ticket(ticket_raw,args.ticket_sha256,run.now)
    return apply_bound(run,ticket,args.ticket_sha256,json.loads(payload),args.event_source_sha256)


def apply_bound(run,ticket,ticket_sha256,item,correction_source=None):
    _need(type(item) is dict and set(item)=={"version","source_id","ticket_sha256","game","reference_sha256",
                                            "raw_sha256","observed_at","residual_rows","event_pair"}
          and type(item["version"]) is int and item["version"]==1 and item["source_id"]=="pi-www"
          and item["ticket_sha256"]==ticket_sha256 and item["game"]==ticket["game"]
          and item["reference_sha256"]==ticket["reference_sha256"]
          and type(item["raw_sha256"]) is str and SHA.fullmatch(item["raw_sha256"]),"www_receiver_manifest")
    first,last,seen=map(datetime.fromisoformat,(ticket["start"],ticket["end"],item["observed_at"]))
    _need(seen.utcoffset() is not None and first<=seen<=run.now<last,"www_receiver_observation_window")
    game=tuple(ticket["game"])
    _need(game[0]==run.now.year and not is_frozen(*game),"www_receiver_game_scope")
    with conn() as c:
        _transaction(c)
        cur=c.cursor(row_factory=dict_row)
        pa_build.lock_game_for_build(cur,*game)
        _assert_complete(cur,game)
        digest,previous=capture_reference(c,ticket)
        _need(digest==ticket["reference_sha256"],"www_receiver_reference_changed")
        rows=item["residual_rows"]
        _need(type(rows) is dict and set(rows)<=set(ticket["fields"]),"www_receiver_tables")
        scalar=_scalar(c,game,ticket["fields"],rows,previous)
        state="not_requested"
        if item["event_pair"] is not None:
            _need(ticket["event_pair"],"www_receiver_unrequested_pair")
            state=_pair(c,game,item["event_pair"],previous,correction_source)
        elif ticket["event_pair"]:
            state="held_no_pair"
        _need(datetime.now(last.tzinfo)<last,"www_receiver_expired")
        _finish(run,c)
    run.detail["www_result"]={**scalar,"events":state,"source_sha256":item["raw_sha256"]}
    return 69 if scalar["held"] or scalar.get("unobserved") or state.startswith("held") else 0


def execute_queue(run, queue, approved_year):
    """Process only root-admitted receipts. Uploader paths never grant authority."""
    import os
    import stat
    from types import SimpleNamespace

    from cpbl.ingest.vps_season_pipeline import ledger_path, load_ledger, save_ledger

    if run.now.year != approved_year:
        run.detail.update(skipped=True,reason="www_year_outside_authority")
        return 0
    root=queue.lstat()
    _need(queue.is_absolute() and queue.resolve()==queue and stat.S_ISDIR(root.st_mode)
          and root.st_uid==0 and root.st_gid==os.getgid() and stat.S_IMODE(root.st_mode)==0o750,
          "www_receiver_queue_identity")
    ledger=ledger_path(run,"www-box",approved_year)
    done=load_ledger(ledger)
    results={}
    tasks=[]
    for card in sorted(queue.glob("*.ready")):
        _need(len(tasks)<100,"www_receiver_queue_cap")
        if SHA.fullmatch(card.stem) and card.stem not in done:
            tasks.append(card)
    for card in tasks[:4]:
        s=card.lstat()
        _need(stat.S_ISREG(s.st_mode) and card.resolve()==card and s.st_uid==0 and s.st_gid==os.getgid()
              and stat.S_IMODE(s.st_mode)==0o440 and s.st_nlink==1 and 0<s.st_size<=8192,
              "www_receiver_ready_identity")
        raw=card.read_bytes()
        _need(sha256(raw).hexdigest()==card.stem,"www_receiver_ready_digest")
        item=json.loads(raw)
        _need(type(item) is dict and set(item)=={"ticket_sha256","packet_sha256","event_source_sha256"}
              and all(type(item[name]) is str and SHA.fullmatch(item[name]) for name in ("ticket_sha256","packet_sha256"))  # pyright: ignore[reportArgumentType, reportCallIssue]
              and (item["event_source_sha256"] is None or
                   (isinstance(item["event_source_sha256"],str) and SHA.fullmatch(item["event_source_sha256"]))),
              "www_receiver_ready_scope")
        files={}
        for label in ("ticket","packet"):
            path=queue/f"{item[label+'_sha256']}.{label}.json"
            info=path.lstat()
            _need(stat.S_ISREG(info.st_mode) and path.resolve()==path and info.st_uid==0
                  and info.st_gid==os.getgid() and stat.S_IMODE(info.st_mode)==0o440,
                  "www_receiver_payload_identity")
            files[label]=path
        code=execute(run,SimpleNamespace(**item,**files))  # pyright: ignore[reportCallIssue]
        done[card.stem]=code
        results[card.stem]=run.detail["www_result"]
        save_ledger(ledger,done)
    run.detail["www_results"]=results
    return 69 if any(value for key,value in done.items() if key in results) else 0


def plan_missing(run, games):
    """Prepare exact reference-bound tickets for every completed game given (at most 30).

    回傳（票, {場次: 錯誤}）。一場製票失敗只影響那一場；已完賽而兩邊都沒有它，就是不缺。
    每輪能送幾張由呼叫端決定（``vps_pi_pipeline.Turns``）；這裡先截斷的話，後面的場次永遠不會被看到。

    The trusted issuer still controls the Pi identity and delivery and supplies the external digest.
    Merely returning a ticket here does not place it in the trusted queue.
    """
    if not games:
        return [],{}
    result,refused=[],{}
    with conn() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur=c.cursor(row_factory=dict_row)
        for game in games[:30]:
            try:
                _assert_complete(cur,game)
            except ValueError:
                continue
            try:
                ticket=_plan(c,cur,run,game)
            except (ValueError,TypeError,LookupError) as error:
                refused[f"{game[1]}-{game[2]}"]=error
                continue
            if ticket:
                result.append(ticket)
    return result,refused


def _plan(c, cur, run, game):
    """這一場還缺什麼；不缺回 ``None``。"""
    from datetime import timedelta

    gaps={}
    for table,allowed in pi_www_residual.FIELDS.items():
        rows=_selected(c,table,game,(*_names(table),*sorted(allowed)))
        # Empty late-field sources never authorize fabricated zeros or full Box recreation.
        missing=sorted(name for name in allowed if any(row[name] is None for row in rows)
                       and (game[1] in ("C","E") or name not in ("left_umpire","right_umpire")))
        if not rows and table=="game_detail":
            missing=["attendance","game_time","weather_desc"]
        if missing:
            gaps[table]=missing
    cur.execute("""SELECT 1 FROM cpbl.game_livelog WHERE (year,kind_code,game_sno)=(%s,%s,%s) LIMIT 1""",game)
    needs_events=cur.fetchone() is None
    if not gaps and not needs_events:
        return None
    ticket={"version":1,"source_id":"pi-www","game":list(game),"start":run.now.isoformat(),
            "end":(run.now+timedelta(minutes=20)).isoformat(),"fields":gaps,"event_pair":needs_events}
    ticket["reference_sha256"],_=capture_reference(c,ticket)
    return ticket
