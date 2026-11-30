# Artist and Album state classification policy

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `STATE-POLICY-001..004`, `VISUAL-001..004`, `LIFE-006`, `GUARD-001..004`; [canonical media-state contract](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), and [lifecycle](../schema/lifecycle-policy.json).

The owner-approved Artist/Album name colors and dot priorities are governed by
[POLICY-REGISTER.md](POLICY-REGISTER.md). This page describes runtime policy
delivery and persistence; it does not establish another policy authority.

SPLINED uses one JSON policy schema for Artist and Album file-list name colors, independent Album status dots, database-monitor presentation, and opposing-application Album-card presentation. WebGUI stores the policy in a revisioned PostgreSQL row. Windows uses validated local policy or the authorized and validated PostgreSQL snapshot as described below.

## Where the policy is loaded

The checked-in [canonical media-state JSON](../schema/media-state-classification.json) is the built-in default. Windows portable and Store packages do not install a separate policy file beside the executable. WebGUI seeds the singleton `media_state_classification_policy` PostgreSQL row during database migration.

Windows SQLite storage mode and optional PostgreSQL artwork coordination are independent:

- **Local SQLite without PostgreSQL coordination:** load the validated credential-directory `media-state-classification.json` when present; otherwise use the built-in default. Setup does not create an external shared-policy file for this standalone mode.
- **Shared SQLite without PostgreSQL coordination:** Setup Save creates or adopts the editable local policy in the selected Provider Credential Directory.
- **Local or shared SQLite with PostgreSQL coordination:** the validated local policy (or built-in default when no local file exists) remains active until authorization, connection and policy validation succeed. The validated PostgreSQL media-state snapshot then activates directly in memory. The PostgreSQL operation neither reads nor writes a local media-state policy mirror. COMP policy delivery and mirroring remain separate.

Setup must not silently overwrite an unrelated local policy or credential. Never put credentials, media paths, or database URLs in the policy. The optional `album-coordination.json` contains connection credentials, not classification rules.

The v2 classification removes white Artist/Album names. Recognized v1 policies are normalized to v2 while retaining their applicable custom palette, database-monitor and override-presentation settings. WebGUI persists its validated migration as a PostgreSQL revision; Windows validates PostgreSQL snapshots before activation without mirroring the media-state JSON locally.

PostgreSQL coordination checks run in the background; unvalidated or unauthorized snapshots never supersede the validated local fallback. Media-state classification does not require a network request during rendering. COMP decisions retain their own revision-pinning requirements.

Use **Settings → Advanced ON → Connections → Artist & Album State Policy · JSON** to edit the policy. Without active PostgreSQL policy authority, Windows uses the local policy path. When saving to PostgreSQL, the returned validated snapshot and revision activate in memory only after the database write succeeds; a failed write or invalid result must not activate a new policy. WebGUI saves its revision transactionally. Policy loaders reject invalid schema, rank, default and color definitions.

## Standalone and coordinated installations

The same approved classification rules apply in every supported topology. SQLite storage and journal mode remain controlled by `scan.sqlite_shared`; optional cross-client coordination is controlled independently by `scan.postgres_coordination`. PostgreSQL may supply the authorized active media-state revision and opposing artwork provenance, but never supersedes Windows SQLite ownership of designated synchronized catalog fields.

The policy synchronizes definitions, priorities, labels, and colors. It does not copy a database or manufacture artwork evidence. Album override provenance identifies the last verified writer. COMP SWAP/SAVE is a distinct presentation transfer tied to a verified track-write event and revision; it does not change the original writer or artwork digest. Artwork-source provenance remains independent of either presentation decision. See [catalog authority](catalog-authority.md) and [COMP report policy](comp-report-policy.md).

Windows currently uses local catalog and validation evidence plus mirrored
writer coordination. Its COMP coordination projection also restores local
completion state after index reload; unchanged accepted coordination revisions
are intended to avoid redundant report publication and audio reads. Verified
artwork dimensions and authoritative COMP identity/completion are independent
requirements. The receiving-path completion concern and the difference in
Album validation evidence sources are recorded in the [validation ledger](SCHEMA-VALIDATION.md#november-30-2026--independent-canonical-policy-consumption-assessment).
The shared classifier does not obtain that evidence by reading the policy
JSON. See [catalog authority](catalog-authority.md) for the observed transport;
a shared status-only database protocol or mandatory per-Album read trigger is
not specified by these documents.

## Database connection badge

`database_monitor` maps backend names and connection states to badge labels and
semantic colors. It does not decide database health. The default badge-monitor
interval is 180 seconds, configured by `database_monitor.poll_seconds`; launch,
Test or Save and manual retry have their own check triggers. This interval
is not the artwork-writer coordination polling interval.

- Green: the configured connection validated.
- Yellow: the connection is available to configure but is missing or invalid.
- Red: the configured connection check failed.
- `Current`: standalone Windows SQLite, where shared monitoring is not enabled.

The compact badge in **Selected Artwork** is clickable only while yellow or
red. Clicking it clears the cached result and performs one immediate re-check.

The following owner-directed classification and frame rules supersede the obsolete Red default and Cyan frame. See the [Policy Register](POLICY-REGISTER.md) and [alignment checkpoint](SCHEMA-VALIDATION.md#november-30-2026--owner-directed-classification-revision) for the still-open protected source/installed alignment. They do not describe a completed application change.

## Artist file-list name rules

Artist names aggregate Artist Art, Album art, and every Album and Artist-scoped
COMP track associated with that real Artist. The priority is first evidenced match wins:

1. Red → applicable Albums remaining to process (nonzero, including applicable COMP/Fallback); current source uses `incomplete_or_error`
2. `missing_artist_art` (Artist or associated Album art is missing) → yellow
3. `embedding_issues` → purple
4. `all_albums_complete_or_overridden` → green

No Red default: unknown/unmatched evidence requires resolution, retaining
current verified status while hydrating. Do not invent a White or other
name category.

White, dark grey, orange, gold, and blue are forbidden Artist-name colors.
Opposing overrides remain Album evidence: when every Album is complete or
overridden, the Artist is green. A purple Album or COMP track makes the Artist
purple unless red or yellow evidence has higher priority.

## Album name and status rules

Album state is independent of the Artist aggregate. The Album name priority is:

1. `opposing_override` → dark grey
2. `incomplete_tracks` → red
3. `missing_art` → yellow
4. `embedding_issues` → purple
5. `processed` → orange
6. `tracks_complete` → green

No automatic Red when no condition matches.

Red means independent **Incomplete/Error** evidence (canonical display label:
`Incomplete / Error`). Missing Artist or Album art is yellow,
not red unless independent incomplete/error evidence is also present. Blue is
auxiliary status for an animated `cover.webp`; it is never an Album name color.
White and blue are forbidden Album-name colors.

Status dots are independent and multiple dots may be visible at once. Their
conditions, labels, and colors are in `album.status_dots`. Their default display
order is dark grey, red, yellow, purple, orange, green, then the auxiliary blue
animated-cover dot.

## Album Card Frames

| Frame | Meaning |
| --- | --- |
| Blue | Pending Artwork (replaces legacy Cyan — Validating embedded thumbnails) |
| Green | Complete at preferred thumbnail size |
| Orange/Purple | Processed Album; embedding attention/check |
| Green/Purple | COMP tracks done; embedding attention/check |
| Yellow | Bypassed Album with custom art |
| Dark Grey | Applicable opposing override |

Never use a Red Album Card Frame. An explicit error is a separate Red
Album name/dot or COMP report diagnostic, not a frame color. The pending
Blue frame is distinct from the auxiliary animated-WebP Blue dot and never
assigns Blue to an Artist/Album name. See the [COMP row and frame rules](comp-report-policy.md#comp-track-row-and-album-card-states) for scoped COMP presentation.

## Opposing-application presentation

The inspected source currently has an `override_presentation` block. The
owner-directed revision removes that standalone block while preserving the
applicable behavior; its replacement property location and consumer binding
remain part of protected contract alignment. Do not discard the required
presentation or create a second competing definition. When an
ordinary Album (including applicable V/A or OST) has current
`opposing_override` evidence, apply:

- OVERRIDE banner;
- grayscale Album-card thumbnail;
- dark-grey status dot;
- dark-grey frame and Album file-list name.

This is presentation provenance, not destructive image processing. Opening the
Album keeps the real full-color artwork in **Selected Artwork**, and the Album
remains editable.

Curated/Fallback COMP is track-scoped: an opposing COMP-track event does not
establish an ordinary whole-Album write or change the Album's stored category.
Under the existing [Policy Register](POLICY-REGISTER.md#album-overrides-and-comp-presentation-transfers)
and `AGENTS.md` section 3d requirements, an applicable remaining opposing override
retains its Dark Grey presentation; a completed COMP Album may use its
configured Green frame only when all applicable tracks qualify and no remaining
opposing override prevents it. SWAP/SAVE transfers presentation for the exact
verified track event, not original writer, digest or ownership. Preserve all
independently applicable name/dot/banner evidence and editable full-color
preview. A COMP card with applicable opposing state has the OVERRIDE banner
and Dark Grey frame; this remains track-scoped presentation, not a whole-Album
write or ownership claim.

Observed source distinction: Windows excludes curated fallback from the
ordinary Album override predicate; WebGUI separately evaluates scoped COMP
track overrides for card presentation. The blanket exclusion of all COMP
card override presentation is not an approved exception. Exact scoped frame,
dot, banner and thumbnail parity remains open in the [consumption map](POLICY-INDEX.md#canonical-policy-consumption-and-evidence-map).

## Editing safely

The inspected schema is version 1. Its current validators require one Red
`default` in each ranked name array; the owner has directed removal of this
fallback. Do not merely delete the entries from a saved policy or change
schema/version in place. Review the exact protected revision, native parsing,
condition construction and no-match handling together. Continue to reference
named palette values; `light_colors` and `ui_status_colors` remain separate
from evidence-backed name classification.

The Windows and WebGUI policy loaders validate the owner-approved source ordering. The independent pull-request policy-review gate protects the checked-in source contracts; official Workflows 01–03 trust the exact validated promotion instead of repeating source validation. These checks do not automatically change saved PostgreSQL revisions or local credential-directory policies.

The order of each `ranked_*` array is behavior: the first matching condition
wins. Album `status_dots` are not mutually exclusive and their array order is
their display order.

WebGUI includes this policy and the active COMP report policy in both **Back Up
Safe Settings JSON** and **Download Shared Settings Contract**. Restore accepts
the wrapped safe-settings format and remains compatible with older config-only
exports.
