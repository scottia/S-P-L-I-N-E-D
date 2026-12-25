//! Config v5 and Rust-owned UI preference persistence.

use crate::config::{Config, load_config_at_path, load_config_text_at_root};
use crate::portable::{
    app_layout, default_configuration_directory, state_root,
};
#[cfg(test)]
use crate::portable::{AppLayout, configuration_directory_for_root, save_configuration_directory_bootstrap};
use crate::safe_write::replace_text_file;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AdjustmentPreset {
    pub name: String,
    #[serde(deserialize_with = "deserialize_adjustment_values")]
    pub values: [i32; 11],
    #[serde(default = "default_tint_color")]
    pub tint_color: String,
    pub saved: bool,
}

fn default_tint_color() -> String {
    "#FFB36B".to_string()
}

fn deserialize_adjustment_values<'de, D>(deserializer: D) -> Result<[i32; 11], D::Error>
where
    D: serde::Deserializer<'de>,
{
    let values = Vec::<i32>::deserialize(deserializer)?;
    if values.len() != 8 && values.len() != 11 {
        return Err(serde::de::Error::custom(
            "adjustment preset needs 8 or 11 values",
        ));
    }
    let mut migrated = [0; 11];
    migrated[..values.len()].copy_from_slice(&values);
    Ok(migrated)
}

pub fn default_adjustment_presets() -> Vec<AdjustmentPreset> {
    ["Default", "Custom A", "Custom B", "Custom C", "Custom D"]
        .into_iter()
        .enumerate()
        .map(|(index, name)| AdjustmentPreset {
            name: name.to_string(),
            values: if index == 0 {
                [2, 4, 0, 10, -5, -1, -6, 0, 0, 0, 0]
            } else {
                [0; 11]
            },
            tint_color: default_tint_color(),
            saved: index == 0,
        })
        .collect()
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct BannerThemeStyle {
    pub key: String,
    pub name: String,
    pub background: String,
    pub frame: String,
    pub letters: String,
}

pub fn default_banner_theme_styles() -> Vec<BannerThemeStyle> {
    [
        ("compiled", "COMPILED", "#3478FF", "#D9AD43", "#D9AD43"),
        ("featuring", "FEATURING", "#B8875D", "#008B8B", "#008B8B"),
        ("soundtrack", "SOUNDTRACK", "#4B0082", "#B49B00", "#B49B00"),
        ("various", "VARIOUS", "#654321", "#32DDA0", "#32DDA0"),
        ("artist", "ARTIST", "#006B3C", "#D9AD43", "#D9AD43"),
        ("override", "OVERRIDE", "#D3D3D3", "#FFFFFF", "#FF344F"),
    ]
    .into_iter()
    .map(|(key, name, background, frame, letters)| BannerThemeStyle {
        key: key.to_string(),
        name: name.to_string(),
        background: background.to_string(),
        frame: frame.to_string(),
        letters: letters.to_string(),
    })
    .collect()
}

pub const BANNER_NAME_MAX_CHARS: usize = 12;

pub fn normalized_banner_name(name: &str) -> String {
    name.to_uppercase()
        .chars()
        .take(BANNER_NAME_MAX_CHARS)
        .collect()
}

pub fn normalize_banner_theme_styles(saved: &[BannerThemeStyle]) -> Vec<BannerThemeStyle> {
    default_banner_theme_styles()
        .into_iter()
        .map(|default| {
            saved
                .iter()
                .find(|style| style.key.eq_ignore_ascii_case(&default.key))
                .cloned()
                .map(|mut style| {
                    style.key = default.key.clone();
                    style.name = normalized_banner_name(&style.name);
                    if style.name.trim().is_empty() {
                        style.name = default.name.clone();
                    }
                    style
                })
                .unwrap_or(default)
        })
        .collect()
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AlbumFrameThemeStyle {
    pub key: String,
    pub name: String,
    pub color: String,
}

pub fn default_album_frame_theme_styles() -> Vec<AlbumFrameThemeStyle> {
    [
        ("complete", "Complete", "#32DDA0"),
        ("in_process", "In Process", "#EFA54E"),
        ("thumbnail", "Thumbnail Check", "#7C4DFF"),
    ]
    .into_iter()
    .map(|(key, name, color)| AlbumFrameThemeStyle {
        key: key.to_string(),
        name: name.to_string(),
        color: color.to_string(),
    })
    .collect()
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct ArtistLookupOverride {
    pub artist: String,
    pub lookup_name: String,
    pub musicbrainz_id: String,
}

pub type CompReportSwaps = BTreeMap<String, BTreeMap<String, String>>;

/// Native presentation only. These values never change artwork or library paths.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct DisplayPreferences {
    pub icon_choice: u8,
    pub launch_mode: u8,
    pub use_unknown: bool,
    pub show_banner: bool,
    pub stretch_banner: bool,
    pub high_resolution: bool,
    pub halo: bool,
    pub base_theme: u8,
    pub liquid_glass: bool,
    pub edge_blur: u8,
    pub tint: u8,
    pub custom_tint: [u8; 3],
    pub frame_color: [u8; 3],
    pub custom_frame: bool,
    pub separate_buttons: bool,
    pub library_color: [u8; 3],
    pub artwork_layout: u8,
    pub background_style: u8,
    pub control_style: u8,
    pub display_profile: u8,
    pub orientation: u8,
    pub density: u8,
    pub remember_display: bool,
}

impl Default for DisplayPreferences {
    fn default() -> Self {
        Self {
            icon_choice: 0,
            launch_mode: 0,
            use_unknown: true,
            show_banner: true,
            stretch_banner: false,
            high_resolution: true,
            halo: false,
            base_theme: 0,
            liquid_glass: true,
            edge_blur: 1,
            tint: 0,
            custom_tint: [255, 83, 123],
            frame_color: [75, 163, 255],
            custom_frame: false,
            separate_buttons: false,
            library_color: [181, 138, 255],
            artwork_layout: 0,
            background_style: 0,
            control_style: 0,
            display_profile: 0,
            orientation: 0,
            density: 0,
            remember_display: true,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(default)]
pub struct UiPreferences {
    pub display: DisplayPreferences,
    pub desktop_album_view: u8,
    pub desktop_profile_path: String,
    pub desktop_profile_version: String,
    pub desktop_album_width: i32,
    pub desktop_banner_percent: i32,
    #[serde(default = "legacy_workspace_layout_revision")]
    pub workspace_layout_revision: u32,
    pub appearance: String,
    pub status_bar_intensity: String,
    pub status_bar_position: String,
    pub status_bar_size: String,
    /// Proportional SPLINED interface scaling layered on top of native
    /// Windows PerMonitorV2 DPI.  The serialized field name is retained for
    /// backward compatibility with existing ui.toml files.
    pub display_scale_percent: u16,
    pub workspace_mode: u8,
    pub library_view: String,
    pub status_filter: String,
    pub status_filters: Vec<String>,
    pub include_bypassed: bool,
    pub auto_scan_enabled: bool,
    pub auto_scan_scope: String,
    pub launch_mode: String,
    pub show_tracks: bool,
    pub media_selector_expanded: bool,
    pub media_filter_expanded: bool,
    pub candidate_filter_expanded: bool,
    pub media_filter_locked: bool,
    pub candidate_filter_locked: bool,
    /// Play an animated cover.webp in the selected-artwork preview only.
    pub animate_webp_preview: bool,
    pub artwork_editing_expanded: bool,
    pub show_artwork: bool,
    pub hover_enabled: bool,
    pub upscale_preview_only: bool,
    pub disable_intro_message: bool,
    pub disable_confirmation_messages: bool,
    /// Legacy shared Backup / Restore directory. It remains serialized so old
    /// Settings Archives and UI preferences can seed the split locations once.
    pub backup_directory: String,
    pub restore_path: String,
    #[serde(default = "legacy_backup_preferences_revision")]
    pub backup_preferences_revision: u32,
    pub backup_selected_type: String,
    pub restore_selected_type: String,
    pub settings_backup_directory: String,
    pub database_backup_directory: String,
    pub diagnostics_backup_directory: String,
    pub settings_restore_path: String,
    /// Zero keeps every matching file. Limits apply only to SPLINED's own
    /// timestamped backups in the selected backup directory.
    pub max_settings_backup_files: String,
    pub max_database_backup_files: String,
    pub max_diagnostic_backup_files: String,
    pub backup_prompt_dismissed: bool,
    /// Settings/credentials/interface `.spl` schedule. The original field name
    /// is retained so existing portable UI preferences migrate without loss.
    pub backup_schedule: String,
    pub database_backup_schedule: String,
    pub diagnostics_backup_schedule: String,
    pub backup_mode: String,
    pub backup_settings: bool,
    pub backup_credentials: bool,
    pub backup_database: bool,
    #[serde(default)]
    pub backup_artist_images: bool,
    #[serde(default)]
    pub restore_artist_images: bool,
    pub backup_interface: bool,
    pub backup_diagnostics: bool,
    pub artist_filter: String,
    pub album_filter: String,
    /// Local Navidrome lookup hints keyed by the album-tagged Artist name.
    pub artist_lookup_overrides: Vec<ArtistLookupOverride>,
    pub candidate_included_sources: Vec<String>,
    pub candidate_included_types: Vec<String>,
    pub candidate_included_policies: Vec<String>,
    pub candidate_included_ranges: Vec<String>,
    pub candidate_excluded_sources: Vec<String>,
    pub candidate_excluded_types: Vec<String>,
    pub candidate_excluded_policies: Vec<String>,
    pub candidate_excluded_ranges: Vec<String>,
    pub primary_adjustments: Vec<String>,
    pub adjustment_presets: Vec<AdjustmentPreset>,
    pub banner_theme_styles: Vec<BannerThemeStyle>,
    pub album_frame_theme_styles: Vec<AlbumFrameThemeStyle>,
    pub banner_sync_frame_letters: bool,
    pub banner_random_harmony: bool,
    pub wheel_hue_shift_degrees: u16,
    pub wheel_brightness_percent: u8,
    /// The first saved palette remains the operator's reset point when colors change.
    pub banner_theme_baseline_styles: Vec<BannerThemeStyle>,
    pub album_frame_theme_baseline_styles: Vec<AlbumFrameThemeStyle>,
    pub selected_source_name: String,
    pub musicbrainz_id_editor_expanded: bool,
    pub media_pane_width: u32,
    pub media_pane_expanded_width: u32,
    pub artwork_pane_width: u32,
    pub artwork_pane_expanded_width: u32,
    pub candidate_filter_height: u32,
    pub candidate_filter_expanded_height: u32,
    pub activity_pane_height: u32,
    pub enhancement_original_height: u32,
    pub window_width: u32,
    pub window_height: u32,
    pub window_maximized: bool,
    pub custom_media_selector_expanded: bool,
    pub custom_media_filter_expanded: bool,
    pub custom_media_pane_width: u32,
    pub custom_media_pane_expanded_width: u32,
    pub custom_window_width: u32,
    pub custom_window_height: u32,
    pub custom_window_maximized: bool,
}

impl Default for UiPreferences {
    fn default() -> Self {
        Self {
            display: DisplayPreferences::default(),
            desktop_album_view: 0,
            desktop_profile_path: String::new(),
            desktop_profile_version: String::new(),
            desktop_album_width: 220,
            desktop_banner_percent: 43,
            workspace_layout_revision: CURRENT_WORKSPACE_LAYOUT_REVISION,
            appearance: "Default".to_string(),
            status_bar_intensity: "Full".to_string(),
            status_bar_position: "Top".to_string(),
            status_bar_size: "Small".to_string(),
            display_scale_percent: 100,
            workspace_mode: 0,
            library_view: "artists".to_string(),
            status_filter: "all".to_string(),
            status_filters: Vec::new(),
            include_bypassed: false,
            auto_scan_enabled: false,
            auto_scan_scope: "selected".to_string(),
            launch_mode: "read".to_string(),
            show_tracks: false,
            media_selector_expanded: true,
            media_filter_expanded: false,
            candidate_filter_expanded: false,
            media_filter_locked: false,
            candidate_filter_locked: false,
            animate_webp_preview: false,
            artwork_editing_expanded: true,
            show_artwork: true,
            hover_enabled: false,
            upscale_preview_only: true,
            disable_intro_message: false,
            disable_confirmation_messages: false,
            backup_directory: String::new(),
            restore_path: String::new(),
            backup_preferences_revision: CURRENT_BACKUP_PREFERENCES_REVISION,
            backup_selected_type: "Backup Saved Settings".to_string(),
            restore_selected_type: "Restore Saved Settings".to_string(),
            settings_backup_directory: String::new(),
            database_backup_directory: String::new(),
            diagnostics_backup_directory: String::new(),
            settings_restore_path: String::new(),
            max_settings_backup_files: "5".to_string(),
            max_database_backup_files: "5".to_string(),
            max_diagnostic_backup_files: "5".to_string(),
            backup_prompt_dismissed: false,
            backup_schedule: "Off".to_string(),
            database_backup_schedule: "Off".to_string(),
            diagnostics_backup_schedule: "Off".to_string(),
            backup_mode: "Backup".to_string(),
            backup_settings: true,
            backup_credentials: true,
            backup_database: false,
            backup_artist_images: false,
            restore_artist_images: false,
            backup_interface: true,
            backup_diagnostics: false,
            artist_filter: String::new(),
            album_filter: String::new(),
            artist_lookup_overrides: Vec::new(),
            candidate_included_sources: Vec::new(),
            candidate_included_types: Vec::new(),
            candidate_included_policies: Vec::new(),
            candidate_included_ranges: Vec::new(),
            candidate_excluded_sources: Vec::new(),
            candidate_excluded_types: Vec::new(),
            candidate_excluded_policies: Vec::new(),
            candidate_excluded_ranges: Vec::new(),
            primary_adjustments: vec![
                "Picture".to_string(),
                "Sharpen".to_string(),
                "Softness".to_string(),
                "Contrast".to_string(),
                "Exposure".to_string(),
                "Brightness".to_string(),
                "Gamma".to_string(),
                "Color".to_string(),
                "Hue".to_string(),
                "Darkness".to_string(),
                "Tint".to_string(),
            ],
            adjustment_presets: default_adjustment_presets(),
            banner_theme_styles: default_banner_theme_styles(),
            album_frame_theme_styles: default_album_frame_theme_styles(),
            banner_sync_frame_letters: false,
            banner_random_harmony: false,
            wheel_hue_shift_degrees: 0,
            wheel_brightness_percent: 100,
            banner_theme_baseline_styles: Vec::new(),
            album_frame_theme_baseline_styles: Vec::new(),
            selected_source_name: "All".to_string(),
            musicbrainz_id_editor_expanded: false,
            media_pane_width: 350,
            media_pane_expanded_width: 350,
            artwork_pane_width: 450,
            artwork_pane_expanded_width: 450,
            candidate_filter_height: 370,
            candidate_filter_expanded_height: 370,
            activity_pane_height: 210,
            enhancement_original_height: 420,
            window_width: 1680,
            window_height: 945,
            window_maximized: false,
            custom_media_selector_expanded: true,
            custom_media_filter_expanded: false,
            custom_media_pane_width: 350,
            custom_media_pane_expanded_width: 350,
            custom_window_width: 1480,
            custom_window_height: 850,
            custom_window_maximized: false,
        }
    }
}

pub const CURRENT_WORKSPACE_LAYOUT_REVISION: u32 = 5;
pub const CURRENT_BACKUP_PREFERENCES_REVISION: u32 = 1;

/// Native workspace IDs predate the three-panel layout and are deliberately
/// non-contiguous. Keep legacy `1` archives opening Enhancements instead of
/// restoring a mode for which the Slint workspace has no page.
pub const fn normalize_workspace_mode(value: u8) -> u8 {
    match value {
        1 | 2 => 2,
        3 => 3,
        _ => 0,
    }
}

const fn legacy_workspace_layout_revision() -> u32 {
    0
}

const fn legacy_backup_preferences_revision() -> u32 {
    0
}

impl UiPreferences {
    /// Split the former shared Backup / Restore directory without discarding
    /// any existing operator choice. Snapshot settings are new and therefore
    /// retain their safe defaults until explicitly saved.
    pub fn migrate_backup_preferences(&mut self) -> bool {
        if self.backup_preferences_revision >= CURRENT_BACKUP_PREFERENCES_REVISION {
            return false;
        }

        let legacy_directory = self.backup_directory.trim().to_string();
        for destination in [
            &mut self.settings_backup_directory,
            &mut self.database_backup_directory,
            &mut self.diagnostics_backup_directory,
        ] {
            if destination.trim().is_empty() && !legacy_directory.is_empty() {
                *destination = legacy_directory.clone();
            }
        }

        self.backup_selected_type = match self.backup_selected_type.trim() {
            "SQLite Database" | "Backup SQLite Database" => "Backup SQLite Database",
            "Diagnostic Summary" | "Backup .JSON Diagnostic Summaries" => {
                "Backup .JSON Diagnostic Summaries"
            }
            "SQLite Database Snapshots" | "Backup SQLite Database Snapshots" => {
                "Backup SQLite Database Snapshots"
            }
            _ => "Backup Saved Settings",
        }
        .to_string();

        let legacy_restore = self.restore_path.trim().to_string();
        if !legacy_restore.is_empty() {
            let extension = Path::new(&legacy_restore)
                .extension()
                .and_then(|value| value.to_str())
                .unwrap_or_default();
            if extension.eq_ignore_ascii_case("spl") {
                if self.settings_restore_path.trim().is_empty() {
                    self.settings_restore_path = legacy_restore;
                }
                self.restore_selected_type = "Restore Saved Settings".to_string();
            }
        }

        self.backup_preferences_revision = CURRENT_BACKUP_PREFERENCES_REVISION;
        true
    }

    /// Migrates only presentation geometry after the numbered-screen workspace
    /// replaced the validation shell. Workflow, filters, appearance, and all
    /// Config v5-backed values remain untouched.
    pub fn migrate_workspace_layout(&mut self) -> bool {
        if self.workspace_layout_revision >= CURRENT_WORKSPACE_LAYOUT_REVISION {
            return false;
        }
        let defaults = Self::default();
        self.media_pane_width = defaults.media_pane_width;
        self.media_pane_expanded_width = defaults.media_pane_expanded_width;
        self.artwork_pane_width = defaults.artwork_pane_width;
        self.artwork_pane_expanded_width = defaults.artwork_pane_expanded_width;
        self.candidate_filter_height = defaults.candidate_filter_height;
        self.candidate_filter_expanded_height = defaults.candidate_filter_expanded_height;
        self.activity_pane_height = defaults.activity_pane_height;
        self.enhancement_original_height = defaults.enhancement_original_height;
        self.custom_media_pane_width = defaults.custom_media_pane_width;
        self.custom_media_pane_expanded_width = defaults.custom_media_pane_expanded_width;
        // A collapsed media rail made a maximized per-monitor-DPI restore look
        // like a half-rendered launch. Each new UI revision starts with the
        // library available, while the user can still collapse it afterward.
        self.media_selector_expanded = true;
        self.primary_adjustments = defaults.primary_adjustments;
        self.workspace_layout_revision = CURRENT_WORKSPACE_LAYOUT_REVISION;
        true
    }
}

fn normalize_saved_schedule(value: &str) -> &'static str {
    match value.trim().to_ascii_lowercase().as_str() {
        "daily" => "Daily",
        "weekly" => "Weekly",
        "monthly" => "Monthly",
        _ => "Off",
    }
}

pub const MIN_WINDOW_WIDTH: u32 = 960;
pub const MIN_WINDOW_HEIGHT: u32 = 640;
pub const MEDIA_PANE_MIN: u32 = 270;
pub const MEDIA_PANE_MAX: u32 = 900;
pub const MEDIA_PANE_COLLAPSED: u32 = 0;
pub const ARTWORK_PANE_MIN: u32 = 280;
pub const ARTWORK_PANE_MAX: u32 = 1600;
pub const CENTER_PANE_MIN: u32 = 300;
pub const COMPACT_LAYOUT_MAX_WIDTH: u32 = 1280;
pub const COMPACT_MEDIA_PANE_MIN: u32 = 220;
pub const COMPACT_ARTWORK_PANE_MIN: u32 = 230;
pub const COMPACT_CENTER_PANE_MIN: u32 = 420;
pub const CANDIDATE_FILTER_MIN: u32 = 230;
pub const CANDIDATE_FILTER_COLLAPSED: u32 = 185;
pub const CANDIDATE_RESULTS_MIN: u32 = 140;
pub const ACTIVITY_PANE_MIN: u32 = 150;
pub const SPLITTER_HIT_AREA: u32 = 12;
pub const MAIN_WORKSPACE_MIN_HEIGHT: u32 =
    CANDIDATE_FILTER_MIN + SPLITTER_HIT_AREA + CANDIDATE_RESULTS_MIN;

fn workspace_horizontal_minima(window_width: u32) -> (u32, u32, u32) {
    if window_width <= COMPACT_LAYOUT_MAX_WIDTH {
        (
            COMPACT_MEDIA_PANE_MIN,
            COMPACT_ARTWORK_PANE_MIN,
            COMPACT_CENTER_PANE_MIN,
        )
    } else {
        (MEDIA_PANE_MIN, ARTWORK_PANE_MIN, CENTER_PANE_MIN)
    }
}

/// Rust-owned workspace geometry. Slint renders and drags the dividers, but
/// every value stored in `ui.toml` passes through these bounds first.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WorkspaceLayout {
    pub media_pane_width: u32,
    pub media_pane_expanded_width: u32,
    pub artwork_pane_width: u32,
    pub artwork_pane_expanded_width: u32,
    pub candidate_filter_height: u32,
    pub candidate_filter_expanded_height: u32,
    pub activity_pane_height: u32,
    pub normal_window_width: u32,
    pub normal_window_height: u32,
    pub maximized: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WorkspaceBounds {
    pub window_width: u32,
    pub window_height: u32,
    pub media_expanded: bool,
    pub artwork_visible: bool,
    pub candidate_filter_expanded: bool,
}

impl WorkspaceLayout {
    pub fn from_preferences(preferences: &UiPreferences) -> Self {
        Self {
            media_pane_width: preferences.media_pane_width,
            media_pane_expanded_width: preferences.media_pane_expanded_width,
            artwork_pane_width: preferences.artwork_pane_width,
            artwork_pane_expanded_width: preferences.artwork_pane_expanded_width,
            candidate_filter_height: preferences.candidate_filter_height,
            candidate_filter_expanded_height: preferences.candidate_filter_expanded_height,
            activity_pane_height: preferences.activity_pane_height,
            normal_window_width: preferences.window_width,
            normal_window_height: preferences.window_height,
            maximized: preferences.window_maximized,
        }
    }

    pub fn clamp_for_window(
        &mut self,
        window_width: u32,
        window_height: u32,
        media_expanded: bool,
        artwork_visible: bool,
        candidate_filter_expanded: bool,
    ) {
        let window_width = window_width.max(MIN_WINDOW_WIDTH);
        let window_height = window_height.max(MIN_WINDOW_HEIGHT);
        self.media_pane_expanded_width = self
            .media_pane_expanded_width
            .clamp(MEDIA_PANE_MIN, MEDIA_PANE_MAX);
        self.artwork_pane_expanded_width = self
            .artwork_pane_expanded_width
            .clamp(ARTWORK_PANE_MIN, ARTWORK_PANE_MAX);
        self.candidate_filter_expanded_height = self
            .candidate_filter_expanded_height
            .max(CANDIDATE_FILTER_MIN);

        let (media_floor, artwork_floor, center_floor) = workspace_horizontal_minima(window_width);
        let horizontal_chrome = 38;
        let available_width = window_width.saturating_sub(horizontal_chrome);
        let media_min = if media_expanded {
            media_floor
        } else {
            MEDIA_PANE_COLLAPSED
        };
        let artwork_min = if artwork_visible { artwork_floor } else { 0 };
        let maximum_side_total = available_width
            .saturating_sub(center_floor)
            .max(media_min.saturating_add(artwork_min));

        let mut media = if media_expanded {
            self.media_pane_expanded_width
        } else {
            MEDIA_PANE_COLLAPSED
        };
        let mut artwork = if artwork_visible {
            self.artwork_pane_expanded_width
        } else {
            0
        };
        shrink_pair_to_total(
            &mut media,
            media_min,
            &mut artwork,
            artwork_min,
            maximum_side_total,
        );
        self.media_pane_width = media;
        self.artwork_pane_width = artwork;

        // App padding, the 54px header, and the layout gaps surrounding the
        // two vertical workspace regions consume 91px.
        let vertical_chrome = 91;
        let available_height = window_height.saturating_sub(vertical_chrome);
        let activity_maximum = available_height
            .saturating_sub(MAIN_WORKSPACE_MIN_HEIGHT + SPLITTER_HIT_AREA)
            .max(ACTIVITY_PANE_MIN);
        self.activity_pane_height = self
            .activity_pane_height
            .clamp(ACTIVITY_PANE_MIN, activity_maximum);
        let main_height =
            available_height.saturating_sub(self.activity_pane_height + SPLITTER_HIT_AREA);
        let candidate_maximum = main_height
            .saturating_sub(CANDIDATE_RESULTS_MIN + SPLITTER_HIT_AREA)
            .max(CANDIDATE_FILTER_MIN);
        self.candidate_filter_height = if candidate_filter_expanded {
            self.candidate_filter_expanded_height
                .clamp(CANDIDATE_FILTER_MIN, candidate_maximum)
        } else {
            CANDIDATE_FILTER_COLLAPSED.min(candidate_maximum)
        };
    }

    pub fn resize_region(&mut self, region: &str, requested: u32, bounds: WorkspaceBounds) {
        let window_width = bounds.window_width.max(MIN_WINDOW_WIDTH);
        let window_height = bounds.window_height.max(MIN_WINDOW_HEIGHT);
        let (media_floor, artwork_floor, center_floor) = workspace_horizontal_minima(window_width);
        let available_width = window_width.saturating_sub(38);
        let media_min = if bounds.media_expanded {
            media_floor
        } else {
            MEDIA_PANE_COLLAPSED
        };
        let artwork_min = if bounds.artwork_visible {
            artwork_floor
        } else {
            0
        };
        let maximum_side_total = available_width
            .saturating_sub(center_floor)
            .max(media_min.saturating_add(artwork_min));
        let available_height = window_height.saturating_sub(91);

        match region {
            "media" if bounds.media_expanded => {
                let maximum = maximum_side_total
                    .saturating_sub(self.artwork_pane_width)
                    .clamp(media_floor, MEDIA_PANE_MAX);
                let value = requested.clamp(media_floor, maximum);
                self.media_pane_width = value;
                self.media_pane_expanded_width = value;
            }
            "media" => self.media_pane_width = MEDIA_PANE_COLLAPSED,
            "artwork" if bounds.artwork_visible => {
                let maximum = maximum_side_total
                    .saturating_sub(self.media_pane_width)
                    .clamp(artwork_floor, ARTWORK_PANE_MAX);
                let value = requested.clamp(artwork_floor, maximum);
                self.artwork_pane_width = value;
                self.artwork_pane_expanded_width = value;
            }
            "artwork" => self.artwork_pane_width = 0,
            "candidate-filter" if bounds.candidate_filter_expanded => {
                let main_height =
                    available_height.saturating_sub(self.activity_pane_height + SPLITTER_HIT_AREA);
                let maximum = main_height
                    .saturating_sub(CANDIDATE_RESULTS_MIN + SPLITTER_HIT_AREA)
                    .max(CANDIDATE_FILTER_MIN);
                let value = requested.clamp(CANDIDATE_FILTER_MIN, maximum);
                self.candidate_filter_height = value;
                self.candidate_filter_expanded_height = value;
            }
            "candidate-filter" => {
                self.candidate_filter_height = CANDIDATE_FILTER_COLLAPSED;
            }
            "activity" => {
                let candidate_height = if bounds.candidate_filter_expanded {
                    self.candidate_filter_height
                } else {
                    CANDIDATE_FILTER_COLLAPSED
                };
                let required_main_height = candidate_height
                    .saturating_add(SPLITTER_HIT_AREA)
                    .saturating_add(CANDIDATE_RESULTS_MIN);
                let maximum = available_height
                    .saturating_sub(required_main_height + SPLITTER_HIT_AREA)
                    .max(ACTIVITY_PANE_MIN);
                self.activity_pane_height = requested.clamp(ACTIVITY_PANE_MIN, maximum);
            }
            _ => {}
        }
    }

    /// Clamp the shared Media Library pane for a secondary workspace that does
    /// not have the main window's separate artwork column. The remembered
    /// expanded width is retained when a smaller window temporarily needs to
    /// render the pane at its minimum.
    pub fn clamp_media_for_content(
        &mut self,
        window_width: u32,
        media_expanded: bool,
        content_minimum: u32,
    ) {
        self.media_pane_expanded_width = self
            .media_pane_expanded_width
            .clamp(MEDIA_PANE_MIN, MEDIA_PANE_MAX);
        if !media_expanded {
            self.media_pane_width = MEDIA_PANE_COLLAPSED;
            return;
        }
        let available = window_width
            .max(MIN_WINDOW_WIDTH)
            .saturating_sub(38)
            .saturating_sub(content_minimum);
        let maximum = available.clamp(MEDIA_PANE_MIN, MEDIA_PANE_MAX);
        self.media_pane_width = self.media_pane_expanded_width.min(maximum);
    }

    pub fn resize_media_for_content(
        &mut self,
        requested: u32,
        window_width: u32,
        media_expanded: bool,
        content_minimum: u32,
    ) {
        if media_expanded {
            self.media_pane_expanded_width = requested.clamp(MEDIA_PANE_MIN, MEDIA_PANE_MAX);
        }
        self.clamp_media_for_content(window_width, media_expanded, content_minimum);
    }

    pub fn record_normal_window(&mut self, width: u32, height: u32, maximized: bool) {
        self.maximized = maximized;
        if !maximized && width >= MIN_WINDOW_WIDTH && height >= MIN_WINDOW_HEIGHT {
            self.normal_window_width = width;
            self.normal_window_height = height;
        }
    }
}

fn shrink_pair_to_total(
    first: &mut u32,
    first_minimum: u32,
    second: &mut u32,
    second_minimum: u32,
    maximum_total: u32,
) {
    let total = first.saturating_add(*second);
    if total <= maximum_total {
        return;
    }
    let excess = total - maximum_total;
    let first_slack = first.saturating_sub(first_minimum);
    let second_slack = second.saturating_sub(second_minimum);
    let slack_total = first_slack.saturating_add(second_slack);
    if slack_total == 0 {
        return;
    }
    let first_reduction = excess
        .saturating_mul(first_slack)
        .checked_div(slack_total)
        .unwrap_or(0)
        .min(first_slack);
    *first = first.saturating_sub(first_reduction);
    let remaining = excess.saturating_sub(first_reduction);
    let second_reduction = remaining.min(second_slack);
    *second = second.saturating_sub(second_reduction);
    let still_excess = first.saturating_add(*second).saturating_sub(maximum_total);
    *first = first.saturating_sub(still_excess.min(first.saturating_sub(first_minimum)));
}

pub fn normalize_appearance(value: &str) -> String {
    match value.trim().to_ascii_lowercase().as_str() {
        "default" => "Default",
        "system" => "System",
        "custom" => "Custom",
        "light" => "Light",
        "dark" => "Dark",
        "chalk" => "Chalk",
        _ => "Default",
    }
    .to_string()
}

pub fn config_text() -> Result<String, String> {
    let path = app_layout()?.config_file;
    std::fs::read_to_string(&path)
        .map_err(|error| format!("Unable to read Config v5 {}: {error}", path.display()))
}

pub fn save_config_text(text: &str) -> Result<Config, String> {
    let root = state_root()?;
    let path = app_layout()?.config_file;
    save_config_text_at_path(text, &root, &path)
}

pub fn save_config_text_at_root(text: &str, root: &Path) -> Result<Config, String> {
    let path = default_configuration_directory(root).join("workspace.toml");
    save_config_text_at_path(text, root, &path)
}

pub(crate) fn prepare_config_restore(
    text: &str, root: &Path, path: &Path,
) -> Result<(String, Config), String> {
    let text = config_text_with_configuration_path(text, path)?;
    let config = load_config_text_at_root(&text, root)?;
    validate_operational_config(&config)?;
    Ok((text, config))
}

fn save_config_text_at_path(
    text: &str,
    runtime_root: &Path,
    path: &Path,
) -> Result<Config, String> {
    let text = config_text_with_configuration_path(text, path)?;
    let runtime = load_config_text_at_root(&text, runtime_root)?;
    validate_operational_config(&runtime)?;
    create_configured_runtime_directories(&runtime)?;
    replace_text_file(path, &text, "SPLINED configuration", |candidate| {
        load_config_text_at_root(candidate, runtime_root)
            .and_then(|candidate| validate_operational_config(&candidate))
    })?;
    load_config_at_path(path, runtime_root)
}

fn config_text_with_configuration_path(text: &str, path: &Path) -> Result<String, String> {
    let directory = path.parent().ok_or_else(|| {
        format!(
            "Unable to determine the Configuration Path for {}.",
            path.display()
        )
    })?;
    let mut document: toml::Value = toml::from_str(text)
        .map_err(|error| format!("Unable to parse Config v5 before saving: {error}"))?;
    let table = document
        .as_table_mut()
        .ok_or_else(|| "Config v5 must be a TOML table.".to_string())?;
    if let Some(storage) = crate::storage::Storage::for_config_dir(directory) {
        table.remove("configuration_path");
        table.insert("storage_root".into(), toml::Value::String(crate::portable::display_path(storage?.root())));
        for (section, keys) in [
            ("scan", &["cache_dir", "temporary_cache_dir", "shared_artist_art_dir", "log_dir", "history_dir"][..]),
            ("credentials", &["credential_dir"][..]),
            ("samples", &["sample_dir"][..]),
            ("fanarttv", &["credential_file"][..]),
            ("lastfm", &["credential_file"][..]),
            ("musicbrainz", &["token_file"][..]),
        ] {
            if let Some(values) = table.get_mut(section).and_then(toml::Value::as_table_mut) {
                for key in keys {
                    values.remove(*key);
                }
            }
        }
    } else {
        table.insert(
            "configuration_path".to_string(),
            toml::Value::String(crate::portable::display_path(directory)),
        );
    }
    toml::to_string_pretty(&document)
        .map_err(|error| format!("Unable to serialize Config v5: {error}"))
}

pub fn save_config(config: &Config) -> Result<Config, String> {
    let root = state_root()?;
    let path = app_layout()?.config_file;
    save_config_at_path(config, &root, &path)
}

pub fn save_config_at_root(config: &Config, root: &Path) -> Result<Config, String> {
    let path = default_configuration_directory(root).join("workspace.toml");
    save_config_at_path(config, root, &path)
}

fn save_config_at_path(config: &Config, root: &Path, path: &Path) -> Result<Config, String> {
    let mut portable = config.clone();
    portable.configuration_path = path
        .parent()
        .map(crate::portable::display_path)
        .unwrap_or_else(|| crate::portable::display_path(root));
    portable.library.music_library = portable_path(root, &portable.library.music_library);
    portable.library.various_artist_path =
        portable_path(root, &portable.library.various_artist_path);
    portable.library.soundtracks_path = portable_path(root, &portable.library.soundtracks_path);
    portable.library.curated_compilations_path =
        portable_path(root, &portable.library.curated_compilations_path);
    portable.scan.scan_library_dir = portable_path(root, &portable.scan.scan_library_dir);
    portable.scan.cache_dir = portable_path(root, &portable.scan.cache_dir);
    portable.scan.shared_artist_art_dir = portable_path(root, &portable.scan.shared_artist_art_dir);
    portable.scan.temporary_cache_dir = portable_path(root, &portable.scan.temporary_cache_dir);
    portable.scan.log_dir = portable_path(root, &portable.scan.log_dir);
    portable.credentials.credential_dir = portable_path(root, &portable.credentials.credential_dir);
    let text = toml::to_string_pretty(&portable)
        .map_err(|error| format!("Unable to serialize Config v5: {error}"))?;
    save_config_text_at_path(&text, root, path)
}

/// Save to the installation root established before launch.
pub fn save_config_in_directory(
    config: &Config,
    selected_directory: &Path,
) -> Result<Config, String> {
    let root = state_root()?;
    let current = app_layout()?;
    let selected = crate::storage::Storage::new(selected_directory)?;
    let current_storage = crate::portable::installation_storage()?;
    let same = selected.root() == current_storage.root()
        || selected.root().canonicalize().ok().zip(current_storage.root().canonicalize().ok())
            .is_some_and(|(left, right)| left == right);
    if !same {
        return Err("Choose the desired SPLINED_STORAGE_ROOT before launching SPLINED.".into());
    }
    save_config_at_path(config, &root, &current.config_file)
}

pub fn save_setup_config(config: &Config, storage: &crate::storage::Storage) -> Result<Config, String> {
    crate::portable::validate_setup_storage_root(storage)?;
    let path = storage.path("config_windows").join("workspace.toml");
    save_config_at_path(config, &state_root()?, &path)
}

#[cfg(test)]
fn save_config_in_directory_at(
    config: &Config,
    root: &Path,
    current: &AppLayout,
    selected_directory: &Path,
) -> Result<Config, String> {
    if !selected_directory.is_absolute() {
        return Err(format!(
            "Configuration Path must be an absolute directory: {}",
            selected_directory.display()
        ));
    }
    if selected_directory.exists() && !selected_directory.is_dir() {
        return Err(format!(
            "Configuration Path is not a directory: {}",
            selected_directory.display()
        ));
    }
    std::fs::create_dir_all(selected_directory).map_err(|error| {
        format!(
            "Unable to create Configuration Path {}: {error}",
            selected_directory.display()
        )
    })?;

    let destination = selected_directory.to_path_buf();
    let canonical_destination = selected_directory
        .canonicalize()
        .unwrap_or_else(|_| selected_directory.to_path_buf());
    let current_directory = current
        .config_dir
        .canonicalize()
        .unwrap_or_else(|_| current.config_dir.clone());
    let same_physical_directory = current_directory == canonical_destination;

    let destination_config = destination.join("workspace.toml");
    let destination_ui = destination.join("ui.toml");
    save_config_at_path(config, root, &destination_config)?;

    if current.ui_file.is_file() && current.ui_file != destination_ui {
        let ui_body = std::fs::read_to_string(&current.ui_file).map_err(|error| {
            format!(
                "Unable to read Interface Settings {} before moving them: {error}",
                current.ui_file.display()
            )
        })?;
        replace_text_file(
            &destination_ui,
            &ui_body,
            "SPLINED interface settings",
            |candidate| {
                toml::from_str::<UiPreferences>(candidate)
                    .map(|_| ())
                    .map_err(|error| format!("Invalid staged interface settings: {error}"))
            },
        )?;
    } else if !destination_ui.is_file() {
        let ui_body = toml::to_string_pretty(&UiPreferences::default())
            .map_err(|error| format!("Unable to serialize Interface Settings: {error}"))?;
        replace_text_file(
            &destination_ui,
            &ui_body,
            "SPLINED interface settings",
            |candidate| {
                toml::from_str::<UiPreferences>(candidate)
                    .map(|_| ())
                    .map_err(|error| format!("Invalid staged interface settings: {error}"))
            },
        )?;
    }

    save_configuration_directory_bootstrap(root, &destination)?;
    let activated_directory = configuration_directory_for_root(root)?;
    let activated = AppLayout::from_root_and_config_dir(root.to_path_buf(), activated_directory);
    let activated_config = activated
        .config_file
        .canonicalize()
        .unwrap_or_else(|_| activated.config_file.clone());
    let expected_config = destination_config
        .canonicalize()
        .unwrap_or_else(|_| destination_config.clone());
    if activated_config != expected_config {
        return Err(format!(
            "Configuration Path activation failed; expected {}, got {}.",
            destination_config.display(),
            activated.config_file.display()
        ));
    }
    let verified = load_config_at_path(&activated.config_file, root)?;

    for old_file in [&current.config_file, &current.ui_file] {
        if !same_physical_directory && old_file.is_file() {
            std::fs::remove_file(old_file).map_err(|error| {
                format!(
                    "Configuration Path changed, but the old file could not be removed {}: {error}",
                    old_file.display()
                )
            })?;
        }
    }
    if !same_physical_directory
        && current.config_dir.is_dir()
        && std::fs::read_dir(&current.config_dir)
            .map(|mut entries| entries.next().is_none())
            .unwrap_or(false)
    {
        let _ = std::fs::remove_dir(&current.config_dir);
    }
    Ok(verified)
}

/// Windows setup/settings validation. Parsing protects the complete Config v5
/// schema; this adds the operational path contract required before the GUI may
/// enter its normal workspace.
pub fn validate_operational_config(config: &Config) -> Result<(), String> {
    for (label, value) in [
        ("Music Library", config.library.music_library.as_str()),
        ("SQLite/database directory", config.scan.cache_dir.as_str()),
        (
            "V/A / OST Artist Images directory",
            config.scan.shared_artist_art_dir.as_str(),
        ),
        (
            "Temporary cache directory",
            config.scan.temporary_cache_dir.as_str(),
        ),
        ("Log directory", config.scan.log_dir.as_str()),
        (
            "Credential directory",
            config.credentials.credential_dir.as_str(),
        ),
    ] {
        if value.trim().is_empty() {
            return Err(format!("{label} is required."));
        }
    }

    let library = Path::new(&config.library.music_library);
    if !library.is_dir() {
        return Err(format!(
            "Music Library does not exist or is unavailable: {}",
            library.display()
        ));
    }
    if !config.scan.scan_library_dir.trim().is_empty()
        && !Path::new(&config.scan.scan_library_dir).is_dir()
    {
        return Err(format!(
            "Music Library scan folder does not exist or is unavailable: {}",
            config.scan.scan_library_dir
        ));
    }
    Ok(())
}

fn create_configured_runtime_directories(config: &Config) -> Result<(), String> {
    let mut created = HashSet::new();
    let sample_directory = crate::config::configured_samples_dir(config)
        .to_string_lossy()
        .into_owned();
    let mut directories = vec![
        ("SQLite/database", config.scan.cache_dir.as_str()),
        (
            "V/A / OST Artist Images directory",
            config.scan.shared_artist_art_dir.as_str(),
        ),
        ("temporary cache", config.scan.temporary_cache_dir.as_str()),
        ("log", config.scan.log_dir.as_str()),
        ("credential", config.credentials.credential_dir.as_str()),
    ];
    if config.samples.sample_write {
        directories.push(("sample artwork", sample_directory.as_str()));
    }
    for (label, value) in directories {
        let path = Path::new(value);
        let key = path.to_string_lossy().to_ascii_lowercase();
        if !created.insert(key) {
            continue;
        }
        if path.exists() && !path.is_dir() {
            return Err(format!(
                "Configured {label} path is not a directory: {}",
                path.display()
            ));
        }
        std::fs::create_dir_all(path).map_err(|error| {
            format!(
                "Unable to create configured {label} directory {}: {error}",
                path.display()
            )
        })?;
    }
    Ok(())
}

pub fn ui_preferences_path() -> Result<PathBuf, String> {
    Ok(app_layout()?.ui_file)
}

pub fn load_ui_preferences() -> Result<UiPreferences, String> {
    load_ui_preferences_at_path(&ui_preferences_path()?)
}

fn load_ui_preferences_at_path(path: &Path) -> Result<UiPreferences, String> {
    if !path.is_file() {
        return Ok(UiPreferences::default());
    }
    let body = std::fs::read_to_string(&path).map_err(|error| {
        format!(
            "Unable to read SPLINED interface settings {}: {error}",
            path.display()
        )
    })?;
    let mut preferences: UiPreferences = toml::from_str(&body).map_err(|error| {
        format!(
            "Invalid SPLINED interface settings {}: {error}",
            path.display()
        )
    })?;
    preferences.backup_directory.clear();
    preferences.settings_backup_directory.clear();
    preferences.database_backup_directory.clear();
    preferences.diagnostics_backup_directory.clear();
    Ok(preferences)
}

pub fn save_ui_preferences(preferences: &UiPreferences) -> Result<(), String> {
    save_ui_preferences_at_path(&ui_preferences_path()?, preferences)
}

pub fn save_setup_interface(
    storage: &crate::storage::Storage,
    imported: Option<&toml::Table>,
) -> Result<(), String> {
    let path = storage.path("config_windows").join("ui.toml");
    if let Some(imported) = imported.filter(|fields| !fields.is_empty()) {
        let mut preferences = load_ui_preferences_at_path(&path)?;
        crate::media_classification_settings::apply_interface_import(&mut preferences, imported)?;
        save_ui_preferences_at_path(&path, &preferences)
    } else if !path.exists() {
        save_ui_preferences_at_path(&path, &UiPreferences::default())
    } else {
        Ok(())
    }
}

fn save_ui_preferences_at_path(path: &Path, preferences: &UiPreferences) -> Result<(), String> {
    let mut saved = toml::Value::try_from(preferences)
        .map_err(|error| format!("Unable to serialize SPLINED interface settings: {error}"))?;
    let table = saved.as_table_mut().ok_or("Invalid SPLINED interface settings table")?;
    for key in ["backup_directory", "settings_backup_directory", "database_backup_directory",
                "diagnostics_backup_directory"] {
        table.remove(key);
    }
    let body = toml::to_string_pretty(&saved)
        .map_err(|error| format!("Unable to serialize SPLINED interface settings: {error}"))?;
    replace_text_file(path, &body, "SPLINED interface settings", |candidate| {
        toml::from_str::<UiPreferences>(candidate)
            .map(|_| ())
            .map_err(|error| format!("Invalid staged interface settings: {error}"))
    })
}

fn portable_path(root: &Path, value: &str) -> String {
    let path = Path::new(value.trim());
    if value.trim().is_empty() || !path.is_absolute() {
        return value.trim().to_string();
    }
    path.strip_prefix(root)
        .ok()
        .and_then(Path::to_str)
        .map(|relative| relative.replace('\\', "/"))
        .unwrap_or_else(|| value.trim().to_string())
}

#[cfg(test)]
mod tests {
    #[test]
    fn display_preferences_round_trip_and_upgrade_an_existing_windows_profile() {
        let mut prefs: UiPreferences = toml::from_str("appearance = 'Dark'").unwrap();
        assert_eq!(prefs.display, DisplayPreferences::default());
        prefs.appearance = normalize_appearance("custom");
        prefs.display.display_profile = 2;
        prefs.display.library_color = [50, 210, 130];
        prefs.display.custom_frame = true;
        prefs.display.launch_mode = 1;
        let saved = toml::to_string_pretty(&prefs).unwrap();
        assert_eq!(toml::from_str::<UiPreferences>(&saved).unwrap(), prefs);
    }

    use super::*;
    use tempfile::TempDir;

    #[test]
    fn setup_saves_selected_root_without_touching_legacy_or_existing_ui() {
        let fixture = TempDir::new().unwrap();
        let selected = crate::storage::Storage::new(fixture.path().join("v4_common")).unwrap();
        let old = fixture.path().join("_common");
        std::fs::create_dir_all(&old).unwrap();
        let old_file = old.join("workspace.toml");
        std::fs::write(&old_file, "legacy owner file").unwrap();
        let mut config = test_config(fixture.path());
        config.scan.cache_dir = old.display().to_string();
        let saved = save_setup_config(&config, &selected).unwrap();
        assert_eq!(saved.storage().unwrap(), selected);
        assert_eq!(Path::new(&saved.scan.cache_dir), selected.path("sqlite"));
        let target = selected.path("config_windows");
        save_setup_interface(&selected, None).unwrap();
        let path = target.join("ui.toml");
        std::fs::write(&path, "display_scale_percent = 110\n").unwrap();
        save_setup_interface(&selected, None).unwrap();
        assert_eq!(std::fs::read_to_string(path).unwrap(), "display_scale_percent = 110\n");
        assert_eq!(std::fs::read_to_string(old_file).unwrap(), "legacy owner file");
        assert!(!selected.path("sqlite").join(crate::media_database::DB_NAME).exists());
    }

    #[test]
    fn shared_root_keeps_sqlite_and_working_directories_at_the_selected_locations() {
        use crate::portable::display_path;
        let launcher = TempDir::new().unwrap();
        let share = TempDir::new().unwrap();
        let storage = crate::storage::Storage::new(share.path().join("v4_common")).unwrap();
        let local = launcher.path().join("v4_common/_db/sqlite");
        let credentials = launcher.path().join("Provider files");
        let scratch = launcher.path().join("Scratch");
        // Store music outside the mock launcher so it resolves identically for
        // the workspace and for a second process opening Local Matches.
        let mut config = test_config(share.path());
        config.windows_directories.database = display_path(&local);
        config.windows_directories.credentials = display_path(&credentials);
        config.windows_directories.temporary_cache = display_path(&scratch);
        config.windows_directories.logs = display_path(&launcher.path().join("Run logs"));
        config.apply_storage(&storage);

        let file = storage.path("config_windows").join("workspace.toml");
        save_config_at_path(&config, launcher.path(), &file).unwrap();
        let loaded = load_config_at_path(&file, launcher.path()).unwrap();
        let runtime = loaded.storage().unwrap();
        assert_eq!(loaded.windows_directories, config.windows_directories);
        assert_eq!(Path::new(&loaded.scan.cache_dir), local);
        assert_eq!(runtime.path("artist_art"), storage.path("artist_art"));
        assert_eq!(runtime.path("active_thumbs"), storage.path("active_thumbs"));
        assert_eq!(runtime.path("artist_search"), scratch.join("artist_search"));
        assert_eq!(runtime.path("sqlite_run"), launcher.path().join("Run logs/run"));
        assert_eq!(Path::new(&loaded.musicbrainz.token_file), credentials.join("musicbrainz.json"));
        assert_eq!(Path::new(&loaded.fanarttv.credential_file), credentials.join("fanarttv.json"));
        assert_eq!(Path::new(&loaded.lastfm.credential_file), credentials.join("lastfm.json"));
        assert!(scratch.is_dir() && credentials.is_dir());
        std::fs::write(credentials.join("navidrome.json"), "{}").unwrap();
        assert_eq!(runtime.thumbnail_cache(), storage.path("navidrome"));

        crate::media_database::media_snapshot_for_setup(&loaded).unwrap();
        assert!(local.join("workspace-v4.sqlite").is_file());
        let queue = crate::embed_queue::local_queue_path(&loaded).unwrap();
        assert_eq!(queue, local.join("workspace-v4.sqlite"));
        let _lock = crate::embed_queue::lock_worker(&queue).unwrap();
        assert!(crate::embed_queue::list(&queue).unwrap().is_empty());
        assert!(queue.is_file());
        let review = crate::review_storage::Storage::new(storage.root()).unwrap().with_workspace().unwrap();
        let setup = crate::library::Setup::load(&review).unwrap();
        assert_eq!(setup.music, share.path().join("music"));
        let db = crate::library::open(&review, &setup).unwrap();
        let db_path: String = db.query_row("SELECT file FROM pragma_database_list WHERE name='main'", [], |r| r.get(0)).unwrap();
        assert_eq!(Path::new(&db_path), queue);
        assert_eq!(std::fs::read_dir(&local).unwrap().flatten().filter(|f| f.path().extension().is_some_and(|e| e == "sqlite")).count(), 1);
        assert!(!storage.path("sqlite").exists());
        assert!(!storage.path("credentials_windows").exists());
        assert!(!storage.path("tmp").exists());
    }

    fn test_config(root: &Path) -> Config {
        let library = root.join("music");
        std::fs::create_dir_all(&library).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.scan_library_dir = config.library.music_library.clone();
        config.scan.cache_dir = root.join("database").to_string_lossy().into_owned();
        config.scan.shared_artist_art_dir = root.join("artist-art").to_string_lossy().into_owned();
        config.scan.temporary_cache_dir = root.join("temporary").to_string_lossy().into_owned();
        config.scan.log_dir = root.join("logs").to_string_lossy().into_owned();
        config.credentials.credential_dir = root.join("credentials").to_string_lossy().into_owned();
        config
    }

    #[test]
    fn external_paths_remain_absolute_and_state_paths_become_portable() {
        let root = Path::new(r"C:\Portable\SPLINED");
        assert_eq!(
            portable_path(root, r"C:\Portable\SPLINED\credentials"),
            "credentials"
        );
        assert_eq!(portable_path(root, r"\\server\music"), r"\\server\music");
    }

    #[test]
    fn config_text_validation_rejects_wrong_schema_before_write() {
        assert!(crate::config::parse_config("config_version = 999").is_err());
    }


    #[test]
    fn clean_root_stays_empty_until_explicit_save() {
        let parent = TempDir::new().unwrap();
        let root = parent.path().join("clean-portable");
        let error = crate::config::load_config_at_root(&root).unwrap_err();
        assert!(error.contains("Config v5 was not found"));
        assert!(!root.exists());
        assert!(!root.join("data").exists());
        assert!(!root.join("_cache").exists());
        assert!(!root.join("docker_builds").exists());
    }

    #[test]
    fn explicit_save_creates_only_configured_runtime_directories() {
        let root = TempDir::new().unwrap();
        let library = root.path().join("music");
        std::fs::create_dir(&library).unwrap();
        let mut config = Config::default();
        config.library.music_library = library.to_string_lossy().into_owned();
        config.scan.scan_library_dir = config.library.music_library.clone();
        config.scan.cache_dir = root.path().join("database").to_string_lossy().into_owned();
        config.scan.temporary_cache_dir =
            root.path().join("temporary").to_string_lossy().into_owned();
        config.scan.log_dir = root.path().join("logs").to_string_lossy().into_owned();
        config.credentials.credential_dir = root
            .path()
            .join("private-credentials")
            .to_string_lossy()
            .into_owned();

        let saved = save_config_at_root(&config, root.path()).unwrap();

        assert!(root.path().join("workspace.toml").is_file());
        assert!(Path::new(&saved.scan.cache_dir).is_dir());
        assert!(Path::new(&saved.scan.temporary_cache_dir).is_dir());
        assert!(Path::new(&saved.scan.log_dir).is_dir());
        assert!(Path::new(&saved.credentials.credential_dir).is_dir());
        assert!(!root.path().join("docker_builds").exists());
        assert!(!root.path().join("_cache").exists());
    }

    #[test]
    fn configuration_relocation_moves_config_and_ui_from_portable_root() {
        let temp = TempDir::new().unwrap();
        let root = temp.path().join("install");
        std::fs::create_dir_all(&root).unwrap();
        let config = test_config(&root);
        save_config_at_root(&config, &root).unwrap();
        let current = AppLayout::from_root(root.clone());
        std::fs::write(
            &current.ui_file,
            toml::to_string_pretty(&UiPreferences::default()).unwrap(),
        )
        .unwrap();
        let destination = temp.path().join("relocated-config");

        let saved = save_config_in_directory_at(&config, &root, &current, &destination).unwrap();

        assert!(destination.join("workspace.toml").is_file());
        assert!(destination.join("ui.toml").is_file());
        assert!(
            !root
                .join("credentials")
                .join("media-state-classification.json")
                .exists()
        );
        assert!(!current.config_file.exists());
        assert!(!current.ui_file.exists());
        assert!(current.config_dir.exists());
        assert_eq!(
            configuration_directory_for_root(&root).unwrap(),
            destination
        );
        let body = std::fs::read_to_string(destination.join("workspace.toml")).unwrap();
        let parsed: Config = toml::from_str(&body).unwrap();
        assert_eq!(parsed.configuration_path, destination.to_string_lossy());
        assert_eq!(saved.library.music_library, config.library.music_library);
    }

    #[test]
    fn first_setup_save_creates_tomls_but_no_shared_policy_for_standalone_sqlite() {
        let temp = TempDir::new().unwrap();
        let root = temp.path().join("install");
        std::fs::create_dir_all(&root).unwrap();
        let config = test_config(&root);
        let current = AppLayout::from_root(root.clone());
        let credentials = root.join("credentials");
        std::fs::create_dir_all(&credentials).unwrap();
        let coordination = credentials.join("album-coordination.json");
        std::fs::write(
            &coordination,
            r#"{"server_url":"postgresql://example.test/splined"}"#,
        )
        .unwrap();

        assert!(!current.config_file.exists());
        assert!(!current.ui_file.exists());
        save_config_in_directory_at(&config, &root, &current, &root).unwrap();

        assert!(root.join("workspace.toml").is_file());
        assert!(root.join("ui.toml").is_file());
        assert!(!credentials.join("media-state-classification.json").exists());
        assert_eq!(
            std::fs::read_to_string(coordination).unwrap(),
            r#"{"server_url":"postgresql://example.test/splined"}"#
        );
        assert!(!root.join("configuration-location.toml").exists());
    }

    #[test]
    fn relative_configuration_path_is_rejected_without_touching_existing_files() {
        let temp = TempDir::new().unwrap();
        let root = temp.path().join("install");
        std::fs::create_dir_all(&root).unwrap();
        let config = test_config(&root);
        save_config_at_root(&config, &root).unwrap();
        let current = AppLayout::from_root(root.clone());

        let error =
            save_config_in_directory_at(&config, &root, &current, Path::new("relative-config"))
                .unwrap_err();

        assert!(error.contains("absolute"));
        assert!(current.config_file.is_file());
        assert!(!root.join("configuration-location.toml").exists());
    }

    #[test]
    fn external_absolute_and_unc_paths_are_not_rewritten() {
        let root = Path::new(r"C:\Portable\SPLINED");
        assert_eq!(
            portable_path(root, r"E:\SPLINED Database"),
            r"E:\SPLINED Database"
        );
        assert_eq!(
            portable_path(root, r"\\server\share\credentials"),
            r"\\server\share\credentials"
        );
    }

    #[test]
    fn legacy_eight_value_adjustment_preset_loads_with_new_controls_off() {
        let preset: AdjustmentPreset = toml::from_str(
            "name = 'Legacy'\nvalues = [2, 4, 0, 10, -5, -1, -6, 0]\nsaved = true\n",
        )
        .unwrap();
        assert_eq!(preset.values, [2, 4, 0, 10, -5, -1, -6, 0, 0, 0, 0]);
        assert_eq!(preset.tint_color, "#FFB36B");
    }

    #[test]
    fn mature_interface_preferences_round_trip_without_a_second_authority() {
        let mut preferences = UiPreferences {
            appearance: "Light".to_string(),
            status_bar_intensity: "Mild".to_string(),
            status_bar_position: "Bottom".to_string(),
            status_bar_size: "Large".to_string(),
            workspace_mode: 2,
            library_view: "folders".to_string(),
            status_filters: vec!["Unprocessed".to_string(), "Incomplete".to_string()],
            show_tracks: true,
            media_selector_expanded: false,
            candidate_filter_expanded: false,
            media_filter_locked: true,
            candidate_filter_locked: true,
            animate_webp_preview: true,
            artwork_editing_expanded: true,
            show_artwork: true,
            hover_enabled: true,
            upscale_preview_only: false,
            artist_filter: "Beyoncé".to_string(),
            album_filter: "Renaissance".to_string(),
            candidate_included_types: vec!["FrontCover".to_string()],
            candidate_excluded_types: vec!["BackCover".to_string()],
            primary_adjustments: vec![
                "Gamma".to_string(),
                "Color".to_string(),
                "Picture".to_string(),
                "Sharpen".to_string(),
                "Contrast".to_string(),
            ],
            media_pane_width: 388,
            media_pane_expanded_width: 388,
            artwork_pane_width: 412,
            artwork_pane_expanded_width: 412,
            candidate_filter_height: 310,
            candidate_filter_expanded_height: 310,
            activity_pane_height: 166,
            window_maximized: true,
            ..UiPreferences::default()
        };
        preferences.adjustment_presets[2].name = "Warm Artwork".to_string();
        preferences.adjustment_presets[2].values = [6, 2, 1, -3, 4, 5, -2, 16, 0, 0, 0];
        preferences.adjustment_presets[2].tint_color = "#F46D92".to_string();
        preferences.adjustment_presets[2].saved = true;
        preferences.banner_theme_baseline_styles = preferences.banner_theme_styles.clone();
        preferences.album_frame_theme_baseline_styles =
            preferences.album_frame_theme_styles.clone();
        preferences.banner_theme_styles[0].background = "#123ABC".to_string();
        preferences.banner_theme_styles[0].name = "COMPILED".to_string();
        preferences.banner_sync_frame_letters = true;
        preferences.banner_random_harmony = true;
        preferences.wheel_hue_shift_degrees = 72;
        preferences.wheel_brightness_percent = 125;
        preferences.album_frame_theme_styles[0].color = "#24AABB".to_string();
        let text = toml::to_string(&preferences).unwrap();
        let restored: UiPreferences = toml::from_str(&text).unwrap();
        assert_eq!(restored, preferences);
    }

    #[test]
    fn new_interface_defaults_candidate_filter_collapsed() {
        assert!(!UiPreferences::default().candidate_filter_expanded);
    }

    #[test]
    fn workspace_modes_restore_only_pages_present_in_the_native_ui() {
        assert_eq!(normalize_workspace_mode(0), 0);
        assert_eq!(normalize_workspace_mode(1), 2);
        assert_eq!(normalize_workspace_mode(2), 2);
        assert_eq!(normalize_workspace_mode(3), 3);
        assert_eq!(normalize_workspace_mode(9), 0);
    }

    #[test]
    fn older_ui_toml_receives_resizable_workspace_defaults() {
        let mut restored: UiPreferences = toml::from_str(
            r#"
library_view = "albums"
window_width = 1200
window_height = 700
"#,
        )
        .unwrap();
        let defaults = UiPreferences::default();
        assert_eq!(restored.workspace_layout_revision, 0);
        assert_eq!(restored.media_pane_width, defaults.media_pane_width);
        assert_eq!(
            restored.artwork_pane_expanded_width,
            defaults.artwork_pane_expanded_width
        );
        assert_eq!(
            restored.candidate_filter_height,
            defaults.candidate_filter_height
        );
        assert_eq!(restored.appearance, "Default");
        assert!(!restored.media_filter_locked);
        assert!(!restored.candidate_filter_locked);
        assert!(!restored.animate_webp_preview);
        assert_eq!(restored.workspace_mode, 0);
        assert!(!restored.window_maximized);
        assert!(restored.migrate_workspace_layout());
        assert_eq!(
            restored.workspace_layout_revision,
            CURRENT_WORKSPACE_LAYOUT_REVISION
        );
        assert!(restored.media_selector_expanded);
        assert_eq!(restored.primary_adjustments.len(), 11);
        assert!(!restored.migrate_workspace_layout());
    }

    #[test]
    fn legacy_banner_palette_gains_override_without_losing_saved_colors() {
        let mut legacy = default_banner_theme_styles();
        legacy.pop();
        legacy[0].background = "#123ABC".to_string();

        let normalized = normalize_banner_theme_styles(&legacy);

        assert_eq!(normalized.len(), 6);
        assert_eq!(normalized[0].background, "#123ABC");
        let override_style = normalized
            .iter()
            .find(|style| style.key == "override")
            .expect("override banner style");
        assert_eq!(override_style.name, "OVERRIDE");
        assert_eq!(override_style.background, "#D3D3D3");
        assert_eq!(override_style.frame, "#FFFFFF");
        assert_eq!(override_style.letters, "#FF344F");
    }

    #[test]
    fn legacy_shared_backup_preferences_migrate_without_losing_existing_values() {
        let mut restored: UiPreferences = toml::from_str(
            r#"
backup_directory = 'E:\legacy-backups'
restore_path = 'E:\legacy-backups\splined-database.sqlite'
backup_selected_type = 'SQLite Database'
backup_schedule = 'Daily'
database_backup_schedule = 'Weekly'
diagnostics_backup_schedule = 'Monthly'
max_settings_backup_files = '9'
max_database_backup_files = '7'
max_diagnostic_backup_files = '0'
"#,
        )
        .unwrap();

        assert_eq!(restored.backup_preferences_revision, 0);
        assert!(restored.migrate_backup_preferences());
        assert_eq!(
            restored.backup_preferences_revision,
            CURRENT_BACKUP_PREFERENCES_REVISION
        );
        assert_eq!(restored.backup_selected_type, "Backup SQLite Database");
        assert_eq!(restored.restore_selected_type, "Restore Saved Settings");
        assert_eq!(restored.settings_backup_directory, r"E:\legacy-backups");
        assert_eq!(restored.database_backup_directory, r"E:\legacy-backups");
        assert_eq!(restored.diagnostics_backup_directory, r"E:\legacy-backups");
        assert_eq!(restored.backup_schedule, "Daily");
        assert_eq!(restored.database_backup_schedule, "Weekly");
        assert_eq!(restored.diagnostics_backup_schedule, "Monthly");
        assert_eq!(restored.max_settings_backup_files, "9");
        assert_eq!(restored.max_database_backup_files, "7");
        assert_eq!(restored.max_diagnostic_backup_files, "0");
        assert!(!restored.migrate_backup_preferences());
    }

    #[test]
    fn three_independent_backup_preferences_round_trip() {
        let preferences = UiPreferences {
            settings_backup_directory: r"E:\state\settings".to_string(),
            database_backup_directory: r"E:\state\sqlite".to_string(),
            diagnostics_backup_directory: r"E:\state\diagnostics".to_string(),
            backup_schedule: "Daily".to_string(),
            database_backup_schedule: "Weekly".to_string(),
            diagnostics_backup_schedule: "Monthly".to_string(),
            max_settings_backup_files: "1".to_string(),
            max_database_backup_files: "2".to_string(),
            max_diagnostic_backup_files: "3".to_string(),
            settings_restore_path: r"E:\state\settings\one.spl".to_string(),
            ..UiPreferences::default()
        };
        let serialized = toml::to_string(&preferences).unwrap();
        let restored: UiPreferences = toml::from_str(&serialized).unwrap();
        assert_eq!(restored, preferences);
    }

    #[test]
    fn numbered_workspace_migration_replaces_only_obsolete_geometry() {
        let mut restored: UiPreferences = toml::from_str(
            r#"
appearance = "Dark"
library_view = "folders"
artist_filter = "Blue Merle"
media_pane_width = 320
media_pane_expanded_width = 320
artwork_pane_width = 720
artwork_pane_expanded_width = 720
candidate_filter_height = 983
candidate_filter_expanded_height = 983
activity_pane_height = 150
window_width = 2732
window_height = 1977
"#,
        )
        .unwrap();
        assert!(restored.migrate_workspace_layout());
        let defaults = UiPreferences::default();
        assert_eq!(restored.media_pane_width, defaults.media_pane_width);
        assert_eq!(restored.artwork_pane_width, defaults.artwork_pane_width);
        assert_eq!(restored.activity_pane_height, defaults.activity_pane_height);
        assert_eq!(restored.window_width, 2732);
        assert_eq!(restored.window_height, 1977);
        assert_eq!(restored.appearance, "Dark");
        assert_eq!(restored.library_view, "folders");
        assert_eq!(restored.artist_filter, "Blue Merle");
    }

    #[test]
    fn invalid_saved_geometry_is_clamped_to_usable_panes() {
        let preferences = UiPreferences {
            media_pane_width: 0,
            media_pane_expanded_width: 0,
            artwork_pane_width: u32::MAX,
            artwork_pane_expanded_width: u32::MAX,
            candidate_filter_height: u32::MAX,
            candidate_filter_expanded_height: u32::MAX,
            activity_pane_height: u32::MAX,
            ..UiPreferences::default()
        };
        let mut layout = WorkspaceLayout::from_preferences(&preferences);
        layout.clamp_for_window(960, 640, true, true, true);
        let (media_floor, artwork_floor, center_floor) = workspace_horizontal_minima(960);
        assert!(layout.media_pane_width >= media_floor);
        assert!(layout.artwork_pane_width >= artwork_floor);
        assert!(layout.media_pane_width + layout.artwork_pane_width <= 960 - 38 - center_floor);
        assert!(layout.activity_pane_height >= ACTIVITY_PANE_MIN);
        assert!(layout.candidate_filter_height >= CANDIDATE_FILTER_MIN);
        let usable_height = 640 - 91;
        let main_height = usable_height - layout.activity_pane_height - SPLITTER_HIT_AREA;
        assert!(
            main_height - layout.candidate_filter_height - SPLITTER_HIT_AREA
                >= CANDIDATE_RESULTS_MIN
        );
    }

    #[test]
    fn reference_display_sizes_keep_main_and_upscale_workspaces_usable() {
        let reference_viewports = [
            (2732, 2048),
            (2208, 1242),
            (2048, 1536),
            (1920, 1080),
            (1440, 900),
            (1334, 750),
            (1280, 1024),
            (1280, 800),
            (1136, 640),
            (1024, 768),
        ];

        for (width, height) in reference_viewports {
            let preferences = UiPreferences {
                media_pane_width: 900,
                media_pane_expanded_width: 900,
                artwork_pane_width: 1600,
                artwork_pane_expanded_width: 1600,
                candidate_filter_height: 900,
                candidate_filter_expanded_height: 900,
                activity_pane_height: 900,
                ..UiPreferences::default()
            };
            let mut main = WorkspaceLayout::from_preferences(&preferences);
            main.clamp_for_window(width, height, true, true, true);

            let available_width = width.saturating_sub(38);
            let (media_floor, artwork_floor, center_floor) = workspace_horizontal_minima(width);
            assert!(main.media_pane_width >= media_floor, "{width}x{height}");
            assert!(main.artwork_pane_width >= artwork_floor, "{width}x{height}");
            assert!(
                main.media_pane_width + main.artwork_pane_width
                    <= available_width.saturating_sub(center_floor),
                "{width}x{height}"
            );

            let available_height = height.saturating_sub(91);
            let main_height =
                available_height.saturating_sub(main.activity_pane_height + SPLITTER_HIT_AREA);
            assert!(
                main_height.saturating_sub(main.candidate_filter_height + SPLITTER_HIT_AREA)
                    >= CANDIDATE_RESULTS_MIN,
                "{width}x{height}"
            );

            let mut upscale = WorkspaceLayout::from_preferences(&preferences);
            upscale.clamp_media_for_content(width, true, 650);
            assert!(
                upscale.media_pane_width >= MEDIA_PANE_MIN,
                "{width}x{height}"
            );
            assert!(
                width
                    .saturating_sub(38)
                    .saturating_sub(upscale.media_pane_width)
                    >= 650,
                "{width}x{height}"
            );
        }
    }

    #[test]
    fn collapsed_panes_reclaim_space_and_restore_expanded_widths() {
        assert_eq!(MEDIA_PANE_COLLAPSED, 0);
        let preferences = UiPreferences {
            media_pane_width: 410,
            media_pane_expanded_width: 410,
            artwork_pane_width: 430,
            artwork_pane_expanded_width: 430,
            candidate_filter_height: 320,
            candidate_filter_expanded_height: 320,
            ..UiPreferences::default()
        };
        let mut layout = WorkspaceLayout::from_preferences(&preferences);
        layout.clamp_for_window(1600, 1000, false, false, false);
        assert_eq!(layout.media_pane_width, MEDIA_PANE_COLLAPSED);
        assert_eq!(layout.artwork_pane_width, 0);
        assert_eq!(layout.candidate_filter_height, CANDIDATE_FILTER_COLLAPSED);
        assert_eq!(layout.media_pane_expanded_width, 410);
        assert_eq!(layout.artwork_pane_expanded_width, 430);
        assert_eq!(layout.candidate_filter_expanded_height, 320);

        layout.clamp_for_window(1600, 1000, true, true, true);
        assert_eq!(layout.media_pane_width, 410);
        assert_eq!(layout.artwork_pane_width, 430);
        assert_eq!(layout.candidate_filter_height, 320);
    }

    #[test]
    fn media_expansion_recovers_from_invalid_collapsed_geometry() {
        let preferences = UiPreferences {
            media_pane_width: 0,
            media_pane_expanded_width: 0,
            ..UiPreferences::default()
        };
        let mut layout = WorkspaceLayout::from_preferences(&preferences);

        layout.clamp_for_window(1280, 720, false, true, true);
        assert_eq!(layout.media_pane_width, MEDIA_PANE_COLLAPSED);

        layout.clamp_for_window(1280, 720, true, true, true);
        assert_eq!(layout.media_pane_width, MEDIA_PANE_MIN);
        assert_eq!(layout.media_pane_expanded_width, MEDIA_PANE_MIN);
    }

    #[test]
    fn secondary_workspace_uses_the_shared_media_width_without_clipping_content() {
        let preferences = UiPreferences {
            media_pane_width: 520,
            media_pane_expanded_width: 520,
            ..UiPreferences::default()
        };
        let mut layout = WorkspaceLayout::from_preferences(&preferences);

        layout.clamp_media_for_content(960, true, 650);
        assert_eq!(layout.media_pane_width, 272);
        assert_eq!(layout.media_pane_expanded_width, 520);

        layout.resize_media_for_content(300, 1680, true, 650);
        assert_eq!(layout.media_pane_width, 300);
        assert_eq!(layout.media_pane_expanded_width, 300);

        layout.clamp_media_for_content(1680, false, 650);
        assert_eq!(layout.media_pane_width, MEDIA_PANE_COLLAPSED);
        assert_eq!(layout.media_pane_expanded_width, 300);
    }

    #[test]
    fn resizing_updates_only_the_requested_expanded_dimension() {
        let mut layout = WorkspaceLayout::from_preferences(&UiPreferences::default());
        let artwork_before = layout.artwork_pane_expanded_width;
        let bounds = WorkspaceBounds {
            window_width: 1600,
            window_height: 900,
            media_expanded: true,
            artwork_visible: true,
            candidate_filter_expanded: true,
        };
        layout.resize_region("media", 444, bounds);
        assert_eq!(layout.media_pane_width, 444);
        assert_eq!(layout.media_pane_expanded_width, 444);
        assert_eq!(layout.artwork_pane_expanded_width, artwork_before);

        layout.resize_region("artwork", 470, bounds);
        layout.resize_region("candidate-filter", 305, bounds);
        layout.resize_region("activity", 165, bounds);
        assert_eq!(layout.artwork_pane_width, 470);
        assert_eq!(layout.artwork_pane_expanded_width, 470);
        assert_eq!(layout.candidate_filter_height, 305);
        assert_eq!(layout.candidate_filter_expanded_height, 305);
        assert_eq!(layout.activity_pane_height, 165);

        let media_before_collapse = layout.media_pane_expanded_width;
        layout.resize_region(
            "media",
            555,
            WorkspaceBounds {
                media_expanded: false,
                ..bounds
            },
        );
        assert_eq!(layout.media_pane_width, MEDIA_PANE_COLLAPSED);
        assert_eq!(layout.media_pane_expanded_width, media_before_collapse);
    }

    #[test]
    fn splitter_drag_does_not_resize_a_different_pane() {
        let mut layout = WorkspaceLayout::from_preferences(&UiPreferences::default());
        let bounds = WorkspaceBounds {
            window_width: 1920,
            window_height: 1009,
            media_expanded: true,
            artwork_visible: true,
            candidate_filter_expanded: true,
        };
        layout.clamp_for_window(
            bounds.window_width,
            bounds.window_height,
            bounds.media_expanded,
            bounds.artwork_visible,
            bounds.candidate_filter_expanded,
        );

        let candidate_before = layout.candidate_filter_height;
        layout.resize_region("activity", 420, bounds);
        assert_eq!(layout.candidate_filter_height, candidate_before);

        let activity_before = layout.activity_pane_height;
        layout.resize_region("candidate-filter", 280, bounds);
        assert_eq!(layout.activity_pane_height, activity_before);

        let artwork_before = layout.artwork_pane_width;
        layout.resize_region("media", 500, bounds);
        assert_eq!(layout.artwork_pane_width, artwork_before);

        let media_before = layout.media_pane_width;
        layout.resize_region("artwork", 600, bounds);
        assert_eq!(layout.media_pane_width, media_before);
    }

    #[test]
    fn maximized_state_preserves_the_last_normal_window_size() {
        let mut layout = WorkspaceLayout::from_preferences(&UiPreferences::default());
        layout.record_normal_window(1280, 720, false);
        layout.record_normal_window(2560, 1440, true);
        assert_eq!(layout.normal_window_width, 1280);
        assert_eq!(layout.normal_window_height, 720);
        assert!(layout.maximized);
        assert_eq!(normalize_appearance("light"), "Light");
        assert_eq!(normalize_appearance("chalk"), "Chalk");
        assert_eq!(normalize_appearance("system"), "System");
        assert_eq!(normalize_appearance("anything else"), "Default");
    }
}
