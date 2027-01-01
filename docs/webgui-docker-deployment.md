# WebGUI Docker deployment

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Source index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## WebGUI 4.0.6

Verify the [published revision and image](release-management-v4.md#recorded-406-lineage)
before deployment. [Workflow 20](release-management-v4.md#workflow-20) is
owner-controlled evaluation. The [Compose example](../build/WEBGui/compose.yaml)
names a local candidate image. That name alone cannot identify an official
release. The [Dockerfile](../build/WEBGui/Dockerfile) uses `build/WEBGui/`
as its context. Copying WebGUI defaults into an image does not establish
runtime loading of repository contracts.

For a new installation, use [Setup](../build/WEBGui/webgui/setup.py) with
a fresh [v4 root](storage-architecture-v4.md) and the intended media mapping.
The supplied stack uses PostgreSQL 16, database `splined_v4`, a private
database secret and separate media and persistent mounts. Preserve the
existing configuration on upgrades. Never reinitialize a populated store.
See [catalog authority](catalog-authority.md) for `WEB-LIFE-008`, `LIFE-008`
and `SAFE-001`. A Windows SQLite snapshot has no role in WebGUI startup.

## Historical WebGUI validation from PR #520

The RC.23 instructions below record that evaluation environment only.

[Workflow 21 RC.23](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/51756752413)
uses [build/WEBGui](../build/WEBGui/) as its Docker context. The supplied
[Compose stack](../build/WEBGui/compose.yaml) uses the local candidate tag
`dev-splined-v4:candidate` and a dedicated PostgreSQL service.

Keep the validated image and its ZIP for comparison. For a separate validation
deployment use a different Compose project, port, image tag and empty
`v4_common` directory. Set `SPLINED_MUSIC` to a test music directory,
`SPLINED_UID` and `SPLINED_GID` to the directory owner's IDs and
`SPLINED_WEB_TOKEN` to a private administrator setup token.
On first installation mount the empty directory at `/v4_common` and
run `python -m webgui.setup --root /v4_common --music /music` in the
image as that user before starting Compose. Setup creates the database
secret. Skip initialization on an existing RC.23 installation.

The default address is `http://127.0.0.1:9757/` on the Docker host.
A single-service installation using an existing PostgreSQL server
requires `PGDATABASE=splined_dev4`. Keep the v3 database, credentials,
snapshots and `v2_common` separate. Pin v3 deployments to their known
working image before publishing a new `latest`.

## V3 reference

The instructions and evidence below apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [catalog authority](catalog-authority.md), `LIFE-002`, `LIFE-008..009`, and `WEB-LIFE-008..009`; deployment does not establish a second catalog authority.

This is the deployment-source reference for the two-target `/main` layout;
it does not independently certify runtime migration or shared policy parity.

## Files

- [Compose](../build/WEBGui/compose.yaml)
- [Existing splined-dev service with v2 paths](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/compose.splined-dev.yaml)
- [Environment template](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/.env.example)
- [Config v5 example](../build/WEBGui/webgui/config.example.toml)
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
