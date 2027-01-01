# SPLINED WebGUI

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

### Find artwork in 4.0.6

In Artist Overview, open Artist Albums to work on folder covers or Comp
Report for individual tracks. Fallback opens a compilation report directly.
Use [live Navidrome, iTunes and Last.fm assistance](comp-report-policy.md#webgui-discovery)
with MusicBrainz recovery where needed. The MusicBrainz menu separates MB
INFO, MB Search and MB Advanced. An explicit lookup can target an edition
even when other sources succeeded.

Select a track in All Tracks to inspect or adjust the existing image. Use
Find Artwork for other choices. Changing tracks stops the old individual
search and discards unsaved edits. Use EMBED Comp to save a chosen track
before moving on. The Artist report shares the track editor and footer.
Use Needs Art for unfinished work and Cover Match to inspect embedded
compilation covers. A saved picture and [verified identity](comp-report-policy.md#artwork-completion-and-identity)
answer different questions.

### Catalog and progress

`ART-004`, `UI-001`, `WEB-LIFE-001..009` and `AUDIO-INTEGRITY-001..006`
apply. WebGUI uses its [own PostgreSQL installation](catalog-authority.md).
A connected import builds the directory for browsing. Local Matches
checks live Navidrome songs and local artwork evidence. A connection
failure can interrupt that check. A completed query with zero eligible
pictures can be a valid result. Check the [indexer map](POLICY-INDEX.md#catalog-and-discovery-paths)
before interpreting counts. No Windows database is required.

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `ART-001..004`, `SAFE-001`, `UI-001`, `LIFE-001..009`, `WEB-LIFE-001..009`, `VISUAL-001..004`, `STATE-POLICY-001..004`, `ALB-COLOR-001..006`, and `AUDIO-INTEGRITY-001..006`; [Media Classification Settings](../schema/media-classification-settings.json), [media-state](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), [lifecycle](../schema/lifecycle-policy.json), and [Config v5 settings](../schema/settings-ui.json).

This is the user guide for the Python/browser implementation. WebGUI handles
providers, image processing, library files, and artwork-only media writes; PostgreSQL stores
its catalog, completion ledger, audit events, administrator account, and
persistent work queue. Windows is a separate native Rust/Slint application with
its own SQLite catalog. Coordinated installations can use the same PostgreSQL
service for shared settings and artwork coordination.

Use the [Docker deployment guide](webgui-docker-deployment.md) for containers,
networking, volumes, PostgreSQL, and backup. This page starts after the services
are running.

## First run

1. Open `http://127.0.0.1:8080` on the server or its configured address.
2. Create the single WebGUI administrator with a username, password,
   confirmation, and the deployment's `SPLINED_WEB_TOKEN`.
3. In **Set Up WebGUI**, choose the server-visible Music Library. In a v2
   deployment, review the paths derived from the server's Storage Root.
4. Review output and provider settings, save, and choose **Full Refresh Library
   Index** for the first publication.
5. Begin in `read` mode. Change **mode** to `write` only after the reported
   decisions and backup plan are satisfactory.

The deployment token authorizes first enrollment and password recovery but is
never stored in PostgreSQL. Later visits use the saved username and password.
After an account exists, **Forgot password?** validates the unchanged token,
replaces only the password hash, and invalidates active browser sessions. It
does not change PostgreSQL credentials, catalog rows, or artwork records.

All WebGUI paths are server or container paths. **Browse** opens server-visible
Music Library and Scan Folder choices. With Storage v2, the read-only
**V/A / OST Artist Images Directory** displays `_shared/art/artist_art`
under the resolved root and **Sample Images Directory** displays
`_cache/samples`. Credentials and logs show their resolved paths in their
respective Settings sections. Existing non-v2 deployments retain their
configured paths and legacy fallback behavior.

### Index maintenance

Ten seconds after the workspace loads, WebGUI starts a background library check.
It checks again hourly. **Apply Library Changes** shows the outstanding count
and starts one incremental operation for additions, moves, changes and
removals. WebGUI indexes new Albums from the mounted music library and
queries the shared SQLite catalog in a read-only transaction for protected
Windows records. It can apply those changes while Windows is closed.
Existing verified SQLite publications supply evidence when the live catalog
is outside WebGUI's mounts. Previously synchronized
fields retain Windows authority. The completion dialog reports local indexing
and separately shows completed, partial, pending or failed reconciliation.
The catalog and visible counts refresh after successful reconciliation.
Subsequent checks retry eligible unresolved records quietly as evidence
becomes available.
Reserve **Full Refresh Library Index** for full catalog revalidation.

The standard Compose mappings expose the snapshot directory. If the live
catalog is outside the container's mounts, add the following read-only bind
to the existing WebGUI service. Mount the directory so SQLite can see its
rollback journal. The shared catalog must use SQLite DELETE journaling on
storage with reliable cross-client file locking.

```yaml
- ${DOWNLOADSDIR}/0_backups/splined/v2_common/_db/sqlite:/splined/v2_common/_db/sqlite:ro
```

Use **Settings → Library & Files → Catalog Maintenance → Check Library Changes**
to check on demand. Automatic retirement requires the same authoritative Album
key and mapped path. A replacement Album at a reused folder goes to review
when the evidence is ambiguous. The operation protects manual categorization
and retains retirement and processing history. After an unresolved removal,
**Review Unresolved Removals** in the result or Catalog Maintenance offers **Remove**, **Cancel** and **Save for
Later**. Remove revalidates the record and archives it in the WebGUI catalog.
SQLite and music files stay in place. Cancel preserves the notice. Save for
Later quiets that removal and keeps it in **Saved Library Reviews** across
restarts. Later checks retry saved items and clear resolved reviews. A
storage or connection failure alone supplies no removal authority.
[Catalog authority](catalog-authority.md)

### Settings map

**Settings HELP** opens the authoritative
[Config v5 reference](config-v5-reference.md). **Advanced ON/OFF · All
Sections** is one workspace-wide state. **Full Screen** and **Exit Full
Screen** in the Settings header resize its dialog. The workspace header has
its own control for the browser's full-screen mode.

- **Library & Files** owns the Music Library, optional Scan Folder, indexing
  options, Catalog Maintenance and the storage summary. A blank Scan Folder
  uses Music Library. PostgreSQL catalog reset tools require Advanced.
- **Media Classification** appears above Artwork Sources and owns configurable status
  colors, enabled rows, ranks, Disable Color, Reset, mixed frames, blinking
  dots, WebP options, banners, sharing, the existing OLED Chroma Wheel, and the
  live Album Status Key. The fixed Status DOT list puts the single Dark Grey
  OVERRIDE DOT at position 2 when sharing is on. Dark Grey is its single-swatch baseline. With sharing off, the nine
  visible rows are numbered consecutively.
- **Artwork Sources** owns provider order and source-policy controls.
- **Artwork Enhancement** contains Enhancement Defaults and Filter Customization.
  Select Default or Custom A–D, edit the name and
  sliders, and choose **Apply** to save and activate the preset. The Tint
  slider includes a color picker. **Reset Custom Sliders** zeros the selected
  Custom slot. The purple **↺** next to Default here and in **Artists Art
  Enhancements** restores the initial Default values.
- **Artwork Embedding** contains Image Directories and File Features, including
  samples, fixed filename stems and formats, preservation, animated WebP
  preview, square artwork, and the embedded thumbnail preference. Resolution
  Range controls candidate sizes and bounded enlargement below File Features.
- **Connections** shows **Credentials Path** and edits or tests the supported
  files under **Source Provider Credentials**. Saved secrets
  are masked, separate from Config v5, and blank secret fields retain their
  existing values. With Advanced enabled, the same section exposes
  the shared [Artist & Album state policy](media-state-classification-policy.md)
  and [Artist COMP report policy](comp-report-policy.md) above Optional
  AISPLINED Provider; validation and save update their revisioned PostgreSQL
  authorities without rebuilding WebGUI.
- **Settings Files (.SPL)** imports and exports portable Config v5 preferences
  and creates WebGUI Full Settings backups with optional encryption.
- Under **Library & Files**, **Catalog Maintenance** contains refresh, snapshot
  import, and Advanced reconciliation and appears above **SPLINED File Storage**.
- **Processing & Logs** owns mode, history, diagnostic level, retention,
  **Status Bar** controls and the read-only **Logging Path**.

Container deployments normally supply PostgreSQL credentials through the
environment, making the Advanced connection field server-managed. Diagnostic
level `none` suppresses runtime/access logs after restart without deleting the
bounded PostgreSQL event history.

## Artwork workflow

1. Select an Artist or Album. **LAUNCH** on an explicit Artist selection opens
   review of the selected eligible identified Albums. Let the Overview load
   and check the selection before launching. A single Album's **LAUNCH**
   searches that Album's sources. **MusicBrainz** opens direct release review
   independently of the Artist batch. **Artist Art** opens portrait and
   banner search. Unidentified fallback work uses its own COMP controls.
2. Choose a candidate or **Upload Art**. In Enhancements, use Filters, Fitment, and Detailed to prepare the image. Wheel to zoom and drag to position artist artwork. Proposed component radios choose what is previewed and written. Both radios allow writing the portrait and banner together; Themed Packaging applies shared adjustments.

Saved Artist Art is reloaded immediately after **WRITE Artist Art**. Browser image handles include the saved file version, so the Artist Overview portrait and banner cannot reuse stale pixels after an overwrite. An existing current package can be filtered, fitted, upscaled, and written directly without starting another search. **LAUNCH** explicitly searches the configured artist-image-capable sources: Local Files, Fanart.tv, Navidrome, Deezer, Last.fm, and Discogs. Album-only sources are not advertised as artist-image searches.

Artist Overview cards are grouped as Artist releases, Featured appearances,
Soundtracks, Various Artists releases, and COMP fallback albums. Each group is
ordered from newest to oldest. Both clients use the saved static folder cover for a
Fallback Album thumbnail when one is available.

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

Album status dots and frames follow the same functional meanings and current
Config v5 Media Classification Settings as Windows. PostgreSQL cover and
embedded-track evidence drives the state; colors never do. A completed
embedding job refreshes visible cards without requiring reselection. A grey
**EMBED Batch** button means the Album is already staged; it remains clickable
and the queue prevents a duplicate job.

When sharing is enabled and Windows completed the most recent verified artwork
write for an Album, WebGUI renders only that Album through the configured
OVERRIDE presentation and shows **Windows override** in Selected Artwork. The
status dots, text, status calculations, candidates, and previews remain
unchanged. Sharing alone does not create an override; sharing OFF hides its
presentation without changing the coordination row.
The independent red **Overridden** count reports these cards. A later successful
WebGUI WRITE or EMBED returns the WebGUI card to its normal presentation and
transfers the same indicator to Windows. Preview, selection, refresh, restart,
failed work and cancelled work never claim ownership or clear the indicator.

The Media Library Artist status uses the same owned/identified Album boundary as its Album count. A missing-ID COMP fallback remains track-scoped and cannot make a credited Artist partial/error; its progress stays on the COMP card and report. Compilation-tagged Albums with a valid MusicBrainz Release ID remain identified Albums and continue to count normally.
3. **WRITE Cover** saves the prepared cover. **WRITE Artist Art** saves the chosen components. Read mode disables these music writes. **Upscale Preview** uses conventional Lanczos enlargement toward Ideal, capped by **Max Upscale Percent**; it is not an AI reconstruction. **Upscale Below Ideal** is on by default; turn it off to preserve actual source resolution. Writing remains explicit.
4. **EMBED Batch** saves the prepared album cover and stages a verified snapshot for track embedding. It stays on the Artist/Album artwork workspace, turns the **Album Track Embedding** indicator muted purple while unfinished work exists, and clears the prior Album's candidates, Selected Artwork, Upscale Preview and comparison state to prepare for the next Album. Previously staged snapshots remain queued.
5. Open Album Track Embedding and choose **Start All Staged Albums**. This is an album-only queue: only indexed Artist Albums with a syntactically valid MusicBrainz Release ID and supported tracks are eligible. A nonempty malformed ID is rejected at selection, staging, retry, and execution. As in Windows, a compilation-tagged Album with a valid Release ID remains an identified Album; only the missing-ID fallback is track-scoped COMP work. Both **EMBED Batch** and **EMBED All Albums** enforce that rule in the browser and again on the server. COMP Fallback Albums and tracks remain in their track-scoped COMP Report and cannot become Album jobs.

Each queue card shows the staged cover, Artist and Album, completed/total tracks, preferred embedded size, original cover dimensions, state, and errors. **Pause After Album** lets the current Album finish and gates the next Album; **Resume Queue** clears that gate. **Pause ALL Albums** gates new Albums and pauses a running Album after its current track; **Resume All Albums** requeues paused Album work. **Retry** revalidates the staged Album before queuing it. **Remove All** is rejected while an Album is running or waiting.

PostgreSQL retains queue order, progress, persisted errors and terminal
outcome. The persistent cache holds separately hashed full-cover and
preferred-size snapshots. Routine queue status uses authorized preview
references without reading and hashing both snapshots on every poll.

Choose **Review** on one Album job for fresh, separate preview and prepared
artwork checks. Use **Refresh diagnostics** to repeat them. The dialog
identifies unverified or superseded evidence separately from a diagnostic
error and from a recorded job failure. A missing preview can coexist with an
eligible prepared thumbnail. Start, individual Retry or Resume, and the
worker use fresh validation before writes. **Resume All Albums** returns
paused work to the queue and the worker checks it again. An invalid prepared
image, changed identity or path, newly COMP Album, or unavailable Tracks
prevents embedding.

Browser reload and a restarted service with the same PostgreSQL and persistent
cache can restore staged work. Interrupted running Album jobs return paused.
Active Album work stays visible independently of mixed-job history. Completion
requires verified Track artwork readback. Worker terminal transitions and their
audit entries commit together. **STOP PROCESS** cancels the active Album
review or COMP operation. Embedding Center has its own Album queue controls
for Pause, Resume, Retry and Remove. Previously verified work remains recorded.

An interactive scan that is waiting for an artwork decision keeps configuration and library paths stable, but it does not reserve the media-write lock. The shared **WRITE Cover / WRITE Artist Art / EMBED Comp** control and the separate **EMBED Batch** staging control therefore remain responsive. Actual file writes are still serialized, and queued execution retains its existing order.

**Fallback** lists **Miscellaneous Curated** first when the group contains
albums. Fallback and V/A OST sort file-list names numerically where titles
contain numbers. Select a Fallback Album to open its COMP Report for the full
Album. The **+ / −** control beside **Move Album** expands or collapses its
track list. Select the needs-artwork count to show only Tracks with that condition.
Select **Show all tracks** to restore the full report. A released **V/A OST**
Album opens the standard Album Overview. **EMBED Album** at the bottom
stages the saved folder cover. **EMBED Batch** in Selected Artwork stages
the artwork prepared there.

In Artist Overview, **COMP Report** groups only that Artist's matching tracks
from Fallback Albums. Artist selection loads the indexed COMP card summaries
first. The report validates recorded thumbnails within its selected scope.
Both report views use the same track review, enhancement, repair, and
single-track embedding controls.

The Fallback Album thumbnail shows the saved static folder cover. Turn on
existing artwork preview in COMP Report to see the selected track's embedded
art in **Selected Artwork**. The Fallback file-list name and report use
verified track evidence. When artwork state is shared, background refresh
checks affected Fallback Albums and updates the file list without a selection.
**DEFAULT COMP: No Embedded Art / Unprocessed** can color a Fallback album
name when one or more tracks need artwork. Its baseline is Vivid Magenta.
The corresponding COMP track-row rule has its own Cyan baseline. Folder
artwork is independent of both rules.
The saved Media Classification settings supply the
colors. Reopen the report to retry a temporary validation failure.

The COMP action row is **Upscale Preview**, **EMBED Comp**, and the disabled album-only **EMBED Batch** control. Current artwork can be enhanced, optionally upscaled, and written with **EMBED Comp** without opening MusicBrainz results. For COMP, Upscale Preview first applies the Windows Ideal policy to the full-resolution working image, reports the actual applied percentage rather than the configured ceiling, then prepares and displays the separate `output.embedded_thumbnail_size` square in memory with cyan **Embedded Thumb Ready** confirmation. No audio is changed by that preview. **EMBED Comp** writes that exact prepared JPEG to only the selected track and reopens it to verify the bytes and dimensions. **LAUNCH COMP** is the optional replacement-artwork route: each track first validates the tagged Artist ID, then the Recording ID and its Artist relationship. Exact Recording releases lead, related-Work recordings are restricted to that validated Artist, and lower-confidence title recovery is constrained by Artist ID. After an explicit release selection, candidate artwork is presented as compact cards with source, original dimensions, and quality/range status. Provider diagnostics remain in a separate expandable area. Advanced IDs edits Recording and Artist IDs only; the selected Release ID is session-scoped and is never assigned to the COMP Fallback Album. An unrelated or stale queued decision cannot replace the selected report track's thumb or retarget its actions. If artwork is written while authoritative IDs remain unresolved, the verified write is reported but no completion ledger is created and the track remains in the applicable pending functional state. Completion refreshes the same COMP Report. **CLOSE REPORT** returns to Artist Overview, and **REPAIR COMP** preserves original embedded images in the cache. Read mode disables COMP launch and write actions.

A verified COMP-track write publishes track-scoped writer authority.
With **Share Media Classification Settings** enabled, the opposing client can
show the configured **OVERRIDE** status for that track. Once all applicable
tracks are verified complete, opposing ownership can also qualify the
Fallback Album name, frame, and banner for **OVERRIDE**. The client that
performed the write can show its own Complete status. A later verified local
track write can restore local ownership.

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

Use **SWAP COMP** to preview a presentation transfer for selected Tracks
with eligible opposing evidence. **SAVE COMP** commits the decision
against the current verified write and revision. The original writer,
artwork digest and media remain intact. See the [COMP policy guide](comp-report-policy.md).

## Artist Overview and UNKNOWN biography

Artist Overview uses indexed owned Albums, local aliases and credited
appearances. The visible grouping retains distinct Album and Track identities.
Saved portraits and banners are separate Artist Art components and can be
written individually or together.

In **Artist Art Enhancements**, **UNKNOWN** stages the bundled portrait and
banner for preview and optional **WRITE Artist Art**. If biography text is
missing, it saves a generated biography using verified Album and credit
evidence. When an existing biography is present, **REVIEW BIOGRAPHY** keeps
it and returns to the Overview while preserving the staged art.
**REPLACE BIOGRAPHY** saves the generated text and keeps the original.
**Cancel** dismisses the prompt without replacing the text.
The generated **here** link opens the related Artist within WebGUI when
a relationship is resolved. Windows presents the related name in its text.

**Refresh Artist Info** is the explicit restoration action. It restores the
preserved biography or accepts a valid provider biography. If neither is
available, the generated text remains. Passive metadata loading preserves the
active UNKNOWN decision. An older fetch cannot overwrite a newer explicit
decision, and the action leaves saved Artist Art alone. Coordinated Windows
and WebGUI can share the biography through authorized PostgreSQL access.
See [catalog authority](catalog-authority.md).

## Browsing and display

The workspace fills the browser width, including ultrawide monitors such as 3440×1440. **Full Screen** in the header uses the browser's page-fullscreen API; browsers without that API can use **Add to Home Screen** instead. Resize panels with the pane splitters; the Media Library width, Selected Artwork width, and Candidate Artwork height are saved in the current browser profile and restored after authentication on later visits. Restored dimensions are clamped to the current viewport, and clearing site data or using a private profile resets them. The main workspace stays aligned with the full-width header. On desktop, overview buttons follow the bottom of the resized pane while its content scrolls above them. Artist, album, and fallback views retain their separate scroll positions when you return.

Artists, Albums, and Fallback remember separate scroll positions during the browser session. Returning to the same artist or album restores the overview position; expanded album grids retain expansion and scroll. Biographies collapse to five lines, with same-size themed more/less text at the end of the final visible line. Dark, Chalk, and Light persist in the browser. Browser extensions that force colors can override the selected theme.

Media Filter retains the existing selected-item counter behavior. Status toggles narrow the list; this change does not introduce album-total status counters. Candidate Filter controls result visibility. Locked filters remain in place across selections.

Navidrome supplies biography, similar artists, and top songs when available. If Navidrome has no matching Artist or biography, WebGUI confirms MusicBrainz identity and obtains biography text from Last.fm; that fallback profile is retained in PostgreSQL. Indexed songs are identified separately from ranked metadata. Artwork counts refer to actual embedded track images, not folder sidecars.

Artist overview cards include owned Albums plus exact indexed Featured
credits. Historical numbered filenames such as `1-02 - Artist A & Artist B - Title`
can supply an exact multi-Artist credit when the track Artist tag contains
only the Album Artist.

Album cards use the shared Windows/WebGUI presentation order: owned Artist
Albums, Featured appearances, Soundtracks, Various Artists, then COMP
fallbacks. Cards are newest-to-oldest inside each category. Processing and
cross-client override state never change a card's sort group.

## Data, recovery, and deployment

PostgreSQL is the live WebGUI catalog, job, Audit, and runtime store. Windows
keeps its catalog in SQLite and can use the same PostgreSQL service for
artwork coordination. An explicitly selected, read-only Windows SQLite
snapshot from SQLite schema v2 or v3 is authoritative for the catalog, identity,
metadata, and processing fields shared by both schemas only after deterministic
identity/path comparison and explicit **Apply Safe Differences**. PostgreSQL-
only job, Audit, validation, and browser fields are preserved. Ambiguous or
unmapped entities remain visible conflicts. Ordinary comparison and apply keep
target-only rows and defer while Album work is active.
Build stamps, observation timestamps, and equivalent JSON formatting are
reported as informational when they are the only differences. The optional
cross-client artwork coordination row records only the last verified writer;
it is not a lock, approval gate, catalog status or media synchronization.

**Settings → Processing & Logs → Reconciliation Conflicts** provides a read-only, filterable view of the latest or selected reconciliation run. Entries are grouped by root Artist and can be filtered by entity, root cause, Album class, path, MBID, or text. Each entry compares the Windows SNAP value with PostgreSQL. The same report can be downloaded as standalone HTML or JSON; viewing or exporting it never applies a difference.

In Advanced **SQLite Reconciliation**, choose a fresh Windows SNAP and select
**Preview PostgreSQL-Only Records**. Review the verified, protected, and
unresolved entries, including any dependent Tracks shown with an Album. Select
**Purge Verified Records** and confirm the preview count. SPLINED revalidates
the snapshot, mounted paths, dependencies, and catalog revisions before it
archives and retires the verified entries. A changed preview requires another
review. The operation affects PostgreSQL and preserves SQLite, physical media,
and protected WebGUI records. See [catalog retirement requirements](https://github.com/scottia/S-P-L-I-N-E-D/blob/bf4e5807dbdd44cda5f79a5b200d4c2684561bc1/docs/catalog-authority.md#sqlite-snap-comparison-and-postgresql-retirement).

**Library & Files → Catalog Maintenance → Import an existing SQLite catalog**
seeds an empty PostgreSQL catalog from a SQLite v2 or v3 snapshot. Enter the
file path visible to the WebGUI server. Import reads the recorded Windows
library root and maps it to the configured WebGUI music root. A legacy export
without a recorded root must already use WebGUI-visible media paths.
Import reads the source without modifying it, preserves ordered Track Artist
credits, and applies safe changes atomically. Open **Reconciliation Conflicts**
to review ambiguous records. Use **SQLite Reconciliation** for an existing
PostgreSQL catalog.

Back up PostgreSQL using a consistent database dump, plus the config, credential, cache/staged-artwork, and any external artist-art volumes. Track changes require a music-library backup for full recovery. Do not treat a SQLite snapshot or the image cache as a PostgreSQL backup.

**Settings → Settings Files (.SPL) → Portable Settings (.SPL)** transfers compatible Config v5 and
interface preferences. Provider secrets, PostgreSQL contents, connection
details, and storage paths stay local. On a fresh installation, **Set Up
WebGUI** accepts this file optionally and **Save Setup** writes the local
`_config/webgui/config.toml`. Use **Settings → Library & Files → Catalog Maintenance** for a
full refresh or a deliberate SQLite snapshot import. **Processing & Logs**
shows a bounded view of PostgreSQL WebGUI audit events.

**Back Up Settings (.SPL)** creates one archive with `config.toml`, saved
WebGUI credentials, current browser appearance and pane sizes, active PostgreSQL
Media State and COMP policies, active shared Media Classification preferences
when present, and applicable JSON contracts. WebGUI saves it in
`_backups/config/webgui` and downloads the same file. **Add a password (optional)**
encrypts the archive. An unencrypted backup can be opened by anyone with file
access, including its saved credentials.

Use **Enter the (optional) backup password** for encrypted files.
**Reset forgotten backup password** identifies the selected backup and asks for
confirmation before deletion. For a local downloaded file, a browser directory
picker and permission to remove the matching file are required. **Cancel**
keeps the backup. In an existing workspace, optionally select **Create a new
backup after reset** and enter a new password to encrypt the replacement. The
replacement uses current settings.

Use **Restore Full Settings (.SPL)** in **Settings Files** or, when the
deployment PostgreSQL connection is ready, in **Set Up WebGUI**. Restore
uses the receiving deployment's storage root, PostgreSQL connection, and
administrator account. Saved policy values publish as new validated revisions
in that database. Contract copies are reference material. PostgreSQL catalog,
jobs, administrator accounts, and music have their own recovery procedures.

Run one WebGUI application process per catalog. Loopback operation may omit an access token; network binding requires one. Use HTTPS through a reverse proxy for remote access. The service rejects cross-origin writes and requires a session request token for mutations.

The header **Help** opens this guide on the published `main` branch. The
deployed server also serves a short guide at `/guide`, with a return link
and the dashboard icon at `/assets/splined-dashboard-icon.png`. The browser
tab uses `/favicon.ico`.
