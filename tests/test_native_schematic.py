"""Mock export fixture; never evidence of a real OA transaction."""
from copy import deepcopy
from pathlib import Path
import asyncio
import json
import os
import sys
import tempfile
import unittest

from cmoslab.native_schematic import build, digest, save, SCHEMA
from stage_fixtures import chain,div
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT=Path(__file__).resolve().parents[1]

def fixture(spec=None):
    s=spec or chain(2)
    source={"schema":SCHEMA,"source":{"library":"mock_lab","cell":"original","view":"schematic"},
            "instances":[],"ports":{k:[{"name":f"port_{n}","net":n} for n in ns] for k,ns in s["ports"].items()}}
    for d in s["devices"]:
        source["instances"].append({"name":d["name"],"kind":d["kind"],
           "master":{"library":"mock_pdk","cell":d["kind"],"view":"symbol"},
           "terminals":[{"name":k.upper(),"role":k,"net":v} for k,v in d["pins"].items()],
           "parameters":{"w":"1.1322u","l":"180n","m":1,"flag":False,"typed":{"value":1,"type":"int"}}})
    return source,s["stages"],{"library":"mock_lab","cell":"working_copy","view":"schematic"}

class NativeManifest(unittest.TestCase):
    def test_exact_replay_full_divider(self):
        src,stages,dst=fixture(div());sha=digest(src)
        a,v=build(src,stages,dst,sha);b,w=build(src,stages,dst,sha)
        self.assertEqual((a,v),(b,w)); self.assertFalse(a["native_write"])
        self.assertEqual(a["native_source_snapshot"],src)
        self.assertEqual(len(a["terminal_bindings"]),98)
        self.assertEqual(a["verification"]["native_electrical_readback"],"NOT_RUN")
        self.assertEqual(a["manifest_sha256"],digest({k:v for k,v in a.items() if k!="manifest_sha256"}))
        self.assertEqual(a["geometry_sha256"],digest(a["geometry"]))
        self.assertEqual({(x["instance"],x["terminal"]):x["net"] for x in a["terminal_bindings"]},
                         {(d["name"],t["name"]):t["net"] for d in src["instances"] for t in d["terminals"]})
    def test_digest_refuses_parameter_and_net_change(self):
        src,stages,dst=fixture();sha=digest(src)
        for field in ("net","params"):
            a=deepcopy(src)
            if field=="net":a["instances"][0]["terminals"][0]["net"]="changed"
            else:a["instances"][0]["parameters"]["w"]="2u"
            with self.assertRaisesRegex(ValueError,"digest mismatch"): build(a,stages,dst,sha)
    def test_bad_sources(self):
        src,stages,dst=fixture()
        mutations=[
            lambda x:x["instances"][0]["terminals"].pop(),
            lambda x:x["instances"][0]["terminals"].append(x["instances"][0]["terminals"][0]),
            lambda x:x["instances"][0].pop("parameters"),
            lambda x:x["instances"][0]["master"].pop("library"),
            lambda x:x["ports"]["outputs"].append({"name":"other","net":x["ports"]["inputs"][0]["net"]}),
        ]
        for mutate in mutations:
            a=deepcopy(src);mutate(a)
            with self.assertRaises(ValueError):build(a,stages,dst,digest(a))
        with self.assertRaisesRegex(ValueError,"original source"):build(src,stages,src["source"],digest(src))
    def test_read_only_file_and_no_overwrite(self):
        src,stages,dst=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/"preview"
            a=save(src,stages,dst,digest(src),dest)
            first=Path(a["manifest"]).read_bytes()
            with self.assertRaises(FileExistsError):save(src,stages,dst,digest(src),dest)
            self.assertEqual(first,Path(a["manifest"]).read_bytes())
    def test_stdio(self):
        async def run():
            src,stages,dst=fixture()
            with tempfile.TemporaryDirectory() as out:
                p=StdioServerParameters(command=sys.executable,args=[str(ROOT/"server/serve_mcp.py")],
                                        env={**os.environ,"CMOSLAB_OUT":out})
                async with stdio_client(p) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        args={"source":src,"stages":stages,"target":dst,"expected_source_sha256":digest(src)}
                        resp=await session.call_tool("cmos_native_schematic_dry_run",args)
                        self.assertFalse(resp.isError)
                        payload=json.loads(resp.content[0].text)
                        self.assertFalse(payload["native_write"])
                        self.assertTrue(Path(payload["manifest"]).exists())
                        resp=await session.call_tool("cmos_native_schematic_dry_run",args)
                        self.assertIn("already exists",resp.content[0].text)
                        args["target"]=src["source"]
                        args["output_name"]="reject_original"
                        resp=await session.call_tool("cmos_native_schematic_dry_run",args)
                        self.assertIn("original source",resp.content[0].text)
        asyncio.run(run())
