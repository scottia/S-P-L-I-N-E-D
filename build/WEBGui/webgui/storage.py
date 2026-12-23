"""Installation storage paths shared by the WebGUI and the artwork worker."""

import json
import os
from hashlib import sha256
from pathlib import Path

PATHS = json.loads(Path(__file__).with_name("storage-paths.json").read_text(encoding="utf-8"))
WEB_PATHS = {key for key in PATHS if "sqlite" not in key and not key.endswith("_windows") and key != "diagnostics"}
WORKSPACES = {
    "web-candidates": "album_art_candidates",
    "artist-candidates": "artist_art_candidates",
    "comp-work": "comp_work",
    "prepared-previews": "prepared_previews",
    "prepared-comp": "prepared_comp",
    "uploads": "uploads",
    "web-images": "web_images",
}


def navidrome_artwork_filename(server, cover_id, size):
    identity = f"{server.strip().rstrip('/')}\n{cover_id.strip()}\n{size}"
    return f"navidrome-{size}-{sha256(identity.encode()).hexdigest()}.png"


def sample_component(value):
    whitespace = " \t\n\r\v\f\x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    name = "".join(
        "_" if ord(char) < 32 or 127 <= ord(char) <= 159 or char in '<>:"/\\|?*' else char
        for char in value.strip(whitespace)
    )
    return name.strip(whitespace).rstrip(" .") or "unknown"


def sample_path(root, artist, album, provider, extension):
    return root / sample_component(artist) / sample_component(album) / f"{sample_component(provider)}.sample.{extension}"



def local_path(path):
    """Reject aliases before opening or creating anything in the installation."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or any(
            p.casefold() == "v2_common" for p in path.parts):
        raise ValueError("Choose a dedicated absolute v4_common location")
    for entry in [*reversed(path.parents), path]:
        if entry.is_symlink() or entry.is_junction():
            raise ValueError(f"Redirected path: {entry}")
    if path.is_file() and path.stat().st_nlink != 1:
        raise ValueError("Linked file is outside the installation")
    return path


class Storage:
    def __init__(self, root):
        self.root = local_path(root)
        if self.root.name != "v4_common":
            raise ValueError("Storage root must end in v4_common")

    def path(self, purpose):
        if purpose not in WEB_PATHS:
            raise KeyError(purpose)
        return local_path(self.root / PATHS[purpose])

    def setup(self):
        for key in WEB_PATHS:
            self.path(key).mkdir(parents=True, exist_ok=True, mode=0o700)
        return self

    def credential(self, name):
        if name not in ("postgres", "admin", "navidrome"):
            raise ValueError("Unknown credential")
        return local_path(self.path("credentials_webgui") / (name + ".secret"))

    @property
    def config_file(self):
        return local_path(self.path("config_webgui") / "config.toml")

    def workspaces(self):
        return {kind: self.path(purpose) for kind, purpose in WORKSPACES.items()}

    def thumbnail_cache(self):
        mode = "navidrome" if self.credential("navidrome").is_file() else "default_thumb_cache"
        return self.path(mode)


def installation_storage():
    return Storage(os.environ.get("SPLINED_STORAGE_ROOT", "/v4_common"))
