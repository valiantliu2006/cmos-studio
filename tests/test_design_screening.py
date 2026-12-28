"""R14: model provenance, truthful ICMR, and verified selection."""
import math
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from cmoslab import design as D, metrics as M, netlist as N, synthesis as S, course as C

class Screening(unittest.TestCase):
    def test_icmr_rejects_bad_nominal_even_when_other_devices_are_saturated(self):
        req=S.requirements("实验二")
        deck,_,_=S.template("miller",req)
        nominal=N.parse(deck({}),"nominal")
        a=M.analyze(nominal,{},fast=True,swing=True)
        self.assertTrue(a.swing["icmr_valid"])
        self.assertEqual(a.swing["icmr_mode"],"unity_follower")
        self.assertAlmostEqual(a.swing["icmr_lo_v"],.85,places=2)
        # An intentionally undersized reference MOS creates excessive overdrive
        # in the tail device. The old range excluded it and appeared too wide.
        invalid=N.parse(deck({}).replace("W=40u L=1u","W=20u L=1u"),"invalid")
        b=M.analyze(invalid,{},fast=True,swing=True)
        self.assertTrue(b.ok)
        self.assertIn("M2",[d["name"] for d in b.devices if d["region"]!="saturation"])
        self.assertFalse(b.swing["icmr_valid"])
        self.assertIsNone(b.metrics["icmr_lo_v"])
        self.assertIsNone(b.metrics["icmr_hi_v"])
        self.assertIn("M2",b.swing["icmr_lo_v_why"])
        self.assertFalse(D.score(b,req["goals"])["metrics"]["icmr_lo_v"]["met"])

    def test_real_model_card_is_explicit_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as t:
            a=D.design("1.8V 共源",search="off",output=t,model_card="smic018_tt")
            self.assertEqual(a["requirements"]["model_card"],"smic018_tt")
            self.assertEqual(a["check"]["model_card"]["name"],"smic018_tt")
            self.assertEqual(a["check"]["model_card"]["source"],"spectre-calibrated")
            self.assertIn(".process smic018_tt",Path(a["files"]["design.sp"]).read_text())
            b=D.design("1.8V 共源",search="off",output=t,values=a["parameters"],model_card="smic018_tt")
            self.assertEqual(a["check"],b["check"])
            with self.assertRaises(ValueError): D.design("共源",model_card="../../x",output=t)
            with self.assertRaises(ValueError): D.design("反相器",model_card="smic018_tt",output=t)

    def test_extended_miller_real_screening_and_profile_roundtrip(self):
        with tempfile.TemporaryDirectory() as t:
            a=D.design("实验二",search="off",output=t,miller_sizing="extended")
            self.assertEqual(a["check"]["status"],"MODEL_TARGETS_MET")
            self.assertGreaterEqual(a["check"]["metrics"]["open_bw_hz"]["value"],1.2e6)
            self.assertEqual(a["check"]["sizing_profile"],"extended")
            self.assertTrue(a["check"]["weak_inversion_sensitive_devices"])
            self.assertEqual(a["check"]["model_crosscheck"]["status"],"CANDIDATE_UNMET")
            self.assertFalse(a["check"]["model_crosscheck"]["check"]["metrics"]["open_bw_hz"]["met"])
            self.assertEqual(len(a["parameters"]),11)
            import os
            native=Path(a["files"]["presentation.sch"]).read_text()
            self.assertEqual(native.count("hide_texts=true"),10)
            self.assertEqual(native.count("T {@name}"),10)
            self.assertNotIn("hide_texts=true",Path(a["files"]["schematic.sch"]).read_text())
            if os.environ.get("CMOSLAB_TEST_XSCHEM"):
                self.assertEqual(a["verification"]["native_presentation"],"EXACT")
                import subprocess
                sch=Path(a["files"]["presentation.sch"])
                svg=sch.parent/"visual_test.svg"
                subprocess.run([os.environ["CMOSLAB_TEST_XSCHEM"],"-x","-q","--svg","--plotfile",str(svg),"--tcl","set text_svg 1",str(sch)],cwd=sch.parent,check=True,timeout=40,capture_output=True)
                image=svg.read_text()
                for name in [f"M{i}" for i in range(1,9)]+["RZ","CC"]:
                    self.assertIn(">"+name+"</text>",image)
                self.assertNotIn("hide_texts",image)

            b=D.design("实验二",search="off",output=t,values=a["parameters"],miller_sizing="extended")
            self.assertEqual(a["check"],b["check"])
            with self.assertRaises(ValueError):
                D.design("实验二",search="off",output=t,values=a["parameters"])
            cross=D.design("实验二",search="off",output=t,values=a["parameters"],
                           miller_sizing="extended",model_card="smic018_tt")
            self.assertEqual(cross["check"]["status"],"CANDIDATE_UNMET")
            self.assertFalse(cross["check"]["metrics"]["open_bw_hz"]["met"])
            self.assertEqual(cross["check"]["model_card"]["name"],"smic018_tt")

    def test_secondary_card_breaks_primary_pass_tie_before_power(self):
        req=S.requirements("共源，增益>18dB")
        deck,ports,core=S.template("cs",req)
        primary=N.parse(deck({}),"cs").resolve_process()
        secondary=object()
        def mocked_analyze(nl, values, model):
            return (nl.params["rd"],model)
        def mocked_score(result, goals, **kwargs):
            rd,model=result
            passed=model is primary or rd==1000
            return dict(operating_point_ok=True,metrics={"ac_gain_db":dict(met=passed,gap=0 if passed else .1)},
                        power_uw=rd)
        opt=SimpleNamespace(all_values={"rd":1000})
        with patch.object(M,"analyze",side_effect=mocked_analyze),patch.object(D,"score",side_effect=mocked_score):
            selected,verified=D._select_serialized(deck,"cs",primary,ports,core,req["goals"],opt,[],secondary=secondary)
        self.assertEqual(selected[0],"optimizer_final")
        self.assertEqual(selected[1]["rd"],1000)
        self.assertTrue(selected[2]["secondary_screen"]["metrics"]["ac_gain_db"]["met"])

    def test_shortlist_full_analysis_discards_optimistic_fast_metrics(self):
        req=S.requirements("共源，增益>18dB")
        deck,ports,core=S.template("cs",req)
        nl=N.parse(deck({}),"cs");proc=nl.resolve_process()
        # Each actual candidate has a distinct serialized resistor value.
        test_values=[{"rd":v} for v in (900,200,3000,1000)]
        actual=[]
        for values in test_values:
            r=M.analyze(N.parse(deck(values),"cs"),{},proc)
            actual.append(D.score(r,req["goals"]))
        # Fabricated optimistic fast nomination must not determine publication.
        points=[("scan",dict(values=vals,metrics={"ac_gain_db":999},feasible=True,F=i))
                for i,vals in enumerate(test_values)]
        winner,verified=D._select_serialized(deck,"cs",proc,ports,core,req["goals"],
                                             SimpleNamespace(all_values=test_values[1]),points)
        self.assertEqual(D.rank(winner[2]),min(D.rank(c) for c in actual))
        self.assertNotEqual(winner[2]["metrics"]["ac_gain_db"]["value"],999)
        self.assertEqual(len(verified),4)
        self.assertEqual(verified[0]["source"],"initial")

if __name__=="__main__":unittest.main()
