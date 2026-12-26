"""First-run setup. Only this command creates the WebGUI installation."""
from pathlib import Path
import argparse
import json
import secrets
import tomllib
import uuid

from .storage import Storage, local_path


def settings(storage):
    cfg = tomllib.loads(storage.config_file.read_text(encoding="utf-8"))
    uuid.UUID(cfg["installation"])
    if not isinstance(cfg["navidrome"], str):
        raise ValueError("Use an empty source or a Navidrome server and library")
    if type(cfg.get("navidrome_api", False)) is not bool or (cfg.get("navidrome_api") and not cfg["navidrome"]):
        raise ValueError("Connected mode needs a Navidrome library scope")
    if Path(cfg["comp_folder"]).anchor or ".." in Path(cfg["comp_folder"]).parts:
        raise ValueError("Use a relative compilation folder")
    if not 64 <= cfg["side"] <= 4096:
        raise ValueError("Choose an embedded side between 64 and 4096 pixels")
    return cfg


def setup(root, music, comp_folder, side, *, external_postgres=False):
    storage = Storage(root)
    data = storage.path("pgdata")
    if storage.config_file.exists() or (data.exists() and any(data.iterdir())):
        raise ValueError("Use an empty WebGUI setup directory")
    if not 64 <= side <= 4096 or not music:
        raise ValueError("Check the music path and requested size")
    if Path(comp_folder).anchor or ".." in Path(comp_folder).parts:
        raise ValueError("Use a relative compilation folder")
    storage.setup()
    for key in (() if external_postgres else ("postgres",)):
        path = storage.credential(key)
        with path.open("x", encoding="ascii") as handle:
            path.chmod(0o600)
            handle.write(secrets.token_urlsafe(32))
    with storage.config_file.open("x", encoding="utf8") as config:
        config.write(f'installation = "{uuid.uuid4()}"\n')
        config.write(f'music = {json.dumps(str(music), ensure_ascii=False)}\n')
        config.write(f'comp_folder = {json.dumps(comp_folder, ensure_ascii=False)}\n')
        config.write(f'side = {side}\nnavidrome = ""\n')
    return storage


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--music", default="/music")
    parser.add_argument("--comp-folder", default="Compilations")
    parser.add_argument("--side", type=int, default=1200)
    args = parser.parse_args()
    location = setup(args.root, args.music, args.comp_folder, args.side)
    print("WebGUI settings:", location.config_file)
    print("Open WebGUI and use SPLINED_WEB_TOKEN to create your administrator account.")
