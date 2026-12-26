# S:P:L:I:N:E:D — canonical policy and validation ledger

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md)

## V4 Stage 1 review status

The owner approved the eight-stage direction and directed temporary retention
of COMP and Media State. A separate presentation test also binds the v3
Media Classification inventory. [#511](https://github.com/scottia/S-P-L-I-N-E-D/pull/511)
proposes governing text. [#512](https://github.com/scottia/S-P-L-I-N-E-D/pull/512)
proposes Lifecycle and Settings UI revisions. Neither draft changes `dev-v4` until
reviewed and merged. The inspected base is
`bf4e5807dbdd44cda5f79a5b200d4c2684561bc1`, with current v3 readers and
contracts. Native support, deployment and parity remain unproven.

| Input | Stage 1 review boundary |
| --- | --- |
| [Lifecycle](../schema/lifecycle-policy.json) | Protected change in #512. Preserve schema identity, both runtimes, ordered `LIFE-001..009`, refinements `WEB-LIFE-001..009`, guard and evidence requirements. Replace synchronized ownership with independent operation. |
| [Media Classification](../schema/media-classification-settings.json) | Unchanged in both drafts. An existing required rendering test depends on the old rows. See [presentation retirement](#media-classification-settings). |
| [Settings UI](../schema/settings-ui.json) | #512 removes shared SQLite, peer connection and extra client lock controls. Preserve WebGUI's own PostgreSQL setting and independent settings-only portability. |
| [COMP](../schema/comp-report-policy.json) and [Media State](../schema/media-state-classification.json) | Protected, byte-for-byte retained in both drafts by owner direction. They validate today's v3 inputs. They are pending retirement of fields below and cannot define the completed v4 runtime. |
| [SQLite DDL](../schema/media.sql), [storage registry](../build/WEBGui/webgui/storage-paths.json) and examples | Reference inputs only. Changes belong to Stages 2–5. No DDL execution, live storage or migration in this documentation review. |

## Required protected contract changes

### COMP

Affected requirements are `ART-004`, `SAFE-001`, `VISUAL-003`,
`LIFE-004..009`, `WEB-LIFE-004..009`, `STATE-POLICY-001..004`,
`AUDIO-INTEGRITY-001..006` and `GUARD-001..004`.

- Retire `coordination.publish_verified_artwork_write`,
  `coordination.publish_unresolved_identity_write` and the entire coordination
  object. Keep `existing_artwork.completion_requires_authoritative_ids` true
  when retiring the duplicate `coordination.completion_requires_authoritative_ids`.
  Keep local verified-write evidence and unresolved outcomes distinct.
- Retire `synchronization.startup_source` (local mirror),
  `synchronization.async_revision_check` and
  `synchronization.activate_only_when_idle`. Retire the entire synchronization object. Keep the current job's policy revision pinned.
  No peer fetch, mirror, coordination publication or outbox replaces it.
- Remove `classification.track_rows.dark_grey`, `opposing_transitions`,
  `actions.swap_comp`, `actions.process_overridden`,
  `actions.repair_comp.opposing` and `opposing_override` from `album_card_frames`.
  Preserve local repair, per-track action, report refresh, ranking, grouping,
  artwork-first preview, authoritative identity and preferred-size verification.
- [Python validator](../build/WEBGui/webgui/comp_report_policy.py) lines 146–179
  requires publication flags and exact mirror settings. Its loaders also use
  stored revisions. [Rust types and validator](../build/Windows/src/comp_report_policy.rs)
  lines 30–64, 137–139, 180–189 and 624–632 require those structures, transition
  semantics and flags. Replace these dependencies before activating new JSON.

### Media State

Affected requirements are `ART-COLOR-001..006`, `ALB-COLOR-001..006`,
`VISUAL-001..004`, `STATE-POLICY-001..004`, `LIFE-006/008`,
`WEB-LIFE-006/008` and `GUARD-001..004`.

- Remove `opposing_override` from `album.ranked_name_states`, `album.status_dots`
  and `album.card_frames`, including override banner and forced grayscale.
  Remove `ui_status_colors.overridden` and `ui_status_colors.override` and
  retire descriptions that count overrides. Keep palette entries used elsewhere.
- Replace `artist.ranked_states` condition `all_albums_complete_or_overridden`
  with completion based on verified applicable work alone. Preserve `complete`
  and `albumsComplete` identification, local evidence and all other conditions.
  Keep actual per-installation database health checks. Remove peer probes and
  shared policy selection from callers.
- [Python](../build/WEBGui/webgui/media_state_policy.py) lines 93–208 and
  [Rust](../build/Windows/src/media_state_policy.rs) lines 554–617 validate
  exact Artist, Album and dot inventories. Remove peer loading and activation
  paths as well. Preserve strict validation of color references, distinct
  frame conditions and the auxiliary animated WebP dot.

### Media Classification settings

`ART-COLOR-001..006`, `ALB-COLOR-001..006`, `VISUAL-001..004`,
`STATE-POLICY-001..004`, `LIFE-006/008/009` and `WEB-LIFE-006/008/009`
also require removal of peer presentation. This third file is a presentation
contract outside the three protected functional JSON paths. The existing
[workflow scope job](../.github/workflows/validate.yml) discovers
[test_rev5_defaults_are_the_presentation_authority](../.github/scripts/test_media_state_rendering.py)
which requires `override` among non-rankable kinds, the eight name ranks
including `album_name_override`, four sharing-only rows and `sharing_enabled`.
Removing them now breaks the unchanged test. Keeping them in the v3 executable
input does not authorize sharing in v4.

Under separate authorization update test coverage and both consumers,
including [Rust](../build/Windows/src/media_classification_settings.rs),
[Python](../build/WEBGui/webgui/media_classification_settings.py), browser
rendering, portable preferences and [WebGUI tests](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_media_classification_settings.py).
Retire peer fetch, publish, ranking and revision handling. Reject stale peer
input. Verify the [exact local inventory](media-classification-settings.md#verified-evidence),
valid types, colors, contiguous ranks, fixed dots and banners, reset semantics
and selected-Artist counts. Keep this alignment separate from protected JSON
edits. No inactive peer fields or dummy defaults in the completed contract.

## Validation dependencies and stop conditions

1. Separately authorize coverage for `dev-v4`. The inherited
   [workflow](../.github/workflows/validate.yml) filters PR bases to `dev`
   and `main`. Its promotion assumptions and manual fallback reference `dev`.
   Earlier validation of #511 against `dev` is not evidence for this base.
   Require applicable real runs on the intended revisions before policy approval.
2. Under separate authorization update native readers and both validators.
   Preserve strict unaffected checks and rejection of malformed, missing or
   unexpected rules. Exercise affected fixtures, wrong inventory, unsupported
   revisions, invalid color keys, lost identity and stale decision negatives.
   Do not add placeholders, inert defaults, ignore lists or validation exceptions.
3. Review the two retained revisions in a later **separate protected Draft PR**
   after required coverage and consumer support. Keep validation infrastructure,
   validators and review tests out of the protected revision. Use the trusted
   [base diff verifier](../.github/scripts/check_protected_policies.py) on
   ordinary existing `100644` files and the complete [contract checks](../.github/scripts/validate_release_policy_contracts.py)
   including isolated SQLite DDL when authorized. Do not weaken `GUARD-001..004`.
4. For Stage 1 record the exact heads and local Markdown, source link, diff,
   JSON, inventory and applicable Python validator results in the drafts.
   Report GitHub Actions separately. The full DDL check creates a database
   in memory and is outside this assignment. Do not claim merge readiness,
   application conformance, parity or publication eligibility.

See [release gates](release-management-v4.md) and the [implementation sequence](splined-v4-design.md).

---

## Historical v3 validation ledger

The remainder records the v3 baseline, approvals and source evidence. Superseded obligations apply only to v3. Use the v4 sections above for `dev-v4`.

This ledger separates the supported source, proposed changes, automated evidence
and installed-client acceptance. [AGENTS.md](../AGENTS.md) governs the work,
[POLICY-REGISTER.md](POLICY-REGISTER.md) defines the approved requirements, and
[POLICY-INDEX.md](POLICY-INDEX.md) maps requirements to production code and tests.

## Current canonical contracts and delivery

The three behavioral contracts originate in `schema/`. Windows embeds the
checked-in JSON at compilation. The WebGUI
[Dockerfile](../build/WEBGui/Dockerfile) copies the same files into
`/app/schema/`; the WebGUI evaluation source archive also includes `schema/`.
A packaged or persisted value has a separate delivery role from the repository
definition.

| Canonical contract | Windows consumer | WebGUI consumer and persistence |
| --- | --- | --- |
| [Media State](../schema/media-state-classification.json) | [Rust reader](../build/Windows/src/media_state_policy.rs). A validated local policy takes precedence over the embedded default during startup. With coordination, a bounded background check fetches and validates the PostgreSQL snapshot. Windows activates it in memory when idle and creates no PostgreSQL media-state mirror. | [Python reader](../build/WEBGui/webgui/media_state_policy.py). After migrations, application initialization loads the `media_state_classification_policy` singleton, inserting revision 1 if absent from a validated configured policy or otherwise the packaged default. An existing row is validated and remains the runtime authority. Recognized older shape upgrades use the packaged definitions and persist a changed document as one new revision before activation. |
| [COMP Report](../schema/comp-report-policy.json) | [Rust reader](../build/Windows/src/comp_report_policy.rs). Windows starts from a validated local policy or the embedded default. The coordinated check validates both snapshots, then saves a newer COMP policy locally and activates it when idle. A COMP operation uses a pinned snapshot. | [Python reader](../build/WEBGui/webgui/comp_report_policy.py). Application initialization loads the `comp_report_policy` singleton after migrations. Supported older classifications normalize from the packaged JSON in memory. A load can return corrected effective JSON while retaining the original stored JSON and revision. A deliberate Settings save writes validated policy and advances its revision. Each COMP batch pins the effective policy and revision. |
| [Lifecycle](../schema/lifecycle-policy.json) | [Rust reader](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/Windows/src/lifecycle_policy.rs) validates the embedded file once when [Windows starts](../build/Windows/src/main.rs), before catalog and database work. | [Python reader](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/lifecycle_policy.py) validates the packaged file before the application [creates its runtime context](../build/WEBGui/webgui/server.py). The result is cached in that process. Lifecycle has no database row, revision, mirror, or network delivery. |

The other shared contracts include [SQLite DDL](../schema/media.sql),
[Config v5 settings](../schema/settings-ui.json), and the separate
[Media Classification presentation inventory](../schema/media-classification-settings.json).
The [presentation guide](media-classification-settings.md) documents the
configurable baselines and fixed DOT positions. Structural and renderer tests
are distinct from installed checks. Windows SQLite retains authority for designated synchronized fields,
while WebGUI PostgreSQL owns its catalog-specific jobs, audit, validation and
coordination data. Policy reconciliation updates a policy record within this
boundary. See [catalog authority](catalog-authority.md).

### Identifiers and comparisons

- **Repository revision** identifies a Git source snapshot, including the exact
  policy JSON packaged from it.
- **Application version** identifies a release or test build. Workflow 20 can
  stamp `3.0.38` on the runner from a specific PR head.
- **Policy ID and JSON schema version** identify the contract and supported
  document shape. Each of the three current behavioral documents uses
  `schema_version: 1`, even though the Media State ID ends in `v2`.
- **PostgreSQL revision** is a per-policy singleton counter for Media State or
  COMP. It is independent of Git SHA, app version and JSON schema version.
  Explicit Settings saves advance the counter even for an equivalent document.
- **Effective content** is the validated policy used by the runtime. Compare
  the raw PostgreSQL JSON and revision separately from WebGUI Settings GET
  and any Windows in-memory or local fallback. Ignore object order and
  equivalent optional serialization defaults, and preserve ranked array order.

## Historical Media State reconciliation and Windows classification — merged PR #413

[PR #413](https://github.com/scottia/S-P-L-I-N-E-D/pull/413) merged to
`dev` at `c2f62ee3889954fb6d4396aa48a73dc647b4bd92` on December 1, 2026.
The following measurements and version comparisons belong to the historical
implementation head, not to the current application release. The demonstrated row
already had a compatible v2 layout, so the older-shape upgrade passed through
its outdated Artist and Album descriptions and Green Artist label.

The merged WebGUI loader recognizes a reviewed predecessor by the joint
signature of those three fields. It validates the row, takes the replacements
from the packaged canonical JSON, revalidates the result, and commits it using
the existing PostgreSQL revision update before activation. It changes only
those fields and preserves palettes, monitor settings, other labels and
status-dot serialization. The row lock also serializes a correction against
concurrent Windows writers. A current or unfamiliar compatible document
requires no policy-row update. Unknown compatible metadata remains intact;
unsupported identity and incompatible or invalid definitions fail validation.

Future compatible changes to these fields can register a reviewed predecessor
signature and take replacements from that build's packaged canonical file.
This mechanism covers recognized predecessors. It provides neither general
release ordering of installed policies nor comprehensive downgrade protection.
The reconciliation uses the existing WebGUI policy-row transaction.
Windows receives the result through its existing in-memory activation.

The Windows follow-up removes a second Artist status calculation from sidebar
row generation. Its Artist-to-Album index maps an Album evidence update to the
Artist memberships already in the catalog. The file list and Artist Complete
filter read the same classified status. Local thumbnail and COMP hydration
publish verified evidence through their existing paths. Unprocessed inventory
with unresolved evidence leaves a cold Artist unclassified. A verified
incomplete Album, timeout, or applicable pending COMP evidence can still
classify an Artist Red. Selection preserves verified status during temporary
hydration gaps.

Both Settings editors show the packaged Media State JSON text when the active
definition matches the default. PostgreSQL can still store a different object
key order and equivalent optional flags. Active customizations appear in the
editor and retain their existing save authority.

## Verified source and regression evidence

| Evidence | Result and boundary |
| --- | --- |
| Version and package inputs | [Windows 3.0.37 release source](https://github.com/scottia/S-P-L-I-N-E-D/tree/42e9321050d3de4222f1cd3db7f69a8cd64bb86d) and the PR source have identical canonical JSON for all three policies across the reconciliation baseline and the reviewed branch. WebGUI Docker and Workflow 20 package from those checked-in sources. The original owner evaluation target was `3.0.38`. |
| Media State on disposable PostgreSQL | The prior validate-only path reproduced revision 6 remaining unchanged. The PR path corrected both descriptions and the Green label in the raw PostgreSQL row at revision 7, before the first Settings request. The Settings response matched the corrected row. Restart, reload and an already-current row caused no further update. Preference survival and invalid/unknown inputs were checked. |
| COMP on disposable PostgreSQL | The current COMP row and revision stayed unchanged during Media State reconciliation. A separate older COMP fixture normalized the effective Settings payload while the independently queried stored payload and revision 3 remained unchanged. Focused COMP tests cover canonical validation and batch pinning. |
| Windows reader compatibility | A native Rust harness compiled the reconciliation-baseline Media State and COMP readers, fetched revision 7 and revision 3 from the disposable database and activated both in memory. The harness checked the corrected text, preserved preferences and unchanged raw rows. This covers the reader and activation code, while full installed Windows startup remains a separate check. |
| Lifecycle startup validation and production behavior | Two native Rust loader tests and three Python Lifecycle tests passed. They cover embedded/canonical load, invalid identity/scope/order/refinement, and WebGUI's fail-before-Context path. Source checks verify startup order and packaging. The catalog, selection, queue, rendering and authority code implements the production outcomes. Those paths do not interpret the acceptance prose as per-event rules. See the [Lifecycle source map](lifecycle-policy.md). |
| Focused reconciliation verification | 35 focused Python tests passed for the original reconciliation and documentation review. The policy/Config validator, documentation links, Lifecycle source mapping and Media State rendering checks also passed. |
| Default editor text | Native Rust verifies embedded source text and customized values. Disposable PostgreSQL tests compare the browser editor response, ordinary effective JSON and raw stored content. Loading the default adds no revision. An explicit customized save advances the revision through the existing path. |
| Windows Artist evidence | The native regression exercises two Artists, a cold unclassified row, selection without reclassification, genuine Red, verified Green, temporary hydration, and verified Purple. Album hydration revisits the affected Artist once and preserves the other Artist. |
| Implementation-head CI | [Run 46695211382](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46695211382) passed for `45ac0dda5fcb248e435284a70f06c7b811588d79`. The [canonical review gate](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46695211382/job/142813176473) and [WebGUI Python/PostgreSQL, JS and Docker smoke job](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46695211382/job/142813635773) passed. The Windows job is advisory. For the documentation head, see the checks on [PR #413](https://github.com/scottia/S-P-L-I-N-E-D/pull/413/checks). |

### Historical lifecycle assessment at the PR #413 revision

| Requirement | Verified boundary and remaining evidence |
| --- | --- |
| `LIFE-002` | Windows derives the initial status from resident indexed evidence. Existing viewport and selection hydration continue after catalog presentation. WebGUI uses its existing policy load before catalog readiness. |
| `LIFE-003` | A local completion invalidates the affected Album check. Hydration affects its Artist dependencies. WebGUI uses the existing singleton transaction. Lock contention and installed workload timing require separate measurement. |
| `LIFE-006`, `STATE-POLICY-004` | One Windows projection preserves verified names during hydration, keeps raw Unprocessed in the filter inventory, and applied the then-tested Red precedence. Current presentation follows the shared replacement settings. The first Key column and Media Filter use the same typed projection. DOT, frame, banner and COMP report counts use their respective displayed evidence. |
| `LIFE-008` | Policy persistence is scoped to the existing PostgreSQL Media State row. Windows projects SQLite catalog, local verification and authorized coordination evidence in memory under existing field ownership. |
| `LIFE-009`, `STATE-POLICY-001..003` | Disposable WebGUI startup and Settings, native Windows policy and Artist projection tests, and canonical validation exercise the clients' native delivery and classification. Installed equivalence remains an owner acceptance item. |

## Historical PR #413 installed evaluation plan

- A pre-evaluation read-only observation confirmed the deployed WebGUI
  `3.0.37` effective Media State matched persisted revision 6 semantically.
  Its two descriptions and Green Artist label differed from the packaged
  definition. Effective and raw COMP revision 3 matched the canonical JSON.
  This observation did not certify the Windows startup handoff.
- On an isolated copy with the known predecessor, install or start the
  Workflow 20 WebGUI `3.0.38` evaluation candidate from the verified final PR
  head. Check raw PostgreSQL and effective Settings before and after restart.
  Confirm exactly one revision increment and COMP isolation. Verify coordinated
  Windows `3.0.37` authorizes and activates the corrected revision after startup.
  Record app versions and source/revision identities separately.
- Compare the installed Windows baseline and the Workflow 20 Windows
  candidate from the same PR head. Record first usable catalog timing,
  classification and file reads before and after viewport hydration and
  selection. Check the originally reported Red Artists, genuinely incomplete
  Albums, Artist Complete and raw Unprocessed filters, and COMP appearances.
- Confirm both Settings editors show canonical source text for their default
  and display active values after an intentional customization. WebGUI and
  Windows Settings describe the Windows in-memory activation route.

## Merged engineering audit remediations

Source was rechecked at `dev` commit `9909d5bd0c9f31b5111cff7bb565e46ef27f4f77`.
Numbers below are the observations from each cited revision and fixture.
A merged implementation, a passing test or a published build alone does
not record installed acceptance. The linked PRs retain detailed timings,
native/browser distinctions, local limitations and exact validation heads.

| Audit item / merged PR | Source result and evidence | Acceptance boundary |
| --- | --- | --- |
| P1-01 · [#433](https://github.com/scottia/S-P-L-I-N-E-D/pull/433) · `24f2d2d` | Native Slint single-Album LAUNCH and direct MusicBrainz fixtures reached review, including ordinary Albums without a Release ID. STOP preserved the expected 24 untouched Track files. 620 core and 164 application tests passed with one optional PostgreSQL fixture ignored. | The portable 3.0.42 build started and indexed the fixture. Interactive installed testing was blocked by a disconnected desktop. Live provider and installed interaction evidence is separate. |
| P1-03 · [#434](https://github.com/scottia/S-P-L-I-N-E-D/pull/434) · `19746af` | Windows lockfile advances `rustls-webpki` to `0.103.16` for [RUSTSEC-2026-0382](https://rustsec.org/advisories/RUSTSEC-2026-0382.html). Native Windows and loopback valid/invalid certificate fixtures covered the relevant paths. | Local test trust and public provider lookup do not establish that a specific installed deployment is vulnerable or that every authenticated provider was exercised. |
| P1-02 / P2-06 · [#435](https://github.com/scottia/S-P-L-I-N-E-D/pull/435) · `1c9efba` | Protected the shared UNKNOWN decision with revision checks and made WebGUI restoration explicit POST. Disposable PostgreSQL replay covered identical and different overlapping saves in both client directions. Native Windows, browser and required CI evidence are reported in the PR. | Paired installed-client verification remains separate. The original broad local sweep reported an unrelated catalog interruption error and a rendered case that passed on Edge retry. |
| P1-04 · [#436](https://github.com/scottia/S-P-L-I-N-E-D/pull/436) · `130a038` | Explicit Artist selection retains eligible Album IDs while passive requests finish. Controlled Edge response order reproduced the old failure. Four final Edge repeats passed. GitHub's Chrome and Docker smoke path passed. | One further repeat passed functional assertions and hit a Windows socket reset in teardown. This is fixture/browser evidence, separate from deployed acceptance. |
| P2-01 · [#437](https://github.com/scottia/S-P-L-I-N-E-D/pull/437) · `04e3d0b` | Portable Settings download names use the running WebGUI version. Edge checked development and two runner stamps. Native Windows decoded the WebGUI download and WebGUI imported the Windows export on disposable fixtures. | Portable format and machine-local settings were checked separately. The broader local run retained incidental runtime-log and catalog-interruption failures and focused passing reruns in the PR. |
| P2-04 · [#438](https://github.com/scottia/S-P-L-I-N-E-D/pull/438) · `9be2513` | PostgreSQL commits worker terminal transitions and their audit together when the state actually changes. Deterministic Cancel/Pause races, rendered fixtures and 458 local Python cases supported the correction. | The tests compare actual state and audit. They do not infer an artwork failure from the earlier audit discrepancy. |
| P2-02 Phase 1 · [#439](https://github.com/scottia/S-P-L-I-N-E-D/pull/439) · `01c2927` | Moved the SQLite read out of the state mutex. The owner-sized local WAL median mutex hold was 425.2 → 201.4 ms, mapped DELETE 431.6 → 203.4 ms. All 80 writer trials completed. The mapped writer-at-read-start median rose 44.4 → 234.9 ms. | Optimized disposable local, mapped and UNC evidence applies only to those configurations. The supplemental multi-Track controller probe ended before its terminal result. Native regressions and publication replays supplied separate evidence. |
| P2-02 Phase 2 · [#440](https://github.com/scottia/S-P-L-I-N-E-D/pull/440) · `1f23321` | Moved Artist reprojection before the final SQLite guard and outside the application mutex. At accepted head `e1b9ac8`, the owner accepted the measured tradeoff as an **OWNER-ACCEPTED PERFORMANCE EXCEPTION** to the no-material-regression criterion. | Forced concurrent writes and supersession added bounded publication cost. Coupled invalidations can repeat construction, and UI synchronization costs remain. The PR retains adverse distributions and operation counts. Installed behavior and production share performance are independent. |
| P2-03 · [#441](https://github.com/scottia/S-P-L-I-N-E-D/pull/441) · `9909d5b` | Routine status and on-demand staged diagnostics are separate. In disposable 64-job fixtures, local status median fell 1,024 → 165 ms and mapped 12,685 → 551 ms. The 765 sampled successful status responses had no deep verification. Explicit review and write boundaries still verify. | Native-host WebGUI, Edge and disposable PostgreSQL were exercised. Mapped completion-triggered Album refresh retained a 10.45 s median in that separate phase. These figures do not measure deployed Docker or production NAS workloads. |

P2-05 is **OWNER ACCEPTED — NO CHANGE REQUIRED**. The existing official release
responsibilities, independent Store distribution and owner-controlled Workflow
20 evaluation remain documented in [release automation](release-automation.md).
Published release material records its own asset and source revision. For a
specific installed version use About and confirm the actual distribution
channel.

## COMP report terminology follow-up

Merged [PR #444](https://github.com/scottia/S-P-L-I-N-E-D/pull/444) takes the
merged PR #442 baseline (`6848c6d`) and uses **Needs artwork**,
**Needs thumbnail repair**, and **Completed** in both clients' Artist and
Fallback COMP reports. The [Windows view](../build/Windows/ui/app.slint),
[WebGUI renderer](../build/WEBGui/webgui/static/app.js), and
[WebGUI Fallback explanation](../build/WEBGui/webgui/static/index.html) show
the functional conditions while retaining the existing status tokens,
counts, accessible controls, filter scope and configured presentation
(`VISUAL-003`, `STATE-POLICY-002/004`, `LIFE-005/006`).

The canonical validators, 111 repository tests and 169 WebGUI JavaScript
regressions passed locally. Edge used the actual WebGUI renderer and disposable
in-memory report data to exercise both reports. It verified all three counts,
the zero-pending indicator, keyboard activation, show-all restoration, focus
and selection retention, and a customized pending track color. The PR records
nine focused native Rust/Slint checks on the earlier fixture revision
[`535c343`](https://github.com/scottia/S-P-L-I-N-E-D/commit/535c343ab9d8ae4dd7e5f53f845f82f7ded3af40).
The final head [`0c4a7ed`](https://github.com/scottia/S-P-L-I-N-E-D/commit/0c4a7edb410c73e3e415d8065a7f85aad1e7f015)
passed [ordinary PR validation](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/47561444362).
It merged into `dev` at [`ef635e2`](https://github.com/scottia/S-P-L-I-N-E-D/commit/ef635e2851c04999ea6a6ddad32f0e54f3508abb).
Fixture results are separate from installed-client acceptance.

## Storage v2 and materialized Artist Overview

The current source baseline is the #449 merge into `dev`, containing the
approved #448 storage layout and the #449 startup, Settings, Overview Card and
library change work. The [implementation map](POLICY-INDEX.md#storage-v2-and-settings-source-map)
records both clients' production readers and writers. The
[storage guide](storage-architecture-v2.md) records the 62 directories and
14 shipped Compose binds. Its separate optional read-only SQLite bind enables
live catalog evidence for library changes.

| Merged work | Exact final head and CI | Separate runtime evidence |
| --- | --- | --- |
| [#448 Storage Architecture v2](https://github.com/scottia/S-P-L-I-N-E-D/pull/448), merge [`8a9ada8`](https://github.com/scottia/S-P-L-I-N-E-D/commit/8a9ada82b9e748c11fcae9a2546b2cdfd02cca24) | [`d178014`](https://github.com/scottia/S-P-L-I-N-E-D/commit/d178014ea22d97faf6fe7f146d7364f561334760) · [run 47768120067](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/47768120067) | Two targeted native Artist Overview Rust tests on the final revision. Historical [`951697e`](https://github.com/scottia/S-P-L-I-N-E-D/commit/951697e4be591166e35dd00adc3a88f13930c978) evidence covers 645 native library and 166 application tests, a separately run PostgreSQL biography fixture, 547 WebGUI Python and 170 Node tests. The disposable native and Edge checks exercised shared profiles, local artwork precedence and narrow biography rendering. |
| [#449 materialized Cards and library changes](https://github.com/scottia/S-P-L-I-N-E-D/pull/449), merge [`685b218`](https://github.com/scottia/S-P-L-I-N-E-D/commit/685b218631ff598ac4b4af6c481b8dccf0073ebd) | [`6cf3f41`](https://github.com/scottia/S-P-L-I-N-E-D/commit/6cf3f412977b53b5f96a59f640531b1042e82ca7) · [run 47996531820](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/47996531820) | Eleven focused native final-head tests cover first redraw, background snapshot checks, monitoring and backup/restore. At [`844ea0b`](https://github.com/scottia/S-P-L-I-N-E-D/commit/844ea0b55d1dc9c18dbde69b8fa9c2f9e953953d), 561 Python and 170 JavaScript tests passed. Disposable SQLite/PostgreSQL and browser cases exercised additions with Windows closed, read-only SQLite locking, identity-safe retirement and no new SNAP generation. Earlier [`c96d805`](https://github.com/scottia/S-P-L-I-N-E-D/commit/c96d80502b9b17f1b01c0b34d0af45993ea43aa7) ran 646 native library and 166 application tests, plus the isolated PostgreSQL biography test separately. |

The linked ordinary runs passed the canonical gate and WebGUI regression jobs.
The Windows advisory job reports the standing PR exception. It runs on
Ubuntu and performs no Rust/Slint compilation or Windows testing. The native
test and build evidence in the last column came from separately recorded
executions. Release promotion was skipped in these PR runs.

**Owner-confirmed installed observation.** In #449 testing, Windows went from
a white-screen wait measured in minutes to availability within seconds.
The owner reported near-instant Artist selection and much faster scrolling
on [`b5bde57`](https://github.com/scottia/S-P-L-I-N-E-D/commit/b5bde57de9bd986c300e5335319391b9f0910c55)
after correcting cache, credential and Artist Art paths. Testing continued on
[`cdfcfe5`](https://github.com/scottia/S-P-L-I-N-E-D/commit/cdfcfe5aa4e99ca2cc1d6e9a96c8ce4d49d03ba1)
with the same paths and rapid availability. The historical Windows log sample recorded longest entry gaps of 118–122 s
on `b5bde57` and 2.3–2.9 s on `cdfcfe5`. Time to the first logged Artist click
went from 137–141 s to 5.5–8.1 s and includes operator interaction. These are installed observations
for those builds and paths. [PR #449 validation record](https://github.com/scottia/S-P-L-I-N-E-D/pull/449)

**Outstanding installed validation.** Final packaged splash cold-start
behavior, multi-host SMB locking and measured owner-side performance on the
final revision, and installed WebGUI Apply using the live SQLite bind remain
separate acceptance items. The disposable fixture results establish the tested
application behavior. Archived comparisons and any unresolved owner catalog
differences are outside their measured scope.

## Current review gate and historical evidence

The [ordinary PR workflow](../.github/workflows/validate.yml) runs the
automated **Canonical policy JSON — review gate** using the trusted-base diff
verifier and the real canonical contract validators. Applicable runtime checks
and ordinary owner merge authorization remain separate. Workflow 20 is
evaluation-only. Official Workflows 01–03 use validated promotion provenance.

- The November 20 reconstruction series (#233–#238) covered ranking/rendering,
  WebP and Unprocessed semantics, Artist aggregation and preferred embedded
  size. The contemporaneous read-only report sampled Media State r3 and COMP
  r1 and did not compare all fields.
- [#318](https://github.com/scottia/S-P-L-I-N-E-D/pull/318) introduced the
  lifecycle contract and [#320](https://github.com/scottia/S-P-L-I-N-E-D/pull/320)
  activated native readers. The merged [#307](https://github.com/scottia/S-P-L-I-N-E-D/pull/307)
  and [#314](https://github.com/scottia/S-P-L-I-N-E-D/pull/314) are historical
  behavior and diagnostic records. See the
  [Windows 3.0.24 loading review](windows-webgui-loading-parity.md).
- [#393](https://github.com/scottia/S-P-L-I-N-E-D/pull/393) recorded source
  alignment, [#397](https://github.com/scottia/S-P-L-I-N-E-D/pull/397) controlled
  its revert, and [#399](https://github.com/scottia/S-P-L-I-N-E-D/pull/399)
  replayed it. The [ordinary](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46315035095)
  and [historical policy](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46315032971)
  runs for #397 are historical results.
- [#411](https://github.com/scottia/S-P-L-I-N-E-D/pull/411) retired the
  approval-comment mechanism, trusted-owner check and `pull_request_target`
  workflow. [#412](https://github.com/scottia/S-P-L-I-N-E-D/pull/412) promoted
  that change to `main`.

### Protected Lifecycle metadata tracked separately

The DOC-01/DOC-02 baseline exposed four outdated descriptions in
[`schema/lifecycle-policy.json`](../schema/lifecycle-policy.json).
Merged [PR #443](https://github.com/scottia/S-P-L-I-N-E-D/pull/443) aligned those
values from the merged PR #442 baseline (`6848c6d`). The final head
[`4fb52f0`](https://github.com/scottia/S-P-L-I-N-E-D/commit/4fb52f00e717661529e501d7832e5572ed689b86)
passed [ordinary PR validation](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/47555581417)
and merged into `dev` at
[`7957db6`](https://github.com/scottia/S-P-L-I-N-E-D/commit/7957db6036b35ca212688a94f7cc67df2c9fe199).

| Metadata | Verified alignment |
| --- | --- |
| `contract_relationships.media_state` | Canonical Media State defines functional evidence. [Config v5 Media Classification](../schema/media-classification-settings.json) projects it through saved presentation settings and fixed DOT and BANNER order. Verified evidence is preserved during loading, and unmatched Artist and Album NAME uses theme text. |
| `enforcement_state.independent_json_protection_gate` | The [automated canonical review gate](../.github/workflows/validate.yml) runs the trusted-base diff verifier and canonical validators. It accepts eligible modifications to existing ordinary JSON blobs and rejects additions, deletions, renames, type or mode changes and revisions mixed with changes to the validation boundary. [#411](https://github.com/scottia/S-P-L-I-N-E-D/pull/411) retired independent manual approval and [#412](https://github.com/scottia/S-P-L-I-N-E-D/pull/412) promoted the automated process to `main`. |
| `activation_requirements.protection_gate` | The original activation added Lifecycle to the protected set alongside Media State and COMP. The current obligation is to use the existing automated gate. [#318](https://github.com/scottia/S-P-L-I-N-E-D/pull/318) introduced the contract and [#320](https://github.com/scottia/S-P-L-I-N-E-D/pull/320) activated the native readers. |
| `activation_requirements.downstream_prs` | [#307](https://github.com/scottia/S-P-L-I-N-E-D/pull/307) and [#314](https://github.com/scottia/S-P-L-I-N-E-D/pull/314) merged to `dev` on November 24, 2026. Their original activation sequencing is historical. The shared LIFE requirements and WebGUI-specific refinements retain their approved scope. |

A before/after JSON comparison limits the revision to those four string values.
The canonical validators, 111 repository tests, two native Rust Lifecycle
loader tests and three WebGUI Python Lifecycle loader tests passed locally.
These checks cover source structure and load behavior. Installed-client parity
remains an owner acceptance item.
