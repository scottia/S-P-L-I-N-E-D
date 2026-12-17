use serde_json::Value;
use std::collections::HashSet;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{
    Mutex, OnceLock,
    mpsc::{Receiver, RecvTimeoutError, Sender},
};
use std::time::Duration;

static EVENT_SENDER: OnceLock<Mutex<Option<Sender<Value>>>> = OnceLock::new();
type ReviewDecision = (Value, Option<PreparedCompThumbnail>);
static DECISION_SENDER: OnceLock<Mutex<Option<Sender<ReviewDecision>>>> = OnceLock::new();
static DECISION_RECEIVER: OnceLock<Mutex<Option<Receiver<ReviewDecision>>>> = OnceLock::new();
static BYPASS_OVERRIDES: OnceLock<Mutex<HashSet<PathBuf>>> = OnceLock::new();
static CANCELLED: AtomicBool = AtomicBool::new(false);
static IN_PROCESS: AtomicBool = AtomicBool::new(false);
static REVIEW_REQUIRED: AtomicBool = AtomicBool::new(false);
static AUTO_IDEAL: AtomicBool = AtomicBool::new(false);
static MUSICBRAINZ_REQUESTED: AtomicBool = AtomicBool::new(false);
static SCAN_CONTEXT: OnceLock<Mutex<ScanContext>> = OnceLock::new();

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ScanContext {
    pub compilation_track_path: Option<PathBuf>,
    pub fallback_album: Option<String>,
    pub fallback_artist: Option<String>,
    pub indexed_album_path: Option<PathBuf>,
    pub indexed_album_key: Option<String>,
    pub indexed_album_release_evidence: Option<crate::scan_musicbrainz::IndexedAlbumReleaseEvidence>,
}

pub fn set_sender(sender: Option<Sender<Value>>) {
    let slot = EVENT_SENDER.get_or_init(|| Mutex::new(None));
    if let Ok(mut current) = slot.lock() {
        *current = sender;
    }
}

pub fn begin_in_process(
    event_sender: Sender<Value>,
    review_required: bool,
    auto_ideal: bool,
) -> Result<(), String> {
    let (decision_sender, decision_receiver) = std::sync::mpsc::channel();
    set_sender(Some(event_sender));
    *DECISION_SENDER
        .get_or_init(|| Mutex::new(None))
        .lock()
        .map_err(|_| "SPLINED decision sender is unavailable.".to_string())? =
        Some(decision_sender);
    *DECISION_RECEIVER
        .get_or_init(|| Mutex::new(None))
        .lock()
        .map_err(|_| "SPLINED decision receiver is unavailable.".to_string())? =
        Some(decision_receiver);
    REVIEW_REQUIRED.store(review_required, Ordering::SeqCst);
    AUTO_IDEAL.store(review_required && auto_ideal, Ordering::SeqCst);
    IN_PROCESS.store(true, Ordering::SeqCst);
    reset_cancel();
    Ok(())
}

pub fn end_in_process() {
    IN_PROCESS.store(false, Ordering::SeqCst);
    REVIEW_REQUIRED.store(false, Ordering::SeqCst);
    AUTO_IDEAL.store(false, Ordering::SeqCst);
    MUSICBRAINZ_REQUESTED.store(false, Ordering::SeqCst);
    set_sender(None);
    if let Some(slot) = DECISION_SENDER.get()
        && let Ok(mut current) = slot.lock()
    {
        *current = None;
    }
    if let Some(slot) = DECISION_RECEIVER.get()
        && let Ok(mut current) = slot.lock()
    {
        *current = None;
    }
    set_bypass_overrides(std::iter::empty());
    set_scan_context(ScanContext::default());
}

pub fn set_scan_context(context: ScanContext) {
    if let Ok(mut current) = SCAN_CONTEXT
        .get_or_init(|| Mutex::new(ScanContext::default()))
        .lock()
    {
        *current = context;
    }
}

pub fn scan_context() -> ScanContext {
    SCAN_CONTEXT
        .get_or_init(|| Mutex::new(ScanContext::default()))
        .lock()
        .map(|current| current.clone())
        .unwrap_or_default()
}

pub fn submit_decision(value: Value) -> Result<(), String> {
    submit_artwork_decision(value, None)
}

pub fn submit_artwork_decision(value: Value, prepared: Option<PreparedCompThumbnail>) -> Result<(), String> {
    let slot = DECISION_SENDER
        .get()
        .ok_or_else(|| "No SPLINED scan is waiting for a decision.".to_string())?;
    let sender = slot
        .lock()
        .map_err(|_| "SPLINED decision sender is unavailable.".to_string())?
        .clone()
        .ok_or_else(|| "No SPLINED scan is waiting for a decision.".to_string())?;
    sender
        .send((value, prepared))
        .map_err(|_| "The active SPLINED scan no longer accepts decisions.".to_string())
}

fn receive_in_process_decision() -> Result<ReviewDecision, String> {
    let slot = DECISION_RECEIVER
        .get()
        .ok_or_else(|| "SPLINED in-process decision channel is unavailable.".to_string())?;
    let receiver = slot
        .lock()
        .map_err(|_| "SPLINED decision receiver is unavailable.".to_string())?;
    let receiver = receiver
        .as_ref()
        .ok_or_else(|| "SPLINED in-process decision channel is closed.".to_string())?;
    loop {
        if cancelled() {
            return Err("The SPLINED scan was cancelled by the user.".to_string());
        }
        match receiver.recv_timeout(Duration::from_millis(100)) {
            Ok(value) => return Ok(value),
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => {
                return Err("SPLINED decision channel closed before a choice was made.".to_string());
            }
        }
    }
}

pub fn request_cancel() {
    CANCELLED.store(true, Ordering::SeqCst);
}

pub fn reset_cancel() {
    CANCELLED.store(false, Ordering::SeqCst);
}

pub fn cancelled() -> bool {
    CANCELLED.load(Ordering::SeqCst)
}

pub fn set_bypass_overrides(paths: impl IntoIterator<Item = PathBuf>) {
    let slot = BYPASS_OVERRIDES.get_or_init(|| Mutex::new(HashSet::new()));
    if let Ok(mut current) = slot.lock() {
        current.clear();
        current.extend(paths);
    }
}

pub fn bypass_allowed(path: &Path) -> bool {
    BYPASS_OVERRIDES
        .get()
        .and_then(|slot| slot.lock().ok())
        .is_some_and(|paths| paths.contains(path))
}

pub fn enabled() -> bool {
    IN_PROCESS.load(Ordering::SeqCst)
}

pub fn review_required() -> bool {
    enabled() && REVIEW_REQUIRED.load(Ordering::SeqCst)
}

pub fn auto_ideal_enabled() -> bool {
    review_required() && AUTO_IDEAL.load(Ordering::SeqCst) && !musicbrainz_requested()
}

pub fn set_musicbrainz_requested(requested: bool) {
    MUSICBRAINZ_REQUESTED.store(requested, Ordering::SeqCst);
}

pub fn musicbrainz_requested() -> bool {
    enabled() && MUSICBRAINZ_REQUESTED.load(Ordering::SeqCst)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PreparedCompThumbnail {
    pub track_path: String,
    pub bytes: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct UpscaleOverrides {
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
    pub apply_edit_profile: bool,
    pub edit_existing_cover: bool,
    pub embed_thumbnails: bool,
    pub use_upscaled_preview: bool,
    pub prepared_comp_thumbnail: Option<PreparedCompThumbnail>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CandidateDecision {
    Use {
        index: usize,
        upscale: Option<UpscaleOverrides>,
        explicit_write: bool,
    },
    UseUpload {
        path: String,
        upscale: Option<UpscaleOverrides>,
        explicit_write: bool,
    },
    Skip,
    Bypass,
    ClearBypass,
    Retry {
        artist: String,
        album: String,
    },
    RetryMusicBrainz,
    BackToMusicBrainz,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MusicBrainzMatchDecision {
    Search,
    Advanced(crate::compilation::AdvancedMusicBrainzSearch),
    Use(usize),
    UseExisting {
        index: usize,
        upscale: Option<UpscaleOverrides>,
    },
    WritePreview {
        index: usize,
        cover_path: String,
        upscale: Option<UpscaleOverrides>,
        uploaded: bool,
    },
    UseAuthority {
        recording_mbid: String,
        artist_mbids: String,
        release_mbid: String,
    },
    Skip,
    Bypass,
    ClearBypass,
    LeaveUnchanged,
}

fn parse_musicbrainz_match_decision(
    value: &Value,
) -> Result<Option<MusicBrainzMatchDecision>, String> {
    match value.get("action").and_then(Value::as_str).unwrap_or("") {
        "search_musicbrainz" => Ok(Some(MusicBrainzMatchDecision::Search)),
        "search_musicbrainz_advanced" => serde_json::from_value(value.clone())
            .map(|query| Some(MusicBrainzMatchDecision::Advanced(query)))
            .map_err(|error| format!("Invalid Advanced IDs search: {error}")),
        "use_existing_compilation_artwork" => Ok(Some(MusicBrainzMatchDecision::UseExisting {
            index: value.get("index").and_then(Value::as_u64).unwrap_or(0) as usize,
            upscale: value
                .get("upscale_adaptive_defaults")
                .or_else(|| value.get("use_upscaled_preview"))
                .map(|_| parse_upscale_overrides(value)),
        })),
        "write_musicbrainz_preview" => {
            let index = value.get("index").and_then(Value::as_u64).ok_or_else(|| {
                "MusicBrainz preview write did not include a release index.".to_string()
            })?;
            let cover_path = decision_text(value, "cover_path");
            let uploaded = value
                .get("uploaded")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            if (!uploaded && index == 0) || cover_path.is_empty() {
                return Err(
                    "Select a MusicBrainz release and wait for its cover preview before writing."
                        .to_string(),
                );
            }
            Ok(Some(MusicBrainzMatchDecision::WritePreview {
                index: (index as usize).checked_sub(1).unwrap_or(usize::MAX),
                cover_path,
                uploaded,
                upscale: value
                    .get("upscale_adaptive_defaults")
                    .or_else(|| value.get("use_upscaled_preview"))
                    .map(|_| parse_upscale_overrides(value)),
            }))
        }
        "use_musicbrainz_match" => {
            let index = value.get("index").and_then(Value::as_u64).ok_or_else(|| {
                "MusicBrainz match decision did not include an index.".to_string()
            })?;
            if index == 0 {
                return Err("MusicBrainz match indexes start at 1.".to_string());
            }
            Ok(Some(MusicBrainzMatchDecision::Use(index as usize - 1)))
        }
        "use_musicbrainz_authority" => {
            let recording_mbid = value
                .get("recording_mbid")
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim()
                .to_string();
            let release_mbid = value
                .get("release_mbid")
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim()
                .to_string();
            let artist_mbids = value
                .get("artist_mbids")
                .and_then(Value::as_str)
                .unwrap_or("")
                .trim()
                .to_string();
            if recording_mbid.is_empty() || artist_mbids.is_empty() {
                return Err(
                    "Edited MusicBrainz authority requires Recording and Artist IDs.".to_string(),
                );
            }
            Ok(Some(MusicBrainzMatchDecision::UseAuthority {
                recording_mbid,
                artist_mbids,
                release_mbid,
            }))
        }
        "skip_album" => Ok(Some(MusicBrainzMatchDecision::Skip)),
        "bypass" | "skip" => Ok(Some(MusicBrainzMatchDecision::Bypass)),
        "clear_bypass" => Ok(Some(MusicBrainzMatchDecision::ClearBypass)),
        "leave_unchanged" => Ok(Some(MusicBrainzMatchDecision::LeaveUnchanged)),
        _ => Ok(None),
    }
}

pub fn wait_for_musicbrainz_match_decision() -> Result<MusicBrainzMatchDecision, String> {
    let (value, prepared) = receive_in_process_decision()?;
    let mut decision = parse_musicbrainz_match_decision(&value)?
        .ok_or_else(|| unexpected_decision_error(&value, "a MusicBrainz release decision"))?;
    if let Some(prepared) = prepared {
        match &mut decision {
            MusicBrainzMatchDecision::UseExisting { upscale: Some(profile), .. }
            | MusicBrainzMatchDecision::WritePreview { upscale: Some(profile), .. } => {
                profile.prepared_comp_thumbnail = Some(prepared);
            }
            _ => return Err("The prepared COMP thumbnail does not match this review action.".into()),
        }
    }
    Ok(decision)
}

pub fn decisions_available() -> bool {
    enabled()
}

pub fn wait_for_candidate_decision() -> Result<CandidateDecision, String> {
    let (value, prepared) = receive_in_process_decision()?;
    let mut decision = parse_candidate_decision(&value)?
        .ok_or_else(|| unexpected_decision_error(&value, "an artwork candidate decision"))?;
    if let Some(prepared) = prepared {
        match &mut decision {
            CandidateDecision::Use { upscale: Some(profile), explicit_write: true, .. }
            | CandidateDecision::UseUpload { upscale: Some(profile), explicit_write: true, .. } => {
                profile.prepared_comp_thumbnail = Some(prepared);
            }
            _ => return Err("The prepared COMP thumbnail does not match this review action.".into()),
        }
    }
    Ok(decision)
}

fn unexpected_decision_error(value: &Value, expected: &str) -> String {
    let action = value
        .get("action")
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim();
    let action = if action.is_empty() {
        "<missing>"
    } else {
        action
    };
    format!("Decision action '{action}' is not valid while waiting for {expected}.")
}

fn parse_candidate_decision(value: &Value) -> Result<Option<CandidateDecision>, String> {
    match value.get("action").and_then(Value::as_str).unwrap_or("") {
        "use" => {
            let index = value
                .get("index")
                .and_then(Value::as_u64)
                .ok_or_else(|| "Artwork decision did not include a candidate index.".to_string())?;
            if index == 0 {
                return Err("Artwork candidate indexes start at 1.".to_string());
            }
            let upscale = value
                .get("upscale_adaptive_defaults")
                .or_else(|| value.get("use_upscaled_preview"))
                .map(|_| parse_upscale_overrides(value));
            let explicit_write = value
                .get("explicit_write")
                .and_then(Value::as_bool)
                .unwrap_or(false);
            let uploaded_path = decision_text(value, "uploaded_cover_path");
            if !uploaded_path.is_empty() {
                return Ok(Some(CandidateDecision::UseUpload {
                    path: uploaded_path,
                    upscale,
                    explicit_write,
                }));
            }
            Ok(Some(CandidateDecision::Use {
                index: index as usize - 1,
                upscale,
                explicit_write,
            }))
        }
        "skip_album" => Ok(Some(CandidateDecision::Skip)),
        "clear_bypass" => Ok(Some(CandidateDecision::ClearBypass)),
        "bypass" | "skip" => Ok(Some(CandidateDecision::Bypass)),
        "retry_musicbrainz" => Ok(Some(CandidateDecision::RetryMusicBrainz)),
        "back_musicbrainz" => Ok(Some(CandidateDecision::BackToMusicBrainz)),
        "retry" => {
            let artist = decision_text(value, "artist");
            let album = decision_text(value, "album");
            if artist.is_empty() || album.is_empty() {
                return Err("Fallback retry requires both Artist and Album.".to_string());
            }
            Ok(Some(CandidateDecision::Retry { artist, album }))
        }
        _ => Ok(None),
    }
}

fn parse_upscale_overrides(value: &Value) -> UpscaleOverrides {
    UpscaleOverrides {
        preserve_source_resolution: value
            .get("preserve_source_resolution")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        adaptive_defaults: value
            .get("upscale_adaptive_defaults")
            .and_then(Value::as_bool)
            .unwrap_or(true),
        picture_percent: decision_i32(value, "upscale_picture_percent"),
        sharpen_percent: decision_i32(value, "upscale_sharpen_percent"),
        softness_percent: decision_i32(value, "upscale_softness_percent"),
        contrast_percent: decision_i32(value, "upscale_contrast_percent"),
        exposure_percent: decision_i32(value, "upscale_exposure_percent"),
        brightness_percent: decision_i32(value, "upscale_brightness_percent"),
        gamma_percent: decision_i32(value, "upscale_gamma_percent"),
        color_temperature: decision_i32(value, "upscale_color_temperature"),
        hue_degrees: decision_i32(value, "upscale_hue_degrees"),
        darkness_percent: decision_i32(value, "upscale_darkness_percent"),
        tint_percent: decision_i32(value, "upscale_tint_percent"),
        apply_edit_profile: value
            .get("apply_edit_profile")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        edit_existing_cover: value
            .get("edit_existing_cover")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        embed_thumbnails: value
            .get("embed_thumbnails")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        use_upscaled_preview: value
            .get("use_upscaled_preview")
            .and_then(Value::as_bool)
            .unwrap_or(false),
        prepared_comp_thumbnail: None,
    }
}

fn decision_i32(value: &Value, key: &str) -> i32 {
    value.get(key).and_then(Value::as_i64).unwrap_or(0) as i32
}

fn decision_text(value: &Value, key: &str) -> String {
    value
        .get(key)
        .and_then(Value::as_str)
        .unwrap_or("")
        .trim()
        .to_string()
}

pub fn emit(value: Value) {
    if let Some(slot) = EVENT_SENDER.get()
        && let Ok(current) = slot.lock()
        && let Some(sender) = current.as_ref()
    {
        let _ = sender.send(value);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn cancellation_releases_an_in_process_decision_wait() {
        let (event_sender, _event_receiver) = std::sync::mpsc::channel();
        begin_in_process(event_sender, true, false).unwrap();
        let waiter = std::thread::spawn(wait_for_candidate_decision);
        std::thread::sleep(Duration::from_millis(20));
        request_cancel();
        let error = waiter.join().unwrap().unwrap_err();
        assert!(error.contains("cancelled"));
        end_in_process();

        let (event_sender, _event_receiver) = std::sync::mpsc::channel();
        begin_in_process(event_sender, true, false).unwrap();
        submit_decision(json!({"action": "bypass"})).unwrap();
        assert_eq!(
            wait_for_candidate_decision().unwrap(),
            CandidateDecision::Bypass
        );
        end_in_process();

        let (event_sender, _event_receiver) = std::sync::mpsc::channel();
        begin_in_process(event_sender, true, false).unwrap();
        submit_decision(json!({"action": "use", "index": 1})).unwrap();
        let error = wait_for_musicbrainz_match_decision().unwrap_err();
        assert!(error.contains("use") && error.contains("MusicBrainz release decision"));
        end_in_process();

        let (event_sender, _event_receiver) = std::sync::mpsc::channel();
        begin_in_process(event_sender, true, false).unwrap();
        submit_decision(json!({"action": "use_musicbrainz_match", "index": 1})).unwrap();
        let error = wait_for_candidate_decision().unwrap_err();
        assert!(
            error.contains("use_musicbrainz_match") && error.contains("artwork candidate decision")
        );
        end_in_process();
    }

    #[test]
    fn parses_edited_musicbrainz_authority_without_turning_it_into_a_result_index() {
        let decision = parse_musicbrainz_match_decision(&json!({
            "action": "use_musicbrainz_authority",
            "recording_mbid": "7b0e3436-afe7-4da7-8d41-b793b8d84b51",
            "artist_mbids": "5f9ee42f-84b1-42bb-a318-09a05b3fcde1",
            "release_mbid": "4f725973-aaf1-4d0d-a775-0a90ed2a0757"
        }))
        .unwrap()
        .unwrap();
        assert_eq!(
            decision,
            MusicBrainzMatchDecision::UseAuthority {
                recording_mbid: "7b0e3436-afe7-4da7-8d41-b793b8d84b51".to_string(),
                artist_mbids: "5f9ee42f-84b1-42bb-a318-09a05b3fcde1".to_string(),
                release_mbid: "4f725973-aaf1-4d0d-a775-0a90ed2a0757".to_string(),
            }
        );
    }

    #[test]
    fn parses_explicit_musicbrainz_search_without_selecting_artwork() {
        assert_eq!(
            parse_musicbrainz_match_decision(&json!({"action": "search_musicbrainz"})).unwrap(),
            Some(MusicBrainzMatchDecision::Search)
        );
    }

    #[test]
    fn direct_musicbrainz_write_keeps_the_preview_path_and_profile() {
        let decision = parse_musicbrainz_match_decision(&json!({
            "action": "write_musicbrainz_preview", "index": 3,
            "cover_path": "C:/cache/selected.png",
            "upscale_adaptive_defaults": true,
            "upscale_picture_percent": 12,
            "preserve_source_resolution": false
        }))
        .unwrap()
        .unwrap();
        match decision {
            MusicBrainzMatchDecision::WritePreview {
                index,
                cover_path,
                upscale,
                ..
            } => {
                assert_eq!(index, 2);
                assert_eq!(cover_path, "C:/cache/selected.png");
                assert_eq!(upscale.unwrap().picture_percent, 12);
            }
            _ => panic!("The MB preview write must not become a normal release selection"),
        }
        assert_eq!(
            parse_musicbrainz_match_decision(
                &json!({"action": "use_existing_compilation_artwork"})
            )
            .unwrap(),
            Some(MusicBrainzMatchDecision::UseExisting {
                index: 0,
                upscale: None
            })
        );
        match parse_musicbrainz_match_decision(&json!({
            "action": "use_existing_compilation_artwork",
            "upscale_adaptive_defaults": true,
            "upscale_picture_percent": 8,
            "preserve_source_resolution": false
        }))
        .unwrap()
        .unwrap()
        {
            MusicBrainzMatchDecision::UseExisting {
                index: 0,
                upscale: Some(profile),
            } => {
                assert_eq!(profile.picture_percent, 8);
                assert!(!profile.preserve_source_resolution);
            }
            _ => panic!("Existing artwork must carry the optional Upscale profile"),
        }
    }

    #[test]
    fn embedded_thumbnail_request_is_optional_for_existing_and_candidate_writes() {
        let existing = parse_musicbrainz_match_decision(&json!({
            "action": "use_existing_compilation_artwork",
            "upscale_adaptive_defaults": true,
            "embed_thumbnails": true
        }))
        .unwrap()
        .unwrap();
        assert!(matches!(
            existing,
            MusicBrainzMatchDecision::UseExisting {
                upscale: Some(UpscaleOverrides {
                    embed_thumbnails: true,
                    ..
                }),
                ..
            }
        ));
        let ordinary = parse_candidate_decision(&json!({
            "action": "use", "index": 1,
            "upscale_adaptive_defaults": true
        }))
        .unwrap()
        .unwrap();
        assert!(matches!(
            ordinary,
            CandidateDecision::Use {
                upscale: Some(UpscaleOverrides {
                    embed_thumbnails: false,
                    ..
                }),
                ..
            }
        ));
        let previewed = parse_candidate_decision(&json!({
            "action": "use", "index": 1,
            "embed_thumbnails": true,
            "use_upscaled_preview": true
        }))
        .unwrap()
        .unwrap();
        assert!(matches!(
            previewed,
            CandidateDecision::Use {
                upscale: Some(UpscaleOverrides {
                    use_upscaled_preview: true,
                    ..
                }),
                ..
            }
        ));
    }

    #[test]
    fn parses_recording_only_authority_for_result_repopulation() {
        let decision = parse_musicbrainz_match_decision(&json!({
            "action": "use_musicbrainz_authority",
            "recording_mbid": "7b0e3436-afe7-4da7-8d41-b793b8d84b51",
            "artist_mbids": "5f9ee42f-84b1-42bb-a318-09a05b3fcde1",
            "release_mbid": ""
        }))
        .unwrap()
        .unwrap();
        assert_eq!(
            decision,
            MusicBrainzMatchDecision::UseAuthority {
                recording_mbid: "7b0e3436-afe7-4da7-8d41-b793b8d84b51".to_string(),
                artist_mbids: "5f9ee42f-84b1-42bb-a318-09a05b3fcde1".to_string(),
                release_mbid: String::new(),
            }
        );
        assert!(
            parse_musicbrainz_match_decision(&json!({
                "action": "use_musicbrainz_authority",
                "recording_mbid": "",
                "release_mbid": ""
            }))
            .is_err()
        );
    }

    #[test]
    fn distinguishes_skip_album_from_persistent_bypass() {
        assert_eq!(
            parse_candidate_decision(&json!({"action": "skip_album"}))
                .unwrap()
                .unwrap(),
            CandidateDecision::Skip
        );
        assert_eq!(
            parse_candidate_decision(&json!({"action": "bypass"}))
                .unwrap()
                .unwrap(),
            CandidateDecision::Bypass
        );
        assert_eq!(
            parse_musicbrainz_match_decision(&json!({"action": "skip_album"}))
                .unwrap()
                .unwrap(),
            MusicBrainzMatchDecision::Skip
        );
        assert_eq!(
            parse_musicbrainz_match_decision(&json!({"action": "bypass"}))
                .unwrap()
                .unwrap(),
            MusicBrainzMatchDecision::Bypass
        );
        assert_eq!(
            parse_candidate_decision(&json!({"action": "clear_bypass"}))
                .unwrap()
                .unwrap(),
            CandidateDecision::ClearBypass
        );
        assert_eq!(
            parse_musicbrainz_match_decision(&json!({"action": "clear_bypass"}))
                .unwrap()
                .unwrap(),
            MusicBrainzMatchDecision::ClearBypass
        );
    }

    #[test]
    fn parses_preview_only_candidate_selection_without_inferred_edits() {
        let decision = parse_candidate_decision(&json!({
            "action": "use",
            "index": 2,
            "upscale_adaptive_defaults": false,
            "preserve_source_resolution": true,
            "apply_edit_profile": false,
            "edit_existing_cover": false
        }))
        .unwrap()
        .unwrap();
        match decision {
            CandidateDecision::Use {
                index,
                upscale: Some(overrides),
                explicit_write,
            } => {
                assert_eq!(index, 1);
                assert!(!explicit_write);
                assert!(overrides.preserve_source_resolution);
                assert!(!overrides.adaptive_defaults);
                assert!(!overrides.apply_edit_profile);
                assert!(!overrides.edit_existing_cover);
            }
            other => panic!("unexpected decision: {other:?}"),
        }
    }

    #[test]
    fn parses_explicit_write_independently_from_upscale_options() {
        let decision = parse_candidate_decision(&json!({
            "action": "use",
            "index": 1,
            "explicit_write": true
        }))
        .unwrap()
        .unwrap();
        assert_eq!(
            decision,
            CandidateDecision::Use {
                index: 0,
                upscale: None,
                explicit_write: true,
            }
        );
    }
}
