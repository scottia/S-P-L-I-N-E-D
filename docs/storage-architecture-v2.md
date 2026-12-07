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
    embedding_queue/
      postgres/
      sqlite/
      staged_artwork/
    navidrome/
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
| `_shared/navidrome` and `_shared/default_thumb_cache` | Each client selects the flat Navidrome or default cache by the presence of its own Navidrome credential. The clients read saved local artwork directly when using local sources. |
| `_db` | Windows catalog at `sqlite/splined.db`. PostgreSQL data is engine-managed. Both retry JSON files sit beside its logical `data/` directory so artwork writes can still record pending coordination during a PostgreSQL outage. |
| `_backups` | Normal owner-requested backups, diagnostics, snapshots, and schema-upgrade recovery. Full encrypted Settings archives use `config/windows` and `config/webgui`. |
| `_logs` | Runtime and retained file diagnostics. Durable processing history remains with its existing database. |

On Windows, the ordinary Album queue verifies the effective SQLite journal mode. Local storage uses WAL. A mapped drive or UNC path uses a rollback journal and full synchronous writes. The Windows queue worker holds an exclusive file lock for that queue while it processes and recovers jobs. Verify server locking and restart behavior on the selected share before using the queue across Windows hosts. The catalog continues to follow `scan.sqlite_shared` and its existing optional Windows client lock.

In the [supplied splined-dev Compose](../build/WEBGui/docker/compose.splined-dev.yaml), WebGUI sees its configuration and credentials, the required shared directories, its retry JSON directory, and read-only SQLite snapshots. Keep the PostgreSQL service's physical data on server-local database storage. The separate PostgreSQL host backing supplies the logical `_db/postgres/data` path. WebGUI's `_db/postgres` mount backs the two retry files, and the container masks the `data` mount point.

Under **Settings → Artwork Embedding**, WebGUI displays the resolved Artist Images and Sample Images directories as read-only container paths. The existing `_cache` bind covers `_cache/samples`, and the Artist Images bind covers `_shared/art/artist_art`. The sample path is shown when **Write Sample Cover Images** is enabled.

For existing installations, manually place your Config v5, Windows interface TOML, credentials, and other required data under the new layout before selecting it. Keep your existing library paths and scan scope. Source directories remain available for the owner-managed move. Continue to use the existing Workflow 20 for candidate testing.

## Production directory routing

The independent owner-tree fixture compares full relative paths, including parent directories. The approved and active counts are both 62, with zero missing and zero unexpected. The two coordination JSON files and the SQLite queue database are files. The 14 binds in the supplied Compose service still map to their original targets and access modes.

| Approved directories | Production readers and writers |
| --- | --- |
| `_backups/config/{windows,webgui}` | Windows Settings archive callbacks and `backup.rs`, and WebGUI `settings_archive.py`, write client-specific archives. Restore reads the selected archive. |
| `_backups/db_backups/sqlite` and its `diagnostics`, `snapshots`, and `schema_upgrades` | Windows `backup.rs` exports and reads backups, diagnostics and snapshots. Windows `media_database.rs` writes schema-upgrade recovery copies. WebGUI `server.py` and `reconciliation.py` read published snapshots. |
| `_backups/db_backups/postgres` | Reserved for PostgreSQL backup output handled by the operator. |
| `_cache`, `_cache/tmp` | WebGUI `Runtime` and Windows Config v5 resolve the processing roots. WebGUI `TemporaryWorkspaces` and Windows temporary cache handling own session and run cleanup. |
| `_cache/tmp/artist_search` | Retained for Artist Search staging. The current Windows Navidrome search reads and publishes the shared rendition in `_shared/navidrome`. Maintenance can examine earlier search files here. |
| `_cache/tmp/{artist_art_candidates,album_art_candidates,musicbrainz_cover_previews}` | Windows `main.rs` and `scan_runtime.rs` use `DownloadCache` for Artist, Album and MusicBrainz candidate discovery and readback. WebGUI `services.py` stages and reads Album candidates in its owned workspace. |
| `_cache/tmp/{embedded_previews,prepared_previews,prepared_comp,uploads,web_images}` | Windows `local_artwork.rs` and WebGUI `backend/splined.py` cache verified front pictures. WebGUI `services.py`, `server.py`, and `PreviewApp.image` stage the remaining listed workspaces and load their outputs for preview or explicit processing. |
| `_cache/comp/{comp_report,comp_work}` | Windows `main.rs`, `local_artwork.rs` and `scan_runtime.rs`, and WebGUI `catalog.py` and `services.py`, write and read report previews and owned COMP discoveries. |
| `_cache/artwork/{embedded_originals,comp_repair}` | WebGUI `services.py`, `catalog.py`, and `tempfiles.py` write and read controlled originals, repair images and lifecycle markers. |
| `_cache/samples` | Windows `scan_runtime.rs` and WebGUI `backend/splined.py` and `splined_scan.py` write enabled samples and discover existing ones. |
| `_config/{windows,webgui}`, `_credentials/{windows,webgui}` | Windows `settings.rs` and `credential_store.rs`, and WebGUI `Runtime`, Settings handlers and provider integrations, read and write their own TOMLs and credentials. |
| `_db/sqlite`, `_db/postgres`, `_db/postgres/data` | Windows `media_database.rs` opens and writes the SQLite catalog. WebGUI `Services` writes and replays the coordination files at the PostgreSQL parent. The PostgreSQL service alone owns its physical data directory. |
| `_logs/{sqlite,postgres}` and each `run` | Windows `initialize_ui_debug_log` and WebGUI `Services`, `backend/splined.py`, and COMP Repair write and apply lifecycle handling to runtime logs. |
| `_logs/history/{postgres,sqlite}` | Reserved for retained diagnostic history files. Both clients keep authoritative processing history in their existing databases. |
| `_shared/art/artist_art` | Windows Artist Art save and discovery in `main.rs`, and WebGUI `splined_artist_art.py`, `catalog.py` and `services.py`, resolve and save the same managed packages. |
| `_shared/default_thumb_cache` | The flat default cache target is selected per client when its Navidrome credential is absent. WebGUI can serve compatible files directly in this directory. Current local artwork reads use the original files, with no active default thumbnail generator. |
| `_shared/navidrome` | Windows `NavidromeCompanion` and WebGUI `PreviewApp` read, validate, claim and publish the same flat provider rendition files. |
| `_shared/embedding_queue/{sqlite,staged_artwork,postgres}` | Windows `embed_queue.rs` reads and writes its SQLite queue. WebGUI `Services` stages, verifies and reads ordinary Album artwork. The `postgres` directory is reserved for queue-owned files. WebGUI job records stay in PostgreSQL. |
| `_shared/similar_artists/{active_thumbs,inactive_thumbs}` | These approved buckets retain their active and inactive artwork scopes. WebGUI can serve existing images there, and maintenance can review copies left by earlier builds. The current provider writer publishes the shared original in `_shared/navidrome`. The views apply the indexed active or inactive presentation. |
| `_shared/unknown_artist/{unknown_banner,unknown_portrait,unknown_biography}` | Windows `prepare_unknown_artist_art` and the WebGUI UNKNOWN Artist action initialize and read the packaged banner and portrait. `unknown_biography` is reserved for a shared template file. Current biography generation and restore use native code and database records. |

The other approved directories are structural parents of the listed locations. Application startup creates directories when a runtime needs them. Maintenance preserves the eight retired locations as explicit source paths and leaves their directories in place after file reconciliation.

## Shared artwork filenames and owner maintenance

The Windows and WebGUI managed Artist Art paths use `artist-mbid-<uuid>.png` and `banner-mbid-<uuid>.png` for MBID-backed artwork. Name-based packages use `artist-name-<hash>` or `banner-name-<hash>`. The hash is the first 32 lowercase hex characters of SHA-256 over the trimmed, NFKC-normalized, Unicode-casefolded name. For example, Straße and STRASSE have the same filename identity. This calculation leaves catalog keys and Artist credit ownership alone.

Both clients store a Navidrome rendition directly in `_shared/navidrome` as `navidrome-<requested-size>-<sha256>.png`. The digest binds the server, cover-art identifier, and requested size. Windows' provider URL fallback uses a separate `navidrome-url-` namespace. Artist portraits, Similar Artist views, and other consumers of the same rendition reuse the same static, unmasked RGBA file. The requesting client claims publication with an exclusive sibling file and verifies the PNG before reuse. A concurrent client waits for that file or reports the entry as busy. The 192-pixel request and the full artwork search rendition have different keys. The clients render circles and inactive presentation in the GUI.

COMP Report and embedded Track previews each use their approved cache directory and name the verified, original front-picture bytes `front-<sha256>.<jpg|png|webp>`. The browser's rendered PNG is generated in memory. The keys are independent of drive letters, mount prefixes, and catalog row keys.

| Storage group | Filename and ownership boundary |
| --- | --- |
| `_backups` | Settings archives use `.spl` in the client’s backup folder. Historical archives, SQLite snapshots with metadata, diagnostics and schema-upgrade recovery files keep their original names. |
| `_cache` | Shared samples use the Artist and Album folders and `<source>.sample.<ext>`. COMP Report and embedded previews use the front-picture digest. Temporary candidates and prepared work retain operation identifiers. Recovery image and marker pairs stay together. |
| `_config` and `_credentials` | Both use `config.toml` and provider-specific credential names in their client folders. Windows keeps its separate `ui.toml`. |
| `_db` and `_logs` | Native catalog files, PostgreSQL physical data, coordination outboxes, and run diagnostics retain their engine ownership and current lifecycle. |
| `_shared` | Managed Artist Art and shared cache names follow the identities above. Both clients use the packaged Unknown Artist asset names. Staged Album artwork remains pinned to its existing queue owner and payload digest. |

The explicit maintenance preview records all 62 approved directories and the fixed file purposes with their Windows and WebGUI visibility. The eight retired thumbnail category directories appear only in the separate legacy source report and can supply reviewed inputs. It examines managed Artist Art, Navidrome renditions in former role directories and the old Artist-search cache, embedded and COMP Report previews, known sample filenames, and packaged-name UNKNOWN Artist images. It preserves operation-owned work, unrelated default thumbnails, client settings and credentials, historical backups, database internals, retry files, recovery pairs, and pinned queue assets.

The preview compares original modification timestamps within one verified identity, format, dimensions, orientation, and transparency footprint. A newer valid legacy file can replace an older canonical file with different content. A file with an ambiguous digest, an opaque or pinned reference, an invalid image, a tied timestamp with differing pixels, or a distinct rendition is listed for review. Old `circle-v2`, `web-v1`, and `source-v1` files stay in place where a matching unmasked rendition cannot be proven. Run the reviewed reconciliation before launching clients if you want them to reuse eligible files from those former locations.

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

If either database is unavailable for an applicable reference or an update fails, keep the writers stopped and retry the failed step with the same reviewed plan. The operation verifies file digests and readback of committed references before cleanup. A changed input or unexpected occupant requires a fresh review. Generate a new preview if you have an earlier version of the plan. Ordinary startup and Workflow 20 leave legacy files in place.

An interrupted Navidrome download can leave a `.<rendition>.pending` claim. The preview lists it as unresolved. With both clients and workers stopped, remove only that abandoned claim if the rendition is still needed. Verify exclusive creation and case-only renaming on the actual SMB share before running maintenance there. Production correction counts depend on the owner's inventory.
