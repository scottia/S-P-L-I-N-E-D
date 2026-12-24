"""Verify automatic v4 checks and describe the files tested from a v4 revision."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tomllib


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def resolve():
    env = os.environ
    event = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_text())
    trigger = env["GITHUB_EVENT_NAME"]
    require(trigger in ("pull_request", "push"), "Expected automatic v4 validation")
    number = ""
    source = env["GITHUB_SHA"]
    base, head = source, source
    if trigger == "pull_request":
        pr = event["pull_request"]
        number = str(pr["number"])
    if number:
        require(pr["base"]["ref"] == "v4" and
                pr["head"]["repo"]["full_name"] == env["GITHUB_REPOSITORY"],
                "Expected a same-repository PR into v4")
        base, head = pr["base"]["sha"], pr["head"]["sha"]
        parents = git("show", "-s", "--format=%P", source).split()
        require(parents == [base, head], "Unexpected or stale PR merge parents")
        require(git("merge-tree", "--write-tree", base, head) == git("rev-parse", source+"^{tree}"),
                "Proposed merge tree differs from the evaluated source")
    else:
        require(env["GITHUB_REF"] == "refs/heads/v4", "Expected a v4 push")
        base = event["before"]
    require(git("rev-parse", "origin/v4") == (base if number else source),
            "v4 advanced. Start a new evaluation.")
    manifest = tomllib.loads(git("show", source+":build/Windows/Cargo.toml"))
    version = manifest["package"]["version"]
    require(re.fullmatch(r"4\.\d+\.\d+(?:-dev)?", version), "Expected v4 source")
    values = dict(source=source, base=base, head=head, tree=git("rev-parse", source+"^{tree}"),
                  version=version, candidate=f'validation-{env["GITHUB_RUN_ID"]}', pr=number)
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for key, value in values.items():
            print(f"{key}={value}", file=output)
    with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print("### SPLINED v4 validation", file=summary)
        for key, value in values.items():
            print(f"- {key}  `{value or '—'}`", file=summary)


def package(kind):
    env = os.environ
    require(git("rev-parse", "HEAD") == env["SOURCE_COMMIT"], "Wrong checkout")
    windows = kind == "windows"
    root = Path("quick-portable" if windows else "webgui-evaluation")
    files = ["splined.exe"] if windows else [
        "release-assets/splined-webgui-container-image.tar.gz",
        "release-assets/splined-webgui-python.tar.gz",
    ]
    hashes = {}
    for name in files:
        require((root/name).stat().st_size > 0, "Empty evaluation asset")
        with (root/name).open("rb") as stream:
            hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    manifest = dict(
        schema="splined-quick-portable-v1" if windows else "splined-release-build-v1",
        kind=kind, repository=env["GITHUB_REPOSITORY"], workflow_run_id=int(env["GITHUB_RUN_ID"]),
        workflow_run_attempt=int(env["GITHUB_RUN_ATTEMPT"]), workflow_definition_commit=env["GITHUB_SHA"],
        source_commit=env["SOURCE_COMMIT"], source_tree=git("rev-parse", "HEAD^{tree}"),
        source_version=env["SOURCE_VERSION"], release_version=env["SOURCE_VERSION"].removesuffix("-dev"),
        candidate_commit=env["SOURCE_COMMIT"], candidate_id=env["CANDIDATE_ID"],
        source_mode="pr-evaluation" if env["PR_NUMBER"] else "v4",
        evaluation_pr=int(env["PR_NUMBER"]) if env["PR_NUMBER"] else None,
        evaluation_only=True, release_eligible=False, files=hashes,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    if windows:
        manifest.update(architecture="x86_64-pc-windows-msvc", sha256=hashes["splined.exe"])
    else:
        tag = env["WEBGUI_IMAGE"]
        image_id = env["TESTED_IMAGE"]
        # Check the serialized image that will actually ship in the ZIP.
        with tarfile.open(root/"release-assets/splined-webgui-container-image.tar.gz", "r:gz") as archive:
            entries = json.load(archive.extractfile("manifest.json"))
            require(len(entries) == 1 and entries[0]["RepoTags"] == [tag],
                    "Saved WebGUI image has unexpected tags")
            with archive.extractfile(entries[0]["Config"]) as config:
                digest = hashlib.file_digest(config, "sha256").hexdigest()
            require("sha256:" + digest == image_id, "Saved WebGUI image differs from the tested image")
        manifest.update(image=tag, image_id=image_id)
    filename = "quick-portable-manifest.json" if windows else "webgui-build-manifest.json"
    (root/filename).write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    sums = "SHA256SUMS.txt" if windows else "SHA256SUMS-WEBGUI-BUILD.txt"
    (root/sums).write_text("".join(f"{sha}  {path}\n" for path, sha in hashes.items()),
                           encoding="ascii", newline="\n")


if __name__ == "__main__":
    if sys.argv[1] == "resolve":
        resolve()
    else:
        package(sys.argv[1])
