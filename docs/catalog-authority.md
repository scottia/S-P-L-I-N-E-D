# Catalog field authority

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `ART-001..004`, `SAFE-001`, `LIFE-008/009`, `WEB-LIFE-008/009`, and `VISUAL-001..004`; [SQLite DDL](../schema/media.sql), [COMP](../schema/comp-report-policy.json), and [lifecycle](../schema/lifecycle-policy.json).

Windows `splined.db` is the sole authority for catalog values synchronized to
PostgreSQL. Reconciliation records proven Artist, Album, and Track associations
in `catalog_sync_authority`. This ownership survives later WebGUI Full Refresh
and incremental indexing.

In [Storage Architecture v2](storage-architecture-v2.md), the Windows catalog
lives at `_db/sqlite/splined.db`. WebGUI can query this catalog through a
read-only bind of `_db/sqlite` when both clients use the same storage.
PostgreSQL owns its physical storage on the server.
The independent WebGUI JSON retry files are in `_db/postgres` alongside the
logical data directory.

## Field ownership

| Owner | Fields |
|---|---|
| Windows | Artist/Album/Track identity keys; paths; names and sort names; MusicBrainz IDs; release metadata; file inventory; cover inventory; processing, bypass and timeout state; created/updated/last-seen timestamps; source SPLINED version |
| PostgreSQL/WebGUI | Album embedded-art validation count, validation status and validation timestamp; jobs; audit; authentication; UI/session state; shared UNKNOWN biography decisions; cross-client last-successful artwork-writer coordination |
| Derived presentation | Artist status and Album counters; Album status derived from authoritative processing/COMP evidence |

The executable field lists live in `build/WEBGui/webgui/catalog_authority.py`. A managed
indexing UPSERT may update only the PostgreSQL-exclusive and derived sets.
Artist status and counters use owned Albums plus identified compilations. An
unidentified COMP fallback is per-track presentation for credited Artists, so
its folder-wide progress remains on the COMP card/report and is excluded from
their Artist aggregate.

## Association lifecycle

- An exact, unambiguous SQLite/PostgreSQL key association is marked during
  Compare even when the synchronized values are already equal.
- A non-key association or source-only entity is marked only after its safe
  reconciliation Apply succeeds.
- Ambiguous, blocked, conflicting, or failed entities never acquire ownership.
- Full Refresh anchors a managed Album at its authoritative Artist and Album
  keys, preserves synchronized fields, and never deletes a managed Album or
  Track merely because physical inventory changed.
- **Apply Library Changes** indexes new, unowned Albums that WebGUI verifies on
  the mounted library. WebGUI owns those entries until normal reconciliation
  establishes a Windows association. Other refreshes retain the established
  synchronized-catalog behavior.
- The shared SQLite catalog can supply protected move, change and retirement
  evidence with Windows closed. Existing verified SQLite publications are
  available when the live catalog is outside WebGUI's mounts. Compare and Apply
  require the same authoritative Album key and mapped path for automatic
  retirement. Apply rechecks identity, revision and authority before changing
  PostgreSQL. An unavailable source or reused path with a different Album key
  leaves the record pending. The artwork-coordination outboxes carry verified
  artwork-writer events through a separate path.
- After automatic reconciliation cannot resolve an obsolete record,
  **Remove** revalidates and retires the selected PostgreSQL record,
  **Cancel** preserves its notice, and **Save for Later** keeps it in the
  persistent review list for automatic retry and clearance. These operations
  preserve SQLite, physical media and historical processing evidence.
  [Apply Library Changes](browser-workspace-guide.md#index-maintenance)

## Intentional exceptions

Full Refresh may still inspect physical media, recalculate derived presentation,
and update WebGUI-only embedded-art validation. Explicit owner-initiated WebGUI
artwork writes remain available; they are not indexing operations, and the next
authorized Windows reconciliation remains authoritative for their shared
catalog projection. Reconciliation never copies physical media bytes.

Standalone WebGUI installations with no `catalog_sync_authority` rows retain
the existing insert, update, and stale-row cleanup behavior.

## Cross-client artwork provenance

`album_artwork_write_coordination` is a small PostgreSQL coordination surface,
not a second catalog authority. A verified Windows or WebGUI Album artwork
write publishes the canonical Album key, writer, operation, event identity and
completion order. With sharing enabled and verified opposing evidence, the other client can
render the applicable configured OVERRIDE presentation, including the frame
and grayscale thumbnail. An override consumes writer evidence until current
verification supersedes it. This provenance
does not alter Album status, block either client, copy media bytes, or permit a
WebGUI refresh to replace Windows-managed catalog fields.

Windows mirrors acknowledged coordination rows in `splined.db` and keeps
unsent Windows events in a durable SQLite outbox. WebGUI uses a durable cache
outbox for the same transient-disconnection boundary. Replays are idempotent,
and older delayed events cannot replace a newer successful writer.

COMP-track presentation transfers through SWAP COMP and SAVE COMP are a separate, revision-checked coordination operation. The transfer is tied to the exact verified artwork-write event; it does not change the original writer, artwork digest, provider provenance, media, or synchronized catalog ownership. A later verified write supersedes the prior transfer. See [COMP report policy](comp-report-policy.md) and [migration 027](../build/WEBGui/webgui/migrations/027_comp_report_swap.sql).

## Identity, category and path mapping

A visible Artist grouping can include distinct owned Albums and credited
appearances. SQLite and PostgreSQL retain the durable keys, original evidence
and ownership links. A saved Album category override takes effect before
folder-root classification. A supported Windows snapshot supplies its
canonical root and validated identity evidence. WebGUI reconciliation maps
that root to its own visible music root without changing the underlying
Windows keys. Resolve ambiguous records before applying any safe differences.
See [Windows identity and paths](splined-media-database.md#identity-and-paths).

## SQLite SNAP comparison and PostgreSQL retirement

SNAP reports a matching catalog row with only source build or database
observation timestamps changed as informational. When a supported JSON field
parses on both sides, equivalent values also count as informational. JSON
array order, booleans, exact numbers, and processing or history event timestamps
retain their meaning. Invalid JSON remains a stored-value comparison. SNAP keeps
the original row values for inserts, semantic updates, and stale-apply checks.

SNAP can use independently identified Album ownership to resolve a shared
Artist path. A distinct explicit Windows MBID may be inserted under its own
key. An existing Album associated with a different MBID stays in conflict
until its ownership is resolved. A transport alias can use the clean Windows
identity when its MBID and Album ownership establish one association.
Ambiguous evidence stays visible and Artist splitting, tag handling, and
catalog identity generation retain their existing authority.

The explicit PostgreSQL-only preview requires a Windows v3 SNAP captured within
24 hours, its verified publication sidecar, a complete published Windows
generation, and a mounted WebGUI library that matches Windows-owned Albums.
Manual comparison remains available for supported older snapshots. Purge checks
the preview against current snapshot bytes, catalog revisions, dependencies,
and media paths before archiving and retiring verified Windows-owned Albums
or Tracks. An Album needs its matching Windows retirement record. A Track
needs verified complete membership in its current Album. Orphaned track-credit
cache entries can be archived when their Album and snapshot evidence establish
that they are obsolete.

The preview reports protected WebGUI-owned or dependent records and unresolved
membership separately. Manual categories, appearances, compilation evidence,
recoverable jobs, pending reviews, and artwork coordination protect dependent
catalog records. PostgreSQL retains retirement history and application data.

## Shared UNKNOWN biographies

Existing `unknown_artist_biographies` storage keeps generated text, original
text and the active decision. Standalone Windows uses SQLite. With authorized
PostgreSQL coordination, both clients can read and update the shared record.
The shared lookup is keyed by locally normalized Artist identity in the
biography namespace and retains compatibility with older credited-Artist
records. This profile path does not create catalog identities or transfer
Album/Track ownership.

[PR #435](https://github.com/scottia/S-P-L-I-N-E-D/pull/435) uses revision checks
and a shared transaction-scoped lock. Provider work happens outside the lock.
An explicit WebGUI restoration uses authenticated POST; ordinary GET
retrieval preserves the active decision. Later saves, including another
save of the same text, supersede earlier refresh decisions. Artist Art and
writer provenance are separate.

## PostgreSQL queue, audit and publication

WebGUI publishes PostgreSQL catalog generations through its own indexer and
retains the last published view while a generation is being prepared.
Incremental indexing applies the recognized delta. Full Refresh revalidates
the selected catalog without transferring synchronized field authority.
Aggregate display evidence, staged Album files, queue state and job
diagnostics each have their own scope. A terminal worker transition and its
audit share a transaction when the state actually changes. Job diagnostics
verify the requested staged revision and leave durable state and errors
with the queue. See the [remediation ledger](SCHEMA-VALIDATION.md#merged-engineering-audit-remediations).
