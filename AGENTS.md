# S:P:L:I:N:E:D — mandatory Codex operating contract

**STOP: READ THIS FILE IN FULL BEFORE ANY REPOSITORY WORK.** These instructions
apply to Codex on `dev`, `main`, any topic branch, and any promotion PR.
They are mandatory agent instructions; actual prevention of direct pushes or
merges additionally requires GitHub-enforced rulesets. Never describe a
written rule as technically enforced unless its GitHub protection is verified.

## 1. Owner authority and non-negotiable preflight

1. Before any repository action, read `AGENTS.md` and the complete relevant
   owner-approved `docs/POLICY-REGISTER.md`, plus `docs/POLICY-INDEX.md`,
   `docs/SCHEMA-VALIDATION.md` and affected source/schema/workflow files.
   For lifecycle work, also read `docs/lifecycle-policy.md` and the current
   checked-in `schema/lifecycle-policy.json` alongside the register.
   This reading is the mandatory first action, not optional post-hoc review.
2. Identify the repository, base/head SHA, local uncommitted work, related
   existing PRs, owner-requested scope and stable policy IDs. Never destroy
   or overwrite uncommitted edits. Reuse an existing matching Draft PR.
3. Distinguish **approved policy** from **observed implementation**, old
   documents, tests, installed databases and guesses. Source and tests are
   evidence, not independent approval. Never choose one runtime's behavior
   over the owner's requirement or silently import stale `main` policy to
   supersede an approved `dev` correction.
4. For every affected technical or operator guide under `docs/`, verify its
   direct references to the governing `AGENTS.md`, `POLICY-REGISTER.md`,
   `POLICY-INDEX.md` and `SCHEMA-VALIDATION.md` (excluding self-links), relevant
   stable policy IDs, and applicable canonical contracts. Identify stale
   instructions and conflicts; documentation is descriptive unless the owner
   has expressly made it normative. Do not add, replace or silently reinterpret
   approved requirements in a guide. Update governance documents only in an
   explicitly owner-authorized separate documentation PR; do not treat an
   implementation PR, a merge or a green check as approval of a policy change.
5. Before a Draft PR exists, permitted activity is **read-only preflight**
   and the minimum GitHub setup needed to create that Draft PR. No
   application/source/documentation corrections, migrations, tests that
   mutate state, data repair, releases, or other substantive actions may
   precede the PR. If required information or access is missing, STOP and
   report it; do not work around the gate.

### Owner-approved Windows and WebGUI source reference

The immutable [SPLINED 3.0.55 release](https://github.com/scottia/S-P-L-I-N-E-D/releases/tag/3.0.55)
is the official owner-approved source reference for both clients. Use the
established numeric `X.Y.Z` release-tag convention.

| Reference | Verified value |
| --- | --- |
| Release tag | `3.0.55` |
| Release commit | `ef64c57cd9546fd7cba83bc1b253d4606c4d5472` |
| Synchronized `main` commit | `09058e4337a76274ae8dc73be32fb206cf4eae33` |
| Synchronized `dev` commit | `bfa137c2da0444772234dde039dedfb8639be94b` |
| Git tree SHA-1 shared by all three commits | `7a417c8253faa92dde699c4c30047ef626201883` |

These branch SHAs record the synchronized point at which the reference was
established. Use the tagged commit as the fixed comparison point as the
branches advance. Preserve owner-approved functionality, policies, workflows,
and presentation from 3.0.55. Changes to that behavior require explicit owner
authorization. Continue development through Draft PRs against `dev`.

Future audits must record the examined revision and distinguish these findings:

- **Newly introduced regression.** Cite evidence of changed behavior since
  3.0.55 and identify the introducing revision when the evidence supports it.
- **Existing accepted functionality.** Carry forward the owner's accepted
  behavior and its acceptance record. Reopen it only with explicit owner
  direction or evidence of a distinct regression.
- **Verified defect.** Record the reproduction and expected behavior. State
  whether the defect also occurs on 3.0.55 or when it first appeared, if known.
- **Documented policy discrepancy.** Cite the applicable policy ID and the
  conflicting observed behavior. Preserve the approved policy and the owner's
  prior decisions as written.

## 2. Draft PR must exist BEFORE implementation

1. Create a short-lived topic branch from the explicitly approved base,
   normally `dev`. GitHub requires a different branch/commit to open a PR:
   only a **minimal, nonbehavioral PR-intent/bootstrap commit** is permitted
   before opening the Draft PR. Remove the temporary intent file before
   requesting final review. Do not use bootstrap to change behavior.
2. **Open the Draft PR immediately**, before editing product code, policies,
   configuration, workflows, or permanent documentation. Record PR number,
   head/base branches and exact SHA. If a relevant Draft PR already exists,
   update that PR instead of making a duplicate.
3. All subsequent edits and test results belong to that PR's topic branch.
   NEVER push directly to `dev`, `main` or `dev-macos`, force-update an
   owner's branch, create undocumented commits, or bypass review.
4. PR description must disclose owner-authorized scope, policy IDs, all
   changed files, database/schema/policy impact, actual test results and
   gaps, remaining risks, and the specific next owner decision. Record
   material approvals in the PR; keep changes restricted to the agreed scope.
5. An owner-requested `dev` → `main` promotion may explicitly use
   `dev` as the PR head (for example, Draft PR #221). This **does not**
   authorize a direct branch update, an automatic conflict resolution,
   an implicit policy revert, a PR merge or a release.

## 3. Owner-approved Media Classification — both Windows and WebGUI

[Media State](schema/media-state-classification.json), [COMP](schema/comp-report-policy.json)
and [Lifecycle](schema/lifecycle-policy.json) define functional evidence.
[Config v5 Media Classification](schema/media-classification-settings.json)
defines the configurable presentation for both clients across all supported
database topologies. The [Policy Register](docs/POLICY-REGISTER.md) records
the December 2 decision that supersedes the earlier fixed palette and ranks.
Use the [Media Classification guide](docs/media-classification-settings.md)
for exact baseline labels, ranks, colors and visible positions.

- Evaluate indexed and verified evidence first. Preserve known evidence
  during loading and use theme text for unmatched Artist and Album names.
  Apply error presentation only to a defined error condition. Red is never
  an automatic fallback.
- Artist NAME aggregates applicable Artist, Album, Track and COMP evidence.
  Album NAME, FRAME, DOT and BANNER and COMP Track NAME each use their own
  conditions. Keep the ordinary Album NAME Cyan baseline separate from
  the pending COMP Album NAME Vivid Magenta and the pending COMP Track NAME
  Cyan baseline. Raw Unprocessed filter counts are independent inventory.
- Use saved Enable and rank settings for rankable conditions. Dots and
  banners use fixed order, and sharing-only OVERRIDE has no editable rank.
  Show applicable enabled dots together. The OVERRIDE DOT is a single
  non-blinking swatch with a Dark Grey baseline at position 2 when sharing
  is on. Hide sharing-only rows and compact DOT positions when sharing is off.
- Preserve verified opposing-writer evidence, configurable mixed/blinking
  treatments, the explicit WebP options and independent static-cover evidence.
  Disable Color changes the surface to its theme-aware neutral presentation.
  Baseline Reset restores its swatches. Neither action changes processing state.

## 3a. Owner-approved Artist presentation and physical Art

- **ART-001 — One visible Artist presentation:** duplicate normalized Artist
  names collapse to one visible Artist-list row. Different, duplicate, missing,
  or conflicting MusicBrainz Artist IDs on associated Albums do not create
  additional visible Artist rows.
- **ART-002 — Preserve Album identity:** presentation grouping is not a data
  merge or MBID rewrite. Preserve every distinct underlying Album association,
  credit and identifier, and display each distinct Album card once.
- **ART-003 — Resolve physical Artist Art across aliases:** inspect the bounded
  owned Artist folders and managed Artist-Art packages for every row in the
  presentation group. The canonical row's MBID or path cannot hide valid
  `artist.*` or `banner.*` saved under another grouped row.
- **ART-004 — Shared Artist identity and credit resolution:** both clients use
  one ordered catalog method while retaining native storage: (1) capture
  original local metadata evidence; (2) establish durable Artist identity and
  physical Album ownership; (3) resolve category overrides before folder
  classification; (4) resolve explicit multi-value credits, ordered MBID
  cardinality and positional associations before collaboration separators;
  (5) establish distinct ownership, Album-appearance and track-credit edges;
  (6) apply the shared catalog presentation normalization; (7) group normalized
  identities and resolve only locally evidenced, unambiguous aliases; (8) apply
  identical deterministic display-label precedence; (9) determine Artist
  membership eligibility; (10) apply secondary-provider enrichment without
  membership authority; and (11) apply equivalent typed search semantics and
  unique presentation/association counting. Preserve all durable keys, MBIDs
  and edges. Catalog presentation, search-token and COMP-match normalization
  remain separate namespaces; the independent COMP matcher is unchanged.
- **UI-001 — Publish local progress immediately:** Header, Embedding Center,
  status bar and equivalent progress surfaces must update from newly committed
  local state without waiting for remote coordination polling. Reconcile an
  opposing client asynchronously and never invent completion.

These are display and discovery rules only. Never merge or delete catalog rows,
rewrite MusicBrainz IDs, coalesce unrelated Albums, or scan an unbounded library
to make the presentation appear correct.

## 3b. Universal artwork-only media-write authority

The owner-approved `AUDIO-INTEGRITY-001..006` requirements in
`docs/POLICY-REGISTER.md` prohibit **every** non-artwork audio-tag mutation.
SPLINED is an artwork app, not a tagger. An embedded front artwork operation
may update the intended picture only; preserve incoming ID3v2.x version,
multi-value boundaries, unknown/custom frames, every MusicBrainz extended
field, non-front artwork and audio bytes. **Never convert an ID3 version**.

The independent `schema/comp-report-policy.json` retains fuzzy Artist/Recording
discovery, result percentage ranking, single-track COMP artwork selection,
batch orchestration, identity requirements and coordination rules. It grants
**no permission to write MusicBrainz IDs to audio files**. Never turn a
selected alternate cover or manually corrected identity into audio metadata.

All Windows and WebGUI media writers must stage and verify before publication.
If preservation is not provable, reject the write with the original untouched.
Keep the production guards and focused negative mutation tests available for
targeted development, but do not run dedicated real-writer routines as PR or
official-release jobs. Official Workflows 01–03 trust the validated dev-to-main
promotion and must not rerun source-test suites solely because a release is
selected. They validate the selected build, package identity and smoke result.
A source change that introduces audio-tag editing is prohibited; changing
tests, policy JSON or a workflow to hide it is not an approved fix.

**Immutable WebP source:** Existing `cover.webp` is read-only (including its
animation and exact bytes); the only permitted derivation is a separate static
`cover.jpg` still after an explicit artwork WRITE. Do not rename, remove,
overwrite or re-encode the original WebP. Require real Windows and WebGUI
folder-artwork tests that reject an attempted WebP replacement.

## 3c. Shared lifecycle contract and WebGUI-specific acceptance

- The owner-directed `LIFE-001..009` shared behavioral acceptance contract is
  defined in `schema/lifecycle-policy.json` and the authoritative
  `docs/POLICY-REGISTER.md`, with source and platform distinctions in
  `docs/lifecycle-policy.md`. It applies to **equivalent supported Windows and
  WebGUI operations**; it does not require identical code, job tables or UI.
- The separately approved `WEB-LIFE-001..009` rules remain WebGUI-specific
  refinements governing browser interactions, Python workers and
  PostgreSQL-owned operations. **GUI-only** remains the complete WebGUI
  application, not Windows Rust/Slint; shared `LIFE` outcomes do not broaden
  the scope of any existing WebGUI-only implementation PR.
- The JSON remains a **declarative behavioral contract**. Native Rust and
  Python consumers now load and fail-closed validate its identity, client
  scope, nine stable requirements and WebGUI refinement mapping before client
  database/catalog startup. The automated canonical-policy gate protects
  the accepted file. This source integration does not copy data between SQLite
  and PostgreSQL, establish automatic revision mirroring, or by itself prove
  every behavior or installed-client parity; see `docs/lifecycle-policy.md`.
- Preserve operation generation authority, bounded nonblocking work, durable
  queue/nonces, honest stage/completion status, current Artist/Album evidence,
  configured COMP embedded-size authority, and cross-client DB ownership.
- Selection, focus or transient hydration must not invent a new Artist/Album
  name classification: preserve existing verified state until current evidence
  establishes a different result. Apply the canonical ranking only when a
  defined condition has evidence.
- Preserve Windows-owned synchronized field authority. Unresolved cross-client
  data semantics require separate owner review, never unilateral policy edits.
- Do not amend `AGENTS.md`, normative policy documents or protected policy
  JSON merely because Codex implements or validates a product change.
  Owner-approved **separate documentation scope** is required; report policy
  differences and preserve normative wording while making application fixes.
## 3d. Config v5, source selection and cross-client coordination

- Use the validated Config v5 contract and the applicable client example.
  `schema/settings-ui.json` maps supported settings; it does not independently
  authorize behavioral changes. Preserve saved user settings and validated
  migration behavior; do not replace a user's settings with example defaults.
  See `docs/config-v5-reference.md` and `docs/source-policies-range-types.md`.
- Under `STATE-POLICY-001..003` and `LIFE-008`, Windows SQLite storage mode
  (`scan.sqlite_shared`) and optional PostgreSQL artwork coordination
  (`scan.postgres_coordination`) are independent. Do not require shared SQLite
  to coordinate with WebGUI, or let coordination change SQLite storage,
  catalog journaling or synchronized field authority. Media Classification
  sharing is a separate presentation choice.
- Windows uses its validated local media-state JSON (or embedded canonical
  default when no local policy exists) until PostgreSQL is authorized and its
  policy snapshots validate. An authorized PostgreSQL media-state revision
  activates in memory; do not read, create, overwrite or mirror a local
  media-state JSON as part of that PostgreSQL operation. A PostgreSQL settings
  save must return a validated revision before activation. Keep COMP policy
  delivery and revision pinning separate. Neither a policy revision nor a
  database connection grants catalog ownership.
- Respect configured provider enablement, priority, source-specific policy
  and strict content evidence; do not treat provider order, a URL, image size
  or automatic ranking as permission to bypass configured acceptance rules or
  the user's pinned selection. Refer to the source policy guide and the
  protected COMP contract; distinguish documented implementation behavior from
  any new owner-approved requirement. Provider identity, catalog identity,
  artwork selection and audio-write permission remain independent.
- Under `VISUAL-001..003`, `LIFE-004..009` and the protected COMP contract,
  distinguish ordinary Album artwork-write provenance from COMP-track
  SWAP/SAVE COMP presentation transfers. A swap preview is not a write;
  saving a transfer requires the selected verified track event and current
  revision. Preserve the original writer, digest, media and catalog authority.
  A later verified write supersedes a prior transfer. An opposing Album
  override retains its configured OVERRIDE frame. A completed COMP Album
  may show its configured completion frame only when all applicable tracks qualify
  and no remaining opposing override prevents it. Preserve other applicable
  evidence and independent name/dot/banner semantics; never relabel a track
  or Album merely to manufacture completion.
- These clarifications record owner-directed corrections in PRs #377, #378,
  #381 and #383, not authority for a new schema, protected JSON revision,
  database repair or cross-client write. Use `docs/POLICY-REGISTER.md` for
  normative scope and `docs/POLICY-INDEX.md` for exact source/test mapping.

## 3e. Storage Architecture v2 and materialized Artist presentation

- Keep the 62 approved Storage v2 directories and the 14 supplied Compose
  mappings in [the storage reference](docs/storage-architecture-v2.md).
  Derive v2 paths from the chosen Storage Root and honor supported explicit
  client directory preferences. Preserve documented non-v2 path resolution
  for legacy configurations. Use the approved owner-directed filename and
  database-reference reconciliation procedure for existing files.
- Keep the flat persistent v2 default thumbnail and Navidrome caches separate
  from disposable run assets. Prefer verified local artwork and the saved
  Artist Overview Card before provider retrieval, and retain verified
  fallback resources through provider failure. Under `ART-001..004` and
  `LIFE-001..003/007/008`, each resolved Artist presentation grouping can
  have one shared card. Current catalog evidence owns membership, category,
  override, completion and status projection.
- The [catalog authority guide](docs/catalog-authority.md) defines the
  read-only SQLite evidence boundary for WebGUI’s **Apply Library Changes**.
  New unowned media can be indexed from the WebGUI media mount while Windows
  is closed. Windows retains authority over synchronized fields. Verify live
  shared-catalog locking and matching retirement evidence before applying
  protected changes in PostgreSQL.
- Use [Config v5 Settings](docs/config-v5-reference.md) for client-specific
  Browse controls, portable Settings and Full Settings Backup. A password
  encrypts a full backup. Forgotten-password Reset is a confirmed deletion
  of the selected backup. Cancel keeps it.
- Merged [PR #448](https://github.com/scottia/S-P-L-I-N-E-D/pull/448) and
  [PR #449](https://github.com/scottia/S-P-L-I-N-E-D/pull/449) supply the
  approved implementation context. The [validation ledger](docs/SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview)
  records exact revisions and separates fixture, CI and installed evidence.

## 4. Protected contracts and source ownership

- The media-state, COMP and lifecycle JSONs are protected behavioral contracts.
  An unchanged contract passes the diff check. An intentional ordinary-file
  modification proceeds through the permanent automated validation procedure
  below; additions/deletions/renames/type changes fail closed. On failure STOP
  before merge. Never change the review gate or its workflow/tests in the same
  PR as a protected JSON change, forge a pass, or bypass required checks.
- `schema/lifecycle-policy.json` is the shared behavioral lifecycle
  specification. It supplements the two existing canonical JSONs without
  replacing their authority. Native Windows and WebGUI consumers validate the
  checked-in file locally before catalog/database initialization. The automated
  JSON review gate accepts ordinary-file revisions only when the canonical
  validators pass and rejects add/delete/rename/type changes. Validation is not
  permission to synchronize SQLite/PostgreSQL or claim unmeasured installed
  parity.
- `schema/media.sql` is SQLite DDL; `schema/settings-ui.json` is the
  Config v5 UI contract, not another behavior authority. Runtime JSON
  policies and persisted PostgreSQL policy revisions are delivery mechanisms.
  The Windows COMP mirror and media-state in-memory PostgreSQL activation are
  distinct; report drift without silent rewrite.
- Supported application roots are `build/Windows/` (Rust/Slint,
  authoritative `_db/sqlite/splined.db` under the chosen v2 Storage Root for
  synchronized Artist/Album/Track fields, with the configured database
  directory for supported non-v2 installations) and `build/WEBGui/` (Python/browser,
  PostgreSQL browser catalog/jobs/audit). Respect
  `build/WEBGui/webgui/catalog_authority.py` and documented write
  coordination. Never mutate real music, MBIDs, SQLite, PostgreSQL or
  credentials as a side effect of a documentation or code audit.
- The Windows first-run Config v5 example is
  `build/Windows/config.example.toml`; WebGUI Docker's is
  `build/WEBGui/docker/config.example.toml`. Shared Git-cliff is
  `release/cliff.toml`. Do not restore retired root-native Linux CLI,
  root Config, root fixtures, root cliff or obsolete source paths.

### Permanent canonical policy revision validation

1. Create a separate Draft PR for the proposed protected-policy revision.
   Record before/after semantics, stable policy IDs, precise affected paths,
   exact head and applicable regression evidence. No gate, workflow,
   canonical-validator or review-gate test changes in the same PR.
2. The required `Canonical policy JSON — review gate` executes the diff
   verifier from the trusted base, accepts modifications only when every
   protected path remains an existing `100644` JSON blob, and rejects
   additions, deletions, renames and file-type or mode changes.
3. The same required job runs the canonical media-state, COMP, lifecycle,
   SQLite DDL and Config v5 validators against the proposed head. Invalid
   contracts fail without any manual override. Changes to the gate, its
   workflow, canonical validators or gate tests require a separate PR from a
   protected JSON revision.
4. No owner approval/revocation comment, exact-head digest, GitHub identity
   lookup, token, workflow input or privileged trigger is accepted or required.
   Do not recreate one as a merge prerequisite or substitute check.
5. Repository protection requires the single automated canonical review gate
   plus all other applicable checks. Exact same-repository dev-to-main promotion
   continues to use prior accepted dev validation and independent promotion
   provenance; do not use promotion to originate unvalidated protected changes.

### Non-negotiable audio write authorization

**AUDIO-INTEGRITY-001..006** in `docs/POLICY-REGISTER.md` bind all Rust/Slint Windows and Python WebGUI code. SPLINED is an **artwork-only manager, never an audio tagger**. The only authorized alteration to an audio file is its selected embedded front picture. ID3v2.3/v2.4 input must retain its original version and exact non-artwork frame/value/multivalue structure; no version conversion, tag normalization, MusicBrainz metadata rewrite or audio-stream alteration is allowed. When frame-level verification cannot prove preservation, the artwork operation must fail without replacing the original. Never add an exception based on existing code, MBID matching, or a successful artwork readback.

**COMP is a separate read/matching/artwork-selection policy.** Preserve `schema/comp-report-policy.json` entirely, including percentage-based results, fuzzy Artist recovery, batch revision pinning, verified-write events and unresolved-authority coordination. **COMP must never write MusicBrainz metadata to any media file.** The same universal non-artwork metadata prohibition applies to ordinary Album thumbnail embedding. Keep the canonical media-state JSON, existing classifications, status dots and COMP-track colors unchanged.

Dedicated Windows and WebGUI real-writer CI routines are retired by narrow
owner authorization. Do not recreate them as required PR or official-release
jobs. Preserve the fail-closed production guards and the focused negative test
fixtures for targeted maintenance, but ordinary PR validation owns source
quality and canonical policy review. Official Workflows 01–03 trust the exact
validated dev-to-main promotion and do not rerun source tests; their Build
Reports cover selected asset compilation, package identity and smoke results.
A standalone schema check, advisory, or Build Report does not weaken the
production rule that an unprovable audio write must leave the original intact.

## 5. Required PR validation and merge stop conditions

**No PR merge until ALL of these are true:**

1. The Draft PR has been deliberately moved to review-ready, its exact
   head/base SHA and intended merge result are known, and mergeability is
   confirmed **without unresolved conflicts**. Recheck after every update.
2. **Every applicable required GitHub check** for the PR's latest
   head/merge result has **completed successfully** (not queued, running,
   failing, cancelled, timed out or stale). Skipped jobs count only when
   explicitly non-applicable; never misrepresent a skip as a pass.
3. The protected JSON gate and canonical validators passed through the required
   automated process;
   no failure was hidden by an exception or changed workflow.
4. Required application tests and evidence match the change scope.
   The Windows PR advisory is **NOT** a native Rust/Slint compile.
   Promotion/release acceptance requires separate relevant native
   Windows validation, WebGUI Python/JS/PostgreSQL/Docker validation,
   version reconciliation and, if affected, disposable-data
   migration/synchronization checks.
5. The repository owner explicitly authorized **this PR number and
   this merge action AFTER reviewing the results**. Do not auto-merge,
   assume approval from prior PRs, rely on silence, or treat a completed
   check as authorization.

If any condition fails, **STOP**, identify the blocker and update the
same PR through the approved review path. Do not merge first and repair
later. A release, Store submission or GHCR publication requires its
own explicit authorization after promotion.

## 6. Owner-scoped exceptions, never check bypasses

An exception requires Codex to **ask first**, naming the current PR
number/URL, branches/SHAs, exact restricted step, reason, impact,
risks and proposed checks. Only an explicit affirmative owner decision
for that particular PR and action is valid; record it in the PR.
Approval expires when that PR closes/merges/cancels and is not reusable.
An exception cannot silently broaden scope, circumvent actual GitHub
protections, bypass a failing check, or redefine owner policy.

Repository branch rulesets must independently require pull requests,
the protected policy check and appropriate other status checks,
prevent unauthorized direct updates, and disallow merge while required
checks are unsuccessful. `AGENTS.md` cannot itself configure or prove
these GitHub protections; confirm them in repository settings before
claiming mechanical enforcement.

## 7. Final evidence and security

Record the PR URL/head SHA, affected policy IDs, before/after behavior,
files, tests actually run and skipped, unresolved issues and owner
decision. Source-level, documentation and CI checks are not proof of
real installed-client parity. Preserve secrets and unpublished local
edits; never expose tokens, credentials, private settings or machine
paths. Application Help intended for end users must link to separately
reviewed `main` documentation, not unpromoted `dev` guides.
