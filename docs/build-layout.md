# Release build source boundaries

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

Keep Windows in [build/Windows](../build/Windows/) and WebGUI in
[build/WEBGui](../build/WEBGui/). Use the [client source map](POLICY-INDEX.md#packaged-policy-and-validation)
for runtime defaults and the [release inventory](release-management-v4.md#version-inventory)
for build identity. Under `GUARD-001..004` and `AUDIO-INTEGRITY-006`,
validate topic PRs against `dev`. Keep owner evaluations and official
production packages separate.

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `GUARD-001..004` and `AUDIO-INTEGRITY-006`; [release automation](release-automation.md) distinguishes official builds from evaluation.

> Source-location inventory only. Application behavior and policy must be
> verified independently; this file does not approve conflicting legacy rules.

Workflows 01–03 are the supported single-run production release entry points.
Each pins `main`, validates and remembers its candidate internally, builds the
selected targets, validates a Build Report, and publishes the exact outputs.

## Active source roots

- `build/Windows/`: native Rust/Slint crate (`Cargo.toml`, `src/`,
  `ui/app.slint`, `gui/` resources, and `package/` Store tooling).
  A Windows build produces one native `splined.exe`.
- `build/WEBGui/Dockerfile`: container build definition.
- `build/WEBGui/webgui/`: Python runtime package, backend, browser assets,
  migrations, and WebGUI regression tests; the image copies this package to
  `/app/webgui` and runs `python -m webgui`.
- `schema/`: shared JSON/SQL runtime contracts, not duplicated between
  target folders. WebGUI includes these in GHCR at `/app/schema`; Windows
  embeds referenced defaults at compile time.
- `build/WEBGui/docker/config.example.toml`: default WebGUI Config v5 example included
  in the container at `/app/build/WEBGui/docker/config.example.toml`.
- `build/WEBGui/docker/compose.yaml`: source deployment configuration using the same
  Dockerfile as the official WebGUI release job.

The `build/` directory contains exactly two application-specific directories,
`WEBGui` and `Windows`. Policy documents and operator guides stay in
`docs/`, outside `build/`. Runtime-served `guide.html` is an application
asset, not the authoritative policy register.

## Workflows 01–03 reference chain

Before candidate approval, each official workflow checks the accepted
media-state, COMP and lifecycle policies, Config v5 UI metadata and SQLite
schema contracts and retains a candidate Build Report without creating an
MSIX.
Required pull-request validation separately checks protected JSON diffs in the
**Canonical policy JSON — review gate**. These enforce the existing approved
register, not a new policy or a deployed-database acceptance.

When the committed version is occupied, the workflow creates an immutable
temporary candidate that stamps `build/Windows/Cargo.toml`, its lockfile and
Windows package manifests, plus `build/WEBGui/webgui/backend/splined.py`. It
never writes that stamp to a protected branch. The Windows job compiles with
`--manifest-path build/Windows/Cargo.toml`; the WebGUI release builds and
smoke-tests the image using `build/WEBGui/Dockerfile`. Python and JavaScript
source tests belong to applicable PR validation. Official release jobs
consume validated promotion provenance and publish the exact smoke-tested image.

Docs and release source packages are distinct from the GHCR runtime image.
The image is controlled by `.dockerignore` and the Dockerfile COPY inputs.

## Current-source boundary

Retired root-native CLI sources, architecture tests, benchmarks, and old
file paths are outside the supported `/main` source layout. Historical
material is not an authority for new corrections; use current source and
the owner-approved policy register, with applicable PR validation.

This source map does **not** certify documentation policy correctness.
Conflicting behavior contracts remain subject to owner approval.
