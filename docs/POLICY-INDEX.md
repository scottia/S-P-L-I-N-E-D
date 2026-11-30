# S:P:L:I:N:E:D — policy and indexer source map

**Basis:** Windows/WebGUI implementation paths audited November 20, 2026, supplemented by an owner-directed shared lifecycle contract review on November 23 and the owner-directed Config v5 coordination, completion and COMP presentation changes through November 29. This index maps approved requirements and accepted shared lifecycle outcomes to actual source surfaces; mapping alone does not prove deployed compliance. [POLICY-REGISTER.md](POLICY-REGISTER.md) remains the owner-authoritative behavioral register. [AGENTS.md](../AGENTS.md) governs repository work; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records the validation evidence and limitations.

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

## Five checked-in `schema/` contracts

| Source | Owner and usage | Review status |
| --- | --- | --- |
| [`media-state-classification.json`](../schema/media-state-classification.json) | Owner-approved Artist/Album NAME colors, all Album dots and serialized presentation settings. Embedded by Windows for offline defaults; validated local credential-directory policy remains the fallback. After successful PostgreSQL authorization and policy validation, Windows activates the PostgreSQL snapshot in memory without a local media-state mirror. WebGUI loads/revisions the policy in PostgreSQL. | Exact priority validation added in both languages; deployed revision/palette comparison remains a separate read-only task. |
| [`comp-report-policy.json`](../schema/comp-report-policy.json) | Shared Artist/Recording identity, MusicBrainz ranking, source/COMP options and batch revision pinning. | Protected accepted working contract; test runtime parity independently. |
| [`lifecycle-policy.json`](../schema/lifecycle-policy.json) | Owner-directed common lifecycle behavioral acceptance for equivalent Windows/SQLite and WebGUI/PostgreSQL workflows, with WebGUI-specific `WEB-LIFE` refinements. | Native Rust and Python consumers validate the checked-in contract before catalog/database startup; the independent review gate protects add/change/delete/rename. Behavioral and installed parity remain separately measured. |
| [`media.sql`](../schema/media.sql) | Windows/compatible SQLite catalog DDL; not an Artist/Album color policy. | Validate schema and migrations with disposable databases before any change. |
| [`settings-ui.json`](../schema/settings-ui.json) | Config v5 settings/UI field descriptions; no independent database or artwork authority. | Check defaults/ranges against both active implementations. |

The three independently protected behavioral JSONs are media-state, COMP and shared lifecycle. Native Rust and Python lifecycle consumers validate the exact checked-in contract locally and fail closed before catalog/database startup. Its `LIFE-001..009` requirements concern equivalent behavior and do not alter the canonical Artist ranking **Red > Yellow > Purple > Green**, Album NAME ranking **Dark Grey > Red > Yellow > Purple > Orange > Green**, or the independent Album-dot ordering **Dark Grey > Red > Yellow > Purple > Orange > Green > auxiliary Blue**. Loader/gate activation is not installed parity or database transport. See [POLICY-REGISTER.md](POLICY-REGISTER.md) and [lifecycle-policy.md](lifecycle-policy.md) for exact acceptance, evidence and open gaps.

## Requirements mapped to live code and regression tests

| Approved group | Source/tests |
| --- | --- |
| `ART-COLOR-001..006`, `ALB-COLOR-001..006` | Windows `src/media_database.rs`, `src/application.rs`, `src/main.rs` (evidence projection), `src/media_state_policy.rs` (ranking), `src/override_coordination.rs` (opposing provenance), `ui/app.slint`; WebGUI `media_state_policy.py`, `catalog.py`, `static/app.js` and `app.css`; `webgui/tests/test_media_state_classification_policy.py`, `.github/scripts/test_media_state_rendering.py` |
| `ART-001..ART-004`, `SAFE-001` | Shared conformance input `.github/test-data/artist-identity-conformance.json`; Windows ordered ownership/credit projection, alias grouping, deterministic label selection and typed Artist search in `src/media_database.rs`/`src/application.rs`; WebGUI equivalent credit resolution, `_artist_groups`, `_artist_identity_rows`, label selection, Artist search/overview and thumbnail resolution in `webgui/catalog.py` and `backend/splined_media_tags.py`. Focused Rust and Python tests require identical presentation identities and association outcomes while preserving the independent COMP matcher. |
| `UI-001` | Windows job/progress publication in `src/application.rs` and Slint bindings; WebGUI job state in `services.py`/`server.py` and polling/rendering in `static/operations.js` |
| `LIFE-001..009` — shared outcomes | Canonical [shared lifecycle JSON](../schema/lifecycle-policy.json), [source/evidence map](lifecycle-policy.md), Windows loader `build/Windows/src/lifecycle_policy.rs` invoked by `main.rs`, and WebGUI loader `build/WEBGui/webgui/lifecycle_policy.py` invoked before `Context` creation in `server.py`. Native loader tests prove policy identity/scope/refinement validation; mapped behavior tests and documented gaps remain the evidence boundary for each rule. |
| `WEB-LIFE-001..009` — WebGUI refinements | Existing approved WebGUI lifecycle refinements in the [Policy Register](POLICY-REGISTER.md) for its browser/Python/PostgreSQL queue and interaction mechanisms. The common `LIFE` contract applies to equivalent operations in both runtimes, while WebGUI-only browser/nonce details remain here. No permission to rewrite Windows-owned synchronized fields. |
| `VISUAL-001..004` | Existing status dots, card frames/banners, Album override provenance and COMP-track presentation; do not infer those from NAME classification. Windows `src/main.rs`, `src/application.rs`, `src/override_coordination.rs`, `ui/app.slint`; WebGUI `catalog.py`, `static/app.js`, `static/operations.js`, `static/app.css`, `tests/test_artist_ui_regressions.mjs`. Review scoped completion and transfer evidence. |
| `STATE-POLICY-001..004` | Same canonical ordering in both runtimes. Windows `src/media_state_policy.rs`, `src/config.rs`, `src/settings.rs`, `src/main.rs`; local validated fallback vs authorized PostgreSQL in-memory media-state activation, separate COMP delivery. WebGUI `media_state_policy.py`, PostgreSQL revision and inventory-derived Unprocessed count; `tests/test_media_state_classification_policy.py`, `tests/test_settings_contract.py`. |
| `GUARD-001..004` | Owner-approved review contract in `AGENTS.md` and the register; `.github/workflows/validate.yml` retains `policy-review` and executes the gate script from the base SHA; `.github/workflows/canonical-policy-owner-review.yml` independently checks trusted base code on `pull_request_target` without checking out or executing the PR. `.github/scripts/check_protected_policies.py` rejects unapproved changes and verifies exact owner authorization directly from GitHub. `.github/scripts/test_policy_owner_review.py` and `test_policy_release_gates.py` cover owner identity, digest, stale/revoked authorization, protected add/delete/rename/type changes, and mixed gate/policy changes. Official Workflows 01–03 confirm the exact promoted `main` identity and rely on that prior review instead of rerunning it. Required GitHub ruleset enforcement remains a separate repository-setting check. |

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
| Media-state source routing and independent coordination (`STATE-POLICY-001..003`, `LIFE-008`) | `src/media_state_policy.rs`, `src/config.rs`, `src/main.rs`, `src/settings.rs`, `src/override_coordination.rs`; native local/shared settings and authority regressions | `webgui/media_state_policy.py`, `webgui/coordination.py`, migrations `025_media_state_classification_policy.sql` and `026_comp_report_policy.sql`, `webgui/tests/test_media_state_classification_policy.py`; [routing guide](media-state-classification-policy.md). |
| Catalog publication/ownership and Album overrides (`LIFE-008`, `WEB-LIFE-008`, `SAFE-001`, `VISUAL-001..003`) | `src/media_database.rs`, `src/catalog_index_coordinator.rs`, `src/override_coordination.rs`, `src/application.rs` | `webgui/catalog_authority.py`, `webgui/catalog.py`, `webgui/services.py`, `webgui/index_coordinator.py`, `webgui/coordination.py`, `webgui/tests/test_catalog_authority.py`, `webgui/tests/test_coordination_identity.py`, `webgui/tests/test_webgui_postgres.py`; [catalog authority](catalog-authority.md). |
| MusicBrainz / COMP selected result, preferred dimensions, write and completion (`LIFE-004..009`, `AUDIO-INTEGRITY-001..006`, `VISUAL-003`) | `src/comp_report_policy.rs`, `src/compilation.rs`, `src/application.rs`, `src/scan_musicbrainz.rs`, `src/scan_runtime.rs`, `src/embedded_artwork.rs` | `webgui/comp_report_policy.py`, `webgui/backend/splined_compilation_authority_policy.py`, `webgui/services.py`, `webgui/tests/test_comp_report_policy.py`, `webgui/tests/test_comp_job_scope.py`; [canonical COMP JSON](../schema/comp-report-policy.json). |
| COMP SWAP/SAVE transfer, stale revision, reversal and card completion (`VISUAL-001..003`, `LIFE-004..009`) | `src/override_coordination.rs`, `src/media_database.rs`, `src/application.rs`, `src/main.rs`, `ui/app.slint` | `webgui/coordination.py`, `webgui/services.py`, `webgui/server.py`, `webgui/static/app.js`, `webgui/static/operations.js`, [migration 027](../build/WEBGui/webgui/migrations/027_comp_report_swap.sql), `webgui/tests/test_webgui_postgres.py`, `webgui/tests/test_artist_ui_regressions.mjs`, `webgui/tests/test_webgui_reported_defects.py`; see [COMP report policy](comp-report-policy.md). |

Review the actual tests and exact-head results for each affected behavior;
listing a source or test file is not a claim that every scenario passed.
Required verification must be scoped to the changed policy-sensitive path,
including the owner-approved installed acceptance where applicable. Preserve
independent SQLite/PostgreSQL ownership and keep runtime policy snapshots
separate from the protected source files.

## Canonical policy consumption and evidence map

This section supplements the source map; it is a descriptive review of the production paths, not a new behavioral contract. The approved requirements and JSON values remain those in the [Policy Register](POLICY-REGISTER.md) and the protected source files. Structural validation, active policy delivery, evidence construction, policy execution, rendering and installed acceptance are distinct. A file reference or successful JSON load does not establish that all its properties drive production behavior.

The tables cover the property groups of all three behavioral contracts. **Mapped** means a consumer or invariant is identified in source, not that every call site or installed behavior is verified. **Divergent** identifies a demonstrated source difference, including fixed values where a configurable property is exposed. **Open** means the binding, behavioral outcome or runtime evidence is not established. Descriptive metadata is not an executable switch. Existing test references identify coverage to review; they do not assert a new test result. The dated [validation ledger](SCHEMA-VALIDATION.md#november-30-2026--independent-canonical-policy-consumption-assessment) records findings and acceptance limits.

Path shorthand in these tables: W = [Windows source](../build/Windows/src/), UI = [Windows Slint](../build/Windows/ui/), G = [WebGUI source](../build/WEBGui/webgui/). WebGUI test filenames refer to `G/tests/` unless another path is given.

**Revised classification boundary:** see the [owner-directed requirements](POLICY-REGISTER.md) and the [classification alignment checkpoint](SCHEMA-VALIDATION.md#november-30-2026--owner-directed-classification-revision). The tables below map the inspected existing source, including obsolete default entries and legacy frame paths. Do not mistake that mapping for endorsement of a Red fallback or Cyan frame. The intended policy revision needs protected JSON alignment, including `LIFE-006`, and native consumer/validator conformance.

### Media-state policy: loading, evidence, classification and presentation

| JSON property / existing requirement | Evidence and execution stage | Windows consumer (W or UI) | WebGUI consumer (G) | Existing focused evidence / observed boundary |
| --- | --- | --- | --- | --- |
| `schema_version`, `policy_id`; STATE-POLICY-001..003 | Seed, local fallback, revision validation | `media_state_policy.rs::parse_policy`, `fetch_postgres_policy`; `main.rs::schedule_shared_policy_refresh` | `media_state_policy.py::validate_media_state_policy`, `database_media_state_policy`; `server.py` | Native policy tests and `test_media_state_classification_policy.py`; neither examined validator explicitly rejects all unknown nonlegacy media-state IDs; accepted-input equivalence and active revision equality open |
| `colors`, `light_colors`, `ui_status_colors`; ART-COLOR, ALB-COLOR, STATE-POLICY-004 | Semantic color and theme mapping, not processing status | `media_state_policy.rs` color helpers; `main.rs::media_policy_color` and `library_status_color`; UI bindings | `media_state_policy.py::status_color`; `static/app.js::mediaPolicyColor` and `classifyMediaState` | Policy tests and `.github/scripts/test_media_state_rendering.py`; mapped, all rendered surfaces open |
| `database_monitor.poll_seconds`, `backends`, `states`; STATE-POLICY-001..003 | Connection health evidence, labels and periodic badge checks | `main.rs::database_monitor_for_config`, `refresh_database_monitor_async`; `media_state_policy.rs::database_monitor_presentation` and `database_monitor_poll_seconds` | `media_state_policy.py` monitor helpers; `server.py` and `static/operations.js` | Native and Python monitor tests; mapped separately from artwork coordination polling |
| `artist.ranked_states[]` (condition, key, UI key, label, color), `artist.forbidden_name_colors`; ART-COLOR-001..006 | Applicable Artist Art, Album and scoped COMP evidence, independent aggregate | `main.rs::refresh_artist_classification_statuses`, `artist_file_list_policy_state_from_conditions`; `media_state_policy.rs::classify_artist` | `catalog.py::_artist_album_state_conditions`, `_aggregate_album_status`; `media_state_policy.py::classify_media_state` and browser classification | Native/Browser Artist and policy tests; ranked order mapped, equivalent input construction open/divergent |
| `album.ranked_name_states[]` (condition, key, UI key, label, color), `album.forbidden_name_colors`; ALB-COLOR-001..006 | SQLite snapshot and local cached validation vs PostgreSQL indexed validation; independent ranked Album name | `media_database.rs::load_snapshot`; `main.rs::album_policy_conditions`, `album_policy_conditions_from_evidence`, `album_has_opposing_override`; `media_state_policy.rs::classify_album` | `catalog.py::_album_list_status_key`, `_effective_album_status`; `static/app.js::albumCardState` | Policy/rank tests and UI regressions; evidence acquisition divergent, ranking mapped |
| `album.status_dots[]` (condition, label, color); ALB-COLOR-005, VISUAL-001 | Independently applicable evidence in canonical order | `main.rs::artist_overview_ui_model_with_show_all`; Slint Album card | `static/app.js::albumCardState` | Native and browser dot/override tests; order mapped, condition/tooltip parity open |
| `album.status_dots[].auxiliary`; VISUAL-004 | Animated WebP indicator distinct from completion/name | `media_state_policy.rs::StatusDotRule`; `main.rs::canonical_webp_status` and card construction | `media_state_policy.py::validate_media_state_policy`; browser card evidence | Native serialization and Python auxiliary tests; validator/serialization differences, exact rendered parity open |
| `album.red_definition`; ALB-COLOR-002, ALB-COLOR-006 | Canonical Incomplete/Error description, not an additional predicate | `media_state_policy.rs::AlbumPolicy`; native status presentation | `static/app.js` status legend, `media_state_policy.py` | Canonical label tests; old persisted labels may survive validation; live revision equality open |
| `override_presentation.condition`; ALB-COLOR-002, VISUAL-001..003 | Ordinary Album provenance and applicable COMP-track presentation evidence | `main.rs::album_has_opposing_override`; `apply_album_coordination_states` / `apply_track_coordination_states` | `static/app.js::albumCardState`; `catalog.py::_album_list_status_key` | Native curated whole-Album exclusion, browser SWAP/SAVE tests; divergent scoped card evidence |
| `override_presentation.frame_color`; VISUAL-001 | Opposing card frame, independently of completion | `main.rs` card status color; `ui/app.slint` Album card uses classified status color when overridden | `static/app.js::albumCardState` explicitly reads `frame_color` | Same default Dark Grey does not prove equivalent property consumption; divergent |
| `override_presentation.banner_kind`, `grayscale_thumbnail`; VISUAL-001..002 | Banner/thumbnail presentation, not durable ownership | `main.rs::artist_overview_ui_model_with_show_all` selects override banner and reads `grayscale_thumbnail` | `static/app.js` card construction and CSS | Frame/banner browser and native tests; independent field-to-surface binding remains open |
| `override_presentation.status_dot_color`, `preserve_album_classification`; ALB-COLOR-005, VISUAL-001..003 | Preserve underlying classification and all applicable dots | `main.rs` condition/dot construction; `media_state_policy.rs::OverridePresentation` | `static/app.js::albumCardState` | Independent dot/classification tests; complete binding of these fields and scoped override behavior open |
| `artist.description`, `album.description` | Descriptive metadata | Not represented by the typed Rust RankedPolicy/AlbumPolicy serializer | Python dict loader retains descriptions when supplied | Metadata/serialization difference; not itself a color-rule change |

Before constructing evidence, resolve applicable Album category and scope from the existing ART-004 rules and configured roots/overrides (W `application.rs::album_library_group`, `is_curated_fallback`; G `catalog.py::album_library_group`). Curated COMP is track-scoped; ordinary Artist, V/A and OST Albums retain applicable Album semantics. A missing Release ID alone is not a category rule. The owner-directed frame legend is Blue Pending Artwork rather than legacy Cyan; the present fixed frame paths in W `main.rs` / `ui/app.slint` and G `static/app.js::albumCardState` require alignment. The `default` Red branches in `artist.ranked_states` and `album.ranked_name_states`, native classifier default matching, and `LIFE-006` no-match wording also require protected alignment. No substitute default, new schema version or status transport is chosen here. The ordinary Album path is not a PostgreSQL status-read path at every render. Windows `load_snapshot` reads SQLite processing/catalog evidence; `override_coordination.rs::synchronize` mirrors last-writer coordination, and local validation caches supply embedded-art evidence. WebGUI reads its PostgreSQL-owned `embedded_tracks`, `embedded_validation_status` and `embedded_validated_at` as applicable; its browser also constructs card evidence. The JSON classifier receives conditions from these upstream paths. A currently applicable ordinary opposing override should select Dark Grey independently of local completion. The missing remote validation fields alone cannot explain every absent override; identity association, freshness and projection matter. See [catalog authority](catalog-authority.md). No common read trigger, status-only transport or new field owner is established here.

### COMP policy: identity, ranking, completion and revision boundaries

| JSON property / existing requirement | Evidence and execution stage | Windows consumer (W) | WebGUI consumer (G) | Existing focused evidence / observed boundary |
| --- | --- | --- | --- | --- |
| `schema_version`, `policy_id` | Native contract validation | `comp_report_policy.rs::parse_policy` | `comp_report_policy.py::validate_comp_report_policy` | Native/Python COMP policy tests; mapped |
| `artist_identity.selected_artist_precedence`, `credit_separators`; LIFE-007 | Selected Artist and original track credit, independent COMP match identity | `comp_report_policy.rs::focused_artist_name`, `split_artist_credit`; `scan_runtime.rs` | `comp_report_policy.py::focused_artist_name`, `split_artist_credit`; `backend/splined_compilation_authority_policy.py` | Selected-Artist/slash-credit tests; full selected identity propagation open |
| `artist_identity.normalization.case_fold`, `unicode_nfkd`, `collapse_whitespace`, `strip_leading_symbols`, `remove_leading_articles`, `word_equivalents`; LIFE-007 | Normalized matching input | `comp_report_policy.rs::normalize_artist_name` | `comp_report_policy.py::normalize_artist_name` | Direct consumers; divergent lowercasing vs Unicode casefold, complete fixture parity open |
| `artist_identity.local_artist_alias.minimum_score`, `exact_score`, `limit`; LIFE-007 | Local normalized-name similarity and bounded recovery | `comp_report_policy.rs::artist_similarity_score`; `compilation.rs::resolve_identity_matches_uncached` | `backend/splined_compilation_authority_policy.py::_artist_similarity` and Artist recovery | COMP policy/authority tests; divergent Levenshtein vs SequenceMatcher and accepted limit ranges |
| `artist_identity.musicbrainz_artist_search.enabled`, `minimum_score`, `limit`; LIFE-007 | Bounded provider Artist-name recovery | `compilation.rs::resolve_identity_matches_uncached` | `backend/splined_compilation_authority_policy.py` Artist recovery | COMP authority tests; mapped, matching outcomes remain open |
| `recording_search.minimum_score`, `maximum_non_exact_score`, `limit`, `detail_lookup_limit`; LIFE-007 | Provider Recording search and bounded detail lookup | `compilation.rs::fuzzy_artist_title_matches` and supplemental same-title path | `backend/splined_compilation_authority_policy.py` Recording discovery | Mapped; supplemental Windows search also has literal bounds, scope/limit conformance open |
| `recording_search.exact_recording_score`, `related_work_score`; LIFE-007 | Authoritative exact and related-Work candidate scores | `compilation.rs` exact/related-Work projection uses literals 100/95 | `backend/splined_compilation_authority_policy.py` exact projection uses 100, Work path reads `related_work_score` | Divergent consumption; accepted nondefault scores not demonstrated end to end |
| `result_grouping.percentage_bands`, `release_family_order`, `official_releases_only`; LIFE-007 | Official-only release families, score/group presentation | `compilation.rs::ReleaseClass::rank`, `finalize_interactive_matches`; `application.rs::musicbrainz_release_class_rank`, `musicbrainz_match_section` | `backend/splined_compilation_authority_policy.py::_finalize_discovery_candidates` and release-class projection; `static/app.js::musicBrainzFamilies` | Official filtering present; native fixed family rank and fixed section thresholds vs Python family-order consumption; full percentage-band binding open |
| `existing_artwork.show_before_remote_search`, `reuse_if_identity_pending`; LIFE-007 | Existing embedded artwork review/reuse before remote alternatives | `scan_runtime.rs` COMP workflow and UI selection | `backend/splined_scan.py` manual COMP; `services.py` selected-artwork routes | Required validated invariants; complete sequence/reuse parity open |
| `existing_artwork.completion_requires_authoritative_ids`, `coordination.completion_requires_authoritative_ids`; LIFE-005, LIFE-007, AUDIO-INTEGRITY-005 | Separate verified artwork from authoritative completed track | `scan_runtime.rs` completion gate; `media_database.rs::persist_opposing_compilation_artwork` receiving projection | `services.py::_record_comp_track_artwork`, `_persist_opposing_comp_track`; `backend/splined_scan.py` | Local unresolved-write tests exist; both receiving paths can record completed ledger outcomes from a digest and indexed IDs without explicit originating completion evidence. Source risk; negative cross-client reproduction open |
| `batch.completion_states`, `pin_policy_revision`, `refresh_report_after_each_track`; LIFE-004..007 | Operation snapshot, terminal result and report publication | `comp_report_policy.rs::policy_snapshot`; `compilation.rs` match cache; `scan_runtime.rs`; `main.rs` report lifecycle | `jobs.py` queued snapshot; `comp_report_policy.py::pin_comp_report_policy`, `pinned_comp_report_batch`; `services.py`, browser report | Native/Python pinning and report tests; mapped, all transition paths open |
| `coordination.publish_verified_artwork_write`, `publish_unresolved_identity_write`; LIFE-005, LIFE-008, AUDIO-INTEGRITY-005 | Verified artwork event independent of completion | `scan_runtime.rs` publication decision; `override_coordination.rs::synchronize_tracks` | `backend/splined_scan.py` publication decision; `services.py::record_comp_track_write` | Publication conditions mapped; receiving completion risk above, direct and queued path parity open |
| `synchronization.startup_source`, `async_revision_check`, `activate_only_when_idle`; STATE-POLICY-003, LIFE-002..003, LIFE-007 | Local COMP mirror, bounded PostgreSQL revision check and pinned operations | `comp_report_policy.rs` mirror and revision helpers; `main.rs::fetch_shared_policy_snapshots`, `schedule_shared_policy_refresh` | `comp_report_policy.py` PostgreSQL activation/pinning; `server.py` settings, `jobs.py` queued snapshot | Native/Python revision/pinning tests; installed effective revision and refresh/activation lifecycle open |

The inspected COMP JSON does not yet contain the full owner-directed COMP Track ROW opposing-state transitions or the COMP Album Card Frame contract. The [Policy Register](POLICY-REGISTER.md#comp-report-track-and-album-card-states) defines the intended separation; the exact protected JSON property location and runtime binding must be aligned and reviewed, without duplicating conflicting frame authorities or changing database transport. The owner-directed removal of the separate `override_presentation` block is not yet reflected in the inspected canonical source.

The COMP policy is independent of catalog ART-004 identity resolution. Equivalent thresholds alone do not make the similarity algorithms equivalent. The existing contract does not select a particular common fuzzy-similarity algorithm. Neither changing those algorithms nor altering cross-database COMP state is authorized by this map.

### Selected Artist authority and retained WebP acceptance paths

Under `ART-001..002`, `ART-004`, `LIFE-007`, `WEB-LIFE-007` and `AUDIO-INTEGRITY-001..006`, group a locally evidenced presentation alias without merging catalog records or rewriting tags. Preserve the selected compatible Artist context through COMP discovery and an explicitly selected Official result. A validated selected Artist/Recording/Release tuple may support the current operation without a redundant identical remote lookup; unresolved generic/fuzzy candidates remain pending. The retained Album-local WebP is immutable; render a separate JPEG still for explicit cover and embed actions, including case-variant filenames. Candidate evaluation has these additional source/test surfaces; their accepted production integration and exact policy binding remain to be checked:

| Surface | Source and focused test paths |
| --- | --- |
| Selected Artist presentation alias | W `application.rs`; G `catalog.py::_artist_groups`, `tests/test_artist_catalog_projection.py`; preserve all durable keys, conflicting IDs and associations; check the independent catalog/COMP namespace boundary |
| Selected Artist scope and completion | G `services.py`, `backend/splined_scan.py::run_manual_compilation_album`, `tests/test_comp_job_scope.py`, `tests/test_splined_manual_compilation_scan.py`, `tests/test_webgui_postgres.py`; selected MBID, compatible credit, explicit Official result, original tags retained |
| Immutable retained WebP | G `services.py::preview`, `backend/splined.py::install_canonical_cover`, `tests/test_cross_format_cover_overwrite.py`, `tests/test_webgui_reported_defects.py`, `tests/test_webgui_postgres.py`; separate still, byte preservation and reject different WebP replacement |

These are scoped refinements and acceptance evidence, not authorization for new COMP cross-database state semantics. The source revision and validation evidence belong in the dated ledger.

### Lifecycle policy: declarative scope and acceptance

| JSON property / requirement | Native source / evidence | Assessment boundary |
| --- | --- | --- |
| `schema_version`, `policy_id`, `runtimes`, `application_scope`, ordered `requirements[].id` / `applies_to` / `webgui_refinement` | W `lifecycle_policy.rs` and G `lifecycle_policy.py`; startup in W `main.rs` and G `server.py` | Structural local validation, not behavioral enforcement |
| `requirements[].title` / `rule` / `acceptance`; LIFE-001..009 | Native acceptance surfaces and focused tests mapped by [lifecycle guide](lifecycle-policy.md#shared-requirements-and-source-mapping) | Nonempty text/shape validated; acceptance remains behavior-specific, not executable rule text |
| `description`, `contract_relationships`, `enforcement_state`, `activation_requirements` | Descriptive scope/provenance and activation requirements; `.github/scripts/test_shared_lifecycle_policy_contract.py`, independent source-review gate | Metadata and review obligations; not status transport, schema migration or installed parity |

Existing LIFE-001..009 source/test mappings are in the lifecycle guide. In particular, LIFE-005/006/007/008 include receiving coordination, classification, COMP matching/ranking and authority paths identified above. The installed acceptance gaps are recorded in the validation ledger.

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
the independent **Canonical policy JSON — review gate**, and relevant Python,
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
review and production audio-write safety remain independent fail-closed rules.

**Shared lifecycle acceptance:** `LIFE-001..009` in the
[shared JSON](../schema/lifecycle-policy.json) define common behavioral
outcomes for equivalent Windows and WebGUI operations. The approved
`WEB-LIFE-001..009` remain WebGUI-specific refinements. Refer to
[lifecycle-policy.md](lifecycle-policy.md) for native source mapping,
native runtime-load/validation and fail-closed JSON protection, mapped behavior
evidence, and outstanding parity gaps. The source JSON and its loaders do not
implement SQLite/PostgreSQL synchronization or prove installed behavioral parity.
The numbered release workflows live under `.github/workflows/`; source builds and Docker packaging use `build/Windows/` and `build/WEBGui/`, not retired root application folders. [Build layout](build-layout.md).

**Still to establish independently:** native Windows Rust/Slint validation against a real build, installed Artist/Album UI appearance, saved Windows credential-directory policy revision, full deployed PostgreSQL policy/palette comparison, and end-to-end migration/indexer persistence. The owner provided read-only PostgreSQL singleton evidence for media-state revision 3 and COMP revision 1 with matching listed condition/color order; this does not verify all saved fields or Windows mirrors. Prior CI passes do not prove those deployed properties. [Validation ledger](SCHEMA-VALIDATION.md).

## Permanent canonical revision review

For intentional protected JSON modifications, the [AGENTS.md procedure](../AGENTS.md#permanent-canonical-policy-revision-review)
and `GUARD-001..004` govern owner authorization. The ordinary validation job
runs the trusted-base diff verifier then validates the canonical schema/settings
contracts. The separate [trusted workflow](../.github/workflows/canonical-policy-owner-review.yml)
uses read-only contents/issues/PR permissions, base checkout and fetched
proposal objects; it never runs proposed code. The [gate script](../.github/scripts/check_protected_policies.py)
hashes the exact changed protected content, verifies the live PR and actual
personal repository owner identity from the GitHub API, and accepts only the
owner's exact unedited approval command. [Focused tests](../.github/scripts/test_policy_owner_review.py)
exercise the approval decision and failure boundaries.

The status-check names are `Canonical policy JSON — review gate` and
`Canonical policy JSON — trusted owner review`. Verify authentic workflow
origin and check association with the current PR, and require both checks in
repository settings. A status name is not a guarantee against a spoofed
workflow, and the connector cannot distinguish a human from software using the
same owner's account identity. The owner must personally review and post
authorization, never delegate the approval command to Codex. The owner must
re-run the failed jobs after approval or revocation; no automatic comment-based
check invalidation is claimed. Exact same-repository dev-to-main promotion
retains its prior accepted-dev provenance checks.

## Documentation traceability and approval boundary

[AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md)
contains the owner-approved normative requirements; this index maps those
requirements to source and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md)
records validation evidence and limitations. The [documentation index](README.md)
links the operational guides. Applicable guides reference these authorities and
relevant IDs/contracts without self-links. Use stable policy IDs, canonical
paths and production functions rather than numbered review references.
Documentation alignment does not certify installed parity. Report conflicting policy references and seek
separate owner-authorized documentation scope; do not edit the protected JSON
or implementation simply to eliminate a documentation disagreement.
