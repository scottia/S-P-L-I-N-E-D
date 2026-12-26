-- A single-artist refresh can find a newer provider ID before the next
-- library import replaces the directory and its track relationships.
ALTER TABLE artists ADD COLUMN navidrome_artist_id TEXT;
