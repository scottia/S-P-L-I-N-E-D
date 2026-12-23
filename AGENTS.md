# Working on SPLINED v4

SPLINED helps people choose, improve and save artwork for the music they own.
[Read the product design](docs/splined-v4-design.md) for the experience in
Windows and WebGUI and the work planned for each stage.

The owner’s product decisions set the direction. Reuse working source where
it serves that design. An existing implementation alone does not make a
feature, restriction or dependency a requirement.

## Design from the user's task

- Start with the result the person wants. Explain what they will see, what
  they need to choose and what SPLINED can do for them.
- Design for two complete clients. Keep the outcome consistent and let each
  platform use its own interface and storage.
- Use the library relationships Navidrome supplies. Preserve ownership,
  credit order and appearances. Offer standalone local folders and keep
  the plugin optional.
- Keep normal browsing local. Reuse finished artwork at full quality.
  Ask MusicBrainz for missing information or when the user requests it.
- Before adding a service, setting or rule, identify the user need it solves.
  Bring unresolved product choices to the owner.

## Protect the library

Each installation owns its own catalog, settings and jobs. Windows uses SQLite.
WebGUI uses PostgreSQL. Read existing music and images directly from the
chosen library. Keep credentials private.

Only change artwork the user has chosen. In audio files, change only the
intended front picture. Preserve audio, other pictures, tags, identifiers
and tag versions. Keep original WebP files intact. Verify each result and
leave the original untouched if the operation cannot be verified.

## Work with the owner

Open a draft against `dev-v4` before making changes. Reuse the existing
draft for its approved scope. Keep the design and its discussion together.
Describe what changed, what was checked and what remains open.
Wait for the owner to authorize each development stage.

Respect repository protections and required checks. Never push directly
to a protected branch or bypass review. Check the proposed merge, resolve
review threads and confirm required checks passed on the current revision.
Obtain separate owner approval for each merge, promotion to `main` and
publication.

<details>
<summary>Shared product commitments</summary>

- ART-004 preserves the relationship between an artist and each album.
- LIFE-001..009 covers the user's selection, progress and verified results.
  WEB-LIFE-001..009 applies those outcomes to browser and background work.
- AUDIO-INTEGRITY-001..006 protects audio and metadata during artwork changes.

### Permanent canonical policy revision validation

Review protected contract changes separately from changes to their checks.
Keep required safeguards in effect.

</details>
