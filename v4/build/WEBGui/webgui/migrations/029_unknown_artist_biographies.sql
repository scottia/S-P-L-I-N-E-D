CREATE TABLE IF NOT EXISTS unknown_artist_biographies (
    selection_id TEXT PRIMARY KEY,
    generated TEXT NOT NULL,
    original TEXT NOT NULL DEFAULT '',
    related_artist_id TEXT NOT NULL DEFAULT '',
    related_artist_name TEXT NOT NULL DEFAULT '',
    active BOOLEAN NOT NULL DEFAULT TRUE
);
