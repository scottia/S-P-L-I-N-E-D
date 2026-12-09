//! Password-encrypted Settings and credential backups for the Windows client.

use base64::Engine;
use ring::{aead, pbkdf2, rand};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::collections::BTreeMap;
use std::fs;
use std::io::Read;
use std::num::NonZeroU32;
use std::path::{Path, PathBuf};

use crate::backup::RestoredBackup;
use crate::config::Config;
use crate::credential_store::{PROVIDERS, credential_path, load_album_coordination_database_url};
use crate::{comp_report_policy, media_classification_settings, media_state_policy};

const FORMAT: &str = "SPLINED-SETTINGS-BACKUP/1";
const MAX_ARCHIVE: usize = 8 * 1024 * 1024;
const MAX_ENTRY: usize = 1024 * 1024;
const LOCAL_MEDIA: &str = "local/media-state-classification.json";
const LOCAL_COMP: &str = "local/comp-report-policy.json";
const POSTGRES_MEDIA: &str = "postgres/media-state-classification.json";
const POSTGRES_COMP: &str = "postgres/comp-report-policy.json";
const POSTGRES_SETTINGS: &str = "postgres/media-classification-settings.json";
const CONTRACTS: &[(&str, &str)] = &[
    (
        "contracts/media-state-classification.json",
        include_str!("../../../schema/media-state-classification.json"),
    ),
    (
        "contracts/comp-report-policy.json",
        include_str!("../../../schema/comp-report-policy.json"),
    ),
    (
        "contracts/media-classification-settings.json",
        include_str!("../../../schema/media-classification-settings.json"),
    ),
    (
        "contracts/lifecycle-policy.json",
        include_str!("../../../schema/lifecycle-policy.json"),
    ),
    (
        "contracts/settings-ui.json",
        include_str!("../../../schema/settings-ui.json"),
    ),
    (
        "contracts/storage-paths.json",
        include_str!("../../WEBGui/webgui/storage-paths.json"),
    ),
];

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Envelope {
    format: String,
    salt: String,
    nonce: String,
    ciphertext: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PlainEnvelope {
    format: String,
    payload: String,
    sha256: String,
}

#[derive(Serialize, Deserialize)]
struct Document {
    client: String,
    files: BTreeMap<String, String>,
}

fn key(password: &str, salt: &[u8]) -> Result<aead::LessSafeKey, String> {
    if password.is_empty() || password.len() > 1024 {
        return Err("Enter a backup password of up to 1024 UTF-8 bytes.".into());
    }
    let mut bytes = [0; 32];
    pbkdf2::derive(
        pbkdf2::PBKDF2_HMAC_SHA256,
        NonZeroU32::new(600_000).expect("nonzero iterations"),
        salt,
        password.as_bytes(),
        &mut bytes,
    );
    let key = aead::UnboundKey::new(&aead::AES_256_GCM, &bytes);
    bytes.fill(0);
    key.map(aead::LessSafeKey::new)
        .map_err(|_| "Unable to initialize Settings backup encryption.".into())
}

fn seal(files: BTreeMap<String, String>, password: &str) -> Result<String, String> {
    let mut bytes = serde_json::to_vec(&Document {
        client: "windows".into(),
        files,
    })
    .map_err(|_| "Unable to encode Settings backup.")?;
    let base64 = base64::engine::general_purpose::STANDARD;
    if password.is_empty() {
        let archive = serde_json::to_string(&PlainEnvelope {
            format: FORMAT.into(),
            payload: base64.encode(&bytes),
            sha256: crate::storage::sha256_hex(&bytes),
        }).map_err(|_| "Unable to encode Settings backup.")?;
        return archive_size(archive);
    }
    let random = rand::SystemRandom::new();
    let salt = rand::generate::<[u8; 16]>(&random)
        .map_err(|_| "Unable to generate Settings backup salt.")?
        .expose();
    let nonce = rand::generate::<[u8; 12]>(&random)
        .map_err(|_| "Unable to generate Settings backup nonce.")?
        .expose();
    key(password, &salt)?
        .seal_in_place_append_tag(
            aead::Nonce::assume_unique_for_key(nonce),
            aead::Aad::from(FORMAT),
            &mut bytes,
        )
        .map_err(|_| "Unable to encrypt Settings backup.")?;
    let archive = serde_json::to_string(&Envelope {
        format: FORMAT.into(),
        salt: base64.encode(salt),
        nonce: base64.encode(nonce),
        ciphertext: base64.encode(bytes),
    })
    .map_err(|_| "Unable to encode encrypted Settings backup.")?;
    archive_size(archive)
}

fn archive_size(archive: String) -> Result<String, String> {
    if archive.len() > MAX_ARCHIVE {
        return Err("The Settings backup is too large.".into());
    }
    Ok(archive)
}

pub(crate) fn matches(body: &str) -> bool {
    #[derive(Deserialize)]
    struct Header<'a> {
        format: &'a str,
    }
    serde_json::from_str::<Header<'_>>(body).is_ok_and(|header| header.format == FORMAT)
}

fn unseal(body: &str, password: &str) -> Result<Document, String> {
    if body.len() > MAX_ARCHIVE {
        return Err("Choose a Settings backup of no more than 8 MiB.".into());
    }
    if let Ok(envelope) = serde_json::from_str::<PlainEnvelope>(body) {
        let bytes = base64::engine::general_purpose::STANDARD
            .decode(envelope.payload).map_err(|_| "The Settings backup is damaged.")?;
        if envelope.format != FORMAT || crate::storage::sha256_hex(&bytes) != envelope.sha256 {
            return Err("The Settings backup is damaged.".into());
        }
        return windows_document(&bytes);
    }
    let invalid = "Choose a full SPLINED Settings backup.";
    let envelope: Envelope = serde_json::from_str(body).map_err(|_| invalid)?;
    if envelope.format != FORMAT {
        return Err(invalid.into());
    }
    let base64 = base64::engine::general_purpose::STANDARD;
    let salt = base64.decode(envelope.salt).map_err(|_| invalid)?;
    let nonce: [u8; 12] = base64
        .decode(envelope.nonce)
        .map_err(|_| invalid)?
        .try_into()
        .map_err(|_| invalid)?;
    if salt.len() != 16 {
        return Err(invalid.into());
    }
    if password.is_empty() {
        return Err("This SPLINED backup requires a password.".into());
    }
    let mut bytes = base64.decode(envelope.ciphertext).map_err(|_| invalid)?;
    let data = key(password, &salt)?
        .open_in_place(
            aead::Nonce::assume_unique_for_key(nonce),
            aead::Aad::from(FORMAT),
            &mut bytes,
        )
        .map_err(|_| "The backup password is incorrect or the backup is damaged.")?;
    windows_document(data)
}

fn windows_document(data: &[u8]) -> Result<Document, String> {
    let document: Document =
        serde_json::from_slice(data).map_err(|_| "The Settings backup contents are invalid.")?;
    if document.client != "windows" {
        return Err("Choose a full Settings backup created by Windows.".into());
    }
    Ok(document)
}

#[derive(Clone)]
pub struct BackupPasswordReset {
    path: PathBuf,
    digest: String,
}

impl BackupPasswordReset {
    pub fn inspect(path: &Path) -> Result<Self, String> {
        if !path.is_absolute()
            || path.components().any(|part| part == std::path::Component::ParentDir)
            || !path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("spl"))
        {
            return Err("Choose the password-protected Settings backup (.SPL).".into());
        }
        let file = fs::File::open(path).map_err(|error| format!("Unable to open the selected backup: {error}"))?;
        if !fs::symlink_metadata(path).is_ok_and(|metadata| metadata.is_file()) {
            return Err("Choose a regular Settings backup file.".into());
        }
        let bytes = reset_backup_bytes(&file)?;
        let text = std::str::from_utf8(&bytes).map_err(|_| "Invalid Settings backup.")?;
        let modern = serde_json::from_str::<Envelope>(text)
            .is_ok_and(|envelope| envelope.format == FORMAT && !envelope.ciphertext.is_empty());
        if !modern && !crate::backup::protected_settings_archive(text) {
            return Err("Choose a password-protected Windows Settings backup.".into());
        }
        Ok(Self { path: path.to_owned(), digest: crate::storage::sha256_hex(&bytes) })
    }

    #[cfg(windows)]
    pub fn delete(&self) -> Result<(), String> {
        use std::os::windows::{fs::{MetadataExt, OpenOptionsExt}, io::AsRawHandle};
        use windows_sys::Win32::Foundation::GENERIC_READ;
        use windows_sys::Win32::Storage::FileSystem::{
            DELETE, FILE_ATTRIBUTE_REPARSE_POINT, FILE_DISPOSITION_INFO,
            FILE_FLAG_OPEN_REPARSE_POINT, FileDispositionInfo, SetFileInformationByHandle,
        };
        let file = fs::OpenOptions::new()
            .access_mode(GENERIC_READ | DELETE)
            .share_mode(0)
            .custom_flags(FILE_FLAG_OPEN_REPARSE_POINT)
            .open(&self.path)
            .map_err(|error| format!("Unable to open the selected backup for removal: {error}"))?;
        let metadata = file.metadata().map_err(|error| error.to_string())?;
        if metadata.file_attributes() & FILE_ATTRIBUTE_REPARSE_POINT != 0 {
            return Err("The selected backup is a filesystem link.".into());
        }
        self.verify(&file)?;
        // Delete through the verified handle while concurrent writes and renames are denied.
        let disposition = FILE_DISPOSITION_INFO { DeleteFile: true.into() };
        if unsafe {
            SetFileInformationByHandle(file.as_raw_handle(), FileDispositionInfo,
                std::ptr::from_ref(&disposition).cast(), std::mem::size_of_val(&disposition) as u32)
        } == 0
        {
            return Err(format!("Unable to delete the selected backup: {}", std::io::Error::last_os_error()));
        }
        Ok(())
    }

    #[cfg(not(windows))]
    pub fn delete(&self) -> Result<(), String> {
        if !fs::symlink_metadata(&self.path).is_ok_and(|metadata| metadata.is_file()) {
            return Err("Choose a regular Settings backup file.".into());
        }
        let file = fs::File::open(&self.path).map_err(|error| error.to_string())?;
        self.verify(&file)?;
        fs::remove_file(&self.path).map_err(|error| error.to_string())
    }

    fn verify(&self, file: &fs::File) -> Result<(), String> {
        if crate::storage::sha256_hex(&reset_backup_bytes(file)?) != self.digest {
            return Err("The backup has changed since confirmation opened. Select it again.".into());
        }
        Ok(())
    }
}

fn reset_backup_bytes(file: &fs::File) -> Result<Vec<u8>, String> {
    let mut bytes = Vec::new();
    if !file.metadata().is_ok_and(|metadata| metadata.is_file()) {
        return Err("Choose a regular Settings backup file.".into());
    }
    file.take((MAX_ARCHIVE + 1) as u64).read_to_end(&mut bytes)
        .map_err(|error| format!("Unable to read the selected backup: {error}"))?;
    if bytes.len() > MAX_ARCHIVE {
        return Err("Choose a Settings backup of no more than 8 MiB.".into());
    }
    Ok(bytes)
}

fn read_file(path: &Path) -> Result<Option<Vec<u8>>, String> {
    match fs::symlink_metadata(path) {
        Ok(metadata) if metadata.is_file() => {}
        Ok(_) => return Err("A Settings backup file must be an ordinary file.".into()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(format!("Unable to inspect a Settings backup file: {error}")),
    }
    let mut bytes = Vec::new();
    fs::File::open(path)
        .and_then(|file| file.take((MAX_ENTRY + 1) as u64).read_to_end(&mut bytes))
        .map_err(|error| format!("Unable to read a Settings backup file: {error}"))?;
    if bytes.len() > MAX_ENTRY {
        return Err("A Settings backup file is too large.".into());
    }
    Ok(Some(bytes))
}

fn file_text(path: &Path) -> Result<Option<String>, String> {
    read_file(path)?
        .map(String::from_utf8)
        .transpose()
        .map_err(|_| "A Settings backup file is not valid UTF-8.".into())
}

fn json_object(text: &str) -> Result<Value, String> {
    let value: Value =
        serde_json::from_str(text).map_err(|_| "A Settings backup JSON is invalid.")?;
    if !value.is_object() {
        return Err("A Settings backup JSON must contain an object.".into());
    }
    Ok(value)
}

fn client_files(config: &Config) -> Result<BTreeMap<String, PathBuf>, String> {
    let mut targets = BTreeMap::from([
        (LOCAL_MEDIA.into(), media_state_policy::policy_path(config)?),
        (LOCAL_COMP.into(), comp_report_policy::policy_path(config)?),
    ]);
    for provider in PROVIDERS {
        let path = credential_path(config, provider)?;
        let name = path
            .file_name()
            .and_then(|value| value.to_str())
            .ok_or_else(|| "A Settings credential filename is invalid.".to_string())?;
        targets.insert(format!("credentials/{name}"), path);
    }
    Ok(targets)
}

fn read_postgres(config: &Config, files: &mut BTreeMap<String, String>) -> Result<(), String> {
    if !config.scan.postgres_coordination {
        return Ok(());
    }
    let unavailable =
        "PostgreSQL policy revisions are unavailable. Settings backup was not created.";
    let url = load_album_coordination_database_url(config)
        .map_err(|_| unavailable)?
        .ok_or(unavailable)?;
    let runtime = tokio::runtime::Builder::new_current_thread()
        .enable_all()
        .build()
        .map_err(|_| unavailable)?;
    let (media, comp, shared) = runtime
        .block_on(async {
            tokio::time::timeout(std::time::Duration::from_secs(10), async {
                let pool = crate::override_coordination::connect_pool(&url).await?;
                let mut transaction = pool.begin().await.map_err(|_| unavailable)?;
                sqlx::query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                    .execute(&mut *transaction)
                    .await
                    .map_err(|_| unavailable)?;
                // Archive the complete row JSON. Runtime readers project just the fields
                // consumed by Windows and may omit reference fields from these policies.
                let (media, media_revision, comp, comp_revision): (String, i64, String, i64) =
                    sqlx::query_as(
                        "SELECT media.policy::text, media.revision, comp.policy::text, comp.revision \
                         FROM media_state_classification_policy media CROSS JOIN comp_report_policy comp \
                         WHERE media.singleton AND comp.singleton",
                    )
                    .fetch_one(&mut *transaction)
                    .await
                    .map_err(|_| unavailable)?;
                media_state_policy::validate_policy(&media)?;
                comp_report_policy::validate_policy(&comp)?;
                let shared = if config.media_classification.sharing_enabled {
                    let (settings, revision): (String, i64) = sqlx::query_as(
                        "SELECT settings::text, revision FROM media_classification_settings WHERE singleton",
                    )
                    .fetch_one(&mut *transaction)
                    .await
                    .map_err(|_| unavailable)?;
                    let validated: media_classification_settings::MediaClassificationSettings =
                        serde_json::from_str(&settings).map_err(|_| unavailable)?;
                    validated.validate_portable()?;
                    if !validated.sharing_enabled {
                        return Err(unavailable.into());
                    }
                    Some((json_object(&settings)?, revision))
                } else {
                    None
                };
                transaction.commit().await.map_err(|_| unavailable)?;
                Ok::<_, String>(((media, media_revision), (comp, comp_revision), shared))
            })
            .await
        })
        .map_err(|_| unavailable)?
        .map_err(|_| unavailable)?;
    files.insert(
        POSTGRES_MEDIA.into(),
        json!({
            "policy": json_object(&media.0)?, "revision": media.1
        })
        .to_string(),
    );
    files.insert(
        POSTGRES_COMP.into(),
        json!({
            "policy": json_object(&comp.0)?, "revision": comp.1
        })
        .to_string(),
    );
    if let Some((settings, revision)) = shared {
        files.insert(
            POSTGRES_SETTINGS.into(),
            json!({
                "settings": settings, "revision": revision
            })
            .to_string(),
        );
    }
    Ok(())
}

pub fn export(path: &Path, config: &Config, password: &str) -> Result<PathBuf, String> {
    let layout = crate::portable::app_layout()?;
    export_at(path, config, password, &layout.config_file, &layout.ui_file)
}

fn export_at(
    path: &Path,
    config: &Config,
    password: &str,
    config_file: &Path,
    ui_file: &Path,
) -> Result<PathBuf, String> {
    let mut files = BTreeMap::new();
    for (name, source) in [("config.toml", config_file), ("ui.toml", ui_file)] {
        files.insert(
            name.into(),
            file_text(source)?
                .ok_or_else(|| format!("Save Windows Settings before backing up {name}."))?,
        );
    }
    crate::config::parse_config(&files["config.toml"])
        .map_err(|_| "Save a valid Config v5 before backing up Settings.")?;
    toml::from_str::<crate::settings::UiPreferences>(&files["ui.toml"])
        .map_err(|_| "Save valid Interface Settings before backing up Settings.")?;
    for (name, path) in client_files(config)? {
        if let Some(text) = file_text(&path)? {
            json_object(&text)?;
            if name == LOCAL_MEDIA {
                media_state_policy::validate_policy(&text)?;
            }
            if name == LOCAL_COMP {
                comp_report_policy::validate_policy(&text)?;
            }
            files.insert(name, text);
        }
    }
    for (name, text) in CONTRACTS {
        files.insert((*name).into(), (*text).into());
    }
    read_postgres(config, &mut files)?;
    let archive = seal(files, password)?;
    crate::safe_write::replace_text_file(path, &archive, "Settings backup", |text| {
        unseal(text, password).map(|_| ())
    })?;
    Ok(path.to_path_buf())
}

fn replace(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let label = if path.extension().is_some_and(|ext| ext == "json") {
        "restored Settings credential"
    } else {
        "restored Settings"
    };
    crate::safe_write::replace_binary_file(path, bytes, label, |_| Ok(()))
}

fn publish(writes: &[(PathBuf, String)]) -> Result<(), String> {
    let originals = writes
        .iter()
        .map(|(path, _)| read_file(path))
        .collect::<Result<Vec<_>, _>>()?;
    for (index, (path, content)) in writes.iter().enumerate() {
        if let Err(error) = replace(path, content.as_bytes()) {
            let mut rollback_failed = false;
            for ((path, _), original) in writes[..=index].iter().zip(&originals).rev() {
                let result = match original {
                    Some(data) => replace(path, data),
                    None if path.exists() => fs::remove_file(path).map_err(|err| err.to_string()),
                    None => Ok(()),
                };
                rollback_failed |= result.is_err();
            }
            return if rollback_failed {
                Err("Settings restore failed and some files could not be rolled back. Review this installation before retrying.".into())
            } else {
                Err(error)
            };
        }
    }
    Ok(())
}

pub(crate) fn restore(body: &str, password: &str) -> Result<RestoredBackup, String> {
    let layout = crate::portable::app_layout()?;
    let root = crate::portable::state_root()?;
    restore_at(body, password, &root, layout.config_file, layout.ui_file)
}

fn restore_at(
    body: &str,
    password: &str,
    root: &Path,
    config_file: PathBuf,
    ui_file: PathBuf,
) -> Result<RestoredBackup, String> {
    let document = unseal(body, password)?;
    let config_text = document
        .files
        .get("config.toml")
        .ok_or("Settings backup is missing config.toml.")?;
    let interface = document
        .files
        .get("ui.toml")
        .ok_or("Settings backup is missing ui.toml.")?;
    let (config_text, config) =
        crate::settings::prepare_config_restore(config_text, root, &config_file)?;
    toml::from_str::<crate::settings::UiPreferences>(interface)
        .map_err(|_| "Settings backup contains invalid Windows Interface Settings.")?;
    let targets = client_files(&config)?;
    let mut writes = Vec::new();
    for (name, data) in &document.files {
        if data.len() > MAX_ENTRY {
            return Err("Settings backup contains an oversized entry.".into());
        }
        if name == "config.toml" || name == "ui.toml" {
            continue;
        }
        let value = json_object(data)?;
        if name == LOCAL_MEDIA {
            media_state_policy::validate_policy(data)?;
        } else if name == LOCAL_COMP {
            comp_report_policy::validate_policy(data)?;
        }
        // PostgreSQL records and bundled contracts are references in Windows recovery.
        if let Some(path) = targets.get(name) {
            writes.push((path.clone(), data.clone()));
        } else if name == POSTGRES_MEDIA {
            media_state_policy::validate_policy(&value["policy"].to_string())?;
        } else if name == POSTGRES_COMP {
            comp_report_policy::validate_policy(&value["policy"].to_string())?;
        } else if name == POSTGRES_SETTINGS {
            let settings: media_classification_settings::MediaClassificationSettings =
                serde_json::from_value(value["settings"].clone())
                    .map_err(|_| "Settings backup contains invalid shared Media Classification.")?;
            settings.validate_portable()?;
        } else if !CONTRACTS.iter().any(|(contract, _)| name == contract) {
            return Err("Settings backup contains an unrecognized entry.".into());
        }
    }
    writes.push((ui_file, interface.clone()));
    writes.push((config_file, config_text));
    publish(&writes)?;
    Ok(RestoredBackup {
        config,
        interface_restored: true,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn full_backup_restores_windows_settings_and_credentials_at_receiving_root() {
        let fixture = tempfile::tempdir().unwrap();
        let old = crate::storage::Storage::new(fixture.path().join("old/v2_common")).unwrap();
        let new = crate::storage::Storage::new(fixture.path().join("new/v2_common")).unwrap();
        let music = fixture.path().join("music");
        fs::create_dir(&music).unwrap();
        let mut config = Config::default();
        config.library.music_library = music.display().to_string();
        config.scan.sqlite_shared = true;
        config.apply_storage(&old);
        let directory = old.root().join("_config/windows");
        fs::create_dir_all(&directory).unwrap();
        let config_file = directory.join("config.toml");
        fs::write(&config_file, toml::to_string(&config).unwrap()).unwrap();
        let interface = directory.join("ui.toml");
        let ui = "appearance = \"Chalk\"\nartist_filter = \"Fixture Artist\"\n";
        fs::write(&interface, ui).unwrap();
        let credentials = client_files(&config).unwrap();
        let credential = &credentials["credentials/discogs.json"];
        fs::create_dir_all(credential.parent().unwrap()).unwrap();
        let secret = r#"{"token":"fixture-secret-token"}"#;
        fs::write(credential, secret).unwrap();
        let comp = CONTRACTS
            .iter()
            .find(|(name, _)| *name == "contracts/comp-report-policy.json")
            .unwrap()
            .1;
        fs::write(&credentials[LOCAL_COMP], comp).unwrap();

        let path = fixture.path().join("fixture.spl");
        let plain_path = fixture.path().join("no-password.spl");
        export_at(&plain_path, &config, "", &config_file, &interface).unwrap();
        let plain = fs::read_to_string(&plain_path).unwrap();
        assert_eq!(unseal(&plain, "").unwrap().files["credentials/discogs.json"], secret);
        assert!(BackupPasswordReset::inspect(&plain_path).is_err());
        export_at(&path, &config, "fixture password", &config_file, &interface).unwrap();
        let archive = fs::read_to_string(path).unwrap();
        assert!(!archive.contains("fixture-secret-token"));
        assert!(matches(&archive));
        let contents = unseal(&archive, "fixture password").unwrap();
        assert_eq!(contents.files["ui.toml"], ui);
        assert_eq!(contents.files["credentials/discogs.json"], secret);
        assert_eq!(contents.files[LOCAL_COMP], comp);
        assert!(
            CONTRACTS
                .iter()
                .all(|(name, _)| contents.files.contains_key(*name))
        );

        let new_config = new.root().join("_config/windows/config.toml");
        let new_ui = new.root().join("_config/windows/ui.toml");
        let restore = |archive: &str, password: &str| {
            restore_at(
                archive,
                password,
                fixture.path(),
                new_config.clone(),
                new_ui.clone(),
            )
        };
        assert!(restore(&archive, "wrong password").is_err());
        let mut bad = contents.files;
        bad.insert("credentials/../outside.json".into(), "{}".into());
        assert!(restore(&seal(bad, "fixture password").unwrap(), "fixture password").is_err());
        assert!(!new_config.exists());
        assert!(!new_ui.exists());
        let restored = restore(&archive, "fixture password").unwrap();
        assert!(restored.interface_restored);
        assert!(restored.config.scan.sqlite_shared);
        assert_eq!(Path::new(&restored.config.storage_root), new.root());
        assert_eq!(fs::read_to_string(&new_ui).unwrap(), ui);
        let restored_paths = client_files(&restored.config).unwrap();
        assert_eq!(
            fs::read_to_string(&restored_paths["credentials/discogs.json"]).unwrap(),
            secret
        );
        assert_eq!(
            fs::read_to_string(&restored_paths[LOCAL_COMP]).unwrap(),
            comp
        );
        assert_eq!(fs::read_to_string(credential).unwrap(), secret);
        assert!(restore(&plain, "").unwrap().interface_restored);
        let mut damaged: PlainEnvelope = serde_json::from_str(&plain).unwrap();
        damaged.sha256 = "0".repeat(64);
        assert!(unseal(&serde_json::to_string(&damaged).unwrap(), "").is_err());
    }

    #[test]
    fn reset_deletes_only_the_confirmed_protected_backup() {
        let fixture = tempfile::tempdir().unwrap();
        let chosen = fixture.path().join("selected.SPL");
        let other = fixture.path().join("other.spl");
        let original = seal(BTreeMap::new(), "forgotten").unwrap();
        let different = seal(BTreeMap::new(), "different").unwrap();
        fs::write(&chosen, &original).unwrap();
        fs::write(&other, &original).unwrap();
        let reset = BackupPasswordReset::inspect(&chosen).unwrap();
        // Canceling after inspection leaves even byte-identical neighboring archives intact.
        assert_eq!(fs::read_to_string(&chosen).unwrap(), original);
        fs::write(&chosen, &different).unwrap();
        assert!(reset.delete().unwrap_err().contains("changed since confirmation"));
        assert_eq!(fs::read_to_string(&chosen).unwrap(), different);
        BackupPasswordReset::inspect(&chosen).unwrap().delete().unwrap();
        assert!(!chosen.exists());
        assert_eq!(fs::read_to_string(&other).unwrap(), original);
    }
}
