#!/usr/bin/env bash
# Use the promoted v4 subtree for both the archive and the container.
set -euo pipefail
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
test "$(python .github/scripts/v4_preview.py)" = "$VERSION"
repo="$PWD"
out="$repo/out"
mkdir -p "$out"
work=$(mktemp -d "$RUNNER_TEMP/splined-v4.XXXXXXXX")
archive="$out/splined-webgui-$VERSION.tar.gz"
git archive "$GITHUB_SHA:v4" -- build/WEBGui build/navidrome_export.py build/navidrome_inventory.py docs |
  gzip -n > "$archive"
tar -xzf "$archive" -C "$work"
cd "$work/build/WEBGui"
image="ghcr.io/scottia/splined:v$VERSION"
docker build --build-arg SOURCE_COMMIT="$GITHUB_SHA" \
  --label "org.opencontainers.image.version=$VERSION" \
  --label "org.opencontainers.image.source=https://github.com/$GITHUB_REPOSITORY" \
  --tag "$image" .
id=$(docker image inspect --format '{{.Id}}' "$image")
test "$(docker image inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$id")" = "$GITHUB_SHA"
export SPLINED_WEB_TOKEN SPLINED_UID SPLINED_GID
SPLINED_WEB_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export SPLINED_MUSIC="$work/music" MEDIADIR3="$work/music" SPLINEDEV4_PORT=9757
SPLINED_UID="$(id -u)"
SPLINED_GID="$(id -g)"
export PYTHONPATH="$PWD:$PWD/tests"
python -c 'from test_clients import fixture, Path, os; fixture(Path(os.environ["MEDIADIR3"]))'
mkdir v4_common
docker run --rm --user "$SPLINED_UID:$SPLINED_GID" -v "$PWD/v4_common:/v4_common" \
  "$id" python -m webgui.setup --root /v4_common --music /music --side 64
compose=(docker compose --project-name splined-v4-smoke -f compose.yaml)
cleanup() { "${compose[@]}" down --volumes; }
trap cleanup EXIT
"${compose[@]}" config -q
"${compose[@]}" up -d --no-build
test "$id" = "$(docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q splined-v4)")"
python "$repo/v4/.github/scripts/smoke_webgui.py"
if [[ "$GITHUB_EVENT_NAME" == workflow_dispatch ]]; then
  docker save "$image" | gzip -n > "$out/image.tar.gz"
  echo "image_id=$id" >> "$GITHUB_OUTPUT"
fi
