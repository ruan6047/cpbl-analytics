#!/bin/bash
# 需求方在 Mac 執行一次：bash ops/deploy/install.sh
# 產生一把只能執行 cpbl-deploy 的金鑰，裝好主機端，把連線設定存進 GitHub secrets。
# 不問問題，不碰任何容器。可以重跑：會換一把新金鑰，舊的失效。改過 cpbl-deploy 之後也要重跑。
# 主機位址取自主站的 infra/scripts/sync-to-prod.sh；主站不在 ~/Dev/PersonalWebsite 時，把路徑放在指令後面。
set -euo pipefail

repo=ruan6047/cpbl-analytics
main=${1:-$HOME/Dev/PersonalWebsite}
here=$(cd "$(dirname "$0")" && pwd)
stage=檢查這台電腦
finished=''
work=$(mktemp -d)
# macOS 內建的 Bash 3.2 有時在出錯後仍以 0 結束，所以另外記是否真的跑完。
on_exit() {
  (cd "$work" && rm -f key key.pub config known_hosts) && rmdir "$work"
  if [[ -z $finished ]]; then
    echo "沒有裝完，停在「${stage}」。CPBL 網站沒有變動。把上面的訊息貼給 PM；排除後重跑同一行即可。" >&2
    exit 1
  fi
}
trap on_exit EXIT
die() { echo "$*" >&2; exit 1; }

for tool in ssh ssh-keygen gh; do
  command -v "$tool" > /dev/null || die "這台電腦缺少 $tool"
done
gh auth status > /dev/null 2>&1 || die '還沒登入 GitHub，請先執行 gh auth login'
[[ -f $main/infra/scripts/sync-to-prod.sh ]] || die "找不到主站資料夾 $main"
target=$(sed -n 's/^VPS_HOST="${VPS_HOST:-\(.*\)}"$/\1/p' "$main/infra/scripts/sync-to-prod.sh")
[[ $target =~ ^[A-Za-z0-9._@-]+$ && $target != -* ]] || die '主站的 sync-to-prod.sh 裡讀不到主機'
settings=$(ssh -T -G "$target")
host=$(awk '$1 == "hostname" {print $2; exit}' <<< "$settings")
port=$(awk '$1 == "port" {print $2; exit}' <<< "$settings")
user=$(awk '$1 == "user" {print $2; exit}' <<< "$settings")
[[ $user == root ]] || die '主機要用 root 連線'
# 之後的 SSH 錯誤訊息都把主機位址遮掉。
to_host() { ssh -T -o BatchMode=yes -o ConnectTimeout=15 "$target" "$@" 2> >(sed "s/$host/主機/g" >&2); }

stage=連線主機
to_host true

stage=安裝主機程式
ssh-keygen -q -t ed25519 -N '' -C cpbl-deploy -f "$work/key"
to_host 'umask 022; cat > /usr/local/sbin/cpbl-deploy.new' < "$here/cpbl-deploy"
# 帶著這段限制的才是這支程式加的金鑰，不看註解。
values=$(printf 'key=%q limit=%q\n' "$(cut -d' ' -f1,2 "$work/key.pub")" 'restrict,command="/usr/local/sbin/cpbl-deploy"')
{
  echo "$values"
  cat << 'REMOTE'
set -euo pipefail
die() { echo "$*" >&2; exit 1; }
for tool in docker python3; do command -v "$tool" > /dev/null || die "主機缺少 $tool"; done
docker compose version > /dev/null || die '主機缺少 docker compose'
[[ -f /opt/personal-website/docker-compose.prod.yml ]] || die '主機上找不到主站'
[[ -d /var/lib/cpbl393-runtime/locks ]] || die '主機上找不到寫入鎖的目錄'
chmod 755 /usr/local/sbin/cpbl-deploy.new
/usr/local/sbin/cpbl-deploy.new status > /dev/null || die '新的主機程式跑不起來'
mv /usr/local/sbin/cpbl-deploy.new /usr/local/sbin/cpbl-deploy
# 先多加一把，舊的照常能用；新的測過、GitHub 也換好之後才撤舊的。
auth=/root/.ssh/authorized_keys
{ cat "$auth"; printf '\n%s %s cpbl-deploy\n' "$limit" "$key"; } | grep . > "$auth.new"
chmod 600 "$auth.new"
mv "$auth.new" "$auth"
REMOTE
} | to_host 'bash -s'

stage=測試新金鑰
# 主機公鑰從已經登入的連線讀回，不靠掃描。
name=$host
if [[ $port != 22 ]]; then name="[$host]:$port"; fi
to_host 'cat /etc/ssh/ssh_host_*_key.pub' | awk -v h="$name" 'NF >= 2 {print h, $1, $2}' > "$work/known_hosts"
[[ -s $work/known_hosts ]] || die '讀不到主機公鑰'
cat > "$work/config" << EOF
Host cpbl-host
  HostName $host
  User root
  Port $port
  IdentityFile ~/.ssh/cpbl_deploy_key
  UserKnownHostsFile ~/.ssh/cpbl_deploy_known_hosts
  IdentitiesOnly yes
  StrictHostKeyChecking yes
  ConnectTimeout 15
  ServerAliveInterval 15
EOF
try() {
  ssh -F "$work/config" -o IdentityFile="$work/key" -o UserKnownHostsFile="$work/known_hosts" \
    -o BatchMode=yes cpbl-host "$@" 2> /dev/null
}
answer=$(try status) || die '新金鑰連不上主機'
[[ $answer == *'"program"'* ]] || die '主機程式的回應不對'
if answer=$(try id); then die '新金鑰能執行別的指令，不能用'; fi
[[ $answer == *'"refused"'* ]] || die '主機程式拒絕別的指令的方式不對'

stage='寫入 GitHub secrets'
gh secret set CPBL_DEPLOY_SSH_CONFIG --repo "$repo" < "$work/config" > /dev/null
gh secret set CPBL_DEPLOY_KNOWN_HOSTS --repo "$repo" < "$work/known_hosts" > /dev/null
gh secret set CPBL_DEPLOY_KEY --repo "$repo" < "$work/key" > /dev/null

stage=撤掉舊的部署金鑰
{
  echo "$values"
  cat << 'REMOTE'
set -euo pipefail
auth=/root/.ssh/authorized_keys
awk -v key="$key" -v limit="$limit " 'index($0, limit) != 1 || index($0, key)' "$auth" > "$auth.new"
chmod 600 "$auth.new"
mv "$auth.new" "$auth"
REMOTE
} | to_host 'bash -s'
finished=1
echo '安裝完成，CPBL 網站沒有變動。請告訴 PM「裝好了」。'
