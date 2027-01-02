//! Connected mode uses the API artist directory and the selected server's file relationships.
//! The artist picker never builds an identity from a folder or a tag in this mode.
use crate::review_storage::sha256_hex;
use crate::{
    config::Config,
    library::{Result, Setup},
    media_database::{self, MediaSnapshot},
    review_storage::checked,
};
use rusqlite::{Connection, OptionalExtension, params};
use serde::Deserialize;
use serde_json::Value;
use std::sync::{Mutex, OnceLock};
use std::time::SystemTime;

#[derive(Debug, Clone, PartialEq, Eq)]
struct Source {
    path: PathBuf,
    modified: SystemTime,
    length: u64,
    scope: String,
    music: PathBuf,
    comp: PathBuf,
}
impl Source {
    fn read(setup: &Setup) -> Result<Self> {
        let storage = setup
            .workspace
            .storage()
            .ok_or("Missing Windows installation")?;
        let path = checked(&storage.path("config_windows").join("navidrome.jsonl"))?;
        let stat = path.metadata()?;
        Ok(Self {
            path,
            modified: stat.modified()?,
            length: stat.len(),
            scope: setup.navidrome.clone(),
            music: setup.music.clone(),
            comp: setup.comp_folder.clone(),
        })
    }
}
static CURRENT: OnceLock<Mutex<Option<Arc<Directory>>>> = OnceLock::new();
use std::{
    collections::{BTreeMap, BTreeSet, HashMap, HashSet},
    fs,
    path::{Path, PathBuf},
    sync::Arc,
};

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Directory {
    pub ids: BTreeMap<String, String>,
    pub(crate) sort_names: HashMap<String, String>,
    pub(crate) album_artists: HashMap<String, Vec<String>>,
    pub albums: BTreeMap<String, BTreeSet<String>>,
    pub tracks: HashMap<String, BTreeMap<String, BTreeSet<String>>>,
    pub(crate) track_credits: HashMap<String, Vec<String>>,
    pub(crate) album_files: HashMap<String, Vec<String>>,
    pub owners: HashMap<String, BTreeSet<String>>,
    pub mbids: BTreeMap<String, String>,
    song_keys: HashMap<String, BTreeSet<String>>,
    identities: HashMap<String, String>,
    pub version: String,
    source: Option<Source>,
}

#[derive(Deserialize)]
struct Artist {
    name: String,
    #[serde(default, rename = "sortName")]
    sort_name: Option<String>,
    roles: Vec<String>,
    #[serde(default, rename = "musicBrainzId")]
    mbid: String,
}

#[derive(Deserialize)]
struct End {
    scope: String,
    count: usize,
    sha256: String,
    artists: HashMap<String, Artist>,
}

#[derive(Deserialize)]
struct Track {
    album_id: String,
    track_id: String,
    path: String,
    title: String,
    artist: String,
    album: String,
    compilation: bool,
    credits: Vec<String>,
    participants: Value,
    recording: String,
    release_id: String,
}

fn song_title(title: &str) -> String {
    use unicode_casefold::UnicodeCaseFold;
    use unicode_normalization::UnicodeNormalization;
    title
        .nfc()
        .case_fold()
        .filter(|c| c.is_alphanumeric())
        .collect()
}

// Broaden only the review list. Keep version words for verification.
fn review_title(title: &str) -> String {
    for (open, close) in [('(', ')'), ('[', ']')] {
        if let Some((base, version)) = title
            .trim_end()
            .strip_suffix(close)
            .and_then(|s| s.rsplit_once(open))
            && !version.is_empty()
            && !version.contains([open, close])
        {
            return song_title(base);
        }
    }
    song_title(title)
}

#[test]
fn review_titles_and_display_delimiters_are_not_artist_identity() {
    assert_eq!(review_title("Title (Mix)"), song_title("Title?"));
    assert_ne!(song_title("Title (Mix)"), song_title("Title?"));
    for delimiter in [" // ", " • ", "; ", "\\\\", "\0"] {
        assert_eq!(
            credit_text(&format!("A/B{delimiter}Guest")),
            ["a/b", "guest"]
        );
    }
    let imported = credit_text("A/B • Zebra • Amber");
    assert_eq!(credit_text("A/B\0Zebra\0Amber"), imported);
    assert_ne!(credit_text("A/B\0Amber\0Zebra"), imported);
    assert_ne!(credit_text("A/B\0Zebra"), imported);
}

fn credit_text(text: &str) -> Vec<String> {
    // scan_tags::read_all joins separate ARTIST values with NUL.
    text.replace("//", ";")
        .split([';', '•', '\\', '\0'])
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_lowercase)
        .collect()
}

/// Precompute once at import, never while browsing artists. Keep the original fields.
pub(crate) fn index_song(data: &mut Value, title: &str, credits: &[String]) {
    let Some(meta) = data.as_object_mut() else {
        return;
    };
    meta.remove("song_key");
    let title = song_title(title);
    if title.is_empty() || credits.is_empty() || credits.iter().any(|id| id.trim().is_empty()) {
        return;
    }
    let mut ids = credits.to_vec();
    ids.sort();
    ids.dedup();
    let key = serde_json::json!([ids, title]).to_string();
    if key.len() < 2000 {
        meta.insert("song_key".into(), Value::String(key));
    }
}

/// Upgrade stored v4 links in place without reimporting the host export.
pub(crate) fn rebuild_song_keys(db: &Connection) -> Result<()> {
    let mut read = db.prepare(
        "SELECT n.track_key, t.title, n.credits FROM navidrome_links n
         JOIN tracks t ON t.track_key=n.track_key",
    )?;
    let rows = read
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
            ))
        })?
        .collect::<rusqlite::Result<Vec<_>>>()?;
    let mut update = db.prepare(
        "UPDATE navidrome_links SET participants=CASE WHEN ?1 IS NULL
            THEN json_remove(participants,'$.song_key') ELSE json_set(participants,'$.song_key',?1) END
         WHERE track_key=?2",
    )?;
    for (id, title, credits) in rows {
        let credits: Vec<String> = serde_json::from_str(&credits)?;
        let mut data = serde_json::json!({});
        index_song(&mut data, &title, &credits);
        update.execute(params![data["song_key"].as_str(), id])?;
    }
    Ok(())
}

struct Input {
    tracks: Vec<Track>,
    end: End,
    directory: Directory,
}

impl Input {
    fn read(path: &Path, scope: &str) -> Result<Self> {
        let bytes = fs::read(checked(path)?)?;
        let content = bytes.strip_suffix(b"\n").unwrap_or(&bytes);
        let split = content
            .iter()
            .rposition(|&b| b == b'\n')
            .ok_or("Incomplete Navidrome export")?;
        let end: End = serde_json::from_slice(&content[split + 1..])?;
        let version = sha256_hex(&content[..=split]);
        if end.scope != scope || end.count == 0 || end.artists.is_empty() || version != end.sha256 {
            return Err("Invalid Navidrome library, record count or content digest".into());
        }
        let mut directory = Directory {
            version: sha256_hex(&bytes),
            ..Default::default()
        };
        let mut names = HashMap::new();
        for artist in end.artists.values() {
            *names.entry(artist.name.to_lowercase()).or_insert(0) += 1;
        }
        let mut labels = HashMap::new();
        for (id, artist) in &end.artists {
            if artist.name.is_empty() || id.is_empty() {
                return Err("Missing Navidrome artist".into());
            }
            // Disambiguate a display label only. Never collapse two server IDs.
            let label = if names[&artist.name.to_lowercase()] > 1 {
                format!("{} [{}]", artist.name, id)
            } else {
                artist.name.clone()
            };
            if artist.roles.is_empty() {
                return Err("Missing Navidrome roles".into());
            }
            if let Some(sort_name) = &artist.sort_name {
                directory
                    .sort_names
                    .insert(label.clone(), sort_name.clone());
            }
            // Use the server's existing artist identifier to match aliases only.
            let mbid = artist.mbid.trim().to_ascii_lowercase();
            if mbid != "00000000-0000-0000-0000-000000000000"
                && crate::compilation::extract_mbids(&mbid).first() == Some(&mbid)
            {
                directory.identities.insert(id.clone(), mbid);
            }
            labels.insert(id.clone(), label);
        }
        let mut tracks = Vec::new();
        let mut paths = HashSet::new();
        let mut ids = HashSet::new();
        for line in content[..split].split(|&b| b == b'\n') {
            let mut track: Track = serde_json::from_slice(line)?;
            index_song(&mut track.participants, &track.title, &track.credits);
            if let Some(song) = track.participants["song_key"].as_str() {
                directory
                    .song_keys
                    .entry(review_title(&track.title))
                    .or_default()
                    .insert(song.to_owned());
            }
            let path = Path::new(&track.path);
            if track.track_id.is_empty()
                || track.album_id.is_empty()
                || !ids.insert(track.track_id.to_lowercase())
                || !paths.insert(track.path.to_lowercase())
                || track.path.contains([':', '\\'])
                || track.path.split('/').any(|s| {
                    s.is_empty()
                        || s == "."
                        || s == ".."
                        || matches!(s.to_ascii_lowercase().as_str(), "v4_common" | "v2_common")
                })
                || !path.extension().is_some_and(|e| {
                    e.eq_ignore_ascii_case("mp3") || e.eq_ignore_ascii_case("flac")
                })
            {
                return Err("Duplicate or invalid Navidrome path or ID".into());
            }
            let key = format!("nd:{scope}:{}", track.album_id);
            // Use the native primary artist for the default picker. Keep the entire
            // ordered artist relationship for appearances and compilation matches.
            let primary = field(&track, "artist_id");
            let label = labels.get(primary).ok_or("Unknown primary artist")?;
            let credits = track.participants["roles"]["artist"]
                .as_array()
                .ok_or("Missing credits")?;
            if !credits
                .iter()
                .map(|c| c["id"].as_str())
                .eq(track.credits.iter().map(|id| Some(id.as_str())))
            {
                return Err("Inconsistent Navidrome track credits".into());
            }
            directory.ids.insert(label.clone(), primary.to_owned());
            directory.mbids.insert(
                label.to_ascii_lowercase(),
                end.artists[primary].mbid.clone(),
            );
            let owner = field(&track, "album_artist_id");
            if !labels.contains_key(owner) {
                return Err("Unknown album owner".into());
            }
            let mut owners = vec![owner];
            if let Some(roles) = track.participants["roles"]["albumartist"].as_array() {
                for r in roles {
                    owners.push(r["id"].as_str().ok_or("Invalid album artist")?);
                }
            }
            for id in owners {
                let label = labels.get(id).ok_or("Unknown album credit")?;
                directory
                    .albums
                    .entry(label.clone())
                    .or_default()
                    .insert(key.clone());
                // Keep every album credit searchable, but a guest in the
                // albumartist list does not own the primary artist's album.
                if id == owner {
                    directory
                        .owners
                        .entry(label.clone())
                        .or_default()
                        .insert(key.clone());
                }
            }
            directory.album_files.entry(key.clone()).or_default().push(track.path.clone());
            let credited = directory.track_credits.entry(track.path.to_ascii_lowercase()).or_default();
            for id in &track.credits {
                let label = labels.get(id).ok_or("Unknown track credit")?;
                credited.push(label.clone());
                directory
                    .albums
                    .entry(label.clone())
                    .or_default()
                    .insert(key.clone());
                directory
                    .tracks
                    .entry(label.clone())
                    .or_default()
                    .entry(key.clone())
                    .or_default()
                    .insert(track.path.clone());
            }
            tracks.push(track);
        }
        if tracks.len() != end.count {
            return Err("Incomplete Navidrome import".into());
        }
        // Index both owners and track credits for album searches without
        // scanning the whole artist directory for every result.
        for (name, keys) in &directory.albums {
            for key in keys {
                directory
                    .album_artists
                    .entry(key.clone())
                    .or_default()
                    .push(name.clone());
            }
        }
        Ok(Self {
            tracks,
            end,
            directory,
        })
    }

    fn check_files(&self, cfg: &Setup) -> Result<HashMap<PathBuf, Option<PathBuf>>> {
        let mut groups = HashMap::<PathBuf, HashSet<String>>::new();
        for t in &self.tracks {
            let file = mapped(&cfg.music, &t.path);
            let folder = file.parent().ok_or("Missing album folder")?;
            groups
                .entry(folder.to_owned())
                .or_default()
                .insert(file.file_name().unwrap().to_string_lossy().to_lowercase());
        }
        let mut covers = HashMap::new();
        for (folder, mut names) in groups {
            let mut images = HashMap::new();
            for entry in fs::read_dir(checked(&folder)?)? {
                let entry = entry?;
                if !entry.file_type()?.is_file() {
                    continue;
                }
                let key = entry.file_name().to_string_lossy().to_lowercase();
                names.remove(&key);
                if key.starts_with("cover.") {
                    images.insert(key, entry.path());
                }
            }
            if !names.is_empty() {
                return Err("Missing track in the mapped Navidrome library".into());
            }
            let cover = ["cover.jpg", "cover.jpeg", "cover.png", "cover.webp"]
                .iter()
                .find_map(|n| images.remove(*n));
            covers.insert(folder, cover);
        }
        Ok(covers)
    }

    fn publish(&self, db: &mut Connection, cfg: &Setup) -> Result<()> {
        // Do all filesystem work before taking the SQLite writer lock.
        let covers = self.check_files(cfg)?;
        if self.directory.source.as_ref() != Some(&Source::read(cfg)?) {
            return Err("The Navidrome inventory changed during import".into());
        }
        let tx = db.transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)?;
        tx.execute_batch(
            "CREATE TABLE IF NOT EXISTS navidrome_import(
          singleton INTEGER PRIMARY KEY CHECK(singleton=1),scope TEXT NOT NULL, music TEXT NOT NULL,
          fingerprint TEXT NOT NULL, refreshed TEXT NOT NULL)",
        )?;
        let prior = tx
            .query_row(
                "SELECT scope,music,fingerprint FROM navidrome_import",
                [],
                |r| {
                    Ok((
                        r.get::<_, String>(0)?,
                        r.get::<_, String>(1)?,
                        r.get::<_, String>(2)?,
                    ))
                },
            )
            .optional()?;
        let root = cfg.music.to_str().ok_or("Invalid music folder")?;
        if let Some((scope, music, version)) = prior {
            if scope != self.end.scope || music != root {
                return Err("Choose a fresh v4 workspace for another library".into());
            }
            if version == self.directory.version
                && tx.query_row("SELECT count(*) FROM navidrome_links", [], |r| {
                    r.get::<_, i64>(0)
                })? == self.end.count as i64
            {
                return Ok(());
            }
        } else if tx.query_row("SELECT EXISTS(SELECT 1 FROM albums)", [], |r| {
            r.get::<_, bool>(0)
        })? {
            return Err("Start with a fresh v4 database before connecting Navidrome".into());
        }
        if tx.query_row("SELECT EXISTS(SELECT 1 FROM embed_jobs WHERE state IN ('staged','queued','running','paused'))",[],|r|r.get::<_,bool>(0))? {
            return Err("Navidrome import deferred while embedding jobs are pending".into());
        }
        let mut albums = BTreeMap::new();
        for t in &self.tracks {
            let key = format!("nd:{}:{}", self.end.scope, t.album_id);
            let row = albums.entry(key).or_insert((t, 0, false));
            row.1 += 1;
            row.2 |= t.compilation
                || (!cfg.comp_folder.as_os_str().is_empty()
                    && Path::new(&t.path).starts_with(&cfg.comp_folder));
        }
        tx.execute_batch("DELETE FROM navidrome_links; DELETE FROM tracks;")?;
        {
            let mut artist=tx.prepare("INSERT INTO artists(artist_key,artist_name,musicbrainz_artistid,primary_path,created_at,updated_at,last_seen_at,splined_version)
                VALUES(?,?,?,? ,datetime('now'),datetime('now'),datetime('now'),?) ON CONFLICT(artist_key) DO UPDATE SET artist_name=excluded.artist_name,musicbrainz_artistid=excluded.musicbrainz_artistid,primary_path=excluded.primary_path")?;
            let mut album=tx.prepare("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,musicbrainz_releasegroupid,release_year,compilation,path,representative_file,tag_signature,track_count,cover_found,cover_path,created_at,updated_at,last_seen_at,splined_version)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,datetime('now'),datetime('now'),datetime('now'),?)
              ON CONFLICT(album_key) DO UPDATE SET artist_key=excluded.artist_key,album_name=excluded.album_name,musicbrainz_albumid=excluded.musicbrainz_albumid,musicbrainz_releasegroupid=excluded.musicbrainz_releasegroupid,release_year=excluded.release_year,compilation=excluded.compilation,path=excluded.path,representative_file=excluded.representative_file,track_count=excluded.track_count,cover_path=excluded.cover_path,cover_found=excluded.cover_found")?;
            for (key, (t, total, comp)) in albums {
                let file = mapped(&cfg.music, &t.path);
                let folder = file.parent().ok_or("No album folder")?;
                let cover = covers[folder].as_ref();
                let id = field(t, "album_artist_id");
                let owner = &self.end.artists[id];
                artist.execute(params![
                    id,
                    owner.name,
                    owner.mbid,
                    folder.parent().unwrap_or(folder).to_string_lossy(),
                    env!("CARGO_PKG_VERSION")
                ])?;
                album.execute(params![
                    key,
                    id,
                    t.album,
                    t.release_id,
                    field(t, "mbz_release_group_id"),
                    field(t, "date").chars().take(4).collect::<String>(),
                    comp,
                    folder.to_string_lossy(),
                    file.to_string_lossy(),
                    t.track_id,
                    total,
                    cover.is_some(),
                    cover.map(|p| p.to_string_lossy().into_owned()),
                    env!("CARGO_PKG_VERSION")
                ])?;
            }
            let mut track=tx.prepare("INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_recordingid,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version)
             VALUES(?,?,?,?,?,?,?,?,0,datetime('now'),?)")?;
            let mut link=tx.prepare("INSERT INTO navidrome_links(track_key,source_track,source_album,recording,release_id,compilation,credits,participants) VALUES(?1,?1,?2,?3,?4,?5,?6,?7)")?;
            for t in &self.tracks {
                let key = format!("nd:{}:{}", self.end.scope, t.album_id);
                track.execute(params![
                    t.track_id,
                    key,
                    mapped(&cfg.music, &t.path).to_string_lossy(),
                    t.title,
                    t.artist,
                    t.recording,
                    field(t, "mbz_artist_id"),
                    t.participants["size"].as_i64().unwrap_or(0),
                    env!("CARGO_PKG_VERSION")
                ])?;
                link.execute(params![
                    t.track_id,
                    key,
                    t.recording,
                    t.release_id,
                    t.compilation
                        || (!cfg.comp_folder.as_os_str().is_empty()
                            && Path::new(&t.path).starts_with(&cfg.comp_folder)),
                    serde_json::to_string(&t.credits)?,
                    t.participants.to_string()
                ])?;
            }
        }
        tx.execute_batch(
            "DELETE FROM albums WHERE album_key NOT IN (SELECT DISTINCT album_key FROM tracks);
            DELETE FROM artists WHERE artist_key NOT IN (SELECT DISTINCT artist_key FROM albums);",
        )?;
        tx.execute(
            "INSERT OR REPLACE INTO navidrome_import VALUES(1,?,?,?,datetime('now'))",
            params![self.end.scope, root, self.directory.version],
        )?;
        tx.execute("UPDATE catalog_index_state SET active_generation_id=?, catalog_state='ready',updated_at=datetime('now') WHERE singleton=1",[&self.directory.version])?;
        tx.commit()?;
        Ok(())
    }
}

fn field<'a>(t: &'a Track, key: &str) -> &'a str {
    t.participants[key].as_str().unwrap_or_default()
}

pub(crate) fn mapped(root: &Path, rel: &str) -> PathBuf {
    root.join(rel.split('/').collect::<PathBuf>())
}

fn cover(folder: &Path) -> Option<PathBuf> {
    ["cover.jpg", "cover.jpeg", "cover.png", "cover.webp"]
        .iter()
        .map(|n| folder.join(n))
        .find(|p| p.is_file() && checked(p).is_ok())
}

pub fn connected(config: &Config) -> Result<Option<Setup>> {
    let Some(storage) = config.storage() else {
        return Ok(None);
    };
    let path = checked(&storage.path("config_windows").join("config.toml"))?;
    if !path.try_exists()? {
        return Ok(None);
    }
    let mut setup: Setup = toml::from_str(&fs::read_to_string(path)?)?;
    if !setup.navidrome_api {
        return Ok(None);
    }
    if setup.navidrome.is_empty() || setup.music != Path::new(&config.library.music_library) {
        return Err("Check the Navidrome library and mapped Windows folder".into());
    }
    setup.workspace = config.clone();
    setup.apply_workspace();
    Ok(Some(setup))
}

pub fn changed(config: &Config, active: Option<&Directory>) -> Result<bool> {
    let Some(cfg) = connected(config)? else {
        return Ok(false);
    };
    Ok(active.and_then(|dir| dir.source.as_ref()) != Some(&Source::read(&cfg)?))
}

pub(crate) fn cached_directory(setup: &Setup, db: &Connection) -> Result<Arc<Directory>> {
    let version: String = db.query_row(
        "SELECT fingerprint FROM navidrome_import WHERE singleton=1 AND scope=? AND music=?",
        params![setup.navidrome, setup.music.to_string_lossy()],
        |row| row.get(0),
    )?;
    let lock = CURRENT
        .get_or_init(Default::default)
        .lock()
        .map_err(|_| "Artist directory unavailable")?;
    lock.as_ref()
        .filter(|d| d.version == version)
        .cloned()
        .ok_or("Navidrome inventory changed".into())
}

pub fn snapshot(config: &Config, setup: &Setup) -> Result<MediaSnapshot> {
    let storage = config.storage().ok_or("Missing installation")?;
    let store = crate::review_storage::Storage::new(storage.root().to_owned())?.with_workspace()?;
    let source = Source::read(setup)?;
    let mut db = crate::library::open(&store, setup)?;
    let mapper = media_database::workspace_mapper(&db, config)?;
    let path = media_database::database_path(&config.scan.cache_dir);
    let directory = match cached_directory(setup, &db) {
        Ok(d) if d.source.as_ref() == Some(&source) => d,
        _ => {
            let mut input = Input::read(&source.path, &setup.navidrome)?;
            input
                .directory
                .version
                .push_str(&sha256_hex(setup.comp_folder.to_string_lossy().as_bytes()));
            input.directory.source = Some(source);
            input.publish(&mut db, setup)?;
            let dir = Arc::new(input.directory);
            *CURRENT
                .get_or_init(Default::default)
                .lock()
                .map_err(|_| "Artist directory unavailable")? = Some(dir.clone());
            dir
        }
    };
    Ok(media_database::connected_snapshot(
        &db, &path, &mapper, directory,
    )?)
}

#[derive(Debug, Copy, Clone, PartialEq, Eq, PartialOrd, Ord)]
enum SongMatch {
    Album,
    Collection,
    Verified,
    ExtraCredits,
    Alternate,
}

struct SongSource {
    kind: SongMatch,
    path: PathBuf,
    album_key: String,
    album_title: String,
    album_artist: String,
    release: String,
    group: String,
    digest: String,
}

impl SongSource {
    fn verified_front(&self) -> bool {
        self.kind == SongMatch::Verified
            && self.digest.len() == 64
            && checked(&self.path).is_ok()
            && crate::embedded_artwork::embedded_front_sha256s(&self.path)
                .is_ok_and(|hashes| hashes == [self.digest.clone()])
    }
}

fn song_sources(
    config: &Config,
    db: &Connection,
    mapper: &media_database::PathMapper,
    path: &str,
    recording: &str,
    current: Option<&crate::scan_musicbrainz::LocalTrackEvidence>,
) -> std::result::Result<Option<Vec<SongSource>>, String> {
    let dest = db
        .query_row(
            "SELECT json_extract(n.participants,'$.song_key'), n.recording, t.album_key,
                t.title,t.artist_name,coalesce(t.musicbrainz_artistid,'')
         FROM tracks t JOIN navidrome_links n ON n.track_key=t.track_key
         JOIN albums a ON a.album_key=t.album_key AND a.compilation=1
         WHERE t.path=?1 COLLATE NOCASE",
            [path],
            |r| {
                Ok((
                    r.get::<_, Option<String>>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, String>(2)?,
                    r.get::<_, String>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, String>(5)?,
                ))
            },
        )
        .optional()
        .map_err(|e| e.to_string())?;
    let Some((Some(key), tagged, album, title, artist, mbids)) = dest else {
        return Ok(None);
    };
    if !recording.is_empty() && !tagged.is_empty() && !recording.eq_ignore_ascii_case(&tagged) {
        return Ok(Some(Vec::new()));
    }
    if let Some(track) = current {
        let (id, artists) = crate::compilation::track_authority(track);
        let expected = crate::compilation::extract_mbids(&mbids);
        if song_title(&track.title) != song_title(&title)
            || (!tagged.is_empty()
                && !tagged.eq_ignore_ascii_case(id.as_deref().unwrap_or_default()))
            || (!expected.is_empty() && expected != artists)
            || (expected.is_empty() && credit_text(&artist) != credit_text(&track.artist))
        {
            return Ok(Some(Vec::new()));
        }
    }
    let setup = connected(config).map_err(|e| e.to_string())?;
    let directory = setup
        .as_ref()
        .and_then(|cfg| cached_directory(cfg, db).ok());
    let identity = |id: &str| {
        directory
            .as_ref()
            .and_then(|d| d.identities.get(id))
            .cloned()
            .unwrap_or_else(|| id.to_owned())
    };
    let (ids, title_key): (Vec<String>, String) =
        serde_json::from_str(&key).map_err(|e| e.to_string())?;
    let credits: HashSet<_> = ids.iter().map(|id| identity(id)).collect();
    let keys = directory
        .as_ref()
        .and_then(|d| d.song_keys.get(&review_title(&title)))
        .map_or_else(|| serde_json::json!([key]), |keys| serde_json::json!(keys));
    let mut stmt = db
        .prepare(
            "SELECT s.path, al.album_key, al.album_name, ar.artist_name,
                src.release_id, coalesce(al.musicbrainz_releasegroupid,''), al.compilation,
                coalesce(v.artwork_sha256,''), s.title, src.credits, al.artist_key
         FROM navidrome_links src
         JOIN tracks s ON s.track_key=src.track_key
         JOIN albums al ON al.album_key=s.album_key
         JOIN artists ar ON ar.artist_key=al.artist_key
         LEFT JOIN compilation_track_artwork v ON v.track_path=s.path
           AND v.outcome IN ('embedded-existing','embedded-replaced')
           AND v.source_kind<>'operator-accepted-existing-artwork'
           AND (src.recording='' OR v.recording_mbid=src.recording COLLATE NOCASE)
         WHERE json_extract(src.participants,'$.song_key') IN (SELECT value FROM json_each(?1))
           AND s.album_key<>?2
         ORDER BY al.compilation, al.album_key, s.path",
        )
        .map_err(|e| e.to_string())?;
    let mut rows = stmt
        .query(params![keys.to_string(), album])
        .map_err(|e| e.to_string())?;
    let mut sources = Vec::new();
    while let Some(row) = rows.next().map_err(|e| e.to_string())? {
        let text = |i: usize| row.get::<_, String>(i).map_err(|e| e.to_string());
        let path = PathBuf::from(mapper.to_local(&text(0)?)?);
        let release = text(4)?;
        let compilation: bool = row.get(6).map_err(|e| e.to_string())?;
        let digest = text(7)?;
        let source = text(8)?;
        let ids: Vec<String> = serde_json::from_str(&text(9)?).map_err(|e| e.to_string())?;
        let artists: HashSet<_> = ids.iter().map(|id| identity(id)).collect();
        let same_title = song_title(&source) == title_key;
        let same_credits = credits == artists;
        // A retrospective can be flagged as a compilation. Exclude curated
        // folders and require the actual album owner among the song credits.
        let collection = compilation
            && !release.is_empty()
            && artists.contains(&identity(&text(10)?))
            && setup.as_ref().is_some_and(|s| {
                s.comp_folder.as_os_str().is_empty()
                    || !path.starts_with(s.music.join(&s.comp_folder))
            });
        let kind = if compilation && !collection {
            if !same_title || !same_credits || digest.len() != 64 {
                continue;
            }
            SongMatch::Verified
        } else if same_title && same_credits {
            if collection {
                SongMatch::Collection
            } else {
                SongMatch::Album
            }
        } else if same_title && credits.is_subset(&artists) {
            SongMatch::ExtraCredits
        } else if same_credits && review_title(&source) == title_key {
            SongMatch::Alternate
        } else {
            continue;
        };
        sources.push(SongSource {
            kind,
            path,
            album_key: text(1)?,
            album_title: text(2)?,
            album_artist: text(3)?,
            release,
            group: text(5)?,
            digest,
        });
    }
    sources.sort_by_key(|s| s.kind);
    Ok(Some(sources))
}

pub fn corroborates(
    config: &Config,
    track: &crate::scan_musicbrainz::LocalTrackEvidence,
) -> std::result::Result<bool, String> {
    let (db, mapper) = media_database::runtime_connection_and_mapper(config)?;
    let path = mapper.to_canonical(&track.path.to_string_lossy())?;
    let sources = song_sources(config, &db, &mapper, &path, "", Some(track))?.unwrap_or_default();
    // Only the highest-priority exact source can establish the association.
    if let Some(first) = sources.first()
        && first.kind <= SongMatch::Collection
    {
        return Ok(sources
            .iter()
            .take_while(|s| s.kind == first.kind)
            .all(|s| s.album_key == first.album_key));
    }
    let digests: HashSet<_> = sources
        .iter()
        .filter(|s| s.kind == SongMatch::Verified)
        .map(|s| &s.digest)
        .collect();
    Ok(digests.len() == 1 && sources.iter().any(SongSource::verified_front))
}

pub fn local_covers(
    config: &Config,
    target: &Path,
    recording: &str,
) -> std::result::Result<Vec<media_database::CompilationLocalArtwork>, String> {
    review_covers(config, target, recording, None).map(|(covers, _)| covers)
}

pub(crate) fn review_covers(
    config: &Config,
    target: &Path,
    recording: &str,
    current: Option<&crate::scan_musicbrainz::LocalTrackEvidence>,
) -> std::result::Result<(Vec<media_database::CompilationLocalArtwork>, bool), String> {
    let (db, mapper) = media_database::runtime_connection_and_mapper(config)?;
    let path = mapper.to_canonical(&target.to_string_lossy())?;
    if let Some(sources) = song_sources(config, &db, &mapper, &path, recording, current)? {
        let mut seen = HashSet::new();
        let mut found = Vec::new();
        for s in sources {
            let Some(folder) = s.path.parent() else {
                continue;
            };
            if !s.path.is_file() || checked(&s.path).is_err() {
                continue;
            }
            let image = if s.kind == SongMatch::Verified {
                if !s.verified_front() {
                    continue;
                }
                PathBuf::new()
            } else {
                let Some(file) = cover(folder) else { continue };
                file
            };
            if !seen.insert(s.album_key) {
                continue;
            }
            found.push(media_database::CompilationLocalArtwork {
                album_path: folder.to_owned(),
                track_path: s.path,
                album_title: s.album_title,
                album_artist: s.album_artist,
                release_mbid: s.release,
                release_group_mbid: s.group,
                cover_path: image,
                cover_format: String::new(),
                cover_width: 0,
                cover_height: 0,
                recording_match: s.kind <= SongMatch::Verified,
                curated_compilation: s.kind == SongMatch::Verified,
            });
        }
        return Ok((found, true));
    }
    // Incomplete title or artist evidence can still use exact recording matches.
    let mut stmt = db
        .prepare(
            "SELECT s.path,al.album_key,al.album_name,ar.artist_name,
        src.release_id,al.musicbrainz_releasegroupid FROM tracks d
        JOIN navidrome_links dest ON d.track_key=dest.track_key
        JOIN albums da ON da.album_key=d.album_key AND da.compilation=1
        JOIN navidrome_links src ON src.recording=dest.recording
        JOIN tracks s ON s.track_key=src.track_key
        JOIN albums al ON al.album_key=s.album_key AND al.compilation=0
        JOIN artists ar ON ar.artist_key=al.artist_key
        WHERE d.path=?1 COLLATE NOCASE AND dest.recording<>''
          AND (?2='' OR dest.recording=?2 COLLATE NOCASE)
          AND EXISTS(SELECT 1 FROM json_each(dest.credits) a JOIN json_each(src.credits) b
                     ON a.value=b.value WHERE a.value<>'')
        ORDER BY al.album_key,s.path",
        )
        .map_err(|e| e.to_string())?;
    let mut rows = stmt
        .query(params![path, recording])
        .map_err(|e| e.to_string())?;
    let mut seen = HashSet::new();
    let mut found = Vec::new();
    while let Some(r) = rows.next().map_err(|e| e.to_string())? {
        let text = |n: usize| r.get::<_, String>(n).map_err(|e| e.to_string());
        let track_path = PathBuf::from(mapper.to_local(&text(0)?)?);
        let Some(folder) = track_path.parent() else {
            continue;
        };
        if !track_path.is_file() || checked(&track_path).is_err() {
            continue;
        }
        let Some(image) = cover(folder) else {
            continue;
        };
        if !seen.insert(text(1)?) {
            continue;
        }
        found.push(media_database::CompilationLocalArtwork {
            album_path: folder.to_path_buf(),
            track_path,
            album_title: text(2)?,
            album_artist: text(3)?,
            release_mbid: text(4)?,
            release_group_mbid: text(5)?,
            cover_path: image,
            cover_format: String::new(),
            cover_width: 0,
            cover_height: 0,
            recording_match: true,
            curated_compilation: false,
        });
    }
    Ok((found, false))
}
