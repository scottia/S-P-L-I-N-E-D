//! Windows counterpart of WebGUI Artist Albums. All filesystem work stays
//! on workers. A report and an ordinary album have separate evidence.
use super::*;
use splined_core::embedded_artwork::verified_front_metadata;
use splined_core::local_artwork::{AlbumCover, album_cover_for_batch};
use std::hash::{Hash, Hasher};

struct Album {
    id: String,
    folder: PathBuf,
    files: Option<Vec<PathBuf>>,
    count: usize,
}

impl Album {
    fn new(app: &ApplicationState, entry: &AlbumEntry) -> Self {
        Self {
            id: entry.snapshot.album_key.clone(),
            folder: PathBuf::from(&entry.snapshot.path),
            files: app.library.imported_album_files(entry),
            count: entry.snapshot.track_count.max(0) as usize,
        }
    }

    fn inventory(&self) -> Option<Vec<PathBuf>> {
        let mut paths = if let Some(paths) = &self.files {
            paths.clone()
        } else {
            fs::read_dir(&self.folder)
                .ok()?
                .map(|e| e.map(|e| e.path()))
                .collect::<Result<Vec<_>, _>>()
                .ok()?
                .into_iter()
                .filter(|path| splined_core::scan::is_supported_audio_file(path))
                .collect()
        };
        paths.sort();
        paths.dedup();
        (self.count > 0 && paths.len() == self.count).then_some(paths)
    }
}

fn stamp(path: &Path) -> Option<(u64, u128)> {
    let meta = fs::symlink_metadata(path).ok()?;
    if !meta.is_file() || meta.is_symlink() {
        return None;
    }
    Some((
        meta.len(),
        meta.modified()
            .ok()?
            .duration_since(UNIX_EPOCH)
            .ok()?
            .as_nanos(),
    ))
}

fn signature(files: &[PathBuf], side: u32) -> Option<u64> {
    let mut hash = DefaultHasher::new();
    side.hash(&mut hash);
    for path in files {
        path.hash(&mut hash);
        stamp(path)?.hash(&mut hash);
    }
    Some(hash.finish())
}

// Do not turn a transient share error or partial listing into persistent
// purple evidence. The explicit LAUNCH always bypasses an old negative.
fn measure(album: &Album, side: u32, previous: Option<u64>) -> Option<(AlbumEmbeddedCheck, u64)> {
    let files = album.inventory()?;
    measure_files(&files, side, previous)
}

fn measure_files(
    files: &[PathBuf],
    side: u32,
    previous: Option<u64>,
) -> Option<(AlbumEmbeddedCheck, u64)> {
    let before = signature(files, side)?;
    if previous == Some(before) {
        return None;
    }
    let mut check = AlbumEmbeddedCheck::default();
    for path in files {
        match verified_front_metadata(path, side, None).ok()? {
            None => check.missing += 1,
            Some((w, h, _)) if (w, h) != (side, side) => check.wrong_size += 1,
            _ => {}
        }
        check.tracks += 1;
    }
    (signature(files, side)? == before).then_some((check, before))
}

pub(super) fn check_indexed_files(
    files: &[PathBuf],
    count: usize,
    side: u32,
) -> AlbumEmbeddedCheck {
    if count == 0 || count != files.len() {
        return AlbumEmbeddedCheck::default();
    }
    measure_files(files, side, None)
        .map(|(check, _)| check)
        .unwrap_or_default()
}

fn publish(
    app: &mut ApplicationState,
    album: &Album,
    side: u32,
    check: AlbumEmbeddedCheck,
    signature: u64,
) {
    let key = album_embedded_check_key(&album.folder.to_string_lossy(), side);
    if check.needs_attention() {
        app.last_known_classification
            .album_mismatches
            .insert(key.clone(), signature);
    } else {
        app.last_known_classification.album_mismatches.remove(&key);
    }
    if let Ok(mut cache) = album_embedded_check_cache().lock() {
        cache.insert(key, Some(check));
    }
    mark_artist_album_evidence(&album.folder);
}

fn current(app: &ApplicationState) -> (u64, u32) {
    (
        app.library.artist_inventory_revision,
        app.config.output.embedded_thumbnail_size,
    )
}

pub(super) fn schedule_recovery(
    weak: &slint::Weak<AppWindow>,
    shared: &Arc<Mutex<ApplicationState>>,
) {
    let Ok(mut app) = shared.lock() else { return };
    let revision = current(&app);
    if app.library.navidrome_directory.is_none()
        || app.artwork_recovery_revision == Some(revision)
        || app.operation_busy
        || app.phase != RunPhase::Idle
    {
        return;
    }
    app.artwork_recovery_revision = Some(revision);
    let side = revision.1;
    let config = app.config.clone();
    let mut tracks = Vec::new();
    let mut albums = Vec::new();
    let saved = &app.last_known_classification;
    for album in &app.library.albums {
        if app.library.is_curated_fallback(album) {
            for track in &album.snapshot.compilation_tracks {
                if track.embedded_artwork_recorded {
                    let evidence = saved
                        .comp_measurements
                        .get(&track.path)
                        .filter(|_| saved.compilation_thumbs.contains_key(&track.path))
                        .cloned();
                    tracks.push((track.path.clone(), album.snapshot.path.clone(), evidence));
                }
            }
        } else if !matches!(
            album.state,
            AlbumState::TimeoutActive | AlbumState::Bypassed
        ) && album.snapshot.has_local_artwork
        {
            let key = album_embedded_check_key(&album.snapshot.path, side);
            if saved
                .albums
                .get(&key)
                .is_some_and(|check| check.needs_attention())
            {
                albums.push((
                    Album::new(&app, album),
                    saved.album_mismatches.get(&key).copied(),
                ));
            }
        }
    }
    drop(app);
    if tracks.is_empty() && albums.is_empty() {
        return;
    }
    let weak = weak.clone();
    let shared = Arc::clone(shared);
    std::thread::spawn(move || {
        let digests = if tracks.is_empty() {
            HashMap::new()
        } else {
            splined_core::media_database::recorded_comp_digests(&config).unwrap_or_default()
        };
        let mut changed = false;
        let mut last_refresh = Instant::now();
        for (path, folder, prior) in tracks {
            let Some(digest) = digests.get(&path.replace('\\', "/").to_ascii_lowercase()) else {
                continue;
            };
            let file = Path::new(&path);
            let Some((size, modified)) = stamp(file) else {
                continue;
            };
            let evidence = (size, modified, digest.clone());
            if prior.as_ref() == Some(&evidence) {
                continue;
            }
            if !shared.lock().is_ok_and(|app| current(&app) == revision) {
                return;
            }
            let Ok(info) = verified_front_metadata(file, side, Some(digest)) else {
                continue;
            };
            if stamp(file) != Some((size, modified)) {
                continue;
            }
            let Ok(mut app) = shared.lock() else { return };
            if current(&app) != revision {
                return;
            }
            if let Ok(mut cache) = EMBEDDED_METADATA_CACHE.get_or_init(Default::default).lock() {
                cache.insert(path.clone(), (size, modified, info));
            }
            app.last_known_classification
                .comp_measurements
                .insert(path, evidence);
            mark_artist_album_evidence(Path::new(&folder));
            changed = true;
            if last_refresh.elapsed() >= Duration::from_secs(2) {
                let ui = weak.clone();
                let state = Arc::clone(&shared);
                let _ = slint::invoke_from_event_loop(move || refresh_weak(&ui, &state));
                last_refresh = Instant::now();
            }
        }
        for (album, prior) in albums {
            if !shared.lock().is_ok_and(|app| current(&app) == revision) {
                return;
            }
            if let Some((check, signature)) = measure(&album, side, prior) {
                let Ok(mut app) = shared.lock() else { return };
                if current(&app) != revision {
                    return;
                }
                publish(&mut app, &album, side, check, signature);
                changed = true;
            }
        }
        if changed {
            let _ = slint::invoke_from_event_loop(move || {
                refresh_weak(&weak, &shared);
                if let Ok(app) = shared.lock()
                    && app.last_known_classification.file.is_some()
                {
                    save_windows_classification(&app.last_known_classification);
                }
            });
        }
    });
}

fn artist_batch(app: &ApplicationState) -> bool {
    app.library.view == LibraryView::Artists
        && !app.library.show_tracks
        && app.library.focused_artist.is_some()
        && app.library.focused_album_key.is_none()
        && app.library.artist_run_scope_active
        && app.scan_scope == ScanScope::Selected
        && app.phase == RunPhase::Idle
        && !app.operation_busy
        && !app.artist_overview_hydrating
        && !app.artist_overview_loading
        && !app.artist_bulk_validation_pending
}

fn eligible(app: &ApplicationState, entry: &AlbumEntry) -> bool {
    !matches!(
        entry.state,
        AlbumState::Bypassed | AlbumState::TimeoutActive
    ) && !app.library.is_curated_fallback(entry)
        && !matches!(entry.snapshot.status.as_str(), "error" | "partial")
        && !app
            .embed_locked_album_paths
            .contains(&entry.snapshot.path.to_lowercase())
        && (entry.selected || entry.snapshot.album_mbid.trim().is_empty())
}

pub(super) fn can_verify(app: &ApplicationState) -> bool {
    artist_batch(app)
        && app
            .library
            .artist_overview_album_indices(&app.artist_overview_album_keys, true)
            .iter()
            .any(|&index| eligible(app, &app.library.albums[index]))
}

pub(super) fn launch(
    weak: &slint::Weak<AppWindow>,
    shared: &Arc<Mutex<ApplicationState>>,
    controller: &Arc<ScanController>,
) -> bool {
    let Ok(mut app) = shared.lock() else {
        return false;
    };
    if !artist_batch(&app) {
        return false;
    }
    let albums = app
        .library
        .artist_overview_album_indices(&app.artist_overview_album_keys, true)
        .into_iter()
        .map(|index| &app.library.albums[index])
        .filter(|entry| eligible(&app, entry))
        .map(|entry| Album::new(&app, entry))
        .collect::<Vec<_>>();
    if albums.is_empty() {
        return false;
    }
    let epoch = app.library.selection_epoch;
    app.artist_album_check_run = app.artist_album_check_run.wrapping_add(1);
    let run = app.artist_album_check_run;
    let revision = current(&app);
    let artist = app.library.focused_artist.clone();
    let same_selection = move |app: &ApplicationState| {
        current(app) == revision
            && app.artist_album_check_run == run
            && app.operation_busy
            && app.library.selection_epoch == epoch
            && app.library.focused_artist == artist
            && app.library.focused_album_key.is_none()
            && app.library.view == LibraryView::Artists
    };
    let mut config = app.config.clone();
    config.mode = app.launch_mode.config_mode();
    app.operation_busy = true;
    app.operation_status = "Checking artist albums for cover and embedded-art completion…".into();
    app.operation_tone = "cyan".into();
    drop(app);
    refresh_weak(weak, shared);
    let weak = weak.clone();
    let shared = Arc::clone(shared);
    let controller = Arc::clone(controller);
    std::thread::spawn(move || {
        let mut missing = HashSet::new();
        let mut complete = 0;
        let total = albums.len();
        for (index, album) in albums.into_iter().enumerate() {
            if !shared.lock().is_ok_and(|app| same_selection(&app)) {
                break;
            }
            let mut approved = None;
            let mut reason = None;
            match album_cover_for_batch(&album.folder, &config) {
                Ok(AlbumCover::Missing) => {
                    missing.insert(album.id.to_ascii_lowercase());
                }
                Ok(AlbumCover::Approved(path)) => {
                    let before = stamp(&path);
                    if let Some((check, signature)) = measure(&album, revision.1, None)
                        && before.is_some()
                        && stamp(&path) == before
                    {
                        let result = if !check.needs_attention()
                            && let Some(files) = &album.files
                        {
                            if !shared.lock().is_ok_and(|app| {
                                same_selection(&app)
                                    && !app
                                        .embed_locked_album_paths
                                        .contains(&album.folder.to_string_lossy().to_lowercase())
                            }) {
                                break;
                            }
                            splined_core::media_database::record_verified_artist_album(
                                &config,
                                &album.id,
                                &album.folder,
                                &path,
                                files,
                            )
                        } else {
                            Ok(())
                        };
                        match result {
                            Ok(()) => approved = Some((path, check, signature)),
                            Err(error) => reason = Some(error),
                        }
                    } else {
                        reason = Some("Incomplete or changing album inventory".into());
                    }
                }
                Ok(AlbumCover::Review) => reason = Some("Existing cover needs review".into()),
                Err(error) => reason = Some(error),
            }
            let Ok(mut app) = shared.lock() else { return };
            if !same_selection(&app) {
                break;
            }
            if let Some(reason) = reason {
                app.push_log(format!("Artist Albums · {} · {reason}", album.id));
            }
            if let Some((path, check, signature)) = approved {
                if !check.needs_attention() {
                    complete += 1;
                    app.library.set_album_artwork_path(&album.id, &path);
                    if let Some(entry) = app
                        .library
                        .albums
                        .iter_mut()
                        .find(|entry| entry.snapshot.album_key == album.id)
                    {
                        entry.snapshot.has_local_artwork = true;
                        entry.snapshot.cover_path = path.to_string_lossy().into_owned();
                        if config.mode == splined_core::config::Mode::Write && album.files.is_some()
                        {
                            entry.state = AlbumState::Processed;
                            entry.snapshot.status = "processed".into();
                            entry
                                .snapshot
                                .selected_source
                                .get_or_insert_with(|| "local".into());
                        }
                    }
                }
                publish(&mut app, &album, revision.1, check, signature);
            }
            app.operation_status = format!(
                "Checked {} of {total} albums · {complete} verified",
                index + 1
            );
            drop(app);
            let ui = weak.clone();
            let state = Arc::clone(&shared);
            let _ = slint::invoke_from_event_loop(move || refresh_weak(&ui, &state));
        }
        let _ = slint::invoke_from_event_loop(move || {
            let Ok(mut app) = shared.lock() else { return };
            let current_selection = same_selection(&app);
            if app.artist_album_check_run != run || !app.operation_busy {
                return;
            }
            app.operation_busy = false;
            let pending = if current_selection {
                app.launch_targets()
                    .iter()
                    .any(|target| missing.contains(&target.album_key.to_ascii_lowercase()))
            } else {
                false
            };
            app.operation_status = if current_selection {
                format!(
                    "{complete} of {total} albums verified · {} need review",
                    total - complete
                )
            } else {
                "Album check stopped after selection changed".into()
            };
            app.operation_tone = if current_selection && total == complete {
                "green"
            } else {
                "cyan"
            }
            .into();
            drop(app);
            if pending
                && let Err(error) = controller.start_missing_covers(&missing)
                && let Ok(mut app) = shared.lock()
            {
                app.last_error = Some(error.clone());
                app.push_log(format!("ERROR: {error}"));
            }
            refresh_weak(&weak, &shared);
        });
    });
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    fn write_track(path: &Path, side: u32) {
        let mut image = std::io::Cursor::new(Vec::new());
        image::DynamicImage::new_rgb8(side, side)
            .write_to(&mut image, image::ImageFormat::Png)
            .unwrap();
        let mut audio = Vec::new();
        for _ in 0..8 {
            audio.extend_from_slice(&[0xff, 0xfb, 0x90, 0x64]);
            audio.extend_from_slice(&[0; 413]);
        }
        fs::write(path, audio).unwrap();
        splined_core::embedded_artwork::replace_embedded_front(path, &image.into_inner()).unwrap();
    }

    #[test]
    fn checks_all_indexed_discs_and_repairs_only_stale_mismatch_evidence() {
        let temp = tempfile::tempdir().unwrap();
        let first = temp.path().join("01.mp3");
        let disc = temp.path().join("CD2");
        fs::create_dir(&disc).unwrap();
        let second = disc.join("02.mp3");
        write_track(&first, 1200);
        write_track(&second, 600);
        let mut album = Album {
            id: "nd:1".into(),
            folder: temp.path().into(),
            files: Some(vec![first.clone(), second.clone()]),
            count: 2,
        };
        let (check, previous) = measure(&album, 1200, None).unwrap();
        assert_eq!((check.tracks, check.wrong_size, check.missing), (2, 1, 0));
        assert!(measure(&album, 1200, Some(previous)).is_none());
        write_track(&second, 1200);
        let original = fs::read(&second).unwrap();
        let (check, _) = measure(&album, 1200, Some(previous)).unwrap();
        assert_eq!(check.tracks, 2);
        assert!(!check.needs_attention());
        assert_eq!(fs::read(&second).unwrap(), original);
        album.count = 3;
        assert!(measure(&album, 1200, None).is_none());
        album.count = 2;
        fs::remove_file(first).unwrap();
        assert!(measure(&album, 1200, None).is_none());
    }
}
