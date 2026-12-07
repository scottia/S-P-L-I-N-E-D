"""Installation storage paths shared by the server and its processing backend."""

import json
import os
from hashlib import sha256
from pathlib import Path

PATHS = json.loads(Path(__file__).with_name("storage-paths.json").read_text(encoding="utf-8"))
WORKSPACES = {
    "web-candidates": "album_art_candidates",
    "artist-candidates": "artist_art_candidates",
    "comp-work": "comp_work",
    "prepared-previews": "prepared_previews",
    "prepared-comp": "prepared_comp",
    "uploads": "uploads",
    "web-images": "web_images",
}
OLD_SETTINGS = {
    "scan": ("cache_dir", "temporary_cache_dir", "shared_artist_art_dir", "log_dir", "history_dir"),
    "credentials": ("credential_dir",),
    "samples": ("sample_dir",),
    "fanarttv": ("credential_file",),
    "lastfm": ("credential_file",),
    "musicbrainz": ("token_file",),
}


def artist_art_name_key(name):
    from splined_artist_unicode import search_literal

    return "name-" + sha256(search_literal(name).encode()).hexdigest()[:32]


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


class Storage:
    def __init__(self, root):
        root = Path(root)
        if not root.is_absolute() or ".." in root.parts:
            raise ValueError("SPLINED storage_root must be an absolute directory")
        self.root = root.resolve()

    def path(self, purpose):
        path = self.root / PATHS[purpose]
        if not path.resolve().is_relative_to(self.root):
            raise ValueError(f"SPLINED storage path escapes its root: {purpose}")
        return path

    @property
    def config_file(self):
        return self.path("config_webgui") / "config.toml"

    def workspaces(self):
        return {kind: self.path(purpose) for kind, purpose in WORKSPACES.items()}

    def thumbnails(self, kind):
        mode = "navidrome" if (self.path("credentials_webgui") / "navidrome.json").is_file() else "default"
        return self.path(f"{mode}_{kind}")

    def apply_to(self, cfg):
        for table, keys in OLD_SETTINGS.items():
            fields = cfg.get(table)
            if not isinstance(fields, dict):
                continue
            for key in keys:
                fields.pop(key, None)
        cfg["storage_root"] = str(self.root)


def installation_storage():
    selected = os.environ.get("SPLINED_STORAGE_ROOT")
    return Storage(selected or Path("/config/v2_common").absolute())


def configured_storage(config_file, cfg):
    config_file = Path(config_file)
    if config_file.parent.parts[-2:] == ("_config", "webgui"):
        storage = Storage(config_file.parents[2])
        selected = cfg.get("storage_root")
        if selected and Storage(selected).root != storage.root:
            raise ValueError("WebGUI Config v5 storage_root differs from its installation root")
        return storage
    selected = cfg.get("storage_root")
    return Storage(selected) if selected else None
