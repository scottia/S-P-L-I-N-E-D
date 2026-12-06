# Selective migration to v2_common

[AGENTS.md](../AGENTS.md), [POLICY-REGISTER.md](POLICY-REGISTER.md), [POLICY-INDEX.md](POLICY-INDEX.md), and [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) govern the affected storage and workflow boundaries. See [Storage Architecture v2](storage-architecture-v2.md) for the full tree and [catalog authority](catalog-authority.md) for LIFE-008 and WEB-LIFE-008.

## Prepare the plan

Start from the [plan template](../build/WEBGui/docker/storage-v2-plan.example.toml). Use the active Windows Config v5 and its former executable or state root. Use the active WebGUI Config v5 and the resolved host bind mounts from the original Compose service. Optional compose_config and compose_service fields accept a local, privately stored JSON rendering from docker compose config --format json. Use explicit mounts entries for server paths translated to a Windows share and for named-volume host mappings. Compose JSON may contain credentials. Keep it outside the repository.

Review the exact credential and active policy filenames for each client. Include a Windows local media-state policy only when it is the approved local authority. PostgreSQL policy revisions move with PostgreSQL. Include a COMP policy file only if its current client-side delivery requires it. Review prior inventory entries for retained artwork, user-managed backups, samples, diagnostic exports, logs and reconciliation snapshots. List each retained file and its purpose. Select each reconciliation snapshot database by its original filename. The tool validates and retains its published .snapshot.json provenance as part of the same mapping. Map standalone owner-retained SQLite restore files to `sqlite_backups` for an integrity check and a byte-for-byte copy. A COMP repair image mapping may name its retained `diagnostic_log`, which the manifest then requires for that image. Resolve ambiguous recovery files explicitly in the plan before applying.

WebGUI migration uses a direct logical stream into an independently initialized PostgreSQL cluster and distinct database name. Use the same major PostgreSQL version, compatible locale and encoding, required extensions, and matching owner roles and role privileges. The migration operator needs read access to the source tables, pg_control_system and role dependencies, and restore access on the destination. Provision the destination roles, passwords and membership using your existing PostgreSQL administration process. Supply the migration endpoints privately in SPLINED_MIGRATION_SOURCE_PG and SPLINED_MIGRATION_TARGET_PG. Use explicit host, port, database and user. Prefer a local PostgreSQL password file or your existing secret tooling. Use compatible pg_dump and psql tools on PATH.

## Dry run and review

The [recorded fixture manifest](storage-v2-fixture-manifest.example.json) and [apply results](storage-v2-fixture-results.example.json) show the allowlist, excluded files and safe rerun for a disposable Windows migration. The paths in the example identify fixtures.

From the repository root, use a Python environment with the WebGUI dependencies installed. PowerShell 7 preserves the UTF-8 stdout bytes in this example.

```powershell

$env:PYTHONPATH = (Resolve-Path build/WEBGui).Path
python -B -m webgui.storage_migration --plan C:\OwnerReview\storage-v2-plan.toml > C:\OwnerReview\storage-v2-reviewed.json
Get-FileHash -Algorithm SHA256 C:\OwnerReview\storage-v2-reviewed.json
```

Review every COPY, REINITIALIZE and EXCLUDE entry and destination conflict. The manifest includes file fingerprints and database evidence. With a nonempty SQLite WAL, the dry run records the exact engine files and defers SQLite row checks to apply. It neither opens the source SQLite for journal recovery nor creates a destination. PostgreSQL inspection uses read-only connections. The owner can rerun the inventory after stopping writers if the reviewed source changes.

If the evaluation cluster will be provisioned after review, set `unprovisioned_target = true` and `target_endpoint = "host:port"` under `[postgres]` alongside the distinct `target_database`. Dry run records the proposed endpoint and reviews the source without contacting or initializing the destination. Once the isolated cluster is online, get its system identifier directly from the intended PostgreSQL service by running `SELECT system_identifier FROM pg_control_system();`. Pass that value to apply with `--target-postgres-system-id`. Apply verifies the identifier, reviewed endpoint and database, isolation from the source, roles, extensions and destination state before copying.

## Quiesce writers and authorize apply

1. Close Windows on every host that can write to the catalog or queue. Wait for Embedding Center, scan, COMP, scheduled backups and reconciliation work to stop.
2. Stop the original WebGUI and other PostgreSQL writers manually. Leave the PostgreSQL source available for read-only logical export. Keep the destination PostgreSQL online and isolated. Leave evaluation WebGUI and Windows clients stopped.
3. Confirm that the target SMB path passed the disposable native queue verification below. Review the manifest again if a source checksum or database record changed.
4. Run apply with the SHA-256 you reviewed. Include the network flag only for verified target network storage.

```powershell

$reviewed = '<the SHA-256 from the reviewed manifest>'
python -B -m webgui.storage_migration --apply C:\OwnerReview\storage-v2-reviewed.json --reviewed-sha256 $reviewed --writers-quiesced --target-network-storage-verified
```

Apply checks the whole reviewed allowlist before copying. Differing or unmapped destination data blocks copying. SQLite's backup API publishes consistent destination databases. When source engine inputs include committed WAL, SQLite reads an isolated work copy and validates all committed rows before publication. Source database and journal files remain intact. Only the destination database files enter v2_common. PostgreSQL restores directly into one transaction with no retained dump. Pending WebGUI jobs bring only their referenced, digest-verified staged artwork. Recovery images and markers stay together. The tool publishes configuration last and leaves an incomplete-migration marker if publication is interrupted. Keep both clients stopped until apply reports complete. With unchanged sources, rerun using the same reviewed manifest.

## Disposable Windows queue verification

Use a new empty test directory on the same server filesystem and via the same SMB share, credentials, access path and host arrangement planned for the real queue. Repeat using the mapped path and the corresponding UNC path when both are supported.

```powershell

Set-Location build/Windows
$env:SPLINED_QUEUE_FIXTURE_PARENT = 'X:\your-disposable-queue-test-folder'
cargo test --locked --lib embed_queue::tests::verified_queue_journal_lock_contention_and_process_recovery -- --exact --nocapture
$env:SPLINED_QUEUE_FIXTURE_PARENT = '\\server\share\your-disposable-queue-test-folder'
cargo test --locked --lib embed_queue::tests::verified_queue_journal_lock_contention_and_process_recovery -- --exact --nocapture
Remove-Item Env:SPLINED_QUEUE_FIXTURE_PARENT
```

The test opens the queue via the normal Windows code, checks effective DELETE journal mode, exercises competing claims and worker locks, exits a child process with an uncommitted write, then verifies the original payload and restart state. For deployments using more than one Windows host, verify server-side lock exclusion and committed-write durability with both hosts, including a client interruption and reconnect. Rollback journaling alone cannot establish that a server's SMB locking or durable write implementation is safe. Stop if those checks fail or cannot be performed. Once verified, enable the Windows network queue for the evaluation process with SPLINED_QUEUE_NETWORK_VERIFIED=1.

## Workflow 20

Use the Draft PR number and an owner-selected evaluation version in Workflow 20. Select PR Evaluation and the Windows and WebGUI targets. Use the evaluation Compose and the isolated Windows configuration before allowing media writes. [WebGUI evaluation instructions](webgui-docker-deployment.md).
