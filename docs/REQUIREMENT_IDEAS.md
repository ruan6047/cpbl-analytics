# CPBL 需求候選清單

這是進入 vNext 需求階段前的輕量清單，**不是 Project #10 的正式任務卡，也不代表已決定投入或進入需求階段**。原 Project #4 Issue 凍結保留供追溯；需求方確認現在要投入時，才核對現況並建立正式卡。是否開卡仍以 [CPBL 藍圖](ROADMAP.md) 的產品目標為準。

- **賽前對戰資訊**：已由 [#396](https://github.com/ruan6047/cpbl-analytics/issues/396) 承接。
- **外野守備洞察**：有依據地理解守備／跑壘事件如何改變局勢，已列入[確認成果](PRODUCT_UX_BLUEPRINT.md#confirmed-product-20261025)；完整外野指標、個人守備信用、接殺／長打機率與具體畫面仍未投入，不由此假定資料足夠或重開舊範圍。來源：[舊 #64](https://github.com/ruan6047/cpbl-analytics/issues/64)、[舊 #65](https://github.com/ruan6047/cpbl-analytics/issues/65)、[舊 #66](https://github.com/ruan6047/cpbl-analytics/issues/66)。
- **更多打席模擬視角**：球迷是否需要比較不同比賽情境或對手球隊下的打席結果，而目前功能無法滿足？來源：[舊 #67](https://github.com/ruan6047/cpbl-analytics/issues/67)、[舊 #68](https://github.com/ruan6047/cpbl-analytics/issues/68)。
- **球路品質理解**：球迷是否需要跨球種比較投手表現，且現有資料足以避免誤導？來源：[舊 #69](https://github.com/ruan6047/cpbl-analytics/issues/69)。
- **全場情境推演**：球迷是否需要從特定局面理解後續比賽可能走向，與既有打席模擬有何不同價值？來源：[舊 #70](https://github.com/ruan6047/cpbl-analytics/issues/70)。
- **勝率模型的近年資料假說**：只用較近年度資料，是否能改善場中勝率估計的校準？來源：[舊 #95](https://github.com/ruan6047/cpbl-analytics/issues/95)。
- **賽中與正式逐球資料**：賽中暫態資料與賽後正式資料出現差異時，是否需要可追溯地辨識與收斂？來源：[舊 #54](https://github.com/ruan6047/cpbl-analytics/issues/54)。
- **賽後資料時效**：單場完賽且資料到齊就先提供（[方向](ROADMAP.md#confirmed-direction-20261025)），不等其他場；發布接線仍待規劃。來源：[舊 #57](https://github.com/ruan6047/cpbl-analytics/issues/57)、[舊 #73](https://github.com/ruan6047/cpbl-analytics/issues/73)。
- **備份可還原性**：現有備份在主要環境故障時能否實際還原，是否需要再次演練才能確認？樹莓派部分由 [#491](https://github.com/ruan6047/cpbl-analytics/issues/491) 處理中。來源：[舊 #71](https://github.com/ruan6047/cpbl-analytics/issues/71)。
- **持續整合環境一致性**：不同檢查環境的日期與時區行為是否一致，是否存在尚未證實的誤判風險？來源：[舊 #129](https://github.com/ruan6047/cpbl-analytics/issues/129)。
- **歷史守備位置**：球迷是否需要在球隊歷史賽季頁看見可信的球員守備位置，缺資料時如何理解？來源：[舊 #82](https://github.com/ruan6047/cpbl-analytics/issues/82)。
- **研究結論與證據一致**：供決策引用的勝率研究報告，是否仍把「樣本不足以判定」寫成「證據不支持」，或以點估計的差異過度解讀融合模型的失敗理由？若要引用，先依現行判定與不確定性證據修正理由；舊卡列出的份數、分類和數字不可直接沿用。來源：[舊 #105](https://github.com/ruan6047/cpbl-analytics/issues/105)、[已完成 #101](https://github.com/ruan6047/cpbl-analytics/issues/101)。
- **逐球欄位語意**：使用 `game_livelog` 的開發者是否仍會被壘包欄位註解、未記載的時點或特殊規則壘況例外誤導？先核對現行詞彙表與資料，再補仍缺的說明；已記載的出局數語意不重做。來源：[舊 #108](https://github.com/ruan6047/cpbl-analytics/issues/108)。
- **對外勝率數字可對帳**：方法頁與 API 公開的勝率數字，是否都能與權威證據逐項比對，避免修正證據後仍留下舊數字？現有測試只涵蓋列入清單的數字，新增資料包或即時讀取不是預設方案。來源：[舊 #147](https://github.com/ruan6047/cpbl-analytics/issues/147)、[已完成 #100](https://github.com/ruan6047/cpbl-analytics/issues/100)。
- **單場勝率呈現一致**：單場頁曲線與賽況事實所用的勝率來源，是否仍會讓同一場出現難以解釋的差異？先用當前案例確認使用者影響，再決定是否統一來源；舊卡的特定落差數字與遷移方案不可直接沿用。來源：[舊 #97](https://github.com/ruan6047/cpbl-analytics/issues/97)。
- **改期比賽的完賽宣稱**：有中止比分且改排未來日期的保留賽，頁面是否仍可能誤顯「終場」或賽後結論？原三場案例的改期日已過，需先找現行受影響案例；既有修正分支未通過查核，不算已交付。來源：[舊 #161](https://github.com/ruan6047/cpbl-analytics/issues/161)。
- **未結清賽果的維運訊號**：官方已宣告完賽、本站結果卻尚未結清時，維運者是否需要能區分「待處理」、「確實沒有」與「來源不可用」的訊號？既有每日摘要已提供逐場狀態，但尚未確認誰需要彙整訊號、收到後如何處置；舊卡指定的端點與新模組不是需求前提。來源：[舊 #127](https://github.com/ruan6047/cpbl-analytics/issues/127)。
- **eslint 10 升級**：原阻礙是 `eslint-config-next` 15.x 的 peer 只接受 eslint ^9，使 `npm ci` ERESOLVE；Next 16 已由 [#419](https://github.com/ruan6047/cpbl-analytics/issues/419)（PR #424）升級，`eslint-config-next` 16 的 peer 為 eslint >=9，該前提已消失，Dependabot #409 的 CI 也已轉綠。eslint 10 仍屬程式相依 major，依 #418 慣例分流為 major ignore、不在月更卡升級；是否升級（含 lint 設定與規則變更的影響）需另開卡評估。來源：[#418](https://github.com/ruan6047/cpbl-analytics/issues/418)、[Dependabot #409](https://github.com/ruan6047/cpbl-analytics/pull/409)。
- **polars 2 與「polars 是否仍需為直接相依」**：`src/` 已零 import polars，全 repo 只剩 `scripts/restate1_reconcile.py`（標 oneshot、不要跑）與 `pyproject.toml` 直接相依；是移除直接相依，還是保留並評估 polars 2 的 breaking change（Dependabot #411 依 #418 慣例分流為 major ignore）？來源：[#418](https://github.com/ruan6047/cpbl-analytics/issues/418)、[Dependabot #411](https://github.com/ruan6047/cpbl-analytics/pull/411)。
- **提示框與下拉改用瀏覽器原生浮層**：`web/src/components/tooltip.tsx` 目前以 JS 量座標、監聽 resize／scroll 與點外部關閉，球員搜尋、對戰搜尋與「更多」選單也各自掛點外部關閉；Modern Web Guidance 建議改用 Popover API（`popover="hint"`／`auto`）加 CSS anchor positioning，交給瀏覽器處理翻轉與 light-dismiss。是否值得換？提示框累積了 iOS Safari 的實測修正（[#300](https://github.com/ruan6047/cpbl-analytics/issues/300)），`popover="hint"` 與 anchor positioning 尚非 Baseline 廣泛支援，須附 fallback 並回測 iOS，不可為了換新而退化。來源：需求方 2026-11-28 對照 [Modern Web Guidance](https://developer.chrome.com/docs/modern-web-guidance) 的前端檢查（`interest-triggered-tooltips`、`viewport-aware-dropdowns` 指南）。
- **深色模式預設跟隨系統**：目前刻意預設淺色、只在使用者手動切換後才用深色；指南建議三態（跟隨系統〔預設〕／淺／深）。改為跟隨系統會讓系統深色的使用者首次造訪即見深色版，須先全面檢查各頁與圖表的深色呈現。需求方 2026-11-28 裁定不併入「抽屜改原生 dialog＋頂欄色跟隨實際主題」那張卡，另案評估。來源：同上（`dark-mode-toggle` 指南）。
- **前端瀏覽器支援政策**：專案未寫明瀏覽器支援基準，Modern Web Guidance 的 fallback 建議須依此決定（預設只有 Baseline 廣泛支援的功能可免 fallback）。是否在 `CLAUDE.md`／`AGENTS.md` 補一行政策，例如「允許 Baseline Newly available，須 feature detect 並優雅降級」？來源：同上（skill 的 Interpreting Browser Support 段）。
