# Windows and WebGUI lifecycle policy

> **SPLINED 4.0.6** · [Source and release history](release-management-v4.md#recorded-406-lineage)
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

[PR #512](https://github.com/scottia/S-P-L-I-N-E-D/pull/512) retained
`LIFE-001..009` and their `WEB-LIFE-001..009` refinements in the
[canonical lifecycle document](../schema/lifecycle-policy.json). Apply
`GUARD-004`. The [validator](../.github/scripts/canonical_lifecycle_policy.py)
checks that document in CI. The 4.0.6 clients check their installation
ownership at startup. The native JSON loaders referenced in the historical
record are absent from this revision. Treat the startup requirement as
[open for owner review](SCHEMA-VALIDATION.md#lifecycle). Do not infer
native enforcement or installed parity from a passing contract check.

## What is shared, and what is not

Both clients must produce the same **observable lifecycle outcomes** wherever
an equivalent workflow exists: a current selection wins, progress describes
real work, stale decisions cannot execute, completion requires verification,
canonical Artist/Album classifications remain stable, and independent writes
respect catalog ownership.

Identical outcome requirements do **not** require the same UI technology,
request transport, queue type, timestamp format, token representation, or
storage engine. Windows uses Rust/Slint and SQLite; WebGUI uses browser
JavaScript, Python and PostgreSQL. The clients may implement equivalent
rules with different native primitives.

Each client uses only its own new catalog. Leave previous SPLINED data untouched.
Exclude peer access, coordination work, transfers, sharing controls, mirroring and
opposing indicators. Preserve local completion evidence, current-operation
ownership, pinned COMP decisions, readback verification and audio integrity.
Follow [v4 catalog authority](catalog-authority.md).

The approved WebGUI-specific `WEB-LIFE-001..009` rules remain
in the [Policy Register](POLICY-REGISTER.md) as refinements. The shared
`LIFE-001..009` rules apply the equivalent *behavioral guarantees*
to supported Windows workflows too. When a client does not expose an
equivalent operation, record the nonapplicable surface rather than inventing
new controls or copying UI code.

## Shared requirements and source mapping

| Shared ID | Behavioral acceptance | Windows source boundaries | WebGUI source boundaries |
| --- | --- | --- | --- |
| `LIFE-001` | Latest valid operation/selection wins; obsolete work cannot repaint current state | `build/Windows/src/application.rs`, `scan_controller.rs`, `ui/app.slint` | `build/WEBGui/webgui/static/app.js`, `static/operations.js` |
| `LIFE-002` | Render usable indexed library/overview without waiting for unrelated secondary hydration | `build/Windows/src/media_database.rs`, `application.rs`, Slint model/bindings | `build/WEBGui/webgui/catalog.py`, `static/app.js` |
| `LIFE-003` | Bound discovery, metadata, image hydration, indexing probes and refreshes; no request storms | `build/Windows/src/scan_controller.rs`, `catalog_index_coordinator.rs`, image-cache paths | `build/WEBGui/webgui/index_coordinator.py`, `static/app.js`, `static/operations.js` |
| `LIFE-004` | Staged/running/review/terminal work stays coherent, recoverable and fail-closed | `build/Windows/src/application.rs`, `scan_runtime.rs`, `scan_controller.rs` | `build/WEBGui/webgui/jobs.py`, `static/operations.js` |
| `LIFE-005` | Status is generation-owned; staging is not verified completion | `build/Windows/src/application.rs`, `scan_controller.rs`, Slint UI | `build/WEBGui/webgui/jobs.py`, `static/operations.js` |
| `LIFE-006` | Selection preserves verified evidence. Local settings govern typed indicators, frames, independent dots and COMP report presentation. | `build/Windows/src/media_state_policy.rs`, `application.rs`, `ui/app.slint` | `build/WEBGui/webgui/media_state_policy.py`, `catalog.py`, `static/app.js` |
| `LIFE-007` | Typed Artist/Album search, shared `ART-004` catalog identity/credit resolution, pinned COMP selection, configured embedded dimensions and artwork-only writes | `build/Windows/src/media_database.rs`, `application.rs`, `comp_report_policy.rs`, `scan_runtime.rs` | `build/WEBGui/webgui/backend/splined_media_tags.py`, `catalog.py`, `comp_report_policy.py`, `services.py`, `static/operations.js` |
| `LIFE-008` | Revalidation and background work preserve each client’s own verified records and operational evidence | `build/Windows/src/media_database.rs`, `catalog_index_coordinator.rs` | `build/WEBGui/webgui/database.py`, `navidrome_library.py`, `services.py`, `index_coordinator.py` |
| `LIFE-009` | Focused regression acceptance of lifecycle transitions, independent classification settings, selected-Artist counts and filtering through native implementations | Applicable Windows Rust/Slint and installed-client tests | Applicable WebGUI Python/browser/PostgreSQL and installed-client tests |

The paths above locate the native code to review for each outcome.
Acceptance requires source tracing, targeted tests, and installed-client
evidence for the affected behavior.

The [COMP evidence table](comp-report-policy.md#artwork-completion-and-identity)
distinguishes artwork readback from identity verification for `LIFE-005`
and `LIFE-007`. Use the [indexer map](POLICY-INDEX.md#catalog-and-discovery-paths)
for current paths.

## V3 evidence and review history

All remaining sections, including loader activation and planned work, describe v3 only.
Synchronization tests, coordinated loading, peer authority and v3 branch
instructions are historical only. Use the [v4 validation plan](splined-v4-design.md#stage-8--client-builds-and-testing)
for new installed evidence.

## Focused source and behavior evidence

The native consumers bind the same accepted IDs to each client, while the
behavior remains implemented by each client's existing mechanisms. The table
records current focused evidence and does not upgrade an open defect into a
pass.

| ID | Windows focused evidence | WebGUI focused evidence | Current parity gap |
| --- | --- | --- | --- |
| `LIFE-001` | `application.rs` selection/COMP event tests and `scan_controller.rs::duplicate_refresh_claims_attach_to_the_active_generation_result` | Browser tests for late API/metadata/COMP responses and single-flight writes | Installed rapid-selection parity remains unmeasured. |
| `LIFE-002` | Resident snapshot tests; the [3.0.24 audit](windows-webgui-loading-parity.md) recorded pre-event-loop sync and synchronous image work | Visibility-queued thumbnails and stale-response tests | Measure startup and selection responsiveness on the installed pair. |
| `LIFE-003` | Index batch bounds, generation claims, cancellation and a bounded PostgreSQL policy check | Periodic-poll, action-refresh, single-flight and thumbnail-queue browser tests | Measure work under slow providers, database contention and repeated selection. |
| `LIFE-004` | Scan queue, explicit COMP target, cancellation and recovery tests | Durable COMP submission, duplicate-selection, STOP and queue-decision browser tests | Installed restart and stale-decision behavior remains to be measured. |
| `LIFE-005` | Target completion, failed-target recovery, index cancellation and published-catalog tests | Status ownership, verified COMP readback and refresh cancellation tests | Confirm installed progress and verified completion under delay and cancellation. |
| `LIFE-006` | Merged PR #413 exercised cold, verified incomplete, verified complete, transient hydration and wrong-size Artist evidence through one indexed projection. Existing override and independent Album-row tests still apply. | Ranked classification and partial-hydration browser tests | Reproduce the reported Windows Red-to-Green behavior and verify the corrected path on the installed candidate. |
| `LIFE-007` | Explicit COMP target, selected MusicBrainz result, shared COMP policy and focused media-writer safeguard tests | Preferred-size COMP, pinned result/track, typed Album view and focused writer safeguard tests | Installed search, COMP and write-path equivalence remains to be measured. |
| `LIFE-008` | SQLite generation ownership, resume/cancel and published-catalog preservation tests | `catalog_authority.py` field ownership and PostgreSQL refresh completion/cancellation tests | Keep the earlier-major reminder investigation and its ownership boundary separate from policy delivery. |
| `LIFE-009` | Native lifecycle loader negatives plus focused Rust behavior tests above | Native lifecycle loader negatives plus focused Python/browser tests above | Installed-client acceptance still requires measurements for the affected workflows. |

## Rule precedence

The shared lifecycle contract **supplements**, and never replaces:

- [Artist/Album functional evidence](media-state-classification-policy.md) and
  [Config v5 Media Classification](media-classification-settings.md).
  Preserve verified evidence during loading and project it through the active
  Settings for each surface. Unmatched NAME evidence uses ordinary theme text;
- [COMP report policy](comp-report-policy.md), its pinned results, percentage
  bands, authoritative completion and selected-Track rules;
- `AUDIO-INTEGRITY-001..006`, requiring fail-closed front-artwork-only
  media writes and preservation of every non-artwork tag and audio byte;
- Windows SQLite authority for designated synchronized Artist/Album/Track
  fields, PostgreSQL-owned validation/jobs/audit, and append-only
  coordination history.

A completed operation requires the applicable verified evidence. Hydration
and stale decisions cannot manufacture completion. Configurable colors
present the evidence without defining the operation's outcome.

## Historical v3 source activation versus behavioral parity

At that v3 revision the shared contract had native, bounded, local fail-closed consumers.

- Windows compiles `schema/lifecycle-policy.json` into the executable and
  validates it at [startup](../build/Windows/src/main.rs) using the
  [Rust loader](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/Windows/src/lifecycle_policy.rs). Invalid identity,
  runtime scope, ordered IDs, refinement mapping or acceptance shape fails
  before database/provider/catalog work.
- The [WebGUI image](../build/WEBGui/Dockerfile) packages the same file under
  `/app/schema/`. Its [Python loader](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/lifecycle_policy.py)
  validates the file before `Context`, PostgreSQL, workers or providers are
  initialized and caches the parsed contract for the process.
- The automated canonical-policy gate validates ordinary lifecycle-policy
  modifications and rejects addition, deletion, rename, file-type or mode
  changes without weakening the existing media-state or COMP protections.

Delivery stays local to each app build. Lifecycle has no SQLite or PostgreSQL
policy row, revision, mirror or migration. The production entry points validate
the contract at startup. Selection, queues, status colors and ownership rules
are enforced through the native code paths above. Neither runtime evaluates
the JSON acceptance prose on each operation.

## V3 acceptance and historical checkpoints

[#318](https://github.com/scottia/S-P-L-I-N-E-D/pull/318) introduced the
contract and [#320](https://github.com/scottia/S-P-L-I-N-E-D/pull/320)
activated the readers. [#307](https://github.com/scottia/S-P-L-I-N-E-D/pull/307)
and [#314](https://github.com/scottia/S-P-L-I-N-E-D/pull/314) are merged
historical reviews. The [validation ledger](SCHEMA-VALIDATION.md) records
current loader tests, the historical assessment of merged PR #413 against
`LIFE-002/003/006/008/009`, and what remains to verify on installed clients.
Merged [#443](https://github.com/scottia/S-P-L-I-N-E-D/pull/443) aligned four
descriptive metadata values with the automated canonical review gate and
historical activation status. The approved shared LIFE rules and
WebGUI refinements retain their existing scope.

The [merged remediation ledger](SCHEMA-VALIDATION.md#merged-engineering-audit-remediations)
records the exact reviewed heads for single-Album LAUNCH, biography revision
guards, Artist selection, terminal audits, catalog publication and job
diagnostics. Evidence from native, browser, database and installed checks
is recorded separately.

The [#448/#449 production source map](POLICY-INDEX.md#storage-v2-and-settings-source-map)
connects `LIFE-001..003/008/009` to current startup, selection and library
reconciliation paths. Startup defers inventory and snapshot checks so the
first workspace render can proceed. Both clients reuse the same materialized
Artist Overview Card and give verified local artwork priority. Provider
refresh stays bounded and preserves verified cached values during outages.
The native catalog still supplies current membership, classification and
processing evidence. WebGUI's incremental Apply may consult Windows SQLite
read-only and reconcile verified changes into PostgreSQL. Existing path,
identity and authority checks also govern retirement. See the
[exact-head and installed evidence](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview).

## Future implementation and review

1. Begin from the accepted `LIFE-001..009` shared outcomes; for WebGUI
   apply the existing `WEB-LIFE-001..009` refinements as well.
2. Keep each client's storage, job queue, cancellation and presentation
   implementation independent. Compare equivalent outcomes, not identical
   function names or database tables.
3. Record which currently supported surfaces satisfy the contract and
   which need a focused correction. Do not silently rewrite approved media,
   COMP or authority policy to make an implementation pass.
4. Run only focused tests appropriate to the changed surface; preserve
   accepted test evidence and report real installed parity separately.
5. Obtain explicit owner approval before any data-ownership, runtime-loader,
   policy-revision persistence or migration implementation. Never update
   production SQLite, PostgreSQL, media or credential state during this review.

This document and the JSON belong to the **single source of truth** in the
repository; no independent Windows-only or WebGUI-only copy is created.
