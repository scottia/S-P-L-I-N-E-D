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
