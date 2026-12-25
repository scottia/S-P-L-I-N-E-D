//! Data only. Explicit local selection, bounded reads and an exact version check.
//! Never import code, paths to other assets, credentials or database settings.
use super::*;
use std::io::Read;

const MAX_BYTES: u64 = 4096;
#[derive(serde::Deserialize)]
#[serde(deny_unknown_fields)]
struct Profile {
    format: u8,
    client_version: String,
    album_width: i32,
    banner_percent: i32,
}

fn parse(bytes: &[u8]) -> Result<Profile, &'static str> {
    if bytes.len() > MAX_BYTES as usize {
        return Err("Desktop profile exceeds 4 KB.");
    }
    let text = std::str::from_utf8(bytes).map_err(|_| "Use a UTF-8 desktop profile.")?;
    let profile: Profile = toml::from_str(text.trim_start_matches('\u{feff}'))
        .map_err(|_| "Invalid desktop profile or unsupported fields.")?;
    if profile.format != 1 || profile.client_version != env!("CARGO_PKG_VERSION") {
        return Err("This profile is for a different Windows version.");
    }
    if !(160..=320).contains(&profile.album_width) || !(25..=55).contains(&profile.banner_percent) {
        return Err("Use an album width of 160–320 and a banner height of 25–55%.");
    }
    Ok(profile)
}

fn load(path: &Path) -> Result<Profile, &'static str> {
    if !path.is_file()
        || !path
            .extension()
            .is_some_and(|e| e.eq_ignore_ascii_case("toml"))
    {
        return Err("Select a TOML file.");
    }
    let mut bytes = Vec::new();
    fs::File::open(path)
        .and_then(|file| file.take(MAX_BYTES + 1).read_to_end(&mut bytes))
        .map_err(|_| "Cannot open this desktop profile.")?;
    parse(&bytes)
}

pub(in super::super) fn bind(ui: &AppWindow) {
    let weak = ui.as_weak();
    ui.on_desktop_profile(move |action| {
        let Some(ui) = weak.upgrade() else { return };
        if ui.get_desktop_loading() {
            return;
        }
        if action == 0 {
            ui.set_desktop_path(SharedString::default());
            ui.set_desktop_width(220);
            ui.set_desktop_banner(43);
            ui.set_desktop_message("Default desktop layout restored.".into());
            return;
        }
        let path = if action == 1 {
            let Some(path) = rfd::FileDialog::new()
                .add_filter("Desktop profile", &["toml"])
                .pick_file()
            else {
                return;
            };
            path
        } else {
            PathBuf::from(ui.get_desktop_path().as_str())
        };
        ui.set_desktop_loading(true);
        ui.set_desktop_message("Reading desktop profile…".into());
        let callback = ui.as_weak();
        std::thread::spawn(move || {
            let result = load(&path);
            let _ = slint::invoke_from_event_loop(move || {
                let Some(ui) = callback.upgrade() else { return };
                ui.set_desktop_loading(false);
                match result {
                    Ok(profile) => {
                        ui.set_desktop_width(profile.album_width);
                        ui.set_desktop_banner(profile.banner_percent);
                        ui.set_desktop_path(path.to_string_lossy().as_ref().into());
                        ui.set_desktop_message("Desktop layout applied.".into());
                    }
                    Err(message) => ui.set_desktop_message(message.into()),
                }
            });
        });
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_supported_layout_values_can_be_applied() {
        let exported = parse(include_bytes!("../../desktop-profile.example.toml")).unwrap();
        assert!(exported.banner_percent > 0);
        let input = format!(
            "format=1\nclient_version='{}'\nalbum_width=216\nbanner_percent=38\n",
            env!("CARGO_PKG_VERSION")
        );
        assert_eq!(parse(input.as_bytes()).unwrap().album_width, 216);
        assert!(parse(input.replace("216", "500").as_bytes()).is_err());
        assert!(parse(input.replace("38", "20").as_bytes()).is_err());
        assert!(parse(input.replace(env!("CARGO_PKG_VERSION"), "0").as_bytes()).is_err());
        assert!(parse(format!("{input}script='unused'").as_bytes()).is_err());
        assert!(parse(&[32; 4097]).is_err());
    }
}
