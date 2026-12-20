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


def open_fixture(browser, size, root=ROOT, touch=False, init=None):
    page = browser.new_page(viewport=dict(zip(("width", "height"), size)), has_touch=touch)
    data = fixtures()
    requests, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        path = unquote(urlsplit(route.request.url).path)
        if path.startswith("/api/"):
            requests.append(path)
            query = parse_qs(urlsplit(route.request.url).query)
            if path == "/api/preview/render":
                # A presentation fixture echoes the selected image. It does not process media.
                return route.fulfill(json={"image": route.request.post_data_json["image"]})
            if ((path == "/api/albums" and query.get("view") == ["fallback"]) or
                    (path == "/api/album" and query.get("id") == ["mix"])):
                group = data["/api/artist/comp-report"][0]
                fallback = dict(group, fallback=True, library_group="fallback", tracks=len(group["tracks"]))
                return route.fulfill(json=[fallback] if path == "/api/albums" else fallback)
            if path == "/api/fallback/track-status":
                index = int(query["key"][0])
                return route.fulfill(json=data["/api/artist/comp-report"][0]["tracks"][index])
            return route.fulfill(json=data.get(path, {}))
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
    page.wait_for_function("state.artist?.id === 'one' && document.querySelector('.album-card') !== null")
    # Let deferred metadata and queue hydration finish before testing DOM identity.
    page.wait_for_function("state.artistMetadata?.overview_retry_seconds === 0 && state.jobs.length === 3")
    page.evaluate("document.fonts.ready")
    return page, requests, errors


def show_results(page):
    # Feed a pending review to the real renderer without querying an artwork provider.
    page.evaluate("""() => {
      state.editorMode = 'album';
      state.compReportVisible = false;
      state.album = state.artist.albums[0];
      state.queuedDecision = {kind: 'musicbrainz-results', jobKind: 'direct-musicbrainz',
        context: {track_artist: 'Signal House', track_title: 'Nocturne', current_album: {artist:'Signal House', title:'Nocturne'}},
        options: ['Nocturne','Nocturne (Deluxe Edition)','Nocturne at Dawn','Nocturne — Live'].map((title,i) => ({
          title, id:'release-' + i, score: 100-i*4, release_artist:'Signal House', release_class:'Album',
          country: 'UK', date: String(2016+i)
        }))
      };
      renderWorkspace();
    }""")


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
        page.reload()
        page.wait_for_selector("#displayLibrary")
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "phone")
        page.click("#displaySettings")
        page.click(".display-selected")
        page.uncheck(".display-settings input[type=checkbox]")
        apply("ipad11")
        self.assertIsNone(page.evaluate("key => localStorage.getItem(key)", key))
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
            page.click("#displaySettings")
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
        page.locator("#reviewSplitter").focus()
        page.keyboard.press("ArrowLeft")
        page.wait_for_function("document.querySelector('#review').clientWidth > 350")
        self.assertIsNone(page.evaluate("localStorage.getItem('splined.browser-preview.layout')"))
        page.tap("#displayLibrary")
        self.assertFalse(library.is_visible())
        page.tap("#displayLibrary")
        page.tap("#mediaFilterToggle")
        page.focus("#artistSearch")
        page.set_viewport_size({"width": 1366, "height": 490})
        page.wait_for_timeout(150)
        self.assertEqual(page.locator("html").get_attribute("data-profile"), "ipad13")
        page.set_viewport_size({"width": 1366, "height": 1024})
        page.reload()
        page.wait_for_function("document.querySelector('.library').offsetWidth === 273")
        self.assertFalse(errors)
        page.close()

    def test_touch_navigation_and_fit(self):
        page, requests, errors = open_fixture(self.browser, (430, 932), touch=True)
        page.tap("#displayLibrary")
        page.locator("#artistList").evaluate("el => el.scrollTop = 180")
        page.tap("#displayCandidates")
        page.tap(".candidate-radio.artist")
        page.tap("#displayReview")
        self.assertTrue(page.locator("#selectedFrame img").first.is_visible())
        page.tap("#displayMain")
        page.tap("#enhanceTab")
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
        self.assertGreater(page.locator("#artistList").evaluate("el => el.scrollTop"), 0)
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
        page.tap("#displayMain")
        page.tap("#compReportButton")
        page.wait_for_selector("#fallbackReport .fallback-track")
        self.assertEqual(page.locator(".fallback-track .fallback-track-status:visible").count(), 4)
        page.tap(".fallback-report-album")
        self.assertEqual(page.locator(".fallback-track:visible").count(), 0)
        page.tap(".fallback-report-album")
        page.tap(".fallback-close")
        show_results(page)
        page.tap(".musicbrainz-release-row")
        self.assertEqual(page.evaluate("state.queuedDecision.selectedResult"), 0)
        self.assertIn("100% match", page.locator("#musicbrainzReview").inner_text())
        page.tap("#displaySettings")
        page.locator(".settings-nav button", has_text="Media Classification").first.tap()
        self.assertTrue(page.locator(".classification-row .rank-up").first.is_visible())
        page.tap("#closeDialog")
        for theme in ["light", "dark", "chalk", "default"]:
            page.evaluate("theme => document.documentElement.dataset.theme = theme", theme)
            page.wait_for_function("""document.querySelector('meta[name=theme-color]').content ===
                getComputedStyle(document.documentElement).getPropertyValue('--window').trim()""")
        self.assertEqual(page.evaluate("state.queuedDecision.selectedResult"), 0)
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
        page.tap("#displayLibrary")
        page.tap("#albumsTab")
        page.tap(".library-category")
        page.tap(".library-row[data-album-id=a0]")
        page.wait_for_function("state.album?.id === 'a0'")
        page.tap("#displayCandidates")
        page.tap(".candidate-image-button")
        page.tap("#displayReview")
        self.assertEqual(page.evaluate("state.selectedCover.id"), "c0")
        page.tap("#displayMain")
        page.tap("#enhanceTab")
        page.wait_for_function("""state.renderedPreview.album?.image === '/fixture/0.svg' &&
            document.querySelector('#albumPane img')?.naturalWidth > 0""")
        self.assertTrue(page.locator("#albumPane").is_visible())
        self.assertGreater(page.locator("#albumPane").bounding_box()["width"], 400)
        page.tap("#displayLibrary")
        page.tap("#fallbackTab")
        page.tap(".library-row[data-album-id=mix]")
        page.wait_for_selector(".fallback-track")
        self.assertEqual(page.evaluate("state.fallbackTracks.length"), 4)
        self.assertIsNone(page.evaluate("state.selectedCover"))
        self.assertNotIn("/api/jobs/action", requests)
        self.assertFalse(errors)
        page.close()
