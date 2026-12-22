"""Persistent regular-season policy and private cursors for the VPS timed jobs."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

from __future__ import annotations

import json
import os
import stat
import tempfile
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import httpx

from cpbl import season_close
from cpbl.db import conn
from cpbl.ingest import vps_pitch_weekly, vps_season_daily
from cpbl.ingest.live_game_worker import StatsLiveSource
from cpbl.ingest.vps_derived import SHA, _finish, _need, _still_current, _transaction

DAILY = {"canonical", "labels", "pa", "advanced", "www", "splits", "matchups", "sabr", "f_box"}
MODEL_FILES = {"mv2023.csv", "mv2024.csv", "mv2025.csv"}
LEDGER_LIMIT = 2 * 1024 * 1024  # 季末兩軍合計估 0.9 MiB，其中分項的逐場記憶約 0.35 MiB


def read_policy(path: Path, expected_digest, now):
    info = path.lstat()
    _need(path.is_absolute() and path.resolve() == path
          and stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_gid == os.getgid()
          and stat.S_IMODE(info.st_mode) == 0o440 and 0 < info.st_size <= 8192,
          "season_pipeline_policy_identity")
    raw = path.read_bytes()
    _need(len(raw) == info.st_size and sha256(raw).hexdigest() == expected_digest,
          "season_pipeline_policy_digest")
    policy = json.loads(raw)
    keys={"version","year","expires_at","allow_stats","daily","weekly","models"}
    _need(type(policy) is dict and keys <= policy.keys() <= keys | {"allow_www","career_base_sha256"}
          and type(policy["version"]) is int and policy["version"] == 1
          and type(policy["year"]) is int and policy["year"] == now.year
          and type(policy["allow_stats"]) is bool and type(policy.get("allow_www",False)) is bool,
          "season_pipeline_policy_shape")
    expiry = datetime.fromisoformat(policy["expires_at"])  # pyright: ignore[reportArgumentType]
    _need(expiry.utcoffset() is not None and now < expiry
          and expiry.astimezone(now.tzinfo).year == now.year,"season_pipeline_policy_expired")
    groups = policy["daily"]
    _need(type(groups) is list and all(type(x) is str and x in DAILY for x in groups)
          and len(groups) == len(set(groups)), "season_pipeline_daily_scope")
    weekly = policy["weekly"]
    _need(type(weekly) is dict and set(weekly) == {"recent_days","max_games"}
          and type(weekly["recent_days"]) is int and 1 <= weekly["recent_days"] <= 30
          and type(weekly["max_games"]) is int and 1 <= weekly["max_games"] <= 30,
          "season_pipeline_weekly_scope")
    models = policy["models"]
    _need(type(models) is dict and set(models) == (MODEL_FILES if "labels" in groups else set())  # pyright: ignore[reportOperatorIssue]
          and all(type(value) is str and SHA.fullmatch(value) for value in models.values()),
          "season_pipeline_model_scope")
    anchor=policy.get("career_base_sha256")
    _need((isinstance(anchor,str) and bool(SHA.fullmatch(anchor))) if "splits" in groups else anchor is None,  # pyright: ignore[reportOperatorIssue]
          "season_pipeline_career_anchor_scope")
    policy["expires_at"] = expiry
    return policy


def ledger_path(run, lane, year):
    path = run.root / f"vps-season-{lane}-{year}.json"
    if os.path.lexists(path):
        info = path.lstat()
        _need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
              and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= LEDGER_LIMIT,
              "season_pipeline_ledger_identity")
    return path


def load_ledger(path):
    if not path.exists():
        return {}
    result = json.loads(path.read_bytes())
    _need(type(result) is dict,"season_pipeline_ledger_shape")
    return result


def save_ledger(path, data):
    _need(not path.is_symlink(),"season_pipeline_ledger_symlink")
    raw = json.dumps(data,sort_keys=True,separators=(",",":"),allow_nan=False).encode()+b"\n"
    _need(len(raw) <= LEDGER_LIMIT,"season_pipeline_ledger_limit")
    if path.exists() and path.read_bytes() == raw:
        return
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".vps-season.")
    tmp = Path(name)
    try:
        with os.fdopen(fd,"wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def execute_daily(run,policy):
    year = policy["year"]
    path = ledger_path(run,"daily",year)
    raw = load_ledger(ledger_path(run,"weekly",year))
    observations = {f"{item['game'][1]}-{item['game'][2]}":item
                    for item in raw.get("verified",{}).values() if item["game"][0] == year}
    return vps_season_daily.execute(run,policy,load_ledger(path),lambda data:save_ledger(path,data),
                                    weekly_games=observations)


def execute_weekly(run,policy):
    from cpbl.ingest.cpbl_pitch_tracking import UA

    closed=season_close.closed_leagues(season_close.league_closure(now=run.now,env={}))
    if closed=={"major","farm"}:
        run.detail.update(skipped=True,reason="both_leagues_closed")
        return 0
    path=ledger_path(run,"weekly",policy["year"])
    old=load_ledger(path)
    declared={"version":1,"year":policy["year"],"kinds":["A","D"],
              "allow_stats":policy["allow_stats"],**policy["weekly"]}
    _still_current(policy["expires_at"])
    with httpx.Client(headers={"User-Agent":UA},timeout=20.0,follow_redirects=False) as client, conn() as c:
        _transaction(c)
        result=vps_pitch_weekly.execute(c,run.now.date(),declared,old,closed=closed,
                                         source=StatsLiveSource(client))
        next_state={**old,**result.pop("next_state")}
        _still_current(policy["expires_at"])
        if result["state"]!="skipped":
            _finish(run,c)
            save_ledger(path,next_state)
        run.detail["weekly"]=result
    if "www" in policy["daily"]:
        from datetime import timedelta

        from cpbl.ingest import vps_pi_pipeline, vps_www_residual

        selected=[tuple(item["game"]) for item in result["games"] if item["state"] in ("verified","reused")]
        tickets=vps_www_residual.plan_missing(run,selected)
        if tickets and not policy.get("allow_www",False):
            run.detail["www_state"]="held_no_pi_source_authority"
            return 69
        done=next_state.setdefault("www_box",{})
        pending={f"{ticket['game'][1]}-{ticket['game'][2]}":ticket for ticket in tickets}
        checked={f"{game[1]}-{game[2]}" for game in selected}
        # 這週查過、已經不缺的場次不必再記；沒查到的留著，下次才知道誰最久沒送。
        tried=next_state["www_tried"]={name:at for name,at in next_state.get("www_tried",{}).items()
                                       if name in pending or name not in checked}
        pending={name:ticket for name,ticket in pending.items() if done.get(name)!=ticket["reference_sha256"]}

        def on_try(name):
            vps_pi_pipeline.note_try(tried,name)
            save_ledger(path,next_state)

        picked=[pending[name] for name in vps_pi_pipeline.turn([ticket["game"] for ticket in pending.values()],tried,2)]
        expiry=min(run.now+timedelta(minutes=10),policy["expires_at"])
        matched=vps_pi_pipeline.hold_on_broker_error(run,"www",lambda:vps_pi_pipeline.run_box(run,picked,expiry,on_try=on_try))
        if matched:
            run.detail["www_results"]=matched
            for row in matched:
                if row["rc"]==0:
                    done[f"{row['game'][1]}-{row['game'][2]}"]=row["reference"]
            save_ledger(path,next_state)
        if matched is None or any(row["rc"]!=0 for row in matched):
            return 69
    return 69 if any(item["state"]=="pending" for item in result["games"]) else 0
