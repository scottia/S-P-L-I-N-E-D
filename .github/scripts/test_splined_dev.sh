#!/usr/bin/env bash
set -euo pipefail
export SPLINED_WEB_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export DOWNLOADSDIR="$RUNNER_TEMP/downloads" MEDIADIR3="$RUNNER_TEMP/test-music"
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)" SPLINEDEV4_PORT=9757
export SPLINED_STORAGE_ROOT="$DOWNLOADSDIR/0_backups/splined/v4_common"
source_dir="$DOWNLOADSDIR/scripts/splined/_splined_dev"
root="$PWD"
assets="$root/webgui-evaluation/release-assets"
mkdir -p "$source_dir" "$assets"
git archive "$SOURCE_COMMIT" -- build/WEBGui build/navidrome_export.py build/navidrome_inventory.py docs |
  gzip -n > "$assets/splined-webgui-python.tar.gz"
tar -xzf "$assets/splined-webgui-python.tar.gz" -C "$source_dir"
cd "$source_dir/build/WEBGui"
export PYTHONPATH="$PWD:$PWD/tests"
python -c 'from test_clients import fixture, Path, os; fixture(Path(os.environ["MEDIADIR3"]))'
python -m webgui.setup --root "$SPLINED_STORAGE_ROOT" --music /music --side 64
compose=(docker compose --project-name splined-evaluation --profile media -f compose.splined-dev.yaml)
"${compose[@]}" config -q
docker build --build-arg SOURCE_COMMIT="$SOURCE_COMMIT" -t "$WEBGUI_IMAGE" .
cleanup() {
  if [[ "$?" != 0 ]]; then "${compose[@]}" logs --tail=80; fi
  "${compose[@]}" down --volumes
}
trap cleanup EXIT
"${compose[@]}" up -d --no-build
python "$root/.github/scripts/smoke_webgui.py"
image=$(docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q splined-dev-v4)")
test "$image" = "$(docker image inspect --format '{{.Id}}' "$WEBGUI_IMAGE")"
test "$SOURCE_COMMIT" = "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")"
docker save "$WEBGUI_IMAGE" | gzip -n > "$assets/splined-webgui-container-image.tar.gz"
echo "TESTED_IMAGE=$image" >> "$GITHUB_ENV"
