# Media Classification settings

> **SPLINED v4 · Stage 1 · Pending owner review on `dev-v4`.** This is a development requirement. The shipped clients still implement v3.
> [AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

For `ART-COLOR-001..006`, `ALB-COLOR-001..006`, `VISUAL-001..004` and
`STATE-POLICY-001..004`, see [functional evidence](media-state-classification-policy.md)
and [activation prerequisites](SCHEMA-VALIDATION.md#media-state). Review
the [proposed inventory in #512](https://github.com/scottia/S-P-L-I-N-E-D/pull/512)
alongside this guide. Consumers still require follow-up work.

Windows and WebGUI use the [Media Classification Settings contract](../schema/media-classification-settings.json)
for the section order, stable identifiers, default colors and ranks. Media
State, COMP and Lifecycle supply the verified evidence used by each surface.

## Settings order

1. **Media Status Key** contains the **Media Classification Table** preview.
2. **OLED Chroma Wheel** sits below the key in the same expandable panel.
3. **Artist, Album & Comp Key Name/Track Status Indicators** configures the ranked file-list indicators.
4. **Album Card Banner Customization** configures each banner's name, background, frame and letters.
5. **Album Card Status DOT Definition** configures independently applicable fixed-order dots.
6. **Album Card Status FRAME Definition** configures ranked frames.
7. **Curated Compilations COMP Report Track Ranking Classification** configures the separate COMP report rows.

The first active applicable rank wins for the saved target type. Edit a Type
using ARTIST, ALBUM or COMP. OPTION identifies the color-disable row. Enable
controls availability independently of filter selection. Reset restores the
baseline colors and retains Type, rank and enable settings. The white options
control coloring and have no counts.

Both clients display the same five columns in Settings and Artist Overview.
The first column and Media Filter share stable condition IDs and counts scoped
to the selected Artist. Counts start at zero. Artist indicators count the
Artist, Album indicators count applicable Albums, and COMP indicators count
eligible track rows. DOTs, frames, banners and COMP report rows count their own
rendered evidence. Album State remains independently available.

The Media Filter shows the currently available rows in saved rank order, two
per row. Deselect a row to hide matching File List entries. The lock applies to
the existing filter inputs and selection actions. Unprocessed and Artists Album
Count are inside the filter. Library inventory and category tabs are below it.
Candidate Filter retains its existing controls.

## Verified evidence

Remove `album_name_override`, `override`, `dot_override`, `frame_override`,
`comp_override`, all their settings and `sharing_enabled`. Close rank gaps
while preserving the relative order of surviving conditions. Name ranks
run from 1 to 7 and frame ranks from 1 to 6. COMP report ranks remain
Magenta 1, Purple 2, Red 3 and Green 4. Banners and dots remain unranked.
The enabled blue dot blinks only for a verified animated canonical
`cover.webp`. Static WebP and a path alone cannot establish animation.
Frames remain steady.

The combined Magenta/Purple frame uses existing pending COMP thumbnail and
verified mismatch evidence together. A row moved to another Type applies where
that surface already exposes the required evidence. Otherwise it is unmatched
and receives no count. Errors require existing incomplete or error evidence.
Presentation choices leave processing predicates, identity, write verification
and database authority with their existing owners.

## Persistence and portable `.SPL`

**Save Media Classification** writes `media_classification` version 2 to
this installation's Config v5. There is no shared singleton, revision
exchange, legacy database restore or peer switch.

**IMPORT SETTINGS** and **EXPORT SETTINGS** use a versioned, non-JSON `.SPL`
text document containing TOML. Either client can import this portable Config
v5 transfer. The Full Settings backup is a separate recovery archive.

The filename is `SPLINED-Settings-v<running application version>.SPL`. The
filename stamp identifies the exporting build. The file header independently
identifies the portable format and Config v5 compatibility.

Portable `.SPL` includes compatible user preferences across:

- Media Classification and Album Card Banner Customization;
- themes and interface presentation preferences;
- artwork, embedding, enhancement presets, OLED/wheel-related preferences,
  and resolution behavior;
- source enablement, priority, exclusions, range/fallback preferences, and
  compatible processing preferences.

It excludes credentials, passwords, tokens, authentication material, database
connection details, client-specific endpoints, configuration locations, music
and cache paths, backup directories, and other machine-specific path settings.
Unknown or disallowed sections, oversized files, invalid versions, malformed
TOML, invalid values, and path/secret injection attempts fail before imported
Settings are activated.

Keep local v4 recovery separate from portable preferences. Never restore
prior SPLINED database records. See [v4 storage](storage-architecture-v4.md).

## Functional separation

Media State, COMP, and Lifecycle continue to define states, verified evidence,
completion criteria, error meaning, database authority, batch pinning,
and AUDIO-INTEGRITY. Media Classification owns only configurable
presentation conditions, colors, and ranks.

Renderers evaluate functional evidence first. They apply enabled
conditions and user ranks, then project the winner or applicable fixed dots
through the configured color or the neutral treatment for that surface.
The materialized Artist Overview Card supplies reusable artwork references
and display metadata. Its cached fields remain subordinate to current native
catalog membership, classifications and processing evidence.
[Local ownership](catalog-authority.md)

No source may reverse that sequence or infer semantic state from the resulting
display color.
