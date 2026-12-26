"""Regression checks for independent SPLINED release channels."""
from pathlib import Path
import json
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from quick_portable_evaluation import validate_version
from release_source_version import choose_official_release_version
from source_version import next_patch_version
from v4_preview import ROOT, check_dispatch, version


class ParallelReleases(unittest.TestCase):
    def test_v3_release_evaluation_and_preparation_ignore_v4(self):
        tags = ["3.0.57", "4.0.0", "v4.1.0"]
        versions = [(3, 0, 57), (4, 0, 0), (4, 1, 0)]
        self.assertEqual(choose_official_release_version("3.0.55", versions, tags, False),
                         ("3.0.58", True))
        self.assertEqual(choose_official_release_version(
            "3.0.55", versions, tags, True, complete_existing_release=True), ("3.0.57", False))
        self.assertEqual(next_patch_version("3.0.57", tags), "3.0.58")
        validate_version("3.0.55", "3.0.58", tags)
        for invalid in ("3.0.57", "4.1.1"):
            with self.assertRaises(ValueError):
                validate_version("3.0.55", invalid, tags)

    def test_version_and_dispatch_require_a_new_tag_on_approved_main(self):
        number = version()
        sha = "a" * 40
        main = "refs/heads/main"
        check_dispatch(sha, main, sha, number, ["3.0.57"])
        for ref, approved, tags in ((main, "b" * 40, []), ("refs/heads/dev", sha, []),
                                    (main, sha, [number]), (main, sha, ["v" + number])):
            with self.assertRaises(ValueError):
                check_dispatch(sha, ref, approved, number, tags)

    def test_v4_storage_contract(self):
        web = ROOT / "build/WEBGui/webgui"
        paths = json.loads((web / "storage-paths.json").read_text("utf-8"))
        roots = {"_cache", "_db", "_shared", "_config", "_credentials", "_logs", "_backups"}
        for location in paths.values():
            self.assertIn(location.split("/")[0], roots)
            self.assertNotIn("..", location.split("/"))
            self.assertNotIn("\\", location)
        self.assertEqual(paths["sqlite"], "_db/sqlite")
        self.assertEqual(paths["pgdata"], "_db/postgres/data")
        db = sqlite3.connect(":memory:")
        try:
            db.executescript((web / "library.sql").read_text("utf-8"))
            db.execute("SELECT * FROM local_covers LIMIT 1")
        finally:
            db.close()

    def test_preview_never_becomes_a_stable_update(self):
        publish = Path(__file__).with_name("publish_v4_preview.sh").read_text("utf-8")
        self.assertIn("--verify-tag --prerelease --latest=false", publish)
        self.assertIn('pin="$image:v$VERSION"', publish)
        self.assertIn("$image:v4-preview", publish)
        self.assertNotIn(":latest", publish)
        self.assertNotIn("windows-update.json", publish)
        self.assertNotIn("git push", publish)
