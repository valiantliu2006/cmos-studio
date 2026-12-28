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
DIRS = (".zcode-plugin", "commands", "skills", "cmoslab", "server", "process", "examples", "tests", "scripts", "hooks", "docs", "viewer")
FILES = (".mcp.json", ".gitignore", "README.md", "LICENSE", "requirements.txt", "marketplace.json")


def build_marketplace(destination, root=ROOT, python_path=None):
    destination, root = Path(destination).resolve(), Path(root).resolve()
    if python_path is not None and (not isinstance(python_path,str) or not python_path.strip() or
                                    python_path.strip()!=python_path or any(ord(c)<32 for c in python_path)):
        raise ValueError("Invalid interpreter command; provide an executable path, not a shell command")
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
    if python_path is not None:
        config=plugin/".mcp.json"
        mcp=json.loads(config.read_text(encoding="utf-8"))
        # Optional host compatibility variant: a literal executable argument,
        # no shell expansion, credentials, or modification to source config.
        mcp["mcpServers"]["cmos-studio"]["command"]=python_path
        config.write_text(json.dumps(mcp,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    market = json.loads((root / "marketplace.json").read_text(encoding="utf-8"))
    market["plugins"][0]["source"] = "./plugins/cmos-studio"
    (destination / "marketplace.json").write_text(
        json.dumps(market, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (destination / "README.md").write_text(
        "# CMOS Studio 个人插件市场\n\n"
        "在 ZCode 插件市场添加本目录（根含 marketplace.json），安装 CMOS Studio。\n"
        "用本机 Python 执行 python -m pip install -r plugins/cmos-studio/requirements.txt，"
        "新安装固定 MCP SDK v1 (mcp==1.29.0)，建议使用独立虚拟环境，避免影响其他插件；再将同一个解释器配置为 python_path。\n"
        "详细配置、Virtuoso 实时显示与调参工作台使用见 plugins/cmos-studio/README.md。\n"
        "安装包不包含 Cadence 软件、PDK 或本机凭据。\n", encoding="utf-8")
    manifest = json.loads((plugin / ".zcode-plugin/plugin.json").read_text(encoding="utf-8"))
    if manifest["version"] != market["plugins"][0]["version"]:
        raise ValueError("marketplace 和 plugin 版本号不一致")
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", help="未存在的个人市场目录")
    parser.add_argument("--python-path",help="Optional literal interpreter executable (for hosts without user_config interpolation)")
    args = parser.parse_args()
    print(build_marketplace(args.destination,python_path=args.python_path))
