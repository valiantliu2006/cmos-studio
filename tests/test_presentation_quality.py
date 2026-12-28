"""Independent presentation regressions, no native Virtuoso/PDK claims."""
import unittest
from copy import deepcopy
from xml.etree import ElementTree as ET
from collections import defaultdict
from cmoslab.stage_render import plan
from cmoslab.presentation_slots import port_sides
from stage_fixtures import amp,inv,tg,spec,chain
import test_stage_readability as readability
from test_stage_geometry import NS

def wire_boundaries(result):
    connected={(i["net"],tuple(p)) for i in result["net_islands"] if len(i["terminals"])>1 for p in i["terminals"]}
    return {p["net"] for p in result["boundary_ports"] if (p["net"],tuple(p["point"])) in connected}

class PresentationQuality(unittest.TestCase):
    def audit(self,s):
        old=deepcopy(s)
        r,v=plan(s);readability.Readability().assert_islands(s,r,v)
        self.assertEqual(s,old)
        self.assertEqual(len(wire_boundaries(r)),r["metrics"]["wired_boundary_ports"])
        root=ET.fromstring(v)
        self.assertEqual(int(root.get("width"))*int(root.get("height")),r["metrics"]["canvas_area_px2"])
        return r,v
    def test_all_basic_amplifiers_preserve_map_and_power(self):
        for k in ("cs","cg","sf","cascode"):
            with self.subTest(k=k):
                s=amp(k);before,_=plan(s,presentation=False)
                r,_=self.audit(s)
                self.assertLess(r["metrics"]["canvas_area_px2"],before["metrics"]["canvas_area_px2"])
                self.assertEqual(r["metrics"]["wired_rail_ports"],2)
                self.assertTrue({"VDD","VSS"}<=wire_boundaries(r))
    def test_tg_all_ports_actual_wire_not_just_labels(self):
        s=spec([("switch",tg("T","A","B","EN","ENB"),["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"])
        r,_=self.audit(s)
        self.assertEqual(r["metrics"]["wired_boundary_ports"],6)
        self.assertEqual(r["metrics"]["wired_source_terminals"],8)
        self.assertTrue(r["rail_first"] or "conventional_audit" in r)
    def test_inverter_power_and_signal(self):
        s=spec([("inverter",inv("I","A","Y"),["A"],["Y"])],["A"],["Y"])
        r,_=self.audit(s)
        self.assertEqual(wire_boundaries(r),{"A","Y","VDD","VSS"})
    def test_exact_known_interface_and_unknown_fallback(self):
        q={"VINP":"a","VINN":"b","VOUT":"c","VB":"d","VDD":"e","VSS":"f"}
        self.assertEqual(port_sides(q),{"VINP":"left","VINN":"left","VOUT":"right","VB":"right","VDD":"top","VSS":"bottom"})
        self.assertEqual(port_sides({**q,"X":"z"}),{})
        self.assertEqual(port_sides({"A":"x","a":"y","Y":"z","VDD":"v","VSS":"g"}),{})
    def test_long_name_and_many_stage_fallback(self):
        s=chain(33);r,_=self.audit(s);self.assertFalse(r["presentation_candidate"])
    def test_no_rail_alias(self):
        s=spec([("inv",inv("I","A","Y"),["A"],["Y"])],["A"],["Y"])
        s["devices"][0]["pins"]["b"]="AVDD";s["ports"]["power"].append("AVDD")
        r,_=self.audit(s)
        self.assertNotEqual({p["net"] for p in r["boundary_ports"] if p["role"]=="power"},{"VDD"})
