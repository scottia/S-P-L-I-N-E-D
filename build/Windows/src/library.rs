use crate::{
    embedded_artwork, safe_write,
    review_storage::{Storage, checked, sha256_hex},
};
use lofty::{
    file::TaggedFileExt,
    tag::{Accessor, ItemKey},
};
use rusqlite::{Connection, OpenFlags, params};
use serde::{Deserialize, Serialize};
use std::{
    fs,
    io::{BufRead, BufReader, Cursor, Read},
    path::{Path, PathBuf},
};

pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const DDL: &str = include_str!("../../WEBGui/webgui/library.sql");
const APP_ID: i32 = 0x53504c34;

#[derive(Serialize, Deserialize, Debug)]
#[serde(deny_unknown_fields)]
pub struct Setup {
    pub installation: String,
    pub music: PathBuf,
    pub comp_folder: PathBuf,
    pub side: u32,
    pub navidrome: String,
    #[serde(skip)]
    projection: PathBuf,
}

impl Setup {
    pub fn load(store: &Storage) -> Result<Self> {
        let mut config: Self = toml::from_str(&fs::read_to_string(store.config_file()?)?)?;
        config.projection = store.path("config_windows")?.join("navidrome.jsonl");
        config.validate(store)?;
        Ok(config)
    }

    pub fn create(store: &Storage, music: PathBuf) -> Result<Self> {
        if !music.is_dir() {
            return Err("Select a music folder".into());
        }
        store.setup()?;
        if store.config_file()?.exists() || database_file(store)?.exists() {
            return Err("An installation already exists. Open its original configuration.".into());
        }
        let installation = Connection::open_in_memory()?.query_row(
            "SELECT lower(hex(randomblob(16)))",
            [],
            |r| r.get(0),
        )?;
        let config = Setup {
            installation,
            music,
            comp_folder: PathBuf::from("Compilations"),
            side: 1200,
            navidrome: String::new(),
            projection: store.path("config_windows")?.join("navidrome.jsonl"),
        };
        config.validate(store)?;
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

fn database_file(store: &Storage) -> Result<PathBuf> {
    Ok(checked(&store.path("sqlite")?.join("splined-v4.sqlite"))?)
}

pub fn open(store: &Storage, config: &Setup) -> Result<Connection> {
    config.validate(store)?;
    let path = database_file(store)?;
    let fresh = !path.try_exists()?;
    if fresh {
        fs::File::create_new(&path)?;
    } else {
        let mut header = [0; 72];
        fs::File::open(&path)?.read_exact(&mut header)?;
        if header[68..] != APP_ID.to_be_bytes() {
            return Err("Refusing an unrelated database".into());
        }
    }
    let mut db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    db.pragma_update(None, "foreign_keys", true)?;
    if fresh {
        let tx = db.transaction()?;
        tx.execute_batch(DDL)?;
        tx.pragma_update(None, "application_id", APP_ID)?;
        tx.execute(
            "INSERT INTO installation VALUES (1,?1,'windows')",
            [&config.installation],
        )?;
        tx.commit()?;
    }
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
        ["v4_common", "v4_common", ".."]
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

fn collect(dir: &Path, files: &mut Vec<PathBuf>) -> Result<()> {
    for e in fs::read_dir(dir)? {
        let p = e?.path();
        if excluded(&p)
            || p.file_name()
                .is_some_and(|n| n.to_string_lossy().starts_with('.'))
        {
            continue;
        }
        checked(&p)?;
        if p.is_dir() {
            collect(&p, files)?
        } else if p
            .extension()
            .is_some_and(|e| e.eq_ignore_ascii_case("mp3") || e.eq_ignore_ascii_case("flac"))
        {
            files.push(p)
        }
    }
    Ok(())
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
    path: String,
    album_id: String,
    track_id: String,
    artist: String,
    title: String,
    album: String,
    recording: String,
    release_id: String,
    compilation: bool,
    credits: Vec<String>,
    participants: serde_json::Value,
}

fn local_track(path: &Path, config: &Setup) -> Result<Track> {
    let tagged = lofty::read_from_path(path)?;
    let tag = tagged
        .primary_tag()
        .or_else(|| tagged.first_tag())
        .ok_or("Track has no readable tags")?;
    let folder = path.parent().ok_or("Missing folder")?;
    Ok(Track {
        path: relative(path, config)?,
        album_id: format!("folder:{}", relative(folder, config)?),
        track_id: String::new(),
        artist: tag.artist().unwrap_or_default().into_owned(),
        title: tag.title().unwrap_or_default().into_owned(),
        album: tag.album().unwrap_or_default().into_owned(),
        compilation: !config.comp_folder.as_os_str().is_empty()
            && folder.starts_with(config.music.join(&config.comp_folder)),
        recording: mbid(
            tag.get_string(ItemKey::MusicBrainzRecordingId)
                .unwrap_or_default(),
        ),
        release_id: mbid(
            tag.get_string(ItemKey::MusicBrainzReleaseId)
                .unwrap_or_default(),
        ),
        credits: tag
            .get_strings(ItemKey::MusicBrainzArtistId)
            .map(mbid)
            .filter(|a| !a.is_empty())
            .collect(),
        participants: serde_json::json!({}),
    })
}

fn insert(db: &Connection, config: &Setup, t: Track) -> Result<()> {
    if t.path.contains([':', '\\'])
        || !t.path.to_ascii_lowercase().ends_with(".mp3")
            && !t.path.to_ascii_lowercase().ends_with(".flac")
    {
        return Err("Unsupported media path".into());
    }
    let path = media_path(config, Path::new(&t.path))?;
    if !path.is_file() {
        return Err(format!("Missing track: {}", t.path).into());
    }
    let folder = path.parent().ok_or("Missing folder")?;
    let cover = ["cover.jpg", "cover.jpeg", "cover.png", "cover.webp"]
        .iter()
        .map(|c| folder.join(c))
        .find(|p| p.is_file());
    let art = match cover {
        Some(p) => relative(&checked(&p)?, config)?,
        None => String::new(),
    };
    let comp = t.compilation
        || (!config.comp_folder.as_os_str().is_empty()
            && folder.starts_with(config.music.join(&config.comp_folder)));
    db.prepare_cached("INSERT INTO tracks VALUES (?,?,?,?,?,?,?,?,?,?,?)")?
        .execute(params![
            t.path,
            t.album_id,
            t.album,
            t.artist,
            t.title,
            mbid(&t.recording),
            mbid(&t.release_id),
            comp,
            art,
            t.track_id,
            t.participants.to_string()
        ])?;
    let mut stmt = db.prepare_cached("INSERT INTO credits VALUES (?,?,?)")?;
    for (i, id) in t.credits.iter().enumerate() {
        if !id.trim().is_empty() {
            stmt.execute(params![t.path, i as i64, id])?;
        }
    }
    Ok(())
}

#[derive(Deserialize)]
struct End {
    scope: String,
    count: usize,
}

pub fn refresh(db: &mut Connection, config: &Setup) -> Result<usize> {
    checked(&config.music)?;
    let tx = db.transaction()?;
    tx.execute("DELETE FROM tracks", [])?;
    let mut count = 0;
    if config.navidrome.is_empty() {
        let mut files = Vec::new();
        collect(&config.music, &mut files)?;
        for path in files {
            insert(&tx, config, local_track(&path, config)?)?;
            count += 1;
        }
    } else {
        let input = BufReader::new(fs::File::open(checked(&config.projection)?)?);
        let mut lines = input.lines().peekable();
        let mut validated = false;
        while let Some(line) = lines.next() {
            let line = line?;
            if lines.peek().is_none() {
                let end: End = serde_json::from_str(&line)?;
                validated = end.scope == config.navidrome && end.count == count;
            } else {
                let mut t: Track = serde_json::from_str(&line)?;
                if t.album_id.is_empty() || t.track_id.is_empty() {
                    return Err("Missing Navidrome identity".into());
                }
                t.album_id = format!("nd:{}:{}", config.navidrome, t.album_id);
                insert(&tx, config, t)?;
                count += 1;
            }
        }
        if !validated {
            return Err("Incomplete or unrelated Navidrome import".into());
        }
    }
    if count == 0 {
        return Err("No supported tracks. Previous library retained.".into());
    }
    tx.commit()?;
    Ok(count)
}

#[derive(Clone, Debug)]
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
}

pub fn choices(db: &Connection) -> Result<Vec<Choice>> {
    let mut stmt = db.prepare(
        "SELECT t.path, coalesce(c.album_key,''), coalesce(c.album,''),
           coalesce(c.cover,''), t.artist,t.title,t.album,t.recording,t.release_id,t.compilation,coalesce(c.picture_digest,'')
           FROM tracks t LEFT JOIN local_covers c ON t.path=c.target
           ORDER BY t.compilation DESC,t.path,c.album_key,c.cover",
    )?;
    Ok(stmt
        .query_map([], |r| {
            Ok(Choice {
                target: r.get(0)?,
                album_key: r.get(1)?,
                album: r.get(2)?,
                cover: r.get(3)?,
                caption: format!(
                    "{} · {} · {}",
                    r.get::<_, String>(4)?,
                    r.get::<_, String>(5)?,
                    r.get::<_, String>(6)?
                ),
                recording: r.get(7)?,
                release: r.get(8)?,
                comp: r.get(9)?,
                picture_digest: r.get(10)?,
            })
        })?
        .collect::<rusqlite::Result<_>>()?)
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
        let metadata = local_track(&track, cfg)?;
        if (cfg.navidrome.is_empty() || !metadata.recording.is_empty())
            && !choice.recording.is_empty()
            && metadata.recording != choice.recording
            || (!choice.release.is_empty()
                && !metadata.release_id.is_empty()
                && metadata.release_id != choice.release)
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
        let current = Review::prepare(cfg, c.clone())?;
        let eligible: bool = db.query_row(
            "SELECT EXISTS (SELECT 1 FROM local_covers c JOIN tracks t ON t.path=c.target
             WHERE target=? AND c.album_key=? AND c.cover=? AND t.recording=? AND t.release_id=? AND c.picture_digest=?)",
            params![c.target, c.album_key, c.cover, c.recording, c.release,c.picture_digest],
            |r| r.get(0),
        )?;
        if !eligible
            || current.track_hash != self.track_hash
            || current.cover_hash != self.cover_hash
            || self.image != current.image
        {
            return Err("Review changed. Refresh and select the track again.".into());
        }
        let target = media_path(cfg, Path::new(&c.target))?;
        let digest = sha256_hex(&self.image);
        if !embedded_artwork::embedded_front_matches(&target, &self.image)? {
            embedded_artwork::replace_embedded_front_with_finalizer(
                &target,
                &self.image,
                &mut |_, _| {},
                || {
                    if embedded_artwork::embedded_front_sha256s(&target)? != [digest.clone()] {
                        return Err("Readback mismatch".into());
                    }
                    Ok(())
                },
            )?;
        }
        db.execute(
            "INSERT OR REPLACE INTO verified_art VALUES (?,?,?,?,?,?)",
            params![
                c.target,
                c.recording,
                c.album_key,
                self.cover_hash,
                digest,
                cfg.side
            ],
        )?;
        Ok(())
    }
}
