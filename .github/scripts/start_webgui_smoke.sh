#!/usr/bin/env bash
# Only for GitHub's disposable PostgreSQL service and synthetic music.
set -euo pipefail
image=$1
name=$2
root="${RUNNER_TEMP:?}/webgui-smoke/v4_common"
music="${RUNNER_TEMP}/webgui-smoke/music"
mkdir -p "$root" "$music"
mounts=(--user "$(id -u):$(id -g)" -v "$root:/v4_common" -v "$music:/music")
docker run --rm "${mounts[@]}" "$image" python -m webgui.setup --root /v4_common --music /music --side 64
printf '%s' 'splined_ci_only' > "$root/_credentials/webgui/postgres.secret"
docker run -d --name "$name" --network host "${mounts[@]}" \
  -e SPLINED_PG_HOST=127.0.0.1 -e SPLINED_WEB_TOKEN="${SPLINED_WEB_TOKEN:?}" "$image"
