# Artist and Album state classification policy

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `STATE-POLICY-001..004`, `VISUAL-001..004`, `LIFE-002..003`, `LIFE-006`, `LIFE-008..009`, `GUARD-001..004`; [canonical media-state contract](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), and [lifecycle](../schema/lifecycle-policy.json).

The owner-approved Artist/Album name colors and dot priorities are governed by
[POLICY-REGISTER.md](POLICY-REGISTER.md). This page describes runtime policy
delivery and persistence; it does not establish another policy authority.

SPLINED uses one JSON policy schema for Artist and Album file-list name colors, independent Album status dots, database-monitor presentation, and opposing-application Album-card presentation. WebGUI stores the policy in a revisioned PostgreSQL row. Windows uses validated local policy or the authorized and validated PostgreSQL snapshot as described below.

## Where the policy is loaded

The [canonical media-state JSON](../schema/media-state-classification.json)
is compiled into the Windows executable, including the portable and Store
builds. The [WebGUI image](../build/WEBGui/Dockerfile) copies that same source
file into `/app/schema/`. After database migrations, WebGUI loads the
`media_state_classification_policy` singleton or seeds revision 1 if absent.
Seeding uses a validated configured policy when available and otherwise the
packaged default. Once a row exists, its validated content supplies WebGUI's
runtime policy.

Windows SQLite storage mode and optional PostgreSQL artwork coordination are independent:

- **Local SQLite without PostgreSQL coordination:** load the validated credential-directory `media-state-classification.json` when present; otherwise use the built-in default. Setup does not create an external shared-policy file for this standalone mode.
- **Shared SQLite without PostgreSQL coordination:** Setup Save creates or adopts the editable local policy in the selected Provider Credential Directory.
- **Local or shared SQLite with PostgreSQL coordination:** the validated local policy (or built-in default when no local file exists) remains active until authorization, connection and policy validation succeed. The validated PostgreSQL media-state snapshot then activates directly in memory. The PostgreSQL operation neither reads nor writes a local media-state policy mirror. COMP policy delivery and mirroring remain separate.

Setup must not silently overwrite an unrelated local policy or credential. Never put credentials, media paths, or database URLs in the policy. The optional `album-coordination.json` contains connection credentials, not classification rules.

## Canonical reconciliation and revision behavior

The existing older-shape upgrade takes its current name ranks and card frames
from the packaged JSON and preserves the persisted palette and monitor
settings. The existing PostgreSQL loader commits a changed normalized
definition as one new revision before using it. WebGUI Settings Reload
calls that loader. An ordinary Settings Save writes the supplied validated
policy and advances the counter even if its content matches the prior row.

The compatible v2 shapes on both sides of the reported text discrepancy
passed the existing validation. [Draft PR #413](https://github.com/scottia/S-P-L-I-N-E-D/pull/413)
adds recognition of the known predecessor's two descriptions and Green
Artist label. The WebGUI candidate takes replacements from the packaged JSON
and validates the resulting definition before the existing PostgreSQL update
and activation. An already-current row causes no update. Other settings and
unrecognized compatible text remain intact. Unsupported identity/schema and
invalid rules fail validation. Later compatible text changes can extend the
reviewed predecessor set. Git revision and app version do not establish a
general ordering for all saved policies.

The ordinary Settings GET returns effective policy content without the
PostgreSQL revision envelope. The editor requests a text representation of the
same definition. When it matches the packaged default, both clients show the
canonical source text, including property order and omission of optional
defaults. A customized policy shows its active values. Compare either display
separately from the raw stored definition and revision. See the [validation ledger](SCHEMA-VALIDATION.md) for identifiers,
the disposable database result and outstanding installed-client acceptance.

PostgreSQL coordination checks run in the background; unvalidated or unauthorized snapshots never supersede the validated local fallback. Media-state classification does not require a network request during rendering. COMP decisions retain their own revision-pinning requirements.

Use **Settings → Advanced ON → Connections → Artist & Album State Policy · JSON** to edit the policy. Without active PostgreSQL policy authority, Windows uses the local policy path. When saving to PostgreSQL, the returned validated snapshot and revision activate in memory only after the database write succeeds; a failed write or invalid result must not activate a new policy. WebGUI saves its revision transactionally. Policy loaders reject invalid schema, rank, default and color definitions.

## Standalone and coordinated installations

The same approved classification rules apply in every supported topology. SQLite storage and journal mode remain controlled by `scan.sqlite_shared`; optional cross-client coordination is controlled independently by `scan.postgres_coordination`. PostgreSQL may supply the authorized active media-state revision and opposing artwork provenance, but never supersedes Windows SQLite ownership of designated synchronized catalog fields.

An authorized shared policy snapshot supplies definitions, priorities, labels,
and colors to its consumers. Catalog and artwork evidence retain their own
authorities. Album override provenance identifies the last verified writer.
COMP SWAP/SAVE is a distinct presentation transfer tied to a verified
track-write event and revision. It preserves the original writer and artwork
digest. Artwork-source provenance remains independent of either presentation
decision. See [catalog authority](catalog-authority.md) and
[COMP report policy](comp-report-policy.md).

Windows-authored COMP coordination also restores Windows' in-memory completed
track state after an index reload. Re-reading the same unchanged coordination
revision is a no-op; it does not refresh the file list, move scroll focus, or
re-open the music file. The COMP report's lazy artwork inspection remains the
authority for preferred-size green versus attention-required purple/blue.

## Windows Artist list evidence

Merged PR #413 applies the canonical ranking to resident SQLite catalog, local
verification and authorized coordination evidence. Rows and the Artist
Complete filter share one result per Artist. Selection changes presentation
scope. Bounded hydration publishes evidence for the Artists it actually
affects. Raw Unprocessed remains a MEDIA FILTER count. A cold Artist with
unmatched evidence uses Default Red. Verified remaining work selects the
higher-ranked Red condition. The [loading review](windows-webgui-loading-parity.md)
and [ledger](SCHEMA-VALIDATION.md) describe the validation boundary.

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
5. `default` → Default Red

White, dark grey, orange, gold, and blue are forbidden Artist-name colors.
Render Default Red for an unmatched Artist NAME and preserve its previously
verified classification during transient hydration.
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
7. `default` → Default Red

An unmatched Album name uses Default Red. This presentation state carries
no Incomplete/Error dot or processing evidence. Evidence-ranked Red is
`Incomplete / Error`. Blue is the auxiliary animated `cover.webp` dot and
may appear alongside verified Green when static cover art is present.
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

Keep `schema_version` at `1`. Use defined evidence for each Artist or Album name rule and reference named colors from `colors`. Preserve verified evidence during hydration. Both NAME arrays end with the Default Red rule. Light-theme
values belong in `light_colors`. `ui_status_colors` maps the shared state keys
to named colors used by both interfaces. The Red `unprocessed` palette entry
belongs to the independent MEDIA FILTER inventory.

The Windows and WebGUI policy loaders validate the owner-approved source
ordering. The automated **Canonical policy JSON — review gate** protects the
checked-in contracts. Official Workflows 01–03 use the validated promotion.
Runtime reconciliation is handled separately by the PostgreSQL policy loader.

The order of each `ranked_*` array is behavior: the first matching condition
wins. Album `status_dots` are not mutually exclusive and their array order is
their display order.

WebGUI includes this policy and the active COMP report policy in both **Back Up
Safe Settings JSON** and **Download Shared Settings Contract**. Restore accepts
the wrapped safe-settings format and remains compatible with older config-only
exports.
