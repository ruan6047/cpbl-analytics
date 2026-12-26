# 樹莓派重建（記憶卡壞掉時照做）

> 草稿，待 WP4 演練定稿（[#491](https://github.com/ruan6047/cpbl-analytics/issues/491)）。標「待演練」的地方還沒有實際做過。

做法：把 Mac 上的映像檔寫回一張新的記憶卡，開機，核對排程，再從正式資料庫補回資料。

## 0. 準備

- 一張容量不小於 31,914,983,424 bytes 的記憶卡（建議直接用 64GB；標示 32GB 的卡可能差幾 MB 而寫不完）與讀卡機。
- 映像檔在 Mac 的 `~/Library/Application Support/cpbl-analytics/backups-491/pi-image/`。用 `bash scripts/pi_image.sh status` 列出，選最新的一份；只有「最新那次改動本身把樹莓派改壞」時才用前一份。
- 映像檔含金鑰與設定，不要複製到別處。

## 1. 寫回映像檔（Mac，約 10–20 分鐘，待演練）

插入新卡，用 `diskutil list external physical` 找到它的代號（例如 `disk4`），改掉下面前兩行再整段貼上。檢查不過就不會寫。會要求 Mac 的管理者密碼；**該張卡原有內容會全部消失**。

```bash
CARD=disk4
IMAGE="$HOME/Library/Application Support/cpbl-analytics/backups-491/pi-image/pi-YYYYMMDDTHHMMSS"
(
  set -euo pipefail
  info() { diskutil info -plist "$CARD" | plutil -extract "$1" raw -; }
  need="$(sed -n 's/^device_bytes=//p' "$IMAGE/manifest.txt")"
  [ "$(info WholeDisk)" = true ] && [ "$(info RemovableMediaOrExternalDevice)" = true ] || { echo "不是可卸除的整顆磁碟，沒有寫"; exit 1; }
  [ "$(info TotalSize)" -ge "$need" ] || { echo "容量不足，沒有寫"; exit 1; }
  [ "$(info TotalSize)" -le 140000000000 ] || { echo "大於 140 GB，不像記憶卡，沒有寫"; exit 1; }
  diskutil unmountDisk "$CARD"
  gzip -dc "$IMAGE/image.img.gz" | sudo dd of="/dev/r$CARD" ibs=64k obs=4m
  diskutil eject "$CARD"
  echo "寫完了，可以拔卡"
)
```

成功的樣子：最後出現「寫完了，可以拔卡」。

## 2. 開機並核對排程

把卡插進樹莓派、接網路線、開機，約 2 分鐘後：

```bash
ssh ruan@192.168.1.114 "systemctl list-unit-files 'cpbl*.timer' --no-pager; systemctl list-timers 'cpbl*' --no-pager"
```

成功的樣子（2026-12-22 實測的現況；以映像檔 `manifest.txt` 裡 `timer` 開頭的那幾行為準）：

| 計時器 | 狀態 | 時間（台北） |
|---|---|---|
| `cpbl393-feature-only.timer` | enabled | 每日 10:10 |
| `cpbl393-vps-www-supply.timer` | enabled | 每日 11:10、週一 13:10 |
| `cpbl491-heartbeat.timer` | enabled | 每小時 40 分 |
| `cpbl393-source-scrape-daily.timer` | disabled | — |
| `cpbl393-source-postseason-evening.timer` | disabled | — |
| `cpbl393-source-weekly-box-revisions.timer` | disabled | — |

單元檔內容對照：`sha256sum /etc/systemd/system/cpbl*` 的結果要與 `manifest.txt` 裡 `unit` 開頭的行相同。`cpbl393-feature-only.service.d` 目錄要 sudo 才看得到。

真的重建時不要遮蔽計時器；演練才要，因為原本的樹莓派還在。

## 3. 由正式資料庫補回資料（待演練）

樹莓派自己的私有資料庫只存計算賽前特徵要用的表，映像檔裡是做映像檔當時的內容。從 VPS 匯出同樣的表補回：

- 時段（台北）：13:45–17:30 或 23:30–09:55，並先確認主站沒有進行中的部署。
- 表清單：**待演練**（從樹莓派私有庫的目錄取得，已知約 13 張）。
- 匯出（在 Mac 跑，唯讀，不在 VPS 留檔）：

  ```bash
  dump="$(mktemp -d)/pi-tables.dump"   # 只有自己讀得到的暫存目錄
  ssh -o BatchMode=yes root@45.76.100.29 'cd /opt/personal-website && set -a && . ./.env && docker exec prod_pg pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc --no-owner -t cpbl.<表1> -t cpbl.<表2>' > "$dump"
  ```

- 灌回與核對指令：**待演練**。只還原指定的表；不要整份還原，那會停在 `CREATE FUNCTION`（#393，2026-11-19）。
- 成功的樣子：各表列數與匯出檔相同。灌完刪掉 Mac 上的匯出檔。

**VPS 也不能用時的最後手段**：Mac 上 2026-12-21 的整庫備份，在 `~/Library/Application Support/cpbl-analytics/backups-491-interim/`。只能唯讀取用，不移動、不刪除、不改寫；資料停在那一天。

## 4. 缺的日期

- **樹莓派自己的資料**：不用逐日補。每日 10:10 的工作會補「近兩日完賽」與「當季已完賽但缺明細」的場次（待演練）。
- **正式站在停機期間缺的官網欄位**：目前沒有現成程序。2026-12-22 查過 `ops/jobs/` 與 #393、#447 都沒有；VPS 每日工作的程式不在本 repo，會不會自動補要是未知。先把停機的起訖日期記到該季的資料管線卡。

## 5. 隔天確認

- 10:10 與 11:10 兩支都正常結束：

  ```bash
  ssh ruan@192.168.1.114 "systemctl show cpbl393-feature-only.service cpbl393-vps-www-supply.service -p Id,Result,ExecMainStatus,ExecMainExitTimestamp"
  ```

  兩個 `Result` 都要是 `success`。`cpbl393-vps-www-supply` 的 `ExecMainStatus` 是 `75` 時代表那天 VPS 沒有派工，屬正常。
- VPS 有收到當天的特徵結果（查法待演練）。
- healthchecks 的 `pi-alive` 是綠燈。

## 6. 收尾

在 Mac 跑 `bash scripts/pi_image.sh`，`pi-image` 在下一個 40 分的輪次轉綠。

## 附：哪些東西靠什麼回來

| 項目 | 靠什麼 |
|---|---|
| 系統、套件、使用者、網路、主機名 | 映像檔 |
| 程式目錄、Python 環境、瀏覽器、私有 PostgreSQL 執行環境 | 映像檔 |
| 連 VPS 的金鑰、主機金鑰釘選、`/etc/cpbl393-source/` | 映像檔（機密） |
| systemd 計時器與啟用狀態 | 映像檔；另有排程基準在 `manifest.txt` |
| 只存在樹莓派、repo 沒有的東西：`cpbl393-vps-www-supply` 的單元檔、`cpbl393-feature-only.service.d` 的設定、`jobs.env` | **只有映像檔** |
| 私有 PostgreSQL 的資料 | 映像檔是當時的內容；由正式資料庫補回（§3） |
| 官網代取的本機狀態 | 映像檔是舊狀態；舊的冷卻檔會不會擋住新的一輪，待演練 |
| `/var/lib/cpbl393-pi-deploy377` | 映像檔；內容未查 |

## 附：三個通知各代表什麼

| 通知 | 意思 | 收到後 |
|---|---|---|
| `pi-alive` 紅 | 樹莓派約 6 小時沒消息，或記憶卡寫不進去 | 先看電源與網路，重開機一次；仍不行就照本文件重建 |
| `vps-alive` 紅 | VPS 約 6 小時沒消息，或磁碟寫不進去 | 看正式站與主機商控制台 |
| `pi-image` 紅 | 樹莓派有改動，但還沒做新的映像檔，或上次沒做成功 | 回家後在 Mac 跑 `bash scripts/pi_image.sh` |

怎麼安裝、撤除、指紋算哪些東西，見 [`ops/backup/README.md`](../../ops/backup/README.md)。
