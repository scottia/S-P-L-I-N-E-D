#!/bin/bash
set -eu
# The image changes to the postgres user during initialization. Read the private
# file before that change. Never initialize or start another installation's data.
export SPLINED_PASSWORD="$(cat /run/postgres.secret)"
test -n "$SPLINED_PASSWORD"
marker="$(sha256sum /run/postgres.secret | cut -d ' ' -f 1)"
if [ -e "$PGDATA/PG_VERSION" ]; then
  test "$(cat "$PGDATA/.splined-v4")" = "$marker" || exit 1
elif [ -n "$(ls -A "$PGDATA")" ]; then
  echo 'Expected an empty data directory' >&2
  exit 1
fi
export POSTGRES_PASSWORD="$(head -c 48 /dev/urandom | base64)"
export SPLINED_MARKER="$marker"
exec docker-entrypoint.sh postgres
