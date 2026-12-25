# SPLINED v4 client foundation

The Windows and WebGUI artwork workspaces use the v3.0.56 client source. Each client owns its settings, media classification, artist cache, queues and completion records. Windows and WebGUI each open a local library, show candidate covers, preview a selected picture and verify an individual embed. The first test is simple. Put a song on an artist album and on a curated compilation. The compilation should offer the artist album’s finished cover, even without a compilation release ID.

## One storage layout, independent databases

| Client | Application | Private store |
| --- | --- | --- |
| Windows | `build/Windows` | One Windows database, `_db/sqlite/workspace-v4.sqlite`, for the library index, local matches, COMP and the embedding queue |
| WebGUI | `build/WEBGui` | PostgreSQL database `splined_v4` for standalone or `splined_dev4` for the existing server |

Each client initializes its own empty store and checks the installation identity on reopen. Both clients can use the same physical `v4_common` folder. Map it on Windows or choose a local root. Mount the corresponding folders in Docker under `/splined/v4_common`. Neither client reads previous SPLINED data or needs the other client. Music folders and their artwork are available for fresh indexing. Refresh discovers changes made in those folders.

[Storage paths](../build/WEBGui/webgui/storage-paths.json) retain `_config`, `_credentials`, `_db`, `_backups`, `_cache`, `_logs` and `_shared`. Both clients can reuse the same artist art, Navidrome artwork, default thumbnails, similar-artist images and unknown-artist assets in `_shared`. The `_shared/embedding_queue/staged_artwork` folder holds prepared pictures. Each database keeps its own job records.

| Resource | Windows | WebGUI |
| --- | --- | --- |
| Settings | `_config/windows` | `_config/webgui` |
| Provider credentials | `_credentials/windows` | `_credentials/webgui` |
| Temporary work | `_cache/tmp/windows` | `_cache/tmp/webgui` |
| Artist profile cache | `_cache/windows/artist-overview` | `_cache/webgui/artist-overview` |
| Logs | `_logs/sqlite` | `_logs/postgres` |

Each client saves its own media classification preferences. Portable settings exclude classifications. Keep provider credentials in the client directory and leave existing database, coordination and policy files out of the new installation.

Windows reads the same indexed albums, tracks and artist credits in the main workspace and in `splined.exe --local-matches`. Refreshing either view updates that index. When connected, Windows reads artist and song relationships directly from the Navidrome API. COMP stores verified artwork and progress in the same file. In WebGUI, open **Settings → Library changes → Tracks and local matches**.

## Try it on a test copy

Use a folder of tagged MP3 or FLAC files. Keep it outside installation storage. **Embed selected picture writes to the selected file.** Refresh and preview leave it alone. The local-matches configuration uses a `Compilations` folder and a 1200-pixel square front picture. Edit `comp_folder` and `side` in the client’s `config.toml` to change those defaults. Keep the installation identity intact.

### Windows

Use Rust stable with the MSVC build tools. From the repository root run

```powershell
cargo run --locked --manifest-path build/Windows/Cargo.toml
```

Choose your music folder and the `v4_common` storage root in Setup. For example, select `N:\downloads\0_backups\splined\v4_common` to use shared artwork. The Windows workspace keeps `workspace.toml` and `ui.toml` in `_config/windows`. The local-matches view reads its own `config.toml` there. Setting `SPLINED_STORAGE_ROOT` fixes only the root for a launch.

New portable setups default to `v4_common\_db\sqlite` beside `splined.exe` even when artwork lives on another drive. Choose **Use launch folder** or **Browse** to set the SQLite folder. One SQLite file holds the index and queue in that folder. You can browse independently for temporary files, credentials, artist images, logs and samples. With an existing configuration in Setup, save your edits before opening the workspace.

Existing installations keep their saved locations. To change the database, open **Settings → Library → Database Directory**. To change credentials, open **Settings → Connections → Provider Credential Directory**. Choose **Save & Close**, then start SPLINED again. Changing the folder opens the database there or starts a fresh index. It leaves the old files in place. WebGUI needs no mount for SQLite or its backups.

**Keeping an existing Windows v4 index.** Let indexing finish and close the older build. Keep the same Database Directory. Windows adds the new tables to `workspace-v4.sqlite` on first writable open. There is no need to delete the file or scan the library again. Finish any jobs in the earlier separate queue before switching builds. The new build leaves the separate queue and Local Matches files untouched and does not import their jobs or approvals.

**Mapped drives.** Windows selects a rollback journal (`DELETE`) and full synchronization on mapped drives and UNC shares. Local drives use WAL. One Windows installation owns the file in either location. A mapped drive still depends on reliable network file locking. If connectivity is intermittent, keep the database beside the executable and select the shared artwork folders separately.

### WebGUI

From `build/WEBGui`, run the setup command once with Python 3.12 or later. These commands use a Linux Docker host with Compose v2. Set the music path to the **test copy**. The container sees it as `/music`. Use a user with permission to replace files in that copy.

```sh
python3 -m webgui.setup --root "$PWD/v4_common" --music /music
export SPLINED_MUSIC=/absolute/path/to/test-music
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)"
# Supply SPLINED_WEB_TOKEN from the deployment environment or the Compose .env file.
docker compose up --build
```

Open [the local WebGUI](http://127.0.0.1:9757) and select **Create Admin**. Enter the value of `SPLINED_WEB_TOKEN`, choose a username and enter a separate password twice. Subsequent sign-ins use the chosen account. The server stores the password hash in its own PostgreSQL database. Keep the deployment token and `postgres.secret` private. Only the WebGUI port is published, on loopback. Installation and local matches use `_config/webgui/config.toml`. The artwork workspace saves local settings to `_config/webgui/workspace.toml`. Use `docker compose down` to stop the services. Start them again with the same environment and storage.

## Test the v4 packages

[Validate SPLINED v4](../.github/workflows/validate-v4.yml) runs automatically on pull requests into `v4` and pushes to `v4`. It verifies the proposed merge for PRs, checks the policy and storage contract, and tests WebGUI with disposable PostgreSQL data and the candidate container image. Run Windows tests locally. Use Workflow 21 for a Windows build. Automatic validation uploads no artifacts.

[Workflow 20](https://github.com/scottia/S-P-L-I-N-E-D/actions/runs/50987190968) builds v3 release candidates from `dev` or a PR targeting `dev`. [Workflow 21](https://github.com/scottia/S-P-L-I-N-E-D/actions/workflows/21-quick-portable-windows.yml) builds v4 release candidates from the independent `v4` branch or a verified PR targeting `v4`. Keep the two workflow filenames separate. Route development workflow changes through `dev`. Neither workflow merges branches or publishes releases. Workflows 01 and 02 remain separate for official releases on `main`.

GitHub requires [manual workflow registration](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow) on the default branch. The owner handles registration separately. The selected launch branch supplies only the workflow definition. Workflow 21 gets both clients and their packaging tools from the same verified v4 commit.

- Select **21. /v4 Pre-release Testing** on `main` or `dev`. The workflow reads its build source from `v4` or your selected v4 PR. Leave **TEST BUILD** checked and select Windows, WebGUI or both. Windows is selected by default.
- To test a proposed merge, select **PR EVALUATION** and enter the open v4 PR number and the source version, such as `4.0.0` for `4.0.0-dev`. Before the first client integration, use PR evaluation because the initial v4 branch has no application files.
- For a plan and Windows cache lookup only, clear **TEST BUILD** and select **BUILD ONLY, REPORT**. Development builds produce fresh packages. **FRESH TEST BUILD** also skips the Windows dependency cache.

Automatic validation runs the client tests and smoke checks. Workflow 21 only builds and packages the selected clients. Its `splined-workflow21-candidate-report` records the source commit, Git tree and artifact IDs. The packages are for evaluation only.

**Windows.** Extract `splined-quick-portable-windows`. Compare `Get-FileHash .\splined.exe` with `SHA256SUMS.txt` and start the executable. Use the Windows instructions above to select an isolated music folder.

**WebGUI.** Extract `splined-webgui-release` into an empty directory on the Docker host. From that directory, load the packaged image and unpack the Compose files. The standalone test below needs an unused `_splined_dev` folder, a free container name `splined-dev-v4` and an available host port. Use a fresh `DOWNLOADSDIR` for this test.

```sh
export DOWNLOADSDIR=/absolute/path/to/downloads MEDIADIR3=/absolute/path/to/test-music
export SPLINEDEV4_PORT=9757 TZ=UTC
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)"
# Supply SPLINED_WEB_TOKEN from the deployment environment or the Compose .env file.
sha256sum -c SHA256SUMS-WEBGUI-BUILD.txt
docker load -i release-assets/splined-webgui-container-image.tar.gz
dest="$DOWNLOADSDIR/scripts/splined/_splined_dev"
mkdir -p "$dest"
tar -xzf release-assets/splined-webgui-python.tar.gz --keep-old-files -C "$dest"
cd "$dest/build/WEBGui"
python3 -m webgui.setup --root "$DOWNLOADSDIR/0_backups/splined/v4_common" --music /music
docker compose -p splined-v4-dev -f compose.splined-dev.yaml --profile media up -d --no-build
```

Run setup only once. The [standalone Compose file](../build/WEBGui/compose.splined-dev.yaml) uses `dev-splined-v4:candidate` for the `splined-dev-v4` service, a private `splined-dev-postgres` service and the `media` or `all` profile. Only PostgreSQL mounts its data directory. Use Create Admin on first access. This service maps host port `9757` to container port `8080` on all interfaces by default. For local-only access set `SPLINEDEV4_PORT=127.0.0.1:9757`. Use HTTPS through a reverse proxy for remote access. The ZIP contains the built image. Check its tag and image ID against `webgui-build-manifest.json` with `docker image inspect dev-splined-v4:candidate`. Keep this standalone evaluation separate from any existing development installation.

**Existing PostgreSQL server.** The single-service development build uses the existing server and login from `PGHOST`, `PGPORT`, `PGUSER` and `PGPASSWORD`. Set `SPLINEDEV4_POSTGRES_DB=splined_dev4` in the host Compose environment for `PGDATABASE`. On first start the development wrapper creates only that database if the login has `CREATEDB`. Otherwise a server administrator can create it empty with the existing login as owner. No role creation or password change is needed. Keep the same login available on restarts. The WebGUI installation ID and empty-database checks still apply. Pass `SPLINED_WEB_TOKEN` through to the service. Existing evaluation installations keep their installation identity. Use Create Admin to enroll the first account. The WebGUI needs write access to its configuration and credential folders. It needs no SQLite mounts.

## Navidrome library and scheduled imports

Navidrome supplies the identities for both clients. The artist list shows one entry per distinct primary `media_file.artist_id` in the selected library. Names and artwork references come from the API. The importer keeps ordered track artists and album artists for matching, including secondary appearances. It never splits the display text. Each `album_id` remains distinct even when two releases occupy one folder or lack MusicBrainz release IDs.

### Connect a client

1. Initialize the client's own empty v4 workspace and set the music directory to the root of the selected Navidrome library. Windows creates its private `config.toml` on opening **Local matches**. On an existing test installation, finish pending jobs and use the client's confirmed v4 database reset before changing sources.
2. In that client's `_config/windows/config.toml` or `_config/webgui/config.toml`, set `navidrome = "home:1"` and `navidrome_api = true`. The label `home` identifies the server and `1` is the accessible music folder ID. Keep each client's installation ID and its own path mapping.

### WebGUI

Save the Navidrome username and password in **Settings → Connections → Navidrome**. The connected library uses OpenSubsonic for artist identities and the native song API for real library-relative paths, album IDs and ordered credits. The native API needs the username and password even if an API key works for artwork. Existing connected installations keep their PostgreSQL database. WebGUI opens its last committed library on startup and reads directly from Navidrome for new imports. It needs no backup, JSONL export or host process.

After the connection and library access check succeeds, choose **Navidrome scan schedule**. The default is **Off**. Selecting a frequency starts the first scan, then repeats every 30 minutes, hourly, every six hours or daily while WebGUI is running. Use an account with scan permission. WebGUI waits for a running scan to finish before importing the selected library. An incomplete import leaves the previous library available. **Refresh library** under **Tracks and local matches** reads the current Navidrome index without starting another scan.

In **Artist Art**, **Refresh Artist** asks Navidrome for the selected artist's current details and a portrait candidate. After Navidrome has scanned a tag change, the artist may have a new ID. If the previous ID is gone, WebGUI checks up to three of that artist's indexed songs, including compilation appearances. It accepts a single consistent replacement and checks the MusicBrainz artist ID when available. The next library import updates the full set of credits. Refreshing one artist leaves the saved artwork and file tags untouched.

**Edit Artist** shows the artist information and MusicBrainz link. Change the search name or paste an artist ID or link. **Save & Find Images** runs the search with those values. **Use library values** followed by **Save** restores the defaults. Search edits stay in this WebGUI installation and leave file tags, saved artwork and Navidrome identities intact.

### Local COMP matches in both clients

Existing v4 installations rebuild the local song lookup once from their saved Navidrome titles and credits. This preserves decisions and needs no fresh export or scan. Each client maintains its own index.

The primary Navidrome album artist owns the album. A guest credited on a song receives **Featured On** in their overview even if that song also lists them as a secondary album artist. Display separators do not determine ownership.

Each client matches the complete set of Navidrome song artists and the song title. A shared artist ID supplied by Navidrome can connect alternate credits without combining their directory entries. Matching ignores case, punctuation and duration. It keeps version words such as “live” or “remix” and leaves the imported title and ordered credits intact. Artist selection does no COMP matching or file verification.

**COMP Report** offers matching artist album covers first, then verified fronts from other compilations. **Save COMP** can recognize a single matching artist album even when recording IDs differ. If only previously verified COMP artwork is available, its saved digest must be unambiguous and still match the source file. The destination keeps its own artwork and IDs. Save checks its embedded front, dimensions and file stability independently. It records completion without embedding or changing tags.

Multiple album choices remain separate. Artist albums take priority over single-artist retrospectives. An alternate version or additional guest credits can suggest a cover for review but cannot verify a song. If those are the only choices, the report also checks MusicBrainz and retains the suggestions if the service fails. **MusicBrainz** remains available for an explicit search.

In the WebGUI COMP Report, **Matching albums** lists each exact Navidrome album with its current local cover, including covers saved since import. **Use cover** keeps the single-track editor. **Prefer for matches** lists tracks from the open artist report that also appear on that album. **Prefer only** remembers the choice for this report without writing. **Embed matches** applies the saved cover at the configured thumbnail size to the checked tracks. Verified tracks start unchecked. The worker checks each destination against the selected album, reads each write back and skips those verified tracks as the same review continues.

### Windows

Save the server URL, username and password in **Settings → Connections → Navidrome**. Windows reads the selected library directly through the same OpenSubsonic artist and native song endpoints as WebGUI. Both clients need access to the same library. Windows maps Navidrome paths to the Windows music root and keeps artist identities, ordered credits, album ownership and song matches in its own SQLite database.

The first connected launch with this build reads the live inventory. Keep an existing v4 workspace mapped to the same library. Subsequent launches use the last complete import. A manual library refresh reads the current server inventory. Under **Connections → Navidrome**, **Navidrome scan schedule** defaults to **Off**. Choosing a frequency requests a scan at the next idle check and repeats while Windows is running. Use an account with scan permission for scheduled scans. A failed or incomplete import leaves the last committed library intact.

### Standalone folders

For a fresh standalone workspace leave `navidrome = ""` and `navidrome_api = false`.

- **Connected source.** Keep Navidrome album IDs scoped to the server and library. Use its track artists for matching and keep album ownership separate. The configured curated folder also marks compilations.
- **Standalone.** Keep albums separate by folder. Read recording and artist IDs from the audio metadata. No service credentials are necessary.
- **Standalone COMP.** Look across artist albums for the same recording with a shared credited artist. Offer matching editions separately. Start from the full local `cover.jpg`, `cover.jpeg`, `cover.png` or `cover.webp`. When the file is missing, a previously verified COMP front for that recording and source album can supply the exact picture after a digest and size check. Ambiguous editions require selection. Unresolved rows remain visible.
- **Write.** Prepare a square PNG from the chosen picture. Recheck the review and file, stage the change, verify audio and non-front metadata, replace the file and read back the approved picture. Each result belongs to that installation.

## Remaining work

Each client supports one mapped library, manual refresh and per-track review. Each client can schedule its own Navidrome scans. Test a full import and a subsequent update before switching an installed workspace. Keep matching local. Use MusicBrainz to supplement missing or ambiguous evidence or on explicit request.

Reuse the Navtagger API approach for authenticated capability checks, library selection, bounded requests and targeted refresh after verified changes. Keep provider credentials in the client. The optional SPLINED plugin can expose artwork actions inside Navidrome with its own settings. Save `artist.*`, `banner.*` and `cover.*` in the music folders so players can use them. A failed refresh must never repeat a completed write. Neither client depends on the plugin.

## Run the checks

```sh
cargo test --locked --manifest-path build/Windows/Cargo.toml
cd build/WEBGui
python -m pip install -r requirements-test.txt
SPLINED_TEST_PG_BIN=/path/to/postgresql/bin python -m unittest discover -s tests -v
```

Run PostgreSQL tests as a regular user. The suite creates and stops a private temporary cluster on loopback. Without `SPLINED_TEST_PG_BIN` the PostgreSQL test is skipped. All fixtures use generated files.
