"""Daily PostgreSQL-derived PA/labels and product scalar Stats on the shared VPS writer."""

from __future__ import annotations

from datetime import datetime, timedelta

import httpx
from psycopg.rows import dict_row

from cpbl import season_close
from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn
from cpbl.ingest import advanced_snapshot as snapshot
from cpbl.ingest import cpbl_advanced as advanced
from cpbl.ingest import vps_derived as derived
from cpbl.ingest.cpbl_pitch_tracking import is_frozen


def _recent(year, kinds, day):
    if not kinds:
        return []
    done = completed_games_sql_with_evidence("g")
    with conn() as c:
        c.execute("SET TRANSACTION READ ONLY")
        rows = c.execute(
            f"""SELECT g.year,g.kind_code,g.game_sno
                 FROM cpbl.games g WHERE g.year=%s AND g.kind_code=ANY(%s)
                     AND g.game_date BETWEEN %s AND %s AND {done}
                 ORDER BY g.kind_code,g.game_sno""",  # pyright: ignore[reportArgumentType]  SQL 只由模組常數組成
            (year, kinds, day - timedelta(days=1), day),
        ).fetchall()
    return [key for key in rows if not is_frozen(*key)]


def _zero_pitches(updates, now):
    """這一輪官方確認「已完賽、逐球 0 筆、沒標示略過」的場次。

    抓取失敗或排不進本輪的場次會帶著舊的觀測，所以要核對觀測時間；讀不出來、來源不一致、未完賽都不算。
    """
    found = set()
    for name, item in updates.items():
        seen = item.get("tracking") or {}
        if (seen.get("reason") == "final_zero_pending" and "observed_at" in seen
                and datetime.fromisoformat(seen["observed_at"]) >= now):
            found.add(name)
    return frozenset(found)


def _changed_inputs(recent, ledger, *, label_enabled, pa_enabled, no_equipment, zero_pitches=frozenset()):
    from cpbl.models import pitch_type

    result = {"labels": {}, "pa": {}}
    pending = {}
    with conn() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        cur = c.cursor(row_factory=dict_row)
        # Preserved season-pooling semantics for model inputs. Only complete,
        # changed games in the current batch are eligible for label writes.
        games = {kind: pitch_type._complete_games(recent[0][0], kind, connection=c)
                 for kind in ("A", "D")} if recent and label_enabled else {}
        for key in recent:
            name = f"{key[1]}-{key[2]}"
            checks = []
            if label_enabled and key[1] in games and key[2] in games[key[1]]:
                checks.append(("labels", derived.label_basis))
            elif label_enabled and key[1] in ("A", "D") and name not in no_equipment:
                pending[name] = "tracking_coverage_pending"
            if name in zero_pitches:
                # 打席先建，但這一場仍列待補：每天再抓、每天回報，直到逐球到了。
                pending[name] = "derived_tracking_pending"
            if pa_enabled:
                checks.append(("pa", lambda game_cursor, game: derived.pa_basis(
                    game_cursor, game, no_equipment=name in no_equipment, zero_pitches=name in zero_pitches)))
            for lane, check in checks:
                try:
                    sha = check(cur, key)
                except ValueError as exc:
                    pending[name] = str(exc)
                    continue
                if sha != ledger.get(lane, {}).get(name):
                    result[lane][name] = sha
    return result, pending


def _players(kind, games, year):
    if not games:
        return []
    with conn() as c:
        c.execute("SET TRANSACTION READ ONLY")
        return c.execute(
            """SELECT hitter_acnt,'batting' FROM cpbl.batting_gamelog
               WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)
               UNION SELECT pitcher_acnt,'pitching' FROM cpbl.pitching_gamelog
               WHERE year=%s AND kind_code=%s AND game_sno=ANY(%s)""",
            (year, kind, games, year, kind, games),
        ).fetchall()


def _promoted_pointer(c, year, kind, role):
    return c.execute(
        """SELECT s.current_run_id FROM cpbl.advanced_snapshot_state s
               JOIN cpbl.advanced_ingest_runs r ON r.id=s.current_run_id
            WHERE (s.year,s.kind_code,s.dataset,s.role)=(%s,%s,'player_stats',%s)
              AND (r.year,r.kind_code,r.dataset,r.role)=(s.year,s.kind_code,s.dataset,s.role)
              AND r.status='promoted' AND r.snapshot_scope='full'
            FOR SHARE OF s,r""", (year, kind, role),
    ).fetchone()


def _merge_existing(c, year, kind, role, player, run_id, observed):
    cols = ",".join(name for name, _ in advanced._LEGACY)
    row = c.execute(f"""SELECT metrics,{cols} FROM cpbl.advanced_stats
                         WHERE (year,kind_code,role,acnt,source_run_id)=(%s,%s,%s,%s,%s) FOR UPDATE""",
                    (year, kind, role, player, run_id)).fetchone()
    prior = dict(row[0] or {}) if row else {}
    if row:
        for (_, metric), value in zip(advanced._LEGACY, row[1:], strict=True):
            if value is not None:
                prior.setdefault(metric, float(value) if not isinstance(value, int) else value)
    return {**prior, **observed}


def _first_snapshot(run, year, kind, role, fetched, stamp, expiry):
    """當年還沒有任何快照時，用同一次抓取的完整名單建立第一份；人數未達既有下限就不寫。"""
    spec = snapshot.RunSpec(year, kind, "player_stats", role)
    report = snapshot.validate(spec, fetched.report, prior=None)
    if not report.ok:
        return {"state": "pending_first_snapshot", "players": report.accepted_rows, "errors": report.errors}
    with conn() as c:
        derived._transaction(c)
        if _promoted_pointer(c, year, kind, role) is not None:
            return {"state": "pending_pointer"}
        cur = c.cursor()
        run_id = snapshot.open_run_on_cursor(cur, spec, "full", "leaderboards/pr-table+exit-velocity+batted-ball",
                                             stamp, observed_rows=report.observed_rows)
        snapshot.promote_full_on_cursor(cur, spec, run_id, lambda cursor, rid: advanced._stage_player_stats(
            cursor, rid, fetched.data, year, kind, role, stamp), report)
        derived._still_current(expiry)
        derived._finish(run, c)
    return {"state": "verified", "rows": report.accepted_rows, "first_snapshot": True}


def _advanced(run, year, recent, done, expiry, first=()):
    """``first``＝還沒建成第一份快照的項目：第一份抓的是完整名單，不必等到又有比賽才再試。"""
    output = {}
    day = run.now.date()
    with httpx.Client(timeout=20.0, follow_redirects=False,
                      headers={"User-Agent": advanced.UA,"Accept":"application/json",
                               "Referer": f"{advanced.BASE}/rankings"}) as client:
        for kind in ("A", "D"):
            games = [key[2] for key in recent if key[1] == kind]
            players = _players(kind, games, year)
            for role, query_role in (("batting","batter"),("pitching","pitcher")):
                tag = f"{kind}-{role}"
                if done.get(tag) == day.isoformat():
                    continue
                want = {acnt for acnt, where in players if acnt and where == role}
                if not want and tag not in first:
                    continue
                with conn() as c:
                    original = _promoted_pointer(c, year, kind, role)
                if original is not None and not want:
                    continue
                derived._still_current(expiry)
                stamp = advanced._now()
                try:
                    report = advanced._merge_scalar(client,query_role,kind,year)
                except (httpx.HTTPError,ValueError,TypeError,KeyError):
                    output[tag] = ({"state":"pending_source"} if original is not None else
                                   {"state":"pending_first_snapshot","errors":["source_unavailable"]})
                    run.detail["advanced_results"] = output
                    continue
                if original is None:
                    output[tag] = _first_snapshot(run, year, kind, role, report, stamp, expiry)
                    run.detail["advanced_results"] = output
                    continue
                observed = {p:m for p,m in report.data.items() if p in want and m}
                if not observed or report.report.duplicate_key_rows:
                    output[tag] = {"state":"pending_scope"}
                    continue
                with conn() as c:
                    derived._transaction(c)
                    pointer = _promoted_pointer(c,year,kind,role)
                    if pointer != original:
                        output[tag] = {"state":"pending_pointer"}
                        continue
                    stamp = advanced._now()
                    rows = [advanced._record(_merge_existing(c,year,kind,role,player,pointer[0],metrics),  # pyright: ignore[reportOptionalSubscript]  已與非空的 original 相等
                                              year,player,role,kind) + (pointer[0],stamp,stamp)  # pyright: ignore[reportOptionalSubscript]  已與非空的 original 相等
                            for player,metrics in sorted(observed.items())]
                    c.cursor().executemany(advanced._stat_upsert_sql(), rows)  # pyright: ignore[reportArgumentType]  SQL 只由模組常數組成
                    derived._still_current(expiry)
                    derived._finish(run,c)
                    output[tag] = {"state":"verified","rows":len(rows)}
                    run.detail["advanced_results"] = output
    return output


def _farm_final(run, policy, ledger, save):
    from cpbl.ingest import vps_farm_final

    if not policy["allow_stats"]:
        run.detail["f_box_state"] = "held_no_stats_authority"
        return 69
    kept = ledger.setdefault("f_box", {})
    expiry = min(run.now + timedelta(minutes=10), policy["expires_at"])
    try:
        results = vps_farm_final.execute(run, policy["year"], kept, expiry)
    except ValueError as error:
        if run.retain_lock:
            raise
        run.detail.setdefault("held_lanes", {})["f_box"] = str(error)
        return 69
    if not results:
        return 0
    kept.update(results)
    save(ledger)
    return 69 if any(item["state"] == "pending" for item in results.values()) else 0


def _sabr(run, policy, ledger, save):
    from cpbl.ingest import vps_season_sabr

    expiry = min(run.now + timedelta(minutes=10), policy["expires_at"])
    try:
        result = vps_season_sabr.execute(run, policy["year"], ledger.get("sabr", {}), expiry)
    except ValueError as error:
        # 官方差額要跨日比對，這一輪出錯也要留著。
        known = ledger.get("sabr", {}).get("differences")
        result = {"state": "pending", "reason": str(error), **({"differences": known} if known else {})}
    if not result:
        return 0
    ledger["sabr"] = result
    save(ledger)
    if result["state"] == "pending":
        run.detail.setdefault("held_lanes", {})["sabr"] = result["reason"]
        return 69
    return 0


def execute(run, policy, ledger, save, *, weekly_games=None):
    """F 球員列與 SABR 不依附當天的一般工作清單：兩軍都收官或當天沒有比賽，待補的仍要處理。"""
    farm_final = _farm_final(run, policy, ledger, save) if "f_box" in policy["daily"] else 0
    code = _regular(run, policy, ledger, save, weekly_games=weekly_games)
    # SABR 讀當日剛寫完的逐場資料，所以排在最後；時間不夠時也只有它要等下一輪。
    sabr = _sabr(run, policy, ledger, save) if "sabr" in policy["daily"] else 0
    return code or farm_final or sabr


def _advanced_group(run, policy, ledger, kinds, recent, expiry, save):
    first = {tag for tag in ledger.get("advanced_first",()) if tag.partition("-")[0] in kinds}
    if "advanced" not in policy["daily"] or not (recent or first):
        return 0
    if not policy["allow_stats"]:
        run.detail["advanced_state"] = "held_no_stats_authority"
        return 69
    result = _advanced(run,policy["year"],recent,ledger.get("advanced",{}),expiry,first)
    for tag,item in result.items():
        if item["state"] == "verified":
            ledger.setdefault("advanced",{})[tag] = run.now.date().isoformat()
    ledger["advanced_first"] = sorted(tag for tag,item in result.items() if item["state"] == "pending_first_snapshot")
    save(ledger)
    return 69 if any(item["state"].startswith("pending") for item in result.values()) else 0


def _splits(run, policy, ledger, kinds, work, expiry):
    """分項：當天有場次的賽別，加上本季已算過的賽別（內容沒變就不寫）。"""
    if "splits" not in policy["daily"]:
        return 0
    from cpbl.ingest import vps_season_splits

    memory = ledger.setdefault("splits",{})
    scope = tuple(kind for kind in ("A","D") if any(game[1] == kind for game in work) or (kind in kinds and kind in memory))
    result = vps_season_splits.execute(run,policy["year"],scope,policy["career_base_sha256"],memory,expiry)
    memory.update({kind:item["basis"] for kind,item in result.items() if item["state"] == "verified"})
    return 69 if any(item["state"] == "pending" for item in result.values()) else 0


def _waiting(ledger, year, kinds):
    """還缺資料、要一直追的場次。只有球種組等覆蓋率的不算：那種可能整季都補不齊，照一般輪替就好。"""
    names = {name for name, reason in ledger.get("pending",{}).items() if reason != "tracking_coverage_pending"}
    names |= {name for name, item in ledger.get("canonical",{}).items() if item.get("state") == "pending"}
    keys = {derived._key(year,name) for name in names if derived.KEY.fullmatch(name)}
    return {key for key in keys if key[1] in kinds and not is_frozen(*key)}


def _turn(games, cursor):
    """從上次停的地方往下輪。"""
    after = tuple(cursor)
    return [key for key in sorted(games) if key > after] + [key for key in sorted(games) if key <= after]


def _tries(ledger, lane, outstanding, save):
    """官網工作各場上次送出的先後；送出前就存檔，中途被中斷的那場下一輪才不會又排第一。"""
    from cpbl.ingest.vps_pi_pipeline import note_try

    tried = ledger[lane] = {name: at for name, at in ledger.get(lane,{}).items() if name in outstanding}

    def on_try(name):
        note_try(tried,name)
        save(ledger)
    return tried, on_try


def _regular(run, policy, ledger, save, *, weekly_games=None):
    year = policy["year"]
    closures = season_close.league_closure(now=run.now,env={})
    closed = season_close.closed_leagues(closures)
    # F 由 _farm_final 處理，不進一般清單：打席、球種、分項等各組都沒有 F 的規則。
    kinds = [kind for kind in season_close.kinds_of({"major","farm"} - closed) if kind != "F"]
    recent = _recent(year,kinds,run.now.date())
    last_observations = weekly_games or {}
    known = set(recent)
    for name in sorted(set(ledger.get("pending",{})) | set(last_observations)
                       | set(ledger.get("www_pending",[])) | set(ledger.get("career_pending",[]))
                       | {name for name,item in ledger.get("canonical",{}).items() if item.get("state")=="pending"}):
        if not derived.KEY.fullmatch(name):
            continue
        key = derived._key(year,name)
        if key[1] in kinds and not is_frozen(*key):
            known.add(key)
    # Recent first, then rotate late games so a persistent pending game cannot consume the queue.
    head = recent[:derived.MAX_GAMES]
    room = derived.MAX_GAMES - len(head)
    # 每週查過的場次也在這個隊伍裡，季中會有幾百場；還缺資料的先排，最多用一半名額。
    waiting = _turn(_waiting(ledger,year,kinds) - set(recent), ledger.get("wait_cursor", ()))[:room // 2]
    late = _turn(known - set(recent) - set(waiting), ledger.get("late_cursor", ()))[:room - len(waiting)]
    work = head + waiting + late
    if waiting:
        ledger["wait_cursor"] = list(waiting[-1])
    if late:
        ledger["late_cursor"] = list(late[-1])
    expiry = min(run.now + timedelta(minutes=10), policy["expires_at"])
    if not work:
        # 沒有比賽的日子，進階數據的第一份快照照樣再試；已算過的場次也可能更正日期、球場或主客隊。
        code = _advanced_group(run,policy,ledger,kinds,recent,expiry,save)
        code = _splits(run,policy,ledger,kinds,work,expiry) or code
        if "splits_results" in run.detail or "advanced_results" in run.detail:
            save(ledger)
        else:
            run.detail.update(skipped=True, reason="no_recent_eligible_games")
        return code
    missing_canonical=0
    zero_pitches=frozenset()
    if "canonical" in policy["daily"]:
        from cpbl.ingest import vps_stats_canonical

        if policy["allow_stats"]:
            previous=ledger.setdefault("canonical",{})
            updates=vps_stats_canonical.execute(run,policy,work,previous)
            previous.update(updates)
            zero_pitches=_zero_pitches(updates,run.now)
            for name,item in previous.items():
                observed=item.get("tracking")
                if observed and observed.get("state") in ("verified","reused"):
                    last_observations[name]=observed
            missing_canonical=sum(item["state"]=="pending" or item.get("tracking",{}).get("state")=="pending"
                                  for item in updates.values())
            save(ledger)
        else:
            run.detail["canonical_state"]="held_no_stats_authority"
            missing_canonical=1
    no_equipment = frozenset(name for name, value in last_observations.items()
        if value.get("tracking_equipment") == "unsupported" and value.get("raw_sha256")
        and value.get("game") == list(derived._key(year,name)))
    www_pending=False
    if "www" in policy["daily"]:
        from cpbl.ingest import vps_pi_pipeline, vps_www_residual

        tickets=vps_www_residual.plan_missing(run,work)
        outstanding=set(ledger.get("www_pending",[]))
        work_names={f"{g[1]}-{g[2]}" for g in work}
        outstanding-=work_names
        outstanding.update(f"{t['game'][1]}-{t['game'][2]}" for t in tickets)
        ledger["www_pending"]=sorted(outstanding)
        if tickets and not policy.get("allow_www",False):
            www_pending=True
            run.detail["www_state"]="held_no_pi_source_authority"
        elif tickets:
            prior=ledger.setdefault("www_box",{})
            todo={f"{t['game'][1]}-{t['game'][2]}":t for t in tickets
                  if prior.get(f"{t['game'][1]}-{t['game'][2]}")!=t["reference_sha256"]}
            tried,on_try=_tries(ledger,"www_tried",outstanding,save)
            picked=[todo[name] for name in vps_pi_pipeline.turn([t["game"] for t in todo.values()],tried,2)]
            result=vps_pi_pipeline.hold_on_broker_error(
                run,"www",lambda:vps_pi_pipeline.run_box(run,picked,expiry,on_try=on_try))
            www_pending=result is None or any(row["rc"]!=0 for row in result)
            if result:
                run.detail["www_results"]=result
                # Only the successful, independently verified canonical commit advances this memory.
                for row in result:
                    if row["rc"]==0:
                        name=f"{row['game'][1]}-{row['game'][2]}"
                        prior[name]=row["reference"]
                        outstanding.discard(name)
                ledger["www_pending"]=sorted(outstanding)
                save(ledger)
    chosen,pending = _changed_inputs(work,ledger,label_enabled="labels" in policy["daily"],
                                     pa_enabled="pa" in policy["daily"],no_equipment=no_equipment,
                                     zero_pitches=zero_pitches)
    run.detail["coverage_pending"] = pending
    unresolved = dict(ledger.get("pending",{}))
    for key in work:
        unresolved.pop(f"{key[1]}-{key[2]}", None)
    unresolved.update(pending)
    ledger["pending"] = unresolved
    for name in chosen:
        # Every run remains within the reviewed writer's per-invocation game cap.
        chosen[name] = dict(list(chosen[name].items())[:derived.MAX_GAMES])
    code = 0
    for lane, action in (
        ("pa", lambda: derived._pa(run, year, chosen["pa"], expiry=expiry, no_equipment=no_equipment,
                                       zero_pitches=zero_pitches)),
        ("labels", lambda: derived._labels(run, year, chosen["labels"], policy["models"], expiry=expiry)),
    ):
        if not chosen[lane]:
            continue
        try:
            if action() == 69:
                code = 69
        except ValueError as error:
            if run.retain_lock:
                raise
            run.detail.setdefault("held_lanes", {})[lane] = str(error)
            code = 69
        if not run.retain_lock:
            if lane == "labels":
                for key, sha in chosen[lane].items():
                    if key[0] in run.detail.get("label_results", {}):
                        ledger.setdefault(lane, {})[key] = sha
            else:
                for key, item in run.detail.get("pa_results", {}).items():
                    if item["build_state"] == "published":
                        ledger.setdefault(lane, {})[key] = chosen[lane][key]
            save(ledger)
    if "matchups" in policy["daily"]:
        from cpbl.ingest import vps_pi_pipeline

        if policy.get("allow_www",False):
            verified=ledger.setdefault("career",{})
            outstanding=set(ledger.get("career_pending",[])) | {f"{g[1]}-{g[2]}" for g in work if g[1] in ("A","D")}
            ledger["career_pending"]=sorted(outstanding)
            tried,on_try=_tries(ledger,"career_tried",outstanding,save)
            result=vps_pi_pipeline.hold_on_broker_error(
                run,"matchups",lambda:vps_pi_pipeline.run_career(run,work,expiry,verified,tried=tried,on_try=on_try,
                                                                 pending=outstanding))
            ledger["career_pending"]=sorted(outstanding)
            if result is None or any(item["held"] or item["unobserved_pairs"] for item in result.values()):
                code=69
        else:
            run.detail["career_state"]="held_no_pi_source_authority"
            code=69
    if _advanced_group(run,policy,ledger,kinds,recent,expiry,save):
        code = 69
    if _splits(run,policy,ledger,kinds,work,expiry):
        code=69
    save(ledger)
    # 這一輪沒排到的也要報：先建了打席之後，缺逐球不會再讓別的組停下來，不報就沒人知道。
    left = _waiting(ledger,year,kinds)
    if left:
        run.detail["still_waiting"] = [f"{key[1]}-{key[2]}" for key in sorted(left)]
    return code or (69 if pending or missing_canonical or www_pending or left else 0)
