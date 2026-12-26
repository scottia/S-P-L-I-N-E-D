#!/usr/bin/env bash
# Only for GitHub's disposable PostgreSQL service and synthetic music.
set -euo pipefail
image=$1
name=$2
root="${RUNNER_TEMP:?}/webgui-smoke/v4_common"
music="${RUNNER_TEMP}/webgui-smoke/music"
mkdir -p "$root" "$music"
# Resolve production Compose with synthetic values only. No pull or deployment.
DOWNLOADSDIR="$RUNNER_TEMP" SPLINED_V4_ROOT="$root" MEDIADIR3="$music" \
  SPLINED_POSTGRES_USER=splined_v4 SPLINED_POSTGRESQL_PASSWORD=splined_ci_only \
  docker compose -f build/WEBGui/compose.yaml --profile media config --quiet
# Exercise first start with the production bind layout and existing login.
mounts=(-v "$music:/music")
for dir in _cache _config/webgui _credentials/webgui _shared _backups/config/webgui \
           _backups/db_backups/postgres _logs/postgres _logs/history/postgres; do
  mounts+=(-v "$root/$dir:/splined/v4_common/$dir")
done
docker run -d --name "$name" --network host "${mounts[@]}" \
  --user 0:0 --security-opt no-new-privileges:true \
  -e SPLINED_UID="$(id -u)" -e SPLINED_GID="$(id -g)" \
  -e PGHOST=127.0.0.1 -e PGDATABASE=splined_v4 -e PGUSER=splined_v4 \
  -e PGPASSWORD=splined_ci_only -e SPLINED_WEB_TOKEN="${SPLINED_WEB_TOKEN:?}" "$image"
for attempt in {1..30}; do
  if curl --fail --silent http://127.0.0.1:8080/api/health >/dev/null; then break; fi
  sleep 1
done
curl --fail --silent http://127.0.0.1:8080/api/health >/dev/null
test -s "$root/_config/webgui/config.toml"
test ! -e "$root/_credentials/webgui/postgres.secret"
docker exec "$name" python -c 'import os; assert os.stat("/proc/1").st_uid == int(os.environ["SPLINED_UID"]) != 0'
# The calling job verifies readiness and the original installation after restart.
docker restart "$name" >/dev/null
