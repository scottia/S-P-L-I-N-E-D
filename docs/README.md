# SPLINED documentation

## Start here for 4.0.6

Use [AGENTS.md](../AGENTS.md) for repository work. Check the [policy register](POLICY-REGISTER.md)
for owner requirements, the [source index](POLICY-INDEX.md) for implementation
and the [validation ledger](SCHEMA-VALIDATION.md) for evidence and open differences.
The [alignment inventory](documentation-alignment-inventory.md) connects these records.

- [Release lineage](release-management-v4.md#recorded-406-lineage) identifies the published source. Development targets `dev`. The owner initiates Workflow 20 for evaluation.
- [Storage and Setup](storage-architecture-v4.md) and [catalog authority](catalog-authority.md) cover independent installations. Use the [indexer map](POLICY-INDEX.md#catalog-and-discovery-paths) for local indexing, Navidrome import and live lookups.
- [COMP artwork and identity](comp-report-policy.md) covers review, saving and verified reuse.

Sections marked **V3 reference** or **Historical** preserve prior operating
instructions and evidence. Use the original [eight-stage design](splined-v4-design.md),
[API proposal](splined-v4-design.md#api-integration) and [optional plugin](splined-v4-design.md#optional-splined-plugin-for-navidrome)
to trace design intent. Check delivered capabilities against the source index.

## Windows — `build/Windows/`

- [Install and first run](installation-first-run.md) — setup, supported distributions and safe first checks.
- [Windows application guide](windows-guide.md) — Artist/Album selection, artwork, COMP workflow and operator actions.
- [Windows source/build guide](windows-build-guide.md) — Rust/Slint crate, local validation and packaging.
- [Windows SQLite catalog and indexer](splined-media-database.md) — identity, refresh, generations and state. Earlier sharing procedures are historical.
- [Historical SQLite v2→v3 upgrade safeguards](windows-schema-upgrade-preparedness.md) — operator preparation and backup.
- [Microsoft Store](windows-store.md) — Store-managed distribution, distinct from portable ZIP.

## WebGUI — `build/WEBGui/`

- [WebGUI workspace guide](browser-workspace-guide.md) — browser operations, PostgreSQL catalog/index maintenance and artwork review.
- [Docker deployment](webgui-docker-deployment.md) — WebGUI build context, Compose, PostgreSQL and persistent storage.
- [Catalog field authority](catalog-authority.md) — independent SQLite and PostgreSQL catalogs, retirement of synchronized fields.

## Shared contracts, policy and indexing

- [Approved policy register](POLICY-REGISTER.md) — **owner-authoritative** Artist/Album rankings, dots, visual safeguards and review boundaries.
- [Shared Windows/WebGUI lifecycle](lifecycle-policy.md) — [lifecycle-policy.json](../schema/lifecycle-policy.json) required outcomes, separate SQLite/PostgreSQL authority and outstanding runtime evidence.
- [Policy and indexer source map](POLICY-INDEX.md) — Windows and WebGUI consumers, test paths and coverage gaps.
- [Storage Architecture v2](storage-architecture-v2.md) — historical v3 directory tree, WebGUI mounts, shared filename and Overview Card rules, and owner-run file reconciliation.
- [Documentation alignment inventory](documentation-alignment-inventory.md) — current reconciliation matrix, exact baseline and historical DOC-01/DOC-02 review.
- [Canonical policy and validation ledger](SCHEMA-VALIDATION.md) — packaging,
  loading, policy authority, raw versus effective content, CI and installed
  acceptance. Includes the historical #413 evidence, merged #443/#444 follow-ups, and the Storage v2 and Artist Overview evidence through #449.
- [Artist/Album state policy delivery](media-state-classification-policy.md) and [COMP report policy](comp-report-policy.md) — operational handling of the protected media-state and COMP JSON contracts. Neither creates a second rulebook.
- [Media Classification Settings](media-classification-settings.md) — editable local baselines, ranks and fixed DOT positions.
- [Config v5 reference](config-v5-reference.md) and [source policies/ranges](source-policies-range-types.md) — settings and candidate/artwork rules.
- [Credentials/providers](credentials-providers.md), [MusicBrainz OAuth](musicbrainz-oauth.md) and [OAuth validation](oauth-validation.md).

The [Media State](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json)
and [Lifecycle](../schema/lifecycle-policy.json) contracts remain protected.
The [owner review record](SCHEMA-VALIDATION.md#owner-review) compares those inputs
with packaged defaults and native behavior. Checking the repository files alone
cannot establish runtime loading. See the [catalog paths](catalog-authority.md)
before applying guidance for the [reference SQLite DDL](../schema/media.sql)
or [Config v5 settings](../schema/settings-ui.json).

## Release and build boundaries

- [Build directory layout](build-layout.md) — current source paths and release inputs.
- [Official release automation and Workflow 20 evaluation](release-automation.md) — official single-run Workflows 01–03 from `main`; Workflow 20 is nonpublishing evaluation only.
- [Root release support](../release/README.md) — scripts, templates and synthetic regression fixtures.

The [Windows 3.0.24 loading audit](windows-webgui-loading-parity.md) retains
historical measurements. Git history retains other superseded implementation
and acceptance records.

Use the [owner-approved register](POLICY-REGISTER.md) for normative requirements
and the [source map](POLICY-INDEX.md) for implementation and test references.
Source and CI evidence are separate from installed-client acceptance.
[AGENTS.md](../AGENTS.md) governs repository work. Relevant policy IDs include
`STATE-POLICY-001..004`, `LIFE-001..009` and `GUARD-001..004`.

[Repository home](../README.md)
