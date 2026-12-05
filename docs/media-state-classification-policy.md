# Media State functional policy

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work and
> [POLICY-REGISTER.md](POLICY-REGISTER.md) defines approved behavior.
> [POLICY-INDEX.md](POLICY-INDEX.md) maps source and tests, and
> [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and its limits.
> The owner-approved [Media Classification Settings](media-classification-settings.md)
> specification supersedes earlier presentation restrictions.
>
> **Applicable references:** [functional Media State contract](../schema/media-state-classification.json), [Media Classification Settings contract](../schema/media-classification-settings.json), [COMP](../schema/comp-report-policy.json), and [lifecycle](../schema/lifecycle-policy.json).

Media State supplies functional condition definitions and verified indexed
evidence. It does not own configurable colors, enabled presentation
conditions, or presentation ranks. Those are Config v5 Media Classification
Settings and may change without source modification or recompilation.

Never infer a processing condition, completion, error, override, or database
state from a displayed color. A renderer first obtains the applicable state
from database/index/COMP/lifecycle evidence and then asks Media Classification
Settings whether and how to present it.

## Functional authority retained

The Media State policy continues to define the functional condition inventory
for Artist and Album aggregation, status evidence, database-monitor labels,
and verified opposing-application provenance. Validators require complete,
unique, known condition definitions and valid fallback palette references.
They do not constrain the order or color of configurable presentations.

The checked-in JSON remains a compatible legacy fallback and policy-delivery
document. Its array order and named colors are not the Settings authority.
The Config v5 contract in
[`media-classification-settings.json`](../schema/media-classification-settings.json)
owns the Rev. 3 baseline, ranking, enable/disable state, WebP options, mixed
colors, blinking-dot presentation, banners, and Album Status Key.

The [presentation guide](media-classification-settings.md) lists the exact
current baselines. In particular, pending COMP Album NAME (Vivid Magenta),
ordinary Album NAME default (Cyan) and pending COMP Track NAME (Cyan) are three
separate configurable conditions. Unmatched name evidence uses theme text.
Palette, ranks and visible override controls do not determine write authority.

## Evidence and hydration

- Retain verified evidence during incremental hydration, navigation, refresh,
  and restart.
- Unknown or loading state is not evidence for an error or completion state.
- Media-filter counts are computed from the relevant inventory and are not
  inferred from name, frame, or dot colors.
- Static Album art, animated `cover.webp`, embedded-thumbnail checks, COMP
  track evidence, and Artist aggregation remain distinct inputs.
- Database authority, AUDIO-INTEGRITY, safe-write behavior, and catalog
  ownership are unchanged.

## Policy delivery

WebGUI stores the functional policy in its revisioned PostgreSQL row. Windows
uses a validated local policy or built-in fallback until optional PostgreSQL
authorization, connection, and policy validation succeed; a validated remote
snapshot then activates in memory. This does not mirror the Media State JSON
into the local credential directory. COMP policy delivery and its optional
mirror remain separate.

Policy documents never contain credentials, media paths, authentication
secrets, or database URLs. A PostgreSQL save activates only after the returned
revision validates. An unavailable or invalid remote snapshot never replaces a
validated local fallback.

## Opposing-application coordination

Sharing Media Classification Settings controls whether OVERRIDE controls,
classifications, banners, and Album Status Key entries are visible. Sharing by
itself never establishes an override. Actual OVERRIDE presentation requires the
existing verified opposing-writer coordination evidence.

Disabling sharing hides OVERRIDE presentation without deleting or modifying
coordination rows, independent precedence, saved preferences, SWAP COMP,
SAVE COMP, or artwork-processing history. Re-enabling sharing projects the
same surviving verified evidence through the current Settings.

## Validation boundary

Media State validators reject malformed schemas, incomplete or duplicate
functional conditions, invalid color references, invalid database monitor
definitions, and invalid functional card-frame records. They deliberately
allow presentation order, labels, and fallback palette values to differ.

Media Classification validators separately enforce the Settings inventory,
rankability rules, complete contiguous ranks, color syntax, sharing-only
OVERRIDE rules, and versioned persistence. See
[Media Classification Settings](media-classification-settings.md) for the
complete cross-client contract.
