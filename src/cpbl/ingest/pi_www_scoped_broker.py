"""Consume trusted WWW tickets through the existing Pi broker and preserve typed provenance."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import hashlib
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from cpbl.ingest import pi_www_residual as residual
from cpbl.ingest import www_fetch
from cpbl.ingest._job_source import SourceSession
from cpbl.ingest._replay import ReplaySession

TOPIC = "weekly-box-revisions"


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


def _fetch(broker, requests, ticket, now, on_export):
    _need(isinstance(broker,SourceSession) and broker.source.job==TOPIC,"www_scope_broker_topic")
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


def execute(raw_ticket: bytes, approved_sha256: str, broker: SourceSession, *, on_export=None) -> dict:
    """Run once through the original bounded broker. Only the VPS writer may persist these rows."""
    now=datetime.now(UTC)
    ticket=residual.read_ticket(raw_ticket,approved_sha256,now)
    requests=json.loads(residual.make_manifest(raw_ticket,approved_sha256,now))["requests"]
    replay=_fetch(broker,requests,ticket,now,on_export)
    index_raw=_read_proof(Path(replay.bundle)/"index.json")
    _need(json.loads(index_raw)==replay.index,"www_scope_index_drift")
    finished=datetime.now(UTC)
    _need(finished<_time(ticket["end"]),"www_scope_delivery_expired")
    proof={"manifest_id":replay.index["manifest_id"],"manifest_sha256":replay.index["manifest_sha256"],
           "index_sha256":_sha(index_raw),"raw_batch_waited":True,"raw_batch_rc":0}
    result=residual.project_verified(ticket,approved_sha256,finished,replay.bundle,replay.index)
    return {**result,"broker_proof":proof}
