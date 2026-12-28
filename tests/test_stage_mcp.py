"""The actual stdio MCP entry point, rather than only the Python function."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT=Path(__file__).resolve().parents[1]
class StageMCPTests(unittest.TestCase):
    def test_stdio_geometry_entrypoint(self):
        async def run():
            spec=json.loads((ROOT/"viewer/fixtures/exp1_common_source.json").read_text())
            with tempfile.TemporaryDirectory() as out:
                p=StdioServerParameters(command=sys.executable,args=[str(ROOT/"server/serve_mcp.py")],
                                        env={**os.environ,"CMOSLAB_OUT":out})
                async with stdio_client(p) as (read,write):
                    async with ClientSession(read,write) as s:
                        await s.initialize()
                        self.assertIn("cmos_layout_plan",[t.name for t in (await s.list_tools()).tools])
                        r=await s.call_tool("cmos_layout_plan",{"spec":spec,"output_name":"smoke"})
                        self.assertFalse(r.isError)
                        result=json.loads(r.content[0].text)
                        self.assertEqual(result["verification"]["source_terminal_map"],"EXACT")
                        self.assertEqual(result["verification"]["physical_layout"],"NOT_GENERATED")
                        for key in ("svg","plan","review"):
                            self.assertTrue(Path(result[key]).is_file())
                        repeated=await s.call_tool("cmos_layout_plan",{"spec":spec,"output_name":"smoke"})
                        self.assertIn("already exists",repeated.content[0].text)
                        bad=await s.call_tool("cmos_layout_plan",{"spec":spec,"output_name":"../unsafe"})
                        self.assertIn("Invalid output_name",bad.content[0].text)
        asyncio.run(run())
