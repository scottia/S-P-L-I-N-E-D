// Browser presentation only. Never include this key in Settings or browser backups.
const displayProfiles = (() => {
  const key = "splined.browser-preview.display.v1";
  const names = {
    auto: "Automatic (Recommended)", desktop: "Desktop — Standard",
    ipad11: "iPad Pro — 11-inch", ipad13: "iPad Pro — 13-inch", phone: "iPhone Pro Max",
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
      for (const pane of ["library", "review", "candidates"]) {
        if (Number.isFinite(saved?.[pane])) layout[pane] = clamp(saved[pane], 160, 620);
      }
    }
    return prefs;
  }

  function detect({width, height, touch, coarse, hover, fine, dpr}) {
    if (width < 600 || (width < 1060 && height < 540)) return "phone";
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
    const single = id === "phone" || width < 700 || (width < 1060 && previous.height < 540);
    const adaptive = single || id !== "desktop" || width < 1000 || previous.height < 540 || layout.orientation === "portrait";
    const mode = !adaptive ? "desktop" : single ? "single"
      : orientation === "landscape" && width >= 1000 ? "wide" : "drawer";
    return {id, layout, automatic, width, height, physical, orientation, mode};
  }

  function update() {
    const old = current;
    current = measure();
    const {id, width, height, physical, orientation, mode, layout} = current;
    const reflow = old && (old.mode !== mode || old.orientation !== orientation || old.id !== id);
    if (reflow) SCROLL_SURFACES.forEach(rememberScroll);
    Object.assign(root.dataset, {profile: id, layout: mode, orientation, density: layout.density});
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
    info.append(node("h3", "", "Display Profile"), status);
    header.append(info);
    const fields = node("div", "settings-fields");
    panel.append(header, fields);
    const controls = node("div", "display-options");
    fields.append(controls);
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

    const button = node("button", "display-selected", "▣  Display Profile");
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
  let libraryOpen = false, queueOpen = false, mounted = false, sidebar = true;
  let task = "", lastTrack = "", sheetMode = "", returning = false;
  let previousMode, previousDecision;
  const origins = new Map();
  const extras = [];
  const mobileOnly = $("taskLayout").content.cloneNode(true);
  const parts = [...mobileOnly.children];
  // Move the original controls, including their bindings and any open inputs.
  // Markers also restore siblings in their exact original order on Desktop.
  function place(host, ...items) {
    for (const item of items) {
      const el = typeof item === "string" ? $(item) : item;
      if (el.parentNode === host) continue;
      if (!origins.has(el)) {
        const origin = document.createComment("desktop");
        el.before(origin);
        origins.set(el, origin);
      }
      host.append(el);
    }
  }
  function extra(host, label, id) {
    const button = node("button", "minor-button", label);
    button.type = "button";
    button.id = id;
    host.append(button);
    extras.push(button);
    return button;
  }

  // History holds presentation references to the selection, never a library,
  // request generation, queued nonce, write payload or server job snapshot.
  const focusFields = [
    "artist", "artistMetadata", "album", "compAlbums", "compGroups", "compTrack",
    "fallbackTracks", "fallbackTrack", "fallbackPreviewOnly", "fallbackPreviewMode",
    "compReportVisible", "compPreviewMode", "compPendingOnly", "compCollapsed",
    "fallbackReportExpanded", "fallbackHelpExpanded", "artistInfoExpanded",
    "overviewSongsAndGenresVisible", "editorMode", "workspace", "mediaSelected",
    "artistBatchDefaultId", "fallbackTrackSelection", "mediaExcludedStates",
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
      task, libraryOpen, queueOpen, sidebar, scroll: offsets(), mode: state.libraryMode,
      artist: state.artist?.id, album: state.album?.id || track?.albumId, track: track?.key,
      category: state.libraryCategory, search: [$("artistSearch").value, $("albumSearch").value],
      focus: capture(focusFields), edits: capture(editFields), query: $("candidateSearch").value,
    };
  }
  function remember() {
    history.push(snapshot());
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
    keepDraft();
    remember();
    libraryOpen = queueOpen = false;
    if (current.id === "ipad11" && next !== "artist") sidebar = false;
    if (next === "album" || next === "art") {
      $("taskChoices").scrollTop = 0;
      $("candidateGrid").scrollLeft = 0;
      for (const toggle of document.querySelectorAll(".group-toggle")) {
        $(toggle.dataset.group + "Group").hidden = true;
        toggle.querySelector("b").textContent = "+";
      }
    }
    if (next === "artist") $("taskOverview").scrollTop = 0;
    if (next !== "report") lastTrack = "";
    sync();
  }
  function restoreEdit(saved) {
    Object.assign(state, saved.edits);
    $("candidateSearch").value = saved.query;
    updateSourceCounts(state.editorMode === "artist" ? "artist" : "cover", state.candidates);
  }
  function resumeEdit() {
    if (!mounted) return;
    const key = editKey(), saved = drafts.get(key);
    if (!saved) return;
    drafts.delete(key);
    restoreEdit(saved);
    restoreOffsets(saved.scroll.filter(([id]) => ["taskChoices", "candidateGrid"].includes(id)));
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

  function back() {
    if (queueOpen || libraryOpen) {
      if (queueOpen) queueOpen = false;
      else libraryOpen = false;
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
      ++state.compTrackRequest; ++state.fallbackTrackRequest; ++state.compReportRequest;
      state.artistArtSearch?.abort();
      state.artistArtSearch = null;
      state.compReportLoading = false;
      state.compReportSwap = null;
      state.compThumbnailPreview = null;
      const sameArtist = state.artist?.id === prior.artist;
      const latest = sameArtist ? {artist: state.artist, artistMetadata: state.artistMetadata} : {};
      const filters = state.mediaFilterLocked ? state.mediaExcludedStates : prior.focus.mediaExcludedStates;
      Object.assign(state, prior.focus, latest, {mediaExcludedStates: filters});
      state.libraryCategory = prior.category;
      restoreEdit(prior);
      sidebar = prior.sidebar;
      libraryOpen = prior.libraryOpen;
      queueOpen = prior.queueOpen;
      for (const [i, id] of ["artistSearch", "albumSearch"].entries()) {
        if ($(id).value === prior.search[i] || state.mediaFilterLocked) continue;
        $(id).value = prior.search[i];
        scheduleLibrarySearch(i ? "album" : "artist", prior.search[i]);
      }
      renderAll();
      sync();
      restoreOffsets(prior.scroll);
    } finally { returning = false; }
  }

  function dimensions() {
    if (current.mode !== "wide") {
      shell.style.removeProperty("--tablet-review");
      return;
    }
    const {layout, id} = current;
    const left = clamp(layout.library ?? (id === "ipad13" ? 278 : 246), 222, Math.min(410, shell.clientWidth - 754));
    const right = clamp(layout.review ?? (id === "ipad13" ? 470 : 390), 322,
      Math.min(620, shell.clientWidth - (sidebar ? left : 0) - 364));
    shell.style.setProperty("--tablet-library", left + "px");
    shell.style.setProperty("--tablet-review", right + "px");
  }
  function resizePane(id, size) {
    if (current.mode !== "wide") return;
    const name = id === "librarySplitter" ? "library" : "review";
    current.layout[name] = Math.round(size);
    dimensions();
    current.layout[name] = parseInt(shell.style.getPropertyValue("--tablet-" + name), 10);
  }
  new ResizeObserver(dimensions).observe(shell);

  function sheet(kind) {
    const media = kind === "media", dialog = $("filterSheet");
    $("filterTitle").textContent = media ? "Media Filter" : "Candidate Filter";
    $("mediaScope").hidden = $("mediaActions").hidden = !media;
    for (const name of ["media", "candidate"]) {
      const open = name === kind;
      $(name + "Filter").hidden = !open;
      $(name + "FilterLock").hidden = !open;
      const toggle = $(name + "FilterToggle");
      toggle.setAttribute("aria-expanded", String(open));
      toggle.querySelector("b").textContent = open ? "−" : "+";
      toggle.classList.toggle("active", open);
    }
    sheetMode = "";
    sync();
    if (kind && !dialog.open) dialog.showModal();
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

  function mount() {
    mounted = true;
    shell.append(...parts);
    // The file list, overview, report and review have separate reading orders.
    // No control is cloned, and every command still has one handler.
    place(query(".display-nav"), "settingsButton");
    $("libraryBody").prepend($("listSearch"));
    place($("listSearch"), query('label[for=artistSearch]'), "artistSearch",
      query('label[for=albumSearch]'), "albumSearch");
    $("libraryBody").append($("libraryActions"));
    place($("libraryActions"), "fullscreenButton", "themeButton", "aboutButton", "helpButton");
    place($("filterSheet").querySelector("header"), "mediaFilterLock", "candidateFilterLock");
    place($("filterSheet"), "mediaFilter", "candidateFilter");
    bindSheet();
    place($("taskOverview"), "overviewSection");
    $("overviewIdentity").after($("artistActions"));
    place($("artistActions"), "artistArtEntry", "compReportButton", "embedAllAlbums");
    $("artistArtEntry").textContent = "Artist Art";
    place($("trackList"), "fallbackReport", "fallbackHelp");
    const findings = node("div", "findings-toggle");
    const caption = node("span", "", "Candidate Findings");
    findings.append(caption);
    extras.push(findings);
    place($("liveArtwork"), "paneGrid", "review");
    place($("taskCommit"), "writeButton", "embedBatchButton");
    place($("adjustmentBar"), "upscaleButton", "themedPackaging");
    place($("taskChoices"), query(".enhancements"), "musicbrainzReview", "candidateDock", "candidateFindings");
    $("taskChoices").insertBefore($("candidateActions"), $("candidateDock"));
    $("taskChoices").append(findings);
    place(findings, "toggleCandidateFindings");
    place($("taskChoices"), "reviewChoice", "singleAlbumOverviewFacts");
    const quality = node("span", "task-quality");
    quality.id = "taskQuality";
    $("selectedQuality").before(quality);
    extras.push(quality);
    place($("candidateActions"), $("candidateFilterToggle").parentElement, "compareButton",
      "musicbrainzButton", "uploadArtwork", "clearBypassButton");
    const original = node("img");
    original.id = "trackOriginal";
    original.alt = "Current embedded image";
    $("taskIdentity").prepend(original);
    extras.push(original);
    const bypass = extra($("candidateActions"), "BYPASS", "taskBypass");
    bypass.dataset.processingControl = "";
    bypass.onclick = () => runAction(() => changeAlbumBypass(true));
    place($("taskCommit"), "overrideNotice");
    place(shell, "embedView");
    place($("taskEditor"), "reviewSplitter");
    const all = extra($("candidateActions"), "All candidates", "allComponents");
    all.onclick = () => {
      all.setAttribute("aria-pressed", String(all.getAttribute("aria-pressed") !== "true"));
      sync();
    };
    for (const [id, label] of [["currentRadio", "Current Package"], ["artistRadio", "Artist Image"], ["bannerRadio", "Artist Banner"]])
      $(id).textContent = label;
    $("resetEnhancements").textContent = "Reset";
    query('[data-group=filters]').firstChild.textContent = "Enhancements ";
    sheet("");
  }
  function unmount() {
    sheet("");
    mounted = false;
    $("mediaStatusChips").removeEventListener("click", disposition, true);
    for (const id of ["artistArtEntry", "currentRadio", "artistRadio", "bannerRadio", "resetEnhancements"])
      $(id).textContent = "";
    query('[data-group=filters]').firstChild.textContent = "🎛 Filters ";
    for (const id of ["mediaFilterLock", "candidateFilterLock"]) $(id).hidden = false;
    for (const [el, origin] of origins) origin.replaceWith(el);
    origins.clear();
    extras.splice(0).forEach(el => el.remove());
    parts.forEach(el => el.remove());
    $("embedView").hidden = state.workspace !== "embed";
    mobileOnly.append(...parts);
    // The template retains its elements between profile changes.
    library.inert = false;
    delete root.dataset.task;
    delete root.dataset.library;
    delete root.dataset.queue;
    delete root.dataset.columns;
  }
  function setText(el, value) { if (el.textContent !== value) el.textContent = value; }
  function revealTrack() {
    if (!mounted || task !== "report" || queueOpen) return;
    // A probe can replace every row between selection and paint. Resolve
    // the selected row here, after the authoritative report has rendered.
    const row = $("fallbackReport").querySelector(".fallback-track.selected");
    if (!row) return;
    if (current.mode === "wide") row.scrollIntoView({block: "nearest"});
    else {
      const report = $("taskReport");
      const focus = current.height < 540 ? $("taskEditor") : row;
      report.scrollTop += focus.getBoundingClientRect().top - report.getBoundingClientRect().top;
    }
  }
  function sync() {
    if (!mounted) return;
    const wide = current.mode === "wide";
    const decision = activeArtworkDecision();
    const report = state.compReportVisible || state.editorMode === "fallback" && state.album;
    const track = state.compReportVisible ? state.compTrack : state.fallbackTrack;
    const artist = !report && artistArtworkActive();
    const active = report ? "report" : artist ? "art" :
      state.editorMode === "album" && state.album ? "album" : "artist";
    const changed = task !== active;
    task = root.dataset.task = active;
    if (previousMode !== state.libraryMode) {
      if (previousMode) { history.length = 0; libraryOpen = true; }
      previousMode = state.libraryMode;
    }
    if (decision && decision !== previousDecision && decision.jobId !== previousDecision?.jobId) {
      queueOpen = libraryOpen = false;
    }
    previousDecision = decision;
    const listOnly = (!state.artist && !state.album && !state.pendingAlbumSelection && !state.pendingArtistSelection);
    const front = !wide && (libraryOpen || listOnly);
    const drawer = front && current.mode === "drawer" && !listOnly;
    root.dataset.library = wide ? (sidebar ? "side" : "closed") : front ? (drawer ? "drawer" : "full") : "closed";
    root.dataset.queue = String(queueOpen);
    $("taskBody").inert = drawer || queueOpen;
    $("taskBody").hidden = queueOpen || (front && !drawer);
    $("embedView").hidden = !queueOpen;
    $("displayQueue").setAttribute("aria-pressed", String(queueOpen));
    $("displayLibrary").setAttribute("aria-pressed", String(!queueOpen && (wide ? sidebar : front)));
    $("displayBack").disabled = !queueOpen && (listOnly || (front && !history.length && task === "artist" && !drawer)
      || (!front && !history.length && wide && task === "artist"));
    $("listSearch").classList.toggle("albums-only", state.libraryMode !== "artists");
    $("taskOverview").hidden = task !== "artist";
    $("taskReport").hidden = !report;
    $("taskEditor").hidden = task === "artist" || (report && !track);
    const parent = report ? $("taskReport") : $("taskBody");
    if ($("taskEditor").parentElement !== parent) parent.append($("taskEditor"));
    const launchHost = task === "artist" ? $("artistActions") : $("taskIdentity");
    if ($("searchButton").parentElement !== launchHost) place(launchHost, "searchButton");
    if (task === "artist") $("artistActions").hidden = !state.artist;
    const singleAlbum = task === "album" && state.libraryMode === "albums";
    place(singleAlbum ? $("candidateActions") : $("artistActions"), "embedAllAlbums");
    const keyHost = state.editorMode === "fallback" ? $("trackList") : query(".hero-lower");
    if ($("albumStatusKey").parentElement !== keyHost) {
      place(keyHost, query(".overview-meta"), "albumStatusKey");
      keyHost.prepend(query(".overview-meta"), $("albumStatusKey"));
    }
    const who = state.artist?.name || "";
    const album = state.album;
    const scope = state.compReportVisible ? who + " · Artist COMP Report" : (album?.name || "") + " · Full Album COMP Report";
    setText($("reportScope"), scope);
    const title = report ? track?.file || scope : artist ? who + " · Artist Art"
      : [album?.artist_name || who, album?.name].filter(Boolean).join(" · ");
    const original = $("trackOriginal");
    original.hidden = !report || !track?.image;
    if (!original.hidden && original.getAttribute("src") !== track.image) original.src = track.image;
    setText($("taskTitle"), title);
    $("taskTitle").title = title;
    const music = decision?.kind === "musicbrainz-results";
    $("taskChoices").classList.toggle("results", music);
    setText($("taskQuality"), $("review").dataset.quality || "");
    $("taskEditor").classList.toggle("live-stop", $("searchButton").textContent === "STOP PROCESS");
    $("taskChoices").classList.toggle("show-findings", $("toggleCandidateFindings").disabled);
    $("taskChoices").classList.toggle("single-album", state.libraryMode === "albums");
    $("candidateActions").hidden = music;
    $("taskBypass").hidden = task !== "album" || album?.status === "bypassed";
    $("taskBypass").disabled = state.server?.mode !== "write" || !!decision || state.writePending || !album;
    const role = artist && state.radioArtist !== state.radioBanner ? (state.radioArtist ? "artist" : "banner") : "";
    const all = $("allComponents");
    if (changed) all.setAttribute("aria-pressed", "false");
    all.hidden = !role;
    const grid = $("candidateGrid");
    grid.dataset.component = all.getAttribute("aria-pressed") === "true" ? "" : role;
    for (const [id, selected] of [["currentRadio", state.radioCurrent], ["artistRadio", state.radioArtist], ["bannerRadio", state.radioBanner]])
      $(id).setAttribute("aria-pressed", String(!!selected));
    const selected = state.libraryMode === "artists" && state.artist && selectedMedia(state.artist);
    setText($("mediaScope"), selected ? "Selected Artist · " + who : "Media Library · No Artist selected");
    for (const button of $("mediaActions").children) {
      button.disabled = state.mediaFilterLocked;
      button.setAttribute("aria-pressed", String(button.textContent === sheetMode));
    }
    const key = report && track ? JSON.stringify([state.artist?.id, track.albumId || album?.id, track.key, decision?.nonce]) : "";
    if (key && lastTrack !== key) requestAnimationFrame(() => requestAnimationFrame(revealTrack));
    lastTrack = key;
    if (changed || music !== ($("taskChoices").dataset.music === "true")) {
      $("taskChoices").scrollTop = 0;
      $("taskChoices").dataset.music = String(music);
    }
    dimensions();
  }

  function updateWorkspace({mode}, old) {
    if (mode === "desktop") {
      if (mounted) {
        unmount();
        if (shell.clientWidth) { restoreLayout(); fitReviewToViewport(); }
      }
      return;
    }
    if (!mounted) {
      libraryOpen = !old && mode === "single";
      queueOpen = state.workspace === "embed";
      if (old) history.length = 0;
      mount();
    }
    if (mode === "wide" && old?.mode !== mode) {
      sidebar = current.id !== "ipad11" || !["album", "art", "report"].includes(task);
      libraryOpen = false;
    }
    sync();
    if (!old || old.mode !== mode) requestAnimationFrame(updateBiographyToggle);
  }
  const observer = new MutationObserver(sync);
  for (const id of ["artistList", "candidateGrid", "selectedFrame", "fallbackReport", "mediaStatusChips", "albumGrid"])
    observer.observe($(id), {childList: true});
  observer.observe($("searchButton"), {childList: true});
  observer.observe($("musicbrainzReview"), {attributes: true, attributeFilter: ["hidden"]});
  $("displayBack").addEventListener("click", back);
  $("displayQueue").addEventListener("click", () => {
    queueOpen = !queueOpen;
    if (queueOpen) renderQueue();
    sync();
  });
  $("displayLibrary").addEventListener("click", () => {
    if (current.mode === "wide") sidebar = queueOpen || !sidebar;
    else libraryOpen = queueOpen || !libraryOpen;
    queueOpen = false;
    sync();
  });
  shell.addEventListener("click", event => {
    if (!mounted) return;
    if (event.target.closest("#collapseLibrary")) {
      event.stopPropagation();
      if (current.mode === "wide") sidebar = false;
      else libraryOpen = false;
      sync();
    } else if (event.target.closest(".fallback-close") && history.length) {
      event.stopPropagation();
      back();
    } else if (task === "report" && event.target.closest(".candidate-image-button,.musicbrainz-release-row")) {
      revealTrack();
    } else if (event.target.closest(".group-toggle")) {
      requestAnimationFrame(() => {
        if (mounted && current.mode === "single" && current.width < 700) $("taskChoices").scrollTop = 0;
      });
    } else if (event.target.closest("#resumeArtistReview")) {
      queueOpen = false;
      sync();
    } else if (event.target.closest("#currentRadio,#artistRadio,#bannerRadio")) {
      $("allComponents").setAttribute("aria-pressed", "false");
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
  function syncBrowserTheme() {
    const color = getComputedStyle(root).getPropertyValue("--window").trim();
    if (color) document.querySelector('meta[name="theme-color"]').content = color;
  }
  new MutationObserver(syncBrowserTheme).observe(root, {attributes: true, attributeFilter: ["data-theme"]});
  syncBrowserTheme();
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
  return {settings, enter, resumeEdit, sheet, adaptive: () => current.mode !== "desktop", resizePane, savePanes: () => persist()};
})();
