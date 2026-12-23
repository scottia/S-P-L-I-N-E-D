# SPLINED v4.0.0 design for Windows and WebGUI

**Draft for review · Proposed behavior · No implementation or version change**

Open either client, see the last indexed library immediately, and start working on art.
When Navidrome is available, import its library relationships on a schedule. A COMP
Report should be able to find a recording on an artist’s own album and offer the
finished local cover without another online search.

SPLINED keeps two full clients. Windows uses its own SQLite database. WebGUI uses
its own PostgreSQL database. Both support local library import without a server.
The optional SPLINED plugin for Navidrome can help with configuration and artwork
actions. Neither client needs the plugin, the other client, or a new central service.

[Stages](#delivery-stages) · [Import](#import-once-query-locally) · [COMP](#comp-matching-and-artwork-reuse) · [API](#api-integration) · [Plugin](#optional-splined-plugin-for-navidrome) · [Review decisions](#decisions-for-the-design-review)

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

Each stage can be evaluated separately. The plugin can proceed in parallel once
the client API and file safety rules are agreed.

| Stage | Windows and WebGUI work | Evidence to review before advancing |
| --- | --- | --- |
| 1. Establish the baseline | Capture current results from the Rust and Python indexers using the same disposable library. Map existing sharing, classification, COMP and write dependencies. | Compare actual owners, credit positions, album keys, COMP matches, file paths and request counts. Record timing for first usable view and report opening. |
| 2. Prove import coverage | Prototype read-only scheduled import into separate staging tables in SQLite and PostgreSQL. Compare API results with a consistent Navidrome database backup where available. Keep existing catalogs active. | Show which IDs, roles, paths and recording links survive each route. Explain every difference, including albums without release IDs. Choose the supported import route before replacing lookups. |
| 3. Serve the local index | Publish validated snapshots in each client's native database. Switch startup, Artist Overview, albums, search and COMP discovery to indexed reads. Keep standalone indexing available. | Identical fixtures yield equivalent associations. Cold launch works offline. Interrupted imports preserve prior results. Measure request reduction and latency against stage 1. |
| 4. Reuse finished artwork | Implement the COMP order below in both clients. Keep artist portraits, banners, covers, adjustments, upscaling, comparisons and embedding available independently. | An approved high-resolution image survives a restart and a second track on the same release. A fully evidenced local match makes zero automatic MusicBrainz requests. |
| 5. Protect writes and retire sharing | Prove file coordination, targeted refresh and migration before disabling cross-client database access. Migrate a copy of each client independently. | Race two clients on the same file, interrupt a write, recover queues and rehearse rollback. Confirm neither client requires the other database after cutover. |
| 6. Adapt the optional plugin | Offer installation from connection setup, administrator activation, scoped configuration and artwork handoff. Validate supported host capabilities on the target server. | Test absent, disabled, denied, incompatible and enabled plugin states. Basic import, search and artwork operations continue independently. |
| 7. Evaluate v4.0.0 | Prepare implementation PRs with separate native Windows and WebGUI validation. Reserve Workflow 20 for the owner's later evaluation of a chosen implementation revision. | Compare both installed clients on the same fixtures with and without Navidrome. Record the source revision, results, deviations and rollback outcome. |

## Import once, query locally

The [Windows adapter](../build/Windows/src/source/navidrome.rs) and
[WebGUI catalog](../build/WEBGui/webgui/catalog.py) already perform bounded,
artist-specific lookups. A scheduled import needs complete enumeration, including
performers who only appear on compilations. Repeating the existing per-artist
search for every artist would carry the current request volume into v4.

### Import sources and identity

The goal is to preserve Navidrome’s indexed relationships as supplied. Evaluate
two inputs against the same test library.

- **Database snapshot.** Read a consistent, authorized backup through a versioned
  reader. Import only the selected library records and relationships. Exclude
  accounts, credentials, sessions and listening history. Never open the live
  server database for writing. Reject unknown layouts before publication.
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

Keep existing local keys during migration. Quarantine ambiguous links, moved
files and regenerated server IDs for reconciliation. Never attach another
album’s history by title alone. Resolve explicit category overrides before
configured COMP paths. Keep artist grouping distinct from COMP matching.

### Refresh and recovery

1. Associate each import with a server, account scope, library mapping and
   generation. Deduplicate concurrent scheduled and manual requests. Keep the
   current view available while the next generation is staged.
2. Compare records by source key and relevant content. Apply changed rows only.
   Use a reliable change feed if demonstrated. Otherwise reconcile bounded pages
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

## Local file safety and migration

- Write approved local `artist.*`, `banner.*` and `cover.*` files according to
  existing format rules. Preserve existing `cover.webp` byte for byte. An
  explicit write can derive a separate static `cover.jpg`. Keep banners for
  players that read them. No client or plugin uploads artwork to Navidrome.
- Serialize cooperating writers per physical destination across mapped paths.
  Recheck file identity and the expected original digest under the lock, stage
  beside the target, verify, replace safely and read back. Reject stale requests.
  If reliable exclusion is unavailable, require an enforceable single writer
  or keep the share read-only. Test Windows and container paths to the
  same share. Independent database transactions cannot guard a common file.
- Preserve the release, album, track count, file and selected identity checks.
  Allow only approved embedded front artwork to change. Compare audio bytes,
  original ID3 version, text, ordered multivalues, custom frames, MusicBrainz
  fields and other pictures before replacement. Any unverifiable difference
  leaves the original untouched.
- Inventory shared SQLite access, PostgreSQL coordination, policy delivery and
  opposing-writer history independently. Back up local settings and databases,
  drain or pause jobs and prevent older writers running during cutover. Migrate
  into copies. Preserve provenance, category overrides and pending work. Report
  conflicts. Disable legacy sharing only after comparison and a recovery drill.
- Roll back by pausing new writes, retaining the audit trail and restoring the
  prior configuration and database snapshots. Reconcile actual file changes
  before resuming queues. Database rollback cannot undo completed media writes.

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

## Decisions for the design review

1. **Catalog authority.** Should a complete, scoped import establish ownership
   and credited appearances in connected mode? Current `ART-004` gives local
   evidence precedence and limits provider enrichment. Stage 2 should identify
   any facts the API cannot supply before choosing API, snapshot or both.
2. **Retiring database sharing.** Approve the proposed independent catalogs and
   decide how to display historical opposing-writer overrides and COMP transfers
   after cutover. Preserve recorded evidence while this is unresolved.
3. **Plugin scope.** Decide whether profile exchange and review handoff belong
   in the first evaluation or can follow the two clients. Neither is on the
   critical path for validating import and local COMP reuse.

### Review boundaries and evidence

The [operating contract](../AGENTS.md), [policy register](POLICY-REGISTER.md),
[source and test index](POLICY-INDEX.md) and [validation ledger](SCHEMA-VALIDATION.md)
govern the current release. This proposal changes none of them.

| Area | Current requirements to carry forward or review separately |
| --- | --- |
| Identity and authority | `ART-001..004`, `SAFE-001`, `LIFE-008` and `WEB-LIFE-008`. Review changes to [catalog ownership](catalog-authority.md) and [storage](storage-architecture-v2.md) before cutover. |
| Jobs and UI | `UI-001`, `LIFE-001..009` and `WEB-LIFE-001..009`. Apply the [lifecycle contract](../schema/lifecycle-policy.json) and [client guidance](lifecycle-policy.md) to slow, cancelled, repeated, stale and restarted work. |
| Presentation | `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `VISUAL-001..004` and `STATE-POLICY-001..004`. Preserve [media evidence](../schema/media-state-classification.json) separately from [configured indicators](../schema/media-classification-settings.json). |
| Artwork and settings | `AUDIO-INTEGRITY-001..006` and `GUARD-001..004`. Preserve the [COMP contract](../schema/comp-report-policy.json), [source rules](source-policies-range-types.md) and [user settings](config-v5-reference.md). Review any policy changes in their own PRs. |

Test with synthetic libraries containing duplicate titles, distinct releases,
ordered multi-artist credits, missing MBIDs, stale thumbnails and a large curated
report. Include a denied scan, a provider outage, a changed file during review
and a second client racing the first. Record results per client. Matching totals
alone cannot show that the correct recordings and covers were selected.

[Workflow 20](../.github/workflows/20-quick-portable-windows.yml) is for a later
owner-run evaluation of **both targets** using the implementation PR number and
`4.0.0` evaluation stamp. This design draft contains no buildable v4 change and
authorizes no policy revision, migration, merge, promotion or release.
