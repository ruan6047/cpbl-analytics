-- #478：投打對戰自算用的三張表（只新增、冪等；正式站只單獨執行本檔）。
--
-- 生涯列（batter_pitcher_matchups.year=9999）＝基底（到 2026 季末）＋2027 起各年年度列合計，讀取端不變。
-- 三張表都只由 python -m cpbl.ingest.matchup_correction 寫入，每日更新只讀前兩張。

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
