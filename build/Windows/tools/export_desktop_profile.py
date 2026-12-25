"""Export the two layout values supported by the native Windows desktop."""

import argparse
from pathlib import Path
import re
import tomllib

WINDOWS = Path(__file__).resolve().parents[1]
CSS = WINDOWS.parent / "WEBGui" / "webgui" / "static" / "display.css"


def export(css: str, version: str) -> str:
    # Fail on a missing or ambiguous declaration. Never copy CSS or scripts.
    desktop = css.split("[data-profile=desktop][data-layout=wide] {")
    if len(desktop) != 2:
        raise ValueError("Expected one wide Desktop profile")
    widths = re.findall(
        r"#taskOverview\s+#albumGrid:not\(\.list-view\)\s*\{[^}]*?"
        r"auto-fill,\s*minmax\(min\((\d+)px,\s*100%\)",
        desktop[1].split("\n  }", 1)[0],
    )
    ratios = re.findall(
        r"#overviewScene\s*\{[^}]*?aspect-ratio:\s*(\d+)\s*/\s*(\d+)\s*;",
        css,
    )
    if len(widths) != 1 or len(ratios) != 1:
        raise ValueError("Expected a single album width and overview aspect ratio")
    width = int(widths[0])
    x, y = map(int, ratios[0])
    if not x or not 160 <= width <= 320 or not 25 <= round(100 * y / x) <= 55:
        raise ValueError("Layout is outside the supported Windows ranges")
    if not re.fullmatch(r"[0-9a-zA-Z.+-]+", version):
        raise ValueError("Invalid Windows version")
    return (
        "# SPLINED Desktop profile generated from WebGUI\n"
        f'format = 1\nclient_version = "{version}"\n'
        f"album_width = {width}\nbanner_percent = {round(100 * y / x)}\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Windows desktop profile (.toml)")
    parser.add_argument("--check", action="store_true", help="Check the profile without writing")
    args = parser.parse_args()
    if args.output.suffix.lower() != ".toml":
        parser.error("Choose a .toml file")
    version = tomllib.loads((WINDOWS / "Cargo.toml").read_text(encoding="utf-8"))["package"]["version"]
    text = export(CSS.read_text(encoding="utf-8"), version)
    if args.check:
        if args.output.read_text(encoding="utf-8") != text:
            parser.error("Profile is out of date")
        return
    if args.output.exists() and not args.output.read_bytes().startswith(b"# SPLINED Desktop profile generated from WebGUI"):
        parser.error("Choose a new file or a previously generated profile")
    args.output.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
