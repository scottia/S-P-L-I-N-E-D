"""Regression checks for DEV distribution and production isolation."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import textwrap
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
                self.assertIn("packages: write", source)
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
        self.assertIn("store_draft == 'true' && inputs.release_channel != 'dev'", source)
        for filename in ("02-build-windows-release.yml", "03-build-webgui-release.yml"):
            self.assertIn("packages: write", (WORKFLOWS / filename).read_text(encoding="utf-8"))
        self.assertIn('store_draft=false', source)
        self.assertIn('splined-dev-build-report-v1', source)
        self.assertIn('git push origin "refs/tags/${RELEASE_TAG}:refs/tags/${RELEASE_TAG}"', source)

    @unittest.skipUnless(shutil.which("bash") and shutil.which("git"), "requires Git and Bash")
    def test_actual_resolve_plan_in_disposable_repository(self):
        """Run the actual plan shell against disposable branches and fake gh."""
        workflow = (WORKFLOWS / "01-build-all-release.yml").read_text(encoding="utf-8")
        plan = workflow.split("        id: plan\n", 1)[1].split("        run: |\n", 1)[1].split("\n  candidate-report:", 1)[0]
        plan = textwrap.dedent(plan).strip()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            origin = root / "origin"
            origin.mkdir()

            def git(cwd, *args):
                return subprocess.check_output(["git", "-C", str(cwd), *args], text=True, stderr=subprocess.STDOUT).strip()

            git(origin, "init", "-b", "main")
            git(origin, "config", "user.name", "Fixture")
            git(origin, "config", "user.email", "fixture@example.invalid")
            scripts = origin / ".github/scripts"
            scripts.mkdir(parents=True)
            for filename in ("release_source_version.py", "release_channel.py"):
                shutil.copyfile(ROOT / ".github/scripts" / filename, scripts / filename)
            (scripts / "source_version.py").write_text('print("3.0.45")\n', encoding="utf-8")
            (scripts / "workflow20_candidate.py").write_text(
                'import sys\nfrom pathlib import Path\nPath(sys.argv[sys.argv.index("--output")+1]).write_text(\'{"windows":null,"webgui":null}\')\n',
                encoding="utf-8",
            )
            git(origin, "add", ".")
            git(origin, "commit", "-m", "main fixture")
            main = git(origin, "rev-parse", "HEAD")
            git(origin, "tag", "3.0.45")
            git(origin, "checkout", "-b", "dev")
            (origin / "dev-only.txt").write_text("development\n", encoding="utf-8")
            git(origin, "add", ".")
            git(origin, "commit", "-m", "dev fixture")
            dev = git(origin, "rev-parse", "HEAD")
            git(origin, "checkout", "main")
            checkout = root / "checkout"
            subprocess.run(["git", "clone", str(origin), str(checkout)], check=True, capture_output=True, text=True)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            gh = bin_dir / "gh"
            gh.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            gh.chmod(0o755)

            def run(channel, selected_branch, sha, target):
                output, summary = root / "output", root / "summary"
                output.write_text("", encoding="utf-8")
                summary.write_text("", encoding="utf-8")
                env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                           RELEASE_CHANNEL=channel, REQUESTED_TARGET=target,
                           GITHUB_REF="refs/heads/" + selected_branch, GITHUB_SHA=sha,
                           GITHUB_RUN_ID="123", GITHUB_RUN_ATTEMPT="1", GH_TOKEN="",
                           GITHUB_REPOSITORY="fixture/repo", RUNNER_TEMP=str(root),
                           GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary))
                process = subprocess.run(["bash", "-c", plan], cwd=checkout, env=env, capture_output=True, text=True)
                values = dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines() if "=" in line)
                return process, values

            for channel, selected_branch, sha, tag, rolling in (
                ("production", "main", main, "3.0.46", "latest"),
                ("dev", "dev", dev, "3.0.46-dev.123.1", "dev"),
            ):
                for target, windows, webgui in (("ALL", "true", "true"), ("WINDOWS", "true", "false"), ("WEBGUI", "false", "true")):
                    with self.subTest(channel=channel, target=target):
                        process, values = run(channel, selected_branch, sha, target)
                        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                        self.assertEqual(values["source_sha"], sha)
                        self.assertEqual(values["source_branch"], selected_branch)
                        self.assertEqual(values["release_version"], "3.0.46")
                        self.assertEqual(values["release_tag"], tag)
                        self.assertEqual(values["rolling_tag"], rolling)
                        self.assertEqual(values["build_windows"], windows)
                        self.assertEqual(values["build_webgui"], webgui)
                        self.assertEqual(values["publish_ghcr"], webgui)
                        self.assertEqual(values["store_draft"], windows if channel == "production" else "false")
            for channel, wrong_branch, sha in (("production", "dev", dev), ("dev", "main", main), ("dev", "topic", dev), ("unknown", "dev", dev), ("dev", "dev", main)):
                with self.subTest(channel=channel, wrong_branch=wrong_branch, sha=sha):
                    process, values = run(channel, wrong_branch, sha, "ALL")
                    self.assertNotEqual(process.returncode, 0)
                    self.assertEqual(values, {})
            self.assertEqual(git(origin, "rev-parse", "main"), main)
            self.assertEqual(git(origin, "rev-parse", "dev"), dev)
            self.assertEqual(git(origin, "tag", "--list"), "3.0.45")

    def test_dev_compose_consumes_published_image(self):
        source = (ROOT / "build/WEBGui/docker/compose.splined-dev.yaml").read_text(encoding="utf-8")
        self.assertIn("image: ghcr.io/scottia/splined:dev", source)
        self.assertIn("pull_policy: always", source)
        self.assertNotIn("    build:", source)


if __name__ == "__main__":
    unittest.main()
