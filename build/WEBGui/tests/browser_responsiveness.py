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
    return route.fulfill(json={"authenticated": False})


def exercise(browser):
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
        applyCompTrackStatus(item,{status,completed:status==="green",cover_match_sha256:match?"digest":""});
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
    assert page.locator(".fallback-track:not([hidden])").count() == 991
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
        ],
      };
      renderMusicBrainzWorkspace();
    }""")
    buttons = page.locator("#musicbrainzReview button").filter(has_text="Prefer for matches")
    assert buttons.all_text_contents() == ["Prefer for matches (2)", "Prefer for matches (1)"]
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
        return Object.assign(state.fallbackTracks[i],{checking:false,width:size,height:size,
          thumbnail:"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='4' height='4'/%3E"});
      });
      const artwork={image:local[0].thumbnail,width:1800,height:1800,side:1200,originals:[]};
      window.fetch=async (url,options)=>{
        if(options?.method!=="POST" || !["/api/jobs","/api/comp/local-matches"].includes(url))return savedFetch(url,options);
        requests.push({url,payload:JSON.parse(options.body)});
        if(url==="/api/comp/local-matches")return Response.json([
          {...artwork,ref:"album",title:"Original album",artist:"Solo",keys:["k6","k500"],
            originals:[{key:"original",title:"Song 6",artist:"Solo",keys:["k6"]}]},
          {...artwork,ref:"saved",title:"Verified track",artist:"Solo",keys:["k6"],verified_comp:true},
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

    def checked():
        return selected.evaluate_all("rows=>rows.map(r=>r.checked)")

    assert checked() == [False, False, False, False]
    grades = dialog.locator(".local-match-badge")
    assert grades.evaluate_all("badges=>badges.map(b=>b.dataset.grade)") == ["below", "below", "ready", "convert"]
    assert grades.first.inner_text() == "2 tracks · 1200 × 1200"
    pairs = dialog.locator(".local-match-pair")
    assert pairs.nth(1).locator(".current").inner_text().endswith("1200 × 1200")
    assert pairs.nth(1).locator(".chosen").inner_text().endswith("800 × 800")
    assert pairs.nth(1).locator("img").count() == 2
    apply = dialog.locator(".local-match-apply")
    matched = dialog.get_by_text("Select Matched", exact=True)
    matched.click()
    assert checked() == [False, True, True, False]
    dialog.get_by_text("Select All", exact=True).click()
    assert checked() == [True, True, True, False] and apply.is_disabled()
    matched.click()
    assert checked() == [False, True, True, False] and apply.is_enabled()
    selected.nth(1).uncheck()
    selected.nth(2).uncheck()

    # Preferred covers can overlap. The remaining conflict needs an explicit choice.
    albums = dialog.locator(".local-match-source input")
    albums.first.check()
    albums.nth(1).check()
    albums.nth(2).check()
    prefer = dialog.get_by_text("Select Preferred", exact=True)
    prefer.click()
    assert checked() == [True, True, False, False] and apply.is_disabled()
    cover = dialog.locator(".local-match-track select").first
    assert cover.input_value() == ""
    search = dialog.locator("input[type=search]")
    search.fill("Song 7")
    assert cover.is_hidden() and dialog.locator(".local-match-source:visible").count() == 1
    dialog.locator(".local-match-resolve").click()
    assert cover.evaluate("el=>el===document.activeElement") and search.input_value() == ""
    cover.select_option("saved")
    prefer.click()
    assert cover.input_value() == "saved" and apply.is_enabled()
    page.set_viewport_size({"width": 390, "height": 844})
    assert dialog.evaluate("d=>d.scrollWidth<=d.clientWidth")
    dialog.locator(".local-match-switch button").first.click()
    albums.nth(1).uncheck()
    albums.nth(2).uncheck()
    prefer.click()
    assert cover.is_visible() and cover.input_value() == "album"
    assert pairs.first.locator(".chosen").inner_text().endswith("1800 × 1800")
    selected.nth(1).uncheck()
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
    page.evaluate("() => {window.fetch=savedFetch;reviewJob=savedReview}")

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
      check($("reportLaunch").hidden && $("reportSave").hidden,"No writes after completion");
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
      check(compRowView.visible.length===7 && compRowView.sections.every(s=>s.verified===1),"Artist counters");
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
