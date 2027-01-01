"""賽況：月曆、近期賽事、單場 live（逐局/逐打席/狀態板）。"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Query

from cpbl.api.coalesce import coalesced
from cpbl.api.helpers import (
    OFFICIAL_SCHEDULE_ORDER_BY,
    SOURCE_REVISION_ORDER_BY,
    _batted_result,
    _dicts,
    kinds_of,
    official_status,
)
from cpbl.api.live_cache import get_public_live_snapshot, status_snapshot
from cpbl.api.season import current_season
from cpbl.completion import completed_games_sql_with_evidence, requires_official_completion
from cpbl.db import conn
from cpbl.models import as_of, matchup, pitch_type_live, pitcher_decisions
from cpbl.player_names import clean_name

router = APIRouter()

# 完成場判準（證據感知）：0:0 真和局需外部證據（DATA-TIE-REMEDY1）。
_DONE = completed_games_sql_with_evidence("games")


def _source_view(row: dict[str, Any] | None) -> dict[str, Any]:
    if row is None:
        return {
            "outcome": "unknown", "row_count": 0, "error_code": None,
            "fetched_at": None, "last_seen_at": None,
        }
    return {
        "outcome": row.get("outcome"),
        "row_count": row.get("row_count", 0),
        "error_code": row.get("error_code"),
        "fetched_at": row.get("fetched_at"),
        "last_seen_at": row.get("last_seen_at"),
    }


def _build_game_status(
    schedule_rows: list[dict[str, Any]],
    source_rows: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    official, selected = official_status(schedule_rows)
    scoreboard = source_rows.get("scoreboard")
    livelog = source_rows.get("livelog")
    advanced = source_rows.get("advanced")

    # **`reserved`（保留）刻意不在這一組**：它是已開賽後中止，逐球已經記到中止那一刻
    # （`cpbl.game_livelog` 實證 D#117 154 筆／D#165 85 筆／D#118 61 筆，D#164 為 0），把它
    # 併進來等於宣稱一場打過的比賽「不適用逐球資料」。只有從未開打的狀態才是 `not_applicable`。
    #
    # 這一格讀的是 `game_source_revisions`（爬取軌跡），不是資料表本身；那四場目前都還沒有
    # livelog 軌跡列，所以實測皆落在 `source_missing`。那**正是要的結果**——`source_missing`
    # 說的是「我們沒有」，`not_applicable` 說的是「本來就不會有」，對保留賽只有前者為真。
    # 追平軌跡覆蓋不屬本卡（本卡 db_scope=read）。
    if official in {"scheduled", "postponed", "cancelled"}:
        play_by_play = "not_applicable"
    elif livelog and livelog.get("outcome") == "available":
        play_by_play = "available"
    elif livelog and livelog.get("outcome") == "error":
        play_by_play = "source_error"
    elif official == "final" and (
        livelog is None or (scoreboard and scoreboard.get("outcome") == "available")
    ):
        play_by_play = "pending_refresh"
    else:
        play_by_play = "source_missing"

    advanced_detail = (advanced or {}).get("detail") or {}
    if advanced and advanced.get("outcome") == "error":
        advanced_status = "source_error"
    elif advanced and advanced.get("outcome") == "available" and advanced_detail.get(
        "game_level_complete"
    ) is True:
        advanced_status = "available"
    elif official == "final" and advanced and advanced.get("outcome") == "missing":
        advanced_status = "pending"
    else:
        advanced_status = "unknown"

    source_times = {
        source: _source_view(source_rows.get(source))
        for source in ("schedule", "scoreboard", "livelog", "advanced")
    }
    observed = [
        row.get("last_seen_at") or row.get("fetched_at")
        for row in [*schedule_rows, *source_rows.values()]
        if row.get("last_seen_at") or row.get("fetched_at")
    ]
    raw = None if selected is None else {
        "present_status": selected.get("raw_present_status"),
        "game_result": selected.get("raw_game_result"),
        "game_date": selected.get("raw_game_date"),
        "pre_exe_date": selected.get("raw_pre_exe_date"),
    }
    return {
        "official_game_status": {
            "status": official,
            "observed_at": None if selected is None else selected.get("last_seen_at"),
            "raw": raw,
        },
        "play_by_play_availability": {
            "status": play_by_play,
            "observed_at": None if livelog is None else livelog.get("last_seen_at"),
        },
        "advanced_freshness": {
            "status": advanced_status,
            "as_of": None if advanced is None else advanced.get("last_seen_at"),
        },
        "source_times": source_times,
        "refreshed_at": max(observed) if observed else None,
        "external_owners": {
            "tracking_availability": "GAME-RECAP-PA1",
            "wp_availability": "GAME-RECAP-WP-API1",
        },
    }


@router.get("/api/v1/games/{game_sno}/status")
def game_status(
    game_sno: int,
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A", pattern="^(A|C|E|D|F)$"),
) -> dict:
    """單場官方 raw 狀態與各來源 freshness；證據不足時 fail closed。"""
    with conn() as c:
        cur = c.cursor()
        # 選列規則兩處都取自 `helpers`，不在此重寫（`DATA-OFFICIAL-STATUS-TIEBREAK1`）：
        # 舊版最終決勝鍵是 `id`，而 `id` 兩機各自配號，同一筆事實可以選到不同的列。
        # 排程列**全數**回傳（不是只回冠位）——`refreshed_at` 取的是所有列的 `max`。
        cur.execute(
            f"""
            SELECT raw_present_status, raw_game_result, raw_game_date, raw_pre_exe_date,
                   payload_hash, fetched_at, last_seen_at
            FROM cpbl.game_schedule_status_revisions
            WHERE year=%s AND kind_code=%s AND game_sno=%s
            ORDER BY {OFFICIAL_SCHEDULE_ORDER_BY}
            """,
            (season, kind_code, game_sno),
        )
        schedule_rows = _dicts(cur)
        cur.execute(
            f"""
            SELECT DISTINCT ON (source)
                   source, outcome, row_count, error_code, detail, fetched_at, last_seen_at
            FROM cpbl.game_source_revisions
            WHERE year=%s AND kind_code=%s AND game_sno=%s
            ORDER BY source, {SOURCE_REVISION_ORDER_BY}
            """,
            (season, kind_code, game_sno),
        )
        source_rows = {row["source"]: row for row in _dicts(cur)}
    status = _build_game_status(schedule_rows, source_rows)
    live_snapshot = get_public_live_snapshot(season, kind_code, game_sno)
    return {
        "season": season,
        "kind_code": kind_code,
        "game_sno": game_sno,
        **status,
        "canonical_phase": (
            live_snapshot["phase"] if live_snapshot else status["official_game_status"]["status"]
        ),
        "live_snapshot": status_snapshot(live_snapshot) if live_snapshot else None,
    }


@router.get("/api/v1/games/calendar")
def games_calendar(
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A"),
) -> dict:
    """整季所有場次（已完成 + 未開打，含季後賽）供月曆呈現。每筆帶比分/狀態/勝敗投/先發/
    球場/觀眾/時長/延賽備註。completed 由 cpbl.completion 的證據感知判準決定
    （比分 > 0 或有官方完賽證據；0:0 真和局屬後者；2026 起的季後 E／C 只認官方 final／證據）。

    `completed` 是 #237 新增欄位（向下相容）：前端對 2026 起的 E／C 只讀它、不再以比分自證；
    A／D 與歷史年份前端仍沿用比分判斷，欄位值不影響它們。"""
    return _games_calendar(season=season, kind_code=kind_code)


@coalesced
def _games_calendar(season: int, kind_code: str) -> dict:
    """月曆本體；#448 到達後合併（:mod:`cpbl.api.coalesce`，⛔ 不是快取）。"""
    kinds = kinds_of(kind_code)
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            f"""
            SELECT g.year, g.kind_code, g.game_sno, g.game_date, g.venue, g.present_status,
                   g.away_team_name, g.away_team_code, g.away_score,
                   g.home_team_name, g.home_team_code, g.home_score,
                   wp.name AS win_pitcher, lp.name AS lose_pitcher, mv.name AS mvp,
                   hs.name AS home_starter, aws.name AS away_starter,
                   d.attendance, d.game_time, g.delay_kind, g.orig_date,
                   COALESCE({completed_games_sql_with_evidence("g")}, false) AS completed
            FROM cpbl.games g
            LEFT JOIN cpbl.players wp ON wp.id = g.winning_pitcher_id
            LEFT JOIN cpbl.players lp ON lp.id = g.losing_pitcher_id
            LEFT JOIN cpbl.players mv ON mv.id = g.mvp_id
            LEFT JOIN cpbl.players hs ON hs.id = g.home_starter_id
            LEFT JOIN cpbl.players aws ON aws.id = g.away_starter_id
            LEFT JOIN cpbl.game_detail d
                   ON d.year=g.year AND d.kind_code=g.kind_code AND d.game_sno=g.game_sno
            WHERE g.year = %s AND g.kind_code = ANY(%s)
            ORDER BY g.game_date ASC, g.kind_code ASC, g.game_sno ASC
            """,
            (season, kinds),
        )
        items = _dicts(cur)
    # #391 審核 F1：該軍已收官時，決勝後未舉行的列（§63 剩餘比賽取消）標 not_needed（新增欄位、向下相容）。
    # 一軍另有公告旅程；二軍（F）只有這一條路徑。判定只讀 cpbl.season_close；讀不到＝全部 False（fail-open）。
    skip = {key for league in (_season_closure(season) or {}).values() for key in league.not_needed_keys}
    for row in items:
        row["not_needed"] = (row["year"], row["kind_code"], row["game_sno"]) in skip
    return {"season": season, "items": items}


def _season_closure(season: int) -> dict | None:
    """#391：該季兩軍收官（:mod:`cpbl.season_close`，另開唯讀交易）。讀不到 ⇒ None，月曆照未收官顯示。"""
    from cpbl import season_close

    try:
        return season_close.league_closure(season)
    except Exception:  # noqa: BLE001 — 收官判定失敗不得讓月曆 500
        return None


@router.get("/api/v1/games/recent")
def games_recent(
    limit: int = Query(40, ge=1, le=600),
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A"),
) -> dict:
    """某年某層級已完成比賽列表（供球隊頁近期戰績等）。"""
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            f"""
            SELECT year, kind_code, game_sno, game_date,
                   away_team_name, away_team_code, away_score,
                   home_team_name, home_team_code, home_score
            FROM cpbl.games
            WHERE year = %s AND kind_code = %s AND {_DONE}
            ORDER BY game_date DESC, game_sno DESC
            LIMIT %s
            """,
            (season, kind_code, limit),
        )
        return {"season": season, "items": _dicts(cur)}


def _event_order(no: Any) -> tuple[int, int | str]:
    """`main_event_no::bigint` 全序；非數字排最後、以字串 tie-break（同 pa_build.event_sort_key）。"""
    raw = str(no or "")
    return (0, int(raw)) if raw.isdigit() else (1, raw)


def merge_livelog_rows(main: list[dict], extra: list[dict]) -> list[dict]:
    """主表＋附加表合併成原文順序：排序鍵 (main_event_no::bigint, 同號內序號)。

    附加列帶 `dup_seq`（原文同號組位置）；主列的位置＝該號 0..n-1 中附加列沒佔用的最小值
    （常態是 0；「標記在 PLAY 之前」的非預期形狀則是 1）。附加列輸出時去掉 `dup_seq`／`pkno`，
    只保留主表欄位——回應形狀不變，只是同號多一列（與快照路徑相同）。
    """
    if not extra:
        return main
    taken: dict[str, set[int]] = {}
    for r in extra:
        taken.setdefault(str(r["main_event_no"]), set()).add(int(r["dup_seq"]))
    cols = list(main[0]) if main else [k for k in extra[0] if k not in ("dup_seq", "pkno")]
    keyed: list[tuple[tuple, dict]] = []
    for r in main:
        used = taken.get(str(r["main_event_no"]), set())
        seq = next(i for i in range(len(used) + 1) if i not in used)
        keyed.append(((_event_order(r["main_event_no"]), seq), r))
    for r in extra:
        keyed.append(((_event_order(r["main_event_no"]), int(r["dup_seq"])),
                      {k: r.get(k) for k in cols}))
    keyed.sort(key=lambda kv: kv[0])
    return [r for _, r in keyed]


def _snapshot_result(snapshot: dict, game: dict) -> dict | None:
    """快照終場比分 → 尚未入庫的本場結果。0:0 無法分辨真和局或沒資料，不補（fail closed）。"""
    away = (snapshot.get("away") or {}).get("score")
    home = (snapshot.get("home") or {}).get("score")
    if not isinstance(away, int) or not isinstance(home, int) or away + home == 0:
        return None
    return {"home_team_code": game.get("home_team_code"), "away_team_code": game.get("away_team_code"),
            "home_score": home, "away_score": away}


def _snapshot_hitters(snapshot: dict) -> list[dict]:
    return [row for side in ("away", "home") for row in (snapshot.get(side) or {}).get("hitters") or []]


def _snapshot_lines(snapshot: dict) -> list[dict]:
    """快照 box → 尚未入庫的本場打者列。官方欄名 `HitCnt`＝打數、`HittingCnt`＝安打；`Avg` 不用：
    它有時是賽前值、有時已含本場（2026 C-3／C-4 實測）。"""
    return [{"hitter_acnt": str(row["HitterAcnt"]), "at_bats": row["HitCnt"], "hits": row["HittingCnt"]}
            for row in _snapshot_hitters(snapshot)
            if row.get("HitterAcnt") and isinstance(row.get("HitCnt"), int)
            and isinstance(row.get("HittingCnt"), int)]


def _as_of_options(snapshot: dict | None, game: dict, batting: list[dict]) -> tuple[dict, dict]:
    """決定這一場算不算進截至該場的數字，回 (戰績, 打擊率) 的 `as_of` 關鍵字參數。

    無快照時 DB 說了算；賽中等非 final 一律排除本場（賽前值），順帶擋掉保留賽續賽當天帶著
    中止比分被判完成的情況；final 而 DB 還沒有本場時，用快照補上，所以入庫前也含本場
    （需求方 6700041668）。`games` 先於 box 同步，故戰績與打者分開判。
    """
    if snapshot is None:
        return {}, {}
    if snapshot.get("phase") != "final":
        return {"include_game": False}, {"include_game": False}
    completed = bool(game.get("completed"))
    team_opts = {} if completed else {"include_game": False,
                                      "extra_result": _snapshot_result(snapshot, game)}
    # 未判完成時 DB 的本場 box 會被 as_of 的完賽條件濾掉，要改用快照才含得到本場。
    bat_opts = {} if completed and batting else {"include_game": False,
                                                 "extra_lines": _snapshot_lines(snapshot)}
    return team_opts, bat_opts


def _as_of_hitter_ids(livelog: list[dict], batting: list[dict], snapshot: dict | None) -> list[str]:
    """逐打席與 box 的聯集（代跑、替補守備只在 box）；賽中 DB 兩者皆空，名單來自快照。"""
    ids = {r.get("hitter_acnt") for r in (*livelog, *batting)}
    if snapshot:
        ids |= {r.get("HitterAcnt") for r in (*_snapshot_hitters(snapshot), *(snapshot.get("livelog") or []))}
    return sorted(str(i) for i in ids if i)


@router.get("/api/v1/games/{game_sno}/live")
def game_live(
    game_sno: int,
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A", pattern="^(A|C|E|D|F)$"),
) -> dict:
    """單場賽況：賽事資訊 + 逐局比分 + 逐打席事件流 + 雙方 box score + 關鍵球員。"""
    return _game_live(game_sno=game_sno, season=season, kind_code=kind_code)


@coalesced
def _game_live(game_sno: int, season: int, kind_code: str) -> dict:
    """單場賽況本體；#448 到達後合併（:mod:`cpbl.api.coalesce`，⛔ 不是快取）。"""
    snapshot = get_public_live_snapshot(season, kind_code, game_sno)
    with conn() as c:
        cur = c.cursor()
        # closer_id 回的是官方救援成功投手（旗標優先、再退 games.closer_id 欄；見
        # pitcher_decisions.official_closer_sql）——該欄單獨讀會漏（2026-A-99／229／313）。
        cur.execute(
            f"""
            SELECT year, kind_code, game_sno, game_date, venue,
                   away_team_name, away_team_code, away_score,
                   home_team_name, home_team_code, home_score,
                   home_starter_id, away_starter_id, winning_pitcher_id,
                   losing_pitcher_id, {pitcher_decisions.official_closer_sql("games")} AS closer_id,
                   mvp_id, delay_kind, orig_date, present_status,
                   COALESCE({_DONE}, false) AS completed
            FROM cpbl.games WHERE year = %s AND kind_code = %s AND game_sno = %s
            """,
            (season, kind_code, game_sno),
        )
        g = _dicts(cur)
        cur.execute(
            "SELECT * FROM cpbl.game_scoreboard WHERE year=%s AND kind_code=%s AND game_sno=%s "
            "ORDER BY visiting_home_type, inning_seq",
            (season, kind_code, game_sno),
        )
        scoreboard = _dicts(cur)
        cur.execute(
            "SELECT * FROM cpbl.game_livelog WHERE year=%s AND kind_code=%s AND game_sno=%s "
            "ORDER BY main_event_no",
            (season, kind_code, game_sno),
        )
        livelog = _dicts(cur)
        # #357 B1：同號非主列（結束標記等）在附加表，合併回來才與原文／48 小時快照同形。
        cur.execute(
            "SELECT * FROM cpbl.game_livelog_extra WHERE year=%s AND kind_code=%s AND game_sno=%s",
            (season, kind_code, game_sno),
        )
        livelog = merge_livelog_rows(livelog, _dicts(cur))
        for r in livelog:
            for key in ("hitter_name", "pitcher_name", "catcher_name", "content"):
                r[key] = clean_name(r.get(key))
        cur.execute(
            "SELECT * FROM cpbl.batting_gamelog WHERE year=%s AND kind_code=%s AND game_sno=%s "
            "ORDER BY visiting_home_type, plate_appearances DESC NULLS LAST, at_bats DESC NULLS LAST",
            (season, kind_code, game_sno),
        )
        batting = _dicts(cur)
        cur.execute(
            "SELECT * FROM cpbl.pitching_gamelog WHERE year=%s AND kind_code=%s AND game_sno=%s "
            "ORDER BY visiting_home_type, inning_pitched_cnt DESC NULLS LAST",
            (season, kind_code, game_sno),
        )
        pitching = _dicts(cur)
        # 關鍵球員 id → 名字
        people: dict[str, str] = {}
        if g:
            ids = [g[0].get(k) for k in ("home_starter_id", "away_starter_id", "winning_pitcher_id",
                                         "losing_pitcher_id", "closer_id", "mvp_id")]
            ids = [i for i in ids if i]
            if ids:
                cur.execute("SELECT id, name FROM cpbl.players WHERE id = ANY(%s)", (ids,))
                people = {pid: nm for pid, nm in cur.fetchall()}
                missing = [i for i in ids if i not in people]
                if missing:  # 只在二軍出賽的投手不一定在主檔，改用最近一場登錄的姓名
                    cur.execute(
                        "SELECT DISTINCT ON (id) id, name FROM ("
                        " SELECT pitcher_acnt id, pitcher_name name, year, game_sno "
                        "   FROM cpbl.pitching_gamelog WHERE pitcher_acnt = ANY(%(ids)s)"
                        " UNION ALL SELECT hitter_acnt, hitter_name, year, game_sno "
                        "   FROM cpbl.batting_gamelog WHERE hitter_acnt = ANY(%(ids)s)) x "
                        "WHERE name IS NOT NULL ORDER BY id, year DESC, game_sno DESC", {"ids": missing})
                    people.update({pid: clean_name(nm) for pid, nm in cur.fetchall()})
        # 兩隊本季戰績（W-L + 近 10 場）與出賽打者本季打擊率，缺則不放。
        # 一軍例行賽截至該場（#394）；其餘賽別維持全季累計與 batting_current（該場球季那一年）。
        # 二軍總冠軍賽（F）兩者都不給：這兩個來源只有一軍，掛在二軍球隊上是錯的（#532）。
        records: dict[str, dict] = {}
        batter_avg: dict[str, float] = {}
        if g and kind_code == "A":
            team_opts, bat_opts = _as_of_options(snapshot, g[0], batting)
            cutoff = (season, kind_code, g[0]["game_date"], game_sno)
            records = as_of.team_records_as_of(
                cur, *cutoff, [g[0]["away_team_code"], g[0]["home_team_code"]], **team_opts)
            batter_avg = as_of.batter_avg_as_of(
                cur, *cutoff, _as_of_hitter_ids(livelog, batting, snapshot), **bat_opts)
        elif kind_code != "F":
            bids = sorted({str(r["hitter_acnt"]) for r in livelog if r.get("hitter_acnt")})
            if bids:
                cur.execute("SELECT player_id, avg FROM cpbl.batting_current "
                            "WHERE year = %s AND player_id = ANY(%s)", (season, bids))
                batter_avg = {pid: float(a) for pid, a in cur.fetchall() if a is not None}
        # 逐球 TrackMan 僅消費已發布 canonical PA 的 mapped 列：同局重複投打對戰不能以
        # (投手、打者、局數) 猜測。缺 published build／任一球 mapping_failed 時不回傳該球，
        # 前端因而 fail-closed 顯示「無對應逐球資料」而非誤配。
        # #237 效能：先以固定 game key 取該場唯一 published build（partial unique index，至多
        # 一列；MATERIALIZED 使其只算一次），再經 mapping (build_id, …) 唯一索引展開，避免
        # E／C 等新 key 估 1 列時內側全表掃描被逐球重掃。mapping 與 PA 皆須屬該 published
        # build（不一致 build 排除）；pt 仍以完整 game key 限定。
        cur.execute(
            """
            WITH pub AS MATERIALIZED (
                SELECT build_id FROM cpbl.game_recap_builds
                WHERE year=%s AND kind_code=%s AND game_sno=%s AND state='published'
            )
            SELECT pa.start_event_no AS main_event_no,
                   ARRAY(SELECT event_no FROM cpbl.game_pa_events
                         WHERE pa_row_id=pa.pa_row_id ORDER BY event_position) AS main_event_nos,
                   pt.pitcher_acnt, pt.hitter_acnt, pt.inning_seq, pt.pitch_cnt,
                   pt.ball_cnt, pt.strike_cnt,
                   COALESCE(pt.pitch_type_pred_v2, pt.pitch_type_pred) AS pitch_type_pred,
                   pt.tagged_pitch_type, pt.rel_speed, pt.plate_loc_side, pt.plate_loc_height,
                   pt.pitch_call, pt.hit_exit_speed AS exit_speed,
                   pt.hit_launch_angle AS launch_angle, pt.hit_spin_rate,
                   pt.hit_distance, pt.hit_hang_time
            FROM pub
            JOIN cpbl.game_pa_pitch_mappings mapping
              ON mapping.build_id=pub.build_id AND mapping.mapping_state='mapped'
            JOIN cpbl.game_plate_appearances pa
              ON pa.pa_row_id=mapping.pa_row_id AND pa.build_id=pub.build_id
             AND pa.state='ready'
            JOIN cpbl.pitch_tracking pt
              ON pt.year=mapping.year AND pt.kind_code=mapping.kind_code
             AND pt.game_sno=mapping.game_sno AND pt.pitcher_acnt=mapping.pitcher_acnt
             AND pt.pitch_cnt=mapping.pitch_cnt
            WHERE pt.year=%s AND pt.kind_code=%s AND pt.game_sno=%s
            ORDER BY pa.pa_index, mapping.pitch_position
            """,
            (season, kind_code, game_sno) * 2,
        )
        tracking = _dicts(cur)
        # 未建立 PA build 不能安全顯示「本打席」逐球，但仍保留原始 TrackMan 有無，
        # 讓分析頁落點圖與空態不會被精確 mapping 的可用性錯誤關閉。
        cur.execute(
            "SELECT EXISTS(SELECT 1 FROM cpbl.pitch_tracking "
            "WHERE year=%s AND kind_code=%s AND game_sno=%s)",
            (season, kind_code, game_sno),
        )
        has_raw_tracking = bool(cur.fetchone()[0])
        # 擊球落點（分析 tab spray chart）：InPlay 且有方向/距離；result 由 content 分類（單一事實來源）
        spray: list[dict] = []
        if has_raw_tracking:
            cur.execute(
                """
                SELECT hitter_acnt, hit_direction, hit_distance, hit_exit_speed, hit_launch_angle, content
                FROM cpbl.pitch_tracking
                WHERE year=%s AND kind_code=%s AND game_sno=%s
                  AND pitch_call='InPlay' AND hit_distance IS NOT NULL AND hit_direction IS NOT NULL
                """,
                (season, kind_code, game_sno),
            )
            spray = [{"hitter_acnt": ha, "dir": float(d), "dist": float(dist),
                      "ev": float(ev) if ev is not None else None,
                      "la": float(la) if la is not None else None,
                      "result": _batted_result(ct)}
                     for ha, d, dist, ev, la, ct in cur.fetchall()]
        cur.execute("SELECT attendance, game_time, head_umpire, first_umpire, second_umpire, "
                    "third_umpire, left_umpire, right_umpire, weather_code, weather_desc "
                    "FROM cpbl.game_detail "
                    "WHERE year=%s AND kind_code=%s AND game_sno=%s", (season, kind_code, game_sno))
        gd = _dicts(cur)
    # 非一軍例行賽的兩隊戰績：team_stats 會自借連線，所以在上面那條連線歸還後才呼叫
    # （#448：⛔ 不要搬回 `with conn()` 內——池滿時拿著一條等第二條會放大 PoolTimeout）。
    if g and kind_code not in ("A", "F"):
        ts = matchup.team_stats(season)
        for code in (g[0].get("away_team_code"), g[0].get("home_team_code")):
            if code in ts:
                records[code] = {"w": ts[code]["w"], "l": ts[code]["l"], "form": ts[code]["last10"]}
    # 投手角色：W/L/HLD 官方（game_result/relief_point）；救援成功與救援失敗皆官方優先、
    # 該場沒有官方來源才推算（pitcher_decisions.official_saves／blown_for_game，需求方 2026-09-23 裁定）。
    decisions = pitcher_decisions.game_decisions(season, kind_code, game_sno)
    decision_counts = None
    if g and kind_code == "A":
        gg = g[0]
        hold_acnts = [a for a, d in decisions.items() if d == "HLD"]
        decision_counts = _decision_counts(
            season, game_sno, gg.get("game_date"),
            gg.get("winning_pitcher_id"), gg.get("losing_pitcher_id"),
            gg.get("closer_id"), gg.get("mvp_id"), hold_acnts)
    # 賽中逐球補推算球種 `trackman.pitch_type_est`（models/pitch_type_live；前端標「推算」）。
    live_snapshot = pitch_type_live.annotate(snapshot, season)
    return {"game": g[0] if g else None, "scoreboard": scoreboard, "livelog": livelog,
            "batting": batting, "pitching": pitching, "people": people,
            "records": records, "batter_avg": batter_avg, "detail": gd[0] if gd else None,
            "decisions": decisions, "decision_counts": decision_counts,
            "has_tracking": has_raw_tracking, "tracking": tracking, "spray": spray,
            "live_snapshot": live_snapshot}


def _decision_counts(season: int, game_sno: int, gdate,
                     win_pid, lose_pid, closer_pid, mvp_pid,
                     hold_acnts: list[str]) -> dict | None:
    """決勝資訊的本季累計次數（box score 慣例：含本場、(game_date,game_sno) ≤ 本場，leakage-safe）。
    勝/敗/MVP 直接數 games 表對應 id 欄；救援數官方救援成功投手（`official_closer_sql`：旗標優先、
    再退 closer_id 欄——該欄單獨數會漏場）；
    中繼無 game_result 旗標，改數 pitching_gamelog.relief_point>0（中繼點）。僅 kind A 有意義。"""
    if not gdate:
        return None
    p = {"y": season, "sno": game_sno, "d": gdate}
    with conn() as c:
        cur = c.cursor()

        def _games_cnt(sql: str, pid) -> int | None:
            if not pid:
                return None
            cur.execute(sql, {**p, "pid": pid})
            return cur.fetchone()[0]

        _le = "(game_date < %(d)s OR (game_date = %(d)s AND game_sno <= %(sno)s))"
        base = "SELECT count(*) FROM cpbl.games WHERE year=%(y)s AND kind_code='A' AND "
        win = _games_cnt(base + f"winning_pitcher_id=%(pid)s AND {_le}", win_pid)
        loss = _games_cnt(base + f"losing_pitcher_id=%(pid)s AND {_le}", lose_pid)
        save = _games_cnt(
            base + f"{pitcher_decisions.official_closer_sql('games')}=%(pid)s AND {_le}", closer_pid)
        mvp = _games_cnt(base + f"mvp_id=%(pid)s AND {_le}", mvp_pid)
        holds: dict[str, int] = {}
        for acnt in hold_acnts:
            cur.execute(
                "SELECT count(*) FROM cpbl.pitching_gamelog pg "
                "JOIN cpbl.games g ON g.year=pg.year AND g.kind_code=pg.kind_code "
                "AND g.game_sno=pg.game_sno "
                "WHERE pg.year=%(y)s AND pg.kind_code='A' AND pg.pitcher_acnt=%(a)s "
                "AND coalesce(pg.relief_point,0)>0 "
                "AND (g.game_date < %(d)s OR (g.game_date = %(d)s AND g.game_sno <= %(sno)s))",
                {**p, "a": acnt})
            holds[acnt] = cur.fetchone()[0]
    return {"win": win, "loss": loss, "save": save, "mvp": mvp, "hold": holds}


# ---- 能力值卡（遊戲風雷達圖）：以全史生涯 rate 對全聯盟母體求百分位 [PR] ----
# 不抄任何遊戲數字；每軸 = 我們自算的客觀指標相對「所有合格生涯球員」的 percent_rank。
# 等級 S–G 純由 PR 換算，方便一眼讀懂（教育用途，呼應 /predict）。


# ---------- 逐打席勝率（WP；推算） ----------
@lru_cache(maxsize=4)
def _wp_tables(span: str, kind: str):
    """快取 run_dist + WE 求解器（表小、跨 request 重用；重建後重啟 API 生效）。"""
    from cpbl.models.winprob import _load_dist, _we_solver
    dist = _load_dist(span, kind)
    we_top, we_bot = _we_solver(dist[("1", "___", 0)], dist[("2", "___", 0)])
    return dist, we_top, we_bot


@router.get("/api/v1/games/{game_sno}/winprob")
def game_winprob(
    game_sno: int,
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A", pattern="^(A|C|E|D|F)$"),
) -> dict:
    """逐打席主隊勝率（推算）：自建 run_dist × WE 邊界 DP（span 2018-2025 一軍）。

    每打席一點（打席開始時的局面 WP）；完賽補終點 1/0/0.5。中性隊伍 + 主場優勢，
    不含先發/戰力差 → 開局 ≈ 聯盟主場基準 0.528。
    """
    return _game_winprob(game_sno=game_sno, season=season, kind_code=kind_code)


@coalesced
def _game_winprob(game_sno: int, season: int, kind_code: str) -> dict:
    """逐打席勝率本體；#448 到達後合併（:mod:`cpbl.api.coalesce`，⛔ 不是快取）。"""
    from cpbl.models.winprob import wp_state
    span = "2018-2025"
    try:
        dist, we_top, we_bot = _wp_tables(span, "A")
    except RuntimeError:
        return {"items": [], "note": "win_expectancy 未建置"}
    with conn() as c:
        cur = c.cursor()
        cur.execute(
            "SELECT main_event_no, inning_seq, visiting_home_type, batting_order, out_cnt, "
            "is_change_player, hitter_acnt, hitter_name, first_base, second_base, third_base, "
            "visiting_score, home_score FROM cpbl.game_livelog "
            "WHERE year=%s AND kind_code=%s AND game_sno=%s ORDER BY main_event_no",
            (season, kind_code, game_sno))
        events = _dicts(cur)
        cur.execute(f"SELECT home_score, away_score, COALESCE({_DONE}, false) FROM cpbl.games "
                    "WHERE year=%s AND kind_code=%s AND game_sno=%s",
                    (season, kind_code, game_sno))
        fin = cur.fetchone()
    events.sort(key=lambda r: int(r["main_event_no"]))
    items, seen = [], set()
    pv = ph = 0
    for e in events:
        pre_v, pre_h = pv, ph
        pv = e["visiting_score"] if e.get("visiting_score") is not None else pv
        ph = e["home_score"] if e.get("home_score") is not None else ph
        if e.get("is_change_player") or not e.get("hitter_acnt"):
            continue
        pa_key = (e["inning_seq"], str(e["visiting_home_type"]),
                  e.get("batting_order"), e["hitter_acnt"])
        if pa_key in seen:
            continue
        seen.add(pa_key)
        bases = (("1" if e.get("first_base") else "_")
                 + ("2" if e.get("second_base") else "_")
                 + ("3" if e.get("third_base") else "_"))
        wp = wp_state(dist, we_top, we_bot, int(e["inning_seq"]),
                      str(e["visiting_home_type"]), pre_h - pre_v,
                      bases, int(e.get("out_cnt") or 0))
        items.append({"evt": e["main_event_no"], "inning": e["inning_seq"],
                      "half": str(e["visiting_home_type"]), "hitter": clean_name(e.get("hitter_name")),
                      "away": pre_v, "home": pre_h, "wp": round(wp, 4)})
    # 2026 起的季後 E／C：賽中部分比分（2026/E/1 的 3:0）不得補成終點 1/0（#237）；
    # 其餘賽別沿用原本的比分判斷，一字不動。
    if fin and requires_official_completion(kind_code, season):
        completed = bool(fin[2])
    else:
        completed = bool(fin and (fin[0] or 0) + (fin[1] or 0) > 0)
    if completed and items:
        final_wp = 1.0 if fin[0] > fin[1] else (0.0 if fin[0] < fin[1] else 0.5)
        items.append({"evt": None, "inning": None, "half": None, "hitter": None,
                      "away": fin[1], "home": fin[0], "wp": final_wp})
    return {"span": span, "completed": completed, "items": items}


# ---------- 生涯里程碑（本場達成） ----------
# 生涯前值 = seasons(歷年) + gamelog(本季本場之前，依日期再 sno 排序)；跨關卡=精確判定。
# 逐場僅 2018+：更早年份回空（不猜）。僅一軍例行（生涯數據慣例）。
_B_MARKS = [("hits", "安", 500), ("home_runs", "轟", 50), ("rbi", "打點", 500),
            ("sb", "盜壘", 100)]
_MILESTONE_G = 500  # 出賽場次關卡


@lru_cache(maxsize=4)
def _season_decisions(season: int, kind_code: str) -> dict[str, list[tuple[str, int, str]]]:
    """{pitcher_acnt: [(game_date, game_sno, 'W'|'L'|'SV'|'HLD'), ...]} 全季逐場 decisions（快取，
    只在 process 內首次請求該季/kind 時算一次；沒有官方救援來源的場次 SV 需逐場 livelog 重建，
    量體才需快取）。SV 與單場頁同一順序（`pitcher_decisions.official_saves`）。"""
    from collections import defaultdict
    out: dict[str, list] = defaultdict(list)
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT game_sno, game_date, home_score, away_score, closer_id FROM cpbl.games "
                    f"WHERE year=%s AND kind_code=%s AND {_DONE} "
                    "ORDER BY game_date, game_sno", (season, kind_code))
        games = cur.fetchall()
        flags: dict[int, list[tuple[str, bool | None]]] = defaultdict(list)
        cur.execute("SELECT game_sno, pitcher_acnt, is_save_ok FROM cpbl.pitching_game_flags "
                    "WHERE year=%s AND kind_code=%s", (season, kind_code))
        for sno, acnt, ok in cur.fetchall():
            flags[sno].append((acnt, ok))
        for sno, gdate, hs, aws, closer in games:
            cur.execute("SELECT * FROM cpbl.game_livelog WHERE year=%s AND kind_code=%s AND game_sno=%s",
                        (season, kind_code, sno))
            livelog = _dicts(cur)
            cur.execute("SELECT * FROM cpbl.pitching_gamelog WHERE year=%s AND kind_code=%s AND game_sno=%s",
                        (season, kind_code, sno))
            pitching = _dicts(cur)
            saves = pitcher_decisions.official_saves(flags.get(sno, []), closer)
            for acnt, d in pitcher_decisions.decide(livelog, pitching, hs, aws, saves=saves).items():
                out[acnt].append((str(gdate), sno, d))
    return dict(out)


# ── 中職史上紀錄（生涯累計型）偵測 ──
# 只做累計型（安/轟/打點/盜壘、三振/勝/救援/中繼）：seasons 表自 1990（聯盟元年）全史覆蓋，
# 判定可精確。單場型紀錄（單場最多安等）不做——gamelog 僅 2018+，看不到早年，無法誠實宣稱。
def _top2(totals: dict[str, int]) -> tuple[str | None, int, int]:
    """(最高者pid, 最高值, 次高值)。並列最高時次高=同值 → 超越共同保持人仍判「打破」。"""
    top_pid, top_v, second_v = None, 0, 0
    for pid, v in totals.items():
        if v > top_v:
            top_pid, top_v, second_v = pid, v, top_v
        elif v > second_v:
            second_v = v
    return top_pid, top_v, second_v


def _other_max(t2: tuple[str | None, int, int], pid) -> int:
    """排除自己後的史上最高值（自己是保持人時取次高）。"""
    top_pid, top_v, second_v = t2
    return second_v if str(top_pid) == str(pid) else top_v


def _record_text(pre: int, this: int, other_max: int, label: str, unit: str) -> str | None:
    """該場開打前 pre、本場貢獻 this、他人最高 other_max → 打破/追平/刷新 文案（無則 None）。"""
    if not this:
        return None
    post = pre + this
    if post < other_max:
        return None
    if pre > other_max:          # 已是唯一保持人：每一次都在改寫自己的紀錄
        return f"刷新中職{label}紀錄（第 {post} {unit}）"
    if post == other_max:
        return f"追平中職{label}紀錄（{post} {unit}）"
    return f"打破中職{label}紀錄（第 {post} {unit}）"


@router.get("/api/v1/games/{game_sno}/milestones")
def game_milestones(
    game_sno: int,
    season: int = Query(default_factory=current_season),
    kind_code: str = Query("A", pattern="^(A|C|E|D|F)$"),
) -> dict:
    """本場達成的生涯里程碑（安×500/轟×50/打點×500/盜×100/出賽×500；投手 K×500/出賽×500/勝投×50）
    ＋中職史上紀錄（生涯累計 8 項的打破/追平/刷新，置頂；單場型紀錄因 gamelog 僅 2018+ 不做）。"""
    return _game_milestones(game_sno=game_sno, season=season, kind_code=kind_code)


@coalesced
def _game_milestones(game_sno: int, season: int, kind_code: str) -> dict:
    """生涯里程碑本體；#448 到達後合併（:mod:`cpbl.api.coalesce`，⛔ 不是快取）。"""
    if kind_code != "A" or season < 2018:
        return {"items": []}
    items: list[dict] = []
    rec_items: list[dict] = []   # 中職史上紀錄（打破/追平/刷新），排序置頂
    # 全季逐場 decisions：lru 未命中時會自借一條連線，所以在下面的 `with conn()` 之前取
    # （#448：⛔ 不要搬回連線內——池滿時拿著一條等第二條會放大 PoolTimeout）。
    # 此處 kind_code 必為 "A"（上面已早退），與原本 `if kind_code == "A" else {}` 同值。
    season_dec = _season_decisions(season, "A")
    with conn() as c:
        cur = c.cursor()
        cur.execute("SELECT game_date, winning_pitcher_id FROM cpbl.games "
                    "WHERE year=%s AND kind_code='A' AND game_sno=%s", (season, game_sno))
        row = cur.fetchone()
        if not row or not row[0]:
            return {"items": []}
        gdate, win_pid = row
        # 打者：本場貢獻 + 生涯前值
        cur.execute(
            """
            WITH this AS (
              SELECT hitter_acnt pid, hitter_name name, coalesce(hits,0) hits,
                     coalesce(home_runs,0) home_runs, coalesce(rbi,0) rbi, coalesce(sb,0) sb
              FROM cpbl.batting_gamelog WHERE year=%(y)s AND kind_code='A' AND game_sno=%(sno)s
            ), hist AS (
              SELECT player_id pid, sum(coalesce(h,0)) hits, sum(coalesce(hr,0)) home_runs,
                     sum(coalesce(rbi,0)) rbi, sum(coalesce(sb,0)) sb, sum(coalesce(g,0)) g
              FROM cpbl.batting_seasons WHERE year < %(y)s GROUP BY player_id
            ), cur_season AS (
              SELECT bg.hitter_acnt pid, count(*) g, sum(coalesce(bg.hits,0)) hits,
                     sum(coalesce(bg.home_runs,0)) home_runs, sum(coalesce(bg.rbi,0)) rbi,
                     sum(coalesce(bg.sb,0)) sb
              FROM cpbl.batting_gamelog bg
              JOIN cpbl.games g ON g.year=bg.year AND g.kind_code=bg.kind_code AND g.game_sno=bg.game_sno
              WHERE bg.year=%(y)s AND bg.kind_code='A'
                AND (g.game_date < %(d)s OR (g.game_date = %(d)s AND g.game_sno < %(sno)s))
              GROUP BY bg.hitter_acnt
            )
            SELECT t.pid, t.name, t.hits, t.home_runs, t.rbi, t.sb,
                   coalesce(h.hits,0)+coalesce(cs.hits,0), coalesce(h.home_runs,0)+coalesce(cs.home_runs,0),
                   coalesce(h.rbi,0)+coalesce(cs.rbi,0), coalesce(h.sb,0)+coalesce(cs.sb,0),
                   coalesce(h.g,0)+coalesce(cs.g,0)
            FROM this t LEFT JOIN hist h ON h.pid=t.pid LEFT JOIN cur_season cs ON cs.pid=t.pid
            """,
            {"y": season, "sno": game_sno, "d": gdate})
        bat_rows = cur.fetchall()
        # 全聯盟打者生涯累計（截至該場開打前）→ 各項 top2，供史上紀錄判定
        cur.execute(
            """
            WITH hist AS (
              SELECT player_id pid, sum(coalesce(h,0)) h, sum(coalesce(hr,0)) hr,
                     sum(coalesce(rbi,0)) rbi, sum(coalesce(sb,0)) sb
              FROM cpbl.batting_seasons WHERE year < %(y)s GROUP BY player_id
            ), cur_s AS (
              SELECT bg.hitter_acnt pid, sum(coalesce(bg.hits,0)) h,
                     sum(coalesce(bg.home_runs,0)) hr, sum(coalesce(bg.rbi,0)) rbi,
                     sum(coalesce(bg.sb,0)) sb
              FROM cpbl.batting_gamelog bg
              JOIN cpbl.games g ON g.year=bg.year AND g.kind_code=bg.kind_code AND g.game_sno=bg.game_sno
              WHERE bg.year=%(y)s AND bg.kind_code='A'
                AND (g.game_date < %(d)s OR (g.game_date = %(d)s AND g.game_sno < %(sno)s))
              GROUP BY bg.hitter_acnt
            )
            SELECT coalesce(h.pid, c.pid),
                   coalesce(h.h,0)+coalesce(c.h,0), coalesce(h.hr,0)+coalesce(c.hr,0),
                   coalesce(h.rbi,0)+coalesce(c.rbi,0), coalesce(h.sb,0)+coalesce(c.sb,0)
            FROM hist h FULL OUTER JOIN cur_s c ON c.pid = h.pid
            """,
            {"y": season, "sno": game_sno, "d": gdate})
        bat_all = cur.fetchall()
        bat_top2 = [_top2({str(r[0]): int(r[i]) for r in bat_all}) for i in (1, 2, 3, 4)]
        for _pid, name, th, thr, trbi, tsb, ph, phr, prbi, psb, pg in bat_rows:
            for j, (this_v, pre_v, label, step, rlabel, unit) in enumerate([
                    (th, ph, "安", 500, "安打", "安"), (thr, phr, "轟", 50, "全壘打", "轟"),
                    (trbi, prbi, "打點", 500, "打點", "打點"), (tsb, psb, "盜壘", 100, "盜壘", "盜壘")]):
                rec = _record_text(pre_v, this_v, _other_max(bat_top2[j], _pid), rlabel, unit)
                if rec:
                    rec_items.append({"player": name, "text": rec})
                    continue   # 紀錄文案已含累計數字，同項整數關卡不重複標
                if this_v and pre_v == 0:
                    items.append({"player": name, "text": f"生涯首{label}"})
                elif this_v and (pre_v + this_v) // step > pre_v // step:
                    mark = ((pre_v + this_v) // step) * step
                    items.append({"player": name, "text": f"生涯第 {mark} {label}"})
            if pg == 0:
                items.append({"player": name, "text": "一軍初登場"})
            elif (pg + 1) % _MILESTONE_G == 0:
                items.append({"player": name, "text": f"生涯第 {pg + 1} 場出賽"})
        # 投手：K / 局數（取代出賽）/ 勝投 / 中繼(HLD) / 後援(SV)
        # ip 欄為棒球記法 X.1=X⅓／X.2=X⅔，非小數，逐列轉出局數再加總（直接加小數會錯進位）。
        cur.execute(
            """
            WITH this AS (
              SELECT pitcher_acnt pid, pitcher_name name, coalesce(so,0) so,
                     coalesce(inning_pitched_cnt,0)*3 + coalesce(inning_pitched_div3,0) outs
              FROM cpbl.pitching_gamelog WHERE year=%(y)s AND kind_code='A' AND game_sno=%(sno)s
            ), hist AS (
              SELECT player_id pid, sum(coalesce(so,0)) so, sum(coalesce(w,0)) w,
                     sum(coalesce(sv,0)) sv, sum(coalesce(hld,0)) hld,
                     sum(floor(coalesce(ip,0))*3 + round((coalesce(ip,0)-floor(coalesce(ip,0)))*10)) outs
              FROM cpbl.pitching_seasons WHERE year < %(y)s GROUP BY player_id
            ), cur_season AS (
              SELECT pg.pitcher_acnt pid, sum(coalesce(pg.so,0)) so,
                     sum(coalesce(pg.inning_pitched_cnt,0)*3 + coalesce(pg.inning_pitched_div3,0)) outs
              FROM cpbl.pitching_gamelog pg
              JOIN cpbl.games g ON g.year=pg.year AND g.kind_code=pg.kind_code AND g.game_sno=pg.game_sno
              WHERE pg.year=%(y)s AND pg.kind_code='A'
                AND (g.game_date < %(d)s OR (g.game_date = %(d)s AND g.game_sno < %(sno)s))
              GROUP BY pg.pitcher_acnt
            ), cur_w AS (
              SELECT winning_pitcher_id pid, count(*) w FROM cpbl.games
              WHERE year=%(y)s AND kind_code='A' AND winning_pitcher_id IS NOT NULL
                AND (game_date < %(d)s OR (game_date = %(d)s AND game_sno < %(sno)s))
              GROUP BY winning_pitcher_id
            )
            SELECT t.pid, t.name, t.so, t.outs,
                   coalesce(h.so,0)+coalesce(cs.so,0),
                   coalesce(h.w,0)+coalesce(cw.w,0),
                   coalesce(h.outs,0)+coalesce(cs.outs,0), coalesce(h.sv,0), coalesce(h.hld,0)
            FROM this t LEFT JOIN hist h ON h.pid=t.pid
            LEFT JOIN cur_season cs ON cs.pid=t.pid LEFT JOIN cur_w cw ON cw.pid=t.pid
            """,
            {"y": season, "sno": game_sno, "d": gdate})
        pit_rows = cur.fetchall()
        # 全聯盟投手生涯累計（截至該場開打前）→ 各項 top2，供史上紀錄判定。
        # SV/HLD 本季增量與里程碑同源（season_dec 重建 / relief_point），與 hist 欄位口徑一致。
        pp = {"y": season, "sno": game_sno, "d": gdate}
        cur.execute(
            "SELECT player_id, sum(coalesce(so,0)), sum(coalesce(w,0)), "
            "sum(coalesce(sv,0)), sum(coalesce(hld,0)) "
            "FROM cpbl.pitching_seasons WHERE year < %(y)s GROUP BY player_id", pp)
        pit_hist = {str(r[0]): (int(r[1]), int(r[2]), int(r[3]), int(r[4])) for r in cur.fetchall()}
        cur.execute(
            "SELECT pg.pitcher_acnt, sum(coalesce(pg.so,0)) FROM cpbl.pitching_gamelog pg "
            "JOIN cpbl.games g ON g.year=pg.year AND g.kind_code=pg.kind_code AND g.game_sno=pg.game_sno "
            "WHERE pg.year=%(y)s AND pg.kind_code='A' "
            "AND (g.game_date < %(d)s OR (g.game_date = %(d)s AND g.game_sno < %(sno)s)) "
            "GROUP BY pg.pitcher_acnt", pp)
        cur_so = {str(r[0]): int(r[1]) for r in cur.fetchall()}
        cur.execute(
            "SELECT winning_pitcher_id, count(*) FROM cpbl.games "
            "WHERE year=%(y)s AND kind_code='A' AND winning_pitcher_id IS NOT NULL "
            "AND (game_date < %(d)s OR (game_date = %(d)s AND game_sno < %(sno)s)) "
            "GROUP BY winning_pitcher_id", pp)
        cur_w = {str(r[0]): int(r[1]) for r in cur.fetchall()}

        def _dec_prior(acnt: str, code: str) -> int:
            return sum(1 for d in season_dec.get(acnt, [])
                       if d[2] == code and (d[0], d[1]) < (str(gdate), game_sno))

        pit_pids = set(pit_hist) | set(cur_so) | set(cur_w) | set(season_dec)
        tot: dict[str, dict[str, int]] = {"so": {}, "w": {}, "sv": {}, "hld": {}}
        for pid2 in pit_pids:
            h4 = pit_hist.get(pid2, (0, 0, 0, 0))
            tot["so"][pid2] = h4[0] + cur_so.get(pid2, 0)
            tot["w"][pid2] = h4[1] + cur_w.get(pid2, 0)
            tot["sv"][pid2] = h4[2] + _dec_prior(pid2, "SV")
            tot["hld"][pid2] = h4[3] + _dec_prior(pid2, "HLD")
        pit_top2 = {k: _top2(v) for k, v in tot.items()}

        for pid, name, tso, this_outs, pso, pw, prior_outs, hist_sv, hist_hld in pit_rows:
            rec = _record_text(pso, tso, _other_max(pit_top2["so"], pid), "三振", "次三振")
            if rec:
                rec_items.append({"player": name, "text": rec})
            elif tso and (pso + tso) // 500 > pso // 500:
                items.append({"player": name, "text": f"生涯第 {((pso + tso) // 500) * 500} 次三振"})
            total_outs = prior_outs + this_outs
            if this_outs and total_outs // 1500 > prior_outs // 1500:   # 1500 出局＝500 局
                items.append({"player": name, "text": f"生涯第 {(total_outs // 1500) * 500} 局"})
            elif prior_outs == 0 and this_outs:
                items.append({"player": name, "text": "一軍初登板"})
            if win_pid and str(pid) == str(win_pid):
                rec = _record_text(pw, 1, _other_max(pit_top2["w"], pid), "勝投", "勝")
                if rec:
                    rec_items.append({"player": name, "text": rec})
                elif pw == 0:
                    items.append({"player": name, "text": "生涯首勝"})
                elif (pw + 1) % 50 == 0:
                    items.append({"player": name, "text": f"生涯第 {pw + 1} 勝"})
            # 中繼(HLD)/後援(SV) ×50：本季逐場 decisions 快取（同套邏輯已用於本場決勝標記）
            games_this_p = season_dec.get(str(pid), [])
            prior_games = [d for d in games_this_p if (d[0], d[1]) < (str(gdate), game_sno)]
            today_dec = next((d[2] for d in games_this_p
                              if d[0] == str(gdate) and d[1] == game_sno), None)
            for label, step, code, hist_v, rkey, rlabel, runit in (
                    ("中繼", 50, "HLD", hist_hld, "hld", "中繼", "次中繼"),
                    ("後援", 50, "SV", hist_sv, "sv", "救援", "次救援")):
                if today_dec != code:
                    continue
                pre_total = hist_v + sum(1 for d in prior_games if d[2] == code)
                rec = _record_text(pre_total, 1, _other_max(pit_top2[rkey], pid), rlabel, runit)
                if rec:
                    rec_items.append({"player": name, "text": rec})
                elif pre_total == 0:
                    items.append({"player": name, "text": f"生涯首次{label}"})
                elif (pre_total + 1) % step == 0:
                    items.append({"player": name, "text": f"生涯第 {pre_total + 1} 次{label}"})
    return {"items": rec_items + items}
