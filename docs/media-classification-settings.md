# Media Classification and Shared Settings

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work.
> [POLICY-REGISTER.md](POLICY-REGISTER.md) records approved requirements,
> [POLICY-INDEX.md](POLICY-INDEX.md) maps source and tests, and
> [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and its limits.

The owner-approved v3.0.39 Rev. 3 presentation model is shared by Windows and
WebGUI. The [Media Classification Settings contract](../schema/media-classification-settings.json)
defines the current labels, reset values and display rules. Media State, COMP
and Lifecycle define the functional evidence. See `ART-COLOR-001..006`,
`ALB-COLOR-001..006`, `VISUAL-001..004`, `STATE-POLICY-001..004` and `LIFE-006`.

In **Settings → Media Classification**, select an editable swatch and adjust
it with the OLED Chroma Wheel, Hue Range and Brightness. These controls apply
to presentation. Artwork settings own enhancement and image-processing choices.

## Presentation groups

Rank 1 is highest. For Artist NAME, Album NAME, Album FRAME and COMP Track NAME,
the first enabled applicable ranked condition supplies the presentation after
any applicable sharing-only override. Ordinary Album and COMP Album NAME
conditions have separate settings within the Album NAME group. The Album NAME
COMP condition starts at rank 2 in **Vivid Magenta** (`#FB46EC`). The ordinary
Album NAME default and the COMP Track NAME default each start at rank 1 in
**Cyan** (`#21D8FF`) and can be edited independently.

The tables show the default ranks and colors. DOT positions show
the numbers in the Settings list with sharing ON and OFF. Each table uses the
contract's condition labels.

### Artist File-List Colored Ranking Classification

| Condition | Baseline rank | Baseline swatch | Treatment |
| --- | --- | --- | --- |
| DEFAULT: NO Artist Art, No Albums processed | 1 | Cyan `#21D8FF` | Single swatch |
| Missing Artist or Album Art | 2 | Yellow `#F4CC4D` | Single swatch |
| Mismatched Embedded Album Thumbnails | 3 | Purple `#7C4DFF` | Single swatch |
| All Artist Albums processed | 4 | Green `#32DDA0` | Single swatch |

### Album Name Status Definition

| Condition | Baseline rank | Baseline swatch | Treatment |
| --- | --- | --- | --- |
| DEFAULT: No Album Cover Art | 1 | Cyan `#21D8FF` | Single swatch |
| DEFAULT COMP: No Embedded Art / Unprocessed | 2 | Vivid Magenta `#FB46EC` | Single swatch |
| Missing Artist/Album Art or optional WebP | 3 | Yellow `#F4CC4D` | Optional WebP |
| Album Cover.* or optional WebP present | 4 | Orange `#EFA54E` | Optional WebP |
| Mismatched Embedded Album Thumbnails | 5 | Purple `#7C4DFF` | Single swatch |
| All Artist Albums processed | 6 | Green `#32DDA0` | Single swatch |
| OVERRIDE in opposing app | Unranked | Dark Grey `#6B737B` | Sharing only |
| Incomplete / Error | 7 | Red `#FF5268` | Single swatch |

### Album Card FRAME Definition

| Condition | Baseline rank | Baseline swatch | Treatment |
| --- | --- | --- | --- |
| DEFAULT: No cover art | 1 | Cyan `#21D8FF` | Single swatch |
| Overridden in opposing app | Unranked | Dark Grey `#6B737B` / Orange `#EFA54E` | Sharing only |
| In Process / Thumbnail Check | 2 | Orange `#EFA54E` / Purple `#7C4DFF` | Mixed frame |
| COMP Embedding Track Check | 3 | Green `#32DDA0` / Purple `#7C4DFF` | Mixed frame |
| Thumbnail Check: Mismatched Thumbnails | 4 | Purple `#7C4DFF` | Single swatch |
| In Process: Album Cover.* | 5 | Orange `#EFA54E` / Blue `#3478FF` | Mixed frame |
| ERROR: Incomplete, error, or not embeddable | 6 | Red `#FF5268` | Single swatch |
| COMPLETE: Processed, no embedded errors | 7 | Green `#32DDA0` | Single swatch |

### Album Card Status DOT Definition

| Condition | Fixed position ON / OFF | Baseline swatch | Treatment |
| --- | --- | --- | --- |
| DEFAULT: No cover art | 1 / 1 | Cyan `#21D8FF` | Single swatch |
| Overridden in opposing app | 2 / Hidden | Dark Grey `#6B737B` | Sharing only |
| In Process / Thumbnail Check | 3 / 2 | Orange `#EFA54E` / Purple `#7C4DFF` | Blinking pair |
| COMP Embedding Track Check | 4 / 3 | Green `#32DDA0` / Purple `#7C4DFF` | Blinking pair |
| Mismatched Embedded Thumbnails | 5 / 4 | Purple `#7C4DFF` | Single swatch |
| In Process: Album Cover.* or optional WebP | 6 / 5 | Orange `#EFA54E` | Optional WebP |
| Animated cover.webp | 7 / 6 | Blue `#3478FF` | Single swatch |
| Error: Incomplete, error, or not embeddable | 8 / 7 | Red `#FF5268` | Single swatch |
| COMPLETE: Processed WebP | 9 / 8 | Green `#32DDA0` / Blue `#3478FF` | Blinking pair |
| COMPLETE: Embedded, no errors | 10 / 9 | Green `#32DDA0` | Single swatch |

### Curated Compilations COMP Report Track Ranking Classification

| Condition | Baseline rank | Baseline swatch | Treatment |
| --- | --- | --- | --- |
| DEFAULT: No Embedded Art / Unprocessed | 1 | Cyan `#21D8FF` | Single swatch |
| Processed: Album Cover.* present | 2 | Orange `#EFA54E` | Single swatch |
| Mismatched Embedded Album Thumbnails | 3 | Purple `#7C4DFF` | Single swatch |
| All applicable covers/tracks complete or overridden | 4 | Green `#32DDA0` | Single swatch |
| Overridden in opposing app | Unranked | Dark Grey `#6B737B` | Sharing only |
| Incomplete / Error | 5 | Red `#FF5268` | Single swatch |

### Album Card Banner Customization

The fixed Settings order is **COMPILED**, **FEATURED ON**, **SOUNDTRACK**,
**VARIOUS**, **ARTIST**, and the sharing-only **OVERRIDE**. Each banner can
customize its displayed name, background, frame and letters. The schema records
the default swatches and the frame/letter linking and color harmony options.
Banners describe an Album relationship or verified opposing write.

| Position | Banner | Background | Frame | Letters |
| --- | --- | --- | --- | --- |
| 1 | COMPILED | `#3478FF` | `#D9AD43` | `#D9AD43` |
| 2 | FEATURED ON | `#B8875D` | `#008B8B` | `#008B8B` |
| 3 | SOUNDTRACK | `#4B0082` | `#B49B00` | `#B49B00` |
| 4 | VARIOUS | `#654321` | `#32DDA0` | `#32DDA0` |
| 5 | ARTIST | `#006B3C` | `#D9AD43` | `#D9AD43` |
| 6 (sharing ON only) | OVERRIDE | `#D3D3D3` | `#FFFFFF` | `#FF344F` |

### Enable, Disable Color and Baseline Reset

- **Enable** determines whether a condition participates in presentation.
  It does not change the condition's evidence. Each surface uses its own
  conditions. An unmatched Artist or Album NAME uses ordinary theme text.
  Red does not apply as an automatic fallback.
- **Disable Color** applies independently to the five classification surfaces.
  They render theme-aware neutral colors and keep the saved palette, Enable
  selections, ranks, and functional evidence. DOTS can still show that a
  condition applies with the neutral treatment.
- **Baseline Reset** restores the row's default swatch or color pair. It does
  not reset its Enable selection or rank. For example, resetting the pending
  COMP Album NAME swatch restores `#FB46EC` even after moving the condition
  to another rank.
- Optional WebP toggles are off at baseline. They extend the listed
  presentation condition only. Separate animated WebP evidence and static
  cover requirements still apply.

## Sharing and the Album Status Key

Sharing is OFF by default. When ON, OVERRIDE rows for NAME, FRAME and COMP
Track appear before ranked rows with no editable rank. They take precedence
when enabled and supported by verified opposing-application evidence. The
existing ranked rows keep their saved rank numbers when sharing changes.

The OVERRIDE DOT has fixed position 2 with sharing ON. Its single, steady
swatch resets to Dark Grey (`#6B737B`). The Grey/Orange pair belongs to the
OVERRIDE FRAME. Sharing OFF hides OVERRIDE rows and the banner, and packs the
nine remaining fixed DOT positions from 1 to 9. For example, Thumbnail Check
moves from position 3 to 2 without altering a rank. Applicable enabled dots
appear together, in fixed order, even when a different condition supplies
the Album NAME or FRAME.

The Album Status Key uses four columns, **STATUS DOTS**, **ALBUM CARD FRAMES**,
**BANNERS**, and **COMP TRACK ROWS**. It projects active colors, enabled
conditions, treatments and counts. Sharing OFF hides the OVERRIDE entries
there too. Verify the same changes against the Settings lists and actual
card or report; a preview swatch by itself is presentation.

Save through **Save Media Classification**. Coordinated sharing requires
authorized access to the same PostgreSQL service. Standalone Windows serves
its local preferences. This sharing preference is independent of Windows
Shared/Network SQLite, artwork coordination and each client's directory choices.
Sharing and palette edits leave catalog ownership and verified artwork-write
evidence with their existing authorities.

## Persistence and portable `.SPL`

Media Classification is stored in Config v5 under
`media_classification`. Both clients validate the shared schema and preserve
existing customizations through normal Config v5 load/save and migration.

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
