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


def open_fixture(browser, size, root=ROOT, touch=False, init=None, workflow=None):
    page = browser.new_page(viewport=dict(zip(("width", "height"), size)), has_touch=touch)
    data = workflow.data if workflow else fixtures()
    requests, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        path = unquote(urlsplit(route.request.url).path)
        if path.startswith("/api/"):
            requests.append(path)
            query = parse_qs(urlsplit(route.request.url).query)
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
        page.locator("#artistList [data-artist-id=one]").wait_for(state="attached")
        page.locator(".album-card").first.wait_for(state="attached")
        return page, requests, errors
    page.wait_for_function("state.artist?.id === 'one' && document.querySelector('.album-card') !== null")
    # Let deferred metadata and queue hydration finish before testing DOM identity.
    page.wait_for_function("state.artistMetadata?.overview_retry_seconds === 0 && state.jobs.length === 3")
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

    def test_desktop(self):
        for size in DESKTOP:
            with self.subTest(size=size):
                page, _, errors = open_fixture(self.browser, size, init="""
                    localStorage.setItem('splined.browser-preview.layout',
                        JSON.stringify({library:285, review:415, candidates:240}));
                """)
                page.wait_for_function("document.querySelector('#review').offsetWidth === 415")
                self.assertEqual(page.locator("html").get_attribute("data-layout"), "desktop")
                self.assertEqual(page.locator(".library").bounding_box()["width"], 285)
                self.assertEqual(page.locator("#candidateDock").bounding_box()["height"], 240)
                self.assertFalse(errors)
                page.close()

    def test_header_progress_beside_brand(self):
        page, _, errors = open_fixture(self.browser, (1280, 800))
        page.evaluate("""() => Object.assign(document.querySelector('#status').dataset,
            {position: 'bottom', size: 'large', intensity: 'off'})""")
        for width in (1280, 480, 375):
            with self.subTest(width=width):
                page.set_viewport_size(dict(width=width, height=800))
                page.wait_for_function("mode => document.documentElement.dataset.layout === mode",
                                       arg="desktop" if width == 1280 else "single")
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

    def test_package_and_bypass_boundaries(self):
        from playwright.sync_api import expect
        fixture = WorkflowFixture()
        page, _, errors = open_fixture(self.browser, (430, 932), touch=True, workflow=fixture)
        try:
            page.locator("#artistList .library-row", has_text="Signal House").first.tap()
            page.locator("#artistArtEntry").tap()
            page.get_by_role("button", name="Preview Nocturne", exact=True).tap()
            page.locator("#bannerRadio").tap()
            page.get_by_role("button", name="Preview Studio banner", exact=True).tap()
            page.get_by_role("button", name="Themed Packaging").tap()
            page.get_by_role("button", name="WRITE Artist Art").tap()
            expect(page.locator("#statusText")).to_contain_text("Written")
            self.assertEqual([item["kind"] for item in fixture.commands[0][1]["components"]],
                             ["artist", "banner"])
            page.locator("#displayBack").tap()
            page.locator("#albumGrid .album-card", has_text="Beacon").tap()
            page.once("dialog", lambda dialog: dialog.dismiss())
            page.get_by_role("button", name="BYPASS", exact=True).tap()
            self.assertEqual(len(fixture.commands), 1)
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="BYPASS", exact=True).tap()
            page.get_by_role("button", name="Remove Bypass").tap()
            expect(page.locator("#statusText")).to_contain_text("removed")
            self.assertEqual(fixture.commands[1:], [
                ("/api/bypass", {"album_id": "a7", "enabled": value}) for value in (True, False)])
            self.assertFalse(errors)
        finally:
            page.close()

    def test_task_paths(self):
        # Every path starts in a new context. Only user-facing actions drive the app.
        from playwright.sync_api import expect
        sizes = [(430, 932), (932, 430), (834, 1194), (1194, 834), (1024, 1366), (1366, 1024)]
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
                            tap("#displayLibrary", "Library", ready="#artistList")

                    def overview():
                        library()
                        tap("#artistList .library-row", "Signal House", "Signal House", "#artistActions")
                        expect(page.locator("#artistName")).to_have_text("Signal House")

                    def album():
                        tap("#albumGrid .album-card", "Beacon", "Beacon", "#candidateGrid .candidate-image-button")
                        expect(page.locator("#taskTitle")).to_contain_text("Signal House · Beacon")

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
                            tap("#artistArtEntry", "Artist Art", ready="#bannerRadio")
                            tap("#bannerRadio", "Artist Banner")
                            tap('.candidate-image-button[aria-label="Preview Studio banner"]', "Preview Studio banner",
                                ready='#selectedFrame img[src="/fixture/studio.svg"]')
                            tap('[data-group="fitment"]', "Fitment", ready=".position-controls")
                            tap(".position-controls button", "Right", "Right")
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
                                page.get_by_role("slider").first.tap()
                                shot("Banner zoom", True)
                                slider = page.locator("#fitmentGroup input[type=range]")
                                slider.press("ArrowRight")
                                zoom = slider.input_value()
                                self.assertNotEqual(zoom, "0")
                                page.set_viewport_size(dict(width=height, height=width))
                                page.wait_for_timeout(220)
                                shot("Rotate")
                                page.set_viewport_size(dict(width=740, height=800))
                                page.wait_for_timeout(220)
                                shot("Reduced window")
                                tap("#candidateFilterToggle", "Candidate Filter", ready="#candidateSearch")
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
                                tap("#displayQueue", "Queue", ready="#embedQueue")
                                tap("#displayBack", "Back to Artist Art", ready="#bannerRadio")
                                expect(slider).to_have_value(zoom)
                                visible("#selectedFrame img")
                                expect(page.locator("#bannerRadio")).to_have_attribute("aria-pressed", "true")
                                self.assertFalse(fixture.commands)
                        elif path in ("cover", "queue"):
                            album()
                            candidate()
                            if path == "cover":
                                tap(".candidate-card:has-text('Nocturne') .candidate-compare", "Mark Nocturne for comparison")
                                tap(".candidate-card:has-text('Weather Station') .candidate-compare", "Mark Weather Station")
                                tap("#compareButton", "Compare", ready="#workspaceDialog[open]")
                                expect(page.locator("#dialogBody")).to_contain_text("Weather Station")
                                tap("#closeDialog", "Close comparison")
                                expect(page.locator("#selectedFrame img")).to_have_attribute("src", "/fixture/0.svg")
                                tap("#writeButton", "WRITE Cover", "WRITE Cover", '#statusText:has-text("Cover written")')
                                self.assertEqual([p for p, _ in fixture.commands], ["/api/artwork/cover"])
                                self.assertEqual(fixture.commands[0][1]["image"], "/fixture/0.svg")
                            else:
                                tap("#embedBatchButton", "EMBED Batch", ready='#statusText:has-text("album staged")')
                                self.assertEqual([j["state"] for j in fixture.jobs], ["staged"])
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
                                tap("#compReportButton", "COMP Report", ready=".fallback-track")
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
                            expect(page.locator("#mediaScope")).to_contain_text("Signal House")
                            expect(page.locator("#mediaFilterLock")).to_have_attribute("aria-pressed", "true")
                            self.assertEqual(counts, page.locator("#mediaStatusChips").inner_text())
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
        cases = {
            "ipad13": [(1024, 1366), (1366, 1024), (1032, 1376), (1376, 1032)],
            "ipad11": [(834, 1194), (1194, 834), (834, 1210), (1210, 834), (744, 880), (640, 920)],
            "phone": [(428, 926), (926, 428), (430, 932), (932, 430), (440, 956), (956, 440), (375, 740)],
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
        apply("desktop")
        self.assertEqual(page.locator("#review").bounding_box()["width"], 395)
        self.assertEqual(page.locator(".library").bounding_box()["width"], 270)
        self.assertEqual(page.locator("#candidateDock").bounding_box()["height"], 234)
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
        page.wait_for_selector("#displayLibrary")
        page.wait_for_function("state.jobs.length === 3 && !jobsPolling")
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "phone")
        page.click("#settingsButton")
        page.click(".display-selected")
        page.uncheck(".display-settings input[type=checkbox]")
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
        page.get_by_text("Beacon", exact=True).filter(visible=True).last.tap()
        page.wait_for_selector("#reviewSplitter")
        preview = page.locator("#review").bounding_box()["width"]
        page.press("#reviewSplitter", "ArrowLeft")
        self.assertGreater(page.locator("#review").bounding_box()["width"], preview)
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
        page.locator("#artistRadio").tap()
        page.get_by_role("button", name="Preview Nocturne", exact=True).tap()
        page.tap("[data-group=fitment]")
        page.tap(".position-controls button:nth-child(2)")
        page.locator("#fitmentGroup input").first.press("ArrowRight")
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

    def test_reviews_classification_and_theme(self):
        page, requests, errors = open_fixture(self.browser, (834, 1194), touch=True)
        page.tap("#displayLibrary")
        page.tap("#artistList [data-artist-id=one]")
        page.wait_for_function("mediaFilterProjection().total > 0")
        page.tap("#displayLibrary")
        page.tap("#mediaFilterToggle")
        counts = page.locator("#mediaStatusChips").inner_text()
        self.assertIn("Artists Album Count", counts)
        page.set_viewport_size(dict(width=430, height=932))
        page.wait_for_function("document.documentElement.dataset.profile === 'phone'")
        self.assertEqual(page.locator("#mediaStatusChips").inner_text(), counts)
        page.tap("#filterDone")
        page.tap("#displayLibrary")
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
        for theme in ["light", "dark", "chalk", "default"]:
            page.tap("#displayLibrary")
            page.tap("#themeButton")
            page.get_by_role("button", name=theme.title(), exact=True).tap()
            page.tap("#displayLibrary")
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
        page.get_by_role("button", name="Enhancements", exact=False).first.tap()
        self.assertTrue(page.locator("#filtersGroup").is_visible())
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
