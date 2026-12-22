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
  const activity = control && label !== "STOP PROCESS" ? {label: label || "Working…", control} : null;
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
const processingControls = "#searchButton, #writeButton, #upscaleButton, #embedBatchButton, #embedAllAlbums, "
  + "#musicbrainzButton, #clearBypassButton, #startStaged, #removeAllStaged, #compReportButton, "
  + "#fallbackReport :is(.fallback-launch,.fallback-repair,.fallback-save,.fallback-swap,.fallback-track), "
  + ":is(#musicbrainzReview,#compDecisionTools) button, .fallback-library-track, [data-processing-control]";
let processingCommand = "";
let processingOutcome = null;
let albumSearchActivity = null;
function currentAlbumSearch() {
  return albumSearchActivity && albumSearchActivity.request === state.searchRequest
    && albumSearchActivity.albumId === state.album?.id;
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
  return !!(processingCommand || state.writePending || state.queuedDecisionPending
    || state.launchActive || state.launchStopping || state.compBusy
    || (job && !processingPromptReady(job)));
}

function processingControlBlocked(control, blocked) {
  if (control.id === "searchButton" && (artistArtworkActive() || findingAlbumArt())) return false;
  if (["writeButton", "upscaleButton"].includes(control.id) && artistArtworkSelection()) return false;
  if (control.textContent === "STOP PROCESS") return false;
  // Opening a report row can automatically launch another COMP track.
  // Saved-art preview is still available while the worker is awaiting input.
  if (control.matches(".fallback-track, .fallback-library-track")) {
    const preview = !control.classList.contains("fallback-library-track")
      && (state.editorMode === "fallback" ? state.fallbackPreviewMode : state.compPreviewMode);
    return blocked || (!preview && !!processingQueueJob());
  }
  return blocked;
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
  if (job.kind === "scan") return ["Review finished", `${job.result?.total ?? 0} Albums in the batch`, "idle"];
  const result = job.result || {};
  if (result.unresolved || result.failed) return ["COMP needs review",
    [album, result.unresolved ? `${result.unresolved} unresolved` : "", result.failed ? `${result.failed} failed` : ""].filter(Boolean).join(" · "), "error"];
  return ["COMP finished", album || "Track processing finished", "idle"];
}

function setProcessingOutcome(label, detail, tone = "idle") {
  processingOutcome = [label, detail, tone];
  renderProcessingStatus();
}

function renderProcessingStatus() {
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
  const albumRetry = directAlbumSearch && albumSearchActivity.message;
  const next = activity ? ["In process", activity, "busy"]
    : ready ? ["Your turn", [prompt.context?.track_title || prompt.context?.album, prompt.label].filter(Boolean).join(" · "), "choice"]
    : unopened ? ["Review waiting", [subject, prompt.context?.track_title || prompt.context?.album].filter(Boolean).join(" · "), "choice"]
    : job?.state === "waiting" ? ["In process", job.decision ? "Applying the current decision…" : "Loading the current review…", "busy"]
    : job?.state === "running" ? ["In process", [job.kind === "embed-album" ? job.payload?.name : "", progress.message || subject].filter(Boolean).join(" · "), "busy"]
    : job ? ["Queued", [subject, job.payload?.name].filter(Boolean).join(" · "), "busy"]
    : albumRetry ? ["In process", [albumRetry, state.album.name].filter(Boolean).join(" · "), "busy"]
    : processingBlocked(job) || indexJob || state.statusType === "busy" ? ["In process", $("statusText").textContent, "busy"]
    : workspaceAction ? ["In process", workspaceAction.label, "busy"]
    : pausedEmbeds ? ["Paused", `${pausedEmbeds} Album job(s) · Resume in Album Track Embedding`, "staged"]
    : staged ? ["Ready to embed", "Start Staged in Album Track Embedding", "staged"]
    : ["Ready", "No active work", "idle"];
  const [lastLabel, lastDetail, tone] = processingOutcome || ["Last result", "No processing results yet", "idle"];
  const counts = [count, staged ? `${staged} staged` : ""].filter(Boolean).join(" · ");
  const parts = [[phase, next[0]], [$("processingDetail"), next[1]], [$("processingCount"), counts],
    [$("processingOutcomeLabel"), lastLabel], [$("processingOutcome"), lastDetail]];
  for (const [element, value] of parts) {
    if (element.textContent !== value) { element.textContent = value; element.title = value; }
  }
  const working = next[2] === "busy";
  const workspaceText = $("statusText").textContent;
  const dialogResult = $("dialogBody")?.querySelector(".operation-result-title")?.textContent;
  const showOutcome = processingOutcome && (job || processingCommand) && state.statusType !== "error";
  for (const id of ["status", "dialogActivity", "settingsStatusPreview"]) {
    const bar = $(id);
    if (!bar) continue;
    const notice = id === "dialogActivity" && dialogResult === workspaceText ? "" : workspaceText;
    bar.dataset.tone = next[2];
    bar.dataset.notice = state.statusType || "ready";
    bar.dataset.outcome = tone;
    bar.dataset.working = String(working);
    bar.dataset.summary = showOutcome || !notice ? "outcome" : "workspace";
    if (id !== "status") {
      const text = [[next[0], next[1], counts].filter(Boolean).join(" · "), notice, [lastLabel, lastDetail].join(" · ")];
      for (const [index, value] of text.entries()) {
        const line = bar.children[index];
        if (line.textContent !== value) { line.textContent = value; line.title = value; }
      }
    }
  }
  const blocked = processingBlocked(job);
  document.querySelectorAll(processingControls).forEach(control => {
    if (processingControlBlocked(control, blocked)) control.setAttribute("aria-disabled", "true");
    else control.removeAttribute("aria-disabled");
  });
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
  $("settingsFullscreen").hidden = kind !== "settings";
  if (kind !== "settings" || !$("workspaceDialog").open) setSettingsFullscreen(false);
  if (!$("workspaceDialog").open) $("workspaceDialog").showModal();
  return $("dialogBody");
}
function setSettingsFullscreen(expanded) {
  $("workspaceDialog").classList.toggle("settings-fullscreen", expanded);
  const button = $("settingsFullscreen");
  button.setAttribute("aria-pressed", String(expanded));
  button.textContent = expanded ? "Exit Full Screen" : "Full Screen";
}
async function sessionStatus() {
  const status = await api("/api/status"); state.csrf = status.csrf; state.server = status;
  state.mediaStatePolicy = status.media_state_policy || null;
  state.compReportPolicy = status.comp_report_policy || null;
  applyMediaStatePolicyPalette();
  applyDatabaseMonitor(status.database_monitor);
  scheduleSharedClassificationPoll();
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
let sharedClassificationTimer = null;
let sharedClassificationPolling = false;
function scheduleSharedClassificationPoll() {
  const enabled = state.server?.authenticated && state.server?.media_classification?.sharing_enabled;
  if (!enabled && sharedClassificationTimer !== null) {
    window.clearInterval(sharedClassificationTimer);
    sharedClassificationTimer = null;
  }
  if (!enabled || sharedClassificationTimer !== null) return;
  sharedClassificationTimer = window.setInterval(async () => {
    if (sharedClassificationPolling) return;
    sharedClassificationPolling = true;
    try {
      const status = await api("/api/settings/media-classification");
      if (state.server?.media_classification?.sharing_enabled) applyPolledStatus(status);
    } catch (_error) {
      // Keep rendering the last validated preferences while the server is unavailable.
    } finally {
      sharedClassificationPolling = false;
    }
  }, 5000);
}
function applyPolledStatus(status) {
  const revision = state.server?.media_classification_revision;
  const incoming = status.media_classification_revision;
  if (revision != null && ((incoming != null && incoming < revision)
      || (incoming == null && status.media_classification?.sharing_enabled))) {
    const {media_classification, media_classification_revision, ...other} = status;
    state.server = {...state.server, ...other};
    return;
  }
  state.server = {...(state.server || {}), ...status};
  scheduleSharedClassificationPoll();
  if (status.media_classification_revision != null && revision !== status.media_classification_revision) {
    renderAll();
    $("dialogBody")?.querySelector(".settings-workspace")?.dispatchEvent(
      new CustomEvent("shared-classification-changed", {detail: status})
    );
  }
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
    runAction(() => pollJobs(false));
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
async function showWindowsLibraryChanges(savedOnly = false) {
  const request = ++libraryReviewRequest;
  const title = "Library reviews";
  const body = dialog(title);
  const actions = node("div", "library-settings-actions");
  const status = node("p", "settings-subcopy", "Loading library reviews…");
  status.setAttribute("role", "status");
  for (const [name, saved] of [["Needs attention", false], ["Saved for later", true]]) {
    const button = actionButton(name, () => showWindowsLibraryChanges(saved), actions);
    button.setAttribute("aria-pressed", String(saved === savedOnly));
  }
  body.append(actions, status);
  const reviews = (await api("/api/reconciliation/library-review")).filter(item => !!item.review.saved === savedOnly);
  if (request !== libraryReviewRequest || !$("workspaceDialog").open || $("dialogTitle").textContent !== title) return;
  status.textContent = !reviews.length ? (savedOnly ? "No reviews saved for later." : "No removals need attention.") : "";
  for (const item of reviews) {
    const row = node("section", "operation-box");
    row.append(node("p", "", item.album_name), node("p", "", item.path));
    if (item.review.reason) row.append(node("p", "", item.review.reason));
    const act = async action => {
      if (action === "remove" && !window.confirm(`Remove ${item.album_name} from the WebGUI catalog? Its history will be retained. SQLite and music files are left in place.`)) return;
      await post("/api/reconciliation/library-review", {action, album_key: item.album_key, revision: item.review.revision});
      if (action === "remove") {
        await refreshLibraryAfterReconciliation();
      }
      await checkLibraryChanges();
      if (request === libraryReviewRequest && $("workspaceDialog").open && $("dialogTitle").textContent === title) {
        await showWindowsLibraryChanges(savedOnly);
      }
    };
    if (item.review.can_remove) actionButton("Remove", () => act("remove"), row);
    actionButton(savedOnly ? "Resume Review" : "Save for Later", () => act(savedOnly ? "resume" : "save"), row);
    if (!savedOnly) actionButton("Cancel", () => $("workspaceDialog").close(), row);
    body.append(row);
  }
}

async function refreshLibraryAfterReconciliation(options) {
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
  const decision = activeArtworkDecision();
  const uploaded = decision?.selected?.uploaded ? decision.selected : uploadedCompArtwork();
  if (uploaded?.image) return uploaded.image;
  const musicBrainz = musicBrainzPreviewOption(decision);
  const existing = musicBrainzExistingPreview(decision);
  return decision?.jobKind === "comp" && musicBrainzArtworkSource(musicBrainz)
    ? musicBrainzArtworkSource(musicBrainz)
    : decision?.jobKind === "comp" && existing?.image
      ? existing.image
    : decision?.jobKind === "comp" && decision.selected
      ? decision.selected.image
    : state.editorMode === "fallback" ? (state.fallbackPreviewMode ? state.fallbackTrack?.image : "")
    : state.compPreviewMode ? state.compTrack?.image : "";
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
async function prepareCompThumbnail({announce = true} = {}) {
  if (!compContextActive()) throw new Error("Choose a COMP track first");
  const source = compCandidateSource(), scope = compTargetScope();
  if (!source || !scope.album_id || !scope.track_key) throw new Error("Choose COMP artwork and a track before preparing its thumbnail");
  const owner = compThumbnailOwner();
  const endpoint = scope.artist_id ? "/api/artist/comp-thumbnail-preview" : "/api/comp/thumbnail-preview";
  if (announce) setStatus("Preparing configured COMP thumbnail…", "busy");
  const payload = componentPayload("comp", source, {...scope, upscale: !!state.upscalePreview});
  if (payload.fit) await artEditor.fitCover(payload);
  if (owner !== compThumbnailOwner()) return null;
  const result = await post(endpoint, payload);
  if (owner !== compThumbnailOwner() || state.pendingCompWrite) return null;
  if (!result?.image || !result.width || !result.height) throw new Error("COMP thumbnail preview unavailable");
  state.compThumbnailPreview = {...result, owner};
  state.pendingCompWrite = null;
  renderPanes(); renderReview();
  if (announce) setStatus(`Embedded Thumb Ready · ${result.width} × ${result.height} · no audio written`, "ready");
  return state.compThumbnailPreview;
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
  setStatus("Cover written · " + state.album.name);
  return "album";
}
async function writeArtwork() {
  if (!artistArtworkSelection() && state.pendingCompWrite?.jobId) return;
  const decision = activeArtworkDecision();
  if (decision) {
    // An alternate release's candidates have no numeric index in the waiting
    // worker's original list. Write the chosen image once, then advance it.
    if (decision.jobKind === "scan" && decision.alternateRelease) {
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
      const release = !decision.selected.replaceCompTrack
        && decision.kind === "musicbrainz-results" && Number.isInteger(decision.selectedResult);
      const value = JSON.stringify({
        action: release ? "webgui-embed-release" : "webgui-embed-upload",
        ...(release ? {number: decision.selectedResult + 1} : {}),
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
        action: "webgui-embed-existing", number: decision.selectedExisting + 1,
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
    refreshCompLibraryStatus(); renderHero(); renderReview();
    await refreshQueuedAlbumAfterSave();
    state.upscalePreview = null; state.renderedPreview.comp = null; state.fx.comp = {};
    if (state.fit) delete state.fit.comp;
    state.compThumbnailPreview = null; state.pendingCompWrite = null;
    if (typeof renderPanes === "function") renderPanes();
    if (typeof renderReview === "function") renderReview();
    const finished = result.completed && typeof displayProfiles !== "undefined" && displayProfiles.finishCompResults(selectedScope);
    setStatus(result.completed
      ? `Embedded COMP track · ${result.file} · ${result.width} × ${result.height}` + (finished ? " · COMP Report complete" : "")
      : `Artwork embedded and verified · ${result.file} · authoritative IDs remain unresolved, so this track stays blue`, "ready");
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
    if (state.artist?.albums) {
      state.artist.albums = state.artist.albums.map(album =>
        album.id === state.album.id ? {...album, ...state.album} : album);
      if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
      refreshLibraryArtistRow(state.artist.id);
    }
    clearAlbumSearchSession(false);
    state.candidates = state.album.candidates || []; resetCandidateFilters();
    renderHero(); renderCandidates(); renderReview(); setStatus("Cover written · " + state.album.name); return "album";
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
async function writeArtworkOnce() {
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
    // Re-evaluate SAVE COMP without requiring a Preview saved toggle.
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
    || !(albumEmbeddingEligible(state.album) || appliedAlbumChoice()) || !editableArtworkSource();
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
  // Saved-art preview mode suppresses automatic MusicBrainz processing, but
  // the displayed track artwork remains an editable COMP source.  This keeps
  // Upscale Preview and EMBED Comp available for reprocessing an existing or
  // overridden track while the album-wide launch control stays disabled.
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
  if (compContext && (state.writePending || compWritePending)) $("upscaleButton").disabled = true;
  $("writeNotice").hidden = true;
};
async function postAlbumSearch(path, payload, id, request, signal) {
  const searchId = newActionId();
  const activity = {request, albumId: id, message: ""};
  albumSearchActivity = activity;
  renderCandidateLaunchControl();
  const poll = new AbortController();
  const pollProgress = async () => {
    if (poll.signal.aborted || request !== state.searchRequest || state.album?.id !== id) return;
    try {
      const {message} = await api("/api/search/album/progress?search_id=" + encodeURIComponent(searchId), {signal: poll.signal});
      if (poll.signal.aborted || albumSearchActivity !== activity) return;
      activity.message = message || "";
      renderProcessingStatus();
      if (message !== "") timer = setTimeout(pollProgress, 1000);
    } catch (error) {
      if (!poll.signal.aborted) auditEvent("album-search-progress", "unavailable", {severity: "warning", error: error.message});
    }
  };
  let timer = setTimeout(pollProgress, 1000);
  try {
    return await post(path, {...payload, search_id: searchId}, {signal});
  } finally {
    clearTimeout(timer);
    poll.abort();
    if (albumSearchActivity === activity) {
      albumSearchActivity = null;
      renderCandidateLaunchControl();
      renderProcessingStatus();
    }
  }
}
async function searchAlbum(releaseId = null, signal = null, review = null) {
  if (!state.album) return;
  const id = state.album.id, request = ++state.searchRequest;
  clearAlbumSearchSession(false);
  state.sourceDiagnostics = []; state.quickCandidateSource = null;
  setStatus("Searching configured artwork sources…", "busy");
  const result = await postAlbumSearch("/api/search/album", {id, release_id: releaseId}, id, request, signal);
  if (request !== state.searchRequest || state.album?.id !== id) return;
  if (review) {
    if (state.queuedDecision !== review || (review.scanReview && !processingPromptReady(processingQueueJob()))) return;
    if (!result.candidates.length) {
      setStatus(["No artwork found for this release · select another Album", ...(result.warnings || [])].join(" · "), "error");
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
  state.albumSearchActive = true; state.albumSearchAlbumId = id;
  state.albumSearchCandidates = [...(state.album.candidates || []), ...result.candidates];
  state.candidates = state.albumSearchCandidates; state.sourceDiagnostics = result.warnings || []; resetCandidateFilters();
  updateSourceCounts("cover", state.candidates);
  renderSources(); renderCandidates(); renderReview();
  const warnings = result.warnings || [];
  const filtered = review && !$("candidateGrid").querySelector(".candidate-card");
  setStatus((review ? "MusicBrainz Album selected · " : "") + result.candidates.length +
    " online candidates" + (filtered ? " · Check Candidate Filter" : "") +
    (warnings.length ? " · " + warnings.join("; ") : ""));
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
async function launchArtist(signal = null) {
  if (state.pendingArtistSelection && state.pendingArtistSelection.request === state.selectionRequest) {
    setStatus("Loading the selected Artist's Albums…", "busy");
    return;
  }
  if (!state.artist) {
    setStatus("Select an Artist to launch Album review");
    return;
  }
  const ids = selectedArtistBatchAlbumIds();
  if (!ids.length) {
    setStatus("No selected Albums need review");
    return;
  }
  setStatus(`Opening Album review · ${ids.length} selected`, "busy");
  const result = await post("/api/jobs", {kind: "scan", payload: {artist_id: state.artist.id, album_ids: ids}});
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
async function enqueueComp(albumId, keys, artistId = "", signal = null) {
  const payload = {album_id: albumId, track_keys: [...keys]};
  if (artistId) payload.artist_id = artistId;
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
function compTrackIsReprocessable(track) {
  return !compReportTrackIsSwapped(track) && (["blue", "purple", "green"].includes(track?.status)
    || compReportTrackIsOverridden(track));
}
function compBulkLaunchTargets(tracks) {
  const eligible = tracks.filter(compTrackIsReprocessable);
  const pending = eligible.filter(track => ["blue", "purple"].includes(track?.status));
  if (!pending.length) return eligible;
  // A normal batch advances unfinished tracks first. Opposing-client
  // overrides remain actionable in the same pass, while ordinary green
  // tracks are included only when the report is otherwise complete and the
  // owner explicitly launches it again for reprocessing.
  return eligible.filter(track => ["blue", "purple"].includes(track?.status)
    || compReportTrackIsOverridden(track));
}
function fallbackCompLaunchTargets(trackKey = "") {
  if (trackKey) {
    const selected = state.fallbackTracks.find(track => track.key === trackKey);
    return selected && ["blue", "purple", "green"].includes(selected.status) ? [selected] : [];
  }
  return state.fallbackTrackSelection
    ? state.fallbackTracks.filter(track => state.fallbackTrackSelection.has(track.key) && compTrackIsReprocessable(track))
    : compBulkLaunchTargets(state.fallbackTracks);
}
function artistCompLaunchGroups(target = null) {
  if (target?.albumId && target?.trackKey) {
    const group = state.compGroups.find(item => item.id === target.albumId);
    const selected = group?.tracks.find(track => track.key === target.trackKey);
    if (selected && ["blue", "purple", "green"].includes(selected.status))
      return [{id: group.id, keys: [selected.key]}];
    return [];
  }
  const allTracks = state.compGroups.flatMap(group => group.tracks || []);
  const selected = new Set(compBulkLaunchTargets(allTracks));
  return state.compGroups.map(group => ({
    id: group.id,
    keys: (group.tracks || []).filter(track => selected.has(track)).map(track => track.key),
  })).filter(group => group.keys.length);
}
async function launchFallback(signal = null, trackKey = "") {
  if (!state.album) { setStatus("Select a COMP Album to review"); return; }
  if (state.server?.mode === "read") { setStatus("COMP review requires Write mode"); return; }
  const targets = fallbackCompLaunchTargets(trackKey);
  if (!targets.length) { setStatus("Select a blue, purple, or green COMP track to review"); return; }
  state.fallbackPreviewMode = false;
  await enqueueComp(state.album.id, targets.map(track => track.key), "", signal);
};
async function launchArtistComp(signal = null, target = null) {
  if (!state.artist || !state.compReportVisible) throw new Error("Open this Artist's COMP Report before launching work");
  if (state.server?.mode === "read") { setStatus("COMP review requires Write mode"); return; }
  const artistId = state.artist.id;
  const groups = artistCompLaunchGroups(target);
  if (!groups.length) { setStatus("Select a blue, purple, or green COMP track to review"); return; }
  state.compPreviewMode = false;
  const trackCount = groups.reduce((total, group) => total + group.keys.length, 0);
  setStatus(`Opening Artist COMP review · ${groups.length} album${groups.length === 1 ? "" : "s"} · ${trackCount} track${trackCount === 1 ? "" : "s"}`, "busy");
  if (signal?.aborted) throw new DOMException("Processing stopped", "AbortError");
  const result = target
    ? await post(
      "/api/jobs",
      {kind: "comp", payload: {artist_id: artistId, album_id: groups[0].id, track_keys: groups[0].keys}},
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
  state.stopGeneration = (state.stopGeneration || 0) + 1;
  const request = state.selectionRequest;
  const batch = typeof displayProfiles !== "undefined" && state.jobs.some(displayProfiles.ownsBatch);
  state.queuedDecision?.search?.abort();
  state.launchStopping = true;
  renderCandidateLaunchControl();
  setStatus("Stopping active processing…", "busy");
  ++state.searchRequest;
  state.launchAbort?.abort();
  // A report-row click may still be awaiting cancellation of the previously
  // selected track. Invalidate that pending selection before it can enqueue a
  // replacement COMP job after this STOP has already drained the queue.
  ++state.fallbackTrackRequest;
  ++state.compTrackRequest;
  const jobs = activeLaunchJobs().filter(job => !related || related(job));
  // Cancel by work type as well as by the browser's last-seen IDs. A newly
  // queued Artist COMP album can exist server-side before the next job poll;
  // cancelling only the stale browser snapshot lets that album resume under a
  // later single-track launch. The scoped cancel is the same queue authority
  // used by Windows and guarantees that STOP PROCESS really stops the run.
  const ids = new Set(jobs.map(job => job.id));
  if (state.queuedDecision?.jobId) ids.add(state.queuedDecision.jobId);
  const cancels = related ? [] : [
    post("/api/jobs/action", {action: "cancel", kind: "scan"}),
    post("/api/jobs/action", {action: "cancel", kind: "comp"}),
  ];
  const outcomes = await Promise.allSettled([...cancels,
    ...[...ids].map(id => post("/api/jobs/action", {action: "cancel", id})),
  ]);
  if (state.queuedDecision?.jobKind === "direct-musicbrainz") clearQueuedDecision();
  else if (["scan", "comp"].includes(state.queuedDecision?.jobKind)) state.queuedDecision = null;
  if (jobs.some(job => job.id === state.reviewJobId)) { state.reviewJobId = null; state.reviewJobState = ""; }
  state.launchActive = false; state.launchStopping = false; state.launchAbort = null;
  state.pendingMusicBrainzExisting = null;
  // Do not depend on the periodic poll here: it may already be in flight and
  // its re-entry guard would leave the just-cancelled jobs looking active.
  // Read the queue back immediately so the same button returns to LAUNCH.
  const latestJobs = await api("/api/jobs").catch(() => null);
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
  await refreshOpenCompReportAfterCoordination();
  renderCandidates(); renderHero(); renderWorkspace(); renderReview();
  setProcessingOutcome("Stopped", "Album or COMP processing stopped");
  setStatus("Processing stopped");
}
async function activateCandidateWork() {
  if (artistArtworkActive()) {
    if (state.artistArtSearch) {
      ++state.searchRequest;
      state.artistArtSearch.abort();
      state.artistArtSearch = null;
      renderCandidateLaunchControl();
      setStatus("Processing stopped");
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
    await launchCandidateWork(controller.signal);
  } catch (error) {
    if (error?.name !== "AbortError") throw error;
  } finally {
    if (state.launchAbort === controller) {
      state.launchActive = false; state.launchStopping = false; state.launchAbort = null;
      renderCandidateLaunchControl();
    }
  }
}
async function activateCompTrackWork(target) {
  if (state.launchStopping) return;
  const identity = compLaunchIdentity(target.artistId, target.albumId, target.trackKey);
  if (state.launchActive) {
    setStatus(state.activeCompLaunch === identity
      ? "This COMP track is already processing"
      : "COMP processing is active · finish it or press STOP PROCESS before starting another track", "busy");
    renderCandidateLaunchControl();
    return;
  }
  const controller = new AbortController();
  state.launchActive = true; state.launchStopping = false; state.launchAbort = controller; state.activeCompLaunch = identity;
  renderCandidateLaunchControl(); renderHero();
  try {
    if (target.artistId) await launchArtistComp(controller.signal, {albumId: target.albumId, trackKey: target.trackKey});
    else await launchFallback(controller.signal, target.trackKey);
  } catch (error) {
    if (error?.name !== "AbortError") throw error;
  } finally {
    if (state.launchAbort === controller) {
      state.launchActive = false; state.launchStopping = false; state.launchAbort = null; state.activeCompLaunch = "";
      renderCandidateLaunchControl(); renderHero();
    }
  }
}
async function stageAlbumOnce() {
  if (state.writePending || state.queuedDecisionPending) return;
  state.writePending = true;
  renderReview();
  renderCandidateLaunchControl();
  let stagedRequest;
  try { stagedRequest = await stageAlbum(); }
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
async function stageAlbum() {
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
  const choice = appliedAlbumChoice();
  if (payload.fit) await artEditor.fitCover(payload);
  if (choice) {
    if (!selectionIsCurrent() || appliedAlbumChoice()?.token !== choice.token)
      throw new Error("The Apply IDs selection changed. Review the Album before staging.");
    payload.album_choice = choice;
  }
  const result = await post("/api/jobs", {kind: "embed-album", payload});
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
  const followUpErrors = [];
  if (!result.already_queued) {
    refreshRequest = ++state.selectionRequest;
    ++state.searchRequest;
    clearAlbumSearchSession(false);
    state.candidates = []; state.selectedCover = null; state.upscalePreview = null;
    state.renderedPreview = {}; state.compare.clear(); state.reviewCleared = true;
    const withoutOldCover = album => album?.id === albumId
      ? {...album, cover: null, cover_meta: null, candidates: []} : album;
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
  // Only a successful standalone stage ends this editor. The scan prompt
  // above advances its own batch and never routes through this return.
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
      state.compReportSwap = null;
    ++state.compReportRequest; ++state.compStatusRequest; ++state.compTrackRequest;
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
  state.artist = artist; state.artistMetadata = null; state.album = album; state.compAlbums = compAlbums;
  state.editorMode = fallback ? "fallback" : "album"; state.workspace = "find";
  state.fallbackTracks = tracks.map(retainVerifiedCompTrack).sort(compareCompTrackFiles); state.fallbackTrack = null; state.upscalePreview = null;
  state.compReportSwap = null;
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
  renderLibrary(); renderHero(); renderSources(); renderCandidates(); renderWorkspace();
  loadArtistMetadata(artist?.id || album.artist_id);
  if (fallback && promptTrackKey && tracks.some(track => track.key === promptTrackKey))
    await selectFallbackTrack(promptTrackKey, false, false);
}
async function submitQueuedDecision(value, {embeddingComp = false, stagedAlbum = ""} = {}) {
  if (state.queuedDecisionPending) return;
  const decision = state.queuedDecision;
  if (!decision) throw new Error("This queued decision is no longer current");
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
    if (stagedAlbum) {
      setStatus(`Album staged · ${stagedAlbum} · continuing Artist batch`, "busy");
    } else if (decision.jobKind === "scan" && value === "k") {
      setStatus(`Album skipped · ${decision.context.album} · continuing Artist batch`, "busy");
    } else if (embeddingComp) {
      setStatus("Preparing and verifying COMP artwork" + (track ? " · " + track : ""), "busy");
    } else if (musicBrainz) {
      const subject = track ? " · " + track : "";
      setStatus(decision.context?.local_first && value === "m"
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
  decision.selectedResult = null;
  if (typeof displayProfiles !== "undefined" && displayProfiles.adaptive()) {
    decision.selected = null;
    decision.hoveredResult = null;
  }
  decision.hoveredExisting = null;
  renderMusicBrainzWorkspace();
  renderReview();
  setStatus(`Existing library artwork selected · ${existing.title || "Existing Album"} · Upscale Preview, edit, or EMBED Comp`, "ready");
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
  const previousCandidates = state.queuedDecision?.previousCandidates || state.candidates;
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
  const selected = candidatesUnchanged ? currentDecision.selected
    : existingCandidate || (selectedKey ? candidates.find(candidate => candidateSelectionKey(candidate) === selectedKey) || null : null);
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
    if (job.kind === "scan" && typeof displayProfiles !== "undefined" && displayProfiles.adaptive()) {
      cancelArtworkPreviewRender();
      state.selectedCover = null;
      state.reviewCleared = false;
      state.fx.album = {};
      delete state.fit.album;
      state.renderedPreview.album = null;
      state.upscalePreview = null;
    }
    await focusQueuedAlbum(state.queuedDecision);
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
    : "Queued artwork review · select a candidate, then save from Selected Artwork", existingCandidate ? "ready" : "busy");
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
      && document.activeElement?.closest(".musicbrainz-authority-fields")) return;
  const existingArtwork = (job.progress?.current?.musicbrainz_existing?.items || []).map(item =>
    job.kind === "comp" && !["embedded-track", "artist-album-cover", "artist-album-cover-title"].includes(item?.kind)
      ? null : item);
  const preferred = state.compPreferredAlbum;
  const preferredIndex = preferred && preferred.artistId === job.payload?.artist_id
    ? existingArtwork.findIndex(item => item?.album_ref === preferred.albumRef
        && ["artist-album-cover", "artist-album-cover-title"].includes(item.kind))
    : -1;
  const previousCandidates = state.queuedDecision?.previousCandidates || state.candidates;
  const previousSourceDiagnostics = state.queuedDecision?.previousSourceDiagnostics || state.sourceDiagnostics;
  const authority = job.progress?.current?.fallback_authority || {};
  const context = {...(prompt.context || {})};
  context.track_title ||= authority.track || "";
  context.track_artist ||= authority.artist || "";
  state.queuedDecision = {
    jobId: job.id, jobKind: job.kind, nonce: prompt.nonce, kind: "musicbrainz-results", context,
    payload: job.payload || {}, previousCandidates, previousSourceDiagnostics,
    selected: preserveSelection && currentDecision.selected?.uploaded ? currentDecision.selected : null,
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
  state.candidates = [];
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
    ? "Matching library artwork · " + (track || "review existing or search MusicBrainz")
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
  setStatus(message, context.local_first ? "ready" : familyCount ? "busy" : "error");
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
    && item?.kind === "artist-album-cover-title" && preferred?.artistId
    && preferred.artistId === decision.payload?.artist_id && preferred.albumRef === item.album_ref;
}
function renderQueue() {
  const host = $("embedQueue"); clear(host);
  // This workspace is the album EMBED Batch queue. COMP candidate work stays
  // in its Artist report and Selected Artwork flow.
  const jobs = (state.jobs || []).filter(job => job.kind === "embed-album");
  const queuePaused = state.queueControls.pause_after_album || state.queueControls.pause_all_albums;
  if (!jobs.length) host.append(node("p", "empty-copy", "No albums queued yet."));
  for (const job of jobs) {
    const title = [job.payload?.artist, job.payload?.name].filter(Boolean).join(" — ") || "Album embedding";
    const gated = job.state === "queued" && queuePaused;
    const stateLabel = gated ? "paused" : job.state === "staged" ? "staged" : job.state === "done" ? "completed" : job.state;
    const total = Number(job.progress?.total || job.result?.tracks || job.payload?.tracks || 0);
    const completed = job.state === "done" ? total : Number(job.progress?.completed || 0);
    const side = Number(job.result?.side || job.payload?.embedded_side || 0);
    const detail = [stateLabel, total ? `${completed}/${total} tracks` : "", side ? `embedded ${side} × ${side}` : ""].filter(Boolean).join(" · ");
    const preferred = job.state === "done" && job.result?.verified || !!job.payload?.preferred_size;
    const card = node("div", "queue-card state-" + job.state + (preferred ? " preferred-size" : "")), copy = node("div", "row-copy");
    if (job.payload?.cover) card.append(image(job.payload.cover, "queue-cover", (job.payload?.name || "Album") + " staged cover"));
    copy.append(node("strong", "", title), node("small", "", detail));
    if (job.payload?.cover_width && job.payload?.cover_height)
      copy.append(node("small", "queue-resolution", `staged cover resolution ${job.payload.cover_width} × ${job.payload.cover_height}`));
    if (preferred) copy.append(node("small", "queue-preferred", "Preferred embedded size detected · explicit embed will still replace it"));
    if (job.state === "done") copy.append(node("p", "operation-success", `Completed write · ${total} tracks verified`));
    if (job.error) copy.append(node("p", "operation-error", job.error)); card.append(copy);
    actionButton("Review", () => reviewStagedAlbum(job.id), card);
    if (["failed", "paused"].includes(job.state)) actionButton(job.state === "failed" ? "Retry" : "Resume",
      () => runProcessingCommand("Resuming Album embedding · " + title, () => queueAction("retry", job.id)), card).dataset.processingControl = "";
    if (["running", "waiting", "queued"].includes(job.state)) actionButton("Pause", () => queueAction("pause", job.id), card);
    else actionButton("Remove", () => runProcessingCommand("Removing Album from the queue · " + title,
      () => queueAction("remove", job.id)), card).dataset.processingControl = "";
    host.append(card);
  }
  const pending = jobs.filter(job => !["done", "failed", "cancelled"].includes(job.state));
  state.embedQueue = pending.map(job => ({...job.payload, id: job.payload.album_id, jobState: job.state}));
  $("embedTab").classList.toggle("has-queued-albums", !!pending.length);
  const processing = jobs.some(job => ["running", "waiting"].includes(job.state));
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
    && (state.jobs || []).find(job => job.kind === "scan" && job.state === "waiting" && job.progress?.prompt?.nonce);
  $("resumeArtistReview").hidden = !waitingScan;
  let waitingStatus = "";
  if (!active && queued) {
    waitingStatus = queuePaused ? "Album embedding queue paused"
      : waitingScan ? "Album embedding queued · waiting for the Artist Album review"
      : "Album embedding queued · waiting for the worker";
  }
  $("startStaged").disabled = !staged;
  $("pauseAfterAlbum").textContent = state.queueControls.pause_after_album ? "Resume Queue" : "Pause After Album";
  $("pauseAfterAlbum").disabled = !jobs.some(job => ["queued", "running", "waiting"].includes(job.state)) && !state.queueControls.pause_after_album;
  $("pauseAllAlbums").textContent = state.queueControls.pause_all_albums ? "Resume All Albums" : "Pause ALL Albums";
  $("pauseAllAlbums").disabled = !jobs.some(job => ["queued", "running", "waiting", "paused"].includes(job.state)) && !state.queueControls.pause_all_albums;
  $("removeAllStaged").disabled = !jobs.length || processing;
  const queueCounts = jobs.length
    ? `${active ? 1 : 0} running · ${queuePaused ? 0 : queued} queued · ${staged} staged · ${paused} paused · ${failed} failed.`
    : "No albums staged for embedding.";
  const activity = activeProgress || waitingStatus;
  const summary = activity ? `${activity} · ${queueCounts}` : queueCounts;
  $("embedQueueStatus").textContent = summary;
  $("embedQueueFooter").textContent = summary;
  if (stagedAlbumReview) renderStagedAlbumReview(stagedAlbumReview);
  return waitingStatus;
};
let stagedAlbumReview = null;
function currentStagedReviewJob(review) {
  if (stagedAlbumReview !== review || !$("workspaceDialog").open
      || !$("dialogBody").contains(review.diagnostics)) return null;
  return (state.jobs || []).find(job => job.id === review.id && job.kind === "embed-album");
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
  const selectedArtistId = state.artist?.id || "";
  const affectsSelectedArtist = !!selectedArtistId
    && typeof albumInCurrentArtistContext === "function"
    && albumInCurrentArtistContext(albumId);
  const album = await api("/api/album?id=" + encodeURIComponent(albumId));
  publishAlbumStatus(album);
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
async function refreshOpposingAlbumThumbnails(albumIds) {
  const visible = new Set([
    state.album?.id,
    ...(state.artist?.albums || []).map(album => album.id),
    ...(state.albumsIndex || []).map(album => album.id),
  ].filter(Boolean));
  // Refresh both newly overridden and newly resolved Albums. Filtering only
  // the current Windows rows left a removed override cached until a reload.
  const targets = albumIds.filter(albumId => {
    const event = state.albumOverrides.get(albumId);
    return visible.has(albumId) && (!event || event.writer === "windows");
  });
  if (!targets.length) return;
  const results = await Promise.allSettled(targets.map(albumId =>
    api("/api/album?id=" + encodeURIComponent(albumId))));
  for (const result of results) {
    if (result.status !== "fulfilled") continue;
    publishAlbumStatus(result.value);
  }
  if (state.artist) {
    if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
    if (typeof refreshLibraryArtistRow === "function")
      refreshLibraryArtistRow(state.artist.id);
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
  const results = await Promise.allSettled(unique.map(target =>
    api("/api/fallback/track-status?id=" + encodeURIComponent(target.albumId)
      + "&key=" + encodeURIComponent(target.trackKey))));
  results.forEach((result, index) => {
    const target = unique[index];
    assignVisibleCompTrackStatus(target.albumId, target.trackKey,
      result.status === "fulfilled" ? result.value : {
        status: "check-error", repairable: false,
        checkError: result.reason?.message || "Thumbnail validation failed",
      });
  });
  if (typeof syncSelectedArtistStatus === "function") syncSelectedArtistStatus();
  refreshCompLibraryStatus(); renderHero(); renderCandidates(); renderReview();
}
// Retain scoped verification work when the album is not open. Reuse the
// existing heartbeat and process at most one Fallback album per poll.
const pendingFallbackNameRefresh = new Map();

function queueFallbackNameRefresh(paths, previousEvents) {
  for (const path of [...paths].reverse()) {
    const event = state.compTrackOverrides.get(path) || previousEvents.get(path);
    const albumKey = String(event?.album_key || "").toLowerCase();
    if (!albumKey) continue;
    if (!pendingFallbackNameRefresh.has(albumKey)) pendingFallbackNameRefresh.set(albumKey, new Set());
    pendingFallbackNameRefresh.get(albumKey).add(path);
  }
}

async function refreshNextFallbackName() {
  if (state.libraryMode !== "fallback") return;
  const albums = new Map((state.albumsIndex || []).map(album => [String(album.id).toLowerCase(), album]));
  const entry = [...pendingFallbackNameRefresh].find(([key]) => albums.has(key));
  if (!entry) return;
  const [key, changedPaths] = entry;
  const album = albums.get(key);
  pendingFallbackNameRefresh.delete(key);
  const request = state.listRequest;
  const stillVisible = () => state.libraryMode === "fallback" && request === state.listRequest
    && state.albumsIndex?.some(item => item.id === album.id && Number(item.tracks) === Number(album.tracks));
  let retry = false;
  try {
    const openTracks = state.editorMode === "fallback" && state.album?.id === album.id && state.fallbackTracks;
    if (openTracks?.length) {
      state.fallbackAlbumNameEvidence.set(album.id, {tracks: openTracks, trackCount: Number(album.tracks)});
      renderLibrary();
      return;
    }
    const indexed = await api("/api/fallback/tracks?id=" + encodeURIComponent(album.id));
    if (!stillVisible()) { retry = true; return; }
    const tracks = indexed.map(retainVerifiedCompTrack);
    // A confirmed pending track already rules out album-wide completion. For
    // a cold partial album, only validate changed tracks. Once the ledger
    // covers the entire album, verify every as-yet unverified recorded image.
    const completeInventory = indexed.length > 0 && indexed.every(track => track.completed);
    const targets = tracks.filter((track, index) =>
      changedPaths.has(normalizedCoordinationPath(track.coordination_path))
        || (completeInventory && indexed[index].completed && normalizedCompTrackStatus(track) === "checking"));
    for (let offset = 0; offset < targets.length; offset += 3) {
      const batch = targets.slice(offset, offset + 3);
      const results = await Promise.allSettled(batch.map(track =>
        api("/api/fallback/track-status?id=" + encodeURIComponent(album.id)
          + "&key=" + encodeURIComponent(track.key))));
      if (!stillVisible()) { retry = true; return; }
      results.forEach((result, index) => {
        if (result.status === "fulfilled") applyCompTrackStatus(batch[index], result.value);
        else {
          retry = true;
          changedPaths.add(normalizedCoordinationPath(batch[index].coordination_path));
        }
      });
    }
    if (!stillVisible() || (state.editorMode === "fallback" && state.album?.id === album.id && state.fallbackTracks?.length))
      return;
    state.fallbackAlbumNameEvidence.set(album.id, {tracks, trackCount: Number(album.tracks)});
    renderLibrary();
  } catch (error) {
    auditEvent("shared-comp-album-refresh", "coordination", {
      severity: "warning", request_status: "failed", error: error.message,
      details: {album_id: album.id},
    });
    retry = true;
  } finally {
    if (retry && !pendingFallbackNameRefresh.has(key)) pendingFallbackNameRefresh.set(key, changedPaths);
  }
}

async function refreshOpenCompReportAfterCoordination(changedPaths = []) {
  const changed = new Set((changedPaths || []).map(normalizedCoordinationPath));
  let targets = [];
  if (state.editorMode === "fallback" && state.album) {
    targets = state.fallbackTracks
      .filter(track => !changed.size || changed.has(normalizedCoordinationPath(track.coordination_path)))
      .map(track => ({albumId: state.album.id, trackKey: track.key}));
  } else if (state.artist) {
    // The closed report still has its precompiled COMP projection. Revalidate
    // changed tracks there as well so resolving an override can immediately
    // return the Artist to green without opening or reloading the report.
    const groups = state.compReportVisible && state.compGroups.length
      ? state.compGroups : state.compAlbums;
    targets = groups.flatMap(group => (group.tracks || [])
      .filter(track => !changed.size || changed.has(normalizedCoordinationPath(track.coordination_path)))
      .map(track => ({albumId: group.id, trackKey: track.key})));
  }
  if (changed.size && !targets.length && state.libraryMode === "artists") return;
  // Paint shared ownership immediately, then verify the affected tracks.
  refreshCompLibraryStatus(); renderHero(); renderCandidates(); renderReview();
  await refreshVisibleCompTrackStatuses(targets);
}
async function refreshQueuedAlbumAfterSave(job = null) {
  const scopeArtistId = job?.kind === "comp" ? String(job.payload?.artist_id || "") : "";
  if (scopeArtistId) {
    if (state.artist?.id !== scopeArtistId) return;
    const albumId = String(job.payload?.album_id || "");
    const trackKeys = [...new Set(job.payload?.track_keys || [])];
    if (albumId && trackKeys.length) {
      await refreshVisibleCompTrackStatuses(trackKeys.map(trackKey => ({albumId, trackKey})));
      const selected = state.compTrack;
      if (selected?.albumId === albumId && trackKeys.includes(selected.key)) {
        const saved = await api("/api/fallback/track?id=" + encodeURIComponent(albumId)
          + "&key=" + encodeURIComponent(selected.key)).catch(() => null);
        if (saved && state.compTrack === selected && state.artist?.id === scopeArtistId) {
          const {image, width, height, bytes} = saved;
          Object.assign(selected, {image, width, height, bytes});
          if (state.pendingCompWrite?.jobId === job.id && trackKeys.length === 1)
            state.compPreviewMode = true;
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
      const savedPreview = job?.kind === "comp" && state.pendingCompWrite?.jobId === job.id
        && job.payload?.track_keys?.length === 1 && job.payload.track_keys[0] === selectedKey;
      await selectFallbackTrack(selectedKey, state.fallbackPreviewMode || savedPreview, false);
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
let sharedStatePolling = null;
let sharedStateNextPollAt = 0;
let sharedStateFailures = 0;
let sharedAlbumCategorySnapshot = null;
const SHARED_STATE_QUIET_MS = 30 * 1000;
const SHARED_STATE_MAX_BACKOFF_MS = 5 * 60 * 1000;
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
function sharedStateInteractiveWorkActive() {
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
    do {
      jobsPollAgain = false;
      await performJobsPoll();
    } while (jobsPollAgain);
  })();
  jobsPolling = task;
  try { return await task; }
  finally { if (jobsPolling === task) jobsPolling = null; }
}
async function pollSharedState() {
  if (sharedStatePolling) return sharedStatePolling;
  if (sharedStateInteractiveWorkActive() || Date.now() < sharedStateNextPollAt) return null;
  let failed = false;
  const task = (async () => {
    try {
      const results = await Promise.allSettled([
        api("/api/coordination/album-overrides"),
        api("/api/coordination/comp-track-overrides"),
        api("/api/library/index-status"),
      ]);
      const rejected = results.filter(result => result.status === "rejected");
      failed = rejected.length > 0;
      const albumCoordination = results[0].status === "fulfilled" ? results[0].value : null;
      const compTrackCoordination = results[1].status === "fulfilled" ? results[1].value : null;
      if (results[2].status === "fulfilled") {
        state.indexStatus = results[2].value;
        if (!activeIndexJob()) renderIndexProgress();
      }
      const changedOverrides = applyAlbumCoordination(albumCoordination);
      const priorTrackOverrides = state.compTrackOverrides;
      const changedTrackOverrides = applyCompTrackCoordination(compTrackCoordination);
      if (changedTrackOverrides.length && typeof queueFallbackNameRefresh === "function")
        queueFallbackNameRefresh(changedTrackOverrides, priorTrackOverrides);
      if (changedOverrides.length && (state.libraryMode !== "artists" || changedOverrides.some(id =>
        state.album?.id === id || albumInCurrentArtistContext(id)
        || state.albumLibraryMatches?.some(album => album.id === id)))) {
        await refreshOpposingAlbumThumbnails(changedOverrides);
        renderLibrary(); renderHero(); renderReview();
      }
      if (changedTrackOverrides.length)
        await refreshOpenCompReportAfterCoordination(changedTrackOverrides);
      const categoryRevision = results[2].status === "fulfilled" && state.indexStatus?.album_category_revision;
      if (typeof categoryRevision === "string" && state.libraryReady
          && !state.pendingArtistSelection && !sharedStateInteractiveWorkActive()) {
        if (sharedAlbumCategorySnapshot !== null && categoryRevision !== sharedAlbumCategorySnapshot) {
          libraryListRequests.clear();
          await refreshLibraryAfterReconciliation({announce: false});
        }
        sharedAlbumCategorySnapshot = categoryRevision;
      }
      if (typeof refreshNextFallbackName === "function") await refreshNextFallbackName();
      if (rejected.length) throw rejected[0].reason;
    } catch (error) {
      failed = true;
      auditEvent("shared-state-poll", "coordination", {
        severity: "warning", request_status: "failed", error: error.message,
      });
    }
  })();
  sharedStatePolling = task;
  try { return await task; }
  finally {
    if (sharedStatePolling === task) sharedStatePolling = null;
    if (failed) {
      sharedStateFailures += 1;
      sharedStateNextPollAt = Date.now() + Math.min(
        SHARED_STATE_MAX_BACKOFF_MS,
        SHARED_STATE_QUIET_MS * (2 ** Math.min(sharedStateFailures, 4)),
      );
    } else {
      sharedStateFailures = 0;
      sharedStateNextPollAt = Date.now() + SHARED_STATE_QUIET_MS;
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
  if (phase === "windows-reconciliation") {
    state.indexStatusRevision = setStatus(message, "busy");
    setIndexStatusProgress(null);
    return;
  }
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
    } else if (result.library_sync && mode === "incremental") {
      setStatus(...indexReconciliationStatus(job));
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
    const reconciled = result.library_sync?.applied || result.library_sync?.changed_albums?.length;
    const refresh = reconciled ? refreshLibraryAfterReconciliation({announce: false})
      : loadLibrary(query || "", {announce: false});
    void refresh.catch(error => auditEvent("index-library-view-refresh", "failed", {
      severity: "warning", error: error.message,
    }));
    void checkLibraryChanges().catch(libraryChangeProbeFailed);
  }
  if (reviewed && state.libraryApplyJobId === job.id && !$("workspaceDialog").open)
    void renderJob(job).catch(setErrorStatus);
}
async function performJobsPoll() {
  const generation = state.stopGeneration;
  try {
    const priorJobs = new Map((state.jobs || []).map(job => [job.id, job]));
    const priorCompActive = [...priorJobs.values()].some(job => job.kind === "comp"
      && ["queued", "running", "waiting"].includes(job.state));
    const priorStaged = new Set(state.embedQueue.map(item => item.id));
    // Publish the authoritative queue snapshot before slower coordination and
    // index-health reads. UI-001 requires local progress to remain visible
    // even when shared PostgreSQL/NAS status endpoints take longer.
    const [jobs, queueControls] = await Promise.all([
      api("/api/jobs"),
      api("/api/jobs/control-state"),
    ]);
    if (generation !== state.stopGeneration || state.launchStopping) return;
    const finishedIndex = jobs.find(job => job.kind === "index" && !job.payload?.deferred_library_review
      && indexTerminalState(job) && (job.id === state.submittedIndexJobId || job.id === state.indexJobId
        || (priorJobs.has(job.id) && !indexTerminalState(priorJobs.get(job.id)))));
    state.jobs = jobs; state.queueControls = queueControls;
    if (typeof displayProfiles !== "undefined" && jobs.some(displayProfiles.ownsBatch))
      displayProfiles.sync();
    const latestResult = jobs.filter(job => processingKinds.has(job.kind)
      && ["staged", "done", "failed", "cancelled", "paused"].includes(job.state)
      && priorJobs.get(job.id)?.state !== job.state
      && (priorJobs.has(job.id) || !processingOutcome))
      .sort((left, right) => String(right.updated_at || "").localeCompare(String(left.updated_at || "")))[0];
    if (latestResult) processingOutcome = processingJobResult(latestResult);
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
    } else if (state.workspace === "embed" && waitingEmbedStatus) {
      setStatus(waitingEmbedStatus, queueControls.pause_after_album || queueControls.pause_all_albums ? "ready" : "busy");
    }
    // Shared coordination/health is deliberately asynchronous. A slow remote
    // state read must not hold the next 1.5-second local job-progress poll.
    void pollSharedState();
    const currentCompActive = jobs.some(job => job.kind === "comp"
      && ["queued", "running", "waiting"].includes(job.state));
    if (typeof renderCandidateLaunchControl === "function") renderCandidateLaunchControl();
    // The report toolbar owns its own LAUNCH/STOP control. Keep it in step
    // with the authoritative queue transition instead of leaving the old
    // control behind when a cancellation finishes between browser polls.
    if (priorCompActive !== currentCompActive
      && (state.editorMode === "fallback" || state.compReportVisible)) renderHero();
    const stagedChanged = priorStaged.size !== state.embedQueue.length
      || state.embedQueue.some(item => !priorStaged.has(item.id));
    const completedEmbedJobs = state.jobs.filter(job => job.kind === "embed-album" && job.state === "done"
      && priorJobs.has(job.id) && priorJobs.get(job.id).state !== "done");
    const completedAlbums = completedEmbedJobs.map(job => job.payload?.album_id).filter(Boolean);
    const deferredApplied = state.jobs.some(job => job.kind === "index" && job.payload?.deferred_library_review
      && job.state === "done" && (job.result?.library_sync?.applied || job.result?.library_sync?.changed_albums?.length)
      && priorJobs.has(job.id) && priorJobs.get(job.id).state !== "done");
    if (deferredApplied) {
      await refreshLibraryAfterReconciliation();
      void checkLibraryChanges().catch(libraryChangeProbeFailed);
    }
    if (!artistArtwork && completedEmbedJobs.length && !activeEmbed && !waitingEmbedStatus) {
      const completedJob = completedEmbedJobs.at(-1);
      setStatus(completedEmbedStatusMessage(completedJob), "ready");
    } else if (state.workspace === "embed" && !activeEmbed && !waitingEmbedStatus) {
      const interrupted = jobs.find(job => job.kind === "embed-album"
        && ["failed", "cancelled", "paused"].includes(job.state)
        && ["queued", "running"].includes(priorJobs.get(job.id)?.state));
      if (interrupted) {
        const album = interrupted.payload?.name || "Album";
        const message = interrupted.error || `Album embedding ${interrupted.state} · ${album}`;
        setStatus(message, interrupted.state === "failed" ? "error" : "ready");
      }
    }
    if (stagedChanged) { renderHero(); renderReview(); }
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
          const submitted = job.kind === "comp" && state.pendingCompWrite?.jobId === job.id
            && typeof displayProfiles !== "undefined" ? currentCompSelectionScope() : null;
          try { await refreshQueuedAlbumAfterSave(job); }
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
              setStatus(completedEmbedStatusMessage(job), "ready");
          } else if (job.kind === "scan") {
            const missing = job.result?.missing_releases || 0;
            const skipped = missing ? ` · ${missing} skipped pending MusicBrainz release selection` : "";
            setStatus(`Album batch complete · ${job.result?.total ?? 0} albums${skipped}`);
          } else if (Number(job.result?.unresolved || 0) > 0) setStatus("COMP artwork written and verified · authoritative completion remains pending for " + job.result.unresolved + " track(s)", "error");
          else {
            const finished = submitted && !nextComp && submitted.artist_id === scopeArtistId &&
              submitted.album_id === job.payload?.album_id && job.payload?.track_keys?.includes(submitted.track_key) &&
              displayProfiles.finishCompResults(submitted);
            setStatus("COMP track artwork work complete · " + (job.payload?.name || "Album") +
              (nextComp ? " · continuing this Artist's next COMP album" : finished ? " · COMP Report complete" : ""));
          }
          if (nextComp?.state === "waiting") await renderJob(nextComp);
        } else if (job.state === "failed") {
          finishQueuedCompWrite(job);
          if (job.kind === "comp") renderReview();
          setStatus(job.error || "Queued artwork failed", "error");
        } else if (job.state === "cancelled") {
          finishQueuedCompWrite(job);
          if (job.kind === "comp") renderReview();
          setStatus("Queued artwork cancelled", "ready");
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
function indexReconciliationStatus(job) {
  const sync = job.result?.library_sync;
  if (job.state === "failed") return ["Library changes failed", "error"];
  if (job.state === "cancelled") return ["Library changes cancelled", "ready"];
  if (!sync) return ["Local indexing completed", "ready"];
  if (sync.state === "local-complete") return ["WebGUI library changes applied", "ready"];
  if (sync.state === "partial") return ["Library reconciliation partially completed", "ready"];
  if (sync.state === "review") return ["Unresolved library discrepancies require review", "ready"];
  if (sync.state === "failed") return ["Authoritative library reconciliation failed", "error"];
  if (sync.pending) return ["Library changes still pending", "ready"];
  return ["Library reconciliation completed successfully", "ready"];
}
async function renderJob(job) {
  if (artistArtworkActive() && ["scan", "comp"].includes(job.kind)) return;
  const prompt = job.progress.prompt;
  const context = prompt?.context || {}, kind = context.kind;
  const contextualOptions = prompt ? context.options || [] : [];
  const currentOptions = prompt ? job.progress.current?.candidates?.items || [] : [];
  const options = kind === "musicbrainz-results" ? contextualOptions
    : currentOptions.some(option => option.image) ? currentOptions : contextualOptions;
  if (job.state === "waiting" && prompt && kind === "musicbrainz-results") {
    await presentQueuedMusicBrainz(job, prompt, options);
    return;
  }
  if (job.state === "waiting" && prompt && options.some(option => option.image)) {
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
      const [message] = indexReconciliationStatus(job);
      body.append(node("h3", "operation-result-title", message));
      if (typeof renderProcessingStatus === "function") renderProcessingStatus();
      if (job.result?.library_sync || job.progress.local_index_result) {
        body.append(node("p", "", "Local indexing completed."));
      }
      const sync = job.result?.library_sync;
      if (sync?.pending) body.append(node("p", "", sync.pending));
      if (sync?.evidence) body.append(node("p", "", sync.evidence));
      if (sync && Number.isFinite(sync.outstanding)) {
        body.append(node("p", "", `${sync.outstanding} outstanding library changes`));
      }
      if (sync?.run_id) body.append(node("p", "", `Reconciliation run ${sync.run_id}`));
      if (sync?.applied) body.append(node("p", "", `${sync.applied} catalog updates applied`));
      if (sync?.retired_albums?.length) body.append(node("p", "", `${sync.retired_albums.length} obsolete Albums removed`));
      if (sync?.moved_albums?.length) body.append(node("p", "", `${sync.moved_albums.length} Albums moved`));
      if (sync?.changed_albums?.length) body.append(node("p", "", `${sync.changed_albums.length} Albums refreshed`));
      if (sync?.removed_tracks) body.append(node("p", "", `${sync.removed_tracks} obsolete Tracks removed`));
      if (sync?.review_count) actionButton("Review Unresolved Removals", () => showWindowsLibraryChanges(), body);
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
  if (!classification.sharing_enabled) {
    if (previewBannerKey === "override") previewBannerKey = "compiled";
    if (previewFrameKey === "frame_override") previewFrameKey = "frame_complete";
  }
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
    if (key === "override" && mediaContract && !classification.sharing_enabled) continue;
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
    const sharing = node("label", "graphical-toggle media-sharing-toggle"), sharingInput = node("input"); sharingInput.type = "checkbox"; sharingInput.checked = !!classification.sharing_enabled;
    sharingInput.addEventListener("change", () => { classification.sharing_enabled = sharingInput.checked; rerender(); });
    sharing.append(sharingInput, node("span", "", "Share Media Classification Settings"));
    wheelControls.prepend(sharing);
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
      const visible = group.rows.filter(row => !row.sharing_only || classification.sharing_enabled);
      const ordered = group.rankable ? [
        ...visible.filter(row => row.kind === "override"),
        ...visible.filter(row => row.kind !== "override")
          .sort((left, right) => (classification.ranks[left.key] || 255) - (classification.ranks[right.key] || 255)),
      ] : visible;
      ordered.forEach((definition, index) => {
        const row = node("div", "classification-row"); row.draggable = group.rankable && definition.kind !== "override"; row.dataset.ruleKey = definition.key;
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
  const matching = presets.findIndex(preset => preset.saved && Array.isArray(preset.values)
    && tintColor(preset.tint_color) === activeTint
    && effectiveEnhancementValues(preset.values).every((value, index) => value === activeValues[index]));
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
    name.maxLength = 18;
    name.setAttribute("aria-label", label + " preset name");
    row.append(slot, name, node("small", "", preset.saved ? preset.values.join(" · ") : "Not saved yet"));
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
    const values = sliders.map(({input}) => Number(input.value));
    const preset = {name, values, tint_color: tint.value.toUpperCase(), saved: true};
    await applyPreset(selected, preset, graphical);
  }));
  const customization = node("div", "filter-customization-heading");
  const resetChoice = node("label", "preset-choice"), resetCustom = node("input");
  resetCustom.type = "radio";
  resetChoice.append(resetCustom, node("span", "", "Reset Custom Sliders"));
  customization.append(node("h4", "settings-group-heading", "Filter Customization"), resetChoice);
  panel.append(customization);
  resetCustom.addEventListener("change", () => resetSliders(false));

  const sample = "/assets/splined-watermark.png";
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
  const sliders = ENHANCEMENT_VALUE_FIELDS.map(([label, , , minimum, maximum, suffix]) => {
    const row = node("div", "enhancement-default-slider"), top = node("div");
    const title = node("label", "", label), value = node("b"), input = node("input");
    input.id = "enhancement-slider-" + label.toLowerCase();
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
  settingsHelp(panel, "When are these adjustments used?", "Apply saves the selected preset and makes it the enhancement default for later artwork processing.");
  host.append(panel);

  let timer, request;
  function schedulePreview() {
    clearTimeout(timer);
    request?.abort();
    timer = setTimeout(async () => {
      if (!panel.isConnected) return;
      const controller = new AbortController();
      request = controller;
      const payload = {};
      applyEnhancementValues(payload, sliders.map(({input}) => Number(input.value)));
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

  function setSliderValues(values, color) {
    sliders.forEach(({input, value, suffix}, index) => {
      input.value = values[index] ?? activeValues[index];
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
    setSliderValues(values, useSaved ? tintColor(preset.tint_color) : activeTint);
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
    node("p", "settings-warning", "Destructive: removes indexed Artists, Albums, tracks, queued work, coordination state, cache/history, Audit, and reconciliation history. PostgreSQL schema, indexes, migrations, and the WebGUI administrator are preserved. Music files are never changed."),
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
      const testResult = connectionTestResult(provider, actions);
      actionButton("Save Connection", async () => { await post("/api/credentials/" + provider, Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, input.value]))); if (current === generation) await load(provider); setStatus(provider + " credentials saved"); }, actions);
      panel.append(actions);
      panel.append(testResult);
    } catch (error) {
      if (current === generation) { clear(panel); panel.append(node("p", "operation-error", error.message)); }
    }
  }
  select.addEventListener("change", () => load(select.value)); await load(initialProvider);
}
function connectionTestResult(provider, actions) {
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
    } catch (error) {
      show(error.message, "error");
    }
  }, actions);
  return result;
}
async function renderMediaStatePolicyEditor(host) {
  const panel = node("section", "media-state-policy-editor");
  panel.append(
    node("h4", "settings-group-heading", "Artist & Album State Policy · JSON"),
    node("p", "settings-subcopy", "PostgreSQL runtime authority for Artist-name rankings, independent Album-name/status rules, database-monitor presentation, colors, and opposing-app override presentation. Coordinated Windows activates the validated PostgreSQL revision in memory."),
  );
  const link = node("a", "guide-link", "State policy reference");
  link.href = "https://github.com/scottia/S-P-L-I-N-E-D/blob/main/docs/media-state-classification-policy.md";
  link.target = "_blank"; link.rel = "noopener"; panel.append(link);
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
    node("p", "settings-subcopy", "Shared matching, grouping, existing-artwork reuse, batch completion, coordination publishing, refresh, and policy-revision rules. One revision is pinned for every active COMP batch."),
  );
  const link = node("a", "guide-link", "COMP report policy reference");
  link.href = "https://github.com/scottia/S-P-L-I-N-E-D/blob/main/docs/comp-report-policy.md";
  link.target = "_blank"; link.rel = "noopener"; panel.append(link);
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

function renderSqliteReconciliation(host) {
  const {details, body: section} = librarySettingsDetails(host, "Windows catalog snapshot", "windows-catalog-settings");
  section.append(node("p", "settings-subcopy", "Use a Windows catalog snapshot to check what can be brought into the WebGUI catalog. Comparing saves a report. Catalog updates require a separate Apply action."));
  const handoff = node("ol", "snapshot-steps");
  for (const step of [
    "In Windows, open Settings → Library & Files → Windows catalog snapshot and choose Create snapshot.",
    "Put the snapshot and its companion .snapshot.json in the snapshots folder mounted for WebGUI. The standard Storage Root uses _backups/db_backups/sqlite/snapshots.",
    "Select the snapshot, compare, then review the results.",
  ]) handoff.append(node("li", "", step));
  section.append(handoff);

  const source = node("select"), sourceLabel = node("label", "setting-field snapshot-source");
  sourceLabel.append(node("span", "", "Windows catalog snapshot"), source);
  source.disabled = true;
  const sourceState = node("p", "snapshot-state", "Loading available snapshots…");
  sourceState.setAttribute("role", "status");
  section.append(sourceLabel, sourceState);
  const refreshSources = node("button", "operation-button", "Refresh snapshot list");
  refreshSources.type = "button";
  section.append(refreshSources);
  refreshSources.classList.add("snapshot-text-action");

  const {details: paths, body: pathFields} = librarySettingsDetails(section, "Library path mapping");
  const sourceRoot = field(pathFields, "Music folder on Windows");
  const targetRoot = field(pathFields, "Music folder in WebGUI", state.server?.music || "");
  targetRoot.readOnly = true;
  pathFields.append(node("p", "settings-subcopy", "Enter the music folder as Windows recorded it, such as N:\\media\\music. Leave it blank to use the folder stored in the snapshot when available."));
  const mapping = () => ({
    source_path: source.value, source_root: sourceRoot.value, target_root: targetRoot.value,
  });

  const makeButton = (label, className = "") => {
    const button = node("button", "operation-button " + className, label);
    button.type = "button";
    return button;
  };

  const compare = makeButton("Compare snapshot", "library-primary-action");
  const compareActions = node("div", "library-settings-actions");
  compareActions.append(compare);
  section.append(compareActions);

  const reportSection = node("section", "snapshot-report");
  const summary = node("p", "snapshot-report-state", "Loading the last comparison…");
  summary.setAttribute("role", "status");
  const reportCounts = node("dl", "snapshot-counts");
  const apply = makeButton("Apply eligible changes"), reloadReport = makeButton("Reload last report");
  const conflicts = node("a", "operation-button", "View conflict report");
  conflicts.target = "_blank";
  conflicts.rel = "noopener noreferrer";
  const reportActions = node("div", "library-settings-actions");
  reportActions.append(apply, conflicts);
  reportSection.append(node("h5", "", "Last comparison"), summary, reportCounts, reportActions);
  const {details: reportDetails, body: reportBody} = librarySettingsDetails(reportSection, "Change details and diagnostics");
  const resolution = node("select"), filter = node("label", "setting-field snapshot-source");
  for (const [value, label] of [
    ["", "All recorded changes"], ["safe", "Eligible changes"], ["conflict", "Conflicts"],
    ["derived", "Derived values"], ["applied", "Applied"], ["skipped", "Failed or skipped"],
  ]) {
    const option = node("option", "", label);
    option.value = value;
    resolution.append(option);
  }
  filter.append(node("span", "", "Show"), resolution);
  const tableHost = node("div", "snapshot-table");
  const tableState = node("p", "settings-subcopy");
  tableState.setAttribute("role", "status");
  const diagnostics = node("p", "settings-subcopy");
  const reportTools = node("div", "library-settings-actions");
  reportTools.append(reloadReport);
  reportBody.append(filter, tableState, tableHost, diagnostics, reportTools);
  section.append(reportSection);

  const {body: automation} = librarySettingsDetails(section, "Saved snapshot and automation");
  automation.append(node("p", "settings-subcopy", "Save the selection and path mapping above for future use. Startup and scheduled comparisons use this saved snapshot. Save again when you want automation to use a newer file."));
  const startup = node("fieldset", "startup-snap-options");
  startup.append(node("legend", "", "When WebGUI starts"));
  const startupRadios = new Map();
  for (const [value, label] of [["off", "Off"], ["compare", "Compare only"], ["apply-safe", "Compare and apply eligible changes"]]) {
    const input = node("input");
    input.type = "radio";
    input.name = "sqlite-startup-mode";
    input.value = value;
    const option = node("label", "setting-radio");
    option.append(input, node("span", "", label));
    startupRadios.set(value, input);
    startup.append(option);
  }
  startupRadios.get("off").checked = true;
  startup.append(node("p", "settings-subcopy", "Startup apply waits until Album processing is idle and skips source-only Artist, Album, and track records."));
  const schedule = node("fieldset", "startup-snap-options"), enabled = node("input"), autoApply = node("input");
  schedule.append(node("legend", "", "While WebGUI is running"));
  enabled.type = autoApply.type = "checkbox";
  const enabledLabel = node("label", "setting-checkbox"), autoLabel = node("label", "setting-checkbox");
  enabledLabel.append(enabled, node("span", "", "Run scheduled comparisons"));
  autoLabel.append(autoApply, node("span", "", "Apply eligible changes after each scheduled comparison"));
  schedule.append(enabledLabel, autoLabel);
  const interval = field(schedule, "Interval in minutes", "1440", "number");
  interval.min = "15";
  interval.max = "10080";
  schedule.append(node("p", "settings-subcopy", "Scheduled runs leave conflicts and removals for manual review."));
  const save = makeButton("Save snapshot and automation");
  const saveActions = node("div", "library-settings-actions");
  saveActions.append(save);
  automation.append(startup, schedule, saveActions);

  const {body: removal} = librarySettingsDetails(section, "Review WebGUI-only records for removal");
  removal.append(node("p", "settings-subcopy", "Use a recent verified Windows snapshot to preview records present only in WebGUI. The preview shows which records can be removed and which are protected or need more evidence."));
  const preview = makeButton("Preview WebGUI-only records"), purge = makeButton("Remove verified records", "danger-action");
  const purgeReport = node("pre", "diagnostic-events reconciliation-events");
  const purgeActions = node("div", "library-settings-actions");
  purgeActions.append(preview, purge);
  purgeReport.hidden = true;
  removal.append(purgeActions, purgeReport);

  let sourceItems = new Map(), lastRun = null, pending = 0, reviewedPurge = null;
  let busy = false, settingsLoaded = false, started = false, rowRequest = 0;

  const syncControls = () => {
    compare.disabled = preview.disabled = busy || !sourceItems.has(source.value);
    save.disabled = busy || !settingsLoaded;
    apply.disabled = busy || !pending || !lastRun;
    purge.disabled = busy || !reviewedPurge;
    refreshSources.disabled = reloadReport.disabled = busy;
    source.disabled = sourceRoot.disabled = busy || !started;
  };
  const run = action => () => runAction(async () => {
    if (busy) return;
    busy = true;
    syncControls();
    try {
      await action();
    } finally {
      busy = false;
      syncControls();
    }
  });
  const clearPurge = () => {
    reviewedPurge = null;
    purgeReport.hidden = true;
    syncControls();
  };
  const describeSource = () => {
    const item = sourceItems.get(source.value);
    sourceState.classList.toggle("snapshot-stale", Boolean(source.value && !item));
    sourceState.textContent = item
      ? "File modified " + new Date(item.modified_at).toLocaleString() + " · " + formatStorageBytes(item.bytes)
      : source.value ? "This saved snapshot is unavailable. Choose another snapshot or refresh the list."
      : sourceItems.size ? "Choose the snapshot created after the Windows work you want to bring into WebGUI."
      : "No snapshots found in WebGUI’s authorized snapshot folder.";
    syncControls();
  };

  async function loadSources(selected) {
    try {
      const items = await api("/api/reconciliation/sources");
      sourceItems = new Map(items.map(item => [item.path, item]));
      const blank = node("option", "", items.length ? "Choose a snapshot" : "No snapshots found");
      blank.value = "";
      source.replaceChildren(blank);
      for (const item of [...items].sort((a, b) => new Date(b.modified_at) - new Date(a.modified_at))) {
        const option = node("option", "", item.label);
        option.value = item.path;
        source.append(option);
      }
      if (selected && !sourceItems.has(selected)) {
        const option = node("option", "", selected);
        option.value = selected;
        source.append(option);
      }
      source.value = selected;
      describeSource();
    } catch (error) {
      sourceState.textContent = error.message;
      sourceState.classList.add("snapshot-stale");
    }
  }

  const loadRows = async () => {
    const request = ++rowRequest;
    const selectedRun = lastRun?.run_id;
    tableHost.replaceChildren();
    tableState.textContent = selectedRun ? "Loading recorded changes…" : "Compare a snapshot to see its changes here.";
    if (!selectedRun) return;
    try {
      const query = new URLSearchParams({run_id: selectedRun, resolution: resolution.value});
      const result = await api("/api/reconciliation?" + query);
      if (request !== rowRequest) return;
      const rows = result.differences || [];
      tableState.textContent = rows.length === 500
        ? "Showing the 500 most recent recorded changes for this filter."
        : rows.length ? rows.length.toLocaleString() + " recorded changes" : "No recorded changes match this filter.";
      if (!rows.length) return;
      const recordName = {artists: "Artist", albums: "Album", tracks: "Track", cache_entries: "Track cache"};
      const changeName = {insert: "Add", update: "Update", derived: "Derived value"};
      const outcomeName = {safe: "Eligible", conflict: "Conflict", derived: "Derived", applied: "Applied", skipped: "Failed or skipped"};
      const table = node("table"), head = node("thead"), header = node("tr");
      for (const label of ["Record", "Change", "Status", "File or record key"]) {
        const cell = node("th", "", label);
        cell.scope = "col";
        header.append(cell);
      }
      head.append(header);
      const body = node("tbody");
      for (const item of rows) {
        const row = node("tr");
        const outcome = item.application_outcome === "failed" ? "Failed"
          : item.application_outcome === "skipped" ? "Skipped" : outcomeName[item.resolution] || item.resolution;
        const key = String(item.entity_key || "");
        row.append(
          node("td", "", recordName[item.entity_table] || item.entity_table),
          node("td", "", changeName[item.difference_type] || item.difference_type),
          node("td", "", outcome),
          node("td", "", key + (item.error ? " · " + item.error : "")),
        );
        body.append(row);
      }
      table.append(head, body);
      tableHost.append(table);
    } catch (error) {
      if (request === rowRequest) tableState.textContent = error.message;
    }
  };

  const loadReport = async (runId = "") => {
    ++rowRequest;
    lastRun = null;
    pending = 0;
    conflicts.hidden = true;
    reportCounts.replaceChildren();
    tableHost.replaceChildren();
    diagnostics.textContent = "";
    syncControls();
    summary.classList.remove("operation-error");
    summary.textContent = "Loading comparison results…";
    try {
      const query = new URLSearchParams({run_id: runId, limit: "1"});
      const result = await api("/api/reconciliation?" + query);
      lastRun = result.last_run;
      pending = result.pending_safe || 0;
      if (lastRun) {
        const names = {compared: "Comparison complete", applied: "Apply complete", "applied-with-failures": "Apply completed with failures", failed: "Comparison failed", running: "Comparison in progress"};
        summary.textContent = [
          names[lastRun.status] || lastRun.status,
          lastRun.source_label,
          lastRun.started_at && new Date(lastRun.started_at).toLocaleString(),
        ].filter(Boolean).join(" · ");
        if (lastRun.error) summary.textContent += " · " + lastRun.error;
        summary.classList.toggle("operation-error", Boolean(lastRun.failures));
        const count = (label, value) => {
          const stat = node("div");
          stat.append(node("dt", "", label), node("dd", "", Number(value || 0).toLocaleString()));
          reportCounts.append(stat);
        };
        count("Eligible to apply", pending);
        count("Conflicts to review", lastRun.conflicts);
        count("Applied", lastRun.applied);
        if (lastRun.failures) count("Failures", lastRun.failures);
        const totals = Object.values(lastRun.table_counts || {});
        const total = key => totals.reduce((sum, table) => sum + (table[key] || 0), 0);
        diagnostics.textContent = [
          "Run " + lastRun.run_id,
          total("informational").toLocaleString() + " informational",
          total("derived").toLocaleString() + " derived",
        ].join(" · ");
        conflicts.href = "/api/reconciliation/conflicts/view?" + new URLSearchParams({run_id: lastRun.run_id});
        conflicts.hidden = !lastRun.conflicts;
      } else {
        summary.textContent = "No comparison yet. Choose a snapshot and compare it to see what needs attention.";
      }
      if (reportDetails.open) await loadRows();
      return result;
    } catch (error) {
      summary.textContent = error.message;
      summary.classList.add("operation-error");
    } finally {
      syncControls();
    }
  };

  compare.addEventListener("click", run(async () => {
    if (!sourceItems.has(source.value)) return;
    clearPurge();
    const result = await post("/api/reconciliation/compare", mapping());
    await loadReport(result.run_id);
    setStatus("Windows snapshot compared");
  }));
  apply.addEventListener("click", run(async () => {
    if (!pending || !lastRun) return;
    const report = lastRun;
    const name = report.source_label || "the snapshot in the last comparison";
    if (!window.confirm("Apply eligible changes from " + name + " to the WebGUI catalog? Conflicts will remain for review.")) return;
    const result = await post("/api/reconciliation/apply", {run_id: report.run_id});
    await loadReport(report.run_id);
    setStatus(result.failures
      ? result.applied + " applied · " + result.failures + " failed. See change details."
      : "Applied " + result.applied + " eligible catalog changes", result.failures ? "error" : "ready");
    if (result.applied && state.libraryChanges?.windows_added) {
      clearTimeout(libraryChangeProbeTimer);
      libraryChangeProbeTimer = null;
      scheduleLibraryChangeProbe(LIBRARY_CHANGE_STARTUP_MS);
    }
  }));
  const restoreSettings = async result => {
    const settings = result?.settings;
    if (settings) {
      sourceRoot.value = settings.source_root || "";
      enabled.checked = Boolean(settings.enabled);
      autoApply.checked = Boolean(settings.auto_apply_safe);
      interval.value = String(settings.interval_minutes || 1440);
      (startupRadios.get(settings.startup_mode) || startupRadios.get("off")).checked = true;
      settingsLoaded = true;
    }
    await loadSources(settings?.source_path || "");
  };
  reloadReport.addEventListener("click", run(async () => {
    const result = await loadReport();
    if (!settingsLoaded && result) await restoreSettings(result);
  }));
  refreshSources.addEventListener("click", run(async () => {
    clearPurge();
    await loadSources(source.value);
  }));
  reportDetails.addEventListener("toggle", () => { if (reportDetails.open) void loadRows(); });
  resolution.addEventListener("change", () => void loadRows());
  source.addEventListener("change", () => { clearPurge(); describeSource(); });
  sourceRoot.addEventListener("input", clearPurge);

  save.addEventListener("click", run(async () => {
    const mode = [...startupRadios.entries()].find(([, input]) => input.checked)?.[0] || "off";
    if ((enabled.checked || mode !== "off") && !sourceRoot.value.trim()) {
      paths.open = true;
      sourceRoot.focus();
      throw new Error("Enter the music folder on Windows to use automatic comparisons.");
    }
    await post("/api/reconciliation/settings", {
      ...mapping(), enabled: enabled.checked, auto_apply_safe: autoApply.checked,
      startup_mode: mode, interval_minutes: Number(interval.value),
    });
    setStatus("Saved the Windows snapshot, path mapping and automation settings");
  }));
  preview.addEventListener("click", run(async () => {
    if (!sourceItems.has(source.value)) return;
    clearPurge();
    const selected = mapping();
    const report = await post("/api/reconciliation/postgres-only/preview", selected);
    if (selected.source_path !== source.value || selected.source_root !== sourceRoot.value) return;
    const totals = report.summary;
    const lines = [
      (totals.excess_records || 0) + " WebGUI-only records · " + (totals.orphaned_caches || 0) + " orphaned track caches",
    ];
    for (const [group, label] of [["verified", "Verified for removal"], ["protected", "Protected"], ["unresolved", "Needs evidence"]]) {
      const records = report[group];
      lines.push("", label + " (" + (totals[group] || 0) + ")");
      for (const row of records) {
        const children = row.dependent_tracks ? " · " + row.dependent_tracks + " dependent tracks" : "";
        lines.push(row.kind + " · " + (row.path || row.key) + " · " + row.reason + children);
      }
      if (records.length < (totals[group] || 0)) lines.push("Showing " + records.length + " of " + totals[group] + " records");
    }
    purgeReport.textContent = lines.join("\n");
    purgeReport.hidden = false;
    if (report.verified.length) reviewedPurge = {selected, revision: report.revision, count: report.verified.length};
  }));
  purge.addEventListener("click", run(async () => {
    if (!reviewedPurge) return;
    const {selected, revision, count} = reviewedPurge;
    if (!window.confirm("Remove the " + count + " verified WebGUI catalog records and their listed dependent tracks?")) return;
    clearPurge();
    const result = await post("/api/reconciliation/postgres-only/purge", {
      ...selected, revision, confirmation: "PURGE " + count + " VERIFIED RECORDS",
    });
    await loadLibrary();
    setStatus("Removed " + result.purged + " verified WebGUI catalog records");
  }));

  syncControls();
  details.addEventListener("toggle", async () => {
    if (!details.open || started) return;
    started = true;
    busy = true;
    syncControls();
    try {
      await restoreSettings(await loadReport());
    } finally {
      busy = false;
      syncControls();
    }
  });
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
  actionButton("Library reviews", () => showWindowsLibraryChanges(), actions);
  maintenance.append(actions);
  host.append(maintenance);

  if (advanced) renderSqliteReconciliation(host);
  else maintenance.append(node("p", "settings-subcopy", "Turn on Advanced to compare a Windows catalog snapshot."));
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

  const {body: importTools} = librarySettingsDetails(tools, "Import a first catalog");
  importTools.append(node("p", "settings-subcopy", "Use this once to populate an empty WebGUI catalog from a server-side Windows SQLite v2 or v3 snapshot. The import maps music paths and leaves conflicts for review."));
  const path = field(importTools, "Snapshot path on the WebGUI server");
  const importActions = node("div", "library-settings-actions");
  actionButton("Import initial catalog", async () => {
    setStatus("Importing the Windows catalog…");
    const result = await post("/api/catalog/import", {path: path.value});
    await loadLibrary(state.artistQuery || "");
    const review = result.conflicts ? " · " + result.conflicts + " conflicts for review" : "";
    setStatus("Imported " + result.albums + " albums and " + result.tracks + " tracks" + review);
  }, importActions);
  importTools.append(importActions);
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
  settings.append(node("p", "settings-subcopy backup-description", "Share compatible preferences with Windows or another WebGUI including classifications. Storage paths, connections, and credentials stay local."));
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
    if (["scan.sqlite_shared", "scan.windows_client_lock"].includes(descriptor.path)) continue;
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
  workspace.addEventListener("shared-classification-changed", event => {
    const status = event.detail;
    if (!saved.config.media_classification?.sharing_enabled) return;
    if (active === "media-classification" && JSON.stringify(draft.media_classification) !== JSON.stringify(saved.config.media_classification)) return;
    saved.media_classification_revision = status.media_classification_revision;
    saved.config.media_classification = status.media_classification;
    if (active === "media-classification") rerenderClassification(false);
  });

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
    helpLink.href = "https://github.com/scottia/S-P-L-I-N-E-D/blob/main/docs/config-v5-reference.md"; helpLink.target = "_blank"; helpLink.rel = "noopener"; nav.append(helpLink);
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
      media_classification_revision: saved.media_classification_revision,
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
    draft.scan ||= {}; draft.scan.artist_separator_regex ??= DEFAULT_ARTIST_SEPARATOR_REGEX; draft.scan.artist_separator_profile ??= "Navidrome default"; delete draft.scan.sqlite_shared; delete draft.scan.postgres_coordination; delete draft.scan.windows_client_lock;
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
      const file = portableSettingsPicker(fields, "Optional Settings file (.SPL) from Windows or WebGUI");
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
    const link=node('a','guide-link','Open MusicBrainz authorization');link.href=flow.url;link.target='_blank';link.rel='noopener';area.append(link);
    area.append(node('p','','Approve in MusicBrainz, then paste its authorization code below.'));
    const code=field(area,'Authorization code');
    actionButton('Complete authorization',async()=>{await post('/api/credentials/musicbrainz/complete',{code:code.value,state:flow.state});setStatus('MusicBrainz authorization saved');await editCredentials(provider);});
  });
  actionButton("Back", credentialsMenu);
}
async function chooseMusicBrainz(signal = null, advanced = null) {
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
  setStatus("Searching MusicBrainz Album releases…", "busy");
  const matches = await postAlbumSearch("/api/musicbrainz", {
    album_id: album.id, artist: album.artist_name, title: album.name,
    ...(advanced ? {advanced} : {}),
  }, album.id, request, signal);
  if (request !== state.searchRequest || state.album?.id !== album.id) return;
  if (scanReview && (activeArtworkDecision() !== current || !processingPromptReady(processingQueueJob()))) return;
  state.albumSearchChoice = null;
  state.queuedDecision = {
    jobId: "", jobKind: "direct-musicbrainz", nonce: "", kind: "musicbrainz-results", scanReview,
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
  setStatus(`MusicBrainz Album results ready · ${familyCount} release ${familyCount === 1 ? "family" : "families"} · ${matches.length} editions`, matches.length ? "busy" : "error");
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
$("pauseAfterAlbum").addEventListener("click", () => runAction(() => queueAction(
  state.queueControls.pause_after_album ? "resume-queue" : "pause-after", null, null, null, "embed-album")));
$("pauseAllAlbums").addEventListener("click", () => runAction(() => queueAction(
  state.queueControls.pause_all_albums ? "resume-all" : "pause-all", null, null, null, "embed-album")));
function fullscreenElement() {
  return document.fullscreenElement || document.webkitFullscreenElement || null;
}
function updateFullscreenButton() {
  $("fullscreenButton").textContent = fullscreenElement() ? "⛶ Exit Full Screen" : "⛶ Full Screen";
}
$("fullscreenButton").addEventListener("click", () => runAction(async () => {
  if (fullscreenElement()) {
    const exit = document.exitFullscreen || document.webkitExitFullscreen;
    if (!exit) throw new Error("This browser cannot exit full screen from the page");
    await exit.call(document);
  } else {
    const enter = document.documentElement.requestFullscreen || document.documentElement.webkitRequestFullscreen;
    if (!enter) throw new Error("This browser does not support page full screen; use Add to Home Screen instead");
    await enter.call(document.documentElement);
  }
  updateFullscreenButton();
}));
document.addEventListener("fullscreenchange", updateFullscreenButton);
document.addEventListener("webkitfullscreenchange", updateFullscreenButton);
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
$("settingsFullscreen").addEventListener("click", () => setSettingsFullscreen(!$("workspaceDialog").classList.contains("settings-fullscreen")));
$("workspaceDialog").addEventListener("cancel", event => {
  if (event.currentTarget.classList.contains("settings-fullscreen")) {
    event.preventDefault();
    setSettingsFullscreen(false);
  } else state.reviewJobId = null;
});
$("workspaceDialog").addEventListener("close", () => {
  if (!$("workspaceDialog").open) {
    stagedAlbumReview = null;
    if ($("workspaceDialog").classList.contains("settings-dialog")) applyStatusBarPreferences();
    setSettingsFullscreen(false);
  }
});
$("musicbrainzButton").addEventListener("click", () => runAction(chooseMusicBrainz));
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
function chooseArtworkUpload({replaceCompTrack = false} = {}) {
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
    if (replaceCompTrack) {
      const decision = activeArtworkDecision();
      if (decision?.jobKind !== "comp" || decision.kind !== "musicbrainz-results" || !compTargetScope().track_key)
        throw new Error("Open MusicBrainz for a COMP track before replacing its artwork");
      candidate.replaceCompTrack = true;
      clearCompDerivedPreview();
    }
    if (artistArtworkSelection()) useUploadedArtwork(candidate);
    else useReviewUploadedArtwork(candidate);
    if (replaceCompTrack) await writeArtwork();
    else setStatus("Uploaded artwork selected · " + candidate.name, "ready");
  }));
  input.click();
}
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
    runAction(() => pollJobs(false));
}, 1500);
initialize().catch(error => { document.body.className = "auth-required"; $("authError").textContent = error.message; });

async function repairFallback() {
  if (!state.album) return;
  const albumId = state.album.id;
  let repaired = 0, failed = 0;
  const failures = [];
  for (const track of state.fallbackTracks.filter(item => item.completed)) {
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
  setStatus(`COMP repair complete · ${repaired} green${failed ? ` · ${failed} failed · ${failures.join("; ")}` : ""}`, failed ? "error" : "ready");
}
const quickPreview=applyPreviewEffects;
let previewTimer,previewGeneration=0,previewController=null,artistPreviewSignature="";
function cancelArtworkPreviewRender() {
  clearTimeout(previewTimer);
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
  const result = await post(endpoint, componentPayload(kind, source, edits), {signal});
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
  artistPreviewSignature="";
  cancelArtworkPreviewRender();
  const generation=previewGeneration;
  quickPreview();
  if ((state.editorMode === "album" && state.fit.album && state.renderedPreview.album)
      || (state.fit.comp && state.renderedPreview.comp && compContextActive()))
    clearArtistPreviewStyle("#selectedFrame .selected-image");
  if (!state.server?.authenticated) return;
  previewTimer=setTimeout(()=>runAction(async()=>{
    const requests=[];
    const add=(kind,url,extra={})=>{
      const elements=[...document.querySelectorAll('#selectedFrame .selected-image,#albumPane img')];if (!elements.length || !url) return;
      requests.push((async()=>{
        const payload = componentPayload(kind,url,extra);
        if (payload.fit) await artEditor.fitCover(payload);
        if (generation !== previewGeneration) return;
        const result=await post('/api/preview/render',payload);
        if (generation!==previewGeneration || !elements.some(element=>element.isConnected)) return;
        state.renderedPreview[kind==='cover'?'album':kind]=result;
        for (const element of elements.filter(item=>item.isConnected)) {
          element.src=result.image;element.style.filter='none';element.style.transform='none';
        }
      })());
    };
    const decision=activeArtworkDecision();
    // MusicBrainz rows and SELECT EXISTING cards own the live Selected
    // Artwork preview. Do not let this delayed renderer replace that image
    // 220ms later with the track's currently embedded thumbnail.
    if (decision?.jobKind === "comp" && decision.kind === "musicbrainz-results" &&
        $("artFit") && editableArtworkSource() && compCandidateSource() === editableArtworkSource()
        && artEditor.squareEdited("comp")) {
      add("comp", editableArtworkSource(), {upscale: !!state.upscalePreview});
      await Promise.all(requests);
      return;
    }
    if (decision?.jobKind==='comp'
      && (musicBrainzPreviewOption(decision) || musicBrainzExistingCandidate(decision))) return;
    const savedCompPreview = !decision?.jobKind && (state.editorMode==='fallback' && state.fallbackPreviewMode
      || state.editorMode==='artist' && state.compReportVisible && state.compPreviewMode);
    if (decision?.jobKind==='comp' && decision.selected || savedCompPreview) {
      const source=decision?.jobKind==='comp' && decision.selected
        ? decision.selected.image : state.editorMode==='fallback'
          ? (state.fallbackPreviewMode ? state.fallbackTrack?.image : "") : state.compTrack?.image;
      add('comp',source,{upscale:!!state.upscalePreview});
    } else if (state.editorMode==='album') {
      const source=editableArtworkSource();
      add('cover',source,{upscale:!!state.upscalePreview});
    }
    await Promise.all(requests);
  }),220);
};
