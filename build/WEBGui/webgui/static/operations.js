"use strict";

// Browser operations use the same prepared pixels and persistent catalog as writes.
function newActionId() {
  return typeof crypto !== "undefined" && crypto.randomUUID
    ? crypto.randomUUID() : Math.random().toString(16).slice(2);
}
async function runAction(action) {
  const inherited = state.activeActionId;
  const pending = inherited ? "" : state.pendingActionId || "";
  const started = performance.now();
  if (!inherited) state.activeActionId = pending || newActionId();
  if (pending) state.pendingActionId = "";
  const actionId = state.activeActionId;
  const control = state.clickedActionControl;
  state.clickedActionControl = null;
  const label = control && String(control.getAttribute("aria-label") || control.textContent || "").trim();
  const activity = control && control.id !== "displayStop" && label !== "STOP PROCESS" ? {label: label || "Working…", control} : null;
  if (activity) {
    workspaceActions.add(activity);
    control.setAttribute("aria-busy", "true");
  }
  renderProcessingStatus();
  try {
    const result = await action();
    auditEvent("browser-action", "completed", {action_id: actionId, request_status: "completed", elapsed_ms: performance.now() - started});
    return result;
  } catch (error) {
    auditEvent("browser-action", "failed", {severity: "error", action_id: actionId, request_status: "failed", elapsed_ms: performance.now() - started, error: error.message});
    setErrorStatus(error);
  } finally {
    if (activity) {
      workspaceActions.delete(activity);
      control.removeAttribute("aria-busy");
    }
    renderProcessingStatus();
    if (!inherited) state.activeActionId = "";
  }
}
const post = (path, value = {}, options = {}) => api(path, {...options, method: "POST", headers: {...options.headers, "Content-Type": "application/json"}, body: JSON.stringify(value)});

const processingKinds = new Set(["scan", "comp", "embed-album"]);
const processingIds = ["searchButton", "writeButton", "upscaleButton", "embedBatchButton", "embedAlbumButton", "embedAllAlbums",
  "musicbrainzButton", "clearBypassButton", "startStaged", "compReportButton"];
const processingTracks = "#fallbackReport .fallback-track, .fallback-library-track";
const processingControls = processingIds.map(id => "#" + id).join(", ") + ", " + processingTracks
  + ", :is(#musicbrainzReview,#compDecisionTools) button, [data-processing-control]";
let processingCommand = "";
let albumSearchActivity = null;
let coverActivity = null;

// Keep the original fetch alive until the server has set its stop signal.
// A STOP can arrive before the POST is registered, or just after it finished.
function directSearch(path, payload) {
  const searchId = newActionId(), controller = new AbortController();
  const activity = {searchId, controller, done: false};
  activity.result = post(path, {...payload, search_id: searchId},
    {signal: controller.signal, priority: "high"}).finally(() => { activity.done = true; });
  return activity;
}
function cancelDirectSearch(activity) {
  if (!activity || activity.done) return Promise.resolve();
  if (activity.stopping) return activity.stopping;
  const settled = activity.result.then(() => null, () => null);
  activity.stopping = (async () => {
    while (!activity.done) {
      try {
        const ack = await Promise.race([settled,
          post("/api/search/album/cancel", {search_id: activity.searchId}, {priority: "high"})]);
        if (ack?.cancelled) {
          activity.controller.abort();
          return;
        }
      } catch {
        // A failed cancellation is not acknowledgement. Wait for completion.
        await settled;
        return;
      }
      if (!activity.done) await Promise.race([settled, new Promise(resolve => setTimeout(resolve, 150))]);
    }
  })();
  return activity.stopping;
}
// A draft only ever owns pixels. The final ranked result supplies all source
// policy, release identity and (for Artist Albums) numbered prompt authority.
function incomingSearch() {
  if (state.launchStopping || state.queuedDecision || state.pendingAlbumSelection) return null;
  if (currentAlbumSearch() && albumSearchActivity.single && !albumSearchActivity.stopping)
    return {owner: albumSearchActivity, preview: albumSearchActivity.preview};
  const job = state.jobs.find(j => j.id === state.reviewJobId);
  if (job?.state === "running" && displayProfiles.ownsBatch(job) &&
      (!job.payload.album_ids?.length || job.payload.album_ids.includes(job.progress?.scan_preview?.album_id)))
    return {owner: job.id, preview: job.progress?.scan_preview};
  return null;
}
async function openIncomingAlbum(albumId, image) {
  const search = incomingSearch(), request = state.selectionRequest;
  if (state.incomingAlbum || !search || search.preview?.album_id !== albumId) return;
  const album = state.album?.id === albumId ? state.album :
    await api("/api/album?id=" + encodeURIComponent(albumId) + "&part=preview");
  const current = incomingSearch();
  if (current?.owner !== search.owner || current.preview?.album_id !== albumId ||
      state.incomingAlbum || state.selectionRequest !== request || album?.id !== albumId || album.fallback) return;
  const choices = current.preview.available || [];
  const selected = choices.find(item => item.image === image);
  if (!selected) return;
  if (state.album !== album) {
    ++state.selectionRequest;
    albumReadback?.abort();
    state.album = album;
    state.editorMode = "album";
    state.workspace = "find";
    if (album.embedded_meta === null) void loadEmbeddedDetails(album, state.selectionRequest);
  }
  cancelArtworkPreviewRender();
  resetFocusAdjustments();
  state.incomingAlbum = {owner: search.owner, queued: search.owner !== albumSearchActivity, albumId, request: state.selectionRequest};
  state.candidates = [...choices];
  state.sourceDiagnostics = [];
  state.compare.clear();
  resetCandidateFilters();
  updateSourceCounts("cover", choices);
  selectCandidate(selected, "cover");
  renderSources(); renderWorkspace(); renderProcessingStatus();
  displayProfiles.sync();
}
function updateIncomingAlbum() {
  const draft = state.incomingAlbum;
  if (!draft) return;
  const current = incomingSearch();
  if (current?.owner !== draft.owner || current.preview?.album_id !== draft.albumId) {
    // A waiting prompt is resolved below, against its final candidate list.
    const job = state.jobs.find(j => j.id === draft.owner);
    if (job?.state === "waiting" && !job.decision && job.id === state.reviewJobId &&
        job.progress?.prompt?.context?.album_id === draft.albumId) return;
    finishIncomingAlbum(draft.owner);
    renderCandidates(); renderReview(); displayProfiles.sync();
    return;
  }
  const choices = current.preview.available || [];
  if (!choices.length || (choices.length === state.candidates.length &&
      choices.at(-1).image === state.candidates.at(-1)?.image)) return;
  state.candidates = choices;
  updateSourceCounts("cover", choices);
  renderSources(); renderCandidates();
}
function finishIncomingAlbum(owner, albumId = "", candidates = []) {
  const draft = state.incomingAlbum;
  if (!draft || draft.owner !== owner) return null;
  if ($("candidateArtDialog").open) $("candidateArtDialog").close();
  state.incomingAlbum = null;
  if (state.album?.id !== draft.albumId) return null;
  const chosen = state.selectedCover;
  const final = draft.request === state.selectionRequest && albumId === draft.albumId &&
    chosen && !state.launchStopping && candidates.find(item =>
      item.image === chosen.image && item.source === chosen.source);
  state.candidates = state.album.candidates || [];
  state.selectedCover = draft.queued ? null : final || null;
  state.compare.clear();
  if (!final) {
    cancelArtworkPreviewRender();
    state.fx.album = {};
    delete state.fit.album;
    state.renderedPreview.album = state.upscalePreview = null;
  }
  return final || null;
}
function currentAlbumSearch() {
  return albumSearchActivity && albumSearchActivity.request === state.searchRequest
    && albumSearchActivity.albumId === state.album?.id;
}
function singleAlbumReviewOpen() {
  return state.editorMode === "album" && !state.queuedDecision && state.albumSearchActive
    && state.albumSearchAlbumId === state.album?.id;
}
function loadingSelectedRelease() {
  const decision = activeArtworkDecision();
  return decision?.kind === "musicbrainz-results" && Number.isInteger(decision.selectedResult)
    && !!decision.options?.[decision.selectedResult]?.artwork_preview_loading;
}
const workspaceActions = new Set();

function processingQueueJob() {
  const jobs = (state.jobs || []).filter(job => processingKinds.has(job.kind));
  const queuePaused = state.queueControls?.pause_after_album || state.queueControls?.pause_all_albums;
  return jobs.find(job => job.state === "running")
    || jobs.find(job => job.state === "waiting")
    || jobs.findLast(job => job.state === "queued" && (!queuePaused || job.kind !== "embed-album"));
}

function processingPromptReady(job) {
  const active = activeArtworkDecision();
  const decision = active?.scanReview || active;
  if (decision?.jobKind === "scan" && (job?.kind !== "scan" || state.reviewJobId !== job.id
      || !state.album?.id || decision.context?.album_id !== state.album.id
      || job.progress?.prompt?.context?.album_id !== state.album.id)) return false;
  return job?.state === "waiting" && !job.decision && !!job.progress?.prompt?.nonce
    && decision?.jobId === job.id && decision.nonce === job.progress.prompt.nonce;
}

function canOpenProcessingReview(job) {
  return job?.state === "waiting" && !job.decision && !!job.progress?.prompt?.nonce
    && state.reviewJobId !== job.id;
}

function processingBlocked(job = processingQueueJob()) {
  return !!(processingCommand || currentAlbumSearch() || loadingSelectedRelease() || state.writePending || state.queuedDecisionPending
    || state.launchActive || state.launchStopping || state.compBusy
    || (job && !processingPromptReady(job)));
}

function processingControlBlocked(control, blocked) {
  if (control.matches("#previousTrack, #nextTrack, " + processingTracks) && allTracksSearchId()) return false;
  if (state.incomingAlbum && control.id === "upscaleButton") return !!state.launchStopping;
  if (state.incomingAlbum && control.matches("#writeButton,#embedBatchButton,#embedAlbumButton")) return true;
  if (control.id === "searchButton" && (artistArtworkActive() || findingAlbumArt())) return false;
  if (["writeButton", "upscaleButton"].includes(control.id) && artistArtworkSelection()) return false;
  if (control.textContent === "STOP PROCESS") return false;
  if (control.matches(".fallback-track, .fallback-library-track")) return blocked || !!processingQueueJob();
  return blocked;
}

function albumBatchSummary(result) {
  result ||= {};
  const count = result.total ?? 0;
  const parts = [count + (count === 1 ? " album" : " albums")];
  if (result.verified_existing) parts.push(result.verified_existing + " verified locally");
  if (result.covered_pending) parts.push("Review existing cover · " + result.covered_pending);
  if (result.missing_releases) parts.push("Missing release · " + result.missing_releases);
  if (result.deferred_albums?.length) parts.push("Retry MusicBrainz · " + result.deferred_albums.length);
  return parts.join(" · ");
}
function processingJobResult(job) {
  const label = job.kind === "scan" ? "Artist Album review" : job.kind === "comp" ? "COMP work" : "Album embedding";
  const album = job.payload?.name;
  if (job.state === "failed") return ["Failed", job.error || `${label} failed`, "error"];
  if (job.state === "cancelled") return ["Stopped", [label, album].filter(Boolean).join(" · "), "idle"];
  if (job.state === "paused") return ["Paused", [label, album].filter(Boolean).join(" · "), "staged"];
  if (job.state === "staged") return ["Staged", album || "Album ready for Start Staged", "staged"];
  if (job.kind === "embed-album") return job.result?.verified
    ? ["Verified", completedEmbedStatusMessage(job), "done"] : ["Embedding finished", album || label, "idle"];
  if (job.kind === "scan") return ["Review finished", albumBatchSummary(job.result), "idle"];
  const result = job.result || {};
  if (result.unresolved || result.failed) return ["COMP needs review",
    [album, result.unresolved ? `${result.unresolved} unresolved` : "", result.failed ? `${result.failed} failed` : ""].filter(Boolean).join(" · "), "error"];
  return ["COMP finished", album || "Track processing finished", "idle"];
}

function setProcessingOutcome(label, detail, tone = "idle") {
  setStatus(detail, tone === "error" ? "error" : "ready", [label, detail, tone]);
}

function renderProcessingStatus() {
  syncAlbumMusicBrainzRetry();
  const phase = $("processingPhase");
  if (!phase) return;
  const job = processingQueueJob();
  const prompt = job?.progress?.prompt;
  const ready = processingPromptReady(job);
  const unopened = canOpenProcessingReview(job);
  const staged = (state.jobs || []).filter(item => item.kind === "embed-album" && item.state === "staged").length;
  const directAlbumSearch = currentAlbumSearch();
  const activity = state.launchStopping ? "Stopping processing…"
    : processingCommand || (state.queuedDecisionPending && !directAlbumSearch ? "Applying the current decision…" : "");
  const indexJob = activeIndexJob();
  const albumQueuePaused = state.queueControls?.pause_after_album || state.queueControls?.pause_all_albums;
  const pausedEmbeds = (state.jobs || []).filter(item => item.kind === "embed-album"
    && (item.state === "paused" || (albumQueuePaused && item.state === "queued"))).length;
  const workspaceAction = [...workspaceActions].at(-1);
  const progress = job?.progress || {};
  const total = Number(progress.total || (job?.kind === "embed-album" ? job?.payload?.tracks : 0) || 0);
  const count = total ? `${Number(progress.completed || 0)}/${total} ${job.kind === "scan" ? "Albums" : "tracks"}` : "";
  const subject = job?.kind === "scan" ? "Artist Album review" : job?.kind === "comp" ? "COMP track" : "Album embedding";
  const albumActivity = directAlbumSearch && (albumSearchActivity.message || albumSearchActivity.label);
  const artistSearch = artistArtworkActive() && state.artistArtSearch && state.artist;
  const progressText = state.statusType === "busy" ? state.statusMessage : "";
  const next = albumActivity ? ["In process", [albumActivity, state.album.name].filter(Boolean).join(" · "), "busy"]
    : activity ? ["In process", activity, "busy"]
    : artistSearch ? ["In process", artistSearchLabel(), "busy"]
    : loadingSelectedRelease() ? ["In process", "Loading MusicBrainz cover…", "busy"]
    : ready ? ["Your turn", [prompt.context?.track_title || prompt.context?.album, prompt.label].filter(Boolean).join(" · "), "choice"]
    : unopened ? ["Review waiting", [subject, prompt.context?.track_title || prompt.context?.album].filter(Boolean).join(" · "), "choice"]
    : job?.state === "waiting" ? ["In process", job.decision ? "Applying the current decision…" : "Loading the current review…", "busy"]
    : job?.state === "running" ? ["In process", [job.kind === "embed-album" ? job.payload?.name : "", progress.message || subject].filter(Boolean).join(" · "), "busy"]
    : job ? ["Queued", [subject, job.payload?.name].filter(Boolean).join(" · "), "busy"]
    : progressText ? ["In process", progressText, "busy"]
    : indexJob ? ["In process", indexJob.progress?.message || "Indexing the library…", "busy"]
    : processingBlocked(job) ? ["In process", workspaceAction?.label || "Processing artwork…", "busy"]
    : workspaceAction ? ["In process", workspaceAction.label, "busy"]
    : singleAlbumReviewOpen() && state.candidates.length ? ["Your turn", state.album.name + " · Choose album artwork", "choice"]
    : pausedEmbeds ? ["Paused", `${pausedEmbeds} Album job(s) · Resume in Album Track Embedding`, "staged"]
    : staged ? ["Ready to embed", "Start Staged in Album Track Embedding", "staged"]
    : ["Ready", "No active work", "idle"];
  const [lastLabel, lastDetail, tone] = state.processingOutcome || ["Last result", "No processing results yet", "idle"];
  const notice = state.workspaceNotice;
  const workspaceText = notice?.message && ![next[1], lastDetail].includes(notice.message)
    ? notice.message : "";
  const counts = [count, staged ? `${staged} staged` : ""].filter(Boolean).join(" · ");
  const parts = [[phase, next[0]], [$("processingDetail"), next[1]], [$("processingCount"), counts],
    [$("statusText"), workspaceText || "No workspace updates"],
    [$("processingOutcomeLabel"), lastLabel], [$("processingOutcome"), lastDetail]];
  for (const [element, value] of parts) {
    if (element.textContent !== value) { element.textContent = value; element.title = value; }
  }
  const working = next[2] === "busy";
  $("status").classList.toggle("busy", working);
  $("status").classList.toggle("error", state.statusType === "error");
  const dialogResult = $("dialogBody")?.querySelector(".operation-result-title")?.textContent;
  for (const id of ["status", "dialogActivity", "settingsStatusPreview"]) {
    const bar = $(id);
    if (!bar) continue;
    const visibleNotice = id === "dialogActivity" && dialogResult === workspaceText ? "" : workspaceText;
    // Mild has space for only one secondary line. While working, favor
    // the editor event over an unrelated earlier result.
    const showOutcome = state.processingOutcome && (!visibleNotice || (!working && state.showLastResult));
    const values = {tone: next[2], notice: visibleNotice ? notice.type : "ready", outcome: tone,
      working: String(working), summary: showOutcome ? "outcome" : "workspace"};
    for (const [key, value] of Object.entries(values))
      if (bar.dataset[key] !== value) bar.dataset[key] = value;
    if (id !== "status") {
      const text = [[next[0], next[1], counts].filter(Boolean).join(" · "), visibleNotice, [lastLabel, lastDetail].join(" · ")];
      for (const [index, value] of text.entries()) {
        const line = bar.children[index];
        if (line.textContent !== value) { line.textContent = value; line.title = value; }
      }
    }
  }
  const blocked = processingBlocked(job);
  const setBlocked = (control, value) => {
    if (value && control.getAttribute("aria-disabled") !== "true") control.setAttribute("aria-disabled", "true");
    else if (!value && control.hasAttribute("aria-disabled")) control.removeAttribute("aria-disabled");
  };
  // Resolve fixed controls by ID. The dynamic selectors stay scoped to
  // their own panes so they don't walk the whole report on each poll.
  const update = control => {
    if (control) setBlocked(control, processingControlBlocked(control, blocked));
  };
  for (const id of processingIds) update($(id));
  for (const id of ["musicbrainzReview", "compDecisionTools"]) $(id)?.querySelectorAll("button").forEach(update);
  document.querySelectorAll("[data-processing-control]").forEach(update);
  if (compRowView && !$("reportSummary").hidden) syncReportWheel();
  // All track buttons share a lock. Never rescan the job history per row.
  const tracksBlocked = (blocked || !!job) && !allTracksSearchId();
  if (tracksBlocked !== trackControlsBlocked) {
    trackControlsBlocked = tracksBlocked;
    document.querySelectorAll(processingTracks).forEach(row => setBlocked(row, tracksBlocked));
  }
}

async function runProcessingCommand(message, action) {
  if (processingBlocked()) return;
  processingCommand = message;
  renderProcessingStatus();
  try { return await action(); }
  finally {
    processingCommand = "";
    renderProcessingStatus();
  }
}

document.addEventListener("click", event => {
  const control = event.target.closest?.("button");
  if (control && control.textContent !== "STOP PROCESS" && !(control.id === "searchButton" && (state.artistArtSearch || findingAlbumArt()))
      && (control.getAttribute("aria-busy") === "true"
    || (control.matches(processingControls) && processingControlBlocked(control, processingBlocked())))) {
    event.preventDefault();
    event.stopImmediatePropagation();
  }
}, true);

function actionButton(label, action, host = $("dialogBody")) {
  const button = node("button", "operation-button", label); button.type = "button";
  button.addEventListener("click", () => runAction(async () => {
    button.disabled = true;
    try { await action(); } finally { button.disabled = false; }
  })); host.append(button); return button;
}
function field(host, title, value = "", type = "text") {
  const label = node("label", "setting-field"); label.append(node("span", "", title));
  const input = node(type==='mode'?'select':'input');
  if(type==='mode') for(const [key,title] of [['read','Read · preview artwork'],['write','Live Write · save artwork and tags']]) {const option=node('option','',title);option.value=key;input.append(option);}
  else input.type = type;
  input.value = value; label.append(input); host.append(label); return input;
}
function dialog(title, kind = "") {
  stagedAlbumReview = null;
  $("dialogTitle").textContent = title; clear($("dialogBody"));
  $("workspaceDialog").classList.toggle("settings-dialog", kind === "settings");
  if (!$("workspaceDialog").open) $("workspaceDialog").showModal();
  return $("dialogBody");
}
async function sessionStatus() {
  const status = await api("/api/status"); state.csrf = status.csrf; state.server = status;
  state.mediaStatePolicy = status.media_state_policy || null;
  state.compReportPolicy = status.comp_report_policy || null;
  applyMediaStatePolicyPalette();
  applyDatabaseMonitor(status.database_monitor);
  state.compRepairEnabled = !!status.comp_repair; return status;
}
function applyDatabaseMonitor(monitor = null) {
  const resolved = monitor || {backend: "current", health: "current", text: "Current", description: "Standalone database", color: "#32dda0"};
  state.databaseMonitor = resolved;
  const badge = $("selectedQuality");
  if (!badge) return;
  badge.textContent = resolved.text || "Current";
  badge.title = resolved.description || "Database status";
  badge.dataset.backend = resolved.backend || "current";
  badge.dataset.health = resolved.health || "current";
  badge.style.setProperty("--database-monitor-color", resolved.color || "#32dda0");
  badge.classList.add("database-monitor");
  badge.classList.toggle("database-monitor-refreshable", ["available", "broken"].includes(resolved.health));
  badge.classList.remove("comp-thumb-ready");
  scheduleDatabaseMonitorPoll();
}
async function refreshDatabaseMonitor() {
  if (!["available", "broken"].includes(state.databaseMonitor?.health)) return;
  const status = await api("/api/status?refresh_database_monitor=1");
  applyPolledStatus(status);
  applyDatabaseMonitor(status.database_monitor);
}
let databaseMonitorTimer = null;
let databaseMonitorPollMilliseconds = 0;
let databaseMonitorClickBound = false;
function applyPolledStatus(status) {
  state.server = {...(state.server || {}), ...status};
}
function scheduleDatabaseMonitorPoll() {
  const pollMilliseconds = Number(state.databaseMonitor?.poll_seconds) * 1000;
  if (!Number.isFinite(pollMilliseconds) || pollMilliseconds <= 0) return;
  if (!databaseMonitorClickBound) {
    $("selectedQuality")?.addEventListener("click", () => runAction(refreshDatabaseMonitor));
    databaseMonitorClickBound = true;
  }
  if (databaseMonitorTimer !== null && databaseMonitorPollMilliseconds === pollMilliseconds) return;
  if (databaseMonitorTimer !== null) window.clearInterval(databaseMonitorTimer);
  databaseMonitorPollMilliseconds = pollMilliseconds;
  databaseMonitorTimer = window.setInterval(async () => {
    try {
      const status = await api("/api/status");
      applyPolledStatus(status);
      applyDatabaseMonitor(status.database_monitor);
    } catch (_error) {
      applyDatabaseMonitor({backend: "postgres", health: "broken", text: "Postgres", description: "Connection broken", color: "#ff5268"});
    }
  }, pollMilliseconds);
}
async function initialize() {
  const status = await sessionStatus();
  if (!status.authenticated) {
    showAuthentication(status);
    return;
  }
  document.body.className = "authenticated";
  if (status.setup_required) { await openSettings(); setStatus("Complete WebGUI setup"); return; }
  sharedAlbumCategorySnapshot = status.album_category_revision ?? null;
  const settings = await api("/api/settings");
  applyGraphicalEnhancement(settings.config.webgui_ui?.enhancement);
  applyStatusBarPreferences(settings.config.webgui_ui?.status_bar);
  state.artworkRange = {...state.artworkRange, ...(settings.config.range || {})};
  state.sourceOrder = [...(settings.config.sources?.cover_sources || [])];
  state.sourcePolicies = {...(settings.config.source_policies || {})};
  state.artistSourceEnabled = Array.from(ARTIST_IMAGE_SOURCES).filter(key => artistSourceConfigured(key));
  state.enabledSources = state.sourceOrder.filter(key=>!settings.config.sources?.exclude_cover_sources?.includes(key) && settings.config.source_policies?.[key]?.enabled!==false);
  renderAll();
  scheduleDatabaseMonitorPoll();
  // The workspace is display:none until authentication succeeds.  Restore
  // saved panel dimensions only after it has measurable width and height.
  requestAnimationFrame(() => { restoreLayout(); fitReviewToViewport(); });
  await loadLibrary(); await pollJobs();
  const migration = status.database_migration || {};
  const recommendations = Array.isArray(migration.recommendations) ? migration.recommendations : [];
  if (recommendations.length) {
    setStatus(`PostgreSQL ${migration.application_version || ""} · schema v${migration.current} · ${recommendations.join(" · ")}`, "error");
  } else if (Array.isArray(migration.applied) && migration.applied.length) {
    const pruned = Number(migration.cleanup?.pre_v3_audit || 0);
    setStatus(`PostgreSQL ${migration.application_version || ""} · schema automatically upgraded to v${migration.current} · applied ${migration.applied.join(", ")}${pruned ? ` · removed ${pruned} pre-v3 diagnostic records` : ""}`);
  }
  if (settings.artist_separator_warning) setStatus(settings.artist_separator_warning, "error");
  // Show the last completed check immediately and defer the fresh inventory
  // probe until the first interactive Artist load has settled.
  void checkLibraryChanges().catch(libraryChangeProbeFailed);
  scheduleLibraryChangeProbe(LIBRARY_CHANGE_STARTUP_MS);
}
function showAuthentication(status) {
  document.body.className = "auth-required";
  $("adminSetupForm").hidden = !status.admin_setup_required;
  $("loginForm").hidden = status.admin_setup_required;
  $("passwordRecoveryForm").hidden = true;
  $("authTitle").textContent = status.admin_setup_required ? "Create the SPLINED administrator" : "Sign in to SPLINED";
  $("authMessage").textContent = status.admin_setup_required
    ? "Create the first administrator. The deployment's WebGUI token authorizes enrollment and future password recovery but is not stored in PostgreSQL."
    : "Enter the saved administrator username and password.";
  $("authError").textContent = "";
  (status.admin_setup_required ? $("setupUsername") : $("loginUsername")).focus();
}
function showPasswordRecovery() {
  $("adminSetupForm").hidden = true; $("loginForm").hidden = true; $("passwordRecoveryForm").hidden = false;
  $("authTitle").textContent = "Reset the SPLINED administrator password";
  $("authMessage").textContent = "Enter the administrator username, a new password, and the existing deployment WebGUI token. The token is validated from the container environment and is not changed or stored in PostgreSQL.";
  $("authError").textContent = ""; $("recoveryUsername").value ||= $("loginUsername").value; $("recoveryUsername").focus();
}
async function submitAuthentication(path, payload) {
  $("authError").textContent = "";
  try {
    await post(path, payload);
    $("setupPassword").value = ""; $("setupConfirmation").value = ""; $("setupToken").value = ""; $("loginPassword").value = "";
    await initialize();
  } catch (error) {
    $("authError").textContent = error.message;
  }
}
async function submitPasswordRecovery(payload) {
  $("authError").textContent = "";
  try {
    await post("/api/admin/recover", payload);
    $("recoveryPassword").value = ""; $("recoveryConfirmation").value = ""; $("recoveryToken").value = "";
    const status = await sessionStatus(); showAuthentication(status); $("loginUsername").value = payload.username;
    $("authMessage").textContent = "Administrator password reset. Sign in with the new password."; $("loginPassword").focus();
  } catch (error) {
    $("recoveryPassword").value = ""; $("recoveryConfirmation").value = ""; $("recoveryToken").value = "";
    $("authError").textContent = error.message;
  }
}
let libraryChangePollTimer = null;
let libraryChangeProbeTimer = null;
let libraryChangePolling = null;
let libraryChangePollAttempt = 0;
const LIBRARY_CHANGE_HOURLY_MS = 60 * 60 * 1000;
const LIBRARY_CHANGE_STARTUP_MS = 10000;
const LIBRARY_CHANGE_POLL_DELAYS_MS = [1000, 2000, 4000, 8000, 15000];
function interactiveLifecycleWorkActive() {
  return !!state.launchActive || !!state.writePending || !!state.libraryLoading
    || (state.jobs || []).some(job => ["scan", "comp", "embed-album", "index"].includes(job.kind)
      && ["queued", "running", "waiting"].includes(job.state));
}
function libraryChangeProbeFailed(error) {
  libraryChangePollTimer = null;
  state.libraryChanges = {...(state.libraryChanges || {}), checking: false};
  libraryChangePollAttempt = 0;
  auditEvent("library-change-check", "failed", {severity: "warning", error: error.message});
}
function scheduleLibraryChangePoll() {
  if (libraryChangePollTimer !== null) return;
  const delay = LIBRARY_CHANGE_POLL_DELAYS_MS[
    Math.min(libraryChangePollAttempt, LIBRARY_CHANGE_POLL_DELAYS_MS.length - 1)
  ];
  libraryChangePollAttempt += 1;
  // Keep one completion poll, but back it off so a long-running probe cannot
  // produce a permanent one-second request loop beside interactive work.
  libraryChangePollTimer = setTimeout(async () => {
    libraryChangePollTimer = null;
    if (!state.libraryChanges?.checking) return;
    try { await checkLibraryChanges(); } catch (error) { libraryChangeProbeFailed(error); }
  }, delay);
}
function renderApplyLibraryChanges() {
  const changes = state.libraryChanges || {};
  const {added = 0, moved = 0, removed = 0} = changes.membership || {};
  const total = added + moved + removed;
  const button = $("applyLibraryChanges");
  button.hidden = !total;
  button.disabled = Boolean(state.libraryApplyPending || activeIndexJob());
  button.textContent = total ? `Apply Library Changes (${total})` : "Apply Library Changes";
  button.title = total ? `${added} added · ${moved} moved · ${removed} deleted` : "";
}
async function checkLibraryChanges() {
  if (libraryChangePolling) return libraryChangePolling;
  const task = (async () => {
    const changes = await api("/api/library/changes");
    state.libraryChanges = changes;
    renderApplyLibraryChanges();
    if (changes.checking) scheduleLibraryChangePoll();
    else libraryChangePollAttempt = 0;
    return changes;
  })();
  libraryChangePolling = task;
  try { return await task; }
  finally { if (libraryChangePolling === task) libraryChangePolling = null; }
}
function reconcileVisibleJobs() {
  if (!document.hidden && state.libraryReady && document.body.classList.contains("authenticated") && !jobsPolling)
    void pollJobs(false).catch(setErrorStatus);
}
document.addEventListener("visibilitychange", () => {
  reconcileVisibleJobs();
  // Refresh immediately when returning to the workspace while retaining the
  // background completion poll as the authoritative busy-state cleanup.
  if (!document.hidden && state.libraryChanges?.checking) {
    if (libraryChangePollTimer !== null) clearTimeout(libraryChangePollTimer);
    libraryChangePollTimer = null;
    void checkLibraryChanges().catch(libraryChangeProbeFailed);
  }
});
async function requestLibraryChangeProbe() {
  libraryChangePollAttempt = 0;
  await post("/api/library/check-changes");
  await checkLibraryChanges();
}
function scheduleLibraryChangeProbe(delay = LIBRARY_CHANGE_HOURLY_MS) {
  if (libraryChangeProbeTimer !== null) return;
  libraryChangeProbeTimer = setTimeout(async () => {
    libraryChangeProbeTimer = null;
    if (interactiveLifecycleWorkActive() || state.libraryChanges?.checking) {
      scheduleLibraryChangeProbe(LIBRARY_CHANGE_STARTUP_MS);
      return;
    }
    try {
      await requestLibraryChangeProbe();
    } catch (error) {
      libraryChangeProbeFailed(error);
    } finally {
      scheduleLibraryChangeProbe();
    }
  }, delay);
}

let libraryReviewRequest = 0;
async function refreshLibraryView(options) {
  const selection = state.selectionRequest;
  const artistId = state.artist?.id;
  const albumId = state.album?.id;
  await loadLibrary(state.libraryMode === "artists" ? $("artistSearch").value : $("albumSearch").value, options);
  if (selection !== state.selectionRequest) return;
  if (artistId) {
    try {
      const overview = await api("/api/artist/overview?id=" + encodeURIComponent(artistId));
      if (selection !== state.selectionRequest) return;
      state.artist = overview.artist;
      state.artistMetadata = overview.metadata || state.artistMetadata;
      state.compAlbums = overview.comp_albums || [];
      if (!state.compReportVisible) state.compGroups = [];
    } catch (error) {
      if (selection !== state.selectionRequest) return;
      if (error.httpStatus !== 404) throw error;
      state.artist = null; state.artistMetadata = null; state.compAlbums = [];
    }
  }
  if (albumId) {
    try {
      const album = await api("/api/album?id=" + encodeURIComponent(albumId));
      const tracks = state.editorMode === "fallback" ? await api("/api/fallback/tracks?id=" + encodeURIComponent(albumId)) : null;
      if (selection !== state.selectionRequest) return;
      state.album = album;
      if (tracks) {
        const key = state.fallbackTrack?.key;
        state.fallbackTracks = tracks.sort(compareCompTrackFiles);
        state.fallbackTrack = state.fallbackTracks.find(track => track.key === key) || null;
      }
    } catch (error) {
      if (selection !== state.selectionRequest) return;
      if (error.httpStatus !== 404) throw error;
      state.album = null; state.fallbackTrack = null; state.fallbackTracks = [];
    }
  }
  if (state.artist && typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
  renderLibrary(); renderHero(); renderReview();
}
function componentPayload(kind, imageURL, extra = {}) {
  const target = kind === "cover" ? "album" : kind;
  const fit = (target === "album" || target === "comp") && state.fit[target] && typeof artEditor !== "undefined"
    ? artEditor.placement(target) : state.fit[target];
  return {kind, image: imageURL, adjustments: state.fx[target] || {},
    package_adjustments: state.themedPackaging ? state.fx.package : {}, fit, ...extra};
}
function compContextActive() {
  return activeArtworkDecision()?.jobKind === "comp" || state.editorMode === "fallback"
    || state.editorMode === "artist" && state.compReportVisible;
}
function compTargetScope() {
  const decision = activeArtworkDecision();
  if (decision?.jobKind === "comp") {
    return {
      artist_id: String(decision.payload?.artist_id || ""),
      album_id: String(decision.context?.album_id || decision.payload?.album_id || ""),
      track_key: String(decision.context?.track_key || (decision.payload?.track_keys?.length === 1 ? decision.payload.track_keys[0] : "")),
    };
  }
  if (state.editorMode === "artist" && state.compReportVisible) return {
    artist_id: String(state.artist?.id || ""), album_id: String(state.compTrack?.albumId || ""), track_key: String(state.compTrack?.key || ""),
  };
  return {artist_id: "", album_id: String(state.album?.id || ""), track_key: String(state.fallbackTrack?.key || "")};
}
function compCandidateSource() {
  // Hover is display-only. Prepare and embed the same explicit selection.
  return compContextActive() ? editableArtworkSource() : "";
}
function compThumbnailOwner() {
  const decision = activeArtworkDecision();
  return JSON.stringify({
    ...compTargetScope(),
    job: decision?.jobId || "",
    nonce: decision?.nonce || "",
    candidate: compCandidateSource() || "",
    release: decision?.options?.[decision.selectedResult]?.id || "",
    fit: state.fit?.comp && artEditor.placement("comp"),
    adjustments: state.fx.comp || {},
    upscale: !!state.upscalePreview,
  });
}
function activeCompPrepared() {
  if (artistArtworkSelection()) return null;
  if (state.pendingCompWrite?.preview && (!activeArtworkDecision() || state.pendingCompWrite.owner === compThumbnailOwner())) return state.pendingCompWrite.preview;
  return state.compThumbnailPreview?.owner === compThumbnailOwner() ? state.compThumbnailPreview : null;
}
function invalidateCompThumbnail() {
  state.compThumbnailPreview = null;
}
function finishQueuedCompWrite(job) {
  if (state.pendingCompWrite?.jobId !== job.id) return;
  if (typeof displayProfiles !== "undefined" && displayProfiles.adaptive() &&
      (job.state === "done" || job.state === "waiting" &&
       job.progress?.prompt?.nonce !== state.pendingCompWrite.nonce)) {
    state.fx.comp = {};
    delete state.fit.comp;
  }
  clearCompDerivedPreview();
}
function autoCompThumbnail(decision) {
  if (decision?.jobKind !== "comp" || !$("taskReport") || decision !== activeArtworkDecision() ||
      state.pendingCompWrite || !editableArtworkSource() || activeCompPrepared()) return;
  const owner = compThumbnailOwner();
  setStatus("Sizing COMP thumbnail to the configured dimensions…", "busy");
  prepareCompThumbnail({announce:false}).then(result => {
    if (result && result.owner === compThumbnailOwner() && !state.pendingCompWrite)
      setStatus("COMP preview · " + result.width + " × " + result.height + " · ready to edit or embed", "ready");
  }).catch(error => {
    if (owner === compThumbnailOwner() && !state.pendingCompWrite) setErrorStatus(error);
  });
}
let pendingCompThumbnail;
async function prepareCompThumbnail({announce = true} = {}) {
  if (!compContextActive()) throw new Error("Choose a COMP track first");
  const source = compCandidateSource(), scope = compTargetScope();
  if (!source || !scope.album_id || !scope.track_key) throw new Error("Choose COMP artwork and a track before preparing its thumbnail");
  const owner = compThumbnailOwner();
  const endpoint = scope.artist_id ? "/api/artist/comp-thumbnail-preview" : "/api/comp/thumbnail-preview";
  if (announce) setStatus("Preparing configured COMP thumbnail…", "busy");
  if (pendingCompThumbnail?.owner === owner) return pendingCompThumbnail.request;
  const request = renderCompThumbnail(owner, source, scope, endpoint, announce);
  pendingCompThumbnail = {owner, request};
  try { return await request; }
  finally { if (pendingCompThumbnail?.request === request) pendingCompThumbnail = null; }
}

async function renderCompThumbnail(owner, source, scope, endpoint, announce) {
  const payload = componentPayload("comp", source, {...scope, upscale: !!state.upscalePreview});
  if (payload.fit) await artEditor.fitCover(payload);
  if (owner !== compThumbnailOwner()) return null;
  const result = await postPreview(endpoint, payload);
  if (owner !== compThumbnailOwner() || state.pendingCompWrite) return null;
  if (!result?.image || !result.width || !result.height) throw new Error("COMP thumbnail preview unavailable");
  state.compThumbnailPreview = {...result, owner};
  state.pendingCompWrite = null;
  renderPanes(); renderReview();
  if (announce) setStatus(`Embedded Thumb Ready · ${result.width} × ${result.height} · no audio written`, "ready");
  return state.compThumbnailPreview;
}
function showSavedCover() {
  cancelArtworkPreviewRender();
  state.renderedPreview.album = state.upscalePreview = null;
  state.fx.album = {};
  state.albumMusicBrainzRetry = null;
  clearAlbumSearchSession();
  // Folder candidates are alphabetical. The freshly read canonical cover
  // is the saved image, even if another file sorts ahead of it.
  state.selectedCover = null;
  if (state.libraryMode !== "artists") renderHero();
  renderCandidates(); renderPanes(); renderReview();
}
function coverPayload() {
  if (!state.album) throw new Error("Choose an album first");
  const source = editableArtworkSource();
  if (!source) throw new Error("Select artwork before staging Album embedding");
  return componentPayload("cover", source,
    {album_id: state.album.id, upscale: !!state.upscalePreview});
}
// A numbered scan answer writes the original candidate. Edited artwork
// uses the existing cover writer once, then returns to that same prompt
// just as staging does, without enqueueing an embed or replaying a write.
async function writeReviewedCover(decision) {
  const request = state.selectionRequest, payload = coverPayload();
  // A direct MusicBrainz lookup can overlay a durable scan prompt.
  const scan = albumScanReview(decision, payload.album_id);
  const current = () => request === state.selectionRequest && state.album?.id === payload.album_id &&
    activeArtworkDecision() === decision && state.server?.mode === "write";
  if (payload.fit) await artEditor.fitCover(payload);
  if (scan) {
    const jobs = await api("/api/jobs");
    const job = jobs.find(item => item.id === scan.jobId);
    const prompt = job?.progress?.prompt;
    if (!current() || job?.state !== "waiting" || job.decision || !prompt?.nonce ||
        prompt.nonce !== scan.nonce ||
        prompt.context?.album_id !== payload.album_id) {
      await pollJobs();
      throw new Error("Album review changed. Check the current Album before writing.");
    }
  }
  if (!current()) return;
  await post("/api/artwork/cover", payload);
  if (!current()) return;
  if (scan) {
    state.queuedDecision = scan;
    state.reviewJobId = scan.jobId;
    return submitQueuedDecision("__batch_return__");
  }
  clearQueuedDecision();
  await refreshQueuedAlbumAfterSave();
  if (request !== state.selectionRequest || state.album?.id !== payload.album_id) return;
  showSavedCover();
  setStatus("Cover written · " + state.album.name);
  return "album";
}
async function writeArtwork() {
  if (state.incomingAlbum) return;
  if (!artistArtworkSelection() && state.pendingCompWrite?.jobId) return;
  if (compContextActive() && artEditor.squareEdited("comp") && !activeCompPrepared()) {
    // An edit may still be waiting for its debounced preview. Bind this
    // write to the final fitted, adjusted thumbnail for this exact track.
    cancelArtworkPreviewRender();
    const prepared = await prepareCompThumbnail({announce:false});
    if (!prepared || prepared !== activeCompPrepared())
      throw new Error("COMP artwork changed. Review the current Track before embedding.");
  }
  const decision = activeArtworkDecision();
  if (decision) {
    // An alternate release's candidates have no numeric index in the waiting
    // worker's original list. Write the chosen image once, then advance it.
    if (decision.jobKind === "scan" && (decision.alternateRelease || state.album?.candidates?.includes(decision.selected))) {
      if (!decision.selected?.image) throw new Error("Select artwork for this release");
      return writeReviewedCover(decision);
    }
    if (typeof artEditor !== "undefined" && state.editorMode === "album" && ($("artFit") || state.fit.album)) {
      const editedScan = decision.jobKind === "scan" && decision.selected &&
        (decision.selected.uploaded || artEditor.squareEdited("album"));
      const directCover = decision.jobKind === "direct-musicbrainz" && editableArtworkSource();
      if (editedScan || directCover) return writeReviewedCover(decision);
    }
    let fitted;
    if (decision.jobKind === "comp" && state.fit?.comp && artEditor.placement("comp")) {
      const payload = componentPayload("comp", editableArtworkSource());
      await artEditor.fitCover(payload);
      if (activeArtworkDecision() !== decision) throw new Error("COMP review changed. Check the current Track.");
      fitted = payload.image;
    }
    if (decision.selected?.uploaded) {
      if (decision.jobKind !== "comp") {
        if (decision.jobKind === "scan") return stageAlbumOnce();
        state.selectedCover = decision.selected;
        clearQueuedDecision();
        return writeArtwork();
      }
      const prepared = activeCompPrepared();
      const value = JSON.stringify({
        action: "webgui-embed-upload",
        artwork: {image: fitted || decision.selected.image, uploaded: true,
          adjustments: state.fx.comp || {}, upscale: !!state.upscalePreview,
          ...(prepared ? {prepared_id: prepared.prepared_id, prepared_sha256: prepared.sha256} : {})},
      });
      state.pendingCompWrite = {preview: prepared, owner: prepared?.owner, jobId: decision.jobId, nonce: decision.nonce};
      await submitQueuedDecision(value, {embeddingComp: true});
      return;
    }
    // Hover changes only the preview.  A write must stay bound to the row the
    // user explicitly selected, even if the pointer has since crossed another
    // SELECT EXISTING row.
    const existing = Number.isInteger(decision.selectedExisting)
      ? decision.existingArtwork?.[decision.selectedExisting] || null
      : null;
    if (decision.jobKind === "comp" && decision.kind === "musicbrainz-results" && existing?.image
      && Number.isInteger(decision.selectedExisting)) {
      const prepared = typeof activeCompPrepared === "function" ? activeCompPrepared() : null;
      const value = JSON.stringify({
        ...(existing.candidateNumber
          ? {action: "webgui-embed-candidate", number: existing.candidateNumber, source_image: existing.image}
          : {action: "webgui-embed-existing", number: decision.selectedExisting + 1}),
        artwork: {image: fitted || existing.image, adjustments: state.fx.comp || {}, upscale: !!state.upscalePreview,
          ...(prepared ? {prepared_id: prepared.prepared_id, prepared_sha256: prepared.sha256} : {})},
      });
      state.pendingCompWrite = {preview: prepared, owner: prepared?.owner, jobId: decision.jobId, nonce: decision.nonce};
      await submitQueuedDecision(value, {embeddingComp: true});
      return;
    }
    if (decision.jobKind === "comp" && decision.kind === "musicbrainz-results"
      && Number.isInteger(decision.selectedResult)) {
      const release = decision.options?.[decision.selectedResult];
      const releaseArtwork = musicBrainzArtworkSource(release);
      if (!releaseArtwork) throw new Error("The selected MusicBrainz Album has no preview artwork");
      const prepared = typeof activeCompPrepared === "function" ? activeCompPrepared() : null;
      const value = JSON.stringify({
        action: "webgui-embed-release", number: decision.selectedResult + 1,
        artwork: {image: fitted || releaseArtwork,
          adjustments: state.fx.comp || {}, upscale: !!state.upscalePreview,
          ...(prepared ? {prepared_id: prepared.prepared_id, prepared_sha256: prepared.sha256} : {})},
      });
      state.pendingCompWrite = {preview: prepared, owner: prepared?.owner, jobId: decision.jobId, nonce: decision.nonce};
      await submitQueuedDecision(value, {embeddingComp: true});
      return;
    }
    const candidate = decision.selected;
    if (!candidate) throw new Error("Preview a queued candidate before choosing it");
    const prepared = decision.jobKind === "comp" && typeof activeCompPrepared === "function" ? activeCompPrepared() : null;
    const value = decision.jobKind === "comp"
      ? JSON.stringify({
        action: "webgui-embed-track", number: candidate.queueValue,
        artwork: {image: fitted || candidate.image, adjustments: state.fx.comp || {}, upscale: !!state.upscalePreview,
          ...(prepared ? {prepared_id: prepared.prepared_id, prepared_sha256: prepared.sha256} : {})},
      })
      : candidate.queueValue;
    if (decision.jobKind === "comp")
      state.pendingCompWrite = {preview: prepared, owner: prepared?.owner, jobId: decision.jobId, nonce: decision.nonce};
    await submitQueuedDecision(value, {embeddingComp: decision.jobKind === "comp"});
    return;
  }
  const artistComp = state.editorMode === "artist" && state.compReportVisible;
  const fullComp = state.editorMode === "fallback";
  if (artistComp || fullComp) {
    const selectedScope = currentCompSelectionScope();
    const keepEditor = usesAllTracksEditor();
    const track = artistComp ? state.compTrack : state.fallbackTrack;
    const image = uploadedCompArtwork()?.image || track?.image;
    if (!track || !image) throw new Error("Select a COMP track with artwork before embedding it");
    const scope = {
      album_id: artistComp ? track.albumId : state.album?.id || "",
      track_key: track.key,
      upscale: !!state.upscalePreview,
    };
    if (artistComp) scope.artist_id = state.artist?.id || "";
    const endpoint = artistComp ? "/api/artist/comp-embed" : "/api/comp/embed";
    const prepared = typeof activeCompPrepared === "function" ? activeCompPrepared() : null;
    if (prepared) Object.assign(scope, {prepared_id: prepared.prepared_id, prepared_sha256: prepared.sha256});
    if (prepared) state.pendingCompWrite = {preview: prepared, owner: prepared.owner};
    setStatus("Embedding selected COMP artwork…", "busy");
    const payload = componentPayload("comp", image, scope);
    if (payload.fit) await artEditor.fitCover(payload);
    const result = await post(endpoint, payload);
    state.compUpload = null;
    assignVisibleCompTrackStatus(scope.album_id, scope.track_key, result);
    if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
    if (result.image) Object.assign(track, {image: result.image, width: result.width, height: result.height, bytes: result.bytes});
    await refreshVisibleCompTrackStatuses([{albumId: scope.album_id, trackKey: scope.track_key}]);
    if (result.musicbrainz_retry) offerUploadedCompRetry(scope.album_id, result);
    state.upscalePreview = null; state.renderedPreview.comp = null; state.fx.comp = {};
    if (state.fit) delete state.fit.comp;
    state.compThumbnailPreview = null; state.pendingCompWrite = null;
    if (typeof renderPanes === "function") renderPanes();
    if (typeof renderReview === "function") renderReview();
    const finished = result.completed && typeof displayProfiles !== "undefined"
      && displayProfiles.finishCompResults(selectedScope, keepEditor);
    setStatus(result.completed
      ? `Embedded COMP track · ${result.file} · ${result.width} × ${result.height}` + (finished ? " · COMP Report complete" : "")
      : result.musicbrainz_retry ? `Artwork embedded · ${result.musicbrainz_retry.message} · Retry verification without uploading again`
      : `Artwork embedded and verified · ${result.file} · authoritative IDs remain unresolved, so this track stays blue`,
      result.musicbrainz_retry ? "error" : "ready");
    return;
  }
  if (state.editorMode === "album") {
    setStatus("Writing selected cover…", "busy");
    const albumId = state.album.id, request = state.selectionRequest, payload = coverPayload();
    if (payload.fit) await artEditor.fitCover(payload);
    await post("/api/artwork/cover", payload);
    const updated = await api("/api/album?id=" + encodeURIComponent(albumId));
    if (request !== state.selectionRequest || state.album?.id !== albumId) return;
    state.album = updated;
    publishAlbumStatus(updated);
    if (state.artist?.albums) {
      if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
      refreshLibraryArtistRow(state.artist.id);
    }
    showSavedCover();
    setStatus("Cover written · " + state.album.name); return "album";
  }
  const editingCurrentPackage = state.editorMode === "artist" && state.workspace === "enhance" && state.radioCurrent;
  const editingThemedPackage = state.editorMode === "artist" && state.themedPackaging && state.radioArtist && state.radioBanner;
  const artwork = selectedArtistPreviewComponents(artistPreviewSnapshot());
  const editingParts = typeof artEditor !== "undefined" && artEditor.active();
  if (!editingParts && !state.selectedPortrait && !state.selectedBanner && !editingCurrentPackage && !editingThemedPackage
      && !artwork.some(component => component.upscale)) {
    enterArtistArt(); return;
  }
  const components = artwork.map(({kind, source, ...edits}) => componentPayload(kind, source, edits));
  if (!components.length) throw new Error("Choose the artist image or banner radio before writing");
  const artistId = state.artist.id;
  const artistName = state.artist.name;
  setStatus("Writing selected Artist Art…", "busy");
  const committed = editingParts ? await artEditor.prepare(components) : null;
  const result = await post("/api/artwork/artist", {artist_id: artistId, components});
  committed?.();
  const savedArtist = await api("/api/artist?id=" + encodeURIComponent(artistId));
  // A completed write belongs to the Artist captured when WRITE was pressed.
  // Navigation may continue while network storage flushes the package; never
  // apply that response to a different visible Artist.
  if (state.artist?.id !== artistId) {
    setStatus("Written for " + artistName + ": " + result.written.join(", "));
    return;
  }
  state.artist = savedArtist;
  if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
  const listedArtist = state.artists.find(artist => artist.id === state.artist.id);
  if (listedArtist) {
    listedArtist.portrait = state.artist.portrait;
    listedArtist.status = state.artist.status;
  }
  if (editingParts) {
    artistPreviewSignature = "";
    refreshLibraryArtistRow(artistId); renderHero(); renderPanes(); renderReview();
    setStatus("Written: " + result.written.join(", "));
    return "art";
  }
  state.selectedPortrait = null; state.selectedBanner = null; state.renderedPreview = {};
  state.artistUpscaleSources = {};
  state.fx.current = {}; state.fx.artist = {}; state.fx.banner = {};
  state.fit.artist = {zoom: 1, x: 0, y: 0}; state.fit.banner = {zoom: 1, x: 0, y: 0};
  refreshLibraryArtistRow(state.artist.id); renderHero(); renderPanes(); renderReview(); setStatus("Written: " + result.written.join(", "));
}
function unchangedCompPreview() {
  return compContextActive() && !activeArtworkDecision() && !uploadedCompArtwork() &&
    !artEditor.squareEdited("comp");
}
async function writeArtworkOnce() {
  if (unchangedCompPreview()) return;
  const pending = artistArtworkSelection() ? "artistArtWritePending" : "writePending";
  if (state[pending]) {
    setStatus("Artwork write is already in progress", "busy");
    return;
  }
  state[pending] = true;
  renderReview();
  const request = state.selectionRequest;
  let written;
  try { written = await writeArtwork(); }
  catch (error) {
    if (pending === "writePending" && (state.pendingCompWrite?.jobId || state.pendingCompWrite?.preview))
      clearCompDerivedPreview();
    throw error;
  }
  finally {
    state[pending] = false;
    // A fast local embed can refresh the report before the write lock clears.
    if (request === state.selectionRequest && (state.compReportVisible || state.editorMode === "fallback")) renderHero();
    renderReview();
  }
  if (written && typeof displayProfiles !== "undefined") displayProfiles.written(written, request);
}
const previewReview = renderReview;
renderReview = function () {
  previewReview();
  const entry = state.editorMode === "artist" && state.workspace !== "enhance" && !state.compReportVisible && !state.selectedPortrait && !state.selectedBanner;
  const writable = state.server?.mode === "write";
  const currentPackage = state.editorMode === "artist" && state.workspace === "enhance" && state.radioCurrent
    && !!(state.selectedPortrait?.image || state.selectedBanner?.image || state.artist?.portrait || state.artist?.banner);
  const writeUnavailable = entry ? !state.artist : !writable || (state.editorMode === "album" ? !editableArtworkSource()
    : state.editorMode === "fallback" ? !editableArtworkSource() : state.compReportVisible ? !editableArtworkSource() : !(currentPackage || (state.radioArtist && (state.selectedPortrait || state.artist?.portrait)) || (state.radioBanner && (state.selectedBanner || state.artist?.banner))));
  const artistArtwork = artistArtworkSelection();
  const compWritePending = !artistArtwork && !!state.pendingCompWrite?.jobId;
  const writePending = artistArtwork ? state.artistArtWritePending : state.writePending;
  $("writeButton").disabled = writePending || compWritePending || writeUnavailable;
  const compContext = compContextActive();
  const staged = state.editorMode === "album" && albumEmbedIsStaged(state.album?.id);
  $("writeButton").textContent = compContext ? "EMBED Comp" : $("writeButton").textContent;
  if (writePending || compWritePending) $("writeButton").textContent = compContext ? "EMBEDDING…" : "WRITING…";
  $("embedBatchButton").textContent = "EMBED Batch";
  $("embedBatchButton").classList.add("action-purple");
  $("embedBatchButton").classList.remove("action-cyan");
  $("embedBatchButton").disabled = compContext || state.writePending
    || !writable || state.editorMode !== "album"
    || !(Number(state.album?.tracks) > 0) || !editableArtworkSource();
  $("embedBatchButton").classList.toggle("staged", staged);
  $("embedBatchButton").title = compContext ? "Album EMBED Batch is unavailable for track-scoped COMP artwork"
    : staged ? "Already staged; press again to confirm the existing queue entry" : "Write the cover and stage track embedding";
  const canSearchComp = compContext && !!compTargetScope().track_key
    && !!compTargetScope().album_id && !state.launchStopping;
  $("musicbrainzButton").disabled = state.writePending || compWritePending
    || (compContext ? !canSearchComp : !state.album || state.editorMode !== "album");
  $("clearBypassButton").hidden = !state.album || state.editorMode !== "album" || state.album.status !== "bypassed";
  $("clearBypassButton").disabled = !state.album || state.editorMode !== "album" || state.album.status !== "bypassed";
  $("writeNotice").textContent = "";
  const decision = activeArtworkDecision();
  if (decision) {
    const musicBrainzResults = decision.kind === "musicbrainz-results";
    const musicBrainzIndex = decision.kind === "musicbrainz-results"
      ? (Number.isInteger(decision.hoveredResult) ? decision.hoveredResult : decision.selectedResult) : null;
    const musicBrainz = Number.isInteger(musicBrainzIndex) ? decision.options?.[musicBrainzIndex] : null;
    const existing = musicBrainzExistingPreview(decision);
    const compCandidate = decision.jobKind === "comp" && !!(decision.selected || musicBrainzArtworkSource(musicBrainz) || existing?.image);
    $("upscaleButton").disabled = !editableArtworkSource()
      || decision.jobKind === "comp" && !compCandidate;
    $("writeButton").textContent = decision.jobKind === "comp"
      ? (compWritePending || state.writePending ? "EMBEDDING…" : "EMBED Comp") : "WRITE Cover";
    $("writeButton").disabled = state.writePending || compWritePending || !writable || (!decision.selected?.uploaded && (musicBrainzResults
      ? !(existing?.image && Number.isInteger(decision.selectedExisting))
        && !(musicBrainzArtworkSource(musicBrainz) && Number.isInteger(decision.selectedResult))
      : !decision.selected));
    if (decision.jobKind === "comp") $("embedBatchButton").disabled = true;
  }
  $("embedAlbumButton").hidden = compContext || state.editorMode !== "album";
  $("embedAlbumButton").disabled = $("embedBatchButton").disabled || !!state.queuedDecisionPending
    || $("compareCovers").checked || !!decision && $("writeButton").disabled;
  if (compContext && (state.writePending || compWritePending)) $("upscaleButton").disabled = true;
  if (unchangedCompPreview()) $("writeButton").disabled = true;
  if (state.incomingAlbum)
    $("writeButton").disabled = $("embedBatchButton").disabled = $("embedAlbumButton").disabled = true;
  $("writeButton").hidden = !!(compContext && !usesAllTracksEditor() && !decision &&
    unchangedCompPreview() && !writePending && !compWritePending);
  $("writeNotice").hidden = true;
  syncCandidateArt();
};
function configureMusicBrainzRetry(button, info, retry) {
  button.title = info.message;
  button.dataset.processingControl = "";
  const tick = () => {
    clearTimeout(button.retryTimer);
    if (!button.isConnected || button.hidden) return;
    const seconds = Math.max(0, Math.ceil(Number(info.retry_at || 0) - Date.now() / 1000));
    button.disabled = seconds > 0;
    button.textContent = seconds ? `MusicBrainz Retry (${seconds}s)` : "MusicBrainz Retry";
    if (button.id === "reportMusicBrainzRetry") syncReportWheel();
    if (seconds) button.retryTimer = setTimeout(tick, 1000);
  };
  tick();
  const start = () => {
    if (button.disabled || processingBlocked()) return;
    button.disabled = true;
    runAction(() => runProcessingCommand("Retrying MusicBrainz…", retry)).finally(() => {
      if (button.onclick === start) tick();
    });
  };
  button.onclick = start;
}

function syncAlbumMusicBrainzRetry() {
  const button = $("albumMusicBrainzRetry");
  if (!button) return;
  const pending = state.albumMusicBrainzRetry;
  if (!pending || !pending.current()) {
    button.hidden = true;
    state.albumMusicBrainzRetry = null;
    button.onclick = null;
    button.retryItem = null;
    clearTimeout(button.retryTimer);
    return;
  }
  if (!button.hidden && button.retryItem === pending) return;
  button.hidden = false;
  button.retryItem = pending;
  configureMusicBrainzRetry(button, pending.info, async () => {
    if (!pending.current()) return;
    const controller = new AbortController();
    state.launchActive = true;
    state.launchAbort = controller;
    try {
      await pending.retry(controller.signal);
    } catch (error) {
      if (error?.name !== "AbortError") throw error;
    } finally {
      if (state.launchAbort === controller) {
        state.launchAbort = null;
        state.launchActive = false;
        renderCandidateLaunchControl();
      }
    }
  });
}

async function postAlbumSearch(path, payload, id, request, signal, retry) {
  if (signal?.aborted) return;
  void cancelDirectSearch(coverActivity);
  state.albumMusicBrainzRetry = null;
  const activity = Object.assign(directSearch(path, payload), {request, albumId: id, message: "",
    single: !!payload.single_album,
    label: path === "/api/musicbrainz" && payload.advanced ? "Searching MusicBrainz…" : "Searching artwork sources…"});
  const stop = () => cancelDirectSearch(activity);
  signal?.addEventListener("abort", stop, {once: true});
  albumSearchActivity = activity;
  renderCandidateLaunchControl();
  renderProcessingStatus();
  if (activity.single) displayProfiles.sync();
  const poll = new AbortController();
  const pollProgress = async () => {
    if (poll.signal.aborted || request !== state.searchRequest || state.album?.id !== id) return;
    try {
      const {message, scan_preview} = await api("/api/search/album/progress?search_id=" + encodeURIComponent(activity.searchId), {signal: poll.signal});
      if (poll.signal.aborted || albumSearchActivity !== activity || !currentAlbumSearch()) return;
      activity.message = message || "";
      if (activity.single && scan_preview?.album_id === id) {
        activity.preview = scan_preview;
        updateIncomingAlbum();
        displayProfiles.sync();
      }
      renderProcessingStatus();
      // An empty notice ends the MB phase. Artwork downloads can still be running.
      if (activity.single || message !== "") timer = setTimeout(pollProgress, 1000);
    } catch (error) {
      if (!poll.signal.aborted) auditEvent("album-search-progress", "unavailable", {severity: "warning", error: error.message});
    }
  };
  let timer = setTimeout(pollProgress, 1000);
  const current = () => !signal?.aborted && request === state.searchRequest && state.album?.id === id && !compContextActive();
  const offerRetry = info => {
    if (info && current()) state.albumMusicBrainzRetry = {info, current, retry};
  };
  try {
    const result = await activity.result;
    if (activity.stopping) return;
    finishIncomingAlbum(activity, id, result.candidates);
    offerRetry(result.musicbrainz_retry);
    return result;
  } catch (error) {
    if (activity.stopping) return;
    offerRetry(error.musicbrainzRetry);
    throw error;
  } finally {
    signal?.removeEventListener("abort", stop);
    clearTimeout(timer);
    poll.abort();
    if (albumSearchActivity === activity) {
      if (state.incomingAlbum?.owner === activity) {
        finishIncomingAlbum(activity);
        renderCandidates(); renderReview();
      }
      albumSearchActivity = null;
      renderCandidateLaunchControl();
      renderProcessingStatus();
      if (activity.single) displayProfiles.sync();
    }
  }
}
async function searchAlbum(releaseId = null, signal = null, review = null, retry = false) {
  if (!state.album) return;
  const id = state.album.id, request = ++state.searchRequest;
  clearAlbumSearchSession(false);
  state.sourceDiagnostics = []; state.quickCandidateSource = null;
  setStatus("Searching configured artwork sources…", "busy");
  const result = await postAlbumSearch("/api/search/album", {
    id, release_id: releaseId, musicbrainz_retry: retry, single_album: !releaseId && !review,
  },
    id, request, signal, retrySignal => {
      if (!review || activeArtworkDecision() === review) return searchAlbum(releaseId, retrySignal, review, true);
    });
  if (!result || request !== state.searchRequest || state.album?.id !== id) return;
  if (review) {
    if (state.queuedDecision !== review || (review.scanReview && !processingPromptReady(processingQueueJob()))) return;
    if (!result.candidates.length) {
      setProcessingOutcome("Album artwork", ["No artwork found for this release · select another Album",
        ...artworkWarningSummary(result.warnings)].join(" · "), "error");
      return;
    }
    const choice = appliedAlbumChoice();
    if (choice && choice.id === releaseId) {
      state.albumSearchChoice = {albumId: id, request: state.selectionRequest, choice};
    }
    if (review.scanReview) {
      state.queuedDecision = {...review.scanReview, alternateRelease: releaseId, selected: null};
      if (choice && review.scanReview.kind === "musicbrainz-results") {
        // Keep the worker's prompt nonce but display the selected edition's candidates.
        state.queuedDecision.kind = "candidates";
        state.queuedDecision.selectedResult = state.queuedDecision.hoveredResult = null;
      }
      state.upscalePreview = null;
      state.renderedPreview = {};
      delete state.fit.album;
      state.compare.clear();
      renderWorkspace();
    } else clearQueuedDecision();
    $("compareCovers").checked = false;
    $("taskChoices").scrollTop = 0;
  }
  presentAlbumCandidates(id, result, review);
};
async function findEditionArtwork(item, decision, signal = null) {
  if (!state.album || activeArtworkDecision() !== decision || (item && !state.candidates.includes(item))) return;
  const id = state.album.id, selection = state.selectionRequest, request = ++state.searchRequest;
  const edition = item?.itunes_album;
  const subject = edition?.title || "iTunes NL · " + state.album.name;
  setStatus("Searching artwork sources · " + subject, "busy");
  const payload = edition ? {id, itunes_album_id: edition.id} : {
    id, itunes_market: "NL", known_collections: [...new Set(state.candidates.map(c => c.itunes_album?.id).filter(Boolean))].slice(0, 50),
  };
  if (signal) payload.musicbrainz_retry = true;
  const result = await postAlbumSearch("/api/search/album", payload,
    id, request, signal, retrySignal => findEditionArtwork(item, decision, retrySignal));
  if (!result || selection !== state.selectionRequest || request !== state.searchRequest
      || state.album?.id !== id || state.editorMode !== "album" || activeArtworkDecision() !== decision
      || (item && state.albumEditionTarget !== item) || (decision && !processingPromptReady(processingQueueJob()))) return;

  // Changing the search target cannot discard the cover currently being edited.
  const selected = decision ? decision.selected : state.selectedCover;
  const originals = state.candidates.filter(candidate => !edition || !candidate.editionTitle
    || candidate.itunes_album || candidate === selected);
  const key = candidate => candidate.itunes_album?.id || [candidate.source, candidate.image].join("|");
  const seen = new Set(originals.map(key));
  const extra = [];
  for (const candidate of result.candidates) {
    if (!candidate.image || seen.has(key(candidate))) continue;
    seen.add(key(candidate));
    extra.push(edition ? {...candidate, editionTitle: edition.title} : candidate);
  }
  if (extra.length) {
    // Extra covers have no numeric index in the waiting Artist Albums prompt.
    if (decision) decision.alternateRelease ||= true;
    const local = new Set(state.album.candidates || []);
    const firstOnline = originals.findIndex(candidate => !local.has(candidate) && !candidate.uploaded);
    originals.splice(!edition || firstOnline < 0 ? originals.length : firstOnline, 0, ...extra);
    state.candidates = originals;
    if (state.albumSearchActive) state.albumSearchCandidates = originals;
    if (!state.candidateFilterLocked) {
      state.quickCandidateSource = null;
      state.activeSource = "";
      $("candidateSearch").value = "";
    }
    updateSourceCounts("cover", originals);
    renderSources(); renderCandidates(); renderReview();
  }
  const count = extra.length ? extra.length + (extra.length === 1 ? " additional cover" : " additional covers")
    : "No additional covers";
  const retry = result.musicbrainz_retry;
  setProcessingOutcome("Album artwork", [count, subject, retry?.message, ...artworkWarningSummary(result.warnings, retry)]
    .filter(Boolean).join(" · "), "done");
}
function presentAlbumCandidates(id, result, review = null) {
  state.albumSearchActive = true; state.albumSearchAlbumId = id;
  state.albumSearchCandidates = [...(state.album.candidates || []), ...result.candidates];
  state.candidates = state.albumSearchCandidates; state.sourceDiagnostics = result.warnings || []; resetCandidateFilters();
  state.albumEditionTarget = null;
  const preferred = preferredAlbumCover(result.candidates);
  const owner = activeArtworkDecision();
  if (preferred && !owner?.selected && !state.upscalePreview && !artEditor.squareEdited("album")
      && (!state.selectedCover || state.album.candidates?.includes(state.selectedCover))) {
    if (owner) owner.selected = preferred;
    else state.selectedCover = preferred;
  }
  updateSourceCounts("cover", state.candidates);
  renderSources(); renderCandidates(); renderReview();
  const filtered = review && !$("candidateGrid").querySelector(".musicbrainz-existing-card");
  const retry = result.musicbrainz_retry;
  const indexed = retry && result.warnings?.some(item => String(item).includes("Using indexed album details"));
  setProcessingOutcome("Album artwork", [onlineCandidateCount(result),
    retry?.message || (review ? "MusicBrainz Album selected" : ""), indexed && "Using indexed album details",
    filtered && "Check Candidate Filter", ...artworkWarningSummary(result.warnings, retry)]
    .filter(Boolean).join(" · "), "done");
};
function clearAlbumSearchSession(restoreLocal = true) {
  state.albumSearchActive = false; state.albumSearchAlbumId = ""; state.albumSearchCandidates = [];
  state.albumSearchChoice = null;
  if (restoreLocal && state.album && state.editorMode === "album") {
    state.candidates = state.album.candidates || [];
    state.selectedCover = state.candidates[0] || null;
    if (state.fit) delete state.fit.album;
    state.sourceDiagnostics = []; state.compare.clear(); resetCandidateFilters();
  }
}
function appliedAlbumChoice() {
  const album = state.album, decision = activeArtworkDecision();
  if (state.editorMode !== "album" || !album || album.fallback || !(Number(album.tracks) > 0)) return null;
  if (decision?.jobKind === "direct-musicbrainz") {
    if (!decision.context?.advanced_search || decision.context.album_id !== album.id
        || !Number.isInteger(decision.selectedResult)) return null;
    const selected = decision.options[decision.selectedResult];
    return selected?.album_choice_token ? {id: selected.id, token: selected.album_choice_token} : null;
  }
  const saved = state.albumSearchChoice;
  return state.albumSearchActive && saved?.albumId === album.id && saved.request === state.selectionRequest
    && (!decision || (decision.jobKind === "scan" && decision.alternateRelease === saved.choice.id))
    ? saved.choice : null;
}
function skipAlbumSearch() {
  if (!state.albumSearchActive || state.albumSearchAlbumId !== state.album?.id)
    throw new Error("No Album search is open to skip");
  ++state.searchRequest;
  const name = state.album.name;
  clearAlbumSearchSession(true);
  renderSources(); renderCandidates(); renderPanes(); renderReview();
  setStatus("Album search skipped · " + name);
}
async function launchArtist(signal = null, retryIds = null) {
  if (state.pendingArtistSelection && state.pendingArtistSelection.request === state.selectionRequest) {
    setStatus("Loading the selected Artist's Albums…", "busy");
    return;
  }
  if (!state.artist) {
    setStatus("Select an Artist to launch Album review");
    return;
  }
  const ids = retryIds || selectedArtistBatchAlbumIds();
  if (!ids.length) {
    setStatus("No selected Albums need review");
    return;
  }
  setStatus(`Opening Album review · ${ids.length} selected`, "busy");
  state.albumMusicBrainzRetry = null;
  const result = await post("/api/jobs", {kind: "scan", payload: {
    artist_id: state.artist.id, album_ids: ids, musicbrainz_retry: !!retryIds,
  }});
  if (signal?.aborted) {
    if (!result.already_queued) await post("/api/jobs/action", {action:"cancel", id:result.id});
    return;
  }
  if (result.already_queued) setStatus("Resuming the active Album review before starting another batch", "busy");
  await reviewJob(result.id);
}
async function skipQueuedAlbum() {
  if (state.writePending) return;
  if (state.queuedDecision?.jobKind !== "scan") throw new Error("No Album scan is waiting to be skipped");
  await submitQueuedDecision("k");
}
async function enqueueComp(albumId, keys, artistId = "", signal = null, findArtwork = false) {
  const payload = {album_id: albumId, track_keys: [...keys]};
  if (artistId) payload.artist_id = artistId;
  if (findArtwork) payload.find_artwork = true;
  state.sourceDiagnostics = [];
  // Let an in-flight enqueue return its job id even after STOP. Aborting the
  // fetch can lose that id after the server accepted the job, leaving unseen
  // replacement work behind the cancelled queue.
  const result = await post("/api/jobs", {kind: "comp", payload});
  if (signal?.aborted) {
    if (result?.id) await post("/api/jobs/action", {action: "cancel", id: result.id}).catch(() => {});
    throw new DOMException("Processing stopped", "AbortError");
  }
  await reviewJob(result.id, true);
}
function compReviewTarget(track) {
  // Preferred-size individual fronts only need verification. The album
  // placeholder and Cover Match recovery follow their separate rules.
  return state.compFilter !== "coverMatch" && compNeedsArt(track) && !compAtPreferredSize(track);
}
function compLocalTarget(track) {
  // Previously saved destinations still require individual confirmation.
  return compReviewTarget(track) && !track.completed;
}
function compBulkLaunchTargets(tracks) {
  return tracks.filter(compReviewTarget);
}
function fallbackCompLaunchTargets(trackKey = "") {
  if (trackKey) {
    const selected = state.fallbackTracks.find(track => track.key === trackKey);
    return selected && ["blue", "purple", "green"].includes(selected.status) ? [selected] : [];
  }
  return compBulkLaunchTargets(state.fallbackTracks)
    .filter(track => !state.fallbackTrackSelection || state.fallbackTrackSelection.has(track.key));
}
function artistCompLaunchGroups(target = null, pending = null) {
  if (target?.albumId && target?.trackKey) {
    const group = state.compGroups.find(item => item.id === target.albumId);
    const selected = group?.tracks.find(track => track.key === target.trackKey);
    if (selected && ["blue", "purple", "green"].includes(selected.status))
      return [{id: group.id, keys: [selected.key]}];
    return [];
  }
  const selected = new Set(pending ?? compBulkLaunchTargets(state.compGroups.flatMap(group => group.tracks || [])));
  return state.compGroups.map(group => ({
    id: group.id,
    keys: (group.tracks || []).filter(track => selected.has(track)).map(track => track.key),
  })).filter(group => group.keys.length);
}
// A launch scans the requested tracks before starting any remote review.
// The server resolves every source again from its digest and imported keys.
function localMatchSize(width, height) {
  return width > 0 && height > 0 ? width + " × " + height : "—";
}

// Size is independent of artwork identity and verification. An empty slot
// will receive the configured size, and isn't an undersized embedded image.
function localMatchGrade(entries, side) {
  if (!side || !entries.length) return "";
  const exact = entries.every(({track}) => track.width === side && track.height === side);
  if (exact) return "ready";
  return entries.some(({track}) => track.width > 0 && track.height > 0 &&
    Math.min(track.width, track.height) < side) ? "below" : "convert";
}

function localMatchText(value) {
  return (value || "").normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
}

function localMatchCompilation(source) {
  return source.verified_comp || source.corroborated || /^(various artists|v\/?a)$/.test(localMatchText(source.album_artist || source.artist));
}

function localMatchEvidence(source) {
  return source.corroborated ? "Matched artwork" : source.verified_comp ? "Verified COMP" : "";
}

// Keep display grouping separate from eligibility. Only the original per-song
// source references may be passed back to the server for Apply Results.
function localMatchRank(a, b) {
  const pixels = s => (s.width || 0) * (s.height || 0);
  return pixels(b) - pixels(a) || Number(localMatchCompilation(a)) - Number(localMatchCompilation(b))
    || a.title.localeCompare(b.title) || a.ref.localeCompare(b.ref);
}

function localMatchCards(offers, byKey) {
  const grouped = new Map();
  for (const source of offers) {
    const artist = source.album_artist || source.artist;
    const compilation = localMatchCompilation(source);
    const id = JSON.stringify([compilation, localMatchText(artist), localMatchText(source.title)]);
    if (!grouped.has(id)) grouped.set(id, {artist, compilation, sources:[], targets:new Set()});
    const card = grouped.get(id);
    card.sources.push(source);
    for (const key of source.keys) if (byKey.has(key)) card.targets.add(byKey.get(key));
  }
  return [...grouped.values()].map(card => ({
    ...card, targets:[...card.targets], source:card.sources.sort(localMatchRank)[0],
    search:localMatchText([card.artist, ...card.sources.flatMap(s => [s.artist, s.title])].join(" "))
  }));
}

function localMatchArt(url, label, enlarge) {
  const slot = node(url ? "button" : "span", "local-match-art", "♪");
  if (!url) {
    slot.setAttribute("aria-hidden", "true");
    return slot;
  }
  const picture = image(compPreviewSource(url));
  picture.decoding = "async";
  picture.fetchPriority = "low";
  picture.onerror = () => picture.remove();
  slot.type = "button";
  slot.setAttribute("aria-label", "Enlarge " + label);
  slot.onclick = enlarge;
  slot.append(picture);
  return slot;
}

// Only fetch an enlarged still on demand. Embedded COMP thumbnails need
// a track read, isolated from the active report and artwork job.
function enlargeLocalMatch(parent, url, label, track) {
  const zoom = node("dialog", "local-match-zoom");
  zoom.setAttribute("aria-label", label);
  const close = node("button", "", "Close");
  const picture = image(compPreviewSource(url, track ? "thumb" : "large"), "", label, true);
  const bar = node("div");
  bar.append(node("strong", "", label), close);
  zoom.append(bar, picture);
  parent.append(zoom);
  const controller = new AbortController();
  close.onclick = () => zoom.close();
  zoom.onclick = event => { if (event.target === zoom || event.target === picture) zoom.close(); };
  zoom.addEventListener("close", () => {
    controller.abort();
    zoom.remove();
  }, {once:true});
  zoom.showModal();
  if (!track) return;
  const params = new URLSearchParams({id:track.album_id, key:track.key});
  api("/api/fallback/track?" + params, {signal:controller.signal, priority:"high"})
    .then(result => {
      if (!zoom.open || !result.image) return;
      picture.onerror = () => { picture.onerror = null; picture.src = compPreviewSource(url); };
      picture.src = compPreviewSource(result.image, "large");
    })
    .catch(() => { if (zoom.open) bar.firstChild.textContent = label + " · Thumbnail only"; });
}

function localMatchDialog(entries, offers, signal, localOnly = false) {
  const byKey = new Map(entries.map(e => [e.track.key, {...e, options: [], reviews: [], verified: compTrackVerified(e.track) || e.track.completed === true}]));
  for (const source of offers) for (const key of source.keys)
    byKey.get(key)?.[source.related ? "reviews" : "options"].push(source);
  const matches = [...byKey.values()].filter(e => e.options.length || e.reviews.length);
  if (!matches.length) return Promise.resolve(null);
  const cards = localMatchCards(offers.filter(s => !s.related), byKey);
  const reviews = localMatchCards(offers.filter(s => s.related), byKey);
  const side = offers[0].side || matches[0].track.side;
  const target = localMatchSize(side, side);
  const dialog = node("dialog", "local-match-dialog");
  dialog.setAttribute("aria-label", "Local artwork matches");
  const heading = node("div", "local-match-heading");
  const headline = node("div");
  const albumCount = node("small");
  headline.append(node("h2", "", "Local artwork matches"), albumCount);
  const filter = node("input");
  filter.type = "search"; filter.placeholder = "Find a track, artist or album";
  filter.setAttribute("aria-label", filter.placeholder);
  heading.append(headline, filter);

  const columns = node("div", "local-match-columns");
  const switcher = node("div", "local-match-switch");
  const showAlbums = node("button", "", "Preferred albums"), showSongs = node("button", "", "COMP tracks");
  function showPane(pane) {
    columns.dataset.pane = pane;
    showAlbums.setAttribute("aria-pressed", String(pane === "albums"));
    showSongs.setAttribute("aria-pressed", String(pane === "tracks"));
  }
  showAlbums.onclick = () => showPane("albums");
  showSongs.onclick = () => showPane("tracks");
  switcher.append(showAlbums, showSongs);
  showPane("tracks");

  const albums = node("section", "local-match-albums"), songs = node("section", "local-match-songs");
  const sources = node("div", "local-match-scroll"), list = node("div", "local-match-scroll");
  const prefer = node("button", "", "Select Preferred");
  const matched = node("button", "", "Select Matched"), toggle = node("button", "", "Select All");
  const albumFilter = node("input");
  albumFilter.type = "search";
  albumFilter.placeholder = "Find artist or album";
  albumFilter.setAttribute("aria-label", "Filter preferred albums by artist or album");
  prefer.title = "Toggle all visible albums. Higher resolution wins, then the artist album.";
  matched.title = "Toggle visible unfinished tracks with a chosen cover.";
  const albumTools = node("div", "local-match-tools"), tools = node("div", "local-match-tools");
  const trackCount = node("strong");
  albumTools.append(albumFilter, prefer);
  tools.append(trackCount, matched, toggle);
  const legend = node("div", "local-match-legend");
  const grades = {ready:"At size", below:"Below size", convert:"Will convert"};
  for (const [grade, label] of Object.entries(grades)) {
    const key = node("span", "", label);
    key.dataset.grade = grade;
    legend.append(key);
  }
  const guide = node("div", "local-match-guide");
  guide.append(node("span", "", "Embed size · " + target), node("span", "current", "Current"),
    node("span", "", "/"), node("span", "chosen", "Chosen"));
  if (!cards.length) {
    prefer.hidden = matched.hidden = toggle.hidden = true;
    legend.textContent = "Open a track to choose its artwork.";
    guide.replaceChildren(node("span", "", "Same artist · recording unconfirmed"), node("span", "current", "Current"));
  }
  albums.append(albumTools, legend, sources);
  songs.append(tools, guide, list);
  columns.append(switcher, albums, songs);
  const empty = node("p", "local-match-empty", "No matching tracks. Try a different search.");
  list.append(empty);
  const originals = node("details", "local-match-originals");
  const summary = node("summary"), originalList = node("div", "local-match-scroll");
  const originalAll = node("button", "", "Select all originals");
  originals.append(summary, node("small", "", "Optional · Only the listed songs on the chosen artist albums. Folder covers stay unchanged."), originalAll, originalList);
  const actions = node("div", "local-match-actions");
  const cancel = node("button", "", "Cancel"), individual = node("button", "", "Review individually");
  const apply = node("button", "local-match-apply");
  const note = node("small"), resolveCover = node("button", "local-match-resolve");
  note.setAttribute("role", "status");
  resolveCover.onclick = () => {
    const pending = matches.find(e => e.check?.checked && !e.source);
    if (!pending) return;
    if (pending.row.hidden) { filter.value = ""; filter.oninput(); }
    showPane("tracks");
    pending.select.scrollIntoView({block:"center"});
    pending.select.focus({preventScroll:true});
  };
  individual.hidden = localOnly;
  actions.append(note, resolveCover, cancel, individual, apply);
  dialog.append(heading, columns, originals, actions);
  const selectedOriginals = new Set();
  let selected = [], eligible = new Map();
  const refreshCount = () => {
    const count = selectedOriginals.size;
    summary.textContent = "Original artist album tracks · " + count + " of " + eligible.size + " selected";
    originalAll.textContent = count === eligible.size ? "Clear original selections" : "Select all originals";
    apply.textContent = "Apply Results (" + (selected.length + count) + ")";
  };
  let selectAllActive = false, matchedActive = false;
  function updateVisible() {
    const shown = matches.filter(e => !e.row.hidden);
    const visible = shown.filter(e => !e.verified && e.options.length);
    empty.hidden = !!shown.length;
    trackCount.textContent = "COMP tracks · " + shown.length;
    const resolved = visible.filter(e => e.source);
    matchedActive = resolved.length > 0 && (matchedActive
      ? resolved.some(e => e.check.checked) : resolved.every(e => e.check.checked));
    matched.disabled = !resolved.length;
    matched.textContent = matchedActive ? "Unmatch Select" : "Select Matched";
    toggle.disabled = !visible.length;
    selectAllActive = selectAllActive && visible.length > 0 && visible.every(e => e.check.checked);
    toggle.textContent = selectAllActive ? "Clear selection" : "Select All";
  }
  function update() {
    updateVisible();
    const checked = matches.filter(e => e.check?.checked);
    selected = checked.filter(e => e.source);
    const unresolved = checked.length - selected.length;
    apply.disabled = !selected.length || !!unresolved;
    resolveCover.hidden = !unresolved;
    note.hidden = !!unresolved;
    if (unresolved) resolveCover.textContent = "Choose cover · " + unresolved + (unresolved === 1 ? " track" : " tracks") + " remaining →";
    else note.textContent = !cards.length ? "Review title variants one track at a time."
      : selected.length + " COMP selected · " +
        (localOnly ? "Unfinished tracks only." : "Verified tracks require individual selection.");
    eligible = new Map();
    for (const e of selected) for (const original of e.source.originals) {
      if (original.keys.includes(e.track.key)) eligible.set(original.key, {source:e.source, original});
    }
    for (const key of selectedOriginals) if (!eligible.has(key)) selectedOriginals.delete(key);
    originals.hidden = !eligible.size;
    if (originals.open) renderOriginals();
    refreshCount();
  }
  function renderOriginals() {
    originalList.replaceChildren();
    for (const [key, {source, original}] of eligible) {
      const label = node("label"), input = node("input");
      input.type = "checkbox"; input.checked = selectedOriginals.has(key);
      input.onchange = () => {
        if (input.checked) selectedOriginals.add(key); else selectedOriginals.delete(key);
        refreshCount();
      };
      label.append(input, node("span", "", original.title + " · " + original.artist + " · " + source.title));
      originalList.append(label);
    }
  }
  originals.ontoggle = () => { if (originals.open) renderOriginals(); };
  originalAll.onclick = () => {
    const all = selectedOriginals.size === eligible.size;
    selectedOriginals.clear();
    if (!all) for (const key of eligible.keys()) selectedOriginals.add(key);
    renderOriginals(); refreshCount();
  };
  function compareArt(slot, url, size, description, previewTrack) {
    slot.title = description + " · " + size;
    slot.replaceChildren(localMatchArt(url, description,
      () => enlargeLocalMatch(dialog, url, slot.title, previewTrack)), node("span", "", size));
    slot.setAttribute("aria-label", slot.title);
  }
  function choose(e, source, selectTrack = true) {
    if (e.source !== source || !e.chosen.firstChild) {
      e.source = source;
      e.select.value = source?.ref || "";
      e.select.title = e.select.selectedOptions[0].textContent;
      compareArt(e.chosen, source?.image, localMatchSize(source?.width, source?.height),
        source ? "Chosen · " + source.title : "Choose cover", source?.preview_track);
    }
    if (selectTrack && !e.verified) e.check.checked = true;
  }
  const families = [
    {compilation:false, label:"Artist album families"},
    {compilation:true, label:"Various artists & COMP"}
  ];
  const noAlbums = node("p", "local-match-empty", "No matching albums.");
  sources.append(noAlbums);
  const reviewHeader = node("h3", "local-match-family");
  const cardBySource = new Map();
  function updatePreferences() {
    const visible = cards.filter(c => !c.row.hidden);
    const count = cards.filter(c => c.check.checked).length;
    const visibleReviews = reviews.filter(c => !c.row.hidden);
    reviewHeader.hidden = !visibleReviews.length;
    reviewHeader.textContent = "Title variants · review individually · " + visibleReviews.length;
    const total = cards.length + reviews.length;
    albumCount.textContent = matches.length + " of " + entries.length + (reviews.length ? " tracks with local artwork · " : " tracks matched · ") +
      total + (total === 1 ? " album · " : " albums · ") + count + " preferred";
    noAlbums.hidden = !!visible.length || !!visibleReviews.length;
    prefer.disabled = !visible.length;
    prefer.textContent = visible.length && visible.every(c => c.check.checked) ? "Unselect Preferred" : "Select Preferred";
    for (const family of families) {
      const group = visible.filter(c => c.compilation === family.compilation);
      family.header.hidden = !group.length;
      family.header.textContent = family.label + " · " + group.length;
    }
  }
  function showAlbum(card) {
    const rows = card.targets.filter(e => !e.row.hidden);
    card.row.hidden = !rows.length || !card.search.includes(localMatchText(albumFilter.value));
    if (card.row.hidden || card.source.related) return;
    const grade = localMatchGrade(rows, side);
    card.badge.dataset.grade = grade;
    card.badge.textContent = rows.length + (rows.length === 1 ? " track" : " tracks") + " · " + target;
    card.badge.title = (grades[grade] || "Unknown size") + " · " + rows.map(e => compTrackTitle(e.track)).join(", ");
  }
  function applyPreferences(changed, selecting, bulk = false) {
    // Only revisit songs affected by this gesture. A manual dropdown choice
    // elsewhere in a large report must survive subsequent album selections.
    const affected = new Set(changed.flatMap(card => card.targets));
    matchedActive = false;
    selectAllActive = false;
    for (const e of affected) {
      if (e.row.hidden || (!selecting && !e.beforePreference)) continue;
      const best = e.options.find(source => cardBySource.get(source).check.checked);
      if (best) {
        if (!e.beforePreference) e.beforePreference = {source:e.source, checked:e.check.checked};
        choose(e, best);
        if (bulk && selecting && !e.verified) matchedActive = true;
      } else if (e.beforePreference) {
        choose(e, e.beforePreference.source, false);
        e.check.checked = e.beforePreference.checked;
        e.beforePreference = null;
      }
    }
    updatePreferences();
    update();
  }
  for (const family of families) {
    family.header = node("h3", "local-match-family");
    sources.append(family.header);
    for (const card of cards) {
      if (card.compilation !== family.compilation) continue;
      const {source, artist} = card;
      for (const item of card.sources) cardBySource.set(item, card);
      const row = card.row = node("div", "local-match-source"), check = card.check = node("input");
      check.type = "checkbox";
      check.id = "local-pref-" + cardBySource.size;
      check.setAttribute("aria-label", "Prefer " + source.title + " · " + artist);
      check.onchange = () => applyPreferences([card], check.checked);
      const info = node("label", "local-match-copy");
      info.htmlFor = check.id;
      const years = new Set(card.sources.map(s => s.year).filter(Boolean));
      const detail = [artist, years.size === 1 ? [...years][0] : "", localMatchEvidence(source)].filter(Boolean).join(" · ");
      card.badge = node("span", "local-match-badge");
      info.append(node("strong", "", source.title), node("small", "", detail), card.badge);
      info.title = source.title + " · " + detail;
      const caption = source.title + " · " + localMatchSize(source.width, source.height);
      row.append(check, localMatchArt(source.image, caption,
        () => enlargeLocalMatch(dialog, source.image, caption, source.preview_track)), info);
      sources.append(row);
    }
  }
  // Title variants can open one review. Never put them in a preferred
  // album, bulk selection, original-track list or Apply Results payload.
  let reviewTarget = null;
  if (reviews.length) sources.append(reviewHeader);
  for (const card of reviews) {
    const {source, artist} = card;
    const row = card.row = node("div", "local-match-source");
    const info = node("div", "local-match-copy");
    const detail = [artist, source.year, localMatchSize(source.width, source.height)].filter(Boolean).join(" · ");
    info.append(node("strong", "", source.title), node("small", "", detail));
    row.append(node("span", "", "♪"), localMatchArt(source.image, source.title,
      () => enlargeLocalMatch(dialog, source.image, source.title)), info);
    sources.append(row);
  }
  for (const e of matches) {
    const {track, group, options, verified} = e;
    const row = e.row = node("div", "local-match-track");
    const copy = node("div", "local-match-copy");
    const detail = [verified ? "Verified" : "", track.artist, group.name].filter(Boolean).join(" · ");
    copy.title = compTrackTitle(track) + " · " + detail;
    copy.append(node("strong", "", compTrackTitle(track)), node("small", verified ? "verified" : "", detail));
    e.search = localMatchText([compTrackTitle(track), track.artist, group.name,
      ...[...options, ...e.reviews].flatMap(s => [s.title, s.artist, s.album_artist])].join(" "));
    if (e.reviews.length) {
      const review = node("button", "local-match-review", "Review title variant" + (e.reviews.length > 1 ? "s (" + e.reviews.length + ")" : ""));
      review.type = "button";
      review.onclick = () => {
        if (matches.some(item => item.check?.checked) &&
            !window.confirm("Open this track individually and discard the current selection?")) return;
        reviewTarget = {album_id:group.id, track_key:track.key};
        dialog.close();
      };
      copy.append(review);
      if (!options.length) {
        const current = node("div", "local-match-pair"), slot = node("div", "current");
        compareArt(slot, track.thumbnail || track.image, localMatchSize(track.width, track.height),
          "Current · " + compTrackTitle(track), {album_id:group.id, key:track.key});
        current.append(slot);
        row.append(copy, current);
        list.append(row);
        continue;
      }
    }
    const label = node("label", "local-match-select"), check = e.check = node("input");
    check.type = "checkbox";
    check.onchange = () => {
      if (e.beforePreference) e.beforePreference.checked = check.checked;
      update();
    };
    check.setAttribute("aria-label", "Select " + compTrackTitle(track) + (verified ? " · Verified" : ""));
    label.append(check);
    const pair = node("div", "local-match-pair");
    const current = node("div", "current");
    e.chosen = node("div", "chosen");
    compareArt(current, track.thumbnail || track.image, localMatchSize(track.width, track.height),
      "Current · " + compTrackTitle(track), {album_id:group.id, key:track.key});
    pair.append(current, node("span", "", "/"), e.chosen);
    const select = e.select = node("select");
    select.setAttribute("aria-label", "Cover for " + compTrackTitle(track));
    select.add(new Option("Choose cover…", ""));
    options.sort(localMatchRank);
    for (const {label, compilation} of families) {
      const group = node("optgroup");
      group.label = label;
      for (const source of options) if (localMatchCompilation(source) === compilation) {
        const detail = [source.title, source.year, localMatchEvidence(source) || source.artist,
          localMatchSize(source.width, source.height)];
        group.append(new Option(detail.filter(Boolean).join(" · "), source.ref));
      }
      if (group.childElementCount) select.append(group);
    }
    const preferred = options.find(s => s.album_ref && s.album_ref === state.compPreferredAlbum?.albumRef && state.compPreferredAlbum.scope === visibleCompPreferenceScope());
    choose(e, preferred || (options.length === 1 ? options[0] : null), false);
    select.onchange = () => {
      e.beforePreference = null;
      choose(e, options.find(s => s.ref === select.value));
      update();
    };
    copy.append(select);
    row.append(copy, pair, label); list.append(row);
  }
  function filterAlbums() {
    for (const card of cards) showAlbum(card);
    for (const card of reviews) showAlbum(card);
    sources.scrollTop = 0;
    updatePreferences();
  }
  albumFilter.oninput = filterAlbums;
  filter.oninput = () => {
    const q = localMatchText(filter.value);
    for (const e of matches) {
      const hidden = !e.search.includes(q);
      if (e.row.hidden !== hidden) e.row.hidden = hidden;
    }
    list.scrollTop = 0;
    matchedActive = false;
    selectAllActive = false;
    filterAlbums();
    updateVisible();
  };
  prefer.onclick = () => {
    const visible = cards.filter(c => !c.row.hidden);
    const on = visible.some(c => !c.check.checked);
    for (const card of visible) card.check.checked = on;
    applyPreferences(visible, on, true);
    if (on) showPane("tracks");
  };
  matched.onclick = () => {
    for (const e of matches) {
      if (!e.check || e.row.hidden || e.verified || (matchedActive && !e.source)) continue;
      e.check.checked = !matchedActive && !!e.source;
      if (e.beforePreference) e.beforePreference.checked = false;
    }
    matchedActive = !matchedActive;
    selectAllActive = false;
    update();
  };
  toggle.onclick = () => {
    selectAllActive = !selectAllActive;
    matchedActive = false;
    for (const e of matches) if (e.check && !e.row.hidden && !e.verified) {
      e.check.checked = selectAllActive;
      if (e.beforePreference) e.beforePreference.checked = selectAllActive;
    }
    update();
  };
  filterAlbums();
  update();
  return new Promise(resolve => {
    let answer = null;
    const abort = () => dialog.close();
    cancel.onclick = abort;
    individual.onclick = () => { answer = "review"; dialog.close(); };
    apply.onclick = () => {
      if (apply.disabled) return;
      if (selectedOriginals.size && !window.confirm("Embed artwork in " + selected.length + " COMP tracks and " +
          selectedOriginals.size + " original artist album tracks? This can replace embedded artwork outside the report.")) return;
      const groups = new Map(), remainingOriginals = new Set(selectedOriginals);
      for (const {track, group, source, verified} of selected) {
        if (!groups.has(group.id)) groups.set(group.id, {album_id:group.id, track_keys:[], local_matches:[]});
        const job = groups.get(group.id);
        job.track_keys.push(track.key);
        let choice = job.local_matches.find(c => c.ref === source.ref);
        if (!choice) {
          choice = {ref:source.ref, track_keys:[], verified_keys:[], original_keys:[]};
          job.local_matches.push(choice);
        }
        choice.track_keys.push(track.key);
        if (verified && !localOnly) choice.verified_keys.push(track.key);
        for (const original of source.originals) if (original.keys.includes(track.key) && remainingOriginals.delete(original.key)) {
          choice.original_keys.push(original.key); choice.confirm_originals = true;
        }
      }
      answer = [...groups.values()]; dialog.close();
    };
    dialog.addEventListener("close", () => {
      signal?.removeEventListener("abort", abort);
      dialog.querySelector(".local-match-zoom[open]")?.close();
      dialog.remove(); resolve(reviewTarget || answer);
    }, {once:true});
    (document.fullscreenElement || document.body).append(dialog);
    dialog.showModal(); cancel.focus();
    signal?.addEventListener("abort", abort, {once:true});
  });
}

async function reviewLocalMatches(targets, signal, localOnly = false) {
  const scope = visibleCompPreferenceScope();
  const artist_id = state.compReportVisible ? state.artist.id : "";
  // Launch Review and explicit Cover Match recovery supply their own scope.
  const wanted = new Set(localOnly ? targets.filter(compLocalTarget) : targets);
  if (localOnly && !wanted.size) {
    setStatus("No unfinished tracks in this view");
    return true;
  }
  const entries = compReportGroups().flatMap(group => group.tracks.filter(track => wanted.has(track))
    .map(track => ({track, group})));
  if (!scope || !entries.length || signal?.aborted) return true;
  const tracks = entries.map(({group,track}) => ({album_id:group.id, track_key:track.key}));
  setStatus("Scanning local artwork for " + tracks.length + " COMP tracks…", "busy");
  const count = compReads.local;
  count?.controller.abort();
  const offers = await post("/api/comp/local-matches", {artist_id, tracks}, {signal});
  if (signal?.aborted || scope !== visibleCompPreferenceScope()) return true;
  if (count && count === compReads.local && count.scope === scope) {
    const matched = new Set(offers.flatMap(o => o.keys));
    for (const {track} of entries) count.matches.set(track, matched.has(track.key));
  }
  if (!offers.length) {
    if (localOnly) setStatus("No matching local artwork for these tracks");
    return localOnly;
  }
  setStatus("Review local artwork matches");
  const groups = await localMatchDialog(entries, offers, signal, localOnly);
  if (signal?.aborted || scope !== visibleCompPreferenceScope()) return true;
  if (groups === "review") return localOnly;
  if (!groups) { setStatus("Local review cancelled"); return true; }
  if (artist_id) state.compPreviewMode = false;
  else state.fallbackPreviewMode = false;
  if (groups.track_key) {
    await enqueueComp(groups.album_id, [groups.track_key], artist_id, signal);
    return true;
  }
  setStatus("Applying selected local artwork…", "busy");
  const result = artist_id ? await post("/api/jobs/comp-batch", {artist_id, groups})
    : await post("/api/jobs", {kind:"comp", payload:groups[0]});
  if (signal?.aborted) {
    await post("/api/jobs/action", {action:"cancel", kind:"comp"});
    return true;
  }
  await reviewJob(result.id, true);
  return true;
}


async function launchFallback(signal = null, trackKey = "", pending = null, findArtwork = false) {
  if (!state.album) { setStatus("Select a COMP Album to review"); return; }
  if (!trackKey && !pending && state.compFilter !== "needsArt") { setStatus("Open Needs art to launch review"); return; }
  if (state.server?.mode === "read") { setStatus("COMP review requires Write mode"); return; }
  const targets = pending ?? fallbackCompLaunchTargets(trackKey);
  if (!targets.length) { setStatus("No unfinished tracks are ready to review"); return; }
  if (!trackKey && await reviewLocalMatches(targets, signal)) return;
  state.fallbackPreviewMode = false;
  await enqueueComp(state.album.id, targets.map(track => track.key), "", signal, findArtwork);
};
async function launchArtistComp(signal = null, target = null, pending = null) {
  if (!state.artist || !state.compReportVisible) throw new Error("Open this Artist's COMP Report before launching work");
  if (!target && !pending && state.compFilter !== "needsArt") { setStatus("Open Needs art to launch review"); return; }
  if (state.server?.mode === "read") { setStatus("COMP review requires Write mode"); return; }
  const artistId = state.artist.id;
  if (!target && !pending) pending = compBulkLaunchTargets(state.compGroups.flatMap(group => group.tracks || []));
  const groups = artistCompLaunchGroups(target, pending);
  if (!target && groups.length && await reviewLocalMatches(pending, signal)) return;
  if (!groups.length) { setStatus("No unfinished tracks are ready to review"); return; }
  state.compPreviewMode = false;
  const trackCount = groups.reduce((total, group) => total + group.keys.length, 0);
  setStatus(`Opening Artist COMP review · ${groups.length} album${groups.length === 1 ? "" : "s"} · ${trackCount} track${trackCount === 1 ? "" : "s"}`, "busy");
  if (signal?.aborted) throw new DOMException("Processing stopped", "AbortError");
  const result = target
    ? await post(
      "/api/jobs",
      {kind: "comp", payload: {artist_id: artistId, album_id: groups[0].id, track_keys: groups[0].keys,
        ...(target.findArtwork ? {find_artwork:true} : {})}},
    )
    : await post("/api/jobs/comp-batch", {
      artist_id: artistId,
      groups: groups.map(group => ({album_id: group.id, track_keys: group.keys})),
    });
  if (signal?.aborted) {
    if (target && result?.id)
      await post("/api/jobs/action", {action: "cancel", id: result.id}).catch(() => {});
    else
      await post("/api/jobs/action", {action: "cancel", kind: "comp"}).catch(() => {});
    throw new DOMException("Processing stopped", "AbortError");
  }
  await reviewJob(result.id, true);
};
async function launchCandidateWork(signal = null) {
  const albumSelection = state.pendingAlbumSelection;
  if (albumSelection && albumSelection.request === state.selectionRequest) {
    setStatus("Loading the selected Album…", "busy");
    await albumSelection.ready;
    if (signal?.aborted || albumSelection.request !== state.selectionRequest
      || state.album?.id !== albumSelection.id) return;
  }
  if (state.queuedDecision?.jobKind === "scan") return skipQueuedAlbum();
  if (state.albumSearchActive && state.albumSearchAlbumId === state.album?.id) return skipAlbumSearch();
  if (state.editorMode === "artist" && state.compReportVisible) return launchArtistComp(signal);
  if (state.editorMode === "fallback") return launchFallback(signal);
  if (state.editorMode === "artist") return state.workspace === "enhance" ? searchArtist(signal) : launchArtist(signal);
  if (!state.album) { setStatus("Select an Album to search for artwork"); return; }
  if (state.album && !validMusicBrainzId(state.album.album_mbid))
    return chooseMusicBrainz(signal);
  return searchAlbum(null, signal);
}
async function stopCandidateWork(related = null) {
  if (state.launchStopping) return;
  if (state.incomingAlbum) finishIncomingAlbum(state.incomingAlbum.owner);
  const singleId = allTracksSearchId();
  const track = currentCompSelectionScope();
  if (!singleId) abortCompReads();
  state.stopGeneration = (state.stopGeneration || 0) + 1;
  const request = state.selectionRequest;
  const batch = typeof displayProfiles !== "undefined" && state.jobs.some(displayProfiles.ownsBatch);
  const direct = albumSearchActivity, cover = coverActivity;
  // An independent album lookup never owns a scan or COMP job that
  // appeared on the queue while the cover was being reviewed.
  const singleReview = !related && !batch && (direct?.single || singleAlbumReviewOpen());
  const launch = state.launchAbort;
  // The launch's finally block must not unlock the UI while STOP is pending.
  state.launchAbort = null;
  state.launchStopping = true;
  renderCandidateLaunchControl();
  setStatus("Stopping active processing…", "busy");
  ++state.searchRequest;
  state.queuedDecision?.search?.abort();
  launch?.abort();
  // A report-row click may still be awaiting cancellation of the previously
  // selected track. Invalidate that pending selection before it can enqueue a
  // replacement COMP job after this STOP has already drained the queue.
  ++state.fallbackTrackRequest;
  ++state.compTrackRequest;
  const jobs = singleReview ? [] : activeLaunchJobs().filter(job => !related || related(job));
  // Cancel by work type as well as by the browser's last-seen IDs. A newly
  // queued Artist COMP album can exist server-side before the next job poll;
  // cancelling only the stale browser snapshot lets that album resume under a
  // later single-track launch. The scoped cancel is the same queue authority
  // used by Windows and guarantees that STOP PROCESS really stops the run.
  const stoppingComp = state.queuedDecision?.jobKind === "comp" || jobs.some(job => job.kind === "comp");
  const ids = new Set(jobs.map(job => job.id));
  if (state.queuedDecision?.jobId) ids.add(state.queuedDecision.jobId);
  const standalone = (direct || cover || singleReview) && !ids.size && !batch;
  const cancels = singleId || related || standalone ? [] : [
    post("/api/jobs/action", {action: "cancel", kind: "scan"}),
    post("/api/jobs/action", {action: "cancel", kind: "comp"}),
  ];
  const outcomes = await Promise.allSettled([cancelDirectSearch(direct), cancelDirectSearch(cover), ...cancels,
    ...[...ids].map(id => post("/api/jobs/action", {action: "cancel", id})),
  ]);
  if (singleId && state.queuedDecision?.jobId === singleId)
    state.compReleaseReview?.picks.delete(compReviewTrack(state.queuedDecision));
  if (state.queuedDecision?.jobKind === "direct-musicbrainz") clearQueuedDecision();
  else if (["scan", "comp"].includes(state.queuedDecision?.jobKind)) state.queuedDecision = null;
  if (singleReview && request === state.selectionRequest) showSavedCover();
  if (jobs.some(job => job.id === state.reviewJobId)) { state.reviewJobId = null; state.reviewJobState = ""; }
  state.pendingMusicBrainzExisting = null;
  // The decision supplies the candidates for a COMP review. Once cancelled,
  // never reinterpret them as ordinary covers in the editor behind it.
  if (stoppingComp && track && request === state.selectionRequest && !state.writePending &&
      !state.pendingCompWrite && JSON.stringify(currentCompSelectionScope()) === JSON.stringify(track)) {
    discardCompEdits();
    state.candidates = [];
    state.sourceDiagnostics = [];
    state.compare.clear();
    if (state.compReportVisible) state.compPreviewMode = true;
    else state.fallbackPreviewMode = true;
    renderMusicBrainzWorkspace();
    renderCandidates(); renderWorkspace();
  }
  // Do not depend on the periodic poll here: it may already be in flight and
  // its re-entry guard would leave the just-cancelled jobs looking active.
  // Read the queue back immediately so the same button returns to LAUNCH.
  const latestJobs = standalone ? null : await api("/api/jobs").catch(() => null);
  state.launchActive = false; state.launchStopping = false; state.launchAbort = null; state.activeCompLaunch = "";
  if (Array.isArray(latestJobs)) {
    state.jobs = latestJobs;
    renderQueue();
  }
  if (outcomes.some(result => result.status === "rejected") &&
      (!latestJobs || activeLaunchJobs().some(job => !related || related(job)))) {
    renderCandidateLaunchControl();
    throw new Error("Could not confirm Stop. Check the active process and retry.");
  }
  if (batch && !related && request === state.selectionRequest) displayProfiles.returnToArtist();
  // A cancelled batch may already have committed one or more verified tracks.
  // Rebuild the open report from durable state before returning its controls
  // to LAUNCH so colors and counts cannot retain the pre-run snapshot.
  if (!standalone && !singleId) await refreshOpenCompReport();
  renderCandidates(); renderHero(); renderWorkspace(); renderReview();
  setProcessingOutcome("Stopped", "Album or COMP processing stopped");
}
async function activateCandidateWork(launch = launchCandidateWork) {
  if (artistArtworkActive()) {
    if (state.artistArtSearch) {
      ++state.searchRequest;
      state.artistArtSearch.abort();
      state.artistArtSearch = null;
      renderCandidateLaunchControl();
      setProcessingOutcome("Stopped", "Artist Art search stopped");
      return;
    }
    const controller = new AbortController();
    state.artistArtSearch = controller;
    renderCandidateLaunchControl();
    try { await searchArtist(controller.signal); }
    finally {
      if (state.artistArtSearch === controller) {
        state.artistArtSearch = null;
        renderCandidateLaunchControl();
        renderProcessingStatus();
      }
    }
    return;
  }
  if (state.queuedDecisionPending) return;
  const decision = activeArtworkDecision();
  if (decision?.jobKind === "scan") return skipQueuedAlbum();
  if (!decision && state.albumSearchActive && state.albumSearchAlbumId === state.album?.id) return skipAlbumSearch();
  // A still-visible Skip after its decision changed cannot become a Stop.
  if ($("searchButton").textContent === "SKIP ALBUM") {
    renderCandidateLaunchControl(decision);
    return;
  }
  if (state.launchActive || activeLaunchJobs().length) return stopCandidateWork();
  if (decision) {
    setStatus("Finish the current artwork review before launching again");
    return;
  }
  const controller = new AbortController();
  state.launchActive = true; state.launchStopping = false; state.launchAbort = controller;
  renderCandidateLaunchControl(decision);
  try {
    if (compContextActive()) renderCompWorkspace();
    await launch(controller.signal);
  } catch (error) {
    if (error?.name !== "AbortError") throw error;
  } finally {
    if (state.launchAbort === controller) {
      state.launchActive = false; state.launchStopping = false; state.launchAbort = null;
      renderCandidateLaunchControl();
      if (compContextActive()) renderCompWorkspace();
    }
  }
}
async function activateCompTrackWork(target) {
  if (state.launchStopping) return;
  const identity = compLaunchIdentity(target.artistId, target.albumId, target.trackKey);
  if (state.launchActive) {
    setStatus(state.activeCompLaunch === identity
      ? "This COMP track is already processing"
      : "COMP processing is active · finish it or press STOP before starting another track", "busy");
    renderCandidateLaunchControl();
    return;
  }
  const controller = new AbortController();
  state.launchActive = true; state.launchStopping = false; state.launchAbort = controller; state.activeCompLaunch = identity;
  renderCandidateLaunchControl(); renderHero();
  try {
    if (target.artistId) await launchArtistComp(controller.signal, target);
    else await launchFallback(controller.signal, target.trackKey, null, target.findArtwork);
  } catch (error) {
    if (error?.name !== "AbortError") throw error;
  } finally {
    if (state.launchAbort === controller) {
      state.launchActive = false; state.launchStopping = false; state.launchAbort = null; state.activeCompLaunch = "";
      renderCandidateLaunchControl(); renderHero();
    }
  }
}
async function saveExistingAlbum() {
  if (state.incomingAlbum) return;
  if (state.writePending || state.queuedDecisionPending || !artEditor.canSaveAlbum()) return;
  const album = state.album, request = state.selectionRequest;
  const scan = albumScanReview(activeArtworkDecision(), album.id);
  const current = () => state.selectionRequest === request && state.album?.id === album.id;
  state.writePending = true;
  renderReview();
  try {
    const result = await post("/api/album/save-existing-artwork", {
      album_id: album.id, sha256: album.embedded_meta.save_existing_sha256,
    });
    publishAlbumStatus(result);
    if (!current()) return;
    state.mediaSelected.delete(album.id);
    syncSelectedArtistStatus();
    renderLibrary(); renderHero(); renderReview();
    const message = `Saved ${album.name} · ${result.embedded} of ${result.tracks} verified · Files unchanged`;
    setProcessingOutcome("Album saved", message, "done");
    if (scan) {
      // Advance only the prompt that was visible when the user pressed Save.
      const pending = albumScanReview(activeArtworkDecision(), album.id);
      if (pending?.jobId === scan.jobId && pending.nonce === scan.nonce && pending.context?.album_id === album.id) {
        state.queuedDecision = pending;
        state.reviewJobId = pending.jobId;
        await submitQueuedDecision("__batch_return__", {savedAlbum: message});
      }
      return;
    }
    setStatus(message, "ready");
  } finally {
    state.writePending = false;
    renderReview(); renderCandidateLaunchControl();
    displayProfiles.sync();
  }
  if (current()) displayProfiles.written("album", request);
}

// Only the returned job can drive this popup. The ordinary Staging dialog
// continues to operate on the full queue, including paused work.
let albumEmbedding = null;

function paintAlbumEmbedding(run, phase, message, job = null) {
  if (run !== albumEmbedding) return;
  const area = $("albumEmbedding");
  area.dataset.phase = phase;
  const failed = phase === "failed", verified = phase === "verified";
  const total = Number(job?.progress?.total || job?.payload?.tracks || run.tracks);
  const completed = verified ? total : Number(job?.progress?.completed || 0);
  const side = job?.result?.side || job?.payload?.embedded_side;
  const bar = $("albumEmbeddingProgress");
  bar.max = total || 1;
  if (total && (verified || failed || job?.state === "running")) bar.value = completed;
  else bar.removeAttribute("value");
  $("albumEmbeddingLabel").textContent = verified ? "Album embedding verified"
    : failed ? "Album embedding stopped" : "Staged Album Embedding in Progress";
  $("albumEmbeddingTitle").textContent = run.title;
  $("albumEmbeddingCounts").textContent = [completed + " / " + total + " tracks",
    side && (side + " × " + side)].filter(Boolean).join(" · ");
  $("albumEmbeddingStep").textContent = failed ? "" : message;
  $("albumEmbeddingError").hidden = !failed;
  $("albumEmbeddingError").textContent = failed ? message : "";
  $("albumEmbeddingNotice").textContent = failed && completed
    ? "Tracks already written are kept. Retry uses the same staged artwork."
    : verified ? "Closing in 5 seconds." : "";
  $("retryAlbum").hidden = $("exitAlbum").hidden = !failed;
  $("retryAlbum").disabled = $("exitAlbum").disabled = !!run.busy;
}

function observeAlbumEmbedding(jobs) {
  const run = albumEmbedding;
  if (!run?.id || run.busy || run.verified) return;
  const job = jobs.find(j => j.id === run.id && j.kind === "embed-album" &&
    j.payload?.album_id === run.albumId && j.payload.embed_now);
  if (!job || job.progress?.exited || job.state === "cancelled") {
    paintAlbumEmbedding(run, "stopped", "This job is no longer in Staging. Close to review the album.");
    return;
  }
  if (job.state === "failed") {
    paintAlbumEmbedding(run, "failed", job.error || "Embedding failed", job);
    return;
  }
  if (job.state === "done" && job.result?.verified === true && job.result.tracks === job.payload.tracks) {
    run.verified = true;
    paintAlbumEmbedding(run, "verified", "All track thumbnails verified. Removed from Staging.", job);
    run.timer = setTimeout(() => {
      if (albumEmbedding === run && $("embedView").open && !$("albumEmbedding").hidden) $("embedView").close();
    }, 5000);
    return;
  }
  const paused = job.state === "paused" || job.state === "queued" &&
    (state.queueControls.pause_after_album || state.queueControls.pause_all_albums);
  paintAlbumEmbedding(run, job.state, paused ? "Paused. Close and resume from Staging."
    : job.state === "queued" ? "Waiting for the embedding worker…"
    : job.progress?.message || "Verifying artwork…", job);
}

async function embedSingleAlbum() {
  if (!$("embedAlbumButton").disabled && !albumEmbedding && state.album && state.editorMode === "album") {
    const run = albumEmbedding = {albumId:state.album.id, tracks:state.album.tracks,
      title:[state.album.artist_name, state.album.name].filter(Boolean).join(" — "), request:state.selectionRequest};
    displayProfiles.openStaging(true);
    await startSingleAlbum(run);
  }
}

async function startSingleAlbum(run) {
  if (run !== albumEmbedding || run.busy) return;
  run.busy = true;
  paintAlbumEmbedding(run, "preparing", run.id ? "Retrying the staged artwork…" : "Preparing the selected cover…");
  try {
    if (state.queueControls.pause_after_album || state.queueControls.pause_all_albums)
      throw new Error("The album queue is paused. Resume it in Staging before embedding.");
    if (run.id) {
      await post("/api/jobs/action", {action:"retry", id:run.id});
    } else {
      if (state.album?.id !== run.albumId || state.selectionRequest !== run.request)
        throw new Error("The selection changed. Close and choose the album again.");
      await stageAlbumOnce(run);
    }
  } catch (error) {
    run.busy = false;
    paintAlbumEmbedding(run, "failed", error.message);
    throw error;
  }
  run.busy = false;
  await pollJobs();
}

$("embedAlbumButton").onclick = () => runAction(() => runProcessingCommand("Preparing Album…", embedSingleAlbum));
$("retryAlbum").onclick = () => runAction(() => startSingleAlbum(albumEmbedding));
$("exitAlbum").onclick = () => runAction(async () => {
  const run = albumEmbedding;
  if (!run || run.busy) return;
  run.busy = true;
  try {
    if (run.id) {
      await post("/api/jobs/action", {action:"exit-album", id:run.id});
      void queueCompletedAlbumRefresh([run.albumId]);
    }
    if (run === albumEmbedding) $("embedView").close();
    if (run.id) await pollJobs();
  } finally { run.busy = false; }
});
$("embedView").addEventListener("close", () => {
  const run = albumEmbedding;
  if (!run || $("embedView").open) return;
  clearTimeout(run.timer);
  albumEmbedding = null;
  $("albumEmbedding").hidden = true;
  if (!run.verified || state.selectionRequest !== run.request || state.album?.id !== run.albumId) return;
  if (run.scan) {
    const current = activeArtworkDecision();
    const scan = albumScanReview(current, run.albumId);
    if (scan?.jobId !== run.scan.jobId || scan.nonce !== run.scan.nonce) return;
    state.queuedDecision = run.scan;
    state.reviewJobId = run.scan.jobId;
    runAction(() => submitQueuedDecision("__batch_return__", {savedAlbum: "Album embedding verified · " + run.title}));
  } else displayProfiles.written("album", run.request);
});


async function stageAlbumOnce(run = null) {
  if (state.writePending || state.queuedDecisionPending) return;
  state.writePending = true;
  renderReview();
  renderCandidateLaunchControl();
  let stagedRequest;
  try { stagedRequest = await stageAlbum(run); }
  finally {
    state.writePending = false;
    renderReview();
    renderCandidateLaunchControl();
  }
  if (stagedRequest !== undefined && typeof displayProfiles !== "undefined")
    displayProfiles.written("album", stagedRequest);
}
function albumScanReview(decision, albumId) {
  if (decision?.jobKind === "scan") return decision;
  if (decision?.scanReview) return decision.scanReview;
  // A direct MusicBrainz lookup can replace the visible decision while the
  // Artist scan still owns a durable prompt for this Album.
  const waiting = (state.jobs || []).find(job => job.kind === "scan" && job.state === "waiting"
    && job.progress?.prompt?.nonce && job.progress.prompt.context?.album_id === albumId);
  return waiting ? {
    jobKind: "scan", jobId: waiting.id, nonce: waiting.progress.prompt.nonce,
    context: waiting.progress.prompt.context,
  } : null;
}
async function stageAlbum(run = null) {
  if (state.incomingAlbum) return;
  if (!state.album) throw new Error("Choose an album first");
  const albumId = state.album.id, albumName = state.album.name;
  let refreshRequest = state.selectionRequest;
  const decision = activeArtworkDecision();
  const visibleScan = decision?.jobKind === "scan";
  const scanReview = albumScanReview(decision, albumId);
  if (scanReview && scanReview.context?.album_id !== albumId)
    throw new Error("Open the current Artist Album review before staging its artwork");
  const selectionIsCurrent = () => state.selectionRequest === refreshRequest && state.album?.id === albumId;
  const scanPromptIsCurrent = () => visibleScan
    ? state.queuedDecision?.jobId === scanReview.jobId && state.queuedDecision?.nonce === scanReview.nonce
    : (state.jobs || []).some(job => job.id === scanReview.jobId && job.state === "waiting"
      && job.progress?.prompt?.nonce === scanReview.nonce);
  setStatus("Staging cover and Album embedding…", "busy");
  const payload = coverPayload();
  payload.owner_selected = true;
  const choice = appliedAlbumChoice();
  if (payload.fit) await artEditor.fitCover(payload);
  if (choice) {
    if (!selectionIsCurrent() || appliedAlbumChoice()?.token !== choice.token)
      throw new Error("The MusicBrainz Advanced selection changed. Review the Album before staging.");
    payload.album_choice = choice;
  }
  if (run && (run !== albumEmbedding || !selectionIsCurrent() || (scanReview && !scanPromptIsCurrent())))
    throw new Error("The album review changed. Select the album again.");
  const result = await post("/api/jobs", {kind: "embed-album", payload, ...(run ? {embed_now:true} : {})});
  if (run) {
    if (result.already_queued || !result.id)
      throw new Error("Already in Staging. Review or remove the existing entry before embedding.");
    run.id = result.id;
    run.scan = scanReview;
  }
  if (typeof setProcessingOutcome === "function") setProcessingOutcome(
    result.already_queued ? "Already queued" : "Staged", albumName, "staged");
  if (!selectionIsCurrent() || (scanReview && !scanPromptIsCurrent())) {
    await pollJobs();
    return;
  }
  const musicBrainzClosed = decision?.jobKind === "direct-musicbrainz" && state.queuedDecision === decision
    && String(decision.context?.album_id || decision.payload?.album_id || "") === String(albumId);
  if (musicBrainzClosed) {
    // A successful stage (including an already-staged response) completes
    // this Album review. Do not leave a stale MB results workspace open over
    // an Album that is now waiting in the embedding queue.
    state.queuedDecision = null;
    state.reviewJobId = null;
    state.reviewJobState = "";
  }
  if (run) {
    // Keep the current scan prompt and edits intact until verification.
    if (musicBrainzClosed) renderWorkspace();
    return;
  }
  const followUpErrors = [];
  if (!result.already_queued) {
    refreshRequest = ++state.selectionRequest;
    ++state.searchRequest;
    clearAlbumSearchSession(false);
    state.candidates = []; state.selectedCover = null; state.upscalePreview = null;
    state.renderedPreview = {}; state.compare.clear(); state.reviewCleared = true;
    const withoutOldCover = album => album?.id === albumId
      ? {...album, cover: null, animated_cover: null, cover_meta: null, candidates: []} : album;
    state.album = withoutOldCover(state.album);
    if (Array.isArray(state.artist?.albums)) state.artist.albums = state.artist.albums.map(withoutOldCover);
    if (Array.isArray(state.albumsIndex)) state.albumsIndex = state.albumsIndex.map(withoutOldCover);
    resetCandidateFilters();
    try {
      const refreshed = await api("/api/album?id=" + encodeURIComponent(albumId));
      if (selectionIsCurrent()) {
        state.album = refreshed;
        state.reviewCleared = false;
        const useRefreshed = album => album?.id === albumId ? {...album, ...refreshed} : album;
        if (Array.isArray(state.artist?.albums)) state.artist.albums = state.artist.albums.map(useRefreshed);
        if (Array.isArray(state.albumsIndex)) state.albumsIndex = state.albumsIndex.map(useRefreshed);
      }
    } catch (error) {
      followUpErrors.push(error);
      auditEvent("post-write-refresh-failed", error.endpoint || "/api/album", {
        severity: "warning", trace_id: error.traceId || "", request_status: "failed",
        error: error.message, details: {operation: "embed-batch", album_id: albumId},
      });
    }
  }
  if (scanReview && selectionIsCurrent() && scanPromptIsCurrent()) {
    // Staging already wrote the cover. Return to the scan without a second write.
    state.queuedDecision = scanReview;
    state.reviewJobId = scanReview.jobId;
    await submitQueuedDecision("__batch_return__", {stagedAlbum: albumName});
    return;
  }
  if (!scanReview && !result.already_queued && selectionIsCurrent() && !state.reviewCleared) showSavedCover();
  try {
    await pollJobs();
  } catch (error) {
    followUpErrors.push(error);
    auditEvent("post-write-refresh-failed", error.endpoint || "/api/jobs", {
      severity: "warning", trace_id: error.traceId || "", request_status: "failed",
      error: error.message, details: {operation: "embed-batch", album_id: albumId},
    });
  }
  if (!selectionIsCurrent()) return;
  renderSources(); renderCandidates(); renderPanes(); renderHero(); renderReview();
  if (musicBrainzClosed) renderWorkspace();
  const message = result.already_queued ? "Album is already staged"
    : "Cover written and album staged · " + albumName;
  setStatus(message + (followUpErrors.length ? " · display refresh will retry" : ""));
  // A standalone stage clears the draft. Only the scan prompt advances.
  if (!scanReview && !result.already_queued) return refreshRequest;
};
async function queueAction(action, id = null, value = null, nonce = null, kind = null) {
  const result = await post("/api/jobs/action", {action, id, value, nonce, kind}); await pollJobs(); return result;
}
function queuedCandidate(option, index) {
  const dimensions = String(option.resolution || "").match(/(\d+)\D+(\d+)/);
  return {
    ...option,
    name: option.title || option.name || option.source || "Candidate " + (index + 1),
    source: option.source || "Queued review",
    kind: "cover",
    width: Number(option.width) || Number(dimensions?.[1]) || 0,
    height: Number(option.height) || Number(dimensions?.[2]) || 0,
    queueNumber: index + 1,
    queueValue: option.number ?? option.index ?? index + 1,
  };
}
function clearQueuedDecision(resume = null) {
  void cancelDirectSearch(coverActivity);
  const previous = state.queuedDecision?.previousCandidates || [];
  const previousDiagnostics = state.queuedDecision?.previousSourceDiagnostics || [];
  state.queuedDecision = resume;
  state.candidates = previous;
  state.sourceDiagnostics = previousDiagnostics;
  state.compare.clear();
  resetCandidateFilters();
  renderSources(); renderCandidates(); renderWorkspace(); renderReview();
}
async function focusQueuedAlbum(decision) {
  const albumId = decision?.context?.album_id;
  const scanArtistId = decision?.jobKind === "scan" ? String(decision?.payload?.artist_id || "") : "";
  const scopeArtistId = decision?.jobKind === "comp" ? String(decision?.payload?.artist_id || "") : "";
  const scopeKeys = Array.isArray(decision?.payload?.track_keys) ? decision.payload.track_keys : [];
  const promptTrackKey = String(decision?.context?.track_key || (scopeKeys.length === 1 ? scopeKeys[0] : ""));
  if (decision.jobKind === "comp") {
    state.compCollapsed.delete(albumId);
    state.fallbackReportExpanded = true;
    // The queue can move on inside one job, including straight into an MB
    // prompt. Release the old write and check that track as soon as it does.
    const previous = currentCompSelectionScope();
    const pending = state.pendingCompWrite;
    if (pending?.jobId === decision.jobId && pending.nonce !== decision.nonce) {
      finishQueuedCompWrite({id: decision.jobId, state: "waiting", progress: {prompt: decision}});
      if (previous && previous.album_id === albumId && previous.track_key !== promptTrackKey &&
          previous.artist_id === scopeArtistId && scopeKeys.includes(previous.track_key)) {
        await refreshVisibleCompTrackStatuses([{albumId, trackKey: previous.track_key}]);
        if (state.queuedDecision !== decision) return;
      }
    }
  }
  const staleCompTrack = decision?.jobKind === "comp" && state.compTrack
    && (state.compTrack.albumId !== albumId || (promptTrackKey && state.compTrack.key !== promptTrackKey));
  if (staleCompTrack) {
    // A queued prompt can arrive after the operator changes Artists.  Clear
    // the old Selected Artwork immediately, before the async Artist/report
    // hydration below, so it can never look attached to the new COMP result.
    state.compTrack = null; state.upscalePreview = null;
    if (state.renderedPreview) state.renderedPreview.comp = null;
    state.compThumbnailPreview = null; state.pendingCompWrite = null;
    if (typeof renderReview === "function") renderReview();
  }
  const scopedGroup = scopeArtistId === state.artist?.id && state.editorMode === "artist" && state.compReportVisible
    ? state.compGroups.find(group => group.id === albumId && scopeKeys.every(key => group.tracks.some(track => track.key === key)))
    : null;
  if (scopedGroup) {
    decision.previousCandidates = [];
    const trackKey = promptTrackKey;
    if (trackKey && scopedGroup.tracks.some(track => track.key === trackKey)
      && (state.compTrack?.albumId !== albumId || state.compTrack?.key !== trackKey))
      await selectArtistCompTrack(albumId, trackKey, false);
    return;
  }
  if (scopeArtistId) {
    const request = ++state.selectionRequest;
    const overview = scopeArtistId === state.artist?.id
      ? {artist: state.artist, comp_albums: state.compAlbums}
      : await api("/api/artist/overview?id=" + encodeURIComponent(scopeArtistId));
    if (request !== state.selectionRequest || state.queuedDecision !== decision) return;
    const compGroups = await api("/api/artist/comp-report?id=" + encodeURIComponent(scopeArtistId));
    if (request !== state.selectionRequest || state.queuedDecision !== decision) return;
    const group = compGroups.find(item => item.id === albumId);
    if (!group || !scopeKeys.length || scopeKeys.some(key => !group.tracks.some(track => track.key === key)))
      throw new Error("Queued COMP work no longer matches this Artist's report");
    if (state.editorMode !== "artist" || !state.compReportVisible || state.artist?.id !== scopeArtistId)
      ++state.compReportRequest;
    ++state.compStatusRequest; ++state.compTrackRequest;
    state.artist = overview.artist; state.artistMetadata = null; state.album = null;
    state.compAlbums = overview.comp_albums || []; state.compGroups = primeArtistCompReport(scopeArtistId, compGroups);
    state.editorMode = "artist"; state.workspace = "find";
    state.fallbackTracks = []; state.fallbackTrack = null; state.upscalePreview = null;
    state.compReportLoading = false; state.compReportVisible = true; state.compPreviewMode = false;
    state.compTrack = null; decision.previousCandidates = [];
    renderLibrary(); renderHero(); renderSources(); renderCandidates(); renderWorkspace();
    loadArtistMetadata(scopeArtistId);
    const trackKey = promptTrackKey;
    if (trackKey && group.tracks.some(track => track.key === trackKey))
      await selectArtistCompTrack(albumId, trackKey, false);
    return;
  }
  if (!albumId) return;
  if (state.album?.id === albumId) {
    if (decision.jobKind === "comp" && state.editorMode === "fallback" && promptTrackKey
      && state.fallbackTrack?.key !== promptTrackKey)
      await selectFallbackTrack(promptTrackKey, false, false);
    return;
  }
  const request = ++state.selectionRequest;
  const album = await api("/api/album?id=" + encodeURIComponent(albumId));
  if (request !== state.selectionRequest || state.queuedDecision !== decision) return;
  let artist = state.artist, compAlbums = state.compAlbums;
  const overviewArtistId = scanArtistId || album.artist_id;
  if ((scanArtistId && artist?.id !== scanArtistId)
    || (!scanArtistId && !albumInCurrentArtistContext(albumId) && artist?.id !== album.artist_id)) {
    const overview = await api("/api/artist/overview?id=" + encodeURIComponent(overviewArtistId));
    if (request !== state.selectionRequest || state.queuedDecision !== decision) return;
    artist = overview.artist; compAlbums = overview.comp_albums || [];
  }
  const fallback = Boolean(album.fallback || ["fallback", "misc-curated"].includes(album.library_group));
  const tracks = fallback ? await api("/api/fallback/tracks?id=" + encodeURIComponent(albumId)) : [];
  if (request !== state.selectionRequest || state.queuedDecision !== decision) return;
  const sameArtist = !!artist && state.artist === artist;
  state.artist = artist;
  if (!sameArtist) state.artistMetadata = null;
  state.album = album; state.compAlbums = compAlbums;
  state.editorMode = fallback ? "fallback" : "album"; state.workspace = "find";
  state.fallbackTracks = tracks.map(retainVerifiedCompTrack).sort(compareCompTrackFiles); state.fallbackTrack = null; state.upscalePreview = null;
  state.compGroups = []; state.compReportVisible = false; state.compTrack = null;
  decision.previousCandidates = fallback ? [] : album.candidates || [];
  if (scanArtistId) {
    state.libraryMode = "artists";
    state.artistBatchDefaultId = null;
    state.mediaSelected.clear();
    state.mediaSelected.add(scanArtistId);
    for (const selectedId of decision.payload?.album_ids || []) state.mediaSelected.add(selectedId);
  }
  if (decision.jobKind !== "scan") markSelectedAlbum(album);
  if (sameArtist && decision.jobKind === "scan" && !fallback) renderAlbumSelection();
  else renderAll();
  if (!sameArtist || !state.artistMetadata) loadArtistMetadata(artist?.id || album.artist_id);
  if (fallback && promptTrackKey && tracks.some(track => track.key === promptTrackKey))
    await selectFallbackTrack(promptTrackKey, false, false);
}
async function submitQueuedDecision(value, {embeddingComp = false, stagedAlbum = "", savedAlbum = ""} = {}) {
  if (state.queuedDecisionPending) return;
  const decision = state.queuedDecision;
  if (!decision) throw new Error("This queued decision is no longer current");
  // Remember the originating tab before the final Needs art status
  // refresh can automatically switch the report back to All Tracks.
  if (embeddingComp && state.pendingCompWrite?.jobId === decision.jobId) {
    state.pendingCompWrite.keepEditor = usesAllTracksEditor();
    state.pendingCompWrite.trackKey = queuedCompDecisionScope(decision)?.track_key;
  }
  const scanPromptWasReplaced = () => decision.jobKind === "scan"
    && (state.queuedDecision?.jobId !== decision.jobId || state.queuedDecision?.nonce !== decision.nonce);
  state.queuedDecisionPending = true;
  if (decision.jobKind === "scan") renderCandidateLaunchControl();
  if (typeof renderProcessingStatus === "function") renderProcessingStatus();
  try {
    if (decision.jobKind === "direct-musicbrainz") {
      const selected = Number.isInteger(decision.selectedResult)
        ? decision.options?.[decision.selectedResult] : null;
      const keepCurrent = value === "b" || value === "__manual_candidates__"
        || String(value).includes("use-existing");
      if (!selected && !keepCurrent) throw new Error("Select a MusicBrainz Album first");
      if (keepCurrent) {
        clearQueuedDecision(decision.scanReview);
        setStatus("Current Album retained", "ready");
      } else {
        if (decision.context.album_id !== state.album?.id || !selected.id)
          throw new Error("Select a release for the current Album");
        const controller = new AbortController();
        decision.search = controller;
        try { await searchAlbum(selected.id, controller.signal, decision); }
        finally { decision.search = null; }
      }
      return;
    }
    try {
      await post("/api/jobs/action", {
        action: "decision", id: decision.jobId, value: String(value), nonce: decision.nonce,
      });
    } catch (error) {
      if (error?.message !== "This decision is no longer current") throw error;
      if (scanPromptWasReplaced()) return;
      if (embeddingComp) finishQueuedCompWrite({id: decision.jobId});
      clearQueuedDecision();
      setStatus("Queued decision changed · refreshing the authoritative queue…", "busy");
      await pollJobs();
      if (!state.queuedDecision) setStatus("Queued decision reconciled with current work", "ready");
      return;
    }
    if (scanPromptWasReplaced()) return;
    const label = decision.selected?.queueNumber || value;
    const musicBrainz = decision.kind === "musicbrainz-results";
    const track = [decision.context?.track_artist, decision.context?.track_title].filter(Boolean).join(" — ");
    clearQueuedDecision();
    if (savedAlbum) {
      setStatus(savedAlbum, "ready");
    } else if (stagedAlbum) {
      setStatus(`Album staged · ${stagedAlbum} · continuing Artist batch`, "busy");
    } else if (decision.jobKind === "scan" && value === "k") {
      setStatus(`Album skipped · ${decision.context.album} · continuing Artist batch`, "busy");
    } else if (embeddingComp) {
      setStatus("Preparing and verifying COMP artwork" + (track ? " · " + track : ""), "busy");
    } else if (decision.jobKind === "comp" && value === "b") {
      const scope = queuedCompDecisionScope(decision);
      const skipped = compReportGroups().find(group => group.id === scope.album_id)?.tracks.find(t => t.key === scope.track_key);
      if (skipped && !compTrackVerified(skipped)) skipped.skipped = true;
      setStatus("Track skipped · keeping the current artwork", "busy");
    } else if (["__comp_next__", "__comp_previous__", "__comp_back__"].includes(value)) {
      setStatus("Loading album previews · " + track, "busy");
    } else if (value === "__retry_sources__" || String(value).startsWith("__comp_album_") || value === "__comp_nl__") {
      setStatus("Searching candidate sources · " + track, "busy");
    } else if (musicBrainz) {
      const subject = track ? " · " + track : "";
      setStatus(value === "__retry_musicbrainz__" || (decision.context?.local_first && value === "m")
        ? "Searching MusicBrainz releases" + subject
        : "MusicBrainz release selected" + subject + " · loading artwork candidates", "busy");
    } else {
      setStatus("Queued choice " + label + " submitted · waiting for the next decision", "busy");
    }
    await pollJobs();
  } finally {
    state.queuedDecisionPending = false;
    if (decision.jobKind === "scan") renderCandidateLaunchControl();
    // Re-enable the editor as soon as the submission settles. An unchanged
    // launch label no longer causes a second render on the next job poll.
    if (decision.jobKind === "comp" && compReportGroups().length) renderCompWorkspace();
    if (typeof displayProfiles !== "undefined") displayProfiles.sync();
    if (typeof renderProcessingStatus === "function") renderProcessingStatus();
  }
}
async function selectExistingMusicBrainzArtwork(index) {
  const decision = activeArtworkDecision();
  if (decision?.kind !== "musicbrainz-results" || decision.jobKind !== "comp")
    throw new Error("Open a COMP MusicBrainz result before selecting existing artwork");
  const existing = decision.existingArtwork?.[index];
  if (!existing) throw new Error("That existing library artwork is no longer available");
  if (checkPreferredCompTrack(decision, index)) return submitQueuedDecision("m");
  clearCompDerivedPreview();
  decision.selectedExisting = index;
  if (existing.candidateNumber && existing.album_key) decision.songAlbum = existing.album_key;
  decision.selectedResult = null;
  if (decision.selected?.uploaded || existing.candidateNumber || (typeof displayProfiles !== "undefined" && displayProfiles.adaptive())) {
    decision.selected = null;
    decision.hoveredResult = null;
  }
  decision.hoveredExisting = null;
  renderMusicBrainzWorkspace();
  renderReview();
  setStatus(`${existing.candidateNumber ? "Candidate" : "Existing library artwork"} selected · ${existing.title || "Existing Album"} · Upscale Preview, edit, or EMBED Comp`, "ready");
  autoCompThumbnail(decision);
}
async function useSelectedExistingMusicBrainzArtwork() {
  const decision = activeArtworkDecision();
  const index = decision?.selectedExisting;
  const existing = Number.isInteger(index) ? decision.existingArtwork?.[index] : null;
  if (!existing) throw new Error("Select existing library artwork first");
  state.pendingMusicBrainzExisting = {
    jobId: decision.jobId, albumId: String(decision.context?.album_id || decision.payload?.album_id || ""),
    trackKey: String(decision.context?.track_key || ""), title: String(existing.title || "Existing Album"),
  };
  await submitQueuedDecision(JSON.stringify({action: "use-existing", number: index + 1}));
}
async function presentQueuedCandidates(job, prompt, options) {
  if ($("workspaceDialog").open) $("workspaceDialog").close();
  const currentDecision = state.queuedDecision;
  // A repeated poll of the same scan must not replace a local release review.
  const owner = currentDecision?.scanReview || (currentDecision?.alternateRelease && currentDecision);
  if (job.kind === "scan" && owner?.jobId === job.id && owner.nonce === prompt.nonce
      && owner.context.album_id === prompt.context?.album_id && state.album?.id === owner.context.album_id) return;
  const samePrompt = currentDecision?.jobId === job.id && currentDecision?.nonce === prompt.nonce;
  const selectedKey = samePrompt ? candidateSelectionKey(currentDecision?.selected) : "";
  const previousCandidates = state.queuedDecision?.previousCandidates ||
    (state.incomingAlbum?.owner === job.id ? state.album?.candidates || [] : state.candidates);
  const previousSourceDiagnostics = state.queuedDecision?.previousSourceDiagnostics || state.sourceDiagnostics;
  const authority = job.progress?.current?.fallback_authority || {};
  const context = {...(prompt.context || {})};
  context.track_title ||= authority.track || "";
  context.track_artist ||= authority.artist || "";
  const uploaded = samePrompt ? currentDecision.uploadedCandidates || [] : [];
  const candidates = [...uploaded, ...options.map(queuedCandidate)];
  const pendingExisting = state.pendingMusicBrainzExisting?.jobId === job.id
    ? state.pendingMusicBrainzExisting : null;
  const existingCandidate = pendingExisting && !samePrompt
    ? candidates.find(candidate => String(candidate.source || "").toLowerCase().includes("local")) || candidates[0] || null
    : null;
  const diagnostics = job.progress?.current?.diagnostics?.items || [];
  const candidatesUnchanged = samePrompt && state.candidates.length === candidates.length
    && state.candidates.every((candidate, index) => candidateSelectionKey(candidate) === candidateSelectionKey(candidates[index]));
  const diagnosticsUnchanged = samePrompt
    && JSON.stringify(state.sourceDiagnostics || []) === JSON.stringify(diagnostics);
  // Keep the same owner as the open edition picker and MusicBrainz menu.
  // Replacing just the decision would leave their selection guards stale.
  if (job.kind === "scan" && samePrompt && candidatesUnchanged && diagnosticsUnchanged) return;
  const incoming = job.kind === "scan" && finishIncomingAlbum(job.id, context.album_id, candidates);
  const selected = candidatesUnchanged ? currentDecision.selected
    : incoming || existingCandidate || (selectedKey ? candidates.find(candidate => candidateSelectionKey(candidate) === selectedKey) || null : null);
  state.queuedDecision = {
    jobId: job.id, jobKind: job.kind, nonce: prompt.nonce, kind: context.kind || "", context,
    payload: job.payload || {}, previousCandidates, previousSourceDiagnostics,
    selected, uploadedCandidates: uploaded,
    authority: {...authority, ...(context.authority || {})},
    diagnostics, authoritySaved: job.progress?.current?.authority_saved || null,
  };
  state.workspace = "find";
  state.candidates = candidatesUnchanged ? state.candidates : candidates;
  state.sourceDiagnostics = state.queuedDecision.diagnostics;
  if (!samePrompt || !candidatesUnchanged) {
    if (!state.candidateFilterLocked) state.activeSource = "";
    state.compare.clear(); resetCandidateFilters();
  }
  if (!samePrompt) {
    if (job.kind === "scan") state.albumEditionTarget = null;
    if (job.kind === "scan" && !state.candidateFilterLocked) {
      state.quickCandidateSource = null;
      $("candidateSearch").value = "";
    }
    if (!incoming && job.kind === "scan" && typeof displayProfiles !== "undefined" && displayProfiles.adaptive()) {
      cancelArtworkPreviewRender();
      state.selectedCover = null;
      state.reviewCleared = false;
      state.fx.album = {};
      delete state.fit.album;
      state.renderedPreview.album = null;
      state.upscalePreview = null;
    }
    const owner = state.queuedDecision;
    await focusQueuedAlbum(owner);
    if (job.kind === "scan" && state.queuedDecision === owner && !owner.selected && state.album?.id === context.album_id)
      owner.selected = preferredAlbumCover(candidates);
  }
  if (!state.queuedDecision || state.queuedDecision.jobId !== job.id) return;
  if (existingCandidate) state.pendingMusicBrainzExisting = null;
  if (state.pendingCompWrite?.jobId === job.id && state.pendingCompWrite.nonce !== prompt.nonce)
    finishQueuedCompWrite(job);
  // Polling repeats the same waiting prompt. Replacing the candidate DOM on
  // every poll can cancel a touch/click in progress (especially on iPad) and
  // makes a retained selection appear to clear. The nonce identifies the
  // prompt, so leave an unchanged prompt's interactive DOM in place.
  if (samePrompt && candidatesUnchanged && diagnosticsUnchanged) return;
  renderWorkspace(); renderSources(); renderCandidates(); renderReview();
  setStatus(existingCandidate
    ? `Existing library artwork selected · ${pendingExisting.title} · Upscale Preview or EMBED Comp`
    : "Queued artwork review · select a candidate, then save from Selected Artwork");
}
async function presentQueuedMusicBrainz(job, prompt, options) {
  if ($("workspaceDialog").open) $("workspaceDialog").close();
  const currentDecision = state.queuedDecision;
  const owner = currentDecision?.scanReview || (currentDecision?.alternateRelease && currentDecision);
  if (job.kind === "scan" && owner?.jobId === job.id && owner.nonce === prompt.nonce
      && owner.context.album_id === prompt.context?.album_id && state.album?.id === owner.context.album_id) return;
  // Polling may return the same waiting prompt while the operator is choosing
  // an edition.  Keep that browser-local choice until a decision is submitted;
  // submitQueuedDecision clears queuedDecision before a genuinely new prompt.
  const samePrompt = currentDecision?.jobId === job.id && currentDecision?.nonce === prompt.nonce;
  const preserveSelection = samePrompt && currentDecision?.kind === "musicbrainz-results";
  if (preserveSelection && typeof document !== "undefined"
      && ($("advancedDialog")?.open || document.activeElement?.closest(".comp-song-albums"))) return;
  const existingArtwork = (job.progress?.current?.musicbrainz_existing?.items || []).map(item =>
    job.kind === "comp" && !["embedded-track", "artist-album-cover", "artist-album-cover-title"].includes(item?.kind)
      ? null : item);
  const found = job.kind === "comp" && prompt.context?.candidate_results;
  if (found) {
    found.candidates.forEach((item, index) => {
      const candidate = {...item, kind: "cover", album_key:item.album_key || found.selected_album,
        title: item.title || found.album, artist: item.artist || found.artist, candidateNumber: index + 1};
      candidate.album_ref = candidateAlbumRef(candidate);
      existingArtwork.push(candidate);
    });
  }
  const preferred = state.compPreferredAlbum;
  const scoped = preferred && preferred.scope === compPreferenceScope(job.payload);
  const matches = item => scoped && compPreferenceSource(item) && item.album_ref === preferred.albumRef;
  let preferredIndex = existingArtwork.findIndex(item => matches(item) && item.provider === preferred.provider);
  if (preferredIndex < 0) preferredIndex = existingArtwork.findIndex(matches);
  const preferredChoice = scoped && found?.albums?.find(item => candidateAlbumRef(item) === preferred.albumRef);
  const previousCandidates = state.queuedDecision?.previousCandidates ||
    (state.incomingAlbum?.owner === job.id ? state.album?.candidates || [] : state.candidates);
  const previousSourceDiagnostics = state.queuedDecision?.previousSourceDiagnostics || state.sourceDiagnostics;
  const authority = job.progress?.current?.fallback_authority || {};
  const context = {...(prompt.context || {})};
  context.track_title ||= authority.track || "";
  context.track_artist ||= authority.artist || "";
  state.queuedDecision = {
    jobId: job.id, jobKind: job.kind, nonce: prompt.nonce, kind: "musicbrainz-results", context,
    payload: job.payload || {}, previousCandidates, previousSourceDiagnostics,
    selected: preserveSelection && currentDecision.selected?.uploaded ? currentDecision.selected : null,
    songAlbum: preserveSelection ? currentDecision.songAlbum : found?.selected_album || preferredChoice?.album_key,
    options: preserveSelection ? currentDecision.options : [...options],
    selectedResult: preserveSelection ? currentDecision.selectedResult : null,
    hoveredResult: null,
    selectedExisting: preserveSelection ? currentDecision.selectedExisting
      : preferredIndex >= 0 ? preferredIndex : null,
    hoveredExisting: null,
    artistFilter: preserveSelection ? currentDecision.artistFilter : "",
    releaseTypeFilter: preserveSelection ? currentDecision.releaseTypeFilter : "",
    existingArtwork,
    authority: {...authority, ...(context.authority || {})},
    diagnostics: job.progress?.current?.diagnostics?.items || [], authoritySaved: job.progress?.current?.authority_saved || null,
  };
  const review = state.queuedDecision;
  const verifyPreferred = !samePrompt && preferredIndex >= 0 && checkPreferredCompTrack(review, preferredIndex);
  const pendingIdentity = preferredIndex >= 0 && existingArtwork[preferredIndex].kind === "artist-album-cover-title"
    && !context.local_first && context.identity?.status !== "valid";
  if (verifyPreferred || (!samePrompt && pendingIdentity)) review.selectedExisting = null;
  state.workspace = "find";
  state.candidates = found?.candidates || [];
  state.sourceDiagnostics = state.queuedDecision.diagnostics;
    if (!state.candidateFilterLocked) state.activeSource = "";
    state.compare.clear(); resetCandidateFilters();
  if (!samePrompt) await focusQueuedAlbum(state.queuedDecision);
  if (!state.queuedDecision || state.queuedDecision.jobId !== job.id) return;
  renderWorkspace(); renderSources(); renderCandidates(); renderReview();
  const track = [context.track_artist, context.track_title].filter(Boolean).join(" — ");
  const familyCount = new Set(options.map(option => String(option.family_id || option.release_group_id || option.id || "")).filter(Boolean)).size;
  const identity = context.identity || {};
  const artworkMiss = state.queuedDecision.diagnostics.map(item =>
    String(Array.isArray(item) ? item[1] : item?.message || item || ""))
    .find(message => message.includes("has no artwork candidates"));
  const message = context.local_first
    ? (found?.albums?.length ? "Review song artwork · " : "Matching library artwork · ") + (track || "review existing or search MusicBrainz")
    : artworkMiss
    ? `${artworkMiss} · ${options.length} MusicBrainz ${options.length === 1 ? "result remains" : "results remain"}${track ? ` for ${track}` : ""}`
    : identity.status === "valid"
    ? "MusicBrainz Recording ID verified" + (identity.used_fuzzy_search ? " · same-artist title suggestions available" : "")
      + ` · ${familyCount} release ${familyCount === 1 ? "family" : "families"}`
    : "MusicBrainz identity review" + (track ? " · " + track : "")
      + (familyCount ? ` · ${familyCount} release ${familyCount === 1 ? "family" : "families"}` : " · no selectable release families");
  if (verifyPreferred) {
    setStatus("Checking MusicBrainz for this Track before reusing Album artwork…", "busy");
    // Let the current poll and any prior decision settle first. Do not replay
    // a stale prompt or submit an embed as part of checking a preference.
    setTimeout(() => {
      if (activeArtworkDecision() !== review || state.queuedDecisionPending || state.launchStopping
          || !checkPreferredCompTrack(review, preferredIndex) || review.selectedExisting !== null) return;
      runAction(() => submitQueuedDecision("m"));
    }, 0);
    return;
  }
  setStatus(message, context.local_first || familyCount ? "ready" : "error");
  if (!samePrompt && job.kind === "comp" && typeof compReleaseHistory === "function" && $("taskReport")) {
    const decision = state.queuedDecision;
    const release = compReleaseHistory(decision).preferred;
    const index = release ? decision.options.findIndex(option => option.id === release) : -1;
    if (index >= 0 && preferredIndex < 0) previewMusicBrainzResult(decision, index, true);
    else if (preferredIndex >= 0 && !pendingIdentity) autoCompThumbnail(decision);
  }
}
// An Album preference selects pixels, never a previous Track's identity.
// Local-first title matches need the current prompt's MusicBrainz check before
// applying that preference. The worker retains the same local artwork rows.
function checkPreferredCompTrack(decision, index) {
  const item = decision.existingArtwork?.[index], preferred = state.compPreferredAlbum;
  return decision.jobKind === "comp" && decision.context?.local_first
    && item?.kind === "artist-album-cover-title" && preferred?.scope
    && preferred.scope === compPreferenceScope(decision.payload) && preferred.albumRef === item.album_ref;
}
function inStaging(job) {
  return job.kind === "embed-album" && !job.progress?.exited
    && !(job.payload?.embed_now && job.state === "done" && job.result?.verified);
}

function removableBatchJobs(jobs, action) {
  return jobs.filter(job => inStaging(job) && !job.payload?.embed_now && (action === "remove-paused"
    ? job.state === "paused" && job.progress?.manual_pause
    : job.state === "failed"));
}

let batchClose = null;
function cancelBatchClose() {
  clearTimeout(batchClose?.timer);
  batchClose = null;
}
$("embedView").addEventListener("close", cancelBatchClose);

function observeBatchCompletion(jobs, priorJobs) {
  // Only close the open manual dialog on a fresh transition. History from
  // an earlier batch must not start a timer when Staging is reopened.
  if (!$("embedView").open || !$("albumEmbedding").hidden || jobs.some(inStaging)) {
    cancelBatchClose();
    return;
  }
  const released = jobs.filter(job => job.progress?.exited && !job.payload?.embed_now
    && priorJobs.has(job.id) && inStaging(priorJobs.get(job.id)));
  if (!released.length || batchClose) return;
  // The server keeps a bounded recent history. A larger batch can release
  // additional verified rows that disappear from the same poll.
  const ids = new Set(jobs.map(job => job.id));
  const count = released.filter(job => job.state === "done" && job.result?.verified).length
    + [...priorJobs.values()].filter(job => !ids.has(job.id) && inStaging(job)
      && job.state === "done" && job.result?.verified).length;
  batchClose = {
    message: count ? count + (count === 1 ? " album verified" : " albums verified") + " and removed from Staging."
      : "No albums left in Staging.",
    timer: setTimeout(() => {
      if ($("embedView").open && $("albumEmbedding").hidden && !state.jobs.some(inStaging)) $("embedView").close();
      cancelBatchClose();
    }, 5000),
  };
}

function renderQueue() {
  const host = $("embedQueue");
  const jobs = (state.jobs || []).filter(inStaging);
  if (jobs.length || !$("albumEmbedding").hidden) cancelBatchClose();
  $("embedView").classList.toggle("batch-finished", !!batchClose);
  const queuePaused = state.queueControls.pause_after_album || state.queueControls.pause_all_albums;
  // Do not detach controls or reload cover images on unchanged heartbeats.
  const cardsKey = JSON.stringify([!!queuePaused, jobs.map(job => [
    job.id, job.state, job.error, job.payload?.artist, job.payload?.name, job.payload?.tracks,
    job.payload?.cover, job.payload?.cover_width, job.payload?.cover_height, job.payload?.embedded_side,
    job.payload?.preferred_size, job.progress?.total, job.progress?.completed,
    job.result?.tracks, job.result?.side, job.result?.verified,
  ])]);
  if (host.cardsKey !== cardsKey) {
    renderQueueCards(host, jobs, queuePaused);
    host.cardsKey = cardsKey;
  }
  return renderQueueSummary(jobs, queuePaused);
}

function renderQueueCards(host, jobs, queuePaused) {
  clear(host);
  if (!jobs.length) host.append(node("p", "empty-copy", "No albums queued yet."));
  for (const job of jobs) {
    const title = [job.payload?.artist, job.payload?.name].filter(Boolean).join(" — ") || "Album embedding";
    const gated = job.state === "queued" && queuePaused;
    const stateLabel = gated ? "paused" : job.state === "staged" ? "staged" : job.state === "done" ? "completed" : job.state;
    const total = Number(job.progress?.total || job.result?.tracks || job.payload?.tracks || 0);
    const completed = job.state === "done" ? total : Number(job.progress?.completed || 0);
    const side = Number(job.result?.side || job.payload?.embedded_side || 0);
    const detail = [stateLabel, total ? `${completed}/${total} tracks` : "", side ? `embedded ${side} × ${side}` : ""].filter(Boolean).join(" · ");
    const preferred = job.state !== "done" && job.state !== "failed" && !!job.payload?.preferred_size;
    const card = node("div", "queue-card state-" + job.state + (preferred ? " preferred-size" : "")), copy = node("div", "row-copy");
    if (job.payload?.cover) card.append(image(job.payload.cover, "queue-cover", (job.payload?.name || "Album") + " staged cover"));
    copy.append(node("strong", "", title), node("small", "", detail));
    if (job.payload?.cover_width && job.payload?.cover_height)
      copy.append(node("small", "queue-resolution", `staged cover resolution ${job.payload.cover_width} × ${job.payload.cover_height}`));
    if (preferred) copy.append(node("small", "queue-preferred", "Preferred embedded size detected · explicit embed will still replace it"));
    if (job.state === "done") copy.append(node("p", "operation-success", `Completed write · ${total} tracks verified`));
    if (job.error) copy.append(node("p", "operation-error", job.error)); card.append(copy);
    if (job.state === "failed") {
      actionButton("Retry", () => queueAction("retry", job.id), card).classList.add("retry-album");
      actionButton("Error / Exit", () => queueAction("exit-album", job.id), card).classList.add("exit-album");
    } else if (job.state !== "done") {
      actionButton("Review", () => reviewStagedAlbum(job.id), card);
      if (job.state === "paused") actionButton("Resume", () => queueAction("retry", job.id), card);
      if (["running", "waiting", "queued"].includes(job.state)) actionButton("Pause", () => queueAction("pause", job.id), card);
      else actionButton("Remove", () => runProcessingCommand("Removing Album from the queue · " + title,
        () => queueAction("remove", job.id)), card).dataset.processingControl = "";
    }
    host.append(card);
  }
}

function renderQueueSummary(jobs, queuePaused) {
  const pending = jobs.filter(job => !["done", "failed", "cancelled"].includes(job.state));
  state.embedQueue = pending.map(job => ({...job.payload, id: job.payload.album_id, jobState: job.state}));
  $("embedTab").classList.toggle("has-queued-albums", !!pending.length);
  const active = jobs.find(job => job.state === "running");
  const activeTotal = Number(active?.progress?.total || active?.payload?.tracks || 0);
  const activeCompleted = Number(active?.progress?.completed || 0);
  const activeProgress = active
    ? `Embedding ${activeCompleted}/${activeTotal || "?"} tracks${active.progress?.message ? ` · ${active.progress.message}` : ""}`
    : "";
  const staged = jobs.filter(job => job.state === "staged").length;
  const queued = jobs.filter(job => job.state === "queued").length;
  const paused = jobs.filter(job => job.state === "paused").length + (queuePaused ? queued : 0);
  const failed = jobs.filter(job => job.state === "failed").length;
  const waitingScan = queued && !active && !queuePaused
    && !jobs.some(job => job.state === "queued" && job.payload?.embed_now)
    && (state.jobs || []).find(job => job.kind === "scan" && job.state === "waiting" && job.progress?.prompt?.nonce);
  $("resumeArtistReview").hidden = !waitingScan;
  let waitingStatus = "";
  if (!active && queued) {
    waitingStatus = queuePaused ? "Album embedding queue paused"
      : waitingScan ? "Album embedding queued · waiting for the Artist Album review"
      : "Album embedding queued · waiting for the worker";
  }
  $("startStaged").disabled = !staged;
  $("removePaused").disabled = !removableBatchJobs(jobs, "remove-paused").length;
  $("removeErrored").disabled = !removableBatchJobs(jobs, "exit-errors").length;
  const queueCounts = jobs.length
    ? `${active ? 1 : 0} running · ${queuePaused ? 0 : queued} queued · ${staged} staged · ${paused} paused · ${failed} failed.`
    : "No albums staged for embedding.";
  const activity = activeProgress || waitingStatus;
  const summary = batchClose?.message || activity || queueCounts;
  if ($("embedQueueStatus").textContent !== summary) $("embedQueueStatus").textContent = summary;
  const footer = batchClose ? "Closing in 5 seconds." : activity ? queueCounts : jobs.length
    ? jobs.filter(job => job.state === "done").length + " of " + jobs.length + " albums complete" : "";
  if ($("embedQueueFooter").textContent !== footer) $("embedQueueFooter").textContent = footer;
  if (stagedAlbumReview) renderStagedAlbumReview(stagedAlbumReview);
  return waitingStatus;
};
let stagedAlbumReview = null;
function currentStagedReviewJob(review) {
  if (stagedAlbumReview !== review || !$("workspaceDialog").open
      || !$("dialogBody").contains(review.diagnostics)) return null;
  return (state.jobs || []).find(job => job.id === review.id && inStaging(job));
}
function renderStagedAlbumReview(review) {
  const job = currentStagedReviewJob(review);
  if (!job) review.result = null;
  else if (review.result?.revision !== job.revision) review.result = null;
  review.refresh.disabled = !job || review.pending;
  if (review.retry) review.retry.hidden = !["failed", "paused"].includes(job?.state);
  review.status.textContent = job
    ? [job.state === "done" ? "Completed" : job.state, job.progress?.message].filter(Boolean).join(" · ")
    : "This job is no longer in the queue.";
  review.jobError.textContent = job?.error || "";
  review.jobError.hidden = !job?.error;
  clear(review.diagnostics);
  const diagnostic = review.result?.diagnostic;
  if (!diagnostic) {
    review.diagnostics.append(node("p", "", review.pending ? "Checking staged artwork…" : "Staged artwork diagnostics are unverified."));
    if (review.result?.requestError)
      review.diagnostics.append(node("p", "operation-error", review.result.requestError));
    return;
  }
  for (const [label, error] of [["Preview artwork", diagnostic.preview_error], ["Prepared artwork and Album", diagnostic.prepared_error]]) {
    review.diagnostics.append(node("p", error ? "operation-error" : "", label + (error ? " · " + error : " · verified at last check")));
  }
}
async function refreshStagedAlbumDiagnostic(review) {
  const job = currentStagedReviewJob(review);
  if (!job || !job.revision || review.pending) return;
  review.result = null;
  review.pending = true;
  renderStagedAlbumReview(review);
  try {
    const query = new URLSearchParams({id: job.id, revision: job.revision});
    const result = await api("/api/jobs/staged-album-diagnostic?" + query, {cache: "no-store"});
    if (result.id === job.id && result.revision === job.revision
        && currentStagedReviewJob(review)?.revision === result.revision) review.result = result;
  } catch (error) {
    if (currentStagedReviewJob(review)?.revision === job.revision)
      review.result = {revision: job.revision, requestError: error.message};
  } finally {
    review.pending = false;
    if (stagedAlbumReview === review && $("dialogBody").contains(review.diagnostics))
      renderStagedAlbumReview(review);
  }
}
async function reviewStagedAlbum(id) {
  const job = (state.jobs || []).find(item => item.id === id && item.kind === "embed-album");
  if (!job) return;
  state.reviewJobId = null;
  const body = dialog("Staged Album diagnostics");
  const status = node("p", "", ""), jobError = node("p", "operation-error", "");
  const diagnostics = node("div");
  diagnostics.setAttribute("aria-live", "polite");
  body.append(node("p", "", job.payload?.name || "Album"), status, jobError, diagnostics);
  const review = {id, status, jobError, diagnostics, pending: false, result: null};
  review.refresh = actionButton("Refresh diagnostics", () => refreshStagedAlbumDiagnostic(review), body);
  review.retry = actionButton("Resume", () => queueAction("retry", id), body);
  stagedAlbumReview = review;
  await refreshStagedAlbumDiagnostic(review);
}
async function refreshCompletedAlbum(albumId) {
  if (!albumId) return;
  const selection = state.selectionRequest;
  const savedHere = albumEmbedding?.verified && !albumEmbedding.scan &&
    albumEmbedding.albumId === albumId && albumEmbedding.request === selection;
  const selectedArtistId = state.artist?.id || "";
  const affectsSelectedArtist = !!selectedArtistId
    && typeof albumInCurrentArtistContext === "function"
    && albumInCurrentArtistContext(albumId);
  const album = await api("/api/album?id=" + encodeURIComponent(albumId));
  publishAlbumStatus(album);
  if (savedHere && state.selectionRequest === selection && state.album?.id === albumId &&
      state.editorMode === "album" && !activeArtworkDecision() && !albumSearchActivity) showSavedCover();
  if (state.selectionRequest !== selection) return;
  // An owned album's fresh catalog snapshot contains the same completion
  // evidence as the overview. Keep the artist, ratings and other cards intact.
  if (state.artist?.id === album.artist_id && state.artist?.albums?.some(a => a.id === albumId)
      && !album.fallback && !state.compReportVisible && state.libraryMode === "artists") {
    syncSelectedArtistStatus();
    refreshAlbumRows(albumId);
    if (state.editorMode !== "album") renderHero();
    if (state.album?.id === albumId) { renderPanes(); renderReview(); }
    displayProfiles.sync();
    return;
  }
  renderLibrary(); renderHero(); renderPanes(); renderReview();
  // A Featured, soundtrack, V/A, or normalized-alias Album can contribute to
  // the selected Artist while retaining another physical owner row. Refresh
  // the visible presentation identity, not only album.artist_id.
  if (state.selectionRequest !== selection) return;
  if (affectsSelectedArtist || state.artist?.id === album.artist_id) {
    const refreshArtistId = affectsSelectedArtist ? selectedArtistId : album.artist_id;
    const overview = await api("/api/artist/overview?id=" + encodeURIComponent(refreshArtistId));
    if (state.selectionRequest === selection && state.artist?.id === refreshArtistId) {
      state.artist = overview.artist;
      state.compAlbums = overview.comp_albums || [];
      if (!state.compReportVisible) state.compGroups = [];
      publishAlbumStatus(album);
      if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
      renderLibrary(); renderHero();
    }
  }
}
function refreshCompLibraryStatus() {
  if (state.libraryMode !== "artists") {
    renderLibrary();
  } else if (state.artist) {
    refreshLibraryArtistRow(state.artist.id, {statusOnly: true});
  }
}
function assignVisibleCompTrackStatus(albumId, trackKey, value) {
  const status = normalizedCompTrackStatus(value);
  const update = track => {
    if (!track || track.key !== trackKey) return;
    const completed = status === "green" || status === "purple"
      ? true
      : status === "blue"
        ? false
        : Boolean(track.completed);
    applyCompTrackStatus(track, {...value,
      status,
      completed,
    });
  };
  for (const groups of [state.compGroups, state.compAlbums]) {
    const group = (groups || []).find(item => item.id === albumId);
    for (const track of group?.tracks || []) update(track);
  }
  if (state.album?.id === albumId) {
    for (const track of state.fallbackTracks || []) update(track);
  }
  if (state.compTrack?.albumId === albumId) update(state.compTrack);
  if (state.album?.id === albumId) update(state.fallbackTrack);
}
async function refreshVisibleCompTrackStatuses(targets) {
  const unique = [...new Map((targets || []).filter(target => target?.albumId && target?.trackKey)
    .map(target => [target.albumId + "\u0000" + target.trackKey, target])).values()];
  if (!unique.length) return;
  const selection = state.selectionRequest, report = state.compReportRequest;
  const current = () => selection === state.selectionRequest && report === state.compReportRequest;
  for await (const {batch, results} of compStatusBatches(unique, current)) {
    if (!current()) return;
    results.forEach((result, index) => {
      const target = batch[index];
      assignVisibleCompTrackStatus(target.albumId, target.trackKey,
        result.status === "fulfilled" ? result.value : {
          status: "check-error", repairable: false,
          checkError: result.reason?.message || "Thumbnail validation failed",
        });
    });
  }
  if (!current()) return;
  if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
  refreshCompLibraryStatus(); renderHero(); renderCandidates(); renderReview();
}
// Retain scoped verification work when the album is not open. Reuse the
// existing heartbeat and process at most one Fallback album per poll.
const pendingFallbackNameRefresh = new Map();

async function refreshOpenCompReport() {
  let targets = [];
  if (state.editorMode === "fallback" && state.album) {
    targets = state.fallbackTracks
      .map(track => ({albumId: state.album.id, trackKey: track.key}));
  } else if (state.artist) {
    const groups = state.compReportVisible && state.compGroups.length
      ? state.compGroups : state.compAlbums;
    targets = groups.flatMap(group => (group.tracks || [])
      .map(track => ({albumId: group.id, trackKey: track.key})));
  }
  refreshCompLibraryStatus(); renderHero(); renderCandidates(); renderReview();
  await refreshVisibleCompTrackStatuses(targets);
}
function offerUploadedCompRetry(albumId, result) {
  // Only retry verification of the picture we just read back. A replaced
  // picture, a completed track or a different report gets no retry action.
  const group = compReportGroups().find(group => group.id === albumId);
  const track = group?.tracks.find(item => item.key === result.track_key);
  if (!track || !result.artwork_sha256 || track.save_existing_sha256 !== result.artwork_sha256
      || displayedCompTrackStatus(track) !== "blue" || track.completed) return;
  track.saveMusicBrainzRetry = result.musicbrainz_retry;
  track.saveError = `Artwork embedded · ${result.musicbrainz_retry.message} · Retry verification or accept with Save COMP`;
  renderCompWorkspace();
}

async function refreshQueuedAlbumAfterSave(job = null) {
  if (job?.kind === "comp") {
    const artistId = String(job.payload?.artist_id || "");
    const albumId = String(job.payload?.album_id || "");
    const trackKeys = [...new Set(job.payload?.track_keys || [])];
    const inScope = () => artistId
      ? state.editorMode === "artist" && state.artist?.id === artistId
      : state.editorMode === "fallback" && state.album?.id === albumId;
    if (!inScope()) return;
    if (albumId && trackKeys.length) {
      // The report already has the album. Only recheck the tracks in this job.
      const selection = () => artistId ? state.compTrack : state.fallbackTrack;
      const selected = selection();
      await refreshVisibleCompTrackStatuses(trackKeys.map(trackKey => ({albumId, trackKey})));
      if (inScope()) for (const result of job.result?.upload_retries || []) offerUploadedCompRetry(albumId, result);
      if (!inScope() || !selected || selected !== selection() || (artistId && selected.albumId !== albumId)
          || !trackKeys.includes(selected.key)) return;
      // A completed status still describes the old selection until its actual
      // embedded image is read back. Keep this scoped to the visible track.
      const digest = selected.front_sha256;
      const saved = await api("/api/fallback/track?id=" + encodeURIComponent(albumId)
        + "&key=" + encodeURIComponent(selected.key)).catch(() => null);
      if (saved && inScope() && selected === selection() && selected.front_sha256 === digest) {
        const {image, width, height, bytes} = saved;
        Object.assign(selected, {image, width, height, bytes});
        renderCompWorkspace();
        // An Artist review can end on the last saved track of a multi-track album.
        const pending = state.pendingCompWrite;
        if (pending?.jobId === job.id && (artistId ? pending.trackKey === selected.key : trackKeys.length === 1)) {
          if (artistId) state.compPreviewMode = true;
          else state.fallbackPreviewMode = true;
          return pending.keepEditor && !!image;
        }
      }
      return;
    }
  }
  if (state.editorMode === "artist" && state.compReportVisible && state.artist) {
    if (state.compTrack?.albumId && state.compTrack?.key)
      await refreshVisibleCompTrackStatuses([{
        albumId: state.compTrack.albumId, trackKey: state.compTrack.key,
      }]);
    else { renderHero(); renderCandidates(); renderReview(); }
    return;
  }
  const albumId = state.album?.id;
  if (!albumId) return;
  const selection = state.selectionRequest;
  const album = await api("/api/album?id=" + encodeURIComponent(albumId));
  if (state.selectionRequest !== selection || state.album?.id !== albumId) return;
  publishAlbumStatus(album);
  if (state.artist?.id === album.artist_id && state.editorMode === "album" &&
      state.libraryMode === "artists" && state.artist.albums?.some(a => a.id === albumId)) {
    syncSelectedArtistStatus();
    renderAlbumSelection();
    return;
  }
  if (state.artist?.id === album.artist_id) {
    const artist = await api("/api/artist?id=" + encodeURIComponent(album.artist_id));
    if (state.selectionRequest !== selection || state.artist?.id !== album.artist_id) return;
    state.artist = artist;
    publishAlbumStatus(album);
    if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
  }
  if (state.editorMode === "fallback") {
    const selectedKey = state.fallbackTrack?.key || "";
    state.fallbackTracks = (await api("/api/fallback/tracks?id=" + encodeURIComponent(albumId))).map(retainVerifiedCompTrack).sort(compareCompTrackFiles);
    if (selectedKey && state.fallbackTracks.some(track => track.key === selectedKey)) {
      await selectFallbackTrack(selectedKey, state.fallbackPreviewMode, false);
    } else {
      state.fallbackTrack = null;
      renderLibrary(); renderHero(); renderSources(); renderCandidates(); renderWorkspace();
    }
    await probeFallbackStatuses();
    return;
  }
  renderLibrary(); renderHero(); renderSources(); renderCandidates(); renderWorkspace();
}
let jobsPolling = null, jobsPollAgain = false, lastPrompt = "";
const completedAlbumRefreshes = new Set();
let refreshingCompletedAlbums = false;
async function queueCompletedAlbumRefresh(albums) {
  for (const id of albums) completedAlbumRefreshes.add(id);
  if (refreshingCompletedAlbums || !completedAlbumRefreshes.size) return;
  refreshingCompletedAlbums = true;
  try {
    for (const id of completedAlbumRefreshes) {
      try { await refreshCompletedAlbum(id); }
      catch (error) {
        auditEvent("post-write-refresh-failed", error.endpoint || "/api/album", {
          severity: "warning", request_status: "failed", error: error.message, details: {album_id: id},
        });
      }
      completedAlbumRefreshes.delete(id);
    }
  } finally { refreshingCompletedAlbums = false; }
}
let indexStatusPolling = null;
let indexStatusNextPollAt = 0;
let indexStatusFailures = 0;
let sharedAlbumCategorySnapshot = null;
const INDEX_STATUS_QUIET_MS = 30 * 1000;
const INDEX_STATUS_MAX_BACKOFF_MS = 5 * 60 * 1000;
function completedEmbedStatusMessage(job) {
  const album = job.payload?.name || "Album";
  const tracks = Number(job.result?.tracks || job.progress?.completed
    || job.progress?.total || job.payload?.tracks || 0);
  const side = Number(job.result?.side || job.payload?.embedded_side || 0);
  const details = [tracks ? `${tracks}/${tracks} tracks` : "tracks verified",
    side ? `verified ${side} × ${side}` : "", job.progress?.message || ""]
    .filter(Boolean).join(" · ");
  return `Album track embedding completed and verified · ${album} · ${details}`;
}
function indexStatusInteractiveWorkActive() {
  return !!state.launchActive || !!state.writePending || !!state.libraryLoading
    || (state.jobs || []).some(job => ["scan", "comp", "embed-album", "index", "index-probe"].includes(job.kind)
      && job.state === "running");
}
async function pollJobs(requestFollowUp = true) {
  if (!state.server?.authenticated || state.server?.setup_required || !state.libraryReady) return;
  if (jobsPolling) {
    // A launch or write can finish its POST while the periodic poll still
    // carries the pre-action queue snapshot.  Queue one authoritative
    // follow-up read and let every caller await the same drain instead of
    // silently dropping the action-triggered refresh.
    if (requestFollowUp) jobsPollAgain = true;
    return jobsPolling;
  }
  const task = (async () => {
    let background = !requestFollowUp;
    do {
      jobsPollAgain = false;
      await performJobsPoll(background);
      background = false;
    } while (jobsPollAgain);
  })();
  jobsPolling = task;
  try { return await task; }
  finally { if (jobsPolling === task) jobsPolling = null; }
}
async function pollIndexStatus() {
  if (indexStatusPolling) return indexStatusPolling;
  if (indexStatusInteractiveWorkActive() || Date.now() < indexStatusNextPollAt) return null;
  let failed = false;
  const task = (async () => {
    try {
      const previous = state.indexStatus?.navidrome_revision;
      state.indexStatus = await api("/api/library/index-status");
      if (!activeIndexJob()) renderIndexProgress();
      const revision = state.indexStatus.navidrome_revision;
      if (previous && revision && previous !== revision && !activeIndexJob()) {
        // Reuse the existing status check. Update the list without reopening
        // the current editor or discarding a user's pending artwork choice.
        const query = state.libraryMode === "artists" ? $("artistSearch").value : $("albumSearch").value;
        await loadLibrary(query, {announce: false});
      }
    } catch (error) {
      failed = true;
      auditEvent("index-status", "library", {
        severity: "warning", request_status: "failed", error: error.message,
      });
    }
  })();
  indexStatusPolling = task;
  try { return await task; }
  finally {
    if (indexStatusPolling === task) indexStatusPolling = null;
    if (failed) {
      indexStatusFailures += 1;
      indexStatusNextPollAt = Date.now() + Math.min(
        INDEX_STATUS_MAX_BACKOFF_MS,
        INDEX_STATUS_QUIET_MS * (2 ** Math.min(indexStatusFailures, 4)),
      );
    } else {
      indexStatusFailures = 0;
      indexStatusNextPollAt = Date.now() + INDEX_STATUS_QUIET_MS;
    }
  }
}
function activeIndexJob() {
  return (state.jobs || []).find(job => job.kind === "index"
    && !job.payload?.deferred_library_review
    && ["queued", "running", "waiting"].includes(job.state)) || null;
}
function indexControlIntent() {
  const job = (state.jobs || []).find(item => item.kind === "index" && item.id === state.indexJobId);
  return job?.state === "paused"
    ? {action: "retry", pending: "resume"}
    : {action: "cancel", pending: "stop"};
}
function setIndexStatusProgress(percentage) {
  state.indexStatusPercent = percentage;
  for (const id of ["status", "dialogActivity", "settingsStatusPreview"]) {
    const bar = $(id);
    if (!bar) continue;
    if (percentage === null) {
      bar.classList?.remove?.("index-progress");
      bar.style?.removeProperty?.("--index-progress");
    } else {
      bar.classList?.add?.("index-progress");
      bar.style?.setProperty?.("--index-progress", `${percentage}%`);
    }
  }
}
function renderIndexProgress() {
  const job = activeIndexJob();
  renderApplyLibraryChanges();
  const pausedJob = (state.jobs || []).find(item => item.kind === "index" && item.state === "paused" && !item.payload?.deferred_library_review) || null;
  const generation = state.indexStatus?.generation || null;
  const active = Boolean(job);
  const button = $("indexStopProcess");
  if (!active) {
    state.indexJobId = pausedJob?.id || null;
    setIndexStatusProgress(null);
    if (pausedJob) {
      const completed = Number(pausedJob.progress?.completed || 0);
      const resuming = state.indexActionPending === "resume";
      button.hidden = false;
      if (button.dataset) button.dataset.action = "resume";
      button.textContent = resuming ? "RESUMING…" : "RESUME INDEX";
      button.disabled = Boolean(state.indexActionPending);
      state.indexStatusRevision = setStatus(resuming
        ? `Resuming PostgreSQL index · ${completed} Albums checkpointed`
        : `PostgreSQL index paused · ${completed} Albums checkpointed · Resume to continue`, "busy");
    } else {
      button.hidden = true;
      button.disabled = false;
      if (button.dataset) delete button.dataset.action;
    }
    return;
  }
  button.hidden = false;
  if (button.dataset) button.dataset.action = "stop";
  if (job) state.indexJobId = job.id;
  const progress = job?.progress || {};
  const completed = Number(progress.completed ?? generation?.completed_albums ?? 0);
  const total = Math.max(1, Number(progress.total || 0), Number(generation?.discovered_albums || 0));
  const phase = String(progress.phase || generation?.phase || job?.state || "indexing");
  const totalKnown = Boolean(progress.total_known
    ?? ["validating", "publishing", "published"].includes(phase));
  const percentage = Math.max(0, Math.min(100,
    Number(progress.percentage ?? (generation?.state === "published" ? 100 : Math.min(99, Math.floor(completed * 100 / total))))));
  const message = String(progress.message || generation?.current_path || "Preparing catalog generation");
  const errors = Number(progress.errors ?? generation?.error_count ?? 0);
  if (progress.phase === "published" && job.payload?.mode !== "incremental") {
    button.hidden = true;
    setIndexStatusProgress(null);
    if (state.publishedIndexJobId !== job.id) {
      state.publishedIndexJobId = job.id;
      state.indexStatusRevision = setStatus(`PostgreSQL catalog published · ${completed} Albums · ${errors} errors`, "ready");
    }
    return;
  }
  button.textContent = state.indexActionPending === "stop" ? "STOPPING…" : "STOP INDEX";
  button.disabled = Boolean(state.indexActionPending) || !state.indexJobId;
  if (!totalKnown) {
    state.indexStatusRevision = setStatus(`PostgreSQL ${phase} · ${completed} Albums indexed · discovering more… · ${errors} errors · ${message}`, "busy");
    setIndexStatusProgress(null);
    return;
  }
  state.indexStatusRevision = setStatus(`PostgreSQL ${phase} · ${percentage}% · ${completed}/~${total} Albums · ${errors} errors · ${message}`, "busy");
  setIndexStatusProgress(percentage);
}
async function runIndexControl() {
  if (!state.indexJobId || state.indexActionPending) return;
  const intent = indexControlIntent();
  const jobId = state.indexJobId;
  state.indexActionPending = intent.pending;
  renderIndexProgress();
  try {
    await post("/api/jobs/action", {action: intent.action, id: jobId});
    await pollJobs();
  } finally {
    state.indexActionPending = "";
    renderIndexProgress();
  }
}
function indexTerminalState(job) {
  return ["done", "failed", "cancelled"].includes(job.state);
}
function reportIndexOutcome(job) {
  const reviewed = state.reviewJobId === job.id;
  if (reviewed) {
    state.reviewJobId = null;
    state.reviewJobState = "";
  }
  if (state.submittedIndexJobId === job.id) state.submittedIndexJobId = null;

  const result = job.result || {};
  const mode = (result.mode || job.payload?.mode) === "incremental" ? "incremental" : "full";
  if (!activeIndexJob() && state.indexStatusRevision === state.statusRevision) {
    if (job.state === "failed") {
      setStatus(job.error || `PostgreSQL ${mode} refresh failed`, "error");
    } else if (job.state === "cancelled") {
      setStatus(`PostgreSQL ${mode} refresh cancelled · published catalog preserved`, "ready");
    } else {
      const details = [];
      const started = Date.parse(job.created_at || ""), finished = Date.parse(job.updated_at || "");
      if (Number.isFinite(started) && Number.isFinite(finished) && finished >= started) {
        const seconds = Math.round((finished - started) / 1000), minutes = Math.floor(seconds / 60);
        details.push(`elapsed ${minutes ? minutes + "m " : ""}${seconds % 60}s`);
      }
      if (result.changed_albums !== undefined) details.push(`${result.changed_albums} changed`);
      if (result.removed_albums !== undefined) details.push(`${result.removed_albums} removed`);
      const counts = `${result.artists ?? 0} Artists · ${result.identified_albums ?? 0} Albums · ${result.fallback_albums ?? 0} Fallback`;
      setStatus(`PostgreSQL ${mode} refresh complete · ${counts}${details.length ? " · " + details.join(" · ") : ""}`, "ready");
    }
  }
  if (job.state === "done") {
    const query = state.libraryMode === "artists" ? $("artistSearch").value : $("albumSearch").value;
    const refresh = loadLibrary(query || "", {announce: false});
    void refresh.catch(error => auditEvent("index-library-view-refresh", "failed", {
      severity: "warning", error: error.message,
    }));
    void checkLibraryChanges().catch(libraryChangeProbeFailed);
  }
  if (reviewed && state.libraryApplyJobId === job.id && !$("workspaceDialog").open)
    void renderJob(job).catch(setErrorStatus);
}
async function performJobsPoll(background = false) {
  const generation = state.stopGeneration;
  try {
    const priorJobs = new Map((state.jobs || []).map(job => [job.id, job]));
    const priorCompActive = [...priorJobs.values()].some(job => job.kind === "comp"
      && ["queued", "running", "waiting"].includes(job.state));
    const priorStaged = new Set(state.embedQueue.map(item => item.id));
    // Publish the authoritative queue snapshot before slower updates and
    // index-health reads. UI-001 requires local progress to remain visible
    // even when shared PostgreSQL/NAS status endpoints take longer.
    const options = background ? {priority: "low"} : undefined;
    const [jobs, queueControls] = await Promise.all([
      api("/api/jobs", options),
      api("/api/jobs/control-state", options),
    ]);
    if (generation !== state.stopGeneration || state.launchStopping) return;
    const finishedIndex = jobs.find(job => job.kind === "index" && !job.payload?.deferred_library_review
      && indexTerminalState(job) && (job.id === state.submittedIndexJobId || job.id === state.indexJobId
        || (priorJobs.has(job.id) && !indexTerminalState(priorJobs.get(job.id)))));
    state.jobs = jobs; state.queueControls = queueControls;
    updateIncomingAlbum();
    observeAlbumEmbedding(jobs);
    observeBatchCompletion(jobs, priorJobs);
    const errorsChanged = updateAlbumEmbedErrors(jobs);
    let matchesChanged = false;
    const changedAlbums = new Set();
    for (const job of jobs) {
      const prior = priorJobs.get(job.id);
      if (job.kind === "scan" && job.progress?.saved_albums && (prior || job.id === state.reviewJobId)) {
        const previous = prior?.progress?.saved_albums?.length || 0;
        for (const album of job.progress.saved_albums.slice(previous)) {
          publishAlbumStatus(album);
          state.mediaSelected.delete(album.id);
          changedAlbums.add(album.id);
        }
      }
      if ((!prior && job.id !== state.reviewJobId) || !job.progress?.comp_album_matches || !visibleCompPreferenceScope()
          || compPreferenceScope(job.payload) !== visibleCompPreferenceScope()) continue;
      const processed = prior?.progress?.comp_album_matches?.length || 0;
      for (const result of job.progress.comp_album_matches.slice(processed)) {
        assignVisibleCompTrackStatus(result.album_id, result.track_key,
          {...result, thumbnail: result.image, save_existing_sha256: null});
        matchesChanged = true;
      }
    }
    if (errorsChanged || changedAlbums.size) {
      syncSelectedArtistStatus();
      if (!errorsChanged && changedAlbums.size === 1 && state.editorMode === "album" && state.libraryMode === "artists")
        refreshAlbumRows([...changedAlbums][0]);
      else { renderLibrary(); renderHero(); }
    }
    if (matchesChanged && visibleCompPreferenceScope()) renderCompWorkspace();
    if (typeof displayProfiles !== "undefined" && (errorsChanged || jobs.some(displayProfiles.ownsBatch)))
      displayProfiles.sync();
    const latestResult = jobs.filter(job => processingKinds.has(job.kind)
      && ["staged", "done", "failed", "cancelled", "paused"].includes(job.state)
      && priorJobs.get(job.id)?.state !== job.state
      && (priorJobs.has(job.id) || !state.processingOutcome))
      .sort((left, right) => String(right.updated_at || "").localeCompare(String(left.updated_at || "")))[0];
    if (latestResult) state.processingOutcome = processingJobResult(latestResult);
    renderProcessingStatus();
    const pendingCompJob = jobs.find(job => job.id === state.pendingCompWrite?.jobId);
    if (pendingCompJob && ["done", "failed", "cancelled"].includes(pendingCompJob.state)
        && pendingCompJob.id !== state.reviewJobId) {
      finishQueuedCompWrite(pendingCompJob);
      renderReview();
    }
    renderIndexProgress();
    if (finishedIndex) reportIndexOutcome(finishedIndex);
    const waitingEmbedStatus = renderQueue();
    const decision = state.queuedDecision;
    const artistArtwork = artistArtworkActive();
    const scan = decision?.scanReview || decision;
    if (!artistArtwork && scan?.jobKind === "scan" && !jobs.some(job => job.id === scan.jobId
        && ["queued", "running", "waiting"].includes(job.state))) {
      clearQueuedDecision();
    }
    const activeEmbed = jobs.find(job => job.kind === "embed-album" && job.state === "running");
    if (activeEmbed && !artistArtwork) {
      const completed = Number(activeEmbed.progress?.completed || 0);
      const total = Number(activeEmbed.progress?.total || activeEmbed.payload?.tracks || 0);
      const album = activeEmbed.payload?.name || "Album";
      const track = activeEmbed.progress?.message || "preparing track artwork";
      setStatus(`Embedding ${album} · ${completed}/${total || "?"} tracks · ${track}`, "busy");
    } else if ($("embedView").open && waitingEmbedStatus) {
      setStatus(waitingEmbedStatus, queueControls.pause_after_album || queueControls.pause_all_albums ? "ready" : "busy");
    }
    void pollIndexStatus();
    const currentCompActive = jobs.some(job => job.kind === "comp"
      && ["queued", "running", "waiting"].includes(job.state));
    if (typeof renderCandidateLaunchControl === "function") renderCandidateLaunchControl();
    if (priorCompActive !== currentCompActive
      && (state.editorMode === "fallback" || state.compReportVisible)) renderHero();
    const stagedChanged = priorStaged.size !== state.embedQueue.length
      || state.embedQueue.some(item => !priorStaged.has(item.id));
    const completedEmbedJobs = state.jobs.filter(job => job.kind === "embed-album" && job.state === "done"
      && (priorJobs.has(job.id) || job.id === albumEmbedding?.id) && priorJobs.get(job.id)?.state !== "done");
    const completedAlbums = completedEmbedJobs.map(job => job.payload?.album_id).filter(Boolean);
    if (!artistArtwork && completedEmbedJobs.length && !activeEmbed && !waitingEmbedStatus) {
      const completedJob = completedEmbedJobs.at(-1);
      setProcessingOutcome(...processingJobResult(completedJob));
    } else if ($("embedView").open && !activeEmbed && !waitingEmbedStatus) {
      const interrupted = jobs.find(job => job.kind === "embed-album"
        && ["failed", "cancelled", "paused"].includes(job.state)
        && ["queued", "running"].includes(priorJobs.get(job.id)?.state));
      if (interrupted) {
        setProcessingOutcome(...processingJobResult(interrupted));
      }
    }
    if (stagedChanged) {
      if (state.editorMode !== "album" || state.libraryMode !== "artists") renderHero();
      renderReview();
    }
    void queueCompletedAlbumRefresh(completedAlbums);
    if (!artistArtwork && state.reviewJobId) {
      const job = state.jobs.find(item => item.id === state.reviewJobId);
      const key = job?.id + ":" + job?.state + ":" + job?.progress.prompt?.nonce
        + ":" + (job?.progress?.message || "");
      if (["queued", "running"].includes(job?.state)
        && job.progress?.message && key !== lastPrompt) {
        if (job.kind === "comp") setStatus(job.progress.message, "busy");

      }
      if (job && key !== lastPrompt && (job.state === "waiting" || (job.kind !== "index" && $("workspaceDialog").open))) {
        lastPrompt = key; await renderJob(job);
      }
      if (job && job.kind !== "index" && job.state !== state.reviewJobState) {
        state.reviewJobState = job.state;
        if (job.kind === "scan" && job.state === "cancelled" && typeof displayProfiles !== "undefined")
          displayProfiles.finishBatch(job);
        if (job.state === "done") {
          const submitted = job.kind === "comp" ? currentCompSelectionScope() : null;
          const selection = state.selectionRequest, report = state.compReportRequest;
          let keepEditor = false;
          try { keepEditor = await refreshQueuedAlbumAfterSave(job); }
          finally {
            finishQueuedCompWrite(job);
            if (job.kind === "comp") { renderPanes(); renderReview(); }
            if (job.kind === "scan" && typeof displayProfiles !== "undefined")
              displayProfiles.finishBatch(job);
          }
          const scopeArtistId = job.kind === "comp" ? String(job.payload?.artist_id || "") : "";
          const nextComp = scopeArtistId ? state.jobs.filter(item => item.kind === "comp" && item.id !== job.id
            && String(item.payload?.artist_id || "") === scopeArtistId && !["done", "failed", "cancelled"].includes(item.state))
            .sort((left, right) => String(left.created_at || "").localeCompare(String(right.created_at || "")))[0] : null;
          state.reviewJobId = nextComp?.id || null;
          state.reviewJobState = nextComp?.state || "";
          if (job.kind === "embed-album") {
            if (!completedEmbedJobs.some(item => item.id === job.id))
              setProcessingOutcome(...processingJobResult(job));
          } else if (job.kind === "scan") {
            const ids = job.result?.deferred_albums, info = job.result?.musicbrainz_retry;
            if (ids?.length && info && state.artist?.id === job.payload?.artist_id) {
              const current = () => state.artist?.id === job.payload.artist_id && state.editorMode === "artist"
                && !state.compReportVisible && !artistArtworkActive() && !state.reviewJobId;
              state.albumMusicBrainzRetry = {info, current, retry: signal => launchArtist(signal, ids)};
              syncAlbumMusicBrainzRetry();
            }
            setProcessingOutcome(...processingJobResult(job));
          } else if (job.kind === "comp") {
            const unresolved = Number(job.result?.unresolved || 0) + Number(job.result?.failed || 0);
            const sameReport = selection === state.selectionRequest && report === state.compReportRequest &&
              (scopeArtistId ? state.compReportVisible && state.artist?.id === scopeArtistId :
                state.editorMode === "fallback" && state.album?.id === job.payload?.album_id);
            const inScope = !submitted || (submitted.artist_id === scopeArtistId &&
              submitted.album_id === job.payload?.album_id && job.payload?.track_keys?.includes(submitted.track_key));
            // A prior skip in this job must not leave its final verified track open for another write.
            const finished = sameReport && inScope && !nextComp && displayProfiles.finishCompResults(submitted, keepEditor);
            if (sameReport) renderCompWorkspace();
            setStatus(finished ? "COMP Report complete · all tracks verified" :
              unresolved ? `${unresolved} track(s) skipped or unresolved · check All tracks` :
              nextComp ? "Continuing with the next COMP album" : "Review finished · check remaining tracks",
              unresolved ? "error" : "ready");
          }
          if (nextComp?.state === "waiting") await renderJob(nextComp);
        } else if (job.state === "failed") {
          finishQueuedCompWrite(job);
          if (job.kind === "comp") renderReview();
          setProcessingOutcome(...processingJobResult(job));
        } else if (job.state === "cancelled") {
          finishQueuedCompWrite(job);
          if (job.kind === "comp") renderReview();
          setProcessingOutcome(...processingJobResult(job));
        }
      }
    }
  } finally { renderProcessingStatus(); }
}
async function reviewJob(id, quietRunning = false) {
  state.reviewJobId = id; lastPrompt = "";
  const job = (state.jobs || []).find(item => item.id === id);
  state.reviewJobState = job?.state || "";
  if (job?.kind === "index" && ["done", "failed", "cancelled"].includes(job.state)) {
    await renderJob(job);
  } else if (job && job.state !== "waiting" && !["failed", "paused"].includes(job.state)) {
    if ($("workspaceDialog").open) $("workspaceDialog").close();
    setStatus(job.progress?.message || `${job.kind} ${job.state || "queued"}`, ["done", "cancelled"].includes(job.state) ? "ready" : "busy");
  } else if (job) await renderJob(job);
  await pollJobs();
}
async function renderJob(job) {
  if (artistArtworkActive() && ["scan", "comp"].includes(job.kind)) return;
  const prompt = job.progress.prompt;
  const context = prompt?.context || {}, kind = context.kind;
  const contextualOptions = prompt ? context.options || [] : [];
  const currentOptions = prompt ? job.progress.current?.candidates?.items || [] : [];
  const options = kind === "musicbrainz-results" ? contextualOptions
    : currentOptions.some(option => option.image) ? currentOptions : contextualOptions;
  if (job.state === "waiting" && (kind === "musicbrainz-results" || !options.some(option => option.image)))
    finishIncomingAlbum(job.id);
  if (job.state === "waiting" && prompt && kind === "musicbrainz-results") {
    await presentQueuedMusicBrainz(job, prompt, options);
    return;
  }
  if (job.state === "waiting" && prompt && (options.some(option => option.image) ||
      job.kind === "comp" && kind === "fallback-picker")) {
    await presentQueuedCandidates(job, prompt, options);
    return;
  }
  const body = dialog("Queued work · " + job.kind);
  const index = job.kind === "index";
  if (!index) body.append(node("p", "", job.payload.name || job.state));
  if (job.progress.message && !(index && ["done", "failed", "cancelled"].includes(job.state))) {
    body.append(node("p", "operation-progress", job.progress.message));
  }
  if (job.error) body.append(node("p", "operation-error", job.error));
  const diagnostics = job.progress.current?.diagnostics?.items || [];
  if (job.kind === "comp" && diagnostics.length) {
    state.sourceDiagnostics = diagnostics;
    if (typeof renderSources === "function") renderSources();
  }
  const restartPause = job.state === "paused" && job.error === "Interrupted by server restart";
  if (!restartPause) for (const message of distinctDiagnostics(diagnostics))
    body.append(node("p", "operation-error", message));
  if (job.state !== "waiting" || !prompt) {
    if (index && ["done", "failed", "cancelled"].includes(job.state)) {
      const message = job.error || "Library indexing " + job.state;
      body.append(node("h3", "operation-result-title", message));
      if (typeof renderProcessingStatus === "function") renderProcessingStatus();
    } else {
      body.append(node("p", "", job.state === "done" ? "Finished" : job.state));
    }
    if(job.result) for(const [key,value] of Object.entries(job.result)) if(typeof value!=="object") body.append(node("p","",key.replaceAll("_"," ")+": "+value));
    if (job.state === "done") {
      if (job.kind === "comp") runAction(async () => {
        await refreshQueuedAlbumAfterSave(job);
        if (state.compReportVisible && state.artist) probeArtistCompStatuses();
      });
      if (!index) actionButton("Next queued decision", async () => { const next = state.jobs.find(item => item.state === "waiting"); if (next) await reviewJob(next.id); else { state.reviewJobId = null; $("workspaceDialog").close(); } });
    }
    if (["paused", "failed"].includes(job.state)) actionButton("Resume", () => queueAction("retry", job.id));
    return;
  }
  body.append(node("p", "", [context.artist, context.album].filter(Boolean).join(" — ") || "Choose how to continue"));
  if (kind === "musicbrainz-results" && !options.length) {
    const track = [context.track_artist, context.track_title].filter(Boolean).join(" — ");
    const message = "MusicBrainz returned no selectable releases" + (track ? " for " + track : "") + ".";
    body.append(node("p", "operation-error", message));
    setStatus(message, "error");
  } else if (["fallback-picker", "normal-picker", "local-comparison"].includes(kind) && !options.some(option => option.image)) {
    const track = [context.track_artist, context.track_title].filter(Boolean).join(" — ");
    const message = "No artwork candidates are available" + (track ? " for " + track : "") + ". Review lookup diagnostics or try MusicBrainz.";
    body.append(node("p", "operation-error", message));
    setStatus(message, "error");
  }
  const decide = async value => { await queueAction("decision", job.id, String(value), prompt.nonce); lastPrompt = ""; await pollJobs(); };
  if (kind !== "musicbrainz-results" && options.some(option => option.image)) actionButton("Use suggested", () => decide("s"));
  if (kind === "normal-picker" || kind === "local-comparison") actionButton("Keep / skip this album", () => decide("k"));
  if (kind === "fallback-picker" || context.musicbrainz) actionButton("MusicBrainz matches", () => decide("m"));
  if (kind !== "normal-picker") actionButton("Leave unchanged", () => decide("b"));
  if (kind === "fallback-picker") {
    const details = node("details", "settings-section"); details.append(node("summary", "", "Find by MusicBrainz authority")); body.append(details);
    const artist = field(details, "Artist ID", context.authority?.artist_mbids || "");
    const recording = field(details, "Recording ID", context.authority?.recording_mbid || "");
    actionButton("Search IDs", () => decide(JSON.stringify({action: "manual-authority-query", artist_id: artist.value, recording_id: recording.value, edited: "all"})), details);
  }
  actionButton("Pause work", () => queueAction("pause", job.id));
}
function settingValue(object, path, fallback = undefined) {
  let value = object;
  for (const key of path.split(".")) {
    if (!value || typeof value !== "object" || !(key in value)) return fallback;
    value = value[key];
  }
  return value;
}
function setSettingValue(object, path, value) {
  const keys = path.split("."); let owner = object;
  for (const key of keys.slice(0, -1)) owner = owner[key] ||= {};
  if (value === undefined) delete owner[keys.at(-1)]; else owner[keys.at(-1)] = value;
}
async function browseLibrarySetting(input, label, library) {
  const chooser = document.createElement("dialog"); chooser.className = "server-directory-dialog";
  const heading = node("h3", "", "Choose " + label), current = node("code", "server-directory-current", "");
  const directories = node("div", "server-directory-list"), actions = node("div", "server-directory-actions");
  const back = node("button", "minor-button", "Up"), cancel = node("button", "minor-button", "Cancel"), choose = node("button", "operation-button", "Select this folder");
  for (const button of [back, cancel, choose]) button.type = "button";
  actions.append(back, cancel, choose); chooser.append(heading, current, directories, actions); document.body.append(chooser);
  const request = new AbortController();
  let folder = null, loading = false;
  function updateNavigation() {
    choose.disabled = loading || !folder;
    back.disabled = loading || !folder?.parent;
    directories.inert = loading;
    directories.setAttribute("aria-busy", String(loading));
  }
  async function load(path) {
    if (loading || !chooser.open) return;
    loading = true;
    updateNavigation();
    try {
      const query = new URLSearchParams({path, library: String(library)});
      const value = await api("/api/settings/library-directories?" + query, {signal: request.signal});
      if (!chooser.open) return;
      folder = value;
      current.textContent = folder.current;
      clear(directories);
      for (const item of folder.directories) {
        const button = node("button", "server-directory-row", "📁  " + item.name); button.type = "button";
        button.addEventListener("click", () => runAction(() => load(item.path))); directories.append(button);
      }
      if (!folder.directories.length) directories.append(node("p", "settings-subcopy", "No child folders"));
    } catch (error) {
      if (chooser.open) throw error;
    } finally {
      loading = false;
      updateNavigation();
    }
  }
  back.addEventListener("click", () => { if (folder?.parent) runAction(() => load(folder.parent)); });
  cancel.addEventListener("click", () => chooser.close());
  choose.addEventListener("click", () => {
    if (loading || !folder || !chooser.open) return;
    input.value = folder.current;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    chooser.close();
  });
  chooser.addEventListener("close", () => { request.abort(); chooser.remove(); }, {once: true});
  chooser.showModal();
  try { await load(input.value.trim()); } catch (error) {
    await load("");
    if (chooser.open) setStatus(error.message, "error");
  }
}
function settingsInput(host, descriptor, path, draft, bindings, saved) {
  const label = node("label", "setting-field"), title = node("span", "setting-label", descriptor.label);
  if (descriptor.future) { label.classList.add("future-setting"); title.append(node("span", "future-badge", "FUTURE")); }
  const existing = settingValue(draft, path, descriptor.default);
  if (descriptor.type === "statement") {
    label.classList.add("statement-setting");
    label.append(title, node("span", "setting-statement", descriptor.display ?? (Array.isArray(existing) ? existing.join(" · ") : String(existing ?? ""))));
    if (descriptor.help) label.append(node("small", "", descriptor.help));
    host.append(label); return null;
  }
  const shell = node("span", "setting-input-shell");
  const input = descriptor.type === "enum" ? node("select") : node("input");
  if (descriptor.type === "enum") {
    for (const value of descriptor.choices || []) { const option = node("option", "", value); option.value = value; input.append(option); }
    input.value = existing ?? "";
  } else if (descriptor.type === "boolean") {
    input.type = "checkbox"; input.checked = Boolean(existing); label.classList.add("boolean-setting");
  } else {
    input.type = descriptor.type === "integer" || descriptor.type === "optional-integer" ? "number"
      : descriptor.type === "color" ? "color" : path === "database.url" ? "password" : "text";
    input.value = Array.isArray(existing) ? existing.join(", ") : existing ?? "";
    if (descriptor.min !== undefined) input.min = descriptor.min;
    if (descriptor.max !== undefined) input.max = descriptor.max;
    if (descriptor.required) input.required = true;
    if (descriptor.type === "optional-integer") input.placeholder = "Optional";
  }
  if (saved.database_managed && path === "database.url") { input.disabled = true; input.placeholder = "Managed by server environment"; }
  shell.append(input);
  if (descriptor.type === "path" && [
    "library.music_library", "library.various_artist_path", "library.soundtracks_path",
    "library.curated_compilations_path", "scan.scan_library_dir",
  ].includes(path)) {
    const browse = node("button", "minor-button setting-path-browse", "Browse…"); browse.type = "button";
    browse.setAttribute("aria-label", "Browse " + descriptor.label);
    browse.addEventListener("click", () => runAction(() => browseLibrarySetting(input, descriptor.label, path === "library.music_library"))); shell.append(browse);
  }
  if (descriptor.suffix) shell.append(node("span", "setting-suffix", descriptor.suffix));
  if (descriptor.type === "boolean") label.append(shell, title); else label.append(title, shell);
  if (descriptor.help) label.append(node("small", "", descriptor.help));
  host.append(label); bindings.push({input, descriptor, path});
  return input;
}
function applySettingsInputs(draft, bindings, strict = true) {
  for (const {input, descriptor, path} of bindings) {
    if (input.disabled) continue;
    let value;
    if (descriptor.type !== "boolean" && input.required && !input.value.trim()) {
      if (strict) throw new Error(descriptor.label + " is required");
      continue;
    }
    if (descriptor.type === "boolean") value = input.checked;
    else if (descriptor.type === "list") value = input.value.split(",").map(item => item.trim()).filter(Boolean);
    else if (["integer", "optional-integer"].includes(descriptor.type)) {
      if (!input.value.trim() && descriptor.type === "optional-integer") value = undefined;
      else {
        if (!input.value.trim() || !input.checkValidity()) {
          if (strict) throw new Error(descriptor.label + " is outside its allowed range");
          continue;
        }
        value = Number(input.value);
      }
    } else value = input.value;
    setSettingValue(draft, path, value);
  }
}
const DEFAULT_ARTIST_SEPARATOR_REGEX = "(?i)(?: / | feat\\. | feat | ft\\. | ft |; )";
function importedArtistSeparator(value) {
  const root = value?.scan && typeof value.scan === "object" ? value.scan : value;
  if (!root || typeof root !== "object" || Array.isArray(root)) throw new Error("The selected JSON must contain an Artist separator object");
  let regex = String(root.artist_separator_regex ?? root.separator_regex ?? "");
  const separators = root.artist_separators ?? root.separators;
  if (!regex && Array.isArray(separators)) {
    const values = separators.map(value => String(value)).filter(Boolean);
    if (!values.length) throw new Error("The Artist separator list is empty");
    regex = "(?:" + values.map(value => value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")";
  }
  if (!regex) throw new Error("The selected JSON has no artist_separator_regex or separators list");
  const profile = String(root.artist_separator_profile ?? root.profile ?? root.name ?? "Imported JSON").trim() || "Imported JSON";
  return {regex, profile};
}
function renderArtistSeparatorImport(host, draft, rerender) {
  const panel = node("section", "artist-separator-import");
  const current = settingValue(draft, "scan.artist_separator_regex", DEFAULT_ARTIST_SEPARATOR_REGEX);
  const profile = settingValue(draft, "scan.artist_separator_profile", "Navidrome default");
  panel.append(
    node("h5", "", "Artist credit parsing profile"),
    node("p", "settings-subcopy", `${profile} · ${current === DEFAULT_ARTIST_SEPARATOR_REGEX ? "Navidrome defaults: spaced slash, feat./feat, ft./ft, semicolon-space" : "custom Regex"}`),
  );
  const file = node("input"); file.type = "file"; file.accept = ".json,application/json"; file.hidden = true;
  const browse = node("button", "operation-button", "Browse / Import JSON…"); browse.type = "button";
  browse.addEventListener("click", () => file.click());
  file.addEventListener("change", () => runAction(async () => {
    if (!file.files?.length) return;
    const imported = importedArtistSeparator(JSON.parse(await file.files[0].text()));
    setSettingValue(draft, "scan.artist_separator_regex", imported.regex);
    setSettingValue(draft, "scan.artist_separator_profile", imported.profile);
    setStatus(`Loaded Artist separator profile · ${imported.profile} · save Library & Files, reset PostgreSQL, then run Full Refresh`);
    rerender();
  }));
  panel.append(file, browse);
  settingsHelp(panel, "How is the Artist separator applied?", "Use literal delimiters, positive ASCII classes, whitespace \\s, groups and alternatives. A leading (?i) folds ASCII case. Groups may be optional. Individual characters and classes support ?, * and +. The expression must consume characters. Import a JSON separators array for literal delimiters. After changing and saving this setting, Reset PostgreSQL Catalog before Full Refresh.");
  host.append(panel);
}
function enhancementValues(draft) {
  return ENHANCEMENT_VALUE_FIELDS.map(([, path, fallback]) => Number(settingValue(draft, path, fallback)));
}
function effectiveEnhancementValues(values) {
  const effective = ENHANCEMENT_VALUE_FIELDS.map(([, , fallback], index) => Number(values[index] ?? fallback));
  const sharpen = Math.max(-20, Math.min(20, effective[1]));
  const softness = Math.max(-20, Math.min(20, effective[2]));
  // A negative adjustment runs the opposite filter, as in the Windows editor.
  effective[1] = Math.min(20, Math.max(0, sharpen) + Math.max(0, -softness));
  effective[2] = Math.min(20, Math.max(0, softness) + Math.max(0, -sharpen));
  return effective;
}
function applyEnhancementValues(draft, values) {
  effectiveEnhancementValues(values).forEach((value, index) => setSettingValue(draft, ENHANCEMENT_VALUE_FIELDS[index][1], value));
}
function hsvToHex(hue, saturation, value) {
  hue = ((hue % 360) + 360) % 360; saturation = Math.max(0, Math.min(1, saturation)); value = Math.max(0, Math.min(1, value));
  const chroma = value * saturation, x = chroma * (1 - Math.abs((hue / 60) % 2 - 1)), match = value - chroma;
  const [red, green, blue] = hue < 60 ? [chroma, x, 0] : hue < 120 ? [x, chroma, 0]
    : hue < 180 ? [0, chroma, x] : hue < 240 ? [0, x, chroma] : hue < 300 ? [x, 0, chroma] : [chroma, 0, x];
  return "#" + [red, green, blue].map(channel => Math.round((channel + match) * 255).toString(16).padStart(2, "0")).join("").toUpperCase();
}
function normalizeMediaClassification(value, mediaContract) {
  const baseline = structuredClone(mediaContract?.defaults || {}), source = value && typeof value === "object" ? value : {};
  const result = {...baseline, ...source};
  for (const key of ["disabled", "enabled", "ranks", "colors", "webp", "banners", "types"])
    result[key] = {...(baseline[key] || {}), ...(source[key] || {})};
  return result;
}
function moveClassificationRank(classification, group, key, target) {
  const keys = group.rows.filter(row => Object.hasOwn(classification.ranks, row.key)).map(row => row.key)
    .sort((left, right) => Number(classification.ranks[left]) - Number(classification.ranks[right]));
  const current = keys.indexOf(key); if (current < 0) return;
  keys.splice(current, 1); keys.splice(Math.max(0, Math.min(keys.length, target)), 0, key);
  keys.forEach((item, index) => classification.ranks[item] = index + 1);
}
function renderGraphicalEnhancement(host, draft, rerender, mediaContract, selectedSwatch = "", view = {}) {
  const graphical = normalizeGraphicalEnhancement(settingValue(draft, "webgui_ui.enhancement", {}));
  setSettingValue(draft, "webgui_ui.enhancement", graphical);
  const baseline = GRAPHICAL_ENHANCEMENT_DEFAULTS;
  const classification = normalizeMediaClassification(settingValue(draft, "media_classification", {}), mediaContract);
  if (mediaContract) {
    setSettingValue(draft, "media_classification", classification);
    const legacyBanners = graphical.banner_styles;
    for (const [key, banner] of Object.entries(classification.banners)) {
      const legacy = legacyBanners[key === "featured_on" ? "featuring" : key];
      if (legacy && !settingValue(draft, `media_classification.banners.${key}`, null)) Object.assign(banner, legacy);
    }
    graphical.banner_styles = classification.banners;
    graphical.banner_sync_frame_letters = classification.banner_sync_frame_letters;
    graphical.banner_random_harmony = classification.banner_random_harmony;
  }
  const panel = node("section", "graphical-enhancement");
  const layout = node("div", "graphical-layout"), wheelColumn = node("div", "graphical-wheel-column"), paletteColumn = node("div", "graphical-palette-column"), previewColumn = node("div", "graphical-preview-column");
  const wheel = node("div", "theme-wheel"); wheel.tabIndex = 0; wheel.setAttribute("role", "slider"); wheel.setAttribute("aria-label", "OLED Chroma Wheel");
  const marker = node("span", "theme-wheel-marker"); wheel.append(marker);
  const selectedLine = node("div", "graphical-selected-color"), selectedChip = node("span"), selectedText = node("span"); selectedLine.append(selectedChip, selectedText);
  const hueLabel = node("label", "graphical-range-label"), hueRange = node("input"); hueRange.type = "range"; hueRange.min = "0"; hueRange.max = "359"; hueRange.value = String(graphical.wheel_hue_shift_degrees); hueLabel.append(node("span", "", `Hue Range · ${hueRange.value}°`), hueRange);
  const brightnessLabel = node("label", "graphical-range-label"), brightnessRange = node("input"); brightnessRange.type = "range"; brightnessRange.min = "30"; brightnessRange.max = "170"; brightnessRange.value = String(graphical.wheel_brightness_percent); brightnessLabel.append(node("span", "", `Brightness · ${brightnessRange.value}%`), brightnessRange);
  wheel.style.setProperty("--wheel-rotation", `${hueRange.value}deg`);
  wheel.style.setProperty("--wheel-brightness", String(Math.max(.45, brightnessRange.value / 100)));
  const wheelSurface = node("div", "classification-wheel-surface");
  wheelSurface.append(node("h4", "", "OLED Chroma Wheel"), wheel);
  const wheelControls = node("div", "classification-wheel-controls");
  wheelControls.append(selectedLine, hueLabel, brightnessLabel);
  wheelColumn.append(wheelSurface, wheelControls);

  let selected = null;
  let previewBannerKey = view.bannerKey || "compiled", previewFrameKey = view.frameKey || "frame_complete";
  const previewCard = node("div", "album-card windows-card graphical-album-card");
  const previewBanner = node("span", "album-type-banner"), previewBody = node("span", "album-card-body"), previewPicture = node("span", "album-card-picture");
  previewPicture.append(image("/assets/splined-watermark.png", "", "SPLINED album card preview"));
  previewBody.append(previewPicture, node("strong", "", "Album Card"), node("span", "album-card-foot", "2026   ☆☆☆☆☆")); previewCard.append(previewBanner, previewBody);
  previewColumn.append(node("h4", "", "Sample Album Card"), previewCard);

  function paintSwatch(control, value) {
    control.style.setProperty("--swatch", value);
  }
  function updatePreview() {
    const style = graphical.banner_styles[previewBannerKey];
    const neutral = document.documentElement.dataset.theme === "light" ? "#5F6670" : "#454B52";
    const frame = classification.disabled?.album_frame ? [neutral]
      : classification.colors?.[previewFrameKey] || [graphical.frame_styles[previewFrameKey]?.color || graphical.frame_styles.complete.color];
    previewBanner.textContent = style.name; previewBanner.style.setProperty("--banner-bg", style.background); previewBanner.style.setProperty("--banner-ink", style.letters); previewBanner.style.borderColor = style.frame;
    previewCard.style.setProperty("--frame-color", frame[0]);
    previewCard.classList.toggle("mixed-frame", frame.length > 1);
    if (frame.length > 1) {
      previewCard.style.setProperty("--mixed-frame-a", frame[0]);
      previewCard.style.setProperty("--mixed-frame-b", frame[1]);
    }
    if (selected) { selectedChip.style.background = selected.object[selected.key]; selectedText.textContent = `${selected.label}  ${selected.object[selected.key]}`; }
    refreshKeyPreview();
  }
  function setColor(value) {
    if (!selected || !/^#[0-9a-f]{6}$/i.test(value)) return;
    selected.object[selected.key] = value.toUpperCase();
    if (selected.bannerKey && graphical.banner_sync_frame_letters && ["frame", "letters"].includes(selected.key)) {
      selected.object.frame = selected.object.letters = selected.object[selected.key];
      panel.querySelectorAll(`[data-banner-key="${selected.bannerKey}"][data-color-key="frame"], [data-banner-key="${selected.bannerKey}"][data-color-key="letters"]`).forEach(input => paintSwatch(input, selected.object[input.dataset.colorKey]));
    }
    paintSwatch(selected.input, selected.object[selected.key]);
    updatePreview();
  }
  function chooseColor(object, key, label, input, bannerKey = "", frameKey = "") {
    selected = {object, key, label, input, bannerKey, frameKey};
    if (bannerKey) view.bannerKey = previewBannerKey = bannerKey;
    if (frameKey) view.frameKey = previewFrameKey = frameKey;
    panel.querySelectorAll(".graphical-color-input").forEach(control => {
      control.classList.toggle("active", control === input);
      control.setAttribute("aria-pressed", String(control === input));
    });
    updatePreview();
  }
  function colorControl(object, key, label, bannerKey = "", frameKey = "", swatchKey = "") {
    const input = node("button", "graphical-color-input");
    input.type = "button"; input.dataset.bannerKey = bannerKey; input.dataset.colorKey = key;
    input.dataset.swatchKey = swatchKey || `${bannerKey || frameKey}.${key}`;
    input.title = label; input.setAttribute("aria-label", label);
    paintSwatch(input, object[key]);
    input.addEventListener("click", () => chooseColor(object, key, label, input, bannerKey, frameKey));
    return input;
  }
  function classificationColorControl(colors, index, definition, group) {
    const bridge = {};
    Object.defineProperty(bridge, "color", {get: () => colors[index], set: value => colors[index] = value});
    return colorControl(bridge, "color", `${definition.label} color ${index + 1}`, "", group.id === "album_frame" ? definition.key : "", `${definition.key}.${index}`);
  }
  const controls = node("div", "graphical-controls");
  for (const [text, key] of [["Synchronize Banner Frame & Lettering", "banner_sync_frame_letters"], ["Random Harmony · Selected Banner", "banner_random_harmony"]]) {
    const label = node("label", "graphical-toggle"), input = node("input"); input.type = "checkbox"; input.checked = !!graphical[key]; input.addEventListener("change", () => { graphical[key] = input.checked; if (mediaContract) classification[key] = input.checked; }); label.append(input, node("span", "", text)); controls.append(label);
  }
  const bannerSection = node("section", "classification-banners");
  const bannerTable = node("div", "classification-banner-table");
  bannerSection.append(node("h4", "", "Album Card Banner Customization"), controls, bannerTable, previewColumn);
  bannerSection.dataset.section = "banner";
  if (!mediaContract) paletteColumn.append(bannerSection);
  const header = node("div", "palette-row palette-header"); for (const value of [`Name (${BANNER_NAME_MAX_CHARS} max)`, "Background", "Frame", "Letters", "Baseline"]) header.append(node("span", "", value)); bannerTable.append(header);
  for (const [key, style] of Object.entries(graphical.banner_styles)) {
    const row = node("div", "palette-row"), name = node("input"); name.type = "text"; name.value = style.name;
    name.addEventListener("input", () => {
      const adjusted = normalizeBannerName(name.value);
      if (name.value !== adjusted) name.value = adjusted;
      style.name = adjusted;
      updatePreview();
    });
    const background = colorControl(style, "background", `${style.name} background`, key), frame = colorControl(style, "frame", `${style.name} frame`, key), letters = colorControl(style, "letters", `${style.name} letters`, key);
    const bannerBaseline = mediaContract?.defaults?.banners?.[key] || baseline.banner_styles[key === "featured_on" ? "featuring" : key];
    const reset = node("button", "palette-reset", "↶ Reset"); reset.type = "button"; reset.addEventListener("click", () => {
      for (const control of [background, frame, letters]) {
        const key = control.dataset.colorKey;
        style[key] = bannerBaseline[key];
        paintSwatch(control, style[key]);
      }
      updatePreview();
    });
    row.append(name, background, frame, letters, reset); bannerTable.append(row);
  }
  if (mediaContract) {
    for (const id of mediaContract.sections) {
      const group = mediaContract.groups.find(item => item.id === id);
      if (!group) continue;
      if (id === "banner") {
        paletteColumn.append(bannerSection);
        continue;
      }
      const hasType = group.id === "key_name";
      const hasWebP = group.rows.some(row => row.webp_key);
      const section = node("section", "classification-group"
        + (hasType ? " classification-has-type" : "")
        + (hasWebP ? " classification-has-webp" : ""));
      const groupHeading = node("div", "classification-group-heading");
      section.dataset.section = group.id;
      const groupDisabled = () => !!classification.disabled[group.disable_key];
      groupHeading.append(node("h4", "", group.label));
      section.classList.toggle("classification-disabled", groupDisabled());
      section.append(groupHeading);
      const columnHeader = node("div", "classification-row classification-column-header");
      for (const label of ["Enable", group.rankable ? "Rank" : "Fixed", "Color", "Baseline", ...(hasType ? ["Type"] : []), group.definition_label]) columnHeader.append(node("span", "", label));
      if (hasWebP) columnHeader.append(node("span", "classification-webp-heading", "WebP"));
      section.append(columnHeader);
      const visible = group.rows;
      const ordered = group.rankable ? [...visible
          .sort((left, right) => (classification.ranks[left.key] || 255) - (classification.ranks[right.key] || 255)),
      ] : visible;
      ordered.forEach((definition, index) => {
        const row = node("div", "classification-row"); row.draggable = group.rankable; row.dataset.ruleKey = definition.key;
        if (row.draggable) {
          const drag = node("button", "classification-drag", `↕ ${classification.ranks[definition.key]}`); drag.type = "button"; drag.title = "Drag to rank, click to move down, or Shift+click to move up";
          const insertionIndex = classification.ranks[definition.key] - 1;
          drag.addEventListener("click", event => { moveClassificationRank(classification, group, definition.key, insertionIndex + (event.shiftKey ? -1 : 1)); rerender(); });
          row.addEventListener("dragstart", event => event.dataTransfer.setData("text/plain", definition.key));
          row.addEventListener("dragover", event => event.preventDefault());
          row.addEventListener("drop", event => { event.preventDefault(); moveClassificationRank(classification, group, event.dataTransfer.getData("text/plain"), insertionIndex); rerender(); });
          const up = node("button", "touch-action rank-up", "↑");
          up.type = "button";
          up.setAttribute("aria-label", "Move " + definition.label + " up");
          up.disabled = insertionIndex === 0;
          up.addEventListener("click", () => {
            moveClassificationRank(classification, group, definition.key, insertionIndex - 1);
            rerender();
          });
          row.append(drag, up);
        } else row.append(node("span", "classification-fixed", group.id === "album_dot" ? String(index + 1) : "n/a"));
        const label = node("div", "classification-label", definition.label);
        const enabled = node("input", "classification-enable"); enabled.type = "checkbox"; enabled.checked = classification.enabled[definition.key] !== false; enabled.title = "Enable presentation condition"; enabled.setAttribute("aria-label", `Enable ${definition.label}`); enabled.addEventListener("change", () => { classification.enabled[definition.key] = enabled.checked; refreshKeyPreview(); }); row.append(enabled, label);
        if (hasType) {
          const type = node("input", "classification-type"); type.type = "text";
          type.value = classification.types[definition.key]; type.maxLength = 6;
          type.setAttribute("aria-label", `Type for ${definition.label}`);
          type.addEventListener("change", () => {
            const target = type.value.trim().toUpperCase();
            if (!["ARTIST", "ALBUM", "COMP"].includes(target)) {
              type.setCustomValidity("Enter ARTIST, ALBUM or COMP.");
              type.reportValidity();
            } else classification.types[definition.key] = target;
            type.value = classification.types[definition.key];
            type.setCustomValidity("");
            refreshKeyPreview();
          });
          row.append(type);
        }
        const colors = classification.colors[definition.key] || [];
        const swatches = node("div", "classification-colors");
        const colorControls = colors.map((_, colorIndex) => {
          const control = classificationColorControl(colors, colorIndex, definition, group);
          control.disabled = groupDisabled(); swatches.append(control);
          return control;
        });
        row.append(swatches);
        if (definition.webp_key) {
          const webp = node("input", "classification-webp");
          webp.type = "checkbox";
          webp.checked = !!classification.webp[definition.webp_key];
          webp.setAttribute("aria-label", `${definition.label} WebP`);
          webp.addEventListener("change", () => classification.webp[definition.webp_key] = webp.checked);
          row.append(webp);
        }
        const reset = node("button", "palette-reset"); reset.type = "button";
        reset.setAttribute("aria-label", `Reset ${definition.label} colors`);
        const resetIcon = node("span", "", "↶");
        resetIcon.setAttribute("aria-hidden", "true");
        reset.append(resetIcon, node("span", "", "Reset"));
        reset.addEventListener("click", () => {
          for (const [index, color] of mediaContract.defaults.colors[definition.key].entries()) {
            colors[index] = color;
            paintSwatch(colorControls[index], color);
          }
          updatePreview();
        }); row.append(reset);
        section.append(row);
      });
      if (group.disable_key) {
        const row = node("div", "classification-row classification-disable-row");
        const disable = node("input", "classification-enable");
        disable.type = "checkbox"; disable.checked = groupDisabled();
        disable.setAttribute("aria-label", group.disable_label);
        disable.addEventListener("change", () => { classification.disabled[group.disable_key] = disable.checked; rerender(); });
        row.append(disable, node("span", "classification-label", group.disable_label), node("span", "classification-fixed", "n/a"), node("span", "classification-colors classification-neutral"));
        if (hasType) row.append(node("span", "classification-type", "OPTION"));
        section.append(row);
      }
      paletteColumn.append(section);
    }
  } else {
    paletteColumn.append(node("h4", "frame-heading", "Album Card Frames"));
    for (const [key, style] of Object.entries(graphical.frame_styles)) {
      const row = node("div", "frame-style-row"), color = colorControl(style, "color", style.name, "", key), reset = node("button", "palette-reset", "○ Reset"); reset.type = "button";
      reset.addEventListener("click", () => { Object.assign(style, cloneGraphicalEnhancement(baseline.frame_styles[key])); paintSwatch(color, style.color); updatePreview(); });
      row.append(node("span", "", style.name), color, reset); paletteColumn.append(row);
    }
  }
  const top = node("div", "classification-top");
  const keyPreview = node("div", "album-status-key classification-settings-key");
  function refreshKeyPreview() {
    if (mediaContract?.status_key) {
      const artist = state.libraryMode === "artists" ? state.artist : null;
      renderMediaClassificationTable(keyPreview, {
        ...mediaContract.status_key,
        groups: mediaContract.groups,
        baseline_colors: mediaContract.defaults.colors,
      },
        classification, mediaStatusKeyProjection(artist ? artistOverviewAlbums(artist, false) : [], artist, classification));
    }
  }
  if (mediaContract) {
    const expandable = node("details", "classification-top-container");
    expandable.open = view.keyOpen !== false;
    expandable.addEventListener("toggle", () => { view.keyOpen = expandable.open; });
    expandable.append(node("summary", "", mediaContract.status_key.feature), keyPreview, wheelColumn);
    top.append(expandable);
    refreshKeyPreview();
  } else top.append(wheelColumn);
  const resize = node("div", "classification-wheel-resize");
  resize.tabIndex = 0;
  resize.setAttribute("role", "separator");
  resize.setAttribute("aria-label", "Resize OLED Chroma Wheel");
  resize.setAttribute("aria-orientation", "horizontal");
  resize.setAttribute("aria-valuemin", "88");
  resize.setAttribute("aria-valuemax", "320");
  function resizeWheel(size) {
    view.wheelSize = Math.max(88, Math.min(320, Math.round(size)));
    top.style.setProperty("--classification-wheel-size", `${view.wheelSize}px`);
    resize.setAttribute("aria-valuenow", String(view.wheelSize));
  }
  resizeWheel(view.wheelSize ?? 128);
  let dragStart = null;
  resize.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    dragStart = {y: event.clientY, size: wheel.offsetWidth};
    resize.setPointerCapture(event.pointerId);
  });
  resize.addEventListener("pointermove", event => {
    if (dragStart) resizeWheel(dragStart.size + event.clientY - dragStart.y);
  });
  resize.addEventListener("lostpointercapture", () => { dragStart = null; });
  resize.addEventListener("keydown", event => {
    if (!["ArrowUp", "ArrowDown", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    resizeWheel({Home: 88, End: 320, ArrowUp: wheel.offsetWidth - 12, ArrowDown: wheel.offsetWidth + 12}[event.key]);
  });
  layout.append(top, resize, paletteColumn); panel.append(layout);
  const swatches = [...paletteColumn.querySelectorAll(".graphical-color-input")];
  const selection = swatches.find(swatch => !swatch.disabled
    && (!selectedSwatch || swatch.dataset.swatchKey === selectedSwatch));
  if (selection) selection.click();
  else updatePreview();
  function wheelColor(event) {
    if (!selected) return;
    const box = wheel.getBoundingClientRect(), x = (event.clientX - box.left) / box.width * 2 - 1, y = (event.clientY - box.top) / box.height * 2 - 1;
    const saturation = Math.min(1, Math.hypot(x, y)), hue = (Math.atan2(y, x) * 180 / Math.PI + 360 + Number(graphical.wheel_hue_shift_degrees)) % 360;
    const light = Math.min(1, .3 + Number(graphical.wheel_brightness_percent) / 170 * .7), value = hsvToHex(hue, saturation, light);
    setColor(value);
    marker.style.left = `${(x + 1) * 50}%`; marker.style.top = `${(y + 1) * 50}%`;
    if (selected.bannerKey && selected.key === "background" && graphical.banner_random_harmony) {
      selected.object.frame = hsvToHex(hue + 145, .62, .86); selected.object.letters = hsvToHex(hue + 42, .72, 1);
      panel.querySelectorAll(`[data-banner-key="${selected.bannerKey}"]`).forEach(input => paintSwatch(input, selected.object[input.dataset.colorKey]));
      updatePreview();
    }
  }
  let wheelDragging = false;
  wheel.addEventListener("pointerdown", event => { wheelDragging = true; wheel.setPointerCapture(event.pointerId); wheelColor(event); });
  wheel.addEventListener("pointermove", event => { if (wheelDragging) wheelColor(event); });
  for (const eventName of ["pointerup", "pointercancel", "lostpointercapture"]) wheel.addEventListener(eventName, () => wheelDragging = false);
  hueRange.addEventListener("input", () => { graphical.wheel_hue_shift_degrees = Number(hueRange.value); hueLabel.firstChild.textContent = `Hue Range · ${hueRange.value}°`; wheel.style.setProperty("--wheel-rotation", `${hueRange.value}deg`); });
  brightnessRange.addEventListener("input", () => { graphical.wheel_brightness_percent = Number(brightnessRange.value); brightnessLabel.firstChild.textContent = `Brightness · ${brightnessRange.value}%`; wheel.style.setProperty("--wheel-brightness", String(Math.max(.45, brightnessRange.value / 100))); });

  host.append(panel);
}

function renderArtworkEnhancement(host, draft, applyPreset, resetDefault = false) {
  const graphical = normalizeGraphicalEnhancement(settingValue(draft, "webgui_ui.enhancement", {}));
  const presets = graphical.adjustment_presets;
  const activeValues = enhancementValues(draft);
  const tintColor = value => /^#[0-9a-f]{6}$/i.test(value) ? value.toUpperCase() : "#FFB36B";
  const activeTint = tintColor(settingValue(draft, "output.upscale_tint_color"));
  const matches = preset => preset.saved && Array.isArray(preset.values)
    && tintColor(preset.tint_color) === activeTint
    && effectiveEnhancementValues(preset.values).every((value, index) => value === activeValues[index]);
  const activeIndex = presets.findIndex(preset => preset.active && matches(preset));
  const matching = activeIndex >= 0 ? activeIndex : presets.findIndex(matches);
  let selected = Math.max(0, matching);
  const panel = node("section", "enhancement-defaults-panel");
  panel.append(node("h4", "settings-group-heading", "Enhancement Defaults"));
  const presetRows = node("div", "preset-rows");
  const rows = presets.map((preset, index) => {
    const label = index ? "Custom " + "ABCD"[index - 1] : "Default";
    const row = node("div", "preset-row"), slot = node("div", "preset-slot");
    const choice = node("label", "preset-choice");
    const radio = node("input");
    radio.type = "radio";
    radio.name = "enhancement-preset";
    radio.addEventListener("change", () => {
      selected = index;
      loadPreset();
    });
    choice.append(radio, node("span", "", label));
    slot.append(choice);
    if (index === 0) slot.append(defaultResetButton(() => resetSliders(true)));
    const name = node("input");
    name.maxLength = 20;
    name.setAttribute("aria-label", label + " preset name");
    row.append(slot, name, node("small", "", preset.saved ?
      (index === matching ? "Active · " : "") + Object.values(preset.filters || {}).filter(Boolean).length +
      " filters · " + preset.values.filter(Boolean).length + " detailed" : "Not saved yet"));
    presetRows.append(row);
    return {radio, name};
  });
  panel.append(presetRows);

  const actions = node("div", "enhancement-preset-actions");
  const use = node("button", "operation-button", "Use Selected Slider Values");
  use.type = "button";
  use.addEventListener("click", () => {
    const name = rows[selected].name.value;
    loadPreset();
    rows[selected].name.value = name;
  });
  const apply = node("button", "operation-button", "Apply");
  apply.type = "button";
  actions.append(use, apply);
  panel.append(actions, settingsAction(apply, async () => {
    const name = rows[selected].name.value.trim();
    if (!name) throw new Error("Enter a name for this preset.");
    const preset = {name, ...sliderValues(), tint_color: tint.value.toUpperCase(), saved: true, active: true};
    await applyPreset(selected, preset, graphical);
  }));
  const customization = node("div", "filter-customization-heading");
  const resetChoice = node("label", "preset-choice"), resetCustom = node("input");
  resetCustom.type = "radio";
  resetChoice.append(resetCustom, node("span", "", "Reset Custom Sliders"));
  customization.append(node("h4", "settings-group-heading", "Filter Customization"), resetChoice);
  panel.append(customization);
  resetCustom.addEventListener("change", () => resetSliders(false));

  const sample = "/assets/enhancement-band.jpg";
  const compare = node("div", "enhancement-compare");
  function previewPane(label, className) {
    const pane = node("div", "enhancement-preview " + className), image = node("img");
    image.src = sample;
    image.alt = "";
    pane.append(node("span", "", label), image);
    compare.append(pane);
    return image;
  }
  previewPane("CURRENT", "current");
  const adjusted = previewPane("ADJUSTED", "adjusted");
  const previewStatus = node("p", "operation-error");
  previewStatus.setAttribute("role", "status");
  previewStatus.hidden = true;
  panel.append(compare, previewStatus);

  const grid = node("div", "enhancement-default-sliders");
  const tint = node("input");
  tint.type = "color";
  tint.title = "Choose Tint color";
  tint.setAttribute("aria-label", "Choose Tint color");
  tint.addEventListener("input", () => { resetCustom.checked = false; schedulePreview(); });
  const sliders = ART_SLIDERS.map(([label, , , minimum, maximum, suffix], index) => {
    if (index === 0 || index === FILTER_ROWS.length)
      grid.append(node("h4", "settings-group-heading", index ? "Detailed" : "Filters"));
    const row = node("div", "enhancement-default-slider"), top = node("div");
    const title = node("label", "", label), value = node("b"), input = node("input");
    input.id = "enhancement-slider-" + label.toLowerCase().replace(/[^a-z]+/g, "-");
    title.htmlFor = input.id;
    input.type = "range";
    input.min = minimum;
    input.max = maximum;
    input.addEventListener("input", () => {
      resetCustom.checked = false;
      value.textContent = input.value + suffix;
      schedulePreview();
    });
    top.append(title);
    if (label === "Tint") top.append(tint);
    top.append(value);
    row.append(top, input);
    grid.append(row);
    return {input, value, suffix};
  });
  panel.append(grid);
  settingsHelp(panel, "When are these adjustments used?", "Apply saves both groups as the upscale default. Select the saved name under Filters in Artist Art, Album Artwork or COMP to apply it to an edit.");
  host.append(panel);

  function sliderValues() {
    const inputs = sliders.map(({input}) => Number(input.value));
    return {
      filters: Object.fromEntries(FILTER_ROWS.map((label, i) => [label, inputs[i]])),
      values: inputs.slice(FILTER_ROWS.length),
    };
  }
  let timer, request;
  function schedulePreview() {
    clearTimeout(timer);
    request?.abort();
    timer = setTimeout(async () => {
      if (!panel.isConnected) return;
      const controller = new AbortController();
      request = controller;
      const payload = {};
      const {filters, values} = sliderValues();
      applyEnhancementValues(payload, values);
      payload.output.filters = filters;
      payload.output.upscale_tint_color = tint.value;
      try {
        const result = await post("/api/settings/enhancement-preview", payload.output, {signal: controller.signal});
        if (!controller.signal.aborted && panel.isConnected) {
          adjusted.src = result.image;
          previewStatus.hidden = true;
        }
      } catch (error) {
        if (!controller.signal.aborted && panel.isConnected) {
          previewStatus.textContent = error.message;
          previewStatus.hidden = false;
        }
      }
    }, 120);
  }

  function setSliderValues(values, color, filters = {}) {
    const levels = [...FILTER_ROWS.map(label => filters[label] || 0), ...values];
    sliders.forEach(({input, value, suffix}, index) => {
      input.value = levels[index] ?? 0;
      value.textContent = input.value + suffix;
    });
    tint.value = color;
    schedulePreview();
  }
  function resetSliders(factory) {
    if (!factory && selected === 0) return;
    if (factory && selected !== 0) {
      selected = 0;
      loadPreset();
    }
    setSliderValues(factory ? enhancementValues({}) : ENHANCEMENT_VALUE_FIELDS.map(() => 0),
      factory ? tintColor() : tint.value);
    resetCustom.checked = !factory;
  }
  function loadPreset(useActive = false) {
    const preset = presets[selected];
    const useSaved = !useActive && preset.saved;
    const values = useSaved ? preset.values || [] : activeValues;
    resetCustom.checked = false;
    resetCustom.disabled = selected === 0;
    rows.forEach(({radio, name}, index) => {
      radio.checked = selected === index;
      name.disabled = selected !== index;
      name.value = presets[index].name;
    });
    setSliderValues(values, useSaved ? tintColor(preset.tint_color) : activeTint,
      useSaved ? preset.filters : presets[matching]?.filters);
  }
  loadPreset(matching < 0);
  if (resetDefault) resetSliders(true);
}

function renderArtworkDirectory(host, label, value, showLabel = true) {
  const field = node("label", "setting-field derived-path");
  field.classList.add("greyed-path");
  const path = node("input");
  path.type = "text";
  path.readOnly = true;
  path.value = value || "";
  path.setAttribute("aria-label", label);
  if (showLabel) field.append(node("span", "", label));
  else field.classList.add("path-only");
  field.append(path);
  host.append(field);
  return field;
}

function settingsHelp(host, summary, detail) {
  const help = node("details", "settings-help"), heading = node("summary", "", "ⓘ  " + summary);
  help.append(heading, node("p", "", detail)); host.append(help); return help;
}
function formatStorageBytes(value) {
  const bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes < 1) return "0 B";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"], index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  return `${(bytes / (1024 ** index)).toFixed(index ? 1 : 0)} ${units[index]}`;
}
function renderStorageSettings(host, storageRoot, advanced) {
  const summary = node("div", "storage-summary"); summary.append(node("p", "settings-subcopy", "Loading persistent WebGUI storage…")); host.append(summary);
  void api("/api/storage").then(value => {
    clear(summary);
    for (const [label, detail, size] of [
      ...(storageRoot ? [["Storage Root", storageRoot, "deployment path"]] : []),
      ["PostgreSQL Catalog", value.database, formatStorageBytes(value.database_bytes)],
      ["Persistent Cache Directory", value.cache, "mounted path"],
      ["V/A / OST Artist Images Directory", value.artist_art, "mounted path"],
      ["Provider Credential Directory", value.credentials, "protected path"],
      ["Configuration File", value.configuration, "Config v5"],
    ]) {
      const row = node("div", "storage-row"); row.append(node("strong", "", label), node("span", "storage-path", detail || "Not configured"), node("span", "storage-size", size)); summary.append(row);
    }
    const runtime = node("div", "storage-runtime"); runtime.append(node("strong", "", "Runtime"), node("span", "", `v${value.version} · PostgreSQL · ${(value.mode || "read").toUpperCase()}`)); summary.append(runtime);
  }).catch(error => { clear(summary); summary.append(node("p", "operation-error", error.message)); });
  settingsHelp(host, "What is included in storage usage?", "The exact catalog size comes from PostgreSQL. Persistent Cache, V/A / OST Artist Images, Provider Credentials, and Configuration are mounted paths; SPLINED does not recursively scan those network folders merely to open Settings.");
  if (!advanced) return;
  const reset = node("section", "database-reset");
  reset.append(
    node("h4", "settings-group-heading", "Reset PostgreSQL Catalog"),
    node("p", "settings-warning", "Destructive: removes indexed Artists, Albums, tracks, queued work, cache, history and audit logs. PostgreSQL schema, indexes, migrations, and the WebGUI administrator are preserved. Music files are never changed."),
  );
  const target = node("code", "storage-path", "Loading active target…");
  const confirmation = node("input"); confirmation.type = "text"; confirmation.disabled = true;
  const button = node("button", "operation-button full-action danger-action", "Reset Database to Zero Records");
  button.type = "button"; button.disabled = true;
  reset.append(node("p", "settings-subcopy", "Active PostgreSQL target: "), target, confirmation, button);
  void api("/api/database/reset-target").then(value => {
    target.textContent = value.target;
    confirmation.disabled = false;
    confirmation.placeholder = `Type RESET ${value.target}`;
    const expected = `RESET ${value.target}`;
    const update = () => { button.disabled = confirmation.value !== expected; };
    confirmation.addEventListener("input", update); update();
    button.addEventListener("click", () => runAction(async () => {
      if (confirmation.value !== expected) throw new Error("Type the exact reset confirmation first");
      if (!window.confirm(`Reset ${value.target} to an empty SPLINED catalog? This cannot be undone.`)) return;
      const result = await post("/api/database/reset", {target: value.target, confirmation: confirmation.value});
      $("workspaceDialog").close();
      setStatus(`PostgreSQL reset complete · removed ${result.removed?.artists || 0} Artists / ${result.removed?.albums || 0} Albums / ${result.removed?.tracks || 0} tracks`);
      await initialize();
    }));
  }).catch(error => { target.textContent = error.message; target.classList.add("operation-error"); });
  host.append(reset);
}
function renderSourceOrderSettings(host, draft, selectedProvider, selectProvider, rerender) {
  settingsHelp(host, "Why can a connected provider say Excluded?", "Connection credentials and artwork-search inclusion are separate. Excluded providers can still be tested under Connections but are not queried for candidate artwork.");
  host.append(node("h4", "settings-group-heading", "Artwork Search Order"), node("p", "settings-subcopy", "Move a provider left or right. Select a card to edit its candidate quality policy below."));
  const configured = Array.from(settingValue(draft, "sources.cover_sources", [])), excluded = new Set(settingValue(draft, "sources.exclude_cover_sources", []));
  if (!configured.includes("navidrome")) {
    const deezerIndex = configured.indexOf("deezer");
    configured.splice(deezerIndex < 0 ? configured.length : deezerIndex, 0, "navidrome");
    setSettingValue(draft, "sources.cover_sources", configured);
  }
  const sourceInfo = new Map(SOURCES.filter(([, key]) => key).map(([label, key, icon]) => [key === "fanart" ? "fanarttv" : key, {label, icon}]));
  const artistOnly = Array.from(ARTIST_IMAGE_SOURCES).filter(key =>
    !configured.includes(key)
    && (draft.source_policies?.[key]?.include_in_artist_art_search ?? true));
  const ordered = ["samples", "local", ...configured.filter(key => key !== "local"), ...artistOnly];
  const strip = node("div", "settings-source-strip");
  for (const key of ordered) {
    const info = key === "samples" ? {label: "Samples", icon: "⊘"} : (sourceInfo.get(key) || {label: key, icon: key}), configuredIndex = configured.indexOf(key);
    const card = node("div", "settings-source-card" + (selectedProvider === key ? " active" : "") + (excluded.has(key) ? " excluded" : ""));
    const choose = node("button", "source-card-main"); choose.type = "button";
    const albumEnabled = key === "local" || key !== "samples" && !excluded.has(key) && draft.source_policies?.[key]?.enabled !== false;
    const configuredArtist = key === "local" || ARTIST_IMAGE_SOURCES.has(key) && (draft.source_policies?.[key]?.include_in_artist_art_search ?? true);
    const mode = configuredArtist && albumEnabled ? "Artist / Album" : configuredArtist ? "Artist-Only" : albumEnabled ? "Album-Only" : "Deactivated";
    const modeClass = configuredArtist && albumEnabled ? "artist-album" : configuredArtist ? "artist-only" : albumEnabled ? "album-only" : "deactivated";
    const top = node("span", "settings-source-top");
    top.append(info.icon === "⊘" ? node("span", "source-symbol", "⊘") : image("/assets/source-icons/" + info.icon + ".svg", "", ""), node("strong", "", info.label));
    const counts = node("span", "settings-source-counts");
    counts.append(node("span", "settings-search-glyph", "🔍"));
    const rows = node("span", "settings-source-count-rows");
    rows.append(node("small", configuredArtist ? "" : "inactive", `${state.sourceCounts.artist?.[key] || 0} Artist`));
    rows.append(node("small", albumEnabled ? "" : "inactive", `${state.sourceCounts.cover?.[key] || 0} Cover`));
    counts.append(rows);
    const status = node("span", `settings-source-mode mode-${modeClass}`);
    status.append(node("span", "source-status-radio"), node("span", "", mode));
    choose.append(top, counts, status);
    choose.disabled = key === "local" || key === "samples";
    if (key !== "local" && key !== "samples") choose.addEventListener("click", () => { selectProvider(key); rerender(); });
    const moves = node("div", "source-move-buttons");
    for (const [label, delta] of [["‹", -1], ["›", 1]]) {
      const move = node("button", "", label); move.type = "button"; move.disabled = key === "samples" || key === "local" || configuredIndex < 0 || configuredIndex + delta < 0 || configuredIndex + delta >= configured.length;
      move.addEventListener("click", () => { const next = configuredIndex + delta; [configured[configuredIndex], configured[next]] = [configured[next], configured[configuredIndex]]; setSettingValue(draft, "sources.cover_sources", configured); rerender(); }); moves.append(move);
    }
    card.append(choose, moves); strip.append(card);
  }
  host.append(strip);
}
async function renderConnectionSettings(host, initialProvider, credentialsPath) {
  settingsHelp(host, "Does Test enable artwork search?", "No. Test validates the saved provider connection. Include the provider separately under Artwork Sources.");
  host.append(node("h4", "settings-group-heading", "Credentials Path"));
  renderArtworkDirectory(host, "Credentials Path", credentialsPath, false);
  host.append(node("h4", "settings-group-heading", "Source Provider Credentials"));
  const picker = node("label", "settings-provider-picker"), select = node("select"); picker.append(node("span", "", "Provider"));
  for (const name of ["navidrome", "fanarttv", "lastfm", "discogs", "musicbrainz"]) { const option = node("option", "", name === "fanarttv" ? "Fanart.tv" : name[0].toUpperCase() + name.slice(1)); option.value = name; select.append(option); }
  select.value = initialProvider; picker.append(select); host.append(picker);
  const panel = node("div", "connection-editor"); host.append(panel);
  let generation = 0;
  async function load(provider) {
    const current = ++generation;
    clear(panel); panel.append(node("p", "settings-subcopy", "Loading saved connection…"));
    try {
      const result = await api("/api/credentials/" + provider), inputs = {};
      if (current !== generation) return;
      clear(panel);
      for (const item of result.fields) {
        const input = field(panel, item.name.replaceAll("_", " "), item.value, item.secret ? "password" : "text");
        input.placeholder = item.secret && item.configured ? "Saved · leave blank to retain" : item.configured ? "Saved" : "Optional"; inputs[item.name] = input;
      }
      const configured = result.fields.some(item => item.configured);
      panel.append(node("p", configured ? "connection-saved" : "settings-subcopy", configured ? "Saved" : "Not configured"));
      const actions = node("div", "connection-actions");
      actionButton("Reload", () => load(provider), actions);
      const schedule = node("div");
      const showSchedule = async ok => {
        clear(schedule);
        if (!ok || provider !== "navidrome" || !configured) return;
        const saved = await api("/api/navidrome/schedule");
        if (!saved.available || current !== generation) return;
        const label = node("label", "setting-field");
        const choice = node("select");
        for (const [minutes, title] of [[0, "Off"], [30, "Every 30 minutes"], [60, "Hourly"],
            [360, "Every 6 hours"], [1440, "Daily"]]) {
          const option = node("option", "", title);
          option.value = String(minutes);
          choice.append(option);
        }
        choice.value = String(saved.minutes);
        choice.addEventListener("change", () => runAction(async () => {
          choice.disabled = true;
          try {
            const result = await post("/api/navidrome/schedule", {minutes: Number(choice.value)});
            saved.minutes = result.minutes;
            setStatus(result.minutes ? "Navidrome scan scheduled" : "Navidrome scan schedule off");
          } finally {
            choice.value = String(saved.minutes);
            choice.disabled = false;
          }
        }));
        label.append(node("span", "", "Navidrome scan schedule"), choice);
        schedule.replaceChildren(label);
      };
      const testResult = connectionTestResult(provider, actions, showSchedule);
      actionButton("Save Connection", async () => { await post("/api/credentials/" + provider, Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]))); if (current === generation) await load(provider); setStatus(provider + " credentials saved"); }, actions);
      panel.append(actions);
      panel.append(testResult, schedule);
      void showSchedule(true).catch(() => clear(schedule));
    } catch (error) {
      if (current === generation) { clear(panel); panel.append(node("p", "operation-error", error.message)); }
    }
  }
  select.addEventListener("change", () => load(select.value)); await load(initialProvider);
}
function connectionTestResult(provider, actions, onTest = null) {
  const result = node("p", "connection-test-result");
  result.setAttribute("role", "status");
  function show(message, tone) {
    result.textContent = message;
    result.dataset.tone = tone;
  }
  actionButton("Test Connection", async () => {
    show("Testing saved connection…", "pending");
    try {
      const value = await post("/api/credentials/" + provider + "/test");
      show(value.message, value.ok ? "ready" : "error");
      if (onTest) await onTest(value.ok);
    } catch (error) {
      if (onTest) await onTest(false);
      show(error.message, "error");
    }
  }, actions);
  return result;
}
async function renderMediaStatePolicyEditor(host) {
  const panel = node("section", "media-state-policy-editor");
  panel.append(
    node("h4", "settings-group-heading", "Artist & Album State Policy · JSON"),
    node("p", "settings-subcopy", "Local artist and album status rules for this installation."));
  const editor = node("textarea", "media-state-policy-json");
  editor.spellcheck = false; editor.setAttribute("aria-label", "Artist and Album state policy JSON");
  editor.placeholder = "Loading the PostgreSQL media-state policy…"; panel.append(editor);
  const status = node("p", "settings-subcopy", "Loading active policy…");
  const actions = node("div", "connection-actions"), reload = node("button", "operation-button", "Reload"), save = node("button", "operation-button", "Validate & Save Policy");
  reload.type = save.type = "button"; actions.append(reload, save); panel.append(actions, status); host.append(panel);
  const loadPolicy = async () => {
    const {policy: value, editor_json: text} = await api("/api/settings/media-state-policy?editor=1");
    editor.value = text;
    status.textContent = `${value.policy_id || "SPLINED policy"} · schema ${value.schema_version}`;
  };
  reload.addEventListener("click", () => runAction(loadPolicy));
  save.addEventListener("click", () => runAction(async () => {
    const value = JSON.parse(editor.value);
    const {policy: saved, editor_json: text} = await post("/api/settings/media-state-policy?editor=1", {policy: value});
    state.mediaStatePolicy = saved;
    applyMediaStatePolicyPalette();
    editor.value = text;
    status.textContent = `${saved.policy_id} validated and active`;
    renderAll(); setStatus("Artist & Album state policy validated and saved");
  }));
  try { await loadPolicy(); } catch (error) { status.className = "operation-error"; status.textContent = error.message; }
}
async function renderCompReportPolicyEditor(host) {
  const panel = node("section", "media-state-policy-editor");
  panel.append(
    node("h4", "settings-group-heading", "Artist COMP Report Policy · JSON"),
    node("p", "settings-subcopy", "Local matching, artwork reuse and batch completion rules."));
  const editor = node("textarea", "media-state-policy-json");
  editor.spellcheck = false; editor.setAttribute("aria-label", "Artist COMP report policy JSON");
  editor.placeholder = "Loading the PostgreSQL COMP report policy…"; panel.append(editor);
  const status = node("p", "settings-subcopy", "Loading active policy…");
  const actions = node("div", "connection-actions"), reload = node("button", "operation-button", "Reload"), save = node("button", "operation-button", "Validate & Save Policy");
  reload.type = save.type = "button"; actions.append(reload, save); panel.append(actions, status); host.append(panel);
  const loadPolicy = async () => {
    const value = await api("/api/settings/comp-report-policy");
    state.compReportPolicy = value;
    editor.value = JSON.stringify(value, null, 2) + "\n";
    status.textContent = `${value.policy_id || "SPLINED policy"} · schema ${value.schema_version}`;
  };
  reload.addEventListener("click", () => runAction(loadPolicy));
  save.addEventListener("click", () => runAction(async () => {
    const value = JSON.parse(editor.value);
    const saved = await post("/api/settings/comp-report-policy", {policy: value});
    state.compReportPolicy = saved;
    editor.value = JSON.stringify(saved, null, 2) + "\n";
    status.textContent = `${saved.policy_id} validated and active`;
    setStatus("Artist COMP report policy validated and saved");
  }));
  try { await loadPolicy(); } catch (error) { status.className = "operation-error"; status.textContent = error.message; }
}
function librarySettingsDetails(host, label, className = "") {
  const details = node("details", "library-disclosure " + className);
  details.append(node("summary", "", label));
  const body = node("div", "library-disclosure-body");
  details.append(body);
  host.append(details);
  return {details, body};
}

function renderCatalogMaintenance(host, advanced) {
  const maintenance = node("section", "catalog-maintenance");
  maintenance.append(node("h4", "settings-group-heading", "Library changes"));
  maintenance.append(node("p", "settings-subcopy", "Check the music folder for additions, changes and removals. Open Library reviews to deal with removals that need a decision or return to a saved review."));
  const actions = node("div", "library-settings-actions");
  const check = actionButton("Check for library changes", async () => {
    $("workspaceDialog").close();
    await requestLibraryChangeProbe();
  }, actions);
  check.classList.add("library-primary-action");
  const localMatches = node("a", "secondary", "Tracks and local matches");
    localMatches.href = "/local-matches";
    actions.append(localMatches);
    maintenance.append(actions);
  host.append(maintenance);

  const {body: tools} = librarySettingsDetails(host, "Catalog maintenance");
  tools.append(node("h5", "", "Recheck the entire library"), node("p", "settings-subcopy", "Use this for full catalog revalidation. It scans the whole music folder and reuses unchanged index records."));
  const refresh = node("div", "library-settings-actions");
  actionButton("Run full index refresh", async () => {
    state.indexStatusRevision = setStatus("PostgreSQL full refresh started · scanning the music library…", "busy");
    $("workspaceDialog").close();
    const job = await post("/api/jobs", {kind: "index", payload: {mode: "full"}});
    state.submittedIndexJobId = job.id;
    await pollJobs();
  }, refresh);
  tools.append(refresh);

}
function portableSettingsPicker(host, label) {
  const field = node("label", "settings-provider-picker");
  const input = node("input", "restore-file");
  input.type = "file";
  input.accept = ".spl,.SPL";
  field.append(node("span", "", label), input);
  host.append(field);
  return input;
}
function portableSettingsText(file) {
  if (!file) throw new Error("Choose a .SPL Settings file");
  if (file.size > 1_000_000) throw new Error("Portable Settings files may not exceed 1 MiB");
  return file.text();
}
function settingsAction(button, action) {
  const error = node("p", "operation-error");
  error.setAttribute("role", "alert");
  error.hidden = true;
  button.addEventListener("click", () => runAction(async () => {
    error.hidden = true;
    button.disabled = true;
    try {
      await action();
    } catch (failure) {
      error.textContent = failure.message;
      error.hidden = false;
      throw failure;
    } finally {
      button.disabled = false;
    }
  }));
  return error;
}
function renderPortableSettings(host, onImported) {
  const settings = node("section", "backup-column");
  settings.append(node("h4", "", "Portable Settings (.SPL)"));
  settings.append(node("p", "settings-subcopy backup-description", "Export interface and artwork preferences. Classifications, paths, connections and credentials stay local."));
  const download = node("a", "operation-button full-action centered-action", "EXPORT SETTINGS (.SPL)");
  download.href = "/api/settings/export";
  download.download = "";
  settings.append(download);
  const file = portableSettingsPicker(settings, "Settings file (.SPL)");
  const button = node("button", "operation-button full-action", "IMPORT SETTINGS (.SPL)");
  button.type = "button";
  button.disabled = true;
  file.addEventListener("change", () => { button.disabled = !file.files.length; });
  const error = settingsAction(button, async () => {
    const response = await fetch("/api/settings/import", {
      method: "POST",
      headers: {"Content-Type": "text/plain; charset=utf-8", "X-SPLINED-CSRF": state.csrf},
      body: await portableSettingsText(file.files[0]),
    });
    const restored = await response.json();
    if (!response.ok) throw new Error(restored.error || "Unable to import Settings");
    await onImported(restored);
    setStatus("Portable Settings imported");
  });
  settings.append(button, error);
  host.append(settings);
}
async function downloadFullSettingsBackup(password) {
  const browser = {theme: state.theme || "default"};
  try {
    const layout = JSON.parse(localStorage.getItem(layoutStorageKey) || "null");
    if (layout) browser.layout = layout;
  } catch { /* Browser storage is optional. */ }
  const response = await fetch("/api/settings/backup", {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-SPLINED-CSRF": state.csrf},
    body: JSON.stringify({password, browser}),
  });
  if (!response.ok) throw new Error((await response.json()).error || "Unable to back up Settings");
  const objectUrl = URL.createObjectURL(await response.blob());
  const link = node("a");
  link.href = objectUrl;
  link.download = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] || "SPLINED-WebGUI-Settings.spl";
  link.click();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
  setStatus(password ? "Encrypted Settings backup created" : "Settings backup created without a password");
}
function fullSettingsFile(file) {
  if (!file || file.size > 8 * 1024 * 1024) throw new Error("Choose a full .SPL backup of no more than 8 MiB");
  return file;
}
function confirmBackupReset(file, setup, managedCopy, onDeleted) {
  const dialog = node("dialog", "server-directory-dialog backup-reset-dialog");
  dialog.append(node("h3", "", "Reset forgotten backup password"),
    node("p", "settings-warning", "Reset permanently deletes " + file.name + ". Cancel keeps the file and its existing password."));
  const location = node("select");
  const server = node("option", "", "WebGUI's saved backup folder"); server.value = "server";
  location.append(server);
  if (typeof window.showDirectoryPicker === "function") {
    const device = node("option", "", "Folder on this device"); device.value = "device"; location.append(device);
  }
  const target = node("label", "setting-field");
  target.append(node("span", "", "Remove from"), location);
  dialog.append(target);
  if (typeof window.showDirectoryPicker !== "function")
    dialog.append(node("p", "settings-subcopy", "This browser connection can remove the WebGUI server copy. Device downloads can be removed in your file manager."));
  const replace = node("input"); replace.type = "checkbox";
  const replaceLabel = node("label", "preset-choice");
  replaceLabel.append(replace, node("span", "", "Create a new backup after reset"));
  const replacement = node("div");
  const password = field(replacement, "Add a password (optional)", "", "password");
  password.autocomplete = "new-password";
  replacement.append(node("p", "settings-subcopy", "With a blank password, anyone with the file can read its credentials."));
  replacement.hidden = true;
  replace.addEventListener("change", () => { replacement.hidden = !replace.checked; });
  if (!setup) dialog.append(replaceLabel, replacement);
  const cancel = node("button", "minor-button", "Cancel"); cancel.type = "button";
  const remove = node("button", "operation-button danger-action", "Reset and delete backup"); remove.type = "button";
  const actions = node("div", "server-directory-actions"); actions.append(cancel, remove);
  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", event => { if (cancel.disabled) event.preventDefault(); });
  dialog.addEventListener("close", () => dialog.remove(), {once: true});
  const error = settingsAction(remove, async () => {
    const createReplacement = replace.checked;
    const replacementPassword = password.value;
    cancel.disabled = true;
    try {
      let directory;
      if (location.value === "device") {
        try { directory = await window.showDirectoryPicker({mode: "readwrite"}); }
        catch (failure) { if (failure.name === "AbortError") return; throw failure; }
      }
      if (directory) {
        const candidate = await (await directory.getFileHandle(file.name)).getFile();
        if (candidate.size !== file.size) throw new Error("The backup in that folder differs from the selected file");
        const selected = new Uint8Array(await file.arrayBuffer());
        const actual = new Uint8Array(await candidate.arrayBuffer());
        if (selected.some((value, index) => value !== actual[index]))
          throw new Error("The backup in that folder differs from the selected file");
        const envelope = JSON.parse(new TextDecoder().decode(selected));
        if (envelope?.format !== "SPLINED-SETTINGS-BACKUP/1" || typeof envelope.ciphertext !== "string")
          throw new Error("Choose a password-protected full Settings backup");
        await directory.removeEntry(file.name);
      } else if (!await managedCopy(file)) {
        throw new Error("The selected backup is unavailable in WebGUI’s saved backup folder");
      }
      dialog.close();
      onDeleted();
      setStatus("Selected Settings backup deleted");
      if (createReplacement) {
        try { await downloadFullSettingsBackup(replacementPassword); }
        catch (failure) {
          setStatus("Selected backup deleted · unable to create a new backup: " + failure.message, "error");
        }
      }
    } finally { cancel.disabled = false; }
  });
  dialog.append(actions, error);
  document.body.append(dialog);
  dialog.showModal();
  cancel.focus();
}
function renderFullSettingsBackup(host, setup = false) {
  const panel = node("section", "backup-column");
  panel.append(node("h4", "", "Full Settings Backup"));
  if (!setup) {
    const description = node("p", "settings-subcopy backup-description");
    panel.append(description);
    const exportPassword = field(panel, "Add a password (optional)", "", "password");
    exportPassword.autocomplete = "new-password";
    const updateDescription = () => {
      description.textContent = exportPassword.value
        ? "Save FULL WebGUI settings, classifications, policy revisions, and credentials in one encrypted .SPL."
        : "Save FULL WebGUI settings, classifications, policy revisions, and credentials in one .SPL. Add a password to encrypt the backup.";
    };
    exportPassword.addEventListener("input", updateDescription);
    updateDescription();
    const download = node("button", "operation-button full-action", "Back Up Settings (.SPL)");
    download.type = "button";
    panel.append(download, settingsAction(download, async () => {
      await downloadFullSettingsBackup(exportPassword.value);
      exportPassword.value = "";
      updateDescription();
    }));
  }
  const recovery = node("details");
  recovery.append(node("summary", "", "Restore Full Settings (.SPL)"));
  recovery.append(node("p", "settings-subcopy", "Restore saved settings, credentials, and policy revisions into this WebGUI installation."));
  const file = portableSettingsPicker(recovery, "Full WebGUI backup (.SPL)");
  const password = field(recovery, "Enter the (optional) backup password", "", "password");
  password.autocomplete = "current-password";
  const restore = node("button", "operation-button full-action", "Restore Settings");
  restore.type = "button";
  recovery.append(restore, settingsAction(restore, async () => {
    const selected = fullSettingsFile(file.files[0]);
    if (!window.confirm("Restore Settings and publish the saved policy revisions to this WebGUI database?")) return;
    const result = await post("/api/settings/restore", {archive: await selected.text(), password: password.value});
    try {
      if (result.browser.theme) localStorage.setItem("splined.browser-preview.theme", result.browser.theme);
      if (result.browser.layout) localStorage.setItem(layoutStorageKey, JSON.stringify(result.browser.layout));
    } catch { /* Server Settings are already restored. */ }
    location.reload();
  }));
  const reset = node("button", "minor-button", "Reset forgotten backup password");
  reset.type = "button";
  reset.disabled = true;
  file.addEventListener("change", () => { reset.disabled = !file.files.length; });
  recovery.append(reset, settingsAction(reset, () => {
    confirmBackupReset(fullSettingsFile(file.files[0]), setup, async selected => {
      const result = await post("/api/settings/backup/reset", {
        filename: selected.name, archive: await selected.text(), confirm_delete: true,
      });
      return result.deleted;
    }, () => {
      file.value = "";
      password.value = "";
      reset.disabled = true;
    });
  }));
  panel.append(recovery);
  host.append(panel);
}
function renderRuntimeSettings(host, section, draft, bindings, saved, advanced) {
  const layout = node("div", "runtime-settings-layout"), processing = node("section", "runtime-column"), logging = node("section", "runtime-column");
  processing.append(node("h4", "", "Processing")); settingsHelp(processing, "When can SPLINED change files?", "Only Live Write permits explicit WRITE and EMBED actions. Read mode keeps searching and previewing available without changing media files.");
  const loggingHeading = node("div", "runtime-column-heading");
  loggingHeading.append(node("h4", "", "Logging"));
  const loggingExpand = node("button", "runtime-expand-toggle", "+");
  loggingExpand.type = "button";
  const setLoggingExpanded = expanded => {
    layout.classList.toggle("logging-expanded", expanded);
    loggingExpand.textContent = expanded ? "−" : "+";
    loggingExpand.title = expanded ? "Compress Logging" : "Expand Logging";
    loggingExpand.setAttribute("aria-label", loggingExpand.title);
    loggingExpand.setAttribute("aria-expanded", String(expanded));
  };
  loggingExpand.addEventListener("click", () => setLoggingExpanded(!layout.classList.contains("logging-expanded")));
  setLoggingExpanded(false);
  loggingHeading.append(loggingExpand); logging.append(loggingHeading);
  logging.append(node("h4", "settings-group-heading runtime-path-heading", "Logging Path"));
  renderArtworkDirectory(logging, "Logging Path", saved.runtime_directories.logging, false);
  for (const descriptor of section.fields || []) {
    if (descriptor.runtimes && !descriptor.runtimes.includes("webgui") || descriptor.advanced && !advanced) continue;
    const target = descriptor.path === "scan.log_dir" || descriptor.path === "verbosity" || descriptor.path.startsWith("logging.") ? logging : processing;
    settingsInput(target, descriptor, descriptor.path, draft, bindings, saved);
  }
  const scope = node("div", "runtime-summary"); scope.append(node("span", "runtime-scope", "Scope  SELECTED / QUEUED"), node("span", "", `Mode  ${(settingValue(draft, "mode", "read") || "read").toUpperCase()}`)); processing.append(scope);
  processing.append(node("h4", "status-bar-heading", "Status Bar"));
  settingsHelp(processing, "How does the status bar show activity?", "Mild shows two lines. Off hides the text and keeps the colored activity bar. Position moves the color bar within the status display. Size changes the text and bar together.");
  const statusBar = normalizeStatusBar(settingValue(draft, "webgui_ui.status_bar", state.statusBar));
  const statusControls = node("div", "status-bar-controls");
  for (const [label, key, choices] of [["Intensity", "intensity", ["Aggressive", "Full", "Mild", "Off"]], ["Position", "position", ["Top", "Middle", "Bottom"]], ["Size", "size", ["Small", "Medium", "Large"]]]) {
    const row = node("label", "status-bar-control"); row.append(node("span", "", label)); const select = node("select");
    for (const choice of choices) { const option = node("option", "", choice); option.value = choice; select.append(option); }
    select.value = statusBar[key];
    select.addEventListener("change", () => { statusBar[key] = select.value; setSettingValue(draft, "webgui_ui.status_bar", {...statusBar}); applyStatusBarPreferences(statusBar, true); });
    row.append(select); statusControls.append(row);
  }
  const preview = node("div", "activity-status settings-status-preview");
  preview.id = "settingsStatusPreview";
  preview.setAttribute("aria-label", "Status Bar Preview");
  const rail = node("span", "status-rail");
  rail.setAttribute("aria-hidden", "true");
  rail.append(node("span", "status-progress"));
  preview.append(node("span", "status-current"), node("span", "status-workspace"), node("span", "status-outcome"), rail);
  processing.append(statusControls, preview);
  const logHeading = node("div", "diagnostic-heading"); logHeading.append(node("strong", "", "WebGUI Events · Audit")); const refresh = node("button", "operation-button", "Refresh"); refresh.type = "button"; logHeading.append(refresh); logging.append(logHeading);
  const auditFilters = node("div", "audit-filters");
  const severity = node("select"), allSeverity = node("option", "", "All severities"); allSeverity.value = ""; severity.append(allSeverity);
  for (const value of ["critical", "error", "warning", "info", "debug", "verbose"]) { const option = node("option", "", value); option.value = value; severity.append(option); }
  const action = node("input"); action.placeholder = "Action contains";
  const correlation = node("input"); correlation.placeholder = "Job / trace / action ID";
  const since = node("input"); since.type = "datetime-local"; since.setAttribute("aria-label", "Audit start time");
  const until = node("input"); until.type = "datetime-local"; until.setAttribute("aria-label", "Audit end time");
  const download = node("a", "operation-button", "Download audit.json"); download.download = "audit.json";
  auditFilters.append(severity, action, correlation, since, until, download); logging.append(auditFilters);
  const events = node("div", "diagnostic-events audit-events", "Loading events…"); events.tabIndex = 0; logging.append(events);
  const query = () => new URLSearchParams(Object.fromEntries(Object.entries({severity: severity.value, action: action.value.trim(), correlation: correlation.value.trim(), since: since.value, until: until.value}).filter(([, value]) => value)));
  async function load() {
    try {
      const rows = await api("/api/diagnostics?" + query()); clear(events);
      if (!rows.length) { events.textContent = "No recorded Audit events match these filters."; return; }
      for (const row of rows) {
        const line = `${String(row.sequence).padStart(8, "0")}  ${row.created_at}  ${row.severity.toUpperCase()}  ${row.action}  ${row.subject}${row.application_version ? "  v=" + row.application_version : ""}${row.application_revision ? "  rev=" + row.application_revision.slice(0, 12) : ""}${row.session_id ? "  session=" + row.session_id.slice(0, 12) : ""}${row.job_id ? "  job=" + row.job_id : ""}${row.trace_id ? "  trace=" + row.trace_id : ""}${row.state_from || row.state_to ? `  ${row.state_from || "—"}→${row.state_to || "—"}` : ""}${row.recovered_from_fallback ? "  RECOVERED" : ""}${row.error ? "  ERROR=" + row.error : ""}${row.details && Object.keys(row.details).length ? "  " + JSON.stringify(row.details) : ""}`;
        events.append(node("div", `audit-event-line severity-${String(row.severity || "info").toLowerCase()}`, line));
      }
    } catch (error) { events.textContent = error.message; }
  }
  const updateDownload = () => download.href = "/api/audit/export?" + query();
  for (const input of [severity, action, correlation, since, until]) input.addEventListener("change", updateDownload);
  action.addEventListener("input", () => { updateDownload(); window.clearTimeout(action._auditTimer); action._auditTimer = window.setTimeout(load, 180); });
  refresh.addEventListener("click", load); updateDownload(); void load(); layout.append(processing, logging); host.append(layout);
  applyStatusBarPreferences(statusBar, true);
  setIndexStatusProgress(state.indexStatusPercent ?? null);
}
async function openSettings(resetDefault = false) {
  state.reviewJobId = null;
  let saved, contract;
  [saved, contract] = await Promise.all([api("/api/settings"), api("/api/settings/contract")]);
  const body = dialog(saved.setup_required ? "Set Up WebGUI" : "Settings · WebGUI / PostgreSQL", "settings");
  const workspace = node("div", "settings-workspace"), nav = node("nav", "settings-nav"), content = node("section", "settings-content");
  workspace.append(nav, content); body.append(workspace);
  // Keep the active server Settings section, its bindings and unsaved inputs mounted.
  const display = saved.setup_required ? null : displayProfiles.settings(workspace, content);
  const classificationView = {};
  let active = resetDefault && !saved.setup_required ? "artwork-enhancement" : "library";
  let advanced = false, sourceProvider = contract.providers[0], credentialProvider = "navidrome", draft = null, bindings = [], setupFile = null;
  const available = contract.sections.filter(section => !section.runtimes || section.runtimes.includes("webgui"));

  function rerenderClassification(preserveDraft) {
    const selector = ".settings-fields-media-classification";
    const fields = content.querySelector(selector);
    const scrollTop = fields.scrollTop;
    const selected = fields.querySelector(".graphical-color-input.active")?.dataset.swatchKey;
    renderSection("media-classification", preserveDraft, selected);
    content.querySelector(selector).scrollTop = scrollTop;
  }

  function renderNav() {
    clear(nav); nav.append(node("div", "settings-nav-title", "SETTINGS SECTIONS"));
    for (const section of available) {
      if (saved.setup_required && section.id !== "library") continue;
      const button = node("button", section.id === active ? "active" : "", section.icon + "  " + section.label); button.type = "button";
      button.addEventListener("click", () => {
        if (display?.close() && section.id === active) return;
        renderSection(section.id);
      });
      nav.append(button);
    }
    display?.addButton(nav);
    const helpLink = node("a", "settings-help-link", "Settings HELP");
    nav.append(externalLink(helpLink, "https://github.com/scottia/S-P-L-I-N-E-D/blob/main/docs/config-v5-reference.md"));
    const advancedButton = node("button", "settings-advanced" + (advanced ? " active" : ""), advanced ? "Advanced ON · All Sections" : "Advanced OFF · All Sections");
    advancedButton.type = "button"; advancedButton.addEventListener("click", () => { applySettingsInputs(draft, bindings, false); advanced = !advanced; renderSection(active, true); }); nav.append(advancedButton);
    if (state.server?.auth_required) {
      const logout = node("button", "", "Sign out"); logout.type = "button";
      logout.addEventListener("click", () => runAction(async () => { await post("/api/logout"); $("workspaceDialog").close(); await initialize(); })); nav.append(logout);
    }
  }
  function addSpecialSection(section, fields) {
    if (section.id === "media-classification") {
      renderGraphicalEnhancement(fields, draft, () => rerenderClassification(true),
        contract.media_classification, fields.dataset.selectedSwatch, classificationView);
    }
    if (section.id === "artwork-enhancement") {
      renderArtworkEnhancement(fields, draft, (index, preset, graphical) => saveCurrentSection(
        section,
        "Applied preset " + preset.name,
        config => {
          applyEnhancementValues(config, preset.values);
          setSettingValue(config, "output.upscale_tint_color", preset.tint_color);
          const enhancement = structuredClone(graphical);
          for (const slot of enhancement.adjustment_presets) slot.active = false;
          enhancement.adjustment_presets[index] = preset;
          setSettingValue(config, "webgui_ui.enhancement", enhancement);
        },
      ), resetDefault);
      resetDefault = false;
    }
    if (section.id === "sources") renderSourceOrderSettings(fields, draft, sourceProvider, value => sourceProvider = value, () => renderSection(active, true));
    if (section.id === "backup") {
      renderPortableSettings(fields, async restored => {
        saved = restored;
        await sessionStatus();
        applySavedPreferences();
        renderAll();
        renderSection("backup");
      });
      renderFullSettingsBackup(fields);
    }
  }
  function applySavedPreferences() {
    applyGraphicalEnhancement(saved.config.webgui_ui?.enhancement);
    applyStatusBarPreferences(saved.config.webgui_ui?.status_bar);
    state.artworkRange = {...state.artworkRange, ...(saved.config.range || {})};
    state.sourceOrder = [...(saved.config.sources?.cover_sources || [])];
    state.sourcePolicies = {...(saved.config.source_policies || {})};
    state.artistSourceEnabled = Array.from(ARTIST_IMAGE_SOURCES).filter(key => artistSourceConfigured(key));
    state.enabledSources = state.sourceOrder.filter(key => !saved.config.sources?.exclude_cover_sources?.includes(key) && saved.config.source_policies?.[key]?.enabled !== false);
  }
  async function saveCurrentSection(section, message = section.label + " settings saved", updateConfig) {
    const ignoredBefore = JSON.stringify(settingValue(saved.config, "library.ignored_subs", []));
    if (section.id === "runtime" && !saved.setup_required) {
      const path = "webgui_ui.status_bar";
      const statusBar = normalizeStatusBar(settingValue(draft, path));
      const savedStatusBar = normalizeStatusBar(settingValue(saved.config, path));
      const statusChanged = JSON.stringify(statusBar) !== JSON.stringify(savedStatusBar);
      const runtimeChanged = (section.fields || []).some(({path, type, default: initial}) => {
        const input = bindings.find(binding => binding.path === path)?.input;
        const display = value => type === "boolean" ? Boolean(value) : String(value ?? "");
        const value = input && !input.disabled ? (type === "boolean" ? input.checked : input.value)
          : display(settingValue(draft, path, initial));
        return value !== display(settingValue(saved.config, path, initial));
      });
      if (statusChanged && !runtimeChanged) {
        const preferences = await post("/api/settings/status-bar", statusBar);
        setSettingValue(saved.config, path, preferences);
        applyStatusBarPreferences(preferences);
        setStatus(message);
        renderSection(active);
        return;
      }
    }
    applySettingsInputs(draft, bindings);
    if (section.id === "library") {
      const separator = String(settingValue(draft, "scan.artist_separator_regex", DEFAULT_ARTIST_SEPARATOR_REGEX));
      const profile = String(settingValue(draft, "scan.artist_separator_profile", "Navidrome default"));
      if (separator !== settingValue(saved.config, "scan.artist_separator_regex", DEFAULT_ARTIST_SEPARATOR_REGEX)
          || profile !== settingValue(saved.config, "scan.artist_separator_profile", "Navidrome default")) {
        const importedProfile = profile.trim();
        setSettingValue(draft, "scan.artist_separator_profile", separator === DEFAULT_ARTIST_SEPARATOR_REGEX ? "Navidrome default" : (importedProfile && importedProfile !== "Navidrome default" ? importedProfile : "Custom Regex"));
      }
    }
    const settingUp = saved.setup_required;
    const config = structuredClone(draft);
    if (updateConfig) updateConfig(config);
    const payload = {
      config,
      save_media_classification: section.id === "media-classification",
    };
    if (settingUp && setupFile) payload.portable_settings = await portableSettingsText(setupFile);
    saved = await post("/api/settings", payload);
    if (settingUp && !saved.setup_required) {
      $("workspaceDialog").close();
      await initialize();
      return;
    }
    await sessionStatus();
    applySavedPreferences();
    renderAll(); setStatus(message); renderSection(active);
    const ignoredAfter = JSON.stringify(settingValue(saved.config, "library.ignored_subs", []));
    if (section.id === "library" && ignoredBefore !== ignoredAfter) {
      await requestLibraryChangeProbe();
    }
  }
  function renderSection(id, preserveDraft = false, selectedSwatch = "") {
    active = id; bindings = [];
    if (!preserveDraft) draft = structuredClone(saved.config);
    if (id !== "runtime") applyStatusBarPreferences();
    draft.library ||= {};
    for (const key of ["various_artist_path", "soundtracks_path", "curated_compilations_path"])
      draft.library[key] ||= draft.library.music_library || "";
    draft.scan ||= {}; draft.scan.artist_separator_regex ??= DEFAULT_ARTIST_SEPARATOR_REGEX; draft.scan.artist_separator_profile ??= "Navidrome default";
    draft.samples ||= {}; draft.aisplined ||= {};
    const section = available.find(item => item.id === id); clear(content); renderNav();
    const header = node("header", "settings-content-header"), copy = node("div");
    copy.append(node("h3", "", section.label), node("p", "", section.description)); header.append(copy);
    content.append(header);
    const libraryPreferences = section.id === "library" && !saved.setup_required;
    if (libraryPreferences) {
      copy.querySelector("p").textContent = "Choose where WebGUI reads music and check for library changes.";
    }
    if (!libraryPreferences && !["backup", "artwork-enhancement"].includes(section.id)) {
      const save = node("button", "", saved.setup_required ? "Save Setup" : "Save " + section.label); save.type = "button";
      header.append(save);
      content.append(settingsAction(save, () => saveCurrentSection(section)));
    }
    const fields = node("div", `settings-fields settings-fields-${section.id}`); content.append(fields);
    if (selectedSwatch) fields.dataset.selectedSwatch = selectedSwatch;
    addSpecialSection(section, fields);
    if (saved.setup_required) {
      fields.append(node("p", "settings-subcopy", "Choose the server’s Music Library. Save Setup writes this installation’s config.toml."));
      const file = portableSettingsPicker(fields, "Optional Settings file (.SPL)");
      const selected = node("p", "settings-subcopy", setupFile ? `Selected ${setupFile.name}` : "");
      file.addEventListener("change", () => {
        setupFile = file.files[0] || null;
        selected.textContent = setupFile ? `Selected ${setupFile.name}` : "";
      });
      fields.append(selected);
      if (saved.database_configured) renderFullSettingsBackup(fields, true);
    } else if (section.id === "library") {
      settingsHelp(fields, "Which folders does SPLINED use?", "Scan Mode may select a narrower server-visible folder. WebGUI derives its application paths from the Storage Root set in the deployment.");
    }
    if (section.id === "artwork-embedding") {
      fields.append(node("h4", "settings-group-heading", "Image Directories"));
      renderArtworkDirectory(fields, "V/A / OST Artist Images Directory", saved.artwork_directories.artist_art);
      fields.append(node("h4", "settings-group-heading", "Sample Images"));
    }
    if (section.id === "runtime") {
      renderRuntimeSettings(fields, section, draft, bindings, saved, advanced);
    }
    else {
      let displayedGroup = "";
      const advancedLibraryFields = node("div", "library-advanced-fields");
      const groupFor = path => section.id === "library" ? (["library.music_library", "library.various_artist_path", "library.soundtracks_path", "library.curated_compilations_path", "scan.scan_mode", "scan.scan_library_dir"].includes(path) ? "Music folders" : path.startsWith("scan.artist_separator_") || path.startsWith("scan.index_") ? "Indexing preferences" : path === "database.url" ? "Database" : "Folder exclusions")
        : "";
      if (section.id === "connections") {
        void renderConnectionSettings(fields, credentialProvider, saved.runtime_directories.credentials);
        if (advanced) { void renderMediaStatePolicyEditor(fields); void renderCompReportPolicyEditor(fields); }
        fields.append(node("h4", "settings-group-heading future-scope-heading", "Optional / Future Scope"));
      }
      for (const descriptor of section.fields || []) {
        if (descriptor.runtimes && !descriptor.runtimes.includes("webgui") || descriptor.advanced && !advanced) continue;
        if (descriptor.path.startsWith("sources.artist_art_")) continue;
        if (section.id === "artwork-enhancement" &&
            (descriptor.path === "output.upscale_tint_color" || ENHANCEMENT_VALUE_FIELDS.some(([, path]) => path === descriptor.path))) continue;
        if (section.id === "artwork-embedding" && descriptor.path === "range.min") {
          fields.append(node("h4", "settings-group-heading", "Resolution Range"));
          settingsHelp(fields, "What do these resolution values mean?", "Minimum, Ideal, Maximum, and Ladder classify candidate image quality. Upscale Below Ideal permits a larger preview, bounded by Max Upscale Percent.");
        }
        const target = libraryPreferences && descriptor.advanced ? advancedLibraryFields : fields;
        const group = groupFor(descriptor.path);
        if (group && group !== displayedGroup) { target.append(node("h4", "settings-group-heading", group)); displayedGroup = group; }
        const input = settingsInput(target, descriptor, descriptor.path, draft, bindings, saved);
        if (section.id === "artwork-embedding" && descriptor.path === "samples.sample_write") {
          const directory = renderArtworkDirectory(fields, "Sample Images Directory", saved.artwork_directories.samples);
          const updateSamplePath = () => { directory.classList.toggle("greyed-path", !input.checked); };
          input.addEventListener("change", updateSamplePath);
          updateSamplePath();
          fields.append(node("h4", "settings-group-heading", "File Features"));
        }
      }
      if (section.id === "library") {
        if (saved.artist_separator_warning) {
          const warning = node("p", "settings-subcopy", saved.artist_separator_warning);
          warning.setAttribute("role", "alert");
          (libraryPreferences ? advancedLibraryFields : fields).append(warning);
        }
        const scanToggle = bindings.find(item => item.path === "scan.scan_mode")?.input;
        const scanDirectory = bindings.find(item => item.path === "scan.scan_library_dir")?.input;
        if (scanToggle && scanDirectory) {
          const scanField = scanDirectory.closest(".setting-field");
          const updateScanPath = () => { scanField.hidden = !scanToggle.checked; scanDirectory.disabled = !scanToggle.checked; scanDirectory.required = false; scanDirectory.placeholder = "Optional"; };
          scanToggle.addEventListener("change", updateScanPath); updateScanPath();
        }
        if (advanced) renderArtistSeparatorImport(libraryPreferences ? advancedLibraryFields : fields, draft, () => renderSection(active, true));
        if (!saved.setup_required) {
          const save = node("button", "operation-button library-primary-action", "Save library settings");
          save.type = "button";
          const saveRow = node("div", "library-settings-actions");
          saveRow.append(save);
          fields.append(saveRow, settingsAction(save, () => saveCurrentSection(section)));
          renderCatalogMaintenance(fields, advanced);
          if (advanced) {
            const {body: preferences} = librarySettingsDetails(fields, "Advanced library preferences");
            preferences.append(advancedLibraryFields);
          }
          const {body: storage} = librarySettingsDetails(fields, "Storage and database details");
          renderStorageSettings(storage, saved.config.storage_root, advanced);
        }
      }
    }
    if (section.repeater) {
      fields.append(node("h4", "settings-group-heading", section.repeater.label));
      const picker = node("label", "settings-provider-picker"); picker.append(node("span", "", "Artwork Provider"));
      const select = node("select");
      for (const name of contract.providers) { const option = node("option", "", name); option.value = name; select.append(option); }
      select.value = sourceProvider; select.addEventListener("change", () => { applySettingsInputs(draft, bindings); sourceProvider = select.value; renderSection(active, true); }); picker.append(select); fields.append(picker);
      const artistSetting = `source_policies.${sourceProvider}.include_in_artist_art_search`;
      const artistCapable = ARTIST_IMAGE_SOURCES.has(sourceProvider);
      if (settingValue(draft, artistSetting) === undefined || !artistCapable)
        setSettingValue(draft, artistSetting, artistCapable && Boolean(settingValue(draft, artistSetting, true)));
      for (const descriptor of section.repeater.fields) {
        const path = section.repeater.path + "." + sourceProvider + "." + descriptor.path;
        const input = settingsInput(fields, descriptor, path, draft, bindings, saved);
        if (descriptor.path === "include_in_artist_art_search" && !artistCapable && input) {
          input.checked = false;
          input.disabled = true;
          input.closest(".setting-field")?.classList.add("disqualified-setting");
          input.closest(".setting-field")?.append(node("strong", "source-disqualified", "Disqualified · Album-Only source"));
        }
        if (descriptor.path === "include_in_artist_art_search") {
          fields.append(node("h4", "settings-group-heading", "Artist Art Results for All Sources"));
          for (const setting of section.fields.filter(item => item.path.startsWith("sources.artist_art_"))) {
            settingsInput(fields, setting, setting.path, draft, bindings, saved);
          }
          fields.append(node("p", "settings-subcopy", "Each Show More button loads another page of its artwork type from the current results."));
          fields.append(node("h4", "settings-group-heading", "Selected Source Range Policy"));
        }
      }
    }
    if (section.id === "sources") {
      const update = node("button", "operation-button full-action", "Update Selected Source Policy"); update.type = "button";
      update.addEventListener("click", () => {
        applySettingsInputs(draft, bindings, false);
        setStatus(`${sourceProvider} source policy updated in the Settings draft · Save Artwork Sources to apply`);
        renderSection(active, true);
      });
      fields.append(update);
      settingsHelp(fields, "What does source policy change?", "Update keeps the selected provider policy in the unsaved Settings draft so you can edit another provider. Save Artwork Sources validates and persists the complete source order and all provider policies. Album-only providers cannot be enabled for Artist Art search. Optional dimensions remain unset until you type a value or use the number arrows; a blank field does not impose a limit.");
    }
  }
  renderSection(active);
}
async function credentialsMenu() {
  const body = dialog("Provider Credentials");
  for (const provider of ["navidrome", "fanarttv", "lastfm", "discogs", "musicbrainz"]) actionButton(provider, () => editCredentials(provider), body);
  actionButton("Back to Settings", openSettings);
}
async function editCredentials(provider) {
  const result = await api("/api/credentials/" + provider), body = dialog(provider + " credentials"), inputs = {};
  body.append(node("p", "", "Blank secret fields retain saved values. Test validates the saved credentials."));
  for (const item of result.fields) { const input = field(body, item.name.replaceAll("_", " "), item.value, item.secret ? "password" : "text"); input.placeholder = item.configured ? "Saved" : "Not configured"; inputs[item.name] = input; }
  actionButton("Save Credentials", async () => { await post("/api/credentials/" + provider, Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]))); setStatus(provider + " credentials saved"); });
  body.append(connectionTestResult(provider, body));
  if (provider==='musicbrainz') actionButton('Authorize MusicBrainz',async()=>{
    const flow=await post('/api/credentials/musicbrainz/authorize');
    const area=dialog('Authorize MusicBrainz');
    area.append(externalLink(node("a", "guide-link", "Open MusicBrainz authorization"), flow.url));
    area.append(node('p','','Approve in MusicBrainz, then paste its authorization code below.'));
    const code=field(area,'Authorization code');
    actionButton('Complete authorization',async()=>{await post('/api/credentials/musicbrainz/complete',{code:code.value,state:flow.state});setStatus('MusicBrainz authorization saved');await editCredentials(provider);});
  });
  actionButton("Back", credentialsMenu);
}
async function chooseMusicBrainz(signal = null, advanced = null, retry = false) {
  // LAUNCH and Retry already own the processing lock.
  if (!signal && !retry && processingBlocked()) return;
  if (compContextActive()) {
    if (state.writePending || state.pendingCompWrite?.jobId) return;
    const decision = activeArtworkDecision();
    if (decision?.jobKind === "comp") {
      if (decision.kind !== "musicbrainz-results")
        await submitQueuedDecision(decision.context?.musicbrainz_back ? "__manual_mb_results__" : "m");
      return;
    }
    const {artist_id, album_id, track_key} = compTargetScope();
    if (!album_id || !track_key) throw new Error("Select a COMP track before opening MusicBrainz");
    await activateCompTrackWork({artistId: artist_id, albumId: album_id, trackKey: track_key});
    return;
  }
  if (!state.album) return;
  if ($("workspaceDialog").open) $("workspaceDialog").close();
  const album = state.album;
  const request = ++state.searchRequest;
  const current = activeArtworkDecision();
  const scanReview = current?.jobKind === "scan" ? current : current?.scanReview;
  const previousCandidates = current?.jobKind === "scan" ? state.candidates : current?.previousCandidates || state.candidates;
  const previousSourceDiagnostics = current?.jobKind === "scan" ? state.sourceDiagnostics : current?.previousSourceDiagnostics || state.sourceDiagnostics;
  setStatus(advanced ? "Searching MusicBrainz Album releases…" : "Checking enabled Album sources…", "busy");
  const response = await postAlbumSearch("/api/musicbrainz", {
    album_id: album.id, artist: album.artist_name, title: album.name,
    ...(advanced ? {advanced} : {}), musicbrainz_retry: retry,
  }, album.id, request, signal, retrySignal => chooseMusicBrainz(retrySignal, advanced, true));
  if (!response || request !== state.searchRequest || state.album?.id !== album.id) return;
  if (scanReview && (activeArtworkDecision() !== current || !processingPromptReady(processingQueueJob()))) return;
  state.albumSearchChoice = null;
  const matches = response.releases || response;
  const showPictures = () => {
    if (request !== state.searchRequest || state.album?.id !== album.id) return;
    state.upscalePreview = null;
    state.renderedPreview = {};
    delete state.fit.album;
    state.compare.clear();
    state.quickCandidateSource = null;
    if (scanReview) {
      state.queuedDecision = {...scanReview, kind: "candidates", alternateRelease: true,
        selected: null, selectedResult: null, hoveredResult: null};
      renderWorkspace();
    } else clearQueuedDecision();
    presentAlbumCandidates(album.id, response);
  };
  if (response.candidates && !matches.length) return showPictures();
  state.queuedDecision = {
    jobId: "", jobKind: "direct-musicbrainz", nonce: "", kind: "musicbrainz-results", scanReview,
    assistedArtwork: response.candidates?.length ? {showPictures, candidates: response.candidates} : null,
    context: {
      album_id: album.id,
      track_artist: album.artist_name,
      track_title: album.name,
      advanced_search: !!advanced,
      identity: {
        status: "valid", message: "MusicBrainz Album release search completed.",
        artist_status: "Album Artist", recording_status: "Album release",
        friendly_artist: advanced?.artist?.trim() || album.artist_name, friendly_title: album.name,
      },
      current_album: {
        title: album.name, artist: album.artist_name, release_id: album.album_mbid || "",
      },
      can_back: true,
    },
    payload: {album_id: album.id}, previousCandidates, previousSourceDiagnostics,
    selected: null,
    options: matches.map(match => ({
      ...match,
      family_id: match.release_group_id || match.id,
      family_title: match.release_group_title || match.title,
      recording_artist: album.artist_name,
      release_artist: match.artist || album.artist_name,
    })),
    selectedResult: null, selectedExisting: null, artistFilter: "", releaseTypeFilter: "",
    existingArtwork: album.cover ? [{
      image: album.cover, title: album.name, artist: album.artist_name, kind: "current-album",
    }] : [],
    authority: {artist: album.artist_name, track: album.name}, diagnostics: [], authoritySaved: null,
  };
  state.workspace = "find";
  state.candidates = [];
  state.sourceDiagnostics = [];
  if (!state.candidateFilterLocked) state.activeSource = "";
  state.compare.clear();
  resetCandidateFilters();
  renderWorkspace(); renderSources(); renderCandidates(); renderReview();
  const familyCount = new Set(matches.map(match => match.release_group_id || match.id).filter(Boolean)).size;
  setProcessingOutcome("MusicBrainz", `Album results ready · ${familyCount} release ${familyCount === 1 ? "family" : "families"} · ${matches.length} editions`, matches.length ? "done" : "error");
}
async function upscaleArtist() {
  const snapshot = artistPreviewSnapshot();
  const request = state.selectionRequest;
  const components = selectedArtistPreviewComponents(snapshot);
  if (!components.length) throw new Error("Choose artist artwork before upscaling");
  const signature = JSON.stringify(snapshot);
  cancelArtworkPreviewRender();
  const generation = previewGeneration;
  setStatus("Preparing upscale preview…", "busy");
  const previews = await Promise.all(components.map(async component => {
    const request = {...component, upscale: true};
    const rendered = state.renderedPreview[request.kind];
    const result = rendered?.renderKey === JSON.stringify(request)
      ? rendered
      : await renderArtistPreview("/api/preview/upscale", request);
    return [request.kind, result];
  }));
  if (generation !== previewGeneration || request !== state.selectionRequest || signature !== JSON.stringify(artistPreviewSnapshot())
      || state.editorMode !== "artist" || state.compReportVisible) return;
  for (const {kind, source} of components) state.artistUpscaleSources[kind] = source;
  for (const [kind, result] of previews) {
    state.renderedPreview[kind] = {...result, source: "Prepared"};
  }
  artistPreviewSignature = JSON.stringify(artistPreviewSnapshot());
  const summary = previews.length === 1 ? previews[0][1] : {
    reason: previews.map(([kind, result]) =>
      kind === "artist" ? "Portrait: " + result.reason : result.reason).join(" · "),
  };
  renderPanes(); renderReview(); setStatus(upscalePreviewStatus(summary), "ready");
}
$("startStaged").addEventListener("click", () => runAction(() => runProcessingCommand(
  "Starting staged Album embedding…", () => queueAction("start", null, null, null, "embed-album"))));
$("resumeArtistReview").addEventListener("click", () => runAction(async () => {
  await pollJobs();
  const job = state.jobs.find(item => item.kind === "scan" && item.state === "waiting" && item.progress?.prompt?.nonce);
  if (job) await reviewJob(job.id);
}));
for (const [id, action] of [["removePaused", "remove-paused"], ["removeErrored", "exit-errors"]]) {
  $(id).addEventListener("click", () => runAction(async () => {
    const ids = removableBatchJobs(state.jobs, action).map(job => job.id);
    if (ids.length) await queueAction(action, null, ids, null, "embed-album");
  }));
}
document.addEventListener("click", event => {
  const button = event.target.closest?.("button");
  if (!button || !document.body.classList.contains("authenticated")) return;
  state.clickedActionControl = button;
  queueMicrotask(() => { if (state.clickedActionControl === button) state.clickedActionControl = null; });
  const actionId = state.activeActionId || state.pendingActionId || newActionId();
  if (!state.activeActionId) {
    state.pendingActionId = actionId;
    queueMicrotask(() => {
      if (state.pendingActionId === actionId) state.pendingActionId = "";
    });
  }
  auditEvent("button-click", button.id || button.className || "button", {
    action_id: actionId,
    details: {label: String(button.textContent || "").trim().slice(0, 120), disabled: !!button.disabled},
  });
}, true);
async function applyLibraryChanges() {
  if (state.libraryApplyPending || activeIndexJob()) return;
  state.libraryApplyPending = true;
  renderApplyLibraryChanges();
  try {
    state.indexStatusRevision = state.statusRevision;
    const job = await post("/api/jobs", {kind: "index", payload: {mode: "incremental"}});
    state.submittedIndexJobId = job.id;
    state.libraryApplyJobId = job.id;
    state.reviewJobId = job.id;
    state.reviewJobState = job.state || "queued";
    await pollJobs();
  } finally {
    state.libraryApplyPending = false;
    renderApplyLibraryChanges();
  }
}
$("applyLibraryChanges").addEventListener("click", () => runAction(applyLibraryChanges));
$("indexStopProcess").addEventListener("click", () => runAction(runIndexControl));
$("closeDialog").addEventListener("click", () => { state.reviewJobId = null; });
$("workspaceDialog").addEventListener("cancel", () => { state.reviewJobId = null; });
$("workspaceDialog").addEventListener("close", () => {
  if (!$("workspaceDialog").open) {
    stagedAlbumReview = null;
    if ($("workspaceDialog").classList.contains("settings-dialog")) applyStatusBarPreferences();
  }
});
$("musicbrainzButton").addEventListener("click", () => {
  if (compContextActive()) return runAction(chooseMusicBrainz);
  if (processingBlocked() || state.editorMode !== "album" || !state.album) return;
  const decision = activeArtworkDecision();
  const owner = state.album.artist_id && state.album.artist_id === state.artist?.id ? state.artist : null;
  openMusicBrainzActions(decision, musicBrainzAuthorityEditor(decision),
    owner?.mbid || "", state.album.artist_name || owner?.name || "");
});
async function changeAlbumBypass(enabled) {
  const album = state.album;
  if (!album || state.editorMode !== "album" || state.writePending) return;
  if (enabled && (state.server?.mode !== "write" || activeArtworkDecision()
      || !window.confirm("Bypass " + album.name + " in automatic Album selection?"))) return;
  const payload = enabled
    ? {album_id: album.id, enabled: true}
    : {album_id: state.album.id, enabled: false};
  const result = await post("/api/bypass", payload);
  if (album !== state.album || result.bypassed !== enabled) return;
  album.status = enabled ? "bypassed" : "unprocessed";
  renderHero(); renderReview();
  setStatus(enabled ? "Album bypassed" : "Album bypass removed");
}
$("clearBypassButton").addEventListener("click", () => runAction(() => changeAlbumBypass(false)));
async function stageAllArtistAlbums() {
  const albumOverview = singleAlbumOverviewActive();
  const request = state.selectionRequest;
  if (!state.artist && !albumOverview) return;
  let staged = 0, existing = 0, failed = 0;
  const albums = (albumOverview ? [state.album] : state.artist.albums)
    .filter(item => albumEmbeddingEligible(item) && item.cover);
  for (const [index, album] of albums.entries()) {
    setStatus(`Staging Album ${index + 1}/${albums.length} · ${album.name}`, "busy");
    try {
      const result = await post("/api/jobs", {kind: "embed-album", payload: {album_id: album.id, image: album.cover}});
      if (result.already_queued) existing++; else staged++;
      setProcessingOutcome(result.already_queued ? "Already queued" : "Staged", album.name, "staged");
    } catch (error) {
      failed++;
      setStatus(`Unable to stage ${album.name} · ${error.message}`, "error");
    }
  }
  await pollJobs();
  if (!albumOverview && request === state.selectionRequest && !failed && (staged || existing)
      && typeof displayProfiles !== "undefined") displayProfiles.showStaged();
  setStatus(`${staged} Albums staged${existing ? ` · ${existing} already queued` : ""}${failed ? ` · ${failed} failed` : ""}`, failed ? "error" : "ready");
}
$("embedAllAlbums").addEventListener("click", () => runAction(() => runProcessingCommand(
  "Staging Artist Albums…", stageAllArtistAlbums)));
function uploadedCompArtwork() {
  return state.compUpload && compContextActive() && state.compUpload.scope === JSON.stringify(compTargetScope())
    ? state.compUpload.candidate : null;
}
function useUploadedArtwork(candidate) {
  // The active Apple component supplies the initial role for a neutral upload.
  const role = typeof artEditor !== "undefined" && artEditor.active() ? artEditor.target() : "artist";
  candidate.kind = state.editorMode === "artist" ? role : "cover";
  state.candidates.unshift(candidate);
  renderCandidates();
  selectCandidate(candidate, candidate.kind === "cover" ? "album" : role);
}
function useReviewUploadedArtwork(candidate) {
  const decision = activeArtworkDecision();
  const comp = compContextActive();
  candidate.kind = "cover";
  candidate.uploaded = true;
  if (decision) {
    if (decision.kind !== "musicbrainz-results")
      (decision.uploadedCandidates ||= []).unshift(candidate);
    // A scan is an independent cover choice, even after a release was selected.
    if (comp) decision.selectedResult = null;
    decision.hoveredResult = null;
    decision.selectedExisting = null;
    decision.hoveredExisting = null;
  } else if (comp) {
    const scope = compTargetScope();
    if (!scope.album_id || !scope.track_key) throw new Error("Select a COMP track before uploading cover art");
    state.compUpload = {scope: JSON.stringify(scope), candidate};
    clearCompDerivedPreview();
    renderPanes();
    renderReview();
    setStatus("Uploaded cover selected · review it before embedding", "ready");
    return;
  }
  state.candidates.unshift(candidate);
  renderCandidates();
  selectArtworkCandidate(candidate, "album");
  if (comp) {
    renderMusicBrainzWorkspace();
    autoCompThumbnail(decision);
  }
}
function readPhoto(file) {
  if (!file || file.size > 25 * 1024 * 1024) throw new Error("Choose an image up to 25 MB");
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(new Error("Photo could not be read. Choose a local JPEG or PNG."));
    reader.readAsDataURL(file);
  });
}
async function uploadImageFile(file, name) {
  const data = (await readPhoto(file)).split(",")[1];
  return post("/api/artwork/upload", {name, data});
}
function chooseArtworkUpload() {
  const scope = () => {
    if (artistArtworkSelection())
      return JSON.stringify([state.selectionRequest, "artist", state.artist?.id,
        typeof artEditor !== "undefined" && artEditor.active() ? artEditor.target() : null]);
    const decision = activeArtworkDecision();
    return JSON.stringify([state.selectionRequest, state.editorMode, state.album?.id,
      state.artist?.id, currentCompSelectionScope(), decision?.jobId, decision?.nonce, decision?.selectedResult]);
  };
  const target = scope();
  // Keep a real file control mounted throughout Safari's asynchronous Photos
  // picker. Start it here in the user's activation, before awaiting anything.
  const input = node("input");
  input.type = "file";
  input.accept = "image/*";
  input.hidden = true;
  input.addEventListener("cancel", () => input.remove(), {once: true});
  document.body.append(input);
  input.addEventListener("change", () => runAction(async () => {
    const file = input.files[0];
    input.remove();
    if (!file) return;
    setStatus("Opening photo…", "busy");
    // Safari can deliver either a compatible JPEG or the original photo.
    // Data URLs respect the existing img-src policy even on WebKit.
    // Leave AVIF and other supported formats to the normal upload decoder.
    const convert = /^image\/hei[cf]/i.test(file.type) ||
      (!file.type && /\.hei[cf]$/i.test(file.name));
    const body = convert ? await artEditor.rasterPng(await readPhoto(file)) : file;
    const candidate = await uploadImageFile(body, file.name);
    if (scope() !== target) {
      setStatus("Artwork upload discarded because the review selection changed", "error");
      return;
    }
    if (artistArtworkSelection()) useUploadedArtwork(candidate);
    else useReviewUploadedArtwork(candidate);
    if (!compContextActive()) setStatus("Uploaded artwork selected · " + candidate.name, "ready");
  }));
  input.click();
}
async function refreshArtistFromNavidrome() {
  const id = state.artist?.id, selection = state.selectionRequest;
  if (!artistArtworkActive() || !id || state.refreshingArtist || state.artistArtSearch) return;
  state.refreshingArtist = id;
  renderCandidateLaunchControl();
  setStatus("Refreshing " + state.artist.name + " from Navidrome…", "busy");
  try {
    const result = await post("/api/artist/navidrome", {id});
    if (state.artist?.id !== id || state.selectionRequest !== selection || !artistArtworkActive()) return;
    ++state.artistMetadataRequest;
    state.artist.name = result.name;
    state.artist.mbid = result.mbid;
    const listed = state.artists.find(row => row.id === id);
    if (listed) listed.name = result.name;
    if (result.biography) state.artistMetadata = {...state.artistMetadata, biography: result.biography, source: "Navidrome"};
    if (result.candidates.length) {
      state.candidates = [...result.candidates, ...state.candidates.filter(item => item.source !== "Navidrome")];
      state.quickCandidateSource = null;
      resetCandidateFilters();
      updateSourceCounts("artist", state.candidates);
    }
    renderArtistSelection(); renderHero(); renderSources(); renderCandidates();
    setStatus(result.name + " refreshed from Navidrome" + (result.candidates.length ? " · portrait available" : ""));
  } finally {
    state.refreshingArtist = null;
    renderCandidateLaunchControl();
  }
}

async function editArtistQuery() {
  const id = state.artist?.id, selection = state.selectionRequest;
  const current = () => artistArtworkActive() && state.artist?.id === id && selection === state.selectionRequest;
  if (!id || !current()) return;
  const info = await api("/api/artist/query?id=" + encodeURIComponent(id));
  if (!current()) return;
  const body = dialog("Edit Artist");
  const panel = node("div", "artist-query");
  body.append(panel);
  panel.append(node("h3", "", info.name));
  const bio = info.biography || state.artistMetadata?.biography;
  if (bio) panel.append(node("p", "artist-query-bio", bio));
  panel.append(node("p", "settings-subcopy", "These fields are for artist searches in SPLINED. Your library and file tags stay unchanged."));
  const name = field(panel, "Artist search name", info.search_name);
  name.maxLength = 300;
  const mbid = field(panel, "MusicBrainz Artist ID", info.search_mbid);
  mbid.placeholder = "Paste an artist ID or MusicBrainz artist link";
  const link = node("a", "artist-query-link", "Open MusicBrainz artist");
  const updateLink = () => {
    const value = mbid.value.trim();
    const match = value.match(/^(?:https?:\/\/(?:www\.)?musicbrainz\.org\/artist\/)?([a-f\d]{8}(?:-[a-f\d]{4}){3}-[a-f\d]{12})\/?(?:[?#].*)?$/i);
    if (match && value.includes("/")) mbid.value = match[1];
    mbid.setCustomValidity(value && !match ? "Use a MusicBrainz artist ID or artist link." : "");
    link.textContent = match ? "Open MusicBrainz artist ↗" : "Find artist on MusicBrainz ↗";
    externalLink(link, "https://musicbrainz.org/" + (match ? "artist/" + match[1] : "search?type=artist&query=" + encodeURIComponent(name.value.trim())));
  };
  name.addEventListener("input", updateLink);
  mbid.addEventListener("input", updateLink);
  updateLink(); panel.append(link);
  const actions = node("div", "artist-query-actions"); panel.append(actions);
  actionButton("Use library values", () => {
    name.value = info.name; mbid.value = info.mbid; updateLink();
  }, actions);
  const save = async search => {
    if (!current() || !mbid.reportValidity()) return;
    if (!name.value.trim()) { name.focus(); return; }
    const reset = name.value.trim() === info.name && mbid.value.trim() === info.mbid;
    const result = await post("/api/artist/query", {id, reset, search_name: name.value, search_mbid: mbid.value});
    if (!current() || !panel.isConnected) return;
    $("workspaceDialog").close();
    setStatus("Artist search saved for " + result.name);
    if (search) await activateCandidateWork();
  };
  actionButton("Save", () => save(false), actions);
  actionButton("Save & Find Images", () => save(true), actions);
}

$("refreshArtist").addEventListener("click", () => runAction(refreshArtistFromNavidrome));
$("editArtist").addEventListener("click", () => runAction(editArtistQuery));
$("uploadArtwork").addEventListener("click", chooseArtworkUpload);
$("adminSetupForm").addEventListener("submit", event => {
  event.preventDefault();
  submitAuthentication("/api/admin/setup", {
    username: $("setupUsername").value,
    password: $("setupPassword").value,
    confirmation: $("setupConfirmation").value,
    token: $("setupToken").value,
  });
});
$("loginForm").addEventListener("submit", event => {
  event.preventDefault();
  submitAuthentication("/api/login", {
    username: $("loginUsername").value,
    password: $("loginPassword").value,
  });
});
$("forgotPasswordButton").addEventListener("click", showPasswordRecovery);
$("cancelPasswordRecovery").addEventListener("click", () => showAuthentication(state.server));
$("passwordRecoveryForm").addEventListener("submit", event => {
  event.preventDefault();
  submitPasswordRecovery({
    username: $("recoveryUsername").value,
    password: $("recoveryPassword").value,
    confirmation: $("recoveryConfirmation").value,
    token: $("recoveryToken").value,
  });
});
window.addEventListener("pageshow", event => { if (event.persisted) reconcileVisibleJobs(); });
setInterval(() => {
  // A slow NAS/database poll can legitimately take longer than this timer.
  // Periodic ticks must never extend the shared poll promise indefinitely:
  // action-triggered callers await that promise before releasing UI locks.
  if (!document.hidden && state.libraryReady && !jobsPolling)
    void pollJobs(false).catch(setErrorStatus);
}, 1500);
initialize().catch(error => { document.body.className = "auth-required"; $("authError").textContent = error.message; });

async function repairFallback() {
  if (!state.album) return;
  const albumId = state.album.id;
  let repaired = 0, failed = 0;
  const failures = [];
  for (const track of state.fallbackTracks.filter(item => item.completed && !item.sharedFront)) {
    if (state.editorMode !== "fallback" || state.album?.id !== albumId) break;
    try {
      const status = await api('/api/fallback/track-status?id=' + encodeURIComponent(albumId) + '&key=' + encodeURIComponent(track.key));
      applyCompTrackStatus(track, status);
      if (status.status === activeCompClassification().actions?.repair_comp?.from && status.repairable) {
        const result = await post('/api/comp/repair', {album_id: albumId, track_key: track.key});
        acceptCompTrackRepair(track, result);
        repaired++;
      }
    } catch (error) {
      failed++;
      track.repairError = error.message;
      failures.push(`${track.file}: ${error.message}`);
    }
    renderHero();
  }
  if (state.editorMode !== "fallback" || state.album?.id !== albumId) return;
  state.fallbackTracks = (await api('/api/fallback/tracks?id=' + encodeURIComponent(albumId))).map(retainVerifiedCompTrack).sort(compareCompTrackFiles);
  await probeFallbackStatuses();
  if (!failed && repaired && state.album?.id === albumId && state.editorMode === 'fallback') displayProfiles.finishCompResults();
  setStatus(`COMP repair complete · ${repaired} green${failed ? ` · ${failed} failed · ${failures.join("; ")}` : ""}`, failed ? "error" : "ready");
}
const quickPreview=applyPreviewEffects;
let previewTimer,previewGeneration=0,previewController=null,artistPreviewSignature="";
let pendingSquareKey = "";
function cancelArtworkPreviewRender() {
  clearTimeout(previewTimer);
  pendingSquareKey = "";
  previewGeneration++;
  previewController?.abort();
  previewController = null;
}
function artistPreviewSnapshot() {
  const portrait=state.selectedPortrait?.image||state.artist?.portrait||"";
  const banner=state.selectedBanner?.image||state.artist?.banner||"";
  const current=!!state.radioCurrent;
  const themed=!current&&state.themedPackaging;
  const component=(kind,source)=>{
    const {fromTheme,...placement}=state.fit[current ? "current" : kind]||{zoom:1,x:0,y:0};
    const fit=placement.crop ? artEditor.outputFit(placement) : placement;
    const themedBanner=kind==="banner" && themed;
    const upscale=Boolean(themedBanner || source && state.artistUpscaleSources[kind]===source);
    return {
      kind,source,upscale,
      adjustments:current ? state.fx.current||{} : state.fx[kind]||{},
      package_adjustments:themed ? state.fx.package||{} : {},
      fit:themedBanner && (fromTheme || !artistFitEdited(fit)) ? {...fit,fill:true} : fit,
    };
  };
  return {portrait,banner,current,artist:state.radioArtist,bannerSelected:state.radioBanner,
    components:[component("artist",portrait),component("banner",banner)]};
}
function selectedArtistPreviewComponents(snapshot) {
  return snapshot.components.filter(({kind, source}) =>
    source && (snapshot.current || (kind === "banner" ? snapshot.bannerSelected : snapshot.artist)));
}
function artistFitEdited(fit) {
  return Number(fit.zoom??1)!==1 || Number(fit.x||0)!==0 || Number(fit.y||0)!==0;
}
function artistComponentEdited(component) {
  const values=[...Object.values(component.adjustments||{}),...Object.values(component.package_adjustments||{})];
  return component.upscale || values.some(value=>Number(value||0)!==0) || artistFitEdited(component.fit||{});
}
function artistPreviewFitKey({source, fit, upscale}) {
  return JSON.stringify([source, fit, upscale]);
}
async function renderArtistPreview(endpoint, component, signal) {
  const {kind, source, ...edits} = component;
  const result = await postPreview(endpoint, componentPayload(kind, source, edits), signal);
  await criticalImage(result.image).decode();
  return {...result, fitKey: artistPreviewFitKey(component), renderKey: JSON.stringify(component)};
}
function restoreArtistPreviewSource(selector,source) {
  const element=document.querySelector(selector);
  if (element&&source&&element.getAttribute("src")!==source) element.src=source;
}
function clearArtistPreviewStyle(selector) {
  const element=document.querySelector(selector);
  if (!element) return;
  element.style.filter="none";element.style.transform="none";
}
applyPreviewEffects=function () {
  if (typeof artEditor !== "undefined" && $("artFit")) artEditor.refreshFit();
  if (activeCompPrepared()) {
    artistPreviewSignature="";
    cancelArtworkPreviewRender();
    for (const element of document.querySelectorAll('#selectedFrame .selected-image,#albumPane img')) {
      element.style.filter='none';element.style.transform='none';
    }
    return;
  }
  // A filter edit keeps the fitted pixels visible until the next render is
  // decoded. A new source or fit still starts from the selected original.
  if (state.editorMode==='artist' && !state.compReportVisible) {
    const snapshot=artistPreviewSnapshot();
    const signature=JSON.stringify(snapshot);
    const selectors={artist:['#artistPane img'],banner:['#bannerPane img']};
    if (snapshot.current || state.radioArtist&&state.radioBanner) {
      selectors.artist.push('#selectedFrame .portrait-art');selectors.banner.push('#selectedFrame .banner-art');
    } else selectors[state.radioBanner?'banner':'artist'].push('#selectedFrame .selected-image');
    if (signature===artistPreviewSignature) {
      // An editor refresh can rebuild the image while the first fitted
      // rendition is still in flight. Keep the live crop on the new node.
      if (typeof artEditor !== "undefined" && artEditor.active()
          && snapshot.components.some(c => c.source && artistComponentEdited(c) && !state.renderedPreview[c.kind]))
        quickPreview();
      for (const component of snapshot.components) {
        if (!artistComponentEdited(component) || state.renderedPreview[component.kind])
          for (const selector of selectors[component.kind]) clearArtistPreviewStyle(selector);
      }
      return;
    }
    cancelArtworkPreviewRender();
    const generation=previewGeneration;
    artistPreviewSignature=signature;
    const edited=snapshot.components.filter(component=>component.source&&artistComponentEdited(component));
    for (const component of snapshot.components) {
      if (edited.includes(component)
          && state.renderedPreview[component.kind]?.fitKey===artistPreviewFitKey(component)) continue;
      state.renderedPreview[component.kind]=null;
      for (const selector of selectors[component.kind]) restoreArtistPreviewSource(selector,component.source);
    }
    quickPreview();
    for (const {kind} of edited) {
      if (state.renderedPreview[kind])
        for (const selector of selectors[kind]) clearArtistPreviewStyle(selector);
    }
    const dirty=edited.filter(component=>state.renderedPreview[component.kind]?.renderKey!==JSON.stringify(component));
    if (!dirty.length || !state.server?.authenticated) return;
    previewTimer=setTimeout(async()=>{
      const controller=new AbortController();previewController=controller;
      try {
        const rendered=await Promise.all(dirty.map(async component=>[
          component.kind,
          await renderArtistPreview('/api/preview/render',component,controller.signal),
        ]));
        if (generation!==previewGeneration || signature!==artistPreviewSignature) return;
        for (const [kind,result] of rendered) state.renderedPreview[kind]=result;
        renderPanes();renderReview();
        for (const component of snapshot.components) {
          if (state.renderedPreview[component.kind])
            for (const selector of selectors[component.kind]) clearArtistPreviewStyle(selector);
        }
      } catch(error) {
        if (error?.name!=='AbortError' && generation===previewGeneration) {
          artistPreviewSignature="";
          setErrorStatus(error);
        }
      } finally {
        if (previewController===controller) previewController=null;
      }
    },220);
    return;
  }
  artistPreviewSignature = "";
  const payload = squarePreviewPayload();
  if (!payload || !state.server?.authenticated ||
      !document.querySelector("#selectedFrame .selected-image,#albumPane img")) {
    cancelArtworkPreviewRender();
    const target = activeFxTarget();
    if (!payload && (target === "comp" || target === "album") && state.renderedPreview[target]
        && editableArtworkSource() && !artEditor.squareEdited(target)) {
      state.renderedPreview[target] = null;
      showSquarePreview({image:currentAlbumAnimation()?.image || editableArtworkSource()});
      return;
    }
    quickPreview();
    return;
  }
  const key = squareRenderKey(payload);
  const target = payload.kind === "cover" ? "album" : "comp";
  const ready = [state.renderedPreview[target], state.upscalePreview].find(result => result?.renderKey === key);
  if (ready) {
    if (pendingSquareKey || previewController) cancelArtworkPreviewRender();
    showSquarePreview(ready);
    return;
  }
  // CSS feedback applies only to original pixels. Applying it to the last
  // server render would double the filter and displacement until it settles.
  const displayed = $("selectedFrame").querySelector(".selected-image")?.getAttribute("src");
  if (displayed === imageSource(payload.image, target === "comp")) quickPreview();
  // Rebuilding the editor must neither re-arm the timer nor duplicate an
  // in-flight conversion. A new owner or edit invalidates the old response.
  if (pendingSquareKey === key) return;
  cancelArtworkPreviewRender();
  pendingSquareKey = key;
  const generation = previewGeneration;
  previewTimer = setTimeout(async () => {
    const controller = new AbortController();
    previewController = controller;
    const current = () => generation === previewGeneration && !activeCompPrepared()
      && squareRenderKey(squarePreviewPayload()) === key;
    try {
      if (payload.fit) await artEditor.fitCover(payload);
      if (!current()) return;
      const result = await postPreview("/api/preview/render", payload, controller.signal);
      if (!current()) return;
      await criticalImage(imageSource(result.image, target === "comp")).decode();
      if (!current()) return;
      state.renderedPreview[target] = {...result, renderKey: key};
      showSquarePreview(result);
    } catch (error) {
      if (error.name !== "AbortError" && current()) setErrorStatus(error);
    } finally {
      if (previewController === controller) {
        previewController = null;
        pendingSquareKey = "";
      }
    }
  }, 220);
};

function showSquarePreview(result) {
  const url = imageSource(result.image, compContextActive());
  for (const image of document.querySelectorAll("#selectedFrame .selected-image,#albumPane img")) {
    if (image.getAttribute("src") !== url) image.src = url;
    image.style.filter = "none";
    image.style.transform = "none";
  }
}

function squareRenderKey(payload) {
  if (!payload) return "";
  const decision = activeArtworkDecision();
  return JSON.stringify([state.selectionRequest, state.album?.id, currentCompSelectionScope(),
    decision?.jobId, decision?.nonce, payload.kind, payload.image, payload.fit, payload.adjustments,
    payload.package_adjustments, payload.upscale]);
}

function squarePreviewPayload() {
  const decision = activeArtworkDecision();
  const upscale = !!state.upscalePreview;
  const comp = source => source && componentPayload("comp", source, {upscale});
  if (decision?.jobKind === "comp") {
    const source = editableArtworkSource();
    if (decision.kind === "musicbrainz-results" && $("artFit") && source && artEditor.squareEdited("comp"))
      return comp(source);
    // The selected MusicBrainz release or existing cover owns its preview.
    if (musicBrainzPreviewOption(decision) || musicBrainzExistingCandidate(decision)) return null;
    if (decision.selected) return comp(decision.selected.image);
  }
  if (!decision?.jobKind && (state.editorMode === "fallback" && state.fallbackPreviewMode ||
      state.editorMode === "artist" && state.compReportVisible && state.compPreviewMode || uploadedCompArtwork())) {
    // The read endpoint already returned the embedded original. Only render edits.
    if (!artEditor.squareEdited("comp")) return null;
    return comp(editableArtworkSource());
  }
  if (state.editorMode === "album") {
    const source = editableArtworkSource();
    if (!decision && !state.selectedCover && source === state.album?.cover &&
        !state.themedPackaging && !artEditor.squareEdited("album")) return null;
    return source && componentPayload("cover", source, {upscale});
  }
  return null;
}
