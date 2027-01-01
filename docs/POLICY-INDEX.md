# S:P:L:I:N:E:D — policy and indexer source map

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## 4.0.6 source map

Start with [the release revisions](release-management-v4.md#recorded-406-lineage).
The paths below are relative to this revision. Review [the evidence and open
questions](SCHEMA-VALIDATION.md#owner-review) before inferring what a green
check or a completed artwork row means. Use the register for requirements.

## Catalog and discovery paths

Trace a missing song through the selected library, imported associations,
live results and artwork evidence in that order. A matching title, a cover
suggestion and a verified recording can produce different counts.

| Operation and IDs | Windows | WebGUI | What to check |
| --- | --- | --- | --- |
| Open the installation · `LIFE-008`, `WEB-LIFE-008` | [Media database](../build/Windows/src/media_database.rs), [catalog DDL](../build/Windows/defaults/catalog.sql), [workspace DDL](../build/Windows/defaults/workspace.sql) | [Owner checks](../build/WEBGui/webgui/database.py), [library DDL](../build/WEBGui/webgui/library.sql), [workspace access](../build/WEBGui/webgui/workspace_database.py) | Match the installation owner before use. Windows owns SQLite and WebGUI owns PostgreSQL. Never share, import or reconcile the other client's records. |
| Index, resume and publish · `ART-001..004`, `SAFE-001`, `UI-001`, `LIFE-001..003`, `WEB-LIFE-001..003` | [Library](../build/Windows/src/library.rs), [generation coordinator](../build/Windows/src/catalog_index_coordinator.rs), [batch policy](../build/Windows/src/index_batch_policy.rs) | [Library](../build/WEBGui/webgui/library.py), [generation coordinator](../build/WEBGui/webgui/index_coordinator.py), [services](../build/WEBGui/webgui/services.py) | Distinguish local indexing from connected import. Check owner, checkpoints, membership changes and publication. A partial generation cannot replace verified evidence. |
| Connected inventory · `ART-004`, `SAFE-001`, `LIFE-008` | [Navidrome directory and snapshot](../build/Windows/src/navidrome_library.rs), [presentation](../build/Windows/src/application.rs) | [API](../build/WEBGui/webgui/navidrome_api.py), [paging](../build/WEBGui/webgui/navidrome_inventory.py), [Imports and saved directory](../build/WEBGui/webgui/navidrome_library.py), [catalog](../build/WEBGui/webgui/catalog.py) | Compare scoped song IDs, mapped paths, recording IDs and complete ordered credits. Preserve multiple associations behind one visible Artist. Import does not certify embedded art. |
| Song and artwork discovery · `LIFE-007`, `WEB-LIFE-007`, `ART-004` | [Navidrome source](../build/Windows/src/source/navidrome.rs), [MusicBrainz](../build/Windows/src/scan_musicbrainz.rs) | [Local matches](../build/WEBGui/webgui/comp_matches.py), [song choices](../build/WEBGui/webgui/comp_songs.py), [album assistance](../build/WEBGui/webgui/backend/splined.py), [COMP orchestration](../build/WEBGui/webgui/backend/splined_scan.py), [request control](../build/WEBGui/webgui/provider_requests.py) | In connected WebGUI, `comp_directory` calls `Navidrome.comp_songs`. Compare count-only, review and explicit [Find Artwork](comp-report-policy.md#webgui-discovery). Separate source misses, provider failure and cancellation. |
| Queue and artwork write · `LIFE-004..005`, `WEB-LIFE-004..005`, `AUDIO-INTEGRITY-001..006` | [Queue](../build/Windows/src/embed_queue.rs), [writer checks](../build/Windows/src/artwork_integrity.rs) | [Jobs](../build/WEBGui/webgui/jobs.py), [decisions](../build/WEBGui/webgui/static/operations.js), [COMP authority](../build/WEBGui/webgui/backend/splined_compilation_authority_policy.py), [writer checks](../build/WEBGui/webgui/backend/splined_audio_integrity.py) | Verify target, pinned choice, staged bytes, preferred dimensions and readback. Keep operator acceptance separate from independent identity and reuse eligibility. |

## Packaged policy and validation

| Scope | 4.0.6 source | Evidence and limits |
| --- | --- | --- |
| COMP · `LIFE-007`, `WEB-LIFE-007`, `GUARD-001` | [Windows defaults](../build/Windows/defaults/comp-report-policy.json) and [reader](../build/Windows/src/comp_report_policy.rs), [WebGUI seed](../build/WEBGui/webgui/comp_rules.py) and [reader](../build/WEBGui/webgui/comp_report_policy.py) | Compare the [protected reference](../schema/comp-report-policy.json) with both defaults. Check revision pinning and [identity versus completion](SCHEMA-VALIDATION.md#comp). |
| Functional evidence · `LIFE-006`, `WEB-LIFE-006`, `STATE-POLICY-001..004` | [Windows defaults](../build/Windows/defaults/media-state-classification.json) and [reader](../build/Windows/src/media_state_policy.rs), [WebGUI seed](../build/WEBGui/webgui/media_rules.py) and [reader](../build/WEBGui/webgui/media_state_policy.py) | [Media State reference](../schema/media-state-classification.json). Compare evidence and the local backend monitor independently of presentation. |
| Presentation · `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `VISUAL-001..004` | [Windows defaults](../build/Windows/defaults/media-classification-settings.json) and [settings](../build/Windows/src/media_classification_settings.rs), [WebGUI defaults](../build/WEBGui/webgui/classification.py) and [settings](../build/WEBGui/webgui/media_classification_settings.py) | Compare the [retained inventory](../schema/media-classification-settings.json) and [Config v5 controls](../schema/settings-ui.json) with [current settings](media-classification-settings.md). Check ranks, dots, banners, hydration and local preferences. |
| Shared acceptance · `LIFE-001..009`, `WEB-LIFE-001..009` | [Lifecycle JSON](../schema/lifecycle-policy.json), [CI validator](../.github/scripts/canonical_lifecycle_policy.py), [installation and contract tests](../.github/scripts/test_shared_lifecycle_policy_contract.py) | See the [startup gap](SCHEMA-VALIDATION.md#lifecycle). Compare actual operation ownership, stale work, STOP, recovery and verified outcomes separately in each client. |
| Review and release · `GUARD-001..004`, `AUDIO-INTEGRITY-006` | [Trusted diff check](../.github/scripts/check_protected_policies.py), [contract validation](../.github/scripts/validate_release_policy_contracts.py), [PR workflow](../.github/workflows/validate.yml), [official build](../.github/workflows/01-build-all-release.yml) | Distinguish automated validation, GitHub ruleset enforcement, promotion provenance and owner authorization. |

### Focused regression references

- [Windows publication tests](../build/Windows/src/catalog_publication_tests.rs)
  and [shared Artist inputs](../.github/test-data/artist-identity-conformance.json)
  help compare membership, keys, roles and credits.
- [WebGUI client tests](../build/WEBGui/tests/test_clients.py) cover Navidrome
  import and refresh, manual acceptance, identity retention after edits and
  exclusions from local reuse. [Provider tests](../build/WEBGui/tests/test_provider_requests.py)
  cover linked albums, empty song results, credit checks and retries.
- [Browser scenarios](../build/WEBGui/tests/browser_responsiveness.py) cover
  interaction and stale responses. [Presentation tests](../.github/scripts/test_media_state_rendering.py)
  compare defaults. These are test locations, not claims of installed parity.

---

## V3 source and regression history

The remainder records the v3 baseline, approvals and source evidence. Superseded obligations apply only to v3. Use the 4.0.6 map above for active development. All headings below, including references to “current” behavior, describe historical revisions.

This index maps approved requirements to the Windows and WebGUI sources and
tests. [POLICY-REGISTER.md](POLICY-REGISTER.md) defines the requirements,
[AGENTS.md](../AGENTS.md) governs repository work, and
[SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) separates verified source and CI
evidence from installed acceptance. That ledger retains the historical
Media State reconciliation evidence from merged PR #413.

## Two application roots and indexers

| Scope | Windows — `build/Windows/` | WebGUI — `build/WEBGui/` |
| --- | --- | --- |
| Persistent catalog | `src/media_database.rs`; SQLite `splined.db` | `webgui/catalog.py`, `webgui/services.py`; separate PostgreSQL catalog |
| Index generations and batches | `src/catalog_index_coordinator.rs`, `src/index_batch_policy.rs` | `webgui/index_coordinator.py`, `webgui/index_batch_policy.py`, `webgui/migrations/021_catalog_index_coordinator.sql` |
| Refresh/selection | `src/scan_controller.rs`, `src/scan.rs` | `webgui/services.py`, `webgui/catalog.py` |
| Synchronized field ownership | SQLite catalog is authoritative for designated Artist/Album/Track fields | `webgui/catalog_authority.py`; PostgreSQL-only jobs, audit, validation and coordination remain local |
| Artist/Album NAME and status dots | `src/media_state_policy.rs`, `ui/app.slint` | `webgui/media_state_policy.py`, `webgui/catalog.py`, `webgui/static/app.js`, `app.css` |
| Normalized Artist presentation and physical Art | `src/media_database.rs`, `src/application.rs` | `webgui/catalog.py`; display groups retain independent rows and Album keys |
| COMP contract | `src/comp_report_policy.rs` | `webgui/comp_report_policy.py` |
| Artwork-only media write boundary | `src/embedded_artwork.rs`, `src/scan_runtime.rs`, `src/safe_write.rs` | `webgui/backend/splined_compilation_authority_policy.py`, `webgui/services.py`, `webgui/backend/splined_scan.py` |

[Catalog authority](catalog-authority.md) and [Windows media database](splined-media-database.md) describe write ownership and indexer persistence; [WebGUI guide](browser-workspace-guide.md) covers the browser's index/queue operation. Neither client's live database is a substitute policy definition.

## Six checked-in `schema/` contracts

| Source | Owner and usage | Review status |
| --- | --- | --- |
| [`media-state-classification.json`](../schema/media-state-classification.json) | Functional Artist/Album condition inventory, legacy presentation fallback, and database-monitor definitions. Windows embeds the default and may activate an authorized PostgreSQL snapshot in memory; WebGUI loads its validated revisioned row. | Rust and Python require structural and functional-condition validity but do not hard-code configurable presentation colors or ranks. |
| [`media-classification-settings.json`](../schema/media-classification-settings.json) | Owner-approved Rev. 3 presentation inventory, rankability, baselines, mixed colors, blink/WebP metadata, banners, and sharing-only OVERRIDE rows for Config v5. | Embedded/packaged by both clients and covered by exact contract, runtime rank, sharing, persistence, and portable `.SPL` tests. |
| [`comp-report-policy.json`](../schema/comp-report-policy.json) | Shared Artist/Recording identity, ranking and batch pinning. Embedded in Windows and packaged in WebGUI. PostgreSQL supplies the revision, and coordinated Windows can maintain a local COMP mirror. | Supported predecessor classifications normalize for activation, so raw PostgreSQL and effective Settings content can differ without a revision increment. |
| [`lifecycle-policy.json`](../schema/lifecycle-policy.json) | Owner-directed common lifecycle behavioral acceptance for equivalent Windows/SQLite and WebGUI/PostgreSQL workflows, with WebGUI-specific `WEB-LIFE` refinements. | Native Rust and Python consumers validate the checked-in contract before catalog/database startup; the automated review gate validates ordinary modifications and rejects add/delete/rename/type or mode changes. Behavioral and installed parity remain separately measured. |
| [`media.sql`](../schema/media.sql) | Windows/compatible SQLite catalog DDL; not an Artist/Album color policy. | Validate schema and migrations with disposable databases before any change. |
| [`settings-ui.json`](../schema/settings-ui.json) | Config v5 settings/UI field descriptions; no independent database or artwork authority. | Check defaults/ranges against both active implementations. |

The three automatically protected behavioral JSONs are media-state, COMP, and shared lifecycle. Native Rust and Python consumers validate their functional contracts locally and fail closed before catalog/database startup. Config v5 Media Classification independently owns presentation colors and ranks; Rank 1 is highest and DOTS, BANNERS, and OVERRIDE are non-rankable. Loader/gate activation is not installed parity or database transport. See [POLICY-REGISTER.md](POLICY-REGISTER.md), [Media Classification Settings](media-classification-settings.md), and [lifecycle-policy.md](lifecycle-policy.md).

## Requirements mapped to live code and regression tests

| Approved group | Source/tests |
| --- | --- |
| `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `LIFE-006`, `LIFE-009` | Shared `schema/media-classification-settings.json`. Windows `src/media_classification_settings.rs`, `src/main.rs` and `ui/app.slint` implement the native projection and fixture tests. WebGUI `media_classification_settings.py`, `catalog.py`, `static/app.js` and `static/operations.js` implement the browser projection, verified evidence and editor. The WebGUI classification settings, Artist UI and disposable PostgreSQL browser tests cover Rev5. |
| `ART-001..ART-004`, `SAFE-001` | Shared conformance input `.github/test-data/artist-identity-conformance.json`; Windows ordered ownership/credit projection, alias grouping, deterministic label selection and typed Artist search in `src/media_database.rs`/`src/application.rs`; WebGUI equivalent credit resolution, `_artist_groups`, `_artist_identity_rows`, label selection, Artist search/overview and thumbnail resolution in `webgui/catalog.py` and `backend/splined_media_tags.py`. Focused Rust and Python tests require identical presentation identities and association outcomes while preserving the independent COMP matcher. |
| `UI-001` | Windows job/progress publication in `src/application.rs` and Slint bindings; WebGUI job state in `services.py`/`server.py` and polling/rendering in `static/operations.js` |
| `LIFE-001..009` — shared outcomes | Canonical [shared lifecycle JSON](../schema/lifecycle-policy.json), [source/evidence map](lifecycle-policy.md), Windows loader `build/Windows/src/lifecycle_policy.rs` invoked by `main.rs`, and WebGUI loader `build/WEBGui/webgui/lifecycle_policy.py` invoked before `Context` creation in `server.py`. Native loader tests prove policy identity/scope/refinement validation; mapped behavior tests and documented gaps remain the evidence boundary for each rule. |
| `WEB-LIFE-001..009` — WebGUI refinements | Existing approved WebGUI lifecycle refinements in the [Policy Register](POLICY-REGISTER.md) for its browser/Python/PostgreSQL queue and interaction mechanisms. The common `LIFE` contract applies to equivalent operations in both runtimes, while WebGUI-only browser/nonce details remain here. No permission to rewrite Windows-owned synchronized fields. |
| `VISUAL-001..004` | Existing status dots, card frames/banners, Album override provenance and COMP-track presentation; do not infer those from NAME classification. Windows `src/main.rs`, `src/application.rs`, `src/override_coordination.rs`, `ui/app.slint`; WebGUI `catalog.py`, `static/app.js`, `static/operations.js`, `static/app.css`, `tests/test_artist_ui_regressions.mjs`. See PRs #381/#383 for completion and transfer evidence. |
| `STATE-POLICY-001..004` | Same functional evidence and Config v5 presentation model in both runtimes. Windows `src/media_state_policy.rs`, `src/media_classification_settings.rs`, `src/config.rs`, `src/settings.rs`, `src/main.rs`; WebGUI `media_state_policy.py`, `media_classification_settings.py`, PostgreSQL evidence, and inventory-derived counts. Functional delivery and COMP revisioning remain separate from presentation persistence. |
| `GUARD-001..004` | Automated validation contract in `AGENTS.md` and the register; `.github/workflows/validate.yml` retains the required `policy-review`, executes `.github/scripts/check_protected_policies.py` from the trusted base SHA, and validates the proposed head with `.github/scripts/validate_release_policy_contracts.py`. The diff gate permits existing `100644` protected-file modifications, rejects add/delete/rename/type or mode changes, and requires gate/workflow/canonical-validator/test changes to remain in a separate PR. `.github/scripts/test_policy_release_gates.py` covers valid comment-free revisions, invalid operations, trust-boundary separation and canonical validation. The former `pull_request_target` workflow, trusted-owner status check and comment parser are retired. Official Workflows 01–03 retain exact dev-to-main promotion provenance. Required GitHub ruleset enforcement remains a separate repository-setting check. |

| `AUDIO-INTEGRITY-001..006` | **Only embedded front art may change in audio files.** Both runtimes' writer paths above retain fail-closed guards and focused negative fixtures. Dedicated real-writer CI routines are retired; official Workflows 01–03 trust the exact validated `dev` promotion and package the selected `main` commit without treating Workflow 20 evaluation artifacts as release inputs. Separate COMP candidate/results and media-state JSON policies remain unchanged. |

The test fixture that once lived under root `fixtures/` was retired; it was never a production policy. Independent Windows and WebGUI compilation tests now own the applicable release/category cases. Release scripts and synthetic Store test fixtures belong in root `release/`.

## Config v5, source selection and coordination evidence map

The mappings below identify implementation and regression surfaces for existing
approved policy IDs and documented Config v5 behavior. They do not create new
policy authority. Paths in this table are relative to each application root
unless they explicitly begin with `schema/` or `.github/`.

| Scope / existing policy | Windows sources | WebGUI sources and focused evidence |
| --- | --- | --- |
| Config v5 fields, defaults, validation and migration (`STATE-POLICY-001..003`, `LIFE-007..009`) | `src/config.rs`, `src/config_migration.rs`, `src/settings.rs`, `src/main.rs`, `config.example.toml`; focused native config/settings tests | `docker/config.example.toml`, `webgui/tests/test_config_v5.py`, `webgui/tests/test_settings_contract.py`; shared [settings-ui.json](../schema/settings-ui.json) is a settings contract, not a behavior-policy override. |
| Source enablement, priority, range/fallback, strict evidence, candidate acceptance (`LIFE-007`, `AUDIO-INTEGRITY-001..006`) | `src/source_policy.rs`, `src/strict_source_policy.rs`, `src/candidate.rs`, `src/scan_musicbrainz.rs`, `src/musicbrainz.rs` | `webgui/backend/interaction/source_settings.py`, `webgui/backend/splined_strict_source_policy.py`, `webgui/tests/test_strict_source_policy.py`, `webgui/tests/test_candidate_ranking_policy.py`, `webgui/tests/test_artwork_authority_sources.py`; [source policy guide](source-policies-range-types.md). |
| Media-state source routing and independent coordination (`STATE-POLICY-001..003`, `LIFE-008`) | `src/media_state_policy.rs`, `src/config.rs`, `src/main.rs`, `src/settings.rs`, `src/override_coordination.rs`; native local/shared settings and authority regressions | `webgui/media_state_policy.py`, `webgui/coordination.py`, migrations `025_media_state_classification_policy.sql` and `026_comp_report_policy.sql`, `webgui/tests/test_media_state_classification_policy.py`; [PR #377](https://github.com/scottia/S-P-L-I-N-E-D/pull/377), [PR #378](https://github.com/scottia/S-P-L-I-N-E-D/pull/378), [routing guide](media-state-classification-policy.md). |
| Indexed Artist status and default Settings text (`STATE-POLICY-001..004`, `LIFE-002..003`, `LIFE-006`, `LIFE-008..009`) | `src/application.rs` and `src/main.rs` project indexed and verified Artist/Album evidence for rows and filters. `src/media_state_policy.rs` provides default editor text from the embedded file. | `webgui/catalog.py` uses indexed Artist evidence. `webgui/media_state_policy.py` and `webgui/server.py` expose packaged default editor text. Native Rust and disposable PostgreSQL tests belong to [merged PR #413](https://github.com/scottia/S-P-L-I-N-E-D/pull/413). |
| Catalog publication/ownership and Album overrides (`LIFE-008`, `WEB-LIFE-008`, `SAFE-001`, `VISUAL-001..003`) | `src/media_database.rs`, `src/catalog_index_coordinator.rs`, `src/override_coordination.rs`, `src/application.rs` | `webgui/catalog_authority.py`, `webgui/catalog.py`, `webgui/services.py`, `webgui/index_coordinator.py`, `webgui/coordination.py`, `webgui/tests/test_catalog_authority.py`, `webgui/tests/test_coordination_identity.py`, `webgui/tests/test_webgui_postgres.py`; [catalog authority](catalog-authority.md). |
| MusicBrainz / COMP selected result, preferred dimensions, write and completion (`LIFE-004..009`, `AUDIO-INTEGRITY-001..006`, `VISUAL-003`) | `src/comp_report_policy.rs`, `src/scan_musicbrainz.rs`, `src/scan_runtime.rs`, `src/embedded_artwork.rs` | `webgui/comp_report_policy.py`, `webgui/backend/splined_compilation_authority_policy.py`, `webgui/services.py`, `webgui/tests/test_comp_report_policy.py`, `webgui/tests/test_comp_job_scope.py`; [canonical COMP JSON](../schema/comp-report-policy.json). |
| COMP SWAP/SAVE transfer, stale revision, reversal and card completion (`VISUAL-001..003`, `LIFE-004..009`) | `src/override_coordination.rs`, `src/media_database.rs`, `src/application.rs`, `src/main.rs`, `ui/app.slint` | `webgui/coordination.py`, `webgui/services.py`, `webgui/server.py`, `webgui/static/app.js`, `webgui/static/operations.js`, [migration 027](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/migrations/027_comp_report_swap.sql), `webgui/tests/test_webgui_postgres.py`, `webgui/tests/test_artist_ui_regressions.mjs`, `webgui/tests/test_webgui_reported_defects.py`; [PR #383](https://github.com/scottia/S-P-L-I-N-E-D/pull/383). |

Review the actual tests and exact-head results for each affected behavior;
listing a source or test file is not a claim that every scenario passed.
Required verification must be scoped to the changed policy-sensitive path,
including the owner-approved installed acceptance where applicable. Preserve
independent SQLite/PostgreSQL ownership and keep runtime policy snapshots
separate from the protected source files.

## Current operator behavior and remediation evidence

- [Config v5 presentation](media-classification-settings.md) maps the
  [Settings inventory](../schema/media-classification-settings.json) to independent
  Artist NAME, Album NAME, FRAME, DOT, BANNER and COMP Track NAME presentations.
  Native projection uses [Windows Settings and ranking](../build/Windows/src/media_classification_settings.rs)
  and [Slint models](../build/Windows/src/main.rs). WebGUI uses
  [Python normalization](../build/WEBGui/webgui/media_classification_settings.py)
  and the [browser renderers](../build/WEBGui/webgui/static/app.js).
- [Catalog and biography authority](catalog-authority.md) covers the boundaries
  shared by [native SQLite and PostgreSQL access](../build/Windows/src/media_database.rs)
  and the [WebGUI catalog](../build/WEBGui/webgui/catalog.py).
- The [merged remediation ledger](SCHEMA-VALIDATION.md#merged-engineering-audit-remediations)
  links the exact PRs, validated revisions and observed limitations, including
  queue status/diagnostics and guarded native publication under
  `UI-001`, `LIFE-001/003/004/005/008/009` and the corresponding WebGUI refinements.

## Storage v2 and Settings source map

These references describe the production implementation merged through #449.
Use the [storage contract and operator commands](storage-architecture-v2.md)
for paths and maintenance, and the
[validation ledger](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview)
for revision-specific evidence.

| Approved behavior | Windows source | WebGUI source and focused coverage |
| --- | --- | --- |
| Storage v2, 62 fixed directories and 14 shipped development Compose binds (`LIFE-008/009`, `SAFE-001`) | [Storage paths](../build/Windows/src/storage.rs), [Config v5 resolver](../build/Windows/src/config.rs), [Setup and local overrides](../build/Windows/src/portable.rs) | [Path contract](../build/WEBGui/webgui/storage-paths.json), [storage resolver](../build/WEBGui/webgui/storage.py), [runtime binding](../build/WEBGui/webgui/runtime.py), [development Compose](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/compose.splined-dev.yaml), [directory and mount tests](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_storage_paths.py) |
| Canonical filenames, shared files, and owner-run reference reconciliation (`ART-001/004`, `SAFE-001`, `LIFE-008/009`) | [Shared storage identities](../build/Windows/src/storage.rs), [native maintenance and receipts](../build/Windows/src/storage_maintenance.rs) | [Storage resolver](../build/WEBGui/webgui/storage.py), [preview, staging and finalization](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/storage_maintenance.py), [file and reference fixtures](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_storage_maintenance.py) |
| Persistent artwork and one materialized Overview Card per resolved presentation grouping, local artwork precedence, Navidrome failover (`ART-001/004`, `LIFE-001/002/008/009`, `UI-001`) | [Overview format and publication](../build/Windows/src/artist_overview.rs), [cache selection and selection handlers](../build/Windows/src/main.rs), [native selection and current catalog projection](../build/Windows/src/application.rs), [render tests](../build/Windows/src/artist_overview_render_tests.rs) | [Overview format and publication](../build/WEBGui/webgui/artist_overview.py), [catalog projection and artwork lookup](../build/WEBGui/webgui/catalog.py), [native browser renderer](../build/WEBGui/webgui/static/app.js), [shared Overview fixtures](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_shared_artist_overview.py) |
| Startup splash, deferred work and catalog changes (`LIFE-001..003/008/009`, `WEB-LIFE-001/002`) | [Startup and first redraw](../build/Windows/src/main.rs), [SQLite loading and publication](../build/Windows/src/media_database.rs), [Slint window](../build/Windows/ui/app.slint) | [Job coordination](../build/WEBGui/webgui/jobs.py), [HTTP and live SQLite selection](../build/WEBGui/webgui/server.py), [incremental library reconciliation](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/library_reconciliation.py), [identity and path comparison](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/reconciliation.py), [field authority](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/catalog_authority.py), [PostgreSQL fixtures](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_webgui_postgres.py) |
| Client-local directories, independent classification sharing, Advanced Settings placement, presets and archive recovery (`STATE-POLICY-001..004`, `UI-001`, `LIFE-008/009`) | [Slint Settings and Setup](../build/Windows/ui/app.slint), [backup and restore](../build/Windows/src/backup.rs), [archive format](../build/Windows/src/settings_archive.rs) | [Settings and backup controls](../build/WEBGui/webgui/static/operations.js), [archive handling](../build/WEBGui/webgui/settings_archive.py), [Config v5 presentation](../schema/settings-ui.json), [Settings tests](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_settings_contract.py), [browser regressions](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_artist_ui_regressions.mjs) |

## Audio mutation ownership and focused coverage

`AUDIO-INTEGRITY-001..006` from the owner-approved
[Policy Register](POLICY-REGISTER.md) are universal, **non-editable**
audio-file permissions. The independent COMP-only
[`comp-report-policy.json`](../schema/comp-report-policy.json) governs
discovery, fuzzy scoring, revision-pinned batches and completion,
**not** the right to edit MusicBrainz or other audio tags.

| Operation | Windows source | WebGUI source | Safety validation |
| --- | --- | --- | --- |
| Album preferred-size thumbnail and one-track COMP artwork | `src/scan_runtime.rs`, `src/embedded_artwork.rs` | `webgui/services.py`, `webgui/backend/splined_compilation_authority_policy.py` | `src/artwork_integrity.rs` checks MP3/FLAC stages; `webgui/backend/splined_audio_integrity.py` checks supported stages before replacement |
| COMP MBID selection and fuzzy alternate-cover matching | `src/comp_report_policy.rs`, `src/scan_runtime.rs`; SQLite catalog only | `webgui/comp_report_policy.py`, `webgui/backend/splined_scan.py`; session/catalog only | No MusicBrainz/audio-text writes permitted under any branch |
| Focused regression coverage | `src/artwork_integrity.rs` Rust tests | `webgui/tests/test_audio_integrity.py`, `test_comp_job_scope.py` | Targeted maintenance fixtures remain available, but dedicated real-writer PR jobs are retired; official Workflows 01–03 build the exact approved `main` source without accepting Workflow 20 artifacts as release evidence |

Relevant native Windows evidence, fail-closed supported-format coverage and installed-client
acceptance are established during development before promotion. If a format cannot be proven
metadata-safe, its embedded artwork write must reject the file unchanged,
not silently downgrade tags or skip protection. Protected `/schema` policies
are never edited to legitimize a writer.

## CI and deployment distinctions

`.github/workflows/validate.yml` performs scope-appropriate required PR checks,
the automated **Canonical policy JSON — review gate**, and relevant Python,
browser, and structural checks. Dedicated Windows and WebGUI real-writer jobs
are retired. The Windows PR advisory
is not proof of native Windows compilation. The release-policy contract
validator uses existing canonical validators, Config v5 checks and in-memory
SQLite DDL; passing structural checks alone is not runtime or deployed parity.

**The former Workflow 10 and split Workflows 21–24 are retired.** Official
Workflows 01–03 run from `main`, retain candidate and final Build Reports, and
publish only their exact selected targets. Workflow 20 remains evaluation-only
and cannot serve as an official release input. Workflows 01–03 do not rerun
source tests already completed before the dev-to-main promotion; protected JSON
validation and production audio-write safety remain independent fail-closed rules.

**Shared lifecycle acceptance:** `LIFE-001..009` in the
[shared JSON](../schema/lifecycle-policy.json) define common behavioral
outcomes for equivalent Windows and WebGUI operations. The approved
`WEB-LIFE-001..009` remain WebGUI-specific refinements. Refer to
[lifecycle-policy.md](lifecycle-policy.md) for native source mapping,
native runtime-load/validation and fail-closed JSON protection, mapped behavior
evidence, and outstanding parity gaps. The source JSON and its loaders do not
implement SQLite/PostgreSQL synchronization or prove installed behavioral parity.
The numbered release workflows live under `.github/workflows/`; source builds and Docker packaging use `build/Windows/` and `build/WEBGui/`, not retired root application folders. [Build layout](build-layout.md).

**Installed acceptance remains independent.** The
[validation ledger](SCHEMA-VALIDATION.md) records the deployed read-only
policy comparison, disposable PostgreSQL and native-reader evidence, and the
remaining coordinated startup and Artist classification checks.

## Permanent canonical revision validation

For intentional protected JSON modifications, the
[AGENTS.md procedure](../AGENTS.md#permanent-canonical-policy-revision-validation)
and `GUARD-001..004` govern automated validation. The required ordinary
validation job runs the [trusted-base diff verifier](../.github/scripts/check_protected_policies.py),
confirms every modified protected path remains an existing `100644` JSON blob,
then runs the real media-state, COMP and lifecycle validators plus SQLite DDL
and Config v5 structural checks on the proposed head. Add/delete/rename/type or
mode changes fail closed, as do mixed protected-policy and gate/workflow/canonical-validator/test
changes. [Focused tests](../.github/scripts/test_policy_release_gates.py)
exercise a valid policy revision without any owner comment, invalid operations,
trust-boundary separation and the canonical validators.

The active status check is `Canonical policy JSON — review gate`. The
[historical evidence](SCHEMA-VALIDATION.md#current-review-gate-and-historical-evidence)
records retirement of the separate manual-comment workflow and promotion of
the current gate. Normal owner merge approval and exact same-repository
dev-to-main provenance checks remain in place.

## Documentation traceability and approval boundary

[AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md)
contains the owner-approved normative requirements; this index maps those
requirements to source and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md)
records validation evidence and limitations. The [documentation index](README.md)
links the operational guides. Applicable guides reference these authorities and
relevant IDs/contracts without self-links. PR [#389](https://github.com/scottia/S-P-L-I-N-E-D/pull/389)
aligned the documentation; it did not approve a new behavioral contract or
certify installed parity. Report conflicting policy references and seek
separate owner-authorized documentation scope; do not edit the protected JSON
or implementation simply to eliminate a documentation disagreement.
