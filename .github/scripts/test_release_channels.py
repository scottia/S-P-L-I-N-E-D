"""Regression checks for DEV distribution and production isolation."""
from pathlib import Path
import unittest

from release_channel import channel_contract

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


class ReleaseChannelTests(unittest.TestCase):
    def test_channel_contract(self):
        self.assertEqual(channel_contract("production", "3.0.46", "123", "1"), ("main", "3.0.46", "latest"))
        self.assertEqual(channel_contract("dev", "3.0.46", "123", "1"), ("dev", "3.0.46-dev.123.1", "dev"))
        self.assertNotEqual(channel_contract("dev", "3.0.46", "123", "1"), channel_contract("dev", "3.0.46", "123", "2"))
        for args in (("other", "3.0.46", "123", "1"), ("dev", "3.0.46-dev", "123", "1"), ("dev", "3.0.46", "0", "1"), ("dev", "3.0.46", "123", "0")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                channel_contract(*args)

    def test_fixed_dev_entrypoints(self):
        for number, filename, label, target in (
            ("10", "10-build-all-dev.yml", "ALL", "ALL"),
            ("11", "11-build-windows-dev.yml", "Windows", "WINDOWS"),
            ("12", "12-build-webgui-dev.yml", "WebGUI", "WEBGUI"),
        ):
            with self.subTest(number=number):
                source = (WORKFLOWS / filename).read_text(encoding="utf-8")
                self.assertEqual(source.splitlines()[0], f"name: {number}./dev Build {label} [DEV]")
                self.assertIn("workflow_dispatch:", source)
                self.assertIn("uses: ./.github/workflows/01-build-all-release.yml", source)
                self.assertIn(f"release_target: {target}", source)
                self.assertIn("release_channel: dev", source)
                self.assertNotIn("pull_request:", source)

    def test_shared_graph_guards_publication_and_store(self):
        source = (WORKFLOWS / "01-build-all-release.yml").read_text(encoding="utf-8")
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', source)
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/dev" ]', source)
        self.assertIn('test "$DEV_CACHE_SHA" = "$GITHUB_SHA"', source)
        self.assertIn('release_flags+=(--prerelease --latest=false)', source)
        self.assertIn('mv windows-update.json windows-dev-update.json', source)
        self.assertIn('dev) test "$ROLLING_TAG" = dev;', source)
        self.assertIn('production) test "$ROLLING_TAG" = latest;', source)
        self.assertIn('docker push "$IMAGE_NAME:$ROLLING_TAG"', source)
        self.assertNotIn('docker push "$IMAGE_NAME:latest"', source)
        self.assertIn("inputs.release_channel != 'dev' &&", source)
        self.assertIn('store_draft=false', source)
        self.assertIn('splined-dev-build-report-v1', source)
        self.assertIn('git push origin "refs/tags/${RELEASE_TAG}:refs/tags/${RELEASE_TAG}"', source)

    def test_dev_compose_consumes_published_image(self):
        source = (ROOT / "build/WEBGui/docker/compose.splined-dev.yaml").read_text(encoding="utf-8")
        self.assertIn("image: ghcr.io/scottia/splined:dev", source)
        self.assertIn("pull_policy: always", source)
        self.assertNotIn("    build:", source)


if __name__ == "__main__":
    unittest.main()
