# SPLINED Storage Architecture v2

[AGENTS.md](../AGENTS.md), [POLICY-REGISTER.md](POLICY-REGISTER.md), [POLICY-INDEX.md](POLICY-INDEX.md), and [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) govern this implementation. Directory routing preserves catalog and reconciliation authority under `LIFE-008` and `WEB-LIFE-008`, Artist artwork under `ART-003/004`, and the artwork write boundaries under `AUDIO-INTEGRITY-001..006`.

Choose the Windows-visible path to `splined\v2_common` in Windows Setup.
Windows remembers that root and defaults to `v2_common` beneath the portable
or packaged state directory. An explicit `SPLINED_STORAGE_ROOT` overrides
the saved selection. The standalone WebGUI image defaults to
`/config/v2_common`, and the Compose files select `/splined/v2_common`
through the same environment variable. Both clients derive the same relative
paths. Windows Setup creates `_config/windows/config.toml` and
`_config/windows/ui.toml`. WebGUI Setup creates `_config/webgui/config.toml`.
Both accept the same optional portable `.SPL` file. The installation root,
media paths, credentials, and database connections are local to each client.

```text
splined/v2_common/
  _backups/
    config/
      webgui/
      windows/
    db_backups/
      postgres/
      sqlite/
        diagnostics/
        snapshots/
        schema_upgrades/
  _cache/
    tmp/
      artist_search/
      artist_art_candidates/
      album_art_candidates/
      musicbrainz_cover_previews/
      embedded_previews/
      prepared_previews/
      prepared_comp/
      uploads/
      web_images/
    comp/
      comp_report/
      comp_work/
    artwork/
      embedded_originals/
      comp_repair/
    samples/
  _config/
    windows/
    webgui/
  _credentials/
    windows/
    webgui/
  _db/
    postgres/
      data/
      album-write-coordination-outbox.json
      comp-track-write-coordination-outbox.json
    sqlite/
  _logs/
    postgres/
      run/
    sqlite/
      run/
    history/
      postgres/
      sqlite/
  _shared/
    art/
      artist_art/
    default_thumb_cache/
      default_album_artwork/
      default_artist_banners/
      default_artist_overview/
      default_artist_portraits/
    embedding_queue/
      postgres/
      sqlite/
      staged_artwork/
    navidrome/
      navidrome_album_artwork/
      navidrome_artist_banners/
      navidrome_artist_overview/
      navidrome_artist_portraits/
    similar_artists/
      active_thumbs/
      inactive_thumbs/
    unknown_artist/
      unknown_biography/
      unknown_banner/
      unknown_portrait/
```

| Location | Lifetime |
| --- | --- |
| `_cache/tmp` | Disposable operation and session files. Cleanup follows the existing ownership boundaries. |
| `_cache/comp` | COMP report previews and operation work. Existing indexed and verified evidence still owns report outcomes. |
| `_cache/artwork` | Original artwork and repair evidence. Existing recovery and committed-intermediate rules apply. |
| `_cache/samples` | Owner-enabled sample output. |
| `_shared/embedding_queue` | Ordinary Album queue and verified staged artwork. Windows stores `embed-queue.sqlite` under `sqlite/`. WebGUI owns its jobs in PostgreSQL and stores artwork under `staged_artwork/`. COMP remains direct. |
| `_shared/navidrome` and `_shared/default_thumb_cache` | Thumbnail variants selected by credential presence for each client. Application-created variant directories are lazy. |
| `_db` | Windows catalog at `sqlite/splined.db`. PostgreSQL data is engine-managed. Both retry JSON files sit beside its logical `data/` directory so artwork writes can still record pending coordination during a PostgreSQL outage. |
| `_backups` | Normal owner-requested backups, diagnostics, snapshots, and schema-upgrade recovery. Full encrypted Settings archives use `config/windows` and `config/webgui`. |
| `_logs` | Runtime and retained file diagnostics. Durable processing history remains with its existing database. |

On Windows, the ordinary Album queue verifies the effective SQLite journal mode. Local storage uses WAL. A mapped drive or UNC path uses a rollback journal and full synchronous writes. The Windows queue worker holds an exclusive file lock for that queue while it processes and recovers jobs. Verify server locking and restart behavior on the selected share before using the queue across Windows hosts. The catalog continues to follow `scan.sqlite_shared` and its existing optional Windows client lock.

In the [supplied splined-dev Compose](../build/WEBGui/docker/compose.splined-dev.yaml), WebGUI sees its configuration and credentials, the required shared directories, its retry JSON directory, and read-only SQLite snapshots. Keep the PostgreSQL service's physical data on server-local database storage. The separate PostgreSQL host backing supplies the logical `_db/postgres/data` path. WebGUI's `_db/postgres` mount backs the two retry files, and the container masks the `data` mount point.

Under **Settings → Artwork Embedding**, WebGUI displays the resolved Artist Images and Sample Images directories as read-only container paths. The existing `_cache` bind covers `_cache/samples`, and the Artist Images bind covers `_shared/art/artist_art`. The sample path is shown when **Write Sample Cover Images** is enabled.

For existing installations, manually place your Config v5, Windows interface TOML, credentials, and other required data under the new layout before selecting it. Keep your existing library paths and scan scope. Source directories remain available for the owner-managed move. Continue to use the existing Workflow 20 for candidate testing.

## Shared artwork filenames and owner maintenance

The Windows and WebGUI managed Artist Art paths use `artist-mbid-<uuid>.png` and `banner-mbid-<uuid>.png` for MBID-backed artwork. Name-based packages use `artist-name-<hash>` or `banner-name-<hash>`. The hash is the first 32 lowercase hex characters of SHA-256 over the trimmed, NFKC-normalized, Unicode-casefolded name. For example, Straße and STRASSE have the same filename identity. This calculation leaves catalog keys and Artist credit ownership alone.

Navidrome cache filenames use `navidrome-<requested-size>-<sha256>.png`. The digest binds the server, cover-art identifier, and requested rendition size. Both clients reuse the validated unmasked PNG across Artist and Similar Artist views. Windows and WebGUI display round portraits in the view. The 192-pixel request and the full artwork search rendition remain separate. COMP Report caches the verified embedded bytes as `front-<sha256>.<jpg|png|webp>`. WebGUI generates its response PNG in memory. These names are independent of the clients’ drive letters, mount prefixes, and catalog row keys.

| Storage group | Filename and ownership boundary |
| --- | --- |
| `_backups` | Settings archives use `.spl` in the client’s backup folder. Historical archives, SQLite snapshots with metadata, diagnostics and schema-upgrade recovery files keep their original names. |
| `_cache` | Shared samples use the Artist and Album folders and `<source>.sample.<ext>`. COMP Report and embedded previews use the front-picture digest. Temporary candidates and prepared work retain operation identifiers. Recovery image and marker pairs stay together. |
| `_config` and `_credentials` | Both use `config.toml` and provider-specific credential names in their client folders. Windows keeps its separate `ui.toml`. |
| `_db` and `_logs` | Native catalog files, PostgreSQL physical data, coordination outboxes, and run diagnostics retain their engine ownership and current lifecycle. |
| `_shared` | Managed Artist Art and shared cache names follow the identities above. Both clients use the packaged Unknown Artist asset names. Staged Album artwork remains pinned to its existing queue owner and payload digest. |

The explicit maintenance command reconciles proven managed Artist Art aliases under `_shared/art/artist_art`. It compares original modification timestamps only within one catalog-backed identity, artwork role, format, dimensions, orientation, and transparency footprint. A newer verified legacy file can replace an older canonical file with different content. It reports tied timestamps, conflicting dimensions or variants, unknown Artist names, invalid images, and opaque database references for review. Older `circle-v2` and `web-v1` cache files without a provable equivalent rendition stay in place. Historical backups, signed or pinned Embedding Queue artwork, recovery files and their markers stay in their existing lifecycles.

### Preview, apply, and resume

Stop the Windows application and the WebGUI service and workers before taking the final inventory. Keep PostgreSQL available. Use the normal Windows Storage Root and the equivalent Compose storage mounts. Store the JSON reports outside `v2_common`; the commands below use a temporary, read-only bind for those reports in the maintenance container.

1. From the Windows candidate directory, generate the read-only SQLite inventory. The native process uses its existing Config v5 and SQLite configuration.

   ```powershell
   $run = Start-Process -FilePath .\splined.exe -ArgumentList '--storage-name-report','windows-inventory.json' -WindowStyle Hidden -Wait -PassThru
   if ($run.ExitCode -ne 0) { throw 'Review windows-inventory.json before continuing.' }
   ```

2. Put `windows-inventory.json` in an existing private report directory on the NAS. From the existing Compose project directory, select that report directory for the temporary bind. Produce a plan and review its corrections, original modification times, database references, and unresolved entries. Keep the approved plan byte for byte.

   ```sh
   read -r -p 'Absolute path to the private report directory: ' MAINTENANCE_DIR
   test -d "$MAINTENANCE_DIR" && test -f "$MAINTENANCE_DIR/windows-inventory.json" || exit 1
   docker compose --profile media run --rm --no-deps -T --entrypoint python \
     -v "$MAINTENANCE_DIR:/maintenance:ro" splined-dev -m webgui storage-names preview \
     --windows-report /maintenance/windows-inventory.json > "$MAINTENANCE_DIR/reviewed-plan.json"
   ```

3. After approving the plan, stage and verify the canonical files and update the applicable PostgreSQL references. Redundant filenames remain available at this point. A temporarily displaced canonical file is held beside the artwork until both native reference updates have been verified.

   ```sh
   docker compose --profile media run --rm --no-deps -T --entrypoint python \
     -v "$MAINTENANCE_DIR:/maintenance:ro" splined-dev -m webgui storage-names apply \
     --plan /maintenance/reviewed-plan.json --writers-stopped
   ```

4. Copy `reviewed-plan.json` back to the Windows candidate directory. Update the reviewed SQLite references and generate the readback receipt. This step can be omitted when `sqlite_references` is empty in the reviewed plan.

   ```powershell
   $run = Start-Process -FilePath .\splined.exe -ArgumentList '--storage-name-apply','reviewed-plan.json','windows-receipt.json','--writers-stopped' -WindowStyle Hidden -Wait -PassThru
   if ($run.ExitCode -ne 0) { throw 'Review windows-receipt.json. Keep the staged files and original plan.' }
   ```

5. Put `windows-receipt.json` beside the reviewed plan on the NAS. Resume PostgreSQL reconciliation if necessary, verify the receipt, and retire redundant files. Omit the `--windows-receipt` argument when the plan contains no SQLite references.

   ```sh
   docker compose --profile media run --rm --no-deps -T --entrypoint python \
     -v "$MAINTENANCE_DIR:/maintenance:ro" splined-dev -m webgui storage-names resume \
     --plan /maintenance/reviewed-plan.json --windows-receipt /maintenance/windows-receipt.json \
     --writers-stopped
   ```

If either database is unavailable for an applicable reference or an update fails, keep the writers stopped and retry the failed step with the same reviewed plan. The operation verifies file digests and readback of committed references before cleanup. A changed input or unexpected occupant requires a fresh review. Run maintenance only through these explicit commands. Ordinary startup and Workflow 20 leave existing filenames in place. Case-only behavior on the actual SMB share and production correction counts remain owner validation.
