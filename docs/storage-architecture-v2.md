# SPLINED Storage Architecture v2

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

Use [Storage Architecture v4](storage-architecture-v4.md) and
[independent installation ownership](catalog-authority.md) under
`LIFE-008` and `WEB-LIFE-008`. Leave `v2_common` untouched. The old directory
counts, Compose mounts and maintenance procedures below belong to v3.

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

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
Supported Config v5 installations without an active v2 root continue to use
their existing directory resolvers. In that mode Windows uses the configured
temporary cache for legacy Navidrome thumbnails and WebGUI uses its resolved
cache. In v2 the provider cache is always the flat `_shared/navidrome`
directory. Enabling Navidrome credentials does not switch away from the default
cache or move its files.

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
| `_shared/navidrome` and `_shared/default_thumb_cache` | The flat default cache is always available. Each client adds provider assets for its configured Navidrome server and reuses verified resources through outages. Saved local artwork keeps priority. |
| `_db` | Windows catalog at `sqlite/splined.db`. PostgreSQL data is engine-managed. Both retry JSON files sit beside its logical `data/` directory so artwork writes can still record pending coordination during a PostgreSQL outage. |
| `_backups` | Normal owner-requested backups, diagnostics, snapshots, and schema-upgrade recovery. Full Settings archives with optional encryption use `config/windows` and `config/webgui`. |
| `_logs` | Runtime and retained file diagnostics. Durable processing history remains with its existing database. |

On Windows, the ordinary Album queue verifies the effective SQLite journal mode. Local storage uses WAL. A mapped drive or UNC path uses a rollback journal and full synchronous writes. The Windows queue worker holds an exclusive file lock for that queue while it processes and recovers jobs. Verify server locking and restart behavior on the selected share before using the queue across Windows hosts. The catalog continues to follow `scan.sqlite_shared` and its existing optional Windows client lock.

In the [supplied splined-dev Compose](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/compose.splined-dev.yaml), WebGUI sees its configuration and credentials, the required shared directories, its retry JSON directory, and read-only SQLite snapshots. Keep the PostgreSQL service's physical data on server-local database storage. The separate PostgreSQL host backing supplies the logical `_db/postgres/data` path. WebGUI's `_db/postgres` mount backs the two retry files, and the container masks the `data` mount point.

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
| `_db/sqlite`, `_db/postgres`, `_db/postgres/data` | Windows `media_database.rs` opens and writes the SQLite catalog. WebGUI `server.py` and `reconciliation.py` can read that SQLite catalog through a separate read-only bind. WebGUI `Services` writes and replays the coordination files at the PostgreSQL parent. The PostgreSQL service alone owns its physical data directory, which is masked in the shipped development WebGUI service. |
| `_logs/{sqlite,postgres}` and each `run` | Windows `initialize_ui_debug_log` and WebGUI `Services`, `backend/splined.py`, and COMP Repair write and apply lifecycle handling to runtime logs. |
| `_logs/history/{postgres,sqlite}` | Reserved for retained diagnostic history files. Both clients keep authoritative processing history in their existing databases. |
| `_shared/art/artist_art` | Windows Artist Art save and discovery in `main.rs`, and WebGUI `splined_artist_art.py`, `catalog.py` and `services.py`, resolve and save the same managed packages. |
| `_shared/default_thumb_cache` | Both clients read and publish Artist Overview profiles in every credential mode. WebGUI can serve compatible files directly here. Local artwork readers continue to use the original files. |
| `_shared/navidrome` | Windows `NavidromeCompanion` and WebGUI `PreviewApp` read, validate, claim and publish the same flat provider rendition files. |
| `_shared/embedding_queue/{sqlite,staged_artwork,postgres}` | Windows `embed_queue.rs` reads and writes its SQLite queue. WebGUI `Services` stages, verifies and reads ordinary Album artwork. The `postgres` directory is reserved for queue-owned files. WebGUI job records stay in PostgreSQL. |
| `_shared/similar_artists/{active_thumbs,inactive_thumbs}` | These approved buckets retain their active and inactive artwork scopes. WebGUI can serve existing images there, and maintenance can review copies left by earlier builds. The current provider writer publishes the shared original in `_shared/navidrome`. The views apply the indexed active or inactive presentation. |
| `_shared/unknown_artist/{unknown_banner,unknown_portrait,unknown_biography}` | Windows `prepare_unknown_artist_art` and the WebGUI UNKNOWN Artist action initialize and read the packaged banner and portrait. `unknown_biography` is reserved for a shared template file. Current biography generation and restore use native code and database records. |

The other approved directories are structural parents of the listed locations. Application startup creates directories when a runtime needs them. Maintenance preserves the eight retired locations as explicit source paths and leaves their directories in place after file reconciliation.

## Shared Artist Overview profiles

Both clients read and write version 1 presentation records at
`_shared/default_thumb_cache/artist-name-<32-hex>-overview.json`. The hash is
the existing managed Artist SHA-256 identity derived from Unicode NFKC and
casefolded name evidence. Both clients use one physical profile per resolved
Artist presentation grouping and the same portable artwork references.
Profiles carry the selected identity, separate
local and provider resource sections, a local observation revision,
provider identity hash, provider data and attempt revisions, and a retry
time. Artwork references are storage-relative. Original media-library
artwork still resolves through native local discovery.

The optional version 1 `card` section extends the same profile with reusable
Album Cards and evidence for the local Artist portrait and banner. Older
version 1 profiles without a card load normally and gain a card on first
selection. The original local and provider sections supply Biography, Similar
Artists, genres, Top Songs and the continuous Overview background. Album Cards
carry a portable Album folder, display title, release year, category, Featured
context and any verified rating. Artwork references use `music/` for the
configured music mount and `storage/_shared/art/artist_art/` for managed
Artist Art. File identity and ordered, authoritative Artist Art targets allow
the clients to reuse original images and file metadata across restarts.

Catalog publication and reconciliation revisions invalidate the native scope
used to select albums. The current catalog supplies membership, overrides,
completion, status colors and COMP decisions on every render under
`ART-001..004`, `UI-001` and `LIFE-001..003/007/008`. Native clients also
validate file sizes and modification times before reusing recorded artwork.
Changed artwork or directory evidence refreshes the affected presentation on
selection. A later observation cannot overwrite a newer card revision. The
profile retains the existing 128 KiB size limit. Oversized presentations use
the native rendering path. Both clients apply the existing layout and
interactive controls.

Selection reads the saved profile and current local evidence before issuing
provider requests. With Navidrome configured, the default profile and
matching provider assets combine. An outage retains verified values and
uses available local resources. The selected Artist retries after about
30 seconds following a failure and refreshes after about ten minutes
following a success. Each client allows two active provider overview
refreshes. Explicit Refresh Artist Info retains the existing biography
readback and restoration rules. Active UNKNOWN biographies and catalog
membership come from the native databases.

A short-lived exclusive sibling claim protects atomic publication. Network
requests run after releasing the claim, using a numbered attempt that
expires. Late results cannot publish over a newer attempt. Partial
discovery preserves verified fields. A process terminated during publication
can leave an `*.json.pending` file. Existing profiles remain readable.
Clear a confirmed abandoned claim with both clients stopped. Verify the
locking behavior on the actual SMB server.

| Resource | Production readers and writers | Filename and location | Refresh and failover |
| --- | --- | --- | --- |
| Artist Portrait | Windows focused hydration and `NavidromeCompanion`, and WebGUI `artist_thumbnail_path` and `_overview_projection` | Original Artist Art or flat `navidrome-192-<sha256>.png` in `_shared/navidrome`. | Native local artwork takes priority. The verified provider file can serve during outages. |
| Artist Banner | Windows focused hydration, and WebGUI saved package and `_navidrome_overview_resources` | Original banner or flat `navidrome-url-1500-<sha256>.png` in the provider cache. | Current local artwork takes priority. Failed provider calls preserve a verified banner. |
| Artist Overview | Windows `artist_overview::Store` and WebGUI `artist_overview.Store` | Version 1 `artist-name-<32-hex>-overview.json` in the default cache. | Both readers reuse the assembly after restarting. Indexed Album and Track evidence stays native. |
| Artist Biography | Windows focused hydration and native biography store, and WebGUI `artist_metadata_seed` and its biography transaction | Local and provider biography fields with provenance in the profile. | Native biography edits and UNKNOWN decisions win. Provider failure preserves the prior verified biography. |
| Similar Artists | Windows focused hydration and eligible Artist projection, and WebGUI `_overview_projection` and its Similar Artist thumbnail endpoint | Names and portable artwork references in the profile. Provider images follow the portrait filename pattern. | Membership comes from the current index. Inactive portraits are grayscale and the dot appears only for an eligible Artist. |
| Genres | Windows `overview_genres` and WebGUI provider Artist detail and indexed genre projection | Genre values in the profile. | Current native genres participate in rendering. Missing provider results preserve verified genres. |
| Top Songs | Windows `overview_top_songs` and WebGUI `_navidrome_overview_resources` | Ranked provider titles in the profile. | Both request up to 12 through `getTopSongs`, filter explicit mismatched credits, and retain the verified order offline. |

The [Docker deployment guide](webgui-docker-deployment.md#optional-live-sqlite-evidence)
documents the separate read-only live SQLite mount for library changes. The
[storage and Settings source map](POLICY-INDEX.md#storage-v2-and-settings-source-map)
identifies the current production entry points. The
[validation ledger](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview)
records exact revisions and distinguishes fixture measurements from owner
installed observations.

### Materialized card fixture checks

Run the WebGUI benchmark with the merged or candidate WebGUI directories in
`PYTHONPATH` and a disposable PostgreSQL instance in
`SPLINED_TEST_DATABASE_URL`. It counts SQL statements, full Artist-owner
projections, Album cover resolutions, image header reads and fixture filesystem
operations. Its elapsed selection time measures server work. The Python
allocation sample measures one subsequent warm selection.

On native Windows, run
`cargo test --locked --manifest-path build/Windows/Cargo.toml --bin splined materialized_overview_render_timings -- --ignored --nocapture --test-threads=1`.
The fixture drives the same Artist selection callback and Slint software
renderer as the application. It reports rendered latency, image file decodes,
artwork resolution calls and process working set. It uses disposable media
directories and an in-memory catalog snapshot.

### PR #448 fixture comparison

Run `python build/WEBGui/webgui/tests/benchmark_artist_overview.py 3` with
each checkout's WebGUI and backend directories in `PYTHONPATH` and a
disposable PostgreSQL target in `SPLINED_TEST_DATABASE_URL`. The harness uses
the production catalog projection and metadata routines, disposable tagged
media on Windows NTFS, and 8 ms simulated provider responses. The times
include the initial projection and any requested metadata refresh.
Filesystem counts cover the instrumented Python path operations under the
fixture directory, rather than every kernel or provider operation.

| Selection | Median ms before → after | Provider requests | Metadata reconstructions | Catalog projections | stat / lstat / open / iterdir before → after |
| --- | ---: | ---: | ---: | ---: | --- |
| First | 114.0 → 153.2 | 3 → 6 | 1 → 1 | 3 → 2 | 133 / 15 / 1 / 12 → 132 / 25 / 10 / 8 |
| Repeat | 53.4 → 32.0 | 0 → 0 | 0 → 0 | 2 → 1 | 88 / 10 / 0 / 8 → 57 / 7 / 2 / 4 |
| Switch between cached Artists | 34.9 → 37.2 | 0 → 0 | 0 → 0 | 2 → 1 | 82 / 2 / 0 / 18 → 64 / 6 / 3 / 7 |
| First after restart | 101.6 → 32.1 | 3 → 0 | 1 → 0 | 3 → 1 | 133 / 15 / 1 / 12 → 57 / 7 / 2 / 4 |
| Existing profile with a fresh database-side metadata cache | 107.4 → 32.9 | 3 → 0 | 1 → 0 | 3 → 1 | 133 / 15 / 1 / 12 → 57 / 7 / 2 / 4 |
| Fresh client during outage | 81.1 → 32.9 | 1 → 0 | 1 → 0 | 3 → 1 | 133 / 15 / 1 / 12 → 57 / 7 / 2 / 4 |

The baseline is `78c7b9b`. The expanded first load verifies additional
resources, including Top Songs and artwork. Switching cached Artists
reduced repeated work and was slightly slower in this fixture. A separate
Windows/Python fixture reads and updates the same physical profile and images
in both directions and verifies image checksums. These timings measure
WebGUI's selection path. Native installed-client timings and performance on
the owner's storage remain separate validation.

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
