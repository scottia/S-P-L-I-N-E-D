# SPLINED Storage Architecture v2

[AGENTS.md](../AGENTS.md) governs repository work. [POLICY-REGISTER.md](POLICY-REGISTER.md), [POLICY-INDEX.md](POLICY-INDEX.md), and [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) cover ART-003/004, SAFE-001, LIFE-001..009, WEB-LIFE-001..009, STATE-POLICY-001..004, VISUAL-003 and AUDIO-INTEGRITY-001..006. The architecture uses the existing [catalog authority](catalog-authority.md) and [COMP contract](comp-report-policy.md).

The installation uses one logical storage root, **splined/v2_common**. Windows uses the owner's mapped drive, UNC path, or local installation path. WebGUI uses scoped mounts under **/splined/v2_common**. Both clients use the [same relative path map](../schema/storage-layout.json). Create directories as their storage purposes are enabled or used.

## Directory contract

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
      splined.db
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
        embed-queue.sqlite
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

## Authority and lifecycle

| Storage | Use |
| --- | --- |
| _config and _credentials | Client-specific Config v5 and provider state. Windows uses config.toml and ui.toml. WebGUI uses config.toml. Provider files and applicable policy values retain their existing owners. |
| _cache/tmp | Disposable candidates, previews and uploads. Owners clean their files and positively identified abandoned workspaces. One session's cleanup cannot remove another live session's files. |
| _cache/comp | Reusable thumbnail and processing work. Report classification follows current indexed and verified Track evidence. Prepared artwork awaiting explicit EMBED Comp is in _cache/tmp/prepared_comp. |
| _cache/artwork | Recovery images and markers, including unresolved embed originals and retained repair originals. Committed intermediates follow existing cleanup rules. |
| _cache/samples | Explicitly retained source samples. |
| _db/sqlite | Windows catalog authority and SQLite coordination outbox tables. Preserve sqlite_shared and the optional Windows client lock according to the owner's Config v5. |
| _db/postgres/data | PostgreSQL physical storage on server-compatible storage. PostgreSQL owns its catalog, jobs, revisions, history and coordination records. |
| _db/postgres/*.json | WebGUI Album and COMP Track retry files. They retain events during PostgreSQL unavailability and replay the same event identities when connectivity returns. |
| _shared/embedding_queue | Ordinary Album work only. Windows uses embed-queue.sqlite with its durable thumbnail payloads. WebGUI uses PostgreSQL records plus named, digest-verified staged artwork. The postgres directory is reserved for applicable queue-owned filesystem state. |
| _shared/default_thumb_cache and _shared/navidrome | Each client uses its own credential presence to select thumbnail storage. A provider outage leaves the credential mode in effect. |
| _shared/similar_artists | Current ART-004 library membership controls the active or inactive display. Active thumbnails have a green dot. Inactive thumbnails are greyed. |
| _shared/unknown_artist | Packaged UNKNOWN resources initialize missing assets. Individual biographies remain database records. |
| _logs and _backups | Runtime and retained diagnostic output, normal requested backups, SQLite snapshots and schema-upgrade recovery. Database-owned history remains in the respective database. |

Music-library roots, category paths, scan scope, and canonical identity mapping remain per client. Portable Settings omit the machine root. Artist and Fallback EMBED Comp, REPAIR COMP, SWAP COMP and SAVE COMP keep their existing selected-Track and AUDIO-INTEGRITY boundaries.

## Owner-controlled migration

Keep the original _common environment available. The utility produces a read-only inventory by default and copies only the reviewed mappings when explicitly applied. It never starts or stops a service. See the [migration procedure](storage-v2-migration.md), [evaluation deployment](webgui-docker-deployment.md), and [Windows first run](installation-first-run.md).
