// Browser presentation only. Never include this key in Settings or browser backups.
const displayProfiles = (() => {
  const key = "splined.browser-preview.display.v1";
  const names = {
    auto: "Automatic (Recommended)", desktop: "Desktop — Standard",
    ipad11: "iPad Pro — 11-inch", ipad13: "iPad Pro — 13-inch", pro: "iPhone Pro", phone: "iPhone Pro Max",
  };
  const orientations = {auto: "Automatic", portrait: "Portrait Layout", landscape: "Landscape Layout"};
  const densities = {adaptive: "Adaptive", compact: "Compact", comfortable: "Comfortable"};
  const choice = (options, value, fallback) => typeof value === "string" && Object.hasOwn(options, value) ? value : fallback;

  function read(raw) {
    const prefs = {profile: choice(names, raw?.profile, "auto"), remember: true, layouts: {}};
    for (const id of Object.keys(names).slice(1)) {
      const saved = raw?.layouts?.[id];
      const layout = prefs.layouts[id] = {
        orientation: choice(orientations, saved?.orientation, "auto"),
        density: choice(densities, saved?.density, "adaptive"),
      };
      for (const pane of ["library", "review", "candidates", "track", "drawer", "trackHeight", "tracks", "albums", "albumFit", "artFit", "reportFit"]) {
        const max = pane === "track" ? Infinity : id === "desktop" && pane === "review" ? 1800 : 620;
        if (Number.isFinite(saved?.[pane])) layout[pane] = clamp(saved[pane], 160, max);
      }
    }
    return prefs;
  }

  function detect({width, height, touch, coarse, hover, fine, dpr}) {
    if (width < 600 || (width < 1060 && height < 540)) return Math.min(width, height) < 415 && Math.max(width, height) < 900 ? "pro" : "phone";
    // A trackpad can add fine/hover to a touch tablet. CSS space remains decisive.
    const tablet = coarse || touch > 1 || (touch && (!hover || !fine || dpr >= 2));
    if (width >= 1000 && (!tablet || width > 1480)) return "desktop";
    return Math.min(width, height) >= 960 || Math.max(width, height) >= 1280 ? "ipad13" : "ipad11";
  }

  let prefs = read(), unavailable = false;
  try { prefs = read(JSON.parse(localStorage.getItem(key))); }
  catch { /* Private windows and invalid records start with safe defaults. */ }

  function persist(reset = false) {
    try {
      if (reset || !prefs.remember) localStorage.removeItem(key);
      else localStorage.setItem(key, JSON.stringify(prefs));
      unavailable = false;
    } catch { unavailable = true; }
  }

  // Seed the new Desktop panes from the user's previous splitter widths.
  // Leave the old record and vertical dock size available to older clients.
  let desktopPanes;
  try { desktopPanes = JSON.parse(localStorage.getItem(layoutStorageKey)); } catch { /* optional */ }
  const root = document.documentElement;
  const matches = query => window.matchMedia(query);
  const coarse = matches("(any-pointer: coarse)"), fine = matches("(any-pointer: fine)");
  const hover = matches("(any-hover: hover)");
  let previous, current;
  function measure() {
    const width = root.clientWidth, height = window.innerHeight;
    const editing = document.activeElement?.matches("input:not([type=checkbox],[type=radio],[type=range]), textarea, [contenteditable=true]");
    // Avoid classifying the keyboard (or pinch zoom) as a smaller device.
    if (!previous || width !== previous.width || !editing || height > previous.height) {
      previous = {width, height};
    }
    const automatic = detect({...previous, touch: navigator.maxTouchPoints, dpr: window.devicePixelRatio,
      coarse: coarse.matches, fine: fine.matches, hover: hover.matches});
    const id = prefs.profile === "auto" ? automatic : prefs.profile;
    const layout = prefs.layouts[id];
    const physical = width > previous.height ? "landscape" : "portrait";
    const orientation = layout.orientation === "auto" ? physical : layout.orientation;
    const single = id === "phone" || id === "pro" || width < 700 || (width < 1060 && previous.height < 540);
    const mode = single ? "single"
      : orientation === "landscape" && width >= 1000 ? "wide" : "drawer";
    return {id, layout, automatic, width, height, physical, orientation, mode};
  }

  function setFlags(values) {
    for (const [key, value] of Object.entries(values))
      if (root.dataset[key] !== String(value)) root.dataset[key] = value;
  }
  function update() {
    const old = current;
    current = measure();
    const {id, width, height, physical, orientation, mode, layout} = current;
    const reflow = old && (old.mode !== mode || old.orientation !== orientation || old.id !== id);
    if (reflow) SCROLL_SURFACES.forEach(rememberScroll);
    setFlags({profile: id, layout: mode, orientation, density: layout.density});
    const viewport = window.visualViewport;
    if (viewport && viewport.scale === 1) {
      root.style.setProperty("--visible-height", Math.min(height, viewport.height) + "px");
      root.style.setProperty("--visible-top", viewport.offsetTop + "px");
    }
    const status = $("displayEffective");
    if (old && old.automatic !== current.automatic) status?.dispatchEvent(new Event("profilechange"));
    if (status) status.textContent = names[id] + " · " + width + " × " + height + " CSS px · " + physical
      + (orientation !== physical ? " · " + orientations[orientation] : "");
    updateWorkspace(current, old);
    if (reflow) restoreScroll(SCROLL_SURFACES);
  }

  function settings(workspace, content) {
    const panel = node("section", "settings-content display-settings");
    // Mount this panel only on demand so ordinary Settings keep a single
    // section heading and no extra radio controls in the form subtree.
    const header = node("header", "settings-content-header");
    const info = node("div"), status = node("p");
    status.id = "displayEffective";
    status.setAttribute("role", "status");
    info.append(node("h3", "", "Display Profiles"), status);
    header.append(info);
    const fields = node("div", "settings-fields");
    panel.append(header, fields);
    const controls = node("div", "display-options");
    fields.append(workspaceTheme.settings(), controls);
    const draft = structuredClone(prefs.layouts);
    let selected = prefs.profile, target;
    function group(label, name, choices, change) {
      const box = node("fieldset");
      box.append(node("legend", "", label));
      const radios = {};
      for (const [value, title] of Object.entries(choices)) {
        const row = node("label"), radio = node("input");
        radio.type = "radio";
        radio.name = name;
        radio.value = value;
        radio.addEventListener("change", () => change(value));
        row.append(radio, document.createTextNode(title));
        radios[value] = radio;
        box.append(row);
      }
      controls.append(box);
      return radios;
    }
    const profiles = group("Display Profile", "display-profile", names, value => {
      selected = value;
      reflect();
    });
    const orientation = group("Layout Orientation", "display-orientation", orientations,
      value => draft[target].orientation = value);
    const density = group("Display Density", "display-density", densities, value => draft[target].density = value);
    const remember = node("input"), label = node("label");
    remember.type = "checkbox";
    remember.checked = prefs.remember;
    label.append(remember, document.createTextNode("Remember profile on this device"));
    const note = node("p", "settings-subcopy");
    function reflect() {
      target = selected === "auto" ? current.automatic : selected;
      profiles[selected].checked = orientation[draft[target].orientation].checked = density[draft[target].density].checked = true;
      note.textContent = "Layout preferences for " + names[target] + " apply in this browser only.";
    }
    reflect();
    status.addEventListener("profilechange", reflect);
    const actions = node("div", "display-actions");
    const reset = node("button", "", "Restore Display Defaults"), apply = node("button", "active", "Apply");
    reset.type = apply.type = "button";
    const result = node("p", "settings-subcopy");
    result.setAttribute("role", "status");
    function commit(defaults) {
      prefs = defaults ? read() : {profile: selected, remember: remember.checked, layouts: structuredClone(draft)};
      persist(defaults);
      update();
      selected = prefs.profile;
      Object.assign(draft, structuredClone(prefs.layouts));
      remember.checked = prefs.remember;
      reflect();
      result.textContent = unavailable ? "Browser storage unavailable. Changes apply in memory only."
        : defaults ? "Display defaults restored." : prefs.remember ? "Applied on this device." : "Applied for this page only.";
    }
    apply.addEventListener("click", () => commit(false));
    reset.addEventListener("click", () => commit(true));
    actions.append(reset, apply);
    fields.append(note, label, actions, result);

    const button = node("button", "display-selected", "▣  Display Profiles");
    button.type = "button";
    function show(open) {
      content.hidden = open;
      if (open) workspace.append(panel);
      else panel.remove();
      button.classList.toggle("active", open);
      workspace.classList.toggle("display-open", open);
      if (open) { update(); reflect(); }
    }
    button.addEventListener("click", () => show(true));
    return {
      addButton(nav) { nav.append(button); },
      close() { if (!panel.isConnected) return false; show(false); return true; },
    };
  }

  const shell = workspaceElement;
  const query = selector => document.querySelector(selector);
  const library = query(".library");
  const history = [];
  let libraryOpen = false, mounted = false, sidebar = true;
  let task = "", lastTrack = "", sheetMode = "", returning = false, reportSidebar = false;
  let previousMode, previousDecision, lastDimensions;
  let observer;
  // Every profile now shares the same controls and their existing handlers.
  function place(host, ...items) {
    for (const item of items) {
      const el = typeof item === "string" ? $(item) : item;
      if (el.parentNode === host) continue;
      host.append(el);
    }
  }
  function extra(host, label, id) {
    const button = node("button", "minor-button", label);
    button.type = "button";
    button.id = id;
    host.append(button);
    return button;
  }

  // History holds presentation references to the selection, never a library,
  // request generation, queued nonce, write payload or server job snapshot.
  const focusFields = [
    "artist", "artistMetadata", "album", "compAlbums", "compGroups", "compTrack",
    "fallbackTracks", "fallbackTrack", "fallbackPreviewOnly", "fallbackPreviewMode",
    "compReportVisible", "compPreviewMode", "compFilter", "compCollapsed",
    "fallbackReportExpanded", "fallbackHelpExpanded", "artistInfoExpanded",
    "overviewSongsAndGenresVisible", "editorMode", "workspace", "mediaSelected",
    "artistBatchDefaultId", "fallbackTrackSelection", "mediaExcludedStates", "artistLetter",
  ];
  const editFields = [
    "candidates", "selectedCover", "selectedPortrait", "selectedBanner", "reviewCleared",
    "radioArtist", "radioBanner", "radioCurrent", "themedPackaging", "fit", "fx",
    "renderedPreview", "artistUpscaleSources", "upscalePreview", "artistArtPage",
    "sourceDiagnostics", "activeSource", "quickCandidateSource", "compare", "candidateFilters",
  ];
  const positions = ["artistList", "taskOverview", "trackList", "taskReport", "taskChoices",
    "candidateGrid", "musicbrainzReview", "embedView", "embedQueue"];
  function offsets() {
    return positions.flatMap(id => {
      const el = $(id);
      return el?.clientWidth ? [[id, el.scrollLeft, el.scrollTop]] : [];
    });
  }
  function restoreOffsets(saved) {
    const apply = () => {
      if (mounted) for (const [id, x, y] of saved) $(id)?.scrollTo(x, y);
    };
    apply();
    requestAnimationFrame(() => requestAnimationFrame(apply));
  }
  function capture(keys) {
    return Object.fromEntries(keys.map(key => {
      const value = state[key];
      return [key, value instanceof Set ? new Set(value) : value instanceof Map ? new Map(value) : value];
    }));
  }
  function snapshot() {
    const track = state.compTrack || state.fallbackTrack;
    return {
      task, libraryOpen, sidebar, home, albumScope, scroll: offsets(), mode: state.libraryMode,
      artist: state.artist?.id, album: state.album?.id || track?.albumId, track: track?.key,
      category: state.libraryCategory, search: [$("artistSearch").value, $("albumSearch").value],
      focus: capture(focusFields), edits: capture(editFields), query: $("candidateSearch").value,
    };
  }
  function guardBack() {
    if (window.history && !window.history.state?.splined)
      window.history.pushState({splined: true}, "");
  }
  function remember() {
    history.push(snapshot());
    guardBack();
    if (history.length > 16) history.shift();
  }
  const drafts = new Map();
  function editKey() {
    if (state.queuedDecision || state.compReportVisible) return "";
    if (state.editorMode === "album" && state.album) return "album:" + state.album.id;
    if (artistArtworkActive() && state.artist) return "artist:" + state.artist.id;
    return "";
  }
  function keepDraft() {
    const key = editKey();
    if (!key || !(state.selectedCover || state.selectedPortrait || state.selectedBanner ||
        state.upscalePreview || Object.values(state.fx).some(values => Object.keys(values).length))) return;
    drafts.set(key, {edits: capture(editFields), query: $("candidateSearch").value, scroll: offsets()});
    if (drafts.size > 10) drafts.delete(drafts.keys().next().value);
  }
  function enter(next) {
    if (!mounted || returning) return;
    if (typeof launchspace !== "undefined") launchspace.dismiss();
    keepDraft();
    if (next === "artist") history.length = 0;
    remember();
    libraryOpen = false;
    home = false;
    if (next === "artist") sidebar = true;
    if (next === "album") reportSidebar = false;
    if (next === "album" || next === "art") {
      $("taskChoices").scrollTop = 0;
      $("candidateGrid").scrollLeft = 0;
      for (const toggle of document.querySelectorAll(".group-toggle")) {
        $(toggle.dataset.group + "Group").hidden = true;
        toggle.querySelector("b").textContent = "+";
      }
    }
    if (next === "artist") {
      $("taskOverview").scrollTop = 0;
      $("artistFacts").open = false;
    }
    if (next !== "report") lastTrack = "";
    sync();
  }
  function restoreEdit(saved) {
    Object.assign(state, saved.edits);
    if (state.candidateFilterLocked) filterLocks.restoreCandidates();
    else $("candidateSearch").value = saved.query;
    updateSourceCounts(state.editorMode === "artist" ? "artist" : "cover", state.candidates);
  }
  function resumeEdit() {
    if (!mounted) return;
    const key = editKey(), saved = drafts.get(key);
    if (!saved) return;
    drafts.delete(key);
    restoreEdit(saved);
    restoreOffsets(saved.scroll.filter(([id]) => ["taskChoices", "candidateGrid"].includes(id)));
    return true;
  }

  const resumeJob = () => {
    if (!mounted || !state.queuedDecision?.jobId) return;
    // Dialogs suspend review presentation. Only reconnect the same live
    // prompt. The normal poll remains the sole authority for its outcome.
    const {jobId, nonce} = state.queuedDecision;
    if (state.jobs.some(job => job.id === jobId && job.state === "waiting" && job.progress?.prompt?.nonce === nonce))
      state.reviewJobId = jobId;
  };
  $("workspaceDialog").addEventListener("close", () => {
    if (!$("workspaceDialog").open) resumeJob();
  });

  // Library is an absolute destination. Never resurrect an earlier prompt
  // or the owner of a featured Album from the editor history.
  function returnToArtist() {
    if (!state.artist) return;
    const prior = history.find(item => item.task === "artist" && item.artist === state.artist.id && !item.libraryOpen);
    const scroll = prior?.scroll || offsets();
    ++state.selectionRequest;
    ++state.searchRequest;
    cancelArtworkPreviewRender();
    clearFocusCandidates();
    resetFocusAdjustments();
    history.length = 0;
    lastTrack = "";
    libraryOpen = home = false;
    state.album = null;
    state.workspace = "find";
    state.editorMode = "artist";
    state.reviewCleared = false;
    state.radioCurrent = true;
    state.radioBanner = state.radioArtist = false;
    state.candidates = artistChoices(state.artist);
    resetCandidateFilters();
    updateSourceCounts("artist", state.candidates);
    launchspace.dismiss();
    renderAll();
    sync();
    restoreOffsets(scroll);
  }
  async function libraryDestination() {
    if (state.writePending || state.artistArtWritePending || state.compBusy || state.pendingCompWrite ||
        state.queuedDecisionPending && !state.queuedDecision?.search || state.launchStopping) {
      setStatus("Wait for the current decision to finish", "busy");
      return;
    }
    const request = state.selectionRequest;
    const artist = state.artist?.id;
    const album = state.album?.id;
    const jobId = state.queuedDecision?.jobId || state.reviewJobId;
    const related = job => job.id === jobId || (artist && job.payload?.artist_id === artist) ||
      (album && job.payload?.album_id === album);
    keepDraft();
    if (state.artistArtSearch) await activateCandidateWork();
    if (currentAlbumSearch() || state.launchActive || activeLaunchJobs().some(related) || activeArtworkDecision())
      await stopCandidateWork(related);
    if (request === state.selectionRequest && artist === state.artist?.id) returnToArtist();
  }
  function back() {
    if (task === "artist" && !libraryOpen && !home && state.artistInfoExpanded) {
      $("artistInfoToggle").click();
      return;
    }
    if (home && !libraryOpen) { home = false; sync(); return; }
    if (libraryOpen && !hasSide()) {
      libraryOpen = false;
      sync();
      return;
    }
    if (task === "report" && state.compReportVisible && !compReviewLocked() && !history.length) {
      closeArtistCompReport();
      return;
    }
    if (task === "artist" && state.artist) {
      if (state.launchActive || state.jobs.some(ownsBatch)) return runAction(libraryDestination);
      history.length = 0;
      sidebar = libraryOpen = true;
      launchspace.dismiss();
      sync();
      return;
    }
    const decision = activeArtworkDecision();
    if (decision?.kind === "musicbrainz-results") {
      if (decision.context?.can_back !== false && !state.queuedDecisionPending)
        runAction(() => submitQueuedDecision("__manual_candidates__"));
      return;
    }
    if (state.writePending || state.artistArtWritePending || state.compBusy || state.queuedDecisionPending ||
        state.pendingCompWrite || state.queuedDecision?.jobKind === "comp" || state.launchActive) {
      setStatus("Finish the active review or stop processing before changing selection", "busy");
      return;
    }
    const prior = history.pop();
    if (!prior) { libraryOpen = true; sync(); return; }
    keepDraft();
    // A library-mode change goes through the normal loader. Never install
    // another mode's rows or a superseded review over a new selection.
    if (prior.mode !== state.libraryMode || state.queuedDecision) {
      libraryOpen = true;
      sync();
      return;
    }
    returning = true;
    try {
      ++state.selectionRequest; ++state.searchRequest; ++state.artistMetadataRequest;
      abortCompReads();
      ++state.compTrackRequest; ++state.fallbackTrackRequest; ++state.compReportRequest;
      state.artistArtSearch?.abort();
      state.artistArtSearch = null;
      state.compReportLoading = false;
      state.compThumbnailPreview = null;
      const sameArtist = state.artist?.id === prior.artist;
      const latest = sameArtist ? {artist: state.artist, artistMetadata: state.artistMetadata} : {};
      const filters = state.mediaFilterLocked ? state.mediaExcludedStates : prior.focus.mediaExcludedStates;
      Object.assign(state, prior.focus, latest, {mediaExcludedStates: filters});
      state.libraryCategory = prior.category;
      restoreEdit(prior);
      sidebar = prior.sidebar; home = prior.home; albumScope = prior.albumScope;
      libraryOpen = prior.libraryOpen;
      for (const [i, id] of ["artistSearch", "albumSearch"].entries()) {
        if ($(id).value === prior.search[i]) continue;
        $(id).value = prior.search[i];
        scheduleLibrarySearch(i ? "album" : "artist", prior.search[i]);
      }
      renderAll();
      sync();
      restoreOffsets(prior.scroll);
    } finally { returning = false; }
  }

  function dimensions() {
    const width = shell.clientWidth;
    const drawer = root.dataset.library === "drawer";
    const desktop = current.id === "desktop";
    const legacy = pane => desktop && Number.isFinite(desktopPanes?.[pane]) ? desktopPanes[pane] : null;
    const library = desktop ? clamp(Math.round(width * .17), 306, 430) : width >= 1280 ? 306 : 275;
    const left = drawer ? clamp(current.layout.drawer ?? 355, 246, width * .86)
      : clamp(current.layout.library ?? legacy("library") ?? library, 246, Math.min(desktop ? 620 : 460, width * .40));
    for (const pane of ["tracks", "albums"]) {
      if (current.layout[pane]) shell.style.setProperty("--" + pane + "-width", current.layout[pane] + "px");
      else shell.style.removeProperty("--" + pane + "-width");
    }
    const fit = current.layout[task + "Fit"];
    if (fit) shell.style.setProperty("--fit-size", fit + "px");
    else shell.style.removeProperty("--fit-size");
    const remaining = width - (root.dataset.library === "side" ? left : $("albumReviewList").offsetWidth);
    const right = phone()
      ? clamp(current.layout.review ?? Math.round((remaining - 54) * .56), 280, remaining * .62)
      : clamp(current.layout.review ?? legacy("review") ?? Math.round(remaining * .40),
          336, Math.min(desktop ? 1800 : 620, remaining * .55));
    shell.style.setProperty("--tablet-library", left + "px");
    shell.style.setProperty("--tablet-review", right + "px");
    shell.style.setProperty("--track-preview", current.layout.track ? current.layout.track + "px" : "40%");
    const height = task === "report" ? current.layout.trackHeight : current.layout.candidates;
    $("taskEditor")?.toggleAttribute("data-sized", !!height);
    if (height) shell.style.setProperty("--preview-height", height + "px");
    else shell.style.removeProperty("--preview-height");
  }
  function resizePane(id, size) {
    if (["tracksSplitter", "albumsSplitter", "fitSplitter"].includes(id)) {
      const fit = id === "fitSplitter";
      const key = fit ? task + "Fit" : id.replace("Splitter", "");
      const limit = fit ? $("liveArtwork").clientHeight - 130 : $("taskBody").clientWidth - 560;
      current.layout[key] = Math.round(clamp(size, fit ? 160 : 220, Math.max(220, Math.min(620, limit))));
      dimensions();
      return;
    }
    if (id === "candidateSplitter") {
      const room = $("taskEditor").clientHeight - $("taskIdentity").offsetHeight - $("taskCommit").offsetHeight;
      current.layout[task === "report" ? "trackHeight" : "candidates"] =
        Math.round(clamp(size, 160, task === "report" ? current.height * .65 : Math.max(160, room - 140)));
      dimensions();
      return;
    }
    if (id === "reviewSplitter" && task === "report") {
      const preview = $("liveArtwork").getBoundingClientRect().width;
      const choices = $("taskChoices").getBoundingClientRect().width;
      // Reserve only enough room for the release actions. The grid also
      // clamps this preference when the window or Library changes width.
      current.layout.track = Math.round(clamp(preview + choices - size, 160, preview + choices - 320));
      dimensions();
      return;
    }
    const name = id === "librarySplitter" ? root.dataset.library === "drawer" ? "drawer" : "library" : "review";
    current.layout[name] = Math.round(size);
    dimensions();
    current.layout[name] = parseInt(shell.style.getPropertyValue(name === "review" ? "--tablet-review" : "--tablet-library"), 10);
  }
  new ResizeObserver(dimensions).observe(shell);

  function sheet(kind) {
    const dialog = $("filterSheet");
    $("filterTitle").textContent = "Library Filters";
    $("mediaFilterToggle").setAttribute("aria-expanded", String(!!kind));
    $("mediaFilter").hidden = $("candidateFilter").hidden = false;
    sheetMode = "";
    sync();
    if (kind && !dialog.open) { guardBack(); dialog.showModal(); }
    if (!kind && dialog.open) dialog.close();
  }
  function filterAction(event) {
    const button = event.target.closest("button");
    if (!button || state.mediaFilterLocked) return;
    if (button.textContent === "Reset") {
      state.mediaExcludedStates.clear();
      renderLibrary();
      sheetMode = "";
    } else sheetMode = sheetMode === button.textContent ? "" : button.textContent;
    sync();
  }
  function bindSheet() {
    $("filterDone").onclick = () => sheet("");
    $("filterSheet").oncancel = () => sheet("");
    $("mediaActions").onclick = filterAction;
    $("mediaStatusChips").addEventListener("click", disposition, true);
  }
  function disposition(event) {
    const chip = event.target.closest(".media-status");
    if (sheetMode && chip && chip.classList.contains("active") === (sheetMode === "Include"))
      event.stopPropagation();
  }

  let home = false, albumOrder = 0, albumScope = false;
  const recent = new Map();
  const phone = () => current.mode === "single";
  const horizontal = () => current.orientation === "landscape" && current.width >= 640;
  const hasSide = () => !phone() && (current.width >= (current.id === "ipad11" ? 805 : 890))
    && (task === "artist" || home || (["ipad13", "desktop"].includes(current.id) && current.width >= 1220 && horizontal()));
  const brand = query(".app-header .brand");
  function setupArtistLetters() {
    const title = $("libraryListTitle"), dialog = $("artistLetters"), grid = $("letterGrid");
    let ignoreRelease = false;
    const open = () => {
      if (title.disabled || dialog.open) return;
      const available = new Set();
      for (const artist of state.artists) {
        const letter = artistInitial(artist.name);
        if (!available.has(letter) && libraryArtistMatches(artist, "")) available.add(letter);
      }
      for (const button of grid.children) {
        button.disabled = !!button.value && !available.has(button.value);
        button.setAttribute("aria-pressed", String(button.value === state.artistLetter));
      }
      const anchor = title.getBoundingClientRect();
      dialog.showModal();
      dialog.style.left = Math.max(8, Math.min(anchor.left, innerWidth - dialog.offsetWidth - 8)) + "px";
      dialog.style.top = Math.max(8, Math.min(anchor.bottom, innerHeight - dialog.offsetHeight - 8)) + "px";
      (grid.querySelector('[aria-pressed="true"]:enabled') || grid.lastElementChild).focus({preventScroll:true});
    };
    for (const letter of [..."ABCDEFGHIJKLMNOPQRSTUVWXYZ#", ""]) {
      const button = node("button", "", letter || "All");
      button.type = "button";
      button.value = letter;
      if (letter === "#") button.setAttribute("aria-label", "Numbers and other initials");
      button.onclick = () => {
        state.artistLetter = letter;
        dialog.close();
        renderLibrary();
        sync();
      };
      grid.append(button);
    }
    dialog.querySelector("header button").onclick = () => dialog.close();
    // A long press can send its release click to the newly opened dialog.
    // Accept a fresh tap or keyboard activation, never the opening gesture.
    dialog.addEventListener("pointerdown", () => { ignoreRelease = false; });
    dialog.addEventListener("click", event => {
      if (ignoreRelease && event.detail) { event.preventDefault(); event.stopImmediatePropagation(); }
      else if (event.target === dialog) dialog.close();
    }, true);
    title.onclick = () => { ignoreRelease = false; open(); };
    // Leave ordinary taps, scrolling and the Artist / Album switch intact.
    for (const button of [$("artistsTab"), $("searchKind")]) {
      let timer, held = false;
      button.addEventListener("pointerdown", event => {
        held = false;
        if (title.disabled || !event.isPrimary || event.button !== 0) return;
        timer = setTimeout(() => { held = true; ignoreRelease = true; open(); }, 500);
      });
      for (const type of ["pointerup", "pointercancel", "pointerleave"])
        button.addEventListener(type, () => clearTimeout(timer));
      button.addEventListener("contextmenu", event => { if (!title.disabled) event.preventDefault(); });
      button.addEventListener("click", event => {
        if (held && event.detail) { event.preventDefault(); event.stopImmediatePropagation(); }
        held = false;
      }, true);
    }
  }
  function mount() {
    mounted = true;
    shell.append($("taskLayout").content.cloneNode(true));
    place(shell, query(".display-nav"));
    place($("navRight"), "selectedQuality");
    place($("libraryHead"), brand);
    $("libraryHead").prepend(brand);
    $("libraryBody").prepend($("libraryHead"));
    place($("libraryTitle"), "mediaFilterToggle");
    $("mediaFilterToggle").setAttribute("aria-label", "Media Filter");
    $("mediaFilterToggle").title = "Media Filter";
    place($("listSearch"), "artistSearch", "albumSearch");
    $("artistSearch").setAttribute("aria-label", "Artist Search");
    $("albumSearch").setAttribute("aria-label", "Album Search");
    $("artistSearch").placeholder = "Search artists";
    $("albumSearch").placeholder = "Search albums";
    $("listSearch").prepend(query("#listSearch svg"));
    $("listSearch").append($("searchKind"));
    place($("libraryHead"), query(".library-tabs"));
    setupArtistLetters();
    $("libraryHead").append($("recents"));
    $("libraryBody").append($("libraryActions"));
    place($("libraryActions"), "settingsButton", "themeButton", "aboutButton", "helpButton");
    $("selectedQuality").tabIndex = 0;
    $("selectedQuality").onkeydown = event => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); $("selectedQuality").click(); }
    };
    place($("taskChoices"), "resetEnhancements");
    const order = extra(query(".library-list-header"), "Sort  ⇅", "sortList");
    const expand = extra(query(".library-list-header"), "Albums", "albumChildren");
    function showAlbumView() {
      const open = artistAlbumView !== "collapsed";
      $("artistList").classList.toggle("expanded", open);
      expand.setAttribute("aria-expanded", String(open));
      expand.setAttribute("aria-controls", "artistList");
      expand.textContent = !open ? "Albums" : artistAlbumView === "expanded" ? "Hide 0 Albums" : "Show All";
      expand.title = !open ? "Show albums under the selected artist" : artistAlbumView === "expanded"
        ? "Hide artists with zero albums" : "Show all artists and collapse albums";
    }
    showAlbumView();
    expand.onclick = () => {
      const previous = artistAlbumView;
      artistAlbumView = previous === "collapsed" ? "expanded" : previous === "expanded" ? "nonempty" : "collapsed";
      try { localStorage.setItem(artistAlbumViewKey, artistAlbumView); } catch { /* Keep the session choice. */ }
      showAlbumView();
      if (previous !== "collapsed") renderLibrary();
    };
    order.onclick = () => {
      artistListSort = (artistListSort + 1) % 3;
      if (!$("albumSearch").value) renderLibrary();
      sync();
    };
    $("searchKind").onclick = () => {
      if (state.artistLetter) { state.artistLetter = ""; renderLibrary(); }
      const oldSearch = $(albumScope ? "albumSearch" : "artistSearch");
      if (oldSearch.value) {
        oldSearch.value = "";
        scheduleLibrarySearch(albumScope ? "album" : "artist", "");
      }
      albumScope = !albumScope;
      sync();
      $(albumScope ? "albumSearch" : "artistSearch").focus();
    };
    $("libraryHome").onclick = () => {
      if (state.artist && !home) return runAction(libraryDestination);
      if (phone()) { $("artistList").scrollTop = 0; return; }
      home = !home;
      libraryOpen = false;
      sync();
    };
    for (const kind of ["media","candidate"]) {
      const host = $(kind + "Column");
      place(host.querySelector("header"), kind + "FilterLock");
      place(host, kind + "Filter");
    }
    bindSheet();
    place($("taskOverview"), "overviewSection");
    $("overviewContent").prepend($("overviewScene"));
    place($("overviewScene"), query(".portrait-launch"), "overviewIdentity");
    place($("artistFacts"), "artistInfoRows");
    const footer = query(".overview-actions");
    place(footer, "artistFacts");
    footer.prepend($("artistFacts"));
    footer.before($("artistHighlights"));
    place($("artistHighlights"), "topSongs", "topGenres");
    place($("overviewContent"), "artistActions");
    $("overviewScene").after($("artistActions"));
    place($("overviewIdentity"), "artistSummary");
    place($("artistActions"), "similarArtists");
    $("artistActions").prepend($("similarArtists"));
    place($("artistLinks"), "artistArtEntry", "compReportButton");
    $("artistLinks").prepend($("artistArtEntry"));
    $("bannerBiography").onclick = () => {
      if (state.artistInfoExpanded && !window.getSelection()?.toString()) $("artistInfoToggle").click();
    };
    renderArtistInfoVisibility();
    renderOverviewSongsAndGenresVisibility();
    updateBiographyToggle();
    $("artistArtEntry").textContent = "Artist Art";
    $("artistArtEntry").setAttribute("aria-label", "Artist Art");
    const albumSort = extra(query(".overview-meta"), "Newest first ⌄", "albumOrder");
    albumSort.onclick = () => { albumOrder = (albumOrder + 1) % 3; sync(); };
    const list = extra(query(".overview-meta"), "☷", "albumListView");
    list.setAttribute("aria-label", "Toggle Album list");
    list.onclick = () => $("albumGrid").classList.toggle("list-view");
    place($("albumGrid").parentElement, "overviewRecent");
    place($("trackList"), "fallbackReport", "fallbackHelp");
    for (const id of ["allTracks", "needsArt", "coverMatch"]) {
      $(id).onclick = () => {
        state.compFilter = id;
        renderCompWorkspace(true);
        sync();
        $("fallbackReport").scrollTop = 0;
      };
    }
    $("trackSearch").oninput = () => {
      const outside = $("trackSteps").hidden;
      $("fallbackReport").scrollTop = 0;
      searchCompRows();
      if (state.compFilter !== "allTracks" && outside !== $("trackSteps").hidden) sync();
    };
    $("showTracks").onclick = () => {
      const open = $("taskReport").classList.toggle("show-tracks");
      setText($("showTracks"), open ? "Back to track" : "Tracks");
      placeReportActions();
      if (open) requestAnimationFrame(revealTrack);
    };
    $("skipTrack").onclick = () => {
      if (activeArtworkDecision()?.jobKind === "comp" && !state.pendingCompWrite && !state.writePending)
        runAction(() => submitQueuedDecision("b"));
    };
    $("findTrackArt").onclick = () => {
      const selection = currentCompSelectionScope();
      if (!selection || compReviewLocked()) return;
      runAction(() => activateCompTrackWork({
        artistId: selection.artist_id, albumId: selection.album_id, trackKey: selection.track_key,
        findArtwork: true,
      }));
    };
    place($("liveArtwork"), "review");
    const space = node("div");
    space.id = "coverSpace";
    const frame = query("#review .selected-frame-shell");
    frame.before(space);
    space.append(frame);
    $("liveArtwork").append($("outputLine"), $("artFit"), $("individualFiles"));
    place($("previewLine"), "compareButton");
    place($("taskCommit"), "embedBatchButton", "writeButton");
    place($("outputLine"), "upscaleButton");
    place($("taskChoices"), "musicbrainzReview", "candidateDock");
    $("taskChoices").append($("coverSliders"), $("sourceArea"), $("artInfo"));
    $("componentChoice").before($("candidateActions"));
    $("candidateDock").prepend($("candidateResultControls"));
    $("candidateGrid").before($("selectedArt"));
    place($("sourceArea"), "reviewChoice", "singleAlbumOverviewFacts");
    place($("candidateActions"), "musicbrainzButton", "uploadArtwork", "refreshArtist", "editArtist");
    $("uploadArtwork").after(candidateArtButton());
    place($("packageOptions"), "currentRadio", "unknownArtist", "themedPackaging");
    $("currentRadio").textContent = "Current Package";
    $("unknownArtist").textContent = "Unknown Artist";
    place(document.body, "embedView", "advancedDialog");
    place($("taskEditor"), "reviewSplitter", "candidateSplitter");
    for (const [id, pane] of [["tracksSplitter", "trackList"], ["albumsSplitter", "albumReviewList"]])
      installSplitter(id, "x", 1, () => $(pane).offsetWidth);
    installSplitter("fitSplitter", "y", 1, () => $("review").offsetHeight);
    for (const [id, delta] of [["previousAlbum", -1], ["nextAlbum", 1]])
      $(id).onclick = () => {
        const albums = albumReviewItems();
        const next = albums[albums.findIndex(a => a.id === state.album?.id) + delta];
        if (next) chooseAlbum(next.id);
      };
    artEditor.bind();
    sheet("");
  }
  function setText(el, value) { if (el.textContent !== value) el.textContent = value; }
  function revealTrack() {
    if (!mounted || task !== "report") return;
    const list = $("fallbackReport");
    const row = list.querySelector(".fallback-track.selected");
    if (!row || !row.offsetHeight) return;
    const bounds = list.getBoundingClientRect(), box = row.getBoundingClientRect();
    const pad = Math.min(80, (bounds.height - box.height) / 3);
    if (box.top < bounds.top) list.scrollTop += box.top - bounds.top - pad;
    else if (box.bottom > bounds.bottom) list.scrollTop += box.bottom - bounds.bottom + pad;
  }
  function hasAlbumPanel() {
    return task === "album" && state.libraryMode === "artists" && state.album && albumInCurrentArtistContext(state.album.id);
  }
  function albumReviewItems() {
    const albums = (state.artist?.albums || []).filter(a => !a.fallback && !["fallback", "misc-curated"].includes(a.library_group));
    const scan = state.jobs.find(job => job.id === state.reviewJobId && job.kind === "scan");
    const ids = scan?.payload?.album_ids;
    if (!ids?.length || !ids.includes(state.album?.id)) return albums;
    const byId = new Map(albums.map(a => [a.id, a]));
    return ids.map(id => byId.get(id)).filter(Boolean);
  }
  function albumReview(visible) {
    const pane = $("albumReviewList"), rows = $("albumReviewRows");
    pane.hidden = !visible;
    if (!visible) return;
    const albums = albumReviewItems();
    if (!albums.some(a => a.id === state.album.id)) { pane.hidden = true; return; }
    const completeRows = albums.map(a => !albumEmbedFailed(a.id) && albumArtworkIsComplete(a));
    const completed = completeRows.filter(Boolean).length;
    setText($("albumReviewArtist"), state.artist.name);
    setText($("albumReviewCount"), completed + " of " + albums.length + " albums complete");
    const meter = $("albumReviewProgress");
    if (meter.max !== albums.length) meter.max = albums.length;
    if (!meter.hasAttribute("value") || meter.value !== completed) meter.value = completed;
    const locked = !!(state.incomingAlbum || activeArtworkDecision() || state.writePending || state.queuedDecisionPending);
    albums.forEach((album, i) => {
      const selected = album.id === state.album.id;
      const item = rows.children[i] || node("button");
      const failed = albumEmbedFailed(album.id);
      const complete = completeRows[i];
      const status = failed ? "Embedding failed" : albumEmbedIsStaged(album.id) ? "Staged" : complete ? "Complete" :
        selected && state.album.embedded_meta?.save_existing_sha256 ? "Existing artwork" : "Pending";
      if (failed) {
        item.style.setProperty("--embed-frame", classificationColor("frame_error", "album_frame") || "transparent");
        item.style.setProperty("--embed-dot", classificationColor("dot_error", "album_dot") || "transparent");
      }
      const name = albumFileListName(album, state.artist);
      const signature = JSON.stringify([album.id, album.name, imageSource(albumTileSource(album, true)),
        selected, status, album.tracks, name.key, name.hex]);
      if (item.disabled !== (locked || selected)) item.disabled = locked || selected;
      if (item.dataset.signature === signature) return;
      item.dataset.signature = signature;
      item.setAttribute("aria-current", String(selected));
      item.classList.toggle("complete", complete);
      item.classList.toggle("embed-error", failed);
      item.title = album.name;
      item.onclick = () => chooseAlbum(album.id);
      const title = node("strong", "", album.name);
      setClassificationLabel(title, name.hex);
      item.replaceChildren(albumArtworkNode(album, "album-review-cover", "", "album-review-cover", false, item.querySelector("img")),
        title, node("small", "", status + " · " + album.tracks + (album.tracks === 1 ? " track" : " tracks")));
      if (!item.parentNode) rows.append(item);
    });
    while (rows.children.length > albums.length) rows.lastElementChild.remove();
    if (rows.dataset.selection !== state.album.id) {
      rows.dataset.selection = state.album.id;
      const active = rows.querySelector('[aria-current="true"]');
      if (active && active.offsetHeight) active.scrollIntoView({block:"nearest"});
    }
  }
  function albumTiles(host, albums, title) {
    const key = JSON.stringify(albums.map(a => [a.id, a.name, albumCardSource(a), imageSource(albumTileSource(a))]));
    if (host.dataset.items === key) return;
    host.dataset.items = key;
    host.replaceChildren();
    for (const album of albums) {
      const button = node("button", "recent-tile");
      button.type = "button";
      button.append(albumArtworkNode(album, "", album.name, "album-placeholder"),
        node("strong", "", album.name), node("small", "", title ? album.artist_name || "" : album.year || "—"));
      button.onclick = () => chooseAlbum(album.id);
      host.append(button);
    }
  }
  function browsing() {
    const artists = state.libraryMode === "artists";
    const byAlbum = !artists || albumScope;
    $("artistSearch").hidden = byAlbum;
    $("albumSearch").hidden = !byAlbum;
    $("searchKind").hidden = !artists;
    $("searchKind").disabled = false;
    setText($("searchKind"), byAlbum ? "Album ▾" : "Artist ▾");
    $("libraryListTitle").disabled = byAlbum;
    $("libraryListTitle").title = byAlbum ? "" : "Filter artists by first letter";
    $("sortList").hidden = !artists;
    $("albumChildren").hidden = byAlbum;
    setText($("sortList"), ["Sort  ⇅", "Name  ⇅", "Albums  ⇅"][artistListSort]);
    const albums = (state.artist?.albums || []).filter(item => artistFileListAlbum(item) && mediaMatches(item, "album", state.artist));
    const selected = state.album;
    if (selected?.id && task === "album" && !selected.fallback) {
      recent.delete(selected.id);
      recent.set(selected.id, {id: selected.id, cover: selected.cover, name: selected.name, year: selected.year,
        artist_name: selected.artist_name || state.artist?.name});
      if (recent.size > 8) recent.delete(recent.keys().next().value);
    }
    const available = [...recent.values()].reverse().filter(a => albums.some(item => item.id === a.id) ||
      !state.mediaExcludedStates.size && !state.artistQuery && !$("albumSearch").value);
    const tiles = available.length ? available : albums.slice(0,5).map(a => ({...a, artist_name: state.artist?.name}));
    $("recents").hidden = !artists || !tiles.length || !!state.artistQuery || !!state.artistLetter || !!$("albumSearch").value;
    setText(query("#recents h2"), available.length ? "Recently viewed" : "Albums");
    albumTiles(query("#recents .album-rail"), tiles, true);
    $("overviewRecent").hidden = !artists || phone() || !available.length;
    if (!phone()) albumTiles(query("#overviewRecent .album-rail"), available.slice(0, 5), true);
    if (home) {
      setText(query("#catalogHome h1"), available.length ? "Recently viewed" : state.artist?.name || "Media Library");
      albumTiles(query("#catalogHome .album-rail"), tiles.slice(0,4), true);
      albumTiles(query("#catalogHome .home-grid"), albums, false);
    }
    setText($("albumOrder"), ["Newest first ⌄", "Oldest first ⌄", "Album name ⌄"][albumOrder]);
    // Leave release order intact by default, including projected COMP Albums.
    // Alternate sorts only reorder cards within the original groups.
    const order = new Map();
    if (albumOrder && state.libraryMode === "albums" && !state.album) {
      completedVariousAlbums(albumOrder).forEach((item,i) => order.set(String(item.id),i));
    } else if (albumOrder && state.artist) {
      const group = item => albumPresentationGroup(item, state.artist);
      const sorted = artistOverviewAlbums(state.artist).sort((a,b) => group(a) - group(b) ||
        (albumOrder === 1 && (parseInt(a.year, 10) || 0) - (parseInt(b.year, 10) || 0)) || compareAlbumTitles(a,b));
      sorted.forEach((item,i) => order.set(String(item.id),i));
    }
    for (const row of $("albumGrid").children) row.style.order = order.get(row.dataset.albumId) ?? "";
  }

  function updateImage(id, src) {
    const item = $(id);
    item.hidden = !src;
    if (src && item.getAttribute("src") !== src) item.src = src;
  }
  function identity(track) {
    const artist = state.artist, album = state.album;
    const who = artist?.name || "";
    const list = root.dataset.library === "full";
    setText($("navTitle"), home || list || !artist && !album ? "Media Library" :
      {artist: "Artist Overview", art: "Artist Art", album: "Album Artwork", report: "Comp Report"}[task]);
    const prior = history.at(-1);
    setText($("backLabel"), home ? "Back" : task === "artist" || prior?.libraryOpen ? "Library" :
      phone() ? "Artist" : who || "Back");
    const count = artist?.albums?.length || 0;
    setText($("artistSummary"), artist ? [count + (count === 1 ? " album" : " albums"),
      (artist.genres || state.artistMetadata?.genres || []).slice(0,2).join?.(" · ")].filter(Boolean).join(" · ") : "");

    const report = task === "report";
    const name = report ? track ? compTrackTitle(track) : "" : task === "art" ? who : album?.name || "";
    const group = report && track && compReportGroups().find(g => g.id === (track.albumId || album?.id));
    const byline = group ? [track.artist, group.name].filter(Boolean).join(" · ") : task === "album" ? [album?.artist_name || who, album?.year].filter(Boolean).join(" · ") : "";
    setText($("taskTitle"), name);
    $("taskTitle").title = report ? track?.file || name : name;
    setText($("editorByline"), byline);
    const listAlbums = task === "album" ? albumReviewItems() : [];
    const idx = listAlbums.findIndex(a => a.id === album?.id);
    $("albumSteps").hidden = task !== "album" || idx < 0;
    setText(query("#albumSteps span"), (idx+1) + " of " + listAlbums.length);
    const locked = !!(state.incomingAlbum || activeArtworkDecision() || state.writePending || state.queuedDecisionPending);
    $("previousAlbum").disabled = locked || idx <= 0;
    $("nextAlbum").disabled = locked || idx + 1 >= listAlbums.length;
    updateImage("editorThumb", report ? track?.image : task === "art" ? artist?.portrait : null);
    if (report) {
      const scoped = state.compReportVisible;
      setText($("reportName"), scoped ? who : album?.name || "");
      updateImage("reportThumb", scoped ? artist?.portrait : album?.cover);
      $("reportSummary").hidden = !!track;
    } else $("trackSteps").hidden = true;
    $("skipTrack").hidden = !report || activeArtworkDecision()?.jobKind !== "comp" || !!state.pendingCompWrite;
    $("findTrackArt").hidden = !report || !track || compReviewLocked() || state.server?.mode !== "write";
    setText(query("#previewLine strong"), task === "art" ? (root.dataset.subject === "package" ? "Artist Package" :
      root.dataset.subject === "banner" ? "Banner" : "Portrait") : report ? "Track artwork" : ($("review").dataset.quality || "Album cover"));
    setText($("choicesHeading"), report ? "Track artwork" : task === "album" ? "Artwork sources" : "Cover options");
  }
  // Skip only advances an Album. Stop remains available even while reviewing
  // that Album, scrolling through a report or looking at the Queue.
  function stopAction() {
    if (typeof currentAlbumSearch === "function" && (currentAlbumSearch() || loadingSelectedRelease()))
      return stopCandidateWork;
    if (typeof singleAlbumReviewOpen === "function" && singleAlbumReviewOpen() && !state.writePending)
      return stopCandidateWork;
    if (artistArtworkActive() && state.artistArtSearch) return activateCandidateWork;
    if ((compReads.checks || compReads.preview) && !compReviewLocked()) return stopCompReads;
    if (state.launchActive || activeLaunchJobs().length ||
        ["scan","comp","direct-musicbrainz"].includes(activeArtworkDecision()?.jobKind)) return stopCandidateWork;
    return null;
  }
  const reviewUpscale = node("button", "review-upscale", "Upscale");
  reviewUpscale.type = "button";
  reviewUpscale.onclick = () => $("upscaleButton").click();
  let stopping = false;
  $("displayStop").addEventListener("click", async () => {
    const action = stopAction();
    if (!action || stopping || state.launchStopping) return;
    stopping = true;
    syncStop();
    try { await runAction(action); }
    finally { stopping = false; syncStop(); }
  });
  function placeReportActions() {
    const report = $("taskReport");
    // Keep a single action row. The compact Tracks view hides the editor footer.
    const summary = task !== "report" || !$("reportSummary").hidden;
    const footer = report.classList.contains("show-tracks") ? report : $("taskCommit");
    place(summary ? $("reviewNext").parentElement : footer, "reportActions");
    const allTracks = !summary && usesAllTracksEditor();
    const commit = $("taskCommit");
    commit.classList.toggle("all-tracks", allTracks);
    setText($("revertArt"), allTracks ? "Reset Art" : "Revert Art");
    // Keep the same navigation controls and filtered position. On compact
    // screens the Tracks list borrows the report actions from the editor.
    if (allTracks && footer === commit) {
      if ($("trackSteps").nextElementSibling !== $("writeButton"))
        commit.insertBefore($("trackSteps"), $("writeButton"));
      if ($("reportActions").nextElementSibling !== $("trackSteps"))
        commit.insertBefore($("reportActions"), $("trackSteps"));
    } else {
      place($("taskIdentity"), "trackSteps");
      if (!summary && footer === commit && $("reportActions").nextElementSibling)
        commit.append($("reportActions"));
    }
    syncReportWheel();
  }
  function syncStop() {
    const button = $("displayStop");
    const action = stopAction();
    button.disabled = stopping || state.launchStopping;
    button.hidden = !action && !button.disabled;
    const status = $("searchStatus");
    status.hidden = !action || button.disabled;
    button.title = state.artistArtSearch ? "Stop Artist Art search"
      : action === stopCompReads ? "Stop COMP checks and track preview"
      : task === "report" ? "Stop COMP processing" : "Stop Album processing";
    setText(button, button.disabled ? "STOPPING" : "STOP");
    if (status.hidden) return;
    if (action === stopCompReads) {
      setText(status, compReads.preview ? "Loading Art" : "Checking Art");
      return;
    }
    if (loadingSelectedRelease()) { setText(status, "Loading cover"); return; }
    if (task === "report") {
      const running = state.jobs.find(job => job.kind === "comp" && job.state === "running");
      const message = running?.progress?.message || "";
      const phase = /^(Searching MusicBrainz|MusicBrainz retry)/.test(message) ? "MusicBrainz"
        : message.startsWith("Checking track credits") ? "Checking credits"
        : message.startsWith("Verifying COMP artwork") ? "Verifying Art"
        : message.startsWith("Preparing COMP artwork") ? "Preparing Art"
        : message.startsWith("Embedding COMP artwork") || state.pendingCompWrite ? "Embedding" : "";
      if (phase) { setText(status, phase); return; }
    }
    const decision = activeArtworkDecision();
    const searching = state.artistArtSearch || findingAlbumArt() || compReviewSearching()
      || (decision?.search && currentAlbumSearch())
      || state.jobs.some(job => ownsBatch(job) && job.state === "running" &&
        (job.progress?.scan_preview || /^Searching artwork sources/i.test(job.progress?.message || "")));
    const waiting = decision || singleAlbumReviewOpen() || activeLaunchJobs().some(job => job.state === "waiting");
    setText(status, searching ? "Searching Art" : waiting ? "Review waiting" : "Processing");
  }
  // Only the reviewed Artist scan owns this transition. A background job
  // or an old completion must never take over a different editor.
  function ownsBatch(job) {
    return mounted && job?.kind === "scan" && job.id === state.reviewJobId &&
      state.artist && job.payload?.artist_id === state.artist.id &&
      !artistArtworkActive() && !state.compReportVisible && state.editorMode !== "fallback";
  }
  function renderAlbumProgress(progress) {
    const preview = progress?.scan_preview;
    const panel = $("arrivingArt");
    const grid = panel.querySelector("div");
    const items = preview?.images || [];
    panel.hidden = !items.length;
    // Clicking a validated download opens a draft, never a queue decision.
    if (grid.dataset.album !== (preview?.album_id || "")) {
      grid.replaceChildren();
      grid.dataset.album = preview?.album_id || "";
    }
    const seen = new Set(items.map(item => item.image));
    for (const tile of [...grid.children]) if (!seen.has(tile.dataset.image)) tile.remove();
    for (const item of items) {
      if ([...grid.children].some(tile => tile.dataset.image === item.image)) continue;
      const tile = node("figure");
      tile.dataset.image = item.image;
      const previewButton = node("button");
      previewButton.type = "button";
      previewButton.disabled = !preview.available?.some(c => c.image === item.image);
      previewButton.setAttribute("aria-label", "Preview and edit " + item.source + " artwork");
      previewButton.append(image(candidateTileSource(item.image), "", "", true));
      previewButton.onclick = () => runAction(() => openIncomingAlbum(preview.album_id, item.image));
      tile.append(previewButton, node("figcaption", "", item.source));
      grid.append(tile);
    }
    if (!progress) return;
    updateImage("batchPortrait", state.artist?.portrait);
    setText(query("#batchTransition h2"), state.artist?.name || state.album?.artist_name || "");
    const [text, ...album] = (progress.message || "Reviewing Albums…").split(" · ");
    const position = Number(progress.completed) + 1;
    const index = position <= progress.total ? "Album " + position + " of " + progress.total : "";
    setText($("batchAlbum"), [index, ...album].filter(Boolean).join(" · "));
    const sources = preview?.sources?.join(", ");
    setText(query("#batchTransition p"), sources ? text + " · " + sources : text);
  }
  function finishBatch(job) {
    if (!ownsBatch(job) || state.queuedDecision) return;
    if (job.state === "cancelled") { returnToArtist(); return; }
    if (job.state !== "done") return;
    if (state.editorMode === "album") {
      ++state.selectionRequest;
      ++state.searchRequest;
      cancelArtworkPreviewRender();
      clearFocusCandidates();
      resetFocusAdjustments();
      state.album = null;
      state.editorMode = "artist";
      state.workspace = "find";
      state.reviewCleared = false;
      renderAll();
    }
    showStaged();
  }
  function showStaged() {
    if (!mounted || home || libraryOpen) return;
    if (!$("embedView").open && state.jobs.some(item => item.kind === "embed-album" && item.state === "staged")) openStaging();
  }
  function openStaging(automatic = false) {
    guardBack();
    $("albumEmbedding").hidden = automatic !== true;
    renderQueue();
    if (!$("embedView").open) $("embedView").showModal();
  }
  function sync() {
    // A direct sync already covers mutations made before it. Keep observer
    // delivery in this turn so the editor is ready for the next interaction.
    observer?.takeRecords();
    if (!mounted) return;
    const decision = activeArtworkDecision();
    const advanced = $("advancedDialog");
    if (advanced.open && (advanced.review !== decision || advanced.selection !== state.selectionRequest)) advanced.close();
    const report = state.compReportVisible || state.editorMode === "fallback" && state.album;
    // Keep unrelated previews out of the filtered tabs without discarding edits.
    // An active decision always keeps its editor, even if the search changes.
    // Readback removes the current row from Needs art before the next prompt
    // arrives. Keep the editor mounted for the intervening queue polls.
    const advancing = report && (state.pendingCompWrite || state.queuedDecisionPending ||
      state.jobs.some(job => job.kind === "comp" && job.id === state.reviewJobId &&
        ["queued", "running", "waiting"].includes(job.state)));
    const outsideMatches = report && !advancing && state.compFilter !== "allTracks" && $("trackSteps").hidden && !decision;
    const track = outsideMatches ? null : state.compReportVisible ? state.compTrack : state.fallbackTrack;
    const active = report ? "report" : artistArtworkActive() ? "art" :
      state.editorMode === "album" && state.album ? "album" : "artist";
    const changed = task !== active;
    task = active;
    if (previousMode !== state.libraryMode) {
      if (previousMode) { history.length = 0; libraryOpen = true; home = false; }
      previousMode = state.libraryMode;
    }
    if (decision && decision.jobId !== previousDecision?.jobId) {
      $("embedView").close();
      libraryOpen = home = false;
    }
    previousDecision = decision;
    const listOnly = !state.artist && !state.album && !state.pendingAlbumSelection && !state.pendingArtistSelection;
    const front = !hasSide() && (libraryOpen || listOnly);
    const drawer = front && !phone() && !listOnly;
    const albumPanel = hasAlbumPanel();
    if (changed && (report || albumPanel)) reportSidebar = false;
    const side = hasSide() && (report || albumPanel ? reportSidebar : sidebar);
    const full = front && !drawer;
    const split = horizontal() && (phone() || current.width >= 960);
    setFlags({task, library:side ? "side" : front ? (drawer ? "drawer" : "full") : "closed",
      split, phone:phone(), home});
    // In stacked and short windows keep the preview in view by borrowing
    // the results space for the expanded controls.
    const fitHost = report || split && current.height > 600 ? $("artFit") : $("taskEditor");
    if ($("fitControls").parentElement !== fitHost) fitHost.append($("fitControls"));
    // A narrowed Desktop browser keeps its live status beside the brand.
    // Manual Apple profiles and touch devices use the Library brand instead.
    const desktopBar = prefs.profile === "auto" && phone() && !navigator.maxTouchPoints && !coarse.matches;
    const brandHost = desktopBar ? query(".app-header") : full ? $("navLeft") : $("libraryHead");
    if (brandHost.firstElementChild !== brand) brandHost.prepend(brand);
    $("taskBody").inert = drawer;
    $("taskBody").hidden = full || home;
    $("catalogHome").hidden = !home || full;
    $("catalogHome").inert = drawer;
    const onArtist = task === "artist" && state.artist && !full && !drawer && !home;
    const staging = $("displayQueue");
    if (onArtist && !stopAction()) place($("albumActions"), staging);
    else if (staging.parentElement !== $("workspaceControls")) $("workspaceControls").prepend(staging);
    const staged = state.jobs.filter(item => item.kind === "embed-album" && item.state === "staged").length;
    staging.classList.toggle("has-staged", staged > 0);
    staging.title = staged + " staged · Open embedding queue";
    staging.setAttribute("aria-label", "Staging · " + staged + " Albums staged");
    $("displayLibrary").setAttribute("aria-pressed", String(side || front));
    $("displayLibrary").hidden = full;
    $("displayBack").hidden = !home && !drawer && (listOnly || full && !history.length ||
      task === "artist" && !phone() && side && !history.length);
    $("displayBack").disabled = false;
    const scan = state.jobs.find(job => job.id === state.reviewJobId);
    const single = task === "album" && typeof currentAlbumSearch === "function" &&
      currentAlbumSearch() && albumSearchActivity.single;
    const between = !state.incomingAlbum && (single || ownsBatch(scan) && (["running", "queued"].includes(scan.state) ||
      scan.state === "waiting" && (!decision || decision.jobKind === "scan" &&
        (scan.decision || decision.context?.album_id !== state.album?.id))));
    $("batchTransition").hidden = !between;
    renderAlbumProgress(single && between ? {
      completed: 0, total: 1, scan_preview: albumSearchActivity.preview,
      message: (albumSearchActivity.message || albumSearchActivity.label) + " · " + state.album.name,
    } : between ? (scan.state === "running" ? scan.progress || {} : {}) : null);
    const biography = typeof launchspace !== "undefined" && launchspace.show() && task === "artist";
    const welcome = listOnly && state.libraryMode === "artists";
    const greeting = $("launchWelcome");
    const destination = full ? $("libraryHead") : $("taskBody");
    if (greeting.parentNode !== destination) destination.append(greeting);
    greeting.hidden = !welcome;
    $("launchBio").hidden = !biography;
    $("taskOverview").hidden = between || task !== "artist" || welcome || biography;
    // Keep Settings available when the Library (and its footer) is closed.
    const filterHost = report ? $("trackSearchBar") : side || full || drawer ? $("libraryTitle") : $("navRight");
    if ($("mediaFilterToggle").parentElement !== filterHost) {
      filterHost.insertBefore($("mediaFilterToggle"), filterHost === $("navRight") ? $("selectedQuality") : null);
    }
    const settingsHost = side || full || drawer ? $("libraryActions") : $("navRight");
    if ($("settingsButton").parentNode !== settingsHost) settingsHost.prepend($("settingsButton"));
    $("taskReport").hidden = !report;
    albumReview(albumPanel && !between && !side);
    $("taskEditor").hidden = between || task === "artist" || !!(report && !track);
    $("reportAdvancing").hidden = !(advancing && !track);
    const parent = report ? $("taskReport") : $("taskBody");
    if ($("taskEditor").parentElement !== parent) parent.append($("taskEditor"));
    syncStop();
    if ($("searchButton").textContent === "LAUNCH" && (task === "artist" || task === "art"))
      setText($("searchButton"), task === "artist" ? "Artist Albums" : "Find Images");
    // The same toolbar and source filters follow the active editor. Album
    // review keeps the three artwork actions above its local and online rows.
    const albumTools = task === "album";
    const heading = albumTools ? $("candidateActions") : $("choicesTitle");
    const filters = albumTools ? $("choicesTitle") : $("candidateDock");
    if ($("choicesHeading").parentNode !== heading) heading.prepend($("choicesHeading"));
    if ($("candidateResultControls").parentNode !== filters) filters.prepend($("candidateResultControls"));
    const searchHost = task === "artist" ? $("albumActions") : albumTools ? $("choicesTitle") : $("candidateActions");
    if (searchHost.firstElementChild !== $("searchButton")) searchHost.prepend($("searchButton"));
    if (albumTools && $("musicbrainzButton").nextElementSibling === $("uploadArtwork"))
      query("#candidateActions .candidate-art-open").after($("musicbrainzButton"));
    if (!albumTools && $("musicbrainzButton").nextElementSibling !== $("uploadArtwork"))
      $("uploadArtwork").before($("musicbrainzButton"));
    // The adaptive layout moves the portrait outside the original hero.
    $("overviewScene").hidden = !state.artist || state.editorMode === "fallback";
    $("artistActions").hidden = !state.artist || state.editorMode === "fallback";
    // Bulk staging belongs to the Artist. The queue only manages existing jobs.
    place(task === "album" && state.libraryMode === "albums" ? $("candidateActions") :
      $("artistFacts"), "embedAllAlbums");
    if (task === "artist") {
      if ($("albumActions").firstElementChild !== $("searchButton")) $("albumActions").prepend($("searchButton"));
    }
    setText($("upscaleButton"), "Apply Upscale");
    const options = $("packageOptions");
    if (split) {
      if (options.parentElement !== $("liveArtwork")) $("liveArtwork").append(options);
    } else if (options.parentElement !== $("taskChoices")) $("candidateActions").after(options);
    const keyHost = state.editorMode === "fallback" ? $("trackList") : query(".hero-lower");
    if ($("albumStatusKey").parentElement !== keyHost) {
      place(keyHost, query(".overview-meta"), "albumStatusKey");
      keyHost.prepend(query(".overview-meta"), $("albumStatusKey"));
    }
    const compactInfo = task !== "album";
    $("artInfo").hidden = !compactInfo;
    place(compactInfo ? $("artInfo") : $("review"), "artMetadata", "reviewExtra");
    if (task !== "artist") artEditor.sync(task);
    $("uploadArtwork").inert = !!state.incomingAlbum;
    identity(track);
    if (advancing && !track) $("reportSummary").hidden = true;
    if (full || side || drawer || home || task === "artist") browsing();
    else if (task === "album" && changed) browsing();
    const music = decision?.kind === "musicbrainz-results";
    setText($("musicbrainzButton"), report && decision?.context?.musicbrainz_back ? "MusicBrainz Results" : "MusicBrainz");
    $("taskChoices").classList.toggle("results", music);
    const actions = !report && music && query("#musicbrainzReview .musicbrainz-review-actions");
    if (actions) {
      if (actions.firstElementChild !== reviewUpscale) actions.prepend(reviewUpscale);
      reviewUpscale.disabled = $("upscaleButton").disabled;
    }
    $("candidateActions").hidden = music;
    const selected = state.libraryMode === "artists" && state.artist && selectedMedia(state.artist);
    setText($("mediaScope"), selected ? "Selected Artist · " + state.artist.name : "Media Library · No Artist selected");
    for (const button of $("mediaActions").children) {
      button.disabled = state.mediaFilterLocked;
      button.setAttribute("aria-pressed", String(button.textContent === sheetMode));
    }
    const key = report && track ? JSON.stringify([state.artist?.id, track.albumId || state.album?.id, track.key])
      : task === "album" ? state.album?.id : "";
    if (key && lastTrack !== key) {
      $("taskReport").classList.remove("show-tracks");
      setText($("showTracks"), "Tracks");
      $("taskChoices").scrollTop = $("liveArtwork").scrollTop = 0;
      if (report) requestAnimationFrame(() => requestAnimationFrame(revealTrack));
    }
    lastTrack = key;
    albumMotion.sync();
    placeReportActions();
    if (changed || music !== ($("taskChoices").dataset.music === "true")) {
      $("taskChoices").scrollTop = 0;
      $("taskChoices").dataset.music = String(music);
    }
    // Polls and candidate changes often leave every pane unchanged. Avoid
    // reading layout after DOM writes unless a geometry input changed.
    const geometry = JSON.stringify([current.width, current.height, current.id, current.mode,
      current.orientation, current.layout, desktopPanes, task, root.dataset.library,
      $("albumReviewList").hidden, $("taskEditor").hidden]);
    if (lastDimensions !== geometry) {
      dimensions();
      lastDimensions = geometry;
    }
  }
  function updateWorkspace({mode}, old) {
    lastDimensions = null;
    if (!mounted) {
      libraryOpen = !old && mode === "single";
      if (old) history.length = 0;
      mount();
    }
    if (mode !== "single" && old?.mode !== mode) {
      sidebar = true;
      libraryOpen = false;
    }
    sync();
    if (!old || old.mode !== mode) requestAnimationFrame(updateBiographyToggle);
  }
  observer = new MutationObserver(sync);
  for (const id of ["artistList", "candidateGrid", "selectedFrame", "fallbackReport", "mediaStatusChips", "albumGrid"])
    observer.observe($(id), {childList: true});
  observer.observe($("searchButton"), {childList: true});
  observer.observe($("musicbrainzReview"), {childList:true, attributes: true, attributeFilter: ["hidden"]});
  observer.observe($("upscaleButton"), {attributes:true, attributeFilter:["disabled"]});
  new MutationObserver(() => {
    if (mounted && $("workspaceDialog").open) guardBack();
  }).observe($("workspaceDialog"), {attributes: true, attributeFilter: ["open"]});
  window.addEventListener("popstate", () => {
    if (!mounted) return;
    if ($("originalArtwork")?.open) $("originalArtwork").close();
    else if ($("advancedDialog").open) $("advancedDialog").close();
    else if ($("artistLetters").open) $("artistLetters").close();
    else if ($("filterSheet").open) sheet("");
    else if ($("workspaceDialog").open) $("closeDialog").click();
    else if ($("embedView").open) $("embedView").close();
    else back();
    if (history.length || $("embedView").open || activeArtworkDecision() || $("workspaceDialog").open)
      window.history.pushState({splined: true}, "");
  });
  $("displayBack").addEventListener("click", () => {
    if (!home && !libraryOpen && state.artist && (state.jobs.some(ownsBatch) ||
        state.launchActive || state.artistArtSearch || task !== "artist" && $("backLabel").textContent === "Library"))
      return runAction(libraryDestination);
    back();
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && mounted && state.artistInfoExpanded && $("artistInfoToggle").offsetWidth &&
        !query("dialog[open]") && !$("taskBody").inert) {
      event.preventDefault();
      $("artistInfoToggle").click();
    }
  });
  $("displayQueue").addEventListener("click", openStaging);
  $("embedTab").addEventListener("click", openStaging);
  $("closeStaging").onclick = () => $("embedView").close();
  $("resumeArtistReview").addEventListener("click", () => $("embedView").close());
  $("displayLibrary").addEventListener("click", () => {
    if (hasSide() && (task === "report" || hasAlbumPanel())) reportSidebar = !reportSidebar;
    else if (hasSide()) sidebar = !sidebar;
    else libraryOpen = !libraryOpen;
    sync();
  });
  shell.addEventListener("click", event => {
    if (!mounted) return;
    if (event.target.closest("#collapseLibrary")) {
      event.stopPropagation();
      if (hasSide() && (task === "report" || hasAlbumPanel())) reportSidebar = false;
      else if (hasSide()) sidebar = false;
      else libraryOpen = false;
      sync();
    } else if (event.target.closest(".group-toggle")) {
      requestAnimationFrame(() => {
        if (mounted && current.mode === "single" && current.width < 700) $("taskChoices").scrollTop = 0;
      });
    }
  }, true);

  const position = node("button", "minor-button touch-action", "Drag to position");
  position.type = "button";
  position.setAttribute("aria-pressed", "false");
  position.addEventListener("click", () => {
    const enabled = shell.classList.toggle("touch-position");
    position.setAttribute("aria-pressed", String(enabled));
    position.textContent = enabled ? "Done positioning" : "Drag to position";
  });
  $("fitmentGroup").after(position);
  let frame;
  function schedule() {
    if (frame) return;
    frame = requestAnimationFrame(() => { frame = null; update(); });
  }
  for (const media of [coarse, fine, hover]) media.addEventListener("change", schedule);
  window.addEventListener("resize", schedule);
  window.visualViewport?.addEventListener("resize", schedule);
  window.visualViewport?.addEventListener("scroll", schedule);
  // Let the keyboard finish closing before reclassifying a height-only resize.
  document.addEventListener("focusout", () => setTimeout(schedule, 300));
  update();
  function written(taskName, request) {
    if (!mounted || task !== taskName || request !== state.selectionRequest ||
        libraryOpen || home || activeArtworkDecision() || state.launchActive) return;
    // Only Artist Albums advances its queue. A standalone save keeps the
    // current album and its previous/next navigation in place.
    if (taskName === "album") {
      drafts.delete(editKey());
      // WebKit can render the saved cover before the write lock clears.
      // Refresh the album list and navigation after releasing it.
      sync();
      return;
    }
    if (!state.artist) return;
    let index = history.length - 1;
    while (index >= 0 && history[index].task === "album" && history[index].artist === state.artist.id) index--;
    if (history[index]?.task === "artist" && history[index].artist === state.artist.id &&
        !history[index].libraryOpen && !history[index].home) {
      history.length = index + 1;
      back();
    }
  }
  function finishCompResults(scope = null, keepEditor = false) {
    if (!mounted || task !== "report" || activeArtworkDecision()) return false;
    const current = currentCompSelectionScope();
    if (scope && (!current || current.artist_id !== scope.artist_id ||
        current.album_id !== scope.album_id || current.track_key !== scope.track_key)) return false;
    const groups = compReportGroups();
    const {complete} = compReportProgress(groups);
    const selected = current && groups.find(g => g.id === current.album_id)?.tracks.find(t => t.key === current.track_key);
    // Keep the verified Artist track in view when it leaves a filtered list
    // and there is no next prompt. Preserve the other tracks' classifications.
    if (keepEditor && scope?.artist_id && selected && state.compFilter !== "allTracks" && compTrackVerified(selected)) {
      state.compFilter = "allTracks";
      renderCompWorkspace();
      sync();
    }
    if (keepEditor && scope && selected && state.compFilter === "allTracks") return complete;
    // A single-track review can finish while other albums still need work.
    // Retire its write target while keeping the report and its position.
    if (!complete && !(selected && compTrackVerified(selected))) return false;
    if (state.compReportVisible) {
      ++state.compTrackRequest;
      state.compTrack = null;
      state.compPreviewMode = false;
    } else {
      ++state.fallbackTrackRequest;
      state.fallbackTrack = null;
      state.fallbackPreviewMode = false;
    }
    if (complete && state.compFilter === "needsArt") state.compFilter = "allTracks";
    state.compUpload = null;
    state.upscalePreview = null;
    renderHero(); renderPanes(); renderReview();
    sync();
    return complete;
  }
  function showLaunchArtist() { libraryOpen = false; sync(); }
  return {settings, sync, syncStop, showLaunchArtist, ownsBatch, returnToArtist, enter, resumeEdit, written, finishBatch, finishCompResults, showStaged, openStaging, sheet, adaptive: () => mounted, resizePane, savePanes: () => persist()};
})();
