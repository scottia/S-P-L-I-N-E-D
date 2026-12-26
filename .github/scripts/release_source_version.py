"""Resolve reviewed source to a safe numeric release version."""
from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

from source_version import current_source_version, source_versions


VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
REQUEST_RE = re.compile(r"v?((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))")


def _numeric(value: str) -> tuple[int, int, int]:
    if not VERSION_RE.fullmatch(value):
        raise ValueError(f"Version must be numeric X.Y.Z: {value!r}")
    return tuple(map(int, value.split(".")))


def choose_release_version(
    source_version: str,
    active_versions: Iterable[tuple[int, int, int]],
    all_tags: Iterable[str],
    requested: str = "",
) -> str:
    """Return the committed source version or reject an inconsistent release."""
    source = _numeric(source_version)
    requested = requested.strip()
    if requested and requested != source_version:
        raise ValueError(
            "Requested release version must equal the committed Windows and "
            "WebGUI source version"
        )

    active = list(active_versions)
    if active and source <= max(active):
        raise ValueError(
            "Committed source version must exceed every numeric release tag on "
            "the current main history"
        )

    occupied = set(all_tags)
    if source_version in occupied or f"v{source_version}" in occupied:
        raise ValueError(f"Release tag already exists: {source_version}")
    return source_version


def choose_official_release_version(
    source_version: str,
    active_versions: Iterable[tuple[int, int, int]],
    all_tags: Iterable[str],
    latest_product_matches: bool,
    *,
    requested: str = "",
    complete_existing_release: bool = False,
) -> tuple[str, bool]:
    """Return the official release version and temporary-stamp requirement.

    Normal builds and new releases retain the approved source lineage, even
    when the latest tagged product digest matches. Only an explicit recovery
    request may select an existing release; it must match the latest product.
    A manual version must be at least the merged version and newer than
    every release tag. Blank requests keep the automatic allocation rules.
    """
    source = _numeric(source_version)
    active = list(active_versions)
    occupied = set(all_tags)
    if requested.strip():
        if complete_existing_release:
            raise ValueError("A new release version cannot be used for recovery")
        match = REQUEST_RE.fullmatch(requested.strip())
        if not match:
            raise ValueError("Enter a release version like 4.0.0 or v4.0.0, or leave it blank")
        version = match.group(1)
        number = _numeric(version)
        if number < source:
            raise ValueError(f"Release {version} is earlier than the merged version {source_version} on main")
        if version in occupied or f"v{version}" in occupied:
            raise ValueError(f"Release tag already exists: {version}")
        if active and number <= max(active):
            latest = ".".join(map(str, max(active)))
            raise ValueError(f"Release {version} must be newer than the latest tag {latest}")
        return version, number != source
    if complete_existing_release:
        if not active or not latest_product_matches:
            raise ValueError("Existing-release recovery requires matching latest tagged product source")
        return ".".join(map(str, max(active))), False
    if not active:
        if source_version in occupied or f"v{source_version}" in occupied:
            raise ValueError(f"Release tag already exists: {source_version}")
        return source_version, False

    latest = max(active)

    if source > latest and source_version not in occupied and f"v{source_version}" not in occupied:
        return source_version, False

    major, minor, patch = latest
    next_text = f"{major}.{minor}.{patch + 1}"
    if next_text in occupied or f"v{next_text}" in occupied:
        raise ValueError(f"Next release tag already exists: {next_text}")
    return next_text, next_text != source_version


def main_release_plan(root: Path, tags: list[str], requested: str) -> tuple[str, str, str, str]:
    """Resolve the build version separately from the original Workflow 20 RC label."""
    source = current_source_version(root)
    versions = [
        tuple(map(int, match.groups()))
        for tag in tags
        if (match := re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", tag))
    ]
    reference, _ = choose_official_release_version(source, versions, tags, False)
    # The validated mixed snapshot retains the older Windows version for
    # WF 20. Its merged WebGUI X.Y.Z-dev sets the minimum for all targets.
    merged = source_versions(root)["webgui_version"].removesuffix("-dev")
    minimum = max(source, merged, key=_numeric)
    release, _ = choose_official_release_version(minimum, versions, tags, False, requested=requested)
    return source, minimum, release, reference


if __name__ == "__main__":
    tags = subprocess.check_output(["git", "tag", "--list"], text=True).splitlines()
    try:
        print(*main_release_plan(Path.cwd(), tags, os.environ["REQUESTED_RELEASE_VERSION"]))
    except ValueError as error:
        raise SystemExit(f"Release version rejected. {error}") from None

