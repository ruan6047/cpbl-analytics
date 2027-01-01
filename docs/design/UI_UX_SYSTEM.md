# Ruan's CPBL Lab — UI/UX 設計系統（canonical）

> **狀態**：v1 **已通過查核 ✅**（跨家族查核 Gemini 3.6 ＋ 人工，2026-07-24；事實正確性 100%、邊界/紅線守住、0 🔴、2 🟢 提示）。需求方 ruan6047 於 2026-07-24 sign-off。2026-08-01 依 `UX-BRAND-HOME1` 統一產品品牌名稱，內容規格不變。**待 merge → 執行下游卡** `UX-NAV-INTEGRATE1`／`UX-TOKEN-HYGIENE1`。
> **定位**：全站**視覺／元件層的單一事實來源 [single source of truth]**。以球員個人頁旗艦（`web/src/app/players/[id]/` + `web/src/components/*`）為 100% 基準，把已落地的設計語言**逆向抽出、明確化**。
> **本檔性質**：**描述現況＋明確化**，不推翻球員頁已定案語言。本卡不改 `globals.css`／元件碼；標「建議」者為未來遷移目標，非本卡執行。
> **#220 視覺識別改版（2026-10-02）**：全站已套用 #218 核可的郵戳／手札識別（核可稿：`design/brand-218/proposal/`）。本檔 §1 原則 2／3／7、§2 token、§3 卡片與徽章、§4 頁籤 active 態與同列導覽＋面板（修正輪）、§5.1 表格隔行、§9 隊伍圖示、§10.4、§11.1 已依實作同步；其餘章節（資訊架構、表格減法契約、響應式、可及性、模組邊界）不變。衝突時以核可稿與 `web/src/app/globals.css` 為準。
> **配套文件**：逐頁差距見 [`UI_UX_CONFORMANCE.md`](UI_UX_CONFORMANCE.md)；token hygiene 修復見 [`../tasks/UX-TOKEN-HYGIENE1.md`](../archive/tasks/UX-TOKEN-HYGIENE1.md)。

---

## 0. 定位與邊界（vs 產品藍圖）

本規格與 [`../PRODUCT_UX_BLUEPRINT.md`](../PRODUCT_UX_BLUEPRINT.md) v0.2 **職責互補、不重疊**。衝突時**產品層優先**，本規格只描述「如何視覺化地達成 blueprint 的要求」。

| 擁有者 | 擁有的決策 |
|---|---|
| **PRODUCT_UX_BLUEPRINT（產品/IA）** | 頁面回答什麼問題、資訊預算數字（§3.1：5–8 欄／Top 3／導覽 5+1）、指標語意與 ML 採用矩陣（§6）、freshness/availability 文案分類（§8.1/§8.2）、行動版鐵則（§8.3）、編輯資料邊界（§8.5） |
| **本規格（視覺/元件）** | 設計 token、元件長相與狀態、tab/table/badge 語彙、深色約定、斷點與 mobileHide **機制**、圖表視覺規範 |

> **雙重事實防呆**：blueprint 的數字**一律以「引用節次」表示，不在本規格複述**（避免 drift）。例如「精簡欄的欄數上限」屬 blueprint §3.1，本規格只定「精簡/完整切換的機制與長相」。

---

## 1. 設計原則（延續 `globals.css` UX-2 八原則）

`globals.css` 頂部已存在 8 條全站原則（驗收時逐條對照）；本規格予以明確化，不新增、不推翻：

1. **快速理解優先**：預設只給結論層，細節漸進揭露；數字不裸列（配 PR 條／色階／趨勢／均值對照）；每區塊回答一個問題（5 秒測試）。
2. **四層底色（#218）**：`paper`（暖灰手札紙）→ `surface`（卡面）→ `surface-2`（卡內強調／滑過）→ `band`（表頭帶、頁籤帶、分段底）。分區用色塊與留白，少畫線；`line` 只留給必要分界。禁自定色票。
3. **顏色必有語意，禁裝飾用色**：`accent`＝石油藍，只給互動／選取／焦點／郵戳／得分標記；`up/down`＝數據好壞（`down` 也是延賽・保留狀態章的紅字）；隊色只在隊伍印記，不鋪大面積。原 `amber`／`cpbl` 已退役（延賽・保留→`down` 狀態章、二軍・獎項→身分標籤）。同一語意全站同色。
4. **誠實 UX**：預測附基準對照；資料缺口要標：畫面留短標記或驚嘆號，原因放提示（§3.6）；不做假精確（該 `—` 就 `—`，不補 0）。
5. **一致元件語彙**：同概念全站同長相；新頁面先找既有元件，**禁平行發明**。
6. **行動端一等公民**：375px 無橫向溢出＝鐵則（blueprint §8.3）；寬表 sticky 首欄或卡片化；觸控 ≥44px（例外：一排多個 `InfoDot` 用 `dense`，點擊範圍 24px）。
7. **動效只表達狀態**：更新中＝狀態點脈動、轉為終場＝郵戳落章一次、滑過＝換色塊 150ms；不做進場編排；`prefers-reduced-motion` 時全部關閉。
8. **感知效能**：skeleton/empty/error 三態統一；圖表 lazy；切換不塌陷（CLS）。

---

## 2. 設計 Token

> 唯一事實來源＝`web/src/app/globals.css` 的 `@theme`。tsx **禁硬編 hex**，一律走 `bg-/text-/border-/fill-/stroke-` 工具類或 `var(--…)`。授權例外白名單見 §2.8。

### 2.1 色彩

**結構四層底 + 分界**（#218 郵戳；值見 `globals.css`）

| Token | 淺色 | 深色 | 用途 |
|---|---|---|---|
| `--color-paper` | `#ece8e0` | `#12181d` | 頁底（暖灰手札紙） |
| `--color-surface` | `#f7f5f0` | `#1a2229` | 卡面 |
| `--color-surface-2` | `#efebe3` | `#212a32` | 卡內強調 / 滑過 / 空態底 |
| `--color-band` | `#e4dfd5` | `#0f1418` | 表頭帶 / 頁籤帶 / 分段控制底 |
| `--color-line` | `rgba(30,40,48,.14)` | `rgba(233,228,218,.12)` | 必要分界 |
| `--color-line-strong` | `rgba(30,40,48,.32)` | `rgba(233,228,218,.28)` | 控制項外框 / 圖表軸線 |
| `--color-perf` | `rgba(30,40,48,.38)` | `rgba(233,228,218,.34)` | 票券撕線 |

**文字三級**

| Token | 淺色 | 深色 | 用途 |
|---|---|---|---|
| `--color-ink` | `#1e2830` | `#e9e4da` | 主要文字 / 圖表主資料 |
| `--color-muted` | `#4f5961` | `#aeb6bc` | 次要文字 / 軸刻度 |
| `--color-faint` | `#5d6770` | `#98a1a8` | 三級文字 / 敗方比分（淺色對 paper 4.72:1，可承載文字） |

**語意色**

| Token | 淺色 | 深色 | 語意（唯一用途） | 禁用 |
|---|---|---|---|---|
| `--color-accent` | `#1e6c8c` | `#6fc3c9` | 石油藍：互動 / 焦點 / 選取 / 得分標記 | 不當「數據差」、不鋪大面積 |
| `--color-accent-ink` | `#ffffff` | `#12181d` | accent 實底上的字 | — |
| `--color-stamp` | `#1e6c8c` | `#6fc3c9` | 郵戳墨 | 只用於郵戳 |
| `--color-stub` | `#e1e7e6` | `#283c43` | 賽程「今天」那一格 | — |
| `--color-up` | `#1d5fb0` | `#62a8ee` | **數據佳（藍）** | 不當品牌色 |
| `--color-down` | `#c21f32` | `#ff7480` | **數據差（紅）**／延賽・保留狀態章 | — |
| `--color-ball` / `strike` / `out` | `#2f7d4f` / `#a16207` / `#c21f32` | `#5cc98a` / `#f0b429` / `#ff7480` | 球數燈（記分板慣例：壞＝綠、好＝黃、出局＝紅） | 只用於局況元件 |

> ⚠️ **語意反直覺，文件顯式標注**：本專案 `up=藍 / down=紅`，與金融慣例「漲綠跌紅」相反——這是棒球資料語境的刻意選擇（藍=好），後續卡**禁**改回綠/紅。
> **`accent` 與 `down` 已拆色（#220）**：原 Navy 系統兩者共用紅；郵戳系統 accent＝石油藍。守衛 `color-contrast.test.ts` 改為斷言兩者**不同色**，避免互動被讀成負向訊號。#220 逐處對應：原「紅＝高／差」用 `text-accent` 者已改 `text-down`（守備失誤、球場 PF 發散、排行 `warn` tone）。

**圖表分類序列 / 好球帶 / 身分**（詳見 §6）：色相沿用 Navy 時期（`--chart-1..8`、`--zone-*`、`--status-*`）。

**WCAG 對比稽核**：一般文字語意色（`accent`/`down`/`up`）須在 `paper`/`surface`/`surface-2` 三層文字底色、深淺兩模式皆 ≥4.60:1（`color-contrast.test.ts` 逐組計算）。淺色最差組為 `accent` on `paper` 4.80:1；深色最差組為 `down` on `surface-2` 5.59:1。`band` 只承載 `muted` 表頭字（淺色 5.39:1）與 `ink` 選中字，不放語意色文字。

### 2.2 深色模式約定（canonical，呼應記憶 `dark-mode-conventions`）

1. **預設淺色，不跟系統**：`:root { color-scheme: light }`；深色由 layout 無閃爍 inline script 於首繪前寫 `<html data-theme>`，`ThemeToggle` 掛載後同步。使用者手動切換才進深色。
2. **翻色機制**：`[data-theme="dark"]` 覆寫**同名 token** → 所有 `var()`/工具類自動換色，**元件無需寫深色分支**。新增顏色一律走 token 才能自動翻。
3. **active 標籤＝`bg-ink text-paper`**（pill/group 型）或 `border-ink`（underline 型）。**嚴禁 `text-white`**：淺色下 `paper≈白`，深色下 `ink=淺、paper=深`，用 `text-white` 會在深色出現「白底白字」。→ badges/toggles 一律 `text-paper`，非 `text-white`。
4. **圖表色一律走 `useChartTheme()`**（recharts）或 `fill-/stroke-` 工具類（raw SVG）——見 §6。
5. **刻意不翻轉的三類例外**（有既存技術理由，規格明列以免後續卡誤「修正」）：
   - `prColor` 發散色階（藍↔白↔紅，Baseball Savant 式）：端點語意跨主題恆等（藍=低、紅=高），翻轉會反轉語意。
   - `PR_CELL_TEXT`（色格上文字）：格底恆為淺色系，故固定深墨 `#0a2540` + 白 halo，不隨主題翻。
   - `chart-theme.ts` 固定語意常數盤（`BATTED_OUTCOME`/`ZONE_OUTCOME`/`PITCH_CALL`/`PA_KIND`/`GRADE_COLORS`/`MEDAL_COLORS`/`STATUS_COLORS`/`PIE_COLORS`）：飽和語意色深淺皆可讀。

### 2.3 字級（type）

**字體（#218）**：`next/font/google` 自托管 Archivo（寬體數字與字標，`wdth` 軸壓縮；`font-mono`/`font-display`/`--font-wide` 都指向它）、Noto Sans TC（內文 `font-sans`）、霞鶩文楷 TC（`--font-hand`，手札註記每區最多一句）。兩套中文字型不 preload，依 unicode-range 切片按需下載。數字一律 tabular（`html { font-variant-numeric: tabular-nums }`）。

**現況（描述）**：無 `@theme` 字級尺標，靠 Tailwind 預設 + 大量 arbitrary `text-[Npx]`（全站計 ~222 處：`text-[11px]`×127、`text-[10px]`×78、`text-[9px]`×11、`text-[13px]`×5、`text-[8px]`×1）。等寬數字一律 `font-mono tabular-nums`。

**建議收斂角色 scale（未來遷移目標，本卡不改碼）**：把現用離散值收斂成語意角色，供後續卡消滅 arbitrary values。

| 角色 | 建議值 | 現況對應 | 用途 |
|---|---|---|---|
| `display` | `text-2xl`+ / hero 專用 | hero 名字 | 球員/球隊名 |
| `h2 / section` | `text-lg`–`text-xl` | 區塊主標 | 卡片標題 |
| `stat-value` | `text-base`–`text-lg` `font-mono tabular-nums` | `StatTile`/`StatGrid` 數值 | 主數據 |
| `body` | `text-sm` | 內文 | 一般說明 |
| `caption` | `text-xs`（0.75rem） | `text-[11px]`/`text-[13px]` | 表格/次要標注 |
| `micro` | `text-[10px]`（0.625rem） | `text-[10px]` | 名次/pill/徽章 |

> **收斂原則**：`text-[11px]`／`text-[13px]` 建議合併入 `caption`（`text-xs`）；`text-[9px]`/`text-[8px]` **低於可讀下限，建議上調至 `micro`(10px) 或改用 icon**（可及性）。
> **強制界線**：新碼一律用角色（Tailwind 內建級距或未來 token）；既有 arbitrary values 由 `UX-DESIGN-CONFORM1` **漸進**收斂，非立即全違規。

### 2.4 間距（spacing）

**現況**：沿用 Tailwind 4pt 基準（`gap-1.5`/`gap-2`/`gap-3`/`p-4`/`px-3 py-2`…），無自定 `--spacing-*`。卡內距預設 `Card` 的 `p-4`（可覆寫）。

**建議角色（未來遷移目標）**：延續 8pt 概念（4px 為半步微調），命名密度角色——`tight`(gap-1.5)／`default`(gap-2~3)／`section`(mb-5~6)。本卡不新增 css 變數。

### 2.5 圓角（radius）

**現況（描述，直接可強制）**：

| 角色 | 值 | 出處 | 用途 |
|---|---|---|---|
| card / control | `4px`（`@theme` 把 `--radius-md/lg/xl/2xl` 全部收斂為 4px） | `.card`、select、button | 卡片、區塊容器、表殼、控制項 |
| tag | `3px`（`--radius-sm`） | `.pm-tag`/`.pm-st` | 身分標籤、狀態章 |
| 直角 | 0 | 票券、郵戳圓章本體、隊伍印記 | #218：票券直角，其餘小圓角 |
| 字母章 | `3px` | `LetterMark` | 歷史／已解散隊 |

### 2.6 陰影 / border / elevation

- **分層靠四層底色與留白**（#218）：`.card` 不畫框、不加陰影；卡內再分區用 `surface-2`/`band` 色塊。
- 只有浮層（下拉選單、搜尋結果、tooltip）用一層有位移與模糊的陰影（`0 6px 18px -6px rgb(0 0 0/.25)`）。
- 可點卡片 hover：`.card-hover-team` 換一階色塊（`surface-2`，150ms），不做隊色光暈。

### 2.7 動效（motion）

| Token | 值 | 用途 |
|---|---|---|
| `--dur-fast` | `.15s` | 淡出/hover |
| `--dur-base` | `.3s` | 一般轉場/淡入 |
| `--dur-slow` | `.8s` | （保留 token；#220 起勝率條直接到位不伸展） |
| `--ease-standard` | `cubic-bezier(.4,0,.2,1)` | 離場 |
| `--ease-out` | `cubic-bezier(.16,1,.3,1)` | 狀態變化、滑過、落章 |

- 入場 ease-out、離場 ease-in（frontend-design 原則）。
- **一律受 `@media (prefers-reduced-motion: reduce)` 約束**（globals.css 已全域近乎關閉動畫）。
- 既有動畫：`pm-pulse`（更新中狀態點）、`pm-stamp`（郵戳落章，`.pm-reveal`）、`animate-fade-in`（行動選單）/`animate-fade-out`；`animate-bar-grow` 已改為靜態寬度。

### 2.8 Hex owner 白名單（token 紀律）

實測全 `web/src` 硬編 hex **僅集中於 4 檔**（紀律良好，可強制）：

| 授權檔 | 內容 | 為何允許 hex |
|---|---|---|
| `lib/teams.ts` | 隊色身分（~40） | 身分色唯一來源，非 token（隊色隨歷史隊變動） |
| `lib/chart-theme.ts` | 圖表常數盤（~23） | 飽和語意色深淺皆可讀，刻意不隨主題翻（§2.2 例外 3） |
| `components/ui.tsx` | `prColor` 端點 + `PR_CELL_TEXT`（3） | 發散色階/色格文字，刻意不翻（§2.2 例外 1/2） |
| `app/layout.tsx` | 無閃爍 theme script（2） | 首繪前 inline，讀不到 CSS var |

> **強制規格**：以上 4 檔外，tsx/元件**禁**出現 `#RRGGBB`。新增顏色一律走 `@theme` token。（先前記載的兩處違規已清除：`app/standings/page.tsx` 的 `amber-100/500/700` 與 `components/matchup-card.tsx` 的 `amber-600` 由 `b023385`〔HYGIENE1 H5〕改為語意 token，`matchup-card.tsx` 另因無 runtime consumer 由 `UX-ORPHAN-SWEEP1` 移除；2026-07-29 實測全站 `amber-[0-9]` 零命中。）

---

## 3. 元件模式與狀態

> 全站元件唯一來源 `components/ui.tsx`（+ 領域元件）。新頁面**先找既有元件，禁平行發明**（原則 5）。

### 3.1 卡片家族

| 元件 | 契約 | 狀態/變體 |
|---|---|---|
| `Card` | `.card` 唯一事實來源（#218：surface 卡面色塊 + 4px 圓角，不畫框、不加陰影）。`padding` 預設 `p-4` 可覆寫；`teamColor`/`hoverable` 啟用隊色 hover 光暈。**全站禁再手寫 `rounded-xl border border-line`** | default / hover（隊色）。例外：`DataTable`/`Leaderboard` 內建表殼、`<details>` 折疊、`game-board` ESPN 內部面板 |
| `StatTile` | 橫向一列（label 左、value+名次右），省縱向空間。名次 tone：前段班 `up`、後段班 `down`、其餘 `faint` | accent / rank |
| `StatGrid` | dl 網格（label 上 value 下、等寬數字），`cols` 2–5 | accent/muted tone |
| `SectionTitle`（`components/postmark.tsx`） | **全站唯一一套區塊標題**（#218）：字＋可選日期＋一條註記／資料時間＋說明圖標（`dot`，放 `InfoDot`，§3.6）；不加眉標、不加編號。h1 26px、h2 20px、次標 16px | `size` md/sm；`as` h1/h2/h3/div |
| `Eyebrow` | 舊名保留以免全站改名；#218 起視覺＝16px 粗體墨色次標（不再是大寫小字眉標）。新碼用 `SectionTitle` | — |

### 3.2 徽章與標籤

| 元件 | 用途 | 備註 |
|---|---|---|
| `TeamLogo`/`NameTag`/`TeamBadge` → `TeamIcon` | 現役六隊＝#218 核可紙面單色印記（`public/team-icons/refined-{隊碼}.svg`，墨色 `.mk-{隊碼}`）；歷史／已解散隊沒有核可印記，沿用字母章（`LetterMark`）。解析走 `lib/teams.ts` 的 `markCodeOf`（兄弟象、中信鯨等歷史隊名不得落到現役印記） | `decorative` 旁已有隊名時設 `aria-hidden` |
| `LetterBadge`/`EraBadge` | 沿革各時期、歷史隊字母章（3px 圓角） | — |
| `Pill` / `.pm-tag` | **身分標籤**（選手身分、分類、總冠軍 ×N、二軍）：細字淡底；tone `up` 只加深字色 | 不與狀態章混用 |
| `StatusBadge` / `.pm-st` | **全站唯一比賽狀態章**，必含文字：`done`／`scheduled`＝中性章；`live`＝石油藍實底＋脈動點；`warn`＝延賽・保留・中斷紅字章（`down`）。`variant` bare（月曆窄格）只上字色 | 禁 emoji（☔⚠ 改文字章） |
| `Notice` | **整區不能看或來源中斷**時用（一般限制改用 `InfoDot`，§3.6）：淡色塊＋可選文字章 `label`（`tone="hold"`＝延賽・保留紅字章）＋原句 | 不用 emoji 圖示 |
| `.pm-st--sample` | 樣本／推算／未定案的外框淡字章；只作短標記，不自帶說明鈕（說明放同區的 `InfoDot`） | — |
| `DependencyMark`（`.pm-dep`） | 虛線小方塊＝這個呈現需要後續資料支援（例：首頁賽中格的球數） | — |

**郵戳元件（`components/postmark.tsx`，#218）**：`Postmark`（日期＋球場，大 76／中 64／小 52px；只蓋在首頁票根與賽況頁頂，選手頁不蓋；戳面 `aria-hidden`，同元件輸出 sr-only 整句：預設「日期，球場」，`announce="venue"` 只說球場——首頁票券日期已在區塊標題）、`Serial`（場次・開打時間・補賽；缺值不出現）、`Scoreline`（全站唯一比分元件：勝方只加粗不放大，`stack`＝窄欄兩層式）、`GameSituation`（壘包＋B/S/O 燈；無球數來源時只畫 O 列）。

### 3.3 感知效能三態（原則 8，全站統一）

| 元件 | 用途 |
|---|---|
| `Skeleton` / `TableSkeleton` | 載入佔位（`animate-pulse`），切換不塌陷（CLS）。`TableSkeleton(rows,cols)` |
| `EmptyState` | 無資料（`py-8 text-center text-faint`）。**禁 ad-hoc「無資料」字串** |
| `ErrorState` | 載入失敗（`text-accent`） |

> **強制規格**：`載入中…`/`讀取中` 等 ad-hoc 字串一律改用三態元件。（現況違規：`app/umpires/page.tsx`、`app/games/[sno]/box-tabs.tsx` 逐球分頁——見 conformance。）
> **⚠️ freshness/availability 例外**（blueprint §8.1）：`unknown`/`pending`/`no_equipment`/`source_missing`/`source_error`／真正零值**不得共用同一空態文案**；此語意分類屬 blueprint，本規格只保證「視覺上用三態元件承載、不同語意給不同文字」。

### 3.4 資料密度與說明

| 元件 | 用途 |
|---|---|
| `PercentileBar` / `prColor` / `PR_GRADIENT` / `divBg` | Savant 式百分位發散色階（0 藍→50 灰→100 紅）。`divBg` 給 td 淡底 |
| `StatAbbr` / `METRIC_DESCRIPTIONS` | 進階指標名詞解釋 tooltip（首次出現白話解釋，blueprint §8.2） |
| `Tooltip` | 共用提示（原生 title 有延遲且觸控無效） |
| `InfoDot` | **說明圖標，全站唯一一套**（#498）：`kind="info"` 圓圈 i＝一般說明；`kind="limited"` 實心方塊驚嘆號＝數據不足或改用退一階資料（可及名稱自動補「，數據有限」）。滑過、點一下、鍵盤聚焦都能打開；看得到 16px，觸控點擊範圍 44px，`dense` 24px。平常說明與數據不足的原因用 `dotNotes()` 合成同一顆。用法見 §3.6 |

### 3.5 實體連結 pattern（UX-ENTITY-LINKS1）

> 「實體名」（球員／球隊等指向實體頁的連結）與「行動連結」（觸發動作／導覽的 CTA）走**不同視覺**，避免 accent 紅氾濫、避免紅字實體名觀感突兀。

| 類型 | 視覺 | 來源 | 例 |
|---|---|---|---|
| **實體連結** | `text-ink` ＋ **常駐細底線**（`decoration-line`）＋ hover 轉 `accent` | `ui.tsx` 匯出 `ENTITY_LINK` 常數 | 球員名（`PlayerLink`）、隊名（§9.3）、排行榜名字欄、教練球員名 |
| **行動連結** | `accent` 紅（可加 `hover:underline`／箭頭） | 保留現況 | 「看單場 →」、導覽 tab、CTA |

- **為何實體名不用 accent 紅**：`accent`（#d12638）同時是行動色＋數據差(down)色，紅字實體名潛意識讀成負面／行動；改沉穩 `text-ink` ＋ 常駐底線——**連結性以底線（非色彩單獨）可辨識**（WCAG 1.4.1）。
- **SSoT**：`PlayerLink` 預設即 `ENTITY_LINK`；手寫實體連結一律引用 `ENTITY_LINK` 常數，**禁**再對實體名寫 `text-accent hover:underline`。
- **只有文字帶底線**：徽章＋名稱組合（`NameTag`/`TeamBadge`）僅名稱文字套連結底線，logo 不套（底線橫跨徽章觀感差）。
- **零硬編色**：`ENTITY_LINK` 全走語意 token（`ink`/`line`/`accent`），深色由 §2.2 token 自動適配。

### 3.6 說明文字放哪裡（#498，需求方 2026-12-22 裁定）

> 讀者先看到數據與結論；說明預設收起，全站用同一套 `InfoDot`。

1. 先問：不說會不會看錯？不會就不寫；算法與來源寫進方法頁「數據說明」。
2. 會看錯，用 `InfoDot`；數據不足用 `kind="limited"`。一區一個，放標題旁，平常最多三行，不放連結。
3. 場數、球數、門檻、「推定」這類短標記留在畫面，16 字以內。
4. 完全沒資料、載入失敗、頁尾用文字，一句話。
5. 不寫操作提示，不用原生 `title` 放說明。

`web/src/components/screen-notes.test.ts` 會擋下直接寫在 `.tsx` 元素裡、超過 14 個中文字的說明；既有的合理長句登記允許處數，只能減少。
它抓不到下面這些，審核時要看：

- 寫在 `lib/*.ts` 常數或後端給的句子。
- 整棵跳過的元素：`InfoDot`、`EmptyState`、`ErrorState`、`Notice`、`Tooltip`、`StatAbbr`、`details`、`button`、`a`、`Link`、`table`、`th`、`label`、`title`、`option`，以及 `sr-only`。
- 整檔跳過：方法頁、單場與球隊的報告、`dev`／`demo` 頁、測試檔。
- 例外按檔案計處數，不比對內容：同一檔拿掉一句舊的、換上一句新的，也會通過。

---

## 4. 導覽・切換・選擇語彙（決策樹）

> 分兩族：**切換族**（在少量已知選項間切換＝Tab/Segment，§4.1）與**選擇族**（從較多離散值/大集合中挑選＝Select/Menu/Combobox，§4.2）。球員頁的 tab 已是精修基準；本節把**其他頁會用到的選擇型控制**一併 codify，並把尚未建置的**混合下拉**列為 proposed（§4.3）。
> 統一鐵則（#218）：**一級頁籤＝band 色塊帶，選中＝卡面色塊＋粗體＋上緣 3px 石油藍，下接同色 tabpanel；二級／分段／情境切換＝band 軌道，選中＝`bg-ink text-paper`**，禁 `text-white`；觸控 `min-h-11`(44px)；overlay 一律 Esc + 點外部關閉、關閉後焦點歸還觸發鈕**。

### 4.1 切換族：Tab / Segment 四語彙（現況，依 a11y 語意分工）

| 語彙 | 元件 | 何時用 | active 態 | a11y |
|---|---|---|---|---|
| **階層雙層** | `HierarchicalTabs` + `ContextSwitcher` | 頁內雙層資料範圍（scope + view，如球員頁本季/生涯 × 總覽/逐球/…） | **同一列**（`.pm-navrow`，正式版排列；#220 需求方裁定 issuecomment-5945865835）：group（固定位置；作用中＝墨色頁籤 `bg-ink text-paper` 14px 粗體、未作用＝純文字＋細線分隔）→ 作用中 group 的 item 子頁籤（13px；選中＝卡面＋粗體＋上緣石油藍）→ 右側 `controls`；整列色塊帶直接接 `TabPanel`。⛔ 不拆成帶上方範圍列＋帶下頁籤兩列 | group（`aria-pressed`）+ tablist（`role=tab`）分離語意 |
| **情境切換** | `ContextSwitcher` | 情境軸（身分打/投、層級一/二軍），分段切換 | `bg-ink text-paper` | `role=group` + `aria-pressed` |
| **單層分頁** | `Tabs`／`MainTabs` | 單層內容分頁 | 一級頁籤帶（佔滿內容寬；卡面＋上緣石油藍）＋ 同色 `TabPanel`（`.pm-panel`，`StickyNavBar flush` 無下外距、帶與面板相接）；頁籤模式 `NavBarRow`（`.pm-navrow`）的 controls 與頁籤帶同列靠右，不插在帶與面板之間 | `role=tablist/tab/tabpanel`，方向鍵切換 |
| **路由切換 nav** | `level-year-nav`（`RankRoleTabs` 已由 `RankNav` 的 group 取代，UX-NAV-INTEGRATE1） | 跨路由導覽（年度/層級；`/batters ↔ /pitchers` 走 `RankNav` group），保留 query 脈絡 | pill `bg-ink text-paper` | `aria-current="page"`（連結非 tab） |

> 選項多寡準則：**切換族適用 ~2–5 個選項**且需常駐可見；超過或值域大 → 改用選擇族（§4.2）。
> 原 open item（`ContextSwitcher` 用 `bg-surface text-ink shadow-sm`）已由 #220 依 #218 分段切換語言統一為 `bg-ink text-paper`。

### 4.2 選擇族：Select / Menu / Combobox（現況，可跨頁重用）

| 語彙 | 元件 | 何時用 | 樣式/行為 | a11y |
|---|---|---|---|---|
| **原生 Select** | `YearSelect`、`Leaderboard` 篩選 | 從**單一軸的多個離散值**選一（年份、隊別、分類篩選），選項 ~5–20 | `bg-surface-2` + `focus:border-ink`；**canonical 圓角＝`rounded-lg`（control）** | 原生 `<select>` + `aria-label` |
| **溢出「更多」Menu** | `nav-links` `MORE_NAV` | 主入口收納次要項（blueprint §4.1 的 **5+1**），或工具列 overflow | 觸發鈕 chevron `rotate-180`；面板 `rounded-xl border-line bg-surface p-1 shadow-lg` | `aria-haspopup="menu"` + `aria-expanded` + `aria-controls`；`role=menu`/`menuitem`；Esc/點外部關、焦點歸還 |
| **Modal 導覽** | `nav-links` 行動端 | 窄螢幕主導覽（375px 無頂欄空間） | `portal` 到 body、實底面板（`bg-paper`）、`animate-fade-in`、body scroll-lock | `role=dialog` + `aria-modal` + **focus trap** + Esc 關 |
| **Combobox（搜尋選擇）** | `SearchCombobox`、`PlayerSearch` | 從**大集合**（球員/對手）搜尋挑選 | debounce 250ms + **競態守衛**（採最後一次）；選定→chip 可清除；inline loading/error/empty | `role=combobox` + `aria-expanded/controls/activedescendant/autocomplete`；listbox/option；↑↓ Enter Esc |

> **⚠️ 現況不一致（→ hygiene）**：`YearSelect` 用 `rounded-full`、`Leaderboard` 篩選用 `rounded-lg`。**canonical 定為 `rounded-lg`（control 圓角，§2.5）**；`rounded-full` pill-select 僅工具列 chip 語境可留。收斂列入 [`UI_UX_CONFORMANCE.md`](UI_UX_CONFORMANCE.md) H8。
> **共通 overlay 契約**（Menu/Modal/Combobox 共用，新增時照抄）：Esc 關 + 點外部關 + 關後焦點歸還觸發鈕；面板 `shadow-lg`；`z` 高於 sticky nav；`backdrop-blur` 面板走 `bg-*/95`。

### 4.3 一體式多軸導引欄（integrated multi-axis nav bar）

> **需求方指定範例（`/standings`）**：同頁有三軸——**層級 `kind`**（一軍/二軍）、**賽季階段 `seg`**（全年/上半季/下半季/季後賽）、**年度 `year`**（下拉）——現況為**散置的獨立控制 + 一顆孤立年度下拉**。目標：比照球員頁，收斂成**一條一體式頁籤導引欄**。

**canonical 範本已存在**：球員頁 `PlayerNavigation` = `HierarchicalTabs`（group×item 雙層）＋ **`controls` 插槽**（右側、`md:border-l md:pl-3` 分隔，現放 `ContextSwitcher`）。此即「一體式導引欄」；`controls` 型別為 `ReactNode`，**可放 `ContextSwitcher`，也可放 `<select>`**——故「tab ＋ 下拉共處一列」本就支援。

**standings 映射（A2 定案：賽季階段=主分頁，層級/年度=右側情境）**：

| 軸 | 值 | 角色 | 承載 |
|---|---|---|---|
| 賽季階段 `seg` | 全年/上半季/下半季/季後賽 | **主分頁（內容視圖）**——真的換一張不同表 | 單層 tablist（`MainTabs`） |
| 層級 `kind` | 一軍/二軍 | 情境過濾（換資料集、表結構同） | `ContextSwitcher`（右側 controls） |
| 年度 `year` | 多離散值（30+） | 情境過濾（值多） | `YearSelect`（右側 controls，§4.2） |

→ 一條 sticky bar：`全年 上半季 下半季 季後賽 ┃ 〔一軍│二軍〕 年度▾`。**這正是「混合下拉」＝主分頁 tab ＋ 情境切換器 ＋ 年度下拉共處一列**；URL 三參數 `kind`/`seg`/`year` 已存在。

**Design Gate 定案（2026-07-24，A2/B1/C/D2）**：
- **A2 版面**：`seg` 為主分頁（它才是換內容的主軸）；`kind`/`year` 為右側情境控制。**不**用雙層 group——一軍/二軍不產生不同 view，比較像球員頁層級 `ContextSwitcher`，非 scope group。
- **B1 窄螢幕**：手機 `flex-col` 堆疊、年度 native `<select>` 落控制列（叫出 OS 原生 picker）；**不**縮 icon（避免藏控制、放棄原生 picker）。
- **C 動態 seg**：`seg` 項目**隨 `kind` 動態**——二軍**無上下半季**（[[postseason-format-rules]]），僅顯示「全年 / 季後賽（二軍總冠軍賽）」。照抄球員頁 `viewsFor(scope)` → `segsFor(kind)` ＋ 當前 seg 失效時 fallback 回「全年」。
- **D2 抽象度**：見下方「D 修正」。

**第二例（更嚴重）：`/batters`・`/pitchers`（4 軸 ＋ 視圖堆疊→分頁）**
現況：`RankRoleTabs`（打者/投手）＋ `LevelYearNav`（一軍/二軍＋年度）**兩條 nav 分列**，內容再把 `AwardRaces`（獎項排行榜）**垂直堆疊在** `Leaderboard`（完整清單）**之上**——散置且上下排導致**閱讀不易**。四軸映射（直接沿用球員頁 group×item）：

| 軸 | 值 | 角色 | 承載 |
|---|---|---|---|
| 身分 `role` | 打者/投手 | **group（父）**——不同 route/資料/欄位，最強軸 | `HierarchicalTabs` group（onChange 導路由 /batters↔/pitchers） |
| 視圖 `view` | 獎項排行榜/完整清單 | **item（子·主內容視圖）**——**改分頁取代垂直堆疊**（修「閱讀不易」） | `HierarchicalTabs` item（新增 `?view=` 參數） |
| 層級 `kind` | 一軍/二軍 | 情境過濾 | `ContextSwitcher`（controls） |
| 年度 `year` | 30+ | 情境過濾 | `YearSelect`（controls） |

→ `〔打者│投手〕獎項排行榜 完整清單 ┃ 〔一軍│二軍〕 年度▾`。**這是球員頁 `HierarchicalTabs`（group×item＋controls）的直接沿用**；「排行榜/完整清單」由垂直堆疊改為 item 分頁，一次看一個、閱讀清楚。
（權衡：獎項排行榜原為「一眼掃」摘要、與完整表互補；改分頁後一次一個——採需求方「上下排難讀」取捨。）

- **D 修正（因 batters/pitchers 加入，多軸頁達 4）**：球員/standings/batters/pitchers 已過 §10.3「3+ 次才抽」門檻。惟其中 **3 頁（球員/batters/pitchers）本就直接沿用 `HierarchicalTabs`（group×item＋controls）**，standings 為單層——故**確定可抽的共用點是 `StickyNavBar` 殼（4 頁全用）**；`HierarchicalTabs` 已覆蓋 group×item 案，**`AxisNav` 大抽象暫不需**（standings 單層可用 `HierarchicalTabs` 單一 group 或小變體）。

**第三例：`/games`（賽況月曆；kind＋year＋隊伍篩選＋月份）**
現況：一軍/二軍 pill＋`YearSelect`（**未用 `LevelYearNav`、與 batters 各自手刻**）一列、隊伍篩選 chips（全部＋6 隊徽 chip、選中套隊色）一列、月份 prev/next 一列——**三 nav 分列**。映射：`kind`/`year`→controls（`LevelYearNav`）；**隊伍篩選**→隊徽 chip 群（§9.3 色彩掃描辨隊，7 值）置 controls 或次列（窄螢幕可改 Select）；**月份**→月曆專屬 prev/next stepper（保留）。

**這是全站樣式（非個別頁 quirk）**——多數清單/排行/賽況頁共用 `kind＋year` 基底 ＋ 各自主軸：

| 頁 | 主內容軸 | 情境軸（controls） |
|---|---|---|
| `/players/[id]` | scope×view（`HierarchicalTabs`） | role＋level（`ContextSwitcher`） |
| `/standings` | seg（單層 tablist） | kind＋year |
| `/batters`・`/pitchers` | role×view（`HierarchicalTabs`；view=排行榜/完整清單） | kind＋year |
| `/games` | 月曆（月份 stepper） | kind＋year＋隊伍篩選 |
| `/matchups` | 對決 explorer（主角 combobox） | role＋kind＋scope/年範圍＋對手（**已有整合控制列**，align 共享軸） |
| `/teams/[code]` | 內容分頁（本季/陣容/歷屆，**已用 canonical `Tabs`**） | team(route)；**無 kind/year 散置→本軸已合規** |
| `/venues`・`/venues/[venue]` | 清單/詳情（無軸選擇器） | **N/A——無多軸散置** |

> **誠實範圍**：`/teams`、`/venues` 經查**無 `kind/year` 多軸散置**（teams 已用 canonical `Tabs`、venues 是清單/詳情）→ 本樣式對它們是**稽核確認、非重構**；`/matchups` 已有 explorer 整合控制列 → 屬對齊共享軸。真正的散置重構是 **standings/batters/pitchers/games**。

**共用積木（多已存在，非發明）**：`StickyNavBar` 殼（抽，全用）＋ `LevelYearNav`（kind＋year，**已是 batters/pitchers 共用件，須推廣到 standings/games 消滅手刻不一致**）＋ `HierarchicalTabs`/`ContextSwitcher`/`YearSelect`/隊徽 chip。`AxisNav` 大抽象仍不需（現有件足以組合）。

**實作歸屬**：以上為 doc 定案；**實作＝頁面重構**，收斂為單一傘型卡 [`../tasks/UX-NAV-INTEGRATE1.md`](../archive/tasks/UX-NAV-INTEGRATE1.md)（提案草稿；基底抽 `StickyNavBar`＋推廣 `LevelYearNav`，分階套 standings/batters/pitchers/games），不在本 doc-only 卡。

**仍 proposed 的較小子題（單軸 tab 過多）**：若某**單一軸**選項 >~7 且非年份型（不宜 select），才需「常駐 tab ＋ 更多▾ 溢出」（§4.1 `MainTabs` ＋ §4.2「更多 Menu」組合）。此子題待有真實頁面需求再定 API，不預先建置。

### 4.4 決策樹（新頁面選控制項）

1. **在 2–5 個已知選項間切換內容**？→ 切換族：雙層 `HierarchicalTabs`／單層 `Tabs`／情境軸 `ContextSwitcher`／跨路由 `aria-current` 連結 nav。
2. **從單一軸的多個離散值（~5–20）選一**？→ 原生 **Select**（`rounded-lg`）。
3. **從大集合搜尋挑選**？→ **Combobox**（`SearchCombobox` 模式）。
4. **主入口/工具列需收納次要項**？→ 「更多」**Menu**（blueprint §4.1 5+1）。
5. **一頁多個正交軸（如 standings 的 層級×賽季階段×年度）**？→ **一體式多軸導引欄**（§4.3）：主內容軸→單層 tablist、正交少選項軸→`ContextSwitcher`、多值軸（年度）→`YearSelect`，全置 `controls` 插槽一列；sticky 殼走 `StickyNavBar`。
6. **單一軸 tab 過多（>~7、非年份）/窄螢幕放不下**？→ §4.1 水平捲動，或溢出「更多」Menu（§4.3 較小子題，待需求再建）。
7. **禁**再手刻新語彙——先查 §10.4 registry。

---

## 5. 表格與 Leaderboard 減法契約

### 5.1 兩種表格

| 元件 | 性質 | 用途 |
|---|---|---|
| `DataTable`（`table.tsx`） | 靜態 presentational（無 hook，可用於 server component） | 一般資料表；收斂全站 `<table>`：寬表橫向捲動保護 + 卡殼 + sticky 首欄 + 一致表頭 |
| `Leaderboard`（`leaderboard.tsx`） | 互動 client island（排序/篩選/欄切換） | 排行榜 |

共通：`dense` 密度、`sticky` 首欄（`.sticky-col`，行動端寬表鎖首欄）、`maxHeight` 垂直捲動 + sticky 表頭、`bare`（已在 Card 內免雙層邊框）。
列底色（#220 需求方回饋）：仍不畫列間線，改**低對比隔行**——`DataTable` tbody 帶 `.pm-zebra`（`table.pm-data` 同規則）：偶數列 `surface-2`、滑過整列 `band`（強度 隔行＜滑過），淺／深色走同名 token；底色畫在儲存格上，`.sticky-col` 同步。儲存格自帶語意底色（`cellStyle` 發散色）時以該語意色為準。

### 5.2 Leaderboard `Col` 減法契約（呼應記憶 `rankings-column-reduction`）

`Col` 攜帶的旗標即**減法機制**（本規格擁有機制，**欄位是否 primary 由各排行卡依 blueprint §3.1/§5.6 資訊預算決定**，本規格不指定欄名）：

| 旗標 | 語意 | 判準（機制層） |
|---|---|---|
| `primary` | 精簡檢視顯示的欄 | 任一欄標 `primary` 才啟用「精簡/完整」切換；回答該排行核心問題所需最小欄集（**欄數上限見 blueprint §3.1**）。全無 `primary` 時顯示全部（向後相容降級） |
| `mobileHide` | `<640px` 隱藏 | 手機保留「排名 + 球員（隊徽併名）+ 主排序指標 + 1–2 支持」（**清單依 blueprint §5.6**）。實作：窄螢幕**移出 DOM**（非 `display:none`，避免 table 幽靈寬度造成假性水平捲動） |
| `teamKey` | 隊欄併入名字欄（名前加隊徽 icon） | 減欄手段之一 |
| `subChipKey` | 守位/角色併入名字欄（`md` 以上緊接姓名同列、手機疊在名下；#220 需求方：同一筆連續閱讀） | 減欄手段之一 |
| `chip` | 類別值（守位/角色）獨立欄渲染 `Pill` | 併入名字時改用 `subChipKey` |
| `rate` + `qualKey`/`qualMin` | 率值欄（AVG/OPS/ERA）排序時套規定門檻；未達者置底、灰階、不佔名次 | 避免小樣本灌爆榜首（1 打席 OPS 2.000） |
| `bar` + `lowerBetter` | Savant 式 inline 發散色條（依當前檢視 min–max） | 「越好越長越紅」；`lowerBetter` 反向 |
| `tone`/`link`/`tip` | 色調/連結/表頭說明 | — |

> **強制規格**：排行頁一律用 `Leaderboard`，**禁**手刻排序表。「主指標」隨當前 `sortKey` 動態變動（mobileHide 保留的是「當前主排序指標」，非靜態欄集）。

---

## 6. 圖表規範（對齊 `dataviz` skill + `chart-theme.ts`）

### 6.1 取色來源（唯一機制）

- **recharts**（顏色吃具體字串，不解析 CSS var）：一律 `useChartTheme()` 取色；`data-theme` 變動即重讀重繪。座標軸走 `chartAxis(ct)`、tooltip 走 `chartTooltip(ct)`。
- **raw SVG**（自繪）：`fill-/stroke-` 工具類或 `style={{fill:'var(--…)'}}`，交給 CSS 自動翻色。
- **tsx 內禁再硬編**這些 hex，一律 import `chart-theme.ts`。

### 6.2 色彩規則（dataviz 非協商項）

1. **分類色固定序、不 cycle**：`--chart-1..8` / `pitchColor()` 依固定球種色槽序指派；**第 9 系列不生成新色**，折入「其他」或改 small multiples。
2. **顏色跟實體不跟排名**：篩選改變系列數**不得重繪倖存者**（`Leaderboard` bar 依值域，非此規則約束；系列圖須遵守）。
3. **單軸**：**禁雙 y 軸**；不同尺度 → 兩圖/small multiples/共同基準指數化。
4. **序列 = 單一色相由淺到深；發散 = 兩色相 + 中性灰中點**（`prColor` 藍→灰→紅符合）。禁彩虹、禁中點放色相。
5. **文字穿文字 token**（ink/muted/faint），**不穿系列色**；系列色只在色塊/線上。
6. **狀態色保留**（`StatusBadge` 的 done/warn/live/scheduled）不重用為「系列 4」，且**配 icon+文字非色彩單獨**。

### 6.3 標記與可及性

- 細標記、2px 線、≥8px 點；資料端 4px 圓角錨定基線；重疊標記 2px surface 環。
- **≥2 系列必有 legend**（單一系列不需，標題已命名）；≤4 系列可直接標記（非每點都標數字）。
- 每張圖須有**文字替代列表**（blueprint §8.3）；大型 tracking 圖 lazy load。
- **圖表 lazy 的落地界線（#415 實測）**：季後賽名單抽屜的雷達／走勢以 `next/dynamic(ssr:false)` 在抽屜開啟時才載入 recharts（`/playoffs` 首載 294→160 kB），chunk 未到時以等高 `Skeleton` 佔位；首屏就有圖的頁面（球員頁總覽、完賽態勝率圖）維持即時載入——同法在球員頁實測出圖晚 0.6 s、可互動時間未改善，已回退。
- **已驗證（`UX-TOKEN-HYGIENE1` H2/H3，2026-07-24）**：`--chart-1..8` 以 `dataviz` `validate_palette.js` 驗——**淺色相鄰對最差 ΔE 10.1、深色 9.5（皆過 ≥8 門檻）**，色盲可辨識；`chart-6`(#94a3b8) 為刻意中性灰槽（chroma-floor 旗標非缺陷）；少數低對比槽（淺色 amber/teal、灰）對白底 <3:1，靠 recharts 圖例/表格檢視豁免（validator 允許）。深色原缺的 `chart-7/8` 已補（`7=#db2777` 沿用以免與灰 `chart-6` 在 deutan 下相撞、`8=#e08a2a` 提亮以齊 dark 色階；CVD 與 navy 對比通過）。故**未重新配色**，僅補值+記錄。

---

## 7. 響應式

| 斷點 | 語意 | 規則 |
|---|---|---|
| base（<640） | 手機 | **375px 無橫向溢出＝鐵則**（blueprint §8.3）。寬表 sticky 首欄或卡片化；`Leaderboard` 套 `mobileHide`（移出 DOM）；觸控 ≥44px（`min-h-11`；例外：一排多個 `InfoDot` 用 `dense`，點擊範圍 24px） |
| `sm:`(640) | 大手機/小平板 | `Leaderboard` 恢復完整欄；`matchMedia('(max-width:639px)')` 為 mobileHide 界線 |
| `md:`(768) | 平板 | `.pm-navrow` 由兩列轉單列：頁籤區（可橫捲）＋右側 controls（細線分隔）；<768 頁籤帶橫捲、controls 另列於帶下方（卡面色，選中頁籤經它接面板；視覺順序＝焦點順序，⛔ 不用 `order` 挪到帶上方） |
| `lg:`(1024)+ | 桌機 | 完整密度 |

> **現況用 viewport 斷點（`matchMedia`）**；規格描述現況。**建議（未來）**：可重用元件遷 container query（Tailwind v4 `@container`）以脈絡無關，但非本卡範圍。

---

## 8. 可及性（WCAG，摘要）

- 對比：見 §2.1 表；**`faint` 不承載必要文字**；關鍵前景/背景組合的完整抽驗清單見 `UI_UX_CONFORMANCE.md`。
- 焦點：全域 `:focus-visible`（2px accent outline，滑鼠點擊不顯示、Tab 才顯示）。
- 跳過導覽：`.skip-link`。
- 觸控 ≥44px（例外：一排多個 `InfoDot` 用 `dense`，點擊範圍 24px）；減少動態 `prefers-reduced-motion`。
- 圖表非色彩單獨（§6.2.6）；圖表配文字替代（§6.3）。
- 徽章 `decorative` 免螢幕閱讀器重複念（§3.2）。
- **sub-legible 字級**（`text-[8px]/[9px]`）為可及性缺口，建議上調（§2.3）。

---

## 9. 球隊身分 UI 規範

> 唯一事實來源＝`web/src/lib/teams.ts`（§2.8 授權 hex owner）。**隊色＝身分語意**（原則 3），非裝飾、非 `--chart-*`、非結構 token。
> **邊界**：本節只擁「球隊**身分視覺語言**」；「球隊頁**顯示什麼資料/版面**」屬 blueprint §5.8，不在此。

### 9.1 隊色 = 身分（不進 @theme 的理由）

隊色**不放 `@theme` token**，因為它隨「歷史隊／改名／轉賣」變動，且一年可多隊——是**資料驅動的身分色**，不是全站語意色。故 `lib/teams.ts` 為其唯一 owner，tsx 一律 import，**禁**在元件硬編隊色 hex。

| 現役隊（`TEAMS`，key=team_code） | 色 | 字母 |
|---|---|---|
| 味全龍 `AAA011` | `#C8102E` | W |
| 中信兄弟 `ACN011` | `#C8A24A` | B |
| 統一7-ELEVEn獅 `ADD011` | `#E35A13` | L |
| 富邦悍將 `AEO011` | `#2A4B9B` | G |
| 樂天桃猿 `AJL011` | `#8E1537` | R |
| 台鋼雄鷹 `AKP011` | `#15543C` | T |

- `CPBL_BLUE #1B4DA1`＝聯盟品牌藍常數（`--color-cpbl` token 已於 #220 退役，此常數無 UI 使用）。
- **隊色只用於圖表系列與字母章**；介面上的隊伍圖示一律走 #218 印記（墨色見 `globals.css` `.mk-{隊碼}`，兄弟、統一淺色模式壓深以過 4.5:1）。隊色不作文字色（金、橘在紙色上對比不足）、不鋪頁首大面積。
- 未知/已解散隊 fallback＝`#94a3b8`（＝`faint` 灰）＋字母 `?`。

### 9.2 解析三路徑（依資料手上有什麼）

| 手上資料 | 用 | 產出 |
|---|---|---|
| 隊名（中文，常見於排行/H2H） | `nameMeta(name)` / `colorFromName` | `{color, letter}`（含現役全名+簡稱+歷史隊+二軍後綴） |
| team_code | `teamColor` / `teamLetter` / `teamShort` | 經 `franchiseOf()` 解析（二軍 022→現役、歷史碼→現役 franchise） |
| 沿革各時期（隊名+碼） | `eraBadge(name, code)` | 歷史期用 `HISTORICAL` iconic 色、現役期用 franchise 色 |

- **二軍沿用母隊色**（`nameMeta` 去 `二軍` 後綴解析）。
- **改名/轉賣視為同隊**：`FRANCHISE` 映射（兄弟象→中信兄弟、俊國/興農/義大→富邦、第一金剛/La New/Lamigo→樂天）。
- **連結規則**：`isCurrentTeam()`／`teamPageCode()`——有現役 franchise（含歷史隊）才連球隊頁，已解散隊不連（配 `GonePill`）。

### 9.3 徽章元件（何時用哪個；見 §3.2）

避官方 logo 版權，一律**隊色方塊 + 對比字母**。文字色**一律走 `contrastText(hex)`**（YIQ 亮度啟發式，閾值 0.6→黃/金系回深墨 `#0A2540`、其餘白）——**禁**在元件硬編白/黑字。

| 元件 | 場景 |
|---|---|
| `LetterBadge` | 已有 `{color, letter}`（單一事實來源，各處禁再手寫此 span） |
| `TeamLogo` | 由隊名/碼解析徽章；`decorative` 旁已有隊名時 `aria-hidden` |
| `NameTag` / `TeamBadge` | 徽章 + 隊名（`NameTag` 走隊名解析、含歷史/二軍隊） |
| `EraBadge` | 沿革/歷史隊（iconic 色） |
| `Leaderboard` `teamKey` | 隊徽併入名字欄（減欄手段，§5.2） |

**隊名連結規則（§3.5 實體連結之球隊特化；UX-ENTITY-LINKS1）**：

- `NameTag`/`TeamBadge` 的 `link` prop（**opt-in**）啟用時，隊名文字連 `/teams/[teamPageCode(code)]`，走 `ENTITY_LINK` 視覺。
- **gating**：僅 `isCurrentTeam(code)`（有現役 franchise）才連；歷史／已解散隊自動退化純文字（無頁可去）。
- **`teamPageCode` = `franchiseOf(code)`**：歷史隊碼映射到現役 franchise 頁（如興農→富邦）。
- **圖表內不連**：recharts/SVG 自訂 tick 走純文字，不套 `NameTag`／連結（§6 圖表可及性）。
- **opt-in 理由**：既有 `NameTag`/`TeamBadge` 可能已置於外層 `<Link>` 內，預設連會產生 nested `<a>`（HTML 錯誤）；由呼叫點明確傳 `link`。現況啟用：`Leaderboard` 隊名欄。

### 9.4 隊色 hover 與狀態

- **隊色 hover 光暈**：`--hover-color` CSS var + `.card-hover-team`（`Card` 的 `teamColor` prop 啟用）→ 邊框變隊色 + 20% `color-mix` 光暈。跨主題安全（color-mix 動態）。
- **現役/已解散**：`ActivePill`（綠）/`GonePill`（灰）。

### 9.5 球迷暱稱（`FAN_NICK`）— 趣味層，嚴格隔離

`FAN_NICK`（龍龍/爪爪/喵喵/邦邦/吱吱/啾啾，**非官方**，源自社群含自嘲）**僅供賽況焦點等趣味標籤**；**正式文案、排行、統計、標題一律禁用**（見記憶 `cpbl-fan-lingo`）。走 `fanNick(code)`，經 `franchiseOf` 解析母隊。

### 9.6 隊名顯示階梯

由長到短五階，依可用空間降階（動因：**統一7-ELEVEn獅** 9 字中英混排會撐破窄欄/chip，違反 375px 鐵則）。**判準：容器會換行/溢出就降一階；固定寬表格欄禁塞全稱。**

| 階 | 形式 | 統一 | 味全 | 中信兄弟 | 富邦 | 樂天 | 台鋼 | 資料狀態 |
|---|---|---|---|---|---|---|---|---|
| ① **全稱** | 官方全名 | 統一7-ELEVEn獅 | 味全龍 | 中信兄弟 | 富邦悍將 | 樂天桃猿 | 台鋼雄鷹 | ✅ `teamFullName()` |
| ② **三～四字名** | 隊＋吉祥物（去贊助商雜訊） | 統一獅 | 味全龍 | 中信兄弟 | 富邦悍將 | 樂天桃猿 | 台鋼雄鷹 | ✅ `teamName3()` |
| ③ **二字簡稱** | 隊慣稱（現有 `short`） | 統一 | 味全 | 兄弟 | 富邦 | 樂天 | 台鋼 | ✅ `teamShort()` |
| ④ **一字簡稱** | 吉祥物/識別單字 | 獅 | 龍 | 象 | 邦 | 猿 | 鷹 | ✅ `teamChar1()` |
| ⑤ **ICON（隊徽）** | 隊色方塊＋字 | 〔L〕 | 〔W〕 | 〔B〕 | 〔G〕 | 〔R〕 | 〔T〕 | ✅ `LetterBadge` |

- **資料（`UX-TOKEN-HYGIENE1` H9 已實作）**：`lib/teams.ts` 五階皆就緒——①`teamFullName()`、②`teamName3()`（新欄 `name3`）、③`teamShort()`（現有 `short`）、④`teamChar1()`（新欄 `char1`）、⑤`LetterBadge`（`letter`）。**③二字經 grilling 定案沿用現有 `short`（中信兄弟＝「兄弟」隊慣稱），不改為母企業「中信」**——因 `short` 已用於大量球迷向文案（box-tabs 分頁、亮點「兄弟 煮粥」等），改之會使文案變生硬。②④欄已加、accessor 就緒，實際渲染留給有窄空間需求的卡。
- **Design Gate 定案（2026-07-24）**：
  - **② 三～四字名值確認**：統一獅／味全龍／中信兄弟／富邦悍將／樂天桃猿／台鋼雄鷹。
  - **⑤ ICON 保留、字用英文字母（W/B/L/G/R/T，方案 b）**：ICON 價值在「隊色＋字」靠顏色掃描辨隊；⑤走英文（緊湊、與官方字母標一致）、④中文一字並行，**各司其職**。`LetterBadge` 不需改。

### 9.7 輔色（現況：無 per-team 輔色，一律由主色演算衍生）

**誠實現況**：`TeamMeta = {short, color, letter}`——**每隊僅定義一個主色（identity），全庫無 per-team 輔色/次色**。這是刻意的低維護選擇（Solopreneur-first：免蒐集/維護 6–12 組次色 hex）。

「輔色」需求一律**由主色演算衍生**（不新增 hex、維持 `lib/teams.ts` 單一 owner、跨主題安全）：

| 衍生用途 | 機制 | 現況出處 |
|---|---|---|
| on-color 文字（徽章字） | `contrastText(hex)`（YIQ 亮度→深墨/白） | `LetterBadge`/`TeamLogo` |
| hover 光暈 / 邊框 | `color-mix(in srgb, <隊色> 20%, transparent)` | `.card-hover-team`（`--hover-color`） |
| 淡底填色 | 主色 + opacity 修飾（比照 `amber/15`） | 狀態/標籤淡底慣例 |

> **禁**在元件硬編「第二隊色」。若未來確需**真實官方輔色**，屬**資料蒐集任務**（須查證各隊官方 VI 次色，非設計系統腦補），另開卡並一律寫入 `lib/teams.ts`（擴 `TeamMeta` 加 `color2`），本規格再據以補「主/輔色分工」段。

---

## 10. 公用元件模組化與模組邊界

> 落實原則 5「一致元件語彙／禁平行發明」的**結構性規則**：先定義「東西住哪裡」，再定義「何時抽共用」。

### 10.1 分層與模組邊界

| 層 | 路徑 | 內容 | 規則 |
|---|---|---|---|
| **純邏輯/資料** | `lib/*.ts` | 型別、fetch、格式化、身分色、圖表色、共用 Col、nav/methodology 內容、domain 計算 | **無 JSX**（型別除外）；可被 server/client 共用；**測試 co-located**（`*.test.ts`） |
| **UI primitives** | `components/ui.tsx` | Card/StatTile/StatGrid/Eyebrow/徽章/Pill/StatusBadge/Notice/三態/PercentileBar/StatAbbr | 全站原子；presentational、server-safe 優先 |
| **共用領域元件** | `components/*.tsx` | Leaderboard/DataTable/game-board/mini-standings/… | 跨頁重用；一律走 primitives 與 token |
| **功能子模組** | `components/<feature>/` | 如 `components/matchups/`（api/controls/explorer/insight/opponents-table/pair-card/…） | 複雜功能**成組收進子資料夾**（邏輯 + 元件 + 測試 + fixtures） |
| **頁面局部** | `app/**/*.tsx` | 如 `players/[id]/hero.tsx`、`season.tsx` | **僅該頁用**、不跨頁；一旦第二頁要用即上抽（§10.3） |

### 10.2 Server / Client 島式邊界（island architecture）

| 類型 | 例 | 規則 |
|---|---|---|
| **Presentational（server-safe）** | `DataTable`、`Card`、`table.tsx` | **無 hook、勿翻 `"use client"`**；可直接用於 server component |
| **Client island** | `Leaderboard`、`Tabs`、`HierarchicalTabs`、`useChartTheme` 消費端 | 互動/hook 隔離成**小島**；server 端把 server-rendered `ReactNode` 或**可序列化 props** 傳入 |

> **可序列化 props 鐵則**：跨 server→client 的設定用**可序列化物件而非函式**（如 `Col` 的 `link:{base,idKey}`、`chip`/`bar` 為布林旗標）——否則 server component 無法把它傳給 client 島。新增共用元件的 props 一律遵守。

### 10.3 抽取準則（頁面局部 → 共用）

出現以下訊號即上抽至 `components/`（或 `components/ui.tsx`），並在原碼註明「統一由此出」：

1. **同一 class 組合/區塊出現 3+ 次**（tailwind-patterns）。
2. **跨頁重用**（第二頁要用同概念）。
3. **屬設計系統元素**（徽章/狀態/卡片/三態等 §3 概念）。

> `ui.tsx` 既有註解即此準則的落地紀錄（例：LetterBadge「各處原本各自手寫此 span，統一由此出」）。**新頁面禁平行發明**：先查下方 registry。

### 10.4 單一事實來源 registry（新元件前先查此表）

| 概念 | canonical owner | 禁 |
|---|---|---|
| 卡殼 | `Card`（`.card`） | 手寫 `rounded-xl border border-line` |
| 區塊標題 | `SectionTitle` | 眉標、編號、各頁自訂標題字級 |
| 隊伍圖示 | `TeamLogo`/`TeamIcon`（印記＋字母章）+ `lib/teams.ts` | 手寫隊色 span、隊色鋪底 chip、硬編隊色 hex |
| 比分／郵戳／序號列／局況 | `Scoreline`／`Postmark`／`Serial`／`GameSituation` | 各頁手刻比分、球數燈 |
| 場次狀態 | `StatusBadge`（done/warn/live/scheduled） | ad-hoc 狀態 pill、emoji |
| 載入/空/錯 | `Skeleton`/`EmptyState`/`ErrorState` | ad-hoc「載入中…」字串 |
| 靜態表 / 排行表 | `DataTable` / `Leaderboard` | 手刻 `<table>`/排序表 |
| 排行欄型別 | `components/leaderboard.tsx` 的 `type Col`（各頁自備欄陣列） | 各頁自訂表格型別 |
| tab/segment | §4 決策樹四語彙 | 第五種手刻 tab |
| 圖表色 | `lib/chart-theme.ts`（`useChartTheme`） | tsx 硬編圖表 hex |
| 格式化 | `lib/format.ts`（`fmtIP` 等） | 各頁重寫格式化 |
| 名詞解釋 | `StatAbbr`/`METRIC_DESCRIPTIONS` | 散寫 tooltip 定義 |
| 說明圖標 | `InfoDot`（`ui.tsx`；規則 §3.6） | 手寫「?」「i」鈕、整段說明文字、原生 `title` 說明 |

---

## 11. 動效與互動規範

> Token 見 §2.7。本節 codify **現況已存在的行為**（原則 7「動效節制」的落地），**不發明新動效/互動**。
> **實測現況**：全站 `animate-*` 僅 5 處、`disabled` 0 處——動效刻意稀少、控制項刻意不 disable。規格把此**克制**固化為規範。

### 11.1 動效 inventory（canonical closed set，禁發明新 keyframes）

| 類 | 機制 | token | 用途 |
|---|---|---|---|
| 更新中 | `.pm-updating::before`（`pm-pulse`） | 1.6s | 賽中狀態章的狀態點緩慢明滅 |
| 結果揭露 | `.pm-reveal`（`pm-stamp`） | .32s `--ease-out` | 首頁票券在輪詢中轉為終場時郵戳落章一次（首屏已終場不動） |
| 互動回饋 | 色塊 transition | `--dur-fast` `--ease-out` | 票券、賽果列、表格列、可點卡片滑過換一階色塊 |
| 開合 | `animate-fade-in`（`fadeIn`） | `--dur-fast` | 行動選單 |
| 載入 | `animate-pulse`（Skeleton） | — | 三態 skeleton |
| 焦點/導覽 | `.skip-link` top transition | `--dur-fast` | 跳轉（頂欄與黏頂導覽為實底，不做毛玻璃） |

> **新動效一律用既有 keyframe 或 `--dur-*`/`--ease-standard` token 組合**；禁新增裝飾性 keyframe、禁無限循環動畫（Skeleton `pulse` 例外）。

### 11.2 動效 taxonomy（何時動）

| 時機 | 允許 | 現況對應 |
|---|---|---|
| **入場** | ✅ ease-out（減速落定） | `fade-in` |
| **狀態變化** | ✅ 主題換色、hover 光暈、排序箭頭、expand | `useChartTheme` 重繪、`card-hover-team`、tab transition |
| **強調/揭示** | ✅ 克制用 | `bar-grow` 勝率條 |
| **載入** | ✅ skeleton pulse | `TableSkeleton` |
| **裝飾/閒置** | ❌ 禁無限裝飾動畫 | —（現況無） |

### 11.3 互動狀態矩陣（跨元件語彙）

| 狀態 | 視覺 | 備註 |
|---|---|---|
| default | 基底 token | — |
| **hover** | 提色/底色（`hover:text-ink`、`hover:bg-surface-2`、隊色光暈） | 主要互動 affordance（現況 hover 用最重） |
| **focus-visible** | 全域 2px `accent` outline（滑鼠點擊不顯示、Tab 才顯示） | 一律走 `:focus-visible`，禁個別覆寫掉 |
| **active/pressed** | `bg-ink text-paper`（toggle/tab，見 §4）；`aria-pressed`/`aria-selected`/`aria-current` | 語意態必配對應 ARIA |
| **expanded** | `aria-expanded`（`<details>`/完整欄切換） | disclosure 模式 |
| **loading** | 三態 `Skeleton`（§3.3） | 不塌陷（CLS） |
| **disabled** | **現況不使用**（0 處）——以隱藏/略過取代 disable（呼應誠實 UX/漸進揭露） | 若確需：`aria-disabled` + `opacity`/`muted`，非純色 |

### 11.4 鍵盤與焦點（a11y 互動）

- **Roving tabindex + 方向鍵**：`HierarchicalTabs`/`ContextSwitcher`/`MainTabs` 以 `ArrowLeft/Right` 切換，`focus({ preventScroll: true })` 移焦不捲頁；`tabIndex` 僅 active 為 0。
- **ARIA 對應**：內容 tab→`role=tab`+`aria-selected`；情境/toggle→`role=group`+`aria-pressed`；跨路由→`aria-current="page"`；折疊→`aria-expanded`。
- **全域焦點環**：`:focus-visible`（§8）；`.skip-link` 跳主內容。
- **觸控**：互動元件 `min-h-11`（44px，§7；例外：一排多個 `InfoDot` 用 `dense`，點擊範圍 24px）。

### 11.5 主題切換反應性（無閃爍 + 即時重繪）

- **無閃爍**：layout inline script 於**首繪前**寫 `<html data-theme>`；`ThemeToggle` 掛載前保留等寬佔位避免 CLS。
- **即時重繪**：`useChartTheme` 以 `MutationObserver` 監看 `data-theme`，一變即重讀 token 重繪 recharts（§6.1）。工具類/`var()` 元件則自動換色、無需 JS。
- **持久化**：`localStorage` 存偏好；無痕/封鎖時退化為本 session 生效。

### 11.6 圖表互動（對齊 dataviz）

- **hover 層預設有**：line/area 給 crosshair+tooltip；bar/dot/cell 給 per-mark hover tooltip；hit target 大於標記；filters 置於圖上方一列。
- **tooltip 走 `Tooltip` 元件**（原生 `title` 有延遲且**觸控無效** → 自繪）；容器樣式走 `chartTooltip(ct)` 隨主題換色。
- 唯一不需 hover 層者：無 plot 的純 stat tile。

### 11.7 克制預算（原則 7 明確化）

- 只在**入場 / 狀態變化 / 載入**動；**禁**閒置裝飾與無限動畫。
- **一律受 `prefers-reduced-motion` 約束**（globals.css 已全域近乎關閉動畫/轉場/scroll-behavior）。
- 只動 `transform`/`opacity`/`color`/`box-shadow`；切換**不塌陷**（CLS，§3.3 三態等高佔位）。

---

## 附錄：配套產物

- **逐頁 conformance 差距清單** → [`UI_UX_CONFORMANCE.md`](UI_UX_CONFORMANCE.md)（players=100% 基準；15 路由偏離項 + 嚴重度；供 `UX-DESIGN-CONFORM1` 消費）。
- **token/元件 hygiene 修復卡 spec** → [`../tasks/UX-TOKEN-HYGIENE1.md`](../archive/tasks/UX-TOKEN-HYGIENE1.md)（chart-7/8 重複/深色缺定義、CVD 驗證、amber 數字色階、ad-hoc 載入態、sub-legible 字級——本卡只記錄，修復另卡執行）。
