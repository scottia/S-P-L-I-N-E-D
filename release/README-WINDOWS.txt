S:P:L:I:N:E:D — Windows x64 portable release

CONTENTS

  splined.exe
  README-WINDOWS.txt

splined.exe is the complete Cargo-built Rust application with its Slint GUI.

FIRST RUN

1. Extract the complete SPLINED directory to a writable location.
2. Run splined.exe.
3. If Setup opens, choose or browse to your Storage Root and select Save & Open
   Settings. Choose Open Existing Configuration to use a saved config.

The fresh archive has no data directory. A validated first save creates these
files under the selected Storage Root:

  _config/windows/config.toml
  _config/windows/ui.toml

Storage v2 defaults to v2_common beside splined.exe. A Storage Root selected
in Setup is remembered in the current user's registry for that executable
folder path. Deleting and recreating the same folder can reopen the saved
workspace. To test a fresh Setup, use a never-used folder with no v2_common
beside the executable and no SPLINED_STORAGE_ROOT environment override.
The Windows Settings Files (.SPL) screen accepts compatible portable Settings
from either Windows or WebGUI.

All installations apply the SAME bundled, canonical media-state and COMP
behavioral-policy contracts, whether SQLite is standalone or shared. The
Shared SQLite option affects database storage/coordination only; it does not
select an alternative default or separately approved name-color/COMP policy.
Standalone mode does not require an independently managed policy file.

Optional WebGUI/PostgreSQL coordination is available with either local or
shared SQLite. Coordinated Setup requires a successful PostgreSQL Test before
Save. Windows activates validated PostgreSQL Media State in memory. COMP policy
mirroring has its own validated path.
Setup must not create blank JSON or overwrite a conflicting existing credential
or policy. Any policy revision conflict requires an explicit review.

Moving the portable directory also moves any Storage v2 data stored within it.
The default v2_common root resolves from the new application location. For an
explicit root, select its intended location in Setup or use Settings > Library
& Files > Use on Next Launch. An external root stays external until moved. Supported legacy
Config v5 files retain the existing locator and relative path rules. Absolute
mapped-drive and UNC paths remain explicit.

CONFIGURATION AND DATA

Config v5 controls the music library and runtime choices. Storage v2 puts the
native catalog under _db/sqlite/splined.db and provider credentials under
_credentials/windows. Existing data/config.toml remains discoverable for
supported legacy installations. In shared SQLite mode, native clients open
the same physical file and require reliable locking. WebGUI retains its
PostgreSQL catalog and can read shared SQLite through an optional read-only
directory bind for catalog reconciliation.

BACKUP

Portable Settings import/export transfers compatible Config v5 preferences and
excludes credentials, database connection details and machine-specific paths.
The suggested filename is SPLINED-Settings-v<running application version>.SPL.

Use Back Up Settings (.SPL) for the Full Settings archive, including
credentials. Add a password (optional) encrypts it. The four backup directory
preferences and the separate SQLite recovery and snapshot tools live in
Settings Files (.SPL). A password-protected archive opens there with its file
preselected. Reset forgotten password asks for confirmation before deleting
the selected archive. Cancel preserves the file. From an existing workspace
you can create a replacement from current settings with an optional password.

Double-clicking an unprotected Full Settings archive can load its Config v5.
Review any unavailable paths in Setup before saving. Portable SPLINED
maintains the current-user .spl file association when it starts.

PORTABLE UPDATES

Check for Updates identifies this as SPLINED Portable, reads GitHub
Releases plus windows-update.json, and compares semantic release versions. A
different commit at the installed version is not an update. Manual checks say
"No SPLINED update is available." when current; automatic no-update checks are
silent. When a newer version exists, SPLINED can open its official release page.
Portable SPLINED does not download or replace its own binaries. Close SPLINED,
extract the new release separately, then replace only:

  splined.exe
  README-WINDOWS.txt

Never replace or delete data\, splined.db, credentials, history, cache, logs, or
configured external resources during an upgrade.

Microsoft Store SPLINED is the equally supported managed-install/update Windows
channel. Store installations use Windows/Microsoft Store package deployment;
this Portable package remains the supported no-install/direct channel.

SECURITY

Normal startup and scanning do not extract, generate, rename, replace, launch,
or delete executable code. There is no managed GUI host, application DLL bridge,
worker executable, updater executable, hidden helper, command-shell lifecycle,
or self-reinvocation. Windows is x64 only (`x86_64-pc-windows-msvc`).

SUPPORT

Use Run Activity, the configured log directory, and run reports when reporting
a problem. Do not include credential file contents.
