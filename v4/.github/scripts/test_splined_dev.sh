#!/usr/bin/env bash
set -euo pipefail
source .github/scripts/build_splined_dev.sh
export SPLINED_WEB_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export MEDIADIR3="$RUNNER_TEMP/test-music"
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)" SPLINEDEV4_PORT=9757
export SPLINED_STORAGE_ROOT="$DOWNLOADSDIR/0_backups/splined/v4_common"
cd "$source_dir/build/WEBGui"
export PYTHONPATH="$PWD:$PWD/tests"
python -c 'from test_clients import fixture, Path, os; fixture(Path(os.environ["MEDIADIR3"]))'
python -m webgui.setup --root "$SPLINED_STORAGE_ROOT" --music /music --side 64
compose=(docker compose --project-name splined-evaluation --profile media -f compose.splined-dev.yaml)
"${compose[@]}" config -q
cleanup() {
  if [[ "$?" != 0 ]]; then "${compose[@]}" logs --tail=80; fi
  "${compose[@]}" down --volumes
}
trap cleanup EXIT
"${compose[@]}" up -d --no-build
python "$root/.github/scripts/smoke_webgui.py"
running=$(docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q splined-dev-v4)")
test "$running" = "$image"
