#!/bin/bash
# 由 rehearse.sh 在拋棄式主機容器裡執行，不要直接跑。
set -euo pipefail
umask 022
[[ -f /.dockerenv && -d /repo/ops/deploy ]] || { echo '只能在演練用的容器裡跑' >&2; exit 1; }
case_name=準備
say() { case_name=$1; echo "== $1"; }
fail() { trap - ERR; echo "失敗：$case_name：$*"; tail -60 /opt/cpbl/deploy.log 2> /dev/null; exit 1; }
trap 'fail "第 $LINENO 行"' ERR
v() { printf "$1%.0s" $(seq 40); }  # 假的 40 碼版本
LOCK=/var/lib/cpbl393-runtime/locks/refresh.lock
SITE=/opt/personal-website

# ---- 假的主站：同樣的專案名、容器名、網路與 volume，CPBL 仍由主站管理 ----
mkdir -p "$SITE" /var/lib/cpbl393-runtime/locks /root/.ssh
printf 'DB_USER=u\nDB_PASSWORD=p-example\nDB_NAME=site\nREDIS_PASSWORD=r-example\n' > "$SITE/.env"
cat > "$SITE/nginx.conf" << 'NGINX'
upstream cpbl_web { server cpbl-web:3000; }
upstream cpbl_api { server cpbl-api:4001; }
server { listen 80; location /api { proxy_pass http://cpbl_api; } location / { proxy_pass http://cpbl_web; } }
NGINX
cat > "$SITE/without-cpbl.yml" << 'YML'
name: personal-website
services:
  db:
    image: postgres:17-alpine
    container_name: prod_pg
    environment: {POSTGRES_USER: "${DB_USER}", POSTGRES_PASSWORD: "${DB_PASSWORD}", POSTGRES_DB: "${DB_NAME}"}
    networks: [backend]
    healthcheck: {test: ["CMD-SHELL", "pg_isready -h 127.0.0.1 -U u -d site"], interval: 1s, retries: 60}
  redis:
    image: redis:7-alpine
    command: ["redis-server", "--requirepass", "${REDIS_PASSWORD}"]
    networks: [backend]
  nginx:
    image: nginx:alpine
    container_name: prod_nginx
    restart: unless-stopped
    volumes: ["./nginx.conf:/etc/nginx/conf.d/default.conf:ro"]
    networks: [backend]
networks: {backend: {}}
YML
python3 - << 'PY'
site = "/opt/personal-website/"
cpbl = '''  cpbl-api:
    image: personal-website-cpbl-api
    container_name: prod_cpbl_api
    environment: {DATABASE_URL: "postgres://${DB_USER}:${DB_PASSWORD}@db:5432/${DB_NAME}?sslmode=disable", REDIS_URL: "redis://:${REDIS_PASSWORD}@redis:6379/0", PORT: "4001", APP_VERSION: "0.1.0"}
    volumes: ["cpbl_artifacts:/app/artifacts"]
    networks: [backend]
    healthcheck: {test: ["CMD", "python", "-m", "cpbl.readiness", "--target", "api"], interval: 3s, timeout: 15s}
  cpbl-live-worker:
    image: personal-website-cpbl-live-worker
    container_name: prod_cpbl_live_worker
    command: ["cpbl-live-worker"]
    networks: [backend]
    healthcheck: {test: ["CMD", "python", "-m", "cpbl.readiness", "--target", "worker"], interval: 3s, timeout: 15s}
  cpbl-web:
    image: personal-website-cpbl-web
    container_name: prod_cpbl_web
    environment: {API_URL: "http://cpbl-api:4001"}
    networks: [backend]
    depends_on: [cpbl-api]
'''
text = open(site + "without-cpbl.yml").read()
text = text.replace("networks: {backend: {}}", cpbl + "networks: {backend: {}}\nvolumes: {cpbl_artifacts: {}}")
open(site + "docker-compose.prod.yml", "w").write(text)
PY
site_compose() { docker compose --project-directory "$SITE" -f "$SITE/docker-compose.prod.yml" "$@" > /dev/null 2>&1; }

# ---- 各種版本的映像。賽中更新程式換成替身，才不必連官方網站 ----
image() { docker build -q -t "$1" - > /dev/null; }
image fixture << DOCKER
FROM $API
USER root
RUN printf '#!/bin/sh\ntrap "exit 0" TERM\nwhile :; do sleep 1; done\n' > /app/.venv/bin/cpbl-live-worker
RUN python -c 'import cpbl.readiness as r, pathlib; p = pathlib.Path(r.__file__); s = p.read_text(); mark = "def check_worker("; assert mark in s; p.write_text(s.replace("def _child(", "def _stub(config):\n    bad = os.path.exists(\"/tmp/bad\")\n    return report(\"worker\", \"not_ready\" if bad else \"ready\", [])\n\n\ndef _child(").replace("value = check_worker(settings)", "value = _stub(settings)"))'
USER app
DOCKER
docker tag fixture personal-website-cpbl-api
docker tag fixture personal-website-cpbl-live-worker
docker tag "$WEB" personal-website-cpbl-web
docker run -d --network host -e REGISTRY_HTTP_ADDR=:80 registry:2 > /dev/null
release() {  # release <版本字元> [後端多做的事]：建好、推到假的 ghcr.io，再從主機移除，讓部署自己拉
  image "ghcr.io/ruan6047/cpbl-api:$(v "$1")" <<< "FROM fixture
ENV APP_VERSION=$(v "$1")
USER root
${2:-RUN true}
USER app"
  image "ghcr.io/ruan6047/cpbl-web:$(v "$1")" <<< "FROM $WEB
USER root
RUN echo $(v "$1") > public/version.txt
USER app"
  for name in cpbl-api cpbl-web; do
    docker push -q "ghcr.io/ruan6047/$name:$(v "$1")" > /dev/null
    docker image rm "ghcr.io/ruan6047/$name:$(v "$1")" > /dev/null
  done
}
release a
release b
# 之後的版本都含 900：同一支檔案用兩種寫法改兩張表。
image fixture << 'DOCKER'
FROM fixture
USER root
RUN printf 'ALTER TABLE cpbl.team_dim ADD COLUMN IF NOT EXISTS note512 text;\nUPDATE "cpbl".venue_dim SET full_name = 512;' > migrations/900_note.sql
USER app
DOCKER
release c
release d "RUN printf 'ALTER TABLE cpbl.team_dim ADD COLUMN IF NOT EXISTS bad512 text;\nSELECT 1/0;' > migrations/901_bad.sql"
release e "RUN echo 'raise SystemExit(1)' > /app/.venv/lib/python3.12/site-packages/cpbl/api/main.py"
release f "RUN touch /tmp/bad"
release 1 "RUN echo '-- 改過' >> migrations/001_init.sql"
release 2 "RUN printf 'SELECT pg_sleep(20);\nCREATE TABLE cpbl.slow512 (id int);' > migrations/902_slow.sql"
release 3
# 資料庫與 Redis 早就通了，API 晚 12 秒才聽 4001（#472：正式機兩次部署都因此失敗）。
release 4 "RUN printf 'import time\ntime.sleep(12)\n' >> /app/.venv/lib/python3.12/site-packages/cpbl/api/main.py"

site_compose up -d --wait db
site_compose up -d
docker exec prod_cpbl_api python -c 'from cpbl.db import migrate; migrate()' > /dev/null
sql() { docker exec prod_pg psql -U u -d "${2:-site}" -Atc "$1"; }
[[ $(sql 'SELECT count(*) > 0 FROM cpbl.team_dim') == t ]] || fail 測試資料庫沒有資料

# ---- 安裝：真的 install.sh、真的 sshd、假的 gh ----
say '安裝'
ssh-keygen -A > /dev/null
ssh-keygen -q -t ed25519 -N '' -C owner -f /root/.ssh/id_ed25519
# 別人的管理金鑰，註解剛好也叫 cpbl-deploy。
ssh-keygen -q -t ed25519 -N '' -C cpbl-deploy -f /root/.ssh/other
cat /root/.ssh/id_ed25519.pub /root/.ssh/other.pub > /root/.ssh/authorized_keys
sed -i 's/^#*PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
/usr/sbin/sshd -E /var/log/sshd.log
ssh -o StrictHostKeyChecking=accept-new root@localhost true
mkdir -p /site/infra/scripts /secrets
echo 'VPS_HOST="${VPS_HOST:-root@localhost}"' > /site/infra/scripts/sync-to-prod.sh
cat > /usr/local/bin/gh << 'GH'
#!/bin/sh
[ "$1" = auth ] && exit
[ ! -e /tmp/gh-down ] || [ "$3" != CPBL_DEPLOY_KEY ] || exit 1
cat > "/secrets/$3"
GH
chmod +x /usr/local/bin/gh
before=$(docker ps -q | sort)
bash /repo/ops/deploy/install.sh /site
bash /repo/ops/deploy/install.sh /site > /dev/null  # 重跑
[[ $(docker ps -q | sort) == "$before" ]] || fail 安裝動到容器
ours() { grep -c '^restrict,command=' /root/.ssh/authorized_keys; }
[[ $(ours) == 1 && $(grep -c owner /root/.ssh/authorized_keys) == 1 ]] || fail 金鑰檔不對
[[ $(ssh -i /root/.ssh/other -o IdentitiesOnly=yes root@localhost echo ok) == ok ]] || fail 別人的金鑰被刪了
if bash /repo/ops/deploy/install.sh /nowhere > /tmp/out 2>&1; then fail 應該失敗; fi
grep -q '停在「檢查這台電腦」' /tmp/out || fail "$(cat /tmp/out)"

# 之後一律像 GitHub 那樣，用三個 secrets 連線
cp /secrets/CPBL_DEPLOY_KEY /root/.ssh/cpbl_deploy_key
cp /secrets/CPBL_DEPLOY_KNOWN_HOSTS /root/.ssh/cpbl_deploy_known_hosts
chmod 600 /root/.ssh/cpbl_deploy_key
host() { ssh -F /secrets/CPBL_DEPLOY_SSH_CONFIG cpbl-host "$@"; }
say '重新安裝到一半失敗：原本的金鑰照常能用'
touch /tmp/gh-down
if bash /repo/ops/deploy/install.sh /site > /tmp/out 2>&1; then fail 應該失敗; fi
grep -q '停在「寫入 GitHub secrets」' /tmp/out || fail "$(cat /tmp/out)"
host status | jq -e .program > /dev/null || fail 原本的金鑰失效
rm /tmp/gh-down
bash /repo/ops/deploy/install.sh /site > /dev/null
[[ $(ours) == 1 ]] || fail 舊金鑰沒撤掉
if host status > /dev/null 2>&1; then fail 舊金鑰還能用; fi
cp /secrets/CPBL_DEPLOY_KEY /root/.ssh/cpbl_deploy_key

program=/usr/local/sbin/cpbl-deploy
# 縮短等待，並讓演練不受現在幾點影響。
sed -i 's/^WINDOW = .*/WINDOW = (0, 0, 0)/; s/^LOCK_WAIT = .*/LOCK_WAIT = 10/; s/"cpbl-live-worker": 150/"cpbl-live-worker": 25/' "$program"
now() { host status | jq -r "$1"; }
through_nginx() { docker exec prod_nginx curl -sS -m 10 "http://127.0.0.1$1"; }
started() { docker inspect -f '{{.State.StartedAt}}' "prod_cpbl_$1"; }
lock_free() { (cd "$SITE"; exec 9< .; flock -n 9); }
expect() {  # expect <狀態> <訊息要有的字> <指令>
  local out last
  out=$(host "$3" <<< tok-example || true)
  last=$(tail -1 <<< "$out")
  grep '^\[' <<< "$out" || true
  jq -r '"   \(.status)｜\(.step)｜\(.message)（\(.seconds) 秒）"' <<< "$last"
  [[ $(jq -r .status <<< "$last") == "$1" ]] || fail "應為 $1"
  grep -q "$2" <<< "$last" || fail "訊息應有「$2」"
  [[ ! -L $LOCK ]] || fail 寫入鎖沒放
  docker inspect prod_cpbl_api > /dev/null || fail API 的名字沒改回來
  if docker inspect prod_cpbl_api_old > /dev/null 2>&1; then fail 舊的 API 還在; fi
  lock_free || fail 部署鎖沒放
}
serving() {  # serving <後端版本> <網頁版本>：從 nginx 讀
  [[ $(through_nginx /api/info | jq -r .version) == "$1" ]] || fail "後端不是 $1"
  if [[ $2 != - ]]; then [[ $(through_nginx /version.txt) == "$2" ]] || fail "前端不是 $2"; fi
  [[ $(docker exec prod_nginx curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/) == 200 ]] || fail 首頁不正常
}

kill_deploy() { pkill -9 -f '^/usr/bin/python3 .*cpbl-deploy' || fail 部署程式不在; }
fake_docker() {  # fake_docker <符合時就失敗的指令開頭>：主機上某一個 docker 指令壞掉
  printf '#!/bin/bash\n[[ "$*" != %q* ]] || exit 1\nexec /usr/local/bin/docker "$@"\n' "$1" > /usr/local/sbin/docker
  chmod +x /usr/local/sbin/docker
}
watch_door() {  # watch_door <指令開頭>：這個 docker 指令執行前與執行後，各試一次能不能進 API 容器
  : > /tmp/door
  printf '#!/bin/bash\ntry() { /usr/local/bin/docker exec prod_cpbl_api echo 進得去 >> /tmp/door 2>&1; }\n' > /usr/local/sbin/docker
  printf '[[ "$*" == %q* ]] || exec /usr/local/bin/docker "$@"\ntry\n/usr/local/bin/docker "$@"; code=$?\ntry\nexit $code\n' "$1" \
    >> /usr/local/sbin/docker
  chmod +x /usr/local/sbin/docker
}
door_stayed_closed() {
  rm /usr/local/sbin/docker
  sort /tmp/door | uniq -c
  [[ $(wc -l < /tmp/door) == 2 && $(sort -u /tmp/door) == *'No such container: prod_cpbl_api' ]] || fail 工作進得去
}
kill_after_removal() {  # 送出指令，等舊的 API 容器真的被刪掉（用 ID 看，不是看名字）就把部署程式砍掉
  local old
  old=$(docker inspect -f '{{.Id}}' prod_cpbl_api)
  host "$1" <<< tok-example > /dev/null 2>&1 &
  while docker inspect "$old" > /dev/null 2>&1; do sleep 0.1; done
  kill_deploy
  wait $! || true
  if docker inspect "$old" > /dev/null 2>&1; then fail 舊容器還在; fi
  until [[ $(now .busy) == false ]]; do sleep 1; done
  [[ $(now '"\(.busy) \(.last.status)"') == 'false failed' ]] || fail '沒有留下「換到一半」'
  now .last.message | grep -q '改成 rollback' || fail 沒說下一步
}
as_workflow() { now '"rollback \(.api // "-") \(.web // "-")"'; }  # deploy.yml 送出的退版指令：帶主機說的現在版本
all_data() {  # 整個 cpbl 每張表的內容
  local table
  for table in $(sql "SELECT tablename FROM pg_tables WHERE schemaname = 'cpbl' ORDER BY 1" "$1"); do
    echo "$table $(sql "SELECT count(*), md5(string_agg(t::text, chr(10) ORDER BY t::text)) FROM cpbl.\"$table\" t" "$1")"
  done | sort
}

say '主站部署中就不動'
(cd "$SITE"; exec 9< .; flock -w 600 9; sleep 4) &
sleep 1
[[ $(now .busy) == true ]] || fail 應為忙碌
busy=$(host "deploy $(v a) $(v a)" <<< tok-example || true)
grep -q '主站或 CPBL 正在部署' <<< "$busy" || fail "$busy"
wait $!

say '第一次切換到一半被砍掉：一鍵換回主站舊版'
kill_after_removal "deploy $(v a) $(v a)"
expect updated 已換回 'rollback - -'
serving 0.1.0 -
[[ $(now .legacy) == true ]] || fail 應為舊版
say '第一次切換不收 migration'
expect not_changed 第一次切換不能帶 "deploy $(v c) $(v a) 900_note.sql"

say '第一次切換'
expect updated 已更新 "deploy $(v a) $(v a)"
serving "$(v a)" "$(v a)"
[[ -s /opt/cpbl/legacy-logs/prod_cpbl_api.log ]] || fail 沒存舊紀錄
for name in api live-worker web; do
  docker inspect -f '{{json .NetworkSettings.Networks}}' "prod_cpbl_${name//-/_}" \
    | jq -e ".[].Aliases | index(\"cpbl-$name\") != null" > /dev/null || fail "別名 cpbl-$name"
done

say '換回主站舊版，做到一半被砍掉：再按 rollback 仍回到主站舊版'
kill_after_removal "$(as_workflow)"
expect updated 已換回 "$(as_workflow)"
serving 0.1.0 -
[[ $(now .legacy) == true ]] || fail 應為舊版
expect updated 已更新 "deploy $(v a) $(v a)"

say '只換後端，前端不動'
web_at=$(started web)
expect updated 已更新 "deploy $(v b) -"
[[ $(started web) == "$web_at" ]] || fail 前端被重建
say '只換前端，後端不動'
api_at=$(started api)
expect updated 已更新 "deploy - $(v b)"
[[ $(started api) == "$api_at" ]] || fail 後端被重建
serving "$(v b)" "$(v b)"

say '斷線後主機自己做完'
host "deploy $(v a) $(v a)" <<< tok-example > /dev/null 2>&1 &
sleep 3
kill $!
[[ $(now .busy) == true ]] || fail 斷線後停了
until [[ $(now .busy) == false ]]; do sleep 2; done
[[ $(now .last.status) == updated ]] || fail 斷線後沒做完
serving "$(v a)" "$(v a)"

say '換到一半被砍掉：直接再部署也行'
kill_after_removal "deploy $(v b) -"
[[ $(now .api) == "$(v a)" ]] || fail 忘了原本的版本
expect updated 已更新 "deploy $(v b) -"
serving "$(v b)" "$(v a)"
expect updated 已換回 "rollback $(v b) $(v a)"

say '部署做到一半被砍掉：按 rollback 回到部署前的版本'
kill_after_removal "deploy $(v b) $(v b)"
expect updated 已換回 "$(as_workflow)"
serving "$(v a)" "$(v a)"
say '外部核對不對而退版，連續兩次做到一半被砍掉：再按 rollback 仍回到原定的舊版'
expect updated 已更新 "deploy $(v b) $(v b)"
kill_after_removal "$(as_workflow)"
[[ $(as_workflow) == "rollback $(v b) $(v b)" ]] || fail 看到的版本不對
at=$(jq .at /opt/cpbl/last.json)
host "$(as_workflow)" <<< tok-example > /dev/null 2>&1 &
while [[ $(jq .at /opt/cpbl/last.json) == "$at" ]]; do sleep 0.1; done  # 第二次一留下收據就砍
kill_deploy
wait $! || true
until [[ $(now .busy) == false ]]; do sleep 1; done
expect updated 已換回 "$(as_workflow)"
serving "$(v a)" "$(v a)"

say '只收這次新增的 migration'
api_at=$(started api)
expect not_changed 和要求的 "deploy $(v b) - 081_pregame_snapshots.sql"
expect not_changed 和要求的 "deploy $(v c) -"
expect not_changed 和要求的 "deploy $(v c) - 080_season_reopen.sql 900_note.sql"
expect not_changed 改到或刪掉 "deploy $(v 1) -"
[[ $(started api) == "$api_at" ]] || fail 後端被重建

say '改資料庫：先備份再套用'
all_data site > /tmp/before
watch_door 'exec prod_pg sh -c exec pg_dump'
expect updated 已更新 "deploy $(v c) - 900_note.sql"
door_stayed_closed  # 備份前後都進不來
[[ $(sql "SELECT count(*) FROM information_schema.columns WHERE column_name = 'note512'") == 1 ]] || fail 沒套用
sql 'CREATE DATABASE restored' > /dev/null
docker exec -i prod_pg pg_restore -U u -d restored --exit-on-error < "$(ls /opt/cpbl/backups/*.dump)"
all_data site > /tmp/after
[[ $(comm -13 /tmp/before /tmp/after | cut -d' ' -f1 | xargs) == 'team_dim venue_dim' ]] || fail 應該改到兩張表
all_data restored | diff /tmp/before - || fail 還原後和改之前不同
echo "   $(wc -l < /tmp/before) 張表逐張比對內容，還原後都和改之前相同"
[[ $(sql "SELECT count(*) FROM information_schema.columns WHERE column_name = 'note512'" restored) == 0 ]] || fail 備份不是改之前的

say '改資料庫失敗：資料庫與網站都不變'
api_at=$(started api)
expect not_changed 'migration 失敗' "deploy $(v d) - 901_bad.sql"
[[ $(started api) == "$api_at" ]] || fail 後端被重建
[[ $(sql "SELECT count(*) FROM information_schema.columns WHERE column_name = 'bad512'") == 0 ]] || fail 資料庫被改到

say '改資料庫時被砍掉：下次先停掉舊的工作才動'
host "deploy $(v 2) - 902_slow.sql" <<< tok-example > /dev/null 2>&1 &
until docker inspect cpbl-deploy-job > /dev/null 2>&1; do sleep 0.2; done
sleep 2
kill_deploy
[[ $(now .busy) == true ]] || fail 還在改資料庫，應該不讓下一次開始
pkill -9 -f cpbl-deploy-job  # 連 docker compose 也被砍掉，只剩容器還在跑
wait $! || true
docker inspect cpbl-deploy-job > /dev/null || fail 演練沒有重現殘留的工作
if mkdir "$LOCK" 2> /dev/null; then fail 每日更新拿得到鎖; fi
fake_docker 'rm -f cpbl-deploy-job'  # 停不掉：門不開、鎖不放
host "deploy - $(v b)" <<< tok-example > /tmp/out && fail 不該成功
tail -1 /tmp/out | jq -r '"   \(.status)｜\(.step)｜\(.message)"'
grep -q '寫入鎖可能還沒放掉.*mode=rollback' /tmp/out || fail 訊息不對
docker inspect cpbl-deploy-job > /dev/null || fail 演練沒有重現停不掉的工作
if docker exec prod_cpbl_api true 2> /dev/null; then fail 改資料庫的工作還在，卻進得去; fi
[[ -L $LOCK ]] || fail 改資料庫的工作還在，卻放了鎖
serving "$(v c)" "$(v a)"
watch_door 'rm -f cpbl-deploy-job'
expect updated 已更新 "deploy - $(v b)"
door_stayed_closed  # 停掉它的前後都還進不來
if docker inspect cpbl-deploy-job > /dev/null 2>&1; then fail 舊的工作還在; fi
expect updated 已更新 "deploy - $(v a)"
sleep 20
[[ $(sql "SELECT to_regclass('cpbl.slow512') IS NULL") == t ]] || fail 舊的工作還是寫進去了

say '備份與改資料庫期間：工作進不來，網站照常'
: > /tmp/codes
( until [[ -e /tmp/enough ]]; do docker exec prod_nginx curl -s -m 5 -o /dev/null -w '%{http_code}\n' http://cpbl-api:4001/healthz >> /tmp/codes; sleep 0.2; done ) &
probe=$!
host "deploy $(v 2) - 902_slow.sql" <<< tok-example > /tmp/out 2>&1 &
deploying=$!
until docker inspect cpbl-deploy-job > /dev/null 2>&1; do sleep 0.2; done
touch /tmp/enough; wait $probe
sleep 1
if docker exec prod_cpbl_api true 2> /tmp/exec; then fail 工作進得去; fi
grep -q 'No such container' /tmp/exec || fail "$(cat /tmp/exec)"
[[ $(through_nginx /api/info | jq -r .version) == "$(v c)" ]] || fail 改資料庫期間網站不通
sort /tmp/codes | uniq -c
[[ $(sort -u /tmp/codes) == 200 ]] || fail 備份期間網站不通
wait $deploying || fail "$(cat /tmp/out)"
serving "$(v 2)" "$(v a)"

say '換版時一直有短工作進來：開始了就一定做完'
rm /tmp/enough
: > /tmp/jobs
for n in 1 2 3; do  # 三路不停地進來，連空檔都不留：關門之後沒有新的，一定等得到
  until [[ -e /tmp/enough ]]; do
    docker exec prod_cpbl_api sh -c 'echo 開始; sleep 0.5; echo 做完' >> /tmp/jobs 2>&1 || sleep 0.1
  done &
done
sleep 3
expect updated 已換回 "rollback $(v 2) $(v a)"
sleep 3
touch /tmp/enough
wait
sed -E 's/[0-9a-f]{64}/（容器）/' /tmp/jobs | sort | uniq -c
(( $(grep -c 開始 /tmp/jobs) > 3 && $(grep -c 開始 /tmp/jobs) == $(grep -c 做完 /tmp/jobs) )) || fail 有工作開始了沒做完
grep -q 'No such container' /tmp/jobs || fail 沒碰到關門的時候，這個情境沒測到東西

say '建立了還沒啟動的工作：也會等'
exec_id=$(curl -s --unix-socket /var/run/docker.sock -H 'Content-Type: application/json' -d '{"Cmd":["sleep","1"]}' http://d/containers/prod_cpbl_api/exec | jq -r .Id)
expect not_changed 還有工作在跑 "deploy $(v 3) -"
curl -s --unix-socket /var/run/docker.sock -H 'Content-Type: application/json' -d '{"Detach":true}' "http://d/exec/$exec_id/start"
sleep 2

say '改名失敗：不動手'
api_at=$(started api)
fake_docker 'rename prod_cpbl_api '
expect not_changed 指令失敗 "deploy $(v 3) -"
rm /usr/local/sbin/docker
[[ $(started api) == "$api_at" ]] || fail 動到容器
say '看不到裡面有沒有工作：不動手'
fake_docker 'inspect -f {{len .ExecIDs}}'
expect not_changed 指令失敗 "deploy $(v 3) -"
rm /usr/local/sbin/docker
[[ $(started api) == "$api_at" ]] || fail 動到容器
say '名字改不回去：網站照常，留著鎖並說清楚，下次接回'
api_at=$(started api)
docker exec -d prod_cpbl_api sleep 12
fake_docker 'rename prod_cpbl_api_old '
host "deploy $(v 3) -" <<< tok-example > /tmp/out && fail 不該成功
rm /usr/local/sbin/docker
tail -1 /tmp/out | jq -r '"   \(.status)｜\(.step)｜\(.message)"'
tail -1 /tmp/out | jq -e '.status == "not_changed" and (.message | contains("寫入鎖可能還沒放掉") and contains("mode=restart"))' > /dev/null || fail 訊息不對
[[ -L $LOCK ]] || fail 名字還沒改回去就放了鎖
[[ $(docker inspect -f '{{.State.StartedAt}}' prod_cpbl_api_old) == "$api_at" ]] || fail 動到容器
serving "$(v c)" "$(v a)"
sleep 3
expect updated 已更新 'deploy - -'
serving "$(v c)" "$(v a)"
say '關門後被砍掉：網站照常，下次接回'
docker exec -d prod_cpbl_api sleep 8
host "deploy $(v 3) -" <<< tok-example > /dev/null 2>&1 &
until docker inspect prod_cpbl_api_old > /dev/null 2>&1; do sleep 0.1; done
kill_deploy
wait $! || true
[[ $(now .last.status) == failed ]] || fail 沒有收據
serving "$(v c)" "$(v a)"
sleep 8
expect updated 已換回 "rollback $(v c) $(v a)"
serving "$(v c)" "$(v a)"
say '換好之後清映像失敗：仍算換好'
fake_docker 'image ls --format'
expect updated 舊映像沒清掉 "deploy $(v 3) -"
rm /usr/local/sbin/docker
expect updated 已換回 "rollback $(v 3) $(v a)"

say '換好之後、收尾時被砍掉：結果與版本都在，再按一次就恢復'
cat > /usr/local/sbin/docker << SH
#!/bin/bash
if [[ "\$*" == 'ps -aq'*cpbl-deploy-job* && \$(/usr/local/bin/docker inspect -f '{{.State.Health.Status}} {{.Config.Image}}' prod_cpbl_api) == "healthy "*$(v 3) ]]; then
  touch /tmp/tidying; sleep 3
fi
exec /usr/local/bin/docker "\$@"
SH
chmod +x /usr/local/sbin/docker
host "deploy $(v 3) -" <<< tok-example > /dev/null 2>&1 &
until [[ -e /tmp/tidying ]]; do sleep 0.1; done
kill_deploy
wait $! || true
rm /usr/local/sbin/docker
until [[ $(now .busy) == false ]]; do sleep 1; done
now '"   \(.last.status)｜\(.last.step)｜\(.last.message)"'
[[ $(now '"\(.last.status) \(.last.api) \(.last.web) \(.api)"') == "updated $(v 3) $(v a) $(v 3)" ]] || fail 沒留下結果
[[ -L $LOCK ]] || fail 演練沒有重現留下的鎖
now .last.message | grep -q '寫入鎖可能還沒放掉.*mode=restart' || fail 沒提醒鎖
serving "$(v 3)" "$(v a)"
expect updated 已換回 "rollback $(v 3) $(v a)"

say '新版後端起不來，而且取不到紀錄：照樣換回'
printf '#!/bin/sh\n[ "$1" != logs ] || exec sleep 60\nexec /usr/local/bin/docker "$@"\n' > /usr/local/sbin/docker
chmod +x /usr/local/sbin/docker
expect rolled_back 已自動換回 "deploy $(v e) $(v b)"
rm /usr/local/sbin/docker
serving "$(v c)" "$(v a)"
say '新版後端起不來：自動換回'
expect rolled_back 已自動換回 "deploy $(v e) $(v b)"
serving "$(v c)" "$(v a)"
say '新版賽中更新程式不正常：自動換回；剛進新容器的工作會被中斷，沒寫完的那筆取消'
sql 'CREATE TABLE cpbl.job512 (note text)' > /dev/null
old=$(docker inspect -f '{{.Id}}' prod_cpbl_api)
( until new=$(docker inspect -f '{{.State.Running}} {{.Id}}' prod_cpbl_api 2> /dev/null) && [[ $new == true* && $new != *"$old" ]]; do sleep 0.1; done
  docker exec prod_cpbl_api python -c '
import time
from cpbl.db import conn
with conn() as c:
    c.execute("INSERT INTO cpbl.job512 VALUES (%s)", ("寫到一半",))
    print("寫了還沒送出", flush=True)
    time.sleep(120)
' > /tmp/jobs 2>&1 || echo "結束碼 $?" >> /tmp/jobs ) &
expect rolled_back 已自動換回 "deploy $(v f) -"
serving "$(v c)" "$(v a)"
wait $!
sed 's/^/   /' /tmp/jobs
[[ $(xargs < /tmp/jobs) == '寫了還沒送出 結束碼 137' ]] || fail 工作沒有照預期被中斷
[[ $(sql 'SELECT count(*) FROM cpbl.job512') == 0 ]] || fail 寫到一半的資料留下來了
say '賽中更新程式原本就不正常：照換並提醒'
docker exec prod_cpbl_live_worker touch /tmp/bad
docker restart -t 0 prod_cpbl_live_worker > /dev/null
[[ $(now '.health["cpbl-live-worker"]') != healthy ]] || fail 應該不正常
expect updated 換版前就不正常 "deploy $(v 3) -"

say '別人的寫入鎖：等不到就停，不刪別人的鎖'
mkdir -m 700 "$LOCK"
echo -n com.cpbl.vps-season-daily > "$LOCK/kind"
expect not_changed vps-season-daily "deploy $(v 4) -"
[[ -e $LOCK ]] || fail 刪了別人的鎖
say '只換網頁時不受寫入鎖影響'
host "deploy - $(v b)" <<< tok-example | tail -1 | jq -e '.status == "updated"' > /dev/null || fail 應該可以換
rm /var/lib/cpbl393-runtime/locks/refresh.lock/kind
rmdir /var/lib/cpbl393-runtime/locks/refresh.lock
say '沒有名字的鎖也是別人的'
mkdir "$LOCK"
expect not_changed 不明 "deploy $(v 4) -"
rmdir /var/lib/cpbl393-runtime/locks/refresh.lock
say '上次中途被砍掉留下的鎖：下次一開始就清掉；這一版較晚才連得到 API，也等得到'
ln -s cpbl-deploy "$LOCK"
expect updated 已更新 "deploy $(v 4) -"
say '容器裡有工作在跑'
docker exec -d prod_cpbl_api sh -c 'sleep 20; true cpbl-build-championships'
expect not_changed 還有工作在跑 "deploy $(v 3) -"
while [[ $(docker top prod_cpbl_api -eo pid,args) == *championships* ]]; do sleep 1; done
say '主站換資料庫密碼後，用同一版重建'
sql "ALTER USER u PASSWORD 'p2-example'" > /dev/null
sed -i 's/^DB_PASSWORD=.*/DB_PASSWORD=p2-example/' "$SITE/.env"
expect not_changed 已經是這一版 "deploy $(v 4) $(v b)"
docker exec prod_cpbl_api python -m cpbl.readiness --target api > /dev/null 2>&1 && fail 舊容器應該連不上
expect updated 已更新 'deploy - -'
serving "$(v 4)" "$(v b)"
say '更新時段不換後端'
sed -i 's/^WINDOW = .*/WINDOW = (0, 1440, 1440)/' "$program"
expect not_changed 更新時段 "deploy $(v 3) -"
say '重送退回不會退兩次'
expect updated 已換回 "rollback $(v 4) $(v b)"
expect not_changed 和你看到的不同 "rollback $(v 4) $(v b)"
say '映像只留目前與上一版'
(( $(docker image ls -q ghcr.io/ruan6047/cpbl-api | wc -l) <= 2 )) || fail "$(docker image ls)"

say '主站移除 CPBL 後，主站部署碰不到 CPBL'
before=$(started api; started live_worker; started web)
cp "$SITE/without-cpbl.yml" "$SITE/docker-compose.prod.yml"
site_compose up -d --remove-orphans
[[ $(started api; started live_worker; started web) == "$before" ]] || fail CPBL 被動到
docker volume inspect personal-website_cpbl_artifacts > /dev/null
say '這時要退回主站舊版，會在動手前拒絕'
api_at=$(started api)
echo '{"legacy": true, "api": null, "web": null}' > /opt/cpbl/previous.json
expect not_changed 沒有退路 "rollback $(now .api) $(now .web)"
[[ $(started api) == "$api_at" ]] || fail 動到容器
if grep -rqE 'p-example|p2-example|r-example|tok-example' /opt/cpbl/*.log* /opt/cpbl/*.json; then fail 紀錄裡有密碼; fi
echo 全部通過
