"""一軍例行賽賽前看點（#396）：計算、保存與賽後對照。

- :mod:`cpbl.pregame.rules`：純函式與本卡門檻。
- :mod:`cpbl.pregame.reader`：發布端的唯讀查詢（只讀比賽日以前的資料）。
- :mod:`cpbl.pregame.publisher`：選場、組 payload、只新增的寫入。
- :mod:`cpbl.pregame.view`：``GET /api/v1/games/{sno}/pregame`` 的讀取面（已存版本＋賽後實際結果）。
"""
