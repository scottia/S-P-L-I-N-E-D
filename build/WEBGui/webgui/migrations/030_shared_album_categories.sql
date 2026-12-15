ALTER TABLE album_category_overrides
    DROP CONSTRAINT album_category_overrides_category_check,
    ADD CONSTRAINT album_category_overrides_category_check CHECK(category IN (
        '', 'artist', 'various-artists', 'soundtracks', 'fallback',
        'misc-curated', 'misc-undefined'
    )),
    ADD COLUMN updated_by TEXT
        CHECK (updated_by IN ('webgui', 'windows'));

COMMENT ON TABLE album_category_overrides IS
    'Shared operator Album category choices. An empty category explicitly restores Automatic; no row means no shared choice.';
