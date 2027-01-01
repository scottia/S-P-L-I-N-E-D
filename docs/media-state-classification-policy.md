# Media State functional policy

> **SPLINED 4.0.6** · [Source and release history](release-management-v4.md#recorded-406-lineage)
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Apply `STATE-POLICY-001..004`, `ART-COLOR-001..006`, `ALB-COLOR-001..006`,
`VISUAL-001..004` and both lifecycle families. Compare the
[protected reference](../schema/media-state-classification.json)
with the [Windows defaults](../build/Windows/defaults/media-state-classification.json)
and [WebGUI defaults](../build/WEBGui/webgui/media_rules.py). The [ledger](SCHEMA-VALIDATION.md#media-state)
identifies retained peer conditions and local monitor differences.

## Functional authority retained

The Media State policy continues to define the functional condition inventory
for Artist and Album aggregation, status evidence, database-monitor labels,
and verified local completion evidence. Validators require complete,
unique, known condition definitions and valid fallback palette references.
They do not constrain the order or color of configurable presentations.

The [Config v5 presentation defaults](POLICY-INDEX.md#packaged-policy-and-validation)
and saved settings govern ranks, enabled conditions, WebP options, mixed
colors, blinking dots, banners and the Album Status Key. Never infer these
values from the protected reference's array order.

The [presentation guide](media-classification-settings.md) describes the
independent settings. Preserve the distinct missing Album art indicator
(Yellow), COMP-only missing art indicator (Magenta) and pending COMP report
row (Magenta). Unmatched name evidence uses theme text.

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
