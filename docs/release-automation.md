# Official release automation

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

Under `GUARD-001..004` and `AUDIO-INTEGRITY-006`, follow the
[production procedure](release-management-v4.md#production-procedure).
Validate topic PRs against `dev`. Workflow 20 is exclusively owner-run.
[Workflow 21](release-management-v4.md#workflow-21) targets the separate
`v4` source line. Neither supplies production artifacts.

Promote the reviewed `dev` tree to `main` by PR. After separate publication
approval, official Workflows 01–03 resolve the forward version, prepare
the selected build source, verify packages and tag the built SHA. Record
the [source and version lineage](release-management-v4.md#recorded-406-lineage).
Keep release notes tied to the [release configuration](../release/cliff.toml).

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `GUARD-001..004` and `AUDIO-INTEGRITY-006`; [build layout](build-layout.md). Official release validation and evaluation remain distinct.

Official releases are single-run workflows dispatched from `main`. Operators
do not copy candidate IDs or build run IDs between workflows.

| Workflow | Official output |
| --- | --- |
| `01. Build ALL [Release]` | Windows portable + unsigned MSIX draft, WebGUI source archive, GitHub Release, GHCR image, git-cliff notes, and offline Microsoft Store review bundle. |
| `02. Build Windows [Release]` | Windows portable + unsigned MSIX draft, GitHub Release, git-cliff notes, and offline Microsoft Store review bundle. No GHCR publication. |
| `03. Build WebGUI [Release]` | WebGUI source archive, GitHub Release, GHCR image, and git-cliff notes. No Windows or MSIX work. |

Each workflow automatically performs the same ordered release contract:

1. Pin the exact dispatch commit on `main` and allocate the next available
   numeric release tag. Workflow 20 artifacts and `/dev` candidate versions
   are never reused as official release inputs.
2. Confirm the exact `main` source/version identity and retain
   `splined-official-candidate-report`. This stage creates no MSIX, reruns no
   source tests, and records the internal candidate ID for the same run.
3. Prepare an immutable release commit when the version fields need a
   temporary stamp, then build every selected target from that exact commit.
4. Validate the selected build results and retain
   `splined-official-build-report`. No manual ID handoff is involved.
5. Verify that `main` and the release tag are still unchanged, tag the exact
   built commit, generate incremental notes with pinned git-cliff 2.14.2, and
   publish the GitHub Release.
6. Publish the exact smoke-tested WebGUI image to GHCR when WebGUI is selected.
   When Windows is selected, create the unsigned production MSIX and, after
   publication, retain the offline Microsoft Store draft/review bundle.

The official workflows never submit to Partner Center. The Store result is a
validated local draft artifact for independent review. Existing recovery tools
remain separate from this normal release path.

GitHub Releases contain the selected release files and notes. GHCR distributes
the smoke-tested WebGUI image for WebGUI targets. The offline Windows Store
review bundle is an input to a separately owner-controlled Store submission.
A tag or bundle cannot establish the live installed package version.
The owner accepted the existing release governance under P2-05.

Workflow 20 remains a `/dev` and PR evaluation path only. Its artifacts are
marked `release_eligible: false` and cannot satisfy any official-release stage.

Source validation belongs to the topic-branch → `dev` cycle. Once that exact
tree is promoted to `main`, official Workflows 01–03 trust the promotion rather
than repeating those suites. Release runs still build the selected production
assets, verify package identity, perform native/container smoke checks, and
require a valid final Build Report before tagging or publication.

Windows and WebGUI releases first identify the current `/dev` head and restore
only compatible compiler/Docker state keyed to that SHA when available. This
accelerates the build without accepting a Workflow 20 artifact: Cargo and
Buildx still evaluate the exact `main` release source, invalidate changed
outputs/layers, and produce newly validated release assets.

Workflows 01–03 do not run a Rust/Slint strict-validation suite. A Windows
selection performs the production release `cargo build`, followed only by the
asset identity, portable/native smoke, MSIX and isolated package validations
required for its Build Report.

Release and Store notes share
[`release/cliff.toml`](../release/cliff.toml) and the checked-in templates.
