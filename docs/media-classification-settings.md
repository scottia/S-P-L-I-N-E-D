# Media Classification and Shared Settings

> **Owner-approved specification:** v3.0.39 Rev. 3. This document and
> [`schema/media-classification-settings.json`](../schema/media-classification-settings.json)
> supersede earlier fixed-color, forbidden-color, fixed-dot-order, and
> hard-coded presentation-ranking instructions. Media State, COMP, and
> Lifecycle policies remain authoritative for functional definitions and
> engineering behavior.

Windows and WebGUI expose the same compact Media Classification workspace.
The section appears directly above Artwork. Existing controls are relocated,
not duplicated. Media Classification uses the existing OLED Chroma Wheel,
Hue Range, and Brightness controls for every editable presentation swatch.
Artwork owns Enhancement Defaults, named enhancement presets, Resolution
Range, and artwork/embedding behavior.

## Presentation groups

Rank 1 is highest. Rank controls are present only for ranked classifications.
DOTS, BANNERS, and OVERRIDE are non-rankable.

| Group | Baseline ranked order | Presentation |
| --- | --- | --- |
| Artist file-list name | Default Cyan; Missing Art Yellow; Mismatched Purple; Complete Green | One enabled highest-ranked applicable classification |
| Album name | Default Cyan; Missing Art Yellow; Cover Present Orange; Mismatched Purple; Complete Green; Error Red | One enabled highest-ranked applicable classification; optional WebP conditions where shown |
| Album cover frame | Default Cyan; Thumbnail Check Orange/Purple; COMP Check Green/Purple; Mismatched Purple; Cover Present Orange/Blue; Error Red; Complete Green | One enabled highest-ranked applicable frame; mixed-color frames are retained |
| Album status dot | Default Cyan; Override Grey/Orange; Thumbnail Check Orange/Purple; COMP Check Green/Purple; Mismatched Purple; Cover Present Orange; Animated WebP Blue; Error Red; Complete WebP Green/Blue; Complete Green | Every enabled applicable dot; configured mixed dots blink |
| COMP report track | Default Cyan rank 1; Cover Present Orange rank 2; Mismatched Purple rank 3; Complete Green rank 4; Error Red rank 5 | One enabled highest-ranked applicable classification |
| Album card banner | COMPILED, FEATURED ON, SOUNDTRACK, VARIOUS, ARTIST, and sharing-only OVERRIDE | Configurable name, background, frame, and letters; non-rankable |

The exact baseline keys, labels, colors, mixed pairs, blink flags, WebP options,
and six banners are serialized in the shared schema. Changing supported
colors, enabled conditions, or ranks is a Config v5 Settings operation and
does not require a source change or recompilation. Moving COMP Green from rank
4 to rank 5 therefore changes which applicable COMP state wins immediately.

Every rankable row has a configurable color, Enable control, and standard
Baseline Reset. Reset restores that row's owner baseline. Each of the five
classification surfaces has Disable Color; it neutralizes only that surface's
presentation and retains its states, chosen colors, enabled rows, ranks, and
evidence. Neutral presentation follows the active Dark, Chalk, or Light theme.

## Album Status Key

The key preserves the four illustrated columns in this order: **STATUS DOTS**,
**ALBUM CARD FRAMES**, **BANNERS**, and **COMP TRACK ROWS**. It uses the same
current Settings colors, mixed treatments, blinking dots, enabled rows, ranks,
fixed orders, and live inventory counts as the client surface. It never derives
state from a color.

Sharing OFF removes every OVERRIDE control, classification, banner, and key
entry. The underlying coordination record and preferences remain unchanged.

## OVERRIDE and sharing

The Media Classification sharing switch controls optional portable/shared
presentation settings and OVERRIDE visibility. It does not manufacture
opposing-client evidence. An actual OVERRIDE is rendered only when the existing
coordination layer has a verified opposing-writer record applicable to that
Album or COMP track.

Independent override precedence, saved preferences, coordination revisions,
SWAP COMP, SAVE COMP, and artwork-processing behavior remain intact. Toggling
sharing never creates, edits, or deletes a coordination record.

## Persistence and portable `.SPL`

Media Classification is stored in Config v5 under
`media_classification`. Both clients validate the shared schema and preserve
existing customizations through normal Config v5 load/save and migration.

**IMPORT SETTINGS** and **EXPORT SETTINGS** use a versioned, non-JSON `.SPL`
text document containing TOML. This portable Config v5 transfer is separate
from the existing Windows backup/restore archive workflow.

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

The original backup/restore system remains separately available for selected
Config v5, credentials, interface state, databases, diagnostics, and snapshots.
Its protected archives and restore semantics are not replaced by portable
Settings transfer.

## Functional separation

Media State, COMP, and Lifecycle continue to define states, verified evidence,
completion criteria, error meaning, database authority, batch pinning,
coordination, and AUDIO-INTEGRITY. Media Classification owns only configurable
presentation conditions, colors, and ranks.

Renderers follow this sequence:

1. read indexed and verified functional evidence;
2. determine every applicable semantic condition;
3. hide sharing-only OVERRIDE presentation when sharing is off;
4. filter disabled rows and neutralized surfaces;
5. apply the user-configured rank to rankable groups;
6. render the configured theme-aware color, mixed frame, or blinking dot.

No source may reverse that sequence or infer semantic state from the resulting
display color.
