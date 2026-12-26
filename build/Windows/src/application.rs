//! Rust-owned application state for the Windows Slint presentation layer.
//!
//! Widgets render projections of this module and send actions back to it. The
//! selection set, scan queue, review state, and editing values never live only
//! in Slint controls.

use crate::config::{Config, Mode, configured_samples_dir, resolve_sources};
use crate::inspect::inspect_image;
use crate::media_database::{
    ArtistCatalogInventory, ArtistOwnerLabel, IndexedArtistAppearances, MediaAlbumSnapshot,
    MediaSnapshot, MediaTrackSnapshot, PositionedArtistTracks, UnknownArtistBiography,
    artist_display_sort_key, artist_key, artist_projection_identity, artist_search_matches,
    catalog_ordered_mbids, indexed_artist_catalog_projection, load_album_category_overrides,
};
use crate::range::Range;
use crate::settings::{
    AdjustmentPreset, AlbumFrameThemeStyle, ArtistLookupOverride, BannerThemeStyle,
    CompReportSwaps, default_adjustment_presets, default_album_frame_theme_styles,
    default_banner_theme_styles,
};
use crate::source_policy::default_artist_art_search;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::Arc;

#[derive(Debug)]
struct ArtistPresentationLookups {
    aliases: HashMap<String, String>,
    labels: HashMap<String, HashSet<String>>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LibraryView {
    Artists,
    Albums,
    Folders,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ArtistAlbumView {
    #[default]
    Collapsed,
    Expanded,
    Nonempty,
}

impl ArtistAlbumView {
    pub fn action(self) -> &'static str {
        match self {
            Self::Collapsed => "Albums",
            Self::Expanded => "Hide 0 Albums",
            Self::Nonempty => "Show All",
        }
    }

    pub fn next(self) -> Self {
        match self {
            Self::Collapsed => Self::Expanded,
            Self::Expanded => Self::Nonempty,
            Self::Nonempty => Self::Collapsed,
        }
    }
}


#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AlbumLibraryGroup {
    Artist,
    VariousArtists,
    Soundtracks,
    MiscCurated,
    MiscUndefined,
    Fallback,
}

impl AlbumLibraryGroup {
    fn from_category_key(value: &str) -> Option<Self> {
        match value.trim().to_ascii_lowercase().as_str() {
            "artist" => Some(Self::Artist),
            "various-artists" => Some(Self::VariousArtists),
            "soundtracks" => Some(Self::Soundtracks),
            "fallback" => Some(Self::Fallback),
            "misc-curated" => Some(Self::MiscCurated),
            "misc-undefined" => Some(Self::MiscUndefined),
            _ => None,
        }
    }

    pub(crate) fn is_fallback(self) -> bool {
        matches!(self, Self::Fallback | Self::MiscCurated)
    }

    pub fn category_key(self) -> &'static str {
        match self {
            Self::Artist => "artist",
            Self::VariousArtists => "various-artists",
            Self::Soundtracks => "soundtracks",
            Self::Fallback => "fallback",
            Self::MiscCurated => "misc-curated",
            Self::MiscUndefined => "misc-undefined",
        }
    }

    fn category_label(self) -> &'static str {
        match self {
            Self::Artist => "Artist",
            Self::VariousArtists => "Various Artists",
            Self::Soundtracks => "Soundtracks",
            Self::Fallback => "Curated Compilations",
            Self::MiscCurated => "Miscellaneous Curated",
            Self::MiscUndefined => "Miscellaneous Undefined",
        }
    }
}

impl LibraryView {
    pub fn label(self) -> &'static str {
        match self {
            Self::Artists => "Artists",
            Self::Albums => "V/A OST",
            Self::Folders => "Folders",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum StatusFilter {
    All,
    Unprocessed,
    Incomplete,
    Processed,
    Bypassed,
    PartialTimeout,
    ArtistComplete,
}

impl StatusFilter {
    pub fn label(self) -> &'static str {
        match self {
            Self::All => "All",
            Self::Unprocessed => "Unprocessed",
            Self::Incomplete => "Incomplete",
            Self::Processed => "Processed",
            Self::Bypassed => "Bypassed",
            Self::PartialTimeout => "Embedding Review",
            Self::ArtistComplete => "Albums Complete",
        }
    }
}

fn all_status_filters() -> BTreeSet<StatusFilter> {
    [
        StatusFilter::Unprocessed,
        StatusFilter::Incomplete,
        StatusFilter::Processed,
        StatusFilter::Bypassed,
        StatusFilter::PartialTimeout,
        StatusFilter::ArtistComplete,
    ]
    .into_iter()
    .collect()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScanScope {
    All,
    Selected,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LaunchMode {
    Read,
    LiveWrite,
}

impl LaunchMode {
    pub fn config_mode(self) -> Mode {
        match self {
            Self::Read => Mode::Read,
            Self::LiveWrite => Mode::Write,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum AlbumState {
    New,
    Incomplete,
    Processed,
    TimeoutActive,
    Bypassed,
}

impl AlbumState {
    pub fn from_database(value: &str) -> Self {
        match value.trim().to_ascii_lowercase().as_str() {
            "incomplete" => Self::Incomplete,
            "processed" => Self::Processed,
            "timeout" => Self::TimeoutActive,
            "bypassed" => Self::Bypassed,
            _ => Self::New,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::New => "Unprocessed",
            Self::Incomplete => "Incomplete",
            Self::Processed => "Processed",
            Self::TimeoutActive => "Partial / Error",
            Self::Bypassed => "Bypassed",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ArtistState {
    Unprocessed,
    Partial,
    Complete,
    ContainsBypass,
}

impl ArtistState {
    pub fn label(self) -> &'static str {
        match self {
            Self::Unprocessed => "Unprocessed",
            Self::Partial => "Embedding Review",
            Self::Complete => "Albums Complete",
            Self::ContainsBypass => "Bypassed",
        }
    }
}

#[derive(Debug, Clone)]
pub struct AlbumEntry {
    pub snapshot: MediaAlbumSnapshot,
    pub state: AlbumState,
    pub selected: bool,
    pub bypass_override: bool,
}

impl AlbumEntry {
    pub fn new(snapshot: MediaAlbumSnapshot) -> Self {
        let state = AlbumState::from_database(&snapshot.status);
        Self {
            snapshot,
            state,
            selected: false,
            bypass_override: false,
        }
    }

    pub fn compilation_track_artwork_pending(&self) -> bool {
        self.snapshot.compilation_track_art_eligible
            && !self
                .snapshot
                .selected_source
                .as_deref()
                .is_some_and(|value| value.eq_ignore_ascii_case("embedded-compilation"))
    }

    pub fn eligible_by_default(&self) -> bool {
        matches!(self.state, AlbumState::New | AlbumState::Incomplete)
            || (self.compilation_track_artwork_pending() && self.state != AlbumState::TimeoutActive)
    }

    pub fn queue_eligible(&self) -> bool {
        match self.state {
            AlbumState::TimeoutActive => false,
            AlbumState::Bypassed => self.selected && self.bypass_override,
            _ => self.selected || self.eligible_by_default(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LibraryRow {
    pub key: String,
    pub primary: String,
    pub secondary: String,
    pub status: String,
    pub artwork_path: String,
    pub kind: String,
    pub depth: usize,
    pub expanded: bool,
    pub selected: bool,
    pub eligible: bool,
    pub album_count: usize,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CompilationTrackRow {
    pub album_key: String,
    pub path: String,
    pub file_name: String,
    pub status: String,
    pub embedded_artwork_recorded: bool,
    pub selected: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SelectionResult {
    Changed,
    NeedsBypassOverride(String),
    BlockedByTimeout(String),
    NotFound,
}

fn release_year_number(value: &str) -> i32 {
    value
        .trim()
        .chars()
        .take(4)
        .collect::<String>()
        .parse()
        .unwrap_or_default()
}

#[derive(Debug, Clone)]
pub struct ScanTarget {
    pub album_key: String,
    pub artist: String,
    pub album: String,
    pub path: String,
    pub compilation_track_path: Option<String>,
    pub bypass_override: bool,
}

/// Dependency index for the canonical Artist statuses. Runtime evidence marks
/// one Album path or Artist identity dirty without rebuilding membership.
#[derive(Debug, Clone, Default)]
pub struct ArtistClassificationIndex {
    pub inventory_revision: Option<u64>,
    pub context: Option<(u64, u32, u64)>,
    pub albums_by_artist: HashMap<String, (String, Vec<usize>)>,
    pub artists_by_album_path: HashMap<String, Vec<String>>,
    pub dirty_artists: HashSet<String>,
    pub dirty_album_paths: HashSet<String>,
}

#[derive(Debug, Clone)]
pub struct LibraryState {
    pub schema_version: i64,
    pub database_path: String,
    pub canonical_root: String,
    pub local_root: String,
    pub albums: Vec<AlbumEntry>,
    pub view: LibraryView,
    pub status_filter: StatusFilter,
    pub status_filters: BTreeSet<StatusFilter>,
    pub text_filter: String,
    pub artist_filter: String,
    pub artist_album_view: ArtistAlbumView,
    pub album_filter: String,
    album_searches: [String; 3],
    pub show_tracks: bool,
    pub focused_artist: Option<String>,
    pub focused_album_key: Option<String>,
    /// Keep the just-finished Fallback album visible even when its new status
    /// no longer matches the active filter. Explicit filtering clears this.
    pub completed_fallback_return_key: Option<String>,
    pub selected_compilation_track_paths: BTreeSet<String>,
    /// An Artist row was chosen for a normal run. This allows the launch queue
    /// to include that artist's non-fallback appearances in other releases.
    pub artist_run_scope_active: bool,
    /// Changes only for operator selection, never for per-track completion.
    /// A running COMP batch uses this to stop even if the newly selected
    /// track also happened to be in its original queue.
    pub selection_epoch: u64,
    pub artist_inventory_revision: u64,
    catalog_evidence_revision: u64,
    /// Read-only artwork projected from Navidrome into the Windows UI. These
    /// paths always point at SPLINED's local thumbnail cache; the music
    /// library and Navidrome storage are never modified.
    pub artist_artwork_paths: HashMap<String, String>,
    saved_artist_artwork: HashSet<String>,
    pub album_artwork_paths: HashMap<String, String>,
    /// Navidrome's stable artist IDs, keyed by the normalized local artist
    /// name. These IDs authorize the explicit Artist Overview write action;
    /// SPLINED never guesses an artist endpoint from display text alone.
    pub artist_navidrome_ids: HashMap<String, String>,
    /// Canonical Artist classification published by the UI policy evaluator.
    /// Artist Complete filtering consumes this evidence instead of deriving a
    /// second aggregate from raw Album states.
    pub artist_classification_statuses: HashMap<String, String>,
    pub artist_classification_index: ArtistClassificationIndex,
    pub artist_art_presence: HashMap<String, bool>,
    /// Read-only Artist appearances derived from complete per-track credits on
    /// MBID-backed Albums. Keys are real display Artists; values are Album
    /// keys. Album ownership and the Albums/Fallback lists remain unchanged.
    pub artist_appearance_album_keys: BTreeMap<String, BTreeSet<String>>,
    /// Positionally paired local Artist MBIDs for projected/Featured Artists.
    /// This is stronger identity evidence than a conflicting Navidrome row.
    pub artist_appearance_musicbrainz_ids: HashMap<String, String>,
    artist_credit_ids: BTreeMap<String, BTreeSet<String>>,
    artist_credit_labels: BTreeMap<String, BTreeSet<String>>,
    artist_paired_label_ids: BTreeMap<String, BTreeSet<String>>,
    artist_explicit_credit_albums: BTreeMap<String, BTreeSet<String>>,
    artist_owner_keys: BTreeMap<String, String>,
    artist_owner_labels: BTreeMap<String, ArtistOwnerLabel>,
    pending_artist_inventory: Option<ArtistCatalogInventory>,
    pub navidrome_directory: Option<Arc<crate::navidrome_library::Directory>>,
    artist_positioned_tracks: PositionedArtistTracks,
    artist_separator_regex: String,
    artist_catalog_categories: BTreeMap<String, AlbumLibraryGroup>,
    /// Artist membership is catalog-generation evidence. Cache the completed
    /// projection so filtering, status counts, and Slint publication do not
    /// repeatedly rebuild thousands of track-credit associations.
    artist_lookup_cache: RefCell<Option<Arc<ArtistPresentationLookups>>>,
    artist_projection_cache: RefCell<Option<BTreeMap<String, Vec<usize>>>>,
    overview_scope_cache: RefCell<Vec<OverviewScope>>,
    cache_overview_scope: bool,
    fallback_track_identity_cache: RefCell<HashMap<String, Vec<HashSet<String>>>>,
    fallback_track_progress_cache:
        RefCell<HashMap<String, (Vec<bool>, HashMap<String, (usize, usize)>)>>,
    category_paths_configured: bool,
    various_artist_path: String,
    soundtracks_path: String,
    curated_compilations_path: String,
    category_overrides: HashMap<String, String>,
    expanded_library_category: Option<String>,
}

#[derive(Debug, Clone)]
struct OverviewScope {
    artist: String,
    inventory: u64,
    appearances: BTreeSet<String>,
    rows: Vec<(usize, bool)>,
}

pub(crate) struct CatalogProjectionSettings {
    artist_separator_regex: String,
    category_paths_configured: bool,
    various_artist_path: String,
    soundtracks_path: String,
    curated_compilations_path: String,
}

/// Contains only snapshot-derived state until installation reconciles the live library.
pub(crate) struct PreparedCatalogProjection(LibraryState);

impl CatalogProjectionSettings {
    pub(crate) fn matches(&self, library: &LibraryState) -> bool {
        self.artist_separator_regex == library.artist_separator_regex
            && self.category_paths_configured == library.category_paths_configured
            && self.various_artist_path == library.various_artist_path
            && self.soundtracks_path == library.soundtracks_path
            && self.curated_compilations_path == library.curated_compilations_path
    }

    fn prepare_snapshot(
        &self,
        snapshot: MediaSnapshot,
    ) -> Result<PreparedCatalogProjection, String> {
        let mut refreshed =
            LibraryState::from_snapshot_evidence(snapshot, &self.artist_separator_regex)?;
        refreshed.category_paths_configured = self.category_paths_configured;
        refreshed.various_artist_path.clone_from(&self.various_artist_path);
        refreshed.soundtracks_path.clone_from(&self.soundtracks_path);
        refreshed
            .curated_compilations_path
            .clone_from(&self.curated_compilations_path);
        refreshed.resolve_artist_catalog();
        Ok(PreparedCatalogProjection(refreshed))
    }

    pub(crate) fn prepare_publication(
        &self,
        snapshot: MediaSnapshot,
    ) -> Result<PreparedCatalogProjection, String> {
        // Category overrides and Artist inventory must come from the pinned read.
        // A legacy snapshot would fall back to separate database queries.
        if snapshot.artist_catalog.is_none() {
            return Err("The pinned SQLite snapshot has no Artist catalog inventory.".into());
        }
        let projection = self.prepare_snapshot(snapshot)?;
        // Populate the existing grouping and alias caches from catalog evidence alone.
        projection.0.artists();
        Ok(projection)
    }
}

/// The file-list order is shared with WebGUI. Compare digit runs numerically
/// without converting them to an integer or relying on the system locale.
pub fn compare_media_names(left: &str, right: &str) -> std::cmp::Ordering {
    use std::cmp::Ordering;

    let left = left.to_lowercase();
    let right = right.to_lowercase();
    let (mut left, mut right) = (left.as_str(), right.as_str());
    while !left.is_empty() && !right.is_empty() {
        let left_numeric = left.as_bytes()[0].is_ascii_digit();
        let right_numeric = right.as_bytes()[0].is_ascii_digit();
        let run_len = |value: &str, numeric| {
            value
                .bytes()
                .position(|byte| byte.is_ascii_digit() != numeric)
                .unwrap_or(value.len())
        };
        let (left_run, left_rest) = left.split_at(run_len(left, left_numeric));
        let (right_run, right_rest) = right.split_at(run_len(right, right_numeric));
        let order = if left_numeric && right_numeric {
            let left_digits = left_run.trim_start_matches('0');
            let right_digits = right_run.trim_start_matches('0');
            left_digits.len().cmp(&right_digits.len()).then(left_digits.cmp(right_digits))
        } else {
            left_run.encode_utf16().cmp(right_run.encode_utf16())
        };
        if order != Ordering::Equal {
            return order;
        }
        left = left_rest;
        right = right_rest;
    }
    left.is_empty().cmp(&right.is_empty()).reverse()
}

impl LibraryState {
    pub fn from_snapshot(snapshot: MediaSnapshot) -> Result<Self, String> {
        Self::from_snapshot_with_separator(snapshot, crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX)
    }

    pub fn from_snapshot_with_separator(
        snapshot: MediaSnapshot,
        artist_separator_regex: &str,
    ) -> Result<Self, String> {
        let mut state = Self::from_snapshot_evidence(snapshot, artist_separator_regex)?;
        state.resolve_artist_catalog();
        Ok(state)
    }

    fn from_snapshot_evidence(
        snapshot: MediaSnapshot,
        artist_separator_regex: &str,
    ) -> Result<Self, String> {
        if snapshot.schema_version != crate::media_database::SCHEMA_VERSION {
            return Err(format!(
                "SPLINED media database schema {} is not supported by this application.",
                snapshot.schema_version
            ));
        }
        let mut pending_artist_inventory = snapshot.artist_catalog;
        let category_overrides = pending_artist_inventory
            .as_mut()
            .map(|inventory| std::mem::take(&mut inventory.overrides))
            .unwrap_or_else(|| {
                load_album_category_overrides(&snapshot.database_path).unwrap_or_default()
            });
        let mut albums = snapshot
            .albums
            .into_iter()
            .map(AlbumEntry::new)
            .collect::<Vec<_>>();
        albums.sort_by(|left, right| {
            left.snapshot
                .artist
                .to_ascii_lowercase()
                .cmp(&right.snapshot.artist.to_ascii_lowercase())
                .then_with(|| {
                    left.snapshot
                        .title
                        .to_ascii_lowercase()
                        .cmp(&right.snapshot.title.to_ascii_lowercase())
                })
                .then_with(|| {
                    left.snapshot
                        .path
                        .to_ascii_lowercase()
                        .cmp(&right.snapshot.path.to_ascii_lowercase())
                })
        });
        // The SQLite snapshot already records the chosen local cover. Publish
        // that path immediately so a restart does not depend on Navidrome
        // returning a thumbnail before the user's own cover can be shown.
        // Folder artwork is still the album-card identity for a missing-MBID
        // COMP fallback. Track artwork remains track-scoped in COMP Report.
        let album_artwork_paths = albums
            .iter()
            .filter(|album| !album.snapshot.cover_path.trim().is_empty())
            .map(|album| {
                (
                    album.snapshot.album_key.to_ascii_lowercase(),
                    album.snapshot.cover_path.clone(),
                )
            })
            .collect();
        Ok(Self {
            schema_version: snapshot.schema_version,
            database_path: snapshot.database_path,
            canonical_root: snapshot.canonical_root,
            local_root: snapshot.local_root,
            albums,
            view: LibraryView::Artists,
            status_filter: StatusFilter::All,
            status_filters: all_status_filters(),
            text_filter: String::new(),
            artist_filter: String::new(),
            artist_album_view: ArtistAlbumView::Expanded,
            album_filter: String::new(),
            album_searches: Default::default(),
            show_tracks: false,
            focused_artist: None,
            focused_album_key: None,
            completed_fallback_return_key: None,
            selected_compilation_track_paths: BTreeSet::new(),
            artist_run_scope_active: false,
            selection_epoch: 0,
            artist_inventory_revision: 0,
            catalog_evidence_revision: 0,
            artist_artwork_paths: HashMap::new(),
            saved_artist_artwork: HashSet::new(),
            album_artwork_paths,
            artist_navidrome_ids: HashMap::new(),
            artist_classification_statuses: HashMap::new(),
            artist_classification_index: ArtistClassificationIndex::default(),
            artist_art_presence: HashMap::new(),
            artist_appearance_album_keys: BTreeMap::new(),
            artist_appearance_musicbrainz_ids: HashMap::new(),
            artist_credit_ids: BTreeMap::new(),
            artist_credit_labels: BTreeMap::new(),
            artist_paired_label_ids: BTreeMap::new(),
            artist_explicit_credit_albums: BTreeMap::new(),
            artist_owner_keys: BTreeMap::new(),
            artist_owner_labels: BTreeMap::new(),
            pending_artist_inventory,
            navidrome_directory: None,
            artist_positioned_tracks: PositionedArtistTracks::new(),
            artist_separator_regex: artist_separator_regex.to_string(),
            artist_catalog_categories: BTreeMap::new(),
            artist_lookup_cache: RefCell::new(None),
            artist_projection_cache: RefCell::new(None),
            overview_scope_cache: RefCell::new(Vec::new()),
            cache_overview_scope: false,
            fallback_track_identity_cache: RefCell::new(HashMap::new()),
            fallback_track_progress_cache: RefCell::new(HashMap::new()),
            category_paths_configured: false,
            various_artist_path: String::new(),
            soundtracks_path: String::new(),
            curated_compilations_path: String::new(),
            category_overrides,
            expanded_library_category: None,
        })
    }

    fn resolve_artist_catalog(&mut self) {
        self.classify_artist_catalog_albums();
        if let Some(directory) = self.pending_artist_inventory.as_ref().and_then(|inventory| inventory.directory.clone()) {
            self.artist_appearance_album_keys = directory.albums.clone();
            self.artist_appearance_musicbrainz_ids = directory.mbids.clone().into_iter().collect();
            self.navidrome_directory = Some(directory);
            self.pending_artist_inventory = None;
            self.invalidate_artist_projection();
            return;
        }
        let projection = self
            .pending_artist_inventory
            .take()
            .map_or_else(
                || {
                    indexed_artist_catalog_projection(
                        &self.database_path,
                        &self.artist_separator_regex,
                    )
                },
                |inventory| inventory.project(&self.artist_separator_regex),
            )
            .unwrap_or_default();
        self.artist_appearance_album_keys = projection.album_keys;
        self.artist_appearance_musicbrainz_ids = projection
            .musicbrainz_ids
            .into_iter()
            .map(|(name, mbid)| (name.trim().to_ascii_lowercase(), mbid))
            .collect();
        self.artist_credit_ids = projection.credit_ids_by_identity;
        self.artist_credit_labels = projection.credit_labels_by_identity;
        self.artist_paired_label_ids = projection.paired_label_ids;
        self.artist_explicit_credit_albums = projection.explicit_credit_albums;
        self.artist_owner_keys = projection.owner_keys;
        self.artist_owner_labels = projection.owner_labels;
        self.artist_positioned_tracks = projection.positioned_track_credits;
        self.invalidate_artist_projection();
    }

    fn classify_artist_catalog_albums(&mut self) {
        self.artist_catalog_categories = self
            .albums
            .iter()
            .map(|album| {
                (
                    album.snapshot.album_key.clone(),
                    self.resolve_catalog_album_category(album),
                )
            })
            .collect();
        self.invalidate_artist_projection();
    }

    fn invalidate_artist_projection(&self) {
        *self.artist_lookup_cache.borrow_mut() = None;
        *self.artist_projection_cache.borrow_mut() = None;
        self.overview_scope_cache.borrow_mut().clear();
        self.fallback_track_identity_cache.borrow_mut().clear();
        self.fallback_track_progress_cache.borrow_mut().clear();
    }

    pub fn catalog_album_category(&self, album: &AlbumEntry) -> AlbumLibraryGroup {
        self.artist_catalog_categories
            .get(&album.snapshot.album_key)
            .copied()
            .unwrap_or_else(|| self.resolve_catalog_album_category(album))
    }

    pub fn indexed_album_owner_key(&self, album_key: &str) -> Option<&str> {
        self.artist_owner_keys.get(album_key).map(String::as_str)
    }

    pub fn indexed_album_release_evidence(
        &self,
        album: &AlbumEntry,
    ) -> Option<crate::scan_musicbrainz::IndexedAlbumReleaseEvidence> {
        let snapshot = &album.snapshot;
        if !snapshot.album_mbid.trim().is_empty() || !matches!(self.catalog_album_category(album),
            AlbumLibraryGroup::Artist | AlbumLibraryGroup::VariousArtists | AlbumLibraryGroup::Soundtracks)
        {
            return None;
        }
        Some(crate::scan_musicbrainz::IndexedAlbumReleaseEvidence {
            directory: PathBuf::from(&snapshot.path),
            title: snapshot.title.clone(),
            owner: self.artist_owner_label(album).0.to_string(),
            track_count: usize::try_from(snapshot.track_count).ok()?,
        })
    }

    fn resolve_catalog_album_category(&self, album: &AlbumEntry) -> AlbumLibraryGroup {
        if album.snapshot.album_key.starts_with("nd:") {
            return self.album_library_group(album);
        }
        if !self.category_paths_configured
            && !self
                .category_overrides
                .contains_key(&album.snapshot.album_key.to_ascii_lowercase())
        {
            // A library-only snapshot has no configured category roots.
            AlbumLibraryGroup::Artist
        } else {
            self.album_library_group(album)
        }
    }

    pub fn empty() -> Self {
        Self {
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: Vec::new(),
            view: LibraryView::Artists,
            status_filter: StatusFilter::All,
            status_filters: all_status_filters(),
            text_filter: String::new(),
            artist_filter: String::new(),
            artist_album_view: ArtistAlbumView::Expanded,
            album_filter: String::new(),
            album_searches: Default::default(),
            show_tracks: false,
            focused_artist: None,
            focused_album_key: None,
            completed_fallback_return_key: None,
            selected_compilation_track_paths: BTreeSet::new(),
            artist_run_scope_active: false,
            selection_epoch: 0,
            artist_inventory_revision: 0,
            catalog_evidence_revision: 0,
            artist_artwork_paths: HashMap::new(),
            saved_artist_artwork: HashSet::new(),
            album_artwork_paths: HashMap::new(),
            artist_navidrome_ids: HashMap::new(),
            artist_classification_statuses: HashMap::new(),
            artist_classification_index: ArtistClassificationIndex::default(),
            artist_art_presence: HashMap::new(),
            artist_appearance_album_keys: BTreeMap::new(),
            artist_appearance_musicbrainz_ids: HashMap::new(),
            artist_credit_ids: BTreeMap::new(),
            artist_credit_labels: BTreeMap::new(),
            artist_paired_label_ids: BTreeMap::new(),
            artist_explicit_credit_albums: BTreeMap::new(),
            artist_owner_keys: BTreeMap::new(),
            artist_owner_labels: BTreeMap::new(),
            pending_artist_inventory: None,
            navidrome_directory: None,
            artist_positioned_tracks: PositionedArtistTracks::new(),
            artist_separator_regex: crate::config::DEFAULT_ARTIST_SEPARATOR_REGEX.to_string(),
            artist_catalog_categories: BTreeMap::new(),
            artist_lookup_cache: RefCell::new(None),
            artist_projection_cache: RefCell::new(None),
            overview_scope_cache: RefCell::new(Vec::new()),
            cache_overview_scope: false,
            fallback_track_identity_cache: RefCell::new(HashMap::new()),
            fallback_track_progress_cache: RefCell::new(HashMap::new()),
            category_paths_configured: false,
            various_artist_path: String::new(),
            soundtracks_path: String::new(),
            curated_compilations_path: String::new(),
            category_overrides: HashMap::new(),
            expanded_library_category: None,
        }
    }

    pub(crate) fn set_comp_review_category_overrides(&mut self, overrides: HashMap<String, String>) {
        self.category_overrides = overrides;
    }

    pub fn configure_library_categories(&mut self, config: &Config) {
        self.cache_overview_scope = config.storage().is_some();
        let inherited = |value: &str| {
            if value.trim().is_empty() {
                config.library.music_library.clone()
            } else {
                value.trim().to_string()
            }
        };
        self.various_artist_path = inherited(&config.library.various_artist_path);
        self.soundtracks_path = inherited(&config.library.soundtracks_path);
        self.curated_compilations_path = inherited(&config.library.curated_compilations_path);
        self.category_paths_configured = true;
        self.classify_artist_catalog_albums();
        self.artist_inventory_revision = self.artist_inventory_revision.wrapping_add(1);
    }

    fn portable_library_path_parts(value: &str) -> Vec<String> {
        value
            .trim()
            .split(['/', '\\'])
            .filter(|part| !part.is_empty() && *part != ".")
            .map(crate::artist_unicode::casefold)
            .collect()
    }

    fn distinct_category_claim(&self, value: &str) -> Option<Vec<String>> {
        let candidate = Self::portable_library_path_parts(value);
        for root in [&self.local_root, &self.canonical_root] {
            let root = Self::portable_library_path_parts(root);
            if candidate.len() > root.len() && candidate.starts_with(&root) {
                return Some(candidate[root.len()..].to_vec());
            }
        }
        None
    }

    fn category_claim_depth(&self, path: &str, configured: &str) -> Option<usize> {
        let claim = self.distinct_category_claim(configured)?;
        let configured = Self::portable_library_path_parts(configured);
        let path = Self::portable_library_path_parts(path);
        if path.len() >= configured.len() && path.starts_with(&configured) {
            return Some(configured.len());
        }
        // Match WebGUI's portable-path projection.  A catalog imported from
        // `/music` and opened locally under `N:\\media\\music` still carries
        // the same category suffix even though the host root is different.
        (path.len() > claim.len())
            .then(|| {
                path.windows(claim.len())
                    .any(|parts| parts == claim.as_slice())
            })
            .filter(|matched| *matched)
            .map(|_| claim.len())
    }

    fn album_library_group(&self, album: &AlbumEntry) -> AlbumLibraryGroup {
        // The Navidrome compilation flag also includes V/A and soundtracks.
        // A manual category or a configured folder takes precedence.
        if album.snapshot.album_key.starts_with("nd:")
            && !self.category_overrides.contains_key(&album.snapshot.album_key.to_ascii_lowercase())
            && ![&self.various_artist_path, &self.soundtracks_path, &self.curated_compilations_path]
                .iter().any(|root| self.distinct_category_claim(root).is_some())
        {
            return if album.snapshot.compilation {
                AlbumLibraryGroup::MiscCurated
            } else {
                AlbumLibraryGroup::Artist
            };
        }
        self.album_library_group_for_path(&album.snapshot.album_key, &album.snapshot.path, &album.snapshot.album_mbid)
    }

    pub(crate) fn album_library_group_for_path(&self, key: &str, path: &str, album_mbid: &str) -> AlbumLibraryGroup {
        if let Some(group) = self
            .category_overrides
            .get(&key.to_ascii_lowercase())
            .and_then(|value| AlbumLibraryGroup::from_category_key(value))
        {
            return group;
        }
        if !self.category_paths_configured {
            return if album_mbid.trim().is_empty() {
                AlbumLibraryGroup::Fallback
            } else {
                AlbumLibraryGroup::Artist
            };
        }
        let mut explicit = [
            (
                AlbumLibraryGroup::Fallback,
                &self.curated_compilations_path,
                3usize,
            ),
            (
                AlbumLibraryGroup::Soundtracks,
                &self.soundtracks_path,
                2usize,
            ),
            (
                AlbumLibraryGroup::VariousArtists,
                &self.various_artist_path,
                1usize,
            ),
        ]
        .into_iter()
        .filter_map(|(group, value, priority)| {
            let depth = self.category_claim_depth(path, value)?;
            Some((depth, priority, group))
        })
        .collect::<Vec<_>>();
        explicit.sort_by(|left, right| left.0.cmp(&right.0).then(left.1.cmp(&right.1)));
        if let Some((_, _, group)) = explicit.last() {
            return *group;
        }

        // Configured roots are the sole automatic category authority. An
        // Album outside those roots is an Artist Album.
        AlbumLibraryGroup::Artist
    }

    pub fn is_curated_fallback(&self, album: &AlbumEntry) -> bool {
        self.album_library_group(album).is_fallback()
    }

    pub fn album_category_dialog(&self, album_key: &str) -> Option<(String, String)> {
        let album = self.albums.iter().find(|album| {
            album
                .snapshot
                .album_key
                .eq_ignore_ascii_case(album_key.trim())
        })?;
        let current = self
            .category_overrides
            .get(&album.snapshot.album_key.to_ascii_lowercase())
            .cloned()
            .unwrap_or_default();
        Some((album.snapshot.title.clone(), current))
    }

    pub fn apply_album_category_override(
        &mut self,
        album_key: &str,
        category: &str,
    ) -> Result<String, String> {
        let album_key = album_key.trim();
        if !self
            .albums
            .iter()
            .any(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
        {
            return Err("Album not found in the current library.".to_string());
        }
        let category = category.trim().to_ascii_lowercase();
        if category.is_empty() {
            self.category_overrides
                .remove(&album_key.to_ascii_lowercase());
            self.classify_artist_catalog_albums();
            self.artist_inventory_revision = self.artist_inventory_revision.wrapping_add(1);
            return Ok("Automatic (use configured roots)".to_string());
        }
        let group = AlbumLibraryGroup::from_category_key(&category)
            .ok_or_else(|| "Choose a supported Album category.".to_string())?;
        self.category_overrides.insert(
            album_key.to_ascii_lowercase(),
            group.category_key().to_string(),
        );
        self.classify_artist_catalog_albums();
        self.artist_inventory_revision = self.artist_inventory_revision.wrapping_add(1);
        Ok(group.category_label().to_string())
    }


    pub fn selected_count(&self) -> usize {
        self.albums.iter().filter(|album| album.selected).count()
    }

    pub fn compilation_track_rows(&self) -> Vec<CompilationTrackRow> {
        let focused = self.focused_album_key.as_deref();
        let focused_artist = self.focused_artist.as_deref();
        let filter_to_artist =
            !self.show_tracks && self.view == LibraryView::Artists && focused_artist.is_some();
        let mut rows = self.albums
            .iter()
            .filter(|album| {
                focused.is_some_and(|album_key| {
                    album.snapshot.album_key.eq_ignore_ascii_case(album_key)
                })
            })
            .flat_map(|album| {
                album
                    .snapshot
                    .compilation_tracks
                    .iter()
                    .filter(move |track| {
                        (!filter_to_artist
                            || focused_artist.is_some_and(|artist| {
                                Self::track_matches_artist_in_album(album, track, artist)
                            }))
                            && (!self.show_tracks
                                || self.completed_fallback_return_key.as_deref().is_some_and(
                                    |key| key.eq_ignore_ascii_case(&album.snapshot.album_key),
                                )
                                || self.status_filters.iter().any(|filter| {
                                    Self::fallback_track_matches_filter(album, track, *filter)
                                }))
                    })
                    .map(move |track| CompilationTrackRow {
                        album_key: album.snapshot.album_key.clone(),
                        path: track.path.clone(),
                        file_name: std::path::Path::new(&track.path)
                            .file_name()
                            .and_then(|value| value.to_str())
                            .unwrap_or(&track.path)
                            .to_string(),
                        status: if track.embedded_artwork_recorded {
                            "Processed".to_string()
                        } else {
                            "Incomplete".to_string()
                        },
                        embedded_artwork_recorded: track.embedded_artwork_recorded,
                        selected: self
                            .selected_compilation_track_paths
                            .contains(&track.path.to_ascii_lowercase()),
                    })
            })
            .collect::<Vec<_>>();
        rows.sort_by(|left, right| {
            compare_media_names(&left.file_name, &right.file_name)
                .then_with(|| compare_media_names(&left.path, &right.path))
        });
        rows
    }

    pub fn artist_state<'a>(albums: impl IntoIterator<Item = &'a AlbumEntry>) -> ArtistState {
        let values = albums.into_iter().collect::<Vec<_>>();
        if values
            .iter()
            .any(|album| album.state == AlbumState::Bypassed)
        {
            ArtistState::ContainsBypass
        } else if values.is_empty() || values.iter().all(|album| album.state == AlbumState::New) {
            ArtistState::Unprocessed
        } else if values
            .iter()
            .all(|album| album.state == AlbumState::Processed)
        {
            ArtistState::Complete
        } else {
            ArtistState::Partial
        }
    }

    pub fn artist_state_from_index(
        &self,
        artist: &str,
    ) -> ArtistState {
        let indices = self.artist_album_indices(&self.artist_indices(artist));
        self.artist_state_for_indices_from_index(&indices)
    }

    /// Compute every Artist aggregate from one catalog projection. UI refreshes
    /// must use this bulk form instead of rebuilding the complete Artist map
    /// once for every visible row.
    pub fn artist_states_from_index(
        &self,
    ) -> BTreeMap<String, ArtistState> {
        self.artists()
            .into_iter()
            .map(|(artist, indices)| {
                let indices = self.artist_album_indices(&indices);
                let state =
                    self.artist_state_for_indices_from_index(&indices);
                (artist, state)
            })
            .collect()
    }

    fn artist_state_for_indices_from_index(
        &self,
        indices: &[usize],
    ) -> ArtistState {
        Self::artist_state(indices.iter().map(|index| &self.albums[*index]))
    }

    /// Build non-destructive presentation aliases from durable local MBIDs.
    /// Album ownership, SQLite keys and per-track credits remain unchanged;
    /// only the visible Artist presentation consumes this connected mapping.
    fn build_artist_presentation_aliases(&self) -> HashMap<String, String> {
        if self.navidrome_directory.is_some() { return HashMap::new(); }
        let mut ids_by_name = HashMap::<String, HashSet<String>>::new();
        let comp_policy = crate::comp_report_policy::policy();
        let mut identities_by_selected_name = HashMap::<String, HashSet<String>>::new();
        let mut record_selected_name = |label: &str, identity: &str| {
            if !comp_policy.artist_identity.selected_artist_precedence
                || label.is_empty()
                || Self::is_synthetic_album_artist(label)
            {
                return;
            }
            let selected = crate::comp_report_policy::normalize_artist_name(label, &comp_policy);
            if !selected.is_empty() {
                identities_by_selected_name
                    .entry(selected)
                    .or_default()
                    .insert(identity.to_string());
            }
        };
        for (identity, ids) in &self.artist_credit_ids {
            ids_by_name
                .entry(identity.clone())
                .or_default()
                .extend(ids.iter().cloned());
        }
        for (identity, labels) in &self.artist_credit_labels {
            for label in labels {
                record_selected_name(label, identity);
            }
        }
        for album in &self.albums {
            let (label, mbids) = self.artist_owner_label(album);
            let identity = artist_projection_identity(label);
            if !label.is_empty() && !Self::is_synthetic_album_artist(label) {
                ids_by_name
                    .entry(identity)
                    .or_default()
                    .extend(catalog_ordered_mbids(mbids));
                record_selected_name(label, &artist_projection_identity(label));
            }
        }
        for artist in self.artist_appearance_album_keys.keys() {
            let identity = artist_projection_identity(artist);
            let mbid = self
                .artist_appearance_musicbrainz_ids
                .get(&artist.trim().to_ascii_lowercase())
                .map(|value| value.trim().to_ascii_lowercase())
                .unwrap_or_default();
            if !artist.is_empty() && !mbid.is_empty() {
                ids_by_name
                    .entry(identity)
                    .or_default()
                    .extend(catalog_ordered_mbids(&mbid));
            }
            record_selected_name(artist, &artist_projection_identity(artist));
        }

        let mut by_mbid = HashMap::<String, Vec<String>>::new();
        for (identity, ids) in ids_by_name {
            if ids.len() == 1
                && let Some(mbid) = ids.into_iter().next()
            {
                by_mbid.entry(mbid).or_default().push(identity);
            }
        }

        let mut adjacent = HashMap::<String, HashSet<String>>::new();
        // The COMP policy's selected-Artist normalization adds presentation
        // aliases only. Durable SQLite Artist keys, MBIDs, Album owners, and
        // track credits remain untouched. This keeps leading-article variants
        // such as `Alan Parsons Project` / `The Alan Parsons Project` in one
        // visible row even when their local MBIDs conflict.
        for identities in identities_by_selected_name.values() {
            let mut identities = identities.iter().cloned().collect::<Vec<_>>();
            identities.sort();
            identities.dedup();
            for identity in &identities {
                adjacent.entry(identity.clone()).or_default();
            }
            if let Some(first) = identities.first() {
                for identity in identities.iter().skip(1) {
                    adjacent
                        .entry(first.clone())
                        .or_default()
                        .insert(identity.clone());
                    adjacent
                        .entry(identity.clone())
                        .or_default()
                        .insert(first.clone());
                }
            }
        }
        for identities in by_mbid.values_mut() {
            identities.sort();
            identities.dedup();
            for identity in identities.iter() {
                adjacent.entry(identity.clone()).or_default();
            }
            if let Some(first) = identities.first() {
                for identity in identities.iter().skip(1) {
                    adjacent
                        .entry(first.clone())
                        .or_default()
                        .insert(identity.clone());
                    adjacent
                        .entry(identity.clone())
                        .or_default()
                        .insert(first.clone());
                }
            }
        }

        let mut aliases = HashMap::new();
        let mut visited = HashSet::new();
        for start in adjacent.keys() {
            if visited.contains(start) {
                continue;
            }
            let mut pending = vec![start.clone()];
            let mut component = Vec::new();
            while let Some(identity) = pending.pop() {
                if !visited.insert(identity.clone()) {
                    continue;
                }
                component.push(identity.clone());
                pending.extend(
                    adjacent
                        .get(&identity)
                        .into_iter()
                        .flatten()
                        .filter(|candidate| !visited.contains(*candidate))
                        .cloned(),
                );
            }
            component.sort();
            if let Some(canonical) = component.first().cloned() {
                for identity in component {
                    aliases.insert(identity, canonical.clone());
                }
            }
        }
        aliases
    }

    fn presentation_identity(aliases: &HashMap<String, String>, artist: &str) -> String {
        let identity = artist_projection_identity(artist);
        aliases.get(&identity).cloned().unwrap_or(identity)
    }

    fn artist_owner_label<'a>(&'a self, album: &'a AlbumEntry) -> (&'a str, &'a str) {
        self.artist_owner_labels
            .get(&album.snapshot.album_key)
            .map_or(
                (&album.snapshot.artist, &album.snapshot.artist_mbid),
                |evidence| (&evidence.name, &evidence.mbid),
            )
    }

    fn record_artist_display(
        displays: &mut HashMap<
            String,
            ((bool, bool, usize, String, String, String, String), String),
        >,
        identity: String,
        candidate: &str,
        paired_credit: bool,
        mbid_owner: bool,
        owned_artist_albums: usize,
        durable_key: String,
    ) {
        let rank = (
            paired_credit,
            mbid_owner,
            owned_artist_albums,
            crate::media_database::artist_search_literal(&durable_key),
            artist_projection_identity(candidate),
            crate::media_database::artist_search_literal(candidate),
            candidate.to_string(),
        );
        let replace = displays
            .get(&identity)
            .is_none_or(|(current_rank, _)| rank > *current_rank);
        if replace {
            displays.insert(identity, (rank, candidate.to_string()));
        }
    }

    fn artist_presentation_lookups(&self) -> Arc<ArtistPresentationLookups> {
        if let Some(existing) = self.artist_lookup_cache.borrow().as_ref() {
            return Arc::clone(existing);
        }
        let aliases = self.build_artist_presentation_aliases();
        let mut result = HashMap::<String, HashSet<String>>::new();
        for (identity, labels) in &self.artist_credit_labels {
            let presentation = aliases.get(identity).unwrap_or(identity);
            result
                .entry(presentation.clone())
                .or_default()
                .extend(labels.iter().cloned());
        }
        for name in self
            .albums
            .iter()
            .map(|album| self.artist_owner_label(album).0)
            .chain(self.artist_appearance_album_keys.keys().map(String::as_str))
        {
            if Self::is_synthetic_album_artist(name) {
                continue;
            }
            result
                .entry(Self::presentation_identity(&aliases, name))
                .or_default()
                .insert(name.to_string());
        }
        let lookups = Arc::new(ArtistPresentationLookups {
            aliases,
            labels: result,
        });
        *self.artist_lookup_cache.borrow_mut() = Some(Arc::clone(&lookups));
        lookups
    }

    fn artists(&self) -> BTreeMap<String, Vec<usize>> {
        if let Some(cached) = self.artist_projection_cache.borrow().as_ref() {
            return cached.clone();
        }
        if let Some(directory) = &self.navidrome_directory {
            let by_id = self.albums.iter().enumerate()
                .map(|(i,album)| (album.snapshot.album_key.as_str(),i)).collect::<HashMap<_,_>>();
            let entries = directory.ids.keys().map(|name| {
                let indices = directory.albums.get(name).into_iter().flatten()
                    .filter_map(|key|by_id.get(key.as_str()).copied()).collect();
                (name.clone(), indices)
            }).collect::<BTreeMap<_,_>>();
            *self.artist_projection_cache.borrow_mut() = Some(entries.clone());
            return entries;
        }
        let album_indices = self
            .albums
            .iter()
            .enumerate()
            .map(|(index, album)| (album.snapshot.album_key.to_ascii_lowercase(), index))
            .collect::<HashMap<_, _>>();
        let categories = self
            .albums
            .iter()
            .map(|album| {
                self.artist_catalog_categories
                    .get(&album.snapshot.album_key)
                    .copied()
                    .unwrap_or_else(|| self.catalog_album_category(album))
            })
            .collect::<Vec<_>>();

        let lookups = self.artist_presentation_lookups();
        let aliases = &lookups.aliases;
        let owner_evidence = self
            .albums
            .iter()
            .enumerate()
            .filter_map(|(index, album)| {
                let (owner, ids) = self.artist_owner_label(album);
                if Self::is_synthetic_album_artist(owner) {
                    return None;
                }
                let durable_key = self
                    .artist_owner_keys
                    .get(&album.snapshot.album_key)
                    .cloned()
                    .unwrap_or_else(|| artist_key(owner, ids));
                Some((
                    index,
                    Self::presentation_identity(aliases, owner),
                    durable_key,
                ))
            })
            .collect::<Vec<_>>();

        let mut eligible_owned_albums = HashMap::<(&str, String), BTreeSet<usize>>::new();
        let mut eligible_by_label = HashMap::<String, BTreeSet<usize>>::new();
        for (index, _, key) in &owner_evidence {
            if categories[*index] == AlbumLibraryGroup::Artist {
                let label = crate::media_database::artist_search_literal(
                    self.artist_owner_label(&self.albums[*index]).0,
                );
                eligible_owned_albums
                    .entry((key.as_str(), label.clone()))
                    .or_default()
                    .insert(*index);
                eligible_by_label.entry(label).or_default().insert(*index);
            }
        }

        let mut displays = HashMap::new();
        for (index, identity, key) in &owner_evidence {
            let (label, ids) = self.artist_owner_label(&self.albums[*index]);
            let literal = crate::media_database::artist_search_literal(label);
            Self::record_artist_display(
                &mut displays,
                identity.clone(),
                label,
                false,
                !catalog_ordered_mbids(ids).is_empty(),
                eligible_owned_albums
                    .get(&(key.as_str(), literal))
                    .map_or(0, BTreeSet::len),
                key.clone(),
            );
        }
        for (identity, labels) in &self.artist_credit_labels {
            let group = aliases.get(identity).unwrap_or(identity);
            for label in labels {
                let paired = self
                    .artist_paired_label_ids
                    .get(label)
                    .filter(|ids| ids.len() == 1)
                    .and_then(BTreeSet::first);
                let literal = crate::media_database::artist_search_literal(label);
                Self::record_artist_display(
                    &mut displays,
                    group.clone(),
                    label,
                    paired.is_some(),
                    false,
                    eligible_by_label.get(&literal).map_or(0, BTreeSet::len),
                    paired.map_or_else(String::new, |id| artist_key(label, id)),
                );
            }
        }
        // The projection is already resolved. Association consumers must
        // never reinterpret a joined label as another set of track credits.
        let mut eligible = HashSet::new();
        let mut associations = BTreeMap::<String, BTreeSet<usize>>::new();
        for (index, identity, _) in owner_evidence {
            if categories[index] == AlbumLibraryGroup::Artist {
                eligible.insert(identity.clone());
                associations.entry(identity).or_default().insert(index);
            }
        }
        for (name, album_keys) in &self.artist_appearance_album_keys {
            if Self::is_synthetic_album_artist(name) {
                continue;
            }
            let identity = artist_projection_identity(name);
            let group = Self::presentation_identity(aliases, name);
            let explicit = self.artist_explicit_credit_albums.get(&identity);
            let indexed = self.artist_credit_labels.contains_key(&identity);
            for key in album_keys {
                let Some(&index) = album_indices.get(&key.to_ascii_lowercase()) else {
                    continue;
                };
                if categories[index] == AlbumLibraryGroup::Artist
                    && (explicit.is_some_and(|keys| keys.contains(key)) || !indexed)
                {
                    eligible.insert(group.clone());
                }
                associations.entry(group.clone()).or_default().insert(index);
            }
            if !indexed {
                let paired = self
                    .artist_appearance_musicbrainz_ids
                    .get(&name.trim().to_ascii_lowercase());
                Self::record_artist_display(
                    &mut displays,
                    group.clone(),
                    name,
                    paired.is_some(),
                    false,
                    eligible_by_label
                        .get(&crate::media_database::artist_search_literal(name))
                        .map_or(0, BTreeSet::len),
                    paired.map_or_else(String::new, |id| artist_key(name, id)),
                );
            }
        }
        let values = associations
            .into_iter()
            .filter(|(identity, _)| eligible.contains(identity))
            .filter_map(|(identity, indices)| {
                displays
                    .remove(&identity)
                    .map(|(_, display)| (display, indices.into_iter().collect()))
            })
            .collect::<BTreeMap<_, _>>();
        *self.artist_projection_cache.borrow_mut() = Some(values.clone());
        values
    }

    fn artist_indices(&self, artist: &str) -> Vec<usize> {
        if let Some(indices) = self.artist_projection_cache.borrow().as_ref()
            .and_then(|artists| artists.get(artist))
        {
            return indices.clone();
        }
        let lookups = self.artist_presentation_lookups();
        let aliases = &lookups.aliases;
        let identity = Self::presentation_identity(aliases, artist);
        self.artists()
            .into_iter()
            .find(|(name, _)| Self::presentation_identity(aliases, name) == identity)
            .map(|(_, indices)| indices)
            .unwrap_or_default()
    }

    /// Return every Album that contributes evidence to an Artist aggregate.
    /// Unlike the sidebar's owned-Album projection, this deliberately retains
    /// V/A, soundtrack, Featured, and curated COMP appearances so one shared
    /// state policy can account for their track-scoped status.
    pub fn artist_state_album_indices(&self, artist: &str) -> Vec<usize> {
        self.artist_indices(artist)
    }

    /// Album owner evidence for reading Artist Art. Credited appearances must
    /// never expose another Artist's physical artwork folder.
    pub fn owned_artist_art_albums(
        &self,
        artist: &str,
    ) -> impl Iterator<Item = (&AlbumEntry, &str)> {
        let lookups = self.artist_presentation_lookups();
        let identity = Self::presentation_identity(&lookups.aliases, artist);
        self.albums.iter().filter_map(move |album| {
            let (owner, ids) = self.artist_owner_label(album);
            (self.catalog_album_category(album) == AlbumLibraryGroup::Artist
                && Self::presentation_identity(&lookups.aliases, owner) == identity)
                .then_some((album, ids))
        })
    }

    pub fn artist_art_alias_names(&self, artist: &str) -> Vec<String> {
        let lookups = self.artist_presentation_lookups();
        let identity = Self::presentation_identity(&lookups.aliases, artist);
        let mut names = vec![artist.to_string()];
        if let Some(labels) = lookups.labels.get(&identity) {
            names.extend(labels.iter().filter(|name| name.as_str() != artist).cloned());
            names[1..].sort();
        }
        names
    }

    pub fn visible_artist_art_albums<'a>(
        &'a self,
        artists: &BTreeSet<String>,
    ) -> HashMap<String, Vec<(&'a AlbumEntry, &'a str)>> {
        if artists.is_empty() {
            return HashMap::new();
        }
        let lookups = self.artist_presentation_lookups();
        let requested = artists.iter().map(|artist| {
            (Self::presentation_identity(&lookups.aliases, artist), artist)
        }).collect::<HashMap<_, _>>();
        let mut albums = HashMap::<String, Vec<_>>::new();
        for album in &self.albums {
            let (owner, ids) = self.artist_owner_label(album);
            if let Some(artist) = requested.get(&Self::presentation_identity(&lookups.aliases, owner))
                && self.catalog_album_category(album) == AlbumLibraryGroup::Artist
            {
                albums.entry((*artist).clone()).or_default().push((album, ids));
            }
        }
        albums
    }

    /// Build the Artist-to-Album projection once for callers that need to
    /// classify every visible Artist. Calling `artist_state_album_indices`
    /// for each sidebar row would rebuild the complete projection once per
    /// Artist, which is especially expensive for a shared/network catalog.
    pub fn artist_state_album_index_map(&self) -> BTreeMap<String, Vec<usize>> {
        self.artists()
    }

    /// Similar Artist status comes from the current eligible catalog projection.
    pub fn indexed_similar_artist_names<'a>(
        &self,
        names: impl Iterator<Item = &'a String>,
    ) -> HashSet<String> {
        let lookups = self.artist_presentation_lookups();
        let aliases = &lookups.aliases;
        let available: HashSet<_> = self.artists().keys()
            .map(|name| Self::presentation_identity(aliases, name)).collect();
        names.filter(|name| available.contains(&Self::presentation_identity(aliases, name)))
            .cloned().collect()
    }

    pub fn catalog_artist_appearances(&self, artist: &str) -> IndexedArtistAppearances {
        if let Some(directory) = &self.navidrome_directory {
            let mut result = IndexedArtistAppearances::default();
            if let Some(tracks) = directory.tracks.get(artist) {
                for (key, paths) in tracks {
                    let key_lower = key.to_ascii_lowercase();
                    result.album_keys.insert(key_lower.clone());
                    if !directory.owners.get(artist).is_some_and(|set| set.contains(key)) {
                        result.featured_album_keys.insert(key_lower.clone());
                    }
                    result.track_paths.insert(key_lower, paths.iter().map(|p| crate::navidrome_library::mapped(Path::new(&self.local_root),p).to_string_lossy().into_owned()).collect());
                }
            }
            return result;
        }
        let lookups = self.artist_presentation_lookups();
        let aliases = &lookups.aliases;
        let identity = Self::presentation_identity(aliases, artist);
        let album_keys = self
            .artist_appearance_album_keys
            .iter()
            .filter(|(name, _)| Self::presentation_identity(aliases, name) == identity)
            .flat_map(|(_, keys)| keys.iter().map(String::as_str))
            .collect::<HashSet<_>>();
        let mut result = IndexedArtistAppearances::default();
        for album in &self.albums {
            let entry = &album.snapshot;
            if !album_keys.contains(entry.album_key.as_str()) {
                continue;
            }
            result.album_keys.insert(entry.album_key.clone());
            if let Some(tracks) = self.artist_positioned_tracks.get(&entry.album_key) {
                let paths = tracks
                    .iter()
                    .filter(|(_, credits)| {
                        credits.iter().any(|credit| {
                            Self::presentation_identity(aliases, &credit.name) == identity
                        })
                    })
                    .map(|(path, _)| path.clone())
                    .collect();
                result.track_paths.insert(entry.album_key.clone(), paths);
            }
            let owner = self.artist_owner_label(album).0;
            if !Self::is_synthetic_album_artist(owner)
                && Self::presentation_identity(aliases, owner) != identity
            {
                result.featured_album_keys.insert(entry.album_key.clone());
            }
        }
        result
    }

    pub fn unknown_artist_biography(
        &self,
        artist: &str,
        original: String,
    ) -> UnknownArtistBiography {
        let appearances = self.catalog_artist_appearances(artist);
        let lookups = self.artist_presentation_lookups();
        let identity = Self::presentation_identity(&lookups.aliases, artist);
        let mut owned = Vec::new();
        let mut credited = Vec::new();
        let mut credited_owners = HashSet::new();
        let mut owners = BTreeMap::new();
        for album in &self.albums {
            let snapshot = &album.snapshot;
            let owner = self.artist_owner_label(album).0;
            if self.catalog_album_category(album) == AlbumLibraryGroup::Artist
                && Self::presentation_identity(&lookups.aliases, owner) == identity
            {
                owned.push(snapshot);
            } else if appearances.album_keys.contains(&snapshot.album_key)
                || (self.navidrome_directory.is_some() && appearances.album_keys.contains(&snapshot.album_key.to_ascii_lowercase()))
            {
                credited.push(snapshot);
                credited_owners.insert(Self::presentation_identity(&lookups.aliases, owner));
                if appearances
                    .featured_album_keys
                    .contains(&snapshot.album_key)
                {
                    *owners.entry(owner).or_insert(0) += 1;
                }
            }
        }
        let related = if owned.is_empty() {
            let selectable = self.artists();
            owners
                .into_iter()
                .filter_map(|(owner, count)| {
                    let owner_key = Self::presentation_identity(&lookups.aliases, owner);
                    selectable
                        .keys()
                        .find(|name| {
                            Self::presentation_identity(&lookups.aliases, name) == owner_key
                        })
                        .map(|name| (count, name))
                })
                .max()
                .map(|(_, name)| name.clone())
                .unwrap_or_default()
        } else {
            String::new()
        };
        fn titles(mut albums: Vec<&MediaAlbumSnapshot>) -> String {
            albums.sort_by_key(|album| (&album.release_year, album.title.to_lowercase()));
            let mut seen = HashSet::new();
            albums
                .into_iter()
                .filter_map(|album| {
                    let title = album.title.trim();
                    if title.is_empty() || !seen.insert(title.to_lowercase()) {
                        return None;
                    }
                    let year = album.release_year.trim();
                    Some(
                        if year.len() == 4
                            && year.bytes().all(|character| character.is_ascii_digit())
                        {
                            format!("{title} ({year})")
                        } else {
                            title.to_string()
                        },
                    )
                })
                .take(6)
                .collect::<Vec<_>>()
                .join(", ")
        }
        let owned = titles(owned);
        let credited = titles(credited);
        let mut paragraphs = Vec::new();
        if !owned.is_empty() {
            paragraphs.push(format!("{artist}'s Artist Albums include {owned}."));
        }
        if !credited.is_empty() {
            if !related.is_empty()
                && credited_owners.len() == 1
                && credited_owners
                    .contains(&Self::presentation_identity(&lookups.aliases, &related))
            {
                paragraphs.push(format!("{artist} is a credited Artist with appearances on releases associated with {related}, including {credited}."));
            } else {
                paragraphs.push(format!(
                    "{artist} is a credited Artist with appearances on {credited}."
                ));
            }
        }
        let mut limited = format!("Biographical information for {artist} is currently limited.");
        if owned.is_empty() && !credited.is_empty() {
            limited.push_str(" Additional information may be available from music databases, artist websites and other reference sources.");
        }
        paragraphs.push(limited);
        UnknownArtistBiography {
            generated: paragraphs.join("\n\n"),
            original,
            related_artist: related,
            active: true,
        }
    }

    fn library_search_matches(query: &str, value: &str) -> bool {
        artist_search_matches(query, value)
            || ((query.contains('&') || value.contains('&'))
                && artist_search_matches(&query.replace('&', " and "), &value.replace('&', " and ")))
    }

    fn matches_artist_label(&self, query: &str, label: &str) -> bool {
        Self::library_search_matches(query, label)
            || self.navidrome_directory.as_ref()
                .and_then(|dir| dir.sort_names.get(label))
                .is_some_and(|sort| Self::library_search_matches(query, sort))
    }

    fn matches_album_credit(&self, query: &str, album: &AlbumEntry) -> bool {
        query.is_empty() || self.matches_artist_label(query, &album.snapshot.artist)
            || self.navidrome_directory.as_ref()
                .and_then(|dir| dir.album_artists.get(&album.snapshot.album_key))
                .is_some_and(|names| names.iter().any(|name| self.matches_artist_label(query, name)))
    }

    fn matches_album_query(&self, query: &str, album: &AlbumEntry) -> bool {
        query.is_empty() || Self::library_search_matches(query, &album.snapshot.title)
            || (self.navidrome_directory.is_some() && self.matches_album_credit(query, album))
    }

    fn artist_matches_typed_search(
        &self,
        artist: &str,
        lookups: &ArtistPresentationLookups,
    ) -> bool {
        let query = self.artist_filter.trim();
        query.is_empty()
            || self.matches_artist_label(query, artist)
            || lookups
                .labels
                .get(&Self::presentation_identity(&lookups.aliases, artist))
                .is_some_and(|labels| {
                    labels
                        .iter()
                        .any(|label| artist_search_matches(query, label))
                })
    }

    fn album_matches_text_filters(
        &self,
        album: &AlbumEntry,
        artist: &str,
        text: &str,
        album_title: &str,
    ) -> bool {
        (text.is_empty()
            || artist.to_ascii_lowercase().contains(text)
            || album.snapshot.artist.to_ascii_lowercase().contains(text)
            || album.snapshot.title.to_ascii_lowercase().contains(text)
            || album.snapshot.path.to_ascii_lowercase().contains(text))
            && self.matches_album_query(album_title, album)
    }

    fn is_synthetic_album_artist(artist: &str) -> bool {
        crate::media_database::synthetic_album_artist(artist)
    }

    fn artist_album_indices(&self, indices: &[usize]) -> Vec<usize> {
        indices
            .iter()
            .copied()
            .filter(|index| {
                !self.catalog_album_category(&self.albums[*index]).is_fallback()
            })
            .collect()
    }

    /// Returns the next or previous Artist that still has work eligible for
    /// processing. Artist Overview navigation deliberately ignores Library
    /// Status so a completed current Artist cannot strand the operator when
    /// the active filter removes it from the ordinary row model.
    pub fn adjacent_pending_artist(&self, direction: i32) -> Option<String> {
        let artists = self.artists();
        let lookups = self.artist_presentation_lookups();
        let text = self.text_filter.trim().to_ascii_lowercase();
        let album_title = self.album_filter.trim().to_ascii_lowercase();
        let pending = artists
            .iter()
            .filter(|(artist, indices)| {
                self.artist_matches_typed_search(artist, &lookups)
                    && indices.iter().any(|index| {
                        let album = &self.albums[*index];
                        !self.is_curated_fallback(album)
                            && album.eligible_by_default()
                            && self.album_matches_text_filters(album, artist, &text, &album_title)
                    })
            })
            .map(|(artist, _)| artist.clone())
            .collect::<Vec<_>>();
        if pending.is_empty() {
            return None;
        }

        let current = self
            .focused_artist
            .as_deref()
            .unwrap_or_default()
            .to_ascii_lowercase();
        let current_index = pending
            .iter()
            .position(|artist| artist.eq_ignore_ascii_case(&current));
        let index = if direction < 0 {
            current_index
                .map(|index| (index + pending.len() - 1) % pending.len())
                .unwrap_or_else(|| {
                    pending
                        .iter()
                        .rposition(|artist| artist.to_ascii_lowercase() < current)
                        .unwrap_or(pending.len() - 1)
                })
        } else {
            current_index
                .map(|index| (index + 1) % pending.len())
                .unwrap_or_else(|| {
                    pending
                        .iter()
                        .position(|artist| artist.to_ascii_lowercase() > current)
                        .unwrap_or(0)
                })
        };
        pending.get(index).cloned()
    }

    fn text_matches(&self, album: &AlbumEntry) -> bool {
        let needle = self.text_filter.trim().to_ascii_lowercase();
        let global_matches = needle.is_empty()
            || album.snapshot.artist.to_ascii_lowercase().contains(&needle)
            || album.snapshot.title.to_ascii_lowercase().contains(&needle)
            || album.snapshot.path.to_ascii_lowercase().contains(&needle);
        let artist = self.artist_filter.trim().to_ascii_lowercase();
        let album_title = self.album_filter.trim().to_ascii_lowercase();
        global_matches
            && self.matches_album_credit(&artist, album)
            && self.matches_album_query(&album_title, album)
    }

    fn album_matches_filter(album: &AlbumEntry, filter: StatusFilter) -> bool {
        match filter {
            StatusFilter::All => true,
            StatusFilter::Unprocessed => album.state == AlbumState::New,
            StatusFilter::Incomplete => album.state == AlbumState::Incomplete,
            StatusFilter::Processed | StatusFilter::ArtistComplete => {
                album.state == AlbumState::Processed
            }
            StatusFilter::Bypassed => album.state == AlbumState::Bypassed,
            StatusFilter::PartialTimeout => album.state == AlbumState::TimeoutActive,
        }
    }

    fn artist_matches_filter(&self, artist: &str, indices: &[usize], filter: StatusFilter) -> bool {
        match filter {
            StatusFilter::All => true,
            StatusFilter::Unprocessed => indices.iter().any(|index| {
                self.albums[*index].state == AlbumState::New
            }),
            StatusFilter::Incomplete => indices.iter().any(|index| {
                self.albums[*index].state == AlbumState::Incomplete
            }),
            StatusFilter::Processed => indices.iter().any(|index| {
                self.albums[*index].state == AlbumState::Processed
            }),
            StatusFilter::Bypassed => indices.iter().any(|index| {
                self.albums[*index].state == AlbumState::Bypassed
            }),
            StatusFilter::PartialTimeout => {
                self.artist_inventory_is_partial(indices)
                    || indices.iter().any(|index| {
                        self.albums[*index].state == AlbumState::TimeoutActive
                    })
            }
            StatusFilter::ArtistComplete => self.artist_is_classified_complete(artist),
        }
    }

    fn artist_is_classified_complete(&self, artist: &str) -> bool {
        self.artist_classification_statuses
            .get(&artist_projection_identity(artist))
            .is_some_and(|status| status == "albumsComplete")
    }

    fn artist_file_list_matches_status(&self, artist: &str) -> bool {
        let status = self
            .artist_classification_statuses
            .get(&artist_projection_identity(artist))
            .map(String::as_str);
        let filter = match status {
            Some("albumsComplete") => StatusFilter::ArtistComplete,
            Some("incomplete") => StatusFilter::Incomplete,
            Some("processed") => StatusFilter::Processed,
            Some("bypassed") => StatusFilter::Bypassed,
            Some("partial") => StatusFilter::PartialTimeout,
            _ => StatusFilter::Unprocessed,
        };
        self.status_filters.contains(&filter)
    }

    fn artist_matches_active_status(&self, artist: &str, indices: &[usize]) -> bool {
        self.status_filters
            .iter()
            .copied()
            .any(|filter| self.artist_matches_filter(artist, indices, filter))
    }

    fn artist_inventory_is_partial(&self, indices: &[usize]) -> bool {
        Self::artist_state(indices.iter().map(|index| &self.albums[*index])) == ArtistState::Partial
    }

    fn album_matches_artist_filters(
        &self,
        album: &AlbumEntry,
        artist: &str,
        partial_timeout: bool,
    ) -> bool {
        self.status_filters
            .iter()
            .copied()
            .any(|filter| match filter {
                StatusFilter::ArtistComplete => self.artist_is_classified_complete(artist),
                StatusFilter::PartialTimeout if partial_timeout => {
                    album.state != AlbumState::Processed
                }
                _ => Self::album_matches_filter(album, filter),
            })
    }

    fn album_matches_active_filter(&self, album: &AlbumEntry) -> bool {
        self.status_filters.iter().copied().any(|filter| {
            if self.show_tracks && self.is_curated_fallback(album) {
                Self::fallback_album_matches_filter(album, filter)
            } else {
                Self::album_matches_filter(album, filter)
            }
        })
    }

    fn fallback_album_matches_filter(album: &AlbumEntry, filter: StatusFilter) -> bool {
        filter == StatusFilter::All || Self::fallback_track_count_for_filter(album, filter) > 0
    }

    fn fallback_track_totals(album: &AlbumEntry) -> (usize, usize) {
        let visible_completed = album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| track.embedded_artwork_recorded)
            .count();
        let total = (album.snapshot.track_count.max(0) as usize)
            .max(album.snapshot.compilation_tracks.len());
        let completed = (album.snapshot.compilation_completed_tracks.max(0) as usize)
            .max(visible_completed)
            .min(total);
        (total, completed)
    }

    fn fallback_track_count_for_filter(album: &AlbumEntry, filter: StatusFilter) -> usize {
        let (total, completed) = Self::fallback_track_totals(album);
        match filter {
            StatusFilter::All => total,
            StatusFilter::Unprocessed => total - completed,
            StatusFilter::Incomplete if completed > 0 => total - completed,
            StatusFilter::Incomplete => 0,
            StatusFilter::Processed => completed,
            StatusFilter::ArtistComplete if total > 0 && completed == total => total,
            StatusFilter::ArtistComplete => 0,
            StatusFilter::Bypassed => {
                if album.state == AlbumState::Bypassed {
                    total
                } else {
                    0
                }
            }
            StatusFilter::PartialTimeout => {
                if album.state == AlbumState::TimeoutActive {
                    total
                } else {
                    0
                }
            }
        }
    }

    fn fallback_track_matches_filter(
        album: &AlbumEntry,
        track: &MediaTrackSnapshot,
        filter: StatusFilter,
    ) -> bool {
        let (total, completed) = Self::fallback_track_totals(album);
        match filter {
            StatusFilter::All => true,
            StatusFilter::Unprocessed => !track.embedded_artwork_recorded,
            StatusFilter::Incomplete => {
                completed > 0 && completed < total && !track.embedded_artwork_recorded
            }
            StatusFilter::Processed => track.embedded_artwork_recorded,
            StatusFilter::ArtistComplete => {
                total > 0 && completed == total && track.embedded_artwork_recorded
            }
            StatusFilter::Bypassed => album.state == AlbumState::Bypassed,
            StatusFilter::PartialTimeout => album.state == AlbumState::TimeoutActive,
        }
    }

    fn album_visible(&self, index: usize, _artists: &BTreeMap<String, Vec<usize>>) -> bool {
        let album = &self.albums[index];
        if self.view == LibraryView::Albums && !self.show_tracks {
            let group = self.album_library_group(album);
            if self.category_paths_configured {
                if !matches!(
                    group,
                    AlbumLibraryGroup::VariousArtists
                        | AlbumLibraryGroup::Soundtracks
                        | AlbumLibraryGroup::MiscUndefined
                ) {
                    return false;
                }
            } else if group.is_fallback() {
                return false;
            }
        }
        if !self.text_matches(album) {
            return false;
        }
        if matches!(self.view, LibraryView::Albums | LibraryView::Folders)
            && self
                .focused_artist
                .as_ref()
                .is_some_and(|artist| !artist.eq_ignore_ascii_case(&album.snapshot.artist))
        {
            return false;
        }
        self.album_matches_active_filter(album)
    }

    fn album_matches_active_status(
        &self,
        index: usize,
        artists: &BTreeMap<String, Vec<usize>>,
    ) -> bool {
        let album = &self.albums[index];
        if matches!(self.view, LibraryView::Albums | LibraryView::Folders)
            && self
                .focused_artist
                .as_ref()
                .is_some_and(|artist| !artist.eq_ignore_ascii_case(&album.snapshot.artist))
        {
            return false;
        }
        if !self.show_tracks && self.view == LibraryView::Artists {
            artists.get(&album.snapshot.artist).is_some_and(|indices| {
                self.artist_matches_active_status(
                    &album.snapshot.artist,
                    &self.artist_album_indices(indices),
                )
            })
        } else {
            self.album_matches_active_filter(album)
        }
    }

    fn album_is_in_active_review_view(&self, album: &AlbumEntry) -> bool {
        if self.show_tracks {
            self.is_curated_fallback(album)
        } else if self.view == LibraryView::Artists {
            !self.is_curated_fallback(album)
        } else if self.view == LibraryView::Albums {
            !self.is_curated_fallback(album)
        } else {
            true
        }
    }

    fn is_fallback_album(album: &AlbumEntry) -> bool {
        album.snapshot.album_mbid.trim().is_empty()
    }

    fn numbered_track_artist_credit(value: &str) -> Option<&str> {
        let mut fields = value.split(" - ");
        let number = fields.next()?.trim();
        let artist = fields.next()?.trim();
        let title = fields.next()?.trim();
        let numbered = !number.is_empty()
            && number.split('-').all(|part| {
                !part.is_empty() && part.chars().all(|character| character.is_ascii_digit())
            });
        (numbered && !artist.is_empty() && !title.is_empty()).then_some(artist)
    }

    fn artist_credit_position_in_album(
        album: &AlbumEntry,
        track: &MediaTrackSnapshot,
        artist: &str,
    ) -> Option<usize> {
        if let Some(position) = Self::artist_credit_position(&track.artist, artist) {
            return Some(position);
        }
        let owner = album.snapshot.artist.trim();
        let owner_identity = artist_projection_identity(owner);
        let requested_identity = artist_projection_identity(artist);
        let filename = Path::new(&track.path)
            .file_stem()
            .and_then(|value| value.to_str())
            .unwrap_or_default();
        for inferred in [
            Self::numbered_track_artist_credit(&track.title),
            Self::numbered_track_artist_credit(filename),
        ]
        .into_iter()
        .flatten()
        {
            if artist_projection_identity(inferred) == requested_identity {
                return Some(0);
            }
            let inferred_lower = inferred.to_ascii_lowercase();
            let owner_lower = owner.to_ascii_lowercase();
            let prefix = format!("{owner_lower} & ");
            let suffix = format!(" & {owner_lower}");
            let credits = if let Some(guest) = inferred_lower.strip_prefix(&prefix) {
                vec![owner.to_string(), guest.trim().to_string()]
            } else if let Some(guest) = inferred_lower.strip_suffix(&suffix) {
                vec![guest.trim().to_string(), owner.to_string()]
            } else {
                let parts = inferred
                    .split(" & ")
                    .map(str::trim)
                    .filter(|part| !part.is_empty())
                    .map(str::to_string)
                    .collect::<Vec<_>>();
                if parts
                    .iter()
                    .any(|part| artist_projection_identity(part) == owner_identity)
                {
                    parts
                } else {
                    Vec::new()
                }
            };
            if let Some(position) = credits
                .iter()
                .position(|part| artist_projection_identity(part) == requested_identity)
            {
                return Some(position);
            }
        }
        None
    }

    pub fn track_matches_artist_in_album(
        album: &AlbumEntry,
        track: &MediaTrackSnapshot,
        artist: &str,
    ) -> bool {
        Self::artist_credit_position_in_album(album, track, artist).is_some()
    }

    /// Project every Artist identity that the canonical fallback matcher can
    /// derive from one indexed Track. Aggregate classification uses this
    /// inverse form to scan each Track once instead of rescanning a large COMP
    /// folder separately for every credited Artist.
    pub fn fallback_track_artist_identities(
        album: &AlbumEntry,
        track: &MediaTrackSnapshot,
    ) -> HashSet<String> {
        let mut identities = HashSet::new();
        let mut insert = |value: &str| {
            let identity = artist_projection_identity(value);
            if !identity.is_empty() {
                identities.insert(identity);
            }
        };
        if !track.artist.trim().is_empty() {
            insert(&track.artist);
            let policy = crate::comp_report_policy::policy();
            for credit in crate::comp_report_policy::split_artist_credit(&track.artist, &policy) {
                insert(&credit);
            }
            let readable = [" & ", " feat. ", " featuring ", " ft. ", " with "]
                .iter()
                .fold(track.artist.to_lowercase(), |text, separator| {
                    text.replace(separator, "\0")
                });
            for credit in readable.split(['\0', '\x1f', ';']) {
                insert(credit);
            }
        }

        let owner = album.snapshot.artist.trim();
        let owner_identity = artist_projection_identity(owner);
        let filename = Path::new(&track.path)
            .file_stem()
            .and_then(|value| value.to_str())
            .unwrap_or_default();
        for inferred in [
            Self::numbered_track_artist_credit(&track.title),
            Self::numbered_track_artist_credit(filename),
        ]
        .into_iter()
        .flatten()
        {
            insert(inferred);
            let inferred_lower = inferred.to_ascii_lowercase();
            let owner_lower = owner.to_ascii_lowercase();
            let prefix = format!("{owner_lower} & ");
            let suffix = format!(" & {owner_lower}");
            let credits = if let Some(guest) = inferred_lower.strip_prefix(&prefix) {
                vec![owner.to_string(), guest.trim().to_string()]
            } else if let Some(guest) = inferred_lower.strip_suffix(&suffix) {
                vec![guest.trim().to_string(), owner.to_string()]
            } else {
                let parts = inferred
                    .split(" & ")
                    .map(str::trim)
                    .filter(|part| !part.is_empty())
                    .map(str::to_string)
                    .collect::<Vec<_>>();
                if parts
                    .iter()
                    .any(|part| artist_projection_identity(part) == owner_identity)
                {
                    parts
                } else {
                    Vec::new()
                }
            };
            for credit in credits {
                insert(&credit);
            }
        }
        identities
    }

    pub fn artist_completion_identity(&self, artist: &str) -> String {
        Self::presentation_identity(&self.artist_presentation_lookups().aliases, artist)
    }

    pub fn fallback_track_completion_identities(&self, album: &AlbumEntry, track: &MediaTrackSnapshot) -> HashSet<String> {
        if let Some(directory) = &self.navidrome_directory
            && let Ok(relative) = Path::new(&track.path).strip_prefix(&self.local_root)
            && let Some(credits) = directory.track_credits.get(&relative.to_string_lossy().replace('\\', "/").to_ascii_lowercase())
        {
            return credits.iter().map(|name| self.artist_completion_identity(name)).collect();
        }
        let lookups = self.artist_presentation_lookups();
        Self::fallback_track_artist_identities(album, track).into_iter().map(|identity| {
            lookups.aliases.get(&identity).cloned().unwrap_or(identity)
        }).collect()
    }

    pub fn imported_album_files(&self, album: &AlbumEntry) -> Option<Vec<PathBuf>> {
        let files = self.navidrome_directory.as_ref()?.album_files.get(&album.snapshot.album_key)?;
        Some(files.iter().map(|path| crate::navidrome_library::mapped(Path::new(&self.local_root), path)).collect())
    }

    pub fn imported_artist_tracks(&self, album: &AlbumEntry, artist: &str) -> Option<Vec<PathBuf>> {
        let directory = self.navidrome_directory.as_ref()?;
        let key = &album.snapshot.album_key;
        if !directory.album_files.contains_key(key) {
            return None;
        }
        Some(directory.tracks.get(artist).and_then(|albums| albums.get(key))
            .into_iter().flatten()
            .map(|path| crate::navidrome_library::mapped(Path::new(&self.local_root), path)).collect())
    }

    pub fn fallback_track_progress_by_identity(
        &self,
        album_index: usize,
    ) -> HashMap<String, (usize, usize)> {
        let Some(album) = self.albums.get(album_index) else {
            return HashMap::new();
        };
        let key = album.snapshot.album_key.to_ascii_lowercase();
        let rebuild = self
            .fallback_track_identity_cache
            .borrow()
            .get(&key)
            .is_none_or(|values| values.len() != album.snapshot.compilation_tracks.len());
        if rebuild {
            let identities = album
                .snapshot
                .compilation_tracks
                .iter()
                .map(|track| self.fallback_track_completion_identities(album, track))
                .collect();
            self.fallback_track_identity_cache
                .borrow_mut()
                .insert(key.clone(), identities);
            self.fallback_track_progress_cache.borrow_mut().remove(&key);
        }
        let cache = self.fallback_track_identity_cache.borrow();
        let Some(identities) = cache.get(&key) else {
            return HashMap::new();
        };
        let recorded = album
            .snapshot
            .compilation_tracks
            .iter()
            .map(|track| track.embedded_artwork_recorded)
            .collect::<Vec<_>>();
        let mut progress_cache = self.fallback_track_progress_cache.borrow_mut();
        let entry = progress_cache.entry(key).or_insert_with(|| {
            let mut progress = HashMap::<String, (usize, usize)>::new();
            for (track_recorded, identities) in recorded.iter().copied().zip(identities) {
                for identity in identities {
                    let entry = progress.entry(identity.clone()).or_default();
                    entry.1 += 1;
                    if track_recorded {
                        entry.0 += 1;
                    }
                }
            }
            (recorded.clone(), progress)
        });
        if entry.0 != recorded {
            for ((was_recorded, is_recorded), identities) in entry
                .0
                .iter()
                .copied()
                .zip(recorded.iter().copied())
                .zip(identities)
            {
                if was_recorded == is_recorded {
                    continue;
                }
                for identity in identities {
                    if let Some(progress) = entry.1.get_mut(identity) {
                        if is_recorded {
                            progress.0 += 1;
                        } else {
                            progress.0 = progress.0.saturating_sub(1);
                        }
                    }
                }
            }
            entry.0 = recorded;
        }
        entry.1.clone()
    }

    fn artist_credit_position(track_artist: &str, artist: &str) -> Option<usize> {
        let policy = crate::comp_report_policy::policy();
        if let Some(position) =
            crate::comp_report_policy::artist_credit_position(track_artist, artist, &policy)
        {
            return Some(position);
        }
        let selected = artist.trim().to_lowercase();
        if selected.is_empty() {
            return None;
        }
        // Preserve an artist name containing '&' when the tag already has
        // explicit multi-value separators (or names just one band).
        let explicit = track_artist
            .split(['\0', '\x1f', ';'])
            .map(str::trim)
            .filter(|credit| !credit.is_empty())
            .collect::<Vec<_>>();
        if let Some(position) = explicit
            .iter()
            .position(|credit| credit.to_lowercase() == selected)
        {
            return Some(position);
        }
        let credits = [" & ", " feat. ", " featuring ", " ft. ", " with "]
            .iter()
            .fold(track_artist.to_lowercase(), |text, separator| {
                text.replace(separator, "\0")
            });
        credits
            .split(['\0', '\x1f', ';'])
            .map(str::trim)
            .filter(|credit| !credit.is_empty())
            .position(|credit| credit == selected.as_str())
    }

    pub fn artist_credit_is_secondary(track_artist: &str, artist: &str) -> bool {
        Self::artist_credit_position(track_artist, artist).is_some_and(|position| position > 0)
    }

    /// Completion of a fallback appearance is scoped to this artist's tracks,
    /// not the compilation folder's Album status or the other performers.
    pub fn artist_fallback_track_progress(
        album: &AlbumEntry,
        artist: &str,
    ) -> Option<(usize, usize)> {
        if !Self::is_fallback_album(album) {
            return None;
        }
        let matching = album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| Self::track_matches_artist_in_album(album, track, artist))
            .collect::<Vec<_>>();
        (!matching.is_empty()).then(|| {
            (
                matching
                    .iter()
                    .filter(|track| track.embedded_artwork_recorded)
                    .count(),
                matching.len(),
            )
        })
    }

    /// FEATURING is based on any track where this artist follows the primary
    /// performer, even when they are primary on another track in the album.
    pub fn artist_fallback_is_featured(album: &AlbumEntry, artist: &str) -> bool {
        album.snapshot.compilation_tracks.iter().any(|track| {
            Self::artist_credit_position_in_album(album, track, artist)
                .is_some_and(|position| position > 0)
        })
    }

    pub fn rows(&self) -> Vec<LibraryRow> {
        let artists = self.artists();
        match self.view {
            LibraryView::Artists => {
                let lookups = self.artist_presentation_lookups();
                let text = self.text_filter.trim().to_ascii_lowercase();
                let album_title = self.album_filter.trim().to_ascii_lowercase();
                let searching_albums = !album_title.is_empty();
                let mut rows = Vec::new();
                let mut sorted = artists.iter().collect::<Vec<_>>();
                sorted.sort_by_cached_key(|(artist, _)| {
                    (
                        artist_display_sort_key(artist),
                        artist_projection_identity(artist),
                    )
                });
                for (artist, indices) in sorted {
                    // The Artist file list filters its Artist rows by the
                    // published classification, while Album Search filters
                    // the matching Albums.
                    if !self.artist_matches_typed_search(artist, &lookups)
                        || (!searching_albums && !self.artist_file_list_matches_status(artist))
                    {
                        continue;
                    }
                    // COMP fallback folders are reviewed by track in the
                    // overview/report, not as Artist albums in the sidebar.
                    let artist_album_indices = self.artist_album_indices(indices);
                    // WebGUI counts primary album ownership. Keep every credit
                    // in the overview, search and expanded list.
                    let album_count = self.navidrome_directory.as_ref().map_or_else(
                        || artist_album_indices.len(),
                        |directory| directory.owners.get(artist).map_or(0, BTreeSet::len),
                    );
                    if self.artist_album_view == ArtistAlbumView::Nonempty && album_count == 0 {
                        continue;
                    }
                    let partial_timeout = searching_albums
                        && self.status_filters.contains(&StatusFilter::PartialTimeout)
                        && self.artist_inventory_is_partial(&artist_album_indices);
                    let visible = artist_album_indices
                        .iter()
                        .copied()
                        .filter(|index| {
                            self.album_matches_text_filters(
                                &self.albums[*index],
                                artist,
                                &text,
                                &album_title,
                            ) && (!searching_albums
                                || self.album_matches_artist_filters(
                                    &self.albums[*index], artist, partial_timeout,
                                ))
                        })
                        .collect::<Vec<_>>();
                    if visible.is_empty() && (self.navidrome_directory.is_none() || searching_albums) {
                        continue;
                    }
                    let expanded = searching_albums || self.artist_album_view != ArtistAlbumView::Collapsed && self
                        .focused_artist
                        .as_ref()
                        .is_some_and(|focused| focused.eq_ignore_ascii_case(artist));
                    rows.push(LibraryRow {
                        key: artist.clone(),
                        primary: artist.clone(),
                        secondary: format!("( {album_count} Albums )"),
                        status: self
                            .artist_classification_statuses
                            .get(&artist_projection_identity(artist))
                            .cloned()
                            .unwrap_or_default(),
                        artwork_path: self.artist_artwork_path(artist).to_owned(),
                        kind: "artist".to_string(),
                        depth: 0,
                        expanded,
                        selected: artist_album_indices
                            .iter()
                            .any(|index| self.albums[*index].selected),
                        eligible: artist_album_indices
                            .iter()
                            .any(|index| self.albums[*index].eligible_by_default()),
                        album_count,
                    });
                    if expanded {
                        rows.extend(visible.into_iter().map(|index| {
                            self.album_row(&self.albums[index], "album-child", 1, false)
                        }));
                    }
                }
                rows
            }
            LibraryView::Albums if self.category_paths_configured => {
                let visible = self
                    .albums
                    .iter()
                    .enumerate()
                    .filter(|(index, _)| self.album_visible(*index, &artists))
                    .map(|(_, album)| album)
                    .collect::<Vec<_>>();
                let categories = [
                    ("various-artists", "Various Artists"),
                    ("soundtracks", "Soundtracks"),
                    ("misc-undefined", "Miscellaneous Undefined"),
                ];
                let mut rows = Vec::new();
                for (key, label) in categories {
                    let mut members = visible
                        .iter()
                        .copied()
                        .filter(|album| match key {
                            "various-artists" => {
                                self.album_library_group(album) == AlbumLibraryGroup::VariousArtists
                            }
                            "soundtracks" => {
                                self.album_library_group(album) == AlbumLibraryGroup::Soundtracks
                            }
                            _ => {
                                self.album_library_group(album) == AlbumLibraryGroup::MiscUndefined
                            }
                        })
                        .collect::<Vec<_>>();
                    members.sort_by(|left, right| {
                        compare_media_names(&left.snapshot.title, &right.snapshot.title)
                            .then_with(|| compare_media_names(&left.snapshot.album_key, &right.snapshot.album_key))
                    });
                    let searching = !self.album_filter.trim().is_empty() || !self.artist_filter.trim().is_empty();
                    if searching && members.is_empty() {
                        continue;
                    }
                    let expanded = searching || self
                        .expanded_library_category
                        .as_deref()
                        .is_some_and(|value| value == key);
                    rows.push(LibraryRow {
                        key: format!("category:{key}"),
                        primary: label.to_string(),
                        secondary: format!("{} Albums", members.len()),
                        status: "All".to_string(),
                        artwork_path: String::new(),
                        kind: "album-category".to_string(),
                        depth: 0,
                        expanded,
                        selected: false,
                        eligible: !members.is_empty(),
                        album_count: members.len(),
                    });
                    if !expanded {
                        continue;
                    }
                    rows.extend(
                        members
                            .into_iter()
                            .map(|album| self.album_row(album, "album", 1, false)),
                    );
                }
                rows
            }
            LibraryView::Albums | LibraryView::Folders => self
                .albums
                .iter()
                .enumerate()
                .filter(|(index, _)| self.album_visible(*index, &artists))
                .map(|(_, album)| {
                    if self.view == LibraryView::Albums {
                        self.album_row(album, "album", 0, false)
                    } else {
                        LibraryRow {
                            key: album.snapshot.album_key.clone(),
                            primary: album.snapshot.path.clone(),
                            secondary: format!(
                                "{} · {}",
                                album.snapshot.artist, album.snapshot.title
                            ),
                            status: album.state.label().to_string(),
                            artwork_path: self
                                .album_artwork_paths
                                .get(&album.snapshot.album_key.to_ascii_lowercase())
                                .cloned()
                                .unwrap_or_default(),
                            kind: "folder".to_string(),
                            depth: 0,
                            expanded: false,
                            selected: album.selected,
                            eligible: album.eligible_by_default()
                                || album.state == AlbumState::Processed,
                            album_count: 1,
                        }
                    }
                })
                .collect(),
        }
    }

    pub fn artist_inventory_count(&self) -> usize {
        if let Some(count) = self
            .artist_projection_cache
            .borrow()
            .as_ref()
            .map(BTreeMap::len)
        {
            return count;
        }
        self.artists().len()
    }

    /// Complete V/A OST inventory across every category, independent of the
    /// currently expanded category and active text/status filters.
    pub fn va_ost_album_inventory_count(&self) -> usize {
        self.albums
            .iter()
            .filter(|album| {
                matches!(
                    self.album_library_group(album),
                    AlbumLibraryGroup::VariousArtists
                        | AlbumLibraryGroup::Soundtracks
                        | AlbumLibraryGroup::MiscUndefined
                )
            })
            .count()
    }

    /// Complete Curated/Fallback Album inventory, independent of the active
    /// track status and text filters.
    pub fn fallback_album_inventory_count(&self) -> usize {
        self.albums
            .iter()
            .filter(|album| self.is_curated_fallback(album))
            .count()
    }

    /// Albums presented inside Artist Overview. `appearance_keys` adds albums
    /// in which Navidrome tags the focused artist on a song even when the
    /// album artist is Various Artists. A path-defined Curated/Fallback album
    /// with a matching artist track is always visible here, regardless of
    /// Library Status. Show All bypasses Library Status for the remaining
    /// albums, never the selected artist scope.
    pub fn artist_overview_album_indices(
        &self,
        appearance_keys: &BTreeSet<String>,
        show_all: bool,
    ) -> Vec<usize> {
        let Some(artist) = self.focused_artist.as_deref() else {
            return Vec::new();
        };
        let cached = self.cache_overview_scope.then(|| {
            self.overview_scope_cache.borrow().iter().find(|scope| {
                scope.artist == artist && scope.inventory == self.artist_inventory_revision
                    && scope.appearances == *appearance_keys
            }).map(|scope| scope.rows.clone())
        }).flatten();
        let rows = cached.unwrap_or_else(|| {
            let rows = self.artist_overview_scope(artist, appearance_keys);
            if self.cache_overview_scope {
                let mut cache = self.overview_scope_cache.borrow_mut();
                cache.retain(|scope| scope.inventory == self.artist_inventory_revision && scope.artist != artist);
                if cache.len() >= 32 {
                    cache.remove(0);
                }
                cache.push(OverviewScope {
                    artist: artist.into(),
                    inventory: self.artist_inventory_revision,
                    appearances: appearance_keys.clone(),
                    rows: rows.clone(),
                });
            }
            rows
        });
        let mut result = rows.into_iter().filter_map(|(index, fallback_appearance)| {
            let album = self.albums.get(index)?;
            (fallback_appearance || show_all || self.album_matches_active_filter(album)).then_some(index)
        }).collect::<Vec<_>>();
        result.sort_by_cached_key(|index| {
            let row = &self.albums[*index].snapshot;
            (std::cmp::Reverse(release_year_number(&row.release_year)), row.title.to_ascii_lowercase())
        });
        result
    }

    fn artist_overview_scope(&self, artist: &str, appearance_keys: &BTreeSet<String>) -> Vec<(usize, bool)> {
        if self.navidrome_directory.is_some() {
            return self.artist_indices(artist).into_iter()
                .map(|i| (i, self.is_curated_fallback(&self.albums[i]))).collect();
        }
        let lookups = self.artist_presentation_lookups();
        let aliases = &lookups.aliases;
        let artist_identity = Self::presentation_identity(aliases, artist);
        let projected_appearance_keys = self
            .artist_appearance_album_keys
            .iter()
            .filter(|(name, _)| Self::presentation_identity(aliases, name) == artist_identity)
            .flat_map(|(_, keys)| keys.iter().cloned())
            .collect::<BTreeSet<_>>();
        let projected_indices = self
            .artist_indices(artist)
            .into_iter()
            .collect::<HashSet<_>>();
        self
            .albums
            .iter()
            .enumerate()
            .filter_map(|(index, album)| {
                let album_key = album.snapshot.album_key.to_ascii_lowercase();
                let appearance = appearance_keys.contains(&album_key)
                    || projected_appearance_keys.contains(&album_key);
                let matching_fallback_track = self.is_curated_fallback(album)
                    && album
                        .snapshot
                        .compilation_tracks
                        .iter()
                        .any(|track| Self::track_matches_artist_in_album(album, track, artist));
                let fallback_appearance =
                    self.is_curated_fallback(album) && (appearance || matching_fallback_track);
                let in_artist_scope =
                    projected_indices.contains(&index) || appearance || matching_fallback_track;
                in_artist_scope.then_some((index, fallback_appearance))
            })
            .collect()
    }

    pub fn fallback_album_thumbnail_path<'a>(&'a self, album: &'a AlbumEntry) -> Option<&'a str> {
        let folder = album.snapshot.path.replace('\\', "/");
        let static_folder_cover = |value: &&str| {
            let path = Path::new(value);
            path.extension()
                .and_then(|value| value.to_str())
                .is_some_and(|extension| {
                    matches!(extension.to_ascii_lowercase().as_str(), "jpg" | "jpeg" | "png")
                })
                && path.parent().is_some_and(|parent| {
                    parent.to_string_lossy().replace('\\', "/")
                        .eq_ignore_ascii_case(folder.trim_end_matches('/'))
                })
        };
        self.album_artwork_paths
            .get(&album.snapshot.album_key.to_ascii_lowercase())
            .map(String::as_str)
            .filter(static_folder_cover)
            .or_else(|| Some(album.snapshot.cover_path.as_str()).filter(static_folder_cover))
    }

    pub fn album_thumbnail_path<'a>(&'a self, album: &'a AlbumEntry) -> &'a str {
        if self.is_curated_fallback(album) {
            return self.fallback_album_thumbnail_path(album).unwrap_or_default();
        }
        self.album_artwork_paths
            .get(&album.snapshot.album_key.to_ascii_lowercase())
            .filter(|path| !path.trim().is_empty())
            .map(String::as_str)
            .unwrap_or(&album.snapshot.cover_path)
    }

    fn album_row(
        &self,
        album: &AlbumEntry,
        kind: &str,
        depth: usize,
        expanded: bool,
    ) -> LibraryRow {
        LibraryRow {
            key: album.snapshot.album_key.clone(),
            primary: album.snapshot.title.clone(),
            secondary: if kind == "album-child" {
                format!(
                    "({} track{})",
                    album.snapshot.track_count,
                    if album.snapshot.track_count == 1 {
                        ""
                    } else {
                        "s"
                    }
                )
            } else {
                album.snapshot.artist.clone()
            },
            status: album.state.label().to_string(),
            artwork_path: self.album_thumbnail_path(album).to_owned(),
            kind: kind.to_string(),
            depth,
            expanded,
            selected: album.selected,
            eligible: album.eligible_by_default() || album.state == AlbumState::Processed,
            album_count: 1,
        }
    }

    /// One row per Album without MusicBrainz Album authority for the Fallback
    /// tab. Compilation remains relevant only to the optional embedded-art
    /// track list. Tracks stay hidden until their owning Album is focused.
    pub fn fallback_album_rows(&self) -> Vec<LibraryRow> {
        let artists = self.artists();
        let mut seen = BTreeSet::new();
        let mut albums =
            self.albums
                .iter()
                .enumerate()
                .filter(|(index, album)| {
                    self.is_curated_fallback(album)
                        && (self.album_visible(*index, &artists)
                            || (self
                                .completed_fallback_return_key
                                .as_deref()
                                .is_some_and(|key| {
                                    key.eq_ignore_ascii_case(&album.snapshot.album_key)
                                })
                                && self.focused_album_key.as_deref().is_some_and(|key| {
                                    key.eq_ignore_ascii_case(&album.snapshot.album_key)
                                })))
                        && seen.insert(album.snapshot.album_key.to_ascii_lowercase())
                })
                .map(|(_, album)| {
                    let expanded = self.focused_album_key.as_ref().is_some_and(|focused| {
                        focused.eq_ignore_ascii_case(&album.snapshot.album_key)
                    });
                    let mut row = self.album_row(album, "fallback-album", 0, expanded);
                    // Fallback is Album-owned presentation. Do not leak the first
                    // track performer into the Album file list; match WebGUI's
                    // canonical synthetic Album owner instead.
                    row.secondary = "Various Artists".to_string();
                    (self.album_library_group(album) == AlbumLibraryGroup::MiscCurated, row)
                })
                .collect::<Vec<_>>();
        albums.sort_by(|(left_misc, left), (right_misc, right)| {
            right_misc.cmp(left_misc)
                .then_with(|| compare_media_names(&left.primary, &right.primary))
                .then_with(|| compare_media_names(&left.key, &right.key))
        });
        let misc_count = albums.partition_point(|(misc, _)| *misc);
        let mut rows: Vec<_> = albums.into_iter().map(|(_, row)| row).collect();
        if misc_count > 0 {
            let regular_count = rows.len() - misc_count;
            if regular_count > 0 {
                rows.insert(misc_count, Self::fallback_category_row(AlbumLibraryGroup::Fallback, regular_count));
            }
            rows.insert(0, Self::fallback_category_row(AlbumLibraryGroup::MiscCurated, misc_count));
        }
        rows
    }

    fn fallback_category_row(group: AlbumLibraryGroup, album_count: usize) -> LibraryRow {
        let units = if album_count == 1 { "Album" } else { "Albums" };
        LibraryRow {
            key: format!("subcategory:{}", group.category_key()),
            primary: group.category_label().to_string(),
            secondary: format!("{album_count} {units}"),
            status: "All".to_string(),
            artwork_path: String::new(),
            kind: "album-subcategory".to_string(),
            depth: 0,
            expanded: false,
            selected: false,
            eligible: false,
            album_count,
        }
    }

    pub fn set_view(&mut self, view: LibraryView) {
        let previous = self.album_search_slot();
        self.view = view;
        self.switch_album_search(previous);
    }

    fn album_search_slot(&self) -> usize {
        if self.show_tracks { 2 } else if self.view == LibraryView::Artists { 0 } else { 1 }
    }

    fn switch_album_search(&mut self, previous: usize) {
        let next = self.album_search_slot();
        if previous != next {
            self.album_searches[previous] = std::mem::take(&mut self.album_filter);
            self.album_filter = std::mem::take(&mut self.album_searches[next]);
        }
    }

    pub fn restore_album_searches(&mut self, previous: &Self) {
        self.album_searches = previous.album_searches.clone();
        self.album_searches[previous.album_search_slot()] = previous.album_filter.clone();
        let active = self.album_search_slot();
        self.album_filter = std::mem::take(&mut self.album_searches[active]);
    }

    /// Switches between the three top-level library tabs.
    ///
    /// Artist drill-down uses `set_view` directly so its focused artist remains
    /// in scope. A user clicking Artists, Albums, or Folders expects the full
    /// top-level model, so that explicit navigation must clear the drill-down.
    pub fn set_top_level_view(&mut self, view: LibraryView) {
        self.clear_artist_scope();
        self.focused_album_key = None;
        self.completed_fallback_return_key = None;
        self.expanded_library_category = None;
        self.set_view(view);
    }

    pub fn toggle_library_category(&mut self, key: &str) -> bool {
        let Some(category) = key.strip_prefix("category:") else {
            return false;
        };
        if !matches!(
            category,
            "various-artists" | "soundtracks" | "misc-undefined"
        ) {
            return false;
        }
        if self
            .expanded_library_category
            .as_deref()
            .is_some_and(|expanded| expanded == category)
        {
            self.expanded_library_category = None;
        } else {
            self.expanded_library_category = Some(category.to_string());
        }
        true
    }

    pub fn set_text_filter(&mut self, value: impl Into<String>) {
        self.completed_fallback_return_key = None;
        self.text_filter = value.into();
    }

    pub fn set_artist_filter(&mut self, value: impl Into<String>) {
        self.completed_fallback_return_key = None;
        self.artist_filter = value.into();
    }

    pub fn set_album_filter(&mut self, value: impl Into<String>) {
        self.completed_fallback_return_key = None;
        self.album_filter = value.into();
    }

    pub fn set_status_filter(&mut self, value: StatusFilter) {
        self.completed_fallback_return_key = None;
        self.status_filter = value;
        self.status_filters = if value == StatusFilter::All {
            all_status_filters()
        } else {
            [value].into_iter().collect()
        };
    }

    pub fn set_status_filters(&mut self, values: impl IntoIterator<Item = StatusFilter>) {
        self.completed_fallback_return_key = None;
        self.status_filters = values.into_iter().collect();
        if self.status_filters.remove(&StatusFilter::All) && self.status_filters.is_empty() {
            self.status_filters = all_status_filters();
        }
        self.status_filter = StatusFilter::All;
    }

    pub fn toggle_status_filter(&mut self, value: StatusFilter) {
        self.completed_fallback_return_key = None;
        if value == StatusFilter::All {
            self.status_filters = all_status_filters();
        } else if self.status_filters.remove(&value) {
            if self.status_filters.len() == 1 {
                // Unprocessed is a heading count, so it cannot stand in for a
                // selected status when every visible filter is switched off.
                self.status_filters.remove(&StatusFilter::Unprocessed);
            }
        } else {
            self.status_filters
                .extend([value, StatusFilter::Unprocessed]);
        }
        self.status_filter = StatusFilter::All;
    }

    pub fn status_filter_enabled(&self, value: StatusFilter) -> bool {
        if value == StatusFilter::All {
            self.status_filters == all_status_filters()
        } else {
            self.status_filters.contains(&value)
        }
    }

    pub fn status_count(&self, value: StatusFilter) -> usize {
        if !self.show_tracks && self.view == LibraryView::Artists {
            let artists = self.artists();
            let artist_album_indices = artists
                .iter()
                .map(|(artist, indices)| (artist, self.artist_album_indices(indices)))
                .filter(|(_, indices)| !indices.is_empty())
                .collect::<Vec<_>>();
            return if value == StatusFilter::All {
                artist_album_indices.len()
            } else {
                artist_album_indices
                    .iter()
                    .filter(|(artist, indices)| self.artist_matches_filter(artist, indices, value))
                    .count()
            };
        }

        if self.show_tracks {
            return self
                .albums
                .iter()
                .filter(|album| self.is_curated_fallback(album))
                .map(|album| Self::fallback_track_count_for_filter(album, value))
                .sum();
        }

        self.albums
            .iter()
            .filter(|album| value == StatusFilter::All || Self::album_matches_filter(album, value))
            .count()
    }

    /// Count only the item currently being reviewed in the Media Filter.
    /// The library-wide count remains available to scan and reporting code.
    pub fn focused_status_count(&self, value: StatusFilter) -> usize {
        if self.show_tracks {
            return self
                .focused_album_key
                .as_deref()
                .and_then(|key| {
                    self.albums.iter().find(|album| {
                        album.snapshot.album_key.eq_ignore_ascii_case(key)
                            && self.is_curated_fallback(album)
                    })
                })
                .map_or(0, |album| {
                    Self::fallback_track_count_for_filter(album, value)
                });
        }
        if let Some(album_key) = self.focused_album_key.as_deref() {
            return self
                .albums
                .iter()
                .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
                .map_or(0, |album| {
                    usize::from(
                        value == StatusFilter::All || Self::album_matches_filter(album, value),
                    )
                });
        }
        if self.view == LibraryView::Artists {
            let Some(artist) = self.focused_artist.as_deref() else {
                return 0;
            };
            let indices = self.artist_indices(artist);
            return usize::from(
                !indices.is_empty()
                    && (value == StatusFilter::All
                        || self.artist_matches_filter(artist, &indices, value)),
            );
        }
        0
    }

    /// Count mutually exclusive Album states for the currently selected
    /// Artist. Albums and Fallback views intentionally report zero here: the
    /// panel is an Artist-state summary, not a library-wide total.
    pub fn focused_status_count_from_index(
        &self,
        value: StatusFilter,
    ) -> usize {
        if self.show_tracks || self.view != LibraryView::Artists {
            return 0;
        }
        let Some(artist) = self.focused_artist.as_deref() else {
            return 0;
        };
        let indices = self.artist_album_indices(&self.artist_indices(artist));
        if indices.is_empty() {
            return 0;
        }
        let local = indices
            .iter()
            .map(|index| &self.albums[*index])
            .collect::<Vec<_>>();
        match value {
            StatusFilter::All => indices.len(),
            StatusFilter::Unprocessed => local
                .iter()
                .filter(|album| album.state == AlbumState::New)
                .count(),
            StatusFilter::Incomplete => local
                .iter()
                .filter(|album| album.state == AlbumState::Incomplete)
                .count(),
            StatusFilter::Processed => local
                .iter()
                .filter(|album| album.state == AlbumState::Processed)
                .count(),
            StatusFilter::Bypassed => local
                .iter()
                .filter(|album| album.state == AlbumState::Bypassed)
                .count(),
            StatusFilter::PartialTimeout => local
                .iter()
                .filter(|album| album.state == AlbumState::TimeoutActive)
                .count(),
            // The presentation layer refines processed Albums using the
            // embedded-thumbnail validation cache before showing this row.
            StatusFilter::ArtistComplete => 0,
        }
    }

    pub fn state_scope_label(&self) -> &'static str {
        if self.show_tracks {
            "Fallback"
        } else if self.view == LibraryView::Artists && self.focused_artist.is_some() {
            "Artist"
        } else if self.focused_album_key.is_some() {
            "Album"
        } else {
            match self.view {
                LibraryView::Artists => "Artists",
                LibraryView::Albums => "V/A OST",
                LibraryView::Folders => "Folders",
            }
        }
    }

    pub fn status_label(&self, value: StatusFilter) -> String {
        match value {
            StatusFilter::ArtistComplete => "Albums Complete".to_string(),
            _ => value.label().to_string(),
        }
    }

    pub fn embedded_art_track_count(&self) -> usize {
        self.albums
            .iter()
            .flat_map(|album| album.snapshot.compilation_tracks.iter())
            .filter(|track| track.embedded_artwork_recorded)
            .count()
    }

    pub fn set_show_tracks(&mut self, enabled: bool) {
        if enabled && !self.show_tracks {
            self.set_top_level_view(LibraryView::Artists);
        }
        let previous = self.album_search_slot();
        self.show_tracks = enabled;
        self.switch_album_search(previous);
        if !enabled {
            self.completed_fallback_return_key = None;
        }
    }

    pub fn artist_artwork_path(&self, artist: &str) -> &str {
        let key = artist.trim().to_ascii_lowercase();
        if self.artist_art_presence.get(&artist_projection_identity(artist)) == Some(&true)
            && !self.saved_artist_artwork.contains(&key)
        {
            return "";
        }
        self.artist_artwork_paths.get(&key).map_or("", String::as_str)
    }

    pub fn set_artist_artwork_path(&mut self, artist: &str, path: &Path) {
        let key = artist.trim().to_ascii_lowercase();
        if !key.is_empty() && !path.as_os_str().is_empty()
            && !self.saved_artist_artwork.contains(&key)
        {
            self.artist_artwork_paths.insert(key, path.to_string_lossy().into_owned());
        }
    }

    pub fn set_saved_artist_artwork_path(&mut self, artist: &str, path: &Path) {
        let key = artist.trim().to_ascii_lowercase();
        if !key.is_empty() && !path.as_os_str().is_empty() {
            self.saved_artist_artwork.insert(key.clone());
            self.artist_artwork_paths.insert(key, path.to_string_lossy().into_owned());
        }
    }

    pub fn set_artist_art_presence(&mut self, artist: &str, present: bool) -> bool {
        let identity = artist_projection_identity(artist);
        let changed = self.artist_art_presence.insert(identity.clone(), present) != Some(present);
        if changed {
            if !present {
                let key = artist.trim().to_ascii_lowercase();
                if self.saved_artist_artwork.remove(&key) {
                    self.artist_artwork_paths.remove(&key);
                }
            }
            self.artist_classification_index
                .dirty_artists
                .insert(identity);
        }
        changed
    }

    pub fn mark_album_classification_evidence(&mut self, album_index: usize) {
        self.note_catalog_evidence_changed();
        self.artist_classification_index
            .dirty_album_paths
            .insert(self.albums[album_index].snapshot.path.to_lowercase());
    }

    pub fn note_catalog_evidence_changed(&mut self) {
        self.catalog_evidence_revision = self.catalog_evidence_revision.wrapping_add(1);
    }

    pub(crate) fn catalog_publication_revision(&self) -> (u64, u64) {
        (
            self.artist_inventory_revision,
            self.catalog_evidence_revision,
        )
    }

    pub fn set_album_artwork_path(&mut self, album_key: &str, path: &Path) {
        if !album_key.trim().is_empty() && !path.as_os_str().is_empty() {
            self.album_artwork_paths.insert(
                album_key.trim().to_ascii_lowercase(),
                path.to_string_lossy().into_owned(),
            );
        }
    }

    pub fn set_artist_navidrome_id(&mut self, artist: &str, id: &str) {
        if !artist.trim().is_empty() && !id.trim().is_empty() {
            self.artist_navidrome_ids
                .insert(artist.trim().to_ascii_lowercase(), id.trim().to_string());
        }
    }

    pub fn focused_album_is_bypassed(&self) -> bool {
        self.focused_album_key.as_ref().is_some_and(|focused| {
            self.albums.iter().any(|album| {
                album.snapshot.album_key.eq_ignore_ascii_case(focused)
                    && album.state == AlbumState::Bypassed
            })
        })
    }

    pub fn clear_artist_scope(&mut self) {
        self.focused_artist = None;
    }

    pub fn toggle_artist_scope(&mut self, artist: &str) -> bool {
        let canonical = self
            .artists()
            .into_keys()
            .find(|name| name.eq_ignore_ascii_case(artist));
        let Some(canonical) = canonical else {
            return false;
        };
        if self.artist_album_view == ArtistAlbumView::Collapsed {
            self.artist_album_view = ArtistAlbumView::Expanded;
            self.focused_artist = Some(canonical);
        } else if self
            .focused_artist
            .as_ref()
            .is_some_and(|focused| focused.eq_ignore_ascii_case(artist))
        {
            self.focused_artist = None;
        } else {
            self.focused_artist = Some(canonical);
        }
        true
    }

    pub fn focus_album(&mut self, key: &str) -> bool {
        let Some(album) = self
            .albums
            .iter()
            .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(key))
        else {
            return false;
        };
        if self
            .completed_fallback_return_key
            .as_deref()
            .is_some_and(|completed| !completed.eq_ignore_ascii_case(key))
        {
            self.completed_fallback_return_key = None;
        }
        self.focused_album_key = Some(album.snapshot.album_key.clone());
        true
    }

    pub fn focus_artist(&mut self, artist: &str) -> bool {
        let lookups = self.artist_presentation_lookups();
        let aliases = &lookups.aliases;
        let identity = Self::presentation_identity(aliases, artist);
        let canonical = self
            .artists()
            .into_keys()
            .find(|name| Self::presentation_identity(aliases, name) == identity);
        let Some(canonical) = canonical else {
            return false;
        };
        if self
            .focused_artist
            .as_deref()
            .is_some_and(|focused| focused != canonical)
        {
            self.selection_epoch = self.selection_epoch.wrapping_add(1);
        }
        self.focused_artist = Some(canonical);
        true
    }

    pub fn toggle_fallback_album_focus(&mut self, key: &str) -> bool {
        self.completed_fallback_return_key = None;
        let Some(album) = self
            .albums
            .iter()
            .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(key))
        else {
            return false;
        };
        if !self.is_curated_fallback(album) {
            return false;
        }
        self.selection_epoch = self.selection_epoch.wrapping_add(1);
        if self
            .focused_album_key
            .as_ref()
            .is_some_and(|focused| focused.eq_ignore_ascii_case(&album.snapshot.album_key))
        {
            self.focused_album_key = None;
        } else {
            self.focused_album_key = Some(album.snapshot.album_key.clone());
        }
        true
    }

    pub fn fallback_track_hydration_request(
        &self,
        key: &str,
    ) -> Option<(String, String, Vec<MediaTrackSnapshot>)> {
        let album = self.albums.iter().find(|album| {
            album.snapshot.album_key.eq_ignore_ascii_case(key)
                && self.is_curated_fallback(album)
                && self
                    .focused_album_key
                    .as_ref()
                    .is_some_and(|focused| focused.eq_ignore_ascii_case(&album.snapshot.album_key))
        })?;
        // Re-read a focused fallback folder every time it is expanded. Some
        // older snapshots have a zero/stale track_count or only the tracks
        // already present in the completion ledger; treating that cache as a
        // complete list leaves the album visibly expanded with no rows.
        Some((
            album.snapshot.album_key.clone(),
            album.snapshot.path.clone(),
            album.snapshot.compilation_tracks.clone(),
        ))
    }

    pub fn replace_fallback_tracks(&mut self, key: &str, tracks: Vec<MediaTrackSnapshot>) -> bool {
        let Some(index) = self.albums.iter().position(|album| {
            album.snapshot.album_key.eq_ignore_ascii_case(key) && self.is_curated_fallback(album)
        }) else {
            return false;
        };
        let album = &mut self.albums[index];
        let completed = album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| track.embedded_artwork_recorded)
            .map(|track| track.path.to_ascii_lowercase())
            .collect::<BTreeSet<_>>();
        album.snapshot.compilation_tracks = tracks
            .into_iter()
            .map(|mut track| {
                track.embedded_artwork_recorded |=
                    completed.contains(&track.path.to_ascii_lowercase());
                track
            })
            .collect();
        album.snapshot.track_count = album.snapshot.compilation_tracks.len() as i64;
        album.snapshot.compilation_completed_tracks = album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| track.embedded_artwork_recorded)
            .count() as i64;
        self.mark_album_classification_evidence(index);
        self.fallback_track_identity_cache
            .borrow_mut()
            .remove(&key.to_ascii_lowercase());
        self.fallback_track_progress_cache
            .borrow_mut()
            .remove(&key.to_ascii_lowercase());
        self.overview_scope_cache.borrow_mut().clear();
        true
    }

    pub fn toggle_row(&mut self, key: &str, include_bypassed: bool) -> SelectionResult {
        match self.view {
            LibraryView::Artists => self.toggle_artist(key, include_bypassed),
            LibraryView::Albums | LibraryView::Folders => self.toggle_album(key, include_bypassed),
        }
    }

    pub fn toggle_artist(&mut self, artist: &str, include_bypassed: bool) -> SelectionResult {
        self.selection_epoch = self.selection_epoch.wrapping_add(1);
        let indices = self.artist_indices(artist);
        if indices.is_empty() {
            return SelectionResult::NotFound;
        }
        self.focused_artist = self
            .artists()
            .into_keys()
            .find(|name| name.eq_ignore_ascii_case(artist));
        let selected = !indices.iter().any(|index| self.albums[*index].selected);
        self.artist_run_scope_active = selected;
        let deselected_track_paths = if selected {
            Vec::new()
        } else {
            indices
                .iter()
                .flat_map(|index| self.albums[*index].snapshot.compilation_tracks.iter())
                .map(|track| track.path.to_ascii_lowercase())
                .collect::<Vec<_>>()
        };
        for index in indices {
            let album = &mut self.albums[index];
            if !selected {
                album.selected = false;
                album.bypass_override = false;
            } else if !album.snapshot.album_mbid.trim().is_empty()
                && matches!(album.state, AlbumState::New | AlbumState::Incomplete)
            {
                album.selected = true;
                album.bypass_override = album.state == AlbumState::Bypassed
                    && album.compilation_track_artwork_pending();
            } else if album.state == AlbumState::Bypassed
                && include_bypassed
                && !album.snapshot.album_mbid.trim().is_empty()
            {
                album.selected = true;
                album.bypass_override = true;
            }
        }
        if !deselected_track_paths.is_empty() {
            self.selected_compilation_track_paths
                .retain(|path| !deselected_track_paths.contains(path));
        }
        SelectionResult::Changed
    }

    pub fn toggle_album(&mut self, key: &str, include_bypassed: bool) -> SelectionResult {
        self.selection_epoch = self.selection_epoch.wrapping_add(1);
        self.artist_run_scope_active = false;
        if !self.selected_compilation_track_paths.is_empty()
            && self
                .focused_album_key
                .as_deref()
                .is_some_and(|focused| !focused.eq_ignore_ascii_case(key))
        {
            // A COMP batch is exclusive. Choosing a different Album aborts its
            // remaining tracks, without changing their persisted completion.
            self.select_none();
        }
        let Some(album) = self
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(key))
        else {
            return SelectionResult::NotFound;
        };
        self.focused_album_key = Some(album.snapshot.album_key.clone());
        let track_paths = album
            .snapshot
            .compilation_tracks
            .iter()
            .map(|track| track.path.to_ascii_lowercase())
            .collect::<Vec<_>>();
        let had_selected_tracks = track_paths
            .iter()
            .any(|path| self.selected_compilation_track_paths.contains(path));
        if album.selected && !had_selected_tracks {
            album.selected = false;
            album.bypass_override = false;
            self.selected_compilation_track_paths
                .retain(|path| !track_paths.contains(path));
            return SelectionResult::Changed;
        }
        if had_selected_tracks {
            self.selected_compilation_track_paths
                .retain(|path| !track_paths.contains(path));
            album.selected = false;
            album.bypass_override = false;
        }
        match album.state {
            AlbumState::TimeoutActive => {
                SelectionResult::BlockedByTimeout(album.snapshot.title.clone())
            }
            AlbumState::Bypassed if !include_bypassed => {
                SelectionResult::NeedsBypassOverride(album.snapshot.title.clone())
            }
            AlbumState::Bypassed => {
                album.selected = true;
                album.bypass_override = true;
                SelectionResult::Changed
            }
            _ => {
                album.selected = true;
                SelectionResult::Changed
            }
        }
    }

    /// Replaces the current selection with one Album. Ordinary row clicks use
    /// this path; direct radio clicks continue to use `toggle_album` so they
    /// can deliberately build a multi-selection.
    pub fn select_album_exclusive(&mut self, key: &str, include_bypassed: bool) -> SelectionResult {
        let Some(index) = self
            .albums
            .iter()
            .position(|album| album.snapshot.album_key.eq_ignore_ascii_case(key))
        else {
            return SelectionResult::NotFound;
        };
        match self.albums[index].state {
            AlbumState::TimeoutActive => {
                return SelectionResult::BlockedByTimeout(
                    self.albums[index].snapshot.title.clone(),
                );
            }
            AlbumState::Bypassed if !include_bypassed => {
                return SelectionResult::NeedsBypassOverride(
                    self.albums[index].snapshot.title.clone(),
                );
            }
            _ => {}
        }
        if self
            .completed_fallback_return_key
            .as_deref()
            .is_some_and(|completed| !completed.eq_ignore_ascii_case(key))
        {
            self.completed_fallback_return_key = None;
        }
        self.select_none();
        let album = &mut self.albums[index];
        self.focused_album_key = Some(album.snapshot.album_key.clone());
        album.selected = true;
        album.bypass_override = album.state == AlbumState::Bypassed;
        SelectionResult::Changed
    }

    /// Replaces the current selection with every manually selectable Album for
    /// one Artist. Row activation is an explicit manual reprocessing action,
    /// so processed Albums remain selectable just as they are in Album view.
    /// Direct artist-radio clicks remain additive and default-eligible through
    /// `toggle_artist`.
    pub fn select_artist_exclusive(
        &mut self,
        artist: &str,
        include_bypassed: bool,
    ) -> SelectionResult {
        let indices = self.artist_indices(artist);
        if indices.is_empty() {
            return SelectionResult::NotFound;
        }
        self.select_none();
        self.artist_run_scope_active = true;
        self.focused_artist = self
            .artists()
            .into_keys()
            .find(|name| name.eq_ignore_ascii_case(artist));
        for index in indices {
            let album = &mut self.albums[index];
            match album.state {
                AlbumState::TimeoutActive => {}
                AlbumState::Bypassed if !include_bypassed => {}
                AlbumState::Bypassed => {
                    if !album.snapshot.album_mbid.trim().is_empty() {
                        album.selected = true;
                        album.bypass_override = true;
                    }
                }
                // Selecting an Artist selects all of their MBID-backed
                // albums. LAUNCH filters completed albums from this bulk
                // scope; an Album card remains an explicit reprocess action.
                _ => {
                    album.selected = !album.snapshot.album_mbid.trim().is_empty();
                }
            }
        }
        self.focused_album_key = None;
        SelectionResult::Changed
    }

    pub fn select_none(&mut self) {
        self.selection_epoch = self.selection_epoch.wrapping_add(1);
        self.artist_run_scope_active = false;
        for album in &mut self.albums {
            album.selected = false;
            album.bypass_override = false;
        }
        self.selected_compilation_track_paths.clear();
    }

    pub fn toggle_compilation_track(
        &mut self,
        album_key: &str,
        track_path: &str,
        include_bypassed: bool,
    ) -> SelectionResult {
        self.update_compilation_track_selection(album_key, track_path, include_bypassed, true)
    }

    /// Select a fallback track without exposing the model's toggle semantics
    /// to a file-list row. Repeated row clicks remain explicit reprocess
    /// requests instead of silently deselecting the current track.
    pub fn select_compilation_track(
        &mut self,
        album_key: &str,
        track_path: &str,
        include_bypassed: bool,
    ) -> SelectionResult {
        self.update_compilation_track_selection(album_key, track_path, include_bypassed, false)
    }

    fn update_compilation_track_selection(
        &mut self,
        album_key: &str,
        track_path: &str,
        include_bypassed: bool,
        toggle_if_selected: bool,
    ) -> SelectionResult {
        let Some(index) = self
            .albums
            .iter()
            .position(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
        else {
            return SelectionResult::NotFound;
        };
        let album = &self.albums[index];
        if !album
            .snapshot
            .compilation_tracks
            .iter()
            .any(|track| track.path.eq_ignore_ascii_case(track_path))
        {
            return SelectionResult::NotFound;
        }
        if !self.show_tracks
            && self.view == LibraryView::Artists
            && self.focused_artist.as_ref().is_some_and(|artist| {
                !album.snapshot.compilation_tracks.iter().any(|track| {
                    track.path.eq_ignore_ascii_case(track_path)
                        && Self::track_matches_artist_in_album(album, track, artist)
                })
            })
        {
            // Artist Overview is intentionally track-scoped for fallback
            // albums. Reject stale UI callbacks or cached rows belonging to a
            // different performer instead of searching MusicBrainz for the
            // wrong track.
            return SelectionResult::NotFound;
        }
        if album.state == AlbumState::TimeoutActive {
            return SelectionResult::BlockedByTimeout(album.snapshot.title.clone());
        }
        if album.state == AlbumState::Bypassed && !include_bypassed {
            return SelectionResult::NeedsBypassOverride(album.snapshot.title.clone());
        }
        let normalized = track_path.to_ascii_lowercase();
        let was_selected = self.selected_compilation_track_paths.contains(&normalized);
        let focused_album_key = album.snapshot.album_key.clone();

        if was_selected && toggle_if_selected {
            self.selection_epoch = self.selection_epoch.wrapping_add(1);
            self.selected_compilation_track_paths.remove(&normalized);
        } else if !was_selected {
            // A fallback track is a complete, track-scoped processing target.
            // Replace any Artist/Album selection that led the operator here so
            // a normal Artist-folder album cannot run first and overwrite the
            // compilation preview.
            self.select_none();
            self.selected_compilation_track_paths.insert(normalized);
        } else {
            // Treat another click on the active file row as a fresh explicit
            // review request while keeping the internal selection intact.
            self.selection_epoch = self.selection_epoch.wrapping_add(1);
        }
        self.focused_album_key = Some(focused_album_key);

        let album = &mut self.albums[index];
        let selected = album.snapshot.compilation_tracks.iter().any(|track| {
            self.selected_compilation_track_paths
                .contains(&track.path.to_ascii_lowercase())
        });
        album.selected = selected;
        album.bypass_override = selected && album.state == AlbumState::Bypassed;
        SelectionResult::Changed
    }

    /// Queue every fallback track belonging to the current report scope.
    /// LAUNCH COMP is an explicit reprocess command, so completed green tracks
    /// remain eligible; the Artist view still never includes another performer.
    pub fn select_pending_compilation_tracks(
        &mut self,
        album_key: &str,
        include_bypassed: bool,
    ) -> Result<usize, SelectionResult> {
        self.select_pending_compilation_tracks_excluding(
            album_key,
            include_bypassed,
            &HashSet::new(),
        )
    }

    pub fn select_pending_compilation_tracks_excluding(
        &mut self,
        album_key: &str,
        include_bypassed: bool,
        excluded_paths: &HashSet<String>,
    ) -> Result<usize, SelectionResult> {
        let Some(album) = self
            .albums
            .iter()
            .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
        else {
            return Err(SelectionResult::NotFound);
        };
        if !self.is_curated_fallback(album) && !album.snapshot.album_mbid.trim().is_empty() {
            return Err(SelectionResult::NotFound);
        }
        if album.state == AlbumState::TimeoutActive {
            return Err(SelectionResult::BlockedByTimeout(
                album.snapshot.title.clone(),
            ));
        }
        if album.state == AlbumState::Bypassed && !include_bypassed {
            return Err(SelectionResult::NeedsBypassOverride(
                album.snapshot.title.clone(),
            ));
        }
        let focused_artist = self.focused_artist.as_deref();
        let paths = album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| {
                self.show_tracks
                    || self.view != LibraryView::Artists
                    || focused_artist.is_none_or(|artist| {
                        Self::track_matches_artist_in_album(album, track, artist)
                    })
            })
            .map(|track| track.path.to_ascii_lowercase())
            .filter(|path| !excluded_paths.contains(path))
            .collect::<BTreeSet<_>>();
        let count = paths.len();
        if count == 0 {
            return Ok(0);
        }
        let focused_album_key = album.snapshot.album_key.clone();
        let bypass = album.state == AlbumState::Bypassed;
        self.select_none();
        self.selected_compilation_track_paths = paths;
        self.focused_album_key = Some(focused_album_key);
        let album = self
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
            .unwrap();
        album.selected = true;
        album.bypass_override = bypass;
        Ok(count)
    }

    pub fn select_all(&mut self) {
        self.select_none();
        for album in &mut self.albums {
            if album.eligible_by_default() {
                album.selected = true;
                album.bypass_override = album.state == AlbumState::Bypassed
                    && album.compilation_track_artwork_pending();
            }
        }
    }

    pub fn select_all_for_focused_artist(&mut self) -> Result<usize, String> {
        let artist = self
            .focused_artist
            .clone()
            .ok_or_else(|| "Select [ALL] requires an Artist.".to_string())?;
        let indices = self
            .artist_indices(&artist)
            .into_iter()
            .collect::<BTreeSet<_>>();
        self.select_none();
        for (index, album) in self.albums.iter_mut().enumerate() {
            if indices.contains(&index) && album.eligible_by_default() {
                album.selected = true;
                album.bypass_override = album.state == AlbumState::Bypassed
                    && album.compilation_track_artwork_pending();
            }
        }
        Ok(self.selected_count())
    }

    pub fn select_all_for_review(&mut self) -> usize {
        if self.show_tracks
            && let Some(album_key) = self.focused_album_key.clone()
        {
            // In the Fallback tab, Select All applies to the expanded album's
            // pending tracks. An album-level target would run once and close
            // the workspace instead of advancing through those tracks.
            return self
                .select_pending_compilation_tracks(&album_key, false)
                .unwrap_or(0);
        }
        let artists = self.artists();
        let focused_indices = self.focused_artist.as_deref().map(|artist| {
            self.artist_indices(artist)
                .into_iter()
                .collect::<BTreeSet<_>>()
        });
        let visible = self
            .albums
            .iter()
            .enumerate()
            .filter(|(index, album)| {
                self.album_is_in_active_review_view(album)
                    && self.album_matches_active_status(*index, &artists)
                    && (self.show_tracks
                        || focused_indices
                            .as_ref()
                            .is_none_or(|indices| indices.contains(index)))
            })
            .map(|(index, _)| index)
            .collect::<Vec<_>>();
        let explicit_artist_reprocess = self.view == LibraryView::Artists
            && self.focused_artist.is_some()
            && self.focused_album_key.is_none();
        self.select_none();
        if explicit_artist_reprocess {
            self.artist_run_scope_active = true;
        }
        for index in visible {
            let album = &mut self.albums[index];
            if album.eligible_by_default()
                || (explicit_artist_reprocess && !album.snapshot.album_mbid.trim().is_empty())
            {
                album.selected = true;
                album.bypass_override = album.state == AlbumState::Bypassed
                    && (explicit_artist_reprocess || album.compilation_track_artwork_pending());
            }
        }
        self.selected_count()
    }

    pub fn select_filtered(&mut self) {
        self.select_filtered_within(None);
    }

    fn select_filtered_within(&mut self, eligible: Option<&BTreeSet<String>>) {
        let artists = self.artists();
        let visible = self
            .albums
            .iter()
            .enumerate()
            .filter(|(index, album)| {
                self.album_is_in_active_review_view(album)
                    && self.album_visible(*index, &artists)
                    && eligible.is_none_or(|keys| keys.contains(&album.snapshot.album_key))
            })
            .map(|(index, _)| index)
            .collect::<BTreeSet<_>>();
        let explicit_artist_reprocess = self.view == LibraryView::Artists
            && self.focused_artist.is_some()
            && self.focused_album_key.is_none();
        self.select_none();
        if explicit_artist_reprocess {
            self.artist_run_scope_active = true;
        }
        for index in visible {
            let album = &mut self.albums[index];
            if matches!(
                album.state,
                AlbumState::New | AlbumState::Incomplete | AlbumState::Processed
            ) || album.compilation_track_artwork_pending()
                || (explicit_artist_reprocess && !album.snapshot.album_mbid.trim().is_empty())
            {
                album.selected = true;
                album.bypass_override = album.state == AlbumState::Bypassed
                    && (explicit_artist_reprocess || album.compilation_track_artwork_pending());
            }
        }
    }

    pub fn select_filtered_for_review(&mut self) -> Result<usize, String> {
        self.select_filtered_for_review_within(None)
    }

    pub fn select_filtered_for_review_within(
        &mut self,
        eligible: Option<&BTreeSet<String>>,
    ) -> Result<usize, String> {
        if self.text_filter.trim().is_empty()
            && self.artist_filter.trim().is_empty()
            && self.album_filter.trim().is_empty()
            && self.status_filters == all_status_filters()
            && !self.show_tracks
            && !(self.view == LibraryView::Artists && self.focused_artist.is_some())
            && eligible.is_none()
        {
            return Err(
                "Select [FILTERED] requires Artist, Album, Library Status, or Fallback scope."
                    .to_string(),
            );
        }
        self.select_filtered_within(eligible);
        Ok(self.selected_count())
    }

    pub fn queue(&self, scope: ScanScope) -> Vec<ScanTarget> {
        let mut queue = Vec::new();
        for album in self.albums.iter().filter(|album| match scope {
            ScanScope::Selected => album.selected && album.queue_eligible(),
            ScanScope::All => album.queue_eligible(),
        }) {
            let selected_tracks = album
                .snapshot
                .compilation_tracks
                .iter()
                .filter(|track| {
                    self.selected_compilation_track_paths
                        .contains(&track.path.to_ascii_lowercase())
                })
                .collect::<Vec<_>>();
            if selected_tracks.is_empty() {
                queue.push(ScanTarget {
                    album_key: album.snapshot.album_key.clone(),
                    artist: album.snapshot.artist.clone(),
                    album: album.snapshot.title.clone(),
                    path: album.snapshot.path.clone(),
                    compilation_track_path: None,
                    bypass_override: album.bypass_override,
                });
            } else {
                queue.extend(selected_tracks.into_iter().map(|track| ScanTarget {
                    album_key: album.snapshot.album_key.clone(),
                    artist: album.snapshot.artist.clone(),
                    album: album.snapshot.title.clone(),
                    path: album.snapshot.path.clone(),
                    compilation_track_path: Some(track.path.clone()),
                    bypass_override: album.bypass_override,
                }));
            }
        }
        queue
    }

    pub fn mark_target_completed(&mut self, target: &ScanTarget) {
        if let Some(track_path) = target.compilation_track_path.as_ref() {
            self.selected_compilation_track_paths
                .remove(&track_path.to_ascii_lowercase());
        }
        if let Some(album) = self.albums.iter_mut().find(|album| {
            album
                .snapshot
                .album_key
                .eq_ignore_ascii_case(&target.album_key)
        }) {
            let has_more_tracks = album.snapshot.compilation_tracks.iter().any(|track| {
                self.selected_compilation_track_paths
                    .contains(&track.path.to_ascii_lowercase())
            });
            album.selected = has_more_tracks;
            if !has_more_tracks {
                album.bypass_override = false;
            }
        }
    }

    pub(crate) fn catalog_projection_settings(&self) -> CatalogProjectionSettings {
        CatalogProjectionSettings {
            artist_separator_regex: self.artist_separator_regex.clone(),
            category_paths_configured: self.category_paths_configured,
            various_artist_path: self.various_artist_path.clone(),
            soundtracks_path: self.soundtracks_path.clone(),
            curated_compilations_path: self.curated_compilations_path.clone(),
        }
    }

    pub fn replace_snapshot(&mut self, snapshot: MediaSnapshot) -> Result<(), String> {
        let projection = self
            .catalog_projection_settings()
            .prepare_snapshot(snapshot)?;
        self.install_prepared_catalog(projection);
        Ok(())
    }

    pub(crate) fn install_prepared_catalog(&mut self, projection: PreparedCatalogProjection) {
        let PreparedCatalogProjection(mut refreshed) = projection;
        let prior_cover_paths = self
            .albums
            .iter()
            .map(|album| {
                (
                    album.snapshot.album_key.to_ascii_lowercase(),
                    album.snapshot.cover_path.clone(),
                )
            })
            .collect::<HashMap<_, _>>();
        let recorded_compilation_tracks = self
            .albums
            .iter()
            .flat_map(|album| album.snapshot.compilation_tracks.iter())
            .filter(|track| track.embedded_artwork_recorded)
            .map(|track| track.path.to_ascii_lowercase())
            .collect::<BTreeSet<_>>();
        let selected = self
            .albums
            .iter()
            .filter(|album| album.selected)
            .map(|album| {
                (
                    album.snapshot.album_key.to_ascii_lowercase(),
                    album.bypass_override,
                )
            })
            .collect::<HashMap<_, _>>();
        let view = self.view;
        let status_filter = self.status_filter;
        let status_filters = self.status_filters.clone();
        let text_filter = self.text_filter.clone();
        let artist_filter = self.artist_filter.clone();
        let album_filter = self.album_filter.clone();
        let show_tracks = self.show_tracks;
        let focused_artist = self.focused_artist.clone();
        let focused_album_key = self.focused_album_key.clone();
        let focused_artist_anchor = focused_artist.as_deref().and_then(|artist| {
            let indices = self.artist_indices(artist);
            indices
                .iter()
                .find_map(|index| {
                    let album = &self.albums[*index];
                    focused_album_key
                        .as_deref()
                        .is_some_and(|key| album.snapshot.album_key.eq_ignore_ascii_case(key))
                        .then(|| album.snapshot.album_key.clone())
                })
                .or_else(|| {
                    indices
                        .first()
                        .map(|index| self.albums[*index].snapshot.album_key.clone())
                })
        });
        let completed_fallback_return_key = self.completed_fallback_return_key.clone();
        let selected_compilation_track_paths = self.selected_compilation_track_paths.clone();
        let artist_run_scope_active = self.artist_run_scope_active;
        let selection_epoch = self.selection_epoch;
        let artist_inventory_revision = self.artist_inventory_revision;
        let artist_artwork_paths = self.artist_artwork_paths.clone();
        let album_artwork_paths = self.album_artwork_paths.clone();
        let artist_navidrome_ids = self.artist_navidrome_ids.clone();
        let expanded_library_category = self.expanded_library_category.clone();
        refreshed.view = view;
        refreshed.status_filter = status_filter;
        refreshed.status_filters = status_filters;
        refreshed.text_filter = text_filter;
        refreshed.artist_filter = artist_filter;
        refreshed.album_filter = album_filter;
        refreshed.album_searches = self.album_searches.clone();
        refreshed.show_tracks = show_tracks;
        let refreshed_artist = focused_artist.as_deref().and_then(|artist| {
            let refreshed_groups = refreshed.artists();
            let refreshed_aliases = &refreshed.artist_presentation_lookups().aliases;
            let presentation = Self::presentation_identity(refreshed_aliases, artist);
            refreshed_groups
                .keys()
                .find(|candidate| {
                    Self::presentation_identity(refreshed_aliases, candidate) == presentation
                })
                .cloned()
                .or_else(|| {
                    let key = focused_artist_anchor.as_deref()?;
                    let index = refreshed
                        .albums
                        .iter()
                        .position(|album| album.snapshot.album_key.eq_ignore_ascii_case(key))?;
                    refreshed_groups
                        .iter()
                        .find(|(_, indices)| indices.contains(&index))
                        .map(|(name, _)| name.clone())
                })
        });
        refreshed.focused_artist = refreshed_artist.clone();
        refreshed.artist_album_view = self.artist_album_view;
        refreshed.focused_album_key = focused_album_key;
        refreshed.completed_fallback_return_key = completed_fallback_return_key;
        refreshed.selected_compilation_track_paths = selected_compilation_track_paths;
        refreshed.artist_run_scope_active = artist_run_scope_active;
        refreshed.selection_epoch = selection_epoch;
        refreshed.artist_inventory_revision = artist_inventory_revision.wrapping_add(1);
        refreshed.catalog_evidence_revision = self.catalog_evidence_revision;
        refreshed.artist_artwork_paths = artist_artwork_paths;
        refreshed.saved_artist_artwork = self.saved_artist_artwork.clone();
        refreshed.artist_art_presence = self.artist_art_presence.clone();
        refreshed.album_artwork_paths = album_artwork_paths;
        refreshed.artist_navidrome_ids = artist_navidrome_ids;
        refreshed.expanded_library_category = expanded_library_category;
        if let (Some(old), Some(new)) = (focused_artist, refreshed_artist)
            && !old.eq_ignore_ascii_case(&new)
        {
            let old_key = old.trim().to_ascii_lowercase();
            let new_key = new.trim().to_ascii_lowercase();
            if let Some(path) = refreshed.artist_artwork_paths.remove(&old_key)
                && Path::new(&path).is_file()
            {
                if refreshed.saved_artist_artwork.remove(&old_key) {
                    refreshed.saved_artist_artwork.insert(new_key.clone());
                }
                refreshed.artist_artwork_paths.insert(new_key.clone(), path);
            }
            if let Some(id) = refreshed.artist_navidrome_ids.remove(&old_key) {
                refreshed.artist_navidrome_ids.insert(new_key, id);
            }
        }
        for album in &refreshed.albums {
            let key = album.snapshot.album_key.to_ascii_lowercase();
            let cover_changed = prior_cover_paths
                .get(&key)
                .is_none_or(|previous| previous != &album.snapshot.cover_path);
            if cover_changed && Path::new(&album.snapshot.cover_path).is_file() {
                refreshed
                    .album_artwork_paths
                    .insert(key, album.snapshot.cover_path.clone());
            }
        }
        for album in &mut refreshed.albums {
            for track in &mut album.snapshot.compilation_tracks {
                if recorded_compilation_tracks.contains(&track.path.to_ascii_lowercase()) {
                    track.embedded_artwork_recorded = true;
                }
            }
            if let Some(override_value) =
                selected.get(&album.snapshot.album_key.to_ascii_lowercase())
            {
                album.selected = true;
                album.bypass_override = *override_value;
            }
        }
        // Regular processing republishes the resident SQLite snapshot. Keep
        // the projection when membership and Album positions are unchanged.
        if self.artist_classification_index.inventory_revision == Some(artist_inventory_revision)
            && self.albums.len() == refreshed.albums.len()
            && self.albums.iter().zip(&refreshed.albums).all(|(old, new)| {
                old.snapshot.album_key == new.snapshot.album_key
                    && old.snapshot.path == new.snapshot.path
                    && self.catalog_album_category(old) == refreshed.catalog_album_category(new)
            })
            && self.artists() == refreshed.artists()
        {
            let mut index = std::mem::take(&mut self.artist_classification_index);
            index.inventory_revision = Some(refreshed.artist_inventory_revision);
            for (old, new) in self.albums.iter().zip(&refreshed.albums) {
                if old.state != new.state
                    || old.snapshot != new.snapshot
                {
                    index
                        .dirty_album_paths
                        .insert(new.snapshot.path.to_lowercase());
                }
            }
            refreshed.artist_classification_index = index;
            refreshed.artist_classification_statuses =
                std::mem::take(&mut self.artist_classification_statuses);
        }
        *self = refreshed;
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SourceState {
    pub name: String,
    pub enabled: bool,
    pub candidate_count: usize,
    pub artist_candidate_count: usize,
    pub cover_candidate_count: usize,
    pub status: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CandidateState {
    pub index: usize,
    pub source: String,
    pub dimensions: String,
    pub width: u32,
    pub height: u32,
    pub projected_width: u32,
    pub projected_height: u32,
    pub source_range_class: String,
    pub range_class: String,
    pub policy_status: String,
    pub policy_reason: String,
    pub image_type: String,
    pub cache_path: String,
    pub url: String,
    pub local_origin: String,
    pub acceptable: bool,
    pub strict_override_active: bool,
    pub upscaled: bool,
    pub approved: bool,
    pub recommended: bool,
    pub selected: bool,
}

impl CandidateState {
    pub fn is_local(&self) -> bool {
        self.source.eq_ignore_ascii_case("local")
            || self.source.eq_ignore_ascii_case("webpstill")
            || !self.local_origin.trim().is_empty()
    }

    pub fn is_rejected(&self) -> bool {
        self.policy_status.eq_ignore_ascii_case("reject") || !self.acceptable
    }

    pub fn is_upscalable(&self) -> bool {
        self.upscaled && self.acceptable && !self.is_rejected()
    }

    fn matches_artist_filter(&self, dimension: &str, key: &str) -> bool {
        match (dimension, key) {
            ("type", key) if key.eq_ignore_ascii_case("Other") => self.image_type == "ArtistBanner",
            ("type", "Local") => self.source.eq_ignore_ascii_case("local"),
            ("type", "Upscalable") => self.upscaled && self.acceptable,
            ("range", _) => self.range_class.eq_ignore_ascii_case(key),
            _ => self.matches_filter(dimension, key),
        }
    }

    fn matches_filter(&self, dimension: &str, key: &str) -> bool {
        match dimension {
            "source" => self.source.eq_ignore_ascii_case(key),
            "range" => {
                range_filter_matches(&self.source_range_class, key)
                    || range_filter_matches(&self.range_class, key)
            }
            "policy" if key.eq_ignore_ascii_case("Acceptable") => self.acceptable,
            "policy" if key.eq_ignore_ascii_case("Strict") => self.strict_override_active,
            "type" if key.eq_ignore_ascii_case("Recommended") => self.recommended,
            "type" if key.eq_ignore_ascii_case("Upscalable") => self.is_upscalable(),
            "type" if key.eq_ignore_ascii_case("Rejected") => self.is_rejected(),
            "type" if key.eq_ignore_ascii_case("Local") => self.is_local(),
            "type" if key.eq_ignore_ascii_case("Samples") => {
                self.source.eq_ignore_ascii_case("samples")
            }
            "type" => self.image_type.eq_ignore_ascii_case(key),
            _ => false,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CandidateFilterDisposition {
    Neutral,
    Included,
    Disregarded,
}

impl CandidateFilterDisposition {
    pub fn label(self) -> &'static str {
        match self {
            Self::Neutral => "Neutral",
            Self::Included => "Included",
            Self::Disregarded => "Disregarded",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct MusicBrainzAuthority {
    pub artist: String,
    pub album: String,
    pub recording_mbid: String,
    pub artist_mbids: String,
    pub release_mbid: String,
    pub release_title: String,
    pub release_artist: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MusicBrainzResult {
    pub index: usize,
    pub recording_mbid: String,
    pub verified_recording_id: bool,
    pub recording_title: String,
    pub recording_artist: String,
    pub score: u16,
    pub release_title: String,
    pub release_artist: String,
    pub release_date: String,
    pub release_class: String,
    pub country: String,
    pub resolution: String,
    pub release_mbid: String,
    pub release_group_mbid: String,
    pub release_group_title: String,
    pub url: String,
    pub current: bool,
    pub visited: bool,
}

impl MusicBrainzResult {
    pub fn is_linked_artwork(&self) -> bool {
        self.recording_mbid.is_empty() && self.score == 0
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MusicBrainzExistingArtwork {
    pub track_path: String,
    pub artwork_path: String,
    pub kind: String,
    pub title: String,
    pub release_mbid: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum RunPhase {
    Idle,
    Running,
    AwaitingCandidate,
    AwaitingMusicBrainz,
    Stopping,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AdjustmentState {
    pub preserve_source_resolution: bool,
    pub adaptive_defaults: bool,
    pub picture_percent: i32,
    pub sharpen_percent: i32,
    pub softness_percent: i32,
    pub contrast_percent: i32,
    pub exposure_percent: i32,
    pub brightness_percent: i32,
    pub gamma_percent: i32,
    pub color_temperature: i32,
    pub hue_degrees: i32,
    pub darkness_percent: i32,
    pub tint_percent: i32,
    pub tint_color: String,
    pub apply_edit_profile: bool,
    pub edit_existing_cover: bool,
}

impl AdjustmentState {
    pub fn effective_sharpness(&self) -> (i32, i32) {
        (
            (self.sharpen_percent.max(0) + (-self.softness_percent).max(0)).clamp(0, 20),
            (self.softness_percent.max(0) + (-self.sharpen_percent).max(0)).clamp(0, 20),
        )
    }

    pub fn slider_values(&self) -> [i32; 11] {
        [
            self.picture_percent,
            self.sharpen_percent,
            self.softness_percent,
            self.contrast_percent,
            self.exposure_percent,
            self.brightness_percent,
            self.gamma_percent,
            self.color_temperature,
            self.hue_degrees,
            self.darkness_percent,
            self.tint_percent,
        ]
    }

    pub fn apply_slider_values(&mut self, values: [i32; 11]) {
        [
            self.picture_percent,
            self.sharpen_percent,
            self.softness_percent,
            self.contrast_percent,
            self.exposure_percent,
            self.brightness_percent,
            self.gamma_percent,
            self.color_temperature,
            self.hue_degrees,
            self.darkness_percent,
            self.tint_percent,
        ] = values;
    }
    pub fn from_config(config: &Config) -> Self {
        Self {
            preserve_source_resolution: false,
            adaptive_defaults: config.output.upscale_adaptive_defaults,
            picture_percent: config.output.upscale_picture_percent,
            sharpen_percent: config.output.upscale_sharpen_percent,
            softness_percent: config.output.upscale_softness_percent,
            contrast_percent: config.output.upscale_contrast_percent,
            exposure_percent: config.output.upscale_exposure_percent,
            brightness_percent: config.output.upscale_brightness_percent,
            gamma_percent: config.output.upscale_gamma_percent,
            color_temperature: config.output.upscale_color_temperature,
            hue_degrees: config.output.upscale_hue_degrees,
            darkness_percent: config.output.upscale_darkness_percent,
            tint_percent: config.output.upscale_tint_percent,
            tint_color: config.output.upscale_tint_color.clone(),
            apply_edit_profile: true,
            edit_existing_cover: false,
        }
    }

    pub fn as_decision_fields(&self) -> Value {
        let (sharpen, softness) = self.effective_sharpness();
        json!({
            "preserve_source_resolution": self.preserve_source_resolution,
            "upscale_adaptive_defaults": self.adaptive_defaults,
            "upscale_picture_percent": self.picture_percent,
            "upscale_sharpen_percent": sharpen,
            "upscale_softness_percent": softness,
            "upscale_contrast_percent": self.contrast_percent,
            "upscale_exposure_percent": self.exposure_percent,
            "upscale_brightness_percent": self.brightness_percent,
            "upscale_gamma_percent": self.gamma_percent,
            "upscale_color_temperature": self.color_temperature,
            "upscale_hue_degrees": self.hue_degrees,
            "upscale_darkness_percent": self.darkness_percent,
            "upscale_tint_percent": self.tint_percent,
            "apply_edit_profile": self.apply_edit_profile,
            "edit_existing_cover": self.edit_existing_cover,
        })
    }
}

#[derive(Debug, Clone)]
pub struct ArtistOverviewCacheEntry {
    pub biography: String,
    pub external_url: String,
    pub musicbrainz_id: String,
    pub banner_path: String,
    pub banner_uses_artist_art: bool,
    pub similar_artists: Vec<(String, String)>,
    pub genres: Vec<String>,
    pub roles: Vec<String>,
    pub album_keys: BTreeSet<String>,
    pub featured_album_keys: BTreeSet<String>,
    pub track_paths_by_album: HashMap<String, Vec<String>>,
    pub album_ratings: HashMap<String, u32>,
    pub artwork_candidates: Vec<(String, String)>,
    pub top_songs: Vec<String>,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq, Serialize)]
pub struct AlbumEmbeddedCheck {
    pub tracks: usize,
    pub missing: usize,
    pub wrong_size: usize,
}

impl AlbumEmbeddedCheck {
    pub fn needs_attention(self) -> bool {
        self.missing + self.wrong_size > 0
    }
}

#[derive(Clone, Debug, Default, Deserialize, PartialEq, Eq, Serialize)]
pub struct LastKnownClassification {
    #[serde(skip)]
    pub file: Option<PathBuf>,
    pub artist_art: HashMap<String, bool>,
    pub albums: HashMap<String, AlbumEmbeddedCheck>,
    pub compilation_thumbs: HashMap<String, Option<(u32, u32)>>,
    #[serde(default)]
    pub comp_measurements: HashMap<String, (u64, u128, String)>,
    #[serde(default)]
    pub album_mismatches: HashMap<String, u64>,
    #[serde(default)]
    pub static_covers: HashSet<String>,
    #[serde(default)]
    pub artist_names: HashMap<String, SavedArtistName>,
}

#[derive(Clone, Copy, Debug, Default, Deserialize, PartialEq, Eq, Serialize)]
pub struct ArtistNameEvidence {
    pub missing_artist_art: bool,
    pub missing_album_art: bool,
    pub embedding_issues: bool,
    pub incomplete_tracks: bool,
    pub complete: bool,
}

#[derive(Clone, Debug, Deserialize, PartialEq, Eq, Serialize)]
pub struct SavedArtistName {
    pub scope: String,
    pub evidence: ArtistNameEvidence,
}

#[derive(Debug, Clone)]
pub struct ApplicationState {
    pub config: Config,
    pub last_known_classification: LastKnownClassification,
    pub media_classification_dirty: bool,
    pub media_classification_saving: bool,
    pub library: LibraryState,
    pub sources: Vec<SourceState>,
    pub scan_scope: ScanScope,
    pub auto_scan_enabled: bool,
    pub launch_mode: LaunchMode,
    pub phase: RunPhase,
    pub current_album_path: String,
    pub current_artist: String,
    pub current_album: String,
    pub current_cover_path: String,
    pub compilation_album_cover_path: String,
    /// Machine-local embed jobs lock their album out of foreground selection
    /// and LAUNCH until the queued write finishes or is removed.
    pub embed_locked_album_paths: HashSet<String>,
    /// Authoritative active queue state keyed by normalized Album path. Card
    /// presentation distinguishes staging from queued, running, and paused.
    pub embed_album_states: HashMap<String, String>,
    /// Durable last-writer projection keyed by canonical Album key. This is
    /// presentation provenance only and never changes processing status.
    /// Track currently owned by the running fallback review. Unlike the
    /// library selection set, this authority must survive harmless browsing
    /// while the controller is waiting for a decision.
    pub current_compilation_track_path: String,
    /// Verified COMP completion waiting to be published into the executable's
    /// embedded-artwork cache. Runtime events are handled by the Windows
    /// library crate, while that cache is owned by the UI executable.
    pub recent_completed_compilation_track: Option<(String, u32, u32)>,
    /// A new Fallback track selected while another review is stopping.
    pub pending_compilation_track_path: String,
    pub edit_preview_path: String,
    /// An in-memory, write-ready thumbnail preview tied to the exact selected
    /// artwork and enhancement state. Selection changes invalidate its owner.
    pub embedded_thumbnail_preview_path: String,
    pub embedded_thumbnail_owner_key: String,
    /// Embedded artwork extracted from the explicitly selected compilation
    /// track. It remains authoritative while that track is selected, even
    /// when the fallback scan clears the generic edit preview at album start.
    pub compilation_track_preview_path: String,
    pub compilation_track_preview_owner: String,
    /// Stable cached source for the selected MusicBrainz release cover. The
    /// rendered adjustment preview may replace `edit_preview_path`, so this
    /// path remains separate for subsequent preview renders.
    pub musicbrainz_cover_preview_path: String,
    pub musicbrainz_uploaded_cover_path: String,
    pub musicbrainz_hover_preview_path: String,
    /// Result index owning `musicbrainz_hover_preview_path`. Keeping this
    /// separate prevents a cached hover image from being shown for the next
    /// row while its cover is still loading.
    pub musicbrainz_hover_preview_index: Option<usize>,
    /// At most one hover cover request may be active. A full UI sync rebuilds
    /// result rows, which can briefly repeat hover notifications.
    pub musicbrainz_hover_preview_loading: Option<usize>,
    /// Covers already resolved for the current MusicBrainz result page. The
    /// visible hover slot above remains singular, while this map prevents
    /// revisiting a row from starting another Cover Art Archive request.
    pub musicbrainz_preview_cache: HashMap<usize, String>,
    /// A 404 from both CAA front endpoints means this release has no direct
    /// preview. Keep the result selected and offer its album-title sources.
    pub musicbrainz_missing_cover: HashSet<usize>,
    /// MusicBrainz result indexes with a cover request currently in flight.
    /// This is a set because moving across rows must not forget older work.
    pub musicbrainz_preview_inflight: HashSet<usize>,
    /// User-selected artist image waiting for an explicit Navidrome WRITE.
    /// This is transient UI state and is never treated as an album candidate.
    pub artist_artwork_draft_path: String,
    /// Independent candidate preview; selecting a banner must not replace it.
    pub artist_portrait_preview_candidate_index: Option<usize>,
    pub artist_portrait_preview_path: String,
    /// The editable pane is independent of the two preview radio buttons.
    pub artist_preview_focus: String,
    pub artist_last_individual_focus: String,
    pub artist_current_radio_active: bool,
    pub artist_portrait_radio_active: bool,
    pub artist_banner_radio_active: bool,
    pub artist_package_overview_enabled: bool,
    pub artist_theme_art_enabled: bool,
    pub artist_theme_portrait_preview_path: String,
    pub artist_theme_banner_preview_path: String,
    pub artist_portrait_adjustments: AdjustmentState,
    pub artist_banner_adjustments: AdjustmentState,
    pub artist_theme_adjustments: AdjustmentState,
    pub artist_current_adjustments: AdjustmentState,
    pub artist_current_filter_levels: [i32; 14],
    pub artist_art_effects: [[i32; 18]; 4],
    pub artist_art_candidate_query: String,
    pub artist_art_owner: Option<(u64, String)>,
    pub artist_art_unknown_pending: bool,
    pub artist_art_write_pending: bool,
    pub artist_art_source_status: BTreeMap<String, String>,
    pub artist_art_filters: BTreeMap<(String, String), CandidateFilterDisposition>,
    pub artist_art_quick_source: Option<String>,
    pub artist_art_active_source: Option<String>,
    pub artist_art_comparison: BTreeSet<usize>,
    pub artist_art_candidates: Vec<CandidateState>,
    pub artist_art_search_generation: u64,
    pub artist_art_search_epoch: Option<u64>,
    pub artist_art_search_cancelled: bool,
    pub artist_art_search_stop: Option<tokio::sync::watch::Sender<bool>>,
    /// In-memory banner framing preview; never a WRITE Artist Art target.
    pub artist_banner_preview_path: String,
    pub artist_banner_source_path: String,
    pub artist_banner_preview_candidate_index: Option<usize>,
    pub artist_banner_zoom: f32,
    pub artist_banner_fit_from_theme: bool,
    pub artist_banner_upscale_source: String,
    pub artist_portrait_upscale_source: String,
    pub artist_banner_horizontal: f32,
    pub artist_banner_vertical: f32,
    pub artist_portrait_zoom: f32,
    pub artist_portrait_horizontal: f32,
    pub artist_portrait_vertical: f32,
    /// Descriptive metadata projected from the currently focused Navidrome
    /// artist. These fields are transient and never become library authority.
    pub artist_overview_biography: String,
    pub unknown_artist_biographies: HashMap<String, UnknownArtistBiography>,
    pub artist_overview_external_url: String,
    pub artist_overview_musicbrainz_id: String,
    /// Full-resolution portrait for the focused Artist overview. The library
    /// row map contains circular list derivatives and must never replace this
    /// source path.
    pub artist_overview_portrait_path: String,
    pub artist_overview_banner_path: String,
    pub artist_overview_similar_artists: Vec<(String, String)>,
    pub artist_overview_genres: Vec<String>,
    pub artist_overview_roles: Vec<String>,
    pub artist_overview_album_keys: BTreeSet<String>,
    /// Album keys verified green for the current artist-wide run. Database
    /// `processed` alone is not enough: covers and embedded thumbs can still
    /// need repair.
    pub artist_bulk_complete_keys: BTreeSet<String>,
    /// Explicit All/Filtered selection overrides the green completion filter
    /// so a user can deliberately reprocess completed Artist Albums.
    pub artist_bulk_reprocess_requested: bool,
    pub artist_bulk_validation_pending: bool,
    pub artwork_recovery_revision: Option<(u64, u32)>,
    pub artist_album_check_run: u64,
    pub artist_overview_featured_album_keys: BTreeSet<String>,
    /// Validated Navidrome song paths for the focused artist, kept separate
    /// from the sparse SQLite compilation inventory and never used to scan.
    pub artist_overview_track_paths: HashMap<String, Vec<String>>,
    pub artist_overview_album_ratings: HashMap<String, u32>,
    pub artist_overview_artwork_candidates: Vec<(String, String)>,
    pub artist_overview_card_albums: HashMap<String, crate::artist_overview::CardAlbum>,
    pub artist_overview_local_cards: Option<(String, Vec<CandidateState>)>,
    pub artist_overview_top_songs: Vec<String>,
    pub artist_overview_top_songs_loading: bool,
    /// None marks an in-flight request; Some includes an empty successful result.
    pub artist_top_songs_cache: HashMap<String, Option<Vec<String>>>,
    /// Local Artist Art/package discovery still being prepared for immediate
    /// presentation. This is deliberately shorter-lived than remote hydration.
    pub artist_overview_loading: bool,
    /// Navidrome biography, appearance, similar-Artist and cover hydration that
    /// continues after local Artist presentation becomes usable.
    pub artist_overview_hydrating: bool,
    pub artist_overview_show_all: bool,
    pub artist_artwork_mode: bool,
    /// Per-session projection of Navidrome's authoritative artist metadata.
    /// Downloaded images live in the disposable runtime cache; no duplicate
    /// persistent metadata database is created by the Windows UI.
    pub artist_overview_cache: HashMap<String, ArtistOverviewCacheEntry>,
    pub artist_lookup_overrides: HashMap<String, ArtistLookupOverride>,
    /// Rows already offered to the lazy Navidrome thumbnail loader during
    /// this run. Missing remote images are remembered too, preventing scroll
    /// recycling from repeatedly requesting the same absent artwork.
    pub thumbnail_hydration_attempts: HashSet<String>,
    pub candidates: Vec<CandidateState>,
    pub selected_candidate: Option<usize>,
    pub candidate_source_filter: Option<String>,
    pub quick_candidate_source: Option<String>,
    pub artist_art_pages: [usize; 2],
    pub candidate_range_filter: Option<String>,
    pub candidate_included_sources: BTreeSet<String>,
    pub candidate_included_types: BTreeSet<String>,
    pub candidate_included_policies: BTreeSet<String>,
    pub candidate_included_ranges: BTreeSet<String>,
    pub candidate_excluded_sources: BTreeSet<String>,
    pub candidate_excluded_types: BTreeSet<String>,
    pub candidate_excluded_policies: BTreeSet<String>,
    pub candidate_excluded_ranges: BTreeSet<String>,
    /// Persisted filter locks; an unlocked filter retains its prior behavior.
    pub media_filter_locked: bool,
    pub media_indicator_exclusions: BTreeSet<String>,
    pub artist_indicator_keys: HashMap<String, String>,
    pub artist_album_count_keys: HashMap<String, String>,
    pub candidate_filter_locked: bool,
    pub animate_webp_preview: bool,
    pub comparison_candidates: BTreeSet<usize>,
    pub hover_enabled: bool,
    pub hovered_candidate: Option<usize>,
    pub fallback_active: bool,
    pub fallback_reason: String,
    pub fallback_artist: String,
    pub fallback_album: String,
    pub musicbrainz_retry_available: bool,
    pub musicbrainz_matches_available: bool,
    pub musicbrainz_local_first: bool,
    pub musicbrainz_back_available: bool,
    pub musicbrainz_artist_filter: Option<String>,
    pub musicbrainz_release_type_filter: Option<String>,
    pub musicbrainz_authority: MusicBrainzAuthority,
    pub musicbrainz_results: Vec<MusicBrainzResult>,
    pub musicbrainz_existing_artwork_path: String,
    pub musicbrainz_existing_artwork_kind: String,
    pub compilation_preferred_album: Option<PathBuf>,
    pub musicbrainz_existing_artwork_title: String,
    pub musicbrainz_existing_artworks: Vec<MusicBrainzExistingArtwork>,
    pub selected_musicbrainz_existing: Option<usize>,
    pub hovered_musicbrainz_existing: Option<usize>,
    pub selected_musicbrainz_result: Option<usize>,
    pub hovered_musicbrainz_result: Option<usize>,
    pub musicbrainz_identity_status: String,
    pub musicbrainz_identity_message: String,
    pub musicbrainz_recording_status: String,
    pub musicbrainz_artist_status: String,
    pub musicbrainz_focused_artist_mbid: String,
    pub musicbrainz_friendly_artist: String,
    pub musicbrainz_advanced_artist: String,
    // Only the normal Album browser can issue an Apply IDs result set.
    pub album_apply_ids: bool,
    pub applied_album_release: Option<String>,
    pub musicbrainz_friendly_title: String,
    pub musicbrainz_used_fuzzy_search: bool,
    pub adjustments: AdjustmentState,
    /// Active image's derived Tint color. Session-only; never written to config or the library.
    pub tint_palette_source: String,
    /// Session-only filter intensities, kept separate for album, portrait, banner, and package.
    pub album_filter_levels: [i32; 14],
    pub artist_portrait_filter_levels: [i32; 14],
    pub artist_banner_filter_levels: [i32; 14],
    pub artist_theme_filter_levels: [i32; 14],
    pub primary_adjustments: Vec<String>,
    pub adjustment_presets: Vec<AdjustmentPreset>,
    pub banner_theme_styles: Vec<BannerThemeStyle>,
    pub album_frame_theme_styles: Vec<AlbumFrameThemeStyle>,
    pub banner_sync_frame_letters: bool,
    pub banner_random_harmony: bool,
    pub wheel_hue_shift_degrees: u16,
    pub wheel_brightness_percent: u8,
    pub banner_theme_baseline_styles: Vec<BannerThemeStyle>,
    pub album_frame_theme_baseline_styles: Vec<AlbumFrameThemeStyle>,
    pub appearance_mode: String,
    pub enhancement_settings_dirty: bool,
    pub media_selector_expanded: bool,
    pub candidate_filter_expanded: bool,
    pub artwork_editing_expanded: bool,
    pub show_artwork: bool,
    pub upscale_preview_only: bool,
    pub disable_intro_message: bool,
    pub disable_confirmation_messages: bool,
    pub intro_dismissed: bool,
    pub completion_dialog_visible: bool,
    pub completion_message: String,
    pub compilation_report_artist: String,
    pub compilation_report_summary: String,
    pub compilation_report_checking: bool,
    /// Artist whose indexed COMP inventory and embedded-thumbnail metadata
    /// have been prepared in the background.  This is deliberately separate
    /// from `compilation_report_artist`: preloading must not open the report.
    pub compilation_report_preloaded_artist: String,
    pub compilation_report_preload_inflight: bool,
    pub compilation_report_preload_ready: bool,
    pub compilation_report_preload_generation: u64,
    /// Selection epoch that owns the current preload. Artist selection can
    /// remain unchanged while an Album/track radio changes, so Artist name
    /// alone is not sufficient cancellation authority.
    pub compilation_report_preload_selection_epoch: u64,
    pub compilation_report_preview_mode: bool,
    pub compilation_report_preview_album_key: String,
    pub compilation_report_preview_track_path: String,
    pub compilation_report_collapsed_albums: HashSet<String>,
    pub compilation_report_auto_close_armed: bool,
    pub compilation_report_close_pending: bool,
    pub compilation_report_generation: u64,
    /// Unsaved changes for the open report, keyed by track path and event ID.
    pub saved_compilation_report_swaps: CompReportSwaps,
    pub log: Vec<String>,
    /// A manually selected diagnostic JSON displayed in Verbose / Run Details.
    /// It is reference-only and never participates in application state restore.
    pub last_error: Option<String>,
    pub service_status: String,
    pub operation_busy: bool,
    pub operation_status: String,
    pub operation_result: String,
    pub operation_tone: String,
    pub media_refresh_phase: String,
    pub media_refresh_current_path: String,
    pub media_refresh_completed: i64,
    pub media_refresh_total: i64,
    pub media_refresh_percent: i32,
    pub media_refresh_errors: i64,
    pub media_refresh_cancel_requested: bool,
    pub run_total: usize,
    pub run_completed: usize,
    pub run_skipped: usize,
    pub run_failed: usize,
}

fn candidate_source_card_names(config: &Config) -> Vec<String> {
    let mut names = vec!["samples".to_string(), "local".to_string()];
    for source in &config.sources.cover_sources {
        if !names.iter().any(|name| name.eq_ignore_ascii_case(source)) {
            names.push(source.clone());
        }
    }
    for source in [
        "deezer",
        "itunes",
        "fanarttv",
        "lastfm",
        "discogs",
        "navidrome",
        "amazon",
    ] {
        let artist_enabled = config.source_policies.get(source).map_or_else(
            || default_artist_art_search(source),
            |policy| policy.includes_artist_art(source),
        );
        if artist_enabled && !names.iter().any(|name| name.eq_ignore_ascii_case(source)) {
            names.push(source.to_string());
        }
    }
    if !names
        .iter()
        .any(|name| name.eq_ignore_ascii_case("navidrome"))
    {
        names.push("navidrome".to_string());
    }
    names
}

impl ApplicationState {
    pub fn new(config: Config, snapshot: MediaSnapshot) -> Result<Self, String> {
        let enabled_source_names =
            resolve_sources(&config.sources, &config.source_policies, None, None, &[])?;
        let adjustments = AdjustmentState::from_config(&config);
        let launch_mode = match config.mode {
            Mode::Read => LaunchMode::Read,
            Mode::Write => LaunchMode::LiveWrite,
        };
        let mut library =
            LibraryState::from_snapshot_evidence(snapshot, &config.scan.artist_separator_regex)?;
        library.configure_library_categories(&config);
        library.resolve_artist_catalog();
        let sources = candidate_source_card_names(&config)
            .into_iter()
            .map(|name| {
                let is_samples = name.eq_ignore_ascii_case("samples");
                let enabled = !is_samples
                    && (name.eq_ignore_ascii_case("local")
                        || enabled_source_names
                            .iter()
                            .any(|enabled| enabled.eq_ignore_ascii_case(&name)));
                SourceState {
                    enabled,
                    candidate_count: 0,
                    artist_candidate_count: 0,
                    cover_candidate_count: 0,
                    status: if is_samples && !config.samples.sample_write {
                        "Excluded".to_string()
                    } else if is_samples {
                        "No images".to_string()
                    } else if !enabled {
                        "Excluded".to_string()
                    } else {
                        "Ready".to_string()
                    },
                    name,
                }
            })
            .collect();
        Ok(Self {
            config,
            library,
            sources,
            scan_scope: ScanScope::Selected,
            auto_scan_enabled: false,
            launch_mode,
            phase: RunPhase::Idle,
            current_album_path: String::new(),
            current_artist: String::new(),
            current_album: String::new(),
            current_cover_path: String::new(),
            compilation_album_cover_path: String::new(),
            embed_locked_album_paths: HashSet::new(),
            embed_album_states: HashMap::new(),
            current_compilation_track_path: String::new(),
            recent_completed_compilation_track: None,
            pending_compilation_track_path: String::new(),
            edit_preview_path: String::new(),
            embedded_thumbnail_preview_path: String::new(),
            embedded_thumbnail_owner_key: String::new(),
            compilation_track_preview_path: String::new(),
            compilation_track_preview_owner: String::new(),
            musicbrainz_cover_preview_path: String::new(),
            musicbrainz_uploaded_cover_path: String::new(),
            musicbrainz_hover_preview_path: String::new(),
            musicbrainz_hover_preview_index: None,
            musicbrainz_hover_preview_loading: None,
            musicbrainz_preview_cache: HashMap::new(),
            musicbrainz_missing_cover: HashSet::new(),
            musicbrainz_preview_inflight: HashSet::new(),
            artist_artwork_draft_path: String::new(),
            artist_portrait_preview_candidate_index: None,
            artist_portrait_preview_path: String::new(),
            artist_preview_focus: "portrait".to_string(),
            artist_last_individual_focus: "portrait".to_string(),
            artist_current_radio_active: false,
            artist_portrait_radio_active: false,
            artist_banner_radio_active: false,
            artist_package_overview_enabled: false,
            artist_theme_art_enabled: false,
            artist_theme_portrait_preview_path: String::new(),
            artist_theme_banner_preview_path: String::new(),
            artist_portrait_adjustments: adjustments.clone(),
            artist_banner_adjustments: adjustments.clone(),
            artist_theme_adjustments: adjustments.clone(),
            artist_current_adjustments: adjustments.clone(),
            artist_current_filter_levels: [0; 14],
            artist_art_effects: [[0; 18]; 4],
            artist_art_candidate_query: String::new(),
            artist_art_owner: None,
            artist_art_unknown_pending: false,
            artist_art_write_pending: false,
            artist_art_source_status: BTreeMap::new(),
            artist_art_filters: BTreeMap::new(),
            artist_art_quick_source: None,
            artist_art_active_source: None,
            artist_art_comparison: BTreeSet::new(),
            artist_art_candidates: Vec::new(),
            artist_art_search_generation: 0,
            artist_art_search_epoch: None,
            artist_art_search_cancelled: false,
            artist_art_search_stop: None,
            artist_banner_preview_path: String::new(),
            artist_banner_source_path: String::new(),
            artist_banner_preview_candidate_index: None,
            artist_banner_zoom: 1.0,
            artist_banner_fit_from_theme: false,
            artist_banner_upscale_source: String::new(),
            artist_portrait_upscale_source: String::new(),
            artist_banner_horizontal: 0.0,
            artist_banner_vertical: 0.0,
            artist_portrait_zoom: 1.0,
            artist_portrait_horizontal: 0.0,
            artist_portrait_vertical: 0.0,
            artist_overview_biography: String::new(),
            unknown_artist_biographies: HashMap::new(),
            artist_overview_external_url: String::new(),
            artist_overview_musicbrainz_id: String::new(),
            artist_overview_portrait_path: String::new(),
            artist_overview_banner_path: String::new(),
            artist_overview_similar_artists: Vec::new(),
            artist_overview_genres: Vec::new(),
            artist_overview_roles: Vec::new(),
            artist_overview_album_keys: BTreeSet::new(),
            artist_bulk_complete_keys: BTreeSet::new(),
            artist_bulk_reprocess_requested: false,
            artist_bulk_validation_pending: false,
            artwork_recovery_revision: None,
            artist_album_check_run: 0,
            artist_overview_featured_album_keys: BTreeSet::new(),
            artist_overview_track_paths: HashMap::new(),
            artist_overview_album_ratings: HashMap::new(),
            artist_overview_artwork_candidates: Vec::new(),
            artist_overview_card_albums: HashMap::new(),
            artist_overview_local_cards: None,
            artist_overview_top_songs: Vec::new(),
            artist_overview_top_songs_loading: false,
            artist_top_songs_cache: HashMap::new(),
            artist_overview_loading: false,
            artist_overview_hydrating: false,
            artist_overview_show_all: false,
            artist_artwork_mode: false,
            artist_overview_cache: HashMap::new(),
            artist_lookup_overrides: HashMap::new(),
            thumbnail_hydration_attempts: HashSet::new(),
            candidates: Vec::new(),
            selected_candidate: None,
            candidate_source_filter: None,
            quick_candidate_source: None,
            artist_art_pages: [1, 1],
            candidate_range_filter: None,
            candidate_included_sources: BTreeSet::new(),
            candidate_included_types: BTreeSet::new(),
            candidate_included_policies: BTreeSet::new(),
            candidate_included_ranges: BTreeSet::new(),
            candidate_excluded_sources: BTreeSet::new(),
            candidate_excluded_types: BTreeSet::new(),
            candidate_excluded_policies: BTreeSet::new(),
            candidate_excluded_ranges: BTreeSet::new(),
            comparison_candidates: BTreeSet::new(),
            hover_enabled: false,
            hovered_candidate: None,
            fallback_active: false,
            fallback_reason: String::new(),
            fallback_artist: String::new(),
            fallback_album: String::new(),
            musicbrainz_retry_available: false,
            musicbrainz_matches_available: false,
            musicbrainz_local_first: false,
            musicbrainz_back_available: false,
            musicbrainz_artist_filter: None,
            musicbrainz_release_type_filter: None,
            musicbrainz_authority: MusicBrainzAuthority::default(),
            musicbrainz_results: Vec::new(),
            musicbrainz_existing_artwork_path: String::new(),
            musicbrainz_existing_artwork_kind: String::new(),
            compilation_preferred_album: None,
            musicbrainz_existing_artwork_title: String::new(),
            musicbrainz_existing_artworks: Vec::new(),
            selected_musicbrainz_existing: None,
            hovered_musicbrainz_existing: None,
            selected_musicbrainz_result: None,
            hovered_musicbrainz_result: None,
            musicbrainz_identity_status: "pending".to_string(),
            musicbrainz_identity_message: String::new(),
            musicbrainz_recording_status: "pending".to_string(),
            musicbrainz_artist_status: "pending".to_string(),
            musicbrainz_focused_artist_mbid: String::new(),
            musicbrainz_friendly_artist: String::new(),
            musicbrainz_advanced_artist: String::new(),
            album_apply_ids: false,
            applied_album_release: None,
            musicbrainz_friendly_title: String::new(),
            musicbrainz_used_fuzzy_search: false,
            adjustments,
            tint_palette_source: String::new(),
            album_filter_levels: [0; 14],
            artist_portrait_filter_levels: [0; 14],
            artist_banner_filter_levels: [0; 14],
            artist_theme_filter_levels: [0; 14],
            primary_adjustments: default_primary_adjustments(),
            adjustment_presets: default_adjustment_presets(),
            banner_theme_styles: default_banner_theme_styles(),
            album_frame_theme_styles: default_album_frame_theme_styles(),
            banner_sync_frame_letters: false,
            banner_random_harmony: false,
            wheel_hue_shift_degrees: 0,
            wheel_brightness_percent: 100,
            banner_theme_baseline_styles: default_banner_theme_styles(),
            album_frame_theme_baseline_styles: default_album_frame_theme_styles(),
            appearance_mode: "Default".to_string(),
            enhancement_settings_dirty: false,
            media_classification_dirty: false,
            media_classification_saving: false,
            media_selector_expanded: true,
            candidate_filter_expanded: false,
            media_filter_locked: false,
            media_indicator_exclusions: BTreeSet::new(),
            artist_indicator_keys: HashMap::new(),
            artist_album_count_keys: HashMap::new(),
            last_known_classification: LastKnownClassification::default(),
            candidate_filter_locked: false,
            animate_webp_preview: false,
            artwork_editing_expanded: true,
            show_artwork: true,
            upscale_preview_only: true,
            disable_intro_message: false,
            disable_confirmation_messages: false,
            intro_dismissed: false,
            completion_dialog_visible: false,
            completion_message: String::new(),
            compilation_report_artist: String::new(),
            compilation_report_summary: String::new(),
            compilation_report_checking: false,
            compilation_report_preloaded_artist: String::new(),
            compilation_report_preload_inflight: false,
            compilation_report_preload_ready: false,
            compilation_report_preload_generation: 0,
            compilation_report_preload_selection_epoch: 0,
            compilation_report_preview_mode: false,
            compilation_report_preview_album_key: String::new(),
            compilation_report_preview_track_path: String::new(),
            compilation_report_collapsed_albums: HashSet::new(),
            compilation_report_auto_close_armed: false,
            compilation_report_close_pending: false,
            compilation_report_generation: 0,
            saved_compilation_report_swaps: BTreeMap::new(),
            log: vec!["SPLINED Rust application initialized.".to_string()],
            last_error: None,
            service_status: "Ready".to_string(),
            operation_busy: false,
            operation_status: "Ready".to_string(),
            operation_result: String::new(),
            operation_tone: "cyan".to_string(),
            media_refresh_phase: String::new(),
            media_refresh_current_path: String::new(),
            media_refresh_completed: 0,
            media_refresh_total: 0,
            media_refresh_percent: 0,
            media_refresh_errors: 0,
            media_refresh_cancel_requested: false,
            run_total: 0,
            run_completed: 0,
            run_skipped: 0,
            run_failed: 0,
        })
    }

    /// Apply a saved non-library configuration without reopening SQLite or
    /// discarding the current selection, artwork, provider hydration, and run
    /// history. Library path/separator changes still use a full snapshot
    /// replacement in the GUI save handler.
    pub fn apply_saved_runtime_config(&mut self, config: Config) -> Result<(), String> {
        let enabled_source_names =
            resolve_sources(&config.sources, &config.source_policies, None, None, &[])?;
        let previous_sources = self.sources.clone();
        self.sources = candidate_source_card_names(&config)
            .into_iter()
            .map(|name| {
                let prior = previous_sources
                    .iter()
                    .find(|source| source.name.eq_ignore_ascii_case(&name));
                let is_samples = name.eq_ignore_ascii_case("samples");
                let enabled = !is_samples
                    && (name.eq_ignore_ascii_case("local")
                        || enabled_source_names
                            .iter()
                            .any(|source| source.eq_ignore_ascii_case(&name)));
                SourceState {
                    name,
                    enabled,
                    candidate_count: prior.map_or(0, |source| source.candidate_count),
                    artist_candidate_count: prior.map_or(0, |source| source.artist_candidate_count),
                    cover_candidate_count: prior.map_or(0, |source| source.cover_candidate_count),
                    status: if is_samples && !config.samples.sample_write {
                        "Excluded".to_string()
                    } else if is_samples {
                        "No images".to_string()
                    } else if !enabled {
                        "Excluded".to_string()
                    } else if prior.is_some_and(|source| source.enabled) {
                        prior
                            .map(|source| source.status.clone())
                            .unwrap_or_else(|| "Ready".to_string())
                    } else {
                        "Ready".to_string()
                    },
                }
            })
            .collect();
        self.launch_mode = match config.mode {
            Mode::Read => LaunchMode::Read,
            Mode::Write => LaunchMode::LiveWrite,
        };
        self.adjustments = AdjustmentState::from_config(&config);
        self.config = config;
        Ok(())
    }

    pub fn replace_config(&mut self, config: Config) -> Result<(), String> {
        if self.phase != RunPhase::Idle {
            return Err("Config v5 cannot be replaced during an active run.".to_string());
        }
        let enabled = resolve_sources(&config.sources, &config.source_policies, None, None, &[])?;
        let existing = self
            .sources
            .iter()
            .map(|source| (source.name.to_ascii_lowercase(), source.clone()))
            .collect::<HashMap<_, _>>();
        self.sources = candidate_source_card_names(&config)
            .into_iter()
            .map(|name| {
                let previous = existing.get(&name.to_ascii_lowercase());
                let is_samples = name.eq_ignore_ascii_case("samples");
                let enabled = !is_samples
                    && (name.eq_ignore_ascii_case("local")
                        || enabled
                            .iter()
                            .any(|candidate| candidate.eq_ignore_ascii_case(&name)));
                SourceState {
                    enabled,
                    candidate_count: previous.map_or(0, |source| source.candidate_count),
                    artist_candidate_count: previous
                        .map_or(0, |source| source.artist_candidate_count),
                    cover_candidate_count: previous
                        .map_or(0, |source| source.cover_candidate_count),
                    status: if is_samples && !config.samples.sample_write {
                        "Excluded".to_string()
                    } else if is_samples {
                        previous
                            .filter(|source| source.candidate_count > 0)
                            .map(|source| source.status.clone())
                            .unwrap_or_else(|| "No images".to_string())
                    } else if !enabled {
                        "Excluded".to_string()
                    } else {
                        previous
                            .map(|source| source.status.clone())
                            .unwrap_or_else(|| "Ready".to_string())
                    },
                    name,
                }
            })
            .collect();
        self.launch_mode = match config.mode {
            Mode::Read => LaunchMode::Read,
            Mode::Write => LaunchMode::LiveWrite,
        };
        self.adjustments = AdjustmentState::from_config(&config);
        self.config = config;
        Ok(())
    }

    pub fn can_launch(&self) -> bool {
        self.phase == RunPhase::Idle && !self.launch_targets().is_empty()
    }

    /// Navidrome can discover albums where this Artist is credited on a
    /// track, but the album belongs to a different Album Artist. Include
    /// those cards in the artist-wide selection once their keys arrive.
    pub fn select_artist_appearances_for_run(&mut self) {
        if self.library.view != LibraryView::Artists
            || !self.library.artist_run_scope_active
            || self.library.focused_album_key.is_some()
        {
            return;
        }
        let selected = self.library.albums.iter().enumerate().filter(|(_, album)| {
            !self.library.is_curated_fallback(album)
                && (!album.snapshot.album_mbid.trim().is_empty()
                    || self.library.indexed_album_release_evidence(album).is_some())
                && self
                    .artist_overview_album_keys
                    .contains(&album.snapshot.album_key.to_ascii_lowercase())
                && (self.artist_bulk_reprocess_requested
                    || !matches!(
                        album.state,
                        AlbumState::TimeoutActive | AlbumState::Bypassed
                    ))
        }).map(|(index, _)| index).collect::<Vec<_>>();
        for index in selected {
            self.library.albums[index].selected = true;
        }
    }

    pub fn launch_targets(&self) -> Vec<ScanTarget> {
        if self.scan_scope == ScanScope::Selected
            && self.library.view == LibraryView::Artists
            && self.library.artist_run_scope_active
            && self.library.focused_album_key.is_none()
            && (self.artist_bulk_validation_pending
                || self.artist_overview_loading
                || self.artist_overview_hydrating)
        {
            return Vec::new();
        }
        let mut queue = self.library.queue(self.scan_scope);
        if self.library.view == LibraryView::Artists && !self.library.show_tracks {
            // An ordinary Album can recover a blank indexed Release ID from
            // scoped local Tracks. Curated COMP continues to use Track targets.
            queue.retain(|target| {
                target.compilation_track_path.is_some()
                    || self.library.albums.iter().any(|album| {
                        album
                            .snapshot
                            .album_key
                            .eq_ignore_ascii_case(&target.album_key)
                            && (!album.snapshot.album_mbid.trim().is_empty()
                                || (!self.library.is_curated_fallback(album)
                                    && self.library.indexed_album_release_evidence(album).is_some()))
                    })
            });
            if self.scan_scope == ScanScope::Selected
                && self.library.artist_run_scope_active
                && self.library.focused_album_key.is_none()
            {
                // Artist selection is a complete visual selection. Skip only
                // albums verified green, not every database-processed album.
                // An explicit Album card click can still reprocess one.
                queue.retain(|target| {
                    self.library.albums.iter().any(|album| {
                        album
                            .snapshot
                            .album_key
                            .eq_ignore_ascii_case(&target.album_key)
                            && (self.artist_bulk_reprocess_requested
                                || !self
                                    .artist_bulk_complete_keys
                                    .contains(&album.snapshot.album_key.to_ascii_lowercase()))
                    })
                });
                // Artist Overview includes catalog-backed releases in
                // which the selected artist appears, even when Album Artist
                // is Various Artists or a soundtrack performer. Treat these
                // as ordinary albums, but do not repeat completed work.
                for album in &self.library.albums {
                    if self.library.is_curated_fallback(album)
                        || (album.snapshot.album_mbid.trim().is_empty()
                            && self.library.indexed_album_release_evidence(album).is_none())
                        || (!self.artist_bulk_reprocess_requested
                            && matches!(
                                album.state,
                                AlbumState::TimeoutActive | AlbumState::Bypassed
                            ))
                        || (!self.artist_bulk_reprocess_requested
                            && self
                                .artist_bulk_complete_keys
                                .contains(&album.snapshot.album_key.to_ascii_lowercase()))
                        || !self
                            .artist_overview_album_keys
                            .contains(&album.snapshot.album_key.to_ascii_lowercase())
                        || queue.iter().any(|target| {
                            target
                                .album_key
                                .eq_ignore_ascii_case(&album.snapshot.album_key)
                        })
                    {
                        continue;
                    }
                    queue.push(ScanTarget {
                        album_key: album.snapshot.album_key.clone(),
                        artist: album.snapshot.artist.clone(),
                        album: album.snapshot.title.clone(),
                        path: album.snapshot.path.clone(),
                        compilation_track_path: None,
                        bypass_override: album.state == AlbumState::Bypassed,
                    });
                }
            }
        }
        queue.retain(|target| {
            !self
                .embed_locked_album_paths
                .contains(&target.path.to_lowercase())
        });
        queue
    }

    pub fn synchronize_focused_album(&mut self) -> bool {
        let Some(album_key) = self.library.focused_album_key.as_ref() else {
            return false;
        };
        let Some(album) = self
            .library
            .albums
            .iter()
            .find(|album| album.snapshot.album_key.eq_ignore_ascii_case(album_key))
        else {
            return false;
        };
        // `current_*` is the review transaction authority while a controller
        // is active. Library focus is intentionally independent so operators
        // may inspect the library without redirecting preview/write actions.
        if self.phase != RunPhase::Idle {
            return true;
        }
        let changed = !self
            .current_album_path
            .eq_ignore_ascii_case(&album.snapshot.path);
        self.current_album_path = album.snapshot.path.clone();
        if changed {
            self.applied_album_release = None;
            self.album_apply_ids = false;
        }
        self.current_artist = album.snapshot.artist.clone();
        self.current_album = album.snapshot.title.clone();
        self.current_cover_path = album.snapshot.cover_path.clone();
        if !self.library.is_curated_fallback(album) {
            if !self.current_compilation_track_path.is_empty() {
                self.edit_preview_path.clear();
            }
            self.current_compilation_track_path.clear();
            self.compilation_track_preview_path.clear();
            self.compilation_track_preview_owner.clear();
        }
        if changed {
            self.edit_preview_path.clear();
            self.compilation_track_preview_path.clear();
            self.compilation_track_preview_owner.clear();
            self.musicbrainz_cover_preview_path.clear();
            if self.phase == RunPhase::Idle {
                self.candidates.clear();
                self.selected_candidate = None;
                self.comparison_candidates.clear();
                self.hovered_candidate = None;
            }
        }
        if self.phase == RunPhase::Idle {
            self.load_focused_album_samples();
        }
        true
    }

    pub fn synchronize_focused_artist(&mut self) {
        if self.phase != RunPhase::Idle {
            return;
        }
        let artist = self.library.focused_artist.clone().unwrap_or_default();
        if !artist.eq_ignore_ascii_case(&self.current_artist) {
            self.compilation_preferred_album = None;
        }
        self.current_artist = artist;
        self.current_album_path.clear();
        self.applied_album_release = None;
        self.album_apply_ids = false;
        self.current_album.clear();
        self.current_cover_path.clear();
        self.edit_preview_path.clear();
        self.compilation_track_preview_path.clear();
        self.compilation_track_preview_owner.clear();
        self.musicbrainz_cover_preview_path.clear();
        self.candidates.clear();
        self.selected_candidate = None;
        self.comparison_candidates.clear();
        self.hovered_candidate = None;
        self.load_focused_album_samples();
    }

    pub fn set_compilation_track_preview(&mut self, track_path: &str, preview_path: &Path) {
        self.compilation_track_preview_owner = track_path.to_ascii_lowercase();
        self.compilation_track_preview_path = preview_path.to_string_lossy().into_owned();
    }

    pub fn clear_compilation_track_preview(&mut self, track_path: &str) {
        if self
            .compilation_track_preview_owner
            .eq_ignore_ascii_case(track_path)
        {
            self.compilation_track_preview_owner.clear();
            self.compilation_track_preview_path.clear();
        }
    }

    pub fn active_compilation_track_preview(&self) -> Option<&str> {
        (!self.compilation_track_preview_path.trim().is_empty()
            && (self
                .library
                .selected_compilation_track_paths
                .contains(&self.compilation_track_preview_owner)
                || (!self.current_compilation_track_path.trim().is_empty()
                    && self
                        .current_compilation_track_path
                        .eq_ignore_ascii_case(&self.compilation_track_preview_owner))
                || (!self.compilation_report_artist.is_empty()
                    && self.library.focused_artist.as_deref()
                        == Some(self.compilation_report_artist.as_str())
                    && self
                        .compilation_report_preview_track_path
                        .eq_ignore_ascii_case(&self.compilation_track_preview_owner))
                || ((self.library.show_tracks
                    || self.compilation_report_preview_mode && self.library.view == LibraryView::Artists)
                    && self
                        .library
                        .focused_album_key
                        .as_deref()
                        .is_some_and(|focused| {
                            focused.eq_ignore_ascii_case(&self.compilation_report_preview_album_key)
                        })
                    && self
                        .compilation_report_preview_track_path
                        .eq_ignore_ascii_case(&self.compilation_track_preview_owner))))
        .then_some(self.compilation_track_preview_path.as_str())
    }

    pub fn load_focused_album_samples(&mut self) {
        self.candidates
            .retain(|candidate| !candidate.source.eq_ignore_ascii_case("samples"));
        let Some(source) = self
            .sources
            .iter_mut()
            .find(|source| source.name.eq_ignore_ascii_case("samples"))
        else {
            return;
        };
        source.enabled = false;
        source.candidate_count = 0;
        if !self.config.samples.sample_write {
            source.status = "Excluded".to_string();
            self.activate_available_candidate_filters();
            return;
        }

        let sample_artist_dir = configured_samples_dir(&self.config)
            .join(sanitize_sample_component(&self.current_artist));
        if self.current_album.trim().is_empty() {
            source.candidate_count = count_artist_sample_images(&sample_artist_dir);
            source.artist_candidate_count = source.candidate_count;
            source.status = if source.candidate_count == 0 {
                "No images".to_string()
            } else {
                source.enabled = true;
                format!("{} saved", source.candidate_count)
            };
            self.activate_available_candidate_filters();
            return;
        }

        let sample_album_dir =
            sample_artist_dir.join(sanitize_sample_component(&self.current_album));
        let Ok(entries) = std::fs::read_dir(&sample_album_dir) else {
            source.status = "No images".to_string();
            self.activate_available_candidate_filters();
            return;
        };
        let range = Range {
            min: self.config.range.min,
            ideal: self.config.range.ideal,
            max: self.config.range.max,
            ladder: self.config.range.ladder,
        };
        let mut paths = entries
            .filter_map(Result::ok)
            .map(|entry| entry.path())
            .filter(|path| {
                path.extension()
                    .and_then(|value| value.to_str())
                    .is_some_and(|extension| {
                        matches!(
                            extension.to_ascii_lowercase().as_str(),
                            "jpg" | "jpeg" | "png" | "webp"
                        )
                    })
            })
            .collect::<Vec<_>>();
        paths.sort();
        for (offset, path) in paths.into_iter().enumerate() {
            let Ok(info) = inspect_image(&path) else {
                continue;
            };
            let provider = path
                .file_stem()
                .and_then(|value| value.to_str())
                .and_then(|value| value.split(".sample").next())
                .filter(|value| !value.trim().is_empty())
                .unwrap_or("saved source")
                .replace('_', " ");
            let range_class = format!("{:?}", range.classify(info.width.min(info.height)));
            self.candidates.push(CandidateState {
                index: 900_000 + offset,
                source: "samples".to_string(),
                dimensions: format!("{} × {}", info.width, info.height),
                width: info.width,
                height: info.height,
                projected_width: info.width,
                projected_height: info.height,
                source_range_class: range_class.clone(),
                range_class,
                policy_status: "accept".to_string(),
                policy_reason: format!("Saved from {provider}"),
                image_type: format!("Sample · {provider}"),
                cache_path: path.to_string_lossy().into_owned(),
                url: String::new(),
                local_origin: String::new(),
                acceptable: true,
                strict_override_active: false,
                upscaled: false,
                approved: true,
                recommended: false,
                selected: false,
            });
        }
        source.candidate_count = self
            .candidates
            .iter()
            .filter(|candidate| candidate.source.eq_ignore_ascii_case("samples"))
            .count();
        source.cover_candidate_count = source.candidate_count;
        source.status = if source.candidate_count == 0 {
            "No images".to_string()
        } else {
            source.enabled = true;
            "Ready".to_string()
        };
        self.activate_available_candidate_filters();
    }

    pub fn dismiss_intro(&mut self) {
        self.intro_dismissed = true;
    }

    pub fn artist_fallback_track_progress(&self, album: &AlbumEntry) -> Option<(usize, usize)> {
        if !self.library.is_curated_fallback(album) {
            return None;
        }
        // Local completion records and Navidrome appearances may hydrate at
        // different times. Use their union so an appearance subset cannot
        // hide a completed track that still needs a thumbnail repair.
        let artist = self.library.focused_artist.as_deref()?;
        if let Some(paths) = self.library.imported_artist_tracks(album, artist) {
            let done = paths.iter().filter(|path| album.snapshot.compilation_tracks.iter().any(|track| {
                track.embedded_artwork_recorded && track.path.eq_ignore_ascii_case(&path.to_string_lossy())
            })).count();
            return (!paths.is_empty()).then_some((done, paths.len()));
        }
        let mut paths = album
            .snapshot
            .compilation_tracks
            .iter()
            .filter(|track| LibraryState::track_matches_artist_in_album(album, track, artist))
            .map(|track| track.path.clone())
            .collect::<Vec<_>>();
        let album_key = album.snapshot.album_key.to_ascii_lowercase();
        let has_remote_paths = self
            .artist_overview_track_paths
            .get(&album_key)
            .is_some_and(|remote| !remote.is_empty());
        if let Some(remote) = self.artist_overview_track_paths.get(&album_key) {
            for path in remote {
                if !paths.iter().any(|local| local.eq_ignore_ascii_case(path)) {
                    paths.push(path.clone());
                }
            }
        }
        let local_inventory_complete = album.snapshot.track_count > 0
            && album.snapshot.compilation_tracks.len() as i64 >= album.snapshot.track_count;
        if paths.is_empty() || (!has_remote_paths && !local_inventory_complete) {
            return None;
        }
        let completed = paths
            .iter()
            .filter(|path| {
                album.snapshot.compilation_tracks.iter().any(|track| {
                    track.path.eq_ignore_ascii_case(path) && track.embedded_artwork_recorded
                })
            })
            .count();
        Some((completed, paths.len()))
    }

    pub fn artist_overview_has_pending_work(&self) -> bool {
        if self.library.focused_artist.is_none() {
            return false;
        }
        self.library
            .artist_overview_album_indices(&self.artist_overview_album_keys, true)
            .into_iter()
            .any(|index| {
                let album = &self.library.albums[index];
                self.artist_fallback_track_progress(album)
                    .map(|(completed, total)| completed < total)
                    .unwrap_or_else(|| album.eligible_by_default())
            })
    }

    pub fn clear_completed_workspace(&mut self, cancelled: bool) {
        // Finishing an Album launched from Artist Overview should return to
        // that Artist, including compilation appearances discovered through
        // Navidrome. Only explicit top-level navigation should close the
        // Artist Overview. Album view returns to the Media Library; Fallback
        // retains its expanded track list so completion remains visible.
        let focused_artist = (!self.library.show_tracks
            && self.library.view == LibraryView::Artists)
            .then(|| self.library.focused_artist.clone())
            .flatten();
        let focused_fallback_album = self
            .library
            .show_tracks
            .then(|| self.library.focused_album_key.clone())
            .flatten();
        let artist_overview_has_pending_albums =
            focused_artist.is_some() && self.artist_overview_has_pending_work();
        self.candidates.clear();
        self.quick_candidate_source = None;
        self.selected_candidate = None;
        self.comparison_candidates.clear();
        self.hovered_candidate = None;
        if !self.candidate_filter_locked {
            self.clear_candidate_filters();
        }
        self.current_album_path.clear();
        self.current_artist = focused_artist.clone().unwrap_or_default();
        self.applied_album_release = None;
        self.album_apply_ids = false;
        self.current_album.clear();
        self.current_cover_path.clear();
        self.current_compilation_track_path.clear();
        self.edit_preview_path.clear();
        self.compilation_track_preview_path.clear();
        self.compilation_track_preview_owner.clear();
        self.musicbrainz_cover_preview_path.clear();
        self.library.focused_album_key = focused_fallback_album.clone();
        self.library.completed_fallback_return_key = focused_fallback_album.clone();
        self.library.focused_artist = focused_artist.clone();
        self.upscale_preview_only = true;
        self.adjustments.preserve_source_resolution = false;
        self.adjustments.apply_edit_profile = true;
        if !cancelled
            && self.last_error.is_none()
            && !self.disable_confirmation_messages
            && !artist_overview_has_pending_albums
            && focused_fallback_album.is_none()
        {
            let destination = if focused_fallback_album.is_some() {
                "the expanded Fallback album".to_string()
            } else {
                focused_artist
                    .as_deref()
                    .map(|artist| format!("the {artist} Artist Overview"))
                    .unwrap_or_else(|| "the Media Library".to_string())
            };
            let target_kind = if focused_fallback_album.is_some() {
                "track"
            } else {
                "album"
            };
            self.completion_message = format!(
                "S.P.L.I.N.E.D. completed {} {target_kind}{} and returned to {destination}.",
                self.run_completed,
                if self.run_completed == 1 { "" } else { "s" }
            );
            self.completion_dialog_visible = true;
        } else {
            self.completion_message.clear();
            self.completion_dialog_visible = false;
        }
    }

    pub fn selected_candidate(&self) -> Option<&CandidateState> {
        let index = self.selected_candidate?;
        self.candidates.iter().find(|item| item.index == index)
    }

    pub fn select_candidate(&mut self, index: usize) -> bool {
        let changed = self.selected_candidate != Some(index);
        let mut found = false;
        for candidate in &mut self.candidates {
            candidate.selected = candidate.index == index;
            found |= candidate.selected;
        }
        self.selected_candidate = found.then_some(index);
        if changed && found {
            self.edit_preview_path.clear();
            self.musicbrainz_cover_preview_path.clear();
            self.upscale_preview_only = true;
        }
        found
    }

    pub fn visible_candidates(&self) -> Vec<&CandidateState> {
        self.candidates
            .iter()
            .filter(|candidate| self.candidate_is_visible(candidate))
            .collect()
    }

    pub fn candidate_is_visible(&self, candidate: &CandidateState) -> bool {
        (self.quick_candidate_source.is_some() || self.candidate_source_filter.as_ref().is_none_or(|source| {
            if source.eq_ignore_ascii_case("local") {
                candidate.is_local()
            } else {
                candidate.source.eq_ignore_ascii_case(source)
            }
        })) && self.candidate_range_filter
            .as_ref()
            .is_none_or(|range| range_filter_matches(&candidate.range_class, range))
            && ["source", "type", "policy", "range"]
                .into_iter()
                .all(|dimension| self.candidate_passes_dimension(candidate, dimension))
    }

    pub fn artist_candidate_is_visible(&self, candidate: &CandidateState) -> bool {
        !self.artist_art_filters.iter().any(|((dimension, key), disposition)| {
            *disposition == CandidateFilterDisposition::Disregarded
                && candidate.matches_artist_filter(dimension, key)
        })
    }

    pub fn artist_art_source_filter(&self) -> &str {
        self.artist_art_quick_source.as_deref()
            .or(self.artist_art_active_source.as_deref())
            .unwrap_or_default()
    }

    pub fn reset_artist_art_filters(&mut self) {
        if !self.candidate_filter_locked {
            self.artist_art_filters.clear();
        }
    }

    pub fn artist_art_filter_disposition(&self, dimension: &str, key: &str) -> CandidateFilterDisposition {
        self.artist_art_filters.get(&(dimension.to_string(), key.to_ascii_lowercase()))
            .copied().unwrap_or_else(|| {
                if dimension != "source" && self.artist_art_candidates.iter()
                    .any(|candidate| candidate.matches_artist_filter(dimension, key)) {
                    CandidateFilterDisposition::Included
                } else {
                    CandidateFilterDisposition::Neutral
                }
            })
    }

    fn candidate_filter_sets(
        &self,
        dimension: &str,
    ) -> Option<(&BTreeSet<String>, &BTreeSet<String>)> {
        match dimension {
            "source" => Some((
                &self.candidate_included_sources,
                &self.candidate_excluded_sources,
            )),
            "type" => Some((
                &self.candidate_included_types,
                &self.candidate_excluded_types,
            )),
            "policy" => Some((
                &self.candidate_included_policies,
                &self.candidate_excluded_policies,
            )),
            "range" => Some((
                &self.candidate_included_ranges,
                &self.candidate_excluded_ranges,
            )),
            _ => None,
        }
    }

    fn candidate_filter_sets_mut(
        &mut self,
        dimension: &str,
    ) -> Option<(&mut BTreeSet<String>, &mut BTreeSet<String>)> {
        match dimension {
            "source" => Some((
                &mut self.candidate_included_sources,
                &mut self.candidate_excluded_sources,
            )),
            "type" => Some((
                &mut self.candidate_included_types,
                &mut self.candidate_excluded_types,
            )),
            "policy" => Some((
                &mut self.candidate_included_policies,
                &mut self.candidate_excluded_policies,
            )),
            "range" => Some((
                &mut self.candidate_included_ranges,
                &mut self.candidate_excluded_ranges,
            )),
            _ => None,
        }
    }

    fn candidate_passes_dimension(&self, candidate: &CandidateState, dimension: &str) -> bool {
        let Some((_included, excluded)) = self.candidate_filter_sets(dimension) else {
            return true;
        };
        if excluded
            .iter()
            .any(|key| candidate.matches_filter(dimension, key))
        {
            return false;
        }
        // Green means the category is visible for this run. Neutral categories
        // remain visible too; only an explicit red/disregarded category hides
        // matching candidates. This keeps a fresh run complete while allowing
        // the operator to progressively hide result classes during review.
        true
    }

    pub fn candidate_filter_disposition(
        &self,
        dimension: &str,
        key: &str,
    ) -> CandidateFilterDisposition {
        let Some((included, excluded)) = self.candidate_filter_sets(dimension) else {
            return CandidateFilterDisposition::Neutral;
        };
        if included.iter().any(|value| value.eq_ignore_ascii_case(key)) {
            CandidateFilterDisposition::Included
        } else if excluded.iter().any(|value| value.eq_ignore_ascii_case(key)) {
            CandidateFilterDisposition::Disregarded
        } else {
            CandidateFilterDisposition::Neutral
        }
    }

    pub fn cycle_candidate_filter(
        &mut self,
        dimension: &str,
        key: &str,
    ) -> Result<CandidateFilterDisposition, String> {
        let current = self.candidate_filter_disposition(dimension, key);
        let Some((included, excluded)) = self.candidate_filter_sets_mut(dimension) else {
            return Err(format!("Unknown candidate filter dimension: {dimension}"));
        };
        let remove_case_insensitive = |set: &mut BTreeSet<String>| {
            if let Some(existing) = set
                .iter()
                .find(|value| value.eq_ignore_ascii_case(key))
                .cloned()
            {
                set.remove(&existing);
            }
        };
        remove_case_insensitive(included);
        remove_case_insensitive(excluded);
        let next = match current {
            CandidateFilterDisposition::Neutral => {
                included.insert(key.to_string());
                CandidateFilterDisposition::Included
            }
            CandidateFilterDisposition::Included => {
                excluded.insert(key.to_string());
                CandidateFilterDisposition::Disregarded
            }
            CandidateFilterDisposition::Disregarded => CandidateFilterDisposition::Neutral,
        };
        Ok(next)
    }

    pub fn clear_candidate_filters(&mut self) {
        self.candidate_source_filter = None;
        self.quick_candidate_source = None;
        self.candidate_range_filter = None;
        self.candidate_included_sources.clear();
        self.candidate_included_types.clear();
        self.candidate_included_policies.clear();
        self.candidate_included_ranges.clear();
        self.candidate_excluded_sources.clear();
        self.candidate_excluded_types.clear();
        self.candidate_excluded_policies.clear();
        self.candidate_excluded_ranges.clear();
    }

    pub fn activate_available_candidate_filters(&mut self) {
        if self.candidate_filter_locked {
            return;
        }
        self.clear_candidate_filters();
        for key in [
            "Recommended",
            "Upscalable",
            "Rejected",
            "Local",
            "Samples",
            "FrontCover",
            "BackCover",
            "ArtistImage",
            "MediaBooklet",
            "Other",
        ] {
            if self.candidate_filter_count("type", key) > 0 {
                self.candidate_included_types.insert(key.to_string());
            }
        }
        for key in ["Acceptable", "Strict"] {
            if self.candidate_filter_count("policy", key) > 0 {
                self.candidate_included_policies.insert(key.to_string());
            }
        }
        for key in [
            "Ideal",
            "UpperRange",
            "Ladder",
            "AboveLadder",
            "LowerRange",
            "BelowMinimum",
        ] {
            if self.candidate_filter_count("range", key) > 0 {
                self.candidate_included_ranges.insert(key.to_string());
            }
        }
    }

    pub fn candidate_filter_count(&self, dimension: &str, key: &str) -> usize {
        self.candidate_filter_count_for(&self.candidates, dimension, key)
    }

    pub fn candidate_filter_count_for(
        &self,
        candidates: &[CandidateState],
        dimension: &str,
        key: &str,
    ) -> usize {
        let candidate_count = candidates
            .iter()
            .filter(|candidate| {
                if self.artist_artwork_mode {
                    candidate.matches_artist_filter(dimension, key)
                } else {
                    candidate.matches_filter(dimension, key)
                }
            })
            .count();
        if dimension == "type" && key.eq_ignore_ascii_case("Samples") {
            return self
                .sources
                .iter()
                .find(|source| source.name.eq_ignore_ascii_case("samples"))
                .map_or(candidate_count, |source| {
                    source.candidate_count.max(candidate_count)
                });
        }
        candidate_count
    }

    pub fn toggle_candidate_comparison(&mut self, index: usize) -> bool {
        if !self
            .candidates
            .iter()
            .any(|candidate| candidate.index == index)
        {
            return false;
        }
        if !self.comparison_candidates.remove(&index) {
            self.comparison_candidates.insert(index);
        }
        true
    }

    pub fn comparison_candidates(&self) -> Vec<&CandidateState> {
        let mut candidates = self
            .candidates
            .iter()
            .filter(|candidate| self.comparison_candidates.contains(&candidate.index))
            .collect::<Vec<_>>();
        if candidates.is_empty()
            && let Some(selected) = self.selected_candidate()
        {
            candidates.push(selected);
        }
        candidates
    }

    pub fn set_candidate_hover(&mut self, index: usize, active: bool) {
        self.hovered_candidate = if self.hover_enabled && active {
            self.candidates
                .iter()
                .any(|candidate| candidate.index == index)
                .then_some(index)
        } else if self.hovered_candidate == Some(index) || !active {
            None
        } else {
            self.hovered_candidate
        };
    }

    pub fn preview_candidate(&self) -> Option<&CandidateState> {
        self.hovered_candidate
            .and_then(|index| self.candidates.iter().find(|item| item.index == index))
            .or_else(|| self.selected_candidate())
    }

    pub fn set_candidate_source_filter(&mut self, source: &str) {
        if self.candidate_filter_locked {
            return;
        }
        self.quick_candidate_source = None;
        self.candidate_source_filter = if source.eq_ignore_ascii_case("all") {
            None
        } else {
            Some(source.to_string())
        };
    }

    pub fn set_candidate_range_filter(&mut self, range: &str) {
        if self.candidate_filter_locked {
            return;
        }
        self.candidate_range_filter = if range.eq_ignore_ascii_case("all") {
            None
        } else {
            Some(range.to_string())
        };
    }

    pub fn set_musicbrainz_artist_filter(&mut self, artist: &str) {
        self.musicbrainz_artist_filter = if artist.eq_ignore_ascii_case("all") {
            None
        } else {
            Some(artist.to_string())
        };
    }

    pub fn set_musicbrainz_release_type_filter(&mut self, release_type: &str) {
        self.musicbrainz_release_type_filter = if release_type.eq_ignore_ascii_case("all") {
            None
        } else {
            Some(release_type.to_string())
        };
    }

    pub fn visible_musicbrainz_results(&self) -> Vec<&MusicBrainzResult> {
        self.musicbrainz_results
            .iter()
            .filter(|item| {
                self.musicbrainz_artist_filter
                    .as_ref()
                    .is_none_or(|artist| item.release_artist.eq_ignore_ascii_case(artist))
            })
            .filter(|item| {
                self.musicbrainz_release_type_filter
                    .as_ref()
                    .is_none_or(|release_type| {
                        item.release_class.eq_ignore_ascii_case(release_type)
                    })
            })
            .collect()
    }

    pub fn set_source_enabled(&mut self, source: &str, enabled: bool) -> Result<(), String> {
        if source.eq_ignore_ascii_case("local") {
            return Err("Local artwork is always available for review.".to_string());
        }
        let mut configured = self
            .config
            .sources
            .cover_sources
            .iter()
            .find(|item| item.eq_ignore_ascii_case(source))
            .cloned();
        if configured.is_none() && enabled && source.eq_ignore_ascii_case("navidrome") {
            configured = Some("navidrome".to_string());
            self.config
                .sources
                .cover_sources
                .push("navidrome".to_string());
        }
        let configured = configured.ok_or_else(|| format!("Unknown artwork source: {source}"))?;
        self.config
            .sources
            .exclude_cover_sources
            .retain(|item| !item.eq_ignore_ascii_case(source));
        if !enabled {
            self.config.sources.exclude_cover_sources.push(configured);
        }
        if let Some(item) = self
            .sources
            .iter_mut()
            .find(|item| item.name.eq_ignore_ascii_case(source))
        {
            item.enabled = enabled;
            item.status = if enabled {
                "Ready".to_string()
            } else {
                "Excluded".to_string()
            };
        }
        Ok(())
    }

    pub fn move_source(&mut self, source: &str, direction: isize) -> Result<(), String> {
        if source.eq_ignore_ascii_case("local") {
            return Err("Local artwork has a fixed review position.".to_string());
        }
        let index = self
            .config
            .sources
            .cover_sources
            .iter()
            .position(|item| item.eq_ignore_ascii_case(source))
            .ok_or_else(|| format!("Unknown artwork source: {source}"))?;
        let target = index
            .saturating_add_signed(direction)
            .min(self.config.sources.cover_sources.len().saturating_sub(1));
        if index != target {
            self.config.sources.cover_sources.swap(index, target);
            let by_name = self
                .sources
                .iter()
                .map(|item| (item.name.to_ascii_lowercase(), item.clone()))
                .collect::<HashMap<_, _>>();
            self.sources = candidate_source_card_names(&self.config)
                .into_iter()
                .filter_map(|name| by_name.get(&name.to_ascii_lowercase()).cloned())
                .collect();
        }
        Ok(())
    }

    pub fn move_source_to(&mut self, source: &str, target: &str) -> Result<(), String> {
        let order = &mut self.config.sources.cover_sources;
        let source_index = order
            .iter()
            .position(|item| item.eq_ignore_ascii_case(source))
            .ok_or_else(|| format!("Unknown artwork source: {source}"))?;
        let target_index = order
            .iter()
            .position(|item| item.eq_ignore_ascii_case(target))
            .ok_or_else(|| format!("Unknown artwork source: {target}"))?;
        if source_index != target_index {
            let moved = order.remove(source_index);
            order.insert(target_index, moved);
            let by_name = self
                .sources
                .iter()
                .map(|item| (item.name.to_ascii_lowercase(), item.clone()))
                .collect::<HashMap<_, _>>();
            self.sources = candidate_source_card_names(&self.config)
                .into_iter()
                .filter_map(|name| by_name.get(&name.to_ascii_lowercase()).cloned())
                .collect();
        }
        Ok(())
    }

    pub fn persist_adjustments_to_config(&mut self) {
        let (sharpen, softness) = self.adjustments.effective_sharpness();
        self.config.output.upscale_adaptive_defaults = self.adjustments.adaptive_defaults;
        self.config.output.upscale_picture_percent = self.adjustments.picture_percent;
        self.config.output.upscale_sharpen_percent = sharpen;
        self.config.output.upscale_softness_percent = softness;
        self.config.output.upscale_contrast_percent = self.adjustments.contrast_percent;
        self.config.output.upscale_exposure_percent = self.adjustments.exposure_percent;
        self.config.output.upscale_brightness_percent = self.adjustments.brightness_percent;
        self.config.output.upscale_gamma_percent = self.adjustments.gamma_percent;
        self.config.output.upscale_color_temperature = self.adjustments.color_temperature;
        self.config.output.upscale_hue_degrees = self.adjustments.hue_degrees;
        self.config.output.upscale_darkness_percent = self.adjustments.darkness_percent;
        // A color sampled from a photo is part of that edit, never a global
        // enhancement default for the rest of the library.
        if self.tint_palette_source.is_empty() {
            self.config.output.upscale_tint_percent = self.adjustments.tint_percent;
            self.config.output.upscale_tint_color = self.adjustments.tint_color.clone();
        }
    }

    pub fn set_primary_adjustments(&mut self, requested: &[String]) {
        let catalog = [
            "Picture",
            "Sharpen",
            "Softness",
            "Contrast",
            "Exposure",
            "Brightness",
            "Gamma",
            "Color",
            "Hue",
            "Darkness",
            "Tint",
        ];
        let mut normalized = Vec::new();
        for value in requested {
            if let Some(canonical) = catalog
                .iter()
                .find(|candidate| candidate.eq_ignore_ascii_case(value.trim()))
                && !normalized
                    .iter()
                    .any(|existing: &String| existing.eq_ignore_ascii_case(canonical))
            {
                normalized.push((*canonical).to_string());
            }
        }
        if normalized.is_empty() {
            normalized.extend(catalog.into_iter().map(str::to_string));
        } else if normalized.len() == 8
            && [
                "Picture",
                "Sharpen",
                "Softness",
                "Contrast",
                "Exposure",
                "Brightness",
                "Gamma",
                "Color",
            ]
            .iter()
            .all(|name| {
                normalized
                    .iter()
                    .any(|value| value.eq_ignore_ascii_case(name))
            })
        {
            // A pre-11-slider preference with every legacy control active should
            // expose the newly added controls without changing custom subsets.
            for name in ["Hue", "Darkness", "Tint"] {
                if !normalized
                    .iter()
                    .any(|value| value.eq_ignore_ascii_case(name))
                {
                    normalized.push(name.to_string());
                }
            }
        }
        self.primary_adjustments = normalized;
    }

    pub fn activate_all_adjustments(&mut self) {
        self.primary_adjustments = default_primary_adjustments();
    }

    pub fn move_primary_adjustment(&mut self, name: &str, direction: isize) -> bool {
        let Some(index) = self
            .primary_adjustments
            .iter()
            .position(|value| value.eq_ignore_ascii_case(name))
        else {
            return false;
        };
        let target = index
            .saturating_add_signed(direction)
            .min(self.primary_adjustments.len().saturating_sub(1));
        if target == index {
            return false;
        }
        self.primary_adjustments.swap(index, target);
        true
    }

    pub fn promote_primary_adjustment(&mut self, name: &str) -> bool {
        let catalog = [
            "Picture",
            "Sharpen",
            "Softness",
            "Contrast",
            "Exposure",
            "Brightness",
            "Gamma",
            "Color",
            "Hue",
            "Darkness",
            "Tint",
        ];
        let Some(canonical) = catalog
            .iter()
            .find(|candidate| candidate.eq_ignore_ascii_case(name))
        else {
            return false;
        };
        if let Some(index) = self
            .primary_adjustments
            .iter()
            .position(|value| value.eq_ignore_ascii_case(canonical))
        {
            self.primary_adjustments.remove(index);
        } else {
            self.primary_adjustments.push((*canonical).to_string());
        }
        true
    }

    pub fn candidate_decision(&self, action: &str) -> Result<Value, String> {
        match action {
            "use" | "write" => {
                let candidate = self
                    .selected_candidate()
                    .ok_or_else(|| "Select an artwork candidate before applying it.".to_string())?;
                let mut decision = self.adjustments.as_decision_fields();
                let object = decision.as_object_mut().ok_or_else(|| {
                    "Unable to create the artwork adjustment decision.".to_string()
                })?;
                object.insert("action".to_string(), json!("use"));
                object.insert("index".to_string(), json!(candidate.index));
                if candidate.image_type == "UploadedCover" {
                    object.insert(
                        "uploaded_cover_path".to_string(),
                        json!(candidate.cache_path),
                    );
                }
                if action == "write" {
                    object.insert("explicit_write".to_string(), json!(true));
                }
                Ok(decision)
            }
            "keep_local" => {
                let candidate = self
                    .candidates
                    .iter()
                    .find(|candidate| candidate.is_local())
                    .ok_or_else(|| "No Local artwork candidate is available.".to_string())?;
                Ok(json!({"action": "use", "index": candidate.index}))
            }
            "clear_bypass" => Ok(json!({"action": "clear_bypass"})),
            "skip_album" => Ok(json!({"action": "skip_album"})),
            "retry_musicbrainz"
                if self.musicbrainz_retry_available || self.musicbrainz_matches_available =>
            {
                Ok(json!({"action": "retry_musicbrainz"}))
            }
            "retry_musicbrainz" => {
                Err("MusicBrainz browsing is not available for this artwork decision.".to_string())
            }
            "back_to_musicbrainz" if self.musicbrainz_back_available => {
                Ok(json!({"action": "back_musicbrainz"}))
            }
            "back_to_musicbrainz" => {
                Err("No MusicBrainz results are available to return to.".to_string())
            }
            _ => Err(format!("Unsupported candidate action: {action}")),
        }
    }

    pub fn fallback_retry_decision(&self, artist: &str, album: &str) -> Result<Value, String> {
        if !self.fallback_active {
            return Err(
                "Fallback refinement is available only during fallback review.".to_string(),
            );
        }
        let artist = artist.trim();
        let album = album.trim();
        if artist.is_empty() || album.is_empty() {
            return Err("Fallback retry requires both Artist and Album.".to_string());
        }
        Ok(json!({"action": "retry", "artist": artist, "album": album}))
    }

    pub fn musicbrainz_result_decision(&self, index: usize) -> Result<Value, String> {
        self.musicbrainz_results
            .iter()
            .find(|item| item.index == index)
            .ok_or_else(|| "The selected MusicBrainz result is no longer available.".to_string())?;
        Ok(json!({"action": "use_musicbrainz_match", "index": index}))
    }

    pub fn musicbrainz_existing_decision(&self) -> Result<Value, String> {
        if self.phase != RunPhase::AwaitingMusicBrainz
            || self.selected_musicbrainz_result.is_some()
            || !std::path::Path::new(&self.musicbrainz_existing_artwork_path).is_file()
        {
            return Err("No matching Existing artwork is available for this track.".to_string());
        }
        let mut decision = self.adjustments.as_decision_fields();
        let object = decision
            .as_object_mut()
            .ok_or_else(|| "Unable to create an Existing artwork decision.".to_string())?;
        object.insert(
            "action".to_string(),
            json!("use_existing_compilation_artwork"),
        );
        object.insert(
            "index".to_string(),
            json!(self.selected_musicbrainz_existing.unwrap_or(0)),
        );
        if !self
            .edit_preview_path
            .starts_with("memory-preview://musicbrainz-existing/")
        {
            object.insert("preserve_source_resolution".to_string(), json!(true));
        }
        Ok(decision)
    }

    pub fn select_musicbrainz_existing(&mut self, index: usize) -> bool {
        if let Some(item) = self.musicbrainz_existing_artworks.get(index) {
            self.musicbrainz_existing_artwork_path
                .clone_from(&item.artwork_path);
            self.musicbrainz_existing_artwork_kind
                .clone_from(&item.kind);
            self.musicbrainz_existing_artwork_title
                .clone_from(&item.title);
            self.selected_musicbrainz_existing = Some(index);
        } else if index != 0 || self.musicbrainz_existing_artwork_path.is_empty() {
            return false;
        }
        if self.phase != RunPhase::AwaitingMusicBrainz
            || self.musicbrainz_existing_artwork_path.trim().is_empty()
        {
            return false;
        }
        self.selected_musicbrainz_result = None;
        self.applied_album_release = None;
        self.hovered_musicbrainz_result = None;
        self.musicbrainz_cover_preview_path.clear();
        self.edit_preview_path.clear();
        self.operation_status =
            "Existing artwork selected · Upscale Preview optional · press Existing to write"
                .to_string();
        self.operation_tone = "green".to_string();
        true
    }

    pub fn select_musicbrainz_result(&mut self, index: usize) -> bool {
        let Some(item) = self
            .musicbrainz_results
            .iter()
            .find(|item| item.index == index)
        else {
            return false;
        };
        let release_title = item.release_title.clone();
        let release_artist = item.release_artist.clone();
        let current = item.current;
        self.applied_album_release = (self.album_apply_ids && self.phase == RunPhase::AwaitingMusicBrainz)
            .then(|| item.release_mbid.clone());
        self.selected_musicbrainz_result = Some(index);
        self.operation_status = if current {
            format!("Current MusicBrainz authority selected · {release_artist} — {release_title}")
        } else {
            format!(
                "Selected MusicBrainz release · {release_artist} — {release_title} · loading cover…"
            )
        };
        self.operation_tone = "magenta".to_string();
        self.push_log(format!(
            "MusicBrainz release selected: index={index} artist={release_artist} title={release_title}"
        ));
        true
    }

    pub fn selected_musicbrainz_result_decision(&mut self) -> Result<Value, String> {
        let index = self.selected_musicbrainz_result.ok_or_else(|| {
            "Select a MusicBrainz release before choosing Use Release.".to_string()
        })?;
        if let Some(item) = self
            .musicbrainz_results
            .iter_mut()
            .find(|item| item.index == index)
        {
            item.visited = true;
        }
        self.musicbrainz_result_decision(index)
    }

    pub fn write_musicbrainz_preview_decision(&self) -> Result<Value, String> {
        if self.phase != RunPhase::AwaitingMusicBrainz {
            return Err("SPLINED is not waiting for a MusicBrainz release.".to_string());
        }
        let uploaded = self.has_uploaded_musicbrainz_cover();
        let index = self.selected_musicbrainz_result.unwrap_or_default();
        if !(uploaded && index == 0)
            && !self
                .musicbrainz_results
                .iter()
                .any(|item| item.index == index)
        {
            return Err("Select a MusicBrainz release with a cover preview.".to_string());
        }
        let cover_path = self.musicbrainz_cover_preview_path.trim();
        if cover_path.is_empty() || !std::path::Path::new(cover_path).is_file() {
            return Err("Wait for the selected MusicBrainz cover preview to load.".to_string());
        }
        let mut decision = self.adjustments.as_decision_fields();
        let object = decision
            .as_object_mut()
            .ok_or_else(|| "Unable to create a MusicBrainz preview write decision.".to_string())?;
        object.insert("action".to_string(), json!("write_musicbrainz_preview"));
        object.insert("index".to_string(), json!(index));
        object.insert("cover_path".to_string(), json!(cover_path));
        object.insert("uploaded".to_string(), json!(uploaded));
        // A plain WRITE uses the downloaded pixels; an Upscale Preview carries
        // the same profile into final preparation rather than reusing a scaled
        // screen image.
        if !self
            .edit_preview_path
            .starts_with("memory-preview://musicbrainz/")
        {
            object.insert("preserve_source_resolution".to_string(), json!(true));
        }
        Ok(decision)
    }

    pub fn musicbrainz_authority_decision(&self) -> Result<Value, String> {
        self.musicbrainz_authority_decision_with_ids(
            &self.musicbrainz_authority.recording_mbid,
            &self.musicbrainz_authority.artist_mbids,
            "",
        )
    }

    pub fn musicbrainz_authority_decision_with_ids(
        &self,
        recording_mbid: &str,
        artist_mbids: &str,
        release_mbid: &str,
    ) -> Result<Value, String> {
        let recording_mbid = recording_mbid.trim();
        let _ = release_mbid;
        let artist_mbids = artist_mbids.trim();
        let artist_parts = artist_mbids
            .split(|ch: char| ch.is_whitespace() || matches!(ch, ',' | ';' | '/' | '\\' | '|'))
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>();
        if !valid_mbid(recording_mbid)
            || artist_parts.is_empty()
            || !artist_parts.iter().all(|part| valid_mbid(part))
        {
            return Err(
                "Enter one canonical MusicBrainz Recording UUID and valid Artist UUIDs."
                    .to_string(),
            );
        }
        Ok(json!({
            "action": "use_musicbrainz_authority",
            "recording_mbid": recording_mbid,
            "artist_mbids": artist_mbids,
            "release_mbid": "",
        }))
    }

    pub fn musicbrainz_leave_unchanged_decision(&self) -> Result<Value, String> {
        if self.phase != RunPhase::AwaitingMusicBrainz {
            return Err("SPLINED is not waiting for a MusicBrainz decision.".to_string());
        }
        Ok(json!({"action": "leave_unchanged"}))
    }

    pub fn musicbrainz_search_decision(&mut self) -> Result<Value, String> {
        if self.phase != RunPhase::AwaitingMusicBrainz || self.operation_busy
            || !(self.musicbrainz_local_first || self.musicbrainz_retry_available)
        {
            return Err("MusicBrainz search is not available for this review.".to_string());
        }
        self.musicbrainz_local_first = false;
        self.musicbrainz_retry_available = false;
        self.operation_busy = true;
        self.operation_status = "Searching MusicBrainz for matching releases…".to_string();
        self.operation_tone = "violet".to_string();
        Ok(json!({"action": "search_musicbrainz"}))
    }

    pub fn apply_runtime_event(&mut self, event: &Value) {
        let name = event.get("event").and_then(Value::as_str).unwrap_or("");
        match name {
            "album_started" => {
                self.phase = RunPhase::Running;
                self.operation_busy = true;
                self.operation_tone = "cyan".to_string();
                self.current_album_path = string_field(event, "album_path");
                self.applied_album_release = None;
                self.album_apply_ids = false;
                self.current_compilation_track_path.clear();
                self.compilation_album_cover_path.clear();
                self.edit_preview_path.clear();
                self.musicbrainz_cover_preview_path.clear();
                self.musicbrainz_local_first = false;
                if let Some(album) = self.library.albums.iter().find(|album| {
                    album
                        .snapshot
                        .path
                        .eq_ignore_ascii_case(&self.current_album_path)
                }) {
                    self.current_artist = album.snapshot.artist.clone();
                    self.current_album = album.snapshot.title.clone();
                    self.current_cover_path = album.snapshot.cover_path.clone();
                }
                self.operation_status = if self.library.albums.iter().any(|album| {
                    album
                        .snapshot
                        .path
                        .eq_ignore_ascii_case(&self.current_album_path)
                        && self.library.is_curated_fallback(album)
                }) {
                    format!(
                        "Loading COMP tracks for {} — {} · matching recordings and releases…",
                        self.current_artist, self.current_album
                    )
                } else {
                    format!(
                        "Processing {} — {}",
                        self.current_artist, self.current_album
                    )
                };
                self.push_log(format!("Processing {}", self.current_album_path));
            }
            "release_resolved" => {
                self.musicbrainz_authority.artist = string_field(event, "artist");
                self.musicbrainz_authority.album = string_field(event, "release");
                self.musicbrainz_authority.release_mbid = string_field(event, "release_mbid");
                self.fallback_active = bool_field(event, "fallback");
                self.fallback_reason = string_field(event, "reason");
                self.fallback_artist = self.musicbrainz_authority.artist.clone();
                self.fallback_album = self.musicbrainz_authority.album.clone();
                self.operation_status =
                    "Authority resolved · searching artwork sources…".to_string();
                self.operation_tone = "violet".to_string();
                self.push_log(format!(
                    "MusicBrainz authority: {} — {}",
                    self.musicbrainz_authority.artist, self.musicbrainz_authority.album
                ));
            }
            "compilation_track_started" => {
                self.applied_album_release = None;
                self.album_apply_ids = false;
                let track_path = string_field(event, "track_path");
                self.current_compilation_track_path = track_path.to_ascii_lowercase();
                self.compilation_album_cover_path = string_field(event, "album_cover_path");
                self.compilation_track_preview_path.clear();
                self.compilation_track_preview_owner.clear();
                let preview = string_field(event, "embedded_artwork_path");
                if !preview.is_empty() {
                    self.set_compilation_track_preview(&track_path, Path::new(&preview));
                }
                let index = event.get("index").and_then(Value::as_u64).unwrap_or(0);
                let total = event.get("total").and_then(Value::as_u64).unwrap_or(0);
                self.operation_status = format!(
                    "Matching COMP track {index} of {total} · {} · checking recording and releases…",
                    Path::new(&track_path)
                        .file_name()
                        .and_then(|value| value.to_str())
                        .unwrap_or(&track_path)
                );
                self.operation_tone = "cyan".to_string();
                self.push_log(format!(
                    "Fallback track {index} of {total}: {}",
                    Path::new(&track_path)
                        .file_name()
                        .and_then(|value| value.to_str())
                        .unwrap_or(&track_path)
                ));
            }
            "compilation_track_completed" => {
                let track_path = string_field(event, "track_path");
                let action = string_field(event, "action");
                let written = action.eq_ignore_ascii_case("EmbeddedReplaced")
                    || action.eq_ignore_ascii_case("EmbeddedExisting");
                if written {
                    if self.current_compilation_track_path.eq_ignore_ascii_case(&track_path)
                        || self.compilation_track_preview_owner.eq_ignore_ascii_case(&track_path)
                    {
                        self.clear_compilation_track_preview(&track_path);
                        self.edit_preview_path.clear();
                        self.embedded_thumbnail_preview_path.clear();
                        self.embedded_thumbnail_owner_key.clear();
                        let preview = string_field(event, "embedded_artwork_path");
                        if !preview.is_empty() {
                            self.set_compilation_track_preview(&track_path, Path::new(&preview));
                        }
                    }
                    self.service_status = if string_field(event, "batch_state") == "unresolved" {
                        "COMP artwork embedded and verified · track identity remains unresolved".into()
                    } else {
                        "COMP artwork embedded and verified in the selected track".into()
                    };
                    self.library.note_catalog_evidence_changed();
                    for album in &mut self.library.albums {
                        for track in &mut album.snapshot.compilation_tracks {
                            if track.path.eq_ignore_ascii_case(&track_path) {
                                track.embedded_artwork_recorded = true;
                                self.library
                                    .artist_classification_index
                                    .dirty_album_paths
                                    .insert(album.snapshot.path.to_lowercase());
                            }
                        }
                    }
                    let width = event.get("width").and_then(Value::as_u64).unwrap_or(0) as u32;
                    let height = event.get("height").and_then(Value::as_u64).unwrap_or(0) as u32;
                    if width > 0 && height > 0 {
                        self.recent_completed_compilation_track =
                            Some((track_path.clone(), width, height));
                    }
                }
                self.push_log(format!(
                    "{} fallback track {}",
                    if written { "Saved" } else { "Reviewed" },
                    Path::new(&track_path)
                        .file_name()
                        .and_then(|value| value.to_str())
                        .unwrap_or(&track_path)
                ));
            }
            "compilation_track_skipped" => self.push_log(format!(
                "Skipped fallback track {} ({})",
                Path::new(&string_field(event, "track_path"))
                    .file_name()
                    .and_then(|value| value.to_str())
                    .unwrap_or("unknown track"),
                string_field(event, "reason")
            )),
            "compilation_existing_artwork" => self.push_log(format!(
                "Existing embedded artwork verified for the same recording: {}",
                string_field(event, "source_track_path")
            )),
            "candidates" => {
                self.apply_candidates(event);
                if self
                    .selected_candidate()
                    .is_some_and(|candidate| candidate.source == "existing")
                {
                    self.operation_status = "Existing embedded cover verified for this Recording and Artist · choose Existing to copy it".to_string();
                    self.operation_tone = "green".to_string();
                } else {
                    self.operation_status = format!(
                        "Evaluating {} candidate image{}…",
                        self.candidates.len(),
                        if self.candidates.len() == 1 { "" } else { "s" }
                    );
                    self.operation_tone = "violet".to_string();
                }
            }
            "decision_required" => {
                self.phase = RunPhase::AwaitingCandidate;
                // The runtime is paused on user input here. Keep the status visible, but do
                // not treat the pause as an active operation: candidate comparison, editing,
                // Upscale Preview, and the final decision must remain interactive.
                self.operation_busy = false;
                self.musicbrainz_matches_available =
                    bool_field(event, "musicbrainz_matches_available");
                let existing = self
                    .selected_candidate()
                    .is_some_and(|candidate| candidate.source == "existing");
                self.operation_status = if existing {
                    "Existing embedded cover verified · choose Existing to copy it or MusicBrainz for other art".to_string()
                } else if self.musicbrainz_matches_available {
                    "Choose artwork or open MusicBrainz results".to_string()
                } else {
                    "Waiting for an artwork decision".to_string()
                };
                self.operation_tone = if existing { "green" } else { "orange" }.to_string();
                self.musicbrainz_back_available = bool_field(event, "musicbrainz_back_available");
                if !self.musicbrainz_back_available
                    || event.get("applied_release").and_then(Value::as_str) != self.applied_album_release.as_deref()
                {
                    self.applied_album_release = None;
                    self.album_apply_ids = false;
                }
                self.push_log("Artwork decision required.".to_string());
            }
            "musicbrainz_matches" => self.apply_musicbrainz_matches(event),
            "musicbrainz_authority_error" => {
                let message = string_field(event, "message");
                self.last_error = Some(message.clone());
                self.musicbrainz_identity_status = "invalid".to_string();
                self.musicbrainz_identity_message = message.clone();
                self.operation_status = format!("MusicBrainz ID validation failed · {message}");
                self.operation_tone = "red".to_string();
                self.push_log(format!("MusicBrainz authority rejected: {message}"));
            }
            "album_completed" => {
                self.applied_album_release = None;
                self.album_apply_ids = false;
                self.phase = RunPhase::Running;
                self.run_completed = self.run_completed.saturating_add(1);
                self.operation_status = format!(
                    "Completed {} of {} · preparing the next album…",
                    self.run_completed, self.run_total
                );
                self.operation_tone = "green".to_string();
                self.push_log(format!(
                    "Completed {} ({})",
                    string_field(event, "album_path"),
                    string_field(event, "action")
                ));
            }
            "album_postponed" => self.push_log(format!(
                "Postponed {} until its timeout expires.",
                string_field(event, "album_path")
            )),
            "album_skipped" => {
                self.run_skipped = self.run_skipped.saturating_add(1);
                let reason = string_field(event, "reason");
                self.operation_result = format!("Album skipped · {reason}");
                self.push_log(format!("Skipped {} ({reason})", string_field(event, "album_path")));
            }
            "album_error" | "scan_error" => {
                let message = string_field(event, "message");
                self.run_failed = self.run_failed.saturating_add(1);
                self.last_error = Some(message.clone());
                self.operation_status = format!("Processing error · {message}");
                self.operation_result.clone_from(&self.operation_status);
                self.operation_tone = "red".to_string();
                self.push_log(format!("ERROR: {message}"));
            }
            "activity" => {
                let message = string_field(event, "message");
                self.operation_status = message.clone();
                self.push_log(message);
            }
            "post_cover_timing" => {
                self.operation_status = "Saving library status and artwork history…".to_string();
                self.operation_tone = "magenta".to_string();
                self.push_log("Saved library status and artwork history.".to_string());
            }
            "source_results_restored" => {
                self.phase = RunPhase::AwaitingCandidate;
                self.operation_busy = false;
                self.operation_status =
                    "Artwork candidates restored · waiting for a decision".to_string();
                self.operation_tone = "orange".to_string();
                self.push_log("Returned to the cached artwork source results.".to_string());
            }
            "provider_timing" => {
                let source = string_field(event, "source");
                self.operation_status =
                    format!("Searching {} · {}", source, string_field(event, "status"));
                self.operation_tone = "violet".to_string();
                if let Some(item) = self
                    .sources
                    .iter_mut()
                    .find(|item| item.name.eq_ignore_ascii_case(&source))
                {
                    item.status = string_field(event, "status");
                }
            }
            _ if !name.is_empty() => self.push_log(name.replace('_', " ")),
            _ => {}
        }
    }

    fn apply_candidates(&mut self, event: &Value) {
        self.comparison_candidates.clear();
        self.hovered_candidate = None;
        self.quick_candidate_source = None;
        let items = event
            .get("items")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        self.candidates = items
            .iter()
            .filter_map(|item| {
                let index = item.get("index")?.as_u64()? as usize;
                let width = item.get("width").and_then(Value::as_u64).unwrap_or(0);
                let height = item.get("height").and_then(Value::as_u64).unwrap_or(0);
                Some(CandidateState {
                    index,
                    source: string_field(item, "source"),
                    dimensions: format!("{width} × {height}"),
                    width: width as u32,
                    height: height as u32,
                    projected_width: item
                        .get("projected_width")
                        .and_then(Value::as_u64)
                        .unwrap_or(width) as u32,
                    projected_height: item
                        .get("projected_height")
                        .and_then(Value::as_u64)
                        .unwrap_or(height) as u32,
                    source_range_class: string_field(item, "source_range_class"),
                    range_class: string_field(item, "range_class"),
                    policy_status: string_field(item, "policy_status"),
                    policy_reason: string_field(item, "policy_reason"),
                    image_type: string_field(item, "image_type"),
                    cache_path: string_field(item, "cache_path"),
                    url: string_field(item, "url"),
                    local_origin: string_field(item, "local_origin"),
                    acceptable: item
                        .get("acceptable")
                        .and_then(Value::as_bool)
                        .unwrap_or(true),
                    strict_override_active: bool_field(item, "strict_override_active"),
                    upscaled: bool_field(item, "upscaled"),
                    approved: bool_field(item, "approved"),
                    recommended: item
                        .get("recommended")
                        .and_then(Value::as_bool)
                        .unwrap_or(false),
                    selected: false,
                })
            })
            .collect();
        let selected = event
            .get("recommended_index")
            .and_then(Value::as_u64)
            .map(|value| value as usize)
            .or_else(|| self.candidates.first().map(|item| item.index));
        if let Some(index) = selected {
            self.select_candidate(index);
            self.comparison_candidates.insert(index);
        }
        self.fallback_active = bool_field(event, "fallback");
        self.fallback_reason = string_field(event, "fallback_reason");
        self.musicbrainz_retry_available = bool_field(event, "musicbrainz_retry_available");
        self.musicbrainz_matches_available = bool_field(event, "musicbrainz_matches_available");
        self.musicbrainz_back_available = bool_field(event, "musicbrainz_back_available");
        for source in &mut self.sources {
            source.candidate_count = if source.name.eq_ignore_ascii_case("local") {
                self.candidates
                    .iter()
                    .filter(|item| item.is_local())
                    .count()
            } else {
                self.candidates
                    .iter()
                    .filter(|item| item.source.eq_ignore_ascii_case(&source.name))
                    .count()
            };
            source.cover_candidate_count = source.candidate_count;
        }
        // A running scan emits Samples as real runtime candidates so the visible
        // indexes and the decision queue share one authority. Idle browsing still
        // discovers Samples directly from disk without launching a provider run.
        if self.phase == RunPhase::Idle {
            self.load_focused_album_samples();
        }
        self.activate_available_candidate_filters();
        self.push_log(format!(
            "Found {} artwork candidates.",
            self.candidates.len()
        ));
    }

    pub fn has_uploaded_musicbrainz_cover(&self) -> bool {
        !self.musicbrainz_uploaded_cover_path.is_empty()
            && self.musicbrainz_cover_preview_path == self.musicbrainz_uploaded_cover_path
    }

    pub fn has_compilation_artist_scope(&self) -> bool {
        !self.compilation_report_artist.is_empty()
            || (self.library.view == LibraryView::Artists && self.library.focused_artist.is_some())
    }

    fn apply_musicbrainz_matches(&mut self, event: &Value) {
        self.musicbrainz_uploaded_cover_path.clear();
        self.musicbrainz_local_first = bool_field(event, "local_first");
        self.musicbrainz_retry_available = bool_field(event, "lookup_incomplete");
        self.musicbrainz_existing_artwork_path = string_field(event, "existing_artwork_path");
        self.musicbrainz_existing_artwork_kind = string_field(event, "existing_artwork_kind");
        self.musicbrainz_existing_artwork_title = string_field(event, "existing_artwork_title");
        let comp = bool_field(event, "compilation_track");
        self.musicbrainz_existing_artworks = event
            .get("existing_artwork_items")
            .and_then(Value::as_array)
            .map(|items| {
                items
                    .iter()
                    .map(|item| MusicBrainzExistingArtwork {
                        track_path: string_field(item, "track_path"),
                        artwork_path: string_field(item, "artwork_path"),
                        kind: string_field(item, "kind"),
                        title: string_field(item, "title"),
                        release_mbid: string_field(item, "release_mbid"),
                    })
                    .filter(|item| !item.artwork_path.is_empty() && (!comp || matches!(
                        item.kind.as_str(), "embedded-track" | "artist-album-cover" | "artist-album-cover-title"
                    )))
                    .collect()
            })
            .unwrap_or_default();
        if self.musicbrainz_existing_artworks.is_empty()
            && !self.musicbrainz_existing_artwork_path.is_empty()
            && (!comp || matches!(self.musicbrainz_existing_artwork_kind.as_str(),
                "embedded-track" | "artist-album-cover" | "artist-album-cover-title"))
        {
            self.musicbrainz_existing_artworks
                .push(MusicBrainzExistingArtwork {
                    track_path: String::new(),
                    artwork_path: self.musicbrainz_existing_artwork_path.clone(),
                    kind: self.musicbrainz_existing_artwork_kind.clone(),
                    title: self.musicbrainz_existing_artwork_title.clone(),
                    release_mbid: String::new(),
                });
        }
        if comp && self.musicbrainz_existing_artworks.is_empty() {
            self.musicbrainz_existing_artwork_path.clear();
            self.musicbrainz_existing_artwork_kind.clear();
            self.musicbrainz_existing_artwork_title.clear();
            self.musicbrainz_local_first = false;
        }
        let preferred = self.compilation_preferred_album.as_deref()
            .filter(|_| comp && self.has_compilation_artist_scope())
            .and_then(|folder| self.musicbrainz_existing_artworks.iter().position(|item|
                item.kind.starts_with("artist-album-cover") && Path::new(&item.track_path).parent() == Some(folder)
            ));
        self.selected_musicbrainz_existing =
            preferred.or_else(|| (!self.musicbrainz_existing_artworks.is_empty()).then_some(0));
        self.hovered_musicbrainz_existing = None;
        if let Some(first) = self.selected_musicbrainz_existing.and_then(|index| self.musicbrainz_existing_artworks.get(index)) {
            self.musicbrainz_existing_artwork_path
                .clone_from(&first.artwork_path);
            self.musicbrainz_existing_artwork_kind
                .clone_from(&first.kind);
            self.musicbrainz_existing_artwork_title
                .clone_from(&first.title);
        }
        self.phase = RunPhase::AwaitingMusicBrainz;
        // As with artwork review, this is a user-decision pause rather than background work.
        self.operation_busy = false;
        self.selected_musicbrainz_result = None;
        self.hovered_musicbrainz_result = None;
        // A filter chosen for the previous track or authority must never hide a
        // newly delivered result set. Each lookup opens as a complete All / All
        // page; the operator can then narrow that page deliberately.
        self.musicbrainz_artist_filter = None;
        self.musicbrainz_release_type_filter = None;
        self.edit_preview_path.clear();
        self.musicbrainz_cover_preview_path.clear();
        self.musicbrainz_hover_preview_path.clear();
        self.musicbrainz_hover_preview_index = None;
        self.musicbrainz_hover_preview_loading = None;
        self.musicbrainz_preview_cache.clear();
        self.musicbrainz_missing_cover.clear();
        self.musicbrainz_preview_inflight.clear();
        self.musicbrainz_authority = MusicBrainzAuthority {
            artist: string_field(event, "album_artist"),
            album: string_field(event, "album"),
            recording_mbid: string_field(event, "authority_recording_mbid"),
            artist_mbids: string_field(event, "authority_artist_mbids"),
            release_mbid: string_field(event, "authority_release_mbid"),
            release_title: string_field(event, "authority_release_title"),
            release_artist: string_field(event, "authority_release_artist"),
        };
        self.musicbrainz_identity_status = string_field(event, "identity_status");
        if self.musicbrainz_identity_status.is_empty() {
            self.musicbrainz_identity_status = "pending".to_string();
        }
        self.musicbrainz_identity_message = string_field(event, "identity_message");
        self.musicbrainz_recording_status = string_field(event, "recording_status");
        self.musicbrainz_artist_status = string_field(event, "artist_status");
        self.musicbrainz_focused_artist_mbid = string_field(event, "focused_artist_mbid");
        self.musicbrainz_friendly_artist = string_field(event, "friendly_artist");
        self.musicbrainz_advanced_artist = string_field(event, "advanced_artist");
        self.album_apply_ids = bool_field(event, "album_apply_ids") && !comp;
        self.applied_album_release = None;
        self.musicbrainz_friendly_title = string_field(event, "friendly_title");
        self.musicbrainz_used_fuzzy_search = bool_field(event, "used_fuzzy_search");
        if bool_field(event, "compilation_track") {
            self.fallback_active = true;
            // The editable search identity must describe the track that produced
            // these results. Leaving values from the previously processed album
            // makes a selected compilation track appear to belong to that album.
            let track_artist = string_field(event, "artist");
            let focused_track_artist = string_field(event, "focused_artist");
            let track_title = string_field(event, "title");
            self.fallback_artist = if !focused_track_artist.trim().is_empty() {
                focused_track_artist
            } else if track_artist.trim().is_empty() {
                self.musicbrainz_authority.artist.clone()
            } else {
                track_artist
            };
            self.fallback_album = if track_title.trim().is_empty() {
                self.musicbrainz_authority.album.clone()
            } else {
                track_title
            };
        }
        self.musicbrainz_results = event
            .get("items")
            .and_then(Value::as_array)
            .into_iter()
            .flatten()
            .filter_map(|item| {
                Some(MusicBrainzResult {
                    index: item.get("index")?.as_u64()? as usize,
                    recording_mbid: string_field(item, "recording_mbid"),
                    verified_recording_id: bool_field(item, "verified_recording_id"),
                    recording_title: string_field(item, "recording_title"),
                    recording_artist: string_field(item, "recording_artist"),
                    score: item
                        .get("score")
                        .and_then(Value::as_u64)
                        .unwrap_or(100)
                        .min(100) as u16,
                    release_title: string_field(item, "release_title"),
                    release_artist: string_field(item, "release_artist"),
                    release_date: string_field(item, "release_date"),
                    release_class: string_field(item, "release_class"),
                    country: string_field(item, "country"),
                    resolution: string_field(item, "resolution"),
                    release_mbid: string_field(item, "release_mbid"),
                    release_group_mbid: string_field(item, "release_group_mbid"),
                    release_group_title: string_field(item, "release_group_title"),
                    url: string_field(item, "url"),
                    current: item
                        .get("current")
                        .and_then(Value::as_bool)
                        .unwrap_or(false),
                    visited: item
                        .get("visited")
                        .and_then(Value::as_bool)
                        .unwrap_or(false),
                })
            })
            .collect();
        // Rank whole release families by their best match. Sorting editions
        // independently can split one family into several visible groups.
        let mut family_rank = HashMap::<String, (u16, bool, u8)>::new();
        for item in &self.musicbrainz_results {
            let rank = family_rank
                .entry(musicbrainz_release_family_id(item))
                .or_insert((0, false, u8::MAX));
            rank.0 = rank.0.max(item.score);
            rank.1 |= musicbrainz_artist_album_preferred(item);
            rank.2 = rank.2.min(musicbrainz_release_class_rank(item));
        }
        self.musicbrainz_results.sort_by(|left, right| {
            let left_family = musicbrainz_release_family_id(left);
            let right_family = musicbrainz_release_family_id(right);
            let left_rank = family_rank[&left_family];
            let right_rank = family_rank[&right_family];
            let left_section = musicbrainz_match_section(left_rank.0, left_rank.1);
            let right_section = musicbrainz_match_section(right_rank.0, right_rank.1);
            left_section
                .cmp(&right_section)
                .then_with(|| right_rank.0.cmp(&left_rank.0))
                .then_with(|| right_rank.1.cmp(&left_rank.1))
                .then_with(|| left_rank.2.cmp(&right_rank.2))
                .then_with(|| {
                    musicbrainz_release_family_title(left)
                        .cmp(&musicbrainz_release_family_title(right))
                })
                .then_with(|| left_family.cmp(&right_family))
                .then_with(|| right.score.cmp(&left.score))
                .then_with(|| country_rank(&left.country).cmp(&country_rank(&right.country)))
                .then_with(|| left.release_date.cmp(&right.release_date))
                .then_with(|| left.release_mbid.cmp(&right.release_mbid))
        });
        let release_family_count = self
            .musicbrainz_results
            .iter()
            .map(musicbrainz_release_family_id)
            .collect::<HashSet<_>>()
            .len();
        let notice = string_field(event, "notice");
        self.operation_status = if self.musicbrainz_local_first {
            if notice.is_empty() {
                "Verified local artwork is ready · select it or search MusicBrainz".to_string()
            } else {
                notice.clone()
            }
        } else if self.musicbrainz_identity_status == "failed" {
            format!(
                "MB Failed · {}",
                if self.musicbrainz_identity_message.trim().is_empty() {
                    "No validated MusicBrainz identity or recovery result"
                } else {
                    self.musicbrainz_identity_message.as_str()
                }
            )
        } else if self.musicbrainz_retry_available {
            format!(
                "MusicBrainz lookup incomplete · {} editions available · use Retry MusicBrainz",
                self.musicbrainz_results.len(),
            )
        } else if self.musicbrainz_used_fuzzy_search && self.musicbrainz_identity_status == "valid"
        {
            format!(
                "MusicBrainz Recording ID verified · same-artist title suggestions available · {release_family_count} release {}",
                if release_family_count == 1 {
                    "family"
                } else {
                    "families"
                }
            )
        } else if self.musicbrainz_used_fuzzy_search {
            format!(
                "MusicBrainz ID mismatch · Artist-restricted title recovery ready · {release_family_count} release {}",
                if release_family_count == 1 {
                    "family"
                } else {
                    "families"
                }
            )
        } else if !notice.is_empty() {
            notice.clone()
        } else if self.musicbrainz_results.is_empty() {
            if self.musicbrainz_identity_status == "valid" {
                "MusicBrainz IDs verified · no eligible official releases; MB INFO opens the artist page".to_string()
            } else {
                "MusicBrainz Recording-ID lookup complete · no matching releases found".to_string()
            }
        } else {
            format!(
                "MusicBrainz Recording-ID results ready · {release_family_count} release {} · {} edition{}",
                if release_family_count == 1 {
                    "family"
                } else {
                    "families"
                },
                self.musicbrainz_results.len(),
                if self.musicbrainz_results.len() == 1 {
                    ""
                } else {
                    "s"
                }
            )
        };
        self.operation_tone = if self.musicbrainz_local_first {
            "green".to_string()
        } else if self.musicbrainz_retry_available {
            "orange".to_string()
        } else {
            match self.musicbrainz_identity_status.as_str() {
                "valid" => "green",
                "invalid" | "failed" => "red",
                _ => "orange",
            }
            .to_string()
        };
        self.push_log(format!(
            "MusicBrainz Recording-ID lookup returned {release_family_count} release families and {} editions.",
            self.musicbrainz_results.len(),
        ));
        if !notice.is_empty() {
            self.push_log(notice);
        }
    }

    pub fn push_log(&mut self, message: String) {
        if message.trim().is_empty() {
            return;
        }
        self.log.push(message);
        const MAX_LOG_ROWS: usize = 400;
        if self.log.len() > MAX_LOG_ROWS {
            self.log.drain(0..self.log.len() - MAX_LOG_ROWS);
        }
    }
}

fn sanitize_sample_component(value: &str) -> String {
    let mut sanitized = String::with_capacity(value.len());
    for character in value.trim().chars() {
        if character.is_control()
            || matches!(
                character,
                '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*'
            )
        {
            sanitized.push('_');
        } else {
            sanitized.push(character);
        }
    }
    let sanitized = sanitized.trim().trim_end_matches([' ', '.']).to_string();
    if sanitized.is_empty() {
        "unknown".to_string()
    } else {
        sanitized
    }
}

fn count_artist_sample_images(artist_dir: &Path) -> usize {
    let Ok(albums) = fs::read_dir(artist_dir) else {
        return 0;
    };
    albums
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.is_dir())
        .filter_map(|album| fs::read_dir(album).ok())
        .flat_map(|entries| entries.filter_map(Result::ok))
        .map(|entry| entry.path())
        .filter(|path| {
            path.is_file()
                && path
                    .extension()
                    .and_then(|value| value.to_str())
                    .is_some_and(|extension| {
                        matches!(
                            extension.to_ascii_lowercase().as_str(),
                            "jpg" | "jpeg" | "png" | "webp"
                        )
                    })
        })
        .count()
}

fn string_field(value: &Value, name: &str) -> String {
    value
        .get(name)
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string()
}

fn default_primary_adjustments() -> Vec<String> {
    [
        "Picture",
        "Sharpen",
        "Softness",
        "Contrast",
        "Exposure",
        "Brightness",
        "Gamma",
        "Color",
        "Hue",
        "Darkness",
        "Tint",
    ]
    .into_iter()
    .map(str::to_string)
    .collect()
}

fn valid_mbid(value: &str) -> bool {
    let bytes = value.as_bytes();
    bytes.len() == 36
        && bytes.iter().enumerate().all(|(index, value)| match index {
            8 | 13 | 18 | 23 => *value == b'-',
            _ => value.is_ascii_hexdigit(),
        })
}

fn range_filter_matches(value: &str, filter: &str) -> bool {
    let normalize = |value: &str| {
        let token = value
            .chars()
            .filter(|character| character.is_ascii_alphanumeric())
            .flat_map(char::to_lowercase)
            .collect::<String>();
        match token.as_str() {
            "upper" => "upperrange".to_string(),
            "lower" => "lowerrange".to_string(),
            "above" => "aboveladder".to_string(),
            "below" => "belowminimum".to_string(),
            _ => token,
        }
    };
    let value = normalize(value);
    let filter = normalize(filter);
    value == filter
}

fn bool_field(value: &Value, name: &str) -> bool {
    value.get(name).and_then(Value::as_bool).unwrap_or(false)
}

fn musicbrainz_release_family_title(item: &MusicBrainzResult) -> String {
    if item.release_group_title.trim().is_empty() {
        item.release_title.trim().to_ascii_lowercase()
    } else {
        item.release_group_title.trim().to_ascii_lowercase()
    }
}

fn musicbrainz_release_class_rank(item: &MusicBrainzResult) -> u8 {
    match item.release_class.trim().to_ascii_lowercase().as_str() {
        "album" => 0,
        "single" => 1,
        "ep" => 2,
        "soundtrack" => 3,
        "compilation" => 4,
        "broadcast" => 5,
        _ => 6,
    }
}

pub fn musicbrainz_artist_album_preferred(item: &MusicBrainzResult) -> bool {
    fn artist_key(value: &str) -> String {
        let compact = value
            .replace('&', "and")
            .chars()
            .flat_map(char::to_lowercase)
            .filter(|character| character.is_alphanumeric())
            .collect::<String>();
        compact.strip_prefix("the").unwrap_or(&compact).to_string()
    }
    (item.release_class.eq_ignore_ascii_case("album")
        || item.release_class.eq_ignore_ascii_case("compilation"))
        && !item.release_artist.trim().is_empty()
        && artist_key(&item.release_artist) == artist_key(&item.recording_artist)
}

pub fn musicbrainz_match_section(score: u16, artist_priority: bool) -> u8 {
    if score >= 90 {
        0
    } else if artist_priority {
        1
    } else {
        2
    }
}

pub struct MusicBrainzReviewRow<'a> {
    pub result: &'a MusicBrainzResult,
    pub section: u8,
    pub group_start: bool,
}

/// Order the visible edition rows by section, best family score, family ID,
/// edition score, and release ID. The browser COMP review uses this order too.
pub fn order_musicbrainz_review_results(
    mut results: Vec<&MusicBrainzResult>,
    artist_first: bool,
) -> Vec<MusicBrainzReviewRow<'_>> {
    let section = |score, preferred| {
        if artist_first {
            if preferred { 0 } else if score >= 90 { 1 } else { 2 }
        } else {
            musicbrainz_match_section(score, preferred)
        }
    };
    let mut families = HashMap::<String, (u16, bool)>::new();
    for item in &results {
        let family = families.entry(musicbrainz_release_family_id(item)).or_default();
        family.0 = family.0.max(item.score);
        family.1 |= musicbrainz_artist_album_preferred(item);
    }
    results.sort_by(|left, right| {
        let left_group = musicbrainz_release_family_id(left);
        let right_group = musicbrainz_release_family_id(right);
        let (left_score, left_preferred) = families[&left_group];
        let (right_score, right_preferred) = families[&right_group];
        section(left_score, left_preferred).cmp(&section(right_score, right_preferred))
            .then_with(|| right_score.cmp(&left_score))
            .then_with(|| left_group.cmp(&right_group))
            .then_with(|| right.score.cmp(&left.score))
            .then_with(|| left.release_mbid.cmp(&right.release_mbid))
    });
    let mut previous_group = None;
    results.into_iter().map(|result| {
        let group = musicbrainz_release_family_id(result);
        let (score, preferred) = families[&group];
        let group_start = previous_group.as_ref() != Some(&group);
        previous_group = Some(group);
        MusicBrainzReviewRow {
            result, section: section(score, preferred), group_start,
        }
    }).collect()
}

fn musicbrainz_release_family_id(item: &MusicBrainzResult) -> String {
    if item.release_group_mbid.trim().is_empty() {
        item.release_mbid.to_ascii_lowercase()
    } else {
        item.release_group_mbid.to_ascii_lowercase()
    }
}

fn country_rank(country: &str) -> u8 {
    if country.eq_ignore_ascii_case("US") {
        0
    } else if country.trim().is_empty() {
        2
    } else {
        1
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::media_database::MediaTrackSnapshot;
    use tempfile::TempDir;

    fn album(key: &str, artist: &str, title: &str, status: &str) -> MediaAlbumSnapshot {
        MediaAlbumSnapshot {
            album_key: key.to_string(),
            artist: artist.to_string(),
            tagged_artist: artist.to_string(),
            title: title.to_string(),
            path: format!(r"C:\Music\{artist}\{title}"),
            representative_file: format!(r"C:\Music\{artist}\{title}\01.flac"),
            status: status.to_string(),
            compilation: false,
            compilation_track_art_eligible: false,
            compilation_tracks: Vec::<MediaTrackSnapshot>::new(),
            track_count: 1,
            compilation_completed_tracks: 0,
            release_year: "2024".to_string(),
            artist_mbid: String::new(),
            album_mbid: String::new(),
            release_group_mbid: String::new(),
            has_local_artwork: false,
            local_artwork_files: Vec::new(),
            cover_path: String::new(),
            cover_name: String::new(),
            cover_format: String::new(),
            cover_width: 0,
            cover_height: 0,
            root_files: 1,
            cover_files: 0,
            processed_at: None,
            timeout_until: None,
            selected_source: None,
        }
    }

    fn library() -> LibraryState {
        LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![
                album("a", "Alpha", "Fresh", "unprocessed"),
                album("b", "Alpha", "Done", "processed"),
                album("c", "Beta", "Paused", "timeout"),
                album("d", "Gamma", "No", "bypassed"),
                album("e", "Delta", "Resume", "incomplete"),
            ],
        })
        .unwrap()
    }

    fn artist_library() -> LibraryState {
        let mut state = library();
        for album in &mut state.albums {
            album.snapshot.album_mbid = format!("release-{}", album.snapshot.album_key);
        }
        state
    }

    #[test]
    fn art004_artist_state_filters_can_hide_every_row_without_changing_inventory() {
        let mut state = artist_library();
        let total = state.artist_inventory_count();
        assert!(total > 0);
        assert!(!state.rows().is_empty());

        for filter in all_status_filters() {
            if filter != StatusFilter::Unprocessed {
                state.toggle_status_filter(filter);
            }
        }
        assert!(state.status_filters.is_empty());
        assert!(state.rows().is_empty());
        assert_eq!(state.artist_inventory_count(), total);

        state.set_status_filters([]);
        assert!(state.rows().is_empty());
        state.toggle_status_filter(StatusFilter::Incomplete);
        assert!(!state.rows().is_empty());
        assert_eq!(state.artist_inventory_count(), total);
    }

    #[test]
    fn media_file_list_order_matches_webgui() {
        let mut albums = ["100% Pure Dance", "90s HITS", "100 R&B Classics", "18 Screamers"];
        albums.sort_by(|left, right| super::compare_media_names(left, right));
        assert_eq!(albums, ["18 Screamers", "90s HITS", "100 R&B Classics", "100% Pure Dance"]);
        let mut tracks = ["1-100 Track", "1-11 Track", "1-02 Track", "1-10 Track"];
        tracks.sort_by(|left, right| super::compare_media_names(left, right));
        assert_eq!(tracks, ["1-02 Track", "1-10 Track", "1-11 Track", "1-100 Track"]);
    }

    #[test]
    fn fallback_rows_use_only_static_art_from_the_album_folder() {
        let mut release = album("release", "Alpha", "Release", "processed");
        release.album_mbid = "release-id".to_string();
        release.cover_path = r"C:\Music\Alpha\Release\cover.png".to_string();
        let mut fallback = album("fallback", "Alpha", "Compilation", "processed");
        fallback.path = r"C:\Music\Alpha\Compilation".into();
        fallback.cover_path = r"C:\Music\Alpha\Compilation\cover.jpg".to_string();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![release, fallback],
        })
        .unwrap();
        assert_eq!(
            state.album_artwork_paths.get("release").map(String::as_str),
            Some(r"C:\Music\Alpha\Release\cover.png")
        );
        let rows = state.fallback_album_rows();
        let row = rows.iter().find(|row| row.key == "fallback").unwrap();
        assert_eq!(row.artwork_path, r"C:\Music\Alpha\Compilation\cover.jpg");
        state.set_album_artwork_path("fallback", Path::new(r"C:\Cache\navidrome.png"));
        let row = state.fallback_album_rows().into_iter().find(|row| row.key == "fallback").unwrap();
        assert_eq!(row.artwork_path, r"C:\Music\Alpha\Compilation\cover.jpg");
        let fallback = state.albums.iter_mut().find(|album| album.snapshot.album_key == "fallback").unwrap();
        fallback.snapshot.cover_path = r"C:\Music\Alpha\Compilation\cover.webp".into();
        let row = state.fallback_album_rows().into_iter().find(|row| row.key == "fallback").unwrap();
        assert!(row.artwork_path.is_empty());
    }

    #[test]
    fn webgui_album_modes_count_owners_but_preserve_guest_overviews() {
        let mut directory = crate::navidrome_library::Directory::default();
        let key = "nd:home:1:record";
        for name in ["Owner", "Guest"] {
            directory.ids.insert(name.into(), name.into());
            directory.albums.entry(name.into()).or_default().insert(key.into());
        }
        directory.owners.entry("Owner".into()).or_default().insert(key.into());
        let snapshot = MediaSnapshot {
            artist_catalog: Some(crate::media_database::ArtistCatalogInventory::connected(Arc::new(directory))),
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![album(key, "Owner", "Duet", "processed")],
        };
        let mut state = LibraryState::from_snapshot(snapshot.clone()).unwrap();
        state.set_top_level_view(LibraryView::Artists);
        state.focused_artist = Some("Guest".into());
        state.artist_album_view = ArtistAlbumView::default();
        assert_eq!(state.artist_album_view.action(), "Albums");
        assert_eq!(state.rows().len(), 2);
        assert_eq!(state.rows().iter().find(|row| row.key == "Guest").unwrap().album_count, 0);
        state.artist_album_view = state.artist_album_view.next();
        assert_eq!(state.artist_album_view.action(), "Hide 0 Albums");
        assert!(state.rows().iter().any(|row| row.kind == "album-child"));
        state.artist_album_view = state.artist_album_view.next();
        assert_eq!(state.artist_album_view.action(), "Show All");
        state.replace_snapshot(snapshot).unwrap();
        assert_eq!(state.artist_album_view, ArtistAlbumView::Nonempty);
        assert_eq!(state.rows().len(), 1);
        assert_eq!(state.rows()[0].primary, "Owner");
        assert_eq!(state.artist_overview_album_indices(&BTreeSet::new(), true), vec![0]);
        state.set_artist_filter("Guest");
        assert!(state.rows().is_empty());
        state.artist_album_view = state.artist_album_view.next();
        assert_eq!(state.rows().len(), 1);
        assert_eq!(state.rows()[0].primary, "Guest");
    }

    #[test]
    fn credited_comp_track_uses_imported_identity_with_a_release_id() {
        let mut directory = crate::navidrome_library::Directory::default();
        let key = "nd:home:1:charts";
        let mut comp = album(key, "Charts", "Singles", "processed");
        comp.compilation = true;
        comp.album_mbid = "release".into();
        for name in ["Owner", "Guest"] {
            directory.ids.insert(name.into(), name.into());
            directory.albums.entry(name.into()).or_default().insert(key.into());
        }
        for (name, relative) in [("Guest","Charts/01.mp3"), ("Owner","Charts/02.mp3")] {
            directory.tracks.entry(name.into()).or_default().entry(key.into()).or_default().insert(relative.into());
            directory.track_credits.insert(relative.to_ascii_lowercase(), vec![name.into()]);
            directory.album_files.entry(key.into()).or_default().push(relative.into());
            comp.compilation_tracks.push(MediaTrackSnapshot {
                path: crate::navidrome_library::mapped(Path::new(r"C:\Music"), relative).to_string_lossy().into_owned(),
                title: "Track".into(),
                artist: "Combined text tag".into(),
                embedded_artwork_recorded: name == "Guest",
            });
        }
        let mut app = ApplicationState::new(Config::default(), MediaSnapshot {
            artist_catalog: Some(crate::media_database::ArtistCatalogInventory::connected(Arc::new(directory))),
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![comp],
        }).unwrap();
        app.library.focused_artist = Some("Guest".into());
        let progress = app.library.fallback_track_progress_by_identity(0);
        assert_eq!(progress.get(&app.library.artist_completion_identity("Guest")), Some(&(1, 1)));
        assert_eq!(progress.get(&app.library.artist_completion_identity("Owner")), Some(&(0, 1)));
        assert_eq!(app.artist_fallback_track_progress(&app.library.albums[0]), Some((1,1)));
    }

    #[test]
    fn navidrome_categories_and_search_use_folders_and_native_credits() {
        let mut directory = crate::navidrome_library::Directory::default();
        directory.ids.insert("Signal & Noise".into(), "A".into());
        directory.sort_names.insert("Signal & Noise".into(), "Noise, Signal".into());
        let mut albums = Vec::new();
        for (id, path, title) in [
            ("record", "Records", "Same title"),
            ("film", "Scores", "Cinema Hits"),
            ("sampler", "Collections", "Mixed Hits"),
            ("charts", r"Collections\Charts", "Chart Hits"),
        ] {
            let key = format!("nd:house:1:{id}");
            let mut item = album(&key, "Collection", title, "unprocessed");
            item.path = format!(r"C:\Music\{path}\{title}");
            item.compilation = id != "record";
            directory.albums.entry("Signal & Noise".into()).or_default().insert(key.clone());
            directory.album_artists.insert(key, vec!["Signal & Noise".into(), "Guest".into()]);
            albums.push(item);
        }
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: Some(crate::media_database::ArtistCatalogInventory::connected(
                std::sync::Arc::new(directory))),
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums,
        }).unwrap();
        let mut config = Config::default();
        config.library.music_library = r"C:\Music".into();
        config.library.various_artist_path = r"C:\Music\Collections".into();
        config.library.soundtracks_path = r"C:\Music\Scores".into();
        config.library.curated_compilations_path = r"C:\Music\Collections\Charts".into();
        state.configure_library_categories(&config);
        assert_eq!(state.va_ost_album_inventory_count(), 2);
        assert_eq!(state.fallback_album_inventory_count(), 1);
        state.set_top_level_view(LibraryView::Artists);
        state.set_artist_filter("noise, signal");
        state.set_album_filter("  SAME   title ");
        assert!(state.rows().iter().any(|row| row.primary == "Same title"));
        state.set_artist_filter("");
        state.set_top_level_view(LibraryView::Albums);
        state.set_album_filter("cinema");
        assert!(state.rows().iter().any(|row| row.primary == "Cinema Hits"));
        assert!(!state.rows().iter().any(|row| row.primary == "Mixed Hits"));
        for query in ["guest", "signal and noise"] {
            state.set_album_filter(query);
            assert_eq!(state.rows().iter().filter(|row| row.kind == "album").count(), 2);
        }
        state.set_show_tracks(true);
        state.set_album_filter("Guest");
        assert_eq!(state.fallback_album_rows()[0].primary, "Chart Hits");
        state.apply_album_category_override("nd:house:1:sampler", "fallback").unwrap();
        assert_eq!(state.fallback_album_inventory_count(), 2);
        state.apply_album_category_override("nd:house:1:sampler", "").unwrap();
        assert_eq!(state.fallback_album_inventory_count(), 1);
    }

    #[test]
    fn path_categories_are_unique_and_curated_overrides_a_broader_va_path() {
        let mut various = album("va", "Various Artists", "Collection", "unprocessed");
        various.path = r"C:\Music\Various Artists\Collection".to_string();
        various.album_mbid = "release-va".to_string();
        let mut soundtrack = album("ost", "Soundtracks", "Film", "unprocessed");
        soundtrack.path = r"C:\Music\Soundtracks\Film".to_string();
        soundtrack.album_mbid = "release-ost".to_string();
        let mut curated = album("billboard", "Various Artists", "Billboard", "unprocessed");
        curated.path = r"C:\Music\Various Artists\Billboard\Volume 1".to_string();
        curated.album_mbid = "release-curated".to_string();
        curated.compilation = true;
        let mut ordinary = album("artist", "Alpha", "Release", "unprocessed");
        ordinary.album_mbid = "release-artist".to_string();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![various, soundtrack, curated, ordinary],
        })
        .unwrap();
        let mut config = Config::default();
        config.library.music_library = r"C:\Music".to_string();
        config.library.various_artist_path = r"C:\Music\Various Artists".to_string();
        config.library.soundtracks_path = r"C:\Music\Soundtracks".to_string();
        config.library.curated_compilations_path =
            r"C:\Music\Various Artists\Billboard".to_string();
        state.configure_library_categories(&config);

        let group = |state: &LibraryState, key: &str| {
            state.album_library_group(
                state
                    .albums
                    .iter()
                    .find(|album| album.snapshot.album_key == key)
                    .unwrap(),
            )
        };
        assert_eq!(group(&state, "va"), AlbumLibraryGroup::VariousArtists);
        assert_eq!(group(&state, "billboard"), AlbumLibraryGroup::Fallback);
        assert_eq!(group(&state, "ost"), AlbumLibraryGroup::Soundtracks);
        assert_eq!(group(&state, "artist"), AlbumLibraryGroup::Artist);
        assert_eq!(
            state
                .albums
                .iter()
                .filter(|album| state.is_curated_fallback(album))
                .count(),
            1
        );
        assert_eq!(state.fallback_album_rows()[0].key, "billboard");

        state.set_top_level_view(LibraryView::Albums);
        let artists = state.artists();
        assert_eq!(
            (0..state.albums.len())
                .filter(|index| state.album_visible(*index, &artists))
                .count(),
            2
        );
        assert!(state.toggle_library_category("category:various-artists"));
        let keys = state
            .rows()
            .into_iter()
            .map(|row| row.key)
            .collect::<BTreeSet<_>>();
        assert!(keys.contains("va"));
        assert!(!keys.contains("billboard"));
        assert!(!keys.contains("artist"));

        assert_eq!(
            state
                .apply_album_category_override("billboard", "artist")
                .unwrap(),
            "Artist"
        );
        assert_eq!(group(&state, "billboard"), AlbumLibraryGroup::Artist);
        assert!(state.fallback_album_rows().is_empty());
        assert_eq!(
            state.album_category_dialog("billboard"),
            Some(("Billboard".to_string(), "artist".to_string()))
        );

        assert_eq!(
            state
                .apply_album_category_override("billboard", "")
                .unwrap(),
            "Automatic (use configured roots)"
        );
        assert_eq!(group(&state, "billboard"), AlbumLibraryGroup::Fallback);
        assert!(
            state
                .apply_album_category_override("billboard", "unsupported")
                .is_err()
        );
    }

    #[test]
    fn miscellaneous_curated_uses_fallback_and_undefined_stays_in_va_ost() {
        let mut apple = album("apple", "Various Artists", "Apple Compilation", "unprocessed");
        apple.album_mbid.clear();
        apple.path = r"C:\Music\Various Artists\Apple".into();
        let mut other = album("other", "Various Artists", "Uncategorized", "unprocessed");
        other.path = r"C:\Music\Various Artists\Other".into();
        let mut regular = album("regular", "Various Artists", "A Regular Compilation", "unprocessed");
        regular.path = r"C:\Music\Comp\Regular".into();
        let mut config = Config::default();
        config.library.music_library = r"C:\Music".into();
        config.library.various_artist_path = r"C:\Music\Various Artists".into();
        config.library.curated_compilations_path = r"C:\Music\Comp".into();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: config.library.music_library.clone(),
            albums: vec![regular, other, apple],
        }).unwrap();
        state.configure_library_categories(&config);
        state.apply_album_category_override("apple", "misc-curated").unwrap();
        state.apply_album_category_override("other", "misc-undefined").unwrap();

        state.set_top_level_view(LibraryView::Albums);
        assert_eq!(state.va_ost_album_inventory_count(), 1);
        assert!(state.toggle_library_category("category:misc-undefined"));
        let rows = state.rows();
        assert!(rows.iter().any(|row| row.key == "other"));
        assert!(!rows.iter().any(|row| row.key == "apple"));

        state.show_tracks = true;
        assert_eq!(state.fallback_album_inventory_count(), 2);
        let rows = state.fallback_album_rows();
        assert_eq!(
            rows.iter().map(|row| row.key.as_str()).collect::<Vec<_>>(),
            ["subcategory:misc-curated", "apple", "subcategory:fallback", "regular"],
        );
        assert_eq!(rows[1].kind, "fallback-album");
    }

    fn application_state() -> ApplicationState {
        ApplicationState::new(
            Config::default(),
            MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
            },
        )
        .unwrap()
    }

    #[test]
    fn artist_aggregate_states_match_the_existing_contract() {
        let state = library();
        let artists = state.artists();
        assert_eq!(
            LibraryState::artist_state(artists["Alpha"].iter().map(|index| &state.albums[*index])),
            ArtistState::Partial
        );
        assert_eq!(
            LibraryState::artist_state(artists["Beta"].iter().map(|index| &state.albums[*index])),
            ArtistState::Partial
        );
        assert_eq!(
            LibraryState::artist_state(artists["Gamma"].iter().map(|index| &state.albums[*index])),
            ArtistState::ContainsBypass
        );
    }

    #[test]
    fn local_mbid_aliases_share_one_presentation_and_preserve_both_albums() {
        let mut beyonce = album("beyonce", "Beyoncé", "4", "processed");
        beyonce.album_mbid = "release-beyonce".to_string();
        beyonce.artist_mbid = "859d0860-d480-4efd-970c-c05d5f1776b8".to_string();
        let mut knowles = album(
            "knowles",
            "Beyonce Knowles",
            "Dangerously in Love",
            "processed",
        );
        knowles.album_mbid = "release-knowles".to_string();
        knowles.artist_mbid = beyonce.artist_mbid.clone();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![beyonce, knowles],
        })
        .unwrap();

        let artists = state.artists();
        assert_eq!(artists.len(), 1);
        assert_eq!(artists.values().next().unwrap().len(), 2);
        assert_eq!(state.artist_indices("Beyoncé").len(), 2);

        state.focused_artist = Some("Beyoncé".to_string());
        let overview = state
            .artist_overview_album_indices(&BTreeSet::new(), true)
            .into_iter()
            .map(|index| state.albums[index].snapshot.album_key.as_str())
            .collect::<BTreeSet<_>>();
        assert_eq!(overview, BTreeSet::from(["beyonce", "knowles"]));

        state.set_artist_filter("BEYONCÉ");
        let rows = state.rows();
        assert_eq!(rows.iter().filter(|row| row.kind == "artist").count(), 1);
        assert_eq!(
            rows.iter().filter(|row| row.kind == "album-child").count(),
            2
        );
    }

    #[test]
    fn different_local_mbids_do_not_alias_different_artist_names() {
        let mut first = album("one", "First Artist", "One", "processed");
        first.album_mbid = "release-one".to_string();
        first.artist_mbid = "artist-one".to_string();
        let mut second = album("two", "Second Artist", "Two", "processed");
        second.album_mbid = "release-two".to_string();
        second.artist_mbid = "artist-two".to_string();
        let state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![first, second],
        })
        .unwrap();

        assert_eq!(state.artists().len(), 2);
    }

    #[test]
    fn selected_artist_policy_groups_leading_article_without_rewriting_albums() {
        let wrong_artist = "a6b68de3-ba6d-4280-b08f-52fb4fa002af";
        let canonical_artist = "f98711e5-06f7-43ed-8239-da0f61a9c460";
        let mut local_tag = album(
            "local-tag",
            "Alan Parsons Project",
            "Local Tag Album",
            "processed",
        );
        local_tag.album_mbid = "release-local-tag".to_string();
        local_tag.artist_mbid = wrong_artist.to_string();
        let mut canonical = album(
            "canonical",
            "The Alan Parsons Project",
            "Canonical Album",
            "processed",
        );
        canonical.album_mbid = "release-canonical".to_string();
        canonical.artist_mbid = canonical_artist.to_string();
        let state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![local_tag, canonical],
        })
        .unwrap();

        let artists = state.artists();
        assert_eq!(artists.len(), 1);
        assert_eq!(artists.values().next().unwrap().len(), 2);
        assert_eq!(state.albums[0].snapshot.artist_mbid, wrong_artist);
        assert_eq!(state.albums[1].snapshot.artist_mbid, canonical_artist);
    }

    #[test]
    fn unknown_artist_biography_uses_owned_releases_and_indexed_credits() {
        let mut release = album("release", "Release Owner", "Verified Album", "processed");
        release.release_year = "1991".to_string();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![release],
            artist_catalog: None,
        })
        .unwrap();
        state
            .artist_appearance_album_keys
            .insert("Guest Credit".into(), BTreeSet::from(["release".into()]));
        let owner = state.unknown_artist_biography("Release Owner", String::new());
        assert!(
            owner
                .generated
                .contains("Release Owner's Artist Albums include Verified Album (1991)")
        );
        assert!(owner.related_artist.is_empty());
        let guest = state.unknown_artist_biography("Guest Credit", String::new());
        assert!(guest.generated.contains("Guest Credit is a credited Artist with appearances on releases associated with Release Owner, including Verified Album (1991)"));
        assert_eq!(guest.related_artist, "Release Owner");
    }

    #[test]
    fn shared_art004_presentation_and_association_conformance() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../.github/test-data/artist-identity-conformance.json"
        ))
        .unwrap();
        for case in fixture["presentation_cases"].as_array().unwrap() {
            let mut albums = Vec::new();
            for owner in case["owners"].as_array().unwrap() {
                for album_key in owner["album_keys"].as_array().unwrap() {
                    let mut value = album(
                        album_key.as_str().unwrap(),
                        owner["name"].as_str().unwrap(),
                        album_key.as_str().unwrap(),
                        "processed",
                    );
                    value.album_mbid = format!("release-{}", album_key.as_str().unwrap());
                    value.artist_mbid = owner["artist_mbid"].as_str().unwrap().to_string();
                    albums.push(value);
                }
            }
            let mut state = LibraryState::from_snapshot(MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums,
            })
            .unwrap();
            for credit in case["credits"].as_array().unwrap() {
                let name = credit["name"].as_str().unwrap().to_string();
                state.artist_appearance_album_keys.insert(
                    name.clone(),
                    credit["album_keys"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|key| key.as_str().unwrap().to_string())
                        .collect(),
                );
                let mbid = credit["artist_mbid"].as_str().unwrap();
                if !mbid.is_empty() {
                    state
                        .artist_appearance_musicbrainz_ids
                        .insert(name.trim().to_ascii_lowercase(), mbid.to_string());
                }
            }
            *state.artist_projection_cache.borrow_mut() = None;

            let artists = state.artists();
            assert_eq!(artists.len(), 1, "{}", case["id"]);
            let (label, indices) = artists.first_key_value().unwrap();
            assert_eq!(label, case["expected"]["label"].as_str().unwrap());
            let actual_keys = indices
                .iter()
                .map(|index| state.albums[*index].snapshot.album_key.clone())
                .collect::<BTreeSet<_>>();
            let expected_keys = case["expected"]["album_keys"]
                .as_array()
                .unwrap()
                .iter()
                .map(|key| key.as_str().unwrap().to_string())
                .collect::<BTreeSet<_>>();
            assert_eq!(actual_keys, expected_keys, "{}", case["id"]);
            assert_eq!(indices.len(), actual_keys.len(), "duplicate Album edge");

            for alias in case["expected"]["aliases"].as_array().unwrap() {
                state.set_artist_filter(alias.as_str().unwrap());
                assert_eq!(state.rows().len(), 1, "{}", alias);
            }
            if label.contains('$') {
                state.set_artist_filter("$");
                assert_eq!(state.rows().len(), 1, "literal punctuation search");
            }
            state.set_artist_filter("");
            state.focused_artist = Some(label.clone());
            let overview = state
                .artist_overview_album_indices(&BTreeSet::new(), true)
                .into_iter()
                .map(|index| state.albums[index].snapshot.album_key.clone())
                .collect::<BTreeSet<_>>();
            assert_eq!(overview, expected_keys, "{}", case["id"]);
        }
    }



    #[test]
    fn views_and_filters_use_the_resident_snapshot() {
        let mut state = artist_library();
        assert_eq!(state.rows().len(), 4);
        state.set_view(LibraryView::Albums);
        state.set_text_filter("resu");
        assert_eq!(state.rows().len(), 1);
        assert_eq!(state.rows()[0].primary, "Resume");
        state.set_text_filter("");
        state.set_status_filter(StatusFilter::Processed);
        assert_eq!(state.rows().len(), 1);
        assert_eq!(state.rows()[0].primary, "Done");
        state.set_view(LibraryView::Folders);
        assert!(state.rows()[0].primary.contains("Done"));
    }

    #[test]
    fn albums_and_fallback_views_are_mutually_exclusive() {
        let mut release = album("release", "Alpha", "Release", "unprocessed");
        release.album_mbid = "release-id".to_string();
        let fallback = album("fallback", "Various Artists", "Compilation", "unprocessed");
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![release, fallback],
        })
        .unwrap();

        state.set_view(LibraryView::Albums);
        let albums = state.rows();
        assert_eq!(albums.len(), 1);
        assert_eq!(albums[0].key, "release");

        state.set_show_tracks(true);
        let fallback = state.fallback_album_rows();
        assert_eq!(fallback.len(), 1);
        assert_eq!(fallback[0].key, "fallback");
    }

    #[test]
    fn fallback_rows_are_album_sorted_and_use_the_canonical_owner_label() {
        let mut zulu = album("zulu", "First Track Performer", "Zulu Album", "unprocessed");
        zulu.path = r"C:\Music\Various Artists\Billboard\Zulu Album".into();
        let mut alpha = album("alpha", "Another Performer", "alpha album", "unprocessed");
        alpha.path = r"C:\Music\Various Artists\Billboard\alpha album".into();
        let mut various = album("various", "Various Artists", "V/A Release", "unprocessed");
        various.path = r"C:\Music\Various Artists\V-A Release".into();
        various.album_mbid = "release-va".into();
        let mut soundtrack = album("soundtrack", "Various Artists", "Film", "unprocessed");
        soundtrack.path = r"C:\Music\Soundtracks\Film".into();
        soundtrack.album_mbid = "release-ost".into();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".to_string(),
            canonical_root: "/music".to_string(),
            local_root: r"C:\Music".to_string(),
            albums: vec![zulu, alpha, various, soundtrack],
        })
        .unwrap();
        let mut config = Config::default();
        config.library.music_library = r"C:\Music".into();
        config.library.various_artist_path = r"C:\Music\Various Artists".into();
        config.library.soundtracks_path = r"C:\Music\Soundtracks".into();
        config.library.curated_compilations_path = r"C:\Music\Various Artists\Billboard".into();
        state.configure_library_categories(&config);

        let rows = state.fallback_album_rows();
        assert_eq!(
            rows.iter()
                .map(|row| row.primary.as_str())
                .collect::<Vec<_>>(),
            vec!["alpha album", "Zulu Album"]
        );
        assert!(rows.iter().all(|row| row.secondary == "Various Artists"));
        assert_eq!(state.artist_inventory_count(), 0);
        assert_eq!(state.va_ost_album_inventory_count(), 2);
        assert_eq!(state.fallback_album_inventory_count(), 2);
    }

    #[test]
    fn artist_overview_navigation_skips_artists_without_pending_work() {
        let mut state = artist_library();
        state.focused_artist = Some("Alpha".to_string());
        assert_eq!(state.adjacent_pending_artist(1).as_deref(), Some("Delta"));
        assert_eq!(state.adjacent_pending_artist(-1).as_deref(), Some("Delta"));
        state.focused_artist = Some("Delta".to_string());
        assert_eq!(state.adjacent_pending_artist(1).as_deref(), Some("Alpha"));
    }

    #[test]
    fn focused_fallback_album_obeys_status_filter_changes() {
        let mut state = library();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap()
            .snapshot
            .compilation_completed_tracks = 1;
        state.set_show_tracks(true);
        state.set_status_filters([StatusFilter::Unprocessed]);
        state.focused_album_key = Some("b".to_string());
        assert!(!state.fallback_album_rows().iter().any(|row| row.key == "b"));
        state.set_status_filter(StatusFilter::Processed);
        let rows = state.fallback_album_rows();
        assert!(rows.iter().any(|row| row.key == "b" && row.expanded));
    }

    #[test]
    fn fallback_filters_follow_pending_and_completed_tracks_not_album_status() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap();
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: "one.mp3".into(),
                title: "One".into(),
                artist: "Artist".into(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: "two.mp3".into(),
                title: "Two".into(),
                artist: "Artist".into(),
                embedded_artwork_recorded: false,
            },
        ];
        state.set_show_tracks(true);
        state.focused_album_key = Some("b".into());
        state.set_status_filter(StatusFilter::Unprocessed);
        assert!(state.fallback_album_rows().iter().any(|row| row.key == "b"));
        state.set_status_filter(StatusFilter::Processed);
        assert!(state.fallback_album_rows().iter().any(|row| row.key == "b"));
        state.set_status_filter(StatusFilter::ArtistComplete);
        assert!(!state.fallback_album_rows().iter().any(|row| row.key == "b"));
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap()
            .snapshot
            .compilation_tracks[1]
            .embedded_artwork_recorded = true;
        assert!(state.fallback_album_rows().iter().any(|row| row.key == "b"));
    }

    #[test]
    fn fallback_state_counts_tracks_and_filters_the_focused_track_list() {
        let mut state = library();
        for album in &mut state.albums {
            album.snapshot.album_mbid = "release-id".into();
        }
        let fallback = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap();
        fallback.snapshot.album_mbid.clear();
        fallback.snapshot.track_count = 100;
        fallback.snapshot.compilation_completed_tracks = 99;
        fallback.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: "done.mp3".into(),
                title: "Done".into(),
                artist: "Alpha".into(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: "pending.mp3".into(),
                title: "Pending".into(),
                artist: "Alpha".into(),
                embedded_artwork_recorded: false,
            },
        ];
        state.set_show_tracks(true);
        state.focused_album_key = Some("b".into());
        assert_eq!(state.status_count(StatusFilter::All), 100);
        assert_eq!(state.status_count(StatusFilter::Processed), 99);
        assert_eq!(state.status_count(StatusFilter::Unprocessed), 1);
        assert_eq!(state.status_count(StatusFilter::Incomplete), 1);
        assert_eq!(state.status_count(StatusFilter::ArtistComplete), 0);
        state.set_status_filter(StatusFilter::Unprocessed);
        let rows = state.compilation_track_rows();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].path, "pending.mp3");
        state.set_status_filter(StatusFilter::Processed);
        let rows = state.compilation_track_rows();
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0].path, "done.mp3");

        let fallback = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap();
        fallback.snapshot.compilation_completed_tracks = 100;
        fallback.snapshot.compilation_tracks[1].embedded_artwork_recorded = true;
        assert_eq!(state.status_count(StatusFilter::Processed), 100);
        assert_eq!(state.status_count(StatusFilter::Unprocessed), 0);
        assert_eq!(state.status_count(StatusFilter::ArtistComplete), 100);
    }

    #[test]
    fn refreshed_snapshot_preserves_completed_embedded_track_state_and_focus() {
        let mut state = library();
        state.focused_album_key = Some("a".to_string());
        state.albums[0].snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Alpha\Fresh\01.flac".to_string(),
            title: "One".to_string(),
            artist: String::new(),
            embedded_artwork_recorded: true,
        }];
        let mut albums = state
            .albums
            .iter()
            .map(|album| album.snapshot.clone())
            .collect::<Vec<_>>();
        albums[0].compilation_tracks[0].embedded_artwork_recorded = false;
        state
            .replace_snapshot(MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums,
            })
            .unwrap();
        assert_eq!(state.focused_album_key.as_deref(), Some("a"));
        assert!(state.albums[0].snapshot.compilation_tracks[0].embedded_artwork_recorded);
    }

    #[test]
    fn refreshed_snapshot_uses_corrected_artist_name_for_existing_focus() {
        let mut state = library();
        let album_key = state.albums[0].snapshot.album_key.clone();
        state.albums[0].snapshot.artist = "BeyoncÃ©".to_string();
        state.focused_artist = Some("BeyoncÃ©".to_string());
        state.focused_album_key = Some(album_key.clone());
        let mut albums = state
            .albums
            .iter()
            .map(|album| album.snapshot.clone())
            .collect::<Vec<_>>();
        albums[0].artist = "Beyoncé".to_string();
        let fallback = albums
            .iter_mut()
            .find(|album| album.album_key == "e")
            .unwrap();
        fallback.artist = "Various Artists".to_string();
        fallback.compilation = true;
        fallback.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\Resume\01.flac".to_string(),
            title: "Beyoncé Appearance".to_string(),
            artist: "Beyoncé".to_string(),
            embedded_artwork_recorded: false,
        }];
        state
            .replace_snapshot(MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums,
            })
            .unwrap();
        assert_eq!(state.focused_artist.as_deref(), Some("Beyoncé"));
        assert_eq!(state.focused_album_key.as_deref(), Some(album_key.as_str()));
        let visible = state
            .artist_overview_album_indices(&BTreeSet::new(), true)
            .into_iter()
            .map(|index| state.albums[index].snapshot.album_key.as_str())
            .collect::<BTreeSet<_>>();
        assert_eq!(visible, BTreeSet::from([album_key.as_str(), "e"]));
    }

    #[test]
    fn artist_overview_adds_compilation_appearances_and_show_all_only_overrides_status() {
        let mut state = library();
        state.focused_artist = Some("Alpha".to_string());
        state.albums.iter_mut().for_each(|album| {
            album.snapshot.release_year = match album.snapshot.album_key.as_str() {
                "a" => "2020",
                "b" => "2024",
                "e" => "2023",
                _ => "2019",
            }
            .to_string();
        });
        state.set_status_filters([StatusFilter::Incomplete]);
        let appearances = ["e".to_string()].into_iter().collect();
        let keys = |indices: Vec<usize>| {
            indices
                .into_iter()
                .map(|index| state.albums[index].snapshot.album_key.as_str())
                .collect::<Vec<_>>()
        };
        assert_eq!(
            keys(state.artist_overview_album_indices(&appearances, false)),
            vec!["e"]
        );
        assert_eq!(
            keys(state.artist_overview_album_indices(&appearances, true)),
            vec!["b", "e", "a"]
        );
    }

    #[test]
    fn artist_overview_always_shows_matching_fallback_tracks_despite_status_filter() {
        let mut state = library();
        state.focused_artist = Some("Alpha".to_string());
        state.set_status_filters([StatusFilter::Processed]);

        let fallback = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "e")
            .unwrap();
        fallback.snapshot.artist = "Various Artists".to_string();
        fallback.snapshot.album_mbid.clear();
        fallback.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\Resume\01.flac".to_string(),
            title: "Alpha Appearance".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: false,
        }];

        let release_id_album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "d")
            .unwrap();
        release_id_album.snapshot.artist = "Various Artists".to_string();
        release_id_album.snapshot.album_mbid = "release-id-present".to_string();
        release_id_album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\No\01.flac".to_string(),
            title: "Not Fallback".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: false,
        }];

        let appearances = ["d".to_string()].into_iter().collect();
        let visible = state
            .artist_overview_album_indices(&appearances, false)
            .into_iter()
            .map(|index| state.albums[index].snapshot.album_key.as_str())
            .collect::<Vec<_>>();

        assert_eq!(visible, vec!["b", "e"]);
    }

    #[test]
    fn artist_overview_projects_owner_anchored_numbered_duet_into_comp_card() {
        let mut state = library();
        let owned = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        owned.snapshot.artist = "Rob Wasserman".to_string();
        owned.snapshot.album_mbid = "release-rob".to_string();

        {
            let fallback = state
                .albums
                .iter_mut()
                .find(|album| album.snapshot.album_key == "e")
                .unwrap();
            fallback.snapshot.artist = "Aaron Neville".to_string();
            fallback.snapshot.album_mbid.clear();
            fallback.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
                path: r"C:\Music\Aaron Neville\COMP\1-16 - Rob Wasserman & Aaron Neville - Stardust.flac".to_string(),
                title: "1-16 - Rob Wasserman & Aaron Neville - Stardust".to_string(),
                artist: "Aaron Neville".to_string(),
                embedded_artwork_recorded: false,
            }];
        }
        state.focused_artist = Some("Rob Wasserman".to_string());

        let visible = state
            .artist_overview_album_indices(&BTreeSet::new(), true)
            .into_iter()
            .map(|index| state.albums[index].snapshot.album_key.as_str())
            .collect::<BTreeSet<_>>();

        assert!(visible.contains("a"));
        assert!(visible.contains("e"));
        let fallback = state
            .albums
            .iter()
            .find(|album| album.snapshot.album_key == "e")
            .unwrap();
        assert_eq!(
            LibraryState::artist_fallback_track_progress(fallback, "Rob Wasserman"),
            Some((0, 1))
        );
    }

    #[test]
    fn media_rows_project_names_status_and_artwork_without_library_paths() {
        let mut state = artist_library();
        let artist = state
            .rows()
            .into_iter()
            .find(|row| row.primary == "Alpha")
            .unwrap();
        assert_eq!(artist.secondary, "( 2 Albums )");
        assert!(!artist.secondary.contains(r"C:\Music"));

        state.artist_classification_statuses.insert(
            artist_projection_identity("Alpha"),
            "partial".to_string(),
        );
        state.set_status_filter(StatusFilter::PartialTimeout);
        let artist = state
            .rows()
            .into_iter()
            .find(|row| row.primary == "Alpha")
            .unwrap();
        assert_eq!(artist.secondary, "( 2 Albums )");
        assert_eq!(artist.album_count, 2);

        state.set_status_filter(StatusFilter::All);
        state.set_view(LibraryView::Albums);
        state
            .album_artwork_paths
            .insert("b".to_string(), r"C:\SPLINED\thumbs\done.img".to_string());
        let album = state
            .rows()
            .into_iter()
            .find(|row| row.primary == "Done")
            .unwrap();
        assert_eq!(album.secondary, "Alpha");
        assert_eq!(album.status, "Processed");
        assert_eq!(album.artwork_path, r"C:\SPLINED\thumbs\done.img");
        assert!(!album.secondary.contains(r"C:\Music"));
    }

    #[test]
    fn artist_rows_expand_albums_inline_without_changing_view_or_selecting_them() {
        let mut state = artist_library();
        assert!(state.toggle_artist_scope("Alpha"));
        assert_eq!(state.view, LibraryView::Artists);
        assert_eq!(state.selected_count(), 0);

        let rows = state.rows();
        let alpha = rows
            .iter()
            .position(|row| row.kind == "artist" && row.primary == "Alpha")
            .unwrap();
        assert!(rows[alpha].expanded);
        assert_eq!(rows[alpha + 1].kind, "album-child");
        assert_eq!(rows[alpha + 1].depth, 1);
        assert_eq!(rows[alpha + 1].secondary, "(1 track)");
        assert_eq!(
            rows.iter().filter(|row| row.kind == "album-child").count(),
            2
        );

        assert!(state.toggle_artist_scope("Alpha"));
        assert_eq!(state.rows().len(), 4);
    }

    #[test]
    fn artist_rows_keep_symbol_prefixed_names_first() {
        let mut nsync = album("n", "*NSYNC", "No Strings Attached", "unprocessed");
        nsync.album_mbid = "release-n".into();
        let mut nirvana = album("nirvana", "Nirvana", "Nevermind", "unprocessed");
        nirvana.album_mbid = "release-nirvana".into();
        let mut aaliyah = album("aaliyah", "Aaliyah", "Aaliyah", "unprocessed");
        aaliyah.album_mbid = "release-aaliyah".into();
        let state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![nirvana, aaliyah, nsync],
        })
        .unwrap();
        let artists = state
            .rows()
            .into_iter()
            .filter(|row| row.depth == 0)
            .map(|row| row.primary)
            .collect::<Vec<_>>();
        assert_eq!(artists, vec!["*NSYNC", "Aaliyah", "Nirvana"]);
    }

    #[test]
    fn per_track_credits_create_selectable_featured_artist_rows() {
        let mut state = artist_library();
        state.artist_appearance_album_keys.insert(
            "Rob Wasserman".to_string(),
            BTreeSet::from(["a".to_string()]),
        );
        state.artist_appearance_album_keys.insert(
            "Various Artists".to_string(),
            BTreeSet::from(["a".to_string()]),
        );

        let artists = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "artist")
            .map(|row| row.primary)
            .collect::<BTreeSet<_>>();
        assert!(artists.contains("Rob Wasserman"));
        assert!(!artists.contains("Various Artists"));
        assert!(state.focus_artist("Rob Wasserman"));
        assert_eq!(state.focused_artist.as_deref(), Some("Rob Wasserman"));
        assert_eq!(
            state.artist_indices("Rob Wasserman"),
            vec![
                state
                    .albums
                    .iter()
                    .position(|album| album.snapshot.album_key == "a")
                    .unwrap()
            ]
        );
        assert_eq!(
            state
                .artist_overview_album_indices(&BTreeSet::new(), true)
                .into_iter()
                .map(|index| state.albums[index].snapshot.album_key.as_str())
                .collect::<Vec<_>>(),
            vec!["a"]
        );
    }

    #[test]
    fn va_ost_split_artists_only_enrich_an_existing_library_artist() {
        let mut owned = album("owned", "Aaron Neville", "Gold", "unprocessed");
        owned.path = r"C:\Music\Aaron Neville\Gold".into();
        owned.album_mbid = "release-owned".into();
        let mut various = album("various", "Various Artists", "Collection", "unprocessed");
        various.path = r"C:\Music\Various Artists\Collection".into();
        various.album_mbid = "release-various".into();
        let mut soundtrack = album("ost", "Soundtracks", "Film", "unprocessed");
        soundtrack.path = r"C:\Music\Soundtracks\Film".into();
        soundtrack.album_mbid = "release-ost".into();
        let mut fallback = album("fallback", "Various Artists", "Billboard", "unprocessed");
        fallback.path = r"C:\Music\Various Artists\Billboard\Volume 1".into();
        fallback.album_mbid = "release-fallback".into();

        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![owned, various, soundtrack, fallback],
        })
        .unwrap();
        let mut config = Config::default();
        config.library.music_library = r"C:\Music".into();
        config.library.various_artist_path = r"C:\Music\Various Artists".into();
        config.library.soundtracks_path = r"C:\Music\Soundtracks".into();
        config.library.curated_compilations_path = r"C:\Music\Various Artists\Billboard".into();
        state.configure_library_categories(&config);
        state.artist_appearance_album_keys.insert(
            "Rob Wasserman".into(),
            BTreeSet::from([
                "owned".into(),
                "various".into(),
                "ost".into(),
                "fallback".into(),
            ]),
        );
        state.artist_appearance_album_keys.insert(
            "V/A Only Performer".into(),
            BTreeSet::from(["various".into(), "ost".into()]),
        );

        let artists = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "artist")
            .map(|row| (row.primary, row.album_count))
            .collect::<BTreeMap<_, _>>();
        assert_eq!(artists.get("Rob Wasserman"), Some(&3));
        assert!(!artists.contains_key("V/A Only Performer"));

        assert!(state.toggle_artist_scope("Rob Wasserman"));
        let expanded = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "album-child")
            .map(|row| row.key)
            .collect::<BTreeSet<_>>();
        assert_eq!(
            expanded,
            BTreeSet::from(["owned".into(), "various".into(), "ost".into()])
        );
        assert!(!expanded.contains("fallback"));
    }

    #[test]
    fn navidrome_hydration_never_regroups_indexed_artist_rows() {
        let mut solo = album("solo", "Alpha", "Solo", "unprocessed");
        solo.album_mbid = "release-solo".into();
        let mut collaboration = album("duet", "Alpha & Beta", "Duet", "unprocessed");
        collaboration.album_mbid = "release-duet".into();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![solo, collaboration],
        })
        .unwrap();

        let before = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "artist")
            .map(|row| row.primary)
            .collect::<Vec<_>>();
        state.set_artist_navidrome_id("Alpha & Beta", "remote-collaboration");
        state.set_artist_navidrome_id("Alpha", "remote-alpha");
        state.set_artist_navidrome_id("Beta", "remote-beta");
        let after = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "artist")
            .map(|row| row.primary)
            .collect::<Vec<_>>();

        assert_eq!(after, before);
    }

    #[test]
    fn artist_file_list_prefers_tagged_owner_over_folder_safe_alias() {
        let mut release = album("back", "AC-DC", "Back in Black", "processed");
        release.album_mbid = "release-acdc".into();
        release.path = r"C:\Music\AC-DC\Back in Black".into();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![release],
        })
        .unwrap();
        state
            .artist_appearance_album_keys
            .insert("AC/DC".into(), BTreeSet::from(["BACK".into()]));
        state.artist_appearance_musicbrainz_ids.insert(
            "ac/dc".into(),
            "66c662b6-6e2f-4930-8610-912e24c63ed1".into(),
        );

        let artist_rows = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "artist")
            .map(|row| row.primary)
            .collect::<Vec<_>>();

        assert_eq!(artist_rows, vec!["AC/DC"]);
        assert_eq!(state.artist_indices("AC-DC"), vec![0]);
        state.focused_artist = Some("AC/DC".into());
        assert_eq!(
            state.artist_overview_album_indices(&BTreeSet::new(), true),
            vec![0]
        );
    }

    #[test]
    fn imported_catalog_paths_use_the_same_category_suffix_as_webgui() {
        let mut various = album("va", "Various Artists", "Collection", "unprocessed");
        various.path = "/music/[Various Artists]/Collection".into();
        various.album_mbid = "release-va".into();
        let mut soundtrack = album("ost", "Various Artists", "Film", "unprocessed");
        soundtrack.path = "/music/[Soundtracks]/Film".into();
        soundtrack.album_mbid = "release-ost".into();
        let mut curated = album("curated", "Various Artists", "Billboard", "unprocessed");
        curated.path = "/music/[Various Artists]/Billboard/Volume 1".into();
        curated.album_mbid = "release-curated".into();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: r"D:\Portable Music".into(),
            albums: vec![various, soundtrack, curated],
        })
        .unwrap();
        let mut config = Config::default();
        config.library.music_library = r"D:\Portable Music".into();
        config.library.various_artist_path = r"D:\Portable Music\[Various Artists]".into();
        config.library.soundtracks_path = r"D:\Portable Music\[Soundtracks]".into();
        config.library.curated_compilations_path =
            r"D:\Portable Music\[Various Artists]\Billboard".into();
        state.configure_library_categories(&config);

        let group = |key: &str| {
            state.album_library_group(
                state
                    .albums
                    .iter()
                    .find(|album| album.snapshot.album_key == key)
                    .unwrap(),
            )
        };
        assert_eq!(group("va"), AlbumLibraryGroup::VariousArtists);
        assert_eq!(group("ost"), AlbumLibraryGroup::Soundtracks);
        assert_eq!(group("curated"), AlbumLibraryGroup::Fallback);
    }

    #[test]
    fn artist_sidebar_excludes_comp_fallback_albums_but_keeps_artist_albums() {
        let mut state = library();
        for key in ["b", "c", "d", "e"] {
            state
                .apply_album_category_override(key, "fallback")
                .unwrap();
        }
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap()
            .snapshot
            .album_mbid = "release-a".to_string();
        assert!(state.toggle_artist_scope("Alpha"));

        let rows = state.rows();
        let alpha = rows
            .iter()
            .find(|row| row.kind == "artist" && row.primary == "Alpha")
            .unwrap();
        assert_eq!(alpha.secondary, "( 1 Albums )");
        assert_eq!(alpha.album_count, 1);
        assert!(
            rows.iter()
                .any(|row| row.kind == "album-child" && row.primary == "Fresh"),
            "rows: {rows:#?}"
        );
        assert!(
            !rows
                .iter()
                .any(|row| row.kind == "album-child" && row.primary == "Done")
        );
        assert!(state.albums.iter().any(|album| {
            album.snapshot.album_key == "b" && album.snapshot.album_mbid.is_empty()
        }));
        assert_eq!(state.status_count(StatusFilter::All), 1);
        assert_eq!(state.status_count(StatusFilter::Processed), 0);
        assert_eq!(state.select_all_for_review(), 1);
        assert!(
            state
                .albums
                .iter()
                .any(|album| { album.snapshot.album_key == "a" && album.selected })
        );
        assert!(
            state
                .albums
                .iter()
                .any(|album| { album.snapshot.album_key == "b" && !album.selected })
        );
        assert_eq!(state.adjacent_pending_artist(1).as_deref(), Some("Alpha"));
    }

    #[test]
    fn artist_sidebar_excludes_synthetic_release_owners_without_hiding_their_albums() {
        let mut soundtrack = album("soundtrack", "Soundtracks", "American Pie 2", "unprocessed");
        soundtrack.album_mbid = "soundtrack-release".into();
        let mut various = album(
            "various",
            "Various Artists",
            "Gold Collection",
            "unprocessed",
        );
        various.album_mbid = "various-release".into();
        let fallback = album("comp", "Various Artists", "Billboard COMP", "unprocessed");
        let mut owned = album("owned", "3 Doors Down", "Away from the Sun", "unprocessed");
        owned.album_mbid = "owned-release".into();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: "workspace-v4.sqlite".into(),
            canonical_root: "/music".into(),
            local_root: r"C:\Music".into(),
            albums: vec![soundtrack, various, fallback, owned],
        })
        .unwrap();

        let artist_rows = state
            .rows()
            .into_iter()
            .filter(|row| row.kind == "artist")
            .map(|row| row.primary)
            .collect::<Vec<_>>();
        assert_eq!(artist_rows, vec!["3 Doors Down"]);

        state.set_top_level_view(LibraryView::Albums);
        let album_keys = state
            .rows()
            .into_iter()
            .map(|row| row.key)
            .collect::<BTreeSet<_>>();
        assert_eq!(
            album_keys,
            ["owned", "soundtrack", "various"]
                .into_iter()
                .map(str::to_string)
                .collect()
        );

        state.set_show_tracks(true);
        assert!(
            state
                .fallback_album_rows()
                .iter()
                .any(|row| row.key == "comp")
        );
    }

    #[test]
    fn comp_report_preview_does_not_select_a_track_or_require_action_mode() {
        let mut app = application_state();
        app.library.focused_artist = Some("Alpha".to_string());
        app.compilation_report_artist = "Alpha".to_string();
        app.compilation_report_preview_mode = true;
        app.compilation_report_preview_track_path = r"C:\Music\Alpha\Fresh\01.flac".to_string();
        app.compilation_track_preview_owner = app
            .compilation_report_preview_track_path
            .to_ascii_lowercase();
        app.compilation_track_preview_path = r"C:\Cache\saved-thumb.jpg".to_string();

        assert_eq!(app.library.selected_count(), 0);
        assert_eq!(
            app.active_compilation_track_preview(),
            Some(r"C:\Cache\saved-thumb.jpg")
        );
        app.compilation_report_preview_mode = false;
        assert_eq!(
            app.active_compilation_track_preview(),
            Some(r"C:\Cache\saved-thumb.jpg")
        );
        app.compilation_report_artist.clear();
        assert!(app.active_compilation_track_preview().is_none());
    }

    #[test]
    fn fallback_report_preview_is_visible_only_for_its_focused_album() {
        let mut app = application_state();
        app.library.show_tracks = true;
        app.library.focused_album_key = Some("fallback-a".to_string());
        app.compilation_report_preview_mode = true;
        app.compilation_report_preview_album_key = "fallback-a".to_string();
        app.compilation_report_preview_track_path = r"C:\Music\Comp\01.mp3".to_string();
        app.compilation_track_preview_owner = app
            .compilation_report_preview_track_path
            .to_ascii_lowercase();
        app.compilation_track_preview_path = r"C:\Cache\saved-thumb.jpg".to_string();

        assert_eq!(
            app.active_compilation_track_preview(),
            Some(r"C:\Cache\saved-thumb.jpg")
        );
        assert_eq!(app.library.selected_count(), 0);
        app.library.focused_album_key = Some("fallback-b".to_string());
        assert!(app.active_compilation_track_preview().is_none());
    }

    #[test]
    fn expanded_artist_shows_its_albums_when_its_published_status_matches() {
        let mut state = artist_library();
        state.albums.extend([
            AlbumEntry {
                snapshot: album("f", "Alpha", "Paused", "timeout"),
                state: AlbumState::TimeoutActive,
                selected: false,
                bypass_override: false,
            },
            AlbumEntry {
                snapshot: album("g", "Alpha", "No", "bypassed"),
                state: AlbumState::Bypassed,
                selected: false,
                bypass_override: false,
            },
            AlbumEntry {
                snapshot: album("h", "Alpha", "Resume", "incomplete"),
                state: AlbumState::Incomplete,
                selected: false,
                bypass_override: false,
            },
        ]);
        for album in &mut state.albums {
            if matches!(album.snapshot.album_key.as_str(), "f" | "g" | "h") {
                album.snapshot.album_mbid = format!("release-{}", album.snapshot.album_key);
            }
        }
        state.set_status_filters([
            StatusFilter::Incomplete,
            StatusFilter::Bypassed,
            StatusFilter::PartialTimeout,
        ]);
        state.artist_classification_statuses.insert(
            artist_projection_identity("Alpha"),
            "partial".into(),
        );
        assert!(state.toggle_artist_scope("Alpha"));

        let rows = state.rows();
        assert!(
            rows.iter()
                .any(|row| row.kind == "artist" && row.primary == "Alpha")
        );
        assert!(
            rows
                .iter()
                .any(|row| row.kind == "album-child" && row.primary == "Done")
        );
        assert!(
            rows
                .iter()
                .any(|row| row.kind == "album-child" && row.primary == "Fresh")
        );
        assert!(
            rows.iter()
                .any(|row| row.kind == "album-child" && row.primary == "Paused")
        );
        assert!(
            rows.iter()
                .any(|row| row.kind == "album-child" && row.primary == "No")
        );
        assert!(
            rows.iter()
                .any(|row| row.kind == "album-child" && row.primary == "Resume")
        );
        state.toggle_status_filter(StatusFilter::PartialTimeout);
        assert!(!state.rows().iter().any(|row| row.key == "Alpha"));
    }

    #[test]
    fn state_counts_and_labels_follow_the_active_library_tab() {
        let mut state = artist_library();
        assert_eq!(state.state_scope_label(), "Artists");
        assert_eq!(state.status_count(StatusFilter::All), 4);
        assert_eq!(state.status_count(StatusFilter::Unprocessed), 1);
        assert_eq!(state.status_count(StatusFilter::Processed), 1);
        assert_eq!(state.status_count(StatusFilter::ArtistComplete), 0);
        assert_eq!(
            state.status_label(StatusFilter::ArtistComplete),
            "Albums Complete"
        );

        state.set_top_level_view(LibraryView::Albums);
        assert_eq!(state.state_scope_label(), "V/A OST");
        assert_eq!(state.status_count(StatusFilter::All), 5);
        assert_eq!(state.status_count(StatusFilter::Unprocessed), 1);
        assert_eq!(
            state.status_label(StatusFilter::ArtistComplete),
            "Albums Complete"
        );

        state.set_show_tracks(true);
        for album in &mut state.albums {
            album.snapshot.album_mbid = format!("release-{}", album.snapshot.album_key);
        }
        state.albums[0].snapshot.album_mbid.clear();
        assert_eq!(state.state_scope_label(), "Fallback");
        assert_eq!(state.status_count(StatusFilter::All), 1);
        assert_eq!(
            state.status_label(StatusFilter::ArtistComplete),
            "Albums Complete"
        );
    }

    #[test]
    fn artist_complete_filter_uses_canonical_published_classification() {
        let mut state = artist_library();
        for album in state
            .albums
            .iter_mut()
            .filter(|album| album.snapshot.artist == "Alpha")
        {
            album.state = AlbumState::Processed;
        }
        state.set_status_filter(StatusFilter::ArtistComplete);
        assert!(
            !state
                .rows()
                .iter()
                .any(|row| row.kind == "artist" && row.primary == "Alpha")
        );

        state.artist_classification_statuses.insert(
            artist_projection_identity("Alpha"),
            "albumsComplete".to_string(),
        );
        assert!(
            state
                .rows()
                .iter()
                .any(|row| row.kind == "artist" && row.primary == "Alpha")
        );
        state.set_status_filter(StatusFilter::All);
        state.toggle_status_filter(StatusFilter::ArtistComplete);
        assert!(state.status_filter_enabled(StatusFilter::Processed));
        assert!(!state.rows().iter().any(|row| row.key == "Alpha"));
        state.toggle_status_filter(StatusFilter::ArtistComplete);
        assert!(state.rows().iter().any(|row| row.key == "Alpha"));
    }

    #[test]
    fn fallback_progress_projection_updates_cached_multi_artist_evidence() {
        let mut fallback = album("comp", "Various Artists", "Compilation", "unprocessed");
        fallback.compilation_tracks = vec![MediaTrackSnapshot {
            path: "/music/comp/01 - song.flac".to_string(),
            title: "Song".to_string(),
            artist: "Alpha\0Beta".to_string(),
            embedded_artwork_recorded: false,
        }];
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: "/music".to_string(),
            local_root: "/music".to_string(),
            albums: vec![fallback],
        })
        .unwrap();

        let alpha = artist_projection_identity("Alpha");
        let beta = artist_projection_identity("Beta");
        let initial = state.fallback_track_progress_by_identity(0);
        assert_eq!(initial.get(&alpha), Some(&(0, 1)));
        assert_eq!(initial.get(&beta), Some(&(0, 1)));

        state.albums[0].snapshot.compilation_tracks[0].embedded_artwork_recorded = true;
        let completed = state.fallback_track_progress_by_identity(0);
        assert_eq!(completed.get(&alpha), Some(&(1, 1)));
        assert_eq!(completed.get(&beta), Some(&(1, 1)));
    }

    #[test]
    fn fallback_completion_rolls_up_resolved_aliases_without_double_counting_a_track() {
        let mut first = album("first", "Beyoncé", "One", "processed");
        first.artist_mbid = "859d0860-d480-4efd-970c-c05d5f1776b8".into();
        let mut alias = album("alias", "Beyonce Knowles", "Two", "processed");
        alias.artist_mbid = first.artist_mbid.clone();
        let mut fallback = album("comp", "Various Artists", "Compilation", "unprocessed");
        fallback.compilation_tracks = [
            ("01.flac", "Beyoncé", true),
            ("02.flac", "Beyonce Knowles", false),
            ("03.flac", "Beyoncé\0Beyonce Knowles", true),
        ].into_iter().map(|(path, artist, recorded)| MediaTrackSnapshot {
            path: path.into(),
            title: path.into(),
            artist: artist.into(),
            embedded_artwork_recorded: recorded,
        }).collect();
        let mut state = LibraryState::from_snapshot(MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: "/music".into(),
            local_root: "/music".into(),
            albums: vec![first, alias, fallback],
        }).unwrap();

        let identity = state.artist_completion_identity("Beyoncé");
        assert_eq!(identity, state.artist_completion_identity("Beyonce Knowles"));
        assert_eq!(state.fallback_track_progress_by_identity(2)[&identity], (2, 3));
        state.albums[2].snapshot.compilation_tracks[1].embedded_artwork_recorded = true;
        assert_eq!(state.fallback_track_progress_by_identity(2)[&identity], (3, 3));
    }

    #[test]
    fn media_filter_counts_follow_the_focused_artist_or_album() {
        let mut state = artist_library();
        assert_eq!(state.focused_status_count(StatusFilter::All), 0);
        state.focused_artist = Some("Alpha".to_string());
        assert_eq!(state.state_scope_label(), "Artist");
        assert_eq!(state.focused_status_count(StatusFilter::All), 1);
        assert_eq!(state.focused_status_count(StatusFilter::Processed), 1);
        state.focused_album_key = Some("a".to_string());
        // Artist mode retains Artist State even when one of its Album rows is
        // focused; the seven displayed totals remain cumulative for Artist.
        assert_eq!(state.state_scope_label(), "Artist");
        assert_eq!(state.focused_status_count(StatusFilter::Processed), 0);
        assert_eq!(state.focused_status_count(StatusFilter::Unprocessed), 1);
        state.set_top_level_view(LibraryView::Albums);
        state.focused_album_key = Some("b".to_string());
        assert_eq!(state.focused_status_count(StatusFilter::All), 1);
        assert_eq!(state.focused_status_count(StatusFilter::Processed), 1);
        assert_eq!(state.focused_status_count(StatusFilter::Unprocessed), 0);
    }


    #[test]
    fn ordinary_album_selection_is_exclusive_but_radio_selection_stays_additive() {
        let mut state = library();
        state.set_view(LibraryView::Albums);
        assert_eq!(
            state.select_album_exclusive("a", false),
            SelectionResult::Changed
        );
        assert_eq!(state.selected_count(), 1);
        assert_eq!(
            state.select_album_exclusive("e", false),
            SelectionResult::Changed
        );
        assert_eq!(state.selected_count(), 1);
        assert!(
            !state
                .albums
                .iter()
                .find(|album| album.snapshot.album_key == "a")
                .unwrap()
                .selected
        );
        assert!(
            state
                .albums
                .iter()
                .find(|album| album.snapshot.album_key == "e")
                .unwrap()
                .selected
        );

        assert_eq!(state.toggle_album("a", false), SelectionResult::Changed);
        assert_eq!(state.selected_count(), 2);
    }

    #[test]
    fn fallback_is_album_first_and_projects_tracks_only_for_the_focused_album() {
        let mut state = library();
        for album in &mut state.albums {
            album.snapshot.album_mbid = format!("release-{}", album.snapshot.album_key);
        }
        for (key, file) in [("a", "01.flac"), ("b", "02.flac")] {
            let album = state
                .albums
                .iter_mut()
                .find(|album| album.snapshot.album_key == key)
                .unwrap();
            album.snapshot.compilation = true;
            album.snapshot.album_mbid.clear();
            album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
                path: format!(r"C:\Music\Alpha\{}\{file}", album.snapshot.title),
                title: file.to_string(),
                artist: String::new(),
                embedded_artwork_recorded: key == "b",
            }];
        }

        state.set_show_tracks(true);
        assert_eq!(state.fallback_album_rows().len(), 2);
        assert!(state.compilation_track_rows().is_empty());
        assert!(state.focus_album("a"));
        let tracks = state.compilation_track_rows();
        assert_eq!(tracks.len(), 1);
        assert_eq!(tracks[0].album_key, "a");
        assert_eq!(tracks[0].file_name, "01.flac");
        assert!(!tracks[0].file_name.contains("Alpha"));
        assert_eq!(tracks[0].status, "Incomplete");
        assert!(state.focus_album("b"));
        assert_eq!(state.compilation_track_rows()[0].status, "Processed");
    }

    #[test]
    fn artist_overview_fallback_projects_only_tracks_tagged_for_that_artist() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Compilation\01.flac".to_string(),
                title: "Alpha Song".to_string(),
                artist: "Alpha".to_string(),
                embedded_artwork_recorded: false,
            },
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Compilation\02.flac".to_string(),
                title: "Other Song".to_string(),
                artist: "Other Artist".to_string(),
                embedded_artwork_recorded: false,
            },
        ];
        state.set_view(LibraryView::Artists);
        assert!(state.focus_artist("Alpha"));
        assert!(state.focus_album("a"));

        let tracks = state.compilation_track_rows();
        assert_eq!(tracks.len(), 1);
        assert_eq!(tracks[0].file_name, "01.flac");

        state.set_view(LibraryView::Folders);
        assert_eq!(state.compilation_track_rows().len(), 2);
    }

    #[test]
    fn featured_compilation_credit_completes_for_each_artist_without_duplicate_write() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\Compilation\Talk Dirty.mp3".to_string(),
            title: "Talk Dirty".to_string(),
            artist: "Jason Derulo\x002 Chainz".to_string(),
            embedded_artwork_recorded: true,
        }];
        assert_eq!(
            LibraryState::artist_fallback_track_progress(album, "Jason Derulo"),
            Some((1, 1))
        );
        assert_eq!(
            LibraryState::artist_fallback_track_progress(album, "2 Chainz"),
            Some((1, 1))
        );
        assert!(!LibraryState::artist_fallback_is_featured(
            album,
            "Jason Derulo"
        ));
        assert!(LibraryState::artist_fallback_is_featured(album, "2 Chainz"));
        album.snapshot.compilation_tracks.push(MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\Compilation\Duet.mp3".to_string(),
            title: "Duet".to_string(),
            artist: "George Jones & Merle Haggard".to_string(),
            embedded_artwork_recorded: true,
        });
        assert!(!LibraryState::artist_fallback_is_featured(
            album,
            "George Jones"
        ));
        assert!(LibraryState::artist_fallback_is_featured(
            album,
            "Merle Haggard"
        ));
        assert_eq!(
            LibraryState::artist_fallback_track_progress(album, "Merle Haggard"),
            Some((1, 1))
        );
    }

    #[test]
    fn comp_report_membership_uses_shared_artist_identity_policy() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Billboard 2000\01.mp3".to_string(),
                title: "It's Gonna Be Me".to_string(),
                artist: "NSYNC".to_string(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Billboard 2000\02.mp3".to_string(),
                title: "Bring It All to Me".to_string(),
                artist: "Blaque/*NSYNC".to_string(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Billboard 2000\03.mp3".to_string(),
                title: "Other".to_string(),
                artist: "Blaque".to_string(),
                embedded_artwork_recorded: true,
            },
        ];

        assert_eq!(
            LibraryState::artist_fallback_track_progress(album, "*NSYNC"),
            Some((2, 2))
        );
        assert!(LibraryState::artist_fallback_is_featured(album, "*NSYNC"));
    }

    #[test]
    fn valid_ids_remain_green_when_musicbrainz_has_no_eligible_official_release() {
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches",
            "compilation_track": true,
            "artist": "Jason Derulo\x002 Chainz",
            "focused_artist": "2 Chainz",
            "title": "Talk Dirty",
            "identity_status": "valid",
            "recording_status": "valid",
            "artist_status": "valid",
            "focused_artist_mbid": "dff0d392-4cd5-4052-9fbb-f485df3891e5",
            "authority_recording_mbid": "b944591d-88d4-4c91-81e0-0a247f26511a",
            "authority_artist_mbids": "6de0f914-3e60-4418-be3b-42e0feb6eb4d, dff0d392-4cd5-4052-9fbb-f485df3891e5",
            "items": []
        }));
        assert_eq!(state.musicbrainz_identity_status, "valid");
        assert_eq!(
            state.musicbrainz_focused_artist_mbid,
            "dff0d392-4cd5-4052-9fbb-f485df3891e5"
        );
        assert_eq!(state.fallback_artist, "2 Chainz");
        assert_eq!(state.operation_tone, "green");
        assert!(state.operation_status.contains("IDs verified"));
    }

    #[test]
    fn existing_musicbrainz_art_is_ready_without_upscale_and_stays_in_results_until_write() {
        let directory = TempDir::new().unwrap();
        let image = directory.path().join("cover.png");
        fs::write(&image, b"cached cover").unwrap();
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches",
            "compilation_track": true,
            "existing_artwork_path": image.to_string_lossy(),
            "existing_artwork_kind": "artist-album-cover",
            "items": []
        }));
        assert_eq!(state.phase, RunPhase::AwaitingMusicBrainz);
        assert!(state.select_musicbrainz_existing(0));
        assert_eq!(state.phase, RunPhase::AwaitingMusicBrainz);
        let plain = state.musicbrainz_existing_decision().unwrap();
        assert_eq!(plain["action"], "use_existing_compilation_artwork");
        assert_eq!(plain["preserve_source_resolution"], true);

        state.edit_preview_path = "memory-preview://musicbrainz-existing/1".to_string();
        let upscaled = state.musicbrainz_existing_decision().unwrap();
        assert_eq!(upscaled["preserve_source_resolution"], false);
    }

    #[test]
    fn verified_local_artwork_requires_an_explicit_action_before_remote_search() {
        let directory = TempDir::new().unwrap();
        let image = directory.path().join("cover.png");
        fs::write(&image, b"cached cover").unwrap();
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches",
            "compilation_track": true,
            "local_first": true,
            "existing_artwork_path": image.to_string_lossy(),
            "existing_artwork_kind": "artist-album-cover",
            "notice": "Verified local artwork is available. Select it now or search MusicBrainz for another release.",
            "items": []
        }));

        assert!(state.musicbrainz_local_first);
        assert!(!state.operation_busy);
        assert_eq!(state.operation_tone, "green");
        assert!(state.operation_status.contains("Verified local artwork"));
        assert_eq!(
            state.musicbrainz_search_decision().unwrap()["action"],
            "search_musicbrainz"
        );
        assert!(!state.musicbrainz_local_first);
        assert!(state.operation_busy);
        assert!(state.musicbrainz_search_decision().is_err());
    }

    #[test]
    fn comp_review_matches_the_shared_family_edition_order_and_artist_filter() {
        let fixture: Value = serde_json::from_str(include_str!(
            "../../../tests/fixtures/comp-musicbrainz-review.json"
        )).unwrap();
        let items = fixture["editions"].as_array().unwrap().iter().enumerate()
            .map(|(index, edition)| {
                let mut item = edition.clone();
                item["index"] = json!(index + 1);
                item["release_mbid"] = item["id"].clone();
                item["release_group_mbid"] = item["family_id"].clone();
                item["release_group_title"] = item["family_title"].clone();
                item
            }).collect::<Vec<_>>();
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches", "compilation_track": true, "items": items,
        }));
        for (artist, expected) in [("All", "ordered"), ("Various Artists", "various_artists")] {
            state.set_musicbrainz_artist_filter(artist);
            let ordered = order_musicbrainz_review_results(state.visible_musicbrainz_results(), true);
            let rows = ordered.iter().map(|row| json!([
                row.section, musicbrainz_release_family_id(row.result), row.result.release_mbid,
            ])).collect::<Vec<_>>();
            assert_eq!(json!(rows), fixture[expected]);
            for row in ordered {
                assert_eq!(items[row.result.index - 1]["id"], row.result.release_mbid);
            }
        }
    }

    #[test]
    fn partial_comp_results_stay_visible_and_can_retry_without_choosing_existing() {
        let mut state = application_state();
        let mut event = json!({
            "event": "musicbrainz_matches",
            "compilation_track": true,
            "identity_status": "valid",
            "recording_status": "valid",
            "lookup_incomplete": true,
            "existing_artwork_path": "embedded-front.jpg",
            "existing_artwork_kind": "embedded-track",
            "items": [{
                "release_mbid": "exact", "release_group_mbid": "exact-family",
                "release_title": "Exact edition", "score": 100, "index": 1
            }]
        });
        state.apply_runtime_event(&event);
        assert!(!state.musicbrainz_local_first);
        assert_eq!(state.musicbrainz_results.len(), 1);
        assert_eq!(state.musicbrainz_existing_artworks.len(), 1);
        assert!(state.operation_status.contains("lookup incomplete"));
        assert_eq!(state.operation_tone, "orange");
        assert_eq!(state.musicbrainz_search_decision().unwrap()["action"], "search_musicbrainz");
        assert!(state.musicbrainz_search_decision().is_err());

        event["lookup_incomplete"] = json!(false);
        event["items"].as_array_mut().unwrap().push(json!({
            "release_mbid": "alternative", "release_group_mbid": "another-family",
            "release_title": "Another edition", "score": 94, "index": 2
        }));
        state.apply_runtime_event(&event);
        assert_eq!(state.musicbrainz_results.len(), 2);
        assert!(!state.musicbrainz_retry_available);
        assert!(!state.operation_busy);
    }

    #[test]
    fn separate_existing_album_choices_keep_the_selected_source_until_write() {
        let directory = TempDir::new().unwrap();
        let first = directory.path().join("music-box.png");
        let second = directory.path().join("rarities.png");
        fs::write(&first, b"first cover").unwrap();
        fs::write(&second, b"second cover").unwrap();
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches", "compilation_track": true,
            "existing_artwork_items": [
                {"track_path": "music-box.mp3", "artwork_path": first, "kind": "artist-album-cover-title", "title": "Music Box"},
                {"track_path": "rarities.mp3", "artwork_path": second, "kind": "artist-album-cover-title", "title": "The Rarities"}
            ], "items": []
        }));
        assert_eq!(state.musicbrainz_existing_artworks.len(), 2);
        assert!(state.select_musicbrainz_existing(1));
        assert_eq!(state.musicbrainz_existing_artwork_title, "The Rarities");
        assert_eq!(state.musicbrainz_existing_decision().unwrap()["index"], 1);
        assert_eq!(state.phase, RunPhase::AwaitingMusicBrainz);

        state.compilation_report_artist = "Mariah Carey".to_string();
        state.compilation_preferred_album = Some(PathBuf::from("Rarities"));
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches", "compilation_track": true,
            "existing_artwork_items": [
                {"track_path": "current.mp3", "artwork_path": first, "kind": "embedded-track"},
                {"track_path": "Rarities/album-other-track.mp3", "artwork_path": second, "kind": "artist-album-cover"}
            ], "items": []
        }));
        assert_eq!(state.selected_musicbrainz_existing, Some(1));
        assert_eq!(state.musicbrainz_existing_decision().unwrap()["index"], 1);
    }

    #[test]
    fn artist_overview_accepts_only_the_focused_artist_fallback_track() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Compilation\01.flac".to_string(),
                title: "Alpha duet".to_string(),
                artist: "Alpha\0Guest".to_string(),
                embedded_artwork_recorded: false,
            },
            MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Compilation\02.flac".to_string(),
                title: "Wrong performer".to_string(),
                artist: "Other Artist".to_string(),
                embedded_artwork_recorded: false,
            },
        ];
        state.set_view(LibraryView::Artists);
        assert!(state.focus_artist("Alpha"));
        assert!(state.focus_album("a"));

        assert_eq!(state.compilation_track_rows().len(), 1);
        assert_eq!(
            state.toggle_compilation_track(
                "a",
                r"C:\Music\Various Artists\Compilation\02.flac",
                false,
            ),
            SelectionResult::NotFound
        );
        assert!(state.selected_compilation_track_paths.is_empty());
        assert_eq!(
            state.toggle_compilation_track(
                "a",
                r"C:\Music\Various Artists\Compilation\01.flac",
                false,
            ),
            SelectionResult::Changed
        );
    }

    #[test]
    fn fallback_rehydration_preserves_completed_track_status() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\Compilation\01.flac".to_string(),
            title: String::new(),
            artist: String::new(),
            embedded_artwork_recorded: true,
        }];

        assert!(state.replace_fallback_tracks(
            "a",
            vec![MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Compilation\01.flac".to_string(),
                title: "Hydrated".to_string(),
                artist: "Alpha".to_string(),
                embedded_artwork_recorded: false,
            }],
        ));
        let hydrated = state
            .albums
            .iter()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        assert!(hydrated.snapshot.compilation_tracks[0].embedded_artwork_recorded);
        assert_eq!(hydrated.snapshot.compilation_tracks[0].artist, "Alpha");
    }

    #[test]
    fn fallback_tab_track_rows_ignore_stale_artist_overview_focus() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Various Artists\Compilation\01.flac".to_string(),
            title: "Other Artist Song".to_string(),
            artist: "Other Artist".to_string(),
            embedded_artwork_recorded: false,
        }];
        state.set_view(LibraryView::Artists);
        assert!(state.focus_artist("Alpha"));
        state.set_show_tracks(true);
        assert!(state.focus_album("a"));

        let tracks = state.compilation_track_rows();
        assert_eq!(tracks.len(), 1);
        assert_eq!(tracks[0].file_name, "01.flac");
    }

    #[test]
    fn fallback_uses_missing_album_id_authority_and_honors_status_filters() {
        let mut state = library();
        for album in &mut state.albums {
            album.snapshot.compilation = true;
            album.snapshot.album_mbid = format!("release-{}", album.snapshot.album_key);
            album.snapshot.compilation_tracks.clear();
        }

        for key in ["a", "b", "e"] {
            state
                .albums
                .iter_mut()
                .find(|album| album.snapshot.album_key == key)
                .unwrap()
                .snapshot
                .album_mbid
                .clear();
        }

        assert_eq!(state.fallback_album_rows().len(), 3);
        state.set_status_filter(StatusFilter::Processed);
        let processed = state.fallback_album_rows();
        assert_eq!(processed.len(), 1);
        assert_eq!(processed[0].primary, "Done");
        state.set_status_filter(StatusFilter::Incomplete);
        let incomplete = state.fallback_album_rows();
        assert_eq!(incomplete.len(), 1);
        assert_eq!(incomplete[0].primary, "Resume");
    }

    #[test]
    fn fallback_album_focus_and_selected_scan_queue_are_independent() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Alpha\Fresh\01.flac".to_string(),
            title: "One".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: false,
        }];
        state.set_show_tracks(true);

        assert!(state.toggle_fallback_album_focus("a"));
        assert_eq!(state.compilation_track_rows().len(), 1);
        assert!(state.queue(ScanScope::Selected).is_empty());

        assert_eq!(state.toggle_album("a", false), SelectionResult::Changed);
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 1);
        assert_eq!(queue[0].album_key, "a");
        assert!(queue[0].compilation_track_path.is_none());

        assert!(state.toggle_fallback_album_focus("a"));
        assert!(state.compilation_track_rows().is_empty());
        assert_eq!(state.queue(ScanScope::Selected).len(), 1);
    }

    #[test]
    fn saved_fallback_track_turns_green_immediately_but_read_only_does_not() {
        let mut snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: r"C:\Music".to_string(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        snapshot.albums[0].compilation = true;
        snapshot.albums[0].compilation_track_art_eligible = true;
        snapshot.albums[0].compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Alpha\Fresh\01.flac".to_string(),
            title: "One".to_string(),
            artist: String::new(),
            embedded_artwork_recorded: false,
        }];
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.library.set_show_tracks(true);
        assert!(state.library.focus_album("a"));

        state.apply_runtime_event(&json!({
            "event": "compilation_track_completed",
            "track_path": r"C:\Music\Alpha\Fresh\01.flac",
            "action": "ReadOnly"
        }));
        assert!(!state.library.compilation_track_rows()[0].embedded_artwork_recorded);

        state.set_compilation_track_preview(r"C:\Music\Alpha\Fresh\01.flac", Path::new("old-thumb.jpg"));
        state.apply_runtime_event(&json!({
            "event": "compilation_track_completed",
            "track_path": r"C:\Music\Alpha\Fresh\01.flac",
            "action": "EmbeddedReplaced",
            "embedded_artwork_path": "verified-thumb.jpg"
        }));
        assert!(state.library.compilation_track_rows()[0].embedded_artwork_recorded);
        assert_eq!(state.compilation_track_preview_path, "verified-thumb.jpg");

        state.library.albums[0]
            .snapshot
            .compilation_tracks
            .push(MediaTrackSnapshot {
                path: r"C:\Music\Alpha\Fresh\02.flac".to_string(),
                title: "Two".to_string(),
                artist: String::new(),
                embedded_artwork_recorded: false,
            });
        state.apply_runtime_event(&json!({
            "event": "compilation_track_completed",
            "track_path": r"C:\Music\Alpha\Fresh\02.flac",
            "action": "EmbeddedExisting"
        }));
        assert!(
            state.library.compilation_track_rows().iter().any(|track| {
                track.path.ends_with("02.flac") && track.embedded_artwork_recorded
            })
        );
    }

    #[test]
    fn existing_embedded_candidate_is_a_green_explicit_write_choice() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: Vec::new(),
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.apply_runtime_event(&json!({
            "event": "candidates", "recommended_index": 1,
            "items": [{"index": 1, "source": "existing", "cache_path": "C:/cache/match.jpg",
                "local_origin": "existing-track", "width": 1000, "height": 1000}]
        }));
        state.apply_runtime_event(
            &json!({"event": "decision_required", "musicbrainz_back_available": true}),
        );
        assert_eq!(state.operation_tone, "green");
        assert!(state.operation_status.contains("Existing embedded cover"));
        assert_eq!(
            state.candidate_decision("write").unwrap()["explicit_write"],
            true
        );
        assert!(state.musicbrainz_back_available);
    }

    #[test]
    fn fallback_status_only_selection_targets_visible_missing_id_albums() {
        let mut state = library();
        for album in &mut state.albums {
            album.snapshot.album_mbid = format!("release-{}", album.snapshot.album_key);
        }
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap()
            .snapshot
            .compilation = true;
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap()
            .snapshot
            .album_mbid
            .clear();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "e")
            .unwrap()
            .snapshot
            .compilation = true;
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "e")
            .unwrap()
            .snapshot
            .album_mbid
            .clear();
        let partial = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "e")
            .unwrap();
        partial.snapshot.track_count = 2;
        partial.snapshot.compilation_completed_tracks = 1;
        state.set_show_tracks(true);
        state.set_status_filters([StatusFilter::Unprocessed]);

        assert_eq!(state.select_filtered_for_review().unwrap(), 2);
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 2);
        assert!(queue.iter().any(|album| album.album_key == "a"));
        assert!(queue.iter().any(|album| album.album_key == "e"));

        state.select_none();
        state.set_status_filters([StatusFilter::Unprocessed, StatusFilter::Incomplete]);
        assert_eq!(state.select_all_for_review(), 2);
        assert_eq!(state.queue(ScanScope::Selected).len(), 2);
    }

    #[test]
    fn top_level_folder_navigation_clears_artist_drill_down() {
        let mut state = library();
        assert_eq!(
            state.toggle_artist("Alpha", false),
            SelectionResult::Changed
        );
        state.set_view(LibraryView::Folders);
        assert_eq!(state.rows().len(), 2);

        state.set_top_level_view(LibraryView::Folders);
        assert_eq!(state.rows().len(), 5);
    }

    #[test]
    fn top_level_library_tabs_restore_each_complete_model() {
        let mut state = artist_library();

        state.set_top_level_view(LibraryView::Artists);
        assert_eq!(state.rows().len(), 4);
        state.set_top_level_view(LibraryView::Albums);
        assert_eq!(state.rows().len(), 5);
        state.set_top_level_view(LibraryView::Folders);
        assert_eq!(state.rows().len(), 5);
        state.set_top_level_view(LibraryView::Artists);
        assert_eq!(state.rows().len(), 4);
    }

    #[test]
    fn fallback_and_album_tabs_do_not_inherit_the_prior_album_focus() {
        let mut state = library();
        state.set_top_level_view(LibraryView::Albums);
        assert!(state.focus_album("a"));
        state.set_show_tracks(true);
        assert_eq!(state.view, LibraryView::Artists);
        assert!(state.focused_album_key.is_none());
        assert!(state.focus_album("a"));
        state.set_show_tracks(false);
        state.set_top_level_view(LibraryView::Albums);
        assert!(state.focused_album_key.is_none());
    }

    #[test]
    fn focused_album_projects_local_context_without_starting_a_scan() {
        let mut state = ApplicationState::new(
            Config::default(),
            MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums: vec![{
                    let mut value = album("a", "Beyoncé", "Renaissance", "processed");
                    value.cover_path = r"C:\Music\Beyoncé\Renaissance\cover.jpg".to_string();
                    value.album_mbid = "00000000-0000-0000-0000-000000000001".into();
                    value
                }],
            },
        )
        .unwrap();
        state.library.set_view(LibraryView::Albums);
        assert_eq!(
            state.library.toggle_album("a", false),
            SelectionResult::Changed
        );
        state.current_compilation_track_path = r"C:\Music\Billboard\No Diggity.mp3".into();
        state.compilation_track_preview_owner.clone_from(&state.current_compilation_track_path);
        state.compilation_track_preview_path = r"C:\Cache\embedded.png".into();
        assert!(state.synchronize_focused_album());
        assert!(state.current_compilation_track_path.is_empty());
        assert!(state.active_compilation_track_preview().is_none());
        assert_eq!(state.current_artist, "Beyoncé");
        assert_eq!(state.current_album, "Renaissance");
        assert!(state.current_cover_path.ends_with("cover.jpg"));
        assert_eq!(state.phase, RunPhase::Idle);
    }

    #[test]
    fn fallback_album_start_preserves_the_selected_tracks_embedded_preview() {
        let mut state = application_state();
        let track = r"C:\Music\Alpha\Fresh\01.flac";
        state
            .library
            .selected_compilation_track_paths
            .insert(track.to_ascii_lowercase());
        state.set_compilation_track_preview(track, Path::new(r"C:\Cache\embedded.png"));
        state.edit_preview_path = r"C:\Cache\rendered.png".to_string();

        state.apply_runtime_event(&json!({
            "event": "album_started",
            "album_path": r"C:\Music\Alpha\Fresh"
        }));

        assert!(state.edit_preview_path.is_empty());
        assert_eq!(
            state.active_compilation_track_preview(),
            Some(r"C:\Cache\embedded.png")
        );
    }

    #[test]
    fn active_fallback_transaction_survives_unrelated_library_browsing() {
        let mut state = ApplicationState::new(
            Config::default(),
            MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums: vec![
                    album("a", "10,000 Maniacs", "Compilation", "unprocessed"),
                    album("b", "10cc", "Sheet Music", "unprocessed"),
                ],
            },
        )
        .unwrap();
        let track = r"C:\Music\Various Artists\Compilation\01.flac";
        state.current_artist = "10,000 Maniacs".to_string();
        state.current_album = "Compilation".to_string();
        state.current_album_path = r"C:\Music\Various Artists\Compilation".to_string();
        state.current_cover_path = r"C:\Cache\candidate.jpg".to_string();
        state.current_compilation_track_path = track.to_ascii_lowercase();
        state.set_compilation_track_preview(track, Path::new(r"C:\Cache\embedded.png"));
        state.phase = RunPhase::AwaitingCandidate;

        assert_eq!(
            state.library.select_artist_exclusive("10cc", false),
            SelectionResult::Changed
        );
        state.synchronize_focused_artist();

        assert_eq!(state.current_artist, "10,000 Maniacs");
        assert_eq!(state.current_album, "Compilation");
        assert_eq!(
            state.current_album_path,
            r"C:\Music\Various Artists\Compilation"
        );
        assert_eq!(state.current_cover_path, r"C:\Cache\candidate.jpg");
        assert_eq!(
            state.active_compilation_track_preview(),
            Some(r"C:\Cache\embedded.png")
        );
    }

    #[test]
    fn successful_completion_returns_to_the_active_artist_overview() {
        let mut state = application_state();
        state.library.focused_artist = Some("Alpha".to_string());
        state.library.focused_album_key = Some("a".to_string());
        state.current_artist = "Alpha".to_string();
        state.current_album = "Fresh".to_string();
        state.current_album_path = r"C:\Music\Alpha\Fresh".to_string();
        state.run_completed = 1;

        state.clear_completed_workspace(false);

        assert_eq!(state.library.focused_artist.as_deref(), Some("Alpha"));
        assert!(state.library.focused_album_key.is_none());
        assert_eq!(state.current_artist, "Alpha");
        assert!(state.current_album.is_empty());
        assert!(state.current_album_path.is_empty());
        assert!(!state.completion_dialog_visible);
        assert!(state.completion_message.is_empty());
    }

    #[test]
    fn artist_overview_completion_dialog_waits_for_the_last_actionable_album() {
        let mut state = application_state();
        state.library.focused_artist = Some("Alpha".to_string());
        state.library.albums[0].state = AlbumState::Processed;
        state.run_completed = 1;

        state.clear_completed_workspace(false);

        assert_eq!(state.library.focused_artist.as_deref(), Some("Alpha"));
        assert!(state.completion_dialog_visible);
        assert!(
            state
                .completion_message
                .contains("the Alpha Artist Overview")
        );
    }

    #[test]
    fn compilation_completion_waits_for_every_matching_artist_track_only() {
        let mut state = application_state();
        state.library.focused_artist = Some("Alpha".to_string());
        state.library.albums[0].state = AlbumState::Processed;
        let mut compilation = AlbumEntry::new(album(
            "comp",
            "Various Artists",
            "Jaar Radio Top 2000",
            "processed",
        ));
        compilation.snapshot.compilation_track_art_eligible = true;
        compilation.snapshot.selected_source = Some("embedded-compilation".to_string());
        compilation.snapshot.compilation_tracks =
            [("Wallstreet Shuffle", true), ("Another Performer", false)]
                .into_iter()
                .map(|(title, completed)| MediaTrackSnapshot {
                    path: format!(r"C:\Music\Various Artists\Jaar Radio Top 2000\{title}.mp3"),
                    title: String::new(),
                    artist: String::new(),
                    embedded_artwork_recorded: completed,
                })
                .collect();
        state.library.albums.push(compilation);
        state
            .library
            .apply_album_category_override("comp", "fallback")
            .unwrap();
        state.artist_overview_album_keys.insert("comp".to_string());
        state.artist_overview_track_paths.insert(
            "comp".to_string(),
            ["Wallstreet Shuffle", "Dreadlock Holiday", "Donna"]
                .into_iter()
                .map(|title| format!(r"C:\Music\Various Artists\Jaar Radio Top 2000\{title}.mp3"))
                .collect(),
        );
        state.run_completed = 1;

        assert_eq!(
            state.artist_fallback_track_progress(&state.library.albums[1]),
            Some((1, 3))
        );
        assert!(state.artist_overview_has_pending_work());
        state.clear_completed_workspace(false);
        assert!(!state.completion_dialog_visible);

        state.library.albums[1]
            .snapshot
            .compilation_tracks
            .push(MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Jaar Radio Top 2000\Dreadlock Holiday.mp3"
                    .to_string(),
                title: String::new(),
                artist: String::new(),
                embedded_artwork_recorded: true,
            });
        state.clear_completed_workspace(false);
        assert!(!state.completion_dialog_visible);

        state.library.albums[1]
            .snapshot
            .compilation_tracks
            .push(MediaTrackSnapshot {
                path: r"C:\Music\Various Artists\Jaar Radio Top 2000\Donna.mp3".to_string(),
                title: String::new(),
                artist: String::new(),
                embedded_artwork_recorded: true,
            });
        assert_eq!(
            state.artist_fallback_track_progress(&state.library.albums[1]),
            Some((3, 3))
        );
        assert!(!state.artist_overview_has_pending_work());
        state.clear_completed_workspace(false);
        assert!(state.completion_dialog_visible);
    }

    #[test]
    fn successful_completion_from_album_view_returns_to_the_media_library() {
        let mut state = application_state();
        state.library.set_top_level_view(LibraryView::Albums);
        assert!(state.library.focus_album("a"));
        state.current_artist = "Alpha".to_string();
        state.current_album = "Fresh".to_string();
        state.run_completed = 1;

        state.clear_completed_workspace(false);

        assert!(state.library.focused_artist.is_none());
        assert!(state.library.focused_album_key.is_none());
        assert!(state.current_artist.is_empty());
        assert!(state.current_album.is_empty());
        assert!(state.completion_message.contains("the Media Library"));
    }

    #[test]
    fn fallback_completion_keeps_expanded_album_and_track_status_visible() {
        let mut state = application_state();
        state.library.set_show_tracks(true);
        assert!(state.library.focus_album("a"));
        state.run_completed = 2;

        state.clear_completed_workspace(false);

        assert_eq!(state.library.focused_album_key.as_deref(), Some("a"));
        assert_eq!(
            state.library.completed_fallback_return_key.as_deref(),
            Some("a")
        );
        assert!(state.library.show_tracks);
        assert!(!state.completion_dialog_visible);
        assert!(state.completion_message.is_empty());

        state.clear_completed_workspace(true);
        assert_eq!(state.library.focused_album_key.as_deref(), Some("a"));
    }

    #[test]
    fn finished_fallback_album_stays_expanded_until_operator_changes_filter() {
        let mut state = application_state();
        state.config.library.music_library = r"C:\Music".to_string();
        state.config.library.curated_compilations_path = r"C:\Music\Alpha".to_string();
        state.library.configure_library_categories(&state.config);
        state.library.albums[0].snapshot.album_mbid.clear();
        state.library.albums[0].snapshot.track_count = 1;
        state.library.albums[0]
            .snapshot
            .compilation_completed_tracks = 0;
        state.library.set_show_tracks(true);
        state.library.set_status_filter(StatusFilter::Unprocessed);
        assert!(state.library.focus_album("a"));
        assert!(
            state
                .library
                .fallback_album_rows()
                .iter()
                .any(|row| row.key == "a" && row.expanded)
        );

        state.library.albums[0]
            .snapshot
            .compilation_completed_tracks = 1;
        state.library.albums[0].snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: "finished.mp3".to_string(),
            title: "Finished".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: true,
        }];
        assert!(
            !state
                .library
                .fallback_album_rows()
                .iter()
                .any(|row| row.key == "a")
        );
        state.clear_completed_workspace(false);
        assert!(
            state
                .library
                .fallback_album_rows()
                .iter()
                .any(|row| row.key == "a" && row.expanded)
        );
        assert_eq!(state.library.compilation_track_rows().len(), 1);

        state.library.set_status_filter(StatusFilter::Unprocessed);
        assert!(
            !state
                .library
                .fallback_album_rows()
                .iter()
                .any(|row| row.key == "a")
        );
    }

    #[test]
    fn direct_additive_and_bulk_selection_preserve_protections() {
        let mut state = library();
        state.set_view(LibraryView::Albums);
        assert_eq!(state.toggle_album("a", false), SelectionResult::Changed);
        assert_eq!(state.toggle_album("b", false), SelectionResult::Changed);
        assert_eq!(state.selected_count(), 2);
        assert_eq!(
            state.toggle_album("c", false),
            SelectionResult::BlockedByTimeout("Paused".to_string())
        );
        assert_eq!(
            state.toggle_album("d", false),
            SelectionResult::NeedsBypassOverride("No".to_string())
        );
        assert_eq!(state.toggle_album("d", true), SelectionResult::Changed);
        assert!(
            state
                .albums
                .iter()
                .find(|item| item.snapshot.album_key == "d")
                .unwrap()
                .bypass_override
        );
        state.select_none();
        assert_eq!(state.selected_count(), 0);
        state.select_all();
        let selected = state
            .albums
            .iter()
            .filter(|item| item.selected)
            .map(|item| item.snapshot.album_key.as_str())
            .collect::<Vec<_>>();
        assert_eq!(selected, vec!["a", "e"]);
    }

    #[test]
    fn artist_cascade_selects_only_default_eligible_albums() {
        let mut state = library();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap()
            .snapshot
            .album_mbid = "release-a".to_string();
        assert_eq!(
            state.toggle_artist("Alpha", false),
            SelectionResult::Changed
        );
        assert!(
            state
                .albums
                .iter()
                .find(|item| item.snapshot.album_key == "a")
                .unwrap()
                .selected
        );
        assert!(
            !state
                .albums
                .iter()
                .find(|item| item.snapshot.album_key == "b")
                .unwrap()
                .selected
        );
    }

    #[test]
    fn artist_row_activation_selects_all_artist_albums_including_processed() {
        let mut state = library();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap()
            .snapshot
            .album_mbid = "release-a".to_string();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap()
            .snapshot
            .album_mbid = "release-b".to_string();

        assert_eq!(
            state.select_artist_exclusive("Alpha", false),
            SelectionResult::Changed
        );

        let mut selected = state
            .albums
            .iter()
            .filter(|album| album.selected)
            .map(|album| album.snapshot.album_key.as_str())
            .collect::<Vec<_>>();
        selected.sort_unstable();
        assert_eq!(selected, vec!["a", "b"]);
        assert_eq!(state.focused_artist.as_deref(), Some("Alpha"));
        assert!(state.focused_album_key.is_none());
        assert_eq!(
            state.select_album_exclusive("b", false),
            SelectionResult::Changed
        );
        assert!(
            state
                .albums
                .iter()
                .find(|album| album.snapshot.album_key == "b")
                .unwrap()
                .selected
        );
    }

    #[test]
    fn album_search_text_is_independent_in_artists_va_and_fallback() {
        let mut library = LibraryState::empty();
        library.set_view(LibraryView::Artists);
        library.set_album_filter("White Gold");
        library.set_top_level_view(LibraryView::Albums);
        assert!(library.album_filter.is_empty());
        library.set_album_filter("Soundtrack");
        library.set_show_tracks(true);
        assert!(library.album_filter.is_empty());
        library.set_album_filter("COMP Tracks");
        library.set_show_tracks(false);
        assert_eq!(library.album_filter, "White Gold");
        library.set_top_level_view(LibraryView::Albums);
        assert_eq!(library.album_filter, "Soundtrack");
        library.set_show_tracks(true);
        assert_eq!(library.album_filter, "COMP Tracks");
    }

    #[test]
    fn explicitly_selected_artist_album_can_launch_without_a_release_id() {
        let mut state = ApplicationState::new(
            Config::default(),
            MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".into(),
                canonical_root: "/music".into(),
                local_root: r"C:\Music".into(),
                albums: vec![
                    album("owned", "Alpha", "Owned live Album", "processed"),
                    album("comp", "Alpha", "Curated Compilation", "unprocessed"),
                ],
            },
        )
        .unwrap();
        state.scan_scope = ScanScope::Selected;
        state.library.set_view(LibraryView::Artists);
        state
            .library
            .apply_album_category_override("owned", "artist")
            .unwrap();
        state
            .library
            .apply_album_category_override("comp", "fallback")
            .unwrap();

        assert_eq!(
            state.library.select_artist_exclusive("Alpha", false),
            SelectionResult::Changed
        );
        assert!(!state.can_launch());

        assert_eq!(
            state.library.select_album_exclusive("owned", false),
            SelectionResult::Changed
        );
        assert!(state.can_launch());
        let queue = state.launch_targets();
        assert_eq!(queue.len(), 1);
        assert_eq!(queue[0].album_key, "owned");
        assert!(queue[0].compilation_track_path.is_none());

        assert_eq!(
            state.library.select_album_exclusive("comp", false),
            SelectionResult::Changed
        );
        assert!(!state.can_launch());
    }

    #[test]
    fn artist_launch_includes_unfinished_featured_releases_but_not_completed_or_compiled() {
        let mut own = album("own", "Alpha", "New Album", "unprocessed");
        own.album_mbid = "release-own".to_string();
        let second = album("second", "Alpha", "Other Album", "incomplete");
        let mut done = album("done", "Alpha", "Finished Album", "processed");
        done.album_mbid = "release-done".to_string();
        done.has_local_artwork = true;
        let mut needs_repair = album("repair", "Alpha", "Missing Cover", "processed");
        needs_repair.album_mbid = "release-repair".to_string();
        let mut featured = album("featured", "Various Artists", "Guest Track", "unprocessed");
        featured.album_mbid = "release-featured".to_string();
        let mut compiled = album("compiled", "Alpha", "Compilation", "unprocessed");
        compiled.album_mbid = "release-compiled".to_string();
        let mut state = ApplicationState::new(
            Config::default(),
            MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums: vec![own, second, done, needs_repair, featured, compiled],
            },
        )
        .unwrap();
        state.library.apply_album_category_override("compiled", "fallback").unwrap();
        state.scan_scope = ScanScope::Selected;
        state.library.set_view(LibraryView::Artists);
        state.artist_overview_album_keys.extend(
            ["own", "second", "done", "repair", "featured", "compiled"].map(str::to_string),
        );
        assert_eq!(
            state.library.select_artist_exclusive("Alpha", false),
            SelectionResult::Changed
        );
        state.select_artist_appearances_for_run();
        state.artist_bulk_complete_keys.insert("done".to_string());
        let mut selected = state
            .library
            .albums
            .iter()
            .filter(|album| album.selected)
            .map(|album| album.snapshot.album_key.as_str())
            .collect::<Vec<_>>();
        selected.sort_unstable();
        assert_eq!(
            selected,
            vec!["done", "featured", "own", "repair", "second"]
        );
        let mut keys = state
            .launch_targets()
            .into_iter()
            .map(|target| target.album_key)
            .collect::<Vec<_>>();
        keys.sort_unstable();
        assert_eq!(keys, vec!["featured", "own", "repair", "second"]);

        state.artist_bulk_reprocess_requested = true;
        let mut keys = state
            .launch_targets()
            .into_iter()
            .map(|target| target.album_key)
            .collect::<Vec<_>>();
        keys.sort_unstable();
        assert_eq!(keys, vec!["done", "featured", "own", "repair", "second"]);
        state.artist_bulk_reprocess_requested = false;

        let queued_path = state
            .library
            .albums
            .iter()
            .find(|album| album.snapshot.album_key == "featured")
            .unwrap()
            .snapshot
            .path
            .to_lowercase();
        state.embed_locked_album_paths.insert(queued_path);
        assert!(
            !state
                .launch_targets()
                .iter()
                .any(|target| target.album_key == "featured")
        );
        state.embed_locked_album_paths.clear();

        state.artist_bulk_validation_pending = true;
        assert!(state.launch_targets().is_empty());
        state.artist_bulk_validation_pending = false;
        state.artist_overview_loading = true;
        assert!(state.launch_targets().is_empty());
        state.artist_overview_loading = false;
        state.artist_overview_hydrating = true;
        assert!(state.launch_targets().is_empty());
        state.artist_overview_hydrating = false;

        assert_eq!(
            state.library.select_album_exclusive("done", false),
            SelectionResult::Changed
        );
        let keys = state
            .launch_targets()
            .into_iter()
            .map(|target| target.album_key)
            .collect::<Vec<_>>();
        assert_eq!(keys, vec!["done"]);
        state.select_artist_appearances_for_run();
        assert_eq!(state.library.selected_count(), 1);
    }

    #[test]
    fn explicit_artist_all_and_filtered_keep_ordinary_albums_with_blank_release_ids() {
        let mut fresh = album("fresh", "Alpha", "Fresh", "unprocessed");
        fresh.album_mbid = "release-fresh".to_string();
        let mut done = album("done", "Alpha", "Done", "processed");
        done.album_mbid = "release-done".to_string();
        let mut bypassed = album("bypassed", "Alpha", "Bypassed", "bypassed");
        bypassed.album_mbid = "release-bypassed".to_string();
        let mut timed_out = album("timeout", "Alpha", "Timed Out", "timeout");
        timed_out.album_mbid = "release-timeout".to_string();
        let compilation = album("comp", "Alpha", "Compilation", "unprocessed");
        let mut state = ApplicationState::new(
            Config::default(),
            MediaSnapshot {
                artist_catalog: None,
                schema_version: crate::media_database::SCHEMA_VERSION,
                database_path: "workspace-v4.sqlite".to_string(),
                canonical_root: "/music".to_string(),
                local_root: r"C:\Music".to_string(),
                albums: vec![fresh, done, bypassed, timed_out, compilation],
            },
        )
        .unwrap();
        state.scan_scope = ScanScope::Selected;
        state.library.set_view(LibraryView::Artists);
        assert_eq!(
            state.library.select_artist_exclusive("Alpha", false),
            SelectionResult::Changed
        );
        state
            .artist_overview_album_keys
            .extend(["fresh", "done", "bypassed", "timeout", "comp"].map(str::to_string));

        // With no Curated root or override, the untagged Album remains in the
        // Artist batch. The worker validates its scoped Track evidence before search.
        assert_eq!(state.library.select_all_for_review(), 5);
        assert!(state.library.artist_run_scope_active);
        state.artist_bulk_reprocess_requested = true;
        state.select_artist_appearances_for_run();
        let mut all_keys = state
            .launch_targets()
            .into_iter()
            .map(|target| target.album_key)
            .collect::<Vec<_>>();
        all_keys.sort_unstable();
        assert_eq!(all_keys, vec!["bypassed", "comp", "done", "fresh", "timeout"]);

        state.library.set_artist_filter("Alpha");
        assert_eq!(state.library.select_filtered_for_review().unwrap(), 5);
        assert!(state.library.artist_run_scope_active);
        let mut filtered_keys = state
            .launch_targets()
            .into_iter()
            .map(|target| target.album_key)
            .collect::<Vec<_>>();
        filtered_keys.sort_unstable();
        assert_eq!(filtered_keys, all_keys);
    }

    #[test]
    fn artist_overview_compilation_track_replaces_selected_artist_albums() {
        let mut state = library();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap()
            .snapshot
            .album_mbid = "release-a".to_string();
        state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap()
            .snapshot
            .album_mbid = "release-b".to_string();
        let track_path = r"C:\Music\Various Artists\Billboard 1975\42 - Alpha.mp3";
        let fallback = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "e")
            .unwrap();
        fallback.snapshot.artist = "Various Artists".to_string();
        fallback.snapshot.compilation = true;
        fallback.snapshot.compilation_track_art_eligible = true;
        fallback.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: track_path.to_string(),
            title: "Fallback Hit".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: false,
        }];
        state.set_view(LibraryView::Artists);

        assert_eq!(
            state.select_artist_exclusive("Alpha", false),
            SelectionResult::Changed
        );
        assert_eq!(state.queue(ScanScope::Selected).len(), 2);
        assert_eq!(
            state.toggle_compilation_track("e", track_path, false),
            SelectionResult::Changed
        );

        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 1);
        assert_eq!(queue[0].album_key, "e");
        assert_eq!(queue[0].compilation_track_path.as_deref(), Some(track_path));
        assert!(
            state
                .albums
                .iter()
                .filter(|album| album.snapshot.artist == "Alpha")
                .all(|album| !album.selected)
        );
    }

    #[test]
    fn scan_queues_honor_scope_manual_reprocessing_and_bypass_override() {
        let mut state = library();
        state.toggle_album("b", false);
        assert_eq!(state.queue(ScanScope::Selected).len(), 1);
        let all = state.queue(ScanScope::All);
        assert_eq!(
            all.iter()
                .map(|item| item.album_key.as_str())
                .collect::<Vec<_>>(),
            vec!["b", "a", "e"]
        );
        state.toggle_album("d", true);
        assert!(
            state
                .queue(ScanScope::Selected)
                .iter()
                .any(|item| item.bypass_override)
        );
    }

    #[test]
    fn successful_target_completion_advances_without_clearing_later_albums() {
        let mut state = library();
        state.toggle_album("a", false);
        state.toggle_album("e", false);
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 2);
        state.mark_target_completed(&queue[0]);
        let remaining = state.queue(ScanScope::Selected);
        assert_eq!(remaining.len(), 1);
        assert_eq!(remaining[0].album_key, queue[1].album_key);
    }

    #[test]
    fn explicit_compilation_tracks_reopen_individually_and_clear_after_completion() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "b")
            .unwrap();
        album.snapshot.compilation = true;
        album.snapshot.compilation_track_art_eligible = true;
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: r"C:\Music\Alpha\Done\01.flac".to_string(),
                title: "One".to_string(),
                artist: String::new(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: r"C:\Music\Alpha\Done\02.flac".to_string(),
                title: "Two".to_string(),
                artist: String::new(),
                embedded_artwork_recorded: false,
            },
        ];
        assert_eq!(state.toggle_album("b", false), SelectionResult::Changed);
        assert_eq!(state.compilation_track_rows().len(), 2);
        assert_eq!(
            state.toggle_compilation_track("b", r"C:\Music\Alpha\Done\01.flac", false,),
            SelectionResult::Changed
        );
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 1);
        assert_eq!(
            queue[0].compilation_track_path.as_deref(),
            Some(r"C:\Music\Alpha\Done\01.flac")
        );
        state.mark_target_completed(&queue[0]);
        assert!(state.queue(ScanScope::Selected).is_empty());
        assert!(!state.compilation_track_rows()[0].selected);
    }

    #[test]
    fn comp_launch_requeues_all_focused_artist_tracks_and_selection_can_abort() {
        let mut state = library();
        state.focused_artist = Some("Alpha".to_string());
        let album = state
            .albums
            .iter_mut()
            .find(|item| item.snapshot.album_key == "b")
            .unwrap();
        album.snapshot.compilation = true;
        album.snapshot.compilation_track_art_eligible = true;
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: "one.mp3".to_string(),
                title: "One".to_string(),
                artist: "Alpha".to_string(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: "two.mp3".to_string(),
                title: "Two".to_string(),
                artist: "Alpha".to_string(),
                embedded_artwork_recorded: false,
            },
            MediaTrackSnapshot {
                path: "three.mp3".to_string(),
                title: "Three".to_string(),
                artist: "Beta".to_string(),
                embedded_artwork_recorded: false,
            },
            MediaTrackSnapshot {
                path: "four.mp3".to_string(),
                title: "Four".to_string(),
                artist: "Alpha".to_string(),
                embedded_artwork_recorded: false,
            },
        ];
        assert_eq!(state.select_pending_compilation_tracks("b", false), Ok(3));
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(
            queue
                .iter()
                .filter_map(|target| target.compilation_track_path.as_deref())
                .collect::<Vec<_>>(),
            vec!["one.mp3", "two.mp3", "four.mp3"]
        );
        let launch_epoch = state.selection_epoch;
        state.mark_target_completed(&queue[0]);
        assert_eq!(state.selection_epoch, launch_epoch);
        assert_eq!(state.queue(ScanScope::Selected).len(), 2);
        assert!(state.toggle_album("a", false) == SelectionResult::Changed);
        assert_ne!(state.selection_epoch, launch_epoch);
        assert!(state.selected_compilation_track_paths.is_empty());
        assert_eq!(state.queue(ScanScope::Selected)[0].album_key, "a");
        assert_eq!(state.select_pending_compilation_tracks("b", false), Ok(3));
        let relaunch_epoch = state.selection_epoch;
        assert_eq!(
            state.toggle_compilation_track("b", "four.mp3", false),
            SelectionResult::Changed
        );
        assert_ne!(state.selection_epoch, relaunch_epoch);
    }

    #[test]
    fn fallback_select_all_reprocesses_each_track_without_closing_album() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|item| item.snapshot.album_key == "b")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation_tracks = vec![
            MediaTrackSnapshot {
                path: "done.mp3".into(),
                title: "Done".into(),
                artist: "Alpha".into(),
                embedded_artwork_recorded: true,
            },
            MediaTrackSnapshot {
                path: "next.mp3".into(),
                title: "Next".into(),
                artist: "Alpha".into(),
                embedded_artwork_recorded: false,
            },
            MediaTrackSnapshot {
                path: "last.mp3".into(),
                title: "Last".into(),
                artist: "Beta".into(),
                embedded_artwork_recorded: false,
            },
        ];
        state.set_show_tracks(true);
        state.focused_album_key = Some("b".into());
        assert_eq!(state.select_all_for_review(), 3);
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 3);
        assert_eq!(queue[0].compilation_track_path.as_deref(), Some("done.mp3"));
        assert_eq!(queue[1].compilation_track_path.as_deref(), Some("next.mp3"));
        assert_eq!(queue[2].compilation_track_path.as_deref(), Some("last.mp3"));
        let selection_epoch = state.selection_epoch;
        state.mark_target_completed(&queue[0]);
        assert_eq!(state.selection_epoch, selection_epoch);
        assert_eq!(state.focused_album_key.as_deref(), Some("b"));
        let remaining = state.queue(ScanScope::Selected);
        assert_eq!(remaining.len(), 2);
        assert_eq!(
            remaining[0].compilation_track_path.as_deref(),
            Some("next.mp3")
        );
        state.mark_target_completed(&queue[1]);
        state.mark_target_completed(&queue[2]);
        assert!(state.queue(ScanScope::Selected).is_empty());
        assert_eq!(state.focused_album_key.as_deref(), Some("b"));
    }

    #[test]
    fn selecting_compilation_album_replaces_explicit_track_target() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Alpha\Fresh\01.flac".to_string(),
            title: "One".to_string(),
            artist: String::new(),
            embedded_artwork_recorded: false,
        }];

        assert_eq!(
            state.toggle_compilation_track("a", r"C:\Music\Alpha\Fresh\01.flac", false,),
            SelectionResult::Changed
        );
        assert!(
            state.queue(ScanScope::Selected)[0]
                .compilation_track_path
                .is_some()
        );

        assert_eq!(state.toggle_album("a", false), SelectionResult::Changed);
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 1);
        assert!(queue[0].compilation_track_path.is_none());
        assert!(state.selected_compilation_track_paths.is_empty());
    }

    #[test]
    fn deselecting_an_artist_clears_its_explicit_compilation_tracks() {
        let mut state = library();
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.compilation = true;
        album.snapshot.compilation_track_art_eligible = true;
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: r"C:\Music\Alpha\Fresh\01.flac".to_string(),
            title: "One".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: false,
        }];
        assert_eq!(
            state.toggle_artist("Alpha", false),
            SelectionResult::Changed
        );
        assert_eq!(
            state.toggle_compilation_track("a", r"C:\Music\Alpha\Fresh\01.flac", false,),
            SelectionResult::Changed
        );
        assert_eq!(state.selected_compilation_track_paths.len(), 1);
        assert_eq!(
            state.toggle_artist("Alpha", false),
            SelectionResult::Changed
        );
        assert!(state.selected_compilation_track_paths.is_empty());
    }

    #[test]
    fn completed_green_comp_track_can_be_selected_again_for_review() {
        let mut state = library();
        let track_path = r"C:\Music\Alpha\Fresh\01.flac";
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: track_path.to_string(),
            title: "One".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: true,
        }];
        album.state = AlbumState::Processed;
        state.view = LibraryView::Artists;
        state.focused_artist = Some("Alpha".to_string());

        assert_eq!(
            state.toggle_compilation_track("a", track_path, false),
            SelectionResult::Changed
        );
        let queue = state.queue(ScanScope::Selected);
        assert_eq!(queue.len(), 1);
        assert_eq!(queue[0].compilation_track_path.as_deref(), Some(track_path));
        state.mark_target_completed(&queue[0]);
        assert_eq!(
            state.toggle_compilation_track("a", track_path, false),
            SelectionResult::Changed
        );
        assert_eq!(state.queue(ScanScope::Selected).len(), 1);
    }

    #[test]
    fn fallback_file_row_selection_is_idempotent() {
        let mut state = library();
        let track_path = r"C:\Music\Alpha\Fresh\01.flac";
        let album = state
            .albums
            .iter_mut()
            .find(|album| album.snapshot.album_key == "a")
            .unwrap();
        album.snapshot.album_mbid.clear();
        album.snapshot.compilation = true;
        album.snapshot.compilation_tracks = vec![MediaTrackSnapshot {
            path: track_path.to_string(),
            title: "One".to_string(),
            artist: "Alpha".to_string(),
            embedded_artwork_recorded: false,
        }];
        state.view = LibraryView::Artists;
        state.focused_artist = Some("Alpha".to_string());

        assert_eq!(
            state.select_compilation_track("a", track_path, false),
            SelectionResult::Changed
        );
        let first_epoch = state.selection_epoch;
        assert_eq!(
            state.select_compilation_track("a", track_path, false),
            SelectionResult::Changed
        );
        assert_ne!(state.selection_epoch, first_epoch);
        assert!(
            state
                .selected_compilation_track_paths
                .contains(&track_path.to_ascii_lowercase())
        );
        assert_eq!(state.queue(ScanScope::Selected).len(), 1);
    }

    #[test]
    fn candidate_and_musicbrainz_events_are_rust_owned() {
        let mut config = Config::default();
        config.sources.cover_sources = vec!["local".to_string(), "musicbrainz".to_string()];
        config.sources.cover_sources.remove(0);
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(config, snapshot).unwrap();
        state.apply_runtime_event(&json!({
            "event":"candidates",
            "recommended_index":2,
            "items":[
                {"index":1,"source":"local","width":600,"height":600,"range_class":"lower","policy_status":"accept","cache_path":"a.jpg","url":"","recommended":false},
                {"index":2,"source":"musicbrainz","width":1800,"height":1800,"range_class":"ideal","policy_status":"accept","cache_path":"b.jpg","url":"https://example.invalid","recommended":true}
            ]
        }));
        assert_eq!(state.selected_candidate, Some(2));
        assert_eq!(state.candidate_decision("use").unwrap()["index"], 2);
        let explicit_write = state.candidate_decision("write").unwrap();
        assert_eq!(explicit_write["action"], "use");
        assert_eq!(explicit_write["index"], 2);
        assert_eq!(explicit_write["explicit_write"], true);
        state.apply_runtime_event(&json!({
            "event":"musicbrainz_matches",
            "album_artist":"Alpha",
            "album":"Fresh",
            "authority_recording_mbid":"11111111-1111-1111-1111-111111111111",
            "authority_artist_mbids":"22222222-2222-2222-2222-222222222222",
            "authority_release_mbid":"33333333-3333-3333-3333-333333333333",
            "items":[{"index":1,"release_title":"Fresh","release_artist":"Alpha","release_date":"2024","release_class":"album","release_mbid":"33333333-3333-3333-3333-333333333333","url":"https://musicbrainz.org/release/33333333-3333-3333-3333-333333333333","current":true,"visited":false}]
        }));
        assert_eq!(state.phase, RunPhase::AwaitingMusicBrainz);
        assert_eq!(state.musicbrainz_results.len(), 1);
        assert_eq!(
            state.operation_status,
            "MusicBrainz Recording-ID results ready · 1 release family · 1 edition"
        );
        assert_eq!(
            state.musicbrainz_authority_decision().unwrap()["action"],
            "use_musicbrainz_authority"
        );
    }

    #[test]
    fn compilation_musicbrainz_event_replaces_stale_album_search_identity() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album(
                "a",
                "10,000 Maniacs",
                "Love Among the Ruins",
                "processed",
            )],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.fallback_artist = "10,000 Maniacs".to_string();
        state.fallback_album = "Love Among the Ruins".to_string();

        state.apply_runtime_event(&json!({
            "event":"musicbrainz_matches",
            "compilation_track":true,
            "artist":"10,000 Maniacs",
            "title":"Because the Night",
            "album_artist":"Various Artists",
            "album":"Billboard Hot 100 Singles of 1994",
            "items":[]
        }));

        assert_eq!(state.fallback_artist, "10,000 Maniacs");
        assert_eq!(state.fallback_album, "Because the Night");
        assert!(state.fallback_active);
        assert_eq!(state.musicbrainz_authority.artist, "Various Artists");
        assert_eq!(
            state.musicbrainz_authority.album,
            "Billboard Hot 100 Singles of 1994"
        );
    }

    #[test]
    fn decision_pauses_keep_preview_and_review_controls_interactive() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.phase = RunPhase::Running;
        state.operation_busy = true;

        state.apply_runtime_event(&json!({"event":"decision_required"}));
        assert_eq!(state.phase, RunPhase::AwaitingCandidate);
        assert!(!state.operation_busy);
        assert_eq!(state.operation_status, "Waiting for an artwork decision");

        state.operation_busy = true;
        state.apply_runtime_event(&json!({
            "event":"musicbrainz_matches",
            "album_artist":"Alpha",
            "album":"Fresh",
            "items":[]
        }));
        assert_eq!(state.phase, RunPhase::AwaitingMusicBrainz);
        assert!(!state.operation_busy);
        assert_eq!(
            state.operation_status,
            "MusicBrainz Recording-ID lookup complete · no matching releases found"
        );

        state.operation_busy = true;
        state.apply_runtime_event(&json!({"event":"source_results_restored"}));
        assert_eq!(state.phase, RunPhase::AwaitingCandidate);
        assert!(!state.operation_busy);
        assert_eq!(
            state.operation_status,
            "Artwork candidates restored · waiting for a decision"
        );
    }

    #[test]
    fn musicbrainz_candidate_action_follows_the_available_browser_direction() {
        let mut state = application_state();
        assert!(state.candidate_decision("bypass").is_err());
        assert_eq!(
            state.candidate_decision("clear_bypass").unwrap()["action"],
            "clear_bypass"
        );
        assert!(state.candidate_decision("retry_musicbrainz").is_err());
        assert!(state.candidate_decision("back_to_musicbrainz").is_err());

        state.apply_runtime_event(&json!({
            "event": "candidates",
            "items": [],
            "musicbrainz_matches_available": true
        }));
        state.apply_runtime_event(&json!({
            "event": "decision_required",
            "reason": "review",
            "musicbrainz_matches_available": true
        }));
        assert_eq!(state.phase, RunPhase::AwaitingCandidate);
        assert!(state.musicbrainz_matches_available);
        assert_eq!(
            state.candidate_decision("retry_musicbrainz").unwrap()["action"],
            "retry_musicbrainz"
        );

        state.musicbrainz_matches_available = false;
        state.musicbrainz_retry_available = true;
        assert_eq!(
            state.candidate_decision("retry_musicbrainz").unwrap()["action"],
            "retry_musicbrainz"
        );

        state.musicbrainz_retry_available = false;
        state.musicbrainz_back_available = true;
        assert_eq!(
            state.candidate_decision("back_to_musicbrainz").unwrap()["action"],
            "back_musicbrainz"
        );
    }

    #[test]
    fn musicbrainz_panel_puts_top_matches_above_artist_priority() {
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches",
            "used_fuzzy_search": true,
            "items": [
                {
                    "index": 1, "recording_artist": "Little Eva",
                    "release_artist": "Various Artists", "release_class": "compilation",
                    "release_title": "Billboard Hits", "release_mbid": "comp",
                    "score": 100
                },
                {
                    "index": 2, "recording_artist": "Little Eva",
                    "release_artist": "Little Eva", "release_class": "compilation",
                    "release_title": "The Loco-Motion",
                    "release_mbid": "db5caf84-8053-4ab8-a7f5-eb1cd8c954d6",
                    "score": 94
                }
            ]
        }));
        assert_eq!(state.musicbrainz_results[0].release_mbid, "comp");
    }

    #[test]
    fn musicbrainz_sections_sort_families_by_match_even_without_fuzzy_search() {
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches",
            "used_fuzzy_search": false,
            "items": [
                {"index": 1, "recording_artist": "Aaliyah", "release_artist": "Various Artists", "release_class": "soundtrack", "release_title": "Other Exact", "release_mbid": "other-exact", "score": 100},
                {"index": 2, "recording_artist": "Aaliyah", "release_artist": "Aaliyah", "release_class": "album", "release_title": "Artist Lower", "release_mbid": "artist-lower", "score": 72},
                {"index": 3, "recording_artist": "Aaliyah", "release_artist": "Various Artists", "release_class": "compilation", "release_title": "Other Lower", "release_mbid": "other-lower", "score": 88},
                {"index": 4, "recording_artist": "Aaliyah", "release_artist": "Aaliyah", "release_class": "album", "release_title": "Artist Higher", "release_mbid": "artist-higher", "score": 98}
            ]
        }));
        assert_eq!(
            state
                .musicbrainz_results
                .iter()
                .map(|item| item.release_mbid.as_str())
                .collect::<Vec<_>>(),
            vec![
                "other-exact",
                "artist-higher",
                "artist-lower",
                "other-lower"
            ]
        );
    }

    #[test]
    fn musicbrainz_release_without_art_returns_a_visible_warning() {
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event":"musicbrainz_matches",
            "album_artist":"Various Artists",
            "album":"Rock Star: Music From the Motion Picture",
            "notice":"No usable artwork is available for Rock Star · choose another MusicBrainz release",
            "items":[{
                "index":1,
                "release_title":"Rock Star",
                "release_artist":"Various Artists",
                "release_mbid":"33333333-3333-3333-3333-333333333333",
                "visited":true
            }]
        }));

        assert_eq!(state.phase, RunPhase::AwaitingMusicBrainz);
        assert_eq!(
            state.operation_status,
            "No usable artwork is available for Rock Star · choose another MusicBrainz release"
        );
        assert!(state.musicbrainz_results[0].visited);
        assert!(
            state
                .log
                .iter()
                .any(|line| line.contains("No usable artwork"))
        );
    }

    #[test]
    fn verified_recording_with_title_suggestions_is_not_called_an_id_mismatch() {
        let mut state = application_state();
        state.apply_runtime_event(&json!({
            "event": "musicbrainz_matches",
            "identity_status": "valid",
            "used_fuzzy_search": true,
            "items": [
                {"index": 1, "release_title": "Exact Album", "release_artist": "Shelley Fabares", "release_mbid": "11111111-1111-1111-1111-111111111111", "score": 100},
                {"index": 2, "release_title": "Suggested Album", "release_artist": "Various Artists", "release_mbid": "22222222-2222-2222-2222-222222222222", "score": 94}
            ]
        }));
        assert!(state.operation_status.contains("Recording ID verified"));
        assert!(state.operation_status.contains("title suggestions"));
        assert!(!state.operation_status.contains("ID mismatch"));
        assert_eq!(state.musicbrainz_results[0].score, 100);
    }

    #[test]
    fn dynamic_sources_and_candidate_filters_use_config_v5_authority() {
        let mut config = Config::default();
        config.sources.cover_sources = vec!["itunes".to_string(), "discogs".to_string()];
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(config, snapshot).unwrap();
        assert_eq!(
            state
                .sources
                .iter()
                .map(|source| source.name.as_str())
                .collect::<Vec<_>>(),
            vec![
                "samples",
                "local",
                "itunes",
                "discogs",
                "deezer",
                "fanarttv",
                "lastfm",
                "navidrome",
                "amazon",
            ]
        );
        let navidrome = state
            .sources
            .iter()
            .find(|source| source.name == "navidrome")
            .unwrap();
        assert!(!navidrome.enabled);
        assert_eq!(navidrome.status, "Excluded");
        state.move_source("discogs", -1).unwrap();
        assert_eq!(
            state.config.sources.cover_sources,
            vec!["discogs", "itunes"]
        );
        state.set_source_enabled("itunes", false).unwrap();
        assert_eq!(state.config.sources.exclude_cover_sources, vec!["itunes"]);
        state.apply_runtime_event(&json!({
            "event":"candidates",
            "items":[
                {"index":1,"source":"itunes","width":1800,"height":1800,"range_class":"ideal","policy_status":"accept","cache_path":"a.jpg"},
                {"index":2,"source":"discogs","width":1200,"height":1200,"range_class":"lower","policy_status":"accept","cache_path":"b.jpg"}
            ]
        }));
        state.set_candidate_source_filter("discogs");
        state.set_candidate_range_filter("lower");
        assert_eq!(state.visible_candidates().len(), 1);
        assert_eq!(state.visible_candidates()[0].index, 2);
        state.set_source_enabled("navidrome", true).unwrap();
        assert_eq!(
            state.config.sources.cover_sources,
            vec!["discogs", "itunes", "navidrome"]
        );
        assert!(
            state
                .sources
                .iter()
                .find(|source| source.name == "navidrome")
                .unwrap()
                .enabled
        );
        state.move_source_to("navidrome", "discogs").unwrap();
        assert_eq!(
            state.config.sources.cover_sources,
            vec!["navidrome", "discogs", "itunes"]
        );
        assert_eq!(
            state
                .sources
                .iter()
                .map(|source| source.name.as_str())
                .collect::<Vec<_>>(),
            vec![
                "samples",
                "local",
                "navidrome",
                "discogs",
                "itunes",
                "deezer",
                "fanarttv",
                "lastfm",
                "amazon",
            ]
        );
        state.move_source_to("navidrome", "itunes").unwrap();
        assert_eq!(
            state.config.sources.cover_sources,
            vec!["discogs", "itunes", "navidrome"]
        );
    }

    #[test]
    fn runtime_samples_and_webp_stills_share_selectable_source_authority() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.phase = RunPhase::Running;
        state.apply_runtime_event(&json!({
            "event":"candidates",
            "recommended_index":1,
            "items":[
                {"index":1,"source":"webpstill","width":1800,"height":1800,"source_range_class":"Ideal","range_class":"Ideal","policy_status":"accept","acceptable":true,"image_type":"FrontCover","local_origin":"cover-file","cache_path":"cover.jpg"},
                {"index":2,"source":"samples","width":1800,"height":1800,"source_range_class":"Ideal","range_class":"Ideal","policy_status":"accept","acceptable":true,"image_type":"Sample · itunes","cache_path":"sample.jpg"}
            ]
        }));

        let local = state
            .sources
            .iter()
            .find(|source| source.name.eq_ignore_ascii_case("local"))
            .unwrap();
        let samples = state
            .sources
            .iter()
            .find(|source| source.name.eq_ignore_ascii_case("samples"))
            .unwrap();
        assert_eq!(local.candidate_count, 1);
        assert_eq!(samples.candidate_count, 1);
        state.set_candidate_source_filter("local");
        assert_eq!(state.visible_candidates()[0].source, "webpstill");
        state.upscale_preview_only = false;
        assert!(state.select_candidate(2));
        assert!(state.upscale_preview_only);
        assert_eq!(state.candidate_decision("use").unwrap()["index"], 2);
    }

    #[test]
    fn config_mode_and_replacement_refresh_rust_owned_runtime_projection() {
        let mut config = Config {
            mode: Mode::Write,
            ..Config::default()
        };
        config.sources.cover_sources = vec!["itunes".to_string()];
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(config, snapshot).unwrap();
        assert_eq!(state.launch_mode, LaunchMode::LiveWrite);
        assert_eq!(
            state
                .sources
                .iter()
                .map(|source| source.name.as_str())
                .collect::<Vec<_>>(),
            vec![
                "samples",
                "local",
                "itunes",
                "deezer",
                "fanarttv",
                "lastfm",
                "discogs",
                "navidrome",
                "amazon",
            ]
        );

        let mut replacement = state.config.clone();
        replacement.mode = Mode::Read;
        replacement.sources.cover_sources = vec!["discogs".to_string()];
        state.replace_config(replacement).unwrap();
        assert_eq!(state.launch_mode, LaunchMode::Read);
        assert_eq!(
            state
                .sources
                .iter()
                .map(|source| source.name.as_str())
                .collect::<Vec<_>>(),
            vec![
                "samples",
                "local",
                "discogs",
                "deezer",
                "itunes",
                "fanarttv",
                "lastfm",
                "navidrome",
                "amazon",
            ]
        );
    }

    #[test]
    fn adjustments_project_preview_and_apply_modes_into_real_decisions() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.apply_runtime_event(&json!({
            "event":"candidates",
            "recommended_index":1,
            "items":[{"index":1,"source":"local","width":900,"height":900,"range_class":"lower","policy_status":"accept","cache_path":"a.jpg"}]
        }));
        state.adjustments.picture_percent = 7;
        state.adjustments.preserve_source_resolution = true;
        state.adjustments.apply_edit_profile = false;
        let preview = state.candidate_decision("use").unwrap();
        assert_eq!(preview["preserve_source_resolution"], true);
        assert_eq!(preview["apply_edit_profile"], false);
        assert_eq!(preview["upscale_picture_percent"], 7);
        state.adjustments.preserve_source_resolution = false;
        state.adjustments.apply_edit_profile = true;
        let apply = state.candidate_decision("use").unwrap();
        assert_eq!(apply["preserve_source_resolution"], false);
        assert_eq!(apply["apply_edit_profile"], true);
        state.persist_adjustments_to_config();
        assert_eq!(state.config.output.upscale_picture_percent, 7);
    }

    #[test]
    fn negative_sharpen_slider_routes_to_valid_softness_for_comp_decisions() {
        let mut adjustments = AdjustmentState::from_config(&Config::default());
        adjustments.sharpen_percent = -8;
        adjustments.softness_percent = 0;
        assert_eq!(adjustments.effective_sharpness(), (0, 8));
        let decision = adjustments.as_decision_fields();
        assert_eq!(decision["upscale_sharpen_percent"], 0);
        assert_eq!(decision["upscale_softness_percent"], 8);

        adjustments.sharpen_percent = 5;
        adjustments.softness_percent = -4;
        assert_eq!(adjustments.effective_sharpness(), (9, 0));
    }

    #[test]
    fn mature_media_filters_and_selection_modes_are_composable() {
        let mut state = artist_library();
        state.set_view(LibraryView::Albums);
        state.set_status_filters([StatusFilter::Unprocessed, StatusFilter::Incomplete]);
        assert_eq!(state.rows().len(), 2);
        assert_eq!(state.status_count(StatusFilter::Processed), 1);
        state.set_artist_filter("Alpha");
        state.set_album_filter("Fresh");
        assert_eq!(state.rows().len(), 1);
        assert_eq!(state.select_filtered_for_review().unwrap(), 1);
        assert_eq!(state.selected_count(), 1);

        state.select_none();
        state.set_artist_filter("");
        state.set_album_filter("");
        assert_eq!(state.select_filtered_for_review().unwrap(), 2);
        state.select_none();
        state.set_status_filter(StatusFilter::All);
        assert!(state.select_filtered_for_review().is_err());
        state.toggle_artist("Alpha", false);
        state.select_none();
        assert_eq!(state.select_all_for_focused_artist().unwrap(), 1);
        assert!(
            state
                .albums
                .iter()
                .any(|album| { album.snapshot.album_key == "a" && album.selected })
        );
        assert!(
            !state
                .albums
                .iter()
                .any(|album| { album.snapshot.album_key == "b" && album.selected })
        );
    }

    #[test]
    fn candidate_tri_state_comparison_hover_and_fallback_are_rust_owned() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.apply_runtime_event(&json!({
            "event":"candidates",
            "recommended_index":1,
            "items":[
                {"index":1,"source":"local","width":1800,"height":1800,"source_range_class":"Ideal","range_class":"Ideal","policy_status":"accept","acceptable":true,"image_type":"FrontCover","cache_path":"a.jpg"},
                {"index":2,"source":"discogs","width":500,"height":500,"source_range_class":"BelowMinimum","range_class":"BelowMinimum","policy_status":"reject","acceptable":false,"image_type":"BackCover","cache_path":"b.jpg"}
            ]
        }));
        assert_eq!(
            state.candidate_filter_disposition("type", "FrontCover"),
            CandidateFilterDisposition::Included
        );
        assert_eq!(
            state.cycle_candidate_filter("type", "FrontCover").unwrap(),
            CandidateFilterDisposition::Disregarded
        );
        assert_eq!(state.visible_candidates().len(), 1);
        assert_eq!(state.visible_candidates()[0].index, 2);
        assert_eq!(
            state.cycle_candidate_filter("type", "FrontCover").unwrap(),
            CandidateFilterDisposition::Neutral
        );
        assert_eq!(state.visible_candidates().len(), 2);
        state.clear_candidate_filters();
        assert!(state.toggle_candidate_comparison(2));
        assert_eq!(state.comparison_candidates().len(), 2);
        state.hover_enabled = true;
        state.set_candidate_hover(2, true);
        assert_eq!(state.preview_candidate().unwrap().index, 2);
        state.fallback_active = true;
        state.fallback_reason = "no deterministic authority".to_string();
        state.fallback_artist = "Alpha".to_string();
        state.fallback_album = "Fresh".to_string();
        let retry = state.fallback_retry_decision("Alpha", "Fresh").unwrap();
        assert_eq!(retry["action"], "retry");
    }

    #[test]
    fn artist_and_album_samples_are_discovered_and_enabled_for_each_review() {
        let directory = TempDir::new().unwrap();
        let samples = directory.path().join("samples");
        let blonde = samples.join("Bob Dylan").join("Blonde on Blonde");
        let blood = samples.join("Bob Dylan").join("Blood on the Tracks");
        fs::create_dir_all(&blonde).unwrap();
        fs::create_dir_all(&blood).unwrap();
        fs::write(blonde.join("itunes.sample.jpg"), b"artist-count").unwrap();
        fs::write(blood.join("discogs.sample.png"), b"artist-count").unwrap();

        let mut config = Config::default();
        config.samples.sample_write = true;
        config.samples.sample_dir = samples.to_string_lossy().into_owned();
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Bob Dylan", "Blonde on Blonde", "unprocessed")],
        };
        let mut state = ApplicationState::new(config, snapshot).unwrap();
        state.library.focused_artist = Some("Bob Dylan".to_string());
        state.synchronize_focused_artist();

        let source = state
            .sources
            .iter()
            .find(|source| source.name == "samples")
            .unwrap();
        assert!(source.enabled);
        assert_eq!(source.candidate_count, 2);
        assert_eq!(state.candidate_filter_count("type", "Samples"), 2);
        assert_eq!(
            state.candidate_filter_disposition("type", "Samples"),
            CandidateFilterDisposition::Included
        );
    }

    #[test]
    fn musicbrainz_filters_order_and_authority_editing_match_the_mature_contract() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.apply_runtime_event(&json!({
            "event":"musicbrainz_matches",
            "album_artist":"Alpha",
            "album":"Fresh",
            "authority_release_mbid":"33333333-3333-3333-3333-333333333333",
            "items":[
                {"index":2,"release_title":"Compilation","release_artist":"Various Artists","release_date":"2020","release_class":"compilation","release_mbid":"44444444-4444-4444-4444-444444444444","release_group_mbid":"dddddddd-dddd-dddd-dddd-dddddddddddd","release_group_title":"Compilation","country":"GB"},
                {"index":3,"release_title":"Fresh","release_artist":"Alpha","release_date":"2023","release_class":"album","release_mbid":"55555555-5555-5555-5555-555555555555","release_group_mbid":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","release_group_title":"Fresh","country":"GB"},
                {"index":1,"release_title":"Fresh","release_artist":"Alpha","release_date":"2024","release_class":"album","release_mbid":"33333333-3333-3333-3333-333333333333","release_group_mbid":"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa","release_group_title":"Fresh","country":"US","current":true}
            ]
        }));
        assert_eq!(state.musicbrainz_results[0].index, 1);
        assert_eq!(state.musicbrainz_results[1].index, 3);
        assert!(
            state
                .operation_status
                .contains("2 release families · 3 editions")
        );
        assert!(state.select_musicbrainz_result(1));
        assert_eq!(state.selected_musicbrainz_result, Some(1));
        assert!(
            state
                .operation_status
                .contains("Current MusicBrainz authority selected · Alpha — Fresh")
        );
        assert_eq!(state.operation_tone, "magenta");
        assert_eq!(
            state.selected_musicbrainz_result_decision().unwrap()["index"],
            1
        );
        assert!(state.musicbrainz_results[0].visited);
        state.set_musicbrainz_artist_filter("Various Artists");
        assert_eq!(state.visible_musicbrainz_results().len(), 1);
        let edited = state
            .musicbrainz_authority_decision_with_ids(
                "11111111-1111-1111-1111-111111111111",
                "22222222-2222-2222-2222-222222222222",
                "33333333-3333-3333-3333-333333333333",
            )
            .unwrap();
        assert_eq!(edited["action"], "use_musicbrainz_authority");
        let recording_only = state
            .musicbrainz_authority_decision_with_ids(
                "11111111-1111-1111-1111-111111111111",
                "22222222-2222-2222-2222-222222222222",
                "",
            )
            .unwrap();
        assert_eq!(recording_only["release_mbid"], "");
        let multi_artist = state
            .musicbrainz_authority_decision_with_ids(
                "11111111-1111-1111-1111-111111111111",
                "6de0f914-3e60-4418-be3b-42e0feb6eb4d, dff0d392-4cd5-4052-9fbb-f485df3891e5",
                "",
            )
            .unwrap();
        assert_eq!(multi_artist["action"], "use_musicbrainz_authority");
        assert!(
            state
                .musicbrainz_authority_decision_with_ids(
                    "11111111-1111-1111-1111-111111111111",
                    "6de0f914-3e60-4418-be3b-42e0feb6eb4d, invalid",
                    "",
                )
                .is_err()
        );
        assert!(
            state
                .musicbrainz_authority_decision_with_ids("", "", "")
                .is_err()
        );
        assert!(
            state
                .musicbrainz_authority_decision_with_ids("bad", "", "bad")
                .is_err()
        );
    }

    #[test]
    fn a_new_musicbrainz_result_set_clears_filters_that_would_hide_its_rows() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![album("a", "Alpha", "Fresh", "unprocessed")],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.set_musicbrainz_artist_filter("10cc");
        state.set_musicbrainz_release_type_filter("album");

        state.apply_runtime_event(&json!({
            "event":"musicbrainz_matches",
            "album_artist":"Various Artists",
            "album":"Compilation",
            "items":[
                {"index":1,"release_title":"Pop Classics","release_artist":"Various Artists","release_class":"compilation","release_mbid":"80598939-6881-4c6f-8a93-2a490d5cffa3"},
                {"index":2,"release_title":"Avro Arbeidsvitaminen, volume 8","release_artist":"Various Artists","release_class":"compilation","release_mbid":"e41a52f1-98d9-4614-a05c-e687cdba8b40"}
            ]
        }));

        assert!(state.musicbrainz_artist_filter.is_none());
        assert!(state.musicbrainz_release_type_filter.is_none());
        assert_eq!(state.visible_musicbrainz_results().len(), 2);
    }

    #[test]
    fn all_adjustments_can_be_activated_toggled_and_reordered() {
        let snapshot = MediaSnapshot {
            artist_catalog: None,
            schema_version: crate::media_database::SCHEMA_VERSION,
            database_path: String::new(),
            canonical_root: String::new(),
            local_root: String::new(),
            albums: vec![],
        };
        let mut state = ApplicationState::new(Config::default(), snapshot).unwrap();
        state.set_primary_adjustments(&[
            "Gamma".to_string(),
            "Gamma".to_string(),
            "Softness".to_string(),
        ]);
        assert_eq!(state.primary_adjustments.len(), 2);
        assert_eq!(state.primary_adjustments[0], "Gamma");
        assert!(state.move_primary_adjustment("Gamma", 1));
        assert_eq!(state.primary_adjustments[1], "Gamma");
        assert!(state.promote_primary_adjustment("Brightness"));
        assert_eq!(state.primary_adjustments.len(), 3);
        assert!(state.promote_primary_adjustment("Brightness"));
        assert_eq!(state.primary_adjustments.len(), 2);
        state.activate_all_adjustments();
        assert_eq!(state.primary_adjustments.len(), 11);
        assert!(
            state
                .primary_adjustments
                .iter()
                .any(|name| name == "Exposure")
        );
        assert!(
            state
                .primary_adjustments
                .iter()
                .any(|name| name == "Softness")
        );
    }
}
