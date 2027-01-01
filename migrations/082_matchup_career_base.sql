-- #478：投打對戰自算用的五張表（只新增、冪等；正式站只單獨執行本檔）。
--
-- 生涯列（batter_pitcher_matchups.year=9999）＝基底（到 2026 季末）＋2027 起各年年度列合計，讀取端不變。
-- 基底、不顯示名單、快照與收據只由 python -m cpbl.ingest.matchup_correction 寫入；場數由每日更新與手動重算寫入。

-- 到 2026 季末的生涯基底，只含一軍例行賽 A、台灣大賽 C、季後挑戰賽 E。沒有打席的配對不成列。
CREATE TABLE IF NOT EXISTS cpbl.batter_pitcher_matchup_career_base (
    kind_code         text NOT NULL CHECK (kind_code IN ('A', 'C', 'E')),
    hitter_acnt       text NOT NULL,
    pitcher_acnt      text NOT NULL,
    hitter_name       text,
    pitcher_name      text,
    hitter_team_no    text,
    pitcher_team_no   text,
    plate_appearances int  NOT NULL CHECK (plate_appearances > 0),
    at_bats           int  NOT NULL,
    hits              int  NOT NULL,
    rbi               int  NOT NULL,
    singles           int  NOT NULL,
    doubles           int  NOT NULL,
    triples           int  NOT NULL,
    home_runs         int  NOT NULL,
    total_bases       int  NOT NULL,
    sac_hit           int  NOT NULL,
    sac_fly           int  NOT NULL,
    bb                int  NOT NULL,
    ibb               int  NOT NULL,
    hbp               int  NOT NULL,
    so                int  NOT NULL,
    ground_out        int  NOT NULL,
    fly_out           int  NOT NULL,
    avg               real,
    obp               real,
    slg               real,
    ops               real,
    goao              real,
    -- official＝官方列照用；official_plus＝官方列加抓取後的比賽；corrected＝官方列更正為自算；computed＝沒有官方列，自算
    source            text NOT NULL CHECK (source IN ('official', 'official_plus', 'corrected', 'computed')),
    PRIMARY KEY (kind_code, hitter_acnt, pitcher_acnt)
);

-- 不顯示生涯對戰的打者：沒有官方生涯列，而且例行賽自算合計與季表生涯打席不同。年度列不受影響。
CREATE TABLE IF NOT EXISTS cpbl.batter_pitcher_matchup_career_hidden (
    hitter_acnt   text PRIMARY KEY,
    pa_difference int NOT NULL CHECK (pa_difference <> 0)  -- 自算合計 − 季表生涯打席
);

-- 補正前的整張對戰表（含二軍與比例欄），還原用。2027 球季結束前不刪。
CREATE TABLE IF NOT EXISTS cpbl.batter_pitcher_matchups_official_snapshot (
    LIKE cpbl.batter_pitcher_matchups INCLUDING DEFAULTS,
    PRIMARY KEY (year, kind_code, hitter_acnt, pitcher_acnt)
);

-- 補正的收據，只有一列：補正當下快照與基底的指紋。還原、重設、手動重算前先比對，來源缺了或被改過就不做。
CREATE TABLE IF NOT EXISTS cpbl.batter_pitcher_matchup_correction (
    only_one        boolean PRIMARY KEY DEFAULT true CHECK (only_one),
    snapshot_rows   int  NOT NULL CHECK (snapshot_rows > 0),
    snapshot_sha256 text NOT NULL,
    base_sha256     text NOT NULL,
    applied_at      timestamptz NOT NULL DEFAULT now()
);

-- 2027 起每季每個賽別上次成功寫入時算進去的完賽場數，和年度列、生涯列在同一筆交易寫入。之後讀到的場數比這裡少就不寫。
CREATE TABLE IF NOT EXISTS cpbl.batter_pitcher_matchup_season_games (
    year         int  NOT NULL CHECK (year BETWEEN 2027 AND 9998),
    kind_code    text NOT NULL CHECK (kind_code IN ('A', 'C', 'E')),
    games        int  NOT NULL CHECK (games >= 0),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    through_date date,  -- 算進去的最後一場的比賽日，畫面上的「對戰資料到」；沒有場次或已 reset-daily 時是空值
    PRIMARY KEY (year, kind_code)
);
-- 給跑過本檔早期草稿、表已經存在的隔離庫補欄位；正式庫第一次執行時上面已經建好。
ALTER TABLE cpbl.batter_pitcher_matchup_season_games ADD COLUMN IF NOT EXISTS through_date date;
