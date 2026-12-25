use crate::{
    config::{self, Config},
    embedded_artwork,
    media_database::{self, PathMapper},
    review_storage::{Storage, checked, sha256_hex},
    safe_write,
};
use rusqlite::{Connection, params};
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    fs,
    io::{BufRead, BufReader, Cursor},
    path::{Path, PathBuf},
};

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Setup {
    pub installation: String,
    pub music: PathBuf,
    pub comp_folder: PathBuf,
    pub side: u32,
    pub navidrome: String,
    #[serde(default)]
    pub navidrome_api: bool,
    #[serde(skip)]
    pub(crate) workspace: Config,
    #[serde(skip)]
    standalone: bool,
}

fn workspace(store: &Storage, music: &Path) -> Result<(Config, bool)> {
    let path = checked(&store.path("config_windows")?.join("workspace.toml"))?;
    if path.try_exists()? {
        return Ok((
            config::load_config_at_path(&path, &crate::portable::state_root()?)?,
            false,
        ));
    }
    // Standalone review has an explicit per-track confirmation. A configured
    // workspace always uses the owner's saved Live Write setting above.
    let mut cfg = Config::default();
    cfg.apply_storage(&crate::storage::Storage::new(store.root())?);
    cfg.library.music_library = music.to_string_lossy().into_owned();
    Ok((cfg, true))
}

impl Setup {
    pub fn load(store: &Storage) -> Result<Self> {
        let path = store.config_file()?;
        if !path.try_exists()? {
            let (cfg, _) = workspace(store, Path::new(""))?;
            return Self::create(store, cfg.library.music_library.into());
        }
        let mut setup: Self = toml::from_str(&fs::read_to_string(path)?)?;
        (setup.workspace, setup.standalone) = workspace(store, &setup.music)?;
        setup.apply_workspace();
        setup.validate(store)?;
        Ok(setup)
    }

    pub(crate) fn apply_workspace(&mut self) {
        self.music = PathBuf::from(&self.workspace.library.music_library);
        let curated = Path::new(&self.workspace.library.curated_compilations_path);
        if let Ok(relative) = curated.strip_prefix(&self.music) {
            if !relative.as_os_str().is_empty() {
                self.comp_folder = relative.to_owned();
            }
        }
    }

    pub fn create(store: &Storage, music: PathBuf) -> Result<Self> {
        if store.config_file()?.try_exists()? {
            return Err("An installation already exists. Open its original configuration.".into());
        }
        let (workspace, standalone) = workspace(store, &music)?;
        let installation = format!("{:032x}", rand::random::<u128>());
        let mut config = Setup {
            installation,
            music,
            comp_folder: PathBuf::from("Compilations"),
            side: workspace.output.embedded_thumbnail_size,
            navidrome: String::new(),
            navidrome_api: false,
            standalone,
            workspace,
        };
        config.apply_workspace();
        if !config.music.is_dir() {
            return Err("Select a music folder".into());
        }
        config.validate(store)?;
        fs::create_dir_all(store.path("config_windows")?)?;
        safe_write::replace_text_file(
            &store.config_file()?,
            &toml::to_string(&config)?,
            "Windows configuration",
            |s| {
                toml::from_str::<Setup>(s)
                    .map(|_| ())
                    .map_err(|e| e.to_string())
            },
        )?;
        Ok(config)
    }

    fn validate(&self, store: &Storage) -> Result<()> {
        if !self.music.is_absolute()
            || self.music.starts_with(store.root())
            || store.root().starts_with(&self.music)
            || excluded(&self.music)
            || self
                .comp_folder
                .components()
                .any(|c| !matches!(c, std::path::Component::Normal(_)))
            || !(64..=4096).contains(&self.side)
            || self.installation.len() != 32
        {
            return Err("Check music folder, relative compilation folder and picture size".into());
        }
        checked(&self.music)?;
        Ok(())
    }
}

pub fn open(store: &Storage, config: &Setup) -> Result<Connection> {
    config.validate(store)?;
    let path = checked(&media_database::database_path(
        &config.workspace.scan.cache_dir,
    ))?;
    let db = media_database::open_workspace_database(&path)?;
    media_database::workspace_mapper(&db, &config.workspace)?;
    db.execute(
        "INSERT OR IGNORE INTO installation VALUES (1,?1,'windows')",
        [&config.installation],
    )?;
    let owner: String = db.query_row(
        "SELECT owner_id FROM installation WHERE singleton=1 AND client='windows'",
        [],
        |r| r.get(0),
    )?;
    if owner != config.installation {
        return Err("Database belongs to a different installation".into());
    }
    Ok(db)
}

fn excluded(path: &Path) -> bool {
    path.components().any(|c| {
        ["v4_common", "v2_common", ".."]
            .iter()
            .any(|n| c.as_os_str().eq_ignore_ascii_case(n))
    })
}
fn media_path(cfg: &Setup, rel: &Path) -> Result<PathBuf> {
    if rel.as_os_str().is_empty()
        || excluded(rel)
        || rel
            .components()
            .any(|p| !matches!(p, std::path::Component::Normal(_)))
    {
        return Err("Invalid library path".into());
    }
    Ok(checked(&cfg.music.join(rel))?)
}

fn mbid(value: &str) -> String {
    let val = value.trim().to_ascii_lowercase();
    if val.len() == 36
        && val.bytes().enumerate().all(|(i, c)| {
            if matches!(i, 8 | 13 | 18 | 23) {
                c == b'-'
            } else {
                c.is_ascii_hexdigit()
            }
        })
        && val != "00000000-0000-0000-0000-000000000000"
    {
        val
    } else {
        String::new()
    }
}

fn relative(path: &Path, config: &Setup) -> Result<String> {
    Ok(path
        .strip_prefix(&config.music)?
        .to_str()
        .ok_or("Non-Unicode path")?
        .replace('\\', "/"))
}

#[derive(Deserialize)]
struct Track {
    #[serde(default)]
    title: String,
    path: String,
    album_id: String,
    track_id: String,
    recording: String,
    release_id: String,
    compilation: bool,
    credits: Vec<String>,
    participants: serde_json::Value,
}

fn artist_ids(ids: &str) -> Vec<String> {
    crate::compilation::extract_mbids(&ids.replace(['\0', '\x1f'], ","))
        .into_iter()
        .filter(|id| !mbid(id).is_empty())
        .collect()
}

fn file_identity(path: &Path) -> Result<(String, String, String)> {
    // Use the indexer's tag reader, including MP3 UFID and multi-artist IDs.
    let evidence = crate::scan_tags::read_catalog_track_evidence(path)?;
    Ok((
        mbid(evidence.musicbrainz_track_id.as_deref().unwrap_or_default()),
        mbid(evidence.musicbrainz_album_id.as_deref().unwrap_or_default()),
        artist_ids(
            evidence
                .musicbrainz_artist_id
                .as_deref()
                .unwrap_or_default(),
        )
        .join(","),
    ))
}

#[derive(Deserialize)]
struct End {
    scope: String,
    count: usize,
}

// The export supplies relationships only. Stage it on the indexer's connection,
// then resolve paths to native track keys inside the atomic catalog publication.
pub(crate) fn stage_projection(
    db: &mut Connection,
    cfg: &Config,
    mapper: &PathMapper,
) -> Result<Option<usize>> {
    let Some(storage) = cfg.storage() else {
        return Ok(None);
    };
    let dir = storage.path("config_windows");
    let file = checked(&dir.join("config.toml"))?;
    if !file.try_exists()? {
        return Ok(None);
    }
    let setup: Setup = toml::from_str(&fs::read_to_string(file)?)?;
    if setup.navidrome.is_empty() {
        return Ok(None);
    }
    if setup.music != Path::new(mapper.local_root()) {
        return Err("Navidrome export belongs to a different music folder".into());
    }
    let input = BufReader::new(fs::File::open(checked(&dir.join("navidrome.jsonl"))?)?);
    let tx = db.transaction()?;
    tx.execute_batch(
        "DROP TABLE IF EXISTS temp.pending_navidrome;
         CREATE TEMP TABLE pending_navidrome (
            path TEXT PRIMARY KEY COLLATE NOCASE, source_track TEXT UNIQUE, source_album TEXT,
            recording TEXT, release_id TEXT, compilation INTEGER, credits TEXT, participants TEXT
         );",
    )?;
    let mut add = tx.prepare("INSERT INTO temp.pending_navidrome VALUES (?,?,?,?,?,?,?,?)")?;
    let mut lines = input.lines().peekable();
    let mut count = 0;
    let mut validated = false;
    while let Some(line) = lines.next() {
        let line = line?;
        if lines.peek().is_none() {
            let end: End = serde_json::from_str(&line)?;
            validated = end.scope == setup.navidrome && end.count == count && count > 0;
            break;
        }
        let mut t: Track = serde_json::from_str(&line)?;
        let rel = Path::new(&t.path);
        if t.album_id.trim().is_empty()
            || t.track_id.trim().is_empty()
            || t.path.contains([':', '\\'])
            || excluded(rel)
            || rel
                .components()
                .any(|c| !matches!(c, std::path::Component::Normal(_)))
            || !rel
                .extension()
                .is_some_and(|e| e.eq_ignore_ascii_case("mp3") || e.eq_ignore_ascii_case("flac"))
        {
            return Err("Invalid Navidrome track identity or path".into());
        }
        crate::navidrome_library::index_song(&mut t.participants, &t.title, &t.credits);
        let path = mapper.to_canonical(&setup.music.join(rel).to_string_lossy())?;
        add.execute(params![
            path,
            t.track_id,
            format!("nd:{}:{}", setup.navidrome, t.album_id),
            mbid(&t.recording),
            mbid(&t.release_id),
            t.compilation,
            serde_json::to_string(&t.credits)?,
            t.participants.to_string()
        ])?;
        count += 1;
    }
    if !validated {
        return Err("Incomplete or unrelated Navidrome import".into());
    }
    drop(add);
    tx.commit()?;
    Ok(Some(count))
}

pub(crate) fn publish_projection(
    tx: &rusqlite::Transaction<'_>,
    expected: Option<usize>,
) -> Result<()> {
    tx.execute("DELETE FROM navidrome_links", [])?;
    if let Some(count) = expected {
        let inserted = tx.execute(
            "INSERT INTO navidrome_links(track_key,source_track,source_album,recording,release_id,compilation,credits,participants)
             SELECT t.track_key,p.source_track,p.source_album,p.recording,p.release_id,p.compilation,p.credits,p.participants
             FROM temp.pending_navidrome p JOIN tracks t ON t.path=p.path COLLATE NOCASE", [])?;
        if inserted != count {
            return Err("Navidrome paths do not match the Windows music index".into());
        }
        tx.execute_batch("DROP TABLE temp.pending_navidrome")?;
    }
    Ok(())
}

pub fn refresh(db: &mut Connection, config: &Setup) -> Result<usize> {
    checked(&config.music)?;
    if config.navidrome_api {
        crate::navidrome_library::snapshot(&config.workspace,config)?;
    } else {
        media_database::refresh_workspace(db, &config.workspace)?;
    }
    Ok(db.query_row("SELECT count(*) FROM tracks", [], |row| {
        row.get::<_, i64>(0)
    })? as usize)
}

#[derive(Clone, Debug, PartialEq)]
pub struct Choice {
    pub target: String,
    pub album_key: String,
    pub album: String,
    pub cover: String,
    pub caption: String,
    pub recording: String,
    pub release: String,
    pub comp: bool,
    pub picture_digest: String,
    target_album: PathBuf,
    artists: String,
}

struct Indexed {
    row: Choice,
    credits: Vec<String>,
    song_key: Option<String>,
    source: String,
    digest: String,
}

impl Indexed {
    fn shares_credit(&self, other: &Self) -> bool {
        self.credits
            .iter()
            .any(|id| !id.trim().is_empty() && other.credits.contains(id))
    }
}

pub fn choices(db: &Connection, cfg: &Setup) -> Result<Vec<Choice>> {
    matches_for(db, cfg, None)
}

fn matches_for(db: &Connection, cfg: &Setup, selected: Option<&Choice>) -> Result<Vec<Choice>> {
    let mapper = media_database::workspace_mapper(db, &cfg.workspace)?;
    let local = |s: String| -> Result<String> { relative(Path::new(&mapper.to_local(&s)?), cfg) };
    let mut sql = String::from(
        "SELECT t.path, a.path, coalesce(n.source_album, a.album_key), a.album_name, a.cover_path,
                t.artist_name,t.title, coalesce(nullif(n.recording,''), t.musicbrainz_recordingid,''),
                coalesce(nullif(n.release_id,''), a.musicbrainz_albumid,''), a.compilation OR coalesce(n.compilation,0),
                coalesce(t.musicbrainz_artistid,''), n.credits, coalesce(o.category,''),
                coalesce(v.source_locator,''),coalesce(v.artwork_sha256,''), json_extract(n.participants,'$.song_key')
         FROM tracks t JOIN albums a USING(album_key)
         LEFT JOIN navidrome_links n ON n.track_key=t.track_key AND ?1<>'' AND substr(n.source_album,1,length(?1))=?1
         LEFT JOIN album_category_overrides o USING(album_key)
         LEFT JOIN compilation_track_artwork v ON v.track_path=t.path AND v.source_kind='local-match'
            AND v.recording_mbid=coalesce(nullif(n.recording,''),t.musicbrainz_recordingid)
         WHERE (?1='' OR n.track_key IS NOT NULL)");
    let scope = if cfg.navidrome.is_empty() {
        String::new()
    } else {
        format!("nd:{}:", cfg.navidrome)
    };
    let mut args = vec![rusqlite::types::Value::Text(scope)];
    if let Some(c) = selected {
        // Recheck the selected recording before writing, without materializing the library.
        if c.comp {
            sql.push_str(" AND (coalesce(nullif(n.recording,''), t.musicbrainz_recordingid)=?2 COLLATE NOCASE
                OR json_extract(n.participants,'$.song_key')=(
                    SELECT json_extract(d.participants,'$.song_key') FROM tracks x
                    JOIN navidrome_links d ON d.track_key=x.track_key WHERE x.path=?3 COLLATE NOCASE))");
            args.push(c.recording.clone().into());
            args.push(mapper.to_canonical(&media_path(cfg, Path::new(&c.target))?.to_string_lossy())?.into());
        } else {
            sql.push_str(" AND t.path=?2 COLLATE NOCASE");
            args.push(
                mapper
                    .to_canonical(&media_path(cfg, Path::new(&c.target))?.to_string_lossy())?
                    .into(),
            );
        }
    }
    let mut stmt = db.prepare(&sql)?;
    let mut rows = stmt.query(rusqlite::params_from_iter(args))?;
    let mut tracks = Vec::new();
    let mut by_recording: HashMap<String, Vec<usize>> = HashMap::new();
    let mut by_song: HashMap<String, Vec<usize>> = HashMap::new();
    let mut covers = HashMap::new();
    while let Some(r) = rows.next()? {
        let target = local(r.get(0)?)?;
        let target_album = PathBuf::from(mapper.to_local(&r.get::<_, String>(1)?)?);
        let album_key: String = r.get(2)?;
        let album: String = r.get(3)?;
        let recording = mbid(&r.get::<_, String>(7)?);
        let artists = artist_ids(&r.get::<_, String>(10)?);
        let credits = match r.get::<_, Option<String>>(11)? {
            Some(ids) => serde_json::from_str(&ids)?,
            None => artists.clone(),
        };
        let comp = match r.get::<_, String>(12)?.as_str() {
            "artist" => false,
            "misc-curated" | "various-artists" | "soundtracks" => true,
            _ => {
                r.get::<_, bool>(9)?
                    || (!cfg.comp_folder.as_os_str().is_empty()
                        && Path::new(&target).starts_with(&cfg.comp_folder))
            }
        };
        let cover = if comp {
            String::new()
        } else if let Some(path) = r.get::<_, Option<String>>(4)?.filter(|p| !p.is_empty()) {
            local(path)?
        } else {
            // Albums without a release ID may have no catalog cover selection.
            let folder = Path::new(&target).parent().ok_or("Missing album folder")?;
            covers
                .entry(folder.to_owned())
                .or_insert_with(|| {
                    ["cover.jpg", "cover.jpeg", "cover.png", "cover.webp"]
                        .iter()
                        .map(|name| folder.join(name))
                        .find(|p| cfg.music.join(p).is_file())
                        .map(|p| p.to_string_lossy().replace('\\', "/"))
                        .unwrap_or_default()
                })
                .clone()
        };
        let song_key: Option<String> = r.get(15)?;
        if let Some(key) = &song_key {
            by_song.entry(key.clone()).or_default().push(tracks.len());
        }
        if !recording.is_empty() {
            by_recording
                .entry(recording.clone())
                .or_default()
                .push(tracks.len());
        }
        tracks.push(Indexed {
            row: Choice {
                target,
                album_key,
                caption: format!(
                    "{} · {} · {}",
                    r.get::<_, String>(5)?,
                    r.get::<_, String>(6)?,
                    album
                ),
                album,
                cover,
                recording,
                release: mbid(&r.get::<_, String>(8)?),
                comp,
                picture_digest: String::new(),
                target_album,
                artists: artists.join(","),
            },
            credits,
            song_key,
            source: r.get(13)?,
            digest: r.get(14)?,
        });
    }
    let mut result = Vec::new();
    for dest in &tracks {
        let t = &dest.row;
        if selected.is_some_and(|s| s.target != t.target) {
            continue;
        }
        if !t.comp {
            result.push(t.clone());
            continue;
        }
        let start = result.len();
        let mut group = dest.song_key.as_ref().and_then(|k| by_song.get(k)).cloned().unwrap_or_default();
        if let Some(indices) = by_recording.get(&t.recording) {
            group.extend(indices.iter().copied().filter(|&i| dest.song_key.is_none() || tracks[i].song_key.is_none()));
        }
        for src in group
            .iter()
            .map(|&i| &tracks[i])
            .filter(|s| !s.row.comp && s.row.album_key != t.album_key && dest.shares_credit(s))
        {
            let mut choice = t.clone();
            choice.album_key.clone_from(&src.row.album_key);
            choice.album.clone_from(&src.row.album);
            if !src.row.cover.is_empty() {
                choice.cover.clone_from(&src.row.cover);
                result.push(choice);
            } else {
                for verified in group.iter().map(|&i| &tracks[i]).filter(|v| {
                    v.row.comp
                        && v.row.target != t.target
                        && !v.digest.is_empty()
                        && v.source == src.row.album_key
                        && dest.shares_credit(v)
                }) {
                    choice.cover.clone_from(&verified.row.target);
                    choice.picture_digest.clone_from(&verified.digest);
                    result.push(choice.clone());
                }
            }
        }
        if result.len() == start {
            let mut unmatched = t.clone();
            unmatched.album_key.clear();
            unmatched.album.clear();
            result.push(unmatched);
        }
    }
    result.sort_by(|a, b| {
        b.comp.cmp(&a.comp).then_with(|| {
            (&a.target, &a.album_key, &a.cover).cmp(&(&b.target, &b.album_key, &b.cover))
        })
    });
    result.dedup();
    Ok(result)
}

pub struct Review {
    pub choice: Choice,
    pub track_hash: String,
    pub cover_hash: String,
    pub image: Vec<u8>,
}

impl Review {
    pub fn prepare(cfg: &Setup, choice: Choice) -> Result<Self> {
        let track = media_path(cfg, Path::new(&choice.target))?;
        let cover = media_path(cfg, Path::new(&choice.cover))?;
        let (recording, release, _) = file_identity(&track)?;
        if (cfg.navidrome.is_empty() || !recording.is_empty())
            && !choice.recording.is_empty()
            && recording != choice.recording
            || (!choice.release.is_empty() && !release.is_empty() && release != choice.release)
        {
            return Err("Track identity changed. Refresh before continuing.".into());
        }
        if !choice.picture_digest.is_empty() {
            let image = embedded_artwork::front_artwork_at_size(&cover, cfg.side, true)?;
            if sha256_hex(&image) != choice.picture_digest
                || !embedded_artwork::embedded_front_matches(&cover, &image)?
            {
                return Err("The previously verified picture has changed".into());
            }
            return Ok(Self {
                track_hash: sha256_hex(&fs::read(track)?),
                cover_hash: choice.picture_digest.clone(),
                choice,
                image,
            });
        }
        let bytes = fs::read(cover)?;
        let image = image::load_from_memory(&bytes)?.resize_to_fill(
            cfg.side,
            cfg.side,
            image::imageops::FilterType::Lanczos3,
        );
        let mut data = Cursor::new(Vec::new());
        image.write_to(&mut data, image::ImageFormat::Png)?;
        Ok(Self {
            choice,
            track_hash: sha256_hex(&fs::read(track)?),
            cover_hash: sha256_hex(&bytes),
            image: data.into_inner(),
        })
    }

    pub fn save(&self, db: &Connection, cfg: &Setup) -> Result<()> {
        let c = &self.choice;
        if !cfg.standalone && cfg.workspace.mode == config::Mode::Read {
            return Err("Enable Live Write before embedding artwork.".into());
        }
        let current = Review::prepare(cfg, c.clone())?;
        let mapper = media_database::workspace_mapper(db, &cfg.workspace)?;
        let tx =
            rusqlite::Transaction::new_unchecked(db, rusqlite::TransactionBehavior::Immediate)?;
        if !matches_for(&tx, cfg, Some(c))?.contains(c)
            || current.track_hash != self.track_hash
            || current.cover_hash != self.cover_hash
            || self.image != current.image
        {
            return Err("Review changed. Refresh and select the track again.".into());
        }
        let target = media_path(cfg, Path::new(&c.target))?;
        let digest = sha256_hex(&self.image);
        let existing = embedded_artwork::embedded_front_matches(&target, &self.image)?;
        if c.comp {
            let (recording, _, artists) = file_identity(&target)?;
            let confirmed = !recording.is_empty()
                && recording == c.recording
                && !artists.is_empty()
                && artists == c.artists;
            let outcome = if !confirmed {
                "embedded-unresolved"
            } else if existing {
                "embedded-existing"
            } else {
                "embedded-replaced"
            };
            media_database::record_compilation_artwork_in_transaction(
                &tx,
                &mapper,
                media_database::CompilationArtworkApplication {
                    album_path: &c.target_album,
                    track_path: &target,
                    recording_mbid: &c.recording,
                    artist_mbids_key: &artists,
                    source_kind: "local-match",
                    source_locator: &c.album_key,
                    release_mbid: None,
                    artwork: &self.image,
                    outcome,
                    total_tracks: 1,
                    completed_tracks: usize::from(confirmed),
                },
            )?;
        }
        let finish = || -> std::result::Result<(), String> {
            if embedded_artwork::embedded_front_sha256s(&target)? != [digest] {
                return Err("Readback mismatch".into());
            }
            tx.commit().map_err(|err| err.to_string())
        };
        if existing {
            finish()?;
        } else {
            embedded_artwork::replace_embedded_front_with_finalizer(
                &target,
                &self.image,
                &mut |_, _| {},
                finish,
            )?;
        }
        Ok(())
    }
}
