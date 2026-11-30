# SPLINED WebGUI

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `ART-001..004`, `SAFE-001`, `UI-001`, `LIFE-001..009`, `WEB-LIFE-001..009`, `VISUAL-001..004`, `STATE-POLICY-001..004`, and `AUDIO-INTEGRITY-001..006`; [media-state](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), [lifecycle](../schema/lifecycle-policy.json), and [Config v5 settings](../schema/settings-ui.json).

This is the user guide for the Python/browser implementation. WebGUI handles
providers, image processing, library files, and artwork-only media writes; PostgreSQL stores
its catalog, completion ledger, audit events, administrator account, and
persistent work queue. Windows is a separate native Rust/Slint application with
its own SQLite store. The two runtimes share concepts, not a live database or
guaranteed interface parity.

Use the [Docker deployment guide](webgui-docker-deployment.md) for containers,
networking, volumes, PostgreSQL, and backup. This page starts after the services
are running.

## First run

1. Open `http://127.0.0.1:8080` on the server or its configured address.
2. Create the single WebGUI administrator with a username, password,
   confirmation, and the deployment's `SPLINED_WEB_TOKEN`.
3. In **Settings**, choose server-visible paths for the Music Library,
   Persistent Cache, V/A / OST Artist Images, logs, and credentials.
4. Review output and provider settings, save, and choose **Full Refresh Library
   Index** for the first publication.
5. Begin in `read` mode. Change **mode** to `write` only after the reported
   decisions and backup plan are satisfactory.

The deployment token authorizes first enrollment and password recovery but is
never stored in PostgreSQL. Later visits use the saved username and password.
After an account exists, **Forgot password?** validates the unchanged token,
replaces only the password hash, and invalidates active browser sessions. It
does not change PostgreSQL credentials, catalog rows, or artwork records.

All WebGUI paths are paths on the server or inside the container, not on the
computer running the browser. A blank V/A / OST Artist Images Directory uses
Persistent Cache Directory itself. Any other value must resolve to a persistent
server-visible image directory.

### Index maintenance

On later launches WebGUI compares indexed Album folders and filenames without
opening every normal track. The header reports separate added, changed, and
removed counts before applying that delta. Changed COMP/Fallback Albums rebuild
their complete track identity inventory during the explicit update. Use
**Settings → Full Refresh Library Index** only for a deliberate full rebuild.
When Windows SNAP reconciliation is in use, Full Refresh preserves reconciled
fields and updates only the WebGUI/derived portions described in the
[catalog authority contract](catalog-authority.md).

### Settings map

**Settings HELP** opens the authoritative
[Config v5 reference](config-v5-reference.md). **Advanced ON/OFF · All
Sections** is one workspace-wide state.

- **Library & Files** owns library, cache, log, credential, Artist Art, and
  optional Scan Folder paths. A blank Scan Folder uses Music Library.
- **Artwork & Embedding** shows the fixed filename stems and supported formats,
  preservation rules, embedded size, and optional sample output.
- **Enhancement** owns palette, presets, fitment, resolution ranges, and bounded
  conventional enlargement. WebGUI-only presentation choices are saved under
  `webgui_ui` in Config v5.
- **Artwork Sources** owns provider order and source-policy controls.
- **Connections** edits and tests the supported credential files. Saved secrets
  are masked, separate from Config v5, and blank secret fields retain their
  existing values. With Advanced enabled, the same section exposes
  the shared [Artist & Album state policy](media-state-classification-policy.md)
  and [Artist COMP report policy](comp-report-policy.md) above Optional
  AISPLINED Provider; validation and save update their revisioned PostgreSQL
  authorities without rebuilding WebGUI.
- **Backup & Recovery** owns settings export/restore and deliberate catalog
  maintenance. Both the Safe Settings JSON and Shared Settings Contract exports
  include the active media-state and COMP report policies.
- **Processing & Logs** owns mode, history, diagnostic level, and retention.

Container deployments normally supply PostgreSQL credentials through the
environment, making the Advanced connection field server-managed. Diagnostic
level `none` suppresses runtime/access logs after restart without deleting the
bounded PostgreSQL event history.

## Artwork workflow

1. Select an artist or album. **LAUNCH** on an artist queues review of its selected eligible albums; in an album view it searches that album's configured sources. **Artist Art** opens portrait and banner search. **MusicBrainz** searches alternate releases and lets you choose which release's artwork to inspect.
2. Choose a candidate or **Upload Art**. In Enhancements, use Filters, Fitment, and Detailed to prepare the image. Wheel to zoom and drag to position artist artwork. Proposed component radios choose what is previewed and written. Both radios allow writing the portrait and banner together; Themed Packaging applies shared adjustments.

Saved Artist Art is reloaded immediately after **WRITE Artist Art**. Browser image handles include the saved file version, so the Artist Overview portrait and banner cannot reuse stale pixels after an overwrite. An existing current package can be filtered, fitted, upscaled, and written directly without starting another search. **LAUNCH** explicitly searches the configured artist-image-capable sources: Local Files, Fanart.tv, Navidrome, Deezer, Last.fm, and Discogs. Album-only sources are not advertised as artist-image searches.

Artist Overview album cards are grouped as Artist releases, Featured appearances, Soundtracks, Various Artists releases, and COMP fallback albums. Each group is ordered from newest to oldest. COMP cards use the fallback folder's `cover.*` for display only; track artwork is still reviewed and embedded individually through COMP Report.

Artist identities are canonicalized before the overview is rendered. Name variants such as `*NSYNC` and `NSYNC`, or a legacy blank-identity row beside the same MusicBrainz identity, contribute to one Artist entry and one complete appearance list. The first selection hydrates and persists the Navidrome/OpenSubsonic appearance projection before loading its COMP summary, so the initial render cannot show only the primary albums. The persisted projection remains available if Navidrome is temporarily unavailable and is invalidated by an explicit catalog refresh.

Media Library ordering follows the Windows list and preserves visible symbol
prefixes, so `*NSYNC` appears before alphabetic Artists. The visible count uses
the same active-filter boundary. **Albums** search evaluates Album and Artist
text across the full catalog; selecting a result opens a single-Album overview
rather than the Artist's complete discography. Artist and Album overviews use
the same metadata hierarchy, Top Genres and Top Songs sections, action tones,
and Selected Artwork calculation/footer model. The compact Artist information
table uses the native label order, permits long values to wrap, and links a
known MusicBrainz Artist ID to its Artist page. Similar Artists remain
left-aligned, use readable portrait sizes, and show whether each Artist is
indexed locally.

Album status dots and frames are governed by the same owner-directed meanings as Windows; equivalent installed presentation is an acceptance requirement, not a consequence of loading the shared policy. Blue **Pending Artwork** replaces the legacy Cyan Album Card Frame. Never use a Red Album Card Frame or a default Red name for unknown status. See the [frame legend and protected alignment boundary](media-state-classification-policy.md#album-card-frames). PostgreSQL cover and embedded-track counts drive the current state, and a completed embedding job refreshes the visible cards without requiring the artist to be reselected. A grey **EMBED Batch** button means the album is already staged; it remains clickable and the queue prevents a duplicate job.

When the Windows application completed the most recent verified artwork write
for an ordinary Album with applicable opposing provenance, the approved
presentation is a grayscale Album-card thumbnail, Dark Grey frame, Dark Grey
Album name and independent Dark Grey status dot, with the configurable
**OVERRIDE** banner. Selected Artwork shows **Windows override** and retains
its full-color preview. Other applicable dots and underlying completion
classification remain independent. The independent Dark Grey **Overridden**
count reports these cards. A later successful
WebGUI WRITE or EMBED returns the WebGUI card to its normal presentation and
transfers the same indicator to Windows. Preview, selection, refresh, restart,
failed work and cancelled work never claim ownership or clear the indicator.

The Media Library Artist aggregate uses the approved Artist/Album ownership and credit scope. Folder-wide curated COMP progress stays on the COMP card and report; unrelated tracks do not by themselves classify a credited Artist partial/error. Applicable Artist-scoped COMP evidence remains an independent classification input under the Policy Register. Compilation-tagged Albums classified as ordinary identified Albums continue to count normally; an explicit category override or the configured Curated Compilations root determines applicable fallback scope.
3. **WRITE Cover** saves the prepared cover. **WRITE Artist Art** saves the chosen components. Read mode disables these music writes. **Upscale Preview** uses conventional Lanczos enlargement toward Ideal, capped by **Max Upscale Percent**; it is not an AI reconstruction. **Upscale Below Ideal** is on by default; turn it off to preserve actual source resolution. Writing remains explicit.
4. **EMBED Batch** saves the prepared album cover and stages a verified snapshot for track embedding. It stays on the Artist/Album artwork workspace, turns the **Album Track Embedding** indicator muted purple while unfinished work exists, and clears the prior Album's candidates, Selected Artwork, Upscale Preview and comparison state to prepare for the next Album. Previously staged snapshots remain queued.
5. Open Album Track Embedding and choose **Start All Staged Albums**. This is an album-only queue: only indexed Artist Albums with a syntactically valid MusicBrainz Release ID and supported tracks are eligible. A nonempty malformed ID is rejected at selection, staging, retry, and execution. As in Windows, a compilation-tagged Album with a valid Release ID remains an identified Album; only the missing-ID fallback is track-scoped COMP work. Both **EMBED Batch** and **EMBED All Albums** enforce that rule in the browser and again on the server. COMP Fallback Albums and tracks remain in their track-scoped COMP Report and cannot become Album jobs.

Each queue card shows the staged cover, Artist and Album, completed/total tracks, preferred embedded size, original cover dimensions, state, and errors. **Pause After Album** lets the current Album finish and gates the next Album; **Resume Queue** clears that gate. **Pause ALL Albums** gates new Albums and pauses a running Album after its current track; **Resume All Albums** requeues paused Album work. **Retry** revalidates the staged Album before queuing it. **Remove All** is rejected while an Album is running or waiting.

PostgreSQL keeps queue order, progress, and state. The persistent cache keeps separate hashed snapshots of the full staged cover and the exact preferred-size thumbnail. Queue reads issue a new authorized image handle for the current server process instead of persisting a signed preview URL; stored snapshot names and Album paths are never accepted as unrestricted image requests. Therefore a browser refresh, new authenticated session, server restart, container recreation with the same volumes, and incremental or full index refresh retain staged work and its preview. Interrupted running work returns as paused. If an Album was removed, relocated, changed identity, or became COMP during a refresh, the card reports the invalidation and the job cannot start or retry until it is removed and the current Album is staged. Active Album work is retrieved independently of the mixed-job history window, so unrelated COMP, scan, and completed work cannot hide it. Completion is recorded only after every target track's artwork bytes and dimensions are verified. Catalog indexing and scan maintenance remain in status and logs; they are never presented as Album Track Embedding work.

An interactive scan that is waiting for an artwork decision keeps configuration and library paths stable, but it does not reserve the media-write lock. The shared **WRITE Cover / WRITE Artist Art / EMBED Comp** control and the separate **EMBED Batch** staging control therefore remain responsive. Actual file writes are still serialized, and queued execution retains its existing order.

An Album classified as Curated/Fallback by the existing category rules uses the track-scoped COMP workflow; missing MusicBrainz Release ID alone does not define its category. See [Config v5 category roots](config-v5-reference.md) and ART-004. Its Artist Overview and Fallback album cards display the indexed folder `cover.*` when one exists, just like an album identity card. That display cover is never substituted for an individual COMP track's embedded artwork and is not an artwork candidate for that track. Artist selection reads only the indexed COMP card summary; it does not rescan fallback albums or build a full report. The Artist Overview retains that card inventory while you inspect other Albums. **COMP Report** deliberately loads the focused Artist's matching tracks from every COMP album in that Artist's indexed list, then validates recorded thumbnails without allowing stale requests to replace a newer Artist/report selection. Opening an Album from the separate **Fallback** library tab shows every indexed track in that one compilation. Track inventory is the only operational difference: both views use the same MusicBrainz search and percentage results, existing-album matches, candidate review, enhancements, upscale, repair, and one-track embedding workflow. The owner-directed row contract is Blue Pending Artwork, Green authoritative completion at the preferred embedded size, Purple embedding issues (missing/below/above preference), and Dark Grey applicable opposing override. Rows are not ranked and are never Red, Yellow or Orange. A verified artwork write without authoritative completion does not become Green; a temporary read failure is not an invented completion or default error color. See the [COMP row and frame rules](comp-report-policy.md#comp-track-row-and-album-card-states) for the alignment boundary. A temporary validation failure stays separate and is retried when the report is reopened rather than being mislabeled purple.

Selecting a report track loads its current embedded image into **Selected Artwork**. The COMP action row is **Upscale Preview**, **EMBED Comp**, and the disabled album-only **EMBED Batch** control. Current artwork can be enhanced, optionally upscaled, and written with **EMBED Comp** without opening MusicBrainz results. For COMP, Upscale Preview first applies the Windows Ideal policy to the full-resolution working image, reports the actual applied percentage rather than the configured ceiling, then prepares and displays the separate `output.embedded_thumbnail_size` square in memory with cyan **Embedded Thumb Ready** confirmation. No audio is changed by that preview. **EMBED Comp** writes that exact prepared JPEG to only the selected track and reopens it to verify the bytes and dimensions. **LAUNCH COMP** is the optional replacement-artwork route: each track first validates the tagged Artist ID, then the Recording ID and its Artist relationship. Exact Recording releases lead, related-Work recordings are restricted to that validated Artist, and lower-confidence title recovery is constrained by Artist ID. After an explicit release selection, candidate artwork is presented as compact cards with source, original dimensions, and quality/range status. Provider diagnostics remain in a separate expandable area. Advanced IDs edits Recording and Artist IDs only; the selected Release ID is session-scoped and is never assigned to the COMP Fallback Album. An unrelated or stale queued decision cannot replace the selected report track's thumb or retarget its actions. If artwork is written while authoritative IDs remain unresolved, the verified write is reported without authoritative completion; a pending track stays Blue. Report selection or reload must not revert Green/Purple to Blue. COMP tracks are never added to Album Track Embedding; the selected track uses EMBED Comp. Completion refreshes the same COMP Report. **CLOSE REPORT** returns to Artist Overview, and **REPAIR COMP** preserves original embedded images in the cache. Read mode disables COMP launch and write actions.

A verified COMP-track write publishes track-scoped writer provenance, not
ordinary Album-write ownership. The applicable opposing track presentation
remains selectable and writable; Selected Artwork identifies the opposing
writer in red. SWAP/SAVE changes presentation for the exact verified track
event and revision without changing the original writer or artwork. A later
verified local track write supersedes the earlier transfer.

A COMP Album card must retain applicable opposing override presentation and
independent completion evidence. When all applicable tracks qualify and no
remaining opposing override prevents it, the configured Green frame may apply.
The Album's stored category, folder cover identity and other applicable dots
remain independent. An applicable opposing COMP card uses the OVERRIDE banner
and Dark Grey frame; this does not manufacture a whole-Album write. The approved rules are in the [Policy Register](POLICY-REGISTER.md#album-overrides-and-comp-presentation-transfers);
Windows/WebGUI scoped card projection and installed persistence remain
conformance checks, not guaranteed outcomes.

**Play Animated cover.webp Preview** is off by default. Off shows the first still frame in the browser while retaining the original source bytes. On plays an animated WebP in Selected Artwork. Writing an unedited WebP preserves its animation and `.webp` extension; staged Album artwork also retains the `.webp` extension. Audio embedding remains a static square thumbnail at the configured preference size.

With **Preserve File** disabled, a verified WRITE Cover owns one canonical
static JPG/JPEG/PNG per configured Album cover basename, removing superseded
static variants only within that Album. Existing `cover.webp` source artwork
is preserved independently, so one WebP plus one static presentation is valid.
An explicit WebP WRITE may install a new source WebP only when one does not
already exist, alongside its JPEG still. An existing `cover.webp` is immutable:
selecting the identical local source creates or updates only `cover.jpg`,
and attempting to replace the source with different WebP bytes is rejected.
Discovering or previewing a WebP alone does not create an Album still.
Existing Preserve File
numbering remains available when that setting is enabled. Failed replacement
attempts restore the previous files. Cross-client write revisions invalidate
stale card image handles and resolve a readable artwork path for the affected
Album; where no supported readable cover exists, the card uses the music-note
fallback rather than a blank thumbnail. COMP track-art authority is unchanged.

Normal and COMP embedding write exact square JPEG thumbnails at `output.embedded_thumbnail_size` (default 1200). Audio container metadata and non-front artwork are preserved. Failed writes are reported; queued jobs do not report success merely because they were staged.

## Browsing and display

The workspace fills the browser width, including ultrawide monitors such as 3440×1440. **Full Screen** in the header uses the browser's page-fullscreen API; browsers without that API can use **Add to Home Screen** instead. Resize panels with the pane splitters; the Media Library width, Selected Artwork width, and Candidate Artwork height are saved in the current browser profile and restored after authentication on later visits. Restored dimensions are clamped to the current viewport, and clearing site data or using a private profile resets them. The main workspace stays aligned with the full-width header. On desktop, overview buttons follow the bottom of the resized pane while its content scrolls above them. Artist, album, and fallback views retain their separate scroll positions when you return.

Artists, Albums, and Fallback remember separate scroll positions during the browser session. Returning to the same artist or album restores the overview position; expanded album grids retain expansion and scroll. Biographies collapse to five lines, with same-size themed more/less text at the end of the final visible line. Dark, Chalk, and Light persist in the browser. Browser extensions that force colors can override the selected theme.

Media Filter retains the existing selected-item counter behavior. Status toggles narrow the list; this change does not introduce album-total status counters. Candidate Filter controls result visibility. Locked filters remain in place across selections.

Navidrome supplies biography, similar artists, and top songs when available. If Navidrome has no matching Artist or biography, WebGUI confirms MusicBrainz identity and obtains biography text from Last.fm; that fallback profile is retained in PostgreSQL. Indexed songs are identified separately from ranked metadata. Artwork counts refer to actual embedded track images, not folder sidecars.

Artist overview cards include owned Albums plus exact indexed Featured credits. Historical numbered filenames such as `1-02 - Artist A & Artist B - Title` can supply an exact multi-Artist credit when the track Artist tag contains only the Album Artist. Selected Artist COMP Album cards lazily load the fallback folder's `cover.*`; embedded track artwork remains exclusive to the track-scoped COMP Report and is never substituted as an Album-card thumbnail.

Album cards use the shared Windows/WebGUI presentation order: owned Artist
Albums, Featured appearances, Soundtracks, Various Artists, then COMP
fallbacks. Cards are newest-to-oldest inside each category. Processing and
cross-client override state never change a card's sort group.

## Data, recovery, and deployment

PostgreSQL is the live WebGUI catalog, job, Audit, and runtime store. Windows
and WebGUI never open the same live database. An explicitly selected,
read-only Windows SQLite snapshot is authoritative for the catalog, identity,
metadata, and processing fields shared by both schemas only after deterministic
identity/path comparison and explicit **Apply Safe Differences**. PostgreSQL-
only job, Audit, validation, and browser fields are preserved. Ambiguous or
unmapped entities remain visible conflicts, target-only rows are not deleted,
and reconciliation is deferred while Album work is active. The optional
cross-client artwork coordination row records only the last verified writer;
it is not a lock, approval gate, catalog status or media synchronization.

**Settings → Processing & Logs → Reconciliation Conflicts** provides a read-only, filterable view of the latest or selected reconciliation run. Entries are grouped by root Artist and can be filtered by entity, root cause, Album class, path, MBID, or text. Each entry compares the Windows SNAP value with PostgreSQL. The same report can be downloaded as standalone HTML or JSON; viewing or exporting it never applies a difference.

**Catalog Maintenance → Import an existing SQLite catalog** is an explicit
one-time initialization operation. The path names a snapshot readable by the
server; it is not a client-side file picker or upload. The current importer
opens the source read-only and refuses a destination whose Album table is
populated. It copies recognized tables but does not validate a source schema
version, prove that every destination table is empty, rewrite stored music
paths, or preflight their compatibility with the server library. Use only a
disposable, path-compatible snapshot, or run a fresh WebGUI index. The source
is unchanged.

Back up PostgreSQL using a consistent database dump, plus the config, credential, cache/staged-artwork, and any external artist-art volumes. Track changes require a music-library backup for full recovery. Do not treat a SQLite snapshot or the image cache as a PostgreSQL backup.

**Settings → Backup & Recovery** can download or restore a secret-free current-settings JSON and download the shared settings presentation contract. Catalog Maintenance is grouped directly below Restore so full refresh and one-time SQLite import remain deliberate recovery-adjacent actions. Safe JSON includes the WebGUI palette and enhancement presets but excludes provider secrets and PostgreSQL contents. Sample cover writing is disabled by default and requires an explicit persistent directory when enabled. These files help compare deployments and prevent UI/default drift; neither replaces PostgreSQL, credential, cache, Artist Art, or music-library backups. **Processing & Logs** shows a bounded view of PostgreSQL WebGUI audit events; it never returns credential values.

Run one WebGUI application process per catalog. Loopback operation may omit an access token; network binding requires one. Use HTTPS through a reverse proxy for remote access. The service rejects cross-origin writes and requires a session request token for mutations.

The browser tab uses `/favicon.ico`. Help includes **Save SPLINED dashboard icon**, which downloads the separate 1024×1024 PNG at `/assets/splined-dashboard-icon.png` for dashboards and launchers.
