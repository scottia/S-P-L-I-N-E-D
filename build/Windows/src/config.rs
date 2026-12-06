use crate::media_classification_settings::MediaClassificationSettings;
use crate::musicbrainz::MusicBrainzConfig;
use crate::portable::{app_layout, display_path, state_root};
use crate::source_policy::SourcePolicyConfig;
use serde::de::{self, Visitor};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};
use std::fmt;
use std::path::{Path, PathBuf};

pub const CURRENT_CONFIG_VERSION: u32 = 5;
pub const SUPPORTED_COVER_SOURCES: [&str; 9] = [
    "deezer",
    "itunes",
    "fanarttv",
    "lastfm",
    "musicbrainz",
    "coverartarchive",
    "discogs",
    "amazon",
    "navidrome",
];
pub const SUPPORTED_SOURCE_POLICIES: [&str; 9] = [
    "deezer",
    "itunes",
    "fanarttv",
    "lastfm",
    "musicbrainz",
    "coverartarchive",
    "discogs",
    "amazon",
    "navidrome",
];

// Public portable defaults are deliberately neutral. User library locations,
// ignore rules, and provider exclusions belong in the user's config, not in
// the compiled application.
pub const DEFAULT_MUSIC_LIBRARY: &str = "";
pub const DEFAULT_SCAN_LIBRARY_DIR: &str = "";
pub const DEFAULT_DATABASE_DIR: &str = "_db";
pub const DEFAULT_CACHE_DIR: &str = "_cache";
pub const DEFAULT_SAMPLE_DIR: &str = DEFAULT_CACHE_DIR;
pub const DEFAULT_CREDENTIAL_DIR: &str = "credentials";
pub const DEFAULT_IGNORED_SUBS: [&str; 0] = [];
/// Navidrome's default single-value Artist split contract. True multi-value
/// tags remain authoritative and are never split with this expression.
pub const DEFAULT_ARTIST_SEPARATOR_REGEX: &str = r"(?i)(?: / | feat\. | feat | ft\. | ft |; )";
pub const DEFAULT_ARTIST_SEPARATOR_PROFILE: &str = "Navidrome default";

fn default_artist_separator_regex() -> String {
    DEFAULT_ARTIST_SEPARATOR_REGEX.to_string()
}

fn default_index_batch_size() -> usize {
    16
}

fn default_index_batch_adaptive() -> bool {
    true
}

fn default_index_metadata_readers() -> usize {
    16
}

fn default_index_large_album_track_threshold() -> usize {
    100
}

fn default_artist_separator_profile() -> String {
    DEFAULT_ARTIST_SEPARATOR_PROFILE.to_string()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Mode {
    Write,
    Read,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Verbosity {
    None,
    Error,
    Warn,
    Info,
    Debug,
    Trace,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub struct RangeConfig {
    pub min: u32,
    pub ideal: u32,
    pub max: u32,
    pub ladder: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ScanConfig {
    pub scan_mode: bool,
    pub library_scan: bool,
    #[serde(default)]
    pub scan_mode_timeout: ScanTimeout,
    #[serde(default = "default_database_directory")]
    pub cache_dir: String,
    /// Persistent, per-artist images for Various Artists and soundtrack folders.
    #[serde(default)]
    pub shared_artist_art_dir: String,
    /// Disposable downloaded and derived artwork used only during an active run.
    /// Older Config v5 files omit this field and continue to use `cache_dir`.
    #[serde(default)]
    pub temporary_cache_dir: String,
    /// Use rollback journaling for an intentionally shared/network SQLite file.
    #[serde(default)]
    pub sqlite_shared: bool,
    /// Coordinate Album and COMP artwork overrides with WebGUI PostgreSQL,
    /// independently of SQLite journaling mode.
    #[serde(default)]
    pub postgres_coordination: bool,
    /// Optional coordination between Windows clients sharing one SQLite file.
    /// SQLite's own locking remains active when this is disabled.
    #[serde(default)]
    pub windows_client_lock: bool,
    #[serde(default = "default_log_dir")]
    pub log_dir: String,
    pub scan_library_dir: String,
    /// Maximum Album checkpoints committed in one bounded index transaction.
    #[serde(default = "default_index_batch_size")]
    pub index_batch_size: usize,
    /// Adapt the bounded batch at durable checkpoints. Set false to use the
    /// explicit `index_batch_size` unchanged for every checkpoint.
    #[serde(default = "default_index_batch_adaptive")]
    pub index_batch_adaptive: bool,
    /// Maximum concurrent local tag readers; database publication remains
    /// single-writer and deterministic.
    #[serde(default = "default_index_metadata_readers")]
    pub index_metadata_readers: usize,
    /// Albums at or above this track count are processed after ordinary
    /// Albums. Zero disables the deferred large-Album queue.
    #[serde(default = "default_index_large_album_track_threshold")]
    pub index_large_album_track_threshold: usize,
    /// Regex used only when a track/filename supplies one joined Artist value.
    /// Native multi-value ARTIST/TPE1 values are preserved without splitting.
    #[serde(default = "default_artist_separator_regex")]
    pub artist_separator_regex: String,
    /// Human-readable source shown in Settings (Navidrome, Custom, or import).
    #[serde(default = "default_artist_separator_profile")]
    pub artist_separator_profile: String,
}

#[derive(Debug, Clone, Copy, PartialEq, PartialOrd)]
pub struct ScanTimeout(pub f64);

impl Eq for ScanTimeout {}

impl Default for ScanTimeout {
    fn default() -> Self {
        Self(24.0)
    }
}

impl Serialize for ScanTimeout {
    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>
    where
        S: serde::Serializer,
    {
        serializer.serialize_f64(self.0)
    }
}

struct ScanTimeoutVisitor;

impl<'de> Visitor<'de> for ScanTimeoutVisitor {
    type Value = ScanTimeout;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("a non-negative number of hours, false, or 'off'")
    }

    fn visit_bool<E>(self, value: bool) -> Result<Self::Value, E>
    where
        E: de::Error,
    {
        if value {
            Err(E::custom("scan_mode_timeout may be false, but not true"))
        } else {
            Ok(ScanTimeout(0.0))
        }
    }

    fn visit_i64<E>(self, value: i64) -> Result<Self::Value, E>
    where
        E: de::Error,
    {
        self.visit_f64(value as f64)
    }

    fn visit_u64<E>(self, value: u64) -> Result<Self::Value, E>
    where
        E: de::Error,
    {
        self.visit_f64(value as f64)
    }

    fn visit_f64<E>(self, value: f64) -> Result<Self::Value, E>
    where
        E: de::Error,
    {
        if value.is_finite() && value >= 0.0 {
            Ok(ScanTimeout(value))
        } else {
            Err(E::custom(
                "scan_mode_timeout must be finite and non-negative",
            ))
        }
    }

    fn visit_str<E>(self, value: &str) -> Result<Self::Value, E>
    where
        E: de::Error,
    {
        if value.trim().eq_ignore_ascii_case("off") {
            return Ok(ScanTimeout(0.0));
        }
        value
            .trim()
            .parse::<f64>()
            .map_err(E::custom)
            .and_then(|value| self.visit_f64(value))
    }
}

impl<'de> Deserialize<'de> for ScanTimeout {
    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>
    where
        D: serde::Deserializer<'de>,
    {
        deserializer.deserialize_any(ScanTimeoutVisitor)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct LibraryConfig {
    pub music_library: String,
    #[serde(default)]
    pub various_artist_path: String,
    #[serde(default)]
    pub soundtracks_path: String,
    #[serde(default)]
    pub curated_compilations_path: String,
    pub ignored_subs: Vec<String>,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct SamplesConfig {
    pub sample_write: bool,
    pub sample_dir: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct CredentialsConfig {
    pub credential_dir: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct OutputConfig {
    pub preserve_file: bool,
    pub file_formats: Vec<String>,
    pub file_name: String,
    pub square: bool,
    pub square_mode: String,
    pub square_round_to: u32,
    pub embedded_thumbnail_size: u32,
    pub upscale_below_ideal: bool,
    pub upscale_max_percent: u32,
    pub upscale_adaptive_defaults: bool,
    pub upscale_picture_percent: i32,
    pub upscale_sharpen_percent: i32,
    pub upscale_softness_percent: i32,
    pub upscale_contrast_percent: i32,
    pub upscale_exposure_percent: i32,
    pub upscale_brightness_percent: i32,
    pub upscale_gamma_percent: i32,
    pub upscale_color_temperature: i32,
    pub upscale_hue_degrees: i32,
    pub upscale_darkness_percent: i32,
    pub upscale_tint_percent: i32,
    pub upscale_tint_color: String,
    pub evaluate_final_image: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct LoggingConfig {
    pub retention_days: u32,
    pub database_audit: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct HistoryConfig {
    pub enabled: bool,
    /// Zero means keep history forever.
    pub retention_days: u32,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, Default)]
pub struct ReadConfig {
    pub sample_dir: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct SourcesConfig {
    pub cover_sources: Vec<String>,
    pub exclude_cover_sources: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct LastFmConfig {
    pub credential_file: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct FanartTvConfig {
    pub credential_file: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct AiSplinedConfig {
    pub enabled: bool,
    pub endpoint: String,
    pub minimum_short_side: u32,
    pub allow_below_minimum_override: bool,
}

impl Default for AiSplinedConfig {
    fn default() -> Self {
        Self {
            enabled: false,
            endpoint: String::new(),
            minimum_short_side: 600,
            allow_below_minimum_override: false,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Config {
    #[serde(default = "default_config_version")]
    pub config_version: u32,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub storage_root: String,
    /// Self-description of the directory containing config.toml and ui.toml.
    /// Startup discovery uses an installation-scoped Windows bootstrap because
    /// a remote configuration file cannot locate itself.
    #[serde(default)]
    pub configuration_path: String,
    pub mode: Mode,
    pub verbosity: Verbosity,
    #[serde(default)]
    pub scan: ScanConfig,
    #[serde(default)]
    pub library: LibraryConfig,
    #[serde(default)]
    pub samples: SamplesConfig,
    // Legacy v1-v3 compatibility only. Accept old [read] when parsing but never
    // emit it into a v5 config.
    #[serde(default, skip_serializing)]
    pub read: ReadConfig,
    #[serde(default)]
    pub credentials: CredentialsConfig,
    #[serde(default, skip_serializing)]
    pub fanarttv: FanartTvConfig,
    #[serde(default, skip_serializing)]
    pub lastfm: LastFmConfig,
    #[serde(default, skip_serializing)]
    pub musicbrainz: MusicBrainzConfig,
    #[serde(default, alias = "splineai")]
    pub aisplined: AiSplinedConfig,
    #[serde(default)]
    pub output: OutputConfig,
    pub range: RangeConfig,
    #[serde(default)]
    pub sources: SourcesConfig,
    #[serde(default)]
    pub source_policies: BTreeMap<String, SourcePolicyConfig>,
    #[serde(default)]
    pub logging: LoggingConfig,
    #[serde(default)]
    pub history: HistoryConfig,
    /// Presentation-only media classification settings shared by Windows and WebGUI.
    #[serde(default)]
    pub media_classification: MediaClassificationSettings,
    /// Local presentation preset retained while the shared preset is active.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub media_classification_local: Option<MediaClassificationSettings>,
}

fn default_config_version() -> u32 {
    CURRENT_CONFIG_VERSION
}

impl Default for RangeConfig {
    fn default() -> Self {
        Self {
            min: 1200,
            ideal: 1800,
            max: 2400,
            ladder: 3600,
        }
    }
}

impl Default for ScanConfig {
    fn default() -> Self {
        Self {
            scan_mode: true,
            library_scan: false,
            scan_mode_timeout: ScanTimeout::default(),
            cache_dir: DEFAULT_DATABASE_DIR.to_string(),
            shared_artist_art_dir: String::new(),
            temporary_cache_dir: DEFAULT_CACHE_DIR.to_string(),
            sqlite_shared: false,
            postgres_coordination: false,
            windows_client_lock: false,
            log_dir: default_log_dir(),
            scan_library_dir: DEFAULT_SCAN_LIBRARY_DIR.to_string(),
            index_batch_size: default_index_batch_size(),
            index_batch_adaptive: default_index_batch_adaptive(),
            index_metadata_readers: default_index_metadata_readers(),
            index_large_album_track_threshold: default_index_large_album_track_threshold(),
            artist_separator_regex: default_artist_separator_regex(),
            artist_separator_profile: default_artist_separator_profile(),
        }
    }
}

fn default_database_directory() -> String {
    DEFAULT_DATABASE_DIR.to_string()
}

fn default_log_dir() -> String {
    "_logs".to_string()
}

impl Default for LibraryConfig {
    fn default() -> Self {
        Self {
            music_library: DEFAULT_MUSIC_LIBRARY.to_string(),
            various_artist_path: DEFAULT_MUSIC_LIBRARY.to_string(),
            soundtracks_path: DEFAULT_MUSIC_LIBRARY.to_string(),
            curated_compilations_path: DEFAULT_MUSIC_LIBRARY.to_string(),
            ignored_subs: DEFAULT_IGNORED_SUBS
                .iter()
                .map(|value| (*value).to_string())
                .collect(),
        }
    }
}

impl Default for CredentialsConfig {
    fn default() -> Self {
        Self {
            credential_dir: DEFAULT_CREDENTIAL_DIR.to_string(),
        }
    }
}

impl Default for OutputConfig {
    fn default() -> Self {
        Self {
            preserve_file: true,
            file_formats: vec!["jpeg".to_string(), "png".to_string(), "webp".to_string()],
            file_name: "cover".to_string(),
            square: true,
            square_mode: "crop".to_string(),
            square_round_to: 16,
            embedded_thumbnail_size: 1200,
            upscale_below_ideal: true,
            upscale_max_percent: 200,
            upscale_adaptive_defaults: true,
            upscale_picture_percent: 2,
            upscale_sharpen_percent: 4,
            upscale_softness_percent: 0,
            upscale_contrast_percent: 10,
            upscale_exposure_percent: -5,
            upscale_brightness_percent: -1,
            upscale_gamma_percent: -6,
            upscale_color_temperature: 0,
            upscale_hue_degrees: 0,
            upscale_darkness_percent: 0,
            upscale_tint_percent: 0,
            upscale_tint_color: "#FFB36B".to_string(),
            evaluate_final_image: true,
        }
    }
}

impl Default for LoggingConfig {
    fn default() -> Self {
        Self {
            retention_days: 14,
            database_audit: false,
        }
    }
}

impl Default for HistoryConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            retention_days: 14,
        }
    }
}

impl Default for SourcesConfig {
    fn default() -> Self {
        Self {
            cover_sources: SUPPORTED_COVER_SOURCES
                .iter()
                .map(|source| (*source).to_string())
                .collect(),
            exclude_cover_sources: Vec::new(),
        }
    }
}

impl Default for LastFmConfig {
    fn default() -> Self {
        Self {
            credential_file: "lastfm.json".to_string(),
        }
    }
}

impl Default for FanartTvConfig {
    fn default() -> Self {
        Self {
            credential_file: "fanarttv.json".to_string(),
        }
    }
}

impl Config {
    pub fn storage(&self) -> Result<crate::storage::Storage, String> {
        if self.storage_root.is_empty() {
            return crate::portable::installation_storage();
        }
        crate::storage::Storage::new(Path::new(&self.storage_root))
    }

    pub fn storage_path(&self, purpose: &str) -> PathBuf {
        self.storage()
            .expect("validated installation storage root")
            .path(purpose)
    }

    pub fn use_storage(&mut self, storage: &crate::storage::Storage) -> Result<(), String> {
        for purpose in [
            "windows_config",
            "windows_credentials",
            "sqlite",
            "catalog",
            "temporary",
            "artist_art",
            "sqlite_logs",
            "sqlite_run",
            "samples",
            "queue_database",
        ] {
            storage.checked_path(purpose)?;
        }
        storage.apply(self);
        let credentials = storage.path("windows_credentials");
        self.fanarttv.credential_file = credentials
            .join("fanarttv.json")
            .to_string_lossy()
            .into_owned();
        self.lastfm.credential_file = credentials
            .join("lastfm.json")
            .to_string_lossy()
            .into_owned();
        self.musicbrainz.token_file = credentials
            .join("musicbrainz.json")
            .to_string_lossy()
            .into_owned();
        Ok(())
    }
}

impl Default for Config {
    fn default() -> Self {
        let musicbrainz = MusicBrainzConfig {
            token_file: "musicbrainz.json".to_string(),
            ..MusicBrainzConfig::default()
        };

        let mut source_policies = BTreeMap::new();
        source_policies.insert(
            "amazon".to_string(),
            SourcePolicyConfig {
                enabled: true,
                include_in_artist_art_search: Some(true),
                strict_override: true,
                ..SourcePolicyConfig::default()
            },
        );

        Self {
            config_version: CURRENT_CONFIG_VERSION,
            storage_root: String::new(),
            configuration_path: String::new(),
            mode: Mode::Read,
            verbosity: Verbosity::Info,
            scan: ScanConfig::default(),
            library: LibraryConfig::default(),
            samples: SamplesConfig::default(),
            read: ReadConfig::default(),
            credentials: CredentialsConfig::default(),
            fanarttv: FanartTvConfig::default(),
            lastfm: LastFmConfig::default(),
            musicbrainz,
            aisplined: AiSplinedConfig::default(),
            output: OutputConfig::default(),
            range: RangeConfig::default(),
            sources: SourcesConfig::default(),
            source_policies,
            logging: LoggingConfig::default(),
            history: HistoryConfig::default(),
            media_classification: MediaClassificationSettings::default(),
            media_classification_local: None,
        }
    }
}

pub fn config_path() -> Option<PathBuf> {
    app_layout().ok().map(|layout| layout.config_file)
}

pub fn config_path_for_root(root: &Path) -> PathBuf {
    crate::portable::default_configuration_directory(root).join("config.toml")
}

pub fn default_toml() -> Result<String, toml::ser::Error> {
    toml::to_string_pretty(&Config::default())
}

pub fn first_run_draft_path(root: &Path) -> PathBuf {
    let storage = if state_root().is_ok_and(|active| active == root) {
        crate::portable::installation_storage()
    } else {
        crate::storage::Storage::new(&root.join("v2_common"))
    };
    storage.expect("validated Setup storage root").path("windows_config").join(".splined-setup.tmp")
}

/// Load the disposable first-run draft under the Windows storage directory. The
/// file is deliberately not a TOML authority and is removed after Setup has
/// written and verified config.toml and ui.toml.
pub fn first_run_config_at_root(root: &Path) -> Result<Config, String> {
    let path = first_run_draft_path(root);
    std::fs::create_dir_all(path.parent().ok_or("Setup draft directory is unavailable.")?)
        .map_err(|error| format!("Unable to create the Setup draft directory: {error}"))?;
    let embedded = include_str!("../config.example.toml");
    let text = if path.is_file() {
        std::fs::read_to_string(&path).unwrap_or_else(|_| embedded.to_string())
    } else {
        embedded.to_string()
    };
    if load_config_text_at_root(&text, root).is_err() {
        std::fs::write(&path, embedded).map_err(|error| {
            format!(
                "Unable to reset the disposable Setup draft {}: {error}",
                path.display()
            )
        })?;
        return load_config_text_at_root(embedded, root);
    }
    if !path.is_file() {
        std::fs::write(&path, &text).map_err(|error| {
            format!(
                "Unable to create the disposable Setup draft {}: {error}",
                path.display()
            )
        })?;
    }
    load_config_text_at_root(&text, root)
}

pub fn save_first_run_draft_at_root(config: &Config, root: &Path) -> Result<(), String> {
    let path = first_run_draft_path(root);
    let text = toml::to_string_pretty(config)
        .map_err(|error| format!("Unable to serialize the disposable Setup draft: {error}"))?;
    std::fs::write(&path, text).map_err(|error| {
        format!(
            "Unable to update the disposable Setup draft {}: {error}",
            path.display()
        )
    })
}

#[cfg(test)]
pub fn remove_first_run_draft_at_root(root: &Path) -> Result<(), String> {
    remove_first_run_draft(&first_run_draft_path(root))
}

pub fn remove_first_run_draft(path: &Path) -> Result<(), String> {
    if path.is_file() {
        std::fs::remove_file(&path).map_err(|error| {
            format!(
                "Setup was saved, but its disposable draft could not be removed {}: {error}",
                path.display()
            )
        })?;
    }
    Ok(())
}

pub fn parse_config(text: &str) -> Result<Config, String> {
    let raw = toml::from_str::<toml::Value>(text)
        .map_err(|error| format!("Unable to parse SPLINED configuration: {error}"))?;
    let legacy_catalog_provided = raw.get("scan").and_then(|scan| scan.get("cache_dir")).is_some();
    let amazon_strict_explicit = raw.get("source_policies").cloned()
        .and_then(|policies| policies.as_table().cloned())
        .and_then(|policies| {
            policies
                .iter()
                .find(|(source, _)| source.eq_ignore_ascii_case("amazon"))
                .map(|(_, policy)| policy.clone())
        })
        .and_then(|policy| policy.as_table().cloned())
        .is_some_and(|policy| policy.contains_key("strict_override"));
    let mut config: Config = raw.try_into()
        .map_err(|error| format!("Unable to parse SPLINED configuration: {error}"))?;
    if !legacy_catalog_provided && config.scan.temporary_cache_dir.is_empty() {
        config.scan.temporary_cache_dir = DEFAULT_CACHE_DIR.to_string();
    }
    config.media_classification = config.media_classification.normalized();
    config.media_classification_local = config
        .media_classification_local
        .map(|saved| saved.normalized());

    if config.config_version != CURRENT_CONFIG_VERSION {
        return Err(format!(
            "Unsupported SPLINED configuration version {}; expected version {}.",
            config.config_version, CURRENT_CONFIG_VERSION
        ));
    }

    let range = crate::range::Range {
        min: config.range.min,
        ideal: config.range.ideal,
        max: config.range.max,
        ladder: config.range.ladder,
    };

    range
        .validate()
        .map_err(|error| format!("Invalid SPLINED range configuration: {error:?}"))?;

    if config.output.file_formats.is_empty() {
        return Err("SPLINED output file_formats cannot be empty.".to_string());
    }

    for format in &config.output.file_formats {
        match format.as_str() {
            "jpeg" | "png" | "webp" => {}
            _ => {
                return Err(format!(
                    "Unsupported SPLINED static output format: {format}"
                ));
            }
        }
    }

    if config.output.file_name.trim().is_empty() {
        return Err("SPLINED output file_name cannot be empty.".to_string());
    }

    if config.output.square_mode != "off" && config.output.square_mode != "crop" {
        return Err("SPLINED output square_mode must be 'off' or 'crop'.".to_string());
    }

    if !(300..=4000).contains(&config.output.embedded_thumbnail_size) {
        return Err(
            "Embedded Thumbnail Preference must be between 300 and 4000 pixels.".to_string(),
        );
    }

    if !(100..=800).contains(&config.output.upscale_max_percent) {
        return Err("SPLINED output upscale_max_percent must be between 100 and 800.".to_string());
    }
    for (name, value) in [
        (
            "upscale_sharpen_percent",
            config.output.upscale_sharpen_percent,
        ),
        (
            "upscale_softness_percent",
            config.output.upscale_softness_percent,
        ),
    ] {
        if !(0..=20).contains(&value) {
            return Err(format!("SPLINED output {name} must be between 0 and 20."));
        }
    }
    for (name, value) in [
        (
            "upscale_picture_percent",
            config.output.upscale_picture_percent,
        ),
        (
            "upscale_contrast_percent",
            config.output.upscale_contrast_percent,
        ),
        (
            "upscale_exposure_percent",
            config.output.upscale_exposure_percent,
        ),
        (
            "upscale_brightness_percent",
            config.output.upscale_brightness_percent,
        ),
        ("upscale_gamma_percent", config.output.upscale_gamma_percent),
    ] {
        if !(-20..=20).contains(&value) {
            return Err(format!("SPLINED output {name} must be between -20 and 20."));
        }
    }
    if !(-100..=100).contains(&config.output.upscale_color_temperature) {
        return Err(
            "SPLINED output upscale_color_temperature must be between -100 and 100.".to_string(),
        );
    }
    if !(-180..=180).contains(&config.output.upscale_hue_degrees) {
        return Err("SPLINED output upscale_hue_degrees must be between -180 and 180.".to_string());
    }
    if !(0..=100).contains(&config.output.upscale_darkness_percent) {
        return Err(
            "SPLINED output upscale_darkness_percent must be between 0 and 100.".to_string(),
        );
    }
    if !(-100..=100).contains(&config.output.upscale_tint_percent) {
        return Err(
            "SPLINED output upscale_tint_percent must be between -100 and 100.".to_string(),
        );
    }
    let tint = config.output.upscale_tint_color.trim();
    if tint.len() != 7
        || !tint.starts_with('#')
        || !tint[1..].bytes().all(|byte| byte.is_ascii_hexdigit())
    {
        return Err("SPLINED output upscale_tint_color must be a #RRGGBB color.".to_string());
    }

    if config.scan.scan_mode_timeout.0 < 0.0 || !config.scan.scan_mode_timeout.0.is_finite() {
        return Err("SPLINED scan_mode_timeout must be finite and non-negative.".to_string());
    }

    config.scan.index_batch_size = config.scan.index_batch_size.clamp(1, 64);
    if !(1..=32).contains(&config.scan.index_metadata_readers) {
        return Err("SPLINED index_metadata_readers must be between 1 and 32.".to_string());
    }
    if config.scan.index_large_album_track_threshold > 10000 {
        return Err(
            "SPLINED index_large_album_track_threshold must be between 0 and 10000.".to_string(),
        );
    }
    // Saved profiles remain editable even when their syntax predates the
    // portable catalog grammar. The catalog controls use and remediation.
    config.scan.artist_separator_profile = config.scan.artist_separator_profile.trim().to_string();
    if config.scan.artist_separator_profile.is_empty() {
        config.scan.artist_separator_profile =
            if config.scan.artist_separator_regex == DEFAULT_ARTIST_SEPARATOR_REGEX {
                DEFAULT_ARTIST_SEPARATOR_PROFILE.to_string()
            } else {
                "Custom Regex".to_string()
            };
    }

    config.configuration_path = normalize_optional_directory(&config.configuration_path);
    if !config.configuration_path.is_empty() && !path_is_absolute_or_unc(&config.configuration_path)
    {
        return Err("SPLINED configuration_path must be an absolute directory.".to_string());
    }
    config.library.music_library = normalize_optional_directory(&config.library.music_library);
    config.library.various_artist_path =
        normalize_optional_directory(&config.library.various_artist_path);
    config.library.soundtracks_path =
        normalize_optional_directory(&config.library.soundtracks_path);
    config.library.curated_compilations_path =
        normalize_optional_directory(&config.library.curated_compilations_path);
    config.scan.scan_library_dir = normalize_optional_directory(&config.scan.scan_library_dir);
    config.scan.cache_dir = normalize_required_directory(&config.scan.cache_dir, "scan.cache_dir")?;
    config.scan.shared_artist_art_dir = if config.scan.shared_artist_art_dir.trim().is_empty() {
        PathBuf::from(&config.scan.cache_dir)
            .join("artist-art")
            .to_string_lossy()
            .into_owned()
    } else {
        normalize_required_directory(
            &config.scan.shared_artist_art_dir,
            "scan.shared_artist_art_dir",
        )?
    };
    config.scan.temporary_cache_dir = if config.scan.temporary_cache_dir.trim().is_empty() {
        config.scan.cache_dir.clone()
    } else {
        normalize_required_directory(&config.scan.temporary_cache_dir, "scan.temporary_cache_dir")?
    };
    config.scan.log_dir = normalize_required_directory(&config.scan.log_dir, "scan.log_dir")?;
    config.credentials.credential_dir = normalize_required_directory(
        &config.credentials.credential_dir,
        "credentials.credential_dir",
    )?;
    config.library.ignored_subs = normalize_ignored_subs(&config.library.ignored_subs);
    config.aisplined.endpoint = config.aisplined.endpoint.trim().to_string();
    if config.aisplined.minimum_short_side == 0 {
        return Err("SPLINED aisplined.minimum_short_side must be greater than zero.".to_string());
    }

    config.sources.cover_sources = normalize_source_list(
        &config.sources.cover_sources,
        "configured cover_sources",
        false,
    )?;
    config.sources.exclude_cover_sources = normalize_source_list(
        &config.sources.exclude_cover_sources,
        "configured exclude_cover_sources",
        true,
    )?;

    let mut normalized_policies = BTreeMap::new();
    for (raw_source, policy) in std::mem::take(&mut config.source_policies) {
        let source = raw_source.trim().to_ascii_lowercase();
        if !SUPPORTED_SOURCE_POLICIES.contains(&source.as_str()) {
            return Err(format!(
                "Unsupported SPLINED source policy provider: {raw_source}"
            ));
        }
        policy
            .validate()
            .map_err(|error| format!("Invalid source policy for {source}: {error}"))?;
        normalized_policies.insert(source, policy);
    }
    config.source_policies = normalized_policies;
    if !amazon_strict_explicit && let Some(policy) = config.source_policies.get_mut("amazon") {
        policy.strict_override = true;
    }

    if let Some(policy) = config.source_policies.get("musicbrainz") {
        config.musicbrainz.enabled = policy.enabled;
        config.musicbrainz.source_override = policy.source_override;
    }

    // Config v5 stores only the credential directory. Provider filenames are
    // fixed application contracts and are never written to config.toml.
    config.fanarttv.credential_file = PathBuf::from(&config.credentials.credential_dir)
        .join("fanarttv.json")
        .to_string_lossy()
        .into_owned();
    config.lastfm.credential_file = PathBuf::from(&config.credentials.credential_dir)
        .join("lastfm.json")
        .to_string_lossy()
        .into_owned();
    config.musicbrainz.token_file = PathBuf::from(&config.credentials.credential_dir)
        .join("musicbrainz.json")
        .to_string_lossy()
        .into_owned();

    Ok(config)
}

pub fn load_config() -> Result<Config, String> {
    let root = state_root()?;
    let path = app_layout()?.config_file;
    let storage = crate::portable::installation_storage()?;
    let mut config = load_config_at_path(&path, &root)?;
    if !config.storage_root.is_empty() && config.storage()?.root() != storage.root() {
        return Err("Config v5 storage root disagrees with installation discovery.".into());
    }
    config.use_storage(&storage)?;
    Ok(config)
}

/// Discover and load the sole Config v5 authority beneath an explicit state
/// root. This function is intentionally read-only and never substitutes a
/// default document when the file is absent or invalid.
pub fn load_config_at_root(root: &Path) -> Result<Config, String> {
    let path = config_path_for_root(root);
    load_config_at_path(&path, root)
}

/// Load Config v5 from an explicit file while resolving its portable runtime
/// paths against the application's stable state root.
pub fn load_config_at_path(path: &Path, runtime_root: &Path) -> Result<Config, String> {
    if !path.is_file() {
        return Err(format!(
            "Config v5 was not found. Open a .spl backup to import its settings, or complete SPLINED Setup.\nPortable Config v5 location: {}",
            display_path(&path)
        ));
    }
    let text = std::fs::read_to_string(&path).map_err(|error| {
        format!(
            "Unable to read SPLINED configuration {}: {error}",
            path.display()
        )
    })?;

    let coordination_explicit = toml::from_str::<toml::Value>(&text).ok().and_then(|value| {
        value
            .get("scan")
            .and_then(|scan| scan.get("postgres_coordination"))
            .and_then(toml::Value::as_bool)
    });
    let mut config = parse_config(&text).map_err(|error| {
        format!(
            "Config v5 could not be loaded from {}:\n{error}",
            path.display()
        )
    })?;
    config.configuration_path = path
        .parent()
        .map(display_path)
        .unwrap_or_else(|| display_path(runtime_root));
    resolve_runtime_paths(&mut config, runtime_root);
    if !config.storage_root.is_empty() {
        let storage = config.storage()?;
        if path != storage.checked_path("windows_config")?.join("config.toml") {
            return Err(
                "Windows Config v5 must be under the approved Windows config directory.".into(),
            );
        }
        config.use_storage(&storage)?;
    }
    if coordination_explicit.is_none()
        && config.scan.sqlite_shared
        && Path::new(&config.credentials.credential_dir)
            .join("album-coordination.json")
            .is_file()
    {
        config.scan.postgres_coordination = true;
    }

    Ok(config)
}

pub fn resolve_sources(
    config: &SourcesConfig,
    source_policies: &BTreeMap<String, SourcePolicyConfig>,
    cover_sources_override: Option<&[String]>,
    only_cover_sources: Option<&[String]>,
    exclude_cover_sources: &[String],
) -> Result<Vec<String>, String> {
    let configured =
        normalize_source_list(&config.cover_sources, "configured cover_sources", false)?;
    let configured_exclusions = normalize_source_list(
        &config.exclude_cover_sources,
        "configured exclude_cover_sources",
        true,
    )?;
    let cli_exclusions =
        normalize_source_list(exclude_cover_sources, "--exclude-cover-sources", true)?;

    let base = if let Some(only) = only_cover_sources {
        normalize_source_list(only, "--only-cover-sources", false)?
    } else if let Some(override_sources) = cover_sources_override {
        normalize_source_list(override_sources, "--cover-sources", false)?
    } else {
        configured
    };

    Ok(base
        .into_iter()
        .filter(|source| !configured_exclusions.contains(source))
        .filter(|source| !cli_exclusions.contains(source))
        .filter(|source| {
            source_policies
                .get(source.as_str())
                .is_none_or(|policy| policy.enabled)
        })
        .collect())
}

pub fn scan_mode(write_enabled: bool) -> Mode {
    if write_enabled {
        Mode::Write
    } else {
        Mode::Read
    }
}

pub fn samples_dir(cache_dir: &str) -> PathBuf {
    PathBuf::from(cache_dir).join("samples")
}

pub fn configured_samples_dir(config: &Config) -> PathBuf {
    let configured = config.samples.sample_dir.trim();
    if configured.is_empty() {
        samples_dir(&config.scan.temporary_cache_dir)
    } else {
        PathBuf::from(configured)
    }
}

pub fn configured_shared_artist_art_dir(config: &Config) -> PathBuf {
    let configured = config.scan.shared_artist_art_dir.trim();
    if configured.is_empty() {
        PathBuf::from(&config.scan.cache_dir).join("artist-art")
    } else {
        PathBuf::from(configured)
    }
}

fn resolve_runtime_paths(config: &mut Config, root: &Path) {
    config.library.music_library = resolve_runtime_directory(root, &config.library.music_library);
    config.library.various_artist_path =
        resolve_runtime_directory(root, &config.library.various_artist_path);
    config.library.soundtracks_path =
        resolve_runtime_directory(root, &config.library.soundtracks_path);
    config.library.curated_compilations_path =
        resolve_runtime_directory(root, &config.library.curated_compilations_path);
    config.scan.scan_library_dir = resolve_runtime_directory(root, &config.scan.scan_library_dir);
    config.scan.cache_dir = resolve_runtime_directory(root, &config.scan.cache_dir);
    config.scan.shared_artist_art_dir =
        resolve_runtime_directory(root, &config.scan.shared_artist_art_dir);
    config.scan.temporary_cache_dir =
        resolve_runtime_directory(root, &config.scan.temporary_cache_dir);
    config.scan.log_dir = resolve_runtime_directory(root, &config.scan.log_dir);
    config.credentials.credential_dir =
        resolve_runtime_directory(root, &config.credentials.credential_dir);
    if !config.samples.sample_dir.trim().is_empty() {
        config.samples.sample_dir = resolve_runtime_directory(root, &config.samples.sample_dir);
    }
    config.fanarttv.credential_file =
        resolve_runtime_directory(root, &config.fanarttv.credential_file);
    config.lastfm.credential_file = resolve_runtime_directory(root, &config.lastfm.credential_file);
    config.musicbrainz.token_file = resolve_runtime_directory(root, &config.musicbrainz.token_file);
}

fn resolve_runtime_directory(root: &Path, value: &str) -> String {
    let value = value.trim();
    if value.is_empty() || path_is_absolute_or_unc(value) {
        return value.to_string();
    }

    root.join(value).to_string_lossy().into_owned()
}

fn normalize_optional_directory(value: &str) -> String {
    value.trim().to_string()
}

fn normalize_required_directory(value: &str, label: &str) -> Result<String, String> {
    let value = value.trim();

    if value.is_empty() {
        return Err(format!("SPLINED {label} cannot be empty."));
    }

    Ok(value.to_string())
}

fn normalize_ignored_subs(values: &[String]) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut normalized = Vec::new();

    for raw in values {
        let value = raw.trim();
        if value.is_empty() {
            continue;
        }

        let key = value.to_ascii_lowercase();
        if seen.insert(key) {
            normalized.push(value.to_string());
        }
    }

    normalized
}

fn path_is_absolute_or_unc(value: &str) -> bool {
    let path = Path::new(value);
    if path.is_absolute() || value.starts_with(r"\\") {
        return true;
    }

    let bytes = value.as_bytes();
    bytes.len() >= 3
        && bytes[1] == b':'
        && (bytes[2] == b'\\' || bytes[2] == b'/')
        && bytes[0].is_ascii_alphabetic()
}

fn normalize_source_list(
    values: &[String],
    label: &str,
    allow_empty: bool,
) -> Result<Vec<String>, String> {
    let mut seen = HashSet::new();
    let mut normalized = Vec::new();

    for raw in values {
        let source = raw.trim().to_ascii_lowercase();

        if source.is_empty() {
            continue;
        }

        if !SUPPORTED_COVER_SOURCES.contains(&source.as_str()) {
            return Err(format!(
                "Unsupported SPLINED cover source in {label}: {raw}"
            ));
        }

        if seen.insert(source.clone()) {
            normalized.push(source);
        }
    }

    if normalized.is_empty() && !allow_empty {
        return Err(format!("SPLINED {label} cannot be empty."));
    }

    Ok(normalized)
}

/// Load a user-selected configuration without changing the process-wide state
/// root. Relative runtime paths retain the same writable-state semantics used
/// by the application.
pub fn load_config_from(path: &Path) -> Result<Config, String> {
    let text = std::fs::read_to_string(path).map_err(|error| {
        format!(
            "Unable to read SPLINED configuration {}: {error}",
            path.display()
        )
    })?;
    let mut config = parse_config(&text)?;
    let root = state_root()?;
    resolve_runtime_paths(&mut config, &root);
    Ok(config)
}

/// Load an in-memory configuration without creating a runtime file.
/// Relative paths retain the same state-root semantics as file-backed
/// configuration, and the source text must never be written to diagnostics.
pub fn load_config_text(text: &str) -> Result<Config, String> {
    let root = state_root()?;
    load_config_text_at_root(text, &root)
}

/// Load and resolve Config v5 against an explicit portable root. This keeps
/// restore validation deterministic when the same backup is applied in two
/// different portable directories.
pub fn load_config_text_at_root(text: &str, root: &Path) -> Result<Config, String> {
    if text.trim().is_empty() {
        return Err("SPLINED received empty Windows Config v5 settings.".to_string());
    }
    let mut config = parse_config(text)?;
    resolve_runtime_paths(&mut config, root);
    if !config.storage_root.is_empty() {
        config.use_storage(&config.storage()?)?;
    }
    Ok(config)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn saved_artist_separator_profiles_round_trip_for_remediation() {
        for profile in [" & ", r"\p{White_Space}+"] {
            let mut config = Config::default();
            config.scan.artist_separator_regex = profile.to_owned();
            config.scan.artist_separator_profile = "Local credit profile".to_owned();
            let saved = toml::to_string_pretty(&config).unwrap();
            let parsed = parse_config(&saved).unwrap();
            assert_eq!(parsed.scan.artist_separator_regex, profile);
            assert_eq!(parsed.scan.artist_separator_profile, "Local credit profile");
        }
    }

    #[test]
    fn default_config_is_neutral_portable_and_v5() {
        let config = Config::default();

        assert_eq!(config.config_version, 5);
        assert!(config.configuration_path.is_empty());
        assert_eq!(config.mode, Mode::Read);
        assert_eq!(config.verbosity, Verbosity::Info);
        assert!(config.scan.scan_mode);
        assert!(!config.scan.library_scan);
        assert!(!config.scan.postgres_coordination);
        assert!(!config.scan.windows_client_lock);
        assert_eq!(config.scan.cache_dir, "_db");
        assert_eq!(config.scan.temporary_cache_dir, "_cache");
        assert!(config.scan.scan_library_dir.is_empty());
        assert!(config.library.music_library.is_empty());
        assert!(config.library.ignored_subs.is_empty());
        assert!(!config.samples.sample_write);
        assert!(config.samples.sample_dir.is_empty());
        assert_eq!(config.credentials.credential_dir, "credentials");
        assert!(!config.aisplined.enabled);
        assert!(config.aisplined.endpoint.is_empty());
        assert_eq!(config.aisplined.minimum_short_side, 600);
        assert!(!config.aisplined.allow_below_minimum_override);
        assert_eq!(
            config.output.file_formats,
            vec!["jpeg".to_string(), "png".to_string(), "webp".to_string()]
        );
        assert!(config.output.preserve_file);
        assert_eq!(config.output.embedded_thumbnail_size, 1200);
        assert!(config.output.upscale_below_ideal);
        assert!(config.output.upscale_adaptive_defaults);
        assert_eq!(config.output.upscale_picture_percent, 2);
        assert_eq!(config.output.upscale_sharpen_percent, 4);
        assert_eq!(config.output.upscale_softness_percent, 0);
        assert_eq!(config.output.upscale_contrast_percent, 10);
        assert_eq!(config.output.upscale_exposure_percent, -5);
        assert_eq!(config.output.upscale_brightness_percent, -1);
        assert_eq!(config.output.upscale_gamma_percent, -6);
        assert_eq!(config.output.upscale_color_temperature, 0);
        assert!(config.sources.exclude_cover_sources.is_empty());
        assert_eq!(config.source_policies.len(), 1);
        assert!(config.source_policies["amazon"].enabled);
        assert!(config.source_policies["amazon"].includes_artist_art("amazon"));
        assert_eq!(
            config.sources.cover_sources.len(),
            SUPPORTED_COVER_SOURCES.len()
        );
    }

    #[test]
    fn first_run_uses_and_retires_a_disposable_local_draft() {
        let root = tempfile::TempDir::new().unwrap();
        let draft = first_run_draft_path(root.path());

        let mut config = first_run_config_at_root(root.path()).unwrap();
        assert!(draft.is_file());
        assert!(!root.path().join("config.toml").exists());
        assert!(!root.path().join("ui.toml").exists());

        config.configuration_path = root.path().to_string_lossy().into_owned();
        save_first_run_draft_at_root(&config, root.path()).unwrap();
        let saved = std::fs::read_to_string(&draft).unwrap();
        assert!(saved.contains("configuration_path"));

        remove_first_run_draft_at_root(root.path()).unwrap();
        assert!(!draft.exists());
    }

    #[test]
    fn first_run_config_is_loaded_from_the_shipped_windows_example() {
        let temp = tempfile::TempDir::new().unwrap();
        let config = first_run_config_at_root(temp.path()).unwrap();

        assert_eq!(config.config_version, CURRENT_CONFIG_VERSION);
        assert!(config.library.music_library.is_empty());
        assert_eq!(
            config.scan.cache_dir,
            temp.path().join("_db").to_string_lossy()
        );
        assert_eq!(
            config.scan.temporary_cache_dir,
            temp.path().join("_cache").to_string_lossy()
        );
        assert!(config.source_policies["amazon"].enabled);
        assert!(config.source_policies["amazon"].includes_artist_art("amazon"));
        assert!(!temp.path().join("config.toml").exists());
        assert!(!temp.path().join("ui.toml").exists());
    }

    #[test]
    fn embedded_thumbnail_preference_has_bounded_persisted_size() {
        let mut config = Config::default();
        config.output.embedded_thumbnail_size = 1600;
        let text = toml::to_string(&config).unwrap();
        let parsed: Config = toml::from_str(&text).unwrap();
        assert_eq!(parsed.output.embedded_thumbnail_size, 1600);
        config.output.embedded_thumbnail_size = 299;
        assert!(parse_config(&toml::to_string(&config).unwrap()).is_err());
    }

    #[test]
    fn older_shared_config_defaults_optional_coordination_controls_off() {
        let mut config = Config::default();
        config.scan.sqlite_shared = true;
        let mut value = toml::Value::try_from(&config).unwrap();
        value["scan"]
            .as_table_mut()
            .unwrap()
            .remove("windows_client_lock");
        value["scan"]
            .as_table_mut()
            .unwrap()
            .remove("postgres_coordination");
        let parsed: Config = toml::from_str(&toml::to_string(&value).unwrap()).unwrap();
        assert!(parsed.scan.sqlite_shared);
        assert!(!parsed.scan.postgres_coordination);
        assert!(!parsed.scan.windows_client_lock);
    }

    #[test]
    fn older_shared_config_preserves_existing_album_coordination_opt_in() {
        let temp = tempfile::TempDir::new().unwrap();
        let mut config = Config::default();
        config.scan.sqlite_shared = true;
        let mut value = toml::Value::try_from(&config).unwrap();
        value["scan"]
            .as_table_mut()
            .unwrap()
            .remove("postgres_coordination");
        let credentials = temp.path().join("credentials");
        std::fs::create_dir_all(&credentials).unwrap();
        std::fs::write(credentials.join("album-coordination.json"), "{}\n").unwrap();
        let path = temp.path().join("config.toml");
        std::fs::write(&path, toml::to_string(&value).unwrap()).unwrap();

        let loaded = load_config_at_path(&path, temp.path()).unwrap();

        assert!(loaded.scan.postgres_coordination);
    }

    #[test]
    fn default_toml_uses_only_relative_application_owned_paths() {
        let text = default_toml().expect("default config should serialize");
        let parsed: Config = toml::from_str(&text).expect("default config should parse");

        assert!(!text.contains("[read]"));
        assert!(!text.contains("[fanarttv]"));
        assert!(!text.contains("[lastfm]"));
        assert!(!text.contains("[musicbrainz]"));
        assert!(!text.contains("credential_file"));
        assert!(!text.contains("token_file"));
        assert!(text.contains("[aisplined]"));
        assert_eq!(parsed.scan.cache_dir, "_db");
        assert_eq!(parsed.scan.temporary_cache_dir, "_cache");
        assert_eq!(parsed.credentials.credential_dir, "credentials");
        assert!(!parsed.aisplined.enabled);
        assert!(parsed.aisplined.endpoint.is_empty());
        assert_eq!(parsed.aisplined.minimum_short_side, 600);
        assert!(!parsed.aisplined.allow_below_minimum_override);
        assert!(parsed.scan.scan_library_dir.is_empty());
        assert!(parsed.library.music_library.is_empty());
        assert!(parsed.library.ignored_subs.is_empty());
        assert!(parsed.sources.exclude_cover_sources.is_empty());
    }

    #[test]
    fn empty_library_and_scan_directories_are_allowed_until_scan_execution() {
        let text = default_toml().expect("default config should serialize");
        let parsed = parse_config(&text).expect("neutral default config should parse");

        assert!(parsed.library.music_library.is_empty());
        assert!(parsed.scan.scan_library_dir.is_empty());
    }

    #[test]
    fn provider_credential_files_are_fixed_under_configured_directory() {
        let mut config = Config::default();
        config.credentials.credential_dir = "portable-credentials".to_string();
        let mut text = toml::to_string_pretty(&config).unwrap();
        text.push_str(
            "\n[fanarttv]\ncredential_file = \"outside-fanart.json\"\n\
             [lastfm]\ncredential_file = \"outside-lastfm.json\"\n\
             [musicbrainz]\ntoken_file = \"outside-musicbrainz.json\"\n",
        );
        let parsed = parse_config(&text).unwrap();

        assert_eq!(
            parsed.fanarttv.credential_file,
            PathBuf::from("portable-credentials")
                .join("fanarttv.json")
                .to_string_lossy()
        );
        assert_eq!(
            parsed.lastfm.credential_file,
            PathBuf::from("portable-credentials")
                .join("lastfm.json")
                .to_string_lossy()
        );
        assert_eq!(
            parsed.musicbrainz.token_file,
            PathBuf::from("portable-credentials")
                .join("musicbrainz.json")
                .to_string_lossy()
        );
    }

    #[test]
    fn source_policy_round_trips_without_changing_legacy_defaults() {
        let mut config = Config::default();
        config.source_policies.insert(
            "Discogs".to_string(),
            SourcePolicyConfig {
                enabled: true,
                include_in_artist_art_search: Some(true),
                strict_override: false,
                source_override: true,
                minimum_range_type: crate::source_policy::MinimumRangeType::LowerRange,
                allow_below_minimum_fallback: true,
                minimum_short_side: Some(1500),
                maximum_short_side: Some(4200),
                minimum_width: Some(1400),
                minimum_height: Some(1300),
                primary_image_only: false,
            },
        );

        let text = toml::to_string_pretty(&config).expect("source policy should serialize");
        let parsed = parse_config(&text).expect("source policy should parse");
        let policy = parsed
            .source_policies
            .get("discogs")
            .expect("provider key should be normalized");

        assert!(policy.source_override);
        assert_eq!(policy.minimum_short_side, Some(1500));
        assert_eq!(policy.maximum_short_side, Some(4200));
        assert_eq!(policy.minimum_width, Some(1400));
        assert_eq!(policy.minimum_height, Some(1300));
        assert!(policy.allow_below_minimum_fallback);
        assert!(!policy.primary_image_only);
        assert_eq!(policy.include_in_artist_art_search, Some(true));
    }

    #[test]
    fn missing_amazon_strict_key_migrates_to_safe_default() {
        let text = default_toml()
            .expect("default config should serialize")
            .replace("strict_override = true\n", "");
        let parsed = parse_config(&text).expect("legacy Config v5 should parse");
        assert!(parsed.source_policies["amazon"].strict_override);

        let explicit = default_toml()
            .expect("default config should serialize")
            .replace("strict_override = true", "strict_override = false");
        let parsed = parse_config(&explicit).expect("explicit strict setting should parse");
        assert!(!parsed.source_policies["amazon"].strict_override);
    }

    #[test]
    fn musicbrainz_source_policy_controls_metadata_and_artwork_runtime() {
        let mut config = Config::default();
        config.source_policies.insert(
            "musicbrainz".to_string(),
            SourcePolicyConfig {
                enabled: false,
                source_override: true,
                ..SourcePolicyConfig::default()
            },
        );
        let text = toml::to_string_pretty(&config).unwrap();
        let parsed = parse_config(&text).unwrap();
        assert!(!parsed.musicbrainz.enabled);
        assert!(parsed.musicbrainz.source_override);
        assert!(
            parsed
                .sources
                .cover_sources
                .iter()
                .any(|source| source == "musicbrainz")
        );
    }

    #[test]
    fn samples_directory_is_derived_from_temporary_cache_directory() {
        assert_eq!(
            samples_dir("portable-cache"),
            PathBuf::from("portable-cache").join("samples")
        );
    }

    #[test]
    fn relative_runtime_paths_resolve_from_portable_root() {
        let root = Path::new("portable-root");
        let mut config = parse_config(&default_toml().unwrap()).unwrap();

        resolve_runtime_paths(&mut config, root);

        assert_eq!(config.scan.cache_dir, root.join("_db").to_string_lossy());
        assert_eq!(
            config.scan.temporary_cache_dir,
            root.join("_cache").to_string_lossy()
        );
        assert_eq!(
            config.credentials.credential_dir,
            root.join("credentials").to_string_lossy()
        );
        assert_eq!(
            config.lastfm.credential_file,
            root.join("credentials")
                .join("lastfm.json")
                .to_string_lossy()
        );
        assert!(config.library.music_library.is_empty());
        assert!(config.scan.scan_library_dir.is_empty());
    }

    #[test]
    fn portable_config_moves_with_relative_state_and_preserves_absolute_authority() {
        let text = default_toml().unwrap();
        let first = load_config_text_at_root(&text, Path::new(r"C:\Portable\One")).unwrap();
        let second = load_config_text_at_root(&text, Path::new(r"D:\Portable\Two")).unwrap();
        assert_eq!(first.scan.cache_dir, r"C:\Portable\One\_db");
        assert_eq!(second.scan.cache_dir, r"D:\Portable\Two\_db");

        let mut explicit = parse_config(&text).unwrap();
        explicit.library.music_library = r"\\server\music".into();
        explicit.scan.cache_dir = r"E:\State\Database".into();
        explicit.credentials.credential_dir = r"\\server\private\credentials".into();
        let explicit_text = toml::to_string_pretty(&explicit).unwrap();
        let first =
            load_config_text_at_root(&explicit_text, Path::new(r"C:\Portable\One")).unwrap();
        let second =
            load_config_text_at_root(&explicit_text, Path::new(r"D:\Portable\Two")).unwrap();
        assert_eq!(first.library.music_library, r"\\server\music");
        assert_eq!(second.library.music_library, r"\\server\music");
        assert_eq!(first.scan.cache_dir, r"E:\State\Database");
        assert_eq!(second.scan.cache_dir, r"E:\State\Database");
        assert_eq!(
            first.credentials.credential_dir,
            r"\\server\private\credentials"
        );
        assert_eq!(
            first.credentials.credential_dir,
            second.credentials.credential_dir
        );
    }

    #[test]
    fn single_executable_preserves_sqlite_and_all_runtime_path_authority() {
        use crate::media_database::database_path;
        use crate::portable::{AppLayout, portable_root_from_executable};

        let portable_root = PathBuf::from(r"C:\Portable\SPLINED");
        let executable = portable_root.join("splined.exe");
        let resolved_root = portable_root_from_executable(&executable).unwrap();
        assert_eq!(resolved_root, portable_root);

        let before_layout = AppLayout::from_root(resolved_root.clone());
        let after_layout = AppLayout::from_root(resolved_root.clone());
        assert_eq!(before_layout, after_layout);
        assert_eq!(after_layout.config_file, portable_root.join("config.toml"));
        let source = parse_config(&default_toml().unwrap()).unwrap();
        let mut before = source.clone();
        let mut after = source;
        resolve_runtime_paths(&mut before, &resolved_root);
        resolve_runtime_paths(&mut after, &resolved_root);
        assert_eq!(before, after);
        let expected_database = portable_root.join("_db").join("splined.db");
        assert_eq!(database_path(&before.scan.cache_dir), expected_database);
        assert_eq!(database_path(&after.scan.cache_dir), expected_database);

        let mut explicit = parse_config(&default_toml().unwrap()).unwrap();
        explicit.scan.cache_dir = r"\\server\share\SPLINED database".to_string();
        explicit.scan.temporary_cache_dir = r"D:\SPLINED run cache".to_string();
        explicit.scan.log_dir = r"\\server\share\SPLINED logs".to_string();
        explicit.credentials.credential_dir = r"D:\SPLINED credentials".to_string();
        explicit.library.music_library = r"\\server\music".to_string();
        explicit.scan.scan_library_dir = r"\\server\music".to_string();
        let expected = explicit.clone();
        resolve_runtime_paths(&mut explicit, &resolved_root);
        assert_eq!(explicit.scan.cache_dir, expected.scan.cache_dir);
        assert_eq!(
            database_path(&explicit.scan.cache_dir),
            PathBuf::from(r"\\server\share\SPLINED database\splined.db")
        );
        assert_eq!(
            explicit.scan.temporary_cache_dir,
            expected.scan.temporary_cache_dir
        );
        assert_eq!(explicit.scan.log_dir, expected.scan.log_dir);
        assert_eq!(
            explicit.credentials.credential_dir,
            expected.credentials.credential_dir
        );
        assert_eq!(
            explicit.library.music_library,
            expected.library.music_library
        );
        assert_eq!(
            explicit.scan.scan_library_dir,
            expected.scan.scan_library_dir
        );
    }

    #[test]
    fn in_memory_windows_config_loads_without_a_runtime_file() {
        let text = default_toml().unwrap();
        let config = load_config_text(&text).expect("in-memory config should load");
        assert_eq!(config.config_version, Config::default().config_version);
        assert!(load_config_text("  \r\n ").is_err());
    }

    #[test]
    fn v2_config_resolves_approved_paths_without_serialized_legacy_settings() {
        let root = tempfile::tempdir().unwrap();
        let storage = crate::storage::Storage::new(root.path()).unwrap();
        let directory = storage.path("windows_config");
        std::fs::create_dir_all(&directory).unwrap();
        let path = directory.join("config.toml");
        let mut table = include_str!("../config.example.toml").parse::<toml::Table>().unwrap();
        table.insert("storage_root".into(), toml::Value::String(root.path().display().to_string()));
        table.get_mut("scan").and_then(toml::Value::as_table_mut).unwrap()
            .insert("sqlite_shared".into(), toml::Value::Boolean(true));
        std::fs::write(&path, toml::to_string(&table).unwrap()).unwrap();
        let config = load_config_at_path(&path, root.path()).unwrap();
        assert_eq!(Path::new(&config.scan.cache_dir), storage.path("sqlite"));
        assert_eq!(Path::new(&config.credentials.credential_dir), storage.path("windows_credentials"));
        assert_eq!(Path::new(&config.scan.temporary_cache_dir), storage.path("temporary"));
        assert!(config.scan.sqlite_shared);
        assert!(!storage.path("sqlite").exists());
    }

    #[test]
    fn older_config_v5_uses_database_directory_for_missing_temporary_cache() {
        let text = default_toml()
            .unwrap()
            .lines()
            .filter(|line| !line.trim_start().starts_with("temporary_cache_dir ="))
            .collect::<Vec<_>>()
            .join("\n")
            .replace("cache_dir = \"_db\"", "cache_dir = \"custom-database\"");
        let parsed = parse_config(&text).expect("legacy Config v5 should remain compatible");
        assert_eq!(parsed.scan.cache_dir, "custom-database");
        assert_eq!(parsed.scan.temporary_cache_dir, "custom-database");
    }
}
