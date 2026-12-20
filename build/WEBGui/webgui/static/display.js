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

  // Adaptive tracks never write the desktop inline dimensions. Bound both axes
  // against the actual workspace, including the current status/header height.
  const shell = workspaceElement;
  const panes = {librarySplitter: "library", reviewSplitter: "review", candidateSplitter: "candidates"};
  const history = [];
  let panel = "main", previousWorkspace = state.workspace, artworkTab = "find";
  function dimensions(changing) {
    if (current.mode !== "wide") return;
    const {layout, id} = current, large = id === "ipad13";
    const budget = shell.clientWidth - 410;
    let library = layout.library ?? (large ? 258 : 226);
    let review = layout.review ?? (large ? 350 : 284);
    if (changing === "library") library = Math.min(library, budget - review);
    library = clamp(library, 220, Math.min(budget - 260, 420));
    review = clamp(review, 260, Math.min(budget - library, 520));
    const dock = clamp(layout.candidates ?? (large ? 254 : 218), 180, shell.clientHeight - 310);
    for (const [name, px] of Object.entries({library, review, dock}))
      shell.style.setProperty("--tablet-" + name, Math.round(px) + "px");
  }
  function resizePane(id, size) {
    if (current.mode !== "wide") return;
    current.layout[panes[id]] = Math.round(size);
    dimensions(panes[id]);
    const css = shell.style;
    current.layout[panes[id]] = parseInt(css.getPropertyValue("--tablet-" +
      (id === "candidateSplitter" ? "dock" : panes[id])), 10);
  }

  function syncNavigation() {
    const queue = state.workspace === "embed";
    if (!queue) artworkTab = state.workspace;
    if ((state.workspace !== previousWorkspace && panel !== "library")
        || (panel === "candidates" && $("candidateDock").hidden) || (panel === "review" && $("review").hidden)) {
      panel = "main";
    }
    previousWorkspace = state.workspace;
    root.dataset.panel = panel;
    const wide = current.mode === "wide";
    $("displayBack").disabled = !history.length;
    $("displayFocus").hidden = !wide || queue;
    $("displayFocus").setAttribute("aria-pressed", String(shell.classList.contains("display-focus")));
    $("displayCandidates").hidden = $("candidateDock").hidden;
    $("displayReview").hidden = $("review").hidden;
    $("displayMain").textContent = queue ? "Processing" : state.workspace === "enhance" ? "Enhance"
      : !$("musicbrainzReview").hidden ? "Results" : "Overview";
    shell.querySelector(".work-area").inert = current.mode === "drawer" && panel === "library";
    const active = {Library: panel === "library" || (wide && panel === "main" && !shell.classList.contains("display-hide-library")),
      Artwork: !queue && panel !== "library", Queue: queue && panel === "main",
      Main: panel === "main", Candidates: panel === "candidates", Review: panel === "review"};
    for (const [id, pressed] of Object.entries(active)) $("display" + id).setAttribute("aria-pressed", String(pressed));
  }
  function updateWorkspace({mode}, old) {
    if (old?.mode === mode && old.id === current.id && old.orientation === current.orientation) {
      dimensions();
      return;
    }
    if (mode === "desktop") {
      shell.querySelector(".work-area").inert = false;
      if (old && shell.clientWidth) { restoreLayout(); fitReviewToViewport(); }
    } else {
      dimensions();
      syncNavigation();
    }
    requestAnimationFrame(updateBiographyToggle);
  }
  new ResizeObserver(() => dimensions()).observe(shell);
  const views = new MutationObserver(() => {
    if (current.mode !== "desktop") syncNavigation();
  });
  for (const id of ["enhanceView", "embedView", "candidateDock", "review", "musicbrainzReview"])
    views.observe($(id), {attributes: true, attributeFilter: ["hidden"]});

  function remember() {
    const scroll = ["artistList", "hero", "albumGrid", "findView", "enhanceView", "embedView", "candidateGrid", "review"]
      .map(id => $(id)).filter(el => el.clientWidth).map(el => [el, el.scrollTop, el.scrollLeft]);
    history.push({panel, workspace: state.workspace, scroll, selection: state.selectionRequest});
    if (history.length > 24) history.shift();
  }
  function visit(next, tab = state.workspace, back = false) {
    if (panel === next && tab === state.workspace && !back) return;
    if (!back) remember();
    if (tab !== state.workspace) $(tab + "Tab").click();
    previousWorkspace = state.workspace;
    panel = next;
    syncNavigation();
    requestAnimationFrame(updateBiographyToggle);
  }
  $("displayBack").addEventListener("click", () => {
    const last = history.pop();
    if (!last) return;
    visit(last.panel, last.workspace, true);
    requestAnimationFrame(() => requestAnimationFrame(() => {
      for (const [el, top, left] of last.scroll) {
        if (el.id === "artistList" || last.selection === state.selectionRequest) el.scrollTo(left, top);
      }
    }));
  });
  $("displayLibrary").addEventListener("click", () => {
    if (current.mode === "wide") {
      if (panel === "main") shell.classList.toggle("display-hide-library");
      else shell.classList.remove("display-hide-library");
      panel = "main";
      syncNavigation();
    } else visit(panel === "library" ? "main" : "library");
  });
  $("displayArtwork").addEventListener("click", () => visit("main", artworkTab));
  $("displayQueue").addEventListener("click", () => visit("main", "embed"));
  $("displaySettings").addEventListener("click", () => $("settingsButton").click());
  $("displayMain").addEventListener("click", () => visit("main"));
  $("displayCandidates").addEventListener("click", () => visit(panel === "candidates" ? "main" : "candidates"));
  $("displayReview").addEventListener("click", () => visit(panel === "review" ? "main" : "review"));
  $("displayFocus").addEventListener("click", () => {
    shell.classList.toggle("display-focus");
    panel = "main";
    syncNavigation();
  });
  $("displayTools").addEventListener("click", () => {
    const open = root.classList.toggle("display-tools");
    $("displayTools").setAttribute("aria-expanded", String(open));
  });
  shell.addEventListener("click", event => {
    if (current.mode === "desktop" || !event.isTrusted) return;
    if (event.target.closest("#collapseLibrary")) {
      event.stopPropagation();
      $("displayLibrary").click();
    } else if (event.target.closest("#artistList .library-row:not(.library-category)") && panel === "library") {
      visit("main");
    } else if (event.target.closest("#findTab,#enhanceTab,#embedTab,#artistArtEntry")) {
      remember();
      panel = "main";
      syncNavigation();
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
  return {settings, adaptive: () => current.mode !== "desktop", resizePane, savePanes: () => persist()};
})();
