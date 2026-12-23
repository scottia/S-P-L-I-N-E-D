# S:P:L:I:N:E:D — mandatory Codex operating contract

**STOP: READ THIS FILE IN FULL BEFORE ANY REPOSITORY WORK.** These instructions
apply to Codex on `dev-v4`, `dev`, `main`, any topic branch, and any promotion PR.
They are mandatory agent instructions; actual prevention of direct pushes or
merges additionally requires GitHub-enforced rulesets. Never describe a
written rule as technically enforced unless its GitHub protection is verified.

## Governing branch for SPLINED v4

**Stage 1 scope.** The owner designated `dev-v4` as the exclusive v4 base,
starting from the accepted 3.0.56 functionality. Review [the eight stages](docs/splined-v4-design.md)
and [contract status](docs/SCHEMA-VALIDATION.md) before starting work. The
owner's direction applies now. Text in an open draft is proposed repository
wording until approved and merged. No stage authorizes its successor.

| Line | Authority | Delivery |
| --- | --- | --- |
| `dev-v4` | All v4 policy, documentation, application, validation and evaluation work | Draft PRs against `dev-v4`. Future Workflow 21 only. |
| `dev` | Existing v3 development and maintenance | Keep Workflow 20 and v3 development instructions unchanged. |
| `main` | Official production source and continuous release history | Workflows 01–03 only for approved publication. |

For v4 read a generic instruction to target `dev` as targeting `dev-v4`.
Historical references and concrete v3 workflow behavior retain their literal
meaning. Use the existing Draft PR for its scope, with a separate protected
policy draft as required. Do not create a new branch hierarchy, recreate or
reset `dev-v4`, or write directly to a long-lived branch. The intended v4
promotion is a protected `dev-v4` → `main` PR, with no intermediate `dev` step.
Follow [release management](docs/release-management-v4.md). No branch,
workflow registration or validator coverage is inferred from policy wording.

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

### Version references

The [3.0.56 tag](https://github.com/scottia/S-P-L-I-N-E-D/releases/tag/3.0.56)
resolves to `18e083f2576bfd3e31414d01c3405ca59b59ea35`. Compare v4 behavior
against that reference except for explicit owner amendments. At Stage 1 the
`dev-v4` base `bf4e5807dbdd44cda5f79a5b200d4c2684561bc1` retains 3.0.55
version strings. Record the distinction. Never stamp them during a policy review.

### Historical v3 Windows and WebGUI source reference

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
   `dev-v4` for v4 or `dev` for v3. GitHub requires a different branch/commit to open a PR:
   only a **minimal, nonbehavioral PR-intent/bootstrap commit** is permitted
   before opening the Draft PR. Remove the temporary intent file before
   requesting final review. Do not use bootstrap to change behavior.
2. **Open the Draft PR immediately**, before editing product code, policies,
   configuration, workflows, or permanent documentation. Record PR number,
   head/base branches and exact SHA. If a relevant Draft PR already exists,
   update that PR instead of making a duplicate.
3. All subsequent edits and test results belong to that PR's topic branch.
   NEVER push directly to `dev-v4`, `dev`, `main` or `dev-macos`, force-update an
   owner's branch, create undocumented commits, or bypass review.
4. PR description must disclose owner-authorized scope, policy IDs, all
   changed files, database/schema/policy impact, actual test results and
   gaps, remaining risks, and the specific next owner decision. Record
   material approvals in the PR; keep changes restricted to the agreed scope.
5. For v3 an owner-requested `dev` → `main` promotion may explicitly use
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
  conditions. Keep missing Artist Art (Cyan), missing COMP or Album Art
  for Type ALBUM (Yellow), missing only COMP Track Art for Type COMP (Magenta)
  and the separate COMP report pending row (Magenta) distinct. Raw Unprocessed filter counts are independent inventory.
- Use saved Enable and rank settings for rankable conditions. Dots and
  banners use fixed order. Preserve the relative order of the remaining rows.
  Retire every opposing-writer indicator, including disabled controls and counts.
  The [rendering test](.github/scripts/test_media_state_rendering.py) still
  binds the v3 presentation inventory. Retain `media-classification-settings.json`
  unchanged in Stage 1. Follow the [validation dependencies](docs/SCHEMA-VALIDATION.md#media-classification-settings)
  before activating that retirement. Keep tests separate from protected changes.
- Preserve configurable mixed/blinking treatments, the explicit WebP options and independent static-cover evidence.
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
- **ART-004 — Artist identity and credit resolution:** In connected mode use scoped Navidrome owners, roles and recording relationships. Apply the following local rules for standalone indexing and gaps without overriding verified imported edges. Both clients use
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
  remain distinct. Preserve COMP identity verification during local discovery.
- **UI-001 — Publish local progress immediately:** Header, Embedding Center,
  status bar and equivalent progress surfaces must update from newly committed
  local state without remote coordination polling. Never infer completion from a refresh or wait for a provider to publish local results.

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
batch orchestration and identity requirements. The retained v3 coordination fields await separate validated retirement. It grants
**no permission to write MusicBrainz IDs to audio files**. Never turn a
selected alternate cover or manually corrected identity into audio metadata.

All Windows and WebGUI media writers must stage and verify before publication.
If preservation is not provable, reject the write with the original untouched.
Keep the production guards and focused negative mutation tests available for
targeted development, but do not run dedicated real-writer routines as PR or
official-release jobs. Official Workflows 01–03 trust the validated development-to-main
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
- Keep current operation tokens, bounded nonblocking work, verified evidence
  through hydration, durable jobs and nonces, cancellation, accurate progress
  and selected source and size through readback. Classify from verified evidence.
  The shared outcome contract never grants access to another database.
- `LIFE-008` and `WEB-LIFE-008` now require independent catalogs. See
  [catalog authority](docs/catalog-authority.md). Both clients start fresh.
  Never open, copy, import, migrate, restore or reuse previous SPLINED records.
  Remove database sharing, SNAP, reconciliation, Compare and Apply Safe,
  PostgreSQL coordination, outboxes, opposing overrides, transfers and policy
  mirroring. Do not add cross-client file locks or simultaneous writer control.
  Preserve all single-operation verification and audio protections.

## 3d. Config v5, storage and sources

- Apply [Storage Architecture v4](docs/storage-architecture-v4.md) under
  `/v4_common`. Leave `v2_common` untouched. No legacy discovery or fallback.
  Use [Config v5](docs/config-v5-reference.md) and the applicable client example
  as implementation references. Retire obsolete controls. Keep local choices,
  theme and profile settings independent. Media State, Media Classification
  and COMP retain distinct functions. Pin the active policy for a job.
- Reuse verified physical artwork, Overview cards and locally validated v4
  associations before provider requests. Respect provider enablement, priority,
  [range policies](docs/source-policies-range-types.md), pinned selections and
  quality evidence. Preserve optional standalone operation. Scoped Navidrome
  metadata and optional plugin configuration never grant media-write permission.
- Review [policy dependencies](docs/SCHEMA-VALIDATION.md) before editing a
  reader. No compatibility defaults to simulate retired requirements. Stage 1
  authorizes documentation and compatible contracts only. Source, runtime,
  database, storage, workflow and version changes require later authorization.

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
- `schema/media.sql` is the SQLite DDL. `schema/settings-ui.json` documents
  Config v5 controls. Active roots are `build/Windows/` (Rust/Slint, SQLite)
  and `build/WEBGui/` (Python/browser, PostgreSQL). Use only each client's
  own store. [Policy index](docs/POLICY-INDEX.md) lists the current v3
  implementation seams. Never touch real media, databases or credentials
  during documentation or policy validation.
- Keep `build/Windows/config.example.toml`, `build/WEBGui/docker/config.example.toml`
  and `release/cliff.toml` in their existing locations. Do not restore retired
  root CLI, Config, fixture or release paths.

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
   plus all other applicable checks. Exact same-repository promotion from the applicable development branch to main
   uses prior accepted validation on that development branch and independent promotion
   provenance; do not use promotion to originate unvalidated protected changes.

### Non-negotiable audio write authorization

**AUDIO-INTEGRITY-001..006** in `docs/POLICY-REGISTER.md` bind all Rust/Slint Windows and Python WebGUI code. SPLINED is an **artwork-only manager, never an audio tagger**. The only authorized alteration to an audio file is its selected embedded front picture. ID3v2.3/v2.4 input must retain its original version and exact non-artwork frame/value/multivalue structure; no version conversion, tag normalization, MusicBrainz metadata rewrite or audio-stream alteration is allowed. When frame-level verification cannot prove preservation, the artwork operation must fail without replacing the original. Never add an exception based on existing code, MBID matching, or a successful artwork readback.

**COMP is a separate read/matching/artwork-selection policy.** Preserve
percentage bands, fuzzy recovery, authoritative identity checks, per-track
verification and batch revision pinning. The legacy COMP and Media State
files remain executable v3 inputs pending strict reader and gate alignment.
Do not edit them in Stage 1. Remove the obsolete fields only in a separate
protected revision after validation support. **Never write MusicBrainz tags.**

Dedicated Windows and WebGUI real-writer CI routines are retired by narrow
owner authorization. Do not recreate them as required PR or official-release
jobs. Preserve the fail-closed production guards and the focused negative test
fixtures for targeted maintenance, but ordinary PR validation owns source
quality and canonical policy review. Official Workflows 01–03 trust the exact
validated promotion to main and do not rerun source tests; their Build
Reports cover selected asset compilation, package identity and smoke results.
A standalone schema check, advisory, or Build Report does not weaken the
production rule that an unprovable audio write must leave the original intact.

### Production source integrity from v4.0.0

Commit the approved version before promotion. Validate both clients at that
revision. Require separate owner decisions for promotion and publication.
Verify the resulting `main` commit, version and tree against the approved
candidate. Tag that exact production commit with numeric `X.Y.Z` and bind
every published artifact to it. Stop on missing, inconsistent, occupied or
auto-incremented versions. No runner-only release preparation commit. Never
move, replace or delete a historical tag or asset. Preserve v3 release behavior.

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
   fresh initialization and isolation checks for v4. Keep migration and synchronization checks for applicable v3 work.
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
reviewed `main` documentation, excluding unpromoted development guides.
