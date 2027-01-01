# Independent catalog authority

> **SPLINED 4.0.6** · [Source and release history](release-management-v4.md#recorded-406-lineage)
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

`ART-001..004`, `SAFE-001`, `UI-001`, `LIFE-001..009`, `WEB-LIFE-001..009`,
`STATE-POLICY-001..004` and `VISUAL-001..004` apply. Use
[Storage Architecture v4](storage-architecture-v4.md) and the
[Stage 6 import contract](splined-v4-design.md#import-once-query-locally).
See [both indexers and tests](POLICY-INDEX.md#catalog-and-discovery-paths) for the 4.0.6 implementation.

## Field ownership

| Client | Exclusive installation data | Source boundaries to review |
| --- | --- | --- |
| Windows | Fresh local SQLite catalog, index generation, decisions, validation, audit, configuration and jobs | [catalog DDL](../build/Windows/defaults/catalog.sql), [workspace DDL](../build/Windows/defaults/workspace.sql), [media database](../build/Windows/src/media_database.rs), [indexer](../build/Windows/src/catalog_index_coordinator.rs), [queue](../build/Windows/src/embed_queue.rs) |
| WebGUI | Fresh independent PostgreSQL catalog, sessions, validation, audit, jobs and settings | [Initialization](../build/WEBGui/webgui/database.py), [library DDL](../build/WEBGui/webgui/library.sql), [catalog](../build/WEBGui/webgui/catalog.py), [indexer](../build/WEBGui/webgui/index_coordinator.py), [jobs](../build/WEBGui/webgui/jobs.py) |

No previous SPLINED database record can be accessed, reused, imported,
migrated or restored. Do not discover a legacy record to decide if it
qualifies. Select fresh, isolated destinations up front. No previous backups,
catalogs, queue stores, policy revisions or audit records enter v4.
Restart may reopen only this same v4 installation's own store. Failure to
establish a fresh or already designated v4 target stops setup without repair.

## Association lifecycle

Read existing physical files and artwork for a fresh index. Store the artist,
album and track associations in this client only. Navidrome can supply existing
library metadata and roles. A scoped Navidrome export is distinct from a
SPLINED database. Local indexing remains available independently. Validate
the physical file before an action. Only the current installation's verified
operation or fresh local verification supplies its status. Keep history
of client decisions separate from observations of a file changed elsewhere.

### Imported inventory and live song matching

Windows builds or restores a scoped [directory](../build/Windows/src/navidrome_library.rs)
through its local library and media database. For WebGUI,
[Imports](../build/WEBGui/webgui/navidrome_library.py) manages the installed
directory and refreshes it through the [API](../build/WEBGui/webgui/navidrome_api.py).
An indexed row supplies context for display and later validation. It does
not establish that a live request ran.

For a connected [COMP report](comp-report-policy.md#webgui-discovery),
`comp_directory` checks live song IDs, paths and album ownership against
the imported scope. [Local Matches](../build/WEBGui/webgui/comp_matches.py)
checks source artwork and saved evidence separately. Distinguish an import,
a count-only scan, a live source error, a review choice and a verified write
when investigating a missing match.

## Identity, category and path mapping

Preserve one physical owner, distinct appearances and ordered track credits,
explicit local categories and distinct album keys. Scope server IDs by server,
library and type. Map relative paths under the user-selected media root.
A display grouping, title or absent MBID alone cannot merge albums. Use physical
evidence and the [COMP rules](comp-report-policy.md) for each destination.

## Stage 4 removal inventory

This table records the original removal review. Links to older commits
identify retired code. Use the field ownership table for active paths.

Remove each dependency through its readers, writers, persistence, settings,
workers, routes, UI, documentation and tests. Keep unrelated functions in mixed modules.

| Retire | Current implementation to inspect | Keep and verify |
| --- | --- | --- |
| Shared SQLite mode, journaling selection, client lock, Windows PostgreSQL credentials and coordination | [Windows config](../build/Windows/src/config.rs), [Settings](../build/Windows/src/settings.rs), [controller](../build/Windows/src/scan_controller.rs), [main](../build/Windows/src/main.rs), [settings contract](../schema/settings-ui.json) | Native transaction safety, cancellation, library paths, local settings and provider credentials. |
| Cross-database field ownership, Compare and Apply Safe, synchronization and reconciliation | [Field lists](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/catalog_authority.py), [reconciliation](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/reconciliation.py), [library comparison](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/library_reconciliation.py), [services](../build/WEBGui/webgui/services.py), [server](../build/WEBGui/webgui/server.py) | Fresh local indexing, operator categorization, bounded refresh and ordinary library change application. |
| SNAP generation, consumption, purge, peer imports and legacy recovery | [Windows backup](../build/Windows/src/backup.rs), [migration](../build/Windows/src/config_migration.rs), [SNAP purge](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/snap_purge.py), [storage map](storage-architecture-v4.md) | Current-installation diagnostics and applicable settings backups. No legacy restoration. |
| Coordination tables, outboxes, polling, peer writer notices, cross-client COMP transfers, opposing indicators | [Rust coordination](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/Windows/src/override_coordination.rs), [Python coordination](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/coordination.py), media database, jobs and both UI surfaces | Local staging, per-track repair, ordinary save and verified write outcomes. No simultaneous-writer arbitration or cross-client file locks. |
| Shared policy delivery, mirrors, opposing rows and revision exchange | [Classification](media-classification-settings.md), [Media State](media-state-classification-policy.md), [COMP](comp-report-policy.md), [contract dependencies](SCHEMA-VALIDATION.md) | Each client's validated rules, private preferences, active-job pinning and fail-closed checks. |

## PostgreSQL queue, audit and publication

Publish WebGUI job progress from its own durable state. Windows uses its native
queue. Retain deduplication and stale-decision rejection within each client.
No common completion receipt, ownership transfer or notification outbox.
An independent client can refresh its file observations later. Simultaneous
edits remain outside the coordination guarantees.

## Acceptance

Exercise each client with the other absent, a populated but inaccessible v3
installation and synthetic media. Observe initialization, refresh, selection,
queue restart, cancellation, failed verification and idle traffic. Require zero
peer or legacy database operations and zero obsolete endpoints or indicators.
Ensure the local artwork write still passes `AUDIO-INTEGRITY-001..006`.
