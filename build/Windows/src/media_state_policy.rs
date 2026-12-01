//! Shared Artist and Album file-list state classification.
//!
//! Standalone and SQLite-only installations load the local
//! `media-state-classification.json`. A PostgreSQL configuration does not
//! supersede that local authority until Windows has successfully authorized
//! the connection and validated its policy snapshot. The validated PostgreSQL
//! policy then activates in memory without reading or writing a local mirror.

use serde::{Deserialize, Serialize};
use sqlx::{PgPool, Row};
use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicI64, AtomicU64, Ordering};
use std::sync::{LazyLock, RwLock};

const DEFAULT_POLICY: &str = include_str!("../../../schema/media-state-classification.json");
pub const POLICY_ENV: &str = "SPLINED_MEDIA_STATE_POLICY";
pub const POLICY_FILENAME: &str = "media-state-classification.json";
const CURRENT_POLICY_ID: &str = "splined-media-state-v2";
const LEGACY_POLICY_ID: &str = "splined-media-state-v1";
pub const DEFAULT_RED_STATUS: &str = "defaultRed";

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct MediaStatePolicy {
    pub schema_version: u32,
    pub policy_id: String,
    pub colors: BTreeMap<String, String>,
    pub light_colors: BTreeMap<String, String>,
    pub ui_status_colors: BTreeMap<String, String>,
    pub database_monitor: DatabaseMonitorPolicy,
    pub artist: RankedPolicy,
    pub album: AlbumPolicy,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct DatabaseMonitorPolicy {
    pub poll_seconds: u64,
    pub backends: BTreeMap<String, String>,
    pub states: BTreeMap<String, DatabaseMonitorState>,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct DatabaseMonitorState {
    pub label: String,
    pub color: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DatabaseMonitorPresentation {
    pub backend: String,
    pub health: String,
    pub text: String,
    pub description: String,
    pub color_name: String,
    pub color: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PostgresPolicySnapshot {
    pub policy_json: String,
    pub revision: i64,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct RankedPolicy {
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub description: String,
    pub ranked_states: Vec<StateRule>,
    #[serde(default)]
    pub forbidden_name_colors: Vec<String>,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct AlbumPolicy {
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub description: String,
    pub ranked_name_states: Vec<StateRule>,
    pub status_dots: Vec<StatusDotRule>,
    pub card_frames: Vec<CardFrameRule>,
    #[serde(default)]
    pub forbidden_name_colors: Vec<String>,
    pub red_definition: String,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct StatusDotRule {
    pub condition: String,
    pub label: String,
    pub color: String,
    #[serde(default)]
    pub auxiliary: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct CardFrameRule {
    pub condition: String,
    pub colors: Vec<String>,
    pub label: String,
    pub detail: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub banner: Option<String>,
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub grayscale_thumbnail: bool,
}

#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub struct StateRule {
    pub condition: String,
    pub key: String,
    pub ui_status_key: String,
    pub label: String,
    pub color: String,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct MediaStateClassification {
    pub key: String,
    pub ui_status_key: String,
    pub label: String,
    pub color_name: String,
    pub color: String,
}

static POLICY: LazyLock<RwLock<MediaStatePolicy>> = LazyLock::new(|| RwLock::new(load_policy()));
static EMBEDDED_POLICY: LazyLock<MediaStatePolicy> = LazyLock::new(|| {
    parse_policy(DEFAULT_POLICY).expect("repository media-state policy seed must be valid")
});
static POLICY_GENERATION: AtomicU64 = AtomicU64::new(0);
static ACTIVE_POSTGRES_REVISION: AtomicI64 = AtomicI64::new(0);

pub fn policy() -> MediaStatePolicy {
    POLICY.read().expect("media-state policy lock").clone()
}

pub fn classify_artist(conditions: &[&str]) -> MediaStateClassification {
    let policy = POLICY.read().expect("media-state policy lock");
    classify(
        &policy,
        &policy.artist.ranked_states,
        &policy.artist.forbidden_name_colors,
        conditions,
    )
}

pub fn classify_album(conditions: &[&str]) -> MediaStateClassification {
    let policy = POLICY.read().expect("media-state policy lock");
    classify(
        &policy,
        &policy.album.ranked_name_states,
        &policy.album.forbidden_name_colors,
        conditions,
    )
}

pub fn status_color(status_key: &str) -> String {
    let policy = policy();
    let color_name = policy
        .ui_status_colors
        .get(status_key)
        .map(String::as_str)
        .unwrap_or("");
    policy
        .colors
        .get(color_name)
        .cloned()
        .unwrap_or_default()
}

pub fn named_color(color_name: &str) -> String {
    let policy = policy();
    policy
        .colors
        .get(color_name)
        .cloned()
        .unwrap_or_default()
}

pub fn album_card_frame(conditions: &[&str], fallback: bool) -> Option<CardFrameRule> {
    let allowed = fallback.then(crate::comp_report_policy::album_card_frame_conditions);
    policy().album.card_frames.into_iter().find(|rule| {
        conditions.contains(&rule.condition.as_str())
            && allowed.as_ref().is_none_or(|frames| frames.contains(&rule.condition))
    })
}

pub fn database_monitor_presentation(backend: &str, health: &str) -> DatabaseMonitorPresentation {
    let policy = policy();
    let backend = if policy.database_monitor.backends.contains_key(backend) {
        backend
    } else {
        "current"
    };
    let health = if policy.database_monitor.states.contains_key(health) {
        health
    } else {
        "available"
    };
    let state = &policy.database_monitor.states[health];
    let color = policy
        .colors
        .get(&state.color)
        .cloned()
        .expect("database monitor color must be defined");
    DatabaseMonitorPresentation {
        backend: backend.to_string(),
        health: health.to_string(),
        text: policy.database_monitor.backends[backend].clone(),
        description: state.label.clone(),
        color_name: state.color.clone(),
        color,
    }
}

pub fn database_monitor_poll_seconds() -> u64 {
    policy().database_monitor.poll_seconds
}

pub fn album_status_dot(condition: &str) -> Option<StatusDotRule> {
    policy()
        .album
        .status_dots
        .into_iter()
        .find(|rule| rule.condition == condition)
}

pub fn policy_json() -> String {
    editor_json(&POLICY.read().expect("media-state policy lock"))
}

fn editor_json(policy: &MediaStatePolicy) -> String {
    if policy == &*EMBEDDED_POLICY {
        DEFAULT_POLICY.replace("\r\n", "\n")
    } else {
        serde_json::to_string_pretty(policy).expect("media-state policy serializes") + "\n"
    }
}

pub fn policy_generation() -> u64 {
    POLICY_GENERATION.load(Ordering::Acquire)
}

fn set_policy(parsed: MediaStatePolicy) -> Result<(), String> {
    let mut active = POLICY
        .write()
        .map_err(|_| "media-state policy lock is unavailable".to_string())?;
    if *active != parsed {
        *active = parsed;
        POLICY_GENERATION.fetch_add(1, Ordering::Release);
    }
    Ok(())
}

pub fn validate_policy(text: &str) -> Result<(), String> {
    parse_policy(text).map(|_| ())
}

pub fn save_policy(path: &Path, text: &str) -> Result<(), String> {
    let parsed = parse_policy(text)?;
    let canonical = serde_json::to_vec_pretty(&parsed)
        .map_err(|error| format!("unable to serialize media-state policy: {error}"))?;
    crate::safe_write::replace_binary_file(path, &canonical, "media-state policy", |staged| {
        let value = std::fs::read_to_string(staged)
            .map_err(|error| format!("unable to verify media-state policy: {error}"))?;
        parse_policy(&value).map(|_| ())
    })?;
    set_policy(parsed)?;
    ACTIVE_POSTGRES_REVISION.store(0, Ordering::SeqCst);
    Ok(())
}

pub fn activate_policy(text: &str) -> Result<(), String> {
    let parsed = parse_policy(text)?;
    set_policy(parsed)?;
    Ok(())
}

pub fn activate_policy_revision(text: &str, revision: i64) -> Result<(), String> {
    activate_policy(text)?;
    ACTIVE_POSTGRES_REVISION.store(revision.max(0), Ordering::SeqCst);
    Ok(())
}

pub fn active_revision() -> i64 {
    ACTIVE_POSTGRES_REVISION.load(Ordering::SeqCst)
}

pub fn postgres_authority_configured(config: &crate::config::Config) -> bool {
    config.scan.postgres_coordination
}

pub async fn fetch_postgres_policy(pool: &PgPool) -> Result<PostgresPolicySnapshot, String> {
    let row = sqlx::query(
        "SELECT policy::text AS policy_json,revision FROM media_state_classification_policy WHERE singleton=TRUE",
    )
    .fetch_optional(pool)
    .await
    .map_err(|error| format!("PostgreSQL media-state policy is unavailable: {error}"))?
    .ok_or_else(|| "PostgreSQL media-state policy has not been initialized by WebGUI.".to_string())?;
    let raw = row
        .try_get::<String, _>("policy_json")
        .map_err(|error| format!("PostgreSQL media-state policy is unreadable: {error}"))?;
    let parsed = parse_policy(&raw)?;
    let canonical = serde_json::to_string_pretty(&parsed)
        .map_err(|error| format!("PostgreSQL media-state policy cannot be serialized: {error}"))?
        + "\n";
    parse_policy(&canonical)?;
    Ok(PostgresPolicySnapshot {
        policy_json: canonical,
        revision: row.try_get::<i64, _>("revision").map_err(|error| {
            format!("PostgreSQL media-state policy revision is unreadable: {error}")
        })?,
    })
}

pub async fn save_postgres_policy(
    pool: &PgPool,
    text: &str,
) -> Result<PostgresPolicySnapshot, String> {
    let parsed = parse_policy(text)?;
    let canonical_input = serde_json::to_string(&parsed)
        .map_err(|error| format!("Unable to serialize media-state policy: {error}"))?;
    let row = sqlx::query(
        "INSERT INTO media_state_classification_policy(singleton,policy,revision,updated_by) VALUES(TRUE,$1::jsonb,1,'windows-settings') ON CONFLICT(singleton) DO UPDATE SET policy=excluded.policy,revision=media_state_classification_policy.revision+1,updated_at=now(),updated_by=excluded.updated_by RETURNING policy::text AS policy_json,revision",
    )
    .bind(canonical_input)
    .fetch_one(pool)
    .await
    .map_err(|error| format!("Unable to save PostgreSQL media-state policy: {error}"))?;
    let raw = row
        .try_get::<String, _>("policy_json")
        .map_err(|error| format!("Saved PostgreSQL media-state policy is unreadable: {error}"))?;
    let value = serde_json::from_str::<serde_json::Value>(&raw)
        .map_err(|error| format!("Saved PostgreSQL media-state policy JSON is invalid: {error}"))?;
    let canonical = serde_json::to_string_pretty(&value)
        .map_err(|error| format!("Saved PostgreSQL policy cannot be serialized: {error}"))?
        + "\n";
    parse_policy(&canonical)?;
    Ok(PostgresPolicySnapshot {
        policy_json: canonical,
        revision: row
            .try_get::<i64, _>("revision")
            .map_err(|error| format!("Saved PostgreSQL policy revision is unreadable: {error}"))?,
    })
}

pub fn policy_path(config: &crate::config::Config) -> Result<PathBuf, String> {
    let directory = config.credentials.credential_dir.trim();
    if directory.is_empty() {
        return Err(
            "Provider Credential Directory is required for the media-state policy.".to_string(),
        );
    }
    Ok(PathBuf::from(directory).join(POLICY_FILENAME))
}

/// Adopt an existing policy without rewriting it, or create the first policy
/// when Setup saves into an otherwise empty Provider Credential Directory.
pub fn ensure_policy(config: &crate::config::Config) -> Result<PathBuf, String> {
    let path = policy_path(config)?;
    if path.is_file() {
        let text = std::fs::read_to_string(&path).map_err(|error| {
            format!(
                "Unable to read existing media-state policy {}: {error}",
                path.display()
            )
        })?;
        let parsed = parse_policy(&text)?;
        let stored_id = serde_json::from_str::<serde_json::Value>(&text)
            .ok()
            .and_then(|value| {
                value
                    .get("policy_id")
                    .and_then(|id| id.as_str())
                    .map(str::to_string)
            });
        if stored_id.as_deref() == Some(LEGACY_POLICY_ID) {
            save_policy(
                &path,
                &serde_json::to_string_pretty(&parsed)
                    .map_err(|error| format!("Unable to migrate media-state policy: {error}"))?,
            )?;
            return Ok(path);
        }
        set_policy(parsed)?;
        ACTIVE_POSTGRES_REVISION.store(0, Ordering::SeqCst);
        return Ok(path);
    }
    save_policy(&path, &policy_json())?;
    Ok(path)
}

fn classify(
    policy: &MediaStatePolicy,
    rules: &[StateRule],
    forbidden: &[String],
    conditions: &[&str],
) -> MediaStateClassification {
    let evidence = conditions.iter().copied().collect::<HashSet<_>>();
    let Some(rule) = rules
        .iter()
        .find(|rule| rule.condition == "default" || evidence.contains(rule.condition.as_str()))
    else {
        return MediaStateClassification::default();
    };
    assert!(
        !forbidden.iter().any(|value| value == &rule.color),
        "media-state policy selected forbidden name color {}",
        rule.color
    );
    MediaStateClassification {
        key: rule.key.clone(),
        ui_status_key: rule.ui_status_key.clone(),
        label: rule.label.clone(),
        color_name: rule.color.clone(),
        color: policy
            .colors
            .get(&rule.color)
            .cloned()
            .expect("media-state color must be defined"),
    }
}

fn load_policy() -> MediaStatePolicy {
    for path in policy_candidates() {
        match std::fs::read_to_string(&path) {
            Ok(text) => match parse_policy(&text) {
                Ok(value) => return value,
                Err(error) => panic!(
                    "invalid external media-state-classification.json {}: {error}",
                    path.display()
                ),
            },
            Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
            Err(error) => panic!(
                "unable to read external media-state-classification.json {}: {error}",
                path.display()
            ),
        }
    }
    EMBEDDED_POLICY.clone()
}

fn policy_candidates() -> Vec<PathBuf> {
    let mut result = Vec::new();
    if let Some(path) = std::env::var_os(POLICY_ENV).filter(|value| !value.is_empty()) {
        result.push(PathBuf::from(path));
    }
    if let Ok(config) = crate::config::load_config()
        && let Ok(path) = policy_path(&config)
    {
        result.push(path);
    }
    result
}

fn parse_policy(text: &str) -> Result<MediaStatePolicy, String> {
    let mut raw = serde_json::from_str::<serde_json::Value>(text)
        .map_err(|error| format!("invalid media-state policy JSON: {error}"))?;
    let seed: serde_json::Value = serde_json::from_str(DEFAULT_POLICY)
        .map_err(|error| format!("invalid repository media-state policy: {error}"))?;
    let id = raw["policy_id"].as_str();
    if id == Some(LEGACY_POLICY_ID)
        || (id == Some(CURRENT_POLICY_ID) && raw.get("override_presentation").is_some()
            && raw["album"].get("card_frames").is_none())
    {
        raw["policy_id"] = seed["policy_id"].clone();
        raw["artist"] = seed["artist"].clone();
        raw["album"] = seed["album"].clone();
        raw.as_object_mut().unwrap().remove("override_presentation");
        if let Some(statuses) = raw["ui_status_colors"].as_object_mut() {
            statuses.remove("unprocessed");
            statuses.remove(DEFAULT_RED_STATUS);
            if let Some(defaults) = seed["ui_status_colors"].as_object() {
                for key in ["unprocessed", DEFAULT_RED_STATUS] {
                    if let Some(color) = defaults.get(key) {
                        statuses.insert(key.to_string(), color.clone());
                    }
                }
            }
        }
    }
    if raw.get("override_presentation").is_some() {
        return Err("Album frame policy belongs in album.card_frames".to_string());
    }
    let name_defaults = has_name_default_fields(&raw);
    if !name_defaults && has_name_default_fields(&seed) {
        for (scope, key) in [("artist", "ranked_states"), ("album", "ranked_name_states")] {
            if let (Some(rules), Some(default)) = (
                raw[scope][key].as_array_mut(),
                seed[scope][key].as_array().and_then(|rules| rules.last()),
            ) {
                rules.push(default.clone());
            }
        }
        if let Some(statuses) = raw["ui_status_colors"].as_object_mut() {
            for key in ["unprocessed", DEFAULT_RED_STATUS] {
                statuses.insert(key.to_string(), seed["ui_status_colors"][key].clone());
            }
        }
    }
    let value: MediaStatePolicy = serde_json::from_value(raw)
        .map_err(|error| format!("invalid media-state policy JSON: {error}"))?;
    if value.schema_version != 1 {
        return Err(format!(
            "unsupported media-state policy schema {}",
            value.schema_version
        ));
    }
    if value.artist.ranked_states.is_empty() || value.album.ranked_name_states.is_empty() {
        return Err("media-state policy requires Artist and Album rules".to_string());
    }
    validate_colors(&value.colors)?;
    if value.policy_id != CURRENT_POLICY_ID {
        return Err("media-state policy identity is invalid".to_string());
    }
    let name_defaults = name_defaults || has_name_default_fields(&seed);
    for required in ["white", "dark_grey", "orange", "gold", "blue"] {
        if !value
            .artist
            .forbidden_name_colors
            .iter()
            .any(|color| color == required)
        {
            return Err(format!(
                "media-state policy Artist forbidden_name_colors must include {required}"
            ));
        }
    }
    for required in ["white", "blue"] {
        if !value
            .album
            .forbidden_name_colors
            .iter()
            .any(|color| color == required)
        {
            return Err(format!(
                "media-state policy Album forbidden_name_colors must include {required}"
            ));
        }
    }
    for rule in value
        .artist
        .ranked_states
        .iter()
        .chain(value.album.ranked_name_states.iter())
    {
        if rule.condition.trim().is_empty()
            || rule.key.trim().is_empty()
            || rule.ui_status_key.trim().is_empty()
            || rule.label.trim().is_empty()
        {
            return Err("media-state policy contains an incomplete state rule".to_string());
        }
        if !value.colors.contains_key(&rule.color) {
            return Err(format!(
                "media-state policy references unknown color {}",
                rule.color
            ));
        }
    }
    for rule in &value.artist.ranked_states {
        if value
            .artist
            .forbidden_name_colors
            .iter()
            .any(|color| color == &rule.color)
        {
            return Err(format!("Artist names may not use {}", rule.color));
        }
    }
    for rule in &value.album.ranked_name_states {
        if value
            .album
            .forbidden_name_colors
            .iter()
            .any(|color| color == &rule.color)
        {
            return Err(format!("Album names may not use {}", rule.color));
        }
    }
    for (status, color) in &value.ui_status_colors {
        if !value.colors.contains_key(color) {
            return Err(format!(
                "media-state UI status {status} references unknown color {color}"
            ));
        }
    }
    for backend in ["current", "sqlite", "postgres"] {
        if value
            .database_monitor
            .backends
            .get(backend)
            .is_none_or(|label| label.trim().is_empty())
        {
            return Err(format!(
                "media-state policy requires database monitor backend {backend}"
            ));
        }
    }
    if !(30..=3600).contains(&value.database_monitor.poll_seconds) {
        return Err(
            "media-state policy database monitor poll_seconds must be from 30 through 3600"
                .to_string(),
        );
    }
    for health in ["current", "good", "available", "broken"] {
        let Some(state) = value.database_monitor.states.get(health) else {
            return Err(format!(
                "media-state policy requires database monitor state {health}"
            ));
        };
        if state.label.trim().is_empty() || !value.colors.contains_key(&state.color) {
            return Err(format!(
                "media-state policy has an invalid database monitor state {health}"
            ));
        }
    }
    for dot in &value.album.status_dots {
        if dot.condition.trim().is_empty()
            || dot.label.trim().is_empty()
            || !value.colors.contains_key(&dot.color)
        {
            return Err("media-state policy contains an invalid Album status dot".to_string());
        }
    }
    // Validate the owner's exact precedence without replacing user palettes.
    // A configured runtime policy may retain old labels, but cannot reorder
    // Artist names, Album names, or their independent Album status dots.
    let artist_order = [
        ("albums_remaining", "red"),
        ("missing_artist_art", "yellow"),
        ("embedding_issues", "purple"),
        ("all_albums_complete_or_overridden", "green"),
    ];
    if value.artist.ranked_states.len() != artist_order.len() + usize::from(name_defaults)
        || value
            .artist
            .ranked_states
            .iter()
            .zip(artist_order)
            .any(|(rule, (condition, color))| rule.condition != condition || rule.color != color)
    {
        return Err("Artist name-color ranking differs from owner policy".to_string());
    }
    let album_order = [
        ("opposing_override", "dark_grey"),
        ("incomplete_tracks", "red"),
        ("missing_art", "yellow"),
        ("embedding_issues", "purple"),
        ("processed", "orange"),
        ("tracks_complete", "green"),
    ];
    if value.album.ranked_name_states.len() != album_order.len() + usize::from(name_defaults)
        || value
            .album
            .ranked_name_states
            .iter()
            .zip(album_order)
            .any(|(rule, (condition, color))| rule.condition != condition || rule.color != color)
    {
        return Err("Album name-color ranking differs from owner policy".to_string());
    }
    if name_defaults {
        for rules in [&value.artist.ranked_states, &value.album.ranked_name_states] {
            let rule = rules.last().expect("validated NAME rule count");
            if rule.condition != "default" || rule.key != "default"
                || rule.ui_status_key != DEFAULT_RED_STATUS || rule.color != "red"
            {
                return Err("NAME rankings require a final Default Red rule".to_string());
            }
        }
        for (scope, path, rules) in [
            ("artist", "ranked_states", &value.artist.ranked_states),
            ("album", "ranked_name_states", &value.album.ranked_name_states),
        ] {
            let packaged = seed[scope][path].as_array().ok_or("invalid packaged NAME rankings")?;
            if rules.iter().zip(packaged).any(|(rule, expected)| {
                expected["ui_status_key"].as_str() != Some(rule.ui_status_key.as_str())
                    || value.ui_status_colors.get(&rule.ui_status_key) != Some(&rule.color)
            }) {
                return Err("NAME status keys must use the canonical palette mappings".to_string());
            }
        }
        if ["unprocessed", DEFAULT_RED_STATUS].into_iter()
            .any(|key| value.ui_status_colors.get(key).map(String::as_str) != Some("red"))
        {
            return Err("Default Red and Unprocessed palette entries must be red".to_string());
        }
    }
    let dot_order = [
        ("opposing_override", "dark_grey"),
        ("incomplete_tracks", "red"),
        ("missing_art", "yellow"),
        ("embedding_issues", "purple"),
        ("processed", "orange"),
        ("tracks_complete", "green"),
        ("animated_webp", "blue"),
    ];
    if value.album.status_dots.len() != dot_order.len()
        || value
            .album
            .status_dots
            .iter()
            .zip(dot_order)
            .any(|(dot, (condition, color))| dot.condition != condition || dot.color != color)
    {
        return Err("Album status-dot order differs from owner policy".to_string());
    }
    let expected: Vec<CardFrameRule> = serde_json::from_value(seed["album"]["card_frames"].clone())
        .map_err(|error| format!("invalid repository Album frame policy: {error}"))?;
    if value.album.card_frames != expected
        || expected.iter().flat_map(|frame| &frame.colors).any(|color| !value.colors.contains_key(color))
    {
        return Err("Album card frames differ from owner policy".to_string());
    }
    Ok(value)
}

fn has_name_default_fields(value: &serde_json::Value) -> bool {
    value["ui_status_colors"].get("unprocessed").is_some()
        || value["ui_status_colors"].get(DEFAULT_RED_STATUS).is_some()
        || [("artist", "ranked_states"), ("album", "ranked_name_states")]
            .into_iter()
            .any(|(scope, key)| value[scope][key].as_array().is_some_and(|rules| {
                rules.iter().any(|rule| rule["condition"] == "default")
            }))
}

fn validate_colors(colors: &BTreeMap<String, String>) -> Result<(), String> {
    if colors.is_empty() {
        return Err("media-state policy requires named colors".to_string());
    }
    for (name, color) in colors {
        let valid = color.len() == 7
            && color.starts_with('#')
            && color[1..].bytes().all(|value| value.is_ascii_hexdigit());
        if !valid {
            return Err(format!("media-state color {name} must be a #RRGGBB value"));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::TempDir;

    #[test]
    fn approved_artist_album_and_dot_order_rejects_saved_policy_drift() {
        let canonical: serde_json::Value =
            serde_json::from_str(DEFAULT_POLICY).expect("canonical seed JSON");
        for (scope, key, expected_error) in [
            ("artist", "ranked_states", "Artist name-color ranking"),
            ("album", "ranked_name_states", "Album name-color ranking"),
            ("album", "status_dots", "Album status-dot order"),
        ] {
            let mut changed = canonical.clone();
            changed[scope][key]
                .as_array_mut()
                .expect("approved ranked array")
                .swap(0, 1);
            let error = validate_policy(&changed.to_string())
                .expect_err("reordered saved policy must fail");
            assert!(error.contains(expected_error), "{error}");
        }

        // Descriptive labels and hex palette choices are not the rank order.
        let mut customized = canonical;
        customized["colors"]["red"] = serde_json::json!("#ab1234");
        customized["artist"]["ranked_states"][1]["label"] =
            serde_json::json!("Existing local description");
        validate_policy(&customized.to_string())
            .expect("owner-approved rank with custom palette and label must remain valid");
    }

    #[test]
    fn staged_default_red_ranks_last_and_never_creates_dot_evidence() {
        let mut fixture: serde_json::Value = serde_json::from_str(DEFAULT_POLICY).unwrap();
        if !has_name_default_fields(&fixture) {
            fixture["ui_status_colors"]["unprocessed"] = serde_json::json!("red");
            fixture["ui_status_colors"][DEFAULT_RED_STATUS] = serde_json::json!("red");
            for (scope, key) in [("artist", "ranked_states"), ("album", "ranked_name_states")] {
                fixture[scope][key].as_array_mut().unwrap().push(serde_json::json!({
                    "condition": "default", "key": "default", "ui_status_key": DEFAULT_RED_STATUS,
                    "label": "Default Red", "color": "red",
                }));
            }
        }
        let policy = parse_policy(&fixture.to_string()).unwrap();
        for (rules, forbidden, expected) in [
            (&policy.artist.ranked_states, &policy.artist.forbidden_name_colors,
                vec!["red", "yellow", "purple", "green", "red"]),
            (&policy.album.ranked_name_states, &policy.album.forbidden_name_colors,
                vec!["dark_grey", "red", "yellow", "purple", "orange", "green", "red"]),
        ] {
            let conditions = rules.iter().filter(|rule| rule.condition != "default")
                .map(|rule| rule.condition.as_str()).collect::<Vec<_>>();
            for (offset, color) in expected.iter().enumerate() {
                assert_eq!(classify(&policy, rules, forbidden, &conditions[offset..]).color_name, *color);
                if let Some(condition) = conditions.get(offset) {
                    assert_eq!(classify(&policy, rules, forbidden, &[condition]).color_name, *color);
                }
            }
            let fallback = classify(&policy, rules, forbidden, &["animated_webp", "unprocessed"]);
            assert_eq!(fallback.ui_status_key, DEFAULT_RED_STATUS);
            assert_eq!(fallback.key, "default");
        }
        assert!(policy.album.status_dots.iter().all(|rule| rule.condition != "default"));

        fixture["artist"]["ranked_states"].as_array_mut().unwrap().pop();
        assert!(parse_policy(&fixture.to_string()).is_err());
    }

    #[test]
    fn auxiliary_blue_dot_metadata_survives_policy_serialization() {
        let policy = parse_policy(DEFAULT_POLICY).expect("canonical seed policy");
        assert!(policy.album.status_dots.last().expect("animated blue dot").auxiliary);
        let json = serde_json::to_string(&policy).expect("serializable policy");
        assert!(json.contains("\"auxiliary\":true"));
    }

    #[test]
    fn editor_displays_exact_embedded_source_or_preserves_custom_policy() {
        let canonical = parse_policy(DEFAULT_POLICY).unwrap();
        let normalized = serde_json::to_string(&canonical).unwrap();
        assert_eq!(
            editor_json(&parse_policy(&normalized).unwrap()),
            DEFAULT_POLICY.replace("\r\n", "\n"),
        );

        let mut customized = canonical;
        customized.colors.insert("red".into(), "#ab1234".into());
        customized.artist.ranked_states[1].label = "Custom missing art label".into();
        assert_eq!(parse_policy(&editor_json(&customized)).unwrap(), customized);
    }

    #[test]
    fn artist_policy_never_selects_album_only_colors() {
        for conditions in [
            vec!["missing_artist_art"],
            vec!["embedding_issues"],
            vec!["albums_remaining"],
            vec!["opposing_override"],
            vec!["all_albums_complete_or_overridden"],
            vec![],
        ] {
            let state = classify_artist(&conditions);
            assert!(!matches!(
                state.color_name.as_str(),
                "white" | "dark_grey" | "orange" | "gold" | "blue"
            ));
        }
    }

    #[test]
    fn artist_and_album_rankings_are_independent() {
        let artist = classify_artist(&["missing_artist_art", "embedding_issues"]);
        assert_eq!(artist.color_name, "yellow");
        let album = classify_album(&["embedding_issues", "incomplete_tracks", "processed"]);
        assert_eq!(album.color_name, "red");
        let expected = if policy().ui_status_colors.contains_key(DEFAULT_RED_STATUS) {
            "red"
        } else {
            ""
        };
        assert_eq!(classify_artist(&[]).color_name, expected);
        assert_eq!(classify_album(&[]).color_name, expected);
    }

    #[test]
    fn red_album_definition_distinguishes_incomplete_error_from_missing_art() {
        assert_eq!(policy().album.red_definition, "Incomplete / Error");
        assert_eq!(classify_artist(&["missing_artist_art"]).label, "Missing Artist or Album Art");
        assert_eq!(classify_album(&["incomplete_tracks"]).label, "Incomplete / Error");
        assert_eq!(classify_album(&["incomplete_tracks"]).color_name, "red");
        assert_eq!(classify_album(&["missing_art"]).color_name, "yellow");
    }

    #[test]
    fn database_monitor_uses_policy_labels_and_semantic_colors() {
        let local = database_monitor_presentation("current", "current");
        assert_eq!(local.text, "Current");
        assert_eq!(local.color_name, "green");
        let broken = database_monitor_presentation("postgres", "broken");
        assert_eq!(broken.text, "Postgres");
        assert_eq!(broken.color_name, "red");
        assert_eq!(database_monitor_poll_seconds(), 180);
    }

    #[test]
    fn editor_validation_rejects_an_unknown_color() {
        let invalid = DEFAULT_POLICY.replace("\"color\": \"yellow\"", "\"color\": \"not-defined\"");
        assert!(
            validate_policy(&invalid)
                .expect_err("unknown color must fail")
                .contains("unknown color")
        );
    }

    #[test]
    fn setup_adopts_existing_credential_directory_policy_without_rewriting_it() {
        let temp = TempDir::new().unwrap();
        let path = temp.path().join(POLICY_FILENAME);
        let existing = format!("\n{DEFAULT_POLICY}\n");
        std::fs::write(&path, &existing).unwrap();
        let mut config = crate::config::Config::default();
        config.credentials.credential_dir = temp.path().to_string_lossy().into_owned();

        assert_eq!(ensure_policy(&config).unwrap(), path);
        assert_eq!(std::fs::read_to_string(&path).unwrap(), existing);
    }

    #[test]
    fn setup_migrates_the_shipped_v1_classification_without_white_names() {
        let temp = TempDir::new().unwrap();
        let path = temp.path().join(POLICY_FILENAME);
        let legacy = DEFAULT_POLICY.replace(CURRENT_POLICY_ID, LEGACY_POLICY_ID);
        std::fs::write(&path, legacy).unwrap();
        let mut config = crate::config::Config::default();
        config.credentials.credential_dir = temp.path().to_string_lossy().into_owned();

        assert_eq!(ensure_policy(&config).unwrap(), path);
        let migrated = std::fs::read_to_string(path).unwrap();
        assert!(migrated.contains(CURRENT_POLICY_ID));
        assert!(!migrated.contains("\"color\": \"white\""));
    }

    #[test]
    fn postgres_authority_requires_explicit_coordination_in_either_sqlite_mode() {
        let mut config = crate::config::Config::default();
        assert!(!postgres_authority_configured(&config));

        config.scan.sqlite_shared = true;
        assert!(!postgres_authority_configured(&config));

        config.scan.postgres_coordination = true;
        assert!(postgres_authority_configured(&config));

        config.scan.sqlite_shared = false;
        assert!(postgres_authority_configured(&config));
    }
}
