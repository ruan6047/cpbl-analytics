"""Run admitted A/D game reconciliation through the original VPS shared writer lock."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import json
import stat
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import httpx
from psycopg.rows import dict_row

from cpbl.db import conn
from cpbl.ingest import vps_pitch_reconcile as raw
from cpbl.ingest.live_game_worker import StatsLiveSource
from cpbl.ingest.vps_derived import (
    KEY,
    MAX_GAMES,
    SHA,
    _assert_complete,
    _finish,
    _key,
    _need,
    _transaction,
)


def _document(path: Path, digest: str, maximum: int) -> bytes:
    s = path.lstat()
    _need(path.is_absolute() and path.resolve() == path and stat.S_ISREG(s.st_mode)
          and 0 < s.st_size <= maximum, "vps_pitch_scope_file")
    content = path.read_bytes()
    _need(len(content) == s.st_size and sha256(content).hexdigest() == digest, "vps_pitch_scope_digest")
    return content


def read_scope(path: Path, expected_sha: str, now: datetime) -> dict:
    scope = json.loads(_document(path, expected_sha, 32768))
    _need(type(scope) is dict and set(scope) == {"version", "year", "expires_at", "games"}
          and type(scope["version"]) is int and scope["version"] == 1
          and type(scope["year"]) is int and 1990 <= scope["year"] <= now.year
          and type(scope["games"]) is dict and 0 < len(scope["games"]) <= MAX_GAMES,
          "vps_pitch_scope_shape")
    expiry = datetime.fromisoformat(scope["expires_at"])  # pyright: ignore[reportArgumentType]
    _need(expiry.utcoffset() is not None and now < expiry and expiry.astimezone(now.tzinfo).date() == now.date(),
          "vps_pitch_expired")
    for name, game in scope["games"].items():  # pyright: ignore[reportAttributeAccessIssue]
        _need(KEY.fullmatch(name) is not None and name[0] in ("A", "D")
              and type(game) is dict and set(game) == {"prior", "cached", "allow_fetch", "require_refresh"}
              and type(game["allow_fetch"]) is bool and type(game["require_refresh"]) is bool, "vps_pitch_game_scope")
        for field, extra in (("prior", {"canonical_sha256", "raw_sha256"}),
                             ("cached", {"raw_sha256", "file"})):
            proof = game[field]
            if proof is None:
                continue
            _need(type(proof) is dict and set(proof) == {"observed_at"} | extra
                  and all(type(proof[k]) is str and SHA.fullmatch(proof[k]) for k in extra - {"file"}),  # pyright: ignore[reportArgumentType, reportCallIssue]
                  "vps_pitch_prior_shape")
            if field == "cached":
                _need(type(proof["file"]) is str and Path(proof["file"]).is_absolute(), "vps_pitch_cached_path")  # pyright: ignore[reportArgumentType, reportIndexIssue]
            when = datetime.fromisoformat(proof["observed_at"])  # pyright: ignore[reportArgumentType, reportIndexIssue]
            _need(when.utcoffset() is not None and when <= now, "vps_pitch_prior_time")
    return scope


def execute(run, scope):
    games = {_key(scope["year"], name) for name in scope["games"]}
    expiry = datetime.fromisoformat(scope["expires_at"])
    result = {}
    # Only the explicit per-game allow_fetch branch can perform an official request.
    with httpx.Client(timeout=20.0, follow_redirects=False) as client:
        source = StatsLiveSource(client)
        observe = raw.stats_observer(source)
        for name, item in scope["games"].items():
            if datetime.now(expiry.tzinfo) >= expiry:
                raise ValueError("vps_pitch_expired")
            key = _key(scope["year"], name)
            prev = item["prior"]
            prior = (raw.VerifiedObservation(key, prev["canonical_sha256"], prev["raw_sha256"],
                                              datetime.fromisoformat(prev["observed_at"])) if prev else None)
            existing = item["cached"]
            cached = (raw.OfficialGame(_document(Path(existing["file"]), existing["raw_sha256"], 16 * 1024 * 1024),
                                         existing["raw_sha256"], datetime.fromisoformat(existing["observed_at"]))
                      if existing else None)
            with conn() as c:
                _transaction(c)
                if not raw.pitch.is_frozen(*key):
                    _assert_complete(c.cursor(row_factory=dict_row), key)
                try:
                    game = raw.reconcile_game(c, key, approved_games=games, cached=cached, prior=prior,
                                               observe=observe if item["allow_fetch"] else None,
                                               require_refresh=item["require_refresh"])
                except httpx.HTTPError:
                    game = {"state": "pending", "reason": "official_fetch_failed", "game": list(key)}
                _need(datetime.now(expiry.tzinfo) < expiry, "vps_pitch_expired")
                if game["state"] in ("reused", "verified"):
                    _finish(run, c)
                result[name] = game
                run.detail["game_results"] = result
    return 69 if any(value["state"] == "pending" for value in result.values()) else 0
