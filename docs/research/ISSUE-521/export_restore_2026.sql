-- #521 一次性：匯出一個賽別重寫前的分項列，輸出本身就是可以直接執行的還原 SQL。
--
-- 匯出（唯讀，一個賽別一份；輸出存 Mac 私有證據目錄並算 SHA256，不進 repo）：
--   docker exec -i prod_pg psql -X -q -U "$DB_USER" -d "$DB_NAME" -v kind=D -f - < export_restore_2026.sql > restore-D.sql
-- 還原（單一交易；只在 #478 把 2026 併入生涯基底之前有效）：
--   docker exec -i prod_pg psql -X -q -U "$DB_USER" -d "$DB_NAME" -f - < restore-D.sql
--
-- 還原依序：與 rewrite_splits_2026.py 相同的表鎖 → 基底指紋必須和匯出時相同（結轉過就拒絕）→ 刪除該賽別的 2026 列與
-- 生涯列 → 匯回（含原寫入時間）→ 逐表核對指紋 → 提交。任何一步不符就整筆回滾。
-- 指紋算法與 rewrite_splits_2026.py 的 _mark 相同，所以還原後的 plan 雜湊會回到重寫前的值。

\set ON_ERROR_STOP 1
\pset format unaligned
\pset tuples_only on
\set mark 'count(*) || \':\' || coalesce(sum((\'x\' || substr(md5(to_jsonb(s)::text), 1, 15))::bit(60)::bigint::numeric), 0) || \':\' || coalesce(sum((\'x\' || substr(md5(to_jsonb(s)::text), 17, 15))::bit(60)::bigint::numeric), 0)'
\set check 'DO $check$ BEGIN IF (SELECT %s FROM cpbl.%I s WHERE %s) IS DISTINCT FROM %L THEN RAISE EXCEPTION %L; END IF; END $check$;'

SELECT :'kind' IN ('A', 'D') AS kind_ok \gset
\if :kind_ok
\else
  \warn 'kind 只能是 A 或 D'
  DO $$ BEGIN RAISE EXCEPTION 'kind 只能是 A 或 D'; END $$;
\endif

BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TimeZone = 'Asia/Taipei';
SELECT format('kind_code = %L AND year IN (2026, 9999)', :'kind') AS splits, format('kind_code = %L AND year = 2026', :'kind') AS vs_team \gset

\echo '\\set ON_ERROR_STOP 1'
SELECT format('DO $check$ BEGIN IF current_database() <> %L THEN RAISE EXCEPTION %L; END IF; END $check$;', current_database(), '資料庫不是匯出的那一個');
\echo 'BEGIN ISOLATION LEVEL REPEATABLE READ;'
\echo 'SET LOCAL TimeZone = \'Asia/Taipei\';'
\echo 'SET LOCAL lock_timeout = \'5s\';'
\echo 'SET LOCAL statement_timeout = \'120s\';'
\echo 'LOCK TABLE cpbl.batting_splits, cpbl.pitching_splits, cpbl.batting_vs_team, cpbl.pitching_vs_team, cpbl.batting_splits_career_base, cpbl.pitching_splits_career_base IN SHARE ROW EXCLUSIVE MODE;'
SELECT format(:'check', :'mark', 'batting_splits_career_base', 'true', (SELECT :mark FROM cpbl.batting_splits_career_base s), '打擊生涯基底已不是匯出時的內容（可能已結轉），不得單獨還原');
SELECT format(:'check', :'mark', 'pitching_splits_career_base', 'true', (SELECT :mark FROM cpbl.pitching_splits_career_base s), '投球生涯基底已不是匯出時的內容（可能已結轉），不得單獨還原');

SELECT format('DELETE FROM cpbl.batting_splits WHERE %s;', :'splits');
\echo 'COPY cpbl.batting_splits FROM stdin;'
COPY (SELECT * FROM cpbl.batting_splits WHERE :splits ORDER BY year, acnt, item_group_code, item_index, item_name) TO STDOUT;
\echo '\\.'
SELECT format('DELETE FROM cpbl.pitching_splits WHERE %s;', :'splits');
\echo 'COPY cpbl.pitching_splits FROM stdin;'
COPY (SELECT * FROM cpbl.pitching_splits WHERE :splits ORDER BY year, acnt, item_group_code, item_index, item_name) TO STDOUT;
\echo '\\.'
SELECT format('DELETE FROM cpbl.batting_vs_team WHERE %s;', :'vs_team');
\echo 'COPY cpbl.batting_vs_team FROM stdin;'
COPY (SELECT * FROM cpbl.batting_vs_team WHERE :vs_team ORDER BY acnt, fight_team_code) TO STDOUT;
\echo '\\.'
SELECT format('DELETE FROM cpbl.pitching_vs_team WHERE %s;', :'vs_team');
\echo 'COPY cpbl.pitching_vs_team FROM stdin;'
COPY (SELECT * FROM cpbl.pitching_vs_team WHERE :vs_team ORDER BY acnt, fight_team_code) TO STDOUT;
\echo '\\.'

SELECT format(:'check', :'mark', 'batting_splits', :'splits', (SELECT :mark FROM cpbl.batting_splits s WHERE :splits), 'batting_splits 還原後與匯出不同');
SELECT format(:'check', :'mark', 'pitching_splits', :'splits', (SELECT :mark FROM cpbl.pitching_splits s WHERE :splits), 'pitching_splits 還原後與匯出不同');
SELECT format(:'check', :'mark', 'batting_vs_team', :'vs_team', (SELECT :mark FROM cpbl.batting_vs_team s WHERE :vs_team), 'batting_vs_team 還原後與匯出不同');
SELECT format(:'check', :'mark', 'pitching_vs_team', :'vs_team', (SELECT :mark FROM cpbl.pitching_vs_team s WHERE :vs_team), 'pitching_vs_team 還原後與匯出不同');
\echo 'COMMIT;'
COMMIT;
