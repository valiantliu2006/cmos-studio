"""Pin the v1 SDK used by the actual server; test installed entrypoint."""
import unittest
from pathlib import Path
from importlib.metadata import version
ROOT=Path(__file__).resolve().parents[1]

class InstallContract(unittest.TestCase):
    def test_v1_dependency_and_market_install_documentation(self):
        entries=[line.strip() for line in (ROOT/"requirements.txt").read_text().splitlines() if line.strip() and not line.lstrip().startswith("#")]
        self.assertEqual([e for e in entries if e.startswith("mcp")],["mcp==1.29.0"])
        for path in ("README.md","docs/USER_GUIDE_CN.md","scripts/build_marketplace.py","server/serve_mcp.py"):
            with self.subTest(path=path):
                self.assertIn("mcp==1.29.0",(ROOT/path).read_text())
        # Do not unnecessarily reject an existing compatible v1 installation.
        self.assertTrue(version("mcp").startswith("1."))
        from mcp.server.fastmcp import FastMCP
        self.assertTrue(callable(FastMCP))
