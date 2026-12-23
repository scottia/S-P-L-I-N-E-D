"""Exercise the running splined-dev-v4 image with the CI-only music fixture."""
import base64
import json
import os
from pathlib import Path
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

key = (Path(os.environ["SPLINED_STORAGE_ROOT"])/"_credentials/webgui/admin.secret").read_bytes().strip()
auth = base64.b64encode(b"admin:" + key).decode()
url = "http://127.0.0.1:" + os.environ.get("SPLINEDEV4_PORT", "9757")


def call(path, body=None):
    req = Request(url+path, data=json.dumps(body).encode() if body is not None else None,
                  headers={"Authorization":"Basic "+auth, "X-Splined":"review",
                           "Content-Type":"application/json"})
    with urlopen(req, timeout=8) as response:
        return json.load(response)


for attempt in range(45):
    try:
        if call("/tracks") != []:
            raise RuntimeError("The test library is not empty")
        break
    except (URLError, TimeoutError, ConnectionError):
        if attempt == 44:
            raise
        time.sleep(2)
if call("/refresh", {}) != {"tracks":2}:
    raise RuntimeError("Failed to index the test library")
row = call("/tracks")[0]
if not row["compilation"] or row["album_key"] != "folder:Record":
    raise RuntimeError("No matching local recording")
choice = {k:row[k] for k in ("target","album_key","cover")}
review = call("/preview", choice)
if call("/embed", dict(choice, token=review["token"])) != {"verified":True}:
    raise RuntimeError("The test picture did not verify")
from webgui.backend.artwork import verify_front
verify_front(Path(os.environ["MEDIADIR3"])/choice["target"], base64.b64decode(review["image"]))
print("Verified the COMP picture in the disposable library.")
