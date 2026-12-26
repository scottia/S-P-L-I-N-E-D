SPLINED 4.0.0 is an optional preview for Windows and WebGUI. The stable download and Docker `latest` continue to serve v3.

This preview uses a fresh `v4_common` workspace. Windows uses SQLite and WebGUI uses PostgreSQL. You can connect each client to Navidrome or use local folders. The COMP report can reuse local album artwork and verify pictures already embedded in tracks.

**Keep your v3 installation.** Extract the preview into a new directory. Choose a separate data location and start with a copy of a small music folder. Artwork writes to a shared music folder are visible to both installations.

### Windows portable

Download and extract the Windows x64 ZIP. Run `splined.exe` from the new folder. Use Setup to choose new v4 directories. This portable preview does not replace your Store installation.

### WebGUI

Download and extract the WebGUI archive. From its `build/WEBGui` directory, set `SPLINED_MUSIC` to the absolute path of the test music folder and `SPLINED_WEB_TOKEN` to a new private setup token. On Linux, run the following commands for the first installation.

```sh
export SPLINED_UID="$(id -u)" SPLINED_GID="$(id -g)"
mkdir v4_common
docker run --rm --user "$SPLINED_UID:$SPLINED_GID" -v "$PWD/v4_common:/v4_common" \
  ghcr.io/scottia/splined:v4.0.0 python -m webgui.setup --root /v4_common --music /music
docker compose up -d
```

Open [the local WebGUI](http://127.0.0.1:9757/) and use the setup token to create an administrator. If port 9757 is busy, set `SPLINEDEV4_PORT` to a free port before starting Compose. Subsequent starts use only `docker compose up -d`.

The included Compose file pins `ghcr.io/scottia/splined:v4.0.0`. For future previews, choose `ghcr.io/scottia/splined:v4-preview` and explicitly pull the image before restarting. See `BUILD.txt` for the source revision and image digest. Verify the downloaded files against `SHA256SUMS.txt`.
