"""Resolve application-owned paths from the installation storage root."""

from dataclasses import dataclass
import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
import tempfile

from webgui import source_root


PATHS = json.loads((source_root() / "schema/storage-layout.json").read_text(encoding="utf-8"))
ROOT_ENV = "SPLINED_STORAGE_ROOT"
WORKSPACES = {
    "web-candidates": "album_art_candidates",
    "artist-candidates": "artist_art_candidates",
    "artist-search": "artist_search",
    "musicbrainz-cover-previews": "musicbrainz_cover_previews",
    "embedded-previews": "embedded_previews",
    "comp-work": "comp_work",
    "prepared-previews": "prepared_previews",
    "prepared-comp": "prepared_comp",
    "uploads": "uploads",
    "web-images": "web_images",
}
LEGACY_PATH_KEYS = {
    "scan": ("cache_dir", "temporary_cache_dir", "shared_artist_art_dir", "log_dir", "history_dir"),
    "samples": ("sample_dir",),
    "credentials": ("credential_dir",),
    "fanarttv": ("credential_file",),
    "lastfm": ("credential_file",),
    "musicbrainz": ("token_file",),
}


def relative_reference(value: str) -> PurePosixPath:
    path = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (not value or path.is_absolute() or windows.anchor or "\\" in value
            or any(
                part in {"", ".", ".."} or part.endswith((".", " "))
                or re.search(r'[<>:"|?*\x00-\x1f]', part)
                or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])", part.split(".")[0])
                for part in value.split("/")
            )):
        raise ValueError("Invalid application storage reference")
    return path


def staged_artwork_name(reference: str) -> str:
    relative = relative_reference(reference)
    if len(relative.parts) > 1 and relative.parent.as_posix() != PATHS["staged_artwork"]:
        raise ValueError("Staged artwork reference is outside its approved directory")
    name = relative.name
    if not re.fullmatch(r"[0-9a-f]{32}\.(?:jpg|jpeg|png)", name):
        raise ValueError("Staged artwork reference is invalid")
    return name


@dataclass(frozen=True)
class Storage:
    root: Path

    def __post_init__(self):
        if not self.root.is_absolute() or ".." in self.root.parts or self.root == Path(self.root.anchor):
            raise ValueError("SPLINED storage root must be an absolute installation directory")
        object.__setattr__(self, "root", self.root.absolute())

    def reference(self, value: str) -> Path:
        reference = relative_reference(value)
        candidate = self.root.joinpath(*reference.parts)
        for path in (candidate, *candidate.parents):
            if path == self.root:
                break
            try:
                metadata = path.lstat()
            except FileNotFoundError:
                continue
            if path.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400:
                raise ValueError("SPLINED storage reference crosses a symbolic link")
        return candidate

    def path(self, purpose: str) -> Path:
        return self.reference(PATHS[purpose])

    def workspaces(self) -> dict[str, Path]:
        return {kind: self.path(purpose) for kind, purpose in WORKSPACES.items()}

    def thumbnails(self, variant: str, *, navidrome: bool) -> Path:
        return self.path(f"{'navidrome' if navidrome else 'default'}_{variant}")

    def staged_artwork(self, identifier: str) -> Path:
        return self.path("staged_artwork") / staged_artwork_name(identifier)

    def initialize_asset(self, purpose: str, packaged: Path) -> Path:
        directory = self.path(purpose)
        asset = self.reference(f"{PATHS[purpose]}/{packaged.name}")
        if asset.is_file():
            return asset
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as handle:
            stage = Path(handle.name)
            handle.write(packaged.read_bytes())
            handle.flush()
            os.fsync(handle.fileno())
        try:
            if os.name == "nt":
                stage.rename(asset)
            else:
                os.link(stage, asset)
        except FileExistsError:
            pass
        finally:
            stage.unlink(missing_ok=True)
        return asset

    def config(self, value: dict) -> dict:
        configured = value.get("storage_root")
        if configured is not None and Path(configured).resolve() != self.root:
            raise ValueError("Settings storage root differs from the installation root")
        result = dict(value, storage_root=str(self.root))
        result.pop("configuration_path", None)
        for table, keys in LEGACY_PATH_KEYS.items():
            if isinstance(result.get(table), dict):
                result[table] = {key: item for key, item in result[table].items() if key not in keys}
        return result


def installation_storage() -> Storage:
    configured = os.environ.get(ROOT_ENV)
    return Storage(Path(configured) if configured else Path("/splined/v2_common").absolute())


def configured_storage(config_file: Path, cfg: dict) -> Storage | None:
    location = config_file.absolute()
    if location.parts[-3:] == ("_config", "webgui", "config.toml"):
        storage = Storage(location.parents[2])
        if storage.path("webgui_config") / "config.toml" != location:
            raise ValueError("WebGUI config path crosses a symbolic link")
        storage.config(cfg)
        return storage
    if cfg.get("storage_root") is not None:
        raise ValueError("WebGUI config must be under the approved WebGUI config directory")
    return None
