# Catalog field authority

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `ART-001..004`, `SAFE-001`, `LIFE-008`, `WEB-LIFE-008`, and `VISUAL-001..004`; [SQLite DDL](../schema/media.sql), [COMP](../schema/comp-report-policy.json), and [lifecycle](../schema/lifecycle-policy.json).

Windows `splined.db` is the sole authority for catalog values synchronized to
PostgreSQL. Reconciliation records proven Artist, Album, and Track associations
in `catalog_sync_authority`. This ownership survives later WebGUI Full Refresh
and incremental indexing.

## Field ownership

| Owner | Fields |
|---|---|
| Windows | Artist/Album/Track identity keys; paths; names and sort names; MusicBrainz IDs; release metadata; file inventory; cover inventory; processing evidence, bypass and timeout state; created/updated/last-seen timestamps; source SPLINED version |
| PostgreSQL/WebGUI | Album embedded-art validation count, validation status and validation timestamp; jobs; Audit; authentication; UI/session state; cross-client last-successful artwork-writer coordination |
| Derived presentation | Artist status and Album counters; Album status derived from authoritative processing/COMP evidence |

The executable field lists live in `build/WEBGui/webgui/catalog_authority.py`. A managed
indexing UPSERT may update only the PostgreSQL-exclusive and derived sets.
In particular, `albums.status` is a derived presentation field; the synchronized
processing evidence includes `processed_at`, `bypassed`, `timeout_until` and
`selected_source`. PostgreSQL owns its `embedded_tracks`,
`embedded_validation_status` and `embedded_validated_at` fields. Display
classification, validation evidence and catalog ownership are separate.
Artist status and counters use owned Albums plus identified compilations. A
curated COMP fallback is track-scoped for credited Artists, so unrelated
folder-wide progress stays on the COMP card/report and does not independently
classify their Artist aggregate. The applicable Artist-scoped evidence and
eligibility remain subject to ART-COLOR and ART-004.

## Association lifecycle

- An exact, unambiguous SQLite/PostgreSQL key association is marked during
  Compare even when the synchronized values are already equal.
- A non-key association or source-only entity is marked only after its safe
  reconciliation Apply succeeds.
- Ambiguous, blocked, conflicting, or failed entities never acquire ownership.
- Full Refresh anchors a managed Album at its authoritative Artist and Album
  keys, preserves synchronized fields, and never deletes a managed Album or
  Track merely because physical inventory changed.
- Once Windows ownership is configured, an entirely new physical Album is
  deferred until a Windows SNAP introduces its synchronized identity. Existing
  unmanaged WebGUI rows continue to use normal indexing behavior.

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
completion order. The other client renders that Album's thumbnail in grayscale
with the canonical Dark Grey override frame, Album name and applicable dot
until the opposing override no longer applies. This provenance affects
presentation; it does not itself change underlying authoritative processing or
completion, block either client, copy media bytes, or permit a WebGUI refresh
to replace Windows-managed catalog fields.

Windows mirrors acknowledged coordination rows in `splined.db` and keeps
unsent Windows events in a durable SQLite outbox. WebGUI uses a durable cache
outbox for the same transient-disconnection boundary. The intended replay
boundary is idempotent; older delayed events must not replace a newer
successful writer.

## Current status evidence versus coordination

The observed Windows path loads Album processing/catalog evidence through
`media_database.rs::load_snapshot`. Its coordination worker calls
`override_coordination.rs::synchronize` and `synchronize_tracks` to exchange
last-writer records; `main.rs::apply_album_coordination_states` updates
opposing flags and refreshes local artwork inventory, and
`apply_track_coordination_states` projects track evidence. Windows constructs
classification conditions using its local catalog, embedded-art cache and
coordination maps. The ordinary Album coordination query does not fetch the
PostgreSQL-owned embedded validation fields listed above. WebGUI constructs
its own conditions from indexed PostgreSQL evidence and coordination records.
Both use the shared media-state ranking contract. The JSON definitions are not
a data source or a status transport.

The observed track-receiving ledger logic is not equivalent to merely displaying
an opposing status: it can promote a matching artwork event to a completed
ledger outcome. Verified artwork publication and authoritative COMP completion
are separate under the existing COMP contract. Record the gap rather than infer
approval for its implementation. The [consumption map](POLICY-INDEX.md#canonical-policy-consumption-and-evidence-map)
and [validation ledger](SCHEMA-VALIDATION.md#november-30-2026--independent-canonical-policy-consumption-assessment)
identify the source and acceptance boundary. The current contracts do not fully
specify common evidence-read timing or a status-only synchronization mechanism;
no new field ownership, database query trigger, schema, ledger behavior or
transport is authorized by this description.

COMP-track presentation transfers through SWAP COMP and SAVE COMP are a separate, revision-checked coordination operation. The owner-directed COMP row transitions, Blue Pending Artwork frame, absence of default Red and applicable Dark Grey OVERRIDE card presentation are defined in the [Policy Register](POLICY-REGISTER.md#comp-report-track-and-album-card-states); their source alignment is separate from transport and field ownership. The transfer is tied to the exact verified artwork-write event; it does not change the original writer, artwork digest, provider provenance, media, or synchronized catalog ownership. A later verified write supersedes the prior transfer. See [COMP report policy](comp-report-policy.md) and [migration 027](../build/WEBGui/webgui/migrations/027_comp_report_swap.sql).
