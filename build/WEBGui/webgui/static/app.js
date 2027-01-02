"use strict";

const $ = id => document.getElementById(id);
const ENHANCEMENT_VALUE_FIELDS = [
  ["Picture", "output.upscale_picture_percent", 2, -20, 20, "%"],
  ["Sharpen", "output.upscale_sharpen_percent", 4, -20, 20, "%"],
  ["Softness", "output.upscale_softness_percent", 0, -20, 20, "%"],
  ["Contrast", "output.upscale_contrast_percent", 10, -20, 20, "%"],
  ["Exposure", "output.upscale_exposure_percent", -5, -20, 20, "%"],
  ["Brightness", "output.upscale_brightness_percent", -1, -20, 20, "%"],
  ["Gamma", "output.upscale_gamma_percent", -6, -20, 20, "%"],
  ["Color", "output.upscale_color_temperature", 0, -100, 100, ""],
  ["Hue", "output.upscale_hue_degrees", 0, -180, 180, "°"],
  ["Darkness", "output.upscale_darkness_percent", 0, 0, 100, "%"],
  ["Tint", "output.upscale_tint_percent", 0, -100, 100, "%"],
];
const GRAPHICAL_ENHANCEMENT_DEFAULTS = {
  banner_sync_frame_letters: false,
  banner_random_harmony: false,
  wheel_hue_shift_degrees: 0,
  wheel_brightness_percent: 100,
  banner_styles: {
    compiled: {name: "COMPILED", background: "#3478FF", frame: "#D9AD43", letters: "#D9AD43"},
    featuring: {name: "FEATURING", background: "#B8875D", frame: "#008B8B", letters: "#008B8B"},
    soundtrack: {name: "SOUNDTRACK", background: "#4B0082", frame: "#B49B00", letters: "#B49B00"},
    various: {name: "VARIOUS", background: "#654321", frame: "#32DDA0", letters: "#32DDA0"},
    artist: {name: "ARTIST", background: "#006B3C", frame: "#D9AD43", letters: "#D9AD43"},
  },
  frame_styles: {
    complete: {name: "Complete", color: "#32DDA0"},
    in_process: {name: "In Process", color: "#EFA54E"},
    thumbnail: {name: "Thumbnail Check", color: "#7C4DFF"},
  },
  adjustment_presets: [
    {name: "Default", values: [2, 4, 0, 10, -5, -1, -6, 0, 0, 0, 0], tint_color: "#FFB36B", saved: true},
    {name: "Custom A", values: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], tint_color: "#FFB36B", saved: false},
    {name: "Custom B", values: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], tint_color: "#FFB36B", saved: false},
    {name: "Custom C", values: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], tint_color: "#FFB36B", saved: false},
    {name: "Custom D", values: [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], tint_color: "#FFB36B", saved: false},
  ],
};
const BANNER_NAME_MAX_CHARS = 12;
function cloneGraphicalEnhancement(value) {
  return JSON.parse(JSON.stringify(value));
}
function normalizeGraphicalEnhancement(value = {}) {
  const result = cloneGraphicalEnhancement(GRAPHICAL_ENHANCEMENT_DEFAULTS);
  for (const key of ["banner_sync_frame_letters", "banner_random_harmony", "wheel_hue_shift_degrees", "wheel_brightness_percent"])
    if (value[key] !== undefined) result[key] = value[key];
  for (const [key, baseline] of Object.entries(result.banner_styles)) {
    Object.assign(baseline, value.banner_styles?.[key] || {});
    const name = normalizeBannerName(baseline.name);
    baseline.name = name.trim() ? name : GRAPHICAL_ENHANCEMENT_DEFAULTS.banner_styles[key].name;
  }
  for (const [key, baseline] of Object.entries(result.frame_styles)) Object.assign(baseline, value.frame_styles?.[key] || {});
  if (Array.isArray(value.adjustment_presets)) value.adjustment_presets.slice(0, 5).forEach((preset, index) => Object.assign(result.adjustment_presets[index], preset));
  result.wheel_hue_shift_degrees = Math.max(0, Math.min(359, Number(result.wheel_hue_shift_degrees) || 0));
  result.wheel_brightness_percent = Math.max(30, Math.min(170, Number(result.wheel_brightness_percent) || 100));
  return result;
}
function normalizeBannerName(value) {
  return Array.from(String(value ?? "").toUpperCase()).slice(0, BANNER_NAME_MAX_CHARS).join("");
}
const state = {
  artists: [], artistTotal: null, albumsIndex: [], artist: null, artistMetadata: null, album: null,
  biographyArtistId: null, biographyExpanded: false, biographyText: "",
  libraryMode: "artists", libraryCategory: "", editorMode: "artist", workspace: "find",
  libraryAlbumQueries: {artists: "", albums: "", fallback: ""},
  candidates: [], selectedPortrait: null, selectedBanner: null, selectedCover: null, reviewCleared: false,
  artistArtSearch: null, artistArtWritePending: false,
  upscalePreview: null, renderedPreview: {}, artistUpscaleSources: {}, compThumbnailPreview: null, pendingCompWrite: null,
  fallbackTracks: [], fallbackTrack: null, fallbackPreviewOnly: false, fallbackRun: false, fallbackTrackRequest: 0, fallbackStatusRequest: 0,
  compFilter: "allTracks",
  fallbackPreviewMode: false, fallbackReportExpanded: true, fallbackHelpExpanded: false,
  compAlbums: [], compGroups: [], compReportVisible: false, compReportLoading: false, compPreviewMode: false, compCollapsed: new Set(),
  compPreferredAlbum: null, compReleaseReview: null,
  albumEditionTarget: null, albumArtworkPreference: null,
  compTrack: null, compTrackRequest: 0, compStatusRequest: 0, compReportRequest: 0, compRunIndex: -1,
  verifiedCompTracks: new Map(),
  fallbackAlbumNameEvidence: new Map(),
  compRepairEnabled: false, compBusy: false,
  activeSource: "", radioCurrent: true, radioArtist: false, radioBanner: false, themedPackaging: false,
  quickCandidateSource: null, artistArtPage: null, artistArtSource: "",
  mediaExcludedStates: new Set(),
  mediaSelected: new Set(), artistBatchDefaultId: null, fallbackTrackSelection: null, candidateFilters: new Map(), mediaFilterLocked: false, candidateFilterLocked: false,
  sourceDiagnostics: [],
  fx: {artist: {}, banner: {}, album: {}, comp: {}, current: {}, package: {}}, fit: {artist: {zoom: 1, x: 0, y: 0}, banner: {zoom: 1, x: 0, y: 0}},
  theme: "default", compare: new Set(), graphicalEnhancement: normalizeGraphicalEnhancement(),
  artworkRange: {min: 1200, ideal: 1800, max: 2400, ladder: 3600},
  embedQueue: [], queueControls: {pause_after_album: false, pause_all_albums: false}, queuedDecision: null, queuedDecisionPending: false, reviewJobState: "", listRequest: 0, selectionRequest: 0, pendingArtistSelection: null, pendingAlbumSelection: null, searchRequest: 0,
  jobs: [], launchActive: false, launchStopping: false, launchAbort: null,
  activeCompLaunch: "", writePending: false,
  pendingMusicBrainzExisting: null,
  albumSearchActive: false, albumSearchAlbumId: "", albumSearchCandidates: [], albumSearchChoice: null,
  albumLibraryMatches: [], albumLibraryRequest: 0, albumLibraryLoading: false,
  sourceOrder: [],
  sourcePolicies: {}, artistSourceEnabled: [],
  sourceCounts: {artist: {}, cover: {}},
  libraryLoading: false, libraryReady: false, artistMetadataRequest: 0, artistQuery: "", artistLetter: "",
  artistProjectionRetry: 0,
  activeActionId: "", artistInfoExpanded: false, overviewSongsAndGenresVisible: true,
  statusRevision: 0, statusType: "ready", statusMessage: "",
  workspaceNotice: null, processingOutcome: null, showLastResult: false,
  statusBar: {intensity: "Full", position: "Top", size: "Small"},
  indexStatus: null, indexJobId: null, indexActionPending: "", indexStatusRevision: null, submittedIndexJobId: null, publishedIndexJobId: null,
  mediaStatePolicy: null,
};
let artworkPresetSave = Promise.resolve();
let savedArtworkPreset = -1;
function applyGraphicalEnhancement(value) {
  state.graphicalEnhancement = normalizeGraphicalEnhancement(value);
  savedArtworkPreset = activePresetIndex();
  const root = document.documentElement, frames = state.graphicalEnhancement.frame_styles;
  root.style.setProperty("--album-frame-complete", frames.complete.color);
  root.style.setProperty("--album-frame-progress", frames.in_process.color);
  root.style.setProperty("--album-frame-thumbnail", frames.thumbnail.color);
}
function albumBannerStyle(kind) {
  const key = kind === "featuring" ? "featured_on" : kind;
  return activeMediaClassification().banners?.[key]
    || state.graphicalEnhancement.banner_styles[kind] || state.graphicalEnhancement.banner_styles.artist;
}
const scrollPositions = new Map(), scrollSurfaceKeys = new Map(), restoringScroll = new Set();
const SCROLL_SURFACES = ["artistList", "hero", "albumGrid", "findView"];
function rememberScroll(id) {
  const element = $(id), key = scrollSurfaceKeys.get(id);
  // The Library stays mounted across workspace changes and can receive
  // touch scrolling even while a prior refresh is waiting for paint.
  if (!key || (id !== "artistList" && restoringScroll.has(id)) || !element.getClientRects().length) return;
  scrollPositions.set(key, {top: element.scrollTop, left: element.scrollLeft});
}
function restoreScroll(ids) {
  const keys = ids.map(id => scrollSurfaceKeys.get(id));
  const applied = new Map();
  const restore = () => ids.forEach((id, index) => {
    if (scrollSurfaceKeys.get(id) !== keys[index]) return;
    const element = $(id), saved = scrollPositions.get(keys[index]);
    if (!saved || !element.getClientRects().length) return;
    // A scroll or keyboard move between render and paint takes precedence
    // over the deferred layout retry.
    const last = applied.get(id);
    if (last && (element.scrollTop !== last.top || element.scrollLeft !== last.left)) {
      scrollPositions.set(keys[index], {top:element.scrollTop, left:element.scrollLeft});
      return;
    }
    element.scrollTop = saved.top; element.scrollLeft = saved.left;
    applied.set(id, {top:element.scrollTop, left:element.scrollLeft});
  });
  ids.forEach(id => restoringScroll.add(id));
  restore();
  requestAnimationFrame(() => {
    restore();
    requestAnimationFrame(() => ids.forEach((id, index) => {
      if (scrollSurfaceKeys.get(id) === keys[index]) restoringScroll.delete(id);
    }));
  });
}
function renderWithScrollMemory(ids, context, render) {
  for (const id of ids) {
    rememberScroll(id);
    const key = context ? id + ":" + context : "";
    scrollSurfaceKeys.set(id, key);
    if (key && !scrollPositions.has(key)) scrollPositions.set(key, {top: 0, left: 0, expanded: false});
  }
  try { render(); } finally { restoreScroll(ids); }
}
const SOURCES = [
  ["Samples", "", "⊘"], ["Local Files", "local", "local"],
  ["iTunes", "itunes", "itunes"], ["Fanart.tv", "fanart", "fanart"],
  ["Amazon", "amazon", "amazon"], ["Cover Art Archive", "coverartarchive", "coverart"],
  ["MusicBrainz", "musicbrainz", "musicbrainz"], ["Discogs", "discogs", "discogs"],
  ["Last.fm", "lastfm", "lastfm"], ["Navidrome", "navidrome", "navidrome"],
  ["Deezer", "deezer", "deezer"],
];

function setStatus(message, type = "ready", outcome = null) {
  if (type === "busy" && state.statusType === type && state.statusMessage === message)
    return state.statusRevision;
  state.statusRevision = Number(state.statusRevision || 0) + 1;
  state.statusType = type;
  state.statusMessage = message;
  const revision = state.statusRevision;
  // Progress can change every poll. Keep the editor's latest notice across
  // those updates and across the final result of an operation.
  if (outcome) {
    state.processingOutcome = outcome;
    state.showLastResult = true;
  } else if (type !== "busy") {
    state.showLastResult = message === state.processingOutcome?.[1];
    if (!state.showLastResult) state.workspaceNotice = {message, type};
  }
  if (typeof renderProcessingStatus === "function") renderProcessingStatus();
  return revision;
}
function normalizeStatusBar(value = {}) {
  const intensity = ["Aggressive", "Full", "Mild", "Off"].includes(value.intensity) ? value.intensity : "Full";
  const position = ["Top", "Middle", "Bottom"].includes(value.position) ? value.position : "Top";
  const size = ["Small", "Medium", "Large"].includes(value.size) ? value.size : "Small";
  return {intensity, position, size};
}
function applyStatusBarPreferences(value = state.statusBar, preview = false) {
  const settings = normalizeStatusBar(value);
  if (!preview) state.statusBar = settings;
  for (const id of ["status", "dialogActivity", "settingsStatusPreview"]) {
    const bar = $(id);
    if (!bar) continue;
    for (const [key, selected] of Object.entries(settings)) bar.dataset[key] = selected.toLowerCase();
  }
  if (typeof renderProcessingStatus === "function") renderProcessingStatus();
}
function setErrorStatus(error) {
  const requestRevision = Number(error?.statusRevision);
  const superseded = Number.isFinite(requestRevision)
    && Number(state.statusRevision || 0) > requestRevision
    && state.statusType === "ready";
  if (superseded) {
    auditEvent("late-api-error-suppressed", error.endpoint || "request", {
      severity: "warning", trace_id: error.traceId || "", request_status: "superseded",
      error: error.message, details: {request_status_revision: requestRevision,
        current_status_revision: Number(state.statusRevision || 0)},
    });
    return false;
  }
  setStatus(error?.message || "Request failed", "error");
  return true;
}
async function api(path, options) {
  const statusRevision = Number(state.statusRevision || 0);
  options = {...options, headers: {...options?.headers}};
  if (options.method && options.method !== 'GET' && state.csrf) options.headers['X-SPLINED-CSRF'] = state.csrf;
  const trace = typeof crypto !== "undefined" && crypto.randomUUID ? crypto.randomUUID() : Math.random().toString(16).slice(2);
  options.headers['X-SPLINED-Trace'] = trace;
  if (state.activeActionId) options.headers['X-SPLINED-Action'] = state.activeActionId;
  const response = await fetch(path, options);
  const payload = await response.json();
  if (!response.ok) {
    auditEvent("api-client-error", path, {severity: "error", trace_id: trace, error: payload.error || "Request failed", request_status: "failed"});
    const error = new Error(payload.error || "Request failed");
    error.endpoint = path;
    error.musicbrainzRetry = payload.musicbrainz_retry;
    error.httpStatus = response.status;
    error.traceId = trace;
    error.statusRevision = statusRevision;
    throw error;
  }
  return payload;
}
function activeAuditScope() {
  const track = state.editorMode === "fallback" ? state.fallbackTrack : state.compTrack;
  return {
    artist_id: state.artist?.id || "",
    album_id: state.album?.id || state.compTrack?.albumId || "",
    track_key: track?.key || "",
  };
}
function auditEvent(action, subject, values = {}) {
  if (!state.server?.authenticated || !state.csrf) return;
  const payload = {
    action, subject, severity: values.severity || "info",
    action_id: values.action_id || state.activeActionId || "",
    trace_id: values.trace_id || "", job_id: values.job_id || "",
    scope: values.scope || activeAuditScope(), stage: values.stage || "browser",
    request_status: values.request_status || "emitted",
    state_from: values.state_from || "", state_to: values.state_to || "",
    elapsed_ms: values.elapsed_ms, error: values.error || "", details: values.details || {},
  };
  void fetch("/api/audit/events", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-SPLINED-CSRF": state.csrf,
      "X-SPLINED-Action": payload.action_id},
    body: JSON.stringify(payload),
  }).catch(() => {});
}
// Frame timing works in Safari without the Event Timing API. Two animation
// frames bracket a paint opportunity, not a measurement of the physical display.
// Keep only aggregate counters, never keys, input values or DOM targets.
const responsiveness = (() => {
  let samples = {}, pending = new Map(), timer = 0;
  // Resource Timing has no DOM target. Remember just recent original URLs
  // locally, so cached, failed and completed requests use the same category.
  const animations = new Set();
  function animation(src) {
    animations.delete(src);
    animations.add(src);
    if (animations.size > 128) animations.delete(animations.values().next().value);
  }
  function imageKind(url) {
    if (url.includes("tile=") || url.includes("comp_preview=")) return "tile";
    return animations.has(url.slice(location.origin.length)) ? "animation" : "image";
  }
  function flush() {
    clearTimeout(timer);
    timer = 0;
    const details = samples;
    samples = {};
    const groups = Object.entries(details);
    if (!groups.length) return;
    const subject = groups.map(([type, stats]) =>
      `${type} n=${stats.count} avg=${Math.round(stats.total_ms / stats.count)}ms max=${stats.max_ms}ms queue=${stats.queue_ms}ms`
    ).join(" · ");
    auditEvent("browser-responsiveness", subject, {scope: {}, stage: "frame",
      elapsed_ms: Math.max(...groups.map(([, stats]) => stats.max_ms)), details});
  }
  function measure(event) {
    if (document.hidden || !state.server?.authenticated || !state.csrf || pending.has(event.type)) return;
    const now = performance.now();
    const start = event.timeStamp > 0 && event.timeStamp <= now ? event.timeStamp : now;
    const type = event.type, batch = pending;
    batch.set(type, start);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (batch !== pending || document.hidden) return;
      batch.delete(type);
      record(type, performance.now() - start, now - start);
    }));
  }
  function record(type, duration, queue = 0) {
    if (document.hidden || !state.server?.authenticated || !state.csrf) return;
    const elapsed = Math.round(duration);
    const stats = samples[type] ??= {count: 0, total_ms: 0, max_ms: 0, queue_ms: 0};
    stats.count++;
    stats.total_ms += elapsed;
    stats.max_ms = Math.max(stats.max_ms, elapsed);
    stats.queue_ms = Math.max(stats.queue_ms, Math.round(queue));
    if (!timer) timer = setTimeout(flush, 30000);
  }
  for (const type of ["input", "click", "scroll"])
    document.addEventListener(type, measure, {capture: true, passive: true});
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { pending = new Map(); flush(); }
  });
  // Resource timings exclude time spent offscreen waiting for lazy loading.
  if (typeof PerformanceObserver !== "undefined") {
    const supported = PerformanceObserver.supportedEntryTypes || [];
    const types = ["longtask", "resource"].filter(t => supported.includes(t));
    if (types.length) new PerformanceObserver(list => {
      for (const entry of list.getEntries()) {
        if (entry.entryType === "longtask") record("stall", entry.duration);
        else if (entry.initiatorType === "img" && entry.name.startsWith(location.origin + "/api/"))
          record(imageKind(entry.name), entry.duration);
      }
    }).observe({entryTypes: types});
  }
  document.addEventListener("error", event => {
    if (event.target?.tagName === "IMG" && event.target.currentSrc?.startsWith(location.origin + "/api/"))
      record(imageKind(event.target.currentSrc) + "_error", 0);
  }, true);
  return {flush, record, animation};
})();

function node(tag, className = "", text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}
function openExternalPage(url) {
  // A Home Screen WebGUI on iOS normally opens HTTPS in its embedded viewer.
  // Request Safari only there. Keep real HTTPS hrefs available for copying.
  const safari = navigator.standalone === true && url.startsWith("https://");
  window.open(safari ? "x-safari-" + url : url, "_blank", "noopener,noreferrer");
}
function externalLink(link, url) {
  link.target = "_blank";
  link.rel = "external noopener noreferrer";
  if (!/^https?:\/\//i.test(url)) {
    link.removeAttribute("href");
    return link;
  }
  link.href = url;
  if (navigator.standalone === true) link.onclick = event => {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    openExternalPage(link.href);
  };
  return link;
}
// COMP review displays stills. Keep the original handle in the model for
// quality, identity, image processing and embedding.
function candidateTileSource(src) {
  return typeof src === "string" && src.startsWith("/api/image/")
    ? src + (src.includes("?") ? "&" : "?") + "tile=small" : src;
}
function compPreviewSource(src, size = "thumb") {
  return typeof src === "string" && src.startsWith("/api/image/")
    ? src + (src.includes("?") ? "&" : "?") + "comp_preview=" + size : src;
}
function imageSource(src, forceStill = false) {
  const dynamic = typeof src === "string" && src.startsWith("/api/image/") && !/[?&](comp_preview|still)=/.test(src);
  return dynamic && (forceStill || state.server && !state.server.animate_webp_preview)
    ? src + (src.includes("?") ? "&" : "?") + "still=1" : src;
}
function image(src, className = "", alt = "", eager = false) {
  const element = node("img", className);
  element.alt = alt; element.loading = eager ? "eager" : "lazy";
  element.decoding = "async";
  if (src && src === state.album?.animated_cover && state.server?.animate_webp_preview) {
    element.dataset.albumWebp = src;
    responsiveness.animation(src);
  }
  element.src = imageSource(src);
  if (eager) element.fetchPriority = "high";
  element.draggable = false; return element;
}
const LIBRARY_THUMBNAIL_CONCURRENCY = 3;
let libraryThumbnailObserver = null;
const libraryThumbnailActive = new Set();
const libraryThumbnailQueue = [];
const missingLibraryThumbnails = new Set();
function pumpLibraryThumbnailQueue() {
  while (libraryThumbnailActive.size < LIBRARY_THUMBNAIL_CONCURRENCY && libraryThumbnailQueue.length) {
    const element = libraryThumbnailQueue.shift();
    if (!element || element.isConnected === false || element.getAttribute("src") || !element.dataset.thumbnailSrc) continue;
    libraryThumbnailActive.add(element);
    const finished = missing => {
      if (!libraryThumbnailActive.delete(element)) return;
      if (missing) missingLibraryThumbnails.add(element.dataset.thumbnailSrc);
      pumpLibraryThumbnailQueue();
    };
    if (element.applyArtistArt) {
      const controller = new AbortController();
      element.artistArtRequest = controller;
      void api(element.dataset.thumbnailSrc + "&evidence=true", {signal: controller.signal})
        .then(result => {
          if (!libraryThumbnailActive.has(element) || !element.isConnected) return;
          element.applyArtistArt(result.missing_artist_art);
          if (!result.portrait) {
            element.dispatchEvent(new Event("error"));
            return;
          }
          element.src = imageSource(result.portrait);
        }).catch(() => {
          if (libraryThumbnailActive.has(element) && element.isConnected)
            element.dispatchEvent(new Event("error"));
        }).finally(() => finished(false));
    } else {
      element.addEventListener("load", () => finished(false), {once: true});
      element.addEventListener("error", () => finished(true), {once: true});
      element.src = element.dataset.thumbnailSrc;
    }
  }
}
function observeLibraryThumbnail(element) {
  if (typeof IntersectionObserver === "undefined") {
    libraryThumbnailQueue.push(element);
    queueMicrotask(pumpLibraryThumbnailQueue);
    return;
  }
  if (!libraryThumbnailObserver) {
    const observer = new IntersectionObserver(entries => {
      if (observer !== libraryThumbnailObserver) return;
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        libraryThumbnailQueue.push(entry.target);
      }
      pumpLibraryThumbnailQueue();
    }, {root: $("artistList"), rootMargin: "160px 0px"});
    libraryThumbnailObserver = observer;
  }
  libraryThumbnailObserver.observe(element);
}
function resetLibraryThumbnailLoading() {
  if (libraryThumbnailObserver) libraryThumbnailObserver.disconnect();
  libraryThumbnailObserver = null;
  libraryThumbnailQueue.length = 0;
  // Detached images can stop loading without a load or error event.
  for (const element of libraryThumbnailActive) element.artistArtRequest?.abort();
  libraryThumbnailActive.clear();
}
function libraryThumbnail(src, className, alt, eager = false, applyArtistArt = null) {
  const artistEndpoint = String(src).startsWith("/api/artist/thumbnail");
  if (!artistEndpoint) return image(src, className, alt, eager);
  if (missingLibraryThumbnails.has(src)) return node("span", className, String(alt || "?").slice(0, 1).toUpperCase());
  if (eager && !applyArtistArt) return image(src, className, alt, eager);
  const element = node("img", className);
  element.applyArtistArt = applyArtistArt;
  element.alt = alt; element.loading = "lazy"; element.draggable = false;
  element.addEventListener("error", () => {
    if (!element.isConnected) return;
    element.replaceWith(node("span", className, String(alt || "?").slice(0, 1).toUpperCase()));
  }, {once: true});
  element.dataset.thumbnailSrc = src;
  observeLibraryThumbnail(element);
  return element;
}
function criticalImage(src, className = "", alt = "") { return image(src, className, alt, true); }
function clear(element) { element.replaceChildren(); }
const ARTIST_IMAGE_SOURCES = new Set(["deezer", "itunes", "fanarttv", "lastfm", "discogs", "navidrome"]);
function artistSourceConfigured(key) {
  if (key === "local") return true;
  if (!ARTIST_IMAGE_SOURCES.has(key)) return false;
  const value = state.sourcePolicies?.[key]?.include_in_artist_art_search;
  return value === undefined ? true : value !== false;
}
function updateSourceCounts(kind, candidates) {
  const counts = {};
  for (const candidate of candidates || []) {
    for (const key of new Set([candidate.source, ...(candidate.other_sources || [])].map(sourceKey))) {
      counts[key] = (counts[key] || 0) + 1;
    }
  }
  state.sourceCounts[kind] = counts;
}
function clearFocusCandidates() {
  state.incomingAlbum = null;
  cancelArtworkPreviewRender();
  abortCompReads();
  state.compReleaseReview = null;
  state.artistArtSearch?.abort();
  state.artistArtSearch = null;
  state.queuedDecision = null; state.reviewJobId = null;
  state.albumSearchActive = false; state.albumSearchAlbumId = ""; state.albumSearchCandidates = [];
  state.albumSearchChoice = null;
  state.candidates = [];
  state.quickCandidateSource = null; state.artistArtPage = null; state.artistArtSource = "";
  state.selectedPortrait = null; state.selectedBanner = null; state.selectedCover = null;
  state.upscalePreview = null; state.renderedPreview = {}; state.compThumbnailPreview = null; state.pendingCompWrite = null; state.fallbackTracks = []; state.fallbackTrack = null;
  state.fallbackPreviewOnly = false; state.fallbackRun = false; ++state.fallbackTrackRequest; ++state.fallbackStatusRequest;
  state.fallbackTrackSelection = null;
  state.fallbackPreviewMode = false; state.fallbackReportExpanded = true; state.fallbackHelpExpanded = false;
  state.compGroups = []; state.compReportVisible = false; state.compReportLoading = false; state.compPreviewMode = false;
  state.compFilter = "allTracks";
  state.compCollapsed.clear(); state.compTrack = null; state.compRunIndex = -1;
  ++state.compTrackRequest; ++state.compStatusRequest; ++state.compReportRequest;
  state.sourceDiagnostics = [];
  state.compare.clear();
  if (!state.candidateFilterLocked) { state.activeSource = ""; state.candidateFilters.clear(); $("candidateSearch").value = ""; }
}
function resetFocusAdjustments() {
  state.fx = {artist: {}, banner: {}, album: {}, comp: {}, current: {}, package: {}};
  state.fit = {artist: {zoom: 1, x: 0, y: 0}, banner: {zoom: 1, x: 0, y: 0}};
  state.renderedPreview = {};
  state.artistUpscaleSources = {};
  state.themedPackaging = false;
}
function size(bytes) {
  if (!bytes) return "—";
  return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.round(bytes / 1024) + " KB";
}
function sourceKey(value) {
  const source = String(value || "").toLowerCase();
  if (source.includes("fanart")) return "fanart";
  if (source.includes("deezer")) return "deezer";
  if (source.includes("album folder") || source.includes("local")) return "local";
  if (source.includes("mb / caa") || source.includes("musicbrainz")) return "musicbrainz";
  if (source.includes("coverart") || source.includes("cover art archive")) return "coverartarchive";
  return source.replace(/[^a-z]/g, "");
}
function distinctDiagnostics(items) {
  const seen = new Set(), result = [];
  for (const item of items || []) {
    const source = Array.isArray(item) ? item[0] : item?.source || "lookup";
    const message = Array.isArray(item) ? item[1] : item?.message || String(item || "");
    const text = source + " · " + message;
    if (message && !seen.has(text)) { seen.add(text); result.push(text); }
  }
  return result;
}
function sourceDiagnosticEntry(item) {
  let source = Array.isArray(item) ? item[0] : item?.source || "";
  let message = Array.isArray(item) ? item[1] : item?.message || String(item || "");
  if (!source && message) {
    // Album responses include redacted Python (source, reason) pairs
    // as strings. Other searches supply arrays or named fields.
    const separated = message.match(/^\(['"]([a-z0-9_. -]+)['"],\s*['"](.+)['"]\)$/i)
      || message.match(/^([^:·]+)[:·]\s*(.+)$/);
    if (separated) { source = separated[1]; message = separated[2]; }
    else {
      const lowered = message.toLowerCase();
      const matched = SOURCES.find(([label, key]) => key && (lowered.startsWith(label.toLowerCase()) || lowered.startsWith(key)));
      if (matched) source = matched[1];
    }
  }
  return {key: sourceKey(source), message: String(message || "")};
}
function onlineCandidateCount(result) {
  const count = result.candidates.length;
  return count + (count === 1 ? " online candidate" : " online candidates");
}
function artworkWarningSummary(warnings, retry) {
  const filtered = new Map(), failures = new Set(), other = new Set();
  for (const item of warnings || []) {
    const {key, message} = sourceDiagnosticEntry(item);
    if (!message || (retry?.message && String(item).startsWith(retry.message))) continue;
    const source = SOURCES.find(([, id]) => id && id === key)?.[0] || "Source";
    const http = message.match(/\bHTTP\s+([45]\d\d)\b/i);
    if (/^policy-filtered:/i.test(message)) {
      const group = filtered.get(source) || {count:0, frontOnly:true};
      group.count++;
      if (!/not primary\/front/i.test(message)) group.frontOnly = false;
      filtered.set(source, group);
    } else if (http) failures.add(source + " HTTP " + http[1]);
    else other.add(source + " warning");
  }
  const summary = [...failures, ...other];
  for (const [source, {count, frontOnly}] of filtered) {
    const images = count === 1 ? "image" : "images";
    summary.push(source + " skipped " + count + (frontOnly ? " non-front " + images : " " + images + " by policy"));
  }
  return summary;
}
function sourceDiagnosticStatus(items, key) {
  const priorities = {filtered: 1, warning: 2, unavailable: 3};
  let result = {status: "", message: ""};
  for (const item of items || []) {
    const entry = sourceDiagnosticEntry(item);
    if (entry.key !== key || !entry.message) continue;
    const unavailable = /\b(?:http\s*[45]\d\d|unavailable|request failed|connection|network|timed? out|timeout|unauthori[sz]ed|forbidden|rate.?limit|dns)\b/i.test(entry.message);
    const filtered = /policy-filtered|below (?:the )?(?:global )?minimum|not primary\/front|\bfiltered\b|\bexcluded\b/i.test(entry.message);
    const status = unavailable ? "unavailable" : filtered ? "filtered" : "warning";
    if ((priorities[status] || 0) >= (priorities[result.status] || 0)) result = {status, message: entry.message};
  }
  return result;
}
function candidateKind(candidate) {
  const kind = String(candidate.kind || "").toLowerCase();
  if (kind.includes("banner")) return "banner";
  if (kind.includes("cover")) return "cover";
  return state.editorMode === "album" ? "cover" : "artist";
}
function candidateSelectionKey(candidate) {
  if (!candidate) return "";
  const queueValue = candidate.queueValue ?? candidate.number ?? candidate.index ?? "";
  return [queueValue, candidate.image || "", candidate.source || "", candidate.name || candidate.title || ""].join("\u001f");
}
// Raw statuses still drive the independent Album State and processing views.
const RAW_MEDIA_STATUSES = ["incomplete", "processed", "bypassed", "partial", "albumsComplete"];
function activeMediaStatePolicy() { return state.mediaStatePolicy || state.server?.media_state_policy || {}; }
function activeMediaClassification() { return state.server?.media_classification || {}; }
function classificationTheme() { return state.theme === "light" ? "light" : "dark"; }
function classificationColor(key, group, index = 0, settings = activeMediaClassification()) {
  if (settings.enabled?.[key] === false) return "";
  if (settings.disabled?.[group]) return classificationTheme() === "light" ? "#5F6670" : "#454B52";
  return String(settings.colors?.[key]?.[index] || "");
}
function classificationEnabled(key) { return activeMediaClassification().enabled?.[key] !== false; }
function rankedClassification(keys, settings = activeMediaClassification()) {
  const applicable = new Set(keys);
  return [...applicable].filter(key => settings.enabled?.[key] !== false)
    .sort((left, right) => Number(settings.ranks?.[left] || 255) - Number(settings.ranks?.[right] || 255))[0] || "";
}
function mediaPolicyColor(colorName, light = false) {
  const policy = activeMediaStatePolicy();
  return String((light ? policy.light_colors : policy.colors)?.[colorName] || "");
}
function mediaStatusColor(key, light = false) {
  const policy = activeMediaStatePolicy();
  const colorName = policy.ui_status_colors?.[key];
  return mediaPolicyColor(colorName, light);
}
function classificationDefinitions() {
  return state.server?.album_status_key;
}
function classificationRows(group, settings = activeMediaClassification()) {
  const rows = (group?.rows || []).filter(row => settings.enabled?.[row.key] !== false);
  return group?.rankable ? rows.sort((a, b) =>
    Number(settings.ranks?.[a.key] || 0) - Number(settings.ranks?.[b.key] || 0)) : rows;
}
function keyIndicatorRows(settings = activeMediaClassification(), definitions = classificationDefinitions()) {
  return classificationRows(definitions?.groups?.find(group => group.id === "key_name"), settings);
}
function keyNameRule(target, keys, settings = activeMediaClassification()) {
  const types = Array.isArray(target) ? target : [target];
  const key = keys.filter(id => types.includes(settings.types?.[id])
      && settings.enabled?.[id] !== false
  )
    .sort((left, right) => settings.ranks[left] - settings.ranks[right])[0] || "";
  const uiKeys = {
    artist_missing_art: "bypassed", artist_complete: "albumsComplete",
    album_name_comp_pending: "compPending", album_name_missing_art: "bypassed",
    album_name_cover_present: "processed", album_name_mismatched: "partial",
    album_name_error: "incomplete",
  };
  return {key, ui_status_key: uiKeys[key] || "",
    hex: settings.disabled?.key_name ? "" : settings.colors?.[key]?.[0] || ""};
}
function classifyMediaState(scope, conditions, settings = activeMediaClassification()) {
  const evidence = new Set(conditions || []);
  return keyNameRule(typeof scope === "string" ? scope.toUpperCase() : scope, [
    evidence.has("missing_artist_art") && "artist_missing_art",
    evidence.has("default_no_cover") || evidence.has("missing_art") ? "album_name_missing_art" : "",
    evidence.has("comp_pending_artwork") && "album_name_comp_pending",
    evidence.has("cover_present") && "album_name_cover_present",
    evidence.has("embedding_issues") && "album_name_mismatched",
    (evidence.has("all_albums_complete") || evidence.has("tracks_complete")) && "artist_complete",
    evidence.has("incomplete_tracks") && "album_name_error",
  ].filter(Boolean), settings);
}
function artistFileListName(artist, settings = activeMediaClassification(), target = "artist") {
  const status = rawMediaStatusKey(artist);
  const known = artist.last_known_classification || artist;
  const missingArtistArt = artist.missing_artist_art ?? known.missing_artist_art;
  const evidence = [
    missingArtistArt === true && "missing_artist_art",
    known.has_missing_album_art === true && "missing_art",
    missingArtistArt === false
      && (known.all_albums_complete ?? (status === "albumsComplete"))
      && "all_albums_complete",
    (known.has_embedding_issues ?? (status === "partial")) && "embedding_issues",
    // Pending imports and unprocessed COMP tracks do not prove an error.
    artist.has_processing_error === true && "incomplete_tracks",
    Array.isArray(target) && (artist.has_album_cover === true
      || settings.webp?.album_name_cover_present && artist.has_album_webp === true) && "cover_present",
    Array.isArray(target) && settings.webp?.album_name_missing_art
      && artist.has_album_without_webp === true && "missing_art",
  ].filter(Boolean);
  return classifyMediaState(target, evidence, settings);
}
function artistDisplayNameRule(artist, settings = activeMediaClassification()) {
  const rule = artistFileListName(artist, settings);
  const known = artist.last_known_classification || artist;
  const artPresent = (artist.missing_artist_art ?? known.missing_artist_art) === false;
  const complete = known.all_albums_complete ?? (rawMediaStatusKey(artist) === "albumsComplete");
  if (rule.key || !artPresent || complete) return rule;
  const albumCountRule = artistFileListName(artist, settings, ["ARTIST", "ALBUM"]);
  return settings.types?.[albumCountRule.key] === "ALBUM" ? albumCountRule : rule;
}
// Keep the classification swatch separate from the foreground used on Light.
function setClassificationLabel(element, color) {
  element.style.setProperty("--label-color", color);
  element.classList.toggle("classified-name", Boolean(color));
}
function applyArtistFileListName(element, artist) {
  const settings = activeMediaClassification();
  const name = artistDisplayNameRule(artist, settings);
  const fallback = settings.disabled?.key_name ? "var(--text)" : "var(--muted)";
  element.dataset.mediaStatus = name.ui_status_key;
  element.style.setProperty("--status-color", name.hex || fallback);
  element.style.setProperty("--status-color-light", name.hex || fallback);
  const count = element.querySelector(".row-copy small");
  if (count) setClassificationLabel(count, artistFileListName(artist, settings, ["ARTIST", "ALBUM"]).hex);
}
function applyMediaStatePolicyPalette() {
  const root = document.documentElement;
  for (const name of Object.keys(activeMediaStatePolicy().colors || {})) {
    root.style.setProperty(`--media-state-${name.replaceAll("_", "-")}`, mediaPolicyColor(name));
  }
  root.style.setProperty("--comp-report-error", mediaPolicyColor(activeCompClassification().report_error_color));
}
function applyStatusPalette(element, key, scope = "") {
  element.dataset.mediaStatus = key;
  element.style.setProperty("--status-color", mediaStatusColor(key));
  element.style.setProperty("--status-color-light", mediaStatusColor(key, true));
}
const CANDIDATE_TYPES = [["Recommended", "Recommended"], ["Upscalable", "Upscalable"], ["Rejected", "Rejected"], ["Local", "Local"], ["Samples", "Samples"], ["FrontCover", "Front Cover"], ["BackCover", "Back Cover"], ["ArtistImage", "Artist Image"], ["MediaBooklet", "Media / Booklet"], ["Other", "Other"]];
const CANDIDATE_RANGES = [["Ideal", "Ideal"], ["UpperRange", "Upper range"], ["Ladder", "Ladder"], ["AboveLadder", "Above ladder"], ["LowerRange", "Lower range"], ["BelowMinimum", "Below minimum"]];
function rawMediaStatusKey(item) {
  const raw = String(item.status || "unprocessed").toLowerCase();
  if (["complete", "artistcomplete", "albumscomplete", "albums complete"].includes(raw)) return "albumsComplete";
  if (raw.includes("bypass")) return "bypassed";
  if (raw.includes("error") || raw.includes("timeout") || raw.includes("incomplete")) return "incomplete";
  if (raw.includes("partial")) return "partial";
  return RAW_MEDIA_STATUSES.includes(raw) ? raw : "unprocessed";
}
function unprocessedInventoryCount(albums) {
  // This is a MEDIA FILTER inventory count, never an Album NAME/dot state.
  return albums.filter(album => rawMediaStatusKey(album) === "unprocessed"
  ).length;
}
function mediaStatusKey(item) {
  if (item && Object.hasOwn(item, "list_status_key")) {
    const listed = String(item.list_status_key || "");
    return listed;
  }
  if (item?.missing_artist_art === true) {
    const evidence = item.has_albums_remaining === true
      ? ["albums_remaining", "missing_artist_art"] : ["missing_artist_art"];
    return classifyMediaState("artist", evidence).ui_status_key;
  }
  return rawMediaStatusKey(item);
}
function mediaMatches(item, scope, artist = null) {
  const rule = scope === "artist" ? artistDisplayNameRule(item)
    : scope === "comp" ? compFileListName(item) : albumFileListName(item, artist);
  if (rule.key) return !state.mediaExcludedStates.has(rule.key);
  if (!state.mediaExcludedStates.size) return true;
  const settings = activeMediaClassification();
  const rows = keyIndicatorRows(settings);
  const scopedRows = rows.filter(row => settings.types?.[row.key] === scope.toUpperCase());
  return !rows.length || (scopedRows.length ? scopedRows : rows)
    .some(row => !state.mediaExcludedStates.has(row.key));
}
function selectedMedia(item) { return state.mediaSelected.has(item.id); }
function validMusicBrainzId(value) {
  return /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(String(value || "").trim());
}
function albumHasStaticCover(album) {
  return album.static_cover_found === true
    || (album.static_cover_found == null && Boolean(album.cover_found || album.cover)
      && !/\.webp(?:$|[?#])/i.test(String(album.cover_path || album.cover || "")));
}
function albumHasVerifiedEmbeds(album) {
  return String(album.embedded_validation || "").toLowerCase() === "verified"
    && Number(album.tracks) > 0 && Number(album.embedded) >= Number(album.tracks);
}
function albumArtworkIsComplete(
  album, staticCover = albumHasStaticCover(album), embeddedComplete = albumHasVerifiedEmbeds(album),
) {
  const status = String(album.status || "").toLowerCase();
  return staticCover && embeddedComplete
    && !status.includes("bypass") && !["partial", "timeout", "error"].includes(status);
}
function artistAlbumBatchEligible(album) {
  const indexedRelease = String(album.album_mbid || "").trim();
  return !album.fallback && !["fallback", "misc-curated"].includes(album.library_group)
    && (!indexedRelease || artistAlbumReprocessable(album))
    && !albumArtworkIsComplete(album);
}
function artistAlbumEligible(album) {
  const status = String(album.status || "").toLowerCase();
  return artistAlbumBatchEligible(album) && !["bypassed", "timeout"].includes(status);
}
function artistAlbumReprocessable(album) {
  // An identified Album remains available for individual review.
  return validMusicBrainzId(album?.album_mbid);
}
function selectedArtistBatchAlbumIds() {
  const eligible = new Set((state.artist?.albums || [])
    .filter(artistAlbumBatchEligible).map(album => album.id));
  return [...state.mediaSelected].filter(id => eligible.has(id));
}
function albumEmbeddingEligible(album) {
  return validMusicBrainzId(album?.album_mbid) && Number(album?.tracks || 0) > 0;
}
function markSelectedArtist(artist) {
  state.artistBatchDefaultId = artist.id;
  state.mediaSelected.clear();
  state.mediaSelected.add(artist.id);
  for (const album of artist.albums) {
    if (artistAlbumEligible(album)) state.mediaSelected.add(album.id);
  }
}
function refreshDefaultArtistBatchSelection() {
  const artist = state.artist;
  if (state.editorMode !== "artist" || !artist || state.artistBatchDefaultId !== artist.id || state.launchActive)
    return false;
  const previous = state.mediaSelected;
  const next = new Set([artist.id, ...artist.albums.filter(artistAlbumEligible).map(album => album.id)]);
  if (next.size === previous.size && [...next].every(id => previous.has(id))) return false;
  state.mediaSelected = next;
  return true;
}
function markSelectedAlbum(album) {
  state.artistBatchDefaultId = null;
  state.mediaSelected.clear();
  state.mediaSelected.add(album.id);
}
function selectLibraryMedia(mode) {
  const filtered = mode === "filtered";
  if (mode === "all") state.mediaExcludedStates.clear();
  if (mode === "none") {
    state.mediaExcludedStates = new Set(keyIndicatorRows().map(row => row.key));
  }
  state.artistBatchDefaultId = null;
  state.mediaSelected.clear();
  if (state.pendingArtistSelection?.request === state.selectionRequest)
    state.pendingArtistSelection.selectAlbums = false;
  if (state.libraryMode === "fallback") {
    const tracks = mode === "none" || !state.album ? [] : compBulkLaunchTargets(state.fallbackTracks);
    state.fallbackTrackSelection = new Set(tracks
      .filter(track => !filtered || mediaMatches(state.album, "album") && mediaMatches(track, "comp"))
      .map(track => track.key));
    return state.fallbackTrackSelection.size;
  }
  if (mode === "none") return 0;
  const artist = state.libraryMode === "artists" ? state.artist : null;
  const albumSearch = $("albumSearch").value.trim();
  const searchMatches = filtered && albumSearch && state.libraryMode === "artists"
    ? new Set(state.albumLibraryMatches.map(album => album.id)) : null;
  const albums = state.libraryMode === "artists"
    ? artist ? artist.albums : state.albumLibraryMatches
    : state.albumsIndex.filter(album => !state.libraryCategory || album.library_group === state.libraryCategory);
  if (filtered && artist && (!libraryArtistMatches(artist)
      || $("artistSearch").value.trim() && !state.artists.some(row => row.id === artist.id))) return 0;
  for (const album of albums) {
    const selectable = artistAlbumReprocessable(album) || artist && artistAlbumBatchEligible(album);
    if (selectable && (!filtered || mediaMatches(album, "album", artist)
        && (!searchMatches || searchMatches.has(album.id)))) state.mediaSelected.add(album.id);
  }
  const count = state.mediaSelected.size;
  if (artist && count) state.mediaSelected.add(artist.id);
  return count;
}
function candidateRange(candidate) {
  // Short-side thresholds describe album and COMP covers. Artist portraits
  // and wide banners retain their native dimensions and provider eligibility.
  if (artistArtworkSelection() && candidateKind(candidate) !== "cover") return "";
  const shortSide = Math.min(Number(candidate.width) || 0, Number(candidate.height) || 0);
  const range = state.artworkRange;
  if (shortSide < range.min) return "BelowMinimum";
  if (shortSide < range.ideal) return "LowerRange";
  if (shortSide === range.ideal) return "Ideal";
  if (shortSide <= range.max) return "UpperRange";
  if (shortSide <= range.ladder) return "Ladder";
  return "AboveLadder";
}
function artworkRangeClass(candidate) {
  if (!candidate || !(Number(candidate.width) > 0) || !(Number(candidate.height) > 0)) return "metric-unavailable";
  const range = candidateRange(candidate);
  return range ? "metric-" + range.replace(/([a-z])([A-Z])/g, "$1-$2").toLowerCase() : "";
}
function candidateMatches(candidate, dimension, key) {
  const kind = candidateKind(candidate);
  const range = candidate.range_class || candidateRange(candidate);
  const acceptable = candidate.acceptable === undefined ? !["BelowMinimum", "AboveLadder"].includes(range) : candidate.acceptable;
  if (dimension === "range") return range.toLowerCase() === key.toLowerCase();
  if (dimension === "policy") return key === "Acceptable" ? acceptable : candidate.strict_override_active === true;
  if (dimension === "source") return sourceKey(candidate.source) === sourceKey(key);
  if (key === "Recommended") return candidate.recommended === true;
  if (key === "Upscalable") return candidate.upscaled === true && candidate.acceptable !== false;
  if (key === "Rejected") return !acceptable || candidate.policy_status === "reject";
  if (key === "Local") return sourceKey(candidate.source) === "local";
  if (key === "Samples") return sourceKey(candidate.source) === "samples";
  if (key === "FrontCover") return kind === "cover";
  if (key === "ArtistImage") return kind === "artist";
  if (key === "Other") return kind === "banner";
  return false;
}
function candidateFilterKey(dimension, key) { return dimension + ":" + key; }
function resetCandidateFilters() {
  if (state.candidateFilterLocked || artistArtworkActive()) return;
  state.candidateFilters.clear();
  for (const [dimension, rows] of [["type", CANDIDATE_TYPES], ["policy", [["Acceptable"], ["Strict"]]], ["range", CANDIDATE_RANGES]]) {
    for (const [key] of rows) if (state.candidates.some(candidate => candidateMatches(candidate, dimension, key))) state.candidateFilters.set(candidateFilterKey(dimension, key), "included");
  }
}
// Artist Art can browse one provider for this search. Never inherit a locked
// cover source or carry an artist's provider choice into Album or COMP review.
function candidateResultSource() {
  return artistArtworkActive() ? state.artistArtSource : state.quickCandidateSource ?? state.activeSource;
}
function candidateVisible(candidate) {
  const source = candidateResultSource();
  if (source && !candidateFromSource(candidate, source)) return false;
  if (artistArtworkActive()) return true;
  for (const [filter, disposition] of state.candidateFilters) {
    if (disposition !== "disregarded") continue;
    const separator = filter.indexOf(":");
    if (candidateMatches(candidate, filter.slice(0, separator), filter.slice(separator + 1))) return false;
  }
  return true;
}
function artworkSourceLabel(source) {
  const label = node("span", "artwork-source", source);
  label.dataset.provider = sourceKey(source);
  return label;
}
function candidateFromSource(candidate, source) {
  return sourceKey(candidate.source) === source
    || (candidate.other_sources || []).some(provider => sourceKey(provider) === source);
}

function chooseQuickCandidateSource(source) {
  if (artistArtworkActive()) state.artistArtSource = source;
  else state.quickCandidateSource = source;
  renderSources(); renderCandidates();
}
function activeFxTarget() {
  if (activeArtworkDecision()?.jobKind === "comp" || state.editorMode === "fallback" || state.editorMode === "artist" && state.compReportVisible) return "comp";
  if (state.editorMode === "album") return "album";
  if (state.radioCurrent) return "current";
  if (state.radioArtist && state.radioBanner) return state.themedPackaging ? "package" : null;
  return state.radioBanner ? "banner" : "artist";
}
function currentCompSelectionScope() {
  if (state.editorMode === "artist" && state.compReportVisible && state.compTrack) return {
    artist_id: String(state.artist?.id || ""), album_id: String(state.compTrack.albumId || ""), track_key: String(state.compTrack.key || ""),
  };
  if (state.editorMode === "fallback" && state.fallbackTrack) return {
    artist_id: "", album_id: String(state.album?.id || ""), track_key: String(state.fallbackTrack.key || ""),
  };
  return null;
}
function queuedCompDecisionScope(decision = state.queuedDecision) {
  if (decision?.jobKind !== "comp") return null;
  const keys = Array.isArray(decision.payload?.track_keys) ? decision.payload.track_keys : [];
  return {
    artist_id: String(decision.payload?.artist_id || ""),
    album_id: String(decision.context?.album_id || decision.payload?.album_id || ""),
    track_key: String(decision.context?.track_key || (keys.length === 1 ? keys[0] : "")),
  };
}
function queuedCompOwnsSelectedTrack(decision = state.queuedDecision) {
  const queued = queuedCompDecisionScope(decision);
  if (!queued) return false;
  const selected = currentCompSelectionScope();
  if (!selected) return true;
  return queued.artist_id === selected.artist_id && queued.album_id === selected.album_id
    && !!queued.track_key && queued.track_key === selected.track_key;
}
function clearCompDerivedPreview() {
  state.upscalePreview = null;
  if (state.renderedPreview) state.renderedPreview.comp = null;
  state.compThumbnailPreview = null;
  state.pendingCompWrite = null;
}
function compLaunchIdentity(artistId, albumId, trackKey) {
  return JSON.stringify([String(artistId || ""), String(albumId || ""), String(trackKey || "")]);
}
function musicBrainzArtworkSource(option) {
  const source = String(option?.artwork_preview_url || "");
  return source.startsWith("/api/image/") ? source : "";
}
function artistArtworkActive() {
  return state.editorMode === "artist" && state.workspace === "enhance" && !state.compReportVisible;
}
function artistArtworkSelection() {
  return artistArtworkActive() || (state.editorMode === "artist" && !state.compReportVisible && !state.queuedDecision);
}
function activeArtworkDecision() {
  if (artistArtworkActive()) return null;
  const decision = state.queuedDecision;
  if (!decision) return null;
  const selected = currentCompSelectionScope();
  if (decision.jobKind === "comp") return selected && queuedCompOwnsSelectedTrack(decision) ? decision : null;
  return selected ? null : decision;
}
function activeCompJobId() {
  if (state.queuedDecision?.jobKind === "comp") return state.queuedDecision.jobId || null;
  const reviewed = state.jobs?.find(job => job.id === state.reviewJobId && job.kind === "comp"
    && !["done", "failed", "cancelled"].includes(job.state));
  return reviewed?.id || null;
}
async function cancelActiveCompWork() {
  const jobId = activeCompJobId();
  if (!jobId) return;
  try { await post("/api/jobs/action", {action: "cancel", id: jobId}); }
  finally {
    state.pendingMusicBrainzExisting = null;
    if (state.queuedDecision?.jobId === jobId) state.queuedDecision = null;
    if (state.reviewJobId === jobId) { state.reviewJobId = null; state.reviewJobState = ""; }
  }
}
async function cancelMismatchedCompWork(scope) {
  const queued = queuedCompDecisionScope();
  if (!queued) return true;
  if (queued.artist_id === String(scope.artist_id || "") && queued.album_id === String(scope.album_id || "")
    && queued.track_key === String(scope.track_key || "")) return true;
  // All Tracks stops its own single search before changing selection.
  // Any remaining batch and its prompt still require an explicit STOP.
  if (activeCompJobId() || activeLaunchJobs().some(job => job.kind === "comp")) {
    setStatus("COMP processing is active · finish the current decision or press STOP before selecting another track", "busy");
    renderCandidateLaunchControl();
    return false;
  }
  return true;
}
function currentCandidate() {
  return state.editorMode === "album" ? state.selectedCover : (state.radioBanner && !state.radioArtist ? state.selectedBanner : state.selectedPortrait);
}
function editableArtworkSource() {
  const decision = activeArtworkDecision();
  if (decision?.selected?.uploaded) return decision.selected.image;
  if (!decision && typeof uploadedCompArtwork === "function" && uploadedCompArtwork())
    return uploadedCompArtwork().image;
  if (decision?.kind === "musicbrainz-results") {
    // Hover is preview-only. Editing and writing stay bound to the release or
    // existing artwork the operator explicitly selected. An unavailable MB
    // release must never fall through to an older Album candidate/cover.
    const selectedRelease = Number.isInteger(decision.selectedResult)
      ? decision.options?.[decision.selectedResult] || null : null;
    const releaseArtwork = musicBrainzArtworkSource(selectedRelease);
    if (releaseArtwork) return releaseArtwork;
    const selectedExisting = Number.isInteger(decision.selectedExisting)
      ? decision.existingArtwork?.[decision.selectedExisting] || null : null;
    return selectedExisting?.image || "";
  }
  if (decision?.selected?.image) return decision.selected.image;
  if (state.editorMode === "album") return state.selectedCover?.image || state.album?.cover || "";
  if (state.editorMode === "fallback") return state.fallbackPreviewMode ? state.fallbackTrack?.image || "" : "";
  if (state.editorMode === "artist" && state.compReportVisible) return state.compPreviewMode ? state.compTrack?.image || "" : "";
  if (state.radioCurrent) return state.selectedPortrait?.image || state.artist?.portrait
    || state.selectedBanner?.image || state.artist?.banner || "";
  if (state.radioBanner && !state.radioArtist) return state.selectedBanner?.image || state.artist?.banner || "";
  return state.selectedPortrait?.image || state.artist?.portrait || "";
}

function renderLibrary() {
  const toggle = document.activeElement?.closest(".fallback-album-toggle");
  const context = state.libraryMode === "artists" && state.artistLetter ? "artists:" + state.artistLetter : state.libraryMode;
  renderWithScrollMemory(["artistList"], state.libraryLoading ? "" : context, renderLibraryContents);
  if (toggle && !toggle.isConnected) focusFallbackAlbumToggle(toggle.dataset.albumId);
}

function focusFallbackAlbumToggle(id) {
  $("artistList").querySelector('.fallback-album-toggle[data-album-id="' + CSS.escape(id) + '"]')
    ?.focus({preventScroll: true});
}

function activeCompClassification() {
  return state.compReportPolicy?.classification || state.server?.comp_report_policy?.classification || {};
}
function normalizedCompTrackStatus(track) {
  const status = String(track?.status || "").toLowerCase();
  return Object.hasOwn(activeCompClassification().track_rows || {}, status)
    || ["checking", "check-error"].includes(status) ? status : "";
}
function applyCompTrackStatus(track, result) {
  const current = normalizedCompTrackStatus(track);
  const revised = normalizedCompTrackStatus(result);
  const stable = activeCompClassification().preserve_on_pending || [];
  const key = track.key;
  // The embedded image can change without changing a track's key or its
  // verification status. Reuse the row image only for the same artwork.
  const classification = result.front_sha256 && result.thumbnail?.startsWith("/api/fallback/thumbnail?")
    ? {...result, thumbnail: result.thumbnail + "&v=" + encodeURIComponent(result.front_sha256)}
    : result;
  delete track.checking;
  delete track.checkStopped;
  if (revised === "check-error") track.checkError = result.checkError || "Thumbnail validation failed";
  if (revised === "green") { delete track.skipped; delete track.repairError; }
  if (revised === "green" || result.album_cover_match ||
      (result.save_existing_sha256 && result.save_existing_sha256 !== track.save_existing_sha256)) {
    delete track.saveError;
    delete track.saveMusicBrainzRetry;
  }
  // A confirmed missing completion record supersedes the display cache.
  // A transient error or an in-flight probe cannot do that.
  if (stable.includes(current) && !stable.includes(revised) && result.completed !== false) return;
  Object.assign(track, classification);
  if (Object.hasOwn(result, "front_sha256")) delete track.shared_front_sha256;
  if (revised === "green") {
    track.front_sha256 = result.front_sha256 || result.artwork_sha256 || "";
    delete track.shared_front_sha256;
    track.sharedFront = false;
    track.album_cover_match = false;
    track.cover_match_sha256 = result.cover_match_sha256 || "";
    track.reapply_matching = false;
  }
  if (revised === "blue") {
    track.completed = false;
    if (key) state.verifiedCompTracks.delete(key);
    delete track.checkError;
  }
  if (stable.includes(revised)) {
    track.completed = true;
    delete track.checkError;
    if (key) state.verifiedCompTracks.set(key, {...classification, completed: true});
  }
}
function retainVerifiedCompTrack(track) {
  const evidence = state.verifiedCompTracks.get(track.key);
  return evidence ? {...track, ...evidence} : track;
}
function acceptCompTrackRepair(track, result) {
  applyCompTrackStatus(track, {...result, completed: true, repairable: false});
}
function displayedCompTrackStatus(track) {
  const current = normalizedCompTrackStatus(track);
  return current;
}
function compClassificationKey(track, settings = activeMediaClassification()) {
  const status = displayedCompTrackStatus(track);
  const applicable = [];
  if (compReportTrackPending(track, status)) applicable.push("comp_default");
  if (status === "purple") applicable.push("comp_mismatched");
  if (status === "green") applicable.push("comp_complete");
  if (status === "check-error" || track.checkError) applicable.push("comp_error");
  return rankedClassification(applicable, settings);
}
function compTrackNeedsArtwork(track) {
  return compNeedsArt(track) && (track.reapply_matching || track.artwork_present === false);
}
function compReportTrackPending(track, status = displayedCompTrackStatus(track)) {
  return status === "blue" && (track.artwork_present != null || Boolean(track.image || track.save_existing_sha256));
}
function compFileListName(track, settings = activeMediaClassification()) {
  const status = displayedCompTrackStatus(track);
  const missing = compTrackNeedsArtwork(track);
  return keyNameRule("COMP", [
    missing && "album_name_comp_pending",
    missing && "album_name_missing_art",
    normalizedCompTrackStatus(track) === "purple" && "album_name_mismatched",
    normalizedCompTrackStatus(track) === "green" && "artist_complete",
    (status === "check-error" || track.checkError) && "album_name_error",
  ].filter(Boolean), settings);
}
function applyCompTrackPalette(row, track) {
  const status = displayedCompTrackStatus(track);
  const key = compClassificationKey(track);
  const color = classificationColor(key, "comp_track");
  const error = (status === "check-error" || track.checkError) && classificationColor("comp_error", "comp_track");
  const statusClass = compTrackStatusClass(track);
  if (statusClass) row.classList.add(statusClass);
  if (color) row.style.setProperty("--comp-track-name-color", color);
  const name = compFileListName(track);
  if (row.classList.contains("fallback-library-track"))
    row.style.setProperty("--comp-track-name-color", name.hex || "var(--text)");
  if (error) row.style.setProperty("--comp-report-error-color", error);
}
function compTrackStatusClass(track) {
  const status = displayedCompTrackStatus(track);
  if (status === "green") return "complete";
  if (status === "purple") return "purple";
  if (status === "checking") return "checking";
  if (status === "check-error") return "error";
  if (status === "blue") return compReportTrackPending(track, status) ? "pending" : "checking";
  return "";
}
function compTrackStatusLabel(track) {
  const status = displayedCompTrackStatus(track);
  if (status === "blue" && track.artwork_present !== false) {
    return compReportTrackPending(track, status) ? "Pending completion" : "Checking thumbnail";
  }
  return activeCompClassification().track_rows?.[status]?.label
    || (status === "checking" ? "checking thumbnail" : status === "check-error" ? "validation error" : "");
}
// Keep artist identities, filters and ordering in memory. Only the nearby
// groups need live buttons and thumbnail observers. Empty groups reserve the
// same space so the scroll range stays stable, even during a fast touch scroll.
const ARTISTS_PER_GROUP = 24;
let artistListSort = 0;
const artistAlbumViewKey = "splined.artist-album-view.v1";
let artistAlbumView = "collapsed";
try {
  const saved = localStorage.getItem(artistAlbumViewKey);
  if (saved === "expanded" || saved === "nonempty") artistAlbumView = saved;
} catch { /* Browser storage is optional. */ }
let artistWindow = null;

function appendArtistRow(parent, artist, portraits) {
  const focused = state.artist?.id === artist.id;
  const button = node("button", "library-row");
  button.type = "button";
  button.dataset.artistId = artist.id;
  button.setAttribute("aria-expanded", String(focused));
  button.append(node("span", "status-orbit" + (selectedMedia(artist) ? " selected" : ""), selectedMedia(artist) ? "●" : "○"));
  button.append(artistLibraryThumbnail(artist, portraits?.get(artist.id)));
  const copy = node("span", "row-copy");
  const count = node("small", "", "(" + artist.albums + ($("artistSummary") && artist.albums === 1 ? " Album)" : " Albums)"));
  copy.append(node("strong", "", artist.name), count);
  button.append(copy, node("span", "expand-mark", focused ? "−" : "+"));
  applyArtistFileListName(button, artist);
  button.addEventListener("click", () => chooseArtist(artist.id));
  parent.append(button);
  if (focused) parent.append(...artistAlbumRows(state.artist));
}

function renderArtistRows(list, artists, portraits) {
  if (artistListSort === 1) artists.sort((a, b) => a.name.localeCompare(b.name));
  if (artistListSort === 2) artists.sort((a, b) => b.albums - a.albums);
  if (artists.length <= 3 * ARTISTS_PER_GROUP || !window.IntersectionObserver) {
    for (const artist of artists) appendArtistRow(list, artist, portraits);
    return;
  }

  const groups = new Map(), nearby = new Set(), mounted = new Set();
  function mount(group, previous) {
    if (mounted.has(group)) return;
    mounted.add(group);
    for (const artist of groups.get(group)) appendArtistRow(group, artist, previous);
  }
  function releaseDistant() {
    for (const group of mounted) {
      if (nearby.has(group) || group.contains(document.activeElement)
          || group.querySelector('[data-artist-id][aria-expanded="true"]')) continue;
      for (const image of group.querySelectorAll("img[data-thumbnail-src]")) {
        libraryThumbnailObserver?.unobserve(image);
        if (libraryThumbnailActive.delete(image)) image.artistArtRequest?.abort();
      }
      group.replaceChildren();
      mounted.delete(group);
    }
    pumpLibraryThumbnailQueue();
  }
  const observer = new IntersectionObserver(entries => {
    if (artistWindow?.observer !== observer) return;
    for (const {target, isIntersecting} of entries) {
      if (isIntersecting) {
        nearby.add(target);
        mount(target);
      } else nearby.delete(target);
    }
    releaseDistant();
  }, {root: list, rootMargin: "900px 0px"});

  artistWindow = {observer, releaseDistant, artists};
  const fragment = document.createDocumentFragment();
  for (let start = 0; start < artists.length; start += ARTISTS_PER_GROUP) {
    const members = artists.slice(start, start + ARTISTS_PER_GROUP);
    const group = node("div", "artist-list-group");
    group.style.setProperty("--artist-count", members.length);
    groups.set(group, members);
    // Restore the previous viewport synchronously. Navigation from a related
    // artist must also find its destination before the next observer callback.
    if (!start || members.some(artist => artist.id === state.artist?.id || portraits.has(artist.id))) {
      nearby.add(group);
      mount(group, portraits);
    }
    fragment.append(group);
    observer.observe(group);
  }
  list.append(fragment);
}

function artistInitial(name) {
  const first = name.normalize("NFKD").replace(/^[^\p{L}\p{N}]+/u, "").charAt(0).toUpperCase();
  return /^[A-Z]$/.test(first) ? first : "#";
}

// The published artist list already includes text search. Both the picker
// and its results use the same live Media Filter, including restored locks.
function artistInListScope(artist, letter = state.artistLetter) {
  return (artistAlbumView !== "nonempty" || Number(artist.albums) > 0) &&
    (!letter || artistInitial(artist.name) === letter);
}
function libraryArtistMatches(artist, letter = state.artistLetter) {
  return artistInListScope(artist, letter) && (!state.mediaExcludedStates.size || mediaMatches(artist, "artist"));
}

function renderLibraryContents() {
  $("artistsTab").classList.toggle("active", state.libraryMode === "artists");
  $("albumsTab").classList.toggle("active", state.libraryMode === "albums");
  $("fallbackTab").classList.toggle("active", state.libraryMode === "fallback");
  const isArtistView = state.libraryMode === "artists";
  const albumQuery = isArtistView ? $("albumSearch").value.trim() : "";
  const inventoryLabel = state.libraryMode === "fallback" ? "Fallback"
    : state.libraryMode === "albums" ? "V/A OST" : state.artistLetter ? "Artists · " + state.artistLetter : "Artists";
  const inventoryCount = isArtistView ? (state.artistTotal ?? "…") : state.albumsIndex.length;
  $("libraryListTitle").textContent = inventoryLabel;
  $("artistCount").hidden = false;
  $("artistCount").textContent = String(inventoryCount);
  const list = $("artistList");
  const portraits = isArtistView && !albumQuery && !state.libraryLoading
    ? new Map(Array.from(list.querySelectorAll(".library-row[data-artist-id]"),
      row => [row.dataset.artistId, row.querySelector("img.library-thumb")]))
    : new Map();
  artistWindow?.observer.disconnect();
  artistWindow = null;
  resetLibraryThumbnailLoading(); clear(list);
  if (state.libraryLoading) {
    list.append(node("p", "empty-copy", state.libraryMode === "artists" ? "Loading artists…" : "Loading albums…"));
    renderMediaStatusChips();
    return;
  }
  if (state.libraryMode === "artists") {
    if (albumQuery) {
      const albums = state.albumLibraryMatches
        .filter(artistFileListAlbum)
        .filter(album => mediaMatches(album, "album"))
        .sort(compareAlbumTitles);
      for (const album of albums) {
        const button = node("button", "library-row album-search-result"); button.type = "button";
        button.dataset.albumId = String(album.id);
        applyAlbumFileListName(button, album);
        const thumb = album.cover ? albumArtworkNode(album, "library-thumb", album.name + " cover")
          : node("span", "library-thumb", String(album.name || "?").slice(0, 1).toUpperCase());
        const copy = node("span", "row-copy");
        copy.append(node("strong", "", album.name), node("small", "", [album.artist_name, album.year].filter(Boolean).join(" · ")));
        button.append(node("span", "status-orbit", "○"), thumb, copy, node("span", "expand-mark", "›"));
        button.addEventListener("click", () => chooseAlbum(album.id));
        list.append(button);
      }
      if (!list.childElementCount && !state.albumLibraryLoading)
        list.append(node("p", "empty-copy", "No Albums match this search."));
      renderMediaStatusChips();
      return;
    }
    // The catalog matches the complete local alias vocabulary. Keep its last
    // published results visible while a new typed query is pending.
    const visibleArtists = state.artists.filter(artist => libraryArtistMatches(artist));
    if (artistAlbumView === "nonempty" || state.artistLetter || state.mediaExcludedStates.size) {
      $("artistCount").textContent = String(visibleArtists.length);
    }
    if (!visibleArtists.length) {
      list.append(node("p", "empty-copy", state.artistLetter ? "No artists in this section." :
        artistAlbumView === "nonempty" ? "No artists with albums match these filters." : state.artists.length
        ? "No Artists match the Media Filter." : "No Artists match this search."));
    } else renderArtistRows(list, visibleArtists, portraits);
  } else {
    const visibleAlbums = state.albumsIndex.filter(album => mediaMatches(album, "album")).sort(compareAlbumTitles);
    if (!visibleAlbums.length) {
      const message = state.albumsIndex.length ? "No Albums match the Media Filter."
        : $("albumSearch").value.trim() ? "No Albums match this search."
        : state.libraryMode === "fallback" ? "No Albums in the Fallback library." : "No Albums in the V/A OST library.";
      list.append(node("p", "empty-copy", message));
    }
    if (state.libraryMode === "albums") {
      const categoryRows = [
        ["various-artists", "Various Artists"],
        ["soundtracks", "Soundtracks"],
        ["misc-undefined", "Miscellaneous Undefined"],
      ];
      for (const [key, label] of categoryRows) {
        const members = visibleAlbums.filter(album => album.library_group === key);
        // Show hits without losing the category that was open before searching.
        if ($("albumSearch").value.trim()) {
          if (members.length) {
            list.append(node("h3", "library-subcategory", label + " · " + members.length + " Albums"));
            for (const album of members) list.append(albumRow(album, false));
          }
          continue;
        }
        const category = node("button", "library-row library-category" + (state.libraryCategory === key ? " expanded" : ""));
        category.type = "button";
        category.append(node("span", "status-orbit", state.libraryCategory === key ? "●" : "○"),
          node("span", "row-copy", ""), node("span", "expand-mark", state.libraryCategory === key ? "−" : "+"));
        category.querySelector(".row-copy").append(node("strong", "", label), node("small", "", members.length + " Albums"));
        category.addEventListener("click", () => { state.libraryCategory = state.libraryCategory === key ? "" : key; renderLibrary(); });
        list.append(category);
        if (state.libraryCategory !== key) continue;
        if (key === "misc-undefined" && members.length)
          list.append(node("div", "library-subcategory", "Other Undefined · " + members.length + " Albums"));
        for (const album of members) list.append(albumRow(album, false));
      }
    } else {
      const regular = visibleAlbums.filter(album => album.library_group !== "misc-curated");
      const curated = visibleAlbums.filter(album => album.library_group === "misc-curated");
      if (curated.length) {
        appendFallbackCategory(list, "Miscellaneous Curated", curated);
        if (regular.length) appendFallbackCategory(list, "Curated Compilations", regular);
      } else {
        renderFallbackLibraryAlbums(list, regular);
      }
    }
  }
  if (!list.childElementCount) list.append(node("p", "empty-copy", "No items match this filter."));
  renderMediaStatusChips();
}

function appendFallbackCategory(list, title, albums) {
  const count = albums.length + (albums.length === 1 ? " Album" : " Albums");
  list.append(node("h3", "fallback-library-category", title + " · " + count));
  renderFallbackLibraryAlbums(list, albums);
}

const compLibraryRows = new WeakMap();
let trackControlsBlocked = false;
function renderFallbackLibraryAlbums(list, albums) {
  for (const album of albums) {
    const expanded = state.editorMode === "fallback" && state.album?.id === album.id;
    const shell = albumRow(album, false);
    shell.classList.add("fallback-album-shell");
    const toggle = node("button", "fallback-album-toggle expand-mark", expanded ? "−" : "+");
    toggle.type = "button";
    toggle.dataset.albumId = album.id;
    toggle.setAttribute("aria-expanded", String(expanded));
    toggle.setAttribute("aria-label", (expanded ? "Collapse " : "Expand ") + album.name);
    toggle.addEventListener("click", async () => {
      const focused = document.activeElement === toggle;
      await chooseAlbum(album.id, true);
      if (focused && document.activeElement === document.body && state.libraryMode === "fallback") {
        focusFallbackAlbumToggle(album.id);
      }
    });
    shell.append(toggle);
    list.append(shell);
    if (expanded) {
      for (const track of state.fallbackTracks.filter(item => mediaMatches(item, "comp"))) {
        const row = node("button", "library-row fallback-library-track"); row.type = "button";
        compLibraryRows.set(track, row);
        if (trackControlsBlocked) row.setAttribute("aria-disabled", "true");
        row.classList.toggle("selected", state.fallbackTrack?.key === track.key);
        const selected = state.fallbackTrackSelection?.has(track.key) ?? (state.fallbackTrack?.key === track.key);
        applyCompTrackPalette(row, track);
        row.append(node("span", "fallback-library-status", "●"),
          node("span", "fallback-library-file", track.file),
          node("span", "fallback-library-select", selected ? "●" : "○"));
        row.addEventListener("click", () => {
          if (allTracksSearchId()) return inspectCompTrack({group:state.album, track});
          return runProcessingCommand("Loading COMP track · " + track.file,
            () => selectFallbackTrack(track.key, true, false));
        });
        list.append(row);
      }
    }
  }
}

function artistLibraryThumbnail(artist, previous) {
  const focused = state.artist?.id === artist.id;
  const source = (focused && state.artist.portrait) || artist.portrait;
  const placeholder = () => node("span", "library-thumb", artist.name.slice(0, 1).toUpperCase());
  if (!source) return placeholder();
  const alt = artist.name + " artist image";
  if (previous?.naturalWidth > 0 && (previous.getAttribute("src") === imageSource(source)
      || (previous.dataset.thumbnailSrc === source && typeof artist.missing_artist_art === "boolean"))) {
    previous.alt = alt;
    return previous;
  }
  const thumb = libraryThumbnail(source, "library-thumb", alt, focused, missing => {
    if (typeof missing !== "boolean" || !state.artists.includes(artist)) return;
    if (state.artist?.id === artist.id) {
      if (typeof state.artist.missing_artist_art === "boolean") return;
      state.artist.missing_artist_art = missing;
    }
    if (artist.missing_artist_art === missing) return;
    artist.missing_artist_art = missing;
    refreshLibraryArtistRow(artist.id, {statusOnly: true});
  });
  thumb.addEventListener("error", () => thumb.replaceWith(placeholder()), {once: true});
  return thumb;
}
function artistAlbumRows(artist) {
  return artist.albums.filter(item => artistFileListAlbum(item) && mediaMatches(item, "album", artist))
    .sort(compareAlbumTitles).map(album => albumRow(album, true));
}
function libraryArtistRow(artistId) {
  return $("artistList").querySelector('.library-row[data-artist-id="' + CSS.escape(String(artistId)) + '"]');
}
function renderArtistSelection() {
  const artist = state.artist;
  // Changing focus should leave the other artists and their decoded portraits in place.
  if (!artist?.navidrome_connected || state.artistBatchDefaultId !== artist.id
      || state.libraryMode !== "artists" || state.libraryLoading || $("albumSearch").value.trim()
      || state.mediaExcludedStates.size) return renderLibrary();
  const list = $("artistList"), row = libraryArtistRow(artist.id);
  if (!row) return renderLibrary();
  for (const child of list.querySelectorAll(".album-child-shell")) child.remove();
  for (const prior of list.querySelectorAll('[data-artist-id][aria-expanded="true"]')) {
    prior.setAttribute("aria-expanded", "false");
    prior.querySelector(".expand-mark").textContent = "+";
  }
  for (const orbit of list.querySelectorAll("[data-artist-id] > .status-orbit.selected")) {
    orbit.classList.remove("selected");
    orbit.textContent = "○";
  }
  row.setAttribute("aria-expanded", "true");
  row.querySelector(".expand-mark").textContent = "−";
  row.after(...artistAlbumRows(artist));
  refreshLibraryArtistRow(artist.id);
}
function refreshLibraryArtistRow(artistId, {statusOnly = false} = {}) {
  if (state.libraryMode !== "artists") return false;
  if (statusOnly && (state.libraryLoading || $("albumSearch").value.trim())) return false;
  const artist = state.artists.find(item => String(item.id) === String(artistId));
  if (!artist) return false;
  const list = $("artistList");
  const row = libraryArtistRow(artistId);
  // An artist outside the viewport may still be in the filtered list.
  const included = !!row || !!artistWindow?.artists.includes(artist);
  if (statusOnly && included !== libraryArtistMatches(artist)) {
    renderLibrary();
    return true;
  }
  if (!row) {
    if (statusOnly) renderMediaStatusChips();
    return false;
  }
  const label = row.querySelector(".row-copy strong");
  if (label && label.textContent !== artist.name) label.textContent = artist.name;
  applyArtistFileListName(row, artist);
  if (statusOnly) {
    if (state.artist?.id === artist.id) {
      const albumRows = new Map(Array.from(list.querySelectorAll(".album-child[data-album-id]"),
        button => [button.dataset.albumId, button]));
      const albums = (state.artist.albums || [])
        .filter(album => artistFileListAlbum(album) && mediaMatches(album, "album", state.artist));
      if (albums.length !== albumRows.size || albums.some(album => !albumRows.has(String(album.id)))) {
        renderLibrary();
        return true;
      }
      for (const album of albums) applyAlbumFileListName(albumRows.get(String(album.id)), album, state.artist);
    }
    renderMediaStatusChips();
    return true;
  }
  const orbit = row.querySelector(".status-orbit");
  if (orbit) {
    const selected = selectedMedia(artist);
    orbit.classList.toggle("selected", selected);
    orbit.textContent = selected ? "●" : "○";
  }
  const previous = row.querySelector(".library-thumb");
  const thumb = artistLibraryThumbnail(artist, previous);
  if (previous !== thumb) previous?.replaceWith(thumb);
  renderMediaStatusChips();
  return true;
}
function focusLibraryArtistRow(artistId) {
  const row = libraryArtistRow(artistId);
  if (!row) return false;
  row.scrollIntoView({block: "nearest"});
  row.focus({preventScroll: true});
  artistWindow?.releaseDistant();
  return true;
}
function mediaFilterProjection(settings = activeMediaClassification()) {
  const byArtist = state.libraryMode === "artists";
  const byAlbum = byArtist && !!$("albumSearch").value.trim();
  const artist = byArtist && !byAlbum && state.artist && selectedMedia(state.artist)
    && state.artists.some(row => row.id === state.artist.id && artistInListScope(row)) ? state.artist : null;
  const albums = artist ? artistOverviewAlbums(artist, false)
    : byAlbum ? state.albumLibraryMatches.filter(artistFileListAlbum) : byArtist ? [] : state.albumsIndex;
  const counts = new Map();
  const count = key => { if (key) counts.set(key, (counts.get(key) || 0) + 1); };
  if (artist) {
    count(artistDisplayNameRule(artist, settings).key);
    for (const album of albums) count(albumFileListName(album, artist, settings).key);
    const albumIds = new Set(albums.map(album => album.id));
    const tracks = new Map();
    for (const group of [...(state.compAlbums || []), ...(state.compGroups || [])]) {
      if (!albumIds.has(group.id)) continue;
      for (const track of group.tracks || []) tracks.set(group.id + "\0" + track.key, track);
    }
    for (const track of tracks.values()) count(compFileListName(track, settings).key);
  } else if (byArtist && !byAlbum) {
    for (const item of state.artists) {
      if (artistInListScope(item)) count(artistDisplayNameRule(item, settings).key);
    }
  } else {
    for (const album of albums) count(albumFileListName(album, null, settings).key);
  }
  return {counts, unprocessed: unprocessedInventoryCount(albums), total: albums.length};
}

function renderMediaStatusChips() {
  if (!$("filterSheet")?.open && $("albumStatusKey")?.hidden !== false) return;
  const settings = activeMediaClassification();
  const projection = mediaFilterProjection(settings);
  $("mediaStatusTitle").textContent = "Artist, Album & Comp State";
  const host = $("mediaStatusChips"); clear(host);
  for (const row of keyIndicatorRows(settings)) {
    const key = row.key, enabled = !state.mediaExcludedStates.has(key);
    const button = node("button", "filter-chip media-status" + (enabled ? " active" : ""));
    button.type = "button"; button.disabled = state.mediaFilterLocked;
    button.setAttribute("aria-pressed", String(enabled));
    const color = settings.colors?.[key]?.[0] || "";
    if (color) {
      button.style.setProperty("--status-color", color);
      button.style.setProperty("--status-color-light", color);
    }
    const header = node("span", "media-indicator-heading");
    header.append(node("span", "filter-dot", enabled ? "●" : "○"),
      node("strong", "", settings.types?.[key] || row.type),
      node("span", "filter-count", String(projection.counts.get(key) || 0)));
    button.append(header, node("span", "media-indicator-label", row.label));
    button.addEventListener("click", () => {
      if (state.mediaFilterLocked) return;
      if (state.mediaExcludedStates.has(key)) state.mediaExcludedStates.delete(key);
      else state.mediaExcludedStates.add(key);
      renderLibrary();
    });
    host.append(button);
  }
  for (const [label, count, color] of [
    ["Unprocessed", projection.unprocessed, "media-unprocessed-count"],
    ["Artists Album Count", projection.total, "artist-album-total-count"],
  ]) {
    const row = node("div", "artist-album-total");
    row.append(node("span", "artist-album-total-label", label), node("b", color, String(count)));
    host.append(row);
  }
  if ($("albumStatusKey")?.hidden === false) {
    const albums = state.editorMode === "fallback" && state.album ? [state.album]
      : state.artist ? artistOverviewAlbums(state.artist, false) : [];
    renderAlbumStatusKey(albums, state.artist);
  }
}

function artistOverviewAlbums(artist = state.artist, honorSingleAlbum = true) {
  if (!artist) return [];
  const compById = new Map(state.compAlbums.map(group => [group.id, group]));
  const validatedCompById = new Map(state.compGroups.map(group => [group.id, group]));
  const compIds = new Set(compById.keys());
  const projected = state.compAlbums.filter(group => !(artist.albums || []).some(album => album.id === group.id)).map(group => {
    const validated = validatedCompById.get(group.id);
    return {
      id: group.id, name: group.name, year: group.year, comp_thumbnail: group.comp_thumbnail,
      album_mbid: "", compilation: true, fallback: true, library_group: "fallback", tracks: group.tracks.length,
      embedded: group.tracks.filter(track => track.completed).length,
      fallback_complete: group.tracks.length > 0 && group.tracks.every(track => track.completed),
      comp_attention: !!validated?.tracks?.some(track => ["purple", "check-error"].includes(normalizedCompTrackStatus(track))),
      status: group.tracks.every(track => track.completed) ? "processed" : "incomplete",
    };
  });
  const indexed = (artist.albums || []).map(album => {
    const group = compById.get(album.id);
    const validated = validatedCompById.get(album.id);
    return group ? {...album, fallback: true, cover: null, cover_found: false, static_cover_found: false,
      webp_found: false, comp_thumbnail: group.comp_thumbnail || album.comp_thumbnail, compilation: true,
      embedded: group.tracks.filter(track => track.completed).length,
      fallback_complete: group.tracks.length > 0 && group.tracks.every(track => track.completed),
      comp_attention: !!validated?.tracks?.some(track => ["purple", "check-error"].includes(normalizedCompTrackStatus(track)))} : album;
  });
  const allAlbums = [...indexed, ...projected];
  const presentedAlbums = honorSingleAlbum && singleAlbumOverviewActive()
    ? [{...(allAlbums.find(album => album.id === state.album.id) || {}), ...state.album,
        cover_found: !!state.album.cover}]
    : allAlbums;
  return presentedAlbums.sort((left, right) =>
    albumPresentationGroup(left, artist) - albumPresentationGroup(right, artist)
    || (parseInt(right.year, 10) || 0) - (parseInt(left.year, 10) || 0)
    || compareAlbumTitles(left, right));
}
function artistFileListAlbum(album) {
  // A qualifying Artist keeps V/A and OST appearances in the expanded file
  // list. Fallback is the only Album class that is never duplicated there.
  return !["fallback", "misc-curated"].includes(album?.library_group);
}
// Keep V/A OST and Fallback file lists identical to Windows, independent of locale.
function compareMediaNames(left, right) {
  const leftRuns = String(left || "").toLowerCase().match(/[0-9]+|[^0-9]+/g) || [];
  const rightRuns = String(right || "").toLowerCase().match(/[0-9]+|[^0-9]+/g) || [];
  for (let index = 0; index < Math.min(leftRuns.length, rightRuns.length); index++) {
    let a = leftRuns[index], b = rightRuns[index];
    if (/^[0-9]/.test(a) && /^[0-9]/.test(b)) {
      a = a.replace(/^0+/, ""); b = b.replace(/^0+/, "");
      if (a.length !== b.length) return a.length - b.length;
    }
    if (a !== b) return a < b ? -1 : 1;
  }
  return leftRuns.length - rightRuns.length;
}

function compareAlbumTitles(left, right) {
  return compareMediaNames(left?.name, right?.name) || compareMediaNames(left?.id, right?.id);
}

function compareCompTrackFiles(left, right) {
  return compareMediaNames(left.file, right.file)
    || compareMediaNames(left.key, right.key);
}
const ALBUM_CATEGORY_CHOICES = [
  ["", "Automatic (use configured roots)"],
  ["artist", "Artist"],
  ["various-artists", "Various Artists"],
  ["soundtracks", "Soundtracks"],
  ["fallback", "Curated Compilations"],
  ["misc-curated", "Miscellaneous Curated"],
  ["misc-undefined", "Miscellaneous Undefined"],
];
function albumCategoryLabel(value) {
  return ALBUM_CATEGORY_CHOICES.find(([key]) => key === String(value || ""))?.[1]
    || "Automatic (use configured roots)";
}
async function saveAlbumCategory(album, category, saveButton) {
  saveButton.disabled = true;
  setStatus("Moving " + album.name + "…", "busy");
  try {
    const result = await post("/api/album/category", {id: album.id, category});
    for (const item of state.albumsIndex) if (item.id === album.id) Object.assign(item, result);
    for (const item of state.artist?.albums || []) if (item.id === album.id) Object.assign(item, result);
    if (state.album?.id === album.id) Object.assign(state.album, result);
    $("workspaceDialog").close();
    const query = state.libraryMode === "artists" ? $("artistSearch").value : $("albumSearch").value;
    // Reads already in flight may still hold the inventory before the move.
    libraryListRequests.clear();
    await loadLibrary(query);
    const focusedId = state.artist?.id;
    if (state.libraryMode === "artists" && focusedId) {
      const refreshed = await api("/api/artist?id=" + encodeURIComponent(focusedId)).catch(error => {
        if (error.httpStatus !== 404) throw error;
        return null;
      });
      if (state.libraryMode === "artists" && state.artist?.id === focusedId) {
        state.artist = refreshed;
        if (!refreshed) state.artistMetadata = null;
      }
      renderAll();
    }
    setStatus(category
      ? album.name + " moved to " + albumCategoryLabel(category)
      : album.name + " restored to automatic root grouping");
  } catch (error) {
    saveButton.disabled = false;
    setErrorStatus(error);
  }
}
function openAlbumCategoryDialog(album) {
  $("dialogTitle").textContent = "Move Album";
  const body = $("dialogBody"); clear(body);
  const form = node("form", "album-category-form");
  form.append(
    node("strong", "album-category-name", album.name),
    node("p", "", "This Album will appear in one category only. Automatic uses the configured root paths."),
  );
  const label = node("label", "album-category-field");
  label.append(node("span", "", "Category"));
  const select = node("select", "");
  for (const [value, text] of ALBUM_CATEGORY_CHOICES) {
    const option = node("option", "", text); option.value = value;
    option.selected = String(album.manual_category || "") === value;
    select.append(option);
  }
  label.append(select); form.append(label);
  const actions = node("div", "album-category-actions");
  const cancel = node("button", "", "Cancel"); cancel.type = "button";
  cancel.addEventListener("click", () => $("workspaceDialog").close());
  const save = node("button", "album-category-save", "Move Album"); save.type = "submit";
  actions.append(cancel, save); form.append(actions);
  form.addEventListener("submit", event => {
    event.preventDefault();
    void saveAlbumCategory(album, select.value, save);
  });
  body.append(form); $("workspaceDialog").showModal(); select.focus();
}
function renderCandidateTypeChips() {
  if (artistArtworkActive()) return;
  for (const [hostId, dimension, rows] of [["candidateTypeChips", "type", CANDIDATE_TYPES], ["candidatePolicyChips", "policy", [["Acceptable", "Acceptable"], ["Strict", "Strict"]]], ["candidateRangeChips", "range", CANDIDATE_RANGES]]) {
    const host = $(hostId); clear(host);
    for (const [key, label] of rows) {
      const filterKey = candidateFilterKey(dimension, key);
      const disposition = state.candidateFilters.get(filterKey) || "neutral";
      const count = state.candidates.filter(candidate => candidateMatches(candidate, dimension, key)).length;
      const button = node("button", "filter-chip " + disposition); button.type = "button"; button.disabled = state.candidateFilterLocked;
      button.title = label + ": " + disposition + ". Click to cycle Included, Disregarded, Neutral.";
      button.append(node("span", "filter-dot", disposition === "included" ? "●" : "○"), node("span", "filter-label", label), node("span", "filter-count", String(count)));
      button.addEventListener("click", () => {
        if (state.candidateFilterLocked) return;
        const next = disposition === "neutral" ? "included" : disposition === "included" ? "disregarded" : "neutral";
        if (next === "neutral") state.candidateFilters.delete(filterKey);
        else state.candidateFilters.set(filterKey, next);
        renderCandidates();
      });
      host.append(button);
    }
  }
  const sourceChosen = !!state.activeSource;
  $("candidateIncludeSource").disabled = !sourceChosen || state.candidateFilterLocked;
  $("candidateDisregardSource").disabled = !sourceChosen || state.candidateFilterLocked;
}
function completedCompAlbumName(settings = activeMediaClassification()) {
  // The shared "ALL Artist Albums & COMP Complete" indicator defaults to
  // ARTIST. Only a verified COMP album may reuse it outside its assigned type.
  return keyNameRule(["ARTIST", "ALBUM", "COMP"], ["artist_complete"], settings);
}

function fallbackAlbumNameEvidence(album, tracks, expected = Number(album.tracks)) {
  const statuses = tracks.map(normalizedCompTrackStatus);
  const complete = expected > 0 && statuses.length === expected
    && tracks.every(compTrackVerified);
  return {
    complete,
    pending: tracks.some(compTrackNeedsArtwork),
    mismatched: statuses.includes("purple"),
    error: statuses.includes("check-error") || tracks.some(track => Boolean(track.checkError)),
  };
}

// Album detail may carry a different owner's art than the current Artist.
function albumMissingArtistArt(album, artist) {
  return album.applicable_artist_art == null
    ? Boolean(artist && !artist.portrait && !artist.banner)
    : album.applicable_artist_art && album.missing_artist_art === true;
}

function albumFileListName(album, artist = null, settings = activeMediaClassification()) {
  const status = String(album.status || "").toLowerCase();
  const fallback = Boolean(album.fallback || ["fallback", "misc-curated"].includes(album.library_group));
  const conditions = [];
  if (fallback) {
    const scoped = artist?.id != null && artist.id === state.artist?.id;
    const tracks = scoped ? artistCompAlbumTracks(album.id)
      : state.album?.id === album.id ? state.fallbackTracks || [] : [];
    const cached = state.fallbackAlbumNameEvidence?.get(album.id);
    const evidence = tracks.length ? fallbackAlbumNameEvidence(album, tracks, scoped ? tracks.length : Number(album.tracks))
      : !scoped && cached?.trackCount === Number(album.tracks)
        ? (cached.tracks ? fallbackAlbumNameEvidence(album, cached.tracks) : cached)
        : album.last_known_comp || null;
    if (evidence?.complete) return completedCompAlbumName(settings);
    if (evidence?.pending) conditions.push("comp_pending_artwork", "missing_art");
    if (evidence?.mismatched) conditions.push("embedding_issues");
    if (evidence?.error || ["error", "timeout"].includes(status)) conditions.push("incomplete_tracks");
  } else {
    // Both file lists need only NAME evidence. Avoid calculating every card's
    // dots, frame and banner whenever the album editor updates.
    if (albumEmbedFailed(album.id)) return classifyMediaState("album", ["incomplete_tracks"], settings);
    const source = String(album.cover_path || album.cover || "");
    const staticCover = album.static_cover_found ?? (Boolean(source) && album.cover_found !== false
      && source !== album.animated_cover && !/\.webp(?:$|[?#])/i.test(source));
    const embedded = albumHasVerifiedEmbeds(album);
    const complete = albumArtworkIsComplete(album, staticCover, embedded);
    const raw = rawMediaStatusKey(album);
    const processed = complete || raw === "processed" || raw === "albumsComplete";
    // Verified embeds with a still already meet the green completion rule.
    // WebP preferences only qualify pending albums. Animation alone is never a still.
    const webp = album.webp_found === true || album.animated_webp === true || Boolean(album.animated_cover);
    const requirePair = settings.webp?.album_name_cover_present;
    if (!complete && (!staticCover || raw === "bypassed" || (!requirePair && albumMissingArtistArt(album, artist))
        || (settings.webp?.album_name_missing_art && !webp && album.webp_found === false)))
      conditions.push("missing_art");
    if (staticCover && (complete || !requirePair || (webp && processed))) conditions.push("cover_present");
    if (status === "partial" || (!embedded && String(album.embedded_validation).toLowerCase() === "verified"))
      conditions.push("embedding_issues");
    if (complete) conditions.push("tracks_complete");
    if (!complete && ["incomplete", "timeout", "error"].includes(status)) conditions.push("incomplete_tracks");
  }
  return classifyMediaState("album", conditions, settings);
}

function applyAlbumFileListName(button, album, artist = null) {
  const name = albumFileListName(album, artist);
  button.dataset.mediaStatus = name.ui_status_key;
  const color = name.hex || "var(--text)";
  button.style.setProperty("--status-color", color);
  button.style.setProperty("--status-color-light", color);
}

function albumRow(album, child) {
  const shell = node("div", "album-row-shell" + (child ? " album-child-shell" : ""));
  const button = node("button", "library-row album-row" + (child ? " album-child" : "")); button.type = "button";
  button.dataset.albumId = String(album.id);
  const orbit = node("span", "status-orbit" + (selectedMedia(album) ? " selected" : ""), selectedMedia(album) ? "●" : "○"); button.append(orbit);
  applyAlbumFileListName(button, album, child ? state.artist : null);
  button.append(albumArtworkNode(album, "library-thumb", ""));
  const copy = node("span", "row-copy"); copy.append(node("strong", "", album.name), node("small", "", child ? album.tracks + " tracks" : album.artist_name)); button.append(copy);
  button.addEventListener("click", () => chooseAlbum(album.id));
  const categorize = node("button", "album-category-button" + (album.manual_category ? " manual" : ""), "⇄");
  categorize.type = "button";
  categorize.title = album.manual_category
    ? "Category override: " + albumCategoryLabel(album.manual_category)
    : "Move Album to another category";
  categorize.setAttribute("aria-label", "Move " + album.name + " to another category");
  categorize.addEventListener("click", event => {
    event.stopPropagation(); openAlbumCategoryDialog(album);
  });
  shell.append(button, categorize); return shell;
}

// COMP cards can have no static cover. Re-rendering progress must not
// request that same missing image on every tick. Allow a later retry.
const missingAlbumThumbnails = new Map();
function albumCardAnimation(album) {
  return album?.library_group === "artist" && !album.fallback && state.server?.animate_webp_preview
    ? album.animated_cover : null;
}
function albumCardSource(album) {
  if (album?.fallback || ["fallback", "misc-curated"].includes(album?.library_group)) return album.comp_thumbnail;
  return albumCardAnimation(album) || album?.cover;
}

// Animation is a display preference. An explicit candidate, edit or upscale
// owns the preview, and editableArtworkSource() retains the saved still.
function currentAlbumAnimation() {
  const album = state.album;
  if (state.editorMode !== "album" || !state.server?.animate_webp_preview || !album?.animated_cover ||
      state.selectedCover || state.reviewCleared || state.renderedPreview.album?.image ||
      activeArtworkDecision() || artEditor.squareEdited("album")) return null;
  return album.candidates?.find(item => item.image === album.animated_cover && item.animated);
}

function albumTileSource(album, small = false) {
  // Both lists and inactive cards use a still. When there is only a
  // WebP, the tile endpoint decodes its first frame.
  const src = album.animated_cover && album.library_group === "artist" && !album.fallback
    ? album.static_cover || album.cover || album.animated_cover : albumCardSource(album);
  if (!src) return src;
  if (!src.startsWith("/api/image/") && !src.startsWith("/api/album/thumbnail?")) return src;
  return src + (src.includes("?") ? "&" : "?") + "tile=" + (small ? "small" : "card");
}

// Keep one image element per card. Only an intersecting Artist card may
// replace its poster with the original. Never change album.cover or the
// selected artwork when the card scrolls out or the editor opens.
const albumMotion = (() => {
  const cards = new Map();
  let hidden = document.hidden;
  function play(img, visible) {
    const card = cards.get(img);
    if (!card) return;
    const active = visible && !hidden && img.isConnected && !img.closest("[hidden]");
    const next = active ? card.original : card.poster;
    if (img.getAttribute("src") === next) return;
    if (active) responsiveness.animation(next);
    img.src = next;
  }
  const observer = typeof IntersectionObserver === "undefined" ? null :
    new IntersectionObserver(entries => {
      for (const entry of entries)
        play(entry.target, entry.isIntersecting && entry.intersectionRatio > 0);
    }, {threshold: [0, 0.001]});
  function release(img) {
    observer?.unobserve(img);
    cards.delete(img);
    img.removeAttribute("src");
  }
  function sync() {
    for (const [img, card] of cards) {
      if (!img.isConnected) release(img);
      else if (!observer) {
        const bounds = img.getBoundingClientRect();
        play(img, bounds.bottom > 0 && bounds.top < innerHeight && bounds.right > 0 && bounds.left < innerWidth);
      } else if (img.getAttribute("src") === card.original && (hidden || img.closest("[hidden]"))) {
        play(img, false);
      }
    }
    // The adaptive workspace retains the editor between tasks. A hidden
    // original can be dropped without disturbing an edit or an upscale.
    for (const img of [$("selectedFrame").firstElementChild, $("albumPane").firstElementChild]) {
      if (img?.tagName !== "IMG") continue;
      const src = img.getAttribute("src");
      const original = img.dataset.albumWebp;
      if (!original || (src && src !== original)) continue;
      if (hidden || $("taskEditor").hidden || state.editorMode !== "album") {
        if (src) img.removeAttribute("src");
      } else if (!src && original === state.album?.animated_cover && state.server?.animate_webp_preview) {
        img.src = original;
      }
    }
  }
  function visibility(value) {
    hidden = value;
    if (hidden) observer?.disconnect();
    sync();
    if (!hidden) for (const img of cards.keys()) observer?.observe(img);
  }
  if (!observer) {
    let frame;
    const schedule = () => {
      frame ||= requestAnimationFrame(() => { frame = 0; sync(); });
    };
    window.addEventListener("scroll", schedule, {capture: true, passive: true});
    window.addEventListener("resize", schedule);
  }
  document.addEventListener("visibilitychange", () => visibility(document.hidden));
  window.addEventListener("pagehide", () => visibility(true));
  window.addEventListener("pageshow", () => visibility(document.hidden));
  function watch(img, original, poster) {
    cards.set(img, {original, poster});
    if (!hidden) observer?.observe(img);
  }
  return {watch, sync, release, get: img => cards.get(img)};
})();

function albumArtworkNode(album, className, alt, placeholderClass = className, eager = false, previous = null) {
  const placeholder = () => node("span", `${placeholderClass} album-artwork-placeholder`.trim(), "🎵");
  const source = albumTileSource(album, !!className);
  if (!source) return placeholder();
  const original = className ? null : albumCardAnimation(album);
  const motion = albumMotion.get(previous);
  const poster = imageSource(source);
  const reusable = motion ? motion.original === original && motion.poster === poster :
    !original && previous?.getAttribute("src") === poster && (!previous.complete || previous.naturalWidth > 0);
  if (reusable) {
    previous.alt = alt;
    return previous;
  }
  const thumbnail = typeof source === "string" && source.startsWith("/api/album/thumbnail?");
  if (thumbnail && missingAlbumThumbnails.get(source) > Date.now()) return placeholder();
  const artwork = image(source, className, alt, eager);
  if (original) albumMotion.watch(artwork, original, poster);
  artwork.addEventListener("error", () => {
    if (!artwork.hasAttribute("src")) return;
    const card = albumMotion.get(artwork);
    if (card) {
      if (artwork.getAttribute("src") !== card.original) return;
      albumMotion.release(artwork);
      artwork.src = card.poster;
      return;
    }
    if (thumbnail && artwork.isConnected) {
      missingAlbumThumbnails.set(source, Date.now() + 30000);
      if (missingAlbumThumbnails.size > 256) {
        missingAlbumThumbnails.delete(missingAlbumThumbnails.keys().next().value);
      }
    }
    artwork.replaceWith(placeholder());
  });
  return artwork;
}

function albumInCurrentArtistContext(albumId) {
  return !!state.artist?.albums?.some(album => album.id === albumId)
    || state.compAlbums.some(group => group.id === albumId);
}

function singleAlbumOverviewActive() {
  // Album rows inside the expanded Artist library are review targets, not a
  // navigation request.  Only the global Albums library owns the single-Album
  // overview contract.
  return state.libraryMode === "albums" && state.editorMode === "album" && !!state.album;
}

function albumBannerKind(album, artist) {
  const group = String(album?.library_group || "misc-undefined");
  const hasReleaseId = Boolean(String(album.album_mbid || "").trim());
  if (["fallback", "misc-curated"].includes(group)
      || (group === "misc-undefined" && !hasReleaseId)) return "compiled";
  if (group === "soundtracks" || album.soundtrack) return "soundtrack";
  if (group === "various-artists" || album.various_artists) return "various";
  if (album.featured) return "featuring";
  return "artist";
}
function albumPresentationGroup(album, artist) {
  const kind = albumBannerKind(album, artist);
  return {artist: 0, featuring: 1, soundtrack: 2, various: 3, compiled: 4}[kind] ?? 0;
}
function compareCompReportGroups(left, right) {
  // COMP folders are presented in the same newest-first direction as the
  // native overview. A large share of legacy COMP folders have no year, so
  // the title tie-breaker must also be descending instead of silently
  // reverting the browser report to ascending order.
  return (parseInt(right.year, 10) || 0) - (parseInt(left.year, 10) || 0)
    || String(right.name || "").localeCompare(String(left.name || ""), undefined, {sensitivity: "base"})
    || String(right.id || "").localeCompare(String(left.id || ""));
}
function albumDisplayBannerKind(album, artist, card = albumCardState(album, artist)) {
  return albumBannerKind(album, artist);
}
function artistCompAlbumTracks(albumId) {
  return (state.compGroups || []).find(group => group.id === albumId)?.tracks
    || (state.compAlbums || []).find(group => group.id === albumId)?.tracks || [];
}
// Job history is newest first. A later successful embed supersedes an
// earlier failed attempt, including one dismissed from Staging.
let albumEmbedErrors = new Set();
function albumEmbedFailed(id) { return albumEmbedErrors.has(id); }

function updateAlbumEmbedErrors(jobs) {
  const seen = new Set(), errors = new Set();
  for (const job of jobs) {
    const id = job.payload?.album_id;
    if (!id || seen.has(id) || job.kind !== "embed-album" || !["failed", "done"].includes(job.state)) continue;
    seen.add(id);
    if (job.state === "failed") errors.add(id);
  }
  const changed = errors.size !== albumEmbedErrors.size || [...errors].some(id => !albumEmbedErrors.has(id));
  albumEmbedErrors = errors;
  return changed;
}

// Share evidence only during one synchronous projection. A later verification,
// settings change or staged job must always get a fresh classification.
let cardProjection = null;
function albumCardState(album, artist, settings = activeMediaClassification()) {
  if (!cardProjection || artist !== state.artist || settings !== activeMediaClassification())
    return classifyAlbumCard(album, artist, settings);
  if (!cardProjection.has(album)) cardProjection.set(album, classifyAlbumCard(album, artist, settings));
  return cardProjection.get(album);
}
function classifyAlbumCard(album, artist, settings) {
  const rawStatus = String(album.status || "unprocessed").toLowerCase();
  const status = rawMediaStatusKey(album);
  const fallback = Boolean(album.fallback || ["fallback", "misc-curated"].includes(album.library_group));
  const compTracks = fallback && state.editorMode === "fallback" && state.album && state.album.id === album.id
    ? state.fallbackTracks || [] : fallback ? artistCompAlbumTracks(album.id) : [];
  // A cover.webp may be previewed but cannot satisfy a static cover.*.
  // The catalog sends this evidence separately from the preview URL.
  // Retain filename detection for older, non-indexed test/presentation data.
  const webp = !fallback && Boolean(album.webp_found);
  const staticCover = !fallback && albumHasStaticCover(album);
  const missingCover = !fallback && !staticCover;
  const missingArt = missingCover || albumMissingArtistArt(album, artist);
  const bypassed = status === "bypassed" || status === "artistBypass";
  // Missing cover art is yellow evidence. An unprocessed label alone
  // cannot manufacture the independent red Incomplete/Error state.
  const incomplete = fallback ? album.comp_report_error === true
    || compTracks.some(track => normalizedCompTrackStatus(track) === "check-error" || track.checkError)
    : ["incomplete", "timeout", "error"].includes(rawStatus);
  // cover_found is current filesystem evidence. It must outrank an old
  // unprocessed database label, while verified embedded-track evidence still
  // remains the only route to a green/complete Album.
  // Artwork inventory does not prove a SPLINED-processed Album.
  const processed = status === "processed" || status === "artistComplete";
  const embeddedValidation = String(album.embedded_validation || "unknown").toLowerCase();
  const embeddedKnown = embeddedValidation === "verified";
  const embeddedComplete = albumHasVerifiedEmbeds(album);
  const compAttention = fallback && compTracks.some(track => normalizedCompTrackStatus(track) === "purple");
  // Current cover + verified full embedded-track evidence is authoritative.
  // A stale unprocessed/incomplete database label must not make a completely
  // written Album or its Artist purple. Explicit bypass/review states remain
  // actionable and therefore retain their own classification.
  const explicitReview = rawStatus === "partial";
  const compEvidence = fallback ? fallbackAlbumNameEvidence(
    album, compTracks, state.editorMode === "fallback" ? Number(album.tracks) : compTracks.length
  ) : null;
  const failedEmbed = !fallback && albumEmbedFailed(album.id);
  const fullyComplete = fallback ? compEvidence.complete
    : !failedEmbed && albumArtworkIsComplete(album, staticCover, embeddedComplete);
  const incompleteEvidence = failedEmbed || (incomplete && !fullyComplete);
  const checkEmbedded = fallback ? compAttention : embeddedKnown && !embeddedComplete;
  const embeddedRetry = !fallback && processed && embeddedValidation === "retry";
  const embeddedPending = !fallback && processed && !embeddedKnown;
  const validating = !fallback && processed && embeddedValidation === "checking" && !missingCover;
  const pendingProcessing = fallback
    ? compTracks.some(track => displayedCompTrackStatus(track) === "blue")
    : !bypassed && !fullyComplete && status === "unprocessed" && Number(album.tracks) > 0;
  const pendingArtwork = fallback ? compEvidence.pending : pendingProcessing || (!fullyComplete && !bypassed
    && (missingCover || (Number(album.tracks) > 0 && (processed || checkEmbedded || incomplete || explicitReview))));
  const dotEvidence = {
    dot_default: missingCover,
    dot_comp_pending: Boolean(compEvidence?.pending),
    dot_mismatched: checkEmbedded || explicitReview,
    dot_cover_present: !fullyComplete && (staticCover || (settings.webp?.dot_cover_present && webp)),
    dot_animated_webp: album.animated_webp === true,
    dot_error: incompleteEvidence,
    dot_complete: fullyComplete,
  };
  const dotGroup = classificationDefinitions()?.groups.find(group => group.id === "album_dot");
  const dots = [];
  for (const row of classificationRows(dotGroup, settings)) {
    if (!dotEvidence[row.key]) continue;
    const colors = settings.disabled?.album_dot ? [classificationColor(row.key, "album_dot", 0, settings)] : (settings.colors?.[row.key] || []);
    if (colors.length) dots.push([colors[0], row.label, colors[1] || "", row.blinking === true, row.key]);
  }
  const conditions = [];
  if (!fallback && !staticCover) conditions.push("default_no_cover");
  if (compEvidence?.pending) conditions.push("comp_pending_artwork", "missing_art");
  if (!fallback && !fullyComplete && (missingArt || bypassed || (settings.webp?.album_name_missing_art && !webp)))
    conditions.push("missing_art");
  if (staticCover && (fullyComplete || !settings.webp?.album_name_cover_present || (webp && processed)))
    conditions.push("cover_present");
  if (checkEmbedded || explicitReview) conditions.push("embedding_issues");
  if (incompleteEvidence) conditions.push("incomplete_tracks");
  if (fullyComplete) conditions.push("tracks_complete");
  if ((processed || validating) && !fullyComplete) conditions.push("processed");
  const nameRule = fallback && fullyComplete ? completedCompAlbumName(settings)
    : classifyMediaState("album", failedEmbed ? ["incomplete_tracks"] : conditions, settings);
  // The overview has indexed completion evidence before any report thumbnail checks.
  const pendingCompCompletion = compTracks.some(track => compReportTrackPending(track)
    || (track.completed === false && normalizedCompTrackStatus(track) === "blue"));
  const frameApplicable = [
    missingCover && "frame_default",
    pendingCompCompletion && compAttention && "frame_comp_embedding",
    pendingCompCompletion && "frame_comp_pending",
    (checkEmbedded || explicitReview) && "frame_mismatched",
    incompleteEvidence && "frame_error",
    fullyComplete && "frame_complete",
  ].filter(Boolean);
  const frameKey = rankedClassification(failedEmbed ? ["frame_error"] : frameApplicable, settings);
  const frameColors = frameKey && settings.disabled?.album_frame ? [classificationColor(frameKey, "album_frame", 0, settings)] : (settings.colors?.[frameKey] || []);
  const frameRule = frameKey ? {condition: frameKey, colors: frameColors} : null;
  const frame = frameColors[0] || "transparent";
  const mixedFrame = frameColors.length === 2 ? frameColors.join("-") : "";
  return {dots, frame, frameRule, fullyComplete, processedEvidence: processed || fullyComplete, checkEmbedded, embeddingIssues: checkEmbedded || explicitReview, embeddedPending, embeddedRetry, validating, pendingArtwork, pendingProcessing, mixedFrame, bypassed, missingArt, missingCover, incomplete: incompleteEvidence, stateKey: nameRule.ui_status_key, nameColor: nameRule.hex};
}
function albumEmbedIsStaged(albumId) {
  const id = String(albumId || "");
  return !!id && state.embedQueue.some(item => String(item.id) === id && item.jobState === "staged");
}
function albumCardPresentation(cardState, stagedForEmbedding) {
  return {
    stagedIndicator: !!stagedForEmbedding,
    mixedFrame: stagedForEmbedding ? "orange-purple" : cardState.mixedFrame,
  };
}
function syncSelectedArtistStatus() {
  if (!state.artist) return "";
  const artist = state.artist;
  const listed = state.artists.find(item => String(item.id) === String(artist.id));
  const albums = artistOverviewAlbums(artist, false);
  const cards = albums.map(album => albumCardState(album, artist));
  const relevant = cards;
  const hasProcessingError = cards.some(card => card.incomplete);
  const hasAlbumCover = albums.some(album => !album.fallback && albumHasStaticCover(album));
  const missingArtistArt = artist.missing_artist_art ?? listed?.missing_artist_art ?? null;
  const missingAlbumArt = relevant.some(card => card.missingCover);
  const hasAlbumsRemaining = hasProcessingError || relevant.some(card => card.pendingProcessing);
  const hasEmbeddingIssues = relevant.some(card => card.embeddingIssues)
    || (relevant.some(card => card.embeddedPending || card.validating)
      && Boolean(artist.has_embedding_issues ?? listed?.has_embedding_issues));
  const indexedComplete = artist.all_albums_complete
    ?? (rawMediaStatusKey(artist) === "albumsComplete"
      || Boolean(listed && (listed.all_albums_complete ?? (rawMediaStatusKey(listed) === "albumsComplete"))));
  const cardsComplete = cards.length > 0 && cards.every(card => card.fullyComplete);
  const complete = !missingAlbumArt && !hasAlbumsRemaining && !hasEmbeddingIssues
    && !relevant.some(card => card.bypassed)
    && (indexedComplete || cardsComplete);
  const status = missingArtistArt === true ? "bypassed" : hasEmbeddingIssues ? "partial"
    : complete ? "albumsComplete" : hasProcessingError ? "incomplete"
      : hasAlbumsRemaining ? "unprocessed" : artist.list_status_key || listed?.list_status_key || rawMediaStatusKey(artist);
  const evidence = {
    status, missing_artist_art: missingArtistArt, has_missing_album_art: missingAlbumArt,
    has_albums_remaining: hasAlbumsRemaining, has_embedding_issues: hasEmbeddingIssues,
    all_albums_complete: complete,
  };
  const display = {...evidence, has_processing_error: hasProcessingError, has_album_cover: hasAlbumCover};
  Object.assign(artist, display);
  if (listed) Object.assign(listed, display);
  if (!artist.classification_observation || typeof missingArtistArt !== "boolean") return status;
  const pendingAlbum = (artist.albums || []).some(album =>
    artistAlbumNeedsEmbeddingCheck(album) && album.embedded_validation !== "verified");
  const pendingComp = (state.compAlbums || []).some(album =>
    artistCompAlbumTracks(album.id).some(track => ["checking", "check-error"].includes(normalizedCompTrackStatus(track))));
  if (missingArtistArt || complete
      || relevant.some(card => card.embeddingIssues || (!pendingComp && card.incomplete)
        || card.missingCover || card.bypassed)
      || (cards.length && !pendingAlbum && !pendingComp)) {
    const {status: _, ...classification} = evidence;
    if (listed) listed.last_known_classification = classification;
    const signature = JSON.stringify(classification);
    if (signature !== artist.classificationSignature) {
      artist.classificationSignature = signature;
      const revision = artist.classificationRevision = (artist.classificationRevision || 0) + 1;
      void api("/api/artist/classification", {
        method: "POST", headers: {"Content-Type": "application/json"}, keepalive: true,
        body: JSON.stringify({id: artist.id, observation: artist.classification_observation, revision, classification}),
      }).catch(() => {
        if (revision === artist.classificationRevision) delete artist.classificationSignature;
      });
    }
  }
  return status;
}
function renderAlbumCountSummary(albums, artist = state.artist) {
  const host = $("albumCount"); clear(host);
  const states = albums.map(album => albumCardState(album, artist));
  const completed = states.filter(card => card.fullyComplete).length;
  const validating = states.filter(card => card.validating).length;
  const inProcess = albums.length - completed - validating;
  host.className = "album-count-summary";
  host.style.setProperty("--album-complete-color", classificationColor("frame_complete", "album_frame"));
  host.style.setProperty("--album-process-color", classificationColor("album_name_cover_present", "key_name"));
  host.append(
    node("span", "album-count-shown", `${albums.length} shown`),
    node("span", "album-count-separator", "/"),
    node("span", "album-count-completed", `${completed} Completed`),
    node("span", "album-count-separator", "/"),
    node("span", "album-count-process", `${inProcess} in Process`),
  );
  if (validating) host.append(node("span", "album-count-separator", "/"), node("span", "album-count-validating", `${validating} Validating`));
  host.setAttribute("aria-label", `${albums.length} Albums shown, ${completed} Completed, ${inProcess} in Process${validating ? `, ${validating} validating` : ""}`);
}
function mediaStatusKeyProjection(albums, artist, settings = activeMediaClassification()) {
  const counts = mediaFilterProjection(settings).counts;
  const count = key => { if (key) counts.set(key, (counts.get(key) || 0) + 1); };
  for (const album of albums) {
    const card = albumCardState(album, artist, settings);
    for (const dot of card.dots) count(dot[4]);
    count(card.frameRule?.condition);
    const banner = albumDisplayBannerKind(album, artist, card);
    count(banner === "featuring" ? "featured_on" : banner);
  }
  const tracks = state.editorMode === "fallback" ? state.fallbackTracks
    : (state.compGroups || []).flatMap(group => group.tracks || []);
  for (const track of tracks || []) count(compClassificationKey(track, settings));
  return counts;
}

function renderAlbumStatusKey(albums, artist) {
  const key = classificationDefinitions();
  if (key) renderMediaClassificationTable($("albumStatusKey"), key, activeMediaClassification(),
    mediaStatusKeyProjection(albums, artist));
}

function renderMediaClassificationTable(host, key, settings, counts) {
  clear(host);
  const header = node("header", "album-key-heading");
  header.append(node("h3", "", key.title));
  host.append(header);
  const columns = node("div", "album-key-columns");
  for (const id of key.columns) {
    const group = key.groups.find(item => item.id === id);
    if (!group) continue;
    const column = node("div", "album-key-column");
    column.append(node("h4", "", group.column_label));
    const entries = classificationRows(group, settings);
    if (group.disable_key) entries.push({key: group.disable_key, label: group.disable_label, control: true});
    for (const definition of entries) {
      const id = definition.key;
      const banner = group.id === "banner" ? settings.banners?.[id] : null;
      const colors = banner ? [banner.letters] : definition.control ? ["#FFFFFF"] : settings.colors?.[id] || [];
      if (!colors.length) continue;
      const entry = node("div", "album-key-entry"), row = node("div", "album-key-row");
      entry.dataset.classificationId = id;
      const label = node("span", "album-key-label");
      const name = node("strong", "album-key-name");
      colors.forEach((color, index) => {
        if (index) name.append(node("span", "album-key-separator", " / "));
        const marker = node("span", banner ? "album-key-banner-sample" : "album-key-swatch");
        marker.style.backgroundColor = banner ? banner.background : color;
        if (banner) {
          marker.style.borderColor = banner.frame;
          marker.style.color = banner.letters;
          marker.textContent = "⚑";
        }
        const baseline = key.baseline_colors?.[id]?.[index];
        const captionText = group.id === "key_name"
          ? definition.control ? "OPTION" : (settings.types?.[id] || definition.type)
          : banner?.name || key.color_names[baseline || color.toUpperCase()] || color;
        const caption = node("span", "", String(captionText || "").toUpperCase());
        caption.title = color;
        caption.style.color = color;
        name.append(marker, caption);
      });
      label.append(name);
      row.append(label);
      if (!definition.control) row.append(node("b", "", String(counts.get(id) || 0)));
      entry.append(row, node("small", "", (definition.description || definition.label)
        + (definition.blinking ? " · BLINKING" : "")));
      column.append(entry);
    }
    columns.append(column);
  }
  host.append(columns);
}

function updateBiographyToggle() {
  const biography = $("artistBiography"), text = $("biographyText"), toggle = $("biographyToggle");
  if ($("overviewScene")) $("bannerBiography").textContent = state.biographyText;
  if (!biography.clientWidth) return;
  const lineHeight = parseFloat(getComputedStyle(biography).lineHeight);
  const maximumHeight = lineHeight * 5 + 1;
  biography.classList.remove("collapsed", "expanded");
  text.textContent = state.biographyText;
  toggle.hidden = true;
  const overflows = biography.scrollHeight > maximumHeight;
  toggle.hidden = !overflows;
  toggle.textContent = state.biographyExpanded ? "(less…)" : "(…more)";
  toggle.setAttribute("aria-expanded", String(state.biographyExpanded));
  if (!overflows) return;
  if (state.biographyExpanded) {
    biography.classList.add("expanded");
    text.textContent += " ";
    return;
  }

  // Fit the inline link with the text, including its width, within five lines.
  // Whole-word prefixes preserve readable endings and never cover biography text.
  const characters = Array.from(state.biographyText);
  const prefix = count => characters.slice(0, count).join("").replace(/\s+\S*$/, "").trimEnd();
  let low = 0, high = characters.length;
  while (low < high) {
    const middle = Math.ceil((low + high) / 2);
    text.textContent = prefix(middle) + " ";
    if (biography.scrollHeight <= maximumHeight) low = middle;
    else high = middle - 1;
  }
  text.textContent = prefix(low) + " ";
  biography.classList.add("collapsed");
}
function renderArtistBiography(artist, metadata) {
  const artistId = artist?.id || null;
  if (artistId !== state.biographyArtistId) {
    state.biographyArtistId = artistId;
    state.biographyExpanded = false;
  }
  state.biographyText = !artist ? "" : metadata?.biography
    || (!metadata || metadata.pending ? "Loading Artist biography…" : "No Artist biography available for " + artist.name + ".");
  $("biographyText").textContent = state.biographyText;
  // The related-profile link remains independent of the biography text.
  const block = $("artistBiography").parentElement;
  block.querySelector(".biography-related")?.remove();
  if (artist && metadata?.biography_related_id && metadata.biography_related_name) {
    const related = node("p", "biography-related", metadata.biography_related_name + "’s Artist profile can be found ");
    const link = node("a", "", "here");
    link.href = "#";
    link.addEventListener("click", event => {
      event.preventDefault();
      chooseArtist(metadata.biography_related_id);
    });
    related.append(link, ".");
    block.append(related);
  }
  requestAnimationFrame(updateBiographyToggle);
}
// Use the same enabled rules as the visible names and report rows. A lower
// rank wins across the Artist's Albums or tracks, independently per action.
function overviewActionColors(artist, albums) {
  const settings = activeMediaClassification();
  const groups = state.compGroups.length ? state.compGroups : state.compAlbums;
  const tracks = groups.flatMap(group => group.tracks || []);
  // The indexed Overview knows which tracks are pending before a report
  // checks their thumbnails. Do not infer missing artwork or a writer here.
  const trackKeys = tracks.map(track => {
    if (track.completed === false && displayedCompTrackStatus(track) === "blue" && !track.checkError)
      return "comp_default";
    return compClassificationKey(track, settings);
  });
  const comp = rankedClassification(trackKeys.filter(Boolean), settings);
  const albumKeys = albums.map(album => albumFileListName(album, artist, settings).key).filter(Boolean);
  const links = $("artistLinks").style;
  const listed = state.artists.find(item => item.id === artist.id);
  links.setProperty("--artist-rank", artistDisplayNameRule(listed || artist, settings).hex);
  links.setProperty("--album-rank", keyNameRule("ALBUM", albumKeys, settings).hex);
  links.setProperty("--comp-rank", comp && !settings.disabled?.comp_track ? classificationColor(comp, "comp_track") : "");
  $("displayQueue")?.style.setProperty("--stage-ready", settings.disabled?.comp_track ? "" : classificationColor("comp_complete", "comp_track"));
}
function renderHero() {
  // The adaptive workspace scrolls the outer page. Rebuilding the album
  // grid or report can briefly collapse it, clamping a long page to zero.
  const page = $(state.compReportVisible || state.editorMode === "fallback" ? "taskReport" : "taskOverview");
  const top = page?.scrollTop;
  const context = state.editorMode === "fallback" ? (state.album ? "fallback:" + state.album.id : "")
    : state.editorMode === "album" && state.album ? "album:" + state.album.id
    : state.artist ? "artist:" + state.artist.id : "";
  cardProjection = new Map();
  try { renderWithScrollMemory(["overviewContent", "albumGrid", "findView"], context, renderHeroContents); }
  finally { cardProjection = null; }
  if (top && page.scrollTop !== top) page.scrollTop = top;
}
function renderHeroPortrait(artist) {
  const current = $("heroPortrait");
  const source = String(typeof launchspace !== "undefined" ? launchspace.portrait(artist) : artist?.portrait || "").trim();
  if (source) {
    if (current.tagName === "IMG") {
      if (current.getAttribute("src") !== source) current.src = source;
      current.className = "hero-portrait";
      current.alt = artist.name + " artist image";
      return;
    }
    const replacement = criticalImage(source, "hero-portrait", artist.name + " artist image");
    replacement.id = "heroPortrait";
    current.replaceWith(replacement);
    return;
  }
  if (current.tagName === "DIV") {
    current.className = "hero-portrait placeholder";
    current.textContent = "♪";
    return;
  }
  const replacement = node("div", "hero-portrait placeholder", "♪");
  replacement.id = "heroPortrait";
  current.replaceWith(replacement);
}
function renderArtistInfoVisibility(artist = state.artist) {
  const banner = !!$("overviewScene");
  const toggle = $("artistInfoToggle");
  $("artistInfoRows").hidden = !banner && !state.artistInfoExpanded;
  if (banner) $("bannerBiography").hidden = !state.artistInfoExpanded;
  toggle.disabled = !artist;
  toggle.setAttribute("aria-controls", banner ? "bannerBiography" : "artistInfoRows");
  toggle.setAttribute("aria-expanded", String(state.artistInfoExpanded));
  toggle.setAttribute("aria-label", (state.artistInfoExpanded ? "Hide " : "Show ") +
    (banner ? "Artist biography" : "Artist information"));
}
function renderCompReportButtonState() {
  const button = $("compReportButton");
  const open = state.compReportVisible || state.compReportLoading;
  // An Album selected from the Artist overview still retains its Artist
  // context. Keep COMP Report available so finishing a cover edit does not
  // require selecting the Artist row again.
  const available = state.libraryMode === "artists" && !!state.artist;
  button.textContent = open ? "CLOSE REPORT" : "Comp Report";
  button.disabled = !available || state.compBusy || state.compReportLoading;
  button.title = state.libraryMode === "albums"
    ? "COMP Report is available from the Artists library"
    : !state.artist ? "Choose an Artist before opening COMP Report" : "";
}
const recentOverviewArtwork = new Map();
// Keep only the visible overview's rating state. The server resolves the
// remote Album again on save and checks the configured account's previous rating.
const albumRatings = (() => {
  let scope;
  const records = new Map();
  const stars = value => "★".repeat(value) + "☆".repeat(5 - value);
  const enabled = () => !!state.server?.navidrome_ratings;

  function show(record) {
    const {button, value, name} = record;
    button.textContent = stars(value?.rating || 0);
    button.title = (record.noRelease ? "Whole Album · " : "") + "Navidrome · " + (value ? value.rating + " of 5" : record.error || "Check Album rating");
    button.setAttribute("aria-label", "Rate " + name + " · " + button.title);
  }
  async function read(record) {
    const value = await api("/api/album/rating?id=" + encodeURIComponent(record.id), {cache:"no-store"});
    if (!value?.target || !Number.isInteger(value.rating) || value.rating < 0 || value.rating > 5)
      throw new Error("No verified Navidrome rating");
    record.value = value;
    show(record);
    return value;
  }
  async function open(record) {
    const host = dialog("Navidrome · " + record.name);
    const message = node("p", "subcopy", "Checking the configured account…");
    message.setAttribute("role", "status");
    host.append(message);
    const current = () => message.isConnected && $("workspaceDialog").open;
    let original;
    try {
      original = await read(record);
    } catch (error) { message.textContent = error.message; return; }
    if (!current()) return;
    const write = state.server?.mode === "write";
    const account = (record.noRelease ? "Whole Album · " : "") +
      (write ? "Shared Navidrome account" : "Navidrome · Read only");
    const options = node("div", "rating-stars");
    host.append(options);
    let selected = original.rating;
    const buttons = [];
    function pick(value) {
      selected = value;
      message.textContent = account + " · " + original.rating + " of 5" +
        (selected === original.rating ? "" : " → " + (selected ? selected + " of 5" : "Clear"));
      buttons.forEach((button, i) => {
        button.textContent = i < selected ? "★" : "☆";
        button.setAttribute("aria-pressed", String(i + 1 === selected));
      });
      save.disabled = !write || selected === original.rating;
    }
    for (let value = 1; value <= 5; value++) {
      const option = node("button", ""); option.type = "button"; option.disabled = !write;
      option.setAttribute("aria-label", value + (value === 1 ? " star" : " stars"));
      option.onclick = () => pick(value);
      options.append(option); buttons.push(option);
    }
    const reset = actionButton("Clear rating", () => pick(0), host);
    reset.disabled = !write;
    const save = actionButton("Save to Navidrome", async () => {
      if (!current() || state.server?.mode !== "write" || selected === original.rating) return;
      for (const control of [...buttons, reset]) control.disabled = true;
      message.textContent = "Saving rating…";
      try {
        const value = await post("/api/album/rating", {id:record.id, rating:selected,
          target:original.target, previous:original.rating});
        if (value.target !== original.target || value.rating !== selected) throw new Error("Rating not confirmed");
        record.value = value;
        show(record);
        if (current()) $("workspaceDialog").close();
        setStatus("Navidrome · " + record.name + " · " + value.rating + " of 5", "ready");
      } catch (error) {
        message.textContent = error.message;
        save.remove();
        record.value = null; record.error = error.message; show(record);
        setStatus(error.message, "error");
      }
    }, host);
    pick(selected);
  }
  function foot(album) {
    const footer = node("span", "album-card-foot", (album.year || "—").toString());
    const noRelease = !validMusicBrainzId(album.album_mbid);
    const style = noRelease ? "album-stars no-release" : "album-stars";
    if (!enabled()) {
      const outline = node("span", style, stars(0));
      outline.title = "Navidrome is not configured";
      outline.setAttribute("aria-label", outline.title);
      footer.append(outline);
      return footer;
    }
    const button = node("button", style);
    button.type = "button";
    button.dataset.ratingFor = String(album.id);
    const owner = state.artist || state.album;
    if (scope !== owner) { scope = owner; records.clear(); }
    const record = records.get(String(album.id)) || {id:album.id, name:album.name};
    record.button = button;
    record.noRelease = noRelease;
    records.set(String(album.id), record);
    button.onclick = () => runAction(() => open(record));
    footer.append(button);
    show(record);
    return footer;
  }
  return {foot, enabled};
})();

function albumGridArtwork(grid) {
  const current = new Map(Array.from(grid.children,
    card => [card.dataset.albumId, card.querySelector(".album-card-picture > img")]));
  for (const [id, image] of current) {
    if (!id || !image?.naturalWidth || !image.naturalHeight) continue;
    recentOverviewArtwork.delete(id);
    if (albumMotion.get(image)) continue;
    recentOverviewArtwork.set(id, image);
  }
  let pixels = Array.from(recentOverviewArtwork.values()).reduce(
    (total, image) => total + image.naturalWidth * image.naturalHeight, 0,
  );
  while (recentOverviewArtwork.size > 48 || pixels > 8_000_000) {
    const [id, image] = recentOverviewArtwork.entries().next().value;
    recentOverviewArtwork.delete(id);
    pixels -= image.naturalWidth * image.naturalHeight;
  }
  return new Map([...recentOverviewArtwork, ...current]);
}
let namedSimilarArtist = null;
let similarNameTimer;
function hideSimilarName() {
  clearTimeout(similarNameTimer);
  namedSimilarArtist?.setAttribute("aria-expanded", "false");
  namedSimilarArtist = null;
}
function showSimilarName(card, localId) {
  if (namedSimilarArtist === card && localId) {
    hideSimilarName();
    void chooseArtist(localId);
    return;
  }
  hideSimilarName();
  namedSimilarArtist = card;
  card.setAttribute("aria-expanded", "true");
  // Keep the entire name inside the horizontally scrolling strip at either edge.
  const strip = card.parentElement.getBoundingClientRect();
  const label = card.querySelector(".similar-name");
  label.style.maxWidth = strip.width + "px";
  label.style.marginLeft = "0";
  const box = label.getBoundingClientRect();
  label.style.marginLeft = (Math.max(0, strip.left - box.left) - Math.max(0, box.right - strip.right)) + "px";
  similarNameTimer = setTimeout(hideSimilarName, 3500);
}
document.addEventListener("pointerdown", event => {
  if (namedSimilarArtist && !namedSimilarArtist.contains(event.target)) hideSimilarName();
}, true);
document.addEventListener("keydown", event => { if (event.key === "Escape") hideSimilarName(); });
$("similarArtists").addEventListener("scroll", hideSimilarName, {passive: true});

function renderSimilarArtists(artist, metadata) {
  const row = $("similarArtists");
  const artistId = artist?.id || "";
  if (row.dataset.similarOwner !== artistId) {
    hideSimilarName();
    clear(row);
    row.dataset.similarOwner = artistId;
    row.scrollLeft = 0;
  }
  const recommendations = artist && Array.isArray(metadata?.similar) ? metadata.similar : [];
  const nameKey = name => String(name || "").normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
  const byIdentity = new Map();
  const entries = [];
  for (const recommendation of recommendations) {
    const item = typeof recommendation === "string" ? {name: recommendation} : recommendation;
    const name = String(item?.name || "").trim();
    if (!name || nameKey(name) === nameKey(artist.name)) continue;
    const local = state.artists.find(entry => item.local_id ? entry.id === item.local_id
      : (item.identity && (entry.identity === item.identity || entry.identity_aliases?.includes(item.identity)))
        || entry.name.toLocaleLowerCase() === name.toLocaleLowerCase());
    const localId = item.local_id || local?.id;
    if (localId === artistId) continue;
    const keys = ["name:" + nameKey(name)];
    if (localId) keys.push("local:" + localId);
    if (item.identity) keys.push("identity:" + item.identity);
    if (item.provider_id && !["-1", "0"].includes(String(item.provider_id))) keys.push("provider:" + item.provider_id);
    let entry = keys.map(key => byIdentity.get(key)).find(Boolean);
    if (!entry) {
      entry = {name, local, localId, images: []};
      entries.push(entry);
    } else {
      if (localId && !entry.localId) Object.assign(entry, {localId, local, name});
    }
    entry.images.push(item.image, item.image_fallback);
    for (const key of keys) byIdentity.set(key, entry);
  }
  let count = 0;
  for (const {name, local, localId, images} of entries) {
    // A freshly written portrait has a versioned URL. Prefer it over the
    // generic thumbnail URL in a previously loaded recommendation.
    const sources = [...new Set([local?.portrait, ...images].filter(Boolean).map(imageSource))];
    const key = JSON.stringify([name, localId, sources]);
    const previous = row.children[count++];
    // Retry failed images on fresh metadata, not on every UI repaint.
    if (previous?.similarKey === key && (!previous.failedMetadata || previous.failedMetadata === metadata)) continue;

    const card = node("button", "similar-card");
    card.similarKey = key;
    card.type = "button";
    card.classList.toggle("outside-library", !localId);
    card.setAttribute("aria-expanded", "false");
    card.setAttribute("aria-label", localId ? name + " · Show name, then tap again to open" : name + " · Outside library");
    card.addEventListener("click", () => showSimilarName(card, localId));
    card.addEventListener("blur", hideSimilarName);
    const initial = node("span", "similar-avatar", name.slice(0, 1).toUpperCase());
    card.append(initial, node("span", "similar-name", name));
    if (localId) {
      card.append(node("span", "similar-status", "●"));
    }
    if (previous) previous.replaceWith(card);
    else row.append(card);
    // Keep the initial visible until the image is ready. A late response
    // can only replace its own initial, never another Artist's portrait.
    if (sources.length) {
      const avatar = node("img", "similar-avatar");
      avatar.alt = name + " artist image";
      avatar.draggable = false;
      avatar.addEventListener("load", () => {
        avatar.onerror = null;
        initial.replaceWith(avatar);
      }, {once: true});
      avatar.onerror = () => {
        if (sources.length) avatar.src = sources.shift();
        else card.failedMetadata = metadata;
      };
      avatar.src = sources.shift();
    }
  }
  while (row.childElementCount > count) row.lastElementChild.remove();
  if (namedSimilarArtist && !row.contains(namedSimilarArtist)) hideSimilarName();
  if (artist && !metadata)
    row.append(node("p", "similar-unavailable loading", "Loading genuine Similar Artists…"));
  if (artist && metadata && !count)
    row.append(node("p", "similar-unavailable", metadata.similar_reason || metadata.reason || "No genuine Similar Artists were returned by the configured provider."));
}

function renderHeroContents() {
  renderCompReportButtonState();
  $("hero").classList.remove("neutral-album-overview-active");
  $("neutralAlbumOverview").hidden = true;
  if (state.editorMode === "fallback") { renderFallbackOverview(); return; }
  const albumOverview = singleAlbumOverviewActive();
  const neutralAlbumOverview = state.libraryMode === "albums" && !state.album;
  $("hero").classList.remove("fallback-overview");
  $("hero").classList.toggle("album-overview", albumOverview);
  $("hero").classList.toggle("neutral-album-overview-active", neutralAlbumOverview);
  $("neutralAlbumOverview").hidden = !neutralAlbumOverview;
  $("fallbackHelp").hidden = true;
  if (neutralAlbumOverview) {
    $("overviewHeading").textContent = "V/A OST Album Selection";
    document.querySelector(".meta-heading").textContent = "Completed V/A OST albums";
    const albums = completedVariousAlbums();
    $("neutralAlbumOverview").hidden = !!albums.length;
    $("albumStatusKey").hidden = true;
    renderAlbumCountSummary(albums, null);
    renderOverviewCards(albums, null, new Set(), state.libraryLoading
      ? "Loading V/A OST albums…" : "No completed V/A OST albums in this view.");
    $("overviewArtist").textContent = "";
    $("hero").style.backgroundImage = "none";
    $("hero").classList.remove("artist-art-background");
    $("albumStatusHelp").hidden = true;
    $("fallbackReport").hidden = true;
    document.querySelector(".overview-actions").hidden = true;
    return;
  }
  $("overviewHeading").textContent = albumOverview
    ? "V/A OST Album Overview"
    : "Artist Overview & Album Selection";
  $("albumStatusHelp").hidden = false;
  if (!state.compReportVisible) $("fallbackReport").hidden = true;
  document.querySelector(".overview-actions").hidden = false;
  document.querySelector(".meta-heading").textContent = albumOverview ? "Album" : "Albums";
  $("showAllAlbums").hidden = albumOverview;
  $("refreshArtistInfo").hidden = albumOverview;
  $("musicbrainzArtistButton").hidden = albumOverview;
  $("compReportButton").hidden = albumOverview;
  $("embedAllAlbums").textContent = albumOverview ? "EMBED Album" : "EMBED All Albums";
  const artist = albumOverview ? null : state.artist;
  const metadata = albumOverview ? null : state.artistMetadata;
  const artistGenres = metadata?.artist?.genres?.length ? metadata.artist.genres
    : metadata?.genres?.length ? metadata.genres : artist?.genres || [];
  $("artistName").textContent = artist?.name || "Select an artist";
  const album = state.album;
  renderOverviewContext(artist?.name || album?.artist_name, album);
  $("artistInfoArtist").textContent = artist?.name || "Choose an Artist";
  $("artistInfoAlbums").textContent = artist ? String(artist.albums.length) : "—";
  $("artistInfoStatus").textContent = artist?.status || "Choose an Artist";
  const artistMbid = String(artist?.mbid || "").trim();
  const artistMbidLink = $("artistInfoMbid");
  artistMbidLink.textContent = artistMbid || "Not indexed";
  if (artistMbid) externalLink(artistMbidLink, "https://musicbrainz.org/artist/" + encodeURIComponent(artistMbid));
  else artistMbidLink.removeAttribute("href");
  $("artistInfoGenres").textContent = artistGenres.slice(0, 6).join(" · ") || "Not available";
  $("artistInfoRoles").textContent = artist?.roles?.join(", ") || "Primary Artist";
  renderArtistInfoVisibility(artist);
  $("refreshArtistInfo").disabled = !artist;
  $("musicbrainzArtistButton").disabled = !artist?.name?.trim();
  renderArtistBiography(artist, metadata);
  $("similarSource").textContent = metadata?.similar?.length ? "· " + (metadata.source || "Provider")
    : metadata ? "· unavailable" : "· loading";
  renderSimilarArtists(artist, metadata);
  const genres = $("topGenres"); clear(genres);
  if (artist) {
    genres.append(
      node("strong", "top-genres-heading", "🎵 Artist & Featured Artists Top Genres"),
      node("span", "top-genres-copy", artistGenres.length ? artistGenres.join(" · ") : "Genres not tagged"),
    );
  }
  renderOverviewAlbumFacts(album, albumOverview);
  renderOverviewSongsAndGenresVisibility();
  const songs = metadata?.top_songs || [];
  const topSongs = $("topSongs"); clear(topSongs);
  if (artist) {
    topSongs.append(
      node("strong", "top-songs-heading", "Top Songs"),
      node("span", "top-songs-copy", songs.length ? songs.slice(0, 12).map((song, index) => (index + 1) + ". " + song).join("  ·  ")
        : "No top songs reported by Navidrome"),
    );
  }
  const heroArtwork = albumOverview ? state.album?.static_cover : artist?.banner || artist?.portrait;
  $("hero").style.backgroundImage = heroArtwork ? `url("${heroArtwork}")` : "none";
  $("hero").classList.toggle("artist-art-background", Boolean(artist && heroArtwork));
  renderHeroPortrait(artist);
  $("artistArtEntry").disabled = !artist;
  $("artistArtEntry").title = "Open Artist Art Enhancements";
  $("artistArtEntry").setAttribute("aria-label", $("partTabs") ? "Artist Art" : "Open Artist Art Enhancements");
  $("artistArtEntry").classList.toggle("active", !!artist && state.editorMode === "artist");
  const compIds = new Set(state.compAlbums.map(group => group.id));
  const albums = albumOverview && state.album
    ? [{...state.album, cover: state.album.static_cover || null, animated_cover: null}]
    : artistOverviewAlbums(artist);
  renderAlbumCountSummary(albums, artist);
  renderAlbumStatusKey(albums, artist);
  if (artist && $("artistLinks")) overviewActionColors(artist, albums);
  renderOverviewCards(albums, artist, compIds, albumOverview
    ? "Choose a V/A OST album to view its static cover."
    : "Choose an artist to view albums.");
  renderArtistCompReport();
}

function completedVariousAlbums(order = 0) {
  return state.albumsIndex.filter(album => !album.fallback && albumArtworkIsComplete(album))
    .sort((a,b) => (order !== 2 && (order ? 1 : -1) * ((Number(a.year) || 0) - (Number(b.year) || 0)))
      || compareAlbumTitles(a, b));
}
function renderOverviewCards(albums, artist, compIds, emptyMessage) {
  const grid = $("albumGrid"), previousArtwork = albumGridArtwork(grid);
  if (!albums.length) { grid.replaceChildren(node("p", "empty-copy", emptyMessage)); return; }
  const remaining = new Map();
  for (const child of [...grid.children]) {
    if (child.dataset.albumId) remaining.set(child.dataset.albumId, child);
    else child.remove();
  }
  const rated = albumRatings.enabled();
  let position = 0;
  for (const album of albums) {
    const id = String(album.id), old = remaining.get(id);
    const kindIsComp = compIds.has(album.id);
    const cardState = albumCardState(album, artist);
    const stagedForEmbedding = albumEmbedIsStaged(album.id);
    const kind = albumDisplayBannerKind(album, artist, cardState), bannerStyle = albumBannerStyle(kind);
    const signature = JSON.stringify([album.name, album.year, album.album_mbid, rated,
      kindIsComp, kindIsComp && state.compReportLoading, albumCardSource(album), imageSource(albumTileSource(album)),
      cardState, stagedForEmbedding, bannerStyle, mediaPolicyColor("orange"), mediaPolicyColor("purple")]);
    const slot = grid.children[position++] || null;
    if (old?.cardSignature === signature && (!rated || old.ratingOwner === (state.artist || state.album))
        && (!albumCardSource(album) || old.querySelector(".album-card-picture img"))) {
      remaining.delete(id);
      if (old !== slot) grid.insertBefore(old, slot);
      continue;
    }
    // Separate native controls let keyboard users focus the Album and its rating independently.
    const button = node(rated ? "div" : "button", "album-card windows-card");
    const open = rated ? node("button", "open-album") : button;
    open.type = "button";
    if (rated) open.setAttribute("aria-label", album.name);
    button.dataset.albumId = String(album.id);
    button.dataset.compAlbum = compIds.has(album.id) ? "true" : "false";
    open.disabled = compIds.has(album.id) && state.compReportLoading;
    button.cardSignature = signature;
    if (rated) button.ratingOwner = state.artist || state.album;
    if (cardState.frame !== "transparent") button.style.setProperty("--frame-color", cardState.frame);
    const cardPresentation = albumCardPresentation(cardState, stagedForEmbedding);
    const mixedFrame = cardPresentation.mixedFrame;
    button.classList.toggle("mixed-frame", !!mixedFrame);
    button.classList.toggle("staged", cardPresentation.stagedIndicator);
    if (mixedFrame) {
      const colors = stagedForEmbedding ? ["orange", "purple"] : cardState.frameRule.colors;
      button.style.setProperty("--mixed-frame-a", String(colors[0]).startsWith("#") ? colors[0] : mediaPolicyColor(colors[0]));
      button.style.setProperty("--mixed-frame-b", String(colors[1]).startsWith("#") ? colors[1] : mediaPolicyColor(colors[1]));
    }
    const presentedStatus = cardState.stateKey === "albumsComplete" ? "complete" : cardState.stateKey;
    button.setAttribute("aria-label", album.name + ", " + (album.year || "year unknown") + ", " + presentedStatus
      + (stagedForEmbedding ? ", staged for embedding" : ""));
    const bannerNode = node("span", "album-type-banner", bannerStyle.name); bannerNode.style.setProperty("--banner-bg", bannerStyle.background); bannerNode.style.setProperty("--banner-ink", bannerStyle.letters); bannerNode.style.borderColor = bannerStyle.frame;
    const body = node("span", "album-card-body");
    const picture = node("span", "album-card-picture");
    picture.append(albumArtworkNode(album, "", album.name + " cover", "album-placeholder", false,
      previousArtwork.get(String(album.id))));
    const dots = node("span", "album-status-dots"); for (const [color, tip, secondary, blinking] of cardState.dots) { const dot = node("span", blinking ? "classification-dot blinking" : "classification-dot", "●"); dot.style.setProperty("--dot-a", color); dot.style.setProperty("--dot-b", secondary || "transparent"); dot.style.color = color; dot.title = tip; dots.append(dot); }
    picture.append(dots);
    if (cardPresentation.stagedIndicator) {
      const staged = node("span", "album-staged-indicator", "●"); staged.title = "Staged for embedding";
      staged.style.setProperty("--staged-indicator-a", mediaPolicyColor("orange"));
      staged.style.setProperty("--staged-indicator-b", mediaPolicyColor("purple"));
      bannerNode.append(staged);
    }
    const albumName = node("strong", "", album.name);
    setClassificationLabel(albumName, cardState.nameColor);
    body.append(picture, albumName, albumRatings.foot(album));
    button.append(bannerNode, body);
    if (rated) button.append(open);
    button.addEventListener("click", event => {
      if (open.disabled || event.target.closest(".album-stars")) return;
      if (compIds.has(album.id)) openArtistCompReport(album.id);
      else chooseAlbum(album.id);
    });
    grid.insertBefore(button, slot);
    if (old) { old.remove(); remaining.delete(id); }
  }
  for (const card of remaining.values()) card.remove();
}

function renderOverviewContext(artist, album) {
  const context = $("overviewArtist");
  context.textContent = [artist, album?.name].filter(Boolean).join(" → ");
  if (album?.status === "processed") {
    context.append(node("span", "overview-processed", " → (processed)"));
  }
}
function renderOverviewAlbumFacts(album, albumOverview) {
  const facts = $(albumOverview ? "singleAlbumOverviewFacts" : "albumOverviewFacts");
  const inactiveFacts = $(albumOverview ? "albumOverviewFacts" : "singleAlbumOverviewFacts");
  clear(facts);
  clear(inactiveFacts);
  if (!album) return;
  if (albumOverview) {
    facts.append(node("strong", "overview-album-name", album.name));
  } else {
    const title = node("span", "overview-album-title", "(");
    title.append(node("strong", "overview-album-name", album.name), document.createTextNode(")"));
    facts.append(title);
  }
  const tracks = Number(album.tracks);
  if (!Number.isInteger(tracks) || tracks < 1) return;
  facts.append(node("span", "overview-tracks", `${tracks} Tracks`),
    node("span", "overview-track-divider", "/"));
  const embedded = Number(album.embedded);
  const known = album.embedded_validation === "verified" || album.embedded_classification_cached;
  if (!known || !Number.isInteger(embedded) || embedded < 0) {
    facts.append(node("span", "", "Embedded count unavailable"));
    return;
  }
  const tone = embedded >= tracks ? "complete" : embedded > 0 ? "partial" : "empty";
  facts.append(node("span", `overview-embedded ${tone}`, `${embedded} Embedded`));
}
function renderOverviewSongsAndGenresVisibility() {
  const visible = state.overviewSongsAndGenresVisible;
  $("topSongs").hidden = !visible;
  $("topGenres").hidden = !visible;
  $("showAllAlbums").textContent = $("overviewScene") ? "Artist Summary" : visible ? "Hide Songs & Genres" : "Show All";
  $("showAllAlbums").setAttribute("aria-expanded", String(visible));
}

function renderFallbackOverview() {
  const album = state.album;
  $("artistName").textContent = "";
  renderHeroPortrait(null);
  clear($("topGenres"));
  const checkErrors = state.fallbackTracks.filter(t => t.checkError || t.status === "check-error").length;
  const hero = $("hero");
  hero.classList.remove("album-overview", "artist-art-background");
  hero.classList.add("fallback-overview");
  hero.style.backgroundImage = "none";
  $("overviewHeading").textContent = "COMPILATION Fallback Track Embedding";
  renderOverviewContext(album?.artist_name, album);
  if (!album) {
    $("fallbackHelp").hidden = true;
    $("albumStatusHelp").hidden = true;
    $("albumStatusKey").hidden = true;
    document.querySelector(".overview-actions").hidden = true;
    document.querySelector(".meta-heading").textContent = "COMP Albums";
    clear($("albumCount"));
    const pending = state.pendingAlbumSelection;
    const loading = pending?.request === state.selectionRequest;
    const name = loading && state.albumsIndex.find(item => item.id === pending.id)?.name;
    const grid = $("albumGrid"); clear(grid);
    grid.append(node("p", "empty-copy fallback-empty-copy",
      loading ? `Loading COMP Report · ${name || "Selected album"}…` :
        state.libraryLoading ? "Loading Fallback Albums…" : "Select an Album in the Fallback list to open its COMP Report."));
    const report = $("fallbackReport"); clear(report); report.hidden = true;
    $("topSongs").textContent = "";
    return;
  }
  $("fallbackHelp").hidden = false;
  $("fallbackHelp").classList.toggle("expanded", state.fallbackHelpExpanded);
  $("fallbackHelpToggle").textContent = state.fallbackHelpExpanded ? "(less…)" : "(…more)";
  $("fallbackHelpToggle").setAttribute("aria-expanded", String(state.fallbackHelpExpanded));
  $("albumStatusHelp").hidden = false;
  document.querySelector(".overview-actions").hidden = true;
  document.querySelector(".meta-heading").textContent = "Albums";
  const reportAlbum = {...album, fallback: true, comp_report_error: checkErrors > 0};
  renderAlbumCountSummary([reportAlbum], state.artist);
  const grid = $("albumGrid"), previousArtwork = albumGridArtwork(grid);
  clear(grid);
  if (album) {
    const card = node("div", "album-card windows-card fallback-album-card");
    card.dataset.albumId = String(album.id);
    const cardState = albumCardState(reportAlbum, state.artist);
    if (cardState.frame !== "transparent") card.style.setProperty("--frame-color", cardState.frame);
    if (cardState.mixedFrame) {
      card.classList.add("mixed-frame");
      card.style.setProperty("--mixed-frame-a", cardState.frameRule.colors[0]);
      card.style.setProperty("--mixed-frame-b", cardState.frameRule.colors[1]);
    }
    const cover = node("span", "album-card-picture");
    cover.append(albumArtworkNode(album, "", album.name + " album card cover", "album-placeholder", true,
      previousArtwork.get(String(album.id))));
    const dots = node("span", "album-status-dots");
    for (const [color, tip, secondary, blinking] of cardState.dots) {
      const dot = node("span", blinking ? "classification-dot blinking" : "classification-dot", "●");
      dot.style.setProperty("--dot-a", color); dot.style.setProperty("--dot-b", secondary || "transparent");
      dot.style.color = color; dot.title = tip; dots.append(dot);
    }
    cover.append(dots);
    const body = node("span", "album-card-body");
    const albumName = node("strong", "", album.name);
    setClassificationLabel(albumName, cardState.nameColor);
    body.append(cover, albumName, albumRatings.foot(album));
    const compiled = albumBannerStyle(albumDisplayBannerKind(reportAlbum, state.artist, cardState)), banner = node("span", "album-type-banner", compiled.name);
    banner.style.setProperty("--banner-bg", compiled.background); banner.style.setProperty("--banner-ink", compiled.letters); banner.style.borderColor = compiled.frame;
    card.append(banner, body); grid.append(card);
  }
  renderAlbumStatusKey([reportAlbum], state.artist);
  renderCompWorkspace();
  $("topSongs").textContent = "";
}

// These report reads can overlap. Stopping them must not cancel queue jobs
// or start a fresh verification of the entire album.
const compReads = {checks: null, preview: null, renders: new Set(), local: null};

// Only interactive preview reads take priority. Never cancel a write, a
// verification or a provider job when switching the image being viewed.
async function postPreview(path, payload, signal) {
  const request = post(path, payload, {signal, priority: "high"});
  compReads.renders.add(request);
  try { return await request; }
  finally {
    compReads.renders.delete(request);
    if (!compReads.renders.size) compIcons.pump();
  }
}
// A report can have thousands of saved covers. Only give nearby icons a
// network slot, leaving room for the user's preview even on HTTP/1.1.
const compIcons = (() => {
  let observer = null;
  const waiting = new Set(), loading = new Set();
  function pump() {
    if (compReads.preview || compReads.renders.size) return;
    for (const icon of waiting) {
      if (loading.size >= 2) return;
      waiting.delete(icon);
      if (!icon.isConnected || icon.parentElement.hidden) continue;
      observer?.unobserve(icon);
      loading.add(icon);
      icon.onload = icon.onerror = () => {
        loading.delete(icon);
        icon.onload = icon.onerror = null;
        pump();
      };
      icon.src = icon.dataset.compSrc;
    }
  }
  function observe(icon) {
    if (typeof IntersectionObserver === "undefined") {
      waiting.add(icon);
      queueMicrotask(pump);
      return;
    }
    observer ??= new IntersectionObserver((entries, owner) => {
      if (owner !== observer) return;
      for (const {target, isIntersecting} of entries) {
        if (isIntersecting && target.isConnected && !target.hasAttribute("src")) waiting.add(target);
        else waiting.delete(target);
      }
      pump();
    }, {root: $("fallbackReport"), rootMargin: "100px 0px"});
    observer.observe(icon);
  }
  function create(art, track) {
    if (!art) return node("span", "track-symbol", compTrackVerified(track) ? "✓" : "♪");
    if (!art.startsWith("/api/fallback/thumbnail?")) return image(art, "track-cover", "");
    const icon = node("img", "track-cover");
    icon.alt = ""; icon.draggable = false; icon.fetchPriority = "low";
    icon.dataset.compSrc = art;
    if (!track.checkStopped) observe(icon);
    return icon;
  }
  function forget(icon) {
    if (!icon?.dataset.compSrc) return;
    observer?.unobserve(icon);
    waiting.delete(icon);
    if (loading.delete(icon)) {
      icon.onload = icon.onerror = null;
      icon.removeAttribute("src");
      queueMicrotask(pump);
    }
  }
  function reset() {
    observer?.disconnect();
    observer = null;
    waiting.clear();
    for (const icon of loading) forget(icon);
  }
  return {observe, create, forget, pump, reset};
})();

function abortCompChecks() {
  const checks = compReads.checks;
  if (!checks) return;
  compReads.checks = null;
  checks.controller.abort();
  for (const {track} of checks.targets) {
    if (!track.checking) continue;
    delete track.checking;
    track.checkStopped = true;
  }
}
function abortCompReads() {
  compRowView = null;
  clearLocalCount();
  abortCompChecks();
  compReads.preview?.controller.abort();
  compReads.preview = null;
  compIcons.reset();
}
function stopCompReads() {
  const checking = !!compReads.checks;
  abortCompReads();
  renderCompWorkspace();
  setStatus(checking ? "Artwork checks stopped · Resume checks to continue" : "Track preview stopped");
}

async function readCompPreview(albumId, key) {
  if (compReads.preview?.albumId === albumId && compReads.preview.key === key)
    return compReads.preview.result;
  cancelArtworkPreviewRender();
  compReads.preview?.controller.abort();
  const controller = new AbortController();
  const request = api("/api/fallback/track?id=" + encodeURIComponent(albumId)
    + "&key=" + encodeURIComponent(key), {signal: controller.signal, priority: "high"});
  const result = request.then(track => controller.signal.aborted ? null : track, error => {
    if (!controller.signal.aborted) throw error;
    return null;
  });
  compReads.preview = {albumId, key, controller, request, result};
  displayProfiles.syncStop();
  try {
    return await result;
  } finally {
    if (compReads.preview?.controller === controller) {
      compReads.preview = null;
      displayProfiles.syncStop();
      setTimeout(compIcons.pump, 0);
    }
  }
}

// Keep in-flight evidence, but don't refill the queue or redraw the report
// over a pending selection. Preview errors belong to readCompPreview.
async function* compStatusBatches(targets, current, signal) {
  for (let offset = 0; offset < targets.length; offset += 3) {
    while (current() && (compReads.preview || compReads.renders.size))
      await Promise.allSettled(compReads.preview ? [compReads.preview.request] : compReads.renders);
    if (!current()) return;
    const batch = targets.slice(offset, offset + 3);
    const results = await Promise.allSettled(batch.map(({albumId, track, trackKey}) =>
      api("/api/fallback/track-status?id=" + encodeURIComponent(albumId)
        + "&key=" + encodeURIComponent(trackKey ?? track.key), {signal, priority: "low"})));
    while (compReads.preview) await compReads.preview.request.catch(() => {});
    if (!current()) return;
    yield {batch, results};
  }
}

async function checkCompTracks(targets, isCurrent, onBatch, overview = false) {
  // Overview checks are background work and never own the report controls.
  const controller = new AbortController();
  if (!overview) {
    clearLocalCount();
    abortCompChecks();
    compReads.checks = {controller, targets};
    for (const {track} of targets) {
      delete track.checkStopped;
      track.checking = true;
    }
    renderCompWorkspace();
    displayProfiles.syncStop();
  }
  const current = () => !controller.signal.aborted && isCurrent();
  try {
    for await (const {batch, results} of compStatusBatches(targets, current, controller.signal)) {
      if (!current()) return false;
      results.forEach((result, index) => {
        const {track} = batch[index];
        if (!overview && !track.checking) return;
        applyCompTrackStatus(track, result.status === "fulfilled" ? result.value
          : {status: "check-error", repairable: false, checkError: result.reason?.message || "Thumbnail validation failed"});
      });
      onBatch(batch.map(item => item.track));
    }
    return current();
  } finally {
    if (compReads.checks?.controller === controller) {
      compReads.checks = null;
      displayProfiles.syncStop();
    }
  }
}

async function probeFallbackStatuses({resume = false} = {}) {
  const request = ++state.fallbackStatusRequest, albumId = state.album?.id;
  const tracks = state.fallbackTracks;
  if (!albumId || state.editorMode !== "fallback") return;
  if (!tracks.length) {
    setStatus("COMP report ready · 0 tracks · 0 verified");
    return;
  }
  const targets = tracks.filter(track => !resume || track.checkStopped).map(track => ({albumId, track}));
  const isCurrent = () => request === state.fallbackStatusRequest && albumId === state.album?.id
    && state.editorMode === "fallback" && tracks === state.fallbackTracks;
  state.fallbackAlbumNameEvidence.set(albumId, {tracks, trackCount: Number(state.album.tracks)});
  const completed = await checkCompTracks(targets, isCurrent, patchCompChecks);
  if (!completed || !isCurrent()) return;
  refreshCompLibraryStatus(); renderHero();
  countLocalMatches();
  const failures = tracks.filter(track => track.checkError).length;
  const validated = tracks.filter(compTrackVerified).length;
  setStatus(`COMP report ready · ${state.fallbackTracks.length} tracks · ${validated} verified${failures ? ` · ${failures} retry needed` : ""}`, failures ? "error" : "ready");
}

async function saveCompArtwork(targets, artistId, retry = false) {
  if (state.launchActive || state.compBusy || state.writePending || activeLaunchJobs().length) return;
  const selection = state.selectionRequest, report = state.compReportRequest, album = state.album?.id;
  const current = () => selection === state.selectionRequest
    && (artistId ? state.artist?.id === artistId && report === state.compReportRequest
    : album === state.album?.id && state.editorMode === "fallback");
  state.compBusy = true;
  renderHero();
  try {
    setStatus(`Saving ${targets.length} existing COMP tracks…`, "busy");
    const results = await post("/api/fallback/save-existing-artwork", {
      artist_id: artistId, tracks: targets, musicbrainz_retry: retry, accept_existing: !retry,
    });
    if (!current()) return;
    const saved = results.filter(result => result.saved).length;
    const resized = results.filter(result => result.resized).length;
    const accepted = results.filter(result => result.operator_accepted).length;
    const skipped = results.filter(result => !result.saved);
    for (const result of results) {
      const track = compReportGroups().find(group => group.id === result.album_id)?.tracks.find(t => t.key === result.track_key);
      if (!result.saved && result.album_cover_match && track) {
        assignVisibleCompTrackStatus(result.album_id, result.track_key, {
          status: track.status, repairable: false, album_cover_match: true, save_existing_sha256: "",
        });
      } else if (track && result.shared_front_sha256) {
        track.shared_front_sha256 = result.shared_front_sha256;
        delete track.saveError;
        delete track.saveMusicBrainzRetry;
      } else if (track && !result.saved) {
        track.saveError = result.reason || "Could not verify the saved artwork";
        track.saveMusicBrainzRetry = result.musicbrainz_retry;
      }
      if (result.saved) assignVisibleCompTrackStatus(result.album_id, result.track_key, {
        status: "green", repairable: false, save_existing_sha256: "", cover_match_sha256: result.cover_match_sha256,
        ...(result.resized ? {width: result.width, height: result.height, side: result.width,
          bytes: result.bytes, artwork_sha256: result.artwork_sha256} : {}),
      });
    }
    if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
    renderReview();
    const finished = !skipped.length && saved === targets.length && displayProfiles.finishCompResults();
    if (finished && artistId && current() && state.compReportVisible) {
      state.compPreferredAlbum = null;
      state.compAlbums = state.compGroups;
      displayProfiles.returnToArtist();
    }
    setStatus(`Saved ${saved} COMP track${saved === 1 ? "" : "s"}`
      + (resized ? ` · ${resized} resized` : "")
      + (accepted ? ` · ${accepted} accepted without verified credits` : "")
      + (skipped.length ? ` · ${skipped.length} skipped · ${skipped[0].reason}`
        : finished ? " · COMP Report complete" : ""),
    skipped.length ? "error" : "ready");
  } catch (error) { if (current()) setStatus(error.message || "Unable to save this COMP report", "error"); }
  finally { state.compBusy = false; renderLibrary(); renderHero(); renderCandidates(); renderProcessingStatus(); }
}

async function resetCompCoverMatches(targets, artistId) {
  if (compReviewLocked() || compReads.preview || !targets.length || state.compFilter !== "coverMatch") return;
  const name = artistId ? state.artist.name : state.album.name;
  const count = targets.length;
  if (!window.confirm(`Reset ${count} cover match${count === 1 ? "" : "es"} in ${name}?\n\n` +
      "The matching tracks in this search will move to Needs art, including matches in collapsed albums. " +
      "Music files and embedded images stay unchanged. Choose Reapply Matching there when ready.")) return;
  const selection = state.selectionRequest, report = state.compReportRequest;
  state.compBusy = true;
  renderHero();
  try {
    setStatus(`Rechecking ${targets.length} cover matches…`, "busy");
    const result = await post("/api/fallback/reset-cover-matches", {artist_id: artistId, tracks: targets, confirmed: true});
    for (const {album_id, track_key, sha256} of targets) {
      assignVisibleCompTrackStatus(album_id, track_key, {
        status: "blue", completed: false, repairable: false, save_existing_sha256: "", cover_match_sha256: "",
        thumbnail: result.thumbnails[sha256], reapply_matching: true, album_cover_match: true,
      });
    }
    if (!artistId) artistCompReportCache = {artistId: "", groups: null, promise: null};
    else for (const id of new Set(targets.map(t => t.album_id))) state.fallbackAlbumNameEvidence.delete(id);
    if (selection !== state.selectionRequest || report !== state.compReportRequest) return;
    state.compFilter = "needsArt";
    $("fallbackReport").scrollTop = 0;
    if (artistId) syncSelectedArtistStatus();
    renderReview();
    countLocalMatches();
    setStatus(`Reopened ${result.reopened} track${result.reopened === 1 ? "" : "s"} · Choose Reapply Matching in Needs art`);
  } catch (error) { setStatus(error.message || "Unable to reset cover matches", "error"); }
  finally { state.compBusy = false; renderLibrary(); renderHero(); renderCandidates(); renderProcessingStatus(); }
}

function renderArtistCompReport() {
  if (state.editorMode === "artist" && state.compReportVisible) renderCompWorkspace();
  else $("fallbackReport").hidden = true;
}

function compReviewSearching() {
  if (!compContextActive() || state.launchStopping || state.queuedDecision) return false;
  const jobs = activeLaunchJobs().filter(job => job.kind === "comp");
  return state.launchActive || (jobs.length > 0 && !jobs.some(job => job.state === "waiting"));
}

function compTrackVerified(track) {
  return track.completed === true && !track.checkError && !track.checking && !track.checkStopped && !track.saveError &&
    displayedCompTrackStatus(track) === "green";
}
function compCoverMatch(track) {
  return !!(track.cover_match_sha256 || track.sharedFront) && !track.reapply_matching &&
    !track.checking && !track.checkStopped && !track.checkError;
}
// All tracks is the inventory. The work queue excludes cover matches
// until explicitly reset and drops verified tracks on readback.
function compNeedsArt(track) {
  return !track.checking && !track.checkStopped && !track.checkError &&
    ["blue", "purple"].includes(track.status) && !compCoverMatch(track);
}
function compReportGroups() {
  if (state.editorMode === "artist" && state.compReportVisible) return state.compGroups;
  if (state.editorMode === "fallback" && state.album)
    return [{id: state.album.id, name: state.album.name, tracks: state.fallbackTracks}];
  return [];
}
function compReportProgress(groups) {
  const tracks = groups.flatMap(group => group.tracks);
  const verified = tracks.filter(compTrackVerified).length;
  const remaining = tracks.length - verified;
  const complete = !remaining && groups.length > 0 && groups.every(g => g.tracks.length);
  return {tracks, verified, remaining, complete};
}
function compReviewLocked() {
  return state.compBusy || state.writePending || state.launchActive || state.launchStopping ||
    state.queuedDecisionPending || !!activeArtworkDecision() || activeLaunchJobs().length > 0;
}
// Artist Overview uses the All Tracks editor even when the list is filtered.
function usesAllTracksEditor() {
  return state.compFilter === "allTracks" || (state.editorMode === "artist" && state.compReportVisible);
}
// Only an individual search owned by this editor can be stopped by
// navigation. Never interrupt a write, batch, or another report's review.
function allTracksSearchId() {
  if (!usesAllTracksEditor() || state.compBusy || state.writePending || state.pendingCompWrite ||
      state.queuedDecisionPending || state.launchStopping) return null;
  const selected = currentCompSelectionScope();
  if (!selected) return null;
  const jobs = activeLaunchJobs();
  const job = jobs.length === 1 && jobs[0];
  if (!job || job.kind !== "comp" || job.id !== state.reviewJobId ||
      (state.queuedDecision && state.queuedDecision.jobId !== job.id)) return null;
  const payload = job.payload;
  return payload?.track_keys?.length === 1 && !payload.comp_review_id && !payload.local_matches &&
    payload.track_keys[0] === selected.track_key && payload.album_id === selected.album_id &&
    (payload.artist_id || "") === selected.artist_id ? job.id : null;
}
function discardCompEdits() {
  cancelArtworkPreviewRender();
  clearCompDerivedPreview();
  state.compUpload = null;
  state.fx.comp = {};
  delete state.fit.comp;
}
function compTrackTitle(track) {
  return track.title || track.file?.replace(/\.[a-z0-9]{2,5}$/i, "") || "Untitled track";
}
function compRowLabel(track) {
  if (track.checking) return "Checking";
  if (track.checkStopped) return "Not checked";
  if (track.checkError || track.status === "check-error") return "Check failed";
  if (compCoverMatch(track)) return track.sharedFront ? "Shared artwork · Review" :
    compTrackVerified(track) ? "Verified · Cover Match" : "Cover Match";
  if (track.saveError) return "Needs review";
  if (track.skipped && !compTrackVerified(track)) return "Skipped";
  if (compTrackVerified(track)) return "Verified";
  if (track.status === "purple") return track.repairable ? "Repair needed" : "Check artwork";
  if (track.reapply_matching) return "Ready to rematch";
  if (track.save_existing_sha256) return track.side && (track.width !== track.side || track.height !== track.side)
    ? "Resize on save" : "Ready to save";
  return compTrackNeedsArtwork(track) ? "Needs art" : compTrackStatusLabel(track) || "Pending";
}
function compAtPreferredSize(track) {
  return !!track.save_existing_sha256 && !!track.side && track.width === track.side && track.height === track.side;
}
function markSharedCompFronts(groups) {
  // Use all checked rows in each album, even when the user filters the
  // report. The server also inspects siblings outside an Artist report.
  for (const {tracks} of groups) {
    const artists = new Map(), shared = new Set();
    for (const track of tracks) {
      const digest = track.save_existing_sha256 || track.front_sha256;
      const artist = (track.artist || "").trim().toLowerCase().replace(/\s+/g, " ");
      if (!artist || !digest || track.checking || track.checkError || track.checkStopped) continue;
      if (artists.has(digest) && artists.get(digest) !== artist) shared.add(digest);
      else artists.set(digest, artist);
    }
    for (const track of tracks) {
      const digest = track.save_existing_sha256;
      track.sharedFront = !!digest && !track.reapply_matching && !track.cover_match_sha256 &&
        !compAtPreferredSize(track) && !compTrackVerified(track) &&
        (shared.has(digest) || track.shared_front_sha256 === digest);
    }
  }
}
function compSaveTargets(groups) {
  // Save COMP can recheck all eligible covers. MusicBrainz Retry is limited
  // to temporary failures from that save, with the same digest checks.
  const targets = [], retryTargets = [];
  let retryInfo = null;
  markSharedCompFronts(groups);
  for (const group of groups) for (const track of group.tracks) {
    const status = displayedCompTrackStatus(track);
    const repair = status === "purple" && track.repairable;
    if (track.checking || track.checkStopped || track.checkError || track.skipped || track.reapply_matching ||
        compCoverMatch(track) || track.album_cover_match || track.sharedFront ||
        (status !== "blue" && !repair) || !track.save_existing_sha256) continue;
    const target = {album_id: group.id, track_key: track.key, sha256: track.save_existing_sha256};
    if (repair) target.repair = true;
    targets.push(target);
    const info = track.saveMusicBrainzRetry;
    if (info) {
      retryTargets.push(target);
      if (!retryInfo || info.retry_at > retryInfo.retry_at) retryInfo = info;
    }
  }
  return {targets, retryTargets, retryInfo};
}
function inspectCompTrack({group, track}) {
  $("taskReport").classList.remove("show-tracks"); $("showTracks").textContent = "Tracks";
  const current = currentCompSelectionScope();
  if (current?.album_id === group.id && current.track_key === track.key) return;
  const searchId = allTracksSearchId();
  if (compReviewLocked() && !searchId) return;
  runAction(async () => {
    if (searchId) {
      const selection = state.selectionRequest, report = state.compReportRequest;
      await stopCandidateWork(job => job.id === searchId);
      if (selection !== state.selectionRequest || report !== state.compReportRequest || compReviewLocked()) return;
    }
    await runProcessingCommand("Loading track artwork…", async () => {
      if (state.compReportVisible) {
        state.compPreviewMode = true;
        await selectArtistCompTrack(group.id, track.key, false);
      } else {
        state.fallbackPreviewMode = true;
        await selectFallbackTrack(track.key, true, false);
      }
    });
  });
}

// Keep the same buttons during probes so an update cannot swallow a tap or
// move the list. The editor lives alongside this list and never inside it.
let compRowView = null;
function paintCompRow(entry) {
  const {row, track, group, current} = entry;
  const art = compPreviewSource((current && (state.compReportVisible ? state.compTrack : state.fallbackTrack)?.image)
    || track.thumbnail || track.image);
  const label = compRowLabel(track);
  const signature = JSON.stringify([group.id, track.key, current, label, track.status, track.saveError, track.checkError]);
  const previous = row.firstElementChild;
  const sameArt = (previous?.dataset.compSrc || previous?.getAttribute("src")) === (imageSource(art) || null);
  if (sameArt && previous?.dataset.compSrc && !previous.hasAttribute("src") && !track.checkStopped)
    compIcons.observe(previous);
  if (row.dataset.signature === signature && sameArt) return;
  row.dataset.signature = signature;
  row.className = "fallback-track" + (current ? " selected" : "");
  row.removeAttribute("style");
  row.setAttribute("aria-current", String(current));
  row.title = track.saveError || track.checkError || track.file;
  applyCompTrackPalette(row, track);
  if (!sameArt) compIcons.forget(previous);
  const icon = sameArt && art ? previous : compIcons.create(art, track);
  row.replaceChildren(icon, node("span", "fallback-track-file", compTrackTitle(track)),
    node("span", "fallback-track-status", [track.artist, label].filter(Boolean).join(" · ")));
}

function compRowMatches(entry, view) {
  return (view.filter === "coverMatch" ? entry.cover : view.filter !== "needsArt" || entry.needsArt)
    && (!view.needle || entry.search.includes(view.needle));
}

function compRowNavigation({selected, visible, busy}) {
  const position = visible.indexOf(selected);
  if ($("trackEmpty").hidden !== !!visible.length) $("trackEmpty").hidden = !!visible.length;
  if ($("trackSteps").hidden !== (position < 0)) $("trackSteps").hidden = position < 0;
  const count = `${position + 1} / ${visible.length}`;
  if ($("trackPosition").textContent !== count) $("trackPosition").textContent = count;
  const locked = busy && !allTracksSearchId();
  const first = locked || position <= 0, last = locked || position < 0 || position >= visible.length - 1;
  if ($("previousTrack").disabled !== first) $("previousTrack").disabled = first;
  if ($("nextTrack").disabled !== last) $("nextTrack").disabled = last;
  $("previousTrack").onclick = () => inspectCompTrack(visible[position - 1]);
  $("nextTrack").onclick = () => inspectCompTrack(visible[position + 1]);
  if ($("showTracks").hidden !== !selected) $("showTracks").hidden = !selected;
  return {selected, visible, next: visible.find(entry => !entry.verified)};
}

function filterCompRows(view, needle) {
  view.needle = needle;
  view.filter = state.compFilter;
  view.visible = [];
  for (const section of view.sections) {
    const {album, group} = section;
    section.folded = !needle && (view.artist ? state.compCollapsed.has(group.id) : !state.fallbackReportExpanded);
    if (album.getAttribute("aria-expanded") !== String(!section.folded))
      album.setAttribute("aria-expanded", String(!section.folded));
    const arrow = section.folded ? "›" : "⌄";
    if (album.firstElementChild.textContent !== arrow) album.firstElementChild.textContent = arrow;
    section.matches = 0;
    for (const entry of section.rows) {
      entry.match = compRowMatches(entry, view);
      if (entry.match) { view.visible.push(entry); section.matches++; }
      const hidden = !entry.match || section.folded;
      if (entry.row.hidden !== hidden) entry.row.hidden = hidden;
    }
    if (album.hidden !== !section.matches) album.hidden = !section.matches;
  }
  return compRowNavigation(view);
}

function updateNextTrack(view, next) {
  view.next = next;
  const button = $("reviewNext");
  const label = next ? "Open · " + compTrackTitle(next.track) : "";
  if (button.hidden !== (!next || view.busy)) button.hidden = !next || view.busy;
  if (button.disabled !== view.busy) button.disabled = view.busy;
  if (button.textContent !== label) button.textContent = label;
  button.onclick = next ? () => inspectCompTrack(next) : null;
}

function searchCompRows() {
  const view = compRowView;
  // Cover Match and reset rows own filtered, digest-bound actions. Refresh
  // those targets synchronously before a click can use the previous search.
  if (!view || view.filter !== state.compFilter || view.busy !== compReviewLocked()
      || view.filter === "coverMatch" || view.filter === "needsArt" && view.hasRematch)
    return renderCompWorkspace(true);
  const {next} = filterCompRows(view, $("trackSearch").value.trim().toLowerCase());
  updateNextTrack(view, next);
  syncCompReviewActions(view);
}

function clearLocalCount() {
  compReads.local?.controller.abort();
  compReads.local = null;
}

// Count eligible destinations once per report, without launching a job or
// retaining image handles. Filtering only narrows this set in the browser.
async function countLocalMatches() {
  clearLocalCount();
  const scope = visibleCompPreferenceScope();
  if (!scope || state.server?.mode !== "write") return;
  const entries = compReportGroups().flatMap(group => group.tracks.filter(compLocalTarget)
    .map(track => ({group, track})));
  if (!entries.length) return;
  const request = {scope, controller: new AbortController(), matches: new Map()};
  compReads.local = request;
  const tracks = entries.map(({group, track}) => ({album_id:group.id, track_key:track.key}));
  try {
    const result = await post("/api/comp/local-matches", {
      tracks, artist_id:state.compReportVisible ? state.artist.id : "", count_only:true
    }, {signal:request.controller.signal, priority:"low"});
    if (request.controller.signal.aborted || request !== compReads.local || scope !== visibleCompPreferenceScope()) return;
    if (!Array.isArray(result.keys)) return;
    const matched = new Set(result.keys);
    for (const {track} of entries) request.matches.set(track, matched.has(track.key));
    if (compRowView) syncCompReviewActions(compRowView);
  } catch {
    // A failed count is unknown. Leave the manual scan available.
    if (!request.controller.signal.aborted && request === compReads.local) clearLocalCount();
  }
}

// The wheel is a compact view of the existing commands. The editor footer
// still owns the same buttons, including all filtering and processing locks.
const reportWheelActions = [
  ["reviewNext", "Open", "#208779", "M4 5h16v14H4z M10 9l5 3-5 3z"],
  ["reportLocal", "Local", "#1773a4", "M3 11l9-8 9 8 M5 10v10h14V10 M10 20v-6h4v6"],
  ["reportLaunch", "Review", "#6255ba", "M6 3l14 9-14 9z"],
  ["reportSave", "Save", "#238055", "M4 12l5 5L20 6"],
  ["reportReapply", "Reapply", "#b86625", "M20 9a8 8 0 1 0 0 6 M20 3v6h-6"],
  ["reportResetMatches", "Reset", "#ad485b", "M4 9a8 8 0 1 1 0 6 M4 3v6h6"],
  ["reportMusicBrainzRetry", "MB Retry", "#994788", "M9 17V6l11-3v12 M9 17a3 3 0 1 1-3-3h3 M20 15a3 3 0 1 1-3-3h3"],
  ["reportClose", "Close", "#a54433", "M5 5l14 14 M5 19L19 5"],
];
let wheelSelection = null;

function createReportWheel() {
  const svg = $("reportWheel").querySelector("svg");
  $("wheelConfirm").onclick = () => {
    if (wheelSelection?.valid) selectReportAction(wheelSelection.id);
  };
  const draw = (parent, tag, attrs) => {
    const element = document.createElementNS(svg.namespaceURI, tag);
    for (const [name, value] of Object.entries(attrs)) element.setAttribute(name, value);
    parent.append(element);
    return element;
  };
  const point = (radius, angle) => [200 + radius * Math.sin(angle), 200 - radius * Math.cos(angle)];
  const step = 2 * Math.PI / reportWheelActions.length;
  reportWheelActions.forEach(([id, label, color, icon], index) => {
    const angle = index * step, a = angle - step / 2, b = angle + step / 2;
    const slice = draw(svg, "g", {role:"button", tabindex:0, "data-action":id});
    slice.style.setProperty("--slice", color);
    draw(slice, "title", {});
    const arc = (outer, inner) => "M" + point(outer,a) + " A" + outer + " " + outer + " 0 0 1 " +
      point(outer,b) + " L" + point(inner,b) + " A" + inner + " " + inner + " 0 0 0 " + point(inner,a) + "Z";
    draw(slice, "path", {d:arc(197,86), class:"wheel-face"});
    draw(slice, "path", {d:arc(196,187), class:"wheel-edge"});
    const [x,y] = point(139,angle);
    draw(slice, "path", {d:icon, transform:"translate("+(x-12)+" "+(y-23)+")", class:"wheel-icon"});
    draw(slice, "text", {x, y:y+18, "text-anchor":"middle"}).textContent = label;
    slice.addEventListener("click", () => selectReportAction(id));
    slice.addEventListener("keydown", event => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      if (!event.repeat) selectReportAction(id);
    });
  });
}

function wheelAvailable(button) {
  return !button.hidden && !button.disabled && button.getAttribute("aria-disabled") !== "true";
}
function selectReportAction(id) {
  syncReportWheel();
  const button = $(id);
  if (wheelSelection?.id === id && wheelSelection.valid && wheelAvailable(button)) {
    wheelSelection = null;
    syncReportWheel();
    button.click();
    return;
  }
  wheelSelection = {id, valid:wheelAvailable(button), label:button.textContent, view:compRowView,
    query:$("trackSearch").value, filter:state.compFilter};
  syncReportWheel();
}

function syncReportWheel() {
  const wheel = $("reportWheel");
  if (!wheel || !compRowView || $("reportSummary").hidden) { wheelSelection = null; return; }
  if (!wheel.querySelector("g")) createReportWheel();
  const choice = wheelSelection;
  if (choice && (choice.view !== compRowView || choice.filter !== state.compFilter ||
      choice.query !== $("trackSearch").value || choice.valid !== wheelAvailable($(choice.id)) ||
      choice.label !== $(choice.id).textContent)) wheelSelection = null;
  const signature = JSON.stringify([wheelSelection?.id, ...reportWheelActions.map(([id]) =>
    [wheelAvailable($(id)), $(id).textContent])]);
  if (wheel.rendered === signature) return;
  wheel.rendered = signature;
  for (const slice of wheel.querySelectorAll("g")) {
    const id = slice.dataset.action, button = $(id);
    const label = button.textContent || "Open track";
    const valid = wheelAvailable(button);
    slice.setAttribute("aria-disabled", String(!valid));
    slice.setAttribute("aria-pressed", String(id === wheelSelection?.id));
    slice.setAttribute("aria-label", label);
    slice.querySelector("title").textContent = label + (valid ? "" : " · Unavailable");
  }
  wheel.dataset.tone = !wheelSelection ? "idle" : wheelSelection.valid ? "ready" : "invalid";
  $("wheelConfirm").disabled = !wheelSelection?.valid;
  const count = !$("reportLocal").hidden && $("reportLocal").textContent.includes("(");
  $("wheelAction").textContent = wheelSelection
    ? wheelSelection.label || "Open track" : count ? $("reportLocal").textContent : "Select action";
  $("wheelHint").textContent = !wheelSelection ? "Tap a section" :
    wheelSelection.valid ? "Tap again to run" : "Unavailable here";
}

function syncCompReviewActions(view) {
  // Track search updates the list without rebuilding the toolbar. Snapshot
  // the current selection before activating a job redraws this report.
  const ready = view.reviewReady;
  const selected = track => view.artist || !state.fallbackTrackSelection || state.fallbackTrackSelection.has(track.key);
  const local = $("reportLocal"), launch = $("reportLaunch");
  const reviewable = track => compReviewTarget(track) && selected(track);
  const localTracks = view.visible.map(row => row.track).filter(compLocalTarget);
  local.hidden = !ready || !localTracks.length;
  const count = compReads.local;
  local.textContent = count && count.scope === visibleCompPreferenceScope() && localTracks.every(t => count.matches.has(t))
    ? `Local Matches (${localTracks.filter(t => count.matches.get(t)).length})` : "Local Matches";
  launch.hidden = !ready || state.compFilter !== "needsArt" || !view.visible.some(({track}) => reviewable(track));
  local.disabled = launch.disabled = !ready;
  local.title = "Compare local artwork for unfinished tracks in this view. Only Apply Results writes selected matches.";
  launch.title = "Review the current Needs art selection, starting with local matches.";
  local.onclick = () => {
    const tracks = view.visible.map(row => row.track).filter(compLocalTarget);
    if (tracks.length) return runAction(() => activateCandidateWork(signal => reviewLocalMatches(tracks, signal, true)));
  };
  launch.onclick = () => {
    if (!ready || state.compFilter !== "needsArt") return;
    const tracks = view.visible.map(row => row.track).filter(reviewable);
    if (tracks.length) return runAction(() => activateCandidateWork(signal => view.artist
      ? launchArtistComp(signal, null, tracks) : launchFallback(signal, "", tracks)));
  };
  syncReportWheel();
}

function paintCompAlbumProgress(section) {
  const total = section.rows.length;
  const color = total && section.verified === total ? completedCompAlbumName().hex : "";
  const counts = section.album.lastElementChild;
  counts.textContent = `${section.verified}/${total}`;
  setClassificationLabel(counts, color);
  setClassificationLabel(section.album.querySelector("strong"), color);
}

// Status probes mutate the existing track objects. Keep the ordered buttons,
// focus and scroll position until a structural change or the final refresh.
function patchCompChecks(changed) {
  const view = compRowView;
  if (!view || changed.some(track => !view.entries.has(track))) return renderCompWorkspace();
  const filteredLibrary = state.mediaExcludedStates.size && document.documentElement.dataset.library !== "closed"
    && state.libraryMode === "fallback" && !view.artist;
  let membershipChanged = false;
  for (const track of changed) {
    const entry = view.entries.get(track), section = entry.section;
    const verified = compTrackVerified(track), cover = compCoverMatch(track), needsArt = compNeedsArt(track);
    view.checking += Number(!!track.checking) - Number(entry.checking);
    view.covers += Number(cover) - Number(entry.cover);
    view.needsArt += Number(needsArt) - Number(entry.needsArt);
    if (entry.verified !== verified) {
      view.verified += verified ? 1 : -1;
      section.verified += verified ? 1 : -1;
      paintCompAlbumProgress(section);
    }
    Object.assign(entry, {verified, cover, needsArt, checking: !!track.checking});
    if (track.reapply_matching) view.hasRematch = true;
    paintCompRow(entry);
    const match = compRowMatches(entry, view);
    if (entry.match !== match) {
      entry.match = match;
      entry.row.hidden = !match || section.folded;
      let low = 0, high = view.visible.length;
      while (low < high) {
        const mid = (low + high) >>> 1;
        if (view.visible[mid].order < entry.order) low = mid + 1;
        else high = mid;
      }
      if (match) view.visible.splice(low, 0, entry);
      else view.visible.splice(low, 1);
      section.matches += match ? 1 : -1;
      section.album.hidden = !section.matches;
      membershipChanged = true;
    }
    const libraryRow = compLibraryRows.get(track);
    if (libraryRow?.isConnected) {
      libraryRow.classList.remove("complete", "purple", "checking", "error", "pending");
      libraryRow.style.removeProperty("--comp-report-error-color");
      applyCompTrackPalette(libraryRow, track);
    }
    if (track.checkError && $("reportFeedback").hidden) {
      $("reportFeedback").textContent = compTrackTitle(track) + " · " + track.checkError;
      $("reportFeedback").hidden = false;
    }
  }
  if (filteredLibrary && changed.some(track =>
    !!compLibraryRows.get(track)?.isConnected !== mediaMatches(track, "comp"))) refreshCompLibraryStatus();
  if (membershipChanged) {
    const outside = $("trackSteps").hidden;
    compRowNavigation(view);
    if (view.filter !== "allTracks" && outside !== $("trackSteps").hidden) displayProfiles.sync();
  }
  // The completion path renders the final commands from authoritative evidence.
  if (!view.checking) return;
  const total = view.entries.size;
  $("trackMeter").value = view.verified;
  $("trackProgress").textContent = `${view.verified} of ${total} verified`;
  $("reportScope").textContent = `${view.sections.length} ${view.sections.length === 1 ? "album" : "albums"} · ${view.checking} checking`;
  $("needsArt").textContent = `Needs art\n(${view.needsArt})`;
  $("coverMatch").textContent = `Cover Match\n(${view.covers})`;
  if (membershipChanged || view.next?.verified)
    updateNextTrack(view, view.visible.find(entry => !entry.verified));
}

function showCompSelection(track) {
  const view = compRowView;
  const selected = view?.entries.get(track);
  if (!selected || view.busy !== compReviewLocked() || !selected.row.isConnected)
    return renderCompWorkspace();
  for (const entry of [view.selected, selected]) {
    if (!entry) continue;
    entry.current = entry === selected;
    paintCompRow(entry);
    const row = compLibraryRows.get(entry.track);
    if (row?.isConnected) {
      row.classList.toggle("selected", entry.current);
      if (!state.fallbackTrackSelection) row.lastElementChild.textContent = entry.current ? "●" : "○";
    }
  }
  view.selected = selected;
  compRowNavigation(view);
  if (!$("reportFeedback").hidden) renderCompWorkspace(true);
}

function renderCompRows(groups, busy, filterOnly) {
  const report = $("fallbackReport"), artist = state.compReportVisible;
  const scope = JSON.stringify([artist ? state.artist.id : "", artist ? state.compReportRequest : state.album.id]);
  if (report.dataset.scope !== scope) {
    compIcons.reset();
    report.replaceChildren();
    report.dataset.scope = scope;
    $("trackSearch").value = "";
    $("taskReport").classList.remove("show-tracks"); $("showTracks").textContent = "Tracks";
    state.compFilter = "allTracks";
    report.scrollTop = 0;
  }
  const needle = $("trackSearch").value.trim().toLowerCase();
  const selection = currentCompSelectionScope();
  const navigationLocked = busy && !allTracksSearchId();
  if (filterOnly && compRowView?.scope === scope && compRowView.busy === busy &&
      compRowView.navigationLocked === navigationLocked &&
      compRowView.sections.length === groups.length &&
      groups.every((g, i) => compRowView.sections[i].group.tracks === g.tracks)) {
    return filterCompRows(compRowView, needle);
  }
  const view = {scope, artist, busy, navigationLocked, sections: [], entries: new Map(), verified: 0, covers: 0, needsArt: 0, checking: 0};
  compRowView = view;
  let index = 0;
  report.hidden = false;
  const button = type => {
    let el = report.children[index++];
    if (!el?.classList.contains(type)) {
      const fresh = node("button", type);
      fresh.type = "button";
      if (type === "fallback-track" && trackControlsBlocked) fresh.setAttribute("aria-disabled", "true");
      if (el) { compIcons.forget(el.firstElementChild); el.replaceWith(fresh); }
      else report.append(fresh);
      el = fresh;
    }
    return el;
  };
  for (const group of groups) {
    const album = button("fallback-report-album");
    const section = {group, album, rows: [], verified: 0};
    view.sections.push(section);
    album.dataset.compAlbumId = group.id;
    album.onclick = () => {
      $("trackSearch").value = "";
      if (!artist) state.fallbackReportExpanded = section.folded;
      else if (section.folded) state.compCollapsed.delete(group.id);
      else state.compCollapsed.add(group.id);
      renderCompWorkspace(true);
    };
    for (const track of [...group.tracks].sort(compareCompTrackFiles)) {
      const row = button("fallback-track");
      const current = selection?.album_id === group.id && selection.track_key === track.key;
      const entry = {row, group, track, section, current, order: view.entries.size, verified: compTrackVerified(track),
        cover: compCoverMatch(track), needsArt: compNeedsArt(track), checking: !!track.checking,
        search: [group.name, track.file, track.title, track.artist].join(" ").toLowerCase()};
      if (current) view.selected = entry;
      if (track.reapply_matching) view.hasRematch = true;
      if (entry.verified) { section.verified++; view.verified++; }
      if (entry.cover) view.covers++;
      if (entry.needsArt) view.needsArt++;
      if (entry.checking) view.checking++;
      view.entries.set(track, entry);
      section.rows.push(entry);
      if (row.disabled !== (navigationLocked && !current)) row.disabled = navigationLocked && !current;
      row.onclick = () => inspectCompTrack(entry);
      paintCompRow(entry);
    }
    album.replaceChildren(node("span", "fallback-report-toggle"), node("strong", "", group.name),
      node("span", "fallback-report-album-counts"));
    paintCompAlbumProgress(section);
  }
  while (report.children.length > index) {
    compIcons.forget(report.lastElementChild.firstElementChild);
    report.lastElementChild.remove();
  }
  return filterCompRows(view, needle);
}

function renderCompWorkspace(filterOnly = false) {
  const groups = compReportGroups();
  if (!groups.length) { compRowView = null; $("fallbackReport").hidden = true; return; }
  const artist = state.compReportVisible, artistId = artist ? state.artist.id : "";
  const {tracks, verified, remaining, complete} = compReportProgress(groups);
  const busy = compReviewLocked();
  const writable = state.server?.mode === "write";
  const errors = tracks.filter(t => t.checkError || t.status === "check-error");
  const checking = tracks.filter(t => t.checking).length;
  const resume = tracks.some(t => t.checkStopped);
  const {targets, retryTargets, retryInfo} = compSaveTargets(groups);
  const repairs = tracks.filter(t => t.status === "purple" && t.repairable && !t.sharedFront);
  const shared = tracks.filter(t => t.sharedFront).length;
  if (state.compFilter === "needsArt" && !checking && !resume && !tracks.some(compNeedsArt))
    state.compFilter = "allTracks";
  $("taskReport").classList.toggle("reviewing", busy);
  const {selected, visible, next} = renderCompRows(groups, busy, filterOnly);
  updateNextTrack(compRowView, next);
  const coverTab = state.compFilter === "coverMatch";
  const resetTargets = coverTab ? visible.map(({group, track}) =>
    ({album_id: group.id, track_key: track.key, sha256: track.cover_match_sha256 || track.save_existing_sha256,
      ...(!track.completed ? {pending:true} : {}), ...(track.sharedFront ? {shared:true} : {})})) : [];
  // Explicit review can revisit green tracks without clearing their saved
  // evidence. Needs art can resume a reset without including unrelated rows.
  const rematch = coverTab ? visible.map(row => row.track) : state.compFilter === "needsArt"
    ? visible.map(row => row.track).filter(t => t.reapply_matching && t.status === "blue" && !t.completed &&
        !t.checking && !t.checkStopped && !t.checkError) : [];
  const action = (id, label, show, callback) => {
    const button = $(id);
    if (button.textContent !== label) button.textContent = label;
    button.hidden = !show;
    button.disabled = busy;
    button.onclick = callback;
  };
  $("taskReport").classList.toggle("report-complete", complete);
  setClassificationLabel($("reportName"), !artist && complete ? completedCompAlbumName().hex : "");
  $("trackMeter").max = tracks.length || 1;
  $("trackMeter").value = verified;
  const progress = `${verified} of ${tracks.length} verified`;
  if ($("trackProgress").textContent !== progress) $("trackProgress").textContent = progress;
  $("reportScope").textContent = `${groups.length} ${groups.length === 1 ? "album" : "albums"} · ` +
    (complete ? "Complete" : checking ? checking + " checking" : remaining + " remaining");
  $("needsArt").disabled = !compRowView.needsArt && !checking && !resume;
  $("allTracks").textContent = `All tracks\n(${tracks.length})`;
  $("needsArt").textContent = `Needs art\n(${compRowView.needsArt})`;
  $("needsArt").title = "Unfinished tracks and reset cover matches. Launch Review starts here.";
  $("coverMatch").textContent = `Cover Match\n(${tracks.filter(compCoverMatch).length})`;
  for (const id of ["allTracks", "needsArt", "coverMatch"])
    $(id).setAttribute("aria-pressed", String(state.compFilter === id));
  $("reportClose").hidden = busy;
  $("reportClose").onclick = () => { if (!compReviewLocked()) $("displayBack").click(); };
  action("reportRetry", resume ? "Resume checks" : "Retry checks", (resume || errors.length) && !busy && !checking, () => runAction(() =>
    artist ? probeArtistCompStatuses({resume}) : probeFallbackStatuses({resume})));
  const ready = writable && !busy && !checking && !resume;
  action("reportResetMatches", `Reset Matches (${resetTargets.length})`, ready && resetTargets.length,
    () => resetCompCoverMatches(resetTargets, artistId));
  $("reportResetMatches").disabled = busy || !!compReads.preview;
  action("reportReapply", `Reapply Matching (${rematch.length})`, ready && rematch.length,
    () => runAction(() => activateCandidateWork(signal => artist
      ? launchArtistComp(signal, null, rematch) : launchFallback(signal, "", rematch))));
  $("reportReapply").title = "Review local artwork for every matching track in this search, including collapsed albums";
  // Reset tracks add a scoped review action without displacing the report's
  // manual controls. Cover Match has separate reset and reapply actions.
  const normalActions = ready && !coverTab;
  const retryButton = $("reportMusicBrainzRetry");
  retryButton.hidden = !normalActions || !retryInfo;
  if (!retryButton.hidden) {
    configureMusicBrainzRetry(retryButton, retryInfo, () => saveCompArtwork(retryTargets, artistId, true));
    retryButton.title = `Retry identity verification for ${retryTargets.length} pending MusicBrainz checks`;
  } else {
    retryButton.onclick = null;
    clearTimeout(retryButton.retryTimer);
  }
  action("reportRepair", `Repair (${repairs.length})`, normalActions && state.compRepairEnabled && repairs.length,
    () => runAction(() => runProcessingCommand("Repairing COMP thumbnails…", artist ? repairArtistComp : repairFallback)));
  $("reportSave").style.setProperty("--completed-artist", keyNameRule("ARTIST", ["artist_complete"]).hex);
  action("reportSave", `Save COMP (${targets.length})`, normalActions && targets.length,
    () => saveCompArtwork(targets, artistId));
  $("reportSave").title = "Save COMP verifies preferred-size artwork without rewriting it. It skips compilation covers and leaves off-size pictures shared across artists for review.";
  compRowView.reviewReady = normalActions;
  syncCompReviewActions(compRowView);
  const failure = t => t?.saveError || t?.checkError || t?.repairError;
  const issue = failure(selected?.track) ? selected.track : tracks.find(failure);
  const failed = issue ? compTrackTitle(issue) + " · " + failure(issue) : "";
  $("reportFeedback").textContent = failed || "";
  $("reportFeedback").hidden = !failed;
  $("summaryMark").textContent = complete ? "✓" : busy || checking ? "…" : "♫";
  $("summaryTitle").textContent = complete ? "Report complete" : !tracks.length ? "No tracks" :
    busy ? "Preparing artwork" : checking ? "Checking artwork" : resume ? "Artwork checks stopped" :
    remaining ? `${remaining} ${remaining === 1 ? "track needs" : "tracks need"} attention` : "Incomplete album";
  $("summaryDetail").textContent = complete ? "All tracks verified. Select any track to inspect its artwork." :
    !tracks.length ? "No indexed tracks in this report." : busy ? "The next track will open here." :
    resume ? "Choose Resume checks to continue with the unchecked tracks." :
    !writable ? "Select a track to preview it. Enable Live Write to make changes." :
    targets.length ? $("reportSave").title :
    errors.length ? "Retry the failed checks before finishing." :
    "Select a track to inspect its cover, or review the unfinished tracks in sequence.";
  if (coverTab) {
    $("summaryMark").textContent = checking || busy ? "…" : "✓";
    $("summaryTitle").textContent = checking ? "Checking covers" :
      resetTargets.length ? `${resetTargets.length} cover match${resetTargets.length === 1 ? "" : "es"}` : "No cover matches";
    $("summaryDetail").textContent = "Review album covers and pictures shared across artists. Reset Matches moves the current results to Needs art without changing files.";
  } else if (shared && state.compFilter === "allTracks" && !busy && !checking && !resume && writable) {
    $("summaryDetail").textContent = `${shared} ${shared === 1 ? "track shares" : "tracks share"} artwork across artists. Review them in Cover Match and reset the ones that need new art.`;
  } else if (rematch.length && !busy) {
    $("summaryDetail").textContent = "Reapply Matching reviews only the reset tracks in this list."
      + (targets.length ? " " + $("reportSave").title : " Other unfinished tracks stay unchanged.");
  }
}

function closeArtistCompReport() {
  if (state.compBusy) return;
  abortCompReads();
  ++state.compReportRequest; ++state.compTrackRequest;
  // Keep the validated track statuses as the Artist/Album color authority
  // after the report closes; only the report presentation is being closed.
  state.compReportLoading = false; state.compReportVisible = false; state.compTrack = null;
  state.compPreferredAlbum = null;
  state.compReleaseReview = null;
  state.compFilter = "allTracks";
  state.upscalePreview = null; state.candidates = state.artist?.local_candidates || [];
  renderHero(); renderCandidates(); renderReview();
  setStatus("COMP report closed");
}

let artistCompReportCache = {artistId: "", groups: null, promise: null};
function copyArtistCompGroups(groups) {
  return (groups || []).map(group => ({
    ...group,
    tracks: (group.tracks || []).map(track => retainVerifiedCompTrack({...track})),
  })).sort(compareCompReportGroups);
}
function primeArtistCompReport(artistId, groups) {
  const prepared = copyArtistCompGroups(groups);
  artistCompReportCache = {artistId, groups: prepared, promise: null};
  return prepared;
}
function requestArtistCompReport(artistId) {
  if (artistCompReportCache.artistId === artistId) {
    if (artistCompReportCache.groups) return Promise.resolve(artistCompReportCache.groups);
    if (artistCompReportCache.promise) return artistCompReportCache.promise;
  }
  const entry = {artistId, groups: null, promise: null};
  entry.promise = api("/api/artist/comp-report?id=" + encodeURIComponent(artistId))
    .then(groups => {
      entry.groups = copyArtistCompGroups(groups);
      entry.promise = null;
      return entry.groups;
    })
    .catch(error => {
      entry.promise = null;
      if (artistCompReportCache === entry) artistCompReportCache = {artistId: "", groups: null, promise: null};
      throw error;
    });
  artistCompReportCache = entry;
  return entry.promise;
}
async function openArtistCompReport(albumId = "") {
  if (!state.artist) { setStatus("Choose an Artist before opening COMP Report", "error"); return; }
  if (state.compReportLoading) return;
  const request = ++state.compReportRequest, artistId = state.artist.id;
  ++state.compTrackRequest;
  state.compReportLoading = true; state.compTrack = null;
  $("compReportButton").disabled = true;
  renderHero();
  setStatus("Loading COMP report…", "busy");
  try {
    const compGroups = await requestArtistCompReport(artistId);
    if (request !== state.compReportRequest || artistId !== state.artist?.id) return;
    state.compGroups = compGroups;
    for (const group of compGroups) for (const track of group.tracks) {
      delete track.saveError;
      delete track.saveMusicBrainzRetry;
      delete track.skipped;
    }
    state.compReportLoading = false;
    if (!state.compGroups.length) { state.compReportVisible = false; setStatus("This Artist has no indexed COMP tracks", "error"); renderHero(); return; }
    if (typeof displayProfiles !== "undefined") displayProfiles.enter("report");
    // Opening COMP from an Album edit returns to the Artist-scoped report.
    // Clear only Album-local presentation state; the selected Artist and its
    // hydrated COMP projection remain authoritative.
    state.album = null; state.editorMode = "artist"; state.workspace = "find";
    state.albumSearchActive = false; state.albumSearchAlbumId = ""; state.albumSearchCandidates = [];
    state.albumSearchChoice = null;
    state.selectedCover = null;
    state.compReportVisible = true; state.compPreviewMode = false; state.compTrack = null;
    if (albumId) state.compCollapsed.delete(albumId);
    state.candidates = []; state.upscalePreview = null; renderHero(); renderCandidates(); renderReview();
    const report = $("fallbackReport");
    requestAnimationFrame(() => requestAnimationFrame(() => {
      if (!state.compReportVisible || request !== state.compReportRequest) return;
      const viewport = report;
      const target = albumId
        ? [...report.querySelectorAll("[data-comp-album-id]")].find(row => row.dataset.compAlbumId === albumId)
        : report;
      viewport.scrollTop = albumId && target ? target.offsetTop : 0;
    }));
    setStatus(`COMP report loaded · ${state.compGroups.length} albums · checking thumbnails`, "busy");
    probeArtistCompStatuses();
  } catch (error) {
    if (request === state.compReportRequest) { state.compReportLoading = false; setStatus(error.message, "error"); renderHero(); }
  } finally {
    if (request === state.compReportRequest) renderHero();
  }
}

async function probeArtistCompStatuses({overview = false, resume = false} = {}) {
  const groups = state.compGroups, artistId = state.artist?.id;
  const selection = state.selectionRequest, report = state.compReportRequest;
  const entry = artistCompReportCache;
  const prior = entry.statusProbe;
  if (!prior || prior.groups !== groups || prior.request !== state.compStatusRequest || (!overview && prior.overview)) {
    const request = ++state.compStatusRequest;
    const targets = groups.flatMap(group => group.tracks
      .filter(track => (!overview || track.completed === true) && (!resume || track.checkStopped))
      .map(track => ({albumId: group.id, track})));
    const isCurrent = () => request === state.compStatusRequest
      && selection === state.selectionRequest && artistId === state.artist?.id
      && groups === state.compGroups;
    const promise = checkCompTracks(targets, isCurrent, changed => {
      if (state.compReportVisible) patchCompChecks(changed);
    }, overview);
    entry.statusProbe = {groups, request, promise, overview};
  }
  const probe = entry.statusProbe;
  const current = await probe.promise;
  if (entry.statusProbe === probe) delete entry.statusProbe;
  if (!current || probe.request !== state.compStatusRequest || groups !== state.compGroups) return;
  if (overview && state.compReportVisible) return;
  if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
  if (!overview && state.compReportVisible) renderLibrary();
  else refreshLibraryArtistRow(artistId);
  renderHero();
  if (overview || !state.compReportVisible || report !== state.compReportRequest) return;
  countLocalMatches();
  const tracks = groups.flatMap(group => group.tracks);
  const failures = tracks.filter(track => track.checkError).length;
  const validated = tracks.filter(compTrackVerified).length;
  setStatus(`COMP report ready · ${groups.length} albums · ${validated} verified${failures ? ` · ${failures} retry needed` : ""}`, failures ? "error" : "ready");
}

async function selectArtistCompTrack(albumId, key, autoLaunch = true) {
  const artistId = state.artist?.id;
  if (autoLaunch && state.launchActive && state.activeCompLaunch === compLaunchIdentity(artistId, albumId, key)) {
    setStatus("This COMP track is already processing", "busy");
    renderCandidateLaunchControl();
    return;
  }
  const request = ++state.compTrackRequest;
  if (!await cancelMismatchedCompWork({artist_id: artistId, album_id: albumId, track_key: key})) return;
  if (request !== state.compTrackRequest || artistId !== state.artist?.id || !state.compReportVisible) return;
  discardCompEdits();
  setStatus("Loading existing COMP track artwork…", "busy");
  try {
    const track = await readCompPreview(albumId, key);
    if (!track || request !== state.compTrackRequest || artistId !== state.artist?.id || !state.compReportVisible) return;
    const indexed = state.compGroups.find(group => group.id === albumId)?.tracks.find(item => item.key === key);
    if (indexed && track.image) indexed.artwork_present = true;
    state.compTrack = {...indexed, ...track, status: indexed?.status || track.status, albumId};
    if (activeArtworkDecision()?.jobKind === "comp") state.compPreviewMode = false;
    showCompSelection(indexed); renderReview();
    setStatus(`COMP track · ${track.file} · ${compTrackStatusLabel(state.compTrack)}`);
    if (autoLaunch && !state.compPreviewMode)
      await activateCompTrackWork({artistId, albumId, trackKey: key});
  } catch (error) { if (request === state.compTrackRequest) setStatus(error.message, "error"); }
}


async function repairArtistComp() {
  if (state.compBusy || !state.compRepairEnabled || !state.artist) return;
  const artistId = state.artist.id;
  const targets = state.compGroups.flatMap(group => group.tracks.filter(track => normalizedCompTrackStatus(track) === "purple" && track.repairable && !track.sharedFront)
    .map(track => ({group, track})));
  if (!targets.length) { setStatus("No readable purple COMP thumbnails need repair"); return; }
  if (!window.confirm(`Repair ${targets.length} purple COMP thumbnail${targets.length === 1 ? "" : "s"} in the configured music library? Original embedded images will be backed up.`)) return;
  state.compBusy = true; renderArtistCompReport();
  let repaired = 0, failed = 0;
  for (const [index, {group, track}] of targets.entries()) {
    if (artistId !== state.artist?.id) break;
    setStatus(`Repairing COMP thumbnail ${index + 1}/${targets.length} · ${track.file}`, "busy");
    try {
      const result = await api("/api/artist/comp-repair", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({artist_id: artistId, album_id: group.id, track_key: track.key})});
      acceptCompTrackRepair(track, result);
      repaired++;
      if (state.compTrack?.albumId === group.id && state.compTrack?.key === track.key)
        await selectArtistCompTrack(group.id, track.key, false);
    } catch (error) { failed++; track.repairable = false; track.repairError = error.message; }
    renderArtistCompReport();
  }
  state.compBusy = false; renderArtistCompReport();
  if (!failed && repaired && state.artist?.id === artistId && state.compReportVisible) displayProfiles.finishCompResults();
  setStatus(`COMP repair complete · ${repaired} green${failed ? ` · ${failed} failed` : ""}`, failed ? "error" : "ready");
}

function renderSources() {
  const strip = $("sourceStrip"); clear(strip);
  if (artistArtworkActive()) return;
  const decision = activeArtworkDecision();
  const staleDecision = !!state.queuedDecision && !decision;
  const candidates = staleDecision ? [] : state.candidates;
  const diagnostics = staleDecision ? [] : state.sourceDiagnostics;
  const sourceByKey = new Map(SOURCES.map(source => [source[1] === "fanart" ? "fanarttv" : source[1], source]));
  const orderedSources = [sourceByKey.get(""), sourceByKey.get("local")];
  const seen = new Set(["", "local"]);
  for (const configuredKey of state.sourceOrder || []) {
    const key = configuredKey === "fanart" ? "fanarttv" : configuredKey;
    if (!seen.has(key) && sourceByKey.has(key)) { orderedSources.push(sourceByKey.get(key)); seen.add(key); }
  }
  for (const [key, source] of sourceByKey) {
    if (!seen.has(key)) { orderedSources.push(source); seen.add(key); }
  }
  // The sheet selects a source for Include / Disregard. The results keep
  // their independent quick filter, including when the sheet is locked.
  for (const [label, key] of orderedSources.filter(Boolean)) {
    if (!key) continue;
    const currentCount = candidates.filter(candidate => candidateFromSource(candidate, key)).length;
    const selected = (state.quickCandidateSource ?? state.activeSource) === key;
    const button = node("button", selected ? "active" : "", label);
    button.type = "button";
    const runtime = sourceDiagnosticStatus(diagnostics, key);
    button.title = runtime.message || label;
    const canQuickFilter = currentCount > 0 && ["artist", "album"].includes(state.editorMode) && !artistCompPreviewActive();
    button.setAttribute("aria-disabled", String(state.candidateFilterLocked && !canQuickFilter));
    button.setAttribute("aria-pressed", String(selected));
    button.addEventListener("click", () => {
      if (canQuickFilter && state.candidateFilterLocked) { chooseQuickCandidateSource(selected ? "" : key); return; }
      if (state.candidateFilterLocked) return;
      state.quickCandidateSource = null;
      state.activeSource = selected ? "" : key;
      renderSources(); renderCandidates();
    });
    strip.append(button);
  }
}
function artistCompPreviewActive() {
  return state.editorMode === "artist" && state.compReportVisible;
}

function artistArtCandidatePage(candidates, page, source) {
  const more = new Set();
  if (!page) return {visible: candidates, more};
  const counts = new Map();
  const visible = candidates.filter(candidate => {
    if (!page.remote.has(candidate)) return true;
    const role = candidate.kind;
    const key = role + ":" + (source || sourceKey(candidate.source));
    const count = (counts.get(key) || 0) + 1;
    counts.set(key, count);
    if (count <= page.limits[role] * page.pages[role]) return true;
    more.add(role);
    return false;
  });
  return {visible, more};
}

function renderCandidateResultControls(candidates, more) {
  const controls = $("candidateResultControls");
  const expanded = !!controls.querySelector("details[open]");
  clear(controls);
  controls.hidden = !candidates.length;
  if (controls.hidden) return;
  const sources = new Map();
  const totals = new Map();
  for (const candidate of candidates) {
    const keys = new Set();
    for (const source of [candidate.source, ...(candidate.other_sources || [])]) {
      const key = sourceKey(source);
      keys.add(key);
      if (key && !sources.has(key)) sources.set(key, SOURCES.find(([, value]) => value === key)?.[0] || source);
    }
    for (const key of keys) totals.set(key, (totals.get(key) || 0) + 1);
  }
  const group = node("div", "candidate-source-radios");
  const album = state.editorMode === "album";
  group.classList.toggle("album-source-filters", album);
  // Only the filters move. Leave candidate ranking and edition order alone.
  const filters = [...sources];
  if (album) {
    const priority = {local: 0, navidrome: 1, itunes: 2, lastfm: 3};
    filters.sort(([a], [b]) => (priority[a] ?? 4) - (priority[b] ?? 4));
  }
  group.setAttribute("role", "radiogroup");
  group.setAttribute("aria-label", "Filter artwork by source");
  for (const [key, name] of [["", "All Sources"], ...filters]) {
    const label = node("label", "candidate-source-radio");
    const input = node("input"); input.type = "radio"; input.name = "candidate-result-source";
    input.checked = candidateResultSource() === key;
    input.addEventListener("change", () => {
      chooseQuickCandidateSource(key);
      $("candidateResultControls").querySelector("input:checked")?.focus();
    });
    label.append(input, node("span", "", name));
    if (album) label.append(node("small", "", String(key ? totals.get(key) : candidates.length)));
    group.append(label);
  }
  if (album) {
    const filter = node("details");
    filter.open = expanded;
    const key = candidateResultSource();
    const summary = sources.has(key) ? sources.get(key) + " · " + totals.get(key) + " of " : "All Sources · ";
    filter.append(node("summary", "", summary + candidates.length), group);
    controls.append(filter);
  } else controls.append(group);
  for (const [role, name] of [["artist", "Show More Portraits"], ["banner", "Show More Banners"]]) {
    if (!more.has(role)) continue;
    const button = node("button", "minor-button", name); button.type = "button";
    button.addEventListener("click", () => {
      ++state.artistArtPage.pages[role];
      renderCandidates();
      const buttons = Array.from($("candidateResultControls").querySelectorAll("button"));
      (buttons.find(candidate => candidate.textContent === name)
        || $("candidateResultControls").querySelector("input:checked"))?.focus();
    });
    controls.append(button);
  }
}
function musicBrainzFamilyKey(option) {
  return String(option.family_id || option.release_group_id || option.id || "").toLowerCase();
}
function musicBrainzFamilyTitle(option) {
  return option.family_title || option.release_group_title || option.title || "Unknown release family";
}
function musicBrainzScore(option) {
  const score = Number(option.score);
  return Number.isFinite(score) ? score : 0;
}
function musicBrainzSameArtist(option, selectedArtist) {
  const key = value => String(value || "").normalize("NFKC").toLowerCase()
    .replace(/^the[\s-]+/u, "").replaceAll("&", "and").replace(/[^\p{L}\p{N}]/gu, "");
  const artist = key(selectedArtist || option.query_artist || option.recording_artist || option.artist);
  return !!artist && key(option.release_artist || option.artist) === artist;
}
function compReviewSameArtistAlbum(option) {
  if (String(option.release_class || "").toLowerCase() !== "album") return false;
  if (option.artist_album === "1" || option.artist_album === "0") return option.artist_album === "1";
  const artistKey = value => Array.from(String(value || "").replaceAll("&", "and"),
    char => char.toLowerCase()).join("").replace(/[^\p{Alphabetic}\p{Number}]/gu, "").replace(/^the/, "");
  return !!String(option.release_artist || "").trim()
    && artistKey(option.release_artist) === artistKey(option.recording_artist);
}
function musicBrainzFamilySection(options, selectedArtist, comp) {
  const score = Math.max(0, ...options.map(musicBrainzScore));
  if (comp) return options.some(compReviewSameArtistAlbum) ? 0 : score >= 90 ? 1 : 2;
  const artistAlbum = options.some(option => musicBrainzSameArtist(option, selectedArtist)
    && ["album", "compilation"].includes(String(option.release_class || "").toLowerCase()));
  return artistAlbum ? 0 : score >= 90 ? 1 : 2;
}
function musicBrainzFamilies(options, selectedArtist, comp = true) {
  const compareId = (left, right) => left < right ? -1 : left > right ? 1 : 0;
  const families = new Map();
  options.forEach((option, index) => {
    const key = musicBrainzFamilyKey(option) || `release-${index}`;
    const family = families.get(key) || {key, title: musicBrainzFamilyTitle(option), options: []};
    family.options.push({option, index}); families.set(key, family);
  });
  return [...families.values()].map(family => {
    if (comp) {
      family.options.sort((a, b) => musicBrainzScore(b.option) - musicBrainzScore(a.option)
        || compareId(String(a.option.id || ""), String(b.option.id || "")));
      family.title = musicBrainzFamilyTitle(family.options[0].option);
    }
    const editions = family.options.map(({option}) => option);
    return {...family, score: Math.max(0, ...editions.map(musicBrainzScore)),
      section: musicBrainzFamilySection(editions, selectedArtist, comp)};
  }).sort((left, right) => left.section - right.section || right.score - left.score
    || (comp ? compareId(left.key, right.key) : left.title.localeCompare(right.title) || left.key.localeCompare(right.key)));
}
function musicBrainzFilterArtist(decision, option) {
  return decision.jobKind === "comp" ? option.release_artist || "" : option.recording_artist || option.artist || "";
}
function appendMusicBrainzFilters(host, decision) {
  const controls = node("div", "musicbrainz-filters");
  const artists = [...new Set((decision.options || []).map(option => musicBrainzFilterArtist(decision, option)).filter(Boolean))];
  const types = [...new Set((decision.options || []).map(option => option.release_class || "").filter(Boolean))];
  const select = (label, values, key) => {
    const owner = node("label", "musicbrainz-filter", label), input = node("select");
    const all = node("option", "", "All"); all.value = ""; input.append(all);
    values.sort().forEach(value => { const option = node("option", "", value); option.value = value; input.append(option); });
    input.value = decision[key] || "";
    input.addEventListener("change", () => { decision[key] = input.value; renderMusicBrainzWorkspace(); });
    owner.append(input); controls.append(owner);
  };
  select("Artist", artists, "artistFilter"); select("Release Type", types, "releaseTypeFilter"); host.append(controls);
}
// The native modal keeps the editor and its scroll position behind the keyboard.
function musicBrainzActions(decision, content, artistId, artistName) {
  const button = node("button", "musicbrainz-info-link musicbrainz-menu", "MusicBrainz");
  button.type = "button";
  button.setAttribute("aria-haspopup", "dialog");
  button.onclick = () => openMusicBrainzActions(decision, content, artistId, artistName);
  return button;
}
function openMusicBrainzActions(decision, content, artistId, artistName) {
  if (processingBlocked() || activeArtworkDecision() !== decision || $("advancedDialog").open) return;
  const modal = $("advancedDialog"), viewport = window.visualViewport;
  const options = node("div", "mb-options");
  const info = externalLink(node("a", "", "MB INFO"), artistId
    ? "https://musicbrainz.org/artist/" + encodeURIComponent(artistId)
    : "https://musicbrainz.org/search?query=" + encodeURIComponent(artistName) + "&type=artist&method=indexed");
  const search = node("button", "", "MB Search");
  const advanced = node("button", "", "MB Advanced");
  search.type = advanced.type = "button";
  const current = () => modal.open && modal.selection === state.selectionRequest
    && activeArtworkDecision() === decision && !processingBlocked();
  info.addEventListener("click", () => modal.close());
  const compResults = decision?.jobKind === "comp" && decision.kind === "musicbrainz-results";
  const retry = compResults && decision.context?.musicbrainz_retry && $("musicbrainzReview").querySelector(".mb-retry");
  if (compResults && !decision.context?.local_first && !retry) search.title = "Show current MusicBrainz results";
  search.onclick = () => {
    if (!current()) return;
    modal.close();
    if (decision?.context?.local_first) return runAction(() => submitQueuedDecision("m"));
    if (retry) {
      if (retry.disabled) retry.scrollIntoView({block:"nearest"});
      else retry.click();
      return;
    }
    if (compResults) {
      // These results are already in the current prompt. Sending "m"
      // again is only valid while reviewing local artwork.
      $("musicbrainzReview").querySelector(".musicbrainz-results-controls")?.scrollIntoView({block:"start"});
      return;
    }
    return runAction(chooseMusicBrainz);
  };
  const show = (title, body) => {
    $("advancedTitle").textContent = title;
    $("closeAdvanced").setAttribute("aria-label", "Close " + title);
    $("advancedBody").replaceChildren(body);
    modal.scrollTop = 0;
  };
  advanced.onclick = () => {
    if (!current()) return;
    show("MusicBrainz Advanced", content);
    content.querySelector("input")?.focus({preventScroll:true});
  };
  options.append(info, search, advanced);
  show("MusicBrainz", options);
  modal.review = decision;
  modal.selection = state.selectionRequest;
  const fit = () => {
    modal.style.setProperty("--visible-height", (viewport?.height || innerHeight) + "px");
    modal.style.setProperty("--visible-top", (viewport?.offsetTop || 0) + "px");
  };
  fit();
  viewport?.addEventListener("resize", fit);
  viewport?.addEventListener("scroll", fit);
  modal.onclose = () => {
    viewport?.removeEventListener("resize", fit);
    viewport?.removeEventListener("scroll", fit);
    modal.review = null;
    $("advancedBody").replaceChildren();
  };
  $("closeAdvanced").onclick = () => modal.close();
  modal.showModal();
}
function musicBrainzAuthorityEditor(decision, currentAlbum = null) {
  const albumSearch = !decision || decision.jobKind === "direct-musicbrainz"
    || (decision.jobKind === "scan" && state.editorMode === "album" && !state.album?.fallback);
  const authority = decision?.authority || {}, details = node("div", "musicbrainz-authority-editor");
  const key = JSON.stringify([state.selectionRequest, decision?.jobId, decision?.payload?.album_id || state.album?.id,
    decision?.context?.track_title, currentCompSelectionScope()]);
  if (state.advancedMusicBrainz?.key !== key) state.advancedMusicBrainz = {key, values: {}};
  const search = state.advancedMusicBrainz;
  if (currentAlbum) details.append(currentAlbum);
  details.append(node("p", "musicbrainz-advanced-limit", "Best 80% of matches · up to 20 editions per family · 100 total"));
  const fields = node("form", "musicbrainz-authority-fields");
  const apply = node("button", "advanced-submit", "Search MusicBrainz"); apply.type = "submit";
  const update = () => { apply.disabled = !Object.values(search.values).some(value => value.trim()); };
  for (const [field, label, placeholder] of [
    ["link", "MusicBrainz link", albumSearch
      ? "Paste a release link, then select the album" : "Paste a release link to choose its cover"],
    ["artist", "Artist", "Artist name or alias"],
    ["album", "Album", "Album or release title"],
    ["track", "Track Title", authority.track || decision?.context?.track_title || "Track title or alias"],
    ["recording_id", "Recording ID", authority.recording_mbid || "Recording MBID"],
    ["artist_id", "Artist ID", authority.artist_mbids || "Artist MBID"],
  ]) {
    const wrapper = node("label", "", label), input = node("input");
    input.name = field; input.placeholder = placeholder; input.value = search.values[field] || ""; input.maxLength = 512;
    input.addEventListener("input", () => { search.values[field] = input.value; update(); });
    wrapper.append(input); fields.append(wrapper);
  }
  update();
  fields.addEventListener("submit", event => {
    event.preventDefault();
    if (apply.disabled || processingBlocked() || activeArtworkDecision() !== decision
        || $("advancedDialog").selection !== state.selectionRequest) return;
    const advanced = {...search.values};
    $("advancedDialog").close();
    runAction(() => albumSearch
      ? chooseMusicBrainz(null, advanced)
      : submitQueuedDecision(JSON.stringify({action: "manual-advanced-search", ...advanced})));
  });
  fields.append(apply); details.append(fields);
  return details;
}
function compPreferenceScope(payload) {
  if (payload?.artist_id) return "artist:" + payload.artist_id;
  return payload?.album_id ? "album:" + payload.album_id : "";
}
function visibleCompPreferenceScope() {
  if (state.editorMode === "artist" && state.compReportVisible && state.artist?.id) return "artist:" + state.artist.id;
  if (state.editorMode === "fallback" && state.album?.id) return "album:" + state.album.id;
  return "";
}
// A provider preference only preselects a returned edition for review. It
// never adds a library match, authorizes bulk actions or supplies track IDs.
function candidateAlbumRef(item) {
  const title = item.title?.trim(), artist = item.artist?.trim();
  if (!title || !artist) return "";
  return "candidate:" + JSON.stringify([artist.toLowerCase(), title.toLowerCase(), item.album_key || ""]);
}
function compPreferenceSource(item) {
  return !!item?.album_ref && (item.candidateNumber > 0 || ["artist-album-cover", "artist-album-cover-title"].includes(item.kind)
    || (item.kind === "embedded-track" && (item.verified_comp === true || item.corroborated === true)));
}
function matchingCompTracks(item, decision) {
  const scope = queuedCompDecisionScope(decision);
  if (!scope?.track_key || compPreferenceScope(scope) !== visibleCompPreferenceScope() ||
      !item?.match_keys?.length || !compPreferenceSource(item) || item.comp_match !== "navidrome") return [];
  const keys = new Set(item.match_keys);
  const matches = compReportGroups().flatMap(group => group.tracks.filter(track => keys.has(track.key))
    .map(track => ({group, track, current: group.id === scope.album_id && track.key === scope.track_key})));
  return matches.some(entry => entry.current) ? matches : [];
}

function preferCompAlbum(decision, index, preferred) {
  const item = decision.existingArtwork[index], scope = compPreferenceScope(queuedCompDecisionScope(decision));
  if (!scope || scope !== visibleCompPreferenceScope() || !compPreferenceSource(item)) return;
  const matches = matchingCompTracks(item, decision);
  const preferOnly = () => {
    state.compPreferredAlbum = preferred ? null : {scope, albumRef: item.album_ref, provider:item.provider};
    if (item.candidateNumber) decision.songAlbum = preferred ? null : item.album_key;
    // Reselecting the same cover would discard its prepared edits and upscale.
    if (preferred || decision.selectedExisting === index) renderMusicBrainzWorkspace();
    else return selectExistingMusicBrainzArtwork(index);
  };
  if (!matches.length) {
    if (item.comp_match === "navidrome") throw new Error("This report changed. Select the track again.");
    return preferOnly();
  }

  const dialog = node("dialog", "comp-match-dialog");
  dialog.setAttribute("aria-label", "Preferred album artwork");
  const header = node("div", "comp-match-heading");
  if (item.image) header.append(image(compPreviewSource(item.image), "", item.title));
  const copy = node("div");
  copy.append(node("strong", "", item.title), node("p", "", item.artist || state.artist?.name || ""),
    node("span", "", item.verified_comp
      ? "Use this verified COMP cover for the same song and artist in this report."
      : "Use the saved album cover for matching tracks in this report."));
  header.append(copy);
  const list = node("div", "comp-match-list");
  const actions = node("div", "album-category-actions");
  const cancel = node("button", "", "Cancel");
  const remember = node("button", "", preferred ? "Clear preference" : "Prefer only");
  const embed = node("button", "album-category-save");
  const choices = matches.map(({group, track, current}) => {
    const row = node("label"), check = node("input");
    const verified = compTrackVerified(track) || track.completed === true;
    check.type = "checkbox";
    check.checked = !verified;
    check.disabled = current && !verified;
    const text = node("span");
    text.append(node("strong", "", compTrackTitle(track)), node("small", "", state.editorMode === "fallback" ? track.artist || group.name : group.name));
    row.append(check, text);
    if (verified) row.append(node("small", "verified", "Verified"));
    if (current) row.append(node("small", "", "Current"));
    list.append(row);
    return {check, verified, current, key: track.key};
  });
  const verified = choices.filter(entry => entry.verified);
  const include = node("input");
  if (verified.length) {
    const label = node("label", "comp-match-verified");
    include.type = "checkbox";
    include.onchange = () => {
      for (const entry of verified) entry.check.checked = include.checked;
      update();
    };
    label.append(include, node("span", "", "Include verified tracks (" + verified.length + ")"));
    copy.append(label);
  }
  const selected = () => choices.filter(entry => entry.check.checked);
  const update = () => {
    const targets = selected();
    include.checked = verified.every(entry => entry.check.checked);
    include.indeterminate = !include.checked && verified.some(entry => entry.check.checked);
    embed.disabled = !targets.some(entry => entry.current);
    embed.textContent = "Embed matches (" + targets.length + ")";
  };
  list.addEventListener("change", update);
  update();
  const submit = action => {
    dialog.close();
    runAction(() => {
      const live = activeArtworkDecision();
      if (decision.jobId !== live?.jobId || decision.nonce !== live?.nonce ||
          live.existingArtwork?.[index]?.album_ref !== item.album_ref || visibleCompPreferenceScope() !== scope
          || !queuedCompOwnsSelectedTrack(live))
        throw new Error("This review changed. Select the album again.");
      return action();
    });
  };
  cancel.onclick = () => dialog.close();
  remember.onclick = () => submit(preferOnly);
  embed.onclick = () => submit(async () => {
    const targets = selected();
    state.compPreferredAlbum = {scope, albumRef: item.album_ref};
    state.pendingCompWrite = {jobId: decision.jobId, nonce: decision.nonce};
    try {
      await submitQueuedDecision(JSON.stringify({action: "webgui-embed-matches", number: index + 1,
        track_keys: targets.map(entry => entry.key), verified_keys: targets.filter(entry => entry.verified).map(entry => entry.key)}),
        {embeddingComp: true});
    } catch (error) {
      finishQueuedCompWrite({id: decision.jobId});
      throw error;
    }
  });
  actions.append(cancel, remember, embed);
  dialog.append(header, list, node("p", "comp-match-help",
    "Include the current track to embed. Verified tracks stay unchanged unless selected."), actions);
  dialog.addEventListener("close", () => dialog.remove(), {once: true});
  (document.fullscreenElement || document.body).append(dialog);
  dialog.showModal();
  cancel.focus();
}

// A menu choice only sets the next provider query. It never selects pixels,
// replaces a prepared preview or changes a MusicBrainz identity.
function albumArtworkPicker(host, label, choices, current, change, search, actionLabel) {
  const picker = node("div", "comp-song-albums");
  const choose = node("select");
  choose.setAttribute("aria-label", label);
  let group;
  for (const entry of choices) {
    if (!group || group.label !== entry.group) {
      group = node("optgroup");
      group.label = entry.group;
      choose.append(group);
    }
    const option = node("option", "", entry.label);
    option.value = entry.value;
    option.selected = entry.key === current;
    group.append(option);
  }
  const find = node("button", "song-search");
  find.type = "button";
  find.dataset.processingControl = "";
  find.title = "Search enabled artwork sources for the selected edition";
  const field = node("div", "album-search-field");
  const currentLabel = node("span");
  currentLabel.setAttribute("aria-hidden", "true");
  field.append(currentLabel, choose);
  const update = () => {
    const entry = choices[choose.selectedIndex];
    currentLabel.textContent = entry.label;
    choose.title = entry.label;
    find.textContent = actionLabel?.(entry.key) || "Find album artwork";
  };
  choose.onchange = () => {
    if (!choose.isConnected) return;
    change(choices[choose.selectedIndex].key);
    update();
  };
  find.onclick = () => runAction(() => {
    if (find.isConnected) return search(choices[choose.selectedIndex]);
  });
  update();
  picker.append(field, find);
  host.append(node("h3", "", label + " · " + choices.length), picker);
}

function addCoverPreference(card, button) {
  const pair = node("div", "candidate-preference");
  pair.append(card.querySelector("button"), button);
  card.append(pair);
}

function renderMusicBrainzWorkspace() {
  const host = $("musicbrainzReview"), decision = activeArtworkDecision();
  const pane = $("taskChoices");
  const same = host.currentReview === decision;
  const top = same ? pane?.scrollTop : 0;
  const inner = same ? host.scrollTop : 0;
  const focus = same && host.contains(document.activeElement) ? document.activeElement.dataset.releaseIndex : null;
  host.currentReview = decision;
  clear(host);
  if (decision?.kind !== "musicbrainz-results") { host.hidden = true; return; }
  host.hidden = false;
  const identity = decision.context?.identity || {}, authority = decision.authority || {};
  const trackArtist = identity.friendly_artist || decision.context?.track_artist || authority.artist || "Unknown artist";
  const trackTitle = identity.friendly_title || decision.context?.track_title || authority.track || "Unknown recording";
  const heading = node("div", "musicbrainz-review-heading"), copy = node("div");
  const directAlbum = decision.jobKind === "direct-musicbrainz";
  const comp = decision.jobKind === "comp";
  // A synthetic hover/focus precedes a tap in Safari. Opening an empty
  // inline COMP preview then would move the action out from under the tap.
  // Focus returns to the selected row on a rebuild. Treating that as a
  // hover would discard its prepared thumbnail on the next pointerleave.
  const canPreviewInPlace = () => decision.jobKind !== "comp"
    || typeof displayProfiles === "undefined" || !displayProfiles.adaptive()
    || (decision.selectedResult == null && decision.selectedExisting == null
      && $("selectedFrame").childElementCount > 0 && !editableArtworkSource());
  const suggestions = decision.context?.candidate_results;
  if (comp) copy.append(node("strong", "", decision.context?.local_first && !suggestions ? "Library matches" : "Artwork sources"));
  else copy.append(node("span", "musicbrainz-kicker", "MusicBrainz"), node("h2", "", `${directAlbum ? "ALBUM" : "TRACK"}  ${trackArtist} — ${trackTitle}`));
  const artistId = String(identity.focused_artist_mbid || authority.artist_mbids || "").split(/[;,]/)[0].trim();
  heading.append(copy); host.append(heading);
  if (directAlbum && decision.assistedArtwork) {
    const {candidates, showPictures} = decision.assistedArtwork;
    const sources = [...new Set(candidates.map(candidate => candidate.source))].join(" · ");
    const show = node("button", "album-assist", sources + " artwork (" + candidates.length + ")");
    show.type = "button";
    show.onclick = () => { if (activeArtworkDecision() === decision) showPictures(); };
    host.append(show);
  }
  const statusClass = identity.status === "valid" ? " valid" : identity.status === "failed" ? " failed" : " warning";
  const identityBand = node("div", "musicbrainz-identity" + statusClass);
  if (!comp) identityBand.append(node("strong", "", `${trackArtist} — ${trackTitle}`));
  identityBand.append(
    node("span", "musicbrainz-identity-states", directAlbum
      ? `Album Artist · ${identity.artist_status || "ready"} · Release search · ${identity.recording_status || "ready"}`
      : `Artist ID · ${identity.artist_status || "unresolved"} · Recording ID · ${identity.recording_status || "unresolved"}`),
    node("span", "", identity.message || (decision.context?.local_first && suggestions
      ? "Choose artwork to embed. Album suggestions do not verify recording or artist IDs." : decision.context?.local_first
      ? "Review matching library artwork or search MusicBrainz." : "MusicBrainz identity lookup completed."))); host.append(identityBand);
  if (comp && decision.context?.musicbrainz_retry) {
    const info = decision.context.musicbrainz_retry;
    if (!identity.message?.includes(info.message)) identityBand.append(node("span", "operation-error", info.message));
    const retry = node("button", "mb-retry");
    retry.type = "button";
    identityBand.append(retry);
    configureMusicBrainzRetry(retry, info, () => {
      const current = activeArtworkDecision();
      if (current?.jobId !== decision.jobId || current.nonce !== decision.nonce || state.queuedDecisionPending) return;
      return submitQueuedDecision("__retry_musicbrainz__");
    });
  }
  if (comp && decision.context?.can_retry_sources && !suggestions?.albums?.length) {
    const sources = node("button", "song-search", "Retry candidate sources");
    sources.type = "button";
    sources.dataset.processingControl = "";
    sources.onclick = () => runAction(() => {
      if (activeArtworkDecision() === decision && !state.queuedDecisionPending)
        return submitQueuedDecision("__retry_sources__");
    });
    identityBand.append(sources);
  }
  if (decision.jobKind === "comp" && !decision.context?.local_first && identity.status !== "valid"
      && state.compPreferredAlbum?.scope && state.compPreferredAlbum.scope === compPreferenceScope(decision.payload)
      && decision.existingArtwork?.some(item => item?.kind === "artist-album-cover-title"
        && item.album_ref === state.compPreferredAlbum.albumRef)) {
    identityBand.append(node("span", "", "Embedding this cover alone does not verify the recording or artist IDs."));
  }
  if (decision.context?.advanced_search && identity.verified_recording_id)
    identityBand.append(node("span", "", `Verified Track Recording ID ${identity.verified_recording_id}`));
  const current = decision.context?.current_album || {}, authorityCard = node("section", "musicbrainz-current-album");
  const currentHeading = node("div", "musicbrainz-current-heading");
  currentHeading.append(node("strong", "", "CURRENT ALBUM · SPLINED LIBRARY AUTHORITY"));
  if (decision.jobKind === "comp") {
    const upload = node("button", "musicbrainz-info-link", "Upload Art");
    upload.type = "button";
    upload.title = "Preview and edit a cover for this COMP track";
    upload.addEventListener("click", chooseArtworkUpload);
    heading.append(upload, candidateArtButton());
  }
  authorityCard.append(currentHeading);
  const currentBody = node("div", "musicbrainz-current-body");
  const currentImage = comp ? "" : state.album?.cover || "";
  if (currentImage) {
    const cover = image(currentImage, "musicbrainz-current-cover", current.title || "Current compilation");
    cover.addEventListener("error", () => cover.remove(), {once: true});
    currentBody.append(cover);
  }
  const currentCopy = node("div"); currentCopy.append(node("b", "", current.title || state.album?.name || "Current compilation"),
    node("span", "", current.artist || "Various Artists"),
    node("small", "", current.release_id ? `MusicBrainz Release ID · ${current.release_id}` : "No MusicBrainz Release ID"));
  const applied = directAlbum && appliedAlbumChoice();
  if (applied) currentCopy.append(node("small", "operation-success", "Applied for embedding · " + applied.id));
  currentBody.append(currentCopy); authorityCard.append(currentBody);
  if (!comp) host.append(authorityCard);
  heading.append(musicBrainzActions(decision,
    musicBrainzAuthorityEditor(decision, comp ? authorityCard : null), artistId, trackArtist));
  const existing = decision.existingArtwork || [];
  if (existing.some(Boolean) || decision.context?.candidate_results) {
    const section = node("section", "musicbrainz-result-section existing");
    // Keep original prompt numbers even when grouping matching albums above other options.
    const albums = node("div", "musicbrainz-existing-grid");
    const other = node("div", "musicbrainz-existing-grid");
    const candidates = node("div", "musicbrainz-existing-grid");
    let groupLabel = "", visibleCovers = 0;
    existing.forEach((item, index) => {
      if (!item || (item.candidateNumber && (!item.image || !candidateVisible(item)))) return;
      const cards = item.candidateNumber ? candidates :
        comp && item.kind === "artist-album-cover" && item.comp_match === "navidrome" ? albums : other;
      if (item.candidateNumber) {
        visibleCovers++;
        if (suggestions?.preview_range && item.group && groupLabel !== item.group) {
          groupLabel = item.group;
          cards.append(node("h4", "comp-cover-group", groupLabel));
        }
      }
      const selected = decision.selectedExisting === index;
      const details = [item.artist || trackArtist, item.year].filter(Boolean).join(" · ");
      const detail = item.candidateNumber
          ? [item.edition, item.width + " × " + item.height, item.recommended ? "Recommended" : item.policy_reason].filter(Boolean).join(" · ")
          : item.related ? "Review cover · " + item.related
          : item.comp_match === "navidrome"
          ? (item.corroborated ? "Matched COMP artwork" : item.verified_comp ? "Verified COMP artwork" : item.kind === "embedded-track" ? "Existing COMP artwork" : "Artist album cover") + " · Navidrome song match"
          : item.comp_match === "isrc" ? "Existing COMP artwork · ISRC, artist and title match"
          : item.comp_match === "recording" ? "Existing COMP artwork · Recording and artist match"
          : item.kind === "embedded-track" ? "Embedded front artwork"
          : ["recording-match", "artist-album-cover"].includes(item.kind) ? "Recording and Artist ID match" : "Artist and title match";
      const card = artworkResultRow(item, selected, item.title || "Existing Album", details, detail, comp,
        comp ? () => runAction(() => selectExistingMusicBrainzArtwork(index)) : null);
      if (comp) {
        const scope = compPreferenceScope(queuedCompDecisionScope(decision));
        if (scope && scope === visibleCompPreferenceScope() && compPreferenceSource(item)) {
          const preferred = state.compPreferredAlbum?.scope === scope
            && state.compPreferredAlbum.albumRef === item.album_ref;
          const useAlbum = node("button", "musicbrainz-existing-select",
            preferred ? "Clear preference" : item.candidateNumber ? "Preferred Album" : "Prefer for matches");
          useAlbum.type = "button";
          useAlbum.setAttribute("aria-pressed", String(preferred));
          const count = matchingCompTracks(item, decision).length;
          if (count) useAlbum.textContent = (preferred ? "Preferred" : "Prefer for matches") + " (" + count + ")";
          useAlbum.addEventListener("click", () => runAction(() => preferCompAlbum(decision, index, preferred)));
          if (item.candidateNumber) {
            useAlbum.title = "Prefer this album when offered again in this report";
            addCoverPreference(card, useAlbum);
          } else if (count || item.comp_match !== "navidrome") card.append(useAlbum);
        }
      } else {
        card.tabIndex = 0;
        card.addEventListener("click", () => { decision.selectedExisting = index; decision.selectedResult = null; renderMusicBrainzWorkspace(); renderReview(); });
      }
      const previewExisting = () => {
        if (!canPreviewInPlace()) return;
        if (decision.hoveredExisting !== index) clearCompDerivedPreview();
        decision.hoveredExisting = index; renderReview();
      };
      card.addEventListener("pointerenter", previewExisting);
      card.addEventListener("mouseenter", previewExisting);
      card.addEventListener("focusin", previewExisting);
      card.addEventListener("pointerleave", () => { if (decision.hoveredExisting === index) { clearCompDerivedPreview(); decision.hoveredExisting = null; renderReview(); } });
      cards.append(card);
    });
    if (albums.childElementCount)
      section.append(node("h3", "", "Matching albums (" + albums.childElementCount + ")"), albums);
    if (other.childElementCount) {
      const label = directAlbum ? "BEST MATCH · EXISTING SPLINED ALBUM ARTWORK"
        : albums.childElementCount ? "Other local artwork" : "Local artwork";
      section.append(node("h3", "", label), other);
    }
    if (suggestions) {
      const range = suggestions.preview_range;
      const pageButton = (text, action, disabled=false) => {
        const button = node("button", "song-search", text);
        button.type = "button";
        button.dataset.processingControl = "";
        button.disabled = disabled;
        button.onclick = () => runAction(() => {
          if (activeArtworkDecision() === decision && !state.queuedDecisionPending)
            return submitQueuedDecision(action);
        });
        return button;
      };
      const pageControls = () => {
        const bar = node("div", "comp-cover-pages");
        bar.append(node("strong", "", `iTunes · ${range.first}–${range.last} of ${range.total}`),
          pageButton("← Previous", "__comp_previous__", range.first === 1),
          pageButton("Next →", "__comp_next__", range.last === range.total));
        return bar;
      };
      if (suggestions.albums?.length) {
        albumArtworkPicker(section, "Albums containing this song", suggestions.albums.map((album, i) => ({
          group: album.group, key: album.album_key, value: String(i + 1),
          label: [album.title, album.artist, album.edition].filter(Boolean).join(" · "),
        })), decision.songAlbum || suggestions.selected_album || range?.album_key,
          key => { decision.songAlbum = key; },
          ({value}) => {
            if (activeArtworkDecision() === decision && !state.queuedDecisionPending)
              return submitQueuedDecision("__comp_album_" + value + "__");
          },
          key => decision.context?.musicbrainz_retry ? "Retry candidate sources" :
            suggestions.more_album_sources && key === suggestions.selected_album ? "More via MusicBrainz" : "");
      }
      const paged = range && (range.first > 1 || range.last < range.total);
      if (decision.context.can_return_previews)
        section.append(pageButton("← Album previews", "__comp_back__"));
      if (paged) section.append(pageControls());
      section.append(node("h3", "", [suggestions.album || "Candidate artwork", visibleCovers].join(" · ")));
      if (visibleCovers) section.append(candidates);
      else section.append(node("p", "musicbrainz-empty", suggestions.candidates.length
        ? "No covers match your candidate filters." : suggestions.albums?.length && !suggestions.selected_album
          ? "Choose an album to search enabled sources." : "No artwork found from configured sources."));
      if (paged && visibleCovers > 4) section.append(pageControls());
      if (suggestions.warnings?.length) section.append(node("p", "musicbrainz-empty", suggestions.warnings.join(" · ")));
      if (suggestions.offer_nl) {
        const market = node("button", "song-search", "Search iTunes NL");
        market.type = "button";
        market.dataset.processingControl = "";
        market.onclick = () => runAction(() => {
          if (activeArtworkDecision() === decision && !state.queuedDecisionPending)
            return submitQueuedDecision("__comp_nl__");
        });
        section.append(market);
      }
    }
    host.append(section);
  }
  if (decision.jobKind === "comp" && $("taskReport")) appendPreviousReleases(host, decision);
  const controls = node("div", "musicbrainz-results-controls");
  if (!decision.context?.local_first) {
    controls.append(node("strong", "", comp ? "MusicBrainz releases" :
      "MusicBrainz Results · Artist Albums, Best Match, then Other · % by family"));
    appendMusicBrainzFilters(controls, decision); host.append(controls);
  }
  const visible = (decision.options || []).map((option, originalIndex) => ({...option, originalIndex})).filter(option =>
    (!decision.artistFilter || musicBrainzFilterArtist(decision, option).toLowerCase() === decision.artistFilter.toLowerCase())
    && (!decision.releaseTypeFilter || String(option.release_class || "").toLowerCase() === decision.releaseTypeFilter.toLowerCase()));
  const labels = ["ARTIST ALBUM RELEASE FAMILIES", "BEST MATCH · 90–100%"];
  labels.push("OTHER MATCHING RELEASES · SOUNDTRACKS, COMPILATIONS & APPEARANCES");
  const families = musicBrainzFamilies(visible, trackArtist, !directAlbum);
  labels.forEach((label, sectionIndex) => {
    const rows = families.filter(family => family.section === sectionIndex);
    if (!rows.length) return;
    const section = node("section", "musicbrainz-result-section"); section.append(node("h3", "", label));
    rows.forEach(family => {
      const familyHost = node("div", "musicbrainz-family");
      const linkedArtwork = family.options.some(({option}) => option.match_basis === "linked-artwork");
      const scoreLabel = family.score + (decision.context?.advanced_search ? "% search relevance" : "% match");
      const familyLabel = [!linkedArtwork && decision.context?.advanced_search ? trackArtist : "",
        linkedArtwork ? "Linked artwork" : scoreLabel, "Release Family", family.title].filter(Boolean).join(" · ");
      familyHost.append(node("h4", "", familyLabel));
      family.options.forEach(({option, index}) => {
        const resultIndex = Number.isInteger(option.originalIndex) ? option.originalIndex : index;
        const selected = decision.selectedResult === resultIndex;
        const row = node("button", "musicbrainz-release-row" + (selected ? " selected" : "")
          + (option.selection_state ? " " + option.selection_state : "")); row.type = "button";
        row.setAttribute("aria-label", `Select MusicBrainz release ${resultIndex + 1}: ${option.title || family.title}`);
        row.dataset.releaseIndex = resultIndex;
        row.setAttribute("aria-pressed", String(selected));
        row.append(node("span", "musicbrainz-release-radio", selected ? "●" : "○"));
        const rowCopy = node("span", "musicbrainz-release-copy");
        const recordingCredit = !directAlbum && option.recording_artist
          && (option.recording_artist.toLowerCase() !== trackArtist.toLowerCase()
            || (option.track || "").toLowerCase() !== trackTitle.toLowerCase())
          ? [option.recording_artist, option.track].filter(Boolean).join(" — ") : "";
        const showVerifiedRecording = decision.context?.advanced_search
          && option.match_basis === "exact-recording" && option.recording_id;
        rowCopy.append(node("strong", "", option.title || family.title),
          node("small", "", [option.release_artist || trackArtist, option.country, option.date, option.release_class, option.id].filter(Boolean).join(" · ")),
          node("small", "musicbrainz-release-state", [recordingCredit, showVerifiedRecording ? "" : (option.match_label || String(option.match_basis || "").replaceAll("-", " ")), option.resolution,
            option.selection_state === "current" ? "current release" : option.selection_state === "visited" ? "reviewed" : ""].filter(Boolean).join(" · ")));
        if (showVerifiedRecording)
          rowCopy.append(node("small", "musicbrainz-release-state", `Verified Recording ID ${option.recording_id}`));
        row.append(rowCopy);
        let hoverTimer;
        const previewResult = () => {
          clearTimeout(hoverTimer);
          hoverTimer = setTimeout(() => {
            if (row.isConnected && (!directAlbum || decision.selectedResult == null) && canPreviewInPlace()
                && decision.hoveredResult !== resultIndex) previewMusicBrainzResult(decision, resultIndex);
          }, 180);
        };
        row.addEventListener("pointerenter", previewResult);
        row.addEventListener("mouseenter", previewResult);
        row.addEventListener("focus", previewResult);
        row.addEventListener("blur", () => clearTimeout(hoverTimer));
        row.addEventListener("pointerleave", () => {
          clearTimeout(hoverTimer);
          if (decision.hoveredResult === resultIndex) {
            if (decision.selectedResult !== resultIndex && coverActivity?.option === decision.options[resultIndex])
              void cancelDirectSearch(coverActivity);
            clearCompDerivedPreview(); decision.hoveredResult = null; renderReview();
          }
        });
        row.addEventListener("click", () => {
          clearTimeout(hoverTimer);
          previewMusicBrainzResult(decision, resultIndex, true);
        });
        familyHost.append(row);
        if (selected) {
          const rowActions = node("div", "musicbrainz-release-actions");
          const candidates = node("button", decision.jobKind === "comp" ? "" : "primary", "Generate Candidate Artwork"); candidates.type = "button";
          candidates.title = "Search every enabled artwork source for this selected MusicBrainz release";
          candidates.addEventListener("click", () => runAction(() => submitQueuedDecision(resultIndex + 1)));
          rowActions.append(candidates);
          if (option.musicbrainz_url) {
            rowActions.append(externalLink(node("a", "", "Open MB Page"), option.musicbrainz_url));
          }
          const rowBack = node("button", "", "Back to Candidates"); rowBack.type = "button"; rowBack.disabled = decision.context?.can_back === false;
          rowBack.addEventListener("click", () => runAction(() => submitQueuedDecision("__manual_candidates__")));
          const rowKeep = node("button", "", "Keep Current"); rowKeep.type = "button";
          rowKeep.addEventListener("click", () => runAction(() => submitQueuedDecision("b")));
          if (!comp) rowActions.append(rowBack, rowKeep);
          familyHost.append(rowActions);
        }
      });
      section.append(familyHost);
    }); host.append(section);
  });
  if (!visible.length && !decision.context?.local_first && !decision.context?.musicbrainz_retry) host.append(node("p", "musicbrainz-empty", (decision.options || []).length
    ? "No MusicBrainz release families match the current filters."
    : `MusicBrainz returned no selectable release families for ${trackArtist} — ${trackTitle}. Choose MusicBrainz → MB Advanced or keep the current track unchanged.`));
  if (decision.authoritySaved?.message) host.append(node("p", "operation-success", decision.authoritySaved.message));
  distinctDiagnostics(decision.diagnostics).forEach(message => host.append(node("p", "operation-error", message)));
  const actions = node("div", "musicbrainz-review-actions");
  if (decision.jobKind !== "comp") {
    const upload = node("button", "", "Upload Art"); upload.type = "button";
    upload.addEventListener("click", chooseArtworkUpload);
    actions.append(upload, candidateArtButton());
  }
  const processing = state.launchActive || activeLaunchJobs().length > 0
    || ["scan", "comp", "direct-musicbrainz"].includes(decision.jobKind);
  if (processing && !comp) {
    const stop = node("button", "stop-process", state.launchStopping ? "STOPPING" : "STOP PROCESS"); stop.type = "button";
    stop.disabled = state.launchStopping; stop.addEventListener("click", () => runAction(stopCandidateWork)); actions.append(stop);
  }
  const back = node("button", "", "Back to Candidates"); back.type = "button";
  back.disabled = decision.context?.can_back === false;
  back.title = back.disabled ? "Select a release before opening artwork candidates" : "Return to the selected release's artwork candidates";
  back.addEventListener("click", () => runAction(() => submitQueuedDecision("__manual_candidates__")));
  const keep = node("button", "", "Keep Current"); keep.type = "button"; keep.addEventListener("click", () => runAction(() => submitQueuedDecision("b")));
  const selectedOption = Number.isInteger(decision.selectedResult) ? decision.options[decision.selectedResult] : null;
  const downloadableCover = musicBrainzArtworkSource(selectedOption);
  if (downloadableCover) {
    const download = node("a", "", "Download Art");
    download.href = downloadableCover;
    download.download = "";
    actions.append(download);
  }
  if (!comp && selectedOption?.musicbrainz_url) {
    actions.append(externalLink(node("a", "", "Open MB Page"), selectedOption.musicbrainz_url));
  }
  const useExisting = decision.selectedExisting !== null && decision.selectedExisting !== undefined;
  if (comp) {
    if (!back.disabled) heading.append(back);
  } else actions.append(back, keep);
  if (useExisting && decision.jobKind !== "comp") {
    const use = node("button", "primary", "Use Existing Artwork"); use.type = "button";
    use.addEventListener("click", () => runAction(useSelectedExistingMusicBrainzArtwork));
    actions.append(use);
  }
  if (actions.childElementCount) host.append(actions);
  if (pane) pane.scrollTop = top || 0;
  host.scrollTop = inner;
  if (focus != null) host.querySelector('[data-release-index="' + focus + '"]')?.focus({preventScroll:true});
}

// Remember release identities for this report only. Every suggestion must
// still be a real option for the new Track, with its own index and source.
function compReleaseHistory(decision) {
  const scope = decision.payload?.artist_id ? "artist:" + decision.payload.artist_id :
    "album:" + decision.context?.album_id;
  if (state.compReleaseReview?.scope !== scope)
    state.compReleaseReview = {scope, picks:new Map(), artwork:new Map(), preferred:null};
  return state.compReleaseReview;
}
// Carry only the source image across tracks. The new decision owns its
// release index, identity evidence, adjustments and prepared thumbnail.
function rememberReleaseImage(history, option) {
  const source = musicBrainzArtworkSource(option);
  if (!source) return;
  const {artwork_preview_width, artwork_preview_height, artwork_preview_bytes, resolution} = option;
  history.artwork.set(option.id, {artwork_preview_url:source, artwork_preview_width,
    artwork_preview_height, artwork_preview_bytes, resolution});
}
function compReviewTrack(decision) {
  return JSON.stringify([decision.context?.album_id, decision.context?.track_key]);
}
function appendPreviousReleases(host, decision) {
  const history = compReleaseHistory(decision);
  const previous = new Set([...history.picks].filter(([key]) => key !== compReviewTrack(decision))
    .map(([,release]) => release));
  const cards = node("div", "musicbrainz-existing-grid");
  decision.options.forEach((option, index) => {
    if (!option.id || !previous.has(option.id)) return;
    if (!musicBrainzArtworkSource(option)) Object.assign(option, history.artwork.get(option.id));
    const selected = decision.selectedResult === index;
    const card = node("div", "musicbrainz-existing-card" + (selected ? " selected" : ""));
    const url = musicBrainzArtworkSource(option);
    if (url) card.append(image(url, "", option.title));
    card.append(node("strong", "", option.title), node("span", "", option.release_artist || ""),
      node("small", "", [option.date, option.country, option.id].filter(Boolean).join(" · ")));
    const select = node("button", "musicbrainz-existing-select", selected ? "Selected" : "Use cover");
    select.type = "button";
    select.onclick = () => previewMusicBrainzResult(decision, index, true);
    const preferred = history.preferred === option.id;
    const prefer = node("button", "musicbrainz-existing-select",
      preferred ? "CLEAR ALBUM PREFERENCE" : "SELECT FOR FUTURE MATCHES");
    prefer.type = "button";
    prefer.setAttribute("aria-pressed", String(preferred));
    prefer.onclick = () => {
      if (activeArtworkDecision() !== decision) return;
      history.preferred = preferred ? null : option.id;
      if (preferred || selected) renderMusicBrainzWorkspace();
      else previewMusicBrainzResult(decision, index, true);
    };
    card.append(select, prefer);
    cards.append(card);
  });
  if (cards.childElementCount) {
    const section = node("section", "musicbrainz-result-section existing previous-releases");
    section.append(node("h3", "", "EXISTING · PREVIOUSLY SELECTED MUSICBRAINZ ALBUMS"), cards);
    host.append(section);
  }
}
function musicBrainzPreviewOption(decision = activeArtworkDecision()) {
  if (decision?.kind !== "musicbrainz-results") return null;
  const index = Number.isInteger(decision.hoveredResult) ? decision.hoveredResult : decision.selectedResult;
  return Number.isInteger(index) ? decision.options?.[index] || null : null;
}
async function loadMusicBrainzArtworkPreview(decision, index) {
  const option = decision?.options?.[index];
  if (!option || musicBrainzArtworkSource(option)) return;
  if (coverActivity?.option === option && !coverActivity.stopping) return;
  void cancelDirectSearch(coverActivity);
  const activity = directSearch("/api/musicbrainz/artwork-preview", {
    release_id: option.id || "", release_group_id: option.release_group_id || "",
  });
  activity.option = option;
  coverActivity = activity;
  const history = decision.jobKind === "comp" && $("taskReport") && option.id ? compReleaseHistory(decision) : null;
  option.artwork_preview_loading = true;
  option.artwork_preview_error = "";
  if (musicBrainzPreviewOption(decision) === option) renderReview();
  try {
    const result = await activity.result;
    if (activity.stopping || coverActivity !== activity) return;
    option.artwork_preview_url = result.image || "";
    option.artwork_preview_width = Number(result.width || 0);
    option.artwork_preview_height = Number(result.height || 0);
    option.artwork_preview_bytes = Number(result.bytes || 0);
    option.resolution = option.artwork_preview_width && option.artwork_preview_height
      ? `${option.artwork_preview_width} × ${option.artwork_preview_height}` : "";
    if (history && history.picks.get(compReviewTrack(decision)) === option.id) rememberReleaseImage(history, option);
  } catch (error) {
    if (!activity.stopping) option.artwork_preview_error = error.message || "MusicBrainz artwork is unavailable";
  } finally {
    if (coverActivity === activity) coverActivity = null;
    if (coverActivity?.option !== option) option.artwork_preview_loading = false;
    const current = activeArtworkDecision();
    if (current?.options?.[current.selectedResult] === option) renderProcessingStatus();
    if (!activity.stopping && current?.options?.[index] === option && musicBrainzPreviewOption(current) === option) {
      // A late preview must never replace a row under the pointer between down and click.
      if (current.selectedResult === index && current.jobKind !== "direct-musicbrainz") renderMusicBrainzWorkspace();
      renderReview();
      if (current.selectedResult === index && musicBrainzArtworkSource(option))
        autoCompThumbnail(current);
    }
  }
}
function previewMusicBrainzResult(decision, index, selected = false) {
  if (state.pendingCompWrite || decision !== activeArtworkDecision() || processingBlocked()) return;
  clearCompDerivedPreview();
  if (selected) {
    if (decision.selected?.uploaded && decision.selectedResult !== index) decision.selected = null;
    decision.selectedResult = index;
    decision.selectedExisting = null;
    decision.hoveredResult = decision.hoveredExisting = null;
    if (decision.jobKind === "comp" && $("taskReport") && decision.options[index]?.id) {
      const history = compReleaseHistory(decision);
      history.picks.set(compReviewTrack(decision), decision.options[index].id);
      rememberReleaseImage(history, decision.options[index]);
    }
    renderMusicBrainzWorkspace();
    const pane = $("taskChoices"), actions = $("musicbrainzReview").querySelector(".musicbrainz-release-actions");
    if (actions && pane && pane.scrollHeight > pane.clientHeight && ["auto","scroll"].includes(getComputedStyle(pane).overflowY)) {
      const box = pane.getBoundingClientRect(), target = actions.getBoundingClientRect();
      pane.scrollTop += Math.min(0, target.top - box.top) || Math.max(0, target.bottom - box.bottom);
    }
  } else decision.hoveredResult = index;
  renderReview();
  if (selected && musicBrainzArtworkSource(decision.options[index])) autoCompThumbnail(decision);
  else void loadMusicBrainzArtworkPreview(decision, index);
  if (selected) renderProcessingStatus();
}
function musicBrainzExistingPreview(decision = activeArtworkDecision()) {
  if (decision?.kind !== "musicbrainz-results") return null;
  const index = Number.isInteger(decision.hoveredExisting) ? decision.hoveredExisting : decision.selectedExisting;
  return Number.isInteger(index) ? decision.existingArtwork?.[index] || null : null;
}
function musicBrainzExistingCandidate(decision = activeArtworkDecision()) {
  const existing = musicBrainzExistingPreview(decision);
  if (!existing?.image) return null;
  if (existing.candidateNumber) return existing;
  return {
    image: existing.image, source: existing.kind === "embedded-track" ? "Embedded matching track" : "Existing library album",
    name: existing.title || "Existing Album", width: Number(existing.width || 0), height: Number(existing.height || 0),
    bytes: Number(existing.bytes || 0), path: existing.path || "", format: existing.format || "",
  };
}
function renderQueuedCompTools() {
  const host = $("compDecisionTools"), decision = activeArtworkDecision();
  clear(host);
  // The canonical MusicBrainz workspace owns release grouping, authority,
  // filters, navigation and actions for Albums, Artist COMP and Fallback.
  // The candidate dock is retained only after Generate Candidate Artwork has
  // deliberately moved the operator into provider-candidate review.
  const active = decision?.jobKind === "comp" && decision?.kind !== "musicbrainz-results";
  host.hidden = !active; $("candidateDock").classList.toggle("comp-review-active", active);
  if (!active) return;
  const authority = decision.authority || {}, ids = node("div", "comp-authority-copy");
  ids.append(node("span", "", authority.recording_mbid ? "Recording ID verified/selected" : "Recording ID unresolved"),
    node("span", "", authority.artist_mbids ? "Artist ID verified/selected" : "Artist ID unresolved"));
  host.append(ids);
  const controls = node("div", "comp-authority-actions");
  const details = node("form", "musicbrainz-authority-fields");
  const recording = node("input"); recording.type = "text"; recording.placeholder = "Recording MBID"; recording.value = authority.recording_mbid || "";
  const artist = node("input"); artist.type = "text"; artist.placeholder = "Artist MBID"; artist.value = authority.artist_mbids || "";
  const apply = node("button", "advanced-submit", "Search MusicBrainz"); apply.type = "submit";
  details.onsubmit = event => {
    event.preventDefault();
    if (processingBlocked() || activeArtworkDecision() !== decision) return;
    $("advancedDialog").close();
    runAction(() => submitQueuedDecision(JSON.stringify({action: "manual-authority-query",
      artist_id: artist.value, recording_id: recording.value, edited: "all"})));
  };
  for (const input of [recording, artist]) {
    const label = node("label", "", input.placeholder);
    label.append(input); details.append(label);
  }
  details.append(apply);
  const artistId = String(authority.artist_mbids || "").split(/[;,]/)[0].trim();
  controls.append(musicBrainzActions(decision, details, artistId, authority.artist || decision.context?.track_artist || ""));
  host.append(controls);
  if (decision.authoritySaved?.message) host.append(node("p", "operation-success", decision.authoritySaved.message));
  const diagnostics = distinctDiagnostics(decision.diagnostics);
  if (diagnostics.length) {
    const details = node("details", "comp-diagnostics");
    details.append(node("summary", "", `Diagnostics (${diagnostics.length})`));
    const messages = node("div", "comp-diagnostics-list");
    diagnostics.forEach(message => messages.append(node("p", "operation-error", message)));
    details.append(messages); host.append(details);
  }
}
function activeLaunchJobs() {
  return (state.jobs || []).filter(job => ["scan", "comp"].includes(job.kind)
    && ["queued", "running", "waiting"].includes(job.state));
}
function renderCandidateLaunchControl(decision = activeArtworkDecision()) {
  const artist = artistArtworkActive();
  $("refreshArtist").hidden = !artist || !state.artist?.navidrome_connected;
  $("editArtist").hidden = !artist || !state.artist;
  $("editArtist").disabled = $("refreshArtist").disabled = !!state.artistArtSearch || !!state.refreshingArtist;
  const adaptive = typeof displayProfiles !== "undefined" && displayProfiles.adaptive();
  // The header may finish searching while the Album control stays on Skip.
  if (adaptive) displayProfiles.syncStop();
  const button = $("searchButton");
  if (artist || findingAlbumArt()) {
    const searching = !artist || Boolean(state.artistArtSearch);
    button.classList.toggle("stop-in-nav", adaptive && searching);
    const label = adaptive ? "Find Images" : searching ? "STOP PROCESS" : "LAUNCH";
    if (button.textContent !== label) button.textContent = label;
    button.title = searching ? (artist ? "Stop Artist Art search" : "Stop Album artwork search") : "";
    button.disabled = artist && !!state.refreshingArtist;
    return;
  }
  const advancingAlbum = state.queuedDecisionPending && state.jobs.some(job =>
    job.id === state.reviewJobId && job.kind === "scan");
  const skipping = advancingAlbum || decision?.jobKind === "scan"
    || !decision && state.albumSearchActive && state.albumSearchAlbumId === state.album?.id;
  const artistCompLaunch = !decision && state.editorMode === "artist" && state.compReportVisible;
  const fallbackCompLaunch = !decision && state.editorMode === "fallback";
  const processing = !skipping && (state.launchActive || activeLaunchJobs().length > 0);
  button.classList.toggle("stop-in-nav", adaptive && processing);
  const artistBatchLaunch = !skipping && !processing && !decision && !artistCompLaunch
    && state.editorMode === "artist" && state.workspace !== "enhance";
  const label = skipping ? "SKIP ALBUM" : processing
    ? (state.launchStopping ? "STOPPING" : "STOP PROCESS") : artistBatchLaunch && adaptive ? "Artist Albums"
    : artistCompLaunch || fallbackCompLaunch ? "LAUNCH COMP"
    : state.editorMode === "album" ? "Find Artwork" : "LAUNCH";
  if (button.textContent !== label) button.textContent = label;
  button.title = processing ? "Click to stop the active processing run"
    : artistBatchLaunch ? "Review the selected Artist's Albums" : "";
  button.disabled = skipping ? Boolean(state.writePending || state.queuedDecisionPending)
    : processing && state.launchStopping;
}
function findingAlbumArt() {
  return state.editorMode === "album" && state.launchActive && !state.launchStopping && currentAlbumSearch();
}
// Keep the original candidate identity for filtering, selection and writes.
// Some sources expose only a format, others supply the suffix in the file name.
function candidateCaption(candidate, kind = candidateKind(candidate)) {
  const name = String(candidate.name || "");
  const suffix = name.match(/\.(jpe?g|png|webp|gif|avif|heic|tiff?|bmp)$/i)?.[1];
  const format = String(suffix || candidate.format || candidate.ext || "").replace(/^image\/|^\./i, "");
  const type = kind === "banner" ? "Banner" : kind === "artist" ? "Portrait" : "Cover";
  const label = type + (/^[a-z0-9]{2,8}$/i.test(format) ? " (" + format.toUpperCase() + ")" : "");
  const dimensions = candidate.width && candidate.height ? candidate.width + " × " + candidate.height : "—";
  const detail = dimensions + (Number(candidate.bytes) > 0 ? " (" + size(candidate.bytes) + ")" : "");
  const description = !name || /splined-candidate-|(?:artist|banner)-mbid-/i.test(name)
    ? [candidate.source, label, detail].filter(Boolean).join(" · ") : name;
  return {label, detail, description};
}
// Album and COMP review use the same row. The action stays with the owning
// review so a display index can never become a queue value or release ID.
function artworkResultRow(item, selected, title, subtitle, detail, comp, choose, comparing = false) {
  const card = node("div", "musicbrainz-existing-card" + (selected ? " selected" : ""));
  card.setAttribute("role", "group");
  if (item.image) card.append(image(comp ? compPreviewSource(item.image) : candidateTileSource(item.image), "", title));
  const meta = node("small", "", detail);
  if (item.source && (!comp || item.candidateNumber)) {
    const label = artworkSourceLabel(item.source);
    label.classList.add("candidate-source-label");
    meta.prepend(label, " · ");
  }
  card.append(node("strong", "", title), node("span", "", subtitle), meta);
  if (choose) {
    const select = node("button", "musicbrainz-existing-select", comparing
      ? (selected ? "Remove" : "Compare") : selected ? "Selected" : "Use cover");
    select.type = "button";
    select.setAttribute("aria-pressed", String(selected));
    select.onclick = () => { if (!selected || comparing) choose(); };
    card.append(select);
    card.addEventListener("click", event => {
      if (!event.target.closest("button")) select.click();
    });
  }
  return card;
}

function coverSelected(candidate, decision) {
  const choice = decision ? decision.selected : state.selectedCover;
  return choice ? candidateSelectionKey(choice) === candidateSelectionKey(candidate)
    : !decision && !!candidate.image && candidate.image === editableArtworkSource();
}

function itunesEditionLabel(edition) {
  return [edition.year, edition.tracks && (edition.tracks === "1" ? "1 track" : edition.tracks + " tracks")]
    .filter(Boolean).join(" · ");
}

function albumReviewItems(decision) {
  if (decision?.jobKind !== "scan" || decision.context?.album_id !== state.album?.id) return state.candidates;
  // Folder covers belong to the local album. They have no server prompt index.
  const local = (state.album.candidates || []).filter(item =>
    !state.candidates.some(candidate => candidate.image === item.image && candidate.source === item.source));
  return local.length ? [...local, ...state.candidates] : state.candidates;
}

function preferredAlbumCover(items) {
  const pref = state.albumArtworkPreference;
  if (!pref || pref.albumId !== state.album?.id) return null;
  return items.find(item => pref.collection ? item.itunes_album?.id === pref.collection
    : item.source === pref.source && item.image === pref.image) || null;
}

function albumCoverPreference(card, item, decision, selected) {
  const preferred = preferredAlbumCover([item]) === item;
  const button = node("button", "musicbrainz-existing-select", preferred ? "Clear preference" : "Preferred Album");
  button.type = "button";
  button.title = "Prefer this cover when offered again for this album in this session";
  button.setAttribute("aria-pressed", String(preferred));
  button.onclick = () => {
    if (!card.isConnected || decision !== activeArtworkDecision() || !state.candidates.includes(item)) return;
    state.albumArtworkPreference = preferred ? null : {
      albumId: state.album.id, collection: item.itunes_album?.id, source: item.source, image: item.image,
    };
    if (!preferred && item.itunes_album) state.albumEditionTarget = item;
    if (!preferred && !selected) selectArtworkCandidate(item, "cover");
    else renderCandidates();
  };
  addCoverPreference(card, button);
}

function albumReleaseGroups(items) {
  const names = ["Artist Releases", "Soundtracks", "Various Artists", "Live / Compilations"];
  const groups = new Map(names.map(name => [name, []]));
  for (const item of items) (groups.get(item.group) || groups.get(names[0])).push(item);
  for (const [name, rows] of groups) if (!rows.length) groups.delete(name);
  return groups;
}

function renderAlbumPicker(grid, decision) {
  const choices = new Map();
  // Source and quality filters affect the pictures, not the available albums.
  for (const [group, items] of albumReleaseGroups(state.candidates)) {
    for (const item of items) {
      const album = item.itunes_album;
      if (!album?.id || !item.image || choices.has(album.id) || choices.size >= 50) continue;
      const label = [album.title, album.artist, album.market || "US", itunesEditionLabel(album),
        item.width && item.height && (item.width + " × " + item.height)].filter(Boolean).join(" · ");
      choices.set(album.id, {group, label, value: album.id, key: item});
    }
  }
  if (choices.size) {
    const selected = (state.candidates.includes(state.albumEditionTarget) && state.albumEditionTarget)
      || preferredAlbumCover(state.candidates) ||
      (decision ? decision.selected : state.selectedCover);
    albumArtworkPicker(grid, "Matching albums", [...choices.values()], selected,
      item => { state.albumEditionTarget = item; },
      ({key}) => {
        if (!processingBlocked() && activeArtworkDecision() === decision) {
          state.albumEditionTarget = key;
          return findEditionArtwork(key, decision);
        }
      });
  } else if (state.enabledSources?.includes("itunes")) {
    grid.append(node("small", "itunes-summary", "No iTunes covers returned for this album"));
  }
}

function renderCoverList(grid, visible, decision) {
  const album = state.editorMode === "album";
  const comparing = album && $("compareCovers").checked;
  const review = album && !comparing && !state.incomingAlbum && !state.album?.fallback
    && (decision ? decision.jobKind === "scan" : state.albumSearchActive);
  if (review) {
    const artist = state.artist?.id && state.artist.id === state.album?.artist_id ? state.artist.mbid : null;
    const release = appliedAlbumChoice() ? "Selected" : validMusicBrainzId(state.album?.album_mbid) ? "Present" : "Pending";
    const identity = node("div", "album-result-identity");
    identity.append(node("strong", "", "Artist ID · " + (validMusicBrainzId(artist) ? "Present" : "Pending")
      + " · Release ID · " + release), node("span", "", "Artwork suggestions do not verify artist or release IDs."));
    grid.append(identity);
  }
  const local = [], online = [];
  for (const item of visible) {
    const folder = item.uploaded || item.source === "Local Files" || item.source === "Album folder"
      || state.album?.candidates?.includes(item);
    (folder ? local : online).push(item);
  }
  const renderRow = (item, remote) => {
    const {label, detail} = candidateCaption(item, "cover");
    const selected = comparing ? state.compare.has(item.image) : coverSelected(item, decision);
    const edition = item.itunes_album;
    const title = edition?.title || item.editionTitle || item.title || item.album || decision?.context?.album || state.album?.name || label;
    const subtitle = [edition?.artist || item.artist || state.album?.artist_name,
      edition ? itunesEditionLabel(edition) : item.year, remote && review ? "" : label].filter(Boolean).join(" · ");
    const quality = item.suggested ? "Suggested" : item.selected ? "Preferred"
      : item.acceptable === false ? "Rejected" : decision && item.acceptable ? "Eligible" : "";
    const range = item.range_type || item.range_class || (decision && candidateRange(item));
    const info = [edition?.market, detail, item.recommended ? "Recommended" : item.policy_reason, quality, range,
      item.animated && "Animated WebP"].filter(Boolean).join(" · ");
    const card = artworkResultRow(item, selected, title, subtitle, info, false, () => {
      if (comparing) {
        if (selected) state.compare.delete(item.image);
        else state.compare.add(item.image);
        renderCandidates();
        artEditor.sync("album");
      } else {
        if (edition) state.albumEditionTarget = item;
        selectArtworkCandidate(item, "cover");
      }
    }, comparing);
    if (review && remote) albumCoverPreference(card, item, decision, selected);
    grid.append(card);
  };
  if (local.length) {
    grid.append(node("h3", "", "Local artwork"));
    local.forEach(item => renderRow(item, false));
  }
  // Group only the displayed rows. Gallery order and worker option numbers
  // continue to follow the original ranked response.
  if (review) renderAlbumPicker(grid, decision);
  if (review || online.length) {
    grid.append(node("h3", "", "Candidate artwork · " + online.length +
      (state.incomingAlbum ? " · Preview only until search finishes" : "")));
    if (review) {
      for (const [name, items] of albumReleaseGroups(online)) {
        grid.append(node("h4", "comp-cover-group", name));
        items.forEach(item => renderRow(item, true));
      }
    } else online.forEach(item => renderRow(item, true));
  }
  if (review && (state.enabledSources?.includes("itunes") || state.candidates.some(item => item.itunes_album))
      && !state.candidates.some(item => item.itunes_album?.market === "NL")
      && new Set(state.candidates.map(item => item.itunes_album?.id).filter(Boolean)).size < 50) {
    const nl = node("button", "song-search", "Search iTunes NL");
    nl.type = "button";
    nl.dataset.processingControl = "";
    nl.onclick = () => runAction(() => {
      if (nl.isConnected && !processingBlocked() && activeArtworkDecision() === decision)
        return findEditionArtwork(null, decision);
    });
    grid.append(nl);
  }
}

function visibleArtwork(items) {
  const query = artistArtworkActive() ? "" : $("candidateSearch").value.trim().toLowerCase();
  return items.filter(item => candidateVisible(item) &&
    (!query || [item.name, item.source, item.itunes_album?.title, item.itunes_album?.artist, item.itunes_album?.year]
      .join(" ").toLowerCase().includes(query)));
}

function renderCandidates() {
  const decision = activeArtworkDecision();
  const staleDecision = !artistArtworkActive() && !!state.queuedDecision && !decision;
  const musicBrainzResults = decision?.kind === "musicbrainz-results";
  const artistCompLaunch = !decision && state.editorMode === "artist" && state.compReportVisible;
  renderCandidateLaunchControl(decision);
  const grid = $("candidateGrid"); clear(grid);
  const covers = state.editorMode === "album" || decision?.jobKind === "comp";
  grid.classList.toggle("cover-list", covers);
  syncCandidateArt();
  renderQueuedCompTools();
  if (musicBrainzResults) {
    renderCandidateResultControls([], new Set());
    $("compareButton").disabled = true;
    $("candidateHint").textContent = [decision.context?.track_artist, decision.context?.track_title].filter(Boolean).join(" — ")
      + " · release families are shown in the main MusicBrainz workspace";
    $("candidateCount").textContent = (decision.options || []).length + " MusicBrainz releases";
    renderCandidateTypeChips();
    renderMusicBrainzWorkspace();
    return;
  }
  const candidateItems = staleDecision || (!decision && (artistCompLaunch || state.editorMode === "fallback"))
    ? [] : albumReviewItems(decision);
  const filtered = visibleArtwork(candidateItems);
  const {visible, more} = artistArtCandidatePage(filtered,
    !decision && state.editorMode === "artist" && !artistCompLaunch ? state.artistArtPage : null,
    candidateResultSource());
  const sourceControls = ["artist", "album"].includes(state.editorMode) && !artistCompLaunch && (!decision || decision.jobKind !== "comp");
  renderCandidateResultControls(sourceControls ? candidateItems : [], more);
  $("candidateCount").textContent = more.size ? visible.length + " of " + filtered.length + " candidates"
    : candidateItems.length + (candidateItems.length === 1 ? " candidate" : " candidates");
  $("compareButton").disabled = state.compare.size < 2;
  $("candidateHint").textContent = decision ? "Select a candidate to preview; save from Selected Artwork"
    : artistCompLaunch || state.editorMode === "fallback" ? "Select a track to preview its artwork"
    : state.editorMode === "album" ? "Select a cover candidate to preview" : "Blue: artist · pink: banner · wheel to browse";
  renderCandidateTypeChips();
  if (!visible.length && state.editorMode === "album" && (decision?.jobKind === "scan" || state.albumSearchActive))
    renderCoverList(grid, visible, decision);
  if (!visible.length) { grid.append(node("p", "empty-copy", decision?.jobKind === "comp"
    ? "No matching covers. Try MusicBrainz, upload a cover, or skip this track."
    : artistCompLaunch || state.editorMode === "fallback"
      ? state.server?.mode === "write" ? "Choose Find artwork to review matches for this track." : "Enable Live Write to change artwork."
    : candidateItems.length ? "No candidates match the filter."
    : $("partTabs") && artistArtworkActive() ? "Choose Find Images or Upload Art to add a portrait or banner."
    : state.editorMode === "album" && state.albumSearchActive ? "No artwork found. Try MusicBrainz or Upload Art."
    : state.editorMode === "album" ? "Choose Find Artwork to search for a cover, or Upload Art to use your own."
    : "Select an album to inspect its artwork.")); return; }
  if (covers) return renderCoverList(grid, visible, decision);
  renderArtworkTiles(grid, visible, null);
}

// Artist portraits and banners keep their role controls. Cover tiles are
// available only inside Candidate Art, with the current review as owner.
function renderArtworkTiles(grid, visible, gallery) {
  for (const [index, candidate] of visible.entries()) {
    const kind = gallery ? "cover" : candidateKind(candidate);
    const active = !gallery && [state.selectedPortrait, state.selectedBanner].some(choice =>
      choice === candidate || (candidate.image && (choice?.image === candidate.image || choice?.originalImage === candidate.image)));
    const card = node("div", "candidate-card" + (kind === "banner" ? " banner" : "") + (active ? " active" : ""));
    if (gallery) card.dataset.key = candidateSelectionKey(candidate);
    const picture = node("div", "candidate-picture");
    const {label: typeLabel, detail, description} = candidateCaption(candidate, kind);
    const main = node("button", "candidate-image-button"); main.type = "button"; main.setAttribute("aria-label", "Preview " + description);
    if (candidate.image) main.append(image(gallery?.comp ? compPreviewSource(candidate.image) : candidateTileSource(candidate.image), "", description));
    if (candidate.other_sources?.length) main.title = "Also available from " + candidate.other_sources.join(", ");
    const sourceLabel = artworkSourceLabel(candidate.source || candidate.provider ||
      (candidate.comp_match === "navidrome" ? "Navidrome" : "Local"));
    sourceLabel.classList.add("candidate-source-label");
    main.append(sourceLabel);
    const comparison = gallery ? gallery.compare : state.compare;
    const toggleCompare = () => {
      if (comparison.has(candidate.image)) comparison.delete(candidate.image);
      else comparison.add(candidate.image);
      if (gallery) syncCandidateArt();
      else renderCandidates();
    };
    main.addEventListener("click", () => gallery ? chooseCandidateTile(gallery, index) : selectArtworkCandidate(candidate,
      typeof artEditor !== "undefined" && artEditor.active() ? artEditor.target() : kind === "banner" ? "banner" : "artist"));
    picture.append(main);
    if (!gallery) {
      // Provider labels describe where an image came from, not the only role
      // the operator may assign to it. Every Artist Art candidate can be
      // staged as the blue portrait, the pink banner, or both.
      const addRole = (button, role, label, selected) => {
        // Restoring an editor draft copies the candidate object. The original image still identifies its role.
        const chosen = selected === candidate || !!($("partTabs") && selected?.image &&
          (selected.image === candidate.image || selected.originalImage === candidate.image));
        button.classList.toggle("active", chosen);
        button.type = "button";
        button.setAttribute("aria-label", "Preview as " + label + ": " + description);
        button.setAttribute("aria-pressed", String(chosen));
        button.addEventListener("click", () => {
          const index = [...grid.children].indexOf(card);
          selectCandidate(candidate, role);
          const replacement = grid.children[index]?.querySelector(".candidate-radio." + role);
          if (replacement) requestAnimationFrame(() => replacement.scrollIntoView({block:"nearest", inline:"nearest"}));
        });
        picture.append(button);
      };
      addRole(node("button", "candidate-radio artist"), "artist", "artist image", state.selectedPortrait);
      addRole(node("button", "candidate-radio banner"), "banner", "artist banner", state.selectedBanner);
    }
    if (active) picture.append(node("span", "candidate-recommended", "●"));
    card.append(picture);
    const line = node("div", "candidate-card-line");
    const title = node("strong", "", typeLabel);
    const dimensions = node("small", "candidate-resolution " + artworkRangeClass(candidate), detail);
    title.title = description;
    dimensions.title = detail;
    line.append(title);
    const badge = candidate.recommended ? "Recommended" : !gallery ? "" : candidate.suggested ? "Suggested"
      : candidate.selected ? "Preferred" : candidate.acceptable === false ? "Rejected" : "";
    if (badge) picture.append(node("span", "candidate-pick", badge));
    const compared = comparison.has(candidate.image);
    const action = node("button", "candidate-compare" + (compared ? " active" : ""), compared ? "Compare ●" : "Compare ○");
    action.type = "button";
    action.addEventListener("click", toggleCompare);
    line.append(action);
    const animation = candidate.animated ? ` · Animated WebP · ${candidate.frames} frames` : "";
    if (animation) {
      title.classList.add("candidate-animation");
      title.title += animation;
      title.textContent = "Animated " + typeLabel;
    }
    card.append(line, dimensions); grid.append(card);
  }
}
let candidateGallery = null;

function candidateArtButton() {
  const button = node("button", "candidate-art-open", "Candidate Art");
  button.type = "button";
  button.setAttribute("aria-haspopup", "dialog");
  button.setAttribute("aria-controls", "candidateArtDialog");
  button.onclick = openCandidateArt;
  button.disabled = !candidateArtItems().length;
  return button;
}

// Keep the original prompt positions even when some local offers are missing
// or the operator filtered the displayed sources.
function candidateArtItems(decision = activeArtworkDecision()) {
  if (state.queuedDecision && !decision) return [];
  if (decision?.kind === "musicbrainz-results") {
    if (decision.jobKind !== "comp") return (decision.assistedArtwork?.candidates || []).filter(item => item.image);
    return (decision.existingArtwork || []).filter(item => item?.image && (!item.candidateNumber || candidateVisible(item)));
  }
  if (state.editorMode !== "album" && decision?.jobKind !== "comp") return [];
  return visibleArtwork(albumReviewItems(decision)).filter(item => item.image);
}

function candidateArtOwner() {
  const decision = activeArtworkDecision();
  return JSON.stringify([state.selectionRequest, state.editorMode, state.album?.id, currentCompSelectionScope(),
    decision?.jobId, decision?.nonce, decision?.kind, state.stopGeneration]);
}

function openCandidateArt() {
  const dialog = $("candidateArtDialog");
  const items = candidateArtItems();
  if (dialog.open || !items.length || state.launchStopping) return;
  const comp = !!currentCompSelectionScope();
  const track = state.compReportVisible ? state.compTrack : state.fallbackTrack;
  const title = comp ? [compTrackTitle(track), track.artist] : [state.album?.name, state.album?.artist_name];
  $("candidateArtTarget").textContent = [...title, items.length === 1 ? "1 cover" : items.length + " covers"].filter(Boolean).join(" · ");
  const gallery = candidateGallery = {comp, owner: candidateArtOwner(), compare: new Set()};
  const tiles = $("candidateArtTiles");
  clear(tiles);
  renderArtworkTiles(tiles, items, gallery);
  dialog.showModal();
  tiles.scrollTop = 0;
  syncCandidateArt();
  tiles.querySelector(".active")?.scrollIntoView({block:"nearest"});
}

function chooseCandidateTile(gallery, index) {
  if (candidateGallery !== gallery || gallery.owner !== candidateArtOwner()) return;
  const decision = activeArtworkDecision();
  const item = candidateArtItems(decision)[index];
  if (!item || state.queuedDecisionPending || state.writePending || state.pendingCompWrite || state.launchStopping ||
      $("candidateArtTiles").children[index]?.dataset.key !== candidateSelectionKey(item)) return;
  if (decision?.kind === "musicbrainz-results" && gallery.comp) {
    const original = decision.existingArtwork.indexOf(item);
    if (original !== decision.selectedExisting) runAction(() => selectExistingMusicBrainzArtwork(original));
  } else if (!coverSelected(item, decision)) {
    // An explicit pick from assisted results uses the same transition as
    // showing those pictures in the album review. Opening the dialog never does.
    const assisted = decision?.assistedArtwork;
    if (assisted) {
      $("candidateArtDialog").close();
      assisted.showPictures();
      if (!state.candidates.includes(item)) return;
    }
    selectArtworkCandidate(item, "cover");
    if (assisted) openCandidateArt();
  }
}

function syncCandidateArt() {
  const decision = activeArtworkDecision();
  const trigger = $("candidateActions")?.querySelector(".candidate-art-open");
  if (trigger) {
    trigger.hidden = state.editorMode !== "album" && !currentCompSelectionScope();
    trigger.disabled = trigger.hidden || !candidateArtItems(decision).length || !!state.launchStopping;
  }
  const dialog = $("candidateArtDialog");
  if (!dialog?.open) return;
  const gallery = candidateGallery;
  if (!gallery || gallery.owner !== candidateArtOwner()) return dialog.close();
  const items = candidateArtItems(decision);
  const cards = $("candidateArtTiles").children;
  if (items.length !== cards.length) return dialog.close();
  const busy = !!(state.writePending || state.pendingCompWrite || state.queuedDecisionPending || state.launchStopping);
  let selected;
  for (const [index, item] of items.entries()) {
    const card = cards[index];
    if (card.dataset.key !== candidateSelectionKey(item)) return dialog.close();
    const active = decision?.kind === "musicbrainz-results"
      ? decision.existingArtwork?.[decision.selectedExisting] === item : coverSelected(item, decision);
    if (active) selected = item;
    card.classList.toggle("active", active);
    const pick = card.querySelector(".candidate-image-button");
    pick.setAttribute("aria-pressed", String(active));
    pick.disabled = busy;
    const compare = card.querySelector(".candidate-compare");
    const checked = gallery.compare.has(item.image);
    compare.setAttribute("aria-pressed", String(checked));
    compare.textContent = checked ? "Compare ●" : "Compare ○";
  }
  const preview = $("candidateArtPreview");
  const src = $("selectedFrame").querySelector("img")?.getAttribute("src");
  preview.hidden = !src;
  if (src && src !== preview.getAttribute("src")) preview.src = src;
  $("candidateArtCaption").textContent = selected
    ? [selected.title || selected.source, candidateCaption(selected).detail].filter(Boolean).join(" · ")
    : src ? "Current artwork" : "Choose a cover";
  $("candidateArtCompare").disabled = gallery.compare.size < 2;
  const skip = $("candidateArtSkip");
  skip.textContent = gallery.comp ? "Skip Track" : "Skip Album";
  skip.disabled = busy || (gallery.comp ? decision?.jobKind !== "comp" || $("skipTrack").disabled
    : $("searchButton").disabled || $("searchButton").textContent !== "SKIP ALBUM");
  $("candidateArtRevert").disabled = busy || $("revertArt").disabled;
  const write = $(gallery.comp ? "writeButton" : "embedBatchButton");
  $("candidateArtEmbed").disabled = busy || write.disabled || !editableArtworkSource();
  $("candidateArtEmbed").title = gallery.comp ? "Embed this track's artwork" : "Write the cover and stage album embedding";
}

$("candidateArtDialog").addEventListener("close", () => {
  if ($("candidateArtDialog").open) return;
  candidateGallery = null;
  clear($("candidateArtTiles"));
  $("candidateArtPreview").removeAttribute("src");
});
$("candidateArtClose").onclick = () => $("candidateArtDialog").close();
$("candidateArtCompare").onclick = () => showCandidateComparison(
  candidateArtItems().filter(item => candidateGallery.compare.has(item.image)));
$("candidateArtRevert").onclick = () => $("revertArt").click();
for (const [id, trackAction, albumAction] of [
  ["candidateArtSkip", "skipTrack", "searchButton"],
  ["candidateArtEmbed", "writeButton", "embedBatchButton"],
]) {
  $(id).onclick = () => {
    syncCandidateArt();
    if (!$("candidateArtDialog").open || $(id).disabled) return;
    const action = $(candidateGallery.comp ? trackAction : albumAction);
    $("candidateArtDialog").close();
    action.click();
  };
}

function selectCandidate(candidate, target) {
  const editing = typeof artEditor !== "undefined" && artEditor.active();
  if (editing) artEditor.beforeCandidate(target);
  state.reviewCleared = false;
  state.upscalePreview = null; state.compThumbnailPreview = null; state.pendingCompWrite = null;
  state.renderedPreview = {};
  const decision = activeArtworkDecision();
  if (decision) {
    decision.selected = candidate;
    renderCandidates(); renderPanes(); renderReview();
    setStatus(decision.alternateRelease || !candidate.queueNumber ? "Album cover selected"
      : "Queued candidate " + candidate.queueNumber + " previewed · save from Selected Artwork");
    return;
  }
  if (state.editorMode === "album") {
    if (state.fit && state.selectedCover?.image !== candidate.image) delete state.fit.album;
    state.selectedCover = candidate;
  }
  else if (target === "banner") {
    state.selectedBanner = candidate; state.radioCurrent = false; state.radioBanner = true;
    delete state.artistUpscaleSources.banner;
    artistPreviewSignature = "";
    state.fx.banner = {}; state.fit.banner = {zoom: 1, x: 0, y: 0};
  }
  else {
    state.selectedPortrait = candidate; state.radioCurrent = false; state.radioArtist = true;
    delete state.artistUpscaleSources.artist;
    artistPreviewSignature = "";
    state.fx.artist = {}; state.fit.artist = {zoom: 1, x: 0, y: 0};
  }
  if (editing) artEditor.afterCandidate(target, candidate);
  renderCandidates(); renderPanes(); renderReview(); renderEnhancementMenus();
  const role = state.editorMode === "album" && typeof displayProfiles !== "undefined" && displayProfiles.adaptive()
    ? "cover" : target === "banner" ? "banner" : "artist";
  setStatus(candidateCaption(candidate).description + " selected for " + role + " preview");
}

function selectArtworkCandidate(candidate, target) {
  const decision = candidate.uploaded ? activeArtworkDecision() : null;
  if (!decision) return selectCandidate(candidate, target);
  state.reviewCleared = false;
  state.upscalePreview = null; state.compThumbnailPreview = null; state.pendingCompWrite = null;
  state.renderedPreview = {};
  decision.selected = candidate;
  renderCandidates(); renderPanes(); renderReview();
  setStatus("Uploaded cover selected · ready to embed");
}

function packageFrame(frame, banner, portrait) {
  clear(frame);
  if (!banner && !portrait) { frame.append(node("span", "empty-image", "No current artist package")); return; }
  if (banner) frame.append(criticalImage(banner, "package-banner", "Artist banner"));
  if (portrait) frame.append(criticalImage(portrait, "package-portrait", "Artist portrait"));
}
function paneImage(frame, src, label, portrait = false) {
  clear(frame);
  if (!src) { frame.append(node("span", "empty-image", label)); return; }
  if (portrait) { const mask = node("span", "portrait-viewport"); mask.append(criticalImage(src, "portrait-preview", label)); frame.append(mask); }
  else frame.append(criticalImage(src, "", label));
}
function renderSelectedArtworkMetadata({source, type, dimensions, fileSize, prepared, preview, existing, candidate, originSource, metric, packageParts, previewType}) {
  const host = $("artMetadata"); clear(host);
  const cell = (text, className = "", id = "") => {
    const value = node("div", className, text);
    if (id) value.id = id;
    host.append(value);
  };
  if (packageParts?.length) {
    host.classList.add("comparison");
    for (const heading of ["Source", "Type", "Dimensions", "File Size"]) cell(heading, "meta-heading");
    for (const [label, part] of packageParts) {
      cell(part?.source || source);
      cell(label);
      cell(part?.width && part?.height ? `${part.width} × ${part.height}` : "—", "", `selected${label}Dimensions`);
      cell(part?.bytes ? size(part.bytes) : "—");
    }
    return;
  }
  if (!prepared || !preview) {
    host.classList.remove("comparison");
    for (const [label, value, id] of [
      ["Source", source, "selectedSource"], ["Type", type, "selectedType"],
      ["Dimensions", dimensions, "selectedDimensions"], ["File Size", fileSize, "selectedSize"],
    ]) {
      const metricClass = ["Dimensions", "File Size"].includes(label) ? artworkRangeClass(metric) : "";
      const wrapper = node("div"); wrapper.append(node("small", "", label), node("span", metricClass, value));
      wrapper.lastChild.id = id; host.append(wrapper);
    }
    return;
  }
  host.classList.add("comparison");
  // Match the Windows Selected Artwork comparison: the prepared thumbnail is
  // an in-memory "After" estimate for the same track(s), while Source reports
  // the full-resolution enhancement from which it was prepared.
  const rows = [
    ["Before", "Track(s) (1)", existing?.width && existing?.height ? `${existing.width} × ${existing.height}` : "No embedded art", existing?.bytes ? size(existing.bytes) : "0 B", "meta-before"],
    ["After", "Embedded Thumb", `${prepared.width} × ${prepared.height}`, `~${size(prepared.bytes)}`, "meta-after"],
    ["Source", "Type", "Dimensions", "File Size", "meta-heading"],
    [originSource || "Enhancement", previewType || "Upscale Preview",
      preview.width && preview.height ? `${preview.width} × ${preview.height}` : "—", size(preview.bytes), "meta-origin"],
  ];
  rows.forEach(([stage, rowType, rowDimensions, rowSize, className]) => {
    cell(stage, className, className === "meta-origin" ? "selectedSource" : "");
    cell(rowType, className, stage === "After" ? "selectedType" : "");
    cell(rowDimensions, className, stage === "After" ? "selectedDimensions" : "");
    cell(rowSize, className, stage === "After" ? "selectedSize" : "");
  });
}
function renderPanes() {
  const decision = activeArtworkDecision();
  const isComp = decision?.jobKind === "comp" || state.editorMode === "fallback"
    || state.editorMode === "artist" && state.compReportVisible;
  const isAlbum = state.editorMode === "album" || state.editorMode === "fallback" || isComp;
  $("paneGrid").classList.toggle("album-layout", isAlbum);
  $("albumEnhancePane").hidden = !isAlbum;
  $("enhanceTab").textContent = isComp ? "COMP Track Enhancements" : isAlbum ? "Album Art Enhancements" : "Artists Art Enhancements";
  if (isAlbum) {
    $("albumPaneHeading").textContent = isComp ? "COMP TRACK PREVIEW" : "ALBUM COVER PREVIEW";
    const compTrackImage = state.editorMode === "fallback"
      ? (state.fallbackPreviewMode ? state.fallbackTrack?.image : "")
      : (state.compPreviewMode ? state.compTrack?.image : "");
    const source = isComp ? activeCompPrepared()?.image || state.renderedPreview.comp?.image || state.upscalePreview?.image
      || musicBrainzArtworkSource(musicBrainzPreviewOption(decision)) || musicBrainzExistingPreview(decision)?.image || decision?.selected?.image || compTrackImage
      : state.renderedPreview.album?.image || state.upscalePreview?.image || currentAlbumAnimation()?.image || editableArtworkSource();
    paneImage($("albumPane"), isComp ? imageSource(source, true) : source, isComp || state.editorMode === "fallback" ? "Choose a COMP track to preview its embedded image" : "Choose a cover candidate");
  }
  else {
    packageFrame($("currentPackage"), state.selectedBanner?.image || state.artist?.banner,
      state.selectedPortrait?.image || state.artist?.portrait);
    paneImage($("artistPane"), state.renderedPreview.artist?.image || state.selectedPortrait?.image || state.artist?.portrait, "Choose a blue artist candidate", true);
    paneImage($("bannerPane"), state.renderedPreview.banner?.image || state.selectedBanner?.image || state.artist?.banner, "Choose a pink banner candidate");
    $("currentRadio").classList.toggle("active", state.radioCurrent);
    $("artistRadio").classList.toggle("active", state.radioArtist);
    $("bannerRadio").classList.toggle("active", state.radioBanner);
  }
}
function selectedImage() {
  const frame = $("selectedFrame");
  // A status update or another render of the same edit should leave
  // the decoded image mounted, including Safari's still-image URL.
  let squareVisible = false;
  function showSquare(src, alt) {
    const current = frame.firstElementChild;
    squareVisible = true;
    if (current?.className === "selected-image" && current.getAttribute("src") === imageSource(src)) {
      current.alt = alt;
      return;
    }
    const img = criticalImage(src, "selected-image", alt);
    frame.replaceChildren(img);
    return img;
  }
  let candidate = null, url = null, type = "Current artwork", source = "Local", quality = "Current";
  let packageParts = null;
  let upscale = artistArtworkSelection() ? null : state.upscalePreview;
  const preparedComp = activeCompPrepared();
  const decision = activeArtworkDecision();
  const queuedComp = decision?.jobKind === "comp";
  const square = queuedComp || state.editorMode === "album" || state.editorMode === "fallback" || state.compReportVisible;
  if (!square) clear(frame);
  function releaseArtwork(option) {
    return {
      image: musicBrainzArtworkSource(option), source: "MusicBrainz / Cover Art Archive", name: option.title || "MusicBrainz release",
      width: Number(option.artwork_preview_width || 0), height: Number(option.artwork_preview_height || 0),
      bytes: Number(option.artwork_preview_bytes || 0),
    };
  }
  let releaseCover = null;
  if (preparedComp) {
    // Keep the release source visible alongside its prepared thumbnail.
    const original = !upscale && !decision?.selected?.uploaded && musicBrainzPreviewOption(decision);
    if (original) releaseCover = releaseArtwork(original);
    candidate = preparedComp;
    url = preparedComp.image;
    type = "Embedded Thumb";
    source = state.pendingCompWrite ? "Verified COMP write pending refresh" : "Prepared COMP thumbnail";
    quality = state.pendingCompWrite ? "Embedding…" : "Thumb Ready";
    if (url) showSquare(imageSource(url, true), "Prepared COMP thumbnail");
  } else if (musicBrainzPreviewOption(decision) && !decision.selected?.uploaded) {
    const option = musicBrainzPreviewOption(decision);
    candidate = releaseArtwork(option);
    if (upscale?.sourceImage && upscale.sourceImage !== candidate.image) upscale = null;
    url = ($("artFit") && candidate.image === editableArtworkSource() && state.renderedPreview[activeFxTarget()]?.image)
      || upscale?.image || candidate.image || "";
    type = "MusicBrainz Release Cover"; source = "MusicBrainz / Cover Art Archive";
    quality = upscale ? "Upscale Preview" : "Release Preview";
    if (url) {
      const preview = showSquare(imageSource(url, queuedComp), candidateCaption(candidate).description);
      if (!upscale) preview?.addEventListener("load", () => {
        if (!preview.naturalWidth || !preview.naturalHeight) return;
        const measured = `${preview.naturalWidth} × ${preview.naturalHeight}`;
        if (option.resolution === measured || musicBrainzPreviewOption() !== option) return;
        option.resolution = measured;
        renderReview();
      }, {once: true});
      preview?.addEventListener("error", () => preview.remove(), {once: true});
    } else {
      frame.replaceChildren(node("p", "empty-copy", option.artwork_preview_loading
        ? "Loading MusicBrainz release artwork…"
        : option.artwork_preview_error || "MusicBrainz artwork unavailable for this release"));
      squareVisible = true;
    }
  } else if (musicBrainzExistingCandidate(decision)) {
    candidate = musicBrainzExistingCandidate(decision);
    if (upscale?.sourceImage && upscale.sourceImage !== candidate.image) upscale = null;
    url = ($("artFit") && candidate.image === editableArtworkSource() && state.renderedPreview[activeFxTarget()]?.image)
      || upscale?.image || candidate.image;
    type = candidate.candidateNumber ? "Candidate cover" :
      candidate.source === "Embedded matching track" ? "Existing Embedded Cover" : "Existing Album Cover";
    source = candidate.source; quality = upscale ? "Upscale Preview" : candidate.candidateNumber ? "Candidate" : "SELECT EXISTING";
    if (url) showSquare(imageSource(url, queuedComp), candidateCaption(candidate).description);
  } else if (decision?.selected || (typeof uploadedCompArtwork === "function" && uploadedCompArtwork())) {
    candidate = decision?.selected || uploadedCompArtwork();
    const compCandidate = !decision || decision.jobKind === "comp";
    url = state.renderedPreview[compCandidate ? "comp" : "album"]?.image || state.upscalePreview?.image || candidate.image;
    type = compCandidate ? "COMP Track Candidate" : "Queued Cover Candidate"; source = state.upscalePreview ? "Upscale preview" : candidate.source || "Queued review"; quality = state.upscalePreview ? "Upscale Preview" : "Preview";
    if (url) showSquare(imageSource(url, compCandidate), candidateCaption(candidate).description);
  } else if (state.editorMode === "album" && !state.reviewCleared) {
    const animation = currentAlbumAnimation();
    candidate = state.selectedCover;
    url = state.renderedPreview.album?.image || state.upscalePreview?.image || candidate?.image || animation?.image || state.album?.cover;
    type = candidate ? "Front Cover" : animation ? "Animated WebP preview" : "Current Cover";
    source = state.upscalePreview ? "Upscale preview" : candidate?.source || (url ? "Local" : "—");
    quality = state.upscalePreview ? "Upscale Preview" : candidate ? "Preview" : "Current";
    if (url) showSquare(url, state.album?.name + " cover");
  } else if (state.editorMode === "fallback") {
    url = state.renderedPreview.comp?.image || state.upscalePreview?.image
      || (state.fallbackPreviewMode ? state.fallbackTrack?.image : "");
    type = state.fallbackTrack ? "COMP Track" : "Current Cover";
    source = state.upscalePreview ? "Upscale preview" : state.fallbackPreviewMode && state.fallbackTrack ? "Embedded track" : "Choose MusicBrainz artwork";
    quality = state.upscalePreview ? "Upscale Preview" : state.fallbackPreviewMode ? "Current" : "Review";
    if (url) showSquare(imageSource(url, true), state.fallbackTrack?.file + " embedded artwork");
  } else if (!queuedComp && state.editorMode === "artist" && state.compReportVisible && state.compPreviewMode && state.compTrack) {
    url = state.renderedPreview.comp?.image || state.upscalePreview?.image || state.compTrack.image;
    type = "COMP Track"; source = state.upscalePreview ? "Upscale preview" : "Embedded track";
    quality = state.upscalePreview ? "Upscale Preview" : "Existing";
    if (url) showSquare(imageSource(url, true), state.compTrack.file + " embedded artwork");
  } else if (queuedComp) {
    type = "COMP Track"; source = "Loading selected track"; quality = "Loading";
  } else if ((state.workspace === "enhance" && state.radioCurrent) || (!state.radioCurrent && state.radioArtist && state.radioBanner)) {
    const bannerPreview = state.renderedPreview.banner || state.selectedBanner;
    const portraitPreview = state.renderedPreview.artist || state.selectedPortrait;
    const banner = bannerPreview?.image || state.artist?.banner;
    const portrait = portraitPreview?.image || state.artist?.portrait;
    packageParts = [];
    if (portrait) packageParts.push(["Portrait", portraitPreview || state.artist?.portrait_meta]);
    if (banner) packageParts.push(["Banner", bannerPreview || state.artist?.banner_meta]);
    const packageView = node("div", "selected-package");
    if (banner) packageView.append(criticalImage(banner, "banner-art", "Artist banner"));
    if (portrait) { const mask = node("span", "portrait-viewport"); mask.append(criticalImage(portrait, "portrait-art", "Artist portrait")); packageView.append(mask); }
    if (banner || portrait) frame.append(packageView);
    type = "Artist package"; source = state.radioCurrent ? "Current local art" : "Candidate preview"; quality = state.radioCurrent ? "Current" : "Preview";
  } else {
    const bannerOnly = state.radioBanner && !state.radioArtist;
    candidate = bannerOnly ? state.selectedBanner : state.selectedPortrait;
    url = (bannerOnly ? state.renderedPreview.banner?.image : state.renderedPreview.artist?.image)
      || candidate?.image || (bannerOnly ? state.artist?.banner : state.artist?.portrait);
    type = bannerOnly ? "Artist Banner" : "Artist Image"; source = candidate?.source || (url ? "Local" : "—"); quality = candidate ? "Preview" : "Current";
    if (url && bannerOnly) frame.append(criticalImage(url, "selected-image", type));
    else if (url) { const mask = node("span", "portrait-viewport"); mask.append(criticalImage(url, "selected-image portrait", type)); frame.append(mask); }
  }
  if (square && !squareVisible) clear(frame);
  // The current Track is evidence, never a submitted choice.
  if (!frame.childElementCount && typeof displayProfiles !== "undefined" && displayProfiles.adaptive()
      && (state.editorMode === "fallback" || state.compReportVisible)) {
    const track = state.compReportVisible ? state.compTrack : state.fallbackTrack;
    if (track?.image) frame.append(criticalImage(imageSource(track.image, true), "selected-image", "Current Track artwork"));
  }
  if (!frame.childElementCount && state.editorMode !== "fallback" && !(state.compReportVisible && state.compTrack))
    frame.append(image("/assets/set-your-imagination-tv.jpg", "", "Set your imagination now"));
  const existing = state.editorMode === "album" ? currentAlbumAnimation() || state.album?.cover_meta
    : state.editorMode === "fallback" ? (state.fallbackPreviewMode ? state.fallbackTrack : null)
    : state.editorMode === "artist" && state.compReportVisible && state.compPreviewMode && state.compTrack ? state.compTrack
    : state.radioBanner && !state.radioArtist ? state.artist?.banner_meta : state.artist?.portrait_meta;
  const rendered = decision?.kind === "musicbrainz-results" ? null
    : decision?.jobKind === "comp" || state.editorMode === "fallback"
    || state.editorMode === "artist" && state.compReportVisible ? state.renderedPreview.comp
    : state.editorMode === "album" ? state.renderedPreview.album
    : state.radioBanner && !state.radioArtist ? state.renderedPreview.banner : state.renderedPreview.artist;
  const metadata = preparedComp || rendered || upscale || candidate || existing;
  if ($("review")?.dataset) {
    const range = !packageParts && metadata?.width && metadata.height ? candidateRange(metadata) : "";
    $("review").dataset.quality = [quality, range].filter(Boolean).join(" · ");
  }
  renderSelectedArtworkMetadata({
    source, type,
    dimensions: metadata ? metadata.width + " × " + metadata.height : "—",
    fileSize: metadata ? size(metadata.bytes) : "—",
    prepared: preparedComp, preview: upscale || releaseCover, existing,
    previewType: releaseCover ? "Release Cover" : "Upscale Preview",
    candidate: preparedComp ? decision?.selected : candidate,
    originSource: upscale ? "Enhancement" : releaseCover?.source || decision?.selected?.source || (existing?.image ? "Embedded track" : source),
    metric: metadata, packageParts,
  });
  applyDatabaseMonitor(state.databaseMonitor);
  $("review").classList.toggle("comp-thumbnail-ready", !!preparedComp && !state.pendingCompWrite);
  renderEmbeddedDetails();
  applyPreviewEffects();
}
function renderEmbeddedDetails() {
  const extra = $("reviewExtra"); clear(extra); extra.classList.remove("embedded-metadata-row");
  const ribbon = $("embeddedRibbon");
  if (state.editorMode === "fallback") {
    if (state.fallbackTrack) extra.append(node("span", "", state.fallbackTrack.file), node("span", "", compTrackStatusLabel(state.fallbackTrack)));
    else extra.append(node("span", "", "Track(s) " + state.fallbackTracks.length), node("span", "", "Embedded Track(s) " + state.fallbackTracks.filter(item => item.completed).length));
    ribbon.hidden = true;
  } else if (state.editorMode === "artist" && state.compReportVisible && state.compTrack) {
    extra.append(node("span", "", state.compTrack.file), node("span", "", compTrackStatusLabel(state.compTrack)));
    ribbon.hidden = true;
  } else if (state.editorMode === "album" && state.album) {
    if (state.album.embedded_meta === null) {
      ribbon.hidden = true;
      extra.append(node("span", "", state.album.readbackError || "Checking embedded artwork…"));
      return;
    }
    const embedded = state.album.embedded_meta || {};
    const trackCount = Number(embedded.track_count ?? state.album.tracks ?? 0);
    const embeddedCount = Number(embedded.embedded_count ?? state.album.embedded ?? 0);
    const resolution = String(embedded.resolution || (embeddedCount ? "Varying Size" : "No embedded art"));
    const resolutionClass = embeddedResolutionStatusClass(embedded, embeddedCount, resolution);
    extra.classList.add("embedded-metadata-row");
    extra.append(
      node("span", "", "Track(s) (" + trackCount + ")"),
      node("span", "", "Embedded Track(s)"),
      node("span", resolutionClass, resolution),
      node("span", "", embeddedCount ? size(Number(embedded.bytes || 0)) : "0 B"),
    );
    ribbon.hidden = !embeddedCount;
    ribbon.textContent = embeddedCount
      ? "Embedded Art (now): " + embedded.current_width + " × " + embedded.current_height + " · " + size(Number(embedded.current_bytes || 0)) + (embedded.varying ? " · Varying Size" : "")
      : "";
  } else ribbon.hidden = true;
}
function embeddedResolutionStatusClass(embedded, embeddedCount, resolution) {
  // Match strict physical validation: oversized and non-square embedded art
  // need the same attention treatment as missing or undersized thumbnails.
  // Preserve compatibility with an older response carrying only below_preference.
  const attention = embedded.outside_preference ?? embedded.below_preference;
  return !embeddedCount || attention ? "metric-below-minimum"
    : resolution === "Varying Size" ? "metric-in-process" : "metric-ideal";
}
function renderReview() {
  const artistEntry = state.editorMode === "artist" && state.workspace !== "enhance" && !state.compReportVisible && !state.selectedPortrait && !state.selectedBanner;
  const packageReady = state.editorMode === "artist" && state.workspace === "enhance" && state.radioArtist && state.radioBanner;
  if (!packageReady && !(typeof artEditor !== "undefined" && artEditor.active())) state.themedPackaging = false;
  $("themedPackaging").disabled = !packageReady;
  $("themedPackaging").hidden = !packageReady;
  $("themedPackaging").classList.toggle("active", state.themedPackaging);
  $("themedPackaging").setAttribute("aria-pressed", String(state.themedPackaging));
  $("writeButton").textContent = artistEntry ? "Artist Art" : state.editorMode === "artist" && state.compReportVisible && state.compTrack ? "EMBED Comp"
    : state.editorMode === "artist" ? "WRITE Artist Art" : state.editorMode === "fallback" ? "EMBED Comp" : "WRITE Cover";
  $("writeButton").disabled = !(artistEntry && state.artist);
  $("upscaleButton").disabled = !editableArtworkSource();
  $("embedBatchButton").disabled = !(state.editorMode === "album" && state.album && (state.selectedCover?.image || state.album.cover));
  // Selected Artwork already makes write state clear through its buttons,
  // metadata, embedded ribbon, and the separate red override notice.
  $("writeNotice").hidden = true;
  $("writeNotice").textContent = "";
  const compTrack = state.editorMode === "artist" && state.compReportVisible && state.compTrack
    ? state.compTrack
    : state.editorMode === "fallback" && state.fallbackTrack
      ? state.fallbackTrack : null;
  $("reviewChoice").hidden = state.editorMode !== "artist" || !(state.selectedPortrait || state.selectedBanner);
  $("useArtist").classList.toggle("active", !state.radioBanner || state.radioArtist);
  $("useBanner").classList.toggle("active", state.radioBanner);
  selectedImage();
  renderEnhancementMenus();
}
const FILTER_ROWS = ["Clarity", "Vivid Color", "Warm/Cool Color", "Low/Dark Light",
  "Soft/Sharper", "High/Low Contrast", "Portrait Mode", "Blur Background"];
const DETAIL_ROWS = ENHANCEMENT_VALUE_FIELDS.map(([label]) => label);
const ART_SLIDERS = [
  ...FILTER_ROWS.map(label => [label, null, 0, -100, 100, ""]),
  ...ENHANCEMENT_VALUE_FIELDS,
];
function effectBounds(label) {
  const field = ART_SLIDERS.find(([key]) => key === label);
  return field ? [field[3], field[4]] : [-100, 100];
}
function activePresetIndex() {
  return state.graphicalEnhancement.adjustment_presets.findIndex(preset => preset.saved && preset.active);
}
function chooseArtworkPreset(index) {
  const slots = state.graphicalEnhancement.adjustment_presets;
  const setActive = choice => slots.forEach((slot, i) => { slot.active = i === choice; });
  setActive(index);
  // A fresh installation can have only the built-in Default, with no saved slots.
  if (!index && !slots.slice(1).some(slot => slot.saved)) return;
  // Keep rapid choices ordered. A late response must not replace a newer choice
  // or an editor that has already reloaded its settings.
  const preset = structuredClone(slots[index]);
  const save = artworkPresetSave.then(async () => {
    const result = await post("/api/settings/artwork-preset", {index, preset}, {keepalive: true});
    if (result.active !== index) throw new Error("Preset selection was not confirmed");
    if (slots === state.graphicalEnhancement.adjustment_presets) savedArtworkPreset = index;
  }).catch(error => {
    if (save !== artworkPresetSave || slots !== state.graphicalEnhancement.adjustment_presets) return;
    setActive(savedArtworkPreset);
    renderReview();
    setStatus("Could not save the artwork preset · " + error.message, "error");
  });
  artworkPresetSave = save;
}
function editorEffects(kind) {
  const fx = state.fx[kind] || {};
  if (Object.keys(fx).length) return fx;
  const index = activePresetIndex();
  const upscale = kind === "comp" || kind === "album" ? state.upscalePreview : state.artistUpscaleSources?.[kind];
  return index > 0 || (index === 0 && upscale)
    ? presetEffects(state.graphicalEnhancement.adjustment_presets[index]) : fx;
}
function artworkAdjustments(kind, upscale = false) {
  const fx = state.fx[kind] || {};
  if (Object.keys(fx).length || activePresetIndex() <= 0) return fx;
  // A saved picture is already processed. Only apply the custom baseline to
  // a new selection or an intentional edit, never just by opening the file.
  if (upscale) return editorEffects(kind);
  if (kind === "album" || kind === "comp") {
    const original = kind === "album" ? state.album?.cover
      : (state.editorMode === "fallback" ? state.fallbackTrack : state.compTrack)?.image;
    const source = editableArtworkSource();
    return source && source !== original ? editorEffects(kind) : fx;
  }
  const selected = kind === "artist" ? state.selectedPortrait : state.selectedBanner;
  const original = kind === "artist" ? state.artist?.portrait : state.artist?.banner;
  return selected?.image && selected.image !== original ? editorEffects(kind) : fx;
}
function setEffect(kind, name, value) {
  // Manual changes belong to this image, never to the saved preset.
  const fx = state.fx[kind] = editorEffects(kind);
  if (value) fx[name] = value;
  else delete fx[name];
  if (activePresetIndex() >= 0 || Object.keys(fx).some(key => !key.startsWith("_") && fx[key])) fx._profile = true;
  else state.fx[kind] = {};
}
function presetEffects(preset) {
  const fx = {_profile: true, _tint: preset.tint_color || "#FFB36B"};
  for (const label of FILTER_ROWS) fx[label] = preset.filters?.[label] || 0;
  DETAIL_ROWS.forEach((label, i) => { fx[label] = preset.values[i] || 0; });
  return fx;
}
function artworkPresetPicker(kinds, redraw) {
  const bar = node("div", "art-presets");
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", "Artwork presets");
  state.graphicalEnhancement.adjustment_presets.forEach((preset, index) => {
    if (!preset.saved) return;
    const button = node("button", "operation-button", preset.name);
    button.type = "button";
    button.title = index ? "Custom " + "ABCD"[index - 1] + " · " + preset.name : preset.name;
    button.dataset.preset = index;
    button.addEventListener("click", () => {
      chooseArtworkPreset(index);
      if (kinds.includes("comp")) invalidateCompThumbnail();
      for (const kind of kinds) state.fx[kind] = presetEffects(preset);
      redraw();
      applyPreviewEffects();
    });
    bar.append(button);
  });
  markArtworkPreset(bar);
  return bar;
}
function markArtworkPreset(bar) {
  if (!bar) return;
  const selected = activePresetIndex();
  for (const button of bar.querySelectorAll("[data-preset]"))
    button.setAttribute("aria-pressed", String(Number(button.dataset.preset) === selected));
}
function effectFilter(values = {}) {
  const v = name => Number(values[name] || 0);
  const brightness = Math.max(0.35, 1 + (v("Low/Dark Light") + v("Exposure") + v("Brightness") + v("Default") * .4 + v("Gamma") * .35) / 220);
  const contrast = Math.max(.35, 1 + (v("Clarity") + v("High/Low Contrast") + v("Picture") * .4 + v("Custom A") * .3) / 190);
  const saturation = Math.max(0, 1 + (v("Vivid Color") + v("Portrait Mode") * .25 + v("Custom B") * .4) / 120);
  const hue = v("Hue") * 1.8 + v("Warm/Cool Color") * .2;
  const sepia = Math.max(0, Math.min(.8, Math.abs(v("Tint")) / 140 + Math.max(0, v("Warm/Cool Color")) / 450));
  const blur = Math.max(0, (v("Blur Background") + Math.max(0, -v("Soft/Sharper"))) / 32);
  return `brightness(${brightness}) contrast(${contrast}) saturate(${saturation}) hue-rotate(${hue}deg) sepia(${sepia}) blur(${blur}px)`;
}
function transformFor(target) {
  const fit = state.fit[target]?.owner ? artEditor.placement(target) : state.fit[target];
  return fit ? `translate(${fit.x}%, ${fit.y}%) scale(${fit.crop ? artEditor.outputFit(fit).zoom : fit.zoom})` : "";
}
function fitZoom(value) {
  const position = Number(value);
  return position < 0 ? 1 + position / 200 : 1 + position * .07;
}
function fitSlider(zoom) {
  return Math.round(zoom < 1 ? (zoom - 1) * 200 : (zoom - 1) / .07);
}
function styleImage(element, target, additional = null) {
  if (!element) return;
  element.style.filter = effectFilter(state.fx[target]) + (additional ? " " + effectFilter(state.fx[additional]) : "");
  element.style.transform = transformFor(target);
}
function applyPreviewEffects() {
  styleImage($("artistPane").querySelector("img"), "artist");
  styleImage($("bannerPane").querySelector("img"), "banner");
  styleImage($("albumPane").querySelector("img"), "album");
  const frame = $("selectedFrame");
  if (state.editorMode === "artist" && state.compReportVisible || state.editorMode === "fallback" && $("artFit"))
    styleImage(frame.querySelector(".selected-image"), "comp");
  else if (state.editorMode === "album") styleImage(frame.querySelector(".selected-image"), "album");
  else if (state.radioCurrent) {
    for (const element of frame.querySelectorAll(".selected-package img")) styleImage(element, "current");
  } else if (state.radioArtist && state.radioBanner) {
    styleImage(frame.querySelector(".banner-art"), "banner", state.themedPackaging ? "package" : null);
    styleImage(frame.querySelector(".portrait-art"), "artist", state.themedPackaging ? "package" : null);
  } else styleImage(frame.querySelector(".selected-image"), state.radioBanner ? "banner" : "artist");
}
function defaultResetButton(action) {
  const button = node("button", "default-reset-glyph", "↺");
  button.type = "button";
  button.title = "Reset Default values to default";
  button.setAttribute("aria-label", button.title);
  button.addEventListener("click", action);
  return button;
}
function startArtistFitAdjustment(target) {
  if (target === "banner" && state.themedPackaging && !artistFitEdited(state.fit.banner))
    state.fit.banner.fromTheme = true;
}
function sliderRow(host, label, target, field, minimum = -100, maximum = 100, initial = 0) {
  const defaultRow = label === "Default" && field === "fx" && state.editorMode === "artist" && !state.compReportVisible;
  const row = node(defaultRow ? "div" : "label", "adjustment-row");
  const top = node("span", "adjustment-label"), name = node("span", "adjustment-name");
  name.append(node("strong", "", label));
  if (defaultRow) name.append(defaultResetButton(() => runAction(() => openSettings(true))));
  top.append(name, node("span", "adjustment-value", ""));
  const range = node("input"); range.type = "range"; range.min = String(minimum); range.max = String(maximum); range.value = String(field === "fit" ? fitSlider(state.fit[target]?.zoom || 1) : editorEffects(target)[label] ?? initial);
  range.disabled = !target;
  if (defaultRow) range.setAttribute("aria-label", label);
  const value = top.querySelector(".adjustment-value");
  const updateLabel = () => { value.textContent = field === "fit" ? fitZoom(range.value).toFixed(2) + "×" : (Number(range.value) > 0 ? "+" : "") + range.value; };
  updateLabel();
  range.addEventListener("input", () => {
    if (!target) return;
    if (target === "comp") invalidateCompThumbnail();
    if (field === "fit") {
      startArtistFitAdjustment(target);
      state.fit[target].zoom = fitZoom(range.value);
    } else {
      setEffect(target, label, Number(range.value));
    }
    updateLabel(); applyPreviewEffects();
  });
  function resetValue() { range.value = String(initial); range.dispatchEvent(new Event("input")); }
  range.addEventListener("dblclick", resetValue);
  const reset = node("button", "touch-action", "Reset");
  reset.type = "button";
  reset.disabled = !target;
  reset.setAttribute("aria-label", "Reset " + label);
  reset.addEventListener("click", resetValue);
  top.append(reset);
  row.append(top, range); host.append(row);
}
function renderEnhancementMenus() {
  const target = activeFxTarget();
  const filters = $("filtersGroup"), detail = $("detailedGroup"), fitment = $("fitmentGroup");
  clear(filters); clear(detail); clear(fitment);
  if (!target) {
    for (const host of [filters, detail, fitment]) host.append(node("p", "menu-note", "Select one pane radio, or enable Themed Packaging for both."));
    if (state.editorMode === "artist" && !state.compReportVisible) sliderRow(filters, "Default", null, "fx");
    return;
  }
  filters.append(artworkPresetPicker([target], renderEnhancementMenus));
  for (const label of FILTER_ROWS) sliderRow(filters, label, target, "fx", ...effectBounds(label));
  for (const label of DETAIL_ROWS) sliderRow(detail, label, target, "fx", ...effectBounds(label));
  if (target === "comp") { fitment.append(node("p", "menu-note", "COMP artwork is centered and prepared at the configured embedded-track size when EMBED Comp is pressed.")); return; }
  if (state.editorMode !== "artist") { fitment.append(node("p", "menu-note", "Artist and banner fitment is available in Artist Art.")); return; }
  const targets = target === "package" ? ["artist", "banner"] : target === "artist" || target === "banner" ? [target] : [];
  if (!targets.length) { fitment.append(node("p", "menu-note", "Select Artist Image or Artist Banner to adjust fitment.")); return; }
  fitment.append(node("p", "menu-note pointer-note", "Wheel over the preview to zoom; drag the image to position."));
  for (const component of targets) {
    const name = component === "artist" ? "Artist" : "Banner";
    sliderRow(fitment, name, component, "fit", -100, 100, 0);
    const controls = node("div", "touch-action position-controls");
    controls.setAttribute("role", "group");
    controls.setAttribute("aria-label", "Position " + name);
    for (const [text, axis, step] of [["Left", "x", -2], ["Right", "x", 2], ["Up", "y", -2], ["Down", "y", 2]]) {
      const button = node("button", "minor-button", text);
      button.type = "button";
      button.addEventListener("click", () => {
        startArtistFitAdjustment(component);
        const fit = state.fit[component];
        fit[axis] = clamp(fit[axis] + step, -100, 100);
        applyPreviewEffects();
      });
      controls.append(button);
    }
    fitment.append(controls);
  }
  const reset = node("button", "minor-button", "Reset fitment"); reset.type = "button"; reset.addEventListener("click", () => { for (const component of targets) state.fit[component] = {zoom: 1, x: 0, y: 0}; renderEnhancementMenus(); applyPreviewEffects(); }); fitment.append(reset);
}
function renderWorkspace() {
  const surfaces = state.editorMode === "album" && state.libraryMode === "artists"
    ? ["findView"] : SCROLL_SURFACES;
  surfaces.forEach(rememberScroll);
  $("unknownArtist").hidden = state.editorMode !== "artist" || !state.artist;
  for (const name of ["find", "enhance"]) {
    $(name + "Tab").classList.toggle("active", state.workspace === name);
    $(name + "View").hidden = state.workspace !== name;
  }
  const decision = activeArtworkDecision();
  const musicBrainz = state.workspace === "find" && decision?.kind === "musicbrainz-results";
  $("candidateDock").hidden = musicBrainz;
  $("review").hidden = false;
  document.querySelector(".workspace").classList.toggle("musicbrainz-active", musicBrainz);
  $("overviewSection").hidden = musicBrainz;
  $("musicbrainzReview").hidden = !musicBrainz;
  if (musicBrainz) renderMusicBrainzWorkspace();
  renderPanes(); renderReview();
  requestAnimationFrame(() => { fitReviewToViewport(); updateBiographyToggle(); });
  restoreScroll(surfaces);
}
function refreshAlbumRows(albumId) {
  if (!state.artist || state.libraryMode !== "artists" || state.libraryLoading ||
      $("albumSearch").value.trim() || state.mediaExcludedStates.size ||
      !libraryArtistRow(state.artist.id)) return renderLibrary();
  const list = $("artistList");
  const artist = state.artist;
  const album = artist.albums.find(a => a.id === albumId);
  const row = album && list.querySelector('.album-child[data-album-id="' + CSS.escape(String(albumId)) + '"]');
  if (!row) {
    // A collapsed or virtualized list has no child node to patch.
    refreshLibraryArtistRow(artist.id);
    return;
  }
  refreshLibraryArtistRow(artist.id);
  const thumb = row.querySelector(".library-thumb");
  const next = albumArtworkNode(album, "library-thumb", "", "library-thumb", false, thumb);
  if (next !== thumb) thumb?.replaceWith(next);
  applyAlbumFileListName(row, album, artist);
  for (const orbit of list.querySelectorAll(".library-row > .status-orbit")) {
    const owner = orbit.parentNode.dataset;
    const selected = state.mediaSelected.has(owner.albumId || owner.artistId);
    orbit.classList.toggle("selected", selected);
    const marker = selected ? "●" : "○";
    if (orbit.textContent !== marker) orbit.textContent = marker;
  }
}
function renderAlbumSelection() {
  // The Artist grid is off-screen. Returning to the overview projects
  // the latest evidence. No transient Artist screen or scroll restoration.
  refreshAlbumRows(state.album.id);
  renderSources(); renderCandidates(); renderWorkspace();
}
function measureAlbumPaint(request, start) {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (request !== state.selectionRequest || document.hidden) return;
    const elapsed = Math.round(performance.now() - start);
    responsiveness.record("album_frame", elapsed);
  }));
}
function renderAll() {
  renderLibrary(); renderHero(); renderSources(); renderCandidates(); renderWorkspace();
}

function scheduleArtistProjectionRefresh(query, request, announce = true) {
  const attempt = ++state.artistProjectionRetry;
  const delay = Math.min(15000, 1000 * (2 ** Math.min(attempt, 4)));
  window.setTimeout(async () => {
    if (request !== state.listRequest || state.libraryMode !== "artists" || state.artistQuery !== String(query || "")) return;
    try {
      const refreshed = await coalescedLibraryApi(artistLibraryPath(query));
      if (request !== state.listRequest || state.libraryMode !== "artists" || state.artistQuery !== String(query || "")) return;
      if (refreshed.projection_pending === true) {
        scheduleArtistProjectionRefresh(query, request, announce);
        return;
      }
      state.artists = preserveArtistArtEvidence(refreshed.artists);
      state.artistTotal = refreshed.artist_total;
      state.libraryLoading = false;
      state.libraryReady = true;
      renderLibrary();
      if (!state.artist && state.artists.length) await chooseArtist(state.artists[0].id, false, announce);
      if (state.artists.some(item => item.projection_pending === true)) scheduleArtistProjectionRefresh(query, request, announce);
      else state.artistProjectionRetry = 0;
    } catch {
      if (request === state.listRequest && state.libraryMode === "artists") scheduleArtistProjectionRefresh(query, request, announce);
    }
  }, delay);
}
const LIBRARY_SEARCH_DEBOUNCE_MS = 250;
const libraryListRequests = new Map();
function preserveArtistArtEvidence(artists) {
  const previous = new Map(state.artists.map(artist => [artist.id, artist]));
  return artists.map(artist => {
    if (typeof artist.missing_artist_art === "boolean") return artist;
    if (state.artist?.id === artist.id && typeof state.artist.missing_artist_art === "boolean") {
      return {...artist, missing_artist_art: state.artist.missing_artist_art};
    }
    const prior = previous.get(artist.id);
    return artist.portrait && prior?.portrait === artist.portrait && typeof prior.missing_artist_art === "boolean"
      ? {...artist, missing_artist_art: prior.missing_artist_art} : artist;
  });
}
let artistSearchTimer = null, albumSearchTimer = null;
function artistLibraryPath(query) {
  return "/api/artists?include_total=true&q=" + encodeURIComponent(query);
}
function coalescedLibraryApi(path) {
  let request = libraryListRequests.get(path);
  if (!request) {
    request = api(path).finally(() => {
      if (libraryListRequests.get(path) === request) libraryListRequests.delete(path);
    });
    libraryListRequests.set(path, request);
  }
  return request;
}
function scheduleLibrarySearch(kind, query) {
  const value = String(query || "");
  state.artistLetter = "";
  // Invalidate the previous read immediately. Keep the published File-List
  // intact until a response for the new text is ready, even during debounce.
  if (kind === "artist") {
    state.artistQuery = value;
    window.clearTimeout(artistSearchTimer);
    artistSearchTimer = window.setTimeout(() => {
      artistSearchTimer = null;
      if (state.libraryMode === "artists" && state.artistQuery === value) void loadLibrary(value);
    }, LIBRARY_SEARCH_DEBOUNCE_MS);
    return;
  }
  window.clearTimeout(albumSearchTimer);
  if (state.libraryMode === "artists") {
    ++state.albumLibraryRequest;
    state.albumLibraryLoading = !!value.trim();
  } else ++state.listRequest;
  const mode = state.libraryMode;
  albumSearchTimer = window.setTimeout(() => {
    albumSearchTimer = null;
    if (state.libraryMode !== mode) return;
    if (mode === "artists") void loadAlbumLibraryMatches(value);
    else void loadLibrary(value);
  }, LIBRARY_SEARCH_DEBOUNCE_MS);
}
function preserveAlbumArtistArtEvidence(rows, previousRows) {
  const previous = new Map((previousRows || []).map(album => [String(album.id), album]));
  return (rows || []).map(album => {
    if (album?.artist_art_pending !== true) return album;
    const prior = previous.get(String(album.id));
    if (!prior || prior.artist_art_pending !== false
      || String(prior.artist_id || "") !== String(album.artist_id || "")) return album;
    const missing = prior.missing_artist_art === true;
    return {
      ...album,
      applicable_artist_art: prior.applicable_artist_art === true,
      missing_artist_art: missing,
      list_status_key: missing
        ? album.missing_artist_art_list_status_key || album.list_status_key
        : album.indexed_list_status_key || album.list_status_key,
    };
  });
}
function publishAlbumStatus(album) {
  const update = item => {
    if (item.id !== album.id) return item;
    const merged = {...item, ...album};
    if (item.embedded_validation === "verified" && album.embedded_validation !== "verified"
        && Number(item.tracks) === Number(merged.tracks)) {
      merged.embedded_validation = item.embedded_validation;
      merged.embedded = item.embedded;
      if (!album.list_status_key) merged.list_status_key = item.list_status_key;
    }
    return merged;
  };
  state.albumsIndex = state.albumsIndex?.map(update);
  state.albumLibraryMatches = state.albumLibraryMatches?.map(update);
  if (Array.isArray(state.artist?.albums)) state.artist.albums = state.artist.albums.map(update);
  if (state.album?.id === album.id) state.album = update(state.album);
}
async function loadLibrary(query = "", {announce = true} = {}) {
  const request = ++state.listRequest;
  const mode = state.libraryMode;
  if (mode === "artists") state.artistQuery = String(query || "");
  const isCurrent = () => request === state.listRequest && mode === state.libraryMode
    && (mode !== "artists" || state.artistQuery === String(query || ""));
  const usableRows = mode === "artists" ? state.artists : state.albumsIndex;
  // Retain an already published list while a search generation is in flight.
  // A job/status rerender during the request must not replace usable rows with
  // the initial-load placeholder.
  state.libraryLoading = !(state.libraryReady && usableRows.length);
  try {
    const results = mode === "artists"
      ? await coalescedLibraryApi(artistLibraryPath(query))
      : await coalescedLibraryApi("/api/albums?view=" + mode + "&q=" + encodeURIComponent(query));
    if (!isCurrent()) return;
    if (mode === "artists" && results.projection_pending === true) {
      state.artistProjectionRetry = 0;
      scheduleArtistProjectionRefresh(query, request, announce);
      return;
    }
    if (mode === "artists") {
      state.artists = preserveArtistArtEvidence(results.artists);
      state.artistTotal = results.artist_total;
    } else state.albumsIndex = preserveAlbumArtistArtEvidence(results, state.albumsIndex);
    state.libraryLoading = false;
    state.libraryReady = true;
    renderLibrary();
    if (mode !== "artists" && !state.album) renderHero();
    if (["albums", "fallback"].includes(mode))
      void hydrateAlbumArtistArt(request, state.albumsIndex);
    if (mode === "artists" && state.artists.some(item => item.projection_pending === true)) {
      state.artistProjectionRetry = 0;
      scheduleArtistProjectionRefresh(query, request, announce);
    } else state.artistProjectionRetry = 0;
    // Artist rows already carry lazy, authenticated thumbnail URLs. Resolving
    // all Artist folders in a second bulk request defeats the viewport queue
    // and blocks large libraries on NAS metadata I/O.
    if (mode === "artists" && !state.artist && !query && typeof launchspace !== "undefined" && launchspace.pending())
      await launchspace.start(announce);
    else if (announce) setStatus("Library ready · WebGUI ready");
  } catch (error) {
    if (isCurrent()) {
      state.libraryLoading = false;
      renderLibrary();
      if (mode !== "artists" && !state.album) renderHero();
      if (!announce) throw error;
      setStatus(error.message, "error");
    }
  }
}
async function hydrateAlbumArtistArt(request, albums, target = "library") {
  const pending = (albums || []).filter(album => album?.artist_art_pending === true);
  const isCurrent = () => target === "search"
    ? request === state.albumLibraryRequest && state.libraryMode === "artists"
    : request === state.listRequest && ["albums", "fallback"].includes(state.libraryMode);
  for (let offset = 0; offset < pending.length; offset += 25) {
    const batch = pending.slice(offset, offset + 25);
    const expectedRows = new Map(batch.map(album => [String(album.id), album]));
    const query = new URLSearchParams();
    for (const album of batch) query.append("id", album.id);
    try {
      const statuses = await api("/api/albums/artist-art-status?" + query.toString());
      if (!isCurrent()) return;
      const collection = target === "search" ? state.albumLibraryMatches : state.albumsIndex;
      let changed = false;
      for (const status of statuses) {
        const album = collection.find(item => item.id === status.id);
        if (!album || album !== expectedRows.get(String(status.id))) continue;
        Object.assign(album, status, {artist_art_pending: false});
        changed = true;
      }
      if (changed) renderLibrary();
    } catch {
      // The database-first list remains usable and conservatively Yellow when
      // bounded Artist Art storage is temporarily unavailable.
    }
  }
}
async function loadAlbumLibraryMatches(query) {
  const request = ++state.albumLibraryRequest;
  const value = String(query || "").trim();
  if (!value) {
    state.albumLibraryMatches = [];
    state.albumLibraryLoading = false;
    renderLibrary();
    return;
  }
  state.albumLibraryLoading = true;
  try {
    const matches = await coalescedLibraryApi("/api/albums?view=search&q=" + encodeURIComponent(value));
    if (request !== state.albumLibraryRequest || state.libraryMode !== "artists") return;
    state.albumLibraryMatches = preserveAlbumArtistArtEvidence(
      matches, state.albumLibraryMatches,
    );
    state.albumLibraryLoading = false;
    renderLibrary();
    void hydrateAlbumArtistArt(request, state.albumLibraryMatches, "search");
  } catch (error) {
    if (request !== state.albumLibraryRequest || state.libraryMode !== "artists") return;
    state.albumLibraryMatches = [];
    state.albumLibraryLoading = false;
    renderLibrary();
    setStatus(error.message, "error");
  }
}
async function hydrateArtistThumbnails(request) {
  try {
    const thumbnails = await api("/api/artists/thumbnails");
    if (request !== state.listRequest || state.libraryMode !== "artists") return;
    let changed = false;
    for (const thumbnail of thumbnails) {
      const artist = state.artists.find(item => item.id === thumbnail.id);
      if (artist) {
        const portrait = thumbnail.portrait || "";
        const missing = thumbnail.missing_artist_art === true;
        if (artist.portrait !== portrait || artist.missing_artist_art !== missing) {
          artist.portrait = portrait;
          artist.missing_artist_art = missing;
          changed = true;
        }
      }
      if (state.artist?.id === thumbnail.id) {
        const portrait = thumbnail.portrait || "";
        const missing = thumbnail.missing_artist_art === true;
        if (state.artist.portrait !== portrait || state.artist.missing_artist_art !== missing) {
          state.artist.portrait = portrait;
          state.artist.portrait_source = thumbnail.portrait_source;
          state.artist.missing_artist_art = missing;
          changed = true;
        }
      }
    }
    if (changed) { renderLibrary(); if (typeof renderHero === "function") renderHero(); }
  } catch { /* Local Artist Art remains available when Navidrome is offline. */ }
}
function artistAlbumNeedsEmbeddingCheck(album) {
  return !album.fallback && album.static_cover_found === true
    && ["unprocessed", "processed", "incomplete"].includes(rawMediaStatusKey(album));
}
async function probeArtistAlbumStatuses(artistId, selectionRequest) {
  const isCurrent = () => selectionRequest === state.selectionRequest && state.artist?.id === artistId;
  if (!isCurrent()) return;
  const unresolved = (state.artist?.albums || []).filter(album =>
    artistAlbumNeedsEmbeddingCheck(album)
    && (album.embedded_classification_cached || String(album.embedded_validation || "unknown").toLowerCase() !== "verified"));
  for (let offset = 0; offset < unresolved.length; offset += 3) {
    const batch = unresolved.slice(offset, offset + 3);
    const results = await Promise.allSettled(batch.map(album =>
      coalescedLibraryApi("/api/album/embedded-status?id=" + encodeURIComponent(album.id))));
    if (!isCurrent()) return;
    results.forEach((result, index) => {
      const current = state.artist.albums.find(album => album.id === batch[index].id);
      if (!current || (current.embedded_validation === "verified" && !current.embedded_classification_cached)) return;
      if (current.embedded_classification_cached && (result.status !== "fulfilled" || result.value.status !== "verified")) return;
      if (result.status === "fulfilled") {
        current.embedded = Number(result.value.embedded_tracks || 0);
        current.embedded_validation = result.value.status || "unknown";
        current.embedded_classification_cached = false;
        if (state.album?.id === current.id) Object.assign(state.album, current);
      } else {
        current.embedded_validation = "retry";
      }
    });
    syncSelectedArtistStatus();
    if (refreshDefaultArtistBatchSelection()) renderLibrary();
    else refreshLibraryArtistRow(artistId, {statusOnly: true});
    renderCandidateLaunchControl();
    renderHero();
  }
}
async function chooseArtist(id, select = true, announce = true) {
  if (!select && (state.artist || state.pendingArtistSelection?.request === state.selectionRequest)) return;
  if (state.launchActive || state.queuedDecision?.jobKind === "comp"
    || (typeof activeLaunchJobs === "function" && activeLaunchJobs().some(job => job.kind === "comp"))) {
    if (announce) setStatus("COMP processing is active · press STOP before selecting another Artist", "busy");
    renderCandidateLaunchControl();
    return;
  }
  const request = ++state.selectionRequest;
  // Own the selection before yielding so an older response cannot replace it.
  if (select && typeof launchspace !== "undefined") launchspace.dismiss();
  if (select && typeof displayProfiles !== "undefined") displayProfiles.enter("artist");
  const pending = select ? {request, selectAlbums: true, controller: new AbortController()} : null;
  if (pending) {
    state.pendingArtistSelection?.controller.abort();
    state.pendingArtistSelection = pending;
  }
  try {
    await cancelActiveCompWork();
    if (request !== state.selectionRequest) return;
    ++state.searchRequest; ++state.artistMetadataRequest;
    clearTimeout(artistOverviewTimer);
    const loading = api("/api/artist/overview?id=" + encodeURIComponent(id), {signal: pending?.controller.signal});
    // During normal browsing keep the current overview painted but prevent
    // artwork actions on the previous artist until the new selection wins.
    const browsing = select && state.editorMode === "artist" && state.workspace === "find"
      && !state.album && !state.compReportVisible && !state.compReportLoading && !state.queuedDecision;
    if (browsing) {
      $("taskOverview").inert = true;
    } else {
      clearFocusCandidates(); resetFocusAdjustments();
      state.artist = null; state.artistMetadata = null; state.album = null; state.compAlbums = [];
      state.editorMode = "artist";
      if (select) state.workspace = "find";
      renderHero(); renderSources(); renderCandidates(); renderWorkspace();
    }
    if (announce) setStatus("Loading artist and existing artwork…", "busy");
    const overview = await loading;
    if (request !== state.selectionRequest) return;
    if (browsing) { clearFocusCandidates(); resetFocusAdjustments(); }
    const artist = overview.artist, compAlbums = overview.comp_albums;
    state.artist = artist; state.artistMetadata = overview.metadata || null; state.compAlbums = compAlbums;
    // The imported inventory and saved checks are sufficient for browsing.
    // Keep the same groups ready for verification when COMP Report opens.
    state.compGroups = primeArtistCompReport(artist.id, compAlbums);
    const listedArtist = state.artists.find(item => item.id === artist.id);
    if (listedArtist && artist.portrait) listedArtist.portrait = artist.portrait;
    state.album = null; state.editorMode = "artist";
    if (pending?.selectAlbums) markSelectedArtist(artist);
    if (pending && state.pendingArtistSelection === pending) state.pendingArtistSelection = null;
    state.candidates = artistChoices(state.artist); resetCandidateFilters();
    updateSourceCounts("artist", state.candidates);
    state.radioCurrent = true; state.radioArtist = false; state.radioBanner = false;
    state.artistInfoExpanded = false;
    if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
    renderArtistSelection(); renderHero(); renderSources(); renderCandidates(); renderWorkspace();
    if (select) requestAnimationFrame(() => {
      if (request === state.selectionRequest) focusLibraryArtistRow(artist.id);
    });
    if (announce) setStatus("Loaded " + state.artist.name + " · " + state.artist.albums.length + " albums");
    auditEvent("selection-change", "artist", {scope: {artist_id: artist.id}, details: {library_mode: state.libraryMode}});
    if (!artist.navidrome_connected) void probeArtistCompStatuses({overview: true});
    // The Overview response already carries the cached metadata seed. Start a
    // provider refresh only after the selected Artist has painted instead of
    // competing with the Overview and COMP projection for the first frame.
    setTimeout(() => {
      if (request !== state.selectionRequest || state.artist?.id !== artist.id) return;
      scheduleArtistMetadata(artist.id);
      if (select && !artist.navidrome_connected) void probeArtistAlbumStatuses(artist.id, request);
    }, 0);
  } catch (error) { if (request === state.selectionRequest && announce) setStatus(error.message, "error"); }
  finally {
    if (pending && (!state.pendingArtistSelection || state.pendingArtistSelection === pending))
      $("taskOverview").inert = false;
    if (pending && state.pendingArtistSelection === pending) {
      state.pendingArtistSelection = null;
      if (request === state.selectionRequest) renderCandidateLaunchControl();
    }
  }
}
// The current album remains visible (and read-only) until its replacement
// is ready. The navigation list stays live so a newer click can supersede it.
let albumSelectionController = null;
function lockAlbumEditor(loading) {
  for (const id of ["taskEditor", "albumActions"]) {
    const el = $(id);
    if (el) el.inert = loading;
  }
}
async function chooseAlbum(id, toggleFallback = false) {
  if (state.incomingAlbum) return;
  const searchId = allTracksSearchId();
  if (searchId) await stopCandidateWork(job => job.id === searchId);
  if (state.launchActive || state.queuedDecision?.jobKind === "comp"
    || (typeof activeLaunchJobs === "function" && activeLaunchJobs().some(job => job.kind === "comp"))) {
    setStatus("COMP processing is active · press STOP before selecting another Album", "busy");
    renderCandidateLaunchControl();
    return;
  }
  const request = ++state.selectionRequest;
  if (typeof displayProfiles !== "undefined") displayProfiles.enter("album");
  albumSelectionController?.abort();
  const controller = albumSelectionController = new AbortController();
  const started = performance.now();
  lockAlbumEditor(true);
  const pending = {id, request, ready: loadSelectedAlbum(id, toggleFallback, request, controller.signal)};
  state.pendingAlbumSelection = pending;
  let findMissing = false;
  try {
    findMissing = await pending.ready;
  } catch (error) {
    if (request === state.selectionRequest) setStatus(error.message, "error");
  } finally {
    if (state.pendingAlbumSelection === pending) {
      state.pendingAlbumSelection = null;
      albumSelectionController = null;
      lockAlbumEditor(false);
      if (request === state.selectionRequest && state.album?.id === id)
        measureAlbumPaint(request, started);
      if (request === state.selectionRequest && state.editorMode === "fallback" && !state.album) renderHero();
    }
  }
  // Use the normal Find Images action only after the selection has settled.
  // The action also owns Stop/Skip, so never invoke it over active work.
  if (findMissing && request === state.selectionRequest && state.album?.id === id &&
      state.editorMode === "album" && !state.launchActive && !state.launchStopping &&
      !state.albumSearchActive && !state.writePending && !state.queuedDecisionPending &&
      !state.queuedDecision && !activeLaunchJobs().length && !albumEmbedIsStaged(id)) {
    return runAction(activateCandidateWork);
  }
}
let albumReadback = null;
async function loadEmbeddedDetails(album, request) {
  const current = () => request === state.selectionRequest && state.editorMode === "album" &&
    state.album?.id === album.id && state.album.cover === album.cover && state.album.embedded_meta === null;
  if (!current()) return;
  const controller = new AbortController();
  albumReadback = controller;
  try {
    const result = await api("/api/album?id=" + encodeURIComponent(album.id) + "&part=embedded",
      {priority: "low", signal: controller.signal});
    if (!current() || controller.signal.aborted) return;
    if (result.id !== album.id || result.cover !== album.cover || !result.embedded_meta)
      throw new Error("Album changed · reopen to check embedded artwork");
    state.album.embedded_meta = result.embedded_meta;
  } catch (error) {
    if (!current() || controller.signal.aborted) return;
    state.album.readbackError = "Couldn’t check embedded artwork · reopen album";
  } finally {
    if (albumReadback === controller) albumReadback = null;
  }
  // Do not reselect a candidate or refresh the edited preview on readback.
  renderEmbeddedDetails();
  artEditor.saveLabel();
}
async function loadSelectedAlbum(id, toggleFallback, request, signal) {
  albumReadback?.abort();
  await cancelActiveCompWork();
  if (request !== state.selectionRequest) return;
  ++state.searchRequest;
  const collapse = toggleFallback && state.editorMode === "fallback" && state.album?.id === id;
  const priorArtist = state.artist;
  const local = state.libraryMode === "artists" && albumInCurrentArtistContext(id)
    && !state.compReportVisible && !artistArtworkActive();
  if (collapse) {
    clearFocusCandidates(); resetFocusAdjustments();
    state.album = null; state.workspace = "find"; state.reviewCleared = false;
    renderAll();
    setStatus("Fallback library ready");
    return;
  }
  setStatus(state.libraryMode === "fallback" ? "Loading COMP Report…" : "Loading album and existing cover…", "busy");
  try {
    const album = await api("/api/album?id=" + encodeURIComponent(id) + "&part=preview", {priority: "high", signal});
    if (request !== state.selectionRequest) return;
    if (album.id !== id) throw new Error("The selected album changed. Reload the album.");
    const fallback = Boolean(album.fallback || ["fallback", "misc-curated"].includes(album.library_group));
    // Featured, soundtrack, Various Artists, and COMP cards belong to the
    // currently displayed artist projection even when the physical album is
    // owned by another catalog artist.  Keep that artist context on click.
    if (!fallback && (!album.library_group || album.library_group === "artist")
        && !albumInCurrentArtistContext(id) && state.artist?.id !== album.artist_id) {
      const overview = await api("/api/artist/overview?id=" + encodeURIComponent(album.artist_id), {signal})
        .catch(error => {
          if (error.httpStatus !== 404) throw error;
          return null;
        });
      if (request !== state.selectionRequest) return;
      state.artist = overview?.artist || null;
      state.artistMetadata = overview?.metadata || null;
      state.compAlbums = overview?.comp_albums || [];
      if (overview) scheduleArtistMetadata(overview.artist.id);
    }
    const tracks = fallback ? await api("/api/fallback/tracks?id=" + encodeURIComponent(id), {signal}) : [];
    if (request !== state.selectionRequest) return;
    clearFocusCandidates(); resetFocusAdjustments();
    state.reviewCleared = false;
    publishAlbumStatus(album);
    state.album = album; state.editorMode = fallback ? "fallback" : "album"; state.workspace = "find";
    state.fallbackTracks = tracks.map(retainVerifiedCompTrack).sort(compareCompTrackFiles);
    if (fallback) {
      state.compPreferredAlbum = null;
      state.fallbackReportExpanded = true;
    }
    markSelectedAlbum(album);
    state.candidates = fallback ? [] : album.candidates || [];
    resetCandidateFilters();
    if (!fallback) updateSourceCounts("cover", state.candidates);
    const resumed = !fallback && typeof displayProfiles !== "undefined" && displayProfiles.resumeEdit();
    if (!fallback && local && priorArtist === state.artist) renderAlbumSelection();
    else renderAll();
    auditEvent("selection-change", fallback ? "comp-album" : "album", {scope: {artist_id: state.artist?.id || album.artist_id, album_id: album.id}, details: {library_mode: state.libraryMode}});
    setStatus(fallback ? `COMP ready · ${tracks.length} tracks · ${tracks.filter(item => !item.completed).length} pending · validating recorded thumbnails`
      : "Loaded " + album.artist_name + " · " + album.name + " · " + album.tracks + " tracks");
    if (fallback) probeFallbackStatuses();
    else if (album.embedded_meta === null) requestAnimationFrame(() => void loadEmbeddedDetails(album, request));
    return !fallback && !resumed && !album.cover && !album.cover_found && !album.static_cover_found &&
      !(album.cover_file_present ?? album.webp_found);
  } catch (error) { if (request === state.selectionRequest) setStatus(error.message, "error"); }
}
async function selectFallbackTrack(key, previewOnly, autoLaunch = true) {
  if (!state.album || state.editorMode !== "fallback") return;
  const albumId = state.album.id;
  if (autoLaunch && state.launchActive && state.activeCompLaunch === compLaunchIdentity("", albumId, key)) {
    setStatus("This COMP track is already processing", "busy");
    renderCandidateLaunchControl();
    return;
  }
  const request = ++state.fallbackTrackRequest;
  if (!await cancelMismatchedCompWork({artist_id: "", album_id: albumId, track_key: key})) return;
  if (request !== state.fallbackTrackRequest || state.album?.id !== albumId || state.editorMode !== "fallback") return;
  discardCompEdits();
  setStatus("Loading existing COMP track artwork…", "busy");
  try {
    const track = await readCompPreview(albumId, key);
    if (!track || request !== state.fallbackTrackRequest || state.album?.id !== albumId) return;
    const indexed = state.fallbackTracks.find(item => item.key === key);
    if (indexed && track.image) indexed.artwork_present = true;
    state.fallbackTrack = {...indexed, ...track, status: indexed?.status || track.status};
    state.fallbackPreviewOnly = !!previewOnly;
    state.fallbackPreviewMode = !!previewOnly;
    showCompSelection(indexed); renderCandidates(); renderPanes(); renderReview();
    setStatus((previewOnly ? "Existing preview" : "Selected COMP track") + " · " + (track.title || track.file) + (track.image ? " · embedded art found" : " · no embedded art"));
    if (autoLaunch && !previewOnly)
      await activateCompTrackWork({albumId, trackKey: key});
  } catch (error) { if (request === state.fallbackTrackRequest) setStatus(error.message, "error"); }
}
let artistOverviewTimer;
function scheduleArtistMetadata(id) {
  clearTimeout(artistOverviewTimer);
  const metadata = state.artistMetadata;
  if (!metadata || !Object.hasOwn(metadata, "overview_retry_seconds") || metadata.pending) {
    void loadArtistMetadata(id);
    return;
  }
  if (!metadata.overview_retry_seconds) return;
  const selection = state.selectionRequest;
  artistOverviewTimer = setTimeout(() => {
    if (selection === state.selectionRequest && state.artist?.id === id)
      void loadArtistMetadata(id);
  }, metadata.overview_retry_seconds * 1000);
}
async function loadArtistMetadata(id, refresh = false) {
  const request = ++state.artistMetadataRequest;
  try {
    const metadata = refresh
      ? await post("/api/artist/metadata/refresh", {id})
      : await api("/api/artist/metadata?id=" + encodeURIComponent(id));
    if (request !== state.artistMetadataRequest || state.artist?.id !== id) return;
    if (metadata.artist?.id === id) {
      if (!refresh) {
        const verified = new Map((state.artist.albums || [])
          .filter(album => album.embedded_validation === "verified").map(album => [album.id, album]));
        for (const album of metadata.artist.albums || []) {
          const previous = verified.get(album.id);
          if (previous && previous.tracks === album.tracks && previous.album_mbid === album.album_mbid
              && ["unknown", "checking", undefined].includes(album.embedded_validation)) {
            album.embedded = previous.embedded;
            album.embedded_validation = previous.embedded_validation;
          }
        }
      }
      state.artist = metadata.artist;
      refreshDefaultArtistBatchSelection();
      const listed = (state.artists || []).find(item => item.id === id);
      if (listed && metadata.artist.portrait) listed.portrait = metadata.artist.portrait;
    }
    if (Array.isArray(metadata.comp_albums)) state.compAlbums = metadata.comp_albums;
    if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
    // A manual Artist info refresh also renews saved COMP cover URLs that are
    // keyed only by Album ID.
    if (refresh) clear($("albumGrid"));
    if (artistArtworkActive() && !activeArtworkDecision()) {
      state.candidates = artistChoices(state.artist, [], state.candidates.filter(item => !item.currentProviderImage));
      updateSourceCounts("artist", state.candidates);
      renderCandidates();
    }
    state.artistMetadata = metadata;
    if (state.editorMode === "album" && state.album && !refresh) refreshAlbumRows(state.album.id);
    else { renderArtistSelection(); renderHero(); }
    renderSources(); renderCandidateLaunchControl();
    if (metadata.overview_retry_seconds) {
      clearTimeout(artistOverviewTimer);
      const selection = state.selectionRequest;
      artistOverviewTimer = setTimeout(() => {
        if (selection === state.selectionRequest && state.artist?.id === id) void loadArtistMetadata(id);
      }, metadata.overview_retry_seconds * 1000);
    }
    return true;
  } catch { /* The labeled sample layout remains available when Navidrome is offline. */ }
}
// A provider image used for the current package can be absent from a
// full-resolution search. Keep its real handle available for re-selection.
// Metadata or biography provenance alone says nothing about image origin.
function artistChoices(artist, results = [], base = artist?.local_candidates || []) {
  const choices = [...base, ...results];
  if (!artistSourceConfigured("navidrome")) return choices;
  for (const role of ["portrait", "banner"]) {
    const image = artist?.[role];
    if (!image || artist[role + "_source"] !== "Navidrome" ||
        choices.some(item => item.image === image && candidateFromSource(item, "navidrome"))) continue;
    choices.push({...artist[role + "_meta"], image, source: "Navidrome", name: "Navidrome " + role,
      kind: role === "portrait" ? "artist" : "banner", acceptable: true, currentProviderImage: true});
  }
  return choices;
}
function artistSearchLabel() {
  return "Searching configured artist-image sources for " + state.artist.name + "…";
}
async function searchArtist(signal = null) {
  if (!state.artist) { setStatus("Select an Artist to search for artwork"); return; }
  const id = state.artist.id;
  const request = ++state.searchRequest;
  const defaultPackage = artistArtworkActive() && !state.artistArtPage?.remote?.size && !state.themedPackaging;
  state.sourceDiagnostics = []; state.artistArtSource = "";
  setStatus(artistSearchLabel(), "busy");
  try {
    const result = await api("/api/search/artist", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({id}), signal});
    if (request !== state.searchRequest || state.artist?.id !== id || state.editorMode !== "artist") return;
    state.candidates = artistChoices(state.artist, result.candidates); state.sourceDiagnostics = result.warnings || []; resetCandidateFilters();
    state.artistArtPage = {
      limits: result.page_sizes || {artist: 10, banner: 10},
      pages: {artist: 1, banner: 1},
      remote: new Set(result.candidates),
    };
    if (defaultPackage && result.candidates.length && artistArtworkActive()) artEditor.defaultPackaging();
    updateSourceCounts("artist", state.candidates);
    renderSources(); renderCandidates(); renderPanes(); renderReview();
    setProcessingOutcome("Artist Art", [onlineCandidateCount(result), ...artworkWarningSummary(result.warnings)].join(" · "), "done");
  } catch (error) {
    if (error?.name === "AbortError") return;
    if (request !== state.searchRequest) return;
    state.candidates = artistChoices(state.artist); state.artistArtPage = null; resetCandidateFilters();
    updateSourceCounts("artist", state.candidates);
    renderSources(); renderCandidates();
    setProcessingOutcome("Artist Art", "Online artist search failed · local art remains available", "error");
  }
}
function enterArtistArt(findMissing = false) {
  if (!state.artist) return;
  ++state.selectionRequest;
  ++state.searchRequest;
  if (typeof displayProfiles !== "undefined") displayProfiles.enter("art");
  $("artistArtEntry").classList.add("flash");
  setTimeout(() => $("artistArtEntry").classList.remove("flash"), 350);
  state.editorMode = "artist";
  state.workspace = "enhance";
  if (state.selectedPortrait?.unknownArtist && state.selectedBanner?.unknownArtist) {
    renderAll();
    return;
  }
  clearFocusCandidates(); resetFocusAdjustments();
  state.radioCurrent = true; state.radioArtist = false; state.radioBanner = false; state.themedPackaging = false;
  if (typeof displayProfiles !== "undefined" && displayProfiles.adaptive()) {
    state.candidates = artistChoices(state.artist);
    updateSourceCounts("artist", state.candidates);
    const resumed = displayProfiles.resumeEdit();
    artEditor.open(resumed);
    if (findMissing && !resumed && !state.artistArtSearch && !state.queuedDecisionPending
        && artistDisplayNameRule(state.artist).key === "artist_missing_art") {
      renderAll();
      return runAction(activateCandidateWork);
    }
  }
  renderAll();
  setStatus($("partTabs") ? "Artist Art ready · edit the current package or choose Find Images"
    : "Artist Art ready · edit the current package or press LAUNCH to search artist-image sources");
}

async function stageUnknownArtistProfile() {
  const artistId = state.artist?.id;
  if (!artistId) return;
  const request = state.selectionRequest;
  const isCurrent = () => state.artist?.id === artistId && state.selectionRequest === request;
  const button = $("unknownArtist");
  if (button.disabled) return;
  button.disabled = true;
  try {
    const response = await post("/api/artist/unknown-profile", {artist_id: artistId});
    if (!isCurrent()) return;
    resetFocusAdjustments();
    const artwork = response.artwork.map(candidate => ({...candidate, unknownArtist: true}));
    state.selectedPortrait = artwork.find(candidate => candidate.kind === "artist");
    state.selectedBanner = artwork.find(candidate => candidate.kind === "banner");
    state.candidates = [...artwork, ...state.candidates.filter(candidate => !candidate.unknownArtist)];
    state.radioCurrent = false; state.radioArtist = true; state.radioBanner = true;
    state.themedPackaging = false;
    if (response.metadata) {
      ++state.artistMetadataRequest;
      state.artistMetadata = response.metadata;
      renderArtistBiography(state.artist, state.artistMetadata);
    }
    resetCandidateFilters();
    renderCandidates(); renderPanes(); renderReview();
    setStatus("Unknown Artist artwork ready to preview or write");
    if (!response.review_required) return;
    const body = dialog("Unknown Artist biography");
    body.append(node("p", "", "This Artist already has a biography. You can review and retain the existing biography or replace it with a generated Unknown Artist biography."));
    actionButton("REVIEW BIOGRAPHY", () => {
      $("workspaceDialog").close();
      if (!isCurrent()) return;
      state.workspace = "find"; state.biographyExpanded = true;
      if ($("overviewScene")) {
        state.artistInfoExpanded = true;
        $("taskOverview").scrollTop = 0;
      }
      renderAll();
    }, body);
    actionButton("REPLACE BIOGRAPHY", async () => {
      if (!isCurrent()) return;
      const updated = await post("/api/artist/unknown-profile", {artist_id: artistId, replace: true});
      if (!isCurrent()) return;
      ++state.artistMetadataRequest;
      state.artistMetadata = updated.metadata;
      $("workspaceDialog").close();
      renderArtistBiography(state.artist, state.artistMetadata);
      setStatus("Generated Artist biography saved");
    }, body);
    actionButton("Cancel", () => $("workspaceDialog").close(), body);
  } finally { button.disabled = false; }
}

function showDialog(title, lines) {
  $("dialogTitle").textContent = title;
  const body = $("dialogBody"); clear(body);
  for (const line of lines) body.append(node("p", "", line));
  $("workspaceDialog").showModal();
}

function onSearchInput(field, callback) {
  // Safari may finish composition with or without a final input event.
  field.addEventListener("compositionend", callback);
  field.addEventListener("input", event => { if (!event.isComposing) callback(event); });
}
onSearchInput($("artistSearch"), event => {
  if (state.libraryMode === "artists") scheduleLibrarySearch("artist", event.target.value);
});
$("biographyToggle").addEventListener("click", () => {
  state.biographyExpanded = !state.biographyExpanded;
  updateBiographyToggle();
});
$("artistInfoToggle").addEventListener("click", () => {
  if (!state.artist) return;
  state.artistInfoExpanded = !state.artistInfoExpanded;
  renderArtistInfoVisibility();
});
window.addEventListener("resize", () => requestAnimationFrame(updateBiographyToggle));
onSearchInput($("albumSearch"), event => {
  scheduleLibrarySearch("album", event.target.value);
});
let candidateSearchTimer;
onSearchInput($("candidateSearch"), event => {
  const query = event.target.value, selection = state.selectionRequest;
  window.clearTimeout(candidateSearchTimer);
  candidateSearchTimer = window.setTimeout(() => {
    if (selection === state.selectionRequest && query === $("candidateSearch").value) renderCandidates();
  }, 140);
});
$("clearCandidateFilter").addEventListener("click", () => {
  if (state.candidateFilterLocked) return;
  $("candidateSearch").value = ""; state.activeSource = ""; state.quickCandidateSource = null;
  resetCandidateFilters(); renderSources(); renderCandidates();
});
for (const [buttonId, disposition] of [["candidateIncludeSource", "included"], ["candidateDisregardSource", "disregarded"]]) {
  $(buttonId).addEventListener("click", () => {
    if (state.candidateFilterLocked || !state.activeSource) return;
    state.candidateFilters.set(candidateFilterKey("source", state.activeSource), disposition);
    state.activeSource = ""; renderSources(); renderCandidates();
  });
}
for (const [buttonId, mode] of [["selectAllMedia", "all"], ["selectFilteredMedia", "filtered"], ["selectNoMedia", "none"]]) {
  $(buttonId).addEventListener("click", () => {
    if (state.mediaFilterLocked) return;
    const count = selectLibraryMedia(mode);
    renderLibrary(); renderCandidateLaunchControl();
    setStatus("Selected " + count + " library items for review");
  });
}
// Locks apply to reusable filters, never to a particular Artist or Album query.
const filterLocks = (() => {
  const key = "splined.browser-preview.filter-locks.v1";
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(key)) || {}; } catch { /* private browsing */ }
  if (typeof saved !== "object" || Array.isArray(saved)) saved = {};
  function reflect() {
    for (const kind of ["media","candidate"]) {
      const locked = state[kind + "FilterLocked"];
      const button = $(kind + "FilterLock");
      button.textContent = locked ? "🔒" : "🔓";
      button.setAttribute("aria-pressed", String(locked));
      button.title = locked ? "Unlock to change filters" : "Remember these filters";
    }
    for (const id of ["selectAllMedia","selectFilteredMedia","selectNoMedia"]) $(id).disabled = state.mediaFilterLocked;
    for (const id of ["candidateSearch","clearCandidateFilter"]) $(id).disabled = state.candidateFilterLocked;
  }
  function restoreMedia() {
    const entries = saved[state.libraryMode];
    state.mediaFilterLocked = Array.isArray(entries);
    state.mediaExcludedStates = new Set(state.mediaFilterLocked ? entries.filter(k => typeof k === "string") : []);
    reflect();
  }
  function restoreCandidates() {
    const record = saved.candidate;
    state.candidateFilterLocked = !!record && Array.isArray(record.entries);
    if (state.candidateFilterLocked) {
      state.candidateFilters = new Map(record.entries.filter(pair => Array.isArray(pair) &&
        typeof pair[0] === "string" && ["included","disregarded"].includes(pair[1])));
      state.activeSource = typeof record.source === "string" ? record.source : "";
      state.quickCandidateSource = null;
      $("candidateSearch").value = typeof record.search === "string" ? record.search : "";
    }
    reflect();
  }
  for (const kind of ["media","candidate"]) {
    $(kind + "FilterLock").addEventListener("click", () => {
      const id = kind === "media" ? state.libraryMode : "candidate";
      const flag = kind + "FilterLocked";
      state[flag] = !state[flag];
      if (!state[flag]) delete saved[id];
      else if (kind === "media") saved[id] = [...state.mediaExcludedStates];
      else {
        state.activeSource = state.quickCandidateSource ?? state.activeSource;
        state.quickCandidateSource = null;
        saved.candidate = {entries:[...state.candidateFilters], source:state.activeSource, search:$("candidateSearch").value};
      }
      try { localStorage.setItem(key, JSON.stringify(saved)); }
      catch { setStatus("Storage unavailable · Filters locked for this page only"); }
      reflect();
      renderMediaStatusChips(); renderCandidateTypeChips(); renderSources();
    });
  }
  restoreMedia();
  restoreCandidates();
  return {restoreMedia, restoreCandidates};
})();
async function changeLibraryMode(mode) {
  if (state.libraryMode === mode) return;
  if (state.launchActive || state.queuedDecision?.jobKind === "comp"
    || (typeof activeLaunchJobs === "function" && activeLaunchJobs().some(job => job.kind === "comp"))) {
    setStatus("COMP processing is active · press STOP before changing library views", "busy");
    renderCandidateLaunchControl();
    return;
  }
  await cancelActiveCompWork();
  if (state.libraryMode === mode) return;
  ++state.selectionRequest; ++state.searchRequest; ++state.artistMetadataRequest;
  state.artistLetter = "";
  window.clearTimeout(albumSearchTimer);
  state.libraryAlbumQueries[state.libraryMode] = $("albumSearch").value;
  $("albumSearch").value = state.libraryAlbumQueries[mode];
  state.libraryLoading = true;
  state.albumsIndex = [];
  state.artistBatchDefaultId = null;
  state.libraryMode = mode; state.libraryCategory = ""; state.artist = null; state.artistMetadata = null; state.album = null; state.compAlbums = []; state.mediaSelected.clear();
  state.editorMode = mode === "fallback" ? "fallback" : "artist"; state.workspace = "find";
  filterLocks.restoreMedia();
  auditEvent("navigation", "library-view", {details: {from: document.querySelector(".library-tabs .active")?.id || "", to: mode}});
  clearFocusCandidates(); resetFocusAdjustments(); renderAll();
  loadLibrary(mode === "artists" ? $("artistSearch").value : $("albumSearch").value);
  if (mode === "artists") loadAlbumLibraryMatches($("albumSearch").value);
}
for (const [buttonId, mode] of [["artistsTab", "artists"], ["albumsTab", "albums"], ["fallbackTab", "fallback"]]) {
  $(buttonId).addEventListener("click", () => changeLibraryMode(mode));
}
for (const [buttonId, name] of [["findTab", "find"], ["enhanceTab", "enhance"]]) {
  $(buttonId).addEventListener("click", () => {
    const changed = state.workspace !== name;
    const resetOverviewScroll = changed && name === "find";
    if (resetOverviewScroll) {
      // Suppress renderWorkspace's scroll-memory pass before it can capture
      // and restore the old bottom position from the prior Find visit.
      restoringScroll.add("hero");
      scrollPositions.delete(scrollSurfaceKeys.get("hero"));
      $("hero").scrollTop = 0;
    }
    state.workspace = name;
    renderWorkspace();
    renderCandidateLaunchControl();
    // The overview footer is ordinary scrollable content. When the operator
    // returns from another workspace, start the Artist Overview at its top
    // instead of restoring a stale bottom position that makes the footer look
    // pinned or leaves the portrait compressed against the panel edge.
    if (resetOverviewScroll) requestAnimationFrame(() => {
      const hero = $("hero");
      if (hero) {
        hero.scrollTop = 0;
        scrollPositions.delete(scrollSurfaceKeys.get("hero"));
        requestAnimationFrame(() => {
          hero.scrollTop = 0;
          restoringScroll.delete("hero");
        });
      }
    });
    setStatus(name === "enhance" ? "Artwork enhancements" : "Find & Match Artwork ready");
  });
}
$("searchButton").addEventListener("click", () => runAction(activateCandidateWork));
$("artistArtEntry").addEventListener("click", () => {
  if (state.editorMode === "fallback") {
    const key = state.fallbackTrack?.key || state.fallbackTracks[0]?.key;
    if (key) selectFallbackTrack(key, true);
  } else enterArtistArt(true);
});
$("unknownArtist").addEventListener("click", () => runAction(stageUnknownArtistProfile));
$("refreshArtistInfo").addEventListener("click", () => state.artist && runAction(async () => {
  const id = state.artist.id;
  const refreshed = await loadArtistMetadata(id, true);
  if (state.artist?.id === id && refreshed) setStatus("Artist information refreshed · " + state.artist.name);
}));
$("musicbrainzArtistButton").addEventListener("click", () => {
  const artist = state.artist;
  const name = artist?.name?.trim();
  if (!name) return;
  const mbid = String(artist.mbid || "").trim();
  const url = validMusicBrainzId(mbid)
    ? "https://musicbrainz.org/artist/" + encodeURIComponent(mbid)
    : "https://musicbrainz.org/search?query=" + encodeURIComponent(name) + "&type=artist&method=indexed";
  openExternalPage(url);
});
$("writeButton").addEventListener("click", () => runAction(() => artistArtworkSelection()
  ? writeArtworkOnce()
  : runProcessingCommand(compContextActive() ? "Preparing COMP artwork…" : "Writing artwork…", writeArtworkOnce)));
$("themedPackaging").addEventListener("click", () => { state.themedPackaging = !state.themedPackaging; renderReview(); setStatus(state.themedPackaging ? "Themed Packaging adjustments active" : "Themed Packaging preview off"); });
function showCandidateComparison(choices = state.candidates.filter(candidate => state.compare.has(candidate.image))) {
  const kind = $("candidateArtDialog").open ? "cover" : undefined;
  showDialog("Candidate comparison", choices.map(candidate => {
    const {description, detail} = candidateCaption(candidate, kind);
    return description === candidate.name ? candidate.source + " · " + description + " · " + detail : description;
  }));
  if (displayProfiles.adaptive()) {
    const rows = [...$("dialogBody").children];
    choices.forEach((choice, i) => {
      if (choice.image) rows[i].prepend(image(choice.image, "compare-preview", candidateCaption(choice, kind).description));
    });
  }
}
$("compareButton").addEventListener("click", () => showCandidateComparison());
function upscalePreviewStatus(preview, prepared = null, compContext = false) {
  const result = "Upscale preview · " + (preview.reason || (preview.width + " × " + preview.height));
  if (compContext && prepared)
    return result + " · Embedded Thumb Ready · " + prepared.width + " × " + prepared.height + " · no audio written";
  return result + " · original artwork is unchanged until written";
}
async function showUpscalePreview() {
  if (state.editorMode === "artist" && !state.compReportVisible) {
    state.workspace = "enhance"; renderWorkspace();
    await runAction(upscaleArtist);
    return;
  }
  const decision = activeArtworkDecision();
  const compContext = decision?.jobKind === "comp" || state.editorMode === "fallback" || state.editorMode === "artist" && state.compReportVisible;
  if (compContext) invalidateCompThumbnail();
  const kind = compContext ? "comp" : "cover";
  const source = editableArtworkSource();
  if (!source) { setStatus("Choose artwork to preview", "error"); return; }
  const request = state.selectionRequest, albumId = state.album?.id, trackKey = state.fallbackTrack?.key;
  const compTrackKey = state.compTrack?.key;
  const payload = JSON.stringify(componentPayload(kind, source, {upscale: true}));
  const isCurrent = () => request === state.selectionRequest && albumId === state.album?.id
    && trackKey === state.fallbackTrack?.key && compTrackKey === state.compTrack?.key
    && payload === JSON.stringify(componentPayload(kind, editableArtworkSource(), {upscale: true}));
  cancelArtworkPreviewRender();
  $("upscaleButton").disabled = true;
  setStatus("Preparing upscale preview…", "busy");
  try {
    const output = JSON.parse(payload);
    const renderKey = squareRenderKey(output);
    if (output.fit) await artEditor.fitCover(output);
    if (!isCurrent()) return;
    const preview = await postPreview("/api/preview/upscale", output);
    if (!isCurrent()) return;
    state.renderedPreview[compContext ? "comp" : "album"] = null;
    state.upscalePreview = {...preview, sourceImage: source, renderKey};
    const prepared = compContext ? await prepareCompThumbnail({announce: false}) : null;
    if (!isCurrent()) return;
    renderPanes();
    renderReview();
    setStatus(upscalePreviewStatus(preview, prepared, compContext), "ready");
  } catch (error) { if (isCurrent()) setErrorStatus(error); }
  finally { if (request === state.selectionRequest) renderReview(); }
}
$("upscaleButton").addEventListener("click", () => runAction(() => artistArtworkSelection()
  ? showUpscalePreview()
  : runProcessingCommand("Preparing upscale preview…", showUpscalePreview)));
$("embedBatchButton").addEventListener("click", () => runAction(() => runProcessingCommand("Staging Album · " + (state.album?.name || ""), stageAlbumOnce)));
$("collapseLibrary").addEventListener("click", () => { const collapsed = document.querySelector(".workspace").classList.toggle("library-collapsed"); $("collapseLibrary").textContent = collapsed ? "+" : "−"; $("collapseLibrary").title = collapsed ? "Expand Media Library" : "Collapse Media Library"; fitReviewToViewport(); });
$("mediaFilterToggle").addEventListener("click", () => {
  displayProfiles.sheet("media");
  renderMediaStatusChips();
});
for (const button of document.querySelectorAll(".group-toggle")) button.addEventListener("click", () => {
  const panel = $(button.dataset.group + "Group"), opening = panel.hidden;
  for (const other of document.querySelectorAll(".group-toggle")) { $(other.dataset.group + "Group").hidden = true; other.querySelector("b").textContent = "+"; }
  panel.hidden = !opening; button.querySelector("b").textContent = opening ? "−" : "+";
});
$("collapseEnhancements").addEventListener("click", () => {
  const collapsed = document.querySelector(".enhance-layout").classList.toggle("collapsed");
  $("collapseEnhancements").textContent = collapsed ? "+" : "−"; $("collapseEnhancements").setAttribute("aria-expanded", String(!collapsed));
  for (const button of document.querySelectorAll(".group-toggle")) { $(button.dataset.group + "Group").hidden = true; button.querySelector("b").textContent = "+"; }
});
$("resetEnhancements").addEventListener("click", () => {
  const target = activeFxTarget(); if (target) state.fx[target] = {};
  if (target === "comp") invalidateCompThumbnail();
  if (target === "artist" || target === "banner") state.fit[target] = {zoom: 1, x: 0, y: 0};
  if (target === "package") { state.fit.artist = {zoom: 1, x: 0, y: 0}; state.fit.banner = {zoom: 1, x: 0, y: 0}; }
  renderEnhancementMenus(); applyPreviewEffects();
  $("resetEnhancements").classList.add("flash"); setTimeout(() => $("resetEnhancements").classList.remove("flash"), 350);
  setStatus("Preview adjustments reset · current files unchanged");
});
$("currentRadio").addEventListener("click", () => {
    if (typeof artEditor !== "undefined" && artEditor.active()) return artEditor.currentFiles();
    state.radioCurrent = true; state.radioArtist = false; state.radioBanner = false;
    renderPanes(); renderReview();
  });
$("artistRadio").addEventListener("click", () => { state.radioArtist = !state.radioArtist; state.radioCurrent = !state.radioArtist && !state.radioBanner; renderPanes(); renderReview(); });
$("bannerRadio").addEventListener("click", () => { state.radioBanner = !state.radioBanner; state.radioCurrent = !state.radioArtist && !state.radioBanner; renderPanes(); renderReview(); });
$("useArtist").addEventListener("click", () => { state.radioArtist = true; state.radioBanner = false; state.radioCurrent = false; renderPanes(); renderReview(); });
$("useBanner").addEventListener("click", () => { state.radioBanner = true; state.radioArtist = false; state.radioCurrent = false; renderPanes(); renderReview(); });
$("showAllAlbums").addEventListener("click", () => {
  state.overviewSongsAndGenresVisible = !state.overviewSongsAndGenresVisible;
  renderOverviewSongsAndGenresVisibility();
});
$("albumGrid").addEventListener("wheel", event => {
  const grid = $("albumGrid");
  if (grid.classList.contains("expanded") || grid.scrollWidth <= grid.clientWidth) return;
  const delta = Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.deltaY : event.deltaX;
  const next = Math.max(0, Math.min(grid.scrollLeft + delta, grid.scrollWidth - grid.clientWidth));
  if (next === grid.scrollLeft) return;
  event.preventDefault();
  grid.scrollLeft = next;
}, {passive: false});
function closeAlbumStatusKey() {
  $("albumStatusKey").hidden = true;
  $("albumStatusHelp").setAttribute("aria-expanded", "false");
}
$("albumStatusHelp").addEventListener("click", () => {
  const key = $("albumStatusKey"), opening = key.hidden; key.hidden = !opening;
  $("albumStatusHelp").setAttribute("aria-expanded", String(opening));
  if (opening) renderMediaStatusChips();
});
$("fallbackHelpToggle").addEventListener("click", () => {
  state.fallbackHelpExpanded = !state.fallbackHelpExpanded;
  renderHero();
});
document.addEventListener("keydown", event => { if (event.key === "Escape" && !$("albumStatusKey").hidden) closeAlbumStatusKey(); });
document.addEventListener("pointerdown", event => {
  if (!$("albumStatusKey").hidden && !event.target.closest("#albumStatusKey, #albumStatusHelp")) closeAlbumStatusKey();
});
$("compReportButton").addEventListener("click", () => {
  if (state.compReportVisible || state.compReportLoading) closeArtistCompReport();
  else openArtistCompReport();
});
$("settingsButton").addEventListener("click", () => runAction(openSettings));
$("aboutButton").addEventListener("click", () => runAction(async () => {
  const storage = await api("/api/storage");
  showDialog("ⓘ About S.P.L.I.N.E.D", []);
  const body = $("dialogBody"), card = node("section", "about-card");
  const brand = document.querySelector(".brand")?.cloneNode(true);
  if (brand) { brand.removeAttribute("aria-label"); brand.classList.add("about-brand"); card.append(brand); }
  card.append(
    node("h3", "about-heading", "Cross-platform media artwork and library tooling"),
    node("p", "about-description", "S.P.L.I.N.E.D searches, compares, enhances, and curates artwork for your music library. Review candidate covers, confirm releases with MusicBrainz, and save approved artwork according to your configured policies."),
  );
  const facts = node("dl", "about-facts");
  const revision = (state.server?.revision || storage.revision || "Unknown").slice(0, 12);
  for (const [label, value] of [["Version", (state.server?.version || storage.version || "Unknown") + " · " + revision], ["License", "GNU GPL v3.0"], ["Built With", "Python · FastAPI · PostgreSQL"], ["Project", "scottia / S-P-L-I-N-E-D"]]) {
    facts.append(node("dt", "", label), node("dd", "", value));
  }
  card.append(facts,
    node("p", "about-architecture", "Architecture: Python manages WebGUI state, PostgreSQL, artwork providers, MusicBrainz, candidate decisions, editing, and scans. HTML, CSS, and JavaScript present the browser interface."),
    node("h4", "about-updates-heading", "Updates"),
    node("p", "about-updates", "WebGUI deployments update with the installed SPLINED service. Windows Store-installed clients use Microsoft Store updates."),
  );
  const checkUpdates = node("a", "guide-link about-update-check", "Check for Updates");
  externalLink(checkUpdates, "https://github.com/scottia/S-P-L-I-N-E-D/releases/latest");
  card.append(checkUpdates, node("p", "about-update-state", "Ready"));
  const links = node("div", "about-links");
  for (const [label, href] of [["Microsoft Store ↗", "https://apps.microsoft.com/detail/9p8g4gmbbvbs?hl=en-US&gl=US"], ["Source Code on GitHub ↗", "https://github.com/scottia/S-P-L-I-N-E-D"], ["Release Notes ↗", "https://github.com/scottia/S-P-L-I-N-E-D/releases/latest"]]) {
    links.append(externalLink(node("a", "guide-link", label), href));
  }
  card.append(links, node("p", "about-external-note", "External links open in a new browser window. The Microsoft Store link opens the SPLINED listing; it does not install anything automatically."));
  body.append(card);
}));
$("helpButton").addEventListener("click", () => {
  openExternalPage("https://github.com/scottia/S-P-L-I-N-E-D/blob/main/docs/browser-workspace-guide.md");
});
$("closeDialog").addEventListener("click", () => $("workspaceDialog").close());

const workspaceElement = document.querySelector(".workspace");
const layoutStorageKey = "splined.browser-preview.layout";
function clamp(value, minimum, maximum) { return Math.max(minimum, Math.min(value, Math.max(minimum, maximum))); }
function setDockSize(value) {
  workspaceElement.style.setProperty("--dock-height", value + "px");
  workspaceElement.style.setProperty("--candidate-card-width", clamp(Math.round(value * 0.69), 114, 240) + "px");
}
function availablePaneWidth() {
  const style = getComputedStyle(workspaceElement);
  return workspaceElement.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - 2 * parseFloat(style.columnGap);
}
function reviewWidthLimits() {
  return [250, availablePaneWidth() - $("libraryBody").parentElement.getBoundingClientRect().width - 380];
}
function fitReviewToViewport() {
  if (document.documentElement.dataset.layout && document.documentElement.dataset.layout !== "desktop") return;
  if (window.innerWidth <= 800 || workspaceElement.classList.contains("embed-active")) return;
  const width = $("review").getBoundingClientRect().width;
  const fitted = clamp(width, ...reviewWidthLimits());
  if (Math.abs(fitted - width) > 0.5) workspaceElement.style.setProperty("--review-width", fitted + "px");
}
function saveLayout() {
  if (displayProfiles.adaptive()) return displayProfiles.savePanes();
  try {
    const previous = JSON.parse(localStorage.getItem(layoutStorageKey) || "{}") || {};
    localStorage.setItem(layoutStorageKey, JSON.stringify({
      library: Math.round($("libraryBody").parentElement.getBoundingClientRect().width),
      review: $("review").hidden ? previous.review || 400 : Math.round($("review").getBoundingClientRect().width),
      candidates: $("candidateDock").hidden ? previous.candidates || 220 : Math.round($("candidateDock").getBoundingClientRect().height),
    }));
  } catch { /* The layout still works if browser storage is unavailable. */ }
}
function restoreLayout() {
  if (displayProfiles.adaptive()) return;
  try {
    const values = JSON.parse(localStorage.getItem(layoutStorageKey) || "null");
    if (!values || typeof values !== "object") return;
    if (Number.isFinite(values.library)) workspaceElement.style.setProperty("--library-width", clamp(values.library, 200, Math.min(480, availablePaneWidth() - 250 - 380)) + "px");
    if (Number.isFinite(values.review)) workspaceElement.style.setProperty("--review-width", clamp(values.review, ...reviewWidthLimits()) + "px");
    if (Number.isFinite(values.candidates)) setDockSize(clamp(values.candidates, 160, Math.min(620, workspaceElement.clientHeight - 280)));
  } catch { /* Ignore invalid or unavailable saved layout. */ }
}
function installSplitter(id, axis, direction, measure, limit, apply) {
  const handle = $(id);
  function changeSize(size) {
    if (displayProfiles.adaptive()) displayProfiles.resizePane(id, size);
    else apply(clamp(size, ...limit()));
  }
  // A stacked Apple editor resizes the preview above the separator.
  const sign = () => id === "candidateSplitter" && displayProfiles.adaptive() ? 1 : direction;
  let drag = null;
  handle.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    if (drag) return;
    drag = {pointer: event.pointerId, coordinate: axis === "x" ? event.clientX : event.clientY, size: measure()};
    handle.setPointerCapture(event.pointerId);
    handle.classList.add("dragging");
    event.preventDefault();
  });
  handle.addEventListener("pointermove", event => {
    if (drag?.pointer !== event.pointerId) return;
    const coordinate = axis === "x" ? event.clientX : event.clientY;
    changeSize(drag.size + sign() * (coordinate - drag.coordinate));
  });
  function finish(event) {
    if (!drag || drag.pointer !== event.pointerId) return;
    drag = null; handle.classList.remove("dragging"); saveLayout();
  }
  handle.addEventListener("lostpointercapture", finish);
  handle.addEventListener("pointerup", finish);
  handle.addEventListener("pointercancel", finish);
  handle.addEventListener("keydown", event => {
    const step = event.shiftKey ? 40 : 15;
    const delta = axis === "x" ? (event.key === "ArrowRight" ? 1 : event.key === "ArrowLeft" ? -1 : 0) : (event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0);
    if (!delta) return;
    changeSize(measure() + sign() * delta * step); saveLayout(); event.preventDefault();
  });
}
installSplitter("librarySplitter", "x", 1,
  () => $("libraryBody").parentElement.getBoundingClientRect().width,
  () => [200, Math.min(480, availablePaneWidth() - $("review").getBoundingClientRect().width - 380)],
  value => workspaceElement.style.setProperty("--library-width", value + "px"));
installSplitter("reviewSplitter", "x", -1,
  () => ($("taskChoices") || $("review")).getBoundingClientRect().width,
  reviewWidthLimits,
  value => workspaceElement.style.setProperty("--review-width", value + "px"));
installSplitter("candidateSplitter", "y", -1,
  () => displayProfiles.adaptive() ? $("liveArtwork").getBoundingClientRect().height : $("candidateDock").getBoundingClientRect().height,
  () => [160, Math.min(620, workspaceElement.clientHeight - 280)],
  setDockSize);
window.addEventListener("resize", () => requestAnimationFrame(fitReviewToViewport));
$("candidateGrid").addEventListener("wheel", event => {
  if (event.ctrlKey || $("candidateGrid").scrollHeight > $("candidateGrid").clientHeight + 1
    || Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
  $("candidateGrid").scrollLeft += event.deltaY;
  event.preventDefault();
}, {passive: false});

function fitGestureTarget(host, event) {
  if (typeof artEditor !== "undefined" && $("artFit") && host.id === "selectedFrame")
    return artEditor.gestureTarget(event);
  if (state.editorMode !== "artist" || state.radioCurrent || !event.target.closest("img")) return null;
  if (host.id === "artistPane") return state.radioArtist ? "artist" : null;
  if (host.id === "bannerPane") return state.radioBanner ? "banner" : null;
  if (state.radioArtist && state.radioBanner) {
    if (typeof artEditor !== "undefined" && artEditor.active()) return artEditor.target();
    if (!state.themedPackaging) return null;
    return event.target.closest(".portrait-art") ? "artist" : "banner";
  }
  return state.radioBanner ? "banner" : "artist";
}
for (const id of ["selectedFrame", "artistPane", "bannerPane"]) {
  const host = $(id);
  let drag = null;
  host.addEventListener("dragstart", event => event.preventDefault());
  host.addEventListener("wheel", event => {
    const target = fitGestureTarget(host, event);
    if (!target || event.ctrlKey) return;
    startArtistFitAdjustment(target);
    const old = state.fit[target].zoom;
    state.fit[target].zoom = clamp(old + (event.deltaY < 0 ? .1 : -.1) * Math.max(1, old / 2), .5, 8);
    renderEnhancementMenus(); applyPreviewEffects(); event.preventDefault();
  }, {passive: false});
  host.addEventListener("pointerdown", event => {
    const target = fitGestureTarget(host, event);
    if (!target || event.button !== 0 || event.isPrimary === false) return;
    if (event.pointerType === "touch" && displayProfiles.adaptive() && !workspaceElement.classList.contains("touch-position")) return;
    const frame = $("artFit") && event.target.closest(".portrait-viewport") || host;
    drag = {target, box: frame.getBoundingClientRect(), x: event.clientX, y: event.clientY, startX: state.fit[target].x, startY: state.fit[target].y, pointerId: event.pointerId};
    host.setPointerCapture(event.pointerId);
    event.preventDefault();
  });
  host.addEventListener("pointermove", event => {
    if (!drag || drag.pointerId !== event.pointerId) return;
    startArtistFitAdjustment(drag.target);
    const box = drag.box;
    if (!state.fit[drag.target] || !(box.width && box.height)) return;
    state.fit[drag.target].x = clamp(drag.startX + (event.clientX - drag.x) / box.width * 100, -100, 100);
    state.fit[drag.target].y = clamp(drag.startY + (event.clientY - drag.y) / box.height * 100, -100, 100);
    applyPreviewEffects();
    event.preventDefault();
  });
  for (const end of ["pointerup", "pointercancel", "lostpointercapture"]) host.addEventListener(end, () => { drag = null; });
}
for (const id of SCROLL_SURFACES) $(id).addEventListener("scroll", () => rememberScroll(id), {passive: true});
