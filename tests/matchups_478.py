"""#478 投打對戰測試共用：在隔離庫造一場完整的比賽。球員、隊伍與數字都是假值。"""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

from cpbl import db
from cpbl.ingest import matchup_calc as calc
from cpbl.ingest import matchup_store as store
from tests.test_vps_splits_correction_478 import _insert

HOME, AWAY = "HHH011", "VVV011"
# 每種結果在單場成績上該有的數字，和程式的對照表分開寫
OUTCOMES = {
    "一安": {"plate_appearances": 1, "at_bats": 1, "hits": 1, "singles": 1, "total_bases": 1},
    "三振": {"plate_appearances": 1, "at_bats": 1, "so": 1},
    "四壞": {"plate_appearances": 1, "bb": 1},
}
PLAY = {"is_change_player": False, "ball_cnt": 0, "strike_cnt": 1, "pitch_cnt": 1, "out_cnt": 0,
        "visiting_score": 0, "home_score": 0, "content": ""}


def player(n: int) -> str:
    return f"{n:010d}"


def play(c, year: int, kind: str, sno: int, day: date, *turns: tuple[int, int, str], final: bool = True) -> None:
    """下半局依序的打席：（打者, 投手, 結果）。逐打席、打者與投手單場成績一致。"""
    _insert(c, "games", year=year, kind_code=kind, game_season_code="1", game_sno=sno, game_date=day,
            home_team_code=HOME, home_team_name="主隊", away_team_code=AWAY, away_team_name="客隊", home_score=1, away_score=2)
    if final:
        _insert(c, "game_schedule_status_revisions", year=year, kind_code=kind, game_season_code="1", game_sno=sno,
                raw_present_status=1, raw_game_result="0", raw_game_date=day, raw_pre_exe_date=day,
                payload_hash=f"{kind}{year}{sno}", raw_payload="{}")
    batting: dict[int, Counter] = {}
    pitching: dict[int, Counter] = {}
    inning, last = 1, None
    for at, (hitter, pitcher, outcome) in enumerate(turns, 1):
        inning, last = inning + (hitter == last), hitter      # 同一人連續打擊會被看成同一個打席，換到下一局
        _insert(c, "game_livelog", year=year, kind_code=kind, game_sno=sno, main_event_no=f"1000{at:03d}000",
                inning_seq=inning, visiting_home_type="2", hitter_acnt=player(hitter), hitter_name=f"打者{hitter}", pitcher_acnt=player(pitcher),
                pitcher_name=f"投手{pitcher}", batting_order=(at - 1) % 9 + 1, batting_action_name=outcome,
                action_name=outcome, is_strike=outcome != "四壞", is_ball=outcome == "四壞", **PLAY)
        batting.setdefault(hitter, Counter()).update(OUTCOMES[outcome])
        pitching.setdefault(pitcher, Counter()).update(OUTCOMES[outcome])
    for side, home_or_away, lines, fields in (("hitter", "2", batting, calc.BATTING_BOX_FIELDS),
                                              ("pitcher", "1", pitching, calc.PITCHING_BOX_FIELDS)):
        for number, line in lines.items():
            _insert(c, "batting_gamelog" if side == "hitter" else "pitching_gamelog", year=year, kind_code=kind,
                    game_sno=sno, visiting_home_type=home_or_away, **{f"{side}_acnt": player(number)},
                    **{name: line[name] for name in fields})


def matchup(c, table: str, hitter: int, pitcher: int, outcomes: dict[str, int], **columns) -> None:
    """一列對戰（主表、基底表共用），計數由各種結果的次數加總。"""
    total: Counter = Counter()
    for outcome, times in outcomes.items():
        total.update({name: value * times for name, value in OUTCOMES[outcome].items()})
    row = calc.combine([{**dict.fromkeys(calc.COUNT_FIELDS, 0), **total, "hitter_acnt": player(hitter),
                         "pitcher_acnt": player(pitcher), "hitter_name": f"舊名{hitter}", "pitcher_name": f"投手{pitcher}",
                         "hitter_team_no": "OLD011", "pitcher_team_no": AWAY}])
    _insert(c, table.removeprefix("cpbl."), **row, **columns)


def rows(year: int, kind: str = "A") -> dict[tuple[int, int], tuple[int, int, int]]:
    """表內的列：（打者, 投手）→（打席, 安打, 三振）。"""
    with db.conn() as c:
        return {(int(h), int(p)): tuple(rest) for h, p, *rest in c.execute(
            f"SELECT hitter_acnt, pitcher_acnt, plate_appearances, hits, so FROM {store.TABLE} "
            "WHERE year = %s AND kind_code = %s", (year, kind)).fetchall()}


def dump(table: str = store.TABLE) -> list[str]:
    with db.conn() as c:
        return [row[0] for row in c.execute(f"SELECT t::text FROM {table} t ORDER BY 1").fetchall()]


def handbook_sql(title: str) -> list[str]:
    """手冊裡第一行是 ``-- title`` 的 SQL，拆成一句一句。"""
    text = (Path(__file__).parents[1] / "docs/AI_RUNBOOK.md").read_text(encoding="utf-8")
    (block,) = [part.split("```")[0] for part in text.split("```sql\n")[1:] if part.lstrip().startswith(f"-- {title}")]
    return [statement for statement in block.split(";\n") if statement.strip()]


def run_handbook(title: str) -> list[list[tuple]]:
    """照手冊執行，回傳每個查詢的結果；手冊寫的是唯讀交易，寫入會失敗。"""
    first, *queries, last = handbook_sql(title)
    assert first.strip().endswith("BEGIN READ ONLY") and last.strip() == "ROLLBACK"
    with db.conn() as c:
        c.execute("SET TRANSACTION READ ONLY")
        return [c.execute(query).fetchall() for query in queries]
