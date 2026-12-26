#!/usr/bin/env bash
# Invoked only by the write-scoped final job of Workflow 04.
set -euo pipefail
test "$GITHUB_EVENT_NAME" = workflow_dispatch
test "$GITHUB_REPOSITORY" = scottia/S-P-L-I-N-E-D
test "$GITHUB_SHA" = "$(git rev-parse HEAD)"
test "$VERSION" = "$(python3 .github/scripts/v4_preview.py --publish)"
api="repos/$GITHUB_REPOSITORY"
stable=$(gh api "$api/releases/latest" --jq .tag_name)
[[ "$stable" =~ ^v?3\. ]]
image=ghcr.io/scottia/splined
pin="$image:v$VERSION"
zip="splined-windows-x64-$VERSION.zip"
archive="splined-webgui-$VERSION.tar.gz"
notes="$PWD/release/v4-preview.md"
cd out
unzip -t "$zip"
tar -tzf "$archive" build/WEBGui/compose.yaml
docker load -i image.tar.gz
test "$(docker image inspect -f '{{.Id}}' "$pin")" = "$IMAGE_ID"
test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$pin")" = "$GITHUB_SHA"
test "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.version"}}' "$pin")" = "$VERSION"
printf '%s' "$GH_TOKEN" | docker login ghcr.io -u "$GITHUB_ACTOR" --password-stdin
# A network or permission error is not evidence that the version is free.
if docker buildx imagetools inspect "$pin" >registry.log 2>&1; then
  echo "Release image already exists at $pin" >&2
  exit 1
fi
grep -Eiq '(manifest unknown|: not found|404 Not Found)' registry.log || { cat registry.log; exit 1; }
test "$(gh api "$api/git/ref/heads/main" --jq .object.sha)" = "$GITHUB_SHA"
# Atomic creation refuses an occupied tag. No branch update or tag replacement.
gh api -X POST "$api/git/refs" -f "ref=refs/tags/$VERSION" -f "sha=$GITHUB_SHA" --silent
test "$(gh api "$api/git/ref/tags/$VERSION" --jq .object.sha)" = "$GITHUB_SHA"
docker push "$pin"
digest=$(docker buildx imagetools inspect "$pin" --format '{{.Manifest.Digest}}')
[[ "$digest" =~ ^sha256:[a-f0-9]{64}$ ]]
printf 'SPLINED %s\nCommit %s\nImage %s@%s\n' "$VERSION" "$GITHUB_SHA" "$image" "$digest" > BUILD.txt
sha256sum "$zip" "$archive" BUILD.txt > SHA256SUMS.txt
gh release create "$VERSION" "$zip" "$archive" BUILD.txt SHA256SUMS.txt \
  --repo "$GITHUB_REPOSITORY" --verify-tag --prerelease --latest=false \
  --title "SPLINED $VERSION · v4 preview" --notes-file "$notes"
test "$(gh api "$api/releases/tags/$VERSION" --jq .prerelease)" = true
test "$(gh api "$api/releases/latest" --jq .tag_name)" = "$stable"
docker tag "$IMAGE_ID" "$image:v4-preview"
docker push "$image:v4-preview"
test "$(docker buildx imagetools inspect "$image:v4-preview" --format '{{.Manifest.Digest}}')" = "$digest"
cat BUILD.txt SHA256SUMS.txt >> "$GITHUB_STEP_SUMMARY"
