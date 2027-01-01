# Installation and first run

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

Choose the [v4 storage root](storage-architecture-v4.md) and a fresh
[installation database](catalog-authority.md). Windows uses SQLite and
WebGUI uses PostgreSQL. Keep earlier roots and backups untouched. Restart
only with this installation's own database. For `LIFE-008` and `SAFE-001`,
verify media mappings and permissions before indexing. Select standalone
indexing or an authorized Navidrome library. A previous SPLINED catalog
is never an import source. See [WebGUI deployment](webgui-docker-deployment.md).

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [catalog authority](catalog-authority.md), `LIFE-002`, `LIFE-008..009`, and `GUARD-001..004`.

SPLINED supports the native Windows Rust/Slint application and the
Python/browser WebGUI deployed with PostgreSQL, including on Linux/Ubuntu.
Use the corresponding supported distribution or source build. The retired
root-native Linux CLI is not a supported target. Keep configuration,
credentials, and databases outside source control.

## Windows portable

Extract the Windows ZIP to a writable directory and run `splined.exe`. The
fresh archive contains exactly:

```text
SPLINED\
  splined.exe
  README-WINDOWS.txt
```

The Cargo-built executable contains the Rust application and Slint GUI. Normal
startup and scans do not extract executable code, load an application bridge,
or launch a SPLINED processing child; the application runs as one process.

The default is `v2_common` beneath the portable application directory. Use
**Storage Root → Browse** in Setup to choose an external or shared root. You
can browse to an existing `_config/windows` folder as well. Setup loads its
saved Windows paths and SQLite options for review. Select **Open Existing
Configuration** to use those settings, or **Save & Open Settings** to save
edits. For a fresh root, browse to the Music Library, optionally load a
portable `.SPL` from Windows or WebGUI, and select **Save & Open Settings**.
Portable `.SPL` files leave storage paths and the SQLite sharing choice
local to this installation. Setup writes `_config/windows/config.toml` and
`_config/windows/ui.toml`. The saved Storage Root is tied to your Windows
user and the executable's folder path, so a recreated folder at the same
path can reopen the existing config. A launch with `SPLINED_STORAGE_ROOT`
uses that explicit selection.
[Portable Storage Root lookup and first-run testing](windows-guide.md#how-portable-windows-remembers-the-storage-root)

### Windows first-run checklist

1. In Setup, use **Music Library → Browse** below **Storage Root**.
2. Check the SQLite location shown in Setup. The catalog lives under the storage root at `_db/sqlite/splined.db`.
   Setup reports the resolved database path, whether the file is new or
   existing, its size, and whether Windows identifies the storage as local or
   network-backed.
3. Enable **Shared/network SQLite** only after reading the
   [shared-database guide](splined-media-database.md#before-enabling-shared-mode)
   and confirming every client uses the same physical database and reliable
   cross-host locks. Leave it disabled for an independent Windows database.
   The extra Windows `.client-lock` is optional and off by default; enable it
   when every client can acquire it, and never refresh from two clients at once.
   Setup blocks saving a mapped-drive or UNC database path while Shared mode
   is off to prevent an accidental network build in local WAL mode. You can
   set the Shared option before choosing the Music Library. A prominent warning
   remains when Shared mode is on but the optional extra lock is off.
   Optional WebGUI PostgreSQL artwork coordination is independent of this SQLite choice; validate the connection before saving if enabled. See [credentials and policy routing](credentials-providers.md).
4. Confirm the displayed storage paths and configure any required providers.
5. Review ignored subdirectories, then select **Save & Open Settings**. The
   conversion-style status panel shows the current indexing/publication phase,
   estimated Album progress, current path, and error count while the initial
   library is loaded. Any failure remains in the red alert area so paths can be
   corrected and retried. The Setup screen retains direct links to this Windows
   guide and the shared-database guide.
6. Use structured Settings for scan behavior, source order/policies, artwork
   ranges, output, square/upscale, adjustments, and retention options.
7. Add provider JSON in Credentials and complete authorization where required.
8. Refresh Media Library Selection.
9. Run a READ scan before enabling LIVE WRITE.

As an alternative to typing an existing configuration, double-click an
unprotected `.spl` backup. Portable SPLINED imports its Config v5 settings into
the active `config.toml` before startup. When that archive has shared SQLite enabled
but the optional Windows `.client-lock` disabled, SPLINED asks Yes/No whether
to enable the extra lock; No leaves it off. An unavailable archive path opens
Setup with the imported fields for correction rather than preventing the app
window from opening. A password-protected backup opens Settings Files (.SPL) with
the archive preselected so its password can be entered.
Setup also offers **Existing settings (.spl)** and **Load into Setup**. This
reads either an unprotected or password-protected archive without saving it,
then fills the Setup fields for review. Use this when moving a portable
installation and correct any paths before selecting **Save & Open Settings**.

### Windows installed Microsoft Store MSIX

The managed-install/update path is
**[Microsoft Store — Install SPLINED](https://apps.microsoft.com/detail/9p8g4gmbbvbs?hl=en-US&gl=US)**.
The live Store package provides Windows-managed installation, Microsoft Store
production signing and updates, package identity, Start menu activation,
manifest-owned `.spl` association, and normal Windows uninstall. Its application
payload is the same x64 Rust/Slint `splined.exe`.

Because an MSIX installation directory is read-only, Config v5 and interface
state live under
`%LOCALAPPDATA%\Packages\<package-family>\LocalState\SPLINED`. Configured
absolute, mapped, and UNC resources remain unchanged. This differs from the
portable ZIP above, which requires no package installation and keeps its
root-relative state under `<portable-root>` unless Setup selects another
Configuration Path.

Maintainer packaging, validation, Store submission, and exact-tag recovery are
documented in the [release automation guide](release-automation.md). See the
[Microsoft Store Windows channel](windows-store.md) for installed identity and
update behavior.

### Windows upgrade

For Portable Windows, **Help > Check for Updates** reads GitHub Releases and
`windows-update.json` and compares numeric semantic release versions. A newer
version produces the Portable notification, explains that updating is manual,
and can open the official release page. The same version with a different build
commit is current, not an update. A manual current check displays **No SPLINED
update is available.**; an automatic/startup current check is silent. The user
downloads the current portable ZIP, closes SPLINED, and replaces only:

```text
splined.exe
README-WINDOWS.txt
```

Never replace or delete `data\`, SQLite, credentials, history, cache, logs, or
configured external state. No updater executable, hidden helper, command shell,
or self-replacement loop participates in this process.

For Microsoft Store installations, the same action uses native Microsoft Store
package APIs instead of GitHub and reports the available Store update count.
Installation remains owned by Microsoft Store (Library > Get updates). Store
users never receive Portable ZIP replacement instructions. The separate App
Installer template remains disabled and is not the Store update path. Windows
builds target only `x86_64-pc-windows-msvc`.

## Linux deployment

Linux/Ubuntu users deploy the supported **WebGUI Docker** application, backed by PostgreSQL. The retired root-native Linux CLI and nonexistent `release/README-LINUX.txt` are not supported build targets. macOS is not built by the `main` release workflow.

## WebGUI / Python

Deploy the required [WebGUI and PostgreSQL stack](webgui-docker-deployment.md), open
its browser address, and create the administrator with the deployment token.
In **Set Up WebGUI**, choose the server-visible Music Library and optionally
select a portable `.SPL` from either client. **Save Setup** writes
`_config/webgui/config.toml`. Configure provider credentials and use
**Library & Files → Catalog Maintenance** for the first full library refresh. Start in Read mode.

PostgreSQL owns the WebGUI catalog and persistent queue; Windows continues to
use its independent SQLite store. The optional import bootstraps an empty PostgreSQL catalog from a server-visible
SQLite snapshot. It keeps the stored path namespace. Separately, Advanced
SQLite Reconciliation compares a stable Windows snapshot against an existing
PostgreSQL catalog and maps the source root to the WebGUI root for safe changes.
For routine additions, moves, changes and removals, use **Apply Library
Changes**. A compatible optional read-only bind lets WebGUI consult Windows
SQLite while Windows is closed. See the
[WebGUI recovery guide](browser-workspace-guide.md#data-recovery-and-deployment),
[library change workflow](browser-workspace-guide.md#index-maintenance), and
[catalog authority](catalog-authority.md).

## Safe validation

Start with READ mode. Confirm provider access, MusicBrainz identity, candidate
ordering, destination paths, and run reports. Enable LIVE WRITE only after the
reported decisions match the intended policy.

For Windows-specific behavior, see [Windows guide](windows-guide.md). For all
settings, see [Config v5 reference](config-v5-reference.md).
