"""Isolate production and DEV distribution without changing numeric app versions."""
from __future__ import annotations

import argparse
import re


def channel_contract(channel: str, version: str, run_id: str, attempt: str) -> tuple[str, str, str]:
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Application version must be numeric X.Y.Z")
    if channel == "production":
        return "main", version, "latest"
    if channel != "dev":
        raise ValueError("Unsupported release channel")
    if not all(re.fullmatch(r"[1-9][0-9]*", value) for value in (run_id, attempt)):
        raise ValueError("DEV requires a positive run ID and attempt")
    return "dev", f"{version}-dev.{run_id}.{attempt}", "dev"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("channel")
    parser.add_argument("version")
    parser.add_argument("run_id")
    parser.add_argument("attempt")
    args = parser.parse_args()
    print(*channel_contract(args.channel, args.version, args.run_id, args.attempt))
