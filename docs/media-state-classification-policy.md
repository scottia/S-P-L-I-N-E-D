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

The v2 classification removes white Artist/Album names. Recognized older media-state policies are normalized to the current name ranks and card-frame rules while retaining their palette and database-monitor settings. WebGUI persists its validated migration as a PostgreSQL revision; Windows validates PostgreSQL snapshots before activation without mirroring the media-state JSON locally.

PostgreSQL coordination checks run in the background; unvalidated or unauthorized snapshots never supersede the validated local fallback. Media-state classification does not require a network request during rendering. COMP decisions retain their own revision-pinning requirements.

Use **Settings → Advanced ON → Connections → Artist & Album State Policy · JSON** to edit the policy. Without active PostgreSQL policy authority, Windows uses the local policy path. When saving to PostgreSQL, the returned validated snapshot and revision activate in memory only after the database write succeeds; a failed write or invalid result must not activate a new policy. WebGUI saves its revision transactionally. Policy loaders reject invalid schema, rank, default and color definitions.

## Standalone and coordinated installations

The same approved classification rules apply in every supported topology. SQLite storage and journal mode remain controlled by `scan.sqlite_shared`; optional cross-client coordination is controlled independently by `scan.postgres_coordination`. PostgreSQL may supply the authorized active media-state revision and opposing artwork provenance, but never supersedes Windows SQLite ownership of designated synchronized catalog fields.

The policy synchronizes definitions, priorities, labels, and colors. It does not copy a database or manufacture artwork evidence. Album override provenance identifies the last verified writer. COMP SWAP/SAVE is a distinct presentation transfer tied to a verified track-write event and revision; it does not change the original writer or artwork digest. Artwork-source provenance remains independent of either presentation decision. See [catalog authority](catalog-authority.md) and [COMP report policy](comp-report-policy.md).

Windows-authored COMP coordination also restores Windows' in-memory completed
track state after an index reload. Re-reading the same unchanged coordination
revision is a no-op; it does not refresh the file list, move scroll focus, or
re-open the music file. The COMP report's lazy artwork inspection remains the
authority for preferred-size green versus attention-required purple/blue.

## Database connection badge

`database_monitor` maps backend names and connection states to badge labels and
semantic colors. It does not decide database health. Windows and WebGUI perform
one lightweight connection/query validation at launch, after Test or Save, on
manual retry, and at most once every three minutes.

- Green: the configured connection validated.
- Yellow: the connection is available to configure but is missing or invalid.
- Red: the configured connection check failed.
- `Current`: standalone Windows SQLite, where shared monitoring is not enabled.

The compact badge in **Selected Artwork** is clickable only while yellow or
red. Clicking it clears the cached result and performs one immediate re-check.

## Artist file-list name rules

Artist names aggregate Artist Art, Album art, and every Album and Artist-scoped
COMP track associated with that real Artist. The first applicable condition wins.

1. `albums_remaining` → red, including applicable COMP albums
2. `missing_artist_art` (Artist or associated Album art is missing) → yellow
3. `embedding_issues` → purple
4. `all_albums_complete_or_overridden` → green

White, dark grey, orange, gold, and blue are forbidden Artist-name colors.
Unknown or unmatched evidence assigns no status color. Keep the name visible
and retain its verified classification during hydration.
Opposing overrides remain Album evidence: when every Album is complete or
overridden, the Artist is green. A purple Album or COMP track makes the Artist
purple unless red or yellow evidence has higher priority.

## Album name and status rules

Album state is independent of the Artist aggregate. The first applicable condition wins.

1. `opposing_override` → dark grey
2. `incomplete_tracks` → red
3. `missing_art` → yellow
4. `embedding_issues` → purple
5. `processed` → orange
6. `tracks_complete` → green

An unmatched Album name has no default classification.
Red means independent **Incomplete/Error** evidence (canonical display label:
`Incomplete / Error`). Missing Artist or Album art is yellow,
not red unless independent incomplete/error evidence is also present. Blue is
auxiliary status for an animated `cover.webp`; it is never an Album name color.
White and blue are forbidden Album-name colors.

Status dots are independent and multiple dots may be visible at once. Their
conditions, labels, and colors are in `album.status_dots`. Their default display
order is dark grey, red, yellow, purple, orange, green, then the auxiliary blue
animated-cover dot.

## Opposing-application presentation

`album.card_frames` defines frame colors, labels and descriptions. Blue
means Pending Artwork. Applicable ordinary and COMP cards use the shared
`opposing_override` frame with a Dark Grey border, grayscale thumbnail and
OVERRIDE banner. Each applicable status dot remains independent.

Windows selects the rule in `media_state_policy::album_card_frame` and WebGUI
selects it in `albumCardState`. The COMP contract identifies the shared frame
conditions applicable to Curated Compilations. Selected Artwork continues to
show the original artwork.

## Editing safely

Keep `schema_version` at `1`. Use defined evidence for each Artist or Album name rule and reference named colors from `colors`. Preserve verified evidence during hydration. An unmatched rule assigns no color. Light-theme
values belong in `light_colors`. `ui_status_colors` maps the shared state keys
to named colors used by both interfaces.

The Windows and WebGUI policy loaders validate the owner-approved source ordering. The independent pull-request policy-review gate protects the checked-in source contracts; official Workflows 01–03 trust the exact validated promotion instead of repeating source validation. These checks do not automatically change saved PostgreSQL revisions or local credential-directory policies.

The order of each `ranked_*` array is behavior: the first matching condition
wins. Album `status_dots` are not mutually exclusive and their array order is
their display order.

WebGUI includes this policy and the active COMP report policy in both **Back Up
Safe Settings JSON** and **Download Shared Settings Contract**. Restore accepts
the wrapped safe-settings format and remains compatible with older config-only
exports.
