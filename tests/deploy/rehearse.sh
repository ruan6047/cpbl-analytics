#!/bin/bash
# 部署演練（#512）：在一台拋棄式的「主機」容器裡，用真的映像、真的 docker compose 與真的 install.sh，
# 跑完切換、退回、更新、改資料庫與各種失敗。不連任何真的主機、資料庫或 GitHub。
#   bash tests/deploy/rehearse.sh <後端映像> <網頁映像>
set -euo pipefail
api=$1 web=$2
root=$(cd "$(dirname "$0")/../.." && pwd)
host=cpbl512-rehearse
# 名稱固定；已經有一個在跑時 docker run 會失敗，不會動到它。
docker run -d --privileged --name cpbl512-rehearse --add-host ghcr.io:127.0.0.1 \
  docker:29.4.3-dind --insecure-registry ghcr.io > /dev/null
trap 'docker rm -f -v cpbl512-rehearse > /dev/null 2>&1' EXIT

# Compose 用和正式主機相同的 5.1.3。
docker create --name cpbl512-compose docker/compose-bin:v5.1.3 /none > /dev/null
docker cp -q cpbl512-compose:/docker-compose - | docker cp -q - "$host":/usr/local/libexec/docker/cli-plugins/
docker rm cpbl512-compose > /dev/null
docker exec "$host" apk add -q --upgrade bash python3 openssh openssh-client-default jq flock coreutils curl
for dir in ops/deploy tests/deploy; do
  docker exec "$host" mkdir -p "/repo/$dir"
  docker cp -q "$root/$dir/." "$host:/repo/$dir"
done
until docker exec "$host" docker info > /dev/null 2>&1; do sleep 1; done
base=(postgres:17-alpine redis:7-alpine nginx:alpine registry:2)
for image in "${base[@]}"; do
  docker image inspect "$image" > /dev/null 2>&1 || docker pull -q "$image" > /dev/null
done
docker save "$api" "$web" "${base[@]}" | docker exec -i "$host" docker load -q > /dev/null
docker exec -e API="$api" -e WEB="$web" "$host" bash /repo/tests/deploy/scenarios.sh
