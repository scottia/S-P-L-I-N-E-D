ALTER TABLE album_categories
    DROP CONSTRAINT album_categories_category_check,
    ADD CONSTRAINT album_categories_category_check CHECK(category IN (
        '', 'artist', 'various-artists', 'soundtracks', 'fallback',
        'misc-curated', 'misc-undefined'
    ));
