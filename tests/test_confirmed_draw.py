"""Netlist-first actual editable Xschem backend, no PDK/native-OA claims."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from cmoslab.confirmed_draw import prepare,build
from cmoslab.xschem_backend import compare_spice,verify_directory

MODELS={"nch":"nmos","pch":"pmos"}
PORTS={"inputs":["A"],"outputs":["Y"],"power":["VDD"],"ground":["VSS"]}
INV="M1 Y A VSS VSS nch w=1u l=180n nf=2\nM2 Y A VDD VDD pch w=2u l=180n\n.end\n"
READBACK="**.subckt schematic A Y VDD VSS\n*.ipin A\n*.opin Y\n*.iopin VDD\n*.iopin VSS\nM1 Y A VSS VSS nch w=1u l=180n nf=2 m=1\nM2 Y A VDD VDD pch w=2u l=180n m=1\n.end\n"

class ConfirmedDraw(unittest.TestCase):
    def test_draw_direct_netlist_and_freeze(self):
        p=prepare(INV,MODELS,PORTS)
        self.assertEqual(p["stage_spec"]["devices"][0]["pins"]["b"],"VSS")
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"draw"
            with self.assertRaisesRegex(ValueError,"digest mismatch"):
                build(INV.replace("1u","3u"),MODELS,PORTS,p["source_sha256"],root,False)
            self.assertFalse(root.exists())
            r=build(INV,MODELS,PORTS,p["source_sha256"],root,False)
            self.assertTrue(r["conventional_audit"]["all_boundary_ports_wired"])
            self.assertEqual(r["verification"]["native_virtuoso"],"NOT_RUN")
            sch=Path(r["files"]["xschem"]).read_text()
            self.assertIn("devices/nmos4.sym",sch);self.assertIn("devices/pmos4.sym",sch)
            self.assertIn("nf=2",sch);self.assertIn("N ",sch)
            self.assertEqual(len(json.loads(Path(r["files"]["receipt"]).read_text())["terminal_bindings"]),8)
            with self.assertRaises(FileExistsError):build(INV,MODELS,PORTS,p["source_sha256"],root,False)
    def test_strict_reject_no_hidden_drops(self):
        for t in (INV.replace("w=1u",""),INV.replace("nch","unmapped"),
                  INV.replace("VSS VSS","VSS"),INV.replace("w=1u","w=1u foo=1"),
                  INV.replace(".end",".include file.sp"),INV.replace(".end","X1 A Y arbitrary"),
                  INV.replace("M2","m1"),INV.replace("Y A VDD","y A VDD"),
                  INV.replace("w=1u","w={exec}"),INV+".param x=1\n"):
            with self.subTest(t=t):
                with self.assertRaises(ValueError):prepare(t,MODELS,PORTS)
    def test_independent_comparator(self):
        spec=prepare(INV,MODELS,PORTS)["stage_spec"]
        self.assertEqual(compare_spice(spec,READBACK)["xschem_netlist"],"EXACT")
        for wrong in (READBACK.replace("M1 Y A VSS VSS","M1 VSS A Y VSS"),
                      READBACK.replace("nf=2","nf=3"),READBACK.replace("*.opin Y","*.ipin Y"),READBACK.replace("A Y VDD VSS","Y A VDD VSS"),
                      READBACK.replace("pch w=2u","pch w=3u")):
            with self.assertRaises(ValueError):compare_spice(spec,wrong)
    def test_isolated_subckt_order_strict(self):
        text=".subckt inverter Y A VSS VDD\n"+INV.replace(".end\n",".ends inverter\n")
        p=prepare(text,MODELS,PORTS)
        self.assertEqual(p["stage_spec"]["port_order"],["Y","A","VSS","VDD"])
        with self.assertRaises(ValueError):prepare(text.replace(".ends inverter",".ends wrong"),MODELS,PORTS)
        with self.assertRaises(ValueError):prepare(text+text,MODELS,PORTS)
    @unittest.skipUnless(os.environ.get("CMOSLAB_TEST_XSCHEM"),"external genuine Xschem not configured")
    def test_real_xschem_roundtrip(self):
        p=prepare(INV,MODELS,PORTS)
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/"draw"
            build(INV,MODELS,PORTS,p["source_sha256"],root,False)
            check=verify_directory(p["stage_spec"],root,executable=os.environ["CMOSLAB_TEST_XSCHEM"],
                                   rcfile=os.environ.get("CMOSLAB_TEST_XSCHEMRC"))
            self.assertEqual(check["xschem_netlist"],"EXACT",check)
