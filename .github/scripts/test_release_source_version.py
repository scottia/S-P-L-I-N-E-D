"""Tests for repository-authoritative release version selection."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))

from release_note_baseline import VERSION_FILES
from release_source_version import (
    choose_release_version,
    choose_official_release_version,
)
from source_version import (
    _stamp_version_fields,
    current_source_version,
    next_patch_version,
    release_product_digest,
    source_versions,
    stamp_release_version,
    stamp_source_version,
)


class ReleaseSourceVersionTests(unittest.TestCase):
    def test_source_versions_and_release_line(self) -> None:
        versions = source_versions(ROOT)
        if versions["webgui_version"] == "4.0.0-dev":
            self.assertEqual(versions["webgui_user_agent"], "3.0.56")
            self.assertEqual(current_source_version(ROOT), "3.0.55")
            self.assertEqual({v for k, v in versions.items() if k.startswith("windows_")}, {"3.0.55"})
        else:
            self.assertEqual(len(set(versions.values())), 1, versions)
            self.assertEqual(current_source_version(ROOT), next(iter(versions.values())))

    def test_source_preparation_advances_one_patch_and_stamps_every_field(self) -> None:
        current = current_source_version(ROOT)
        major, minor, patch = map(int, current.split("."))
        next_version = f"{major}.{minor}.{patch + 1}"
        with tempfile.TemporaryDirectory() as temporary:
            test_root = Path(temporary)
            for relative in VERSION_FILES:
                destination = test_root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, destination)
            stamp_source_version(test_root, next_version)
            self.assertEqual(current_source_version(test_root), next_version)
            with self.assertRaisesRegex(ValueError, "advance exactly one patch"):
                stamp_source_version(test_root, f"{major}.{minor}.{patch + 3}")

    def test_next_source_version_requires_latest_tag_to_match_source(self) -> None:
        current = current_source_version(ROOT)
        major, minor, patch = map(int, current.split("."))
        self.assertEqual(
            next_patch_version(current, [f"v{current}", "not-a-version"]),
            f"{major}.{minor}.{patch + 1}",
        )
        with self.assertRaisesRegex(ValueError, "latest main-history tag"):
            next_patch_version(current, [f"{major}.{minor}.{max(0, patch - 1)}"])

    def test_temporary_release_stamp_can_follow_newer_release_tags(self) -> None:
        current = current_source_version(ROOT)
        major, minor, patch = map(int, current.split("."))
        release_version = f"{major}.{minor}.{patch + 2}"
        with tempfile.TemporaryDirectory() as temporary:
            source_root = Path(temporary) / "source"
            stamped_root = Path(temporary) / "stamped"
            for test_root in (source_root, stamped_root):
                for relative in VERSION_FILES:
                    destination = test_root / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / relative, destination)
                (test_root / "schema").mkdir(parents=True)
                (test_root / "schema" / "sentinel.json").write_text("{}\n")
            stamp_release_version(stamped_root, release_version)
            self.assertEqual(current_source_version(stamped_root), release_version)
            self.assertEqual(set(source_versions(stamped_root).values()), {release_version})
            self.assertEqual(
                release_product_digest(source_root),
                release_product_digest(stamped_root),
            )
            with (stamped_root / "schema" / "sentinel.json").open("a") as handle:
                handle.write("changed\n")
            self.assertNotEqual(
                release_product_digest(source_root),
                release_product_digest(stamped_root),
            )

    def test_blank_or_exact_request_uses_committed_source(self) -> None:
        active = [(3, 0, 21)]
        tags = ["3.0.21"]
        self.assertEqual(choose_release_version("3.0.22", active, tags), "3.0.22")
        self.assertEqual(
            choose_release_version("3.0.22", active, tags, "3.0.22"),
            "3.0.22",
        )

    def test_different_requested_version_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "must equal the committed"):
            choose_release_version("3.0.22", [(3, 0, 21)], ["3.0.21"], "3.0.23")

    def test_source_must_be_ahead_and_tag_name_unused(self) -> None:
        with self.assertRaisesRegex(ValueError, "must exceed"):
            choose_release_version("3.0.21", [(3, 0, 21)], ["3.0.21"])
        with self.assertRaisesRegex(ValueError, "already exists"):
            choose_release_version("3.0.22", [(3, 0, 21)], ["v3.0.22"])

    def test_official_release_uses_committed_next_version_when_available(self) -> None:
        self.assertEqual(
            choose_official_release_version(
                "3.0.27", [(3, 0, 26)], ["3.0.26"], False
            ),
            ("3.0.27", False),
        )

    def test_official_release_advances_changed_source_after_published_version(self) -> None:
        self.assertEqual(
            choose_official_release_version(
                "3.0.26", [(3, 0, 26)], ["3.0.26"], False
            ),
            ("3.0.27", True),
        )
        self.assertEqual(
            choose_official_release_version(
                "3.0.26", [(3, 0, 27)], ["3.0.27"], False
            ),
            ("3.0.28", True),
        )

    def test_manual_release_can_promote_an_unpublished_major(self) -> None:
        for request in ("4.0.0", "v4.0.0", " v4.0.0 "):
            for source, stamp in (("3.0.55", True), ("4.0.0", False)):
                with self.subTest(request=request, source=source):
                    self.assertEqual(
                        choose_official_release_version(
                            source, [(3, 0, 58)], ["3.0.58"], False, requested=request
                        ),
                        ("4.0.0", stamp),
                    )

    def test_manual_release_respects_main_and_all_published_versions(self) -> None:
        for source, latest, request in (
            ("4.0.0", (3, 0, 58), "3.0.75"),
            ("3.0.55", (4, 0, 0), "v3.0.75"),
            ("4.0.0", (4, 0, 10), "4.0.9"),
            ("4.0.0", (4, 0, 0), "4.0.0"),
        ):
            with self.subTest(source=source, latest=latest, request=request):
                with self.assertRaisesRegex(ValueError, "earlier|newer"):
                    choose_official_release_version(source, [latest], [], False, requested=request)
        for tag in ("4.0.1", "v4.0.1"):
            with self.assertRaisesRegex(ValueError, "already exists"):
                choose_official_release_version("4.0.0", [], [tag], False, requested="v4.0.1")

    def test_manual_release_rejects_noncanonical_and_invalid_versions(self) -> None:
        for request in ("v", "4", "4.0", "v04.0.0", "4.0.01", "4.0.0-rc.1", "4.0.0+1",
                        "4.0.0.0", "４.0.0", "4.0.0\nother=1", "4.0.0; exit 0"):
            with self.subTest(request=request), self.assertRaisesRegex(ValueError, "Enter a release"):
                choose_official_release_version("3.0.55", [], [], False, requested=request)
        with self.assertRaisesRegex(ValueError, "recovery"):
            choose_official_release_version(
                "3.0.55", [(3, 0, 58)], ["3.0.58"], True,
                requested="4.0.0", complete_existing_release=True,
            )

    def test_matching_product_never_implicitly_reuses_latest_tag(self) -> None:
        self.assertEqual(
            choose_official_release_version(
                "3.0.28", [(3, 0, 28), (3, 0, 29)], ["3.0.28", "3.0.29"], True
            ),
            ("3.0.30", True),
        )
        self.assertEqual(
            choose_official_release_version(
                "3.0.30", [(3, 0, 29)], ["3.0.29"], True
            ),
            ("3.0.30", False),
        )

    def test_official_resolver_reuses_latest_only_for_explicit_recovery(self) -> None:
        self.assertEqual(
            choose_official_release_version(
                "3.0.28", [(3, 0, 29)], ["3.0.29"], True,
                complete_existing_release=True,
            ),
            ("3.0.29", False),
        )
        for versions, tags, match in (
            ([(3, 0, 29)], ["3.0.29"], False),
            ([], [], True),
        ):
            with self.subTest(versions=versions, match=match):
                with self.assertRaisesRegex(ValueError, "recovery requires matching"):
                    choose_official_release_version(
                        "3.0.28", versions, tags, match, complete_existing_release=True
                    )

    def test_normal_allocation_rejects_occupied_next_tag(self) -> None:
        with self.assertRaisesRegex(ValueError, "Next release tag already exists"):
            choose_official_release_version(
                "3.0.28", [(3, 0, 29)], ["3.0.29", "v3.0.30"], True
            )

    def test_official_release_cli_with_merged_snapshot_and_changing_tags(self) -> None:
        resolver = ROOT / ".github/scripts/release_source_version.py"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for relative in VERSION_FILES:
                destination = root / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, destination)

            def git(*args):
                subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

            def plan(request):
                return subprocess.run(
                    [sys.executable, "-B", str(resolver)], cwd=root, capture_output=True, text=True,
                    env={**os.environ, "REQUESTED_RELEASE_VERSION": request},
                )

            git("init", "-b", "main")
            git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                "commit", "--allow-empty", "-m", "local test")
            git("tag", "3.0.58")
            git("tag", "5.0.0-rc.1")
            # Recreate the exact RC.23 combination even after future version changes.
            _stamp_version_fields(root, "3.0.55")
            backend = root / "build/WEBGui/webgui/backend/splined.py"
            backend.write_text('VERSION = "4.0.0-dev"\nUSER_AGENT = "SPLINED/3.0.56 (test)"\n')
            for request in ("v4.0.0", "", "   "):
                result = plan(request)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.split(), ["3.0.55", "4.0.0", "4.0.0", "3.0.59"])
            self.assertNotEqual(plan("3.0.75").returncode, 0)
            stamp_release_version(root, "4.0.0")
            self.assertEqual(set(source_versions(root).values()), {"4.0.0"})
            self.assertEqual(plan("4.0.0").stdout.split()[:3], ["4.0.0"] * 3)
            git("tag", "v4.0.0")
            self.assertEqual(plan("").stdout.split()[2], "4.0.1")
            self.assertNotEqual(plan("4.0.0").returncode, 0)
            self.assertEqual(plan("4.0.9").stdout.split()[2], "4.0.9")
            git("tag", "4.0.10")
            self.assertNotEqual(plan("4.0.9").returncode, 0)
            self.assertEqual(plan("").stdout.split()[2], "4.0.11")

    def test_official_release_workflow_calls_shared_resolver(self) -> None:
        release = (ROOT / ".github/workflows/01-build-all-release.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("plan=$(python3 .github/scripts/release_source_version.py)", release)
        for job in ("prepare-release", "finalize-tag"):
            block = re.split(r"\n  [a-z-]+:\n", release.split(f"\n  {job}:\n")[1])[0]
            recheck = 'REQUESTED_RELEASE_VERSION="$RELEASE_VERSION" python3 .github/scripts/release_source_version.py'
            self.assertLess(block.index("git fetch --force --tags"), block.index(recheck))
            self.assertLess(block.index(recheck), block.index("git commit" if job == "prepare-release" else "git tag -a"))
        self.assertIn("source_version.py stamp-release", release)
        self.assertIn('git commit -m "release: prepare ${RELEASE_VERSION}"', release)
        self.assertNotIn("complete_existing_release", release)


if __name__ == "__main__":
    unittest.main()
