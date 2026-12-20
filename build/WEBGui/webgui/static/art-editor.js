"use strict";

// Only browser editing state. The existing preview and write paths own pixels,
// sizing, eligibility and the final separate Artist files.
const artEditor = (() => {
  const names = {artist: "Portrait", banner: "Banner", package: "Package"};
  const roles = ["artist", "banner"];
  const selection = {artist: "selectedPortrait", banner: "selectedBanner"};
  const source = kind => state[selection[kind]]?.image || state.artist?.[kind === "artist" ? "portrait" : "banner"];
  const scope = () => state.radioCurrent || state.radioArtist && state.radioBanner ? "package" : state.radioBanner ? "banner" : "artist";
  const targets = () => scope() === "package" ? roles : [scope()];
  const remembered = new Map();
  let component = "artist", tool = "images", currentKey = "", viewKey = "";
  const focused = {filters: "Default", detailed: "Default"};
  const pristine = () => ({zoom: 1, x: 0, y: 0});
  const copy = value => structuredClone(value);
  const active = () => !!$("effectPanel") && artistArtworkActive();
  function book() {
    const id = state.artist.id;
    if (!remembered.has(id)) {
      const saved = {};
      for (const kind of roles) {
        const portrait = kind === "artist";
        saved[kind] = {candidate: {image: state.artist[portrait ? "portrait" : "banner"],
          ...state.artist[portrait ? "portrait_meta" : "banner_meta"]}, fx: {}, fit: pristine(), upscale: false};
      }
      remembered.set(id, {saved, sources: new Map(), theme: false, packageFx: {}});
    }
    return remembered.get(id);
  }
  function capture(kind) {
    const candidate = state[selection[kind]] || book().saved[kind].candidate;
    return copy({candidate, fit: state.fit[kind], fx: state.fx[kind],
      upscale: Boolean(candidate.image && state.artistUpscaleSources[kind] === candidate.image)});
  }
  function install(kind, entry) {
    const {candidate, fit, fx, upscale} = copy(entry);
    state[selection[kind]] = candidate?.image ? candidate : null;
    state.fx[kind] = fx;
    state.fit[kind] = fit;
    if (upscale) state.artistUpscaleSources[kind] = candidate.image;
    else delete state.artistUpscaleSources[kind];
    delete state.renderedPreview[kind];
  }
  function beforeCandidate(kind) {
    if (!active() || !roles.includes(kind)) return;
    const old = capture(kind);
    if (old.candidate.image) book().sources.set(kind + old.candidate.image, old);
  }
  function afterCandidate(kind, item) {
    const entry = book().sources.get(kind + item.image);
    if (entry) install(kind, entry);
    component = kind;
    if (document.documentElement.dataset.subject !== "package") selectPart(kind, false);
    viewKey = "";
  }
  function selectPart(part, refresh = true) {
    const both = part === "package";
    if (!both) component = part;
    state.radioArtist = part !== "banner";
    state.radioBanner = part !== "artist";
    state.radioCurrent = false;
    if (both) state.themedPackaging = !!book().themed;
    if (refresh) {
      renderPanes(); renderReview();
      sync("art");
    }
  }
  function open(resumed) {
    const session = book();
    if (!resumed) {
      for (const kind of roles) install(kind, session.saved[kind]);
      state.fx.package = copy(session.packageFx);
      component = "artist";
      selectPart(document.documentElement.dataset.phone === "true" ? "artist" : "package", false);
    }
    tool = session.tool || "images";
    currentKey = "art:" + state.artist.id;
    viewKey = "";
  }

  // A signed path can reference the destination itself. The existing authenticated
  // upload endpoint gives us a stable full-size source before it is overwritten.
  // Never use the rendered preview as the next adjustment input.
  async function preserve(original) {
    if (!original.startsWith("/api/image/p.")) return original;
    const response = await fetch(original, {cache: "no-store"});
    if (!response.ok) throw new Error("Cannot retain original artwork. Reselect the source.");
    const file = await response.blob();
    if (file.size > 25 * 1024 * 1024) throw new Error("Original exceeds the 25 MB editable upload limit. Choose a smaller source or use Desktop.");
    const data = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1]);
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
    const result = await post("/api/artwork/upload", {name: "Artist Art source", data});
    if (!result.image) throw new Error("Original artwork could not be retained");
    return result.image;
  }
  async function prepare(components) {
    const artist = state.artist.id, generation = state.selectionRequest;
    const session = book(), entries = {}, originals = {};
    const theme = state.themedPackaging, packageFx = copy(state.fx.package);
    for (const row of components) {
      entries[row.kind] = capture(row.kind);
      originals[row.kind] = row.image;
    }
    for (const row of components) {
      row.image = await preserve(row.image);
      entries[row.kind].candidate.image = row.image;
    }
    if (artist !== state.artist?.id || generation !== state.selectionRequest || !artistArtworkActive())
      throw new Error("Artist changed before writing. Review the current selection.");
    // Retain the pre-write pixels even if a later component fails. A new
    // upload URL refers to the same source. Keep the fitted preview visible
    // across this handoff, but leave its renderKey unchanged so a new source
    // is still rendered and decoded before it replaces the current preview.
    for (const row of components) {
      const kind = row.kind, preview = state.renderedPreview[kind];
      install(kind, entries[kind]);
      if (preview?.fitKey === artistPreviewFitKey({...row, source: originals[kind]}))
        state.renderedPreview[kind] = {...preview, fitKey: artistPreviewFitKey({...row, source: row.image})};
    }
    return () => {
      for (const [kind, entry] of Object.entries(entries)) {
        session.saved[kind] = entry;
        session.sources.set(kind + entry.candidate.image, entry);
      }
      if (components.length === 2) {
        session.theme = theme;
        session.packageFx = packageFx;
      }
    };
  }
  function dirty() {
    const last = book();
    const signature = ({candidate, fit, fx, upscale}) =>
      JSON.stringify([candidate?.image, fit, Object.entries(fx).filter(([,v]) => v).sort(), upscale]);
    return targets().some(kind => signature(capture(kind)) !== signature(last.saved[kind]))
      || scope() === "package" && (last.theme !== state.themedPackaging ||
        JSON.stringify(last.packageFx) !== JSON.stringify(state.fx.package));
  }
  function revert() {
    if (active()) {
      const session = book();
      for (const kind of targets()) {
        const saved = session.saved[kind];
        install(kind, saved);
        if (saved.candidate.image) session.sources.set(kind + saved.candidate.image, saved);
      }
      if (scope() === "package") {
        state.fx.package = copy(session.packageFx);
        session.themed = state.themedPackaging = session.theme;
      }
    } else if (state.editorMode === "album" && !activeArtworkDecision()) {
      state.selectedCover = null;
      state.fx.album = {};
      state.upscalePreview = null;
      state.renderedPreview.album = null;
    } else return;
    viewKey = "";
    renderAll();
  }
  function toolButton(text, action, cls = "") {
    const control = node("button", cls, text);
    control.type = "button";
    control.addEventListener("click", action);
    return control;
  }
  function setTool(value) {
    tool = value;
    if (active()) book().tool = value;
    $("taskChoices").scrollTop = 0;
    viewKey = "";
    sync(document.documentElement.dataset.task);
  }
  function range(label, onInput) {
    const row = node("label", "art-range"), input = node("input");
    input.type = "range";
    input.min = -100; input.max = 100;
    input.setAttribute("aria-label", label);
    input.addEventListener("input", () => onInput(Number(input.value)));
    row.append(node("span", "", label), input, node("output"));
    return row;
  }
  function updateRange(row, value, text = String(value)) {
    const slider = row.querySelector("input");
    slider.value = value;
    slider.setAttribute("aria-valuetext", text);
    slider.style.setProperty("--fill", (value + 100) / 2 + "%");
    row.querySelector("output").textContent = text;
  }
  function thumb(kind) {
    const url = state.renderedPreview[kind]?.image || source(kind);
    return url ? image(url, "effect-" + kind, "", true) : node("span", "", "—");
  }
  function refreshThumbs() {
    // Follow the decoded fit, including renders that arrive after opening
    // Filters. These images are display-only, never the next render input.
    for (const kind of roles) {
      const url = state.renderedPreview[kind]?.image || source(kind);
      if (!url) continue;
      const src = imageSource(url);
      for (const img of $("taskEditor").querySelectorAll("img.effect-" + kind)) {
        if (img.getAttribute("src") !== src) img.src = src;
      }
    }
  }
  // The three tablet shortcuts edit the same values as Filters and Detailed.
  const quick = ["Brightness", "High/Low Contrast", "Vivid Color"];
  function quickAdjustments(show) {
    const panel = $("coverSliders");
    panel.hidden = !show;
    if (!show) return;
    if (!panel.childElementCount) {
      const heading = node("div", "group-head");
      heading.append(node("strong", "", "Adjustments"), toolButton("↶ Reset", () => {
        for (const name of quick) delete state.fx.album[name];
        applyPreviewEffects();
        quickAdjustments(true);
      }));
      panel.append(heading);
      for (const name of quick) {
        const row = range(name, value => {
          if (value) state.fx.album[name] = value;
          else delete state.fx.album[name];
          updateRange(row, value);
          applyPreviewEffects();
        });
        panel.append(row);
      }
    }
    quick.forEach((name, i) => updateRange(panel.children[i + 1], state.fx.album[name] || 0));
  }
  function effects(host, group) {
    const detail = group === "detailed";
    // Default is one shared setting. Show it once when the sections coexist.
    const rows = detail ? DETAIL_ROWS : FILTER_ROWS;
    const labels = detail && active() ? rows.filter(key => key !== "Default") : rows;
    const kinds = active() ? targets() : [activeFxTarget()];
    let focus = labels.includes(focused[group]) ? focused[group] : labels[0];
    const section = node("section", "effect-group");
    section.dataset.group = group;
    const heading = node("div", "group-head");
    const title = node("strong", "", detail ? "Detailed" : "Filters");
    section.setAttribute("aria-label", title.textContent);
    const subtitle = node("small");
    const rail = node("div", "effect-rail");
    const line = node("div", "effect-line");
    const clear = toolButton("↶ Clear all", () => change(labels, 0));
    clear.setAttribute("aria-label", "Clear all " + title.textContent + " for " + kinds.join(" and "));
    const reset = toolButton("Reset", () => change([focus], 0));
    const row = range(focus, value => change([focus], value));
    const preset = toolButton("Default values ↗", () => runAction(() => openSettings(true)), "preset-settings");
    heading.append(title, subtitle, clear);
    line.append(row, reset);
    function change(keys, value) {
      if (kinds[0] === "comp") invalidateCompThumbnail();
      for (const kind of kinds) for (const key of keys) {
        if (value) state.fx[kind][key] = value;
        else delete state.fx[kind][key];
      }
      refresh();
      applyPreviewEffects();
      saveLabel();
    }
    function refresh() {
      row.firstElementChild.textContent = focus;
      row.querySelector("input").setAttribute("aria-label", focus);
      reset.setAttribute("aria-label", "Reset " + focus);
      preset.hidden = !active() || focus !== "Default";
      let count = 0;
      for (const tile of rail.children) {
        const key = tile.dataset.effect;
        tile.setAttribute("aria-pressed", String(key === focus));
        const values = kinds.map(kind => state.fx[kind]?.[key] || 0);
        const mixed = values.some(v => v !== values[0]);
        const amount = mixed ? "Mixed" : (values[0] > 0 ? "+" : "") + values[0];
        const badge = tile.querySelector("b");
        badge.hidden = !values.some(Boolean);
        badge.textContent = amount;
        if (!badge.hidden) count++;
        tile.classList.toggle("applied", !badge.hidden);
        if (key === focus) {
          updateRange(row, mixed ? 0 : values[0], amount);
          reset.disabled = badge.hidden;
        }
      }
      clear.disabled = count === 0;
      subtitle.textContent = " · " + (kinds.length > 1 ? "Both images" : names[kinds[0]] || "Artwork") +
        (count ? " · " + count + " active" : "");
    }
    for (const label of labels) {
      const tile = toolButton("", () => {
        focus = focused[group] = label;
        refresh();
        line.scrollIntoView({block:"nearest", inline:"nearest"});
      });
      tile.dataset.effect = label;
      tile.setAttribute("aria-label", label);
      const pic = node("span", "effect-thumb");
      if (active()) {
        if (kinds.includes("banner")) pic.append(thumb("banner"));
        if (kinds.includes("artist")) pic.append(thumb("artist"));
      } else if (editableArtworkSource()) pic.append(image(editableArtworkSource(), "", ""));
      for (const img of pic.querySelectorAll("img")) img.style.filter = effectFilter(label === "Default" ? {} : {[label]: 68});
      pic.append(node("b"));
      tile.append(pic, node("span", "effect-name", label));
      rail.append(tile);
    }
    section.append(heading, rail, line, preset);
    host.append(section);
    refresh();
  }
  function fitment(host) {
    const kind = component;
    const fit = () => state.fit[kind];
    const rows = {};
    function update() {
      const {zoom, x, y} = fit();
      updateRange(rows.zoom, fitSlider(zoom), zoom.toFixed(2) + "×");
      updateRange(rows.x, x, Math.round(x) + "%");
      updateRange(rows.y, y, Math.round(y) + "%");
    }
    function change(key, value) {
      startArtistFitAdjustment(kind);
      fit()[key] = key === "zoom" ? fitZoom(value) : clamp(value, -100, 100);
      update(); applyPreviewEffects(); sizes(); saveLabel();
    }
    for (const [key, label] of [["zoom", "Zoom"], ["x", "Horizontal"], ["y", "Vertical"]]) {
      rows[key] = range(label, value => change(key, value));
      host.append(rows[key]);
    }
    const controls = node("div", "position-controls");
    for (const [label, key, step] of [["Left","x",-2],["Right","x",2],["Up","y",-2],["Down","y",2]])
      controls.append(toolButton(label, () => change(key, fit()[key] + step)));
    const drag = toolButton("Drag to position", () => {
      const enabled = workspaceElement.classList.toggle("touch-position");
      drag.setAttribute("aria-pressed", String(enabled));
    });
    drag.setAttribute("aria-pressed", String(workspaceElement.classList.contains("touch-position")));
    host.append(controls, drag, toolButton("↶ Reset fitment", () => {
      state.fit[kind] = pristine();
      update(); applyPreviewEffects(); sizes(); saveLabel();
    }));
    update();
  }
  function sizes() {
    const banner = $("selectedFrame").querySelector(".banner-art, .selected-image:not(.portrait)");
    if (banner?.naturalWidth && ["package", "banner"].includes(scope()))
      $("review").style.setProperty("--banner-ratio", banner.naturalWidth / banner.naturalHeight);
    const list = $("fileSizes");
    const parts = targets().map(kind => {
      const selected = state[selection[kind]];
      const meta = state.renderedPreview[kind] || selected || state.artist[kind === "artist" ? "portrait_meta" : "banner_meta"];
      const img = $(kind === "artist" ? "artistPane" : "bannerPane").querySelector("img");
      const w = meta?.width || img?.naturalWidth, h = meta?.height || img?.naturalHeight;
      const fit = state.fit[kind];
      const placement = scope() !== "package" && artistFitEdited(fit)
        ? " · " + fit.zoom.toFixed(2) + "× · X " + Math.round(fit.x) + "% · Y " + Math.round(fit.y) + "%" : "";
      return [kind, (w && h ? w + " × " + h : "—") + placement];
    });
    const key = JSON.stringify(parts);
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    list.replaceChildren(...parts.map(([kind, size]) => {
      const label = node("span");
      label.append(node("strong", "", kind + ".png"), "  " + size);
      return label;
    }));
  }
  function currentFiles() {
    showDialog("Current Package", []);
    for (const kind of roles) {
      const url = state.artist[kind === "artist" ? "portrait" : "banner"];
      $("dialogBody").append(node("h3", "", names[kind]), url
        ? criticalImage(url, "file-preview", names[kind])
        : node("p", "", "No saved " + names[kind] + "."));
    }
  }
  function previewFiles() {
    showDialog("Preview files", []);
    for (const kind of targets()) {
      const item = state.renderedPreview[kind];
      const url = item?.image || source(kind);
      if (!url) continue;
      const picture = criticalImage(url, "file-preview", kind);
      const title = node("h3", "", kind + ".png");
      picture.addEventListener("load", () => {
        title.textContent = kind + ".png · " + picture.naturalWidth + " × " + picture.naturalHeight;
      });
      $("dialogBody").append(title, picture);
    }
  }
  function saveLabel() {
    if (!active()) return;
    const changed = dirty();
    $("saveState").textContent = changed ? "Unsaved" : "Saved";
    $("revertArt").disabled = !changed || state.artistArtWritePending;
  }
  function sync(task) {
    const art = task === "art", album = task === "album";
    const root = document.documentElement;
    const key = task + ":" + (art ? state.artist?.id : state.album?.id);
    if (key !== currentKey) {
      currentKey = key;
      tool = art && state.artist ? book().tool || "filters" : "images"; viewKey = "";
    }
    if (art && !state.artist) return;
    quickAdjustments(album && tool === "images" && root.dataset.phone === "false" &&
      !activeArtworkDecision() && !!editableArtworkSource());
    const part = art ? scope() : "";
    if (art) {
      if (part !== "package") component = part;
      if (part === "package") book().themed = state.themedPackaging;
      saveLabel(); sizes();
    }
    root.dataset.subject = part;
    root.dataset.panel = tool;
    if (tool !== "fitment") workspaceElement.classList.remove("touch-position");
    for (const b of $("partTabs").children) b.setAttribute("aria-selected", String(b.dataset.part === part));
    for (const b of $("artTools").children) {
      if (b.dataset.tool === "detailed") b.hidden = art;
      b.setAttribute("aria-selected", String(b.dataset.tool === tool));
    }
    for (const b of $("componentChoice").querySelectorAll("button"))
      b.setAttribute("aria-pressed", String(b.dataset.component === component));
    const outputs = art ? targets().filter(source).map(kind => names[kind]) : [];
    $("writeScope").textContent = outputs.join(" + ");
    $("componentChoice").hidden = part !== "package" || !["images","fitment"].includes(tool);
    $("componentChoice").firstChild.textContent = tool === "fitment" ? "Fitment" : "Tap image for";
    $("artTools").hidden = !art && tool === "images";
    $("partTabs").hidden = !art;
    $("fileSizes").hidden = !art;
    $("saveState").hidden = !art;
    $("individualFiles").hidden = part !== "package";
    $("previewFiles").hidden = !art;
    $("revertArt").hidden = !(art || album && !activeArtworkDecision());
    $("revertArt").disabled = !!(state.writePending || state.artistArtWritePending || art && !dirty());
    $("taskChoices").inert = !!(art && state.artistArtWritePending);
    $("effectPanel").hidden = tool === "images";
    $("adjustArt").textContent = tool === "images" ? "Adjust" : "Done";
    const selected = art ? roles.map(source) : [editableArtworkSource()];
    const signature = JSON.stringify([key, tool, part, component, selected, state.themedPackaging, activeArtworkDecision()?.nonce]);
    if (signature === viewKey) {
      if (art) refreshThumbs();
      return;
    }
    viewKey = signature;
    const host = $("effectPanel");
    host.replaceChildren();
    if (art && part === "package") {
      $("fileLinks").replaceChildren(...roles.map(kind => {
        const button = toolButton("", () => selectPart(kind));
        button.append(thumb(kind), node("span", "", kind + ".png"), " ›");
        return button;
      }));
    }
    if (tool === "images") return;
    if (!selected.some(Boolean)) {
      host.append(node("p", "", "Choose artwork first."));
      return;
    }
    if (tool === "fitment" && art) fitment(host);
    else if (tool === "upscale") {
      const original = toolButton("Original", () => {
        if (art) for (const k of targets()) {
          delete state.artistUpscaleSources[k]; delete state.renderedPreview[k];
        }
        else { state.upscalePreview = null; state.renderedPreview.album = null; }
        renderReview();
      });
      host.append(node("h3", "", art && part === "package" ? "Both images" : "Output size"), original,
        node("p", "", "Upscale Preview uses the configured resolution and quality limits."));
    } else if (["filters", "detailed"].includes(tool)) {
      effects(host, tool);
      if (art && tool === "filters") effects(host, "detailed");
    }
  }
  function bind() {
    const bound = $("partTabs");
    if (bound.dataset.bound) return;
    bound.dataset.bound = "true";
    for (const b of bound.children) b.onclick = () => selectPart(b.dataset.part);
    for (const b of $("artTools").children) b.onclick = () => setTool(b.dataset.tool);
    for (const b of $("componentChoice").querySelectorAll("button")) b.onclick = () => {
      component = b.dataset.component;
      setTool(tool);
    };
    $("adjustArt").onclick = () => setTool(tool === "images" ? "filters" : "images");
    $("revertArt").onclick = revert;
    $("resetEnhancements").addEventListener("click", () => {
      if ($("effectPanel")) { viewKey = ""; sync(document.documentElement.dataset.task); }
    });
    $("previewFiles").onclick = previewFiles;
    $("selectedFrame").addEventListener("load", () => { if (active()) sizes(); }, true);
    $("selectedFrame").addEventListener("pointerup", () => {
      if (active() && tool === "fitment") setTool(tool);
    });
  }
  return {sync, open, bind, prepare, beforeCandidate, afterCandidate, active,
    target: () => component, currentFiles};
})();
