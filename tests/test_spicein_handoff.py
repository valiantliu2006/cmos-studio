import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from cmoslab.confirmed_draw import prepare,build
from cmoslab.spicein_handoff import handoff,stage_guest
from test_confirmed_draw import INV,MODELS,PORTS
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(__file__).resolve().parents[1]

class FakeGuest:
    def __init__(self,running=True,user="ordinary"):
        self.cfg={"user":user};self.guest_dir="/home/ordinary/lab/cmoslab"
        self.vmx="test.vmx";self.running=running;self.calls=[];self.files={}
    def is_running(self):return self.running
    def vmrun(self,*args,**kw):self.calls.append(("vmrun",args,kw))
    def copy_to(self,host,guest):self.calls.append(("copy",(host,guest)));self.files[guest]=Path(host).read_bytes()
    def copy_from(self,guest,host):self.calls.append(("readback",(guest,host)));Path(host).write_bytes(self.files[guest])

class SpiceInTests(unittest.TestCase):
    def test_handoff_exact_order_and_no_mapping_guess(self):
        text=".SUBCKT INVERT Y A VSS VDD\n"+INV.replace(".end\n",".ENDS INVERT\n")
        p=prepare(text,MODELS,PORTS);r,deck=handoff(p)
        self.assertIn("*.PININFO Y:O A:I VSS:B VDD:B",deck)
        self.assertIn(" Y A VSS VDD\n",deck)
        self.assertIn("M1 Y A VSS VSS nch w=1u l=180n nf=2",deck)
        self.assertEqual(r["native_virtuoso"],"NOT_RUN")
        self.assertEqual(r["scope"],"STAGED_NETLIST_ONLY_MAPPING_REQUIRED")
        self.assertEqual(r["source_selectors"]["nch"]["source_roles"],["d","g","s","b"])
        self.assertNotIn("master",r["source_selectors"]["nch"])
    def test_slash_is_blocked_only_for_virtuso_handoff(self):
        text=INV.replace("M1","Mtop/M1")
        r,deck=handoff(prepare(text,MODELS,PORTS))
        self.assertIsNone(deck);self.assertEqual(r["scope"],"NOT_STAGEABLE")
    def test_guest_stage_only_fresh_path_and_tamper_rejection(self):
        p=prepare(INV,MODELS,PORTS)
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)/"draw"
            out=build(INV,MODELS,PORTS,p["source_sha256"],base,False)
            src=out["files"]["spicein"];mp=out["files"]["spicein_mapping"]
            vm=FakeGuest()
            r=stage_guest(vm,p,src,mp)
            self.assertFalse(r["native_write"])
            self.assertEqual([x[0] for x in vm.calls],["vmrun","copy","copy","readback","readback"])
            self.assertIn("/bin/mkdir",vm.calls[0][1])
            self.assertTrue(r["guest_netlist"].startswith(vm.guest_dir+"/spicein_"))
            for bad in (FakeGuest(False),FakeGuest(user="root")):
                with self.assertRaises(ValueError):stage_guest(bad,p,src,mp)
                self.assertFalse(bad.calls)
            Path(src).write_text("tampered")
            with self.assertRaises(ValueError):stage_guest(FakeGuest(),p,src,mp)
    def test_actual_mcp_netlist_first_entrypoint(self):
        async def run():
            with tempfile.TemporaryDirectory() as out:
                params=StdioServerParameters(command=sys.executable,args=[str(ROOT/"server/serve_mcp.py")],
                            env={**os.environ,"CMOSLAB_OUT":out})
                async with stdio_client(params) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        args={"netlist":INV,"model_types":MODELS,"ports":PORTS}
                        p=await session.call_tool("cmos_netlist_drawing_prepare",args)
                        self.assertFalse(p.isError)
                        data=json.loads(p.content[0].text)
                        result=await session.call_tool("cmos_confirmed_netlist_draw",{**args,
                           "expected_source_sha256":data["source_sha256"],"output_name":"test"})
                        self.assertFalse(result.isError)
                        res=json.loads(result.content[0].text)
                        self.assertTrue(Path(res["files"]["xschem"]).is_file())
                        self.assertTrue(Path(res["files"]["spicein"]).is_file())
                        self.assertEqual(res["verification"]["native_virtuoso"],"NOT_RUN")
                        self.assertIn("STAGED_NETLIST_ONLY",res["spicein_handoff"]["scope"])
                        bad=await session.call_tool("cmos_spicein_stage_guest",{"output_name":"../bad","expected_source_sha256":data["source_sha256"]})
                        self.assertIn("Invalid output_name",bad.content[0].text)
        asyncio.run(run())
