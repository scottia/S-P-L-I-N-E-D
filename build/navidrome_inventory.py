"""Read an authorized Navidrome inventory through the existing client transport.

The API establishes current access and IDs. Only the selected snapshot supplies
relative file locations. A Subsonic display path is never a filesystem path.
"""
from collections.abc import Callable
from pathlib import Path
import json
import time


def libraries(call: Callable):
    server = call("ping")
    if str(server.get("type", "")).casefold() != "navidrome":
        raise ValueError("Expected a Navidrome server")
    if server.get("openSubsonic"):
        call("getOpenSubsonicExtensions")
    folders = call("getMusicFolders").get("musicFolders") or {}
    return {int(entry["id"]): entry["name"] for entry in folders.get("musicFolder", [])}


def inventory(call, library, *, page_size=1000, max_pages=5000):
    """Read every artist role. getArtists alone returns only album owners."""
    if library not in libraries(call):
        raise PermissionError("Navidrome access to the selected library is unavailable")

    def status():
        scan = call("getScanStatus")["scanStatus"]
        if scan.get("scanning"):
            raise ValueError("Navidrome is scanning. Wait for the next complete inventory.")
        return scan.get("lastScan"), scan.get("count")

    before = status()
    artists = {}
    for _ in range(max_pages):
        result = call("search3", query='""', musicFolderId=library, artistCount=page_size,
                      artistOffset=len(artists), albumCount=0, songCount=0)
        rows = (result.get("searchResult3") or {}).get("artist") or []
        if not rows:
            break
        if len(rows) > page_size:
            raise ValueError("Oversized Navidrome page")
        for item in rows:
            key = item.get("id")
            if not key or key in artists or not item.get("name") or not item.get("roles"):
                raise ValueError("Missing or repeated Navidrome artist identity or roles")
            artists[key] = {field: item[field] for field in (
                "name", "musicBrainzId", "coverArt", "roles", "albumCount", "sortName")
                if field in item}
        time.sleep(0.05)
    else:
        raise ValueError("Navidrome inventory exceeded the paging limit")
    if not artists or status() != before or library not in libraries(call):
        raise ValueError("Navidrome inventory changed during import")
    return artists


def client_transport(credential_path: Path):
    # Use the same OpenSubsonic authentication and network limits as WebGUI.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent / "WEBGui"))
    from webgui.catalog import Catalog
    credential = json.loads(credential_path.read_text(encoding="utf-8"))
    def call(method, **parameters):
        try:
            return Catalog._navidrome_call(Catalog, credential, method, parameters)
        except Exception:
            raise ValueError(f"Navidrome {method} unavailable. Check the provider connection.") from None
    return call
