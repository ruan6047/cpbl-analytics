"""Select and reconcile the ordinary A/D weekly workload in the existing VPS job."""

from datetime import date, datetime

import httpx

from cpbl.completion import daily_chain_completed_games_sql
from cpbl.ingest.cpbl_pitch_tracking import is_frozen
from cpbl.ingest.vps_pitch_reconcile import VerifiedObservation, reconcile_game, stats_observer
from cpbl.pitch_coverage import lagging_pitch_games_sql

KINDS = ("A", "D")
LEAGUE = {"A": "major", "D": "farm"}


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _bound(policy):
    year, recent, limit = (policy[key] for key in ("year", "recent_days", "max_games"))
    _need(type(policy.get("version")) is int and policy["version"]==1
          and type(year) is int and 1 <= year <= 32767 and policy.get("kinds")==list(KINDS)
          and type(recent) is int and recent>0 and type(limit) is int and limit>0, "vps_weekly_policy")
    return year,recent,limit


def _scope_key(key):
    year, kind, sno = key
    _need(type(year) is int and kind in KINDS and type(sno) is int and sno>0, "vps_weekly_key")
    return f"{year}-{kind}-{sno}"


def select_games(connection, as_of: date, policy, *, closed, recorded_pending=(), corrections=(), checked_on=None):
    """No whole-season rescrape: recent completed, retained pending, or an approved correction."""
    year,recent,limit=_bound(policy)
    if as_of.year!=year:
        return [],"year_outside_authority"
    _need(set(closed)<=set(LEAGUE.values()),"vps_weekly_closed_authority")
    kinds=[kind for kind in KINDS if LEAGUE[kind] not in closed]
    if not kinds:
        return [],"both_leagues_closed"
    records=connection.execute(
        f"SELECT g.year,g.kind_code,g.game_sno,max(g.game_date) "  # noqa: S608 — existing completion expression
        f"FROM cpbl.games g WHERE g.year=%s AND g.kind_code=ANY(%s) "
        f"AND g.game_date<=%s AND {daily_chain_completed_games_sql('g')} "
        "GROUP BY g.year,g.kind_code,g.game_sno",(year,kinds,as_of),
    ).fetchall()
    by_game={(y,kind,sno):game_day for y,kind,sno,game_day in records}
    checked = checked_on or {}
    urgent=set(corrections)
    pending=set(recorded_pending)
    _need(all(_scope_key(key) for key in urgent | pending),"vps_weekly_retry_scope")
    # Rotate eligible work through the bound cap. Permanent pending keys must not starve new finals.
    selected=sorted(((key,game_day) for key,game_day in by_game.items()
                     if not is_frozen(*key)
                     and (key in urgent or key in pending or (as_of-game_day).days<recent)),
                    key=lambda row:(checked.get(_scope_key(row[0]),""),row[0] not in urgent,
                                  row[0] not in pending,-row[1].toordinal(),row[0]))
    return [key for key,_ in selected[:limit]],"ready" if selected else "no_completed_work"


def _lagging(connection, as_of, policy, closed):
    year,recent,_=_bound(policy)
    if year!=as_of.year:
        return set()
    return {(year,kind,sno) for kind in KINDS if LEAGUE[kind] not in closed
            for (sno,) in connection.execute(lagging_pitch_games_sql(),(year,kind,recent)).fetchall()}


def execute(connection, as_of: date, policy, state, *, closed, source=None, cached=None, corrections=()):
    """Run within the existing shared lock. Persist returned state only after commit/native exit."""
    _need(type(state) is dict and type(state.get("verified",{})) is dict
          and type(state.get("pending",[])) is list and type(state.get("checked_on",{})) is dict,"vps_weekly_state")
    _need(set(closed)<=set(LEAGUE.values()),"vps_weekly_closed_authority")
    verified=dict(state.get("verified",{}))
    checked=dict(state.get("checked_on",{}))
    _need(all(type(value) is str and date.fromisoformat(value).isoformat()==value
              and date.fromisoformat(value)<=as_of for value in checked.values()), "vps_weekly_checked_on")
    pending={tuple(game) for game in state.get("pending",[]) if not is_frozen(*game)}
    corrections=frozenset(corrections) | _lagging(connection,as_of,policy,closed)
    games,reason=select_games(connection,as_of,policy,closed=closed,recorded_pending=pending,corrections=corrections,checked_on=checked)
    if not games:
        return {"state":"skipped","reason":reason,"games":[],"next_state":state}
    observe=stats_observer(source) if policy.get("allow_stats") is True and source is not None else None
    results=[]
    stopped=False
    for game in games:
        tag=_scope_key(game)
        earlier=verified.get(tag)
        prior=None if earlier is None else VerifiedObservation(
            game,earlier["canonical_sha256"],earlier["raw_sha256"],datetime.fromisoformat(earlier["observed_at"]),
            earlier["tracking_equipment"],
        )
        try:
            with connection.transaction():
                item=reconcile_game(connection,game,approved_games=games,prior=prior,
                                    cached=(cached or {}).get(game),observe=observe,require_refresh=game in corrections)
        except httpx.HTTPError as exc:
            # Hold this game and stop new requests for this cycle; independently cached games can still reconcile.
            observe,stopped=None,True
            checked[tag]=as_of.isoformat()
            item={"state":"pending","reason":type(exc).__name__,"game":list(game)}
        except ValueError as exc:
            message=str(exc)
            if not message.startswith(("vps_pitch_","weekly_pitches_")):
                raise
            item={"state":"pending","reason":message,"game":list(game)}
        results.append(item)
        # 來源停擺後沒問到的場次不算查過；算進去的話，下次排第一的又是讓來源報錯的那一場。
        if not (stopped and item["state"]=="pending"):
            checked[tag]=as_of.isoformat()
        if item["state"] in ("verified","reused"):
            verified[tag]=item
            pending.discard(game)
        elif item["state"]=="pending":
            pending.add(game)
        elif item["state"]=="frozen":
            pending.discard(game)
            verified.pop(tag,None)
    return {"state":"reconciled","games":results,
            "next_state":{"verified":verified,"pending":[list(key) for key in sorted(pending)],"checked_on":checked}}
