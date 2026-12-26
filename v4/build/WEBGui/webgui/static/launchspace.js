// Presentation only. Never stage the placeholder, the halo or the display canvas.
const launchspace = (() => {
  const key = "splined.browser-preview.launch.v1";
  const logo = "/assets/splined-app-icon.png";
  const groups = [
    ["Artwork Launchspace", [
      ["unknown", "Apply Unknown Artist Portrait & Banner", "☺︎"],
      ["system", "System Default", "🌐︎"],
      ["cards", "Artist / Album Cards", "𖦹"],
      ["biography", "Artist / Biography", "☯︎"],
    ]],
    ["Banner Background", [
      ["banner", "Banner Default", "🌐︎"],
      ["stretch", "Banner Stretch", "☯︎"],
      ["resolution", "High Resolution", "𖢥"],
      ["halo", "Halo Effect", "𖢥"],
    ]],
  ];
  const options = {unknown:true, system:true, cards:false, biography:false,
    banner:true, stretch:false, resolution:true, halo:false};
  const modes = ["system", "cards", "biography"];
  let unavailable = false, first = true, bioId = "";
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    for (const name of Object.keys(options)) if (typeof saved?.[name] === "boolean") options[name] = saved[name];
    selectMode(modes.find(name => options[name]));
  } catch { /* Use in-memory defaults. */ }
  function selectMode(name = "system") {
    for (const mode of modes) options[mode] = mode === name;
  }
  function change(name, value) {
    if (modes.includes(name)) selectMode(value ? name : "system");
    else options[name] = value;
    try { localStorage.setItem(key, JSON.stringify(options)); unavailable = false; }
    catch { unavailable = true; }
    if (state.artist && !state.album) renderHeroPortrait(state.artist);
    show();
    displayProfiles.sync();
  }
  async function start(announce) {
    first = false;
    if (!options.system && !state.pendingArtistSelection && !state.pendingAlbumSelection) {
      const eligible = state.artists.filter(a => artistDisplayNameRule(a).key === "artist_complete" &&
        mediaMatches(a, "artist"));
      if (eligible.length) {
        const artist = eligible[Math.floor(Math.random() * eligible.length)];
        const launchRequest = state.selectionRequest + 1;
        await chooseArtist(artist.id, false, announce);
        if (state.artist?.id === artist.id && !state.album && state.selectionRequest === launchRequest) {
          markSelectedArtist(state.artist);
          renderLibrary();
          if (options.biography) bioId = artist.id;
          displayProfiles.showLaunchArtist();
        }
        return;
      }
    }
    if (announce) setStatus("Library ready · Select an Artist");
    displayProfiles.sync();
  }
  function dismiss() { first = false; bioId = ""; }
  function missing(artist) { return artist && artistDisplayNameRule(artist).key === "artist_missing_art"; }
  function portrait(artist) {
    if (!artist) return "";
    if (missing(artist)) return options.unknown ? "/assets/Unknown Artist Portrait.png" : logo;
    return artist.portrait || "";
  }
  function banner(artist) {
    if (!artist || !options.banner) return logo;
    if (missing(artist)) return options.unknown ? "/assets/Unknown Artist Banner.png" : logo;
    return artist.banner || artist.portrait || logo;
  }

  const scene = $("overviewScene"), canvas = $("bannerDisplay"), bio = $("launchBio");
  const original = new Image();
  let source = "", size = "";
  function paint() {
    if (!source || !original.complete || !original.naturalWidth || !scene.clientWidth ||
        !(options.resolution || options.halo) || source === logo) {
      canvas.hidden = true;
      return;
    }
    const ratio = window.devicePixelRatio || 1;
    const scale = Math.min(1, ratio * Math.max(scene.clientWidth / original.naturalWidth,
      scene.clientHeight / original.naturalHeight));
    const width = Math.round(original.naturalWidth * scale);
    const height = Math.round(original.naturalHeight * scale);
    if (!width || !height) return;
    const signature = [source,width,height,options.stretch].join("|");
    if (size !== signature) {
      size = signature;
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d");
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(original, 0, 0, width, height);
    }
    canvas.hidden = false;
  }
  original.onload = paint;
  original.onerror = () => { canvas.hidden = true; };
  const monitor = new ResizeObserver(paint);
  monitor.observe(scene);
  window.addEventListener("resize", paint);
  function show() {
    const artist = state.artist;
    const next = artist && !state.album ? banner(artist) : "";
    if (next !== source) {
      source = next;
      size = "";
      canvas.hidden = true;
      if (source) original.src = imageSource(source);
      else original.removeAttribute("src");
    }
    const url = source ? "url(" + JSON.stringify(imageSource(source)) + ")" : "none";
    if (scene.dataset.source !== source) {
      scene.dataset.source = source;
      scene.style.backgroundImage = url;
      $("artistActions").style.setProperty("--halo-art", url);
    }
    const stretch = !!source && source !== logo && options.stretch;
    scene.classList.toggle("stretch-banner", stretch);
    scene.classList.toggle("logo-banner", source === logo);
    scene.classList.toggle("halo-banner", options.halo && source !== logo && !!source);
    paint();
    if (bioId && bioId === artist?.id) {
      const photo = portrait(artist) || logo;
      const img = bio.querySelector("img");
      if (img.getAttribute("src") !== photo) img.src = photo;
      bio.style.setProperty("--bio-image", "url(" + JSON.stringify(photo) + ")");
      const top = bio.querySelector(".launch-banner");
      top.style.backgroundImage = url;
      top.style.backgroundSize = stretch ? "100% 100%" : "contain";
      const title = bio.querySelector("h2"), copy = bio.querySelector("p");
      if (title.textContent !== artist.name) title.textContent = artist.name;
      const text = state.biographyText || "No biography available.";
      if (copy.textContent !== text) copy.textContent = text;
      return true;
    }
    return false;
  }
  bio.querySelector("button").onclick = () => { dismiss(); displayProfiles.sync(); };
  return {groups, options, change, show, start, dismiss, portrait,
    pending: () => first, temporary: () => unavailable};
})();
