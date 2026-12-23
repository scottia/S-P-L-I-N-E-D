# Artist COMP report policy

> **SPLINED v4 · Stage 1 · Pending owner review on `dev-v4`.** This is a development requirement. The shipped clients still implement v3.
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

## Local discovery and selection

Apply `ART-004`, `SAFE-001`, `VISUAL-003`, `LIFE-004..009`,
`WEB-LIFE-004..009` and `AUDIO-INTEGRITY-001..006`. Follow the
[COMP sequence](splined-v4-design.md#comp-matching-and-artwork-reuse)
and [independent catalog](catalog-authority.md). Use the selected Artist,
indexed credits, recording and Album relationships from the current
installation. Use imported Navidrome relationships where available.
Show existing artwork and reuse verified local or approved finished images
before remote discovery. Preserve the chosen release and artwork throughout
review and embedding. The selected Artist stays in focus for a multi-Artist
track. Each COMP target is an individual EMBED Comp operation.

## Local policy and batch pinning

Keep the reviewed seed, validation of local settings and intentional edits.
Windows uses its validated local policy or compiled default. WebGUI uses
its own validated PostgreSQL revision or seeds its fresh installation from
the packaged contract. Credentials stay outside the policy. A new revision
must validate before activation. Pin one immutable policy revision across all
Album requests of a LAUNCH COMP operation through its last track. Pin a
direct action for its duration. A later operation can use a newly validated
revision.

Remove mirror startup and refresh, peer revision checks, opposing states,
publication, SWAP COMP and transfer via SAVE COMP. Preserve verified local
repair and saving. The [executable COMP contract](../schema/comp-report-policy.json)
remains the v3 input. [Field and validator changes](SCHEMA-VALIDATION.md#comp)
require a later protected review before activation. The Windows
[reader](../build/Windows/src/comp_report_policy.rs) and WebGUI
[reader](../build/WEBGui/webgui/comp_report_policy.py) must continue rejecting
invalid thresholds, incomplete ordering, missing outcomes and disabled pinning.

## Track and Album presentation

Use `classification.track_rows` for functional evidence. Preserve verified
evidence during loading. Windows `compilation_report_track_status` and
`comp_report_policy::resolve_track_state` and WebGUI `Catalog.comp_track_status`
and `displayedCompTrackStatus` must project the result through that client's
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
Artist-name results, applies both the
provider threshold and local normalized-name threshold, then constrains all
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

## Existing artwork, completion and local verification

Existing embedded artwork is displayed before remote candidates and remains a
valid reuse choice while identity is pending. Reusing its pixels does not mark
the track authoritative until required Artist and Recording identity is valid.

Each requested track ends as exactly one batch classification:

- `completed` — verified artwork and authoritative completion evidence;
- `unresolved` — usable verified artwork may exist, but authoritative identity
  is still incomplete; or
- `failed` — the requested write or verification did not complete.

After every track, refresh from the client's durable evidence. Verify target,
preferred size, image readback and exact audio and non-picture preservation
before publishing local success. A successful image write with unresolved
identity stays unresolved. Reject stale or duplicate decisions. Keep failed
and unresolved results available for review. Verified completion requires
authoritative Artist and Recording identity. No tag repair or cross-client
event may establish completion.
