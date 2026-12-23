"""Admit certified final Stats game data into the existing canonical Box tables."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import json
import re
from datetime import UTC, datetime, timedelta

import httpx
from psycopg import sql
from psycopg.rows import dict_row

from cpbl.db import conn
from cpbl.ingest import cpbl_gamelog as box
from cpbl.ingest import pa_build
from cpbl.ingest import vps_pitch_reconcile as raw
from cpbl.ingest import vps_www_residual as www
from cpbl.ingest.cpbl_pitch_tracking import UA, is_frozen
from cpbl.ingest.game_source_revisions import record_source_revision
from cpbl.ingest.live_game_worker import StatsLiveSource
from cpbl.ingest.vps_derived import (
    _assert_complete,
    _digest,
    _finish,
    _need,
    _still_current,
    _transaction,
)

REFEREE_FIELDS = {"主審":"head_umpire","一壘審":"first_umpire","二壘審":"second_umpire",
                  "三壘審":"third_umpire","左線審":"left_umpire","右線審":"right_umpire"}
LINE_FIELDS = {
    "game_scoreboard": ("year","kind_code","game_sno","team_no","inning_seq","visiting_home_type","team_name","score_cnt"),
    "batting_gamelog": ("year","kind_code","game_sno","hitter_acnt","hitter_name","visiting_home_type","plate_appearances",
                       "at_bats","hits","rbi","runs","singles","doubles","triples","home_runs","gidp","sac_hit","sac_fly",
                       "bb","ibb","hbp","so","sb","cs"),
    "pitching_gamelog": ("year","kind_code","game_sno","pitcher_acnt","pitcher_name","visiting_home_type","role_type",
                        "inning_pitched_cnt","inning_pitched_div3","plate_appearances","pitch_cnt","strike_cnt","hits",
                        "home_runs","bb","ibb","hbp","so","wild_pitch","balk","runs","earned_runs","relief_point"),
}
OBSERVATIONS = {"verified","reused"}


def _integer(value):
    _need(type(value) is int or isinstance(value,str) and re.fullmatch(r"[0-9]+",value),
          "stats_canonical_count")
    result=int(value)
    _need(result>=0,"stats_canonical_count")
    return result


def _identity(payload, game, target):
    year,kind,sno=game
    _need(type(payload) is dict and payload.get("GameId")==f"{year}-{kind}-{sno}"
          and payload.get("KindCode")==kind and type(payload.get("GameSno")) is int and payload["GameSno"]==sno
          and payload.get("GameStatus")=="FINISHED","stats_canonical_official_final")
    recorded=target["game_date"].isoformat()
    _need(isinstance(payload.get("PreExeDate"),str) and payload["PreExeDate"][:10]==recorded,  # pyright: ignore[reportIndexIssue]
          "stats_canonical_date_mismatch")
    for name,code,score in (("Visiting","away_team_code","away_score"),("Home","home_team_code","home_score")):
        side=payload.get(name)
        _need(type(side) is dict and type(side.get("Team")) is dict
              and side["Team"].get("Code")==target[code] and _integer(side.get("Score"))==target[score],  # pyright: ignore[reportAttributeAccessIssue]
              "stats_canonical_sides")


def _box_side(game, side, which):
    batting,pitching=side.get("Hitters"),side.get("Pitchers")
    _need(type(batting) is list and bool(batting) and type(pitching) is list and bool(pitching)
          and all(type(r) is dict and isinstance(r.get("HitterAcnt"),str) and r["HitterAcnt"] for r in batting)
          and all(type(r) is dict and isinstance(r.get("PitcherAcnt"),str) and r["PitcherAcnt"] for r in pitching),
          "stats_canonical_box_missing")
    logs={}
    for role,rows,predicate,parsed in (
        ("batting_gamelog",batting,box._BBOX_COLS,box._bbox_rows),
        ("pitching_gamelog",pitching,box._PBOX_COLS,box._pbox_rows),
    ):
        fields=LINE_FIELDS[role]
        parsed_rows=parsed(*game,[{**row,"VisitingHomeType":which} for row in rows])  # pyright: ignore[reportCallIssue, reportGeneralTypeIssues]
        logs[role]=[{k:v for k,v in zip(predicate.split(","),payload,strict=True) if k in fields}
                    for payload in parsed_rows]
        for row in logs[role]:
            _need(all(type(value) is int and value>=0 for value in
                      (row[col] for col in (pa_build.BOX_BATTING_FIELDS if role=="batting_gamelog"
                                            else pa_build.BOX_PITCHING_FIELDS).values())),
                  "stats_canonical_box_coverage")
    # Team H and R come independently from the same official response.
    for name,metric in (("HittingCnt","hits"),("Score","runs")):
        _need(sum(_integer(r[metric]) for r in logs["batting_gamelog"])==_integer(side.get(name)),
              "stats_canonical_team_totals")
    return logs


def _score_side(game, side, which):
    entries=side.get("InningScore")
    _need(type(entries) is list and bool(entries) and all(type(x) is dict for x in entries),
          "stats_canonical_scoreboard_missing")
    score=[(_integer(cell.get("Seq")),_integer(cell.get("Score"))) for cell in entries]  # pyright: ignore[reportAttributeAccessIssue]
    _need([key for key,_ in score]==list(range(1,len(score)+1)) and
          sum(n for _,n in score)==_integer(side["Score"]),"stats_canonical_scoreboard_coverage")
    result=[]
    for n,runs in score:
        result.append(dict(zip(LINE_FIELDS["game_scoreboard"],(*game,side["Team"]["Code"],n,which,
                           side["Team"].get("Name"),runs),strict=True)))
    return result


def _event_pair(game, payload, logs, authority):
    events=payload.get("LiveLog")
    _need(type(events) is list and bool(events) and all(type(x) is dict and x.get("MainEventNo") for x in events),
          "stats_canonical_livelog_missing")
    # When supplied on an event, the official scope must agree with the envelope.
    _need(all(e.get("KindCode",game[1])==game[1] and str(e.get("GameSno",game[2]))==str(game[2])  # pyright: ignore[reportAttributeAccessIssue]
              and str(e.get("Year",game[0]))==str(game[0]) for e in events),"stats_canonical_livelog_scope")  # pyright: ignore[reportAttributeAccessIssue]
    columns={"game_livelog":box._LL_COLS.split(","),"game_livelog_extra":box._LL_EXTRA_COLS.split(",")}
    primary=box._livelog_rows(*game,events)  # pyright: ignore[reportCallIssue]
    extra=box._livelog_extra_rows(*game,events)  # pyright: ignore[reportCallIssue]
    typed=[dict(zip(columns["game_livelog"],row,strict=True)) for row in primary]
    _need(len(primary)+len(extra)==len(events) and bool(typed),"stats_canonical_same_event_count")
    last=max(typed,key=pa_build.event_sort_key)  # pyright: ignore[reportArgumentType, reportCallIssue]
    _need((last["visiting_score"],last["home_score"])==(authority["away_score"],authority["home_score"]),
          "stats_canonical_final_event_score")
    taxonomy=pa_build.load_taxonomy()
    pas=pa_build.plate_appearances(*game,typed,taxonomy)  # pyright: ignore[reportCallIssue]
    bat,pit=pa_build.box_counts_from_pas(
        [(pa.hitter_acnt,pa.end_pitcher_acnt,pa.result_action) for pa in pas],taxonomy)
    for table,field,found,mapping in (
        ("batting_gamelog","hitter_acnt",bat,pa_build.BOX_BATTING_FIELDS),
        ("pitching_gamelog","pitcher_acnt",pit,pa_build.BOX_PITCHING_FIELDS),
    ):
        expected={row[field]:row for row in logs[table]}
        _need(set(found)<=set(expected),"stats_canonical_livelog_players")
        for player,row in expected.items():
            actual=found.get(player,{})
            _need(all(actual.get(metric,0)==row[col] for metric,col in mapping.items()),
                  "stats_canonical_livelog_box_mismatch")
    return {"columns":columns,"data":{"game_livelog":[list(row) for row in primary],"game_livelog_extra":[list(row) for row in extra]},
            "source_sha256":_digest(events),"unstated_fields":box.unstated_fields(events)}  # pyright: ignore[reportArgumentType]


def project(game, payload, target):
    """Return trusted exact common columns and a separate full-event proof when available."""
    _identity(payload,game,target)
    planned={name:[] for name in LINE_FIELDS}
    pending=[]
    for name,side in (("Visiting","1"),("Home","2")):
        try:
            planned["game_scoreboard"]+=_score_side(game,payload[name],side)
        except ValueError as error:
            pending.append(str(error))
        try:
            for table,rows in _box_side(game,payload[name],side).items():
                planned[table]+=rows
        except ValueError as error:
            pending.append(str(error))
    for table,rows in planned.items():
        # Never publish an incomplete side as a whole observation or infer missing row identities.
        if {row["visiting_home_type"] for row in rows}!={"1","2"}:
            planned[table]=[]
            continue
        keys=www._names(table)
        _need(len({tuple(row[name] for name in keys) for row in rows})==len(rows),"stats_canonical_duplicate")
    pair=None
    if all(planned.values()):
        try:
            pair=_event_pair(game,payload,planned,target)
        except ValueError as error:
            pending.append(str(error))
    return planned,pair,pending


def _referees(c,game,payload):
    values={}
    for item in payload.get("Referee") or []:
        if not isinstance(item,dict):
            continue
        field=REFEREE_FIELDS.get(item.get("Job"))  # pyright: ignore[reportArgumentType]
        name=item.get("Name")
        if field and isinstance(name,str) and name.strip():
            _need(field not in values or values[field]==name, "stats_canonical_referee_conflict")
            values[field]=name
    if not values:
        return 0
    # Initial row has only proven named officials; WWW can fill weather/attendance later.
    keys=("year","kind_code","game_sno",*values)
    q=sql.SQL("INSERT INTO cpbl.game_detail AS t ({fields}) VALUES ({params}) "
              "ON CONFLICT (year,kind_code,game_sno) DO UPDATE SET {update} WHERE {changed}").format(
        fields=sql.SQL(",").join(map(sql.Identifier,keys)),
        params=sql.SQL(",").join(sql.Placeholder()*len(keys)),
        update=sql.SQL(",").join(sql.SQL("{0}=COALESCE(t.{0},EXCLUDED.{0})").format(sql.Identifier(k)) for k in values),
        changed=sql.SQL(" OR ").join(sql.SQL("t.{} IS NULL").format(sql.Identifier(k)) for k in values))
    return c.execute(q,(*game,*values.values())).rowcount


def _fill(connection, table, game, records):
    if not records:
        return False,0
    keys=www._names(table)
    columns=LINE_FIELDS[table]
    before=www._selected(connection,table,game,columns)
    wanted={www._record_key(row,keys):row for row in records}
    overlap=False
    for current in before:
        row=wanted.get(www._record_key(current,keys))
        if row is None or any(value is not None and row[k] is not None and row[k]!=value
                              for k,value in current.items()):
            overlap=True
    fields=[name for name in columns if name not in keys]
    q=sql.SQL("""INSERT INTO {table} AS t ({cols}) VALUES ({args})
              ON CONFLICT ({keys}) DO UPDATE SET {updates}
                 WHERE {changed}""").format(
        table=sql.Identifier("cpbl",table),cols=sql.SQL(",").join(map(sql.Identifier,columns)),
        args=sql.SQL(",").join(sql.Placeholder()*len(columns)),
        keys=sql.SQL(",").join(map(sql.Identifier,keys)),
        updates=sql.SQL(",").join(sql.SQL("{0}=COALESCE(t.{0},EXCLUDED.{0})").format(sql.Identifier(k)) for k in fields),
        changed=sql.SQL(" OR ").join(sql.SQL("(t.{0} IS NULL AND EXCLUDED.{0} IS NOT NULL)").format(sql.Identifier(k)) for k in fields))
    cur=connection.cursor()
    cur.executemany(q,[tuple(row[key] for key in columns) for row in records])
    return not overlap,cur.rowcount


def publish(c, game, payload):
    cur=c.cursor(row_factory=dict_row)
    pa_build.lock_game_for_build(cur,*game)
    _assert_complete(cur,game)
    cur.execute("""SELECT game_date,away_team_code,home_team_code,away_score,home_score FROM cpbl.games
                WHERE (year,kind_code,game_sno)=(%s,%s,%s)""",game)
    target=cur.fetchone()
    plan,pair,pending=project(game,payload,target)
    results={}
    for table,rows in plan.items():
        aligned,changed=_fill(c,table,game,rows)
        results[table]={"aligned":aligned,"changed":changed}
        if not aligned:
            pending.append(f"stats_canonical_preserve_{table}")
    if pair and all(item["aligned"] for item in results.values()):
        previous={table:www._selected(c,table,game,fields) for table,fields in pair["columns"].items()}
        same_event_version=www._pair(c,game,pair,previous,None)
        results["events"]=same_event_version
        if same_event_version=="verified":
            record_source_revision(year=game[0],kind_code=game[1],game_sno=game[2],source="scoreboard",
                                   outcome="available",row_count=len(plan["game_scoreboard"]),
                                   source_version=_digest(plan["game_scoreboard"]),
                                   detail={"origin":"stats-final"},connection=c)
        else:
            pending.append(same_event_version)
    officials=_referees(c,game,payload)
    return {"state":"pending" if pending else "verified","tables":results,"officials":officials,
            "held":sorted(set(pending))}


def _target_basis(c,game):
    # Derived exclusively from the already persisted schedule/result facts.
    rows=c.execute("""SELECT jsonb_build_array(game_date,away_team_code,home_team_code,away_score,home_score)
               FROM cpbl.games WHERE (year,kind_code,game_sno)=(%s,%s,%s)""",game).fetchall()
    return _digest(rows) if len(rows)==1 else None


def execute(run, policy, games, verified):
    """Use the finished-game entry once, then reuse its raw response for TrackMan."""
    if not policy["allow_stats"] or not games:
        return {}
    expiry=policy["expires_at"]
    fetch_by=min(expiry,run.now+timedelta(seconds=180))
    outcome={}
    candidates=[]
    with conn() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for game in games:
            if is_frozen(*game):
                continue
            name=f"{game[1]}-{game[2]}"
            earlier=verified.get(name,{})
            basis=_target_basis(c,game)
            if not basis:
                outcome[name]={"state":"pending","held":["stats_canonical_target_identity"]}
            elif not (earlier.get("basis")==basis and earlier.get("state")=="verified"
                and (game[1] not in ("A","D") or earlier.get("tracking",{}).get("state") in OBSERVATIONS)):
                candidates.append((name,game,basis,earlier))
    if not candidates:
        return outcome
    candidates.sort(key=lambda item: (item[3].get("checked_at",""), item[1]))
    for name,_game,_basis,previous in candidates:
        outcome[name]={**previous,"state":"pending","held":["stats_canonical_deferred_budget"]}
    with httpx.Client(headers={"User-Agent":UA},timeout=20.0,follow_redirects=False) as client:
        fetch=raw.stats_observer(StatsLiveSource(client))
        for name,game,basis,earlier in candidates[:min(8,policy["weekly"]["max_games"])]:
            if datetime.now(UTC)>=fetch_by:
                break
            _still_current(expiry)
            try:
                obj=fetch(f"{game[0]}-{game[1]}-{game[2]}")
            except httpx.HTTPError:
                outcome[name]={**earlier,"state":"pending","checked_at":run.now.isoformat(),
                               "held":["stats_canonical_source_unavailable"]}
                break
            payload=json.loads(obj.raw)
            with conn() as c:
                _transaction(c)
                try:
                    with c.transaction():
                        _need(_target_basis(c,game)==basis,"stats_canonical_target_changed")
                        detail=publish(c,game,payload)
                except ValueError as exc:
                    outcome[name]={**earlier,"state":"pending","checked_at":run.now.isoformat(),"held":[str(exc)]}
                    continue
                if game[1] in ("A","D"):
                    tracker=earlier.get("tracking",{})
                    prior=None
                    if tracker.get("state") in OBSERVATIONS:
                        prior=raw.VerifiedObservation(game,tracker["canonical_sha256"],tracker["raw_sha256"],
                                                       datetime.fromisoformat(tracker["observed_at"]),
                                                       tracker["tracking_equipment"])
                    try:
                        with c.transaction():
                            detail["tracking"]=raw.reconcile_game(c,game,approved_games={game},
                                                                  cached=obj,prior=prior,require_refresh=True)
                    except ValueError as error:
                        detail["tracking"]={"state":"pending","reason":str(error)}
                elif payload.get("SkipTrackman") is True and not raw.pitch.parse_pitches(payload.get("LiveLog") or [],game[1]):
                    detail["tracking"]={"state":"verified","game":list(game),"raw_sha256":obj.sha256,
                                        "tracking_equipment":"unsupported","observed_at":datetime.now(UTC).isoformat()}
                _still_current(expiry)
                _finish(run,c)
                detail.update(basis=basis,checked_at=run.now.isoformat())
                outcome[name]=detail
                run.detail["stats_canonical"]=outcome
    return outcome
