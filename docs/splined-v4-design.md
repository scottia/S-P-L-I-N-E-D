# SPLINED v4.0.0 design for Windows and WebGUI

**Stage 1 · Draft #511 against `dev-v4` · Owner review pending**

The owner selected the v4 direction and the sequence below. This PR proposes
its governing text. [Contract draft #512](https://github.com/scottia/S-P-L-I-N-E-D/pull/512)
is reviewed separately. Neither draft activates the new rules on the base.
[Three v3 inventories](SCHEMA-VALIDATION.md#required-protected-contract-changes)
remain unchanged pending validator and rendering test alignment.
Only Stage 1 is authorized. Keep v3 maintenance on `dev` and production on `main`.

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Open either client, see the last indexed library immediately, and start working on art.
When Navidrome is available, import its library relationships on a schedule. A COMP
Report should be able to find a recording on an artist’s own album and offer the
finished local cover without another online search.

SPLINED keeps two full clients. Windows uses its own SQLite database. WebGUI uses
its own PostgreSQL database. Both support local library import without Navidrome.
The optional SPLINED plugin for Navidrome can help with configuration and artwork
actions. Neither client needs the plugin, the other client, or a new central service.

[Stages](#delivery-stages) · [Import](#import-once-query-locally) · [COMP](#comp-matching-and-artwork-reuse) · [API](#api-integration) · [Plugin](#optional-splined-plugin-for-navidrome) · [Acceptance](#stage-8--client-builds-and-testing)

## What changes for the user

| Operation | Proposed experience in both clients |
| --- | --- |
| First run | Offer a Navidrome connection first. Show accessible libraries and map each to its local media root. Offer standalone local import on the same screen. |
| Returning to the library | Show the last complete local index and its age. Refresh in the background on schedule or on request. Keep working during an outage. |
| Opening an artist | Read indexed owners, appearances, credits and available artwork locally. Fetch optional enrichment only when needed. |
| Opening a COMP Report | Show existing artwork first. Explain the matched recording, source album and image quality. Leave ambiguous versions for review. |
| Saving art | Verify the local write, update the current client immediately, then request a targeted server refresh where supported. Show refresh failures separately. |
| Using another client | Pick up changed library evidence on its next refresh. Each client keeps its own queues, settings, decisions and audit history. |

Both clients see **library and artwork changes** after refresh. Each verifies its
own work. In standalone mode the existing local indexer supplies the same views.
An outage keeps the last good import active until the user reconnects or chooses
to change modes.

## Delivery stages

The accepted functional reference is [3.0.56](https://github.com/scottia/S-P-L-I-N-E-D/releases/tag/3.0.56).
The owner created `dev-v4` from `main`. It is the sole v4 development base.
Every stage below needs its own owner authorization before work starts.
Paths identify current implementation seams, including code to retire.
The [source and test map](POLICY-INDEX.md) identifies the consumers on each platform.

### Stage 1 — Documentation, policy and release management

Retarget #511, preserve the initial design history and establish v4
[branch governance](../AGENTS.md), the [policy register](POLICY-REGISTER.md)
and [release procedure](release-management-v4.md). Inspect source and workflow
dependencies without changing them. Validate references and canonical contracts
against the unchanged validators. Record conflicts and exact revisions in the
[ledger](SCHEMA-VALIDATION.md) and linked drafts. Acceptance requires owner
review of policy differences and test gaps. Stop here before implementation.

### Stage 2 — Storage Architecture v4

Apply the [storage disposition](storage-architecture-v4.md) to
[storage-paths.json](../build/WEBGui/webgui/storage-paths.json),
[storage.rs](../build/Windows/src/storage.rs) and [storage.py](../build/WEBGui/webgui/storage.py).
Align Setup, resource cleanup and both Compose variants. Deliver root resolution
and defaults under `/v4_common`. Verify new and repeat setups, path names,
permissions and absence of obsolete resources. A populated v2 installation
must remain untouched and invisible to v4.

### Stage 3 — Database initialization

Use the [independent database contract](catalog-authority.md) to define clean
[SQLite DDL](../schema/media.sql) and [PostgreSQL startup](../build/WEBGui/webgui/database.py).
Start each client alone with a fresh database, with no tables, records or
credentials sourced from any previous SPLINED installation. Validate creation,
restart of that same v4 installation and fresh indexing of existing media.
A previous, foreign or ambiguous database target must stop setup before access.

### Stage 4 — Database sharing removal

Follow the [removal inventory](catalog-authority.md#stage-4-removal-inventory).
Remove obsolete settings, schema dependencies, routes, tasks, jobs, mirrors,
coordination records, SNAP and opposing presentation in both clients. Inventory
remaining callers, SQL, help and tests. Show no access to a peer or legacy
database at startup, refresh, write, failure, idle or shutdown. Per-write
verification remains mandatory. No cross-client locks or writer arbitration.

### Stage 5 — SPLINED v4 client development

Continue in [Windows](../build/Windows/) and [WebGUI](../build/WEBGui/).
Connect Setup, settings, credentials, native queues and views to the independent
stores. Retain approved 3.0.56 features including Artist Overview, Artist Art,
Album Artwork, staging, COMP, adjustments and the existing display profiles.
Align packaging and versions using the [version inventory](release-management-v4.md#version-inventory).
Exercise both standalone paths without server credentials. Verify independent
jobs, error recovery, user selections and classification against recorded evidence.

### Stage 6 — Navidrome alignment

Use the import, COMP, API and optional plugin sections below. Deliver scoped
scheduled indexing, standalone operation, provider fallback and deferred targeted
refresh. Validate a curated album without a release MBID, distinct artist roles,
reused full-quality images, offline recovery and absent or disabled plugin.
Compare source IDs and relationships on both clients. A resolved local match
makes zero automatic MusicBrainz requests.

### Stage 7 — Workflow 21 creation

Copy [Workflow 20](../.github/workflows/20-quick-portable-windows.yml) for
`dev-v4`. Preserve the original. Adapt the resolver, evaluation stamp, build,
candidate, validation and artifact paths in the [workflow map](release-management-v4.md#workflow-21).
Obtain separate authorization for registration. Prove manual selection of an
exact branch or PR revision, Windows portable and WebGUI targets, reproducible
source identification and rejection of v3, wrong-base and stale candidates.
Verify absence of production tag, publication or promotion permissions in use.

### Stage 8 — Client builds and testing

Use Workflow 21 for both targets at one exact `dev-v4` revision. Evaluate an
implementation PR when applicable. Repeat acceptance on the committed,
versioned candidate before promotion. Keep a per-client report with test inputs,
expected and observed results, timings, request counts, artifacts and provenance.

| Test set | Required evidence |
| --- | --- |
| Installation | Clean Windows and Docker Setup, distinct credentials and `/v4_common` resources, native database restart, no discovery or reuse of prior records, unchanged v2 files. |
| Catalog | Standalone and authenticated import, permissions, duplicate names and titles, multiple releases, role order, missing MBIDs, interrupted imports, offline restart and recovery. Compare actual edges, paths, selections and artwork, not totals alone. |
| Artwork | Local portrait, banner and cover discovery, provider search, adjustments, upscaling, WebP preservation, controlled readback, staged and failed writes with original tags and audio intact. Include a file changed during review. |
| COMP and queues | Distinct editions, reused art, large reports, unresolved IDs, single-track verification, cancellation, double activation, superseded responses, restart and final-track completion. No replay after a failed refresh. |
| Presentation | Native Windows behavior and WebGUI desktop and Apple profiles. Verify theme, navigation, controls, focus, independent evidence, ranks, colors, dots, banners and frames through refresh. |
| Integration | With and without the optional plugin, scoped profile overrides, denied scans, provider outages, cache invalidation, bounded retry and plugin deactivation. |
| Distribution | Match source revision, application versions, package identities, checksums, image labels, tests and owner decisions. A successful evaluation alone cannot authorize promotion or publication. |

Use disposable fixtures with stale thumbnails and changed files. Compare startup and report latency with 3.0.56 on
equivalent media. Report deviations for owner acceptance. Never claim installed
parity from a schema check or Windows advisory.

## Import once, query locally

The [Windows adapter](../build/Windows/src/source/navidrome.rs) and
[WebGUI catalog](../build/WEBGui/webgui/catalog.py) already perform bounded,
artist-specific lookups. A scheduled import needs complete enumeration, including
performers who only appear on compilations. Repeating the existing per-artist
search for every artist would carry the current request volume into v4.

### Import sources and identity

The goal is to preserve Navidrome’s indexed relationships as supplied. Evaluate
two inputs against the same test library.

- **Navidrome database only.** Read a consistent, authorized export through a versioned
  reader. Import only the selected library records and relationships. Exclude
  accounts, credentials, sessions and listening history. Never open the live
  server database for writing. Reject unknown layouts before publication.
  This route excludes all previous SPLINED databases and backups.
- **Authenticated API.** Page the accessible catalog using the existing client
  connections. Prefer this for credential-only setup when coverage is sufficient.
  Record missing fields explicitly. Use bounded detail reads for gaps. If a role
  or recording relationship cannot be proven, leave it unresolved.

Keep one local album key per distinct album in each database. Map the source
server, library, entity type and Navidrome ID to that key. Store release, release
group, artist and recording MBIDs separately when available. Keep curated albums distinct
even when several have no release MBID. Preserve ordered credits,
physical ownership, appearances, track IDs, disc and track positions, relative
paths, artwork references and source provenance. A display name is never a key.

Keep keys created by this v4 installation stable across refreshes. Leave
ambiguous links, moved files and regenerated server IDs unresolved. Never attach another
album’s history by title alone. Resolve explicit category overrides before
configured COMP paths. Keep artist grouping distinct from COMP matching.

### Refresh and recovery

1. Associate each import with a server, account scope, library mapping and
   generation. Deduplicate concurrent scheduled and manual requests. Keep the
   current view available while the next generation is staged.
2. Compare records by source key and relevant content. Apply changed rows only.
   Use a reliable change feed if demonstrated. Otherwise compare bounded pages
   and periodically verify the full inventory. A scan timestamp alone cannot
   enumerate edits or deletions.
3. Validate pagination, scan stability, access scope, duplicate IDs, references
   and path containment before publishing atomically. Discard interrupted or
   stale generations. A permission loss, missing mount or partial page cannot
   authorize a deletion. Hide revoked content from the affected account.
4. Retain the last good generation, settings, manual decisions, queues and
   verified artwork history. Recheck changed files before reusing that evidence.
   Invalidate affected thumbnails and Overview cards only. Keep banners on a
   separate local file check even if the server's portrait is unchanged.

## COMP matching and artwork reuse

| Order | Evidence | Decision |
| --- | --- | --- |
| 1. Existing artist album family | Search indexed recordings and credited artists across the library, including appearances outside the current compilation. | Prefer a verified recording and artist association. Keep studio, live, remix and alternate release choices distinct. |
| 2. Previously approved album artwork | Resolve the selected release to the actual finished, adjusted or upscaled local image. | Check that the file still matches the approval. Use the original pixels for preparation. Display thumbnails are previews only. |
| 3. Existing verified COMP artwork | Check verified writes for the same recording, artist and compatible release. | Offer a valid existing image with its provenance and dimensions. Verify the destination track independently. |
| 4. Persistent association cache | Read previously validated recording and release links from this client's database. | Recheck against current identity and file evidence. A valid link can lead back to a finished local image. Expire stale associations. |
| 5. MusicBrainz | Resolve missing identity evidence or honor an explicit search. | Coalesce identical requests, batch exact recording IDs where supported, back off on service errors and keep unresolved items visible. |

For example, two different recordings on one artist album can each appear on
separate curated compilations. After identifying the second recording’s release,
reuse the finished album cover. The first recording’s verification belongs to the
first track. When several editions remain plausible, show the alternatives and
retain the operator’s pinned choice through preparation and verification.

Preserve the existing COMP ranking bands, policy revision and single-track write
semantics. Existing artwork can be useful while identity is pending. Completion
still requires the governing identity evidence and a verified write at the
configured preferred size. A scan, thumbnail or cache hit cannot establish it.

## API integration

Keep catalog import and post-write notification separate. The following calls
are documented in the [Navidrome Subsonic API](https://www.navidrome.org/docs/developers/subsonic-api/).
Check support and permissions against the connected server before enabling a feature.
Keep authenticated calls in the WebGUI backend or the Windows client. Strip
credentials and signed query strings from logs.

| Purpose | Endpoint or operation | Client behavior |
| --- | --- | --- |
| Connection and scope | `ping`, `getOpenSubsonicExtensions`, `getMusicFolders` | Test credentials and discover accessible libraries. Keep credentials in each client's existing credential store. |
| Catalog import | `search3` with an empty `query`, paged `songCount` and `songOffset` | Read tracks in bounded pages. Suppress unneeded result types. Preserve IDs and roles returned. Never infer album ownership from all contributors. |
| Missing detail | `getAlbumList2`, `getAlbum`, `getArtist`, `getSong` | Resolve specific gaps by ID. Avoid per-track requests when the indexed response is sufficient. |
| Optional presentation | `getArtistInfo2`, `getCoverArt` | Cache enrichment separately. Fetch changed previews using the returned artwork reference. Keep full-resolution local art available. |
| Post-write refresh | `startScan` with one or more `target=<library ID>:<relative folder>` parameters | Send only verified, mapped folders. Require server support and administrator permission. Otherwise defer to the normal server scan. |
| Scan observation | `getScanStatus` | Bound checks to outstanding work and back off. Confirm the affected library data on refresh. An accepted request alone does not prove a specific file was indexed. |

Adapt the separation in Navtagger v15.8.5's `_notify_navidrome_album_changes`.
It invokes the native scan command through the Docker API. Reuse the folder
mapping, deduplication, deferred notification and bounded retry logic. Use the
authenticated server endpoints for the proposed clients. No Docker socket,
Beets installation, tag editing or renaming is required.

For a 20-track batch in one album folder, collect one refresh target after
verified changes. Encode paths as request parameters and derive the library ID
from the mapping. Reject unmapped roots, traversal and ambiguous targets. Never
send an empty target list as an unrestricted scan. A failed notification retries
only the refresh. It must never replay an embed.

## Individual artwork verification

- Write approved local `artist.*`, `banner.*` and `cover.*` files according to
  existing format rules. Preserve existing `cover.webp` byte for byte. An
  explicit write can derive a separate static `cover.jpg`. Keep banners for
  players that read them. No client or plugin uploads artwork to Navidrome.
- Recheck the selected media and artwork before publication. Stage and verify
  the individual operation. Reject stale input and preserve the original on
  failure. Neither client coordinates a writer in the other client.
- Preserve the release, album, track count, file and selected identity checks.
  Allow only approved embedded front artwork to change. Compare audio bytes,
  original ID3 version, text, ordered multivalues, custom frames, MusicBrainz
  fields and other pictures before replacement. Any unverifiable difference
  leaves the original untouched.
- Reuse approvals recorded by the current client only. Existing physical
  artwork can be rediscovered and verified on a fresh index. No previous
  SPLINED record, decision, queue or database backup supplies evidence.

## Optional SPLINED plugin for Navidrome

After a credential test, offer an explanation, scope preview and installation
instructions. Let the server administrator install and activate the package.
Declining leaves both clients fully functional. Keep server credentials and
provider secrets out of the package, exported settings and logs.

The [Navidrome plugin interface](https://github.com/navidrome/navidrome/blob/v0.66.0/plugins/README.md)
documents `subsonicapi_call` for scoped internal reads, `matcher_matchsongs` for
candidate discovery, and `nd_get_artist_images` and `nd_get_album_images` for
metadata agents. Match suggestions require the same evidence checks as client
searches. Agent image URLs cannot authorize a write. Request only the permissions
needed for the enabled features.

### Proposed handoff for review

The following are **proposed SPLINED operations**. The example HTTP routes would
belong to an explicitly paired SPLINED host. They require new work on the
SPLINED side. Prove a supported way to launch a review from the Navidrome interface separately.
Do not assume a plugin can change the native thumbnail editor.

| Proposed operation | Request and result |
| --- | --- |
| `PUT /api/v4/plugin/profile` | The administrator publishes a versioned operational profile for a specific server and library. Validate scope, show changes and retain the last accepted revision. |
| `POST /api/v4/artwork/reviews` | Send an authorized server, library, entity type, entity ID, art kind and request ID. Resolve the path locally. Return the same review ID on a retry. |
| `GET /api/v4/artwork/reviews/{id}` | Return the requesting user's review and refresh status. Require an explicit artwork choice and approval in SPLINED before any write. |

Use authenticated, encrypted requests restricted to the paired destination.
Check each user's library access and separate profile administration from review rights. Reject
raw file paths, arbitrary commands, out-of-scope IDs and stale revisions. For a
desktop installation without a reachable host, allow an exported profile and
open the item in the client. No always-on Windows listener is required. If the
host lacks a supported UI entry point, keep the action in SPLINED.

A proposed `splined-plugin.toml` profile can define curated COMP paths relative
to each library, enabled art types, provider order and preferred sizes. Map these
keys to supported plugin configuration. Show each effective value and its source.

For a paired library, apply **explicit active plugin value → local user setting
→ built-in default**. Preserve explicit `false`. An omitted key inherits the local value.
Keep local paths, credentials, display profiles and themes private to each client.
Pin the effective revision for an active job. Deactivation restores local choices
for new work. Never rewrite `navidrome.toml` or relax file safety through a profile.

## Review boundaries

[Catalog identity](catalog-authority.md) and [lifecycle](lifecycle-policy.md)
apply `ART-001..004`, `SAFE-001`, `UI-001`, `LIFE-001..009` and `WEB-LIFE-001..009`.
[Media State](../schema/media-state-classification.json) supplies evidence,
[Media Classification](../schema/media-classification-settings.json) supplies
presentation under `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `VISUAL-001..004`
and `STATE-POLICY-001..004`. [COMP](../schema/comp-report-policy.json),
[lifecycle](../schema/lifecycle-policy.json) and [settings](../schema/settings-ui.json)
remain subject to `AUDIO-INTEGRITY-001..006` and `GUARD-001..004` where applicable.
Links show the contracts at the reader's revision. Compare the separate policy
draft before assuming v4 semantics. Keep [provider ranges and source controls](source-policies-range-types.md)
and [Config v5](config-v5-reference.md) subject to their v4 scope. Use
[Storage Architecture v2](storage-architecture-v2.md) only to trace the
origin of preserved naming and resource purposes. No build, dispatch, version change or
release is part of this review.
