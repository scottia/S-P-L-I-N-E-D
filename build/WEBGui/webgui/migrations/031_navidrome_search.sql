-- Keep search preferences separate from the imported identity and verified art.
CREATE TABLE artist_search_queries (
    artist_key TEXT PRIMARY KEY REFERENCES artists(artist_key) ON DELETE CASCADE,
    search_name TEXT,
    search_mbid TEXT
);

ALTER TABLE artists ADD COLUMN navidrome_sort_name TEXT NOT NULL DEFAULT '';
ALTER TABLE artists ADD COLUMN navidrome_roles TEXT[] NOT NULL DEFAULT '{}';
ALTER TABLE artists ADD COLUMN navidrome_cover TEXT NOT NULL DEFAULT '';

CREATE TABLE navidrome_schedule (
    singleton BOOLEAN PRIMARY KEY CHECK (singleton),
    minutes INTEGER NOT NULL DEFAULT 0,
    next_scan TIMESTAMPTZ
);
INSERT INTO navidrome_schedule(singleton) VALUES (true);
