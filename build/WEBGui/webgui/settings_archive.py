"""Client-scoped Settings backup. Archive entries are logical names."""

from base64 import b64decode, b64encode
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import splined as core
import tomlkit

from .comp_report_policy import (
    activate_comp_report_policy, validate_comp_report_policy, write_comp_report_policy,
)
from .media_state_policy import (
    activate_media_state_policy, validate_media_state_policy, write_media_state_policy,
)
from .media_classification_settings import (
    from_config, shared_snapshot_in_transaction, validate_portable_settings,
)

FORMAT = "SPLINED-SETTINGS-BACKUP/1"
MAX_ARCHIVE_BYTES = 8 * 1024 * 1024
MAX_ENTRY_BYTES = 1024 * 1024
CONTRACTS = (
    "media-state-classification.json", "comp-report-policy.json", "lifecycle-policy.json",
    "media-classification-settings.json", "settings-ui.json",
)
MEDIA_POLICY = "postgres/media-state-classification.json"
COMP_POLICY = "postgres/comp-report-policy.json"
SHARED_SETTINGS = "postgres/media-classification-settings.json"
REQUIRED = {"config.toml", MEDIA_POLICY, COMP_POLICY}
CREDENTIALS = {f"credentials/{name}": name for name in core.FIXED_CREDENTIAL_FILES.values()}
BACKUP_NAME = re.compile(r"SPLINED-WebGUI-Settings-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}\.spl")


def _key(password, salt):
    if not isinstance(password, str) or not 0 < len(password.encode("utf-8")) <= 1024:
        raise ValueError("Enter a backup password of up to 1024 UTF-8 bytes")
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 600_000)


def _encoded(value):
    return b64encode(value).decode("ascii")


def seal(files, password=""):
    _validate_files(files)
    data = json.dumps({"client": "webgui", "files": files}, ensure_ascii=False).encode("utf-8")
    if password == "":
        envelope = {"format": FORMAT, "payload": _encoded(data), "sha256": hashlib.sha256(data).hexdigest()}
    else:
        salt, nonce = os.urandom(16), os.urandom(12)
        encrypted = AESGCM(_key(password, salt)).encrypt(nonce, data, FORMAT.encode("ascii"))
        envelope = {"format": FORMAT, "salt": _encoded(salt), "nonce": _encoded(nonce),
                    "ciphertext": _encoded(encrypted)}
    archive = json.dumps(envelope).encode("utf-8")
    if len(archive) > MAX_ARCHIVE_BYTES:
        raise ValueError("The Settings backup is too large")
    return archive


def _envelope(archive):
    if not isinstance(archive, str) or len(archive.encode("utf-8")) > MAX_ARCHIVE_BYTES:
        raise ValueError("Choose a Settings backup of no more than 8 MiB")
    try:
        envelope = json.loads(archive)
        if not isinstance(envelope, dict) or envelope.get("format") != FORMAT:
            raise ValueError()
        return envelope
    except (ValueError, RecursionError):
        raise ValueError("Choose a full SPLINED Settings backup") from None


def unseal(archive, password=""):
    envelope = _envelope(archive)
    if "ciphertext" in envelope and password == "":
        raise ValueError("Enter the password set on this backup")
    try:
        if set(envelope) == {"format", "payload", "sha256"}:
            data = b64decode(envelope["payload"], validate=True)
            if hashlib.sha256(data).hexdigest() != envelope["sha256"]:
                raise ValueError()
        else:
            salt = b64decode(envelope["salt"], validate=True)
            nonce = b64decode(envelope["nonce"], validate=True)
            encrypted = b64decode(envelope["ciphertext"], validate=True)
            if len(salt) != 16 or len(nonce) != 12:
                raise ValueError()
            data = AESGCM(_key(password, salt)).decrypt(nonce, encrypted, FORMAT.encode("ascii"))
        document = json.loads(data)
    except (InvalidTag, TypeError, KeyError, ValueError, RecursionError):
        raise ValueError("The backup password is incorrect or the backup is damaged") from None
    if not isinstance(document, dict) or document.get("client") != "webgui":
        raise ValueError("Choose a full Settings backup created by WebGUI")
    return _validate_files(document.get("files"))


def reset_archive(runtime, filename, archive):
    envelope = _envelope(archive)
    if set(envelope) != {"format", "salt", "nonce", "ciphertext"}:
        raise ValueError("Choose a password-protected full Settings backup")
    if not runtime.storage or not isinstance(filename, str) or not BACKUP_NAME.fullmatch(filename):
        return False
    path = runtime.storage.path("backup_config_webgui") / filename
    if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("The server backup must be an ordinary file")
    try:
        with path.open("rb") as source:
            if source.read(MAX_ARCHIVE_BYTES + 1) != archive.encode("utf-8"):
                raise ValueError("The server backup differs from the selected file")
    except FileNotFoundError:
        return False
    path.unlink()
    return True


def _validate_files(files):
    allowed = REQUIRED | CREDENTIALS.keys() | {
        *(f"contracts/{name}" for name in CONTRACTS),
        "contracts/storage-paths.json", "browser.json", SHARED_SETTINGS,
    }
    if (not isinstance(files, dict) or not REQUIRED <= files.keys() <= allowed
            or any(not isinstance(text, str) or len(text.encode("utf-8")) > MAX_ENTRY_BYTES
                   for text in files.values())):
        raise ValueError("Settings backup contains a missing, unrecognized, or oversized entry")
    return files


def _json_object(text, label):
    try:
        result = json.loads(text)
    except (ValueError, RecursionError):
        raise ValueError(f"Invalid {label} in Settings backup") from None
    if not isinstance(result, dict):
        raise ValueError(f"Invalid {label} in Settings backup")
    return result


def _browser_preferences(value):
    if not isinstance(value, dict) or set(value) - {"theme", "layout"}:
        raise ValueError("Invalid WebGUI browser preferences")
    if "theme" in value and value["theme"] not in ("default", "dark", "chalk", "light"):
        raise ValueError("Invalid WebGUI theme")
    layout = value.get("layout", {})
    if (not isinstance(layout, dict) or set(layout) - {"library", "review", "candidates"}
            or any(type(size) is not int or not 0 < size <= 20000 for size in layout.values())):
        raise ValueError("Invalid WebGUI layout")
    return value


def _existing_file(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("A Settings backup file must be an ordinary file")
    try:
        with path.open("rb") as source:
            content = source.read(MAX_ENTRY_BYTES + 1)
    except FileNotFoundError:
        return None
    if len(content) > MAX_ENTRY_BYTES:
        raise ValueError("A Settings backup file is too large")
    return content


def export_archive(runtime, schema, browser, password):
    config = _existing_file(runtime.config_file)
    if config is None:
        raise ValueError("Save Setup before creating a Settings backup")
    config_text = config.decode("utf-8")
    saved = _config(config_text)
    runtime.validate(saved)
    files = {"config.toml": config_text, "browser.json": json.dumps(_browser_preferences(browser))}
    with closing(runtime.database.connect()) as db, db:
        db.raw.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        media = db.raw.execute(
            "SELECT policy, revision FROM media_state_classification_policy WHERE singleton"
        ).fetchone()
        comp = db.raw.execute("SELECT policy, revision FROM comp_report_policy WHERE singleton").fetchone()
        if not media or not comp:
            raise ValueError("PostgreSQL Settings policy state is unavailable")
        validate_media_state_policy(media["policy"])
        validate_comp_report_policy(comp["policy"])
        files[MEDIA_POLICY] = json.dumps(media)
        files[COMP_POLICY] = json.dumps(comp)
        if from_config(saved)["sharing_enabled"]:
            shared = db.raw.execute(
                "SELECT settings, revision FROM media_classification_settings WHERE singleton"
            ).fetchone()
            if shared is None or not validate_portable_settings(shared["settings"])["sharing_enabled"]:
                raise ValueError("Shared Media Classification is unavailable")
            files[SHARED_SETTINGS] = json.dumps(shared)
    for name in CONTRACTS:
        files[f"contracts/{name}"] = (schema / name).read_text(encoding="utf-8")
    files["contracts/storage-paths.json"] = Path(__file__).with_name("storage-paths.json").read_text(encoding="utf-8")
    for entry, filename in CREDENTIALS.items():
        data = _existing_file(runtime.credentials / filename)
        if data is not None:
            text = data.decode("utf-8")
            _json_object(text, filename)
            files[entry] = text
    archive = seal(files, password)
    name = f"SPLINED-WebGUI-Settings-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}.spl"
    if runtime.storage:
        core.atomic_write(runtime.storage.path("backup_config_webgui") / name, archive)
    return name, archive


def _config(text):
    try:
        return tomllib.loads(text)
    except ValueError:
        raise ValueError("The backup contains invalid Config v5 TOML") from None


def restore_archive(runtime, archive, password, database_url):
    files = unseal(archive, password)
    cfg = _config(files["config.toml"])
    browser = _browser_preferences(_json_object(files.get("browser.json", "{}"), "browser preferences"))
    media = validate_media_state_policy(_json_object(files[MEDIA_POLICY], "Media State").get("policy"))
    comp = validate_comp_report_policy(_json_object(files[COMP_POLICY], "COMP").get("policy"))
    cfg["media_classification"] = from_config(cfg)
    shared = None
    if cfg["media_classification"]["sharing_enabled"]:
        if SHARED_SETTINGS not in files:
            raise ValueError("The backup is missing the active shared Media Classification revision")
        shared = validate_portable_settings(_json_object(files[SHARED_SETTINGS], "Media Classification").get("settings"))
        if not shared["sharing_enabled"]:
            raise ValueError("The backup contains an invalid shared Media Classification revision")
    for name, text in files.items():
        if name.startswith("contracts/"):
            _json_object(text, "reference contract")
    credentials = {}
    for entry, filename in CREDENTIALS.items():
        if entry in files:
            text = files[entry]
            _json_object(text, filename)
            credentials[runtime.credentials / filename] = text.encode("utf-8")

    # Preserve the receiving installation's connection, authentication and storage identity.
    cfg.pop("storage_root", None)
    if runtime.storage:
        runtime.storage.apply_to(cfg)
    elif "credential_dir" in runtime.cfg.get("credentials", {}):
        cfg.setdefault("credentials", {})["credential_dir"] = runtime.cfg["credentials"]["credential_dir"]
    cfg["database"] = {"url": database_url}
    for key in ("token", "password"):
        cfg.setdefault("webgui", {}).pop(key, None)
        if key in runtime.cfg.get("webgui", {}):
            cfg["webgui"][key] = runtime.cfg["webgui"][key]
    if shared is not None:
        cfg["media_classification"] = deepcopy(shared)
    snapshots = {}

    def persist_settings(validated):
        writes = {**credentials, runtime.config_file: tomlkit.dumps(validated).encode("utf-8")}
        originals = {path: _existing_file(path) for path in writes}
        published = []
        try:
            with closing(runtime.database.connect()) as db, db:
                db.raw.execute("SET LOCAL statement_timeout = '5s'")
                snapshots["media"] = write_media_state_policy(db, media, updated_by="webgui-settings-restore")
                snapshots["comp"] = write_comp_report_policy(db, comp, updated_by="webgui-settings-restore")
                if shared is not None:
                    current = shared_snapshot_in_transaction(db)
                    if current is None:
                        current = shared_snapshot_in_transaction(db, shared)
                    if current[1] != shared:
                        current = shared_snapshot_in_transaction(db, shared, current[0])
                    snapshots["shared"] = current
                for path, data in writes.items():
                    core.atomic_write(path, data)
                    published.append(path)
        except Exception as error:
            rollback_failed = False
            for path in reversed(published):
                try:
                    if originals[path] is None:
                        path.unlink()
                    else:
                        core.atomic_write(path, originals[path])
                except OSError:
                    rollback_failed = True
            if rollback_failed:
                raise ValueError("Settings restore failed and some files could not be rolled back. Review this installation before retrying.") from None
            raise ValueError("Settings restore could not publish the files and PostgreSQL revisions") from error

    runtime.save_settings(cfg, persist=persist_settings)
    activate_media_state_policy(snapshots["media"]["policy"])
    activate_comp_report_policy(snapshots["comp"]["policy"], revision=snapshots["comp"]["revision"])
    return snapshots, browser
