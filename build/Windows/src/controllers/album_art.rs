use super::*;

pub(super) fn bind(
    ui: &AppWindow,
    state: &Arc<Mutex<ApplicationState>>,
    controller: &Arc<ScanController>,
) {
    let weak = ui.as_weak();
    let shared = Arc::clone(state);
    let worker = Arc::clone(controller);
    ui.on_desktop_open_album(move |key| {
        let Some(ui) = weak.upgrade() else { return };
        if ui.get_operation_busy() {
            return;
        }
        if ui.get_workspace_mode() != 0 {
            ui.set_workspace_mode(0);
            ui.invoke_artist_workspace_changed(0);
        }
        ui.invoke_artist_overview_album_selected(key.clone());
        let ordinary = shared.lock().is_ok_and(|app| {
            focused_album_entry(&app).is_some_and(|album| {
                album.selected
                    && album.snapshot.album_key == key.as_str()
                    && !app.library.is_curated_fallback(album)
                    && !album_key_embed_locked(&app, key.as_str())
            })
        });
        if ordinary {
            ui.set_editing_album_key(key.clone());
            discover(&ui, &shared, &worker, Some(key.as_str()));
        }
    });
    let shared = Arc::clone(state);
    let worker = Arc::clone(controller);
    let weak = ui.as_weak();
    ui.on_desktop_batch(move || {
        if let Some(ui) = weak.upgrade() {
            discover(&ui, &shared, &worker, None);
        }
    });
}

/// A directory error is never evidence of a missing cover.
fn missing_cover(folder: &Path) -> std::io::Result<bool> {
    for entry in fs::read_dir(folder)? {
        let entry = entry?;
        if entry
            .file_name()
            .to_string_lossy()
            .to_ascii_lowercase()
            .starts_with("cover.")
        {
            return Ok(false);
        }
    }
    Ok(true)
}

fn discover(
    ui: &AppWindow,
    shared: &Arc<Mutex<ApplicationState>>,
    worker: &Arc<ScanController>,
    key: Option<&str>,
) {
    let single = key.is_some();
    let (epoch, folders) = {
        let Ok(mut app) = shared.lock() else { return };
        if app.phase != RunPhase::Idle || app.operation_busy {
            return;
        }
        if key.is_none() {
            let Some(name) = app.library.focused_artist.clone() else {
                return;
            };
            if app.library.select_artist_exclusive(&name, false) != SelectionResult::Changed {
                return;
            }
            app.artist_bulk_reprocess_requested = false;
            app.select_artist_appearances_for_run();
        }
        app.scan_scope = ScanScope::Selected;
        let folders = app
            .launch_targets()
            .into_iter()
            .filter(|t| {
                t.compilation_track_path.is_none()
                    && key.is_none_or(|single| single == t.album_key)
                    && !album_key_embed_locked(&app, &t.album_key)
            })
            .map(|t| (t.album_key, t.path))
            .collect::<Vec<_>>();
        app.operation_busy = true;
        app.operation_status = "Checking selected album folders…".into();
        (app.library.selection_epoch, folders)
    };
    let empty = folders.is_empty();
    let weak = ui.as_weak();
    let worker = Arc::clone(worker);
    let state = Arc::clone(shared);
    refresh_weak(&weak, &state);
    std::thread::spawn(move || {
        let mut unreadable = 0;
        let missing = folders
            .into_iter()
            .filter(|(_, path)| match missing_cover(Path::new(path)) {
                Ok(missing) => missing,
                Err(_) => {
                    unreadable += 1;
                    false
                }
            })
            .collect::<Vec<_>>();
        let _ = slint::invoke_from_event_loop(move || {
            let start = {
                let Ok(mut app) = state.lock() else { return };
                app.operation_busy = false;
                if epoch != app.library.selection_epoch || app.phase != RunPhase::Idle {
                    false
                } else if missing.is_empty() {
                    app.operation_status = if unreadable > 0 {
                        format!("Could not check {unreadable} album folders")
                    } else if single && empty {
                        "Album selected".into()
                    } else if single {
                        "Current cover found".into()
                    } else {
                        "No eligible albums missing a cover".into()
                    };
                    false
                } else {
                    true
                }
            };
            if start {
                match worker.start_desktop_review(&missing) {
                    Ok(()) => (),
                    Err(error) => record_action_result(&state, Err(error)),
                }
            }
            refresh_weak(&weak, &state);
        });
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn covers_are_case_insensitive_and_bad_paths_fail_closed() {
        let temp = tempfile::tempdir().unwrap();
        assert!(missing_cover(temp.path()).unwrap());
        fs::write(temp.path().join("COVER.WebP"), b"existing").unwrap();
        assert!(!missing_cover(temp.path()).unwrap());
        assert!(missing_cover(&temp.path().join("unavailable")).is_err());
    }
}
