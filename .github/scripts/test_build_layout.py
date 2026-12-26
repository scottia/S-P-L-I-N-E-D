"""The approved build workflows retain the two supported application targets."""

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


class BuildLayoutTests(unittest.TestCase):
    def test_only_two_build_target_directories(self):
        root = ROOT / "build"
        self.assertEqual(sorted(x.name for x in root.iterdir() if x.is_dir() and x.name != "__pycache__"), ["WEBGui", "Windows"])
        self.assertTrue((root / "Windows/Cargo.toml").is_file())
        self.assertTrue((root / "Windows/src/main.rs").is_file())
        self.assertTrue((root / "Windows/ui/app.slint").is_file())
        self.assertTrue((root / "WEBGui/Dockerfile").is_file())
        self.assertTrue((root / "WEBGui/compose.yaml").is_file())
        self.assertTrue((root / "WEBGui/webgui/setup.py").is_file())
        self.assertTrue((root / "WEBGui/webgui/config.example.toml").is_file())
        self.assertFalse((ROOT / "docker").exists())
        self.assertTrue((root / "WEBGui/webgui/server.py").is_file())
        self.assertTrue((root / "WEBGui/webgui/static/index.html").is_file())

    def test_build_folders_have_no_markdown_docs(self):
        files = list((ROOT / "build").rglob("*.md"))
        self.assertEqual(files, [], str(files))
        self.assertFalse((ROOT / "src").exists())
        self.assertFalse((ROOT / "Cargo.toml").exists())
        self.assertFalse((ROOT / "webgui").exists())
        self.assertFalse((ROOT / "windows").exists())

    def test_ghcr_uses_exact_webgui_runtime_inputs(self):
        dockerfile = (ROOT / "build/WEBGui/Dockerfile.ghcr").read_text(encoding="utf-8")
        candidate = (ROOT / "build/WEBGui/Dockerfile").read_text(encoding="utf-8")
        # Only the deployment-specific instructions can differ between images.
        def common(recipe):
            return [line for line in recipe.splitlines()
                    if not line.startswith(("COPY docker_start.py", "HEALTHCHECK ", "ENTRYPOINT "))]
        self.assertEqual(common(dockerfile), common(candidate.replace(" SPLINED_STORAGE_ROOT=/v4_common", "")))
        dockerignore = (ROOT / "build/WEBGui/.dockerignore").read_text(encoding="utf-8")
        self.assertIn("COPY webgui webgui", dockerfile)
        self.assertIn("COPY requirements.txt ./", dockerfile)
        self.assertIn("COPY docker_start.py ./", dockerfile)
        self.assertIn('ENTRYPOINT ["python", "/app/docker_start.py"]', dockerfile)
        self.assertIn("USER 1000:1000", dockerfile)
        self.assertIn("!docker_start.py", dockerignore)
        self.assertIn('CMD ["python", "-m", "uvicorn", "webgui.server:application", "--factory"', dockerfile)
        self.assertIn("!webgui/**", dockerignore)
        self.assertIn("**/*.secret", dockerignore)
        self.assertIn("**/v4_common/", dockerignore)
        compose = (ROOT / "build/WEBGui/compose.yaml").read_text(encoding="utf-8")
        self.assertIn("build: .", compose)
        self.assertIn("dev-splined-v4:candidate", compose)
        for helper in ("navidrome_inventory.py", "navidrome_export.py"):
            self.assertTrue((ROOT / "build" / helper).is_file())

    def test_official_release_uses_relocated_sources(self):
        workflow = (ROOT / ".github/workflows/01-build-all-release.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "cargo build --locked --release --manifest-path build/Windows/Cargo.toml",
            workflow,
        )
        self.assertIn("--file build/WEBGui/Dockerfile.ghcr --tag splined-webgui:release-test build/WEBGui", workflow)
        validation = (ROOT / ".github/workflows/validate.yml").read_text(encoding="utf-8")
        self.assertIn("--file build/WEBGui/Dockerfile.ghcr --tag splined-webgui:test build/WEBGui", validation)
        self.assertNotIn("webgui-tests:", workflow)
        self.assertIn('docker buildx build --progress=plain "${cache_args[@]}" --load', workflow)
        self.assertIn("cp -R schema docs release-package/", workflow)

    def test_configuration_examples_are_runtime_owned(self):
        self.assertFalse((ROOT / "config.example.toml").exists())
        windows_example = ROOT / "build/Windows/config.example.toml"
        webgui_example = ROOT / "build/WEBGui/webgui/config.example.toml"
        self.assertTrue(windows_example.is_file())
        self.assertTrue(webgui_example.is_file())
        windows_source = (ROOT / "build/Windows/src/config.rs").read_text(encoding="utf-8")
        self.assertIn('include_str!("../config.example.toml")', windows_source)
        server = (ROOT / "build/WEBGui/webgui/server.py").read_text(encoding="utf-8")
        self.assertIn('source_root() / "config.example.toml"', server)

    def test_cliff_config_and_release_consumers_are_colocated(self):
        self.assertFalse((ROOT / "cliff.toml").exists())
        classification = ROOT / "release/cliff.toml"
        self.assertTrue(classification.is_file())
        self.assertIn('tag_pattern = ', classification.read_text(encoding="utf-8"))
        github_fixture = (ROOT / "release/Test-ReleaseNoteClassification.ps1").read_text(encoding="utf-8")
        self.assertIn('Join-Path $PSScriptRoot "cliff.toml"', github_fixture)
        store_fixture = (ROOT / "release/Test-StoreBaseline.ps1").read_text(encoding="utf-8")
        self.assertIn('Join-Path $PSScriptRoot "cliff.toml"', store_fixture)
        self.assertIn('$audit.classification -cne "release/cliff.toml"', store_fixture)
        store_renderer = (ROOT / "release/Generate-StoreHighlights.ps1").read_text(encoding="utf-8")
        self.assertIn('classification = "release/cliff.toml"', store_renderer)
        release_docs = (ROOT / "docs/release-automation.md").read_text(encoding="utf-8")
        self.assertIn("../release/cliff.toml", release_docs)
        official = (ROOT / ".github/workflows/01-build-all-release.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("-ConfigPath release/cliff.toml", official)

    def test_no_legacy_root_docker_config_references_in_python(self):
        # A missing relocated example can otherwise fail unrelated tests at
        # import time before the Docker image build is reached.
        legacy = 'REPOSITORY / "docker" / "config.example.toml"'
        stale = []
        for source in (ROOT / "build/WEBGui").rglob("*.py"):
            if legacy in source.read_text(encoding="utf-8"):
                stale.append(str(source.relative_to(ROOT)))
        self.assertEqual(stale, [])

    def test_shared_schema_stays_single_source(self):
        for name in (
            "media.sql",
            "settings-ui.json",
            "media-state-classification.json",
            "comp-report-policy.json",
            "lifecycle-policy.json",
        ):
            self.assertTrue((ROOT / "schema" / name).is_file())
            self.assertFalse((ROOT / "build/Windows/schema" / name).exists())
            self.assertFalse((ROOT / "build/WEBGui/schema" / name).exists())


if __name__ == "__main__":
    unittest.main()
