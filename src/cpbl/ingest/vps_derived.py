"""Recompute scoped labels and PA using the canonical VPS PostgreSQL inputs."""
# 型別檢查：外部 JSON 以 ``type(x) is …`` 逐項驗證後才使用，basedpyright 會把 Any 縮成「元素型別未知的容器」
# 而誤報。逐行忽略並寫明規則，執行期的檢查不變。

from __future__ import annotations

import json
import re
import stat
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from psycopg.rows import dict_row

from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn
from cpbl.ingest import pa_build
from cpbl.ingest.cpbl_pitch_tracking import is_frozen

MAX_GAMES = 30
SHA = re.compile("[0-9a-f]{64}")
KEY = re.compile("([ACDE])-([1-9][0-9]{0,2})")


def _need(condition, reason):
    if not condition:
        raise ValueError(reason)


def _digest(value) -> str:
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def read_scope(path: Path, expected_sha: str, now: datetime) -> dict:
    s = path.lstat()
    _need(path.is_absolute() and path.resolve() == path and stat.S_ISREG(s.st_mode)
          and s.st_size <= 16384, "derived_scope_file")
    raw = path.read_bytes()
    _need(sha256(raw).hexdigest() == expected_sha, "derived_scope_digest")
    scope = json.loads(raw)
    _need(type(scope) is dict and set(scope) == {"version", "year", "expires_at", "labels", "pa", "models"}
          and type(scope["version"]) is int and scope["version"] == 1
          and type(scope["year"]) is int and 1990 <= scope["year"] <= now.year,
          "derived_scope_shape")
    expiry = datetime.fromisoformat(scope["expires_at"])  # pyright: ignore[reportArgumentType]
    _need(expiry.utcoffset() is not None and now < expiry
          and expiry.astimezone(now.tzinfo).date() == now.date(), "derived_scope_expired")
    year = scope["year"]
    for lane in ("labels", "pa"):
        jobs = scope[lane]
        _need(type(jobs) is dict and len(jobs) <= MAX_GAMES, "derived_scope_size")
        for key, value in jobs.items():  # pyright: ignore[reportAttributeAccessIssue]
            match = KEY.fullmatch(key)  # pyright: ignore[reportArgumentType, reportCallIssue]
            _need(match is not None, "derived_game_key")
            kind, sno = match.groups()
            _need(not is_frozen(year, kind, int(sno)) and (lane == "pa" or kind in ("A", "D")),  # pyright: ignore[reportArgumentType]
                  "derived_game_scope")
            _need(type(value) is str and SHA.fullmatch(value) is not None, "derived_coverage_digest")
    _need(bool(scope["labels"] or scope["pa"]), "derived_empty_scope")
    required_models = {"mv2023.csv", "mv2024.csv", "mv2025.csv"} if scope["labels"] else set()
    _need(type(scope["models"]) is dict and set(scope["models"]) == required_models  # pyright: ignore[reportArgumentType]
          and all(isinstance(x, str) and SHA.fullmatch(x) for x in scope["models"].values()),  # pyright: ignore[reportAttributeAccessIssue]
          "derived_model_scope")
    return scope


def _key(year, value):
    kind, sno = value.split("-")
    return year, kind, int(sno)


def _assert_complete(cur, key):
    done = completed_games_sql_with_evidence("g")
    cur.execute("SELECT away_score,home_score FROM cpbl.games g "
                f"WHERE g.year=%s AND g.kind_code=%s AND g.game_sno=%s AND {done}", key)
    row = cur.fetchone()
    _need(row is not None and None not in row.values(), "derived_game_not_complete")
    return row


def _raw_pitches(cur, key):
    cur.execute("""SELECT to_jsonb(t) - 'pitch_type_pred' - 'pitch_type_pred_v2' AS raw
                FROM cpbl.pitch_tracking t WHERE (year,kind_code,game_sno)=(%s,%s,%s)
                ORDER BY pitcher_acnt,pitch_cnt""", key)
    return [row["raw"] for row in cur.fetchall()]


def label_basis(cur, key):
    """Expose a deterministic fingerprint for separately verified canonical coverage."""
    _assert_complete(cur, key)
    rows = _raw_pitches(cur, key)
    _need(bool(rows), "derived_tracking_pending")
    return _digest(rows)


def pa_basis(cur, key, *, no_equipment=False, zero_pitches=False):
    """Only the exact complete input pinned to existing published/canonical sources.

    ``zero_pitches``：官方這一輪確認已完賽而逐球是 0 筆（沒說沒設備）。打席照建、標成沒有逐球；
    之後逐球到了，指紋就會不同而重建一次。
    """
    score = _assert_complete(cur, key)
    events = pa_build._fetch_events(cur, *key)
    pitches = _raw_pitches(cur, key)
    _need(bool(events), "derived_livelog_missing")
    _need(bool(pitches) or no_equipment or zero_pitches, "derived_tracking_pending")
    _need(not pitches or not no_equipment, "derived_equipment_state_conflict")
    live_sha, live_rows, _ = pa_build._livelog_manifest(events)
    cur.execute("""SELECT detail FROM cpbl.game_source_revisions
                WHERE (year,kind_code,game_sno)=(%s,%s,%s) AND source='livelog' AND outcome='available'
                ORDER BY last_seen_at DESC,id DESC LIMIT 1""", key)
    rev = (cur.fetchone() or {}).get("detail") or {}
    _need(rev.get("livelog_manifest_sha256") == live_sha and rev.get("livelog_manifest_rows") == live_rows
          and rev.get("livelog_residual_rows") == 0 and rev.get("livelog_writer") == pa_build.LIVELOG_WRITER_VERSION,
          "derived_livelog_manifest_unverified")

    cur.execute("""SELECT visiting_home_type, sum(score_cnt) AS score FROM cpbl.game_scoreboard
                WHERE (year,kind_code,game_sno)=(%s,%s,%s) GROUP BY visiting_home_type""", key)
    board = {str(row["visiting_home_type"]): row["score"] for row in cur.fetchall()}
    final = max(events, key=pa_build.event_sort_key)
    _need(board == {"1": score["away_score"], "2": score["home_score"]}  # pyright: ignore[reportOptionalSubscript]  _assert_complete 已保證有列
          and final.get("visiting_score") == score["away_score"]  # pyright: ignore[reportOptionalSubscript]  _assert_complete 已保證有列
          and final.get("home_score") == score["home_score"], "derived_score_unreconciled")  # pyright: ignore[reportOptionalSubscript]  _assert_complete 已保證有列

    cur.execute("""SELECT hitter_acnt,plate_appearances,hits,home_runs,bb,ibb,hbp,so FROM cpbl.batting_gamelog
                WHERE (year,kind_code,game_sno)=(%s,%s,%s) ORDER BY hitter_acnt""", key)
    batting = cur.fetchall()
    cur.execute("""SELECT pitcher_acnt,hits,home_runs,ibb,hbp,so FROM cpbl.pitching_gamelog
                WHERE (year,kind_code,game_sno)=(%s,%s,%s) ORDER BY pitcher_acnt""", key)
    pitching = cur.fetchall()
    _need(bool(batting) and bool(pitching), "derived_box_missing")
    return _digest({"livelog": live_sha, "pitches": pitches, "score": score,
                    "batting": batting, "pitching": pitching})


def _transaction(connection):
    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
    connection.execute("SET LOCAL lock_timeout = '5s'")
    connection.execute("SET LOCAL statement_timeout = '90s'")


def _still_current(expiry):
    if expiry is not None:
        _need(datetime.now(expiry.tzinfo) < expiry, "derived_scope_expired")


def _finish(run, connection):
    # A lost commit response needs readback under the retained original writer fence.
    run.retain_lock = True
    connection.commit()
    run.retain_lock = False


def _each(run, jobs, action):
    """逐項執行（各自一筆交易）；一項失敗不擋後面的，全部試完再把第一個錯誤往上報。"""
    failed = None
    for job in jobs:
        try:
            action(job)
        except ValueError as error:
            if run.retain_lock:
                raise
            failed = failed or error
    if failed is not None:
        raise failed


def _labels(run, year, jobs, model_digests, *, expiry=None):
    from cpbl.models import pitch_type, pitch_type_v2

    for name, digest in model_digests.items():
        model = pitch_type_v2.MLB_DIR / name
        _need(not model.is_symlink() and sha256(model.read_bytes()).hexdigest() == digest, "derived_model_digest")
    result = {}

    def label(kind):
        selected = {key: value for key, value in jobs.items() if key.startswith(kind + "-")}
        if not selected:
            return
        games = frozenset(_key(year, key)[2] for key in selected)
        _still_current(expiry)
        with conn() as c:
            _transaction(c)
            cur = c.cursor(row_factory=dict_row)
            _need(games <= pitch_type._complete_games(year, kind, connection=c), "derived_tracking_partial")
            for key, expected in selected.items():
                _need(label_basis(cur, _key(year, key)) == expected, "derived_tracking_changed")
            args = {"connection": c, "only_games": games}
            v1 = pitch_type.classify(year, kind, **args)
            v2 = pitch_type_v2.classify_v2(year, kind, **args)
            recluster = pitch_type_v2.recluster_v2(year, kind, **args)
            _need(v1["written"] > 0 and v2["written"] + recluster["written"] > 0, "derived_no_labels_written")
            _still_current(expiry)
            _finish(run, c)
            result[kind] = {"games": len(games), "v1": v1["written"],
                            "v2": v2["written"], "recluster": recluster["written"]}
            run.detail["label_results"] = result

    _each(run, ("A", "D"), label)


def _pa(run, year, jobs, *, expiry=None, no_equipment=frozenset(), zero_pitches=frozenset()):
    output = {}

    def build_one(job):
        name, expected = job
        key = _key(year, name)
        _still_current(expiry)
        with conn() as c:
            _transaction(c)
            cur = c.cursor(row_factory=dict_row)
            pa_build.lock_game_for_build(cur, *key)
            current = pa_basis(cur, key, no_equipment=name in no_equipment, zero_pitches=name in zero_pitches)
            _need(current == expected, "derived_pa_input_changed")
            build = pa_build.build_game(cur, *key)
            _need(build.action != "skip_no_events", "derived_pa_no_events")
            _still_current(expiry)
            _finish(run, c)
            output[name] = {"action": build.action, "build_state": build.build_state}
            run.detail["pa_results"] = output

    _each(run, jobs.items(), build_one)
    return 69 if any(value["build_state"] == pa_build.STATE_RECONCILIATION for value in output.values()) else 0


def execute(run, scope):
    expiry = datetime.fromisoformat(scope["expires_at"])
    if scope["labels"]:
        _labels(run, scope["year"], scope["labels"], scope["models"], expiry=expiry)
    return _pa(run, scope["year"], scope["pa"], expiry=expiry)
