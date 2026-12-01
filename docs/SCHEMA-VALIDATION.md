# S:P:L:I:N:E:D — canonical policy and validation ledger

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
| [Lifecycle](../schema/lifecycle-policy.json) | [Rust reader](../build/Windows/src/lifecycle_policy.rs) validates the embedded file once when [Windows starts](../build/Windows/src/main.rs), before catalog and database work. | [Python reader](../build/WEBGui/webgui/lifecycle_policy.py) validates the packaged file before the application [creates its runtime context](../build/WEBGui/webgui/server.py). The result is cached in that process. Lifecycle has no database row, revision, mirror, or network delivery. |

The other shared contracts are [SQLite DDL](../schema/media.sql) and
[Config v5 settings](../schema/settings-ui.json). They have structural validator
coverage. Windows SQLite retains authority for designated synchronized fields,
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

## Media State reconciliation and Windows classification — merged PR #413

[PR #413](https://github.com/scottia/S-P-L-I-N-E-D/pull/413) established the indexed Artist classification paths on `dev`.
The original reconciliation was validated at the implementation head below. The demonstrated row
already had a compatible v2 layout, so the older-shape upgrade passed through
its outdated Artist and Album descriptions and Green Artist label.

The proposed WebGUI loader recognizes a reviewed predecessor by the joint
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
publish verified evidence through their existing paths. Verified unfinished
Album or COMP work can classify an Artist Red. Selection preserves verified
status during temporary hydration gaps.

Both Settings editors show the packaged Media State JSON text when the active
definition matches the default. PostgreSQL can still store a different object
key order and equivalent optional flags. Active customizations appear in the
editor and retain their existing save authority.

## Canonical NAME activation — Draft PR #417

[Draft #416](https://github.com/scottia/S-P-L-I-N-E-D/pull/416) stages the
consumers and validators. [Draft #417](https://github.com/scottia/S-P-L-I-N-E-D/pull/417)
supplies the canonical terminal Default Red rule for both NAME arrays and
aligns `LIFE-006`. The ranked Red evidence conditions, MEDIA FILTER inventory,
Album dot ordering, card frames, and COMP track states remain independent.
Verified classifications survive transient hydration. The policy loader
normalizes a validated earlier Media State document using the packaged name
rules and preserves palette values and labels.

The native and WebGUI regressions exercise the ranked conditions, overlap,
Default Red, override, independent dots, and hydration. Check the Drafts
for their exact source and validation evidence. Installed parity remains
separate from these tests.

## Verified source and regression evidence

| Evidence | Result and boundary |
| --- | --- |
| Version and package inputs | [Windows 3.0.37 release source](https://github.com/scottia/S-P-L-I-N-E-D/tree/42e9321050d3de4222f1cd3db7f69a8cd64bb86d) and the PR source have identical canonical JSON for all three policies across the reconciliation baseline and #413. WebGUI Docker and Workflow 20 package from those checked-in sources. The `3.0.38` Workflow 20 evaluation belongs to the #413 baseline. |
| Media State on disposable PostgreSQL | The prior validate-only path reproduced revision 6 remaining unchanged. The PR path corrected both descriptions and the Green label in the raw PostgreSQL row at revision 7, before the first Settings request. The Settings response matched the corrected row. Restart, reload and an already-current row caused no further update. Preference survival and invalid/unknown inputs were checked. |
| COMP on disposable PostgreSQL | The current COMP row and revision stayed unchanged during Media State reconciliation. A separate older COMP fixture normalized the effective Settings payload while the independently queried stored payload and revision 3 remained unchanged. Focused COMP tests cover canonical validation and batch pinning. |
| Windows reader compatibility | A native Rust harness compiled the reconciliation-baseline Media State and COMP readers, fetched revision 7 and revision 3 from the disposable database and activated both in memory. The harness checked the corrected text, preserved preferences and unchanged raw rows. This covers the reader and activation code, while full installed Windows startup remains a separate check. |
| Lifecycle startup validation and production behavior | Two native Rust loader tests and three Python Lifecycle tests passed. They cover embedded/canonical load, invalid identity/scope/order/refinement, and WebGUI's fail-before-Context path. Source checks verify startup order and packaging. The catalog, selection, queue, rendering and authority code implements the production outcomes. Those paths do not interpret the acceptance prose as per-event rules. See the [Lifecycle source map](lifecycle-policy.md). |
| Focused reconciliation verification | 35 focused Python tests passed for the original reconciliation and documentation review. The policy/Config validator, documentation links, Lifecycle source mapping and Media State rendering checks also passed. |
| Default editor text | Native Rust verifies embedded source text and customized values. Disposable PostgreSQL tests compare the browser editor response, ordinary effective JSON and raw stored content. Loading the default adds no revision. An explicit customized save advances the revision through the existing path. |
| Windows Artist evidence | The native regression exercises two Artists, initial indexed classification, selection without reclassification, genuine Red, verified Green, temporary hydration, and verified Purple. Album hydration revisits the affected Artist once and preserves the other Artist. |
| Implementation-head CI | [Run 46695211382](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46695211382) passed for `45ac0dda5fcb248e435284a70f06c7b811588d79`. The [canonical review gate](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46695211382/job/142813176473) and [WebGUI Python/PostgreSQL, JS and Docker smoke job](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/46695211382/job/142813635773) passed. The Windows job is advisory. For the documentation head, see the checks on [PR #413](https://github.com/scottia/S-P-L-I-N-E-D/pull/413/checks). |

### Lifecycle assessment for the proposed correction

| Requirement | Verified boundary and remaining evidence |
| --- | --- |
| `LIFE-002` | Windows derives the initial status from resident indexed evidence. Existing viewport and selection hydration continue after catalog presentation. WebGUI uses its existing policy load before catalog readiness. |
| `LIFE-003` | A local completion invalidates the affected Album check. Hydration affects its Artist dependencies. WebGUI uses the existing singleton transaction. Lock contention and installed workload timing require separate measurement. |
| `LIFE-006`, `STATE-POLICY-004` | One Windows projection preserves verified names during hydration, keeps raw Unprocessed in the filter inventory, and ranks genuine Red ahead of lower-priority evidence. Album names, dots, card frames and COMP tracks retain their independent presentation rules. |
| `LIFE-008` | Policy persistence is scoped to the existing PostgreSQL Media State row. Windows projects SQLite catalog, local verification and authorized coordination evidence in memory under existing field ownership. |
| `LIFE-009`, `STATE-POLICY-001..003` | Disposable WebGUI startup and Settings, native Windows policy and Artist projection tests, and canonical validation exercise the clients' native delivery and classification. Installed equivalence remains an owner acceptance item. |

## Installed-client acceptance and open work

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

In the protected JSON, `enforcement_state.independent_json_protection_gate`
still describes separate owner-reviewed authorization.
`activation_requirements.protection_gate` still describes the original
activation work and an obsolete change-rejection model, and
`activation_requirements.downstream_prs` still calls #307 and #314 drafts.
These are historical descriptors. Updating them requires a separate protected
JSON PR through the current automated gate. They do not alter the approved
lifecycle requirements or add a merge prerequisite.
