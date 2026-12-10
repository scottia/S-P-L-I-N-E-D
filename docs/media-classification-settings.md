# Media Classification and Shared Settings

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work.
> [POLICY-REGISTER.md](POLICY-REGISTER.md) records approved requirements,
> [POLICY-INDEX.md](POLICY-INDEX.md) maps source and tests, and
> [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and its limits.

Windows and WebGUI use the [Media Classification Settings contract](../schema/media-classification-settings.json)
for the Rev5 section order, stable identifiers, default colors and ranks. Media
State, COMP and Lifecycle supply the verified evidence used by each surface.

## Settings order

1. **Media Status Key** contains the **Media Classification Table** preview.
2. **OLED Chroma Wheel** and **Share Media Classification Settings** sit below the key in the same expandable panel.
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

## Verified evidence and overrides

The Grey/Orange override DOT and blue animated-WebP DOT blink. The blue DOT
defaults to enabled and requires an animated canonical cover.webp. Static
WebP or the mere presence of a WebP reference is insufficient. FRAME pairs
are steady. The COMP report's pending-art baseline is Magenta. Opposing COMP
report overrides are fixed, unranked and depend on verified coordination and
sharing.

The combined Magenta/Purple frame uses existing pending COMP thumbnail and
verified mismatch evidence together. A row moved to another Type applies where
that surface already exposes the required evidence. Otherwise it is unmatched
and receives no count. Errors require existing incomplete or error evidence.
Presentation choices leave processing predicates, identity, write verification
and database authority with their existing owners.

Save through **Save Media Classification**. Shared preferences use the
existing PostgreSQL singleton and revision checks. Sharing is off by default
and independent of artwork coordination and database ownership.

## Persistence and portable `.SPL`

Media Classification is stored in Config v5 under
`media_classification`. Both clients normalize the schema's settings version 2 through Config v5.
Version 1 input adopts the replacement palette, ranks and enables. Compatible
banner choices, sharing, WebP and disable controls migrate. The shared singleton
uses a revision-checked update so two clients cannot overwrite one another's
settings during migration.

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

Full Settings backups include the client's Config v5, credentials and
applicable interface and policy data. Encryption is optional. SQLite and
PostgreSQL databases, diagnostic exports and reconciliation snapshots have
their own controls. [Settings recovery](config-v5-reference.md#local-directories-and-settings-recovery)

## Functional separation

Media State, COMP, and Lifecycle continue to define states, verified evidence,
completion criteria, error meaning, database authority, batch pinning,
coordination, and AUDIO-INTEGRITY. Media Classification owns only configurable
presentation conditions, colors, and ranks.

Renderers evaluate functional evidence first. They apply sharing, enabled
conditions and user ranks, then project the winner or applicable fixed dots
through the configured color or the neutral treatment for that surface.
The materialized Artist Overview Card supplies reusable artwork references
and display metadata. Its cached fields remain subordinate to current native
catalog membership, classifications, overrides and processing evidence.
[Shared Overview profiles](storage-architecture-v2.md#shared-artist-overview-profiles)

No source may reverse that sequence or infer semantic state from the resulting
display color.
