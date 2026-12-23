# SPLINED v4.0.0

**Navidrome manages the music library. SPLINED manages the artwork.**

Finish an album cover once. When a song from that album appears on a curated
compilation, open the artist’s COMP Report and see the finished cover ready
to use. Choose it, embed it and check the result in your player.

This is the product design for two complete clients, **SPLINED Windows** and
**SPLINED WebGUI**, with an optional **SPLINED plugin for Navidrome**.
Each client handles its own storage. Users choose their library and artwork
without having to understand databases.

[Experience](#getting-started) · [Eight stages](#delivery-plan) · [Library](#import-once-query-locally) · [COMP](#comp-report) · [Artwork](#artwork-and-file-safety) · [API and Navtagger](#reuse-the-existing-queries-and-navtagger) · [Plugin](#optional-splined-plugin-for-navidrome) · [Evaluation](#what-success-looks-like)

## Getting started

1. Choose **Connect to Navidrome**. Sign in, select the libraries you can
   access and map them to the music folders where SPLINED can save artwork.
   **Use local files** is available on the same screen.
2. Choose the folders that hold curated compilations. Add any extra artwork
   providers you use. The client handles its own database.
3. Pick an artist. See their albums, guest appearances and compilations
   together. Start with the images already in the library.

On your next visit the last complete index opens immediately, even offline.
Refresh runs in the background. The current selection, scroll position and
unchanged thumbnails stay in place.

| Workspace | What you can do |
| --- | --- |
| Artist Overview | Browse owned albums and appearances, biographies, genres and Similar Artists. |
| Artist Art | Choose a portrait and a banner independently. Compare local and provider images, adjust and save. |
| Album Artwork | Check the current cover’s dimensions, format, size and quality. Rank and filter alternatives, compare, adjust, fit and upscale. Save a cover or stage the album for embedding. |
| COMP Report | See the source album and existing artwork beside each recording. Reuse a finished cover and focus on the tracks that still need a decision. |

Both clients offer all four workspaces. Standalone users get the same
editing and verification tools. SPLINED prepares art for the players people already use.

## Delivery plan

Each stage ends with a result the owner can review. Start the next stage
only after the owner chooses to proceed.

| Stage | Work | What to demonstrate |
| --- | --- | --- |
| 1 | **Agree on the product** | Review this design on `v4`. Keep guidance short and limited to decisions the clients need. |
| 2 | **Create fresh storage** | Set up `/v4_common` with `_backups`, `_cache`, `_config`, `_credentials`, `_db`, `_logs` and `_shared` for artwork resources. Leave existing installations untouched. |
| 3 | **Initialize new databases** | Start WebGUI with fresh PostgreSQL and Windows with fresh SQLite. Neither client may access, reuse, import, migrate or restore any previous SPLINED database records. |
| 4 | **Remove database sharing** | Each client operates with the other absent. Exclude shared access, synchronization, reconciliation, opposing overrides, policy mirrors and queue transfers from reused components. |
| 5 | **Build both clients** | Deliver the standalone workflow in `build/WEBGui` and `build/Windows`, from folder setup through artist art, album embedding and individual COMP verification. |
| 6 | **Connect Navidrome** | Implement scheduled database import first, then query the imported relationships, reuse finished art and add targeted refresh. Develop the optional plugin independently. |
| 7 | **Create Workflow 21** | Adapt a copy of Workflow 20 for evaluation on `v4`. Leave the original unchanged. Identify the exact selected draft or branch revision and both artifacts. |
| 8 | **Evaluate both clients** | Use Workflow 21 to build and test Windows portable and WebGUI from the same commit with the same sample library. |

## Import once, query locally

Each client imports the relevant Navidrome database records on a schedule.
SPLINED runs local queries against the relationships Navidrome has already
established. Opening a report should work with the server disconnected.

```mermaid
flowchart TD
  N[Navidrome library database] -->|Scheduled import| W[Windows · SQLite]
  N -->|Scheduled import| G[WebGUI · PostgreSQL]
  W -->|Local lookup and verified artwork write| F[Music folders]
  G -->|Local lookup and verified artwork write| F
  F -->|Refresh changed folders| N
  F --> P[Music players]
```

| Question | Where the answer comes from |
| --- | --- |
| Who owns this album and who appears on it? | Imported album artists, contributors and ordered roles. An appearance leaves the owner intact. |
| Is this recording on an artist album? | Local queries across imported artists, recordings, tracks and albums, including performers found only on compilations. |
| Which picture did I finish? | The source album’s local file and this installation’s artwork decisions. Previews can be regenerated. |
| Which work belongs to this client? | Its own preferences, credentials, choices, jobs, processing history and per-file verification records. |

### What to import

Read a consistent, authorized snapshot of the selected Navidrome library.
Keep artist and album identities, multi-artist relationships, compilation
membership, ordered credits, track and recording links, disc and track
positions, MusicBrainz identifiers, dates, genres, artwork references and
library-relative file locations. Exclude accounts, secrets, sessions and
listening history.

Use the supplied Navidrome album ID within its server and library. Keep
entity types distinct and MusicBrainz IDs separate. A curated compilation
can have its own identity and track list without a MusicBrainz release ID.
Albums with the same title can represent different editions. No extra
album key or artist-specific name exception is needed to reconstruct
relationships the import already supplies.

**Standalone folders.** Index the selected music and artwork directly.
Keep separate local identities for distinct albums and preserve credited
appearances. Conflicting evidence goes to review. Keep this indexing path
separate from connected library queries.

### What to refresh

- Combine overlapping refreshes. Compare source IDs and changed content,
  update related records together and show when the import last succeeded.
- Retain the last complete view if the server, mount or import is interrupted.
  Respect a loss of access immediately. A partial read cannot prove deletion.
- Keep SPLINED’s work across imports. Recheck changed files and ambiguous
  associations before reusing earlier decisions.
- Reuse indexed Similar Artists and cached biographies. Refresh affected
  portraits, covers and thumbnails when the artwork reference, available
  content hash or local file changes. Check banners independently.

The clients never share databases or queues. A cover saved from one client
becomes visible to the other on its own refresh of the music files.

## COMP Report

### Two songs, one finished cover

An artist’s studio album has a cover that you adjusted and upscaled.
Two of its songs also appear on separate curated compilations. Neither
compilation has a release ID.

Open the artist’s report. Both rows should show the studio album, a
thumbnail and the finished image’s dimensions. Select either image for
an immediate preview. Use the full-quality saved file to prepare each
embedded picture, including after a restart.

**Expected result — zero automatic MusicBrainz requests for those two
resolved matches.** Each compilation keeps its own cover. Each song gets
its own verified result. If one song is a live performance, keep it
separate from the studio recording.

### Where SPLINED looks

| Order | Source | What SPLINED does |
| --- | --- | --- |
| 1 | Artist album family | Find the recording and its credited artist across the entire indexed library, including the artist’s own albums. |
| 2 | Previously approved album artwork | Use the finished local cover for the matching edition, including its adjustments and upscaling. |
| 3 | Verified COMP artwork | Offer an existing embedded image for the same artist and recording on a compatible release. |
| 4 | Persistent associations | Recheck saved recording and release links against the current library. Follow valid links back to the finished image. |
| 5 | MusicBrainz | Request missing or ambiguous identity evidence or respond to an explicit search. |

When several editions fit, show the alternatives and remember the choice
through preparation and embedding. When the identity is known but the image
is poor, search artwork providers without repeating the identity lookup.

A preview can help while a recording is unresolved. Completion requires
verified artist and recording identity and an individually verified front
picture at the preferred size. Advance to the next pending track in place.
After the last verified track, end the embed action and show completion.
Keep unresolved or failed rows visible with the reason.

## Artwork and file safety

| Artwork | Destination |
| --- | --- |
| Portrait | `artist.*` in the artist folder |
| Banner | `banner.*` in the artist folder for supporting players |
| Finished cover | `cover.*` in the album folder |
| Album and COMP track image | The approved embedded front picture in each selected file |

Keep the full-resolution finished image. Preserve original WebP files,
including animated `cover.webp`. An explicit save can create a separate static
`cover.jpg`. Leave Navidrome’s artwork priorities and `navidrome.toml`
untouched. Neither the clients nor the plugin upload art into Navidrome.

Before embedding, recheck the chosen release, album, track count and actual
destination files. Stop if the target has changed since review. Work on a
staged copy and prepare the picture at the user’s selected size. Preserve the audio, other pictures,
all metadata including MusicBrainz fields, multivalue credits and the
original tag format and version. Compare before replacement and read each
result back. Leave the original intact when safe replacement cannot be
confirmed. SPLINED performs no metadata tagging or file renaming.

## Reuse the existing queries and Navtagger

Three operations have separate purposes. The scheduled database import
refreshes the local catalog. Local queries answer browsing and matching
questions. A targeted notification tells Navidrome which folders changed
after a verified save. A failure in one operation should never replay a
completed artwork write.

### Navidrome API

Reuse authenticated requests, paging, response parsing and image caching
in both clients. Check the connected server’s supported operations and
permissions. Keep credentials in the Windows client or WebGUI backend and
out of logs. These calls supplement the database import.

| When | Proposed operations |
| --- | --- |
| Connect and choose libraries | `ping`, `getOpenSubsonicExtensions`, `getMusicFolders` |
| Fill a gap in the inventory | Bounded pages of `search3` or `getAlbumList2`. Reuse `songCount` and `songOffset` for song pages. |
| Resolve a particular item | `getArtist`, `getAlbum`, `getSong` by ID where needed |
| Supplement a view | `getArtistInfo2` and `getCoverArt` for missing details or changed previews |
| Refresh verified changes | Targeted `startScan` where permitted and supported. Use `getScanStatus` while work is outstanding. |

<details>
<summary>Existing client functions worth adapting</summary>

These names identify reference implementations for later development.
The scheduled importer and equivalent local queries still need to be built.

| Client | Reference | What to reuse |
| --- | --- | --- |
| WebGUI | `_navidrome_call`, `_indexed_artist_appearances`, `_artist_appearance_context` | Authenticated reads, current local appearances and thumbnail handling |
| Windows | `request_value`, `capabilities`, `artist_library`, `artist_albums`, `artist_info`, `cache_cover_art` | Request handling, artist and album responses, paging and image caching |
| WebGUI | `_cached_releases`, `_cache_releases`, `discover_recording_releases` | Recording and release evidence after local matching |
| Windows | `cached_recording_releases`, `cache_recording_releases`, `lookup_recording_releases` | Equivalent recording and release lookups in the local store |

</details>

### Navtagger v15.8.5

Adapt the query and refresh behavior from the Beets plugin in both
clients. Navtagger invokes Navidrome’s native targeted scan through the
Docker API. SPLINED should use its existing authenticated Navidrome
connection where supported. Neither Beets nor Docker access is required
for ordinary use.

### Batch missing recording evidence

Follow the approach in
`_musicbrainz_recording_batch_prime` only after local matching.

1. Check saved associations and cached results. Collect unique, unresolved
   exact recording IDs across the report.
2. Start with batches of 20 IDs. Combine exact `rid:` terms with `OR`.
   Respect provider pacing, timeouts and retry delays. Cache exact hits.
3. Retry outstanding IDs once as a batch. A timeout or HTTP 503 represents
   one service failure. Keep local results usable and offer a deliberate
   retry for the remaining batch.
4. If successful replies still omit an ID, leave it for review. Never
   expand a failed batch into automatic serial or fuzzy searches.

### Refresh each changed folder once

Collect verified changes separately
from the scan request. Twenty changed tracks in one album folder need one
refresh target. Group changed compilation folders the same way.

| Navtagger reference | Behavior to carry forward |
| --- | --- |
| `_navidrome_target_for_album_dir` | Map Windows or container paths to a library ID and relative folder. |
| `_navidrome_targets_for_album_dirs` | Deduplicate by library and folder. |
| `_notify_navidrome_album_changes` | Defer notification until the verified writes settle. |
| `_run_navidrome_native_targeted_scans` | Retain the configurable delay, timeout and bounded retry for temporary locks. |

Use `target=<library ID>:<relative folder>` as an encoded parameter. Refresh
the artist folder for a portrait and the album folder for a cover. Track a
banner locally. Skip unmapped or ambiguous targets and never turn an empty
list into an unrestricted scan. Without scan permission or server support, allow the normal
server scan to discover the change. Show the saved artwork immediately
and report any refresh delay separately.

## Optional SPLINED plugin for Navidrome

Both clients can import, match, enhance and save artwork without a plugin.
After a successful connection, explain what the plugin adds and which
libraries it would cover. Offer to generate an initial profile from local
preferences. The administrator chooses whether to install and activate it.

A proposed `splined-plugin.toml` can specify library-relative COMP paths,
enabled artwork operations, local artwork preferences, provider priority
and preferred image sizes. For each setting use the **explicit active
plugin value**, then the **local preference**, then the **built-in default**.
An explicit `false` counts. Show where the value came from. Keep effective
settings fixed for a running batch. Disabling the plugin restores local
choices for new work.

### Proposed handoff for review

Choose an artist or album in Navidrome and open an artwork review in
SPLINED. Find, adjust, upscale or restore a local image. The user decides
what to save. The client resolves the file and requests the refresh.

The exact entry point in Navidrome still needs to be demonstrated. If it
is unavailable, open the item directly in SPLINED. A desktop installation
can import a profile without running a permanent listener.

<details>
<summary>Proposed operations on a paired SPLINED installation</summary>

| Proposed operation | Purpose |
| --- | --- |
| `PUT /api/v4/plugin/profile` | Apply an administrator’s versioned operational preferences for a paired library. |
| `POST /api/v4/artwork/reviews` | Open a review for a scoped item ID and artwork type. Return the same review on a retry. |
| `GET /api/v4/artwork/reviews/{id}` | Return the requesting user’s review and refresh status. |

Restrict authenticated, encrypted requests to the paired installation
and authorized library. Exchange identifiers. Keep device paths, credentials,
themes and display profiles private. Opening a review never authorizes a write.

</details>

## What success looks like

- Open both clients offline after a successful import. Compare artist
  ownership, compilation appearances, editions and ordered credits.
- Run the [two-song example](#two-songs-one-finished-cover) through a restart
  and a scheduled refresh. Confirm both tracks in a player. Check a live
  version separately.
- Change one portrait. Verify the affected Similar Artists thumbnails
  refresh while unrelated images and the banner stay intact.
- Simulate a failed MusicBrainz batch and a denied scan. Check the number
  of requests and verify that each approved track was written only once.
- Compare startup time and local match coverage on small and large libraries.
  Record how many COMP tracks are ready locally, need a choice or require
  online help. On a curated sample built from owned albums, test the goal
  of fewer than 20% needing online help.
- Review Windows and the WebGUI desktop and Apple profiles together. Try
  standalone folders and connected libraries with the plugin on and off.

### Release direction

Agree on the version in source and evaluate both clients together.
This project begins with an independent Git history. Before eventual
promotion to `main`, agree on how to preserve production history and carry
the reviewed v4 tree forward. Promotion and publication are separate owner
decisions. The numeric release tag, Windows packages and WebGUI image should
all identify the same approved production source.
