"""Exercise the running splined-dev-v4 image with the CI-only music fixture."""
import base64
from pathlib import Path
import secrets
import json
import os
from http.cookiejar import CookieJar
import time
from urllib.error import URLError
from urllib.request import Request, build_opener, HTTPCookieProcessor

browser = build_opener(HTTPCookieProcessor(CookieJar()))
headers = {"X-Splined": "review", "Content-Type": "application/json"}
url = "http://127.0.0.1:" + os.environ.get("SPLINEDEV4_PORT", "9757")


def call(path, body=None):
    req = Request(url+path, data=json.dumps(body).encode() if body is not None else None,
                  headers=headers)
    with browser.open(req, timeout=8) as response:
        return json.load(response)


for attempt in range(45):
    try:
        status = call("/api/status")
        break
    except (URLError, TimeoutError, ConnectionError):
        if attempt == 44:
            raise
        time.sleep(2)
if not status["admin_setup_required"]:
    raise RuntimeError("Expected first-run setup")
headers["X-Splined-CSRF"] = status["csrf"]
password = "CI7-" + secrets.token_hex(12)
call("/api/admin/setup", dict(username="tester", password=password,
                              confirmation=password, token=os.environ["SPLINED_WEB_TOKEN"]))
if call("/tracks") != [] or not call("/api/status")["authenticated"]:
    raise RuntimeError("Unexpected initial workspace")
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
