# SPLINED for Windows

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

Use the [release inventory](release-management-v4.md#version-inventory)
for the Windows crate, lockfile, manifest, MSIX and AppInstaller versions.
`LIFE-009` and `AUDIO-INTEGRITY-006` require separate evidence for native
behavior and package identity. An advisory PR check cannot certify native
compilation. Record the evaluated source and selected targets. Compare
them with the [production procedure](release-management-v4.md#production-procedure)
before reporting release readiness.

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `GUARD-001..004`, `AUDIO-INTEGRITY-006`, [Config v5 settings contract](../schema/settings-ui.json), and [release automation](release-automation.md).

This is the maintainer guide for building and packaging the native Windows
application. Installation, everyday use, backup, and troubleshooting belong in
the [Windows user guide](windows-guide.md).

The Windows application is one native Rust executable built by Cargo. Rust owns
the application state, media-library model, SQLite access, provider pipeline,
MusicBrainz review, artwork decisions, editing/upscale state, configuration,
credentials, backups, and update checks. Slint is the only GUI layer and renders
projections of that Rust state.

There is no managed GUI host, C ABI application bridge, worker executable, or
runtime application DLL.

## Build

From the repository root:

```powershell
cargo fmt --manifest-path build/Windows/Cargo.toml -- --check
cargo check --locked --manifest-path build/Windows/Cargo.toml --all-targets
cargo test --locked --manifest-path build/Windows/Cargo.toml --lib
cargo build --locked --release --manifest-path build/Windows/Cargo.toml --target x86_64-pc-windows-msvc
```

The release executable is:

```text
build\Windows\target\x86_64-pc-windows-msvc\release\splined.exe
```

### Evaluation and official release workflows

Workflow 20 is the rapid Windows and WebGUI evaluation path for current dev or
an explicit PR. Its artifacts are QA-only, carry release_eligible false, and
are never consumed by an official release.

Workflows 01–03 are the official main release entry points. Workflow 01 builds
both applications, Workflow 02 builds Windows only, and Workflow 03 builds
WebGUI only. Each run pins the dispatch commit on main, chooses the next
available numeric main release tag, validates a no-MSIX candidate Build Report,
and keeps its candidate identity inside the same run.

After the candidate Build Report passes, selected targets use a clean
full-source build.
Windows releases produce and validate the portable archive and unsigned
production MSIX from the same executable. WebGUI releases build and smoke-test
the exact production container. A second Build Report
must pass before tagging. Pinned git-cliff generates release notes, the GitHub
Release is published, and WebGUI targets publish the exact smoke-tested image
to GHCR. Windows targets then retain an offline Microsoft Store draft/review
bundle. Partner Center submission is not performed.

No candidate or build run ID is copied between workflows. Source tests are not
repeated after the validated dev-to-main promotion, and Workflow 20 artifacts
cannot substitute for an official main build.
Compatible Windows compiler state and WebGUI Docker layers may be warmed from
Workflow 20 using the current `dev` head as the cache identity, but the exact
`main` source is always built, packaged and smoke-tested as new release assets.
Workflows 01 and 02 do not repeat Rust/Slint strict tests, checks, formatting or
linting; their only Cargo command is the production release build.

### Production-equivalent local PC test build

For routine local iterations, close SPLINED and double-click
`E:\apps\SPLINED\Apply Quick Local Update.cmd`, or run:

```powershell
.\build\Windows\scripts\Install-LocalTestBuild.ps1 -Quick
```

Quick mode reuses unchanged optimized Cargo objects, verifies and replaces the
complete executable, then reopens SPLINED. It does not patch a running process
or produce a release artifact.

Before repository promotion or Microsoft Store preparation, close SPLINED and
double-click `E:\apps\SPLINED\Apply Local Test Build.cmd`, or run:

```powershell
.\build\Windows\scripts\Install-LocalTestBuild.ps1
```

The production-equivalent path clears the target-specific release output, disables Cargo incremental
code generation, and uses the same locked optimized build command as the
GitHub Windows release. It verifies the resulting PE and SHA-256, installs it at
`E:\apps\SPLINED\splined.exe`, and reopens the app. It does not commit, push,
tag, run a GitHub workflow, or touch Microsoft Store state. The clean build is
slower than an incremental compile, but makes the local runtime representative
of the executable produced by the release workflow. The optimization is
required because the real 3,884-album library makes an unoptimized Windows UI
too slow for valid testing. This local executable is not a release candidate.

For repository changes, open the topic Draft PR against `dev` before
implementation according to [AGENTS.md](../AGENTS.md). Local build approval,
owner authorization to merge, and release authorization are distinct steps. Pull requests do not automatically execute strict Windows Rust/Slint
validation. The retained **Windows Rust/Slint — advisory** compatibility check
runs on Ubuntu and reports **Not run — permanent PR policy exception** without
provisioning Rust or a Windows runner. This applies to Windows, Slint,
shared-schema, dependency, workflow, and promotion changes. Targeted local
Windows compilation and regression testing remains appropriate in the isolated
E: acceptance environment. Official Workflows 01 and 02 trust the reviewed
dev-to-main promotion, confirm the exact main identity, then perform the native
optimized build, portable smoke, MSIX contract and isolated development-package
validation from the same executable. The retained Store result is an offline
draft; no Partner Center submission occurs.

`build/Windows/build.rs` compiles `build/Windows/ui/app.slint` and embeds build identity.
The executable links directly to the Rust library modules in `build/Windows/src`.

## Runtime layout

A fresh portable archive contains only:

```text
SPLINED\
  splined.exe
  README-WINDOWS.txt
```

Local SQLite without coordination creates neither shared-policy JSON during Setup Save. Shared SQLite without coordination creates or adopts the local media-state and COMP policy files in the chosen Provider Credential Directory. PostgreSQL artwork coordination is an independent option in either SQLite mode. Setup validates the selected connection and both policy snapshots before saving the coordination credential; Windows activates the authorized PostgreSQL media-state snapshot in memory without writing a local media-state mirror. COMP policy mirroring remains separate. See [credentials and policy routing](credentials-providers.md) and [media-state policy delivery](media-state-classification-policy.md). The executable embeds the built-in policy defaults; packages do not install a second policy beside `splined.exe`.

Portable startup discovers `config.toml` and `ui.toml` beside the executable,
or uses an installation-scoped Windows bootstrap to locate an explicitly
selected Configuration Path. Config v5 records that selected path as
`configuration_path`; the bootstrap stores only the path and is not another
settings authority. A v3.0.10 or earlier `configuration-location.toml` is
migrated once and removed. A packaged MSIX launch discovers the TOMLs beneath
the current package family's `LocalState\SPLINED` directory. Legacy portable
`data\config.toml` remains discoverable. A clean first launch creates only the
disposable `splined-setup.tmp` draft beside the executable, and no configuration,
database, cache, log, credential, or obsolete bootstrap directories. Missing,
invalid, or operationally incomplete Config v5
opens structured Setup. Only explicit validated **Save & Open Settings** creates
the configured application-owned directories and writes Config v5 atomically.
The executable and read-only package assets remain separate from writable
state.

Config v5 remains authoritative. Structured Slint Settings maps directly onto
the Rust Config model; it does not use raw TOML or a separate settings
authority. The Setup draft is deleted after both TOMLs and Configuration Path
bootstrap is verified. Under Storage v2 both TOMLs live in `_config/windows`,
provider JSON defaults to `_credentials/windows`, and the native catalog is
`_db/sqlite/splined.db`. Supported legacy installations still open their
configured catalog under `scan.cache_dir`. Full Windows Settings backups
include credentials and offer optional password encryption. Portable Config
v5 `.SPL` exports omit credentials. [Storage Architecture v2](storage-architecture-v2.md)

Cross-client Album artwork coordination is optional. In **Settings →
Connections**, save and test **Album Coordination** against the same PostgreSQL
service used by WebGUI, then restart Windows once to start the worker. The
server, username, and password stay in the protected credential directory;
they are not written to Config v5, SQLite, logs, SNAPs, or diagnostics.
`SPLINED_COORDINATION_DATABASE_URL` remains an environment override for
managed launches and automated testing. With neither source configured,
Windows retains normal standalone behavior. Verified Windows writes are still
queued durably in SQLite if a configured service is temporarily unavailable.
Use TLS and a narrowly permitted PostgreSQL account for non-loopback service
access.

## Application modules

- `src/application.rs`: library views, filters, selection, candidate,
  MusicBrainz, source order, and adjustment state.
- `src/scan_controller.rs`: sequential in-process run orchestration, STOP, and
  decision flow.
- `src/media_database.rs`: authoritative `splined.db` projection and updates.
- `src/override_coordination.rs`: optional PostgreSQL last-writer exchange plus
  the durable SQLite acknowledgement/outbox boundary.
- `src/scan_runtime.rs`: real provider/artwork processing.
- `src/settings.rs` and `src/credential_store.rs`: Config v5 and provider
  credential services.
- `src/backup.rs`: selective `.spl` backup/restore, normal restorable SQLite
  online backups, secret-safe diagnostic summaries, and validated authoritative
  Windows SQLite reconciliation snapshots.
- `src/update.rs`: native Store query or pinned portable release notification.
- `ui/app.slint`: functional validation surface only; it does not own business
  decisions.

## Packaging

The portable ZIP and Store MSIX are produced from the same x64 Cargo-built
`splined.exe`. `build/Windows/package/Build-StorePackage.ps1` verifies Partner Center
identity, Store version, x64 PE architecture, file association, full-trust
declaration, and absence of extra DLL host artifacts. The development package
script installs an isolated signed MSIX, activates it through the registered
application identity, verifies LocalState initialization, and removes it.

The release workflow can ask the executable to validate itself without opening
the GUI:

```powershell
splined.exe --native-smoke
splined.exe --write-build-info build-info.json
```

## Validation

The historic root-crate architecture tests are outside the current source layout.
The official Windows release portable allowlist and native smoke checks remain active. Reestablish
current-layout architecture coverage before treating past test claims as current.
Controller and library unit tests cover real state transitions without placing
business authority in Slint callbacks.

The PR compatibility report is informational and never modifies source. It
records the tested revision and permanent policy exception without claiming
that unexecuted diagnostics passed. Release and recovery workflows keep their
existing build, package, smoke, and strict-validation responsibilities.
