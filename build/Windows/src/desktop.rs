#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod workspace;

fn main() -> Result<(), slint::PlatformError> {
    workspace::run()
}
