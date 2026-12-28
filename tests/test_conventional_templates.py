import unittest
from copy import deepcopy
from collections import defaultdict
from cmoslab.stage_render import plan,export
from stage_fixtures import amp,tg,inv,spec
import test_stage_readability as readability
from pathlib import Path
import tempfile,json

class ConventionalTests(unittest.TestCase):
    def assert_conventional(self,s):
        r,v=plan(s)
        self.assertTrue(r.get("conventional_audit"),r["presentation_template"])
        a=r["conventional_audit"];self.assertEqual(a["critical_signal_islands"],"ONE_PER_NET")
        self.assertTrue(a["all_boundary_ports_wired"]);self.assertEqual(a["wire_text_overlap"],0)
        self.assertEqual(a["dangling_wire_ends"],0)
        readability.Readability().assert_islands(s,r,v)
        return r,v
    def test_four_analog_current_paths(self):
        for k in ("cs","cg","sf","cascode"):
            s=amp(k);r,_=self.assert_conventional(s)
            points={(p["device"],p["role"]):p["point"] for p in r["source_terminals"]}
            self.assertEqual(points["CI","a"][1],points["CI","b"][1])
            self.assertEqual(points["CO","a"][1],points["CO","b"][1])
            self.assertEqual(points["RL","a"][0],points["RL","b"][0])
    def test_parallel_orientation_never_rewrites_source(self):
        s=spec([("switch",tg("T","A","B","EN","ENB"),["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"])
        n=s["devices"][1];n["pins"]["d"],n["pins"]["s"]=n["pins"]["s"],n["pins"]["d"]
        original=deepcopy(s);r,_=self.assert_conventional(s);self.assertEqual(s,original)
        pts={(p["device"],p["role"]):p for p in r["source_terminals"]}
        self.assertEqual(pts["TP","d"]["point"][1],pts["TP","s"]["point"][1])
        self.assertEqual(pts["TN","d"]["point"][0],pts["TP","s"]["point"][0])
        self.assertEqual(pts["TN","s"]["point"][0],pts["TP","d"]["point"][0])
    def test_flat_latch_real_feedback(self):
        ds=tg("X","D","M","CK","CKB")+inv("I","M","MB")+inv("J","MB","Q")+tg("Y","Q","M","CKB","CK")
        s=spec([("latch",ds,["D","CK","CKB"],["Q"])],["D","CK","CKB"],["Q"])
        r,_=self.assert_conventional(s)
        for n in ("D","M","MB","Q"):
            self.assertEqual(sum(i["net"]==n for i in r["net_islands"]),1)
        self.assertGreater(r["coordinates"]["YP"][1],r["coordinates"]["JP"][1])
    def test_unknown_no_convention_bad_complementary_body(self):
        s=spec([("switch",tg("T","A","B","EN","ENB"),["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"])
        s["devices"][0]["pins"]["b"]="ENB"
        s["ports"]["power"]=[]
        r,v=plan(s);self.assertNotIn("conventional_audit",r)
        with self.assertRaises(ValueError):plan(s,presentation="conventional")
        readability.Readability().assert_islands(s,r,v)
    def test_production_export_and_source_parameter_table(self):
        s=amp("cs");s["devices"][0]["reference_params"]={"r":"123k"}
        with tempfile.TemporaryDirectory() as td:
            files=export(s,td);r=json.loads(Path(files["plan"]).read_text())
            self.assertIn("conventional_audit",r);self.assertTrue(r["optimization"]["candidate_selected"])
            self.assertIn("123k",Path(files["review"]).read_text())
            self.assertEqual(r["verification"]["drc"],"NOT_RUN")
