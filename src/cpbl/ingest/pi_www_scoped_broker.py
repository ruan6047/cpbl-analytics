"""Consume trusted WWW tickets through the existing Pi broker and preserve typed provenance."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import hashlib
import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from cpbl.completion import daily_chain_completed_games_sql
from cpbl.ingest import cpbl_fighting as fighting
from cpbl.ingest import pi_www_residual as residual
from cpbl.ingest import www_fetch
from cpbl.ingest._job_source import MIN_GAP_S, SourceSession
from cpbl.ingest._replay import ReplaySession

HEX = re.compile(r"[a-f0-9]{64}\Z")
PLAYER = re.compile(r"[A-Za-z0-9]{10}\Z")
TEAM = re.compile(r"[A-Za-z0-9]{1,16}\Z")
TOPIC = {"box":"weekly-box-revisions","career_matchup":"scrape-daily"}


def _need(check, reason):
    if not check:
        raise ValueError(reason)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _read_proof(path: Path):
    _need(path.resolve()==path and path.is_file() and not path.is_symlink(), "www_scope_proof_path")
    with path.open("rb") as stream:
        raw=stream.read(www_fetch.MAX_INDEX_BYTES+1)
    _need(0<len(raw)<=www_fetch.MAX_INDEX_BYTES,"www_scope_proof_size")
    return raw


def _time(value):
    instant=datetime.fromisoformat(value)
    _need(instant.utcoffset() is not None,"www_scope_clock")
    return instant


def _career_ticket(raw, approved_sha256, now):
    _need(_sha(raw)==approved_sha256,"www_career_ticket_digest")
    value=json.loads(raw)
    _need(type(value) is dict and set(value)=={"version","source_id","task","game","start","end",
          "reference_sha256","pairs"} and type(value["version"]) is int and value["version"]==1
          and value["source_id"]=="pi-www" and value["task"]=="career_matchup"
          and HEX.fullmatch(value["reference_sha256"]),"www_career_ticket")  # pyright: ignore[reportArgumentType, reportCallIssue]
    year,kind,sno=value["game"]  # pyright: ignore[reportGeneralTypeIssues]
    _need(type(year) is int and 1990<=year<=32767 and kind in ("A","D")
          and type(sno) is int and sno>0,"www_career_game")
    _need(_time(value["start"])<=now<_time(value["end"]),"www_career_window")
    pairs=value["pairs"]
    _need(type(pairs) is list and bool(pairs),"www_career_pairs")
    seen=set()
    for pair in pairs:  # pyright: ignore[reportGeneralTypeIssues]
        _need(type(pair) is dict and set(pair)=={"hitter_acnt","opponent_team_no","pitcher_acnts"},
              "www_career_pair_fields")
        hitter,team,pitchers=(pair[key] for key in ("hitter_acnt","opponent_team_no","pitcher_acnts"))
        _need(isinstance(hitter,str) and PLAYER.fullmatch(hitter)
              and isinstance(team,str) and TEAM.fullmatch(team) and type(pitchers) is list
              and bool(pitchers) and all(isinstance(p,str) and PLAYER.fullmatch(p) and p!=hitter for p in pitchers)
              and pitchers==sorted(set(pitchers)) and (hitter,team) not in seen,"www_career_pair_values")
        seen.add((hitter,team))
    return value


def make_career_ticket(connection, game, *, published_build_id, reference_sha256, start, end):
    """VPS trusted selector: derive exact pairs from the same admitted, published PA build."""
    year,kind,sno=game
    _need(type(year) is int and 1990<=year<=32767 and kind in ("A","D")
          and type(sno) is int and sno>0 and str(UUID(published_build_id))==published_build_id
          and HEX.fullmatch(reference_sha256) and start.utcoffset() is not None
          and end.utcoffset() is not None and start<end,"www_career_trusted_scope")
    confirmed=connection.execute(
        f"SELECT DISTINCT g.away_team_code,g.home_team_code FROM cpbl.games g "  # noqa: S608 — fixed completion contract
        f"WHERE (g.year,g.kind_code,g.game_sno)=(%s,%s,%s) AND {daily_chain_completed_games_sql('g')}",
        game,
    ).fetchall()
    if len(confirmed)!=1:
        return None
    away,home=confirmed[0]
    _need(isinstance(away,str) and isinstance(home,str) and TEAM.fullmatch(home)
          and TEAM.fullmatch(away) and away!=home,"www_career_trusted_teams")
    observations=connection.execute(
        """
        SELECT DISTINCT ll.hitter_acnt,ll.pitcher_acnt,ll.visiting_home_type
        FROM cpbl.game_recap_builds b
        JOIN cpbl.game_plate_appearances p ON p.build_id=b.build_id
        JOIN cpbl.game_pa_events e ON e.pa_row_id=p.pa_row_id
             AND (e.year,e.kind_code,e.game_sno)=(b.year,b.kind_code,b.game_sno)
        JOIN cpbl.game_livelog ll ON (ll.year,ll.kind_code,ll.game_sno)=(b.year,b.kind_code,b.game_sno)
             AND ll.main_event_no=e.event_no
        WHERE (b.year,b.kind_code,b.game_sno)=(%s,%s,%s) AND b.build_id=%s::uuid
          AND b.state='published' AND ll.is_change_player IS NOT TRUE
          AND ll.hitter_acnt IS NOT NULL AND ll.pitcher_acnt IS NOT NULL
        """,(*game,published_build_id),
    ).fetchall()
    pairs={}
    for hitter,pitcher,side in observations:
        _need(PLAYER.fullmatch(hitter) and PLAYER.fullmatch(pitcher) and hitter!=pitcher
              and side in ("1","2"),"www_career_pair_authority")
        pairs.setdefault((hitter,home if side=="1" else away),set()).add(pitcher)
    if not pairs:
        return None
    ticket={"version":1,"source_id":"pi-www","task":"career_matchup","game":list(game),
            "start":start.isoformat(),"end":end.isoformat(),"reference_sha256":reference_sha256,
            "pairs":[{"hitter_acnt":hitter,"opponent_team_no":team,"pitcher_acnts":sorted(pitchers)}
                      for (hitter,team),pitchers in sorted(pairs.items())]}
    return (json.dumps(ticket,sort_keys=True,separators=(",",":"))+"\n").encode()


def _career_requests(ticket):
    kind=ticket["game"][1]
    requests=[]
    checks={}
    last_hitter=None
    page=None
    for index,pair in enumerate(sorted(ticket["pairs"],key=lambda p:(p["hitter_acnt"],p["opponent_team_no"]))):
        hitter=pair["hitter_acnt"]
        if hitter!=last_hitter:
            page=f"fighter-page-{index}"
            requests.append({"id":page,"op":"page","path":f"/team/fighting?Acnt={hitter}",
                             "require":"getFightingScore: function"})
            last_hitter=hitter
        post=f"fighter-score-{index}"
        requests.append({"id":post,"op":"post","page":page,"api":fighting.SCORE_PATH,
            "form":{"acnt":hitter,"kindCode":kind,"year":str(fighting.YEAR_CAREER),
                    "fightingTeamNo":pair["opponent_team_no"],"fightingAcnt":""},
            "headers":{"RequestVerificationToken":{"$token":"getFightingScore"}}})
        checks[post]=pair
    return requests,checks


def _plan(raw_ticket, approved_sha256, task, now):
    _need(task in TOPIC,"www_scope_task")
    if task=="box":
        ticket=residual.read_ticket(raw_ticket,approved_sha256,now)
        return ticket,json.loads(residual.make_manifest(raw_ticket,approved_sha256,now))["requests"],{}
    ticket=_career_ticket(raw_ticket,approved_sha256,now)
    return ticket,*_career_requests(ticket)


def operations(raw_ticket: bytes, approved_sha256: str, *, task: str) -> int:
    """這張票要向官網送幾次操作；票或清單不合格就丟錯，什麼都不送。"""
    now=datetime.now(UTC)
    _,requests,_=_plan(raw_ticket,approved_sha256,task,now)
    www_fetch.validate_manifest({"schema":www_fetch.MANIFEST_SCHEMA,"manifest_id":"count",
        "window":{"start":now.isoformat(),"end":(now+timedelta(minutes=1)).isoformat()},
        "min_gap_s":MIN_GAP_S,"max_requests":len(requests),"requests":requests})
    return len(requests)


def affords(broker: SourceSession, end: datetime, count: int) -> bool:
    """這一輪剩下的額度夠不夠送 ``count`` 次：供給端的次數與秒數、票的期限，還要容得下清單規定的間隔。

    前兩項就是 :meth:`SourceSession._fetch` 送出前的判斷（期限取較早的），在這裡先看，不夠就不要動到這一場。
    """
    remaining=min(broker.deadline-time.monotonic(),(end-datetime.now(UTC)).total_seconds())
    return broker.room(count,remaining) and (count-1)*MIN_GAP_S<=remaining-10


def _fetch(broker, topic, requests, ticket, now, on_export=None):
    _need(isinstance(broker,SourceSession) and broker.source.job==topic,"www_scope_broker_topic")
    end=_time(ticket["end"])
    original_deadline,original_window=broker.deadline,broker.window_end
    remaining=(end-now).total_seconds()
    try:
        broker.deadline=min(original_deadline,time.monotonic()+remaining)
        broker.window_end=min(original_window,end)
        replay=broker._fetch(requests,on_export)
    finally:
        broker.deadline,broker.window_end=original_deadline,original_window
    # _fetch admits the stream only after raw wait0, authenticated delivery SHA, and original ReplaySession verification.
    _need(isinstance(replay,ReplaySession),"www_scope_broker_replay")
    index=replay.index
    manifest_id=index["manifest_id"]
    _need(re.fullmatch(re.escape(broker.source.prefix)+r"-[0-9]{4}",manifest_id)
          and index["complete"] is True and index["close_returned"] is True
          and index["stopped"] is None,"www_scope_broker_delivery")
    original=broker.originals/manifest_id/"manifest.json"
    raw=_read_proof(original)
    plan=www_fetch.parse_manifest(raw)
    _need(_sha(raw)==index["manifest_sha256"] and plan["requests"]==requests
          and _time(ticket["start"])<=_time(plan["window"]["start"])<_time(plan["window"]["end"])<=end,
          "www_scope_broker_manifest_binding")
    for row in index["entries"]:
        _need(_time(ticket["start"])<=_time(row["at"])<end,"www_scope_broker_observation_window")
    return replay


def _career_rows(ticket, checks, replay):
    table="batter_pitcher_matchups"
    columns=[part.strip() for part in fighting._COLS.split(",")]
    results={}
    pending=[]
    hashes={}
    for entry in replay.index["entries"]:
        if entry["op"]=="page":
            _need(entry.get("require_ok") is True and entry.get("http_status") in (None,200),"www_career_page")
            continue
        _need(entry.get("http_status")==200 and entry["id"] in checks,"www_career_response")
        wanted=checks[entry["id"]]
        raw=www_fetch.read_response(replay.bundle,entry)
        hashes[entry["id"]]=_sha(raw)
        response=json.loads(raw)
        _need(type(response) is dict and response.get("Success") is not False
              and type(response.get("FightingScore")) is str,"www_career_response_shape")
        rows=json.loads(response["FightingScore"] or "[]")
        _need(type(rows) is list and all(type(row) is dict and row.get("HitterAcnt")==wanted["hitter_acnt"]
                                          for row in rows),"www_career_hitter_identity")
        allowed=set(wanted["pitcher_acnts"])
        seen=set()
        for row in rows:
            if row.get("PitcherAcnt") not in allowed:
                continue
            record=fighting._to_record(row,fighting.YEAR_CAREER,ticket["game"][1])
            values={name:value for name,value in zip(columns[4:],record[4:],strict=True)
                    if value is not None and value!=""}
            if not values:
                continue
            key=record[:4]
            _need(key not in results or results[key]==values,"www_career_conflicting_row")
            results[key]=values
            seen.add(row["PitcherAcnt"])
        pending.extend({"hitter_acnt":wanted["hitter_acnt"],"pitcher_acnt":pitcher}
                       for pitcher in sorted(allowed-seen))
    return table,[{"key":list(key),"values":results[key]} for key in sorted(results)],pending,hashes


def execute(raw_ticket: bytes, approved_sha256: str, broker: SourceSession, *, task: str, on_export=None) -> dict:
    """Run once through the original bounded broker. Only the VPS writer may persist these rows."""
    now=datetime.now(UTC)
    ticket,requests,checks=_plan(raw_ticket,approved_sha256,task,now)
    replay=_fetch(broker,TOPIC[task],requests,ticket,now,on_export)
    index_raw=_read_proof(Path(replay.bundle)/"index.json")
    _need(json.loads(index_raw)==replay.index,"www_scope_index_drift")
    finished=datetime.now(UTC)
    _need(finished<_time(ticket["end"]),"www_scope_delivery_expired")
    proof={"manifest_id":replay.index["manifest_id"],"manifest_sha256":replay.index["manifest_sha256"],
           "index_sha256":_sha(index_raw),"raw_batch_waited":True,"raw_batch_rc":0}
    if task=="box":
        result=residual.project_verified(ticket,approved_sha256,finished,replay.bundle,replay.index)
    else:
        table,rows,pending,hashes=_career_rows(ticket,checks,replay)
        result={"version":1,"source_id":"pi-www","task":"career_matchup","game":ticket["game"],
                "ticket_sha256":approved_sha256,"reference_sha256":ticket["reference_sha256"],
                "observed_at":replay.index["ended_at"],"response_sha256":hashes,
                "residual_rows":{table:rows},"pending":pending}
    return {**result,"broker_proof":proof}
