"""Real stdio MCP; experimental tool is preview-only and preserves old data."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from stage_fixtures import chain
from physical_fixtures import synthetic

ROOT=Path(__file__).resolve().parents[1]
class PhysicalMCPTests(unittest.TestCase):
    def test_stdio_preview(self):
        async def run():
            spec=chain(1);t,p,ports,b=synthetic(spec)
            args=dict(spec=spec,technology=t,placement=p,ports=ports,bounds=b,output_name="physical")
            with tempfile.TemporaryDirectory() as out:
                server=StdioServerParameters(command=sys.executable,args=[str(ROOT/"server/serve_mcp.py")],
                                              env={**os.environ,"CMOSLAB_OUT":out})
                async with stdio_client(server) as (read,write):
                    async with ClientSession(read,write) as s:
                        await s.initialize()
                        self.assertIn("cmos_physical_plan_preview",[t.name for t in (await s.list_tools()).tools])
                        r=await s.call_tool("cmos_physical_plan_preview",args)
                        self.assertFalse(r.isError)
                        data=json.loads(r.content[0].text)
                        self.assertFalse(data["native_write"])
                        self.assertEqual(data["verification"]["drc"],"NOT_RUN")
                        path=Path(data["plan"]);orig=path.read_bytes()
                        self.assertTrue(Path(data["svg"]).is_file())
                        report=Path(data["review"]).read_text()
                        self.assertIn('id="layer"',report)
                        self.assertIn('id="net"',report)
                        self.assertIn('DRC, LVS and PEX NOT RUN',report)
                        r=await s.call_tool("cmos_physical_plan_preview",args)
                        self.assertIn("already exists",r.content[0].text)
                        self.assertEqual(path.read_bytes(),orig)
                        bad=await s.call_tool("cmos_physical_plan_preview",{**args,"technology":{},"output_name":"bad"})
                        self.assertIn("rejected",bad.content[0].text)
                        self.assertFalse((Path(out)/"physical_previews/bad").exists())
                        bad=await s.call_tool("cmos_physical_plan_preview",{**args,"output_name":"../outside"})
                        self.assertIn("Invalid output_name",bad.content[0].text)
        asyncio.run(run())


    def test_stdio_auto_preview(self):
        from test_physical_auto import inputs
        from cmoslab.physical_place import audit_auto
        async def run():
            spec=chain(1);t,c,l=inputs(spec)
            args=dict(spec=spec,technology=t,master_choices=c,port_layers=l,candidate_budget=2,
                      output_name="auto")
            with tempfile.TemporaryDirectory() as out:
                server=StdioServerParameters(command=sys.executable,args=[str(ROOT/"server/serve_mcp.py")],
                                              env={**os.environ,"CMOSLAB_OUT":out})
                async with stdio_client(server) as (read,write):
                    async with ClientSession(read,write) as s:
                        await s.initialize()
                        self.assertIn("cmos_auto_physical_preview",[t.name for t in (await s.list_tools()).tools])
                        resp=await s.call_tool("cmos_auto_physical_preview",args)
                        self.assertFalse(resp.isError)
                        data=json.loads(resp.content[0].text)
                        self.assertFalse(data["native_write"])
                        self.assertEqual(data["verification"]["rail_trunk_count"],2)
                        p=json.loads(Path(data["plan"]).read_text())
                        self.assertEqual(audit_auto(p["input"],p["technology"],p["master_choices"],p["port_layers"],p["result"]),data["verification"])
                        self.assertTrue(Path(data["svg"]).is_file())
                        self.assertTrue(Path(data["review"]).is_file())
                        bad=await s.call_tool("cmos_auto_physical_preview",{**args,"master_choices":{},"output_name":"bad"})
                        self.assertIn("rejected",bad.content[0].text)
                        self.assertFalse((Path(out)/"physical_previews/bad").exists())
        asyncio.run(run())
