# Windows Desktop

The default Windows workspace uses native Slint screens for the library, Artist Overview and the COMP report. The screens follow the WebGUI Desktop layout. Windows keeps its own SQLite database, Navidrome connection, queue, settings and verification code. WebGUI can be offline.

Use **Artwork tools** for the existing detailed editor and advanced controls. Return with **‹ Desktop**. Setup, Artist Art, album editing, source review, staging and Settings still use the established native screens. Launch with `--classic` to use the previous workspace for the entire session.

## Apply a display update while Windows is open

1. Download [the example profile](desktop-profile.example.toml) or the profile generated from the corresponding source revision.
2. In **Settings → Processing & Logs → Display → Desktop profile**, choose **Browse** and select the TOML file.
3. If the file changes, choose **Reload** to read it again. **Reset** restores the built-in layout and forgets the path.

Windows reads the file only on request. The last accepted sizes are retained with the Windows display preferences. An unavailable path, invalid data or a version mismatch leaves the current layout in place. A different app version starts with its own defaults.

Format 1 accepts exactly four fields and limits files to 4 KiB.

| Field | Accepted value |
| --- | --- |
| `format` | 1 |
| `client_version` | Exact Windows Cargo package version |
| `album_width` | 160–320 logical pixels for the minimum album tile width before UI scaling |
| `banner_percent` | 25–55 for the banner height as a percentage of its fitted width |

The loader cannot run scripts, replace binaries, change matching rules or deliver database changes. Code changes require a Windows build. No file watcher, shared database or automatic download is involved.

## Generate a profile from WebGUI source

From `build/Windows` with Python 3.11 or later, run

```powershell
python tools/export_desktop_profile.py desktop-profile.example.toml
python tools/export_desktop_profile.py --check desktop-profile.example.toml
```

The first command derives the wide Desktop album grid minimum and the artist banner proportions from `../WEBGui/webgui/static/display.css`. The banner ratio is rounded to a whole percent. The second command checks for drift without writing. The exporter stops if either measurement is ambiguous. It runs independently of WebGUI and Workflow 21.

## Native verification

```powershell
cargo test --locked --lib
cargo test --locked --bin splined
cargo build --locked --bin splined
```

The desktop render test uses an offscreen software window and fixture records. To capture the rendered screens, set `SPLINED_DESKTOP_CAPTURE` to an existing output directory before running the test.
