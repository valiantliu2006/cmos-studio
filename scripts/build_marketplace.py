"""Build conventional personal-marketplace layout without copying private config.

Run from any directory: python scripts/build_marketplace.py PATH_TO_NEW_DIRECTORY
The source repository also contains marketplace.json for direct installation.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parents[1]
DIRS = (".zcode-plugin", "commands", "skills", "cmoslab", "server", "process", "examples", "tests")
FILES = (".mcp.json", "README.md", "LICENSE")


def build_marketplace(destination, root=ROOT):
    destination, root = Path(destination).resolve(), Path(root).resolve()
    # A fresh target is required; no arbitrary overwrite or deletion. The copy
    # allowlist excludes .git, config/, out/, chats, logs and all credentials.
    if destination.exists():
        raise FileExistsError(f"选择新的目录（不会覆盖已有目录）：{destination}")
    destination.mkdir(parents=True)
    plugin = destination / "plugins" / "cmos-studio"
    plugin.mkdir(parents=True)
    for name in DIRS:
        src = root / name
        if src.is_dir():
            shutil.copytree(src, plugin / name, ignore=shutil.ignore_patterns(
                "__pycache__", "*.pyc", "*.local.json", ".env", "*.log", "*.pem", "*.key"))
    for name in FILES:
        src = root / name
        if src.is_file():
            shutil.copy2(src, plugin / name)
    market = json.loads((root / "marketplace.json").read_text(encoding="utf-8"))
    market["plugins"][0]["source"] = "./plugins/cmos-studio"
    (destination / "marketplace.json").write_text(
        json.dumps(market, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = json.loads((plugin / ".zcode-plugin/plugin.json").read_text(encoding="utf-8"))
    if manifest["version"] != market["plugins"][0]["version"]:
        raise ValueError("marketplace 和 plugin 版本号不一致")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", help="未存在的个人市场目录")
    args = parser.parse_args()
    print(build_marketplace(args.destination))
