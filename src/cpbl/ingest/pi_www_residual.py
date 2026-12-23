"""Pi acquisition and projection for one independently scoped WWW Box supplement."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from cpbl.ingest import cpbl_gamelog as box
from cpbl.ingest import www_fetch

HEX = re.compile(r"[a-f0-9]{64}\Z")
SOURCES = {
    "game_scoreboard": ("ScoreboardJson",box._SB_COLS,5,box._scoreboard_rows),
    "batting_gamelog": ("BattingJson",box._BBOX_COLS,4,box._bbox_rows),
    "pitching_gamelog": ("PitchingJson",box._PBOX_COLS,4,box._pbox_rows),
}
FIELDS = {
    "game_scoreboard": frozenset({"hitting_cnt","error_cnt"}),
    "batting_gamelog": frozenset({"errors","grand_slam","gw_rbi","uniform_no","role_type","is_mvp","total_bases"}),
    "pitching_gamelog": frozenset({"uniform_no","is_complete_game","is_shutout","max_speed","game_result"}),
    "game_detail": frozenset({"attendance","game_time","weather_code","weather_desc","head_umpire",
                             "first_umpire","second_umpire","third_umpire","left_umpire","right_umpire"}),
}
REFEREE = {
    "head_umpire":"HeadUmpire","first_umpire":"OneBaseReferee","second_umpire":"TwoBaseReferee",
    "third_umpire":"TrheeBaseReferee","left_umpire":"LeftFieldReferee","right_umpire":"RightFieldReferee",
}


def _need(condition, reason):
    if not condition:
        raise ValueError(reason)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _bytes(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False,default=str)+"\n").encode()


def read_ticket(raw: bytes, approved_sha256: str, now: datetime):
    _need(_sha(raw)==approved_sha256,"www_residual_ticket_digest")
    ticket=json.loads(raw)
    _need(type(ticket) is dict and set(ticket)=={
        "version","source_id","game","start","end","reference_sha256","fields","event_pair",
    } and type(ticket["version"]) is int and ticket["version"]==1
          and ticket["source_id"]=="pi-www" and HEX.fullmatch(ticket["reference_sha256"]),"www_residual_ticket")  # pyright: ignore[reportArgumentType, reportCallIssue]
    year,kind,sno=ticket["game"]  # pyright: ignore[reportGeneralTypeIssues]
    _need(type(year) is int and 1990<=year<=32767 and kind in ("A","D","C","E")
          and type(sno) is int and sno>0,"www_residual_game")
    first,last=(datetime.fromisoformat(ticket[key]) for key in ("start","end"))  # pyright: ignore[reportArgumentType]
    _need(first.utcoffset() is not None and last.utcoffset() is not None and now.utcoffset() is not None
          and first<=now<last,"www_residual_window")
    fields=ticket["fields"]
    pair=ticket["event_pair"]
    _need(type(fields) is dict and fields.keys()<=FIELDS.keys()
          and all(type(names) is list and bool(names) and names==sorted(set(names)) and set(names)<=FIELDS[table]  # pyright: ignore[reportArgumentType]
                  for table,names in fields.items()) and type(pair) is bool
          and (fields or pair),"www_residual_scope")
    return ticket


def make_manifest(raw: bytes, approved_sha256: str, now: datetime):
    """Use the original authenticated WWW worker: one scoped page and its original getlive operation."""
    ticket=read_ticket(raw,approved_sha256,now)
    year,kind,sno=ticket["game"]  # pyright: ignore[reportGeneralTypeIssues]
    manifest={"schema":www_fetch.MANIFEST_SCHEMA,"manifest_id":"www-residual-"+approved_sha256[:20],
              "window":{"start":ticket["start"],"end":ticket["end"]},
              "min_gap_s":1,"max_requests":2,
              "requests":[{"id":"box-page","op":"page","path":f"/box?year={year}&KindCode={kind}&gameSno={sno}"},
                          {"id":"box-getlive","op":"post","page":"box-page","api":"/box/getlive",
                           "form":{"Year":str(year),"KindCode":kind,"GameSno":str(sno)},
                           "headers":{"RequestVerificationToken":{"$token":"B"}}}]}
    www_fetch.validate_manifest(manifest)
    return _bytes(manifest)


def _identity(row, game):
    year,kind,sno=game
    return (type(row) is dict and str(row.get("Year"))==str(year) and row.get("KindCode")==kind
            and type(row.get("GameSno")) in (int,float,str) and str(row["GameSno"]) in (str(sno),f"{sno}.0"))


def _array(payload, name, game):
    raw=json.loads(payload.get(name) or "[]")
    _need(type(raw) is list and all(_identity(row,game) for row in raw),"www_residual_same_game_rows")
    return raw


def _details(data, game):
    # The WWW wrapper can return the previous game in GameDetailJson. Only CurtGameDetailJson is admitted.
    row=json.loads(data.get("CurtGameDetailJson") or "{}")
    if type(row) is list:
        _need(len(row)<=1,"www_residual_ambiguous_detail")
        row=row[0] if row else {}
    if not row:
        return {}
    _need(_identity(row,game),"www_residual_same_game_detail")
    fields={col:row.get(source) for col,source in REFEREE.items()}
    fields.update(weather_desc=row.get("WeatherDesc"),weather_code=row.get("WeatherCode"))
    audience=row.get("AudienceCnt")
    if type(audience) is int and audience>0:
        fields["attendance"]=audience
    duration=row.get("GameDuringTime")
    if isinstance(duration,str) and re.fullmatch(r"[0-9]{2}[0-5][0-9]00",duration) and duration!="000000":
        fields["game_time"]=duration[:2]+":"+duration[2:4]
    if type(fields["weather_code"]) is int:
        fields["weather_code"]=str(fields["weather_code"])
    return {col:value for col,value in fields.items()
            if (type(value) is str and value.strip()) or type(value) is int}


def _scalar_rows(schema, count, records, fields):
    header=schema.split(",")
    indexes=[header.index(name) for name in fields]
    selected={}
    for raw in records:
        key=tuple(raw[:count])
        _need(key not in selected,"www_residual_duplicate_key")
        selected[key]={"key":list(key),"values":{
            field:raw[index] for field,index in zip(fields,indexes,strict=True)
            if raw[index] is not None and raw[index]!=""
        }}
    return [item for item in selected.values() if item["values"]]


def project(raw_ticket: bytes, approved_sha256: str, now: datetime, folder: Path, manifest_raw: bytes):
    """Use an already fetched, verified worker bundle. Emit observations; never write database rows."""
    ticket=read_ticket(raw_ticket,approved_sha256,now)
    _need(manifest_raw==make_manifest(raw_ticket,approved_sha256,now),"www_residual_manifest_binding")
    index=www_fetch.verify_bundle(folder,manifest_raw,require_complete=True)
    return project_verified(ticket,approved_sha256,now,folder,index)


def project_verified(ticket, approved_sha256, now, folder, index):
    """Use an index authenticated by the original broker before projection."""
    page,got=index["entries"]
    _need(page.get("http_status") in (None,200) and page.get("require_ok") is True
          and got.get("http_status")==200,"www_residual_source_not_ready")
    clock=datetime.fromisoformat(got["at"])
    _need(clock.utcoffset() is not None and datetime.fromisoformat(ticket["start"])<=clock<=now
          and clock<datetime.fromisoformat(ticket["end"]),"www_residual_observation_window")
    src=www_fetch.read_response(folder,got)
    payload=json.loads(src)
    _need(type(payload) is dict and payload.get("Success") is True,"www_residual_source_shape")
    game=ticket["game"]
    rows={}
    for table,fields in ticket["fields"].items():
        if table=="game_detail":
            details=_details(payload,game)
            values={field:details[field] for field in fields if field in details}
            rows[table]=[{"key":game,"values":values}] if values else []
        else:
            name,columns,nkeys,parse=SOURCES[table]
            parsed=parse(*game,_array(payload,name,game))  # pyright: ignore[reportCallIssue]
            rows[table]=_scalar_rows(columns,nkeys,parsed,fields)
    events=None
    if ticket["event_pair"]:
        raw=_array(payload,"LiveLogJson",game)
        if raw:
            main,extra=box._livelog_rows(*game,raw),box._livelog_extra_rows(*game,raw)  # pyright: ignore[reportCallIssue]
            _need(bool(main) and len(main)+len(extra)==sum(bool(row.get("MainEventNo")) for row in raw),  # pyright: ignore[reportAttributeAccessIssue]
                  "www_residual_event_pair_count")
            events={"columns":{"game_livelog":box._LL_COLS.split(","),
                               "game_livelog_extra":box._LL_EXTRA_COLS.split(",")},
                    "data":{"game_livelog":main,"game_livelog_extra":extra},
                    "source_sha256":_sha(_bytes(raw)),"unstated_fields":box.unstated_fields(raw)}  # pyright: ignore[reportArgumentType]
    return {"version":1,"source_id":"pi-www","ticket_sha256":approved_sha256,"game":game,
            "reference_sha256":ticket["reference_sha256"],"raw_sha256":_sha(src),
            "observed_at":clock.isoformat(),"residual_rows":rows,"event_pair":events}
