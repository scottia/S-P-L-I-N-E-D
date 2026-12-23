# Production releases and evaluation from SPLINED 4.0.0

> **SPLINED v4 · Stage 1 · Pending owner review on `dev-v4`.** This is a development requirement. The shipped clients still implement v3.
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Applies to `GUARD-001..004`, `LIFE-009`, `WEB-LIFE-009` and `AUDIO-INTEGRITY-006`.
This document defines required behavior. The [existing automation](release-automation.md)
still serves v3. Stage 1 changes no workflow, script, version, package, tag or release.

## Lines of authority

| Branch | Responsibility | Allowed destination |
| --- | --- | --- |
| `dev` | v3 maintenance and Workflow 20 evaluation | Existing owner-approved v3 promotion remains available. |
| `dev-v4` | Sole base for v4 drafts, policies, implementation, validation and future Workflow 21 evaluation | Direct protected PR to `main` after owner approval. Never route v4 through `dev`. |
| `main` | Official, continuous production source and release history | Owner-authorized Workflows 01, 02 and 03. Preserve existing tags, releases, downloads and provenance. |

**Historical evidence.** The accepted 3.0.56 annotated tag object
`ae02d50d6c7e7eef1e627a1fcd894b3ea01078cf` resolves to
[18e083f](https://github.com/scottia/S-P-L-I-N-E-D/commit/18e083f2576bfd3e31414d01c3405ca59b59ea35).
The original `main` and `dev-v4` baseline
[bf4e580](https://github.com/scottia/S-P-L-I-N-E-D/commit/bf4e5807dbdd44cda5f79a5b200d4c2684561bc1)
contains 3.0.55 in the six files below. Comparing the two trees shows only
those six version-bearing files differ. Preserve both historical objects.
Future versions must be committed before promotion.

## Version inventory

| Source | Value and check |
| --- | --- |
| [Cargo.toml](../build/Windows/Cargo.toml) and [Cargo.lock](../build/Windows/Cargo.lock) | The package and matching application lock entry use `X.Y.Z`. Leave dependency versions alone. |
| [Application manifest](../build/Windows/gui/app.manifest) | Windows assembly identity uses `X.Y.Z.0`. |
| [MSIX manifest](../build/Windows/package/Package.appxmanifest) and [AppInstaller template](../build/Windows/package/SPLINED.appinstaller.template) | Match four-component Identity, AppInstaller and MainPackage versions. Check package identity, update URI, filename and the generated installer metadata against the approved distribution. |
| [WebGUI backend](../build/WEBGui/webgui/backend/splined.py) | Match `VERSION` and the SPLINED version in `USER_AGENT` to `X.Y.Z`. Check displayed and packaged application identification. |
| [WebGUI Dockerfile](../build/WEBGui/Dockerfile) and Workflow 01 | Verify packaged backend, source URL and OCI `org.opencontainers.image.version` and `org.opencontainers.image.revision`. Record the tested image digest and GHCR version reference. |
| GitHub and distribution metadata | Match the numeric Git tag, release target, notes, checksums, build reports, portable archive, WebGUI archive, MSIX and applicable Store/update metadata. Distribution names may have platform prefixes. The Git tag has none. |

## Production procedure

1. Finish the authorized work in `dev-v4`. Resolve any intervening production
   changes under review. Never overwrite an intervening v3 release.
2. Commit the owner-selected version across the inventory in a reviewed PR.
   Re-read it from the resulting source. Reject missing or inconsistent values.
3. Evaluate both clients at that exact committed revision, including source
   tests, package identification, installed behavior and recorded evidence.
   A temporary runner stamp cannot establish the production version.
4. Obtain explicit owner approval for the specific promotion PR and revision.
   Confirm all applicable checks, conflicts and exact merge result.
5. Promote `dev-v4` directly to `main` by protected PR. Preserve the previous
   production history. Changing the reviewed tree requires renewed validation.
6. Verify the resulting production SHA on `main`, its tree against the approved
   candidate and its committed version. A merge SHA can differ from the candidate
   SHA. Record both. The full approved tree and version must agree.
7. Obtain separate owner publication authorization, then dispatch the applicable
   official workflow from `main`. Pin the verified production SHA. Build, inspect
   and smoke-test the chosen targets. Recheck source, version and availability
   before publication.
8. Create the numeric tag on that exact commit. Verify the peeled tag target and
   its presence in `main` history. For `4.0.0` the production commit itself
   contains `4.0.0`. No separate preparation commit.
9. Publish the verified selected outputs and reports. Record the commit, version,
   run and target plus each package checksum or image digest. Match the published
   assets to the tested bytes. Keep Windows and WebGUI outputs on one identity.
10. Retain the approved commit, permanent tag, GitHub Release, artifact references,
    update records and notes as a traceable production history.

Stop and report to the owner on any mismatch, stale head, existing or previously
published version, occupied tag, required auto-increment or unverified artifact.
Never choose an alternative version, replace a release, redirect an existing
tag or delete historical assets. A partial publication is a review issue.
Repeated execution is not permission to overwrite anything.

## Implementation map for later authorization

| Existing implementation on the Stage 1 base | Required v4 treatment |
| --- | --- |
| [Workflow 01](../.github/workflows/01-build-all-release.yml) lines 52–150 and 223–276 resolve `origin/main`, fetch `dev` for references, check occupied tags and use `choose_official_release_version`. When versions differ, `stamp-release` and a runner commit supply the bundle. | Retain main-only dispatch, serialized planning, exact checkout, version checks, bundle integrity and candidate report. Use only the committed version and production SHA. Remove the v4 automatic selection and extra commit path. No publication from an evaluation artifact. |
| [02 Windows](../.github/workflows/02-build-windows-release.yml) and [03 WebGUI](../.github/workflows/03-build-webgui-release.yml) dispatch 01 with `WINDOWS` or `WEBGUI`. 01 also supports both targets. | Retain delegation and target restrictions. Preserve selected asset compilation, package checks, health smoke, Build Reports and the existing source-test boundary. |
| 01 lines 623–625, 827–828 and 957–1028 label the image, push an annotated tag, create a release and inspect the tested image before GHCR publication. | Verify every output against the approved `main` SHA. Retain [Store packaging](../build/Windows/package/Build-StorePackage.ps1), [update tooling](../build/Windows/package/Publish-StoreUpdate.ps1), [git-cliff configuration](../release/cliff.toml) and independent Store authorization. |
| [source_version.py](../.github/scripts/source_version.py) reads all six files and also supports stamping and a normalized product digest. [release_source_version.py](../.github/scripts/release_source_version.py) has a strict `choose_release_version` and an official selector with next-patch behavior. | Retain strict checks including occupied numeric and v-prefixed tags. Use exact version and tree for release approval. Normalized digest comparisons remain diagnostic only. Keep existing v3 functionality. |
| [validate.yml](../.github/workflows/validate.yml) accepts PRs targeting `dev` and `main`. Its promotion job verifies same repository, exact branch heads and merge-tree equality only for `dev` → `main`. | Cover `dev-v4` PRs with all applicable checks first. Add explicit verified `dev-v4` → `main` provenance with the same head, base, validation and tree requirements. Update all relevant job conditions together. Reject unvalidated or stale candidates. |
| [Scope selection](../.github/scripts/validation_scope.py), [trusted diff](../.github/scripts/check_protected_policies.py), [contract validation](../.github/scripts/validate_release_policy_contracts.py) and [Windows advisory](../.github/scripts/windows_advisory.py) | Retain the trusted base and mandatory gate. Check manual fallback refs as well as PR refs. An advisory does not prove native compilation. Keep changes to the gate, its tests or readers separate from protected JSON revisions. |
| [Artifact contract](../.github/scripts/release_artifact_contract.py) and [release note baseline](../.github/scripts/release_note_baseline.py) | Review helper call sites, hashes, run/target metadata and historical baseline selection. Retain legacy history lookup. Distinguish helper coverage from steps actually run by 01. Verify ancestry for new production tags. |

## Workflow 21

Stage 7 copies [20](../.github/workflows/20-quick-portable-windows.yml) under a
distinct identity. The existing workflow supports manual test or report mode,
Windows portable and WebGUI targets, a fresh-build option and isolated PR
evaluation. Preserve Workflow 20 for `dev`. For 21 resolve `origin/dev-v4` or
an open same-repository PR with base `dev-v4`. Verify the intended revision
again before using it. Reject wrong repositories, branches, closed PRs, stale
heads and mismatched evaluation inputs.

- [quick_portable_evaluation.py](../.github/scripts/quick_portable_evaluation.py)
  currently enforces `dev`. Adapt PR validation separately for 21. Record the
  committed version alongside any temporary evaluation stamp and check allowed
  version-file changes. Isolate the stamp to the runner.
- [workflow20_candidate.py](../.github/scripts/workflow20_candidate.py) constructs
  candidate IDs, filters runs and resolves references. [workflow20_reuse.py](../.github/scripts/workflow20_reuse.py)
  handles reuse. Scope future lookups to 21 and its exact approved source,
  target and evaluation version. Preserve cache integrity and fresh-build mode.
  Keep evaluation references informational and release-ineligible.
- Retain [WebGUI artifact validation](../.github/scripts/webgui_evaluation_artifact.py),
  Windows portable checks, Docker health and version checks, target reports,
  provenance and downloads. Record exact SHA, branch, PR when applicable,
  committed and evaluated versions, run, candidate ID, artifact IDs and checksums.
  A report-only plan produces no application build.
- [Manual dispatch requires default-branch registration](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow).
  Obtain separate owner authorization for the repository registration process.
  Verify UI and API availability and selected source independently. Registration
  never grants promotion or publication authority.
- Exercise the relevant [regression scripts](../.github/scripts/) for promotion,
  validation scope, policy gates, quick evaluation, candidate selection and reuse,
  source versions, artifact integrity, release-note history and official workflows.
  Add v4 positives and wrong-base, stale-source, occupied-tag, wrong-artifact
  and stamp-leak negatives without reducing v3 coverage.

Stage 8 performs the owner-controlled evaluations. This review neither registers
nor dispatches a workflow. See [acceptance](splined-v4-design.md#stage-8--client-builds-and-testing).
