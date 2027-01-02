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
  const focused = {};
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
  function defaultPackaging() {
    // A phone starts on Portrait. Keep the default for the Package tab
    // without changing the part the owner is currently editing.
    book().themed = true;
    if (state.radioArtist && state.radioBanner) state.themedPackaging = true;
  }
  function open(resumed) {
    const session = book();
    if (!resumed) {
      $("toggleFit").setAttribute("aria-expanded", "false");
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
    const result = await uploadImageFile(file, "Artist Art source");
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
      entries[row.kind].candidate.originalImage ||= originals[row.kind];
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
    } else if (compContextActive() || state.editorMode === "album") {
      const kind = activeFxTarget();
      const decision = activeArtworkDecision();
      clearCompDerivedPreview();
      if (decision) {
        decision.selected = null;
        decision.selectedExisting = decision.selectedResult = null;
        decision.hoveredExisting = decision.hoveredResult = null;
      } else if (kind === "comp") state.compUpload = null;
      if (kind === "album") state.selectedCover = null;
      delete state.fit[kind];
      state.reviewCleared = false;
      state.fx[kind] = {};
      state.renderedPreview[kind] = null;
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
    slider.style.setProperty("--fill", 100 * (value - slider.min) / (slider.max - slider.min) + "%");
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
  // Pins expose the same controls and values in Cover options.
  const pins = new Set();
  const defaults = ["Brightness", "High/Low Contrast", "Vivid Color"];
  function quickAdjustments(show) {
    const panel = $("coverSliders");
    panel.hidden = !show;
    if (!show) return;
    const quick = pins.size ? [...pins] : defaults;
    const signature = JSON.stringify(quick);
    if (panel.dataset.pins !== signature) {
      panel.dataset.pins = signature;
      panel.replaceChildren();
      const heading = node("div", "group-head");
      heading.append(node("strong", "", "Adjustments"), toolButton("↶ Reset", () => {
        for (const name of quick) setEffect("album", name, 0);
        applyPreviewEffects();
        quickAdjustments(true);
      }));
      panel.append(heading);
      for (const name of quick) {
        const row = range(name, value => {
          setEffect("album", name, value);
          updateRange(row, value);
          applyPreviewEffects();
        });
        [row.querySelector("input").min, row.querySelector("input").max] = effectBounds(name);
        panel.append(row);
      }
    }
    quick.forEach((name, i) => updateRange(panel.children[i + 1], editorEffects("album")[name] || 0));
  }
  function effects(host, group) {
    const detail = group === "detailed";
    const labels = detail ? DETAIL_ROWS : FILTER_ROWS;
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
    const tint = node("input", "editor-tint");
    tint.type = "color";
    tint.setAttribute("aria-label", "Tint color");
    tint.addEventListener("input", () => {
      for (const kind of kinds) state.fx[kind] = {...editorEffects(kind), _tint: tint.value.toUpperCase()};
      if (kinds.includes("comp")) invalidateCompThumbnail();
      refresh();
      applyPreviewEffects();
    });
    heading.append(title, subtitle, clear);
    line.append(row, tint, reset);
    function change(keys, value) {
      if (kinds[0] === "comp") invalidateCompThumbnail();
      for (const kind of kinds) for (const key of keys) setEffect(kind, key, value);
      refresh();
      applyPreviewEffects();
      saveLabel();
    }
    function refresh() {
      row.firstElementChild.textContent = focus;
      row.querySelector("input").setAttribute("aria-label", focus);
      reset.setAttribute("aria-label", "Reset " + focus);
      const slider = row.querySelector("input");
      [slider.min, slider.max] = effectBounds(focus);
      tint.hidden = focus !== "Tint";
      tint.value = editorEffects(kinds[0])._tint || "#FFB36B";
      let count = 0;
      for (const tile of rail.querySelectorAll("[data-effect]")) {
        const key = tile.dataset.effect;
        tile.setAttribute("aria-pressed", String(key === focus));
        const values = kinds.map(kind => editorEffects(kind)[key] || 0);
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
        const pane = $("taskChoices");
        const bounds = pane.getBoundingClientRect(), control = line.getBoundingClientRect();
        pane.scrollTop += Math.min(0, control.top - bounds.top) || Math.max(0, control.bottom - bounds.bottom);
      });
      tile.dataset.effect = label;
      tile.setAttribute("aria-label", label);
      const pic = node("span", "effect-thumb");
      if (active()) {
        if (kinds.includes("banner")) pic.append(thumb("banner"));
        if (kinds.includes("artist")) pic.append(thumb("artist"));
      } else if (editableArtworkSource()) pic.append(image(editableArtworkSource(), "", ""));
      for (const img of pic.querySelectorAll("img")) img.style.filter = effectFilter({[label]: 68});
      pic.append(node("b"));
      tile.append(pic, node("span", "effect-name", label));
      if (kinds[0] === "album") {
        const entry = node("div", "effect-option");
        const pin = node("input");
        pin.type = "checkbox";
        pin.checked = pins.has(label);
        pin.title = "Show " + label + " in Adjustments";
        pin.setAttribute("aria-label", pin.title);
        pin.onchange = () => pin.checked ? pins.add(label) : pins.delete(label);
        entry.append(tile, pin);
        rail.append(entry);
      } else rail.append(tile);
    }
    section.append(heading, rail, line);
    host.append(section);
    refresh();
  }
  // Cropping trims the same fraction from both axes without changing the
  // configured output shape. Combine it with Zoom only at the render boundary.
  function outputFit({zoom, x, y, crop = 0}) {
    return {zoom: Math.min(8, zoom / (1 - crop / 100)), x, y};
  }
  async function rasterPng(url, placement) {
    const img = criticalImage(url);
    try { await img.decode(); }
    catch { throw new Error("This photo could not be decoded. Choose a JPEG or PNG from Photos."); }
    const canvas = document.createElement("canvas");
    const w = img.naturalWidth, h = img.naturalHeight;
    const side = Math.min(w, h);
    if (!side || (placement ? side * side : w * h) > 64 * 1024 * 1024)
      throw new Error("Photo is outside the supported pixel range.");
    canvas.width = placement ? side : w;
    canvas.height = placement ? side : h;
    try {
      const context = canvas.getContext("2d");
      if (!context) throw new Error("Not enough space to prepare this photo. Choose a smaller image.");
      context.imageSmoothingQuality = "high";
      const {zoom, x, y} = placement || pristine();
      context.drawImage(img, (canvas.width - w * zoom) / 2 + side * x / 100,
        (canvas.height - h * zoom) / 2 + side * y / 100, w * zoom, h * zoom);
      const png = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
      if (!png) throw new Error("Photo could not be prepared at full resolution. Choose a smaller image.");
      return png;
    } finally {
      canvas.width = canvas.height = 0;
    }
  }
  // A fitted square is a temporary input to the normal cover or COMP
  // pipeline. Scope it to the exact prompt, source and Album or Track.
  function squareOwner(kind, image) {
    const d = activeArtworkDecision();
    return JSON.stringify([kind, kind === "comp" ? compTargetScope() : state.album?.id,
      d?.jobId, d?.nonce, d?.selectedExisting, d?.selectedResult, image]);
  }
  function placement(kind) {
    const fit = state.fit[kind];
    if (!fit?.owner || fit.owner === squareOwner(kind, editableArtworkSource())) return fit;
  }
  function editPlacement(kind) {
    if (roles.includes(kind)) return state.fit[kind];
    const fit = placement(kind) || pristine();
    fit.owner = squareOwner(kind, editableArtworkSource());
    return state.fit[kind] = fit;
  }
  function squareEdited(kind) {
    const fit = placement(kind);
    return !!(state.upscalePreview || Object.values(artworkAdjustments(kind)).some(Boolean) ||
      fit && artistFitEdited(outputFit(fit)));
  }
  let preparedCover;
  async function fitCover(payload) {
    if (!payload.fit) return;
    const kind = payload.kind === "comp" ? "comp" : "album";
    const fit = outputFit(payload.fit);
    delete payload.fit;
    if (!artistFitEdited(fit)) return;
    const request = state.selectionRequest, source = payload.image;
    const key = JSON.stringify([request, squareOwner(kind, source), fit]);
    if (preparedCover?.key !== key) {
      const result = rasterPng(source, fit).then(file => uploadImageFile(file, "Fitted cover.png"));
      preparedCover = {key, result};
      result.catch(() => { if (preparedCover?.result === result) preparedCover = null; });
    }
    const {image} = await preparedCover.result;
    const current = placement(kind);
    if (!image || !current || source !== editableArtworkSource() ||
        key !== JSON.stringify([state.selectionRequest, squareOwner(kind, source), outputFit(current)]))
      throw new Error("Artwork changed during fitment. Review the current selection.");
    payload.image = image;
  }
  let fitKey = "", fitUpdate, dragEnabled = true;
  function gestureTarget(event) {
    if (!dragEnabled || state.artistArtWritePending || state.writePending || state.pendingCompWrite || state.queuedDecisionPending) return null;
    if (active()) {
      if (scope() === "package") {
        const role = event.target.closest(".portrait-viewport") ? "artist" : "banner";
        if (!source(role)) return null;
        if (component !== role) {
          component = role;
          sync("art");
        }
      }
      return source(component) ? component : null;
    }
    if ((compContextActive() || state.editorMode === "album") && editableArtworkSource()) {
      const kind = activeFxTarget();
      editPlacement(kind);
      return kind;
    }
    return null;
  }
  function refreshFit() {
    if (!$("artFit")) return;
    if (!active() && state.editorMode !== "album" && !compContextActive()) return;
    fitUpdate?.();
    saveLabel();
    if (active()) return;
    const kind = activeFxTarget(), source = editableArtworkSource();
    const frame = $("selectedFrame"), fit = placement(kind);
    const key = JSON.stringify([squareOwner(kind, source), fit && outputFit(fit)]);
    const edited = !!fit && artistFitEdited(outputFit(fit));
    frame.classList.toggle("fitted-cover", edited);
    if (frame.dataset.fit !== key) {
      if (!fit) delete state.fit[kind];
      frame.dataset.fit = key;
      state.renderedPreview[kind] = null;
      if (kind === "comp" && !activeCompPrepared()) invalidateCompThumbnail();
      if (source && !activeCompPrepared() && (!state.upscalePreview || edited))
        restoreArtistPreviewSource("#selectedFrame .selected-image",
          imageSource(currentAlbumAnimation()?.image || source, kind === "comp"));
    }
  }
  function fitment(host, kind) {
    const fit = () => placement(kind) || pristine();
    const rows = {};
    if (active() && scope() === "package") {
      const rolesBar = node("div", "fit-roles");
      for (const role of roles) {
        const button = toolButton(names[role], () => { component = role; sync("art"); });
        button.dataset.component = role;
        button.setAttribute("aria-pressed", String(role === component));
        rolesBar.append(button);
      }
      host.append(rolesBar);
    }
    fitUpdate = () => {
      const {zoom, x, y, crop = 0} = fit();
      updateRange(rows.zoom, fitSlider(zoom), zoom.toFixed(2) + "×");
      updateRange(rows.x, x, Math.round(x) + "%");
      updateRange(rows.y, y, Math.round(y) + "%");
      updateRange(rows.crop, crop, crop + "%");
    };
    function change(key, value) {
      startArtistFitAdjustment(kind);
      const entry = editPlacement(kind);
      if (key === "crop" && !value) delete entry.crop;
      else entry[key] = key === "zoom" ? fitZoom(value) : clamp(value, -100, 100);
      applyPreviewEffects(); sizes();
    }
    for (const [key, label] of [["zoom", "Zoom"], ["x", "Horizontal"], ["y", "Vertical"], ["crop", "Cropping"]]) {
      rows[key] = range(label, value => change(key, value));
      if (key === "crop") {
        const slider = rows[key].querySelector("input");
        slider.min = 0; slider.max = 75;
      }
      host.append(rows[key]);
    }
    const controls = node("div", "position-controls");
    for (const [label, key, step] of [["Left","x",-2],["Right","x",2],["Up","y",-2],["Down","y",2]])
      controls.append(toolButton(label, () => change(key, fit()[key] + step)));
    const drag = toolButton("Drag to position", () => {
      dragEnabled = !dragEnabled;
      workspaceElement.classList.toggle("touch-position", dragEnabled);
      drag.setAttribute("aria-pressed", String(dragEnabled));
    });
    drag.setAttribute("aria-pressed", String(dragEnabled));
    host.append(controls, drag, toolButton("↶ Reset fitment", () => {
      if (kind === "album" || kind === "comp") delete state.fit[kind];
      else state.fit[kind] = pristine();
      applyPreviewEffects(); sizes();
    }));
    fitUpdate();
  }
  function sizes() {
    const art = active();
    const comp = !art && activeFxTarget() === "comp";
    if (!art && !comp && state.editorMode !== "album") return;
    const list = $("fileSizes");
    const parts = (art ? targets() : [comp ? "comp" : "album"]).map(kind => {
      const d = activeArtworkDecision();
      const selected = art ? state[selection[kind]] : d?.selected || (!comp && state.selectedCover);
      const saved = art ? state.artist[kind === "artist" ? "portrait_meta" : "banner_meta"] :
        comp ? null : currentAlbumAnimation() || state.album?.cover_meta;
      const meta = comp && activeCompPrepared() || state.renderedPreview[kind] ||
        (!art && state.upscalePreview) || selected || (!d && saved);
      const img = art ? $(kind + "Pane").querySelector("img") : $("selectedFrame").querySelector("img");
      const width = meta?.width || img?.naturalWidth, height = meta?.height || img?.naturalHeight;
      const fit = state.fit[kind];
      const placement = art && scope() !== "package" && artistFitEdited(fit)
        ? " · " + fit.zoom.toFixed(2) + "× · X " + Math.round(fit.x) + "% · Y " + Math.round(fit.y) + "%" : "";
      const thumb = comp && activeCompPrepared();
      const source = thumb && (musicBrainzPreviewOption(d) || musicBrainzExistingPreview(d));
      const sourceSide = source?.artwork_preview_width || source?.width;
      const change = sourceSide && width !== sourceSide ? (width > sourceSide ? "Upscaled" : "Downscaled") : "Thumbnail";
      return [kind, width && height ? width + " × " + height : "—", artworkRangeClass({width,height}),
        thumb ? " · " + change : placement];
    });
    const key = JSON.stringify(parts);
    if (list.dataset.key === key) return;
    list.dataset.key = key;
    list.replaceChildren(...parts.map(([kind, size, metric, placement]) => {
      const label = node("span");
      label.append(node("strong", "", kind === "album" ? "Cover" : kind === "comp" ? "Track" : kind + ".png"),
        " ", node("b", metric, size), placement);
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
  function originalView() {
    // Follow the edits applied to this source. A saved preset can be active
    // while viewing a file that has already been processed.
    const art = active(), kind = activeFxTarget();
    const parts = art ? selectedArtistPreviewComponents(artistPreviewSnapshot())
      : [{kind, source: editableArtworkSource(), adjustments: artworkAdjustments(kind, !!state.upscalePreview)}];
    const filtered = fx => fx && ART_SLIDERS.some(([name]) => Number(fx[name]));
    const upscaled = art ? parts.some(p => state.artistUpscaleSources[p.kind] === p.source)
      : !!state.upscalePreview;
    return {parts, upscaled, adjusted: parts.some(p => p.source &&
      (filtered(p.adjustments) || filtered(p.package_adjustments)))};
  }
  function undoUpscale() {
    if (active()) for (const k of targets()) {
      delete state.artistUpscaleSources[k]; delete state.renderedPreview[k];
    }
    else if (compContextActive()) clearCompDerivedPreview();
    else { state.upscalePreview = null; state.renderedPreview.album = null; }
    artistPreviewSignature = "";
    renderPanes(); renderReview();
  }
  function showOriginal() {
    const {parts, adjusted, upscaled} = originalView();
    if (!adjusted) {
      if (upscaled) undoUpscale();
      return;
    }
    // Keep the editor, its pending renders and any prepared COMP thumbnail
    // intact. The comparison has no write action or workspace job of its own.
    const dialog = node("dialog", "workspace-dialog");
    dialog.id = "originalArtwork";
    dialog.setAttribute("aria-label", "Original artwork");
    const heading = node("div", "dialog-heading");
    heading.append(node("h2", "", "Original artwork"), toolButton("Close", () => dialog.close(), "operation-button"));
    dialog.append(heading);
    for (const {kind, source} of parts) {
      if (parts.length > 1) dialog.append(node("h3", "", names[kind]));
      dialog.append(criticalImage(imageSource(source, true), "file-preview", names[kind] || "Original artwork"));
    }
    if (upscaled) {
      const key = currentKey;
      dialog.append(toolButton("Undo Upscale", () => {
        dialog.close();
        if (key !== currentKey || $("liveArtwork").inert) return;
        const latest = originalView();
        if (latest.upscaled && parts.length === latest.parts.length &&
            parts.every((p, i) => p.kind === latest.parts[i].kind && p.source === latest.parts[i].source))
          undoUpscale();
      }, "operation-button"));
    }
    dialog.addEventListener("close", () => dialog.remove(), {once:true});
    document.body.append(dialog);
    dialog.showModal();
  }
  async function previewFiles() {
    const art = active(), request = state.selectionRequest;
    const snapshot = art ? selectedArtistPreviewComponents(artistPreviewSnapshot()) : [];
    const comp = !art && compContextActive();
    if (comp) return prepareCompThumbnail();
    const current = () => art ? selectedArtistPreviewComponents(artistPreviewSnapshot()) : coverPayload();
    const key = JSON.stringify(current());
    cancelArtworkPreviewRender();
    const generation = previewGeneration;
    setStatus("Preparing file preview…", "busy");
    const rendered = art ? await Promise.all(snapshot.map(async item =>
      [item.kind, await renderArtistPreview("/api/preview/render", item)])) : [];
    if (!art) {
      const payload = coverPayload();
      const renderKey = squareRenderKey(payload);
      const cached = [state.renderedPreview.album, state.upscalePreview].find(result => result?.renderKey === renderKey);
      if (!cached) await fitCover(payload);
      if (generation !== previewGeneration || request !== state.selectionRequest) return;
      const result = cached || await postPreview("/api/preview/render", payload);
      await criticalImage(result.image).decode();
      rendered.push(["album", {...result, renderKey}]);
    }
    if (generation !== previewGeneration || request !== state.selectionRequest ||
        art !== active() || key !== JSON.stringify(current())) return;
    for (const [kind, result] of rendered) state.renderedPreview[kind] = result;
    renderPanes(); renderReview();
    if (!art) clearArtistPreviewStyle("#selectedFrame .selected-image");
    setStatus("File preview ready", "ready");
  }
  function canSaveAlbum() {
    const album = state.album, decision = activeArtworkDecision();
    if (state.editorMode !== "album" || !album?.embedded_meta?.save_existing_sha256 ||
        !album.static_cover_found || album.fallback || albumArtworkIsComplete(album) ||
        albumEmbedIsStaged(album.id) || state.reviewCleared || $("compareCovers").checked) return false;
    // Save accepts the files on disk. Never silently discard a new choice or an edit.
    return (!decision || decision.jobKind === "scan" && decision.context?.album_id === album.id &&
        decision.kind !== "musicbrainz-results" && !decision.selected) &&
      !state.selectedCover && !squareEdited("album") && editableArtworkSource() === album.cover;
  }
  function saveLabel(accept = canSaveAlbum()) {
    $("saveAlbum").hidden = !accept;
    $("saveAlbum").disabled = !accept || state.writePending || state.queuedDecisionPending;
    $("previewFiles").hidden = accept || (state.editorMode === "album" && !$("compareCovers").checked);
    const evidence = $("albumEvidence");
    evidence.hidden = !accept;
    if (accept) {
      const count = state.album.tracks;
      const message = state.writePending ? "Verifying covers…" :
        (count === 1 ? "1 track" : count + " tracks") + " · Save Album leaves files unchanged";
      if (evidence.textContent !== message) evidence.textContent = message;
    }
    const art = active(), kind = activeFxTarget();
    if (!art && !["album", "comp"].includes(kind)) return;
    const {adjusted, upscaled} = originalView();
    const original = $("undoUpscale");
    original.hidden = !adjusted && !upscaled;
    original.title = adjusted ? "View original without filters or adjustments" : "Undo upscale";
    original.setAttribute("aria-haspopup", adjusted ? "dialog" : "false");
    const decision = activeArtworkDecision();
    const changed = art ? dirty() : squareEdited(kind) || !!(decision?.selected ||
      Number.isInteger(decision?.selectedResult) || Number.isInteger(decision?.selectedExisting) ||
      (kind === "album" ? state.selectedCover : uploadedCompArtwork()));
    const status = accept ? state.writePending ? "Verifying" : "Ready to save"
      : art ? state.artistArtWritePending ? "Writing" : changed ? "Unsaved" : "Saved"
      : state.writePending || state.pendingCompWrite ? "Writing" : changed ? "Unsaved"
      : kind === "album" && albumEmbedIsStaged(state.album?.id) ? "Staged"
      : editableArtworkSource() || kind === "comp" && $("selectedFrame").querySelector("img") ? "Saved" : "Choose artwork";
    const badge = $("saveState");
    if (badge.dataset.status !== status) {
      badge.textContent = "(" + status + ")";
      badge.dataset.status = status;
    }
    $("revertArt").disabled = !changed || !!(state.artistArtWritePending || state.writePending ||
      state.pendingCompWrite || state.queuedDecisionPending);
  }
  function sync(task) {
    const art = task === "art", album = task === "album";
    const root = document.documentElement;
    const comp = task === "report";
    const kind = comp ? "comp" : "album";
    const key = art ? "art:" + state.artist?.id :
      JSON.stringify([task, comp ? compTargetScope() : state.album?.id, activeArtworkDecision()?.nonce]);
    if (key !== currentKey) {
      $("toggleFit").setAttribute("aria-expanded", "false");
      if (album) $("compareCovers").checked = state.compare.size > 0;
      currentKey = key;
      tool = art && state.artist ? book().tool || "filters" : "images"; viewKey = "";
    }
    if (art && !state.artist) return;
    const results = activeArtworkDecision()?.kind === "musicbrainz-results";
    const compare = album && !results && $("compareCovers").checked;
    $("compareMode").hidden = !album;
    $("compareHint").hidden = !compare || tool !== "images";
    $("compareButton").hidden = album;
    quickAdjustments(album && !results && tool === "images" && !!editableArtworkSource());
    const part = art ? scope() : "";
    if (art) {
      if (part !== "package") component = part;
      if (part === "package") book().themed = state.themedPackaging;
    }
    const accept = album && canSaveAlbum();
    saveLabel(accept); sizes();
    root.dataset.subject = part;
    root.dataset.panel = tool;
    const canFit = art || album || comp;
    const available = art ? targets().some(source) : !!editableArtworkSource();
    const busy = !!(state.writePending || state.artistArtWritePending || state.pendingCompWrite || state.queuedDecisionPending);
    workspaceElement.classList.toggle("touch-position", canFit && dragEnabled);
    $("outputLine").hidden = !canFit;
    $("artFit").hidden = !canFit;
    $("toggleFit").disabled = busy || !available;
    $("fitControls").inert = busy;
    $("fitControls").hidden = !canFit || !available || $("toggleFit").getAttribute("aria-expanded") !== "true";
    const fitSignature = JSON.stringify([key, part, component, canFit, available]);
    if (fitKey !== fitSignature) {
      fitKey = fitSignature;
      fitUpdate = null;
      $("fitControls").replaceChildren();
      if (canFit && available) fitment($("fitControls"), art ? component : kind);
    } else fitUpdate?.();
    for (const b of $("partTabs").children) b.setAttribute("aria-selected", String(b.dataset.part === part));
    for (const b of $("artTools").children) {
      b.setAttribute("aria-selected", String(b.dataset.tool === tool));
    }
    for (const b of $("componentChoice").querySelectorAll("button"))
      b.setAttribute("aria-pressed", String(b.dataset.component === component));
    const outputs = art ? targets().filter(source).map(kind => names[kind]) : [];
    $("writeScope").textContent = outputs.join(" + ");
    $("componentChoice").hidden = part !== "package" || tool !== "images";
    $("artTools").hidden = !art && !album && tool === "images" && !results;
    $("partTabs").hidden = !art;
    $("individualFiles").hidden = part !== "package";
    $("previewFiles").hidden = !canFit || accept || (album && !compare);
    $("previewFiles").disabled = busy || (compare ? state.compare.size < 2 : !available);
    const label = compare ? "Compare Files" : "Preview Files";
    if ($("previewFiles").textContent !== label) $("previewFiles").textContent = label;
    $("selectedArt").hidden = !art || tool !== "images";
    $("revertArt").hidden = !canFit;
    $("taskChoices").inert = canFit && busy;
    $("liveArtwork").inert = canFit && busy;
    $("effectPanel").hidden = tool === "images";
    $("adjustArt").textContent = tool === "images" ? "Adjust" : "Done";
    const selected = art ? roles.map(source) : [editableArtworkSource()];
    const signature = JSON.stringify([key, tool, part, component, selected,
      state.themedPackaging, activeArtworkDecision()?.nonce, state.graphicalEnhancement.adjustment_presets,
      art ? roles.map(k => !!state.artistUpscaleSources[k]) : !!state.upscalePreview]);
    if (signature === viewKey) {
      if (art) refreshThumbs();
      return;
    }
    viewKey = signature;
    const host = $("effectPanel");
    host.replaceChildren();
    if (art) {
      $("selectedArt").querySelector("div").replaceChildren(...roles.map(kind => {
        const button = toolButton("", () => selectPart(kind), "selected-" + kind);
        button.append(thumb(kind), node("span", "", names[kind]));
        button.setAttribute("aria-pressed", String(part === kind || part === "package"));
        return button;
      }));
    }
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
    const kinds = art ? targets() : [kind];
    host.append(artworkPresetPicker(kinds, () => {
      const scroll = $("taskChoices").scrollTop;
      viewKey = "";
      sync(task);
      $("taskChoices").scrollTop = scroll;
    }));
    effects(host, "filters");
    effects(host, "detailed");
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
    $("compareCovers").onchange = () => {
      state.compare.clear();
      renderCandidates();
      sync("album");
    };
    $("saveAlbum").onclick = () => {
      if (canSaveAlbum()) runAction(() => runProcessingCommand("Verifying existing album covers…", saveExistingAlbum));
    };
    $("previewFiles").onclick = () => {
      if (document.documentElement.dataset.task === "album" && $("compareCovers").checked &&
          activeArtworkDecision()?.kind !== "musicbrainz-results") showCandidateComparison();
      else runAction(previewFiles);
    };
    $("undoUpscale").onclick = showOriginal;
    $("toggleFit").onclick = () => {
      const opening = $("fitControls").hidden;
      $("toggleFit").setAttribute("aria-expanded", String(opening));
      $("fitControls").hidden = !opening;
      if (opening) $("fitControls").scrollTop = 0;
    };
    // The startup illustration can load before the deferred operations script.
    // Only actual review images supply natural dimensions.
    $("selectedFrame").addEventListener("load", event => {
      if ($("fileSizes") && event.target.matches(".selected-image")) sizes();
    }, true);
  }
  return {sync, open, defaultPackaging, bind, canSaveAlbum, saveLabel, prepare, beforeCandidate, afterCandidate, active,
    refreshFit, rasterPng, outputFit, fitCover, gestureTarget, placement, squareEdited,
    target: () => component, currentFiles};
})();
