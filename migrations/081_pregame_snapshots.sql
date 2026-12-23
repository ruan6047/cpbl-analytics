-- #396：一軍例行賽賽前看點保存（append-only；唯一 writer＝cpbl-pregame-publish）。
-- 純新增（expand），整檔冪等（cpbl.db.migrate() 每次全跑；正式站只單獨執行本檔）。
--
-- 不變量（DB 層保證，不依賴呼叫端）：
--   1. 一場可有多版，版本號遞增；內容改變才新增一版，舊版原樣留存。
--   2. 只收一軍例行賽 A，而且發布時刻必須早於當時已知的開賽時刻——開打後不可能寫入「賽前」版本。
--   3. 提交後不可變：UPDATE／DELETE／TRUNCATE 一律拒絕；sync_table 式 ON CONFLICT DO UPDATE 同樣被擋。
-- target_game_date＝發布當下的比賽日：延賽改期後舊版留在原日期，不會被當成新日期的看點。
-- 看點、引用名單與資料時間都在 payload（形狀見 src/cpbl/pregame/publisher.py），⛔ 不拆多表。

CREATE TABLE IF NOT EXISTS cpbl.pregame_snapshots (
    year               SMALLINT NOT NULL CHECK (year BETWEEN 1990 AND 2100),
    kind_code          TEXT NOT NULL CHECK (kind_code = 'A'),
    game_sno           INTEGER NOT NULL CHECK (game_sno > 0),
    version            INTEGER NOT NULL CHECK (version >= 1),
    target_game_date   DATE NOT NULL,
    scheduled_start_at TIMESTAMPTZ NOT NULL,
    published_at       TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    content_hash       TEXT NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    payload            JSONB NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    PRIMARY KEY (year, kind_code, game_sno, version),
    CONSTRAINT pregame_snapshots_before_start CHECK (published_at < scheduled_start_at)
);

CREATE OR REPLACE FUNCTION cpbl.reject_pregame_snapshot_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'cpbl.% 不可變：拒絕 %（賽前看點發布後不得修改；內容改變只能新增一版）',
        TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'restrict_violation';
END
$$;

CREATE OR REPLACE TRIGGER pregame_snapshots_immutable
    BEFORE UPDATE OR DELETE ON cpbl.pregame_snapshots
    FOR EACH ROW EXECUTE FUNCTION cpbl.reject_pregame_snapshot_mutation();
CREATE OR REPLACE TRIGGER pregame_snapshots_no_truncate
    BEFORE TRUNCATE ON cpbl.pregame_snapshots
    FOR EACH STATEMENT EXECUTE FUNCTION cpbl.reject_pregame_snapshot_mutation();
