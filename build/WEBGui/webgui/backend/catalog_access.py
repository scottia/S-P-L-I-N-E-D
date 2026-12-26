"""Processing modules must use the active WebGUI PostgreSQL connection."""
def connect_catalog(*args, **kwargs):
    raise RuntimeError("WebGUI runtime required for catalog access")
