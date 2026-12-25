use super::*;
use std::borrow::Cow;

/// Keep search out of the report scope used for verification, saves and counts.
pub(in super::super) fn matching<'a>(
    tracks: &'a [UiCompilationReportRow],
    text: &str,
) -> Cow<'a, [UiCompilationReportRow]> {
    let query = text.trim().to_lowercase();
    if query.is_empty() {
        return Cow::Borrowed(tracks);
    }
    Cow::Owned(
        tracks
            .iter()
            .filter(|row| {
                row.file_name.to_lowercase().contains(&query)
                    || row.album_title.to_lowercase().contains(&query)
            })
            .cloned()
            .collect(),
    )
}

pub(in super::super) fn close_after_save(app: &mut ApplicationState, generation: u64, epoch: u64) {
    if app.compilation_report_generation != generation
        || app.library.selection_epoch != epoch
        || app.compilation_report_artist.is_empty()
        || app.library.focused_artist.as_deref() != Some(app.compilation_report_artist.as_str())
        || app.phase != RunPhase::Idle
    {
        return;
    }
    let tracks = artist_compilation_report_track_ui_rows(app);
    if !tracks.is_empty() && tracks.iter().all(|t| t.recorded && t.status == "Green") {
        close_artist_compilation_report(app);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn query_does_not_change_the_save_scope() {
        let rows = vec![
            UiCompilationReportRow {
                album_title: "Gold".into(),
                file_name: "First".into(),
                ..Default::default()
            },
            UiCompilationReportRow {
                album_title: "Other".into(),
                file_name: "Second".into(),
                ..Default::default()
            },
        ];
        assert_eq!(matching(&rows, "GOLD")[0].file_name, "First");
        assert_eq!(matching(&rows, "second")[0].album_title, "Other");
        assert_eq!(matching(&rows, "").len(), 2);
    }
}

/// Load a visible row's embedded front separately from preview and verification.
/// One worker handles all rows. No folders, providers or databases are queried.
pub(super) fn bind(ui: &AppWindow) {
    let (tx, rx) = std::sync::mpsc::sync_channel::<(String, String)>(64);
    let weak = ui.as_weak();
    let target = weak.clone();
    ui.on_desktop_thumbnail(move |path| {
        if path.is_empty() {
            return;
        }
        let Some(ui) = weak.upgrade() else { return };
        if let Some(row) = ui
            .get_compilation_report_rows()
            .iter()
            .find(|row| !row.album_header && row.path == path)
            && row.artwork.size().width == 0
            && row.status != "Checking"
        {
            let _ = tx.try_send((path.to_string(), row.status.to_string()));
        }
    });
    std::thread::spawn(move || {
        for (path, status) in rx {
            let Some(image) = thumbnail(Path::new(&path)) else {
                continue;
            };
            if target
                .upgrade_in_event_loop(move |ui| {
                    let rows = ui.get_compilation_report_rows();
                    let item = rows.iter().enumerate().find(|(_, row)| {
                        row.path.as_str() == path && row.status.as_str() == status
                    });
                    if let Some((index, mut row)) = item {
                        row.artwork =
                            slint::Image::from_rgba8(slint::SharedPixelBuffer::clone_from_slice(
                                image.as_raw(),
                                image.width(),
                                image.height(),
                            ));
                        rows.set_row_data(index, row);
                    }
                })
                .is_err()
            {
                break;
            }
        }
    });
}

fn thumbnail(path: &Path) -> Option<image::RgbaImage> {
    use lofty::file::TaggedFileExt;
    use lofty::picture::PictureType;
    let file = lofty::read_from_path(path).ok()?;
    let picture = file
        .tags()
        .iter()
        .flat_map(|t| t.pictures())
        .find(|p| p.pic_type() == PictureType::CoverFront)?;
    let mut reader = image::ImageReader::new(Cursor::new(picture.data()))
        .with_guessed_format()
        .ok()?;
    let mut limits = image::Limits::default();
    limits.max_alloc = Some(96 * 1024 * 1024);
    reader.limits(limits);
    Some(reader.decode().ok()?.thumbnail(80, 80).into_rgba8())
}

pub(in super::super) fn retain_images(ui: &AppWindow, rows: &mut [UiCompilationReportRow]) {
    let saved: HashMap<_, _> = ui
        .get_compilation_report_rows()
        .iter()
        .filter(|row| !row.album_header && row.artwork.size().width > 0)
        .map(|row| (row.path, (row.status, row.artwork)))
        .collect();
    for row in rows {
        if let Some((status, image)) = saved.get(&row.path)
            && row.status == *status
        {
            row.artwork = image.clone();
        }
    }
}
