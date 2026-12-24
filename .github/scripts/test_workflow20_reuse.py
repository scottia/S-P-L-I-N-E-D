"""Test exact evaluation identity and retained evaluation artifact integrity."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from workflow20_reuse import (
    CANDIDATE_ARTIFACT, CANDIDATE_REPORT,
    IMAGE, SOURCE, WEB_MANIFEST, WEB_SUMS, WEB_VALIDATIONS,
    WF20, WIN_MANIFEST, WIN_SUMS, artifact_run_candidates, reuse_artifact, verify_bundle,
)

ENV = {
    "GITHUB_REPOSITORY": "owner/repo", "GITHUB_RUN_ID": "300",
    "GITHUB_SHA": "a" * 40, "SOURCE_COMMIT": "b" * 40,
    "SOURCE_VERSION": "3.0.34", "SOURCE_MODE": "pr-evaluation",
    "EVALUATION_PR": "356", "WINDOWS_TARGET": "x86_64-pc-windows-msvc",
    "RUST_TOOLCHAIN": "1.99.0", "CANDIDATE_ID": "3.0.31-rc.8",
    "OFFICIAL_RELEASE_VERSION": "3.0.31",
}


class ReuseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_metadata(self):
        return {
            "id": 200, "run_attempt": 1, "status": "completed",
            "conclusion": "success", "event": "workflow_dispatch", "path": WF20,
            "repository": {"full_name": ENV["GITHUB_REPOSITORY"]},
            "head_repository": {"full_name": ENV["GITHUB_REPOSITORY"]},
            "head_sha": ENV["GITHUB_SHA"], "display_title": "WF20 PR 356 v3.0.34",
        }

    def common_manifest(self):
        return {
            "source_commit": ENV["SOURCE_COMMIT"], "source_mode": ENV["SOURCE_MODE"],
            "workflow_definition_commit": ENV["GITHUB_SHA"],
            "workflow_run_id": 200, "release_eligible": False,
        }

    def windows(self):
        exe = b"test executable bytes"
        (self.root / "splined.exe").write_bytes(exe)
        digest = hashlib.sha256(exe).hexdigest()
        m = dict(self.common_manifest(), schema="splined-quick-portable-v1",
                 source_version=ENV["SOURCE_VERSION"], evaluation_pr="356",
                 architecture=ENV["WINDOWS_TARGET"], rust_toolchain=ENV["RUST_TOOLCHAIN"],
                 build_profile="release-optimized-incremental-v1",
                 sha256=digest, size_bytes=len(exe))
        (self.root / WIN_MANIFEST).write_text(json.dumps(m), encoding="utf-8")
        (self.root / WIN_SUMS).write_text(f"{digest}  splined.exe\n", encoding="ascii")
        return m

    def test_windows_requires_exact_build_identity_and_checksum(self):
        m = self.windows()
        self.assertEqual(verify_bundle(self.root, "windows", ENV, 200), m)
        for field, value in (
            ("source_commit", "c" * 40), ("source_version", "3.0.33"),
            ("workflow_definition_commit", "c" * 40), ("workflow_run_id", 201),
            ("release_eligible", True), ("build_profile", "debug"),
            ("rust_toolchain", "1.98.0"), ("evaluation_pr", "355"),
        ):
            with self.subTest(field=field):
                (self.root / WIN_MANIFEST).write_text(json.dumps(dict(m, **{field: value})))
                with self.assertRaises(ValueError):
                    verify_bundle(self.root, "windows", ENV, 200)
        (self.root / WIN_MANIFEST).write_text(json.dumps(m))
        (self.root / "splined.exe").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            verify_bundle(self.root, "windows", ENV, 200)

    def test_webgui_requires_exact_package_and_no_candidate_bundle(self):
        files = {}
        for name in (SOURCE, IMAGE):
            p = self.root / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(name.encode())
            files[name] = hashlib.sha256(name.encode()).hexdigest()
        m = dict(self.common_manifest(), schema="splined-release-build-v1", kind="webgui",
                 repository=ENV["GITHUB_REPOSITORY"], release_version=ENV["SOURCE_VERSION"],
                 evaluation_pr=356, evaluation_only=True, candidate_kind="workflow20-evaluation",
                 candidate_run_id=200, candidate_commit="c" * 40, validations=WEB_VALIDATIONS,
                 source_validation={"kind": "not-run-in-evaluation"}, files=files)
        (self.root / WEB_MANIFEST).write_text(json.dumps(m))
        (self.root / WEB_SUMS).write_text("".join(f"{v}  {k}\n" for k, v in sorted(files.items())))
        self.assertEqual(verify_bundle(self.root, "webgui", ENV, 200), m)
        old_claim = dict(m, source_validation={"kind": "executed-in-evaluation", "run_id": 200})
        (self.root / WEB_MANIFEST).write_text(json.dumps(old_claim))
        with self.assertRaises(ValueError):
            verify_bundle(self.root, "webgui", ENV, 200)
        (self.root / WEB_MANIFEST).write_text(json.dumps(m))
        (self.root / "candidate").mkdir()
        with self.assertRaises(ValueError):
            verify_bundle(self.root, "webgui", ENV, 200)

    def test_only_successful_same_definition_evaluation_runs_are_eligible(self):
        run = self.run_metadata()
        self.assertEqual(artifact_run_candidates([run], ENV), [run])
        for change in (
            {"conclusion": "failure"}, {"status": "in_progress"}, {"path": ".github/workflows/validate.yml"},
            {"head_sha": "c" * 40}, {"display_title": "WF20 PR 356 v3.0.33"},
            {"head_repository": {"full_name": "other/repo"}}, {"id": 300},
        ):
            self.assertEqual(artifact_run_candidates([dict(run, **change)], ENV), [])

    def test_exact_retained_windows_artifact_download_and_stale_fallback(self):
        package = self.root
        self.windows()
        target = package / "new-evaluation"
        env = dict(ENV, RUNNER_TEMP=self.tmp.name)
        run = self.run_metadata()
        artifacts = {"artifacts": [
            {"name": CANDIDATE_ARTIFACT, "expired": False},
            {"name": "splined-quick-portable-windows", "expired": False},
        ]}
        report = dict(
            self.common_manifest(), schema="splined-workflow20-candidate-report-v1",
            repository=ENV["GITHUB_REPOSITORY"], workflow_run_attempt=1,
            evaluation_version=ENV["SOURCE_VERSION"], evaluation_pr=356, reference_only=True,
        )
        downloads = []

        def download(args, **kw):
            destination = Path(args[args.index("--dir") + 1])
            destination.mkdir()
            artifact = args[args.index("--name") + 1]
            downloads.append(artifact)
            if artifact == CANDIDATE_ARTIFACT:
                (destination / CANDIDATE_REPORT).write_text(json.dumps(report), encoding="utf-8")
            else:
                for name in ("splined.exe", WIN_MANIFEST, WIN_SUMS):
                    shutil.copyfile(package / name, destination / name)

        with patch("workflow20_reuse.api", side_effect=[
            {"workflow_runs": [run]}, artifacts,
        ]), patch("workflow20_reuse.subprocess.run", side_effect=download):
            result = reuse_artifact("windows", target, env)
        self.assertEqual(result, {"reused": "true", "run_id": "200"})
        self.assertTrue((target / "splined.exe").is_file())
        self.assertEqual(downloads, [CANDIDATE_ARTIFACT, "splined-quick-portable-windows"])
        shutil.rmtree(target)
        downloads.clear()
        with patch("workflow20_reuse.api", side_effect=[
            {"workflow_runs": [run]}, artifacts,
        ]), patch("workflow20_reuse.subprocess.run", side_effect=download):
            result = reuse_artifact("windows", target, dict(env, SOURCE_COMMIT="d" * 40))
        self.assertEqual(result, {"reused": "false"})
        self.assertEqual(downloads, [CANDIDATE_ARTIFACT])
        self.assertFalse(target.exists())

    def test_windows_build_and_audit_prefer_same_lockfile_before_cross_lockfile_restore(self):
        workflow = (Path(__file__).resolve().parents[2] / WF20).read_text(encoding="utf-8")
        compiled_steps = [step for step in workflow.split("\n      - name: ") if "\n        id: compiled\n" in step]
        self.assertEqual(len(compiled_steps), 2)
        family = (
            "${{ runner.os }}-splined-wf20-incremental-compiled-v3-"
            "${{ env.RUST_TOOLCHAIN }}-${{ env.WINDOWS_TARGET }}-"
        )
        lockfile = "${{ steps.cache-key.outputs.hash }}-"
        source = "${{ needs.resolve-source.outputs.source_sha }}-${{ needs.resolve-source.outputs.source_version }}"
        for step in compiled_steps:
            self.assertIn(f"key: {family}{lockfile}{source}\n", step)
            restore_keys = step.split("restore-keys: |\n", 1)[1].splitlines()
            restore_keys = [line.strip() for line in restore_keys if line.startswith("            ")]
            self.assertEqual(restore_keys[0], family + lockfile)
            self.assertEqual(restore_keys[-1], family)

    def test_windows_evaluation_builds_without_rerunning_tests(self):
        workflow = (Path(__file__).resolve().parents[2] / WF20).read_text(encoding="utf-8")
        self.assertNotRegex(workflow, r"\bcargo\s+(?:\+\S+\s+)?(?:test|check|fmt|clippy)\b")
        self.assertIn("cargo build --locked --release --manifest-path build/Windows/Cargo.toml", workflow)
        self.assertIn("$buildInfo.commit -ne $env:SOURCE_COMMIT", workflow)
        self.assertNotIn("--native-smoke", workflow)
        self.assertIn("Get-FileHash -Algorithm SHA256", workflow)

    def test_webgui_evaluation_packages_without_starting_services(self):
        workflow = (Path(__file__).resolve().parents[2] / WF20).read_text(encoding="utf-8")
        webgui = workflow.split("\n  build-webgui:\n", 1)[1].split("\n  summary:\n", 1)[0]
        for redundant in (
            "prior-validation", "workflow20_reuse.py\" validation", "requirements-test.txt",
            "setup-python@", "setup-node@", "unittest", "node --check", "SPLINED_TEST_DATABASE_URL",
        ):
            with self.subTest(redundant=redundant):
                self.assertNotIn(redundant, webgui)
        self.assertIn('test "$(git rev-parse HEAD)" = "$SOURCE_COMMIT"', webgui)
        self.assertIn('python3 "$RUNNER_TEMP/source_version.py" --root . stamp-release', webgui)
        self.assertNotIn("services:", webgui)
        self.assertIn("docker buildx build", webgui)
        self.assertNotIn("docker run", webgui)
        self.assertNotIn("/api/status", webgui)
        self.assertIn("docker image inspect", webgui)
        self.assertIn("docker cp", webgui)
        self.assertIn("packaged-splined.py", webgui)
        from webgui_evaluation_artifact import VALIDATIONS
        self.assertEqual(VALIDATIONS, WEB_VALIDATIONS)
        self.assertEqual(VALIDATIONS, ["image-revision-and-version", "python-source-archive"])
        self.assertIn("docker save splined-webgui:evaluation-test", webgui)

    def test_webgui_build_exposes_runtime_for_shared_gha_cache(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows/20-quick-portable-windows.yml").read_text(encoding="utf-8")
        self.assertRegex(
            workflow,
            r"(?m)^      - name: Expose GitHub Actions cache runtime for Buildx\n"
            r"        if: [^\n]+\n"
            r"        continue-on-error: true\n"
            r"        uses: actions/github-script@[0-9a-fA-F]{40}(?:[ \t]+#[^\n]*)?[ \t]*$",
        )
        self.assertNotIn("crazy-max/ghaction-github-runtime", workflow)
        self.assertIn('core.exportVariable("ACTIONS_RUNTIME_TOKEN", token)', workflow)
        self.assertNotIn("ACTIONS_CACHE_URL", workflow)
        self.assertIn('if [ -n "${ACTIONS_RUNTIME_TOKEN:-}" ] && [ -n "${ACTIONS_RESULTS_URL:-}" ]; then', workflow)
        self.assertIn(
            '--cache-to "type=gha,version=2,mode=max,ignore-error=true,timeout=1m,scope=splined-workflow20-webgui-${CACHE_SOURCE_SHA}"',
            workflow,
        )
        self.assertIn('--cache-from "type=gha,version=2,timeout=1m,scope=splined-workflow20-webgui-${CACHE_SOURCE_SHA}"', workflow)
        self.assertIn("--cache-from type=gha,version=2,timeout=1m,scope=splined-official-release-webgui", workflow)
        self.assertIn('CANDIDATE_ID="${OFFICIAL_RELEASE_VERSION}-rc.${GITHUB_RUN_NUMBER}"', workflow)
        self.assertIn("splined-workflow20-candidate-report", workflow)
        self.assertIn("retention-days: 90", workflow)


if __name__ == "__main__":
    unittest.main()
