#!/usr/bin/env bash
# Only for GitHub's disposable PostgreSQL service and synthetic music.
set -euo pipefail
image=$1
name=$2
root="${RUNNER_TEMP:?}/webgui-smoke/v4_common"
music="${RUNNER_TEMP}/webgui-smoke/music"
mkdir -p "$root" "$music"
runtime=(--user "$(id -u):$(id -g)" --network host
  -v "$root:/splined/v4_common" -v "$music:/music"
  -e SPLINED_STORAGE_ROOT=/splined/v4_common -e SPLINED_WEB_TOKEN="${SPLINED_WEB_TOKEN:?}"
  -e PGHOST=127.0.0.1 -e PGUSER=splined_v4 -e PGDATABASE=splined_dev4 -e PGPASSWORD=splined_ci_only)
# Seed only the disposable CI database. The image must reopen that installation
# with its original owner and no postgres.secret or separate database service.
docker run --rm -i "${runtime[@]}" "$image" python - <<'PY'
from webgui import database
from webgui.setup import settings, setup
from webgui.storage import installation_storage

storage = installation_storage()
setup(storage.root, "/music", "Compilations", 64, external_postgres=True)
database.prepare_dev_database()
with database.connect(storage) as db:
    database.initialize(db, settings(storage)["installation"])
PY
docker run -d --name "$name" "${runtime[@]}" "$image"
