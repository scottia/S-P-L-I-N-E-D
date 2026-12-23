# SPLINED v4.0.0 · Windows and WebGUI

**SPLINED v4 is a new design based on the functionality of v3.0.56.** Both
clients support Navidrome, with an optional SPLINED plugin.

Open either client, see the last indexed library immediately, and start working on art.
When Navidrome is available, import its library relationships on a schedule. A COMP
Report should be able to find a recording on an artist’s own album and offer the
finished local cover without another online search.

SPLINED keeps two full clients. Windows uses its own SQLite database. WebGUI uses
its own PostgreSQL database. Both support local library import without Navidrome.
The plugin can help with configuration and artwork actions. Neither client
needs the plugin, the other client, or a new central service.

[Library](#what-changes-for-the-user) · [COMP Report](#comp-matching-and-artwork-reuse) · [Architecture](#import-once-query-locally) · [Plugin](#optional-splined-plugin-for-navidrome) · [Delivery](#delivery-stages)

## What changes for the user

Lead with **Connect to Navidrome** and offer **Use local files** on the
same screen. With Navidrome, sign in, select accessible libraries and
map them to music folders. For standalone use, choose the folders directly.
Select curated compilation folders and set up any extra artwork providers.
SPLINED handles the catalog.

On return, open the last complete library immediately. Show when it was
updated and refresh in the background. You can browse and edit local art
while offline.

| Workspace | What you can do |
| --- | --- |
| Artist Overview | See an artist’s albums, guest appearances and compilations together. |
| Artist Art | Choose a portrait and banner independently. Compare local and provider images, adjust and save. |
| Album Artwork | Inspect the current cover’s size and quality. Compare alternatives, adjust and upscale. Save the finished image or stage the album for embedding. |
| COMP Report | See the source album and finished cover beside each recording. Use existing artwork directly and focus your time on the tracks that still need a decision. |

## COMP matching and artwork reuse

### Two songs, one finished cover

You’ve adjusted and upscaled a studio album’s cover. Two songs from it also
appear on different curated compilations. Neither compilation has a
MusicBrainz release ID.

1. Open the artist’s COMP Report. The library connects each recording to the
   studio album through its artist credits. Both compilations keep their own
   identities, track lists and covers.
2. Both rows show the studio album, a preview and the finished image’s
   dimensions. Choose the cover to see it immediately. SPLINED uses the actual
   saved image for embedding, even after a restart.
3. Apply the cover to either track. Each track gets its own result. When
   the final track finishes, the report shows completion.

**Those two resolved matches make zero automatic MusicBrainz requests.**
If one recording is a live version, keep its choice separate. When several
editions fit, show them and remember which one the user selected.

### Where SPLINED looks

| Order | Source | What it contributes |
| --- | --- | --- |
| 1 | Artist album family | Find the recording and artist across the entire indexed library, including the artist’s own albums. |
| 2 | Approved album artwork | Use the full-quality finished cover for the matching release, including adjustments and upscaling. |
| 3 | Verified COMP artwork | Offer an appropriate image already embedded for this recording, artist and release. |
| 4 | Saved associations | Reuse recording and release links saved by this installation while they still match the library. |
| 5 | MusicBrainz | Supply missing identity information or respond to an explicit search. |

A known recording may need a better image. Search the selected artwork
providers without repeating the identity lookup. An image can also be
previewed while the recording is unresolved. Show the remaining decision.
Keep the selected release and image through preparation and embedding.
Each completed track needs its own artist and recording identity and a
verified front image at the preferred size.

## Import once, query locally

The catalog identifies the music. Artwork providers supply images. SPLINED
lets the user choose, edit and save. A new image source can offer more
choices without changing album ownership. The same editor works for
connected and standalone libraries.

### Import sources and identity

**Connected.** Import the selected Navidrome library on a schedule. Use its
album ownership, ordered artist roles, appearances, recordings, tracks, paths
and image references directly. Include performers who appear only on
compilations. Opening an artist or report reads that index locally.

**Standalone.** Index music and artwork from the chosen folders. Use the
same views, editing tools and COMP workflow. MusicBrainz can supplement
missing information in either mode.

**Album identity.** Each distinct album has a stable local key. Associate a
Navidrome item with its server, library, item type and supplied ID. Keep
MusicBrainz IDs separately. Identically titled albums can remain distinct
and a compilation needs no release ID to exist in the library.

| Responsibility | Windows | WebGUI |
| --- | --- | --- |
| Catalog | Private SQLite | Private PostgreSQL |
| Work in progress | Native queue and local choices | WebGUI jobs and local choices |
| Artwork | Selected music folders | Music folders mapped into the installation |

Each installation starts fresh and indexes the existing files. The clients
work independently. A second client sees saved artwork on its next refresh.
Neither needs access to the other’s database, settings or queue. Fresh
indexing can rediscover saved covers directly from disk. Each client keeps
its own history of the work it performed.

### Refresh and recovery

Keep the last complete view available during a refresh. Update affected
albums, tracks and images together. Respect changes in library access.
A missing folder or interrupted import should never empty the catalog.
Refresh only the affected artwork and previews, including a local banner
that changed independently of the artist portrait. After a save, show the
local result immediately and report any delayed server update separately.

## Individual artwork verification

Save `artist.*`, `banner.*` and `cover.*` beside the music so players can
discover them directly. Leave existing `cover.webp` files intact, including
animation. An explicit save can create a separate static `cover.jpg`.
Neither client nor plugin uploads artwork to Navidrome.

For embedding, prepare the front picture at the chosen size from the
full-quality source. Preserve audio, all other pictures, tags, MusicBrainz
fields and the original tag format. Verify every result before reporting
success. Leave the original intact if safe replacement cannot be confirmed.

## Optional SPLINED plugin for Navidrome

After connection, explain the plugin and show which libraries it would
cover. The administrator chooses whether to install and activate it.
Both clients work fully without it.

A proposed `splined-plugin.toml` profile can supply COMP paths, enabled
artwork types, provider order and preferred sizes. An explicit plugin value
wins for the paired library. Omitted values inherit the local setting and
then the default. Show where each value came from. Disabling the plugin
restores local choices for new work. Credentials, paths on the device,
themes and display profiles stay private. Keep the settings chosen at the
start of a batch until it finishes. The plugin leaves `navidrome.toml` alone.

### Proposed handoff for review

The goal is to choose an artist or album in Navidrome and open that item’s
artwork in SPLINED. SPLINED presents the images and asks what to save.
The available entry point in Navidrome remains an open design question.

A paired installation could receive the library and item IDs, open an
artwork review and return its status. The client resolves the local file.
A desktop user can also import a profile and open the item directly without
running a background service.

<details>
<summary>Proposed interface for the optional plugin</summary>

These are candidate SPLINED operations for a paired client. Navidrome’s
[plugin interface](https://github.com/navidrome/navidrome/blob/v0.66.0/plugins/README.md)
determines which entry points are possible.

| Operation | Purpose |
| --- | --- |
| `PUT /api/v4/plugin/profile` | Share the administrator’s settings for a selected library. |
| `POST /api/v4/artwork/reviews` | Open the selected item in SPLINED. Repeating the request returns the same review. |
| `GET /api/v4/artwork/reviews/{id}` | Return the requesting user’s artwork and refresh status. |

Limit access to the user’s authorized library. Send identifiers over an
authenticated connection. Keep local file paths and provider credentials
in SPLINED.

</details>

## API integration

Use the authenticated [Navidrome API](https://www.navidrome.org/docs/developers/subsonic-api/)
where supported by the connected server.

| Purpose | Proposed operations |
| --- | --- |
| Connect and choose libraries | `ping`, `getOpenSubsonicExtensions`, `getMusicFolders` |
| Import library pages | `search3` with an empty query and paged `songCount` and `songOffset` |
| Fill specific gaps | `getAlbumList2`, `getAlbum`, `getArtist`, `getSong` |
| Retrieve biographies and image previews | `getArtistInfo2`, `getCoverArt` |
| Refresh changed folders | Targeted `startScan` when permitted, then `getScanStatus` as needed |

**Import choice.** Prefer the authenticated API when it supplies complete
relationships. Also evaluate direct import of a consistent, read-only
Navidrome database export. Compare artist roles, recording links, relative
paths and compilations without release IDs on the same sample library.
Import only the selected music library information. Keep each track’s
credit order, disc and track position and artwork reference. Fill
specific gaps by ID instead of searching once per artist.

**One folder, one notification.** Twenty track changes in one album folder
need one refresh target. Group verified changes by folder and use
`target=<library ID>:<relative folder>` where supported. Otherwise allow
the regular server scan to pick up the changes.
If a notification fails, retry only the notification. Never repeat the embed.

## Delivery stages

### Stage 1 — Update documentation and policies on `dev-v4`

Document the new architecture, the responsibilities of each client and the
release plan. Align the branch’s documentation and policies with those
decisions. The owner decides when to start each later stage.

### Stage 2 — Create `/v4_common`

Use the `v2_common` directory layout as the template for a fresh `/v4_common`
root. Retain `_backups`, `_cache`, `_config`, `_credentials`, `_db` and `_logs`.
Use `_shared` for artwork resources. Leave the existing installation and
its contents untouched.

### Stage 3 — Database initialization

Create a new PostgreSQL instance for WebGUI and a new SQLite database for
Windows. Neither client may access, reuse, import, migrate or restore any
previous SPLINED database records. Index the existing music and artwork
directly. On restart, each client opens only its own v4 catalog.

### Stage 4 — Remove database sharing

Remove shared database access, synchronization and cross-client coordination.
Each client manages its own library index, settings, artwork choices and queues
and can operate with the other client absent.

### Stage 5 — Build the v4 WebGUI and Windows clients

Develop the new clients in `build/WEBGui` and `build/Windows`. Reuse working
source where it serves the v4 design. Deliver the full standalone workflow
from Setup and Artist Overview through artwork editing, album embedding and
COMP Reports.

### Stage 6 — Navidrome alignment

Use Navidrome’s indexed artist, album and recording relationships. Connect
scheduled imports, local artwork reuse and targeted refresh. Offer the optional
SPLINED plugin and demonstrate the [two-song example](#two-songs-one-finished-cover)
with and without it.

### Stage 7 — Copy Workflow 20 to create Workflow 21 for `dev-v4`

Leave Workflow 20 unchanged. Adapt the copy so the owner can select a
`dev-v4` revision or a draft targeting that branch for evaluation. Configure
WebGUI and Windows portable builds to identify their source, version and
artifacts. Keep evaluation separate from publication.

### Stage 8 — Client builds and testing

Run Workflow 21 to build and test WebGUI and Windows from the same
`dev-v4` revision. Use the same library on both clients. Compare how quickly
it opens, the albums shown for each artist and the finished artwork offered
in COMP. Try a local installation, a connected library and an offline restart.
Check the results in a player. Review Windows and the WebGUI desktop and
Apple profiles together.

### From development to release

When both clients are ready, commit their agreed version and evaluate that
revision together. With owner approval, promote `dev-v4` directly to `main`.
Publish separately from the approved production commit. The numeric release
tag, Windows packages and WebGUI image all identify that same source.
For example, `4.0.0` points directly to the approved commit on `main`
that already contains version 4.0.0. Preserve the release history.
