import copy
import json
import unittest
from pathlib import Path
from cmoslab.physical_plan import plan,audit,svg
from physical_fixtures import synthetic
from stage_fixtures import amp,div,chain,tg,spec
from xml.etree import ElementTree as ET

class PhysicalLayout(unittest.TestCase):
    def verify(self,s):
        a=synthetic(s);p=plan(s,*a)
        self.assertEqual(audit(s,*a,p),p["verification"])
        self.assertEqual(audit(s,*a,json.loads(json.dumps(p))),p["verification"])
        self.assertFalse(p["native_write"])
        self.assertEqual(p["verification"]["drc"],"NOT_RUN")
        self.assertEqual(p["verification"]["lvs"],"NOT_RUN")
        self.assertEqual(p["verification"]["pex"],"NOT_RUN")
        valid=[c["cost"] for c in p["optimization"]["candidates"] if c["valid"]]
        self.assertEqual(p["optimization"]["cost"],min(valid))
        self.assertEqual(p["verification"]["source_terminals"],sum(len(x["pins"]) for x in s["devices"])+sum(map(len,s["ports"].values())))
        ET.fromstring(svg(s,*a,p))
        return a,p
    def test_references(self):
        examples=[chain(1),spec([("tg",tg("T","A","B","EN","ENB"),["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"]),
                  *(amp(k) for k in ("cs","cg","sf","cascode")),
                  json.loads((Path(__file__).resolve().parents[1]/"viewer/fixtures/exp2_two_stage_opamp.json").read_text()),
                  div()]
        for s in examples:
            with self.subTest(devices=len(s["devices"])):
                self.verify(s)
    def test_open_not_fixed_by_labels(self):
        s=chain(1);a,p=self.verify(s)
        p["wires"]=[];p["vias"]=[]
        with self.assertRaisesRegex(ValueError,"open net"):audit(s,*a,p)
    def test_cross_net_short_from_geometry(self):
        s=chain(1);a,p=self.verify(s)
        w=p["wires"][0].copy()
        w["net"]=next(n for n in ("VDD","VSS","N0","N1") if n!=w["net"])
        p["wires"].append(w)
        with self.assertRaisesRegex(ValueError,"short|spacing"):audit(s,*a,p)
    def test_missing_via_breaks_real_connection(self):
        s=div();a,p=self.verify(s)
        self.assertGreater(len(p["vias"]),0)
        p["vias"]=[]
        with self.assertRaisesRegex(ValueError,"open net|orphan"):audit(s,*a,p)
    def test_fail_closed_inputs(self):
        s=chain(1);a=list(synthetic(s))
        for k in ("layers","masters","dbu_per_micron","scope"):
            b=copy.deepcopy(a);b[0].pop(k)
            with self.assertRaises(ValueError):plan(s,*b)
        b=copy.deepcopy(a);b[1]["I0P"]["orientation"]="R90"
        with self.assertRaises(ValueError):plan(s,*b)
        b=copy.deepcopy(a);b[1].pop("I0P")
        with self.assertRaises(ValueError):plan(s,*b)
        b=copy.deepcopy(a);b[0]["vias"][0]["enclosure"].pop("M1")
        with self.assertRaises(ValueError):plan(s,*b)
        b=copy.deepcopy(a);b[0]["masters"]["pmos_4"]["pins"].pop("b")
        with self.assertRaises(ValueError):plan(s,*b)
        b=copy.deepcopy(a);b[2].pop()
        with self.assertRaises(ValueError):plan(s,*b)
        s["devices"][0]["w"]="2u"
        with self.assertRaisesRegex(ValueError,"matching w"):plan(s,*a)
    def test_preview_identity_must_match_source(self):
        s=chain(1);a,p=self.verify(s)
        p["instances"][0]["device"]["pins"]["g"]="WRONG"
        with self.assertRaisesRegex(ValueError,"identity mismatch"):audit(s,*a,p)

    def test_obstructions_and_dangling_ports(self):
        s=chain(1);a=list(synthetic(s))
        bad=copy.deepcopy(a);bad[2][0]["access"]=[0,0]
        with self.assertRaises(ValueError):plan(s,*bad)
        s2=copy.deepcopy(s);s2["ports"]["outputs"].append("FLOATING")
        with self.assertRaisesRegex(ValueError,"source net"):plan(s2,*synthetic(s2))
        bad=copy.deepcopy(a)
        bad[0]["masters"]["pmos_4"]["obstructions"].append({"layer":"M1","rect":[-18,-18,-14,-14]})
        with self.assertRaisesRegex(ValueError,"pin overlaps"):plan(s,*bad)

    def test_rail_distinct(self):
        s=chain(2);s["devices"][0]["pins"]["b"]="AVDD";s["ports"]["power"].append("AVDD")
        a,p=self.verify(s);self.assertIn("AVDD",{x["net"] for x in p["pins"]})
    def test_orientation_and_reproducibility(self):
        s=chain(2);a=list(synthetic(s));a[1]["I0P"]["orientation"]="MY"
        p=plan(s,*a);self.assertEqual(p,plan(s,*a))

if __name__=="__main__":unittest.main()
