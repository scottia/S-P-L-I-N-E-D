//! Windows Desktop profile. Reuse the existing state and native workers.
use super::*;

pub(super) mod album_art;
pub(super) mod comp_report;
pub(super) mod display;
pub(super) mod library;
pub(super) mod profile;

pub(super) fn bind(
    ui: &AppWindow,
    state: &Arc<Mutex<ApplicationState>>,
    controller: &Arc<ScanController>,
) {
    let weak = ui.as_weak();
    let shared = Arc::clone(state);
    ui.on_desktop_project(move || refresh_weak(&weak, &shared));
    album_art::bind(ui, state, controller);
    display::bind(ui);
    profile::bind(ui);
    comp_report::bind(ui);
}
