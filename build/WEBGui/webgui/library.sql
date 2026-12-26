-- Run exactly once against an empty store. The two clients never connect to one another.
CREATE TABLE installation (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    owner_id TEXT NOT NULL,
    client TEXT NOT NULL
);
CREATE TABLE tracks (
    path TEXT PRIMARY KEY,
    album_key TEXT NOT NULL,
    album TEXT NOT NULL,
    artist TEXT NOT NULL,
    title TEXT NOT NULL,
    recording TEXT NOT NULL,
    release_id TEXT NOT NULL,
    compilation INTEGER NOT NULL CHECK (compilation IN (0,1)),
    cover TEXT NOT NULL,
    source_track TEXT NOT NULL,
    participants TEXT NOT NULL,
    song_key TEXT
);
CREATE TABLE credits (
    path TEXT NOT NULL REFERENCES tracks(path) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    artist_id TEXT NOT NULL,
    PRIMARY KEY (path, position)
);
CREATE TABLE verified_art (
    path TEXT PRIMARY KEY,
    recording TEXT NOT NULL,
    source_album TEXT NOT NULL,
    source_digest TEXT NOT NULL,
    picture_digest TEXT NOT NULL,
    side INTEGER NOT NULL CHECK (side > 0)
);

CREATE INDEX recordings ON tracks(recording, compilation);

-- Navidrome song lookup
CREATE INDEX navidrome_song_title ON tracks(song_key);

CREATE VIEW comp_albums AS
SELECT dest.path AS target, src.album_key, src.album, src.cover, dest.recording
FROM tracks dest JOIN tracks src
  ON src.song_key=dest.song_key
WHERE dest.compilation = 1 AND src.compilation = 0 AND src.album_key <> dest.album_key
UNION
SELECT dest.path AS target, src.album_key, src.album, src.cover, dest.recording
FROM tracks dest JOIN tracks src
  ON src.recording = dest.recording AND src.compilation = 0
WHERE dest.compilation = 1 AND dest.recording <> ''
  AND (src.song_key IS NULL OR dest.song_key IS NULL)
  AND EXISTS (
    SELECT 1 FROM credits d JOIN credits s ON d.artist_id = s.artist_id
    WHERE d.path = dest.path AND s.path = src.path AND d.artist_id <> ''
  );

CREATE VIEW local_covers AS
SELECT path AS target, album_key, album, cover, '' AS picture_digest
FROM tracks WHERE compilation = 0 AND cover <> ''
UNION ALL
SELECT target, album_key, album, cover, '' FROM comp_albums WHERE cover <> ''
UNION ALL
-- Only a previous approval for this same recording and source album can
-- supply a missing picture. Recheck its bytes before displaying or embedding.
SELECT DISTINCT a.target, a.album_key, a.album, v.path, v.picture_digest
FROM comp_albums a
JOIN verified_art v ON v.source_album=a.album_key
JOIN tracks t ON t.path=v.path AND t.recording=v.recording
JOIN tracks d ON d.path=a.target
WHERE a.cover='' AND t.compilation=1 AND t.path<>a.target
  AND (CASE WHEN t.song_key IS NOT NULL AND d.song_key IS NOT NULL
    THEN t.song_key=d.song_key
    ELSE a.recording<>'' AND t.recording=a.recording END)
  AND EXISTS (
    SELECT 1 FROM credits d JOIN credits s ON d.artist_id=s.artist_id
    WHERE d.path=a.target AND s.path=t.path
  );
