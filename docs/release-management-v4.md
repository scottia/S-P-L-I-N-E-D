# Production releases and evaluation

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Source index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Use `GUARD-001..004`, `LIFE-009`, `WEB-LIFE-009` and `AUDIO-INTEGRITY-006`.
Keep application validation, owner evaluation, promotion and publication
as separate decisions. The [original design](splined-v4-design.md) records
the earlier branch plan.

## Lines of authority

| Source | What to verify |
| --- | --- |
| Topic PR → `dev` | Exact PR head, current base, mergeability, applicable source checks and owner approval for the merge. |
| `dev` → `main` | Same-repository promotion PR. Verify prior validation and owner acceptance. The [promotion job](../.github/workflows/validate.yml) checks current branch heads and merge-tree equality. It does not rerun ordinary source checks. |
| `main` | Official publication with separate owner authorization. [01](../.github/workflows/01-build-all-release.yml) builds both clients by default. [02](../.github/workflows/02-build-windows-release.yml) and [03](../.github/workflows/03-build-webgui-release.yml) call the shared workflow for Windows and WebGUI respectively. |
| `v4` | Separate evaluation line for Workflow 21. Never assume it has the same content as `dev`. |

## Recorded 4.0.6 lineage

| Step | Revision |
| --- | --- |
| [#552](https://github.com/scottia/S-P-L-I-N-E-D/pull/552) reviewed WebGUI head | `1c6bd88f87ece5d0061ee1d04207e24f744cee3e` |
| Merged `dev` | `74bbce6adf5bb426c890088c1f1381b4a6cb72ae` |
| [#553](https://github.com/scottia/S-P-L-I-N-E-D/pull/553) promoted `main` | `3d0a6f5bf5c22c57b37588a3d3de27095e1c1f20` |
| Annotated tag `4.0.6` | Tag object `7972bad58dbd1c43974fcb7387a3d9c931605758` resolves to [release commit `6400a9c465198dfa8118b56a2052219ff641c31b`](https://github.com/scottia/S-P-L-I-N-E-D/commit/6400a9c465198dfa8118b56a2052219ff641c31b). |

The first three revisions have identical trees. The release commit is a
child of the promoted SHA. Its eight changed lines are the version fields in
the six source files below. To reproduce the comparison with those objects
available locally, use the recorded SHAs even after the branches advance.

```sh
git rev-parse "4.0.6^{commit}" "4.0.6^"
git diff --exit-code 74bbce6adf5bb426c890088c1f1381b4a6cb72ae 3d0a6f5bf5c22c57b37588a3d3de27095e1c1f20
git diff 3d0a6f5bf5c22c57b37588a3d3de27095e1c1f20 "4.0.6^{commit}"
```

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

1. Review the topic PR and the actual checks on its final revision. Keep
   Windows native validation distinct from the PR advisory. Record applicable
   WebGUI Python, browser, PostgreSQL and Docker results. Preserve explicit
   runtime acceptance and the separate approval for each merge.
2. Verify the approved `dev` tree survives promotion to `main`. Stop if the
   intended source moved, a required check failed or the reviewed tree differs.
   Record both SHAs and the promotion PR.
3. Obtain separate approval for the target and release action. Official
   workflows run from `main`. The planner checks the current main SHA, the
   source version floor, tag history and release availability. Source validation
   belongs to development. Evaluation artifacts cannot supply release binaries.
4. Verify the [version plan](../.github/scripts/release_source_version.py)
   against the approved choice. An explicit `X.Y.Z` or `vX.Y.Z` must meet the
   merged minimum and exceed existing numeric versions. A blank selection uses
   the eligible merged version or advances the latest numeric patch. Stop on
   collisions, including prefixed tags, and on any unexpected version. See
   [#535](https://github.com/scottia/S-P-L-I-N-E-D/pull/535).
5. Compare source and selected version. If equal, the source SHA is the build
   SHA. Otherwise verify the [stamp](../.github/scripts/source_version.py)
   in the workflow's release child. Its sole parent must be the pinned `main`
   SHA. Inspect the actual diff for version fields only. Building a single
   target can still stamp both clients' version fields.
6. Check the candidate and final Build Reports, selected package identity,
   smoke results and checksums. Recheck `main` and release availability before
   publication. The peeled numeric tag must identify the exact built commit.
   Record the run, target, tag, SHA, archive checksums and any published image
   digest. Store distribution needs independent authorization.

Preserve every historical release and tag. Stop on unexpected differences,
partial publication or any missing evidence. Report the discrepancy before
retrying. Never overwrite an existing release or move a tag.

## Workflow 20

The owner alone initiates [Workflow 20](../.github/workflows/20-quick-portable-windows.yml).
Its normal source is `origin/dev`. For PR evaluation the
[selector](../.github/scripts/quick_portable_evaluation.py) resolves the
eligible PR head and the workflow verifies the fetched SHA. Record the
source SHA, target, evaluated version, run and candidate ID separately.
A runner stamp can change the candidate commit. A report-only run produces
no package. For example, [RC.249](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/53108410841)
evaluated the WebGUI head of #552. A skipped Windows build proves nothing
about Windows behavior.

## Workflow 21

[Workflow 21](../.github/workflows/21-quick-portable-windows.yml) was delivered
through [#522](https://github.com/scottia/S-P-L-I-N-E-D/pull/522). The workflow
definition can run from `dev` or `main`. It checks out `origin/v4` or verifies
the merge parents and tree for an eligible PR against `v4`. That source line
is distinct from the former `dev-v4` branch. Neither evaluation workflow
promotes or publishes a release.
