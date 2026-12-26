#!/bin/bash
# 安裝 #491 的零件：install.sh pi|vps（要 root；可重跑；步驟見同目錄 README.md）。
# 先問完網址、驗完檔案才動系統；任何一項不過就不留東西。
set -euo pipefail
umask 077

role="${1:-}"
if [ "$#" -ne 1 ] || { [ "$role" != pi ] && [ "$role" != vps ]; }; then
  echo "用法：install.sh pi|vps" >&2
  exit 64
fi
if [ "$(id -u)" -ne 0 ]; then
  echo "要用 root 執行" >&2
  exit 1
fi

files="cpbl491-heartbeat cpbl491-heartbeat.service cpbl491-heartbeat.timer"
checks="alive"
if [ "$role" = pi ]; then
  files="$files cpbl491-pi cpbl491-pi.sudoers"
  checks="alive image"
fi

# 複製到 root 專屬目錄後才驗，之後只從這份安裝。
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$(dirname "$0")"
for name in $files; do
  cp "$name" "$work/$name"
  grep -E "^[0-9a-f]{64}  $name\$" SHA256SUMS >> "$work/SHA256SUMS"
done
cd "$work"
sha256sum -c SHA256SUMS
bash -n cpbl491-heartbeat
# 程式還沒裝，驗單元檔時先把 ExecStart 換成一定存在的程式。
mkdir verify
sed 's#^ExecStart=.*#ExecStart=/bin/true#' cpbl491-heartbeat.service > verify/cpbl491-heartbeat.service
cp cpbl491-heartbeat.timer verify/
systemd-analyze verify --recursive-errors=no "$work/verify/cpbl491-heartbeat.service" "$work/verify/cpbl491-heartbeat.timer"
if [ "$role" = pi ]; then
  python3 -I -c 'import sys; compile(open(sys.argv[1]).read(), "cpbl491-pi", "exec")' cpbl491-pi
  visudo -cf cpbl491-pi.sudoers
fi

for check in $checks; do
  target="/etc/cpbl491/$check.url"
  if [ -s "$target" ]; then
    echo "$role-$check 的網址已經有了，直接按 Enter 沿用；要換就貼新的。"
  fi
  printf '貼上 %s-%s 的 ping 網址（畫面不會顯示），按 Enter：' "$role" "$check"
  read -rs url
  echo
  url="${url//[[:space:]]/}"
  if [ -z "$url" ] && [ -s "$target" ]; then
    continue
  fi
  if ! [[ "$url" =~ ^https://hc-ping\.com/[0-9a-f-]{36}$ ]]; then
    echo "網址格式不對，沒有安裝任何東西" >&2
    exit 1
  fi
  printf '%s\n' "$url" > "$work/$check.url"
done

install -d -m 0700 /etc/cpbl491 /var/lib/cpbl491
for check in $checks; do
  if [ -f "$check.url" ]; then
    install -m 0600 "$check.url" "/etc/cpbl491/$check.url"
  fi
done
install -m 0755 cpbl491-heartbeat /usr/local/sbin/cpbl491-heartbeat
if [ "$role" = pi ]; then
  install -m 0755 cpbl491-pi /usr/local/sbin/cpbl491-pi
  install -m 0440 cpbl491-pi.sudoers /etc/sudoers.d/cpbl491-pi
fi
install -m 0644 cpbl491-heartbeat.service cpbl491-heartbeat.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now cpbl491-heartbeat.timer
systemctl start cpbl491-heartbeat.service
echo "安裝完成，第一次通知已送出。"
