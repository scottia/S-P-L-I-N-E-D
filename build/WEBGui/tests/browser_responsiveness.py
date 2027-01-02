"""Offline WebGUI regression. Run with Python Playwright and Chromium.

Set SPLINED_TEST_BROWSER_CHANNEL to msedge or chrome to use an installed
browser. Requests are intercepted locally. No media or database required.
"""
from pathlib import Path
import os
from playwright.sync_api import sync_playwright

STATIC = Path(__file__).resolve().parents[1] / "webgui" / "static"
FILES = {p.name for p in STATIC.iterdir() if p.is_file()}


def serve(route):
    name = route.request.url.split("?")[0].split("/")[-1] or "index.html"
    if name in FILES:
        return route.fulfill(path=STATIC / name)
    if name == "fresh":
        return route.fulfill(content_type="image/svg+xml",
                             body='<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"/>')
    return route.fulfill(json={"authenticated": False})


def check_action_tints(controls):
    assert controls.count()
    assert controls.evaluate_all("""buttons => buttons.every(button=>{
      const s=getComputedStyle(button);
      const sample=document.createElement("span");
      sample.style.color=s.color;
      sample.style.backgroundColor="color-mix(in srgb,currentColor 12%,transparent)";
      document.body.append(sample);
      const ok=s.backgroundColor===getComputedStyle(sample).backgroundColor
        && s.borderRadius==="24px" && s.borderTopWidth==="1px";
      sample.remove();
      return ok;
    })""")


def check_comp_album_colors(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 960})
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof renderCompWorkspace === 'function' && !!state.server")
    page.evaluate("""() => {
      document.body.className="authenticated";
      state.libraryReady=false;
      state.libraryLoading=false;
      state.libraryMode=state.editorMode="fallback";
      state.server={authenticated:true, mode:"write",
        comp_report_policy:{classification:{track_rows:{green:{},blue:{},purple:{}}}},
        media_classification:{types:{artist_complete:"ARTIST",album_name_mismatched:"ALBUM"},
          enabled:{artist_complete:true},ranks:{artist_complete:2,album_name_mismatched:4},
          colors:{artist_complete:["#32DDA0"],album_name_mismatched:["#9834FF"]},disabled:{}}};
      const album={id:"1960",name:"Billboard Hot 100 Singles of 1960",artist_name:"Various Artists",
        tracks:100,library_group:"fallback",last_known_comp:{complete:true,mismatched:false}};
      state.albumsIndex=[album,{...album,id:"misc",library_group:"misc-curated"},
        {...album,id:"pending",last_known_comp:null},{...album,id:"issue",last_known_comp:{mismatched:true}}];
      renderLibraryContents();
    }""")
    def color(selector):
        return page.locator(selector).evaluate("e=>getComputedStyle(e).color")
    row = '#artistList .album-row[data-album-id="1960"] strong'
    green = "rgb(50, 221, 160)"
    assert color(row) == green, color(row)
    assert color('#artistList .album-row[data-album-id="misc"] strong') == green
    assert color('#artistList .album-row[data-album-id="issue"] strong') == "rgb(152, 52, 255)"
    assert color('#artistList .album-row[data-album-id="pending"] strong') != green
    assert page.evaluate('mediaFilterProjection().counts.get("artist_complete")') == 2
    page.evaluate("""() => {
      state.album=state.albumsIndex[0];
      state.fallbackTracks=Array.from({length:100},(_,i)=>({key:"k"+i,file:i+".mp3",
        status:i===99?"blue":"green",completed:i!==99}));
      renderLibraryContents(); renderCompWorkspace(); displayProfiles.sync();
    }""")
    heading = "#fallbackReport .fallback-report-album strong"
    assert color(row) != green and color(heading) != green
    page.evaluate("""() => {
      const last=state.fallbackTracks[99];
      applyCompTrackStatus(last,{status:"green",completed:true});
      patchCompChecks([last]);
    }""")
    assert color(heading) == green
    page.evaluate("()=>{renderCompWorkspace();renderLibraryContents();}")
    assert color(row) == color("#reportName") == green
    page.evaluate("""() => {
      state.fallbackAlbumNameEvidence.set("1960",{tracks:state.fallbackTracks,trackCount:100});
      state.album=null;state.fallbackTracks=[];state.albumsIndex[0].last_known_comp=null;
      state.server.media_classification.colors.artist_complete=["#1B9DE5"];
      renderLibraryContents();
    }""")
    assert color(row) == "rgb(27, 157, 229)"
    page.evaluate("()=>{state.server.media_classification.disabled.key_name=true;renderLibraryContents()}")
    assert color(row) != "rgb(27, 157, 229)"
    page.close()


def check_artist_art_cover_filter(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 960}, has_touch=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.add_init_script("""localStorage.setItem("splined.browser-preview.filter-locks.v1",
        JSON.stringify({candidate:{entries:[["range:BelowMinimum","disregarded"]]}}))""")
    # 15 online results below the album minimum and two larger local files.
    remote = [dict(kind="artist" if i < 8 else "banner", source="FanartTV", acceptable=True,
                   image=f"/fresh?remote-{i}", width=900 if i < 8 else 2400, height=900)
              for i in range(15)]
    page.route("**/api/search/artist", lambda route: route.fulfill(json={"candidates": remote, "warnings": []}))
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof searchArtist === 'function' && !!state.server")
    page.evaluate("""async () => {
      document.body.className="authenticated";
      state.libraryReady=state.libraryLoading=false;
      state.server={authenticated:true,mode:"write",comp_report_policy:{
        classification:{track_rows:{green:{},blue:{},purple:{}}}}};
      state.editorMode="artist";state.libraryMode="artists";
      state.artist={id:"artist",name:"Artist",albums:[],local_candidates:["artist","banner"].map(kind=>({
        image:"/fresh?local-"+kind,source:"Local",kind,acceptable:true,width:1400,height:1200}))};
      enterArtistArt();
      await searchArtist();
      if(!state.candidateFilterLocked || state.candidates.length!==17) throw Error("fixture failed");
    }""")
    grid = page.locator("#candidateGrid")
    count = grid.locator(".candidate-card").count()
    assert count == 17, count
    assert grid.locator(".candidate-card.banner").count() == 8
    assert grid.locator(".candidate-resolution.metric-below-minimum").count() == 0
    assert "2400 × 900" in grid.text_content()
    page.evaluate("""async () => {
      displayProfiles.sheet("media");
      if($("candidateColumn").offsetWidth || !$("mediaColumn").offsetWidth)
        throw Error("Artist Art should only show Media Filter");
      displayProfiles.sheet("");
      const cards=()=>$("candidateGrid").querySelectorAll(".candidate-card").length;
      const sources=()=>$("candidateResultControls").querySelectorAll("input");
      for(const key of ["type:ArtistImage","type:Other","source:fanarttv","policy:Acceptable"])
        state.candidateFilters.set(key,"disregarded");
      state.activeSource="itunes";
      $("candidateSearch").value="album only";
      renderCandidates();
      if(cards()!==17 || !sources()[0].checked) throw Error("inherited cover filters");
      sources()[1].click();
      if(cards()!==2 || !sources()[1].checked || state.activeSource!=="itunes")
        throw Error("temporary provider choice changed cover filters");
      await searchArtist();
      if(cards()!==17 || !sources()[0].checked || $("candidateSearch").value!=="album only" ||
         state.candidateFilters.get("type:ArtistImage")!=="disregarded") throw Error("search changed filters");
      filterLocks.restoreCandidates();
      selectCandidate(state.candidates[2],"artist");
      if($("fileSizes").querySelector(".metric-below-minimum") || $("review").dataset.quality.includes("BelowMinimum"))
        throw Error("portrait labelled as a below-minimum cover");
      sources()[1].click();
      for(const mode of ["album","artist","fallback"]) {
        state.editorMode=mode;state.compReportVisible=mode==="artist";
        state.workspace="find";
        state.album={id:"album",name:"Album",tracks:1,artist_id:"artist"};
        const small={kind:"cover",image:"/fresh?small",width:900,height:900,acceptable:true};
        const valid={...small,width:1200,height:1200};
        state.candidates=[small,valid];
        renderCandidateTypeChips();
        displayProfiles.sheet("media");
        if(!$("candidateColumn").offsetWidth) throw Error("missing Candidate Filter in "+mode);
        displayProfiles.sheet("");
        const excluded=$("candidateRangeChips").querySelector(".disregarded");
        if(!state.candidateFilterLocked || $("candidateRangeChips").hidden || !excluded?.disabled ||
           excluded.querySelector(".filter-count").textContent!=="1" ||
           candidateVisible(small) || !candidateVisible(valid) ||
           !candidateVisible({...small,range_class:"Ideal"})) throw Error("cover filter changed in "+mode);
      }
    }""")
    assert not errors, errors
    page.close()


def check_edited_artwork(browser):
    page = browser.new_page(viewport={"width": 1600, "height": 1168}, has_touch=True)
    page.route("**/*", serve)
    page.add_init_script("""localStorage.setItem("splined.browser-preview.theme","custom");
        localStorage.setItem("splined.browser-preview.custom-theme.v1",
          JSON.stringify({background:"artwork", dimming:100, layout:"expanded"}))""")
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof applyPreviewEffects === 'function' && !!state.server")
    page.evaluate("""() => {
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",animate_webp_preview:true,
        comp_report_policy:{classification:{track_rows:{green:{},blue:{},purple:{}}}}};
      state.editorMode=state.libraryMode="fallback";
      state.album={id:"chart",name:"Chart",tracks:1};
      const image=document.createElement("canvas").toDataURL();
      state.fallbackTrack={key:"blue",file:"Blue.mp3",title:"Blue",status:"green",image};
      state.fallbackTracks=[state.fallbackTrack];
      state.fallbackReportExpanded=true;
      state.queuedDecision={jobId:204,nonce:"prompt",jobKind:"comp",kind:"musicbrainz-results",
        payload:{album_id:"chart",track_keys:["blue"]},context:{album_id:"chart",track_key:"blue",
          musicbrainz_retry:{message:"MusicBrainz returned HTTP 503"}},options:[],selectedExisting:0,
        existingArtwork:[{image,kind:"embedded-track",title:"Chart"}]};
      renderCompWorkspace(); renderMusicBrainzWorkspace(); renderReview(); displayProfiles.sync();
      window.preparations=[];
      postPreview=async (url,body)=>{
        if(url.includes("thumbnail-preview")) preparations.push(structuredClone(body));
        return {image,width:768,height:768,prepared_id:"edit-"+preparations.length,sha256:"digest"};
      };
      submitQueuedDecision=async value=>{window.written=JSON.parse(value)};
    }""")
    retry = page.locator(".musicbrainz-identity .mb-retry")
    assert retry.inner_text() == "MusicBrainz Retry"
    check_action_tints(retry)
    style = retry.evaluate("""e=>{const s=getComputedStyle(e);
      return [s.color,parseFloat(s.fontSize),s.justifySelf,s.textAlign]}""")
    assert style[0] == "rgb(255, 133, 133)" and style[1] >= 17 and style[2:] == ["start", "left"], style
    assert page.evaluate("""async () => {
      await prepareCompThumbnail({announce:false});
      const img=$("selectedFrame").firstElementChild;
      renderReview();
      return img===$("selectedFrame").firstElementChild && !$("themeBackdrop");
    }""")
    # Edit after a previous preparation, then embed before the debounce expires.
    page.evaluate("""async () => {
      $("adjustArt").click();
      for(const [key,value] of [["Clarity",27],["Exposure",-14]]) {
        const tile=document.querySelector('#effectPanel [data-effect="'+key+'"]');
        tile.click();
        const range=tile.closest("section").querySelector("input[type=range]");
        range.value=value;
        range.dispatchEvent(new Event("input"));
      }
      await writeArtworkOnce();
    }""")
    edited = {"Clarity": 27, "Exposure": -14, "_profile": True}
    assert page.evaluate("preparations.map(p=>p.adjustments)") == [{}, edited]
    assert page.evaluate("written.action") == "webgui-embed-existing"
    assert page.evaluate("written.artwork.prepared_id") == "edit-2"
    assert page.evaluate("written.artwork.adjustments") == edited
    assert page.evaluate("""async () => {
      state.queuedDecision=state.pendingCompWrite=state.fallbackTrack=null;
      clearCompDerivedPreview();
      state.editorMode="album"; state.libraryMode="artists";
      state.album={id:"solo",name:"Local",tracks:1,album_mbid:""};
      state.selectedCover={image:"/api/image/upload",uploaded:true};
      renderReview();
      if($("embedBatchButton").disabled || albumEmbeddingEligible(state.album)) return false;
      let staged;
      window.fetch=async (url,options)=>{
        if(url==="/api/jobs" && options?.method==="POST"){
          staged=JSON.parse(options.body);
          return Response.json({already_queued:true});
        }
        return Response.json([]);
      };
      await stageAlbumOnce();
      return staged.kind==="embed-album" && staged.payload.owner_selected === true &&
        staged.payload.image==="/api/image/upload" && !$("themeBackdrop");
    }""")
    page.close()


def check_artwork_presets(browser):
    page = browser.new_page(viewport={"width": 1600, "height": 1168}, has_touch=True)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", serve)
    page.route("**/api/settings/artwork-preset", lambda route:
               route.fulfill(json={"active": route.request.post_data_json["index"]}))
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof renderArtworkEnhancement === 'function' && !!state.server")
    page.evaluate("""() => {
      const panel = document.createElement("div");
      panel.className = "settings-dialog";
      document.body.append(panel);
      renderArtworkEnhancement(panel, {}, (index,preset,graphical) => {
        graphical.adjustment_presets[index] = preset;
        applyGraphicalEnhancement(graphical);
        window.savedPreset = preset;
      });
      const root=document.documentElement, base=root.dataset.theme;
      root.dataset.theme="light";
      const label=panel.querySelector(".preset-choice>span"), slider=panel.querySelector(".enhancement-default-slider label");
      const sample=document.createElement("span");
      sample.style.color="var(--yellow)";
      panel.append(sample);
      if(![label,slider].every(el=>getComputedStyle(el).color===getComputedStyle(sample).color))
        throw Error("Light settings labels bypassed the palette");
      sample.remove();
      root.dataset.theme=base;
      panel.querySelectorAll(".preset-choice input")[1].click();
      const name = panel.querySelector('[aria-label="Custom A preset name"]');
      if(name.maxLength !== 20) throw Error("preset name length");
      name.value = "Portrait Contrast 04";
      const change = (id, value) => {
        const control = $("enhancement-slider-" + id);
        control.value = value;
        control.dispatchEvent(new Event("input"));
      };
      change("clarity", 37);
      change("exposure", -16);
      change("hue", 151);
      panel.querySelector(".enhancement-preset-actions button:last-child").click();
      panel.remove();
    }""")
    page.wait_for_function("() => window.savedPreset")
    assert page.evaluate("savedPreset.filters.Clarity") == 37
    assert page.evaluate("savedPreset.values[4]") == -16
    page.evaluate("""() => {
      document.body.className="authenticated";
      state.libraryReady=state.libraryLoading=false;
      state.server={authenticated:true,mode:"write",comp_report_policy:{
        classification:{track_rows:{green:{},blue:{},purple:{}}}}};
      const image=document.createElement("canvas").toDataURL();
      state.editorMode=state.libraryMode="fallback";
      postPreview=async()=>({image,width:720,height:720});
      state.album={id:"record",name:"COMP test",tracks:1};
      state.fallbackTrack={key:"track",file:"track.mp3",title:"Track",status:"green",image};
      state.fallbackTracks=[{...state.fallbackTrack}];
      state.fallbackPreviewMode=state.fallbackReportExpanded=true;
      renderCompWorkspace();renderReview();displayProfiles.sync();
      window.changePane = (id,pane,key) => {
        const node=$(pane), width=key==="ArrowRight";
        const size=()=>width?node.offsetWidth:node.offsetHeight;
        const before=size();
        if(!$(id).offsetWidth) throw Error("hidden "+id);
        $(id).dispatchEvent(new KeyboardEvent("keydown",{key}));
        if(size()===before) throw Error(id+" unchanged at "+before);
      };
      changePane("tracksSplitter","trackList","ArrowRight");
      changePane("reviewSplitter","liveArtwork","ArrowRight");
      $("toggleFit").click();
      changePane("fitSplitter","review","ArrowDown");
      window.checkEditor = kind => {
        if($("effectPanel").hidden) $("adjustArt").click();
        const preset=$("effectPanel").querySelector('[data-preset="1"]');
        if(preset?.textContent!==savedPreset.name) throw Error("missing name "+kind);
        preset.click();
        const fx=state.fx[kind];
        if(fx.Clarity!==37 || fx.Exposure!==-16 || fx.Hue!==151) throw Error("values "+kind);
        if($("undoUpscale").hidden) throw Error("missing Original after preset click in "+kind);
        if($("effectPanel").querySelectorAll("[data-effect]").length!==19) throw Error("slider count");
        for(const [name,,,min,max] of ART_SLIDERS) {
          const tile=$("effectPanel").querySelector('[data-effect="'+name+'"]');
          tile.click();
          const input=tile.closest("section").querySelector('input[type="range"]');
          if(+input.min!==min || +input.max!==max || +input.value!==fx[name]) throw Error("range "+name);
        }
      };
      checkEditor("comp");
    }""")
    page.evaluate("""async () => {
      cancelArtworkPreviewRender();
      const thumb="/api/fallback/thumbnail?id=record&key=track";
      const track=state.fallbackTracks[0];
      applyCompTrackStatus(track,{status:"green",thumbnail:thumb,front_sha256:"before"});
      const original=track.thumbnail;
      window.fetch=async url=>String(url).includes("track-status")
        ? Response.json({status:"green",thumbnail:thumb,front_sha256:"after",completed:true})
        : Response.json({image:"/api/image/fresh",width:720,height:720,bytes:1500});
      await refreshQueuedAlbumAfterSave({kind:"comp",id:"edit",payload:{album_id:"record",track_keys:["track"]}});
      if(original===track.thumbnail || state.fallbackTrack.image!=="/api/image/fresh")
        throw Error("stale row or saved preview");
      state.fallbackTrack=null;
      state.editorMode="album";state.libraryMode="artists";
      const image=document.createElement("canvas").toDataURL();
      state.album={id:"album",name:"Album",tracks:1,cover:image,artist_id:"artist"};
      state.artist={id:"artist",name:"Artist",albums:[state.album],portrait:image,banner:image};
      state.selectedCover={image};
      renderReview();displayProfiles.sync();
      changePane("albumsSplitter","albumReviewList","ArrowRight");
      state.upscalePreview={image};
      setEffect("album","Clarity",15);
      if(state.fx.album.Exposure!==-16 || state.fx.album.Hue!==151)
        throw Error("editing upscale dropped the other active preset values");
      state.upscalePreview=null;
      checkEditor("album");
      state.album.cover="/api/image/fresh";
      state.album.candidates=[{image:"/api/image/another"},{image:state.album.cover}];
      state.upscalePreview={image};
      showSavedCover();
      if(editableArtworkSource()!==state.album.cover || artEditor.squareEdited("album"))
        throw Error("saved cover replaced by another folder image or re-edited");
      state.editorMode="artist";state.workspace="enhance";state.album=null;
      state.radioArtist=true;state.radioCurrent=state.radioBanner=false;
      state.selectedPortrait={image};
      renderReview();displayProfiles.sync();
      checkEditor("artist");
      state.radioBanner=true;
      state.selectedBanner={image:"/fresh?banner"};
      renderReview();displayProfiles.sync();
      $("undoUpscale").click();
      const originals=$("originalArtwork").querySelectorAll("img");
      if(originals.length!==2 || originals[0].src!==image || originals[1].getAttribute("src")!=="/fresh?banner")
        throw Error("wrong package sources");
      window.dispatchEvent(new PopStateEvent("popstate"));
      if($("originalArtwork")?.open || !artistArtworkActive() || state.fx.artist.Clarity!==37)
        throw Error("Back left the filtered editor");
      cancelArtworkPreviewRender();
    }""")
    assert not errors, errors
    page.close()


def check_status_channels(browser):
    page = browser.new_page(viewport={"width": 3440, "height": 1300}, has_touch=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.set_default_timeout(5000)
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("()=>typeof searchArtist==='function' && !!state.server")
    page.evaluate("""()=>{
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write"};
      state.libraryMode="artists";
      state.artist={id:"d",name:"Dusty Springfield",portrait:"/fresh",banner:"/fresh",albums:[]};
      state.editorMode="artist";
      enterArtistArt();
      displayProfiles.sync();
      applyStatusBarPreferences({intensity:"Mild",position:"Middle",size:"Small"});
      window.searchCalls=0;
      const old=window.fetch;
      window.fetch=(url,opts)=>{
        if(url==="/api/search/artist"){
          searchCalls++;
          return new Promise(resolve=>{window.finishSearch=()=>resolve(Response.json({
            candidates:[{kind:"artist",source:"Navidrome",image:"/fresh"}],warnings:[]}))});
        }
        if(url==="/api/search/album"){
          const filtered="('coverartarchive', 'policy-filtered: Reference is not primary/front under active source policy')";
          const forbidden="('deezer', 'artwork download returned HTTP 403 (https://example.invalid/album/image)')";
          const candidates=Array.from({length:18},(_,i)=>({source:"iTunes",kind:"cover",image:"/fresh?"+i,width:1500,height:1500}));
          return Promise.resolve(Response.json({warnings:[filtered,filtered,filtered,filtered,forbidden],candidates}));
        }
        return old(url,opts);
      };
    }""")
    bar = page.locator("#status")
    page.locator("#searchButton").tap()
    page.wait_for_function("()=>searchCalls===1")
    assert bar.inner_text().count("Searching configured artist-image sources for Dusty Springfield") == 1
    page.locator("#themedPackaging").tap()
    page.evaluate("()=>{for(let i=0;i<5;i++)renderProcessingStatus()}")
    assert bar.get_attribute("data-working") == "true"
    assert "In process" in bar.inner_text() and "Themed Packaging adjustments active" in bar.inner_text()
    assert "Searching configured" in bar.inner_text()
    page.evaluate("finishSearch()")
    page.wait_for_function("()=>!state.artistArtSearch")
    assert bar.get_attribute("data-working") == "false"
    assert "1 online candidate" in bar.inner_text()
    page.evaluate("applyStatusBarPreferences({intensity:'Full'})")
    assert "Themed Packaging adjustments active" in bar.inner_text()
    assert bar.inner_text().count("1 online candidate") == 1
    # A late response cannot replace the cancellation or restart the progress bar.
    page.locator("#searchButton").tap()
    page.wait_for_function("()=>searchCalls===2")
    page.locator("#displayStop").tap()
    page.evaluate("finishSearch()")
    page.wait_for_function("()=>!state.artistArtSearch && !$('status').classList.contains('busy')")
    assert "Artist Art search stopped" in bar.inner_text()
    assert page.evaluate("searchCalls") == 2
    page.evaluate("""async()=>{
      state.editorMode="album";
      state.album={id:"a",artist_id:"d",artist_name:state.artist.name,name:"A Girl Called Dusty",tracks:20,candidates:[]};
      state.artist.albums=[state.album];
      renderWorkspace();displayProfiles.sync();
      applyStatusBarPreferences({intensity:"Mild",size:"Small",position:"Middle"});
      setStatus("Album artwork ready");
      await searchAlbum();
    }""")
    for width in (3440, 1280):
        page.set_viewport_size({"width": width, "height": 960})
        assert bar.get_attribute("data-position") == "middle"
        text = bar.inner_text()
        assert "18 online candidates" in text and "Deezer HTTP 403" in text
        assert "Cover Art Archive skipped 4 non-front images" in text
        assert "policy-filtered" not in text and "https://" not in text
        assert page.locator("#processingOutcome").evaluate("el=>el.clientWidth>0 && el.scrollWidth<=el.clientWidth")
    assert page.evaluate("""()=>state.sourceDiagnostics.length===5 && state.candidates.length===18
      && sourceDiagnosticStatus(state.sourceDiagnostics,"deezer").status==="unavailable"
      && sourceDiagnosticStatus(state.sourceDiagnostics,"coverartarchive").status==="filtered" """)
    assert page.evaluate("""()=>{
      applyStatusBarPreferences({intensity:"Aggressive"});
      setStatus("Themed Packaging adjustments active");
      const job={id:"job",kind:"embed-album",state:"running",payload:{name:"Dusty in Memphis"},
        progress:{completed:3,total:14,message:"Embedding track artwork"}};
      state.jobs=[job];
      setStatus(job.progress.message,"busy");
      renderProcessingStatus();
      const status=$("status").innerText;
      return status.includes("3/14 tracks") && status.includes("Themed Packaging adjustments active")
        && status.includes("18 online candidates") && status.split("Embedding track artwork").length===2;
    }""")
    assert not errors, errors
    page.close()


def check_persistent_artwork_preset(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 960}, has_touch=True)
    errors, choices = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)

    def persist(route):
        selection = route.request.post_data_json
        assert set(selection) == {"index", "preset"}
        choices.append(selection["index"])
        route.fulfill(json={"active": choices[-1]})

    page.route("**/api/settings/artwork-preset", persist)

    def load_editor():
        page.goto("http://localhost/")
        page.wait_for_function("() => typeof renderReview === 'function' && !!state.server")
        page.evaluate("""index => {
          document.body.className="authenticated";
          state.libraryReady=state.libraryLoading=false;
          state.server={authenticated:true,mode:"write",comp_report_policy:{
            classification:{track_rows:{green:{},blue:{},purple:{}}}}};
          const config=normalizeGraphicalEnhancement();
          Object.assign(config.adjustment_presets[1],{name:"Darkened Contrast",saved:true,
            filters:{Clarity:12},values:[5,1,-2,13,-4,-2,-6,5,0,0,0]});
          config.adjustment_presets[index].active=true;
          applyGraphicalEnhancement(config);
          state.editorMode="album";state.libraryMode="artists";
          state.album={id:"album",name:"Album",tracks:1,cover:"/fresh?saved",artist_id:"artist",candidates:[]};
          state.artist={id:"artist",name:"Artist",albums:[state.album]};
          window.choices=[{source:"itunes",image:"/fresh?A"},{source:"musicbrainz",image:"/fresh?B"}];
          state.selectedCover=choices[0];
          postPreview=async path=>{
            if(path.includes("upscale")) throw Error("fixture upscale failure");
            return {image:"/fresh?preview",width:1200,height:1200,prepared_id:"prepared",sha256:"sha"};
          };
          renderReview();displayProfiles.sync();
          if($("effectPanel").hidden) $("adjustArt").click();
          window.preset=i=>$("effectPanel").querySelector('[data-preset="'+i+'"]');
        }""", choices[-1] if choices else 0)

    load_editor()
    original = page.locator("#outputLine #undoUpscale")
    assert original.is_hidden()
    assert page.locator("#outputLine #undoUpscale + #upscaleButton").count() == 1
    page.evaluate("""() => {
      state.fx.album={_profile:true,_tint:"#FFB36B",Clarity:0};
      applyPreviewEffects();
      if(!$("undoUpscale").hidden) throw Error("preset metadata alone showed Original");
      setEffect("album","Exposure",-3);
      applyPreviewEffects();
      if($("undoUpscale").hidden) throw Error("missing Original for a detailed adjustment");
      setEffect("album","Exposure",0);
      applyPreviewEffects();
      if(!$("undoUpscale").hidden) throw Error("Original remained after resetting the last adjustment");
      state.upscalePreview={image:"/fresh?upscaled"};
      renderReview();
      if($("undoUpscale").hidden) throw Error("missing Original for upscale alone");
      $("undoUpscale").click();
      if(state.upscalePreview || !$("undoUpscale").hidden) throw Error("upscale undo failed");
    }""")
    page.evaluate("""async () => {
      preset(1).click();
      await artworkPresetSave;
      $("resetEnhancements").click();
      selectCandidate(choices[1],"cover");
      await showUpscalePreview();
      if(preset(1).getAttribute("aria-pressed")!=="true" || state.upscalePreview ||
          coverPayload().adjustments.Clarity!==12) throw Error("failed preview disabled custom filters");
    }""")
    assert original.is_visible()
    check_action_tints(original)
    before = page.evaluate("coverPayload()")
    original.tap(timeout=5000)
    preview = page.get_by_role("dialog", name="Original artwork")
    assert preview.locator("img").get_attribute("src") == "/fresh?B"
    check_action_tints(preview.get_by_role("button", name="Close"))
    preview.get_by_role("button", name="Close").tap()
    assert page.evaluate("coverPayload()") == before
    page.evaluate("""() => {
      setEffect("album","Clarity",17);
      if(coverPayload().adjustments.Contrast!==13) throw Error("other preset values lost");
      showSavedCover();
      if(artEditor.squareEdited("album") || Object.keys(coverPayload().adjustments).length || !$("undoUpscale").hidden)
        throw Error("preset reapplied to saved original");
      cancelArtworkPreviewRender();
    }""")
    assert choices == [1]
    load_editor()
    assert original.is_visible()
    page.evaluate("""() => {
      state.upscalePreview={image:"/fresh?upscaled"};
      renderReview();
    }""")
    original.tap()
    assert preview.locator("img").get_attribute("src") == "/fresh?A"
    preview.get_by_role("button", name="Undo Upscale").tap()
    assert page.evaluate("!state.upscalePreview && !$('undoUpscale').hidden")
    page.evaluate("""async () => {
      if(preset(1).getAttribute("aria-pressed")!=="true" || coverPayload().adjustments.Clarity!==12)
        throw Error("refresh lost the selected preset");
      state.editorMode=state.libraryMode="fallback";
      state.album={id:"chart",name:"Chart",tracks:1};
      state.fallbackTrack={key:"blue",file:"Blue.mp3",title:"Blue",status:"green",image:"/fresh?saved"};
      state.fallbackTracks=[state.fallbackTrack];state.fallbackReportExpanded=true;
      state.queuedDecision={jobId:204,nonce:"prompt",jobKind:"comp",kind:"musicbrainz-results",
        payload:{album_id:"chart",track_keys:["blue"]},context:{album_id:"chart",track_key:"blue"},
        options:[],selectedExisting:0,existingArtwork:choices.map((item,i)=>({...item,candidateNumber:i+1}))};
      renderCompWorkspace();renderMusicBrainzWorkspace();renderReview();displayProfiles.sync();
      state.upscalePreview={image:"/fresh?upscaled"};
      await selectExistingMusicBrainzArtwork(1);
      await showUpscalePreview();
      let written;
      submitQueuedDecision=async value=>{written=JSON.parse(value)};
      await writeArtworkOnce();
      if(written.number!==2 || written.artwork.upscale || written.artwork.adjustments.Clarity!==12 ||
          written.artwork.adjustments.Contrast!==13 || !written.artwork.prepared_id)
        throw Error("COMP lost preset or reused failed upscale");
      cancelArtworkPreviewRender();
    }""")
    load_editor()
    page.evaluate("""async () => {
      preset(0).click();preset(1).click();preset(0).click();
      await artworkPresetSave;
      if(activePresetIndex()!==0) throw Error("last choice lost");
    }""")
    assert choices == [1, 0, 1, 0]
    load_editor()
    assert page.evaluate('preset(0).getAttribute("aria-pressed")==="true" && !editorEffects("album").Clarity')
    page.route("**/api/settings/artwork-preset", lambda route:
               route.fulfill(status=400, json={"error":"fixture unavailable"}))
    page.evaluate("""async () => {
      preset(1).click();
      await artworkPresetSave;
      displayProfiles.sync();
      if(activePresetIndex()!==0 || preset(0).getAttribute("aria-pressed")!=="true" ||
         state.fx.album.Clarity!==12) throw Error("failed save lost local edit or showed unsaved preference");
    }""")
    assert not errors, errors
    page.close()


def check_single_album_review(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("()=>typeof chooseAlbum==='function' && !!state.server")
    page.evaluate("""()=>{
      document.body.className="authenticated";
      state.libraryReady=false;state.server={authenticated:true,mode:"write"};
      state.libraryMode="artists";state.editorMode="artist";
      const base={artist_id:"a",artist_name:"Earth, Wind & Fire",library_group:"artist",
        album_mbid:"0c8656c9-e3c2-3c4e-8e32-0c29468e7330",tracks:10,candidates:[]};
      const albums=[{...base,id:"first",name:"The Best of Earth, Wind & Fire, Volume 1"},
        {...base,id:"second",name:"Other"}, {...base,id:"saved",name:"Existing",cover:"/fresh?existing"}];
      state.artist={id:"a",name:base.artist_name,portrait:"/fresh",albums};
      window.searches=[];window.stops=[];window.writes=[];window.queueActions=[];
      const orig=window.fetch;
      window.fetch=async(url,opts)=>{
        if(url.startsWith("/api/album?")){
          const id=new URL(url,location.href).searchParams.get("id");
          return Response.json(albums.find(a=>a.id===id));
        }
        if(url==="/api/search/album"){
          const data=JSON.parse(opts.body);
          searches.push(data);
          return new Promise(resolve=>{window.finishAlbumSearch=()=>resolve(Response.json({
            candidates:[{name:"cover.jpg",kind:"cover",source:"Navidrome",acceptable:true,
              image:"/api/image/fresh?"+data.id,width:1425,height:1425}],warnings:[]}))});
        }
        if(url.startsWith("/api/search/album/progress?"))return Response.json({message:"",scan_preview:{
          album_id:searches.at(-1).id,sources:["iTunes"],
          images:[{source:"Navidrome",image:"/api/image/fresh?"+searches.at(-1).id}],
          available:[{source:"Navidrome",kind:"cover",width:1425,height:1425,
            image:"/api/image/fresh?"+searches.at(-1).id}]}});
        if(url==="/api/search/album/cancel"){
          stops.push(JSON.parse(opts.body).search_id);
          return Response.json({cancelled:true});
        }
        if(url==="/api/artwork/cover"){
          const data=JSON.parse(opts.body);
          writes.push(data.album_id);
          albums.find(a=>a.id===data.album_id).cover="/fresh?written";
          return Response.json({});
        }
        if(url.startsWith("/api/jobs") && opts?.method==="POST")queueActions.push(url);
        if(url==="/api/jobs")return Response.json([]);
        return orig(url,opts);
      };
      renderAll();displayProfiles.sync();
      window.openFirst=chooseAlbum("first");
    }""")
    page.locator("#arrivingArt figure").wait_for(state="visible")
    assert page.locator("#taskEditor").is_hidden()
    assert "Album 1 of 1 · The Best of Earth" in page.locator("#batchAlbum").inner_text()
    assert "iTunes" in page.locator("#batchTransition").inner_text()
    assert "Press LAUNCH" not in page.locator("body").inner_text()
    page.locator("#arrivingArt button").tap()
    page.locator("#taskEditor").wait_for(state="visible")
    assert page.evaluate("""async()=>{
      if (!state.incomingAlbum || state.selectedCover?.image!=="/api/image/fresh?first" ||
          !$("writeButton").disabled || !$("embedAlbumButton").disabled || !$("embedBatchButton").disabled ||
          $("upscaleButton").getAttribute("aria-disabled")==="true") return false;
      state.fx.album={Brightness:7};
      await writeArtwork(); await stageAlbum();
      return !writes.length && !queueActions.length;
    }""")
    page.evaluate("async()=>{finishAlbumSearch();await openFirst}")
    assert page.evaluate("""()=>!state.incomingAlbum && state.fx.album.Brightness===7 &&
        state.selectedCover?.acceptable && state.selectedCover===state.candidates[0]""")
    page.locator("#candidateGrid").get_by_role("button", name="Selected", exact=True).tap()
    page.locator("#writeButton").tap()
    page.wait_for_function("()=>!state.writePending && state.album?.cover==='/fresh?written'")
    assert page.evaluate("state.editorMode==='album' && state.album.id==='first' && !state.albumSearchActive")
    assert page.locator("#batchTransition").is_hidden()
    page.locator("#nextAlbum").tap()
    page.locator("#batchTransition").wait_for(state="visible")
    page.locator("#arrivingArt button").tap()
    page.wait_for_function("()=>!!state.incomingAlbum")
    page.locator("#displayStop").tap()
    page.wait_for_function("()=>!processingBlocked() && !state.launchStopping")
    # A late candidate cannot reopen the review after STOP.
    page.evaluate("()=>finishAlbumSearch()")
    page.locator("#taskEditor").wait_for(state="visible")
    assert page.evaluate("""()=>state.album.id==="second" && !state.candidates.length &&
      stops.length===1 && stops[0]===searches[1].search_id && !state.albumSearchActive""")
    assert page.locator("#searchButton").inner_text() == "Find Artwork"
    page.locator("#searchButton").tap()
    page.wait_for_function("()=>searches.length===3")
    page.evaluate("()=>finishAlbumSearch()")
    page.locator("#candidateGrid").get_by_role("button", name="Use cover", exact=True).tap()
    assert "Review waiting" in page.locator("#searchStatus").inner_text()
    page.locator("#musicbrainzButton").tap()
    assert page.locator("#advancedDialog .mb-options :is(a,button)").all_text_contents() == [
        "MB INFO", "MB Search", "MB Advanced"]
    page.locator("#closeAdvanced").tap()
    assert page.evaluate("state.album.id==='second' && state.selectedCover && searches.length===3")
    page.locator("#displayStop").tap()
    page.wait_for_function("()=>!state.albumSearchActive && !state.launchStopping")
    assert page.evaluate("""()=>state.album.id==="second" && !state.selectedCover &&
      !state.candidates.length && !state.upscalePreview && stops.length===1""")
    page.locator("#nextAlbum").tap()
    page.wait_for_function("()=>state.album?.id==='saved' && !state.pendingAlbumSelection")
    assert page.evaluate("searches.map(x=>[x.id,x.single_album])") == [
        ["first", True], ["second", True], ["second", True]]
    assert page.evaluate("writes") == ["first"]
    assert page.evaluate("queueActions") == []
    assert not errors, errors
    page.close()


def check_album_navigation_and_incoming_batch(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.set_default_timeout(5000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("()=>typeof chooseAlbum==='function' && !!state.server")
    page.evaluate("""async()=>{
      document.body.className="authenticated";
      state.libraryReady=false;state.server={authenticated:true,mode:"write"};
      state.libraryMode="artists";state.editorMode="artist";
      const albums=Array.from({length:32},(_,i)=>({id:"r"+i,name:"Record "+i,artist_id:"a",
        artist_name:"Act",library_group:"artist",tracks:10,candidates:[],cover:"/fresh?c"+i}));
      state.artist={id:"a",name:"Act",albums};
      const orig=window.fetch;
      window.visits=[];window.blocked=null;
      window.fetch=async(url,opts)=>{
        if (url.startsWith("/api/album?")) {
          const id=new URL(url,location.href).searchParams.get("id");
          if (id==="r1") await new Promise(r=>{window.blocked=r});
          return Response.json(albums.find(a=>a.id===id));
        }
        if (url.startsWith("/api/artist/")) visits.push(url);
        if (url==="/api/jobs") return Response.json(state.jobs);
        return orig(url,opts);
      };
      renderAll();displayProfiles.sync();
      const grid=$("albumGrid"), first=grid.firstElementChild;
      await chooseAlbum("r0"); displayProfiles.sync();
      window.slow=chooseAlbum("r1");
      window.firstCard=first;
    }""")
    page.wait_for_function("()=>!!blocked")
    assert page.evaluate("""()=>state.album.id==="r0" && !$("taskEditor").hidden &&
      $("taskEditor").inert && $("taskOverview").hidden""")
    page.evaluate("""async()=>{
      await chooseAlbum("r2"); blocked(); await slow;
      await refreshCompletedAlbum("r2");
      if (state.album.id!=="r2" || $("taskEditor").inert || visits.length ||
          firstCard!==$("albumGrid").firstElementChild) throw Error("Unexpected album refresh");
      const preview={album_id:"r3",sources:["iTunes"],images:[{source:"Deezer",image:"/api/image/fresh?draft"}],
        available:[{source:"Deezer",image:"/api/image/fresh?draft",kind:"cover",width:1200,height:1200}]};
      state.jobs=[{id:"scan",state:"running",kind:"scan",payload:{artist_id:"a",album_ids:["r3"]},
        progress:{completed:0,total:1,scan_preview:preview}}];
      state.reviewJobId="scan";state.reviewJobState="running";
      displayProfiles.sync();
    }""")
    page.locator("#arrivingArt button").tap()
    page.wait_for_function("()=>!!state.incomingAlbum")
    assert page.evaluate("""async()=>{
      const job=state.jobs[0], first=state.selectedCover;
      if (state.queuedDecision || state.album.id!=="r3" || !first || !$("writeButton").disabled) return false;
      const second={...first,source:"iTunes",image:"/api/image/fresh?different"};
      job.progress.scan_preview.available=[first,second];
      state.fx.album={Brightness:5};
      updateIncomingAlbum();
      if (state.candidates.length!==2 || !state.fx.album.Brightness) return false;
      job.state="waiting";
      job.progress.prompt={nonce:"review",context:{album_id:"r3",kind:"candidates",options:[second,first]}};
      updateIncomingAlbum(); await renderJob(job);
      return !state.incomingAlbum && state.queuedDecision?.nonce==="review" &&
        state.queuedDecision.selected?.queueNumber===2 && state.fx.album.Brightness===5 &&
        state.queuedDecision.previousCandidates.length===0 && editableArtworkSource()===first.image;
    }""")
    # A discarded draft cannot become a local write or survive a new prompt.
    assert page.evaluate("""()=>{
      state.queuedDecision=null;
      state.incomingAlbum={owner:"scan",albumId:"r3",request:state.selectionRequest};
      state.selectedCover=state.candidates[0];
      const other={...state.selectedCover,source:"Different provider"};
      return !finishIncomingAlbum("scan","r3",[other]) && !state.selectedCover &&
        !state.fx.album.Brightness && !state.candidates.length;
    }""")
    assert not errors, errors
    page.close()


def check_animated_album_preview(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof performJobsPoll === 'function' && !!state.server")
    page.evaluate("""() => {
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",animate_webp_preview:true};
      state.editorMode="album";state.libraryMode="artists";
      const webp={name:"cover.webp",image:"/api/image/fresh?animation",width:600,height:600,animated:true,frames:2};
      const jpg={name:"cover.jpg",image:"/api/image/fresh?still-jpg",width:1200,height:1200};
      state.album={id:"album",name:"Record",tracks:1,artist_id:"artist",library_group:"artist",
        cover:webp.image,animated_cover:webp.image,cover_meta:webp,candidates:[webp]};
      state.artist={id:"artist",name:"Artist",albums:[state.album]};
      const check=(card,preview=card)=>{
        renderHero();renderPanes();renderReview();displayProfiles.sync();
        // The grid is hidden while reviewing an album. Only the active
        // selected preview should request the full original here.
        const tile=size=>imageSource(state.album.cover+"&tile="+size);
        for (const [selector,expected] of [["#albumGrid .album-card-picture img",tile("card")],
            ["#albumReviewRows img",tile("small")],["#selectedFrame img",preview],["#albumPane img",preview]]) {
          const src=document.querySelector(selector)?.getAttribute("src");
          if (src!==expected) throw Error(selector+" expected "+expected+", got "+src);
        }
      };
      check(webp.image);
      state.server.animate_webp_preview=false;
      check(webp.image+"&still=1");
      state.server.animate_webp_preview=true;
      state.upscalePreview=jpg;
      check(webp.image,jpg.image);
      publishAlbumStatus({...state.album,cover:jpg.image,static_cover:jpg.image,
        static_cover_found:true,cover_meta:jpg,candidates:[jpg,webp]});
      showSavedCover();
      if ($("selectedFrame").querySelector("img")?.getAttribute("src")!==webp.image)
        throw Error("fitment refresh replaced the first saved preview");
      delete $("selectedFrame").dataset.fit;
      check(webp.image);
      if (coverPayload().image!==jpg.image || $("selectedDimensions").textContent!=="600 × 600")
        throw Error("preview must retain the saved write source and describe the animation");
      state.server.animate_webp_preview=false;
      check(jpg.image+"&still=1");
      state.selectedCover=jpg;
      state.server.animate_webp_preview=true;
      check(webp.image,jpg.image);
      state.selectedCover=null;
      state.renderedPreview.album={image:"/api/image/fresh?edit"};
      state.fx.album={Brightness:7};
      check(webp.image,state.renderedPreview.album.image);
      cancelArtworkPreviewRender();
      if(albumCardSource({...state.album,library_group:"soundtracks"})!==jpg.image ||
         albumCardSource({...state.album,fallback:true,comp_thumbnail:"comp"})!=="comp")
        throw Error("animation escaped into a static card");
    }""")
    assert not errors, errors
    page.close()


def check_album_review_names(browser):
    import json
    policy = json.loads((STATIC.parents[3] / "schema/media-classification-settings.json").read_text("utf-8"))
    settings = policy["defaults"]
    settings["webp"].update(album_name_missing_art=True, album_name_cover_present=True)
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof chooseAlbum==='function' && !!state.server")
    page.evaluate("""settings=>{
      document.body.className='authenticated';
      state.libraryReady=false;state.libraryLoading=false;
      state.libraryMode='artists';state.editorMode='album';
      state.server={authenticated:true,mode:'write',animate_webp_preview:true,media_classification:settings};
      const albums=['WebP only','Pair','Still only','Pending pair','Mismatch','Pending still'].map((name,i)=>({
        id:'a'+i,name,artist_id:'a',artist_name:'Demo',library_group:'artist',tracks:10,
        cover:'/api/image/fresh?cover='+i,cover_found:true,static_cover_found:i!==0,
        webp_found:i!==2&&i!==5,animated_cover:i===2||i===5?null:'/api/image/fresh?animation='+i,
        candidates:[],embedded_meta:{},status:i===3||i===5?'unprocessed':'processed',
        embedded:i===4?3:10,embedded_validation:i===3||i===5?'unknown':'verified'
      }));
      state.artist={id:'a',name:'Demo',portrait:'/fresh',albums};
      state.artists=[{id:'a',name:'Demo',albums:albums.length}];
      markSelectedArtist(state.artist);
      state.album=albums[0];
      renderAll();displayProfiles.sync();
    }""", settings)
    def colors():
        return page.locator("#albumReviewRows button strong").evaluate_all(
            "rows=>rows.map(el=>getComputedStyle(el).color)")
    yellow, orange, purple = "rgb(244, 204, 77)", "rgb(239, 165, 78)", "rgb(124, 77, 255)"
    initial = colors()
    assert initial[:3] == [yellow, orange, orange] and initial[3] != orange and initial[4:] == [purple, yellow], initial
    assert page.locator('#artistList .album-child[data-album-id="a2"] strong').evaluate(
        "el=>getComputedStyle(el).color") == orange
    page.locator("#displayLibrary").tap()
    assert not page.locator("#albumReviewList").is_visible()
    page.evaluate("()=>displayProfiles.enter('album')")
    assert page.locator("#albumReviewList").is_visible()
    assert page.locator('#albumReviewRows [aria-current="true"] strong').inner_text() == "WebP only"
    page.evaluate("""()=>{
      const cfg=state.server.media_classification;
      cfg.ranks.album_name_cover_present=1;
      displayProfiles.sync();
    }""")
    assert colors()[0:3] == [yellow, orange, orange] and colors()[4] == orange
    page.evaluate("""()=>{
      publishAlbumStatus({...state.album,static_cover_found:true,cover:'/api/image/fresh?saved'});
      refreshAlbumRows(state.album.id);displayProfiles.sync();
    }""")
    assert colors()[0] == orange
    assert page.locator('#artistList .album-child[data-album-id="a0"] strong').evaluate(
        "el=>getComputedStyle(el).color") == orange
    page.evaluate("""()=>{
      state.server.media_classification.colors.album_name_cover_present=['#47ABED'];
      displayProfiles.sync();
    }""")
    assert colors()[0] == "rgb(71, 171, 237)"
    page.evaluate("""()=>{document.documentElement.dataset.theme='light';displayProfiles.sync()}""")
    assert colors()[0] != "rgb(71, 171, 237)" and colors()[0] == colors()[2] != colors()[5]
    page.evaluate("""()=>{
      document.documentElement.dataset.theme='dark';
      updateAlbumEmbedErrors([{kind:'embed-album',state:'failed',payload:{album_id:'a0'}}]);
      displayProfiles.sync();
    }""")
    assert colors()[0] == "rgb(255, 82, 104)"
    page.evaluate("""()=>{
      updateAlbumEmbedErrors([]);
      state.server.media_classification.disabled.key_name=true;
      displayProfiles.sync();
    }""")
    assert len(set(colors())) == 1
    page.evaluate("""()=>{
      const cfg=state.server.media_classification;
      cfg.disabled.key_name=false;
      cfg.enabled.album_name_cover_present=false;
      displayProfiles.sync();
    }""")
    assert colors()[0] == colors()[3] == colors()[2] and colors()[5] == yellow
    page.evaluate("""()=>{
      const cfg=state.server.media_classification;
      cfg.enabled.album_name_cover_present=true;
      cfg.webp.album_name_cover_present=cfg.webp.album_name_missing_art=false;
      displayProfiles.sync();
    }""")
    assert colors()[2] == "rgb(71, 171, 237)"
    assert not errors, errors
    page.close()


def check_visible_album_motion(browser):
    """Original WebPs belong to visible cards and the current editor only."""
    from io import BytesIO
    from PIL import Image

    frames = [Image.new("RGB", (24, 24), color) for color in ("red", "blue")]
    webp = BytesIO()
    frames[0].save(webp, "WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0)
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve_motion(route):
        url = route.request.url
        if "/api/image/fresh?motion=" in url and "&tile=" not in url and "&still=" not in url:
            if url.endswith("=broken"):
                return route.fulfill(status=404, body="")
            return route.fulfill(content_type="image/webp", body=webp.getvalue())
        return serve(route)

    page.route("**/*", serve_motion)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof chooseAlbum==='function' && !!state.server")
    page.evaluate("""() => {
      document.body.className='authenticated';
      state.libraryReady=false;state.libraryLoading=false;
      state.libraryMode='artists';state.editorMode='artist';
      state.server={authenticated:true,mode:"write",animate_webp_preview:true};
      const albums=Array.from({length:25},(_,i)=>{
        const animated_cover=i<10?'/api/image/fresh?motion='+i:null;
        const still=i===0 || i>=10?'/api/image/fresh?poster='+i:null;
        return {id:'a'+i,name:'Album '+String(i).padStart(2,'0'),artist_id:'a',artist_name:'Demo',
          library_group:'artist',tracks:10,cover:still||animated_cover,cover_found:true,static_cover:still,
          animated_cover,animated_webp:!!animated_cover,static_cover_found:!!still,
          candidates:animated_cover?[{name:"cover.webp",image:animated_cover,animated:true}]:[],
          embedded_meta:{},status:'processed',embedded:10,embedded_validation:'verified'};
      });
      state.artist={id:'a',name:'Demo',portrait:'/fresh',albums,navidrome_connected:true};
      state.artists=[{id:'a',name:'Demo',albums:25}];
      markSelectedArtist(state.artist);
      state.csrf="test";window.metrics=[];
      const priorFetch=window.fetch;
      window.fetch=async(url,opts)=>{
        if(url==="/api/audit/events")metrics.push(JSON.parse(opts.body));
        if(url.startsWith('/api/album?'))return Response.json(albums.find(a=>a.id===new URL(url,location.href).searchParams.get('id')));
        if(url==='/api/jobs')return Response.json([]);
        return priorFetch(url,opts);
      };
      window.liveCards=()=>[...document.querySelectorAll('#albumGrid img')].filter(img=>
        img.src.includes('?motion=') && !img.src.includes('tile=') && !img.src.includes('still='));
      window.cardImage=id=>document.querySelector('#albumGrid [data-album-id="'+id+'"] .album-card-picture img');
      renderAll();displayProfiles.sync();
    }""")
    page.wait_for_function("()=>liveCards().length>0 && liveCards().every(img=>img.naturalWidth===24)")
    assert page.evaluate("""()=>liveCards().length<10 &&
      [...document.querySelectorAll('#artistList .album-child img')].filter(i=>i.src.includes('tile=small')).length===25""")
    page.evaluate("()=>cardImage('a24').scrollIntoView({block:'center'})")
    page.wait_for_function("()=>!liveCards().length")
    page.evaluate("()=>cardImage('a1').scrollIntoView({block:'center'})")
    page.wait_for_function("()=>liveCards().includes(cardImage('a1'))")
    page.evaluate("""async()=>{
      await chooseAlbum('a1');displayProfiles.sync();
    }""")
    page.wait_for_function("""()=>!liveCards().length && $("albumReviewRows").querySelectorAll('img').length===25
      && ![...$("albumGrid").querySelectorAll("img")].some(img=>img.currentSrc.includes('?motion=') &&
        !img.currentSrc.includes('tile='))""")
    assert page.evaluate("""()=>[...$("albumReviewRows").querySelectorAll('img')].every(i=>i.src.includes("tile=small"))
      && ![...recentOverviewArtwork.values()].some(i=>i.src.includes("?motion="))""")
    page.evaluate("""()=>{
      const jpg={name:"cover.jpg",image:"/api/image/fresh?saved",width:1200,height:1200};
      publishAlbumStatus({...state.album,cover:jpg.image,static_cover:jpg.image,static_cover_found:true,
        cover_meta:jpg,candidates:[jpg,...state.album.candidates]});
      showSavedCover();displayProfiles.sync();
    }""")
    assert page.evaluate("""()=>document.querySelector('#albumReviewRows [aria-current="true"] img').src.includes('?saved&tile=small')
      && document.querySelector('#selectedFrame img').src.endsWith('?motion=1') && coverPayload().image.endsWith('?saved')""")
    page.evaluate("""()=>{
      window.dispatchEvent(new Event('pagehide'));
      if (document.querySelector('#selectedFrame img[src], #albumPane img[src]'))
        throw Error("hidden editor retained a full animation");
      window.dispatchEvent(new Event('pageshow'));
      if (!document.querySelector('#selectedFrame img').src.endsWith('?motion=1'))
        throw Error("returning to the selected album lost its animation");
      state.editorMode='artist';state.album=null;renderAll();displayProfiles.sync();
      cardImage('a1').scrollIntoView({block:'center'});
    }""")
    page.wait_for_function("()=>liveCards().includes(cardImage('a1')) && cardImage('a1').naturalWidth===24")
    assert page.evaluate("""()=>!document.querySelector('#albumPane img[src*="motion="], #selectedFrame img[src*="motion="]')""")
    page.evaluate("()=>window.dispatchEvent(new Event('pagehide'))")
    assert page.evaluate("()=>!liveCards().length")
    page.evaluate("()=>window.dispatchEvent(new Event('pageshow'))")
    page.wait_for_function("()=>liveCards().includes(cardImage('a1'))")
    page.evaluate("""()=>{
      state.server.animate_webp_preview=false;renderHero();displayProfiles.sync();
    }""")
    page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
    assert page.evaluate("()=>!liveCards().length && cardImage('a1').src.includes('?saved&tile=card')")
    page.evaluate("""()=>{
      state.server.animate_webp_preview=true;
      state.artist.albums[1].animated_cover='/api/image/fresh?motion=broken';
      renderHero();displayProfiles.sync();
    }""")
    page.wait_for_function("""()=>!albumMotion.get(cardImage('a1')) && cardImage('a1').src.includes('?saved&tile=card')
      && cardImage('a1').naturalWidth>0""")
    page.evaluate("()=>responsiveness.flush()")
    assert page.evaluate("""()=>metrics.some(m=>m.details?.animation_error?.count===1 &&
      !m.details.image_error && !JSON.stringify(m).includes('motion='))""")
    if page.evaluate("()=>PerformanceObserver.supportedEntryTypes.includes('resource')"):
        assert page.evaluate("()=>metrics.some(m=>m.details?.animation?.count>0 && m.details?.tile?.count>0)")
    assert not errors, errors
    page.close()


def check_album_embedding(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof performJobsPoll === 'function' && !!state.server")
    page.evaluate("""() => {
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",media_classification:{types:{album_name_error:"ALBUM"},ranks:{},colors:{
        album_name_error:["#ed4567"],frame_error:["#ed4567"],dot_error:["#ed4567"]}},
        album_status_key:{columns:[],groups:[{id:"album_dot",rows:[{key:"dot_error",label:"Error"}]}]}};
      state.editorMode="album";state.libraryMode="artists";
      state.album={id:"a",name:"Dusty in Memphis",artist_name:"Dusty Springfield",artist_id:"d",
        cover:"/fresh?cover",static_cover_found:true,candidates:[],tracks:14,embedded:14,embedded_validation:"verified"};
      state.artist={id:"d",name:"Dusty Springfield",albums:[state.album]};
      state.selectedCover={image:"/api/image/upload",uploaded:true};
      window.other={kind:"embed-album",id:"other",state:"staged",payload:{album_id:"other",name:"Other"},progress:{}};
      window.autoJob=null; window.actions=[];window.requests=[];
      pollJobs=()=>performJobsPoll();
      const orig=window.fetch;
      window.fetch=async (url,opts)=>{
        if(url==="/api/jobs" && opts?.method==="POST"){
          requests.push(JSON.parse(opts.body));
          autoJob={kind:"embed-album",id:"single",state:"queued",progress:{},
            payload:{album_id:"a",embed_now:true,name:"Dusty in Memphis",tracks:14,embedded_side:1200}};
          return Response.json({id:autoJob.id,state:"queued"});
        }
        if(url==="/api/jobs")return Response.json([autoJob,other].filter(Boolean));
        if(url==="/api/jobs/control-state")return Response.json({pause_all_albums:false,pause_after_album:false});
        if(url==="/api/jobs/action"){
          const body=JSON.parse(opts.body);
          actions.push(body);
          if(body.action==="retry")autoJob.state="queued";
          if(body.action==="exit-album")autoJob.progress.exited=true;
          return Response.json({});
        }
        if(url.startsWith("/api/album?"))return Response.json(state.album);
        if(url.startsWith("/api/artist/overview"))return Response.json({artist:state.artist,comp_albums:[]});
        return orig(url,opts);
      };
      renderWorkspace();displayProfiles.sync();
    }""")
    assert page.locator("#previewFiles").is_hidden()
    button = page.locator("#embedAlbumButton")
    assert button.bounding_box()["y"] < page.locator("#embedBatchButton").bounding_box()["y"]
    button.tap()
    page.wait_for_function("()=>!!window.autoJob && !albumEmbedding.busy")
    assert page.evaluate("requests[0].embed_now && requests[0].payload.owner_selected")
    assert page.evaluate("requests[0].payload.image") == "/api/image/upload"
    assert "Staged Album Embedding in Progress" in page.locator("#embedView").inner_text()
    assert "Remove All" not in page.locator("#embedView").inner_text()
    assert "Start All" not in page.locator("#embedView").inner_text()
    page.evaluate("""async()=>{autoJob.state="running";autoJob.progress={completed:3,total:14};await pollJobs()}""")
    assert page.locator("#albumEmbeddingProgress").evaluate("p=>p.value") == 3
    fail = """async()=>{autoJob.state="failed";autoJob.error="Track 4 failed";await pollJobs()}"""
    page.evaluate(fail)
    assert page.locator("#albumEmbeddingError").inner_text() == "Track 4 failed"
    assert page.locator("#exitAlbum").is_visible()
    card = page.evaluate("albumCardState(state.album,state.artist)")
    assert not card["fullyComplete"] and card["frame"] == card["nameColor"] == "#ed4567", card
    assert any(dot[4] == "dot_error" for dot in card["dots"])
    page.locator("#retryAlbum").tap()
    page.wait_for_function("()=>actions.length===1 && !albumEmbedding.busy")
    assert page.evaluate("actions") == [{"action":"retry","id":"single"}]
    assert page.evaluate("requests.length") == 1
    page.evaluate(fail)
    page.locator("#exitAlbum").tap()
    page.wait_for_function("()=>!albumEmbedding && !$('embedView').open")
    assert page.evaluate("actions[1]") == {"action":"exit-album","id":"single"}
    assert page.evaluate("albumEmbedFailed('a') && other.state==='staged'")
    button.tap()
    page.wait_for_function("()=>requests.length===2 && !albumEmbedding.busy")
    page.evaluate("""async()=>{autoJob.state="running";autoJob.progress={completed:14,total:14};await pollJobs()}""")
    assert page.evaluate("!albumEmbedding.verified")
    page.evaluate("""async()=>{autoJob.state="done";autoJob.result={verified:true,tracks:14};await pollJobs()}""")
    assert page.evaluate("albumEmbedding.verified && !albumEmbedFailed('a') && other.state==='staged'")
    page.wait_for_timeout(4100)
    assert page.locator("#embedView").is_visible()
    page.locator("#embedView").wait_for(state="hidden", timeout=2500)
    page.wait_for_function("()=>!albumEmbedding")
    assert page.evaluate("state.editorMode==='album' && state.album?.id==='a' && !state.selectedCover")
    page.evaluate("displayProfiles.openStaging()")
    assert "Other" in page.locator("#embedView").inner_text()
    assert "Dusty in Memphis" not in page.locator("#embedView").inner_text()
    assert not errors, errors
    page.close()


def check_batch_embedding(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.set_default_timeout(4500)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof performJobsPoll === 'function' && !!state.server")
    page.evaluate("""async () => {
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",media_classification:{types:{album_name_error:"ALBUM"},ranks:{},colors:{
        album_name_error:["#ed4567"],frame_error:["#ed4567"],dot_error:["#ed4567"]}},
        album_status_key:{columns:[],groups:[{id:"album_dot",rows:[{key:"dot_error",label:"Error"}]}]}};
      window.makeBatch=()=>[11,11,12,10,14,12].map((tracks,i)=>({
        kind:"embed-album",id:String(i),state:"staged",progress:{},
        payload:{album_id:"a"+i,tracks,artist:"Dwight Yoakam",name:"Album "+i}
      }));
      window.batch=makeBatch(); window.actions=[];
      window.finish=job=>{job.state="done";job.result={verified:true,tracks:job.payload.tracks}};
      pollJobs=()=>performJobsPoll();
      const orig=window.fetch;
      window.fetch=async(url,opts)=>{
        if(url==="/api/jobs")return Response.json(batch);
        if(url==="/api/jobs/control-state")return Response.json({});
        if(url==="/api/jobs/action"){
          const body=JSON.parse(opts.body);
          actions.push(body);
          const job=batch.find(j=>j.id===body.id);
          switch(body.action){
            case "start":batch.forEach(j=>j.state="queued");batch[0].state="running";break;
            case "pause":job.state="paused";job.progress.manual_pause=true;break;
            case "remove-paused":batch=batch.filter(j=>!body.value.includes(j.id));break;
            case "retry":job.state="queued";break;
            case "exit-album":job.progress.exited=true;break;
            case "exit-errors":batch.forEach(j=>j.progress.exited=true);break;
            default:throw Error(body.action);
          }
          return Response.json({});
        }
        return orig(url,opts);
      };
      await pollJobs();displayProfiles.openStaging();
    }""")
    dialog = page.locator("#embedView")
    paused, failed = page.locator("#removePaused"), page.locator("#removeErrored")
    assert paused.is_disabled() and failed.is_disabled()
    assert dialog.get_by_role("button", name="Remove All", exact=True).count() == 0
    page.locator("#startStaged").tap()
    page.locator("#embedQueue .state-queued").last.get_by_text("Pause", exact=True).tap()
    page.wait_for_function("()=>!$('removePaused').disabled")
    paused.tap()
    page.wait_for_function("()=>batch.length===5 && $('removePaused').disabled")
    assert page.evaluate("actions.at(-1).value") == ["5"]
    page.evaluate("""async()=>{finish(batch[0]);batch[1].state="failed";batch[2].state="running";await pollJobs()}""")
    error = page.locator("#embedQueue .state-failed")
    assert error.locator("button").all_text_contents() == ["Retry", "Error / Exit"]
    assert error.evaluate("""el=>{const style=getComputedStyle(el);
      return style.borderTopColor===getComputedStyle(el.querySelector("strong")).color &&
        style.backgroundColor!==getComputedStyle(document.querySelector(".state-done")).backgroundColor &&
        getComputedStyle(el.querySelector("strong"),"::before").content.includes("●")}""")
    assert failed.is_enabled() and page.evaluate("!batchClose")
    error.locator(".retry-album").tap()
    page.wait_for_function("()=>batch[1].state==='queued' && $('removeErrored').disabled")
    page.evaluate("""async()=>{batch[1].state=batch[2].state="failed";finish(batch[3]);finish(batch[4]);await pollJobs()}""")
    page.locator("#embedQueue .exit-album").first.tap()
    page.wait_for_function("()=>document.querySelectorAll('#embedQueue .state-failed').length===1")
    assert page.locator("#embedQueue .state-done").count() == 3
    assert page.evaluate("!batchClose && albumEmbedFailed('a1')")
    failed.tap()
    page.wait_for_function("()=>!!batchClose")
    assert page.evaluate("actions.at(-1).value") == ["2"]
    card = page.evaluate("albumCardState({id:'a2',static_cover_found:true},null)")
    assert not card["fullyComplete"] and card["frame"] == card["nameColor"] == "#ed4567", card
    assert any(dot[4] == "dot_error" for dot in card["dots"])
    assert "3 albums verified" in dialog.inner_text()
    page.evaluate("async()=>{batch=makeBatch();await pollJobs()}")
    assert page.evaluate("!batchClose && $('embedView').open")
    page.evaluate("async()=>{batch.forEach(j=>{finish(j);j.progress.exited=true});await pollJobs()}")
    assert page.locator("#embedQueue .queue-card").count() == 0
    assert "6 albums verified" in dialog.inner_text()
    page.wait_for_timeout(4100)
    assert dialog.is_visible()
    dialog.wait_for(state="hidden", timeout=2500)
    page.evaluate("async()=>{displayProfiles.openStaging();await pollJobs()}")
    assert page.evaluate("!batchClose && $('embedView').open && !albumEmbedFailed('a2')")
    assert not errors, errors
    page.close()


def check_album_assist(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof chooseMusicBrainz === 'function' && !!state.server")
    page.evaluate("""async () => {
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write"};
      state.editorMode="album";state.libraryMode="artists";
      state.album={id:"a",name:"Still on My Mind",artist_name:"Dido",tracks:12,artist_id:"artist",candidates:[]};
      state.artist={id:"artist",name:"Dido",albums:[state.album]};
      window.albumsRequested=0;
      postAlbumSearch=async () => {
        albumsRequested++;
        const sources=["Amazon","Last.fm","Navidrome","iTunes"];
        return {releases:[{title:state.album.name,id:"edition",artist:"Dido",release_class:"Album"}],
          candidates:sources.map((source,i)=>({source,kind:"cover",image:"/fresh?"+i,width:1500,height:1500,
            itunes_album:i===3 ? {id:"123",title:"Still on My Mind (Deluxe)",artist:"Dido",year:"2019",tracks:"15"} : null}))};
      };
      renderWorkspace();displayProfiles.sync();
    }""")
    toolbar = page.locator("#musicbrainzButton")
    toolbar.tap(timeout=3000)
    options = page.locator("#advancedDialog .mb-options")
    assert options.locator("a,button").all_text_contents() == ["MB INFO", "MB Search", "MB Advanced"]
    assert "query=Dido" in options.locator("a").get_attribute("href")
    assert page.evaluate("albumsRequested") == 0
    options.get_by_text("MB Advanced", exact=True).tap(timeout=3000)
    assert page.locator("#advancedDialog [name=album]").is_visible()
    page.keyboard.press("Escape")
    toolbar.tap(timeout=3000)
    options.get_by_text("MB Search", exact=True).tap(timeout=3000)
    page.locator("#musicbrainzReview .musicbrainz-release-row").wait_for(timeout=3000)
    menu = page.locator("#musicbrainzReview .musicbrainz-menu")
    assert menu.inner_text() == "MusicBrainz"
    menu.tap(timeout=3000)
    options = page.locator("#advancedDialog .mb-options")
    assert options.locator("a,button").all_text_contents() == ["MB INFO", "MB Search", "MB Advanced"]
    assert "query=Dido" in options.locator("a").get_attribute("href")
    assert page.evaluate("albumsRequested") == 1
    options.get_by_text("MB Advanced", exact=True).tap(timeout=3000)
    assert page.locator("#advancedDialog [name=album]").is_visible()
    page.keyboard.press("Escape")
    menu.tap(timeout=3000)
    options.get_by_text("MB Search", exact=True).tap(timeout=3000)
    page.wait_for_function("()=>albumsRequested===2 && !$('advancedDialog').open", timeout=3000)
    page.locator("#musicbrainzReview .album-assist").tap(timeout=3000)
    assert page.evaluate("albumsRequested") == 2
    page.locator("#candidateResultControls summary").tap(timeout=3000)
    filters = page.locator("#candidateResultControls .album-source-filters label")
    assert filters.count() == 5
    assert "Navidrom" in filters.nth(1).inner_text()
    assert "iTunes" in filters.nth(2).inner_text()
    assert "Last.fm" in filters.nth(3).inner_text()
    labels = page.locator("#candidateGrid .candidate-source-label")
    assert labels.all_text_contents() == ["Amazon", "Last.fm", "Navidrome", "iTunes"]
    assert labels.evaluate_all("items=>new Set(items.map(el=>getComputedStyle(el).color)).size") == 4
    picker = page.get_by_role("combobox", name="Matching albums")
    find = page.get_by_role("button", name="Find album artwork")
    assert picker.is_visible() and find.is_enabled()
    assert "Still on My Mind (Deluxe) · Dido · US · 2019 · 15 tracks" in picker.inner_text()
    assert page.locator("#candidateActions button:visible").all_text_contents() == [
        "Upload Art", "Candidate Art", "MusicBrainz"]
    assert page.locator("#candidateGrid h3, #candidateGrid h4").all_text_contents() == [
        "Matching albums · 1", "Candidate artwork · 4", "Artist Releases"]
    picker.select_option("123")
    assert page.evaluate("!state.selectedCover && albumsRequested===2")
    pair = page.locator("#candidateGrid .candidate-preference").last
    assert pair.locator("button").all_text_contents() == ["Use cover", "Preferred Album"]
    pair.locator("button").first.tap(timeout=3000)
    assert page.evaluate("state.selectedCover.image==='/fresh?3' && albumsRequested===2")
    page.evaluate("state.fx.album={Brightness:8}")
    pair.locator("button").last.tap(timeout=3000)
    assert pair.locator("button").last.inner_text() == "Clear preference"
    assert page.evaluate("state.fx.album.Brightness===8 && !appliedAlbumChoice()")
    filters.nth(1).tap(timeout=3000)
    assert picker.input_value() == "123" and find.is_enabled()
    assert page.locator("#candidateGrid .candidate-source-label").all_text_contents() == ["Navidrome"]
    filters.first.tap(timeout=3000)
    # The popup and the default list use the same review in Artists and V/A OST.
    page.set_default_timeout(4000)
    assert page.locator("#candidateGrid .musicbrainz-existing-card").count() == 4
    assert not page.locator("#candidateGrid .candidate-card").count()
    gallery = page.locator("#candidateArtDialog")
    trigger = page.locator("#uploadArtwork + .candidate-art-open")
    trigger.tap()
    tiles = gallery.locator(".candidate-image-button")
    assert tiles.count() == 4 and gallery.locator("#candidateArtSkip").inner_text() == "Skip Album"
    assert tiles.first.evaluate("el=>Math.abs(el.clientWidth-el.clientHeight)<2")
    tiles.nth(1).tap()
    assert gallery.locator("#candidateArtPreview").get_attribute("src") == "/fresh?1"
    gallery.locator("#candidateArtClose").tap()
    assert page.evaluate("state.selectedCover.image==='/fresh?1' && albumsRequested===2")
    page.evaluate("()=>{state.libraryMode='albums';renderWorkspace();displayProfiles.sync()}")
    trigger.tap()
    assert tiles.nth(1).get_attribute("aria-pressed") == "true"
    for index in (1, 2):
        gallery.locator(".candidate-compare").nth(index).tap()
    gallery.locator("#candidateArtCompare").tap()
    assert page.locator("#dialogBody .compare-preview").count() == 2
    page.keyboard.press("Escape")
    gallery.locator("#candidateArtRevert").tap()
    page.wait_for_function("()=>!state.selectedCover")
    tiles.last.tap()
    page.evaluate("""()=>{$("embedBatchButton").addEventListener("click",e=>{
      e.stopImmediatePropagation(); window.staged=state.selectedCover.image;
    },{capture:true,once:true})}""")
    gallery.locator("#candidateArtEmbed").tap()
    assert gallery.is_hidden() and page.evaluate("window.staged==='/fresh?3' && albumsRequested===2")

    # The Artist Albums queue can poll again while the grid is open. Keep the
    # queue's original option number and forward Skip only to this album.
    page.route("**/api/album?id=a", lambda route: route.fulfill(json=dict(
        id="a", name="Still on My Mind", artist_name="Dido", tracks=12, artist_id="artist", candidates=[])))
    page.evaluate("""async()=>{
      window.scan={id:"scan",kind:"scan",payload:{artist_id:"artist",album_ids:["a"]},state:"waiting",
        progress:{prompt:{nonce:"first",context:{album_id:"a",kind:"candidates"}}}};
      state.jobs=[scan];state.reviewJobId=scan.id;state.reviewJobState=scan.state;
      const offers=state.candidates.map((c,i)=>({...c,number:i+10}));
      window.scanPoll=()=>presentQueuedCandidates(scan,scan.progress.prompt,offers);
      await scanPoll();displayProfiles.sync();
      skipQueuedAlbum=async()=>{window.skipped=state.album.id};
    }""")
    assert page.locator("#candidateGrid .musicbrainz-existing-card").count() == 4
    page.evaluate("scanPoll()")
    picker.select_option("123")
    assert page.evaluate("activeArtworkDecision().selected.queueValue===13")
    assert page.evaluate("""()=>{
      const id=state.album.id;state.album.id="unrelated";
      const preferred=preferredAlbumCover(state.candidates);state.album.id=id;
      return preferred===null;
    }""")
    trigger.tap()
    tiles.nth(2).tap()
    page.evaluate("scanPoll()")
    assert gallery.is_visible() and page.evaluate("activeArtworkDecision().selected.queueValue===12")
    page.set_viewport_size({"width": 390, "height": 844})
    assert gallery.evaluate("el=>el.scrollWidth<=el.clientWidth")
    gallery.locator("#candidateArtSkip").tap()
    page.wait_for_function("()=>window.skipped==='a'")
    # More artwork uses only the server-returned edition. The waiting prompt,
    # original previews and edits survive a duplicate result and another poll.
    picker.select_option("123")
    assert picker.evaluate("el=>el.parentElement.scrollWidth<=el.parentElement.clientWidth+1")
    page.evaluate("""()=>{
      window.lookups=[];
      state.fx.album={Brightness:7};
      postAlbumSearch=async(path,payload)=>{
        lookups.push([path,payload]);
        return {candidates:[state.candidates[3],{source:"Deezer",image:"/fresh?more",kind:"cover"}]};
      };
    }""")
    find.tap()
    page.wait_for_function("()=>state.candidates.length===5")
    page.evaluate("scanPoll()")
    assert page.evaluate("""()=>activeArtworkDecision().nonce==='first' && state.candidates.length===5 &&
      activeArtworkDecision().selected.queueValue===12 && state.fx.album.Brightness===7 &&
      state.candidates[0].image==='/fresh?more' && !appliedAlbumChoice()""")
    assert page.evaluate("lookups") == [["/api/search/album", {"id": "a", "itunes_album_id": "123"}]]
    page.evaluate("""()=>{
      state.album.candidates=[{source:"Album folder",kind:"cover",image:"/fresh?local"}];
      postAlbumSearch=async(path,payload)=>{
        lookups.push([path,payload]);
        return {candidates:[{source:"iTunes",image:"/fresh?NL",kind:"cover",group:"Soundtracks",
          itunes_album:{id:"456",market:"NL",title:"Another edition",artist:"Dido"}}]};
      };
    }""")
    page.get_by_role("button", name="Search iTunes NL").tap()
    page.wait_for_function("()=>state.candidates.length===6")
    assert page.evaluate("lookups[1]") == ["/api/search/album",
        {"id":"a", "itunes_market":"NL", "known_collections":["123"]}]
    assert page.locator("#candidateGrid h3, #candidateGrid h4").all_text_contents() == [
        "Local artwork", "Matching albums · 2", "Candidate artwork · 6", "Artist Releases", "Soundtracks"]
    assert page.locator("#candidateGrid .musicbrainz-existing-card").first.locator("button").all_text_contents() == ["Use cover"]
    picker.select_option("456")
    assert "Another edition · Dido · NL" in page.locator("#candidateGrid .album-search-field").inner_text()
    assert page.evaluate("activeArtworkDecision().selected.queueValue===12 && state.fx.album.Brightness===7")
    assert page.evaluate("""async()=>{
      postAlbumSearch=async()=>{++state.selectionRequest;return {candidates:[{image:"/stale"}]}};
      const owner=activeArtworkDecision();
      await findEditionArtwork(state.albumEditionTarget,owner);
      return !state.candidates.some(c=>c.image==="/stale");
    }""")
    page.close()


def select_comp_scan(page):
    page.route("**/api/artwork/upload", lambda route: route.fulfill(json={
        "image": "/fresh?scan", "source": "Upload", "name": "Shotgun.jpg", "width": 600, "height": 600,
    }))
    with page.expect_file_chooser() as picker:
        page.locator("#musicbrainzReview").get_by_text("Upload Art", exact=True).tap()
    picker.value.set_files({"name": "Shotgun.jpg", "mimeType": "image/jpeg", "buffer": b"scan"})
    page.wait_for_function("()=>!!activeCompPrepared() || job.state!=='waiting'")
    assert page.evaluate("""()=>job.state==="waiting" && !state.pendingCompWrite &&
      editableArtworkSource()==="/fresh?scan" && activeArtworkDecision()?.selected?.uploaded &&
      !Number.isInteger(activeArtworkDecision().selectedExisting) &&
      !Number.isInteger(activeArtworkDecision().selectedResult) && !!activeCompPrepared()""")
    assert page.locator("#upscaleButton").is_enabled()
    assert page.locator("#revertArt").is_enabled()
    assert page.locator("#writeButton").is_enabled()


def check_all_tracks_editor(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 960}, has_touch=True)
    page.set_default_timeout(4000)
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("()=>typeof renderCompWorkspace==='function' && !!state.server")
    page.evaluate("""()=>{
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",comp_report_policy:{classification:{track_rows:{green:{}}}}};
      state.editorMode=state.libraryMode="fallback";
      state.album={id:"jaar",name:"Jaar",tracks:2};
      state.fallbackTracks=["Hey Jude","Riders on the Storm"].map((title,i)=>({
        key:"k"+i,file:title+".mp3",title,status:"green",completed:true,width:1200,height:1200,
        image:"/fresh?initial="+i,artwork_present:true}));
      state.fallbackReportExpanded=true;
      window.saves=[];
      window.stops=[];
      window.checks=0;
      const original=window.fetch;
      window.fetch=async (url,opts)=>{
        if(url.startsWith("/api/fallback/track-status?")){
          checks++;
          return Response.json({status:"green",completed:true,artwork_present:true});
        }
        if(url.startsWith("/api/fallback/track?")){
          const track=state.fallbackTracks.find(t=>url.endsWith("key="+t.key));
          return Response.json({...track,image:"/fresh?read="+saves.length});
        }
        if(url==="/api/comp/embed"){
          saves.push(JSON.parse(opts.body));
          return Response.json({...state.fallbackTrack,image:"/fresh?direct"});
        }
        if(url==="/api/jobs" && opts?.method==="POST"){
          window.job={...JSON.parse(opts.body),id:"single",progress:{prompt:{nonce:"n"}},state:"waiting"};
          if(window.runOnly){
            job.id="search-"+job.payload.track_keys[0];job.state="running";job.progress={};
          }
          return Response.json({id:job.id});
        }
        if(url==="/api/jobs/action"){
          const action=JSON.parse(opts.body);
          if(action.action==="cancel"){
            stops.push(action);
            job.state="cancelled";
            return Response.json({});
          }
          saves.push(JSON.parse(action.value));
          job.state="done";
          return Response.json({});
        }
        if(url==="/api/jobs")return Response.json([job]);
        if(url==="/api/jobs/control-state")return Response.json({});
        return original(url,opts);
      };
      postPreview=async ()=>({image:"/fresh?prepared",width:1200,height:1200,prepared_id:"p",sha256:"digest"});
      renderHero(); renderCompWorkspace(); renderReview(); displayProfiles.sync();
    }""")
    wheel = page.locator("#reportWheel")
    assert wheel.is_visible()
    page.locator(".fallback-track").first.tap()
    footer = page.locator("#taskCommit")
    footer.locator("#findTrackArt").wait_for()
    assert wheel.is_hidden()
    # Primary actions track EMBED in each palette. Keep the secondary and
    # destructive actions visually distinct, including with a green accent.
    assert page.evaluate("""()=>{
      const root=document.documentElement;
      const appearance=id=>{
        const s=getComputedStyle($(id));
        return [s.backgroundColor,s.color,s.fontSize,s.fontWeight,s.borderRadius].join("|");
      };
      const consistent=()=>["findTrackArt","reportClose","upscaleButton","musicbrainzButton","uploadArtwork"]
        .every(id=>appearance(id)===appearance("writeButton")) &&
        new Set(["writeButton","revertArt","previewFiles"].map(id=>getComputedStyle($(id)).backgroundColor)).size===3;
      const theme=root.dataset.theme;
      const initial=consistent();
      root.dataset.theme="light";
      const light=consistent();
      root.dataset.theme=theme;
      root.style.setProperty("--cyan","#69b36c");
      const sample=document.createElement("span");
      sample.style.backgroundColor="color-mix(in srgb,currentColor 12%,transparent)";
      document.body.append(sample);
      const green=consistent() && getComputedStyle($("writeButton")).color==="rgb(105, 179, 108)"
        && ["writeButton","revertArt","previewFiles"].every(id=>{
          const style=getComputedStyle($(id));
          sample.style.color=style.color;
          return style.backgroundColor===getComputedStyle(sample).backgroundColor;
        });
      sample.remove();
      root.style.removeProperty("--cyan");
      return initial && light && green;
    }""")
    assert footer.locator("#trackPosition").inner_text() == "1 / 2"
    assert footer.locator("#previousTrack").is_disabled()
    assert footer.locator("#revertArt").is_visible() and footer.locator("#revertArt").is_disabled()
    assert footer.locator("#writeButton").is_visible() and footer.locator("#writeButton").is_disabled()
    assert footer.evaluate("""el=>{const xs=["previewFiles","reportClose","previousTrack","nextTrack"]
        .map(id=>el.querySelector("#"+id).getBoundingClientRect().x);
        return xs.every((x,i)=>!i || x>xs[i-1]) && el.scrollWidth<=el.clientWidth}""")
    footer.locator("#nextTrack").tap()
    page.wait_for_function("()=>state.fallbackTrack.key==='k1'")
    page.locator("#upscaleButton").tap()
    page.wait_for_function("()=>!!state.compThumbnailPreview")
    footer.locator("#writeButton").tap()
    page.wait_for_function("()=>saves.length===1 && !state.writePending")
    assert page.evaluate("saves[0].prepared_id==='p' && !window.job && state.fallbackTrack?.image==='/fresh?direct'")
    assert wheel.is_hidden() and footer.locator("#trackPosition").inner_text() == "2 / 2"
    footer.locator("#previousTrack").tap()
    page.wait_for_function("()=>state.fallbackTrack.key==='k0'")
    footer.locator("#findTrackArt").tap()
    page.wait_for_function("()=>window.job && !state.launchActive")
    assert page.evaluate("job.payload") == dict(album_id="jaar", track_keys=["k0"], find_artwork=True)
    page.route("**/api/artwork/upload", lambda route: route.fulfill(json={"image": "/fresh?fitted"}))
    page.evaluate("""()=>{
      state.jobs=[job]; state.reviewJobState="waiting";
      const cover={image:"/fresh?choice",candidateNumber:1,title:"Hey Jude",artist:"The Beatles",
        provider:"itunes",album_key:"1",width:1500,height:1500};
      cover.album_ref=candidateAlbumRef(cover);
      state.queuedDecision={jobId:job.id,nonce:"n",jobKind:"comp",kind:"musicbrainz-results",
        payload:job.payload,context:{album_id:"jaar",track_key:"k0",candidate_results:{candidates:[cover]}},
        options:[],existingArtwork:[cover]};
      window.preparations=[];
      postPreview=async (url,body)=>{
        if(url==="/api/comp/thumbnail-preview") preparations.push(structuredClone(body));
        const id="prepared-"+preparations.length;
        return {image:"/fresh?"+id,width:1200,height:1200,prepared_id:id,sha256:"digest-"+id};
      };
      pollJobs=()=>performJobsPoll();
      renderCompWorkspace();renderMusicBrainzWorkspace();renderReview();displayProfiles.sync();
    }""")
    # Repeat the Please Please Me edit sequence on the selected COMP cover.
    # Changing its preference must leave the prepared thumbnail intact.
    pair = page.locator(".candidate-preference")
    pair.get_by_text("Use cover", exact=True).tap()
    page.wait_for_function("()=>!!activeCompPrepared()")
    page.evaluate("""()=>{
      setEffect("comp","Clarity",37);
      setEffect("comp","Exposure",-16);
      state.fit.comp={zoom:1.2,x:-3,y:2,crop:4};
    }""")
    page.locator("#upscaleButton").tap()
    page.wait_for_function("()=>!!state.upscalePreview && !!activeCompPrepared()")
    page.evaluate("()=>{window.edited=activeCompPrepared();window.upscaled=state.upscalePreview}")
    for label in ("Preferred Album", "Clear preference", "Preferred Album"):
        pair.get_by_text(label, exact=True).tap()
        assert page.evaluate("()=>!!state.compPreferredAlbum") == (label == "Preferred Album")
        assert page.evaluate("""()=>activeCompPrepared()===edited && state.upscalePreview===upscaled
          && preparations.length===2 && preparations[1].upscale && preparations[1].image==="/fresh?fitted"
          && state.fx.comp.Clarity===37 && state.fx.comp.Exposure===-16""")
        assert page.evaluate('artEditor.placement("comp")') == dict(zoom=1.2, x=-3, y=2, crop=4)
    gallery = page.locator("#candidateArtDialog")
    page.locator("#musicbrainzReview .candidate-art-open").tap()
    gallery.locator(".candidate-image-button").tap()
    assert page.evaluate("activeCompPrepared()===edited && state.upscalePreview===upscaled && preparations.length===2")
    gallery.locator("#candidateArtClose").tap()
    footer.locator("#writeButton").tap()
    page.wait_for_function("()=>saves.length===2 && !state.writePending && !state.pendingCompWrite")
    assert page.evaluate("saves[1].action==='webgui-embed-candidate' && state.fallbackTrack?.image==='/fresh?read=2'")
    assert page.evaluate("""()=>{const art=saves[1].artwork;
      return preparations.length===2 && art.upscale && art.image==="/fresh?fitted"
        && art.prepared_id===edited.prepared_id && art.prepared_sha256===edited.sha256
        && art.adjustments.Clarity===37 && art.adjustments.Exposure===-16;
    }""")
    assert wheel.is_hidden() and footer.locator("#trackPosition").inner_text() == "1 / 2"
    assert footer.locator("#findTrackArt").is_visible() and footer.locator("#writeButton").is_disabled()

    # All Tracks navigation stops only the selected one-track search.
    # Neither the old prompt nor any edits may appear on the next track.
    page.evaluate("""()=>{
      window.previousChecks=checks;
      window.startReview=()=>{
        const key=state.fallbackTrack.key;
        window.job={kind:"comp",id:"search-"+key,payload:{album_id:"jaar",track_keys:[key]},
          state:"waiting",progress:{prompt:{nonce:"n"}}};
        state.jobs=[job];state.reviewJobId=job.id;state.reviewJobState=job.state;
        state.queuedDecision={jobId:job.id,nonce:"n",jobKind:"comp",kind:"musicbrainz-results",
          payload:job.payload,context:{album_id:"jaar",track_key:key},options:[],
          existingArtwork:[{image:"/fresh?old",title:"Bridge Over Troubled Water"}]};
        state.candidates=[{image:"/fresh?old"}];
        state.fx.comp={Exposure:22};state.fit.comp={zoom:1.2,x:0,y:0};
        renderCompWorkspace();renderWorkspace();renderProcessingStatus();displayProfiles.sync();
      };
      startReview();
    }""")
    review = page.locator("#musicbrainzReview")
    assert "Bridge Over Troubled Water" in review.inner_text()
    assert page.evaluate("""()=>{
      job.payload.comp_review_id="batch";
      const batchLocked=!allTracksSearchId();
      delete job.payload.comp_review_id;
      state.writePending=true;
      const writeLocked=!allTracksSearchId();
      state.writePending=false;
      return batchLocked && writeLocked;
    }""")
    page.locator(".fallback-track").last.tap()
    page.wait_for_function("()=>state.fallbackTrack?.key==='k1' && !state.launchStopping")
    assert review.is_hidden() and not review.text_content()
    assert page.evaluate("""()=>!state.queuedDecision && !state.candidates.length && !state.fit.comp
      && !Object.keys(state.fx.comp).length && !state.compThumbnailPreview && !state.compUpload""")
    page.evaluate("window.runOnly=true")
    footer.locator("#findTrackArt").tap()
    page.wait_for_function("()=>state.reviewJobId==='search-k1' && !state.launchActive")
    footer.locator("#previousTrack").tap()
    page.wait_for_function("()=>state.fallbackTrack?.key==='k0' && !state.launchStopping")
    page.evaluate("startReview()")
    page.locator("#displayStop").tap()
    page.wait_for_function("()=>!state.queuedDecision && !state.launchStopping")
    assert review.is_hidden() and not review.text_content()
    assert page.evaluate("stops") == [dict(action="cancel", id="search-"+key) for key in ("k0", "k1", "k0")]
    assert page.evaluate("saves.length===2 && checks===previousChecks")

    # Umbrella in Needs Art. The multi-track prompt mixes missing, local
    # and remote artwork. STOP must not expose the previous review's grid.
    page.evaluate("""()=>{
      state.compFilter="needsArt";
      Object.assign(state.fallbackTrack,{status:"blue",completed:false,reapply_matching:true});
      startReview();
      job.payload.track_keys.push("k1");
      const cover={candidateNumber:1,image:"/fresh?rihanna",source:"iTunes",title:"Good Girl Gone Bad",width:1500,height:1500};
      const decision=state.queuedDecision;
      decision.context.candidate_results={candidates:[cover]};
      decision.existingArtwork=[null,{image:"/fresh?local",title:"Local artwork"},cover];
      state.candidates=[cover];
      renderCompWorkspace();renderWorkspace();renderProcessingStatus();displayProfiles.sync();
    }""")
    review.locator(".candidate-art-open").tap()
    assert gallery.locator(".candidate-image-button").count() == 2
    gallery.locator(".candidate-image-button").last.tap()
    page.wait_for_function("()=>state.queuedDecision.selectedExisting===2")
    gallery.locator("#candidateArtRevert").tap()
    page.wait_for_function("()=>state.queuedDecision.selectedExisting===null")
    page.keyboard.press("Escape")
    page.locator("#displayStop").tap()
    page.wait_for_function("()=>!state.queuedDecision && !state.launchStopping")
    assert page.evaluate("!state.candidates.length && !state.compThumbnailPreview && saves.length===2 && job.state==='cancelled'")
    assert review.is_hidden() and gallery.is_hidden()
    assert not page.locator("#candidateGrid .candidate-card,#candidateArtTiles .candidate-card").count()

    # A scan selected after an unsuccessful search must wait for EMBED Comp.
    page.evaluate("""()=>{
      state.compFilter="needsArt";
      const pending={status:"blue",completed:false,reapply_matching:true};
      Object.assign(state.fallbackTrack,pending);
      Object.assign(state.fallbackTracks[0],pending);
      startReview();
      state.fx.comp={}; delete state.fit.comp;
      const d=activeArtworkDecision();
      d.context.track_title="Shotgun"; d.context.track_artist="Jr. Walker & the All Stars";
      d.options=[{id:"other",title:"Other release",artwork_preview_url:"/api/image/old"}];
      d.selectedResult=0;
      renderMusicBrainzWorkspace();renderReview();displayProfiles.sync();
    }""")
    select_comp_scan(page)
    assert page.evaluate("saves.length===2 && !state.fallbackTrack.completed && state.compFilter==='needsArt'")
    page.evaluate('setEffect("comp","Clarity",24)')
    page.locator("#upscaleButton").tap()
    page.wait_for_function("()=>!!state.upscalePreview && !!activeCompPrepared()")
    assert page.evaluate("saves.length===2 && preparations.at(-1).image==='/fresh?scan'")
    prepared = page.evaluate("activeCompPrepared().prepared_id")
    page.locator("#undoUpscale").tap()
    preview = page.get_by_role("dialog", name="Original artwork")
    assert preview.locator("img").get_attribute("src") == "/fresh?scan"
    page.keyboard.press("Escape")
    assert page.evaluate("activeCompPrepared().prepared_id") == prepared
    footer.locator("#writeButton").tap()
    page.wait_for_function("()=>saves.length===3 && !state.writePending")
    assert page.evaluate("""()=>{const {action,artwork,number}=saves[2];
      return action==="webgui-embed-upload" && number===undefined && artwork.image==="/fresh?scan"
        && artwork.adjustments.Clarity===24 && artwork.upscale && !!artwork.prepared_id}""")
    page.close()


def check_artist_comp_after_save(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 960}, has_touch=True)
    page.set_default_timeout(5000)
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("()=>typeof renderCompWorkspace==='function' && !!state.server")
    page.evaluate("""()=>{
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",comp_report_policy:{classification:{track_rows:{green:{},blue:{}}}}};
      state.editorMode="artist"; state.libraryMode="artists";
      state.artist={id:"dre",name:"Dr. Dre",albums:[]};
      const track=key=>({key,title:key,file:key+".mp3",artist:"Dr. Dre",side:1200,width:1200,height:1200,
        image:"/fresh?"+key,status:"blue",completed:false,artwork_present:true});
      state.compReportVisible=true;
      const earlier={...track("earlier"),status:"green",completed:true};
      state.compGroups=[{id:"a",name:"2000",tracks:[earlier,track("first"),track("second")]},
                        {id:"b",name:"1993",tracks:[track("third")]}];
      const original=window.fetch;
      window.writes=[];
      window.cancels=[];
      window.fetch=async(url,opts)=>{
        const key=new URL(url,location.href).searchParams.get("key");
        const saved={status:"green",completed:true,width:1200,height:1200,artwork_present:true};
        if(url.startsWith("/api/fallback/track-status?")) return Response.json(saved);
        if(url.startsWith("/api/fallback/track?")) return Response.json({...track(key),image:"/fresh?"+key+writes.length});
        if(url==="/api/jobs" && opts?.method==="POST"){
          window.job={...JSON.parse(opts.body),id:"find",state:"running",progress:{}};
          return Response.json({id:job.id});
        }
        if(url==="/api/jobs/action"){
          const action=JSON.parse(opts.body);
          if(action.action==="cancel"){
            cancels.push(action);
            job.state="cancelled";
            return Response.json({});
          }
          writes.push(JSON.parse(action.value).action);
          job.state="running";
          return Response.json({});
        }
        if(url==="/api/artist/comp-embed"){
          writes.push(JSON.parse(opts.body).track_key);
          return Response.json({...saved,image:"/fresh?direct"});
        }
        if(url==="/api/jobs") return Response.json([job]);
        if(url==="/api/jobs/control-state") return Response.json({});
        return original(url,opts);
      };
      postPreview=async()=>({image:"/fresh?prepared",width:1200,height:1200,prepared_id:"p",sha256:"digest"});
      renderHero();renderCompWorkspace();renderReview();displayProfiles.sync();
    }""")
    page.locator("#needsArt").tap()
    page.locator(".fallback-track:visible").first.tap()
    page.wait_for_function("()=>state.compTrack?.key==='first'")
    footer = page.locator("#taskCommit")

    def check_footer(position):
        assert footer.locator("#findTrackArt").is_visible() and footer.locator("#findTrackArt").is_enabled()
        assert footer.locator("#revertArt").inner_text() == "Reset Art"
        assert footer.locator("#writeButton").is_disabled()
        assert footer.locator("#trackPosition").inner_text() == position
        controls = ["findTrackArt", "revertArt", "previewFiles", "reportClose", "previousTrack", "nextTrack", "writeButton"]
        assert footer.locator("button:visible").evaluate_all(
            "(buttons,ids)=>buttons.map(b=>b.id).filter(id=>ids.includes(id))", controls) == controls
        assert footer.evaluate("el=>el.scrollWidth<=el.clientWidth")

    check_footer("1 / 3")
    # The final prompt can belong to a multi-track Artist review even
    # when other tracks in the report remain eligible for Save COMP.
    page.evaluate("""()=>{
      window.job={id:"review",kind:"comp",payload:{artist_id:"dre",album_id:"a",
        track_keys:["earlier","first"],comp_review_id:"batch"},
        state:"waiting",progress:{prompt:{nonce:"n"}}};
      state.jobs=[job]; state.reviewJobId=job.id; state.reviewJobState=job.state;
      state.compPreviewMode=false;
      state.queuedDecision={jobId:job.id,nonce:"n",jobKind:"comp",kind:"musicbrainz-results",
        payload:job.payload,context:{album_id:"a",track_key:"first"},options:[],selectedExisting:0,
        existingArtwork:[{image:"/fresh?choice",candidateNumber:1,title:"Album"}]};
      pollJobs=()=>performJobsPoll();
      renderCompWorkspace();renderMusicBrainzWorkspace();renderReview();displayProfiles.sync();
    }""")
    select_comp_scan(page)
    assert page.evaluate("!writes.length && !state.compTrack.completed")
    footer.locator("#revertArt").tap()
    assert page.evaluate("!writes.length && !activeCompPrepared() && !activeArtworkDecision().selected")
    page.locator("#musicbrainzReview .candidate-art-open").tap()
    page.locator("#candidateArtTiles .candidate-image-button").first.tap()
    assert page.locator("#candidateArtSkip").inner_text() == "Skip Track"
    assert page.locator("#candidateArtSkip").is_enabled()
    page.locator("#candidateArtEmbed").tap()
    page.wait_for_function("()=>writes.length===1 && !state.writePending && !!state.pendingCompWrite")
    assert page.locator("#reportWheel").is_hidden()
    assert page.locator("#needsArt").get_attribute("aria-pressed") == "true"
    page.evaluate("async()=>{job.state='done';await performJobsPoll()}")
    page.wait_for_function("()=>!state.pendingCompWrite")
    assert page.locator("#reportWheel").is_hidden()
    assert page.evaluate("()=>state.compPreviewMode && state.compTrack?.image==='/fresh?first1'")
    assert page.locator("#allTracks").get_attribute("aria-pressed") == "true"
    assert page.locator("#needsArt").inner_text().endswith("(2)")
    check_footer("2 / 4")

    # Find artwork must target the selected Artist track. Navigating away
    # stops only that search and keeps the filtered list in sync.
    page.locator("#needsArt").tap()
    page.locator(".fallback-track:visible").first.tap()
    page.wait_for_function("()=>state.compTrack?.key==='second'")
    check_footer("1 / 2")
    footer.locator("#findTrackArt").tap()
    page.wait_for_function("()=>job.id==='find' && !state.launchActive")
    assert page.evaluate("job.payload") == dict(artist_id="dre", album_id="a", track_keys=["second"], find_artwork=True)
    footer.locator("#nextTrack").tap()
    page.wait_for_function("()=>state.compTrack?.key==='third' && !state.launchStopping")
    assert page.evaluate("cancels") == [dict(action="cancel", id="find")]
    check_footer("2 / 2")
    footer.locator("#previousTrack").tap()
    page.wait_for_function("()=>state.compTrack?.key==='second'")

    # Editing an existing thumbnail directly also returns to the saved track.
    page.locator("#upscaleButton").tap()
    page.wait_for_function("()=>!!state.compThumbnailPreview")
    footer.locator("#writeButton").tap()
    page.wait_for_function("()=>writes.length===2 && !state.writePending")
    assert page.locator("#reportWheel").is_hidden()
    assert page.evaluate("()=>state.compTrack?.image==='/fresh?direct'")
    assert page.locator("#needsArt").inner_text().endswith("(1)")
    check_footer("3 / 4")
    footer.locator("#nextTrack").tap()
    page.wait_for_function("()=>state.compTrack?.albumId==='b' && state.compTrack.key==='third'")
    assert page.evaluate("writes") == ["webgui-embed-candidate", "second"]
    page.close()


def check_artist_theme(page):
    # The tablet used to temporarily take the status out of the layout
    # on a save notice, then hide it entirely on the next preview.
    page.evaluate("""async ()=>{
      const bar=$("status"), workspace=document.querySelector(".workspace");
      for(const [intensity,lines] of [["Mild",2],["Full",3],["Aggressive",3],["Off",0]]){
        applyStatusBarPreferences({intensity,position:"Middle",size:"Medium"});
        const top=workspace.getBoundingClientRect().top;
        for(const [msg,type] of [["Artwork written","ready"],["Upscale preview · Portrait","ready"],
                                 ["Writing","busy"],["Error","error"]]){
          setStatus(msg,type);
          await Promise.resolve();
          const rect=bar.getBoundingClientRect();
          const rows=Array.from(bar.querySelectorAll(".workspace-status-row")).filter(x=>x.offsetHeight);
          if(rect.width!==innerWidth || rect.bottom>top || workspace.getBoundingClientRect().top!==top
             || rows.length!==lines || !bar.querySelector(".status-rail").offsetHeight)
            throw Error(intensity+" status moved or lost rows on "+msg);
        }
      }
    }""")
    # Check the rendered shade on the actual composited surface, including
    # the selected artist background. The classification data stays intact.
    page.evaluate("""()=>{
      state.server.media_classification={types:{artist_complete:"ARTIST",album_name_cover_present:"ALBUM"},
        ranks:{artist_complete:1,album_name_cover_present:2},disabled:{},
        colors:{artist_complete:["#1BD4FA"],album_name_cover_present:["#FFD65A"]}};
      const list=$("artistList");
      list.replaceChildren();
      list.classList.add("expanded");
      appendArtistRow(list,{...state.artist,albums:1,missing_artist_art:false,all_albums_complete:true});
      list.append(albumRow({id:"1",name:"Super Hits",tracks:10,static_cover_found:true},true));
      list.querySelector(".status-orbit").classList.add("selected");
      $("displayQueue").style.setProperty("--stage-ready","#32DDA0");
      applyDatabaseMonitor({text:"Postgres",color:"#32DDA0"});
      $("quickTheme").value="light";
      $("quickTheme").dispatchEvent(new Event("change"));
      const ctx=document.createElement("canvas").getContext("2d",{willReadFrequently:true});
      function luminance(){
        const [r,g,b]=Array.from(ctx.getImageData(0,0,1,1).data,
          x=>x<=10?x/3294.6:((x/255+.055)/1.055)**2.4);
        return .2126*r+.7152*g+.0722*b;
      }
      for(const selector of [".library-row .row-copy strong",".library-row .row-copy small",
          ".album-row .row-copy strong","#displayQueue","#selectedQuality","#artistsTab",
          "#selectedArt .selected-artist","#selectedArt .selected-banner","#uploadArtwork"]){
        const el=document.querySelector(selector), layers=[];
        if(!el?.offsetWidth) throw Error("Missing label "+selector);
        for(let a=el;a;a=a.parentElement) layers.unshift(getComputedStyle(a).backgroundColor);
        for(const layer of ["white",...layers]){ctx.fillStyle=layer;ctx.fillRect(0,0,1,1)}
        const bg=luminance();
        ctx.fillStyle=getComputedStyle(el).color;ctx.fillRect(0,0,1,1);
        const ratio=(bg+.05)/(luminance()+.05);
        if(ratio<4.5) throw Error(selector+" Light contrast "+ratio);
      }
      $("quickTheme").value="default";
      $("quickTheme").dispatchEvent(new Event("change"));
      if(getComputedStyle(list.querySelector(".row-copy strong")).color!=="rgb(27, 212, 250)"
        ||getComputedStyle(list.querySelector(".album-row strong")).color!=="rgb(255, 214, 90)")
        throw Error("Theme switch changed the classification colors");
    }""")


def check_review_navigation(browser):
    page = browser.new_page(viewport={"width": 1280, "height": 944}, has_touch=True)
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("()=>typeof renderCompWorkspace==='function' && !!state.server")
    page.evaluate("""()=>{
      document.body.className="authenticated";
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",comp_report_policy:{classification:{track_rows:{green:{},blue:{},purple:{}}}}};
      state.editorMode=state.libraryMode="fallback";
      state.album={id:"album",name:"Jaar",tracks:2};
      state.fallbackTracks=[{key:"a",file:"A.mp3",title:"Example",status:"blue"},
        {key:"b",file:"B.mp3",title:"Next",status:"blue"}];
      state.fallbackReportExpanded=true;
      state.fallbackTrack=state.fallbackTracks[0]; renderCompWorkspace();
      state.compFilter="needsArt";
      state.jobs=[{id:"review",kind:"comp",state:"running",progress:{}},
        {id:"stage",state:"staged",kind:"embed-album",payload:{tracks:10,name:"Brothers in Arms"},progress:{}}];
      state.reviewJobId="review";
      renderCompWorkspace(); displayProfiles.sync();
      // The written track has disappeared from Needs art, but its job is still advancing.
      applyCompTrackStatus(state.fallbackTrack,{status:"green",completed:true});
      patchCompChecks([state.fallbackTrack]); displayProfiles.sync();
    }""")
    assert page.locator("#trackSteps").is_hidden()
    assert page.locator("#reportWheel").is_hidden()
    page.locator("#displayQueue").tap(timeout=3000)
    assert page.locator("#embedView").evaluate("d=>d.matches(':modal')")
    assert page.locator("#taskReport").is_visible()
    assert page.locator("#startStaged").is_enabled()
    page.locator("#closeStaging").tap(timeout=3000)
    page.evaluate("""()=>{
      state.jobs=[]; state.reviewJobId=null; state.fallbackTrack=null; state.album=null;
      state.fallbackTracks=[]; renderHero();
      state.libraryMode="albums"; state.editorMode="artist";
      const album={id:"a",name:"Soundtrack",artist_name:"Various Artists",tracks:2,embedded:2,
        cover:"/fresh",static_cover_found:true,embedded_validation:"verified",status:"processed"};
      state.albumsIndex=[album,{...album,id:"b",name:"Waiting",embedded:1}];
      renderAll(); displayProfiles.sync();
    }""")
    assert page.locator(".meta-heading").first.inner_text() == "Completed V/A OST albums"
    assert page.locator("#albumGrid .album-card").count() == 1
    assert "Soundtrack" in page.locator("#albumGrid").inner_text()
    page.evaluate("""async ()=>{
      state.libraryMode="artists";state.artist={id:"artist",name:"Act",navidrome_connected:true,albums:[]};
      enterArtistArt();
      const old=window.fetch;
      window.fetch=async url=>url==="/api/search/artist"
        ? Response.json({candidates:[{kind:"artist",source:"Local",image:"/fresh"}],warnings:[]}) : old(url);
      try {await searchArtist()} finally {window.fetch=old}
    }""")
    assert page.locator("#themedPackaging").get_attribute("aria-pressed") == "true"
    # Resizing the source pane should put four equally padded actions into
    # one row or two pairs without pushing the labels into the rounded ends.
    for pane, rows in ((562, 1), (390, 2)):
        assert page.evaluate("""([width,rows])=>{
          $("taskEditor").style.setProperty("--tablet-review",width+"px");
          const fits=(id,count,lines)=>{
            const host=$(id);
            const actions=[...host.querySelectorAll("button")].filter(b=>b.offsetHeight);
            return actions.length===count && host.scrollWidth<=host.clientWidth &&
              new Set(actions.map(b=>b.offsetTop)).size===lines &&
              actions.every(b=>Math.abs(b.offsetWidth-actions[0].offsetWidth)<=1
                && parseFloat(getComputedStyle(b).paddingInlineStart)>=8
                && b.scrollWidth<=b.clientWidth && b.scrollHeight<=b.clientHeight);
          };
          return fits("candidateActions",4,rows) && fits("packageOptions",3,1) && fits("taskCommit",3,1);
        }""", [pane, rows])
    page.evaluate('$("taskEditor").style.removeProperty("--tablet-review")')
    page.locator("#themedPackaging").tap(timeout=3000)
    assert not page.evaluate("state.themedPackaging")
    page.locator("#partTabs [data-part=artist]").tap(timeout=3000)
    page.locator("#partTabs [data-part=package]").tap(timeout=3000)
    assert not page.evaluate("state.themedPackaging")
    check_artist_theme(page)
    page.close()


def exercise(browser):
    check_artist_art_cover_filter(browser)
    check_single_album_review(browser)
    check_album_navigation_and_incoming_batch(browser)
    check_all_tracks_editor(browser)
    check_artist_comp_after_save(browser)
    check_review_navigation(browser)
    check_album_assist(browser)
    check_animated_album_preview(browser)
    check_visible_album_motion(browser)
    check_album_review_names(browser)
    check_album_embedding(browser)
    check_batch_embedding(browser)
    check_status_channels(browser)
    check_edited_artwork(browser)
    check_artwork_presets(browser)
    check_persistent_artwork_preset(browser)
    check_comp_album_colors(browser)
    page = browser.new_page(viewport={"width": 1280, "height": 960})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.wait_for_function("() => typeof applyPreviewEffects === 'function' && !!state.server")
    page.evaluate("""() => {
      document.body.className='authenticated';
      state.libraryReady=false;
      state.server={authenticated:true,mode:"write",comp_report_policy:{classification:{track_rows:{green:{},blue:{},purple:{}}}}};
      state.editorMode="fallback";
      state.libraryMode="fallback";
      state.album={id:"x",name:"Test compilation",tracks:994};
      state.fallbackTracks=Array.from({length:994},(_,i)=>({key:"k"+i,title:"Song "+i,file:i+" - Song "+i+".mp3",status:"blue",checking:true}));
      state.fallbackReportExpanded=true;
      state.jobs=Array.from({length:200}, (_,i)=>({id:i,kind:"comp",state:"done"}));
      document.documentElement.dataset.library="closed";
      renderCompWorkspace();
      renderProcessingStatus();displayProfiles.sync();
    }""")

    page.wait_for_selector("#trackSearch")
    page.evaluate("""() => {
      const list=$("fallbackReport");
      list.scrollTop = 12500;
      window.keep=list.children[270];
      window.unchanged=list.children[401].firstElementChild;
      window.oldScroll=list.scrollTop;
      window.patch = (i,status,match=false) => {
        const item=state.fallbackTracks[i];
        applyCompTrackStatus(item,{status,completed:status==="green",cover_match_sha256:match?"digest":"",
          artwork_present:true,album_cover_match:status==="blue"});
        patchCompChecks([item]);
      };
      patch(1,"green",true);
      patch(500,"green");
      patch(6,"blue");
    }""")
    assert page.evaluate("""()=>keep===$("fallbackReport").children[270]
      && unchanged===$("fallbackReport").children[401].firstElementChild
      && oldScroll>0 && $("fallbackReport").scrollTop===oldScroll
      && $("trackProgress").textContent==="2 of 994 verified"
      && $("coverMatch").textContent.includes("(1)")""")
    page.evaluate("""()=>{$("needsArt").click(); patch(99,"green",true)}""")
    # Only the one checked placeholder belongs here, not 990 unchecked tracks.
    assert page.locator(".fallback-track:not([hidden])").count() == 1
    assert page.locator("#needsArt").inner_text().endswith("(1)")
    page.evaluate("""()=>{$("coverMatch").click(); patch(54,"green",true)}""")
    assert page.locator(".fallback-track:not([hidden])").all_text_contents()[1].find("Song 54") >= 0
    page.evaluate("""()=>{ $("allTracks").click(); state.csrf="test";
      window.metrics=[]; const priorFetch=window.fetch;
      window.fetch=(url,opts)=>{
        if(url==="/api/audit/events")metrics.push(JSON.parse(opts.body));
        return priorFetch(url,opts);
      }
    }""")
    page.locator("#trackSearch").fill("Song 83")
    page.wait_for_function("""()=>compRowView.visible.length===11""")
    assert page.locator(".fallback-track:not([hidden])").count() == 11
    page.evaluate("""()=>{ $("fallbackReport").dispatchEvent(new Event("scroll")); }""")
    page.evaluate("""()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>{
      responsiveness.flush();resolve();
    })))""")
    assert page.evaluate("""()=>metrics.some(m=>m.action==="browser-responsiveness" &&
        m.details.input.count && m.details.scroll.count && !JSON.stringify(m).includes("Song 83"))""")
    page.evaluate("""() => {
      $("trackSearch").value="";
      renderCompWorkspace(true);
    }""")

    # The album family goes above both compilations even when the artist's
    # collection sorts first by ID. Filtering must preserve the release index.
    for advanced in (False, True):
        page.evaluate("""advanced => {
          state.fallbackTrack={...state.fallbackTracks[6]};
          const base={recording_artist:"Mary Wells",release_artist:"Mary Wells",score:"100",
            release_class:"Compilation"};
          state.queuedDecision={
            jobId:204,nonce:"prompt",jobKind:"comp",kind:"musicbrainz-results",
            payload:{album_id:"x",track_keys:["k6"]},context:{track_key:"k6",advanced_search:advanced},
            options:[
              {...base,id:"a",title:"Early Classics"},
              {...base,id:"b",title:"Love Songs",release_artist:"Various Artists",artist_album:"0"},
              {...base,id:"c",title:"The One Who Really Loves You",release_class:"Album",
                artist_album:"1",score:advanced?"100":"94"},
            ],selectedResult:2,
          };
          renderMusicBrainzWorkspace();
        }""", advanced)
        results = page.locator("#musicbrainzReview .musicbrainz-release-row")
        assert results.count() == 3 and results.first.get_attribute("data-release-index") == "2"
        assert results.first.get_attribute("aria-pressed") == "true"
        assert results.locator("strong").first.inner_text() == "The One Who Really Loves You"
        check_action_tints(page.locator("#musicbrainzReview .musicbrainz-release-actions button"))
        page.locator("#musicbrainzReview .musicbrainz-filter select").last.select_option(label="Album")
        assert results.count() == 1 and results.first.get_attribute("data-release-index") == "2"

    # Hold a selected cover request open. A passing hover must not fetch,
    # and neither clicking nor submitting Advanced IDs can race the preview.
    page.evaluate("""() => {
      window.beforePreview = window.fetch;
      window.previewCalls = [];
      window.fetch = (url,options) => {
        if (url === "/api/musicbrainz/artwork-preview" || url === "/api/jobs/action") {
          previewCalls.push(url);
          return new Promise(resolve => {window.finishPreview = resolve});
        }
        return beforePreview(url,options);
      };
      state.queuedDecision.selectedResult=null;
      state.queuedDecision.releaseTypeFilter="";
      renderMusicBrainzWorkspace();
      const rows=$("musicbrainzReview").querySelectorAll(".musicbrainz-release-row");
      rows[1].dispatchEvent(new Event("pointerenter"));
      rows[1].dispatchEvent(new Event("pointerleave"));
    }""")
    page.wait_for_timeout(250)
    assert page.evaluate("previewCalls") == []
    results.first.evaluate("row=>row.click()")
    assert page.evaluate("""()=>processingBlocked() && $("processingPhase").textContent==="In process"
      && $("processingDetail").textContent.includes("MusicBrainz cover")
      && $("musicbrainzButton").getAttribute("aria-disabled")==="true" """)
    page.evaluate("""()=>{
      $("musicbrainzReview").querySelector(".musicbrainz-menu").click();
      if ($("advancedDialog").open) throw Error("Advanced search during preview");
      $("musicbrainzButton").click();
    }""")
    assert page.evaluate("previewCalls") == ["/api/musicbrainz/artwork-preview"]
    page.evaluate("""()=>{window.fetch=beforePreview; finishPreview(Response.json({image:""}))}""")
    page.wait_for_function("()=>!processingBlocked()",timeout=3000)

    page.locator("#musicbrainzReview .musicbrainz-menu").evaluate("b=>b.click()")
    assert page.locator("#advancedDialog").is_visible()
    page.locator("#advancedDialog").get_by_text("MB Advanced", exact=True).click()
    page.locator("#advancedDialog [name=artist]").fill("Artist")
    assert page.locator("#advancedDialog .advanced-submit").is_enabled()
    page.locator("#closeAdvanced").click()
    assert not page.locator("#advancedDialog").is_visible()

    # Leaving a row after its hover fetch started cancels precisely that
    # preview. A late result cannot be used by the next selection.
    page.evaluate("""()=>{
      window.hoverRequests=[];
      window.fetch=(url,opts)=>{
        if (url==="/api/musicbrainz/artwork-preview") {
          hoverRequests.push(JSON.parse(opts.body).search_id);
          window.hoverSignal=opts.signal;
          return new Promise((resolve,reject)=>opts.signal.addEventListener("abort",
            ()=>reject(new DOMException("aborted","AbortError"))));
        }
        if (url==="/api/search/album/cancel") {
          hoverRequests.push(JSON.parse(opts.body).search_id);
          return Promise.resolve(Response.json({cancelled:true}));
        }
        return beforePreview(url,opts);
      };
      const decision=state.queuedDecision;
      decision.selectedResult=null;
      previewMusicBrainzResult(decision,1);
      $("musicbrainzReview").querySelector('[data-release-index="1"]').dispatchEvent(new Event("pointerleave"));
    }""")
    page.wait_for_function("()=>hoverSignal.aborted && !coverActivity",timeout=3000)
    assert page.evaluate("""()=>hoverRequests.length===2 && hoverRequests[0]===hoverRequests[1]
      && !state.queuedDecision.options[1].artwork_preview_error""")
    page.evaluate("()=>{window.fetch=beforePreview}")

    # Album COMP reports have no focused artist. Exercise the actual cards
    # and confirmation dialog before shortening the thousand-row fixture.
    page.evaluate("""() => {
      state.fallbackTrack={...state.fallbackTracks[6]};
      state.queuedDecision={
        jobId:204, nonce:"prompt", jobKind:"comp", kind:"musicbrainz-results",
        payload:{album_id:"x",track_keys:["k6"]}, context:{local_first:true,track_key:"k6"},
        options:[], existingArtwork:[
          {kind:"artist-album-cover", title:"Local record", comp_match:"navidrome",album_ref:"one",
           match_keys:["k6","k500","outside"]},
          {kind:"embedded-track",title:"Verified song",verified_comp:true,comp_match:"navidrome",
           album_ref:"two",match_keys:["k6"]},
          {kind:"embedded-track",title:"Current embedded cover"},
          {kind:"artist-album-cover-title",title:"Symbol album",related:"title variant",album_ref:"",match_keys:[]},
        ],
      };
      renderMusicBrainzWorkspace();
    }""")
    buttons = page.locator("#musicbrainzReview button").filter(has_text="Prefer for matches")
    variant = page.locator(".musicbrainz-existing-card").filter(has_text="Symbol album")
    assert "Review cover · title variant" in variant.inner_text()
    assert variant.locator("button").all_text_contents() == ["Use cover"]
    assert page.locator("#musicbrainzReview").get_by_text("Search MusicBrainz", exact=True).count() == 0
    assert page.locator("#musicbrainzReview .musicbrainz-menu").inner_text() == "MusicBrainz"
    assert buttons.all_text_contents() == ["Prefer for matches (2)", "Prefer for matches (1)"]
    # Non-library collections share the COMP editor, never local preference
    # authority. Picking album four posts its prompt index, not a title or URL.
    page.evaluate("""() => {
      const decision=state.queuedDecision;
      decision.context.candidate_results={offer_nl:true, candidates:[{}],
        albums:["Artist Releases","Soundtracks","Various Artists","Live / Compilations"].map((group,i)=>
          ({group,title:"Edition "+i,artist:"Act",edition:"US",album_key:String(i)}))};
      decision.existingArtwork.push({kind:"cover",title:"Album picture",candidateNumber:1,group:"Artist Releases",
        source:"iTunes",artist:"Act",album_ref:candidateAlbumRef({title:"Album picture",artist:"Act"}),
        width:1500,height:1500,image:"/fresh",edition:"US · +10.0s · review"});
      window.realSubmit=submitQueuedDecision;
      submitQueuedDecision=value=>{window.songAction=value;};
      renderMusicBrainzWorkspace();
    }""")
    picker = page.locator("#musicbrainzReview .comp-song-albums")
    page.locator("#musicbrainzReview .musicbrainz-menu").evaluate("b=>b.click()")
    options = page.locator("#advancedDialog .mb-options")
    assert options.locator("a,button").all_text_contents() == ["MB INFO", "MB Search", "MB Advanced"]
    options.get_by_text("MB Search", exact=True).click()
    page.wait_for_function("()=>window.songAction==='m' && !$('advancedDialog').open", timeout=3000)
    assert page.locator("#musicbrainzReview .song-search").all_text_contents() == [
        "Find album artwork", "Search iTunes NL"]
    assert page.locator("#musicbrainzReview .artwork-source[data-provider=itunes]").count() == 1
    assert page.locator("#musicbrainzReview .musicbrainz-review-heading :is(button,a)").evaluate_all(
        "items => new Set(items.map(el => getComputedStyle(el).font)).size") == 1
    assert picker.locator("optgroup").evaluate_all("rows=>rows.map(x=>x.label)") == [
        "Artist Releases", "Soundtracks", "Various Artists", "Live / Compilations"]
    page.evaluate("""() => {
      state.queuedDecision.context.candidate_results.preview_range={first:1,last:10,total:12,album_key:"0"};
      renderMusicBrainzWorkspace();
    }""")
    pages = page.locator("#musicbrainzReview .comp-cover-pages")
    assert pages.locator("strong").inner_text() == "iTunes · 1–10 of 12"
    assert pages.locator("button").first.is_disabled()
    assert page.locator("#musicbrainzReview .comp-cover-group").inner_text() == "Artist Releases"
    pages.locator("button").last.evaluate("b=>b.click()")
    page.wait_for_function("()=>window.songAction==='__comp_next__'")
    page.evaluate("""() => {
      state.queuedDecision.context.candidate_results.preview_range={first:11,last:12,total:12,album_key:"2"};
      renderMusicBrainzWorkspace();
    }""")
    assert picker.locator("select").input_value() == "3"
    assert pages.locator("button").last.is_disabled()
    pages.locator("button").first.evaluate("b=>b.click()")
    page.wait_for_function("()=>window.songAction==='__comp_previous__'")
    picker.locator("select").evaluate("el=>{el.selectedIndex=3;el.onchange()}")
    picker.locator("button").evaluate("button=>button.click()")
    page.wait_for_function("()=>window.songAction==='__comp_album_4__'", timeout=3000)
    page.evaluate("""() => {
      delete state.queuedDecision.context.candidate_results.preview_range;
      state.queuedDecision.context.can_return_previews=true;
      Object.assign(state.queuedDecision.context.candidate_results,
        {selected_album:"3",more_album_sources:true});
      renderMusicBrainzWorkspace();
    }""")
    assert pages.count() == 0
    assert page.locator("#musicbrainzReview").get_by_text("← Album previews", exact=True).count() == 1
    assert picker.locator("button").inner_text() == "More via MusicBrainz"
    picker.locator("select").evaluate("el=>{el.selectedIndex=0;el.onchange()}")
    assert picker.locator("button").inner_text() == "Find album artwork"
    picker.locator("select").evaluate("el=>{el.selectedIndex=3;el.onchange()}")
    assert picker.locator("button").inner_text() == "More via MusicBrainz"
    picture = page.locator(".musicbrainz-existing-card").filter(has_text="Album picture")
    assert picture.locator("button").all_text_contents() == ["Use cover", "Preferred Album"]
    picture.locator("button").last.evaluate("button=>button.click()")
    page.wait_for_function("()=>state.compPreferredAlbum?.albumRef?.startsWith('candidate:')")
    assert page.evaluate("songAction") == "__comp_album_4__"
    picture.locator("button").last.evaluate("button=>button.click()")
    page.wait_for_function("()=>state.compPreferredAlbum===null")
    assert "+10.0s" in picture.inner_text()
    page.evaluate("""() => {
      delete state.queuedDecision.context.candidate_results;
      state.queuedDecision.existingArtwork.pop();
      state.queuedDecision.context.can_retry_sources=true;
      state.queuedDecision.context.local_first=false;
      renderMusicBrainzWorkspace();
    }""")
    page.locator("#musicbrainzReview").get_by_text("Retry candidate sources", exact=True).evaluate("b=>b.click()")
    page.wait_for_function("()=>window.songAction==='__retry_sources__'", timeout=3000)
    page.evaluate("""() => {
      submitQueuedDecision=realSubmit;
      delete state.queuedDecision.context.can_retry_sources;
      state.queuedDecision.context.local_first=true;
      renderMusicBrainzWorkspace();
    }""")
    for index, count in enumerate((2, 1)):
        buttons.nth(index).evaluate("button => button.click()")
        dialog = page.locator(".comp-match-dialog[open]")
        dialog.wait_for()
        checks = dialog.locator(".comp-match-list input")
        assert checks.count() == count and checks.first.is_checked()
        embed = dialog.locator(".album-category-save")
        assert embed.inner_text() == "Embed matches (1)"
        if count == 2:
            assert not checks.last.is_checked()
            checks.last.check()
            assert embed.inner_text() == "Embed matches (2)"
        dialog.get_by_text("Cancel", exact=True).click()
        dialog.wait_for(state="detached")
    page.evaluate("""() => {
      state.queuedDecision=null;state.fallbackTrack=null;renderMusicBrainzWorkspace();
    }""")

    # A local scan is read-only. Apply sends only the selected report keys,
    # and originals require a second selection and a separate confirmation.
    page.evaluate("""() => {
      window.savedFetch=fetch;window.savedReview=reviewJob;window.requests=[];
      const local=[6,7,8,500].map((i,j)=>{
        const size=[900,1200,1600,1200][j];
        return Object.assign(state.fallbackTracks[i],{checking:false,width:size,height:size,artwork_present:true,
          album_cover_match:i!==500,
          thumbnail:"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='4' height='4'/%3E"});
      });
      const artwork={image:local[0].thumbnail,width:1800,height:1800,side:1200,originals:[]};
      window.previewReads=[];
      window.fetch=async (url,options)=>{
        if (String(url).startsWith("/api/fallback/track?")) {
          previewReads.push(url);
          return Response.json({image:artwork.image+"#large"});
        }
        if(options?.method!=="POST" || !["/api/jobs","/api/comp/local-matches"].includes(url))return savedFetch(url,options);
        requests.push({url,payload:JSON.parse(options.body)});
        if(url==="/api/comp/local-matches")return Response.json([
          {...artwork,ref:"saved",title:"Radio",artist:"Solo",album_artist:"Various Artists",
            keys:["k6"],verified_comp:true,preview_track:{album_id:"radio",key:"source6"}},
          {...artwork,ref:"album",title:"Original album",artist:"Solo",keys:["k6"],
            originals:[{key:"original",title:"Song 6",artist:"Solo",keys:["k6"]}]},
          {...artwork,ref:"extra",title:"original  ALBUM",artist:"SOLO",keys:["k500"],width:900,height:900},
          {...artwork,ref:"large",title:"Radio",artist:"Trio",album_artist:"Various Artists",
            keys:["k8"],verified_comp:true,width:2100,height:2100},
          {...artwork,ref:"second",title:"Second",artist:"Duo",keys:["k7"],width:800,height:800},
          {...artwork,ref:"third",title:"Third",artist:"Trio",keys:["k8"]}
        ]);
        return Response.json({id:"apply"});
      };
      reviewJob=async id=>{if(id!=="apply")throw Error(id)};
      window.localLaunch=launchFallback(null,"",local);
    }""")
    dialog = page.locator(".local-match-dialog[open]")
    dialog.wait_for(timeout=4000)
    assert page.evaluate("requests.map(r=>r.url)") == ["/api/comp/local-matches"]
    selected = dialog.locator(".local-match-track input")
    check_action_tints(dialog.locator(".local-match-tools button"))

    def checked():
        return selected.evaluate_all("rows=>rows.map(r=>r.checked)")

    assert checked() == [False, False, False, False]
    grades = dialog.locator(".local-match-badge")
    assert grades.evaluate_all("badges=>badges.map(b=>b.dataset.grade)") == ["below", "ready", "convert", "below"]
    assert grades.last.inner_text() == "2 tracks · 1200 × 1200"
    assert dialog.locator(".local-match-family").all_text_contents() == [
        "Artist album families · 3", "Various artists & COMP · 1"]
    assert grades.first.inner_text() == "2 tracks · 1200 × 1200"
    pairs = dialog.locator(".local-match-pair")
    assert pairs.nth(1).locator(".current").inner_text().endswith("1200 × 1200")
    assert pairs.nth(1).locator(".chosen").inner_text().endswith("800 × 800")
    assert pairs.nth(1).locator("img").count() == 2
    albums = dialog.locator(".local-match-source input")
    assert albums.count() == 4 and not page.evaluate("previewReads.length")
    # Preview a source and a track without modifying checks or starting any jobs.
    zoom = dialog.locator(".local-match-zoom[open]")
    dialog.locator(".local-match-source button").first.click()
    zoom.get_by_text("Close", exact=True).click()
    assert not albums.first.is_checked()
    pairs.first.locator(".current button").click()
    zoom.locator("img[src$='#large']").wait_for(timeout=4000)
    zoom.get_by_text("Close", exact=True).click()
    assert page.evaluate("previewReads") == ["/api/fallback/track?id=x&key=k6"]
    assert checked() == [False, False, False, False]
    apply = dialog.locator(".local-match-apply")
    matched = dialog.get_by_text("Select Matched", exact=True)
    unmatch = dialog.get_by_text("Unmatch Select", exact=True)
    select_all = dialog.get_by_text("Select All", exact=True)
    matched.click()
    assert checked() == [False, True, False, False] and select_all.is_visible()
    unmatch.click()
    assert checked() == [False, False, False, False] and matched.is_visible()
    select_all.click()
    assert checked() == [True, True, True, False] and apply.is_disabled()
    covers = dialog.locator(".local-match-track select")
    search = dialog.locator(".local-match-heading input")
    search.fill("Song 7")
    assert covers.first.is_hidden() and dialog.locator(".local-match-source:visible").count() == 1
    dialog.locator(".local-match-resolve").click()
    assert covers.first.evaluate("el=>el===document.activeElement") and search.input_value() == ""
    select_all.click()
    dialog.get_by_text("Clear selection", exact=True).click()
    assert checked() == [False, False, False, False]

    # Combined cards retain the correct reference per song, never the lead
    # cover for all songs. Higher resolution wins before artist-family ties.
    prefer = dialog.get_by_text("Select Preferred", exact=True)
    clear = dialog.get_by_text("Unselect Preferred", exact=True)
    prefer.click()
    assert checked() == [True, True, True, False] and apply.is_enabled()
    assert unmatch.is_visible() and select_all.is_visible()
    assert covers.evaluate_all("items=>items.map(e=>e.value)") == ["album", "second", "large", "extra"]
    assert albums.evaluate_all("items=>items.every(e=>e.checked)")
    clear.click()
    assert checked() == [False, False, False, False] and prefer.is_enabled()
    assert covers.first.input_value() == ""
    albums.last.check()
    assert covers.first.input_value() == "saved" and covers.nth(2).input_value() == "large"
    pairs.first.locator(".chosen button").click()
    zoom.locator("img[src$='#large']").wait_for(timeout=4000)
    zoom.get_by_text("Close", exact=True).click()
    assert page.evaluate("previewReads.at(-1)") == "/api/fallback/track?id=radio&key=source6"
    albums.first.check()
    assert covers.first.input_value() == "album"
    albums.first.uncheck()
    assert covers.first.input_value() == "saved"
    albums.last.uncheck()
    assert checked() == [False, False, False, False]

    page.set_viewport_size({"width": 390, "height": 844})
    assert dialog.evaluate("d=>d.scrollWidth<=d.clientWidth")
    dialog.locator(".local-match-switch button").first.click()
    album_search = dialog.locator(".local-match-tools input")
    album_search.fill("dUO")
    assert dialog.locator(".local-match-source:visible").count() == 1
    album_search.fill("ORIGINAL album")
    assert dialog.locator(".local-match-source:visible").count() == 1
    prefer.click()
    assert covers.first.is_visible() and covers.first.input_value() == "album"
    assert dialog.locator(".local-match-track:visible").count() == 4
    assert pairs.first.locator(".chosen").inner_text().endswith("1800 × 1800")
    assert checked() == [True, False, False, False] and apply.is_enabled()
    page.set_viewport_size({"width": 1280, "height": 960})
    dialog.locator("summary").click()
    original = dialog.locator(".local-match-originals input")
    original.wait_for(timeout=4000)
    assert original.count() == 1 and not original.is_checked()
    original.check()
    assert apply.inner_text() == "Apply Results (2)"
    page.once("dialog", lambda d: d.dismiss())
    apply.click()
    assert dialog.is_visible() and page.evaluate("requests.length") == 1
    page.once("dialog", lambda d: d.accept())
    apply.click()
    page.evaluate("() => localLaunch")
    assert page.evaluate("requests[1]") == {"url": "/api/jobs", "payload": {"kind": "comp", "payload": {
        "album_id": "x", "track_keys": ["k6"], "local_matches": [
            {"ref": "album", "track_keys": ["k6"], "verified_keys": [],
             "original_keys": ["original"], "confirm_originals": True}]}}}
    # A title suggestion opens a scoped review. Select All and album
    # preferences can still apply exact songs without including this one.
    page.evaluate("""() => {
      window.requests=[];
      const art={image:state.fallbackTracks[6].thumbnail,width:1000,height:1000,side:1200,originals:[]};
      window.fetch=async(url,opts)=>{
        if(url==="/api/audit/events")return savedFetch(url,opts);
        requests.push({url,payload:JSON.parse(opts.body)});
        if(url==="/api/comp/local-matches")return Response.json([
          {...art,ref:"variant",title:"Symbol album",artist:"Solo",keys:["k6"],related:"title variant"},
          {...art,ref:"exact",title:"Exact album",artist:"Duo",keys:["k7"]}
        ]);
        return Response.json({id:"apply"});
      };
      window.variantReview=reviewLocalMatches([state.fallbackTracks[6],state.fallbackTracks[7]],null,true);
    }""")
    dialog.wait_for(timeout=4000)
    assert dialog.get_by_text("Title variants · review individually · 1").is_visible()
    assert selected.count() == 1 and albums.count() == 1
    dialog.get_by_text("Select All", exact=True).click()
    assert apply.inner_text() == "Apply Results (1)"
    dialog.get_by_text("Select Preferred", exact=True).click()
    assert apply.inner_text() == "Apply Results (1)"
    selected.first.uncheck()
    dialog.get_by_text("Review title variant", exact=True).click()
    page.evaluate("()=>variantReview")
    assert page.evaluate("requests.slice(1)") == [{"url": "/api/jobs", "payload": {
        "kind": "comp", "payload": {"album_id": "x", "track_keys": ["k6"]}}}]
    page.evaluate("""() => {
      const track=state.fallbackTracks[6];
      window.onlyVariants=localMatchDialog([{group:state.album,track}],["First","Second"].map(title=>({
        title,ref:title,artist:"Solo",keys:["k6"],image:track.thumbnail,related:"title variant",originals:[]
      })),null,true);
    }""")
    dialog.wait_for(timeout=4000)
    assert dialog.get_by_text("Review title variants (2)", exact=True).is_visible()
    assert not selected.count() and not albums.count() and apply.is_disabled()
    assert not dialog.get_by_text("Select Preferred", exact=True).is_visible()
    dialog.get_by_text("Cancel", exact=True).click()
    assert page.evaluate("()=>onlyVariants") is None
    page.evaluate("() => {window.fetch=savedFetch;reviewJob=savedReview}")

    # All Tracks remains available for browsing. Only unfinished destinations
    # can enter Local Matches, even if the search changed after the last render.
    previews = []

    def still(route):
        previews.append(route.request.url)
        route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"/>')

    page.route("**/api/image/animated*", still)
    page.evaluate("""() => {
      window.allRows=state.fallbackTracks;
      state.fallbackTracks=[6,7,8,500].map(i=>allRows[i]);
      state.server.animate_webp_preview=true;
      state.compFilter="allTracks";
      window.localRequests=[];
      window.fetch=async (url,opts)=>{
        if(url!=="/api/comp/local-matches")return savedFetch(url,opts);
        localRequests.push(JSON.parse(opts.body).tracks.map(t=>t.track_key));
        return Response.json([{ref:"saved",title:"Saved source",artist:"Solo",verified_comp:true,
          image:"/api/image/animated",side:1200,width:1800,height:1800,originals:[],keys:["k6","k7","k8","k500"]}]);
      };
      renderCompWorkspace();
    }""")
    local_button = page.locator("#reportLocal")
    assert not local_button.evaluate("b=>b.hidden")
    local_button.evaluate("b=>b.click()")
    dialog.wait_for(timeout=4000)
    assert page.evaluate("localRequests[0].sort()") == ["k6", "k7", "k8"]
    assert selected.count() == 3 and not dialog.get_by_text("Review individually").is_visible()
    assert dialog.locator(".local-match-badge").all_text_contents() == ["3 tracks · 1200 × 1200"]
    dialog.get_by_text("Select Preferred", exact=True).click()
    assert apply.inner_text() == "Apply Results (3)"
    dialog.locator(".local-match-source button img").first.wait_for(timeout=4000)
    dialog.locator(".local-match-source button").first.click()
    zoom.locator("img[src$='?comp_preview=large']").wait_for(timeout=4000)
    zoom.get_by_text("Close", exact=True).click()
    assert any(url.endswith("?comp_preview=thumb") for url in previews)
    assert all("?comp_preview=" in url for url in previews)
    assert page.evaluate("imageSource('/api/image/animated')") == "/api/image/animated"
    dialog.get_by_text("Cancel", exact=True).click()
    page.wait_for_function("()=>!state.launchActive")
    page.locator("#trackSearch").fill("Song 7")
    local_button.evaluate("b=>b.click()")
    dialog.wait_for(timeout=4000)
    assert page.evaluate("localRequests[1]") == ["k7"] and selected.count() == 1
    dialog.get_by_text("Cancel", exact=True).click()
    page.wait_for_function("()=>!state.launchActive")
    page.evaluate("""async () => {
      await reviewLocalMatches([allRows[500]], null, true);
      state.fallbackTracks=allRows;
      $("trackSearch").value="";
      window.fetch=savedFetch;
      renderCompWorkspace();
    }""")
    assert page.evaluate("localRequests.length") == 2

    # Manual review includes unfinished individual fronts on All Tracks.
    # Untouched tracks and reset covers are in Needs art. Never search a
    # preferred-size picture awaiting verification or a cover in Cover Match.
    page.evaluate("""async () => {
      const check=(ok, msg)=>{if(!ok)throw Error(msg)};
      const items=["Johnny Angel","The Loco-Motion","Hey Baby","The Wanderer","Missing","Saved"].map((title,i)=>({
        title,key:"track"+i,file:i+".mp3",status:i===5?"green":"blue",completed:i===5,
        side:1200,width:i===1||i===3?900:1200,height:i===1||i===3?900:1200,
        artwork_present:i!==4,save_existing_sha256:i<2?"a".repeat(64):"",
        album_cover_match:i===2||i===3,reapply_matching:i===2,cover_match_sha256:i===5||i===3?"digest":""
      }));
      const sent=[];
      const review=reviewJob;
      reviewJob=async()=>{};
      window.fetch=async (url,opts)=>{
        const data=JSON.parse(opts.body);
        sent.push(url==="/api/comp/local-matches"?data.tracks.map(t=>t.track_key)
          :url==="/api/jobs"?data.payload.track_keys:data.groups[0].track_keys);
        return Response.json(url==="/api/comp/local-matches"?[]:{id:"test"});
      };
      try {
        for(const artist of [false,true]){
          state.fallbackTracks=items;
          state.compReportVisible=artist;
          state.artist=artist?{id:"artist"}:null;
          state.compGroups=artist?[{id:"comp",name:"Billboard",tracks:items}]:[];
          state.editorMode=artist?"artist":"fallback";
          renderCompWorkspace();
          state.compFilter="needsArt";
          renderCompWorkspace();
          check(compRowView.visible.map(r=>r.track.key).join()==="track0,track1,track2,track4","Needs art scope");
          check(compRowLabel(items[2])==="Ready to rematch"&&compRowLabel(items[3])==="Cover Match","Reset label");
          check($("reportSave").textContent==="Save COMP (2)" && compRowView.covers===2,"Separate counts");
          if(artist)await launchArtistComp(); else await launchFallback();
          check(sent.splice(0).map(keys=>keys.join()).join("|")==="track1,track2,track4|track1,track2,track4","Discovery scope");
          state.compFilter="allTracks";
          if(artist)await launchArtistComp(); else await launchFallback();
          check(!sent.length,"All tracks cannot start Launch Review");
          check(compSaveTargets(compReportGroups()).targets.map(t=>t.track_key).join()==="track0,track1","Save scope");
        }
      } finally {
        window.fetch=savedFetch; reviewJob=review;
        state.editorMode="fallback";state.artist=null;state.compReportVisible=false;state.compGroups=[];
        state.fallbackTracks=allRows;
        renderCompWorkspace();
      }
    }""")

    # Billboard 1962. The old shared picture differs from cover.png.
    # Click the real controls in both scopes, including a narrowed search.
    page.evaluate("""async () => {
      const check=(ok,msg)=>{if(!ok)throw Error(msg)};
      const tracks=Array.from({length:100},(_,i)=>({
        key:"t"+i, title:"Title "+i, file:i+".mp3", artist:"Artist "+i, side:1200,
        width:i<69?1024:1200, height:i<69?1024:1200, artwork_present:true,
        status:i<71?"blue":"green", completed:i>=71, album_cover_match:false,
        save_existing_sha256:i<69?"a".repeat(64):i<71?"b".repeat(64):""
      }));
      const sent=[], review=reviewJob, priorAlbum=state.album, confirmReset=window.confirm;
      window.confirm=()=>true;
      reviewJob=async()=>{};
      window.fetch=async(url,opts)=>{
        if(!opts?.body)return savedFetch(url,opts);
        const data=JSON.parse(opts.body);
        if(url==="/api/audit/events")return Response.json({});
        if(url==="/api/fallback/reset-cover-matches") {
          check(data.confirmed&&data.tracks.every(t=>t.pending&&t.shared&&t.sha256==="a".repeat(64)),"Reset evidence");
          sent.push(["reset",data.tracks.map(t=>t.track_key)]);
          return Response.json({reopened:data.tracks.length,thumbnails:{}});
        }
        if(url==="/api/comp/local-matches") {
          if(data.count_only) {
            check(data.tracks.length===69 && data.tracks.every(t=>Number(t.track_key.slice(1))<69),
              "Only count reset tracks eligible for local review");
            return Response.json({keys:["t67","t68"]});
          }
          sent.push(["local",data.tracks.map(t=>t.track_key)]);
          return Response.json([]);
        }
        if(url==="/api/jobs"||url==="/api/jobs/comp-batch") {
          sent.push(["review",(data.payload||data.groups[0]).track_keys]);
          return Response.json({id:"test"});
        }
        throw Error("Unexpected action "+url);
      };
      try {
        for(const artist of [false,true]){
          for(const t of tracks.slice(0,69))Object.assign(t,{reapply_matching:false,album_cover_match:false,
            save_existing_sha256:"a".repeat(64),front_sha256:"a".repeat(64)});
          state.fallbackTracks=tracks;
          state.compReportVisible=artist;
          state.album=artist?null:{id:"comp",name:"Charts",tracks:100};
          state.artist=artist?{id:"artist",name:"Artist",albums:[]}:null;
          state.compGroups=artist?[{id:"comp",name:"Charts",tracks}]:[];
          state.editorMode=state.libraryMode=artist?"artist":"fallback";
          state.compFilter="allTracks";
          renderCompWorkspace();displayProfiles.sync();
          check(!sent.length,"Opening a report must not launch work");
          check($("reportLocal").hidden&&$("reportLaunch").hidden,"All tracks stays a browser");
          check($("reportSave").textContent==="Save COMP (2)"&&compRowView.needsArt===2&&compRowView.covers===69&&
            compRowView.visible.length===100&&compRowView.verified===29,"Hold shared covers for review");
          check(compRowLabel(tracks[0])==="Shared artwork · Review","Shared front label");
          $("coverMatch").click();
          check(compRowView.visible.length===69&&!$("reportResetMatches").hidden,"Review all 69");
          await $("reportResetMatches").onclick();
          check(sent.length===1&&sent[0][0]==="reset"&&sent[0][1].length===69,"Explicit reset only");
          sent.length=0;
          check(state.compFilter==="needsArt"&&compRowView.needsArt===71&&compRowView.covers===0,"Reset switches tabs");
          check(!$("reportLocal").hidden&&!$("reportLaunch").hidden,"Both manual controls after reset");
          await new Promise(r=>setTimeout(r,0));
          check($("reportLocal").textContent==="Local Matches (2)", "Display unique eligible matches");
          $("trackSearch").value="Title 67";searchCompRows();
          check($("reportLocal").textContent==="Local Matches (1)", "Count follows active search");
          $("trackSearch").value="";searchCompRows();
          await $("reportLocal").onclick();
          check(sent.length===1&&sent[0][0]==="local"&&sent[0][1].length===69&&
            sent[0][1].every(key=>Number(key.slice(1))<69),"Local targets exclude verified tracks");
          sent.length=0;
          $("trackSearch").value="Title 67";searchCompRows();
          await $("reportLaunch").onclick();
          check(JSON.stringify(sent)===JSON.stringify([["local",["t67"]],["review",["t67"]]]),"Launch scope");
          sent.length=0;
          $("trackSearch").value="Title 99";searchCompRows();
          check($("reportLocal").hidden&&$("reportLaunch").hidden,"No broadening a verified-only search");
          $("trackSearch").value="";searchCompRows();
        }
        const copies=tracks.slice(0,2).map(t=>({...t,artist:"Solo",reapply_matching:false,
          album_cover_match:false,save_existing_sha256:"a".repeat(64)}));
        check(compSaveTargets([{tracks:copies}]).targets.length===2,"Same-artist artwork remains eligible");
        check(compSaveTargets(copies.map((t,i)=>({tracks:[{...t,artist:String(i)}]}))).targets.length===2,"Album scope");
        for(const side of [1200,1024]) {
          const preferred=copies.map((t,i)=>({...t,artist:String(i),width:side,height:side,side}));
          check(compSaveTargets([{tracks:preferred}]).targets.length===2,"Verify existing preferred artwork");
          check(preferred.every(t=>compRowLabel(t)==="Ready to save"&&!compLocalTarget(t)&&!compReviewTarget(t)),
            "Preferred-size fronts never enter bulk discovery");
        }
        // Matching size alone never puts an image into Cover Match.
        // A previously saved matching image stays there after a size change.
        const saved={...tracks[80],cover_match_sha256:"d".repeat(64)};
        const oldSize={...saved,key:"old",status:"purple",width:1024,height:1024,album_cover_match:true};
        const untouched={...oldSize,key:"pending",status:"blue",completed:false};
        check(!compCoverMatch(tracks[81])&&compCoverMatch(untouched),"Match by picture");
        for(const track of [saved,oldSize,untouched]) {
          check(compCoverMatch(track)&&!compNeedsArt(track)&&!compReviewTarget(track),"Cover recovery");
          applyCompTrackStatus(track,{status:"blue",completed:false,cover_match_sha256:"",album_cover_match:true,
            reapply_matching:true,save_existing_sha256:""});
          check(!compCoverMatch(track)&&compNeedsArt(track)&&compLocalTarget(track),"Reset moves to Needs art");
        }
      } finally {
        window.fetch=savedFetch;reviewJob=review;state.album=priorAlbum;window.confirm=confirmReset;
        state.editorMode=state.libraryMode="fallback";state.artist=null;state.compReportVisible=false;state.compGroups=[];
        state.fallbackTracks=allRows;renderCompWorkspace();displayProfiles.sync();
      }
    }""")

    # Mixed report. Verification removes three rows from Needs art while
    # keeping the 432 reset tracks and one skipped song.
    page.evaluate("""() => {
      state.compFilter="needsArt";
      state.fallbackTracks=allRows.map((t,i)=>({
        key:t.key, title:t.title, file:t.file, status:i<558?"green":i===558?"purple":"blue",
        completed:i<559, repairable:i===558, reapply_matching:i>=562, skipped:i===561,
        artwork_present:true, album_cover_match:i>=562,
        width:i===558?1800:i===559?1024:1200,height:i===558?1800:i===559?1024:1200,side:1200,
        save_existing_sha256:i>=558 && i<=560?"a".repeat(64):""
      }));
      window.savedPreview=state.fallbackTrack={...state.fallbackTracks[559]};
      window.saves=[];
      window.fetch=async (url,options)=>{
        if(url!=="/api/fallback/save-existing-artwork") return savedFetch(url,options);
        saves.push(JSON.parse(options.body));
        return Response.json(saves[0].tracks.map(t=>({...t,saved:true,resized:t.track_key!=="k560",
          width:1200,height:1200,bytes:1000,artwork_sha256:"b".repeat(64)})));
      };
      renderCompWorkspace();displayProfiles.sync();
    }""")
    save = page.locator("#reportSave")
    rematch = page.locator("#reportReapply")
    assert rematch.is_visible() and rematch.inner_text() == "Reapply Matching (432)"
    assert page.locator("#needsArt").inner_text().endswith("(436)")
    assert page.locator(".fallback-track:not([hidden])").count() == 436
    assert page.evaluate("fallbackCompLaunchTargets().map(t=>t.key)") == [f"k{i}" for i in range(558,994) if i != 560]
    assert save.is_visible() and save.inner_text() == "Save COMP (3)"
    assert page.evaluate("compRowLabel(state.fallbackTracks[559])") == "Resize on save"
    assert local_button.is_visible() and page.locator("#reportLaunch").is_visible()
    save.click(timeout=3000)
    page.wait_for_function("()=>saves.length===1 && !state.compBusy")
    assert page.evaluate("saves[0]") == {
        "artist_id": "", "musicbrainz_retry": False, "accept_existing": True,
        "tracks": [{"album_id": "x", "track_key": "k558", "sha256": "a" * 64, "repair": True},
                   {"album_id": "x", "track_key": "k559", "sha256": "a" * 64},
                   {"album_id": "x", "track_key": "k560", "sha256": "a" * 64}],
    }
    assert page.evaluate("state.fallbackTracks.slice(558,561).map(t=>t.width)") == [1200,1200,1200]
    assert page.evaluate("savedPreview.height===1200 && !state.fallbackTrack")
    assert page.locator("#trackProgress").inner_text() == "561 of 994 verified"
    assert page.locator("#needsArt").inner_text().endswith("(433)")
    assert save.is_hidden() and page.locator("#reportWheel").is_visible()
    reapply = page.locator('#reportWheel [data-action="reportReapply"]')
    assert reapply.get_attribute("aria-label") == "Reapply Matching (432)"
    assert reapply.get_attribute("aria-disabled") == "false"
    assert page.evaluate("compRowLabel(state.fallbackTracks[561])") == "Skipped"
    page.evaluate("""() => {
      window.fetch=savedFetch;
      state.fallbackTrack=null;
      state.fallbackTracks=allRows;
      state.compFilter="allTracks";
      renderCompWorkspace();
    }""")

    page.evaluate("""async () => {
      const check=(ok, msg)=>{if(!ok)throw Error(msg)};
      const tracks=state.fallbackTracks.slice(0,9);
      state.fallbackTracks=tracks;
      state.album.tracks=tracks.length;
      const targets=tracks.map(track=>({albumId:"x",track}));
      let reads=0, outstanding=0, peak=0;
      const originalFetch=window.fetch;
      window.fetch=async (url, options)=>{
        if (!url.includes("track-status")) return originalFetch(url,options);
        reads++;
        outstanding++;
        peak=Math.max(peak,outstanding);
        await new Promise(resolve=>setTimeout(resolve,1));
        outstanding--;
        return Response.json({status:"green",completed:true,cover_match_sha256:"digest"});
      };
      const completed=await checkCompTracks(targets,()=>true, changed=>{
        patchCompChecks(changed);
        stopCompReads();
      });
      check(!completed && reads===3 && tracks.filter(track=>track.checkStopped).length===6,"Stop checks");
      await checkCompTracks(targets.slice(3),()=>true,patchCompChecks);
      renderCompWorkspace();
      check(peak===3 && reads===9 && $("trackProgress").textContent==="9 of 9 verified","Resume checks");
      check($("reportLaunch").hidden && $("reportSave").hidden && $("reportLocal").hidden,"No local review after completion");
      state.compFilter="coverMatch";
      $("trackSearch").value="Song 3";
      searchCompRows();
      check(compRowView.visible.length===1 && $("reportReapply").textContent.endsWith("(1)"),"Reapply scope");
      state.fallbackTrack={...tracks[3]};
      showCompSelection(tracks[3]);
      check(!$("trackSteps").hidden && $("nextTrack").disabled,"Filtered selection");
      state.jobs=[{id:1,kind:"comp",state:"running"}];
      renderProcessingStatus();
      check(compRowView.selected.row.getAttribute("aria-disabled")==="true","Lock");
      state.jobs[0].progress={message:"Checking track credits · Johnny Angel"};
      displayProfiles.syncStop();
      check($("searchStatus").textContent==="Checking credits","Credit check shown as art search");
      state.jobs=[{id:2,kind:"embed-album",state:"staged",payload:{album_id:"x",name:"Test",tracks:9}}];
      state.queueControls={};
      renderProcessingStatus();
      check(!compRowView.selected.row.hasAttribute("aria-disabled"),"Unlock");
      renderQueue();
      const card=$("embedQueue").firstElementChild;
      renderQueue();
      check(card===$("embedQueue").firstElementChild,"Staged card churn");
      state.jobs[0].state="running";
      renderQueue();
      check(card!==$("embedQueue").firstElementChild,"Stale card");
      state.jobs=[];
      state.editorMode="artist";
      state.artist={id:"artist"};
      state.compReportVisible=true;
      state.compGroups=[{id:"a",name:"One",tracks:tracks.slice(0,4)},{id:"b",name:"Two",tracks:tracks.slice(4)}];
      renderCompWorkspace();
      const row=compRowView.entries.get(tracks[7]).row;
      state.compTrack={...tracks[7],albumId:"b"};
      showCompSelection(tracks[7]);
      check(row.getAttribute("aria-current")==="true" && $("trackPosition").textContent==="8 / 9","Artist navigation");
      state.compFilter="needsArt";
      for(const t of tracks)t.checking=true;
      renderCompWorkspace();
      patch(0,"green");
      patch(4,"green");
      check(!compRowView.visible.length && compRowView.sections.every(s=>s.verified===1),"Artist counters");
      patch(5,"blue");
      check(compRowView.visible.length===1 && compRowView.visible[0].track.key==="k5","Artist placeholder");
      check(JSON.stringify(artistCompLaunchGroups())===JSON.stringify([{id:"b",keys:["k5"]}]),"Artist scope");
      window.fetch=originalFetch;
      state.compReportVisible=false;
      state.artist=null;
    }""")
    page.evaluate("""() => {
      state.fallbackTrack=null;
      window.oldFetch=window.fetch;
      window.requests=[];
      window.fetch=async (url,options)=>{
        if(!url.includes("/api/preview/render")) return oldFetch(url,options);
        return new Promise(resolve=>requests.push({options, resolve}));
      };
      state.editorMode="album";
      state.album={id:"album",name:"Record",cover:"/art-1"};
      $("selectedFrame").replaceChildren(node("img","selected-image"));
      applyPreviewEffects();
    }""")
    page.wait_for_timeout(300)
    assert page.evaluate("()=>requests.length===0"), "Unedited saved cover triggered a render"
    page.evaluate("""() => {
      state.selectedCover={image:"/candidate"};
      applyPreviewEffects();applyPreviewEffects();
    }""")
    page.wait_for_function("()=>requests.length>0")
    page.evaluate("""()=>{applyPreviewEffects();applyPreviewEffects()}""")
    page.wait_for_timeout(300)
    assert page.evaluate('()=>requests.length===1 && requests[0].options.priority==="high"')
    page.evaluate("""()=>{state.selectedCover={image:"/art-2"};applyPreviewEffects();}""")
    page.wait_for_function("()=>requests.length>1")
    assert page.evaluate("()=>requests[0].options.signal.aborted")
    page.evaluate("""()=>requests[1].resolve(Response.json({image:"/fresh"}))""")
    page.wait_for_function("""()=>state.renderedPreview.album?.image==="/fresh" """)
    page.evaluate("""()=>{requests[0].resolve(Response.json({image:"/stale"}));applyPreviewEffects()}""")
    page.wait_for_timeout(300)
    assert page.evaluate("""()=>requests.length===2 && state.renderedPreview.album.image==="/fresh" &&
      $("selectedFrame").querySelector("img").getAttribute("src")==="/fresh" """)
    # Hold embedded readback until after an album switch. A slow result
    # must never enable Save Album on a different selection or reset an edit.
    page.evaluate("""() => {
      state.libraryMode="artists";
      state.selectedCover=null;
      state.renderedPreview.album=null;
      state.artist={id:"artist", name:"Artist", albums:[]};
      window.readbacks=[];
      window.fetch=async (url,options)=>{
        if(!url.startsWith("/api/album?")) return oldFetch(url,options);
        const query=new URL(url,location.href).searchParams, id=query.get("id");
        if(query.get("part")==="preview") return Response.json({id, name:id,
          artist_id:"artist", artist_name:"Artist", tracks:3, cover:"/"+id, cover_found:true,
          static_cover_found:true, embedded_meta:null, candidates:[]});
        if(query.get("part")==="embedded")
          return new Promise(resolve=>readbacks.push({id, options, resolve}));
        throw Error("Unexpected blocking album read");
      };
      window.finishRead=(i,cover="/"+readbacks[i].id)=>readbacks[i].resolve(Response.json({
        id:readbacks[i].id, cover, embedded_meta:{save_existing_sha256:"test", track_count:3,
          embedded_count:3, resolution:"1200 × 1200", current_width:1200, current_height:1200}
      }));
    }""")
    page.evaluate('()=>chooseAlbum("first")')
    page.wait_for_function("()=>readbacks.length===1",timeout=3000)
    assert page.evaluate("""()=>state.album.cover==="/first" && $("saveAlbum").hidden &&
        $("reviewExtra").textContent.includes("Checking embedded")""")
    page.evaluate('()=>chooseAlbum("second")')
    page.wait_for_function("()=>readbacks.length===2",timeout=3000)
    page.evaluate("()=>finishRead(0)")
    assert page.evaluate("""()=>readbacks[0].options.signal.aborted && state.album.id==="second" &&
      state.album.embedded_meta===null && $("saveAlbum").hidden""")
    page.evaluate('()=>finishRead(1,"/changed")')
    page.wait_for_function("()=>!!state.album.readbackError",timeout=3000)
    assert page.evaluate('()=>$("saveAlbum").hidden')
    page.evaluate('()=>chooseAlbum("third")')
    page.wait_for_function("()=>readbacks.length===3",timeout=3000)
    page.evaluate("()=>finishRead(2)")
    page.wait_for_function('()=>!$("saveAlbum").hidden',timeout=3000)
    assert page.evaluate('()=>$("reviewExtra").textContent.includes("1200")')

    # LAUNCH may have usable artwork and a temporary release lookup error
    # together. Retry stays with this Album and clears on recovery or Skip.
    page.evaluate("""() => {
      state.album.album_mbid="dddddddd-dddd-4ddd-addd-dddddddddddd";
      window.albumCalls=[];
      window.fetch=async (url,options)=>{
        if(url!=="/api/search/album") return oldFetch(url,options);
        const payload=JSON.parse(options.body);
        albumCalls.push([payload.id,payload.release_id,payload.musicbrainz_retry]);
        const candidate={name:"cover.jpg",kind:"cover",source:"iTunes",width:1800,height:1800,
                         acceptable:true,image:payload.musicbrainz_retry?"/official":"/indexed"};
        return Response.json(payload.musicbrainz_retry ? {candidates:[candidate],warnings:[]} :
          {candidates:[candidate],warnings:["Using indexed album details"],
           musicbrainz_retry:{message:"ReadTimeout",retry_at:0}});
      };
    }""")
    launch = page.locator("#searchButton")
    launch.click(timeout=3000)
    retry = page.locator("#albumMusicBrainzRetry")
    retry.wait_for(state="visible", timeout=3000)
    assert page.evaluate('()=>state.candidates.some(c=>c.image==="/indexed")')
    retry.click(timeout=3000)
    page.wait_for_function('()=>!processingBlocked() && state.candidates.some(c=>c.image==="/official")',
                           timeout=4000)
    assert retry.is_hidden()
    assert page.evaluate("albumCalls") == [["third", None, False], ["third", None, True]]
    launch.click(timeout=3000)
    launch.click(timeout=3000)
    retry.wait_for(state="visible", timeout=3000)
    launch.click(timeout=3000)
    retry.wait_for(state="hidden", timeout=3000)

    # Direct album searches own the status bar before the first poll, even
    # if another action tries to start in the very same turn.
    page.evaluate("""()=>{
      window.releaseCalls=0;
      window.fetch=(url,options)=>{
        if(url!=="/api/musicbrainz")return oldFetch(url,options);
        ++releaseCalls;
        return new Promise(resolve=>{window.releaseResult=resolve});
      };
      $("musicbrainzButton").click();
      $("advancedDialog").querySelector(".mb-options button").click();
      $("musicbrainzButton").click();
      chooseMusicBrainz();
    }""")
    assert page.evaluate("""()=>releaseCalls===1 && processingBlocked()
      && $("processingPhase").textContent==="In process"
      && $("processingDetail").textContent.includes("Searching artwork sources")
      && $("musicbrainzButton").getAttribute("aria-disabled")==="true" """)
    page.evaluate("""()=>releaseResult(Response.json([]))""")
    page.wait_for_function("()=>!processingBlocked()",timeout=3000)
    page.evaluate("""()=>{clearQueuedDecision();window.fetch=oldFetch}""")

    # A terminal MusicBrainz 503 can return regular candidates and a Retry
    # action together. It is not a list of MusicBrainz releases.
    page.evaluate("""async()=>{
      window.fetch=(url,options)=>url!=="/api/musicbrainz" ? oldFetch(url,options) :
        Promise.resolve(Response.json({musicbrainz_retry:{message:"MusicBrainz returned HTTP 503",retry_at:0},
          candidates:[{image:"/failover",source:"iTunes",name:"Cover",width:1800,height:1800}],warnings:[]}));
      await chooseMusicBrainz();
    }""")
    assert page.evaluate("""()=>!processingBlocked() && state.candidates.some(c=>c.image==="/failover")
      && !!state.albumMusicBrainzRetry && !activeArtworkDecision()""")
    page.evaluate("""()=>{window.fetch=oldFetch;state.albumMusicBrainzRetry=null;clearAlbumSearchSession();
      renderCandidateLaunchControl();renderProcessingStatus()}""")

    # STOP must send the same request ID and retain the status lock until
    # acknowledgement. A direct search has no queue job to cancel.
    for button, endpoint in (("searchButton", "/api/search/album"), ("musicbrainzButton", "/api/musicbrainz")):
        page.evaluate("""([button,endpoint])=>{
          window.pendingStop=null;
          window.directCalls=[];
          window.fetch=(url,options)=>{
            if (url===endpoint) {
              directCalls.push(JSON.parse(options.body).search_id);
              window.directSignal=options.signal;
              return new Promise((resolve,reject)=>options.signal.addEventListener("abort",
                ()=>reject(new DOMException("aborted","AbortError"))));
            }
            if (url==="/api/search/album/cancel") {
              directCalls.push(JSON.parse(options.body).search_id);
              return new Promise(resolve=>{window.pendingStop=resolve});
            }
            if (url==="/api/jobs") return Promise.resolve(Response.json([]));
            if (url==="/api/jobs/action") directCalls.push("wrong scope");
            return oldFetch(url,options);
          };
          $(button).click();
          if (button==="musicbrainzButton") $("advancedDialog").querySelector(".mb-options button").click();
        }""", [button,endpoint])
        page.locator("#displayStop").click(timeout=3000)
        page.wait_for_function("()=>!!pendingStop",timeout=3000)
        assert page.evaluate("""()=>{
          $("musicbrainzButton").click(); $("searchButton").click();
          return processingBlocked() && state.launchStopping && !directSignal.aborted &&
            directCalls.length===2 && directCalls[0] && directCalls[0]===directCalls[1];
        }""")
        page.evaluate("()=>pendingStop(Response.json({cancelled:true}))")
        page.wait_for_function("()=>directSignal.aborted && !processingBlocked()",timeout=3000)
        page.evaluate("()=>{window.fetch=oldFetch}")

    # Count matches once on either report without opening a picker or starting a job.
    page.evaluate("""async () => {
      state.libraryMode="fallback";
      window.autoWork=[];
      window.counts=[];
      window.pendingTrack={key:"pending",title:"Pending",file:"pending.mp3",status:"blue"};
      window.fetch=async (url,options)=>{
        if(url.startsWith("/api/album?"))return Response.json({
          id:"manual",name:"Album",fallback:true,tracks:1,candidates:[]});
        if(url.startsWith("/api/fallback/tracks?"))return Response.json([pendingTrack]);
        if(url.includes("track-status"))return Response.json({status:"blue",completed:false,artwork_present:false});
        if(url==="/api/comp/local-matches" && JSON.parse(options.body).count_only){
          const data=JSON.parse(options.body);
          counts.push(data);
          return Response.json({keys:data.artist_id?[]:["pending"]});
        }
        if(url==="/api/comp/local-matches" || url.startsWith("/api/jobs") && options?.method==="POST"){
          autoWork.push(url);
          return Response.json([]);
        }
        return oldFetch(url,options);
      };
      await chooseAlbum("manual");
    }""")
    for artist in (False, True):
        if artist:
            page.evaluate("""async () => {
              state.libraryMode="artists";
              state.artist={id:"solo",name:"Artist",albums:[]};
              state.editorMode="artist";
              primeArtistCompReport("solo",[{id:"manual",name:"Album",tracks:[pendingTrack]}]);
              await openArtistCompReport();
            }""")
        page.wait_for_function("""()=>!compReads.checks && compRowView.visible[0]?.track.artwork_present===false""",
                               timeout=5000)
        page.wait_for_function("n=>$('reportLocal').textContent==='Local Matches ('+n+')'", arg=0 if artist else 1)
        assert page.evaluate("()=>!state.compTrack && !state.fallbackTrack && !state.launchActive && !autoWork.length")
        wheel = page.locator("#reportWheel")
        local = wheel.locator('[data-action="reportLocal"]')
        launch = wheel.locator('[data-action="reportLaunch"]')
        assert wheel.is_visible() and wheel.locator("g").count() == 8
        assert local.get_attribute("aria-disabled") == "false"
        assert launch.get_attribute("aria-disabled") == "true"
        launch.locator("text").click(force=True)
        launch.locator("text").click(force=True)
        assert wheel.get_attribute("data-tone") == "invalid" and not page.evaluate("autoWork.length")
        assert page.locator("#needsArt").inner_text().endswith("(1)")
        page.locator("#needsArt").click()
        assert launch.get_attribute("aria-disabled") == "false"
        assert wheel.get_attribute("data-tone") == "idle"
        assert local.get_attribute("aria-label") == ("Local Matches (0)" if artist else "Local Matches (1)")
    assert page.evaluate("counts.map(c=>[c.artist_id,c.tracks.map(t=>t.track_key)])") == [
        ["", ["pending"]], ["solo", ["pending"]]]
    # A late response from a superseded scan must not overwrite this report.
    page.evaluate("""async () => {
      const prior=window.fetch;
      let finish;
      window.fetch=()=>new Promise(r=>{finish=r});
      const earlier=countLocalMatches();
      window.fetch=()=>Promise.resolve(Response.json({keys:[]}));
      await countLocalMatches();
      finish(Response.json({keys:["pending"]}));
      await earlier;
      window.fetch=prior;
    }""")
    assert local.get_attribute("aria-label") == "Local Matches (0)"
    local.locator("text").click()
    assert wheel.get_attribute("data-tone") == "ready"
    assert page.locator("#wheelAction").inner_text() == "Local Matches (0)"
    assert not page.evaluate("autoWork.length")
    local.press("Enter")
    page.wait_for_function("()=>autoWork.length && !state.launchActive", timeout=4000)
    assert page.evaluate("autoWork") == ["/api/comp/local-matches"]
    assert not errors, errors


if __name__ == "__main__":
    with sync_playwright() as playwright:
        channel = os.getenv("SPLINED_TEST_BROWSER_CHANNEL")
        browser = playwright.chromium.launch(channel=channel, headless=True)
        try:
            exercise(browser)
            print("PASS WebGUI responsiveness and COMP interactions")
        finally:
            browser.close()
