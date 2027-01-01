# Artist COMP report policy

> **SPLINED 4.0.6** · [Source and release history](release-management-v4.md#recorded-406-lineage)
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## Local discovery and selection

Apply `ART-004`, `SAFE-001`, `VISUAL-003`, `LIFE-004..009`,
`WEB-LIFE-004..009` and `AUDIO-INTEGRITY-001..006`. Start with the
[selected Artist and scoped catalog](catalog-authority.md). Keep distinct
recordings, artist credits, physical files and album relationships. A
selected release supplies artwork only. Never rewrite recording, release,
artist or other tags. Each COMP target receives its own verification.

## WebGUI discovery

In 4.0.6 the Artist Overview and Fallback reports share the following
discovery controls. Follow the [implementation map](POLICY-INDEX.md#catalog-and-discovery-paths)
for differences between Windows and WebGUI.

1. **Open the report.** All Tracks includes every track. Cover Match compares
   the embedded front with the compilation's physical `cover.*`. Size alone
   cannot prove a match. Reset Matches returns selected matches to Needs Art
   without rewriting the file. The initial local count does not authorize a
   save or an online song search.
2. **Check local sources.** With Navidrome connected, the imported directory
   supplies scope, identities and paths. The live request retrieves relevant
   songs. SPLINED checks the mapped files and local evidence. Local Matches
   can offer eligible Artist Album covers and previously verified individual
   artwork. A title variant offered for review does not merge Recording IDs.
   A failed live request is distinct from a completed scan with zero matches.
3. **Choose the search.** Launch Review works through applicable Needs Art
   tracks and can pause at a local match. Explicit Find Artwork on a track
   can also show song editions beside a local match. If song discovery yields
   no useful choice, a linked album can still supply candidate artwork.
4. **Check enabled sources.** After the live check, search iTunes by artist
   and song. Check returned credits and title against the original. Where
   applicable a second US query can seek an Artist release. A usable iTunes
   offer ends that song lookup. With no offer, Last.fm can suggest an album
   from matching song metadata. Use MusicBrainz for remaining discovery,
   required identifiers or explicit searches. A provider hint cannot establish
   authoritative identity.
5. **Review editions.** The [song chooser](../build/WEBGui/webgui/comp_songs.py)
   keeps up to 50 editions across the US and optional manual NL search.
   Artist Releases appear first, followed by Soundtracks, Various Artists
   and Live / Compilations. Review version and duration labels. Page through
   up to ten distinct picture URLs at a time. The number of usable pictures
   can be smaller than the number of editions. Find album artwork searches
   applicable sources for the selected album.
6. **Recover or edit.** An exhausted MusicBrainz 503 can leave usable
   candidates and a Retry control together. Retain available results and
   distinguish retrying candidate sources from requesting MusicBrainz.
   Editing an existing picture or embedding an approved choice does not
   itself request a new identity search. Preferred Album on the selected
   image preserves fitment, adjustments, upscale and the prepared thumbnail.
   STOP cancels further work. An already dispatched request can finish
   without gaining authority over a new selection.

## Local policy and batch pinning

[Windows](../build/Windows/src/comp_report_policy.rs) loads its validated
local policy or compiled default. [WebGUI](../build/WEBGui/webgui/comp_report_policy.py)
uses its own validated PostgreSQL revision and packaged seed. Validate
thresholds, ordering and outcomes. Pin a revision through the final track
of a batch and for the duration of a direct action. Apply a newer validated
revision to a subsequent operation. Keep credentials outside the policy.

The [protected reference](../schema/comp-report-policy.json) retains v3
coordination fields. The [ledger](SCHEMA-VALIDATION.md#comp) describes
the packaged differences. Save COMP is local. No mirror, SWAP, transfer
or peer publication supplies completion.

## Track and Album presentation

Use `classification.track_rows` for functional evidence. Preserve verified
evidence during loading. On Windows follow [`compilation_report_track_status`](../build/Windows/src/main.rs)
and [`track_state_for_condition`](../build/Windows/src/comp_report_policy.rs).
On WebGUI follow [`Catalog.comp_track_status`](../build/WEBGui/webgui/catalog.py)
and [`displayedCompTrackStatus`](../build/WEBGui/webgui/static/app.js).
Both must project the result through the client's
[Media Classification settings](media-classification-settings.md). Keep
pending, mismatch, error and completion distinct. Preserve separate Album
name, frame, banner, dot and Track controls. Remove peer conditions from each.

## Artist identity and aliases

`artist_identity` owns:

- `credit_separators` for multi-Artist credits such as `Artist A/Artist B`,
  semicolon, `feat.`, `featuring`, `with`, and `vs.`;
- normalization of Unicode, case, whitespace, leading symbols such as `*`, the
  leading article `the`, and the `&`/`and` equivalence;
- selected-Artist precedence, so a report opened for `*NSYNC` keeps `*NSYNC`
  focused for a track credited `*NSYNC/Gloria Estefan`;
- local name/alias similarity thresholds; and
- bounded MusicBrainz Artist-name recovery when embedded Artist IDs are absent,
  invalid, or point to another Artist.

A stale or missing embedded Artist ID is not an immediate terminal failure.
When local evidence is insufficient, SPLINED searches bounded MusicBrainz
Artist-name results, applies both the provider threshold and local normalized-name threshold, then constrains all
Recording searches to the recovered Artist ID.

## Recording search and displayed results

`recording_search` defines the minimum fuzzy score, exact and related-Work
scores, maximum score for a non-exact Recording, result limit, and bounded
detail lookups. `result_grouping` defines descending percentage bands and the
display order of Album, Single, EP, Soundtrack, Compilation, Broadcast, and
Other official release families.

An exact tagged Recording remains authoritative. Same-Artist title and related
Work results remain visibly lower-ranked alternatives and do not silently
replace the tagged Recording identity.

## Artwork completion and identity

Track two questions independently. Was the approved front picture verified
on the intended track? Is there authoritative evidence for the Recording
and credited Artists?

| Evidence | WebGUI result | Authority for another track |
| --- | --- | --- |
| Matching artwork digest, configured dimensions and independently verified identity | Artwork can be complete. A verified artwork-only edit can retain valid credits and update the digest. | Recheck source, current file, recording and full credits before reuse. |
| Operator accepts a picture and verification succeeds without independent identity | The artwork task can be complete or green. The record can carry `operator-accepted-existing-artwork` with blank identity fields. | Acceptance alone cannot verify identity or qualify the picture as a verified individual source. |
| Candidate, title variant, unresolved identity or a preview without an accepted write | Available for review. No automatic credit changes. | Suggestions alone confer no authority. |
| Failed write, failed verification or stale decision | Do not claim a new successful embed. Keep the failure available for review. | No new verified evidence. |

A Navidrome relationship can support local matching without certifying an MBID.
Check local corroboration independently. Do not infer it from a green row,
a preferred size or the fact that two covers differ. Distinguish an unresolved
identity from a failed picture write when reading batch totals.

The [authoritative-ID requirement](SCHEMA-VALIDATION.md#comp) remains an open
contract question. Preserve per-track staging, audio and non-picture checks,
the configured preferred square size and actual picture readback. Refresh
the local status from saved evidence. Do not infer completion from staging.
