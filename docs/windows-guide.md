# Windows application guide

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## SPLINED 4.0.6

Use [v4 storage](storage-architecture-v4.md) and the
[private Windows index](splined-media-database.md). Under `ART-004`,
`LIFE-007..009` and `AUDIO-INTEGRITY-001..006`, review local artwork
and the selected track before committing a [COMP write](comp-report-policy.md).
Keep queue decisions tied to the current selection. WebGUI browser
controls and provider ordering do not establish Windows UI parity.
Windows requires no PostgreSQL connection or peer coordination.

## V3 reference

> **Historical record.** All remaining sections on this page apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [Media Classification Settings](../schema/media-classification-settings.json), [media-state](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), [lifecycle](../schema/lifecycle-policy.json), `ART-001..004`, `SAFE-001`, `UI-001`, `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `VISUAL-001..004`, `STATE-POLICY-001..004`, `LIFE-001..009`, and `AUDIO-INTEGRITY-001..006`.

SPLINED for Windows is one native Rust/Slint application. This guide covers
installation, everyday artwork work, Settings, backup, updates, and support.
It does not apply to the separate browser/PostgreSQL WebGUI.

Maintainer build and packaging instructions belong in the
[Windows source/build guide](windows-build-guide.md). Exact Config v5 fields live
in the [configuration reference](config-v5-reference.md). Dated audits are
retained as historical evidence, not current operating instructions.

## Start here

| I want to… | Go to |
| --- | --- |
| Install SPLINED or complete first setup | [Install and complete setup](#install-and-complete-setup) |
| Find an Artist, Album, or fallback track | [Browse and select music](#browse-and-select-music) |
| Review or save a cover | [Review and save artwork](#review-and-save-artwork) |
| Save an Artist portrait or banner | [Artist Art](#artist-art) |
| Embed thumbnails in tracks | [Embed track artwork](#embed-track-artwork) |
| Repair a compilation track | [COMP and fallback albums](#comp-and-fallback-albums) |
| Configure providers or behavior | [Settings and providers](#settings-and-providers) |
| Back up, restore, or update | [Backup, restore, and updates](#backup-restore-and-updates) |
| Prepare a database schema update | [Database upgrade preparedness](windows-schema-upgrade-preparedness.md) |
| Diagnose a problem | [Diagnostics and troubleshooting](#diagnostics-and-troubleshooting) |

Start with a backed-up library and **READ** mode. Read mode can create normal
application state such as logs, caches, and samples when configured, but it
does not install artwork in the music library. **LIVE WRITE** permits explicit
cover, Artist Art, and audio-tag changes.

## Install and complete setup

Windows has two supported distribution channels:

| Channel | Install/update behavior | Writable application state |
| --- | --- | --- |
| [Microsoft Store](https://apps.microsoft.com/detail/9p8g4gmbbvbs?hl=en-US&gl=US) | Windows installs, updates, and removes the package | Package-family `LocalState\SPLINED\v2_common` by default |
| [Portable ZIP](https://github.com/scottia/S-P-L-I-N-E-D/releases) | Extract to a writable folder; updates are manual | `v2_common` beside `splined.exe` by default |

The Store and Portable channels use the same x64 Rust/Slint application. The
Store installation directory is read-only; Portable keeps its state with the
extracted application.

When an update requires a supported SQLite schema change, SPLINED pauses before
the workspace and presents the source/target versions, catalog counts, backup
location, one-way downgrade warning, and **Back Up & Upgrade** confirmation.
The conversion preserves the published Windows catalog and does not access the
separate PostgreSQL database. See
[Windows SQLite schema upgrade preparedness](windows-schema-upgrade-preparedness.md).

### First setup

1. Start `splined.exe`. An empty configuration opens **Welcome to S.P.L.I.N.E.D.**
2. Use **Storage Root → Browse** to select `v2_common` or its existing
   `_config/windows` folder. If it contains `config.toml`, Setup shows the
   saved Windows paths and SQLite choices. Select **Open Existing
   Configuration** to use the saved settings.
3. For a fresh configuration, use **Music Library → Browse**, and choose
   the applicable scan and category paths. You can optionally use **Load
   into Setup** with a portable `.SPL` preferences file. Portable preferences
   retain the paths and SQLite choice already in Setup. Use **Backup /
   Restore** after Setup for a current Full Settings Backup.
4. Review the derived catalog and storage paths. You can browse to a
   different folder for Artist Images, Logs, or Sample Images. The SQLite
   directory, temporary cache, and credential directory follow the Storage
   Root. Enable **Shared/network SQLite (advanced)** for an intentional
   shared Windows catalog after reviewing the
   [shared-file requirements](splined-media-database.md#before-enabling-shared-mode).
   The Shared option is available before selecting the Music Library.
5. Select **Save & Open Settings**. SPLINED places `config.toml` and `ui.toml`
   in `_config/windows`, validates the library, and reopens the workspace.

### How portable Windows remembers the Storage Root

At launch, SPLINED checks `SPLINED_STORAGE_ROOT` first, then the Storage
Root saved for this Windows user and the folder containing `splined.exe`.
If neither applies, it uses `v2_common` beside the executable. A usable
Config v5 at the resolved root opens the existing workspace.

**Save & Open Settings**, **Open Existing Configuration**, and **Use on
Next Launch** save the selection under
`HKEY_CURRENT_USER\Software\SPLINED\Installations`. **Use on Next Launch**
saves it when SPLINED closes. A saved selection uses one key named for a
hash of the executable folder path. Saving another root from the same
folder replaces that key's `StorageRoot` value. Opening
Setup or browsing without completing one of these actions adds zero
`StorageRoot` values. An environment override applies to that launch
without saving a new selection.

Deleting and recreating an executable folder at the same path leaves its
registry entry available. If the remembered root still contains a usable
config, launching there opens the existing workspace. Moving or extracting
to a never-used path looks up a different key. For a fresh
Setup test, use a never-used folder with no `v2_common` beside the executable
and no `SPLINED_STORAGE_ROOT` override.

To count saved Storage Root selections for your current Windows user, run
this read-only PowerShell command.

```powershell
$installationKeys = 'HKCU:\Software\SPLINED\Installations'
if (Test-Path -LiteralPath $installationKeys) {
    @(Get-ChildItem -LiteralPath $installationKeys |
        Where-Object { $_.GetValueNames() -contains 'StorageRoot' }).Count
} else {
    0
}
```

### Setup path reference

The installation root determines application directories. Setup displays the
derived paths alongside the separately configurable music locations. See
[Storage Architecture v2](storage-architecture-v2.md) for the full hierarchy.

| Setup path | Purpose |
| --- | --- |
| Storage Root | Contains the derived Windows TOMLs under `_config/windows`. Select it in Setup. To switch to an existing workspace, enter or browse to its root in **Settings → Library & Files** and select **Use on Next Launch**. Close and reopen SPLINED to apply it. `SPLINED_STORAGE_ROOT` overrides the saved selection for that launch. |
| Music Library | Collection root and catalog authority. SPLINED reads Album folders below this root. |
| Various Artist | Optional classification root for Various Artists Albums. It does not create Artist identities. |
| Soundtracks | Optional, independent classification root for soundtrack Albums. |
| Curated Compilations | Optional compilation root. It takes priority when nested inside another configured category root. |
| Scan Library | Optional discovery boundary; blank means Music Library. It does not replace the collection authority. |
| SQLite/database directory | Owns `splined.db`. Keep it persistent; use Shared/network mode only for a deliberate multi-client database. |
| V/A / OST Artist Images | Materialized portraits and banners used for credited Artists appearing on categorized Albums. |
| Temporary cache | Disposable downloads, previews, and candidate work. Local storage is fastest. |
| Log directory | Runtime diagnostics and audit output according to the saved log policy. |
| Credential directory | Provider JSON files. Credentials are not stored in Config v5. |
| Sample images directory | Optional Artist/Album sample files used by the Samples source; it is not part of the music catalog. |

Each **Guide ↗** control in Setup opens the matching explanation below.

#### Configuration Path

The Storage Root owns `_config/windows/config.toml` and
`_config/windows/ui.toml`. Setup holds preferences in memory until **Save &
Open Settings** succeeds.

#### Music Library

This is the collection root and Album authority. Choose it before saving
Setup. Classification roots and Scan Library have their own Browse controls.

#### Various Artist category

This optional root places its Albums under **V/A OST → Various Artists**. It
does not manufacture Artist identities. A more specific Curated root nested
inside it takes priority.

#### Soundtracks category

This independent optional root places its Albums under **V/A OST →
Soundtracks**. It may be outside the Various Artist root.

#### Curated Compilations category

This highest-priority category root places Albums in the Curated/Fallback
workflow. Curated Albums remain available as center Artist Overview cards and
in the Artist COMP report when a real library Artist is credited, but they are
never duplicated in the expanded Artist/Album file list. A per-Album category
override takes effect immediately and does not require a rescan.

#### Scan Library

This optional path limits discovery. Blank means the Music Library root. It
does not change Album ownership or category authority.

#### SQLite database directory

This persistent directory owns `splined.db`. A mapped or UNC location requires
the deliberate **Shared/network SQLite** mode and its locking requirements.

#### VA OST Artist Images

This directory holds materialized portraits and banners for real Artists
credited on V/A and soundtrack Albums. It is not another music root.

#### Temporary cache

The `_cache/tmp` workspace holds disposable downloads, previews, and candidates.

#### Log directory

This is the diagnostics root. Every invocation writes an independent file
under `<Log directory>/run/`; files remain until the configured retention
period expires. A Windows or WebGUI client therefore cannot remove another
live client's log when both use the same NAS directory. Logs contain runtime
and audit output at the saved verbosity and no music catalog authority.

#### Credential directory

This directory holds provider JSON files. Provider secrets remain outside
`config.toml` and `ui.toml`.

#### Sample images directory

This optional directory supplies Artist and Album examples to the Samples
source. It is never indexed as part of the Music Library.

After Setup, an optional Settings Archive uses `_backups/config/windows`.
The manual archive and database restore workflows still let you select a
source file.

### Where Windows keeps state

The Windows catalog uses `_db/sqlite/splined.db`. The Embedding Center
queue is under `_shared/embedding_queue/sqlite`. The credentials directory
is `_credentials/windows`, and disposable artwork uses `_cache/tmp`.
Relative media paths still use the portable or packaged state directory.
Existing application data is placed in the new directories by the owner.

### Move or restore existing settings

In Setup, **Load into Setup** reads an optional portable `.SPL` exported from
Windows or WebGUI. Select the Music Library and Storage Root on this PC.
**Save & Open Settings** creates the local `config.toml` and `ui.toml`.
Setup can also read existing Windows Settings backups with their original
passwords if required.

Double-clicking an unprotected associated `.spl` archive imports its Config
v5 settings before startup. A protected archive, or one that cannot be imported
directly, opens Backup / Restore with the file selected so its password and
categories can be reviewed. An archive using shared SQLite may offer to enable
the optional Windows `.client-lock`; choose it only when every client can
acquire that lock.

## Browse and select music

The left Media Library is a projection of the resident SQLite catalog:

| View | What it shows |
| --- | --- |
| **Artists** | Artists and their non-Curated Album file list; activating an Artist opens its complete overview and appearances |
| **V/A OST** | Albums classified by the configured Various Artist and Soundtracks roots or per-Album override |
| **Fallback** | Miscellaneous Curated and Curated Compilations, with their indexed tracks |

A saved per-Album category takes priority over configured roots. Assign
**Miscellaneous Curated** from **Move Album** to put an Album in the first
Fallback group. Both clients use the same numeric-aware Album title ordering in
**V/A OST** and **Fallback**.

### Artist Overview and credits

The Overview groups locally evidenced Artist aliases into one visible Artist
row and can show owned Albums, credited appearances and matching COMP Tracks.
An appearance retains its original Album and Track identities. Saved Artist
Art and provider details can enrich that overview. Both clients reuse the
[shared materialized Overview Card](storage-architecture-v2.md#shared-artist-overview-profiles)
and resolve current membership, completion and classifications from their
native catalogs. For startup and Artist selection timings, see the
[installed and fixture evidence](SCHEMA-VALIDATION.md#storage-v2-and-materialized-artist-overview).
[Catalog ownership and identity](catalog-authority.md)

### Select work

- Click an Album for an exclusive selection.
- Use the Artist view to select that Artist's eligible regular, featured,
  soundtrack, and Various Artists appearances.
- Use **All**, **Filtered**, and **None** for deliberate bulk selection.
- Bypassed Albums need an explicit one-run override.
- Active timeouts remain protected.
- Albums with verified applicable completion are skipped by an Artist-wide launch unless you select an
  Album explicitly.

Artist names use the same stable literal ordering as the browser: a visible
symbol prefix is significant, so `*NSYNC` sorts before alphabetic Artists
instead of under `N`. The count above the list reports the rows visible after
the current filters. Expanded Artist rows show each Album's indexed track
count.

The **Albums** tab searches Album and Artist text across the full catalog, not
only the previously selected Artist. Activating any part of an Album row opens
that one Album in the overview. The selected key remains available to the
processing model, but Album rows deliberately have no persistent selection
background or border; the status orbit and row text retain their independent
meanings.

Text and status filters change visibility only. They do not alter database
identity, history, bypass, timeout, provider policy, or queued work. Locked
Media and Candidate Filter choices persist in interface state; unlocked choices
retain their normal fresh-run behavior.

In the **Artists** file-list, the status chips filter Artist rows by their
displayed classification. Expanding a visible Artist shows its Albums.
**Album Search** filters matching Album rows.

### Refresh the catalog

The Home notice can apply added, changed, and removed library entries
incrementally. **Settings → Library & Files → Refresh DB** performs a deliberate
complete SQLite index rebuild. Neither action writes music artwork or inspects
every embedded image. Close other native clients before refreshing a shared
SQLite database.

Warm startup and ordinary browsing use the resident database rather than
rescanning the filesystem on every click. Use an explicit refresh after an
external tagger or filesystem operation changes the library.

### Read the visual status

Open the circled **?** beside Albums for the complete in-app key. The practical
summary is:

- Album names, frames, dots, and COMP track rows present indexed/verified
  functional evidence through the current Config v5 Media Classification
  colors, enabled rows, and ranks. Colors never establish the evidence.
- Album dots are non-rankable; all enabled applicable dots remain visible.
  Configured mixed pairs blink. Frames use their independent ranked Settings
  and may use configured mixed colors.
- **ARTIST**, **FEATURED ON**, **SOUNDTRACK**, **VARIOUS**, and **COMPILED**
  banners describe Album relationships and are non-rankable.
- With sharing enabled, verified opposing-writer evidence may add the
  configured **OVERRIDE** presentation. Sharing alone never creates an
  override. Sharing OFF hides OVERRIDE controls, banners, classifications, and
  Album Status Key entries without modifying the coordination row.
- OVERRIDE is edited in **Settings → Media Classification**. Baseline Reset
  restores its owner baseline; changing presentation never changes Album
  category, SWAP/SAVE COMP data, or artwork-processing history.
- Album cards are grouped **ARTIST**, **FEATURING**, **SOUNDTRACK**,
  **VARIOUS**, then **COMPILED**. Each group is newest-to-oldest; processing and
  override state do not change this order.
- Fallback Album names and COMP track rows use the current Settings and
  verified track evidence. The configured **OVERRIDE** name takes precedence
  when the Album qualifies as complete and opposing ownership is verified.
  Folder cover and WebP conditions apply to ordinary Albums.
- Selecting an Artist paints ordinary Album state from the SQLite catalog and
  current cover evidence; it does not reopen a representative audio file from
  every Album. Full embedded-thumbnail validation remains tied to an explicit
  Album or bulk-processing action.
- Artist Overview projects track-scoped COMP completion over the Album's raw
  database label. When every displayed COMP track for the selected Artist is
  complete, its card and presented status use the configured Complete
  presentation even if the
  folder-wide Album row remains `unprocessed` for unrelated tracks.

More than one condition can be visible at once. For example, a completed COMP
Album can retain a missing-Album-ID indicator because that missing ID is what
makes it fallback work.

Cross-client override presentation is a last-successful-writer notice, not a
lock or error. Browsing, search, preview, enhancement and upscaling do not clear
it. A successful Windows WRITE or EMBED returns the Windows card to normal and
makes WebGUI show the opposing notice. Failed and cancelled work never changes
the writer. Windows retains unsent notices in SQLite while PostgreSQL is
unavailable and recovers them after reconnect. COMP-track SWAP/SAVE transfers presentation for selected verified track events without changing the original writer, artwork bytes, or catalog ownership. See [catalog authority](catalog-authority.md).

### Arrange the workspace

The main and comparison windows are resizable and follow Windows per-monitor
DPI. Drag the pane dividers to resize Media Library, the center workspace,
Selected Artwork, and Candidate Artwork. Collapsing a pane preserves its last
expanded size.

Window geometry, pane sizes, the active workspace, filter locks, theme, and
other presentation choices live in `ui.toml` at the active Configuration Path, separately from Config v5. Legacy `data\ui.toml` remains discoverable for compatibility.
Choose **System**, **Dark**, **Light**, or **Chalk** from the Theme menu.
Artist Overview can also show Similar Artists, combined Artist/Featured genres,
biography, and Navidrome Top Songs when that supplemental data is available.

**Settings → Processing → Display Scale / Font Size** adjusts application
typography to 80%, 90%, 100%, 110%, or 125% without disabling Windows
per-monitor DPI behavior. Artist and Album overviews share the same header
model: the portrait is anchored at the left, the yellow Artist name is directly
below it, the lower-left radio opens Artist Art Enhancements, and the upper
control opens the bounded Artist information table. A MusicBrainz Artist ID in
that table opens its MusicBrainz page. Biography text is a five-line justified
block with inline more/less expansion; it never divides a word to fill a row.
Similar Artist portraits retain their indexed indicator, and Album name,
processing state, track count, and embedded count appear before Similar
Artists when one Album is the active target.

The center workspace keeps its tasks separate:

- **Find & Match Artwork** — provider results, filters, MusicBrainz, and
  Selected Artwork;
- **Album Art Enhancements** — Album fitment and adjustment preview;
- **Artists Art Enhancements** — portrait, banner, and themed package work;
- **Album Track Embedding** — explicitly staged jobs only; and
- **Advanced** — source priority, run controls, activity, and decisions.

## Review and save artwork

### Regular Album cover

For one ordinary Artist Album, click the Album itself and use **LAUNCH**.
An absent MusicBrainz Release ID on an ordinary Artist Album does not prevent
entry to this review or to direct **MusicBrainz** review. Choose the direct
MusicBrainz control to inspect releases without starting an Artist-wide
queue. Curated/Fallback COMP selections use the selected Track scope.
Album Track Embedding has a separate eligibility check.

1. Select an Album and choose **LAUNCH**.
2. Review the source cards and Candidate Artwork. Source, type, policy, and
   range filters operate on the already discovered results; changing a filter
   does not contact providers again.
3. Select a candidate. Use **Compare** for a separate comparison window.
4. If identity is uncertain, use MusicBrainz Results before committing artwork.
5. Optionally open Album Art Enhancements or select **Upscale Preview**.
6. In READ mode, inspect the decision without writing. In LIVE WRITE, use the
   context-appropriate action:
   - **WRITE Cover** saves the prepared full-resolution Album cover.
   - **EMBED Batch** saves/stages the prepared cover and thumbnail for the
     embedding queue.

**EMBED Thumbs** prepares and previews the square track image but does not write
it. Selected Artwork shows Before/After dimensions, track count, and projected
size; **Varying Size** means current tracks do not all use the same dimensions.

Available decisions include **Apply Selected**, **Keep Local**, **Bypass**,
clear a saved Bypass, MusicBrainz review, and **SKIP ALBUM**. A controlled stop
or skip does not mark later work complete.

Candidate cards show source provenance, native and projected dimensions, image
type, range/policy result, recommendation, and selection state. Provider order
comes from Config v5; Local Files retains its fixed review role.

#### Canonical cover overwrite and WebP sources

With **Preserve File** disabled, a successful Album WRITE replaces competing
canonical JPG/JPEG/PNG covers (and matching numbered static variants) for the
selected Album and configured filename stem. A retained `cover.webp` is a
high-resolution/animated source, not a static-cleanup target: it may coexist
with the one canonical static cover. An existing `cover.webp` is immutable source artwork. Selecting that local
WebP and choosing WRITE Cover may create or update only the separate
`cover.jpg` still; it never replaces, deletes, renames, or rewrites the WebP.
A new WebP may be saved only when the destination did not previously exist.
Attempting to replace a retained WebP with different bytes is rejected.
Merely discovering, selecting, or previewing WebP does not install a still.

Replacement output is verified before competing static covers are removed. If
publication or cleanup fails, SPLINED attempts to restore the previous covers.
**Preserve File** enabled retains the established non-destructive/numbered
behavior. A newer opposing-client write refreshes only the affected Album's
artwork path and inventory; after restart, the chosen readable cover should
remain visible. Missing or unreadable artwork displays the music-note fallback
rather than a blank thumbnail. COMP fallback artwork remains track-scoped.

### MusicBrainz identity

**CURRENT ALBUM** is the authority row. It shows the current Recording, Artist,
and Release IDs separately from candidate releases. Results are grouped by
best match, same Artist, and other releases, with match percentages.

Hover a release to preview its Cover Art Archive image; click to lock that
preview. **Advanced IDs** accepts normalized Recording and Artist UUIDs, while
the selected result supplies the Release ID. **Apply IDs** and **Use Selected
Album** are deliberate authority actions; either returns to the same artwork
workflow. Matching local artwork can appear as an **Existing** choice and
remains available for optional upscaling or **Embed Existing**.

### Artist Art

1. Select an Artist and choose **Artist Art**.
2. Review portrait and banner candidates from the configured sources.
3. Select the portrait, banner, or both. The combined choice enables themed
   package adjustments.
4. Adjust independent zoom/position and enhancement settings if needed.
5. Choose **WRITE Artist Art** in LIVE WRITE mode.

Normal Artists use `artist.*` and `banner.*` in their Artist directory.
Artists represented only inside shared Soundtrack or Various Artists folders
use distinct files under **V/A / OST Artist Images Directory**, keyed by stable
Artist identity when available. A blank or disposable location is unsafe for
those managed images; keep it persistent and backed up.

A saved banner takes precedence over the Navidrome/background fallback.
Changing the portrait does not replace a dedicated banner. The Artist match
editor can save confirmed MusicBrainz identity, biography, and profile URL in
`splined.db`; it does not rewrite music tags.

#### UNKNOWN Artist package and biography

With an Artist selected, open **Artist Art Enhancements** and choose
**UNKNOWN**. SPLINED stages the bundled portrait and banner for preview.
**WRITE Artist Art** saves the selected components separately. UNKNOWN is
available even for an Artist who already has artwork or a biography.

When biography text is absent, UNKNOWN saves a generated biography based on
verified Album and credit evidence. When one exists, **REVIEW BIOGRAPHY**
opens the Overview and keeps the current text and staged art.
**REPLACE BIOGRAPHY** saves the generated text and preserves the original.
**Cancel** dismisses the prompt without replacing the text. Windows uses
its existing biography block and names related Artists in the text.

Use **Refresh Artist Info** to restore the preserved biography or obtain a
valid provider biography. With neither available, the generated text remains.
This action leaves the portrait and banner alone. Standalone Windows stores
UNKNOWN biographies in SQLite. Authorized PostgreSQL coordination can share
the decision with WebGUI. An older refresh cannot replace a newer decision.

### Editing and enlargement

Album and Artist enhancement workspaces provide fitment plus Picture, Sharpen,
Softness, Contrast, Exposure, Brightness, Gamma, temperature/color, Hue,
Darkness, and Tint controls. Saved defaults and named Custom A–D presets are
separate from the current preview.

**Upscale Preview** uses SPLINED's configured conventional enlargement and
final-artwork rules. It does not write a file. Regenerate the preview after
changing sliders. Artwork already above Ideal resolution is preserved rather
than reduced by the ordinary upscale option; output still follows square/crop
and maximum-enlargement policy.

An Album containing `cover.webp` has a separate WebP indicator. **Play
Animated cover.webp Preview** affects only the display. **WRITE Cover** can
create the required still `cover.jpg` while preserving `cover.webp`; audio
tags receive a static thumbnail, never an animation.

## Embed track artwork

The full-quality Album cover and the square image embedded in audio tracks have
separate purposes. **Embedded Thumbnail Preference** controls the track image
size (1200 pixels by default; 300–4000 supported). It does not shrink the saved
full-resolution `cover.*`.

### Regular Albums

1. Select the desired cover or Upscale Preview.
2. Choose **EMBED Batch**. This saves/stages the full-resolution cover and a
   verified thumbnail snapshot while leaving the Artist/Album workspace open.
   The staging indicator turns purple and the previous Album's candidates,
   selected artwork, comparison and Upscale Preview state clear so the next
   Album can be selected. Earlier staged snapshots remain intact.
3. Open **Album Track Embedding**.
4. Choose **Start All Staged**.
5. Review failures and retry or remove only the affected job.

Opening the embedding tab does not stage the selected Album. **EMBED All
Albums** stages the focused Artist's eligible regular and featured Albums with
saved covers; COMP work remains track-scoped.

Queue colors are purple for staged, orange for running, red for failed, green
for completed, and blue when current tracks already have the preferred
dimensions. Blue describes dimensions, not image identity; starting the job
still embeds the chosen cover.

### COMP and fallback Albums

Selecting a Fallback Album opens its COMP Report. The Album's **+ / −**
control expands or collapses its tracks in the file list. Its card and
file-list thumbnail show the saved static folder cover when available.
Selecting a track previews its own embedded artwork in **Selected Artwork**.
Artist, V/A OST, and Fallback selections show the indexed album immediately
while Selected Artwork checks embedded track details in the background. The
footer shows **Checking embedded artwork…** while those details load.
The file-list Album NAME can use **DEFAULT COMP: No Embedded Art /
Unprocessed** when an applicable track needs artwork. Its Vivid Magenta
baseline is separate from the Cyan baseline for pending COMP track rows.
Folder artwork is independent of both rules.
A released **V/A OST** Album opens the standard Album Overview. **EMBED Album**
at the bottom opens the embedding workspace and can use the saved folder cover
when no prepared artwork is available.

- Select a track to review its own candidates and MusicBrainz result.
- Select the needs-artwork count to show only Tracks with that condition. Select
  **Show all tracks** to restore the full report.
- **LAUNCH COMP** processes eligible pending Tracks in sequence.
- **EMBED Comp** writes only the selected track's prepared thumbnail.
- **REPAIR COMP** resizes readable, completed thumbnails that do not match the
  configured preference. It does not search for new artwork or change the
  folder cover.
- **COMP Report** groups an Artist's matching Fallback tracks by Album.
  The baseline colors are Green for complete, Purple for thumbnail repair,
  Cyan for pending artwork, and Dark Grey for verified opposing ownership
  when sharing is enabled.

Windows prepares the selected Artist's indexed COMP report in the background
while leaving the report closed. Opening **COMP Report** reuses that prepared
scope and validates only recorded tracks instead of rereading every Album
folder. When artwork state is shared, background refresh checks affected
Fallback Albums and updates the file list without a selection.
A successful COMP write publishes its already-verified dimensions to
the visible report immediately; it does not wait for a complete report reload.
MusicBrainz alternatives and matching **Existing** artwork remain available
when one selected release has no usable cover.

Artist COMP behavior is controlled by the shared
[`comp-report-policy.json`](comp-report-policy.md). Multi-Artist separators,
selected-Artist precedence, local alias and MusicBrainz thresholds, percentage
groups, release-family ordering, existing-art reuse, and completion outcomes
are therefore identical to WebGUI. One revision is pinned for an entire
**LAUNCH COMP** batch; a newer PostgreSQL revision waits until processing is
idle.

This behavior is the Windows implementation of the approved WebGUI Artist/COMP
contract from `a922128`:

- restored regular Albums retain processed evidence until verification
  changes it. Unknown cached state does not establish completion or failure;
- validation feedback belongs to the actual focused Album or requested bulk
  validation. A focused Artist Album operation validates only that Album;
- selected-Artist COMP cards and rows update from track-scoped completion and
  verified dimensions immediately after each successful write;
- Artist selection prepares the indexed COMP scope without opening the report
  or rescanning every Album, and a changed selection cancels stale preload
  authority instead of leaving the report waiting;
- MusicBrainz release alternatives and matching existing embedded artwork stay
  available when one release has no usable cover.

Artist-wide **LAUNCH COMP** repairs eligible size-mismatched Tracks first,
then processes remaining eligible work. Verified completed Tracks are skipped. Every bulk
repair or write still requires its confirmation. Track progress remains in
SQLite so a later session can resume.

**SWAP COMP** previews a reversible presentation transfer for selected Tracks
with eligible verified opposing evidence. **SAVE COMP** records that decision
against the current verified write and revision. The original writer and
digest remain recorded, and the save does not rewrite media. See the
[COMP policy guide](comp-report-policy.md).

### Pause or stop work

Albums run sequentially. The main processing control requests a controlled stop
of the active operation, including a pending decision. Depending on state it
appears as **PROCESSING**, **STOP**, or **SKIP ALBUM**. A failed Album remains
recoverable; later queued Albums are not reported complete merely because they
were staged.

## Settings and providers

Settings uses task-based sections:

| Section | Owns |
| --- | --- |
| **Library & Files** | Library, SQLite, cache, ignored folders, and Refresh DB. Advanced reveals the SQLite catalog reset, Database Access, and Reset Operational Settings. |
| **Media Classification** | Status colors, Enable, Reset, Disable Color, ranks, mixed frames, blinking dots, WebP options, Album Card banners, sharing, and the Album Status Key |
| **Artwork Sources** | Provider enablement, exclusion, policy, and search priority |
| **Artwork Enhancement** | Enhancement Defaults, preset selection, and Filter Customization |
| **Artwork Embedding** | Image directories, optional samples, file formats, preservation, square artwork, WebP preview, embedded thumbnail size, and Resolution Range |
| **Connections** | Read-only Credentials Path, Source Provider Credentials, and connection tests |
| **Settings Files (.SPL)** | Portable Settings, full Windows archives, restorable SQLite backups, diagnostics, authoritative reconciliation snapshots, and manual restore/load actions |
| **Processing & Logs** | Read/Write default, history, timeouts, logging, retention, and status bar |

In **Artwork Enhancement**, select Default or Custom A–D. Edit the preset
name, sliders, and the color swatch beside Tint, then choose **Apply** to
save that preset and use it for subsequent artwork processing.
**Reset Custom Sliders** zeros the selected Custom slot. Use **↺** beside
Default in Settings or Artist Art Enhancements to load the original Default
values. Choose **Apply** to save the preset.

Use **Browse** or enter an absolute folder for V/A / OST Artist Images and
Sample Images under **Artwork Embedding**, and for Log Directory under
**Processing & Logs**. Save the corresponding section. Clearing these fields
restores their Storage Root defaults. File logging uses the selected folder
on the next launch. For shared Artist artwork and reconciliation snapshots,
choose a Windows-visible folder that maps to the corresponding WebGUI mount
when both clients need the same files.

With **Advanced** enabled, Connections also contains the editable
[`media-state-classification.json`](media-state-classification-policy.md)
and [`comp-report-policy.json`](comp-report-policy.md) above Optional AISPLINED
Provider. **Save Connections** validates policy changes before activation. Windows uses the local media-state policy when PostgreSQL authority has not been successfully authorized and validated. When saving the media-state policy to PostgreSQL, the database write must return a validated revision before the new snapshot activates in memory; the PostgreSQL operation does not mirror that JSON to the local credential directory. COMP policy delivery remains separate. PostgreSQL artwork coordination is optional in either SQLite mode; see [credentials and policy routing](credentials-providers.md).

Each section saves its own draft into one validated Config v5 document. There
is no separate Slint configuration authority and raw TOML is not the normal
workflow. **Advanced** reveals specialist controls without changing their
defaults merely by showing them.

Media Classification includes Album Card Banner Customization, synchronized
frame/lettering, Random Harmony, the five classification surfaces, and the
live four-column Album Status Key. Artwork includes global enhancement
defaults, named Custom A–D presets, and Resolution Range. Media Classification
uses the relocated OLED Chroma Wheel plus hue/brightness controls for editable
presentation swatches. These are preview/configuration tools; selecting or
adjusting them does not write artwork.
The fixed Status DOT list puts the single Dark Grey Override dot at position 2
when sharing is on. With sharing off, the nine visible rows are numbered
consecutively.
The Help menu opens current help and an About card with version, license,
project, release, Store, and update links.

The Advanced **Reset / Validate / Save** action requires a second red
confirmation and typed `RESET`. It backs up Config v5, restores operational
defaults including READ mode, and preserves music paths, ignored folders,
database/cache/log/credential paths, shared-SQLite choice, database, music
files, and provider credentials. Interface layout/theme and backup schedules
are separate and are not reset.

### Provider setup

Credential JSON remains separate from Config v5 and SQLite. Windows supports
Navidrome/OpenSubsonic, Fanart.tv, Last.fm, Discogs, and MusicBrainz. Use
[Credentials and Provider Setup](credentials-providers.md) for file fields,
authorization, protection, and backup.

A provider participates in artwork search only when it is in Source priority,
not excluded, and enabled by its source policy. A successful connection test
does not enable it automatically. **Include in artwork search** adds an enabled
provider to the ordered list and removes its exclusion. Select a provider
square to load its settings in the Artwork Provider editor. Drag the squares
to change priority, then save the section to apply the order.

Navidrome supplements the Windows catalog in `splined.db`. A successful
connection requires an actual OpenSubsonic `ping.view` response. In Storage v2,
Windows combines the default and provider caches while the service is
available, prefers verified local Artist Art, and continues from the shared
Overview Card and valid cached artwork during outages. The Temporary Run Cache
location describes supported legacy configurations without active v2 storage.
See the [shared Overview path and refresh rules](storage-architecture-v2.md#shared-artist-overview-profiles).

## Backup, restore, and updates

### Back up

Portable **IMPORT SETTINGS** and **EXPORT SETTINGS** use the new versioned,
non-JSON `.SPL` TOML format. They transfer compatible Config v5 preferences,
including Media Classification, banners, themes, artwork, embedding,
enhancements, and sources. They exclude credentials, authentication secrets,
connection details, endpoints, configuration locations, and client-specific
paths. Validation completes before activation.

The suggested filename is `SPLINED-Settings-v<running application version>.SPL`.
The portable file header identifies its format and Config v5 compatibility.
Windows keeps four backup types. **Save Backup Preferences** records each
directory, schedule and retention setting. The Storage Root supplies each
default directory. Use **Browse** in each backup type to select a folder.

| Type | File | Contents |
| --- | --- | --- |
| Full Settings Backup | `.spl` | Config v5, interface settings, Windows credentials, local policy JSON, available coordinated PostgreSQL policy snapshots, and applicable JSON contracts. Enter a password to encrypt the file. |
| SQLite Database Backup | `.sqlite` | Consistent, restorable online backup of `splined.db`; Advanced can optionally include managed V/A / OST Artist images for compatibility |
| Diagnostic Summary | `.json` | Secret-free support information; not restorable |
| SQLite Database Snapshot | `.sqlite` | Validated authoritative Windows snapshot for read-only WebGUI reconciliation; never includes backup-only image tables |

Each type has its own directory, Off/Daily/Weekly/Monthly schedule, and maximum
file count. The default maximum is five; zero keeps all matching files.
Scheduled work uses the last explicitly saved Backup preferences and runs while
SPLINED is open and idle. Scheduled Settings archives save the selected
configuration and interface preferences. Use **Back Up Settings (.SPL)** for
a full backup that includes credentials and policies. Anyone with a
passwordless full backup can read its credentials.
Retention removes only older timestamped SPLINED files of that type and current
Windows producer, never unrelated files or artifacts belonging to another type.
The four yellow status rows report the configured directory, full schedule,
matching file count/limit, and total matching artifact size.

For complete protection:

1. Save pending Settings changes.
2. Select **Back Up Settings (.SPL)**. To encrypt the file, fill in **Add a
   password (optional)** before creating it. The file
   includes both TOMLs, so it preserves presets, theme, pane sizes, filter
   locks, banner/frame styles, and baselines. If PostgreSQL coordination is
   enabled, the connected server must be available to capture its policies.
3. Create a normal **SQLite Database Backup** for Windows recovery.
4. When WebGUI reconciliation is required, separately choose **Create SQLite
   Snapshot**. Windows uses SQLite's online backup API, validates schema,
   canonical `library_root`, and `quick_check`, closes the database, publishes
   it atomically, and records a stable SHA-256. WebGUI's automatic discovery of
   eligible published Windows evidence can verify that digest against the
   adjacent `.snapshot.json` publication record. Manual snapshot selection
   remains available, and routine Apply can use the mounted SQLite catalog
   read-only without asking the operator to create a new snapshot.
5. Under Advanced, select the legacy V/A / OST image option for a compatible
   normal database backup, or separately back up that image directory.
6. Back up the music library itself. SPLINED state backups cannot restore
   externally changed covers or audio tags.

### Restore

Restore Type filters the available files to a Windows Settings Archive, a normal
SQLite Database Backup, or an authoritative SQLite Database
Snapshot. Every restore remains explicit and manual. Settings and credentials
use atomic replacement. SQLite restore validates the selected database, uses
the established safe replacement path, and reloads the Media Library.

For a full Settings archive, finish basic Windows Setup, choose the file
under **Restore Full Settings (.SPL)**, and enter its password if one was set.
**Reset forgotten password** opens a confirmation for the selected backup.
**Reset and delete backup** permanently removes that file. In an existing
workspace, **Create a new backup after reset** writes a replacement from
current settings with an optional password. **Cancel** before deletion
preserves the original. An unencrypted Full Settings backup includes readable
credentials, so keep it in a protected location. The current Storage Root supplies the
default destination paths. Windows restores local
policy files and retains the archived PostgreSQL policy snapshots as
references. Use the WebGUI backup to recover active PostgreSQL policies.

Diagnostic summaries remain available as support exports.

Older `ui.toml` files retain their shared backup directory as the initial
Settings, normal SQLite, and Diagnostic directories. Existing schedules and
retention values are preserved. Snapshot directory/schedule/retention fields
start with safe independent defaults until saved. Existing Windows `.spl`
backup archives and `.sqlite` backups remain restorable.

After restoring Interface Settings, close and reopen SPLINED before making
more interface changes so the restored window state wins over the running
window's autosave. Older `.spl` archives containing a database remain
restorable through **SQLite Database Backup**.

### Update

- **Microsoft Store:** **Check for Updates** uses the native Store API.
  Installation remains owned by Microsoft Store Library.
- **Portable:** SPLINED compares the installed semantic version with the
  official GitHub release notification. It can open the release page but never
  downloads or replaces its executable.

For a Portable update, close SPLINED and replace only `splined.exe` and
`README-WINDOWS.txt` from the new archive. Preserve `data`, SQLite,
credentials, cache, logs, backup history, and all configured external paths.

## Diagnostics and troubleshooting

### Create a read-only support report

Release builds provide opt-in diagnostics. Because the Windows GUI does not
attach a terminal, supply an output filename:

```powershell
splined.exe --library-diagnostics library-diagnostics.txt
splined.exe --slint-library-diagnostics slint-library-diagnostics.txt
splined.exe --navidrome-diagnostics navidrome-diagnostics.txt
```

Library and Slint reports check active paths, catalog/model counts, and
non-writing navigation. Navidrome diagnostics performs a live capability
request using the configured credential but does not record its secret.

Logs and diagnostic summaries apply central secret redaction. Verbose and
Debugger file logging begins after restart when enabled. Diagnostic timings can
separate provider, SQLite, cache, local file, and network-share delays without
making those logs application authority.

### Common problems

| Symptom | Check |
| --- | --- |
| Setup reopens | Read the visible validation error; correct the selected path or archive, then use **Save & Open Settings** again |
| No library rows | Verify Music Library and database paths, then apply the incremental update or deliberate **Refresh DB** |
| Album missing after an external move/tag edit | Run an explicit library update; warm browsing does not crawl the filesystem |
| LAUNCH is disabled | Select an eligible Album; resolve timeout protection or explicitly override a bypass |
| No candidate artwork | Check Activity, source enablement/order, credential status, policy filters, and cache path |
| MusicBrainz result is wrong | Review CURRENT ALBUM, refine Artist/Album identity, and validate IDs before applying |
| Navidrome is unavailable | Test the credential; success requires `ping.view` |
| Artist portrait/banner is missing after a move | Verify V/A / OST Artist Images Directory and the Artist-specific files |
| EMBED queue is empty | Stage work with **EMBED Batch**, **EMBED Album**, or **EMBED All Albums**; opening the tab does not stage |
| COMP track still needs artwork | Select the track or use **LAUNCH COMP**; a folder cover is not track artwork |
| COMP track is purple | Preview it and use **REPAIR COMP** when the saved image is readable but off-preference |
| Store state appears empty | Inspect the package family's `LocalState\SPLINED`, not the read-only installation directory |
| Portable state appears empty | Confirm you launched the intended extracted `splined.exe` beside its `data` folder |
| Shared SQLite is locked/unavailable | Stop other clients, verify the same physical database and share locking, and follow the [shared-database guide](splined-media-database.md) |

For status-color detail, see
[approved Artist/Album name-color and status-dot policy](POLICY-REGISTER.md). For
provider failures, see [API/OAuth validation](oauth-validation.md).
