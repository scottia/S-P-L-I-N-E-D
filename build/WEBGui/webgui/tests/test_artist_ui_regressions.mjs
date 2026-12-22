import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import test from "node:test";
import vm from "node:vm";

const appSource = readFileSync(new URL("../static/app.js", import.meta.url), "utf8");
const operationsSource = readFileSync(new URL("../static/operations.js", import.meta.url), "utf8");
const indexSource = readFileSync(new URL("../static/index.html", import.meta.url), "utf8");
const cssSource = readFileSync(new URL("../static/app.css", import.meta.url), "utf8");
const mediaPolicy = JSON.parse(readFileSync(new URL("../../../../schema/media-state-classification.json", import.meta.url), "utf8"));
const compPolicy = JSON.parse(readFileSync(new URL("../../../../schema/comp-report-policy.json", import.meta.url), "utf8"));
const mediaClassificationContract = JSON.parse(readFileSync(new URL("../../../../schema/media-classification-settings.json", import.meta.url), "utf8"));

test("UNKNOWN reviews, replaces and cancels with the same warning and staged artwork", async () => {
  const state = {artist: {id: "guest"}, selectionRequest: 1, artistMetadataRequest: 1, candidates: [], workspace: "enhance"};
  const controls = {unknownArtist: {}, workspaceDialog: {close() { this.open = false; }}};
  const artwork = [{kind: "artist", image: "portrait"}, {kind: "banner", image: "banner"}];
  const actions = new Map(), notices = [];
  let replacements = 0;
  const context = load(between(appSource, "async function stageUnknownArtistProfile", "function showDialog"), {
    state,
    $: id => controls[id],
    async post(route, payload) {
      assert.equal(route, "/api/artist/unknown-profile");
      assert.equal(payload.artist_id, "guest");
      if (!payload.replace) return {review_required: true, artwork};
      replacements++;
      return {metadata: {biography: "Generated from the indexed credit."}};
    },
    node: (_tag, _style, text) => text,
    dialog() {
      controls.workspaceDialog.open = true;
      return {append: message => notices.push(message)};
    },
    actionButton: (name, action) => actions.set(name, action),
    resetFocusAdjustments() {}, resetCandidateFilters() {}, renderCandidates() {}, renderPanes() {}, renderReview() {},
    setStatus() {}, renderAll() {}, renderArtistBiography() {},
  });
  await context.stageUnknownArtistProfile();
  actions.get("REVIEW BIOGRAPHY")();
  assert.equal(state.workspace, "find");
  assert.equal(state.biographyExpanded, true);
  assert.equal(state.selectedPortrait.image, "portrait");
  assert.equal(state.selectedBanner.image, "banner");
  assert.equal(replacements, 0);
  await context.stageUnknownArtistProfile();
  actions.get("Cancel")();
  assert.equal(replacements, 0);
  await context.stageUnknownArtistProfile();
  await actions.get("REPLACE BIOGRAPHY")();
  assert.equal(replacements, 1);
  assert.equal(state.artistMetadata.biography, "Generated from the indexed credit.");
  assert.equal(controls.workspaceDialog.open, false);
  assert.deepEqual(notices, Array(3).fill("This Artist already has a biography. You can review and retain the existing biography or replace it with a generated Unknown Artist biography."));
});

test("a generated biography's here link opens the related Artist inside SPLINED", () => {
  const state = {};
  const related = [];
  const selected = [];
  const block = {querySelector: () => null, append: element => related.push(element)};
  const elements = {artistBiography: {parentElement: block}, biographyText: {}};
  const context = load(between(appSource, "function renderArtistBiography", "function renderHero"), {
    state,
    $: id => elements[id],
    node: (tag, _style, text) => ({
      tag, text, children: [], append(...children) { this.children.push(...children); },
      addEventListener(event, callback) { this[event] = callback; },
    }),
    chooseArtist: id => selected.push(id),
    requestAnimationFrame() {}, updateBiographyToggle() {},
  });
  context.renderArtistBiography({id: "guest"}, {
    biography: "Generated.", biography_related_id: "owner", biography_related_name: "Release Owner",
  });
  const link = related[0].children[0];
  assert.equal(link.tag, "a");
  assert.equal(link.text, "here");
  link.click({preventDefault() {}});
  assert.deepEqual(selected, ["owner"]);
});

test("portable Settings uses SPL in Setup and the installed workspace", () => {
  const portableSettings = between(
    operationsSource,
    "function portableSettingsPicker",
    "function renderRuntimeSettings",
  );
  assert.match(portableSettings, /input\.accept = "\.spl,\.SPL"/);
  assert.match(portableSettings, /\/api\/settings\/export/);
  assert.match(portableSettings, /\/api\/settings\/import/);
  assert.doesNotMatch(operationsSource, /Download Shared Settings Contract|Safe Settings JSON|Restore Selected Safe JSON/);
  const settings = operationsSource.slice(operationsSource.indexOf("async function openSettings("));
  assert.match(settings, /if \(settingUp && setupFile\) payload\.portable_settings = await portableSettingsText\(setupFile\)/);
});

test("Library & Files places routine library changes above advanced preferences and storage", () => {
  const settings = operationsSource.slice(operationsSource.indexOf("async function openSettings("));
  assert.match(settings, /Save library settings[\s\S]*?renderCatalogMaintenance\(fields, advanced\);[\s\S]*?Advanced library preferences[\s\S]*?Storage and database details/);
  assert.doesNotMatch(settings, /section\.id === "catalog"/);
});

test("the Media Classification section mounts one shared color editor", () => {
  const settings = operationsSource.slice(operationsSource.indexOf("async function openSettings("));
  assert.equal((settings.match(/^\s*addSpecialSection\(section, fields\);/gm) || []).length, 1);
  assert.equal((settings.match(/renderGraphicalEnhancement\(fields,/g) || []).length, 1);
});

test("connection tests report progress, provider rejection, and transport errors inline", async () => {
  let testConnection, completeTest;
  const actions = {};
  const context = load(between(operationsSource, "function connectionTestResult", "async function renderMediaStatePolicyEditor"), {
    node: () => ({dataset: {}, setAttribute(name, value) { this[name] = value; }}),
    actionButton(label, action, host) {
      assert.equal(label, "Test Connection");
      assert.equal(host, actions);
      testConnection = action;
    },
    post(path) {
      assert.equal(path, "/api/credentials/navidrome/test");
      return new Promise((resolve, reject) => { completeTest = {resolve, reject}; });
    },
  });
  const result = context.connectionTestResult("navidrome", actions);
  assert.equal(result.role, "status");

  const testSuccess = testConnection();
  assert.equal(result.dataset.tone, "pending");
  completeTest.resolve({ok: true, message: "Connected"});
  await testSuccess;
  assert.equal(result.textContent, "Connected");
  assert.equal(result.dataset.tone, "ready");

  const testRejected = testConnection();
  completeTest.resolve({ok: false, message: "Credentials rejected"});
  await testRejected;
  assert.equal(result.textContent, "Credentials rejected");
  assert.equal(result.dataset.tone, "error");

  const testOffline = testConnection();
  completeTest.reject(new Error("Provider did not respond"));
  await testOffline;
  assert.equal(result.textContent, "Provider did not respond");
  assert.equal(result.dataset.tone, "error");
});

test("WebGUI biography uses bright copy and a complete five-line collapsed guard", () => {
  assert.match(cssSource, /\.hero-copy \.artist-biography\{[^}]*color:#fff!important[^}]*font-weight:700/);
  assert.match(cssSource, /html:not\(\[data-theme=light\]\) \.hero-copy \.artist-biography\{color:#fff;font-weight:700\}/);
  assert.match(cssSource, /\.hero-copy \.artist-biography\.collapsed\{max-height:7\.1em;overflow:hidden\}/);
  assert.match(appSource, /biography\.scrollHeight > maximumHeight/);
  assert.match(appSource, /biography\.classList\.add\("collapsed"\)/);
});

test("Artist Overview renders the saved banner without a tint layer", () => {
  assert.doesNotMatch(indexSource, /hero-shade/);
  assert.doesNotMatch(cssSource, /\.hero-shade/);
  assert.match(appSource, /const heroArtwork = albumOverview \? state\.album\?\.static_cover : artist\?\.banner \|\| artist\?\.portrait/);
  assert.match(appSource, /\$\("hero"\)\.style\.backgroundImage = heroArtwork/);
  assert.match(appSource, /classList\.toggle\("artist-art-background", Boolean\(artist && heroArtwork\)\)/);
  const lettering = cssSource.match(/\.hero\.artist-art-background :is\([^}]+\}/)?.[0];
  assert.match(lettering, /\.artist-biography/);
  assert.match(lettering, /paint-order:stroke fill/);
  assert.match(lettering, /text-shadow:/);
  assert.doesNotMatch(lettering, /(?:background|filter):/);
});

test("cold Artist projection hydrates in one bounded background sequence", () => {
  assert.match(appSource, /function scheduleArtistProjectionRefresh/);
  assert.match(appSource, /projection_pending === true/);
  assert.match(appSource, /Math\.min\(15000, 1000 \* \(2 \*\* Math\.min\(attempt, 4\)\)\)/);
  assert.match(appSource, /request !== state\.listRequest/);
});

const librarySearchFunctions = between(
  appSource,
  "const LIBRARY_SEARCH_DEBOUNCE_MS",
  "async function hydrateArtistThumbnails",
);

test("Artist search debounces input and coalesces an identical request", async () => {
  const timers = new Map();
  let nextTimer = 0, calls = 0, paints = 0, release;
  const response = new Promise(resolve => { release = resolve; });
  const state = {
    libraryMode: "artists", artistQuery: "", listRequest: 0, libraryLoading: false,
    libraryReady: true, artists: [], artist: null, artistProjectionRetry: 0,
    albumLibraryRequest: 0, albumLibraryMatches: [], albumLibraryLoading: false,
  };
  const context = load(librarySearchFunctions, {
    state,
    api: async () => { calls += 1; return response; },
    renderLibrary() { paints++; }, chooseArtist: async () => {}, setStatus() {},
    window: {
      setTimeout(callback) { nextTimer += 1; timers.set(nextTimer, callback); return nextTimer; },
      clearTimeout(id) { timers.delete(id); },
    },
  });

  context.scheduleLibrarySearch("artist", "a");
  context.scheduleLibrarySearch("artist", "ab");
  context.scheduleLibrarySearch("artist", "abba");
  assert.equal(paints, 0, "a keystroke must not rebuild the previously published list");
  assert.equal(timers.size, 1);
  const callback = [...timers.values()][0];
  callback();
  const first = context.loadLibrary("abba");
  assert.equal(calls, 1, "the debounced and explicit identical reads share one request");
  release({artists: [], artist_total: 200});
  await first;
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(state.artistQuery, "abba");
  assert.equal(paints, 1);
});

test("Album input supersedes stale results before debounce without rebuilding the list", async () => {
  for (const mode of ["artists", "albums", "fallback"]) {
    const state = {libraryMode: mode, listRequest: 0, albumLibraryRequest: 0,
      albumLibraryMatches: [], albumsIndex: [], libraryReady: true};
    let finish, tick, paints = 0;
    const context = load(librarySearchFunctions, {
      state, api: () => new Promise(resolve => { finish = resolve; }),
      renderLibrary() { paints++; }, renderHero() {}, setStatus() {},
      window: {setTimeout(callback) { tick = callback; }, clearTimeout() {}},
    });
    const first = mode === "artists" ? context.loadAlbumLibraryMatches("B") : context.loadLibrary("B");
    context.scheduleLibrarySearch("album", "Beacon");
    finish([{id: "stale"}]);
    await first;
    assert.equal(paints, 0, mode);
    tick();
    finish([{id: "latest"}]);
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(paints, 1, mode);
    assert.equal((mode === "artists" ? state.albumLibraryMatches : state.albumsIndex)[0].id, "latest");
  }
});

test("a refresh of the published library preserves its completion notice", async () => {
  const statuses = [], selections = [];
  const state = {
    libraryMode: "artists", artistQuery: "", listRequest: 0, libraryLoading: false,
    libraryReady: true, artists: [], artist: null, artistProjectionRetry: 0,
  };
  const context = load(librarySearchFunctions, {
    state, api: async () => ({artists: [{id: "first"}], artist_total: 1149}),
    renderLibrary() {}, chooseArtist: async (...args) => selections.push(args),
    setStatus: (...args) => statuses.push(args),
  });
  await context.loadLibrary("", {announce: false});
  assert.equal(state.artistTotal, 1149);
  assert.deepEqual(selections, [], "System Default leaves the Artist unselected");
  assert.deepEqual(statuses, []);
});

test("a superseded library response cannot commit stale rows", async () => {
  const releases = new Map();
  const state = {
    libraryMode: "artists", artistQuery: "", listRequest: 0, libraryLoading: false,
    libraryReady: true, artists: [], artist: {id: "selected"}, artistProjectionRetry: 0,
    albumLibraryRequest: 0, albumLibraryMatches: [], albumLibraryLoading: false,
  };
  const context = load(librarySearchFunctions, {
    state,
    api: path => new Promise(resolve => releases.set(path, resolve)),
    renderLibrary() {}, chooseArtist: async () => {}, setStatus() {},
    window: {setTimeout() { return 1; }, clearTimeout() {}},
  });

  const older = context.loadLibrary("old");
  const newer = context.loadLibrary("new");
  releases.get("/api/artists?include_total=true&q=new")({artists: [{id: "new"}], artist_total: 2429});
  await newer;
  releases.get("/api/artists?include_total=true&q=old")({artists: [{id: "old"}], artist_total: 2430});
  await older;
  assert.deepEqual(JSON.parse(JSON.stringify(state.artists)), [{id: "new"}]);

  const pending = context.loadLibrary("intermediate");
  context.scheduleLibrarySearch("artist", "next");
  releases.get("/api/artists?include_total=true&q=intermediate")({artists: [{id: "intermediate"}], artist_total: 0});
  await pending;
  assert.equal(state.artists[0].id, "new", "new input supersedes requests during debounce");
  assert.equal(state.artistTotal, 2429, "a stale response cannot replace the inventory count");
});

test("Album lists and search hydrate applicable Artist Art after the database-first rows paint", async () => {
  const albums = [
    {
      id: "album-1", artist_id: "artist-1", artist_art_pending: true,
      indexed_list_status_key: "albumsComplete",
      missing_artist_art_list_status_key: "bypassed",
      missing_artist_art: false, list_status_key: "albumsComplete",
    },
    {id: "album-2", artist_art_pending: false, list_status_key: "albumsComplete"},
  ];
  const calls = [];
  const state = {
    libraryMode: "albums", listRequest: 0, libraryLoading: false,
    libraryReady: false, albumsIndex: [], artists: [], artist: null,
    artistProjectionRetry: 0, albumLibraryRequest: 0,
    albumLibraryMatches: [], albumLibraryLoading: false,
  };
  const context = load(librarySearchFunctions, {
    state,
    URLSearchParams,
    api: async path => {
      calls.push(path);
      if (path.startsWith("/api/albums/artist-art-status?")) {
        return [{
          id: "album-1", applicable_artist_art: true,
          missing_artist_art: false, list_status_key: "albumsComplete",
        }];
      }
      return albums.map(album => ({...album}));
    },
    renderLibrary() {}, renderHero() {}, chooseArtist: async () => {}, setStatus() {},
    window: {setTimeout() { return 1; }, clearTimeout() {}},
  });

  await context.loadLibrary("");
  await new Promise(resolve => setImmediate(resolve));
  assert.match(calls[1], /^\/api\/albums\/artist-art-status\?id=album-1$/);
  assert.equal(state.albumsIndex[0].artist_art_pending, false);
  assert.equal(state.albumsIndex[0].missing_artist_art, false);
  assert.equal(state.albumsIndex[0].list_status_key, "albumsComplete");

  state.libraryMode = "fallback";
  state.libraryReady = false;
  await context.loadLibrary("");
  await new Promise(resolve => setImmediate(resolve));
  const hydrationCalls = calls.filter(path => path.startsWith("/api/albums/artist-art-status?"));
  assert.equal(hydrationCalls.length, 2);
  assert.equal(state.albumsIndex[0].artist_art_pending, false);
  assert.equal(state.albumsIndex[0].list_status_key, "albumsComplete");

  state.libraryMode = "artists";
  await context.loadAlbumLibraryMatches("Album");
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(state.albumLibraryMatches[0].artist_art_pending, false);
  assert.equal(state.albumLibraryMatches[0].list_status_key, "albumsComplete");
  assert.equal(calls.filter(path => path.startsWith("/api/albums/artist-art-status?")).length, 3);

  const preserved = context.preserveAlbumArtistArtEvidence(albums, [{
    id: "album-1", artist_id: "artist-1", artist_art_pending: false,
    applicable_artist_art: true, missing_artist_art: false,
    list_status_key: "albumsComplete",
  }]);
  assert.equal(preserved[0].artist_art_pending, true);
  assert.equal(preserved[0].missing_artist_art, false);
  assert.equal(preserved[0].list_status_key, "albumsComplete");
  const preservedMissing = context.preserveAlbumArtistArtEvidence(albums, [{
    id: "album-1", artist_id: "artist-1", artist_art_pending: false,
    applicable_artist_art: true, missing_artist_art: true,
    list_status_key: "bypassed",
  }]);
  assert.equal(preservedMissing[0].missing_artist_art, true);
  assert.equal(preservedMissing[0].list_status_key, "bypassed");
});

test("late Artist Art hydration cannot overwrite a newer Album refresh", async () => {
  let release;
  const response = new Promise(resolve => { release = resolve; });
  const original = {
    id: "album-1", artist_id: "artist-1", artist_art_pending: true,
    list_status_key: "overridden",
  };
  const state = {
    libraryMode: "albums", listRequest: 4, albumsIndex: [original],
    albumLibraryRequest: 0, albumLibraryMatches: [],
  };
  const context = load(librarySearchFunctions, {
    state, URLSearchParams,
    api: async () => response,
    renderLibrary() {}, chooseArtist: async () => {}, setStatus() {},
    window: {setTimeout() { return 1; }, clearTimeout() {}},
  });

  const hydration = context.hydrateAlbumArtistArt(4, state.albumsIndex);
  state.albumsIndex = [{
    ...original, artist_art_pending: false, list_status_key: "albumsComplete",
  }];
  release([{
    id: "album-1", applicable_artist_art: true,
    missing_artist_art: false, list_status_key: "overridden",
  }]);
  await hydration;
  assert.equal(state.albumsIndex[0].list_status_key, "albumsComplete");
});

test("Artist search renders an existing list and accepts a server-resolved alias", async () => {
  let release;
  const response = new Promise(resolve => { release = resolve; });
  const state = {
    libraryMode: "artists", artistQuery: "", listRequest: 0, libraryLoading: false,
    libraryReady: true, artists: [{id: "abba", name: "ABBA"}], artistTotal: 2429, albumsIndex: [],
    artist: {id: "selected"}, artistProjectionRetry: 0,
    albumLibraryRequest: 0, albumLibraryMatches: [], albumLibraryLoading: false,
  };
  function element(value = "") {
    return {
      value, children: [], dataset: {}, style: {setProperty() {}}, classList: {toggle() {}},
      append(...children) { this.children.push(...children); },
      addEventListener() {},
      querySelectorAll() { return this.children.filter(child => child.dataset.artistId); },
      querySelector() { return null; },
      get childElementCount() { return this.children.length; },
    };
  }
  const elements = new Map();
  const getElement = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const renderContents = between(appSource, "function renderLibraryContents", "function refreshLibraryArtistRow");
  const context = load(librarySearchFunctions + renderContents, {
    state, api: async path => {
      assert.equal(path, "/api/artists?include_total=true&q=artist%24alias");
      return response;
    },
    $: getElement, node: () => element(),
    clear: target => { target.children.length = 0; },
    resetLibraryThumbnailLoading() {}, renderMediaStatusChips() {},
    mediaMatches: item => item.status !== "hidden", mediaStatusKey: () => "", selectedMedia: () => false,
    artistFileListAlbum: () => true, compareAlbumTitles: () => 0,
    applyStatusPalette() {}, applyAlbumFileListName() {},
    renderLibrary() { context.renderLibraryContents(); },
    chooseArtist: async () => {}, setStatus() {},
    window: {setTimeout() { return 1; }, clearTimeout() {}},
  });
  const visible = () => getElement("artistList").children.map(row => row.dataset.artistId);

  const pending = context.loadLibrary("artist$alias");
  context.renderLibraryContents();
  assert.deepEqual(visible(), ["abba"]);
  assert.equal(getElement("libraryListTitle").textContent, "Artists Albums Count:");
  assert.equal(getElement("artistCount").textContent, "2429");

  release({artists: [{id: "canonical", name: "Canonical Artist", albums: 1}], artist_total: 2429});
  await pending;
  assert.deepEqual(visible(), ["canonical"]);
  state.artists[0].status = "hidden";
  context.renderLibraryContents();
  assert.equal(getElement("artistCount").textContent, "2429");
  getElement("albumSearch").value = "Album title";
  state.albumLibraryMatches = [{id: "1", name: "Album title"}];
  context.renderLibraryContents();
  assert.equal(getElement("libraryListTitle").textContent, "Artists Albums Count:");
  assert.equal(getElement("artistCount").textContent, "2429");
  state.libraryLoading = true;
  state.libraryMode = "albums";
  context.renderLibraryContents();
  assert.equal(getElement("libraryListTitle").textContent, "V/A OST Albums Count:");
  assert.equal(getElement("artistCount").textContent, "0");
  state.libraryMode = "fallback";
  context.renderLibraryContents();
  assert.equal(getElement("libraryListTitle").textContent, "Fallback Albums Count:");
  assert.equal(getElement("artistCount").textContent, "0");
  assert.equal(getElement("artistCount").hidden, false);
});

test("Artist search waits for a complete inventory before replacing existing rows", async () => {
  const state = {
    libraryMode: "artists", artistQuery: "", listRequest: 0,
    libraryReady: true, artists: [{id: "old"}], artistTotal: 2429, artist: {id: "selected"},
    artistProjectionRetry: 0,
  };
  const responses = [{projection_pending: true}, {artists: [{id: "current"}], artist_total: 2428}];
  let retry;
  const sources = between(appSource, "function scheduleArtistProjectionRefresh", "async function hydrateArtistThumbnails");
  const context = load(sources, {
    state, api: async () => responses.shift(),
    renderLibrary() {}, chooseArtist: async () => {}, setStatus() {},
    window: {setTimeout(callback) { retry = callback; return 1; }},
  });
  await context.loadLibrary("current");
  assert.equal(state.artists[0].id, "old");
  assert.equal(state.libraryLoading, false);
  assert.equal(state.artistTotal, 2429);
  await retry();
  assert.equal(state.artists[0].id, "current");
  assert.equal(state.artistTotal, 2428);
  assert.equal(state.artistProjectionRetry, 0);
});

function between(source, start, end) {
  const first = source.indexOf(start);
  const last = source.indexOf(end, first + start.length);
  assert.notEqual(first, -1, `missing source marker: ${start}`);
  assert.notEqual(last, -1, `missing source marker: ${end}`);
  return source.slice(first, last);
}

function load(source, values) {
  const state = values.state || {};
  state.mediaStatePolicy ??= mediaPolicy;
  state.compReportPolicy ??= compPolicy;
  state.server ??= {};
  state.server.album_status_key ??= {...mediaClassificationContract.status_key, groups: mediaClassificationContract.groups};
  state.mediaExcludedStates ??= new Set();
  state.server.media_classification ??= JSON.parse(JSON.stringify(mediaClassificationContract.defaults));
  // Existing override-focused regressions opt into sharing. Dedicated tests
  // below exercise the required sharing-off presentation behavior.
  state.server.media_classification.sharing_enabled = values.classificationSharing ?? true;
  state.verifiedCompTracks ??= new Map();
  const context = vm.createContext({state});
  vm.runInContext(
    between(appSource, "function activeCompClassification", "function renderLibraryContents")
    + between(appSource, "function normalizedCoordinationPath", "function applyCompTrackCoordination")
    + (source.includes("let artistCompReportCache") ? "" : between(appSource, "let artistCompReportCache", "function requestArtistCompReport"))
    + between(appSource, "function activeMediaStatePolicy", "const CANDIDATE_TYPES")
    + (source.includes("const RAW_MEDIA_STATUSES") ? "" : between(appSource, "const RAW_MEDIA_STATUSES", "function activeMediaStatePolicy"))
    + between(appSource, "function rawMediaStatusKey", "function validMusicBrainzId")
    + between(appSource, "function albumHasStaticCover", "function artistAlbumBatchEligible")
    + between(appSource, "function compareCompReportGroups", "function albumOverride")
    + between(appSource, "function compareMediaNames", "const ALBUM_CATEGORY_CHOICES")
    + between(appSource, "function fallbackAlbumNameEvidence", "function albumFileListName")
    + between(appSource, "function compTrackStatusCounts", "function renderFallbackOverview"), context,
  );
  vm.runInContext(between(appSource, "function artistArtworkActive", "function activeArtworkDecision"), context);
  Object.assign(context, {
    compReportTrackIsOverridden: () => false, compTrackOverride: () => null,
    refreshDefaultArtistBatchSelection: () => false, renderCandidateLaunchControl() {},
  }, values);
  vm.runInContext(source, context);
  return context;
}

test("Apply IDs needs a clicked Album release and stays with its generated candidates only", () => {
  const state = {album: {id: "a", tracks: 2}, editorMode: "album", selectionRequest: 7};
  const review = {jobKind: "direct-musicbrainz", context: {album_id: "a", advanced_search: true},
    hoveredResult: 0, options: [{id: "first", album_choice_token: "one"}, {id: "second", album_choice_token: "two"}]};
  state.queuedDecision = review;
  const {appliedAlbumChoice, clearAlbumSearchSession} = load(
    between(operationsSource, "function clearAlbumSearchSession", "function skipAlbumSearch"),
    {state, activeArtworkDecision: () => state.queuedDecision});
  assert.equal(appliedAlbumChoice(), null);
  review.selectedResult = 1;
  assert.deepEqual({...appliedAlbumChoice()}, {id: "second", token: "two"});
  review.context.advanced_search = false;
  assert.equal(appliedAlbumChoice(), null);
  review.context.advanced_search = true;
  state.albumSearchChoice = {albumId: "a", request: 7, choice: appliedAlbumChoice()};
  state.albumSearchActive = true;
  state.queuedDecision = {jobKind: "scan", alternateRelease: "second"};
  assert.equal(appliedAlbumChoice().id, "second");
  state.queuedDecision = {jobKind: "comp"};
  assert.equal(appliedAlbumChoice(), null);
  state.queuedDecision = null;
  state.album.fallback = true;
  assert.equal(appliedAlbumChoice(), null);
  state.album.fallback = false;
  state.selectionRequest++;
  assert.equal(appliedAlbumChoice(), null);
  clearAlbumSearchSession(false);
  assert.equal(state.albumSearchChoice, null);
});

const libraryChangeFunctions = between(
  operationsSource,
  "let libraryChangePollTimer",
  "function componentPayload",
);

test("library change polling is quiet and updates the single Apply button", async () => {
  const responses = [
    {count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: true},
    {count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: false},
  ];
  const statuses = [];
  const buttons = {applyLibraryChanges: {}};
  let scheduled = null;
  const context = load(libraryChangeFunctions, {
    state: {},
    activeIndexJob: () => null,
    api: async () => responses.shift(),
    post: async () => ({state: "queued"}),
    $: id => buttons[id],
    setStatus: (message, type = "ready") => statuses.push({message, type}),
    auditEvent: () => {},
    setTimeout: callback => {
      scheduled = callback;
      return 1;
    },
    clearTimeout: () => {},
    document: {hidden: true, addEventListener: () => {}},
  });

  await context.checkLibraryChanges();
  assert.deepEqual(statuses, []);
  assert.equal(typeof scheduled, "function");
  await scheduled();
  assert.deepEqual(statuses, []);
  assert.equal(context.state.libraryChanges.checking, false);
  assert.equal(buttons.applyLibraryChanges.hidden, true);

  responses.push({count: 3, changed: 3, windows_changed: 2, membership: {}});
  await context.checkLibraryChanges();
  assert.equal(buttons.applyLibraryChanges.hidden, true);

  responses.push({count: 3, changed: 3, membership: {added: 1, moved: 1, removed: 1}});
  await context.checkLibraryChanges();
  assert.equal(buttons.applyLibraryChanges.hidden, false);
  assert.equal(buttons.applyLibraryChanges.textContent, "Apply Library Changes (3)");
  assert.equal(buttons.applyLibraryChanges.title, "1 added · 1 moved · 1 deleted");
});

test("library change probes are single-flight and exponentially bounded", async () => {
  const responses = [
    {count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: true},
    {count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: true},
    {count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: true},
    {count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: false},
  ];
  const timers = [];
  let calls = 0, releaseFirst;
  const firstResponse = new Promise(resolve => { releaseFirst = resolve; });
  const context = load(libraryChangeFunctions, {
    state: {jobs: []},
    activeIndexJob: () => null,
    api: async () => {
      calls += 1;
      return calls === 1 ? firstResponse : responses.shift();
    },
    post: async () => ({state: "queued"}),
    $: () => ({}), setStatus() {}, auditEvent() {}, clearTimeout() {},
    setTimeout: (callback, delay) => { timers.push({callback, delay}); return timers.length; },
    document: {hidden: false, addEventListener() {}},
  });

  const first = context.checkLibraryChanges();
  const duplicate = context.checkLibraryChanges();
  assert.equal(calls, 1, "overlapping callers share the active request");
  releaseFirst(responses.shift());
  await Promise.all([first, duplicate]);
  assert.deepEqual(timers.map(timer => timer.delay), [1000]);
  await timers[0].callback();
  assert.deepEqual(timers.map(timer => timer.delay), [1000, 2000]);
  await timers[1].callback();
  assert.deepEqual(timers.map(timer => timer.delay), [1000, 2000, 4000]);
  await timers[2].callback();
  assert.equal(context.state.libraryChanges.checking, false);
});

test("a low-priority library probe cannot overwrite interactive status", async () => {
  const statuses = [];
  const context = load(libraryChangeFunctions, {
    state: {launchActive: true, jobs: []},
    activeIndexJob: () => null,
    api: async () => ({count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: true}),
    post: async () => ({state: "queued"}),
    $: () => ({}), setStatus: (...values) => statuses.push(values), auditEvent() {},
    setTimeout: () => 1, clearTimeout() {},
    document: {hidden: false, addEventListener() {}},
  });
  await context.checkLibraryChanges();
  assert.deepEqual(statuses, []);
});

test("WebGUI defers the startup library check until idle and then checks hourly", async () => {
  const timers = [];
  let probes = 0;
  const context = load(libraryChangeFunctions, {
    state: {jobs: [], libraryLoading: true},
    api: async () => ({count: 0, added: 0, changed: 0, moved: 0, removed: 0, checking: false}),
    post: async () => { probes += 1; return {state: "queued"}; },
    $: () => ({}),
    setStatus: () => {},
    auditEvent: () => {},
    setTimeout: (callback, delay) => {
      timers.push({callback, delay});
      return timers.length;
    },
    clearTimeout: () => {},
    document: {hidden: false, addEventListener: () => {}},
  });

  assert.match(operationsSource, /scheduleLibraryChangeProbe\(LIBRARY_CHANGE_STARTUP_MS\)/);
  vm.runInContext("scheduleLibraryChangeProbe(LIBRARY_CHANGE_STARTUP_MS)", context);
  assert.equal(timers.length, 1);
  assert.equal(timers[0].delay, 10000);
  await timers[0].callback();
  assert.equal(probes, 0);
  assert.equal(timers.length, 2);
  assert.equal(timers[1].delay, 10000);
  context.state.libraryLoading = false;
  await timers[1].callback();
  assert.equal(probes, 1);
  assert.equal(timers[2].delay, 60 * 60 * 1000);
});

test("saving changed ignored folders immediately requests a change probe", () => {
  const saveSection = between(
    operationsSource,
    "async function saveCurrentSection",
    "function renderSection",
  );
  assert.match(saveSection, /ignoredBefore/);
  assert.match(saveSection, /section\.id === "library" && ignoredBefore !== ignoredAfter/);
  assert.match(saveSection, /await requestLibraryChangeProbe\(\)/);
});

const contextFunctions = between(
  appSource,
  "function albumInCurrentArtistContext",
  "function albumBannerKind",
);
const graphicalEnhancementFunctions = between(
  appSource,
  "const GRAPHICAL_ENHANCEMENT_DEFAULTS",
  "const state =",
);
const mediaStatusFunctions = between(
  appSource,
  "const RAW_MEDIA_STATUSES",
  "function validMusicBrainzId",
);
const indexProgressFunctions = between(
  operationsSource,
  "function activeIndexJob()",
  "async function performJobsPoll()",
);

test("catalog progress stays indeterminate and a paused index can be resumed", async () => {
  const statuses = [];
  const progressStyle = new Map();
  const status = {
    classList: {add: () => {}, remove: () => {}},
    style: {
      setProperty: (name, value) => progressStyle.set(name, value),
      removeProperty: name => progressStyle.delete(name),
    },
  };
  const button = {dataset: {}};
  const requests = [];
  const state = {
    jobs: [{
      id: "index-1", kind: "index", state: "running",
      progress: {phase: "indexing", completed: 64, total: 65, percentage: 98, total_known: false},
    }],
    indexStatus: {},
    indexActionPending: "",
  };
  const context = load(indexProgressFunctions, {
    state,
    renderApplyLibraryChanges() {},
    $: id => id === "indexStopProcess" ? button : status,
    setStatus: (message, type) => statuses.push({message, type}),
    post: async (path, body) => requests.push({path, body}),
    pollJobs: async () => {},
  });

  context.renderIndexProgress();
  assert.match(statuses.at(-1).message, /64 Albums indexed · discovering more…/);
  assert.doesNotMatch(statuses.at(-1).message, /98%/);
  assert.equal(progressStyle.has("--index-progress"), false);

  state.jobs[0].progress = {
    phase: "validating", completed: 64, total: 64, percentage: 99, total_known: true,
  };
  context.renderIndexProgress();
  assert.match(statuses.at(-1).message, /validating · 99% · 64\/~64 Albums/);
  assert.equal(progressStyle.get("--index-progress"), "99%");

  state.jobs[0].progress = {...state.jobs[0].progress,
    phase: "windows-reconciliation", message: "Applying published catalog evidence"};
  context.renderIndexProgress();
  assert.equal(statuses.at(-1).message, "Applying published catalog evidence");
  assert.equal(progressStyle.has("--index-progress"), false);

  state.jobs[0].state = "paused";
  context.renderIndexProgress();
  assert.match(statuses.at(-1).message, /index paused · 64 Albums checkpointed · Resume to continue/);
  assert.doesNotMatch(statuses.at(-1).message, /discovering more/);
  assert.equal(button.hidden, false);
  assert.equal(button.textContent, "RESUME INDEX");
  assert.equal(button.dataset.action, "resume");
  assert.equal(button.disabled, false);
  assert.equal(state.indexJobId, "index-1");

  await context.runIndexControl();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].path, "/api/jobs/action");
  assert.equal(requests[0].body.action, "retry");
  assert.equal(requests[0].body.id, "index-1");
  assert.equal(state.indexActionPending, "");
  assert.equal(button.textContent, "RESUME INDEX");

  state.jobs[0].state = "running";
  context.renderIndexProgress();
  assert.equal(button.dataset.action, "stop");
  assert.equal(button.textContent, "STOP INDEX");
  await context.runIndexControl();
  assert.equal(requests[1].body.action, "cancel");
  assert.equal(requests[1].body.id, "index-1");
});

test("a published Full Refresh displays ready before the index worker returns", () => {
  const statuses = [];
  const button = {dataset: {}};
  const status = {classList: {remove() {}}, style: {removeProperty() {}}};
  const state = {jobs: [{
    id: "index", kind: "index", state: "running", payload: {mode: "full"},
    progress: {phase: "published", completed: 3894, total: 3894, percentage: 100, total_known: true, errors: 0},
  }]};
  const context = load(indexProgressFunctions, {
    state, renderApplyLibraryChanges() {},
    $: id => id === "indexStopProcess" ? button : status,
    setStatus: (...args) => statuses.push(args),
  });

  context.renderIndexProgress();
  context.renderIndexProgress();
  assert.deepEqual(statuses, [["PostgreSQL catalog published · 3894 Albums · 0 errors", "ready"]]);
  assert.equal(button.hidden, true);

  state.jobs[0].payload.mode = "incremental";
  context.renderIndexProgress();
  assert.equal(statuses.at(-1)[1], "busy");
  assert.equal(button.hidden, false, "shared reconciliation can still be in progress");
});

test("opposing Album overrides use their own dark-grey filter and never inflate Bypassed", () => {
  const album = {id: "album-1", album_mbid: "release-1", status: "partial"};
  const state = {albumOverrides: new Map([["album-1", {writer: "windows"}]])};
  const context = load(mediaStatusFunctions, {
    state,
    albumOverride: item => state.albumOverrides.get(item.id),
  });

  assert.equal(context.rawMediaStatusKey(album), "partial");
  assert.equal(context.mediaStatusKey(album), "overridden");
  assert.equal(context.mediaStatusKey({
    ...album, missing_artist_art: true, list_status_key: "incomplete",
  }), "incomplete");
  assert.equal(context.mediaStatusColor("override"), "#6b737b");
  assert.match(appSource, /applyAlbumFileListName\(button, album, child \? state\.artist : null\)/);
  assert.match(appSource, /item\.has_albums_remaining === true/);
  assert.match(appSource, /classifyMediaState\("artist", evidence\)\.ui_status_key/);
  assert.match(appSource, /artist\.missing_artist_art = missing/);
  assert.match(cssSource, /\.fallback-library-track\.opposing-track-override\{filter:grayscale/);
  assert.match(cssSource, /\.fallback-track\.opposing-track-override\{border-color:var\(--media-state-dark-grey/);
  assert.doesNotMatch(appSource, /counts\.set\("bypassed", \(counts\.get\("bypassed"\) \|\| 0\) \+ overrideCount\)/);
});

test("sharing OFF hides OVERRIDE presentation without changing coordination evidence", () => {
  const album = {id: "album-1", album_mbid: "release-1", status: "partial"};
  const evidence = new Map([["album-1", {writer: "windows", event_id: "verified"}]]);
  const state = {albumOverrides: evidence};
  const context = load(mediaStatusFunctions, {
    state,
    classificationSharing: false,
    albumOverride: item => evidence.get(item.id),
  });
  assert.equal(context.mediaStatusKey(album), "partial");
  assert.equal(state.server.media_classification.enabled.album_name_override, true);
  assert.equal(evidence.get("album-1").event_id, "verified");
  state.server.media_classification.sharing_enabled = true;
  assert.equal(context.mediaStatusKey(album), "overridden");
});

test("Media Filter uses the eight typed schema indicators and settings order", () => {
  const context = load(mediaStatusFunctions, {state: {}, albumOverride: () => null});
  const rows = () => Array.from(context.keyIndicatorRows(), row => row.key);
  assert.deepEqual(rows(), ["artist_missing_art", "album_name_override", "album_name_missing_art",
    "album_name_mismatched", "album_name_comp_pending", "album_name_cover_present",
    "album_name_error", "artist_complete"]);
  assert.match(appSource, /"Artist, Album & Comp State"/);
  assert.match(appSource, /\["Unprocessed", projection\.unprocessed/);
  assert.match(appSource, /\["Artists Album Count", projection\.total/);
  const settings = context.state.server.media_classification;
  settings.enabled.album_name_error = false;
  settings.ranks.artist_complete = -1;
  assert.equal(rows().length, 7);
  assert.equal(rows()[0], "artist_complete");
  assert.equal(context.rawMediaStatusKey({status: "artistBypass"}), "bypassed");
  assert.equal(context.classifyMediaState("artist", []).key, "");
});
test("configurable Artist rank applies before legacy color expectations", () => {
  const context = load(mediaStatusFunctions, {state: {}, albumOverride: () => null});
  assert.equal(context.mediaStatusKey({
    status: "incomplete", missing_artist_art: true, has_albums_remaining: true,
  }), "bypassed");
  assert.equal(context.mediaStatusKey({
    status: "incomplete", missing_artist_art: true, has_albums_remaining: false,
  }), "bypassed");
  assert.equal(context.mediaStatusKey({
    status: "partial", missing_artist_art: true, has_albums_remaining: false,
  }), "bypassed");
});

test("Artist album count ranks enabled ARTIST and ALBUM rules independently of the name", () => {
  const context = load(mediaStatusFunctions, {state: {}, albumOverride: () => null});
  const settings = context.state.server.media_classification;
  const count = artist => context.artistFileListName(artist, settings, ["ARTIST", "ALBUM"]);
  const artist = {missing_artist_art: false, has_album_cover: true, has_embedding_issues: true};
  assert.equal(context.artistFileListName(artist, settings).key, "");
  assert.equal(count(artist).key, "album_name_mismatched");
  settings.ranks.album_name_cover_present = 0;
  assert.equal(count(artist).key, "album_name_cover_present");
  settings.enabled.album_name_cover_present = false;
  assert.equal(count(artist).key, "album_name_mismatched");
  settings.disabled.key_name = true;
  assert.equal(count(artist).hex, "");
});

test("Artist names use ranked Album evidence after Artist Art is saved", () => {
  const context = load(mediaStatusFunctions, {state: {}, albumOverride: () => null});
  const settings = context.state.server.media_classification;
  const artist = {
    missing_artist_art: true, has_missing_album_art: true, has_embedding_issues: true,
    all_albums_complete_or_overridden: false,
  };
  const display = () => context.artistDisplayNameRule(artist, settings);
  assert.equal(display().key, "artist_missing_art");
  artist.missing_artist_art = null;
  assert.equal(display().key, "");
  artist.missing_artist_art = false;
  const count = context.artistFileListName(artist, settings, ["ARTIST", "ALBUM"]);
  assert.equal(display().hex, count.hex);
  assert.equal(display().key, "album_name_missing_art");
  assert.equal(context.artistFileListName(artist, settings).key, "");
  settings.ranks.album_name_mismatched = 0;
  assert.equal(display().key, "album_name_mismatched");
  settings.enabled.album_name_mismatched = false;
  assert.equal(display().key, "album_name_missing_art");
  artist.has_album_cover = true;
  settings.ranks.album_name_cover_present = 0;
  settings.types.album_name_cover_present = "ARTIST";
  assert.equal(display().key, "");
  settings.types.album_name_cover_present = "ALBUM";
  assert.equal(display().key, "album_name_cover_present");
  artist.all_albums_complete_or_overridden = true;
  assert.equal(display().key, "artist_complete");
  settings.disabled.key_name = true;
  assert.equal(display().hex, "");
});

test("Unprocessed is raw Artist Album inventory, not ranked NAME or override", () => {
  const context = load(mediaStatusFunctions, {
    state: {}, albumOverride: album =>
      album.override_writer === "windows" ? {writer: "windows"} : null,
  });
  const albums = [
    {status: "unprocessed", cover: "cover.webp", static_cover_found: false},
    {status: "unprocessed", cover: "cover.jpg", static_cover_found: true},
    {status: "unprocessed", override_writer: "windows"},
    {status: "processed", cover: "cover.jpg"},
    {status: "incomplete", cover: "cover.webp"},
  ];
  assert.equal(context.unprocessedInventoryCount(albums), 2);
  assert.equal(context.classifyMediaState("album", ["missing_art"]).ui_status_key, "bypassed");
  assert.match(
    between(appSource, "function mediaFilterProjection", "function artistOverviewAlbums"),
    /unprocessed: unprocessedInventoryCount\(albums\)/,
  );
});

test("Media Classification Table renders five columns, live settings and non-counted controls", () => {
  const keySource = between(appSource, "function mediaStatusKeyProjection", "function updateBiographyToggle");
  const node = (tag, className, text) => ({
    tag, className, text, style: {}, children: [], dataset: {},
    append(...children) { this.children.push(...children); },
  });
  const host = node("div");
  const context = load(keySource, {
    $: () => host, node, clear: item => { item.children = []; },
    albumDisplayBannerKind: () => "artist",
    mediaFilterProjection: () => ({counts: new Map([["artist_missing_art", 2]])}),
    albumCardState: () => ({
      dots: [["#F4CC4D", "No cover", "", false, "dot_default"]],
      frameRule: {condition: "frame_default"},
    }),
  });
  context.renderAlbumStatusKey([{}], {});
  const column = number => host.children[1].children[number];
  const entry = (number, key) => column(number).children.find(row => row.dataset.classificationId === key);
  const count = (number, key) => entry(number, key).children[0].children[1]?.text;
  assert.equal(host.children[0].children[0].text, "Media Classification Table");
  assert.deepEqual(Array.from(host.children[1].children, row => row.children[0].text),
    ["KEY NAME / TRACK INDICATORS", "STATUS DOTS", "ALBUM CARD FRAMES", "BANNERS", "COMP TRACK ROWS"]);
  assert.equal(count(0, "artist_missing_art"), "2");
  assert.equal(count(0, "key_name"), undefined);
  assert.equal(count(1, "dot_default"), "1");
  assert.match(entry(1, "dot_animated_webp").children[1].text, /BLINKING/);
  assert.match(entry(1, "dot_override").children[1].text, /BLINKING/);
  assert.equal(count(2, "frame_default"), "1");
  const labels = (number, key) => entry(number, key).children[0].children[0].children[0].children;
  assert.deepEqual(Array.from(labels(2, "frame_default").filter(part => part.style.color), part => part.style.color), ["#F4CC4D", "#FB46EC"]);
  assert.equal(labels(4, "comp_default").at(-1).text, "MAGENTA");

  const settings = context.state.server.media_classification;
  settings.banners.compiled = {name: "New name", background: "#102030", frame: "#405060", letters: "#708090"};
  settings.colors.comp_error = ["#123ABC"];
  context.state.server.album_status_key.baseline_colors = mediaClassificationContract.defaults.colors;
  settings.sharing_enabled = false;
  context.renderAlbumStatusKey([{}], {});
  assert.equal(entry(1, "dot_override"), undefined);
  assert.equal(entry(4, "comp_override"), undefined);
  assert.equal(labels(4, "comp_error").at(-1).text, "RED");
  assert.equal(labels(4, "comp_error").at(-1).title, "#123ABC");
  assert.deepEqual(labels(3, "compiled")[0].style, {
    backgroundColor: "#102030", borderColor: "#405060", color: "#708090",
  });
});
const albumBannerFunctions = between(
  appSource,
  "function opposingAlbumOverride",
  "function mediaStatusKey",
) + between(
  appSource,
  "function albumBannerKind",
  "function applyAlbumCoordination",
);

test("shared release types outrank secondary-credit banners", () => {
  const context = load(albumBannerFunctions, {});
  assert.equal(context.albumBannerKind({album_mbid: "release", featured: true, soundtrack: true}, {}), "soundtrack");
  assert.equal(context.albumBannerKind({album_mbid: "release", featured: true, various_artists: true}, {}), "various");
  assert.equal(context.albumBannerKind({album_mbid: "release", featured: true}, {}), "featuring");
  assert.equal(context.albumBannerKind({album_mbid: "release"}, {}), "artist");
});

test("WebGUI banner follows the Windows category rule when a release ID is missing", () => {
  const context = load(albumBannerFunctions, {});
  const guest = {featured: true, album_mbid: ""};
  assert.equal(context.albumBannerKind({...guest, library_group: "artist"}, {}), "featuring");
  assert.equal(context.albumBannerKind({library_group: "artist"}, {}), "artist");
  assert.equal(context.albumBannerKind({...guest, library_group: "artist", soundtrack: true}, {}), "soundtrack");
  assert.equal(context.albumBannerKind({...guest, library_group: "various-artists"}, {}), "various");
  assert.equal(context.albumBannerKind({...guest, library_group: "soundtracks"}, {}), "soundtrack");
  assert.equal(context.albumBannerKind({...guest, library_group: "fallback"}, {}), "compiled");
  assert.equal(context.albumBannerKind({...guest, library_group: "misc-curated", album_mbid: "release"}, {}), "compiled");
  assert.equal(context.albumBannerKind({...guest, library_group: "misc-undefined", album_mbid: " "}, {}), "compiled");
  assert.equal(context.albumBannerKind({...guest, library_group: "misc-undefined", album_mbid: "release"}, {}), "featuring");
});
const coordinationFunctions = between(
  appSource,
  "function applyAlbumCoordination",
  "function albumCardState",
);
const publishAlbumStatusFunction = between(appSource, "function publishAlbumStatus", "async function loadLibrary");
const opposingThumbnailFunctions = publishAlbumStatusFunction + between(
  operationsSource,
  "async function refreshOpposingAlbumThumbnails",
  "async function refreshQueuedAlbumAfterSave",
);
const hydrateFunction = between(
  appSource,
  "async function hydrateArtistThumbnails",
  "async function chooseArtist",
);
const artistAlbumStatusFunction = between(
  appSource,
  "function artistAlbumNeedsEmbeddingCheck",
  "async function chooseArtist",
);
const queuedAlbumFunction = between(
  operationsSource,
  "async function focusQueuedAlbum",
  "async function submitQueuedDecision",
);
const submitQueuedDecisionFunction = between(
  operationsSource,
  "async function submitQueuedDecision",
  "async function selectExistingMusicBrainzArtwork",
);
const compDecisionFunctions = between(
  appSource,
  "function currentCompSelectionScope",
  "function currentCandidate",
) + "\n" + between(
  operationsSource,
  "function uploadedCompArtwork",
  "function useUploadedArtwork",
);
const editableArtworkFunctions = compDecisionFunctions + "\n" + between(
  appSource,
  "function editableArtworkSource",
  "function renderLibrary",
);
const compTrackStatusFunction = between(
  appSource,
  "function normalizedCompTrackStatus",
  "function renderLibraryContents",
);
const queuedCandidateSelectionFunctions = between(
  appSource,
  "function candidateSelectionKey",
  "const RAW_MEDIA_STATUSES",
) + "\n" + between(
  operationsSource,
  "function queuedCandidate",
  "function clearQueuedDecision",
) + "\n" + between(
  operationsSource,
  "async function presentQueuedCandidates",
  "async function presentQueuedMusicBrainz",
);
const writeArtworkFunction = compDecisionFunctions + "\n" + between(
  operationsSource,
  "async function writeArtwork",
  "const previewReview",
) + "\n" + between(
  operationsSource,
  "function refreshCompLibraryStatus",
  "function assignVisibleCompTrackStatus",
);
const writeArtworkOnceFunction = between(
  operationsSource,
  "async function writeArtworkOnce",
  "const previewReview",
);
const compThumbnailFunctions = compDecisionFunctions + "\n" + between(
  operationsSource,
  "function compContextActive",
  "function coverPayload",
);
const coverPayloadFunction = between(
  operationsSource,
  "function coverPayload",
  "async function writeArtwork",
);
const upscalePreviewStatusFunction = between(
  appSource,
  "function upscalePreviewStatus",
  '$("upscaleButton").addEventListener',
);
const launchArtistFunction = between(
  operationsSource,
  "async function launchArtist",
  "async function enqueueComp",
);
const compSwapFunctions = between(appSource, "function compTrackPresentationWriter", "function albumCardState");
const launchCompFunctions = compSwapFunctions + between(
  operationsSource,
  "async function enqueueComp",
  "async function stageAlbum",
);
const lowerLaunchFunction = between(
  operationsSource,
  "async function launchCandidateWork",
  "async function stageAlbum",
);
const queuedMusicBrainzFunction = between(
  operationsSource,
  "async function presentQueuedMusicBrainz",
  "function renderQueue",
);
const renderJobFunction = between(
  operationsSource,
  "async function renderJob",
  "function settingValue",
);
const reviewJobFunction = between(
  operationsSource,
  "async function reviewJob",
  "async function renderJob",
);
const renderMusicBrainzFunction = between(
  appSource,
  "function musicBrainzFamilyKey",
  "function renderQueuedCompTools",
);
const sourceKeyFunction = between(
  appSource,
  "function sourceKey",
  "function candidateKind",
);
const renderQueueFunction = between(
  operationsSource,
  "function renderQueue",
  "async function refreshCompletedAlbum",
);
const refreshCompletedAlbumFunction = publishAlbumStatusFunction + between(
  operationsSource,
  "async function refreshCompletedAlbum",
  "async function refreshOpposingAlbumThumbnails",
);
const processingStatusFunctions = between(
  operationsSource,
  "const processingKinds",
  'document.addEventListener("click", event => {',
);
const pollJobsFunction = processingStatusFunctions + "\nrenderProcessingStatus = () => {};\n" + between(
  operationsSource,
  "function renderApplyLibraryChanges",
  "async function checkLibraryChanges",
) + between(
  operationsSource,
  "let jobsPolling",
  "async function reviewJob",
) + between(
  operationsSource,
  "function finishQueuedCompWrite",
  "async function prepareCompThumbnail",
);
const sharedStatePollFunctions = between(
  operationsSource,
  "let sharedStatePolling",
  "function indexControlIntent",
);
const stageAlbumFunction = between(
  operationsSource,
  "function clearAlbumSearchSession",
  "function skipAlbumSearch",
) + "\n" + between(
  operationsSource,
  "async function stageAlbum",
  "async function queueAction",
);
const statusFunctions = between(
  appSource,
  "function setStatus",
  "async function api",
);
const heroPortraitFunction = between(
  appSource,
  "function renderHeroPortrait",
  "function renderArtistInfoVisibility",
);
const uploadedArtworkFunction = between(
  operationsSource,
  "function useUploadedArtwork",
  '$("uploadArtwork").addEventListener',
);
const albumSummaryFunctions = mediaStatusFunctions + "\n" + between(
  appSource,
  "function albumOverride",
  "function renderAlbumStatusKey",
);
const albumCardPresentationFunctions = between(
  appSource,
  "function albumEmbedIsStaged",
  "function syncSelectedArtistStatus",
);
const artistAggregateFunctions = between(
  appSource,
  "function artistOverviewAlbums",
  "function artistFileListAlbum",
) + "\n" + albumSummaryFunctions;

test("uploaded Artist Art starts blue while retaining explicit pink role choice", () => {
  const state = {editorMode: "artist", candidates: [], radioBanner: true};
  const selections = [];
  let renders = 0;
  const context = load(uploadedArtworkFunction, {
    state,
    activeArtworkDecision: () => null,
    compContextActive: () => false,
    renderCandidates: () => { renders += 1; },
    selectCandidate: (candidate, role) => selections.push([candidate, role]),
  });
  const candidate = {name: "Uploaded banner-shaped image"};

  context.useUploadedArtwork(candidate);

  assert.equal(candidate.kind, "artist");
  assert.equal(state.candidates[0], candidate);
  assert.deepEqual(selections, [[candidate, "artist"]]);
  assert.equal(renders, 1);
  assert.match(appSource, /Every Artist Art candidate can be[\s\S]*candidate-radio artist[\s\S]*candidate-radio banner/);
  assert.doesNotMatch(appSource, /function candidateBanner\(/);
});

test("Artist Art LAUNCH and STOP own only Artist provider discovery", async () => {
  const source = between(operationsSource, "async function activateCandidateWork", "async function activateCompTrackWork");
  const state = {
    editorMode: "artist", workspace: "enhance", compReportVisible: false, searchRequest: 1,
    albumSearchActive: true, queuedDecisionPending: true, launchActive: true,
  };
  let searchSignal;
  const context = load(source, {
    state, AbortController, setStatus() {},
    searchArtist(signal) {
      searchSignal = signal;
      return new Promise(resolve => signal.addEventListener("abort", resolve, {once: true}));
    },
    stopCandidateWork() { throw new Error("Artist Art stopped Album or COMP work"); },
  });
  const launch = context.activateCandidateWork();
  assert.equal(searchSignal.aborted, false);
  await context.activateCandidateWork();
  await launch;
  assert.equal(searchSignal.aborted, true);
  assert.equal(state.artistArtSearch, null);
  assert.equal(state.launchActive, true);
  assert.equal(state.queuedDecisionPending, true);
});

test("Artist metadata rerenders retain the visible portrait element", () => {
  let replacement = null;
  const current = {
    tagName: "IMG",
    className: "hero-portrait",
    alt: "",
    src: "/artist.jpg",
    getAttribute: name => name === "src" ? "/artist.jpg" : null,
    replaceWith: value => { replacement = value; },
  };
  const context = load(heroPortraitFunction, {
    $: id => {
      assert.equal(id, "heroPortrait");
      return current;
    },
    image: () => { throw new Error("unchanged portrait must not be replaced"); },
    node: () => { throw new Error("unchanged portrait must not become a placeholder"); },
  });

  context.renderHeroPortrait({name: "Test Artist", portrait: "/artist.jpg"});

  assert.equal(replacement, null);
  assert.equal(current.className, "hero-portrait");
  assert.equal(current.alt, "Test Artist artist image");
});
const stageAllAlbumsFunction = between(
  operationsSource,
  "async function stageAllArtistAlbums",
  '$("embedAllAlbums")',
);
const albumEligibilityFunctions = between(
  appSource,
  "function validMusicBrainzId",
  "function markSelectedArtist",
);
const artistMetadataFunction = between(
  appSource,
  "async function loadArtistMetadata",
  "async function searchArtist",
);
const clearFocusFunction = between(
  appSource,
  "function clearFocusCandidates",
  "function resetFocusAdjustments",
);
const chooseAlbumFunction = publishAlbumStatusFunction + between(
  appSource,
  "async function chooseAlbum",
  "async function selectFallbackTrack",
);
const chooseArtistFunction = between(
  appSource,
  "async function chooseArtist",
  "async function chooseAlbum",
);
const compReportOrderFunction = between(
  appSource,
  "function compareCompReportGroups",
  "function albumOverride",
);
const artistCompReportFunction = compReportOrderFunction + "\n" + between(
  appSource,
  "let artistCompReportCache",
  "async function probeArtistCompStatuses",
);
const renderArtistCompReportFunction = compTrackStatusFunction + "\n" + between(
  appSource,
  "function compReportSaveControl",
  "function closeArtistCompReport",
);
const repairArtistCompFunction = between(
  appSource,
  "async function repairArtistComp",
  "function renderSources",
);
const repairFallbackFunction = between(
  operationsSource,
  "async function repairFallback",
  "const quickPreview",
);

test("Artist Overview primes COMP Report without a second library request", async () => {
  let apiCalls = 0;
  const state = {
    selectionRequest: 7,
    compStatusRequest: 0,
    artist: {id: "artist-1"},
    compAlbums: [{id: "comp-1", name: "Compilation", tracks: [{key: "track-1", status: "blue"}]}],
    compGroups: [],
  };
  const context = load(artistCompReportFunction, {
    state,
    api: async () => { apiCalls += 1; throw new Error("duplicate library request"); },
    syncSelectedArtistStatus() {}, refreshLibraryArtistRow() {}, renderCompReportButtonState() {},
    async probeArtistCompStatuses() {},
  });

  await context.precompileArtistCompReport("artist-1", 7);
  const groups = await context.requestArtistCompReport("artist-1");

  assert.equal(apiCalls, 0);
  assert.equal(state.compGroups[0].id, "comp-1");
  assert.deepEqual(JSON.parse(JSON.stringify(groups)), JSON.parse(JSON.stringify(state.compGroups)));
  assert.notEqual(state.compGroups[0].tracks[0], state.compAlbums[0].tracks[0]);
});

test("Artist selection verifies recorded COMP frames with the report closed", async () => {
  let release;
  const reply = new Promise(resolve => { release = resolve; });
  const requested = [], rendered = [], statuses = [];
  const state = {
    selectionRequest: 7, compStatusRequest: 0, compReportRequest: 0,
    artist: {id: "artist-1"}, compReportVisible: false, compGroups: [],
    compAlbums: [{id: "comp-1", name: "Compilation", tracks: [
      {key: "recorded", status: "checking", completed: true},
      {key: "pending", status: "blue", completed: false},
    ]}],
  };
  const context = load(artistCompReportFunction + between(
    appSource, "async function probeArtistCompStatuses", "async function selectArtistCompTrack",
  ), {
    state, api: async url => { requested.push(url); return reply; },
    applyCompTrackStatus: Object.assign,
    syncSelectedArtistStatus() {}, refreshLibraryArtistRow() {}, renderCompReportButtonState() {},
    renderHero() { rendered.push(state.compGroups[0].tracks.map(track => track.status)); },
    setStatus(value) { statuses.push(value); },
  });

  const preload = context.precompileArtistCompReport("artist-1", 7);
  const concurrentPreload = context.probeArtistCompStatuses({overview: true});
  assert.deepEqual(requested, ["/api/fallback/track-status?id=comp-1&key=recorded"]);
  release({status: "green"});
  await Promise.all([preload, concurrentPreload]);

  assert.deepEqual(rendered.at(-1), ["green", "blue"]);
  assert.equal(state.compReportVisible, false);
  assert.deepEqual(statuses, []);
});

test("opening an Artist COMP report checks pending tracks during an overview probe", async () => {
  let release;
  const overviewReply = new Promise(resolve => { release = resolve; });
  const requested = [];
  const pending = {key: "pending", status: "blue", completed: false};
  const state = {
    selectionRequest: 7, compStatusRequest: 0, compReportRequest: 1, artist: {id: "artist-1"},
    compReportVisible: true, compGroups: [{id: "comp-1", tracks: [
      {key: "recorded", status: "checking", completed: true}, pending,
    ]}],
  };
  const context = load(artistCompReportFunction + between(
    appSource, "async function probeArtistCompStatuses", "async function selectArtistCompTrack",
  ), {
    state,
    api: async url => {
      requested.push(url);
      if (requested.length === 1) return overviewReply;
      return url.endsWith("pending") ? {status: "blue", artwork_present: true} : {status: "green"};
    },
    applyCompTrackStatus: Object.assign,
    syncSelectedArtistStatus() {}, refreshLibraryArtistRow() {}, renderLibrary() {}, renderArtistCompReport() {}, renderHero() {}, setStatus() {},
  });
  const overview = context.probeArtistCompStatuses({overview: true});
  await context.probeArtistCompStatuses();
  release({status: "green"});
  await overview;
  assert.equal(requested.filter(url => url.endsWith("pending")).length, 1);
  assert.deepEqual(pending, {key: "pending", status: "blue", completed: false, artwork_present: true});
});

test("completed projected Album refreshes the visible Artist state", async () => {
  const calls = [];
  let synced = 0;
  const state = {
    artist: {id: "visible-artist", status: "partial", albums: [{id: "shared-album"}]},
    album: {id: "shared-album"}, compAlbums: [],
    albumsIndex: [{id: "shared-album", list_status_key: "bypassed"}],
    albumLibraryMatches: [{id: "shared-album", list_status_key: "bypassed"}],
  };
  const context = load(refreshCompletedAlbumFunction, {
    state,
    albumInCurrentArtistContext: id => id === "shared-album",
    api: async path => {
      calls.push(path);
      if (path.startsWith("/api/album"))
        return {id: "shared-album", artist_id: "physical-owner", status: "processed",
          list_status_key: "albumsComplete", tracks: 12, embedded: 12, embedded_validation: "verified"};
      if (path.startsWith("/api/artist/overview"))
        return {artist: {id: "visible-artist", status: "processed", albums: [{id: "shared-album"}]}, comp_albums: []};
      throw new Error(path);
    },
    syncSelectedArtistStatus: () => { synced += 1; },
    renderLibrary() {}, renderHero() {}, renderPanes() {}, renderReview() {},
  });

  await context.refreshCompletedAlbum("shared-album");

  assert.equal(state.artist.id, "visible-artist");
  assert.equal(state.artist.status, "processed");
  assert.equal(state.artist.albums[0].embedded, 12);
  assert.equal(state.albumsIndex[0].list_status_key, "albumsComplete");
  assert.equal(state.albumLibraryMatches[0].list_status_key, "albumsComplete");
  assert.equal(state.album.embedded_validation, "verified");
  assert.equal(synced, 1);
  assert.equal(calls[1], "/api/artist/overview?id=visible-artist");
});

test("COMP artwork source labels map to the Windows source counters", () => {
  const context = load(sourceKeyFunction, {SOURCES: [
    ["Amazon", "amazon"], ["MusicBrainz", "musicbrainz"], ["Discogs", "discogs"], ["Fanart.tv", "fanart"],
  ]});
  assert.equal(context.sourceKey("MB / CAA"), "musicbrainz");
  assert.equal(context.sourceKey("MusicBrainz"), "musicbrainz");
  assert.equal(context.sourceKey("CoverArt"), "coverartarchive");
  assert.equal(context.sourceKey("Cover Art Archive"), "coverartarchive");
  assert.deepEqual(
    Array.from(context.distinctDiagnostics([
      ["musicbrainz", "policy-filtered"],
      ["musicbrainz", "policy-filtered"],
      {source: "amazon", message: "HTTP 503"},
    ])),
    ["musicbrainz · policy-filtered", "amazon · HTTP 503"],
  );
  assert.equal(context.sourceDiagnosticStatus([["amazon", "Amazon Store search returned HTTP 503"]], "amazon").status, "unavailable");
  assert.equal(context.sourceDiagnosticStatus([["discogs", "policy-filtered: Short side is below the global minimum"]], "discogs").status, "filtered");
  assert.equal(context.sourceDiagnosticStatus(["Fanart.tv: request failed (ConnectionError)"], "fanart").status, "unavailable");
  // The existing Settings order cards are the single source of counts and modes.
  assert.match(operationsSource, /configuredArtist && albumEnabled \? "Artist \/ Album"/);
  assert.match(operationsSource, /configuredArtist \? "Artist-Only" : albumEnabled \? "Album-Only" : "Deactivated"/);
  assert.match(operationsSource, /node\("span", "settings-search-glyph", "🔍"\)/);
  assert.match(operationsSource, /node\("span", "source-status-radio"\)/);
  assert.match(operationsSource, /state\.sourceCounts\.artist\?\.\[key\]/);
  assert.match(operationsSource, /state\.sourceCounts\.cover\?\.\[key\]/);
  assert.match(cssSource, /\.settings-source-mode\.mode-artist-album\{color:var\(--green\)/);
  assert.match(cssSource, /\.settings-source-mode\.mode-artist-only\{color:var\(--pink\)/);
  assert.match(cssSource, /\.settings-source-mode\.mode-album-only\{color:#ff9738/);
  assert.match(cssSource, /\.settings-source-mode\.mode-deactivated\{color:var\(--danger\)/);
  assert.match(appSource, /button\.title = runtime\.message \|\| label/);
  assert.doesNotMatch(indexSource, /id="(?:sourceDetails|candidateFindings|toggleCandidateFindings)"/);
});

test("Chalk theme reaches library and action surfaces through palette variables", () => {
  assert.match(cssSource, /html\[data-theme=chalk\]\{[^}]*--violet:[^;}]+;[^}]*--yellow:[^;}]+;[^}]*--danger:/);
  assert.match(cssSource, /html\[data-theme=chalk\]\{--window:#17131b;--panel:#25202a;--card:#302a35/);
  assert.match(cssSource, /html\[data-theme=chalk\] body\{[^}]*url\('\/assets\/chalk-texture\.svg'\)/);
  assert.match(cssSource, /html\[data-theme=chalk\] :is\([^}]*url\('\/assets\/chalk-texture\.svg'\)/);
  assert.match(cssSource, /html\[data-theme=chalk\] :is\(\.source-card,[^}]*\{box-shadow:inset/);
  assert.match(cssSource, /\.library-list\{background:var\(--panel\)\}/);
  assert.match(cssSource, /\.header-actions button,[^{]*\{border-color:var\(--line\);background:var\(--card\);color:var\(--text\)\}/);
  assert.match(cssSource, /\.workspace-dialog,\.embed-summary\{background:var\(--panel\);color:var\(--text\)\}/);
  assert.match(cssSource, /\.review-actions \.action-purple\{border-color:var\(--violet\);background:color-mix/);
  assert.match(cssSource, /\.overview-actions #embedAllAlbums\{border-color:var\(--yellow\);background:color-mix/);
});

function queuedContext({groups, album, artistResponse}) {
  const originalArtist = {id: "projected-artist", albums: []};
  const decision = {context: {album_id: album.id}, jobKind: "comp"};
  const calls = [];
  const values = {
    state: {
      artist: originalArtist,
      album: null,
      compAlbums: groups,
      compGroups: [],
      compReportVisible: false,
      compTrack: null,
      editorMode: "artist",
      queuedDecision: decision,
      selectionRequest: 0,
    },
    api: async path => {
      calls.push(path);
      if (path.startsWith("/api/album")) return album;
      if (path.startsWith("/api/artist")) return {artist: artistResponse, comp_albums: []};
      throw new Error(`unexpected API call: ${path}`);
    },
    markSelectedAlbum() {},
    renderLibrary() {},
    renderHero() {},
    renderSources() {},
    renderCandidates() {},
    renderWorkspace() {},
    loadArtistMetadata() {},
  };
  const context = load(contextFunctions + queuedAlbumFunction, values);
  return {context, decision, originalArtist, calls};
}

test("queued COMP album retains its projected artist context", async () => {
  const album = {id: "comp-1", artist_id: "physical-owner", album_mbid: "release"};
  const fixture = queuedContext({
    groups: [{id: "comp-1", tracks: []}],
    album,
    artistResponse: {id: "physical-owner", albums: []},
  });

  assert.equal(fixture.context.albumInCurrentArtistContext("comp-1"), true);
  await fixture.context.focusQueuedAlbum(fixture.decision);

  assert.equal(fixture.context.state.artist, fixture.originalArtist);
  assert.equal(fixture.calls.filter(path => path.startsWith("/api/artist")).length, 0);
});

test("queued album for another artist still changes artist context", async () => {
  const replacement = {id: "other-artist", albums: []};
  const fixture = queuedContext({
    groups: [{id: "different-comp", tracks: []}],
    album: {id: "other-album", artist_id: "other-artist", album_mbid: "release"},
    artistResponse: replacement,
  });

  await fixture.context.focusQueuedAlbum(fixture.decision);

  assert.equal(fixture.context.state.artist, replacement);
  assert.equal(fixture.calls.filter(path => path.startsWith("/api/artist")).length, 1);
});

test("queued Artist scan keeps the full Artist Album selection visible", async () => {
  const decision = {
    context: {album_id: "album-1"},
    jobKind: "scan",
    payload: {artist_id: "artist-1", album_ids: ["album-1", "album-2"]},
  };
  const selected = new Set(["stale"]);
  const state = {
    artist: {id: "artist-1", albums: [{id: "album-1"}, {id: "album-2"}]},
    artistMetadata: null, album: null, compAlbums: [], compGroups: [],
    compReportVisible: false, compTrack: null, editorMode: "artist",
    fallbackTracks: [], fallbackTrack: null, upscalePreview: null,
    workspace: "find", libraryMode: "albums", mediaSelected: selected,
    queuedDecision: decision, selectionRequest: 0,
  };
  const context = load(contextFunctions + queuedAlbumFunction, {
    state,
    api: async path => {
      assert.match(path, /^\/api\/album\?id=album-1$/);
      return {id: "album-1", artist_id: "artist-1", album_mbid: "release", candidates: []};
    },
    renderLibrary() {}, renderHero() {}, renderSources() {}, renderCandidates() {}, renderWorkspace() {},
    loadArtistMetadata() {}, markSelectedAlbum() {},
  });

  await context.focusQueuedAlbum(decision);

  assert.equal(state.libraryMode, "artists");
  assert.equal(state.editorMode, "album");
  assert.equal(state.album.id, "album-1");
  assert.deepEqual([...selected], ["artist-1", "album-1", "album-2"]);
  assert.equal(context.singleAlbumOverviewActive(), false);
});

test("Artist-scoped queued COMP review retains the report without a preselected track", async () => {
  const selected = [];
  const decision = {
    context: {album_id: "comp-1", track_key: "artist-track"},
    jobKind: "comp",
    payload: {artist_id: "artist-1", album_id: "comp-1", track_keys: ["artist-track"]},
  };
  const state = {
    artist: {id: "artist-1", albums: []}, album: null, compAlbums: [],
    compGroups: [{id: "comp-1", tracks: [{key: "artist-track"}]}],
    compReportVisible: true, compTrack: null, editorMode: "artist",
    queuedDecision: decision, selectionRequest: 0,
  };
  const context = load(queuedAlbumFunction, {
    state,
    selectArtistCompTrack: async (albumId, key) => { selected.push([albumId, key]); },
    api: async path => { throw new Error(`unexpected full-album navigation: ${path}`); },
  });

  await context.focusQueuedAlbum(decision);

  assert.equal(state.editorMode, "artist");
  assert.equal(state.compReportVisible, true);
  assert.deepEqual(selected, [["comp-1", "artist-track"]]);
});

test("Artist-scoped queued COMP review restores its Artist after switching", async () => {
  const calls = [];
  const selected = [];
  const decision = {
    context: {album_id: "comp-1", track_key: "artist-track"},
    jobKind: "comp",
    payload: {artist_id: "artist-1", album_id: "comp-1", track_keys: ["artist-track"]},
  };
  const state = {
    artist: {id: "artist-2", albums: []}, artistMetadata: null, album: null,
    compAlbums: [], compGroups: [{id: "comp-2", tracks: [{key: "other-track"}]}],
    compReportVisible: true, compReportLoading: false, compPreviewMode: false,
    compTrack: null, compReportRequest: 0, compStatusRequest: 0, compTrackRequest: 0,
    fallbackTracks: [], fallbackTrack: null, upscalePreview: null,
    editorMode: "artist", workspace: "find", queuedDecision: decision,
    selectionRequest: 0, candidates: [{image: "queued-candidate"}],
  };
  const context = load(queuedAlbumFunction, {
    state,
    api: async path => {
      calls.push(path);
      if (path.startsWith("/api/artist/overview")) return {
        artist: {id: "artist-1", albums: []},
        comp_albums: [{id: "comp-1", tracks: [{key: "artist-track"}]}],
      };
      if (path.startsWith("/api/artist/comp-report")) return [
        {id: "comp-1", tracks: [{key: "artist-track"}]},
      ];
      throw new Error(`unexpected API call: ${path}`);
    },
    $: () => ({textContent: "COMP Report"}),
    renderLibrary() {}, renderHero() {}, renderSources() {}, renderCandidates() {}, renderWorkspace() {},
    loadArtistMetadata() {},
    selectArtistCompTrack: async (albumId, key) => { selected.push([albumId, key]); },
  });

  await context.focusQueuedAlbum(decision);

  assert.equal(state.artist.id, "artist-1");
  assert.equal(state.album, null);
  assert.equal(state.editorMode, "artist");
  assert.equal(state.compReportVisible, true);
  assert.deepEqual(state.compGroups[0].tracks.map(track => track.key), ["artist-track"]);
  assert.deepEqual(selected, [["comp-1", "artist-track"]]);
  assert.equal(calls.some(path => path.startsWith("/api/album")), false);
  assert.equal(calls.some(path => path.startsWith("/api/fallback/tracks")), false);
});

test("a new queued COMP prompt clears the previous Artist track before async hydration", async () => {
  let resolveOverview;
  const overviewReady = new Promise(resolve => { resolveOverview = resolve; });
  let reviewRenders = 0;
  const decision = {
    context: {album_id: "new-comp", track_key: "new-track"},
    jobKind: "comp",
    payload: {artist_id: "new-artist", album_id: "new-comp", track_keys: ["new-track"]},
  };
  const state = {
    artist: {id: "previous-artist"}, artistMetadata: null, album: null,
    compAlbums: [], compGroups: [{id: "previous-comp", tracks: [{key: "previous-track"}]}],
    compReportVisible: true, compReportLoading: false, compPreviewMode: false,
    compTrack: {albumId: "previous-comp", key: "previous-track", file: "previous.mp3"},
    compReportRequest: 0, compStatusRequest: 0, compTrackRequest: 0,
    fallbackTracks: [], fallbackTrack: null, upscalePreview: {image: "stale-preview"},
    renderedPreview: {comp: {image: "stale-render"}}, compThumbnailPreview: {image: "stale-thumb"},
    pendingCompWrite: {owner: "stale"}, editorMode: "artist", workspace: "find",
    queuedDecision: decision, selectionRequest: 0, candidates: [],
  };
  const context = load(queuedAlbumFunction, {
    state,
    api: async path => {
      if (path.startsWith("/api/artist/overview")) return overviewReady;
      if (path.startsWith("/api/artist/comp-report")) return [
        {id: "new-comp", tracks: [{key: "new-track"}]},
      ];
      throw new Error(`unexpected API call: ${path}`);
    },
    $: () => ({textContent: "COMP Report"}),
    renderReview: () => { reviewRenders += 1; },
    renderLibrary() {}, renderHero() {}, renderSources() {}, renderCandidates() {}, renderWorkspace() {},
    loadArtistMetadata() {}, selectArtistCompTrack: async () => {},
  });

  const focusing = context.focusQueuedAlbum(decision);
  await Promise.resolve();
  assert.equal(state.compTrack, null);
  assert.equal(state.upscalePreview, null);
  assert.equal(state.renderedPreview.comp, null);
  assert.equal(state.compThumbnailPreview, null);
  assert.equal(state.pendingCompWrite, null);
  assert.equal(reviewRenders, 1);

  resolveOverview({artist: {id: "new-artist"}, comp_albums: []});
  await focusing;
  assert.equal(state.artist.id, "new-artist");
});

test("Artist and full-album COMP launches submit independent explicit scopes", async () => {
  const calls = [];
  const reviewed = [];
  const signal = {aborted: false};
  const state = {
    artist: {id: "artist-1"}, compReportVisible: true,
    compGroups: [{id: "comp-1", tracks: [
      {key: "artist-track", status: "blue"},
      {key: "completed-track", status: "green"},
    ]}],
    album: {id: "comp-1"},
    fallbackTracks: [
      {key: "artist-track", completed: false, status: "blue"},
      {key: "other-track", completed: false, status: "blue"},
      {key: "completed-track", completed: true, status: "green"},
    ],
  };
  const context = load(launchCompFunctions, {
    state,
    post: async (path, body, options) => { calls.push([path, body, options]); return {id: `job-${calls.length}`}; },
    reviewJob: async (id, quiet) => { reviewed.push([id, quiet]); },
    setStatus() {},
  });

  await context.launchArtistComp(signal);
  await context.launchFallback(signal);

  const submitted = JSON.parse(JSON.stringify(calls));
  assert.deepEqual(submitted[0].slice(0, 2), ["/api/jobs/comp-batch", {
    artist_id: "artist-1", groups: [{album_id: "comp-1", track_keys: ["artist-track"]}],
  }]);
  assert.deepEqual(submitted[1].slice(0, 2), ["/api/jobs", {kind: "comp", payload: {
    album_id: "comp-1", track_keys: ["artist-track", "other-track"],
  }}]);
  assert.equal(calls[0][2], undefined);
  assert.equal(calls[1][2], undefined);
  assert.deepEqual(reviewed, [["job-1", true], ["job-2", true]]);
});

test("completed and Windows-overridden COMP tracks remain bulk reprocessable", async () => {
  const calls = [];
  const overridden = {key: "windows-track", status: "green", override: true};
  const state = {
    artist: {id: "artist-1"}, compReportVisible: true,
    compGroups: [{id: "comp-1", tracks: [overridden, {key: "finished", status: "green"}]}],
    album: {id: "comp-1"}, fallbackTracks: [overridden, {key: "finished", status: "green"}],
  };
  const context = load(launchCompFunctions, {
    state,
    compTrackOverride: track => track.override ? {writer: "windows"} : null,
    post: async (path, body) => { calls.push([path, body]); return {id: `job-${calls.length}`}; },
    reviewJob: async () => {}, setStatus() {},
  });

  await context.launchArtistComp();
  await context.launchFallback();

  assert.deepEqual(JSON.parse(JSON.stringify(calls.map(call => call[1]))), [
    {
      artist_id: "artist-1",
      groups: [{album_id: "comp-1", track_keys: ["windows-track", "finished"]}],
    },
    {kind: "comp", payload: {album_id: "comp-1", track_keys: ["windows-track", "finished"]}},
  ]);
  assert.match(appSource, /state\.fallbackPreviewMode \|\| !reprocessable/);
  assert.match(operationsSource, /function fallbackCompLaunchTargets\(trackKey = ""\)/);
});

test("explicit blue, purple, and green tracks launch through both COMP controls without scope expansion", async () => {
  for (const status of ["blue", "purple", "green"]) {
    const calls = [];
    const selected = {key: `${status}-track`, status};
    const state = {
      artist: {id: "artist-1"}, compReportVisible: true,
      compTrack: {albumId: "comp-1", key: selected.key},
      compGroups: [{id: "comp-1", tracks: [selected, {key: "unrelated-blue", status: "blue"}]}],
      album: {id: "comp-1"}, fallbackTrack: {key: selected.key},
      fallbackTracks: [selected, {key: "other-blue", status: "blue"}],
    };
    const context = load(launchCompFunctions, {
      state,
      post: async (path, body) => { calls.push([path, body]); return {id: `job-${calls.length}`}; },
      reviewJob: async () => {}, setStatus() {},
    });
    await context.launchArtistComp(null, {albumId: "comp-1", trackKey: selected.key});
    await context.launchFallback(null, selected.key);
    assert.deepEqual(JSON.parse(JSON.stringify(calls.map(call => call[1].payload))), [
      {artist_id: "artist-1", album_id: "comp-1", track_keys: [selected.key]},
      {album_id: "comp-1", track_keys: [selected.key]},
    ]);
  }
});

test("SWAP COMP excludes exactly the verified overrides captured in this report", () => {
  const done = (key, extra = {}) => ({
    key, coordination_path: `album/${key}.mp3`, completed: true,
    status: "green", width: 1200, height: 1200, side: 1200, ...extra,
  });
  const event = track => ({writer: "windows", readable: true, event_id: track.key, relative_track_path: track.coordination_path});
  const first = done("first"), later = done("later");
  const purple = done("wrong-size", {status: "purple", width: 900, height: 900});
  const pending = done("pending", {status: "blue", completed: false});
  const local = done("local");
  const state = {
    editorMode: "artist", compReportVisible: true, artist: {id: "artist-1"},
    compTrackOverrides: new Map([[first.coordination_path, event(first)]]),
    compGroups: [{id: "comp-1", tracks: [first]}], fallbackTracks: [first],
  };
  const context = load(coordinationFunctions + launchCompFunctions, {state});

  context.toggleCompReportSwap([first]);
  assert.equal(context.compReportTrackIsOverridden(first), false);
  assert.equal(context.artistCompLaunchGroups().length, 0);
  assert.equal(context.fallbackCompLaunchTargets().length, 0);

  state.compTrackOverrides.set(later.coordination_path, event(later));
  state.compTrackOverrides.set(purple.coordination_path, event(purple));
  const tracks = [first, later, purple, pending, local];
  state.compGroups[0].tracks = state.fallbackTracks = tracks;
  assert.equal(context.compReportTrackIsOverridden(later), true);
  assert.deepEqual(Array.from(context.artistCompLaunchGroups()[0].keys), ["later", "wrong-size", "pending"]);
  assert.deepEqual(Array.from(context.fallbackCompLaunchTargets(), track => track.key), ["later", "wrong-size", "pending"]);

  context.toggleCompReportSwap(tracks);
  assert.equal(context.compReportTrackIsOverridden(first), true);
  assert.equal(context.compReportTrackIsOverridden(later), true);
  assert.equal(state.compTrackOverrides.size, 3);
  assert.equal(first.status, "green");
  assert.equal(purple.status, "purple");

  context.toggleCompReportSwap(tracks);
  assert.deepEqual([...state.compReportSwap.pending.keys()], [first.coordination_path, later.coordination_path]);
  assert.deepEqual(Array.from(context.fallbackCompLaunchTargets(), track => track.key), ["wrong-size", "pending"]);
});

test("SAVE COMP keeps the last saved selection per report and verified write", () => {
  const path = "comp/track.mp3";
  const track = {key: "track", coordination_path: path, status: "green", width: 1200, height: 1200, side: 1200};
  const event = {writer: "windows", readable: true, event_id: "original-write"};
  const state = {
    editorMode: "artist", artist: {id: "artist-1"}, compReportVisible: true,
    compGroups: [{id: "comp-1", tracks: [track]}], compTrackOverrides: new Map([[path, event]]),
    album: {id: "comp-1"}, fallbackTracks: [track],
  };
  const persisted = new Map();
  const localStorage = {getItem: key => persisted.get(key), setItem: (key, value) => persisted.set(key, value)};
  const context = load(coordinationFunctions + launchCompFunctions, {state, localStorage});

  context.toggleCompReportSwap([track]);
  state.compReportSwap = null;
  assert.equal(context.compReportTrackIsOverridden(track), true, "closing discards an unsaved swap");

  context.toggleCompReportSwap([track]);
  const originalWrite = localStorage.setItem;
  localStorage.setItem = () => { throw new Error("storage denied"); };
  assert.throws(() => context.saveCompReportSwap(), /storage denied/);
  assert.equal(persisted.size, 0);
  assert.equal(context.compReportTrackIsSwapped(track), true, "a failed save leaves changes available for retry");
  localStorage.setItem = originalWrite;
  context.saveCompReportSwap();
  state.compReportSwap = null;
  assert.equal(context.artistCompLaunchGroups().length, 0);

  state.editorMode = "fallback";
  assert.equal(context.fallbackCompLaunchTargets().length, 1, "another report keeps its own selection");
  state.editorMode = "artist";
  assert.equal(context.compReportTrackIsSwapped(track), true);
  state.compTrackOverrides.set(path, {...event, event_id: "new-write"});
  assert.equal(context.compReportTrackIsOverridden(track), true, "a newer write requires a new swap");
  state.compTrackOverrides.set(path, event);

  context.toggleCompReportSwap([track]);
  assert.equal(context.compReportTrackIsOverridden(track), true);
  context.saveCompReportSwap();
  state.compReportSwap = null;
  assert.equal(context.artistCompLaunchGroups().length, 1, "saved restoration survives reopening");
});

test("SAVE COMP transfers presentation in both directions and reverses only the saved tracks", async () => {
  const track = key => ({key, coordination_path: `comp/${key}.mp3`, completed: true,
    status: "green", width: 1200, height: 1200, side: 1200});
  const received = track("received"), written = track("written");
  const event = (item, writer, revision) => ({writer, revision, event_id: item.key, readable: true,
    relative_track_path: item.coordination_path, report_swap_event_id: null});
  const windows = event(received, "windows", 1), webgui = event(written, "webgui", 2);
  const stored = new Map(), requests = [];
  const state = {
    editorMode: "artist", artist: {id: "artist"}, compReportVisible: true,
    compGroups: [{id: "album", tracks: [received, written]}], fallbackTracks: [],
    compTrackOverrides: new Map([[received.coordination_path, windows], [written.coordination_path, webgui]]),
  };
  const context = load(coordinationFunctions, {
    state, localStorage: {getItem: key => stored.get(key), setItem: (key, value) => stored.set(key, value)},
    post: async (path, {tracks}) => {
      requests.push([path, Array.from(tracks, change => ({...change}))]);
      const row = state.compTrackOverrides.get(received.coordination_path);
      return [{...row, revision: row.revision + 2, report_swap_event_id: row.report_swap_event_id ? null : row.event_id}];
    },
  });
  context.toggleCompReportSwap([received, written]);
  assert.equal(context.compReportTrackIsOverridden(received), false);
  assert.equal(state.compTrackOverrides.get(received.coordination_path).report_swap_event_id, null);
  await context.saveCompReportSwap();
  assert.deepEqual(requests[0], ["/api/coordination/comp-report-swap", [
    {album_id: "album", track_key: "received", event_id: "received", revision: 1},
  ]]);
  state.compReportSwap = null;
  const saved = state.compTrackOverrides.get(received.coordination_path);
  assert.equal(saved.writer, "windows");
  assert.equal(context.compTrackPresentationWriter(saved), "webgui");
  assert.equal(context.compReportTrackIsOverridden(received), false);

  context.applyCompTrackCoordination([windows, {...webgui, revision: 4, report_swap_event_id: webgui.event_id}]);
  assert.equal(context.compReportTrackIsOverridden(written), true, "a Windows save turns WebGUI's original write grey");
  assert.equal(context.compReportTrackIsOverridden(received), false, "older polls cannot roll back a saved transfer");
  context.toggleCompReportSwap([received, written]);
  assert.equal(context.compReportTrackIsOverridden(received), true);
  await context.saveCompReportSwap();
  assert.deepEqual(requests[1][1].map(change => change.event_id), ["received"], "a reversal leaves newer overrides alone");
  assert.equal(context.compReportTrackIsOverridden(written), true);
});

test("LAUNCH opens the release chooser for an unidentified featured Artist Album", async () => {
  const calls = [], signal = new AbortController().signal;
  const state = {editorMode: "album", album: {id: "featured", album_mbid: "", override_writer: "windows"}};
  const context = load(lowerLaunchFunction + between(appSource, "function validMusicBrainzId", "function artistAlbumEligible"), {
    state, chooseMusicBrainz: selectionSignal => { calls.push(["chooser", selectionSignal]); },
    searchAlbum: (release, searchSignal) => { calls.push(["album", release, searchSignal]); },
    launchFallback: launchSignal => { calls.push(["comp", launchSignal]); },
  });
  await context.launchCandidateWork(signal);
  state.album.album_mbid = "11111111-2222-4333-8444-555555555555";
  await context.launchCandidateWork(signal);
  state.editorMode = "fallback";
  await context.launchCandidateWork(signal);
  assert.deepEqual(calls, [["chooser", signal], ["album", null, signal], ["comp", signal]]);
});

test("both Artist COMP launch controls route through the scoped COMP action", async () => {
  const calls = [];
  const context = load(lowerLaunchFunction, {
    state: {editorMode: "artist", compReportVisible: true, queuedDecision: null, workspace: "find"},
    launchArtistComp: async () => { calls.push("artist-comp"); },
    launchFallback: async () => { calls.push("full-comp"); },
    launchArtist: async () => { calls.push("artist"); },
    searchArtist: async () => { calls.push("artist-search"); },
    searchAlbum: async () => { calls.push("album-search"); },
    skipQueuedAlbum: async () => { calls.push("skip"); },
  });

  await context.launchCandidateWork();
  context.state.compReportVisible = false;
  await context.launchCandidateWork();
  context.state.editorMode = "fallback";
  await context.launchCandidateWork();

  assert.deepEqual(calls, ["artist-comp", "artist", "full-comp"]);
  assert.ok((appSource.match(/launch\.addEventListener\("click", \(\) => runAction\(processing \? stopCandidateWork : activateCandidateWork\)\)/g) || []).length >= 2);
  assert.match(appSource, /searchButton"\)\.addEventListener\("click", \(\) => runAction\(activateCandidateWork\)\)/);
  assert.match(operationsSource, /async function stopCandidateWork\(related = null\)/);
  assert.match(operationsSource, /state\.launchAbort\?\.abort\(\)/);
  assert.match(operationsSource, /ids\]\.map\(id => post\("\/api\/jobs\/action", \{action: "cancel", id\}/);
  assert.match(appSource, /state\.launchStopping \? "STOPPING" : "STOP PROCESS"/);
  assert.match(appSource, /artistCompLaunch \|\| fallbackCompLaunch \? "LAUNCH COMP" : "LAUNCH"/);
  assert.match(cssSource, /\.musicbrainz-review-actions\{[^}]*position:sticky[^}]*bottom:0/);
  assert.match(appSource, /const processing = state\.launchActive \|\| activeLaunchJobs\(\)\.length > 0[\s\S]*?\["scan", "comp", "direct-musicbrainz"\]\.includes\(decision\.jobKind\)/);
  assert.match(appSource, /if \(processing\)[\s\S]*?"STOP PROCESS"[\s\S]*?stopCandidateWork/);
});

test("Artist LAUNCH stays available and follows the active workspace", async () => {
  const calls = [];
  const notices = [];
  const button = {};
  const state = {artist: {id: "nsync"}, editorMode: "artist", workspace: "find", jobs: []};
  let albums = [];
  const context = load(lowerLaunchFunction + launchArtistFunction + between(
    appSource, "function renderCandidateLaunchControl", "function renderCandidates",
  ), {
    state, $: () => button, activeArtworkDecision: () => null, activeLaunchJobs: () => [],
    selectedArtistBatchAlbumIds: () => albums,
    post: async (url, value) => { calls.push(value.kind); return {id: "job"}; },
    setStatus: message => notices.push(message), reviewJob: async () => {},
    searchArtist: () => calls.push("artwork"),
  });
  context.renderCandidateLaunchControl();
  assert.equal(button.textContent, "LAUNCH");
  assert.equal(button.disabled, false);
  await context.launchCandidateWork();
  assert.deepEqual(calls, []);
  assert.deepEqual(notices, ["No selected Albums need review"]);

  albums = ["mismatch"];
  context.renderCandidateLaunchControl();
  assert.equal(button.disabled, false);
  await context.launchCandidateWork();
  assert.deepEqual(calls, ["scan"]);

  state.workspace = "enhance";
  context.renderCandidateLaunchControl();
  assert.equal(button.disabled, false);
  await context.launchCandidateWork();
  assert.deepEqual(calls, ["scan", "artwork"]);
});

test("Artist COMP durably submits the complete Album batch before review", async () => {
  const posts = [];
  const reviewed = [];
  const state = {
    artist: {id: "artist-1"}, compReportVisible: true, compPreviewMode: false,
    compGroups: [
      {id: "comp-1", tracks: [{key: "first", status: "green"}]},
      {id: "comp-2", tracks: [{key: "second", status: "green"}]},
    ],
  };
  const context = load(launchCompFunctions, {
    state,
    post: async (path, body) => {
      posts.push([path, body]);
      return {id: "job-first", ids: ["job-first", "job-second"]};
    },
    reviewJob: async (id, quiet) => { reviewed.push([id, quiet]); },
    setStatus() {},
  });

  await context.launchArtistComp();

  assert.deepEqual(JSON.parse(JSON.stringify(posts)), [["/api/jobs/comp-batch", {
    artist_id: "artist-1",
    groups: [
      {album_id: "comp-1", track_keys: ["first"]},
      {album_id: "comp-2", track_keys: ["second"]},
    ],
  }]]);
  assert.deepEqual(reviewed, [["job-first", true]]);
});

test("repeated selection of an active COMP track cannot enqueue another job", async () => {
  const statuses = [];
  let launches = 0;
  const identity = JSON.stringify(["artist-1", "comp-1", "track-1"]);
  const state = {
    launchActive: true, launchStopping: false, activeCompLaunch: identity,
  };
  const context = load(launchCompFunctions, {
    state, AbortController,
    compLaunchIdentity: (artistId, albumId, trackKey) => JSON.stringify([
      String(artistId || ""), String(albumId || ""), String(trackKey || ""),
    ]),
    launchArtistComp: async () => { launches += 1; },
    launchFallback: async () => { launches += 1; },
    setStatus: message => statuses.push(message),
    renderCandidateLaunchControl() {}, renderHero() {},
  });

  await context.activateCompTrackWork({artistId: "artist-1", albumId: "comp-1", trackKey: "track-1"});

  assert.equal(launches, 0);
  assert.equal(state.launchActive, true);
  assert.match(statuses[0], /already processing/);
});

test("artwork writes are single-flight while the first write is pending", async () => {
  let releaseWrite;
  const pendingWrite = new Promise(resolve => { releaseWrite = resolve; });
  let writes = 0;
  const renders = [];
  const statuses = [];
  const state = {writePending: false};
  const context = load(writeArtworkOnceFunction, {
    state,
    writeArtwork: async () => { writes += 1; await pendingWrite; },
    renderReview: () => renders.push(state.writePending),
    setStatus: message => statuses.push(message),
  });

  const first = context.writeArtworkOnce();
  await context.writeArtworkOnce();
  assert.equal(writes, 1);
  assert.match(statuses[0], /already in progress/);

  releaseWrite();
  await first;
  assert.equal(state.writePending, false);
  assert.deepEqual(renders, [true, false]);
});

test("STOP cancels a COMP job accepted after its enqueue was already in flight", async () => {
  let acceptJob;
  const accepted = new Promise(resolve => { acceptJob = resolve; });
  const calls = [];
  let reviews = 0;
  const controller = new AbortController();
  const context = load(launchCompFunctions, {
    state: {sourceDiagnostics: []}, DOMException,
    post: async (path, body) => {
      calls.push([path, body]);
      return path === "/api/jobs" ? accepted : {};
    },
    reviewJob: async () => { reviews += 1; }, setStatus() {},
  });

  const launch = context.enqueueComp("comp-1", ["track-1"], "artist-1", controller.signal);
  controller.abort();
  acceptJob({id: "late-job"});

  await assert.rejects(launch, error => error?.name === "AbortError");
  assert.equal(reviews, 0);
  assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))), [
    "/api/jobs/action", {action: "cancel", id: "late-job"},
  ]);
});

test("stopping Candidate processing cancels unseen scan and COMP queue work", () => {
  assert.match(operationsSource, /action: "cancel", kind: "scan"/);
  assert.match(operationsSource, /action: "cancel", kind: "comp"/);
  assert.match(operationsSource, /launchArtistComp\(signal\)/);
  assert.match(operationsSource, /if \(signal\?\.aborted\)/);
  assert.match(operationsSource, /action: "cancel", id: result\.id/);
  assert.match(operationsSource, /const latestJobs = await api\("\/api\/jobs"\)/);
  assert.match(operationsSource, /\+\+state\.fallbackTrackRequest/);
  assert.match(operationsSource, /\+\+state\.compTrackRequest/);
});

test("automatic COMP launch uses the status bar without a running-work dialog", async () => {
  let dialogs = 0, renders = 0, polls = 0;
  const statuses = [];
  const job = {
    id: "comp-running", kind: "comp", state: "running",
    progress: {message: "MusicBrainz identity lookup · Artist — Track · track 1 of 1"},
  };
  const context = load(reviewJobFunction, {
    state: {jobs: [job], reviewJobId: null, reviewJobState: ""},
    lastPrompt: "",
    $: () => ({open: false, close() {}}),
    setStatus: (...args) => { statuses.push(args); },
    renderJob: async () => { renders += 1; },
    dialog: () => { dialogs += 1; },
    pollJobs: async () => { polls += 1; },
  });

  await context.reviewJob(job.id, true);

  assert.equal(dialogs, 0);
  assert.equal(renders, 0);
  assert.equal(polls, 1);
  assert.equal(context.state.reviewJobId, job.id);
  assert.match(statuses[0][0], /track 1 of 1/);
});

test("an action-triggered job refresh is not dropped behind a periodic poll", async () => {
  let releaseFirst;
  let jobsCalls = 0;
  const firstJobs = new Promise(resolve => { releaseFirst = resolve; });
  const state = {
    server: {authenticated: true, setup_required: false}, libraryReady: true,
    jobs: [], embedQueue: [],
    queueControls: {}, reviewJobId: null, reviewJobState: "",
    albumOverrides: new Map(), compTrackOverrides: new Map(),
  };
  const context = load(pollJobsFunction, {
    state,
    api: async path => {
      if (path === "/api/jobs") {
        jobsCalls += 1;
        return jobsCalls === 1 ? firstJobs : [];
      }
      if (path === "/api/jobs/control-state") return {};
      return [];
    },
    renderQueue() {}, renderCandidateLaunchControl() {},
    applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
    refreshOpposingAlbumThumbnails: async () => {}, refreshOpenCompReportAfterCoordination: async () => {},
    refreshCompletedAlbum: async () => {}, renderHero() {}, renderReview() {}, renderLibrary() {},
    refreshQueuedAlbumAfterSave: async () => {}, setStatus() {}, renderJob: async () => {},
    $: () => ({open: false, value: ""}),
  });

  const periodic = context.pollJobs(false);
  await new Promise(resolve => setImmediate(resolve));
  const actionRefresh = context.pollJobs();
  releaseFirst([]);
  await Promise.all([periodic, actionRefresh]);

  assert.equal(jobsCalls, 2);
});

test("a paused Artist batch removes the stale prompt even after its dialog closes", async () => {
  const state = {
    server: {authenticated: true}, libraryReady: true, jobs: [], embedQueue: [],
    queuedDecision: {jobKind: "scan", jobId: "scan-1", nonce: "interrupted"},
    reviewJobId: null,
  };
  const context = load(pollJobsFunction, {
    state,
    api: async path => path === "/api/jobs"
      ? [{id: "scan-1", kind: "scan", state: "paused", progress: {}}]
      : path === "/api/jobs/control-state" ? {} : [],
    renderQueue() {}, renderIndexProgress() {}, renderCandidateLaunchControl() {},
    applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
    clearQueuedDecision: () => { state.queuedDecision = null; },
    $: () => ({open: false}), auditEvent() {},
  });

  await context.pollJobs();
  assert.equal(state.queuedDecision, null);
});

test("periodic job ticks do not perpetually extend a slow poll", async () => {
  let releaseFirst;
  let jobsCalls = 0;
  const firstJobs = new Promise(resolve => { releaseFirst = resolve; });
  const state = {
    server: {authenticated: true, setup_required: false}, libraryReady: true,
    jobs: [], embedQueue: [],
    queueControls: {}, reviewJobId: null, reviewJobState: "",
    albumOverrides: new Map(), compTrackOverrides: new Map(),
  };
  const context = load(pollJobsFunction, {
    state,
    api: async path => {
      if (path === "/api/jobs") {
        jobsCalls += 1;
        return jobsCalls === 1 ? firstJobs : [];
      }
      if (path === "/api/jobs/control-state") return {};
      return [];
    },
    renderQueue() {}, renderCandidateLaunchControl() {},
    applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
    refreshOpposingAlbumThumbnails: async () => {}, refreshOpenCompReportAfterCoordination: async () => {},
    refreshCompletedAlbum: async () => {}, renderHero() {}, renderReview() {}, renderLibrary() {},
    refreshQueuedAlbumAfterSave: async () => {}, setStatus() {}, renderJob: async () => {},
    $: () => ({open: false, value: ""}),
  });

  const poll = context.pollJobs(false);
  await new Promise(resolve => setImmediate(resolve));
  const skippedTick = context.pollJobs(false);
  releaseFirst([]);
  await Promise.all([poll, skippedTick]);

  assert.equal(jobsCalls, 1);
});

test("an Album embed completion publishes terminal verified progress without an open review", async () => {
  const prior = {
    id: "embed-1", kind: "embed-album", state: "running",
    payload: {album_id: "album-1", name: "Adios", tracks: 12, embedded_side: 1200},
    progress: {completed: 11, total: 12, message: "11.flac"},
  };
  const state = {
    server: {authenticated: true, setup_required: false}, libraryReady: true,
    jobs: [prior], embedQueue: [], queueControls: {}, reviewJobId: null, reviewJobState: "",
    albumOverrides: new Map(), compTrackOverrides: new Map(),
  };
  const statuses = [], refreshed = [];
  const context = load(pollJobsFunction, {
    state,
    api: async path => path === "/api/jobs" ? [{...prior, state: "done",
      progress: {completed: 12, total: 12, message: "12.flac"},
      result: {tracks: 12, side: 1200, verified: true}}]
      : path === "/api/jobs/control-state" ? {}
      : path === "/api/library/index-status" ? {generation: null} : [],
    renderQueue() {}, renderCandidateLaunchControl() {},
    applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
    refreshOpposingAlbumThumbnails: async () => {}, refreshOpenCompReportAfterCoordination: async () => {},
    refreshCompletedAlbum: async id => { refreshed.push(id); }, renderHero() {}, renderReview() {}, renderLibrary() {},
    refreshQueuedAlbumAfterSave: async () => {}, setStatus: (...values) => { statuses.push(values); },
    renderJob: async () => {}, $: () => ({open: false, value: ""}),
  });

  await context.pollJobs();

  assert.deepEqual(refreshed, ["album-1"]);
  assert.deepEqual(statuses.at(-1), [
    "Album track embedding completed and verified · Adios · 12/12 tracks · verified 1200 × 1200 · 12.flac",
    "ready",
  ]);
});

test("a reviewed Album embed completion cannot fall through to COMP status", async () => {
  const prior = {
    id: "embed-reviewed", kind: "embed-album", state: "running",
    payload: {album_id: "album-2", name: "Adios", tracks: 12, embedded_side: 1200},
    progress: {completed: 11, total: 12, message: "11.flac"},
  };
  const state = {
    server: {authenticated: true, setup_required: false}, libraryReady: true,
    jobs: [prior], embedQueue: [], queueControls: {},
    reviewJobId: prior.id, reviewJobState: "running",
    albumOverrides: new Map(), compTrackOverrides: new Map(),
  };
  const statuses = [], refreshedReviews = [];
  const context = load(pollJobsFunction, {
    state,
    api: async path => path === "/api/jobs" ? [{...prior, state: "done",
      progress: {completed: 12, total: 12, message: "12.flac"},
      result: {tracks: 12, side: 1200, verified: true}}]
      : path === "/api/jobs/control-state" ? {}
      : path === "/api/library/index-status" ? {generation: null} : [],
    renderQueue() {}, renderCandidateLaunchControl() {},
    applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
    refreshOpposingAlbumThumbnails: async () => {}, refreshOpenCompReportAfterCoordination: async () => {},
    refreshCompletedAlbum: async () => {}, renderHero() {}, renderReview() {}, renderLibrary() {},
    refreshQueuedAlbumAfterSave: async job => { refreshedReviews.push(job.id); },
    setStatus: (...values) => { statuses.push(values); }, renderJob: async () => {},
    $: () => ({open: false, value: ""}),
  });

  await context.pollJobs();

  assert.deepEqual(refreshedReviews, [prior.id]);
  assert.deepEqual(statuses.at(-1), [
    "Album track embedding completed and verified · Adios · 12/12 tracks · verified 1200 × 1200 · 12.flac",
    "ready",
  ]);
  assert.equal(statuses.some(([message]) => message.startsWith("COMP track artwork work complete")), false);
});

test("shared coordination waits for an idle quiet interval", async () => {
  const calls = [];
  const state = {jobs: [], launchActive: false, writePending: false, libraryLoading: false};
  const context = load(sharedStatePollFunctions, {
    state,
    api: async path => {
      calls.push(path);
      return path === "/api/library/index-status" ? {generation: null} : [];
    },
    renderIndexProgress() {}, applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
    refreshOpposingAlbumThumbnails: async () => {}, refreshOpenCompReportAfterCoordination: async () => {},
    renderLibrary() {}, renderHero() {}, renderReview() {}, auditEvent() {},
  });

  await context.pollSharedState();
  await context.pollSharedState();
  assert.equal(calls.length, 3, "the immediate heartbeat remains inside the quiet interval");
  assert.match(sharedStatePollFunctions, /SHARED_STATE_QUIET_MS = 30 \* 1000/);
  assert.match(sharedStatePollFunctions, /SHARED_STATE_MAX_BACKOFF_MS = 5 \* 60 \* 1000/);

  state.jobs = [{kind: "comp", state: "running"}];
  const activeCalls = calls.length;
  await context.pollSharedState();
  assert.equal(calls.length, activeCalls, "interactive work suppresses coordination polling");
});

test("idle Album coordination only refreshes an Artist workspace it affects", async () => {
  for (const albumId of ["unrelated", "visible"]) {
    const refreshed = [];
    let renders = 0;
    const state = {libraryMode: "artists", jobs: [], compTrackOverrides: new Map()};
    const context = load(sharedStatePollFunctions, {
      state,
      api: async () => [],
      renderIndexProgress() {},
      applyAlbumCoordination: () => [albumId],
      applyCompTrackCoordination: () => [],
      albumInCurrentArtistContext: id => id === "visible",
      refreshOpposingAlbumThumbnails: async ids => { refreshed.push(...ids); },
      renderLibrary: () => { renders += 1; },
      renderHero() {}, renderReview() {}, auditEvent() {},
    });
    await context.pollSharedState();
    assert.deepEqual(refreshed, albumId === "visible" ? [albumId] : []);
    assert.equal(renders, albumId === "visible" ? 1 : 0);
  }
});

test("shared category moves and Automatic resets quietly refresh the library", async () => {
  let categoryRevision = "automatic";
  let listClears = 0;
  const refreshes = [];
  const state = {libraryReady: true, jobs: [], compTrackOverrides: new Map()};
  const context = load(sharedStatePollFunctions, {
    state,
    api: async path => path === "/api/library/index-status"
      ? {album_category_revision: categoryRevision} : [],
    renderIndexProgress() {},
    applyAlbumCoordination: () => [],
    applyCompTrackCoordination: () => [],
    libraryListRequests: {clear() { listClears++; }},
    refreshLibraryAfterReconciliation: async options => { refreshes.push(options.announce); },
    auditEvent() {},
  });
  await context.pollSharedState();
  assert.deepEqual(refreshes, []);
  categoryRevision = "soundtracks";
  state.pendingArtistSelection = {request: 1};
  vm.runInContext("sharedStateNextPollAt = 0", context);
  await context.pollSharedState();
  assert.deepEqual(refreshes, []);
  state.pendingArtistSelection = null;
  vm.runInContext("sharedStateNextPollAt = 0", context);
  await context.pollSharedState();
  assert.deepEqual(refreshes, [false]);
  categoryRevision = "automatic";
  vm.runInContext("sharedStateNextPollAt = 0", context);
  await context.pollSharedState();
  assert.deepEqual(refreshes, [false, false]);
  assert.equal(listClears, 2);
});

test("a failed index-status read preserves its last snapshot and applies other coordination", async () => {
  const lastIndexStatus = {generation: {id: "generation-9", state: "completed"}};
  const state = {
    jobs: [], launchActive: false, writePending: false, libraryLoading: false,
    indexStatus: lastIndexStatus,
  };
  const calls = [], audits = [];
  let appliedAlbums = null, appliedTracks = null, indexRenders = 0;
  const context = load(sharedStatePollFunctions, {
    state,
    api: async path => {
      calls.push(path);
      if (path === "/api/coordination/album-overrides") return [{album_key: "album-1", revision: 4}];
      if (path === "/api/coordination/comp-track-overrides") return [{track_key: "track-1", revision: 8}];
      throw new Error("index status unavailable");
    },
    renderIndexProgress: () => { indexRenders += 1; },
    applyAlbumCoordination: value => { appliedAlbums = value; return []; },
    applyCompTrackCoordination: value => { appliedTracks = value; return []; },
    refreshOpposingAlbumThumbnails: async () => {}, refreshOpenCompReportAfterCoordination: async () => {},
    renderLibrary() {}, renderHero() {}, renderReview() {},
    auditEvent: (...values) => { audits.push(values); },
  });

  await context.pollSharedState();

  assert.equal(state.indexStatus, lastIndexStatus);
  assert.equal(indexRenders, 0, "a failed endpoint cannot publish an empty index snapshot");
  assert.equal(appliedAlbums[0].album_key, "album-1");
  assert.equal(appliedTracks[0].track_key, "track-1");
  assert.equal(audits.length, 1);
  const callsAfterFailure = calls.length;
  await context.pollSharedState();
  assert.equal(calls.length, callsAfterFailure, "the partial failure still enters bounded backoff");
});

test("ordinary queued scan work also stays in the status area without a modal", async () => {
  let dialogs = 0, renders = 0;
  const job = {id: "scan-queued", kind: "scan", state: "queued", progress: {}};
  const context = load(reviewJobFunction, {
    state: {jobs: [job], reviewJobId: null, reviewJobState: ""}, lastPrompt: "",
    $: () => ({open: false, close() {}}), setStatus() {},
    renderJob: async () => { renders += 1; }, dialog: () => { dialogs += 1; }, pollJobs: async () => {},
  });
  await context.reviewJob(job.id);
  assert.equal(dialogs, 0);
  assert.equal(renders, 0);
});

test("Artist COMP renders all album groups and previews only the selected current track", async () => {
  const report = {
    children: [], hidden: true,
    replaceChildren() { this.children = []; },
    append(...children) { this.children.push(...children); },
  };
  const makeNode = (tag, className = "", text = "") => ({
    tag, className, text, children: [], listeners: {}, dataset: {}, style: {setProperty() {}},
    classList: {
      values: [],
      add(...values) { this.values.push(...values); },
      contains(value) { return this.values.includes(value); },
      toggle(value, enabled) {
        this.values = this.values.filter(item => item !== value);
        if (enabled) this.values.push(value);
      },
    },
    append(...children) { this.children.push(...children); },
    setAttribute() {},
    addEventListener(event, handler) { this.listeners[event] = handler; },
  });
  const state = {
    editorMode: "artist", compReportVisible: true, compPreviewMode: true,
    compGroups: [
      {id: "comp-1", name: "Compilation One", tracks: [{key: "one", file: "one.flac", completed: true, status: "green", thumbnail: "/one.jpg"}]},
      {id: "comp-2", name: "Compilation Two", tracks: [{key: "two", file: "two.flac", completed: true, status: "green", thumbnail: "/two.jpg"}]},
      {id: "comp-3", name: "Compilation Three", tracks: [{key: "three", file: "three.flac", completed: true, status: "green", thumbnail: "/three.jpg"}]},
    ],
    compTrack: {albumId: "comp-2", key: "two", image: "/selected-current.jpg"},
    compCollapsed: new Set(), compTrackOverrides: new Map(), compBusy: false, compRepairEnabled: true,
    artist: {id: "artist-1", name: "Selected Artist"}, server: {mode: "write"},
  };
  const savedRequests = [];
  const context = load(coordinationFunctions + "\n" + renderArtistCompReportFunction, {
    state, $: () => report, clear: element => element.replaceChildren(), node: makeNode,
    image: (src, className, alt) => ({tag: "img", src, className, alt}),
    compTrackIsReprocessable: track => ["blue", "purple", "green"].includes(track?.status),
    setStatus() {}, runAction() {}, repairArtistComp() {}, launchArtistComp() {},
    activeLaunchJobs: () => [], renderHero: () => context.renderArtistCompReport(), renderCandidates() {},
    renderLibrary() {}, renderReview() {}, renderProcessingStatus() {},
    async post(path, payload) {
      savedRequests.push([path, JSON.parse(JSON.stringify(payload))]);
      return [{album_id: "comp-3", track_key: "three", saved: true}];
    },
    assignVisibleCompTrackStatus(albumId, trackKey, status) {
      const track = state.compGroups.find(group => group.id === albumId).tracks.find(track => track.key === trackKey);
      Object.assign(track, status, {completed: status.status === "green"});
    },
    closeArtistCompReport() {}, selectArtistCompTrack() {},
  });

  context.renderArtistCompReport();

  const albumRows = report.children.filter(item => item.className === "fallback-report-album");
  const trackRows = report.children.filter(item => item.className.startsWith("fallback-track"));
  const previews = trackRows.flatMap(row => row.children.filter(item => item.tag === "img"));
  const counts = report.children.find(item => item.className.includes("comp-report-counts"));
  const toolbar = report.children.find(item => item.className === "fallback-toolbar");
  const actions = toolbar.children.filter(item => item.tag === "button").slice(1);
  assert.deepEqual(actions.map(item => item.text), ["REPAIR COMP", "SWAP COMP", "LAUNCH COMP", "CLOSE REPORT"]);
  const existing = state.compGroups[2].tracks[0];
  Object.assign(existing, {status: "blue", completed: false, artwork_present: true, save_existing_sha256: "a".repeat(64)});
  context.renderArtistCompReport();
  const saveExisting = report.children[0].children.find(button => button.text === "SAVE COMP");
  assert.ok(!saveExisting.disabled);
  assert.match(saveExisting.title, /Record 1 existing COMP thumbnail/);
  state.server.skip_save_comp_identity_verification = true;
  context.renderArtistCompReport();
  const pending = report.children.filter(row => row.className.startsWith("fallback-track")).at(-1);
  assert.ok(pending.classList.values.includes("pending"));
  assert.equal(pending.children[2].text, "COMP status · Pending completion");
  assert.equal(existing.completed, false);
  await saveExisting.listeners.click();
  assert.deepEqual(savedRequests, [["/api/fallback/save-existing-artwork", {
    artist_id: "artist-1", tracks: [{album_id: "comp-3", track_key: "three", sha256: "a".repeat(64)}],
  }]]);
  assert.equal(existing.status, "green");
  const saved = report.children.filter(row => row.className.startsWith("fallback-track")).at(-1);
  assert.ok(saved.classList.values.includes("complete"));
  assert.ok(!report.children[0].children.some(button => button.text === "SAVE COMP"));
  assert.equal(actions[1].className, "fallback-swap");
  assert.equal(actions[2].className, "fallback-launch");
  assert.deepEqual(albumRows.map(row => row.dataset.compAlbumId), ["comp-1", "comp-2", "comp-3"]);
  assert.ok(albumRows.every(row => row.children[0].className === "fallback-report-toggle"));
  assert.equal(albumRows[0].children[2].text, "1 track · 1 recorded, 0 pending completion");
  assert.equal(trackRows.length, 3);
  assert.equal(counts.children.find(item => item.className === "comp-count-override").text, "0 overridden");
  assert.ok(trackRows.every(row => typeof row.listeners.click === "function"));
  assert.deepEqual(previews.map(item => item.src), ["/selected-current.jpg"]);

  state.compPreviewMode = false;
  context.renderArtistCompReport();
  const previewsWhenOff = report.children
    .filter(item => item.className.startsWith("fallback-track"))
    .flatMap(row => row.children.filter(item => item.tag === "img"));
  assert.equal(previewsWhenOff.length, 0);

  const verified = state.compGroups[0].tracks[0];
  Object.assign(verified, {coordination_path: "comp/one.flac", width: 1200, height: 1200, side: 1200});
  state.compTrackOverrides.set(verified.coordination_path, {writer: "windows", readable: true, event_id: "verified-write"});
  const swap = () => report.children.find(row => row.className === "fallback-toolbar")
    .children.find(button => button.text === "SWAP COMP");
  const displayed = () => report.children.find(row => row.className.startsWith("fallback-track"));
  context.renderArtistCompReport();
  assert.ok(displayed().classList.values.includes("opposing-track-override"));
  swap().listeners.click();
  assert.ok(displayed().classList.values.includes("complete"));
  assert.ok(!displayed().classList.values.includes("opposing-track-override"));
  assert.equal(report.children[0].children[2].text, "SAVE COMP");
  assert.equal(report.children.find(item => item.className.includes("comp-report-counts"))
    .children.find(item => item.className === "comp-count-green").text, "Completed: 3");
  swap().listeners.click();
  assert.ok(displayed().classList.values.includes("opposing-track-override"));
  assert.equal(report.children[0].children[2].text, "REPAIR COMP");
});

test("Artist COMP groups use the native descending fallback order", async () => {
  const state = {
    artist: {id: "artist-1", name: "Artist"}, compAlbums: [], compGroups: [],
    compCollapsed: new Set(), compReportVisible: false, compReportLoading: false,
    compPreviewMode: false, compTrack: null, compTrackRequest: 0,
    compStatusRequest: 0, compReportRequest: 0, candidates: [], upscalePreview: null,
  };
  const elements = {
    compReportButton: {disabled: false, textContent: "COMP Report"},
    fallbackReport: {querySelectorAll: () => [], getBoundingClientRect: () => ({top: 0})},
    overviewContent: {scrollTop: 0, getBoundingClientRect: () => ({top: 0})},
  };
  const context = load(artistCompReportFunction, {
    state,
    api: async () => [
      {id: "alpha", name: "Alpha Collection", year: "", tracks: []},
      {id: "zulu", name: "Zulu Collection", year: "", tracks: []},
      {id: "new", name: "Newer Collection", year: "2025", tracks: []},
    ],
    $: id => elements[id], renderHero() {}, renderCandidates() {}, renderReview() {},
    setStatus() {}, probeArtistCompStatuses() {}, requestAnimationFrame() {},
  });

  await context.openArtistCompReport();

  assert.deepEqual(Array.from(state.compGroups, group => group.id), ["new", "zulu", "alpha"]);
});

test("Artist COMP remains available after an Album edit and restores Artist context", async () => {
  const state = {
    libraryMode: "artists", editorMode: "album", workspace: "find",
    artist: {id: "artist-1", name: "Artist"}, album: {id: "album-1"},
    albumSearchActive: true, albumSearchAlbumId: "album-1", albumSearchCandidates: [{id: "cover"}],
    selectedCover: {image: "cover.jpg"}, compAlbums: [], compGroups: [],
    compCollapsed: new Set(), compReportVisible: false, compReportLoading: false,
    compPreviewMode: false, compTrack: null, compTrackRequest: 0,
    compStatusRequest: 0, compReportRequest: 0, compBusy: false,
    candidates: [], upscalePreview: null,
  };
  const elements = {
    compReportButton: {disabled: false, textContent: "COMP Report", title: ""},
    fallbackReport: {querySelectorAll: () => [], getBoundingClientRect: () => ({top: 0})},
    overviewContent: {scrollTop: 0, getBoundingClientRect: () => ({top: 0})},
  };
  const buttonStateFunction = between(
    appSource,
    "function renderCompReportButtonState",
    "function renderHeroContents",
  );
  const context = load(buttonStateFunction + "\n" + artistCompReportFunction, {
    state,
    api: async () => [{id: "comp-1", name: "Compilation", year: "2024", tracks: []}],
    $: id => elements[id], renderHero() {}, renderCandidates() {}, renderReview() {},
    setStatus() {}, probeArtistCompStatuses() {}, requestAnimationFrame() {},
  });

  context.renderCompReportButtonState();
  assert.equal(elements.compReportButton.disabled, false);

  await context.openArtistCompReport();

  assert.equal(state.editorMode, "artist");
  assert.equal(state.album, null);
  assert.equal(state.albumSearchActive, false);
  assert.equal(state.albumSearchAlbumId, "");
  assert.deepEqual(Array.from(state.albumSearchCandidates), []);
  assert.equal(state.selectedCover, null);
  assert.equal(state.compReportVisible, true);
});

test("COMP summary and TRACK FILE columns reserve Album title space", () => {
  assert.match(cssSource, /\.comp-report-counts\{[^}]*justify-content:flex-start/);
  assert.match(appSource, /const summary = node\("div", "fallback-report-summary comp-report-counts"\)/);
  assert.match(appSource, /node\("span", "comp-count-override", `\$\{overridden\} overridden`\)/);
  assert.match(cssSource, /\.fallback-report-album\{[^}]*grid-template-columns:22px minmax\(0,1fr\) clamp\(170px,38%,310px\)/);
  assert.match(cssSource, /\.fallback-report-album-counts\{text-align:right\}/);
  assert.match(cssSource, /html\[data-theme=chalk\] \.fallback-report\{background:#081d29e8\}/);
  assert.match(cssSource, /html\[data-theme=light\] \.fallback-report\{background:#381821c9\}/);
});

test("all WebGUI MusicBrainz entry contexts use the canonical results workspace", () => {
  assert.equal((indexSource.match(/id="musicbrainzReview"/g) || []).length, 1);
  assert.match(appSource,
    /const active = decision\?\.jobKind === "comp" && decision\?\.kind !== "musicbrainz-results"/);
  assert.match(renderMusicBrainzFunction, /const directAlbum = decision\.jobKind === "direct-musicbrainz"/);
  assert.doesNotMatch(renderMusicBrainzFunction, /"EMBED Comp"/);
  assert.match(renderMusicBrainzFunction, /"Generate Candidate Artwork"/);
  assert.match(renderMusicBrainzFunction, /"STOP PROCESS"/);
});

test("EMBED Comp writes only the selected Artist COMP track at the preferred size", async () => {
  const calls = [];
  let artistUpdates = 0;
  const state = {
    queuedDecision: null,
    libraryMode: "artists", editorMode: "artist",
    compReportVisible: true,
    compTrack: {albumId: "billboard-1994", key: "10k-because-the-night", image: "/track-art"},
    artist: {id: "10k-maniacs", name: "10,000 Maniacs"},
    fx: {comp: {Brightness: 12}}, upscalePreview: {image: "/upscaled"}, renderedPreview: {comp: {image: "/rendered"}},
  };
  const context = load(writeArtworkFunction, {
    state,
    post: async (path, payload) => { calls.push([path, payload]); return {file: "Because the Night.flac", width: 1200, height: 1200}; },
    componentPayload: (kind, image, extra) => ({kind, image, adjustments: state.fx.comp, ...extra}),
    assignVisibleCompTrackStatus() {},
    renderLibrary() { assert.fail("COMP embed must preserve the Artist file list"); },
    refreshLibraryArtistRow(id, options) {
      assert.equal(id, state.artist.id);
      assert.equal(options.statusOnly, true);
      artistUpdates += 1;
    },
    renderHero() {}, renderReview() {},
    refreshQueuedAlbumAfterSave: async () => {}, setStatus() {},
    submitQueuedDecision() {},
  });

  await context.writeArtwork();

  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["/api/artist/comp-embed", {
    kind: "comp", image: "/track-art", adjustments: {Brightness: 12}, artist_id: "10k-maniacs",
    album_id: "billboard-1994", track_key: "10k-because-the-night", upscale: true,
  }]]);
  assert.equal(state.upscalePreview, null);
  assert.deepEqual(JSON.parse(JSON.stringify(state.fx.comp)), {});
  assert.equal(artistUpdates, 1);
});

test("Full Fallback EMBED Comp uses the same direct preferred-size write", async () => {
  const calls = [];
  const state = {
    queuedDecision: null, editorMode: "fallback", compReportVisible: false,
    album: {id: "billboard-1994"},
    fallbackTrack: {key: "other-performer", image: "/other-track-art"},
    fx: {comp: {Exposure: -6}}, upscalePreview: {image: "/upscaled"}, renderedPreview: {comp: null},
  };
  const context = load(writeArtworkFunction, {
    state,
    post: async (path, payload) => { calls.push([path, payload]); return {file: "Other Performer.flac", width: 1200, height: 1200}; },
    componentPayload: (kind, image, extra) => ({kind, image, adjustments: state.fx.comp, ...extra}),
    assignVisibleCompTrackStatus() {},
    renderLibrary() {}, renderHero() {}, renderReview() {},
    refreshQueuedAlbumAfterSave: async () => {}, setStatus() {},
    submitQueuedDecision() {},
  });

  await context.writeArtwork();

  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["/api/comp/embed", {
    kind: "comp", image: "/other-track-art", adjustments: {Exposure: -6},
    album_id: "billboard-1994", track_key: "other-performer", upscale: true,
  }]]);
  assert.equal(state.upscalePreview, null);
  assert.deepEqual(JSON.parse(JSON.stringify(state.fx.comp)), {});
  assert.match(appSource, /const compTrackImage = state\.editorMode === "fallback"[\s\S]*?state\.fallbackPreviewMode \? state\.fallbackTrack\?\.image : ""/);
  assert.match(appSource, /state\.fallbackPreviewMode \? state\.fallbackTrack\?\.image : ""/);
});

test("COMP repair keeps full-Fallback and Artist membership validation independent", async () => {
  const fullCalls = [], messages = [];
  const fullState = {
    editorMode: "fallback", album: {id: "billboard-1994"},
    fallbackTracks: [
      {key: "10k-because-the-night", file: "Because the Night.flac", completed: true},
      {key: "other-performer", file: "Other Performer.flac", completed: true},
    ],
  };
  const full = load(repairFallbackFunction, {
    state: fullState,
    api: async path => path.startsWith("/api/fallback/tracks") ? fullState.fallbackTracks : {status: "purple", repairable: true},
    post: async (path, payload) => {
      fullCalls.push([path, payload]);
      if (payload.track_key === "10k-because-the-night") throw new Error("simulated first-track failure");
      return {status: "green", width: 1200, height: 1200};
    },
    renderHero() {}, probeFallbackStatuses: async () => {},
    setStatus: (message, kind) => messages.push([message, kind]),
  });

  await full.repairFallback();

  assert.deepEqual(JSON.parse(JSON.stringify(fullCalls)), [
    ["/api/comp/repair", {album_id: "billboard-1994", track_key: "10k-because-the-night"}],
    ["/api/comp/repair", {album_id: "billboard-1994", track_key: "other-performer"}],
  ]);
  assert.match(messages.at(-1)[0], /1 green.*1 failed.*simulated first-track failure/);

  const artistCalls = [];
  const artistState = {
    compBusy: false, compRepairEnabled: true,
    artist: {id: "10k-maniacs"}, compTrack: null,
    compGroups: [{id: "billboard-1994", tracks: [
      {key: "10k-because-the-night", file: "Because the Night.flac", status: "purple", repairable: true},
    ]}],
  };
  const artist = load(repairArtistCompFunction, {
    state: artistState, window: {confirm: () => true},
    normalizedCompTrackStatus: value => String(value?.status || "blue").toLowerCase(),
    api: async (path, options) => { artistCalls.push([path, JSON.parse(options.body)]); return {status: "green"}; },
    renderArtistCompReport() {}, setStatus() {}, selectArtistCompTrack: async () => {},
  });

  await artist.repairArtistComp();

  assert.deepEqual(JSON.parse(JSON.stringify(artistCalls)), [["/api/artist/comp-repair", {
    artist_id: "10k-maniacs", album_id: "billboard-1994", track_key: "10k-because-the-night",
  }]]);
});

test("COMP report colors only validated artwork as complete or repairable", () => {
  assert.match(appSource, /applyCompTrackPalette\(row, track\)/);
  const context = load(compTrackStatusFunction, {});
  assert.equal(context.compTrackStatusLabel({status: "blue", image: "/verified-front"}), "Pending completion");
  assert.equal(context.compTrackStatusLabel({status: "blue", artwork_present: false}), "Pending artwork");
  assert.equal(context.compTrackStatusLabel({status: "green"}), "Artwork complete");
  assert.equal(context.compTrackStatusLabel({status: "purple"}), "Embedded thumbnail needs attention");
});

test("completed COMP work chains only within an explicit Artist scope", async () => {
  async function completedReview(current, returned) {
    const state = {
      server: {authenticated: true, setup_required: false}, libraryReady: true,
      embedQueue: [],
      jobs: [{...current, state: "waiting"}], reviewJobId: current.id,
      reviewJobState: "waiting",
      pendingCompWrite: {jobId: current.id, preview: {prepared_id: "consumed"}},
      compThumbnailPreview: {prepared_id: "consumed"}, upscalePreview: {image: "/preview"},
    };
    const statuses = [];
    const context = load(pollJobsFunction, {
      state,
      api: async path => path === "/api/jobs" ? returned.map(job => ({progress: {}, ...job}))
        : {pause_after_album: false, pause_all_albums: false},
      renderQueue() {}, refreshCompletedAlbum: async () => {}, refreshQueuedAlbumAfterSave: async () => {},
      renderHero() {}, renderReview() {}, renderPanes() {}, renderJob: async () => {},
      clearCompDerivedPreview() {
        state.pendingCompWrite = null;
        state.compThumbnailPreview = null;
        state.upscalePreview = null;
      },
      setStatus: (...values) => { statuses.push(values); },
      applyAlbumCoordination() { return false; },
      applyCompTrackCoordination() { return []; },
      $: () => ({open: false}),
    });
    await context.pollJobs();
    assert.equal(state.pendingCompWrite, null);
    assert.equal(state.compThumbnailPreview, null);
    assert.equal(state.upscalePreview, null);
    return {reviewJobId: state.reviewJobId, statuses};
  }

  const full = {id: "full-1", kind: "comp", payload: {album_id: "comp-1"}};
  const completedFull = await completedReview(full, [
    {...full, state: "done", result: {}},
    {id: "unrelated-full", kind: "comp", state: "queued", payload: {album_id: "comp-2"}},
  ]);
  assert.equal(completedFull.reviewJobId, null);
  assert.match(completedFull.statuses.at(-1)[0], /^COMP track artwork work complete/);

  const scoped = {id: "artist-1", kind: "comp", payload: {artist_id: "10k", album_id: "comp-1"}};
  const completedScoped = await completedReview(scoped, [
    {...scoped, state: "done", result: {}},
    {id: "artist-2", kind: "comp", state: "queued", payload: {artist_id: "10k", album_id: "comp-2"}},
    {id: "other-artist", kind: "comp", state: "queued", payload: {artist_id: "other", album_id: "comp-3"}},
  ]);
  assert.equal(completedScoped.reviewJobId, "artist-2");
  assert.match(completedScoped.statuses.at(-1)[0], /^COMP track artwork work complete/);
});

test("index completion survives leaving its review and publishes while library reads are pending", async () => {
  const job = {id: "index-1", kind: "index", state: "running", payload: {mode: "full"}, created_at: "2026-11-09T12:00:00Z", updated_at: "2026-11-09T12:00:00Z"};
  const state = {
    server: {authenticated: true, setup_required: false}, libraryReady: true,
    embedQueue: [], jobs: [job], reviewJobId: null, indexJobId: job.id,
    statusRevision: 12, indexStatusRevision: 12, libraryMode: "artists",
  };
  const loaded = [], statuses = [], noticeRefreshes = [];
  let finishLibrary;
  const libraryRead = new Promise(resolve => { finishLibrary = resolve; });
  const context = load(pollJobsFunction, {
    state,
    api: async path => path === "/api/jobs" ? [{...job, state: "done", progress: {}, result: {
      mode: "full", artists: 51, identified_albums: 210, fallback_albums: 6,
      changed_albums: 4, removed_albums: 1,
    }, updated_at: "2026-11-09T12:04:47Z"}] : {pause_after_album: false, pause_all_albums: false},
    renderQueue() {}, refreshCompletedAlbum: async () => {}, refreshQueuedAlbumAfterSave: async () => {},
    renderHero() {}, renderReview() {}, renderJob: async () => {},
    loadLibrary: (query, options) => { loaded.push([query, options.announce]); return libraryRead; },
    checkLibraryChanges: async () => { noticeRefreshes.push(true); },
    libraryChangeProbeFailed(error) { throw error; },
    setStatus: (...values) => { statuses.push(values); ++state.statusRevision; },
    applyAlbumCoordination() { return []; }, applyCompTrackCoordination() { return []; },
    $: id => ({open: false, value: id === "artistSearch" ? "adam" : ""}),
  });

  await context.pollJobs();
  await context.pollJobs();

  assert.deepEqual(loaded, [["adam", false]]);
  assert.deepEqual(noticeRefreshes, [true]);
  assert.deepEqual(statuses, [[
    "PostgreSQL full refresh complete · 51 Artists · 210 Albums · 6 Fallback · elapsed 4m 47s · 4 changed · 1 removed",
    "ready",
  ]]);
  finishLibrary();
});

test("a fast submitted index is announced once and an old index cannot replace newer status", async () => {
  const job = {id: "index-1", kind: "index", state: "done", progress: {}, payload: {mode: "full"}, result: {}};
  for (const statusRevision of [8, 9]) {
    const state = {
      server: {authenticated: true, setup_required: false}, libraryReady: true,
      embedQueue: [], jobs: [], submittedIndexJobId: job.id, statusRevision, indexStatusRevision: 8,
    };
    const statuses = [], loaded = [];
    const context = load(pollJobsFunction, {
      state, api: async path => path === "/api/jobs" ? [job] : {},
      renderQueue() {}, loadLibrary: async () => { loaded.push(true); },
      checkLibraryChanges: async () => {}, libraryChangeProbeFailed(error) { throw error; },
      applyAlbumCoordination: () => [], applyCompTrackCoordination: () => [],
      setStatus: (...values) => { statuses.push(values); },
      $: () => ({value: ""}),
    });
    await context.pollJobs();
    await context.pollJobs();
    assert.deepEqual(loaded, [true]);
    assert.equal(state.submittedIndexJobId, null);
    assert.equal(statuses.length, statusRevision === 8 ? 1 : 0);
    if (statusRevision === 8) assert.match(statuses[0][0], /PostgreSQL full refresh complete/);
  }
});

test("PostgreSQL refresh cancellation reports preserved published catalog", async () => {
  const job = {id: "index-1", kind: "index", state: "running", payload: {mode: "full"}, progress: {}};
  const state = {
    server: {authenticated: true, setup_required: false}, libraryReady: true,
    embedQueue: [],
    jobs: [job], reviewJobId: job.id, reviewJobState: "running", libraryMode: "artists",
  };
  const statuses = [];
  const context = load(pollJobsFunction, {
    state,
    api: async path => path === "/api/jobs" ? [{...job, state: "cancelled"}]
      : path === "/api/library/index-status" ? {generation: null}
      : {pause_after_album: false, pause_all_albums: false},
    renderQueue() {}, refreshCompletedAlbum: async () => {}, refreshQueuedAlbumAfterSave: async () => {},
    renderHero() {}, renderReview() {}, renderJob: async () => {}, loadLibrary: async () => {},
    setStatus: (...values) => { statuses.push(values); },
    applyAlbumCoordination() { return []; }, applyCompTrackCoordination() { return []; },
    $: () => ({open: false, value: "", hidden: false, style: {}, classList: {remove() {}, add() {}}}),
  });

  await context.pollJobs();

  assert.deepEqual(statuses.at(-1), [
    "PostgreSQL full refresh cancelled · published catalog preserved",
    "ready",
  ]);
});

test("PostgreSQL full refresh announces work before closing Settings", () => {
  assert.match(operationsSource, /PostgreSQL full refresh started · scanning the music library/);
  assert.match(operationsSource, /setStatus\("PostgreSQL full refresh started[^\n]+"busy"\);\s*\$\("workspaceDialog"\)\.close\(\)/);
  assert.match(operationsSource, /phase === "windows-reconciliation"/);
  assert.match(operationsSource, /Library reconciliation partially completed/);
  assert.doesNotMatch(operationsSource, /PostgreSQL refresh complete · updating the library view/);
});

test("queued COMP candidates submit adjustment and upscale intent with the exact candidate number", async () => {
  const submitted = [];
  const state = {
    queuedDecision: {
      jobKind: "comp", payload: {artist_id: "artist-1", album_id: "comp-1", track_keys: ["track-1"]},
      context: {album_id: "comp-1", track_key: "track-1"}, selected: {queueValue: 4, image: "/candidate-4"},
    },
    editorMode: "artist", compReportVisible: true, artist: {id: "artist-1"},
    compTrack: {albumId: "comp-1", key: "track-1", image: "/current"},
    fx: {comp: {Contrast: 8}}, upscalePreview: {image: "/preview"},
  };
  const context = load(writeArtworkFunction, {
    state,
    musicBrainzExistingPreview: () => null,
    submitQueuedDecision: async value => { submitted.push(JSON.parse(value)); },
  });

  await context.writeArtwork();

  assert.deepEqual(JSON.parse(JSON.stringify(submitted)), [{
    action: "webgui-embed-track", number: 4,
    artwork: {image: "/candidate-4", adjustments: {Contrast: 8}, upscale: true},
  }]);
});

test("the internal COMP thumbnail preparation remains bound to the selected track", async () => {
  const requests = [];
  const statuses = [];
  const state = {
    queuedDecision: {
      jobKind: "comp", jobId: "job-1", nonce: "prompt-1",
      payload: {artist_id: "artist-1", album_id: "comp-1", track_keys: ["track-1"]},
      context: {album_id: "comp-1", track_key: "track-1"},
      selected: {image: "/candidate-1"},
    },
    editorMode: "artist", compReportVisible: true, artist: {id: "artist-1"},
    compTrack: {albumId: "comp-1", key: "track-1", image: "/current"}, fx: {comp: {Brightness: 7}},
    upscalePreview: {image: "/upscaled", width: 1800, height: 1800},
    compThumbnailPreview: null, pendingCompWrite: null,
  };
  const context = load(compThumbnailFunctions, {
    state,
    musicBrainzPreviewOption: () => null, musicBrainzExistingPreview: () => null,
    componentPayload: (_kind, image, extra) => ({image, adjustments: state.fx.comp, ...extra}),
    post: async (path, payload) => {
      requests.push({path, payload});
      return {prepared_id: "a".repeat(32), sha256: "b".repeat(64), image: "/prepared", width: 1200, height: 1200, bytes: 900, audio_written: false};
    },
    setStatus(...values) { statuses.push(values); }, renderPanes() {}, renderReview() {},
  });

  await context.prepareCompThumbnail({announce: false});

  assert.equal(requests[0].path, "/api/artist/comp-thumbnail-preview");
  assert.deepEqual(JSON.parse(JSON.stringify(requests[0].payload)), {
    image: "/candidate-1", adjustments: {Brightness: 7}, artist_id: "artist-1",
    album_id: "comp-1", track_key: "track-1", upscale: true,
  });
  assert.equal(state.compThumbnailPreview.image, "/prepared");
  assert.equal(state.compThumbnailPreview.audio_written, false);
  assert.deepEqual(statuses, []);
});

test("COMP Upscale Preview reports the applied scale and prepared embedded size", () => {
  const context = load(upscalePreviewStatusFunction, {});
  const status = context.upscalePreviewStatus(
    {
      width: 1800, height: 1800,
      reason: "Upscaled 1500 × 1500 → 1800 × 1800 (120% to 1800px Ideal)",
    },
    {width: 1200, height: 1200},
    true,
  );
  assert.equal(
    status,
    "Upscale preview · Upscaled 1500 × 1500 → 1800 × 1800 (120% to 1800px Ideal) · Embedded Thumb Ready · 1200 × 1200 · no audio written",
  );
  assert.doesNotMatch(status, /200%/);
});

test("queued EMBED Comp accepts an already prepared thumbnail identity and digest", async () => {
  const decisions = [];
  const prepared = {prepared_id: "a".repeat(32), sha256: "b".repeat(64), image: "/prepared", owner: "owner"};
  const state = {
    queuedDecision: {
      jobKind: "comp", jobId: "job-1",
      payload: {artist_id: "artist-1", album_id: "comp-1", track_keys: ["track-1"]},
      context: {album_id: "comp-1", track_key: "track-1"}, selected: {queueValue: 2, image: "/candidate-2"},
    },
    editorMode: "artist", compReportVisible: true, artist: {id: "artist-1"},
    compTrack: {albumId: "comp-1", key: "track-1", image: "/current"},
    fx: {comp: {}}, upscalePreview: null, pendingCompWrite: null,
  };
  const context = load(writeArtworkFunction, {
    state, activeCompPrepared: () => prepared,
    musicBrainzExistingPreview: () => null,
    submitQueuedDecision: async value => decisions.push(JSON.parse(value)),
  });

  await context.writeArtwork();

  assert.equal(decisions[0].artwork.prepared_id, prepared.prepared_id);
  assert.equal(decisions[0].artwork.prepared_sha256, prepared.sha256);
  assert.equal(state.pendingCompWrite.preview.image, "/prepared");
  state.queuedDecision = null;
  await context.writeArtwork();
  assert.equal(decisions.length, 1, "a consumed preview cannot submit a second write while the job is in flight");
});

test("selected existing library artwork embeds directly without a second candidate screen", async () => {
  const decisions = [];
  const state = {
    queuedDecision: {
      kind: "musicbrainz-results", jobKind: "comp", jobId: "job-existing",
      context: {album_id: "comp-1", track_key: "track-1"}, payload: {album_id: "comp-1", track_keys: ["track-1"]},
      selectedExisting: 1, existingArtwork: [
        {image: "/existing-one", title: "One"},
        {image: "/existing-two", title: "Two"},
      ],
    },
    editorMode: "fallback", album: {id: "comp-1"}, fallbackTrack: {key: "track-1"},
    fx: {comp: {Contrast: 9}}, upscalePreview: {image: "/upscaled"}, pendingCompWrite: null,
  };
  const context = load(writeArtworkFunction, {
    state,
    musicBrainzExistingPreview: decision => decision.existingArtwork[decision.selectedExisting],
    submitQueuedDecision: async (value, options) => {
      assert.equal(options.embeddingComp, true);
      decisions.push(JSON.parse(value));
    },
  });

  await context.writeArtwork();

  assert.deepEqual(JSON.parse(JSON.stringify(decisions)), [{
    action: "webgui-embed-existing", number: 2,
    artwork: {image: "/existing-two", adjustments: {Contrast: 9}, upscale: true},
  }]);
});

test("selected MusicBrainz release embeds directly from the exact release preview", async () => {
  const decisions = [];
  const state = {
    queuedDecision: {
      kind: "musicbrainz-results", jobKind: "comp", jobId: "job-release",
      context: {album_id: "comp-1", track_key: "track-1"}, payload: {album_id: "comp-1", track_keys: ["track-1"]},
      selectedResult: 0, selectedExisting: null, existingArtwork: [],
      options: [{artwork_preview_url: "/api/image/exact-release"}],
    },
    editorMode: "fallback", album: {id: "comp-1"}, fallbackTrack: {key: "track-1"},
    fx: {comp: {Brightness: 7}}, upscalePreview: {image: "/upscaled"}, pendingCompWrite: null,
  };
  const context = load(writeArtworkFunction, {
    state,
    musicBrainzExistingPreview: () => null,
    musicBrainzArtworkSource: option => option?.artwork_preview_url || "",
    submitQueuedDecision: async value => decisions.push(JSON.parse(value)),
  });

  await context.writeArtwork();

  assert.deepEqual(JSON.parse(JSON.stringify(decisions)), [{
    action: "webgui-embed-release", number: 1,
    artwork: {
      image: "/api/image/exact-release",
      adjustments: {Brightness: 7}, upscale: true,
    },
  }]);
});

test("Current Album COMP upload replaces the selected track from empty or populated MusicBrainz results", async () => {
  for (const options of [[], [{id: "another-release"}]]) {
    const decisions = [];
    const selected = {uploaded: true, replaceCompTrack: true, image: "/api/image/disposable-cover"};
    const decision = {
      kind: "musicbrainz-results", jobKind: "comp", jobId: "job",
      context: {album_id: "comp-1", track_key: "track-1"},
      payload: {album_id: "comp-1", track_keys: ["track-1"]},
      selectedResult: options.length ? 0 : null, selected, options,
    };
    const context = load(writeArtworkFunction, {
      state: {queuedDecision: decision, editorMode: "fallback", album: {id: "comp-1"},
        fallbackTrack: {key: "track-1"}, fx: {}},
      activeCompPrepared: () => null,
      submitQueuedDecision: async value => decisions.push(JSON.parse(value)),
    });
    await context.writeArtwork();
    assert.equal(decisions.length, 1);
    assert.equal(decisions[0].action, "webgui-embed-upload");
    assert.equal(decisions[0].artwork.image, selected.image);
    assert.equal(decisions[0].number, undefined);
  }
  assert.match(appSource, /musicbrainz-current-heading[\s\S]*?musicbrainz-info-link", "Upload Art"[\s\S]*?replaceCompTrack: true/);
});

test("Fallback embedded art is hidden until explicit report preview mode", () => {
  const state = {
    editorMode: "fallback", fallbackPreviewMode: false,
    fallbackTrack: {image: "/embedded-cover"}, queuedDecision: null,
  };
  const context = load(editableArtworkFunctions, {
    state, musicBrainzPreviewOption: () => null, musicBrainzExistingPreview: () => null,
  });
  assert.equal(context.editableArtworkSource(), "");
  state.fallbackPreviewMode = true;
  assert.equal(context.editableArtworkSource(), "/embedded-cover");
  assert.match(operationsSource,
    /musicBrainzPreviewOption\(decision\) \|\| musicBrainzExistingCandidate\(decision\)\)\) return/);
  assert.match(operationsSource,
    /state\.fallbackPreviewMode \? state\.fallbackTrack\?\.image : ""/);
});

test("Artist COMP embedded art is hidden until explicit report preview mode", () => {
  const state = {
    editorMode: "artist", compReportVisible: true, compPreviewMode: false,
    compTrack: {image: "/embedded-cover"}, queuedDecision: null,
  };
  const context = load(editableArtworkFunctions, {
    state, musicBrainzPreviewOption: () => null, musicBrainzExistingPreview: () => null,
  });
  assert.equal(context.editableArtworkSource(), "");
  state.compPreviewMode = true;
  assert.equal(context.editableArtworkSource(), "/embedded-cover");
});

test("Album MusicBrainz editing cannot fall through to stale candidate artwork", () => {
  const state = {
    editorMode: "album",
    album: {id: "album-1", cover: "/current-cover"},
    selectedCover: {image: "/stale-provider-candidate"},
    queuedDecision: {
      kind: "musicbrainz-results", jobKind: "direct-musicbrainz",
      selectedResult: 0, hoveredResult: null, selectedExisting: null,
      options: [{title: "No artwork release", artwork_preview_error: "unavailable"}],
      existingArtwork: [],
    },
  };
  const context = load(editableArtworkFunctions, {
    state,
    musicBrainzArtworkSource: option => option?.artwork_preview_url || "",
  });

  assert.equal(context.editableArtworkSource(), "");
  state.queuedDecision.options[0].artwork_preview_url = "/api/image/exact-release-cover";
  assert.equal(context.editableArtworkSource(), "/api/image/exact-release-cover");
  state.queuedDecision.hoveredResult = 1;
  state.queuedDecision.options.push({title: "Hover-only missing artwork"});
  assert.equal(context.editableArtworkSource(), "/api/image/exact-release-cover");
});

test("Album embedding stages the exact editable artwork source", () => {
  const state = {album: {id: "album-1"}, upscalePreview: null};
  const context = load(coverPayloadFunction, {
    state,
    editableArtworkSource: () => "/exact-selected-release",
    componentPayload: (kind, image, extra) => ({kind, image, ...extra}),
  });

  assert.deepEqual(JSON.parse(JSON.stringify(context.coverPayload())), {
    kind: "cover", image: "/exact-selected-release", album_id: "album-1", upscale: false,
  });
});

test("Selected Artwork follows the report track instead of an unrelated queued COMP decision", async () => {
  const calls = [];
  const state = {
    queuedDecision: {
      jobKind: "comp", jobId: "old-job",
      payload: {artist_id: "old-artist", album_id: "old-comp", track_keys: ["old-track"]},
      context: {album_id: "old-comp", track_key: "old-track"},
      selected: {queueValue: 5, image: "/old-candidate"},
    },
    editorMode: "artist", compReportVisible: true,
    artist: {id: "a-ha"},
    compTrack: {albumId: "new-comp", key: "take-on-me", image: "/current-thumb"},
    fx: {comp: {}}, upscalePreview: {image: "/current-upscale"}, renderedPreview: {comp: null},
  };
  const context = load(writeArtworkFunction, {
    state,
    post: async (path, payload) => { calls.push([path, payload]); return {file: "Take on Me.flac", width: 1200, height: 1200}; },
    componentPayload: (kind, image, extra) => ({kind, image, ...extra}),
    assignVisibleCompTrackStatus() {},
    renderLibrary() {}, renderHero() {}, renderReview() {},
    refreshQueuedAlbumAfterSave: async () => {}, setStatus() {}, submitQueuedDecision() { throw new Error("stale queue was submitted"); },
  });

  await context.writeArtwork();

  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [["/api/artist/comp-embed", {
    kind: "comp", image: "/current-thumb", artist_id: "a-ha", album_id: "new-comp",
    track_key: "take-on-me", upscale: true,
  }]]);
});

test("COMP Selected Artwork keeps the Windows button contract", () => {
  assert.match(operationsSource, /\$\("writeButton"\)\.textContent = compContext \? "EMBED Comp"/);
  assert.match(operationsSource, /\$\("embedBatchButton"\)\.textContent = "EMBED Batch"/);
  assert.match(operationsSource, /\$\("embedBatchButton"\)\.disabled = compContext \|\|/);
  assert.doesNotMatch(operationsSource, /textContent = compContext \? "EMBED Thumbs"/);
  assert.match(appSource, /\$\("writeButton"\)\.addEventListener\("click", \(\) => runAction\(\(\) => artistArtworkSelection\(\)\s+\? writeArtworkOnce\(\)\s+: runProcessingCommand\(compContextActive\(\) \? "Preparing COMP artwork…" : "Writing artwork…", writeArtworkOnce\)\)\)/);
  assert.match(appSource, /\$\("embedBatchButton"\)\.addEventListener\("click", \(\) => runAction\(\(\) => runProcessingCommand\([\s\S]*?stageAlbumOnce\)\)\)/);
  assert.match(operationsSource, /Writing selected cover…/);
  assert.match(operationsSource, /Writing selected Artist Art…/);
  assert.match(operationsSource, /Embedding selected COMP artwork…/);
  assert.match(operationsSource, /Staging cover and Album embedding…/);
  assert.match(appSource, /const previewResult = \(\) => \{[\s\S]*?previewMusicBrainzResult\(decision, resultIndex\)/);
  assert.match(appSource, /addEventListener\("mouseenter", previewResult\)/);
  assert.match(appSource, /const previewExisting = \(\) => \{[\s\S]*?clearCompDerivedPreview\(\);[\s\S]*?decision\.hoveredExisting = index; renderReview\(\);/);
  assert.match(appSource, /addEventListener\("mouseenter", previewExisting\)/);
  assert.doesNotMatch(appSource, /musicbrainz-release-actions[\s\S]*?const embed = node\("button", "primary", "EMBED Comp"\)/);
  assert.match(operationsSource, /\$\("writeButton"\)\.textContent = decision\.jobKind === "comp"\s+\? \(compWritePending \|\| state\.writePending \? "EMBEDDING…" : "EMBED Comp"\)/);
  assert.match(appSource, /"Generate Candidate Artwork"/);
  assert.match(appSource, /Search every enabled artwork source for this selected MusicBrainz release/);
  assert.match(appSource, /candidates\.addEventListener\("click", \(\) => runAction\(\(\) => submitQueuedDecision\(resultIndex \+ 1\)\)\)/);
  assert.match(appSource, /\["scan", "comp", "direct-musicbrainz"\]\.includes\(decision\.jobKind\)/);
  assert.match(operationsSource, /state\.queuedDecision\?\.jobKind === "direct-musicbrainz"\) clearQueuedDecision\(\)/);
  assert.match(operationsSource, /\["scan", "comp"\]\.includes\(state\.queuedDecision\?\.jobKind\)/);
  assert.doesNotMatch(appSource, /"Use Selected Album"/);
  assert.match(appSource, /else if \(musicBrainzPreviewOption\(decision\) && !decision.selected\?\.uploaded\)[\s\S]*?MusicBrainz Release Cover/);
});

test("saved panel sizes restore only after the authenticated workspace is visible", () => {
  assert.doesNotMatch(appSource, /\nrestoreLayout\(\);\ninstallSplitter/);
  assert.match(operationsSource, /document\.body\.className = "authenticated";[\s\S]*renderAll\(\);[\s\S]*requestAnimationFrame\(\(\) => \{ restoreLayout\(\); fitReviewToViewport\(\); \}\)/);
  assert.match(appSource, /const layoutStorageKey = "splined\.browser-preview\.layout"/);
  assert.match(appSource, /function saveLayout\(\)[\s\S]*localStorage\.setItem\(layoutStorageKey/);
});

test("changing report tracks does not cancel an active COMP batch", async () => {
  const calls = [];
  const statuses = [];
  const state = {
    queuedDecision: {
      jobKind: "comp", jobId: "old-job",
      payload: {artist_id: "old-artist", album_id: "old-comp", track_keys: ["old-track"]},
      context: {album_id: "old-comp", track_key: "old-track"},
    },
    reviewJobId: "old-job", reviewJobState: "waiting", jobs: [],
  };
  const context = load(compDecisionFunctions, {
    state,
    post: async (path, payload) => calls.push([path, payload]),
    activeLaunchJobs: () => [{id: "old-job", kind: "comp", state: "waiting"}],
    setStatus: message => statuses.push(message),
    renderCandidateLaunchControl() {},
  });

  const allowed = await context.cancelMismatchedCompWork({artist_id: "new-artist", album_id: "new-comp", track_key: "new-track"});

  assert.equal(allowed, false);
  assert.deepEqual(calls, []);
  assert.equal(state.queuedDecision.jobId, "old-job");
  assert.equal(state.reviewJobId, "old-job");
  assert.match(statuses[0], /STOP PROCESS/);
});

test("Artist navigation cannot replace an active COMP batch", async () => {
  const statuses = [];
  let cancelled = false;
  const state = {launchActive: true, queuedDecision: {jobKind: "comp"}};
  const context = load(chooseArtistFunction, {
    state,
    activeLaunchJobs: () => [{id: "comp-1", kind: "comp", state: "waiting"}],
    setStatus: message => statuses.push(message),
    renderCandidateLaunchControl() {},
    cancelActiveCompWork: async () => { cancelled = true; },
  });

  await context.chooseArtist("other-artist");

  assert.equal(cancelled, false);
  assert.match(statuses[0], /STOP PROCESS/);
});

test("the latest explicit Artist selection owns its Albums across passive and out-of-order responses", async () => {
  const waiters = new Map();
  const arrived = new Map();
  const state = {selectionRequest: 0, searchRequest: 0, artistMetadataRequest: 0, artists: [], mediaSelected: new Set()};
  const context = load(chooseArtistFunction, {
    state,
    cancelActiveCompWork: async () => {},
    clearFocusCandidates() {}, resetFocusAdjustments() {},
    renderHero() {}, renderSources() {}, renderCandidates() {}, renderWorkspace() {}, renderAll() {},
    setStatus() {}, resetCandidateFilters() {}, updateSourceCounts() {}, auditEvent() {},
    precompileArtistCompReport() {}, requestAnimationFrame() {}, setTimeout() {},
    api: url => {
      const id = decodeURIComponent(url.split("id=")[1]);
      return new Promise(resolve => {
        waiters.set(id, resolve);
        arrived.get(id)?.();
      });
    },
    markSelectedArtist(artist) {
      state.mediaSelected.clear();
      for (const album of artist.albums) state.mediaSelected.add(album.id);
    },
  });
  const start = (id, select = true) => {
    const requested = new Promise(resolve => arrived.set(id, resolve));
    return {requested, selection: context.chooseArtist(id, select)};
  };
  const initial = start("initial", false);
  await initial.requested;
  const first = start("first");
  await first.requested;
  const latest = start("latest");
  await latest.requested;
  const latePassive = context.chooseArtist("late-passive", false);
  assert.deepEqual([...waiters.keys()], ["initial", "first", "latest"]);

  const respond = id => waiters.get(id)({
    artist: {id, name: id, albums: [{id: `${id}-one`}, {id: `${id}-two`}]},
    comp_albums: [],
  });
  respond("latest");
  await latest.selection;
  respond("first");
  respond("initial");
  await Promise.all([first.selection, initial.selection, latePassive]);
  assert.equal(state.artist.id, "latest");
  assert.deepEqual([...state.mediaSelected], ["latest-one", "latest-two"]);
});

test("Album navigation cannot replace an active COMP batch", async () => {
  const statuses = [];
  let cancelled = false;
  const state = {launchActive: false, queuedDecision: {jobKind: "comp"}};
  const context = load(chooseAlbumFunction, {
    state,
    activeLaunchJobs: () => [],
    setStatus: message => statuses.push(message),
    renderCandidateLaunchControl() {},
    cancelActiveCompWork: async () => { cancelled = true; },
  });

  await context.chooseAlbum("other-album");

  assert.equal(cancelled, false);
  assert.match(statuses[0], /STOP PROCESS/);
});

test("matching Album preference verifies each new COMP Track before offering a title match", async () => {
  const state = {compPreferredAlbum: {artistId: "artist", albumRef: "local-A"}, compare: new Set()};
  const commands = [], scheduled = [];
  const context = load(queuedMusicBrainzFunction, {
    state, $: () => ({open:false}), resetCandidateFilters() {}, focusQueuedAlbum: async () => {},
    renderWorkspace() {}, renderSources() {}, renderCandidates() {}, renderReview() {}, setStatus() {},
    setTimeout: cb => scheduled.push(cb), activeArtworkDecision: () => state.queuedDecision,
    runAction: cb => cb(), submitQueuedDecision: value => commands.push([value,state.queuedDecision.nonce]),
  });
  const cover = {kind:"artist-album-cover-title",album_ref:"local-A",image:"local"};
  const other = {...cover,album_ref:"local-B"};
  const show = async (album, track, nonce, status, items, artist="artist") => {
    const job = {id:album, kind:"comp", payload:{artist_id:artist,album_id:album,track_keys:[track]},
      progress:{current:{musicbrainz_existing:{items}}}};
    const prompt = {nonce,context:{album_id:album,track_key:track,track_title:track,
      local_first:!status, identity:{status, recording_status:status, artist_status:status}}};
    await context.presentQueuedMusicBrainz(job,prompt,[]);
    return state.queuedDecision.selectedExisting;
  };
  for (const [album,track] of [["2019","single"],["2018","single"],["2017","another song"]]) {
    assert.equal(await show(album,track,album,null,[other,cover]),null);
    scheduled.shift()();
    assert.equal(await show(album,track,album+"-checked","valid",[cover,other]),0);
  }
  assert.equal(await show("unconfirmed","single","failed","unresolved",[cover]),null);
  assert.equal(await show("different","single","no-match",null,[other]),null);
  assert.equal(await show("different","single","wrong-artist",null,[cover],"other"),null);
  assert.equal(scheduled.length,0);
  await show("abandoned","single","stale",null,[cover]);
  await show("new","different","current",null,[other]);
  scheduled.shift()();
  assert.deepEqual(commands,[["m","2019"],["m","2018"],["m","2017"]]);
});

test("MusicBrainz release prompt stays on the Artist COMP track", async () => {
  const focused = [];
  const state = {
    queuedDecision: null, candidates: [{image: "old"}], workspace: "embed",
    activeSource: "amazon", compare: new Set(["old"]),
  };
  const options = [{
    id: "release-1994", recording_id: "recording-because-the-night",
    recording_artist: "10,000 Maniacs", track: "Because the Night",
    title: "Billboard Hot 100 Singles of 1994", release_class: "Compilation", score: "100",
  }];
  const job = {
    id: "job-1", kind: "comp",
    payload: {artist_id: "10k-maniacs", album_id: "billboard-1994", track_keys: ["10k-because-the-night"]},
    progress: {current: {
      fallback_authority: {artist: "10,000 Maniacs", track: "Because the Night"},
      musicbrainz_existing: {items: [
        {title: "Campfire Songs", image: "/api/image/existing", kind: "embedded-track"},
        {title: "Folder Cover", image: "/api/image/folder", kind: "recording-match"},
        {title: "Artist Album", image: "/api/image/artist-album", kind: "artist-album-cover", album_ref: "album-ref"},
      ]},
    }},
  };
  const prompt = {nonce: "nonce-1", context: {
    kind: "musicbrainz-results", album_id: "billboard-1994", track_key: "10k-because-the-night",
    identity: {status: "valid", friendly_artist: "10,000 Maniacs", friendly_title: "Because the Night"},
    current_album: {artist: "Various Artists", title: "Billboard Hot 100 Singles of 1994"},
  }};
  const context = load(queuedMusicBrainzFunction, {
    state,
    $: () => ({open: false, close() {}}),
    resetCandidateFilters() {},
    focusQueuedAlbum: async decision => { focused.push(decision); },
    renderWorkspace() {}, renderSources() {}, renderCandidates() {}, renderReview() {}, setStatus() {},
  });

  await context.presentQueuedMusicBrainz(job, prompt, options);

  assert.equal(state.workspace, "find");
  assert.equal(state.candidates.length, 0);
  assert.equal(state.queuedDecision.kind, "musicbrainz-results");
  assert.equal(state.queuedDecision.context.track_artist, "10,000 Maniacs");
  assert.equal(state.queuedDecision.context.track_title, "Because the Night");
  assert.deepEqual(state.queuedDecision.payload.track_keys, ["10k-because-the-night"]);
  assert.equal(state.queuedDecision.options[0].recording_id, "recording-because-the-night");
  assert.equal(state.queuedDecision.existingArtwork[0].title, "Campfire Songs");
  assert.equal(state.queuedDecision.existingArtwork[1], null);
  assert.equal(state.queuedDecision.existingArtwork[2].title, "Artist Album");
  assert.equal(state.queuedDecision.context.identity.status, "valid");
  assert.equal(state.queuedDecision.selectedResult, null);
  assert.equal(focused.length, 1);

  state.compPreferredAlbum = {artistId: "10k-maniacs", albumRef: "album-ref"};
  await context.presentQueuedMusicBrainz(job, {...prompt, nonce: "nonce-next"}, options);
  assert.equal(state.queuedDecision.selectedExisting, 2);
  state.queuedDecision.selectedResult = 0;
  state.queuedDecision.artistFilter = "10,000 Maniacs";
  await context.presentQueuedMusicBrainz(job, {...prompt, nonce: "nonce-next"}, options);
  assert.equal(state.queuedDecision.selectedResult, 0);
  assert.equal(state.queuedDecision.artistFilter, "10,000 Maniacs");
  assert.match(appSource, /musicbrainz-existing-select", selected \? "SELECTED" : "SELECT EXISTING"/);
  assert.match(operationsSource, /async function selectExistingMusicBrainzArtwork\(index\)/);
  assert.match(operationsSource, /async function useSelectedExistingMusicBrainzArtwork\(\)/);
});

test("a coverless MusicBrainz edition returns to the remaining COMP release results", async () => {
  const statuses = [];
  const state = {
    queuedDecision: null, candidates: [], sourceDiagnostics: [],
    activeSource: "", compare: new Set(), workspace: "find",
  };
  const options = [
    {id: "westwood", family_id: "westwood-family"},
    {id: "room-112", family_id: "room-family"},
  ];
  const job = {
    id: "job-112", kind: "comp", payload: {track_keys: ["u-already-know"]},
    progress: {current: {
      fallback_authority: {artist: "112", track: "U Already Know"},
      diagnostics: {items: [["musicbrainz", "Westwood: Heat has no artwork candidates; choose another MusicBrainz release."]]},
    }},
  };
  const prompt = {nonce: "alternate-release", context: {kind: "musicbrainz-results"}};
  const context = load(queuedMusicBrainzFunction, {
    state,
    $: () => ({open: false, close() {}}),
    resetCandidateFilters() {}, focusQueuedAlbum: async () => {},
    renderWorkspace() {}, renderSources() {}, renderCandidates() {}, renderReview() {},
    setStatus: message => statuses.push(message),
  });

  await context.presentQueuedMusicBrainz(job, prompt, options);

  assert.equal(state.queuedDecision.options.length, 2);
  assert.match(statuses.at(-1), /Westwood: Heat has no artwork candidates/);
  assert.match(statuses.at(-1), /2 MusicBrainz results remain for 112 — U Already Know/);
  assert.doesNotMatch(statuses.at(-1), /^No artwork candidates are available/);
});

test("existing MusicBrainz library art becomes the active COMP candidate", async () => {
  const statuses = [];
  const state = {
    queuedDecision: {
      jobId: "comp-existing", jobKind: "comp", nonce: "mb-results",
      selected: null, previousCandidates: [], previousSourceDiagnostics: [],
    },
    candidates: [], sourceDiagnostics: [], activeSource: "", compare: new Set(),
    pendingCompWrite: null, workspace: "find",
    pendingMusicBrainzExisting: {
      jobId: "comp-existing", albumId: "billboard-2004", trackKey: "here-without-you",
      title: "Away From the Sun",
    },
  };
  const context = load(queuedCandidateSelectionFunctions, {
    state,
    $: () => ({open: false}),
    resetCandidateFilters() {},
    focusQueuedAlbum: async () => {},
    renderWorkspace() {}, renderSources() {}, renderCandidates() {}, renderReview() {},
    setStatus: (...values) => statuses.push(values),
  });

  await context.presentQueuedCandidates(
    {id: "comp-existing", kind: "comp", payload: {}, progress: {current: {fallback_authority: {}, diagnostics: {items: []}}}},
    {nonce: "candidate-review", context: {album_id: "billboard-2004", track_key: "here-without-you"}},
    [{image: "/api/image/away", source: "local-library", title: "Away From the Sun", number: 1, width: 1200, height: 1200}],
  );

  assert.equal(state.queuedDecision.selected.image, "/api/image/away");
  assert.equal(state.queuedDecision.selected.queueValue, 1);
  assert.equal(state.pendingMusicBrainzExisting, null);
  assert.match(statuses.at(-1)[0], /Upscale Preview or EMBED Comp/);
});

test("MusicBrainz result decisions ignore stale image candidates and preserve result numbering", async () => {
  let presented;
  const options = [
    {id: "other-release", artist: "Other Performer", track: "Other Track", title: "Other Release"},
    {id: "release-1994", recording_artist: "10,000 Maniacs", track: "Because the Night", title: "Billboard Hot 100 Singles of 1994"},
  ];
  const job = {
    id: "job-1", kind: "comp", state: "waiting", payload: {}, error: "",
    progress: {message: "review", prompt: {nonce: "nonce-1", context: {kind: "musicbrainz-results", options}},
      current: {candidates: {items: [{image: "/stale.jpg"}]}}},
  };
  const context = load(renderJobFunction, {
    presentQueuedMusicBrainz: async (...args) => { presented = args; },
    presentQueuedCandidates: async () => { throw new Error("stale image candidates were presented"); },
  });

  await context.renderJob(job);

  assert.equal(presented[0], job);
  assert.deepEqual(presented[2], options);

  const renderer = load(renderMusicBrainzFunction, {});
  const grouped = renderer.musicBrainzFamilies([
    {...options[0], family_id: "verified", family_title: "Verified Release", score: "100", release_class: "Compilation", release_artist: "Various Artists"},
    {...options[1], family_id: "campfire", family_title: "Campfire Songs", score: "95", release_class: "Compilation", release_artist: "10,000 Maniacs"},
    {...options[1], id: "release-2004-eu", family_id: "campfire", family_title: "Campfire Songs", score: "95", release_class: "Compilation", release_artist: "10,000 Maniacs"},
    {...options[0], family_id: "appearance", family_title: "Other Release", score: "70", release_class: "Soundtrack", release_artist: "Various Artists"},
  ]);
  assert.equal(grouped.length, 3);
  assert.equal(grouped[0].title, "Campfire Songs");
  assert.equal(grouped[0].options.length, 2);
  assert.equal(grouped[0].section, 0);
  assert.equal(grouped[1].title, "Verified Release");
  assert.equal(grouped[1].section, 1);
  assert.equal(grouped[2].section, 2);
  assert.match(appSource, /originalIndex[\s\S]*previewMusicBrainzResult\(decision, resultIndex, true\)/);
});

test("COMP review matches the shared family and edition order and Artist filter", () => {
  const fixture = JSON.parse(readFileSync(
    new URL("../../../../tests/fixtures/comp-musicbrainz-review.json", import.meta.url), "utf8",
  ));
  const renderer = load(renderMusicBrainzFunction, {});
  const decision = {jobKind: "comp"};
  const rows = editions => Array.from(renderer.musicBrainzFamilies(editions, "Big Pun", true))
    .flatMap(family => Array.from(family.options, ({option}) => [family.section, family.key, option.id]));
  assert.deepEqual(rows(fixture.editions), fixture.ordered);
  assert.deepEqual(rows(fixture.editions.filter(option =>
    renderer.musicBrainzFilterArtist(decision, option) === "Various Artists")), fixture.various_artists);
});

test("MusicBrainz zero-result prompts open the authority workspace", async () => {
  let presented;
  const job = {id: "job-empty", kind: "comp", state: "waiting", payload: {}, error: "", progress: {
    prompt: {nonce: "nonce-empty", context: {kind: "musicbrainz-results", options: [], identity: {status: "failed"}}},
    current: {diagnostics: {items: [["musicbrainz", "No recording matched the supplied identity"]]}},
  }};
  const context = load(renderJobFunction, {
    presentQueuedMusicBrainz: async (...args) => { presented = args; },
    presentQueuedCandidates: async () => { throw new Error("candidate dock opened"); },
  });
  await context.renderJob(job);
  assert.equal(presented[0], job);
  assert.deepEqual(presented[2], []);
});

test("a MusicBrainz lookup without matches surfaces diagnostics instead of a silent prompt", async () => {
  const messages = [];
  const statuses = [];
  const body = {children: [], append(...children) { this.children.push(...children); }};
  const context = load(renderJobFunction, {
    dialog: () => body,
    node: (tag, className, text) => ({tag, className, text, children: [], append(...children) { this.children.push(...children); }}),
    field: () => ({value: ""}),
    actionButton(label) { messages.push(label); },
    setStatus: (...args) => { statuses.push(args); },
    queueAction() {}, pollJobs() {}, refreshQueuedAlbumAfterSave() {}, runAction() {},
    state: {jobs: [], artist: null, compReportVisible: false},
    distinctDiagnostics: items => items.map(item => Array.isArray(item) ? item.join(" · ") : String(item)),
    $: () => ({close() {}}),
  });
  const job = {
    id: "job-empty", kind: "comp", state: "waiting", payload: {name: "Billboard Hot 100 Singles of 1994"}, error: "",
    progress: {message: "waiting", prompt: {nonce: "nonce-empty", context: {
      kind: "fallback-picker", track_artist: "10,000 Maniacs", track_title: "Because the Night",
    }}, current: {diagnostics: {items: [["musicbrainz", "No recording matched the supplied identity"]]}}},
  };

  await context.renderJob(job);

  assert.ok(body.children.some(item => item.text?.includes("No recording matched")));
  assert.ok(body.children.some(item => item.text?.includes("No artwork candidates are available")));
  assert.ok(statuses.some(([message, level]) => message.includes("Because the Night") && level === "error"));
  assert.equal(messages.includes("Use suggested"), false);
  assert.equal(messages.includes("MusicBrainz matches"), true);
});

test("a restart pause moves provider failures to source status instead of repeating the diagnostic list", async () => {
  const body = {children: [], append(...children) { this.children.push(...children); }};
  const actions = [], state = {jobs: [], artist: null, compReportVisible: false, sourceDiagnostics: []};
  let sourceRenders = 0;
  const context = load(renderJobFunction, {
    dialog: () => body,
    node: (tag, className, text) => ({tag, className, text, children: [], append(...children) { this.children.push(...children); }}),
    field: () => ({value: ""}),
    actionButton(label) { actions.push(label); },
    setStatus() {}, queueAction() {}, pollJobs() {}, refreshQueuedAlbumAfterSave() {}, runAction() {},
    renderSources() { sourceRenders += 1; }, state,
    distinctDiagnostics: items => items.map(item => Array.isArray(item) ? item.join(" · ") : String(item)),
  });
  const diagnostics = [["amazon", "Amazon Store search returned HTTP 503"], ["discogs", "policy-filtered: below minimum"]];
  await context.renderJob({
    id: "paused-comp", kind: "comp", state: "paused", payload: {name: "Billboard Hot 100 Singles of 1994"},
    error: "Interrupted by server restart", progress: {current: {diagnostics: {items: diagnostics}}},
  });

  assert.deepEqual(state.sourceDiagnostics, diagnostics);
  assert.equal(sourceRenders, 1);
  assert.equal(body.children.some(item => item.text?.includes("HTTP 503")), false);
  assert.equal(body.children.some(item => item.text?.includes("policy-filtered")), false);
  assert.equal(actions.includes("Resume"), true);
});

test("Album Track Embedding shows album details and excludes COMP and scan jobs", () => {
  const elements = {
    embedQueue: {children: [], replaceChildren() { this.children = []; }, append(...children) { this.children.push(...children); }},
    embedTab: {classList: {toggle() {}}},
    removeAllStaged: {disabled: false}, startStaged: {disabled: false},
    resumeArtistReview: {hidden: true},
    pauseAfterAlbum: {disabled: false, textContent: ""},
    pauseAllAlbums: {disabled: false, textContent: ""},
    embedQueueStatus: {textContent: ""}, embedQueueFooter: {textContent: ""},
  };
  const state = {embedQueue: [], queueControls: {pause_after_album: false, pause_all_albums: false}, jobs: [
    {id: "album-1", kind: "embed-album", state: "staged", payload: {
      album_id: "psychedelic", artist: "13th Floor Elevators", name: "The Psychedelic Sounds of the 13th Floor Elevators",
      cover: "/cover.jpg", cover_width: 1800, cover_height: 1800, embedded_side: 1200, tracks: 21,
      preferred_size: true,
    }, progress: {}},
    {id: "comp-1", kind: "comp", state: "waiting", payload: {name: "Billboard 1994"}, progress: {}},
    {id: "scan-1", kind: "scan", state: "paused", payload: {name: "Artist scan"}, progress: {}},
  ]};
  const node = (tag, className = "", text = "") => ({
    tag, className, text, children: [], append(...children) { this.children.push(...children); },
  });
  const context = load(renderQueueFunction, {
    state, $: id => elements[id], clear: element => element.replaceChildren(), node,
    image: (src, className, alt) => ({tag: "img", src, className, alt}),
    actionButton: (label, action, host) => {
      const button = {tag: "button", label, action, dataset: {}};
      host.append(button);
      return button;
    },
    reviewJob() {}, queueAction() {},
  });

  context.renderQueue();

  assert.equal(elements.embedQueue.children.length, 1);
  const card = elements.embedQueue.children[0];
  assert.equal(card.children[0].src, "/cover.jpg");
  const copy = card.children.find(child => child.className === "row-copy");
  assert.ok(copy.children.some(child => child.text.includes("13th Floor Elevators — The Psychedelic Sounds")));
  assert.ok(copy.children.some(child => child.text.includes("0/21 tracks") && child.text.includes("1200 × 1200")));
  assert.ok(copy.children.some(child => child.text.includes("staged cover resolution 1800 × 1800")));
  assert.ok(copy.children.some(child => child.text.includes("Preferred embedded size")));
  assert.equal(state.embedQueue.length, 1);
  assert.equal(state.embedQueue[0].jobState, "staged");
  assert.equal(elements.embedQueueStatus.textContent, "0 running · 0 queued · 1 staged · 0 paused · 0 failed.");
  assert.equal(elements.embedQueueFooter.textContent, elements.embedQueueStatus.textContent);
  assert.equal(elements.startStaged.disabled, false);
  assert.equal(elements.pauseAfterAlbum.textContent, "Pause After Album");
  assert.equal(elements.pauseAllAlbums.textContent, "Pause ALL Albums");
  assert.match(operationsSource, /queueAction\("start", null, null, null, "embed-album"\)/);
  assert.match(operationsSource, /state\.queueControls\.pause_after_album \? "resume-queue" : "pause-after"/);
  assert.match(operationsSource, /state\.queueControls\.pause_all_albums \? "resume-all" : "pause-all"/);
  assert.ok(operationsSource.includes('job.state === "failed" ? "Retry" : "Resume"'));
  assert.match(appSource, /queueAction\("clear", null, null, null, "embed-album"\)/);

  state.jobs[0].state = "queued";
  state.jobs[2].state = "waiting";
  state.jobs[2].progress.prompt = {nonce: "artist-prompt"};
  assert.equal(context.renderQueue(), "Album embedding queued · waiting for the Artist Album review");
  assert.equal(elements.resumeArtistReview.hidden, false);
  assert.match(elements.embedQueueStatus.textContent, /0 running · 1 queued · 0 staged/);
  assert.doesNotMatch(elements.embedQueueStatus.textContent, /Embedding 0\/21/);

  state.jobs[2].state = "done";
  assert.equal(context.renderQueue(), "Album embedding queued · waiting for the worker");
  assert.equal(elements.resumeArtistReview.hidden, true);
  state.jobs[0].state = "running";
  state.jobs[0].progress.completed = 2;
  assert.equal(context.renderQueue(), "");
  assert.match(elements.embedQueueStatus.textContent, /Embedding 2\/21 tracks/);
});

test("a staged review ignores late diagnostics and keeps the newest durable job error", async () => {
  const makeNode = (tag, className = "", text = "") => ({
    tag, className, text, textContent: text, children: [],
    append(...children) { this.children.push(...children); },
    setAttribute() {},
  });
  const body = makeNode("div"), drawer = {open: true};
  body.contains = child => body.children.includes(child);
  const elements = {dialogBody: body, workspaceDialog: drawer};
  const state = {jobs: [{id: "job", kind: "embed-album", state: "staged",
    revision: "10", progress: {}, payload: {name: "Album"}}]};
  let respond, refresh;
  const context = load(renderQueueFunction, {
    state, $: id => elements[id], node: makeNode, URLSearchParams,
    dialog: () => body, clear: node => { node.children = []; },
    actionButton(label, callback) {
      if (label === "Refresh diagnostics") refresh = callback;
      return {};
    },
    api: () => new Promise(resolve => { respond = resolve; }),
  });
  const review = context.reviewStagedAlbum("job");
  state.jobs = [{...state.jobs[0], revision: "11", state: "failed",
    error: "Current authoritative failure", progress: {completed: 1}}];
  respond({id: "job", revision: "10", diagnostic: {preview_error: "Old check", prepared_error: ""}});
  await review;
  const [, status, jobError, diagnostics] = body.children;
  assert.equal(status.textContent, "failed");
  assert.equal(jobError.textContent, "Current authoritative failure");
  assert.match(diagnostics.children[0].text, /unverified/);

  const explicit = refresh();
  respond({id: "job", revision: "11", diagnostic: {preview_error: "Staged artwork is unavailable", prepared_error: ""}});
  await explicit;
  assert.match(diagnostics.children[0].text, /Staged artwork is unavailable/);
  assert.match(diagnostics.children[1].text, /verified at last check/);
  assert.equal(jobError.textContent, "Current authoritative failure");
});

test("EMBED All Albums stages only identified Artist Albums with saved covers", async () => {
  const calls = [];
  const statuses = [];
  const state = {artist: {albums: [
    {id: "regular", name: "Regular", album_mbid: "11111111-1111-4111-8111-111111111111", tracks: 10, cover: "/regular.jpg"},
    {id: "featured", name: "Featured", album_mbid: "22222222-2222-4222-8222-222222222222", tracks: 1, cover: "/featured.jpg"},
    {id: "identified-compilation", name: "Compilation Release", album_mbid: "33333333-3333-4333-8333-333333333333", compilation: true, tracks: 2, cover: "/compilation.jpg"},
    {id: "malformed", name: "Malformed", album_mbid: "release-not-a-uuid", tracks: 3, cover: "/malformed.jpg"},
    {id: "fallback", name: "Fallback", album_mbid: "", tracks: 20, cover: "/fallback.jpg"},
    {id: "no-cover", name: "No Cover", album_mbid: "44444444-4444-4444-8444-444444444444", tracks: 8, cover: null},
  ]}};
  const context = load(albumEligibilityFunctions + stageAllAlbumsFunction, {
    state,
    singleAlbumOverviewActive: () => false,
    post: async (_path, body) => {
      calls.push(body.payload.album_id);
      return {id: body.payload.album_id, already_queued: body.payload.album_id === "featured"};
    },
    pollJobs: async () => {},
    setStatus: (...args) => { statuses.push(args); },
  });

  await context.stageAllArtistAlbums();

  assert.deepEqual(calls, ["regular", "featured", "identified-compilation"]);
  assert.ok(statuses.at(-1)[0].includes("2 Albums staged"));
  assert.ok(statuses.at(-1)[0].includes("1 already queued"));
});

test("Album embedding eligibility requires a UUID but permits identified compilation releases", () => {
  const context = load(albumEligibilityFunctions, {});
  const valid = {album_mbid: "33333333-3333-4333-8333-333333333333", compilation: true, tracks: 2, status: "incomplete"};
  assert.equal(context.albumEmbeddingEligible(valid), true);
  assert.equal(context.artistAlbumEligible(valid), true);
  assert.equal(context.artistAlbumReprocessable({...valid, status: "processed", cover_found: true, embedded: 2}), true);
  assert.equal(context.artistAlbumReprocessable({...valid, status: "bypassed"}), true);
  assert.equal(context.artistAlbumReprocessable({...valid, status: "timeout"}), true);
  assert.equal(context.albumEmbeddingEligible({...valid, album_mbid: "release-not-a-uuid"}), false);
  assert.equal(context.artistAlbumEligible({...valid, album_mbid: "release-not-a-uuid"}), false);
  assert.equal(context.artistAlbumEligible({...valid, album_mbid: ""}), true);
  assert.equal(context.artistAlbumReprocessable({...valid, album_mbid: "release-not-a-uuid"}), false);
  assert.equal(context.albumEmbeddingEligible({...valid, album_mbid: ""}), false);
});

test("COMP Advanced IDs omit editable Release IDs and candidate cards retain compact metadata", () => {
  assert.doesNotMatch(appSource, /placeholder = "Release MBID/);
  assert.doesNotMatch(operationsSource, /field\(details, "Release ID"/);
  assert.match(appSource, /candidate-resolution/);
  assert.match(appSource, /candidate-quality/);
  assert.match(appSource, /Diagnostics \(\$\{diagnostics\.length\}\)/);
  assert.match(appSource, /artist_id: artist\.value, recording_id: recording\.value/);
});

test("lazy thumbnail hydration updates matching artists and rerenders", async () => {
  let renders = 0;
  const context = load(hydrateFunction, {
    state: {
      listRequest: 4,
      libraryMode: "artists",
      artists: [{id: "artist-1", portrait: null}, {id: "artist-2", portrait: "local"}],
      artist: {id: "artist-1", portrait: null},
    },
    api: async () => [
      {id: "artist-1", portrait: "/api/artist/thumbnail?id=artist-1"},
      {id: "missing", portrait: "/missing"},
    ],
    renderLibrary: () => { renders += 1; },
  });

  await context.hydrateArtistThumbnails(4);

  assert.equal(context.state.artists[0].portrait, "/api/artist/thumbnail?id=artist-1");
  assert.equal(context.state.artist.portrait, "/api/artist/thumbnail?id=artist-1");
  assert.equal(context.state.artists[1].portrait, "local");
  assert.equal(renders, 1);
});

test("Artist LAUNCH excludes completed Albums and keeps all five thumbnail mismatches", async () => {
  const calls = [];
  const ready = {album_mbid: "33333333-3333-4333-8333-333333333333", static_cover_found: true,
    status: "processed", tracks: 2, embedded: 2, embedded_validation: "verified"};
  const mismatches = [
    {...ready, id: "mismatch-a", album_mbid: "", embedded: 1},
    {...ready, id: "mismatch-b", embedded: 0, featured: true},
    {...ready, id: "mismatch-c", status: "partial"},
    {...ready, id: "mismatch-d", embedded_validation: "unknown"},
    {...ready, id: "mismatch-e", embedded_classification_cached: true},
  ];
  const artist = {id: "artist-1", albums: [
    {...ready, id: "complete-a"}, {...ready, id: "complete-b"},
    {...ready, id: "soundtrack", status: "unprocessed", library_group: "soundtracks"},
    {...ready, id: "comp", fallback: true, status: "incomplete"}, ...mismatches,
  ]};
  const state = {artist, mediaSelected: new Set(), editorMode: "artist"};
  const selection = between(appSource, "function markSelectedArtist", "function selectLibraryMedia");
  const context = load(albumEligibilityFunctions + selection + launchArtistFunction, {
    state,
    post: async (path, payload) => { calls.push([path, payload]); return {id: "job-1"}; },
    reviewJob: async () => {},
    setStatus: () => {},
  });

  context.markSelectedArtist(artist);
  assert.deepEqual([...context.selectedArtistBatchAlbumIds()], mismatches.slice(0, 4).map(album => album.id));
  Object.assign(mismatches[3], {embedded: 1, embedded_validation: "verified"});
  Object.assign(mismatches[4], {embedded: 1, embedded_classification_cached: false});
  assert.equal(context.refreshDefaultArtistBatchSelection(), true);
  for (const album of artist.albums) state.mediaSelected.add(album.id);
  await context.launchArtist();

  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "/api/jobs");
  assert.equal(calls[0][1].kind, "scan");
  assert.equal(calls[0][1].payload.artist_id, "artist-1");
  assert.deepEqual([...calls[0][1].payload.album_ids], mismatches.map(album => album.id));
  assert.equal(state.mediaSelected.size, 10);
  context.markSelectedAlbum(mismatches[0]);
  assert.equal(context.refreshDefaultArtistBatchSelection(), false);
  assert.deepEqual([...state.mediaSelected], ["mismatch-a"]);
  state.mediaSelected.clear();
  await context.launchArtist();
  assert.equal(calls.length, 1);
});

test("single Album overview is limited to the global Albums library", () => {
  const artistContext = load(contextFunctions, {
    state: {libraryMode: "artists", editorMode: "album", album: {id: "album-1"}},
  });
  assert.equal(artistContext.singleAlbumOverviewActive(), false);

  const albumContext = load(contextFunctions, {
    state: {libraryMode: "albums", editorMode: "album", album: {id: "album-1"}},
  });
  assert.equal(albumContext.singleAlbumOverviewActive(), true);
});

test("V/A OST opens on the neutral album landing before an Album is selected", () => {
  assert.match(indexSource, /id="neutralAlbumOverview"[^>]*hidden/);
  assert.match(indexSource, /Select an album to get started/);
  assert.match(appSource, /const neutralAlbumOverview = state\.libraryMode === "albums" && !state\.album/);
  assert.match(appSource, /classList\.remove\("neutral-album-overview-active"\)[\s\S]*if \(state\.editorMode === "fallback"\)/);
  assert.match(appSource, /classList\.toggle\("neutral-album-overview-active", neutralAlbumOverview\)/);
  assert.match(appSource, /if \(neutralAlbumOverview\) \{[\s\S]*style\.backgroundImage = "none"[\s\S]*return;/);
  assert.match(cssSource, /\.hero\.neutral-album-overview-active \.hero-main/);
});

test("successful EMBED Batch invalidates stale handles and refreshes the Album before polling", async () => {
  const artist = {id: "artist-1", albums: [{id: "album-1", cover: "old-artist-cover"}]};
  const album = {id: "album-1", name: "Album", cover: "cover"};
  const refreshed = {...album, cover: "fresh-cover", cover_meta: {width: 1800, height: 1800}};
  const embedQueue = [{id: "persistent-job"}];
  const order = [], statuses = [];
  const state = {
    artist, album, embedQueue,
    albumsIndex: [{id: "album-1", cover: "old-index-cover"}],
    candidates: [{image: "candidate"}], selectedCover: {image: "candidate"},
    upscalePreview: {image: "upscale"}, renderedPreview: {album: {image: "rendered"}},
    compare: new Set(["candidate"]), reviewCleared: false,
    selectionRequest: 4, searchRequest: 7,
    queuedDecision: null,
  };
  const context = load(stageAlbumFunction, {
    state,
    post: async () => { order.push("post"); return {id: "job-1", already_queued: false}; },
    api: async path => {
      order.push(path);
      assert.equal(state.selectedCover, null);
      assert.equal(state.album.cover, null);
      return refreshed;
    },
    coverPayload: () => ({album_id: album.id, image: album.cover}),
    activeArtworkDecision: () => state.queuedDecision,
    pollJobs: async () => { order.push("poll"); }, renderHero() {}, renderReview() {}, renderSources() {}, renderCandidates() {}, renderPanes() {},
    renderWorkspace() {},
    resetCandidateFilters() {}, setStatus: (...values) => statuses.push(values), auditEvent() {}, encodeURIComponent,
  });

  await context.stageAlbum();

  assert.equal(state.artist, artist);
  assert.equal(state.album.cover, "fresh-cover");
  assert.equal(state.artist.albums[0].cover, "fresh-cover");
  assert.equal(state.albumsIndex[0].cover, "fresh-cover");
  assert.equal(state.embedQueue, embedQueue);
  assert.equal(state.candidates.length, 0);
  assert.equal(state.selectedCover, null);
  assert.equal(state.upscalePreview, null);
  assert.equal(Object.keys(state.renderedPreview).length, 0);
  assert.equal(state.compare.size, 0);
  assert.equal(state.reviewCleared, false);
  assert.equal(state.selectionRequest, 5);
  assert.equal(state.searchRequest, 8);
  assert.deepEqual(order, ["post", "/api/album?id=album-1", "poll"]);
  assert.match(statuses.at(-1)[0], /Cover written and album staged/);
});

test("Artist EMBED Batch advances exactly the staged prompt and supports an already-staged retry", async () => {
  for (const outcome of ["staged", "existing", "failed", "superseded"]) {
    const album = {id: "album-1", name: "First Album", cover: "/old"};
    const decision = {jobKind: "scan", jobId: "scan-1", nonce: "first", context: {album_id: album.id}};
    const state = {album, queuedDecision: decision, selectionRequest: 1, searchRequest: 1, compare: new Set()};
    const calls = [];
    let finishStage;
    const stage = new Promise((resolve, reject) => { finishStage = outcome === "failed" ? reject : resolve; });
    const context = load(stageAlbumFunction, {
      state,
      coverPayload: () => ({album_id: album.id, image: "/selected"}),
      activeArtworkDecision: () => state.queuedDecision,
      post: async (path, payload) => { calls.push([path, payload]); return stage; },
      api: async () => ({...album, cover: "/saved"}),
      submitQueuedDecision: async (value, options) => {
        calls.push([value, options.stagedAlbum, state.reviewJobId, state.queuedDecision.nonce]);
      },
      pollJobs: async () => {}, renderCandidateLaunchControl() {},
      renderHero() {}, renderReview() {}, renderSources() {}, renderCandidates() {}, renderPanes() {},
      resetCandidateFilters() {}, setStatus() {}, auditEvent() {}, encodeURIComponent,
    });
    const work = context.stageAlbumOnce();
    await context.stageAlbumOnce();
    if (outcome === "superseded") state.queuedDecision = {...decision, nonce: "second"};
    finishStage(outcome === "failed" ? new Error("Stage failed") : {id: "embed", already_queued: outcome === "existing"});
    if (outcome === "failed") await assert.rejects(work, /Stage failed/);
    else await work;
    assert.deepEqual(JSON.parse(JSON.stringify(calls[0])), ["/api/jobs", {
      kind: "embed-album", payload: {album_id: album.id, image: "/selected"},
    }]);
    assert.deepEqual(calls.slice(1), ["staged", "existing"].includes(outcome)
      ? [["__batch_return__", "First Album", "scan-1", "first"]] : []);
    assert.equal(state.writePending, false);
  }
});

test("staging or awaiting Album embedding closes direct MusicBrainz results", async () => {
  const album = {id: "album-1", name: "Album", cover: "/cover"};
  const state = {
    album, queuedDecision: {
      kind: "musicbrainz-results", jobKind: "direct-musicbrainz",
      context: {album_id: album.id}, payload: {album_id: album.id},
    },
    reviewJobId: "", reviewJobState: "", candidates: [], sourceDiagnostics: [],
  };
  let workspaceRenders = 0;
  const context = load(stageAlbumFunction, {
    state,
    post: async () => ({id: "existing-job", already_queued: true}),
    coverPayload: () => ({album_id: album.id, image: album.cover}),
    activeArtworkDecision: () => state.queuedDecision,
    pollJobs: async () => {}, renderHero() {}, renderReview() {}, renderSources() {}, renderCandidates() {}, renderPanes() {},
    renderWorkspace: () => { workspaceRenders += 1; },
    resetCandidateFilters() {}, setStatus() {}, auditEvent() {}, encodeURIComponent,
  });

  await context.stageAlbum();

  assert.equal(state.queuedDecision, null);
  assert.equal(workspaceRenders, 1);
});

test("themed upscale keeps the fitted banner and renders edits from the original artwork", async () => {
  const originalBanner = {image: "/banner", source: "Local"};
  const autoBanner = {image: "/prepared/banner", upscaled: true, reason: "Upscaled 1920 × 1080 banner to 3840 × 1646"};
  const state = {
    radioArtist: true, radioBanner: true, themedPackaging: true, editorMode: "artist", selectionRequest: 1,
    artist: {portrait: "/portrait", banner: "/banner"},
    selectedBanner: originalBanner, artistUpscaleSources: {},
    fx: {package: {Brightness: -12}},
    fit: {banner: {zoom: 5, x: 20, y: -15}}, renderedPreview: {banner: autoBanner},
  };
  const statuses = [], requests = [];
  const context = load(upscalePreviewStatusFunction
    + between(operationsSource, "function artistPreviewSnapshot", "function restoreArtistPreviewSource")
    + between(operationsSource, "async function upscaleArtist", '$("startStaged").addEventListener'), {
    state, artistPreviewSignature: "", previewGeneration: 0,
    componentPayload: (kind, image, edits) => ({kind, image, ...edits}),
    criticalImage: () => ({decode: async () => {}}),
    async post(path, {kind, image, fit, package_adjustments, upscale}) {
      assert.equal(path, "/api/preview/upscale");
      assert.equal(package_adjustments.Brightness, -12);
      assert.equal(upscale, true);
      requests.push({kind, image, fit});
      return kind === "banner"
        ? {...autoBanner, image: "/prepared/reframed"}
        : {image: "/prepared/portrait", upscaled: true, reason: "Upscaled 1000 × 1000 → 1800 × 1800"};
    },
    cancelArtworkPreviewRender() {}, renderPanes() {}, renderReview() {},
    setStatus: message => statuses.push(message),
  });

  const manualFit = state.fit.banner;
  delete state.fit.banner;
  const [portrait, banner] = context.artistPreviewSnapshot().components;
  assert.equal(portrait.upscale, false);
  assert.equal(banner.upscale, true);
  assert.equal(banner.fit.fill, true);
  assert.equal(banner.fit.zoom, 1);
  state.fit.banner = manualFit;
  context.artistPreviewSignature = JSON.stringify(context.artistPreviewSnapshot());
  const prepared = context.artistPreviewSnapshot().components[1];
  state.renderedPreview.banner = {...autoBanner, renderKey: JSON.stringify(prepared)};

  await context.upscaleArtist();

  assert.deepEqual(requests.map(request => request.kind), ["artist"]);
  assert.equal(state.renderedPreview.banner.image, autoBanner.image);
  assert.equal(state.renderedPreview.artist.image, "/prepared/portrait");
  assert.equal(state.selectedBanner, originalBanner);
  assert.equal(state.fit.banner, manualFit);
  assert.equal(state.fx.package.Brightness, -12);
  assert.match(statuses.at(-1), /Portrait: Upscaled .*1800 × 1800 · Upscaled .*3840 × 1646/);

  state.fit.banner = {...manualFit, zoom: 3};
  await context.upscaleArtist();
  const edited = requests.find(request => request.kind === "banner");
  assert.equal(edited.image, "/banner");
  assert.deepEqual({...edited.fit}, {zoom: 3, x: 20, y: -15});
  assert.equal(state.renderedPreview.banner.image, "/prepared/reframed");
  assert.equal(state.selectedBanner, originalBanner);
});

test("Selected Artwork shows distinct dimensions for a themed portrait and banner", () => {
  const cells = [];
  const host = {append: cell => cells.push(cell), classList: {add() {}}};
  const context = load(between(appSource, "function renderSelectedArtworkMetadata", "function renderPanes"), {
    $: () => host, clear() {}, size: bytes => String(bytes),
    node: (_tag, _className, text) => ({text}),
  });
  context.renderSelectedArtworkMetadata({
    source: "Prepared",
    packageParts: [["Portrait", {width: 1800, height: 1800}], ["Banner", {width: 3840, height: 1646}]],
  });
  assert.equal(cells.find(cell => cell.id === "selectedPortraitDimensions").text, "1800 × 1800");
  assert.equal(cells.find(cell => cell.id === "selectedBannerDimensions").text, "3840 × 1646");
});

test("MusicBrainz opens the selected COMP preview track and can return to its results", async () => {
  const calls = [];
  const state = {compPreviewMode: true, pendingCompWrite: null};
  const context = load(between(operationsSource, "async function chooseMusicBrainz", "async function upscaleArtist"), {
    state, compContextActive: () => true,
    activeArtworkDecision: () => state.queuedDecision,
    compTargetScope: () => ({artist_id: "artist", album_id: "comp", track_key: "track"}),
    activateCompTrackWork: async target => calls.push(target),
    submitQueuedDecision: async value => calls.push(value),
  });
  await context.chooseMusicBrainz();
  state.queuedDecision = {jobKind: "comp", kind: "candidates", context: {musicbrainz_back: true}};
  await context.chooseMusicBrainz();
  assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
    {artistId: "artist", albumId: "comp", trackKey: "track"},
    "__manual_mb_results__",
  ]);
});

test("an Artist scan keeps its Apply IDs release across polls, generation and EMBED Batch", async () => {
  const album = {id: "local", name: "Album", tracks: 2};
  const prompt = {nonce: "one", context: {album_id: album.id}};
  const job = {kind: "scan", id: "scan-id", state: "waiting", progress: {prompt}};
  const scan = {jobKind: "scan", kind: "musicbrainz-results", jobId: job.id, ...prompt};
  const state = {album, editorMode: "album", jobs: [job], reviewJobId: job.id, queuedDecision: scan,
    selectionRequest: 1, searchRequest: 0, compare: new Set(), candidates: [], fit: {}};
  const work = load(stageAlbumFunction + queuedMusicBrainzFunction
    + between(operationsSource, "function processingPromptReady", "function canOpenProcessingReview")
    + between(operationsSource, "async function chooseMusicBrainz", "async function upscaleArtist")
    + between(operationsSource, "async function searchAlbum(", "function clearAlbumSearchSession"), {
    state, compContextActive: () => false, processingQueueJob: () => job,
    activeArtworkDecision: () => state.queuedDecision,
    postAlbumSearch: async path => path === "/api/musicbrainz"
      ? [{id: "edition", album_choice_token: "proof"}] : {candidates: [{image: "/cover"}]},
    $: () => ({querySelector: () => true}), renderSources() {}, renderCandidates() {}, renderReview() {},
    renderWorkspace() {}, resetCandidateFilters() {}, setStatus() {}, updateSourceCounts() {},
    coverPayload: () => ({album_id: album.id, image: state.queuedDecision.selected.image}),
    post: async (path, body) => {
      assert.equal(path, "/api/jobs");
      assert.deepEqual({...body.payload.album_choice}, {id: "edition", token: "proof"});
      return {id: "staged"};
    },
    api: async () => album, submitQueuedDecision: async value => { state.answer = value; },
  });
  await work.chooseMusicBrainz(null, {album: album.name});
  const picker = state.queuedDecision;
  picker.selectedResult = 0;
  await work.presentQueuedMusicBrainz(job, prompt, []);
  assert.equal(state.queuedDecision, picker);
  await work.searchAlbum("edition", null, picker);
  await work.presentQueuedMusicBrainz(job, prompt, []);
  assert.equal(state.queuedDecision.kind, "candidates");
  state.queuedDecision.selected = state.candidates[0];
  await work.stageAlbum();
  assert.equal(state.answer, "__batch_return__");
  assert.equal(state.albumSearchChoice, null);
});

test("MusicBrainz, enhancement and staging return to the matching durable Artist Album review", async () => {
  for (const scenario of ["matching", "superseded", "different Album", "changed during lookup"]) {
    const album = {id: "featured-album", name: "Featured Album", cover: "/cover"};
    const prompt = {nonce: "original", context: {album_id: scenario === "different Album" ? "other" : album.id}};
    const job = {kind: "scan", id: "artist-review", state: "waiting", progress: {prompt}};
    const state = {
      album, jobs: [job], reviewJobId: job.id, selectionRequest: 3, searchRequest: 1, candidates: [], sourceDiagnostics: [],
      queuedDecision: {jobKind: "scan", jobId: job.id, nonce: prompt.nonce, context: prompt.context},
      compare: new Set(),
    };
    const submitted = [];
    const work = load(stageAlbumFunction
      + between(operationsSource, "function processingPromptReady", "function canOpenProcessingReview")
      + between(operationsSource, "async function chooseMusicBrainz", "async function upscaleArtist"), {
      state, compContextActive: () => false, processingQueueJob: () => job,
      postAlbumSearch: async path => {
        assert.equal(path, "/api/musicbrainz");
        if (scenario === "changed during lookup") job.progress = {prompt: {...prompt, nonce: "new-prompt"}};
        return [{id: "release", title: "Selected release"}];
      },
      post: async path => {
        assert.equal(path, "/api/jobs");
        if (scenario === "superseded") job.progress = {prompt: {...prompt, nonce: "new-prompt"}};
        return {id: "embed", already_queued: true};
      },
      coverPayload: () => ({album_id: album.id, image: "/enhanced-cover"}),
      activeArtworkDecision: () => state.queuedDecision,
      submitQueuedDecision: async value => submitted.push([value, state.reviewJobId, state.queuedDecision.nonce]),
      pollJobs: async () => {},
      $: () => ({open: false}), renderHero() {}, renderReview() {}, renderSources() {}, renderCandidates() {}, renderPanes() {},
      renderWorkspace() {}, resetCandidateFilters() {}, setStatus() {}, auditEvent() {},
    });
    await work.chooseMusicBrainz();
    if (scenario === "different Album" || scenario === "changed during lookup") {
      assert.equal(state.queuedDecision.jobKind, "scan");
      assert.equal(work.processingPromptReady(job), false);
      assert.deepEqual(submitted, []);
      continue;
    }
    assert.equal(state.queuedDecision.jobKind, "direct-musicbrainz");
    assert.equal(work.processingPromptReady(job), true);
    assert.equal(work.processingPromptReady({...job, decision: "k"}), false);
    // Applying the release leaves the direct picker before the user upscales the cover.
    state.queuedDecision = null;
    state.workspace = "enhance";
    await work.stageAlbum();
    assert.deepEqual(submitted, scenario === "matching" ? [["__batch_return__", job.id, "original"]] : []);
  }
});

test("fully embedded Album artwork remains editable and queued candidates take precedence", () => {
  const state = {
    queuedDecision: null,
    editorMode: "album",
    album: {id: "album-1", cover: "/api/image/current", tracks: 128, embedded: 128},
    selectedCover: null,
    fallbackTrack: null,
    compTrack: null,
    compReportVisible: false,
    radioCurrent: false,
    radioArtist: false,
    radioBanner: false,
    selectedPortrait: null,
    selectedBanner: null,
    artist: null,
  };
  const context = load(editableArtworkFunctions, {
    state, musicBrainzPreviewOption: () => null, musicBrainzExistingPreview: () => null,
  });

  assert.equal(context.editableArtworkSource(), "/api/image/current");
  state.queuedDecision = {
    jobId: "scan-1", jobKind: "scan", nonce: "prompt-1",
    selected: {image: "/api/image/candidate"},
  };
  assert.equal(context.editableArtworkSource(), "/api/image/candidate");
  assert.match(operationsSource, /state\.editorMode==='album'[\s\S]*?const source=editableArtworkSource\(\)/);
});

test("repeated queued-candidate polling preserves touch targets and the browser selection", async () => {
  const raw = {image: "/api/image/candidate", source: "MB / CAA", title: "Recommended", width: 1200, height: 1200, number: 1};
  const selected = {...raw, name: raw.title, kind: "cover", queueNumber: 1, queueValue: 1};
  const compare = new Set([selected.image]);
  const state = {
    queuedDecision: {
      jobId: "scan-1", jobKind: "scan", nonce: "prompt-1", selected,
      previousCandidates: [], previousSourceDiagnostics: [],
    },
    candidates: [selected], sourceDiagnostics: [], activeSource: "musicbrainz", compare,
    pendingCompWrite: null, workspace: "find",
  };
  let renders = 0;
  const context = load(queuedCandidateSelectionFunctions, {
    state,
    $: () => ({open: false}),
    resetCandidateFilters: () => { throw new Error("unchanged prompt reset candidate filters"); },
    focusQueuedAlbum: async () => { throw new Error("unchanged prompt refocused Album"); },
    renderWorkspace: () => { renders += 1; }, renderSources: () => { renders += 1; },
    renderCandidates: () => { renders += 1; }, renderReview: () => { renders += 1; },
    setStatus: () => { renders += 1; },
  });

  await context.presentQueuedCandidates(
    {id: "scan-1", kind: "scan", payload: {}, progress: {current: {fallback_authority: {}, diagnostics: {items: []}}}},
    {nonce: "prompt-1", context: {}},
    [raw],
  );

  assert.equal(state.queuedDecision.selected, selected);
  assert.equal(state.candidates[0], selected);
  assert.equal(state.activeSource, "musicbrainz");
  assert.equal(state.compare, compare);
  assert.equal(renders, 0);
});

test("a late API failure cannot overwrite a newer success and Audit retains its endpoint", () => {
  const statusText = {textContent: "Embedding completed"};
  const status = {className: "status"};
  const events = [];
  const state = {statusRevision: 9, statusType: "ready", activeActionId: ""};
  const context = load(statusFunctions, {
    state,
    $: id => id === "statusText" ? statusText : status,
    auditEvent: (...values) => events.push(values),
  });
  const error = new Error("Image preview expired");
  error.endpoint = "/api/preview";
  error.traceId = "trace-late";
  error.statusRevision = 8;

  assert.equal(context.setErrorStatus(error), false);
  assert.equal(statusText.textContent, "Embedding completed");
  assert.equal(events.length, 1);
  assert.equal(events[0][0], "late-api-error-suppressed");
  assert.equal(events[0][1], "/api/preview");
  assert.equal(events[0][2].trace_id, "trace-late");
});

test("OVERRIDE banner defaults migrate into saved palettes and follow opposing ownership", () => {
  const enhancement = load(graphicalEnhancementFunctions, {});
  const normalized = enhancement.normalizeGraphicalEnhancement({banner_styles: {
    artist: {background: "#123ABC", name: "1234567890123"},
  }});
  assert.equal(normalized.banner_styles.artist.background, "#123ABC");
  assert.equal(normalized.banner_styles.artist.name, "123456789012");
  assert.deepEqual(JSON.parse(JSON.stringify(normalized.banner_styles.override)), {
    name: "OVERRIDE", background: "#D3D3D3", frame: "#FFFFFF", letters: "#FF344F",
  });
  assert.deepEqual(Object.keys(normalized.banner_styles).slice(-2), ["artist", "override"]);

  const state = {albumOverrides: new Map()};
  const context = load(albumBannerFunctions + albumSummaryFunctions, {state});
  const album = {id: "album-1", album_mbid: "release-1"};
  assert.equal(context.albumDisplayBannerKind(album, {}), "artist");
  state.albumOverrides.set("album-1", {writer: "windows"});
  assert.equal(context.albumDisplayBannerKind(album, {}), "override");
  state.albumOverrides.set("album-1", {writer: "webgui"});
  assert.equal(context.albumDisplayBannerKind(album, {}), "artist");

  state.albumOverrides.set("fallback-1", {writer: "windows"});
  assert.equal(context.albumDisplayBannerKind({id: "fallback-1", library_group: "fallback"}, {}), "compiled");
  assert.equal(context.opposingAlbumOverride({id: "fallback-1", library_group: "fallback"}), false);
  assert.match(cssSource, /opposing-override \.album-card-picture :is\(img,\.album-placeholder\)\{filter:grayscale\(1\) saturate\(0\)\}/);
});

test("coordination revision changes identify only affected Albums", () => {
  const state = {albumOverrides: new Map(), albumOverrideRevision: 0};
  const context = load(coordinationFunctions, {state});
  const first = [{album_key: "album-1", writer: "windows", event_id: "event-1", revision: 38}];
  assert.deepEqual(JSON.parse(JSON.stringify(context.applyAlbumCoordination(first))), ["album-1"]);
  assert.equal(state.albumOverrideRevision, 38);
  assert.deepEqual(JSON.parse(JSON.stringify(context.applyAlbumCoordination(first))), []);
  assert.deepEqual(JSON.parse(JSON.stringify(context.applyAlbumCoordination([
    {...first[0], event_id: "event-2", revision: 39},
  ]))), ["album-1"]);
});

test("COMP track override waits for verified readable embedded bytes", () => {
  const path = "Various Artists/COMP/01.flac";
  const state = {compTrackOverrides: new Map()};
  const context = load(coordinationFunctions, {state});
  const track = {coordination_path: path};
  state.compTrackOverrides.set(path.toLowerCase(), {writer: "windows", readable: false});
  assert.equal(context.compTrackOverride(track), null);
  const verified = {writer: "windows", readable: true};
  state.compTrackOverrides.set(path.toLowerCase(), verified);
  assert.equal(context.compTrackOverride(track), verified);
});

test("opposing Windows writes refresh only visible affected WebGUI Album thumbnails", async () => {
  const calls = [];
  const old = {id: "album-1", cover: "/old-cover"};
  const hidden = {id: "album-hidden", cover: "/hidden-cover"};
  const state = {
    album: {...old},
    artist: {albums: [{...old}]},
    albumsIndex: [{...old}, {...hidden}],
    albumOverrides: new Map([
      ["album-1", {writer: "windows"}],
      ["album-hidden", {writer: "webgui"}],
    ]),
  };
  const context = load(opposingThumbnailFunctions, {
    state,
    api: async path => {
      calls.push(path);
      return {id: "album-1", cover: "/current-cover", override_writer: "windows"};
    },
  });

  await context.refreshOpposingAlbumThumbnails(["album-1", "album-hidden"]);

  assert.deepEqual(calls, ["/api/album?id=album-1"]);
  assert.equal(state.album.cover, "/current-cover");
  assert.equal(state.artist.albums[0].cover, "/current-cover");
  assert.equal(state.albumsIndex[0].cover, "/current-cover");
  assert.equal(state.albumsIndex[1].cover, "/hidden-cover");
});

test("idle COMP coordination updates only the affected Artist row and open track", async () => {
  const path = "Various Artists/COMP/01.flac";
  const event = {writer: "windows", readable: true, relative_track_path: path};
  const calls = [];
  const state = {
    libraryMode: "artists", editorMode: "artist", compReportVisible: true,
    artist: {id: "artist-1"},
    compGroups: [{id: "album-1", name: "COMP", year: "2000", tracks: [
      {key: "track-1", coordination_path: path, completed: false, status: "blue"},
    ]}],
    compTrack: {albumId: "album-1", key: "track-1", completed: false, status: "blue"},
    compTrackOverrides: new Map([[path.toLowerCase(), event]]),
    fallbackTracks: [],
  };
  let renders = 0, probes = 0, artistUpdates = 0;
  const context = load(opposingThumbnailFunctions, {
    state, encodeURIComponent,
    normalizedCoordinationPath: value => String(value || "").toLowerCase(),
    normalizedCompTrackStatus: value => String(value?.status || "blue").toLowerCase(),
    compareCompReportGroups: () => 0,
    applyCompTrackCoordination: rows => {
      for (const group of state.compGroups) for (const track of group.tracks) {
        const override = rows.find(row => row.relative_track_path.toLowerCase()
          === track.coordination_path.toLowerCase());
        if (override?.writer === "windows" && override.readable) {
          track.completed = true;
          track.status = "green";
        }
      }
      return [];
    },
    api: async request => {
      calls.push(request);
      return {completed: true, status: "green"};
    },
    renderHero: () => { renders += 1; },
    renderCandidates: () => { renders += 1; },
    renderReview: () => { renders += 1; },
    renderLibrary: () => assert.fail("COMP status must preserve the Artist file list"),
    refreshLibraryArtistRow(id, options) {
      assert.equal(id, "artist-1");
      assert.equal(options.statusOnly, true);
      artistUpdates += 1;
    },
    probeArtistCompStatuses: async () => { probes += 1; },
  });

  await context.refreshOpenCompReportAfterCoordination(["Unrelated Album/track.flac"]);
  assert.equal(calls.length, 0);
  assert.equal(renders, 0);
  assert.equal(artistUpdates, 0);
  await context.refreshOpenCompReportAfterCoordination([path]);

  assert.deepEqual(calls, ["/api/fallback/track-status?id=album-1&key=track-1"]);
  assert.equal(state.compGroups[0].tracks[0].completed, true);
  assert.equal(state.compGroups[0].tracks[0].status, "green");
  assert.equal(state.compTrack.completed, true);
  assert.equal(state.compTrack.status, "green");
  assert.equal(renders, 6);
  assert.equal(artistUpdates, 2);
  assert.equal(probes, 0);
});

test("discarded sidebar image loads cannot stall the next visible thumbnails", () => {
  const functions = between(appSource, "function imageSource", "function criticalImage");
  const observers = [];
  const context = load(functions, {
    state: {}, $: () => ({}),
    IntersectionObserver: class {
      constructor(callback) {
        this.callback = callback;
        observers.push(this);
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    },
    node(tagName) {
      const handlers = new Map();
      return {
        tagName, dataset: {}, isConnected: true, src: null,
        getAttribute: function (key) { return this[key]; },
        addEventListener: (name, handler) => handlers.set(name, handler),
        dispatch: name => handlers.get(name)?.(),
      };
    },
  });
  const makeThumbnails = () => [1, 2, 3, 4].map(id =>
    context.libraryThumbnail("/api/artist/thumbnail?id=" + id, "library-thumb", String(id)));
  const show = (observer, images) => observer.callback(images.map(target => ({target, isIntersecting: true})));
  const previous = makeThumbnails();
  show(observers[0], previous);
  assert.equal(previous.filter(img => img.src).length, 3);
  context.resetLibraryThumbnailLoading();
  previous.forEach(img => { img.isConnected = false; });

  const current = makeThumbnails();
  show(observers[1], current);
  assert.equal(current.filter(img => img.src).length, 3);
  previous[0].dispatch("error");
  assert.equal(current[3].src, null, "a late error cannot release another view's slot");
  assert.equal(context.libraryThumbnail("/api/artist/thumbnail?id=1", "library-thumb", "1").tagName, "img");
  current[0].dispatch("load");
  assert.equal(current[3].src, "/api/artist/thumbnail?id=4");
});

test("album artwork reuse requires the current source and a usable image", () => {
  const context = load(
    between(appSource, "function imageSource", "const LIBRARY_THUMBNAIL_CONCURRENCY")
    + between(appSource, "function albumArtworkNode", "function albumInCurrentArtistContext"), {
      state: {},
      node: () => ({addEventListener() {}}),
    },
  );
  const album = {fallback: true, comp_thumbnail: "/api/image/comp-cover", cover: "/api/image/folder-cover"};
  const previous = {
    complete: false, naturalWidth: 0,
    getAttribute: () => "/api/image/comp-cover?still=1",
  };
  const artwork = () => context.albumArtworkNode(album, "", "COMP cover", "album-placeholder", true, previous);
  assert.equal(artwork(), previous, "status changes retain a pending request for the same image");
  previous.complete = true;
  assert.notEqual(artwork(), previous, "a broken image can be tried again");
  previous.naturalWidth = 700;
  assert.equal(artwork(), previous);
  album.comp_thumbnail = "/api/image/new-comp-cover";
  assert.equal(artwork().src, "/api/image/new-comp-cover?still=1");
});

test("status-only Artist refresh retains the row and thumbnail while its filter still matches", () => {
  const artist = {id: "artist-1", status: "processed"};
  const row = {dataset: {artistId: artist.id}};
  const applied = [];
  let matches = true, rebuilds = 0, chipUpdates = 0;
  const context = load(between(appSource, "function refreshLibraryArtistRow", "function focusLibraryArtistRow"), {
    state: {libraryMode: "artists", artists: [artist]},
    $: id => id === "albumSearch" ? {value: ""} : {querySelectorAll: () => [row]},
    mediaMatches: () => matches,
    mediaStatusKey: item => item.status,
    applyArtistFileListName: (...args) => applied.push(args),
    renderLibrary: () => { rebuilds += 1; },
    renderMediaStatusChips: () => { chipUpdates += 1; },
  });
  context.refreshLibraryArtistRow(artist.id, {statusOnly: true});
  assert.deepEqual(applied, [[row, artist]]);
  assert.equal(chipUpdates, 1);
  assert.equal(rebuilds, 0);
  matches = false;
  context.refreshLibraryArtistRow(artist.id, {statusOnly: true});
  assert.equal(rebuilds, 1);
});

test("shared COMP changes verify an unopened Fallback album and repaint the file list", async () => {
  const path = "Various Artists/COMP/01.flac";
  const state = {
    libraryMode: "fallback",
    listRequest: 4,
    editorMode: "fallback",
    album: null,
    albumsIndex: [{id: "comp", name: "COMP", tracks: 1, fallback: true}],
    fallbackAlbumNameEvidence: new Map(),
    compTrackOverrides: new Map([[path.toLowerCase(), {album_key: "comp", revision: 4}]]),
  };
  const calls = [];
  let renders = 0;
  const context = load(opposingThumbnailFunctions, {
    state, encodeURIComponent,
    api: async request => {
      calls.push(request);
      if (request.endsWith("/tracks?id=comp"))
        return [{key: "track-1", coordination_path: path, completed: true, status: "checking"}];
      return {completed: true, status: "green"};
    },
    renderLibrary() { renders++; },
    auditEvent() { assert.fail("verification should succeed"); },
  });
  context.queueFallbackNameRefresh([path.toLowerCase()], new Map());
  await context.refreshNextFallbackName();
  assert.equal(state.album, null);
  assert.deepEqual(calls, ["/api/fallback/tracks?id=comp", "/api/fallback/track-status?id=comp&key=track-1"]);
  assert.equal(state.fallbackAlbumNameEvidence.get("comp").tracks[0].status, "green");
  assert.equal(renders, 1);
  await context.refreshNextFallbackName();
  assert.equal(calls.length, 2);
});

test("Artist names use Cyan for verified missing Art and reserve the normal foreground for disabled coloring", () => {
  const style = new Map();
  const row = {dataset: {}, style: {setProperty: (key, value) => style.set(key, value)}};
  const settings = {
    disabled: {key_name: false},
    types: {artist_missing_art: "ARTIST"},
    ranks: {artist_missing_art: 1},
    colors: {artist_missing_art: ["#21D8FF"]},
  };
  const source = between(appSource, "function activeMediaClassification", "function applyMediaStatePolicyPalette");
  const context = load(source, {
    state: {server: {media_classification: settings}},
    rawMediaStatusKey: () => "unprocessed",
  });
  context.applyArtistFileListName(row, {missing_artist_art: true});
  assert.equal(row.dataset.mediaStatus, "bypassed");
  assert.equal(style.get("--status-color"), "#21D8FF");
  context.applyArtistFileListName(row, {missing_artist_art: false});
  assert.equal(style.get("--status-color"), "var(--muted)");
  assert.equal(row.dataset.mediaStatus, "");
  settings.disabled.key_name = true;
  context.applyArtistFileListName(row, {missing_artist_art: true});
  assert.equal(style.get("--status-color"), "var(--text)");
});

test("unclassified and disabled album names use the normal foreground", () => {
  const style = new Map();
  const button = {dataset: {}, style: {setProperty: (key, color) => style.set(key, color)},
    classList: {toggle() {}}};
  const context = load(between(appSource, "function applyAlbumFileListName", "function albumRow"), {
    albumFileListName: () => ({key: "", hex: "", ui_status_key: ""}),
  });
  context.applyAlbumFileListName(button, {});
  assert.equal(style.get("--status-color"), "var(--text)");
  assert.equal(style.get("--status-color-light"), "var(--text)");
  context.albumFileListName = () => ({key: "album_name_override", hex: "#123456", ui_status_key: "overridden"});
  context.applyAlbumFileListName(button, {});
  assert.equal(style.get("--status-color"), "#123456");
  context.state.server.media_classification.disabled.key_name = true;
  context.albumFileListName = item => context.keyNameRule("ALBUM", ["album_name_override"]);
  context.applyAlbumFileListName(button, {});
  assert.equal(style.get("--status-color"), "var(--text)");
});

test("targeted COMP status refresh retains verified Green during temporary pending projection", async () => {
  const state = {
    editorMode: "artist", compReportVisible: true,
    artist: {id: "artist-1"},
    compGroups: [{id: "album-1", tracks: [
      {key: "track-1", coordination_path: "COMP/01.flac", completed: true, status: "green"},
    ]}],
    compTrack: {albumId: "album-1", key: "track-1", completed: true, status: "green"},
    compTrackOverrides: new Map(), fallbackTracks: [],
  };
  const context = load(opposingThumbnailFunctions, {
    state, encodeURIComponent,
    normalizedCoordinationPath: value => String(value || "").toLowerCase(),
    normalizedCompTrackStatus: value => String(value?.status || "blue").toLowerCase(),
    compareCompReportGroups: () => 0,
    applyCompTrackCoordination: () => [],
    api: async () => ({completed: false, status: "blue"}),
    renderHero() {}, renderCandidates() {}, renderReview() {}, renderLibrary() {},
    probeArtistCompStatuses: async () => {},
  });

  await context.refreshOpenCompReportAfterCoordination(["COMP/01.flac"]);

  assert.equal(state.compGroups[0].tracks[0].completed, true);
  assert.equal(state.compGroups[0].tracks[0].status, "green");
  assert.equal(state.compTrack.completed, true);
  assert.equal(state.compTrack.status, "green");
});

test("canonical COMP transitions preserve the verified row when the report reopens", () => {
  const context = load("", {state: {}});
  assert.equal(context.resolveCompTrackState("blue", "blue", false), "blue");
  assert.equal(context.resolveCompTrackState("blue", "dark_grey", false), "green");
  assert.equal(context.resolveCompTrackState("blue", "green", false), "dark_grey");
  assert.equal(context.resolveCompTrackState("green", "green", false), "green");
  assert.equal(context.resolveCompTrackState("green", "green", true), "dark_grey");
  assert.equal(context.resolveCompTrackState("purple", "green", true), "purple");
  const track = {key: "track", coordination_path: "comp/track.flac"};
  context.applyCompTrackStatus(track, {status: "purple"});
  const reopened = context.retainVerifiedCompTrack({...track, status: "blue", completed: false});
  assert.equal(reopened.status, "purple");
  assert.equal(reopened.completed, true);
});

test("current COMP evidence invalidates a stale completed row only after a verified unresolved write", () => {
  const state = {compTrackOverrides: new Map()};
  const context = load(compSwapFunctions, {state});
  const path = "comp/track.flac";
  const track = {key: "track", coordination_path: path};
  const event = {writer: "webgui", relative_track_path: path, event_id: "new-write", revision: 4, readable: true};
  context.applyCompTrackStatus(track, {status: "green", width: 1200, height: 1200, side: 1200});
  context.applyCompTrackStatus(track, {status: "blue"});
  assert.equal(track.status, "green");

  context.applyCompTrackStatus(track, {status: "blue", unresolved_write: true, coordination: event});
  assert.equal(track.status, "blue");
  assert.equal(track.completed, false);
  assert.equal(context.retainVerifiedCompTrack({...track}).status, "blue");
  assert.equal(context.verifiedCompReportOverride(track), null);

  context.applyCompTrackStatus(track, {status: "green", coordination: {...event, event_id: "old-write", revision: 3}});
  assert.equal(track.status, "blue");
  context.applyCompTrackStatus(track, {status: "green", coordination: {...event, event_id: "completed-write", revision: 5}});
  assert.equal(track.status, "green");
});

test("Artist Albums row reports shown, Completed, and in Process with status colors", () => {
  const children = [];
  const styles = {};
  const host = {
    className: "", children,
    style: {setProperty: (key, value) => { styles[key] = value; }},
    append: (...items) => children.push(...items),
    replaceChildren: () => { children.length = 0; },
    setAttribute(key, value) { this[key] = value; },
  };
  const node = (tag, className, text) => ({tag, className, text});
  const state = {graphicalEnhancement: {frame_styles: {
    complete: {color: "theme-complete"}, in_process: {color: "theme-process"},
    thumbnail: {color: "theme-thumbnail"},
  }}};
  const context = load(albumSummaryFunctions, {
    state, $: () => host, clear: item => item.replaceChildren(), node,
    rawMediaStatusKey: album => album.status,
    mediaStatusColor: status => status,
  });
  const artist = {portrait: "artist.jpg"};
  context.renderAlbumCountSummary([
    {album_mbid: "release-1", status: "processed", cover_found: true, cover: "cover.jpg", tracks: 2, embedded: 2, embedded_validation: "verified"},
    {album_mbid: "release-2", status: "incomplete", cover_found: true, cover: "cover.jpg", tracks: 2, embedded: 0},
    {id: "release-3", album_mbid: "release-3", status: "incomplete", cover_found: true, cover: "cover.jpg", tracks: 2, embedded: 0, override_writer: "windows"},
  ], artist);

  assert.deepEqual(children.map(item => item.text), [
    "3 shown", "/", "1 Completed", "/", "1 in Process", "/", "1 Overridden",
  ]);
  assert.equal(styles["--album-complete-color"], "#32DDA0");
  assert.equal(styles["--album-process-color"], "#EFA54E");
  assert.equal(host["aria-label"], "3 Albums shown, 1 Completed, 1 in Process, 1 overridden by Windows");
});

test("Selected Artwork embedded-size indication agrees with exact readback", () => {
  const source = between(
    appSource, "function embeddedResolutionStatusClass", "function renderReview",
  );
  const view = load(source, {});
  const status = (embedded, count, resolution) =>
    view.embeddedResolutionStatusClass(embedded, count, resolution);
  assert.equal(status({outside_preference: false}, 1, "1200 × 1200"), "metric-ideal");
  assert.equal(status({outside_preference: true}, 1, "1199 × 1199"), "metric-below-minimum");
  assert.equal(status({outside_preference: true}, 1, "1201 × 1201"), "metric-below-minimum");
  assert.equal(status({outside_preference: true}, 1, "1200 × 1201"), "metric-below-minimum");
  assert.equal(status({outside_preference: true}, 0, "No embedded art"), "metric-below-minimum");
  assert.equal(status({below_preference: true}, 1, "1000 × 1000"), "metric-below-minimum");
  assert.equal(status({outside_preference: false}, 2, "Varying Size"), "metric-in-process");
  assert.match(appSource, /embeddedResolutionStatusClass\(embedded, embeddedCount, resolution\)/);
});

test("Album file-list and COMP tracks use typed settings with retained Fallback evidence", () => {
  const state = {fallbackAlbumNameEvidence: new Map()};
  const context = load(albumSummaryFunctions + between(
    appSource, "function fallbackAlbumNameEvidence", "function albumRow",
  ), {state});
  const settings = state.server.media_classification;
  const cover = {status: "processed", static_cover_found: true, cover_found: true, tracks: 2};
  for (const library_group of ["artist", "various-artists", "soundtracks", "misc-undefined"]) {
    const album = {...cover, library_group, embedded: 2, embedded_validation: "verified"};
    assert.equal(context.albumFileListName(album).key, "album_name_cover_present");
    const withoutCover = {...album, status: "unprocessed", static_cover_found: false, cover_found: false,
      embedded: 0, embedded_validation: "unknown"};
    assert.equal(context.albumFileListName(withoutCover).key, "album_name_missing_art");
    assert.equal(context.albumFileListName(withoutCover).hex, "#F4CC4D");
  }
  const artist = {id: "adam", missing_artist_art: false, all_albums_complete_or_overridden: false};
  const ordinary = {...cover, id: "antics", override_writer: "windows", library_group: "artist",
    embedded_validation: "verified", embedded: 1};
  settings.sharing_enabled = true;
  settings.ranks.album_name_mismatched = 1;
  assert.equal(context.albumCardState(ordinary, artist).overridden, true);
  assert.equal(context.albumFileListName(ordinary, artist).key, "album_name_mismatched");
  assert.equal(context.artistFileListName(artist).key, "");
  settings.ranks.album_name_override = 0;
  assert.equal(context.albumFileListName(ordinary, artist).key, "album_name_override");
  ordinary.override_writer = "webgui";
  assert.equal(context.albumCardState(ordinary, artist).overridden, false);
  assert.equal(context.albumFileListName(ordinary, artist).key, "album_name_mismatched");

  const album = {...cover, id: "comp", library_group: "fallback", status: "incomplete"};
  state.album = album;
  state.fallbackTracks = [{status: "green"}, {status: "blue", artwork_present: false}];
  assert.equal(context.albumFileListName(album).key, "album_name_missing_art");
  const pending = state.fallbackTracks[1];
  assert.equal(context.compFileListName(pending).key, "album_name_comp_pending");
  assert.equal(context.compFileListName(pending).hex, "#FB46EC");
  assert.equal(context.classificationColor(context.compClassificationKey(pending), "comp_track"), "#FB46EC");
  settings.colors.album_name_comp_pending = ["#112233"];
  assert.equal(context.compFileListName(pending).hex, "#112233");
  assert.equal(context.classificationColor(context.compClassificationKey(pending), "comp_track"), "#FB46EC");
  settings.types.album_name_comp_pending = "ALBUM";
  assert.equal(context.compFileListName(pending).key, "");
  assert.equal(context.albumFileListName(album).key, "album_name_missing_art");
  settings.ranks.album_name_comp_pending = 0;
  assert.equal(context.albumFileListName(album).key, "album_name_comp_pending");
  settings.colors.comp_default = ["#998877"];
  assert.equal(context.albumFileListName(album).hex, "#112233");
  settings.enabled.album_name_comp_pending = false;
  assert.equal(context.albumFileListName(album).key, "album_name_missing_art");
  settings.types.album_name_missing_art = "COMP";
  assert.equal(context.compFileListName(pending).key, "album_name_missing_art");
  assert.equal(context.albumFileListName(album).key, "");
  pending.status = "check-error";
  assert.equal(context.albumFileListName(album).key, "album_name_error");
});

test("Album and COMP cards retain a neutral outline when no frame rule matches", () => {
  assert.match(cssSource, /\.album-card\.windows-card\{[^}]*border:2px solid var\(--frame-color,var\(--muted\)\)/);
  assert.match(cssSource, /\.album-card\.windows-card:hover[^}]*border-color:var\(--frame-color,var\(--muted\)\)/);
  for (const card of ["button", "card"]) {
    assert.ok(appSource.includes('if (cardState.frame !== "transparent") ' + card + '.style.setProperty("--frame-color", cardState.frame)'));
  }
});

test("Album cards keep unknown validation separate from confirmed missing thumbnails", () => {
  const state = {graphicalEnhancement: {frame_styles: {
    complete: {color: "theme-complete"}, in_process: {color: "theme-process"},
    thumbnail: {color: "theme-thumbnail"},
  }}};
  const context = load(albumSummaryFunctions, {
    state, rawMediaStatusKey: album => album.status,
    mediaStatusColor: status => status,
  });
  const artist = {portrait: "artist.jpg"};
  const albumTypes = [
    {name: "Artist", album_artist: "Artist"},
    {name: "Various Artists", various_artists: true},
    {name: "Soundtrack", soundtrack: true},
    {name: "Featured", featured: true},
  ];

  for (const type of albumTypes) {
    const base = {
      ...type, album_mbid: `release-${type.name}`, status: "processed",
      cover_found: true, cover: "cover.jpg", tracks: 2, embedded: 0,
    };
    const unknown = context.albumCardState({...base, embedded_validation: "unknown"}, artist);
    assert.equal(unknown.embeddedPending, true, `${type.name} remains pending`);
    assert.equal(unknown.validating, false, `${type.name} is processed, not actively validating`);
    assert.equal(unknown.checkEmbedded, false, `${type.name} is not falsely purple`);
    assert.equal(unknown.dots.some(([color]) => color === "#7c4dff"), false);
    assert.equal(unknown.frame, "transparent", `${type.name} has no classified frame before verification`);
    assert.equal(unknown.mixedFrame, "");

    const checking = context.albumCardState({...base, embedded_validation: "checking"}, artist);
    assert.equal(checking.validating, true, `${type.name} separately reports active validation`);
    assert.equal(checking.frame, "transparent");

    const retry = context.albumCardState({...base, embedded_validation: "retry"}, artist);
    assert.equal(retry.embeddedRetry, true, `${type.name} exposes retry`);
    assert.equal(retry.checkEmbedded, false, `${type.name} retry is not repair`);

    const missing = context.albumCardState({...base, embedded_validation: "verified"}, artist);
    assert.equal(missing.checkEmbedded, true, `${type.name} confirmed missing is purple`);

    const partialOrWrongSize = context.albumCardState({...base, embedded: 1, embedded_validation: "verified"}, artist);
    assert.equal(partialOrWrongSize.checkEmbedded, true, `${type.name} confirmed partial or wrong-size is purple`);

    const complete = context.albumCardState({...base, embedded: 2, embedded_validation: "verified"}, artist);
    assert.equal(complete.fullyComplete, true, `${type.name} verified complete is green`);
    assert.equal(complete.dots.some(([color]) => color === "#32DDA0"), true);

    const staleUnprocessed = context.albumCardState({...base, status: "unprocessed", embedded: 2, embedded_validation: "verified"}, artist);
    assert.equal(staleUnprocessed.fullyComplete, true, `${type.name} verified material outranks stale unprocessed status`);
    assert.equal(staleUnprocessed.stateKey, "processed",
      `${type.name} uses the configured Cover Present rank before Complete`);
  }

  state.compGroups = [{id: "comp-verified", tracks: [{status: "green", completed: true}, {status: "green", completed: true}]}];
  const fallback = context.albumCardState({
    id: "comp-verified", album_mbid: "", library_group: "fallback", status: "processed",
    tracks: 2, embedded: 0, embedded_validation: "unknown",
  }, artist);
  assert.equal(fallback.fullyComplete, true);
  assert.equal(fallback.checkEmbedded, false);
  assert.equal(fallback.stateKey, "");

  const webpOnly = context.albumCardState({
    album_mbid: "release-local", status: "unprocessed", cover_found: true,
    static_cover_found: false, cover: "cover.webp", webp_found: true, animated_webp: true,
    tracks: 2, embedded: 0, embedded_validation: "unknown",
  }, artist);
  assert.equal(webpOnly.missingArt, true, "animated WebP does not count as a static cover");
  assert.equal(webpOnly.dots.some(([color]) => color === "#F4CC4D"), true);
  assert.equal(webpOnly.dots.some(([color]) => color === "#3478FF"), true);
  assert.equal(webpOnly.dots.some(([color]) => color === "#FF5268"), false,
    "missing static artwork must not create independent red/error evidence");
  assert.equal(webpOnly.fullyComplete, false);

  const unprocessedWithStaticCover = context.albumCardState({
    album_mbid: "release-local", status: "unprocessed", cover_found: true,
    static_cover_found: true, cover: "cover.jpg",
    tracks: 2, embedded: 0, embedded_validation: "unknown",
  }, artist);
  assert.equal(unprocessedWithStaticCover.stateKey, "processed",
    "the configured Cover Present condition presents existing static artwork");
  assert.equal(unprocessedWithStaticCover.dots.some(([color]) => color === "#EFA54E"), true);

  state.libraryMode = "albums"; state.editorMode = "album"; state.album = {id: "va-ost"};
  const vaOstAlbum = context.albumCardState({
    id: "va-ost", album_mbid: "release-va", status: "processed", applicable_artist_art: true, missing_artist_art: true,
    static_cover_found: true, cover: "cover.jpg", tracks: 2, embedded: 0,
    embedded_validation: "unknown",
  }, null);
  assert.equal(vaOstAlbum.missingArt, true,
    "hiding the V/A OST Artist profile does not suppress missing Artist-art evidence");
  assert.equal(vaOstAlbum.stateKey, "bypassed",
    "the selected V/A OST Album keeps the same Yellow classification as its file-list row");
  assert.equal(vaOstAlbum.nameColor, "#F4CC4D");
  assert.equal(vaOstAlbum.dots.some(([color]) => color === "#EFA54E"), true);

  const verifiedVaOst = context.albumCardState({
    id: "va-ost", album_mbid: "release-va", library_group: "various-artists",
    status: "incomplete", applicable_artist_art: false,
    static_cover_found: true, cover: "cover.jpg", tracks: 12, embedded: 12,
    embedded_validation: "verified",
  }, null);
  assert.equal(verifiedVaOst.stateKey, "processed",
    "the configured Cover Present rank precedes Complete for the Album name");
  assert.equal(verifiedVaOst.frame, "#32DDA0");
  assert.deepEqual(Array.from(verifiedVaOst.dots, ([color]) => color), ["#32DDA0"]);
});

test("opposing Album override keeps independent card dots and suppresses stale cover evidence", () => {
  const state = {graphicalEnhancement: {frame_styles: {complete: {color: "theme-complete"}}}};
  const context = load(albumSummaryFunctions, {state});
  const artist = {portrait: "artist.jpg"};
  const album = {
    id: "shared-album", status: "unprocessed", override_writer: "windows",
    static_cover_found: false, tracks: 2, embedded: 0, embedded_validation: "unknown",
  };
  const dotColors = card => Array.from(card.dots, ([color]) => color);

  const stale = context.albumCardState(album, artist);
  assert.equal(stale.stateKey, "overridden");
  assert.equal(stale.frame, "#6B737B");
  assert.deepEqual(dotColors(stale), ["#6B737B"]);
  assert.equal(stale.dots[0][2], "#EFA54E");
  assert.equal(stale.dots[0][3], true);

  const incomplete = context.albumCardState({...album, status: "timeout"}, artist);
  assert.equal(incomplete.stateKey, "overridden");
  assert.deepEqual(dotColors(incomplete), ["#6B737B", "#FF5268"]);

  const complete = context.albumCardState({
    ...album, status: "incomplete", static_cover_found: true, embedded: 2, embedded_validation: "verified",
  }, artist);
  assert.equal(complete.stateKey, "overridden");
  assert.equal(complete.frame, "#6B737B");
  assert.deepEqual(dotColors(complete), ["#6B737B", "#32DDA0"]);
});

test("Artist COMP card frames follow pending and saved swaps only for completed albums", () => {
  const track = key => ({
    key, coordination_path: `comp/${key}.mp3`, completed: true,
    status: "green", width: 1200, height: 1200, side: 1200,
  });
  const swapped = track("swapped"), otherOverride = track("other"), local = track("local");
  const firstEvent = {writer: "windows", readable: true, event_id: "original-write"};
  const state = {
    editorMode: "artist", artist: {id: "aerosmith", portrait: "artist.jpg"}, compReportVisible: true,
    compGroups: [{id: "compilation", tracks: [swapped, local]}],
    compTrackOverrides: new Map([[swapped.coordination_path, firstEvent]]),
    graphicalEnhancement: {frame_styles: {
      complete: {color: "green"}, in_process: {color: "orange"}, thumbnail: {color: "purple"},
    }},
  };
  const album = {id: "compilation", fallback: true, status: "processed", fallback_complete: true};
  const stored = new Map();
  const context = load(albumSummaryFunctions + between(appSource, "function closeArtistCompReport", "let artistCompReportCache"), {
    state, normalizedCompTrackStatus: item => item.status,
    localStorage: {getItem: key => stored.get(key), setItem: (key, value) => stored.set(key, value)},
    renderHero() {}, renderCandidates() {}, renderReview() {}, setStatus() {},
  });
  const card = () => context.albumCardState(album, state.artist);
  const grey = "#6B737B";
  assert.equal(card().frame, grey);
  context.toggleCompReportSwap([swapped]);
  assert.equal(card().frame, "#32DDA0");
  assert.deepEqual(Array.from(card().dots, ([color]) => color), ["#32DDA0"]);
  context.closeArtistCompReport();
  assert.equal(card().frame, grey, "closing discards an unsaved frame change");

  state.compReportVisible = true;
  context.toggleCompReportSwap([swapped]);
  state.compTrackOverrides.set(otherOverride.coordination_path, {...firstEvent, event_id: "another-track"});
  state.compGroups[0].tracks.push(otherOverride);
  assert.equal(card().frame, grey, "an unswapped override still owns the frame");
  state.compGroups[0].tracks.pop();
  local.status = "blue";
  local.completed = false;
  local.artwork_present = false;
  assert.equal(card().frameRule.condition, "frame_comp_pending");
  assert.equal(card().frame, "#FB46EC", "pending COMP evidence uses the configured magenta frame");
  assert.equal(card().mixedFrame, "");
  local.artwork_present = true;
  assert.equal(card().frameRule.condition, "frame_comp_pending", "embedded art still needs a completion record");
  assert.equal(card().mixedFrame, "");
  assert.equal(card().fullyComplete, false);
  assert.equal(context.compTrackStatusLabel(local), "Pending completion");
  delete local.artwork_present;
  assert.equal(card().frameRule.condition, "frame_comp_pending", "the indexed pending record is enough for the frame");
  state.compTrackOverrides.set(local.coordination_path, {...firstEvent, event_id: "new-local-write"});
  assert.equal(card().frame, "transparent", "a verified write precludes pending based on stale indexed evidence");
  state.compTrackOverrides.delete(local.coordination_path);
  delete local.completed;
  assert.equal(card().frame, "transparent", "unknown completion does not select a pending frame");
  local.completed = true;
  local.status = "purple";
  assert.equal(card().frameRule.condition, "frame_mismatched");
  local.status = "green";
  context.saveCompReportSwap();
  context.closeArtistCompReport();
  assert.equal(card().frame, "#32DDA0", "the saved frame survives closing the report");

  state.compReportSwap = null;
  context.applyCompTrackStatus(swapped, {...swapped});
  state.compGroups[0].tracks[0] = context.retainVerifiedCompTrack({...swapped, status: "checking", width: 0, height: 0, side: 0});
  assert.equal(card().frame, "#32DDA0", "indexed hydration can use the saved verification for the same event");
  state.compGroups[0].tracks[0].status = "purple";
  assert.equal(card().frameRule.condition, "frame_mismatched");
  state.compGroups[0].tracks[0] = swapped;
  state.compTrackOverrides.set(swapped.coordination_path, {...firstEvent, event_id: "new-write"});
  assert.equal(card().frame, grey, "the old swap does not apply to a newer write");
  state.compTrackOverrides.set(swapped.coordination_path, firstEvent);

  state.compReportVisible = true;
  context.toggleCompReportSwap([swapped]);
  assert.equal(card().frame, grey);
  context.saveCompReportSwap();
  context.closeArtistCompReport();
  assert.equal(card().frame, grey, "saving a reversal restores the override frame");
});

test("selected Artist status includes its track-scoped COMP report", () => {
  const state = {
    graphicalEnhancement: {frame_styles: {
      complete: {color: "green"}, in_process: {color: "orange"}, thumbnail: {color: "purple"},
    }},
    artist: {id: "112", portrait: "artist.jpg", albums: [{
      id: "normal", album_mbid: "release-1", cover_found: true, cover: "cover.jpg",
      status: "processed", tracks: 1, embedded: 1, embedded_validation: "verified",
    }]},
    artists: [{id: "112", status: "complete"}],
    compAlbums: [{id: "comp", name: "Billboard", cover: "comp.jpg", tracks: [
      {key: "done", completed: true}, {key: "pending", completed: false, status: "blue"},
    ]}],
    compGroups: [],
  };
  const context = load(artistAggregateFunctions, {
    state, rawMediaStatusKey: item => item.status === "complete" ? "albumsComplete" : item.status,
    mediaStatusColor: status => status,
    normalizedCompTrackStatus: track => track.status || (track.completed ? "checking" : "blue"),
    singleAlbumOverviewActive: () => false,
    albumPresentationGroup: () => 0,
    compareAlbumTitles: () => 0,
  });

  assert.equal(context.syncSelectedArtistStatus(), "incomplete");
  assert.equal(state.artist.status, "incomplete");
  assert.equal(state.artists[0].status, "incomplete");
  assert.equal(state.artist.has_albums_remaining, true);
  const cards = new Map(context.artistOverviewAlbums().map(album =>
    [album.id, context.albumCardState(album, state.artist)]));
  assert.equal(cards.get("normal").frameRule.condition, "frame_complete");
  assert.equal(cards.get("comp").frameRule.condition, "frame_comp_pending");
  assert.equal(cards.get("comp").mixedFrame, "");
  Object.assign(state.compAlbums[0].tracks[0], {status: "green"});
  Object.assign(state.compAlbums[0].tracks[1], {completed: true, status: "green"});
  assert.equal(context.syncSelectedArtistStatus(), "albumsComplete");
  assert.equal(state.artist.has_albums_remaining, false);
});

test("neutral Artist names are hidden when all Artist states are off", () => {
  const state = {mediaExcludedStates: new Set(["artist_missing_art"])};
  const context = load("", {state});
  const artist = {status: "unprocessed"};
  assert.equal(context.mediaMatches(artist, "artist"), true);
  state.mediaExcludedStates.add("artist_complete");
  assert.equal(context.mediaMatches(artist, "artist"), false);
  state.mediaExcludedStates.delete("artist_missing_art");
  assert.equal(context.mediaMatches(artist, "artist"), true);
});

test("an unhydrated shared settings poll retains the active revision", () => {
  const state = {server: {
    media_classification: {sharing_enabled: true, ranks: {artist_complete: 2}},
    media_classification_revision: 28,
  }};
  const context = load(between(operationsSource, "function applyPolledStatus", "function scheduleDatabaseMonitorPoll"), {state});
  context.applyPolledStatus({
    media_classification: {sharing_enabled: true, ranks: {artist_complete: 8}},
    media_classification_revision: null,
  });
  assert.equal(state.server.media_classification_revision, 28);
  assert.equal(state.server.media_classification.ranks.artist_complete, 2);
});

test("background Artist metadata cannot discard completed Album verification", async () => {
  const album = {id: "album", album_mbid: "release", tracks: 2, embedded: 2, embedded_validation: "verified"};
  const state = {artist: {id: "artist", albums: [album]}, artistMetadataRequest: 0};
  const context = load(between(appSource, "async function loadArtistMetadata", "async function searchArtist"), {
    state,
    api: async () => ({artist: {id: "artist", albums: [{...album, embedded: 0, embedded_validation: "unknown"}]}}),
    renderLibrary() {}, renderHero() {}, renderSources() {},
  });
  await context.loadArtistMetadata("artist");
  assert.equal(state.artist.albums[0].embedded, 2);
  assert.equal(state.artist.albums[0].embedded_validation, "verified");
});

test("the library refresh retains the focused Artist's saved-art evidence", () => {
  const state = {
    artist: {id: "artist", portrait: "/api/image/saved", missing_artist_art: false},
    artists: [{id: "artist", portrait: "/api/image/saved", missing_artist_art: false}],
  };
  const context = load(between(appSource, "function preserveArtistArtEvidence", "let artistSearchTimer"), {state});
  const listed = {id: "artist", portrait: "/api/artist/thumbnail?id=artist"};
  assert.equal(context.preserveArtistArtEvidence([listed])[0].missing_artist_art, false);
  assert.equal(context.preserveArtistArtEvidence([{...listed, missing_artist_art: true}])[0].missing_artist_art, true);
});

test("Artist rank sees both missing art and embedding issues across selection", () => {
  const listed = {id: "artist", status: "bypassed", missing_artist_art: true, has_embedding_issues: true};
  const artist = {...listed, albums: [{
    id: "album", album_mbid: "release", static_cover_found: true,
    status: "processed", tracks: 2, embedded: 1, embedded_validation: "verified",
  }]};
  const state = {artist, artists: [listed], compAlbums: [], compGroups: []};
  const context = load(artistAggregateFunctions, {
    state, singleAlbumOverviewActive: () => false, albumPresentationGroup: () => 0,
    compareAlbumTitles: () => 0,
  });
  const settings = state.server.media_classification;
  settings.types.album_name_mismatched = "ARTIST";
  settings.ranks.album_name_mismatched = 1;
  settings.ranks.artist_missing_art = 2;
  assert.equal(context.artistFileListName(listed).key, "album_name_mismatched");

  assert.equal(context.syncSelectedArtistStatus(), "bypassed");
  assert.equal(context.artistFileListName(artist).key, "album_name_mismatched");
  assert.equal(context.artistFileListName(listed).key, "album_name_mismatched");
  state.mediaExcludedStates.add("album_name_mismatched");
  assert.equal(context.mediaMatches(listed, "artist"), false);
  settings.ranks.artist_missing_art = 1;
  settings.ranks.album_name_mismatched = 2;
  assert.equal(context.artistFileListName(listed).key, "artist_missing_art");
  assert.equal(context.mediaMatches(listed, "artist"), true);
});

test("Artist names use verified completion independently of the raw status and neutral toggle", () => {
  const artist = {id: "artist", status: "incomplete", portrait: "artist.jpg",
    has_albums_remaining: false, has_missing_album_art: false, missing_artist_art: false,
    all_albums_complete_or_overridden: true};
  const state = {artist, artists: [{...artist}], compAlbums: [], compGroups: []};
  const context = load(artistAggregateFunctions, {
    state, singleAlbumOverviewActive: () => false, albumPresentationGroup: () => 0,
    compareAlbumTitles: () => 0,
  });
  const settings = state.server.media_classification;
  assert.equal(context.artistFileListName(artist).hex, "#32DDA0");
  settings.disabled.key_name = true;
  assert.equal(context.artistFileListName(artist).hex, "");
  assert.equal(context.artistFileListName(artist).key, "artist_complete");
  settings.disabled.key_name = false;
  assert.equal(context.syncSelectedArtistStatus(), "albumsComplete");
  assert.equal(context.artistFileListName(state.artists[0]).hex, "#32DDA0");
});

test("selected Artist preserves indexed Green across load, select, and reselect", () => {
  const completeAlbum = {
    id: "album-1", album_mbid: "release-1", cover_found: true,
    static_cover_found: true, cover: "cover.jpg", status: "processed",
    tracks: 2, embedded: 0, embedded_validation: "unknown",
  };
  const state = {
    graphicalEnhancement: {frame_styles: {
      complete: {color: "green"}, in_process: {color: "orange"}, thumbnail: {color: "purple"},
    }},
    artist: {id: "complete", portrait: "artist.jpg", missing_artist_art: false,
      status: "complete", albums: [completeAlbum]},
    artists: [{id: "complete", status: "complete"}],
    compAlbums: [],
    compGroups: [],
  };
  const context = load(artistAggregateFunctions, {
    state, rawMediaStatusKey: item => ["complete", "albumsComplete"].includes(item.status)
      ? "albumsComplete" : item.status,
    mediaStatusColor: status => status,
    normalizedCompTrackStatus: track => track.status || (track.completed ? "checking" : "blue"),
    singleAlbumOverviewActive: () => false,
    albumPresentationGroup: () => 0,
    compareAlbumTitles: () => 0,
  });

  assert.equal(context.syncSelectedArtistStatus(), "albumsComplete",
    "selection retains the indexed completion while card hydration is partial");
  assert.equal(state.artists[0].status, "albumsComplete");

  state.artist = {
    id: "complete", portrait: "artist.jpg", status: "incomplete",
    albums: [{...completeAlbum}],
  };
  assert.equal(context.syncSelectedArtistStatus(), "albumsComplete",
    "reselection does not replace verified Green with default Red");

  state.artist.albums[0].status = "incomplete";
  assert.equal(context.syncSelectedArtistStatus(), "incomplete",
    "current incomplete/error evidence invalidates stale completion");
  state.artist.albums[0].status = "partial";
  assert.equal(context.syncSelectedArtistStatus(), "partial",
    "current embedded-thumbnail evidence selects the configured Purple condition");
  state.artist.albums[0].status = "processed";
  state.artist.missing_artist_art = true;
  assert.equal(context.syncSelectedArtistStatus(), "bypassed",
    "a provider portrait does not replace missing saved Artist Art evidence");
  assert.equal(context.artistFileListName(state.artists[0]).hex, "#21D8FF");
  state.server.media_classification.colors.artist_missing_art = ["#438191"];
  assert.equal(context.artistFileListName(state.artists[0]).hex, "#438191");
  state.server.media_classification.disabled.key_name = true;
  assert.equal(context.artistFileListName(state.artists[0]).hex, "");
});

test("Artist overview lazily verifies previously processed Albums without touching COMP fallback", async () => {
  let renders = 0;
  const state = {
    selectionRequest: 4,
    artist: {id: "artist-1", albums: [
      {id: "artist-album", album_mbid: "release-1", embedded: 0, embedded_validation: "unknown"},
      {id: "various-album", album_mbid: "release-2", embedded: 0, embedded_validation: "unknown", various_artists: true},
      {id: "soundtrack-album", album_mbid: "release-3", embedded: 0, embedded_validation: "retry", soundtrack: true},
      {id: "featured-album", album_mbid: "release-4", embedded: 0, embedded_validation: "unknown", featured: true},
      {id: "comp", album_mbid: "", fallback: true, embedded: 0, embedded_validation: "unknown"},
      {id: "new", album_mbid: "release-5", status: "unprocessed", embedded: 0, embedded_validation: "unknown"},
    ].map(album => ({status: "processed", static_cover_found: true, ...album}))},
    album: null,
  };
  const calls = [];
  const context = load(artistAlbumStatusFunction, {
    state,
    rawMediaStatusKey: album => album.status,
    syncSelectedArtistStatus() {}, refreshLibraryArtistRow() {},
    coalescedLibraryApi: async path => {
      calls.push(path);
      const id = decodeURIComponent(path.split("id=")[1]);
      return {embedded_tracks: {
        "artist-album": 12, "various-album": 10,
        "soundtrack-album": 8, "featured-album": 6, "new": 4,
      }[id], status: "verified"};
    },
    renderHero: () => { renders += 1; },
  });

  await context.probeArtistAlbumStatuses("artist-1", 4);

  assert.deepEqual(calls, [
    "/api/album/embedded-status?id=artist-album",
    "/api/album/embedded-status?id=various-album",
    "/api/album/embedded-status?id=soundtrack-album",
    "/api/album/embedded-status?id=featured-album",
    "/api/album/embedded-status?id=new",
  ]);
  assert.deepEqual(state.artist.albums.map(album => [album.id, album.embedded, album.embedded_validation]), [
    ["artist-album", 12, "verified"],
    ["various-album", 10, "verified"],
    ["soundtrack-album", 8, "verified"],
    ["featured-album", 6, "verified"],
    ["comp", 0, "unknown"],
    ["new", 4, "verified"],
  ]);
  assert.equal(renders, 2);
});

test("queued Album review exposes SKIP ALBUM and submits k without pausing the batch", async () => {
  assert.match(operationsSource, /async function skipQueuedAlbum\(\)/);
  const skipSource = between(operationsSource, "async function skipQueuedAlbum", "async function enqueueComp");
  const calls = [];
  const state = {queuedDecision: {jobId: "scan-1", jobKind: "scan", nonce: "nonce-1"}};
  const context = load(skipSource, {
    state,
    submitQueuedDecision: async value => { calls.push(value); },
  });
  await context.skipQueuedAlbum();
  assert.deepEqual(calls, ["k"]);
  assert.doesNotMatch(skipSource, /pause|cancel/);
  assert.match(lowerLaunchFunction, /state\.queuedDecision[^\n]+skipQueuedAlbum/);
});

test("a stale queued nonce clears once and reconciles the authoritative queue", async () => {
  const statuses = [];
  const state = {
    queuedDecision: {jobId: "scan-1", jobKind: "scan", nonce: "old", context: {}},
    queuedDecisionPending: false,
  };
  let polls = 0;
  const context = load(submitQueuedDecisionFunction, {
    state,
    post: async () => { throw new Error("This decision is no longer current"); },
    clearQueuedDecision: () => { state.queuedDecision = null; },
    pollJobs: async () => { polls += 1; },
    setStatus: (...values) => statuses.push(values), searchAlbum: async () => {},
  });

  await context.submitQueuedDecision("k");
  assert.equal(state.queuedDecision, null);
  assert.equal(polls, 1);
  assert.match(statuses[0][0], /refreshing the authoritative queue/);
  assert.match(statuses.at(-1)[0], /reconciled with current work/);
});

test("a queued existing-art embed reports preparation and verification", async () => {
  const statuses = [];
  const state = {queuedDecision: {
    jobId: "comp-1", jobKind: "comp", nonce: "current", kind: "musicbrainz-results",
    context: {track_title: "Good for Me"},
  }};
  const context = load(submitQueuedDecisionFunction, {
    state,
    post: async () => {},
    clearQueuedDecision: () => { state.queuedDecision = null; },
    setStatus: (...values) => statuses.push(values),
    pollJobs: async () => {},
  });
  await context.submitQueuedDecision('{"action":"webgui-embed-existing"}', {embeddingComp: true});
  assert.deepEqual(statuses, [["Preparing and verifying COMP artwork · Good for Me", "busy"]]);
});

test("a late Artist batch decision response leaves the next Album's prompt open", async () => {
  const first = {jobKind: "scan", jobId: "scan-1", nonce: "first", context: {album_id: "album-1"}};
  const second = {...first, nonce: "second", context: {album_id: "album-2"}};
  for (const supersededOnServer of [false, true]) {
    const state = {queuedDecision: first};
    const context = load(submitQueuedDecisionFunction, {
      state,
      post: async () => {
        state.queuedDecision = second;
        if (supersededOnServer) throw new Error("This decision is no longer current");
      },
      clearQueuedDecision: () => assert.fail("The next prompt already owns the review"),
      setStatus: () => assert.fail("The previous Album cannot publish status over the next prompt"),
    });
    await context.submitQueuedDecision("__batch_return__", {stagedAlbum: "First Album"});
    assert.equal(state.queuedDecision, second);
    assert.equal(state.queuedDecisionPending, false);
  }
});

test("duplicate queued decision clicks submit one nonce", async () => {
  let release, posts = 0;
  const pending = new Promise(resolve => { release = resolve; });
  const state = {
    queuedDecision: {jobId: "scan-1", jobKind: "scan", nonce: "nonce-1", context: {}},
    queuedDecisionPending: false,
  };
  const context = load(submitQueuedDecisionFunction, {
    state,
    post: async () => { posts += 1; await pending; },
    clearQueuedDecision: () => { state.queuedDecision = null; },
    pollJobs: async () => {}, setStatus() {}, searchAlbum: async () => {},
  });

  const first = context.submitQueuedDecision("k");
  await context.submitQueuedDecision("k");
  assert.equal(posts, 1);
  release();
  await first;
  assert.equal(state.queuedDecisionPending, false);
});

test("background Artist metadata refreshes Featured and COMP projections without losing focus", async () => {
  let renders = 0;
  const state = {
    artist: {id: "artist-1", albums: [{id: "old"}]},
    artistMetadata: null,
    artistMetadataRequest: 0,
    compAlbums: [],
    compGroups: [],
  };
  const context = load(artistMetadataFunction, {
    state,
    api: async () => ({
      biography: "Biography", similar: [],
      artist: {id: "artist-1", albums: [{id: "own"}, {id: "featured", featured: true}]},
      comp_albums: [{id: "comp", tracks: [{key: "track"}]}],
    }),
    renderHero: () => { renders += 1; }, renderSources() {}, renderLibrary() {},
  });

  await context.loadArtistMetadata("artist-1");

  assert.deepEqual(state.artist.albums.map(album => album.id), ["own", "featured"]);
  assert.deepEqual(state.compAlbums.map(group => group.id), ["comp"]);
  assert.equal(state.compGroups.length, 0);
  assert.equal(state.artistMetadata.biography, "Biography");
  assert.equal(renders, 1);
});

test("Album navigation preserves the selected Artist COMP card inventory", async () => {
  const comp = {id: "comp-1", tracks: [{key: "target-track"}]};
  const state = {
    artist: {id: "artist-1", albums: [{id: "own-1"}]},
    artistMetadata: null,
    album: null,
    compAlbums: [comp],
    compGroups: [comp],
    compCollapsed: new Set(),
    compare: new Set(),
    candidates: [],
    selectedPortrait: null, selectedBanner: null, selectedCover: null,
    upscalePreview: null, renderedPreview: {},
    fallbackTracks: [], fallbackTrack: null, fallbackPreviewOnly: false, fallbackRun: false,
    fallbackTrackRequest: 0, fallbackPreviewMode: false, fallbackReportExpanded: true,
    fallbackHelpExpanded: false, compReportVisible: false, compReportLoading: false,
    compPreviewMode: false, compTrack: null, compRunIndex: -1,
    compTrackRequest: 0, compStatusRequest: 0, compReportRequest: 0,
    queuedDecision: null, reviewJobId: null, candidateFilterLocked: true,
    selectionRequest: 0, searchRequest: 0, reviewCleared: false,
  };
  const context = load(clearFocusFunction + contextFunctions + chooseAlbumFunction, {
    state,
    api: async path => {
      assert.match(path, /^\/api\/album/);
      return {id: "own-1", artist_id: "artist-1", album_mbid: "release-1", candidates: []};
    },
    resetFocusAdjustments() {}, renderSources() {}, renderCandidates() {}, renderWorkspace() {},
    resetCandidateFilters() {}, markSelectedAlbum() {}, renderAll() {}, loadArtistMetadata() {},
    setStatus() {}, cancelActiveCompWork: async () => {}, auditEvent() {},
  });

  await context.chooseAlbum("own-1");

  assert.equal(context.albumInCurrentArtistContext("comp-1"), true);
  assert.equal(state.album.id, "own-1");
  assert.deepEqual(state.compAlbums.map(group => group.id), ["comp-1"]);
  assert.equal(state.compGroups.length, 0);
});

test("fresh Albums view selection establishes Artist context and remains responsive", async () => {
  const state = {
    artist: null, artistMetadata: null, artistMetadataRequest: 0, artists: [],
    album: null, compAlbums: [], compGroups: [], compCollapsed: new Set(), compare: new Set(),
    candidates: [], selectedPortrait: null, selectedBanner: null, selectedCover: null,
    upscalePreview: null, renderedPreview: {}, fallbackTracks: [], fallbackTrack: null,
    fallbackPreviewOnly: false, fallbackRun: false, fallbackTrackRequest: 0,
    fallbackPreviewMode: false, fallbackReportExpanded: true, fallbackHelpExpanded: false,
    compReportVisible: false, compReportLoading: false, compPreviewMode: false, compTrack: null,
    compRunIndex: -1, compTrackRequest: 0, compStatusRequest: 0, compReportRequest: 0,
    queuedDecision: null, reviewJobId: null, candidateFilterLocked: true,
    selectionRequest: 0, searchRequest: 0, reviewCleared: false, libraryMode: "albums",
  };
  const paths = [];
  const context = load(clearFocusFunction + contextFunctions + chooseAlbumFunction, {
    state,
    api: async path => {
      paths.push(path);
      if (path === "/api/album?id=unlisted-album") {
        return {id: "unlisted-album", artist_id: "unlisted", artist_name: "Various Artists",
          library_group: "artist", candidates: [], tracks: 1};
      }
      if (path === "/api/artist/overview?id=unlisted") {
        throw Object.assign(new Error("Artist not found"), {httpStatus: 404});
      }
      if (path.startsWith("/api/album")) return {id: "album-1", artist_id: "artist-1", artist_name: "Artist", album_mbid: "release-1", candidates: [], tracks: 1};
      return {artist: {id: "artist-1", albums: [{id: "album-1"}], local_candidates: []}, comp_albums: []};
    },
    resetFocusAdjustments() {}, renderSources() {}, renderCandidates() {}, renderWorkspace() {},
    resetCandidateFilters() {}, markSelectedAlbum() {}, renderAll() {}, scheduleArtistMetadata() {},
    setStatus() {}, cancelActiveCompWork: async () => {}, auditEvent() {},
  });
  await context.chooseAlbum("album-1");
  assert.deepEqual(paths.map(path => path.split("?")[0]), ["/api/album", "/api/artist/overview"]);
  assert.equal(state.artist.id, "artist-1");
  assert.equal(state.album.id, "album-1");
  assert.equal(state.editorMode, "album");
  await context.chooseAlbum("unlisted-album");
  assert.equal(state.artist, null);
  assert.equal(state.album.id, "unlisted-album");
  assert.equal(state.editorMode, "album");
});

test("Miscellaneous Curated opens the same expanded COMP report as Fallback", async () => {
  const state = {
    libraryMode: "fallback", selectionRequest: 0, searchRequest: 0,
    fallbackReportExpanded: false, candidates: [],
  };
  const requests = [], reportSelections = [];
  const context = load(chooseAlbumFunction, {
    state,
    clearFocusCandidates() { state.fallbackTracks = []; }, resetFocusAdjustments() {},
    renderSources() {}, renderCandidates() {}, renderWorkspace() {},
    resetCandidateFilters() {}, markSelectedAlbum() {}, updateSourceCounts() {},
    retainVerifiedCompTrack: track => track,
    probeFallbackStatuses() { reportSelections.push(state.album.library_group); },
    renderAll() {}, cancelActiveCompWork: async () => {}, auditEvent() {},
    setStatus(message, tone) { assert.notEqual(tone, "error", message); },
    api: async url => {
      requests.push(url);
      const group = url.split("?id=")[1];
      return url.startsWith("/api/fallback/tracks")
        ? [{key: "track-1", file: "01.mp3"}]
        : {id: group, name: group, library_group: group, tracks: 1};
    },
  });
  for (const group of ["fallback", "misc-curated"]) {
    state.fallbackReportExpanded = false;
    await context.chooseAlbum(group);
    assert.equal(state.editorMode, "fallback");
    assert.equal(state.fallbackReportExpanded, true);
    assert.equal(state.fallbackTracks[0].file, "01.mp3");
    await context.chooseAlbum(group, true);
    assert.equal(state.album, null);
    assert.equal(state.fallbackTracks.length, 0);
  }
  await context.chooseAlbum("misc-undefined");
  assert.equal(state.editorMode, "album");
  assert.equal(state.fallbackTracks.length, 0);
  assert.deepEqual(reportSelections, ["fallback", "misc-curated"]);
  assert.deepEqual(requests, [
    "/api/album?id=fallback", "/api/fallback/tracks?id=fallback",
    "/api/album?id=misc-curated", "/api/fallback/tracks?id=misc-curated",
    "/api/album?id=misc-undefined",
  ]);
});

test("late Artist metadata cannot replace an already scoped COMP report", async () => {
  let resolveMetadata;
  const metadataReady = new Promise(resolve => { resolveMetadata = resolve; });
  const scoped = [{id: "comp-1", tracks: [{key: "target-track"}]}];
  const unscoped = [{id: "comp-1", tracks: Array.from({length: 102}, (_, index) => ({key: `track-${index}`}))}];
  const state = {
    artist: {id: "artist-1", albums: []}, artistMetadata: null,
    artistMetadataRequest: 0,
    compAlbums: [], compGroups: [], compCollapsed: new Set(),
    compReportVisible: false, compReportLoading: false, compPreviewMode: false,
    compTrack: null, compTrackRequest: 0, compStatusRequest: 0, compReportRequest: 0,
    candidates: [], upscalePreview: null,
  };
  const elements = {
    compReportButton: {disabled: false, textContent: "COMP Report"},
    fallbackReport: {querySelectorAll: () => [], getBoundingClientRect: () => ({top: 0})},
    overviewContent: {scrollTop: 0, getBoundingClientRect: () => ({top: 0})},
  };
  const context = load(artistMetadataFunction + artistCompReportFunction, {
    state,
    api: async path => path.startsWith("/api/artist/metadata") ? metadataReady : scoped,
    $: id => elements[id],
    renderLibrary() {}, renderHero() {}, renderSources() {}, renderCandidates() {}, renderReview() {},
    resetCandidateFilters() {}, setStatus() {}, probeArtistCompStatuses() {},
    requestAnimationFrame() {},
  });

  const metadata = context.loadArtistMetadata("artist-1");
  await context.openArtistCompReport();
  resolveMetadata({
    biography: "Biography", similar: [], artist: {id: "artist-1", albums: []},
    comp_albums: unscoped,
  });
  await metadata;

  assert.deepEqual(state.compGroups[0].tracks.map(track => track.key), ["target-track"]);
  assert.equal(state.compAlbums[0].tracks.length, 102);
});

test("explicit Artist refresh posts and its late biography stays with the original selection", async () => {
  let release;
  const delayed = new Promise(resolve => { release = resolve; });
  const state = {artist: {id: "first"}, artistMetadataRequest: 0};
  let posts = 0;
  const context = load(artistMetadataFunction, {
    state,
    api: async url => {
      assert.equal(url, "/api/artist/metadata?id=first");
      return {biography: "Current biography."};
    },
    post: async (url, payload) => {
      assert.equal(url, "/api/artist/metadata/refresh");
      assert.equal(payload.id, "first");
      posts++;
      return delayed;
    },
    renderLibrary() {}, renderHero() {}, renderSources() {},
  });
  await context.loadArtistMetadata("first");
  assert.equal(state.artistMetadata.biography, "Current biography.");
  assert.equal(posts, 0);
  const pending = context.loadArtistMetadata("first", true);
  assert.equal(posts, 1);
  state.artist = {id: "second"};
  state.artistMetadata = {biography: "Second Artist biography."};
  release({biography: "Restored first Artist biography."});
  await pending;
  assert.equal(state.artistMetadata.biography, "Second Artist biography.");
});

test("late COMP response cannot leak tracks into a newly selected Artist", async () => {
  let resolveFirst;
  const firstReady = new Promise(resolve => { resolveFirst = resolve; });
  const state = {
    artist: {id: "artist-1", albums: []}, compAlbums: [], compGroups: [],
    compCollapsed: new Set(), compReportVisible: false, compReportLoading: false,
    compPreviewMode: false, compTrack: null, compTrackRequest: 0,
    compStatusRequest: 0, compReportRequest: 0, candidates: [], upscalePreview: null,
  };
  const elements = {
    compReportButton: {disabled: false, textContent: "COMP Report"},
    fallbackReport: {querySelectorAll: () => [], getBoundingClientRect: () => ({top: 0})},
    overviewContent: {scrollTop: 0, getBoundingClientRect: () => ({top: 0})},
  };
  const context = load(artistCompReportFunction, {
    state,
    api: async path => path.includes("artist-1") ? firstReady
      : [{id: "comp-2", tracks: [{key: "artist-2-track"}]}],
    $: id => elements[id],
    renderHero() {}, renderCandidates() {}, renderReview() {}, setStatus() {},
    probeArtistCompStatuses() {}, requestAnimationFrame() {},
  });

  const first = context.openArtistCompReport();
  state.artist = {id: "artist-2", albums: []};
  state.compReportLoading = false;
  ++state.compReportRequest;
  await context.openArtistCompReport();
  resolveFirst([{id: "comp-1", tracks: [{key: "artist-1-track"}]}]);
  await first;

  assert.equal(state.compGroups[0].id, "comp-2");
  assert.deepEqual(state.compGroups[0].tracks.map(track => track.key), ["artist-2-track"]);
});

test("empty and offline thumbnail hydration leave local results usable", async () => {
  let renders = 0;
  const state = {listRequest: 2, libraryMode: "artists", artists: [{id: "artist-1", portrait: "local"}]};
  const empty = load(hydrateFunction, {
    state,
    api: async () => [],
    renderLibrary: () => { renders += 1; },
  });
  await empty.hydrateArtistThumbnails(2);

  const offline = load(hydrateFunction, {
    state,
    api: async () => { throw new Error("offline"); },
    renderLibrary: () => { renders += 1; },
  });
  await offline.hydrateArtistThumbnails(2);

  assert.equal(state.artists[0].portrait, "local");
  assert.equal(renders, 0);
});

test("artist artwork write refreshes the corresponding list row without rebuilding the library", async () => {
  let libraryRenders = 0;
  let artistRowRefreshes = 0;
  const listed = {id: "artist-1", portrait: "old", status: "unprocessed"};
  const state = {
    queuedDecision: null,
    editorMode: "artist",
    compReportVisible: false,
    compTrack: null,
    fallbackTrack: null,
    workspace: "find",
    selectedPortrait: {image: "candidate"},
    selectedBanner: null,
    radioCurrent: false,
    radioArtist: true,
    radioBanner: false,
    artist: {id: "artist-1", portrait: "old", banner: null},
    artists: [listed],
    renderedPreview: {artist: "stale"},
    artistUpscaleSources: {artist: "candidate"},
    fx: {current: {}, artist: {}, banner: {}, package: {}},
    fit: {current: {zoom: 1, x: 0, y: 0}, artist: {}, banner: {}},
    themedPackaging: false,
  };
  const context = load(writeArtworkFunction
    + between(operationsSource, "function artistPreviewSnapshot", "function artistComponentEdited"), {
    state,
    post: async (path, {components}) => {
      assert.equal(path, "/api/artwork/artist");
      assert.equal(components[0].image, "candidate");
      assert.equal(components[0].upscale, true);
      return {written: ["artist.png"]};
    },
    api: async () => ({id: "artist-1", portrait: "fresh", banner: null, status: "processed"}),
    componentPayload: (kind, image, edits) => ({kind, image, ...edits}),
    renderLibrary: () => { libraryRenders += 1; },
    refreshLibraryArtistRow: id => { assert.equal(id, "artist-1"); artistRowRefreshes += 1; },
    renderHero() {},
    renderPanes() {},
    renderReview() {},
    setStatus() {},
    enterArtistArt() {},
    enqueueComp() {},
    submitQueuedDecision() {},
  });

  await context.writeArtwork();

  assert.equal(listed.portrait, "fresh");
  assert.equal(listed.status, "processed");
  assert.equal(libraryRenders, 0);
  assert.equal(artistRowRefreshes, 1);
});

test("remote Artist thumbnails are visibility queued and critical artwork is eager", () => {
  assert.match(appSource, /const LIBRARY_THUMBNAIL_CONCURRENCY = 3/);
  assert.match(appSource, /new IntersectionObserver/);
  assert.match(appSource, /startsWith\("\/api\/artist\/thumbnail"\)/);
  assert.match(appSource, /element\.fetchPriority = "high"/);
  assert.match(appSource, /criticalImage\(source, "hero-portrait"/);
});

test("Album search and Album overview use the global single-Album contract", () => {
  assert.match(appSource, /async function loadAlbumLibraryMatches/);
  assert.match(appSource, /\/api\/albums\?view=search&q=/);
  assert.match(appSource, /"library-row album-search-result"/);
  assert.match(appSource, /button\.dataset\.albumId = String\(album\.id\)/);
  assert.match(appSource, /button\.addEventListener\("click", \(\) => chooseAlbum\(album\.id\)\)/);
  assert.doesNotMatch(appSource, /const matchesByArtist = new Map\(\)/);
  assert.match(appSource, /const presentedAlbums = honorSingleAlbum && singleAlbumOverviewActive\(\)/);
  assert.match(appSource, /const albums = albumOverview && state\.album[\s\S]*?cover: state\.album\.static_cover \|\| null/);
  assert.match(appSource, /albumOverview \? state\.album\?\.static_cover/);
  assert.match(appSource, /allAlbums\.find\(album => album\.id === state\.album\.id\)/);
});

test("accepted Artist navigation focuses the matching file-list row", () => {
  const focusSource = between(appSource, "function focusLibraryArtistRow", "function renderMediaStatusChips");
  assert.match(focusSource, /scrollIntoView\(\{block: "nearest"\}\)/);
  assert.match(focusSource, /focus\(\{preventScroll: true\}\)/);
  const chooseSource = between(appSource, "async function chooseArtist", "async function chooseAlbum");
  assert.match(chooseSource, /if \(select\) requestAnimationFrame\(\(\) => focusLibraryArtistRow\(artist\.id\)\)/);
});

test("only actual staged Albums receive transient presentation and opposing Dark Grey wins", () => {
  const state = {embedQueue: []};
  const context = load(albumCardPresentationFunctions, {state});
  for (const jobState of ["queued", "running", "waiting", "paused"]) {
    state.embedQueue = [{id: "album-1", jobState}];
    assert.equal(context.albumEmbedIsStaged("album-1"), false, `${jobState} is not staged`);
  }
  state.embedQueue = [{id: "album-1", jobState: "staged"}];
  assert.equal(context.albumEmbedIsStaged("album-1"), true);
  assert.deepEqual(JSON.parse(JSON.stringify(context.albumCardPresentation(
    {frameOverridden: false, mixedFrame: ""}, true,
  ))), {stagedIndicator: true, mixedFrame: "orange-purple"});
  assert.deepEqual(JSON.parse(JSON.stringify(context.albumCardPresentation(
    {frameOverridden: true, mixedFrame: "orange-purple"}, true,
  ))), {stagedIndicator: true, mixedFrame: ""});
  assert.deepEqual(JSON.parse(JSON.stringify(context.albumCardPresentation(
    {frameOverridden: false, mixedFrame: "green-purple"}, false,
  ))), {stagedIndicator: false, mixedFrame: "green-purple"});
  assert.match(operationsSource, /jobState: job\.state/);
  assert.match(appSource, /--staged-indicator-a", mediaPolicyColor\("orange"\)/);
  assert.match(appSource, /--staged-indicator-b", mediaPolicyColor\("purple"\)/);
  assert.match(appSource, /for \(const \[color, tip, secondary, blinking\] of cardState\.dots\)/);
  assert.match(cssSource, /@keyframes staged-blink\{50%\{color:var\(--staged-indicator-b/);
  assert.doesNotMatch(cssSource, /@keyframes staged-blink\{[^}]*#ff4b36/);
});

test("Artist file-list membership and center-card presentation stay separate", () => {
  assert.match(appSource, /state\.albumLibraryMatches[\s\S]*?\.filter\(artistFileListAlbum\)/);
  assert.match(appSource, /state\.artist\.albums[\s\S]*\.filter\(item => artistFileListAlbum\(item\)/);
  const context = load(between(appSource, "function artistFileListAlbum", "function compareAlbumTitles"), {});
  assert.equal(context.artistFileListAlbum({library_group: "fallback"}), false);
  assert.equal(context.artistFileListAlbum({library_group: "misc-curated"}), false);
  assert.equal(context.artistFileListAlbum({library_group: "misc-undefined"}), true);
  assert.match(appSource, /albumPresentationGroup\(left, artist\) - albumPresentationGroup\(right, artist\)/);
  assert.match(appSource, /parseInt\(right\.year, 10\)[\s\S]*parseInt\(left\.year, 10\)/);
  assert.match(appSource, /group === "soundtracks" \|\| album\.soundtrack/);
  assert.match(appSource, /group === "various-artists" \|\| album\.various_artists/);
  assert.match(appSource, /node\("span", "album-card-foot", \(album\.year \|\| "—"\)/);
});

test("Artist Overview shows verified embedded counts without putting counts in its header", () => {
  const controls = Object.fromEntries(
    ["overviewArtist", "albumOverviewFacts", "singleAlbumOverviewFacts"].map(id => [id, {
      textContent: "", children: [], append(...children) { this.children.push(...children); },
    }]),
  );
  const context = load(between(appSource, "function renderOverviewContext", "function renderOverviewSongsAndGenresVisibility"), {
    $: id => controls[id],
    clear: element => { element.children.length = 0; },
    document: {createTextNode: text => text},
    node: (tag, className, text) => ({
      tag, className, text, children: [], append(...children) { this.children.push(...children); },
    }),
  });
  const album = {name: "Medúlla", status: "processed", tracks: 15, embedded: 0, embedded_validation: "unknown"};
  context.renderOverviewContext("Björk", album);
  assert.equal(controls.overviewArtist.textContent, "Björk → Medúlla");
  assert.equal(controls.overviewArtist.children[0].text, " → (processed)");
  context.renderOverviewAlbumFacts(album, false);
  assert.equal(controls.albumOverviewFacts.children.at(-1).text, "Embedded count unavailable");
  album.embedded_validation = "verified";
  for (const [count, tone] of [[0, "empty"], [6, "partial"], [15, "complete"]]) {
    album.embedded = count;
    context.renderOverviewAlbumFacts(album, false);
    assert.equal(controls.albumOverviewFacts.children[1].text, "15 Tracks");
    assert.equal(controls.albumOverviewFacts.children[2].text, "/");
    assert.equal(controls.albumOverviewFacts.children.at(-1).className, `overview-embedded ${tone}`);
    assert.equal(controls.albumOverviewFacts.children.at(-1).text, `${count} Embedded`);
  }
});

test("WebGUI renders native-parity overview sections and artwork footer", () => {
  assert.match(indexSource, /id="topGenres"/);
  assert.match(indexSource, /id="topSongs"/);
  assert.match(appSource, /Artist & Featured Artists Top Genres/);
  assert.match(appSource, /node\("strong", "top-songs-heading", "Top Songs"\)/);
  assert.match(appSource, /Embedded Art \(now\):/);
  assert.match(appSource, /Track\(s\) \(" \+ trackCount \+ "\)"/);
  assert.match(appSource, /Embedded Track\(s\)/);
  assert.match(cssSource, /review-extra\.embedded-metadata-row/);
  assert.match(indexSource, /id="overviewContent"[\s\S]*id="topSongs"[\s\S]*class="overview-actions"/);
  assert.match(cssSource, /overview-content>\.overview-actions/);
  assert.match(cssSource, /overview-actions #compReportButton/);
  assert.match(cssSource, /review-actions \.action-orange/);
  assert.match(appSource, /function renderCompReportButtonState\(\)/);
  assert.match(appSource, /state\.libraryMode === "artists" && !!state\.artist/);
  assert.match(appSource, /selectFallbackTrack\(item\.key, state\.fallbackPreviewMode, !state\.fallbackPreviewMode\)/);
  assert.match(appSource, /selectArtistCompTrack\(id, track\.key, !state\.compPreviewMode\)/);
  assert.match(appSource, /node\("div", "musicbrainz-release-actions"\)/);
  assert.match(appSource, /"STOP PROCESS"/);
});

test("released V/A OST albums retain EMBED Album and have no automatic COMP report", () => {
  const report = {hidden: false};
  const context = load(renderArtistCompReportFunction, {
    $: () => report, state: {editorMode: "album", libraryMode: "albums", compReportVisible: true,
      compGroups: [{id: "prior", name: "Previous Artist COMP", tracks: [{file: "01.flac"}]}]},
  });
  context.renderArtistCompReport();
  assert.equal(report.hidden, true);
  assert.match(appSource, /albumOverview \? "EMBED Album"/);
  assert.doesNotMatch(appSource, /renderIndexedAlbumCompReport/);
});

test("V/A OST and Fallback file list use natural album and track numbers", () => {
  const context = load("", {});
  const albums = ["100% Pure Dance", "90s HITS", "100 R&B Classics", "18 Screamers"];
  assert.deepEqual(albums.sort(context.compareMediaNames),
    ["18 Screamers", "90s HITS", "100 R&B Classics", "100% Pure Dance"]);
  const files = ["1-100 Track", "1-11 Track", "1-02 Track", "1-10 Track"];
  assert.deepEqual(files.sort(context.compareMediaNames),
    ["1-02 Track", "1-10 Track", "1-11 Track", "1-100 Track"]);
});

test("the COMP pending filter includes tracks with and without embedded artwork", () => {
  let focused = false;
  const report = {
    children: [], append(...items) { this.children.push(...items); },
    querySelector(selector) {
      return this.children.find(item => item.className.includes(selector.slice(1)));
    }
  };
  const context = load(renderArtistCompReportFunction, {
    node: (tag, className, text) => ({
      tag, className, text, dataset: {}, colors: new Map(), children: [], classes: new Set(),
      get style() { return {setProperty: (key, value) => this.colors.set(key, value)}; },
      get classList() { return {add: name => this.classes.add(name), contains: name => this.className.split(" ").includes(name)}; },
      append(...items) { this.children.push(...items); },
      setAttribute(key, value) { this[key] = value; }, getAttribute(key) { return this[key]; },
      addEventListener(key, callback) { this[key] = callback; },
      focus() { focused = true; },
    }),
    compReportTrackIsOverridden: track => Boolean(track.opposing),
  });
  const pendingFile = "1-100 Pending.mp3";
  const local = Array.from({length: 99}, (_, index) => ({file: (index + 1) + ".mp3", status: "green"}));
  for (const opposing of [0, 94]) {
    report.children.length = 0;
    const tracks = [...local.map((track, index) => ({...track, opposing: index < opposing})),
      {file: pendingFile, status: "blue", artwork_present: false}];
    tracks[98] = {...tracks[98], status: "blue", artwork_present: true};
    const {green, pending, overridden} = context.compTrackStatusCounts(tracks);
    assert.deepEqual([green, pending, overridden], [98 - opposing, 2, opposing]);
    context.state.server.media_classification.enabled.comp_cover_present = false;
    const render = () => {
      report.children.length = 0;
      report.append(context.compPendingCount(report, pending, render));
      context.appendCompReportGroups(report, [{id: "comp", name: "Billboard", tracks}], {
        isCollapsed: () => false, toggle() {}, activate() {},
      });
    };
    render();
    const pendingRows = report.children.filter(item => item.classes.has("pending"));
    assert.deepEqual(pendingRows.map(row => row.children[1].text), [pendingFile, "99.mp3"]);
    assert.match(pendingRows[0].children[2].text, /pending artwork/i);
    assert.match(pendingRows[1].children[2].text, /pending completion/i);
    assert.ok(pendingRows.every(row => row.colors.get("--comp-track-name-color") === "#FB46EC"));
    const complete = report.children.find(item => item.classes.has("complete"));
    assert.notEqual(pendingRows[0].colors.get("--comp-track-name-color"), complete.colors.get("--comp-track-name-color"));
    assert.equal(report.querySelector(".comp-pending-count").text, "Pending completion: 2");
    report.querySelector(".comp-pending-count").click();
    assert.equal(focused, true);
    assert.equal(report.querySelector(".comp-pending-count").getAttribute("aria-pressed"), "true");
    assert.equal(report.querySelector(".comp-pending-count").text, "Pending completion: 2 · Show all tracks");
    assert.deepEqual(report.children.filter(item => item.className === "fallback-track")
      .map(item => item.children[1].text), [pendingFile, "99.mp3"]);
    report.querySelector(".comp-pending-count").click();
    assert.equal(report.children.filter(item => item.className === "fallback-track").length, 100);
  }
});

test("Fallback file-list tracks use the same COMP status palette as report tracks", () => {
  const context = load(compTrackStatusFunction, {});
  assert.equal(context.compTrackStatusClass({status: "green"}), "complete");
  assert.equal(context.compTrackStatusClass({status: "blue"}), "checking");
  assert.equal(context.compTrackStatusClass({status: "blue", artwork_present: true}), "pending");
  assert.equal(context.compTrackStatusClass({status: "blue", artwork_present: false}), "pending");
  assert.equal(context.compTrackStatusClass({status: "purple"}), "purple");
  assert.equal(context.compTrackStatusClass({status: "checking"}), "checking");
  assert.equal(context.compTrackStatusClass({status: "check-error"}), "error");
  assert.match(appSource, /applyCompTrackPalette\(row, track\)/);
  assert.match(appSource, /renderLibrary\(\); renderHero\(\);/);
  assert.match(cssSource, /\.fallback-library-track \.fallback-library-file.*color:var\(--comp-track-name-color\)/);
  assert.doesNotMatch(cssSource, /\.fallback-library-track\{[^}]*color:var\(--green\)!important/);
});

test("Artist filtering survives overview selection and rerender", () => {
  assert.match(appSource, /artistMetadataRequest: 0, artistQuery: ""/);
  assert.match(appSource, /scheduleLibrarySearch\("artist", event\.target\.value\)/);
  assert.match(appSource, /state\.artistQuery = value/);
  const chooseArtistSource = between(appSource, "async function chooseArtist", "async function chooseAlbum");
  assert.doesNotMatch(chooseArtistSource, /artistSearch[^\n]*value\s*=\s*""/);
});

test("About and Help use the native information contract and repository guide", () => {
  assert.match(appSource, /Cross-platform media artwork and library tooling/);
  assert.match(appSource, /Python · FastAPI · PostgreSQL/);
  assert.match(appSource, /Check for Updates/);
  assert.match(appSource, /Microsoft Store ↗/);
  assert.match(appSource, /docs\/browser-workspace-guide\.md/);
  const helpSource = between(appSource, "\$(\"helpButton\")", "\$(\"closeDialog\")");
  assert.match(helpSource, /window\.open/);
  assert.doesNotMatch(helpSource, /showDialog/);
});

test("Artist enhancement rerenders restart from the explicit source", () => {
  assert.match(operationsSource, /previewController\?\.abort\(\)/);
  assert.match(operationsSource, /artistPreviewSignature/);
  assert.match(operationsSource, /restoreArtistPreviewSource\(selector,component\.source\)/);
  assert.match(operationsSource, /Promise\.all\(dirty\.map/);
  assert.match(operationsSource, /generation!==previewGeneration \|\| signature!==artistPreviewSignature/);
  assert.match(cssSource, /package-banner,.selected-package img\.banner-art\{object-fit:contain/);
});

test("an Artist filter edit keeps the fitted banner until the new image is decoded", async () => {
  const fitted = {image: "/fitted", width: 3840, height: 1646};
  const banner = {src: fitted.image, style: {}, getAttribute: () => banner.src};
  const state = {
    editorMode: "artist", radioArtist: true, radioBanner: true, themedPackaging: true,
    artist: {banner: "/original"}, artistUpscaleSources: {}, renderedPreview: {},
    fx: {package: {}}, fit: {banner: {zoom: 1, x: 0, y: 0}}, server: {authenticated: true},
  };
  let timer, decoded, startDecode;
  const decoding = new Promise(resolve => { startDecode = resolve; });
  const scheduler = between(operationsSource, "const quickPreview=applyPreviewEffects",
    '  artistPreviewSignature="";\n  cancelArtworkPreviewRender();\n  const generation=previewGeneration;\n  quickPreview();') + "\n};";
  const context = load(scheduler, {
    state, AbortController,
    activeCompPrepared: () => null,
    document: {querySelector: selector => selector.includes("banner") ? banner : null},
    applyPreviewEffects: () => { banner.style.transform = "scale(1.2)"; },
    clearTimeout() {}, setTimeout: run => { timer = run; },
    componentPayload: (kind, image, edits) => ({kind, image, ...edits}),
    async post(path, payload) {
      assert.equal(path, "/api/preview/render");
      assert.equal(payload.image, "/original");
      assert.equal(payload.package_adjustments.Contrast, 20);
      return {...fitted, image: "/filtered"};
    },
    criticalImage: () => ({decode: () => new Promise(resolve => { decoded = resolve; startDecode(); })}),
    renderPanes() {}, renderReview() { banner.src = state.renderedPreview.banner.image; },
    setErrorStatus: error => { throw error; },
  });
  const component = context.artistPreviewSnapshot().components.find(part => part.kind === "banner");
  state.renderedPreview.banner = {
    ...fitted, fitKey: context.artistPreviewFitKey(component), renderKey: JSON.stringify(component),
  };

  state.fx.package.Contrast = 20;
  context.applyPreviewEffects();
  const update = timer();
  await Promise.race([decoding, update]);

  assert.equal(banner.src, "/fitted");
  assert.equal(banner.style.transform, "none");
  assert.equal(state.renderedPreview.banner.image, "/fitted");
  decoded();
  await update;
  assert.equal(banner.src, "/filtered");
  assert.equal(state.renderedPreview.banner.width, 3840);
});

test("selecting a different Artist Art candidate clears its prior crop", () => {
  const source = between(appSource, "function selectCandidate", "function packageFrame");
  assert.match(source, /state\.fx\.banner = \{\}; state\.fit\.banner = \{zoom: 1, x: 0, y: 0\}/);
  assert.match(source, /state\.fx\.artist = \{\}; state\.fit\.artist = \{zoom: 1, x: 0, y: 0\}/);
});

test("Candidate filters stay locked across different Album inventories", () => {
  const candidateFunctions = sourceKeyFunction + "\n" + between(
    appSource,
    "function candidateKind",
    "function candidateSelectionKey",
  ) + "\n" + between(
    appSource,
    "const CANDIDATE_TYPES",
    "function candidateRange",
  ) + "\n" + between(
    appSource,
    "function candidateRange",
    "function activeFxTarget",
  );
  const state = {
    editorMode: "album",
    activeSource: "local",
    artworkRange: {min: 1200, ideal: 1800, max: 2400, ladder: 3600},
    candidateFilters: new Map([["range:BelowMinimum", "disregarded"], ["policy:Acceptable", "disregarded"]]),
    candidateFilterLocked: true,
    candidates: [],
  };
  const context = load(candidateFunctions, {state});
  const webp = {name: "cover.webp", source: "Album folder", kind: "cover", width: 1080, height: 1080};
  const ideal = {name: "cover.jpg", source: "Album folder", kind: "cover", width: 1800, height: 1800};
  const locked = [...state.candidateFilters];
  for (const candidate of [ideal, webp]) {
    state.candidates = [candidate];
    context.resetCandidateFilters();
    assert.deepEqual([...state.candidateFilters], locked);
    assert.equal(state.activeSource, "local");
    assert.equal(context.candidateVisible(candidate), false);
  }
  state.candidateFilterLocked = false;
  context.resetCandidateFilters();
  assert.equal(state.candidateFilters.get("range:BelowMinimum"), "included");
  assert.equal(context.candidateVisible(webp), true);
  assert.equal(state.artworkRange.min, 1200);
  assert.match(appSource, /Animated WebP/);
});

test("Artist Art pages expand each role independently and a grouped source can be selected", () => {
  const state = {
    candidateFilterLocked: true, candidateFilters: new Map([["source:deezer", "disregarded"]]),
    quickCandidateSource: "", activeSource: "",
  };
  const context = load(sourceKeyFunction + "\n"
    + between(appSource, "function candidateVisible", "function activeFxTarget") + "\n"
    + between(appSource, "function artistArtCandidatePage", "function renderCandidateResultControls"), {
    state,
    candidateMatches: (candidate, _dimension, source) => candidate.source.toLowerCase() === source,
    renderSources() {}, renderCandidates() {},
  });
  const images = (source, kind, count) => Array.from({length: count}, (_, index) => ({source, kind, index}));
  const portraits = images("Fanart", "artist", 12);
  const banners = images("Fanart", "banner", 23);
  const iTunes = images("iTunes", "artist", 2);
  const local = {source: "Local Files", kind: "banner"};
  banners[0].other_sources = ["iTunes"];
  const results = [local, ...portraits, ...banners, ...iTunes];
  const page = {remote: new Set(results.slice(1)), limits: {artist: 10, banner: 10}, pages: {artist: 1, banner: 1}};
  const visible = () => context.artistArtCandidatePage(results.filter(context.candidateVisible), page, state.quickCandidateSource);
  assert.equal(visible().visible.length, 23);
  assert.deepEqual([...visible().more], ["artist", "banner"]);
  page.pages.banner++;
  assert.equal(visible().visible.length, 33);
  assert.ok(visible().more.has("artist"));
  page.pages.banner++;
  assert.ok(visible().visible.includes(banners[22]));
  assert.ok(!visible().visible.includes(portraits[11]));
  context.chooseQuickCandidateSource("itunes");
  assert.deepEqual(Array.from(visible().visible), [banners[0], ...iTunes]);
  assert.equal(state.candidateFilters.get("source:deezer"), "disregarded");
  context.chooseQuickCandidateSource("");
  assert.ok(visible().visible.includes(local));
});

test("the workspace status remains visible through completion, activity and error", () => {
  const source = between(appSource, "function setStatus", "function setErrorStatus");
  const elements = {status: {hidden: false, dataset: {}, classList: {toggle() {}}}, statusText: {textContent: ""},
    settingsStatusPreview: {dataset: {}}, dialogActivity: {dataset: {}}};
  const state = {statusRevision: 0, statusType: "ready", statusBar: {intensity: "Full", position: "Top", size: "Small"}};
  const context = load(source, {
    state,
    $: id => elements[id],
    setTimeout: () => assert.fail("Status should never schedule dismissal"),
  });
  context.setStatus("Cover written");
  assert.equal(elements.status.hidden, false);
  assert.equal(elements.statusText.textContent, "Cover written");
  context.setStatus("Writing cover", "busy");
  assert.equal(elements.status.hidden, false);
  context.setStatus("Write failed", "error");
  assert.equal(elements.status.hidden, false);
  assert.equal(elements.statusText.textContent, "Write failed");
  const draft = {intensity: "Off", position: "Middle", size: "Large"};
  context.applyStatusBarPreferences(draft, true);
  for (const id of ["status", "settingsStatusPreview", "dialogActivity"])
    assert.deepEqual(elements[id].dataset, {intensity: "off", position: "middle", size: "large"});
  assert.equal(state.statusBar.intensity, "Full");
  context.applyStatusBarPreferences();
  assert.equal(elements.status.dataset.intensity, "full");
});

test("workspace activity preserves the staged result while advancing the next Album and COMP track", async () => {
  const elements = Object.fromEntries([
    "status", "statusText", "processingPhase", "processingDetail", "processingCount",
    "processingOutcomeLabel", "processingOutcome",
  ].map(id => [id, {textContent: "", dataset: {}}]));
  const attributes = new Map();
  const control = {textContent: "EMBED Batch", matches: () => false,
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: name => attributes.delete(name)};
  const job = {id: "travis-album-batch", kind: "scan", state: "running",
    progress: {completed: 1, total: 3, message: "Searching artwork sources · The Restless Kind"}};
  const state = {jobs: [job], queueControls: {}};
  let decision = null, release;
  const context = load(processingStatusFunctions, {
    state, $: id => elements[id], document: {querySelectorAll: () => [control]},
    activeIndexJob: () => null, activeArtworkDecision: () => decision,
  });
  context.setProcessingOutcome("Staged", "Down the Road I Go", "staged");
  assert.equal(elements.processingPhase.textContent, "In process");
  assert.equal(elements.processingDetail.textContent, job.progress.message);
  assert.equal(elements.processingCount.textContent, "1/3 Albums");
  assert.equal(elements.processingOutcome.textContent, "Down the Road I Go");
  assert.equal(attributes.get("aria-disabled"), "true");
  job.state = "waiting";
  job.progress.prompt = {nonce: "next-album", label: "Choose album artwork", context: {album: "The Restless Kind"}};
  context.renderProcessingStatus();
  assert.equal(elements.processingPhase.textContent, "Review waiting");
  state.reviewJobId = job.id;
  context.renderProcessingStatus();
  assert.equal(elements.processingDetail.textContent, "Loading the current review…");
  decision = {jobId: job.id, nonce: job.progress.prompt.nonce};
  context.renderProcessingStatus();
  assert.equal(elements.processingPhase.textContent, "Your turn");
  assert.equal(attributes.has("aria-disabled"), false);
  let submitted = 0;
  const action = () => { submitted++; return new Promise(resolve => { release = resolve; }); };
  const first = context.runProcessingCommand("Staging The Restless Kind…", action);
  await context.runProcessingCommand("Staging The Restless Kind…", action);
  assert.equal(submitted, 1);
  assert.equal(elements.processingPhase.textContent, "In process");
  job.decision = {nonce: decision.nonce};
  release();
  await first;
  assert.equal(elements.processingDetail.textContent, "Applying the current decision…");
  assert.equal(attributes.get("aria-disabled"), "true");
  state.jobs = [{id: "travis-comp", kind: "comp", state: "running",
    progress: {completed: 0, total: 1, message: "Verifying COMP artwork · It's a Great Day to Be Alive"}}];
  elements.statusText.textContent = "Find & Match Artwork ready";
  context.renderProcessingStatus();
  assert.match(elements.processingDetail.textContent, /^Verifying COMP artwork/);
  assert.equal(elements.processingCount.textContent, "0/1 tracks");
  assert.equal(elements.processingOutcome.textContent, "Down the Road I Go");
  const dialogResult = {textContent: "WebGUI library changes applied"};
  elements.dialogBody = {querySelector: () => dialogResult};
  elements.dialogActivity = {dataset: {}, children: [{}, {}, {}]};
  elements.statusText.textContent = dialogResult.textContent;
  context.renderProcessingStatus();
  assert.equal(elements.dialogActivity.children[1].textContent, "");
  assert.match(elements.dialogActivity.children[0].textContent, /Verifying COMP artwork/);
  elements.statusText.textContent = "Settings saved";
  context.renderProcessingStatus();
  assert.equal(elements.dialogActivity.children[1].textContent, "Settings saved");
});

test("WebGUI status sizing keeps its progress indicator settings and artwork footer is blue", () => {
  assert.match(cssSource, /#status\[data-size=large\]\)\{--status-font-size:17px/);
  assert.match(cssSource, /\.activity-status\[data-position=middle\] \.status-rail\{order:2\}/);
  assert.doesNotMatch(cssSource, /\[data-intensity=off\][^{]*(?:\.status-progress|\.status-rail)\{display:none/);
  assert.match(cssSource, /\.embedded-ribbon\{[^}]*background:#071d3ee8;color:#72d8ff;border:1px solid #286fa0/);
  assert.match(cssSource, /html\[data-theme=light\] \.brand\{background:transparent/);
  assert.match(cssSource, /html\[data-theme=light\]\{[^}]*--text:#18252d;--muted:#52616a/);
  assert.match(cssSource, /\.header-actions\{display:flex;align-items:center;justify-self:end;margin-left:auto/);
});

test("Artist Overview actions use a stable non-sticky footer row", () => {
  assert.match(cssSource, /\.overview-content\{[^}]*display:grid;grid-template-rows:auto auto auto minmax\(min-content,1fr\) auto;[^}]*min-height:100%/);
  assert.match(cssSource, /\.overview-content>\.overview-actions\{[^}]*align-self:end/);
  assert.match(cssSource, /\.overview-section>\.hero\{[^}]*overflow-y:auto;overflow-x:hidden/);
  assert.doesNotMatch(cssSource, /\.overview-content\{[^}]*overflow:auto/);
  assert.doesNotMatch(cssSource, /\.overview-content>\.overview-actions\{[^}]*position:sticky/);
  assert.match(appSource, /SCROLL_SURFACES = \["artistList", "hero", "albumGrid", "findView"\]/);
  assert.match(appSource, /resetOverviewScroll = changed && name === "find"/);
  assert.match(appSource, /scrollPositions\.delete\(scrollSurfaceKeys\.get\("hero"\)\)/);
  assert.match(appSource, /restoringScroll\.add\("hero"\)[\s\S]*renderWorkspace\(\)/);
  assert.match(appSource, /hero\.scrollTop = 0/);
});

const displaySource = readFileSync(new URL("../static/display.js", import.meta.url), "utf8");
function displayPolicy(storage) {
  const context = vm.createContext({localStorage: storage});
  return vm.runInContext(
    between(appSource, "function clamp(", "function setDockSize(")
    + between(displaySource, "const key =", "const root = document.documentElement")
    + "\n({read, detect, prefs, persist, key})", context);
}

test("display detection respects tablet touch alongside a trackpad and desktop resizing", () => {
  const {detect} = displayPolicy();
  for (const fine of [true, false]) {
    const device = {fine, hover: fine, coarse: !fine, touch: 5, dpr: 2};
    assert.equal(detect({...device, width: 1366, height: 1024}), "ipad13");
    assert.equal(detect({...device, width: 1194, height: 834}), "ipad11");
    assert.equal(detect({...device, width: 932, height: 430}), "phone");
    assert.equal(detect({...device, width: 480, height: 1000}), "phone");
  }
  const mouse = {hover: true, fine: true, touch: 0, dpr: 2};
  assert.equal(detect({...mouse, width: 1366, height: 1024}), "desktop");
  assert.equal(detect({...mouse, width: 3440, height: 1440}), "desktop");
  assert.equal(detect({...mouse, width: 820, height: 900}), "ipad11");
});

test("display records whitelist layout values and recover from denied storage", () => {
  const {read, prefs, persist} = displayPolicy();
  assert.equal(prefs.profile, "auto");
  assert.doesNotThrow(() => persist());
  const loaded = read({profile: "__proto__", layouts: {
    phone: {density: "compact", orientation: "unknown", candidates: Infinity},
    ipad13: {library: 320, review: -5, density: "comfortable"},
  }});
  assert.equal(loaded.profile, "auto");
  assert.equal(loaded.layouts.phone.density, "compact");
  assert.equal(loaded.layouts.phone.orientation, "auto");
  assert.equal(loaded.layouts.phone.candidates, undefined);
  assert.equal(loaded.layouts.ipad13.library, 320);
  assert.equal(loaded.layouts.ipad13.review, 160);
  assert.equal(loaded.layouts.desktop.density, "adaptive");
});

test("display apply, forget and reset leave desktop, theme and other browser records alone", () => {
  const desktop = "splined.browser-preview.layout", theme = "splined.browser-preview.theme";
  const old = new Map([[desktop, '{"library":288}'], [theme, "light"], ["unrelated", "unchanged"]]);
  const store = new Map(old);
  const {key, prefs, persist} = displayPolicy({
    getItem: k => store.get(k), setItem: (k, value) => store.set(k, value), removeItem: k => store.delete(k),
  });
  prefs.profile = "phone";
  prefs.layouts.phone.orientation = "landscape";
  persist();
  assert.equal(JSON.parse(store.get(key)).layouts.phone.orientation, "landscape");
  prefs.remember = false;
  persist();
  assert.deepEqual(store, old);
  prefs.remember = true;
  persist();
  persist(true);
  assert.deepEqual(store, old);
});
