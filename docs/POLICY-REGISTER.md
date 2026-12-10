# S:P:L:I:N:E:D — owner-approved policy register

**Authority:** The repository owner's instructions, reconfirmed November 20,
2026, with owner-directed lifecycle, Config v5 coordination and COMP
presentation clarifications through November 29, 2026, and the owner-authorized
retirement of independent manual policy approval on December 1, 2026. The rules below have **already been given and approved**. No repeat
owner approval is required to state or document them. The register is
normative; current code, test assertions, saved database copies and old
PR documents are not alternate policy authorities.

**Scope:** Artist/Album FILE-LIST **name colors**, ordered multiple Album
status dots, approved visual indicators, policy consistency across
deployment modes, shared Windows/WebGUI lifecycle behavior, safeguards for
changing shared policy JSON, Config v5 policy routing, cross-client catalog
and artwork-provenance boundaries, and the **artwork-only media-write invariant**
(both runtimes, including COMP).
For source and regression mapping see [POLICY-INDEX.md](POLICY-INDEX.md); for
implementation verification see [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md).
[AGENTS.md](../AGENTS.md) governs repository work. Operational guides explain
these requirements; they do not establish competing normative authority.

## Approved Artist identity presentation and saved Artist Art

These rules govern the visible Artist projection without changing catalog
identity or MusicBrainz data.

| ID | Approved requirement |
| --- | --- |
| `ART-001` | In the Artist listing, duplicate normalized Artist names collapse to one visible Artist presentation. Different, duplicate, missing, or conflicting MusicBrainz Artist IDs on associated Albums do not create additional visible Artist rows. |
| `ART-002` | Artist display grouping is not an Artist-MBID rewrite rule. Preserve distinct Album associations, per-Album identities and legitimate credits; display each distinct Album card once and never coalesce unrelated Albums. |
| `ART-003` | Discover saved `artist.*` and `banner.*` through the established bounded inventory/refresh path across every owned folder and managed package in the grouped presentation. A canonical row's missing Art, release MBID or Artist MBID cannot hide valid physical Artist Art stored under another grouped row. |
| `ART-004` | **Shared Artist identity and credit resolution.** Windows and WebGUI shall apply one ordered Artist catalog methodology while retaining native storage: **(1)** capture original local Album Artist, Track Artist multi-values, ordered MusicBrainz Artist IDs, Album identifiers, path and category evidence with provenance; **(2)** establish the durable Artist identity and exactly one physical Album owner from Album Artist MBID, otherwise normalized Album Artist name, using Track Artist and then physical folder only when Album Artist is absent; **(3)** apply an explicit Album-category override before configured folder classification; **(4)** resolve native multi-value credits first, then exact ordered MBID cardinality and positional associations, then exact owner-anchored evidence, and only then configured collaboration separators or strictly bounded filename inference; a nonzero mismatched MBID count cannot manufacture positions; **(5)** establish separate durable-owner, Album-appearance and positioned track-credit associations without reparenting; **(6)** apply the shared NFKC, Unicode-casefolded, alphanumeric catalog presentation normalization; **(7)** group equal normalized identities and resolve same-MBID/different-name aliases only from nonambiguous local owner or positionally paired credit evidence, never provider-only, absent or conflicting IDs; **(8)** select one deterministic local display label in this precedence: positionally paired local credit, MBID-bearing local Album Artist, greatest unique owned Artist-category Album evidence, stable durable-key tie-break, then stable normalized/exact-label tie-break; **(9)** establish membership only from an Artist-category owner or explicit eligible credit, while V/A, OST, fallback and curated-only evidence may enrich an already eligible presentation; **(10)** apply secondary-provider metadata or mapped appearances only after local eligibility and never as independent membership, alias or ownership authority; and **(11)** use the same complete presentation/alias vocabulary and Unicode search token for typed Artist search, and count unique eligible presentations and unique association edges from one inventory generation. Preserve every underlying key, MBID, conflict and Album/track edge. Catalog presentation identity, search token and the protected COMP match identity are separate namespaces; ART-004 does not amend the independent COMP matcher. Numerical equality alone is not acceptance evidence. |
| `UI-001` | Windows and WebGUI Header, Embedding Center, status bar and equivalent progress surfaces publish the newest locally committed state promptly. Remote coordination polling must not block unrelated rendering; opposing-client reconciliation remains asynchronous. |
| `SAFE-001` | Multiple MBIDs or duplicate visible rows are diagnostic evidence, not permission to rewrite identities or merge database rows. Preserve legitimate unrelated Artists and Album associations and report ambiguous mappings. |

`ART-001` groups the presentation key only. `ART-002` and `SAFE-001` preserve
the independent underlying PostgreSQL/SQLite rows and Album keys. This allows
one Beyoncé-style visible Artist entry to retain all distinct Albums and saved
Art without turning name equality into a destructive catalog operation.
`ART-004` is one cross-client method, not permission for client-specific
matching rules behind a common outcome statement. Both native implementations
must consume common conformance inputs and produce the same presentation
identities, deterministic labels, membership decisions and unique owner,
Album-appearance and positioned track-credit associations. Its catalog
presentation and search identities remain distinct from, and do not amend,
the independent COMP matching policy.

## Owner-confirmed configurable Media Classification (December 2, 2026)

The owner-approved [Media Classification Settings](media-classification-settings.md)
defines the combined typed key-name/track indicators, fixed DOT order, ranked
FRAME and COMP report rows, and five-column table. Both native clients
project the configured presentation from existing verified evidence.
Unmatched NAME evidence uses the theme foreground.

Media State, COMP, and Lifecycle remain authoritative for functional evidence
and engineering behavior. Config v5 Media Classification is authoritative for
enabled presentation conditions, user colors, and ranks. Rank 1 is highest.
DOTS, BANNERS, and OVERRIDE are non-rankable. Never infer functional state from
a displayed color.

The [presentation inventory and defaults](../schema/media-classification-settings.json)
define the exact labels, enabled conditions, saved ranks, colors, positions
and supported treatments. The [operator guide](media-classification-settings.md)
lists them with sharing ON and OFF. The ordinary Album NAME Cyan default,
Vivid Magenta pending COMP Album NAME, and Cyan pending COMP Track NAME are
independent configurable conditions. Unmatched NAME evidence uses theme text
without an automatic Red fallback. Enable, Disable Color, and Baseline Reset
are presentation controls.

## Approved Artist FILE-LIST name classification

The Artist name is an aggregate of applicable Artist Art, Album cover,
track-embedding and COMP-track evidence. Functional evidence is evaluated
separately from Album presentation and filter counts, then projected through
the current Media Classification Settings.

| ID | Approved requirement |
| --- | --- |
| `ART-COLOR-001` | Artist names use independent applicable Artist/Album Art and Album/Track/COMP evidence—not a copied Album color, filter count, or theme foreground color. |
| `ART-COLOR-002` | The Config v5 rows are Default, Missing Art, Mismatched Embedded Thumbnails, and Complete. The first enabled applicable condition by the current user rank wins. Retain verified evidence during hydration. |
| `ART-COLOR-003` | Colors are configurable `#RRGGBB` Settings values. Disable Color neutralizes presentation only and preserves states, colors, enabled rows, and ranks. |
| `ART-COLOR-004` | Missing-Art evidence includes applicable `artist.*` / `banner.*` or ordinary Album static `cover.*`; optional WebP treatment follows the explicit Settings option. |
| `ART-COLOR-005` | Embedding issues use verified Album, track, and COMP evidence. Their presentation precedence is the saved Settings rank, not source order. |
| `ART-COLOR-006` | Media-filter counts remain independent inventory values. They are never derived from the selected Artist presentation color. |

## Approved Album FILE-LIST name classification and dots

Album FILE-LIST names are independent of the Artist aggregate and of the
multiple dots shown on Album cards. Album, V/A OST, and Fallback/Curated
Compilation views consume the same saved Config v5 Settings.

| ID | Approved requirement |
| --- | --- |
| `ALB-COLOR-001` | Classify the Album NAME separately from the Artist NAME, frame, and its independently applicable dots. |
| `ALB-COLOR-002` | The ranked Settings rows are ordinary Default, pending COMP Default, Missing Art, Cover Present, Mismatched Embedded Thumbnails, Complete, and Error. Use current ranks after any enabled applicable sharing-only override. |
| `ALB-COLOR-003` | Colors and optional WebP presentation are configurable. Animated `cover.webp` evidence remains distinct from ordinary static-cover evidence. |
| `ALB-COLOR-004` | Embedded-thumbnail conditions use actual indexed/verified track evidence and the configured preferred embedded-art size; display colors do not establish the condition. |
| `ALB-COLOR-005` | Display every enabled applicable Album status dot. Dots are non-rankable; mixed pairs and blinking behavior come from the Settings contract. |
| `ALB-COLOR-006` | Missing art, incomplete/error, and completion remain distinct functional conditions. The rendered name, frame, and dots use current Settings rather than hard-coded CSS or source rankings. |

OVERRIDE is a non-rankable sharing-only condition. Sharing OFF hides its
rows and banner. Sharing ON enables presentation when verified opposing
application evidence qualifies. The OVERRIDE DOT is the fixed second
position when visible, with a single non-blinking Dark Grey baseline.
The remaining visible positions compact when sharing is off. Saved
classification ranks are independent of those positions.


## Approved configurable visuals

| ID | Accepted appearance |
| --- | --- |
| `VISUAL-001` | Album Card Frames use functional conditions from indexed evidence and configurable ranked presentation from Config v5, including mixed-color frames and Red error presentation. |
| `VISUAL-002` | Preserve configurable **COMPILED, FEATURED ON, SOUNDTRACK, VARIOUS, ARTIST**, and sharing-only **OVERRIDE** banners. Banners are non-rankable. |
| `VISUAL-003` | COMP Track rows retain COMP functional definitions while Config v5 owns enabled presentation, color, and rank. The baseline is Magenta 1, Purple 2, Red 3 and Green 4. The verified opposing-app override is fixed and unranked. |
| `VISUAL-004` | `cover.webp` remains independent evidence with explicit Settings options. The default-enabled Blue DOT blinks when the canonical cover is animated. The configured color cannot establish animation evidence. |

All surfaces retain independent functional evidence. A presentation change
does not edit catalog state, completion, coordination, or counted inventory.

## One canonical policy across every installation

| ID | Approved requirement |
| --- | --- |
| `STATE-POLICY-001` | Standalone Windows, Shared/Network SQLite, and WebGUI/PostgreSQL consume the same Config v5 Media Classification presentation contract. Database topology does not create another color/rank authority. |
| `STATE-POLICY-002` | `schema/media-state-classification.json` remains the functional policy/fallback contract. `schema/media-classification-settings.json` is the checked-in presentation inventory and Rev. 3 baseline. |
| `STATE-POLICY-003` | Functional policy delivery and COMP mirroring remain independent. Existing revisions must not overwrite saved Config v5 presentation choices or infer functional state from display colors. |
| `STATE-POLICY-004` | Media-filter counts remain inventory-derived. Enable, Disable Color, rank, Reset, themes, and sharing affect presentation only. |

For descriptive delivery, compare the
[Media State](media-state-classification-policy.md),
[COMP](comp-report-policy.md), and [Lifecycle](lifecycle-policy.md) guides
with their canonical files. The [validation ledger](SCHEMA-VALIDATION.md)
records prior PostgreSQL policy-delivery evidence. Rev. 3 changes presentation
authority only and leaves catalog authority intact.

## Config v5, source policies and cross-client authority

The following clarifications apply the existing policy IDs; they do not amend
protected JSON or establish a new settings schema. The owner-directed
coordination/routing corrections are recorded in [PR #377](https://github.com/scottia/S-P-L-I-N-E-D/pull/377) and [PR #378](https://github.com/scottia/S-P-L-I-N-E-D/pull/378), promoted through [PR #380](https://github.com/scottia/S-P-L-I-N-E-D/pull/380). Source selection details remain documented in [Config v5](config-v5-reference.md), [source policies and range types](source-policies-range-types.md) and the applicable canonical contracts. A descriptive source map is not independent approval of new provider behavior.

| Existing policy | Clarification / acceptance boundary |
| --- | --- |
| `STATE-POLICY-001..003`, `LIFE-008` | Windows local/shared SQLite storage and optional PostgreSQL artwork coordination are independent Config v5 choices. PostgreSQL authorization and validated policy snapshots are required before activating its media-state authority. Local fallback remains valid; the active PostgreSQL media-state snapshot is in memory, not a local mirror. COMP policy revision delivery remains independent. |
| `LIFE-002..003`, `LIFE-008` | In Storage Architecture v2, use the approved persistent `_shared/default_thumb_cache` and `_shared/navidrome` paths, separately from disposable run files. Keep the configured legacy cache resolver for supported non-v2 installations. SQLite sharing and PostgreSQL artwork coordination remain independent of cache routing. See [Storage Architecture v2](storage-architecture-v2.md). |
| `LIFE-007`, `ART-004`, `AUDIO-INTEGRITY-001..006` | Preserve configured source-selection and eligibility rules and the operator's pinned decisions. Provider metadata or artwork discovery does not create Artist membership, rewrite local identity or authorize audio-tag edits. Config v5 defaults, ranges, enablement, strict override, source override and fallback semantics must be evaluated against the applicable documented contract and source/test evidence; do not derive new policy approval from a current implementation. |
| `LIFE-008`, `WEB-LIFE-008`, `SAFE-001` | Windows SQLite owns designated synchronized Artist/Album/Track fields. WebGUI PostgreSQL owns its local jobs, audit, validation and coordination evidence; standalone WebGUI retains its own catalog behavior. Reconciliation, refresh, validation and artwork presentation cannot transfer protected field ownership or silently create new Windows-owned identities. See [catalog authority](catalog-authority.md). |

### Storage, Artist presentation and Settings

The approved cross-client changes come from merged
[PR #448](https://github.com/scottia/S-P-L-I-N-E-D/pull/448) and
[PR #449](https://github.com/scottia/S-P-L-I-N-E-D/pull/449). Apply them
under the existing identifiers.

| Existing policy | Approved behavior |
| --- | --- |
| `ART-003..004`, `LIFE-002..003/008` | Use the 62-directory v2 layout, the 14 supplied Compose mappings and canonical shared filenames. Existing-file corrections are owner-reviewed and reconcile applicable database references before retiring redundant verified bytes. Keep independent directory preferences, native catalog authority, and protected queue and backup evidence. |
| `ART-001..004`, `UI-001`, `LIFE-001..003/007/008` | Reuse one materialized Artist Overview Card per resolved Artist presentation grouping. Prefer current local artwork and verified cached presentation before provider retrieval. Keep verified fallback resources through outages. Current catalog evidence still supplies classification, membership, overrides and completion. |
| `LIFE-008..009`, `WEB-LIFE-008..009`, `SAFE-001` | WebGUI applies eligible library changes with Windows closed. For protected Windows records, use the applicable read-only SQLite evidence and exact identity/path checks. Preserve ambiguous records, manual categorization and retirement history. |
| `STATE-POLICY-001..004`, `LIFE-007..009` | Preserve independent Config v5, directory, sharing and backup choices. Windows Database Access sits under Advanced Library & Files. Portable Settings excludes credentials and machine paths. A Full Settings Backup accepts an optional password. Forgotten-password Reset requires confirmation to delete the selected file, can create a replacement, and offers Cancel. Enhancement resets change their respective preset values without granting artwork-write authority. |

The [source map](POLICY-INDEX.md#storage-v2-and-settings-source-map) covers
the production implementations. The [validation ledger](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview)
distinguishes native and browser fixtures, exact-head CI and installed observations.

### Album overrides and COMP presentation transfers

The owner requested reversible SWAP COMP / SAVE COMP in [PR #383](https://github.com/scottia/S-P-L-I-N-E-D/pull/383). [PR #381](https://github.com/scottia/S-P-L-I-N-E-D/pull/381) addresses verified completion and override-frame priority. Apply these decisions within existing `VISUAL-001..003`, `LIFE-004..009`, `WEB-LIFE-004..009` and COMP constraints:

- Ordinary Album opposing-writer provenance and COMP-track presentation transfer are distinct. Preserve Album Dark Grey override priority when applicable, independently of status dots and file-list classification.
- SWAP previews selected verified tracks; SAVE commits the presentation transfer only against the exact verified write event and expected current revision. Reversal is report-scoped; stale or invalid selection must not publish a transfer. Preserve original writer, artwork digest, media, and catalog ownership. A new verified write supersedes the earlier transfer.
- When all applicable COMP tracks qualify and remaining opposing overrides have been transferred, the completed COMP Album may use its configured Green frame. Pending artwork or a remaining opposing override retains its applicable presentation. Do not suppress independently applicable dots, rewrite audio metadata, or manufacture completion merely from a swap.
- Source-level tests and approved implementation scope do not certify installed parity. Verify both transfer directions, stale revision rejection, reversal, later-write supersession and completion/override projection on the exact reviewed source, using disposable data where necessary.

## Artwork-only audio integrity — permanent owner-approved contract

S:P:L:I:N:E:D is an artwork application, **never an audio metadata tagger**.
Its sole authorized *audio-file* mutation is embedding an approved front-cover
picture. Eligible Albums use the preferred embedded thumbnail size in Settings;
Curated Compilation COMP writes remain single-track events under the existing
separate `schema/comp-report-policy.json`. Folder/Artist artwork files are
managed separately and do not authorize any audio-tag edits.

**Retained WebP source rule:** An existing `cover.webp` is immutable source
artwork, never a replacement or cleanup target. Its original bytes and animation
remain intact; an explicit WRITE Cover may derive a separate static `cover.jpg`
still, and audio embeds use independently prepared static thumbnails. An attempt
to overwrite an existing WebP with different content must fail before any
publication. This file-artwork rule is independent of the ID3/audio integrity gate.

| ID | Mandatory product rule |
| --- | --- |
| `AUDIO-INTEGRITY-001` | The only permitted audio-file mutation is approved front artwork; all text, custom, MB extended and other non-artwork tags are immutable. |
| `AUDIO-INTEGRITY-002` | Preserve the exact incoming ID3v2.x version (including v2.4), field/frame data, separate multivalues, non-front pictures, and every MusicBrainz tag. ID3 support does **not** permit any version conversion, reserialization changes, slash joining or normalization. |
| `AUDIO-INTEGRITY-003` | Write only to a staged copy and compare its full non-artwork metadata and audio stream against the original **before** replacement. Any mismatch, unreadable tag, or unsupported verification must fail closed without replacing the original. |
| `AUDIO-INTEGRITY-004` | Enforce the same restriction in Windows Rust/Lofty and WebGUI Python/Mutagen across Album thumbnail queues, COMP/Fallback, and all supported audio containers; a selected COMP track's artwork may change, never its metadata. |
| `AUDIO-INTEGRITY-005` | Explicitly prohibit **all** MusicBrainz Recording/Artist/Release and extended-tag writes in COMP. Alternate covers, fuzzy matches, Artist/Recording lookup and manual ID edits are search/session/database information only. Preserve the separate COMP policy's percentage bands, completion authority, pinned revisions, reporting and coordination flags. |
| `AUDIO-INTEGRITY-006` | Production writers remain fail-closed and focused negative mutation fixtures remain available for targeted maintenance, but the dedicated Windows and WebGUI real-writer CI routines are retired by narrow owner authorization. They are not PR or official-release gates. Official Workflows 01–03 trust the exact validated dev-to-main promotion without rerunning source tests, then record selected asset compilation, package identity and smoke results in their Build Reports. Workflow 20 remains evaluation-only. A failed or unprovable production artwork write must still preserve the original file. |

These rules authorize **no additional tag editing**. They do not rewrite either
protected JSON contract. COMP `publish_verified_artwork_write=true`,
`publish_unresolved_identity_write=true` and
`completion_requires_authoritative_ids=true` remain unchanged: valid artwork
can be published while identity is unresolved, without a successful completion
record or any audio MBID write. Media State continues to govern functional
evidence while Config v5 governs presentation; a failed staged write cannot
produce completion or verified-write coordination regardless of its color.

## Shared Windows/WebGUI lifecycle contract — owner-directed review (November 23, 2026)

The **common lifecycle source contract** is
[`schema/lifecycle-policy.json`](../schema/lifecycle-policy.json). It defines
equal **behavioral acceptance outcomes** for equivalent supported operations
in Windows Rust/Slint/SQLite and WebGUI Python/browser/PostgreSQL, without
requiring identical UI code, token/queue primitives, or database engines.
See [Shared lifecycle policy](lifecycle-policy.md) for runtime source mapping,
native differences, acceptance and deployment limitations.

| ID | Shared acceptance requirement | Evidence required |
| --- | --- | --- |
| `LIFE-001` | **Current operation ownership.** Use client-native generations, tokens or equivalent ownership to prevent superseded search, selection, preview, report, and queued decisions from committing stale UI state. | The newest valid selection or operation wins even when asynchronous responses complete out of order. A stale result cannot overwrite the current Artist, Album, artwork, report, status, or queue decision. Safe navigation remains available; only conflicting actions are blocked. |
| `LIFE-002` | **Usable catalog before secondary work.** Publish already indexed/published Artist and Album presentation promptly; defer unrelated thumbnail decoding, remote metadata/provider results, coordination and full candidate inspection. | The initial usable list and selected overview do not await unrelated secondary work. Equivalent direct and related-Artist navigation converge on the correct current identity. Startup and selection responsiveness are compared against accepted measured baselines, without inventing fixed latency requirements. |
| `LIFE-003` | **Bounded background work.** Bound parallel discovery, thumbnail, polling, probe, search and coordination work; coalesce identical requests and supersede or cancel obsolete work using each client's mechanisms. | No overlapping duplicate requests or unbounded polling loops. Background activity becomes idle or backs off and cannot starve interactive work. Retries do not manufacture new processing or ownership events. |
| `LIFE-004` | **Durable queue and decision integrity.** Represent eligible discovery, selection, staged, running, review, verification and terminal states according to each client's authoritative queue. Never treat a stale or invalid decision as valid. | Queued or staged work has a visible next state, explicit decision, or terminal outcome; it is not indefinitely stranded behind a hidden gate. Cancelling or changing context reconciles pending UI against authoritative durable work. A stale or duplicate action cannot skip extra Albums, bypass nonce/token validation where required, or publish an unverified result. |
| `LIFE-005` | **Phase-accurate progress and completion.** Progress belongs to its active operation and reflects observed work; staging/ready, embedding, verification, successful completion, cancellation and failure remain distinct. | A late provider, index or coordination message cannot overwrite newer operation status. Only verified media/artwork outcomes appear completed or GREEN; staging alone never claims embedded completion. Where available, report current item, processed/total counts and final outcome without blocking the client. |
| `LIFE-006` | **Evidence-preserving visual classification.** Preserve independent Artist NAME, Album NAME, frame, Album CARD dot, and COMP-track functional evidence while switching views or incrementally hydrating details. | Selection, focus, and transient hydration preserve verified evidence. Configured colors and ranks affect presentation only. Both clients project enabled DOTs, FRAMEs, banners and COMP rows from verified evidence. The first Key column and Media Filter use the same typed indicators and selected-Artist counts. |
| `LIFE-007` | **Deterministic search, COMP and thumbnail authority.** Keep Artist search typed to Artists, Album search typed to Albums, and selected COMP/Album decisions pinned through discovery, artwork preparation and verified write, respecting the canonical COMP policy and configured preferred embedded dimensions. | No stale lookup reopens a completed discovery phase or replaces an accepted selected result. Applicable COMP or Album writes derive their embedded square image at the current configured preferred side (1200 px is the default, not a fixed policy). No non-artwork media metadata mutation; preserve immutable source WebP and the artwork-only verification gate. |
| `LIFE-008` | **Database ownership and validation provenance.** Maintain Windows SQLite authority for designated synchronized Artist/Album/Track fields and PostgreSQL ownership of WebGUI-only jobs, validation, audit and coordination; lifecycle progress or a refresh is not a transfer of authority. | No client silently rewrites the other client's protected catalog ownership fields to clear a notice or appear complete. Revalidation/completion notices derive only from the actual successfully validated work; cancelled, failed and unseen records are not claimed as verified. This JSON is a behavioral contract only: it is not database synchronization transport, schema migration or a new data owner. |
| `LIFE-009` | **Shared acceptance without identical implementations.** Equivalent supported Windows and WebGUI workflows must meet the same outcome and failure-boundary acceptance criteria while retaining native UI, job/queue, database and cancellation implementations. | Focused tests cover applicable normal, delayed, stale, double-click, cancellation, restart/recovery and terminal cases. Measure and document genuine runtime parity or deviations independently; a green unit test alone does not prove installed parity. Verify shared settings revision handling, launch zeros, lock behavior and typed filtering in both clients. |

The `WEB-LIFE-001..009` clauses below remain **owner-approved
WebGUI-specific refinements**. The shared `LIFE-001..009` clauses apply to
both clients where an equivalent operation exists, rather than copying
WebGUI's browser/nonce implementation into Windows. Shared lifecycle behavior
does **not** move synchronized catalog ownership: Windows SQLite remains
authoritative for designated Artist/Album/Track fields; PostgreSQL retains
its own jobs, audit, revalidation evidence and coordination roles.

**Activation status:** The accepted shared JSON is locally loaded and
fail-closed validated by native Rust and Python consumers before client
database/catalog initialization. The automated canonical-policy review gate
protects it in addition to the existing media-state/COMP files. Focused tests
verify identity, client scope, ordered rule IDs, WebGUI refinement mapping and
add/change/delete/rename rejection. This activates the source contract; it is
not a claim of completed behavioral or installed parity, automatic policy
mirroring, or SQLite/PostgreSQL synchronization. See
[lifecycle-policy.md](lifecycle-policy.md) for evidence and remaining gaps.
## Approved WebGUI lifecycle and interaction contract (November 23, 2026)

**Authority and scope:** The owner approved `WEB-LIFE-001..009` as permanent WebGUI-specific acceptance refinements. The accepted shared `LIFE-001..009` above specify equivalent outcomes on both supported clients. In this context, “GUI-only” refers to the `build/WEBGui/` browser UI, Python backend, processing workers and PostgreSQL-owned operations; it does **not** automatically authorize Windows source changes or edits to Windows-owned synchronized fields.

These rules **supplement**, but do not alter, `ART-*`, `ART-COLOR-*`, `ALB-COLOR-*`, `VISUAL-*`, `STATE-POLICY-*`, `UI-001`, `AUDIO-INTEGRITY-*`, or the protected JSON contracts. An implementation proposal in a PR does not become owner-approved policy merely because code or tests suggest it.

| ID | Approved lifecycle requirement | Acceptance / regression criteria |
| --- | --- | --- |
| `WEB-LIFE-001` | **Operation generation authority.** Each search, selection, preview, report, and processing decision retains its own current generation/token; late or superseded responses cannot change current state. | Rapid clicks, reversed network response order and changing Artists/Albums leave the latest valid Artist, Album, queue decision, preview and status in control; only unsafe conflicting actions are disabled. |
| `WEB-LIFE-002` | **Immediate usable presentation.** Publish indexed Artist lists and selected Artist/Album projections before unrelated thumbnail, provider, COMP, metadata, or coordination hydration. Direct and Similar Artist selection share the same bounded projection. | The usable list/overview renders without awaiting secondary operations; measured performance must not regress from an accepted baseline. No speculative hard latency guarantee is created. |
| `WEB-LIFE-003` | **Bounded asynchronous requests.** Coalesce identical calls; debounce applicable queries; cancel/supersede stale operations; limit concurrent requests and background retries, probes, thumbnails, and coordination polling. | No uncontrolled request fan-out, overlapping identical polls or permanent one-second loops; low-priority work becomes idle and cannot starve interactive work. |
| `WEB-LIFE-004` | **Authoritative queue and decision lifecycle.** Album/COMP discovery, selection, staging, queued/running work, verification and terminal states must follow the applicable durable worker/nonce authority. | No hidden decision gate or stalled staged Album; a stale SKIP/review prompt reconciles to current durable state without reusing an invalid nonce, bypassing protection, or skipping more than one Album. |
| `WEB-LIFE-005` | **Accurate status ownership and completion.** Only the current operation may own progress/status; staging/ready is distinct from successfully embedded and verified completion. | Late index or coordination responses cannot restore old busy text; each phase transitions to correct active/ready/verified/cancelled/failed state with available Album/track counts and current path. Green completion is never inferred from staging alone. |
| `WEB-LIFE-006` | **Canonical Artist/Album presentation.** Preserve ART-COLOR, ALB-COLOR, VISUAL, and STATE-POLICY functional evidence while applying current Config v5 presentation. Selection, focus, and partial hydration must not discard valid indexed evidence or manufacture an unsupported classification. | Classification follows current verified evidence across navigation and rendering. Retain verified classification during transient loading. Enable/Disable Color/rank changes do not rewrite evidence. Staged Album indicators preserve all enabled independently applicable dots. |
| `WEB-LIFE-007` | **Deterministic search and COMP stages.** Artist Search returns Artist results; Album Search returns Album results. MusicBrainz/COMP discovery, result choice, artwork preparation and writing are separate stages; respect pinned COMP policy and existing limits. | Current Artist/Album identity stays pinned; stale discovery cannot restart after accepted selection; COMP writes prepare and verify the configured preferred square thumbnail size (1200px is a default, not a fixed requirement), preserving all non-artwork metadata. |
| `WEB-LIFE-008` | **Cross-client database authority.** WebGUI indexing, revalidation, coordination and background operations must preserve authoritative synchronized fields and distinguish verified local evidence from ownership changes. | No WebGUI-only lifecycle operation silently rewrites Windows-owned fields or claims validation without evidence; any unresolved cross-client authority conflict requires separate owner review before implementation. |
| `WEB-LIFE-009` | **Focused lifecycle acceptance.** Every affected change must prove the relevant normal, slow, superseded, cancelled, restarted, recovered and terminal transition paths. | Attach focused tests/evidence to the behavior PR, including stale responses, double-clicks, selection color stability, queue nonce recovery, bounded polling and UI status. Reuse accepted evidence and avoid unrelated build-only reruns; a product PR may not automatically amend owner policy. |

**Policy governance:** Codex may audit and implement owner-approved application corrections in the designated behavior PR, but **must not edit this register, `AGENTS.md`, `POLICY-INDEX.md`, other normative documentation, or protected policy JSON as an automatic side effect of product work**. A separate, explicit owner instruction and review scope are required for policy/documentation revisions. Policy conflicts are reported, not silently repaired by changing the contract.

## Protected behavioral policy JSON

**Automated gate:** All three protected behavioral JSONs remain subject to
fail-closed validation. Unchanged files pass. Intentional ordinary-file
modifications proceed without a manual owner-approval comment only when the
trusted-base diff check and canonical contract/schema validators pass;
additions, deletions, renames and file-type or mode changes remain rejected.
Protection is a validation boundary, never a SQLite/PostgreSQL replication
mechanism or blanket authorization to revise policy.

| ID | Approved safeguard |
| --- | --- |
| `GUARD-001` | Protect **both** `schema/media-state-classification.json` and `schema/comp-report-policy.json` in the automated canonical-policy PR gate. Existing ordinary-file modifications are eligible for the current canonical validators; additions, deletions, renames and file-type or mode changes fail closed. |
| `GUARD-002` | A failed check directs Codex to `AGENTS.md`, this register and [POLICY-INDEX.md](POLICY-INDEX.md). It **does not automatically revert** files, permit an invalid contract, or allow a skipped/failing validator to stand in for a pass. |
| `GUARD-003` | Canonical revision validation is automated and auditable through the required `Canonical policy JSON — review gate`, which executes the trusted-base diff verifier and current contract/schema validators. No exact-head owner comment, approval/revocation command, identity lookup, token, workflow input, privileged event or replacement manual approval mechanism is accepted or required. Repository rulesets and general merge authorization remain independent of technical validation. |
| `GUARD-004` | Protect `schema/lifecycle-policy.json` through the same automated gate after its accepted seed. Add, delete, rename, file-type or mode changes fail closed, while native Rust and Python readers validate the exact checked-in identity, runtime scope, stable `LIFE-001..009` order and WebGUI refinement mapping without creating database synchronization. |

### Permanent canonical policy revision validation

An existing protected ordinary JSON file may be deliberately revised through a
separately scoped Draft PR and the automated procedure described in
[AGENTS.md](../AGENTS.md#permanent-canonical-policy-revision-validation). The
required job executes the verifier from the trusted base, confirms protected
paths remain existing `100644` JSON blobs, and then validates the proposed
media-state, COMP, lifecycle, SQLite DDL and Config v5 contracts. Never change
the gate, its workflow, canonical validators or gate tests in the same PR as a protected JSON
revision. A successful validation does not authorize merge, promotion, saved
runtime policy replacement, catalog repair or deployment.

The automated gate and ordinary owner merge authority are the current
process. The [historical ledger](SCHEMA-VALIDATION.md#current-review-gate-and-historical-evidence)
records [#411](https://github.com/scottia/S-P-L-I-N-E-D/pull/411) and its
promotion to `main`. The [protected metadata inventory](SCHEMA-VALIDATION.md#protected-lifecycle-metadata-tracked-separately)
identifies remaining historical descriptors in the Lifecycle JSON. Any edits
to those fields require a separate protected-file PR through the automated
validation procedure.

## Codex governance — active in AGENTS.md

See the mandatory [AGENTS.md](../AGENTS.md) operating contract and the [policy-to-source index](POLICY-INDEX.md); this register remains the normative behavioral authority.

The owner directed mandatory **topic branch → Draft PR** rather than
direct commits to the long-lived branches. The owner may authorize a
specific exception **only after Codex asks**, identifying the current PR
and exact action. The approval is valid **for that PR and action only**
and expires on PR closure/merger/cancellation.

**Documentation governance:** Applicable technical and operator documents
must trace the governing operating contract, normative register, source/test
index and validation ledger, plus relevant stable policy IDs and contracts.
Omit self-links. Preserve the distinction between normative requirements,
descriptive guidance and historical evidence; report conflicting statements.
A separate, explicitly owner-authorized governance/documentation PR is required
for substantive policy changes, and protected JSON remains automatically gated.
PR [#389](https://github.com/scottia/S-P-L-I-N-E-D/pull/389) aligned the active
`docs/` references; a documentation alignment is not product acceptance.

This process was installed on `dev` by
[PR #217](https://github.com/scottia/S-P-L-I-N-E-D/pull/217).
It is **not** a blanket exception for any PR or the protected JSON gate.

## Other contracts and validation boundaries

The owner has accepted `schema/comp-report-policy.json` as a **working
COMP baseline**, not ordered speculative rewrites to its thresholds.
It is checked in, structurally inspected and protected, but its detailed
runtime equivalence across Windows/WebGUI remains a test requirement.
`schema/media.sql` and `schema/settings-ui.json` were structurally
validated and indexed; database migration execution and end-to-end UI
parity remain unverified. These are **validation tasks, not requests to
approve the color rules again**.

**Installed acceptance outstanding:** The approved rules still require
verification of actual on-screen name classification, Album/Artist
evidence, preferred embedded size, and effective PostgreSQL/Windows
policy revisions, including validated local media-state fallback, authorized
in-memory PostgreSQL activation, and distinct COMP delivery. Treat all unresolved technical gaps as implementation
work—not as revocation of these owner approvals. Do not silently modify
live data or `main`.
