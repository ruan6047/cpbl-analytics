"""Reconcile one explicitly owned A/D game on the VPS from the official raw Stats source."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

import hashlib
import json
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from psycopg import sql
from psycopg.types.json import Jsonb

from cpbl.ingest import cpbl_pitch_tracking as pitch
from cpbl.ingest import weekly_pitches_handoff as handoff

Game = tuple[int, str, int]
SHA256 = re.compile(r"[a-f0-9]{64}\Z")


@dataclass(frozen=True)
class OfficialGame:
    raw: bytes
    sha256: str
    observed_at: datetime


@dataclass(frozen=True)
class VerifiedObservation:
    """Game-specific evidence from the original writer after a successful commit."""

    game: Game
    canonical_sha256: str
    raw_sha256: str
    observed_at: datetime
    tracking_equipment: str = "observed"


def _need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _game_id(game):
    year, kind, game_sno = game
    _need(type(year) is int and 1 <= year <= 32767 and kind in ("A", "D")
          and type(game_sno) is int and game_sno > 0, "vps_pitch_game_scope")
    return f"{year}-{kind}-{game_sno}"


def stats_observer(source):
    """Wrap the existing StatsLiveSource.fetch_game, without reading the live Redis projection."""
    def observe(game_id):
        payload = source.fetch_game(game_id)
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=True, allow_nan=False,
                         separators=(",", ":")).encode("ascii")
        return OfficialGame(raw, _sha(raw), datetime.now(UTC))

    return observe


def _official(game, observation):
    _need(observation.observed_at.utcoffset() is not None and observation.observed_at <= datetime.now(UTC)
          and _sha(observation.raw) == observation.sha256, "vps_pitch_observation_identity")
    raw = json.loads(observation.raw)
    _need(type(raw) is dict and raw.get("GameId") == _game_id(game)
          and (raw.get("KindCode"), raw.get("GameSno")) == game[1:]
          and type(raw.get("GameSno")) is int, "vps_pitch_raw_game_identity")
    if raw.get("GameStatus") != "FINISHED":
        return "not_final", None
    events = raw.get("LiveLog")
    _need(type(events) is list and all(type(event) is dict for event in events), "vps_pitch_livelog_shape")
    rows = pitch.parse_pitches(events, game[1])  # pyright: ignore[reportArgumentType]
    # 官方給了逐球內容、只是缺了必要欄位而讀不出來，不是「0 筆」。
    if not rows and any(event.get("Trackman") for event in events):  # pyright: ignore[reportOptionalIterable, reportGeneralTypeIssues]
        return "final_unreadable_pending", None
    if not rows and raw.get("SkipTrackman") is not True:
        return "final_zero_pending", None
    _need(not rows or raw.get("SkipTrackman") is not True, "vps_pitch_equipment_conflict")
    sides = [raw.get(side) for side in ("Home","Visiting")]
    _need(all(type(side) is dict and type(side.get("Pitchers")) is list and bool(side["Pitchers"])
              and all(type(player) is dict for player in side["Pitchers"]) for side in sides), "vps_pitch_flags_shape")  # pyright: ignore[reportGeneralTypeIssues]
    flags = pitch.parse_pitcher_flags(raw, *game)
    _need(bool(flags),"vps_pitch_flags_missing")
    snapshot = {"columns":{table:list(cols) for table,cols in handoff.COLUMNS.items()},
                "data":{"pitch_tracking":[list(row) for row in rows],
                        "pitching_game_flags":[list(row) for row in flags]}}
    return ("official_no_equipment" if not rows else "final_observed",
            handoff.decode_snapshot(snapshot,[list(game)]))


def _index(rows, size):
    return {tuple(row[:size]):tuple(row) for row in rows}


def _read_canonical(connection, game):
    output = {}
    for table, columns in handoff.COLUMNS.items():
        selected = sql.SQL(",").join(map(sql.Identifier,columns))
        query = sql.SQL(
            "SELECT {columns} FROM {source} WHERE (year,kind_code,game_sno)=(%s,%s,%s)"
        ).format(columns=selected,source=sql.Identifier("cpbl",table))
        output[table] = _index(connection.execute(query,game).fetchall(),handoff.KEY_SIZE[table])
    return output


def _cast(connection, decoded):
    """Use actual PostgreSQL column types before drift checks (float4 vs raw JSON float64)."""
    output = {}
    for table, columns in handoff.COLUMNS.items():
        result = {}
        rows = list(decoded[table].values())
        selected = sql.SQL(",").join(map(sql.Identifier,columns))
        query = sql.SQL("SELECT {columns} FROM jsonb_populate_recordset(NULL::{source}, %s)").format(
            columns=selected,source=sql.Identifier("cpbl",table))
        for batch in range(0,len(rows),500):
            typed = connection.execute(
                query,(Jsonb([dict(zip(columns,row,strict=True)) for row in rows[batch:batch+500]]),),
            ).fetchall()
            result.update(_index(typed,handoff.KEY_SIZE[table]))
        _need(set(result)==set(decoded[table]),"vps_pitch_typed_keys")
        output[table] = result
    return output


def _canonical_sha(data):
    normal={table:[rows[key] for key in sorted(rows)] for table,rows in data.items()}
    return _sha(json.dumps(normal,sort_keys=True,default=str,allow_nan=False,separators=(",", ":")).encode())


def _evidence(game, canonical, raw_sha, at, equipment):
    return {"game":list(game),"canonical_sha256":_canonical_sha(canonical),
            "raw_sha256":raw_sha,"observed_at":at.isoformat(),"tracking_equipment":equipment,
            "rows":{table:len(data) for table,data in canonical.items()}}


def reconcile_game(connection, game: Game, *, approved_games: Collection[Game],
                   cached: OfficialGame | None = None,
                   observe: Callable[[str], OfficialGame] | None = None,
                   prior: VerifiedObservation | None = None,
                   require_refresh: bool = False) -> dict[str, Any]:
    """Call only inside the original VPS shared-writer lock and its transaction.

    The caller supplies independently approved coverage and committed prior evidence.
    The result is observational until the caller actually commits and exits.
    """
    identity=_game_id(game)
    _need(game in approved_games, "vps_pitch_ownership_scope")
    if pitch.is_frozen(*game):
        return {"state":"frozen","game":list(game)}
    before=_read_canonical(connection,game)
    before_sha=_canonical_sha(before)
    if prior is not None:
        _need(prior.game==game and prior.observed_at.utcoffset() is not None
              and prior.observed_at<=datetime.now(UTC) and SHA256.fullmatch(prior.canonical_sha256)
              and SHA256.fullmatch(prior.raw_sha256) and prior.tracking_equipment in ("observed","unsupported"),
              "vps_pitch_prior_scope")
    if prior is not None and prior.canonical_sha256==before_sha and not require_refresh:
        return {"state":"reused",**_evidence(game,before,prior.raw_sha256,prior.observed_at,prior.tracking_equipment)}
    if cached is None and observe is None:
        return {"state":"pending","reason":"official_observation_absent","game":list(game)}
    observation=cached if cached is not None else observe(identity)  # pyright: ignore[reportOptionalCall]  上面已擋掉兩者皆無
    reason,decoded=_official(game,observation)
    if decoded is None:
        # 留下是哪一次回應說的：呼叫端只能依「這一輪」的觀測判斷有沒有逐球，不能沿用舊的。
        return {"state":"pending","reason":reason,"game":list(game),
                "raw_sha256":observation.sha256,"observed_at":observation.observed_at.isoformat()}
    equipment="unsupported" if reason=="official_no_equipment" else "observed"
    desired=_cast(connection,decoded)
    if desired==before:
        if prior is not None and prior.canonical_sha256==before_sha and observation.observed_at<=prior.observed_at:
            return {"state":"reused",**_evidence(game,before,prior.raw_sha256,prior.observed_at,prior.tracking_equipment)}
        return {"state":"verified",**_evidence(game,before,observation.sha256,observation.observed_at,equipment)}
    for table,previous in before.items():
        if not previous.keys()<=desired[table].keys():
            return {"state":"pending","reason":"official_key_regression","game":list(game)}
        for key, old in previous.items():
            new=desired[table][key]
            if any(a is not None and b is None for a,b in zip(old,new,strict=True)):
                return {"state":"pending","reason":"official_field_regression","game":list(game)}
            if old!=new and (prior is None or prior.canonical_sha256!=before_sha
                             or observation.observed_at<=prior.observed_at):
                return {"state":"pending","reason":"newer_official_authority_unproven","game":list(game)}
    changed={table:{k:row for k,row in values.items() if desired[table][k]!=before[table].get(k)}
             for table,values in decoded.items()}
    handoff.publish(connection,changed)
    actual=_read_canonical(connection,game)
    _need(actual==desired,"vps_pitch_canonical_readback")
    return {"state":"verified",**_evidence(game,actual,observation.sha256,observation.observed_at,equipment)}
