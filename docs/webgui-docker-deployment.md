# WebGUI Docker deployment

## V4 requirements under review on `dev-v4`

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Stage 2 requires [new service mounts](storage-architecture-v4.md).
Use isolated `/v4_common` resources, a fresh private PostgreSQL deployment
and a separate mapped media root. Check permissions and persistence in
both Compose variants. Remove snapshot binds, outboxes, legacy paths and
Windows connection assumptions. Never attach a previous data volume.
[Stage 8](splined-v4-design.md#stage-8--client-builds-and-testing) requires
fresh and restarted installs.

## V3 reference

The instructions and evidence below apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [catalog authority](catalog-authority.md), `LIFE-002`, `LIFE-008..009`, and `WEB-LIFE-008..009`; deployment does not establish a second catalog authority.

This is the deployment-source reference for the two-target `/main` layout;
it does not independently certify runtime migration or shared policy parity.

## Files

- [Compose](../build/WEBGui/docker/compose.yaml)
- [Existing splined-dev service with v2 paths](../build/WEBGui/docker/compose.splined-dev.yaml)
- [Environment template](../build/WEBGui/docker/.env.example)
- [Config v5 example](../build/WEBGui/docker/config.example.toml)
- [WebGUI Dockerfile](../build/WEBGui/Dockerfile)
- [Shared SQL and behavioral contracts](../schema)
- [Official release build and publication map](build-layout.md)

The Compose file under `build/WEBGui/docker/` resolves its Docker
**build context `../../..` to the repository root**, because the image
requires both `build/WEBGui/webgui/` and the canonical `schema/`.
The root `.dockerignore` allows only the required build inputs.

For a local, deliberate installation, copy `.env.example` to an untracked
`.env`, populate secrets and the host music path, then run from the
**repository root**:

```sh
docker compose --env-file build/WEBGui/docker/.env -f build/WEBGui/docker/compose.yaml up --build -d
```

The example starts WebGUI and PostgreSQL. Set
`SPLINED_STORAGE_DIRECTORY` to the host-visible `splined/v2_common`.
Set `SPLINED_POSTGRES_STORAGE_ROOT` to separate server-local backing for
PostgreSQL's `_db/postgres/data`. The filesystem exposed to WebGUI at
`_db/postgres` holds both coordination retry JSON files.
The WebGUI service mounts its credentials, its Settings, and supported shared
paths. SQLite snapshots are read-only and the music library remains a
separate mount. See the [storage layout](storage-architecture-v2.md).
On first launch, **Save Setup** creates `_config/webgui/config.toml` on the
WebGUI configuration mount. Setup accepts an optional portable `.SPL` from
either client.
The supplied `splined-dev` fragment keeps the service, ports, environment,
PostgreSQL connection and build wrapper. Its 14 shipped bind mappings cover
music, the WebGUI settings, credentials and backups, shared resources, logs,
and the PostgreSQL coordination retry files. The read-only SQLite snapshot
bind is one of those 14. A read-only tmpfs masks the physical PostgreSQL data
path inside the WebGUI service.

## Optional live SQLite evidence

If both clients use the same Storage v2 filesystem, the operator can append
this separate directory bind to the existing **WebGUI** service to let
**Apply Library Changes** use the Windows catalog while Windows is closed.
For the standard Compose file substitute its host storage root variable for
the example host prefix.

```yaml
- ${DOWNLOADSDIR}/0_backups/splined/v2_common/_db/sqlite:/splined/v2_common/_db/sqlite:ro
```

Bind the directory so SQLite can see its rollback journal. The live reader
requires a shared SQLite catalog using DELETE journaling on storage with
reliable file locking. The separate snapshot bind remains available for
published evidence and explicit reconciliation. PostgreSQL remains the live
WebGUI catalog. [Apply Library Changes and review](browser-workspace-guide.md#index-maintenance)

The Dockerfile copies the shared schema contracts without introducing
a Docker-specific media-state/COMP policy. Its example configuration
is installed at `/app/build/WEBGui/docker/config.example.toml`,
matching the runtime's source-relative lookup. Windows uses the same
canonical behavioral contracts, but its SQLite catalog is independent.

For deployment, use an owner-reviewed versioned GHCR image and preserve
database/configuration backups. Never commit `.env`, passwords, API
tokens, credentials, or actual machine-specific music paths.

See the [policy register](POLICY-REGISTER.md) and
[validation report](SCHEMA-VALIDATION.md) for approved requirements
versus the remaining cross-client checks.
