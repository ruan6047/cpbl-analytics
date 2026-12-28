-- #90：補 12 場早年一軍例行賽和局的完賽證據，並更正兩場比分。
--
-- 證據為官網單場頁（2026-12-26 取得；頁面與 sha256 存 docs/research/DATA-TIE-REMEDY2/）。
-- 2012/A/86 官網為 12 局 2:2，本庫 0:0 是漏收比分。
-- 1991/A/63（06-01 味全罷賽）官網仍列 2:2；聯盟裁定兄弟 9:0 勝，來源：
--   https://twbsball.dils.tku.edu.tw/wiki/index.php?oldid=1433900（中華職棒聯盟61事件）
-- 只補已有賽程且身分相符的場次，空庫不寫入。重抓 1991 或 2012 賽程會蓋回舊比分，抓完要重套本檔。
INSERT INTO cpbl.game_completion_evidence
    (year, kind_code, game_sno, evidence_kind, source_url, payload_sha256, innings_played, note)
SELECT v.year, 'A', v.game_sno, 'official_box_final',
       'https://www.cpbl.com.tw/box?year=' || v.year || '&KindCode=A&gameSno=' || v.game_sno,
       v.sha256, v.innings, v.note
FROM (VALUES
    (1993, 215, DATE '1993-08-29', 'ABB011', 'AEE011', 12, 'a28bf5388569e543421c8da1a38087f78cfe716e3a2a801ebc6534ed5887f254', '官方 box：完賽 0:0，12 局'),
    (1994, 61, DATE '1994-04-30', 'ADD011', 'ABB011', 12, '65a5b190a9254caed04bfc8bef532f9acd4b283fa35b799ed075dc86f7c9e7f0', '官方 box：完賽 0:0，12 局'),
    (1995, 267, DATE '1995-09-23', 'AEE011', 'ABB011', 12, '588b9815d7960abe70ad0c69db972a357e1ab4f374feb0bce8ab9684e23b7ded', '官方 box：完賽 0:0，12 局'),
    (1997, 167, DATE '1997-06-15', 'AAA011', 'AFF011', 5, 'ebe5233e0192f6fda14a8a3f057e9510e80dd6fc5de247ec4a4257749aa75fbe', '官方 box：完賽 0:0，5 局'),
    (2001, 17, DATE '2001-03-24', 'ACC011', 'ADD011', 11, '553d7381d063a0c6cb7f8b0b9c5f81835019c25956ff3f9f0e15a381a7c7dcd2', '官方 box：完賽 0:0，11 局'),
    (2001, 63, DATE '2001-05-20', 'ACC011', 'AEG011', 12, 'f01ea0a5b3be3726441f599fa5ef4f325544f3ae13fa3d98ab23cf17f8601d76', '官方 box：完賽 0:0，12 局'),
    (2003, 144, DATE '2003-06-12', 'ADD011', 'AJJ011', 10, 'f7820b5c2b75e6a0bcbe77efa6d29afb1b2c15569614b09b0ffb024a129e8dd6', '官方 box：完賽 0:0，10 局'),
    (2006, 201, DATE '2006-10-08', 'ADD011', 'AHH011', 11, 'cb40219abc34e81d86c77f7636a0c03f2f48c33c97dd7f914be9e357648b7a34', '官方 box：完賽 0:0，11 局'),
    (2010, 220, DATE '2010-09-10', 'AJK011', 'ADD011', 12, '174038d2a767b0db5d0a5fd00bdb242101259da01c73588c413d23cd6edd1a8d', '官方 box：完賽 0:0，12 局'),
    (2012, 86, DATE '2012-07-18', 'AJK011', 'AEG011', 12, '6df7b30c1ca6b75e8f151a0bc80db68c82da2f84eba2ac8c00bfdb69f3aa4a60', '官方 box：完賽 2:2，12 局'),
    (2015, 26, DATE '2015-04-09', 'AEM011', 'ADD011', 12, '00ca040e8adaf3ff6d456aa69609fbfa49fd9ff5c4acd322eea30b2c303caf19', '官方 box：完賽 0:0，12 局'),
    (2016, 161, DATE '2016-10-04', 'AJK011', 'AEM011', 12, '7e5f0b551e7aa709458cef3aab748170b35bb6e3186595d0ad133e14ffc0a776', '官方 box：完賽 0:0，12 局')
) AS v (year, game_sno, game_date, away_code, home_code, innings, sha256, note)
JOIN cpbl.games g ON g.year = v.year AND g.kind_code = 'A' AND g.game_sno = v.game_sno
    AND g.game_date = v.game_date AND g.away_team_code = v.away_code AND g.home_team_code = v.home_code
ON CONFLICT (year, kind_code, game_sno, evidence_kind) DO NOTHING;

UPDATE cpbl.games SET away_score = 2, home_score = 2, present_status = 1
WHERE year = 2012 AND kind_code = 'A' AND game_sno = 86 AND game_date = DATE '2012-07-18'
    AND away_team_code = 'AJK011' AND home_team_code = 'AEG011' AND away_score = 0 AND home_score = 0;

UPDATE cpbl.games SET away_score = 9, home_score = 0
WHERE year = 1991 AND kind_code = 'A' AND game_sno = 63 AND game_date = DATE '1991-06-01'
    AND away_team_code = 'ACC011' AND home_team_code = 'AAA011' AND away_score = 2 AND home_score = 2;
