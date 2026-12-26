"""Read the committed v4 versions. Never stamp the checkout or allocate a patch."""
import ast
import re
import sys
import tomllib
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2] / "v4"


def version(root=ROOT):
    windows = root / "build/Windows"
    web = root / "build/WEBGui"
    crate = tomllib.loads((windows / "Cargo.toml").read_text("utf-8"))["package"]
    number = crate["version"]
    if crate["name"] != "splined-windows" or not re.fullmatch(r"4\.(0|[1-9]\d*)\.(0|[1-9]\d*)", number):
        raise ValueError("Expected the committed numeric v4 Windows version")
    packages = tomllib.loads((windows / "Cargo.lock").read_text("utf-8"))["package"]
    if [p["version"] for p in packages if p["name"] == crate["name"]] != [number]:
        raise ValueError("Windows lock file differs from the v4 package")
    manifest = ElementTree.parse(windows / "gui/app.manifest")
    if manifest.find("{*}assemblyIdentity").get("version") != number + ".0":
        raise ValueError("Windows assembly version mismatch")
    backend = ast.parse((web / "webgui/backend/splined.py").read_text("utf-8"))
    fields = {target.id: ast.literal_eval(node.value)
              for node in backend.body if isinstance(node, ast.Assign)
              for target in node.targets if isinstance(target, ast.Name)
              and target.id in ("VERSION", "USER_AGENT")}
    if fields["VERSION"] != number or not fields["USER_AGENT"].startswith(f"SPLINED/{number} "):
        raise ValueError("WebGUI version mismatch")
    if f"    image: ghcr.io/scottia/splined:v{number}" not in (web / "compose.yaml").read_text("utf-8").splitlines():
        raise ValueError("Compose must pin the exact v4 image")
    return number


def check_dispatch(sha, ref, approved, number, tags):
    if ref != "refs/heads/main" or not re.fullmatch("[a-f0-9]{40}", sha) or approved != sha:
        raise ValueError("Dispatch from main with the exact approved production SHA")
    occupied = set(tags)
    if number in occupied or "v" + number in occupied:
        raise ValueError(f"Release tag already exists for {number}")


if __name__ == "__main__":
    import os
    import subprocess

    number = version()
    if sys.argv[1:] == ["--publish"]:
        check_dispatch(os.environ["GITHUB_SHA"], os.environ["GITHUB_REF"],
                       os.environ["APPROVED_SHA"], number,
                       subprocess.check_output(["git", "tag", "--list"], text=True).splitlines())
    elif sys.argv[1:]:
        raise SystemExit("Unsupported release mode")
    print(number)
