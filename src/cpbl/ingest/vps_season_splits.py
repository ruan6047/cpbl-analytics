"""Recompute product splits with a pinned career anchor and without replacing other kinds."""

from psycopg import sql

from cpbl.completion import completed_games_sql_with_evidence
from cpbl.db import conn
from cpbl.ingest import splits_calc
from cpbl.ingest.vps_derived import _digest, _finish, _need, _still_current, _transaction

KEYS = {
    "batting_splits": ("acnt","item_group_code","item_index","item_name"),
    "pitching_splits": ("acnt","item_group_code","item_index","item_name"),
    "batting_vs_team": ("acnt","fight_team_code"),
    "pitching_vs_team": ("acnt","fight_team_code"),
}
CAREER = 9999
SPLIT_COLUMNS = {"batting": tuple(splits_calc._BSCB_COLS), "pitching": tuple(splits_calc._PSCB_COLS)}


def career_base_fingerprint(c):
    result={}
    for side in ("batting","pitching"):
        name=side+"_splits_career_base"
        query=sql.SQL("""SELECT to_jsonb(b) FROM {table} b WHERE kind_code IN ('A','D')
                         ORDER BY kind_code,acnt,item_group_code,item_index,item_name""").format(
            table=sql.Identifier("cpbl",name))
        rows=[row[0] for row in c.execute(query).fetchall()]
        _need({row["kind_code"] for row in rows}=={"A","D"},"derived_splits_career_base_absent")
        result[side]=rows
    return _digest(result)


def read_counts(c,year,kinds):
    """各鍵的計數欄；``year=None`` 讀生涯基底。NULL 視為 0，投球局數一律換成總出局數。"""
    result={}
    for side,cols in SPLIT_COLUMNS.items():
        def value(col):
            field=sql.SQL("COALESCE({},0)").format(sql.Identifier(col))
            if year is not None and col=="inning_pitched_div3":  # 主表拆成整數局與餘出局；基底已是總出局數
                return sql.SQL("COALESCE(inning_pitched_cnt,0)*3+{}").format(field)
            return field
        query=sql.SQL("""SELECT kind_code,acnt,item_group_code,item_index,item_name,{values} FROM {table}
                         WHERE kind_code=ANY(%s)""").format(
            values=sql.SQL(",").join(map(value,cols)),
            table=sql.Identifier("cpbl",side+("_splits_career_base" if year is None else "_splits")))
        params=[list(kinds)]
        if year is not None:
            query,params=query+sql.SQL(" AND year=%s"),[*params,year]
        result[side]={tuple(row[:5]):tuple(row[5:]) for row in c.execute(query,params).fetchall()}
    return result


def career_base_rolled(base,season,career):
    """現有生涯列必須等於「基底」（剛結轉、本季還沒有列）或「基底＋當年當季列」。

    兩者都不是，代表基底停在更早的球季：此時重算會讓中間那一季從生涯消失，而且不報錯。
    """
    for side in SPLIT_COLUMNS:
        if career[side]==base[side]:
            continue
        combined=dict(base[side])
        for key,row in season[side].items():
            combined[key]=tuple(map(sum,zip(combined[key],row,strict=True))) if key in combined else row
        if career[side]!=combined:
            return False
    return True


def _coverage(c,year,kind):
    done=completed_games_sql_with_evidence("g")
    rows=c.execute(f"""
        SELECT g.game_sno,
               (SELECT jsonb_agg(to_jsonb(b)-'updated_at' ORDER BY hitter_acnt) FROM cpbl.batting_gamelog b
                 WHERE (b.year,b.kind_code,b.game_sno)=(g.year,g.kind_code,g.game_sno)
                 HAVING bool_and(b.plate_appearances IS NOT NULL AND b.hits IS NOT NULL AND b.home_runs IS NOT NULL
                         AND b.total_bases IS NOT NULL AND b.bb IS NOT NULL AND b.so IS NOT NULL)),
               (SELECT jsonb_agg(to_jsonb(p)-'updated_at' ORDER BY pitcher_acnt) FROM cpbl.pitching_gamelog p
                 WHERE (p.year,p.kind_code,p.game_sno)=(g.year,g.kind_code,g.game_sno)
                 HAVING bool_and(p.plate_appearances IS NOT NULL AND p.inning_pitched_cnt IS NOT NULL
                         AND p.inning_pitched_div3 IS NOT NULL AND p.earned_runs IS NOT NULL AND p.so IS NOT NULL)),
               (SELECT r.source_version FROM cpbl.game_recap_builds pb
                 JOIN cpbl.game_recap_source_revisions pr ON pr.id=pb.livelog_revision_id AND pr.source_kind='livelog'
                 JOIN LATERAL (
                   SELECT detail,source_version FROM cpbl.game_source_revisions
                   WHERE (year,kind_code,game_sno)=(g.year,g.kind_code,g.game_sno)
                      AND source='livelog' AND outcome='available'
                   ORDER BY last_seen_at DESC,id DESC LIMIT 1
                 ) r ON r.detail->>'livelog_manifest_sha256'=pr.source_sha256
                    AND r.detail->>'livelog_residual_rows'='0'
                 WHERE (pb.year,pb.kind_code,pb.game_sno)=(g.year,g.kind_code,g.game_sno)
                   AND pb.state='published'
                 LIMIT 1)
          FROM cpbl.games g WHERE g.year=%s AND g.kind_code=%s AND {done}
         ORDER BY g.game_sno
         """,(year,kind)).fetchall()
    _need(bool(rows) and len({row[0] for row in rows})==len(rows)
          and all(bat and pit and source for _,bat,pit,source in rows),"derived_splits_canonical_coverage")
    return rows


def _keys(c,table,year,kind):
    identities=sql.SQL(",").join(map(sql.Identifier,KEYS[table]))
    query=sql.SQL("SELECT {keys} FROM {table} WHERE year=%s AND kind_code=%s").format(
        keys=identities,table=sql.Identifier("cpbl",table))
    return set(c.execute(query,(year,kind)).fetchall())


def execute(run,year,kinds,anchor,previous,expiry):
    output={}
    for kind in kinds:
        _still_current(expiry)
        with conn() as c:
            _transaction(c)
            try:
                _need(career_base_fingerprint(c)==anchor,"derived_splits_career_base_changed")
                observed=_coverage(c,year,kind)
            except ValueError as error:
                output[kind]={"state":"pending","reason":str(error)}
                continue
            digest=_digest({"games":observed,"anchor":anchor})
            # Daily game scope comes from the shared natural scheduler; compare after a successful
            # complete rebuild, and keep safety against an unexpected disappearing output row.
            if previous.get(kind)==digest:
                continue
            if not career_base_rolled(*(read_counts(c,y,(kind,)) for y in (None,year,CAREER))):
                output[kind]={"state":"pending","reason":"derived_splits_career_base_not_rolled"}
                continue
            checked=[(table,y) for table in KEYS for y in ((year,9999) if table.endswith("_splits") else (year,))]
            saved={(table,y):_keys(c,table,y,kind) for table,y in checked}
            with splits_calc.scoped_transaction(c):
                seasonal=splits_calc.build_splits(year,(kind,))
                career=splits_calc.build_career(year,(kind,),scoped=True)
            _need(all(before<=_keys(c,table,y,kind) for (table,y),before in saved.items()),
                  "derived_splits_output_key_regression")
            _still_current(expiry)
            _finish(run,c)
            output[kind]={"state":"verified","basis":digest,"season":seasonal,"career":career}
            run.detail["splits_results"]=output
    return output
