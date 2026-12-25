-- Additional Windows workspace tables. The catalog owns all track and album rows.
CREATE TABLE IF NOT EXISTS installation (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    owner_id TEXT NOT NULL,
    client TEXT NOT NULL CHECK (client = 'windows')
);

-- Optional Navidrome relationships, valid only for the published catalog track.
CREATE TABLE IF NOT EXISTS navidrome_links (
    track_key TEXT PRIMARY KEY COLLATE NOCASE REFERENCES tracks(track_key) ON DELETE CASCADE,
    source_track TEXT NOT NULL UNIQUE,
    source_album TEXT NOT NULL,
    recording TEXT NOT NULL,
    release_id TEXT NOT NULL,
    compilation INTEGER NOT NULL CHECK (compilation IN (0,1)),
    credits TEXT NOT NULL,
    participants TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_nav_song_title ON navidrome_links(json_extract(participants, '$.song_key'));
CREATE INDEX IF NOT EXISTS idx_nav_recording ON navidrome_links(recording);
CREATE INDEX IF NOT EXISTS idx_workspace_track_path ON tracks(path COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS embed_jobs (
    id INTEGER PRIMARY KEY,
    album_path TEXT NOT NULL,
    album_key TEXT NOT NULL DEFAULT '',
    release_mbid TEXT NOT NULL DEFAULT '',
    applied_inventory TEXT NOT NULL DEFAULT '',
    label TEXT NOT NULL,
    thumbnail BLOB NOT NULL,
    side INTEGER NOT NULL,
    cover_width INTEGER NOT NULL DEFAULT 0,
    cover_height INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL,
    completed INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'staged',
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS embed_jobs_state_id ON embed_jobs(state, id);
CREATE UNIQUE INDEX IF NOT EXISTS embed_jobs_one_active_album_v2
ON embed_jobs(album_path) WHERE state IN ('staged','queued','running','paused');
