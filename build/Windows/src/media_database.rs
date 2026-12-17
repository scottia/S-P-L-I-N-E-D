//! SQLite Select Media index owned by the native Windows core.
//!
//! Album identity remains cheap: one deterministic representative track supplies
//! Album tags. Explicit database refreshes also reconcile the complete track
//! inventory so normal startup and Artist overview never need to open every file.

use crate::catalog_index_coordinator::{
    CatalogGenerationLease, CatalogIndexStatus, StagedAlbumCheckpoint, assert_publication_lease,
    begin_publication, claim_generation, heartbeat, mark_terminal, reusable_checkpoints,
    stage_albums, status as catalog_index_status, touch_reusable_checkpoints,
};
use crate::candidate::StaticFormat;
use crate::config::{Config, resolve_sources};
use crate::database_audit;
use crate::embedded_artwork::{
    embedded_front_sha256s, front_artwork_at_size, replace_embedded_front_with_finalizer,
};
use crate::history::{AlbumHistoryState, album_history_status, load_completion_history, unix_now};
use crate::index_batch_policy::{AdaptiveBatchController, checkpoint_payload_bytes};
use crate::inspect::inspect_image;
use crate::override_coordination::{
    canonical_track_identity, ensure_sqlite_schema, queue_historical_windows_comp_track_write,
    queue_windows_album_write, queue_windows_comp_track_write, relative_path,
};
use crate::scan::{
    AlbumDirectory, inventory_album_directories, walk_album_directories,
    walk_album_directories_prioritized,
};
use crate::scan_musicbrainz::LocalTrackEvidence;
use crate::scan_tags::{
    AlbumIndexTags, read_album_index_tags, read_album_index_tags_and_track_evidence,
    read_catalog_track_evidence, read_local_track_evidence, read_local_track_evidence_bounded,
    read_local_track_evidence_bounded_with_progress,
};
use image::ImageFormat;
use regex::Regex;
use rusqlite::trace::{TraceEvent, TraceEventCodes};
use rusqlite::{
    Connection, ErrorCode, MAIN_DB, OpenFlags, OptionalExtension, Transaction, TransactionBehavior,
    TransactionState, named_params, params,
};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs::{self, OpenOptions};
use std::io::{BufWriter, Write};
use std::ops::{Deref, DerefMut};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};
use unicode_casefold::UnicodeCaseFold;
use unicode_normalization::UnicodeNormalization;

#[cfg(windows)]
use windows_sys::Win32::Foundation::{
    ERROR_ALREADY_ASSIGNED, ERROR_DEVICE_ALREADY_REMEMBERED, ERROR_SUCCESS,
};
#[cfg(windows)]
use windows_sys::Win32::NetworkManagement::WNet::{
    CONNECT_TEMPORARY, NETRESOURCEW, RESOURCETYPE_DISK, WNetAddConnection2W,
    WNetCancelConnection2W, WNetGetConnectionW,
};

pub const DB_NAME: &str = "splined.db";
pub const SCHEMA_VERSION: i64 = 3;
const LEGACY_SCHEMA_VERSION: i64 = 2;
const INVENTORY_KEY: &str = "splined-media-library";
const TRACK_INVENTORY_PREFIX: &str = "tracks-v1:";
const TRACK_CREDIT_INDEX_VERSION: i64 = 3;
const CATALOG_INDEX_CANCELLED: &str = "Catalog index refresh cancelled by the operator.";
const INDEX_DATABASE_WRITERS: usize = 1;
const INDEX_REMOTE_PROVIDER_REQUESTS: usize = 0;
const SCHEMA: &str = include_str!("../../../schema/media.sql");
const SQL_TRACE_PATH_ENV: &str = "SPLINED_SQL_TRACE_PATH";
static SQL_TRACE_CONNECTION_ID: AtomicU64 = AtomicU64::new(1);

fn attach_sql_trace(connection: &mut Connection, database_path: &Path) -> Result<(), String> {
    let Some(trace_path) = std::env::var_os(SQL_TRACE_PATH_ENV)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
    else {
        return Ok(());
    };
    if let Some(parent) = trace_path.parent() {
        fs::create_dir_all(parent).map_err(|error| {
            format!(
                "Unable to create SQLite trace directory {}: {error}",
                parent.display()
            )
        })?;
    }
    let file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(&trace_path)
        .map_err(|error| {
            format!(
                "Unable to open SQLite trace {}: {error}",
                trace_path.display()
            )
        })?;
    let mut output = BufWriter::new(file);
    let connection_id = SQL_TRACE_CONNECTION_ID.fetch_add(1, Ordering::Relaxed);
    let database_path = database_path.display().to_string();
    let timestamp = || {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis()
    };
    let _ = writeln!(
        output,
        "{}\tpid={}\tconnection={}\tOPEN\tdatabase={}",
        timestamp(),
        std::process::id(),
        connection_id,
        database_path.replace(['\r', '\n', '\t'], " ")
    );
    let _ = output.flush();
    connection
        .trace_v2(
            TraceEventCodes::SQLITE_TRACE_STMT
                | TraceEventCodes::SQLITE_TRACE_PROFILE
                | TraceEventCodes::SQLITE_TRACE_CLOSE,
            Some(move |event: TraceEvent<'_>| {
                let (kind, elapsed_ms, sql) = match event {
                    TraceEvent::Stmt(_, sql) => ("BEGIN", String::new(), sql.to_string()),
                    TraceEvent::Profile(statement, elapsed) => (
                        "END",
                        format!("\telapsed_ms={:.3}", elapsed.as_secs_f64() * 1_000.0),
                        statement.sql().into_owned(),
                    ),
                    TraceEvent::Close(_) => ("CLOSE", String::new(), String::new()),
                    _ => return,
                };
                let sql = sql
                    .replace(['\r', '\n', '\t'], " ")
                    .chars()
                    .take(8192)
                    .collect::<String>();
                let _ = writeln!(
                    output,
                    "{}\tpid={}\tconnection={}\t{}{}\t{}",
                    timestamp(),
                    std::process::id(),
                    connection_id,
                    kind,
                    elapsed_ms,
                    sql
                );
                let _ = output.flush();
            }),
        )
        .map_err(db_error("enable opt-in SQLite tracing"))?;
    Ok(())
}

#[cfg(test)]
thread_local! {
    static PUBLICATION_TEST_INTERRUPTION: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

#[cfg(test)]
fn interrupt_next_publication_for_test() {
    PUBLICATION_TEST_INTERRUPTION.set(true);
}

#[cfg(test)]
fn publication_test_interrupted() -> bool {
    PUBLICATION_TEST_INTERRUPTION.replace(false)
}

#[cfg(not(test))]
fn publication_test_interrupted() -> bool {
    false
}
pub(crate) fn claim_shared_database(path: &Path) -> Result<fs::File, String> {
    let lock_path = path.with_file_name(format!(
        "{}.client-lock",
        path.file_name().unwrap_or_default().to_string_lossy()
    ));
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(&lock_path)
        .map_err(|error| {
            format!(
                "Cannot open shared database lock {}: {error}",
                lock_path.display()
            )
        })?;
    file.try_lock().map_err(|error| {
        format!(
            "The shared SPLINED database is in use by another client ({}): {error}",
            path.display()
        )
    })?;
    Ok(file)
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MediaSnapshot {
    pub schema_version: i64,
    pub database_path: String,
    pub canonical_root: String,
    pub local_root: String,
    pub albums: Vec<MediaAlbumSnapshot>,
    #[serde(skip)]
    pub artist_catalog: Option<ArtistCatalogInventory>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MediaIndexChanges {
    pub count: usize,
    pub added: usize,
    pub changed: usize,
    pub moved: usize,
    pub removed: usize,
    pub examples: Vec<String>,
    pub track_membership: TrackMembershipChanges,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct TrackMembershipChanges {
    pub added: usize,
    pub moved: usize,
    pub removed: usize,
}

impl MediaIndexChanges {
    pub fn membership_counts(&self) -> (usize, usize, usize) {
        (
            self.added + self.track_membership.added,
            self.moved + self.track_membership.moved,
            self.removed + self.track_membership.removed,
        )
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ArtistArtProfile {
    pub artist_name: String,
    pub lookup_name: String,
    pub musicbrainz_id: String,
    pub biography: String,
    pub external_url: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct IndexedArtistAppearances {
    pub album_keys: BTreeSet<String>,
    pub featured_album_keys: BTreeSet<String>,
    pub(crate) track_paths: BTreeMap<String, BTreeSet<String>>,
}

pub type IndexedArtistCatalog = BTreeMap<String, BTreeSet<String>>;
pub(crate) type PositionedArtistTracks = BTreeMap<String, BTreeMap<String, Vec<CatalogCredit>>>;

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct IndexedArtistCatalogProjection {
    pub album_keys: IndexedArtistCatalog,
    /// Exact positionally paired Artist MBIDs keyed by projected display name.
    /// Ambiguous or conflicting identities are deliberately omitted.
    pub musicbrainz_ids: BTreeMap<String, String>,
    pub credit_ids_by_identity: BTreeMap<String, BTreeSet<String>>,
    pub credit_labels_by_identity: BTreeMap<String, BTreeSet<String>>,
    pub paired_label_ids: BTreeMap<String, BTreeSet<String>>,
    pub explicit_credit_albums: IndexedArtistCatalog,
    pub owner_keys: BTreeMap<String, String>,
    pub(crate) owner_labels: BTreeMap<String, ArtistOwnerLabel>,
    pub(crate) positioned_track_credits: PositionedArtistTracks,
}

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct ArtistCatalogInventory {
    pub(crate) overrides: HashMap<String, String>,
    owners: BTreeMap<String, ArtistOwnerLabel>,
    tracks: Vec<ArtistTrackInput>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct ArtistOwnerLabel {
    pub(crate) key: String,
    pub(crate) name: String,
    pub(crate) mbid: String,
    representative: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct ArtistTrackInput {
    album_key: String,
    path: String,
    artist: String,
    mbids: String,
    title: String,
    original: Option<OriginalArtistCredit>,
}

pub(crate) fn synthetic_album_artist(artist: &str) -> bool {
    matches!(
        artist_projection_identity(artist).as_str(),
        "soundtrack" | "soundtracks" | "variousartist" | "variousartists"
    )
}

#[cfg(test)]
fn artist_credit_values(track_artist: &str, separator: &Regex) -> Vec<String> {
    artist_credit_values_with_mbids(track_artist, "", separator)
}

/// Match WebGUI's evidence-based ID3v2.3 slash handling. A bare slash is not
/// a general Artist separator because it is part of real names such as AC/DC.
/// It represents multiple TPE1 values only when the ordered MusicBrainz
/// Artist-ID cardinality proves that every slash-delimited name is a credit.
fn artist_credit_values_with_mbids(
    track_artist: &str,
    artist_mbids: &str,
    separator: &Regex,
) -> Vec<String> {
    let explicit = track_artist
        .split(['\0', '\x1f'])
        .map(str::trim)
        .filter(|credit| !credit.is_empty())
        .map(str::to_string)
        .collect::<Vec<_>>();
    if explicit.len() > 1 {
        return explicit;
    }
    let Some(joined) = explicit.first() else {
        return Vec::new();
    };
    let slash_parts = joined
        .split('/')
        .map(str::trim)
        .filter(|credit| !credit.is_empty())
        .collect::<Vec<_>>();
    let mbids = extract_mbids(artist_mbids);
    if slash_parts.len() > 1 && mbids.len() == slash_parts.len() {
        return slash_parts.into_iter().map(str::to_string).collect();
    }
    for delimiter in [" & ", ", "] {
        let parts = joined
            .split(delimiter)
            .map(str::trim)
            .filter(|credit| !credit.is_empty())
            .collect::<Vec<_>>();
        if parts.len() > 1 && parts.len() == mbids.len() {
            return parts.into_iter().map(str::to_string).collect();
        }
    }
    let separated = separator
        .split(joined)
        .map(str::trim)
        .filter(|credit| !credit.is_empty())
        .map(str::to_string)
        .collect::<Vec<_>>();
    // A configured display separator can also occur inside one real Artist
    // name. One MusicBrainz Artist ID is decisive evidence that a joined
    // value such as `Ike & Tina Turner` is one identity. Several IDs authorize
    // positions only when their cardinality exactly matches the split; a
    // nonzero mismatch cannot manufacture associations.
    if separated.len() > 1
        && (mbids.len() == 1 || !mbids.is_empty() && mbids.len() != separated.len())
    {
        vec![joined.clone()]
    } else {
        separated
    }
}

fn canonical_artist_credit_text(
    track_artist: &str,
    artist_mbids: &str,
    separator: &Regex,
) -> String {
    artist_credit_values_with_mbids(track_artist, artist_mbids, separator).join("\0")
}

fn catalog_credit_trim(value: &str) -> &str {
    // Match Python's text trim, including its four information separators.
    value.trim_matches(|ch: char| ch.is_whitespace() || matches!(ch, '\u{001c}'..='\u{001f}'))
}

fn numbered_track_artist_credit(value: &str) -> Option<&str> {
    let mut fields = value.split(" - ");
    let number = catalog_credit_trim(fields.next()?);
    let artist = catalog_credit_trim(fields.next()?);
    let title = catalog_credit_trim(fields.next()?);
    let numbered = !number.is_empty()
        && number.split('-').all(|part| {
            !part.is_empty() && part.chars().all(|character| character.is_ascii_digit())
        });
    (numbered && !artist.is_empty() && !title.is_empty()).then_some(artist)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct CatalogCredit {
    pub(crate) name: String,
    pub(crate) position: Option<usize>,
    pub(crate) mbid: Option<String>,
    pub(crate) explicit: bool,
}

pub fn catalog_ordered_mbids(value: &str) -> Vec<String> {
    static MBID: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
    MBID.get_or_init(|| {
        Regex::new(r"(?i-u:\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b)")
            .unwrap()
    })
    .find_iter(value)
    .map(|id| id.as_str().to_ascii_lowercase())
    .collect()
}

fn catalog_credit_slots<'a>(
    track_artist: &'a str,
    track_artist_mbids: &str,
    title: &'a str,
    filename: &'a str,
    owner: &str,
    separator: &crate::artist_separator::ArtistSeparator,
) -> Vec<CatalogCredit> {
    use crate::artist_unicode::casefold;
    let clean = |name: &'a str| {
        let name = catalog_credit_trim(name);
        (!name.is_empty()).then_some(name)
    };
    let tagged: Vec<_> = track_artist
        .split(['\0', '\x1f'])
        .filter_map(clean)
        .collect();
    let ids = catalog_ordered_mbids(track_artist_mbids);
    let bind = |names: Vec<&str>, positional: bool, explicit: bool| {
        let ids_match = positional && names.len() == ids.len();
        names
            .into_iter()
            .enumerate()
            .map(|(index, name)| CatalogCredit {
                name: name.to_string(),
                position: positional.then_some(index),
                mbid: ids_match.then(|| ids[index].clone()),
                explicit,
            })
            .collect::<Vec<_>>()
    };
    // Stage 04. Explicit boundaries always precede any separator heuristic.
    if tagged.len() > 1 {
        return bind(tagged, true, true);
    }
    let joined = tagged.first().copied().unwrap_or_default();
    for delimiter in ["/", " & ", ", "] {
        let names: Vec<_> = joined.split(delimiter).filter_map(clean).collect();
        if names.len() > 1 && names.len() == ids.len() {
            return bind(names, true, true);
        }
    }
    let owner_key = casefold(catalog_credit_trim(owner));
    // Some local tags retain a joined backslash credit. Treat it as
    // positioned local evidence only when the physical owner anchors the first
    // value and the ordered IDs account for every value. Keep the raw tag intact.
    if !owner_key.is_empty() && ids.len() > 1 && joined.contains('\\') {
        let names: Vec<_> = joined.split('\\').filter_map(clean).collect();
        if names.len() == ids.len()
            && names
                .first()
                .is_some_and(|lead| casefold(lead) == owner_key)
        {
            return bind(names, true, true);
        }
    }
    let configured: Vec<_> = separator
        .split(joined)
        .into_iter()
        .filter_map(clean)
        .collect();
    if configured.len() > 1 && configured.len() == ids.len() {
        return bind(configured, true, true);
    }
    let anchored = |value: &'a str, allow_ampersand: bool| -> Option<Vec<&'a str>> {
        let pattern = if allow_ampersand {
            r"(?i-u: (?:feat\.?|ft\.?|featuring|&) )"
        } else {
            r"(?i-u: (?:feat\.?|ft\.?|featuring) )"
        };
        static ANCHOR: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
        static FEATURE: std::sync::OnceLock<Regex> = std::sync::OnceLock::new();
        let compiled = if allow_ampersand { &ANCHOR } else { &FEATURE };
        if owner_key.is_empty() || casefold(catalog_credit_trim(value)) == owner_key {
            return None;
        }
        compiled
            .get_or_init(|| Regex::new(pattern).unwrap())
            .find_iter(value)
            .find_map(|split| {
                let lead = clean(&value[..split.start()])?;
                let guest = clean(&value[split.end()..])?;
                let ampersand = split.as_str() == " & ";
                if !ampersand && !separator.full_match(split.as_str()) {
                    return None;
                }
                (casefold(lead) == owner_key || ampersand && casefold(guest) == owner_key)
                    .then_some(vec![lead, guest])
            })
    };
    if let Some(names) = anchored(joined, ids.is_empty()) {
        return bind(names, false, true);
    }
    // A configured semicolon and the physical owner identify the names, but
    // incomplete IDs cannot establish their positions.
    if configured.len() > 1
        && casefold(configured[0]) == owner_key
        && configured
            .iter()
            .copied()
            .eq(joined.split(';').filter_map(clean))
    {
        return bind(configured, false, true);
    }
    if configured.len() > 1 && ids.is_empty() && casefold(joined) != owner_key {
        return bind(configured, false, true);
    }
    let mut credits = bind(tagged, true, true);
    // Delimited MBIDs can validate a single raw tag as a complete identity.
    // A title or filename cannot lend positional evidence to that tag.
    for value in [title, filename]
        .into_iter()
        .filter_map(numbered_track_artist_credit)
    {
        if credits
            .iter()
            .any(|credit| casefold(&credit.name) == casefold(value))
        {
            continue;
        }
        let configured: Vec<_> = separator
            .split(value)
            .into_iter()
            .filter_map(clean)
            .collect();
        let names = anchored(value, true).unwrap_or_else(|| {
            if value.contains(" & ") && configured.len() < 2 {
                Vec::new()
            } else {
                configured
            }
        });
        credits.extend(bind(names, false, false));
    }
    credits
}

fn indexed_track_artist_credits(
    track_artist: &str,
    track_artist_mbids: &str,
    title: &str,
    filename: &str,
    owner: &str,
    separator: &crate::artist_separator::ArtistSeparator,
) -> Vec<String> {
    catalog_credit_slots(
        track_artist,
        track_artist_mbids,
        title,
        filename,
        owner,
        separator,
    )
    .into_iter()
    .map(|credit| credit.name)
    .collect()
}

/// Project MBID-backed shared and Featured releases from the indexed tracks.
///
/// This is read-only SQLite authority: it lets the native Artist Overview use
/// the same strict per-track credit evidence as WebGUI without depending on a
/// provider cache or manufacturing selectable Various Artists/Soundtracks.
pub fn indexed_artist_appearances(
    config: &Config,
    artist_name: &str,
) -> Result<IndexedArtistAppearances, String> {
    let artist_name = artist_name.trim();
    if artist_name.is_empty() {
        return Ok(IndexedArtistAppearances::default());
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().is_file() {
        return Ok(IndexedArtistAppearances::default());
    }
    let (connection, current) = open_database_read_only(database_access.path())?;
    if current != SCHEMA_VERSION {
        return Err(incompatible_schema(current));
    }
    let separator =
        crate::artist_separator::ArtistSeparator::parse(&config.scan.artist_separator_regex)
            .unwrap_or_default();
    let escaped = artist_name
        .replace('\\', "\\\\")
        .replace('%', "\\%")
        .replace('_', "\\_");
    let pattern = format!("%{escaped}%");
    let mut statement = connection
        .prepare(
            "SELECT albums.album_key,owners.artist_name,tracks.artist_name,tracks.title,tracks.path,COALESCE(tracks.musicbrainz_artistid,'') \
             FROM tracks JOIN albums ON albums.album_key=tracks.album_key \
             JOIN artists owners ON owners.artist_key=albums.artist_key \
             WHERE trim(COALESCE(albums.musicbrainz_albumid,''))<>'' \
             AND (tracks.artist_name LIKE ?1 ESCAPE '\\' \
                  OR tracks.title LIKE ?1 ESCAPE '\\' \
                  OR tracks.path LIKE ?1 ESCAPE '\\')",
        )
        .map_err(db_error("prepare indexed Artist appearances"))?;
    let rows = statement
        .query_map([pattern], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
                row.get::<_, String>(5)?,
            ))
        })
        .map_err(db_error("query indexed Artist appearances"))?;
    let mut appearances = IndexedArtistAppearances::default();
    for row in rows {
        let (album_key, owner, track_artist, title, path, track_artist_mbids) =
            row.map_err(db_error("read indexed Artist appearance"))?;
        let filename = Path::new(&path)
            .file_stem()
            .and_then(|value| value.to_str())
            .unwrap_or_default();
        let matched = indexed_track_artist_credits(
            &track_artist,
            &track_artist_mbids,
            &title,
            filename,
            &owner,
            &separator,
        )
        .into_iter()
        .any(|credit| {
            crate::artist_unicode::casefold(&credit) == crate::artist_unicode::casefold(artist_name)
        });
        if !matched {
            continue;
        }
        appearances.album_keys.insert(album_key.clone());
        if !owner.trim().eq_ignore_ascii_case(artist_name) && !synthetic_album_artist(&owner) {
            appearances.featured_album_keys.insert(album_key);
        }
    }
    Ok(appearances)
}

/// Return every real Artist credited on an indexed Album.
///
/// Album ownership remains unchanged: the map is a presentation projection
/// from Artist name to Album keys. This makes Featured/Soundtrack/Various
/// performers selectable without manufacturing duplicate Album rows or
/// exposing the synthetic Various Artists/Soundtracks owners.
pub fn indexed_artist_catalog_projection(
    database_path: &str,
    artist_separator_regex: &str,
) -> Result<IndexedArtistCatalogProjection, String> {
    let path = Path::new(database_path);
    if !path.is_file() {
        return Ok(IndexedArtistCatalogProjection::default());
    }
    let (connection, current) = open_database_read_only(path)?;
    if current != SCHEMA_VERSION {
        return Err(incompatible_schema(current));
    }
    let snapshot = connection
        .unchecked_transaction()
        .map_err(db_error("pin Artist evidence generation"))?;
    read_artist_catalog_inventory(&snapshot)?.project(artist_separator_regex)
}

fn read_artist_catalog_inventory(snapshot: &Connection) -> Result<ArtistCatalogInventory, String> {
    let owners = snapshot
        .prepare(
            "SELECT albums.album_key,albums.artist_key,artists.artist_name,\
            COALESCE(artists.musicbrainz_artistid,''),albums.representative_file \
         FROM albums JOIN artists ON artists.artist_key=albums.artist_key",
        )
        .map_err(db_error("prepare physical Album owners"))?
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                ArtistOwnerLabel {
                    key: row.get(1)?,
                    name: row.get(2)?,
                    mbid: row.get(3)?,
                    representative: row.get(4)?,
                },
            ))
        })
        .map_err(db_error("query physical Album owners"))?
        .collect::<Result<BTreeMap<_, _>, _>>()
        .map_err(db_error("read physical Album owners"))?;
    let mut statement = snapshot
        .prepare(
            "SELECT albums.album_key,tracks.artist_name,tracks.title,tracks.path, \
                    COALESCE(tracks.musicbrainz_artistid,''),tracks.file_size, \
                    tracks.file_mtime_ns,evidence.payload_json \
             FROM tracks JOIN albums ON albums.album_key=tracks.album_key \
             LEFT JOIN cache_entries evidence ON evidence.cache_key='art004:track:'||tracks.track_key \
             ORDER BY albums.album_key,tracks.path COLLATE NOCASE",
        )
        .map_err(db_error("prepare indexed Artist catalog"))?;
    let tracks = statement
        .query_map([], |row| {
            let size: i64 = row.get(5)?;
            let mtime: i64 = row.get(6)?;
            let original = row
                .get::<_, Option<String>>(7)?
                .as_deref()
                .and_then(|payload| serde_json::from_str::<OriginalArtistCredit>(payload).ok())
                .filter(|tags| tags.file_size == size && tags.file_mtime_ns == mtime);
            Ok(ArtistTrackInput {
                album_key: row.get(0)?,
                artist: row.get(1)?,
                title: row.get(2)?,
                path: row.get(3)?,
                mbids: row.get(4)?,
                original,
            })
        })
        .map_err(db_error("query indexed Artist catalog"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read indexed Artist catalog"))?;
    Ok(ArtistCatalogInventory {
        overrides: read_album_category_overrides(snapshot)?,
        owners,
        tracks,
    })
}

impl ArtistCatalogInventory {
    pub(crate) fn project(
        mut self,
        artist_separator_regex: &str,
    ) -> Result<IndexedArtistCatalogProjection, String> {
        let separator = crate::artist_separator::ArtistSeparator::parse(artist_separator_regex)
            .unwrap_or_default();
        for track in &self.tracks {
            let Some(owner) = self.owners.get_mut(&track.album_key) else {
                continue;
            };
            let Some(tags) = &track.original else {
                continue;
            };
            if owner.representative == track.path {
                if let Some(name) = [
                    tags.album_artist.as_deref().unwrap_or_default(),
                    &tags.artist,
                ]
                .into_iter()
                .flat_map(|value| value.split(['\0', '\x1f']))
                .map(str::trim)
                .find(|name| !name.is_empty())
                {
                    owner.name = name.to_string();
                }
                if let Some(ids) = &tags.album_artist_mbids {
                    owner.mbid.clone_from(ids);
                }
            }
        }
        // Resolve physical Track edges before deriving presentation identities.
        let mut positioned_track_credits = PositionedArtistTracks::new();
        for ArtistTrackInput {
            album_key,
            path,
            artist,
            mbids,
            title,
            original,
        } in self.tracks
        {
            let Some(owner) = self.owners.get(&album_key).map(|owner| &owner.name) else {
                continue;
            };
            let (track_artist, track_artist_mbids, title) = original
                .map_or((artist, mbids, title), |tags| {
                    (tags.artist, tags.mbids, tags.title)
                });
            let filename = Path::new(path.rsplit(['/', '\\']).next().unwrap_or(&path))
                .file_stem()
                .and_then(|value| value.to_str())
                .unwrap_or_default();
            let credits = catalog_credit_slots(
                &track_artist,
                &track_artist_mbids,
                &title,
                filename,
                owner,
                &separator,
            );
            if !credits.is_empty() {
                positioned_track_credits
                    .entry(album_key)
                    .or_default()
                    .insert(path, credits);
            }
        }
        let mut names = BTreeMap::<String, String>::new();
        let mut album_keys = BTreeMap::<String, BTreeSet<String>>::new();
        let mut musicbrainz_ids = BTreeMap::<String, String>::new();
        let mut ambiguous_ids = BTreeSet::<String>::new();
        let mut credit_ids_by_identity = BTreeMap::<String, BTreeSet<String>>::new();
        let mut credit_labels_by_identity = BTreeMap::<String, BTreeSet<String>>::new();
        let mut paired_label_ids = BTreeMap::<String, BTreeSet<String>>::new();
        let mut explicit_credit_albums = IndexedArtistCatalog::new();
        for (album_key, tracks) in &positioned_track_credits {
            let owner = &self.owners[album_key].name;
            for edge in tracks.values().flatten() {
                let credit = &edge.name;
                if synthetic_album_artist(credit) {
                    continue;
                }
                let identity = artist_projection_identity(credit);
                if edge.explicit {
                    explicit_credit_albums
                        .entry(identity.clone())
                        .or_default()
                        .insert(album_key.clone());
                }
                // A positionally paired MusicBrainz Artist ID makes the track
                // credit authoritative for presentation.  This mirrors WebGUI's
                // canonical-row policy and lets a filesystem-safe owner such as
                // `AC-DC` merge into the tagged `AC/DC` identity without changing
                // any durable SQLite owner or Album key.
                let authoritative_credit = edge.mbid.is_some();
                credit_labels_by_identity
                    .entry(identity.clone())
                    .or_default()
                    .insert(credit.clone());
                let display = if authoritative_credit {
                    credit.to_string()
                } else if identity == artist_projection_identity(&owner) {
                    owner.to_string()
                } else {
                    credit.to_string()
                };
                if authoritative_credit {
                    names.insert(identity.clone(), display);
                } else {
                    names.entry(identity.clone()).or_insert(display);
                }
                album_keys
                    .entry(identity.clone())
                    .or_default()
                    .insert(album_key.clone());
                if let Some(candidate) = &edge.mbid {
                    credit_ids_by_identity
                        .entry(identity.clone())
                        .or_default()
                        .insert(candidate.clone());
                    paired_label_ids
                        .entry(credit.clone())
                        .or_default()
                        .insert(candidate.clone());
                    if ambiguous_ids.contains(&identity) {
                        continue;
                    }
                    if musicbrainz_ids
                        .get(&identity)
                        .is_some_and(|saved| !saved.eq_ignore_ascii_case(&candidate))
                    {
                        musicbrainz_ids.remove(&identity);
                        ambiguous_ids.insert(identity.clone());
                    } else {
                        musicbrainz_ids.insert(identity.clone(), candidate.clone());
                    }
                }
            }
        }
        let album_keys = album_keys
            .into_iter()
            .filter_map(|(identity, keys)| names.get(&identity).cloned().map(|name| (name, keys)))
            .collect::<IndexedArtistCatalog>();
        let musicbrainz_ids = musicbrainz_ids
            .into_iter()
            .filter_map(|(identity, mbid)| names.get(&identity).cloned().map(|name| (name, mbid)))
            .collect();
        Ok(IndexedArtistCatalogProjection {
            album_keys,
            musicbrainz_ids,
            credit_ids_by_identity,
            credit_labels_by_identity,
            paired_label_ids,
            explicit_credit_albums,
            owner_keys: self
                .owners
                .iter()
                .map(|(album, owner)| (album.clone(), owner.key.clone()))
                .collect(),
            owner_labels: self.owners,
            positioned_track_credits,
        })
    }
}

pub fn indexed_artist_catalog(database_path: &str) -> Result<IndexedArtistCatalog, String> {
    indexed_artist_catalog_projection(database_path, crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX)
        .map(|projection| projection.album_keys)
}

pub fn find_media_index_changes(config: &Config) -> Result<MediaIndexChanges, String> {
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().is_file() {
        return Ok(empty_media_index_changes());
    }
    let (connection, version) = open_database_read_only(database_access.path())?;
    if version != SCHEMA_VERSION {
        return Err(incompatible_schema(version));
    }
    let summary = connection
        .query_row(
            "SELECT change_summary_json FROM catalog_index_state WHERE singleton=1",
            [],
            |row| row.get::<_, String>(0),
        )
        .optional()
        .map_err(db_error("read cached media-index changes"))?;
    summary
        .as_deref()
        .map(parse_media_index_changes)
        .transpose()
        .map(|value| value.unwrap_or_else(empty_media_index_changes))
}

fn empty_media_index_changes() -> MediaIndexChanges {
    MediaIndexChanges {
        count: 0,
        added: 0,
        changed: 0,
        moved: 0,
        removed: 0,
        examples: Vec::new(),
        track_membership: TrackMembershipChanges::default(),
    }
}

fn parse_media_index_changes(value: &str) -> Result<MediaIndexChanges, String> {
    let value: Value = serde_json::from_str(value)
        .map_err(|error| format!("Cached media-index changes are invalid JSON: {error}"))?;
    let number = |key: &str| {
        value
            .get(key)
            .and_then(Value::as_u64)
            .and_then(|value| usize::try_from(value).ok())
            .unwrap_or(0)
    };
    let added = number("added");
    let changed = number("changed");
    let moved = number("moved");
    let removed = number("removed");
    Ok(MediaIndexChanges {
        count: value
            .get("count")
            .and_then(Value::as_u64)
            .and_then(|value| usize::try_from(value).ok())
            .unwrap_or(added + changed + moved + removed),
        added,
        changed,
        moved,
        removed,
        track_membership: value
            .get("track_membership")
            .cloned()
            .map(serde_json::from_value)
            .transpose()
            .map_err(|error| format!("Cached Track membership is invalid JSON: {error}"))?
            .unwrap_or_default(),
        examples: value
            .get("examples")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(Value::as_str)
            .map(str::to_string)
            .collect(),
    })
}

/// Compare track paths in existing Albums. Only unmatched paths can be
/// paired as a move, and the recorded file facts must identify both sides.
fn collect_track_membership_changes(
    connection: &Connection,
    album_key: &str,
    observed: &[TrackInventoryFact],
    unmatched: &mut BTreeMap<(i64, i64), (usize, usize)>,
) -> Result<(), String> {
    let mut statement = connection
        .prepare_cached("SELECT path,file_size,file_mtime_ns FROM tracks WHERE album_key=?1")
        .map_err(db_error("prepare indexed Track membership"))?;
    let indexed = statement
        .query_map([album_key], |row| {
            let path: String = row.get(0)?;
            Ok((
                casefold(&path),
                (row.get::<_, i64>(1)?, row.get::<_, i64>(2)?),
            ))
        })
        .map_err(db_error("read indexed Track membership"))?;
    let mut indexed = indexed
        .collect::<Result<BTreeMap<_, _>, _>>()
        .map_err(db_error("decode indexed Track membership"))?;
    // An older catalog may have an Album row before any Track rows were published.
    if indexed.is_empty() {
        return Ok(());
    }
    for track in observed {
        if indexed.remove(&casefold(&track.canonical_path)).is_none() {
            let size = i64::try_from(track.size).unwrap_or(i64::MAX);
            unmatched.entry((size, track.mtime_ns)).or_default().0 += 1;
        }
    }
    for facts in indexed.into_values() {
        unmatched.entry(facts).or_default().1 += 1;
    }
    Ok(())
}

/// Probe Album paths plus track path/size/mtime manifests without opening
/// tags.  The result is persisted for subsequent nonblocking UI reads.
pub fn detect_media_index_changes(config: &Config) -> Result<MediaIndexChanges, String> {
    let local_root = config.library.music_library.trim();
    if local_root.is_empty() {
        return Ok(empty_media_index_changes());
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().exists() {
        return Ok(empty_media_index_changes());
    }
    let mut connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let (catalog_state, cached_summary) = connection
        .query_row(
            "SELECT catalog_state,change_summary_json FROM catalog_index_state WHERE singleton=1",
            [],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
        .optional()
        .map_err(db_error("read catalog probe state"))?
        .unwrap_or_else(|| ("initializing".to_string(), "{}".to_string()));
    if catalog_state == "maintenance" {
        return parse_media_index_changes(&cached_summary);
    }
    let Some(signature) = read_signature(&connection)? else {
        return Ok(empty_media_index_changes());
    };
    validate_signature(config, Some(&signature))?;
    let canonical_root = signature
        .get("library_root")
        .and_then(Value::as_str)
        .ok_or_else(|| "The media index has no canonical library root.".to_string())?;
    let mapper = PathMapper::new(canonical_root, local_root)?;
    let manifest_cover_name = signature
        .get("cover_name")
        .and_then(Value::as_str)
        .unwrap_or(&config.output.file_name);
    let manifest_artist_separator = signature
        .get("artist_separator_regex")
        .and_then(Value::as_str)
        .unwrap_or(&config.scan.artist_separator_regex);
    let ignored = if config.scan.sqlite_shared {
        signature
            .get("ignored_subs")
            .and_then(Value::as_array)
            .ok_or_else(|| "The shared inventory has no ignored-folder policy.".to_string())?
            .iter()
            .map(|value| value.as_str().map(str::to_string))
            .collect::<Option<Vec<_>>>()
            .ok_or_else(|| {
                "The shared inventory has an invalid ignored-folder policy.".to_string()
            })?
    } else {
        config.library.ignored_subs.clone()
    };
    connection
        .execute_batch(
            "DROP TABLE IF EXISTS temp.catalog_probe_paths;
             CREATE TEMP TABLE catalog_probe_paths(
                 album_path TEXT PRIMARY KEY COLLATE NOCASE,
                 track_count INTEGER NOT NULL,
                 total_size INTEGER NOT NULL,
                 newest_mtime_ns INTEGER NOT NULL,
                 artwork_signature TEXT NOT NULL
             ) WITHOUT ROWID;",
        )
        .map_err(db_error("prepare bounded catalog change probe"))?;
    let manifest_count: i64 = connection
        .query_row("SELECT count(*) FROM catalog_change_manifest", [], |row| {
            row.get(0)
        })
        .map_err(db_error("count catalog change manifest"))?;
    let mut added = 0_usize;
    let mut changed = 0_usize;
    let mut unmatched_tracks = BTreeMap::new();
    let mut examples = Vec::new();
    walk_album_directories(Path::new(local_root), &ignored, |album| {
        let canonical = mapper.to_canonical(&album.path.to_string_lossy())?;
        let tracks = album_track_inventory(&album, &mapper)?;
        let representative = tracks.first().ok_or_else(|| {
            format!(
                "Album has no representative track: {}",
                album.path.display()
            )
        })?;
        let representative_size = i64::try_from(representative.size).unwrap_or(i64::MAX);
        let fingerprint = fallback_album_inventory_fingerprint_from_facts(&tracks, &mapper);
        let artwork_signature =
            album_artwork_inventory_signature(&album.path, manifest_cover_name)?;
        let (total_size, newest_mtime_ns) =
            tracks
                .iter()
                .fold((0_i64, 0_i64), |(total, newest), track| {
                    let size = i64::try_from(track.size).unwrap_or(i64::MAX);
                    (total.saturating_add(size), newest.max(track.mtime_ns))
                });
        let coordinator_signature = short_hash(&format!(
            "{}\0{}\0{}\0{}\0{}",
            fingerprint,
            artwork_signature,
            casefold(manifest_cover_name),
            manifest_artist_separator,
            TRACK_CREDIT_INDEX_VERSION
        ));
        let manifest = (manifest_count > 0)
            .then(|| {
                connection
                    .query_row(
                        "SELECT album_key,inventory_signature FROM catalog_change_manifest
                         WHERE album_path=?1 COLLATE NOCASE",
                        [&canonical],
                        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
                    )
                    .optional()
                    .map_err(db_error("read published Album manifest"))
            })
            .transpose()?
            .flatten();
        let legacy = if manifest_count == 0 {
            connection
                .query_row(
                    "SELECT album_key,track_count,COALESCE(inventory_fingerprint,''),
                            COALESCE(representative_file,''),COALESCE(representative_size,0),
                            COALESCE(representative_mtime_ns,0)
                     FROM albums WHERE lower(path)=lower(?1)",
                    [&canonical],
                    |row| {
                        Ok((
                            row.get::<_, String>(0)?,
                            row.get::<_, i64>(1)?,
                            row.get::<_, String>(2)?,
                            row.get::<_, String>(3)?,
                            row.get::<_, i64>(4)?,
                            row.get::<_, i64>(5)?,
                        ))
                    },
                )
                .optional()
                .map_err(db_error("read legacy Album manifest"))?
        } else {
            None
        };
        let indexed_album_key = manifest
            .as_ref()
            .map(|(key, _)| key)
            .or_else(|| legacy.as_ref().map(|(key, ..)| key));
        let unchanged = manifest
            .as_ref()
            .is_some_and(|(_, saved)| saved == &coordinator_signature)
            || legacy.as_ref().is_some_and(
                |(
                    _,
                    track_count,
                    saved_fingerprint,
                    saved_representative,
                    saved_size,
                    saved_mtime,
                )| {
                    *track_count == album.audio_files.len() as i64
                        && saved_representative.eq_ignore_ascii_case(&representative.canonical_path)
                        && *saved_size == representative_size
                        && *saved_mtime == representative.mtime_ns
                        && (saved_fingerprint == &fingerprint
                            || (!saved_fingerprint.contains(':')
                                && fingerprint
                                    .strip_prefix(TRACK_INVENTORY_PREFIX)
                                    .is_some_and(|value| value == saved_fingerprint)))
                },
            );
        if !unchanged {
            if let Some(album_key) = indexed_album_key {
                changed += 1;
                collect_track_membership_changes(
                    &connection,
                    album_key,
                    &tracks,
                    &mut unmatched_tracks,
                )?;
            } else {
                added += 1;
            }
            if examples.len() < 3 {
                examples.push(album.path.display().to_string());
            }
        }
        connection
            .execute(
                "INSERT OR REPLACE INTO catalog_probe_paths(
                     album_path,track_count,total_size,newest_mtime_ns,artwork_signature
                 ) VALUES(?1,?2,?3,?4,?5)",
                params![
                    canonical,
                    i64::try_from(album.audio_files.len()).unwrap_or(i64::MAX),
                    total_size,
                    newest_mtime_ns,
                    artwork_signature,
                ],
            )
            .map_err(db_error("checkpoint catalog probe path"))?;
        Ok(())
    })?;
    if !Path::new(local_root).is_dir() {
        return Err("The music library became unavailable during the check.".into());
    }
    let source_table = if manifest_count > 0 {
        "catalog_change_manifest"
    } else {
        "albums"
    };
    let source_path = if manifest_count > 0 {
        "album_path"
    } else {
        "path"
    };
    let raw_removed: usize = connection
        .query_row(
            &format!(
                "SELECT count(*) FROM {source_table} source
                 WHERE NOT EXISTS(SELECT 1 FROM catalog_probe_paths probe
                     WHERE lower(probe.album_path)=lower(source.{source_path}))"
            ),
            [],
            |row| row.get::<_, i64>(0),
        )
        .map_err(db_error("count removed Album manifests"))?
        .try_into()
        .unwrap_or(usize::MAX);
    let moved: usize = if manifest_count > 0 {
        connection
            .query_row(
                "WITH added AS (
                     SELECT track_count,total_size,newest_mtime_ns,artwork_signature,
                            count(*) AS n
                     FROM catalog_probe_paths probe
                     WHERE NOT EXISTS(SELECT 1 FROM catalog_change_manifest saved
                         WHERE lower(saved.album_path)=lower(probe.album_path))
                     GROUP BY track_count,total_size,newest_mtime_ns,artwork_signature
                 ), removed AS (
                     SELECT track_count,total_size,newest_mtime_ns,artwork_signature,
                            count(*) AS n
                     FROM catalog_change_manifest saved
                     WHERE NOT EXISTS(SELECT 1 FROM catalog_probe_paths probe
                         WHERE lower(probe.album_path)=lower(saved.album_path))
                     GROUP BY track_count,total_size,newest_mtime_ns,artwork_signature
                 )
                 SELECT COALESCE(sum(min(added.n,removed.n)),0)
                 FROM added JOIN removed
                 USING(track_count,total_size,newest_mtime_ns,artwork_signature)",
                [],
                |row| row.get::<_, i64>(0),
            )
            .map_err(db_error("pair moved Album manifests"))?
            .try_into()
            .unwrap_or(usize::MAX)
    } else {
        0
    };
    added = added.saturating_sub(moved);
    let removed = raw_removed.saturating_sub(moved);
    if examples.len() < 3 {
        let mut statement = connection
            .prepare(&format!(
                "SELECT source.{source_path} FROM {source_table} source
                 WHERE NOT EXISTS(SELECT 1 FROM catalog_probe_paths probe
                     WHERE lower(probe.album_path)=lower(source.{source_path}))
                 ORDER BY source.{source_path} COLLATE NOCASE LIMIT ?1"
            ))
            .map_err(db_error("prepare removed Album examples"))?;
        let limit = i64::try_from(3 - examples.len()).unwrap_or(3);
        let rows = statement
            .query_map([limit], |row| row.get::<_, String>(0))
            .map_err(db_error("read removed Album examples"))?;
        for path in rows {
            let canonical = path.map_err(db_error("decode removed Album example"))?;
            examples.push(mapper.to_local(&canonical).unwrap_or(canonical));
        }
    }
    let mut track_membership = TrackMembershipChanges::default();
    for ((size, mtime), (added, removed)) in unmatched_tracks {
        if size > 0 && mtime > 0 && added == 1 && removed == 1 {
            track_membership.moved += 1;
        } else {
            track_membership.added += added;
            track_membership.removed += removed;
        }
    }
    let changes = MediaIndexChanges {
        count: added
            .saturating_add(changed)
            .saturating_add(moved)
            .saturating_add(removed),
        added,
        changed,
        moved,
        removed,
        examples,
        track_membership,
    };
    let summary = json!({
        "count": changes.count,
        "added": changes.added,
        "changed": changes.changed,
        "moved": changes.moved,
        "removed": changes.removed,
        "examples": changes.examples,
        "track_membership": changes.track_membership,
    });
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error("start catalog change summary publication"))?;
    transaction
        .execute(
            "UPDATE catalog_index_state SET change_summary_json=?1,
                 updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
             WHERE singleton=1 AND catalog_state<>'maintenance'",
            [summary.to_string()],
        )
        .map_err(db_error("publish catalog change summary"))?;
    transaction
        .commit()
        .map_err(db_error("commit catalog change summary"))?;
    Ok(changes)
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MediaAlbumSnapshot {
    pub album_key: String,
    pub artist: String,
    pub tagged_artist: String,
    pub title: String,
    pub path: String,
    pub representative_file: String,
    pub status: String,
    pub compilation: bool,
    pub compilation_track_art_eligible: bool,
    pub compilation_tracks: Vec<MediaTrackSnapshot>,
    pub track_count: i64,
    #[serde(default)]
    pub compilation_completed_tracks: i64,
    pub release_year: String,
    pub artist_mbid: String,
    pub album_mbid: String,
    pub release_group_mbid: String,
    pub has_local_artwork: bool,
    pub local_artwork_files: Vec<String>,
    pub cover_path: String,
    pub cover_name: String,
    pub cover_format: String,
    pub cover_width: i64,
    pub cover_height: i64,
    pub root_files: i64,
    pub cover_files: i64,
    pub processed_at: Option<String>,
    pub timeout_until: Option<String>,
    pub selected_source: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct MediaTrackSnapshot {
    pub path: String,
    pub title: String,
    #[serde(default)]
    pub artist: String,
    pub embedded_artwork_recorded: bool,
}

/// Enumerate one missing-MBID Album for the Fallback tree without opening
/// audio tags or mutating the library. The SQLite index intentionally keeps
/// Album-level representatives, so this narrow, read-only pass fills in any
/// track rows that have not yet entered the embedded-artwork ledger.
pub fn fallback_tracks_from_folder(
    album_path: &Path,
    cached: &[MediaTrackSnapshot],
) -> Result<Vec<MediaTrackSnapshot>, String> {
    let completed = cached
        .iter()
        .filter(|track| track.embedded_artwork_recorded)
        .map(|track| track.path.to_ascii_lowercase())
        .collect::<HashSet<_>>();
    let mut tracks = fs::read_dir(album_path)
        .map_err(|error| {
            format!(
                "Unable to read fallback Album tracks {}: {error}",
                album_path.display()
            )
        })?
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let file_type = entry.file_type().ok()?;
            let path = entry.path();
            (file_type.is_file() && is_supported_audio_path(&path)).then_some(path)
        })
        .map(|path| {
            let path_text = path.to_string_lossy().into_owned();
            let evidence = read_local_track_evidence(&path).ok();
            let title = evidence
                .as_ref()
                .map(|value| value.title.trim())
                .filter(|value| !value.is_empty())
                .map(str::to_string)
                .unwrap_or_else(|| {
                    path.file_stem()
                        .and_then(|value| value.to_str())
                        .unwrap_or("")
                        .to_string()
                });
            let artist = evidence
                .as_ref()
                .map(|value| value.artist.trim().to_string())
                .unwrap_or_default();
            MediaTrackSnapshot {
                embedded_artwork_recorded: completed.contains(&path_text.to_ascii_lowercase()),
                path: path_text,
                title,
                artist,
            }
        })
        .collect::<Vec<_>>();
    tracks.sort_by_key(|track| casefold(&track.path));
    Ok(tracks)
}

fn is_supported_audio_path(path: &Path) -> bool {
    path.extension()
        .and_then(|value| value.to_str())
        .is_some_and(|value| {
            matches!(
                value.to_ascii_lowercase().as_str(),
                "mp3" | "flac" | "m4a" | "mp4" | "ogg" | "opus" | "wav" | "aiff" | "aif"
            )
        })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompilationLocalArtwork {
    pub track_path: PathBuf,
    pub album_path: PathBuf,
    pub album_title: String,
    pub album_artist: String,
    pub release_mbid: String,
    pub release_group_mbid: String,
    pub cover_path: PathBuf,
    pub cover_format: String,
    pub cover_width: u32,
    pub cover_height: u32,
    pub recording_match: bool,
    pub curated_compilation: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExistingCompilationArtwork {
    pub track_path: PathBuf,
    pub artwork_sha256: String,
}

#[derive(Debug, Clone)]
pub struct CompilationArtworkApplication<'a> {
    pub album_path: &'a Path,
    pub track_path: &'a Path,
    pub recording_mbid: &'a str,
    pub artist_mbids_key: &'a str,
    pub source_kind: &'a str,
    pub source_locator: &'a str,
    pub release_mbid: Option<&'a str>,
    pub artwork: &'a [u8],
    pub outcome: &'a str,
    pub total_tracks: usize,
    pub completed_tracks: usize,
    pub publish_coordination: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RecordingReleaseCacheRow {
    pub recording_mbid: String,
    pub release_mbid: String,
    pub release_group_mbid: Option<String>,
    pub release_class: String,
    pub class_rank: u8,
    pub candidate_rank: usize,
    pub release_title: String,
    pub release_artist: String,
    pub artist_mbids_key: String,
    pub release_date: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PathMapper {
    canonical_root: String,
    local_root: String,
}

impl PathMapper {
    pub fn new(
        canonical_root: impl Into<String>,
        local_root: impl Into<String>,
    ) -> Result<Self, String> {
        let canonical_root = trim_root(&canonical_root.into());
        let local_root = trim_root(&local_root.into());
        if canonical_root.is_empty() || local_root.is_empty() {
            return Err(
                "SPLINED database path mapping requires canonical and local library roots."
                    .to_string(),
            );
        }
        Ok(Self {
            canonical_root,
            local_root,
        })
    }

    pub fn canonical_root(&self) -> &str {
        &self.canonical_root
    }

    pub fn local_root(&self) -> &str {
        &self.local_root
    }

    pub fn to_local(&self, canonical: &str) -> Result<String, String> {
        map_root(canonical, &self.canonical_root, &self.local_root, true)
    }

    pub fn to_canonical(&self, local: &str) -> Result<String, String> {
        map_root(local, &self.local_root, &self.canonical_root, cfg!(windows))
    }

    fn json_paths_to_local(&self, value: &str) -> Vec<String> {
        serde_json::from_str::<Vec<String>>(value)
            .unwrap_or_default()
            .into_iter()
            .filter_map(|path| self.to_local(&path).ok())
            .collect()
    }
}

#[derive(Debug, Clone)]
struct ExistingAlbum {
    album_key: String,
    artist_key: String,
    artist_name: String,
    artist_sort: String,
    album_name: String,
    album_sort: String,
    album_mbid: String,
    release_group_mbid: String,
    artist_mbid: String,
    release_year: String,
    compilation: bool,
    path: String,
    representative_file: String,
    representative_size: i64,
    representative_mtime_ns: i64,
    tag_signature: String,
    track_count: i64,
    inventory_fingerprint: String,
    status: String,
    processed_at: Option<String>,
    bypassed: bool,
    timeout_until: Option<String>,
    selected_source: Option<String>,
    created_at: String,
}

#[derive(Debug, Clone)]
struct ExistingTrack {
    key: String,
    title: String,
    artist_name: String,
    recording_mbid: String,
    artist_mbid: String,
    file_size: i64,
    file_mtime_ns: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct AlbumRow {
    artist_key: String,
    artist_name: String,
    artist_sort: String,
    artist_mbid: String,
    artist_primary_path: String,
    album_key: String,
    album_name: String,
    album_sort: String,
    album_mbid: String,
    release_group_mbid: String,
    release_year: String,
    compilation: bool,
    path: String,
    representative_file: String,
    representative_size: i64,
    representative_mtime_ns: i64,
    tag_signature: String,
    track_count: i64,
    inventory_fingerprint: String,
    status: String,
    cover_found: bool,
    cover_path: String,
    cover_name: String,
    cover_format: String,
    cover_width: Option<u32>,
    cover_height: Option<u32>,
    artwork_jpeg: i64,
    artwork_png: i64,
    artwork_webp: i64,
    artwork_other: i64,
    root_files: i64,
    cover_files: i64,
    cover_names_json: String,
    local_art_json: String,
    other_filenames_json: String,
    webp_found: bool,
    webp_size_mb: f64,
    webp_resolution: String,
    webp_conversion: bool,
    processed_at: Option<String>,
    bypassed: bool,
    timeout_until: Option<String>,
    selected_source: Option<String>,
    created_at: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
struct TrackRow {
    #[serde(default)]
    indexed_key: Option<String>,
    album_key: String,
    path: String,
    title: String,
    artist_name: String,
    recording_mbid: String,
    artist_mbid: String,
    file_size: i64,
    file_mtime_ns: i64,
    #[serde(default)]
    original_artist_credit: Option<OriginalArtistCredit>,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
struct OriginalArtistCredit {
    artist: String,
    mbids: String,
    title: String,
    #[serde(default)]
    album_artist: Option<String>,
    #[serde(default)]
    album_artist_mbids: Option<String>,
    #[serde(default)]
    album: Option<String>,
    #[serde(default)]
    album_mbid: Option<String>,
    #[serde(default)]
    release_group_mbid: Option<String>,
    #[serde(default)]
    recording_mbid: Option<String>,
    #[serde(default)]
    compilation: Option<String>,
    #[serde(default)]
    tag_source: Option<String>,
    file_size: i64,
    file_mtime_ns: i64,
}

impl OriginalArtistCredit {
    fn capture(evidence: &LocalTrackEvidence, file_size: i64, file_mtime_ns: i64) -> Self {
        Self {
            artist: evidence.artist.clone(),
            mbids: evidence.musicbrainz_artist_id.clone().unwrap_or_default(),
            title: evidence.title.clone(),
            album_artist: evidence.album_artist.clone(),
            album_artist_mbids: evidence.album_artist_mbids.clone(),
            album: evidence.album.clone(),
            album_mbid: evidence.musicbrainz_album_id.clone(),
            release_group_mbid: evidence.release_group_mbid.clone(),
            recording_mbid: evidence.musicbrainz_track_id.clone(),
            compilation: evidence.compilation.clone(),
            tag_source: Some(evidence.tag_source.to_string()),
            file_size,
            file_mtime_ns,
        }
    }
}

fn publish_original_artist_credit(
    connection: &Connection,
    track: &TrackRow,
    now: &str,
) -> Result<(), String> {
    let Some(tags) = &track.original_artist_credit else {
        return Ok(());
    };
    let payload = serde_json::to_string(tags)
        .map_err(|error| format!("Serialize Artist tag evidence: {error}"))?;
    connection.execute(
        "INSERT INTO cache_entries(cache_key,cache_type,album_key,payload_json,created_at,updated_at) \
         VALUES(?1,'art004-track',?2,?3,?4,?4) \
         ON CONFLICT(cache_key) DO UPDATE SET album_key=excluded.album_key, \
         payload_json=excluded.payload_json,updated_at=excluded.updated_at",
        params![format!("art004:track:{}", short_hash(&track.path)), track.album_key, payload, now],
    ).map_err(db_error("publish original Artist tag evidence"))?;
    Ok(())
}

fn remove_orphaned_artist_credits(connection: &Connection) -> Result<(), String> {
    connection
        .execute(
            "DELETE FROM cache_entries WHERE cache_type='art004-track' AND NOT EXISTS( \
         SELECT 1 FROM tracks WHERE tracks.track_key=substr(cache_entries.cache_key,14))",
            [],
        )
        .map_err(db_error("remove stale Artist tag evidence"))?;
    Ok(())
}
#[derive(Debug, Default)]
struct CoverFacts {
    found: bool,
    path: String,
    name: String,
    format: String,
    width: Option<u32>,
    height: Option<u32>,
    jpeg: i64,
    png: i64,
    webp: i64,
    other: i64,
    root_files: i64,
    cover_files: i64,
    cover_names: Vec<String>,
    local_art: Vec<String>,
    other_filenames: Vec<String>,
    webp_size_mb: f64,
    webp_resolution: String,
    webp_conversion: bool,
}

#[derive(Debug, Clone)]
pub struct RuntimeArtworkMaterial {
    pub path: PathBuf,
    pub format: String,
    pub width: u32,
    pub height: u32,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct AlbumOutcomeTiming {
    pub database_ms: u64,
    pub filesystem_ms: u64,
    pub identity_ms: u64,
    pub update_ms: u64,
    pub aggregate_ms: u64,
    pub audit_ms: u64,
    pub commit_ms: u64,
    pub total_ms: u64,
}

enum OutcomeMaterial<'a> {
    Inspect,
    Runtime(Option<&'a RuntimeArtworkMaterial>),
}

pub fn database_path(cache_dir: impl AsRef<Path>) -> PathBuf {
    cache_dir.as_ref().join(DB_NAME)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DatabaseResetResult {
    pub database_path: PathBuf,
    pub removed_artists: i64,
    pub removed_albums: i64,
    pub removed_tracks: i64,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct DatabaseSchemaUpgradeCounts {
    pub artists: i64,
    pub albums: i64,
    pub tracks: i64,
    pub history: i64,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DatabaseSchemaUpgradePlan {
    pub database_path: PathBuf,
    pub backup_directory: PathBuf,
    pub from_version: i64,
    pub to_version: i64,
    pub database_size_bytes: u64,
    pub preserved: DatabaseSchemaUpgradeCounts,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DatabaseSchemaUpgradeReport {
    pub database_path: PathBuf,
    pub backup_path: PathBuf,
    pub from_version: i64,
    pub to_version: i64,
    pub preserved: DatabaseSchemaUpgradeCounts,
    pub catalog_state: String,
    pub published_generation: String,
}

/// Inspect the configured SQLite catalog without changing it. A supported
/// one-way migration is presented to the operator before the normal workspace
/// is created; unsupported versions continue through the existing Setup/error
/// path without being modified.
pub fn pending_database_schema_upgrade(
    config: &Config,
) -> Result<Option<DatabaseSchemaUpgradePlan>, String> {
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().is_file() {
        return Ok(None);
    }
    let (connection, current) = open_database_read_only(database_access.path())?;
    if current == SCHEMA_VERSION || current == 0 {
        return Ok(None);
    }
    if current != LEGACY_SCHEMA_VERSION {
        return Err(incompatible_schema(current));
    }
    let preserved = schema_upgrade_counts(&connection)?;
    let database_size_bytes = fs::metadata(database_access.path())
        .map_err(|error| {
            format!(
                "Unable to inspect SPLINED database {}: {error}",
                database_access.path().display()
            )
        })?
        .len();
    let backup_directory = config.storage().map(|storage| storage.path("schema_upgrades")).unwrap_or_else(|| db_path
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .join("schema-upgrade-backups"));
    Ok(Some(DatabaseSchemaUpgradePlan {
        database_path: db_path,
        backup_directory,
        from_version: current,
        to_version: SCHEMA_VERSION,
        database_size_bytes,
        preserved,
    }))
}

/// Create a verified pre-upgrade snapshot, acquire an exclusive SQLite write
/// transaction, apply the additive schema, validate preserved records, and
/// publish the legacy catalog marker. This function touches only the configured
/// SQLite file; it has no PostgreSQL connection or coordination side effect.
pub fn upgrade_database_schema(config: &Config) -> Result<DatabaseSchemaUpgradeReport, String> {
    let configured_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &configured_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().is_file() {
        return Err(format!(
            "The configured SPLINED database does not exist: {}",
            configured_path.display()
        ));
    }
    let mut connection = Connection::open(database_access.path()).map_err(|error| {
        format!(
            "Unable to open SPLINED database {} for schema upgrade: {error}",
            database_access.path().display()
        )
    })?;
    connection
        .busy_timeout(Duration::from_secs(30))
        .map_err(db_error("configure schema-upgrade timeout"))?;
    let from_version: i64 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(db_error("read pre-upgrade SQLite schema version"))?;
    if from_version == SCHEMA_VERSION {
        return Err(format!(
            "SPLINED database schema v{SCHEMA_VERSION} is already current; no conversion was performed."
        ));
    }
    if from_version != LEGACY_SCHEMA_VERSION {
        return Err(incompatible_schema(from_version));
    }
    let preserved = schema_upgrade_counts(&connection)?;
    let backup_directory = config.storage().map(|storage| storage.path("schema_upgrades")).unwrap_or_else(|| configured_path
        .parent()
        .unwrap_or_else(|| Path::new("."))
        .join("schema-upgrade-backups"));
    fs::create_dir_all(&backup_directory).map_err(|error| {
        format!(
            "Unable to create schema-upgrade backup directory {}: {error}",
            backup_directory.display()
        )
    })?;
    let timestamp = unix_now().max(0.0).round() as u64;
    let backup_path = backup_directory.join(format!(
        "splined-v{from_version}-before-v{}-{timestamp}-{}.sqlite",
        SCHEMA_VERSION,
        std::process::id()
    ));
    create_schema_upgrade_backup(&connection, &backup_path, from_version, preserved)?;

    connection
        .pragma_update(None, "foreign_keys", "ON")
        .map_err(db_error("enable schema-upgrade foreign keys"))?;
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Exclusive)
        .map_err(db_error("lock SQLite for schema upgrade"))?;
    let locked_version: i64 = transaction
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(db_error("verify locked SQLite schema version"))?;
    if locked_version != from_version {
        return Err(format!(
            "SPLINED database schema changed from v{from_version} to v{locked_version} before conversion; the verified backup was kept and the database was not modified."
        ));
    }
    transaction
        .execute_batch(SCHEMA)
        .map_err(db_error("apply additive SQLite schema upgrade"))?;
    initialize_catalog_coordinator(&transaction)?;
    transaction
        .pragma_update(None, "user_version", SCHEMA_VERSION)
        .map_err(db_error("advance SQLite schema version"))?;
    let after = schema_upgrade_counts(&transaction)?;
    if after != preserved {
        return Err(format!(
            "SQLite schema validation found changed catalog records (before={preserved:?}, after={after:?}); the conversion was rolled back and the verified backup was kept."
        ));
    }
    transaction
        .commit()
        .map_err(db_error("commit SQLite schema upgrade"))?;

    let quick_check: String = connection
        .query_row("PRAGMA quick_check", [], |row| row.get(0))
        .map_err(db_error("validate upgraded SQLite database"))?;
    if !quick_check.eq_ignore_ascii_case("ok") {
        return Err(format!(
            "The upgraded SQLite database failed quick_check: {quick_check}. Restore {} before using an older build.",
            backup_path.display()
        ));
    }
    let to_version: i64 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(db_error("verify upgraded SQLite schema version"))?;
    if to_version != SCHEMA_VERSION {
        return Err(format!(
            "SQLite conversion finished at schema v{to_version}, expected v{SCHEMA_VERSION}."
        ));
    }
    let (catalog_state, published_generation) = connection
        .query_row(
            "SELECT catalog_state,active_generation_id FROM catalog_index_state WHERE singleton=1",
            [],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
        .map_err(db_error("validate Catalog Index Coordinator migration"))?;
    if preserved.albums > 0
        && (catalog_state != "ready" || published_generation != "legacy-pre-coordinator")
    {
        return Err(format!(
            "The catalog records were preserved, but coordinator publication validation failed (state={catalog_state}, generation={published_generation}). The pre-upgrade backup is {}.",
            backup_path.display()
        ));
    }
    Ok(DatabaseSchemaUpgradeReport {
        database_path: configured_path,
        backup_path,
        from_version,
        to_version,
        preserved,
        catalog_state,
        published_generation,
    })
}

fn schema_upgrade_counts(connection: &Connection) -> Result<DatabaseSchemaUpgradeCounts, String> {
    let count = |table: &str| {
        connection
            .query_row(&format!("SELECT count(*) FROM \"{table}\""), [], |row| {
                row.get::<_, i64>(0)
            })
            .map_err(db_error("count records for schema upgrade"))
    };
    Ok(DatabaseSchemaUpgradeCounts {
        artists: count("artists")?,
        albums: count("albums")?,
        tracks: count("tracks")?,
        history: count("cache_history")?,
    })
}

fn create_schema_upgrade_backup(
    source: &Connection,
    backup_path: &Path,
    expected_version: i64,
    expected_counts: DatabaseSchemaUpgradeCounts,
) -> Result<(), String> {
    let result = (|| {
        source
            .backup(MAIN_DB, backup_path, None::<fn(rusqlite::backup::Progress)>)
            .map_err(|error| format!("Unable to create pre-upgrade SQLite backup: {error}"))?;
        let destination =
            Connection::open_with_flags(backup_path, OpenFlags::SQLITE_OPEN_READ_ONLY).map_err(
                |error| {
                    format!(
                        "Unable to reopen pre-upgrade SQLite backup {}: {error}",
                        backup_path.display()
                    )
                },
            )?;
        let quick_check: String = destination
            .query_row("PRAGMA quick_check", [], |row| row.get(0))
            .map_err(db_error("validate pre-upgrade SQLite backup"))?;
        if !quick_check.eq_ignore_ascii_case("ok") {
            return Err(format!(
                "Pre-upgrade SQLite backup failed quick_check: {quick_check}"
            ));
        }
        let version: i64 = destination
            .pragma_query_value(None, "user_version", |row| row.get(0))
            .map_err(db_error("verify pre-upgrade SQLite backup version"))?;
        if version != expected_version {
            return Err(format!(
                "Pre-upgrade backup schema is v{version}, expected v{expected_version}."
            ));
        }
        let backup_counts = schema_upgrade_counts(&destination)?;
        if backup_counts != expected_counts {
            return Err(format!(
                "Pre-upgrade backup record counts differ (source={expected_counts:?}, backup={backup_counts:?})."
            ));
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(backup_path);
    }
    result
}

/// Empty only the accepted Windows application tables while retaining the
/// SQLite schema, indexes, and user_version. New or reserved tables are never
/// discovered and cleared implicitly; a future foreign-key dependency fails
/// this transaction for review instead of broadening the destructive scope.
pub fn reset_media_database(config: &Config) -> Result<DatabaseResetResult, String> {
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    let mut connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let removed_artists = connection
        .query_row("SELECT count(*) FROM artists", [], |row| row.get(0))
        .map_err(db_error("count Artists before database reset"))?;
    let removed_albums = connection
        .query_row("SELECT count(*) FROM albums", [], |row| row.get(0))
        .map_err(db_error("count Albums before database reset"))?;
    let removed_tracks = connection
        .query_row("SELECT count(*) FROM tracks", [], |row| row.get(0))
        .map_err(db_error("count tracks before database reset"))?;
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error("start database reset transaction"))?;
    for table in [
        "catalog_generation_albums",
        "catalog_index_events",
        "catalog_change_manifest",
        "catalog_index_state",
        "catalog_generations",
        "comp_track_report_swap_state",
        "comp_track_write_outbox",
        "comp_track_write_state",
        "album_artwork_write_outbox",
        "album_artwork_write_state",
        "artist_art_profiles",
        "recording_release_candidates",
        "recording_release_lookups",
        "compilation_track_artwork",
        "compilation_album_progress",
        "album_refresh_review_queue",
        "tracks",
        "albums",
        "artists",
        "cache_entries",
        "cache_history",
        "db_maintenance_state",
        "picker_inventory",
        "retired_album_paths",
    ] {
        transaction
            .execute(&format!("DELETE FROM \"{table}\""), [])
            .map_err(db_error("clear accepted database table"))?;
    }
    transaction
        .execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('cache_history')",
            [],
        )
        .map_err(db_error("reset accepted SQLite sequences"))?;
    transaction
        .execute(
            "INSERT INTO catalog_index_state(singleton,catalog_state,updated_at) VALUES(1,'initializing',strftime('%Y-%m-%dT%H:%M:%fZ','now'))",
            [],
        )
        .map_err(db_error("restore Catalog Index Coordinator state"))?;
    transaction
        .commit()
        .map_err(db_error("commit database reset transaction"))?;
    connection
        .execute_batch("PRAGMA optimize;")
        .map_err(db_error("optimize reset database"))?;
    Ok(DatabaseResetResult {
        database_path: db_path,
        removed_artists,
        removed_albums,
        removed_tracks,
    })
}

struct DatabasePathAccess {
    sqlite_path: PathBuf,
    _shared_lock: Option<fs::File>,
    #[cfg(windows)]
    _temporary_mapping: Option<TemporaryDriveMapping>,
}

// Keep both the network mapping and the shared client lock alive until the
// SQLite connection has actually closed. Some runtime cache methods return a
// connection to their caller rather than doing all work in one stack frame.
struct RuntimeConnection {
    connection: Connection,
    _database_access: DatabasePathAccess,
}

impl Deref for RuntimeConnection {
    type Target = Connection;

    fn deref(&self) -> &Self::Target {
        &self.connection
    }
}

impl DerefMut for RuntimeConnection {
    fn deref_mut(&mut self) -> &mut Self::Target {
        &mut self.connection
    }
}

impl DatabasePathAccess {
    fn new(path: &Path, shared: bool, client_lock: bool) -> Result<Self, String> {
        let shared_lock = (shared && client_lock)
            .then(|| claim_shared_database(path))
            .transpose()?;
        #[cfg(windows)]
        if shared {
            // Preserve the active network provider (including NFS) by
            // discovering any current drive connection for this UNC prefix.
            // The configured path remains independent of its drive letter.
            if let Some(sqlite_path) = existing_mapped_path(path) {
                return Ok(Self {
                    sqlite_path,
                    _shared_lock: shared_lock,
                    _temporary_mapping: None,
                });
            }
            if let Some((remote_root, relative_path)) = split_unc_path(path) {
                let mapping = TemporaryDriveMapping::connect(&remote_root)?;
                return Ok(Self {
                    sqlite_path: PathBuf::from(format!(
                        "{}\\{}",
                        mapping.local_name, relative_path
                    )),
                    _shared_lock: shared_lock,
                    _temporary_mapping: Some(mapping),
                });
            }
        }

        Ok(Self {
            sqlite_path: path.to_path_buf(),
            _shared_lock: shared_lock,
            #[cfg(windows)]
            _temporary_mapping: None,
        })
    }

    fn path(&self) -> &Path {
        &self.sqlite_path
    }
}

#[cfg(windows)]
struct TemporaryDriveMapping {
    local_name: String,
}

#[cfg(windows)]
impl TemporaryDriveMapping {
    fn connect(remote_root: &str) -> Result<Self, String> {
        let mut remote = wide_null(remote_root);
        for letter in (b'D'..=b'Z').rev() {
            let local_name = format!("{}:", char::from(letter));
            if Path::new(&format!("{local_name}\\")).exists() {
                continue;
            }
            let mut local = wide_null(&local_name);
            let resource = NETRESOURCEW {
                dwType: RESOURCETYPE_DISK,
                lpLocalName: local.as_mut_ptr(),
                lpRemoteName: remote.as_mut_ptr(),
                ..Default::default()
            };
            // SAFETY: NETRESOURCEW points to live, NUL-terminated UTF-16
            // buffers for the duration of this call. Null credentials reuse
            // the caller's existing Windows SMB/Tailscale session.
            let result = unsafe {
                WNetAddConnection2W(
                    &resource,
                    std::ptr::null(),
                    std::ptr::null(),
                    CONNECT_TEMPORARY,
                )
            };
            if result == ERROR_SUCCESS {
                return Ok(Self { local_name });
            }
            if result != ERROR_ALREADY_ASSIGNED && result != ERROR_DEVICE_ALREADY_REMEMBERED {
                return Err(format!(
                    "Unable to create temporary SQLite drive adapter for {remote_root}: {} (Windows error {result}).",
                    std::io::Error::from_raw_os_error(result as i32)
                ));
            }
        }
        Err(format!(
            "Unable to create temporary SQLite drive adapter for {remote_root}: no drive letter is available."
        ))
    }
}

#[cfg(windows)]
impl Drop for TemporaryDriveMapping {
    fn drop(&mut self) {
        let local = wide_null(&self.local_name);
        // SAFETY: `local` is a live, NUL-terminated UTF-16 buffer. SQLite
        // connections are declared after the mapping guard and have already
        // been dropped before this guard is released.
        let _ = unsafe { WNetCancelConnection2W(local.as_ptr(), 0, 0) };
    }
}

#[cfg(windows)]
fn wide_null(value: &str) -> Vec<u16> {
    value.encode_utf16().chain(std::iter::once(0)).collect()
}

#[cfg(windows)]
fn existing_mapped_path(path: &Path) -> Option<PathBuf> {
    let unc_path = normalized_network_unc(path)?;
    for letter in (b'D'..=b'Z').rev() {
        let local_name = format!("{}:", char::from(letter));
        let local = wide_null(&local_name);
        let mut remote = vec![0_u16; 32_768];
        let mut remote_len = u32::try_from(remote.len()).ok()?;
        // SAFETY: all pointers reference live UTF-16 buffers and
        // `remote_len` describes the writable destination capacity.
        let result =
            unsafe { WNetGetConnectionW(local.as_ptr(), remote.as_mut_ptr(), &mut remote_len) };
        if result != ERROR_SUCCESS {
            continue;
        }
        let end = remote
            .iter()
            .position(|value| *value == 0)
            .unwrap_or(remote.len());
        let remote_name = String::from_utf16_lossy(&remote[..end]);
        if let Some(mapped) = translate_unc_to_drive(&unc_path, &local_name, &remote_name) {
            return Some(PathBuf::from(mapped));
        }
    }
    None
}

#[cfg(windows)]
fn translate_unc_to_drive(unc_path: &str, local_name: &str, remote_name: &str) -> Option<String> {
    let unc = unc_path.replace('/', "\\");
    let remote = remote_name.replace('/', "\\");
    let remote = remote.trim_end_matches('\\');
    let unc_folded = unc.to_lowercase();
    let remote_folded = remote.to_lowercase();
    let boundary = format!("{remote_folded}\\");
    let relative = if unc_folded == remote_folded {
        ""
    } else if unc_folded.starts_with(&boundary) {
        &unc[remote.len() + 1..]
    } else {
        return None;
    };
    if relative.is_empty() {
        Some(format!("{local_name}\\"))
    } else {
        Some(format!("{local_name}\\{relative}"))
    }
}

#[cfg(windows)]
fn split_unc_path(path: &Path) -> Option<(String, String)> {
    let normalized = normalized_network_unc(path)?;
    let remainder = normalized.strip_prefix("\\\\")?;
    let mut parts = remainder.split('\\').filter(|part| !part.is_empty());
    let server = parts.next()?;
    let share = parts.next()?;
    let relative = parts.collect::<Vec<_>>().join("\\");
    if relative.is_empty() {
        return None;
    }
    Some((format!("\\\\{server}\\{share}"), relative))
}

#[cfg(windows)]
fn normalized_network_unc(path: &Path) -> Option<String> {
    let normalized = path.to_string_lossy().replace('/', "\\");
    if let Some(relative) = normalized.strip_prefix("\\\\?\\UNC\\") {
        return Some(format!("\\\\{relative}"));
    }
    if normalized.starts_with("\\\\?\\") || normalized.starts_with("\\\\.\\") {
        return None;
    }
    normalized.starts_with("\\\\").then_some(normalized)
}

pub fn media_snapshot(config: &Config, refresh: bool) -> Result<MediaSnapshot, String> {
    media_snapshot_inner(config, refresh, false, false, None)
}

#[derive(Debug)]
pub(crate) enum CatalogPublicationError {
    Busy,
    Unavailable(String),
}

impl From<rusqlite::Error> for CatalogPublicationError {
    fn from(error: rusqlite::Error) -> Self {
        match error.sqlite_error_code() {
            Some(ErrorCode::DatabaseBusy | ErrorCode::DatabaseLocked) => Self::Busy,
            _ => Self::Unavailable(error.to_string()),
        }
    }
}

type CatalogGeneration = (String, String);

fn publication_generation(connection: &Connection) -> rusqlite::Result<Option<CatalogGeneration>> {
    connection
        .query_row(
            "SELECT active_generation_id, maintenance_generation_id
             FROM catalog_index_state WHERE singleton=1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .optional()
}

fn publication_data_version(connection: &Connection) -> rusqlite::Result<i64> {
    connection.pragma_query_value(None, "data_version", |row| row.get(0))
}

pub(crate) struct CatalogSnapshotSource {
    connection: Connection,
    // Keep the UNC adapter and SQLite's open database handle on the same
    // file for both comparisons. The Windows VFS denies delete-sharing on
    // that handle, so replacement cannot redirect this connection.
    _access: DatabasePathAccess,
    client_lock_path: Option<PathBuf>,
    behavior: TransactionBehavior,
    version: i64,
    generation: Option<CatalogGeneration>,
}

pub(crate) struct CatalogPublicationGuard<'a> {
    _transaction: Transaction<'a>,
    _client_lock: Option<fs::File>,
}

impl CatalogSnapshotSource {
    pub(crate) fn read(config: &Config) -> Result<(Self, MediaSnapshot), CatalogPublicationError> {
        use CatalogPublicationError::Unavailable;

        let db_path = database_path(&config.scan.cache_dir);
        let shared = config.scan.sqlite_shared;
        let mut access = DatabasePathAccess::new(&db_path, shared, config.scan.windows_client_lock)
            .map_err(Unavailable)?;
        let flags = if shared {
            OpenFlags::SQLITE_OPEN_READ_ONLY
        } else {
            OpenFlags::SQLITE_OPEN_READ_WRITE
        };
        let mut connection =
            Connection::open_with_flags(access.path(), flags).map_err(|error| {
                if !shared
                    && matches!(
                        error.sqlite_error_code(),
                        Some(ErrorCode::CannotOpen | ErrorCode::ReadOnly)
                    )
                {
                    Unavailable(
                        "A writable SQLite connection is required to guard WAL publication.".into(),
                    )
                } else {
                    error.into()
                }
            })?;
        connection.busy_timeout(Duration::ZERO)?;
        if !shared {
            if connection.is_readonly(MAIN_DB)? {
                return Err(Unavailable(
                    "A read-only WAL connection cannot guard catalog publication.".into(),
                ));
            }
            // This connection reserves a transaction but never writes. Leave
            // WAL checkpointing to connections that already own that work.
            connection.set_db_config(
                rusqlite::config::DbConfig::SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE,
                true,
            )?;
        }
        attach_sql_trace(&mut connection, access.path()).map_err(Unavailable)?;
        database_audit::attach(&mut connection);
        let version = publication_data_version(&connection)?;
        let transaction = connection.unchecked_transaction()?;
        let schema: i64 = transaction.pragma_query_value(None, "user_version", |row| row.get(0))?;
        if schema != SCHEMA_VERSION {
            return Err(Unavailable(incompatible_schema(schema)));
        }
        let journal: String =
            transaction.pragma_query_value(None, "journal_mode", |row| row.get(0))?;
        if journal != if shared { "delete" } else { "wal" } {
            return Err(Unavailable(format!(
                "Unexpected SQLite journal mode for publication: {journal}."
            )));
        }
        let signature = read_signature(&transaction).map_err(Unavailable)?;
        let check_separator =
            crate::artist_separator::ArtistSeparator::warning(&config.scan.artist_separator_regex)
                .is_none();
        validate_signature_fields(config, signature.as_ref(), check_separator)
            .map_err(Unavailable)?;
        let Some(canonical_root) = signature
            .as_ref()
            .and_then(|value| value["library_root"].as_str())
        else {
            return Err(Unavailable(
                "No established SQLite catalog is available for publication.".into(),
            ));
        };
        let library_root = config.library.music_library.trim();
        let mapper = PathMapper::new(canonical_root, library_root).map_err(Unavailable)?;
        let generation = publication_generation(&transaction)?;
        let snapshot =
            load_pinned_snapshot(&transaction, &db_path, &mapper).map_err(Unavailable)?;
        transaction.rollback()?;
        if snapshot.albums.is_empty() {
            return Err(Unavailable(
                "No established SQLite catalog is available for publication.".into(),
            ));
        }
        let client_lock_path = access._shared_lock.take().map(|_| db_path);
        Ok((
            Self {
                connection,
                _access: access,
                client_lock_path,
                behavior: if shared {
                    TransactionBehavior::Deferred
                } else {
                    TransactionBehavior::Immediate
                },
                version,
                generation,
            },
            snapshot,
        ))
    }

    pub(crate) fn guard(
        &self,
    ) -> Result<Option<CatalogPublicationGuard<'_>>, CatalogPublicationError> {
        let client_lock = self
            .client_lock_path
            .as_deref()
            .map(claim_shared_database)
            .transpose()
            .map_err(|_| CatalogPublicationError::Busy)?;
        let transaction = Transaction::new_unchecked(&self.connection, self.behavior)?;
        // In DELETE this SELECT pins a new read transaction and prevents a
        // writer from committing. In WAL verify that BEGIN IMMEDIATE really
        // reserved the writer; a read-only connection can accept the SQL.
        let generation = publication_generation(&transaction)?;
        let expected = if matches!(self.behavior, TransactionBehavior::Immediate) {
            TransactionState::Write
        } else {
            TransactionState::Read
        };
        if transaction.transaction_state(Some(MAIN_DB))? != expected {
            return Err(CatalogPublicationError::Unavailable(
                "SQLite did not establish the required catalog publication guard.".into(),
            ));
        }
        if generation != self.generation || publication_data_version(&transaction)? != self.version
        {
            return Ok(None);
        }
        Ok(Some(CatalogPublicationGuard {
            _transaction: transaction,
            _client_lock: client_lock,
        }))
    }
}

/// Load the configured catalog while completing first-run Setup. Setup is an
/// explicit publication boundary: when a shared database has no usable
/// inventory yet, this client may create its first index using shared SQLite
/// settings. Normal startup still requires Refresh DB for that operation and
/// therefore remains read-only for an established shared configuration.
pub fn media_snapshot_for_setup(config: &Config) -> Result<MediaSnapshot, String> {
    media_snapshot_inner(config, false, false, true, None)
}

pub fn media_snapshot_for_setup_with_progress(
    config: &Config,
    progress: &mut dyn FnMut(CatalogIndexStatus) -> bool,
) -> Result<MediaSnapshot, String> {
    media_snapshot_inner(config, false, false, true, Some(progress))
}

pub fn media_snapshot_incremental(config: &Config) -> Result<MediaSnapshot, String> {
    media_snapshot_inner(config, true, true, false, None)
}

pub fn media_snapshot_with_progress(
    config: &Config,
    full_refresh: bool,
    progress: &mut dyn FnMut(CatalogIndexStatus) -> bool,
) -> Result<MediaSnapshot, String> {
    media_snapshot_inner(config, true, !full_refresh, false, Some(progress))
}

fn media_snapshot_inner(
    config: &Config,
    refresh: bool,
    incremental: bool,
    publish_missing_shared_inventory: bool,
    progress: Option<&mut dyn FnMut(CatalogIndexStatus) -> bool>,
) -> Result<MediaSnapshot, String> {
    let separator_warning =
        crate::artist_separator::ArtistSeparator::warning(&config.scan.artist_separator_regex);
    if refresh && let Some(warning) = separator_warning {
        return Err(warning.to_string());
    }
    let local_root = config.library.music_library.trim();
    if local_root.is_empty() {
        return Err(
            "[library].music_library must be configured before loading Select Media.".to_string(),
        );
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;

    // A normal Select Media startup is a projection of an already-published
    // index. Keep that path strictly read-only: in particular, do not request
    // a journal-mode transition or reapply the schema over an SMB share. This
    // also lets simultaneous GUI warm-load requests coexist as readers. Only
    // an explicit refresh (or a missing/uninitialized index) enters the
    // writable initialization path below.
    if !refresh && database_access.path().exists() {
        let (connection, current) = open_database_read_only(database_access.path())?;
        if current == SCHEMA_VERSION {
            let saved_signature = read_signature(&connection)?;
            validate_signature_fields(
                config,
                saved_signature.as_ref(),
                separator_warning.is_none(),
            )?;
            let usable = saved_signature.is_some()
                && connection
                    .query_row("SELECT count(*) FROM albums", [], |row| {
                        row.get::<_, i64>(0)
                    })
                    .unwrap_or(0)
                    > 0;
            if usable {
                let canonical_root = saved_signature
                    .as_ref()
                    .and_then(|value| value.get("library_root"))
                    .and_then(Value::as_str)
                    .unwrap_or(local_root);
                let mapper = PathMapper::new(canonical_root, local_root)?;
                return load_snapshot(&connection, &db_path, &mapper);
            }
        } else if current == LEGACY_SCHEMA_VERSION {
            return Err(schema_upgrade_required(current));
        } else if current != 0 {
            return Err(incompatible_schema(current));
        }
    }

    if let Some(warning) = separator_warning {
        return Err(warning.to_string());
    }
    if config.scan.sqlite_shared && !refresh && !publish_missing_shared_inventory {
        return Err(
            "The shared SPLINED database has no usable inventory. Use Refresh DB to build it from this client's library view."
                .to_string(),
        );
    }

    let mut connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let saved_signature = read_signature(&connection)?;
    let canonical_root = saved_signature
        .as_ref()
        .and_then(|value| value.get("library_root"))
        .and_then(Value::as_str)
        .unwrap_or(local_root)
        .to_string();
    validate_signature(config, saved_signature.as_ref())?;
    let mapper = PathMapper::new(canonical_root, local_root)?;

    // The first Windows publisher defines the shared folder policy and
    // canonical path namespace. Later clients map their local library root
    // onto that namespace and must preserve the published policy.
    let mut shared_refresh_config = config.clone();
    if config.scan.sqlite_shared
        && let Some(signature) = saved_signature.as_ref()
    {
        shared_refresh_config.library.ignored_subs = signature
            .get("ignored_subs")
            .and_then(Value::as_array)
            .ok_or_else(|| {
                "The shared inventory is missing its ignored-folder policy.".to_string()
            })?
            .iter()
            .map(|value| value.as_str().map(str::to_string))
            .collect::<Option<Vec<_>>>()
            .ok_or_else(|| {
                "The shared inventory has an invalid ignored-folder policy.".to_string()
            })?;
        shared_refresh_config.output.file_name = signature
            .get("cover_name")
            .and_then(Value::as_str)
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| "The shared inventory is missing its cover-name policy.".to_string())?
            .to_string();
    }

    let usable = saved_signature.is_some()
        && connection
            .query_row("SELECT count(*) FROM albums", [], |row| {
                row.get::<_, i64>(0)
            })
            .unwrap_or(0)
            > 0;
    if refresh || !usable {
        rebuild_index(
            &mut connection,
            &shared_refresh_config,
            &mapper,
            if incremental {
                "incremental-refresh"
            } else if refresh {
                "refresh"
            } else {
                "initial-build"
            },
            progress,
        )?;
    }
    load_snapshot(&connection, &db_path, &mapper)
}

pub fn record_album_outcome(
    config: &Config,
    local_album_path: &Path,
    outcome: &str,
    selected_source: Option<&str>,
) -> Result<(), String> {
    record_album_outcome_inner(
        config,
        local_album_path,
        None,
        None,
        outcome,
        selected_source,
        OutcomeMaterial::Inspect,
    )
    .map(|_| ())
}

pub fn record_album_outcome_from_runtime(
    config: &Config,
    local_album_path: &Path,
    indexed_album_path: Option<&Path>,
    indexed_album_key: Option<&str>,
    outcome: &str,
    selected_source: Option<&str>,
    material: Option<&RuntimeArtworkMaterial>,
) -> Result<AlbumOutcomeTiming, String> {
    record_album_outcome_inner(
        config,
        local_album_path,
        indexed_album_path,
        indexed_album_key,
        outcome,
        selected_source,
        OutcomeMaterial::Runtime(material),
    )
}

/// Remove the durable Album bypass without changing artwork or any other
/// Album authority. This is the native equivalent of Python's interactive
/// `bp` removal path.
pub fn clear_album_bypass_from_runtime(
    config: &Config,
    local_album_path: &Path,
    indexed_album_path: Option<&Path>,
    indexed_album_key: Option<&str>,
) -> Result<bool, String> {
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().exists() {
        return Err(format!(
            "SPLINED database is missing: {}",
            db_path.display()
        ));
    }
    let mut connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let Some(signature) = read_signature(&connection)? else {
        return Err("SPLINED database has no published media inventory.".to_string());
    };
    validate_signature(config, Some(&signature))?;
    let canonical_root = signature
        .get("library_root")
        .and_then(Value::as_str)
        .ok_or_else(|| "SPLINED database signature has no canonical library_root.".to_string())?;
    let mapper = PathMapper::new(canonical_root, &config.library.music_library)?;
    let canonical_album = mapper.to_canonical(
        &indexed_album_path
            .unwrap_or(local_album_path)
            .to_string_lossy(),
    )?;
    let transaction = connection
        .transaction()
        .map_err(db_error("begin Album bypass-removal transaction"))?;
    let (album_key, artist_key) =
        resolve_outcome_identity(&transaction, indexed_album_key, &canonical_album)?;
    let bypassed = transaction
        .query_row(
            "SELECT status='bypassed' OR bypassed<>0 FROM albums WHERE album_key=? COLLATE NOCASE",
            [&album_key],
            |row| row.get::<_, bool>(0),
        )
        .map_err(db_error("read Album bypass authority"))?;
    if !bypassed {
        return Ok(false);
    }
    let now = sqlite_now(&transaction)?;
    transaction
        .execute(
            "UPDATE albums SET status='unprocessed', bypassed=0, processed_at=NULL, \
             timeout_until=NULL, updated_at=?, last_seen_at=? \
             WHERE album_key=? COLLATE NOCASE",
            params![now, now, album_key],
        )
        .map_err(db_error("remove Album bypass authority"))?;
    refresh_album_artist_aggregate(&transaction, &artist_key)?;
    transaction
        .execute(
            "INSERT INTO cache_history(cache_key, cache_type, album_key, action, payload_json, splined_version, event_at) \
             VALUES(?, 'windows-runtime', ?, 'bypass-removed', '{}', ?, ?)",
            params![canonical_album, album_key, env!("CARGO_PKG_VERSION"), now],
        )
        .map_err(db_error("write Album bypass-removal audit"))?;
    transaction
        .commit()
        .map_err(db_error("commit Album bypass-removal transaction"))?;
    Ok(true)
}

/// Persist only the selected Album's artwork path and artwork inventory after
/// a newer opposing-client write. Processing status, bypass authority,
/// completion history, timeout, selected source, tracks, and ownership are not
/// changed. COMP/fallback Albums are deliberately ignored because their
/// artwork authority remains track-scoped.
pub fn persist_opposing_album_artwork(
    config: &Config,
    album_key: &str,
    local_album_path: &Path,
    material: Option<&RuntimeArtworkMaterial>,
) -> Result<bool, String> {
    if album_key.trim().is_empty() {
        return Err("Opposing Album artwork refresh requires an Album key.".to_string());
    }
    let (mut connection, mapper) = runtime_connection_and_mapper(config)?;
    let canonical_album = mapper.to_canonical(&local_album_path.to_string_lossy())?;
    let Some((stored_path, album_mbid, prior_cover, prior_update)) = connection
        .query_row(
            "SELECT path, COALESCE(musicbrainz_albumid,''), cover_path, updated_at \
             FROM albums WHERE album_key=? COLLATE NOCASE",
            [album_key],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?,
                      row.get::<_, Option<String>>(2)?, row.get::<_, Option<String>>(3)?)),
        )
        .optional()
        .map_err(db_error("read opposing Album artwork identity"))?
    else {
        return Ok(false);
    };
    if !stored_path.eq_ignore_ascii_case(&canonical_album) {
        return Err(format!(
            "Opposing Album artwork path does not match indexed Album identity: {canonical_album}"
        ));
    }
    if album_mbid.trim().is_empty() {
        return Ok(false);
    }

    let album = inventory_album_directories(local_album_path, &[])?
        .albums
        .into_iter()
        .find(|album| album.path == local_album_path)
        .ok_or_else(|| {
            format!(
                "Unable to inventory opposing Album artwork in {}",
                local_album_path.display()
            )
        })?;
    let mut cover = inspect_cover(&album, &config.output.file_name, &mapper, false)?;
    match material {
        Some(material) => {
            if material.path.is_symlink() {
                return Err("Opposing Album artwork cannot be a symbolic link.".to_string());
            }
            let verified_album = fs::canonicalize(local_album_path)
                .map_err(|error| format!("Unable to verify opposing Album directory: {error}"))?;
            let verified_material = fs::canonicalize(&material.path)
                .map_err(|error| format!("Unable to verify opposing Album artwork: {error}"))?;
            if verified_material.parent() != Some(verified_album.as_path()) {
                return Err("Opposing Album artwork is outside the selected Album.".to_string());
            }
            let inspected = inspect_image(&verified_material)?;
            if inspected.width != material.width || inspected.height != material.height {
                return Err(
                    "Opposing Album artwork dimensions changed before persistence.".to_string(),
                );
            }
            cover.found = true;
            cover.path = mapper.to_canonical(&material.path.to_string_lossy())?;
            cover.name = verified_material
                .file_name()
                .and_then(|value| value.to_str())
                .unwrap_or_default()
                .to_string();
            cover.format = material.format.clone();
            cover.width = Some(material.width);
            cover.height = Some(material.height);
        }
        None => {
            cover.found = false;
            cover.path.clear();
            cover.name.clear();
            cover.format.clear();
            cover.width = None;
            cover.height = None;
        }
    }

    let transaction = connection
        .transaction()
        .map_err(db_error("begin opposing Album artwork transaction"))?;
    let now = sqlite_now(&transaction)?;
    let changed = transaction
        .execute(
            "UPDATE albums SET cover_found=?, cover_path=NULLIF(?,''), cover_name=NULLIF(?,''), \
             cover_format=NULLIF(?,''), cover_width=?, cover_height=?, artwork_jpeg=?, artwork_png=?, \
             artwork_webp=?, artwork_other=?, root_files=?, cover_files=?, cover_names_json=?, \
             local_art_json=?, other_filenames_json=?, webp_found=?, webp_size_mb=?, \
             webp_resolution=NULLIF(?,''), webp_conversion=?, updated_at=? \
             WHERE album_key=? COLLATE NOCASE AND lower(path)=lower(?) \
             AND COALESCE(musicbrainz_albumid,'')=? AND cover_path IS ? AND updated_at IS ?",
            params![
                i64::from(cover.found),
                cover.path,
                cover.name,
                cover.format,
                cover.width,
                cover.height,
                cover.jpeg,
                cover.png,
                cover.webp,
                cover.other,
                cover.root_files,
                cover.cover_files,
                serde_json::to_string(&cover.cover_names).unwrap_or_else(|_| "[]".to_string()),
                serde_json::to_string(&cover.local_art).unwrap_or_else(|_| "[]".to_string()),
                serde_json::to_string(&cover.other_filenames).unwrap_or_else(|_| "[]".to_string()),
                i64::from(cover.webp > 0),
                cover.webp_size_mb,
                cover.webp_resolution,
                i64::from(cover.webp_conversion),
                now,
                album_key,
                canonical_album,
                album_mbid,
                prior_cover,
                prior_update,
            ],
        )
        .map_err(db_error("persist opposing Album artwork"))?;
    transaction
        .commit()
        .map_err(db_error("commit opposing Album artwork transaction"))?;
    Ok(changed == 1)
}

fn record_album_outcome_inner(
    config: &Config,
    local_album_path: &Path,
    indexed_album_path: Option<&Path>,
    indexed_album_key: Option<&str>,
    outcome: &str,
    selected_source: Option<&str>,
    material_source: OutcomeMaterial<'_>,
) -> Result<AlbumOutcomeTiming, String> {
    let total_started = Instant::now();
    if config.mode == crate::config::Mode::Read {
        return Ok(AlbumOutcomeTiming::default());
    }
    let database_started = Instant::now();
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().exists() {
        return Err(format!(
            "SPLINED database is missing: {}",
            db_path.display()
        ));
    }
    let mut connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let Some(signature) = read_signature(&connection)? else {
        return Err("SPLINED database has no published media inventory.".to_string());
    };
    validate_signature(config, Some(&signature))?;
    let canonical_root = signature
        .get("library_root")
        .and_then(Value::as_str)
        .ok_or_else(|| "SPLINED database signature has no canonical library_root.".to_string())?;
    let mapper = PathMapper::new(canonical_root, &config.library.music_library)?;
    let canonical_album = mapper.to_canonical(
        &indexed_album_path
            .unwrap_or(local_album_path)
            .to_string_lossy(),
    )?;
    let indexed_album_mbid = if let Some(album_key) = indexed_album_key {
        connection
            .query_row(
                "SELECT COALESCE(musicbrainz_albumid,'') FROM albums WHERE album_key=? COLLATE NOCASE",
                [album_key],
                |row| row.get::<_, String>(0),
            )
            .optional()
            .map_err(db_error("read Album MBID authority"))?
    } else {
        connection
            .query_row(
                "SELECT COALESCE(musicbrainz_albumid,'') FROM albums WHERE lower(path)=lower(?)",
                [&canonical_album],
                |row| row.get::<_, String>(0),
            )
            .optional()
            .map_err(db_error("read Album MBID authority"))?
    };
    let fallback_album = indexed_album_mbid
        .as_deref()
        .unwrap_or_default()
        .trim()
        .is_empty();
    let bypassed = outcome.to_ascii_lowercase().contains("bypass");
    let database_ms = elapsed_ms(database_started);
    let filesystem_started = Instant::now();
    // A successful SPLINED operation owns any file-size/mtime changes it just
    // made. Capture the album's new inventory baseline in the same transaction
    // as the outcome so the next startup notice remains reserved for external
    // additions, removals, moves, or edits.
    let current_album = inventory_album_directories(local_album_path, &[])?
        .albums
        .into_iter()
        .find(|album| album.path == local_album_path);
    let inspected_material = match (&material_source, current_album.as_ref()) {
        (OutcomeMaterial::Inspect, Some(album)) => Some(inspect_cover(
            album,
            &config.output.file_name,
            &mapper,
            fallback_album,
        )?),
        _ => None,
    };
    let filesystem_ms = elapsed_ms(filesystem_started);
    let transaction = connection
        .transaction()
        .map_err(db_error("begin Album outcome transaction"))?;
    let identity_started = Instant::now();
    let (album_key, artist_key) =
        resolve_outcome_identity(&transaction, indexed_album_key, &canonical_album)?;
    let identity_ms = elapsed_ms(identity_started);
    let now = sqlite_now(&transaction)?;
    let timeout_until = if !bypassed && config.scan.scan_mode_timeout.0 > 0.0 {
        let eligible = unix_now() + config.scan.scan_mode_timeout.0 * 3600.0;
        Some(
            transaction
                .query_row(
                    "SELECT strftime('%Y-%m-%dT%H:%M:%SZ', ?, 'unixepoch')",
                    [eligible],
                    |row| row.get::<_, String>(0),
                )
                .map_err(db_error("calculate Album timeout"))?,
        )
    } else {
        None
    };
    let status = if bypassed {
        "bypassed"
    } else if timeout_until.is_some() {
        "timeout"
    } else {
        "processed"
    };
    let update_started = Instant::now();
    let changed = match (&material_source, inspected_material) {
        (_, Some(cover)) => transaction.execute(
            "UPDATE albums SET status=?, processed_at=?, bypassed=?, timeout_until=?, \
             selected_source=COALESCE(?, selected_source), cover_found=?, cover_path=?, \
             cover_name=?, cover_format=?, cover_width=?, cover_height=?, artwork_jpeg=?, \
             artwork_png=?, artwork_webp=?, artwork_other=?, root_files=?, cover_files=?, \
             cover_names_json=?, local_art_json=?, other_filenames_json=?, webp_found=?, \
             webp_size_mb=?, webp_resolution=?, webp_conversion=?, updated_at=?, last_seen_at=? \
             WHERE album_key=? COLLATE NOCASE",
            params![
                status,
                now,
                i64::from(bypassed),
                timeout_until,
                selected_source,
                i64::from(cover.found),
                cover.path,
                cover.name,
                cover.format,
                cover.width,
                cover.height,
                cover.jpeg,
                cover.png,
                cover.webp,
                cover.other,
                cover.root_files,
                cover.cover_files,
                serde_json::to_string(&cover.cover_names).unwrap_or_else(|_| "[]".to_string()),
                serde_json::to_string(&cover.local_art).unwrap_or_else(|_| "[]".to_string()),
                serde_json::to_string(&cover.other_filenames).unwrap_or_else(|_| "[]".to_string()),
                i64::from(cover.webp > 0),
                cover.webp_size_mb,
                cover.webp_resolution,
                i64::from(cover.webp_conversion),
                now,
                now,
                album_key
            ],
        ),
        (OutcomeMaterial::Runtime(Some(_)), None) if fallback_album => transaction.execute(
            "UPDATE albums SET status=?, processed_at=?, bypassed=?, timeout_until=?, \
             selected_source=COALESCE(?, selected_source), cover_found=0, cover_path=NULL, \
             cover_name=NULL, cover_format=NULL, cover_width=NULL, cover_height=NULL, \
             artwork_jpeg=0, artwork_png=0, artwork_webp=0, artwork_other=0, root_files=0, \
             cover_files=0, cover_names_json='[]', local_art_json='[]', webp_found=0, \
             webp_size_mb=0, webp_resolution=NULL, webp_conversion=0, updated_at=?, \
             last_seen_at=? WHERE album_key=? COLLATE NOCASE",
            params![
                status,
                now,
                i64::from(bypassed),
                timeout_until,
                selected_source,
                now,
                now,
                album_key
            ],
        ),
        (OutcomeMaterial::Runtime(Some(material)), None) => {
            let canonical_cover = canonical_runtime_path(
                &mapper,
                local_album_path,
                &canonical_album,
                &material.path,
            )?;
            let cover_name = material
                .path
                .file_name()
                .and_then(|value| value.to_str())
                .unwrap_or("");
            transaction.execute(
                "UPDATE albums SET status=?, processed_at=?, bypassed=?, timeout_until=?, \
                 selected_source=COALESCE(?, selected_source), cover_found=1, cover_path=?, \
                 cover_name=?, cover_format=?, cover_width=?, cover_height=?, updated_at=?, \
                 last_seen_at=? WHERE album_key=? COLLATE NOCASE",
                params![
                    status,
                    now,
                    i64::from(bypassed),
                    timeout_until,
                    selected_source,
                    canonical_cover,
                    cover_name,
                    material.format,
                    material.width,
                    material.height,
                    now,
                    now,
                    album_key
                ],
            )
        }
        _ => transaction.execute(
            "UPDATE albums SET status=?, processed_at=?, bypassed=?, timeout_until=?, \
             selected_source=COALESCE(?, selected_source), updated_at=?, last_seen_at=? \
             WHERE album_key=? COLLATE NOCASE",
            params![
                status,
                now,
                i64::from(bypassed),
                timeout_until,
                selected_source,
                now,
                now,
                album_key
            ],
        ),
    }
    .map_err(db_error("update Album outcome"))?;
    let update_ms = elapsed_ms(update_started);
    if changed == 0 {
        return Err(format!(
            "Album outcome has no matching shared inventory row: {canonical_album}"
        ));
    }
    if let Some(album) = current_album.as_ref() {
        refresh_owned_album_inventory_baseline(
            &transaction,
            config,
            &mapper,
            &album_key,
            album,
            fallback_album,
            outcome.eq_ignore_ascii_case("installed")
                && selected_source.is_some_and(|source| source.eq_ignore_ascii_case("embed-queue")),
            &now,
        )?;
    }
    let aggregate_started = Instant::now();
    refresh_album_artist_aggregate(&transaction, &artist_key)?;
    let aggregate_ms = elapsed_ms(aggregate_started);
    let audit_started = Instant::now();
    transaction
        .execute(
            "INSERT INTO cache_history(cache_key, cache_type, album_key, action, payload_json, splined_version, event_at) \
             VALUES(?, 'windows-runtime', ?, ?, ?, ?, ?)",
            params![canonical_album, album_key, outcome, json!({"source": selected_source}).to_string(), env!("CARGO_PKG_VERSION"), now],
        )
        .map_err(db_error("write Album audit"))?;
    if outcome.eq_ignore_ascii_case("installed") {
        let operation =
            if selected_source.is_some_and(|source| source.eq_ignore_ascii_case("embed-queue")) {
                "embed-album"
            } else {
                "write-cover"
            };
        queue_windows_album_write(
            &transaction,
            &album_key,
            indexed_album_mbid.as_deref().unwrap_or_default(),
            canonical_root,
            &canonical_album,
            operation,
            &now,
        )?;
    }
    let audit_ms = elapsed_ms(audit_started);
    let commit_started = Instant::now();
    transaction
        .commit()
        .map_err(db_error("commit Album outcome transaction"))?;
    let commit_ms = elapsed_ms(commit_started);
    Ok(AlbumOutcomeTiming {
        database_ms,
        filesystem_ms,
        identity_ms,
        update_ms,
        aggregate_ms,
        audit_ms,
        commit_ms,
        total_ms: elapsed_ms(total_started),
    })
}

fn refresh_owned_album_inventory_baseline(
    transaction: &Transaction<'_>,
    config: &Config,
    mapper: &PathMapper,
    album_key: &str,
    album: &AlbumDirectory,
    _fallback_album: bool,
    embedded: bool,
    now: &str,
) -> Result<(), String> {
    let representative = album.audio_files.first().ok_or_else(|| {
        format!(
            "Completed Album has no representative track: {}",
            album.path.display()
        )
    })?;
    let canonical_representative = mapper.to_canonical(&representative.to_string_lossy())?;
    let metadata = fs::metadata(representative).map_err(|error| {
        format!(
            "Unable to inspect completed Album representative {}: {error}",
            representative.display()
        )
    })?;
    let representative_size = i64::try_from(metadata.len()).unwrap_or(i64::MAX);
    let representative_mtime_ns = modified_ns(&metadata);
    let inventory_fingerprint = fallback_album_inventory_fingerprint(album, mapper)?;
    let published_signature = read_signature(transaction)?;
    let published_cover_name = published_signature
        .as_ref()
        .and_then(|value| value.get("cover_name"))
        .and_then(Value::as_str)
        .unwrap_or(&config.output.file_name);
    let published_artist_separator = published_signature
        .as_ref()
        .and_then(|value| value.get("artist_separator_regex"))
        .and_then(Value::as_str)
        .unwrap_or(&config.scan.artist_separator_regex);
    let artwork_inventory_signature =
        album_artwork_inventory_signature(&album.path, published_cover_name)?;
    let coordinator_signature = short_hash(&format!(
        "{}\0{}\0{}\0{}\0{}",
        inventory_fingerprint,
        artwork_inventory_signature,
        casefold(published_cover_name),
        published_artist_separator,
        TRACK_CREDIT_INDEX_VERSION
    ));
    transaction
        .execute(
            "UPDATE albums SET representative_file=?, representative_size=?, \
             representative_mtime_ns=?, track_count=?, inventory_fingerprint=?, \
             updated_at=?, last_seen_at=? WHERE album_key=? COLLATE NOCASE",
            params![
                canonical_representative,
                representative_size,
                representative_mtime_ns,
                album.audio_files.len() as i64,
                inventory_fingerprint,
                now,
                now,
                album_key,
            ],
        )
        .map_err(db_error("refresh SPLINED-owned Album inventory baseline"))?;

    let canonical_album = mapper.to_canonical(&album.path.to_string_lossy())?;
    let (total_size, newest_mtime_ns) = album.audio_files.iter().try_fold(
        (0_i64, 0_i64),
        |(total, newest), track| -> Result<(i64, i64), String> {
            let metadata = fs::metadata(track).map_err(|error| {
                format!(
                    "Unable to inspect completed Album track {}: {error}",
                    track.display()
                )
            })?;
            Ok((
                total.saturating_add(i64::try_from(metadata.len()).unwrap_or(i64::MAX)),
                newest.max(modified_ns(&metadata)),
            ))
        },
    )?;
    transaction
        .execute(
            "UPDATE catalog_change_manifest SET inventory_signature=?1,artwork_signature=?2,
                 track_count=?3,total_size=?4,newest_mtime_ns=?5,updated_at=?6
             WHERE lower(album_path)=lower(?7) OR lower(album_key)=lower(?8)",
            params![
                coordinator_signature,
                artwork_inventory_signature,
                album.audio_files.len() as i64,
                total_size,
                newest_mtime_ns,
                now,
                canonical_album,
                album_key,
            ],
        )
        .map_err(db_error("advance published catalog manifest baseline"))?;

    for track in &album.audio_files {
        let canonical_track = mapper.to_canonical(&track.to_string_lossy())?;
        let metadata = fs::metadata(track).map_err(|error| {
            format!(
                "Unable to inspect completed Album track {}: {error}",
                track.display()
            )
        })?;
        let file_size = i64::try_from(metadata.len()).unwrap_or(i64::MAX);
        let file_mtime_ns = modified_ns(&metadata);
        if embedded {
            retain_embedded_original_credit(
                transaction,
                album_key,
                &canonical_track,
                track,
                file_size,
                file_mtime_ns,
                now,
            )?;
        }
        transaction
            .execute(
                "UPDATE tracks SET file_size=?, file_mtime_ns=?, updated_at=?, splined_version=? \
                 WHERE album_key=? COLLATE NOCASE AND path=? COLLATE NOCASE",
                params![
                    file_size,
                    file_mtime_ns,
                    now,
                    env!("CARGO_PKG_VERSION"),
                    album_key,
                    canonical_track,
                ],
            )
            .map_err(db_error("refresh SPLINED-owned track inventory baseline"))?;
    }
    Ok(())
}

fn retain_embedded_original_credit(
    transaction: &Transaction<'_>,
    album_key: &str,
    canonical_track: &str,
    path: &Path,
    size: i64,
    mtime: i64,
    now: &str,
) -> Result<(), String> {
    let indexed: Option<(String, String, i64, i64)> = transaction.query_row(
        "SELECT evidence.cache_key,evidence.payload_json,tracks.file_size,tracks.file_mtime_ns
         FROM tracks JOIN cache_entries evidence ON evidence.cache_key='art004:track:'||tracks.track_key
           AND evidence.album_key=tracks.album_key AND evidence.cache_type='art004-track'
         WHERE tracks.album_key=?1 COLLATE NOCASE AND tracks.path=?2 COLLATE NOCASE
           AND (tracks.file_size<>?3 OR tracks.file_mtime_ns<>?4)",
        params![album_key, canonical_track, size, mtime],
        |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
    ).optional().map_err(db_error("read embedded Track's original credit baseline"))?;
    let Some((cache_key, payload, old_size, old_mtime)) = indexed else {
        return Ok(());
    };
    let Some(mut saved) = serde_json::from_str::<OriginalArtistCredit>(&payload)
        .ok()
        .filter(|saved| saved.file_size == old_size && saved.file_mtime_ns == old_mtime)
    else {
        return Ok(());
    };
    // Resume can finish a Track written by a prior queue invocation. Compare
    // original tag evidence from that physical Track before advancing its stamp.
    let Ok(tags) = crate::scan_tags::read_catalog_track_evidence(path) else {
        return Ok(());
    };
    saved.file_size = size;
    saved.file_mtime_ns = mtime;
    if saved == OriginalArtistCredit::capture(&tags, size, mtime)
        && fs::metadata(path).is_ok_and(|current| {
            i64::try_from(current.len()).unwrap_or(i64::MAX) == size
                && modified_ns(&current) == mtime
        })
    {
        transaction
            .execute(
                "UPDATE cache_entries SET payload_json=json_set(payload_json,
                '$.file_size',?1,'$.file_mtime_ns',?2),updated_at=?3 WHERE cache_key=?4",
                params![size, mtime, now, cache_key],
            )
            .map_err(db_error("retain verified Track's original credit evidence"))?;
    }
    Ok(())
}

fn resolve_outcome_identity(
    connection: &Connection,
    indexed_album_key: Option<&str>,
    canonical_album: &str,
) -> Result<(String, String), String> {
    if let Some(key) = indexed_album_key.filter(|value| !value.trim().is_empty()) {
        let identity = connection
            .query_row(
                "SELECT album_key, artist_key FROM albums WHERE album_key=? COLLATE NOCASE",
                [key.trim()],
                |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
            )
            .optional()
            .map_err(db_error("resolve indexed Album identity"))?;
        if let Some(identity) = identity {
            return Ok(identity);
        }
    }
    connection
        .query_row(
            "SELECT album_key, artist_key FROM albums WHERE path=? COLLATE NOCASE",
            [canonical_album],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
        .optional()
        .map_err(db_error("resolve Album identity"))?
        .ok_or_else(|| {
            format!("Album outcome has no matching shared inventory row: {canonical_album}")
        })
}

fn canonical_runtime_path(
    mapper: &PathMapper,
    local_album_path: &Path,
    canonical_album: &str,
    local_material_path: &Path,
) -> Result<String, String> {
    if let Ok(relative) = local_material_path.strip_prefix(local_album_path) {
        let separator = if canonical_album.contains('\\')
            || (canonical_album.len() >= 2 && canonical_album.as_bytes()[1] == b':')
        {
            '\\'
        } else {
            '/'
        };
        let relative = relative
            .to_string_lossy()
            .replace(['/', '\\'], &separator.to_string());
        let relative = relative.trim_start_matches(['/', '\\']);
        if relative.is_empty() {
            return Ok(canonical_album.to_string());
        }
        return Ok(format!(
            "{}{}{}",
            canonical_album.trim_end_matches(['/', '\\']),
            separator,
            relative
        ));
    }
    mapper.to_canonical(&local_material_path.to_string_lossy())
}

fn runtime_connection_and_mapper(
    config: &Config,
) -> Result<(RuntimeConnection, PathMapper), String> {
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().exists() {
        return Err(format!(
            "SPLINED database is missing: {}",
            db_path.display()
        ));
    }
    let connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let signature = read_signature(&connection)?;
    validate_signature(config, signature.as_ref())?;
    let canonical_root = signature
        .as_ref()
        .and_then(|value| value.get("library_root"))
        .and_then(Value::as_str)
        .unwrap_or(config.library.music_library.as_str());
    let mapper = PathMapper::new(canonical_root, &config.library.music_library)?;
    Ok((
        RuntimeConnection {
            connection,
            _database_access: database_access,
        },
        mapper,
    ))
}

pub fn cached_recording_releases(
    config: &Config,
    recording_mbid: &str,
    artist_mbids_key: &str,
) -> Result<Vec<RecordingReleaseCacheRow>, String> {
    let (connection, _) = runtime_connection_and_mapper(config)?;
    let cached_artist_key = connection.query_row(
        "SELECT artist_mbids_key FROM recording_release_lookups WHERE lower(recording_mbid)=lower(?)",
        [recording_mbid], |row| row.get::<_, String>(0),
    ).optional().map_err(db_error("read MusicBrainz Recording cache identity"))?;
    if !cached_artist_key.is_some_and(|value| value.eq_ignore_ascii_case(artist_mbids_key)) {
        return Ok(Vec::new());
    }
    let mut statement = connection.prepare(
        "SELECT recording_mbid, release_mbid, release_group_mbid, release_class, class_rank, candidate_rank, \
         release_title, release_artist, artist_mbids_key, release_date FROM recording_release_candidates \
         WHERE lower(recording_mbid)=lower(?) ORDER BY class_rank, candidate_rank"
    ).map_err(db_error("prepare MusicBrainz Recording release cache"))?;
    statement
        .query_map([recording_mbid], |row| {
            Ok(RecordingReleaseCacheRow {
                recording_mbid: row.get(0)?,
                release_mbid: row.get(1)?,
                release_group_mbid: row.get(2)?,
                release_class: row.get(3)?,
                class_rank: u8::try_from(row.get::<_, i64>(4)?).unwrap_or(u8::MAX),
                candidate_rank: usize::try_from(row.get::<_, i64>(5)?).unwrap_or(usize::MAX),
                release_title: row.get(6)?,
                release_artist: row.get(7)?,
                artist_mbids_key: row.get(8)?,
                release_date: row.get(9)?,
            })
        })
        .map_err(db_error("query MusicBrainz Recording release cache"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read MusicBrainz Recording release cache"))
}

pub fn cache_recording_releases(
    config: &Config,
    recording_mbid: &str,
    artist_mbids_key: &str,
    rows: &[RecordingReleaseCacheRow],
) -> Result<(), String> {
    if config.mode == crate::config::Mode::Read {
        return Ok(());
    }
    let (mut connection, _) = runtime_connection_and_mapper(config)?;
    let now = sqlite_now(&connection)?;
    let transaction = connection
        .transaction()
        .map_err(db_error("begin MusicBrainz Recording cache update"))?;
    transaction.execute(
        "INSERT INTO recording_release_lookups(recording_mbid, artist_mbids_key, fetched_at, splined_version) VALUES(?, ?, ?, ?) \
         ON CONFLICT(recording_mbid) DO UPDATE SET artist_mbids_key=excluded.artist_mbids_key, fetched_at=excluded.fetched_at, splined_version=excluded.splined_version",
        params![recording_mbid, artist_mbids_key, now, env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("write MusicBrainz Recording cache identity"))?;
    transaction
        .execute(
            "DELETE FROM recording_release_candidates WHERE lower(recording_mbid)=lower(?)",
            [recording_mbid],
        )
        .map_err(db_error("replace MusicBrainz Recording release cache"))?;
    for row in rows {
        transaction.execute(
            "INSERT INTO recording_release_candidates(recording_mbid, release_mbid, release_group_mbid, release_class, class_rank, candidate_rank, release_title, release_artist, artist_mbids_key, release_date) \
             VALUES(?, ?, NULLIF(?,''), ?, ?, ?, ?, ?, ?, NULLIF(?,''))",
            params![row.recording_mbid, row.release_mbid, row.release_group_mbid.as_deref().unwrap_or(""), row.release_class,
                i64::from(row.class_rank), row.candidate_rank as i64, row.release_title, row.release_artist, row.artist_mbids_key,
                row.release_date.as_deref().unwrap_or("")],
        ).map_err(db_error("write MusicBrainz Recording release candidate"))?;
    }
    transaction
        .commit()
        .map_err(db_error("commit MusicBrainz Recording cache update"))
}

pub fn find_local_compilation_artwork(
    config: &Config,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_album_path: &Path,
    target_artist: &str,
    target_title: &str,
    release_mbid: Option<&str>,
) -> Result<Option<CompilationLocalArtwork>, String> {
    Ok(find_local_compilation_artworks(
        config,
        recording_mbid,
        artist_mbids,
        current_album_path,
        target_artist,
        target_title,
        release_mbid,
    )?
    .into_iter()
    .next())
}

pub fn find_local_compilation_artworks(
    config: &Config,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_album_path: &Path,
    target_artist: &str,
    target_title: &str,
    release_mbid: Option<&str>,
) -> Result<Vec<CompilationLocalArtwork>, String> {
    local_compilation_artworks(
        config, recording_mbid, artist_mbids, current_album_path, target_artist, target_title,
        release_mbid, None,
    )
}

pub fn review_local_compilation_artworks(
    config: &Config,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_album_path: &Path,
    target_artist: &str,
    target_title: &str,
    album_tracks: &mut HashMap<PathBuf, Vec<LocalTrackEvidence>>,
) -> Result<Vec<CompilationLocalArtwork>, String> {
    local_compilation_artworks(
        config, recording_mbid, artist_mbids, current_album_path, target_artist, target_title,
        None, Some(album_tracks),
    )
}

fn local_compilation_artworks(
    config: &Config,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_album_path: &Path,
    target_artist: &str,
    target_title: &str,
    release_mbid: Option<&str>,
    mut album_tracks: Option<&mut HashMap<PathBuf, Vec<LocalTrackEvidence>>>,
) -> Result<Vec<CompilationLocalArtwork>, String> {
    let review_only = album_tracks.is_some();
    let policy = crate::comp_report_policy::policy();
    let target_artist_key = crate::comp_report_policy::normalize_artist_name(target_artist, &policy);
    let title_key = crate::artist_unicode::normalized_fold(target_title.trim());
    if (review_only && (target_artist_key.is_empty() || title_key.is_empty()))
        || (!review_only && (recording_mbid.trim().is_empty() || artist_mbids.is_empty()))
    {
        return Ok(Vec::new());
    }
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let canonical_current = mapper.to_canonical(&current_album_path.to_string_lossy())?;
    let current_physical_path = review_only.then(|| current_album_path.canonicalize().ok()).flatten();
    let categories = if review_only {
        let mut library = crate::application::LibraryState::empty();
        library.local_root = mapper.local_root().into();
        library.canonical_root = mapper.canonical_root().into();
        library.set_comp_review_category_overrides(read_album_category_overrides(&connection)?);
        library.configure_library_categories(config);
        Some(library)
    } else {
        None
    };
    let artist_set = artist_mbids
        .iter()
        .map(|value| value.trim().to_ascii_lowercase())
        .collect::<HashSet<_>>();
    let mut exact = Vec::new();
    let mut related_title = Vec::new();
    let mut seen_albums = HashSet::new();

    let mut cached_statement = connection.prepare(
            "SELECT t.path, al.path, al.album_name, ar.artist_name, COALESCE(al.musicbrainz_albumid,''), \
             COALESCE(al.musicbrainz_releasegroupid,''), COALESCE(al.cover_path,''), COALESCE(al.cover_format,''), \
             COALESCE(al.cover_width,0), COALESCE(al.cover_height,0), COALESCE(ar.musicbrainz_artistid,'') \
             FROM tracks t JOIN albums al ON al.album_key=t.album_key JOIN artists ar ON ar.artist_key=al.artist_key \
             WHERE ?=0 AND lower(t.musicbrainz_recordingid)=lower(?) AND trim(t.musicbrainz_recordingid)<>'' \
             AND lower(al.path)<>lower(?) AND trim(al.musicbrainz_albumid)<>'' \
             AND lower(ar.artist_name)<>'various artists' \
             AND (?='' OR lower(al.musicbrainz_albumid)=lower(?)) \
             ORDER BY al.release_year ASC, al.album_name COLLATE NOCASE",
        ).map_err(db_error("prepare cached Artist Album cover lookup"))?;
    let cached = cached_statement
        .query_map(
            params![
                review_only,
                recording_mbid,
                canonical_current,
                release_mbid.unwrap_or(""),
                release_mbid.unwrap_or("")
            ],
            |row| {
                Ok((
                    local_artwork_from_row(row, &mapper)?,
                    row.get::<_, String>(10)?,
                ))
            },
        )
        .map_err(db_error("query cached Artist Album cover lookup"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read cached Artist Album cover lookup"))?;
    drop(cached_statement);
    for (mut item, album_artist_mbid) in cached {
        if !item.track_path.is_file()
            || (!album_artist_mbid.trim().is_empty()
                && !artist_ids_overlap(&artist_set, &album_artist_mbid))
        {
            continue;
        }
        let Some((cover_path, cover_format, cover_width, cover_height)) =
            current_compilation_cover(
                &item.album_path,
                &item.cover_path,
                &item.cover_format,
                item.cover_width,
                item.cover_height,
                &config.output.file_name,
            )
        else {
            continue;
        };
        item.cover_path = cover_path;
        item.cover_format = cover_format;
        item.cover_width = cover_width;
        item.cover_height = cover_height;
        let Ok(evidence) = read_local_track_evidence(&item.track_path) else {
            continue;
        };
        if evidence
            .musicbrainz_track_id
            .as_deref()
            .is_some_and(|id| id.eq_ignore_ascii_case(recording_mbid))
            && evidence
                .musicbrainz_artist_id
                .as_deref()
                .is_some_and(|ids| artist_ids_overlap(&artist_set, ids))
            && seen_albums.insert(item.album_path.to_string_lossy().to_ascii_lowercase())
        {
            exact.push(item);
        }
    }

    // Keep the Album index fast. Only a compilation lookup enters this lazy
    // path, and only albums already indexed under one of the authoritative
    // Artist MBIDs are opened track-by-track.
    let mut statement = connection
        .prepare(
            "SELECT al.album_key, al.path, al.album_name, ar.artist_name, COALESCE(ar.musicbrainz_artistid,''), \
             COALESCE(al.musicbrainz_albumid,''), COALESCE(al.musicbrainz_releasegroupid,''), \
             COALESCE(al.cover_path,''), COALESCE(al.cover_format,''), COALESCE(al.cover_width,0), COALESCE(al.cover_height,0), \
             CASE WHEN ?=1 THEN EXISTS(SELECT 1 FROM tracks t WHERE t.album_key=al.album_key \
                 AND lower(trim(t.title))=lower(?)) ELSE 0 END \
             FROM albums al JOIN artists ar ON ar.artist_key=al.artist_key \
             WHERE lower(ar.artist_name)<>'various artists' \
             AND lower(al.path)<>lower(?) ORDER BY al.compilation ASC, al.release_year ASC, al.album_name COLLATE NOCASE",
        )
        .map_err(db_error("prepare lazy compilation local lookup"))?;
    let rows = statement
        .query_map(params![review_only, target_title.trim(), canonical_current], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
                row.get::<_, String>(5)?,
                row.get::<_, String>(6)?,
                row.get::<_, String>(7)?,
                row.get::<_, String>(8)?,
                row.get::<_, i64>(9)?,
                row.get::<_, i64>(10)?,
                row.get::<_, i64>(11)?,
            ))
        })
        .map_err(db_error("query lazy compilation local lookup"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read lazy compilation local lookup"))?;
    drop(statement);

    for (
        album_key,
        canonical_album,
        album_title,
        album_artist,
        indexed_artist_mbid,
        album_mbid,
        release_group_mbid,
        canonical_cover,
        cover_format,
        cover_width,
        cover_height,
        indexed_title,
    ) in rows
    {
        let owner_matches = if review_only {
            indexed_title != 0 || artist_ids_overlap(&artist_set, &indexed_artist_mbid)
                || crate::comp_report_policy::artist_names_compatible(&album_artist, target_artist, &policy)
        } else {
            artist_set.contains(&indexed_artist_mbid.trim().to_ascii_lowercase())
                || album_artist.trim().eq_ignore_ascii_case(target_artist.trim())
        };
        if !owner_matches {
            continue;
        }
        let Ok(album_path) = mapper.to_local(&canonical_album).map(PathBuf::from) else {
            continue;
        };
        if review_only && crate::gui_events::cancelled() {
            break;
        }
        if seen_albums.contains(&album_path.to_string_lossy().to_ascii_lowercase())
            || current_physical_path.as_ref().is_some_and(|path|
                album_path.canonicalize().is_ok_and(|candidate| candidate == *path))
        {
            continue;
        }
        let indexed_cover = if canonical_cover.trim().is_empty() {
            PathBuf::new()
        } else {
            PathBuf::from(mapper.to_local(&canonical_cover)?)
        };
        let cover = current_compilation_cover(
            &album_path,
            &indexed_cover,
            &cover_format,
            u32::try_from(cover_width).unwrap_or(0),
            u32::try_from(cover_height).unwrap_or(0),
            &config.output.file_name,
        );
        if cover.is_none() && !review_only {
            continue;
        }
        let (cover_path, cover_format, cover_width, cover_height) = cover.unwrap_or_default();
        let read_tracks = || {
            let Ok(directory) = fs::read_dir(&album_path) else {
                return Vec::new();
            };
            let mut files = directory.filter_map(Result::ok)
                .filter(|entry| entry.file_type().is_ok_and(|kind| kind.is_file()))
                .map(|entry| entry.path())
                .filter(|path| is_audio_path(path))
                .collect::<Vec<_>>();
            files.sort_unstable();
            files.into_iter()
                .take_while(|_| !review_only || !crate::gui_events::cancelled())
                .filter_map(|path| read_local_track_evidence(&path).ok())
                .collect()
        };
        let uncached;
        let tracks = if let Some(cache) = album_tracks.as_deref_mut() {
            cache.entry(album_path.clone()).or_insert_with(read_tracks)
        } else {
            uncached = read_tracks();
            &uncached
        };
        let mut best_match = None;
        for evidence in tracks {
            let cached_recording = evidence
                .musicbrainz_track_id
                .as_deref()
                .unwrap_or("")
                .trim();
            let cached_artists = evidence.musicbrainz_artist_id.as_deref().unwrap_or("");
            let artist_id_match = artist_ids_overlap(&artist_set, cached_artists);
            let credit_match = review_only && (artist_set.is_empty() || extract_mbids(cached_artists).is_empty())
                && crate::comp_report_policy::artist_names_compatible(
                    &evidence.artist, target_artist, &policy,
                );
            if !artist_id_match && !credit_match {
                continue;
            }
            let effective_album_mbid = if canonical_mbid(&album_mbid).is_some() {
                album_mbid.clone()
            } else {
                evidence
                    .musicbrainz_album_id
                    .as_deref()
                    .and_then(canonical_mbid)
                    .unwrap_or_default()
            };
            if (!review_only && effective_album_mbid.is_empty())
                || release_mbid
                    .is_some_and(|wanted| !effective_album_mbid.eq_ignore_ascii_case(wanted))
            {
                continue;
            }
            let recording_match = artist_id_match && !recording_mbid.is_empty()
                && cached_recording.eq_ignore_ascii_case(recording_mbid);
            // Different recordings of the same song can share an artist and
            // a Work ID. Offer them as separate, explicitly labelled choices;
            // never treat a live/remix/parenthesized variant as equivalent.
            let title_matches = if review_only {
                crate::artist_unicode::normalized_fold(evidence.title.trim()) == title_key
            } else {
                compilation_reuse_title_allowed(target_title)
                    && compilation_reuse_title_allowed(&evidence.title)
                    && evidence.title.trim().eq_ignore_ascii_case(target_title.trim())
            };
            if !title_matches && (review_only || !recording_match) {
                continue;
            }
            if best_match.is_none() || recording_match {
                best_match = Some((evidence, effective_album_mbid, recording_match));
            }
            if recording_match {
                break;
            }
        }
        if let Some((evidence, effective_album_mbid, recording_match)) = best_match {
            let curated_compilation = categories.as_ref().is_some_and(|library| {
                library.album_library_group_for_path(&album_key, &canonical_album, &album_mbid).is_fallback()
            });
            let track_path = evidence.path.clone();
            seen_albums.insert(album_path.to_string_lossy().to_ascii_lowercase());
            if !review_only {
                let metadata = fs::metadata(&track_path).map_err(|error| {
                    format!("Unable to inspect local matched track {}: {error}", track_path.display())
                })?;
                let cached_recording = evidence.musicbrainz_track_id.as_deref().unwrap_or("").trim();
                let cached_artists = evidence.musicbrainz_artist_id.as_deref().unwrap_or("");
                let canonical_track = mapper.to_canonical(&track_path.to_string_lossy())?;
                let now = sqlite_now(&connection)?;
                connection.execute(
                "INSERT INTO tracks(track_key, album_key, path, title, artist_name, musicbrainz_recordingid, musicbrainz_artistid, file_size, file_mtime_ns, updated_at, splined_version) \
                 VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(track_key) DO UPDATE SET \
                 musicbrainz_recordingid=excluded.musicbrainz_recordingid, musicbrainz_artistid=excluded.musicbrainz_artistid, \
                 file_size=excluded.file_size, file_mtime_ns=excluded.file_mtime_ns, updated_at=excluded.updated_at, splined_version=excluded.splined_version",
                params![short_hash(&canonical_track), album_key, canonical_track, evidence.title, evidence.artist,
                    cached_recording, normalized_artist_key(&extract_mbids(cached_artists)), metadata.len() as i64, modified_ns(&metadata), now, env!("CARGO_PKG_VERSION")],
                ).map_err(db_error("cache lazy compilation track identity"))?;
            }
            let item = CompilationLocalArtwork {
                track_path,
                album_path,
                album_title,
                album_artist,
                release_mbid: effective_album_mbid,
                release_group_mbid: canonical_mbid(&release_group_mbid)
                    .or_else(|| {
                        evidence
                            .release_group_mbid
                            .as_deref()
                            .and_then(canonical_mbid)
                    })
                    .unwrap_or_default(),
                cover_path,
                cover_format,
                cover_width,
                cover_height,
                recording_match,
                curated_compilation,
            };
            if recording_match {
                exact.push(item);
            } else {
                related_title.push(item);
            }
        }
    }
    exact.extend(related_title);
    Ok(exact)
}

fn artist_ids_overlap(artist_set: &HashSet<String>, ids: &str) -> bool {
    extract_mbids(ids)
        .iter()
        .any(|id| artist_set.contains(&id.to_ascii_lowercase()))
}

pub fn compilation_reuse_title_allowed(title: &str) -> bool {
    !title.contains(['(', ')'])
        && !title
            .to_ascii_lowercase()
            .split(|ch: char| !ch.is_alphanumeric())
            .any(|word| matches!(word, "live" | "remix"))
}

fn canonical_mbid(value: &str) -> Option<String> {
    let value = value.trim();
    let bytes = value.as_bytes();
    (bytes.len() == 36
        && bytes.iter().enumerate().all(|(index, byte)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                *byte == b'-'
            } else {
                byte.is_ascii_hexdigit()
            }
        }))
    .then(|| value.to_ascii_lowercase())
}

fn current_compilation_cover(
    album_path: &Path,
    indexed_cover: &Path,
    indexed_format: &str,
    indexed_width: u32,
    indexed_height: u32,
    configured_name: &str,
) -> Option<(PathBuf, String, u32, u32)> {
    let indexed_is_current = indexed_cover.parent() == Some(album_path)
        && fs::symlink_metadata(indexed_cover)
            .is_ok_and(|metadata| metadata.file_type().is_file());
    if indexed_is_current {
        return Some((
            indexed_cover.to_path_buf(),
            indexed_format.to_string(),
            indexed_width,
            indexed_height,
        ));
    }
    if !album_path.is_dir() {
        return None;
    }
    let prefix = if configured_name.trim().is_empty() {
        "cover"
    } else {
        configured_name.trim()
    }
    .to_ascii_lowercase();
    let mut covers = fs::read_dir(album_path)
        .ok()?
        .filter_map(Result::ok)
        .filter(|entry| {
            entry
                .file_type()
                .is_ok_and(|file_type| file_type.is_file() && !file_type.is_symlink())
        })
        .map(|entry| entry.path())
        .filter(|path| {
            path.extension()
                .and_then(|value| value.to_str())
                .is_some_and(|extension| {
                    matches!(extension.to_ascii_lowercase().as_str(), "jpg" | "jpeg" | "png" | "webp")
                })
                && path
                    .file_stem()
                    .and_then(|value| value.to_str())
                    .is_some_and(|stem| stem.to_ascii_lowercase().starts_with(&prefix))
        })
        .collect::<Vec<_>>();
    covers.sort_by_key(|path| {
        let stem = path
            .file_stem()
            .and_then(|value| value.to_str())
            .unwrap_or("")
            .to_ascii_lowercase();
        (
            stem != prefix,
            path.file_name()
                .and_then(|value| value.to_str())
                .unwrap_or("")
                .to_ascii_lowercase(),
        )
    });
    covers.into_iter().find_map(|path| {
        let inspected = inspect_image(&path).ok()?;
        let format = match inspected.format {
            StaticFormat::Jpeg => "JPEG",
            StaticFormat::Png => "PNG",
            StaticFormat::Webp => "WEBP",
        };
        Some((
            path,
            format.to_string(),
            inspected.width,
            inspected.height,
        ))
    })
}

/// Reuse only a previously completed track with the same tagged Recording
/// MBID and at least one shared Artist MBID. The database stores a digest, not image bytes;
/// the source track must still contain that exact front-cover image.
pub fn find_existing_compilation_artwork(
    config: &Config,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_track_path: &Path,
    _target_title: &str,
) -> Result<Option<ExistingCompilationArtwork>, String> {
    Ok(find_existing_compilation_artworks(
        config,
        recording_mbid,
        artist_mbids,
        current_track_path,
        _target_title,
    )?
    .into_iter()
    .next())
}

pub fn find_existing_compilation_artworks(
    config: &Config,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_track_path: &Path,
    _target_title: &str,
) -> Result<Vec<ExistingCompilationArtwork>, String> {
    if recording_mbid.trim().is_empty() || artist_mbids.is_empty() {
        return Ok(Vec::new());
    }
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    find_existing_compilation_artworks_with(
        &connection,
        &mapper,
        recording_mbid,
        artist_mbids,
        current_track_path,
        |track_path, expected_hash| {
            embedded_front_sha256s(track_path).is_ok_and(|hashes| {
                hashes
                    .iter()
                    .any(|hash| hash.eq_ignore_ascii_case(expected_hash))
            })
        },
    )
}

#[cfg(test)]
fn find_existing_compilation_artwork_with(
    connection: &Connection,
    mapper: &PathMapper,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_track_path: &Path,
    front_matches: impl FnMut(&Path, &str) -> bool,
) -> Result<Option<ExistingCompilationArtwork>, String> {
    Ok(find_existing_compilation_artworks_with(
        connection,
        mapper,
        recording_mbid,
        artist_mbids,
        current_track_path,
        front_matches,
    )?
    .into_iter()
    .next())
}

fn find_existing_compilation_artworks_with(
    connection: &Connection,
    mapper: &PathMapper,
    recording_mbid: &str,
    artist_mbids: &[String],
    current_track_path: &Path,
    mut front_matches: impl FnMut(&Path, &str) -> bool,
) -> Result<Vec<ExistingCompilationArtwork>, String> {
    let artist_set = artist_mbids
        .iter()
        .map(|id| id.trim().to_ascii_lowercase())
        .collect::<HashSet<_>>();
    let canonical_current = mapper.to_canonical(&current_track_path.to_string_lossy())?;
    let mut statement = connection
        .prepare(
            "SELECT track_path, artist_mbid, artwork_sha256 FROM compilation_track_artwork \
             WHERE lower(recording_mbid)=lower(?) AND outcome IN ('embedded-replaced','embedded-existing') \
             ORDER BY applied_at DESC",
        )
        .map_err(db_error("prepare existing embedded compilation artwork lookup"))?;
    let rows = statement
        .query_map([recording_mbid], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
            ))
        })
        .map_err(db_error("query existing embedded compilation artwork"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read existing embedded compilation artwork"))?;
    let mut found = Vec::new();
    let mut seen_albums = HashSet::new();
    for (canonical_track, saved_artists, artwork_sha256) in rows {
        if canonical_track.eq_ignore_ascii_case(&canonical_current)
            || !artist_ids_overlap(&artist_set, &saved_artists)
            || artwork_sha256.len() != 64
        {
            continue;
        }
        let Ok(local_track) = mapper.to_local(&canonical_track) else {
            continue;
        };
        let track_path = PathBuf::from(local_track);
        if !track_path.is_file() {
            continue;
        }
        let album_identity = track_path
            .parent()
            .map(|path| path.to_string_lossy().to_ascii_lowercase())
            .unwrap_or_default();
        if !album_identity.is_empty()
            && !seen_albums.contains(&album_identity)
            && front_matches(&track_path, &artwork_sha256)
        {
            seen_albums.insert(album_identity);
            found.push(ExistingCompilationArtwork {
                track_path,
                artwork_sha256,
            });
        }
    }
    Ok(found)
}

/// Return a previously indexed per-track MusicBrainz identity. This is used
/// only to repair a missing/invalid tag candidate before MusicBrainz performs
/// final validation; SQLite never overrides a valid tag silently.
pub fn cached_track_musicbrainz_identity(
    config: &Config,
    track_path: &Path,
) -> Result<Option<(String, String)>, String> {
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let canonical = mapper.to_canonical(&track_path.to_string_lossy())?;
    connection
        .query_row(
            "SELECT COALESCE(musicbrainz_recordingid,''), COALESCE(musicbrainz_artistid,'') \
             FROM tracks WHERE lower(path)=lower(?) LIMIT 1",
            [canonical],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
        .optional()
        .map_err(db_error("query cached track MusicBrainz identity"))
}

pub fn cached_artist_musicbrainz_identity(
    config: &Config,
    artist_name: &str,
) -> Result<Option<String>, String> {
    let (connection, _) = runtime_connection_and_mapper(config)?;
    let artist_identity: Option<String> = connection
        .query_row(
            "SELECT COALESCE(musicbrainz_artistid,'') FROM artists \
             WHERE lower(artist_name)=lower(?) AND trim(musicbrainz_artistid)<>'' \
             ORDER BY updated_at DESC LIMIT 1",
            [artist_name.trim()],
            |row| row.get::<_, String>(0),
        )
        .optional()
        .map_err(db_error("query cached Artist MusicBrainz identity"))?;
    if let Some(identity) = artist_identity.filter(|value| extract_mbids(value).len() == 1) {
        return Ok(Some(identity));
    }
    // Various Artists folders are indexed under their album artist. A tagged
    // fallback performer may therefore be absent from `artists` even though
    // other indexed tracks establish one unambiguous Artist MBID.
    let mut statement = connection
        .prepare(
            "SELECT DISTINCT lower(trim(musicbrainz_artistid)) FROM tracks \
             WHERE lower(trim(artist_name))=lower(?) AND trim(musicbrainz_artistid)<>'' LIMIT 2",
        )
        .map_err(db_error("prepare cached track Artist identity lookup"))?;
    let ids = statement
        .query_map([artist_name.trim()], |row| row.get::<_, String>(0))
        .map_err(db_error("query cached track Artist identity"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read cached track Artist identity"))?;
    Ok((ids.len() == 1 && extract_mbids(&ids[0]).len() == 1).then(|| ids[0].clone()))
}

/// Record validated COMP MusicBrainz identity in SQLite only. The media file
/// is read-only for every MB field. Fallback Albums retain their missing Release ID.
pub fn persist_track_musicbrainz_identity(
    config: &Config,
    track_path: &Path,
    recording_mbid: &str,
    artist_mbid: &str,
) -> Result<(), String> {
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let canonical = mapper.to_canonical(&track_path.to_string_lossy())?;
    let now = sqlite_now(&connection)?;
    let changed = connection
        .execute(
            "UPDATE tracks SET musicbrainz_recordingid=?, musicbrainz_artistid=?, updated_at=?, splined_version=? \
             WHERE lower(path)=lower(?)",
            params![
                recording_mbid.trim().to_ascii_lowercase(),
                artist_mbid.trim().to_ascii_lowercase(),
                now,
                env!("CARGO_PKG_VERSION"),
                canonical
            ],
        )
        .map_err(db_error("persist track MusicBrainz identity"))?;
    if changed == 0 {
        let parent = track_path.parent().ok_or_else(|| {
            format!(
                "Validated track has no Album directory: {}",
                track_path.display()
            )
        })?;
        let canonical_album = mapper.to_canonical(&parent.to_string_lossy())?;
        let album_key = connection
            .query_row(
                "SELECT album_key FROM albums WHERE lower(path)=lower(?) LIMIT 1",
                [canonical_album],
                |row| row.get::<_, String>(0),
            )
            .optional()
            .map_err(db_error("locate Album for validated track identity"))?
            .ok_or_else(|| {
                format!(
                    "The validated track Album is not present in splined.db: {}",
                    parent.display()
                )
            })?;
        let evidence = read_local_track_evidence(track_path)?;
        let metadata = fs::metadata(track_path).map_err(|error| {
            format!(
                "Unable to inspect validated track {}: {error}",
                track_path.display()
            )
        })?;
        connection
            .execute(
                "INSERT INTO tracks(track_key, album_key, path, title, artist_name, musicbrainz_recordingid, musicbrainz_artistid, file_size, file_mtime_ns, updated_at, splined_version) \
                 VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                params![
                    short_hash(&canonical), album_key, canonical, evidence.title, evidence.artist,
                    recording_mbid.trim().to_ascii_lowercase(),
                    artist_mbid.trim().to_ascii_lowercase(), metadata.len() as i64,
                    modified_ns(&metadata), now, env!("CARGO_PKG_VERSION")
                ],
            )
            .map_err(db_error("insert validated track MusicBrainz identity"))?;
    }
    Ok(())
}

pub fn completed_compilation_track_paths(
    config: &Config,
    album_path: &Path,
    identities: &[(PathBuf, String, String)],
) -> Result<HashSet<PathBuf>, String> {
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let mut statement = connection.prepare(
        "SELECT track_path, recording_mbid, artist_mbid, artwork_sha256, source_kind FROM compilation_track_artwork WHERE outcome IN ('embedded-replaced','embedded-existing')"
    ).map_err(db_error("prepare compilation resume ledger"))?;
    let saved = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, String>(4)?,
            ))
        })
        .map_err(db_error("query compilation resume ledger"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read compilation resume ledger"))?;
    drop(statement);
    let saved = saved
        .into_iter()
        .map(|(path, recording, artists, artwork_sha256, source)| {
            (
                path.to_ascii_lowercase(),
                (path, recording, artists, artwork_sha256, source),
            )
        })
        .collect::<HashMap<_, _>>();
    let mut completed = HashSet::new();
    for (path, recording, artists) in identities {
        let canonical = mapper.to_canonical(&path.to_string_lossy())?;
        let Some((saved_path, saved_recording, saved_artists, saved_artwork_sha256, source)) =
            saved.get(&canonical.to_ascii_lowercase())
        else {
            continue;
        };
        if source == "operator-accepted-existing-artwork" {
            if embedded_front_sha256s(path).is_ok_and(|hashes| {
                hashes.iter().any(|hash| hash.eq_ignore_ascii_case(saved_artwork_sha256))
            }) {
                completed.insert(path.clone());
            }
            continue;
        }
        let authoritative_identity =
            extract_mbids(recording).len() == 1 && !extract_mbids(artists).is_empty();
        let identity_matches = authoritative_identity
            && saved_recording.eq_ignore_ascii_case(recording)
            && saved_artists.eq_ignore_ascii_case(artists);
        let artwork_matches = if identity_matches || !authoritative_identity {
            false
        } else {
            embedded_front_sha256s(path).is_ok_and(|hashes| {
                hashes
                    .iter()
                    .any(|hash| hash.eq_ignore_ascii_case(saved_artwork_sha256))
            })
        };
        if !compilation_completion_matches(identity_matches, artwork_matches) {
            continue;
        }
        completed.insert(path.clone());
        if artwork_matches {
            // Builds before this correction stored the operator-selected
            // session authority here. Once the installed artwork digest proves
            // this is still the completed file, normalize the row to the local
            // tag identity so later resumes no longer need to open the track.
            connection
                .execute(
                    "UPDATE compilation_track_artwork SET recording_mbid=?, artist_mbid=?, splined_version=? WHERE track_path=?",
                    params![recording, artists, env!("CARGO_PKG_VERSION"), saved_path],
                )
                .map_err(db_error("normalize compilation resume ledger identity"))?;
        }
    }
    record_compilation_progress_with_connection(
        &connection,
        &mapper,
        album_path,
        identities.len(),
        completed.len(),
    )?;
    Ok(completed)
}

fn compilation_completion_matches(identity_matches: bool, artwork_matches: bool) -> bool {
    identity_matches || artwork_matches
}

pub fn compilation_resume_track(
    config: &Config,
    album_path: &Path,
) -> Result<Option<PathBuf>, String> {
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let canonical_album = mapper.to_canonical(&album_path.to_string_lossy())?;
    let cache_key = compilation_resume_cache_key(&canonical_album);
    let payload = connection
        .query_row(
            "SELECT payload_json FROM cache_entries WHERE cache_key=? AND cache_type='compilation_resume'",
            [cache_key],
            |row| row.get::<_, String>(0),
        )
        .optional()
        .map_err(db_error("read compilation resume cursor"))?;
    let Some(payload) = payload else {
        return Ok(None);
    };
    let canonical_track = serde_json::from_str::<String>(&payload)
        .map_err(|error| format!("Unable to parse compilation resume cursor: {error}"))?;
    Ok(Some(PathBuf::from(mapper.to_local(&canonical_track)?)))
}

pub fn record_compilation_resume_track(
    config: &Config,
    album_path: &Path,
    track_path: Option<&Path>,
) -> Result<(), String> {
    if config.mode == crate::config::Mode::Read {
        return Ok(());
    }
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let canonical_album = mapper.to_canonical(&album_path.to_string_lossy())?;
    let cache_key = compilation_resume_cache_key(&canonical_album);
    if let Some(track_path) = track_path {
        let canonical_track = mapper.to_canonical(&track_path.to_string_lossy())?;
        let payload = serde_json::to_string(&canonical_track)
            .map_err(|error| format!("Unable to serialize compilation resume cursor: {error}"))?;
        let now = sqlite_now(&connection)?;
        connection
            .execute(
                "INSERT INTO cache_entries(cache_key, cache_type, album_key, payload_json, splined_version, created_at, updated_at) \
                 VALUES(?, 'compilation_resume', NULL, ?, ?, ?, ?) \
                 ON CONFLICT(cache_key) DO UPDATE SET cache_type=excluded.cache_type, album_key=NULL, \
                 payload_json=excluded.payload_json, splined_version=excluded.splined_version, updated_at=excluded.updated_at",
                params![cache_key, payload, env!("CARGO_PKG_VERSION"), now, now],
            )
            .map_err(db_error("write compilation resume cursor"))?;
    } else {
        connection
            .execute(
                "DELETE FROM cache_entries WHERE cache_key=? AND cache_type='compilation_resume'",
                [cache_key],
            )
            .map_err(db_error("clear compilation resume cursor"))?;
    }
    Ok(())
}

/// Publish verified Windows COMP writes that predate coordination setup.
///
/// SQLite remains the Windows library authority. This only rebuilds missing
/// coordination outbox/state rows from its durable COMP ledger, using each
/// historical completion time so a newer WebGUI write always wins.
pub fn backfill_windows_comp_track_coordination(config: &Config) -> Result<usize, String> {
    let (mut connection, mapper) = runtime_connection_and_mapper(config)?;
    backfill_windows_comp_track_coordination_with(
        &mut connection,
        &mapper,
        |track_path, expected_hash| {
            embedded_front_sha256s(track_path).is_ok_and(|hashes| {
                hashes
                    .iter()
                    .any(|hash| hash.eq_ignore_ascii_case(expected_hash))
            })
        },
    )
}

fn backfill_windows_comp_track_coordination_with(
    connection: &mut Connection,
    mapper: &PathMapper,
    mut artwork_matches: impl FnMut(&Path, &str) -> bool,
) -> Result<usize, String> {
    ensure_sqlite_schema(connection)?;
    let mut statement = connection
        .prepare(
            "SELECT artwork.track_path,tracks.album_key,artwork.artwork_sha256,artwork.applied_at,\
             COALESCE(CAST(strftime('%s',artwork.applied_at) AS INTEGER)*1000,0) \
             FROM compilation_track_artwork AS artwork \
             JOIN tracks ON lower(tracks.path)=lower(artwork.track_path) \
             WHERE artwork.outcome IN ('embedded-replaced','embedded-existing') \
             AND lower(COALESCE(artwork.source_kind,'')) NOT IN ('coordination-webgui','existing-embedded-artwork','operator-accepted-existing-artwork') \
             AND trim(COALESCE(artwork.artwork_sha256,'')) <> '' \
             ORDER BY artwork.applied_at,artwork.track_path",
        )
        .map_err(db_error("prepare historical COMP coordination backfill"))?;
    let history = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
                row.get::<_, i64>(4)?,
            ))
        })
        .map_err(db_error("query historical COMP coordination backfill"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read historical COMP coordination backfill"))?;
    drop(statement);

    let mut pending = Vec::new();
    for (canonical_track, album_key, artwork_sha256, applied_at, completed_ms) in history {
        if completed_ms <= 0 {
            continue;
        }
        let relative_track_path = relative_path(mapper.canonical_root(), &canonical_track);
        let track_identity = canonical_track_identity(&album_key, &relative_track_path)?;
        let queued_ms = connection
            .query_row(
                "SELECT MAX(source_completed_ms) FROM comp_track_write_outbox WHERE track_identity=?",
                [&track_identity],
                |row| row.get::<_, Option<i64>>(0),
            )
            .map_err(db_error("read historical COMP coordination outbox"))?
            .unwrap_or_default();
        // Durable local state proves what Windows last knew, not what a
        // separately reset PostgreSQL coordination database still contains.
        // Requeue a stable historical event whenever it is not already in the
        // outbox. PostgreSQL treats the stable event ID and timestamp as an
        // idempotent no-op when its row is already current.
        if queued_ms >= completed_ms {
            continue;
        }
        let Ok(local_track) = mapper.to_local(&canonical_track) else {
            continue;
        };
        let local_track = PathBuf::from(local_track);
        if !local_track.is_file() || !artwork_matches(&local_track, &artwork_sha256) {
            continue;
        }
        pending.push((
            canonical_track,
            album_key,
            artwork_sha256,
            applied_at,
            completed_ms,
        ));
    }

    if pending.is_empty() {
        return Ok(0);
    }
    let now = sqlite_now(connection)?;
    let transaction = connection
        .transaction()
        .map_err(db_error("begin historical COMP coordination backfill"))?;
    for (canonical_track, album_key, artwork_sha256, applied_at, completed_ms) in &pending {
        queue_historical_windows_comp_track_write(
            &transaction,
            album_key,
            mapper.canonical_root(),
            canonical_track,
            artwork_sha256,
            *completed_ms,
            if applied_at.trim().is_empty() {
                &now
            } else {
                applied_at
            },
        )?;
    }
    transaction
        .commit()
        .map_err(db_error("commit historical COMP coordination backfill"))?;
    Ok(pending.len())
}

fn compilation_resume_cache_key(canonical_album: &str) -> String {
    format!("compilation-resume:{}", short_hash(canonical_album))
}

pub fn record_compilation_artwork_application(
    config: &Config,
    application: CompilationArtworkApplication<'_>,
) -> Result<(), String> {
    if config.mode == crate::config::Mode::Read {
        return Ok(());
    }
    let (mut connection, mapper) = runtime_connection_and_mapper(config)?;
    let transaction = connection
        .transaction()
        .map_err(db_error("begin compilation artwork transaction"))?;
    record_compilation_artwork_in_transaction(&transaction, &mapper, application)?;
    transaction
        .commit()
        .map_err(db_error("commit compilation artwork transaction"))
}

fn record_compilation_artwork_in_transaction(
    connection: &rusqlite::Transaction<'_>,
    mapper: &PathMapper,
    application: CompilationArtworkApplication<'_>,
) -> Result<(), String> {
    let track_path = mapper.to_canonical(&application.track_path.to_string_lossy())?;
    let canonical_album = mapper.to_canonical(&application.album_path.to_string_lossy())?;
    let now = sqlite_now(connection)?;
    let artwork_sha256 = hex_bytes(&Sha256::digest(application.artwork));
    connection.execute(
        "INSERT INTO compilation_track_artwork(track_path, recording_mbid, artist_mbid, source_kind, source_locator, release_mbid, artwork_sha256, outcome, applied_at, splined_version) \
         VALUES(?, ?, ?, ?, ?, NULLIF(?,''), ?, ?, ?, ?) ON CONFLICT(track_path) DO UPDATE SET \
         recording_mbid=excluded.recording_mbid, artist_mbid=excluded.artist_mbid, source_kind=excluded.source_kind, \
         source_locator=excluded.source_locator, release_mbid=excluded.release_mbid, artwork_sha256=excluded.artwork_sha256, \
         outcome=excluded.outcome, applied_at=excluded.applied_at, splined_version=excluded.splined_version",
        params![track_path, application.recording_mbid, application.artist_mbids_key, application.source_kind,
            application.source_locator, application.release_mbid.unwrap_or(""), artwork_sha256, application.outcome, now, env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("record compilation track artwork"))?;
    record_compilation_progress_with_connection(
        connection,
        mapper,
        application.album_path,
        application.total_tracks,
        application.completed_tracks,
    )?;
    let (album_key, _) = resolve_outcome_identity(connection, None, &canonical_album)?;
    if application.publish_coordination {
        queue_windows_comp_track_write(
            connection,
            &album_key,
            mapper.canonical_root(),
            &track_path,
            &artwork_sha256,
            "embed-comp-track",
            &now,
        )?;
    }
    Ok(())
}

pub fn embed_compilation_report_artwork(
    config: &Config,
    album_key: &str,
    path: &Path,
    original: &[u8],
    artwork: &[u8],
    identity: Option<(&str, &str)>,
) -> Result<bool, String> {
    if config.mode == crate::config::Mode::Read {
        return Err("Enable Live Write before embedding COMP artwork.".into());
    }
    let (mut connection, mapper) = runtime_connection_and_mapper(config)?;
    let track = mapper.to_canonical(&path.to_string_lossy())?;
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error("begin COMP preview write"))?;
    let album = transaction.query_row(
        "SELECT a.path FROM tracks t JOIN albums a USING(album_key) WHERE a.album_key=?1 \
         AND lower(t.path)=lower(?2) AND trim(coalesce(a.musicbrainz_albumid,''))=''",
        params![album_key, track], |row| row.get::<_, String>(0),
    ).optional().map_err(db_error("verify COMP preview track scope"))?
        .ok_or("The selected track is no longer in this COMP Album")?;
    let album_path = PathBuf::from(mapper.to_local(&album)?);
    let actual = fs::canonicalize(path).map_err(|error| error.to_string())?;
    let folder = fs::canonicalize(&album_path).map_err(|error| error.to_string())?;
    let original_digest = hex_bytes(&Sha256::digest(original));
    if !actual.starts_with(folder) || embedded_front_sha256s(path)?.first() != Some(&original_digest) {
        return Err("The selected COMP track or its embedded artwork changed. Preview it again.".into());
    }
    let verified = transaction.query_row(
        "SELECT recording_mbid,artist_mbid FROM compilation_track_artwork WHERE lower(track_path)=lower(?1) \
         AND outcome IN ('embedded-existing','embedded-replaced') AND artwork_sha256=?2",
        params![track, original_digest],
        |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
    ).optional().map_err(db_error("read prior COMP identity"))?;
    let confirmed = verified.as_ref().map(|(recording, artists)| (recording.as_str(), artists.as_str()))
        .filter(|(recording, artists)| {
            crate::compilation::extract_mbids(recording).len() == 1
                && !crate::compilation::extract_mbids(artists).is_empty()
        }).or(identity);
    let (recording, artists) = confirmed.unwrap_or_default();
    let policy = crate::comp_report_policy::policy();
    let completed = confirmed.is_some();
    let outcome = if !completed { "embedded-unresolved" }
        else if original == artwork { "embedded-existing" } else { "embedded-replaced" };
    record_compilation_artwork_in_transaction(&transaction, &mapper, CompilationArtworkApplication {
        album_path: &album_path, track_path: path, recording_mbid: recording, artist_mbids_key: artists,
        source_kind: "embedded-track-preview", source_locator: "comp-report", release_mbid: None,
        artwork, outcome, total_tracks: 1, completed_tracks: usize::from(completed),
        publish_coordination: policy.coordination.publish_verified_artwork_write
            && (completed || policy.coordination.publish_unresolved_identity_write),
    })?;
    install_verified_compilation_thumbnail(path, artwork, config.output.embedded_thumbnail_size, || {
        transaction.commit().map_err(db_error("commit COMP preview write"))
    })?;
    Ok(completed)
}

pub fn record_existing_compilation_artwork(
    config: &Config,
    album_key: &str,
    album_path: &Path,
    track_path: &Path,
    identity: Option<(&str, &str)>,
    artwork: &[u8],
) -> Result<String, String> {
    let (recording, artist_mbids) = identity.unwrap_or(("", ""));
    if identity.is_some() && (extract_mbids(recording).len() != 1 || extract_mbids(artist_mbids).is_empty()) {
        return Err("Recording and Artist IDs could not be verified".into());
    }
    let source = if identity.is_some() { "existing-embedded-artwork" } else { "operator-accepted-existing-artwork" };
    let (mut connection, mapper) = runtime_connection_and_mapper(config)?;
    let track = mapper.to_canonical(&track_path.to_string_lossy())?;
    let album = mapper.to_canonical(&album_path.to_string_lossy())?;
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error("begin existing COMP artwork transaction"))?;
    let indexed_count = transaction.query_row(
        "SELECT albums.track_count FROM tracks JOIN albums USING(album_key) \
         WHERE lower(tracks.album_key)=lower(?1) AND lower(tracks.path)=lower(?2) \
           AND lower(albums.path)=lower(?3)",
        params![album_key, track, album], |row| row.get::<_, i64>(0),
    ).optional().map_err(db_error("verify indexed COMP track"))?
        .ok_or("Track is no longer indexed in this COMP album")?.max(0) as usize;
    let digest = hex_bytes(&Sha256::digest(artwork));
    let now = sqlite_now(&transaction)?;
    let written = transaction.execute(
        "INSERT INTO compilation_track_artwork \
         (track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) \
         VALUES (?1,?2,?3,?4,'comp-report',?5,'embedded-existing',?6,?7) \
         ON CONFLICT(track_path) DO UPDATE SET recording_mbid=excluded.recording_mbid, \
           artist_mbid=excluded.artist_mbid, source_kind=excluded.source_kind, source_locator=excluded.source_locator, \
           release_mbid=NULL, artwork_sha256=excluded.artwork_sha256, outcome=excluded.outcome, \
           applied_at=excluded.applied_at, splined_version=excluded.splined_version \
         WHERE compilation_track_artwork.outcome='embedded-unresolved'",
        params![track, recording, artist_mbids, source, digest, now, env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("record existing COMP artwork"))?;
    if written != 1 {
        return Err("Another operation already recorded this track".into());
    }
    let completed = transaction.query_row(
        "SELECT COUNT(DISTINCT lower(tracks.path)) FROM tracks JOIN compilation_track_artwork art \
           ON lower(art.track_path)=lower(tracks.path) WHERE lower(tracks.album_key)=lower(?1) \
           AND art.outcome IN ('embedded-existing','embedded-replaced')",
        [album_key], |row| row.get::<_, i64>(0),
    ).map_err(db_error("count recorded COMP tracks"))?.max(0) as usize;
    record_compilation_progress_with_connection(&transaction, &mapper, album_path,
        indexed_count.max(completed), completed)?;
    transaction.commit().map_err(db_error("commit existing COMP artwork"))?;
    Ok(digest)
}

pub fn verified_comp_recording_artists(config: &Config, recording: &str) -> Result<HashSet<Vec<String>>, String> {
    let (connection, _) = runtime_connection_and_mapper(config)?;
    let mut statement = connection.prepare(
        "SELECT artist_mbid, artwork_sha256, '' FROM compilation_track_artwork \
         WHERE lower(recording_mbid)=?1 AND outcome IN ('embedded-existing','embedded-replaced') \
           AND source_kind NOT IN ('coordination-windows','coordination-webgui','operator-accepted-existing-artwork') \
         UNION ALL SELECT coalesce(t.musicbrainz_artistid,''), '', a.musicbrainz_albumid \
           FROM tracks t JOIN albums a USING(album_key) \
           WHERE lower(t.musicbrainz_recordingid)=?1 AND coalesce(a.musicbrainz_albumid,'') <> ''",
    ).map_err(db_error("prepare verified COMP identity lookup"))?;
    let rows = statement.query_map([recording], |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, String>(2)?)))
        .map_err(db_error("query verified COMP identities"))?
        .collect::<Result<Vec<_>, _>>().map_err(db_error("read verified COMP identities"))?;
    Ok(rows.into_iter().filter(|(_, digest, release)| {
        crate::compilation::extract_mbids(release).len() == 1
            || (digest.len() == 64 && digest.bytes().all(|byte| byte.is_ascii_hexdigit()))
    }).map(|(artists, _, _)| crate::compilation::extract_mbids(&artists)).collect())
}

pub fn saved_existing_comp_artwork_matches(config: &Config, path: &Path, digest: &str) -> Result<bool, String> {
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    let path = mapper.to_canonical(&path.to_string_lossy())?;
    connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM compilation_track_artwork WHERE lower(track_path)=lower(?1) \
           AND source_kind IN ('existing-embedded-artwork','operator-accepted-existing-artwork') \
           AND outcome='embedded-existing' AND artwork_sha256=?2)",
        params![path, digest], |row| row.get(0),
    ).map_err(db_error("verify saved existing COMP artwork"))
}

pub fn apply_compilation_thumbnail_repair(
    config: &Config,
    path: &Path,
    artwork: &[u8],
    side: u32,
    read_postgres_album: impl FnOnce() -> Result<Option<String>, String>,
) -> Result<(), String> {
    if config.mode == crate::config::Mode::Read {
        return Err("Enable Live Write before repairing a COMP thumbnail.".into());
    }
    let album_path = path
        .parent()
        .ok_or_else(|| "COMP track has no Album folder".to_string())?;
    let (mut connection, mapper) = runtime_connection_and_mapper(config)?;
    let track = mapper.to_canonical(&path.to_string_lossy())?;
    let album = mapper.to_canonical(&album_path.to_string_lossy())?;
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error("begin COMP repair transaction"))?;
    let digest = hex_bytes(&Sha256::digest(artwork));
    let updated = transaction
        .execute(
            "UPDATE compilation_track_artwork SET artwork_sha256=? WHERE track_path=? \
        AND outcome IN ('embedded-replaced','embedded-existing')",
            params![digest, track],
        )
        .map_err(db_error("record verified COMP repair thumbnail"))?;
    let album_key = if updated == 1 {
        resolve_outcome_identity(&transaction, None, &album)?.0
    } else if config.scan.postgres_coordination {
        read_postgres_album()?
            .ok_or("No authoritative PostgreSQL completion record for this COMP track.")?
    } else {
        return Err(
            "Windows cannot repair this COMP thumbnail without an authoritative completion record."
                .into(),
        );
    };
    let now = sqlite_now(&transaction)?;
    queue_windows_comp_track_write(
        &transaction,
        &album_key,
        mapper.canonical_root(),
        &track,
        &digest,
        "repair-comp-track",
        &now,
    )?;
    // Reserve the ledger update and outbox entry before the file changes.
    // The file writer keeps its backup until readback and this commit succeed.
    install_verified_compilation_thumbnail(path, artwork, side, || {
        transaction.commit().map_err(db_error("commit COMP repair transaction"))
    })
}

pub(crate) fn install_verified_compilation_thumbnail(
    path: &Path,
    artwork: &[u8],
    side: u32,
    commit: impl FnOnce() -> Result<(), String>,
) -> Result<(), String> {
    replace_embedded_front_with_finalizer(path, artwork, &mut |_, _| {}, || {
        if front_artwork_at_size(path, side, false)? != artwork {
            return Err(format!(
                "The embedded art could not be verified for {}",
                path.display()
            ));
        }
        commit()
    })
}

pub fn record_compilation_progress(
    config: &Config,
    album_path: &Path,
    total_tracks: usize,
    completed_tracks: usize,
) -> Result<(), String> {
    if config.mode == crate::config::Mode::Read {
        return Ok(());
    }
    let (connection, mapper) = runtime_connection_and_mapper(config)?;
    record_compilation_progress_with_connection(
        &connection,
        &mapper,
        album_path,
        total_tracks,
        completed_tracks,
    )
}

fn record_compilation_progress_with_connection(
    connection: &Connection,
    mapper: &PathMapper,
    album_path: &Path,
    total_tracks: usize,
    completed_tracks: usize,
) -> Result<(), String> {
    if total_tracks == 0 {
        return Ok(());
    }
    let canonical_album = mapper.to_canonical(&album_path.to_string_lossy())?;
    let indexed_total: usize = connection
        .query_row(
            "SELECT track_count FROM albums WHERE lower(path)=lower(?)",
            [canonical_album.as_str()],
            |row| row.get::<_, i64>(0),
        )
        .optional()
        .map_err(db_error("read compilation album track count"))?
        .unwrap_or(0)
        .max(0) as usize;
    let total = total_tracks.max(indexed_total);
    // Targeted reviews pass just the selected track. Rebuild album-wide
    // progress from the completion ledger rather than replacing 100/100 with
    // 1/0 (or 1/1). A full-album verification retains its validated count.
    let completed = if total_tracks < indexed_total {
        let album = canonical_album.trim_end_matches(['/', '\\']);
        let slash_prefix = format!("{album}/");
        let backslash_prefix = format!("{album}\\");
        connection
            .query_row(
                "SELECT COUNT(DISTINCT lower(track_path)) FROM compilation_track_artwork \
                 WHERE outcome IN ('embedded-replaced','embedded-existing') \
                 AND (lower(substr(track_path,1,length(?1)))=lower(?1) \
                 OR lower(substr(track_path,1,length(?2)))=lower(?2))",
                params![slash_prefix, backslash_prefix],
                |row| row.get::<_, i64>(0),
            )
            .map_err(db_error("count completed compilation tracks"))?
            .max(0) as usize
    } else {
        completed_tracks
    }
    .min(total);
    let status = if completed == total {
        "complete"
    } else {
        "incomplete"
    };
    let now = sqlite_now(connection)?;
    connection.execute(
        "INSERT INTO compilation_album_progress(album_path, total_tracks, completed_tracks, status, updated_at, splined_version) \
         VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(album_path) DO UPDATE SET total_tracks=excluded.total_tracks, \
         completed_tracks=excluded.completed_tracks, status=excluded.status, updated_at=excluded.updated_at, splined_version=excluded.splined_version",
        params![canonical_album, total as i64, completed as i64, status, now, env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("record compilation album progress"))?;
    let artist_key = connection
        .query_row(
            "SELECT artist_key FROM albums WHERE lower(path)=lower(?)",
            [canonical_album.as_str()],
            |row| row.get::<_, String>(0),
        )
        .optional()
        .map_err(db_error("resolve compilation progress Album"))?;
    connection.execute(
        "UPDATE albums SET status=?, processed_at=CASE WHEN ?='processed' THEN ? ELSE NULL END, \
         selected_source=CASE WHEN ?='processed' THEN 'embedded-compilation' ELSE NULL END, updated_at=? WHERE lower(path)=lower(?)",
        params![if status == "complete" { "processed" } else { "incomplete" },
            if status == "complete" { "processed" } else { "incomplete" }, now,
            if status == "complete" { "processed" } else { "incomplete" }, now, canonical_album],
    ).map_err(db_error("update compilation progress Album status"))?;
    if let Some(artist_key) = artist_key {
        refresh_album_artist_aggregate(connection, &artist_key)?;
    }
    Ok(())
}

fn local_artwork_from_row(
    row: &rusqlite::Row<'_>,
    mapper: &PathMapper,
) -> rusqlite::Result<CompilationLocalArtwork> {
    let track: String = row.get(0)?;
    let album: String = row.get(1)?;
    let cover: String = row.get(6)?;
    Ok(CompilationLocalArtwork {
        track_path: PathBuf::from(mapper.to_local(&track).unwrap_or(track)),
        album_path: PathBuf::from(mapper.to_local(&album).unwrap_or(album)),
        album_title: row.get(2)?,
        album_artist: row.get(3)?,
        release_mbid: row.get(4)?,
        release_group_mbid: row.get(5)?,
        cover_path: if cover.trim().is_empty() {
            PathBuf::new()
        } else {
            PathBuf::from(mapper.to_local(&cover).unwrap_or(cover))
        },
        cover_format: row.get(7)?,
        cover_width: u32::try_from(row.get::<_, i64>(8)?).unwrap_or(0),
        cover_height: u32::try_from(row.get::<_, i64>(9)?).unwrap_or(0),
        recording_match: true,
        curated_compilation: false,
    })
}

fn normalized_artist_key(values: &[String]) -> String {
    let mut values = values
        .iter()
        .map(|value| value.trim().to_ascii_lowercase())
        .filter(|value| !value.is_empty())
        .collect::<Vec<_>>();
    values.sort();
    values.dedup();
    values.join(",")
}

fn extract_mbids(value: &str) -> Vec<String> {
    value
        .split(|character: char| {
            character.is_whitespace() || matches!(character, '\0' | ',' | ';' | '/' | '\\' | '|')
        })
        .map(str::trim)
        .filter(|part| {
            part.len() == 36
                && part
                    .chars()
                    .all(|character| character.is_ascii_hexdigit() || character == '-')
        })
        .map(str::to_ascii_lowercase)
        .collect()
}

fn is_audio_path(path: &Path) -> bool {
    path.extension()
        .and_then(|value| value.to_str())
        .is_some_and(|extension| {
            matches!(
                extension.to_ascii_lowercase().as_str(),
                "mp3" | "flac" | "m4a" | "mp4" | "ogg" | "opus" | "wav" | "aif" | "aiff"
            )
        })
}

pub fn read_runtime_cache_payload(
    config: &Config,
    cache_key: &str,
) -> Result<Option<String>, String> {
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().exists() {
        return Ok(None);
    }
    let (connection, current) = open_database_read_only(database_access.path())?;
    if current != SCHEMA_VERSION {
        return Err(incompatible_schema(current));
    }
    connection
        .query_row(
            "SELECT payload_json FROM cache_entries WHERE cache_key=?",
            [cache_key],
            |row| row.get(0),
        )
        .optional()
        .map_err(db_error("read SQLite runtime state"))
}

pub fn write_runtime_cache_payload(
    config: &Config,
    cache_key: &str,
    cache_type: &str,
    payload_json: &str,
) -> Result<(), String> {
    if config.mode == crate::config::Mode::Read {
        return Ok(());
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().exists() {
        return Err(format!(
            "SPLINED database is missing: {}",
            db_path.display()
        ));
    }
    let connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let now = sqlite_now(&connection)?;
    connection
        .execute(
            "INSERT INTO cache_entries(cache_key, cache_type, album_key, payload_json, splined_version, created_at, updated_at) \
             VALUES(?, ?, NULL, ?, ?, ?, ?) \
             ON CONFLICT(cache_key) DO UPDATE SET cache_type=excluded.cache_type, payload_json=excluded.payload_json, \
             splined_version=excluded.splined_version, updated_at=excluded.updated_at",
            params![cache_key, cache_type, payload_json, env!("CARGO_PKG_VERSION"), now, now],
        )
        .map_err(db_error("write SQLite runtime state"))?;
    Ok(())
}

fn ensure_artist_art_schema(connection: &Connection) -> Result<(), String> {
    connection
        .execute_batch(
            "CREATE TABLE IF NOT EXISTS artist_art_profiles(
                 artist_name TEXT PRIMARY KEY COLLATE NOCASE,
                 lookup_name TEXT NOT NULL DEFAULT '',
                 musicbrainz_artistid TEXT NOT NULL DEFAULT '',
                 biography TEXT NOT NULL DEFAULT '',
                 external_url TEXT NOT NULL DEFAULT '',
                 updated_at TEXT NOT NULL,
                 splined_version TEXT NOT NULL
             );
             CREATE INDEX IF NOT EXISTS idx_artist_art_profiles_mbid
             ON artist_art_profiles(musicbrainz_artistid)
             WHERE trim(musicbrainz_artistid) <> '';
             CREATE TABLE IF NOT EXISTS unknown_artist_biographies(
                 artist_identity TEXT PRIMARY KEY,
                 generated TEXT NOT NULL,
                 original TEXT NOT NULL DEFAULT '',
                 related_artist TEXT NOT NULL DEFAULT '',
                 active INTEGER NOT NULL DEFAULT 1
             );",
        )
        .map_err(db_error("initialize Artist Art SQLite authority"))
}

fn ensure_album_category_schema(connection: &Connection) -> Result<(), String> {
    connection
        .execute_batch(
            "CREATE TABLE IF NOT EXISTS album_category_overrides(
                 album_key TEXT PRIMARY KEY COLLATE NOCASE,
                 category TEXT NOT NULL CHECK(category IN (
                     'artist','various-artists','soundtracks','fallback',
                     'misc-curated','misc-undefined'
                 )),
                 updated_at TEXT NOT NULL,
                 splined_version TEXT NOT NULL,
                 FOREIGN KEY(album_key) REFERENCES albums(album_key) ON DELETE CASCADE
             );
             CREATE INDEX IF NOT EXISTS idx_album_category_overrides_category
             ON album_category_overrides(category);",
        )
        .map_err(db_error("initialize Album category SQLite authority"))
}

fn has_album_category_schema(connection: &Connection) -> Result<bool, String> {
    connection
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='album_category_overrides')",
            [],
            |row| row.get::<_, bool>(0),
        )
        .map_err(db_error("inspect Album category SQLite authority"))
}

fn supported_album_category(category: &str) -> bool {
    matches!(
        category,
        "artist"
            | "various-artists"
            | "soundtracks"
            | "fallback"
            | "misc-curated"
            | "misc-undefined"
    )
}

pub fn load_album_category_overrides(
    database_path: &str,
) -> Result<HashMap<String, String>, String> {
    let path = Path::new(database_path);
    if !path.is_file() {
        return Ok(HashMap::new());
    }
    let (connection, current) = open_database_read_only(path)?;
    if current != SCHEMA_VERSION {
        return Ok(HashMap::new());
    }
    read_album_category_overrides(&connection)
}

fn read_album_category_overrides(
    connection: &Connection,
) -> Result<HashMap<String, String>, String> {
    if !has_album_category_schema(connection)? {
        return Ok(HashMap::new());
    }
    let mut statement = connection
        .prepare("SELECT album_key,category FROM album_category_overrides")
        .map_err(db_error("prepare Album category overrides"))?;
    let rows = statement
        .query_map([], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })
        .map_err(db_error("read Album category overrides"))?;
    let mut overrides = HashMap::new();
    for row in rows {
        let (album_key, category) = row.map_err(db_error("decode Album category override"))?;
        if supported_album_category(category.trim()) {
            overrides.insert(album_key.trim().to_ascii_lowercase(), category);
        }
    }
    Ok(overrides)
}

pub fn save_album_category_override(
    config: &Config,
    album_key: &str,
    category: &str,
) -> Result<(), String> {
    let album_key = album_key.trim();
    let category = category.trim().to_ascii_lowercase();
    if album_key.is_empty() {
        return Err("Choose an Album to categorize.".to_string());
    }
    if !category.is_empty() && !supported_album_category(&category) {
        return Err("Choose a supported Album category.".to_string());
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().is_file() {
        return Err(format!(
            "SPLINED database is missing: {}",
            db_path.display()
        ));
    }
    let connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let exists = connection
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM albums WHERE lower(album_key)=lower(?1))",
            [album_key],
            |row| row.get::<_, bool>(0),
        )
        .map_err(db_error("locate Album category target"))?;
    if !exists {
        return Err("Album not found in the current SQLite catalog.".to_string());
    }
    write_album_category_override(&connection, album_key, &category)
}

fn write_album_category_override(
    connection: &Connection,
    album_key: &str,
    category: &str,
) -> Result<(), String> {
    if category.is_empty() {
        connection
            .execute(
                "DELETE FROM album_category_overrides WHERE lower(album_key)=lower(?1)",
                [album_key],
            )
            .map_err(db_error("restore automatic Album category"))?;
    } else {
        let now = sqlite_now(connection)?;
        connection
            .execute(
                "INSERT INTO album_category_overrides(album_key,category,updated_at,splined_version)
                 VALUES(?1,?2,?3,?4)
                 ON CONFLICT(album_key) DO UPDATE SET
                     category=excluded.category,
                     updated_at=excluded.updated_at,
                     splined_version=excluded.splined_version",
                params![album_key, category, now, env!("CARGO_PKG_VERSION")],
            )
            .map_err(db_error("save Album category override"))?;
    }
    Ok(())
}

pub fn sync_album_category_overrides(
    config: &Config,
    categories: &[crate::override_coordination::SharedAlbumCategory],
) -> Result<Vec<(String, String)>, String> {
    if categories.is_empty() {
        return Ok(Vec::new());
    }
    use crate::override_coordination::{matches_category_album, relative_category_folder};

    let (mut db, mapper) = runtime_connection_and_mapper(config)?;
    let tx = db.connection.transaction().map_err(db_error("start Album category sync"))?;
    let mut statement = tx.prepare(
        "SELECT a.album_key,a.path,COALESCE(a.musicbrainz_albumid,''),COALESCE(c.category,'')
         FROM albums a LEFT JOIN album_category_overrides c ON c.album_key=a.album_key",
    ).map_err(db_error("prepare the local Album category inventory"))?;
    let local = statement.query_map([], |row| {
        Ok((
            row.get::<_, String>(0)?, row.get::<_, String>(1)?,
            row.get::<_, String>(2)?, row.get::<_, String>(3)?,
        ))
    }).map_err(db_error("read the local Album category inventory"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("decode the local Album category inventory"))?;
    drop(statement);
    let mut by_folder = HashMap::new();
    let mut by_key = HashMap::new();
    for row in &local {
        by_key.insert(row.0.as_str(), row);
        if let Some(folder) = relative_category_folder(mapper.canonical_root(), &row.1) {
            by_folder.entry(folder.to_ascii_lowercase())
                .and_modify(|entry| *entry = None).or_insert(Some(row));
        }
    }
    let mut applied = Vec::new();
    for entry in categories {
        let matched = if entry.library_root.is_empty() {
            by_key.get(entry.album_key.as_str()).copied()
        } else {
            relative_category_folder(&entry.library_root, &entry.path).and_then(|folder| {
                by_folder.get(&folder.to_ascii_lowercase()).copied().flatten()
            })
        };
        let Some((album_key, path, mbid, current)) = matched else {
            continue;
        };
        if !matches_category_album(
            mapper.canonical_root(), path, mbid, &entry.library_root, &entry.path, &entry.release_mbid,
        ) {
            continue;
        }
        if current != &entry.category {
            write_album_category_override(&tx, album_key, &entry.category)?;
        }
        applied.push((album_key.clone(), entry.category.clone()));
    }
    tx.commit().map_err(db_error("commit Album category sync"))?;
    Ok(applied)
}

fn has_artist_art_schema(connection: &Connection) -> Result<bool, String> {
    connection
        .query_row(
            "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='artist_art_profiles')",
            [],
            |row| row.get::<_, bool>(0),
        )
        .map_err(db_error("inspect Artist Art SQLite authority"))
}

pub fn load_artist_art_profile(
    config: &Config,
    artist_name: &str,
    musicbrainz_id: &str,
) -> Result<Option<ArtistArtProfile>, String> {
    if artist_name.trim().is_empty() && musicbrainz_id.trim().is_empty() {
        return Ok(None);
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    if !database_access.path().is_file() {
        return Ok(None);
    }
    let (connection, current) = open_database_read_only(database_access.path())?;
    if current != SCHEMA_VERSION || !has_artist_art_schema(&connection)? {
        return Ok(None);
    }
    connection
        .query_row(
            "SELECT artist_name,lookup_name,musicbrainz_artistid,biography,external_url
             FROM artist_art_profiles
             WHERE lower(artist_name)=lower(?1)
                OR (trim(?2)<>'' AND lower(musicbrainz_artistid)=lower(?2))
             ORDER BY CASE WHEN lower(artist_name)=lower(?1) THEN 0 ELSE 1 END
             LIMIT 1",
            params![artist_name.trim(), musicbrainz_id.trim()],
            |row| {
                Ok(ArtistArtProfile {
                    artist_name: row.get(0)?,
                    lookup_name: row.get(1)?,
                    musicbrainz_id: row.get(2)?,
                    biography: row.get(3)?,
                    external_url: row.get(4)?,
                })
            },
        )
        .optional()
        .map_err(db_error("read Artist Art SQLite authority"))
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct UnknownArtistBiography {
    pub generated: String,
    pub original: String,
    pub related_artist: String,
    pub active: bool,
}

pub struct SharedArtistBiographies {
    runtime: tokio::runtime::Runtime,
    pool: sqlx::PgPool,
}

pub struct SharedArtistBiography {
    pub profile: UnknownArtistBiography,
    key: String,
    revision: String,
}

impl SharedArtistBiographies {
    pub fn connect(config: &Config) -> Result<Option<Self>, String> {
        let Some(url) = crate::override_coordination::coordination_database_url(config)? else {
            return Ok(None);
        };
        Self::connect_url(&url)
    }

    fn connect_url(url: &str) -> Result<Option<Self>, String> {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|_| "Could not start shared Artist biography access.".to_string())?;
        let pool = runtime
            .block_on(async {
                let pool = sqlx::postgres::PgPoolOptions::new()
                    .max_connections(1)
                    .acquire_timeout(Duration::from_secs(2))
                    .connect(url)
                    .await?;
                let available: bool = sqlx::query_scalar(
                    "SELECT to_regclass('unknown_artist_biographies') IS NOT NULL",
                )
                .fetch_one(&pool)
                .await?;
                Ok::<_, sqlx::Error>(available.then_some(pool))
            })
            .map_err(|_| "Shared Artist biography storage is unavailable.".to_string())?;
        Ok(pool.map(|pool| Self { runtime, pool }))
    }

    pub fn load(
        &self,
        artist: &str,
        mbid: &str,
    ) -> Result<Option<SharedArtistBiography>, String> {
        use sqlx::Row;

        let identity = artist_projection_identity(artist);
        let key = shared_artist_biography_key(artist);
        let credit = projected_biography_credit_key(artist);
        let owners = [artist_key(artist, mbid), artist_key(artist, "")];
        let rows = self.runtime.block_on(
            sqlx::query(
                "SELECT b.selection_id,b.xmin::text AS revision,b.generated,b.original,b.related_artist_name,b.active,a.artist_name
                 FROM unknown_artist_biographies b LEFT JOIN artists a ON a.artist_key=b.selection_id
                 WHERE b.selection_id IN ($1,$2,$3,$4)
                 ORDER BY CASE b.selection_id WHEN $1 THEN 0 WHEN $2 THEN 1 WHEN $3 THEN 2 ELSE 3 END",
            ).bind(&key).bind(&credit).bind(&owners[0]).bind(&owners[1]).fetch_all(&self.pool),
        ).map_err(|_| "Could not read the shared Artist biography.".to_string())?;
        Ok(rows.into_iter().find_map(|row| {
            let selection_id: String = row.get("selection_id");
            let owner: Option<String> = row.get("artist_name");
            (selection_id == key
                || selection_id == credit
                || owner.is_some_and(|owner| artist_projection_identity(&owner) == identity))
            .then(|| {
                SharedArtistBiography {
                    key: selection_id,
                    revision: row.get("revision"),
                    profile: UnknownArtistBiography {
                        generated: row.get("generated"),
                        original: row.get("original"),
                        related_artist: row.get("related_artist_name"),
                        active: row.get("active"),
                    },
                }
            })
        }))
    }

    pub fn save(
        &self,
        artist: &str,
        before: Option<&SharedArtistBiography>,
        profile: &UnknownArtistBiography,
        related_mbid: &str,
    ) -> Result<bool, String> {
        let related_id = if profile.related_artist.is_empty() {
            String::new()
        } else {
            artist_key(&profile.related_artist, related_mbid)
        };
        let canonical = shared_artist_biography_key(artist);
        let key = before.map_or(canonical.as_str(), |row| row.key.as_str());
        self.runtime.block_on(async {
            let mut transaction = self.pool.begin().await?;
            lock_shared_biography(&mut transaction, &canonical).await?;
            let saved = if let Some(before) = before {
                sqlx::query(
                    "UPDATE unknown_artist_biographies SET generated=$2,
                     original=CASE WHEN active THEN original ELSE $3 END,
                     related_artist_id=$4,related_artist_name=$5,active=TRUE
                     WHERE selection_id=$1 AND xmin::text=$6
                     AND ($1=$7 OR NOT EXISTS(
                         SELECT 1 FROM unknown_artist_biographies WHERE selection_id=$7
                     ))",
                ).bind(key).bind(&profile.generated).bind(&profile.original).bind(&related_id)
                    .bind(&profile.related_artist).bind(&before.revision).bind(&canonical)
                    .execute(&mut *transaction).await?
            } else {
                sqlx::query(
            "INSERT INTO unknown_artist_biographies(selection_id,generated,original,related_artist_id,related_artist_name)
             VALUES($1,$2,$3,$4,$5)
             ON CONFLICT(selection_id) DO NOTHING",
                ).bind(key).bind(&profile.generated).bind(&profile.original).bind(&related_id)
                    .bind(&profile.related_artist).execute(&mut *transaction).await?
            };
            transaction.commit().await?;
            Ok::<_, sqlx::Error>(saved.rows_affected() == 1)
        }).map_err(|_| "Could not save the shared Artist biography.".to_string())
    }

    pub fn restore(
        &self,
        artist: &str,
        before: &SharedArtistBiography,
        replacement: &str,
    ) -> Result<Option<UnknownArtistBiography>, String> {
        let profile = &before.profile;
        let biography = if !profile.active || profile.original.trim().is_empty() {
            replacement
        } else {
            &profile.original
        };
        if biography.trim().is_empty() {
            return Ok(None);
        }
        let canonical = shared_artist_biography_key(artist);
        let updated = self.runtime.block_on(async {
                let mut transaction = self.pool.begin().await?;
                lock_shared_biography(&mut transaction, &canonical).await?;
                let updated =
                sqlx::query(
                    "UPDATE unknown_artist_biographies SET active=FALSE,original=$1
                     WHERE selection_id=$2 AND xmin::text=$3
                     AND ($2=$4 OR NOT EXISTS(
                         SELECT 1 FROM unknown_artist_biographies WHERE selection_id=$4
                     ))",
                )
                .bind(biography)
                .bind(&before.key)
                .bind(&before.revision)
                .bind(&canonical)
                .execute(&mut *transaction).await?;
                transaction.commit().await?;
                Ok::<_, sqlx::Error>(updated)
            })
            .map_err(|_| "Could not restore the shared Artist biography.".to_string())?;
        Ok(
            (updated.rows_affected() == 1).then(|| UnknownArtistBiography {
                original: biography.to_string(),
                active: false,
                ..profile.clone()
            }),
        )
    }
}

// Share the same short transaction lock with WebGUI to serialize absent rows
// and legacy aliases. Never hold it across a provider request.
async fn lock_shared_biography(
    connection: &mut sqlx::PgConnection,
    canonical: &str,
) -> Result<(), sqlx::Error> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))")
        .bind(canonical)
        .execute(connection)
        .await?;
    Ok(())
}

pub fn shared_artist_biography_key(artist: &str) -> String {
    format!("biography:{}", artist_projection_identity(artist))
}

fn projected_biography_credit_key(artist: &str) -> String {
    let digest = Sha256::digest(artist_projection_identity(artist).as_bytes());
    format!("credit:{}", hex_bytes(&digest[..16]))
}

fn biography_database_access(config: &Config) -> Result<DatabasePathAccess, String> {
    DatabasePathAccess::new(
        &database_path(&config.scan.cache_dir),
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )
}

/// Explicit maintenance uses the normal SQLite path, mapping and client lock.
/// Opening a maintenance connection does not run any catalog migrations.
pub(crate) fn with_storage_maintenance_database<T>(
    config: &Config,
    write: bool,
    action: impl FnOnce(&mut Connection) -> Result<T, String>,
) -> Result<T, String> {
    let database = DatabasePathAccess::new(
        &database_path(&config.scan.cache_dir),
        config.scan.sqlite_shared,
        write && config.scan.windows_client_lock,
    )?;
    let flags = if write {
        rusqlite::OpenFlags::SQLITE_OPEN_READ_WRITE
    } else {
        rusqlite::OpenFlags::SQLITE_OPEN_READ_ONLY
    };
    let mut connection = Connection::open_with_flags(database.path(), flags)
        .map_err(db_error("open SQLite storage-maintenance connection"))?;
    connection.busy_timeout(Duration::from_secs(30))
        .map_err(db_error("configure SQLite maintenance timeout"))?;
    action(&mut connection)
}

pub fn load_unknown_artist_biography(
    config: &Config,
    artist: &str,
) -> Result<Option<UnknownArtistBiography>, String> {
    let access = biography_database_access(config)?;
    if !access.path().is_file() {
        return Ok(None);
    }
    let (connection, current) = open_database_read_only(access.path())?;
    let has_table: bool = connection.query_row(
        "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='unknown_artist_biographies')",
        [],
        |row| row.get(0),
    ).map_err(db_error("check SQLite biography storage"))?;
    if current != SCHEMA_VERSION || !has_table {
        return Ok(None);
    }
    connection.query_row(
        "SELECT generated,original,related_artist,active FROM unknown_artist_biographies WHERE artist_identity=?1",
        [artist_projection_identity(artist)],
        |row| Ok(UnknownArtistBiography {
            generated: row.get(0)?, original: row.get(1)?, related_artist: row.get(2)?, active: row.get(3)?,
        }),
    ).optional().map_err(db_error("read Unknown Artist biography"))
}

pub fn save_unknown_artist_biography(
    config: &Config,
    artist: &str,
    profile: &UnknownArtistBiography,
) -> Result<(), String> {
    let access = biography_database_access(config)?;
    let connection = open_database(access.path(), config.scan.sqlite_shared)?;
    connection.execute(
        "INSERT INTO unknown_artist_biographies(artist_identity,generated,original,related_artist)
         VALUES(?1,?2,?3,?4)
         ON CONFLICT(artist_identity) DO UPDATE SET generated=excluded.generated,
         original=CASE WHEN unknown_artist_biographies.active THEN unknown_artist_biographies.original ELSE excluded.original END,
         related_artist=excluded.related_artist,active=1",
        params![artist_projection_identity(artist), profile.generated, profile.original, profile.related_artist],
    ).map_err(db_error("save Unknown Artist biography"))?;
    Ok(())
}

pub fn restore_unknown_artist_biography(
    config: &Config,
    artist: &str,
    profile: &UnknownArtistBiography,
    replacement: &str,
) -> Result<Option<UnknownArtistBiography>, String> {
    let biography = if profile.original.trim().is_empty() {
        replacement
    } else {
        &profile.original
    };
    if !profile.active || biography.trim().is_empty() {
        return Ok(None);
    }
    let access = biography_database_access(config)?;
    let connection = open_database(access.path(), config.scan.sqlite_shared)?;
    let updated = connection
        .execute(
            "UPDATE unknown_artist_biographies SET active=0,original=?1
         WHERE artist_identity=?2 AND active=1 AND generated=?3 AND original=?4",
            params![
                biography,
                artist_projection_identity(artist),
                profile.generated,
                profile.original
            ],
        )
        .map_err(db_error("restore Artist biography"))?;
    Ok((updated == 1).then(|| UnknownArtistBiography {
        original: biography.to_string(),
        active: false,
        ..profile.clone()
    }))
}

pub fn save_artist_art_identity(
    config: &Config,
    artist_name: &str,
    lookup_name: &str,
    musicbrainz_id: &str,
    biography: &str,
    external_url: &str,
) -> Result<(), String> {
    if artist_name.trim().is_empty() {
        return Err("Artist Art identity requires an Artist name.".to_string());
    }
    let db_path = database_path(&config.scan.cache_dir);
    let database_access = DatabasePathAccess::new(
        &db_path,
        config.scan.sqlite_shared,
        config.scan.windows_client_lock,
    )?;
    let connection = open_database(database_access.path(), config.scan.sqlite_shared)?;
    let now = sqlite_now(&connection)?;
    connection
        .execute(
            "INSERT INTO artist_art_profiles(
                 artist_name,lookup_name,musicbrainz_artistid,biography,external_url,updated_at,splined_version
             ) VALUES(?1,?2,?3,?4,?5,?6,?7)
             ON CONFLICT(artist_name) DO UPDATE SET
                 lookup_name=excluded.lookup_name,
                 musicbrainz_artistid=excluded.musicbrainz_artistid,
                 biography=CASE WHEN trim(excluded.biography)<>'' THEN excluded.biography ELSE artist_art_profiles.biography END,
                 external_url=CASE WHEN trim(excluded.external_url)<>'' THEN excluded.external_url ELSE artist_art_profiles.external_url END,
                 updated_at=excluded.updated_at,
                 splined_version=excluded.splined_version",
            params![
                artist_name.trim(),
                lookup_name.trim(),
                musicbrainz_id.trim().to_ascii_lowercase(),
                biography.trim(),
                external_url.trim(),
                now,
                env!("CARGO_PKG_VERSION"),
            ],
        )
        .map_err(db_error("save Artist Art identity"))?;
    Ok(())
}

fn open_database(path: &Path, shared: bool) -> Result<Connection, String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|error| {
            format!(
                "Unable to create SPLINED cache directory {}: {error}",
                parent.display()
            )
        })?;
    }
    let mut connection = Connection::open(path).map_err(|error| {
        format!(
            "Unable to open SPLINED database {}: {error}",
            path.display()
        )
    })?;
    attach_sql_trace(&mut connection, path)?;
    database_audit::attach(&mut connection);
    connection
        .busy_timeout(Duration::from_secs(30))
        .map_err(db_error("configure SQLite busy timeout"))?;
    let current: i64 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(db_error("read SQLite schema version"))?;
    if current == LEGACY_SCHEMA_VERSION {
        return Err(schema_upgrade_required(current));
    }
    if current != 0 && current != SCHEMA_VERSION {
        return Err(incompatible_schema(current));
    }
    connection
        .pragma_update(None, "foreign_keys", "ON")
        .map_err(db_error("enable SQLite foreign keys"))?;
    let journal = if shared { "delete" } else { "wal" };
    let mut actual_journal: String = connection
        .pragma_query_value(None, "journal_mode", |row| row.get(0))
        .map_err(db_error("read SQLite journal mode"))?;
    if !actual_journal.eq_ignore_ascii_case(journal) {
        connection
            .pragma_update(None, "journal_mode", journal)
            .map_err(db_error("configure SQLite journal mode"))?;
        actual_journal = connection
            .pragma_query_value(None, "journal_mode", |row| row.get(0))
            .map_err(db_error("verify SQLite journal mode"))?;
    }
    if !actual_journal.eq_ignore_ascii_case(journal) {
        return Err(format!(
            "SPLINED SQLite journal mode did not activate: expected {journal}, received {actual_journal}."
        ));
    }
    connection
        .pragma_update(None, "synchronous", if shared { "FULL" } else { "NORMAL" })
        .map_err(db_error("configure SQLite synchronization"))?;
    if current == 0 {
        connection
            .execute_batch(SCHEMA)
            .map_err(db_error("apply shared schema"))?;
        initialize_catalog_coordinator(&connection)?;
        connection
            .pragma_update(None, "user_version", SCHEMA_VERSION)
            .map_err(db_error("set SQLite schema version"))?;
    }
    ensure_sqlite_schema(&connection)?;
    ensure_artist_art_schema(&connection)?;
    ensure_album_category_schema(&connection)?;
    repair_cover_only_processed_statuses(&connection)?;
    Ok(connection)
}

fn initialize_catalog_coordinator(connection: &Connection) -> Result<(), String> {
    let now = sqlite_now(connection)?;
    let album_count = connection
        .query_row("SELECT count(*) FROM albums", [], |row| {
            row.get::<_, i64>(0)
        })
        .map_err(db_error("count Albums for coordinator migration"))?;
    connection
        .execute(
            "INSERT OR IGNORE INTO catalog_index_state(singleton,catalog_state,updated_at) VALUES(1,?1,?2)",
            params![if album_count > 0 { "ready" } else { "initializing" }, now],
        )
        .map_err(db_error("initialize Catalog Index Coordinator state"))?;
    if album_count > 0 {
        let library_root = read_signature(connection)?
            .and_then(|value| {
                value
                    .get("library_root")
                    .and_then(Value::as_str)
                    .map(str::to_string)
            })
            .unwrap_or_default();
        connection
            .execute(
                "INSERT OR IGNORE INTO catalog_generations(
                     generation_id,backend,mode,state,library_root,owner_token,lease_expires_at,
                     discovered_albums,completed_albums,changed_albums,unchanged_albums,
                     phase,created_at,updated_at,published_at
                 ) VALUES('legacy-pre-coordinator','sqlite','initial','published',?1,'','',?2,?2,?2,0,'published',?3,?3,?3)",
                params![library_root, album_count, now],
            )
            .map_err(db_error("record pre-coordinator published generation"))?;
        connection
            .execute(
                "UPDATE catalog_index_state SET active_generation_id='legacy-pre-coordinator',catalog_state='ready',updated_at=?1 WHERE singleton=1 AND active_generation_id=''",
                [&now],
            )
            .map_err(db_error("publish pre-coordinator generation marker"))?;
    }
    Ok(())
}

fn open_database_read_only(path: &Path) -> Result<(Connection, i64), String> {
    let connection = open_read_only_connection(path)?;
    connection
        .busy_timeout(Duration::from_secs(30))
        .map_err(db_error("configure SQLite read timeout"))?;
    let current = match connection.pragma_query_value(None, "user_version", |row| row.get(0)) {
        Ok(current) => current,
        Err(error) if sqlite_read_only_error(&error) => {
            // A process stopped during a rollback-journal transaction can
            // leave a hot journal. SQLite must briefly open read/write to
            // roll that transaction back before normal read-only hydration.
            drop(connection);
            recover_interrupted_transaction(path)?;
            let recovered = open_read_only_connection(path)?;
            recovered
                .busy_timeout(Duration::from_secs(30))
                .map_err(db_error("configure recovered SQLite read timeout"))?;
            let current = recovered
                .pragma_query_value(None, "user_version", |row| row.get(0))
                .map_err(db_error("read recovered SQLite schema version"))?;
            return Ok((recovered, current));
        }
        Err(error) => return Err(db_error("read SQLite schema version")(error)),
    };
    Ok((connection, current))
}

fn open_read_only_connection(path: &Path) -> Result<Connection, String> {
    let mut connection = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_ONLY)
        .map_err(|error| {
            format!(
                "Unable to open existing SPLINED database read-only {}: {error}",
                path.display()
            )
        })?;
    attach_sql_trace(&mut connection, path)?;
    database_audit::attach(&mut connection);
    Ok(connection)
}

fn sqlite_read_only_error(error: &rusqlite::Error) -> bool {
    matches!(
        error,
        rusqlite::Error::SqliteFailure(details, _) if details.code == ErrorCode::ReadOnly
    )
}

fn recover_interrupted_transaction(path: &Path) -> Result<(), String> {
    let mut connection = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)
        .map_err(|error| {
            format!(
                "Unable to recover interrupted SPLINED database transaction {}: {error}",
                path.display()
            )
        })?;
    attach_sql_trace(&mut connection, path)?;
    connection
        .busy_timeout(Duration::from_secs(30))
        .map_err(db_error("configure SQLite recovery timeout"))?;
    let current: i64 = connection
        .pragma_query_value(None, "user_version", |row| row.get(0))
        .map_err(db_error("recover interrupted SQLite transaction"))?;
    if current != SCHEMA_VERSION {
        return Err(incompatible_schema(current));
    }
    Ok(())
}

fn incompatible_schema(current: i64) -> String {
    format!(
        "SPLINED database schema v{current} is incompatible with required v{SCHEMA_VERSION}; the database was not changed."
    )
}

fn schema_upgrade_required(current: i64) -> String {
    format!(
        "SPLINED database schema v{current} requires the prepared one-way upgrade to v{SCHEMA_VERSION}; restart SPLINED and use the Back Up & Upgrade screen. The database was not changed."
    )
}

fn read_signature(connection: &Connection) -> Result<Option<Value>, String> {
    let text = connection
        .query_row(
            "SELECT signature_json FROM picker_inventory WHERE inventory_key=?",
            [INVENTORY_KEY],
            |row| row.get::<_, String>(0),
        )
        .optional()
        .map_err(db_error("read media-index signature"))?;
    text.map(|value| {
        serde_json::from_str(&value)
            .map_err(|error| format!("SPLINED media-index signature is invalid JSON: {error}"))
    })
    .transpose()
}

fn expected_signature(config: &Config, canonical_root: &str) -> Value {
    let mut ignored = config
        .library
        .ignored_subs
        .iter()
        .map(|value| casefold(value))
        .collect::<Vec<_>>();
    ignored.sort();
    json!({
        "schema_version": SCHEMA_VERSION,
        "library_root": canonical_root,
        "ignored_subs": ignored,
        "cover_name": casefold(&config.output.file_name),
        "artist_separator_regex": config.scan.artist_separator_regex,
    })
}

fn validate_signature(config: &Config, saved: Option<&Value>) -> Result<(), String> {
    validate_signature_fields(config, saved, true)
}

fn validate_signature_fields(
    config: &Config,
    saved: Option<&Value>,
    check_separator: bool,
) -> Result<(), String> {
    let Some(saved) = saved else {
        return Ok(());
    };
    let canonical_root = saved
        .get("library_root")
        .and_then(Value::as_str)
        .ok_or_else(|| "SPLINED database signature is missing library_root.".to_string())?;
    let expected = expected_signature(config, canonical_root);
    // A shared database's first publisher defines its inventory. Another
    // client maps its local library root onto that canonical inventory and
    // must not impose its own scan exclusions or cover filename.
    let fields: &[&str] = if config.scan.sqlite_shared {
        &["schema_version", "artist_separator_regex"]
    } else {
        &[
            "schema_version",
            "ignored_subs",
            "cover_name",
            "artist_separator_regex",
        ]
    };
    for field in fields {
        if *field == "artist_separator_regex" && !check_separator {
            continue;
        }
        let values_match = if *field == "schema_version" {
            saved
                .get(field)
                .and_then(Value::as_i64)
                .is_some_and(|version| {
                    version == SCHEMA_VERSION || version == LEGACY_SCHEMA_VERSION
                })
        } else if *field == "artist_separator_regex" {
            saved
                .get(field)
                .and_then(Value::as_str)
                .unwrap_or(crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX)
                == expected
                    .get(field)
                    .and_then(Value::as_str)
                    .unwrap_or_default()
        } else {
            saved.get(field) == expected.get(field)
        };
        if !values_match {
            if *field == "artist_separator_regex" {
                return Err(
                    "Artist separator settings changed. Reset the SQLite Database, then use Refresh DB so every Artist identity is rebuilt with one rule."
                        .to_string(),
                );
            }
            let authority = if config.scan.sqlite_shared {
                "shared"
            } else {
                "local"
            };
            return Err(format!(
                "SPLINED {authority} database is incompatible for {field}; the database was not rebuilt or modified. Use Refresh DB from the Windows client that owns this media view."
            ));
        }
    }
    Ok(())
}

fn published_track_credit_index_version(connection: &Connection) -> i64 {
    connection
        .query_row(
            "SELECT details_json FROM db_maintenance_state WHERE action_name='media-index-refresh'",
            [],
            |row| row.get::<_, String>(0),
        )
        .optional()
        .ok()
        .flatten()
        .and_then(|details| serde_json::from_str::<Value>(&details).ok())
        .and_then(|details| details["track_credit_index_version"].as_i64())
        .unwrap_or(0)
}

fn report_catalog_progress(
    connection: &Connection,
    progress: &mut Option<&mut dyn FnMut(CatalogIndexStatus) -> bool>,
) -> Result<bool, String> {
    let Some(callback) = progress.as_deref_mut() else {
        return Ok(true);
    };
    Ok(callback(catalog_index_status(connection)?))
}

fn rebuild_index(
    connection: &mut Connection,
    config: &Config,
    mapper: &PathMapper,
    reason: &str,
    progress: Option<&mut dyn FnMut(CatalogIndexStatus) -> bool>,
) -> Result<(), String> {
    let mode = if reason == "initial-build" {
        "initial"
    } else if reason == "incremental-refresh" {
        "incremental"
    } else {
        "full"
    };
    let lease = claim_generation(connection, mode, mapper.canonical_root())?;
    let outcome = rebuild_index_generation(connection, config, mapper, reason, &lease, progress);
    if let Err(error) = &outcome {
        let terminal = if error == CATALOG_INDEX_CANCELLED {
            "cancelled"
        } else {
            "failed"
        };
        let _ = mark_terminal(connection, &lease, terminal, error);
    }
    outcome
}

#[allow(clippy::too_many_lines)]
fn rebuild_index_generation(
    connection: &mut Connection,
    config: &Config,
    mapper: &PathMapper,
    reason: &str,
    lease: &CatalogGenerationLease,
    mut progress: Option<&mut dyn FnMut(CatalogIndexStatus) -> bool>,
) -> Result<(), String> {
    let generation_started = Instant::now();
    let artist_separator = Regex::new(&config.scan.artist_separator_regex)
        .map_err(|error| format!("Artist separator Regex is invalid: {error}"))?;
    let refresh_track_credits =
        published_track_credit_index_version(connection) < TRACK_CREDIT_INDEX_VERSION;
    let completion_history = load_completion_history(config);
    let sources = resolve_sources(&config.sources, &config.source_policies, None, None, &[])
        .unwrap_or_else(|_| config.sources.cover_sources.clone());
    let now = sqlite_now(connection)?;
    let incremental_refresh = lease.mode == "incremental";
    let mut tag_reads = 0_i64;
    let mut tag_reuses = 0_i64;
    let mut track_tag_reads = 0_i64;
    let mut track_tag_reuses = 0_i64;
    let mut deferred_large_albums = 0_i64;
    let mut batch_controller = AdaptiveBatchController::from_database(
        connection,
        config.scan.index_batch_adaptive,
        config.scan.index_batch_size,
    )?;
    let mut staged_batch = Vec::with_capacity(batch_controller.current_size());
    let mut staged_payload_bytes = 0_u64;
    let mut batch_started = Instant::now();
    let mut claimed_moved_keys = HashSet::<String>::new();
    let mut checkpoint_duration = Duration::ZERO;
    let mut checkpoint_commits = 0_u64;
    let reusable = reusable_checkpoints(connection, lease)?
        .into_iter()
        .map(|(path, signature)| (casefold(&path), signature))
        .collect::<HashMap<_, _>>();
    let mut reusable_batch = Vec::with_capacity(batch_controller.current_size());
    let mut reusable_batch_started = Instant::now();

    if !report_catalog_progress(connection, &mut progress)? {
        return Err(CATALOG_INDEX_CANCELLED.to_string());
    }

    let walk_started = Instant::now();
    walk_album_directories_prioritized(
        Path::new(mapper.local_root()),
        &config.library.ignored_subs,
        config.scan.index_large_album_track_threshold,
        |album| {
            if config.scan.index_large_album_track_threshold > 0
                && album.audio_files.len() >= config.scan.index_large_album_track_threshold
            {
                deferred_large_albums += 1;
            }
            let representative = album.audio_files.first().ok_or_else(|| {
                format!(
                    "Album has no representative track: {}",
                    album.path.display()
                )
            })?;
            let track_inventory = album_track_inventory(&album, mapper)?;
            let representative_inventory = track_inventory.first().ok_or_else(|| {
                format!(
                    "Album has no representative inventory: {}",
                    album.path.display()
                )
            })?;
            let canonical_path = mapper.to_canonical(&album.path.to_string_lossy())?;
            let canonical_representative = representative_inventory.canonical_path.clone();
            let size = i64::try_from(representative_inventory.size).unwrap_or(i64::MAX);
            let mtime = representative_inventory.mtime_ns;
            let inventory_fingerprint =
                fallback_album_inventory_fingerprint_from_facts(&track_inventory, mapper);
            let artwork_inventory_signature =
                album_artwork_inventory_signature(&album.path, &config.output.file_name)?;
            let inventory_signature = short_hash(&format!(
                "{}\0{}\0{}\0{}\0{}",
                inventory_fingerprint,
                artwork_inventory_signature,
                casefold(&config.output.file_name),
                config.scan.artist_separator_regex,
                TRACK_CREDIT_INDEX_VERSION
            ));
            let (total_size, newest_mtime_ns) =
                track_inventory
                    .iter()
                    .fold((0_i64, 0_i64), |(total, newest), fact| {
                        (
                            total.saturating_add(i64::try_from(fact.size).unwrap_or(i64::MAX)),
                            newest.max(fact.mtime_ns),
                        )
                    });

            if reusable
                .get(&casefold(&canonical_path))
                .is_some_and(|saved| saved == &inventory_signature)
            {
                if reusable_batch.is_empty() {
                    reusable_batch_started = Instant::now();
                }
                reusable_batch.push(canonical_path);
                if batch_controller.should_checkpoint_lightweight(
                    reusable_batch.len(),
                    reusable_batch_started.elapsed(),
                ) {
                    let checkpoint_started = Instant::now();
                    touch_reusable_checkpoints(connection, lease, &reusable_batch)?;
                    checkpoint_duration += checkpoint_started.elapsed();
                    checkpoint_commits += 1;
                    reusable_batch.clear();
                }
                if !report_catalog_progress(connection, &mut progress)? {
                    return Err(CATALOG_INDEX_CANCELLED.to_string());
                }
                return Ok(());
            }

            let prior_at_path = existing_album_at_path(connection, &canonical_path)?;
            let moved_prior = if prior_at_path.is_none() {
                existing_moved_album(
                    connection,
                    mapper,
                    &canonical_path,
                    &artwork_inventory_signature,
                    album.audio_files.len() as i64,
                    total_size,
                    newest_mtime_ns,
                    &mut claimed_moved_keys,
                )?
            } else {
                None
            };
            let prior_from_move = moved_prior.is_some();
            let prior = prior_at_path.or(moved_prior);
            let published_inventory_signature = connection
                .query_row(
                    "SELECT inventory_signature FROM catalog_change_manifest
                     WHERE lower(album_path)=lower(?1)",
                    [&canonical_path],
                    |row| row.get::<_, String>(0),
                )
                .optional()
                .map_err(db_error("read published Album checkpoint signature"))?;
            let prior_fallback = prior
                .as_ref()
                .is_some_and(|value| value.album_mbid.trim().is_empty());
            let history =
                album_history_status(&completion_history, &album, config, &sources, unix_now());
            let exact_published_evidence =
                published_inventory_signature.as_ref() == Some(&inventory_signature);
            let full_can_reuse = exact_published_evidence
                && history.state == AlbumHistoryState::New
                && prior.as_ref().is_some_and(|value| value.status == retained_album_status(value));
            if (incremental_refresh || full_can_reuse)
                && !refresh_track_credits
                && prior.as_ref().is_some_and(|value| {
                    value.track_count == album.audio_files.len() as i64
                        && representative_unchanged(value, &canonical_representative, size, mtime)
                        && published_inventory_signature
                            .as_ref()
                            .is_none_or(|saved| saved == &inventory_signature)
                        && (value.inventory_fingerprint == inventory_fingerprint
                            || (!value.inventory_fingerprint.contains(':')
                                && prior_fallback
                                && inventory_fingerprint
                                    .strip_prefix(TRACK_INVENTORY_PREFIX)
                                    .is_some_and(|fingerprint| {
                                        fingerprint == value.inventory_fingerprint
                                    })))
                })
            {
                let prior = prior.as_ref().expect("checked prior Album");
                tag_reuses += 1;
                track_tag_reuses += album.audio_files.len() as i64;
                staged_batch.push(StagedAlbumCheckpoint {
                    album_path: canonical_path,
                    album_key: prior.album_key.clone(),
                    artist_key: prior.artist_key.clone(),
                    inventory_signature,
                    artwork_signature: artwork_inventory_signature,
                    tag_signature: prior.tag_signature.clone(),
                    track_count: album.audio_files.len() as i64,
                    total_size,
                    newest_mtime_ns,
                    disposition: "unchanged".to_string(),
                    artist_payload_json: None,
                    album_payload_json: None,
                    tracks_payload_json: None,
                    review_payload_json: None,
                    error: String::new(),
                });
                staged_payload_bytes +=
                    checkpoint_payload_bytes(&staged_batch[staged_batch.len().saturating_sub(1)..]);
                let should_checkpoint = if staged_batch
                    .iter()
                    .all(|album| album.disposition == "unchanged")
                {
                    batch_controller.should_checkpoint_lightweight(
                        staged_batch.len(),
                        batch_started.elapsed(),
                    )
                } else {
                    batch_controller.should_checkpoint(staged_batch.len(), staged_payload_bytes)
                };
                if should_checkpoint {
                    let payload_bytes = staged_payload_bytes;
                    let batch_tracks = staged_batch
                        .iter()
                        .map(|row| row.track_count.max(0) as u64)
                        .sum();
                    let processing_duration = batch_started.elapsed();
                    let checkpoint_started = Instant::now();
                    stage_albums(connection, lease, &staged_batch)?;
                    let checkpoint_elapsed = checkpoint_started.elapsed();
                    checkpoint_duration += checkpoint_elapsed;
                    checkpoint_commits += 1;
                    // Native refresh excludes active scan/embedding work before
                    // entry, so concurrent interactive pressure is false by
                    // contract. The controller still models it for independent
                    // policy tests and any future scheduler integration.
                    batch_controller.observe_checkpoint(
                        staged_batch.len(),
                        batch_tracks,
                        payload_bytes,
                        processing_duration,
                        checkpoint_elapsed,
                        false,
                    );
                    staged_batch.clear();
                    staged_payload_bytes = 0;
                    batch_started = Instant::now();
                }
                if !report_catalog_progress(connection, &mut progress)? {
                    return Err(CATALOG_INDEX_CANCELLED.to_string());
                }
                return Ok(());
            }

            let reuse = prior.as_ref().is_some_and(|value| {
                representative_unchanged(value, &canonical_representative, size, mtime)
            });
            let (tags, prior_key, prior_status, representative_evidence) =
                if let Some(prior) = prior.as_ref().filter(|_| reuse) {
                    tag_reuses += 1;
                    (
                        AlbumIndexTags {
                            album: prior.album_name.clone(),
                            album_artist: prior.artist_name.clone(),
                            track_artist: String::new(),
                            artist_sort: prior.artist_sort.clone(),
                            album_sort: prior.album_sort.clone(),
                            musicbrainz_album_id: prior.album_mbid.clone(),
                            musicbrainz_release_group_id: prior.release_group_mbid.clone(),
                            musicbrainz_album_artist_id: prior.artist_mbid.clone(),
                            year: prior.release_year.clone(),
                            compilation: prior.compilation,
                        },
                        Some(prior.album_key.clone()),
                        Some(prior.clone()),
                        None,
                    )
                } else {
                    tag_reads += 1;
                    let (album_tags, track_evidence) =
                        read_album_index_tags_and_track_evidence(representative)
                            .unwrap_or_else(|_| (AlbumIndexTags::default(), None));
                    (
                        album_tags,
                        prior_from_move
                            .then(|| prior.as_ref().map(|value| value.album_key.clone()))
                            .flatten(),
                        prior.clone(),
                        track_evidence,
                    )
                };
            let physical_artist = physical_artist_name(mapper.local_root(), &album.path);
            let artist_name = nonempty(tags.owner_name(), &physical_artist);
            let album_name = nonempty(
                &tags.album,
                album
                    .path
                    .file_name()
                    .and_then(|value| value.to_str())
                    .unwrap_or("Unknown Album"),
            );
            let artist_key = prior_status.as_ref().filter(|_| reuse).map_or_else(
                || artist_key(&artist_name, &tags.musicbrainz_album_artist_id),
                |prior| prior.artist_key.clone(),
            );
            let base_key = album_key(&artist_key, &album_name, &tags);
            let mut logical_key = prior_key
                .filter(|value| reuse || value == &base_key || value.starts_with(&(base_key.clone() + ":copy:")))
                .unwrap_or(base_key.clone());
            let staged_path = staged_batch
                .iter()
                .find(|staged| staged.album_key.eq_ignore_ascii_case(&logical_key))
                .map(|staged| staged.album_path.clone())
                .or(connection
                    .query_row(
                        "SELECT album_path FROM catalog_generation_albums
                             WHERE generation_id=?1 AND scan_token=?2
                               AND lower(album_key)=lower(?3) LIMIT 1",
                        params![lease.generation_id, lease.scan_token, logical_key],
                        |row| row.get::<_, String>(0),
                    )
                    .optional()
                    .map_err(db_error("check staged duplicate Album identity"))?);
            if staged_path
                .as_ref()
                .is_some_and(|path| !path.eq_ignore_ascii_case(&canonical_path))
            {
                logical_key = format!(
                    "{base_key}:copy:{}",
                    short_hash(relative_text(&canonical_path, mapper.canonical_root()))
                );
            }
            let previous = prior_status
                .clone()
                .or(existing_album_by_key(connection, &logical_key)?);
            let cover = inspect_cover(
                &album,
                &config.output.file_name,
                mapper,
                tags.musicbrainz_album_id.trim().is_empty(),
            )?;
            let (status, processed_at, bypassed, timeout_until) = match history.state {
                AlbumHistoryState::Bypassed => (
                    "bypassed".to_string(),
                    history.completed_at_unix.map(|value| value.to_string()),
                    true,
                    None,
                ),
                AlbumHistoryState::TimeoutActive => (
                    "timeout".to_string(),
                    history.completed_at_unix.map(|value| value.to_string()),
                    false,
                    history.eligible_at_unix.map(|value| value.to_string()),
                ),
                AlbumHistoryState::Processed => (
                    "processed".to_string(),
                    history.completed_at_unix.map(|value| value.to_string()),
                    false,
                    None,
                ),
                AlbumHistoryState::New => previous
                    .as_ref()
                    .map(|value| {
                        (
                            retained_album_status(value),
                            value.processed_at.clone(),
                            value.bypassed,
                            value.timeout_until.clone(),
                        )
                    })
                    .unwrap_or_else(|| ("unprocessed".to_string(), None, false, None)),
            };
            let tag_signature = if reuse {
                prior_status
                    .as_ref()
                    .map(|value| value.tag_signature.clone())
                    .unwrap_or_default()
            } else {
                tag_hash(&tags)
            };
            let prior_tracks = if let Some(previous) = previous.as_ref() {
                existing_tracks_for_album(connection, &previous.album_key)?
            } else {
                HashMap::new()
            };
            let representative_seeded = representative_evidence.is_some();
            let evidence_paths = album
                .audio_files
                .iter()
                .zip(&track_inventory)
                .filter_map(|(track_path, track_fact)| {
                    let file_size = i64::try_from(track_fact.size).unwrap_or(i64::MAX);
                    let prior_track = prior_tracks.get(&casefold(&track_fact.canonical_path));
                    let unchanged = prior_track.is_some_and(|value| {
                        value.file_size == file_size && value.file_mtime_ns == track_fact.mtime_ns
                    });
                    ((!unchanged || refresh_track_credits)
                        && !(track_path == representative && representative_evidence.is_some()))
                    .then_some(track_path.clone())
                })
                .collect::<Vec<_>>();
            let evidence_values = if config.scan.index_large_album_track_threshold > 0
                && album.audio_files.len() >= config.scan.index_large_album_track_threshold
            {
                read_local_track_evidence_bounded_with_progress(
                    &evidence_paths,
                    config.scan.index_metadata_readers,
                    |completed, total| {
                        let seeded = usize::from(representative_seeded);
                        heartbeat(
                            connection,
                            lease,
                            &format!(
                                "{} · {}/{} tracks",
                                album.path.display(),
                                completed + seeded,
                                total + seeded
                            ),
                        )?;
                        if report_catalog_progress(connection, &mut progress)? {
                            Ok(())
                        } else {
                            Err(CATALOG_INDEX_CANCELLED.to_string())
                        }
                    },
                )?
            } else {
                read_local_track_evidence_bounded(
                    &evidence_paths,
                    config.scan.index_metadata_readers,
                )
            };
            let mut track_evidence = evidence_paths
                .iter()
                .cloned()
                .zip(evidence_values)
                .collect::<HashMap<_, _>>();
            if let Some(evidence) = representative_evidence {
                track_evidence.insert(representative.clone(), Some(evidence));
            }
            let mut tracks = Vec::with_capacity(album.audio_files.len());
            for (track_path, track_fact) in album.audio_files.iter().zip(&track_inventory) {
                let canonical_track = track_fact.canonical_path.clone();
                let file_size = i64::try_from(track_fact.size).unwrap_or(i64::MAX);
                let file_mtime_ns = track_fact.mtime_ns;
                let prior_track = prior_tracks.get(&casefold(&canonical_track));
                let unchanged = prior_track.is_some_and(|value| {
                    value.file_size == file_size && value.file_mtime_ns == file_mtime_ns
                });
                let mut original_artist_credit = None;
                let (title, track_artist, recording_mbid, track_artist_mbid) =
                    if let Some(prior_track) =
                        prior_track.filter(|_| unchanged && !refresh_track_credits)
                    {
                        track_tag_reuses += 1;
                        (
                            prior_track.title.clone(),
                            prior_track.artist_name.clone(),
                            prior_track.recording_mbid.clone(),
                            prior_track.artist_mbid.clone(),
                        )
                    } else {
                        track_tag_reads += 1;
                        let evidence = track_evidence.remove(track_path).flatten();
                        original_artist_credit = evidence.as_ref().map(|tags| {
                            OriginalArtistCredit::capture(tags, file_size, file_mtime_ns)
                        });
                        let title = evidence
                            .as_ref()
                            .map(|value| value.title.trim())
                            .filter(|value| !value.is_empty())
                            .map(str::to_string)
                            .unwrap_or_else(|| {
                                track_path
                                    .file_stem()
                                    .and_then(|value| value.to_str())
                                    .unwrap_or("Unknown Track")
                                    .to_string()
                            });
                        let track_artist = evidence
                            .as_ref()
                            .map(|value| value.artist.trim())
                            .filter(|value| !value.is_empty())
                            .map(|value| {
                                canonical_artist_credit_text(
                                    value,
                                    evidence
                                        .as_ref()
                                        .and_then(|item| item.musicbrainz_artist_id.as_deref())
                                        .unwrap_or(""),
                                    &artist_separator,
                                )
                            })
                            .unwrap_or_else(|| artist_name.clone());
                        let recording_mbid = evidence
                            .as_ref()
                            .and_then(|value| value.musicbrainz_track_id.as_deref())
                            .unwrap_or("")
                            .trim()
                            .to_ascii_lowercase();
                        let track_artist_mbid = evidence
                            .as_ref()
                            .and_then(|value| value.musicbrainz_artist_id.as_deref())
                            .unwrap_or("")
                            .trim()
                            .to_ascii_lowercase();
                        (title, track_artist, recording_mbid, track_artist_mbid)
                    };
                tracks.push(TrackRow {
                    indexed_key: prior_track.map(|track| track.key.clone()),
                    album_key: logical_key.clone(),
                    path: canonical_track,
                    title,
                    artist_name: track_artist,
                    recording_mbid,
                    artist_mbid: track_artist_mbid,
                    file_size,
                    file_mtime_ns,
                    original_artist_credit,
                });
            }
            let row = AlbumRow {
                artist_key: artist_key.clone(),
                artist_name: artist_name.clone(),
                artist_sort: nonempty(&tags.artist_sort, &artist_name),
                artist_mbid: tags.musicbrainz_album_artist_id.clone(),
                artist_primary_path: mapper
                    .to_canonical(&top_artist_path(mapper.local_root(), &album.path))?,
                album_key: logical_key.clone(),
                album_name: album_name.clone(),
                album_sort: nonempty(&tags.album_sort, &album_name),
                album_mbid: tags.musicbrainz_album_id.clone(),
                release_group_mbid: tags.musicbrainz_release_group_id.clone(),
                release_year: tags.year.clone(),
                compilation: tags.compilation,
                path: canonical_path.clone(),
                representative_file: canonical_representative,
                representative_size: size,
                representative_mtime_ns: mtime,
                tag_signature: tag_signature.clone(),
                track_count: album.audio_files.len() as i64,
                inventory_fingerprint,
                status,
                cover_found: cover.found,
                cover_path: cover.path.clone(),
                cover_name: cover.name.clone(),
                cover_format: cover.format.clone(),
                cover_width: cover.width,
                cover_height: cover.height,
                artwork_jpeg: cover.jpeg,
                artwork_png: cover.png,
                artwork_webp: cover.webp,
                artwork_other: cover.other,
                root_files: cover.root_files,
                cover_files: cover.cover_files,
                cover_names_json: serde_json::to_string(&cover.cover_names)
                    .unwrap_or_else(|_| "[]".to_string()),
                local_art_json: serde_json::to_string(&cover.local_art)
                    .unwrap_or_else(|_| "[]".to_string()),
                other_filenames_json: serde_json::to_string(&cover.other_filenames)
                    .unwrap_or_else(|_| "[]".to_string()),
                webp_found: cover.webp > 0,
                webp_size_mb: cover.webp_size_mb,
                webp_resolution: cover.webp_resolution.clone(),
                webp_conversion: cover.webp_conversion,
                processed_at,
                bypassed,
                timeout_until,
                selected_source: previous
                    .as_ref()
                    .and_then(|value| value.selected_source.clone()),
                created_at: previous
                    .map(|value| value.created_at.clone())
                    .unwrap_or_else(|| now.clone()),
            };
            let review_payload_json = row.album_key.split_once(":copy:").map(|(base, _)| {
                json!({
                    "base_key": base,
                    "duplicate_path": row.path,
                })
                .to_string()
            });
            staged_batch.push(StagedAlbumCheckpoint {
                album_path: canonical_path,
                album_key: logical_key,
                artist_key,
                inventory_signature,
                artwork_signature: artwork_inventory_signature,
                tag_signature,
                track_count: album.audio_files.len() as i64,
                total_size,
                newest_mtime_ns,
                disposition: "changed".to_string(),
                artist_payload_json: Some(
                    json!({
                        "artist_key": row.artist_key,
                        "artist_name": row.artist_name,
                        "artist_sort": row.artist_sort,
                        "artist_mbid": row.artist_mbid,
                        "artist_primary_path": row.artist_primary_path,
                    })
                    .to_string(),
                ),
                album_payload_json: Some(
                    serde_json::to_string(&row)
                        .map_err(|error| format!("Unable to stage Album payload: {error}"))?,
                ),
                tracks_payload_json: Some(
                    serde_json::to_string(&tracks)
                        .map_err(|error| format!("Unable to stage track payload: {error}"))?,
                ),
                review_payload_json,
                error: String::new(),
            });
            staged_payload_bytes +=
                checkpoint_payload_bytes(&staged_batch[staged_batch.len().saturating_sub(1)..]);
            if batch_controller.should_checkpoint(staged_batch.len(), staged_payload_bytes) {
                let payload_bytes = staged_payload_bytes;
                let batch_tracks = staged_batch
                    .iter()
                    .map(|row| row.track_count.max(0) as u64)
                    .sum();
                let processing_duration = batch_started.elapsed();
                let checkpoint_started = Instant::now();
                stage_albums(connection, lease, &staged_batch)?;
                let checkpoint_elapsed = checkpoint_started.elapsed();
                checkpoint_duration += checkpoint_elapsed;
                checkpoint_commits += 1;
                batch_controller.observe_checkpoint(
                    staged_batch.len(),
                    batch_tracks,
                    payload_bytes,
                    processing_duration,
                    checkpoint_elapsed,
                    false,
                );
                staged_batch.clear();
                staged_payload_bytes = 0;
                batch_started = Instant::now();
            }
            if !report_catalog_progress(connection, &mut progress)? {
                return Err(CATALOG_INDEX_CANCELLED.to_string());
            }
            Ok(())
        },
    )?;
    let walk_duration = walk_started.elapsed();

    if !reusable_batch.is_empty() {
        let checkpoint_started = Instant::now();
        touch_reusable_checkpoints(connection, lease, &reusable_batch)?;
        checkpoint_duration += checkpoint_started.elapsed();
        checkpoint_commits += 1;
        reusable_batch.clear();
        if !report_catalog_progress(connection, &mut progress)? {
            return Err(CATALOG_INDEX_CANCELLED.to_string());
        }
    }

    if !staged_batch.is_empty() {
        let payload_bytes = staged_payload_bytes;
        let batch_tracks = staged_batch
            .iter()
            .map(|row| row.track_count.max(0) as u64)
            .sum();
        let processing_duration = batch_started.elapsed();
        let checkpoint_started = Instant::now();
        stage_albums(connection, lease, &staged_batch)?;
        let checkpoint_elapsed = checkpoint_started.elapsed();
        checkpoint_duration += checkpoint_elapsed;
        checkpoint_commits += 1;
        batch_controller.observe_checkpoint(
            staged_batch.len(),
            batch_tracks,
            payload_bytes,
            processing_duration,
            checkpoint_elapsed,
            false,
        );
        staged_batch.clear();
        if !report_catalog_progress(connection, &mut progress)? {
            return Err(CATALOG_INDEX_CANCELLED.to_string());
        }
    }

    begin_publication(connection, lease)?;
    if !report_catalog_progress(connection, &mut progress)? {
        return Err(CATALOG_INDEX_CANCELLED.to_string());
    }
    publish_index_generation(
        connection,
        config,
        mapper,
        reason,
        lease,
        tag_reads,
        tag_reuses,
        track_tag_reads,
        track_tag_reuses,
        deferred_large_albums,
        walk_duration.saturating_sub(checkpoint_duration),
        checkpoint_duration,
        checkpoint_commits,
        batch_controller.summary(),
        generation_started.elapsed(),
        &now,
    )
}

struct SavedAlbumCategoryOverride {
    album_key: String,
    category: String,
    updated_at: String,
    splined_version: String,
}

fn read_reindexed_album_category_overrides(
    transaction: &Transaction<'_>,
    lease: &CatalogGenerationLease,
) -> Result<Vec<SavedAlbumCategoryOverride>, String> {
    let mut statement = transaction
        .prepare(
            "SELECT DISTINCT saved.album_key,saved.category,saved.updated_at,saved.splined_version
             FROM catalog_generation_albums staged
             JOIN album_category_overrides saved ON saved.album_key=staged.album_key
             WHERE staged.generation_id=?1 AND staged.scan_token=?2 AND staged.disposition='changed'",
        )
        .map_err(db_error("prepare saved categories for reindexed Albums"))?;
    let rows = statement
        .query_map(params![lease.generation_id, lease.scan_token], |row| {
            Ok(SavedAlbumCategoryOverride {
                album_key: row.get(0)?,
                category: row.get(1)?,
                updated_at: row.get(2)?,
                splined_version: row.get(3)?,
            })
        })
        .map_err(db_error("read saved categories for reindexed Albums"))?;
    rows.collect::<Result<Vec<_>, _>>()
        .map_err(db_error("decode saved categories for reindexed Albums"))
}

#[allow(clippy::too_many_arguments, clippy::too_many_lines)]
fn publish_index_generation(
    connection: &mut Connection,
    config: &Config,
    mapper: &PathMapper,
    reason: &str,
    lease: &CatalogGenerationLease,
    tag_reads: i64,
    tag_reuses: i64,
    track_tag_reads: i64,
    track_tag_reuses: i64,
    deferred_large_albums: i64,
    filesystem_metadata_duration: Duration,
    checkpoint_duration: Duration,
    checkpoint_commits: u64,
    adaptive_batching: Value,
    prepublication_duration: Duration,
    now: &str,
) -> Result<(), String> {
    let transaction = connection
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .map_err(db_error("start atomic catalog publication"))?;
    assert_publication_lease(&transaction, lease)?;

    let (added_count, updated_count): (i64, i64) = transaction
        .query_row(
            "SELECT
                 sum(CASE WHEN a.album_key IS NULL AND s.disposition='changed' THEN 1 ELSE 0 END),
                 sum(CASE WHEN a.album_key IS NOT NULL AND s.disposition='changed' THEN 1 ELSE 0 END)
             FROM catalog_generation_albums s
             LEFT JOIN albums a ON lower(a.path)=lower(s.album_path)
                 OR (s.album_key<>'' AND lower(a.album_key)=lower(s.album_key))
             WHERE s.generation_id=?1 AND s.scan_token=?2",
            params![lease.generation_id, lease.scan_token],
            |row| {
                Ok((
                    row.get::<_, Option<i64>>(0)?.unwrap_or(0),
                    row.get::<_, Option<i64>>(1)?.unwrap_or(0),
                ))
            },
        )
        .map_err(db_error("classify catalog publication changes"))?;
    let moved_count: i64 = transaction
        .query_row(
            "SELECT count(*) FROM catalog_generation_albums s
             JOIN albums a ON s.album_key<>''
                 AND lower(a.album_key)=lower(s.album_key)
                 AND lower(a.path)<>lower(s.album_path)
             WHERE s.generation_id=?1 AND s.scan_token=?2
               AND s.disposition='changed'",
            params![lease.generation_id, lease.scan_token],
            |row| row.get(0),
        )
        .map_err(db_error("count moved catalog Albums"))?;
    let (removed_count, unchanged_count): (i64, i64) = transaction
        .query_row(
            "SELECT removed_albums,unchanged_albums FROM catalog_generations
             WHERE generation_id=?1",
            [&lease.generation_id],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .map_err(db_error("read catalog publication counts"))?;

    transaction
        .execute(
            "INSERT INTO retired_album_paths(album_key,album_path,reason,retired_at,splined_version)
             SELECT a.album_key,a.path,
                    CASE WHEN EXISTS(
                        SELECT 1 FROM catalog_generation_albums moved
                        WHERE moved.generation_id=?1 AND moved.scan_token=?2
                          AND moved.album_key<>''
                          AND lower(moved.album_key)=lower(a.album_key)
                    ) THEN 'moved' ELSE 'removed' END,
                    ?3,?4 FROM albums a
             WHERE NOT EXISTS(
                 SELECT 1 FROM catalog_generation_albums s
                 WHERE s.generation_id=?1 AND s.scan_token=?2
                   AND lower(s.album_path)=lower(a.path)
             )
             ON CONFLICT(album_key) DO UPDATE SET album_path=excluded.album_path,
                 reason=excluded.reason,retired_at=excluded.retired_at,
                 splined_version=excluded.splined_version",
            params![
                lease.generation_id,
                lease.scan_token,
                now,
                env!("CARGO_PKG_VERSION")
            ],
        )
        .map_err(db_error("record generation-safe retired Album paths"))?;
    transaction
        .execute(
            "INSERT OR IGNORE INTO catalog_index_events(
                 event_id,generation_id,album_key,album_path,operation,inventory_signature,created_at
             )
             SELECT lower(hex(randomblob(16))),?1,a.album_key,a.path,
                    CASE WHEN EXISTS(
                        SELECT 1 FROM catalog_generation_albums moved
                        WHERE moved.generation_id=?1 AND moved.scan_token=?2
                          AND moved.album_key<>''
                          AND lower(moved.album_key)=lower(a.album_key)
                    ) THEN 'move' ELSE 'remove' END,
                    '',?3
             FROM albums a WHERE NOT EXISTS(
                 SELECT 1 FROM catalog_generation_albums s
                 WHERE s.generation_id=?1 AND s.scan_token=?2
                   AND lower(s.album_path)=lower(a.path)
             )",
            params![lease.generation_id, lease.scan_token, now],
        )
        .map_err(db_error("record removed Album index events"))?;

    // Replacing an indexed Album cascades to its saved category. Carry the
    // override through the same transaction when its Album key will return.
    let category_overrides = read_reindexed_album_category_overrides(&transaction, lease)?;
    let stale_predicate = "NOT EXISTS(SELECT 1 FROM catalog_generation_albums s
             WHERE s.generation_id=?1 AND s.scan_token=?2
               AND lower(s.album_path)=lower(albums.path))
         OR EXISTS(SELECT 1 FROM catalog_generation_albums s
             WHERE s.generation_id=?1 AND s.scan_token=?2
               AND lower(s.album_path)=lower(albums.path) AND s.disposition='changed')";
    transaction
        .execute(
            &format!(
                "DELETE FROM tracks WHERE album_key IN(SELECT album_key FROM albums WHERE {stale_predicate})"
            ),
            params![lease.generation_id, lease.scan_token],
        )
        .map_err(db_error("remove stale generation tracks"))?;
    transaction
        .execute(
            &format!(
                "DELETE FROM album_refresh_review_queue WHERE album_key IN(SELECT album_key FROM albums WHERE {stale_predicate})"
            ),
            params![lease.generation_id, lease.scan_token],
        )
        .map_err(db_error("remove stale generation review rows"))?;
    transaction
        .execute(
            &format!("DELETE FROM albums WHERE {stale_predicate}"),
            params![lease.generation_id, lease.scan_token],
        )
        .map_err(db_error("remove stale generation Albums"))?;

    {
        let mut statement = transaction
            .prepare(
                "SELECT album_payload_json,tracks_payload_json,review_payload_json,
                        inventory_signature,album_path
                 FROM catalog_generation_albums
                 WHERE generation_id=?1 AND scan_token=?2 AND disposition='changed'
                 ORDER BY album_path COLLATE NOCASE",
            )
            .map_err(db_error("prepare staged catalog publication"))?;
        let staged = statement
            .query_map(params![lease.generation_id, lease.scan_token], |row| {
                Ok((
                    row.get::<_, String>(0)?,
                    row.get::<_, String>(1)?,
                    row.get::<_, Option<String>>(2)?,
                    row.get::<_, String>(3)?,
                    row.get::<_, String>(4)?,
                ))
            })
            .map_err(db_error("read staged catalog publication"))?;
        for staged_row in staged {
            let (album_json, tracks_json, review_json, inventory_signature, album_path) =
                staged_row.map_err(db_error("decode staged catalog publication"))?;
            let album: AlbumRow = serde_json::from_str(&album_json)
                .map_err(|error| format!("Unable to decode staged Album payload: {error}"))?;
            let tracks: Vec<TrackRow> = serde_json::from_str(&tracks_json)
                .map_err(|error| format!("Unable to decode staged track payload: {error}"))?;
            transaction
                .execute(
                    "INSERT INTO artists(
                         artist_key,artist_name,artist_sort,musicbrainz_artistid,primary_path,
                         status,album_count,unprocessed_count,processed_count,bypassed_count,
                         timeout_count,created_at,updated_at,last_seen_at,splined_version
                     ) VALUES(?1,?2,?3,NULLIF(?4,''),?5,'unprocessed',0,0,0,0,0,?6,?6,?6,?7)
                     ON CONFLICT(artist_key) DO UPDATE SET
                         artist_name=excluded.artist_name,artist_sort=excluded.artist_sort,
                         musicbrainz_artistid=excluded.musicbrainz_artistid,
                         primary_path=excluded.primary_path,updated_at=excluded.updated_at,
                         last_seen_at=excluded.last_seen_at,splined_version=excluded.splined_version",
                    params![
                        album.artist_key,
                        album.artist_name,
                        album.artist_sort,
                        album.artist_mbid,
                        album.artist_primary_path,
                        now,
                        env!("CARGO_PKG_VERSION")
                    ],
                )
                .map_err(db_error("upsert published Artist row"))?;
            insert_album(&transaction, &album, now)?;
            for track in tracks {
                transaction
                    .execute(
                        "INSERT INTO tracks(
                             track_key,album_key,path,title,artist_name,musicbrainz_recordingid,
                             musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version
                         ) VALUES(?1,?2,?3,?4,?5,NULLIF(?6,''),NULLIF(?7,''),?8,?9,?10,?11)",
                        params![
                            track.indexed_key.clone().unwrap_or_else(|| short_hash(&track.path)),
                            track.album_key,
                            track.path,
                            track.title,
                            track.artist_name,
                            track.recording_mbid,
                            track.artist_mbid,
                            track.file_size,
                            track.file_mtime_ns,
                            now,
                            env!("CARGO_PKG_VERSION")
                        ],
                    )
                    .map_err(db_error("insert published track row"))?;
                publish_original_artist_credit(&transaction, &track, &now)?;
            }
            if let Some(review_json) = review_json {
                transaction
                    .execute(
                        "INSERT INTO album_refresh_review_queue(
                             album_key,requested_at,source,details_json,splined_version
                         ) VALUES(?1,?2,'duplicate-tag-identity',?3,?4)
                         ON CONFLICT(album_key) DO UPDATE SET requested_at=excluded.requested_at,
                             source=excluded.source,details_json=excluded.details_json,
                             splined_version=excluded.splined_version",
                        params![album.album_key, now, review_json, env!("CARGO_PKG_VERSION")],
                    )
                    .map_err(db_error("publish duplicate Album review row"))?;
            }
            transaction
                .execute(
                    "INSERT OR IGNORE INTO catalog_index_events(
                         event_id,generation_id,album_key,album_path,operation,
                         inventory_signature,created_at
                     ) VALUES(?1,?2,?3,?4,'upsert',?5,?6)",
                    params![
                        short_hash(&format!("{}\0{}\0upsert", lease.generation_id, album_path)),
                        lease.generation_id,
                        album.album_key,
                        album_path,
                        inventory_signature,
                        now,
                    ],
                )
                .map_err(db_error("record published Album index event"))?;
        }
    }

    for saved in category_overrides {
        transaction
            .execute(
                "INSERT INTO album_category_overrides(album_key,category,updated_at,splined_version)
                 VALUES(?1,?2,?3,?4)",
                params![saved.album_key, saved.category, saved.updated_at, saved.splined_version],
            )
            .map_err(db_error("restore saved category for reindexed Album"))?;
    }

    remove_orphaned_artist_credits(&transaction)?;
    transaction
        .execute(
            "DELETE FROM artists WHERE NOT EXISTS(
                 SELECT 1 FROM albums WHERE albums.artist_key=artists.artist_key
             )",
            [],
        )
        .map_err(db_error("remove empty published Artist rows"))?;
    let artist_keys = {
        let mut statement = transaction
            .prepare("SELECT artist_key FROM artists")
            .map_err(db_error("prepare published Artist aggregates"))?;
        let rows = statement
            .query_map([], |row| row.get::<_, String>(0))
            .map_err(db_error("read published Artist aggregates"))?;
        rows.collect::<Result<Vec<_>, _>>()
            .map_err(db_error("decode published Artist aggregates"))?
    };
    for artist_key in artist_keys {
        refresh_album_artist_aggregate(&transaction, &artist_key)?;
    }

    transaction
        .execute("DELETE FROM catalog_change_manifest", [])
        .map_err(db_error("replace published catalog manifest"))?;
    transaction
        .execute(
            "INSERT INTO catalog_change_manifest(
                 album_path,album_key,inventory_signature,artwork_signature,tag_signature,
                 track_count,total_size,newest_mtime_ns,last_seen_generation,updated_at
             ) SELECT album_path,album_key,inventory_signature,artwork_signature,tag_signature,
                      track_count,total_size,newest_mtime_ns,?1,?3
               FROM catalog_generation_albums
               WHERE generation_id=?1 AND scan_token=?2",
            params![lease.generation_id, lease.scan_token, now],
        )
        .map_err(db_error("publish catalog change manifest"))?;

    let artist_count: i64 = transaction
        .query_row("SELECT count(*) FROM artists", [], |row| row.get(0))
        .map_err(db_error("count published Artists"))?;
    let album_count: i64 = transaction
        .query_row("SELECT count(*) FROM albums", [], |row| row.get(0))
        .map_err(db_error("count published Albums"))?;
    let track_count: i64 = transaction
        .query_row("SELECT count(*) FROM tracks", [], |row| row.get(0))
        .map_err(db_error("count published tracks"))?;
    let review_count: i64 = transaction
        .query_row(
            "SELECT count(*) FROM album_refresh_review_queue",
            [],
            |row| row.get(0),
        )
        .map_err(db_error("count published review rows"))?;
    let signature = expected_signature(config, mapper.canonical_root());
    let folders = json!({
        "artists": artist_count,
        "albums": album_count,
        "review_queue": review_count,
        "generation_id": lease.generation_id,
    });
    let details = json!({
        "mode": lease.mode,
        "reason": reason,
        "generation_id": lease.generation_id,
        "artists": artist_count,
        "albums": album_count,
        "tracks": track_count,
        "added_albums": added_count,
        "changed_albums": added_count + updated_count,
        "updated_albums": updated_count,
        "moved_albums": moved_count,
        "removed_albums": removed_count,
        "unchanged_albums": unchanged_count,
        "album_tag_reads": tag_reads,
        "album_tag_reuses": tag_reuses,
        "track_tag_reads": track_tag_reads,
        "track_tag_reuses": track_tag_reuses,
        "deferred_large_albums": deferred_large_albums,
        "large_album_track_threshold": config.scan.index_large_album_track_threshold,
        "filesystem_metadata_seconds": filesystem_metadata_duration.as_secs_f64(),
        "checkpoint_seconds": checkpoint_duration.as_secs_f64(),
        "checkpoint_commits": checkpoint_commits,
        "batch_size": adaptive_batching["initial_size"],
        "adaptive_batching": adaptive_batching,
        "resource_budget": {
            "metadata_readers": config.scan.index_metadata_readers,
            "database_writers": INDEX_DATABASE_WRITERS,
            "maximum_batch_albums": crate::index_batch_policy::MAX_BATCH_SIZE,
            "remote_provider_requests": INDEX_REMOTE_PROVIDER_REQUESTS,
        },
        "prepublication_seconds": prepublication_duration.as_secs_f64(),
        "track_credit_index_version": TRACK_CREDIT_INDEX_VERSION,
    });
    transaction
        .execute(
            "INSERT INTO picker_inventory(
                 inventory_key,signature_json,folders_json,generated_at,splined_version
             ) VALUES(?1,?2,?3,?4,?5)
             ON CONFLICT(inventory_key) DO UPDATE SET
                 signature_json=excluded.signature_json,folders_json=excluded.folders_json,
                 generated_at=excluded.generated_at,splined_version=excluded.splined_version",
            params![
                INVENTORY_KEY,
                signature.to_string(),
                folders.to_string(),
                now,
                env!("CARGO_PKG_VERSION")
            ],
        )
        .map_err(db_error("publish generation inventory marker"))?;
    transaction
        .execute(
            "INSERT INTO cache_history(
                 cache_key,cache_type,album_key,action,payload_json,splined_version,event_at
             ) VALUES(?1,'picker_inventory',NULL,?2,?3,?4,?5)",
            params![
                INVENTORY_KEY,
                reason,
                details.to_string(),
                env!("CARGO_PKG_VERSION"),
                now
            ],
        )
        .map_err(db_error("write generation publication audit"))?;
    transaction
        .execute(
            "INSERT INTO db_maintenance_state(
                 action_name,completed_at,details_json,splined_version
             ) VALUES('media-index-refresh',?1,?2,?3)
             ON CONFLICT(action_name) DO UPDATE SET completed_at=excluded.completed_at,
                 details_json=excluded.details_json,splined_version=excluded.splined_version",
            params![now, details.to_string(), env!("CARGO_PKG_VERSION")],
        )
        .map_err(db_error("write generation maintenance result"))?;
    transaction
        .execute(
            "UPDATE catalog_generations SET state='published',phase='published',
                 current_path='',timings_json=?1,error='',published_at=?2,updated_at=?2
             WHERE generation_id=?3 AND owner_token=?4 AND state='publishing'",
            params![
                details.to_string(),
                now,
                lease.generation_id,
                lease.owner_token
            ],
        )
        .map_err(db_error("mark catalog generation published"))?;
    let no_changes = json!({
        "count": 0,
        "added": 0,
        "changed": 0,
        "moved": 0,
        "removed": 0,
        "examples": [],
    });
    transaction
        .execute(
            "UPDATE catalog_index_state SET active_generation_id=?1,
                 maintenance_generation_id='',catalog_state='ready',
                 change_summary_json=?2,updated_at=?3 WHERE singleton=1",
            params![lease.generation_id, no_changes.to_string(), now],
        )
        .map_err(db_error("atomically activate catalog generation"))?;
    if publication_test_interrupted() {
        return Err("Forced interruption before atomic catalog publication commit.".to_string());
    }
    transaction
        .commit()
        .map_err(db_error("commit atomic catalog publication"))?;

    connection
        .execute(
            "DELETE FROM catalog_generations
             WHERE generation_id<>?1 AND state IN ('failed','cancelled','abandoned')
               AND julianday(updated_at)<julianday('now','-7 days')",
            [&lease.generation_id],
        )
        .map_err(db_error("clean expired catalog generations"))?;
    connection
        .execute_batch("PRAGMA optimize;")
        .map_err(db_error("optimize published media index"))?;
    Ok(())
}

#[allow(dead_code)]
fn rebuild_index_legacy(
    connection: &mut Connection,
    config: &Config,
    mapper: &PathMapper,
    reason: &str,
) -> Result<(), String> {
    let artist_separator = Regex::new(&config.scan.artist_separator_regex)
        .map_err(|error| format!("Artist separator Regex is invalid: {error}"))?;
    let inventory =
        inventory_album_directories(Path::new(mapper.local_root()), &config.library.ignored_subs)?;
    let existing = load_existing(connection)?;
    let existing_tracks = load_existing_tracks(connection)?;
    let incremental_refresh = reason == "incremental-refresh" && !existing.is_empty();
    let refresh_track_credits =
        published_track_credit_index_version(connection) < TRACK_CREDIT_INDEX_VERSION;
    let completion_history = load_completion_history(config);
    let sources = resolve_sources(&config.sources, &config.source_policies, None, None, &[])
        .unwrap_or_else(|_| config.sources.cover_sources.clone());
    let now = sqlite_now(connection)?;
    let mut used_keys = if incremental_refresh {
        existing
            .values()
            .map(|album| (album.album_key.clone(), album.path.clone()))
            .collect::<HashMap<_, _>>()
    } else {
        HashMap::new()
    };
    let mut current_paths = HashSet::<String>::new();
    let mut rows = Vec::with_capacity(inventory.albums.len());
    let mut tracks = Vec::with_capacity(
        inventory
            .albums
            .iter()
            .map(|album| album.audio_files.len())
            .sum(),
    );
    let mut tag_reads = 0_i64;
    let mut tag_reuses = 0_i64;
    let mut track_tag_reads = 0_i64;
    let mut track_tag_reuses = 0_i64;

    for album in &inventory.albums {
        let representative = album.audio_files.first().ok_or_else(|| {
            format!(
                "Album has no representative track: {}",
                album.path.display()
            )
        })?;
        let canonical_path = mapper.to_canonical(&album.path.to_string_lossy())?;
        current_paths.insert(casefold(&canonical_path));
        let prior = existing.get(&canonical_path.to_lowercase());
        let canonical_representative = mapper.to_canonical(&representative.to_string_lossy())?;
        let metadata = fs::metadata(representative).ok();
        let size = metadata
            .as_ref()
            .map(|value| i64::try_from(value.len()).unwrap_or(i64::MAX))
            .unwrap_or(0);
        let mtime = metadata.as_ref().map(modified_ns).unwrap_or(0);
        let prior_fallback = prior.is_some_and(|value| value.album_mbid.trim().is_empty());
        let inventory_fingerprint = fallback_album_inventory_fingerprint(album, mapper)?;
        if incremental_refresh
            && !refresh_track_credits
            && prior.is_some_and(|value| {
                value.track_count == album.audio_files.len() as i64
                    && representative_unchanged(value, &canonical_representative, size, mtime)
                    && (value.inventory_fingerprint == inventory_fingerprint
                        || (!value.inventory_fingerprint.contains(':')
                            && prior_fallback
                            && inventory_fingerprint
                                .strip_prefix(TRACK_INVENTORY_PREFIX)
                                .is_some_and(|fingerprint| {
                                    fingerprint == value.inventory_fingerprint
                                })))
            })
        {
            tag_reuses += 1;
            track_tag_reuses += album.audio_files.len() as i64;
            continue;
        }
        let reuse = prior.is_some_and(|value| {
            representative_unchanged(value, &canonical_representative, size, mtime)
        });
        let (tags, prior_key, prior_status) = if let Some(prior) = prior.filter(|_| reuse) {
            tag_reuses += 1;
            (
                AlbumIndexTags {
                    album: prior.album_name.clone(),
                    album_artist: prior.artist_name.clone(),
                    track_artist: String::new(),
                    artist_sort: prior.artist_sort.clone(),
                    album_sort: prior.album_sort.clone(),
                    musicbrainz_album_id: prior.album_mbid.clone(),
                    musicbrainz_release_group_id: prior.release_group_mbid.clone(),
                    musicbrainz_album_artist_id: prior.artist_mbid.clone(),
                    year: prior.release_year.clone(),
                    compilation: prior.compilation,
                },
                Some(prior.album_key.clone()),
                Some(prior.clone()),
            )
        } else {
            tag_reads += 1;
            (
                read_album_index_tags(representative).unwrap_or_default(),
                None,
                prior.cloned(),
            )
        };
        let physical_artist = physical_artist_name(mapper.local_root(), &album.path);
        let artist_name = nonempty(tags.owner_name(), &physical_artist);
        let album_name = nonempty(
            &tags.album,
            album
                .path
                .file_name()
                .and_then(|value| value.to_str())
                .unwrap_or("Unknown Album"),
        );
        let artist_key = prior_status.as_ref().filter(|_| reuse).map_or_else(
            || artist_key(&artist_name, &tags.musicbrainz_album_artist_id),
            |prior| prior.artist_key.clone(),
        );
        let base_key = album_key(&artist_key, &album_name, &tags);
        let mut logical_key = prior_key
            .filter(|value| reuse || value == &base_key || value.starts_with(&(base_key.clone() + ":copy:")))
            .unwrap_or(base_key.clone());
        if let Some(other_path) = used_keys.get(&logical_key)
            && !other_path.eq_ignore_ascii_case(&canonical_path)
        {
            logical_key = format!(
                "{base_key}:copy:{}",
                short_hash(relative_text(&canonical_path, mapper.canonical_root()))
            );
        }
        used_keys.insert(logical_key.clone(), canonical_path.clone());
        let previous = prior_status.clone().or_else(|| {
            existing
                .values()
                .find(|value| value.album_key.eq_ignore_ascii_case(&logical_key))
                .cloned()
        });
        let cover = inspect_cover(
            album,
            &config.output.file_name,
            mapper,
            tags.musicbrainz_album_id.trim().is_empty(),
        )?;
        let history =
            album_history_status(&completion_history, album, config, &sources, unix_now());
        let (status, processed_at, bypassed, timeout_until) = match history.state {
            AlbumHistoryState::Bypassed => (
                "bypassed".to_string(),
                history.completed_at_unix.map(|value| value.to_string()),
                true,
                None,
            ),
            AlbumHistoryState::TimeoutActive => (
                "timeout".to_string(),
                history.completed_at_unix.map(|value| value.to_string()),
                false,
                history.eligible_at_unix.map(|value| value.to_string()),
            ),
            AlbumHistoryState::Processed => (
                "processed".to_string(),
                history.completed_at_unix.map(|value| value.to_string()),
                false,
                None,
            ),
            AlbumHistoryState::New => previous
                .as_ref()
                .map(|value| {
                    (
                        retained_album_status(value),
                        value.processed_at.clone(),
                        value.bypassed,
                        value.timeout_until.clone(),
                    )
                })
                .unwrap_or_else(|| ("unprocessed".to_string(), None, false, None)),
        };
        let tag_signature = if reuse {
            prior_status
                .as_ref()
                .map(|value| value.tag_signature.clone())
                .unwrap_or_default()
        } else {
            tag_hash(&tags)
        };
        for track_path in &album.audio_files {
            let canonical_track = mapper.to_canonical(&track_path.to_string_lossy())?;
            let metadata = fs::metadata(track_path).ok();
            let file_size = metadata
                .as_ref()
                .map(|value| i64::try_from(value.len()).unwrap_or(i64::MAX))
                .unwrap_or(0);
            let file_mtime_ns = metadata.as_ref().map(modified_ns).unwrap_or(0);
            let prior_track = existing_tracks.get(&casefold(&canonical_track));
            let unchanged = prior_track.is_some_and(|value| {
                value.file_size == file_size && value.file_mtime_ns == file_mtime_ns
            });
            let mut original_artist_credit = None;
            let (title, track_artist, recording_mbid, track_artist_mbid) =
                if let Some(prior_track) =
                    prior_track.filter(|_| unchanged && !refresh_track_credits)
                {
                    track_tag_reuses += 1;
                    (
                        prior_track.title.clone(),
                        prior_track.artist_name.clone(),
                        prior_track.recording_mbid.clone(),
                        prior_track.artist_mbid.clone(),
                    )
                } else {
                    track_tag_reads += 1;
                    let evidence = read_catalog_track_evidence(track_path).ok();
                    original_artist_credit = evidence
                        .as_ref()
                        .map(|tags| OriginalArtistCredit::capture(tags, file_size, file_mtime_ns));
                    let title = evidence
                        .as_ref()
                        .map(|value| value.title.trim())
                        .filter(|value| !value.is_empty())
                        .map(str::to_string)
                        .unwrap_or_else(|| {
                            track_path
                                .file_stem()
                                .and_then(|value| value.to_str())
                                .unwrap_or("Unknown Track")
                                .to_string()
                        });
                    let track_artist = evidence
                        .as_ref()
                        .map(|value| value.artist.trim())
                        .filter(|value| !value.is_empty())
                        .map(|value| {
                            canonical_artist_credit_text(
                                value,
                                evidence
                                    .as_ref()
                                    .and_then(|item| item.musicbrainz_artist_id.as_deref())
                                    .unwrap_or(""),
                                &artist_separator,
                            )
                        })
                        .unwrap_or_else(|| artist_name.clone());
                    let recording_mbid = evidence
                        .as_ref()
                        .and_then(|value| value.musicbrainz_track_id.as_deref())
                        .unwrap_or("")
                        .trim()
                        .to_ascii_lowercase();
                    let track_artist_mbid = evidence
                        .as_ref()
                        .and_then(|value| value.musicbrainz_artist_id.as_deref())
                        .unwrap_or("")
                        .trim()
                        .to_ascii_lowercase();
                    (title, track_artist, recording_mbid, track_artist_mbid)
                };
            tracks.push(TrackRow {
                indexed_key: prior_track.map(|track| track.key.clone()),
                album_key: logical_key.clone(),
                path: canonical_track,
                title,
                artist_name: track_artist,
                recording_mbid,
                artist_mbid: track_artist_mbid,
                file_size,
                file_mtime_ns,
                original_artist_credit,
            });
        }
        rows.push(AlbumRow {
            artist_key,
            artist_name: artist_name.clone(),
            artist_sort: nonempty(&tags.artist_sort, &artist_name),
            artist_mbid: tags.musicbrainz_album_artist_id.clone(),
            artist_primary_path: mapper
                .to_canonical(&top_artist_path(mapper.local_root(), &album.path))?,
            album_key: logical_key,
            album_name: album_name.clone(),
            album_sort: nonempty(&tags.album_sort, &album_name),
            album_mbid: tags.musicbrainz_album_id.clone(),
            release_group_mbid: tags.musicbrainz_release_group_id.clone(),
            release_year: tags.year.clone(),
            compilation: tags.compilation,
            path: canonical_path,
            representative_file: canonical_representative,
            representative_size: size,
            representative_mtime_ns: mtime,
            tag_signature,
            track_count: album.audio_files.len() as i64,
            inventory_fingerprint,
            status,
            cover_found: cover.found,
            cover_path: cover.path,
            cover_name: cover.name,
            cover_format: cover.format,
            cover_width: cover.width,
            cover_height: cover.height,
            artwork_jpeg: cover.jpeg,
            artwork_png: cover.png,
            artwork_webp: cover.webp,
            artwork_other: cover.other,
            root_files: cover.root_files,
            cover_files: cover.cover_files,
            cover_names_json: serde_json::to_string(&cover.cover_names)
                .unwrap_or_else(|_| "[]".to_string()),
            local_art_json: serde_json::to_string(&cover.local_art)
                .unwrap_or_else(|_| "[]".to_string()),
            other_filenames_json: serde_json::to_string(&cover.other_filenames)
                .unwrap_or_else(|_| "[]".to_string()),
            webp_found: cover.webp > 0,
            webp_size_mb: cover.webp_size_mb,
            webp_resolution: cover.webp_resolution,
            webp_conversion: cover.webp_conversion,
            processed_at,
            bypassed,
            timeout_until,
            selected_source: previous
                .as_ref()
                .and_then(|value| value.selected_source.clone()),
            created_at: previous
                .map(|value| value.created_at.clone())
                .unwrap_or_else(|| now.clone()),
        });
    }

    if incremental_refresh {
        promote_incremental_rows(
            connection,
            config,
            mapper,
            &rows,
            &tracks,
            &existing,
            &current_paths,
            reason,
            tag_reads,
            tag_reuses,
            track_tag_reads,
            track_tag_reuses,
            &now,
        )
    } else {
        promote_rows(
            connection,
            config,
            mapper,
            &rows,
            &tracks,
            &existing,
            reason,
            tag_reads,
            tag_reuses,
            track_tag_reads,
            track_tag_reuses,
            &now,
        )
    }
}

#[allow(clippy::too_many_arguments)]
fn promote_incremental_rows(
    connection: &mut Connection,
    config: &Config,
    mapper: &PathMapper,
    rows: &[AlbumRow],
    tracks: &[TrackRow],
    existing: &HashMap<String, ExistingAlbum>,
    current_paths: &HashSet<String>,
    reason: &str,
    tag_reads: i64,
    tag_reuses: i64,
    track_tag_reads: i64,
    track_tag_reuses: i64,
    now: &str,
) -> Result<(), String> {
    let changed_paths = rows
        .iter()
        .map(|row| casefold(&row.path))
        .collect::<HashSet<_>>();
    let removed_count = existing
        .values()
        .filter(|album| !current_paths.contains(&casefold(&album.path)))
        .count();
    let transaction = connection
        .transaction()
        .map_err(db_error("start incremental media-index transaction"))?;
    let mut touched_artists = HashSet::<String>::new();

    for previous in existing.values() {
        let previous_path = casefold(&previous.path);
        let path_present = current_paths.contains(&previous_path);
        if path_present && !changed_paths.contains(&previous_path) {
            continue;
        }
        touched_artists.insert(previous.artist_key.clone());
        if !path_present {
            let replacement = rows
                .iter()
                .find(|row| row.album_key.eq_ignore_ascii_case(&previous.album_key));
            let retirement_reason = if replacement.is_some() {
                "moved"
            } else {
                "removed"
            };
            transaction.execute(
                "INSERT INTO retired_album_paths(album_key, album_path, reason, retired_at, splined_version) VALUES(?, ?, ?, ?, ?) \
                 ON CONFLICT(album_key) DO UPDATE SET album_path=excluded.album_path, reason=excluded.reason, retired_at=excluded.retired_at, splined_version=excluded.splined_version",
                params![previous.album_key, previous.path, retirement_reason, now, env!("CARGO_PKG_VERSION")],
            ).map_err(db_error("record incrementally retired Album path"))?;
        }
        transaction
            .execute(
                "DELETE FROM tracks WHERE album_key=?",
                [&previous.album_key],
            )
            .map_err(db_error("remove stale incremental track rows"))?;
        transaction
            .execute(
                "DELETE FROM album_refresh_review_queue WHERE album_key=?",
                [&previous.album_key],
            )
            .map_err(db_error("remove stale incremental review row"))?;
        transaction
            .execute(
                "DELETE FROM albums WHERE album_key=?",
                [&previous.album_key],
            )
            .map_err(db_error("remove stale incremental Album row"))?;
    }

    let mut inserted_artists = HashSet::<String>::new();
    for row in rows {
        touched_artists.insert(row.artist_key.clone());
        if inserted_artists.insert(casefold(&row.artist_key)) {
            transaction.execute(
                "INSERT INTO artists(artist_key, artist_name, artist_sort, musicbrainz_artistid, primary_path, status, album_count, unprocessed_count, processed_count, bypassed_count, timeout_count, created_at, updated_at, last_seen_at, splined_version) \
                 VALUES(?, ?, ?, NULLIF(?, ''), ?, 'unprocessed', 0, 0, 0, 0, 0, ?, ?, ?, ?) \
                 ON CONFLICT(artist_key) DO UPDATE SET artist_name=excluded.artist_name, artist_sort=excluded.artist_sort, musicbrainz_artistid=excluded.musicbrainz_artistid, primary_path=excluded.primary_path, updated_at=excluded.updated_at, last_seen_at=excluded.last_seen_at, splined_version=excluded.splined_version",
                params![row.artist_key, row.artist_name, row.artist_sort, row.artist_mbid, row.artist_primary_path, now, now, now, env!("CARGO_PKG_VERSION")],
            ).map_err(db_error("upsert incremental Artist row"))?;
        }
        insert_album(&transaction, row, now)?;
        if let Some((base_key, _)) = row.album_key.split_once(":copy:") {
            let existing_path = transaction
                .query_row(
                    "SELECT path FROM albums WHERE album_key=?",
                    [base_key],
                    |result| result.get::<_, String>(0),
                )
                .optional()
                .map_err(db_error("read incremental duplicate Album path"))?
                .unwrap_or_default();
            transaction.execute(
                "INSERT INTO album_refresh_review_queue(album_key, requested_at, source, details_json, splined_version) VALUES(?, ?, 'duplicate-tag-identity', ?, ?) \
                 ON CONFLICT(album_key) DO UPDATE SET requested_at=excluded.requested_at, source=excluded.source, details_json=excluded.details_json, splined_version=excluded.splined_version",
                params![row.album_key, now, json!({"base_key": base_key, "existing_path": existing_path, "duplicate_path": row.path}).to_string(), env!("CARGO_PKG_VERSION")],
            ).map_err(db_error("insert incremental Album review row"))?;
        }
    }
    for track in tracks {
        transaction.execute(
            "INSERT INTO tracks(track_key, album_key, path, title, artist_name, musicbrainz_recordingid, musicbrainz_artistid, file_size, file_mtime_ns, updated_at, splined_version) \
             VALUES(?, ?, ?, ?, ?, NULLIF(?, ''), NULLIF(?, ''), ?, ?, ?, ?)",
            params![
                track.indexed_key.clone().unwrap_or_else(|| short_hash(&track.path)),
                track.album_key,
                track.path,
                track.title,
                track.artist_name,
                track.recording_mbid,
                track.artist_mbid,
                track.file_size,
                track.file_mtime_ns,
                now,
                env!("CARGO_PKG_VERSION")
            ],
        ).map_err(db_error("insert incremental track row"))?;
        publish_original_artist_credit(&transaction, &track, &now)?;
    }
    remove_orphaned_artist_credits(&transaction)?;

    transaction
        .execute(
            "DELETE FROM artists WHERE NOT EXISTS (SELECT 1 FROM albums WHERE albums.artist_key=artists.artist_key)",
            [],
        )
        .map_err(db_error("remove empty incremental Artist rows"))?;
    for artist_key in touched_artists {
        let exists = transaction
            .query_row(
                "SELECT 1 FROM artists WHERE artist_key=?",
                [&artist_key],
                |_| Ok(()),
            )
            .optional()
            .map_err(db_error("check incremental Artist aggregate"))?
            .is_some();
        if exists {
            refresh_album_artist_aggregate(&transaction, &artist_key)?;
        }
    }

    let artist_count: i64 = transaction
        .query_row("SELECT count(*) FROM artists", [], |row| row.get(0))
        .map_err(db_error("count incremental Artists"))?;
    let album_count: i64 = transaction
        .query_row("SELECT count(*) FROM albums", [], |row| row.get(0))
        .map_err(db_error("count incremental Albums"))?;
    let track_count: i64 = transaction
        .query_row("SELECT count(*) FROM tracks", [], |row| row.get(0))
        .map_err(db_error("count incremental tracks"))?;
    let review_count: i64 = transaction
        .query_row(
            "SELECT count(*) FROM album_refresh_review_queue",
            [],
            |row| row.get(0),
        )
        .map_err(db_error("count incremental review rows"))?;
    let signature = expected_signature(config, mapper.canonical_root());
    let folders = json!({
        "artists": artist_count,
        "albums": album_count,
        "review_queue": review_count,
    });
    transaction.execute(
        "INSERT INTO picker_inventory(inventory_key, signature_json, folders_json, generated_at, splined_version) VALUES(?, ?, ?, ?, ?) \
         ON CONFLICT(inventory_key) DO UPDATE SET signature_json=excluded.signature_json, folders_json=excluded.folders_json, generated_at=excluded.generated_at, splined_version=excluded.splined_version",
        params![INVENTORY_KEY, signature.to_string(), folders.to_string(), now, env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("publish incremental media-index inventory"))?;
    let details = json!({
        "mode": "incremental",
        "artists": artist_count,
        "albums": album_count,
        "tracks": track_count,
        "changed_albums": rows.len(),
        "removed_albums": removed_count,
        "album_tag_reads": tag_reads,
        "album_tag_reuses": tag_reuses,
        "track_tag_reads": track_tag_reads,
        "track_tag_reuses": track_tag_reuses,
        "track_credit_index_version": TRACK_CREDIT_INDEX_VERSION,
    });
    transaction.execute(
        "INSERT INTO cache_history(cache_key, cache_type, album_key, action, payload_json, splined_version, event_at) VALUES(?, 'picker_inventory', NULL, ?, ?, ?, ?)",
        params![INVENTORY_KEY, reason, details.to_string(), env!("CARGO_PKG_VERSION"), now],
    ).map_err(db_error("write incremental media-index audit"))?;
    transaction.execute(
        "INSERT INTO db_maintenance_state(action_name, completed_at, details_json, splined_version) VALUES('media-index-refresh', ?, ?, ?) \
         ON CONFLICT(action_name) DO UPDATE SET completed_at=excluded.completed_at, details_json=excluded.details_json, splined_version=excluded.splined_version",
        params![now, details.to_string(), env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("write incremental media-index maintenance"))?;
    transaction
        .commit()
        .map_err(db_error("commit incremental media-index transaction"))?;
    connection
        .execute_batch("PRAGMA optimize;")
        .map_err(db_error("optimize incremental media index"))?;
    Ok(())
}

#[allow(clippy::too_many_arguments)]
fn promote_rows(
    connection: &mut Connection,
    config: &Config,
    mapper: &PathMapper,
    rows: &[AlbumRow],
    tracks: &[TrackRow],
    existing: &HashMap<String, ExistingAlbum>,
    reason: &str,
    tag_reads: i64,
    tag_reuses: i64,
    track_tag_reads: i64,
    track_tag_reuses: i64,
    now: &str,
) -> Result<(), String> {
    let transaction = connection
        .transaction()
        .map_err(db_error("start media-index transaction"))?;
    for previous in existing.values() {
        let replacement = rows
            .iter()
            .find(|row| row.album_key.eq_ignore_ascii_case(&previous.album_key));
        if replacement.is_none_or(|row| !previous.path.eq_ignore_ascii_case(&row.path)) {
            let reason = if replacement.is_some() {
                "moved"
            } else {
                "removed"
            };
            transaction.execute(
                "INSERT INTO retired_album_paths(album_key, album_path, reason, retired_at, splined_version) VALUES(?, ?, ?, ?, ?) \
                 ON CONFLICT(album_key) DO UPDATE SET album_path=excluded.album_path, reason=excluded.reason, retired_at=excluded.retired_at, splined_version=excluded.splined_version",
                params![previous.album_key, previous.path, reason, now, env!("CARGO_PKG_VERSION")],
            ).map_err(db_error("record retired Album path"))?;
        }
    }
    transaction
        .execute("DELETE FROM tracks", [])
        .map_err(db_error("replace track index"))?;
    transaction
        .execute("DELETE FROM albums", [])
        .map_err(db_error("replace Album index"))?;
    transaction
        .execute("DELETE FROM artists", [])
        .map_err(db_error("replace Artist index"))?;
    transaction
        .execute("DELETE FROM album_refresh_review_queue", [])
        .map_err(db_error("replace Album review queue"))?;
    let mut artists = BTreeMap::<String, (&AlbumRow, Vec<&AlbumRow>)>::new();
    for row in rows {
        artists
            .entry(row.artist_key.clone())
            .or_insert_with(|| (row, Vec::new()))
            .1
            .push(row);
    }
    for (key, (first, albums)) in &artists {
        let aggregate = aggregate_status(albums.iter().map(|row| row.status.as_str()));
        let counts = status_counts(albums.iter().map(|row| row.status.as_str()));
        transaction.execute(
            "INSERT INTO artists(artist_key, artist_name, artist_sort, musicbrainz_artistid, primary_path, status, album_count, unprocessed_count, processed_count, bypassed_count, timeout_count, created_at, updated_at, last_seen_at, splined_version) \
             VALUES(?, ?, ?, NULLIF(?, ''), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            params![key, first.artist_name, first.artist_sort, first.artist_mbid, first.artist_primary_path, aggregate, albums.len() as i64, counts.0, counts.1, counts.2, counts.3, now, now, now, env!("CARGO_PKG_VERSION")],
        ).map_err(db_error("insert Artist index row"))?;
    }
    for row in rows {
        insert_album(&transaction, row, now)?;
        if let Some((base_key, _)) = row.album_key.split_once(":copy:") {
            let existing_path = rows
                .iter()
                .find(|candidate| candidate.album_key.eq_ignore_ascii_case(base_key))
                .map(|candidate| candidate.path.as_str())
                .unwrap_or("");
            transaction.execute(
                "INSERT INTO album_refresh_review_queue(album_key, requested_at, source, details_json, splined_version) VALUES(?, ?, 'duplicate-tag-identity', ?, ?)",
                params![row.album_key, now, json!({"base_key": base_key, "existing_path": existing_path, "duplicate_path": row.path}).to_string(), env!("CARGO_PKG_VERSION")],
            ).map_err(db_error("insert Album review row"))?;
        }
    }
    for track in tracks {
        transaction.execute(
            "INSERT INTO tracks(track_key, album_key, path, title, artist_name, musicbrainz_recordingid, musicbrainz_artistid, file_size, file_mtime_ns, updated_at, splined_version) \
             VALUES(?, ?, ?, ?, ?, NULLIF(?, ''), NULLIF(?, ''), ?, ?, ?, ?)",
            params![
                track.indexed_key.clone().unwrap_or_else(|| short_hash(&track.path)),
                track.album_key,
                track.path,
                track.title,
                track.artist_name,
                track.recording_mbid,
                track.artist_mbid,
                track.file_size,
                track.file_mtime_ns,
                now,
                env!("CARGO_PKG_VERSION")
            ],
        ).map_err(db_error("insert track index row"))?;
        publish_original_artist_credit(&transaction, &track, &now)?;
    }
    remove_orphaned_artist_credits(&transaction)?;
    let signature = expected_signature(config, mapper.canonical_root());
    let review_count = rows
        .iter()
        .filter(|row| row.album_key.contains(":copy:"))
        .count();
    let folders =
        json!({"artists": artists.len(), "albums": rows.len(), "review_queue": review_count});
    transaction.execute(
        "INSERT INTO picker_inventory(inventory_key, signature_json, folders_json, generated_at, splined_version) VALUES(?, ?, ?, ?, ?) \
         ON CONFLICT(inventory_key) DO UPDATE SET signature_json=excluded.signature_json, folders_json=excluded.folders_json, generated_at=excluded.generated_at, splined_version=excluded.splined_version",
        params![INVENTORY_KEY, signature.to_string(), folders.to_string(), now, env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("publish media-index inventory"))?;
    transaction.execute(
        "INSERT INTO cache_history(cache_key, cache_type, album_key, action, payload_json, splined_version, event_at) VALUES(?, 'picker_inventory', NULL, ?, ?, ?, ?)",
        params![INVENTORY_KEY, reason, json!({"artists": artists.len(), "albums": rows.len(), "tracks": tracks.len(), "album_tag_reads": tag_reads, "album_tag_reuses": tag_reuses, "track_tag_reads": track_tag_reads, "track_tag_reuses": track_tag_reuses, "track_credit_index_version": TRACK_CREDIT_INDEX_VERSION}).to_string(), env!("CARGO_PKG_VERSION"), now],
    ).map_err(db_error("write media-index audit"))?;
    transaction.execute(
        "INSERT INTO db_maintenance_state(action_name, completed_at, details_json, splined_version) VALUES('media-index-refresh', ?, ?, ?) \
         ON CONFLICT(action_name) DO UPDATE SET completed_at=excluded.completed_at, details_json=excluded.details_json, splined_version=excluded.splined_version",
        params![now, json!({"reason": reason, "albums": rows.len(), "tracks": tracks.len(), "album_tag_reads": tag_reads, "album_tag_reuses": tag_reuses, "track_tag_reads": track_tag_reads, "track_tag_reuses": track_tag_reuses, "track_credit_index_version": TRACK_CREDIT_INDEX_VERSION}).to_string(), env!("CARGO_PKG_VERSION")],
    ).map_err(db_error("write media-index maintenance"))?;
    transaction
        .commit()
        .map_err(db_error("commit media-index transaction"))?;
    connection
        .execute_batch("ANALYZE; PRAGMA optimize;")
        .map_err(db_error("optimize media index"))?;
    Ok(())
}

fn insert_album(transaction: &Transaction<'_>, row: &AlbumRow, now: &str) -> Result<(), String> {
    transaction.execute(
        "INSERT INTO albums(album_key, artist_key, album_name, album_sort, musicbrainz_albumid, musicbrainz_releasegroupid, release_year, compilation, path, representative_file, representative_size, representative_mtime_ns, tag_signature, track_count, inventory_fingerprint, status, cover_required, cover_found, cover_path, cover_name, cover_format, cover_width, cover_height, artwork_jpeg, artwork_png, artwork_webp, artwork_other, root_files, cover_files, cover_names_json, local_art_json, other_filenames_json, webp_found, webp_size_mb, webp_resolution, webp_conversion, processed_at, bypassed, timeout_until, selected_source, created_at, updated_at, last_seen_at, splined_version) \
         VALUES(:album_key, :artist_key, :album_name, :album_sort, NULLIF(:album_mbid, ''), NULLIF(:release_group_mbid, ''), NULLIF(:release_year, ''), :compilation, :path, :representative_file, :representative_size, :representative_mtime_ns, :tag_signature, :track_count, :inventory_fingerprint, :status, 1, :cover_found, NULLIF(:cover_path, ''), NULLIF(:cover_name, ''), NULLIF(:cover_format, ''), :cover_width, :cover_height, :artwork_jpeg, :artwork_png, :artwork_webp, :artwork_other, :root_files, :cover_files, :cover_names_json, :local_art_json, :other_filenames_json, :webp_found, :webp_size_mb, NULLIF(:webp_resolution, ''), :webp_conversion, :processed_at, :bypassed, :timeout_until, :selected_source, :created_at, :updated_at, :last_seen_at, :version)",
        named_params! {
            ":album_key": row.album_key, ":artist_key": row.artist_key, ":album_name": row.album_name,
            ":album_sort": row.album_sort, ":album_mbid": row.album_mbid, ":release_group_mbid": row.release_group_mbid,
            ":release_year": row.release_year, ":compilation": i64::from(row.compilation), ":path": row.path,
            ":representative_file": row.representative_file, ":representative_size": row.representative_size,
            ":representative_mtime_ns": row.representative_mtime_ns, ":tag_signature": row.tag_signature,
            ":track_count": row.track_count, ":inventory_fingerprint": row.inventory_fingerprint, ":status": row.status,
            ":cover_found": i64::from(row.cover_found), ":cover_path": row.cover_path, ":cover_name": row.cover_name,
            ":cover_format": row.cover_format, ":cover_width": row.cover_width, ":cover_height": row.cover_height,
            ":artwork_jpeg": row.artwork_jpeg, ":artwork_png": row.artwork_png, ":artwork_webp": row.artwork_webp,
            ":artwork_other": row.artwork_other, ":root_files": row.root_files, ":cover_files": row.cover_files,
            ":cover_names_json": row.cover_names_json, ":local_art_json": row.local_art_json,
            ":other_filenames_json": row.other_filenames_json, ":webp_found": i64::from(row.webp_found),
            ":webp_size_mb": row.webp_size_mb, ":webp_resolution": row.webp_resolution,
            ":webp_conversion": i64::from(row.webp_conversion), ":processed_at": row.processed_at,
            ":bypassed": i64::from(row.bypassed), ":timeout_until": row.timeout_until,
            ":selected_source": row.selected_source, ":created_at": row.created_at, ":updated_at": now,
            ":last_seen_at": now, ":version": env!("CARGO_PKG_VERSION"),
        },
    ).map_err(db_error("insert Album index row"))?;
    Ok(())
}

/// Join verified COMP records by exact indexed Track path and physical Album
/// ancestors. The legacy LIKE join compared each record to every COMP Album.
fn load_compilation_track_snapshots(
    connection: &Connection,
    mapper: &PathMapper,
) -> Result<HashMap<String, Vec<MediaTrackSnapshot>>, String> {
    let mut verified = connection
        .prepare(
            "SELECT track_path FROM compilation_track_artwork
         WHERE outcome IN ('embedded-replaced','embedded-existing') ORDER BY track_path",
        )
        .map_err(db_error("prepare verified COMP paths"))?;
    let verified = verified
        .query_map([], |row| row.get::<_, String>(0))
        .map_err(db_error("query verified COMP paths"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("read verified COMP paths"))?;
    let verified_paths = verified
        .iter()
        .map(|value| value.to_ascii_lowercase())
        .collect::<HashSet<_>>();

    let mut folders = HashMap::<String, Vec<String>>::new();
    let mut albums = connection
        .prepare(
            "SELECT album_key,path FROM albums WHERE trim(COALESCE(musicbrainz_albumid,''))=''",
        )
        .map_err(db_error("prepare COMP Album paths"))?;
    for row in albums
        .query_map([], |row| {
            Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?))
        })
        .map_err(db_error("query COMP Album paths"))?
    {
        let (key, path) = row.map_err(db_error("read COMP Album path"))?;
        folders
            .entry(path.trim_end_matches(['/', '\\']).to_ascii_lowercase())
            .or_default()
            .push(key.to_ascii_lowercase());
    }

    let mut tracks = connection
        .prepare(
            "SELECT tracks.album_key,tracks.path,tracks.title,tracks.artist_name
         FROM tracks JOIN albums ON tracks.album_key=albums.album_key
         WHERE trim(COALESCE(albums.musicbrainz_albumid,''))=''
         ORDER BY tracks.path COLLATE NOCASE,tracks.path",
        )
        .map_err(db_error("prepare cached compilation tracks"))?;
    let mut projected = HashMap::<String, BTreeMap<String, MediaTrackSnapshot>>::new();
    for row in tracks
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                row.get::<_, String>(1)?,
                row.get::<_, String>(2)?,
                row.get::<_, String>(3)?,
            ))
        })
        .map_err(db_error("query cached compilation tracks"))?
    {
        let (key, path, title, artist) = row.map_err(db_error("read cached compilation track"))?;
        let local = mapper.to_local(&path)?;
        let track = projected
            .entry(key.to_ascii_lowercase())
            .or_default()
            .entry(local.to_ascii_lowercase())
            .or_insert_with(|| MediaTrackSnapshot {
                path: local,
                title: String::new(),
                artist: String::new(),
                embedded_artwork_recorded: false,
            });
        if track.title.trim().is_empty() {
            track.title = title;
        }
        if track.artist.trim().is_empty() {
            track.artist = artist;
        }
        track.embedded_artwork_recorded |= verified_paths.contains(&path.to_ascii_lowercase());
    }
    for path in verified {
        let mut remaining = path.as_str();
        while let Some((parent, _)) = remaining.rsplit_once(['/', '\\']) {
            if let Some(keys) = folders.get(&parent.to_ascii_lowercase()) {
                let local = mapper.to_local(&path)?;
                let identity = local.to_ascii_lowercase();
                for key in keys {
                    projected
                        .entry(key.clone())
                        .or_default()
                        .entry(identity.clone())
                        .and_modify(|track| track.embedded_artwork_recorded = true)
                        .or_insert_with(|| MediaTrackSnapshot {
                            path: local.clone(),
                            title: String::new(),
                            artist: String::new(),
                            embedded_artwork_recorded: true,
                        });
                }
            }
            remaining = parent;
        }
    }
    Ok(projected
        .into_iter()
        .map(|(key, tracks)| (key, tracks.into_values().collect()))
        .collect())
}

fn load_snapshot(
    connection: &Connection,
    db_path: &Path,
    mapper: &PathMapper,
) -> Result<MediaSnapshot, String> {
    let transaction = connection
        .unchecked_transaction()
        .map_err(db_error("pin Select Media inventory"))?;
    load_pinned_snapshot(&transaction, db_path, mapper)
}

fn load_pinned_snapshot(
    connection: &Connection,
    db_path: &Path,
    mapper: &PathMapper,
) -> Result<MediaSnapshot, String> {
    let compilation_tracks = load_compilation_track_snapshots(connection, mapper)?;

    let mut statement = connection.prepare(
        "SELECT albums.album_key, artists.artist_name, albums.album_name, albums.path, albums.representative_file, albums.status, albums.compilation, albums.track_count, COALESCE(albums.release_year,''), albums.cover_found, albums.local_art_json, COALESCE(albums.cover_path,''), COALESCE(albums.cover_name,''), COALESCE(albums.cover_format,''), COALESCE(albums.cover_width,0), COALESCE(albums.cover_height,0), COALESCE(albums.root_files,0), COALESCE(albums.cover_files,0), albums.processed_at, albums.timeout_until, albums.selected_source, COALESCE(albums.musicbrainz_albumid,''), COALESCE(albums.musicbrainz_releasegroupid,''), COALESCE(artists.musicbrainz_artistid,'') \
         FROM albums JOIN artists ON artists.artist_key=albums.artist_key ORDER BY albums.path COLLATE NOCASE",
    ).map_err(db_error("prepare Select Media snapshot"))?;
    let albums = statement
        .query_map([], |row| {
            let canonical_path: String = row.get(3)?;
            let local_path = mapper
                .to_local(&canonical_path)
                .map_err(|error| rusqlite::Error::ToSqlConversionFailure(error.into()))?;
            let representative: String = row.get(4)?;
            let physical_artist = physical_artist_name(mapper.local_root(), Path::new(&local_path));
            let local_art_json: String = row.get(10)?;
            let processed_at: Option<String> = row.get(18)?;
            let selected_source: Option<String> = row.get(20)?;
            let stored_status: String = row.get(5)?;
            let compilation = row.get::<_, i64>(6)? != 0;
            let album_mbid: String = row.get(21)?;
            let fallback_album = album_mbid.trim().is_empty();
            let indexed_root_files = row.get::<_, i64>(16)?;
            let indexed_cover_files = row.get::<_, i64>(17)?;
            let mut status = if stored_status.eq_ignore_ascii_case("processed")
                && !has_processed_evidence(processed_at.as_deref(), selected_source.as_deref())
            {
                "unprocessed".to_string()
            } else {
                stored_status
            };
            let album_key: String = row.get(0)?;
            let cached_tracks = compilation_tracks
                .get(&album_key.to_ascii_lowercase())
                .cloned()
                .unwrap_or_default();
            let track_count: i64 = row.get(7)?;
            let completed_tracks = cached_tracks
                .iter()
                .filter(|track| track.embedded_artwork_recorded)
                .count() as i64;
            // A targeted review may have left a stale one-track progress row.
            // Project fallback status from the album-wide ledger on load so
            // existing libraries recover without rewriting their audio files.
            if fallback_album
                && track_count > 0
                && completed_tracks > 0
                && !matches!(status.as_str(), "bypassed" | "timeout")
            {
                status = if completed_tracks >= track_count {
                    "processed".to_string()
                } else {
                    "incomplete".to_string()
                };
            }
            let tagged_artist: String = row.get(1)?;
            Ok(MediaAlbumSnapshot {
                album_key: album_key.clone(),
                artist: if tagged_artist.trim().is_empty() {
                    physical_artist
                } else {
                    tagged_artist.clone()
                },
                tagged_artist,
                title: row.get(2)?,
                path: local_path,
                representative_file: mapper.to_local(&representative).unwrap_or_default(),
                status,
                compilation,
                compilation_track_art_eligible: album_mbid.trim().is_empty(),
                compilation_tracks: cached_tracks,
                track_count,
                compilation_completed_tracks: completed_tracks.min(track_count.max(0)),
                release_year: row.get(8)?,
                artist_mbid: row.get(23)?,
                album_mbid: album_mbid.clone(),
                release_group_mbid: row.get(22)?,
                has_local_artwork: !fallback_album && row.get::<_, i64>(9)? != 0,
                local_artwork_files: if fallback_album {
                    Vec::new()
                } else {
                    mapper.json_paths_to_local(&local_art_json)
                },
                cover_path: if fallback_album {
                    String::new()
                } else {
                    mapper
                        .to_local(&row.get::<_, String>(11)?)
                        .unwrap_or_default()
                },
                cover_name: if fallback_album {
                    String::new()
                } else {
                    row.get(12)?
                },
                cover_format: if fallback_album {
                    String::new()
                } else {
                    row.get(13)?
                },
                cover_width: if fallback_album { 0 } else { row.get(14)? },
                cover_height: if fallback_album { 0 } else { row.get(15)? },
                root_files: if fallback_album {
                    indexed_root_files.saturating_sub(indexed_cover_files)
                } else {
                    indexed_root_files
                },
                cover_files: if fallback_album {
                    0
                } else {
                    indexed_cover_files
                },
                processed_at,
                timeout_until: row.get(19)?,
                selected_source,
            })
        })
        .map_err(db_error("read Select Media snapshot"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("decode Select Media snapshot"))?;
    Ok(MediaSnapshot {
        schema_version: SCHEMA_VERSION,
        database_path: db_path.to_string_lossy().into_owned(),
        canonical_root: mapper.canonical_root().to_string(),
        local_root: mapper.local_root().to_string(),
        albums,
        artist_catalog: Some(read_artist_catalog_inventory(connection)?),
    })
}

fn load_existing(connection: &Connection) -> Result<HashMap<String, ExistingAlbum>, String> {
    let mut statement = connection.prepare(
        "SELECT albums.album_key, albums.artist_key, artists.artist_name, COALESCE(artists.artist_sort,''), albums.album_name, COALESCE(albums.album_sort,''), COALESCE(albums.musicbrainz_albumid,''), COALESCE(albums.musicbrainz_releasegroupid,''), COALESCE(artists.musicbrainz_artistid,''), COALESCE(albums.release_year,''), albums.compilation, albums.path, COALESCE(albums.representative_file,''), COALESCE(albums.representative_size,0), COALESCE(albums.representative_mtime_ns,0), albums.tag_signature, albums.track_count, COALESCE(albums.inventory_fingerprint,''), albums.status, albums.processed_at, albums.bypassed, albums.timeout_until, albums.selected_source, albums.created_at \
         FROM albums JOIN artists ON artists.artist_key=albums.artist_key",
    ).map_err(db_error("prepare existing media index"))?;
    let values = statement
        .query_map([], |row| {
            Ok(ExistingAlbum {
                album_key: row.get(0)?,
                artist_key: row.get(1)?,
                artist_name: row.get(2)?,
                artist_sort: row.get(3)?,
                album_name: row.get(4)?,
                album_sort: row.get(5)?,
                album_mbid: row.get(6)?,
                release_group_mbid: row.get(7)?,
                artist_mbid: row.get(8)?,
                release_year: row.get(9)?,
                compilation: row.get::<_, i64>(10)? != 0,
                path: row.get(11)?,
                representative_file: row.get(12)?,
                representative_size: row.get(13)?,
                representative_mtime_ns: row.get(14)?,
                tag_signature: row.get(15)?,
                track_count: row.get(16)?,
                inventory_fingerprint: row.get(17)?,
                status: row.get(18)?,
                processed_at: row.get(19)?,
                bypassed: row.get::<_, i64>(20)? != 0,
                timeout_until: row.get(21)?,
                selected_source: row.get(22)?,
                created_at: row.get(23)?,
            })
        })
        .map_err(db_error("read existing media index"))?;
    let mut output = HashMap::new();
    for value in values {
        let value = value.map_err(db_error("decode existing media index"))?;
        output.insert(value.path.to_lowercase(), value);
    }
    Ok(output)
}

fn load_existing_tracks(connection: &Connection) -> Result<HashMap<String, ExistingTrack>, String> {
    let mut statement = connection
        .prepare(
            "SELECT path, title, artist_name, COALESCE(musicbrainz_recordingid,''), \
             COALESCE(musicbrainz_artistid,''), file_size, file_mtime_ns, track_key FROM tracks",
        )
        .map_err(db_error("prepare existing track index"))?;
    let values = statement
        .query_map([], |row| {
            Ok((
                row.get::<_, String>(0)?,
                ExistingTrack {
                    key: row.get(7)?,
                    title: row.get(1)?,
                    artist_name: row.get(2)?,
                    recording_mbid: row.get(3)?,
                    artist_mbid: row.get(4)?,
                    file_size: row.get(5)?,
                    file_mtime_ns: row.get(6)?,
                },
            ))
        })
        .map_err(db_error("read existing track index"))?;
    let mut output = HashMap::new();
    for value in values {
        let (path, track) = value.map_err(db_error("decode existing track index"))?;
        output.insert(casefold(&path), track);
    }
    Ok(output)
}

fn query_existing_album(
    connection: &Connection,
    predicate: &str,
    value: &str,
) -> Result<Option<ExistingAlbum>, String> {
    let sql = format!(
        "SELECT albums.album_key, albums.artist_key, artists.artist_name, COALESCE(artists.artist_sort,''), albums.album_name, COALESCE(albums.album_sort,''), COALESCE(albums.musicbrainz_albumid,''), COALESCE(albums.musicbrainz_releasegroupid,''), COALESCE(artists.musicbrainz_artistid,''), COALESCE(albums.release_year,''), albums.compilation, albums.path, COALESCE(albums.representative_file,''), COALESCE(albums.representative_size,0), COALESCE(albums.representative_mtime_ns,0), albums.tag_signature, albums.track_count, COALESCE(albums.inventory_fingerprint,''), albums.status, albums.processed_at, albums.bypassed, albums.timeout_until, albums.selected_source, albums.created_at \
         FROM albums JOIN artists ON artists.artist_key=albums.artist_key WHERE {predicate} LIMIT 1"
    );
    connection
        .query_row(&sql, [value], |row| {
            Ok(ExistingAlbum {
                album_key: row.get(0)?,
                artist_key: row.get(1)?,
                artist_name: row.get(2)?,
                artist_sort: row.get(3)?,
                album_name: row.get(4)?,
                album_sort: row.get(5)?,
                album_mbid: row.get(6)?,
                release_group_mbid: row.get(7)?,
                artist_mbid: row.get(8)?,
                release_year: row.get(9)?,
                compilation: row.get::<_, i64>(10)? != 0,
                path: row.get(11)?,
                representative_file: row.get(12)?,
                representative_size: row.get(13)?,
                representative_mtime_ns: row.get(14)?,
                tag_signature: row.get(15)?,
                track_count: row.get(16)?,
                inventory_fingerprint: row.get(17)?,
                status: row.get(18)?,
                processed_at: row.get(19)?,
                bypassed: row.get::<_, i64>(20)? != 0,
                timeout_until: row.get(21)?,
                selected_source: row.get(22)?,
                created_at: row.get(23)?,
            })
        })
        .optional()
        .map_err(db_error("read existing Album checkpoint source"))
}

fn existing_album_at_path(
    connection: &Connection,
    path: &str,
) -> Result<Option<ExistingAlbum>, String> {
    query_existing_album(connection, "lower(albums.path)=lower(?1)", path)
}

fn existing_album_by_key(
    connection: &Connection,
    album_key: &str,
) -> Result<Option<ExistingAlbum>, String> {
    query_existing_album(connection, "lower(albums.album_key)=lower(?1)", album_key)
}

#[allow(clippy::too_many_arguments)]
fn existing_moved_album(
    connection: &Connection,
    mapper: &PathMapper,
    current_path: &str,
    artwork_signature: &str,
    track_count: i64,
    total_size: i64,
    newest_mtime_ns: i64,
    claimed_keys: &mut HashSet<String>,
) -> Result<Option<ExistingAlbum>, String> {
    let mut statement = connection
        .prepare(
            "SELECT manifest.album_key,manifest.album_path
             FROM catalog_change_manifest manifest
             WHERE manifest.artwork_signature=?1
               AND manifest.track_count=?2 AND manifest.total_size=?3
               AND manifest.newest_mtime_ns=?4
               AND lower(manifest.album_path)<>lower(?5)
             ORDER BY manifest.album_path COLLATE NOCASE",
        )
        .map_err(db_error("prepare moved Album identity lookup"))?;
    let candidates = statement
        .query_map(
            params![
                artwork_signature,
                track_count,
                total_size,
                newest_mtime_ns,
                current_path,
            ],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?)),
        )
        .map_err(db_error("read moved Album identity candidates"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("decode moved Album identity candidates"))?;
    drop(statement);
    for (album_key, album_path) in candidates {
        let claim_key = casefold(&album_key);
        if claimed_keys.contains(&claim_key) {
            continue;
        }
        let local_path = mapper.to_local(&album_path)?;
        if Path::new(&local_path).is_dir() {
            continue;
        }
        let prior = existing_album_by_key(connection, &album_key)?;
        if prior.is_some() {
            claimed_keys.insert(claim_key);
            return Ok(prior);
        }
    }
    Ok(None)
}

fn existing_tracks_for_album(
    connection: &Connection,
    album_key: &str,
) -> Result<HashMap<String, ExistingTrack>, String> {
    let mut statement = connection
        .prepare(
            "SELECT path,title,artist_name,COALESCE(musicbrainz_recordingid,''),
                    COALESCE(musicbrainz_artistid,''),file_size,file_mtime_ns,track_key
             FROM tracks WHERE lower(album_key)=lower(?1)",
        )
        .map_err(db_error("prepare existing Album tracks"))?;
    let rows = statement
        .query_map([album_key], |row| {
            Ok((
                row.get::<_, String>(0)?,
                ExistingTrack {
                    key: row.get(7)?,
                    title: row.get(1)?,
                    artist_name: row.get(2)?,
                    recording_mbid: row.get(3)?,
                    artist_mbid: row.get(4)?,
                    file_size: row.get(5)?,
                    file_mtime_ns: row.get(6)?,
                },
            ))
        })
        .map_err(db_error("read existing Album tracks"))?;
    let mut tracks = HashMap::new();
    for row in rows {
        let (path, track) = row.map_err(db_error("decode existing Album track"))?;
        tracks.insert(casefold(&path), track);
    }
    Ok(tracks)
}

fn fallback_album_inventory_fingerprint(
    album: &AlbumDirectory,
    mapper: &PathMapper,
) -> Result<String, String> {
    Ok(fallback_album_inventory_fingerprint_from_facts(
        &album_track_inventory(album, mapper)?,
        mapper,
    ))
}

struct TrackInventoryFact {
    canonical_path: String,
    size: u64,
    mtime_ns: i64,
}

fn album_track_inventory(
    album: &AlbumDirectory,
    mapper: &PathMapper,
) -> Result<Vec<TrackInventoryFact>, String> {
    album
        .audio_files
        .iter()
        .map(|path| {
            let canonical_path = mapper.to_canonical(&path.to_string_lossy())?;
            let metadata = fs::metadata(path).map_err(|error| {
                format!(
                    "Unable to inspect indexed fallback audio file {}: {error}",
                    path.display()
                )
            })?;
            Ok(TrackInventoryFact {
                canonical_path,
                size: metadata.len(),
                mtime_ns: modified_ns(&metadata),
            })
        })
        .collect()
}

fn fallback_album_inventory_fingerprint_from_facts(
    facts: &[TrackInventoryFact],
    mapper: &PathMapper,
) -> String {
    let mut digest = Sha256::new();
    for fact in facts {
        let normalized = casefold(relative_text(&fact.canonical_path, mapper.canonical_root()))
            .replace('\\', "/");
        digest.update(normalized.as_bytes());
        digest.update([0]);
        digest.update(fact.size.to_le_bytes());
        digest.update(fact.mtime_ns.to_le_bytes());
    }
    format!("{TRACK_INVENTORY_PREFIX}{}", hex_bytes(&digest.finalize()))
}

fn album_artwork_inventory_signature(
    directory: &Path,
    configured_file_name: &str,
) -> Result<String, String> {
    let configured = casefold(if configured_file_name.trim().is_empty() {
        "cover"
    } else {
        configured_file_name.trim()
    });
    let mut entries = fs::read_dir(directory)
        .map_err(|error| {
            format!(
                "Unable to inspect Album artwork manifest {}: {error}",
                directory.display()
            )
        })?
        .filter_map(Result::ok)
        .filter_map(|entry| {
            let path = entry.path();
            let extension = path.extension()?.to_str()?.to_ascii_lowercase();
            if !matches!(extension.as_str(), "jpg" | "jpeg" | "png" | "webp") {
                return None;
            }
            let stem = casefold(path.file_stem()?.to_str()?);
            (stem.starts_with("cover") || stem.starts_with(&configured)).then_some(path)
        })
        .collect::<Vec<_>>();
    entries.sort_by_key(|path| casefold(&path.to_string_lossy()));

    let mut digest = Sha256::new();
    for path in entries {
        let metadata = fs::metadata(&path).map_err(|error| {
            format!(
                "Unable to inspect Album artwork file {}: {error}",
                path.display()
            )
        })?;
        let name = path
            .file_name()
            .and_then(|value| value.to_str())
            .map(casefold)
            .unwrap_or_default();
        digest.update(name.as_bytes());
        digest.update([0]);
        digest.update(metadata.len().to_le_bytes());
        digest.update(modified_ns(&metadata).to_le_bytes());
    }
    Ok(format!("meta1:{}", hex_bytes(&digest.finalize())))
}

fn inspect_cover(
    album: &AlbumDirectory,
    cover_name: &str,
    mapper: &PathMapper,
    ignore_configured_cover: bool,
) -> Result<CoverFacts, String> {
    let mut facts = CoverFacts::default();
    let prefix = casefold(if cover_name.trim().is_empty() {
        "cover"
    } else {
        cover_name.trim()
    });
    let audio = album.audio_files.iter().collect::<HashSet<_>>();
    let mut files = fs::read_dir(&album.path)
        .map_err(|error| {
            format!(
                "Unable to inspect Album material {}: {error}",
                album.path.display()
            )
        })?
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.is_file() && !audio.contains(path))
        .collect::<Vec<_>>();
    files.sort_by_key(|path| casefold(&path.to_string_lossy()));
    let mut canonical: Option<PathBuf> = None;
    let mut largest_webp: Option<(PathBuf, u64)> = None;
    for path in files {
        let name = path
            .file_name()
            .and_then(|value| value.to_str())
            .unwrap_or("")
            .to_string();
        let stem = casefold(
            path.file_stem()
                .and_then(|value| value.to_str())
                .unwrap_or(""),
        );
        if ignore_configured_cover && (stem == "cover" || stem.starts_with(&prefix)) {
            continue;
        }
        facts.root_files += 1;
        let extension = casefold(
            path.extension()
                .and_then(|value| value.to_str())
                .unwrap_or(""),
        );
        let is_image = matches!(extension.as_str(), "jpg" | "jpeg" | "png" | "webp");
        match extension.as_str() {
            "jpg" | "jpeg" => facts.jpeg += 1,
            "png" => facts.png += 1,
            "webp" => facts.webp += 1,
            _ => facts.other += 1,
        }
        if is_image {
            facts
                .local_art
                .push(mapper.to_canonical(&path.to_string_lossy())?);
        }
        if is_image && stem.starts_with(&prefix) {
            facts.cover_files += 1;
            facts.cover_names.push(name);
            if canonical.as_ref().is_none_or(|current| {
                let current_stem = casefold(
                    current
                        .file_stem()
                        .and_then(|value| value.to_str())
                        .unwrap_or(""),
                );
                (stem != prefix, casefold(&path.to_string_lossy()))
                    < (current_stem != prefix, casefold(&current.to_string_lossy()))
            }) {
                canonical = Some(path.clone());
            }
        } else {
            facts.other_filenames.push(name);
        }
        if extension == "webp" {
            let size = fs::metadata(&path).map(|value| value.len()).unwrap_or(0);
            if largest_webp
                .as_ref()
                .is_none_or(|(_, current)| size > *current)
            {
                largest_webp = Some((path, size));
            }
        }
    }
    if let Some(path) = canonical {
        facts.found = true;
        facts.path = mapper.to_canonical(&path.to_string_lossy())?;
        facts.name = path
            .file_name()
            .and_then(|value| value.to_str())
            .unwrap_or("")
            .to_string();
        facts.format = match ImageFormat::from_path(&path) {
            Ok(ImageFormat::Jpeg) => "JPEG".to_string(),
            Ok(ImageFormat::Png) => "PNG".to_string(),
            Ok(ImageFormat::WebP) => "WEBP".to_string(),
            _ => path
                .extension()
                .and_then(|value| value.to_str())
                .unwrap_or("")
                .to_ascii_uppercase(),
        };
        if let Ok((width, height)) = image::image_dimensions(&path) {
            facts.width = Some(width);
            facts.height = Some(height);
        }
    }
    if let Some((path, size)) = largest_webp {
        facts.webp_size_mb = size as f64 / 1_000_000.0;
        if let Ok((width, height)) = image::image_dimensions(path) {
            facts.webp_resolution = format!("{width}x{height}");
            facts.webp_conversion = true;
        }
    }
    Ok(facts)
}

fn has_processed_evidence(processed_at: Option<&str>, selected_source: Option<&str>) -> bool {
    processed_at.is_some_and(|value| !value.trim().is_empty())
        || selected_source.is_some_and(|value| !value.trim().is_empty())
}

fn retained_album_status(album: &ExistingAlbum) -> String {
    if album.status.eq_ignore_ascii_case("processed")
        && !has_processed_evidence(
            album.processed_at.as_deref(),
            album.selected_source.as_deref(),
        )
    {
        "unprocessed".to_string()
    } else {
        album.status.clone()
    }
}

fn repair_cover_only_processed_statuses(connection: &Connection) -> Result<usize, String> {
    let mut statement = connection
        .prepare(
            "SELECT DISTINCT artist_key FROM albums WHERE status='processed' \
             AND coalesce(trim(processed_at), '')='' \
             AND coalesce(trim(selected_source), '')=''",
        )
        .map_err(db_error("prepare cover-only status repair"))?;
    let artist_keys = statement
        .query_map([], |row| row.get::<_, String>(0))
        .map_err(db_error("read cover-only status repair Artists"))?
        .collect::<Result<Vec<_>, _>>()
        .map_err(db_error("collect cover-only status repair Artists"))?;
    drop(statement);
    if artist_keys.is_empty() {
        return Ok(0);
    }
    let repaired = connection
        .execute(
            "UPDATE albums SET status='unprocessed', \
             updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') \
             WHERE status='processed' \
             AND coalesce(trim(processed_at), '')='' \
             AND coalesce(trim(selected_source), '')=''",
            [],
        )
        .map_err(db_error("repair cover-only processed Albums"))?;
    for artist_key in artist_keys {
        refresh_album_artist_aggregate(connection, &artist_key)?;
    }
    Ok(repaired)
}

fn refresh_album_artist_aggregate(connection: &Connection, artist_key: &str) -> Result<(), String> {
    connection.execute(
        "WITH aggregate AS ( \
             SELECT count(*) AS album_count, \
                    coalesce(sum(CASE WHEN status NOT IN ('processed','bypassed','timeout') THEN 1 ELSE 0 END), 0) AS unprocessed_count, \
                    coalesce(sum(CASE WHEN status='processed' THEN 1 ELSE 0 END), 0) AS processed_count, \
                    coalesce(sum(CASE WHEN status='bypassed' THEN 1 ELSE 0 END), 0) AS bypassed_count, \
                    coalesce(sum(CASE WHEN status='timeout' THEN 1 ELSE 0 END), 0) AS timeout_count, \
                    coalesce(max(CASE WHEN status='incomplete' THEN 1 ELSE 0 END), 0) AS has_incomplete \
             FROM albums WHERE artist_key=:artist_key \
         ) \
         UPDATE artists SET \
             status=CASE \
                 WHEN aggregate.bypassed_count > 0 THEN 'contains-bypass' \
                 WHEN aggregate.has_incomplete > 0 THEN 'partial' \
                 WHEN aggregate.album_count > 0 AND aggregate.processed_count + aggregate.timeout_count = aggregate.album_count THEN 'complete' \
                 WHEN aggregate.processed_count + aggregate.timeout_count > 0 THEN 'partial' \
                 ELSE 'unprocessed' END, \
             album_count=aggregate.album_count, \
             unprocessed_count=aggregate.unprocessed_count, \
             processed_count=aggregate.processed_count, \
             bypassed_count=aggregate.bypassed_count, \
             timeout_count=aggregate.timeout_count, \
             updated_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') \
         FROM aggregate WHERE artist_key=:artist_key",
        named_params! { ":artist_key": artist_key },
    ).map_err(db_error("update Artist aggregate"))?;
    Ok(())
}

fn elapsed_ms(started: Instant) -> u64 {
    started.elapsed().as_millis().min(u64::MAX as u128) as u64
}

fn aggregate_status<'a>(statuses: impl Iterator<Item = &'a str>) -> &'static str {
    let values = statuses.collect::<Vec<_>>();
    if values.contains(&"bypassed") {
        "contains-bypass"
    } else if values.contains(&"incomplete") {
        "partial"
    } else if !values.is_empty()
        && values
            .iter()
            .all(|value| *value == "processed" || *value == "timeout")
    {
        "complete"
    } else if values
        .iter()
        .any(|value| matches!(*value, "processed" | "timeout"))
    {
        "partial"
    } else {
        "unprocessed"
    }
}

fn status_counts<'a>(statuses: impl Iterator<Item = &'a str>) -> (i64, i64, i64, i64) {
    let mut values = (0, 0, 0, 0);
    for status in statuses {
        match status {
            "processed" => values.1 += 1,
            "bypassed" => values.2 += 1,
            "timeout" => values.3 += 1,
            _ => values.0 += 1,
        }
    }
    values
}

pub(crate) fn artist_key(name: &str, mbid: &str) -> String {
    if mbid.trim().is_empty() {
        let normalized = crate::artist_unicode::normalized_fold(name)
            .chars()
            .map(|character| {
                if crate::artist_unicode::alphanumeric(character) {
                    character
                } else {
                    ' '
                }
            })
            .collect::<String>()
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        format!(
            "tag:{}",
            if normalized.is_empty() {
                "unknown artist"
            } else {
                &normalized
            }
        )
    } else {
        format!(
            "mbid:{}",
            mbid.split(['\0', '\x1f'])
                .next()
                .unwrap_or_default()
                .trim()
                .to_ascii_lowercase()
        )
    }
}

fn album_key(artist_key: &str, name: &str, tags: &AlbumIndexTags) -> String {
    if !tags.musicbrainz_album_id.trim().is_empty() {
        return format!("mbid:{}", casefold(tags.musicbrainz_album_id.trim()));
    }
    let normalized_name = normalize(name);
    let body = [
        artist_key,
        if normalized_name.is_empty() {
            "unknown album"
        } else {
            &normalized_name
        },
        &casefold(tags.musicbrainz_release_group_id.trim()),
        tags.year.trim(),
        if tags.compilation { "1" } else { "0" },
    ]
    .join("\x1f");
    format!("tag:{}", hex_hash(body.as_bytes()))
}

fn tag_hash(tags: &AlbumIndexTags) -> String {
    let value = json!({
        "album": tags.album, "album_artist": tags.owner_name(), "artist_sort": tags.artist_sort,
        "album_sort": tags.album_sort, "album_mbid": tags.musicbrainz_album_id,
        "release_group_mbid": tags.musicbrainz_release_group_id, "artist_mbid": tags.musicbrainz_album_artist_id,
        "year": tags.year, "compilation": tags.compilation,
    });
    hex_hash(value.to_string().as_bytes())
}

fn normalize(value: &str) -> String {
    value
        .nfkc()
        .case_fold()
        .map(|character| {
            if character.is_alphanumeric() {
                character
            } else {
                ' '
            }
        })
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

fn casefold(value: &str) -> String {
    value.case_fold().collect()
}

/// Presentation identity for Artist catalog aliases. This intentionally
/// matches WebGUI's punctuation-insensitive projection without changing the
/// durable Album/Artist keys stored in SQLite. Folder-safe filename evidence
/// such as `AC-DC` must not create a second selectable Artist beside the
/// authoritative tagged owner `AC/DC`.
pub fn artist_projection_identity(value: &str) -> String {
    crate::artist_unicode::normalized_fold(value)
        .chars()
        .filter(|&character| crate::artist_unicode::alphanumeric(character))
        .collect()
}

pub fn artist_search_literal(value: &str) -> String {
    crate::artist_unicode::search_literal(value)
}

pub fn artist_display_sort_key(value: &str) -> String {
    crate::artist_unicode::sort_key(value)
}

pub fn artist_search_matches(query: &str, candidate: &str) -> bool {
    let literal_query = artist_search_literal(query);
    if literal_query.is_empty() {
        return true;
    }
    artist_search_literal(candidate).contains(&literal_query) || {
        let identity_query = artist_projection_identity(query);
        !identity_query.is_empty()
            && artist_projection_identity(candidate).contains(&identity_query)
    }
}

fn modified_ns(metadata: &fs::Metadata) -> i64 {
    metadata
        .modified()
        .ok()
        .and_then(|value| value.duration_since(UNIX_EPOCH).ok())
        .and_then(|value| i64::try_from(value.as_nanos()).ok())
        .unwrap_or(0)
}

fn representative_unchanged(
    prior: &ExistingAlbum,
    representative_file: &str,
    representative_size: i64,
    representative_mtime_ns: i64,
) -> bool {
    prior
        .representative_file
        .eq_ignore_ascii_case(representative_file)
        && prior.representative_size == representative_size
        && prior.representative_mtime_ns == representative_mtime_ns
}

fn sqlite_now(connection: &Connection) -> Result<String, String> {
    connection
        .query_row("SELECT strftime('%Y-%m-%dT%H:%M:%SZ','now')", [], |row| {
            row.get(0)
        })
        .map_err(db_error("read SQLite clock"))
}

fn physical_artist_name(local_root: &str, album: &Path) -> String {
    album
        .strip_prefix(local_root)
        .ok()
        .and_then(|relative| relative.components().next())
        .map(|value| value.as_os_str().to_string_lossy().into_owned())
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| {
            album
                .parent()
                .and_then(Path::file_name)
                .map(|value| value.to_string_lossy().into_owned())
                .unwrap_or_else(|| "Library".to_string())
        })
}

fn top_artist_path(local_root: &str, album: &Path) -> String {
    let root = Path::new(local_root);
    album
        .strip_prefix(root)
        .ok()
        .and_then(|relative| relative.components().next())
        .map(|component| {
            root.join(component.as_os_str())
                .to_string_lossy()
                .into_owned()
        })
        .unwrap_or_else(|| {
            album
                .parent()
                .unwrap_or(album)
                .to_string_lossy()
                .into_owned()
        })
}

fn trim_root(value: &str) -> String {
    let trimmed = value.trim();
    if trimmed == "/" {
        return "/".to_string();
    }
    if trimmed.len() == 3 && trimmed.as_bytes()[1] == b':' {
        return trimmed.to_string();
    }
    trimmed.trim_end_matches(['/', '\\']).to_string()
}

fn map_root(value: &str, from: &str, to: &str, insensitive: bool) -> Result<String, String> {
    let value_cmp = value.replace('\\', "/");
    let from_cmp = from.replace('\\', "/");
    let matches = if insensitive {
        value_cmp
            .to_lowercase()
            .starts_with(&from_cmp.to_lowercase())
    } else {
        value_cmp.starts_with(&from_cmp)
    };
    if !matches
        || (value_cmp.len() > from_cmp.len()
            && value_cmp.as_bytes().get(from_cmp.len()) != Some(&b'/'))
    {
        return Err(format!(
            "Path {value:?} is outside configured root {from:?}."
        ));
    }
    let relative = value_cmp[from_cmp.len()..].trim_start_matches('/');
    let separator = if to.contains('\\') || (to.len() >= 2 && to.as_bytes()[1] == b':') {
        '\\'
    } else {
        '/'
    };
    let mut output = trim_root(to);
    if !relative.is_empty() {
        output.push(separator);
        output.push_str(&relative.replace(['/', '\\'], &separator.to_string()));
    }
    Ok(output)
}

fn relative_text<'a>(value: &'a str, root: &str) -> &'a str {
    value
        .get(root.len()..)
        .unwrap_or(value)
        .trim_start_matches(['/', '\\'])
}

fn nonempty(value: &str, fallback: &str) -> String {
    if value.trim().is_empty() {
        fallback.to_string()
    } else {
        value.trim().to_string()
    }
}

fn hex_hash(value: &[u8]) -> String {
    hex_bytes(&Sha256::digest(value))
}
fn hex_bytes(value: &[u8]) -> String {
    use std::fmt::Write as _;
    let mut output = String::with_capacity(value.len() * 2);
    for byte in value {
        let _ = write!(output, "{byte:02x}");
    }
    output
}
fn short_hash(value: &str) -> String {
    hex_hash(value.as_bytes())[..12].to_string()
}

fn db_error(context: &'static str) -> impl FnOnce(rusqlite::Error) -> String {
    move |error| format!("Unable to {context}: {error}")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn read_only_wal_transaction_cannot_guard_catalog_publication() {
        let fixture = tempfile::tempdir().unwrap();
        let db = fixture.path().join("splined.db");
        let writer = Connection::open(&db).unwrap();
        writer.pragma_update(None, "journal_mode", "wal").unwrap();
        writer.execute_batch(
            "CREATE TABLE catalog_index_state (
                singleton INTEGER PRIMARY KEY, active_generation_id TEXT, maintenance_generation_id TEXT);
             INSERT INTO catalog_index_state VALUES (1, 'fixture-generation', '');",
        ).unwrap();
        let connection = open_read_only_connection(&db).unwrap();
        let version = publication_data_version(&connection).unwrap();
        let generation = publication_generation(&connection).unwrap();
        let source = CatalogSnapshotSource {
            connection,
            _access: DatabasePathAccess::new(&db, false, false).unwrap(),
            client_lock_path: None,
            behavior: TransactionBehavior::Immediate,
            version,
            generation,
        };
        assert!(matches!(
            source.guard(),
            Err(CatalogPublicationError::Unavailable(_))
        ));
        assert!(source.connection.is_autocommit());
        writer
            .execute(
                "UPDATE catalog_index_state SET active_generation_id='updated' WHERE singleton=1",
                [],
            )
            .unwrap();
    }

    fn id3_test_frame(id: &str, value: &str) -> Vec<u8> {
        let mut payload = vec![3];
        payload.extend_from_slice(value.as_bytes());
        let size = payload.len() as u32;
        let mut frame = Vec::new();
        frame.extend_from_slice(id.as_bytes());
        frame.extend_from_slice(&[
            ((size >> 21) & 0x7f) as u8,
            ((size >> 14) & 0x7f) as u8,
            ((size >> 7) & 0x7f) as u8,
            (size & 0x7f) as u8,
        ]);
        frame.extend_from_slice(&[0, 0]);
        frame.extend_from_slice(&payload);
        frame
    }

    fn write_index_test_track(path: &Path, title: &str, album: &str, album_mbid: &str) {
        let frames = [
            id3_test_frame("TIT2", title),
            id3_test_frame("TPE1", "Incremental Artist"),
            id3_test_frame("TALB", album),
            id3_test_frame("TPE2", "Incremental Artist"),
            id3_test_frame("TXXX", &format!("MUSICBRAINZ_ALBUMID\0{album_mbid}")),
        ];
        write_index_test_frames(path, &frames);
    }

    fn write_index_test_frames(path: &Path, frames: &[Vec<u8>]) {
        let body = frames.iter().flatten().copied().collect::<Vec<_>>();
        let size = body.len() as u32;
        let mut bytes = b"ID3\x04\x00\x00".to_vec();
        bytes.extend_from_slice(&[
            ((size >> 21) & 0x7f) as u8,
            ((size >> 14) & 0x7f) as u8,
            ((size >> 7) & 0x7f) as u8,
            (size & 0x7f) as u8,
        ]);
        bytes.extend_from_slice(&body);
        bytes.extend_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
        fs::write(path, bytes).unwrap();
    }

    #[test]
    fn art004_positioned_local_credits_match_shared_fixture() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        for case in fixture["positioned_credit_cases"].as_array().unwrap() {
            let field = |key: &str| case[key].as_str().unwrap();
            let credits = catalog_credit_slots(
                field("value"),
                field("artist_mbids"),
                field("title"),
                field("filename"),
                field("owner"),
                &crate::artist_separator::ArtistSeparator::parse(field("separator_regex")).unwrap(),
            );
            let actual = credits
                .iter()
                .map(|credit| json!([credit.name, credit.position, credit.mbid, credit.explicit]))
                .collect::<Vec<_>>();
            assert_eq!(Value::Array(actual), case["expected"], "{}", field("id"));
        }
    }

    #[test]
    fn art004_owner_artist_id_alias_conflicts_remain_local_evidence() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        let ids = &fixture["conflicting_owner_artist_ids"];
        let first = ids[0].as_str().unwrap();
        let second = ids[1].as_str().unwrap();
        let temporary = tempfile::TempDir::new().unwrap();
        let path = temporary.path().join("01.mp3");
        write_index_test_frames(
            &path,
            &[
                id3_test_frame("TPE2", "Stage Owner"),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_ALBUMARTISTID\0{first}")),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_RELEASEARTISTID\0{second}")),
            ],
        );
        let (album, track) = read_album_index_tags_and_track_evidence(&path).unwrap();
        assert_eq!(album.musicbrainz_album_artist_id, first);
        assert_eq!(
            track.unwrap().album_artist_mbids,
            Some(format!("{first}\0{second}"))
        );
    }

    #[test]
    fn art004_original_inventory_preserves_owner_and_credit_slots() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        let case = &fixture["local_inventory_case"];
        let album = case["album"].as_str().unwrap();
        let owner = case["album_artist"].as_str().unwrap();
        let album_mbid = case["album_mbid"].as_str().unwrap();
        let join_slots = |key: &str| {
            case[key]
                .as_array()
                .unwrap()
                .iter()
                .map(|value| value.as_str().unwrap())
                .collect::<Vec<_>>()
                .join("\0")
        };
        let names = join_slots("track_artists");
        let ids = join_slots("track_artist_mbids");
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album_folder = library.join("Unrelated physical folder").join(album);
        fs::create_dir_all(&album_folder).unwrap();
        let file = album_folder.join("01.mp3");
        write_index_test_frames(
            &file,
            &[
                id3_test_frame("TIT2", "Fixture track"),
                id3_test_frame("TPE1", &names),
                id3_test_frame("TALB", album),
                id3_test_frame("TPE2", owner),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_ALBUMID\0{album_mbid}")),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_ARTISTID\0{ids}")),
            ],
        );
        let original = fs::read(&file).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let snapshot = media_snapshot(&config, false).unwrap();
        let album_key = format!("mbid:{album_mbid}");
        let connection = Connection::open(&snapshot.database_path).unwrap();
        let owner_key: String = connection
            .query_row(
                "SELECT artist_key FROM albums WHERE album_key=?",
                [&album_key],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(owner_key, case["expected_owner_key"].as_str().unwrap());
        let track: (String, String) = connection
            .query_row(
                "SELECT artist_name,musicbrainz_artistid FROM tracks WHERE album_key=?",
                [&album_key],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .unwrap();
        assert_eq!(track, (names, ids));
        let original_credit: String = connection.query_row(
            "SELECT payload_json FROM cache_entries WHERE album_key=? AND cache_type='art004-track'",
            [&album_key], |row| row.get(0),
        ).unwrap();
        let original_credit: OriginalArtistCredit = serde_json::from_str(&original_credit).unwrap();
        assert_eq!(original_credit.artist, track.0);
        assert_eq!(original_credit.album_artist.as_deref(), Some(owner));
        assert_eq!(original_credit.album_artist_mbids.as_deref(), Some(""));
        assert_eq!(original_credit.tag_source.as_deref(), Some("id3v2"));
        let projected = indexed_artist_catalog_projection(
            &snapshot.database_path,
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();
        let credits = projected.positioned_track_credits[&album_key]
            .values()
            .flatten()
            .map(|credit| json!([credit.name, credit.position, credit.mbid, credit.explicit]))
            .collect::<Vec<_>>();
        assert_eq!(Value::Array(credits), case["positioned_credits"]);
        let original_database = fs::read(&snapshot.database_path).unwrap();
        let incompatible = r"\p{White_Space}+";
        config.scan.artist_separator_regex = incompatible.to_owned();
        let native = Regex::new(incompatible).unwrap();
        assert_eq!(
            canonical_artist_credit_text("Artist Guest", "", &native),
            "Artist\0Guest"
        );
        let retained = media_snapshot(&config, false).unwrap();
        let retained_projection = indexed_artist_catalog_projection(
            &retained.database_path,
            &config.scan.artist_separator_regex,
        )
        .unwrap();
        assert_eq!(
            projected.positioned_track_credits,
            retained_projection.positioned_track_credits
        );
        assert_eq!(
            media_snapshot(&config, true).err().as_deref(),
            Some(crate::artist_separator::REMEDIATION),
        );
        assert_eq!(config.scan.artist_separator_regex, incompatible);
        assert_eq!(
            fs::read(&snapshot.database_path).unwrap(),
            original_database
        );
        config.scan.artist_separator_regex =
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX.to_owned();
        // An inventory publication after this snapshot belongs to the next
        // load, including the Artist credits and category decisions.
        connection.execute(
            "UPDATE tracks SET artist_name='Replacement',musicbrainz_artistid=NULL WHERE album_key=?",
            [&album_key],
        ).unwrap();
        connection
            .execute("DELETE FROM cache_entries WHERE album_key=?", [&album_key])
            .unwrap();
        let mut state = crate::application::LibraryState::from_snapshot(snapshot).unwrap();
        state.configure_library_categories(&config);
        let expected_names = case["expected_artist_names"]
            .as_array()
            .unwrap()
            .iter()
            .map(|value| value.as_str().unwrap())
            .collect::<Vec<_>>();
        let rows = state.rows();
        assert_eq!(
            rows.iter()
                .map(|row| row.primary.as_str())
                .collect::<Vec<_>>(),
            expected_names
        );
        assert!(rows.iter().all(|row| row.album_count == 1));
        state.set_artist_filter(case["literal_artist_query"].as_str().unwrap());
        assert_eq!(state.rows()[0].primary, expected_names[0]);
        assert_eq!(state.rows().len(), 1);
        assert!(state.focus_artist(expected_names[0]));
        assert_eq!(
            state
                .catalog_artist_appearances(expected_names[0])
                .featured_album_keys,
            BTreeSet::from([album_key])
        );
        assert_eq!(fs::read(file).unwrap(), original);
    }

    #[test]
    fn art004_verified_album_embed_preserves_original_credit_and_conflicts() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        let case = &fixture["backslash_inventory_case"];
        let text = |key: &str| case[key].as_str().unwrap();
        let ids = case["track_artist_mbids"].as_array().unwrap();
        let owner_mbid = ids[0].as_str().unwrap();
        let guest_mbid = ids[1].as_str().unwrap();
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join(text("owner")).join(text("joined_album"));
        fs::create_dir_all(&album).unwrap();
        let other_album = library
            .join("A Great Big World")
            .join("Is There Anybody Out There");
        fs::create_dir_all(&other_album).unwrap();
        write_index_test_frames(
            &other_album.join("01.mp3"),
            &[
                id3_test_frame("TIT2", text("other_track_title")),
                id3_test_frame("TALB", text("other_album")),
                id3_test_frame("TPE2", text("owner")),
                id3_test_frame("TPE1", text("owner")),
            ],
        );
        let file = album.join("01.mp3");
        let release = text("release_id");
        write_index_test_frames(
            &file,
            &[
                id3_test_frame("TIT2", text("track_title")),
                id3_test_frame("TALB", text("joined_album")),
                id3_test_frame("TPE2", text("owner")),
                id3_test_frame("TPE1", text("joined_credit")),
                id3_test_frame(
                    "TXXX",
                    &format!("MUSICBRAINZ_ARTISTID\0{owner_mbid}; {guest_mbid}"),
                ),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_ALBUMARTISTID\0{owner_mbid}")),
                id3_test_frame(
                    "TXXX",
                    &format!(
                        "MusicBrainz Release Artist Id\0{}",
                        text("conflicting_owner_mbid")
                    ),
                ),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_ALBUMID\0{release}")),
            ],
        );
        let mut bytes = fs::read(&file).unwrap();
        bytes.truncate(bytes.len() - 4);
        let audio_start = bytes.len();
        bytes.resize(audio_start + 417 * 8, 0);
        for frame in bytes[audio_start..].chunks_exact_mut(417) {
            frame[..4].copy_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
        }
        fs::write(&file, bytes).unwrap();
        let original = temp.path().join("untouched.mp3");
        fs::copy(&file, &original).unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.scan.scan_mode_timeout = crate::config::ScanTimeout(0.0);
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let snapshot = media_snapshot(&config, false).unwrap();
        let album_key = format!("mbid:{release}");
        let connection = Connection::open(&snapshot.database_path).unwrap();
        let assert_artist = |snapshot: MediaSnapshot| {
            let projection = indexed_artist_catalog_projection(
                &snapshot.database_path,
                &config.scan.artist_separator_regex,
            )
            .unwrap();
            let slots = projection.positioned_track_credits[&album_key]
                .values()
                .flatten()
                .map(|credit| json!([credit.name, credit.position, credit.mbid, credit.explicit]))
                .collect::<Vec<_>>();
            assert_eq!(Value::Array(slots), case["positioned_credits"]);
            assert_eq!(projection.owner_labels[&album_key].name, text("owner"));
            assert_eq!(
                projection.owner_keys[&album_key],
                format!("mbid:{owner_mbid}")
            );
            let mut state = crate::application::LibraryState::from_snapshot(snapshot).unwrap();
            state.set_artist_filter(text("query"));
            let rows = state.rows();
            assert_eq!(
                rows.iter()
                    .map(|row| (row.primary.as_str(), row.album_count))
                    .collect::<Vec<_>>(),
                [(text("owner"), 2)]
            );
            assert!(state.focus_artist(text("owner")));
            let overview_titles = state
                .artist_state_album_indices(text("owner"))
                .into_iter()
                .map(|index| state.albums[index].snapshot.title.as_str())
                .collect::<BTreeSet<_>>();
            assert_eq!(
                overview_titles,
                BTreeSet::from([text("other_album"), text("joined_album")])
            );
            assert_eq!(
                state
                    .catalog_artist_appearances(text("guest"))
                    .featured_album_keys,
                BTreeSet::from([album_key.clone()])
            );
        };
        let read = || -> (OriginalArtistCredit, i64, i64) {
            connection.query_row(
                "SELECT evidence.payload_json,tracks.file_size,tracks.file_mtime_ns
                 FROM tracks JOIN cache_entries evidence ON evidence.cache_key='art004:track:'||tracks.track_key
                 WHERE tracks.album_key=?1",
                [&album_key],
                |row| Ok((serde_json::from_str(&row.get::<_, String>(0)?).unwrap(), row.get(1)?, row.get(2)?)),
            ).unwrap()
        };
        let (before, before_size, _) = read();
        assert_eq!(before.artist, text("joined_credit"));
        assert_eq!(
            catalog_ordered_mbids(&before.mbids),
            [owner_mbid, guest_mbid]
        );
        assert!(!before.album_artist_mbids.as_deref().unwrap().is_empty());
        assert_artist(snapshot);
        let mut artwork = std::io::Cursor::new(Vec::new());
        image::DynamicImage::new_rgb8(4, 4)
            .write_to(&mut artwork, image::ImageFormat::Png)
            .unwrap();
        crate::embedded_artwork::replace_embedded_front(&file, artwork.get_ref()).unwrap();
        crate::artwork_integrity::verify_only_front_artwork(&original, &file).unwrap();
        assert_eq!(
            detect_media_index_changes(&config)
                .unwrap()
                .membership_counts(),
            (0, 0, 0)
        );
        record_album_outcome(&config, &album, "installed", Some("embed-queue")).unwrap();
        let (after, size, mtime) = read();
        assert_ne!(before_size, size);
        assert_eq!(
            after,
            OriginalArtistCredit {
                file_size: size,
                file_mtime_ns: mtime,
                ..before
            }
        );
        assert_artist(media_snapshot(&config, false).unwrap());
        connection
            .execute(
                "DELETE FROM cache_entries WHERE album_key=?1 AND cache_type='art004-track'",
                [&album_key],
            )
            .unwrap();
        assert_artist(media_snapshot(&config, false).unwrap());
        assert_artist(media_snapshot(&config, true).unwrap());
    }

    #[test]
    fn art004_authoritative_local_owner_labels_use_album_counts_without_category_roots() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        let case = &fixture["local_inventory_case"]["owner_label_evidence"];
        let owner_id = case["artist_mbid"].as_str().unwrap();
        let temporary = tempfile::tempdir().unwrap();
        let library = temporary.path().join("music");
        for album in case["albums"].as_array().unwrap() {
            let title = album[0].as_str().unwrap();
            let artist = album[1].as_str().unwrap();
            let release = album[2].as_str().unwrap();
            let folder = library.join("Different Folder").join(title);
            fs::create_dir_all(&folder).unwrap();
            let mut tags = vec![
                id3_test_frame("TIT2", title),
                id3_test_frame("TALB", title),
                id3_test_frame("TPE2", artist),
                id3_test_frame("TXXX", &format!("MUSICBRAINZ_ALBUMARTISTID\0{owner_id}")),
            ];
            if !release.is_empty() {
                tags.push(id3_test_frame(
                    "TXXX",
                    &format!("MUSICBRAINZ_ALBUMID\0{release}"),
                ));
            }
            write_index_test_frames(&folder.join("01.mp3"), &tags);
        }
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temporary
            .path()
            .join("cache")
            .to_string_lossy()
            .into_owned();
        let snapshot = media_snapshot(&config, false).unwrap();
        let mut state = crate::application::LibraryState::from_snapshot(snapshot).unwrap();
        assert_eq!(state.artist_inventory_count(), 1);
        state.set_artist_filter(case["literal_alias"].as_str().unwrap());
        let expected = case["expected_display"].as_str().unwrap();
        let rows = state.rows();
        assert_eq!(rows.len(), 1);
        assert_eq!(
            (rows[0].primary.as_str(), rows[0].album_count),
            (expected, 3)
        );
        assert!(state.focus_artist("Alias? Long Name"));
        assert_eq!(state.focused_artist.as_deref(), Some(expected));
        state.set_album_filter("no matching Album");
        state.set_status_filter(crate::application::StatusFilter::Processed);
        assert!(state.rows().is_empty());
        assert_eq!(state.artist_inventory_count(), 1);
        let album_keys = state
            .albums
            .iter()
            .map(|row| row.snapshot.album_key.clone())
            .collect::<Vec<_>>();
        state
            .apply_album_category_override(&album_keys[0], "various-artists")
            .unwrap();
        state
            .apply_album_category_override(&album_keys[1], "fallback")
            .unwrap();
        assert_eq!(state.artist_inventory_count(), 1);
        state
            .apply_album_category_override(&album_keys[2], "soundtracks")
            .unwrap();
        assert_eq!(state.artist_inventory_count(), 0);
        state
            .apply_album_category_override(&album_keys[2], "artist")
            .unwrap();
        assert_eq!(state.artist_inventory_count(), 1);
    }

    // Change detection is intentionally a background write in production;
    // tests invoke that probe explicitly before asserting the cached notice.
    fn find_media_index_changes(config: &Config) -> Result<MediaIndexChanges, String> {
        detect_media_index_changes(config)
    }

    #[test]
    fn artist_profile_round_trips_inside_existing_v2_database() {
        let root = tempfile::TempDir::new().unwrap();
        let mut config = Config::default();
        config.scan.cache_dir = root.path().join("database").to_string_lossy().into_owned();
        let path = database_path(&config.scan.cache_dir);
        let connection = open_database(&path, false).unwrap();
        connection
            .execute_batch("DROP TABLE artist_art_profiles;")
            .unwrap();
        drop(connection);

        save_artist_art_identity(
            &config,
            "38 Special",
            ".38 Special",
            "0330a83d-f61e-4989-adb3-afce3943c3ba",
            "Southern rock band.",
            "https://www.last.fm/music/.38+Special",
        )
        .unwrap();
        save_artist_art_identity(
            &config,
            "38 Special",
            ".38 Special",
            "0330a83d-f61e-4989-adb3-afce3943c3ba",
            "",
            "",
        )
        .unwrap();

        let profile = load_artist_art_profile(
            &config,
            "38 Special",
            "0330a83d-f61e-4989-adb3-afce3943c3ba",
        )
        .unwrap()
        .unwrap();
        assert_eq!(profile.lookup_name, ".38 Special");
        assert_eq!(profile.biography, "Southern rock band.");
        assert_eq!(
            profile.external_url,
            "https://www.last.fm/music/.38+Special"
        );
        let connection = Connection::open(path).unwrap();
        assert_eq!(
            connection
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            SCHEMA_VERSION
        );
    }

    #[test]
    fn unknown_artist_biography_survives_reopen_and_keeps_original_for_credits() {
        let root = tempfile::TempDir::new().unwrap();
        let mut config = Config::default();
        config.scan.cache_dir = root.path().join("database").to_string_lossy().into_owned();
        let artist = "Guest Credit";
        let profile = UnknownArtistBiography {
            generated: "Guest Credit appears on a verified release.".into(),
            original: "Previously displayed biography.".into(),
            related_artist: "Release Owner".into(),
            active: true,
        };
        assert_eq!(
            load_unknown_artist_biography(&config, artist).unwrap(),
            None
        );
        save_unknown_artist_biography(&config, artist, &profile).unwrap();
        let replacement = UnknownArtistBiography {
            original: profile.generated.clone(),
            ..profile.clone()
        };
        save_unknown_artist_biography(&config, artist, &replacement).unwrap();
        assert_eq!(
            load_unknown_artist_biography(&config, artist).unwrap(),
            Some(profile.clone())
        );
        let restored =
            restore_unknown_artist_biography(&config, artist, &profile, "New provider biography")
                .unwrap()
                .unwrap();
        assert!(!restored.active);
        assert_eq!(restored.original, profile.original);
        assert_eq!(
            load_unknown_artist_biography(&config, artist).unwrap(),
            Some(restored)
        );

        let no_original = UnknownArtistBiography {
            original: String::new(),
            ..profile
        };
        save_unknown_artist_biography(&config, "Other Credit", &no_original).unwrap();
        assert_eq!(
            restore_unknown_artist_biography(&config, "Other Credit", &no_original, "").unwrap(),
            None
        );
        let verified = restore_unknown_artist_biography(
            &config, "Other Credit", &no_original, "Verified provider biography.",
        ).unwrap().unwrap();
        assert!(!verified.active);
        assert_eq!(verified.original, "Verified provider biography.");
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let artist_count: i64 = connection
            .query_row("SELECT count(*) FROM artists", [], |row| row.get(0))
            .unwrap();
        assert_eq!(artist_count, 0);
    }

    #[test]
    #[ignore = "requires the disposable WebGUI PostgreSQL biography table"]
    fn shared_biography_reads_legacy_web_credits_and_preserves_the_original() {
        let url = std::env::var("SPLINED_TEST_ARTIST_BIOGRAPHY_URL").unwrap();
        let store = SharedArtistBiographies::connect_url(&url).unwrap().unwrap();
        let artist = "Andrés McKenzie";
        let legacy_key = "credit:1571f7ce31e6e33ee66eb425a63c2414";
        let key = projected_biography_credit_key(artist);
        assert_eq!(key, legacy_key);
        let profile = UnknownArtistBiography {
            generated: "Generated biography from WebGUI.".into(),
            original: "Original credit biography.".into(),
            related_artist: "Release Owner".into(),
            active: true,
        };
        store.runtime.block_on(sqlx::query(
            "INSERT INTO unknown_artist_biographies(selection_id,generated,original,related_artist_name)
             VALUES ($1,$2,$3,$4)",
        ).bind(legacy_key).bind(&profile.generated).bind(&profile.original)
            .bind(&profile.related_artist).execute(&store.pool)).unwrap();
        let loaded = store.load(artist, "").unwrap().unwrap();
        assert_eq!(loaded.key, legacy_key);
        assert_eq!(loaded.profile, profile);
        let replacement = UnknownArtistBiography {
            generated: "Updated in Windows.".into(),
            original: profile.generated.clone(),
            ..profile.clone()
        };
        assert!(store.save(artist, Some(&loaded), &replacement, "").unwrap());
        let saved = store.load(artist, "").unwrap().unwrap();
        assert_eq!(saved.profile.original, profile.original);
        assert_eq!(saved.profile.generated, replacement.generated);
        let peer = SharedArtistBiographies::connect_url(&url).unwrap().unwrap();
        let identical_save = peer.load(artist, "").unwrap().unwrap();
        assert!(peer.save(artist, Some(&identical_save), &saved.profile, "").unwrap());
        assert!(store.restore(artist, &saved, "Late provider").unwrap().is_none());
        assert!(!store.save(artist, Some(&saved), &replacement, "").unwrap());
        let current = store.load(artist, "").unwrap().unwrap();
        assert!(current.profile.active);
        assert_ne!(current.revision, saved.revision);
        let restored = store.restore(artist, &current, "").unwrap().unwrap();
        assert!(!restored.active);
        assert_eq!(restored.original, profile.original);
    }

    #[test]
    fn album_category_override_round_trips_without_rescanning() {
        let root = tempfile::TempDir::new().unwrap();
        let mut config = Config::default();
        config.scan.cache_dir = root.path().join("database").to_string_lossy().into_owned();
        let path = database_path(&config.scan.cache_dir);
        let connection = open_database(&path, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection
            .execute(
                "INSERT INTO artists(
                     artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version
                 ) VALUES('aaron','Aaron Neville','/music/Aaron Neville',?1,?1,?1,'test')",
                [&now],
            )
            .unwrap();
        connection
            .execute(
                "INSERT INTO albums(
                     album_key,artist_key,album_name,path,tag_signature,
                     cover_names_json,local_art_json,other_filenames_json,
                     created_at,updated_at,last_seen_at,splined_version
                 ) VALUES(
                     'gold','aaron','Gold','/music/Aaron Neville/Gold','fixture',
                     '[]','[]','[]',?1,?1,?1,'test'
                 )",
                [&now],
            )
            .unwrap();
        drop(connection);

        save_album_category_override(&config, "gold", "soundtracks").unwrap();
        assert_eq!(
            load_album_category_overrides(path.to_string_lossy().as_ref())
                .unwrap()
                .get("gold")
                .map(String::as_str),
            Some("soundtracks")
        );

        save_album_category_override(&config, "gold", "").unwrap();
        assert!(
            load_album_category_overrides(path.to_string_lossy().as_ref())
                .unwrap()
                .is_empty()
        );
        assert!(save_album_category_override(&config, "gold", "invalid").is_err());
    }

    #[test]
    fn shared_album_category_and_automatic_are_saved_in_the_windows_catalog() {
        use crate::override_coordination::SharedAlbumCategory;

        let root = tempfile::tempdir().unwrap();
        let library = root.path().join("music");
        let folder = library.join("Artist").join("Album");
        fs::create_dir_all(&folder).unwrap();
        File::create(folder.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = root.path().join("cache").to_string_lossy().into_owned();
        let snapshot = media_snapshot(&config, false).unwrap();
        let key = &snapshot.albums[0].album_key;
        let mut choice = SharedAlbumCategory {
            album_key: "webgui-album-key".into(),
            path: "/music/Artist/Album".into(),
            library_root: "/music".into(),
            release_mbid: String::new(),
            category: "soundtracks".into(),
        };
        assert_eq!(
            sync_album_category_overrides(&config, std::slice::from_ref(&choice)).unwrap(),
            vec![(key.clone(), "soundtracks".into())],
        );
        assert_eq!(load_album_category_overrides(&snapshot.database_path).unwrap()[key], "soundtracks");
        choice.category.clear();
        choice.path = "/music/Other Artist/Album".into();
        assert!(sync_album_category_overrides(&config, std::slice::from_ref(&choice)).unwrap().is_empty());
        assert_eq!(load_album_category_overrides(&snapshot.database_path).unwrap()[key], "soundtracks");
        choice.path = "/music/Artist/Album".into();
        assert_eq!(sync_album_category_overrides(&config, &[choice]).unwrap(), vec![(key.clone(), String::new())]);
        assert!(load_album_category_overrides(&snapshot.database_path).unwrap().is_empty());

        let Ok(url) = std::env::var("SPLINED_TEST_DATABASE_URL") else {
            return;
        };
        let runtime = tokio::runtime::Builder::new_current_thread().enable_all().build().unwrap();
        runtime.block_on(async {
            use crate::override_coordination::{read_shared_album_categories, save_shared_album_category};
            // A single disposable connection keeps these fixture tables isolated.
            let pool = sqlx::postgres::PgPoolOptions::new().max_connections(1).connect(&url).await.unwrap();
            sqlx::raw_sql(
                "CREATE TEMP TABLE albums(album_key TEXT PRIMARY KEY,path TEXT,musicbrainz_albumid TEXT);
                 CREATE TEMP TABLE catalog_index_state(singleton BOOLEAN,active_generation_id TEXT);
                 CREATE TEMP TABLE catalog_generations(generation_id TEXT,library_root TEXT);
                 CREATE TEMP TABLE sqlite_reconciliation_settings(singleton BOOLEAN,target_root TEXT);
                 INSERT INTO sqlite_reconciliation_settings VALUES(TRUE,'/music');
                 CREATE TEMP TABLE album_category_overrides(
                     album_key TEXT PRIMARY KEY,category TEXT NOT NULL CHECK(category IN ('fallback')),
                     updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                 )",
            ).execute(&pool).await.unwrap();
            sqlx::raw_sql(include_str!("../../WEBGui/webgui/migrations/030_shared_album_categories.sql"))
                .execute(&pool).await.unwrap();
            sqlx::query("INSERT INTO albums(album_key,path) VALUES($1,'/music/Artist/Album')")
                .bind("webgui-album-key").execute(&pool).await.unwrap();
            let album = &snapshot.albums[0];
            let current_root = &config.library.music_library;
            let mut other = album.clone();
            other.path = folder.with_file_name("Unrelated").to_string_lossy().into_owned();
            assert!(save_shared_album_category(&pool, current_root, &other, "fallback").await.is_err());
            assert!(read_shared_album_categories(&pool).await.unwrap().is_empty());
            save_shared_album_category(&pool, current_root, album, "fallback").await.unwrap();
            let shared = read_shared_album_categories(&pool).await.unwrap();
            assert_eq!(shared[0].category, "fallback");
            assert_eq!(shared[0].album_key, "webgui-album-key");
            assert_eq!(sync_album_category_overrides(&config, &shared).unwrap()[0].1, "fallback");
            save_shared_album_category(&pool, current_root, album, "").await.unwrap();
            let reset = read_shared_album_categories(&pool).await.unwrap();
            assert_eq!(reset[0].category, "");
            sync_album_category_overrides(&config, &reset).unwrap();
            assert!(load_album_category_overrides(&snapshot.database_path).unwrap().is_empty());
            sqlx::query("INSERT INTO albums(album_key,path) VALUES('duplicate','/music/Artist/Album')")
                .execute(&pool).await.unwrap();
            assert!(save_shared_album_category(&pool, current_root, album, "fallback").await.is_err());
            assert!(read_shared_album_categories(&pool).await.unwrap().is_empty());
        });
    }

    #[test]
    fn full_refresh_preserves_a_saved_album_category_and_its_metadata() {
        let root = tempfile::tempdir().unwrap();
        let library = root.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        write_index_test_track(
            &album.join("01.mp3"),
            "Track",
            "Album",
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1",
        );
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = root.path().join("cache").to_string_lossy().into_owned();

        let initial = media_snapshot(&config, false).unwrap();
        let key = &initial.albums[0].album_key;
        save_album_category_override(&config, key, "fallback").unwrap();
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        connection.execute(
            "UPDATE album_category_overrides SET updated_at='saved-override-time', splined_version='saved-override-version' WHERE album_key=?1",
            [key],
        ).unwrap();

        let refreshed = media_snapshot(&config, true).unwrap();
        let library = crate::application::LibraryState::from_snapshot(refreshed).unwrap();
        assert_eq!(
            library.album_category_dialog(key),
            Some(("Album".into(), "fallback".into()))
        );
        assert!(library.is_curated_fallback(&library.albums[0]));
        let metadata: (String, String) = connection
            .query_row(
                "SELECT updated_at,splined_version FROM album_category_overrides WHERE album_key=?1",
                [key],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .unwrap();
        assert_eq!(
            metadata,
            ("saved-override-time".into(), "saved-override-version".into())
        );
    }

    #[test]
    fn fallback_artist_identity_can_be_recovered_from_indexed_track_tags() {
        let root = tempfile::TempDir::new().unwrap();
        let mut config = Config::default();
        config.library.music_library = root.path().join("music").to_string_lossy().into_owned();
        fs::create_dir_all(&config.library.music_library).unwrap();
        config.scan.cache_dir = root.path().join("cache").to_string_lossy().into_owned();
        fs::create_dir_all(&config.scan.cache_dir).unwrap();
        let connection = open_database(&database_path(&config.scan.cache_dir), false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let artist = "291dcfb8-b31c-496a-905b-9955509d75b6";
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('percy','fallback','/music/comp/track.mp3','Theme','Percy Faith',?,0,0,?,'test')",
            params![artist, now],
        ).unwrap();
        drop(connection);
        assert_eq!(
            cached_artist_musicbrainz_identity(&config, "Percy Faith")
                .unwrap()
                .as_deref(),
            Some(artist)
        );
    }

    #[test]
    fn compilation_resume_accepts_legacy_session_authority_only_with_matching_artwork() {
        assert!(compilation_completion_matches(true, false));
        assert!(compilation_completion_matches(false, true));
        assert!(!compilation_completion_matches(false, false));
    }
    use std::fs::File;

    #[test]
    fn database_path_is_derived_from_local_and_unc_cache_directories() {
        assert_eq!(
            database_path(r"X:\some\cache"),
            PathBuf::from(r"X:\some\cache").join(DB_NAME)
        );
        assert_eq!(
            database_path(r"\\server\share\splined\_cache"),
            PathBuf::from(r"\\server\share\splined\_cache").join(DB_NAME)
        );
    }

    #[test]
    fn database_reset_empties_accepted_records_and_preserves_schema_indexes() {
        let root = tempfile::TempDir::new().unwrap();
        let mut config = Config::default();
        config.scan.cache_dir = root.path().join("cache").to_string_lossy().into_owned();
        let path = database_path(&config.scan.cache_dir);
        let connection = open_database(&path, false).unwrap();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Artist','/music/Artist','now','now','now','test')",
            [],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Album','/music/Artist/Album','signature','now','now','now','test')",
            [],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) VALUES('track','album','/music/Artist/Album/01.flac','Track','Artist',1,1,'now','test')",
            [],
        ).unwrap();
        connection.execute(
            "INSERT INTO cache_history(cache_key,cache_type,action,event_at) VALUES('key','fixture','created','now')",
            [],
        ).unwrap();
        drop(connection);

        let result = reset_media_database(&config).unwrap();

        assert_eq!(result.removed_artists, 1);
        assert_eq!(result.removed_albums, 1);
        assert_eq!(result.removed_tracks, 1);
        let connection = Connection::open(path).unwrap();
        for table in ["artists", "albums", "tracks", "cache_history"] {
            let count: i64 = connection
                .query_row(&format!("SELECT count(*) FROM \"{table}\""), [], |row| {
                    row.get(0)
                })
                .unwrap();
            assert_eq!(count, 0, "{table} should be empty");
        }
        assert_eq!(
            connection
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            SCHEMA_VERSION
        );
        let index: i64 = connection
            .query_row(
                "SELECT count(*) FROM sqlite_master WHERE type='index' AND name='idx_albums_artist'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(index, 1);
    }

    #[cfg(windows)]
    #[test]
    fn unc_database_path_splits_into_share_root_and_relative_path() {
        let (remote_root, relative_path) = split_unc_path(Path::new(
            r"\\100.105.181.116\volume2\data\downloads\splined\_cache\splined.db",
        ))
        .unwrap();
        assert_eq!(remote_root, r"\\100.105.181.116\volume2");
        assert_eq!(relative_path, r"data\downloads\splined\_cache\splined.db");
    }

    #[cfg(windows)]
    #[test]
    fn extended_local_paths_are_not_treated_as_network_shares() {
        assert_eq!(
            split_unc_path(Path::new(r"\\?\E:\apps\SPLINED\_cache\splined.db")),
            None
        );
        assert_eq!(
            normalized_network_unc(Path::new(r"\\.\E:\apps\SPLINED\_cache\splined.db")),
            None
        );
    }

    #[cfg(windows)]
    #[test]
    fn extended_unc_paths_are_normalized_for_network_mapping() {
        assert_eq!(
            split_unc_path(Path::new(r"\\?\UNC\server\share\cache\splined.db")),
            Some((
                r"\\server\share".to_string(),
                r"cache\splined.db".to_string()
            ))
        );
    }

    #[cfg(windows)]
    #[test]
    fn unc_path_translates_through_any_matching_drive_connection() {
        assert_eq!(
            translate_unc_to_drive(
                r"\\100.105.181.116\volume2\data\downloads\splined.db",
                "Q:",
                r"\\100.105.181.116\volume2\data",
            ),
            Some(r"Q:\downloads\splined.db".to_string())
        );
        assert_eq!(
            translate_unc_to_drive(r"\\server\share-two\file", "Q:", r"\\server\share"),
            None
        );
    }

    #[test]
    fn shared_signature_accepts_independent_windows_scan_and_output_policy() {
        let mut config = Config::default();
        config.scan.sqlite_shared = true;
        config.library.ignored_subs = vec!["windows-only".to_string()];
        config.output.file_name = "folder".to_string();
        let python_signature = json!({
            "schema_version": SCHEMA_VERSION,
            "library_root": "/music",
            "ignored_subs": ["python-only"],
            "cover_name": "cover",
        });

        validate_signature(&config, Some(&python_signature)).unwrap();

        config.scan.sqlite_shared = false;
        assert!(validate_signature(&config, Some(&python_signature)).is_err());
    }

    #[test]
    fn migrated_catalog_accepts_legacy_inventory_signature() {
        let config = Config::default();
        let legacy_signature = json!({
            "schema_version": LEGACY_SCHEMA_VERSION,
            "library_root": config.library.music_library,
            "ignored_subs": config.library.ignored_subs,
            "cover_name": config.output.file_name,
        });

        validate_signature(&config, Some(&legacy_signature)).unwrap();

        let incompatible = json!({
            "schema_version": LEGACY_SCHEMA_VERSION - 1,
            "library_root": config.library.music_library,
            "ignored_subs": config.library.ignored_subs,
            "cover_name": config.output.file_name,
        });
        assert!(validate_signature(&config, Some(&incompatible)).is_err());
    }

    #[test]
    fn migrated_catalog_with_legacy_signature_loads_without_reindex() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        let baseline = media_snapshot(&config, false).unwrap();
        assert_eq!(baseline.albums.len(), 1);
        let db = database_path(&config.scan.cache_dir);
        let connection = Connection::open(&db).unwrap();
        let mut signature = read_signature(&connection).unwrap().unwrap();
        signature["schema_version"] = json!(LEGACY_SCHEMA_VERSION);
        connection
            .execute(
                "UPDATE picker_inventory SET signature_json=?1 WHERE inventory_key=?2",
                params![signature.to_string(), INVENTORY_KEY],
            )
            .unwrap();
        let album_updated_at: String = connection
            .query_row("SELECT updated_at FROM albums", [], |row| row.get(0))
            .unwrap();
        drop(connection);

        let reopened = media_snapshot(&config, false).unwrap();
        assert_eq!(reopened.albums.len(), 1);
        let connection = Connection::open(&db).unwrap();
        assert_eq!(
            connection
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            SCHEMA_VERSION
        );
        assert_eq!(
            connection
                .query_row("SELECT updated_at FROM albums", [], |row| row
                    .get::<_, String>(0))
                .unwrap(),
            album_updated_at
        );
    }

    #[test]
    fn prepared_v2_upgrade_requires_confirmation_and_preserves_catalog() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        let baseline = media_snapshot(&config, false).unwrap();
        assert_eq!(baseline.albums.len(), 1);
        let db = database_path(&config.scan.cache_dir);
        let connection = Connection::open(&db).unwrap();
        connection
            .execute(
                "INSERT INTO cache_history(cache_key,cache_type,album_key,action,payload_json,splined_version,event_at) VALUES('upgrade-test','album',NULL,'preserve','{}','2.0.35','2026-11-10T00:00:00Z')",
                [],
            )
            .unwrap();
        let mut signature = read_signature(&connection).unwrap().unwrap();
        signature["schema_version"] = json!(LEGACY_SCHEMA_VERSION);
        connection
            .execute(
                "UPDATE picker_inventory SET signature_json=?1 WHERE inventory_key=?2",
                params![signature.to_string(), INVENTORY_KEY],
            )
            .unwrap();
        connection
            .execute_batch(
                "DROP TABLE catalog_index_events;
                 DROP TABLE catalog_generation_albums;
                 DROP TABLE catalog_change_manifest;
                 DROP TABLE catalog_index_state;
                 DROP TABLE catalog_generations;",
            )
            .unwrap();
        connection
            .pragma_update(None, "user_version", LEGACY_SCHEMA_VERSION)
            .unwrap();
        drop(connection);

        let error = media_snapshot(&config, false).unwrap_err();
        assert!(error.contains("Back Up & Upgrade"));
        let connection = Connection::open(&db).unwrap();
        assert_eq!(
            connection
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            LEGACY_SCHEMA_VERSION
        );
        drop(connection);

        let plan = pending_database_schema_upgrade(&config).unwrap().unwrap();
        assert_eq!(plan.from_version, LEGACY_SCHEMA_VERSION);
        assert_eq!(plan.to_version, SCHEMA_VERSION);
        assert_eq!(plan.preserved.albums, 1);
        assert_eq!(plan.preserved.tracks, 1);
        assert!(plan.preserved.history >= 1);

        let report = upgrade_database_schema(&config).unwrap();
        assert_eq!(report.preserved, plan.preserved);
        assert_eq!(report.catalog_state, "ready");
        assert_eq!(report.published_generation, "legacy-pre-coordinator");
        assert!(report.backup_path.is_file());
        let backup =
            Connection::open_with_flags(&report.backup_path, OpenFlags::SQLITE_OPEN_READ_ONLY)
                .unwrap();
        assert_eq!(
            backup
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            LEGACY_SCHEMA_VERSION
        );
        assert_eq!(schema_upgrade_counts(&backup).unwrap(), plan.preserved);
        assert_eq!(
            backup
                .query_row("PRAGMA quick_check", [], |row| row.get::<_, String>(0))
                .unwrap(),
            "ok"
        );
        drop(backup);

        let reopened = media_snapshot(&config, false).unwrap();
        assert_eq!(reopened.albums.len(), 1);
        let connection = Connection::open(&db).unwrap();
        assert_eq!(
            connection
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            SCHEMA_VERSION
        );
        assert_eq!(schema_upgrade_counts(&connection).unwrap(), plan.preserved);
        assert_eq!(
            read_signature(&connection).unwrap().unwrap()["schema_version"],
            json!(LEGACY_SCHEMA_VERSION)
        );
    }

    #[test]
    fn unsupported_schema_is_not_prepared_or_modified() {
        let temp = tempfile::tempdir().unwrap();
        let cache = temp.path().join("cache");
        fs::create_dir_all(&cache).unwrap();
        let mut config = Config::default();
        config.scan.cache_dir = cache.to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = Connection::open(&db).unwrap();
        connection.execute_batch(SCHEMA).unwrap();
        connection.pragma_update(None, "user_version", 1).unwrap();
        drop(connection);

        assert!(pending_database_schema_upgrade(&config).is_err());
        assert!(upgrade_database_schema(&config).is_err());
        let connection = Connection::open(&db).unwrap();
        assert_eq!(
            connection
                .pragma_query_value(None, "user_version", |row| row.get::<_, i64>(0))
                .unwrap(),
            1
        );
        assert!(!cache.join("schema-upgrade-backups").exists());
    }

    #[test]
    fn shared_database_client_lock_rejects_another_handle() {
        let temp = tempfile::tempdir().unwrap();
        let db = temp.path().join(DB_NAME);
        let held = claim_shared_database(&db).unwrap();
        assert!(claim_shared_database(&db).is_err());
        drop(held);
        assert!(claim_shared_database(&db).is_ok());
    }

    #[test]
    fn optional_client_lock_does_not_gate_shared_database_access() {
        let temp = tempfile::tempdir().unwrap();
        let db = temp.path().join(DB_NAME);
        let access = DatabasePathAccess::new(&db, true, false).unwrap();
        assert!(access._shared_lock.is_none());
        assert!(!db.with_file_name("splined.db.client-lock").exists());
        drop(access);

        let _held = claim_shared_database(&db).unwrap();
        assert!(DatabasePathAccess::new(&db, true, true).is_err());
        assert!(DatabasePathAccess::new(&db, true, false).is_ok());
    }

    #[test]
    fn setup_publishes_only_a_missing_shared_inventory_in_delete_journal_mode() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let original = library.join("Artist").join("Album");
        fs::create_dir_all(&original).unwrap();
        File::create(original.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.sqlite_shared = true;
        let db = database_path(&config.scan.cache_dir);

        // This is the state Setup can encounter after schema preparation: the
        // database is current, but no client has published its inventory.
        drop(open_database(&db, true).unwrap());
        let startup_error = media_snapshot(&config, false).unwrap_err();
        assert!(startup_error.contains("Use Refresh DB"));

        let mut progress = Vec::new();
        let published = media_snapshot_for_setup_with_progress(&config, &mut |status| {
            progress.push(status);
            true
        })
        .unwrap();
        assert_eq!(published.albums.len(), 1);
        assert!(!progress.is_empty());
        assert!(progress.iter().any(|status| status.completed_albums > 0));
        assert!(progress.iter().any(|status| status.phase == "publishing"));
        let connection = Connection::open(&db).unwrap();
        let journal: String = connection
            .pragma_query_value(None, "journal_mode", |row| row.get(0))
            .unwrap();
        assert_eq!(journal.to_ascii_lowercase(), "delete");
        drop(connection);

        // Re-entering Setup with a usable shared catalog must remain a warm
        // read; publishing a newly added folder still requires an explicit
        // Apply Library Changes or Refresh DB action.
        let added = library.join("Artist").join("Second Album");
        fs::create_dir_all(&added).unwrap();
        File::create(added.join("01.mp3")).unwrap();
        let warm = media_snapshot_for_setup(&config).unwrap();
        assert_eq!(warm.albums.len(), 1);
    }

    #[test]
    fn runtime_connection_keeps_shared_lock_until_closed() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        fs::create_dir_all(&library).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.sqlite_shared = true;
        config.scan.windows_client_lock = true;
        let db = database_path(&config.scan.cache_dir);
        drop(open_database(&db, true).unwrap());
        let (connection, _) = runtime_connection_and_mapper(&config).unwrap();
        assert!(claim_shared_database(&db).is_err());
        drop(connection);
        assert!(claim_shared_database(&db).is_ok());
    }

    #[test]
    fn canonical_posix_paths_round_trip_through_windows_namespace() {
        let mapper = PathMapper::new("/music", r"\\server\share\media\music").unwrap();
        let canonical = "/music/10,000 Maniacs/Love Among the Ruins/1-01 - Rainy Day.mp3";
        let local = mapper.to_local(canonical).unwrap();
        assert_eq!(
            local,
            r"\\server\share\media\music\10,000 Maniacs\Love Among the Ruins\1-01 - Rainy Day.mp3"
        );
        assert_eq!(mapper.to_canonical(&local).unwrap(), canonical);

        let unicode_canonical = "/music/Françoise Hardy/L’amitié — Big Bambú/01 - Voilà.mp3";
        let unicode_local = mapper.to_local(unicode_canonical).unwrap();
        assert_eq!(
            unicode_local,
            r"\\server\share\media\music\Françoise Hardy\L’amitié — Big Bambú\01 - Voilà.mp3"
        );
        assert_eq!(
            mapper.to_canonical(&unicode_local).unwrap(),
            unicode_canonical
        );
    }

    #[test]
    fn python_created_database_loads_without_rewriting_canonical_paths() {
        let temp = tempfile::tempdir().unwrap();
        let db = temp.path().join(DB_NAME);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key, artist_name, primary_path, created_at, updated_at, last_seen_at, splined_version) VALUES('tag:artist','10,000 Maniacs','/music/10,000 Maniacs',?,?,?,'python')", params![now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) VALUES('tag:album','tag:artist','Love Among the Ruins','/music/10,000 Maniacs/Love Among the Ruins','/music/10,000 Maniacs/Love Among the Ruins/1-01 - 10,000 Maniacs - Rainy Day.mp3','tags',?,?,?,'python')", params![now, now, now]).unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'python')", params![INVENTORY_KEY, json!({"schema_version":2,"library_root":"/music","ignored_subs":[],"cover_name":"cover"}).to_string(), now]).unwrap();
        let mapper = PathMapper::new("/music", r"\\server\share\media\music").unwrap();
        let snapshot = load_snapshot(&connection, &db, &mapper).unwrap();
        assert!(
            snapshot.albums[0]
                .path
                .starts_with(r"\\server\share\media\music")
        );
        let stored: String = connection
            .query_row("SELECT path FROM albums", [], |row| row.get(0))
            .unwrap();
        assert_eq!(stored, "/music/10,000 Maniacs/Love Among the Ruins");
    }

    #[test]
    fn independent_database_uses_schema_v2() {
        let temp = tempfile::tempdir().unwrap();
        let connection = open_database(&database_path(temp.path()), false).unwrap();
        let version: i64 = connection
            .pragma_query_value(None, "user_version", |row| row.get(0))
            .unwrap();
        assert_eq!(version, SCHEMA_VERSION);
    }

    #[test]
    fn indexed_artist_appearances_distinguish_shared_and_featured_releases() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        for (key, name) in [
            ("target", "Target Artist"),
            ("owner", "Album Owner"),
            ("various", "Various Artists"),
            ("soundtracks", "Soundtracks"),
        ] {
            connection.execute(
                "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) \
                 VALUES(?1,?2,?3,?4,?4,?4,'test')",
                params![key, name, format!("/music/{name}"), now],
            ).unwrap();
        }
        for (key, owner, title, mbid) in [
            ("own", "target", "Own Release", "release-own"),
            ("featured", "owner", "Featured Release", "release-featured"),
            (
                "various-release",
                "various",
                "Shared Release",
                "release-various",
            ),
            (
                "soundtrack",
                "soundtracks",
                "Film Soundtrack",
                "release-soundtrack",
            ),
            ("fallback", "various", "COMP Fallback", ""),
            ("ordinary", "owner", "Ordinary Release", "release-ordinary"),
        ] {
            connection.execute(
                "INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) \
                 VALUES(?1,?2,?3,?4,?5,?6,'tags',?7,?7,?7,'test')",
                params![key, owner, title, mbid, format!("/music/{owner}/{title}"), format!("/music/{owner}/{title}/01.mp3"), now],
            ).unwrap();
        }
        for (key, album, title, artist, path) in [
            (
                "own-track",
                "own",
                "Own Song",
                "Target Artist",
                "/music/target/Own Release/01.mp3",
            ),
            (
                "featured-track",
                "featured",
                "Guest Song",
                "Album Owner feat. Target Artist",
                "/music/owner/Featured Release/01.mp3",
            ),
            (
                "various-track",
                "various-release",
                "1-01 - Target Artist - Shared Song",
                "Various Artists",
                "/music/various/Shared Release/01.mp3",
            ),
            (
                "soundtrack-track",
                "soundtrack",
                "Film Song",
                "Soundtracks",
                "/music/soundtracks/Film Soundtrack/1-02 - Target Artist - Film Song.mp3",
            ),
            (
                "fallback-track",
                "fallback",
                "1-03 - Target Artist - COMP Song",
                "Various Artists",
                "/music/various/COMP Fallback/01.mp3",
            ),
            (
                "ordinary-track",
                "ordinary",
                "A Song About Target Artist",
                "Album Owner",
                "/music/owner/Ordinary Release/01.mp3",
            ),
        ] {
            connection.execute(
                "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) \
                 VALUES(?1,?2,?3,?4,?5,1,1,?6,'test')",
                params![key, album, path, title, artist, now],
            ).unwrap();
        }
        drop(connection);
        let mut config = Config::default();
        config.scan.cache_dir = temp.path().to_string_lossy().into_owned();

        let appearances = indexed_artist_appearances(&config, "Target Artist").unwrap();
        assert_eq!(
            appearances.album_keys,
            ["featured", "own", "soundtrack", "various-release"]
                .into_iter()
                .map(str::to_string)
                .collect()
        );
        assert_eq!(
            appearances.featured_album_keys,
            ["featured"].into_iter().map(str::to_string).collect()
        );

        let connection = open_database(&db, false).unwrap();
        connection
            .execute(
                "UPDATE tracks SET artist_name=?1,musicbrainz_artistid=?2 WHERE track_key='featured-track'",
                params!["Album Owner; Target Artist", "55555555-5555-4555-8555-555555555555"],
            )
            .unwrap();
        let catalog = indexed_artist_catalog(db.to_str().unwrap()).unwrap();
        assert!(catalog["Target Artist"].contains("featured"));
        assert!(!catalog.contains_key("Album Owner; Target Artist"));
        assert!(indexed_artist_appearances(&config, "Target Artist")
            .unwrap()
            .featured_album_keys
            .contains("featured"));

        connection
            .execute(
                "UPDATE tracks SET artist_name=?1,title=?2,path=?3 WHERE track_key='featured-track'",
                params![
                    "Album Owner\0Target Artist",
                    "Guest Song",
                    "/music/owner/Featured Release/1-01 - Album Owner & Target Artist - Guest Song.mp3"
                ],
            )
            .unwrap();
        connection
            .execute(
                "UPDATE tracks SET artist_name='Various Artists',title=?1,path=?2 \
             WHERE track_key='soundtrack-track'",
                params![
                    "1-02 - New Featured Artist - Film Song",
                    "/music/soundtracks/Film Soundtrack/1-02 - New Featured Artist - Film Song.mp3"
                ],
            )
            .unwrap();
        drop(connection);
        let catalog = indexed_artist_catalog(db.to_str().unwrap()).unwrap();
        assert_eq!(
            catalog.get("Target Artist"),
            Some(
                &["fallback", "featured", "own", "various-release"]
                    .into_iter()
                    .map(str::to_string)
                    .collect()
            )
        );
        assert_eq!(
            catalog.get("New Featured Artist"),
            Some(&["soundtrack"].into_iter().map(str::to_string).collect())
        );
        assert!(!catalog.contains_key("Album Owner & Target Artist"));
        assert!(!catalog.contains_key("Various Artists"));
    }

    #[test]
    fn projected_featured_artist_keeps_its_positionally_paired_musicbrainz_id() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let rob = "77b5f0ca-5c13-4348-8d4d-d6b15440e3ec";
        let aaron = "2f53411b-ec29-4979-aa46-62786a2bb377";
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,musicbrainz_artistid,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('aaron','Aaron Neville','/music/Aaron Neville',?1,?2,?2,?2,'test')",
            params![aaron, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('gold','aaron','Gold','30a86440-3c1c-448c-85ce-84b7e53cc756','/music/Aaron Neville/Gold','/music/Aaron Neville/Gold/1-16.mp3','tags',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('stardust','gold','/music/Aaron Neville/Gold/1-16 - Rob Wasserman & Aaron Neville - Stardust.mp3','Stardust',?1,?2,1,1,?3,'test')",
            params!["Rob Wasserman\0Aaron Neville", format!("{rob}\0{aaron}"), now],
        ).unwrap();
        drop(connection);

        let projection = indexed_artist_catalog_projection(
            db.to_str().unwrap(),
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();
        assert_eq!(
            projection
                .musicbrainz_ids
                .get("Rob Wasserman")
                .map(String::as_str),
            Some(rob)
        );
        assert_eq!(
            projection
                .musicbrainz_ids
                .get("Aaron Neville")
                .map(String::as_str),
            Some(aaron)
        );
        assert_eq!(projection.album_keys.get("Rob Wasserman").unwrap().len(), 1);
    }

    #[test]
    fn id3v23_slash_credits_use_musicbrainz_cardinality_without_splitting_bands() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let tupac = "382f1005-e9ab-4684-afd4-0bdae4ee37f2";
        let symmetry = "11111111-2222-4333-8444-555555555555";
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,musicbrainz_artistid,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('tupac','2Pac','/music/2Pac',?1,?2,?2,?2,'test')",
            params![tupac, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('duet','tupac','Duet','release-duet','/music/2Pac/Duet','/music/2Pac/Duet/1-01.mp3','tags',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('slash-duet','duet','/music/2Pac/Duet/1-01.mp3','Duet','2Pac/2Symmetry',?1,1,1,?2,'test')",
            params![format!("{tupac}; {symmetry}"), now],
        ).unwrap();
        drop(connection);

        let projection = indexed_artist_catalog_projection(
            db.to_str().unwrap(),
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();

        assert_eq!(
            projection.album_keys.keys().cloned().collect::<Vec<_>>(),
            vec!["2Pac", "2Symmetry"]
        );
        assert_eq!(
            projection.musicbrainz_ids.get("2Pac").map(String::as_str),
            Some(tupac)
        );
        assert_eq!(
            projection
                .musicbrainz_ids
                .get("2Symmetry")
                .map(String::as_str),
            Some(symmetry)
        );

        let separator = Regex::new(crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX).unwrap();
        assert_eq!(
            artist_credit_values_with_mbids("AC/DC", tupac, &separator),
            ["AC/DC"]
        );
    }

    #[test]
    fn one_musicbrainz_id_preserves_a_joined_artist_name() {
        let separator = Regex::new(r"(?i) & ").unwrap();
        let ike_and_tina = "1c7b3786-b99a-40ab-81e4-f3056da19e13";
        let ike = "11111111-2222-4333-8444-555555555555";
        let tina = "66666666-7777-4888-8999-aaaaaaaaaaaa";

        assert_eq!(
            artist_credit_values_with_mbids("Ike & Tina Turner", ike_and_tina, &separator,),
            ["Ike & Tina Turner"]
        );
        assert_eq!(
            artist_credit_values_with_mbids(
                "Ike & Tina Turner",
                &format!("{ike}; {tina}"),
                &separator,
            ),
            ["Ike", "Tina Turner"]
        );

        let default_separator = crate::artist_separator::ArtistSeparator::parse(
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();
        assert_eq!(
            indexed_track_artist_credits(
                "Ike & Tina Turner",
                ike_and_tina,
                "1-01 - Ike & Tina Turner - Proud Mary",
                "1-01 - Ike & Tina Turner - Proud Mary",
                "Tina Turner",
                &default_separator,
            ),
            ["Ike & Tina Turner"]
        );
    }

    #[test]
    fn shared_art004_credit_and_search_conformance() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        assert_eq!(fixture["policy_id"], "ART-004");
        for case in fixture["credit_cases"].as_array().unwrap() {
            let separator = Regex::new(case["separator_regex"].as_str().unwrap()).unwrap();
            let actual = artist_credit_values_with_mbids(
                case["value"].as_str().unwrap(),
                case["artist_mbids"].as_str().unwrap(),
                &separator,
            );
            let expected = case["expected_names"]
                .as_array()
                .unwrap()
                .iter()
                .map(|value| value.as_str().unwrap().to_string())
                .collect::<Vec<_>>();
            assert_eq!(actual, expected, "{}", case["id"]);
        }
        for case in fixture["search_cases"].as_array().unwrap() {
            let name = case["name"].as_str().unwrap();
            assert_eq!(
                artist_projection_identity(name),
                case["presentation_identity"].as_str().unwrap()
            );
            for query in case["matches"].as_array().unwrap() {
                assert!(
                    artist_search_matches(query.as_str().unwrap(), name),
                    "{} should match {name}",
                    query
                );
            }
            for query in case["rejects"].as_array().unwrap() {
                assert!(
                    !artist_search_matches(query.as_str().unwrap(), name),
                    "{} should not match {name}",
                    query
                );
            }
        }
    }

    #[test]
    fn numbered_duet_title_recovers_guest_without_manufacturing_combined_artist() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('aaron','Aaron Neville','/music/Aaron Neville',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('gold','aaron','Gold','release-gold','/music/Aaron Neville/Gold','/music/Aaron Neville/Gold/1-16.mp3','tags',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('stardust','gold','/music/Aaron Neville/Gold/1-16 - Rob Wasserman & Aaron Neville - Stardust.mp3','1-16 - Rob Wasserman & Aaron Neville - Stardust','Aaron Neville',1,1,?1,'test')",
            params![now],
        ).unwrap();
        drop(connection);

        let projection = indexed_artist_catalog_projection(
            db.to_str().unwrap(),
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();

        assert_eq!(
            projection.album_keys.get("Rob Wasserman"),
            Some(&["gold".to_string()].into_iter().collect())
        );
        assert_eq!(
            projection.album_keys.get("Aaron Neville"),
            Some(&["gold".to_string()].into_iter().collect())
        );
        assert!(
            !projection
                .album_keys
                .contains_key("Rob Wasserman & Aaron Neville")
        );
    }

    #[test]
    fn numbered_collaboration_preserves_ampersand_band_owner_and_projects_guest() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('brooks','Brooks & Dunn','/music/Brooks & Dunn',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('reboot','brooks','Reboot','release-reboot','/music/Brooks & Dunn/Reboot','/music/Brooks & Dunn/Reboot/1-04.mp3','tags',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('neon','reboot','/music/Brooks & Dunn/Reboot/1-04 - Brooks & Dunn & Kacey Musgraves - Neon Moon.mp3','1-04 - Brooks & Dunn & Kacey Musgraves - Neon Moon','Brooks & Dunn',1,1,?1,'test')",
            params![now],
        ).unwrap();
        drop(connection);

        let projection = indexed_artist_catalog_projection(
            db.to_str().unwrap(),
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();

        assert!(projection.album_keys.contains_key("Brooks & Dunn"));
        assert!(projection.album_keys.contains_key("Kacey Musgraves"));
        assert!(!projection.album_keys.contains_key("Brooks"));
        assert!(!projection.album_keys.contains_key("Dunn"));
        assert!(
            !projection
                .album_keys
                .contains_key("Brooks & Dunn & Kacey Musgraves")
        );
    }

    #[test]
    fn projected_filename_alias_does_not_duplicate_tagged_artist_owner() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let acdc = "66c662b6-6e2f-4930-8610-912e24c63ed1";
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,musicbrainz_artistid,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('acdc','AC-DC','/music/AC-DC',NULL,?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('back','acdc','Back in Black','release-acdc','/music/AC-DC/Back in Black','/music/AC-DC/Back in Black/1-01 - AC-DC - Hells Bells.mp3','tags',?1,?1,?1,'test')",
            params![now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('hells-bells','back','/music/AC-DC/Back in Black/1-01 - AC-DC - Hells Bells.mp3','Hells Bells','AC/DC',?1,1,1,?2,'test')",
            params![acdc, now],
        ).unwrap();
        drop(connection);

        let projection = indexed_artist_catalog_projection(
            db.to_str().unwrap(),
            crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
        )
        .unwrap();

        assert_eq!(
            projection.album_keys.keys().cloned().collect::<Vec<_>>(),
            vec!["AC/DC"]
        );
        assert_eq!(
            projection.musicbrainz_ids.get("AC/DC").map(String::as_str),
            Some(acdc)
        );
    }

    #[test]
    fn configured_separator_never_resplits_native_multivalue_artist_tags() {
        let separator = Regex::new(r"\\+").unwrap();
        assert_eq!(
            artist_credit_values("Rob Wasserman\0Aaron Neville", &separator),
            ["Rob Wasserman", "Aaron Neville"]
        );
        assert_eq!(
            artist_credit_values("Rob Wasserman\x1fAaron Neville", &separator),
            ["Rob Wasserman", "Aaron Neville"]
        );
        assert_eq!(
            artist_credit_values(r"Rob Wasserman\\Aaron Neville", &separator),
            ["Rob Wasserman", "Aaron Neville"]
        );
    }

    #[test]
    fn established_database_warm_connection_is_read_only() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        drop(open_database(&db, true).unwrap());

        let (connection, version) = open_database_read_only(&db).unwrap();
        assert_eq!(version, SCHEMA_VERSION);
        let error = connection
            .execute("DELETE FROM albums", [])
            .expect_err("warm connection unexpectedly allowed a database write");
        assert!(error.to_string().to_ascii_lowercase().contains("readonly"));
    }

    #[test]
    fn runtime_auxiliary_state_round_trips_through_sqlite() {
        let temp = tempfile::tempdir().unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.scan.cache_dir = temp.path().to_string_lossy().into_owned();
        drop(open_database(&database_path(temp.path()), false).unwrap());

        write_runtime_cache_payload(
            &config,
            "source-selection-stats",
            "source_history",
            r#"{"sources":{"itunes":{"selected":2}}}"#,
        )
        .unwrap();

        assert_eq!(
            read_runtime_cache_payload(&config, "source-selection-stats").unwrap(),
            Some(r#"{"sources":{"itunes":{"selected":2}}}"#.to_string())
        );
        assert!(!temp.path().join("_history").exists());
    }

    #[test]
    fn compilation_resume_cursor_round_trips_through_canonical_sqlite_paths() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("Compilation");
        let track = album.join("03 - Current.mp3");
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let connection = open_database(&database_path(&config.scan.cache_dir), false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute(
            "INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')",
            params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now],
        ).unwrap();
        drop(connection);

        record_compilation_resume_track(&config, &album, Some(&track)).unwrap();
        assert_eq!(
            compilation_resume_track(&config, &album).unwrap(),
            Some(track)
        );
        record_compilation_resume_track(&config, &album, None).unwrap();
        assert_eq!(compilation_resume_track(&config, &album).unwrap(), None);
    }

    #[test]
    fn independent_database_builds_once_then_warm_loads() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        let initial = media_snapshot(&config, false).unwrap();
        let warm = media_snapshot(&config, false).unwrap();
        assert_eq!(initial.schema_version, SCHEMA_VERSION);
        assert_eq!(initial.albums.len(), 1);
        assert_eq!(warm.albums, initial.albums);
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let builds: i64 = connection
            .query_row(
                "SELECT count(*) FROM cache_history WHERE cache_type='picker_inventory'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(builds, 1);
        drop(connection);

        let unchanged = media_snapshot_incremental(&config).unwrap();
        assert_eq!(unchanged.albums.len(), 1);
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let details: String = connection
            .query_row(
                concat!(
                    "SELECT details_json FROM db_maintenance_state ",
                    "WHERE action_name='media-index-refresh'"
                ),
                [],
                |row| row.get(0),
            )
            .unwrap();
        let details: Value = serde_json::from_str(&details).unwrap();
        assert_eq!(details["mode"], "incremental");
        assert_eq!(details["album_tag_reads"], 0);
        assert_eq!(details["track_tag_reads"], 0);
        assert_eq!(details["resource_budget"]["metadata_readers"], 16);
        assert_eq!(details["resource_budget"]["database_writers"], 1);
        assert_eq!(details["resource_budget"]["maximum_batch_albums"], 64);
        assert_eq!(details["resource_budget"]["remote_provider_requests"], 0);
    }

    #[test]
    fn full_refresh_reuses_verified_inventory_and_retains_opaque_track_keys() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        write_index_test_track(
            &album.join("01.mp3"), "Track", "Album", "11111111-1111-4111-8111-111111111111",
        );
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let initial = media_snapshot(&config, true).unwrap();
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let details = || -> Value {
            let json: String = connection.query_row(
                "SELECT details_json FROM db_maintenance_state WHERE action_name='media-index-refresh'",
                [],
                |row| row.get(0),
            ).unwrap();
            serde_json::from_str(&json).unwrap()
        };
        let cold = details();
        assert_eq!(cold["album_tag_reads"], 1);
        connection.execute("UPDATE tracks SET track_key='opaque-windows-track'", []).unwrap();
        let repeated = media_snapshot(&config, true).unwrap();
        assert_eq!(repeated.albums[0].album_key, initial.albums[0].album_key);
        let reused = details();
        assert_eq!(reused["unchanged_albums"], 1);
        assert_eq!(reused["album_tag_reads"], 0);
        assert_eq!(reused["track_tag_reads"], 0);
        assert_eq!(reused["track_tag_reuses"], 1);

        image::RgbImage::new(30, 30).save(album.join("cover.jpg")).unwrap();
        let changed = media_snapshot(&config, true).unwrap();
        assert!(changed.albums[0].has_local_artwork);
        assert_eq!(changed.albums[0].album_key, initial.albums[0].album_key);
        let indexed_key: String = connection.query_row(
            "SELECT track_key FROM tracks", [], |row| row.get(0),
        ).unwrap();
        assert_eq!(indexed_key, "opaque-windows-track");
    }

    #[test]
    fn sqlite_refresh_streams_album_checkpoints_before_inventory_completion() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        for artist in 0..10 {
            for album in 0..13 {
                let path = library
                    .join(format!("Artist {artist:03}"))
                    .join(format!("Album {album:03}"));
                fs::create_dir_all(&path).unwrap();
                File::create(path.join("01.mp3")).unwrap();
            }
        }
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.index_batch_size = 16;
        let mut observed = Vec::new();
        let mut first_durable_batch = None;
        let database = database_path(&config.scan.cache_dir);

        let snapshot = media_snapshot_with_progress(&config, true, &mut |status| {
            observed.push(status.completed_albums);
            if status.completed_albums > 0 && first_durable_batch.is_none() {
                let connection = Connection::open(&database).unwrap();
                let staged: i64 = connection
                    .query_row(
                        concat!(
                            "SELECT count(*) FROM catalog_generation_albums ",
                            "WHERE generation_id=?1"
                        ),
                        [&status.maintenance_generation_id],
                        |row| row.get(0),
                    )
                    .unwrap();
                let published: i64 = connection
                    .query_row("SELECT count(*) FROM albums", [], |row| row.get(0))
                    .unwrap();
                first_durable_batch = Some((status.completed_albums, staged, published));
            }
            true
        })
        .unwrap();

        assert_eq!(snapshot.albums.len(), 130);
        let first_checkpoint = observed
            .iter()
            .copied()
            .find(|completed| *completed > 0)
            .expect("at least one persisted checkpoint");
        assert!(first_checkpoint < 130);
        assert_eq!(first_durable_batch, Some((16, 16, 0)));
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let counts: (i64, i64, i64) = connection
            .query_row(
                "SELECT count(*),count(DISTINCT path),(SELECT count(*) FROM tracks) FROM albums",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .unwrap();
        assert_eq!(counts, (130, 130, 130));
        let generation_id: String = connection
            .query_row(
                "SELECT active_generation_id FROM catalog_index_state WHERE singleton=1",
                [],
                |row| row.get(0),
            )
            .unwrap();
        let staged: Vec<String> = connection
            .prepare(
                "SELECT tracks_payload_json FROM catalog_generation_albums \
                 WHERE generation_id=?1 AND tracks_payload_json IS NOT NULL",
            )
            .unwrap()
            .query_map([generation_id], |row| row.get(0))
            .unwrap()
            .collect::<Result<_, _>>()
            .unwrap();
        assert_eq!(staged.len(), 130);
        assert!(staged.iter().all(|payload| {
            serde_json::from_str::<Vec<Value>>(payload)
                .map(|tracks| tracks.len() == 1)
                .unwrap_or(false)
        }));
    }

    #[test]
    fn sqlite_refresh_batches_unchanged_albums_when_removing_one_folder() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let artist = library.join("Checkpoint Artist");
        for album in 0..33 {
            let path = artist.join(format!("Album {album:02}"));
            fs::create_dir_all(&path).unwrap();
            File::create(path.join("01.mp3")).unwrap();
        }
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.index_batch_adaptive = true;
        assert_eq!(media_snapshot(&config, true).unwrap().albums.len(), 33);
        let database = database_path(&config.scan.cache_dir);
        let connection = Connection::open(&database).unwrap();
        connection
            .execute(
                "UPDATE db_maintenance_state SET details_json=json_set(
                    details_json,'$.adaptive_batching.final_size',1)
                 WHERE action_name='media-index-refresh'",
                [],
            )
            .unwrap();
        drop(connection);
        let removed = artist.join("Album 00");
        fs::remove_file(removed.join("01.mp3")).unwrap();
        fs::remove_dir(removed).unwrap();

        assert_eq!(media_snapshot_incremental(&config).unwrap().albums.len(), 32);
        let connection = Connection::open(&database).unwrap();
        let timings: String = connection
            .query_row(
                "SELECT timings_json FROM catalog_generations JOIN catalog_index_state
                 ON generation_id=active_generation_id",
                [],
                |row| row.get(0),
            )
            .unwrap();
        let timings: Value = serde_json::from_str(&timings).unwrap();
        assert_eq!(timings["adaptive_batching"]["initial_size"], 1);
        assert_eq!(timings["unchanged_albums"], 32);
        assert_eq!(timings["removed_albums"], 1);
        assert!(timings["checkpoint_commits"].as_u64().unwrap() < 32);
    }

    #[test]
    fn sqlite_refresh_recovers_committed_batch_without_partial_publication() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        for album in 0..40 {
            let path = library
                .join("Recovery Artist")
                .join(format!("Album {album:03}"));
            fs::create_dir_all(&path).unwrap();
            File::create(path.join("01.mp3")).unwrap();
        }
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.index_batch_size = 16;
        let database = database_path(&config.scan.cache_dir);

        let interrupted = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            let _ = media_snapshot_with_progress(&config, true, &mut |status| {
                assert!(
                    status.completed_albums < 16,
                    "simulated worker loss after first durable batch"
                );
                true
            });
        }));
        assert!(interrupted.is_err());

        let connection = Connection::open(&database).unwrap();
        let (generation, state): (String, String) = connection
            .query_row(
                concat!(
                    "SELECT generation_id,state FROM catalog_generations ",
                    "WHERE state='building' ORDER BY created_at DESC LIMIT 1"
                ),
                [],
                |row| Ok((row.get(0)?, row.get(1)?)),
            )
            .unwrap();
        assert_eq!(state, "building");
        assert_eq!(
            connection
                .query_row(
                    concat!(
                        "SELECT count(*) FROM catalog_generation_albums ",
                        "WHERE generation_id=?1"
                    ),
                    [&generation],
                    |row| row.get::<_, i64>(0),
                )
                .unwrap(),
            16
        );
        assert_eq!(
            connection
                .query_row("SELECT count(*) FROM albums", [], |row| row
                    .get::<_, i64>(0))
                .unwrap(),
            0
        );
        connection
            .execute(
                concat!(
                    "UPDATE catalog_generations SET ",
                    "lease_expires_at='2000-01-01T00:00:00.000Z' ",
                    "WHERE generation_id=?1"
                ),
                [&generation],
            )
            .unwrap();
        drop(connection);

        let recovered = media_snapshot(&config, true).unwrap();
        assert_eq!(recovered.albums.len(), 40);
        let connection = Connection::open(&database).unwrap();
        let active: String = connection
            .query_row(
                "SELECT active_generation_id FROM catalog_index_state WHERE singleton=1",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(active, generation);
        let generation_state: String = connection
            .query_row(
                "SELECT state FROM catalog_generations WHERE generation_id=?1",
                [&generation],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(generation_state, "published");
        assert_eq!(
            connection
                .query_row("SELECT count(*) FROM albums", [], |row| row
                    .get::<_, i64>(0))
                .unwrap(),
            40
        );
    }

    #[test]
    fn sqlite_validation_and_publication_interruptions_preserve_atomic_catalog() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let baseline = library.join("Recovery Artist").join("Baseline");
        fs::create_dir_all(&baseline).unwrap();
        File::create(baseline.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.index_batch_size = 1;
        media_snapshot(&config, false).unwrap();
        let database = database_path(&config.scan.cache_dir);

        let published_state = || {
            let connection = Connection::open(&database).unwrap();
            connection
                .query_row(
                    "SELECT active_generation_id,(SELECT count(*) FROM albums),\
                     (SELECT count(DISTINCT path) FROM albums) \
                     FROM catalog_index_state WHERE singleton=1",
                    [],
                    |row| {
                        Ok((
                            row.get::<_, String>(0)?,
                            row.get::<_, i64>(1)?,
                            row.get::<_, i64>(2)?,
                        ))
                    },
                )
                .unwrap()
        };
        let initial = published_state();
        assert_eq!((initial.1, initial.2), (1, 1));

        let validation_album = library.join("Recovery Artist").join("Validation");
        fs::create_dir_all(&validation_album).unwrap();
        File::create(validation_album.join("01.mp3")).unwrap();
        crate::catalog_index_coordinator::interrupt_next_validation_for_test();
        let validation_error = media_snapshot(&config, true).unwrap_err();
        assert!(validation_error.contains("Forced interruption"));
        assert_eq!(published_state(), initial);

        let connection = Connection::open(&database).unwrap();
        let failed_validation: CatalogGenerationLease = connection
            .query_row(
                "SELECT generation_id,owner_token,mode \
                 FROM catalog_generations WHERE state='failed' \
                 ORDER BY created_at DESC LIMIT 1",
                [],
                |row| {
                    Ok(CatalogGenerationLease {
                        generation_id: row.get(0)?,
                        owner_token: row.get(1)?,
                        scan_token: String::new(),
                        mode: row.get(2)?,
                        resumed: false,
                    })
                },
            )
            .unwrap();
        assert!(
            assert_publication_lease(&connection, &failed_validation)
                .unwrap_err()
                .contains("stale worker")
        );
        drop(connection);

        media_snapshot(&config, true).unwrap();
        let validated = published_state();
        assert_ne!(validated.0, initial.0);
        assert_eq!((validated.1, validated.2), (2, 2));

        let publication_album = library.join("Recovery Artist").join("Publication");
        fs::create_dir_all(&publication_album).unwrap();
        File::create(publication_album.join("01.mp3")).unwrap();
        interrupt_next_publication_for_test();
        let publication_error = media_snapshot(&config, true).unwrap_err();
        assert!(publication_error.contains("Forced interruption"));
        assert_eq!(published_state(), validated);

        media_snapshot(&config, true).unwrap();
        let recovered = published_state();
        assert_ne!(recovered.0, validated.0);
        assert_eq!((recovered.1, recovered.2), (3, 3));
    }

    #[test]
    fn change_notice_reads_precomputed_summary_without_rescanning_library() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let first = library.join("Artist").join("First");
        fs::create_dir_all(&first).unwrap();
        File::create(first.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        media_snapshot(&config, false).unwrap();
        assert_eq!(super::find_media_index_changes(&config).unwrap().count, 0);

        let second = library.join("Artist").join("Second");
        fs::create_dir_all(&second).unwrap();
        File::create(second.join("01.mp3")).unwrap();
        assert_eq!(
            super::find_media_index_changes(&config).unwrap().count,
            0,
            "UI reads must not walk the filesystem"
        );
        assert_eq!(detect_media_index_changes(&config).unwrap().added, 1);
        assert_eq!(super::find_media_index_changes(&config).unwrap().added, 1);
    }

    #[test]
    fn manifest_probe_detects_modified_artwork_moved_added_and_removed_albums() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let original = library.join("Artist").join("Original");
        fs::create_dir_all(&original).unwrap();
        let track = original.join("01.mp3");
        fs::write(&track, b"original track bytes").unwrap();
        fs::write(original.join("cover.jpg"), b"original cover bytes").unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        media_snapshot(&config, false).unwrap();

        fs::write(&track, b"changed tag-sized track bytes").unwrap();
        assert_eq!(
            super::find_media_index_changes(&config).unwrap().count,
            0,
            "cached reads must not probe physical files"
        );
        let changed_track = detect_media_index_changes(&config).unwrap();
        assert_eq!(changed_track.changed, 1);
        assert_eq!(changed_track.membership_counts(), (0, 0, 0));
        media_snapshot_incremental(&config).unwrap();

        let newer =
            fs::metadata(&track).unwrap().modified().unwrap() + std::time::Duration::from_secs(2);
        File::options()
            .write(true)
            .open(&track)
            .unwrap()
            .set_times(fs::FileTimes::new().set_modified(newer))
            .unwrap();
        let timestamp = detect_media_index_changes(&config).unwrap();
        assert_eq!(timestamp.changed, 1);
        assert_eq!(timestamp.membership_counts(), (0, 0, 0));
        media_snapshot_incremental(&config).unwrap();

        fs::write(original.join("cover.jpg"), b"replacement cover bytes").unwrap();
        let changed_artwork = detect_media_index_changes(&config).unwrap();
        assert_eq!(changed_artwork.changed, 1);
        assert_eq!(changed_artwork.membership_counts(), (0, 0, 0));
        media_snapshot_incremental(&config).unwrap();

        config.media_classification.sharing_enabled = true;
        config.scan.postgres_coordination = true;
        assert_eq!(
            detect_media_index_changes(&config).unwrap().membership_counts(),
            (0, 0, 0),
        );
        config.media_classification.sharing_enabled = false;
        config.scan.postgres_coordination = false;

        let moved = library.join("Artist").join("Moved");
        fs::rename(&original, &moved).unwrap();
        let moved_change = detect_media_index_changes(&config).unwrap();
        assert_eq!(moved_change.membership_counts(), (0, 1, 0));
        assert_eq!(moved_change.moved, 1);
        assert_eq!(moved_change.added, 0);
        assert_eq!(moved_change.removed, 0);
        media_snapshot_incremental(&config).unwrap();

        let added = library.join("Artist").join("Added");
        fs::create_dir_all(&added).unwrap();
        fs::write(added.join("01.mp3"), b"added track").unwrap();
        let added_change = detect_media_index_changes(&config).unwrap();
        assert_eq!(added_change.added, 1);
        assert_eq!(added_change.membership_counts(), (1, 0, 0));
        media_snapshot_incremental(&config).unwrap();

        fs::remove_dir_all(&added).unwrap();
        let removed_change = detect_media_index_changes(&config).unwrap();
        assert_eq!(removed_change.removed, 1);
        assert_eq!(removed_change.membership_counts(), (0, 0, 1));
        let offline = temp.path().join("offline");
        fs::rename(&library, offline).unwrap();
        assert!(detect_media_index_changes(&config).is_err());
        assert_eq!(
            super::find_media_index_changes(&config)
                .unwrap()
                .membership_counts(),
            (0, 0, 1),
        );
    }

    #[test]
    fn new_media_notice_and_refresh_use_audio_folders_not_library_layout() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let original = library.join("Artist").join("Album");
        fs::create_dir_all(&original).unwrap();
        File::create(original.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        assert_eq!(media_snapshot(&config, false).unwrap().albums.len(), 1);

        for name in [
            "New Artist/Debut",
            "Soundtracks/New OST",
            "Various Artists/New Collection",
        ] {
            let folder = library.join(name);
            fs::create_dir_all(&folder).unwrap();
            File::create(folder.join("01.mp3")).unwrap();
        }
        fs::create_dir_all(library.join("Empty Folder")).unwrap();
        assert_eq!(find_media_index_changes(&config).unwrap().count, 3);
        // Ordinary startup still reuses the saved index until the user asks to refresh.
        assert_eq!(media_snapshot(&config, false).unwrap().albums.len(), 1);
        assert_eq!(media_snapshot(&config, true).unwrap().albums.len(), 4);
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let without_track_manifest: i64 = connection
            .query_row(
                "SELECT count(*) FROM albums WHERE inventory_fingerprint = ''",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(without_track_manifest, 0);
        let indexed_tracks: i64 = connection
            .query_row("SELECT count(*) FROM tracks", [], |row| row.get(0))
            .unwrap();
        assert_eq!(indexed_tracks, 4);
    }

    #[test]
    fn incremental_refresh_changes_only_the_album_delta() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let first = library.join("Artist").join("First");
        let second = library.join("Artist").join("Second");
        fs::create_dir_all(&first).unwrap();
        fs::create_dir_all(&second).unwrap();
        File::create(first.join("01.mp3")).unwrap();
        File::create(second.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        assert_eq!(media_snapshot(&config, false).unwrap().albums.len(), 2);
        let db_path = database_path(&config.scan.cache_dir);
        {
            let connection = Connection::open(&db_path).unwrap();
            connection
                .execute(
                    "UPDATE albums SET updated_at='unchanged-sentinel' WHERE album_name='First'",
                    [],
                )
                .unwrap();
            connection
                .execute(
                    "UPDATE tracks SET updated_at='unchanged-track-sentinel' WHERE album_key=(SELECT album_key FROM albums WHERE album_name='First')",
                    [],
                )
                .unwrap();
        }

        let third = library.join("Artist").join("Third");
        fs::create_dir_all(&third).unwrap();
        File::create(third.join("01.mp3")).unwrap();
        let snapshot = media_snapshot_incremental(&config).unwrap();
        assert_eq!(snapshot.albums.len(), 3);
        {
            let connection = Connection::open(&db_path).unwrap();
            assert_eq!(
                connection
                    .query_row(
                        "SELECT updated_at FROM albums WHERE album_name='First'",
                        [],
                        |row| row.get::<_, String>(0),
                    )
                    .unwrap(),
                "unchanged-sentinel"
            );
            assert_eq!(
                connection
                    .query_row(
                        "SELECT updated_at FROM tracks WHERE album_key=(SELECT album_key FROM albums WHERE album_name='First')",
                        [],
                        |row| row.get::<_, String>(0),
                    )
                    .unwrap(),
                "unchanged-track-sentinel"
            );
            let details: String = connection
                .query_row(
                    "SELECT payload_json FROM cache_history WHERE cache_type='picker_inventory' ORDER BY history_id DESC LIMIT 1",
                    [],
                    |row| row.get(0),
                )
                .unwrap();
            let details: Value = serde_json::from_str(&details).unwrap();
            assert_eq!(details["mode"], "incremental");
            assert_eq!(details["changed_albums"], 1);
            assert_eq!(details["removed_albums"], 0);
        }

        fs::remove_dir_all(&second).unwrap();
        let snapshot = media_snapshot_incremental(&config).unwrap();
        assert_eq!(snapshot.albums.len(), 2);
        let connection = Connection::open(&db_path).unwrap();
        assert_eq!(
            connection
                .query_row(
                    "SELECT updated_at FROM albums WHERE album_name='First'",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
            "unchanged-sentinel"
        );
        assert_eq!(
            connection
                .query_row("SELECT count(*) FROM albums", [], |row| row
                    .get::<_, i64>(0))
                .unwrap(),
            2
        );
    }

    #[test]
    fn incremental_generation_reconciles_multiple_changes_and_preserves_history() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let artist = library.join("Incremental Artist");
        let fixtures = [
            ("Keep", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"),
            ("Changed", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"),
            ("Moved", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3"),
            ("Removed", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4"),
        ];
        for (name, mbid) in fixtures {
            let folder = artist.join(name);
            fs::create_dir_all(&folder).unwrap();
            write_index_test_track(&folder.join("01.mp3"), name, name, mbid);
            fs::write(folder.join("cover.jpg"), format!("{name} cover")).unwrap();
        }
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.index_batch_size = 1;
        let initial = media_snapshot(&config, false).unwrap();
        assert_eq!(initial.albums.len(), 4);
        for album in &initial.albums {
            save_album_category_override(&config, &album.album_key, "soundtracks").unwrap();
        }
        let database = database_path(&config.scan.cache_dir);
        {
            let connection = Connection::open(&database).unwrap();
            connection
                .execute(
                    "UPDATE albums SET updated_at='keep-album-sentinel' WHERE album_name='Keep'",
                    [],
                )
                .unwrap();
            connection
                .execute(
                    "UPDATE tracks SET updated_at='keep-track-sentinel' WHERE album_key=(SELECT album_key FROM albums WHERE album_name='Keep')",
                    [],
                )
                .unwrap();
            connection
                .execute(
                    "UPDATE albums SET status='processed',processed_at='2026-11-01T00:00:00Z',selected_source='musicbrainz' WHERE album_name IN ('Changed','Moved')",
                    [],
                )
                .unwrap();
        }

        // Accumulate every supported physical delta before one explicit
        // incremental publication. Cached UI reads must remain DB-only.
        write_index_test_track(
            &artist.join("Changed").join("01.mp3"),
            "Changed title",
            "Changed",
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2",
        );
        fs::write(artist.join("Changed").join("cover.jpg"), b"new cover bytes").unwrap();
        fs::rename(artist.join("Moved"), artist.join("Moved Elsewhere")).unwrap();
        fs::remove_dir_all(artist.join("Removed")).unwrap();
        let added = artist.join("Added");
        fs::create_dir_all(&added).unwrap();
        write_index_test_track(
            &added.join("01.mp3"),
            "Added",
            "Added",
            "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa5",
        );
        assert_eq!(super::find_media_index_changes(&config).unwrap().count, 0);
        let changes = detect_media_index_changes(&config).unwrap();
        assert_eq!(
            (
                changes.added,
                changes.changed,
                changes.moved,
                changes.removed
            ),
            (1, 1, 1, 1)
        );

        let snapshot = media_snapshot_incremental(&config).unwrap();
        assert_eq!(snapshot.albums.len(), 4);
        let restored = load_album_category_overrides(database.to_string_lossy().as_ref()).unwrap();
        let expected = initial
            .albums
            .iter()
            .filter(|album| album.title != "Removed")
            .map(|album| (album.album_key.to_ascii_lowercase(), "soundtracks".to_string()))
            .collect::<HashMap<_, _>>();
        assert_eq!(restored, expected);
        let connection = Connection::open(&database).unwrap();
        assert_eq!(
            connection
                .query_row(
                    "SELECT updated_at FROM albums WHERE album_name='Keep'",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
            "keep-album-sentinel"
        );
        assert_eq!(
            connection
                .query_row(
                    "SELECT updated_at FROM tracks WHERE album_key=(SELECT album_key FROM albums WHERE album_name='Keep')",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
            "keep-track-sentinel"
        );
        for album in ["Changed", "Moved"] {
            let (status, processed_at, source): (String, String, String) = connection
                .query_row(
                    "SELECT status,processed_at,selected_source FROM albums WHERE album_name=?1",
                    [album],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
                )
                .unwrap();
            assert_eq!(status, "processed");
            assert_eq!(processed_at, "2026-11-01T00:00:00Z");
            assert_eq!(source, "musicbrainz");
        }
        assert_eq!(
            connection
                .query_row(
                    "SELECT path FROM albums WHERE album_name='Moved'",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
            artist.join("Moved Elsewhere").to_string_lossy()
        );
        assert_eq!(
            connection
                .query_row(
                    "SELECT count(*) FROM albums WHERE album_name='Removed'",
                    [],
                    |row| row.get::<_, i64>(0),
                )
                .unwrap(),
            0
        );
        let details: Value = serde_json::from_str(
            &connection
                .query_row(
                    "SELECT details_json FROM db_maintenance_state WHERE action_name='media-index-refresh'",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
        )
        .unwrap();
        assert_eq!(details["mode"], "incremental");
        assert_eq!(details["changed_albums"], 3);
        assert_eq!(details["moved_albums"], 1);
        assert_eq!(details["removed_albums"], 1);
        assert_eq!(details["unchanged_albums"], 1);
        assert_eq!(
            connection
                .query_row(
                    "SELECT count(*) FROM catalog_index_events WHERE generation_id=(SELECT active_generation_id FROM catalog_index_state WHERE singleton=1) AND operation='move'",
                    [],
                    |row| row.get::<_, i64>(0),
                )
                .unwrap(),
            1
        );
    }

    #[test]
    fn incremental_move_preserves_duplicate_album_identity_and_history() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let artist = library.join("Duplicate Artist");
        let original = artist.join("Twin Original");
        let duplicate = artist.join("Twin Copy");
        for folder in [&original, &duplicate] {
            fs::create_dir_all(folder).unwrap();
            write_index_test_track(
                &folder.join("01.mp3"),
                "Twin track",
                "Twin Album",
                "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
            );
            fs::write(folder.join("cover.jpg"), b"twin cover").unwrap();
        }
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        assert_eq!(media_snapshot(&config, false).unwrap().albums.len(), 2);
        let database = database_path(&config.scan.cache_dir);
        let (duplicate_key, duplicate_path) = {
            let connection = Connection::open(&database).unwrap();
            let value: (String, String) = connection
                .query_row(
                    "SELECT album_key,path FROM albums WHERE album_key LIKE '%:copy:%'",
                    [],
                    |row| Ok((row.get(0)?, row.get(1)?)),
                )
                .unwrap();
            connection
                .execute(
                    "UPDATE albums SET status='processed',processed_at='2026-11-01T00:00:00Z',selected_source='discogs' WHERE album_key=?1",
                    [&value.0],
                )
                .unwrap();
            (value.0, PathBuf::from(value.1))
        };

        let moved = artist.join("Moved Twin Copy");
        save_album_category_override(&config, &duplicate_key, "soundtracks").unwrap();
        fs::rename(&duplicate_path, &moved).unwrap();
        assert_eq!(detect_media_index_changes(&config).unwrap().moved, 1);
        media_snapshot_incremental(&config).unwrap();
        let connection = Connection::open(&database).unwrap();
        let (key, status, processed_at, source): (String, String, String, String) = connection
            .query_row(
                "SELECT album_key,status,processed_at,selected_source FROM albums WHERE lower(path)=lower(?1)",
                [moved.to_string_lossy().as_ref()],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
            )
            .unwrap();
        assert_eq!(key, duplicate_key);
        assert_eq!(
            load_album_category_overrides(database.to_str().unwrap()).unwrap()[&duplicate_key],
            "soundtracks"
        );
        assert_eq!(status, "processed");
        assert_eq!(processed_at, "2026-11-01T00:00:00Z");
        assert_eq!(source, "discogs");
        let details: Value = serde_json::from_str(
            &connection
                .query_row(
                    "SELECT details_json FROM db_maintenance_state WHERE action_name='media-index-refresh'",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
        )
        .unwrap();
        assert_eq!(details["moved_albums"], 1);
        assert_eq!(details["removed_albums"], 0);
    }

    #[test]
    fn media_change_notice_and_refresh_reconcile_tracks_inside_existing_album() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("Large COMP");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        File::create(album.join("02.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        let initial = media_snapshot(&config, false).unwrap();
        assert_eq!(initial.albums.len(), 1);
        assert_eq!(initial.albums[0].compilation_tracks.len(), 2);
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);

        fs::write(album.join("03.mp3"), b"new track").unwrap();
        let addition = detect_media_index_changes(&config).unwrap();
        assert_eq!(addition.count, 1);
        assert_eq!(addition.membership_counts(), (1, 0, 0));
        let added = media_snapshot(&config, true).unwrap();
        assert_eq!(added.albums[0].track_count, 3);
        assert_eq!(added.albums[0].compilation_tracks.len(), 3);
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);

        fs::rename(album.join("03.mp3"), album.join("04.mp3")).unwrap();
        let rename = detect_media_index_changes(&config).unwrap();
        assert_eq!(rename.membership_counts(), (0, 1, 0));
        media_snapshot_incremental(&config).unwrap();
        assert_eq!(
            super::find_media_index_changes(&config)
                .unwrap()
                .membership_counts(),
            (0, 0, 0),
        );

        fs::write(album.join("01.mp3"), b"changed in place").unwrap();
        let content_edit = detect_media_index_changes(&config).unwrap();
        assert_eq!(content_edit.count, 1);
        assert_eq!(content_edit.membership_counts(), (0, 0, 0));
        assert_eq!(
            media_snapshot(&config, true).unwrap().albums[0].track_count,
            3
        );
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);

        fs::remove_file(album.join("02.mp3")).unwrap();
        let deletion = detect_media_index_changes(&config).unwrap();
        assert_eq!(deletion.count, 1);
        assert_eq!(deletion.membership_counts(), (0, 0, 1));
        let removed = media_snapshot(&config, true).unwrap();
        assert_eq!(removed.albums[0].track_count, 2);
        assert_eq!(removed.albums[0].compilation_tracks.len(), 2);
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let stale: i64 = connection
            .query_row(
                "SELECT count(*) FROM tracks WHERE lower(path) LIKE '%02.mp3'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(stale, 0);
    }

    #[test]
    fn splined_owned_track_writes_advance_only_the_album_inventory_baseline() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("Large COMP");
        fs::create_dir_all(&album).unwrap();
        let first = album.join("01.mp3");
        let second = album.join("02.mp3");
        fs::write(&first, b"first").unwrap();
        fs::write(&second, b"second").unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.scan.scan_mode_timeout = crate::config::ScanTimeout(0.0);
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        media_snapshot(&config, false).unwrap();
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);

        // Simulate artwork embedding performed by SPLINED itself.
        fs::write(&first, b"first-with-embedded-artwork").unwrap();
        let embedded = detect_media_index_changes(&config).unwrap();
        assert_eq!(embedded.count, 1);
        assert_eq!(embedded.membership_counts(), (0, 0, 0));
        record_album_outcome(&config, &album, "installed", Some("embed-queue")).unwrap();
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);

        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let saved_size: i64 = connection
            .query_row(
                "SELECT file_size FROM tracks WHERE lower(path) LIKE '%01.mp3'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(saved_size, fs::metadata(&first).unwrap().len() as i64);
        drop(connection);

        // A later change outside SPLINED must still produce the notice.
        fs::write(&second, b"external-change-after-completion").unwrap();
        let changes = find_media_index_changes(&config).unwrap();
        assert_eq!(changes.count, 1);
        assert_eq!(changes.changed, 1);
    }

    #[test]
    fn initial_refresh_reads_every_track_credit_for_fallback_and_identified_albums() {
        fn frame(id: &str, text: &str) -> Vec<u8> {
            let mut payload = vec![3];
            payload.extend_from_slice(text.as_bytes());
            let size = payload.len() as u32;
            let mut bytes = id.as_bytes().to_vec();
            bytes.extend_from_slice(&[
                ((size >> 21) & 0x7f) as u8,
                ((size >> 14) & 0x7f) as u8,
                ((size >> 7) & 0x7f) as u8,
                (size & 0x7f) as u8,
                0,
                0,
            ]);
            bytes.extend_from_slice(&payload);
            bytes
        }

        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let normal = library.join("Artist").join("Normal Album");
        let fallback = library.join("Various Artists").join("Fallback COMP");
        fs::create_dir_all(&normal).unwrap();
        fs::create_dir_all(&fallback).unwrap();
        let release = "11111111-1111-4111-8111-111111111111";
        let body = [
            frame("TIT2", "First"),
            frame("TPE1", "Artist"),
            frame("TALB", "Normal Album"),
            frame("TPE2", "Artist"),
            frame("TXXX", &format!("MUSICBRAINZ_ALBUMID\0{release}")),
        ]
        .concat();
        let size = body.len() as u32;
        let mut tagged = b"ID3\x04\x00\x00".to_vec();
        tagged.extend_from_slice(&[
            ((size >> 21) & 0x7f) as u8,
            ((size >> 14) & 0x7f) as u8,
            ((size >> 7) & 0x7f) as u8,
            (size & 0x7f) as u8,
        ]);
        tagged.extend_from_slice(&body);
        tagged.extend_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
        fs::write(normal.join("01.mp3"), tagged).unwrap();
        File::create(normal.join("02.mp3")).unwrap();
        File::create(fallback.join("01.mp3")).unwrap();
        File::create(fallback.join("02.mp3")).unwrap();

        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("db").to_string_lossy().into_owned();
        let snapshot = media_snapshot(&config, false).unwrap();
        assert_eq!(snapshot.albums.len(), 2);
        assert_eq!(
            snapshot
                .albums
                .iter()
                .find(|album| album.title == "Fallback COMP")
                .unwrap()
                .compilation_tracks
                .len(),
            2
        );
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let payload: String = connection
            .query_row(
                "SELECT payload_json FROM cache_history WHERE cache_type='picker_inventory' ORDER BY history_id DESC LIMIT 1",
                [],
                |row| row.get(0),
            )
            .unwrap();
        let payload: Value = serde_json::from_str(&payload).unwrap();
        assert_eq!(payload["tracks"], 4);
        assert_eq!(payload["track_tag_reads"], 4);

        // A database published before the multi-value Artist credit contract
        // can have unchanged track files but stale single-value Artist rows.
        // The next explicit refresh must republish those credits once instead
        // of preserving the old row forever through size/mtime reuse.
        connection
            .execute(
                "UPDATE tracks SET artist_name='Stale Artist' WHERE lower(path) LIKE '%01.mp3'",
                [],
            )
            .unwrap();
        connection
            .execute(
                "UPDATE db_maintenance_state SET details_json='{}' WHERE action_name='media-index-refresh'",
                [],
            )
            .unwrap();
        drop(connection);

        media_snapshot(&config, true).unwrap();
        let connection = Connection::open(database_path(&config.scan.cache_dir)).unwrap();
        let refreshed_artist: String = connection
            .query_row(
                "SELECT artist_name FROM tracks WHERE lower(path) LIKE '%normal album%01.mp3'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(refreshed_artist, "Artist");
        let details: String = connection
            .query_row(
                "SELECT details_json FROM db_maintenance_state WHERE action_name='media-index-refresh'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        let details: Value = serde_json::from_str(&details).unwrap();
        assert_eq!(
            details["track_credit_index_version"],
            TRACK_CREDIT_INDEX_VERSION
        );
    }

    #[test]
    fn windows_refresh_indexes_dot_prefixed_artist_and_album_folders() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let original = library.join("Artist").join("Album");
        fs::create_dir_all(&original).unwrap();
        File::create(original.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        assert_eq!(media_snapshot(&config, false).unwrap().albums.len(), 1);

        let dot_artist = library.join(".38 Special").join("The Very Best");
        let dot_album = library.join("Britney Spears").join("...Baby One More Time");
        for folder in [&dot_artist, &dot_album] {
            fs::create_dir_all(folder).unwrap();
            File::create(folder.join("01.mp3")).unwrap();
            #[cfg(windows)]
            {
                let status = std::process::Command::new("attrib")
                    .arg("+h")
                    .arg(folder)
                    .status()
                    .expect("set Windows Hidden attribute");
                assert!(status.success());
            }
        }
        assert_eq!(find_media_index_changes(&config).unwrap().count, 2);
        let refreshed = media_snapshot(&config, true).unwrap();
        let paths = refreshed
            .albums
            .iter()
            .map(|album| album.path.as_str())
            .collect::<Vec<_>>();
        assert!(paths.contains(&dot_artist.to_string_lossy().as_ref()));
        assert!(paths.contains(&dot_album.to_string_lossy().as_ref()));
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);
    }

    #[test]
    fn shared_refresh_keeps_published_folder_policy_and_adds_new_audio_album() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let original = library.join("Artist").join("Album");
        fs::create_dir_all(&original).unwrap();
        File::create(original.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        config.scan.sqlite_shared = true;
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, true).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let published_signature = json!({
            "schema_version": SCHEMA_VERSION,
            "library_root": "/music",
            "ignored_subs": ["ignore-me"],
            "cover_name": "folder",
        });
        connection.execute(
            "INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')",
            params![INVENTORY_KEY, published_signature.to_string(), now],
        ).unwrap();
        drop(connection);

        let new_album = library.join("Various Artists").join("Compilation");
        fs::create_dir_all(&new_album).unwrap();
        File::create(new_album.join("01.mp3")).unwrap();
        let ignored = library.join("ignore-me").join("Not an Album");
        fs::create_dir_all(&ignored).unwrap();
        File::create(ignored.join("01.mp3")).unwrap();
        assert_eq!(find_media_index_changes(&config).unwrap().count, 2);
        let snapshot = media_snapshot(&config, true).unwrap();
        assert_eq!(snapshot.albums.len(), 2);
        assert!(snapshot.albums.iter().all(|album| {
            album
                .path
                .starts_with(&library.to_string_lossy().to_string())
        }));
        let connection = Connection::open(&db).unwrap();
        let saved: String = connection
            .query_row(
                "SELECT signature_json FROM picker_inventory WHERE inventory_key=?",
                [INVENTORY_KEY],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(
            serde_json::from_str::<Value>(&saved).unwrap(),
            json!({
                "schema_version": SCHEMA_VERSION,
                "library_root": "/music",
                "ignored_subs": ["ignore-me"],
                "cover_name": "folder",
                "artist_separator_regex": crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX,
            })
        );
        assert_eq!(find_media_index_changes(&config).unwrap().count, 0);
    }

    #[test]
    fn saved_config_is_rediscovered_and_loads_the_complete_library() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        for (artist, albums) in [
            ("Artist One", ["First Album", "Second Album"].as_slice()),
            ("Artist Two", ["Only Album"].as_slice()),
        ] {
            for album in albums {
                let folder = library.join(artist).join(album);
                fs::create_dir_all(&folder).unwrap();
                File::create(folder.join("01.mp3")).unwrap();
            }
        }

        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.scan_library_dir = config.library.music_library.clone();
        config.scan.cache_dir = temp.path().join("database").to_string_lossy().into_owned();
        config.scan.temporary_cache_dir =
            temp.path().join("temporary").to_string_lossy().into_owned();
        config.scan.log_dir = temp.path().join("logs").to_string_lossy().into_owned();
        config.credentials.credential_dir = temp
            .path()
            .join("credentials")
            .to_string_lossy()
            .into_owned();

        crate::settings::save_config_at_root(&config, temp.path()).unwrap();
        let rediscovered = crate::config::load_config_at_root(temp.path()).unwrap();
        assert_eq!(
            rediscovered.library.music_library,
            config.library.music_library
        );
        assert_eq!(rediscovered.scan.cache_dir, config.scan.cache_dir);

        let snapshot = media_snapshot(&rediscovered, false).unwrap();
        assert_eq!(
            snapshot.database_path,
            database_path(&config.scan.cache_dir).to_string_lossy()
        );
        assert_eq!(snapshot.albums.len(), 3);
        assert_eq!(
            snapshot
                .albums
                .iter()
                .map(|album| album.artist.as_str())
                .collect::<std::collections::BTreeSet<_>>()
                .len(),
            2
        );
        assert_eq!(
            snapshot
                .albums
                .iter()
                .map(|album| album.path.as_str())
                .collect::<std::collections::BTreeSet<_>>()
                .len(),
            3
        );
    }

    #[test]
    fn existing_compilation_art_requires_same_recording_artist_and_verified_front() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().join("music");
        fs::create_dir_all(&root).unwrap();
        let current = root.join("current.mp3");
        let matching = root.join("matching.mp3");
        let second_album = root.join("second-album");
        fs::create_dir_all(&second_album).unwrap();
        let matching_second = second_album.join("matching-second.mp3");
        let wrong_artist = root.join("wrong-artist.mp3");
        let wrong_recording = root.join("wrong-recording.mp3");
        let stale = root.join("stale.mp3");
        for track in [
            &current,
            &matching,
            &matching_second,
            &wrong_artist,
            &wrong_recording,
            &stale,
        ] {
            File::create(track).unwrap();
        }
        let db = temp.path().join("existing.db");
        let connection = open_database(&db, false).unwrap();
        let root_text = root.to_string_lossy().into_owned();
        let mapper = PathMapper::new(&root_text, &root_text).unwrap();
        let recording = "11111111-1111-4111-8111-111111111111";
        let other_recording = "22222222-2222-4222-8222-222222222222";
        let artist = "33333333-3333-4333-8333-333333333333";
        let other_artist = "44444444-4444-4444-8444-444444444444";
        let verified_hash = "a".repeat(64);
        let stale_hash = "b".repeat(64);
        for (track, row_recording, row_artist, hash) in [
            (&current, recording, artist, verified_hash.as_str()),
            (
                &wrong_artist,
                recording,
                other_artist,
                verified_hash.as_str(),
            ),
            (
                &wrong_recording,
                other_recording,
                artist,
                verified_hash.as_str(),
            ),
            (&stale, recording, artist, stale_hash.as_str()),
            (&matching, recording, artist, verified_hash.as_str()),
            (&matching_second, recording, artist, verified_hash.as_str()),
        ] {
            connection.execute(
                "INSERT INTO compilation_track_artwork(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) VALUES(?, ?, ?, 'local', 'fixture', ?, 'embedded-replaced', '2026-10-18', 'test')",
                params![track.to_string_lossy(), row_recording, row_artist, hash],
            ).unwrap();
        }
        let artists = vec![artist.to_string()];
        let selected = find_existing_compilation_artwork_with(
            &connection,
            &mapper,
            recording,
            &artists,
            &current,
            |_, hash| hash == verified_hash,
        )
        .unwrap()
        .unwrap();
        assert_eq!(selected.track_path, matching);
        assert_eq!(selected.artwork_sha256, verified_hash);
        let all = find_existing_compilation_artworks_with(
            &connection,
            &mapper,
            recording,
            &artists,
            &current,
            |_, hash| hash == verified_hash,
        )
        .unwrap();
        assert_eq!(all.len(), 2);
        assert!(all.iter().any(|item| item.track_path == matching));
        assert!(all.iter().any(|item| item.track_path == matching_second));
        assert!(
            find_existing_compilation_artwork_with(
                &connection,
                &mapper,
                recording,
                &artists,
                &current,
                |_, _| false,
            )
            .unwrap()
            .is_none()
        );
    }

    #[test]
    fn compilation_reuse_rejects_live_remix_and_parenthesized_variants() {
        assert!(compilation_reuse_title_allowed(
            "All I Want for Christmas Is You"
        ));
        assert!(!compilation_reuse_title_allowed(
            "All I Want for Christmas Is You (Live)"
        ));
        assert!(!compilation_reuse_title_allowed("Song - Live"));
        assert!(!compilation_reuse_title_allowed("Song Remix"));
        assert!(compilation_reuse_title_allowed("Olive Tree"));
        let artist_a = "11111111-1111-4111-8111-111111111111";
        let artist_b = "22222222-2222-4222-8222-222222222222";
        let artist_set = HashSet::from([artist_a.to_string()]);
        assert!(artist_ids_overlap(
            &artist_set,
            &format!("{artist_a}, {artist_b}")
        ));
        assert!(!artist_ids_overlap(&artist_set, artist_b));
    }

    #[test]
    fn compilation_finds_matching_artist_album_cover_without_prior_comp_write() {
        fn frame(id: &str, text: &str) -> Vec<u8> {
            let mut payload = vec![3];
            payload.extend_from_slice(text.as_bytes());
            let size = payload.len() as u32;
            let mut bytes = id.as_bytes().to_vec();
            bytes.extend_from_slice(&[
                ((size >> 21) & 0x7f) as u8,
                ((size >> 14) & 0x7f) as u8,
                ((size >> 7) & 0x7f) as u8,
                (size & 0x7f) as u8,
                0,
                0,
            ]);
            bytes.extend_from_slice(&payload);
            bytes
        }
        let root = tempfile::tempdir().unwrap();
        let library = root.path().join("music");
        let artist_album = library.join("Artist").join("Studio Album");
        let comp_album = library.join("Various Artists").join("Compilation");
        fs::create_dir_all(&artist_album).unwrap();
        fs::create_dir_all(&comp_album).unwrap();
        let cover = artist_album.join("cover.jpg");
        image::RgbImage::from_pixel(64, 64, image::Rgb([30, 120, 180]))
            .save_with_format(&cover, image::ImageFormat::Jpeg)
            .unwrap();
        let recording = "11111111-1111-4111-8111-111111111111";
        let artist = "22222222-2222-4222-8222-222222222222";
        let release = "33333333-3333-4333-8333-333333333333";
        let track = artist_album.join("01 - Song.mp3");
        let body = [
            frame("TIT2", "Song"),
            frame("TPE1", "Artist"),
            frame("TPE2", "Artist"),
            frame("TALB", "Studio Album"),
            frame("TXXX", &format!("MUSICBRAINZ_TRACKID\0{recording}")),
            frame("TXXX", &format!("MUSICBRAINZ_ARTISTID\0{artist}")),
            frame("TXXX", &format!("MUSICBRAINZ_ALBUMID\0{release}")),
        ]
        .concat();
        let size = body.len() as u32;
        let mut bytes = b"ID3\x04\x00\x00".to_vec();
        bytes.extend_from_slice(&[
            ((size >> 21) & 0x7f) as u8,
            ((size >> 14) & 0x7f) as u8,
            ((size >> 7) & 0x7f) as u8,
            (size & 0x7f) as u8,
        ]);
        bytes.extend_from_slice(&body);
        bytes.extend_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
        fs::write(&track, &bytes).unwrap();
        let related_album = library.join("Artist").join("The Rarities");
        fs::create_dir_all(&related_album).unwrap();
        let related_cover = related_album.join("cover.jpg");
        image::RgbImage::from_pixel(64, 64, image::Rgb([180, 60, 90]))
            .save_with_format(&related_cover, image::ImageFormat::Jpeg)
            .unwrap();
        let related_track = related_album.join("02 - Song.mp3");
        let mut related_bytes = bytes.clone();
        let position = related_bytes
            .windows(recording.len())
            .position(|window| window == recording.as_bytes())
            .unwrap();
        related_bytes[position..position + recording.len()]
            .copy_from_slice(b"44444444-4444-4444-8444-444444444444");
        fs::write(&related_track, related_bytes).unwrap();

        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = root.path().join("cache").to_string_lossy().into_owned();
        let connection = open_database(&database_path(&config.scan.cache_dir), false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key,artist_name,primary_path,musicbrainz_artistid,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Artist',?,?,?, ?,?,'test')",
            params![artist_album.parent().unwrap().to_string_lossy(), artist, now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,status,cover_found,cover_path,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Studio Album',?, ?,?,'tags','processed',1,?,?,?,?,'test')",
            params![release, artist_album.to_string_lossy(), track.to_string_lossy(), cover.to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_recordingid,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version) VALUES('track','album',?,'Song','Artist',?,?,0,0,?,'test')",
            params![track.to_string_lossy(), recording, artist, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,representative_file,tag_signature,status,cover_found,cover_path,created_at,updated_at,last_seen_at,splined_version) VALUES('related','artist','The Rarities','55555555-5555-4555-8555-555555555555',?,?,'tags','processed',1,?,?,?,?,'test')",
            params![related_album.to_string_lossy(), related_track.to_string_lossy(), related_cover.to_string_lossy(), now, now, now]).unwrap();
        drop(connection);

        let artists = vec![artist.to_string()];
        let found = find_local_compilation_artwork(
            &config,
            recording,
            &artists,
            &comp_album,
            "Artist",
            "Song",
            None,
        )
        .unwrap()
        .unwrap();
        assert_eq!(found.cover_path, cover);
        let choices = find_local_compilation_artworks(
            &config,
            recording,
            &artists,
            &comp_album,
            "Artist",
            "Song",
            None,
        )
        .unwrap();
        assert_eq!(choices.len(), 2);
        assert_eq!(choices[0].cover_path, cover);
        assert!(choices[0].recording_match);
        assert_eq!(choices[1].cover_path, related_cover);
        assert!(!choices[1].recording_match);
        let connection = open_database(&database_path(&config.scan.cache_dir), false).unwrap();
        let cached_related_recording: String = connection
            .query_row(
                "SELECT musicbrainz_recordingid FROM tracks WHERE lower(path)=lower(?)",
                [related_track.to_string_lossy().as_ref()],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(
            cached_related_recording, "44444444-4444-4444-8444-444444444444",
            "a title-only COMP lookup must preserve the source track's Recording ID"
        );
        drop(connection);
        let live_exact = find_local_compilation_artworks(
            &config,
            recording,
            &artists,
            &comp_album,
            "Artist",
            "Song (Live)",
            None,
        )
        .unwrap();
        assert_eq!(live_exact.len(), 1);
        assert!(live_exact[0].recording_match);

        let connection = open_database(&database_path(&config.scan.cache_dir), false).unwrap();
        connection
            .execute(
                "UPDATE albums SET musicbrainz_albumid=NULL, cover_found=0, cover_path=NULL, cover_format=NULL, cover_width=NULL, cover_height=NULL WHERE album_key='album'",
                [],
            )
            .unwrap();
        drop(connection);
        let rediscovered = find_local_compilation_artworks(
            &config,
            recording,
            &artists,
            &comp_album,
            "Artist",
            "Song",
            Some(release),
        )
        .unwrap();
        assert_eq!(rediscovered.len(), 1);
        assert_eq!(rediscovered[0].cover_path, cover);
        assert_eq!(rediscovered[0].cover_width, 64);
        assert_eq!(rediscovered[0].cover_height, 64);
        assert_eq!(rediscovered[0].release_mbid, release);
        let connection = open_database(&database_path(&config.scan.cache_dir), false).unwrap();
        let album_authority: (Option<String>, i64, Option<String>) = connection
            .query_row(
                "SELECT musicbrainz_albumid, cover_found, cover_path FROM albums WHERE album_key='album'",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .unwrap();
        assert_eq!(album_authority, (None, 0, None));

        let untagged_album = library.join("Artist").join("Untagged");
        fs::create_dir_all(&untagged_album).unwrap();
        let untagged_cover = untagged_album.join("cover.jpg");
        fs::copy(&cover, &untagged_cover).unwrap();
        let untagged_track = untagged_album.join("01 - Song.mp3");
        let body = [frame("TIT2", "Song"), frame("TPE1", "Artist")].concat();
        let mut bytes = b"ID3\x04\x00\x00".to_vec();
        bytes.extend_from_slice(&[0, 0, 0, u8::try_from(body.len()).unwrap()]);
        bytes.extend_from_slice(&body);
        bytes.extend_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
        fs::write(&untagged_track, bytes).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,path,representative_file,tag_signature,status,cover_found,cover_path,created_at,updated_at,last_seen_at,splined_version) VALUES('untagged','artist','Untagged',?,?,'tags','processed',1,?,?,?,?,'test')",
            params![untagged_album.to_string_lossy(), untagged_track.to_string_lossy(), untagged_cover.to_string_lossy(), now, now, now],
        ).unwrap();
        drop(connection);

        let options = review_local_compilation_artworks(
            &config, "", &[], &comp_album, "Artist", "Song", &mut HashMap::new(),
        ).unwrap();
        assert_eq!(options.len(), 3);
        assert!(options.iter().any(|item| item.cover_path == untagged_cover
            && item.release_mbid.is_empty() && !item.recording_match));
        assert!(review_local_compilation_artworks(
            &config, "", &[], &comp_album, "Other Artist", "Song", &mut HashMap::new(),
        ).unwrap().is_empty());
    }

    #[test]
    fn snapshot_projects_cached_compilation_tracks_and_embedded_artwork_state() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("Compilation");
        let track = album.join("01 - Fixture.mp3");
        let legacy_track = album.join("02 - Legacy ledger only.mp3");
        fs::create_dir_all(&album).unwrap();
        File::create(&track).unwrap();
        File::create(&legacy_track).unwrap();
        let db = temp.path().join("snapshot.db");
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let root = library.to_string_lossy().into_owned();
        let album_path = album.to_string_lossy().into_owned();
        let track_path = track.to_string_lossy().into_owned();
        let legacy_track_path = legacy_track.to_string_lossy().into_owned();
        connection.execute("INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Various Artists',?,?,?,?,'test')",
            params![library.join("Various Artists").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,compilation,path,representative_file,tag_signature,track_count,status,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Compilation',0,?,?, 'tags',1,'processed',?,?,?,'test')",
            params![album_path, track_path, now, now, now]).unwrap();
        connection.execute("INSERT INTO tracks(track_key,album_key,path,title,artist_name,musicbrainz_recordingid,musicbrainz_artistid,file_size,file_mtime_ns,updated_at,splined_version) VALUES('track','album',?,'Fixture','Artist','recording','artist-mbid',0,0,?,'test')",
            params![track_path, now]).unwrap();
        connection.execute("INSERT INTO compilation_track_artwork(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) VALUES(?,'recording','artist-mbid','local','fixture','hash','embedded-replaced',?,'test')",
            params![track_path, now]).unwrap();
        connection.execute("INSERT INTO compilation_track_artwork(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) VALUES(?,'legacy-recording','artist-mbid','local','legacy','legacy-hash','embedded-replaced',?,'test')",
            params![legacy_track_path, now]).unwrap();

        let mapper = PathMapper::new(&root, &root).unwrap();
        let snapshot = load_snapshot(&connection, &db, &mapper).unwrap();
        assert_eq!(snapshot.albums.len(), 1);
        assert_eq!(snapshot.albums[0].compilation_tracks.len(), 2);
        assert_eq!(snapshot.albums[0].compilation_tracks[0].path, track_path);
        assert!(snapshot.albums[0].compilation_tracks[0].embedded_artwork_recorded);
        assert_eq!(
            snapshot.albums[0].compilation_tracks[1].path,
            legacy_track_path
        );
        assert!(snapshot.albums[0].compilation_tracks[1].embedded_artwork_recorded);
    }

    #[test]
    fn historical_windows_comp_ledger_is_backfilled_once_with_original_time() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("Compilation");
        let track = album.join("01 - Fixture.mp3");
        fs::create_dir_all(&album).unwrap();
        File::create(&track).unwrap();
        let db = temp.path().join("backfill.db");
        let mut connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let root = library.to_string_lossy().into_owned();
        let album_path = album.to_string_lossy().into_owned();
        let track_path = track.to_string_lossy().into_owned();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Various Artists',?,?,?,?,'test')",
            params![library.join("Various Artists").to_string_lossy(), now, now, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,compilation,path,representative_file,tag_signature,track_count,status,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Compilation',1,?,?,'tags',1,'processed',?,?,?,'test')",
            params![album_path, track_path, now, now, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) VALUES('track','album',?,'Fixture','Artist',0,0,?,'test')",
            params![track_path, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO compilation_track_artwork(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) VALUES(?,'recording','artist','local','fixture','abc123','embedded-replaced','2026-11-08T21:33:07Z','test')",
            params![track_path],
        ).unwrap();
        let mapper = PathMapper::new(&root, &root).unwrap();

        let queued = backfill_windows_comp_track_coordination_with(
            &mut connection,
            &mapper,
            |path, hash| path == track && hash == "abc123",
        )
        .unwrap();

        assert_eq!(queued, 1);
        let event = connection.query_row(
            "SELECT relative_track_path,artwork_sha256,source_completed_ms,completed_at FROM comp_track_write_outbox",
            [],
            |row| Ok((row.get::<_, String>(0)?, row.get::<_, String>(1)?, row.get::<_, i64>(2)?, row.get::<_, String>(3)?)),
        ).unwrap();
        assert_eq!(event.0, "various artists/compilation/01 - fixture.mp3");
        assert_eq!(event.1, "abc123");
        assert_eq!(event.2, 1_794_173_587_000);
        assert_eq!(event.3, "2026-11-08T21:33:07Z");
        assert_eq!(
            backfill_windows_comp_track_coordination_with(&mut connection, &mapper, |_, _| true,)
                .unwrap(),
            0,
            "an already queued historical write must not be duplicated",
        );
        connection
            .execute("DELETE FROM comp_track_write_outbox", [])
            .unwrap();
        assert_eq!(
            backfill_windows_comp_track_coordination_with(&mut connection, &mapper, |_, _| true,)
                .unwrap(),
            1,
            "a PostgreSQL reset must be recoverable after the prior outbox was acknowledged",
        );
        assert_eq!(
            connection
                .query_row("SELECT event_id FROM comp_track_write_outbox", [], |row| {
                    row.get::<_, String>(0)
                },)
                .unwrap(),
            connection
                .query_row("SELECT event_id FROM comp_track_write_state", [], |row| row
                    .get::<_, String>(0),)
                .unwrap(),
            "historical replay must retain one stable event identity",
        );
    }

    #[test]
    fn opposing_webgui_comp_ledger_is_never_republished_as_windows() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("Compilation");
        let track = album.join("01 - Fixture.mp3");
        fs::create_dir_all(&album).unwrap();
        File::create(&track).unwrap();
        let db = temp.path().join("opposing.db");
        let mut connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        let root = library.to_string_lossy().into_owned();
        let album_path = album.to_string_lossy().into_owned();
        let track_path = track.to_string_lossy().into_owned();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Various Artists',?,?,?,?,'test')",
            params![library.join("Various Artists").to_string_lossy(), now, now, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,compilation,path,representative_file,tag_signature,track_count,status,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Compilation',1,?,?,'tags',1,'processed',?,?,?,'test')",
            params![album_path, track_path, now, now, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) VALUES('track','album',?,'Fixture','Artist',0,0,?,'test')",
            params![track_path, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO compilation_track_artwork(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) VALUES(?,'recording','artist','coordination-webgui','comp-track-write-coordination','abc123','embedded-existing','2026-11-08T21:33:07Z','test')",
            params![track_path],
        ).unwrap();
        let mapper = PathMapper::new(&root, &root).unwrap();

        assert_eq!(
            backfill_windows_comp_track_coordination_with(&mut connection, &mapper, |_, _| true,)
                .unwrap(),
            0,
        );
        assert_eq!(
            connection
                .query_row("SELECT count(*) FROM comp_track_write_outbox", [], |row| {
                    row.get::<_, i64>(0)
                },)
                .unwrap(),
            0,
        );
    }

    #[test]
    fn save_existing_comp_artwork_records_completion_without_publishing_a_write() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().join("music");
        let album = root.join("Compilation");
        let track = album.join("Track.mp3");
        fs::create_dir_all(&album).unwrap();
        fs::write(&track, b"original audio").unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Read;
        config.scan.cache_dir = temp.path().to_string_lossy().into_owned();
        config.library.music_library = root.to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let mapper = PathMapper::new(&config.library.music_library, &config.library.music_library).unwrap();
        let album_path = mapper.to_canonical(&album.to_string_lossy()).unwrap();
        let track_path = mapper.to_canonical(&track.to_string_lossy()).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('artist','Various Artists',?1,?2,?2,?2,'test')",
            params![root.to_string_lossy(), now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,compilation,path,representative_file,tag_signature,track_count,status,created_at,updated_at,last_seen_at,splined_version) \
             VALUES('album','artist','Compilation',1,?1,?2,'tags',2,'incomplete',?3,?3,?3,'test')",
            params![album_path, track_path, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('track','album',?1,'Fixture','Artist',0,0,?2,'test')",
            params![track_path, now],
        ).unwrap();
        drop(connection);
        let recording = "11111111-1111-4111-8111-111111111111";
        let artist = "22222222-2222-4222-8222-222222222222";
        let record = |key| record_existing_compilation_artwork(
            &config, key, &album, &track, Some((recording, artist)), b"verified front cover",
        );
        assert!(verified_comp_recording_artists(&config, recording).unwrap().is_empty());
        assert!(record("different-album").is_err());
        let digest = record("album").unwrap();
        assert_eq!(verified_comp_recording_artists(&config, recording).unwrap(),
            HashSet::from([vec![artist.to_string()]]));
        assert!(record("album").is_err());
        assert!(saved_existing_comp_artwork_matches(&config, &track, &digest).unwrap());
        assert_eq!(fs::read(&track).unwrap(), b"original audio");
        assert_eq!(backfill_windows_comp_track_coordination(&config).unwrap(), 0);
        let connection = open_database(&db, false).unwrap();
        let progress: (i64, i64) = connection.query_row(
            "SELECT total_tracks,completed_tracks FROM compilation_album_progress", [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        ).unwrap();
        assert_eq!(progress, (2, 1));
        assert_eq!(connection.query_row("SELECT COUNT(*) FROM comp_track_write_outbox", [],
            |row| row.get::<_, i64>(0)).unwrap(), 0);
        let manual = album.join("Manual.mp3");
        let manual_path = mapper.to_canonical(&manual.to_string_lossy()).unwrap();
        connection.execute(
            "INSERT INTO tracks(track_key,album_key,path,title,artist_name,file_size,file_mtime_ns,updated_at,splined_version) \
             VALUES('manual','album',?1,'Manual','Artist',0,0,?2,'test')",
            params![manual_path, now],
        ).unwrap();
        let accepted = record_existing_compilation_artwork(&config, "album", &album, &manual,
            None, b"operator-approved cover").unwrap();
        assert!(saved_existing_comp_artwork_matches(&config, &manual, &accepted).unwrap());
        let saved: (String, String, String) = connection.query_row(
            "SELECT source_kind,recording_mbid,artist_mbid FROM compilation_track_artwork WHERE track_path=?1",
            [manual_path], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        ).unwrap();
        assert_eq!(saved, ("operator-accepted-existing-artwork".into(), String::new(), String::new()));
    }

    #[test]
    fn targeted_compilation_review_preserves_album_wide_progress() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().join("music");
        let album = root.join("Various Artists").join("Compilation");
        fs::create_dir_all(&album).unwrap();
        let connection = open_database(&temp.path().join("progress.db"), false).unwrap();
        let root_text = root.to_string_lossy().into_owned();
        let mapper = PathMapper::new(&root_text, &root_text).unwrap();
        let album_path = mapper.to_canonical(&album.to_string_lossy()).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Various Artists',?,?,?,?,'test')",
            params![root_text, now, now, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,compilation,path,representative_file,tag_signature,track_count,status,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Compilation',1,?,?,'tags',100,'incomplete',?,?,?,'test')",
            params![album_path, album_path, now, now, now],
        ).unwrap();
        for index in 0..100 {
            let track = album.join(format!("{index:03}.mp3"));
            let track_path = mapper.to_canonical(&track.to_string_lossy()).unwrap();
            connection.execute(
                "INSERT INTO compilation_track_artwork(track_path,recording_mbid,artist_mbid,source_kind,source_locator,artwork_sha256,outcome,applied_at,splined_version) VALUES(?,'recording','artist','local','fixture','hash','embedded-replaced',?,'test')",
                params![track_path, now],
            ).unwrap();
        }
        let snapshot =
            load_snapshot(&connection, &temp.path().join("progress.db"), &mapper).unwrap();
        assert_eq!(snapshot.albums[0].status, "processed");
        assert_eq!(snapshot.albums[0].compilation_completed_tracks, 100);
        record_compilation_progress_with_connection(&connection, &mapper, &album, 1, 0).unwrap();
        let progress: (i64, i64, String) = connection.query_row(
            "SELECT total_tracks,completed_tracks,status FROM compilation_album_progress WHERE album_path=?",
            [album_path.as_str()],
            |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
        ).unwrap();
        assert_eq!(progress, (100, 100, "complete".into()));
        let status: String = connection
            .query_row(
                "SELECT status FROM albums WHERE album_key='album'",
                [],
                |row| row.get(0),
            )
            .unwrap();
        assert_eq!(status, "processed");

        let missing = mapper
            .to_canonical(&album.join("099.mp3").to_string_lossy())
            .unwrap();
        connection
            .execute(
                "DELETE FROM compilation_track_artwork WHERE track_path=?",
                [missing],
            )
            .unwrap();
        record_compilation_progress_with_connection(&connection, &mapper, &album, 1, 0).unwrap();
        let progress: (i64, i64) = connection.query_row(
            "SELECT total_tracks,completed_tracks FROM compilation_album_progress WHERE album_path=?",
            [album_path.as_str()],
            |row| Ok((row.get(0)?, row.get(1)?)),
        ).unwrap();
        assert_eq!(progress, (100, 99));
    }

    #[test]
    fn artist_overview_uses_tagged_name_when_folder_cannot_contain_a_slash() {
        let temp = tempfile::tempdir().unwrap();
        let root = temp.path().join("music");
        let album = root.join("AC-DC").join("Back in Black");
        fs::create_dir_all(&album).unwrap();
        let database = temp.path().join("artists.db");
        let connection = open_database(&database, false).unwrap();
        let root_text = root.to_string_lossy().into_owned();
        let mapper = PathMapper::new(&root_text, &root_text).unwrap();
        let album_path = mapper.to_canonical(&album.to_string_lossy()).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute(
            "INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('acdc','AC/DC',?,?,?,?,'test')",
            params![root_text, now, now, now],
        ).unwrap();
        connection.execute(
            "INSERT INTO albums(album_key,artist_key,album_name,path,representative_file,tag_signature,track_count,status,created_at,updated_at,last_seen_at,splined_version) VALUES('back','acdc','Back in Black',?,?,'tags',1,'new',?,?,?,'test')",
            params![album_path, album_path, now, now, now],
        ).unwrap();
        let snapshot = load_snapshot(&connection, &database, &mapper).unwrap();
        assert_eq!(snapshot.albums[0].artist, "AC/DC");
        assert_eq!(snapshot.albums[0].tagged_artist, "AC/DC");
        assert!(snapshot.albums[0].path.contains("AC-DC"));
    }

    #[test]
    fn fallback_track_hydration_is_read_only_and_preserves_completion() {
        let temp = tempfile::tempdir().unwrap();
        let album = temp.path().join("Album");
        fs::create_dir_all(&album).unwrap();
        let first = album.join("01 - Finished.mp3");
        let second = album.join("02 - Pending.flac");
        File::create(&first).unwrap();
        File::create(&second).unwrap();
        File::create(album.join("cover.jpg")).unwrap();
        let cached = vec![MediaTrackSnapshot {
            path: first.to_string_lossy().into_owned(),
            title: "Cached title".to_string(),
            artist: String::new(),
            embedded_artwork_recorded: true,
        }];

        let tracks = fallback_tracks_from_folder(&album, &cached).unwrap();

        assert_eq!(tracks.len(), 2);
        assert!(tracks[0].embedded_artwork_recorded);
        assert!(!tracks[1].embedded_artwork_recorded);
        assert!(
            tracks
                .iter()
                .all(|track| !track.path.ends_with("cover.jpg"))
        );
    }

    #[test]
    fn fallback_inventory_ignores_cover_files_and_stays_unprocessed() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        File::create(album.join("cover.jpg")).unwrap();
        File::create(album.join("front.png")).unwrap();
        let mut config = Config::default();
        config.output.file_name = "front".to_string();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();

        let snapshot = media_snapshot(&config, false).unwrap();
        assert_eq!(snapshot.albums.len(), 1);
        assert!(!snapshot.albums[0].has_local_artwork);
        assert_eq!(snapshot.albums[0].status, "unprocessed");
        assert_eq!(snapshot.albums[0].track_count, 1);
        assert!(snapshot.albums[0].cover_name.is_empty());
        assert_eq!(snapshot.albums[0].cover_files, 0);
        assert_eq!(snapshot.albums[0].root_files, 0);

        let db = database_path(&config.scan.cache_dir);
        let connection = Connection::open(&db).unwrap();
        connection
            .execute(
                "UPDATE albums SET status='processed', processed_at=NULL, selected_source=NULL",
                [],
            )
            .unwrap();
        drop(connection);

        // Snapshot projection protects the GUI even before a writable open.
        let snapshot = media_snapshot(&config, false).unwrap();
        assert_eq!(snapshot.albums[0].status, "unprocessed");

        // The stored index also excludes fallback cover files.
        let repaired = open_database(&db, false).unwrap();
        let values: (String, i64) = repaired
            .query_row("SELECT status, cover_found FROM albums", [], |row| {
                Ok((row.get(0)?, row.get(1)?))
            })
            .unwrap();
        assert_eq!(values, ("unprocessed".to_string(), 0));
    }

    #[test]
    fn recorded_processed_authority_survives_database_reopen() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key, artist_name, primary_path, created_at, updated_at, last_seen_at, splined_version) VALUES('tag:artist','Artist','/music/Artist',?,?,?,'test')", params![now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,status,cover_found,processed_at,selected_source,created_at,updated_at,last_seen_at,splined_version) VALUES('tag:album','tag:artist','Album','/music/Artist/Album','tags','processed',1,?,'itunes',?,?,?,'test')", params![now, now, now, now]).unwrap();
        drop(connection);

        let reopened = open_database(&db, false).unwrap();
        let status: String = reopened
            .query_row("SELECT status FROM albums", [], |row| row.get(0))
            .unwrap();
        assert_eq!(status, "processed");
    }

    #[test]
    fn incompatible_shared_database_is_not_rebuilt() {
        let temp = tempfile::tempdir().unwrap();
        let db = database_path(temp.path());
        let connection = Connection::open(&db).unwrap();
        connection.pragma_update(None, "user_version", 1).unwrap();
        drop(connection);

        assert!(
            open_database(&db, true)
                .unwrap_err()
                .contains("incompatible")
        );
        let connection = Connection::open(&db).unwrap();
        let version: i64 = connection
            .pragma_query_value(None, "user_version", |row| row.get(0))
            .unwrap();
        assert_eq!(version, 1);
    }

    #[test]
    fn unchanged_representative_identity_is_detectable_without_other_tag_reads() {
        let temp = tempfile::tempdir().unwrap();
        let album = temp.path().join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        let track = album.join("01.mp3");
        File::create(&track).unwrap();
        let metadata = fs::metadata(&track).unwrap();
        let prior = ExistingAlbum {
            album_key: "tag:a".into(),
            artist_key: "tag:artist".into(),
            artist_name: "Artist".into(),
            artist_sort: "Artist".into(),
            album_name: "Album".into(),
            album_sort: "Album".into(),
            album_mbid: String::new(),
            release_group_mbid: String::new(),
            artist_mbid: String::new(),
            release_year: String::new(),
            compilation: false,
            path: album.to_string_lossy().into_owned(),
            representative_file: track.to_string_lossy().into_owned(),
            representative_size: metadata.len() as i64,
            representative_mtime_ns: modified_ns(&metadata),
            tag_signature: "saved".into(),
            track_count: 1,
            inventory_fingerprint: String::new(),
            status: "unprocessed".into(),
            processed_at: None,
            bypassed: false,
            timeout_until: None,
            selected_source: None,
            created_at: "now".into(),
        };
        assert!(representative_unchanged(
            &prior,
            &track.to_string_lossy(),
            metadata.len() as i64,
            modified_ns(&metadata),
        ));
    }

    #[test]
    fn logical_identity_uses_python_compatible_nfkc_casefolding() {
        assert_eq!(normalize("Straße  Records"), "strasse records");
        assert_eq!(normalize("ＡＲＴＩＳＴ"), "artist");
        assert_eq!(artist_key("", ""), "tag:unknown artist");
    }

    #[test]
    fn runtime_outcome_uses_authoritative_material_and_targeted_artist_update() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.scan.scan_mode_timeout = crate::config::ScanTimeout(0.0);
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key, artist_name, primary_path, created_at, updated_at, last_seen_at, splined_version) VALUES('tag:artist','Artist',?,?,?,?,'test')", params![library.join("Artist").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,tag_signature,created_at,updated_at,last_seen_at,splined_version) VALUES('tag:album','tag:artist','Album','identified-release',?,'tags',?,?,?,'test')", params![album.to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO artists(artist_key, artist_name, primary_path, status, created_at, updated_at, last_seen_at, splined_version) VALUES('tag:other','Other',?,'complete',?,?,?,'test')", params![library.join("Other").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,status,created_at,updated_at,last_seen_at,splined_version) VALUES('tag:other-album','tag:other','Other Album',?,'tags','unprocessed',?,?,?,'test')", params![library.join("Other").join("Other Album").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')", params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now]).unwrap();
        drop(connection);

        let cover = album.join("cover.jpg");
        assert!(!cover.exists());
        let timing = record_album_outcome_from_runtime(
            &config,
            &album,
            None,
            None,
            "installed",
            Some("itunes"),
            Some(&RuntimeArtworkMaterial {
                path: cover,
                format: "JPEG".to_string(),
                width: 1800,
                height: 1800,
            }),
        )
        .unwrap();
        let connection = Connection::open(db).unwrap();
        let values: (String, i64, String, i64, i64) = connection
            .query_row(
                "SELECT status, bypassed, selected_source, cover_found, cover_width FROM albums WHERE album_key='tag:album'",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
            )
            .unwrap();
        assert_eq!(
            values,
            ("processed".to_string(), 0, "itunes".to_string(), 1, 1800)
        );
        assert_eq!(
            connection
                .query_row(
                    "SELECT status FROM artists WHERE artist_key='tag:other'",
                    [],
                    |row| row.get::<_, String>(0),
                )
                .unwrap(),
            "complete"
        );
        assert!(timing.total_ms >= timing.commit_ms);
    }

    #[test]
    fn fallback_runtime_outcome_never_records_folder_cover_material() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Fallback Album");
        fs::create_dir_all(&album).unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.scan.scan_mode_timeout = crate::config::ScanTimeout(0.0);
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('artist','Artist',?,?,?,?,'test')", params![library.join("Artist").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,created_at,updated_at,last_seen_at,splined_version) VALUES('album','artist','Fallback Album',?,'tags',?,?,?,'test')", params![album.to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')", params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now]).unwrap();
        drop(connection);

        record_album_outcome_from_runtime(
            &config,
            &album,
            None,
            Some("album"),
            "installed",
            Some("itunes"),
            Some(&RuntimeArtworkMaterial {
                path: album.join("cover.jpg"),
                format: "JPEG".to_string(),
                width: 1800,
                height: 1800,
            }),
        )
        .unwrap();

        let connection = Connection::open(db).unwrap();
        let values: (i64, Option<String>, i64, i64) = connection
            .query_row(
                "SELECT cover_found, cover_path, cover_files, root_files FROM albums WHERE album_key='album'",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?)),
            )
            .unwrap();
        assert_eq!(values, (0, None, 0, 0));
    }

    #[test]
    fn explicit_bypass_removal_resets_only_bypass_authority() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Artist").join("Album");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        File::create(album.join("cover.jpg")).unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Read;
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key, artist_name, primary_path, status, bypassed_count, created_at, updated_at, last_seen_at, splined_version) VALUES('tag:artist','Artist',?,'contains-bypass',1,?,?,?,'test')", params![library.join("Artist").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,status,cover_found,cover_path,bypassed,processed_at,selected_source,created_at,updated_at,last_seen_at,splined_version) VALUES('tag:album','tag:artist','Album',?,'tags','bypassed',1,?,1,?,'local',?,?,?,'test')", params![album.to_string_lossy(), album.join("cover.jpg").to_string_lossy(), now, now, now, now]).unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')", params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now]).unwrap();
        drop(connection);

        assert!(clear_album_bypass_from_runtime(&config, &album, None, Some("tag:album")).unwrap());
        let connection = Connection::open(db).unwrap();
        let values: (String, i64, Option<String>, Option<String>, i64, String) = connection
            .query_row(
                "SELECT status, bypassed, processed_at, timeout_until, cover_found, selected_source FROM albums WHERE album_key='tag:album'",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?, row.get(5)?)),
            )
            .unwrap();
        assert_eq!(
            values,
            (
                "unprocessed".to_string(),
                0,
                None,
                None,
                1,
                "local".to_string()
            )
        );
        assert_eq!(
            connection
                .query_row(
                    "SELECT status FROM artists WHERE artist_key='tag:artist'",
                    [],
                    |row| row.get::<_, String>(0)
                )
                .unwrap(),
            "unprocessed"
        );
        assert_eq!(
            connection
                .query_row(
                    "SELECT count(*) FROM cache_history WHERE action='bypass-removed'",
                    [],
                    |row| row.get::<_, i64>(0)
                )
                .unwrap(),
            1
        );
        assert!(
            !clear_album_bypass_from_runtime(&config, &album, None, Some("tag:album")).unwrap()
        );
    }

    #[test]
    fn runtime_outcome_separates_physical_and_indexed_unicode_paths() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let physical = library.join("Cheech & Chong").join("Big BambÃº");
        let indexed = library.join("Cheech & Chong").join("Big Bambú");
        fs::create_dir_all(&physical).unwrap();
        let mut config = Config::default();
        config.mode = crate::config::Mode::Write;
        config.scan.scan_mode_timeout = crate::config::ScanTimeout(0.0);
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key, artist_name, primary_path, created_at, updated_at, last_seen_at, splined_version) VALUES('tag:cheech','Cheech & Chong',?,?,?,?,'test')", params![library.join("Cheech & Chong").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,tag_signature,created_at,updated_at,last_seen_at,splined_version) VALUES('tag:bambu','tag:cheech','Big Bambú','identified-release',?,'tags',?,?,?,'test')", params![indexed.to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')", params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now]).unwrap();
        drop(connection);

        let physical_cover = physical.join("cover.jpg");
        record_album_outcome_from_runtime(
            &config,
            &physical,
            Some(&indexed),
            Some("tag:bambu"),
            "installed",
            Some("amazon"),
            Some(&RuntimeArtworkMaterial {
                path: physical_cover,
                format: "JPEG".to_string(),
                width: 1600,
                height: 1600,
            }),
        )
        .unwrap();

        let connection = Connection::open(db).unwrap();
        let values: (String, String, String) = connection
            .query_row(
                "SELECT status, selected_source, cover_path FROM albums WHERE album_key='tag:bambu'",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)),
            )
            .unwrap();
        assert_eq!(values.0, "processed");
        assert_eq!(values.1, "amazon");
        assert_eq!(
            values.2,
            indexed.join("cover.jpg").to_string_lossy().into_owned()
        );
    }

    #[test]
    fn opposing_artwork_persistence_updates_only_target_artwork_fields() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("ABBA").join("Gold");
        let other = library.join("ACDC").join("Back in Black");
        fs::create_dir_all(&album).unwrap();
        fs::create_dir_all(&other).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        File::create(other.join("01.mp3")).unwrap();
        let stale = album.join("cover.jpg");
        image::RgbImage::from_pixel(24, 24, image::Rgb([20, 40, 60]))
            .save_with_format(&stale, image::ImageFormat::Jpeg)
            .unwrap();
        let current = album.join("cover.png");
        image::RgbImage::from_pixel(32, 28, image::Rgb([80, 40, 20]))
            .save_with_format(&current, image::ImageFormat::Png)
            .unwrap();
        let other_cover = other.join("cover.jpg");
        image::RgbImage::from_pixel(16, 16, image::Rgb([10, 20, 30]))
            .save_with_format(&other_cover, image::ImageFormat::Jpeg)
            .unwrap();

        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('abba','ABBA',?,?,?,?,'test')", params![library.join("ABBA").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('acdc','AC/DC',?,?,?,?,'test')", params![library.join("ACDC").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,tag_signature,status,cover_found,cover_path,cover_name,cover_format,cover_width,cover_height,bypassed,processed_at,timeout_until,selected_source,created_at,updated_at,last_seen_at,splined_version) VALUES('gold','abba','Gold','gold-release',?,'tags','bypassed',1,?,'cover.jpg','JPEG',24,24,1,'2026-11-01T00:00:00Z','2026-12-01T00:00:00Z','amazon',?,?,?,'test')", params![album.to_string_lossy(), stale.to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,musicbrainz_albumid,path,tag_signature,status,cover_found,cover_path,cover_name,cover_format,cover_width,cover_height,created_at,updated_at,last_seen_at,splined_version) VALUES('back','acdc','Back in Black','back-release',?,'tags','processed',1,?,'cover.jpg','JPEG',16,16,?,?,?,'test')", params![other.to_string_lossy(), other_cover.to_string_lossy(), now, now, now]).unwrap();
        connection
            .execute(
                "UPDATE albums SET representative_file=? WHERE album_key='gold'",
                [album.join("01.mp3").to_string_lossy()],
            )
            .unwrap();
        connection
            .execute(
                "UPDATE albums SET representative_file=? WHERE album_key='back'",
                [other.join("01.mp3").to_string_lossy()],
            )
            .unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')", params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now]).unwrap();
        drop(connection);

        assert!(
            persist_opposing_album_artwork(
                &config,
                "gold",
                &album,
                Some(&RuntimeArtworkMaterial {
                    path: current.clone(),
                    format: "PNG".to_string(),
                    width: 32,
                    height: 28,
                }),
            )
            .unwrap()
        );

        let connection = Connection::open(&db).unwrap();
        let target: (String, i64, String, String, String, String, i64, String, String, i64, i64) =
            connection
                .query_row(
                    "SELECT status,bypassed,processed_at,timeout_until,selected_source,cover_path,cover_found,cover_name,cover_format,cover_width,cover_height FROM albums WHERE album_key='gold'",
                    [],
                    |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?, row.get(5)?, row.get(6)?, row.get(7)?, row.get(8)?, row.get(9)?, row.get(10)?)),
                )
                .unwrap();
        assert_eq!(target.0, "bypassed");
        assert_eq!(target.1, 1);
        assert_eq!(target.2, "2026-11-01T00:00:00Z");
        assert_eq!(target.3, "2026-12-01T00:00:00Z");
        assert_eq!(target.4, "amazon");
        assert_eq!(target.5, current.to_string_lossy());
        assert_eq!(target.6, 1);
        assert_eq!(target.7, "cover.png");
        assert_eq!(target.8, "PNG");
        assert_eq!((target.9, target.10), (32, 28));
        assert_eq!(
            connection
                .query_row(
                    "SELECT cover_path FROM albums WHERE album_key='back'",
                    [],
                    |row| row.get::<_, String>(0)
                )
                .unwrap(),
            other_cover.to_string_lossy()
        );
        drop(connection);

        let restarted = media_snapshot(&config, false).unwrap();
        let restarted_gold = restarted
            .albums
            .iter()
            .find(|item| item.album_key == "gold")
            .unwrap();
        assert_eq!(restarted_gold.cover_path, current.to_string_lossy());
        assert_eq!(restarted_gold.status, "bypassed");

        fs::remove_file(&current).unwrap();
        fs::remove_file(&stale).unwrap();
        fs::write(album.join("cover.png"), b"corrupt artwork").unwrap();
        assert!(persist_opposing_album_artwork(&config, "gold", &album, None).unwrap());
        let connection = Connection::open(&db).unwrap();
        let missing: (i64, Option<String>, String, i64, String) = connection
            .query_row(
                "SELECT cover_found,cover_path,status,bypassed,selected_source FROM albums WHERE album_key='gold'",
                [],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
            )
            .unwrap();
        assert_eq!(
            missing,
            (0, None, "bypassed".to_string(), 1, "amazon".to_string())
        );
    }

    #[test]
    fn opposing_artwork_persistence_ignores_comp_album_authority() {
        let temp = tempfile::tempdir().unwrap();
        let library = temp.path().join("music");
        let album = library.join("Various Artists").join("COMP");
        fs::create_dir_all(&album).unwrap();
        File::create(album.join("01.mp3")).unwrap();
        let cover = album.join("cover.jpg");
        image::RgbImage::from_pixel(16, 16, image::Rgb([10, 20, 30]))
            .save_with_format(&cover, image::ImageFormat::Jpeg)
            .unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.cache_dir = temp.path().join("cache").to_string_lossy().into_owned();
        let db = database_path(&config.scan.cache_dir);
        let connection = open_database(&db, false).unwrap();
        let now = sqlite_now(&connection).unwrap();
        connection.execute("INSERT INTO artists(artist_key,artist_name,primary_path,created_at,updated_at,last_seen_at,splined_version) VALUES('va','Various Artists',?,?,?,?,'test')", params![library.join("Various Artists").to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO albums(album_key,artist_key,album_name,path,tag_signature,status,cover_found,created_at,updated_at,last_seen_at,splined_version) VALUES('comp','va','COMP',?,'tags','processed',0,?,?,?,'test')", params![album.to_string_lossy(), now, now, now]).unwrap();
        connection.execute("INSERT INTO picker_inventory(inventory_key,signature_json,folders_json,generated_at,splined_version) VALUES(?,?, '{}',?,'test')", params![INVENTORY_KEY, expected_signature(&config, &config.library.music_library).to_string(), now]).unwrap();
        drop(connection);

        assert!(
            !persist_opposing_album_artwork(
                &config,
                "comp",
                &album,
                Some(&RuntimeArtworkMaterial {
                    path: cover,
                    format: "JPEG".to_string(),
                    width: 16,
                    height: 16,
                }),
            )
            .unwrap()
        );
        let connection = Connection::open(db).unwrap();
        assert_eq!(
            connection
                .query_row(
                    "SELECT cover_found FROM albums WHERE album_key='comp'",
                    [],
                    |row| row.get::<_, i64>(0)
                )
                .unwrap(),
            0
        );
    }
}
