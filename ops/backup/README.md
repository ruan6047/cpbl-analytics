# ops/backup：樹莓派映像檔與停擺通知（#491）

草稿，待 WP4 演練定稿。版本化在本 repo，不會自動安裝。樹莓派壞掉時照 [`docs/ops/PI_REBUILD.md`](../../docs/ops/PI_REBUILD.md) 做。

| 檔案 | 裝在哪 | 作用 |
|---|---|---|
| `cpbl491-heartbeat`＋`.service`／`.timer` | VPS、樹莓派 | 每小時寫一個小檔，成功才報平安；樹莓派另外每天比對一次映像檔指紋 |
| `cpbl491-pi` | 樹莓派 | root 端指令：`image` 讀整張卡、`invalidate` 作廢指紋、`check` 比對指紋 |
| `cpbl491-pi.sudoers` | 樹莓派 `/etc/sudoers.d/cpbl491-pi` | `ruan` 免密碼只能跑 `image` 與 `invalidate` |
| `install.sh` | 不安裝，只在安裝時跑 | 驗證檔案、收網址、安裝、送第一次通知；可重跑 |

Mac 端是 `scripts/pi_image.sh`。測試：`tests/test_pi_image.py`。

## 安裝

**1. healthchecks 網頁（需求方）**：確認通知信箱仍有效，建三個 check，名稱與設定如下。

- `vps-alive`：Period 1 小時、Grace 5 小時
- `pi-alive`：Period 1 小時、Grace 5 小時
- `pi-image`：Period 30 天、Grace 1 天

每個 check 複製自己的 ping 網址，要 `https://hc-ping.com/` 後面接一串 36 字元代碼的那種。網址不要貼到對話、卡片或 repo。

**2. 把檔案送到主機（執行者；在 repo 根目錄，HEAD＝已核定的版本）**：先確認主站沒有進行中的 Deploy。`<主機>` 依序是樹莓派與 VPS。

```bash
stage="$(mktemp -d)"
git archive HEAD ops/backup | tar -x -C "$stage" --strip-components 2
(cd "$stage" && shasum -a 256 cpbl491-* > SHA256SUMS && cat SHA256SUMS)
COPYFILE_DISABLE=1 tar -C "$stage" -cf - . | ssh <主機> 'umask 077; mkdir -p install-491 && tar -C install-491 -xf -'
```

暫存目錄不要取 `cpbl` 開頭的名字，否則會被算進指紋。

**3. 安裝（需求方在 Mac 終端機各貼一行）**：

```bash
# 樹莓派：輸入 sudo 密碼，再依提示貼 pi-alive、pi-image 兩個網址
ssh -t ruan@192.168.1.114 'sudo bash ~/install-491/install.sh pi'
# VPS：依提示貼 vps-alive 的網址
ssh -t root@45.76.100.29 'bash ~/install-491/install.sh vps'
```

最後一行出現「安裝完成」就成功；貼網址時畫面不會顯示內容。中途失敗可以直接重跑，網址已經存過的按 Enter 沿用。
healthchecks 上 `vps-alive`、`pi-alive` 會變綠；`pi-image` 會先變紅，因為還沒做過映像檔，這是正常的。

**4. 收尾（執行者）**：兩台各刪掉 `~/install-491`，再跑一次 `scripts/pi_image.sh`。`pi-image` 在下一個 40 分的輪次轉綠。

## 平常怎麼用

改完樹莓派的程式、設定、排程或金鑰，回到家裡網路後跑一行：

```bash
bash scripts/pi_image.sh
```

沒跑的話，隔天 `pi-image` 會變紅並寄信，紅到做完為止。`bash scripts/pi_image.sh status` 列出 Mac 上現有的映像檔。

## 指紋：什麼算「有改動」

判準：重灌後要靠它才能讓排程照原樣跑起來的，算；每天自己會變、或由正式庫補得回來的，不算。清單在 `cpbl491-pi` 開頭。

- **算**
  - `/etc/systemd/system` 下所有 `cpbl393-*`、`cpbl491-*` 單元檔的內容、drop-in 與啟用連結
  - `/etc/cpbl393-source/`、`/home/ruan/.ssh/` 各檔、`ruan` 的 crontab、`/usr/local/sbin/cpbl491-*` 的內容
  - `/home/ruan` 下名稱以 `cpbl` 或 `.cpbl` 開頭的目錄：每個檔案的路徑、大小、修改時間
- **不算**
  - 上述目錄第一層的 `pgdata`、`socket`、`feature-state`、`logs`、`www-supply`
  - `cpbl393-backups`、`__pycache__`、系統套件、系統日誌

`pi-image` 變紅但想不起改了什麼時，用最新一份映像檔的時間找出之後動過的檔案（刪除的檔案找不到）：

```bash
ssh ruan@192.168.1.114 "find ~/.cpbl* ~/cpbl* ~/.ssh /etc/systemd/system /etc/cpbl393-source -newermt '<映像檔時間>' \
  -not -path '*/pgdata/*' -not -path '*/logs/*' -not -path '*/feature-state/*' -not -path '*/www-supply/*' 2>/dev/null"
```

## `ruan` 帳號被盜時，這條免密碼權限多了什麼風險

- **能讀整張記憶卡**，包括只有 root 能讀的設定、金鑰與兩個 ping 網址。需求方已接受（#491 規劃確認）。
- **能讓 `pi-image` 誤報綠燈**：跑 `image` 但把輸出丟掉，樹莓派會以為映像檔做好了。也能跑 `invalidate` 讓它變紅。
- **能讓停擺通知安靜約 6 小時後響起**：建立暫停旗標 `/dev/shm/cpbl491-pause`；不會藏住故障。
- 不能：指定別的裝置或路徑、執行其他指令、寫入記憶卡的其他地方、改寫這支程式或 sudoers。

## 撤除

```bash
# 樹莓派（需求方，要 sudo 密碼）
ssh -t ruan@192.168.1.114 "sudo sh -c 'systemctl disable --now cpbl491-heartbeat.timer; rm -rf /etc/sudoers.d/cpbl491-pi /usr/local/sbin/cpbl491-pi /usr/local/sbin/cpbl491-heartbeat /etc/systemd/system/cpbl491-heartbeat.service /etc/systemd/system/cpbl491-heartbeat.timer /etc/cpbl491 /var/lib/cpbl491; systemctl daemon-reload'"
# VPS
ssh root@45.76.100.29 "systemctl disable --now cpbl491-heartbeat.timer; rm -rf /usr/local/sbin/cpbl491-heartbeat /etc/systemd/system/cpbl491-heartbeat.service /etc/systemd/system/cpbl491-heartbeat.timer /etc/cpbl491 /var/lib/cpbl491; systemctl daemon-reload"
```

再到 healthchecks 暫停或刪除三個 check，否則約 6 小時後會收到停擺通知。Mac 上的映像檔不會被刪。
