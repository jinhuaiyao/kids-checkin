#!/bin/sh
# 更新代码后重建所有实例：默认实例（.env）+ instances/ 目录下的每个 <名字>.env
# 新增实例：cp instances/example.env.sample instances/<名字>.env，改端口，再运行本脚本（详见 docs/DEPLOY.md）
set -e
cd "$(dirname "$0")/.."
docker compose up -d --build
for f in instances/*.env; do
  [ -e "$f" ] || continue
  name=$(basename "$f" .env)
  echo "== 实例 $name"
  docker compose -p "kids-checkin-$name" --env-file "$f" up -d --build
done
docker image prune -f >/dev/null
