# Storage Architecture v4 and Setup


> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

`ART-003..004`, `SAFE-001`, `LIFE-002..003/007..009`, `WEB-LIFE-008`,
`STATE-POLICY-001..004` and `AUDIO-INTEGRITY-001..006` govern this plan.
For 4.0.6 use [first run](installation-first-run.md) and
[catalog authority](catalog-authority.md) for independent stores. The
[original stages](splined-v4-design.md#delivery-stages) record the design
sequence. This page distinguishes installed paths from retirement history.

## Installation boundary

Use a fresh root named `/v4_common`. Resolve the configured absolute host path
ending in `v4_common` on the installation platform. Use only the chosen client's
applicable resources. The directory name `_shared` retains the artwork layout.
It conveys no right to open another installation's database, credentials,
history, policies, queue or decisions.

```text
/v4_common/
    _backups/
    _cache/
    _config/
    _credentials/
    _db/
    _logs/
    _shared/
```

Leave `v2_common` untouched. No probing legacy contents, search for a previous
database, import, copy, migration, path repair or automatic fallback. Require
an unambiguous v4 target before touching storage. Reject conflicting roots,
redirects outside the chosen root and mappings to an old store. Physical
music mounts remain separate. Existing media and artwork may be indexed
and verified afresh in place.

## Registry disposition

The [4.0.6 registry](../build/WEBGui/webgui/storage-paths.json) contains
42 purposes. [Windows storage](../build/Windows/src/storage.rs) delegates
to [review_storage](../build/Windows/src/review_storage.rs), which embeds
the map. [WebGUI storage](../build/WEBGui/webgui/storage.py) reads its
packaged copy. Each installation resolves only applicable paths. A common
naming convention does not connect the stores.

### Original path and retirement inventory

The table compares the v3 names with the intended v4 disposition. Use the
registry above for shipped paths. Six keys in this table have no entry in
the 4.0.6 registry. In addition to `snapshots`, `schema_upgrades` and both
outboxes, the old `queue_postgres` and `queue_sqlite` paths are absent.
Check [current job and queue ownership](POLICY-INDEX.md#catalog-and-discovery-paths)
before interpreting the original plan. Never provision the omitted paths.

| Source key | Existing relative path | V4 disposition |
| --- | --- | --- |
| `config_windows` | `_config/windows` | Local client only. Keep private. |
| `config_webgui` | `_config/webgui` | Local client only. Keep private. |
| `credentials_windows` | `_credentials/windows` | Local client only. Keep private. |
| `credentials_webgui` | `_credentials/webgui` | Local client only. Keep private. |
| `backup_config_windows` | `_backups/config/windows` | Keep applicable local backup organization. Never seed from or restore earlier SPLINED records. |
| `backup_config_webgui` | `_backups/config/webgui` | Keep applicable local backup organization. Never seed from or restore earlier SPLINED records. |
| `backup_postgres` | `_backups/db_backups/postgres` | Keep applicable local backup organization. Never seed from or restore earlier SPLINED records. |
| `backup_sqlite` | `_backups/db_backups/sqlite` | Keep applicable local backup organization. Never seed from or restore earlier SPLINED records. |
| `diagnostics` | `_backups/db_backups/sqlite/diagnostics` | Keep current-install SQLite diagnostics only. Remove legacy schema and SNAP dependencies. |
| `snapshots` | `_backups/db_backups/sqlite/snapshots` | Retire SNAP input and output, browse controls, purge and Compose mount. |
| `schema_upgrades` | `_backups/db_backups/sqlite/schema_upgrades` | Retire the legacy schema upgrade workspace. |
| `sqlite` | `_db/sqlite` | Windows catalog only. Fresh local SQLite. |
| `pgdata` | `_db/postgres/data` | WebGUI PostgreSQL service only. Fresh cluster data. |
| `album_outbox` | `_db/postgres/album-write-coordination-outbox.json` | Remove Album cross-client delivery and replay. |
| `comp_outbox` | `_db/postgres/comp-track-write-coordination-outbox.json` | Remove COMP cross-client delivery and replay. |
| `sqlite_logs` | `_logs/sqlite` | Retain per-backend diagnostic and history routing. |
| `postgres_logs` | `_logs/postgres` | Retain per-backend diagnostic and history routing. |
| `sqlite_run` | `_logs/sqlite/run` | Retain per-backend diagnostic and history routing. |
| `postgres_run` | `_logs/postgres/run` | Retain per-backend diagnostic and history routing. |
| `sqlite_history` | `_logs/history/sqlite` | Retain per-backend diagnostic and history routing. |
| `postgres_history` | `_logs/history/postgres` | Retain per-backend diagnostic and history routing. |
| `cache` | `_cache` | Keep purpose and resource lifetime within the installation. |
| `tmp` | `_cache/tmp` | Disposable workspace. Preserve in-use files. |
| `artist_search` | `_cache/tmp/artist_search` | Disposable workspace. Preserve in-use files. |
| `artist_art_candidates` | `_cache/tmp/artist_art_candidates` | Disposable workspace. Preserve in-use files. |
| `album_art_candidates` | `_cache/tmp/album_art_candidates` | Disposable workspace. Preserve in-use files. |
| `musicbrainz_cover_previews` | `_cache/tmp/musicbrainz_cover_previews` | Disposable workspace. Preserve in-use files. |
| `embedded_previews` | `_cache/tmp/embedded_previews` | Disposable workspace. Preserve in-use files. |
| `prepared_previews` | `_cache/tmp/prepared_previews` | Disposable workspace. Preserve in-use files. |
| `prepared_comp` | `_cache/tmp/prepared_comp` | Disposable workspace. Preserve in-use files. |
| `uploads` | `_cache/tmp/uploads` | Disposable workspace. Preserve in-use files. |
| `web_images` | `_cache/tmp/web_images` | Disposable workspace. Preserve in-use files. |
| `comp_report` | `_cache/comp/comp_report` | Keep purpose and resource lifetime within the installation. |
| `comp_work` | `_cache/comp/comp_work` | Keep purpose and resource lifetime within the installation. |
| `embedded_originals` | `_cache/artwork/embedded_originals` | Keep purpose and resource lifetime within the installation. |
| `comp_repair` | `_cache/artwork/comp_repair` | Keep purpose and resource lifetime within the installation. |
| `samples` | `_cache/samples` | Keep purpose and resource lifetime within the installation. |
| `artist_art` | `_shared/art/artist_art` | Keep purpose and resource lifetime within the installation. |
| `queue_postgres` | `_shared/embedding_queue/postgres` | Local durable queue for this backend only. |
| `queue_sqlite` | `_shared/embedding_queue/sqlite/embed-queue.sqlite` | Local durable queue for this backend only. |
| `staged_artwork` | `_shared/embedding_queue/staged_artwork` | Keep only the active installation’s staged jobs. |
| `navidrome` | `_shared/navidrome` | Persistent presentation cache. Refresh affected entries only. |
| `active_thumbs` | `_shared/similar_artists/active_thumbs` | Persistent presentation cache. Refresh affected entries only. |
| `inactive_thumbs` | `_shared/similar_artists/inactive_thumbs` | Persistent presentation cache. Refresh affected entries only. |
| `unknown_biography` | `_shared/unknown_artist/unknown_biography` | Keep purpose and resource lifetime within the installation. |
| `unknown_banner` | `_shared/unknown_artist/unknown_banner` | Keep purpose and resource lifetime within the installation. |
| `unknown_portrait` | `_shared/unknown_artist/unknown_portrait` | Keep purpose and resource lifetime within the installation. |
| `default_thumb_cache` | `_shared/default_thumb_cache` | Persistent presentation cache. Refresh affected entries only. |

## Implementation and acceptance

**Historical stage checklist.** These work items record the original
transition and its acceptance criteria. The archived Compose links preserve
earlier examples. Use [current deployment](webgui-docker-deployment.md)
for the 4.0.6 layout.

1. **Windows.** [Storage](../build/Windows/src/storage.rs) uses the embedded registry.
   Retain `Storage::new`, purpose lookup, client-specific config resolution,
   normalized artist keys and provider-art filenames. Adapt [configuration](../build/Windows/src/config.rs),
   [Setup and Settings](../build/Windows/src/settings.rs) and the [example](../build/Windows/config.example.toml).
   Resolve `SPLINED_STORAGE_ROOT`, `storage_root` and selected paths consistently.
   Provision `_config/windows`, `_credentials/windows` and local SQLite paths
   only. No PostgreSQL access, shared file mode, legacy picker or extra lock.
2. **WebGUI.** [Storage](../build/WEBGui/webgui/storage.py) reads the same
   registry. Replace the `installation_storage` v2 fallback, align
   `configured_storage` with `_config/webgui/config.toml`, retain path containment
   and the default/provider cache choice. Align the [example](../build/WEBGui/webgui/config.example.toml),
   [credentials](../build/WEBGui/webgui/credentials.py) and [image](../build/WEBGui/Dockerfile).
   Setup requires only the new PostgreSQL connection and the user's media
   mapping. Navidrome and provider credentials remain optional and local.
3. **Docker.** Align [Compose](../build/WEBGui/compose.yaml),
   [evaluation Compose](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/compose.splined-dev.yaml) and
   [environment example](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/.env.example).
   Map the selected host `v4_common` subdirectories to corresponding
   `/v4_common` container paths. Align `SPLINED_STORAGE_DIRECTORY` where used,
   `SPLINED_STORAGE_ROOT`, config, service identity and writable permissions.
   Keep the media mount separate. Drop the SQLite snapshot bind and all
   outbox purposes. Only the database service may access its data directory.
   Keep applicable log, cache, settings, credential, managed art and staging
   mounts. Verify both rendered variants before running a disposable install.
4. **Maintenance.** Audit [Windows](../build/Windows/src/storage_maintenance.rs)
   and [WebGUI](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/storage_maintenance.py) cleanup by
   purpose. Preserve active work, queues, original art, config and credential
   boundaries. Remove legacy discovery, backup restoration and SNAP tasks.
   Retain directory choices within v4 and applicable settings-only backups.
   No previous SPLINED database is a recovery input.
5. **Proof.** With disposable paths, compare both purpose maps, persistent
   and temporary lifetimes, backend isolation, browse and restart resolution,
   read/write permissions, failed setup and invalid mappings. Record that
   no legacy paths were opened or modified. Replace v2-specific count
   expectations with exact approved v4 key, path and absence assertions in
   the separately authorized implementation. Preserve negative checks.

See [database authority](catalog-authority.md), [settings](config-v5-reference.md)
and [the historical v2 reference](storage-architecture-v2.md).
