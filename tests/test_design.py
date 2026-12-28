"""Standalone requirement-to-drawing and feedback regressions."""
import json
from pathlib import Path
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import urlopen,Request
from unittest.mock import patch

from cmoslab import design as D, metrics as M, confirmed_draw as F, spicein_handoff as S
from cmoslab import tuning as T, display as UI
from cmoslab.synthesis import requirements
from test_confirmed_draw import MODELS, PORTS, INV

class DesignTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.out=Path(tmp.name)
        self.addCleanup(tmp.cleanup)

    def run_design(self,request,**kw):
        return D.design(request,output=self.out,search=kw.pop("search","off"),**kw)

    def test_metric_scale_and_inequality(self):
        self.assertEqual(M.metric_in({"gbw_hz":10e6},"gbw_mhz"),10)
        self.assertFalse(M.goal_residual("gbw_mhz",10,"min",100)[0])
        self.assertEqual(M.metric_in({"power_uw":2000},"power_mw"),2)
        r=requirements("共源，5kΩ，增益大于16dB，功耗小于2 mW")
        self.assertEqual(r["load_ohm"],5000)
        self.assertLess(r["goals"]["power_uw"]["value"],2000)
        self.assertGreater(r["goals"]["ac_gain_db"]["value"],16)
        m=requirements("ICMR 0.7~1.5 V，供电1.8V，运放 GBW 0.6~1 GHz")
        self.assertEqual(m["supply_v"],1.8)
        self.assertEqual(m["goals"]["unity_cross_hz"]["lo"],6e8)

    def test_unbound_flat_values_never_stage(self):
        for text in (INV.replace("1u","WUNKNOWN"),INV+"",INV.replace(".end","R1 VDD Y R_unknown\n.end")):
            f=F.prepare(text,MODELS,PORTS)
            if text==INV:
                self.assertIsNotNone(S.handoff(f)[1])
                continue
            report,deck=S.handoff(f)
            self.assertIsNone(deck)
            self.assertTrue(report["unresolved_symbols"])
            with self.assertRaisesRegex(ValueError,"Unresolved"):S.stage_guest(None,f,"","")

    def test_de_and_freeze(self):
        result=self.run_design("设计一个1.8V共源放大器，增益大于20dB，负载5kΩ",search="de",n_scan=10)
        files=result["files"]
        saved=json.loads(Path(files["design.json"]).read_text())
        self.assertEqual(saved["history"]["scan"]["search"],"de")
        frozen=json.loads(Path(files["confirmed_source.json"]).read_text())
        self.assertEqual(frozen["source_sha256"],result["verification"]["source_sha256"])
        self.assertEqual(frozen["source"]["netlist"],Path(files["core.sp"]).read_text())
        self.assertEqual(frozen,F.prepare(**frozen["source"]))
        self.assertEqual(result["verification"]["source_terminals"],16)
        self.assertEqual(result["verification"]["native_virtuoso"],"NOT_RUN")
        self.assertIn("devices/nmos4.sym",Path(files["schematic.sch"]).read_text())

    def test_impossible_goals_and_miller(self):
        r=self.run_design("两级 Miller 运放，增益至少300dB，负载1pF")
        self.assertEqual(r["check"]["status"],"CANDIDATE_UNMET")
        self.assertFalse(r["check"]["metrics"]["gain_db"]["met"])
        r=self.run_design("实验二")
        self.assertIsNotNone(r["check"]["metrics"]["icmr_lo_v"]["value"])
        self.assertIn("open_bw_hz",r["check"]["metrics"])

    def test_digital(self):
        r=self.run_design("设计一个1.8V 2.8GHz下降沿二分频器，输入50Ω 0dBm，负载10fF")
        self.assertEqual(r["check"]["status"],"LOGIC_ONLY")
        self.assertEqual(r["check"]["falling_edges"],16)
        self.assertEqual(r["verification"]["source_terminals"],96)
        self.assertEqual(r["requirements"]["frequency_hz"],2.8e9)
        self.assertTrue({"clock.svg","master.svg","slave.svg","rf_bench.sp"}<=r["files"].keys())
        self.assertEqual(r["hierarchy"]["proof"]["comparison"],"EXACT_ORIGINAL_FLAT_GRAPH")
        self.assertEqual(r["hierarchy"]["proof"]["source_primitive_count"],24)
        self.assertEqual(r["hierarchy"]["proof"]["terminal_count"],96)
        self.assertTrue(Path(r["files"]["hierarchy.sp"]).is_file())
        self.assertTrue(Path(r["files"]["hierarchy_equivalence.json"]).is_file())
        import os
        if os.environ.get("CMOSLAB_TEST_XSCHEM"):
            self.assertEqual(r["hierarchy"]["status"],"EXACT_NATIVE_XSCHEM_HIERARCHY")
            self.assertTrue(Path(r["files"]["hierarchy_top.sch"]).is_file())


    def test_custom_candidate(self):
        spec=dict(ports=dict(inputs=["a"],outputs=["y"],power=["vdd"],ground=["0"]),
                  lines=["M1 y a 0 0 NMOS W=1u L=180n","M2 y a vdd vdd PMOS W=2u L=180n"])
        with self.assertRaises(ValueError):self.run_design("反相器",candidate=spec)
        d=self.run_design("自拟候选",family="custom",candidate=spec)
        self.assertEqual(d["check"]["status"],"CONNECTIVITY_ONLY")
        spec["lines"][0]="M1 y a 0 vdd NMOS W=1u L=180n"
        with self.assertRaises(ValueError):self.run_design("体端错误",family="custom",candidate=spec)

    def test_decline_mismatched_templates(self):
        for text in ("上升沿二分频器","三级运放","三输入与非门","带隙基准","折叠运放","共源和共栅放大器","电源-1.8V共源放大器","差分放大器"):
            with self.assertRaises(ValueError):self.run_design(text)
        self.assertFalse(list(self.out.iterdir()))

    def test_reject_tampered_export(self):
        original=D.spice_core
        with patch.object(D,"spice_core",lambda *a:original(*a).replace("out vin","out vdd",1)):
            with self.assertRaisesRegex(ValueError,"changed device"):self.run_design("反相器")
        self.assertFalse(list(self.out.iterdir()))

    def test_display_tune_and_redraw(self):
        UI.control("close")
        self.addCleanup(UI.control,"close")
        with patch.object(D.api,"out_dir",return_value=self.out),patch.object(T,"_CURRENT",None):
            u=UI.control("open","home")["url"].split("#")[0]
            def send(url,data,origin=u.split("/s/")[0]):
                req=Request(u+url,data=json.dumps(data).encode(),headers={"Origin":origin,"Content-Type":"application/json"})
                with urlopen(req,timeout=25) as resp:return json.load(resp)
            payload={"request":"设计共源放大器，增益>16dB","search":"off"}
            with self.assertRaises(HTTPError):send("design",payload,"https://example.org")
            with self.assertRaises(HTTPError):send("design",dict(payload,path="/tmp"))
            r=send("design",payload)
            with urlopen(u+"report/"+r["id"]+"/",timeout=5) as resp:
                self.assertIn("共源放大器",resp.read().decode())
            session=send("link",{"id":r["id"]})["id"]
            try:
                w=T.current()
                link="tuning/"+session+"/"
                p=send(link+"preview",{"revision":1,"parameter":"width","value":48e-6})
                self.assertIn("M1",p["devices"])
                self.assertEqual(w.revision,1)
                send(link+"edit",{"revision":1,"parameters":{"width":{"value":48e-6}}})
                ctx={"session":session,"id":r["id"],"revision":1}
                with self.assertRaises(HTTPError):send("redraw",ctx)
                r2=send("redraw",dict(ctx,revision=2))
                self.assertNotEqual(r["id"],r2["id"])
                self.assertNotEqual(Path(r["files"]["core.sp"]).read_bytes(),Path(r2["files"]["core.sp"]).read_bytes())
                updated=json.loads(Path(r2["files"]["design.json"]).read_text())
                self.assertAlmostEqual(updated["parameters"]["width"],48e-6)
            finally:T.control("stop")
