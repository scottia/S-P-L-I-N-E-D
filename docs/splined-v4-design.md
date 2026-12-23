# SPLINED v4.0.0 · Windows and WebGUI

**Open your library, pick an artist and work on the artwork.** SPLINED brings
together the images you already have, the tools to improve them and the
sources you choose to search. A cover you finish once is available wherever
that album’s recordings appear in your library.

Both clients offer the full experience. Connect to Navidrome or choose local
music folders. Keep using your preferred players. The SPLINED plugin for
Navidrome is optional.

[Library](#what-changes-for-the-user) · [COMP Report](#comp-matching-and-artwork-reuse) · [Architecture](#import-once-query-locally) · [Plugin](#optional-splined-plugin-for-navidrome) · [Delivery](#delivery-stages)

## What changes for the user

On first launch, offer **Connect to Navidrome** and **Use local files**.
With Navidrome, sign in, select accessible libraries and map them to music
folders. For standalone use, choose the folders directly. Select curated
compilation folders and set up any additional artwork providers you want.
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
Neither needs access to the other’s database, settings or queue.

### Refresh and recovery

Keep the last complete view available during a refresh. Update affected
albums, tracks and images together. Respect changes in library access.
A missing folder or interrupted import should never empty the catalog.
Check local banners independently of portraits.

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
themes and display profiles stay private.

### Proposed handoff for review

The goal is to choose an artist or album in Navidrome and open that item’s
artwork in SPLINED. SPLINED presents the images and asks what to save.
The available entry point in Navidrome remains an open design question.

A paired installation could receive the library and item IDs, open an
artwork review and return its status. The client resolves the local file.
A desktop user can also import a profile and open the item directly without
running a background service.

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

**Import choice.** Compare the API’s artist roles, recording links, paths
and albums without release IDs with a read-only Navidrome export of the same
sample library. Prefer credential-only setup where it supplies the needed
relationships. Import only the selected music library information.

**One folder, one notification.** Twenty track changes in one album folder
need one refresh target. Use the mapped library ID and relative folder where
supported. Otherwise allow the regular server scan to pick up the changes.
If a notification fails, retry only the notification. Never repeat the embed.

## Delivery stages

### Stage 1 — Product design

Agree on the experience, architecture and sequence here. Each later stage
starts with the owner’s decision to proceed.

### Stage 2 — Storage Architecture v4

Setup gives each installation its own `/v4_common` home for settings,
credentials, catalog, cache, logs, backups and artwork resources.

### Stage 3 — Database initialization

Create each client’s catalog independently. Index the music and existing
artwork from scratch. Reopen the same installation’s catalog on restart.

### Stage 4 — Independent operation

Run either client alone. Library access, artwork choices and queues work
without shared database access or coordination between clients.

### Stage 5 — SPLINED client development

Deliver the full standalone experience in Windows and WebGUI, from selecting
an artist through saving a cover and finishing a COMP Report.

### Stage 6 — Navidrome alignment

Connect library import, scheduled updates, local artwork reuse and optional
plugin access. Demonstrate the [two-song example](#two-songs-one-finished-cover)
with and without the plugin.

### Stage 7 — Workflow 21

Prepare owner-run evaluation builds of both clients from the same
`dev-v4` revision.

### Stage 8 — Client builds and testing

Use the same library on both clients. Compare how quickly it opens, the albums
shown for each artist and the finished artwork offered in COMP. Try a local
installation, a connected library and an offline restart. Check the results
in a player. Review Windows and the WebGUI desktop and Apple profiles.

### From development to release

When both clients are ready, commit their agreed version and evaluate that
revision together. With owner approval, promote `dev-v4` directly to `main`.
Publish separately from the approved production commit. The numeric release
tag, Windows packages and WebGUI image all identify that same source.
