# Governance and documentation reconciliation inventory

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

The reference is [published 4.0.6](release-management-v4.md#recorded-406-lineage).
The following inventory separates approved operation, shipped behavior
and questions reserved for the owner.

| Area | Current reference | Boundary |
| --- | --- | --- |
| Repository authority | [Operating contract](../AGENTS.md) | Draft PR against `dev`, owner-controlled Workflow 20, separate promotion and publication decisions. |
| Stable requirements | [Register](POLICY-REGISTER.md) and [source index](POLICY-INDEX.md) | Retain all 54 IDs including `ART-004`, `SAFE-001`, `LIFE-008` and `GUARD-001..004`. |
| Catalogs and indexers | [Client paths](POLICY-INDEX.md#catalog-and-discovery-paths) | Map independent stores, local indexing, connected import and live song discovery. |
| Operator behavior | [WebGUI workflow](browser-workspace-guide.md) and [COMP](comp-report-policy.md) | Separate artwork approval from authoritative identity and source eligibility under `WEB-LIFE-007` and `AUDIO-INTEGRITY-005`. |
| Validation and publication | [Ledger](SCHEMA-VALIDATION.md) and [release procedure](release-management-v4.md#production-procedure) | Keep native evidence, evaluation, promotion and the tagged build distinct. |
| Historical material | [Documentation index](README.md) | V3 reference sections preserve past decisions. Do not use them for v4 setup, synchronization or promotion. |
| Separate decisions | [Owner review](SCHEMA-VALIDATION.md#owner-review) | COMP, Media State and Lifecycle have unresolved contract differences. Presentation inventory is a separate validation dependency. |

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

[AGENTS.md](../AGENTS.md) governs this review. The [Policy Register](POLICY-REGISTER.md)
records approved requirements, the [Policy Index](POLICY-INDEX.md) maps source and
tests, and the [validation ledger](SCHEMA-VALIDATION.md) distinguishes verified
evidence from installed acceptance.

The v3.0.42 Engineering Audit documentation register was checked against
`dev` at [`9909d5b`](https://github.com/scottia/S-P-L-I-N-E-D/commit/9909d5bd0c9f31b5111cff7bb565e46ef27f4f77),
including merged PRs #433–#441. DOC-01 and DOC-02 are addressed in this
documentation revision. The historical audit and benchmark measurements retain
their original source and dates. The owner accepted existing release governance
under P2-05. See the [release automation guide](release-automation.md).

## Historical reconciliation matrix

Draft [PR #406](https://github.com/scottia/S-P-L-I-N-E-D/pull/406) was reconciled
with the authoritative `dev` tree at
[`685b218`](https://github.com/scottia/S-P-L-I-N-E-D/commit/685b218631ff598ac4b4af6c481b8dccf0073ebd),
the merge of [#449](https://github.com/scottia/S-P-L-I-N-E-D/pull/449) after
[#448](https://github.com/scottia/S-P-L-I-N-E-D/pull/448). The baseline merge
keeps the previous #406 tip in its ancestry and uses the exact `dev` tree.
The rows below record the full current PR file inventory and why each file
changed. See the [evidence ledger](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview)
for exact native, CI, disposable fixture and owner-observed installed results.

| Changed file | Finding and correction | Production source or evidence |
| --- | --- | --- |
| [AGENTS.md](../AGENTS.md) | Replaced the universal temporary-cache Navidrome mandate and the legacy-only SQLite path. Recorded the approved Storage v2 and Card rules and independent directory, SQLite, artwork-coordination and classification-sharing choices. | [Windows paths and cache](../build/Windows/src/main.rs), [WebGUI cache](../build/WEBGui/webgui/catalog.py), [Storage v2 contract](../build/WEBGui/webgui/storage-paths.json) |
| [README.md](../README.md) | Corrected the native SQLite path and described legitimate read-only WebGUI evidence. | [Windows catalog](../build/Windows/src/media_database.rs), [WebGUI live reader](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/reconciliation.py) |
| [Policy Register](POLICY-REGISTER.md) | Recorded approved Storage v2, Overview, Settings and catalog behavior under existing policy IDs. Removed the universal legacy Navidrome routing requirement. | [Storage and Settings source map](POLICY-INDEX.md#storage-v2-and-settings-source-map) |
| [Policy Index](POLICY-INDEX.md) | Added production readers, writers, owner maintenance, native/bootstrap, Settings and GUI/fixture source mappings. | [Storage v2 and Settings source map](POLICY-INDEX.md#storage-v2-and-settings-source-map) |
| [Validation ledger](SCHEMA-VALIDATION.md) | Corrected merged #443/#444; added #448/#449 exact-head CI, historical native and disposable checks, and owner-confirmed Windows startup and Artist-selection improvements. | [Exact-head and installed evidence](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview) |
| [Documentation index](README.md) | Added the current storage, source and validation routes. | [Storage Architecture v2](storage-architecture-v2.md), [policy source index](POLICY-INDEX.md) |
| [Lifecycle guide](lifecycle-policy.md) | Replaced historical stale-gate wording with merged #443 status and traced startup, local-first cache reuse and safe reconciliation to approved LIFE rules. | [Lifecycle contract](../schema/lifecycle-policy.json), [Windows startup](../build/Windows/src/main.rs), [WebGUI Apply](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/library_reconciliation.py) |
| Reconciliation inventory | Added the current matrix and distinguished the older DOC-01 and DOC-02 review and test record. | [Final validation evidence](SCHEMA-VALIDATION.md) |
| [Storage v2](storage-architecture-v2.md) | Clarified legacy resolution, one shared Card per presentation grouping, optional read-only SQLite evidence and backup protection. Retained the 62 paths, 14 Compose mappings and existing owner-maintenance procedure. | [Native storage](../build/Windows/src/storage.rs), [WebGUI storage](../build/WEBGui/webgui/storage.py), [development Compose](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/compose.splined-dev.yaml), [storage fixtures](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_storage_paths.py) |
| [Catalog authority](catalog-authority.md) | Documented same-key and mapped-path retirement, immediate authority/revision checks, review semantics, and independence from physical media and SQLite writes. | [Compare and Apply](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/reconciliation.py), [incremental reconciliation](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/library_reconciliation.py), [catalog field ownership](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/catalog_authority.py) |
| [Config v5 reference](config-v5-reference.md) | Corrected legacy versus v2 sample and credential routing, location of Advanced Database Access, separate directory preferences, optional sharing and backup/password reset. | [Config resolver](../build/Windows/src/config.rs), [Windows Settings](../build/Windows/ui/app.slint), [WebGUI Settings](../build/WEBGui/webgui/static/operations.js) |
| [Windows guide](windows-guide.md) | Updated Browse and Settings labels, provider and presentation cache precedence, Card reuse, snapshot provenance, and backup recovery. | [Slint Settings](../build/Windows/ui/app.slint), [native backup/snapshot](../build/Windows/src/backup.rs), [published evidence](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/library_reconciliation.py) |
| [WebGUI guide](browser-workspace-guide.md) | Replaced blank/obsolete Settings path guidance with derived fields, separated Settings full-screen from browser full-screen, and updated Apply outcomes, slider actions and optional archive reset. | [Settings and preview actions](../build/WEBGui/webgui/static/operations.js), [job and review logic](../build/WEBGui/webgui/jobs.py), [archive handling](../build/WEBGui/webgui/settings_archive.py) |
| [First-run guide](installation-first-run.md) | Updated Windows archive screen name and distinguished WebGUI bootstrap import, Advanced comparison and routine incremental Apply. | [Windows Setup](../build/Windows/ui/app.slint), [WebGUI server](../build/WEBGui/webgui/server.py) |
| [Docker deployment](webgui-docker-deployment.md) | Identified the optional live SQLite directory bind separately from the 14 supplied mappings and from PostgreSQL physical storage. | [Standard Compose](../build/WEBGui/compose.yaml), [development Compose](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/compose.splined-dev.yaml), [SQLite reader](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/reconciliation.py) |
| [Provider credentials](credentials-providers.md) | Corrected legacy Docker and Windows paths, current Settings labels, optional archive encryption and connection-aware failover. | [Windows config](../build/Windows/src/config.rs), [WebGUI runtime](../build/WEBGui/webgui/runtime.py), [Settings controls](../build/WEBGui/webgui/static/operations.js) |
| [OAuth validation](oauth-validation.md) | Replaced the legacy-only Docker credentials default and corrected the Connections label. | [WebGUI runtime](../build/WEBGui/webgui/runtime.py), [provider connection controls](../build/WEBGui/webgui/static/operations.js) |
| [Media Classification Settings](media-classification-settings.md) | Explained independent sharing and current authoritative classification over cached Card content. Distinguished portable preferences from full recoverable settings. | [Classification contract](../schema/media-classification-settings.json), [Windows presentation](../build/Windows/src/application.rs), [WebGUI catalog projection](../build/WEBGui/webgui/catalog.py) |
| [COMP report policy guide](comp-report-policy.md) | Aligned the Windows connection label. Retained the policy scope and merged #444 terminology. | [Slint Settings](../build/Windows/ui/app.slint), [COMP contract](../schema/comp-report-policy.json) |
| [Windows SQLite guide](splined-media-database.md) | Replaced retired backup menu instructions and explained the separate recovery, evidence publication and live read-only options. | [Windows backup](../build/Windows/src/backup.rs), [Settings controls](../build/Windows/ui/app.slint), [incremental reconciliation](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/library_reconciliation.py) |
| [Windows build guide](windows-build-guide.md) | Replaced the universal legacy catalog path, and documented credential-capable full backups with optional encryption. | [Native runtime configuration](../build/Windows/src/config.rs), [archive format](../build/Windows/src/settings_archive.rs) |
| [Windows portable package readme](../release/README-WINDOWS.txt) | Updated the shipped operator instructions for Storage Root, both TOMLs, native state and Full Settings backup. | [Portable Windows resolver](../build/Windows/src/portable.rs), [Settings and Setup](../build/Windows/ui/app.slint) |
| [Settings UI contract](../schema/settings-ui.json) | Moved `scan.sqlite_shared`, `scan.postgres_coordination` and `scan.windows_client_lock` from the runtime panel to the Advanced Database Access block of Library & Files. The field objects retain their identifiers, defaults, runtimes, Advanced flags and validation. | [Slint Library & Files](../build/Windows/ui/app.slint), [Settings contract tests](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/webgui/tests/test_settings_contract.py) |

The [Media State guide](media-state-classification-policy.md), [source-policy
and range guide](source-policies-range-types.md), [build layout](build-layout.md)
and [release automation guide](release-automation.md) were reviewed and
retain their current authority, policy or release scope. The protected
behavioral JSONs, production source, storage definitions, Compose files,
and workflow files are unchanged from the `dev` baseline. The retired fixed
classification tables and independent manual policy approval remain historical.

### PR #406 validation

The canonical contract validator, 111 repository tests, 118 focused WebGUI
Python tests, 170 WebGUI JavaScript tests and both browser-product JavaScript
syntax checks passed locally. The documentation check verified 592 local
links and fragments and matched all 23 changed files to this matrix.
The parsed Settings comparison permits only the three field relocations.
The production, Compose, protected contracts and workflow trees match the
`dev` baseline. Native and installed evidence in the ledger remains tied to
the originally tested revisions.

## Historical DOC-01 and DOC-02 audit inventory

| Document or input | Disposition | Review result |
| --- | --- | --- |
| [AGENTS.md](../AGENTS.md) | UPDATED | Replaced the earlier fixed color/rank table with the December 2 functional-evidence and Config v5 presentation precedence. Retained repository governance and artwork write safeguards. |
| [README.md](../README.md) | UPDATED | Added UNKNOWN workflow links and distinguished the installed running version from the three distribution outputs. |
| [PRIVACY.md](../PRIVACY.md) | CURRENT | Its stated scope is the Windows desktop application. Local data, provider requests and opt-in diagnostic disclosure remain consistent with that scope. |
| [SECURITY.md](../SECURITY.md) | CURRENT | Retained the private vulnerability reporting route and scope. |
| [SUPPORT.md](../SUPPORT.md) | CURRENT | Retained support, backup and disclosure boundaries. |
| [LICENSE](../LICENSE) | CURRENT | Retained GPL reference. This audit does not change licensing terms. |
| [Documentation index](README.md) | UPDATED | Identifies the presentation guide and separates the historical upgrade and merged evidence from current guidance. |
| [Build layout](build-layout.md) | UPDATED | Removed the assertion that official WebGUI release jobs rerun source tests. Describes PR validation, exact-image smoke and official published artifacts. |
| [Installation and first run](installation-first-run.md) | UPDATED | Separates empty-catalog snapshot import from Advanced reconciliation and references path mapping. |
| [Windows operator guide](windows-guide.md) | UPDATED | Documents overview ownership, single-Album LAUNCH with no Release ID, direct review, UNKNOWN, biography restoration, track-scoped COMP, portable versioning and presentation defaults. |
| [WebGUI operator guide](browser-workspace-guide.md) | UPDATED | Adds explicit Artist selection, batch continuation, targeted diagnostics, barriers, UNKNOWN, refresh, queue controls and local versus published Help routes. |
| [Served WebGUI guide](../build/WEBGui/webgui/static/guide.html) | UPDATED | Replaces Markdown in preformatted HTML with functioning semantic navigation and a dashboard icon download. Points to published main for long guides. |
| [Docker deployment](webgui-docker-deployment.md) | CURRENT | Source-root Compose context, loopback default, persistent mounts and independent PostgreSQL authority match the deployment inputs. |
| [Windows build guide](windows-build-guide.md) | UPDATED | Resolves Draft-before-implementation sequencing and distinguishes the credential-capable archive from the portable Settings file. Native smoke and CI advisory retain their separate meanings. |
| [Store channel](windows-store.md) | UPDATED | Corrects the manifest path and distinguishes Store live version, offline review bundle and GitHub/GHCR outputs. |
| [Release automation](release-automation.md) | UPDATED | Clarifies the evidence for each output of existing Workflows 01–03 and 20. Records the P2-05 owner decision. |
| [Release support](../release/README.md) | CURRENT | Active workflow files and offline bundle guidance remain consistent. Historical regression inputs are labeled. |
| [Windows portable readme](../release/README-WINDOWS.txt) | UPDATED | Corrects PostgreSQL coordination availability with local SQLite and distinguishes portable Settings from the Windows archive. |
| [Catalog authority](catalog-authority.md) | UPDATED | Records stable catalog identities, category/root handling, shared biography scope, verified writer provenance, PostgreSQL generation, queue and audit boundaries. |
| [Windows media database](splined-media-database.md) | UPDATED | Adds the accepted guarded post-target read/projection and supersession behavior. Explicit Refresh and schema upgrade remain independent. |
| [SQLite upgrade preparation](windows-schema-upgrade-preparedness.md) | UPDATED | Labels the 2.0.36 v2→v3 migration as historical and points to current publication behavior. |
| [Config v5](config-v5-reference.md) | UPDATED | Documents sharing, independent ranks and editable baselines, versioned portable filenames and archive distinctions. |
| [Media Classification Settings](media-classification-settings.md) | UPDATED | Traces every named group, exact rank and swatch, sharing positions, baseline resets, disabled presentations and evidence to the schema and client behavior. |
| [Media State policy delivery](media-state-classification-policy.md) | UPDATED | Cross-references configurable presentation precedence and the three independent default name conditions. |
| [COMP report policy](comp-report-policy.md) | UPDATED | Cross-references COMP Album NAME and Track NAME defaults without changing Track scope, authority or pinned decisions. |
| [Lifecycle policy](lifecycle-policy.md) | UPDATED | Replaces legacy color-specific examples with evidence-based presentation and updates merged #413 and remediation references. |
| [Policy Register](POLICY-REGISTER.md) | UPDATED | Aligns existing policy IDs, the pending COMP NAME condition and single fixed OVERRIDE DOT with the owner-approved presentation contract. |
| [Policy Index](POLICY-INDEX.md) | UPDATED | Updates the #413 historical status and traces current source, settings, authority and remediation evidence. |
| [Schema validation ledger](SCHEMA-VALIDATION.md) | UPDATED | Retains #413 measurements at their original head and records #433–#441 evidence, P2-02 exceptions and installed acceptance boundaries. |
| [Source policies and ranges](source-policies-range-types.md) | CURRENT | Provider, range, fallback, source selection and write authority remain distinct. Provider result equality across clients is outside the claim. |
| [Credentials and providers](credentials-providers.md) | CURRENT | Validated setup and policy routing remain distinct from portable Settings. No live credentials were exercised. |
| [MusicBrainz OAuth](musicbrainz-oauth.md) | CURRENT | The provider flow, credential file and recovery references are compatible with current source. |
| [OAuth validation](oauth-validation.md) | CURRENT | Retained the existing provider-validation scope and separate failure guidance. |
| [Windows/WebGUI loading parity](windows-webgui-loading-parity.md) | HISTORICAL — RETAIN | Clearly labels the 3.0.24 comparison. These measurements do not describe current loading, P2-02 or P2-03. |
| [3.0.40 notes](https://github.com/scottia/S-P-L-I-N-E-D/releases/tag/3.0.40), [3.0.41 notes](https://github.com/scottia/S-P-L-I-N-E-D/releases/tag/3.0.41), [3.0.42 notes](https://github.com/scottia/S-P-L-I-N-E-D/releases/tag/3.0.42) | HISTORICAL — RETAIN | All three tags resolve to published GitHub releases. Their original dates, release changes and channels remain historical evidence. |
| [Compose](../build/WEBGui/compose.yaml), [environment example](https://github.com/scottia/S-P-L-I-N-E-D/blob/d4b0192c77f0b8b3d275fe5660e874986d8cea9b/build/WEBGui/docker/.env.example), [WebGUI Config](../build/WEBGui/webgui/config.example.toml), [Windows Config](../build/Windows/config.example.toml) | CURRENT | Verified documentation against the tracked inputs, mount scopes, option names and Config v5 structure. No installed credentials or external owner deployment were needed. |

## Historical findings and their merged resolutions

| Reference | Disposition | Evidence and minimum correction |
| --- | --- | --- |
| [Windows COMP report](../build/Windows/ui/app.slint), [WebGUI Fallback help](../build/WEBGui/webgui/static/index.html) and [WebGUI COMP reports](../build/WEBGui/webgui/static/app.js) | CORRECTED IN MERGED [#444](https://github.com/scottia/S-P-L-I-N-E-D/pull/444) | Artist and Fallback reports use Needs artwork, Needs thumbnail repair and Completed. The pending filter keeps its existing track membership, selection scope and show-all action. Config v5 continues to control track-name presentation. See the [validation ledger](SCHEMA-VALIDATION.md#comp-report-terminology-follow-up). |
| [Protected Lifecycle gate metadata](https://github.com/scottia/S-P-L-I-N-E-D/blob/9909d5bd0c9f31b5111cff7bb565e46ef27f4f77/schema/lifecycle-policy.json#L20-L25) and [current validation workflow](../.github/workflows/validate.yml) | CORRECTED IN MERGED [#443](https://github.com/scottia/S-P-L-I-N-E-D/pull/443) | The protected description reflects the former gate. Active approved governance is the automated trusted-base check and ordinary owner merge authorization. The existing [ledger note](SCHEMA-VALIDATION.md#protected-lifecycle-metadata-tracked-separately) records the exact stale fields. Protected JSON revisions require separate scope. |

The single OVERRIDE DOT is fixed in position and swatch count. Dark Grey is
its reset baseline. Both Settings renderers permit editing that swatch and
honor the current Enable and sharing controls. This is consistent with the
contract's configurable colors. The opposite writer's identity still comes
from verified coordination, independently of its display.

## Protected Lifecycle metadata follow-up

The protected-JSON row above records the original DOC-01/DOC-02 baseline.
Merged [PR #443](https://github.com/scottia/S-P-L-I-N-E-D/pull/443) updated four
descriptive values in the [Lifecycle contract](../schema/lifecycle-policy.json).
The metadata records the authority of functional evidence and Config v5
presentation, the current automated review gate, and the historical status of
the activation follow-ups. See the [validation ledger](SCHEMA-VALIDATION.md#protected-lifecycle-metadata-tracked-separately)
for the verified history and evidence. The shared LIFE rules, WebGUI
refinements and database authority are preserved.

## Historical DOC-01 and DOC-02 validation

- Compared 42 presentation rows with the canonical schema and both Config v5
  examples. Ran link and fragment checks across 32 Markdown documents and
  checked the served guide's local targets.
- Ran the canonical schema checks, 111 repository tests, eight WebGUI Python
  classification tests and 169 WebGUI JavaScript regressions.
- Reran eight native classification contract tests and three native
  application presentation tests using the Phase 2 binaries. The native
  source and schemas at that revision match the reviewed baseline. These
  checks covered rank changes, neutral color, the single OVERRIDE DOT and
  its sharing-dependent position, the COMP Album NAME, and Slint swatches.
- Rendered the actual WebGUI guide and Settings in Edge on a loopback test
  server with disposable PostgreSQL. Verified five guide anchors, the
  dashboard PNG download, the return link, the header Help popup, and all
  four linked published guides. In Settings, checked both sharing states,
  fixed DOT numbering, saved NAME and COMP Track ranks, and Disable Color
  control behavior.

Local evidence against this source does not establish the current live
Microsoft Store package version, installed owner acceptance for a particular
evaluation candidate, or production performance. The documentation correction
adds no release gate. Existing installed verification remains an owner
operation under the accepted workflows.
