# Artist COMP report policy

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** `AUDIO-INTEGRITY-001..006`, `LIFE-004..009`, `WEB-LIFE-004..009`, and `VISUAL-003`; [canonical COMP contract](../schema/comp-report-policy.json), [lifecycle](../schema/lifecycle-policy.json), and [catalog authority](catalog-authority.md).

The canonical checked-in seed is [`schema/comp-report-policy.json`](../schema/comp-report-policy.json), protected by the repository review requirement in [POLICY-REGISTER.md](POLICY-REGISTER.md). Deliberate, validated edits to an installed policy revision through Settings do not change this checked-in source. Official Workflows 01–03 trust the reviewed dev-to-main promotion and do not repeat this source-contract validation; this is not a live policy-mirror audit.

`comp-report-policy.json` is the shared, editable contract for Artist COMP
identity recovery, MusicBrainz result grouping, existing-artwork reuse, batch
completion, and cross-client publication. WebGUI stores the authoritative
revision in PostgreSQL. Coordinated Windows starts from a validated local
mirror so an unavailable PostgreSQL server cannot delay application startup.

The policy contains workflow and functional state rules. Track identity, artwork digests,
completion evidence, and opposing-writer state remain database records.
Passwords and database URLs belong in `album-coordination.json`, never this
policy.

## Track and Album presentation

`VISUAL-003` and `LIFE-006` use `classification.track_rows` as functional
definitions. Config v5 Media Classification Settings owns their enabled
presentation, colors, and rank. The Rev. 3 baseline is Cyan rank 1, Orange
rank 2, Purple rank 3, Green rank 4, and Red rank 5. Moving Green to rank 5
changes the priority of applicable conditions without recompilation. The
pending COMP Album NAME starts at Vivid Magenta rank 2 in the Album NAME
group. It is separate from the Cyan pending Track condition and the ordinary
Album NAME Cyan default. See [Media Classification Settings](media-classification-settings.md).
OVERRIDE
is sharing-only and non-rankable.

Windows evaluates track status in `compilation_report_track_status` and
`comp_report_policy::resolve_track_state`. WebGUI uses `Catalog.comp_track_status`
and `displayedCompTrackStatus`. Temporary pending data retains verified
functional evidence. Mismatch/repair evidence remains independent of opposing overrides. Successful
REPAIR COMP uses the verified repair result and the existing coordination
record. SWAP COMP previews transfer and SAVE COMP commits it against the
verified event revision.

COMP Album Cards consume functional frame evidence and Config v5 frame/banner
presentation. OVERRIDE is shown only when sharing is enabled and verified
opposing-client evidence applies; sharing alone does not create it.
COMP track embedding remains in the individual EMBED Comp workflow.

## Supported installations

- WebGUI packages the exact [canonical JSON](../schema/comp-report-policy.json)
  under `/app/schema/`. After migrations it loads the singleton PostgreSQL
  row. If missing, it seeds revision 1 from the validated configured policy
  or the packaged default.
- Windows compiles the repository default into the executable. Standalone
  Windows uses the default when no validated local policy is present.
- Shared-SQLite-only Windows creates or adopts an editable policy in the
  selected Provider Credential Directory.
- Windows may opt into PostgreSQL artwork coordination with either local or
  shared SQLite. Coordinated Windows adopts the COMP policy mirror only after
  the WebGUI PostgreSQL connection and both policy snapshots validate. The
  distinct media-state policy routing is described in [media-state policy delivery](media-state-classification-policy.md).

Existing files are validated and adopted; Setup does not replace a different
existing policy. With **Advanced** enabled, edit the policy under **Settings →
Connections → Artist COMP Report Policy · JSON**. A coordinated Windows save
writes PostgreSQL first and mirrors the returned revision locally. WebGUI saves
the same revisioned PostgreSQL authority.

## Stored and effective COMP policy

The [WebGUI validator](../build/WEBGui/webgui/comp_report_policy.py) recognizes
an absent legacy `classification` section or the known predecessor lacking the
Blue-current/Green-opposing transition. It takes the current classification
from the packaged JSON and rejects unfamiliar incompatible definitions. The
PostgreSQL loader activates that validated effective document and keeps the
stored row's revision. A Settings GET can therefore show the canonical
classification while the raw PostgreSQL JSON still has the predecessor form.
A load or reload does not rewrite the COMP row or advance its revision.
An explicit validated save persists the policy and advances the counter.

The Windows reader likewise validates and normalizes compatible COMP input
with its embedded contract. The local mirror, effective snapshot and raw
PostgreSQL row must be inspected separately when auditing compatibility.
The observed match on current COMP data and the disposable older-row
normalization test are recorded in the
[validation ledger](SCHEMA-VALIDATION.md#verified-source-and-regression-evidence).

## Deterministic synchronization and batch pinning

Windows never contacts PostgreSQL on its blocking startup path. It:

1. loads its last validated local policy mirror and opens normally;
2. checks PostgreSQL for both shared policy revisions on a background thread;
3. continues with the validated local COMP policy or embedded default if that
   bounded check fails;
4. waits until no scan, artwork write, or COMP operation is active before
   activating a newer validated revision; and
5. captures one immutable policy snapshot when a COMP batch starts.

WebGUI stores that same policy snapshot and revision in every Album request
created by one Artist **LAUNCH COMP** action. All requests from that launch
therefore use the same rules even if an administrator saves a new policy while
the queue is still running. A direct single-track action pins the active
revision for that action.

Each batch keeps its pinned revision through its last track. A later
operation can use the revision that the client has since activated.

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
SPLINED first searches bounded MusicBrainz Artist-name results, applies both the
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

## Existing artwork, completion, and publication

Existing embedded artwork is displayed before remote candidates and remains a
valid reuse choice while identity is pending. Reusing its pixels does not mark
the track authoritative until required Artist and Recording identity is valid.

Each requested track ends as exactly one batch classification:

- `completed` — verified artwork and authoritative completion evidence;
- `unresolved` — usable verified artwork may exist, but authoritative identity
  is still incomplete; or
- `failed` — the requested write or verification did not complete.

After every track, the visible report refreshes from durable state. A verified
artwork write publishes its coordination event immediately, including an
unresolved-identity write when the policy permits it. Only authoritative IDs
publish the completion record that makes a COMP track green.

## Editing and backup

Keep `schema_version` and `policy_id` unchanged. Invalid thresholds, missing
completion states, incomplete release-family ordering, disabled batch pinning,
or unsafe synchronization rules are rejected without activation.

WebGUI loads the validated `media-state-classification.json` and
`comp-report-policy.json` policies through its internal Settings contract.
The portable `.SPL` carries compatible user preferences. The active policy
revisions remain in their established policy stores.
