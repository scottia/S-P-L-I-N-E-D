"""Keep manual development candidates separate from the three official releases."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_ROOT = ROOT / ".github" / "workflows"
ALL = WORKFLOW_ROOT / "01-build-all-release.yml"
WINDOWS = WORKFLOW_ROOT / "02-build-windows-release.yml"
WEBGUI = WORKFLOW_ROOT / "03-build-webgui-release.yml"
V3_RC = WORKFLOW_ROOT / "20-quick-portable-windows.yml"
V4_RC = WORKFLOW_ROOT / "21-quick-portable-windows.yml"


def source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class OfficialReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.all = source(ALL)
        cls.windows = source(WINDOWS)
        cls.webgui = source(WEBGUI)

    def test_numbered_workflows_are_three_releases_and_two_candidates(self) -> None:
        official = {
            "01-build-all-release.yml",
            "02-build-windows-release.yml",
            "03-build-webgui-release.yml",
        }
        actual = {
            path.name
            for path in WORKFLOW_ROOT.glob("*.yml")
            if path.name[:2] in {"01", "02", "03", "10", "20", "21", "22", "23", "24"}
        }
        self.assertEqual(actual, official | {V3_RC.name, V4_RC.name})

    def test_candidates_are_manual_and_release_ineligible(self) -> None:
        for path, branch, flag in (
            (V3_RC, 'SOURCE_REF="origin/dev"', "release_eligible = $false"),
            (V4_RC, 'git("rev-parse", "origin/v4")', "release_eligible=False"),
        ):
            with self.subTest(workflow=path.name):
                workflow = source(path)
                triggers = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
                self.assertEqual(re.findall(r"(?m)^  ([\w-]+):", triggers), ["workflow_dispatch"])
                self.assertIn(branch, workflow)
                self.assertIn(flag, workflow)
                self.assertNotRegex(workflow, r"(?m)^\s*[\w-]+:\s*write(?:-all)?\b")
                self.assertNotIn("gh release create", workflow)
                self.assertNotIn("docker push", workflow)

    def test_manual_candidates_leave_runtime_tests_to_validation(self) -> None:
        for path in (V3_RC, V4_RC):
            with self.subTest(workflow=path.name):
                workflow = source(path)
                self.assertIn("cargo build --locked --release", workflow)
                for test in ("cargo test", "--native-smoke", "smoke_windows.py", "test_splined_dev.sh",
                             "requirements-test.txt", "docker run", "docker compose", "unittest"):
                    self.assertNotIn(test, workflow)
        v4 = source(V4_RC)
        self.assertIn("bash .github/scripts/build_splined_dev.sh", v4)
        self.assertIn("python .github/scripts/v4_candidate.py webgui", v4)
        self.assertIn("python .github/scripts/v4_candidate.py windows", v4)

    def test_windows_candidates_report_progress_and_preserve_cargo_failures(self) -> None:
        for path in (V3_RC, V4_RC):
            with self.subTest(workflow=path.name):
                build = source(path).split("\n  build:\n")[1].split("\n  build-webgui:\n")[0]
                compile_step = build.split("id: compile\n")[1].split("\n      - ")[0]
                self.assertIn('CARGO_PROFILE_RELEASE_INCREMENTAL: "true"', compile_step)
                self.assertIn("SPLINED_BUILD_COMMIT:", compile_step)
                self.assertIn("$PSNativeCommandUseErrorActionPreference = $true", compile_step)
                self.assertIn("Start-Sleep -Seconds 30", compile_step)
                self.assertIn("[Console]::WriteLine", compile_step)
                self.assertRegex(compile_step, r"try \{\s+cargo build --locked --release .*--target \$env:WINDOWS_TARGET\s+\} finally \{\s+Remove-Job")
                self.assertIn("steps.compile.outputs.elapsed_seconds", build)

    def test_v4_compiled_cache_matches_report_and_stays_separate(self) -> None:
        report, build = source(V4_RC).split("\n  cache-report:\n")[1].split("\n  build:\n")
        build = build.split("\n  build-webgui:\n")[0]
        audit = report.split("id: compiled\n")[1].split("\n      - ")[0]
        restore = build.split("id: compiled\n")[1].split("\n      - ")[0]
        self.assertIn("actions/cache/restore@", audit)
        self.assertIn("lookup-only: true", audit)
        self.assertIn("actions/cache@", restore)
        self.assertIn("!inputs.force_rebuild", restore)
        self.assertIn("!inputs.force_rebuild", build.split("id: dependencies\n")[1].split("\n      - ")[0])
        inputs = restore.split("with:\n")[1]
        self.assertEqual(inputs, audit.split("with:\n")[1].split("\n          lookup-only:")[0])
        family = ("${{ runner.os }}-splined-wf21-incremental-compiled-v4-"
                  "${{ env.RUST_TOOLCHAIN }}-${{ env.WINDOWS_TARGET }}-"
                  "${{ hashFiles('build/Windows/Cargo.lock') }}-")
        self.assertIn("key: " + family + "${{ needs.resolve-source.outputs.source }}", inputs)
        self.assertEqual(inputs.split("restore-keys: |")[1].strip(), family)
        paths = inputs.split("path: |")[1].split("key:")[0].split()
        self.assertEqual(set(paths), {
            f"build/Windows/target/{target}release/{folder}"
            for target in ("", "x86_64-pc-windows-msvc/")
            for folder in ("deps", "build", ".fingerprint", "incremental")
        })
        self.assertIn("build/Windows/target/$env:WINDOWS_TARGET/release/splined.exe", build)
        self.assertNotIn("splined-wf21-", source(V3_RC))

    def test_public_names_and_manual_dispatch_are_exact(self) -> None:
        for path, workflow, name in (
            (ALL, self.all, "01. Build ALL [Release]"),
            (WINDOWS, self.windows, "02. Build Windows [Release]"),
            (WEBGUI, self.webgui, "03. Build WebGUI [Release]"),
        ):
            with self.subTest(path=path):
                self.assertEqual(workflow.splitlines()[0], f"name: {name}")
                self.assertIn("workflow_dispatch:", workflow)

    def test_release_version_is_optional_and_uses_one_plan_for_all_targets(self) -> None:
        for workflow in (self.all, self.windows, self.webgui):
            dispatch = workflow.split("  workflow_dispatch:\n")[1].split("\npermissions:")[0]
            dispatch = dispatch.split("  workflow_call:")[0]
            self.assertIn("    inputs:\n      release_version:", dispatch)
            self.assertIn('type: string\n        required: false\n        default: ""', dispatch)
        for caller in (self.windows, self.webgui):
            self.assertIn("      release_version: ${{ inputs.release_version }}", caller)
        self.assertIn("workflow_call:\n    inputs:\n      release_version:", self.all)
        self.assertIn("REQUESTED_RELEASE_VERSION: ${{ inputs.release_version }}", self.all)
        self.assertEqual(self.all.count("inputs.release_version"), 1)
        self.assertIn('--release-version "$rc_reference"', self.all)
        self.assertIn('echo "release_version=$release_version"', self.all)
        self.assertIn('candidate["release_version"] != os.environ["RELEASE_VERSION"]', self.all)

    def test_target_workflows_call_the_same_internal_release_graph(self) -> None:
        for workflow, target in ((self.windows, "WINDOWS"), (self.webgui, "WEBGUI")):
            self.assertIn("uses: ./.github/workflows/01-build-all-release.yml", workflow)
            self.assertIn(f"release_target: {target}", workflow)
            self.assertIn("secrets: inherit", workflow)
            self.assertNotIn("run_id", workflow.lower())
        self.assertIn("workflow_call:", self.all)
        self.assertIn("inputs.release_target || 'ALL'", self.all)

    def test_release_source_is_exact_main_and_ignores_workflow20_artifacts(self) -> None:
        self.assertIn('if [ "$GITHUB_REF" != "refs/heads/main" ]', self.all)
        self.assertIn("main:refs/remotes/origin/main", self.all)
        self.assertIn('test "$MAIN_SHA" = "$GITHUB_SHA"', self.all)
        self.assertIn('source_relation=exact-main', self.all)
        self.assertIn("dev:refs/remotes/origin/dev", self.all)
        self.assertIn("DEV_CACHE_SHA=$(git rev-parse origin/dev)", self.all)
        self.assertIn("dev_cache_sha=$DEV_CACHE_SHA", self.all)
        self.assertNotIn("splined-quick-portable", self.all)
        self.assertIn('"workflow20_artifact_reused": False', self.all)

    def test_candidate_and_build_reports_remember_identity_without_manual_ids(self) -> None:
        self.assertIn("candidate_id=$candidate_id", self.all)
        self.assertIn("splined-official-candidate-report", self.all)
        self.assertIn("splined-official-build-report", self.all)
        self.assertIn('"msix_created": False', self.all)
        self.assertIn('"dev_source_version_references"', self.all)
        self.assertIn('"workflow20_candidate_references"', self.all)
        self.assertIn('"workflow20_reference_only": True', self.all)
        self.assertIn("workflow20_candidate.py resolve", self.all)
        self.assertIn("Candidate ID changed between validation and build", self.all)
        self.assertLess(
            self.all.index("candidate-report:"),
            self.all.index("build-windows:"),
        )
        self.assertLess(
            self.all.index("validate-build-report:"),
            self.all.index("finalize-tag:"),
        )

    def test_release_trusts_dev_promotion_without_rerunning_source_tests(self) -> None:
        self.assertIn('"candidate_validation": "trusted-dev-promotion"', self.all)
        self.assertNotIn("webgui-tests:", self.all)
        self.assertNotIn("validate_release_policy_contracts.py", self.all)
        self.assertNotIn("python3 -m unittest", self.all)
        self.assertNotIn("python -m unittest", self.all)
        self.assertIn("Build and smoke-test WebGUI container", self.all)
        self.assertIn("--native-smoke", self.all)

    def test_windows_release_does_not_run_rust_slint_strict_validation(self) -> None:
        for command in ("cargo test", "cargo check", "cargo fmt", "cargo clippy"):
            self.assertNotIn(command, self.all)
        self.assertIn(
            "cargo build --locked --release --manifest-path build/Windows/Cargo.toml",
            self.all,
        )

    def test_selected_targets_build_from_exact_source_with_current_dev_cache(self) -> None:
        self.assertIn("compile_mode=FULL SOURCE", self.all)
        self.assertNotIn("cargo clean --manifest-path build/Windows/Cargo.toml --release", self.all)
        self.assertIn("CARGO_PROFILE_RELEASE_INCREMENTAL: \"true\"", self.all)
        self.assertIn("splined-wf20-incremental-compiled-v3", self.all)
        self.assertIn("needs.resolve-plan.outputs.dev_cache_sha", self.all)
        self.assertIn("cargo build --locked --release --manifest-path build/Windows/Cargo.toml", self.all)
        self.assertIn("Build-StorePackage.ps1", self.all)
        self.assertIn("Test-DevelopmentPackage.ps1", self.all)
        self.assertIn("docker save splined-webgui:release-test", self.all)
        self.assertRegex(
            self.all,
            r"(?m)^      - name: Expose GitHub Actions cache runtime for Buildx\n"
            r"        uses: actions/github-script@[0-9a-fA-F]{40}(?:[ \t]+#[^\n]*)?[ \t]*$",
        )
        self.assertNotIn("crazy-max/ghaction-github-runtime", self.all)
        self.assertIn('core.exportVariable("ACTIONS_RUNTIME_TOKEN", token)', self.all)
        self.assertIn("--cache-from type=gha,scope=splined-workflow20-webgui-${DEV_CACHE_SHA}", self.all)
        self.assertIn(
            "--cache-to type=gha,mode=max,ignore-error=true,scope=splined-official-release-webgui",
            self.all,
        )
        self.assertIn('docker buildx build --progress=plain "${cache_args[@]}" --load', self.all)
        self.assertIn("docker push", self.all)
        self.assertIn("Generate-ReleaseNotes.ps1", self.all)
        self.assertIn("-ConfigPath release/cliff.toml", self.all)

    def test_store_result_is_draft_only_and_never_partner_center_submission(self) -> None:
        self.assertIn("name: Prepare local Microsoft Store review bundle", self.all)
        self.assertIn("New-LocalStoreReviewBundle.ps1", self.all)
        self.assertNotIn("Publish-StoreUpdate.ps1", self.all)
        self.assertNotIn("microsoft-store-apppublisher", self.all)
        self.assertNotIn("AZURE_AD_APPLICATION_SECRET", self.all)

    def test_every_external_action_is_pinned(self) -> None:
        for path, workflow in ((ALL, self.all), (WINDOWS, self.windows), (WEBGUI, self.webgui)):
            for line in workflow.splitlines():
                stripped = line.strip()
                if not stripped.startswith("uses: "):
                    continue
                action = stripped.removeprefix("uses: ").split()[0]
                if action.startswith("./"):
                    continue
                self.assertIn("@", action, f"{path}: {action}")
                revision = action.rsplit("@", 1)[1]
                self.assertEqual(len(revision), 40, f"{path}: {action}")
                self.assertTrue(all(ch in "0123456789abcdefABCDEF" for ch in revision))


if __name__ == "__main__":
    unittest.main()
