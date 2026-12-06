# Installation and first run

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [catalog authority](catalog-authority.md), `LIFE-002`, `LIFE-008..009`, and `GUARD-001..004`.

SPLINED supports the native Windows Rust/Slint application and the
Python/browser WebGUI deployed with PostgreSQL, including on Linux/Ubuntu.
Use the corresponding supported distribution or source build. The retired
root-native Linux CLI is not a supported target. Keep configuration,
credentials, and databases outside source control.

## Windows portable

Extract splined.exe to its application folder. In first-run Setup, select a SPLINED Storage Root and your existing music-library folders. The portable default is v2_common beside the executable. You can set SPLINED_STORAGE_ROOT to a fully qualified local, mapped-drive or UNC path before launching the candidate.

Config v5 and Interface Settings are saved in _config/windows/config.toml and _config/windows/ui.toml. Provider credentials live in _credentials/windows. Existing music-library and scan settings retain their own paths. Set SQLite storage mode and optional Windows client locking for the intended catalog deployment. PostgreSQL artwork coordination remains an independent choice.

### Updating an existing installation

Use the [reviewed storage migration](storage-v2-migration.md) before pointing Windows at an existing library's v2_common. Preserve your established sqlite_shared and optional lock choices. Config v5 Settings Archives and portable preferences remain available from Backup & Recovery. The machine storage root is selected at the destination.

For independent Workflow 20 evaluation, use an isolated root and leave PostgreSQL coordination disabled unless its connection was deliberately configured for the evaluation instance. Use a disposable music library when exercising artwork writes. [Storage Architecture v2](storage-architecture-v2.md)

## Windows installed Microsoft Store MSIX

The packaged installation uses the same directory layout with v2_common under its application state directory as the default. The installation bootstrap or SPLINED_STORAGE_ROOT selects an alternate installation root. Keep the application package and the data location separate when preparing a portable and installed evaluation.

### Windows upgrades and update checks

**Help > Check for Updates** continues to distinguish the Portable and Microsoft Store channels. For Portable, close SPLINED and replace splined.exe and README-WINDOWS.txt from the official ZIP. Keep the selected storage root and other external state. The Store owns package updates through **Library > Get updates**. See [Microsoft Store Windows](windows-store.md) and [release automation](release-automation.md).

## Linux deployment

Linux/Ubuntu users deploy the supported **WebGUI Docker** application, backed by PostgreSQL. The retired root-native Linux CLI and nonexistent `release/README-LINUX.txt` are not supported build targets. macOS is not built by the `main` release workflow.

## WebGUI / Python

Deploy the required [WebGUI and PostgreSQL stack](webgui-docker-deployment.md), open
its browser address, and create the administrator with the deployment token.
Complete Settings with server-visible paths, configure provider credentials,
and run the first full library refresh. Start in Read mode.

PostgreSQL owns the WebGUI catalog and persistent queue; Windows continues to
use its independent SQLite store. The optional import bootstraps an empty PostgreSQL catalog from a server-visible
SQLite snapshot. It keeps the stored path namespace. Separately, Advanced
SQLite Reconciliation compares a stable Windows snapshot against an existing
PostgreSQL catalog and maps the source root to the WebGUI root for safe changes.
Use the [WebGUI guide](browser-workspace-guide.md#data-recovery-and-deployment)
and [catalog authority](catalog-authority.md) to choose the appropriate path.

## Safe validation

Start with READ mode. Confirm provider access, MusicBrainz identity, candidate
ordering, destination paths, and run reports. Enable LIVE WRITE only after the
reported decisions match the intended policy.

For Windows-specific behavior, see [Windows guide](windows-guide.md). For all
settings, see [Config v5 reference](config-v5-reference.md).
