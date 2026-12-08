use super::{AppWindow, CATALOG_INDEX_REFRESH_ACTIVE, NEW_MEDIA_CHECK_REVISION, refresh_weak};
use splined_core::application::ApplicationState;
use splined_core::backup::export_reconciliation_snapshot;
use splined_core::config::Config;
use splined_core::override_coordination::{connect_pool, coordination_database_url};
use splined_core::scan_controller::ScanController;
use sqlx::PgPool;
use std::path::Path;
use std::sync::{
    Arc, Mutex,
    atomic::{AtomicBool, Ordering},
};
use std::time::Duration;

pub(super) async fn poll(
    database_url: String,
    state: Arc<Mutex<ApplicationState>>,
    controller: Arc<ScanController>,
    ui: slint::Weak<AppWindow>,
    stop: Arc<AtomicBool>,
) {
    let mut pool = None;
    while !stop.load(Ordering::Relaxed) {
        if pool.is_none() {
            pool = connect_pool(&database_url).await.ok();
        }
        if let Some(connected) = &pool
            && let Err(error) =
                respond(connected.clone(), &database_url, &state, &controller, &ui).await
        {
            debug_log("poll", "", &error);
            pool = None;
        }
        tokio::time::sleep(Duration::from_secs(if pool.is_some() { 5 } else { 15 })).await;
    }
}

fn debug_log(stage: &str, job_id: &str, message: &str) {
    if let Some(log) = super::UI_DEBUG_LOG_HANDLE.get() {
        log.record(format!(
            "catalog-snapshot stage={stage} job={job_id} {message}"
        ));
    }
}

#[derive(serde::Deserialize)]
struct AlbumAnchor {
    album_key: String,
    path: String,
}

fn snapshot_filename(value: &str) -> bool {
    value
        .strip_prefix("SPLINED-catalog-")
        .and_then(|rest| rest.strip_suffix(".sqlite"))
        .is_some_and(|digest| {
            digest.len() == 24 && digest.bytes().all(|byte| byte.is_ascii_hexdigit())
        })
}

fn matched_anchor_paths(app: &ApplicationState, anchors: &[AlbumAnchor]) -> Vec<String> {
    let root = app.library.local_root.replace('\\', "/").to_lowercase();
    let prefix = format!("{}/", root.trim_end_matches('/'));
    if root.is_empty() {
        return Vec::new();
    }
    app.library
        .albums
        .iter()
        .filter_map(|album| {
            let path = album.snapshot.path.replace('\\', "/").to_lowercase();
            let relative = path.strip_prefix(&prefix)?;
            anchors
                .iter()
                .any(|anchor| {
                    anchor.album_key == album.snapshot.album_key
                        && anchor.path.to_lowercase() == relative
                })
                .then(|| album.snapshot.path.clone())
        })
        .collect()
}

pub(super) async fn respond(
    pool: PgPool,
    database_url: &str,
    state: &Arc<Mutex<ApplicationState>>,
    controller: &Arc<ScanController>,
    ui: &slint::Weak<AppWindow>,
) -> Result<(), String> {
    let requested = sqlx::query_as::<_, (String, String, String, String, bool)>(
        "SELECT id,progress#>>'{catalog_snapshot,token}',progress#>>'{catalog_snapshot,name}',\
         (progress#>'{catalog_snapshot,anchors}')::text, \
         COALESCE(payload->>'deferred_library_review'='true',false) FROM web_jobs \
         WHERE kind='index' AND state='running' AND progress#>>'{catalog_snapshot,state}'='requested' \
         AND (progress#>>'{catalog_snapshot,claim_until}')::bigint>=extract(epoch from now()) \
         ORDER BY created_at LIMIT 1",
    ).fetch_optional(&pool).await.map_err(|error| error.to_string())?;
    let Some((job, token, name, anchors, background)) = requested else {
        return Ok(());
    };
    if !snapshot_filename(&name) {
        return Ok(());
    }
    let anchors: Vec<AlbumAnchor> =
        serde_json::from_str(&anchors).map_err(|error| error.to_string())?;
    if anchors.is_empty() || anchors.len() > 32 {
        return Ok(());
    }
    let eligible = state.lock().ok().and_then(|app| {
        (!app.operation_busy && !controller.is_running())
            .then(|| (app.config.clone(), matched_anchor_paths(&app, &anchors)))
    });
    let Some((config, paths)) = eligible else {
        return Ok(());
    };
    let authorized = database_url.to_owned();
    let (tx, rx) = tokio::sync::oneshot::channel();
    std::thread::spawn(move || {
        let valid = paths.iter().any(|path| Path::new(path).is_dir())
            && coordination_database_url(&config).ok().flatten().as_deref()
                == Some(authorized.as_str());
        let _ = tx.send(valid.then_some(config));
    });
    let Ok(Some(config)) = rx.await else {
        return Ok(());
    };
    if CATALOG_INDEX_REFRESH_ACTIVE
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return Ok(());
    }
    let claimed = sqlx::query(
        "UPDATE web_jobs SET progress=jsonb_set(progress,'{catalog_snapshot}',(progress->'catalog_snapshot') \
         ||jsonb_build_object('state','claimed','heartbeat_until',extract(epoch from now())::bigint+40)),updated_at=now() \
         WHERE id=$1 AND state='running' AND progress#>>'{catalog_snapshot,state}'='requested' \
         AND progress#>>'{catalog_snapshot,token}'=$2 \
         AND (progress#>>'{catalog_snapshot,claim_until}')::bigint>=extract(epoch from now())",
    ).bind(&job).bind(&token).execute(&pool).await;
    match claimed {
        Ok(rows) if rows.rows_affected() == 1 => {}
        other => {
            CATALOG_INDEX_REFRESH_ACTIVE.store(false, Ordering::SeqCst);
            return other.map(|_| ()).map_err(|error| error.to_string());
        }
    }
    debug_log("claimed", &job, "Applying the authorized request");
    NEW_MEDIA_CHECK_REVISION.fetch_add(1, Ordering::SeqCst);
    if let Ok(mut app) = state.lock() {
        app.operation_busy = true;
        app.push_log("Applying Windows library changes requested by WebGUI.".into());
    }
    let (tx, mut rx) = tokio::sync::oneshot::channel();
    let state = Arc::clone(state);
    let controller = Arc::clone(controller);
    let ui = ui.clone();
    let active = Arc::new(AtomicBool::new(true));
    let worker_active = Arc::clone(&active);
    let worker_job = job.clone();
    std::thread::spawn(move || {
        if !background {
            let _ = slint::invoke_from_event_loop({
                let ui = ui.clone();
                move || {
                    if let Some(ui) = ui.upgrade() {
                        ui.set_media_refresh_running(true);
                    }
                }
            });
        }
        let result = apply_and_publish(
            &state,
            &controller,
            &config,
            &anchors,
            &name,
            background,
            &worker_active,
            &worker_job,
        );
        CATALOG_INDEX_REFRESH_ACTIVE.store(false, Ordering::SeqCst);
        let success = result.is_ok();
        if let Ok(mut app) = state.lock() {
            app.operation_busy = false;
            if let Err(error) = &result {
                app.push_log(format!("Windows library synchronization pending: {error}"));
                debug_log("failed", &worker_job, error);
                if !background {
                    app.operation_status = "Windows library synchronization needs attention".into();
                    app.operation_tone = "orange".into();
                }
            } else if !background {
                app.media_refresh_phase = "published".into();
                app.media_refresh_percent = 100;
                app.media_refresh_current_path.clear();
                app.operation_status =
                    "Windows library changes applied and published to WebGUI".into();
                app.operation_tone = "green".into();
            }
        }
        let _ = slint::invoke_from_event_loop(move || {
            if let Some(window) = ui.upgrade() {
                if !background {
                    window.set_media_refresh_running(false);
                }
                if success {
                    window.set_new_media_warning_visible(false);
                }
            }
            refresh_weak(&ui, &state);
        });
        let _ = tx.send(result.ok());
    });
    let digest = loop {
        tokio::select! {
            result = &mut rx => break result.ok().flatten(),
            _ = tokio::time::sleep(Duration::from_secs(5)) => {
                let renewed = sqlx::query(
                    "UPDATE web_jobs SET progress=jsonb_set(progress,'{catalog_snapshot,heartbeat_until}',\
                     to_jsonb(extract(epoch from now())::bigint+40)) \
                     WHERE id=$1 AND state='running' AND progress#>>'{catalog_snapshot,token}'=$2 \
                     AND progress#>>'{catalog_snapshot,state}'='claimed'",
                ).bind(&job).bind(&token).execute(&pool).await;
                match renewed {
                    Ok(rows) if rows.rows_affected() == 0 => active.store(false, Ordering::Release),
                    Err(error) => debug_log("heartbeat", &job, &error.to_string()),
                    _ => {}
                }
            }
        }
    };
    if digest.is_some() {
        debug_log("ready", &job, "Verified snapshot published");
    }
    sqlx::query(
        "UPDATE web_jobs SET progress=jsonb_set(progress,'{catalog_snapshot}',\
         (progress->'catalog_snapshot')||jsonb_build_object('state',$3::text,'sha256',$4::text)),updated_at=now() \
         WHERE id=$1 AND state='running' AND progress#>>'{catalog_snapshot,token}'=$2 \
         AND progress#>>'{catalog_snapshot,state}'='claimed'",
    ).bind(job).bind(token).bind(if digest.is_some() { "ready" } else { "failed" })
        .bind(digest).execute(&pool).await.map_err(|error| error.to_string())?;
    Ok(())
}

fn apply_and_publish(
    state: &Arc<Mutex<ApplicationState>>,
    controller: &ScanController,
    config: &Config,
    anchors: &[AlbumAnchor],
    name: &str,
    background: bool,
    active: &AtomicBool,
    job: &str,
) -> Result<String, String> {
    let verified_paths = || -> Result<Vec<String>, String> {
        let app = state
            .lock()
            .map_err(|_| "The application state is unavailable".to_string())?;
        if app.config.library != config.library
            || app.config.scan.cache_dir != config.scan.cache_dir
        {
            return Err("The Windows catalog configuration changed".into());
        }
        Ok(matched_anchor_paths(&app, anchors))
    };
    if !verified_paths()?
        .iter()
        .any(|path| Path::new(path).is_dir())
    {
        return Err("The Windows music inventory could not be verified".into());
    }
    debug_log("index", job, "Starting checked incremental refresh");
    controller.refresh_library_checked_with_visibility(false, !background, || {
        active.load(Ordering::Acquire)
            && verified_paths().is_ok_and(|paths| paths.iter().any(|path| Path::new(path).is_dir()))
    })?;
    debug_log("export", job, "Incremental refresh completed");
    if !active.load(Ordering::Acquire) {
        return Err("The authorized snapshot request is no longer active".into());
    }
    if !verified_paths()?
        .iter()
        .any(|path| Path::new(path).is_dir())
    {
        return Err("The Windows music inventory became unavailable".into());
    }
    let storage = splined_core::portable::installation_storage()?;
    let path = storage.path("snapshots").join(name);
    Ok(export_reconciliation_snapshot(&path, config)?
        .validation
        .sha256)
}

#[cfg(test)]
mod tests {
    use super::snapshot_filename;

    #[test]
    fn publication_uses_only_the_fixed_snapshot_filename() {
        assert!(snapshot_filename(
            "SPLINED-catalog-0123456789abcdef01234567.sqlite"
        ));
        assert!(!snapshot_filename(
            "../SPLINED-catalog-0123456789abcdef01234567.sqlite"
        ));
        assert!(!snapshot_filename(
            "SPLINED-catalog-0123456789abcdef01234567.sqlite-wal"
        ));
    }
}
