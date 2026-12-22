"""Opt-in rendered WebGUI regression. Intercept every request, including artwork."""
import json
import os
from pathlib import Path
import unittest
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parents[4]
STATIC = Path("build/WEBGui/webgui/static")
DESKTOP = [(1920, 1080), (2560, 1440), (3440, 1440)]


def schema(name):
    return json.loads((ROOT / "schema" / (name + ".json")).read_text(encoding="utf8"))


def fixtures():
    from webgui.media_classification_settings import status_key
    contract = schema("settings-ui")
    classification = contract["media_classification"] = schema("media-classification-settings")
    titles = ["Nocturne", "Weather Station", "Evening Lines", "Out of Orbit",
              "Transit", "Northern Light", "The Long Return", "Beacon"]
    covers = [f"/fixture/{i}.svg" for i in range(len(titles))]
    albums = [dict(id=f"a{i}", name=name, artist_id="one", artist_name="Signal House",
                   album_mbid=f"album-{i}", library_group="artist", tracks=10, year=2016+i,
                   cover=cover, static_cover=cover, cover_found=True, static_cover_found=True,
                   embedded=10 if i % 2 else 0, embedded_validation="verified")
              for i, (cover, name) in enumerate(zip(covers, titles))]
    candidates = [dict(id=f"c{i}", kind="artist", source="Local", image=cover,
                       width=1200, height=1200, name=name)
                  for i, (cover, name) in enumerate(zip(covers, titles))]
    portrait = "/assets/Unknown%20Artist%20Portrait.png"
    banner = "/assets/Unknown%20Artist%20Banner.png"
    candidates.insert(1, dict(id="banner", kind="banner", source="Local", image=banner,
                              width=1920, height=600, name="Studio banner"))
    artist = dict(id="one", name="Signal House", portrait=portrait, banner=banner,
                  albums=albums, local_candidates=candidates, genres=["Ambient", "Electronic"])
    rows = [dict(artist, albums=len(albums))]
    for i in range(28):
        rows.append(dict(id=f"other{i}", name="Studio Ensemble " + str(i + 1), albums=i+1,
                         portrait=covers[i % len(covers)]))
    metadata = dict(biography="Signal House brings together field recordings, piano and analog "
                    "synthesizers. The duo recorded its first album in an old radio studio.",
                    top_songs=["Silent Shore", "Midnight Transmission", "Interval"])
    config = dict(media_classification=classification["defaults"], library={}, webgui_ui={},
                  sources=dict(cover_sources=["local", "musicbrainz", "itunes", "deezer"]))
    tracks = [dict(key=str(i), file=f"{i+1:02} — Signal House — {name}.flac",
                   status=status, completed=status == "green", repairable=status == "purple",
                   artwork_present=status != "blue")
              for i, (name, status) in enumerate(zip(titles, ["green", "purple", "blue", "green"]))]
    groups = [dict(id="mix", name="Night Signals · Volume One", year=2024, tracks=tracks,
                   comp_thumbnail=covers[2])]
    jobs = [dict(id=i+1, kind="embed-album", state="staged", payload=dict(
        artist="Signal House", name=name, album_id=f"a{i}", tracks=10, embedded_side=1200, cover=covers[i]))
        for i, name in enumerate(titles[:3])]
    return {
        "/api/status": dict(authenticated=True, mode="read", media_classification=classification["defaults"],
                            album_status_key=status_key(), comp_report_policy=schema("comp-report-policy"),
                            media_state_policy=schema("media-state-classification")),
        "/api/settings": dict(config=config), "/api/settings/contract": contract,
        "/api/artists": dict(artists=rows, artist_total=len(rows)), "/api/artists/thumbnails": [],
        "/api/artist/overview": dict(artist=artist, comp_albums=groups, metadata=metadata),
        "/api/artist/metadata": dict(metadata, overview_retry_seconds=0), "/api/artist/comp-report": groups,
        "/api/albums": [dict(albums[0], library_group="various-artists")],
        "/api/album": dict(albums[0], candidates=[dict(candidates[0], kind="cover")]),
        "/api/fallback/tracks": tracks,
        "/api/jobs": jobs, "/api/jobs/control-state": {},
    }


def cover_fixture(index):
    # Small, self-contained test image with a distinct visual identity per Album.
    colors = ["#367ba3", "#774d96", "#d16653", "#197175", "#5664ac", "#af733b", "#612454", "#147980"]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="1200" viewBox="0 0 120 120">
    <rect width="120" height="120" fill="{colors[index]}"/>
    <circle cx="{28+index*9}" cy="{36+index*4}" r="25" fill="#ffdf9f"/>
    <path d="M0 82L{22+index*9} 45L120 96V120H0" fill="#162948"/>
    <path d="M0 99L95 {45+index*5}L120 84V120H0" fill="#12182d"/>
    <text x="8" y="110" font-family="sans-serif" font-size="8" letter-spacing="2" fill="white">SH / 0{index+1}</text>
    </svg>"""


class WorkflowFixture:
    """Disposable HTTP responses. No browser globals, app functions or real writes."""

    def __init__(self):
        self.data = data = fixtures()
        self.commands = []
        self.jobs = data["/api/jobs"] = []
        data["/api/status"]["mode"] = "write"
        self.artist = artist = data["/api/artist/overview"]["artist"]
        self.albums = {item["id"]: item for item in artist["albums"]}
        self.covers = [dict(item, kind="cover") for item in artist["local_candidates"] if item["kind"] != "banner"]
        for i, album in enumerate(artist["albums"]):
            album.update(album_mbid=f"efcdfdf1-662e-4832-b23a-45a7493544c{i}", candidates=self.covers[:4],
                         embedded_meta=dict(current_width=800, current_height=800, current_bytes=126000,
                                            resolution="800 × 800" if album["embedded"] else "No embedded art"))
        artist["local_candidates"][1]["image"] = "/fixture/studio.svg"
        self.tracks = data["/api/fallback/tracks"]
        for track in self.tracks:
            track.update(image="/fixture/6.svg", width=800, height=800, bytes=128000)
        self.releases = [dict(id=f"release-{i}", title=title, score=100-i*4, release_artist="Signal House",
                              release_class="Album", country="UK", date=str(2016+i),
                              artwork_preview_url=f"/api/image/{i}", artwork_preview_width=1200,
                              artwork_preview_height=1200)
                         for i, title in enumerate(("Evening Lines", "Evening Lines · Live", "Northern Light"))]

    def prompt(self, job, music=False):
        context = dict(kind="musicbrainz-results" if music else "candidates", album_id="mix",
                       track_key="2", track_artist="Signal House", track_title="Evening Lines",
                       current_album=dict(artist="Various Artists", title="Night Signals"),
                       can_back=True, options=self.releases if music else self.covers[:4])
        job["progress"] = dict(prompt=dict(nonce="release" if music else "cover", context=context), current={})

    def respond(self, request, path, query):
        key = query.get("id", [""])[0]
        if path == "/api/artist/overview" and key and key != "one":
            row = next(row for row in self.data["/api/artists"]["artists"] if row["id"] == key)
            return dict(artist=dict(row, albums=[], local_candidates=[]), comp_albums=[],
                        metadata=dict(overview_retry_seconds=0))
        if path == "/api/artist":
            return self.artist
        if path == "/api/album" and key in self.albums:
            return self.albums[key]
        if path == "/api/fallback/track":
            return self.tracks[int(query["key"][0])]
        if path == "/api/search/artist":
            return dict(candidates=[dict(self.covers[i], name=f"Studio {i}", kind="artist",
                                         source="Fanart", id=f"remote{i}") for i in (5, 6)],
                        warnings=[], page_sizes=dict(artist=1, banner=1))
        if path == "/api/musicbrainz":
            return self.releases
        if path not in ("/api/jobs", "/api/jobs/action", "/api/artwork/artist",
                        "/api/artwork/cover", "/api/bypass") or request.method != "POST":
            return None
        body = request.post_data_json
        self.commands.append((path, body))
        if path == "/api/bypass":
            self.albums[body["album_id"]]["status"] = "bypassed" if body["enabled"] else "unprocessed"
            return dict(bypassed=body["enabled"])
        if path == "/api/artwork/artist":
            for component in body["components"]:
                self.artist["portrait" if component["kind"] == "artist" else "banner"] = component["image"]
            return dict(written=[item["kind"] for item in body["components"]])
        if path == "/api/artwork/cover":
            self.albums[body["album_id"]]["cover"] = body["image"]
            return dict(written=["cover.jpg"])
        if path == "/api/jobs":
            job = dict(id=len(self.jobs)+1, kind=body["kind"], payload=body["payload"], progress={})
            self.jobs.append(job)
            if job["kind"] == "comp":
                job.update(state="waiting")
                self.prompt(job)
            elif job["kind"] == "embed-album":
                album = self.albums[job["payload"]["album_id"]]
                album["cover"] = job["payload"]["image"]
                job.update(state="staged")
                job["payload"].update(name=album["name"], artist=album["artist_name"], tracks=10,
                                      cover=album["cover"], embedded_side=1200)
            return job
        job = self.jobs[-1]
        if body["action"] == "start":
            job.update(state="running", progress=dict(message="Embedding Beacon", completed=2, total=10))
        elif body["action"] == "decision":
            if body["value"] in ("m", "__manual_mb_results__", "__manual_candidates__"):
                self.prompt(job, body["value"] != "__manual_candidates__")
            else:
                selected = self.tracks[2]
                selected.update(image=json.loads(body["value"])["artwork"]["image"], status="green",
                                artwork_present=True, completed=True)
                job.update(state="done", progress={}, result=dict(unresolved=0))
        return job


class AlbumBatchFixture(WorkflowFixture):
    """Hold the worker between decisions until the test releases it."""
    def __init__(self):
        super().__init__()
        self.scan = None

    def respond(self, request, path, query):
        if request.method == "POST" and path == "/api/jobs/action" and self.scan:
            body = request.post_data_json
            self.commands.append((path, body))
            self.scan.update(state="running", progress=dict(completed=1, total=2,
                             message="Searching artwork sources · Transit"))
            return self.scan
        result = super().respond(request, path, query)
        if path == "/api/jobs" and request.method == "POST" and result["kind"] == "scan":
            self.scan = result
            album = self.albums[result["payload"]["album_ids"][0]]
            context = dict(kind="normal-picker", album_id=album["id"], album=album["name"],
                           artist=self.artist["name"], options=self.covers[:4])
            result.update(state="waiting", progress=dict(prompt=dict(nonce="first", context=context)))
        return result


class OutputFixture(WorkflowFixture):
    """Use the real preview, allocator and file writer with an isolated catalog boundary."""

    def __init__(self, directory):
        super().__init__()
        from threading import Lock
        from unittest.mock import Mock
        from PIL import Image
        from splined_artist_art import ArtistArtTarget
        from webgui import imaging
        from webgui.services import Services

        self.directory = directory
        self.images = {}
        self.service = object.__new__(Services)
        catalog = self.service.catalog = Mock()
        self.service.runtime = Mock(processing=Lock(), cfg={"output": {"file_formats": ["png"]}, "range": {}},
                                    temporary_files=None, temporary_cache=directory / "temp")
        self.service.audit = Mock()
        catalog.lock = Lock()
        catalog.artist.return_value = self.artist
        catalog._artist_owner_inputs.return_value = []
        catalog._artist_identity_rows.return_value = ({"artist_key": "one"}, [])
        catalog._artist_art_targets_for_identity.return_value = [ArtistArtTarget(directory, "artist")]
        catalog.image_source.side_effect = self.images.__getitem__
        catalog.image.side_effect = self.publish
        catalog.image_bytes.side_effect = self.images.__getitem__
        for kind, size in (("artist", (160, 160)), ("banner", (350, 150))):
            # A textured, opaque source makes both sharpening and saturation observable.
            pixels = bytes((x * 19 + y * 7 + channel * 41 + x*y % 23) % 219 + 12
                           for y in range(size[1]) for x in range(size[0]) for channel in range(3))
            body = imaging.encode(Image.frombytes("RGB", size, pixels))
            path = directory / (kind + ".png")
            path.write_bytes(body)
            key = "portrait" if kind == "artist" else kind
            self.artist[key] = url = "/api/image/p." + kind
            self.images[url] = path
            self.artist[key + "_meta"] = dict(width=size[0], height=size[1])
        self.original = {k: p.read_bytes() for k, p in self.images.items()}
        self.fail_next = False

    def publish(self, body):
        key = "/api/image/disposable-" + str(len(self.images))
        self.images[key] = body
        return key

    def handle(self, route, path):
        from base64 import b64decode
        from webgui import imaging

        if path in self.images:
            source = self.images[path]
            route.fulfill(body=source.read_bytes() if isinstance(source, Path) else source, content_type="image/png")
        elif path == "/api/artwork/upload":
            data = b64decode(route.request.post_data_json["data"])
            image = imaging.adjusted(data)
            route.fulfill(json=dict(image=self.publish(imaging.encode(image)),
                                    name=route.request.post_data_json["name"], source="Local",
                                    width=image.width, height=image.height, kind="cover"))
        elif path in ("/api/preview/render", "/api/preview/upscale"):
            payload = route.request.post_data_json
            if payload["image"] not in self.images:
                # SVGs in the separate navigation fixture are placeholders only.
                return False
            if path.endswith("/upscale"):
                payload["upscale"] = True
            route.fulfill(json=self.service.preview(payload))
        elif path == "/api/artwork/artist":
            payload = route.request.post_data_json
            self.commands.append((path, payload))
            if self.fail_next:
                self.fail_next = False
                route.fulfill(status=409, json=dict(error="Fixture write rejected"))
            else:
                route.fulfill(json=self.service.write_artist(payload))
        else:
            return False
        return True


class TrackEditorFixture(OutputFixture):
    """Real configured thumbnail preparation with a disposable Track and no audio."""
    def __init__(self, directory):
        super().__init__(directory)
        self.service.runtime.cache = directory
        self.service.runtime.cfg["output"].update(embedded_thumbnail_size=800, upscale_below_ideal=True)
        self.service._comp_target = lambda payload: (
            {"artist_id": "one", "album_id": "mix"}, {"album_key": "mix"}, {"track_key": "2"}, None)
        self.prepared = []

    def prompt(self, job, music=False):
        super().prompt(job, music)
        if music:
            job["progress"]["prompt"]["context"].update(local_first=True, options=[])
            job["progress"]["current"]["musicbrainz_existing"] = dict(items=[
                dict(kind="artist-album-cover", album_ref="a2", artist="Signal House",
                     title="Evening Lines", image=self.artist["portrait"])])

    def respond(self, request, path, query):
        if path == "/api/artist/comp-thumbnail-preview":
            payload = request.post_data_json
            result = self.service.prepare_comp_thumbnail(payload)
            self.prepared.append((payload, result))
            return result
        return super().respond(request, path, query)


class StagingFixture(WorkflowFixture):
    def __init__(self):
        super().__init__()
        self.data["/api/status"]["navidrome_ratings"] = True
        self.artist.update(portrait="/fixture/4.svg", portrait_source="Navidrome",
                           portrait_meta=dict(width=1200, height=1200))
        self.albums["a7"].update(featured=True)
        self.albums["a6"].update(library_group="soundtracks")
        self.albums["a5"].update(library_group="various-artists")
        self.ratings = {"a4": 2}
        self.changes = []
        self.lookups = []

    def respond(self, request, path, query):
        if path == "/api/album/rating":
            if request.method == "POST":
                payload = request.post_data_json
                self.changes.append(payload)
                key = payload["id"]
                self.ratings[key] = payload["rating"]
            else:
                key = query["id"][0]
                self.lookups.append(key)
            return dict(rating=self.ratings.get(key, 0), target="remote-" + key)
        return super().respond(request, path, query)


class ReleaseReviewFixture(TrackEditorFixture):
    def __init__(self, directory):
        super().__init__(directory)
        from PIL import Image
        from webgui import imaging
        for i, size in enumerate((1400, 400, 900)):
            art = Image.new("RGB", (size, size), ("#386e95", "#b24768", "#576b3a")[i])
            art = art.rotate(25)
            self.images[f"/api/image/{i}"] = imaging.encode(art)
            self.releases[i].update(artwork_preview_width=size, artwork_preview_height=size)
        self.tracks[1].update(status="blue", repairable=False, completed=False)
        self.service._comp_target = lambda payload: (
            {"artist_id": "one", "album_id": "mix"}, {"album_key": "mix"}, {"track_key": payload["track_key"]}, None)

    def prompt(self, job, music=False):
        WorkflowFixture.prompt(self, job, music)
        key = job["payload"]["track_keys"][0]
        context = job["progress"]["prompt"]["context"]
        context.update(track_key=key, track_title=self.tracks[int(key)]["file"])
        if music and key != "2":
            context["options"] = list(reversed(context["options"]))


class PreferredAlbumFixture(ReleaseReviewFixture):
    """Two compilations offer the same source Album, with different option order."""
    def __init__(self, directory):
        super().__init__(directory)
        self.service._comp_target = lambda payload: (
            {"artist_id": "one", "album_id": payload["album_id"]},
            {"album_key": payload["album_id"]}, {"track_key": payload["track_key"]}, None)
        self.tracks[1].update(file="02 — Signal House — Evening Lines (second compilation).flac")
        groups = [dict(id=album, name=name, year=year, tracks=[self.tracks[index]],
                       comp_thumbnail="/fixture/2.svg")
                  for album, name, year, index in (("mix", "First Collection", 2019, 2),
                                                    ("mix2", "Second Collection", 2018, 1))]
        self.data["/api/artist/overview"]["comp_albums"] = groups
        self.data["/api/artist/comp-report"] = groups

    def prompt(self, job, music=False):
        super().prompt(job, music)
        album = job["payload"]["album_id"]
        prompt = job["progress"]["prompt"]
        context = prompt["context"]
        context["album_id"] = album
        if not music:
            return
        checked = self.commands[-1][1].get("value") == "m" and self.commands[-1][1].get("nonce") == album+"-local"
        prompt["nonce"] = album + ("-verified" if checked else "-local")
        status = "valid" if checked else "pending"
        context.update(local_first=not checked, identity=dict(status=status, artist_status=status,
                       recording_status=status), options=self.releases if checked else [])
        sources = [dict(kind="artist-album-cover-title", album_ref="source-"+str(i), artist="Signal House",
                        title=title, image=f"/api/image/{i}") for i, title in enumerate(["Original Album", "Deluxe"])]
        if (album == "mix2") == checked:
            sources.reverse()
        job["progress"]["current"]["musicbrainz_existing"] = dict(items=sources)

    def respond(self, request, path, query):
        if path == "/api/fallback/track-status":
            return self.tracks[int(query["key"][0])]
        return super().respond(request, path, query)


def open_fixture(browser, size, root=ROOT, touch=False, init=None, workflow=None, startup_timeout=4500):
    page = browser.new_page(viewport=dict(zip(("width", "height"), size)), has_touch=touch)
    data = workflow.data if workflow else fixtures()
    requests, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        path = unquote(urlsplit(route.request.url).path)
        if path.startswith("/api/"):
            requests.append(path)
            query = parse_qs(urlsplit(route.request.url).query)
            if isinstance(workflow, OutputFixture) and workflow.handle(route, path):
                return
            if workflow:
                if path.startswith("/api/image/"):
                    return route.fulfill(body=cover_fixture(int(path.rsplit("/", 1)[1])), content_type="image/svg+xml")
                response = workflow.respond(route.request, path, query)
                if response is not None:
                    return route.fulfill(json=response)
            if path == "/api/preview/render":
                # A presentation fixture echoes the selected image. It does not process media.
                image = route.request.post_data_json["image"]
                banner = image.endswith("studio.svg")
                return route.fulfill(json=dict(image=image, width=1920 if banner else 1200,
                                               height=600 if banner else 1200, bytes=215000))
            if ((path == "/api/albums" and query.get("view") == ["fallback"]) or
                    (path == "/api/album" and query.get("id") == ["mix"])):
                group = data["/api/artist/comp-report"][0]
                fallback = dict(group, fallback=True, library_group="fallback", tracks=len(group["tracks"]))
                return route.fulfill(json=[fallback] if path == "/api/albums" else fallback)
            if path == "/api/fallback/track-status":
                index = int(query["key"][0])
                return route.fulfill(json=data["/api/artist/comp-report"][0]["tracks"][index])
            return route.fulfill(json=data.get(path, {}))
        if path == "/fixture/studio.svg":
            return route.fulfill(body=cover_fixture(4).replace('width="1200" height="1200"',
                                 'width="1920" height="600" preserveAspectRatio="xMidYMid slice"'),
                                 content_type="image/svg+xml")
        if path.startswith("/fixture/"):
            return route.fulfill(body=cover_fixture(int(Path(path).stem)), content_type="image/svg+xml")
        asset = (root / STATIC / (path.lstrip("/") or "index.html")).resolve()
        if asset.is_relative_to(root / STATIC) and asset.is_file():
            return route.fulfill(path=asset)
        return route.abort()

    page.route("**/*", serve)
    if init:
        page.add_init_script(init)
    page.goto("https://fixture.invalid/")
    page.set_default_timeout(4500)
    if workflow:
        page.locator("#artistList [data-artist-id=one]").wait_for(state="attached", timeout=startup_timeout)
        return page, requests, errors
    page.locator("#artistList [data-artist-id=one]").wait_for(state="attached", timeout=startup_timeout)
    page.wait_for_function("state.jobs.length === 3")
    page.evaluate("document.fonts.ready")
    return page, requests, errors


@unittest.skipUnless(os.getenv("SPLINED_DISPLAY_TESTS"), "requires a local Playwright browser")
class DisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        cls.driver = sync_playwright().start()
        cls.addClassCleanup(cls.driver.stop)
        cls.browser = (cls.driver.webkit.launch() if os.getenv("SPLINED_DISPLAY_TESTS") == "webkit"
                       else cls.driver.chromium.launch(channel=os.getenv("SPLINED_DISPLAY_TESTS")))
        cls.addClassCleanup(cls.browser.close)

    def test_launchspace_locks_and_banner(self):
        from playwright.sync_api import expect

        fixture = WorkflowFixture()
        for artist in (fixture.artist, fixture.data["/api/artists"]["artists"][0]):
            artist.update(missing_artist_art=False, all_albums_complete_or_overridden=True)
        page, requests, errors = open_fixture(self.browser, (1920, 1080), workflow=fixture)
        self.addCleanup(page.close)
        expect(page.locator("#launchWelcome")).to_be_visible()
        self.assertNotIn("/api/artist/overview", requests)
        page.click("#mediaFilterToggle")
        page.locator("#mediaStatusChips .media-status", has_text="Any Artist").first.click()
        page.click("#mediaFilterLock")
        page.fill("#candidateSearch", "Nocturne")
        page.click("#candidateFilterLock")
        page.click("#filterDone")
        page.fill("#artistSearch", "Signal")
        page.fill("#artistSearch", "")
        page.click("#settingsButton")
        page.click(".display-selected")
        page.check("#theme-cards")
        page.check("#theme-halo")
        expect(page.locator("#theme-system")).not_to_be_checked()
        page.reload()
        expect(page.locator("#overviewScene.halo-banner")).to_be_visible()
        expect(page.locator("#bannerDisplay")).to_be_visible()
        self.assertEqual(requests.count("/api/artist/overview"), 1)
        page.click("#mediaFilterToggle")
        expect(page.locator("#mediaFilterLock")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#mediaStatusChips .media-status", has_text="Any Artist").first).to_have_attribute("aria-pressed", "false")
        expect(page.locator("#candidateFilterLock")).to_have_attribute("aria-pressed", "true")
        expect(page.locator("#candidateSearch")).to_have_value("Nocturne")
        page.click("#filterDone")
        page.click("#settingsButton")
        page.click(".display-selected")
        page.check("#theme-biography")
        page.reload()
        expect(page.locator("#launchBio")).to_be_visible()
        expect(page.locator("#launchBio p")).to_contain_text("field recordings")
        page.click("#launchBio button")
        expect(page.locator("#overviewScene")).to_be_visible()
        self.assertFalse(fixture.commands)
        self.assertFalse(errors)

    def test_similar_portraits_survive_overview_refresh_and_rotation(self):
        from playwright.sync_api import expect
        fixture = WorkflowFixture()
        similar = [dict(name=f"Guest {i}", image=f"/fixture/{i % 5}.svg",
                        local_id="" if i in (3, 5) else f"other{i}") for i in range(8)]
        fixture.data["/api/artist/overview"]["metadata"]["similar"] = similar
        fixture.data["/api/artist/metadata"]["similar"] = similar
        page, _, errors = open_fixture(self.browser, (1194, 834), touch=True, workflow=fixture, init="""
            localStorage.setItem("splined.browser-preview.theme","custom");
            localStorage.setItem("splined.browser-preview.launch.v1",JSON.stringify({halo:true}));
        """)
        self.addCleanup(page.close)
        page.locator("#artistList [data-artist-id=one]").first.tap()
        row = page.locator("#similarArtists")
        expect(row.locator("img")).to_have_count(8)
        expect(row.locator("button:disabled img")).to_have_count(2)
        expect(row.locator(".similar-status")).to_have_count(6)
        row.evaluate("el => window.savedPortraits = [...el.querySelectorAll('img')]")
        for width, height in [(834, 1194), (393, 852), (1194, 834), (1920, 1080)]:
            page.set_viewport_size(dict(width=width, height=height))
            page.evaluate("renderHero()")
            expect(row).to_be_visible()
            self.assertTrue(row.evaluate("""el => [...el.children].every((card, i) => {
                const image = card.querySelector("img"), box = card.getBoundingClientRect();
                const rect = image.getBoundingClientRect();
                return image === savedPortraits[i] && image.naturalWidth > 0 &&
                    Math.abs(rect.x - box.x - 1) < 1 && Math.abs(rect.y - box.y - 1) < 1 &&
                    rect.width === 44 && rect.height === 44 && getComputedStyle(card).filter === "none" &&
                    getComputedStyle(image).filter === "none" &&
                    getComputedStyle(image).mixBlendMode === (card.disabled ? "luminosity" : "normal");
            })"""))
        page.evaluate("""() => {
            state.artists.find(artist => artist.id === "other0").portrait = "/fixture/4.svg";
            state.artistMetadata.similar[3].image = "/unavailable.png";
            state.artistMetadata.similar[3].image_fallback = "/fixture/1.svg";
            state.artistMetadata.similar[5].image = "/unavailable.png";
            renderHero();
        }""")
        cards = row.locator(".similar-card")
        expect(cards.nth(0).locator("img")).to_have_attribute("src", "/fixture/4.svg")
        expect(cards.nth(3).locator("img")).to_have_attribute("src", "/fixture/1.svg")
        page.wait_for_function("!!document.querySelector('#similarArtists').children[5].failedMetadata")
        expect(cards.nth(5).locator(".similar-avatar")).to_have_text("G")
        page.route("**/unavailable.png", lambda route: route.fulfill(
            content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="44" height="44"/>'))
        page.evaluate("state.artistMetadata = {...state.artistMetadata}; renderHero()")
        expect(cards.nth(5).locator("img")).to_have_count(1)
        self.assertTrue(cards.nth(4).evaluate("el => el.querySelector('img') === savedPortraits[4]"))
        cards.first.click()
        expect(page.locator("#artistName")).to_have_text("Studio Ensemble 1")
        expect(row.locator(".similar-card")).to_have_count(0)
        self.assertFalse(errors)

    def test_artist_search_controls_and_indexed_overview_colors(self):
        from playwright.sync_api import expect
        for missing in (False, True):
            with self.subTest(missing=missing):
                fixture = WorkflowFixture()
                fixture.artist.update(missing_artist_art=missing)
                # The File-List carries the aggregate cover evidence. Indexed
                # COMP tracks have no decoded thumbnail until their first probe.
                fixture.data["/api/artists"]["artists"][0].update(has_album_cover=True)
                fixture.albums["a0"].update(cover=None, static_cover=None, cover_found=False, static_cover_found=False)
                for track in fixture.tracks:
                    track.update(status="blue", completed=False)
                    track.pop("artwork_present")
                    track.pop("image")
                page, _, errors = open_fixture(self.browser, (3420, 1275), touch=False, workflow=fixture)
                try:
                    page.locator("#artistList [data-artist-id=one]").click()
                    expect(page.locator("#compReportButton")).to_have_css("color", "rgb(251, 70, 236)")
                    if not missing:
                        expect(page.locator("#artistList [data-artist-id=one] strong")).to_have_css("color", "rgb(244, 204, 77)")
                        expect(page.locator("#artistArtEntry")).to_have_css("color", "rgb(244, 204, 77)")
                    pending = []
                    page.route("**/api/search/artist", lambda route: pending.append(route))
                    with page.expect_request("**/api/search/artist"):
                        page.click("#artistArtEntry")
                        if not missing:
                            page.get_by_role("button", name="Find Images").click()
                    search = page.locator("#searchButton")
                    stop = page.locator("#displayStop")
                    for button in (search, stop):
                        expect(button).to_be_visible()
                        expect(button).to_have_text("Searching Art")
                        expect(button).to_have_css("animation-name", "searching-art")
                        expect(button).to_have_css("color", "rgb(255, 173, 88)")
                    page.emulate_media(reduced_motion="reduce")
                    expect(search).to_have_css("animation-name", "none")
                    expect(stop).to_have_css("animation-name", "none")
                    (search if missing else stop).click()
                    expect(page.locator("#statusText")).to_contain_text("Processing stopped")
                    expect(stop).to_be_hidden()
                    expect(page.get_by_role("button", name="Find Images")).to_be_enabled()
                    self.assertEqual(len(pending), 1)
                    pending.pop().abort()
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_album_search_controls(self):
        from playwright.sync_api import expect

        for cancel in (False, True):
            with self.subTest(cancel=cancel):
                fixture = WorkflowFixture()
                page, _, errors = open_fixture(self.browser, (1280, 960), touch=cancel, workflow=fixture)
                pending = []
                try:
                    page.click("#artistList [data-artist-id=one]")
                    page.locator("#albumGrid .album-card", has_text="Beacon").click()
                    expect(page.locator("#editorByline")).to_contain_text("Signal House")
                    page.route("**/api/search/album", lambda route: pending.append(route))
                    page.route("**/api/jobs/action", lambda route: route.fulfill(json={}))
                    search = page.locator("#searchButton")
                    stop = page.locator("#displayStop")
                    with page.expect_request("**/api/search/album"):
                        search.click()
                    for button in (search, stop):
                        expect(button).to_be_visible()
                        expect(button).to_have_text("Searching Art")
                        expect(button).to_have_css("color", "rgb(255, 173, 88)")
                        expect(button).to_have_css("animation-name", "searching-art")
                    if cancel:
                        search.click()
                        expect(page.locator("#statusText")).to_contain_text("Processing stopped")
                        expect(search).to_have_text("LAUNCH")
                    else:
                        pending.pop().fulfill(json=dict(candidates=fixture.covers[:3], warnings=[]))
                        expect(search).to_have_text("SKIP ALBUM")
                    expect(stop).to_be_hidden()
                    expect(search).to_have_css("animation-name", "none")
                    self.assertFalse(errors)
                finally:
                    for route in pending:
                        route.abort()
                    page.close()

    def test_comp_last_result_across_three_compilations(self):
        from playwright.sync_api import expect

        class Batch(WorkflowFixture):
            def advance(self):
                for job in self.jobs:
                    if job["state"] == "done":
                        continue
                    payload = job["payload"]
                    for key in payload["track_keys"]:
                        if not self.tracks[int(key)]["completed"]:
                            self.prompt(job)
                            prompt = job["progress"]["prompt"]
                            prompt.update(nonce="track-" + key)
                            prompt["context"].update(album_id=payload["album_id"], track_key=key)
                            job.update(state="waiting")
                            return
                    job.update(state="done", progress={}, result=dict(unresolved=0))

            def respond(self, request, path, query):
                if path == "/api/fallback/track-status":
                    return self.tracks[int(query["key"][0])]
                if path == "/api/jobs/comp-batch":
                    body = request.post_data_json
                    self.jobs.extend(dict(id=i+1, kind="comp", state="queued", progress={},
                                          payload=dict(group, artist_id=body["artist_id"]))
                                     for i, group in enumerate(body["groups"]))
                    self.advance()
                    return self.jobs[0]
                if path == "/api/jobs/action":
                    body = request.post_data_json
                    self.commands.append((path, body))
                    job = self.jobs[body["id"]-1]
                    key = job["progress"]["prompt"]["context"]["track_key"]
                    self.tracks[int(key)].update(status="green", completed=True, artwork_present=True)
                    self.advance()
                    return job
                return super().respond(request, path, query)

        fixture = Batch()
        for track in fixture.tracks:
            track.update(status="blue", completed=False, repairable=False, artwork_present=False)
        groups = [dict(id=f"mix{i}", name=f"Collection {i}", year=2024-i, tracks=tracks)
                  for i, tracks in enumerate((fixture.tracks[:1], fixture.tracks[1:2], fixture.tracks[2:]))]
        # Put the first pending result well below the fold. A refresh or
        # closing the final editor should not send us back to the heading.
        earlier = [dict(fixture.tracks[0], key=str(i), file=f"00 — Previous {i}.mp3",
                        completed=True, artwork_present=True, status="green") for i in range(4, 36)]
        groups[0]["tracks"] = earlier + groups[0]["tracks"]
        fixture.tracks.extend(earlier)
        fixture.data["/api/artist/overview"]["comp_albums"] = groups
        fixture.data["/api/artist/comp-report"] = groups
        page, _, errors = open_fixture(self.browser, (3420, 1275), workflow=fixture)
        self.addCleanup(page.close)
        page.click("#artistList [data-artist-id=one]")
        page.click("#compReportButton")
        page.get_by_role("button", name="LAUNCH COMP", exact=True).click()
        report = page.locator("#taskReport")
        for track in fixture.tracks[:4]:
            expect(page.locator(".fallback-track.selected")).to_contain_text(track["file"])
            expect(page.locator(".fallback-track.selected")).to_be_in_viewport()
            page.locator("#candidateGrid .candidate-image-button").first.click()
            self.assertGreater(report.evaluate("el => el.scrollTop"), 500)
            page.get_by_role("button", name="EMBED Comp", exact=True).click()
        expect(page.locator("#taskEditor")).to_be_hidden()
        expect(page.locator("#statusText")).to_contain_text("COMP Report complete")
        self.assertGreater(report.evaluate("el => el.scrollTop"), 500)
        self.assertEqual([b["nonce"] for _, b in fixture.commands], [f"track-{i}" for i in range(4)])
        self.assertFalse(errors)

    def test_comp_save_after_unresolved_embedded_art(self):
        from playwright.sync_api import expect

        class Pending(WorkflowFixture):
            def respond(self, request, path, query):
                track = self.tracks[2]
                if path == "/api/fallback/save-existing-artwork":
                    self.commands.append((path, request.post_data_json))
                    track.update(status="green", completed=True, save_existing_sha256="")
                    return [dict(album_id="mix", track_key=track["key"], saved=True, reason="")]
                result = super().respond(request, path, query)
                if path == "/api/jobs/action":
                    track.update(status="blue", completed=False, save_existing_sha256="a" * 64)
                    result.update(result=dict(unresolved=1))
                return result

        fixture = Pending()
        fixture.tracks[1].update(status="green", completed=True, repairable=False)
        page, _, errors = open_fixture(self.browser, (1366, 1024), workflow=fixture)
        self.addCleanup(page.close)
        page.click("#artistList [data-artist-id=one]")
        page.click("#compReportButton")
        page.locator("#fallbackReport .fallback-track", has_text="Evening Lines").click()
        page.locator("#candidateGrid .candidate-image-button").first.click()
        page.get_by_role("button", name="EMBED Comp", exact=True).click()
        expect(page.locator("#statusText")).to_contain_text("remains pending")
        expect(page.locator("#taskEditor")).to_be_visible()
        page.get_by_role("button", name="SAVE COMP", exact=True).click()
        expect(page.locator("#statusText")).to_contain_text("COMP Report complete")
        expect(page.locator("#taskEditor")).to_be_hidden()
        expect(page.locator(".fallback-preview-radio")).to_have_attribute("aria-pressed", "true")
        self.assertEqual([cmd for cmd, _ in fixture.commands],
                         ["/api/jobs", "/api/jobs/action", "/api/fallback/save-existing-artwork"])
        self.assertFalse(errors)

    def test_comp_split_and_verified_last_result(self):
        from playwright.sync_api import expect
        for scope in ("artist", "fallback", "repair"):
            with self.subTest(scope=scope):
                fixture = WorkflowFixture()
                if scope != "repair":
                    fixture.tracks[1].update(status="green", completed=True, repairable=False)
                page, _, errors = open_fixture(self.browser, (3420, 1275), touch=False, workflow=fixture)
                try:
                    if scope == "fallback":
                        page.click("#fallbackTab")
                        page.locator("#artistList .album-row", has_text="Night Signals").click()
                    else:
                        page.click("#artistList [data-artist-id=one]")
                        page.click("#compReportButton")
                    track = page.locator("#fallbackReport .fallback-track", has_text="Evening Lines")
                    track.click()
                    page.locator("#candidateGrid .candidate-image-button").first.click()
                    if scope == "artist":
                        bar = page.locator("#reviewSplitter")
                        box = bar.bounding_box()
                        x, y = box["x"] + box["width"]/2, box["y"] + 40
                        page.mouse.move(x, y)
                        page.mouse.down()
                        page.mouse.move(x + 1100, y, steps=6)
                        page.mouse.up()
                        preview = page.locator("#liveArtwork")
                        self.assertGreater(preview.bounding_box()["width"], 1800)
                        self.assertGreater(page.locator("#selectedFrame").bounding_box()["width"], 500)
                        page.set_viewport_size(dict(width=1194, height=834))
                        expect(page.locator("#taskChoices")).to_have_css("min-width", "0px")
                        self.assertGreaterEqual(page.locator("#taskChoices").bounding_box()["width"], 319)
                        self.assertTrue(page.locator("#taskEditor").evaluate("e => e.scrollWidth <= e.clientWidth + 1"))
                        page.set_viewport_size(dict(width=3420, height=1275))
                        bar.press("ArrowLeft")
                        self.assertGreater(preview.bounding_box()["width"], 1750)
                    page.get_by_role("button", name="EMBED Comp", exact=True).click()
                    expect(page.locator("#statusText")).to_contain_text("work complete")
                    if scope == "repair":
                        expect(page.locator("#taskEditor")).to_be_visible()
                        expect(page.locator(".fallback-track.selected")).to_contain_text("Evening Lines")
                    else:
                        expect(page.locator("#taskEditor")).to_be_hidden()
                        expect(page.locator("#statusText")).to_contain_text("COMP Report complete")
                        expect(page.locator(".fallback-preview-radio")).to_have_attribute("aria-pressed", "true")
                        expect(page.locator(".fallback-save")).to_have_count(0)
                        track.click()
                        expect(page.locator("#selectedFrame img")).to_be_visible()
                    self.assertEqual([cmd for cmd, _ in fixture.commands], ["/api/jobs", "/api/jobs/action"])
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_ranked_actions_and_album_selection(self):
        from copy import deepcopy
        from playwright.sync_api import expect
        for viewport in ((3420, 1275), (1194, 834), (393, 852)):
            with self.subTest(viewport=viewport):
                fixture = WorkflowFixture()
                fixture.artist.update(missing_artist_art=True)
                settings = deepcopy(fixture.data["/api/status"]["media_classification"])
                settings["colors"].update(artist_missing_art=["#AACCFF"],
                                          album_name_cover_present=["#74BBEE"], comp_complete=["#55BB77"])
                settings["ranks"].update(album_name_cover_present=3, album_name_missing_art=6,
                                         comp_complete=1, comp_default=4)
                fixture.data["/api/status"]["media_classification"] = settings
                fixture.albums["a7"].update(artist_id="guest", artist_name="Guest Artist")
                fixture.covers[0].update(source="Deezer", name="splined-candidate-01234567890abcdef.jpg",
                                         width=1800, height=1800, bytes=357*1024)
                page, _, errors = open_fixture(self.browser, viewport, touch=viewport[0] < 1600, workflow=fixture)
                try:
                    page.click("#artistList [data-artist-id=one]")
                    expect(page.locator("#artistArtEntry")).to_have_css("color", "rgb(170, 204, 255)")
                    expect(page.locator("#searchButton")).to_have_css("color", "rgb(116, 187, 238)")
                    expect(page.locator("#compReportButton")).to_have_css("color", "rgb(85, 187, 119)")
                    expect(page.locator("#displayQueue")).not_to_have_class("has-staged")
                    for prop in ("color", "background-color", "border-top-color", "font-weight"):
                        expected = page.locator("#compReportButton").evaluate(
                            "(el, prop) => getComputedStyle(el).getPropertyValue(prop)", prop)
                        expect(page.locator("#displayQueue")).to_have_css(prop, expected)
                    page.locator("#albumGrid .album-card", has_text="Beacon").click()
                    expect(page.get_by_role("tab", name="Images")).to_be_visible()
                    expect(page.get_by_role("tab", name="Filters")).to_be_visible()
                    sources = page.get_by_role("radiogroup", name="Filter artwork by source")
                    selected = page.locator("#selectedArt")
                    grid = page.locator("#candidateGrid")
                    expect(selected).to_be_visible()
                    expect(selected.locator("img")).to_have_attribute("src", "/fixture/7.svg")
                    self.assertLess(sources.bounding_box()["y"], selected.bounding_box()["y"])
                    self.assertLess(selected.bounding_box()["y"], grid.bounding_box()["y"])
                    sources.get_by_label("Deezer").check()
                    expect(grid.locator(".candidate-card")).to_have_count(1)
                    expect(grid.locator("strong")).to_have_text("Cover (JPG)")
                    expect(grid.locator(".candidate-resolution")).to_have_text("1800 × 1800 (357 KB)")
                    self.assertNotIn("splined-candidate-", grid.inner_html())
                    grid.locator(".candidate-image-button").click()
                    expect(selected.locator("img")).to_have_attribute("src", "/fixture/0.svg")
                    expect(selected).to_contain_text("Deezer")
                    expect(grid.locator(".candidate-resolution")).to_have_css(
                        "color", page.locator("#fileSizes b").evaluate("el => getComputedStyle(el).color"))

                    sources.get_by_label("All Sources").check()
                    expect(selected.locator("img")).to_have_attribute("src", "/fixture/0.svg")
                    page.click("#embedBatchButton")
                    expect(page.locator("#taskOverview")).to_be_visible()
                    expect(page.locator("#artistName")).to_have_text("Signal House")
                    page.click("#displayQueue")
                    expect(page.locator("#embedView")).to_be_visible()
                    expect(page.locator("#embedView #embedAllAlbums")).to_have_count(0)
                    expect(page.locator(".queue-card.state-staged")).to_have_count(1)
                    self.assertEqual([path for path, _ in fixture.commands], ["/api/jobs"])
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_desktop_release_retry_compare_and_pinned_controls(self):
        from playwright.sync_api import expect

        class ReleaseFixture(WorkflowFixture):
            def __init__(self):
                super().__init__()
                self.albums["a7"].update(artist_id="guest", artist_name="Guest Artist")
                self.releases = [dict(self.releases[0], id=f"release-{i}", title=f"Beacon {i:02d}",
                                      artist="Guest Artist", score=98-i) for i in range(32)]
                self.searches = []

            def respond(self, request, path, query):
                if path == "/api/search/album":
                    self.searches.append(request.post_data_json)
                    art = dict(self.covers[6], name="New Cover", source="Discogs")
                    return dict(candidates=[] if len(self.searches) == 1 else [art], warnings=[])
                return super().respond(request, path, query)

        fixture = ReleaseFixture()
        page, _, errors = open_fixture(self.browser, (3417, 1266), workflow=fixture)
        self.addCleanup(page.close)
        page.click("#artistList [data-artist-id=one]")
        page.locator("#albumGrid .album-card", has_text="Beacon").click()
        expect(page.locator("#editorByline")).to_contain_text("Guest Artist")
        for width, height in ((3417, 1266), (1366, 768)):
            page.set_viewport_size(dict(width=width, height=height))
            page.wait_for_function("""() => {
                const pane = document.querySelector('#liveArtwork');
                const fit = document.querySelector('#toggleFit');
                return pane.scrollHeight <= pane.clientHeight + 1 &&
                    fit.getBoundingClientRect().bottom <= pane.getBoundingClientRect().bottom + 1;
            }""")
        page.click("#adjustArt")
        expect(page.locator(".effect-option input:checked")).to_have_count(0)
        for label in ("Vivid Color", "Gamma"):
            page.get_by_label(f"Show {label} in Adjustments", exact=True).check()
        page.get_by_role("tab", name="Images").click()
        expect(page.locator("#coverSliders input")).to_have_count(2)
        page.check("#compareCovers")
        expect(page.locator("#compareHint")).to_be_visible()
        page.locator(".compare-marker").nth(0).click()
        page.locator(".compare-marker").nth(1).click()
        page.get_by_role("button", name="Compare Files").click()
        expect(page.locator("#dialogBody .compare-preview")).to_have_count(2)
        page.click("#closeDialog")
        page.uncheck("#compareCovers")
        page.click("#musicbrainzButton")
        rows = page.locator(".musicbrainz-release-row")
        expect(rows).to_have_count(32)
        page.locator("#taskChoices").hover()
        page.mouse.wheel(0, 590)
        page.wait_for_function("document.querySelector('#taskChoices').scrollTop > 100")
        for index in (16, 13):
            rows.nth(index).click()
            expect(rows.nth(index)).to_have_attribute("aria-pressed", "true")
            page.get_by_role("button", name="Generate Candidate Artwork").click()
            if index == 16:
                expect(page.locator("#statusText")).to_contain_text("No artwork found")
                expect(rows.nth(index)).to_be_enabled()
        page.get_by_role("button", name="Preview New Cover", exact=True).click()
        expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/6.svg")
        self.assertEqual([(s["id"], s["release_id"]) for s in fixture.searches],
                         [("a7", "release-16"), ("a7", "release-13")])
        page.click("#libraryHome")
        expect(page.locator("#artistName")).to_have_text("Signal House")
        expect(page.locator("#taskOverview")).to_be_visible()
        self.assertFalse(fixture.commands)
        self.assertFalse(errors)

    def test_batch_musicbrainz_alternate_release_keeps_review(self):
        from playwright.sync_api import expect

        class Batch(AlbumBatchFixture):
            def respond(self, request, path, query):
                if path == "/api/search/album":
                    body = request.post_data_json
                    self.commands.append((path, body))
                    art = dict(self.covers[6], name="Alternate cover", source="Discogs")
                    return dict(candidates=[] if body["release_id"] == "release-0" else [art], warnings=[])
                return super().respond(request, path, query)

        fixture = Batch()
        for album in fixture.albums.values():
            album.update(artist_id="guest", artist_name="Soul II Soul")
        for release in fixture.releases:
            release.update(artist="Soul II Soul", title="Keep On Movin'", release_group_id="same-family")
        page, _, errors = open_fixture(self.browser, (3420, 1260), workflow=fixture)
        self.addCleanup(page.close)
        page.click("#artistList [data-artist-id=one]")
        page.get_by_role("button", name="Artist Albums").click()
        expect(page.locator("#editorByline")).to_contain_text("Soul II Soul")
        album_id = fixture.scan["progress"]["prompt"]["context"]["album_id"]
        cards = page.locator("#candidateGrid .candidate-image-button")
        cards.first.click()
        page.click("#musicbrainzButton")
        rows = page.locator(".musicbrainz-release-row")
        expect(rows.first).to_be_enabled()
        rows.first.click()
        rows.nth(1).click()
        expect(rows.nth(1)).to_have_attribute("aria-pressed", "true")
        page.locator(".musicbrainz-release-actions").get_by_text("Back to Candidates").click()
        expect(cards).to_have_count(4)
        expect(page.locator("#writeButton")).to_be_enabled()
        page.click("#musicbrainzButton")
        for index in (0, 2):
            rows.nth(index).click()
            page.get_by_role("button", name="Generate Candidate Artwork").click()
            if index == 0:
                expect(page.locator("#statusText")).to_contain_text("No artwork found")
                expect(rows.nth(2)).to_be_enabled()
        page.get_by_role("button", name="Preview Alternate cover", exact=True).click()
        expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/6.svg")
        self.assertEqual([b["release_id"] for p, b in fixture.commands if p == "/api/search/album"],
                         ["release-0", "release-2"])
        self.assertFalse([p for p, _ in fixture.commands if p in ("/api/jobs/action", "/api/artwork/cover")])
        page.click("#writeButton")
        expect(page.locator("#batchPortrait")).to_be_visible()
        self.assertEqual([(b["album_id"], b["image"]) for p, b in fixture.commands if p == "/api/artwork/cover"],
                         [(album_id, "/fixture/6.svg")])
        self.assertEqual([(b["id"], b["nonce"], b["value"]) for p, b in fixture.commands if p == "/api/jobs/action"],
                         [(fixture.scan["id"], "first", "__batch_return__")])
        self.assertFalse(errors)

    def test_batch_musicbrainz_stage_with_another_album_already_staged(self):
        from playwright.sync_api import expect

        fixture = AlbumBatchFixture()
        page, _, errors = open_fixture(self.browser, (1366, 1024), touch=True, workflow=fixture)
        self.addCleanup(page.close)
        page.tap("#artistList [data-artist-id=one]")
        page.get_by_role("button", name="Artist Albums").tap()
        page.locator("#candidateGrid .candidate-image-button").first.tap()
        page.tap("#embedBatchButton")
        expect(page.locator("#batchPortrait")).to_be_visible()
        second = fixture.albums[fixture.scan["payload"]["album_ids"][1]]
        second.update(artist_id="guest", artist_name="Soul II Soul", name="Keep On Movin'")
        context = dict(kind="normal-picker", album_id=second["id"], album=second["name"],
                       artist=second["artist_name"], options=fixture.covers[:4])
        fixture.scan.update(state="waiting", progress=dict(completed=1, total=2,
                            prompt=dict(nonce="second", context=context)))
        expect(page.locator("#editorByline")).to_contain_text("Soul II Soul")
        page.tap("#musicbrainzButton")
        rows = page.locator(".musicbrainz-release-row")
        rows.first.tap()
        rows.nth(1).tap()
        expect(rows.nth(1)).to_have_attribute("aria-pressed", "true")
        page.tap("#embedBatchButton")
        expect(page.locator("#batchPortrait")).to_be_visible()
        staged = [j["payload"] for j in fixture.jobs if j["state"] == "staged"]
        self.assertEqual(len(staged), 2)
        self.assertEqual(staged[-1]["album_id"], second["id"])
        self.assertEqual(staged[-1]["image"], fixture.releases[1]["artwork_preview_url"])
        self.assertEqual([(b["nonce"], b["value"]) for p, b in fixture.commands if p == "/api/jobs/action"],
                         [("first", "__batch_return__"), ("second", "__batch_return__")])
        self.assertFalse(errors)

    def test_batch_stop_keeps_credited_artist_and_transient_previews(self):
        from playwright.sync_api import expect

        class Batch(AlbumBatchFixture):
            def respond(self, request, path, query):
                if path == "/api/jobs/action" and request.post_data_json["action"] == "cancel":
                    self.commands.append((path, request.post_data_json))
                    self.scan.update(state="cancelled", progress={})
                    return self.scan
                return super().respond(request, path, query)

        for exit_button in ("#displayStop", "#libraryHome"):
            with self.subTest(exit_button=exit_button):
                fixture = Batch()
                for album in fixture.albums.values():
                    album.update(artist_id="guest", artist_name="Guest Artist")
                page, _, errors = open_fixture(self.browser, (1366, 1024), workflow=fixture)
                try:
                    page.click("#artistList [data-artist-id=one]")
                    page.get_by_role("button", name="Artist Albums").click()
                    expect(page.locator("#editorByline")).to_contain_text("Guest Artist")
                    expect(page.locator("#displayStop")).to_have_text("STOP PROCESS")
                    page.get_by_role("button", name="SKIP ALBUM").click()
                    expect(page.locator("#batchPortrait")).to_be_visible()
                    fixture.scan["progress"]["scan_preview"] = dict(
                        album_id="a4", sources=["Deezer"],
                        images=[dict(source="iTunes", image="/fixture/3.svg")])
                    expect(page.locator("#arrivingArt figcaption")).to_have_text("iTunes")
                    expect(page.locator("#batchTransition p")).to_contain_text("Deezer")
                    expect(page.locator("#displayStop")).to_have_text("Searching Art")
                    expect(page.locator("#arrivingArt button")).to_have_count(0)
                    page.click(exit_button)
                    expect(page.locator("#taskOverview")).to_be_visible()
                    expect(page.locator("#artistName")).to_have_text("Signal House")
                    expect(page.locator("#arrivingArt img")).to_have_count(0)
                    self.assertFalse(errors)
                    if exit_button == "#libraryHome":
                        self.assertEqual(fixture.commands[-1][1], {"action":"cancel", "id":fixture.scan["id"]})
                finally:
                    page.close()

    def test_desktop(self):
        for size in DESKTOP:
            with self.subTest(size=size):
                page, _, errors = open_fixture(self.browser, size, init="""
                    localStorage.setItem('splined.browser-preview.layout',
                        JSON.stringify({library:285, review:415, candidates:240}));
                """)
                self.assertEqual(page.locator("html").get_attribute("data-profile"), "desktop")
                self.assertEqual(page.locator("html").get_attribute("data-layout"), "wide")
                self.assertEqual(page.locator(".library").bounding_box()["width"], 285)
                page.locator("#artistList .library-row", has_text="Signal House").first.click()
                page.locator("#albumGrid .album-card").first.wait_for()
                columns = page.locator("#albumGrid").evaluate("el => getComputedStyle(el).gridTemplateColumns.split(' ').length")
                self.assertGreaterEqual(columns, size[0] // 320)
                grid = page.locator("#albumGrid").bounding_box()
                self.assertLessEqual(size[0] - grid["x"] - grid["width"], 56)
                page.click("#artistArtEntry")
                page.wait_for_function("document.querySelector('#taskChoices').offsetWidth === 415")
                self.assertTrue(page.locator("#artistList").is_visible())
                self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('splined.browser-preview.layout')).candidates"), 240)
                self.assertFalse(errors)
                page.close()

    def test_source_filter_stays_with_candidates_and_settings_have_one_source_list(self):
        from playwright.sync_api import expect
        for width, height in [(393, 852), (932, 430), (834, 1194), (1366, 1024), (3440, 1440)]:
            with self.subTest(width=width):
                fixture = StagingFixture()
                page, requests, errors = open_fixture(self.browser, (width, height), touch=width < 1500, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.click()
                    page.click("#artistArtEntry")
                    page.get_by_role("button", name="Find Images").click()
                    all_sources = page.get_by_role("radio", name="All Sources")
                    expect(all_sources).to_be_visible()
                    cards = page.locator("#candidateGrid .candidate-card")
                    expect(page.get_by_role("button", name="Preview Navidrome portrait", exact=True)).to_be_visible()
                    count = cards.count()
                    self.assertGreater(count, 1)
                    page.get_by_label("Navidrome", exact=True).check()
                    expect(cards).to_have_count(1)
                    expect(page.locator("#candidateFindings, #sourceDetails")).to_have_count(0)
                    page.click("#settingsButton")
                    page.locator(".settings-nav").get_by_role("button", name="Artwork Sources").click()
                    sources = page.locator(".settings-source-strip")
                    expect(sources).to_have_count(1)
                    expect(sources.locator(".settings-source-card", has_text="Navidrome")).to_be_visible()
                    expect(page.locator("#candidateFindings, #sourceDetails")).to_have_count(0)
                    page.click("#closeDialog")
                    expect(page.get_by_label("Navidrome", exact=True)).to_be_checked()
                    all_sources.check()
                    expect(cards).to_have_count(count)
                    self.assertEqual(requests.count("/api/search/artist"), 1)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_progress_and_responsive_header(self):
        page, _, errors = open_fixture(self.browser, (1280, 800))
        page.evaluate("""() => Object.assign(document.querySelector('#status').dataset,
            {position: 'bottom', size: 'large', intensity: 'off'})""")
        for width in (1280, 480, 375):
            with self.subTest(width=width):
                page.set_viewport_size(dict(width=width, height=800))
                page.wait_for_function("mode => document.documentElement.dataset.layout === mode",
                                       arg="wide" if width == 1280 else "single")
                if width != 1280:
                    self.assertTrue(page.locator("#status .status-rail").is_visible())
                    self.assertTrue(page.locator("#settingsButton").is_visible())
                    self.assertLessEqual(page.locator("#status").bounding_box()["width"], width)
                if width == 1280:
                    self.assertTrue(page.locator("#libraryHead .brand-icon").is_visible())
                    self.assertTrue(page.locator("#libraryHead .brand-type img").is_visible())
                    colors = page.locator("#libraryHead .brand-type strong span").evaluate_all(
                        "spans => spans.map(span => getComputedStyle(span).color)")
                    self.assertEqual(len(set(colors)), 13)
                    self.assertTrue(page.locator("#settingsButton").is_visible())
                    continue
                brand = page.locator(".app-header .brand").bounding_box()
                rail = page.locator("#status .status-rail").bounding_box()
                self.assertTrue(page.locator(".app-header .brand-icon").is_visible())
                self.assertLess(brand["x"] + brand["width"], rail["x"])
                self.assertLess(rail["y"], brand["y"] + brand["height"])
        self.assertFalse(errors)
        page.close()

    def test_keyboard_settings_and_confirmation(self):
        from playwright.sync_api import expect
        for width, height in [(430, 932), (932, 430), (834, 1194), (1366, 1024)]:
            with self.subTest(width=width, height=height):
                fixture = WorkflowFixture()
                page, requests, errors = open_fixture(self.browser, (width, height), touch=True, workflow=fixture)
                try:
                    page.get_by_role("button", name="Settings", exact=False).filter(visible=True).first.tap()
                    page.locator(".settings-nav button", has_text="Settings Files").tap()
                    page.get_by_text("Restore Full Settings (.SPL)", exact=True).tap()
                    page.get_by_label("Full WebGUI backup (.SPL)").set_input_files({
                        "name": "disposable.SPL", "mimeType": "application/octet-stream", "buffer": b"fixture",
                    })
                    password = page.get_by_label("Enter the (optional) backup password")
                    password.fill("disposable")
                    page.set_viewport_size(dict(width=width, height=max(310, height//2)))
                    page.wait_for_timeout(160)
                    page.get_by_role("button", name="Reset forgotten backup password").tap()
                    dialog = page.locator(".backup-reset-dialog")
                    expect(dialog).to_be_visible()
                    dialog.get_by_label("Create a new backup after reset").check()
                    dialog.get_by_label("Add a password (optional)").fill("fixture")
                    evidence = os.getenv("SPLINED_DISPLAY_EVIDENCE")
                    if evidence:
                        folder = Path(evidence, "settings")
                        folder.mkdir(parents=True, exist_ok=True)
                        page.screenshot(path=folder / f"{width}-confirm.png")
                    dialog.get_by_role("button", name="Cancel").tap()
                    expect(dialog).not_to_be_visible()
                    expect(password).to_have_value("disposable")
                    page.locator(".display-selected").tap()
                    if evidence:
                        page.screenshot(path=folder / f"{width}-display.png")
                    page.locator(".settings-nav button", has_text="Settings Files").tap()
                    expect(password).to_have_value("disposable")
                    page.get_by_role("button", name="Close dialog").tap()
                    self.assertNotIn("/api/settings/backup/reset", requests)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_apple_startup_image_before_deferred_operations(self):
        # Let the original placeholder finish after display binding but before
        # operations.js. This order occurs intermittently on fast image loads.
        page = self.browser.new_page(viewport=dict(width=834, height=1194), has_touch=True)
        errors, deferred = [], {}
        page.on("pageerror", lambda error: errors.append(str(error)))

        def serve(route):
            path = urlsplit(route.request.url).path.lstrip("/") or "index.html"
            asset = (ROOT / STATIC / unquote(path)).resolve()
            if not asset.is_relative_to(ROOT / STATIC) or not asset.is_file():
                return route.abort()
            if path in ("operations.js", "assets/set-your-imagination-tv.jpg"):
                deferred[path] = (route, asset)
                return
            route.fulfill(path=asset)

        page.route("**/*", serve)
        try:
            page.goto("https://fixture.invalid/", wait_until="commit")
            page.locator("#partTabs[data-bound=true]").wait_for(state="attached", timeout=5000)
            image, asset = deferred.pop("assets/set-your-imagination-tv.jpg")
            image.fulfill(path=asset)
            page.wait_for_function("document.querySelector('#selectedFrame img').naturalWidth > 0")
            self.assertIn("operations.js", deferred)
            self.assertFalse(errors)
        finally:
            for route, _ in deferred.values():
                route.abort()
            page.close()

    def test_apple_banner_biography_and_image_roles(self):
        from playwright.sync_api import expect
        for size in ((393, 852), (834, 1194), (1194, 834)):
            with self.subTest(size=size):
                fixture = WorkflowFixture()
                text = "First paragraph.\n\n" + "A long biography with several lines. " * 35 + "Final sentence."
                fixture.data["/api/artist/overview"]["metadata"]["biography"] = text
                fixture.data["/api/artist/metadata"]["biography"] = text
                page, _, errors = open_fixture(self.browser, size, touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    footer = page.locator("#taskOverview .hero-copy #artistBiography")
                    expect(footer).to_be_hidden()
                    expect(page.locator("#artistLinks button")).to_have_text(
                        ["Artist Art", "Artist Albums", "Staging", "Comp Report"])
                    bio = page.locator("#overviewScene #bannerBiography")
                    expect(bio).to_be_hidden()
                    page.get_by_role("button", name="Show Artist biography").tap()
                    expect(bio).to_be_visible()
                    self.assertEqual(bio.text_content(), text)
                    expect(footer).to_be_hidden()
                    expect(bio).to_have_css("text-align", "justify")
                    expect(bio.locator("#biographyToggle")).to_be_hidden()
                    self.assertTrue(bio.evaluate("""el => {
                        const scene = el.parentElement.getBoundingClientRect(), box = el.getBoundingClientRect();
                        return box.width >= scene.width * .95 && box.bottom <= scene.bottom + 1 &&
                            (el.scrollHeight <= el.clientHeight + 1 || getComputedStyle(el).overflowY === "auto");
                    }"""))
                    expect(page.locator("#artistInfoRows")).to_be_hidden()
                    expect(page.locator("#artistName")).to_be_hidden()
                    bio.tap()
                    expect(bio).to_be_hidden()
                    page.get_by_role("button", name="Show Artist biography").tap()
                    page.keyboard.press("Escape")
                    expect(bio).to_be_hidden()
                    expect(page.locator("#artistName")).to_have_text("Signal House")
                    page.locator("#artistFacts summary").tap()
                    expect(page.locator("#artistInfoRows")).to_be_visible()
                    page.get_by_role("button", name="Artist Art", exact=True).tap()
                    page.get_by_role("tab", name="Banner", exact=True).tap()
                    expect(page.get_by_role("button", name="Find Images")).to_be_visible()
                    # Both provider types stay available on either tab.
                    portrait = page.get_by_role("button", name="Preview as artist image: Nocturne")
                    banner = page.get_by_role("button", name="Preview as artist banner: Nocturne")
                    expect(portrait).to_be_visible()
                    expect(banner).to_be_visible()
                    page.get_by_role("tab", name="Portrait", exact=True).tap()
                    page.get_by_role("button", name="Preview as artist image: Studio banner").tap()
                    expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/studio.svg")
                    page.get_by_role("tab", name="Package", exact=True).tap()
                    portrait.tap()
                    banner.tap()
                    for button in (portrait, banner):
                        expect(button).to_have_attribute("aria-pressed", "true")
                        bounds = button.bounding_box()
                        self.assertGreaterEqual(bounds["height"], 44)
                        self.assertLessEqual(bounds["y"] + bounds["height"], page.locator("#taskCommit").bounding_box()["y"])
                    expect(page.locator("#writeScope")).to_have_text("Portrait + Banner")
                    expect(page.locator(".candidate-picture:has(.candidate-radio.banner.active)").first).to_have_css(
                        "outline-style", "solid")
                    page.get_by_role("button", name="Art Fitment", exact=True).tap()
                    page.locator("#fitControls [data-component=banner]").tap()
                    page.get_by_role("button", name="Right", exact=True).tap()
                    self.assertEqual(fixture.commands, [])
                    page.get_by_role("button", name="WRITE Artist Art").tap()
                    expect(page.locator("#statusText")).to_contain_text("Written")
                    self.assertEqual(len(fixture.commands), 1)
                    endpoint, request = fixture.commands[0]
                    self.assertEqual(endpoint, "/api/artwork/artist")
                    self.assertEqual([(part["kind"], part["image"], part["fit"]["x"])
                                      for part in request["components"]],
                                     [("artist", "/fixture/0.svg", 0), ("banner", "/fixture/0.svg", 2)])
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_package_frame_matches_overview(self):
        from playwright.sync_api import expect

        def geometry(host, mask):
            box = page.locator(host).bounding_box()
            portrait = page.locator(mask).bounding_box()
            self.assertAlmostEqual(box["height"], box["width"] * 3 / 7, delta=1)
            return [(portrait["x"] - box["x"]) / box["width"], portrait["width"] / box["width"],
                    (box["y"] + box["height"] - portrait["y"] - portrait["height"]) / box["height"]]

        for width, height in ((393, 852), (430, 932), (834, 1194), (1024, 1366)):
            with self.subTest(width=width):
                fixture = WorkflowFixture()
                page, requests, errors = open_fixture(self.browser, (width, height), touch=True, workflow=fixture)
                try:
                    page.locator("#artistList [data-artist-id=one]").tap()
                    expect(page.locator("#artistName")).to_have_text("Signal House")
                    for w, h in ((width, height), (height, width)):
                        page.set_viewport_size(dict(width=w, height=h))
                        page.wait_for_function("document.documentElement.dataset.orientation === " +
                                               ("'portrait'" if w < h else "'landscape'"))
                        original = geometry("#overviewScene", "#heroPortrait")
                        page.get_by_role("button", name="Artist Art", exact=True).tap()
                        page.get_by_role("tab", name="Package", exact=True).tap()
                        frame = geometry("#selectedFrame", "#selectedFrame .portrait-viewport")
                        for actual, expected in zip(frame, original):
                            self.assertAlmostEqual(actual, expected, delta=0.012)
                        for button in page.locator("#taskCommit button:visible").all():
                            self.assertTrue(button.evaluate("el => el.clientWidth + 1 >= el.scrollWidth"))
                        box = page.locator("#selectedFrame").bounding_box()
                        page.mouse.move(box["x"] + box["width"] * .72, box["y"] + box["height"] * .35)
                        page.mouse.down()
                        page.mouse.move(box["x"] + box["width"] * 1.06, box["y"] + box["height"] * .56)
                        page.mouse.up()
                        page.tap("#toggleFit")
                        offset = page.get_by_role("slider", name="Horizontal")
                        self.assertGreaterEqual(int(offset.input_value()), 30)
                        page.wait_for_timeout(400)
                        self.assertGreaterEqual(int(offset.input_value()), 30)
                        page.get_by_role("button", name="Reset fitment").tap()
                        page.tap("#toggleFit")
                        page.tap("#displayBack")
                        expect(page.locator("#artistName")).to_be_visible()
                    self.assertFalse(fixture.commands)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_apple_photo_picker_and_fitted_cover(self):
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from PIL import Image
        from playwright.sync_api import expect

        with TemporaryDirectory() as folder:
            fixture = OutputFixture(Path(folder))
            page, requests, errors = open_fixture(self.browser, (430, 932), touch=True, workflow=fixture)
            photo = BytesIO()
            Image.new("RGB", (800, 600), (61, 112, 156)).save(photo, "JPEG")

            def choose():
                with page.expect_file_chooser() as chooser:
                    page.get_by_role("button", name="Upload Art", exact=True).filter(visible=True).first.tap()
                picker = chooser.value
                self.assertTrue(picker.element.evaluate("el => el.isConnected && el.accept === 'image/*'"))
                with page.expect_response("**/api/artwork/upload") as uploaded:
                    picker.set_files(dict(name="Library.jpg", mimeType="image/jpeg", buffer=photo.getvalue()))
                expect(page.locator("#statusText")).to_contain_text("Uploaded artwork selected")
                self.assertFalse(picker.element.evaluate("el => el.isConnected"))
                return uploaded.value.json()["image"]

            try:
                page.locator("#artistList [data-artist-id=one]").tap()
                page.get_by_role("button", name="Artist Art", exact=True).tap()
                page.get_by_role("tab", name="Banner").tap()
                url = choose()
                expect(page.locator("#selectedFrame .selected-image")).to_have_attribute("src", url)
                expect(page.locator(".candidate-radio.banner.active")).to_be_visible()
                page.tap("#displayBack")
                page.locator("#albumGrid .album-card", has_text="Beacon").tap()
                url = choose()
                expect(page.locator("#selectedFrame .selected-image")).to_have_attribute("src", url)
                page.tap("#toggleFit")
                expect(page.get_by_role("button", name="Drag to position")).to_have_attribute("aria-pressed", "true")
                page.get_by_role("slider", name="Cropping").press("PageUp")
                page.get_by_role("button", name="Right", exact=True).tap()
                page.get_by_role("slider", name="Vertical").press("PageDown")
                with page.expect_response("**/api/preview/render") as rendered:
                    page.tap("#previewFiles")
                expect(page.locator("#statusText")).to_contain_text("File preview ready")
                self.assertFalse(fixture.commands)
                expect(page.locator("#workspaceDialog")).not_to_be_visible()
                preview = rendered.value.request.post_data_json
                self.assertNotEqual(preview["image"], url)
                with Image.open(BytesIO(fixture.images[preview["image"]])) as adjusted:
                    self.assertEqual(adjusted.size, (600, 600))
                    self.assertEqual(adjusted.convert("RGBA").getpixel((300, 590))[3], 0)
                page.get_by_role("button", name="WRITE Cover", exact=True).tap()
                expect(page.locator("#overviewScene")).to_be_visible()
                command, = fixture.commands
                self.assertEqual(command[0], "/api/artwork/cover")
                self.assertEqual(command[1]["image"], preview["image"])
                self.assertFalse(errors)
            finally:
                page.close()

    def test_apple_avif_framing_and_staging(self):
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from PIL import Image
        from playwright.sync_api import expect

        # Windows WebKit can select an AVIF without being able to decode it.
        # The application's existing image reader handles that selection.
        with TemporaryDirectory() as directory:
            fixture = OutputFixture(Path(directory))
            page, _, errors = open_fixture(self.browser, (1194, 834), touch=True, workflow=fixture)
            try:
                page.locator("#artistList [data-artist-id=one]").tap()
                page.locator("#albumGrid .album-card", has_text="Beacon").tap()
                photo = BytesIO()
                Image.new("RGB", (720, 540), (66, 145, 207)).save(photo, "AVIF")
                with page.expect_file_chooser() as picker:
                    page.tap("#uploadArtwork")
                with page.expect_response("**/api/artwork/upload") as response:
                    picker.value.set_files(dict(name="Library.avif", mimeType="image/avif", buffer=photo.getvalue()))
                url = response.value.json()["image"]
                expect(page.locator("#statusText")).to_contain_text("Uploaded artwork selected")
                page.tap("#toggleFit")
                page.get_by_role("slider", name="Cropping").press("PageUp")
                page.get_by_role("button", name="Down", exact=True).tap()
                with page.expect_response("**/api/preview/render") as preview:
                    page.tap("#previewFiles")
                expect(page.locator("#statusText")).to_contain_text("File preview ready")
                source = preview.value.request.post_data_json["image"]
                self.assertNotEqual(source, url)
                page.tap("#embedBatchButton")
                expect(page.locator("#statusText")).to_contain_text("album staged")
                job, = fixture.jobs
                self.assertEqual(job["state"], "staged")
                self.assertEqual(job["payload"]["image"], source)
                self.assertFalse(errors)
            finally:
                page.close()

    def test_upload_controls_in_musicbrainz_and_comp(self):
        from tempfile import TemporaryDirectory
        from playwright.sync_api import expect

        for context in ("album", "comp"):
            with self.subTest(context=context), TemporaryDirectory() as directory:
                fixture = OutputFixture(Path(directory))
                page, _, errors = open_fixture(self.browser, (1194, 834), touch=True, workflow=fixture)
                try:
                    page.locator("#artistList [data-artist-id=one]").tap()
                    if context == "comp":
                        page.tap("#compReportButton")
                        page.locator(".fallback-track", has_text="Evening Lines").tap()
                        page.locator("#candidateGrid .candidate-image-button").first.wait_for()
                    else:
                        page.locator("#albumGrid .album-card", has_text="Beacon").tap()
                    page.tap("#musicbrainzButton")
                    review = page.locator("#musicbrainzReview")
                    upload = review.get_by_role("button", name="Upload Art")
                    with page.expect_file_chooser() as chooser:
                        upload.tap()
                    with page.expect_response("**/api/artwork/upload") as response:
                        chooser.value.set_files(Path(directory, "artist.png"))
                    url = response.value.json()["image"]
                    if context == "comp":
                        expect(page.locator("#statusText")).to_contain_text("work complete")
                        self.assertEqual([job["kind"] for job in fixture.jobs], ["comp"])
                        action = json.loads(fixture.commands[-1][1]["value"])
                        self.assertEqual(action["action"], "webgui-embed-upload")
                        self.assertEqual(action["artwork"]["image"], url)
                    else:
                        expect(page.locator("#selectedFrame .selected-image")).to_have_attribute("alt", "artist.png")
                        self.assertEqual(urlsplit(page.locator("#selectedFrame .selected-image").get_attribute("src")).path, url)
                        self.assertFalse(fixture.commands)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_artist_art_uses_credited_artist_not_album_owner(self):
        from playwright.sync_api import expect

        class Credits(WorkflowFixture):
            def respond(self, request, path, query):
                if path == "/api/artists" and query.get("q"):
                    return dict(artists=[row for row in self.data[path]["artists"]
                                         if row["name"] == query["q"][0]], artist_total=2)
                if path == "/api/artist/overview" and query.get("id") == ["credit:camille"]:
                    return dict(artist={**self.artist, **self.camille, "local_candidates": [],
                                        "albums": [self.albums["a0"]]}, comp_albums=[])
                if path == "/api/search/artist":
                    identity = request.post_data_json["id"]
                    self.commands.append((path, identity))
                    name, index = ("Camille", 4) if identity == "credit:camille" else ("Prince", 5)
                    return dict(candidates=[dict(self.covers[index], name=name, kind="artist", source="Fanart")],
                                warnings=[], page_sizes=dict(artist=10, banner=10))
                return super().respond(request, path, query)

        fixture = Credits()
        fixture.artist.update(name="Prince", local_candidates=[])
        fixture.albums["a0"].update(artist_name="Prince", featured=True)
        fixture.camille = dict(id="credit:camille", name="Camille", albums=1, portrait="/fixture/4.svg")
        rows = fixture.data["/api/artists"]["artists"]
        rows[0].update(name="Prince")
        rows[1:] = [fixture.camille]
        page, _, errors = open_fixture(self.browser, (1280, 960), touch=True, workflow=fixture)
        try:
            for name, identity in [("Prince", "one"), ("Camille", "credit:camille")]:
                with page.expect_response("**/api/artists?include_total=true&q=" + name):
                    page.get_by_label("Artist Search").fill(name)
                page.locator("#artistList .library-row", has_text=name).first.tap()
                expect(page.locator("#albumGrid")).to_contain_text("Nocturne")
                page.get_by_role("button", name="Artist Art", exact=True).tap()
                page.get_by_role("button", name="Find Images", exact=True).tap()
                expect(page.locator("#candidateGrid .candidate-image-button")).to_have_accessible_name("Preview " + name)
                self.assertEqual(fixture.commands[-1], ("/api/search/artist", identity))
                page.tap("#displayBack")
            self.assertEqual(len(fixture.commands), 2)
            self.assertFalse(errors)
        finally:
            page.close()

    def test_apple_search_and_artist_stop(self):
        from playwright.sync_api import expect

        class Search(WorkflowFixture):
            def respond(self, request, path, query):
                if path == "/api/artists" and query.get("q"):
                    self.query = query["q"][0]
                    return dict(artists=self.data[path]["artists"][:1], artist_total=2419)
                return super().respond(request, path, query)

        fixture = Search()
        result = fixture.data["/api/artists"]
        result["artists"].extend(dict(id=f"extra{i}", name=f"Studio {i}", albums=1)
                                 for i in range(2419 - len(result["artists"])))
        result["artist_total"] = 2419
        # Initial catalog construction is separate from the typing path.
        page, requests, errors = open_fixture(self.browser, (430, 932), touch=True, workflow=fixture,
                                             startup_timeout=20000)
        pending = []
        try:
            search = page.get_by_label("Artist Search")
            search.tap(timeout=20000)
            # Wait for the corrected request, not a row count that could also
            # describe an intermediate result on a slower test machine.
            with page.expect_response("**/api/artists?include_total=true&q=Signal%20House"):
                page.keyboard.type("Signal Housr", delay=20)
                page.keyboard.press("Backspace")
                page.keyboard.press("e")
            expect(search).to_have_value("Signal House")
            expect(page.locator("#artistList [data-artist-id]")).to_have_count(1)
            self.assertEqual(fixture.query, "Signal House")
            self.assertLess(requests.count("/api/artists"), len("Signal House"))
            expect(search).to_be_focused()
            page.locator("#artistList .library-row", has_text="Signal House").first.tap()
            page.get_by_role("button", name="Artist Art", exact=True).tap()
            page.route("**/api/search/artist", lambda route: pending.append(route))
            with page.expect_request("**/api/search/artist"):
                page.get_by_role("button", name="Find Images", exact=True).tap()
            page.get_by_role("tab", name="Filters").tap()
            expect(page.locator("#displayStop")).to_have_text("Searching Art")
            page.locator("#displayStop").tap()
            expect(page.locator("#statusText")).to_contain_text("Processing stopped")
            expect(page.locator("#displayStop")).to_be_hidden()
            page.get_by_role("tab", name="Images").tap()
            expect(page.get_by_role("button", name="Find Images")).to_be_enabled()
            self.assertEqual(len(pending), 1)
            self.assertNotIn("/api/jobs/action", requests)
            self.assertFalse(fixture.commands)
            self.assertFalse(errors)
        finally:
            # Resolve the deliberately held transport even after browser abort.
            for route in pending:
                route.abort()
            page.close()

    def test_apple_settings_fields_follow_pane(self):
        page, _, errors = open_fixture(self.browser, (1280, 960), touch=True, workflow=WorkflowFixture())
        try:
            page.locator("#settingsButton").tap()
            fields = page.locator(".settings-fields-library > .setting-field:visible .setting-path-browse")
            fields.first.wait_for()
            for width, height in [(1280, 960), (834, 1194), (430, 932), (932, 430), (1366, 1024)]:
                page.set_viewport_size(dict(width=width, height=height))
                page.wait_for_timeout(180)
                rects = fields.evaluate_all("""buttons => buttons.map(button => {
                    const input = button.parentElement.querySelector("input").getBoundingClientRect();
                    const field = button.closest(".settings-fields");
                    return [input.left, button.getBoundingClientRect().right, field.getBoundingClientRect().right];
                })""")
                self.assertGreaterEqual(len(rects), 4)
                for left, right, edge in rects:
                    self.assertAlmostEqual(left, rects[0][0], delta=1)
                    self.assertAlmostEqual(right, rects[0][1], delta=1)
                    self.assertTrue(0 <= edge - right < 40)
                    self.assertLessEqual(edge, width)
            self.assertFalse(errors)
        finally:
            page.close()

    def test_apple_batch_transition_and_destination(self):
        from playwright.sync_api import expect

        for width, height, outcome in [(1280, 960, "stage"), (430, 932, "write"),
                                       (932, 430, "skip"), (834, 1194, "failed")]:
            with self.subTest(outcome=outcome):
                fixture = AlbumBatchFixture()
                page, _, errors = open_fixture(self.browser, (width, height), touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    page.get_by_role("button", name="Artist Albums", exact=True).tap()
                    page.locator("#candidateGrid .candidate-image-button").first.tap()
                    expect(page.locator("#previewFiles")).to_be_enabled()
                    if outcome == "write":
                        page.tap("#adjustArt")
                        expect(page.get_by_role("tab", name="Detailed")).to_have_count(0)
                        for effect in ("Vivid Color", "Gamma"):
                            page.locator(f'#effectPanel [data-effect="{effect}"]').tap()
                            page.get_by_role("slider", name=effect, exact=True).press("ArrowRight")
                        page.tap("#previewFiles")
                        expect(page.locator("#statusText")).to_contain_text("File preview ready")
                        page.tap("#writeButton")
                    elif outcome == "stage":
                        page.tap("#embedBatchButton")
                    else:
                        page.get_by_role("button", name="SKIP ALBUM", exact=True).tap()
                    expect(page.locator("#batchPortrait")).to_be_visible()
                    expect(page.locator("#batchTransition")).to_contain_text("Transit")
                    expect(page.locator("#taskEditor")).to_be_hidden()
                    expect(page.locator("#displayStop")).to_be_visible()
                    self.assertEqual(page.locator("#batchPortrait").get_attribute("src"), fixture.artist["portrait"])
                    decision = fixture.commands[-1][1]
                    self.assertEqual(decision["nonce"], "first")
                    self.assertEqual(decision["value"], "__batch_return__" if outcome in ("stage", "write") else "k")
                    if outcome == "write":
                        cover, = [body for path, body in fixture.commands if path == "/api/artwork/cover"]
                        self.assertEqual(cover["adjustments"], {"Vivid Color": 1, "Gamma": 1})
                    status = "failed" if outcome == "failed" else "done"
                    fixture.scan.update(state=status, result=dict(total=2), progress={}, error="Fixture failure")
                    expect(page.locator("#batchTransition")).to_be_hidden()
                    if outcome == "stage":
                        expect(page.locator(".queue-card.state-staged")).to_be_visible()
                        self.assertEqual(len(fixture.jobs), 2)
                        page.tap("#displayBack")
                    if outcome == "failed":
                        expect(page.locator("#statusText")).to_contain_text("Fixture failure")
                        expect(page.locator("#taskEditor")).to_be_visible()
                    else:
                        expect(page.locator("#overviewScene")).to_be_visible()
                    expect(page.locator("#embedView")).to_be_hidden()
                    self.assertFalse(any(body.get("action") == "start" for _, body in fixture.commands))
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_apple_album_review_invalidated_before_write(self):
        from playwright.sync_api import expect

        fixture = AlbumBatchFixture()
        page, _, errors = open_fixture(self.browser, (430, 932), touch=True, workflow=fixture)
        try:
            page.locator("#artistList .library-row", has_text="Signal House").first.tap()
            page.get_by_role("button", name="Artist Albums", exact=True).tap()
            page.locator("#candidateGrid .candidate-image-button").first.tap()
            page.tap("#adjustArt")
            page.locator('#effectPanel [data-effect="Gamma"]').tap()
            page.get_by_role("slider", name="Gamma", exact=True).press("ArrowRight")
            # Another operator has moved this review to its next prompt.
            fixture.scan["progress"]["prompt"]["nonce"] = "replacement"
            page.tap("#writeButton")
            expect(page.locator("#writeButton")).to_be_disabled()
            expect(page.locator("#candidateGrid")).to_be_visible()
            self.assertEqual([path for path, _ in fixture.commands], ["/api/jobs"])
            self.assertFalse(errors)
        finally:
            page.close()

    def test_overview_refresh_and_missing_album_identity(self):
        from playwright.sync_api import expect
        fixture = WorkflowFixture()
        fixture.albums["a4"].update(album_mbid="")
        page, _, errors = open_fixture(self.browser, (1280, 960), touch=True, workflow=fixture)
        self.addCleanup(page.close)
        page.locator("#artistList [data-artist-id=one]").tap()
        page.locator("#albumGrid .album-card").first.wait_for()
        positions = page.evaluate("""async () => {
            const list = document.querySelector('#artistList'), overview = document.querySelector('#taskOverview');
            const paint = () => new Promise(requestAnimationFrame);
            await paint(); await paint();
            list.scrollTop = 190;
            overview.scrollTop = 220;
            const before = [list.scrollTop, overview.scrollTop];
            renderAll();
            list.scrollTop += 65;
            await paint(); await paint();
            return [before, [list.scrollTop, overview.scrollTop]];
        }""")
        self.assertGreater(positions[0][1], 100)
        self.assertEqual(positions[1], [positions[0][0]+65, positions[0][1]])
        page.locator("#albumGrid .album-card", has_text="Transit").tap()
        expect(page.locator("#embedBatchButton")).to_be_disabled()
        expect(page.locator("#writeScope")).to_be_hidden()
        expect(page.locator("#embedBatchButton")).to_have_attribute("title", "Write the cover and stage track embedding")
        expect(page.locator("#writeButton")).to_be_enabled()
        self.assertFalse(fixture.commands)
        self.assertFalse(errors)

    def test_apple_album_group_staging_and_rating(self):
        from playwright.sync_api import expect
        for size in [(1280, 960), (393, 852)]:
            with self.subTest(size=size):
                fixture = StagingFixture()
                page, _, errors = open_fixture(self.browser, size, touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    stage = page.locator("#artistLinks #displayQueue")
                    expect(stage).to_have_text("Staging")
                    expect(page.locator("#navRight #displayQueue")).to_have_count(0)
                    before = stage.evaluate("el => getComputedStyle(el).backgroundColor")
                    def order():
                        return page.locator("#albumGrid .album-card").evaluate_all(
                            "els=>els.sort((a,b)=>getComputedStyle(a).order-getComputedStyle(b).order).map(el=>el.dataset.albumId)")
                    self.assertEqual(order(), ["a4", "a3", "a2", "a1", "a0", "a7", "a6", "a5", "mix"])
                    page.tap("#albumOrder")
                    expect(page.locator("#albumOrder")).to_contain_text("Oldest")
                    self.assertEqual(order()[-4:], ["a7", "a6", "a5", "mix"])
                    page.tap("#albumOrder")
                    page.tap("#albumOrder")
                    stars = page.locator('[data-rating-for="a4"]')
                    expect(stars).to_have_text("☆☆☆☆☆")
                    self.assertEqual(fixture.lookups, [])
                    stars.tap()
                    expect(stars).to_have_text("★★☆☆☆")
                    self.assertEqual(fixture.lookups, ["a4"])
                    page.get_by_role("button", name="4 stars").tap()
                    self.assertFalse(fixture.changes)
                    page.get_by_role("button", name="Save to Navidrome").tap()
                    expect(stars).to_have_text("★★★★☆")
                    self.assertEqual(fixture.changes, [dict(id="a4", rating=4, target="remote-a4", previous=2)])
                    self.assertFalse(fixture.commands)
                    stage.tap()
                    expect(page.locator("#embedView")).to_be_visible()
                    self.assertFalse(fixture.commands)
                    page.tap("#displayBack")
                    page.locator("#albumGrid .album-card", has_text="Transit").tap()
                    page.tap("#embedBatchButton")
                    expect(page.locator("#displayQueue")).to_have_class("has-staged")
                    self.assertNotEqual(page.locator("#displayQueue").evaluate(
                        "el => getComputedStyle(el).backgroundColor"), before)
                    page.tap("#displayQueue")
                    expect(page.locator(".queue-card.state-staged")).to_be_visible()
                    expect(page.locator("#embedView #embedAllAlbums")).to_have_count(0)
                    expect(page.locator("#startStaged")).to_be_enabled()
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_click_only_comp_rating_and_artist_art_search(self):
        from playwright.sync_api import expect
        for size, missing in [((430, 932), True), ((1280, 960), False), ((3440, 1440), True)]:
            with self.subTest(size=size):
                fixture = StagingFixture()
                fixture.artist["missing_artist_art"] = missing
                page, requests, errors = open_fixture(self.browser, size, touch=size[0] < 1500, workflow=fixture)
                try:
                    tabs = page.locator(".library-tabs button")
                    widths = [el.bounding_box()["width"] for el in tabs.all()]
                    self.assertEqual(len(widths), 3)
                    self.assertLess(max(widths)-min(widths), 1)
                    page.locator("#artistList .library-row", has_text="Signal House").first.click()
                    stars = page.locator('[data-rating-for="mix"]')
                    expect(page.locator("#statusText")).to_contain_text("Loaded Signal House")
                    expect(stars).to_have_class("album-stars no-release")
                    # Read a single live render. Status refreshes can replace both
                    # cards between locator evaluations, leaving detached styles.
                    page.wait_for_function("""() => {
                        const el = document.querySelector('[data-rating-for="mix"]');
                        const album = document.querySelector('[data-rating-for="a4"]');
                        if (!el || !album) return false;
                        const star = getComputedStyle(el), year = getComputedStyle(el.parentNode);
                        return star.color !== getComputedStyle(album).color && star.fontSize === year.fontSize
                            && star.fontFamily === year.fontFamily && year.fontWeight === '700';
                    }""")
                    page.locator("#taskOverview").hover()
                    page.mouse.wheel(0, 950)
                    self.assertFalse(fixture.lookups)
                    stars.click()
                    page.get_by_role("button", name="5 stars").click()
                    page.get_by_role("button", name="Save to Navidrome").click()
                    expect(stars).to_have_text("★★★★★")
                    self.assertEqual(fixture.lookups, ["mix"])
                    self.assertEqual(fixture.changes, [dict(id="mix", target="remote-mix", previous=0, rating=5)])
                    page.click("#artistArtEntry")
                    if missing:
                        expect(page.locator("#statusText")).to_contain_text("online candidates found")
                    else:
                        expect(page.get_by_role("button", name="Find Images")).to_be_visible()
                    self.assertEqual(requests.count("/api/search/artist"), int(missing))
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_apple_provider_reselect_and_resize(self):
        from playwright.sync_api import expect
        for size in [(1280, 960), (430, 932), (852, 393)]:
            with self.subTest(size=size):
                fixture = StagingFixture()
                page, _, errors = open_fixture(self.browser, size, touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    page.tap("#artistArtEntry")
                    page.get_by_role("tab", name="Portrait").tap()
                    page.get_by_role("button", name="Find Images").tap()
                    page.get_by_role("button", name="Preview Studio 5", exact=True).tap()
                    expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/5.svg")
                    page.get_by_label("Navidrome", exact=True).check()
                    page.get_by_role("button", name="Preview Navidrome portrait", exact=True).tap()
                    expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/4.svg")
                    expect(page.locator("#candidateGrid .candidate-card")).to_have_count(1)
                    portrait = size[0] < size[1]
                    splitter = page.locator("#candidateSplitter" if portrait else "#reviewSplitter")
                    rect = splitter.bounding_box()
                    axis = "height" if portrait else "width"
                    preview = page.locator("#liveArtwork")
                    before = preview.bounding_box()[axis]
                    x, y = rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2
                    page.mouse.move(x, y)
                    page.mouse.down()
                    page.mouse.move(x if portrait else x-30, y-30 if portrait else y, steps=4)
                    page.mouse.up()
                    self.assertLess(preview.bounding_box()[axis], before-15)
                    self.assertFalse(fixture.commands)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_use_album_checks_identity_per_compilation(self):
        from tempfile import TemporaryDirectory
        from playwright.sync_api import expect
        with TemporaryDirectory() as folder:
            fixture = PreferredAlbumFixture(Path(folder))
            page, _, errors = open_fixture(self.browser, (1280, 960), touch=True, workflow=fixture)
            try:
                page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                page.tap("#compReportButton")
                for i, album in enumerate(("mix", "mix2")):
                    title = "second compilation" if i else "03 — Signal House"
                    page.locator(".fallback-track", has_text=title).tap()
                    if i:
                        page.tap("#musicbrainzButton")
                    page.locator("#candidateGrid .candidate-image-button").first.wait_for()
                    page.tap("#musicbrainzButton")
                    original = page.locator(".musicbrainz-existing-card", has_text="Original Album")
                    if not i:
                        original.get_by_role("button", name="USE ALBUM FOR MATCHING TRACKS").tap()
                    expect(page.locator(".musicbrainz-identity-states")).to_contain_text("Recording ID · valid")
                    expect(original.get_by_role("button", name="SELECTED", exact=True)).to_be_visible()
                    expect(page.locator("#fileSizes")).to_contain_text("800 × 800")
                    self.assertEqual(fixture.prepared[-1][0]["image"], "/api/image/0")
                    self.assertEqual(fixture.prepared[-1][0]["album_id"], album)
                    checks = [cmd for path, cmd in fixture.commands if cmd.get("nonce") == album+"-local"]
                    self.assertEqual([cmd["value"] for cmd in checks], ["m"])
                    self.assertFalse(any(cmd.get("nonce") == album+"-verified" for path, cmd in fixture.commands))
                    page.tap("#writeButton")
                    expect(page.locator("#statusText")).to_contain_text("COMP track artwork work complete")
                    choice = json.loads(fixture.commands[-1][1]["value"])
                    self.assertEqual(choice["action"], "webgui-embed-existing")
                    self.assertEqual(choice["number"], i+1)
                self.assertEqual([job["kind"] for job in fixture.jobs], ["comp", "comp"])
                self.assertFalse(errors)
            finally:
                page.close()

    def test_apple_musicbrainz_automatic_thumbnail_and_matching_release(self):
        from tempfile import TemporaryDirectory
        from playwright.sync_api import expect
        class LazyRelease(ReleaseReviewFixture):
            def respond(self, request, path, query):
                if path == "/api/musicbrainz/artwork-preview":
                    self.lookups.append(request.post_data_json["release_id"])
                    return dict(image="/api/image/0", width=1400, height=1400, bytes=34000)
                return super().respond(request, path, query)

        with TemporaryDirectory() as folder:
            fixture = LazyRelease(Path(folder))
            fixture.lookups = []
            del fixture.releases[0]["artwork_preview_url"]
            page, _, errors = open_fixture(self.browser, (1280, 960), touch=True, workflow=fixture)
            try:
                page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                page.tap("#compReportButton")
                def review(title):
                    page.locator(".fallback-track", has_text=title).tap()
                    if title == "Weather Station":
                        # A finished single Track returns to Preview saved. The
                        # first MusicBrainz tap opens work for the next Track.
                        expect(page.locator(".fallback-preview-radio")).to_have_attribute("aria-pressed", "true")
                        page.tap("#musicbrainzButton")
                    page.locator("#candidateGrid .candidate-image-button").first.wait_for()
                    page.tap("#musicbrainzButton")
                    page.locator(".musicbrainz-release-row").first.wait_for()
                review("Evening Lines")
                rows = page.locator(".musicbrainz-release-row")
                rows.nth(1).tap()
                expect(page.locator("#fileSizes")).to_contain_text("Upscaled")
                rows.first.tap()
                expect(page.locator("#fileSizes")).to_contain_text("Downscaled")
                expect(page.locator("#fileSizes")).to_contain_text("800 × 800")
                self.assertEqual(urlsplit(page.locator("#selectedFrame img").get_attribute("src")).path,
                                 fixture.prepared[-1][1]["image"])
                self.assertEqual(fixture.prepared[-1][0]["image"], "/api/image/0")
                self.assertFalse(fixture.prepared[-1][1]["audio_written"])
                page.tap("#writeButton")
                expect(page.locator("#statusText")).to_contain_text("COMP track artwork work complete")
                choice = json.loads(fixture.commands[-1][1]["value"])
                self.assertEqual(choice["artwork"]["prepared_sha256"], fixture.prepared[-1][1]["sha256"])
                review("Weather Station")
                existing = page.locator(".previous-releases")
                expect(existing).to_contain_text("Evening Lines")
                expect(existing.locator(".musicbrainz-existing-card")).to_have_count(1)
                self.assertEqual(urlsplit(existing.locator("img").get_attribute("src")).path, "/api/image/0")
                existing.get_by_role("button", name="SELECT EXISTING").tap()
                expect(page.locator("#fileSizes")).to_contain_text("Downscaled")
                self.assertEqual(fixture.lookups, ["release-0"])
                existing.get_by_role("button", name="SELECT FOR FUTURE MATCHES").tap()
                expect(page.locator(".musicbrainz-release-row.selected")).to_contain_text("release-0")
                expect(page.locator("#fileSizes")).to_contain_text("Downscaled")
                self.assertEqual(fixture.prepared[-1][1]["target"]["track_key"], "1")
                self.assertEqual([job["kind"] for job in fixture.jobs], ["comp", "comp"])
                self.assertFalse(errors)
            finally:
                page.close()

    def test_apple_comp_inline_editor(self):
        from tempfile import TemporaryDirectory
        from playwright.sync_api import expect

        for width, height in [(1280, 960), (430, 932), (852, 393)]:
            with self.subTest(width=width), TemporaryDirectory() as folder:
                fixture = TrackEditorFixture(Path(folder))
                page, _, errors = open_fixture(self.browser, (width, height), touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    page.get_by_role("button", name="Comp Report", exact=True).tap()
                    page.locator(".fallback-track", has_text="Evening Lines").tap()
                    page.locator("#candidateGrid .candidate-image-button").first.wait_for()
                    page.tap("#musicbrainzButton")
                    page.get_by_role("button", name="SELECT EXISTING", exact=True).tap()
                    expect(page.locator("#fileSizes")).to_contain_text("800 × 800")
                    shortcut = page.get_by_role("button", name="Upscale", exact=True)
                    search = page.get_by_role("button", name="Search MusicBrainz", exact=True)
                    expect(shortcut).to_be_enabled()
                    self.assertLessEqual(shortcut.bounding_box()["x"], search.bounding_box()["x"])
                    expect(page.locator("#saveState")).to_have_text("(Unsaved)")
                    frame = page.locator("#selectedFrame").bounding_box()
                    self.assertAlmostEqual(frame["height"], frame["width"], delta=1)
                    page.tap("#revertArt")
                    expect(page.locator("#writeButton")).to_be_disabled()
                    page.get_by_role("button", name="SELECT EXISTING", exact=True).tap()
                    page.tap("#toggleFit")
                    expect(page.get_by_role("button", name="Drag to position")).to_have_attribute("aria-pressed", "true")
                    page.get_by_role("slider", name="Cropping").press("PageUp")
                    page.get_by_role("button", name="Right", exact=True).tap()
                    page.tap("#toggleFit")
                    page.get_by_role("tab", name="Filters", exact=True).tap()
                    for effect in ("Vivid Color", "Brightness"):
                        page.locator(f'#effectPanel [data-effect="{effect}"]').tap()
                        page.get_by_role("slider", name=effect, exact=True).press("ArrowRight")
                    page.tap("#previewFiles")
                    expect(page.locator("#statusText")).to_contain_text("Embedded Thumb Ready")
                    expect(page.locator("#fileSizes")).to_contain_text("800 × 800")
                    self.assertEqual(urlsplit(page.locator("#selectedFrame img").get_attribute("src")).path,
                                     fixture.prepared[-1][1]["image"])
                    page.get_by_role("tab", name="Images", exact=True).tap()
                    shortcut.tap()
                    expect(page.locator("#undoUpscale")).to_be_visible()
                    self.assertGreaterEqual(len(fixture.prepared), 3)
                    first, (payload, ready) = fixture.prepared[-2:]
                    self.assertTrue(payload["upscale"])
                    self.assertEqual(payload["image"], first[0]["image"])
                    self.assertNotEqual(payload["image"], fixture.artist["portrait"])
                    self.assertEqual(payload["adjustments"], {"Vivid Color": 1, "Brightness": 1})
                    self.assertEqual(ready["target"], dict(artist_id="one", album_id="mix", track_key="2"))
                    self.assertFalse(ready["audio_written"])
                    page.get_by_role("button", name="EMBED Comp", exact=True).tap()
                    expect(page.locator("#statusText")).to_contain_text("COMP track artwork work complete")
                    expect(page.locator("#saveState")).to_have_text("(Saved)")
                    expect(page.locator("#revertArt")).to_be_disabled()
                    choice = json.loads(fixture.commands[-1][1]["value"])
                    self.assertEqual(choice["action"], "webgui-embed-existing")
                    self.assertEqual(choice["number"], 1)
                    self.assertEqual(choice["artwork"]["image"], payload["image"])
                    self.assertEqual(choice["artwork"]["prepared_sha256"], ready["sha256"])
                    self.assertEqual(choice["artwork"]["prepared_id"], ready["prepared_id"])
                    self.assertEqual([job["kind"] for job in fixture.jobs], ["comp"])
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_apple_comp_musicbrainz_reflow_and_stop(self):
        from playwright.sync_api import expect

        class LocalReview(WorkflowFixture):
            def prompt(self, job, music=False):
                super().prompt(job, music)
                if music:
                    job["progress"]["prompt"]["context"].update(local_first=True, options=[])
                    job["progress"]["current"]["musicbrainz_existing"] = dict(items=[
                        dict(kind="artist-album-cover", album_ref=str(i), artist="Signal House",
                             title=title, image=f"/fixture/{i}.svg")
                        for i, title in enumerate(["Evening Lines", "Signal House · Expanded Edition"])])

            def respond(self, request, path, query):
                if path == "/api/jobs/action" and request.post_data_json["action"] == "cancel":
                    body = request.post_data_json
                    self.commands.append((path, body))
                    if body.get("kind") == "comp" or body.get("id") == self.jobs[0]["id"]:
                        self.jobs[0].update(state="cancelled", progress={})
                    return self.jobs[0]
                return super().respond(request, path, query)

        for width, height in [(1280, 960), (834, 1194), (430, 932), (852, 393)]:
            with self.subTest(width=width):
                fixture = LocalReview()
                fixture.tracks[2].pop("image")
                page, _, errors = open_fixture(self.browser, (width, height), touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    page.get_by_role("button", name="Comp Report", exact=True).tap()
                    page.locator(".fallback-track", has_text="Evening Lines").tap()
                    page.locator("#candidateGrid .candidate-image-button").first.wait_for()
                    page.locator("#musicbrainzButton").tap()
                    rows = page.locator(".musicbrainz-existing-card")
                    expect(rows).to_have_count(2)
                    expect(page.locator("#liveArtwork")).to_be_hidden()
                    self.assertGreater(rows.first.bounding_box()["width"],
                                       page.locator("#taskEditor").bounding_box()["width"] * .89)

                    def check_buttons():
                        for row in rows.all():
                            a, b = [button.bounding_box() for button in row.get_by_role("button").all()]
                            self.assertTrue(a["x"] + a["width"] <= b["x"] or a["y"] + a["height"] <= b["y"])
                            for rect in (a, b):
                                self.assertGreaterEqual(rect["height"], 44)
                                self.assertLessEqual(rect["x"] + rect["width"], width)

                    check_buttons()
                    rows.first.get_by_role("button", name="SELECT EXISTING").tap()
                    expect(rows.first.get_by_role("button", name="SELECTED")).to_be_visible()
                    expect(page.locator("#selectedFrame img")).to_be_visible()
                    if height > 600 and width >= 834:
                        splitter = page.get_by_role("separator", name="Resize Selected Artwork")
                        size = rows.first.bounding_box()["width"]
                        splitter.press("Shift+ArrowLeft")
                        self.assertGreater(rows.first.bounding_box()["width"], size + 30)
                    check_buttons()
                    rows.last.get_by_role("button", name="USE ALBUM FOR MATCHING TRACKS").tap()
                    expect(rows.last.get_by_role("button", name="CLEAR ALBUM PREFERENCE")).to_be_visible()
                    check_buttons()
                    stop = page.get_by_role("button", name="STOP PROCESS" if height > 600 and width > 700
                                           else "STOP", exact=True)
                    expect(stop).to_be_in_viewport()
                    stop.tap()
                    expect(page.locator("#statusText")).to_contain_text("Processing stopped")
                    expect(page.locator("#displayStop")).to_be_hidden()
                    self.assertEqual([j["kind"] for j in fixture.jobs], ["comp"])
                    self.assertEqual(fixture.jobs[0]["state"], "cancelled")
                    self.assertEqual(sum(body.get("action") == "cancel" and "id" in body
                                         for _, body in fixture.commands), 1)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_apple_comp_review_follows_selected_track(self):
        from playwright.sync_api import expect
        for size in ((1366, 1024), (430, 932), (852, 393)):
            with self.subTest(size=size):
                fixture = WorkflowFixture()
                page, _, errors = open_fixture(self.browser, size, touch=True, workflow=fixture)
                try:
                    page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                    page.get_by_role("button", name="Comp Report", exact=True).tap()
                    expect(page.get_by_role("button", name="LAUNCH COMP", exact=True)).to_have_count(1)
                    page.locator(".fallback-track", has_text="Evening Lines").tap()
                    page.get_by_role("button", name="Preview Nocturne", exact=True).tap()
                    expect(page.locator("#writeButton")).to_be_enabled()
                    expect(page.locator("#taskReport .fallback-launch")).to_have_text("STOP PROCESS")
                    expect(page.locator("#taskReport #searchButton")).to_be_hidden()
                    row = page.locator(".fallback-track.selected")
                    expect(row).to_contain_text("Evening Lines")
                    r, editor = row.bounding_box(), page.locator("#taskEditor").bounding_box()
                    self.assertAlmostEqual(r["y"] + r["height"], editor["y"], delta=2)
                    self.assertAlmostEqual(r["width"], editor["width"], delta=2)
                    self.assertGreaterEqual(page.locator(".fallback-track").last.bounding_box()["y"],
                                            editor["y"] + editor["height"] - 1)
                    for sel in ("#taskEditor", "#taskChoices", "#liveArtwork"):
                        self.assertNotIn(page.locator(sel).evaluate("e => getComputedStyle(e).overflowY"),
                                         ("scroll", "auto"))
                    self.assertEqual(len(fixture.commands), 1)
                    self.assertFalse(errors)
                finally:
                    page.close()

    def test_package_and_bypass_boundaries(self):
        from playwright.sync_api import expect
        fixture = WorkflowFixture()
        page, _, errors = open_fixture(self.browser, (430, 932), touch=True, workflow=fixture)
        try:
            page.locator("#artistList .library-row", has_text="Signal House").first.tap()
            page.locator("#artistArtEntry").tap()
            page.get_by_role("tab", name="Images").tap()
            page.get_by_role("button", name="Preview Nocturne", exact=True).tap()
            page.locator("[data-part=banner]").tap()
            page.get_by_role("button", name="Preview Studio banner", exact=True).tap()
            page.get_by_role("tab", name="Package", exact=True).tap()
            page.get_by_role("button", name="Themed Packaging").tap()
            page.get_by_role("button", name="WRITE Artist Art").tap()
            expect(page.locator("#statusText")).to_contain_text("Written")
            self.assertEqual([item["kind"] for item in fixture.commands[0][1]["components"]],
                             ["artist", "banner"])
            expect(page.locator("#overviewScene")).to_be_visible()
            page.locator("#albumGrid .album-card", has_text="Beacon").tap()
            expect(page.locator("#taskEditor")).to_be_visible()
            expect(page.get_by_role("button", name="BYPASS", exact=True)).to_have_count(0)
            expect(page.locator("#artInfo")).to_be_hidden()
            self.assertEqual(len(fixture.commands), 1)
            self.assertFalse(errors)
        finally:
            page.close()

    def test_apple_sources_and_drafts(self):
        from tempfile import TemporaryDirectory
        from playwright.sync_api import expect

        with TemporaryDirectory() as directory:
            fixture = OutputFixture(Path(directory))
            page, requests, errors = open_fixture(self.browser, (1194, 834), touch=True, workflow=fixture)
            try:
                def tap(label, role="button"):
                    page.get_by_role(role, name=label, exact=True).filter(visible=True).first.tap()

                page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                tap("Artist Art")
                expect(page.get_by_role("tab", name="Package")).to_have_attribute("aria-selected", "true")
                tap("Images", "tab")
                page.locator("#searchButton").tap()
                tap("Show More Portraits")
                tap("Preview Studio 6")
                page.locator("#mediaFilterToggle").tap()
                page.get_by_label("Candidate Search").fill("Studio 6")
                tap("Done")
                expect(page.locator(".candidate-image-button:visible")).to_have_count(1)
                page.locator("#mediaFilterToggle").tap()
                page.get_by_label("Candidate Search").fill("")
                tap("Done")
                page.locator("#componentChoice button[data-component=banner]").tap()
                with page.expect_file_chooser() as chooser:
                    tap("Upload Art")
                chooser.value.set_files(dict(name="Wide.png", mimeType="image/png",
                                             buffer=fixture.original["/api/image/p.banner"]))
                expect(page.get_by_role("button", name="Preview Wide.png", exact=True)).to_be_visible()
                tap("Filters", "tab")
                tap("Vivid Color")
                page.get_by_role("slider", name="Vivid Color").press("ArrowRight")
                tap("Soft/Sharper")
                page.get_by_role("slider", name="Soft/Sharper").press("ArrowRight")
                tap("Portrait", "tab")
                expect(page.locator(".effect-rail .applied")).to_have_count(2)
                tap("Images", "tab")
                tap("Preview Nocturne")
                tap("Filters", "tab")
                expect(page.locator(".effect-rail .applied")).to_have_count(0)
                tap("Images", "tab")
                tap("Preview Studio 6")
                tap("Filters", "tab")
                expect(page.locator(".effect-rail .applied")).to_have_count(2)
                page.locator("#settingsButton").tap()
                page.locator("#closeDialog").tap()
                tap("Banner", "tab")
                expect(page.locator(".effect-rail .applied")).to_have_count(2)
                tap("Package", "tab")
                tap("Preview Files")
                expect(page.locator("#statusText")).to_contain_text("File preview ready")
                expect(page.locator("#workspaceDialog")).not_to_be_visible()
                expect(page.locator(".effect-rail .applied")).to_have_count(2)
                self.assertEqual(requests.count("/api/search/artist"), 1)
                self.assertEqual(requests.count("/api/artwork/upload"), 1)
                self.assertFalse(fixture.commands)
                self.assertFalse(errors)
            finally:
                page.close()

    def test_apple_banner_fit_survives_both_filter_sections(self):
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from PIL import Image
        from playwright.sync_api import expect

        with TemporaryDirectory() as directory:
            fixture = OutputFixture(Path(directory))
            page, _, errors = open_fixture(self.browser, (1194, 834), touch=True, workflow=fixture)
            try:
                page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                page.get_by_role("button", name="Artist Art", exact=True).tap()
                page.get_by_role("tab", name="Banner").tap()
                page.get_by_role("button", name="Art Fitment").tap()
                page.get_by_role("slider", name="Zoom").press("ArrowRight")
                page.get_by_role("button", name="Left", exact=True).tap()
                page.get_by_role("button", name="Down", exact=True).tap()
                preview = page.locator("#selectedFrame .selected-image")
                page.get_by_role("button", name="Art Fitment").tap()
                page.get_by_role("tab", name="Filters").tap()
                fit = dict(zoom=1.07, x=-2, y=2)
                adjustments = {}
                for label in ("Vivid Color", "Brightness"):
                    page.get_by_role("button", name=label, exact=True).tap()
                    slider = page.get_by_role("slider", name=label, exact=True)
                    # A fit-only response can still be in flight when the
                    # operator starts adjusting the first filter.
                    with page.expect_response(lambda response: response.url.endswith("/api/preview/render")
                                              and label in response.request.post_data_json["adjustments"]) as reply:
                        slider.press("PageUp")
                    adjustments[label] = 20
                    expected = reply.value.json()["image"]
                    payload = reply.value.request.post_data_json
                    self.assertEqual(payload["fit"], fit)
                    self.assertEqual(payload["adjustments"], adjustments)
                    page.wait_for_function("""src => [...document.querySelectorAll(
                        '#selectedFrame .selected-image, #effectPanel img.effect-banner'
                    )].every(img => img.complete && img.naturalWidth && new URL(img.src).pathname === src)""",
                                           arg=expected, timeout=5000)
                    expect(preview).to_be_in_viewport()
                    expect(page.locator("#fileSizes")).to_contain_text("1.07× · X -2% · Y 2%")
                    self.assertEqual(preview.evaluate("img => getComputedStyle(img).transform"), "none")
                page.get_by_role("button", name="Preview Files").tap()
                expect(page.locator("#statusText")).to_contain_text("File preview ready")
                expect(page.locator("#workspaceDialog")).not_to_be_visible()
                expected = urlsplit(preview.get_attribute("src")).path
                self.assertFalse(fixture.commands)
                page.get_by_role("button", name="WRITE Artist Art").tap()
                expect(page.locator("#statusText")).to_contain_text("Written")
                expect(page.locator("#overviewScene")).to_be_in_viewport()
                expect(page.locator("#artistName")).to_have_text("Signal House")
                # Reopening must still use the original source for cumulative edits.
                page.get_by_role("button", name="Artist Art", exact=True).tap()
                expect(page.get_by_role("tab", name="Banner")).to_have_attribute("aria-selected", "true")
                expect(page.locator("#fileSizes")).to_contain_text("1.07× · X -2% · Y 2%")
                row, = fixture.commands[-1][1]["components"]
                self.assertEqual(row["fit"], fit)
                self.assertEqual(row["adjustments"], adjustments)
                with Image.open(BytesIO(fixture.images[expected])) as live, Image.open(Path(directory, "banner.png")) as saved:
                    self.assertEqual(live.size, saved.size)
                    self.assertEqual(live.convert("RGBA").tobytes(), saved.convert("RGBA").tobytes())
                self.assertFalse(errors)
            finally:
                page.close()

    def test_cumulative_artist_output(self):
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from PIL import Image, ImageChops
        from playwright.sync_api import expect

        def rgb(source):
            with Image.open(BytesIO(source) if isinstance(source, bytes) else source) as picture:
                return picture.convert("RGBA")

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture = OutputFixture(folder)
            page, _, errors = open_fixture(self.browser, (430, 932), touch=True, workflow=fixture)
            proof = os.getenv("SPLINED_DISPLAY_EVIDENCE")
            trace = []

            def capture(name):
                if not proof:
                    return
                dest = Path(proof, "output")
                dest.mkdir(exist_ok=True, parents=True)
                page.wait_for_timeout(370)
                page.screenshot(path=dest / (name + ".png"))
                (dest / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf8")

            def tap(label, role="button"):
                page.get_by_role(role, name=label, exact=True).filter(visible=True).first.tap()
                trace.append(label)

            def set_effect(label, value):
                tap(label)
                slider = page.get_by_role("slider", name=label, exact=True)
                # Native range keys, including the browser's ten-percent PageUp step.
                slider.press("Home")
                for _ in range((100 + value) // 20):
                    slider.press("PageUp")
                for _ in range((100 + value) % 20):
                    slider.press("ArrowRight")
                expect(slider).to_have_value(str(value))
                trace.append({label: value})

            def save():
                count = len(fixture.commands)
                tap("WRITE Artist Art")
                expect(page.locator("#statusText")).to_contain_text("Written")
                self.assertEqual(len(fixture.commands), count + 1)
                expect(page.locator("#overviewScene")).to_be_visible()
                tap("Artist Art")
                return fixture.commands[-1][1]["components"]

            def visible_preview(expected):
                # Read the decoded server rendition actually displayed, including after Back.
                preview = page.locator("#selectedFrame .selected-image")
                for _ in range(50):
                    page.wait_for_timeout(90)
                    url = preview.get_attribute("src")
                    data = fixture.images.get(urlsplit(url).path)
                    if (data and rgb(data).tobytes() == expected.tobytes()
                            and preview.evaluate("img => img.complete && img.naturalWidth && getComputedStyle(img).filter === 'none'")):
                        trace.append("Live preview agrees with saved pixels")
                        return
                self.fail("The visible preview did not settle to the written image")

            def verify(row):
                raw = dict(row)
                kind = raw["kind"]
                expected = fixture.service.preview(raw, publish=False)
                actual = rgb(folder / (kind + ".png"))
                self.assertEqual(actual.size, (expected["width"], expected["height"]))
                self.assertEqual(actual.tobytes(), rgb(expected["_body"]).tobytes())
                corners = [actual.getpixel((x, y)) for x in (0, actual.width-1) for y in (0, actual.height-1)]
                trace.append(dict(kind=kind, size=actual.size, corners=corners, adjustments=row["adjustments"],
                                  fit=row["fit"], upscale=row["upscale"], decoded="exact"))
                if proof:
                    dest = Path(proof, "output")
                    dest.mkdir(exist_ok=True, parents=True)
                    (dest / f"{len(fixture.commands)}-{kind}.png").write_bytes((folder / (kind + ".png")).read_bytes())
                return actual

            try:
                page.locator("#artistList .library-row", has_text="Signal House").first.tap()
                tap("Artist Art")
                tap("Filters", "tab")
                set_effect("Soft/Sharper", 65)
                first, = save()
                sharp = verify(first)
                capture("01-sharp")
                set_effect("Vivid Color", 75)
                second, = save()
                self.assertEqual(second["image"], first["image"])
                self.assertEqual(second["adjustments"], {"Soft/Sharper": 65, "Vivid Color": 75})
                combined = verify(second)
                visible_preview(combined)
                vivid = fixture.service.preview(dict(second, adjustments={"Vivid Color": 75}), publish=False)
                original = fixture.original["/api/image/p.artist"]
                for alternative in (rgb(original), sharp, rgb(vivid["_body"])):
                    self.assertIsNotNone(ImageChops.difference(combined.convert("RGB"),
                                                              alternative.convert("RGB")).getbbox())
                if proof:
                    (dest := Path(proof, "output")).mkdir(exist_ok=True, parents=True)
                    (dest / "original.png").write_bytes(original)
                    (dest / "vivid.png").write_bytes(vivid["_body"])
                capture("02-combined")
                tap("Back")
                tap("Artist Art")
                tap("Filters", "tab")
                page.set_viewport_size(dict(width=932, height=430))
                visible_preview(combined)
                tap("Soft/Sharper")
                expect(page.get_by_role("slider", name="Soft/Sharper")).to_have_value("65")
                page.get_by_role("slider", name="Soft/Sharper").press("ArrowLeft")
                tap("Vivid Color")
                expect(page.get_by_role("slider", name="Vivid Color")).to_have_value("75")
                expect(page.locator('[data-effect="Soft/Sharper"] b')).to_have_text("+64")
                capture("03-independent")
                tap("Reset Vivid Color")
                expect(page.locator('[data-effect="Soft/Sharper"] b')).to_have_text("+64")
                tap("Revert Art")
                expect(page.locator('[data-effect="Soft/Sharper"] b')).to_have_text("+65")
                expect(page.locator('[data-effect="Vivid Color"] b')).to_have_text("+75")
                tap("Package", "tab")
                expect(page.locator('[data-effect="Vivid Color"] b')).to_have_text("Mixed")
                tap("Art Fitment")
                page.locator("#fitControls button[data-component=artist]").tap()
                tap("Right")
                page.locator("#fitControls button[data-component=banner]").tap()
                tap("Left")
                tap("Art Fitment")
                tap("Filters", "tab")
                expect(page.get_by_role("tab", name="Detailed")).to_have_count(0)
                expect(page.locator("#effectPanel .effect-group")).to_have_count(2)
                set_effect("Brightness", 20)
                tap("Clear all Filters for artist and banner")
                self.assertFalse(page.locator('[data-group="filters"] .effect-rail .applied').count())
                expect(page.locator('[data-effect="Brightness"] b')).to_have_text("+20")
                set_effect("Clarity", 20)
                set_effect("Vivid Color", 40)
                fixture.fail_next = True
                tap("WRITE Artist Art")
                expect(page.locator("#statusText")).to_contain_text("rejected")
                expect(page.locator('[data-effect="Clarity"] b')).to_have_text("+20")
                capture("04-rejected")
                pair = save()
                self.assertEqual([r["kind"] for r in pair], ["artist", "banner"])
                self.assertEqual([r["fit"]["x"] for r in pair], [2, -2])
                for row in pair:
                    self.assertEqual(row["adjustments"], {"Clarity": 20, "Vivid Color": 40, "Brightness": 20})
                    verify(row)
                capture("05-package")
                tap("Apply Upscale")
                expect(page.locator("#statusText")).to_contain_text("Upscale", timeout=18000)
                enlarged = save()
                for row in enlarged:
                    self.assertTrue(row["upscale"])
                    self.assertGreater(verify(row).width, 160 if row["kind"] == "artist" else 350)
                self.assertEqual({p.name for p in folder.iterdir()}, {"artist.png", "banner.png"})
                capture("06-upscale")
                self.assertFalse(errors)
            finally:
                page.close()

    def test_task_paths(self):
        # Every path starts in a new context. Only user-facing actions drive the app.
        from playwright.sync_api import expect
        sizes = [(393, 852), (852, 393), (430, 932), (932, 430), (834, 1194), (1194, 834), (1024, 1366), (1366, 1024)]
        evidence = os.getenv("SPLINED_DISPLAY_EVIDENCE")
        for width, height in sizes:
            if os.getenv("SPLINED_TEST_WIDTH") not in (None, "", str(width)):
                continue
            for path in ("artist-art", "cover", "queue", "artist-comp", "fallback", "history", "return"):
                with self.subTest(width=width, height=height, path=path):
                    fixture = WorkflowFixture()
                    page, requests, errors = open_fixture(self.browser, (width, height), touch=True, workflow=fixture)
                    steps = []
                    folder = Path(evidence, f"{width}x{height}", path) if evidence else None
                    if folder:
                        folder.mkdir(parents=True, exist_ok=True)

                    def shot(label, tap=False):
                        steps.append(dict(label=label, tap=tap, viewport=page.viewport_size))
                        if folder:
                            page.wait_for_timeout(180)
                            page.screenshot(path=folder / f"{len(steps):02}.png")
                            (folder / "steps.json").write_text(json.dumps(steps), encoding="utf8")

                    def tap(selector, label, text=None, ready=None):
                        ctl = page.locator(selector)
                        if text:
                            ctl = ctl.filter(has_text=text)
                        ctl = ctl.filter(visible=True)
                        if not ctl.count():
                            ctl = page.locator(selector)
                            if text:
                                ctl = ctl.filter(has_text=text)
                        target = ctl.first
                        expect(target).to_be_visible(timeout=3800)
                        expect(target).to_be_enabled(timeout=3800)
                        self.assertTrue(target.inner_text().strip() or target.get_attribute("aria-label"))
                        target.tap()
                        if ready:
                            page.locator(ready).first.wait_for(state="visible")
                        shot(label, True)

                    def visible(selector):
                        # Check actual screen intersection and occlusion, including nested scrollers.
                        page.wait_for_function("""selector => {
                            const el = document.querySelector(selector);
                            if (!el) return false;
                            const b = el.getBoundingClientRect();
                            const top = document.elementFromPoint(b.x + b.width/2, b.y + b.height/2);
                            return b.width > 12 && b.height > 12 && top && (el.contains(top) || top.contains(el));
                        }""", arg=selector)

                    def library():
                        if not page.locator("#artistList").is_visible():
                            tap("#displayLibrary" if page.locator("#displayLibrary").is_visible() else "#displayBack",
                                "Library", ready="#artistList")

                    def overview():
                        library()
                        tap("#artistList .library-row", "Signal House", "Signal House", "#artistActions")
                        expect(page.locator("#artistName")).to_have_text("Signal House")

                    def album():
                        tap("#albumGrid .album-card", "Beacon", "Beacon", "#candidateGrid .candidate-image-button")
                        expect(page.locator("#taskTitle")).to_have_text("Beacon")
                        expect(page.locator("#editorByline")).to_contain_text("Signal House")

                    def candidate():
                        tap('.candidate-image-button[aria-label="Preview Nocturne"]', "Preview Nocturne",
                            ready='#selectedFrame img[src="/fixture/0.svg"]')
                        visible("#selectedFrame img")
                        visible("#writeButton")

                    try:
                        page.wait_for_timeout(170)
                        shot("Fresh launch")
                        if path != "history" and path != "fallback":
                            overview()
                        if path in ("artist-art", "return"):
                            tap("#artistArtEntry", "Artist Art", ready="[data-part=banner]")
                            tap("[data-part=banner]", "Banner")
                            tap("[data-tool=images]", "Images")
                            tap('.candidate-image-button[aria-label="Preview Studio banner"]', "Preview Studio banner",
                                ready='#selectedFrame img[src="/fixture/studio.svg"]')
                            tap("#toggleFit", "Art Fitment", ready="#fitControls .position-controls")
                            tap("#fitControls .position-controls button", "Right", "Right")
                            visible("#selectedFrame img")
                            visible("#writeButton")
                            if path == "artist-art":
                                tap("#writeButton", "WRITE Artist Art", "WRITE Artist Art", '#statusText:has-text("Written")')
                                self.assertEqual(len(fixture.commands), 1)
                                endpoint, request = fixture.commands[0]
                                self.assertEqual(endpoint, "/api/artwork/artist")
                                self.assertEqual(request["artist_id"], "one")
                                self.assertEqual([c["kind"] for c in request["components"]], ["banner"])
                                self.assertEqual(request["components"][0]["fit"]["x"], 2)
                            else:
                                slider = page.get_by_role("slider", name="Zoom", exact=True)
                                slider.tap()
                                slider.press("PageUp")
                                shot("Banner zoom", True)
                                zoom = slider.input_value()
                                self.assertNotEqual(zoom, "0")
                                page.set_viewport_size(dict(width=height, height=width))
                                page.wait_for_timeout(220)
                                shot("Rotate")
                                page.set_viewport_size(dict(width=740, height=800))
                                page.wait_for_timeout(220)
                                shot("Reduced window")
                                tap("#toggleFit", "Close Art Fitment")
                                tap("#mediaFilterToggle", "Candidate Filter", ready="#candidateSearch")
                                page.get_by_label("Candidate Search").tap()
                                page.get_by_label("Candidate Search").fill("Studio")
                                shot("Search for Studio", True)
                                page.set_viewport_size(dict(width=740, height=415))
                                page.wait_for_timeout(220)
                                visible("#filterDone")
                                shot("Focused search with reduced keyboard viewport")
                                tap("#filterDone", "Done")
                                page.set_viewport_size(dict(width=width, height=height))
                                page.wait_for_timeout(220)
                                tap("#toggleFit", "Art Fitment")
                                tap("#displayQueue", "Queue", ready="#embedQueue")
                                tap("#displayBack", "Back to Artist Art", ready="[data-part=banner]")
                                expect(slider).to_have_value(zoom)
                                visible("#selectedFrame img")
                                expect(page.locator("[data-part=banner]")).to_have_attribute("aria-selected", "true")
                                self.assertFalse(fixture.commands)
                        elif path in ("cover", "queue"):
                            album()
                            candidate()
                            if path == "cover":
                                tap("#compareCovers", "Compare")
                                tap(".compare-marker[aria-label='Compare Nocturne']", "Mark Nocturne for comparison")
                                tap(".compare-marker[aria-label='Compare Weather Station']", "Mark Weather Station")
                                tap("#previewFiles", "Compare Files", ready="#workspaceDialog[open]")
                                expect(page.locator("#dialogBody")).to_contain_text("Weather Station")
                                tap("#closeDialog", "Close comparison")
                                expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/0.svg")
                                tap("#writeButton", "WRITE Cover", "WRITE Cover", '#statusText:has-text("Cover written")')
                                expect(page.locator("#overviewScene")).to_be_visible()
                                self.assertEqual([p for p, _ in fixture.commands], ["/api/artwork/cover"])
                                self.assertEqual(fixture.commands[0][1]["image"], "/fixture/0.svg")
                            else:
                                tap("#embedBatchButton", "EMBED Batch", ready='#statusText:has-text("album staged")')
                                self.assertEqual([j["state"] for j in fixture.jobs], ["staged"])
                                snapshot = json.dumps(fixture.jobs[0]["payload"], sort_keys=True)
                                expect(page.locator("#overviewScene")).to_be_visible()
                                expect(page.locator("#artistName")).to_have_text("Signal House")
                                album()
                                tap("#adjustArt", "Adjust")
                                tap('[data-effect="Vivid Color"]', "Vivid Color")
                                slider = page.get_by_role("slider", name="Vivid Color", exact=True)
                                slider.press("ArrowRight")
                                expect(slider).to_have_value("1")
                                shot("Change preview after staging")
                                self.assertEqual(json.dumps(fixture.jobs[0]["payload"], sort_keys=True), snapshot)
                                self.assertEqual(fixture.jobs[0]["payload"]["image"], "/fixture/0.svg")
                                self.assertEqual(fixture.jobs[0]["state"], "staged")
                                tap("#displayQueue", "Queue", ready=".queue-card.state-staged")
                                tap("#startStaged", "Start All Staged Albums", ready=".queue-card.state-running")
                                self.assertEqual([p for p, _ in fixture.commands], ["/api/jobs", "/api/jobs/action"])
                                self.assertEqual(fixture.commands[1][1]["action"], "start")
                                self.assertEqual([j["kind"] for j in fixture.jobs], ["embed-album"])
                        elif path in ("artist-comp", "fallback"):
                            if path == "fallback":
                                library()
                                tap("#fallbackTab", "Fallback", ready="#artistList .album-row")
                                tap("#artistList .album-row", "Night Signals", "Night Signals", ".fallback-track")
                                expect(page.locator("#reportScope")).to_contain_text("Full Album")
                            else:
                                tap("#compReportButton", "Comp Report", ready=".fallback-track")
                                expect(page.locator("#reportScope")).to_contain_text("Signal House")
                            tap("#fallbackReport .fallback-track", "Track 03 · Evening Lines", "Evening Lines",
                                "#candidateGrid .candidate-image-button")
                            payload = fixture.jobs[0]["payload"]
                            self.assertEqual(payload["track_keys"], ["2"])
                            self.assertEqual(payload.get("artist_id"), None if path == "fallback" else "one")
                            if path == "fallback":
                                tap("#musicbrainzButton", "MusicBrainz", ready=".musicbrainz-release-row")
                                tap(".musicbrainz-release-row", "Review release match", "Evening Lines")
                                expect(page.locator("#musicbrainzReview")).to_contain_text("100% match")
                                tap("#displayBack", "Back to Candidates", ready="#candidateGrid .candidate-image-button")
                                candidate()
                                expect(page.locator("#reportScope")).to_contain_text("Night Signals")
                                self.assertEqual([b.get("value") for _, b in fixture.commands[1:]], ["m", "__manual_candidates__"])
                            else:
                                candidate()
                                tap("#writeButton", "EMBED Comp", "EMBED Comp", '#statusText:has-text("work complete")')
                                self.assertEqual(len(fixture.commands), 2)
                                self.assertEqual(json.loads(fixture.commands[1][1]["value"])["action"], "webgui-embed-track")
                                expect(page.locator("#reportScope")).to_contain_text("Signal House")
                            self.assertEqual([j["kind"] for j in fixture.jobs], ["comp"])
                            expect(page.locator(".fallback-track.selected")).to_contain_text("Evening Lines")
                            expect(page.locator("#taskTitle")).to_contain_text("Evening Lines")
                            self.assertFalse(page.locator("#embedBatchButton").is_visible())
                        else:
                            library()
                            tap("#mediaFilterToggle", "Media Filter", ready="#filterDone")
                            tap("#mediaActions button", "Disregard", "Disregard")
                            tap(".media-status", "Exclude errors", "Any Artist")
                            tap("#mediaFilterLock", "Lock Media Filter")
                            tap("#filterDone", "Done")
                            overview()
                            album()
                            tap("#displayBack", "Back to Artist", ready="#artistActions")
                            if page.locator("#artistList").is_visible():
                                tap("#displayLibrary", "Collapse Library")
                            library()
                            tap("#mediaFilterToggle", "Check selected scope and counts")
                            counts = page.locator("#mediaStatusChips").inner_text()
                            expect(page.locator("#mediaScope")).to_contain_text("Signal House")
                            tap("#filterDone", "Done")
                            second = page.locator("#artistList .library-row").filter(has_text="Studio Ensemble 16")
                            second.scroll_into_view_if_needed()
                            page.wait_for_timeout(160)
                            listing = page.locator("#artistList")
                            scroll = listing.evaluate("list => list.scrollTop")
                            self.assertGreater(scroll, 0)
                            shot("Scrolled File-List")
                            tap("#artistList .library-row", "Studio Ensemble 16", "Studio Ensemble 16",
                                '#artistName:has-text("Studio Ensemble 16")')
                            tap("#displayBack", "Back to prior Library", ready="#artistList")
                            page.wait_for_timeout(250)
                            self.assertAlmostEqual(listing.evaluate("list => list.scrollTop"), scroll, delta=3)
                            tap("#mediaFilterToggle", "Restored selection and counts")
                            # Library stays anchored to the last selected Artist.
                            expect(page.locator("#mediaScope")).to_contain_text("Studio Ensemble 16")
                            expect(page.locator("#mediaFilterLock")).to_have_attribute("aria-pressed", "true")
                            self.assertTrue(counts)
                            expect(page.locator('#mediaStatusChips .media-status[aria-pressed=false]').filter(has_text="Any Artist").first).to_be_disabled()
                            self.assertFalse(fixture.commands)
                        self.assertFalse(errors)
                        self.assertTrue(page.evaluate("""() => {
                            const ids = Array.from(document.querySelectorAll('[id]'), e => e.id);
                            return ids.length === new Set(ids).size && document.documentElement.scrollWidth <= innerWidth;
                        }"""))
                    finally:
                        page.close()

    def test_automatic_rotation_and_reduced_windows(self):
        page, requests, errors = open_fixture(self.browser, (1024, 1366), touch=True)
        page.tap("#artistList [data-artist-id=one]")
        page.locator(".album-card").first.wait_for()
        page.wait_for_function("state.artistMetadata?.overview_retry_seconds === 0")
        cases = {
            "ipad13": [(1024, 1366), (1366, 1024), (1032, 1376), (1376, 1032)],
            "ipad11": [(834, 1194), (1194, 834), (834, 1210), (1210, 834), (744, 880), (640, 920)],
            "pro": [(393, 852), (852, 393), (375, 740)],
            "phone": [(428, 926), (926, 428), (430, 932), (932, 430), (440, 956), (956, 440)],
        }
        page.evaluate("""() => {
            window.originalCard = document.querySelector('.album-card');
            window.originalArtist = state.artist;
            window.originalCandidates = state.candidates;
        }""")
        for profile, sizes in cases.items():
            for width, height in sizes:
                with self.subTest(profile=profile, width=width, height=height):
                    page.set_viewport_size(dict(width=width, height=height))
                    page.wait_for_function("""([id,orientation]) => {
                        const {profile, orientation: actual} = document.documentElement.dataset;
                        return profile === id && actual === orientation;
                    }""", arg=[profile, "landscape" if width > height else "portrait"])
                    self.assertTrue(page.evaluate("""() => {
                        const box = document.querySelector('.workspace').getBoundingClientRect();
                        return box.height > 140 && box.bottom <= innerHeight + 1 &&
                            document.documentElement.scrollWidth <= innerWidth &&
                            originalCard === document.querySelector('.album-card') &&
                            originalArtist === state.artist && originalCandidates === state.candidates;
                    }"""))
                    self.assertTrue(page.locator("#processingPhase").is_visible())
        self.assertEqual(requests.count("/api/artists"), 1)
        self.assertEqual(requests.count("/api/artist/overview"), 1)
        self.assertFalse(errors)
        page.close()

    def test_local_display_changes(self):
        page, requests, errors = open_fixture(self.browser, DESKTOP[0], init="""
            localStorage.setItem('splined.browser-preview.theme', 'chalk');
            localStorage.setItem('splined.browser-preview.layout',
                JSON.stringify({library:270,review:395,candidates:234}));
        """)
        page.click("#settingsButton")
        title = page.locator(".settings-content-header h3")
        self.assertEqual(title.inner_text(), "Library & Files")
        page.locator(".settings-content input:not([type=hidden])").first.evaluate(
            "input => {window.originalInput = input; input.value = 'draft'}")
        page.click(".display-selected")
        key = "splined.browser-preview.display.v1"

        def apply(profile, orientation=None, density=None):
            page.check(f'input[name=display-profile][value={profile}]')
            if orientation:
                page.check(f'input[name=display-orientation][value={orientation}]')
            if density:
                page.check(f'input[name=display-density][value={density}]')
            page.click(".display-actions .active")

        apply("ipad13", "portrait", "compact")
        self.assertEqual(page.locator("html").get_attribute("data-layout"), "drawer")
        apply("phone", "landscape", "comfortable")
        self.assertEqual(page.locator("html").get_attribute("data-layout"), "single")
        record = page.evaluate("key => JSON.parse(localStorage.getItem(key))", key)
        self.assertEqual(record["layouts"]["ipad13"]["density"], "compact")
        self.assertEqual(record["layouts"]["phone"]["orientation"], "landscape")
        apply("pro", "portrait", "compact")
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "pro")
        apply("desktop")
        self.assertEqual(page.locator(".library").bounding_box()["width"], 270)
        self.assertEqual(page.locator("html").get_attribute("data-layout"), "wide")
        self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('splined.browser-preview.layout')).candidates"), 234)
        page.locator(".settings-nav button", has_text="Library & Files").first.click()
        self.assertEqual(title.inner_text(), "Library & Files")
        self.assertTrue(page.evaluate("originalInput.isConnected && originalInput.value === 'draft'"))
        page.click(".display-selected")
        self.assertEqual(requests.count("/api/artists"), 1)
        page.click(".display-actions button:first-child")
        self.assertIsNone(page.evaluate("key => localStorage.getItem(key)", key))
        self.assertEqual(page.evaluate("localStorage.getItem('splined.browser-preview.theme')"), "chalk")
        self.assertEqual(page.evaluate("JSON.parse(localStorage.getItem('splined.browser-preview.layout')).review"), 395)
        apply("phone")
        page.wait_for_function("!jobsPolling")
        page.reload()
        page.wait_for_selector("#artistList")
        page.wait_for_function("state.jobs.length === 3 && !jobsPolling")
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "phone")
        page.click("#settingsButton")
        page.click(".display-selected")
        page.get_by_label("Remember profile on this device").uncheck()
        apply("ipad11")
        self.assertIsNone(page.evaluate("key => localStorage.getItem(key)", key))
        page.wait_for_function("!jobsPolling")
        page.reload()
        page.wait_for_selector("#settingsButton")
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "desktop")
        self.assertFalse(errors)
        page.close()

    def test_denied_and_malformed_storage(self):
        for init in ["Object.defineProperty(window,'localStorage',{get(){throw new Error('denied')}})",
                     "localStorage.setItem('splined.browser-preview.display.v1','{malformed')"]:
            page, _, errors = open_fixture(self.browser, (834, 1194), touch=True, init=init)
            self.assertEqual(page.locator("html").get_attribute("data-profile"), "ipad11")
            page.click("#settingsButton")
            page.click(".display-selected")
            page.check("input[value=phone]")
            page.click(".display-actions .active")
            self.assertEqual(page.locator("html").get_attribute("data-profile"), "phone")
            self.assertFalse(errors)
            page.close()

    def test_tablet_splitters_and_keyboard(self):
        page, _, errors = open_fixture(self.browser, (1366, 1024), touch=True)
        library = page.locator(".library")
        start = library.bounding_box()["width"]
        page.press("#librarySplitter", "ArrowRight")
        self.assertGreater(library.bounding_box()["width"], start)
        page.tap("#artistList [data-artist-id=one]")
        page.get_by_text("Beacon", exact=True).filter(visible=True).last.tap()
        page.wait_for_selector("#reviewSplitter")
        preview = page.locator("#taskChoices").bounding_box()["width"]
        page.press("#reviewSplitter", "ArrowLeft")
        self.assertGreater(page.locator("#taskChoices").bounding_box()["width"], preview)
        self.assertIsNone(page.evaluate("localStorage.getItem('splined.browser-preview.layout')"))
        page.tap("#displayLibrary")
        self.assertFalse(library.is_visible())
        page.tap("#displayLibrary")
        page.focus("#artistSearch")
        page.set_viewport_size({"width": 1366, "height": 490})
        page.wait_for_timeout(150)
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "ipad13")
        page.set_viewport_size({"width": 1366, "height": 1024})
        page.reload()
        page.wait_for_function("document.querySelector('.library').offsetWidth > 278")
        self.assertFalse(errors)
        page.close()

    def test_touch_navigation_and_fit(self):
        page, requests, errors = open_fixture(self.browser, (430, 932), touch=True)
        page.locator("#artistList [data-artist-id=one]").tap()
        page.locator("#artistArtEntry").tap()
        page.locator("[data-part=artist]").tap()
        page.get_by_role("tab", name="Images").tap()
        page.get_by_role("button", name="Preview Nocturne", exact=True).tap()
        page.tap("#toggleFit")
        page.tap("#fitControls .position-controls button:nth-child(2)")
        page.locator("[aria-label=Zoom]").first.press("ArrowRight")
        fit = page.evaluate("state.fit.artist")
        self.assertEqual(fit["x"], 2)
        self.assertGreater(fit["zoom"], 1)
        page.tap("#displayQueue")
        self.assertEqual(page.locator(".queue-card").count(), 3)
        page.tap("#displayBack")
        self.assertEqual(page.evaluate("state.workspace"), "enhance")
        page.set_viewport_size(dict(width=932, height=430))
        page.wait_for_function("document.documentElement.dataset.orientation === 'landscape'")
        self.assertEqual(page.evaluate("state.fit.artist"), fit)
        self.assertEqual(page.evaluate("state.selectedPortrait.id"), "c0")
        page.tap("#displayLibrary")
        self.assertTrue(page.locator("#artistList").is_visible())
        self.assertNotIn("/api/jobs/action", requests)
        self.assertFalse(errors)
        page.close()

    def test_theme_choices_follow_system_and_release_palettes(self):
        page, requests, errors = open_fixture(self.browser, DESKTOP[-1])
        self.addCleanup(page.close)
        html = page.locator("html")
        choices = ["Default", "System", "Dark", "Light", "Custom"]
        self.assertEqual(page.locator("#quickTheme option").all_text_contents(), choices)
        for mode, palette, window in [
            ("default", "default", "#111719"), ("dark", "dark", "#18191b"),
            ("light", "light", "#ecebea"), ("system", "light", "#ecebea"),
        ]:
            page.emulate_media(color_scheme="light")
            page.select_option("#quickTheme", mode)
            self.assertEqual(html.get_attribute("data-theme"), palette)
            self.assertEqual(page.locator("meta[name=theme-color]").get_attribute("content"), window)
            self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--window').trim()"), window)
        for scheme in ["dark", "light"]:
            page.emulate_media(color_scheme=scheme)
            page.wait_for_selector(f"html[data-theme={scheme}]", state="attached")
            self.assertEqual(page.input_value("#quickTheme"), "system")
        page.click("#settingsButton")
        page.click(".display-selected")
        self.assertEqual(page.locator("#theme-mode option").all_text_contents(), choices)
        self.assertEqual(page.input_value("#theme-mode"), "system")
        page.select_option("#theme-mode", "default")
        page.emulate_media(color_scheme="dark")
        self.assertEqual(html.get_attribute("data-theme"), "default")
        self.assertEqual(requests.count("/api/artists"), 1)
        self.assertFalse(errors)

    def test_custom_theme_picker_coalesces_live_changes(self):
        page, _, errors = open_fixture(self.browser, (1280, 960), touch=True, workflow=WorkflowFixture())
        self.addCleanup(page.close)
        page.click("#settingsButton")
        page.click(".display-selected")
        page.select_option("#theme-mode", "custom")
        page.select_option("#theme-tint", "custom")
        result = page.locator("#theme-color").evaluate("""async el => {
            const root = document.documentElement, changes = [];
            const watch = new MutationObserver(records => changes.push(...records));
            watch.observe(root, {attributes:true, attributeFilter:['style']});
            for (let i=0; i<20; i++) {
                el.value = '#f0cc' + (130+i).toString(16);
                el.dispatchEvent(new Event('input', {bubbles:true}));
            }
            await new Promise(requestAnimationFrame);
            await new Promise(requestAnimationFrame);
            watch.disconnect();
            return [changes.length, root.style.getPropertyValue('--cyan'),
                    JSON.parse(localStorage.getItem('splined.browser-preview.custom-theme.v1')).color];
        }""")
        self.assertEqual(result, [1, "#f0cc95", "#f0cc95"])
        self.assertFalse(errors)

    def test_custom_theme_is_local_and_reversible(self):
        for size in [(393, 852), (1194, 834), DESKTOP[-1]]:
            with self.subTest(size=size):
                page, requests, errors = open_fixture(self.browser, size, touch=size[0] < 1500,
                                                      workflow=StagingFixture(), startup_timeout=12000)
                page.locator("#artistList .library-row", has_text="Signal House").first.click()
                page.click("#artistArtEntry")
                src = page.locator("#selectedFrame img").first.get_attribute("src")
                page.click("#settingsButton")
                page.click(".display-selected")
                before = len(requests)
                for key, value in [("mode", "custom"), ("icon", "neon"), ("base", "dark"),
                                   ("blur", "strong"), ("tint", "custom"), ("layout", "expanded"),
                                   ("background", "artwork"), ("style", "flat")]:
                    page.select_option("#theme-" + key, value)
                page.uncheck("#theme-glass")
                page.check("#theme-separate")
                page.fill("#theme-color", "#77fadc")
                page.fill("#theme-home", "#fcbaff")
                self.assertTrue(page.locator(".display-settings .settings-fields").evaluate(
                    "el=>el.scrollWidth <= el.clientWidth + 1"))
                page.click("#closeDialog")
                page.wait_for_selector("#themeBackdrop")
                self.assertEqual(page.locator("#selectedFrame img").first.get_attribute("src"), src)
                self.assertEqual(page.locator("html").get_attribute("data-glass"), "false")
                self.assertEqual(page.locator("html").get_attribute("data-blur"), "strong")
                self.assertEqual(page.locator("html").get_attribute("data-artwork"), "expanded")
                self.assertEqual(page.locator("#artistsTab").evaluate("el=>getComputedStyle(el).color"), "rgb(252, 186, 255)")
                self.assertEqual(page.locator("#writeButton").evaluate("el=>getComputedStyle(el).backgroundColor"), "rgb(119, 250, 220)")
                self.assertFalse(any(url.startswith(("/api/settings/save", "/api/search/", "/api/jobs/action",
                                                     "/api/preview/", "/api/write")) for url in requests[before:]))
                page.reload()
                page.locator("#artistList [data-artist-id=one]").wait_for(state="attached", timeout=12000)
                page.click("#settingsButton")
                page.click(".display-selected")
                self.assertEqual(page.input_value("#theme-mode"), "custom")
                self.assertEqual(page.input_value("#theme-color"), "#77fadc")
                self.assertEqual(page.input_value("#theme-home"), "#fcbaff")
                page.select_option("#theme-mode", "light")
                self.assertIsNone(page.locator("html").get_attribute("data-artwork"))
                self.assertFalse(page.locator("#themeBackdrop").count())
                page.select_option("#theme-mode", "custom")
                self.assertEqual(page.input_value("#theme-style"), "flat")
                page.get_by_role("button", name="Reset Custom Theme").click()
                self.assertEqual(page.input_value("#theme-layout"), "standard")
                self.assertEqual(page.input_value("#theme-icon"), "neon")
                self.assertFalse(errors)
                page.close()

    def test_theme_legacy_and_unavailable_storage(self):
        for init, base in [
            ("localStorage.setItem('splined.browser-preview.theme','chalk')", "chalk"),
            ("localStorage.setItem('splined.browser-preview.theme','custom');"
             "localStorage.setItem('splined.browser-preview.custom-theme.v1','{')", "dark"),
            ("Object.defineProperty(window,'localStorage',{get(){throw new Error('denied')}})", "default"),
        ]:
            page, _, errors = open_fixture(self.browser, (430, 932), touch=True, init=init)
            self.assertEqual(page.locator("html").get_attribute("data-theme"), base)
            page.click("#settingsButton")
            page.click(".display-selected")
            page.select_option("#theme-mode", "custom")
            page.select_option("#theme-base", "light")
            self.assertEqual(page.locator("html").get_attribute("data-theme"), "light")
            self.assertFalse(errors)
            page.close()

    def test_reviews_classification_and_theme(self):
        page, requests, errors = open_fixture(self.browser, (834, 1194), touch=True)
        page.tap("#artistList [data-artist-id=one]")
        page.wait_for_function("mediaFilterProjection().total > 0")
        page.tap("#mediaFilterToggle")
        counts = page.locator("#mediaStatusChips").inner_text()
        self.assertIn("Artists Album Count", counts)
        page.set_viewport_size(dict(width=430, height=932))
        page.wait_for_function("document.documentElement.dataset.profile === 'phone'")
        self.assertEqual(page.locator("#mediaStatusChips").inner_text(), counts)
        page.tap("#filterDone")
        page.tap("#compReportButton")
        page.wait_for_selector("#fallbackReport .fallback-track")
        self.assertEqual(page.locator(".fallback-track .fallback-track-status:visible").count(), 4)
        page.tap(".fallback-report-album")
        self.assertEqual(page.locator(".fallback-track:visible").count(), 0)
        page.tap(".fallback-report-album")
        page.tap(".fallback-close")
        page.tap("#settingsButton")
        page.locator(".settings-nav button", has_text="Media Classification").first.tap()
        self.assertTrue(page.locator(".classification-row .rank-up").first.is_visible())
        page.tap("#closeDialog")
        for theme in ["light", "dark", "custom", "system", "default"]:
            if not page.locator("#themeButton").is_visible():
                page.tap("#displayLibrary")
            page.select_option("#quickTheme", theme)
            self.assertEqual(page.locator("html").get_attribute("data-theme-mode"), theme)
            page.wait_for_function("""document.querySelector('meta[name=theme-color]').content ===
                getComputedStyle(document.documentElement).getPropertyValue('--window').trim()""")
        self.assertNotIn("/api/jobs/action", requests)
        self.assertFalse(errors)
        page.close()

    def test_manifest_and_foreground(self):
        page, requests, errors = open_fixture(self.browser, (440, 956), touch=True)
        manifest = page.evaluate("""async () => (await fetch(document.querySelector('link[rel=manifest]').href)).json()""")
        self.assertEqual(manifest["display"], "standalone")
        self.assertEqual(page.locator("link[rel=apple-touch-icon]").get_attribute("href"), manifest["icons"][0]["src"])
        self.assertNotIn("maximum-scale", page.locator("meta[name=viewport]").get_attribute("content"))
        page.evaluate("""() => {
            document.documentElement.style.setProperty('--safe-bottom', '34px');
            document.documentElement.style.setProperty('--safe-left', '48px');
        }""")
        self.assertGreaterEqual(page.locator(".workspace").bounding_box()["x"], 48)
        box = page.locator(".workspace").bounding_box()
        self.assertLessEqual(box["y"] + box["height"], 956 - 34)
        page.wait_for_function("!jobsPolling")
        with page.expect_request("**/api/jobs"):
            page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        self.assertNotIn("/api/jobs/action", requests)
        self.assertFalse(errors)
        page.close()

    def test_album_and_fallback_file_lists(self):
        page, requests, errors = open_fixture(self.browser, (430, 932), touch=True)
        page.tap("#albumsTab")
        page.tap(".library-category")
        page.tap(".library-row[data-album-id=a0]")
        page.wait_for_function("state.album?.id === 'a0'")
        page.tap(".candidate-image-button")
        self.assertEqual(page.evaluate("state.selectedCover.id"), "c0")
        page.get_by_role("button", name="Adjust", exact=True).first.tap()
        rails = page.locator("#effectPanel .effect-rail")
        self.assertEqual(rails.count(), 2)
        self.assertTrue(all(rail.is_visible() for rail in rails.all()))
        self.assertTrue(page.locator("#selectedFrame img").is_visible())
        page.tap("#displayLibrary")
        page.tap("#fallbackTab")
        page.tap(".library-row[data-album-id=mix]")
        page.wait_for_selector(".fallback-track")
        self.assertEqual(page.evaluate("state.fallbackTracks.length"), 4)
        self.assertIsNone(page.evaluate("state.selectedCover"))
        self.assertNotIn("/api/jobs/action", requests)
        self.assertFalse(errors)
        page.close()
