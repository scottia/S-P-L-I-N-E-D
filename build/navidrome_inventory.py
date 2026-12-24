"""Use the WebGUI inventory and transport for the optional host exporter."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "WEBGui"))
from webgui.navidrome_inventory import inventory, libraries


def client_transport(credential_path: Path):
    # Use the same OpenSubsonic authentication and network limits as WebGUI.
    from webgui.catalog import Catalog
    credential = json.loads(credential_path.read_text(encoding="utf-8"))
    def call(method, **parameters):
        try:
            return Catalog._navidrome_call(Catalog, credential, method, parameters)
        except Exception:
            raise ValueError(f"Navidrome {method} unavailable. Check the provider connection.") from None
    return call
