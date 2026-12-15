"""Read-only, exact-source acceleration for Workflow 20; never release authority."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

WF20 = ".github/workflows/20-quick-portable-windows.yml"
ARTIFACTS = {"windows": "splined-quick-portable-windows", "webgui": "splined-webgui-release"}
CANDIDATE_ARTIFACT = "splined-workflow20-candidate-report"
CANDIDATE_REPORT = "workflow20-candidate-report.json"
SOURCE = "release-assets/splined-webgui-python.tar.gz"
IMAGE = "release-assets/splined-webgui-container-image.tar.gz"
WEB_MANIFEST = "webgui-build-manifest.json"
WEB_SUMS = "SHA256SUMS-WEBGUI-BUILD.txt"
WIN_MANIFEST = "quick-portable-manifest.json"
WIN_SUMS = "SHA256SUMS.txt"
WEB_VALIDATIONS = [
    "container-health-database-smoke",
    "exact-smoke-tested-image-retained", "python-source-archive",
]
SHA = re.compile(r"[a-f0-9]{40}")
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


def api(path: str) -> dict:
    return json.loads(subprocess.check_output(["gh", "api", path], timeout=30))


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def positive(value: object) -> bool:
    return type(value) is int and value > 0


def source_identity(env: dict[str, str]) -> tuple[str, str, str, str]:
    source, version, mode, pr = (env[k] for k in (
        "SOURCE_COMMIT", "SOURCE_VERSION", "SOURCE_MODE", "EVALUATION_PR",
    ))
    if not SHA.fullmatch(source) or not VERSION.fullmatch(version):
        raise ValueError("Invalid source identity")
    if mode == "pr-evaluation":
        if not re.fullmatch(r"[1-9][0-9]*", pr):
            raise ValueError("Invalid PR identity")
    elif mode != "dev" or pr:
        raise ValueError("Invalid dev source identity")
    return source, version, mode, pr


def eligible_run(run: dict, env: dict[str, str]) -> bool:
    return (
        positive(run.get("id")) and positive(run.get("run_attempt"))
        and run.get("status") == "completed" and run.get("conclusion") == "success"
        and run.get("event") == "workflow_dispatch" and run.get("path") == WF20
        and (run.get("repository") or {}).get("full_name") == env["GITHUB_REPOSITORY"]
        and (run.get("head_repository") or {}).get("full_name") == env["GITHUB_REPOSITORY"]
    )


def verify_bundle(root: Path, kind: str, env: dict[str, str], run_id: int) -> dict:
    source, version, mode, pr = source_identity(env)
    definition = env["GITHUB_SHA"]
    if not SHA.fullmatch(definition) or not positive(run_id):
        raise ValueError("Invalid build provenance")
    manifest_name = WIN_MANIFEST if kind == "windows" else WEB_MANIFEST
    paths = (WIN_MANIFEST, WIN_SUMS, "splined.exe") if kind == "windows" else (
        WEB_MANIFEST, WEB_SUMS, SOURCE, IMAGE,
    )
    found = set()
    for path in root.rglob("*"):
        if path.is_symlink():
            raise ValueError("Artifact contains a symlink")
        if path.is_file():
            found.add(path.relative_to(root).as_posix())
    if found != set(paths):
        raise ValueError("Artifact layout mismatch")
    m = json.loads((root / manifest_name).read_text(encoding="utf-8-sig"))
    if (
        m.get("source_commit") != source or m.get("source_mode") != mode
        or m.get("workflow_definition_commit") != definition
        or m.get("workflow_run_id") != run_id
        or m.get("release_eligible") is not False
    ):
        raise ValueError("Artifact is not the exact non-publishable source/recipe/run")
    if kind == "windows":
        if (
            m.get("schema") != "splined-quick-portable-v1"
            or m.get("source_version") != version or m.get("evaluation_pr") != pr
            or m.get("architecture") != env["WINDOWS_TARGET"]
            or m.get("rust_toolchain") != env["RUST_TOOLCHAIN"]
            or m.get("build_profile") != "release-optimized-incremental-v1"
        ):
            raise ValueError("Incompatible Windows build identity")
        exe = root / "splined.exe"
        digest = hash_file(exe)
        if exe.stat().st_size <= 0 or exe.stat().st_size != m.get("size_bytes") or digest != m.get("sha256"):
            raise ValueError("Executable size/hash mismatch")
        if (root / WIN_SUMS).read_text(encoding="ascii").splitlines() != [f"{digest}  splined.exe"]:
            raise ValueError("Executable checksum manifest mismatch")
    else:
        if (
            m.get("schema") != "splined-release-build-v1" or m.get("kind") != "webgui"
            or m.get("repository") != env["GITHUB_REPOSITORY"]
            or m.get("release_version") != version
            or m.get("evaluation_pr") != (int(pr) if pr else None)
            or m.get("evaluation_only") is not True
            or m.get("candidate_kind") != "workflow20-evaluation"
            or m.get("candidate_run_id") != run_id
            or m.get("validations") != WEB_VALIDATIONS
            or m.get("source_validation") != {"kind": "not-run-in-evaluation"}
            or not SHA.fullmatch(str(m.get("candidate_commit", "")))
            or (m["candidate_commit"] == source) != (mode == "dev")
            or (root / "candidate").exists()
        ):
            raise ValueError("Incompatible WebGUI build identity")
        digests = {name: hash_file(root / name) for name in (SOURCE, IMAGE)}
        if any((root / name).stat().st_size <= 0 for name in digests) or m.get("files") != digests:
            raise ValueError("WebGUI artifact hash mismatch")
        if (root / WEB_SUMS).read_text(encoding="ascii").splitlines() != [
            f"{value}  {name}" for name, value in sorted(digests.items())
        ]:
            raise ValueError("WebGUI checksum manifest mismatch")
    return m


def artifact_run_candidates(runs: list[dict], env: dict[str, str]) -> list[dict]:
    _, version, mode, pr = source_identity(env)
    title = f"WF20 PR {pr} v{version}" if mode == "pr-evaluation" else "WF20 origin/dev"
    return [
        r for r in runs if eligible_run(r, env)
        and r["id"] != int(env["GITHUB_RUN_ID"])
        and r.get("head_sha") == env["GITHUB_SHA"] and r.get("display_title") == title
    ]


def download_artifact(repo: str, run_id: int, name: str, dest: Path) -> None:
    subprocess.run(
        ["gh", "run", "download", str(run_id), "--repo", repo, "--name", name, "--dir", str(dest)],
        check=True, timeout=120, capture_output=True,
    )


def reuse_artifact(kind: str, root: Path, env: dict[str, str]) -> dict[str, str]:
    if root.exists():
        raise ValueError("Reuse destination must be empty")
    repo = env["GITHUB_REPOSITORY"]
    definition = env["GITHUB_SHA"]
    source, version, mode, pr = source_identity(env)
    runs = api(
        f"repos/{repo}/actions/workflows/{WF20.rsplit('/', 1)[-1]}/runs"
        f"?head_sha={definition}&event=workflow_dispatch&status=success&per_page=30"
    )["workflow_runs"]
    for run in artifact_run_candidates(runs, env):
        run_id = run["id"]
        available = api(f"repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100")["artifacts"]
        names = [artifact.get("name") for artifact in available if not artifact.get("expired")]
        if names.count(ARTIFACTS[kind]) != 1 or names.count(CANDIDATE_ARTIFACT) != 1:
            continue
        # Run titles repeat for newer revisions of the same PR. Read the small
        # report before downloading an executable or container image.
        with tempfile.TemporaryDirectory(dir=env["RUNNER_TEMP"]) as temp:
            metadata = Path(temp) / "candidate"
            try:
                download_artifact(repo, run_id, CANDIDATE_ARTIFACT, metadata)
                report = json.loads((metadata / CANDIDATE_REPORT).read_text(encoding="utf-8"))
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            expected = {
                "schema": "splined-workflow20-candidate-report-v1",
                "repository": repo,
                "workflow_run_id": run_id,
                "workflow_run_attempt": run["run_attempt"],
                "workflow_definition_commit": definition,
                "source_commit": source,
                "evaluation_version": version,
                "source_mode": mode,
                "evaluation_pr": int(pr) if pr else None,
                "reference_only": True,
                "release_eligible": False,
            }
            if not isinstance(report, dict) or any(report.get(key) != value for key, value in expected.items()):
                continue
            bundle = Path(temp) / "bundle"
            download_artifact(repo, run_id, ARTIFACTS[kind], bundle)
            m = verify_bundle(bundle, kind, env, run_id)
            if kind == "webgui":
                origin = m.get("original_build_run_id", run_id)
                if not positive(origin):
                    raise ValueError("Invalid original WebGUI build run")
                m.update(
                    original_build_run_id=origin, reused_from_run_id=run_id,
                    workflow_run_id=int(env["GITHUB_RUN_ID"]),
                    workflow_run_attempt=int(env["GITHUB_RUN_ATTEMPT"]),
                    candidate_run_id=int(env["GITHUB_RUN_ID"]),
                    candidate_id=env["CANDIDATE_ID"],
                    official_release_version_reference=env["OFFICIAL_RELEASE_VERSION"],
                    created_at=datetime.now(timezone.utc).isoformat(),
                )
                (bundle / WEB_MANIFEST).write_text(
                    json.dumps(m, indent=2, sort_keys=True) + "\n", encoding="utf-8"
                )
            shutil.move(str(bundle), root)
        return {"reused": "true", "run_id": str(run_id)}
    return {"reused": "false"}


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    artifact = sub.add_parser("artifact")
    artifact.add_argument("--kind", choices=ARTIFACTS, required=True)
    artifact.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    env = dict(os.environ)
    result = {"reused": "false"}
    if env.get("FORCE_REBUILD") != "true":
        try:
            result = reuse_artifact(args.kind, args.root, env)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
            print(f"::warning::Evaluation reuse unavailable ({type(exc).__name__}); building a fresh package.")
    print("Evaluation reuse: " + json.dumps(result, sort_keys=True))
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        for key, value in result.items():
            out.write(f"{key}={value}\n")


if __name__ == "__main__":
    main()
