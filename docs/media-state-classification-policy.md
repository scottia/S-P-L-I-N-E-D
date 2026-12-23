# Media State functional policy

> **SPLINED v4 · Stage 1 · Pending owner review on `dev-v4`.** This is a development requirement. The shipped clients still implement v3.
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Apply `STATE-POLICY-001..004`, `ART-COLOR-001..006`, `ALB-COLOR-001..006`,
`VISUAL-001..004` and both lifecycle families. The [functional contract](../schema/media-state-classification.json)
is retained as executable v3 pending [strict reader alignment](SCHEMA-VALIDATION.md#media-state).
The v4 rules below govern development. Activation requires separate protected
review. The v3 field inventory cannot establish v4 runtime parity.

## Functional authority retained

The Media State policy continues to define the functional condition inventory
for Artist and Album aggregation, status evidence, database-monitor labels,
and verified local completion evidence. Validators require complete,
unique, known condition definitions and valid fallback palette references.
They do not constrain the order or color of configurable presentations.

The retained JSON is a v3 executable input. Its array order and named colors are not the Settings authority.
The Config v5 contract in
[`media-classification-settings.json`](../schema/media-classification-settings.json)
owns the presentation baseline, ranking, enable/disable state, WebP options, mixed
colors, blinking-dot presentation, banners, and Album Status Key.

The [presentation guide](media-classification-settings.md) describes the
independent settings. In particular, pending COMP Album NAME (Vivid Magenta),
ordinary Album NAME default (Cyan) and pending COMP Track NAME (Cyan) are three
separate configurable conditions. Unmatched name evidence uses theme text.
Palette, ranks and enabled controls do not determine write authority.

## Evidence and hydration

- Retain verified evidence during incremental hydration, navigation, refresh,
  and restart.
- Unknown or loading state is not evidence for an error or completion state.
- Media-filter counts are computed from the relevant inventory and are not
  inferred from name, frame, or dot colors.
- Static Album art, animated `cover.webp`, embedded-thumbnail checks, COMP
  track evidence, and Artist aggregation remain distinct inputs.
- Apply [independent authority](catalog-authority.md), AUDIO-INTEGRITY and
  verified safe writes.

## V4 evidence and validation

Each installation validates its own policy. Keep credentials, paths and
connection details out of policy. Retain validated local evidence on failed
refresh. Windows has no PostgreSQL policy source. WebGUI has no SQLite
source. Remove peer visibility controls, override rows, banners, counters,
forced grayscale and all dependencies on opposing-writer evidence. Classify
Artist completion from verified applicable work alone.

Both validators must reject malformed schemas, duplicate or missing
conditions, invalid color references, invalid local database monitor rules
and invalid frame records. Keep configurable labels, palettes and order
independent of functional truth. Validate the separate presentation
inventory, types, contiguous ranks, color syntax and versioned preferences.
