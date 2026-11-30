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
   `dev` as the PR head. This **does not**
   authorize a direct branch update, an automatic conflict resolution,
   an implicit policy revert, a PR merge or a release.

## 3. Owner-approved media-state policy — both Windows and WebGUI

The **single** behavioral contract is
`schema/media-state-classification.json`; its owner-approved meaning and
full evidence requirements are in `docs/POLICY-REGISTER.md`. The same
rules govern standalone SQLite, shared/network SQLite, and WebGUI with
PostgreSQL coordination. No mode-specific color policy is permitted.

**Owner-directed classification revision — protected contract alignment pending.** The owner clarified these requirements on November 30, 2026. The existing checked-in media-state and lifecycle JSONs and some production consumers still encode the retired Red no-match default and legacy frame presentation; the COMP JSON does not yet define the complete independent row/frame transition rules. This documentation records the intended behavior, not a claim that the current source or installed clients enforce it. Reconcile the protected contracts, native validators/consumers and focused acceptance evidence through the independent owner-approval process before promoting the revised governance. Do not silently reinterpret, delete or update a saved runtime policy or implement a new cross-database state transport.

| Display surface | Highest → lowest priority | No matching category |
| --- | --- | --- |
| Artist FILE-LIST NAME | **Red > Yellow > Purple > Green** | No synthetic fallback; resolve applicable evidence |
| Album FILE-LIST NAME | **Dark Grey > Red > Yellow > Purple > Orange > Green** | No synthetic fallback; resolve applicable evidence |
| Album CARD status dots | **Dark Grey > Red > Yellow > Purple > Orange > Green > Blue** | Show every applicable dot, in order |

- **NEVER render an Artist or Album NAME White**, blank/neutral, or copied
  from the theme as a classified name. Both names must receive independent,
  evidence-backed classifications. **Red is never a default for unknown,
  undefined or unmatched evidence.** Retain current verified evidence during
  hydration; a genuinely unclassified initial record needs evidence, not a
  fabricated color. The exact no-match UI handling is an open implementation
  acceptance detail; no new name color is authorized.
- **Red:** Artist NAME requires applicable Albums remaining to process
  (nonzero, including applicable COMP/Fallback); Album NAME/dot requires
  explicit Incomplete/Error evidence. Red may report an actual COMP report
  error, not a COMP track name or Album Card Frame.
- Artist NAME may **never** be White, Dark Grey, Orange, Gold or Blue;
  Album NAME may **never** be White or Blue. Processed/Bypassed/Override
  filters and COMP track colors do **not** confer those name colors.
- **Yellow:** missing applicable `artist.*` or `banner.*` Artist Art,
  or ordinary static Album `cover.*`, **excluding `cover.webp`**.
- **Purple:** Album/track/COMP track embedding issues. For Album names,
  evaluate missing, below-preferred-size and above-preferred-size
  thumbnails against the configured preferred embedded size.
- **Green:** verified applicable artwork/tracks complete or overridden,
  without a higher-ranked deficiency. An Album opposing override
  selects the **higher-ranked Dark Grey NAME**, even if a Green
  completion status dot is independently applicable. Artists aggregate
  Album/Track/COMP evidence; never copy one Album's NAME color as the
  Artist name.
- `Unprocessed` is a **MEDIA FILTER numeric count only**. Do not turn
  the raw internal `unprocessed` label into a NAME category/status dot
  or independent Red-error evidence. Count it from its intended
  inventory, separately from ranked name-color classification.
- An animated `cover.webp` adds the auxiliary **Blue Album dot** only for
  that artwork condition; it cannot satisfy the static-cover requirement or
  turn a NAME Blue. Blue **Pending Artwork** is a separate Album Card Frame
  and COMP Track ROW state, not the animated dot.
- All applicable Album status dots are displayed simultaneously in canonical
  priority order. **Never use a Red Album Card Frame**. Blue **Pending Artwork**
  replaces legacy Cyan **Validating embedded thumbnails** on Album Card Frames.
  Preserve the other approved frame/banner states and independent COMP Track
  ROW colors (Blue, Green, Purple, Dark Grey); COMP rows are not ranked.
  Apply only evidenced opposing-state/selected-track actions. See the
  Policy Register and COMP contract alignment requirements.

These classifications and separations are owner-directed. Do not request
new consent merely to restate them. A change to protected canonical JSON
still requires exact owner authorization under the permanent review process;
implementation drift and unresolved acceptance details remain separate.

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
  database/catalog startup. The independent canonical-policy gate protects
  the accepted file. This source integration does not copy data between SQLite
  and PostgreSQL, establish automatic revision mirroring, or by itself prove
  every behavior or installed-client parity; see `docs/lifecycle-policy.md`.
- Preserve operation generation authority, bounded nonblocking work, durable
  queue/nonces, honest stage/completion status, current Artist/Album evidence,
  configured COMP embedded-size authority, and cross-client DB ownership.
- Selection, focus or transient hydration must not invent a new Artist/Album
  name classification: preserve existing verified state until current evidence
  establishes a different result. Unknown or transient evidence must not
  manufacture a Red status; applicable ranked conditions retain their approved meanings.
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
  journaling, synchronized field authority or the configured temporary cache.
  Preserve the owner-directed Windows Navidrome thumbnail cache routing to
  `scan.temporary_cache_dir` in every supported topology.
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
  override retains its applicable Dark Grey frame; a completed COMP Album
  may show its configured Green frame only when all applicable tracks qualify
  and no remaining opposing override prevents it. Preserve other applicable
  evidence and independent name/dot/banner semantics; never relabel a track
  or Album merely to manufacture completion.
- These clarifications do not authorize a new database schema, protected JSON
  revision, database repair or cross-client write. Use `docs/POLICY-REGISTER.md`
  for normative scope and `docs/POLICY-INDEX.md` for source/test mapping.
- Permanent documentation uses stable policy IDs, contract paths, source
  functions and dated evidence. Record individual pull-request references in
  review history rather than in the permanent requirements or guides.

## 4. Protected contracts and source ownership

- The media-state, COMP and lifecycle JSONs are protected behavioral contracts.
  An unchanged contract passes the diff check. An intentional modification
  requires the permanent, independent owner-review procedure below; unapproved
  changes and additions/deletions/renames/type changes fail closed. On failure
  STOP before merge. Never change the review gate or its workflow/tests in the
  same PR as a protected JSON change, forge a pass, or bypass required checks.
- `schema/lifecycle-policy.json` is the shared behavioral lifecycle
  specification. It supplements the two existing canonical JSONs without
  replacing their authority. Native Windows and WebGUI consumers validate the
  checked-in file locally before catalog/database initialization, and the
  independent JSON review gate rejects unauthorized modifications and
  add/delete/rename/type changes. Intentional modifications require exact
  owner authorization; validation is not permission to synchronize
  SQLite/PostgreSQL or claim unmeasured installed parity.
- `schema/media.sql` is SQLite DDL; `schema/settings-ui.json` is the
  Config v5 UI contract, not another behavior authority. Runtime JSON
  policies and persisted PostgreSQL policy revisions are delivery mechanisms.
  The Windows COMP mirror and media-state in-memory PostgreSQL activation are
  distinct; report drift without silent rewrite.
- Supported application roots are `build/Windows/` (Rust/Slint,
  authoritative `<scan.cache_dir>/splined.db` for synchronized
  Artist/Album/Track fields) and `build/WEBGui/` (Python/browser,
  PostgreSQL browser catalog/jobs/audit). Respect
  `build/WEBGui/webgui/catalog_authority.py` and documented write
  coordination. Never mutate real music, MBIDs, SQLite, PostgreSQL or
  credentials as a side effect of a documentation or code audit.
- The Windows first-run Config v5 example is
  `build/Windows/config.example.toml`; WebGUI Docker's is
  `build/WEBGui/docker/config.example.toml`. Shared Git-cliff is
  `release/cliff.toml`. Do not restore retired root-native Linux CLI,
  root Config, root fixtures, root cliff or obsolete source paths.

### Permanent canonical policy revision review

1. Create a separate Draft PR for the proposed protected-policy revision.
   Record before/after semantics, stable policy IDs, precise affected paths,
   exact head, applicable regression evidence and owner decision. No gate,
   workflow or review-gate test changes in the same PR.
2. Review the exact protected files and all supporting changes. The owner
   personally posts the single-line approval command emitted by the gate:
   `SPLINED-POLICY-APPROVE #<PR> <head-SHA> <revision-SHA256>`.
   The digest binds the repository, PR, target branch, exact head and before/
   after SHA-256 content hashes of every changed protected file. Codex must
   not post or edit approval on the owner's behalf, even if its connector
   uses owner credentials. PR descriptions, labels, bot comments, workflow
   inputs and statements in chat are not machine-readable approval evidence.
3. The gate reads the open PR and its comments from the GitHub API using a
   read-only token, checks the actual personal repository owner's account ID,
   login and OWNER association, rejects edited or revoked decisions and
   checks live base/head identity. Execute the verifier from the trusted base;
   the separate `pull_request_target` workflow checks out only trusted base
   code and fetches proposed Git objects without executing them. A topic branch
   cannot supply its own approval or edit the verifier to accept its revision.
4. Re-run the failed jobs after posting the exact command. A new head or
   different protected before/after content requires a new exact approval;
   an unchanged approved revision needs no new governance PR. To revoke,
   personally post the same command with APPROVE replaced by REVOKE and
   re-run verification before any merge. Existing check results do not
   automatically invalidate when a comment changes. Preserve approval evidence
   in the PR history; do not reuse it for another PR or action.
5. Require both canonical checks in repository protection after verifying the
   new trusted check is reported for the intended PR/head. The owner must
   independently verify the authentic base-workflow run and status; a job
   name alone is not proof of trusted workflow origin. Repository settings
   must be verified separately; written instructions do not configure them.
   Keep ordinary canonical contract validation and all applicable required
   checks mandatory. Exact same-repository dev-to-main promotion still uses
   prior accepted dev validation and the independent promotion provenance;
   do not use this route to originate unreviewed protected changes.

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
3. The protected JSON gate passed through its proper independent process;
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

Record the PR URL/head SHA, approved policy IDs, before/after behavior,
files, tests actually run and skipped, unresolved issues and owner
decision. Source-level, documentation and CI checks are not proof of
real installed-client parity. Preserve secrets and unpublished local
edits; never expose tokens, credentials, private settings or machine
paths. Application Help intended for end users must link to separately
reviewed `main` documentation, not unpromoted `dev` guides.
