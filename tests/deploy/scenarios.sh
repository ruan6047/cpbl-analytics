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
RUN printf '#!/bin/sh\nexec sleep infinity\n' > /app/.venv/bin/cpbl-live-worker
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
release c "RUN printf 'ALTER TABLE cpbl.team_dim ADD COLUMN IF NOT EXISTS note512 text;\nUPDATE cpbl.team_dim SET note512 = 1;' > migrations/900_note.sql"
release d "RUN printf 'ALTER TABLE cpbl.team_dim ADD COLUMN IF NOT EXISTS bad512 text;\nSELECT 1/0;' > migrations/901_bad.sql"
release e "RUN echo 'raise SystemExit(1)' > /app/.venv/lib/python3.12/site-packages/cpbl/api/main.py"
release f "RUN touch /tmp/bad"

site_compose up -d --wait db
site_compose up -d
docker exec prod_cpbl_api python -c 'from cpbl.db import migrate; migrate()' > /dev/null
sql() { docker exec prod_pg psql -U u -d "${2:-site}" -Atc "$1"; }
[[ $(sql 'SELECT count(*) > 0 FROM cpbl.team_dim') == t ]] || fail 測試資料庫沒有資料

# ---- 安裝：真的 install.sh、真的 sshd、假的 gh ----
say '安裝'
ssh-keygen -A > /dev/null
ssh-keygen -q -t ed25519 -N '' -C owner -f /root/.ssh/id_ed25519
cp /root/.ssh/id_ed25519.pub /root/.ssh/authorized_keys
sed -i 's/^#*PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config
/usr/sbin/sshd -E /var/log/sshd.log
ssh -o StrictHostKeyChecking=accept-new root@localhost true
mkdir -p /site/infra/scripts /secrets
echo 'VPS_HOST="${VPS_HOST:-root@localhost}"' > /site/infra/scripts/sync-to-prod.sh
cat > /usr/local/bin/gh << 'GH'
#!/bin/sh
[ "$1" = auth ] || cat > "/secrets/$3"
GH
chmod +x /usr/local/bin/gh
before=$(docker ps -q | sort)
bash /repo/ops/deploy/install.sh /site
bash /repo/ops/deploy/install.sh /site > /dev/null  # 重跑
[[ $(docker ps -q | sort) == "$before" ]] || fail 安裝動到容器
[[ $(grep -c 'cpbl-deploy$' /root/.ssh/authorized_keys) == 1 && $(grep -c owner /root/.ssh/authorized_keys) == 1 ]] || fail 金鑰檔不對
if bash /repo/ops/deploy/install.sh /nowhere > /tmp/out 2>&1; then fail 應該失敗; fi
grep -q '停在「檢查這台電腦」' /tmp/out || fail "$(cat /tmp/out)"

# 之後一律像 GitHub 那樣，用三個 secrets 連線
cp /secrets/CPBL_DEPLOY_KEY /root/.ssh/cpbl_deploy_key
cp /secrets/CPBL_DEPLOY_KNOWN_HOSTS /root/.ssh/cpbl_deploy_known_hosts
chmod 600 /root/.ssh/cpbl_deploy_key
program=/usr/local/sbin/cpbl-deploy
# 縮短等待，並讓演練不受現在幾點影響。
sed -i 's/^WINDOW = .*/WINDOW = (0, 0, 0)/; s/^LOCK_WAIT = .*/LOCK_WAIT = 3/; s/"cpbl-live-worker": 150/"cpbl-live-worker": 25/' "$program"
host() { ssh -F /secrets/CPBL_DEPLOY_SSH_CONFIG cpbl-host "$@"; }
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
  [[ ! -e $LOCK || $2 == vps-season-daily ]] || fail 寫入鎖沒放
  lock_free || fail 部署鎖沒放
}
serving() {  # serving <後端版本> <網頁版本>：從 nginx 讀
  [[ $(through_nginx /api/info | jq -r .version) == "$1" ]] || fail "後端不是 $1"
  if [[ $2 != - ]]; then [[ $(through_nginx /version.txt) == "$2" ]] || fail "前端不是 $2"; fi
  [[ $(docker exec prod_nginx curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/) == 200 ]] || fail 首頁不正常
}

say '主站部署中就不動'
(cd "$SITE"; exec 9< .; flock -w 600 9; sleep 4) &
sleep 1
[[ $(now .busy) == true ]] || fail 應為忙碌
busy=$(host "deploy $(v a) $(v a)" <<< tok-example || true)
grep -q '主站或 CPBL 正在部署' <<< "$busy" || fail "$busy"
wait $!

say '第一次切換'
expect updated 已更新 "deploy $(v a) $(v a)"
serving "$(v a)" "$(v a)"
[[ -s /opt/cpbl/legacy-logs/prod_cpbl_api.log ]] || fail 沒存舊紀錄
for name in api live-worker web; do
  docker inspect -f '{{json .NetworkSettings.Networks}}' "prod_cpbl_${name//-/_}" \
    | jq -e ".[].Aliases | index(\"cpbl-$name\") != null" > /dev/null || fail "別名 cpbl-$name"
done

say '換回主站舊版，再切換一次'
expect updated 已換回 "rollback $(v a) $(v a)"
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

say '改資料庫：先備份再套用'
expect updated 已更新 "deploy $(v c) - 900_note.sql"
[[ $(sql "SELECT count(*) FROM information_schema.columns WHERE column_name = 'note512'") == 1 ]] || fail 沒套用
sql 'CREATE DATABASE restored' > /dev/null
for part in structure data; do
  only=(); if [[ $part == data ]]; then only=(--data-only); fi
  docker exec -i prod_pg pg_restore -U u -d restored --exit-on-error "${only[@]}" < /opt/cpbl/backups/*/"$part.dump"
done
[[ $(sql 'SELECT md5(string_agg(t::text, chr(10) ORDER BY t::text)) FROM (SELECT team_code FROM cpbl.team_dim) t' restored) \
  == "$(sql 'SELECT md5(string_agg(t::text, chr(10) ORDER BY t::text)) FROM (SELECT team_code FROM cpbl.team_dim) t')" ]] || fail 還原內容不同
[[ $(sql "SELECT count(*) FROM information_schema.columns WHERE column_name = 'note512'" restored) == 0 ]] || fail 備份不是改之前的

say '改資料庫失敗：資料庫與網站都不變'
api_at=$(started api)
expect not_changed 'migration 失敗' "deploy $(v d) - 901_bad.sql"
[[ $(started api) == "$api_at" ]] || fail 後端被重建
[[ $(sql "SELECT count(*) FROM information_schema.columns WHERE column_name = 'bad512'") == 0 ]] || fail 資料庫被改到

say '新版後端起不來：自動換回'
expect rolled_back 已自動換回 "deploy $(v e) $(v b)"
serving "$(v c)" "$(v a)"
say '新版賽中更新程式不正常：自動換回'
expect rolled_back 已自動換回 "deploy $(v f) -"
serving "$(v c)" "$(v a)"
say '賽中更新程式原本就不正常：照換並提醒'
docker exec prod_cpbl_live_worker touch /tmp/bad
docker restart -t 0 prod_cpbl_live_worker > /dev/null
[[ $(now '.health["cpbl-live-worker"]') != healthy ]] || fail 應該不正常
expect updated 換版前就不正常 "deploy $(v b) -"

say '別人的寫入鎖：等不到就停，不刪別人的鎖'
mkdir -m 700 "$LOCK"
echo -n com.cpbl.vps-season-daily > "$LOCK/kind"
expect not_changed vps-season-daily "deploy $(v a) -"
[[ -e $LOCK ]] || fail 刪了別人的鎖
say '只換網頁時不受寫入鎖影響'
host "deploy - $(v b)" <<< tok-example | tail -1 | jq -e '.status == "updated"' > /dev/null || fail 應該可以換
rm /var/lib/cpbl393-runtime/locks/refresh.lock/kind
rmdir /var/lib/cpbl393-runtime/locks/refresh.lock
say '上次重開機留下的自己的鎖：自動清掉'
mkdir "$LOCK"
echo -n cpbl-deploy > "$LOCK/kind"
expect updated 已更新 "deploy $(v a) -"
say '容器裡有工作在跑'
docker exec -d prod_cpbl_api sh -c 'sleep 15; true cpbl-build-championships'
expect not_changed cpbl-build-championships "deploy $(v b) -"
say '更新時段不換後端'
sed -i 's/^WINDOW = .*/WINDOW = (0, 1440, 1440)/' "$program"
expect not_changed 更新時段 "deploy $(v b) -"
say '重送退回不會退兩次'
while [[ $(docker top prod_cpbl_api -eo pid,args) == *championships* ]]; do sleep 1; done
expect updated 已換回 "rollback $(v a) $(v b)"
expect not_changed 和你看到的不同 "rollback $(v a) $(v b)"
say '映像只留目前與上一版'
(( $(docker image ls -q ghcr.io/ruan6047/cpbl-api | wc -l) <= 2 )) || fail "$(docker image ls)"

say '主站移除 CPBL 後，主站部署碰不到 CPBL'
api_at=$(started api) web_at=$(started web)
cp "$SITE/without-cpbl.yml" "$SITE/docker-compose.prod.yml"
site_compose up -d --remove-orphans
[[ $(started api)$(started web) == "$api_at$web_at" ]] || fail CPBL 被動到
docker volume inspect personal-website_cpbl_artifacts > /dev/null
say '這時要退回主站舊版，會在動手前拒絕'
echo '{"legacy": true, "api": null, "web": null}' > /opt/cpbl/previous.json
expect not_changed 沒有退路 "rollback $(now .api) $(now .web)"
[[ $(started api) == "$api_at" ]] || fail 動到容器
if grep -rqE 'p-example|r-example|tok-example' /opt/cpbl/*.log* /opt/cpbl/*.json; then fail 紀錄裡有密碼; fi
echo 全部通過
