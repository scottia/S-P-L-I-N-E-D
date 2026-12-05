# DOC-01 and DOC-02 documentation review inventory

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

## Audit inventory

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
| [Compose](../build/WEBGui/docker/compose.yaml), [environment example](../build/WEBGui/docker/.env.example), [WebGUI Config](../build/WEBGui/docker/config.example.toml), [Windows Config](../build/Windows/config.example.toml) | CURRENT | Verified documentation against the tracked inputs, mount scopes, option names and Config v5 structure. No installed credentials or external owner deployment were needed. |

## Additional active references and discrepancies

| Reference | Disposition | Evidence and minimum correction |
| --- | --- | --- |
| [WebGUI in-workspace Fallback explanation](https://github.com/scottia/S-P-L-I-N-E-D/blob/9909d5bd0c9f31b5111cff7bb565e46ef27f4f77/build/WEBGui/webgui/static/index.html#L78) and [Windows report filter label](https://github.com/scottia/S-P-L-I-N-E-D/blob/9909d5bd0c9f31b5111cff7bb565e46ef27f4f77/build/Windows/ui/app.slint#L3199-L3202) | SOURCE/POLICY CONFLICT — OWNER REVIEW REQUIRED | Runtime copy still uses a fixed Blue label for pending work. The Config v5 baseline is Cyan for pending Track NAME and can be customized. The internal evidence token can remain independent. The minimum source correction is copy-only neutral labeling such as “needs artwork,” with selection/filter behavior preserved. The served `/guide` and operator guides now use the functional condition; the application templates were retained. |
| [Protected Lifecycle gate metadata](https://github.com/scottia/S-P-L-I-N-E-D/blob/9909d5bd0c9f31b5111cff7bb565e46ef27f4f77/schema/lifecycle-policy.json#L20-L25) and [current validation workflow](../.github/workflows/validate.yml) | SUPERSEDED — CROSS-REFERENCE REQUIRED | The protected description reflects the former gate. Active approved governance is the automated trusted-base check and ordinary owner merge authorization. The existing [ledger note](SCHEMA-VALIDATION.md#protected-lifecycle-metadata-tracked-separately) records the exact stale fields. Protected JSON revisions require separate scope. |

The single OVERRIDE DOT is fixed in position and swatch count. Dark Grey is
its reset baseline. Both Settings renderers permit editing that swatch and
honor the current Enable and sharing controls. This is consistent with the
contract's configurable colors. The opposite writer's identity still comes
from verified coordination, independently of its display.

## Protected Lifecycle metadata follow-up

The protected-JSON row above records the original DOC-01/DOC-02 baseline.
Draft [PR #443](https://github.com/scottia/S-P-L-I-N-E-D/pull/443) updates four
descriptive values in the [Lifecycle contract](../schema/lifecycle-policy.json).
The metadata records the authority of functional evidence and Config v5
presentation, the current automated review gate, and the historical status of
the activation follow-ups. See the [validation ledger](SCHEMA-VALIDATION.md#protected-lifecycle-metadata-tracked-separately)
for the verified history and evidence. The shared LIFE rules, WebGUI
refinements and database authority are preserved.

## Validation for this alignment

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
