# S:P:L:I:N:E:D — supported source and policy documentation

This directory covers the supported source in `build/Windows/` and
`build/WEBGui/`, catalog authority and the approved `schema/` contracts.
The [validation ledger](SCHEMA-VALIDATION.md) identifies proposed work and
historical evidence separately from current behavior.

## V4 development on `dev-v4`

Start with [AGENTS.md](../AGENTS.md), the [policy register](POLICY-REGISTER.md),
[source map](POLICY-INDEX.md) and [validation ledger](SCHEMA-VALIDATION.md).
The owner directed this sequence. [Design draft #511](https://github.com/scottia/S-P-L-I-N-E-D/pull/511)
and [contract draft #512](https://github.com/scottia/S-P-L-I-N-E-D/pull/512)
await review. Implementation requires subsequent authorization.

- [Delivery stages and acceptance](splined-v4-design.md) retain the 3.0.56 functional baseline.
- [Storage and Setup](storage-architecture-v4.md) and [catalog authority](catalog-authority.md) define fresh, independent installations.
- [Navidrome API](splined-v4-design.md#api-integration), [optional plugin](splined-v4-design.md#optional-splined-plugin-for-navidrome) and [COMP](comp-report-policy.md) describe indexed discovery and verified local reuse.
- [Evaluation and production](release-management-v4.md) covers future Workflow 21, direct promotion and permanent release history.

The source and operator guides distinguish current v3 instructions from
v4 requirements. Existing installations continue using their own v3 guides.

## Windows — `build/Windows/`

- [Install and first run](installation-first-run.md) — setup, supported distributions and safe first checks.
- [Windows application guide](windows-guide.md) — Artist/Album selection, artwork, COMP workflow and operator actions.
- [Windows source/build guide](windows-build-guide.md) — Rust/Slint crate, local validation and packaging.
- [Windows SQLite catalog and indexer](splined-media-database.md) — identity, refresh, generations, state, schema upgrade and sharing.
- [Historical SQLite v2→v3 upgrade safeguards](windows-schema-upgrade-preparedness.md) — operator preparation and backup.
- [Microsoft Store](windows-store.md) — Store-managed distribution, distinct from portable ZIP.

## WebGUI — `build/WEBGui/`

- [WebGUI workspace guide](browser-workspace-guide.md) — browser operations, PostgreSQL catalog/index maintenance and artwork review.
- [Docker deployment](webgui-docker-deployment.md) — canonical `build/WEBGui/docker/` Compose, Config v5, persistent volumes and shared `schema/`.
- [Catalog field authority](catalog-authority.md) — independent SQLite and PostgreSQL catalogs, retirement of synchronized fields.

## Shared contracts, policy and indexing

- [Approved policy register](POLICY-REGISTER.md) — **owner-authoritative** Artist/Album rankings, dots, visual safeguards and review boundaries.
- [Shared Windows/WebGUI lifecycle](lifecycle-policy.md) — [lifecycle-policy.json](../schema/lifecycle-policy.json) common behavior outcomes, native activation requirements, separate SQLite/PostgreSQL authority, WebGUI refinements and remaining validation gates.
- [Policy and indexer source map](POLICY-INDEX.md) — each canonical contract's actual Windows/WebGUI consumers and tests.
- [Storage Architecture v2](storage-architecture-v2.md) — historical v3 directory tree, WebGUI mounts, shared filename and Overview Card rules, and owner-run file reconciliation.
- [Documentation alignment inventory](documentation-alignment-inventory.md) — current reconciliation matrix, exact baseline and historical DOC-01/DOC-02 review.
- [Canonical policy and validation ledger](SCHEMA-VALIDATION.md) — packaging,
  loading, policy authority, raw versus effective content, CI and installed
  acceptance. Includes the historical #413 evidence, merged #443/#444 follow-ups, and the Storage v2 and Artist Overview evidence through #449.
- [Artist/Album state policy delivery](media-state-classification-policy.md) and [COMP report policy](comp-report-policy.md) — operational handling of the protected media-state and COMP JSON contracts. Neither creates a second rulebook.
- [Media Classification Settings](media-classification-settings.md) — editable local baselines, ranks and fixed DOT positions.
- [Config v5 reference](config-v5-reference.md) and [source policies/ranges](source-policies-range-types.md) — settings and candidate/artwork rules.
- [Credentials/providers](credentials-providers.md), [MusicBrainz OAuth](musicbrainz-oauth.md) and [OAuth validation](oauth-validation.md).

Windows embeds the [Media State](../schema/media-state-classification.json),
[COMP](../schema/comp-report-policy.json) and
[Lifecycle](../schema/lifecycle-policy.json) JSON from the same source
directory that WebGUI packages. In v3, Media State and COMP can be delivered as
validated PostgreSQL revisions. V4 retires cross-client policy delivery. Lifecycle loads and validates locally
in both clients. The automated canonical-policy review gate covers all three.
[SQLite DDL](../schema/media.sql) and [Config v5](../schema/settings-ui.json)
serve separate catalog and settings roles.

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
