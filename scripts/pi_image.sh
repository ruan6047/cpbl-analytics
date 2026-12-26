#!/usr/bin/env bash
# LIFECYCLE: standing · 常設工具——這就是給你跑的；不要刪
# 在 Mac 上做一份樹莓派整張記憶卡的映像檔，驗證後留最新 2 份（#491）。
#
# 樹莓派端由 ops/backup/cpbl491-pi 讀卡並壓縮；本檔負責接收、驗證、晉升、輪替。
# 任何一步失敗都不留半成品、不輪替，並把樹莓派記的「上次映像檔的指紋」作廢，讓 pi-image 亮紅燈。
# 重建步驟見 docs/ops/PI_REBUILD.md。
set -euo pipefail

usage() {
  cat <<'EOF'
scripts/pi_image.sh — 做一份樹莓派記憶卡映像檔（要在家裡網路）

在做什麼
  經 SSH 讀樹莓派整張記憶卡，存成壓縮映像檔；驗證全部通過才留下，再刪掉超出 2 份的最舊一份
  約十多分鐘，不用顧，樹莓派不停機。排程時段（每日 09:55–11:45、週一另加 13:00–14:30）樹莓派會拒絕

會寫什麼
  · 本機：~/Library/Application Support/cpbl-analytics/backups-491/pi-image/pi-<時間>/
    （image.img.gz 與 manifest.txt；內含金鑰與設定，當機密存放）
  · 樹莓派：只有「上次映像檔的指紋」一個狀態檔

怎麼呼叫
  scripts/pi_image.sh           # 做一份
  scripts/pi_image.sh status    # 只列出本機現有的映像檔，不連線

環境變數
  PI_HOST          預設 ruan@192.168.1.114
  PI_IMAGE_DIR     預設見上

退出碼：0 成功｜75 樹莓派說現在不能做，晚點再跑｜64 參數錯誤｜其他＝失敗，沒有留下新映像檔
EOF
}

if [ "$#" -gt 0 ]; then
  case "$1" in
    -h|--help)
      usage
      exit 0
      ;;
  esac
fi

mode="${1:-make}"
if [ "$#" -gt 1 ] || { [ "$#" -eq 1 ] && [ "$mode" != status ]; }; then
  printf '未知參數：%s\n' "$*" >&2
  printf '只接受 status，或不帶參數；用法見 --help。\n' >&2
  exit 64
fi

umask 077
PI_HOST="${PI_HOST:-ruan@192.168.1.114}"
DIR="${PI_IMAGE_DIR:-$HOME/Library/Application Support/cpbl-analytics/backups-491/pi-image}"
KEEP=2
MIN_FREE_KIB=39062500   # 40 GB
D='[0-9]'
NAME_GLOB="pi-$D$D$D$D$D$D$D${D}T$D$D$D$D$D$D"

say() { printf '%s\n' "$*"; }
die() { printf '失敗：%s\n' "$*" >&2; exit 1; }

# 本腳本做完的映像檔（舊到新）；只認自己的目錄名、而且兩個檔都在。
images() {
  local path
  for path in "$DIR"/$NAME_GLOB; do
    if [ -d "$path" ] && [ ! -L "$path" ] && [ -f "$path/manifest.txt" ] && [ -f "$path/image.img.gz" ]; then
      printf '%s\n' "$path"
    fi
  done
}

if [ "$mode" = status ]; then
  found="$(images)"
  [ -n "$found" ] || { say "還沒有映像檔（$DIR）"; exit 0; }
  while IFS= read -r path; do
    say "$path"
    grep -E '^(gzip_bytes|device_bytes|fingerprint)=' "$path/manifest.txt"
  done <<< "$found"
  exit 0
fi

pi_run() {
  ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=15 \
    -o ServerAliveInterval=30 -o ServerAliveCountMax=4 \
    "$PI_HOST" "sudo -n /usr/local/sbin/cpbl491-pi $1" < /dev/null
}

work="$DIR/.partial"
own_work=0
touched_pi=0
finish() {
  local rc=$?
  trap - EXIT
  if [ "$own_work" = 1 ]; then rm -rf "$work"; fi
  if [ "$touched_pi" = 1 ]; then
    if pi_run invalidate; then
      printf '已把樹莓派記的指紋作廢，pi-image 會亮紅燈，直到重做成功。\n' >&2
    else
      printf '沒能把樹莓派記的指紋作廢，pi-image 可能誤報綠燈；連得上時請重跑本腳本。\n' >&2
    fi
  fi
  exit "$rc"
}
trap finish EXIT
trap 'exit 130' INT TERM HUP

mkdir -p "$DIR"
chmod 700 "$DIR"
free_kib="$(df -Pk "$DIR" | awk 'NR == 2 {print $4}')"
[ "$free_kib" -gt "$MIN_FREE_KIB" ] || die "可用空間不到 40 GB，沒有開始"
mkdir "$work" 2>/dev/null || die "$work 已存在：另一次正在跑，或上次中斷沒收乾淨。確認沒有在跑後刪掉它再重試"
own_work=1
if command -v caffeinate > /dev/null; then caffeinate -i -w $$ > /dev/null 2>&1 & fi

say "開始讀樹莓派的記憶卡，約十多分鐘。"
touched_pi=1
rc=0
pi_run image > "$work/image.img.gz" 2> "$work/report" || rc=$?
if [ "$rc" -ne 0 ]; then
  grep -v '^cpbl491 ' "$work/report" >&2 || true
  if [ "$rc" -eq 75 ]; then touched_pi=0; exit 75; fi   # 樹莓派拒絕時沒有動過狀態
  die "讀卡中斷（SSH 退出碼 $rc）"
fi

value() { sed -n "s/^cpbl491 $1=//p" "$work/report"; }
grep -qx 'cpbl491 end' "$work/report" || die "樹莓派的報告不完整"

say "讀完，開始驗證。"
# gzip -dc 讀到檔尾並核對 CRC，等於 gzip -t；同一趟算出解壓大小、SHA-256 與 MBR 的分割區起點與大小。
verified="$(gzip -dc "$work/image.img.gz" | /usr/bin/python3 -I -c '
import hashlib, struct, sys
digest, total, first = hashlib.sha256(), 0, b""
while True:
    block = sys.stdin.buffer.read(4 << 20)
    if not block:
        break
    first = first or block[:512]
    digest.update(block)
    total += len(block)
parts = [struct.unpack("<II", first[o + 8:o + 16]) for o in range(446, 510, 16)] if first[510:] == b"\x55\xaa" else []
print(total, digest.hexdigest(), ",".join("%d:%d" % p for p in parts if p[1]) or "none")
')" || die "壓縮檔不完整"
read -r bytes sha partitions <<< "$verified"
[ "$bytes" = "$(value device_bytes)" ] || die "解壓後的大小與記憶卡不符"
[ "$sha" = "$(value sha256)" ] || die "雜湊與樹莓派端不符"
[ "$partitions" = "$(value partitions)" ] || die "分割表與樹莓派端不符"
[ -n "$(value fingerprint)" ] || die "報告裡沒有指紋"

name="pi-$(date +%Y%m%dT%H%M%S)"
[ ! -e "$DIR/$name" ] || die "$name 已存在"
{
  say "created=$(date +%Y-%m-%dT%H:%M:%S%z)"
  say "gzip_bytes=$(wc -c < "$work/image.img.gz" | tr -d ' ')"
  sed -n 's/^cpbl491 //p' "$work/report" | grep -vx end
} > "$work/manifest.txt"
rm "$work/report"
sync
mv "$work" "$DIR/$name"
own_work=0
touched_pi=0
say "完成：$DIR/$name"

# 新的一份已經晉升，才刪超出份數的舊檔。
extra=$(( $(images | wc -l) - KEEP ))
while [ "$extra" -gt 0 ]; do
  old="$(images | sed -n 1p)"
  rm "$old/image.img.gz" "$old/manifest.txt"
  rmdir "$old" || true
  say "已刪除舊的：$(basename "$old")"
  extra=$((extra - 1))
done
