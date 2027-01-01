// The menu choice and Custom controls stay on this device. Existing backup and
// classification code sees only a resolved, release-compatible palette in state.theme.
const workspaceTheme = (() => {
  const root = document.documentElement;
  const system = matchMedia("(prefers-color-scheme: dark)");
  const themeKey = "splined.browser-preview.theme";
  const customKey = "splined.browser-preview.custom-theme.v1";
  const fullscreenKey = "splined.launch-fullscreen.v1";
  const modes = {default: "Default", system: "System", dark: "Dark", light: "Light", custom: "Custom"};
  const palettes = {dark: "Dark", light: "Light", default: "Default", system: "System", chalk: "Chalk"};
  const icons = {original: "Original", neon: "Neon", mono: "Monochrome"};
  const blur = {off: "Off", soft: "Soft", strong: "Strong"};
  const tints = {palette: "Use palette", mint: "Mint", blue: "Blue", violet: "Violet", rose: "Rose", amber: "Amber", custom: "Custom…"};
  const colors = {mint: "#50e4cb", blue: "#4ba3ff", violet: "#b58aff", rose: "#ff537b", amber: "#ffb64d"};
  const layouts = {standard: "Standard", compact: "Compact", expanded: "Expanded"};
  const backgrounds = {plain: "Plain", tint: "Tinted", artwork: "Blurred Artwork"};
  const styles = {standard: "Standard", rounded: "Rounded", flat: "Flat"};
  const choice = (options, key, fallback) =>
    typeof key === "string" && Object.hasOwn(options, key) ? key : fallback;
  const color = (value, fallback) => typeof value === "string" && /^#[a-f0-9]{6}$/i.test(value) ? value : fallback;

  function readCustom(raw) {
    return {
      base: choice(palettes, raw?.base, "dark"),
      icon: choice(icons, raw?.icon, "original"),
      glass: raw?.glass !== false,
      blur: choice(blur, raw?.blur, "soft"),
      tint: choice(tints, raw?.tint, "mint"),
      color: color(raw?.color, "#ff537b"),
      frame: color(raw?.frame, ""),
      separate: raw?.separate === true,
      home: color(raw?.home, "#b58aff"),
      layout: choice(layouts, raw?.layout, "standard"),
      background: choice(backgrounds, raw?.background, "plain"),
      dimming: Number.isInteger(raw?.dimming) ? Math.min(100, Math.max(0, raw.dimming)) : 50,
      style: choice(styles, raw?.style, "standard"),
    };
  }

  let mode = "default", custom = readCustom(), temporary = false, launchFullscreen = false;
  try {
    launchFullscreen = localStorage.getItem(fullscreenKey) === "true";
    const stored = localStorage.getItem(themeKey);
    // A saved Chalk workspace remains visually unchanged, without a sixth menu item.
    if (stored === "chalk") {
      mode = "custom";
      custom = readCustom({base: "chalk", tint: "palette", glass: false, blur: "off"});
    } else {
      mode = choice(modes, stored, "default");
      custom = readCustom(JSON.parse(localStorage.getItem(customKey)));
    }
  } catch { /* Storage denial or a damaged Custom record leaves usable defaults. */ }

  // Keep the chosen swatch intact. Move only the displayed tint toward white
  // or black when a user picks a color too close to the current surface.
  function readable(hex, light) {
    const rgb = hex.slice(1).match(/../g).map(pair => parseInt(pair, 16));
    const linear = n => n <= 10 ? n / 3294.6 : ((n / 255 + .055) / 1.055) ** 2.4;
    for (let step = 0; step < 20; step++) {
      const y = .2126 * linear(rgb[0]) + .7152 * linear(rgb[1]) + .0722 * linear(rgb[2]);
      // Light actions also need contrast against their selected tint.
      if (light ? y <= .095 : y >= .32) break;
      for (let i = 0; i < 3; i++) rgb[i] = Math.round(rgb[i] * .9 + (light ? 0 : 25.5));
    }
    return "#" + rgb.map(n => n.toString(16).padStart(2, "0")).join("");
  }

  const enterFullscreen = root.requestFullscreen || root.webkitRequestFullscreen;
  const exitFullscreen = document.exitFullscreen || document.webkitExitFullscreen;
  async function setFullscreen(enabled) {
    const current = document.fullscreenElement || document.webkitFullscreenElement;
    if (enabled === Boolean(current)) return;
    try {
      if (enabled) await enterFullscreen.call(root);
      else await exitFullscreen.call(document);
    } catch {
      setStatus("Full screen was blocked by the browser. Try again in Display Options.", "error");
    }
  }
  // Browsers require a real user gesture. Try once per launch so Escape
  // stays effective even with the preference enabled for the next visit.
  if (launchFullscreen && enterFullscreen) {
    const start = event => {
      if (!event.isTrusted || event.key === "Escape" || event.ctrlKey || event.metaKey || event.altKey) return;
      document.removeEventListener("click", start, true);
      document.removeEventListener("keydown", start, true);
      if (launchFullscreen) void setFullscreen(true);
    };
    document.addEventListener("click", start, true);
    document.addEventListener("keydown", start, true);
  }

  // Sample only the preview already loaded by the editor. The low-resolution
  // backdrop is decorative and is never a preview source or a write input.
  const backdrop = node("canvas");
  backdrop.id = "themeBackdrop";
  backdrop.width = backdrop.height = 32;
  backdrop.setAttribute("aria-hidden", "true");
  const frame = $("selectedFrame");
  function paintBackdrop() {
    const image = frame.querySelector(".banner-art, .selected-image") || frame.querySelector("img");
    backdrop.hidden = !image?.complete || !image.naturalWidth;
    if (!backdrop.hidden) backdrop.getContext("2d").drawImage(image, 0, 0, 32, 32);
  }
  const observer = new MutationObserver(paintBackdrop);
  function artworkBackground(enabled) {
    if (enabled === backdrop.isConnected) return;
    if (enabled) {
      $("liveArtwork").prepend(backdrop);
      observer.observe(frame, {childList:true, subtree:true, attributes:true, attributeFilter:["src"]});
      frame.addEventListener("load", paintBackdrop, true);
      paintBackdrop();
    } else {
      observer.disconnect();
      frame.removeEventListener("load", paintBackdrop, true);
      backdrop.remove();
      backdrop.width = 32;
    }
  }

  const quick = $("quickTheme");
  function options(menu, values) {
    for (const [value, label] of Object.entries(values)) menu.add(new Option(label, value));
  }
  options(quick, modes);
  let defaultLine = "", inputFrame = 0;
  function setFlag(key, value) {
    if (value === undefined) {
      if (Object.hasOwn(root.dataset, key)) delete root.dataset[key];
    } else if (root.dataset[key] !== String(value)) root.dataset[key] = value;
  }
  function setColor(key, value) {
    if (root.style.getPropertyValue(key) === value) return;
    if (value) root.style.setProperty(key, value);
    else root.style.removeProperty(key);
  }
  function apply() {
    const active = mode === "custom";
    const base = active ? custom.base : mode;
    const palette = base === "system" ? (system.matches ? "dark" : "light") : base;
    state.theme = palette;
    const changed = root.dataset.theme !== palette || !defaultLine;
    setFlag("theme", palette);
    setFlag("themeMode", mode);
    setFlag("icon", custom.icon);
    const tint = custom.tint === "custom" ? custom.color : colors[custom.tint];
    for (const [key, value] of Object.entries({glass: custom.glass, blur: custom.blur,
      artwork: custom.layout, background: custom.background, controls: custom.style, homeTint: custom.separate})) {
      setFlag(key, active ? value : undefined);
    }
    // Read palette defaults only on a base change, before any Custom frame
    // override. Reading computed styles on every picker event forces layout
    // across the entire library, including offscreen rows.
    if (changed) {
      setColor("--line", "");
      const css = getComputedStyle(root);
      defaultLine = css.getPropertyValue("--line").trim();
      document.querySelector('meta[name="theme-color"]').content = css.getPropertyValue("--window").trim();
    }
    setColor("--cyan", active && tint ? readable(tint, palette === "light") : "");
    setColor("--home-tint", active && custom.separate ? readable(custom.home, palette === "light") : "");
    setColor("--line", active ? custom.frame : "");
    if (quick.value !== mode) quick.value = mode;
    backdrop.style.setProperty("--backdrop-brightness", String((100 - custom.dimming) / 100));
    artworkBackground(active && custom.background === "artwork" && custom.dimming < 100);
  }
  function save() {
    if (inputFrame) cancelAnimationFrame(inputFrame);
    inputFrame = 0;
    apply();
    try {
      localStorage.setItem(customKey, JSON.stringify(custom));
      localStorage.setItem(themeKey, mode);
      localStorage.setItem(fullscreenKey, String(launchFullscreen));
      temporary = false;
    } catch { temporary = true; }
  }
  window.addEventListener("pagehide", () => { if (inputFrame) save(); });
  quick.addEventListener("change", () => {
    mode = quick.value;
    save();
    setStatus(modes[mode] + " theme selected" + (temporary ? " for this page only" : ""));
  });
  system.addEventListener("change", () => {
    if (mode === "system" || (mode === "custom" && custom.base === "system")) apply();
  });
  apply();

  function settings() {
    const panel = node("section", "theme-panel");
    const appearance = node("div", "theme-group");
    const extras = node("div", "theme-extras");
    const note = node("p", "settings-subcopy");
    note.setAttribute("role", "status");
    const columns = node("div", "theme-columns");
    const launch = node("section", "launch-options");
    const appearanceColumn = node("section");
    appearanceColumn.append(extras);
    columns.append(launch, appearanceColumn);
    panel.append(appearance, columns, note);
    function group(title, host = extras) {
      const section = node("section"), rows = node("div", "theme-group");
      section.append(node("h4", "", title), rows);
      host.append(section);
      return rows;
    }

    const fields = {};
    function row(host, key, title, type, path) {
      const label = node("label", "theme-row");
      const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      icon.setAttribute("viewBox", "0 0 24 24");
      icon.setAttribute("aria-hidden", "true");
      const shape = document.createElementNS(icon.namespaceURI, "path");
      shape.setAttribute("d", path);
      icon.append(shape);
      const control = node(typeof type === "string" ? "input" : "select");
      fields[key] = control;
      control.id = "theme-" + key;
      if (typeof type === "string") control.type = type;
      else options(control, type);
      // Some WebKit ports expose a text field instead of a native color picker.
      if (type === "color" && control.type !== "color") {
        control.type = "text";
        control.pattern = "#[a-fA-F0-9]{6}";
        control.placeholder = "#RRGGBB";
        control.maxLength = 7;
        control.spellcheck = false;
      }
      const continuous = type === "color" || type === "range";
      control.addEventListener(continuous ? "input" : "change", () => {
        if (type === "color" && !color(control.value, "")) {
          note.textContent = "Enter a six-digit hex color, such as #FF537B.";
          return;
        }
        if (Object.hasOwn(launchspace.options, key)) {
          launchspace.change(key, control.checked);
          refresh();
          return;
        }
        if (key === "fullscreen") {
          launchFullscreen = control.checked;
          void setFullscreen(launchFullscreen);
        } else if (type === "range") custom[key] = control.valueAsNumber;
        else if (key === "mode") mode = control.value;
        else custom[key] = control.type === "checkbox" ? control.checked : control.value;
        if (continuous) {
          if (type === "color") label.style.setProperty("--swatch", control.value);
          if (!inputFrame) inputFrame = requestAnimationFrame(() => { save(); refresh(); });
          return;
        }
        save();
        refresh();
      });
      if (continuous) control.addEventListener("change", () => {
        if (inputFrame) { save(); refresh(); }
      });
      label.append(icon, node("span", "", title), control);
      host.append(label);
    }
    const circle = "M12 2a10 10 0 1 1 0 20 10 10 0 1 1 0-20Z";
    const grid = "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z";
    const picture = "M3 4h18v16H3z M3 17l6-6 4 4 3-3 5 5 M15 8h1";
    row(appearance, "mode", "Theme", modes, circle + " M12 2v20");
    row(appearance, "icon", "In-App Icon", icons, "M16 3H7q-4 0-4 4v10q0 4 4 4h10q4 0 4-4V9 M19 2a2 2 0 1 0 .1 0");
    const mark = node("img", "brand-icon");
    mark.alt = "";
    mark.src = document.querySelector(".brand-icon").src;
    fields.icon.parentElement.firstChild.replaceWith(mark);
    for (const [title, options] of launchspace.groups) {
      const rows = node("div", "theme-group");
      launch.append(node("h4", "", title), rows);
      for (const [key, label, symbol] of options) {
        row(rows, key, label, "checkbox", circle);
        const glyph = node("b", "theme-glyph", symbol);
        glyph.setAttribute("aria-hidden", "true");
        fields[key].parentElement.firstChild.replaceWith(glyph);
      }
    }
    const effect = group("Appearance");
    row(effect, "base", "Base Theme", palettes, circle + " M12 2a10 10 0 0 1 0 20Z");
    row(effect, "glass", "Liquid Glass", "checkbox", "M12 2Q5 11 5 15a7 7 0 0 0 14 0Q19 11 12 2Z M8 15q0 3 3 4");
    row(effect, "blur", "Scroll Edge Blur", blur, "M4 3h16v18H4z M4 7h16 M4 17h16");
    const accent = group("Tint Color", launch);
    row(accent, "tint", "Tint Color", tints, circle);
    row(accent, "color", "Choose Custom Color", "color", "M4 16L17 3l4 4L8 20H4z M14 6l4 4");
    row(accent, "frame", "Choose Frame Color", "color", "M3 4h18v16H3Z M6 7h12v10H6Z");
    row(accent, "separate", "Custom Library Buttons", "checkbox", grid);
    row(accent, "home", "Library Buttons Color", "color", circle);
    const art = group("Artwork Workspace");
    row(art, "layout", "Artwork Layout", layouts, picture);
    row(art, "background", "Background Style", backgrounds, "M3 7l9-5 9 5-9 5z M3 12l9 5 9-5 M3 17l9 5 9-5");
    row(art, "dimming", "Background Dimming", "range", circle + " M12 2v20");
    const dimming = fields.dimming;
    dimming.min = "0";
    dimming.max = "100";
    const amount = node("span", "dimming-value");
    amount.setAttribute("aria-hidden", "true");
    dimming.after(amount);
    row(art, "style", "Control Style", styles, "M3 6h18v12H3z M7 10h4 M7 14h10");
    const display = group("Display Options", appearanceColumn);
    row(display, "fullscreen", "Launch Full Screen", "checkbox", "M3 9V3h6 M15 3h6v6 M21 15v6h-6 M9 21H3v-6");
    fields.fullscreen.disabled = !enterFullscreen;
    display.after(node("p", "settings-subcopy", enterFullscreen
      ? "Full screen starts on your first tap, click or keypress after launch."
      : "This browser does not support full screen. Try Add to Home Screen."));
    const reset = node("button", "minor-button", "Reset Custom Theme");
    reset.type = "button";
    reset.addEventListener("click", () => {
      custom = readCustom({icon: custom.icon});
      save();
      refresh();
    });
    launch.append(reset);

    function refresh() {
      for (const [key, field] of Object.entries(fields)) {
        if (key === "fullscreen") field.checked = launchFullscreen;
        else if (field.type === "checkbox") field.checked = launchspace.options[key] ?? custom[key];
        else {
          const value = key === "frame" ? custom.frame || defaultLine : key === "mode" ? mode : custom[key];
          if (field.value !== String(value)) field.value = value;
        }
      }
      extras.hidden = accent.parentElement.hidden = reset.hidden = mode !== "custom";
      dimming.parentElement.hidden = custom.background !== "artwork";
      amount.textContent = custom.dimming + "%";
      dimming.setAttribute("aria-valuetext", amount.textContent);
      fields.color.parentElement.style.setProperty("--swatch", custom.color);
      fields.frame.parentElement.style.setProperty("--swatch", fields.frame.value);
      fields.home.parentElement.style.setProperty("--swatch", custom.home);
      fields.color.parentElement.hidden = custom.tint !== "custom";
      fields.home.parentElement.hidden = !custom.separate;
      note.textContent = temporary || launchspace.temporary() ? "Storage unavailable. Theme changes apply to this page only."
        : "Theme, icon and launch preferences save automatically in this browser for all profiles. The icon changes the WebGUI logo only.";
    }
    refresh();
    return panel;
  }
  return {settings};
})();
