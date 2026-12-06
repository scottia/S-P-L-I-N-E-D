# WebGUI Docker deployment

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [catalog authority](catalog-authority.md), `LIFE-002`, `LIFE-008..009`, and `WEB-LIFE-008..009`; deployment does not establish a second catalog authority.

## Deployment files

- [Compose installation example](../build/WEBGui/docker/compose.yaml)
- [Isolated evaluation Compose](../build/WEBGui/docker/compose.evaluation.yaml)
- [Optional Navidrome mount](../build/WEBGui/docker/compose.evaluation.navidrome.yaml)
- [Disposable write-media overlay](../build/WEBGui/docker/compose.evaluation.fixture-write.yaml)
- [Config v5 example](../build/WEBGui/docker/config.example.toml)
- [Storage Architecture v2](storage-architecture-v2.md)
- [Owner-controlled migration](storage-v2-migration.md)

Compose builds from the repository root. Each application mount targets a purpose under /splined/v2_common. The SQLite reconciliation snapshot directory is read-only. The WebGUI service has no Windows config, credentials, live catalog, Windows queue database, or PGDATA mount. It can atomically replace the two retry files in its scoped PostgreSQL coordination directory.

Keep the actual PostgreSQL data directory on server-compatible storage outside the host directory mounted into WebGUI for coordination. Use a separate physical backing path such as /server-local/splined/v2_common/_db/postgres/data. The evaluation Compose masks the logical data child inside WebGUI. Configure your real music-library mount separately.

## Independent Workflow 20 evaluation

Use a separate environment file saved outside the repository. Configure SPLINED_EVAL_ROOT, SPLINED_EVAL_PGDATA, SPLINED_EVAL_MUSIC_DIRECTORY, SPLINED_EVAL_POSTGRES_PASSWORD and SPLINED_EVAL_WEB_TOKEN. Use a distinct WebGUI port and the deployment's time zone. The evaluation Compose uses port 8081 and local PostgreSQL port 55432 by default. Use an SSH tunnel when the migration workstation reaches the PostgreSQL evaluation port on another host.

Prepare only the bind-mount directories named in the selected Compose files. WebGUI's managed directories require write access for UID 1000. The snapshot mount may remain read-only. Set the intended TOML preferences in _config/webgui/config.toml. If using a migrated destination, leave that file to the reviewed migration. Keep the evaluation WebGUI service stopped during apply.

Verify the host mount boundary before starting PostgreSQL. Both paths must be real absolute directories on their intended filesystem.

```sh

root=$(realpath -e "$SPLINED_EVAL_ROOT")
pgdata=$(realpath -e "$SPLINED_EVAL_PGDATA")
outboxes=$(realpath -e "$root/_db/postgres")
case "$pgdata/" in
  "$outboxes/"*) printf '%s\n' 'PGDATA must be outside the WebGUI coordination mount'; exit 1 ;;
esac
docker compose --env-file /private/splined-evaluation.env -f build/WEBGui/docker/compose.evaluation.yaml up -d postgres-evaluation
docker compose --env-file /private/splined-evaluation.env -f build/WEBGui/docker/compose.evaluation.yaml exec -T postgres-evaluation \
  sh -c 'psql -X -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT system_identifier FROM pg_control_system()"'
```

Record the system identifier from the isolated service as SPLINED_EVAL_PG_SYSTEM_ID in the private environment file. Confirm a distinct identifier from production. Start WebGUI only after any intended fixture or owner-controlled migration has finished.

```sh

docker compose --env-file /private/splined-evaluation.env -f build/WEBGui/docker/compose.evaluation.yaml up -d --build webgui-evaluation
```

Before migrations or workers, the evaluation WebGUI checks the effective PostgreSQL host, database, and server system identifier. Deployment connection environment values take precedence over saved connection settings. Unexpected URL or libpq target overrides fail closed. Keep Windows evaluation coordination off unless explicitly testing against that isolated evaluation PostgreSQL target with separate credentials.

The base evaluation mounts the real music library read-only. For write regressions, set SPLINED_EVAL_DISPOSABLE_MEDIA to an isolated media fixture tree and add compose.evaluation.fixture-write.yaml as the second Compose file. Stop any other writers to that fixture scope. Add the Navidrome overlay only for evaluation with WebGUI Navidrome credentials.

For a normal installation, use the [installation Compose file](../build/WEBGui/docker/compose.yaml) with its separate environment template and the same host mount boundary. Coordinate changes to an existing owner deployment through the reviewed storage migration.
