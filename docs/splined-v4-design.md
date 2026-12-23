# SPLINED v4 client foundation

Windows and WebGUI each open a local library, show candidate covers, preview a selected picture and verify an individual embed. The first test is simple. Put a song on an artist album and on a curated compilation. The compilation should offer the artist album’s finished cover, even without a compilation release ID.

## Two independent installations

| Client | Application | Fresh store under its own `v4_common` |
| --- | --- | --- |
| Windows | `build/Windows` | `_db/sqlite/splined-v4.sqlite` |
| WebGUI | `build/WEBGui` | Dedicated PostgreSQL database `splined_v4` in `_db/postgres/data` |

Each client initializes its own empty store and checks the installation identity on reopen. Use a separate root per installation. Neither client reads previous SPLINED data or needs the other client. Music folders and their artwork are available for fresh indexing. Refresh discovers changes made in those folders.

[Storage paths](../build/WEBGui/webgui/storage-paths.json) retain `_config`, `_credentials`, `_db`, `_backups`, `_cache`, `_logs` and `_shared`. The last directory holds artwork resources inside one installation. Both builds use the same [table definitions and matching query](../build/WEBGui/webgui/library.sql) at build time.

## Try it on a test copy

Use a folder of tagged MP3 or FLAC files. Keep it outside installation storage. **Embed selected picture writes to the selected file.** Refresh and preview leave it alone. The initial test configuration uses a `Compilations` folder and a 1200-pixel square front picture. Edit `comp_folder` and `side` in the client’s `config.toml` to change those defaults. Keep the installation identity intact.

### Windows

Use Rust stable with the MSVC build tools. From the repository root run

```powershell
cargo run --locked --manifest-path build/Windows/Cargo.toml
```

Choose the music folder on first launch. The default root is `%LOCALAPPDATA%\SPLINED\v4_common`. Set `SPLINED_STORAGE_ROOT` before launch to choose another absolute path ending in `v4_common`. Settings live in `_config/windows/config.toml`.

### WebGUI

From `build/WEBGui`, run the setup command once with Python 3.12 or later. These commands use a Linux Docker host with Compose v2. Set the music path to the **test copy**. The container sees it as `/music`. Use a user with permission to replace files in that copy.

```sh
python3 -m webgui.setup --root "$PWD/v4_common" --music /music
export SPLINED_MUSIC=/absolute/path/to/test-music
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)"
docker compose up --build
```

Open [the local WebGUI](http://127.0.0.1:9757) as `admin` using `_credentials/webgui/admin.secret`. Keep that file and `postgres.secret` private. Only the WebGUI port is published, on loopback. Settings live in `_config/webgui/config.toml`. Use `docker compose down` to stop the services. Start them again with the same environment and storage.

## Test the v4 packages

Workflow 21 runs on pull requests into `v4` and on the resulting branch commit. Every PR builds both clients from the proposed merge. The summary and both manifests identify the tested revision. These packages are for development only.

For a manual build after integration, use [Workflow 20’s Run workflow menu](https://github.com/scottia/S-P-L-I-N-E-D/actions/workflows/20-quick-portable-windows.yml). Select **v4**, keep **TEST BUILD** checked, and select both Windows and WebGUI. The shared filename lets GitHub find the v4 workflow through the default branch. The v4 copy always rebuilds its packages. For an open v4 PR, check PR evaluation and supply its number. Leave the version empty or use the actual version without the development suffix.

**Windows.** Extract `splined-quick-portable-windows`. Compare `Get-FileHash .\splined.exe` with `SHA256SUMS.txt` and start the executable. Use the Windows instructions above to select an isolated music folder.

**WebGUI.** Extract `splined-webgui-release` into an empty directory on the Docker host. From that directory, load the tested image and unpack the Compose files. The standalone test below needs an unused `_splined_dev` folder, a free container name `splined-dev-v4` and an available host port. Use a fresh `DOWNLOADSDIR` for this test.

```sh
export DOWNLOADSDIR=/absolute/path/to/downloads MEDIADIR3=/absolute/path/to/test-music
export SPLINEDEV4_PORT=9757 TZ=UTC
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)"
sha256sum -c SHA256SUMS-WEBGUI-BUILD.txt
docker load -i release-assets/splined-webgui-container-image.tar.gz
dest="$DOWNLOADSDIR/scripts/splined/_splined_dev"
mkdir -p "$dest"
tar -xzf release-assets/splined-webgui-python.tar.gz --keep-old-files -C "$dest"
cd "$dest/build/WEBGui"
python3 -m webgui.setup --root "$DOWNLOADSDIR/0_backups/splined/v4_common" --music /music
docker compose -p splined-v4-dev -f compose.splined-dev.yaml --profile media up -d --no-build
```

Run setup only once. The [standalone Compose file](../build/WEBGui/compose.splined-dev.yaml) uses `dev-splined-v4:candidate` for the `splined-dev-v4` service, a private `splined-dev-postgres` service and the `media` or `all` profile. Only PostgreSQL mounts its data directory. Sign in as `admin` with the secret generated under the new root. This service maps host port `9757` to container port `8080` on all interfaces by default. For local-only access set `SPLINEDEV4_PORT=127.0.0.1:9757`. Use HTTPS through a reverse proxy for remote access. The ZIP contains the tested image. Check its tag and image ID against `webgui-build-manifest.json` with `docker image inspect dev-splined-v4:candidate`. Keep this standalone evaluation separate from any existing development installation.

**Existing PostgreSQL server.** The single-service development build uses the existing server and login from `PGHOST`, `PGPORT`, `PGUSER` and `PGPASSWORD`. Set `SPLINEDEV4_POSTGRES_DB=splined_dev4` in the host Compose environment for `PGDATABASE`. On first start the development wrapper creates only that database if the login has `CREATEDB`. Otherwise a server administrator can create it empty with the existing login as owner. No role creation or password change is needed. Keep the same login available on restarts. The WebGUI installation ID and empty-database checks still apply. Web sign-in uses `admin` and `_credentials/webgui/admin.secret`.

## Import once, match locally

The preferred source is an authorized Navidrome library. The first adapter uses a **consistent offline Navidrome SQLite backup**. Run it on the host that can read that backup. Keep the backup outside application storage. The example selects library 1 on a server labelled `home`. From the repository root run

```sh
python3 build/navidrome_export.py /path/to/navidrome.db home 1 build/WEBGui/v4_common/_config/webgui
```

For Windows, supply the Windows installation’s `_config/windows` directory as the last argument. Run the export separately for each installation. Map the same library root that Navidrome uses. Set `navidrome = "home:1"` in that client’s configuration, reopen it and choose **Refresh library**. Repeating the export and refresh picks up changes. Set `navidrome = ""` to use local files alone.

The adapter reads the [media file fields](https://github.com/navidrome/navidrome/blob/abf5bd951c8bde2e4ad1461c29dea2c42d38d68f/model/mediafile.go) and [participant roles](https://github.com/navidrome/navidrome/blob/abf5bd951c8bde2e4ad1461c29dea2c42d38d68f/persistence/sql_participations.go) of the selected library. It passes through relative paths, track and album IDs, artist credits in order, other roles, disc and track numbers, compilation membership and available recording and release IDs. No user accounts, sessions or playback history are exported. Each client reads its own `navidrome.jsonl` on refresh and checks the source and record count before committing. An incomplete import leaves the previous library available.

- **Connected source.** Keep Navidrome album IDs scoped to the server and library. Use its track artists for matching and keep album ownership separate. The configured curated folder also marks compilations.
- **Standalone.** Keep albums separate by folder. Read recording and artist IDs from the audio metadata. No service credentials are necessary.
- **COMP.** Look across artist albums for the same recording with a shared credited artist. Offer matching editions separately. Start from the full local `cover.jpg`, `cover.jpeg`, `cover.png` or `cover.webp`. When the file is missing, a previously verified COMP front for that recording and source album can supply the exact picture after a digest and size check. Ambiguous editions require selection. Unresolved rows remain visible.
- **Write.** Prepare a square PNG from the chosen picture. Recheck the review and file, stage the change, verify audio and non-front metadata, replace the file and read back the approved picture. Each result belongs to that installation.

## Remaining work

This first build exercises one mapped library, manual refresh and per-track review. The next integration work is scheduled imports, richer artist views and the full artwork tools. Keep matching local. Use MusicBrainz to supplement missing or ambiguous evidence or on explicit request.

Reuse the Navtagger API approach for authenticated capability checks, library selection, bounded requests and targeted refresh after verified changes. Keep provider credentials in the client. The optional SPLINED plugin can expose artwork actions inside Navidrome with its own settings. Save `artist.*`, `banner.*` and `cover.*` in the music folders so players can use them. A failed refresh must never repeat a completed write. Neither client depends on the plugin.

## Run the checks

```sh
cargo test --locked --manifest-path build/Windows/Cargo.toml
cd build/WEBGui
python -m pip install -r requirements-test.txt
SPLINED_TEST_PG_BIN=/path/to/postgresql/bin python -m unittest discover -s tests -v
```

Run PostgreSQL tests as a regular user. The suite creates and stops a private temporary cluster on loopback. Without `SPLINED_TEST_PG_BIN` the PostgreSQL test is skipped. All fixtures use generated files.
