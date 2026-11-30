# S:P:L:I:N:E:D — current /main source validation ledger

**Basis:** approved build reconstruction and policy/code corrections reviewed November 20, 2026, supplemented by dated source and governance assessments below. This ledger distinguishes **owner-approved policy**, **source/test evidence**, and **deployed validation still open**. It does not authorize database repair, a policy rewrite, or release publication.

The owner-approved requirements live exclusively in [POLICY-REGISTER.md](POLICY-REGISTER.md); cross-runtime source ownership is mapped by [POLICY-INDEX.md](POLICY-INDEX.md). A completed source PR does not automatically certify installed-client parity.

## Two supported indexers and catalog authority

| Responsibility | Current source | Validation boundary |
| --- | --- | --- |
| Windows catalog and generations | `build/Windows/src/media_database.rs`, `catalog_index_coordinator.rs`, `index_batch_policy.rs`, `schema/media.sql` | SQLite-owned synchronized identities/state; test v2→v3 preservation and interruption recovery in disposable SQLite, plus a real native Windows build |
| WebGUI PostgreSQL index/generations | `build/WEBGui/webgui/services.py`, `catalog.py`, `index_coordinator.py`, `index_batch_policy.py`, `migrations/021_catalog_index_coordinator.sql` | PostgreSQL catalog/jobs/audit and WebGUI-only embedded validation; test refresh publication and authority with disposable PostgreSQL |
| Cross-client field ownership | `build/WEBGui/webgui/catalog_authority.py` and Windows SQLite | Windows-owned Artist/Album/Track fields cannot be silently replaced by WebGUI Full Refresh; coordination events are not catalog ownership |
| Config/settings | `schema/settings-ui.json` plus `build/Windows/config.example.toml` and `build/WEBGui/docker/config.example.toml` | Field/default/range comparisons require real-client confirmation |

## Media-state and COMP classification

| Approved requirement | Current implementation evidence | Remaining acceptance boundary |
| --- | --- | --- |
| Artist NAME rank: Red > Yellow > Purple > Green | Windows Rust and WebGUI Python policy loaders reject reordered conditions; WebGUI Artist aggregation now includes indexed static Album covers, credit appearances, COMP evidence and explicit error provenance | Check real Artist lists in both themes and runtime modes, without startup-wide filesystem scans |
| Album NAME rank and all seven independent dots | Both validators enforce Dark Grey > Red > Yellow > Purple > Orange > Green; auxiliary Blue is last; Slint/CSS neutral-name overrides were removed | Confirm actual native and browser card/list views and preserve existing banner/frame/COMP row colors |
| Static art versus `cover.webp` | WebGUI separates static-cover evidence from animated previews; missing qualifying still art contributes Yellow | Verify fallback/COMP and real media variants |
| Unprocessed MEDIA FILTER | WebGUI count now comes from raw Album inventory rather than ranked NAME state | Verify shown/count behavior independently of processing/write semantics |
| Preferred embedded thumbnail | Physical WebGUI readback checks exact square side; summary flags missing, undersized, oversized and nonsquare artwork with `outside_preference` | Verify in installed clients and protect physical `retry` on unreadable tags |
| COMP rules | Protected `schema/comp-report-policy.json`; Rust and Python policy consumers | Verify actual COMP batches/track-level behavior and saved revisions without rewriting live state |
| One normalized Artist presentation | Windows already projects by normalized display identity; WebGUI groups same-name PostgreSQL rows independently of MBID/path while preserving their Album keys | Exercise distinct MBIDs, distinct folders, duplicate names, unique Album cards and noncanonical saved Artist Art in disposable catalogs |

**Historical protected JSON label alignment:** descriptive alignment was replayed after an independently reviewed revert. The canonical seed uses `Missing Artist or Album Art` for Artist Yellow and `Incomplete / Error` for Album Red. At that checkpoint the descriptive meaning was missing Artist **or static Album** art and independent **Incomplete/Error**, respectively. Condition keys, rank, colors, defaults and policy IDs were unchanged at that checkpoint. The later owner-directed no-default-Red revision is recorded below. Source alignment is not deployed parity or authorization to replace saved runtime policy revisions.

## Check evidence and limitations

The owner-reviewed reconstruction/correction series addressed name rendering, WebP/Unprocessed evidence, Artist aggregation/counts, embedded-size reporting and stored rank/dot validation. Exact-head GitHub Actions checks were reported successful at that checkpoint. They **do not** prove a new native Windows Rust/Slint compilation or installed UI acceptance; the ordinary Windows PR job is advisory.

WebGUI PR tests exercise Python, browser JavaScript, Docker image startup and disposable PostgreSQL. A nonmutating pre-release check additionally uses both canonical JSON validators, Config v5 metadata and SQLite DDL against an **in-memory database**; these are not live indexer migration tests.

**Operator read-only PostgreSQL evidence (November 20, 2026):** The owner reported one singleton media-state row, revision **3**, updated by `webgui-settings` on November 19, and one COMP report row, revision **1**, updated by `webgui-seed` on November 18. The returned Artist/Album condition/color priorities and seven Album dots match the checked-in canonical order, including auxiliary Blue. The response did **not** include complete palettes, ancillary policy settings or the full COMP JSON; do not call this full stored-policy equality. The effective Windows credential-directory mirrors have not been inspected.

Full production music-library tests, live network shares, installed policy mirrors, source/DB revision drift and real catalog recovery require separate operator-authorized validation. **No live policy or database was changed by this documentation audit.**

## November 20, 2026 — historical governance checkpoint and remaining checks

The two-JSON gate and release-workflow descriptions below record the November 20 checkpoint. The subsequent November 23 source-activation and release-governance sections supersede those historical descriptions.

- The single checked-in contracts are `schema/media-state-classification.json`, `schema/comp-report-policy.json`, `schema/media.sql`, `schema/settings-ui.json`; no runtime-specific duplicate policies.
- `AGENTS.md` and [POLICY-REGISTER.md](POLICY-REGISTER.md) require independent protection of both behavioral JSONs. The source adds the separate **Canonical policy JSON — review gate** to `validate.yml` and `.github/scripts/check_protected_policies.py` (fail closed on any protected-file diff), with canonical-contract validation. Workflow 01 checks source contracts and shared regression scripts before version stamping; submitting a Store update requires Extended Windows validation. These implement existing requirements, **not** new authority, and GitHub ruleset enforcement remains a separately verified setting.
- Source revisions and PostgreSQL/Windows *saved* policy revisions are different objects. A safe installed comparison reads policies without invoking seeding/updating loader functions. Do not silently replace a saved policy.
- Neither the retired root-native Linux instructions nor old PR acceptance reports belong in active `docs/`. Current supported source roots remain `build/Windows/` and `build/WEBGui/`, with release automation in `release/`.
- Do not request re-approval of settled Artist/Album colors. Record implementation drift, missing runtime evidence and owner decisions in the appropriate future PR.

## November 23, 2026 — owner-approved lifecycle and release-governance update

This ledger's November 20 references to Workflow 01 describe the *historical*
validation setup and do not designate today's active release path. The owner
approved `WEB-LIFE-001..009` in the normative [Policy Register](POLICY-REGISTER.md)
to govern WebGUI selection, queue/nonce, status, background-resource, search/COMP,
presentation and validation acceptance. See [Policy Index](POLICY-INDEX.md)
for source mapping and [AGENTS.md](../AGENTS.md) for the agent compliance boundary.

**Current process:** required PR checks in `.github/workflows/validate.yml`
perform the ordinary source and protected-policy review. Dedicated real-writer
CI routines are retired. Official Workflows 01–03 trust the exact dev-to-main
promotion, confirm the `main` identity, and retain asset Build Reports before
tagging or publication. Workflow 20 remains evaluation-only.

**Validation status:** documentation/source review only. This policy update
changes no runtime, workflow file, protected schema JSON, migration, live
database, media, CI enforcement rules or installed-client evidence. Existing
deployed validation limitations above remain open; new policy acceptance gates
must be checked against product implementation separately.

## November 23, 2026 — historical lifecycle proposal (before activation)

This section preserves the pre-activation evidence. The native lifecycle source activation followed; the source-activation section below records that checkpoint.

The owner requested a single new declarative lifecycle JSON under
`schema/lifecycle-policy.json` for **equivalent Windows and WebGUI behaviors**.
The [Policy Register](POLICY-REGISTER.md) enumerates the proposed common
`LIFE-001..009` requirements and retains the previously approved
`WEB-LIFE-001..009` browser/Python refinements. The
[Policy Index](POLICY-INDEX.md) and [Lifecycle mapping](lifecycle-policy.md)
identify each client source surface, without claiming identical implementation.

**Verified at this checkpoint:** the checked-in JSON has nine unique shared
requirements; the documentation identifies both supported runtimes and
existing Windows SQLite ownership / WebGUI PostgreSQL-local boundaries.
Read-only source inspection confirms both clients have distinct indexers,
queues, UI frameworks and catalog stores. No actual runtime consumer or
cross-database transport is introduced by this proposed specification.

**Required activation before declaring the lifecycle policy enforced:**
Windows and WebGUI must load and validate the same canonical JSON via their
native runtimes, with focused behavior-to-rule mapping, and the independent
policy-diff gate must protect the new JSON once it is in the accepted base.
No existing media-state/COMP gate weakening, implicit database write, catalog
migration, or startup network dependency is permitted. The owner requires
these prerequisites before downstream parity acceptance.

**Still not verified:** no production or credential-directory lifecycle
revision is seeded, and the shared semantic requirements have not received
installed-client parity acceptance. The source consumers and independent gate
described below do not create a migration or transport. Any future database,
mirror or installed-runtime change requires separate owner review; existing PR
validation and artwork-only media-writer safeguards remain in force.

## November 23, 2026 — shared lifecycle source activation evidence

The independently reviewed activation stage adds native local consumers and
extends protection after establishment of the canonical base:

- Windows embeds and validates the exact checked-in lifecycle JSON once before
  database/provider/catalog startup. Focused Rust tests reject invalid identity,
  runtime scope, rule order and WebGUI refinement mapping.
- WebGUI reads and validates the checked-in/container JSON once before Context,
  PostgreSQL, workers or providers. Focused Python tests prove fail-closed
  ordering and the same identity/scope/rule/refinement requirements.
- The independent canonical-policy diff gate now covers lifecycle policy as
  well as media-state and COMP. Focused negatives reject add, change, delete
  and rename while retaining `--no-renames` fail-closed behavior.
- Release-contract validation invokes the real Python lifecycle validator.
  Docker packaging includes the same checked-in JSON.

The protected JSON description and enforcement-state metadata were aligned to reflect source activation, temporarily restored without disabling enforcement, and then replayed under the permanent review mechanism. The native loaders and independent review gate remain active. All nine lifecycle rules, activation requirements and safeguards remain unchanged. See the active gate and native loaders in the [Policy Index](POLICY-INDEX.md).

This is source activation, not a database revision or installed parity claim.
No SQLite/PostgreSQL schema, policy singleton, credentials, catalog row, queue,
media or production service is changed. Current behavioral evidence and gaps
are listed in [lifecycle-policy.md](lifecycle-policy.md). Windows loading/revalidation
and WebGUI lifecycle behavior retain distinct validation boundaries.

## November 29, 2026 — permanent protected-policy revision governance

Historical evidence: a canonical label/lifecycle metadata change entered the
development branch despite the earlier gate failing on rerun. Owner review
was recorded separately; a merge does not establish whether GitHub required
that failed check. A governance bootstrap was merged before implementation.
The completed, separately owner-authorized governance mechanism removed the
stray intent marker without altering the then-accepted protected JSON.

The permanent process is specified in
[AGENTS.md](../AGENTS.md#permanent-canonical-policy-revision-review) and mapped
in the [Policy Index](POLICY-INDEX.md). Unapproved revisions fail closed; the
owner personally posts the exact gate-generated command after reviewing the
diff. Both canonical checks and ordinary applicable required validation must
pass on the exact reviewed head. Prior free-form approval is historical
evidence, not the machine-readable command. Verify repository required-check
settings and trusted workflow origin independently. Exact same-repository
dev-to-main promotion retains accepted validation and independent provenance.
No later success retroactively changes a failed historical check.

### Controlled revert and replay of canonical alignment

The owner required a controlled revert and fresh replay of the descriptive
alignment, preserving the original failure and independent governance. The
revert restored the six original source/test/schema/guide blobs and relevant
ledger descriptions without weakening the gates. The exact-head ordinary
[validation run 46315035095](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46315035095)
and independent [trusted review run 46315032971](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46315032971)
passed on attempt 2 after authenticated digest-bound owner approval.
The intermediate revert entered dev and was promoted to main. The fresh replay
restored the six aligned non-ledger blobs under the new review process.
This was source label and lifecycle metadata alignment, not application
classification or deployed parity. Individual review-specific approval and
historical sequence evidence remain in the repository review history.

## November 30, 2026 — independent canonical policy consumption assessment

**Baseline:** [dev source](https://github.com/scottia/S-P-L-I-N-E-D/tree/b33f6235af1aa5a61c5e3be1d969d5fe98ee84b5) and [main source](https://github.com/scottia/S-P-L-I-N-E-D/tree/9bede9a4a32e13aa12877485a0268cae8e6c0044) had the identical product tree `6e95f8e3bf0cc47613d6abd802b2f62ef3d02d18` at review. This independent source assessment is not a certification of an unmerged worktree or installed build. The three canonical behavioral JSONs ([media-state](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), [lifecycle](../schema/lifecycle-policy.json)) and normative register remain unchanged. Documentation alignment does not correct the recorded application findings. The subsequent owner-directed classification revision below supersedes the old intended default-Red and Cyan-frame semantics; the inspected source remains a historical baseline.

| Evidence layer | Assessment |
| --- | --- |
| Owner authority / normative policy | Established in AGENTS and Policy Register; no alternate authority in observed code or persisted policies |
| Canonical source protection | Review workflows and source validators exist; actual GitHub branch-protection settings not independently verified in this assessment |
| Structural native loading | Mapped, including local lifecycle validation and distinct PostgreSQL media-state / COMP revision delivery |
| Runtime property consumption | Divergent in identified paths; complete call-site and acceptance coverage not established |
| Installed active policy and evidence equality | Unverified; supplied media-state JSON differs descriptively from canonical source, not in ranked color ordering |
| Installed Windows/WebGUI parity | Unverified; source inspection and existing test names do not establish it |

The [Policy Index consumption map](POLICY-INDEX.md#canonical-policy-consumption-and-evidence-map) records property groups, native consumers, evidence and existing tests. Findings below are source review dispositions, not new approved policy IDs or automatic release/merge stop rules.

| Finding / priority | Observed evidence and disposition |
| --- | --- |
| GOV-001 / Critical review priority | COMP receiving completion: W `media_database.rs::persist_opposing_compilation_artwork` and G `services.py::_persist_opposing_comp_track` verify a digest and can record `embedded-existing` from indexed IDs. Sending COMP paths allow unresolved verified-write events. The receiving event does not explicitly establish originating authoritative completion. Source-level risk established; live false completion not reproduced. Application conformance review, no transport/ledger change authorized. |
| GOV-002 / High | Ordinary and COMP Album evidence: W `media_database.rs::load_snapshot` / `main.rs::album_policy_conditions` use local state/cache; W `override_coordination.rs::synchronize` reads writer coordination, not PostgreSQL embedded validation fields. G `catalog.py::_album_list_status_key` and browser card paths use PostgreSQL validation evidence. Equivalent evidence construction not established. Valid ordinary opposing provenance should already select Dark Grey; missing remote validation alone is not proof of any particular absent override. Common acquisition timing and transport remain owner review boundaries. |
| GOV-003 / High | W `main.rs::album_has_opposing_override` excludes curated whole-Album provenance; G `static/app.js::albumCardState` separately consumes applicable COMP-track overrides. W scoped card projection differs. Preserve the whole-Album vs track-scoped distinction; no broadened ownership or blanket frame exception. |
| GOV-004 / High | Documentation inconsistency: obsolete blanket COMP card override exclusions, red opposing Album frame/count wording and obsolete missing-Release-ID category generalization in browser guide, unsupported identical COMP execution claim in Windows guide and outdated lifecycle evidence descriptions. Aligned descriptive text to existing normative requirements; no source fix or new acceptance result. |
| GOV-005 / High | COMP name normalization and similarity: W `comp_report_policy.rs` lowercases and uses Levenshtein; G `comp_report_policy.py` casefolds and G `backend/splined_compilation_authority_policy.py::_artist_similarity` uses SequenceMatcher. Shared threshold does not imply equivalent result. Common fuzzy algorithm not specified; owner decision required for any new semantics. |
| GOV-006 / High | COMP score/grouping: W `compilation.rs` literals 100/95, fixed release-class rank and fixed presentation thresholds; G backend exact score literal 100, Work score/family order read from policy; browser fixed section threshold. Property-level behavioral binding remains open. |
| GOV-007 / Medium | Override rendering: W `ui/app.slint` uses classified status color for overridden border; G `static/app.js::albumCardState` reads `override_presentation.frame_color`. Default values may coincide. Complete banner/thumbnail/dot/preservation field binding not established. |
| GOV-008 / Medium | Owner-supplied runtime media-state JSON retains older Artist Yellow and Album Red labels; Windows typed serialization omits section descriptions and emits false auxiliary defaults. These differences do not establish a color-ranking defect or permission to replace a saved runtime revision. Read-only comparison of actual active source/revisions remains open. |
| GOV-009 / Medium | Validator differences: Rust COMP positive local/Recording limits lack Python's upper bound of 100; Python explicitly checks the final auxiliary Blue flag while the Rust parser defaults that field and checks dot order. The examined media-state parsers handle the legacy ID but do not explicitly reject every unknown nonlegacy ID. Accepted-input equivalence remains open. |
| GOV-010 / High | Property-to-production traceability: general source mapping extended by the consumption map. It is still an initial source map, not exhaustive call-site or tested conformance certification. |
| GOV-011 / High | Existing source-contract tests and protected JSON review prove narrower conditions than production behavior; normal Windows advisory is not native Rust/Slint behavioral acceptance. Actual installed conformance remains open. |
| GOV-012 / Medium | W `main.rs::coordination_retry_delay` returns one second on success, separate from the default 180-second database badge interval. Repeated coordination reads/persistence and associated work are a source-level workload concern; actual performance impact not measured. |

W = `build/Windows/src/` (or Windows UI when specified); G = `build/WEBGui/webgui/`. These findings distinguish approved behavior, source observations, runtime differences and genuinely unspecified evidence/algorithm decisions. No local or live database reads, writes, migrations, policy save, compile, or installed tests were performed for this assessment.

### Installed acceptance evidence still open

Reuse applicable accepted evidence on the exact reviewed build; do not count prior green CI or an unchanged JSON as installed acceptance. The existing LIFE-009 outcomes and Policy Register govern the following candidate verification matrix. This is an evidence checklist, not new policy or a request to run unrelated writer suites.

| Scenario | Evidence to retain / compare | Windows | WebGUI |
| --- | --- | --- | --- |
| Ordinary Artist Album, verified local completion | Current validation evidence, name, independent dots/frame/count | Unverified | Unverified |
| Ordinary Album, applicable opposing override | Current identity/revision/provenance, Dark Grey name/frame/dot and retained underlying completion | Unverified | Unverified |
| V/A Album and OST Album | Applicable category/Album identity, independent status, no unrelated Artist/COMP authority | Unverified | Unverified |
| Curated COMP, selected Artist vs full Fallback report | Scoped inventory, authoritative completion and preferred embedded dimensions | Unverified | Unverified |
| Curated COMP, applicable opposing track | Scoped override and retained completion; frame, dots, banner, preview and counts independently observed | Unverified | Unverified |
| Verified artwork with unresolved COMP identity | Publication permitted without manufacturing authoritative completion in either receiving client | Unverified | Unverified |
| SWAP/SAVE COMP, both directions, reversal, stale revision and later write | Exact verified track event/revision, retained original writer/digest and committed presentation | Unverified | Unverified |
| Navigation, report reopen, refresh and restart | Current evidence retained, stale response rejected; no unapproved ownership transfer | Unverified | Unverified |
| PostgreSQL unavailable and recovered | Validated local fallback, bounded nonblocking reconciliation, no manufactured completion | Unverified | Unverified |
| Policy activation and pinned operation | Actual active source/revision, semantic properties, operation snapshot and accepted changes | Unverified | Unverified |
| COMP matching, nondefault score/group settings | Equivalent admissible identity and result ranking on approved fixtures; no audio tag changes | Unverified | Unverified |

Capture exact source/build identity, active policy source and revision, deployment mode, relevant read-only evidence and observed result. No particular PostgreSQL read trigger, status-only synchronization mechanism, matching algorithm, schema revision, runtime change or release decision is authorized by this checklist. The owner-approved normative requirements remain in the [Policy Register](POLICY-REGISTER.md).

## November 30, 2026 — owner-directed classification revision

The owner supplied independent Artist/Album name and dot rules and COMP
Report track/opposing-state and COMP Album frame rules, then expressly
corrected the default-Red and obsolete Cyan card-frame behavior. The
[Policy Register](POLICY-REGISTER.md#comp-report-track-and-album-card-states)
records the resulting requirements. This is a documentation alignment
checkpoint, not a protected JSON revision or accepted runtime result.

| Surface | Revised requirement | Source gap / acceptance boundary |
| --- | --- | --- |
| Artist name | Evidence-backed Red only for nonzero applicable remaining-to-process Albums including COMP/Fallback; then Yellow/Purple/Green rank | Current media-state Artist Red condition and final default Red do not fully express the directed semantics; verify count/scope and no-match handling |
| Album name/dots | Red only explicit Incomplete/Error; Dark Grey > Red > Yellow > Purple > Orange > Green, independent dots; no unknown/default Red | Current ranked default and validators/classifiers still encode Red no-match; preserve all other applicable rules |
| Album Card Frames | Blue Pending Artwork replaces Cyan; no Red frame; other approved frames and counts independent | Existing native/browser frame/legend/validation paths require exact source alignment |
| COMP Track ROW | Blue, Green, Purple, Dark Grey; no rank, Red/Yellow/Orange or Album Track Embedding; only applicable opposing state or selected individual COMP action | Current COMP JSON lacks explicit row state and opposing-transition definitions; no new data transport selected |
| COMP Album frame | Applicable Green, Green/Purple, Dark Grey with OVERRIDE banner and Blue Pending Artwork; independent completion/dots | Exact mixed/pending/error treatment and scoped/full report aggregation require acceptance; explicit no-Red-frame instruction governs conflicting Red frame entry in supplied sheet |
| Override presentation | Retain applicable Dark Grey, OVERRIDE and independent evidence; owner directed removing the standalone block from intended revision | Existing media-state JSON still contains the block. Exact canonical replacement/property binding pending protected review; do not discard semantics |
| Lifecycle | Unknown or hydration never manufactures Red; preserve valid current evidence | Existing LIFE-006 acceptance still describes old Red no-match default; reconcile protected lifecycle contract as part of controlled revision |

The media-state rule sheet includes auxiliary Blue in a Green-name exclusion
while identifying it as an auxiliary dot only. Do not infer a new Green veto.
Initial unknown-name handling without a forbidden or fabricated color,
the missing-thumbnail Purple versus initial Blue boundary, and COMP
mixed-frame/report scope are unresolved acceptance details. The owner's
explicit no-Red-frame direction is retained; do not invent an error frame.

### Selected Artist and retained artwork — evaluation evidence

An evaluated source revision
[`64e25f520bea5437033bd0b1acb291e18ed31c44`](https://github.com/scottia/S-P-L-I-N-E-D/tree/64e25f520bea5437033bd0b1acb291e18ed31c44)
adds presentation-only leading-article alias grouping, scoped selected Artist
MBID propagation and selected Official release completion without a redundant
lookup, and retained Album-local WebP still derivation including case-variant
filenames. The owner reported successful refinement of multiple application
areas. Source inspection identifies the changed functions and focused
regressions in the [consumption map](POLICY-INDEX.md#selected-artist-authority-and-retained-webp-acceptance-paths).
The evaluation record reports successful selected-Artist and retained-WebP
test evidence; [validation run 46468997381](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46468997381)
is relevant reported evidence. These source changes do not appear in the
reviewed accepted baseline and are not certified as merged or installed
cross-client parity. The inspected evaluation revision has not yet changed
the protected classification JSONs or resolved the newly directed Red/Blue
and COMP frame/row alignment.

The proposed documentation may not be promoted as a consistent active
contract while the protected JSONs, validators, runtime consumers and
revised owner requirements conflict. Recheck the final accepted source and
reconcile the approved protected revision and evidence before review-ready
status. No native compile, runtime test execution, database state mutation,
COMP cross-database status change or merge/release authorization is part of
this documentation work.
