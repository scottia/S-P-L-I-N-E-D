"""Compare the selection workflow with one disposable catalog/provider fixture."""

from collections import Counter
from contextlib import closing, ExitStack
from io import BytesIO
import json
from pathlib import Path
from statistics import median
import os
import shutil
import sys
import time
import tracemalloc
from types import SimpleNamespace
from unittest.mock import patch

from mutagen.flac import FLAC
from PIL import Image
import requests

from webgui.catalog import PreviewApp
from webgui.database import Connection
from webgui.storage import Storage
from webgui.tests.test_webgui_postgres import PostgreSQLBrowserTests


def measure(scenario):
    fixture = PostgreSQLBrowserTests()
    fixture.setUp()
    try:
        storage = Storage(fixture.root / "v2_common")
        music = fixture.root / "music"
        alternate = music / "Álfa" / "Second Album" / "01.flac"
        alternate.parent.mkdir(parents=True)
        shutil.copyfile(fixture.files[0], alternate)
        tag = FLAC(alternate)
        for key, value in {
            "artist": "Álfa", "albumartist": "Álfa", "album": "Second Album",
            "musicbrainz_albumartistid": "12121212-1212-4212-8212-121212121212",
            "musicbrainz_artistid": "12121212-1212-4212-8212-121212121212",
            "musicbrainz_albumid": "34343434-3434-4434-8434-343434343434",
            "musicbrainz_trackid": "56565656-5656-4565-8565-565656565656",
        }.items():
            tag[key] = value
        tag.save()
        fixture.services.refresh_index()
        with closing(fixture.db.connect()) as db:
            ids = {row["artist_name"]: str(row["artist_key"])
                   for row in db.execute("SELECT artist_name,artist_key FROM artists")}
        first, second = ids["Test Artist"], ids["Álfa"]
        metrics = Counter()
        inactive = False
        credential = storage.path("credentials_webgui") / "navidrome.json"
        credential.parent.mkdir(parents=True)
        credential.write_text(json.dumps({
            "server_url": "https://navidrome.invalid", "username": "fixture", "password": "fixture",
        }), encoding="utf-8")
        data = BytesIO()
        Image.new("RGBA", (128, 128), "green").save(data, format="PNG")

        def app():
            catalog = PreviewApp(music, fixture.db, storage.path("artist_art"),
                                 credential.parent, storage=storage, cache=storage.path("cache"))
            # Initial catalog publication is common to both clients.
            catalog.artists("")
            original_artist = catalog.artist
            original_assemble = catalog._load_artist_metadata

            def author(*args, **kwargs):
                metrics["catalog_projection"] += 1
                return original_artist(*args, **kwargs)

            def assemble(*args, **kwargs):
                metrics["metadata_reconstruction"] += 1
                return original_assemble(*args, **kwargs)

            catalog.artist = author
            catalog._load_artist_metadata = assemble
            return catalog

        def get(url, params=None, **_):
            metrics["provider_requests"] += 1
            time.sleep(0.008)
            if inactive:
                raise requests.ConnectionError("fixture offline")
            endpoint = url.split("/")[-1].removesuffix(".view")
            payloads = {
                "search3": {"searchResult3": {"artist": [
                    {"name": params.get("query"), "id": params.get("query"), "coverArt": "portrait"}
                ]}} if params else {},
                "getArtistInfo2": {"artistInfo2": {"biography": "Fixture artist biography",
                    "largeImageUrl": "https://navidrome.invalid/banner"}},
                "getArtist": {"artist": {"genre": "Jazz"}},
                "getTopSongs": {"topSongs": {"song": [{"title": "Liner Notes"}]}},
            }
            if endpoint in payloads:
                return SimpleNamespace(status_code=200, json=lambda: {
                    "subsonic-response": {"status": "ok", **payloads[endpoint]},
                })
            return SimpleNamespace(content=data.getvalue(), raise_for_status=lambda: None)

        def select(catalog, artist_id):
            if hasattr(catalog, "_overview_artwork"):
                artist = catalog.artist(artist_id, require_eligible=True, materialize=True)
                catalog.artist_comp_albums(artist_id, overview=True)
            else:
                artist = catalog.artist(artist_id, require_eligible=True)
                catalog.artist_comp_albums(artist_id)
            seed = (catalog.artist_overview_seed(artist) if hasattr(catalog, "artist_overview_seed")
                    else catalog.artist_metadata_seed(artist_id, artist["name"]))
            return (catalog.artist_metadata(artist_id)
                    if not seed or "overview_retry_seconds" not in seed or seed.get("pending") else seed)

        catalog = app()
        with patch("webgui.catalog.requests.get", side_effect=get), patch(
            "webgui.catalog.discover_artist_profile", return_value=None,
        ):
            if scenario != "first":
                select(catalog, first)
            if scenario == "switch":
                select(catalog, second)
            if scenario in {"restart", "cross-client", "offline"}:
                if scenario == "cross-client":
                    with closing(fixture.db.connect()) as db, db:
                        db.execute("DELETE FROM artist_profiles")
                catalog = app()
            inactive = scenario == "offline"
            metrics.clear()
            originals = {name: getattr(Path, name) for name in ("stat", "lstat", "open", "iterdir")}

            def count(name):
                def wrapped(path, *args, **kwargs):
                    if path.is_relative_to(fixture.root):
                        metrics[name] += 1
                    return originals[name](path, *args, **kwargs)
                return wrapped

            original_exec = Connection.execute
            original_cover = PreviewApp.album_cover_path
            original_owner = PreviewApp._artist_owner_inputs
            from webgui import catalog as catalog_module
            original_image_metadata = catalog_module.image_metadata

            def installed(name, original):
                def observed(*args, **kwargs):
                    metrics[name] += 1
                    return original(*args, **kwargs)
                return observed

            with ExitStack() as counters:
                for module, field, name, original in (
                    (Connection, "execute", "database_queries", original_exec),
                    (PreviewApp, "album_cover_path", "album_cover_resolutions", original_cover),
                    (PreviewApp, "_artist_owner_inputs", "full_owner_scans", original_owner),
                    (catalog_module, "image_metadata", "image_header_decodes", original_image_metadata),
                ):
                    if name == "full_owner_scans":
                        def owner_inputs(*args, **kwargs):
                            if len(args) == 2 and kwargs.get("album_keys") is None:
                                metrics["full_owner_scans"] += 1
                            return original_owner(*args, **kwargs)
                        counters.enter_context(patch.object(module, field, owner_inputs))
                    else:
                        counters.enter_context(patch.object(module, field, installed(name, original)))
                with patch.object(Path, "stat", count("stat")), patch.object(
                Path, "open", count("open"),
                ), patch.object(Path, "iterdir", count("iterdir")), patch.object(Path, "lstat", count("lstat")):
                    target = second if scenario == "switch" else first
                    start = time.perf_counter()
                    select(catalog, target)
                    milliseconds = (time.perf_counter() - start) * 1000
            tracemalloc.start()
            try:
                select(catalog, target)
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            return {"ms": milliseconds, "warm_python_peak_kib": peak / 1024, **metrics}
    finally:
        fixture.tearDown()


if __name__ == "__main__":
    if not os.environ.get("SPLINED_TEST_DATABASE_URL"):
        raise SystemExit("Set SPLINED_TEST_DATABASE_URL to a disposable PostgreSQL test instance.")
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    for name in ("first", "repeat", "switch", "restart", "cross-client", "offline"):
        samples = [measure(name) for _ in range(rounds)]
        result = {key: round(median([sample.get(key, 0) for sample in samples]), 3)
                  for key in ("ms", "provider_requests", "metadata_reconstruction",
                              "catalog_projection", "stat", "lstat", "open", "iterdir",
                              "database_queries", "full_owner_scans", "album_cover_resolutions",
                              "image_header_decodes", "warm_python_peak_kib")}
        print(name, json.dumps(result))
