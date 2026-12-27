# GLOSSARY — 跨檔術語單一出處

> **收錄判準**：只收「同一詞在兩處被不同定義過」或「新執行者會腦補錯」的詞；每詞恰一個 SSoT 出處。不做全字典。
> 其他文件與卡片**引用本檔，不得另寫第二份定義**；發現定義衝突時，以本檔標注的 SSoT（優先序：DB 實證 > 程式碼 > 註解／docstring）為準並回頭修正。

## 賽別與場次

### `kind_code`（games 賽別代碼）

DB 實證（2026-07-26，本機 `cpbl.games` 全史 GROUP BY；場次數／起始年／主隊碼字尾）：

| 代碼 | 語意 | 佐證 |
|---|---|---|
| `A` | 一軍例行賽 | 1990 起、9,808 場 |
| `C` | 一軍總冠軍賽（台灣大賽） | 1990 起、184 場；冠軍隊由 C 場次推導（`migrations/036_championship_members.sql`） |
| `D` | 二軍例行賽 | 2005 起、3,379 場（`migrations/037_fielding_kind_code.sql`） |
| `E` | **一軍季後挑戰賽** | 1998 起僅 40 場、只出現在半季冠軍歧異年份（1998–99、2005–08、2017–18、2022–25）、主隊碼皆 `*011`（一軍實體） |
| `F` | **二軍總冠軍賽** | 2005 起年年出現、103 場、主隊碼以 `*022`（二軍實體）為主 |

- SSoT：`cpbl.games` DB 實證＋`src/cpbl/ingest/run_scrape.py` `KINDS` 註解（A/C/E 與實證一致）。
- `winprob_val.py` 原「E＝二軍季後」誤標與 `{"E": "D"}` proxy **已由 GAME-RECAP-WP-VAL1-FIX1 修正**（proxy 改 A、E 規則實證重推為無和局＋無突破僵局；`TRAIN_PROXY` 常數＋測試釘住）。E scope 結論（unsupported，樣本極小）修正前後皆成立。
- `ingest/cpbl_home_runs.py` `KIND_CODES` 另列官網完整枚舉（含 B、D9、G、H、X），**語意未驗證，勿腦補**；季後賽制規則（挑戰賽 5 戰 3 勝／讓一勝、台灣大賽 7 戰 4 勝）見 [`reference/`](./) 聯盟規章第 60–63 條。
- 隊碼字尾 `011`/`022` 為一／二軍實體（`team_dim`）；判軍別以 `kind_code` 為準（F 場次偶見 `*011` 混雜，屬來源資料雜訊）。

### 保留賽／`delay_kind`

同一 `sno` 的排程歷程推導：官網 `GameResult` `2`＝**保留**（已開賽中止，優先判定）、`1`＝**延賽**；`orig_date` 保留取該場開賽日、延賽取最早原定日（可能多次延期）。同 sno 多筆排程 entry 依 PK 聚合，主記錄取完成場。

- SSoT：`src/cpbl/ingest/cpbl_site.py` `_delay_info`（含 docstring）。

### `PresentStatus`／官方比賽狀態

`PresentStatus` **不是「已開打」**（`cpbl_site.py` `_primary_entry` 的註解用詞較鬆，易被沿用成錯誤前提）。同一 `sno` 每個排定日期各一列，`1`＝該列是**現行**那一筆、`0`＝已被改期取代的舊列。因此一場已宣告延賽、補賽日尚未公布的比賽仍是 `PresentStatus=1`（它還沒被任何新列取代），與「打過沒有」無關——**「延賽場一定已經改到未來日期」是錯的前提**。

官方狀態＝(`PresentStatus`, `GameResult`) → canonical phase，且**只認已觀測為「被選中列」的組合**（選列規則：現行列優先 → 最新 `raw_game_date` → 同日取最後觀測，第三個鍵不可省，保留賽續賽是在**同一日期**上把 `GameResult` 由 `2` 改成 `0`）。DB 實證（2026-08-10 本機 `cpbl.game_schedule_status_revisions`，600 場／797 列）：

| 被選中列 | phase | 場數 | 對 `cpbl.games` 交叉驗證 |
|---|---|---|---|
| `(1,'0')` | `final` | 421 | 全部有比分、無一排在未來 |
| `(1,'')` | `scheduled` | 172 | 全部無比分、日期皆在未來 |
| `(1,'1')` | `postponed` | 3 | 皆 `delay_kind='延賽'`、無比分（A#14／254／255） |
| `(1,'2')` | `reserved` | 4 | 皆 `delay_kind='保留'`、補賽日在未來（D#117／118／164／165） |

`PresentStatus=0` 的舊列**一律 `unknown`**：有 present=0 列的 57 場全部同時有現行列，舊列從來不會被選中，映射它等於宣稱一個無法被任何觀測驗證的狀態（fail closed）。`postponed`（從未開打）與 `reserved`（已開賽後中止、逐球通常已記到中止那一刻）**不可合併**，尤其在逐球可用性上。

- SSoT：`src/cpbl/api/helpers.py` `official_status`（含逐組合證據與可重跑查詢）；`/games/{sno}/status` 與 `/daily/summary` 的 `unresolved_games[].status` 共用這一份，勿在任一側重寫。canonical phase 字彙與 live worker `_STATUS_PHASE` 同一組（`final`／`scheduled`／`postponed`／`reserved`／`live`），勿另立。

### 聯盟收官／`not_needed`／先達 3 勝（#391）

- **聯盟收官** [league closure]：該軍總冠軍已由正式資料推導確定（一軍台灣大賽 `series_status=decided`；二軍 F 先達 3 勝且無和局）。
  SSoT：`src/cpbl/season_close.py`；判不出來＝未收官（繼續爬）。收官後該軍爬蟲停、非爬蟲工作照跑。
- **`not_needed`**：系列已 decided 後仍未完賽的列（規章 §63「剩餘比賽取消」），如 2026/C/7。官方沒有「取消」欄位，⛔ 不刪列、不當待打／待更新。
  判準：`postseason_contract.is_not_needed`（與 `arrange` 的 `display_status=not_needed` 同一語意）。
- **先達 3 勝**：二軍總冠軍賽的收官判準（需求方裁定 #11；無官方條文，2014–2025 歷年資料推論）；常數 `season_close.FARM_WINS_NEEDED`。

### 完成場判定

`home_score + away_score > 0 AND game_date <= CURRENT_DATE`。**缺日期界線會誤判**：保留賽會掛未來補賽日卻已帶比分。

- SSoT：`src/cpbl/completion.py` `completed_games_sql`（各處查詢一律引用此函式，勿手寫條件）。
- 每日 refresh 鏈（#213）：`daily_chain_completed_games_sql`——2026 起只認官方排程 final（`official_final_sql`，與 `official_status` 同選列規則）或完賽證據，**比分不作依據**，故 0:0 完賽（2026/D/234）會入、賽中已得分場與保留賽不入；API／同步閘門的 `completed_games_sql_with_evidence` 另收「0:0 且官方 final」。

## 逐打席（livelog / canonical PA）

### 同號多筆／結束標記（`game_livelog_extra`，#357）

www `getlive` 的 `LiveLogJson` **同一 `MainEventNo` 可以有多列**：每場最後一個事件號下，實際打席／事件之後會再跟一筆「比賽結束」或「主審裁定比賽結束」標記（2026 全 608 場皆此形狀；2018–2025 待 #357 WP1 比對）。兩列只差 `Content`、`Pkno`、`IsSpecialEvent`（＋少數 `Rowstamp`）。

- **主列**＝同號組中原文第一筆**非結束標記**列（全組都是標記時取第一筆），寫 `game_livelog`（鍵不變、一號一列）。
- **其餘同號列**寫 `game_livelog_extra`，鍵多一個 `dup_seq`（原文同號組內位置，0 起算）＋可追溯欄 `pkno`。
- 結束標記判定：`Content` 去空白、去句末「。」後等於「比賽結束」或「主審裁定比賽結束」（SSoT：`cpbl_gamelog._is_end_marker`）。
- ⛔ 不得從 `game_livelog` 沒有標記列推出「原文沒有結束標記」；要全部原文列須合併兩表（`/live` 依 `(main_event_no::bigint, dup_seq)`）。
- 機械檢查：`cpbl-check-livelog`（最後事件非標記、主表＋附加表＝原文帶事件號列數）；每日鏈對當次寫入的場次跑同一檢查，未過亮 69。
- 2026-10-23 前寫入的場次最後一列是標記（後到者勝）；回補見 `cpbl-replay-livelog-extra`。
- **結束標記自佔事件號**（2018–2021 共 85 場，例 2019-A-118）：最大事件號只有一列標記、實際最後事件在前一號，沒被覆蓋、不需回補。DB 只存主列分不出它與「同號未回補」，故檢查 (i) 的豁免（`exempt_standalone_marker`）要原文證據：`--raw-dir`，或寫入端記在 livelog revision 的 `detail.standalone_end_marker`；沒有證據一律算違反。
- 標記列的 `IsChangePlayer` 可能是 1（2018–2020 有 20 組「主審裁定比賽結束」），⛔ 不得拿附加列判換人。
- PA 重建的受控接受：一般場次走型態謂詞 `pa_build.end_marker_restoration`；上述 20 場**只**走逐場黃金值 `end_marker_change_player_restoration`（分派見 `controlled_restoration`，新舊值皆鎖）（`cpbl/resources/pa_end_marker_change_player.v1.json`，需求方裁定封閉清單），差異與黃金值不完全相同即照原路徑 reconcile。

### island

livelog 逐事件切候選 PA 的分組單位：**連續同 `(game, inning, half, hitter)` 的事件島**；換人公告列（`is_change_player`）與空 hitter 列不 seed／不切界，附掛於當前 island。

**打者變化是切界的必要條件，不是充分條件**（GAME-RECAP-PA1-FIX1）：`action_name` 是**打席層級的最終結果被複製到該打席的每一列**，因此打席中途換代打若照打者切界，兩段碎片會各自取到同一個結果 → 一個打席記成兩個 PA、一個出局記兩次（全庫 **296 對**）。

同半局的打者變化**必須**兩段同一 `batting_order`（＝該半局第幾位打者，代打接替不另開棒次槽）才可能不切界；在此前提上，球數未歸零續投或有 `更換代打` 公告列即視為同一打席。

> **球數單獨不足以判定續打席**：全庫有 **7 個真打席邊界**的來源球數不歸零（`2021/D/64` 6 局下棒次 5 於 1-1 結束、棒次 6 首列是 2-1；`2018/A/4` 棒次 11 的 (1,0) 接棒次 12 的 (2,0)）。棒次槽是擋住它們的必要條件。反例邊界另有**零投球故意四壞完成的打席＋緊接著的打席間代打不得合併**（棒次槽已前進）。

- SSoT：`src/cpbl/ingest/pa_build.py` `continues_same_plate_appearance`（切界判準）；`build_islands` 與 `scripts/pa_transition_taxonomy.py` `_island_starts` 各自實作分組迴圈但共用該判準（測試鎖定兩者分組一致，杜絕語意漂移）。

### 打席歸屬（`hitter_acnt` vs `end_hitter_acnt`）

一個打席可跨兩位打者（代打中途接替），故「誰被記錄」與「誰打完」分成兩欄，比照投手側 `start_pitcher_acnt`／`end_pitcher_acnt` 的先例：

- `hitter_acnt`＝**記錄歸屬**打者，依記錄規則 9.15(b)：原打者於第 2 好球後退出、代打者以**三振**完成 → 記「被判第 2 好球者」；代打者以**其他結果**完成（含四壞球）→ 記該代打者。**「三振」採 9.15(a) 的定義**，含 (a)(3)「捕手未能確實接捕第 3 好球、擊球員成為跑壘員」——**不死三振仍是三振**（全庫 1,118 筆、每年皆有，目前尚無跨打者實例，但 canonical builder 不能對未來事件歸錯）。
- `end_hitter_acnt`＝**實際完成該打席**者。無代打接替時兩者相同。

全庫 296 個跨打者的打席中，僅 **22** 筆歸原打者（三振 21＋三振/遭捕手傳一壘刺殺 1）、**274** 筆歸完成者——**不可預設「打席歸最初打者」**。逐筆明細見 `docs/research/game_recap_pa1_fix1_metrics.json` 的 `hitter_attribution.rows`（由正式程式路徑產生，非另寫的簡化判定）。

- SSoT：`src/cpbl/ingest/pa_build.py` `charged_hitter` 與 `STRIKEOUT_ACTIONS`；規則原文見 `docs/reference/棒球規則.txt` 9.15(a)（三振的定義）、9.15(b)（歸屬）及其【註】。

### 半局出局不變式

任一半局的「打者出局 PA」（`outcome_family in ('out','sacrifice')`、`state='ready'`）不得超過 **3** 筆。違反即 **fail closed 到整場**：該場不 publish，保留舊 published build 供稽核。**不得加白名單**——違反代表來源損壞或分類有誤（已知唯一實例 `2019/A/173` 是來源列 `inning_seq` 誤標）。此界刻意寬鬆（雙殺打只算 1 筆 out-PA 卻製造 2 個出局；`fielders_choice`／`uncaught_third_strike` 打者上壘故不計），只在物理上不可能時觸發。

- SSoT：`src/cpbl/ingest/pa_build.py` `half_inning_out_violations`。

### PA 的 outs（`pre_state.outs`／`post_state.outs`）

半局累計出局數，**由 livelog `content` 的「N人出局」敘述推導**（該敘述＝該事件**後**的累計值），`pre_state` 取起始事件前、`post_state` 取終結事件後。**不讀 `game_livelog.out_cnt`**：該欄會落後。推導值自身可對帳（71,023 個半局收在恰好 3 出局）。

> **兩個母體不可互相引用**（此處曾混用而被查核退回）：修正**前**的診斷基線＝有真實投球的 island 中不一致者；修正**後**寫進 canonical PA 的＝實際變動筆數。**兩組數字都隨每日爬蟲增長而漂移**（診斷時 2,157/330,386 與 2,182；2026-07-29 重建母體 4,279 場時 2,160/330,592 與 2,185），引用時必須連同母體規模一起引用——現值與逐筆清單一律以 `docs/research/game_recap_pa1_fix1_metrics.json`（含 `generated_at` 與 `scope`）為準。

> 注意：`out_cnt` 與推導值的**合法**不一致只有一種來源——打席中途發生的出局（盜壘刺、牽制出局），此時該打席起訖之間出局數本就會變。不可與上述欄位落後混淆。

- SSoT：`src/cpbl/ingest/pa_build.py` `derive_half_inning_outs`。

### 幽靈島

換人公告、牽制、教練暫停等列掛「即將上場打者」的 acnt＋傳播的結果字串**自成一島**，既沒有投球列、也沒有打擊結果敘述（或敘述只出現在換人列）——不是真打席，splits／PA 計算必須排除。

> **沒有投球不等於幽靈島**：零投球的真打席（多為手勢故意四壞）官方照計，它有自己的結果敘述（「故意四壞球上壘」等），必須計入（#521；修正前 splits 會漏掉這些席次，連帶使同場後續打者的棒次前移）。
> 判準是列舉已知敘述，遇到沒見過的句子會當成幽靈島；因此 `build_splits` 寫表前逐（場, 打者）與官方單場打席核對，多一席或少一席都停止該賽別並列出場次與打者。

- SSoT：`src/cpbl/ingest/splits_calc.py` 的 `_RESULT`、「幽靈島」註解處與 `_check_official_seats`；審計輸出見 `src/cpbl/ingest/run_verify_splits.py`。

### canonical PA／`pa_id`

物化打席表 `cpbl.game_plate_appearances`（published build、`state='ready'` 才可消費，fail closed）。`pa_id` 為 deterministic UUIDv5，seed＝`year|kind|game|start_event_no|event_order_version`——同一打席跨重跑穩定。

- SSoT：`src/cpbl/ingest/pa_build.py` module docstring；分類 role／outcome_family 讀版本化 taxonomy JSON `src/cpbl/resources/pa_transition_taxonomy.v1.json`。

## 統計語意

### wf（walk-forward）

時間外驗證法：驗證季 Y 的模型訓練窗恆 ≤ Y−1；季後 scope（C／E）的訓練窗可含當年例行季——季後開打前例行季已全數完賽，仍屬時間外。in-sample 對照只用於量化樂觀偏差，不作支持證據。

- SSoT：`src/cpbl/models/winprob_val.py` docstring 與 `run_validation`。

### GO／FO（滾飛比語意）

「滾地型／飛球型非安打擊球」＝出局＋失誤上壘＋犧打：**犧短／內野失誤計 GO、犧飛／外野失誤計 FO**；趁傳／雙殺／野選／界飛照滾飛歸類（與官方值對帳係數≈0 證實）；「違規」與型態不明**不歸滾飛**。

- SSoT：`src/cpbl/ingest/splits_calc.py`（`_GO`/`_FO` 對照表與其上方註解）。

### 連續無自責分局數（**≠ 連續無失分**）

「連續無**自責**分局數」是本專案的口徑：失誤造成的非自責失分**不中斷**（與 ERA 語意一致）。媒體常用的「連續無失分」要求該場 `runs=0`，是**更嚴格**的另一個指標，數值通常較小（實例：呂彥青 2026-07-26 時點 28.1 局 vs 9.0 局）。**兩者混用即為錯誤陳述**，欄位名與文案一律帶「自責」。

自責分一律讀官方 `pitching_gamelog.earned_runs`，**本專案不重建自責分**（規則 9.16 要求反事實重播、內含「有疑慮時對投手有利」的裁量條款、繼承跑者按人數歸屬）。所有不確定一律往「中斷」解讀，故輸出為**下界**。

計算只用兩種官方事實，**完全不讀 `game_livelog`**：(1) 整場 `earned_runs=0` 的出賽計入全部官方局數；(2) 中斷場的尾段以官方逐局比分（`game_scoreboard`，取對手打擊側）界定「零得分後綴」，取鴿籠下界 `官方出局數 − 3 × 前綴局數`。零得分的局不管誰投都是零失分，故該下界與投手更替、規則 5.10(d) 再入賽、牽制出局皆無關。採計前須驗逐局總和 ＝ `games` 官方終場對手得分（官方對官方），不等即尾段 0。**不要嘗試用逐打席資料推導出局數歸屬**：`pitch_cnt` 與 `main_event_no` 主序號都不是列的唯一鍵，且不消耗投球的出局事件只以「列」存在、列的缺席偵測不到。

賽別範圍：**只計例行賽局數**（一軍 A／二軍 D，不用 `KIND_GROUPS` 併入季後賽）。跨季時中間的季後賽出賽 ER=0 **跳過**（不計局數也不中斷）、ER>0 **中斷**——此規則使該值同時是「只算例行賽」與「一軍所有比賽都算」兩種讀法的下界。被跳過的場次必須對外揭露，不得沉默跳過。

- SSoT：`src/cpbl/models/scoreless_streak.py` 模組 docstring；窮舉對帳 `scripts/reconcile_scoreless_streak.py`。

## 當季累計快照

### `*_current` 口徑（team／batting／pitching／fielding_current）

官網「當季累計」四表**口徑不一致，勿一概當全年資料**。DB 實證（2026-07-27，本機 2026 kind A；球員表以 gamelog 分別聚合全季與 `game_season_code='2'` 對帳計數欄）：

| 表 | 口徑 | 佐證 |
|---|---|---|
| `team_current` | **當前半季**（官網 `/standings/season` 頁預設範圍） | 2026 全季聚合對帳**全數 FAIL**（max\|Δ\| 0.083）；改以 `game_season_code='2'` 聚合後 5/6 隊三圍逐位吻合（樂天殘差 0.0024 研判快照時點差）——[`TEAM-STYLE1_RESULTS.md`](../research/TEAM-STYLE1_RESULTS.md) §4 |
| `batting_current` | **全年** | 167 人中 166 人 G/PA/AB/H 四欄與全季聚合完全相等（唯一殘差為 1 安打差）；「吻合半季」的 7 人全是下半季才出賽者（兩口徑退化重合，非反證） |
| `pitching_current` | **全年** | 146 人中 145 人 G/SO/PA/BB/H 五欄與全季聚合完全相等（唯一殘差為 1 被安打差）；「吻合半季」的 10 人全是下半季才出賽者 |
| `fielding_current` | **非當前半季**（已證）；全年為合理推定，**未逐值對帳** | 出賽數上界：max g=73、107 人 g>20，遠超下半季單隊完成場上界 14；同 `/team/teamscoreaction` 端點同 Year 參數（僅 Position 異於 pitching），但無逐場守備 gamelog 可逐值對帳 |

- **`team_current` 勿當全年資料用**；全年團隊數據一律由 gamelog 聚合（單一路徑對帳先例：`/api/v1/season/team-split`，UX-TEAM-SPLIT-SCOPE1）。
- 口徑分家的機制：`fetch_team` 爬 `/standings/season`（GET、頁面預設＝當前半季）；球員三表走 `/team/teamscore(action)`（全季）——同在 `src/cpbl/ingest/cpbl_stats.py`。
- SSoT：本條目；證據出處 [`../research/TEAM-STYLE1_RESULTS.md`](../research/TEAM-STYLE1_RESULTS.md) §4（team）＋ DOC-TEAM-CURRENT-SCOPE1 查證紀錄（batting／pitching／fielding，2026-07-27 本機 DB）。
