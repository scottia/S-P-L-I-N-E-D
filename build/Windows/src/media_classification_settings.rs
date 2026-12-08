//! Owner-approved, Config-v5 media presentation settings.
//!
//! Evidence keys remain owned by Media State, COMP, Lifecycle, and the database.
//! This module only selects and styles an already-applicable presentation rule.

use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::sync::OnceLock;

pub const SETTINGS_VERSION: u32 = 1;
pub const SPL_HEADER: &str = "SPLINED-SETTINGS/1";
pub const NEUTRAL_DARK: &str = "#454B52";
pub const NEUTRAL_LIGHT: &str = "#5F6670";

const ARTIST_RANKS: [&str; 4] = [
    "artist_default",
    "artist_missing_art",
    "artist_mismatched",
    "artist_complete",
];
const COMP_ALBUM_NAME: &str = "album_name_comp_pending";
const ALBUM_NAME_RANKS: [&str; 7] = [
    "album_name_default",
    COMP_ALBUM_NAME,
    "album_name_missing_art",
    "album_name_cover_present",
    "album_name_mismatched",
    "album_name_complete",
    "album_name_error",
];
const FRAME_RANKS: [&str; 7] = [
    "frame_default",
    "frame_in_process_thumbnail",
    "frame_comp_embedding",
    "frame_mismatched",
    "frame_cover_present",
    "frame_error",
    "frame_complete",
];
const COMP_RANKS: [&str; 5] = [
    "comp_default",
    "comp_cover_present",
    "comp_mismatched",
    "comp_complete",
    "comp_error",
];
const RANK_GROUPS: [&[&str]; 4] = [&ARTIST_RANKS, &ALBUM_NAME_RANKS, &FRAME_RANKS, &COMP_RANKS];
const OVERRIDES: [&str; 4] = [
    "album_name_override",
    "frame_override",
    "dot_override",
    "comp_override",
];

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct BannerSettings {
    pub name: String,
    pub background: String,
    pub frame: String,
    pub letters: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MediaClassificationSettings {
    #[serde(default = "default_settings_version")]
    pub version: u32,
    #[serde(default)]
    pub sharing_enabled: bool,
    #[serde(default = "default_true")]
    pub banner_sync_frame_letters: bool,
    #[serde(default)]
    pub banner_random_harmony: bool,
    #[serde(default)]
    pub disabled: BTreeMap<String, bool>,
    #[serde(default)]
    pub enabled: BTreeMap<String, bool>,
    #[serde(default)]
    pub ranks: BTreeMap<String, u8>,
    #[serde(default)]
    pub colors: BTreeMap<String, Vec<String>>,
    #[serde(default)]
    pub webp: BTreeMap<String, bool>,
    #[serde(default)]
    pub banners: BTreeMap<String, BannerSettings>,
}

fn default_settings_version() -> u32 {
    SETTINGS_VERSION
}
fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Deserialize)]
pub struct RuleDefinition {
    pub key: String,
    pub label: String,
    pub kind: String,
    #[serde(default)]
    pub sharing_only: bool,
    #[serde(default)]
    pub blinking: bool,
    #[serde(default)]
    pub webp_key: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct GroupDefinition {
    pub id: String,
    pub label: String,
    pub rankable: bool,
    pub disable_key: String,
    #[serde(default)]
    pub definition_label: String,
    #[serde(default)]
    pub disable_label: String,
    pub rows: Vec<RuleDefinition>,
}

#[derive(Deserialize)]
pub struct Contract {
    pub groups: Vec<GroupDefinition>,
    pub defaults: MediaClassificationSettings,
    pub status_key: StatusKey,
}

#[derive(Deserialize)]
pub struct StatusKey {
    pub color_names: BTreeMap<String, String>,
    pub groups: BTreeMap<String, Vec<(String, String)>>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SharedSnapshot {
    pub revision: i64,
    pub settings: MediaClassificationSettings,
    pub(crate) authority: [u8; 32],
}

/// Read, join, or update the presentation singleton through the existing coordination pool.
pub async fn shared_snapshot(
    pool: &sqlx::PgPool,
    edit: Option<(&MediaClassificationSettings, Option<i64>)>,
) -> Result<Option<SharedSnapshot>, String> {
    use sqlx::Row;

    let unavailable = |_| "Shared Media Classification is unavailable in PostgreSQL.".to_string();
    let mut transaction = pool.begin().await.map_err(unavailable)?;
    sqlx::query("SET LOCAL statement_timeout = '3s'")
        .execute(&mut *transaction)
        .await
        .map_err(unavailable)?;
    if let Some((settings, revision)) = edit {
        settings.validate_portable()?;
        let payload = serde_json::to_string(settings).map_err(|e| e.to_string())?;
        if let Some(revision) = revision {
            let update = sqlx::query(
                "UPDATE media_classification_settings SET settings = $1::jsonb, revision = revision + 1 \
                 WHERE singleton AND revision = $2",
            )
            .bind(&payload)
            .bind(revision)
            .execute(&mut *transaction)
            .await
            .map_err(unavailable)?;
            if update.rows_affected() != 1 {
                return Err(
                    "Shared Media Classification changed. Reopen Settings and try again.".into(),
                );
            }
        } else {
            sqlx::query(
                "INSERT INTO media_classification_settings (settings) VALUES ($1::jsonb) \
                 ON CONFLICT (singleton) DO NOTHING",
            )
            .bind(&payload)
            .execute(&mut *transaction)
            .await
            .map_err(unavailable)?;
        }
    }
    let row = sqlx::query(
        "SELECT settings::text AS settings, revision FROM media_classification_settings WHERE singleton",
    )
    .fetch_optional(&mut *transaction)
    .await
    .map_err(unavailable)?;
    let snapshot = if let Some(row) = row {
        let text: String = row.try_get("settings").map_err(unavailable)?;
        let settings: MediaClassificationSettings = serde_json::from_str(&text)
            .map_err(|_| "Invalid shared Media Classification record.".to_string())?;
        settings.validate_portable()?;
        if !settings.sharing_enabled {
            return Err("Invalid shared Media Classification record.".into());
        }
        Some(SharedSnapshot {
            revision: row.try_get("revision").map_err(unavailable)?,
            settings: settings.normalized(),
            authority: [0; 32],
        })
    } else {
        None
    };
    transaction.commit().await.map_err(unavailable)?;
    Ok(snapshot)
}

pub fn exchange_with_postgres(
    config: &crate::config::Config,
    edit: Option<(&MediaClassificationSettings, Option<&SharedSnapshot>)>,
    importing: bool,
) -> Result<SharedSnapshot, String> {
    use sha2::{Digest, Sha256};

    let url = crate::credential_store::load_album_coordination_database_url(config)?
        .ok_or("Set the PostgreSQL credentials in Connections before enabling Settings sharing.")?;
    let authority: [u8; 32] = Sha256::digest(url.as_bytes()).into();
    let edit = edit.map(|(settings, previous)| {
        (
            settings,
            previous
                .filter(|snapshot| snapshot.authority == authority)
                .map(|snapshot| snapshot.revision),
        )
    });
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|_| "Could not start the shared Settings connection.".to_string())?;
    runtime.block_on(async {
        tokio::time::timeout(std::time::Duration::from_secs(5), async {
            let pool = crate::override_coordination::connect_pool(&url)
                .await
                .map_err(|_| {
                    "Shared Media Classification is unavailable in PostgreSQL.".to_string()
                })?;
            let result = match edit {
                Some((settings, None)) if importing => {
                    let current = shared_snapshot(&pool, None).await?;
                    shared_snapshot(&pool, Some((settings, current.map(|value| value.revision))))
                        .await
                }
                Some(edit) => shared_snapshot(&pool, Some(edit)).await,
                None => match shared_snapshot(&pool, None).await? {
                    Some(snapshot) => Ok(Some(snapshot)),
                    None => {
                        shared_snapshot(&pool, Some((&config.media_classification, None))).await
                    }
                },
            };
            let mut snapshot =
                result?.ok_or("No valid shared Media Classification was returned.")?;
            snapshot.authority = authority;
            Ok(snapshot)
        })
        .await
        .map_err(|_| "The shared Media Classification connection timed out.".to_string())?
    })
}

pub fn contract() -> &'static Contract {
    static CONTRACT: OnceLock<Contract> = OnceLock::new();
    CONTRACT.get_or_init(|| {
        serde_json::from_str(include_str!(
            "../../../schema/media-classification-settings.json"
        ))
        .expect("embedded media classification settings contract must be valid")
    })
}

impl Default for MediaClassificationSettings {
    fn default() -> Self {
        contract().defaults.clone()
    }
}

impl MediaClassificationSettings {
    pub fn reset_color(&mut self, key: &str) -> bool {
        let baseline = &contract().defaults;
        if let Some(colors) = baseline.colors.get(key) {
            self.colors.insert(key.to_string(), colors.clone());
            return true;
        }
        if let Some((style, default)) = self.banners.get_mut(key).zip(baseline.banners.get(key)) {
            style.background.clone_from(&default.background);
            style.frame.clone_from(&default.frame);
            style.letters.clone_from(&default.letters);
            return true;
        }
        false
    }

    pub(crate) fn validate_portable(&self) -> Result<(), String> {
        let defaults = Self::default();
        if self.version != SETTINGS_VERSION {
            return Err(format!(
                "Portable Media Classification requires settings version {SETTINGS_VERSION}."
            ));
        }
        validate_known_keys("disabled", &self.disabled, &defaults.disabled)?;
        validate_known_keys("enabled", &self.enabled, &defaults.enabled)?;
        validate_known_keys("ranks", &self.ranks, &defaults.ranks)?;
        validate_known_keys("colors", &self.colors, &defaults.colors)?;
        validate_known_keys("WebP", &self.webp, &defaults.webp)?;
        validate_known_keys("banners", &self.banners, &defaults.banners)?;
        for (key, colors) in &self.colors {
            let expected = &defaults.colors[key];
            if !valid_color_components(key, colors, expected) {
                return Err(format!(
                    "Portable Media Classification has invalid color components for {key}"
                ));
            }
        }
        for (key, banner) in &self.banners {
            if banner.name.trim().is_empty()
                || banner.name.chars().count() > 12
                || [&banner.background, &banner.frame, &banner.letters]
                    .into_iter()
                    .any(|color| !valid_hex(color))
            {
                return Err(format!(
                    "Portable Media Classification has an invalid banner: {key}"
                ));
            }
        }
        Ok(())
    }

    pub fn normalized(&self) -> Self {
        let defaults = Self::default();
        let mut value = self.clone();
        value.version = SETTINGS_VERSION;
        overlay_missing(&mut value.disabled, &defaults.disabled);
        overlay_missing(&mut value.enabled, &defaults.enabled);
        overlay_missing(&mut value.webp, &defaults.webp);
        overlay_missing(&mut value.banners, &defaults.banners);

        for (key, fallback) in &defaults.colors {
            let colors = value
                .colors
                .entry(key.clone())
                .or_insert_with(|| fallback.clone());
            if !valid_color_components(key, colors, fallback) {
                *colors = fallback.clone();
            } else {
                colors.truncate(fallback.len());
                colors
                    .iter_mut()
                    .for_each(|color| *color = color.to_ascii_uppercase());
            }
        }
        for (key, banner) in &mut value.banners {
            let fallback = &defaults.banners[key];
            banner.name = banner.name.trim().to_uppercase().chars().take(12).collect();
            if banner.name.is_empty() {
                banner.name = fallback.name.clone();
            }
            for (color, default_color) in [
                (&mut banner.background, &fallback.background),
                (&mut banner.frame, &fallback.frame),
                (&mut banner.letters, &fallback.letters),
            ] {
                if !valid_hex(color) {
                    *color = default_color.clone();
                } else {
                    *color = color.to_ascii_uppercase();
                }
            }
        }
        for group in RANK_GROUPS {
            normalize_ranks(&mut value.ranks, group);
        }
        for key in OVERRIDES {
            value.ranks.remove(key);
        }
        for key in value
            .enabled
            .keys()
            .filter(|key| key.starts_with("dot_"))
            .cloned()
            .collect::<Vec<_>>()
        {
            value.ranks.remove(&key);
        }
        value
    }

    pub fn move_rank(&mut self, key: &str, target: u8) -> Result<(), String> {
        let group = RANK_GROUPS
            .iter()
            .find(|group| group.contains(&key))
            .ok_or_else(|| format!("{key} is not rankable"))?;
        let mut ordered = group.iter().copied().collect::<Vec<_>>();
        ordered.sort_by_key(|candidate| self.ranks.get(*candidate).copied().unwrap_or(u8::MAX));
        let current = ordered
            .iter()
            .position(|candidate| *candidate == key)
            .unwrap();
        let item = ordered.remove(current);
        let destination = usize::from(target.saturating_sub(1)).min(ordered.len());
        ordered.insert(destination, item);
        for (index, candidate) in ordered.into_iter().enumerate() {
            self.ranks.insert(candidate.to_string(), (index + 1) as u8);
        }
        Ok(())
    }

    pub fn ranked_choice<'a, I>(&self, keys: I, override_key: Option<&str>) -> Option<String>
    where
        I: IntoIterator<Item = &'a str>,
    {
        let applicable = keys.into_iter().collect::<BTreeSet<_>>();
        if self.sharing_enabled {
            if let Some(key) = override_key.filter(|key| applicable.contains(*key)) {
                if self.enabled.get(key).copied().unwrap_or(true) {
                    return Some(key.to_string());
                }
            }
        }
        applicable
            .into_iter()
            .filter(|key| !OVERRIDES.contains(key))
            .filter(|key| self.enabled.get(*key).copied().unwrap_or(true))
            .min_by_key(|key| self.ranks.get(*key).copied().unwrap_or(u8::MAX))
            .map(str::to_string)
    }

    pub fn display_colors(&self, key: &str, group: &str, light_theme: bool) -> Vec<String> {
        if self.disabled.get(group).copied().unwrap_or(false) {
            return vec![
                (if light_theme {
                    NEUTRAL_LIGHT
                } else {
                    NEUTRAL_DARK
                })
                .to_string(),
            ];
        }
        self.colors.get(key).cloned().unwrap_or_default()
    }
}

pub const PORTABLE_CONFIG_PATHS: &[&str] = &[
    "mode",
    "verbosity",
    "library.ignored_subs",
    "samples.sample_write",
    "scan.scan_mode",
    "scan.library_scan",
    "scan.scan_mode_timeout",
    "scan.index_batch_size",
    "scan.index_batch_adaptive",
    "scan.index_metadata_readers",
    "scan.index_large_album_track_threshold",
    "scan.artist_separator_regex",
    "scan.artist_separator_profile",
    "output",
    "range",
    "sources",
    "source_policies",
    "logging.retention_days",
    "logging.database_audit",
    "history",
    "aisplined.enabled",
    "aisplined.minimum_short_side",
    "aisplined.allow_below_minimum_override",
    "media_classification",
];

pub const PORTABLE_INTERFACE_PATHS: &[&str] = &[
    "appearance",
    "status_bar",
    "display_scale_percent",
    "workspace_mode",
    "library_view",
    "status_filter",
    "status_filters",
    "include_bypassed",
    "auto_scan_enabled",
    "auto_scan_scope",
    "show_tracks",
    "media_selector_expanded",
    "media_filter_expanded",
    "candidate_filter_expanded",
    "media_filter_locked",
    "candidate_filter_locked",
    "animate_webp_preview",
    "artwork_editing_expanded",
    "hover_enabled",
    "show_artwork",
    "upscale_preview_only",
    "disable_intro_message",
    "disable_confirmation_messages",
    "artist_filter",
    "album_filter",
    "musicbrainz_id_editor_expanded",
    "enhancement.primary_adjustments",
    "enhancement.adjustment_presets",
    "enhancement.wheel_hue_shift_degrees",
    "enhancement.wheel_brightness_percent",
    "source_preferences.selected_source_name",
    "source_preferences.candidate_included_sources",
    "source_preferences.candidate_included_types",
    "source_preferences.candidate_included_policies",
    "source_preferences.candidate_included_ranges",
    "source_preferences.candidate_excluded_sources",
    "source_preferences.candidate_excluded_types",
    "source_preferences.candidate_excluded_policies",
    "source_preferences.candidate_excluded_ranges",
];

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
#[serde(deny_unknown_fields)]
struct PortableStatusBar {
    intensity: Option<String>,
    position: Option<String>,
    size: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
#[serde(deny_unknown_fields)]
struct PortableEnhancement {
    primary_adjustments: Option<Vec<String>>,
    adjustment_presets: Option<Vec<crate::settings::AdjustmentPreset>>,
    wheel_hue_shift_degrees: Option<u16>,
    wheel_brightness_percent: Option<u8>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
#[serde(deny_unknown_fields)]
struct PortableSourcePreferences {
    selected_source_name: Option<String>,
    candidate_included_sources: Option<Vec<String>>,
    candidate_included_types: Option<Vec<String>>,
    candidate_included_policies: Option<Vec<String>>,
    candidate_included_ranges: Option<Vec<String>>,
    candidate_excluded_sources: Option<Vec<String>>,
    candidate_excluded_types: Option<Vec<String>>,
    candidate_excluded_policies: Option<Vec<String>>,
    candidate_excluded_ranges: Option<Vec<String>>,
}

#[derive(Debug, Clone, Serialize, Deserialize, Default)]
#[serde(default)]
#[serde(deny_unknown_fields)]
struct PortableInterface {
    appearance: Option<String>,
    status_bar: Option<PortableStatusBar>,
    display_scale_percent: Option<u16>,
    workspace_mode: Option<u8>,
    library_view: Option<String>,
    status_filter: Option<String>,
    status_filters: Option<Vec<String>>,
    include_bypassed: Option<bool>,
    auto_scan_enabled: Option<bool>,
    auto_scan_scope: Option<String>,
    show_tracks: Option<bool>,
    media_selector_expanded: Option<bool>,
    media_filter_expanded: Option<bool>,
    candidate_filter_expanded: Option<bool>,
    media_filter_locked: Option<bool>,
    candidate_filter_locked: Option<bool>,
    animate_webp_preview: Option<bool>,
    artwork_editing_expanded: Option<bool>,
    hover_enabled: Option<bool>,
    show_artwork: Option<bool>,
    upscale_preview_only: Option<bool>,
    disable_intro_message: Option<bool>,
    disable_confirmation_messages: Option<bool>,
    artist_filter: Option<String>,
    album_filter: Option<String>,
    musicbrainz_id_editor_expanded: Option<bool>,
    enhancement: Option<PortableEnhancement>,
    source_preferences: Option<PortableSourcePreferences>,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PortableSettings {
    config_version: u32,
    config: toml::Value,
    #[serde(default)]
    interface: toml::Table,
}

#[derive(Debug, Clone)]
pub struct ImportedPortableSettings {
    pub config: toml::Value,
    pub interface: toml::Table,
}

pub fn portable_interface(
    preferences: &crate::settings::UiPreferences,
) -> Result<toml::Table, String> {
    let value = PortableInterface {
        appearance: Some(preferences.appearance.clone()),
        status_bar: Some(PortableStatusBar {
            intensity: Some(preferences.status_bar_intensity.clone()),
            position: Some(preferences.status_bar_position.clone()),
            size: Some(preferences.status_bar_size.clone()),
        }),
        display_scale_percent: Some(preferences.display_scale_percent),
        workspace_mode: Some(preferences.workspace_mode),
        library_view: Some(preferences.library_view.clone()),
        status_filter: Some(preferences.status_filter.clone()),
        status_filters: Some(preferences.status_filters.clone()),
        include_bypassed: Some(preferences.include_bypassed),
        auto_scan_enabled: Some(preferences.auto_scan_enabled),
        auto_scan_scope: Some(preferences.auto_scan_scope.clone()),
        show_tracks: Some(preferences.show_tracks),
        media_selector_expanded: Some(preferences.media_selector_expanded),
        media_filter_expanded: Some(preferences.media_filter_expanded),
        candidate_filter_expanded: Some(preferences.candidate_filter_expanded),
        media_filter_locked: Some(preferences.media_filter_locked),
        candidate_filter_locked: Some(preferences.candidate_filter_locked),
        animate_webp_preview: Some(preferences.animate_webp_preview),
        artwork_editing_expanded: Some(preferences.artwork_editing_expanded),
        hover_enabled: Some(preferences.hover_enabled),
        show_artwork: Some(preferences.show_artwork),
        upscale_preview_only: Some(preferences.upscale_preview_only),
        disable_intro_message: Some(preferences.disable_intro_message),
        disable_confirmation_messages: Some(preferences.disable_confirmation_messages),
        artist_filter: Some(preferences.artist_filter.clone()),
        album_filter: Some(preferences.album_filter.clone()),
        musicbrainz_id_editor_expanded: Some(preferences.musicbrainz_id_editor_expanded),
        enhancement: Some(PortableEnhancement {
            primary_adjustments: Some(preferences.primary_adjustments.clone()),
            adjustment_presets: Some(preferences.adjustment_presets.clone()),
            wheel_hue_shift_degrees: Some(preferences.wheel_hue_shift_degrees),
            wheel_brightness_percent: Some(preferences.wheel_brightness_percent),
        }),
        source_preferences: Some(PortableSourcePreferences {
            selected_source_name: Some(preferences.selected_source_name.clone()),
            candidate_included_sources: Some(preferences.candidate_included_sources.clone()),
            candidate_included_types: Some(preferences.candidate_included_types.clone()),
            candidate_included_policies: Some(preferences.candidate_included_policies.clone()),
            candidate_included_ranges: Some(preferences.candidate_included_ranges.clone()),
            candidate_excluded_sources: Some(preferences.candidate_excluded_sources.clone()),
            candidate_excluded_types: Some(preferences.candidate_excluded_types.clone()),
            candidate_excluded_policies: Some(preferences.candidate_excluded_policies.clone()),
            candidate_excluded_ranges: Some(preferences.candidate_excluded_ranges.clone()),
        }),
    };
    toml::Value::try_from(value)
        .map_err(|error| format!("Unable to prepare portable interface settings: {error}"))?
        .try_into()
        .map_err(|_| "Portable interface settings did not serialize as a table.".to_string())
}

pub fn apply_interface_import(
    preferences: &mut crate::settings::UiPreferences,
    interface: &toml::Table,
) -> Result<(), String> {
    let value: PortableInterface = toml::Value::Table(interface.clone())
        .try_into()
        .map_err(|error| format!("Unable to validate portable interface settings: {error}"))?;
    if let Some(appearance) = value.appearance {
        preferences.appearance = appearance;
    }
    if let Some(status) = value.status_bar {
        if let Some(intensity) = status.intensity {
            preferences.status_bar_intensity = intensity;
        }
        if let Some(position) = status.position {
            preferences.status_bar_position = position;
        }
        if let Some(size) = status.size {
            preferences.status_bar_size = size;
        }
    }
    if let Some(scale) = value.display_scale_percent {
        preferences.display_scale_percent = scale.clamp(80, 125);
    }
    if let Some(value) = value.workspace_mode {
        preferences.workspace_mode = value.min(1);
    }
    if let Some(value) = value.library_view {
        preferences.library_view = value;
    }
    if let Some(value) = value.status_filter {
        preferences.status_filter = value;
    }
    if let Some(value) = value.status_filters {
        preferences.status_filters = value;
    }
    if let Some(value) = value.include_bypassed {
        preferences.include_bypassed = value;
    }
    if let Some(value) = value.auto_scan_enabled {
        preferences.auto_scan_enabled = value;
    }
    if let Some(value) = value.auto_scan_scope {
        preferences.auto_scan_scope = value;
    }
    if let Some(value) = value.show_tracks {
        preferences.show_tracks = value;
    }
    if let Some(value) = value.media_selector_expanded {
        preferences.media_selector_expanded = value;
    }
    if let Some(value) = value.media_filter_expanded {
        preferences.media_filter_expanded = value;
    }
    if let Some(value) = value.candidate_filter_expanded {
        preferences.candidate_filter_expanded = value;
    }
    if let Some(value) = value.media_filter_locked {
        preferences.media_filter_locked = value;
    }
    if let Some(value) = value.candidate_filter_locked {
        preferences.candidate_filter_locked = value;
    }
    if let Some(value) = value.animate_webp_preview {
        preferences.animate_webp_preview = value;
    }
    if let Some(value) = value.artwork_editing_expanded {
        preferences.artwork_editing_expanded = value;
    }
    if let Some(value) = value.hover_enabled {
        preferences.hover_enabled = value;
    }
    if let Some(value) = value.show_artwork {
        preferences.show_artwork = value;
    }
    if let Some(value) = value.upscale_preview_only {
        preferences.upscale_preview_only = value;
    }
    if let Some(value) = value.disable_intro_message {
        preferences.disable_intro_message = value;
    }
    if let Some(value) = value.disable_confirmation_messages {
        preferences.disable_confirmation_messages = value;
    }
    if let Some(value) = value.artist_filter {
        preferences.artist_filter = value;
    }
    if let Some(value) = value.album_filter {
        preferences.album_filter = value;
    }
    if let Some(value) = value.musicbrainz_id_editor_expanded {
        preferences.musicbrainz_id_editor_expanded = value;
    }
    if let Some(enhancement) = value.enhancement {
        if let Some(value) = enhancement.primary_adjustments {
            preferences.primary_adjustments = value;
        }
        if let Some(value) = enhancement.adjustment_presets {
            if value.len() != 5 {
                return Err(
                    "Portable enhancement settings require exactly five adjustment presets."
                        .to_string(),
                );
            }
            preferences.adjustment_presets = value;
        }
        if let Some(value) = enhancement.wheel_hue_shift_degrees {
            preferences.wheel_hue_shift_degrees = value.min(359);
        }
        if let Some(value) = enhancement.wheel_brightness_percent {
            preferences.wheel_brightness_percent = value.clamp(30, 170);
        }
    }
    if let Some(source) = value.source_preferences {
        if let Some(value) = source.selected_source_name {
            preferences.selected_source_name = value;
        }
        if let Some(value) = source.candidate_included_sources {
            preferences.candidate_included_sources = value;
        }
        if let Some(value) = source.candidate_included_types {
            preferences.candidate_included_types = value;
        }
        if let Some(value) = source.candidate_included_policies {
            preferences.candidate_included_policies = value;
        }
        if let Some(value) = source.candidate_included_ranges {
            preferences.candidate_included_ranges = value;
        }
        if let Some(value) = source.candidate_excluded_sources {
            preferences.candidate_excluded_sources = value;
        }
        if let Some(value) = source.candidate_excluded_types {
            preferences.candidate_excluded_types = value;
        }
        if let Some(value) = source.candidate_excluded_policies {
            preferences.candidate_excluded_policies = value;
        }
        if let Some(value) = source.candidate_excluded_ranges {
            preferences.candidate_excluded_ranges = value;
        }
    }
    Ok(())
}

pub fn export_spl(
    config: &crate::config::Config,
    interface: toml::Table,
) -> Result<String, String> {
    let source = toml::Value::try_from(config)
        .map_err(|error| format!("Unable to prepare portable Config v5 settings: {error}"))?;
    let mut selected = toml::Value::Table(toml::Table::new());
    for path in PORTABLE_CONFIG_PATHS {
        if let Some(value) = value_at_path(&source, path).cloned() {
            insert_at_path(&mut selected, path, value)?;
        }
    }
    let body = toml::to_string_pretty(&PortableSettings {
        config_version: crate::config::CURRENT_CONFIG_VERSION,
        config: selected,
        interface,
    })
    .map_err(|error| format!("Unable to serialize portable settings: {error}"))?;
    Ok(format!("{SPL_HEADER}\n{body}"))
}

pub fn import_spl(text: &str) -> Result<ImportedPortableSettings, String> {
    if text.len() > 1_000_000 {
        return Err("Portable Settings files may not exceed 1 MiB.".to_string());
    }
    let (header, body) = text
        .trim_start_matches('\u{feff}')
        .split_once('\n')
        .ok_or_else(|| "Portable Settings file is missing its versioned header.".to_string())?;
    if header.trim_end() != SPL_HEADER {
        return Err(format!(
            "Unsupported Portable Settings header: {}",
            header.trim_end()
        ));
    }
    let portable: PortableSettings = toml::from_str(body)
        .map_err(|error| format!("Unable to parse Portable Settings: {error}"))?;
    if portable.config_version != crate::config::CURRENT_CONFIG_VERSION {
        return Err(format!(
            "Portable Settings require Config v{}.",
            crate::config::CURRENT_CONFIG_VERSION
        ));
    }
    for path in leaf_paths(&portable.config, "") {
        if !PORTABLE_CONFIG_PATHS
            .iter()
            .any(|allowed| path == *allowed || path.starts_with(&format!("{allowed}.")))
        {
            return Err(format!(
                "Portable Settings contain unsupported or local-only field: {path}"
            ));
        }
    }
    for path in leaf_paths(&toml::Value::Table(portable.interface.clone()), "") {
        if !PORTABLE_INTERFACE_PATHS
            .iter()
            .any(|allowed| path == *allowed || path.starts_with(&format!("{allowed}.")))
        {
            return Err(format!(
                "Portable Settings contain unsupported interface field: {path}"
            ));
        }
    }
    let _: PortableInterface = toml::Value::Table(portable.interface.clone())
        .try_into()
        .map_err(|error| format!("Unable to validate portable interface settings: {error}"))?;
    if let Some(value) = value_at_path(&portable.config, "media_classification") {
        let settings: MediaClassificationSettings = value.clone().try_into().map_err(|error| {
            format!("Unable to validate portable Media Classification: {error}")
        })?;
        settings.validate_portable()?;
    }
    Ok(ImportedPortableSettings {
        config: portable.config,
        interface: portable.interface,
    })
}

pub fn apply_import(
    target: &crate::config::Config,
    imported: &ImportedPortableSettings,
) -> Result<crate::config::Config, String> {
    let mut merged = toml::Value::try_from(target)
        .map_err(|error| format!("Unable to prepare local Config v5 settings: {error}"))?;
    for path in PORTABLE_CONFIG_PATHS {
        if let Some(value) = value_at_path(&imported.config, path).cloned() {
            insert_at_path(&mut merged, path, value)?;
        }
    }
    crate::config::parse_config(
        &toml::to_string_pretty(&merged)
            .map_err(|error| format!("Unable to validate imported Config v5 settings: {error}"))?,
    )
}

fn value_at_path<'a>(root: &'a toml::Value, path: &str) -> Option<&'a toml::Value> {
    path.split('.')
        .try_fold(root, |value, key| value.as_table()?.get(key))
}

fn insert_at_path(root: &mut toml::Value, path: &str, value: toml::Value) -> Result<(), String> {
    let mut parts = path.split('.').peekable();
    let mut current = root;
    while let Some(key) = parts.next() {
        let table = current
            .as_table_mut()
            .ok_or_else(|| format!("Portable Settings field {path} conflicts with a table"))?;
        if parts.peek().is_none() {
            table.insert(key.to_string(), value);
            return Ok(());
        }
        current = table
            .entry(key.to_string())
            .or_insert_with(|| toml::Value::Table(toml::Table::new()));
    }
    Ok(())
}

fn leaf_paths(value: &toml::Value, prefix: &str) -> Vec<String> {
    let Some(table) = value.as_table() else {
        return vec![prefix.to_string()];
    };
    if table.is_empty() && !prefix.is_empty() {
        return vec![prefix.to_string()];
    }
    table
        .iter()
        .flat_map(|(key, child)| {
            let path = if prefix.is_empty() {
                key.clone()
            } else {
                format!("{prefix}.{key}")
            };
            leaf_paths(child, &path)
        })
        .collect()
}

fn overlay_missing<T: Clone>(target: &mut BTreeMap<String, T>, defaults: &BTreeMap<String, T>) {
    for (key, value) in defaults {
        target.entry(key.clone()).or_insert_with(|| value.clone());
    }
}

fn validate_known_keys<T>(
    label: &str,
    actual: &BTreeMap<String, T>,
    allowed: &BTreeMap<String, T>,
) -> Result<(), String> {
    if let Some(key) = actual.keys().find(|key| !allowed.contains_key(*key)) {
        return Err(format!(
            "Portable Media Classification contains unknown {label} key: {key}"
        ));
    }
    Ok(())
}

fn valid_hex(value: &str) -> bool {
    value.len() == 7
        && value.starts_with('#')
        && value[1..].bytes().all(|byte| byte.is_ascii_hexdigit())
}

fn valid_color_components(key: &str, colors: &[String], baseline: &[String]) -> bool {
    // Older settings and .SPL exports stored a secondary Override dot color.
    (colors.len() == baseline.len() || key == "dot_override" && colors.len() == 2)
        && colors.iter().all(|color| valid_hex(color))
}

fn normalize_ranks(ranks: &mut BTreeMap<String, u8>, group: &[&str]) {
    let insert_comp_album = group.contains(&COMP_ALBUM_NAME) && !ranks.contains_key(COMP_ALBUM_NAME);
    let mut order = group.iter().copied()
        .filter(|key| !insert_comp_album || *key != COMP_ALBUM_NAME)
        .enumerate()
        .collect::<Vec<_>>();
    order.sort_by_key(|(position, key)| {
        let baseline = (*position + 1) as u8;
        (ranks.get(*key).copied().filter(|rank| *rank > 0).unwrap_or(baseline), baseline)
    });
    let mut ordered = order.into_iter().map(|(_, key)| key).collect::<Vec<_>>();
    if insert_comp_album
        && let Some(default) = ordered.iter().position(|key| *key == "album_name_default")
    {
        ordered.insert(default + 1, COMP_ALBUM_NAME);
    }
    for (index, key) in ordered.into_iter().enumerate() {
        ranks.insert(key.to_string(), (index + 1) as u8);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn contract_has_exact_rev3_surface() {
        let settings = MediaClassificationSettings::default();
        assert_eq!(settings.enabled.len(), 36);
        assert_eq!(settings.banners.len(), 6);
        assert_eq!(settings.disabled.len(), 5);
        assert_eq!(settings.ranks.get("comp_complete"), Some(&4));
        assert!(!settings.ranks.contains_key("comp_override"));
        assert!(settings.ranks.keys().all(|key| !key.starts_with("dot_")));
        assert_eq!(settings.ranks[COMP_ALBUM_NAME], 2);
        assert_eq!(settings.colors[COMP_ALBUM_NAME], ["#FB46EC"]);
        assert_eq!(settings.colors["comp_default"], ["#21D8FF"]);
    }

    #[test]
    fn migrated_comp_album_name_and_single_dot_round_trip() {
        let legacy = format!(
            "{SPL_HEADER}\nconfig_version = 5\n[config.media_classification.enabled]\n\
            album_name_complete = false\ndot_override = false\n[config.media_classification.ranks]\n\
            album_name_error = 1\nalbum_name_missing_art = 2\nalbum_name_cover_present = 3\n\
            album_name_default = 4\nalbum_name_mismatched = 5\nalbum_name_complete = 6\n\
            [config.media_classification.colors]\ndot_override = ['#123abc', '#EFA54E']\n"
        );
        let config = crate::config::Config::default();
        let mut migrated = apply_import(&config, &import_spl(&legacy).unwrap()).unwrap();
        let settings = &mut migrated.media_classification;
        assert_eq!(settings.ranks["album_name_error"], 1);
        assert_eq!(settings.ranks["album_name_default"], 4);
        assert_eq!(settings.ranks[COMP_ALBUM_NAME], 5);
        assert_eq!(settings.ranks["album_name_mismatched"], 6);
        assert!(!settings.enabled["album_name_complete"]);
        assert!(!settings.enabled["dot_override"]);
        assert_eq!(settings.colors["dot_override"], ["#123ABC"]);
        assert!(settings.reset_color("dot_override"));
        assert_eq!(settings.colors["dot_override"], ["#6B737B"]);
        settings.enabled.insert(COMP_ALBUM_NAME.into(), false);
        settings.colors.insert(COMP_ALBUM_NAME.into(), vec!["#102030".into()]);
        settings.move_rank(COMP_ALBUM_NAME, 1).unwrap();
        let exported = export_spl(&migrated, Default::default()).unwrap();
        let round_trip = apply_import(&config, &import_spl(&exported).unwrap()).unwrap();
        assert_eq!(round_trip.media_classification, migrated.media_classification);
    }

    #[test]
    fn comp_rank_change_changes_selection_without_code_change() {
        let mut settings = MediaClassificationSettings::default();
        let applicable = ["comp_complete", "comp_error"];
        assert_eq!(
            settings
                .ranked_choice(applicable, Some("comp_override"))
                .as_deref(),
            Some("comp_complete")
        );
        settings.move_rank("comp_complete", 5).unwrap();
        assert_eq!(
            settings
                .ranked_choice(applicable, Some("comp_override"))
                .as_deref(),
            Some("comp_error")
        );
    }

    #[test]
    fn override_requires_sharing_but_does_not_erase_evidence() {
        let mut settings = MediaClassificationSettings::default();
        let applicable = ["album_name_default", "album_name_override"];
        assert_eq!(
            settings
                .ranked_choice(applicable, Some("album_name_override"))
                .as_deref(),
            Some("album_name_default")
        );
        settings.sharing_enabled = true;
        assert_eq!(
            settings
                .ranked_choice(applicable, Some("album_name_override"))
                .as_deref(),
            Some("album_name_override")
        );
        settings.sharing_enabled = false;
        assert!(settings.enabled["album_name_override"]);
    }

    #[test]
    fn portable_spl_is_versioned_non_json_and_preserves_local_paths_and_secrets() {
        let mut config = crate::config::Config::default();
        config.library.music_library = "C:/private/music".into();
        config.credentials.credential_dir = "C:/private/credentials".into();
        config
            .media_classification
            .colors
            .insert("artist_default".into(), vec!["#123456".into()]);
        let mut preferences = crate::settings::UiPreferences::default();
        preferences.appearance = "Chalk".into();
        preferences.workspace_mode = 1;
        preferences.library_view = "albums".into();
        preferences.auto_scan_enabled = true;
        preferences.status_filters = vec!["complete".into(), "incomplete".into()];
        preferences.artwork_editing_expanded = false;
        preferences.settings_backup_directory = "C:/private/backups".into();
        preferences.candidate_included_sources = vec!["deezer".into(), "itunes".into()];
        config.windows_directories.artist_art = "C:/private/artist-art".into();
        config.windows_directories.samples = "C:/private/samples".into();
        config.windows_directories.logs = "C:/private/logs".into();
        let text = export_spl(&config, portable_interface(&preferences).unwrap()).unwrap();
        assert!(text.starts_with("SPLINED-SETTINGS/1\n"));
        assert!(!text.trim_start().starts_with('{'));
        assert!(!text.contains("private/music"));
        assert!(!text.contains("private/credentials"));
        assert!(!text.contains("private/backups"));
        assert!(!text.contains("windows_directories"));
        assert!(!text.contains("private/artist-art"));
        assert!(!text.contains("private/samples"));
        assert!(!text.contains("private/logs"));
        assert!(!text.contains("configuration_path"));
        let imported = import_spl(&text).unwrap();
        let merged = apply_import(&config, &imported).unwrap();
        assert_eq!(
            merged.media_classification.colors["artist_default"],
            ["#123456"]
        );
        assert_eq!(merged.library.music_library, "C:/private/music");
        assert_eq!(merged.credentials.credential_dir, "C:/private/credentials");
        assert_eq!(merged.windows_directories, config.windows_directories);
        let mut imported_preferences = crate::settings::UiPreferences::default();
        imported_preferences.settings_backup_directory = "D:/local/backups".into();
        apply_interface_import(&mut imported_preferences, &imported.interface).unwrap();
        assert_eq!(imported_preferences.appearance, "Chalk");
        assert_eq!(imported_preferences.workspace_mode, 1);
        assert_eq!(imported_preferences.library_view, "albums");
        assert!(imported_preferences.auto_scan_enabled);
        assert_eq!(
            imported_preferences.status_filters,
            ["complete", "incomplete"]
        );
        assert!(!imported_preferences.artwork_editing_expanded);
        assert_eq!(
            imported_preferences.candidate_included_sources,
            ["deezer", "itunes"]
        );
        assert_eq!(
            imported_preferences.settings_backup_directory,
            "D:/local/backups"
        );
    }

    #[test]
    fn portable_spl_rejects_local_interface_fields() {
        let text = format!(
            "{SPL_HEADER}\nconfig_version = 5\n[config]\n[interface]\nsettings_backup_directory = 'C:/secret'\n"
        );
        assert!(
            import_spl(&text)
                .unwrap_err()
                .contains("unsupported interface field")
        );
    }

    #[test]
    fn portable_spl_rejects_unknown_classification_keys() {
        let text = format!(
            "{SPL_HEADER}\nconfig_version = 5\n[config.media_classification]\nversion = 1\n[config.media_classification.colors]\ninjected = ['#123456']\n"
        );
        assert!(
            import_spl(&text)
                .unwrap_err()
                .contains("unknown colors key")
        );
    }

    #[test]
    fn disabled_color_is_theme_neutral_without_mutating_saved_color() {
        let mut settings = MediaClassificationSettings::default();
        settings.disabled.insert("artist_name".into(), true);
        assert_eq!(
            settings.display_colors("artist_default", "artist_name", false),
            [NEUTRAL_DARK]
        );
        assert_eq!(settings.colors["artist_default"], ["#21D8FF"]);
    }
}
#[test]
fn baseline_reset_only_restores_color_components() {
    let mut settings = MediaClassificationSettings::default();
    settings.enabled.insert("dot_cover_present".into(), false);
    settings.webp.insert("dot_cover_present".into(), true);
    settings.disabled.insert("album_dot".into(), true);
    settings.move_rank("comp_complete", 5).unwrap();
    settings
        .colors
        .insert("dot_cover_present".into(), vec!["#000000".into()]);
    settings.colors.insert(
        "frame_cover_present".into(),
        vec!["#000000".into(), "#FFFFFF".into()],
    );
    let banner = settings.banners.get_mut("compiled").unwrap();
    banner.name = "CUSTOM".into();
    banner.background = "#123456".into();
    let mut expected = settings.clone();
    let baseline = MediaClassificationSettings::default();
    for key in ["dot_cover_present", "frame_cover_present"] {
        expected
            .colors
            .insert(key.into(), baseline.colors[key].clone());
        assert!(settings.reset_color(key));
    }
    expected.banners.get_mut("compiled").unwrap().background =
        baseline.banners["compiled"].background.clone();
    assert!(settings.reset_color("compiled"));
    assert_eq!(settings, expected);
}
