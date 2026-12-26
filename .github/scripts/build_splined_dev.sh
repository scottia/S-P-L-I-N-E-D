#!/usr/bin/env bash
set -euo pipefail
# Build the same files for manual candidates and automatic validation.
export DOWNLOADSDIR="$RUNNER_TEMP/downloads"
source_dir="$DOWNLOADSDIR/scripts/splined/_splined_dev"
root="$PWD"
assets="$root/webgui-evaluation/release-assets"
mkdir -p "$source_dir" "$assets"
git archive "$SOURCE_COMMIT" -- build/WEBGui build/navidrome_export.py build/navidrome_inventory.py docs |
  gzip -n > "$assets/splined-webgui-python.tar.gz"
tar -xzf "$assets/splined-webgui-python.tar.gz" -C "$source_dir"
docker build --build-arg SOURCE_COMMIT="$SOURCE_COMMIT" -t "$WEBGUI_IMAGE" "$source_dir/build/WEBGui"
image=$(docker image inspect --format '{{.Id}}' "$WEBGUI_IMAGE")
test "$SOURCE_COMMIT" = "$(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$image")"
docker save "$WEBGUI_IMAGE" | gzip -n > "$assets/splined-webgui-container-image.tar.gz"
echo "BUILT_IMAGE=$image" >> "$GITHUB_ENV"
