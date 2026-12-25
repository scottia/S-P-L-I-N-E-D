# Windows Desktop

Windows has one native library, Artist Overview and COMP report. Select an artist, then use **Artist Art**, **Artist Albums**, **Staging** or **Comp Report**. Open an album from the grid or sidebar for detailed artwork controls. The back button returns to the current artist or report. Windows keeps its own SQLite library, Navidrome connection, queue and settings. WebGUI can be offline.

## Connected library

Windows reads the [selected Navidrome library](../../docs/splined-v4-design.md#windows) directly. Save the server, username and password in **Settings → Connections → Navidrome**. Use the same library ID and music root as WebGUI, mapped to the Windows path. The native song API needs password authentication even if artwork works with an API key.

Keep the existing connected v4 SQLite database. The first live import populates the artist directory. Later launches use the last complete import. Refresh the library to read changes already indexed by Navidrome. **Navidrome scan schedule** is off by default. Select an interval to have Windows request a scan and import after it finishes.

## Artist and album counts

The Artists list uses the primary album owner supplied by Navidrome. A guest appearance adds an album to the artist's overview without increasing their owned count. A guest can therefore have zero albums in the sidebar and several releases in the overview. Expand the artist to see matching releases. Curated compilations stay in the overview and COMP report.

The sidebar cycles through **Albums → Hide 0 Albums → Show All**. Hide 0 Albums filters the current artist results using the same ownership count as WebGUI. Returning to Show All includes guest-only artists again. The view is saved on exit.

Artist Overview fits the entire banner at its original aspect ratio. A softened background fills any extra space when the window and banner have different proportions. Resizing the window leaves the artwork file unchanged.

Album cards display the configured category in a single line on the cover. The year and cached rating appear below the title. The rating is read-only. Use the order and list controls beside Albums to change the view.

## Display Profiles

Open **Settings → Display Profiles**. **Automatic** uses Ultrawide when the window is at least 2.05 times as wide as it is tall. Choose **Ultrawide** to keep that layout at regular desktop widths. Its centered banner, 220-pixel album grid and 168-pixel candidate grid follow WebGUI at adaptive density. **Portrait** narrows the library and album cards. Choose **Apply** to use the layout. Clear **Remember profile** for a session-only layout.

Choose **Custom** under **Theme** for colors, frame, library buttons, control shape, artwork layout and background. Windows saves appearance, icon, launch and banner choices automatically. The icon changes inside SPLINED only. **Reset Custom Theme** keeps the launch and layout choices. **Restore Display Defaults** resets the layout choices only.

**System Default** opens the library. **Artist / Album Cards** and **Artist / Biography** open a completed artist from the filtered list when one is available. **Banner Stretch** fills the frame and can change proportions. Keep it off to preserve the image shape.

## Album Artwork

Select an album from the overview or the sidebar. The cover preview, track count and dimensions are on the left. **Find Images**, **MusicBrainz**, **Upload Art** and **Compare** sit above the choices on the right. The right pane keeps **EMBED Batch** and **WRITE Cover** visible while you browse. **Adjust Cover** switches the right pane to Filters and Advanced adjustment controls. Compare the original to the preview, then choose **Done** to return to the images. Use **Artist Overview** to go back.

Opening an ordinary album checks for a local cover. A missing cover starts review with automatic acceptance off. Opening an album with a cover leaves it in place. A folder read error does not count as a missing cover.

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
