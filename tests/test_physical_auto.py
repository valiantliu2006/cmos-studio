"""Automatic explicit-master placement, real supply trunks and independent audit."""
import copy,json,unittest
from pathlib import Path
from cmoslab.physical_place import plan,audit_auto
from cmoslab.physical_plan import svg
from physical_fixtures import synthetic
from stage_fixtures import amp,div,chain,tg,spec
from xml.etree import ElementTree

def inputs(s):
    t,p,_,_=synthetic(s)
    choices={n:{"master":v["master"],"orientations":t["masters"][v["master"]]["orientations"]} for n,v in p.items()}
    return t,choices,{k:"M1" for k,v in s["ports"].items() if v}

class AutoPlacement(unittest.TestCase):
    def verify(self,s,budget=5):
        a=inputs(s);r=plan(s,*a,candidate_budget=budget);p=r["physical"]
        self.assertEqual(audit_auto(s,*a,json.loads(json.dumps(r))),p["verification"])
        self.assertEqual(p["verification"]["rail_trunk_count"],len(s["ports"]["power"])+len(s["ports"]["ground"]))
        self.assertEqual(p["verification"]["isolated_nets"],0)
        self.assertFalse(r["native_write"])
        self.assertEqual(p["verification"]["drc"],"NOT_RUN")
        candidates=[c["cost"] for c in r["placement_optimization"]["candidates"] if c["valid"]]
        self.assertEqual(r["placement_optimization"]["cost"],min(candidates))
        self.assertLessEqual(len(r["placement_optimization"]["candidates"]),budget)
        ElementTree.fromstring(svg(s,a[0],r["placement"],r["ports"],r["bounds"],p,r["rail_trunks"]))
        return a,r
    def test_course(self):
        cases=[chain(1),spec([("tg",tg("T","A","B","EN","ENB"),["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"]),
               *(amp(k) for k in ("cs","cg","sf","cascode")),
               json.loads((Path(__file__).resolve().parents[1]/"viewer/fixtures/exp2_two_stage_opamp.json").read_text()),div()]
        for s in cases:
            with self.subTest(devices=len(s["devices"])):
                self.verify(s)
    def test_large_feedback(self):
        for s in [chain(24),chain(8,True)]:
            self.verify(s,2)
    def test_distinct_rails_and_identity(self):
        s=chain(2);s["devices"][0]["pins"]["b"]="AVDD";s["ports"]["power"].append("AVDD")
        s["devices"][1]["pins"]["b"]="AGND";s["ports"]["ground"].append("AGND")
        a,r=self.verify(s,2)
        self.assertEqual({x["net"] for x in r["rail_trunks"]},{"VDD","VSS","AVDD","AGND"})
        self.assertEqual(len({x["a"][1] for x in r["rail_trunks"]}),4)
        bad=copy.deepcopy(r);w=bad["rail_trunks"][0]
        bad["physical"]["wires"]=[x for x in bad["physical"]["wires"] if not (x["net"]==w["net"] and x["layer"]==w["layer"] and x["a"][1]==x["b"][1]==w["a"][1])]
        with self.assertRaisesRegex(ValueError,"trunk"):audit_auto(s,*a,bad)
        bad=copy.deepcopy(r);bad["placement"]["I0P"]["master"]="nmos_4"
        with self.assertRaisesRegex(ValueError,"changed chosen master"):audit_auto(s,*a,bad)
    def test_fail_closed_and_legal_choices(self):
        s=chain(1);t,c,l=inputs(s)
        bad=copy.deepcopy(c);bad["I0P"]["orientations"]=["R90"]
        with self.assertRaisesRegex(ValueError,"orientation"):plan(s,t,bad,l)
        bad=copy.deepcopy(c);bad.pop("I0P")
        with self.assertRaisesRegex(ValueError,"every original device"):plan(s,t,bad,l)
        with self.assertRaisesRegex(ValueError,"port_layers"):plan(s,t,c,{})
        c["I0P"]["orientations"]=["MY"];r=plan(s,t,c,l,2)
        self.assertEqual(r["placement"]["I0P"]["orientation"],"MY")
        s["devices"][0]["w"]="2u"
        with self.assertRaisesRegex(ValueError,"matching w"):plan(s,t,c,l)
    def test_shuffle_and_renaming(self):
        s=div();a,r=self.verify(s,2)
        q=copy.deepcopy(s);q["devices"].reverse()
        for b in q["stages"]:b["devices"].reverse()
        a2,r2=self.verify(q,2)
        self.assertEqual(r2["placement"],r["placement"])
        self.assertEqual(r2["physical"]["verification"],r["physical"]["verification"])
        q=chain(2);names={d["name"]:"Z"+str(i) for i,d in enumerate(q["devices"])}
        for d in q["devices"]:d["name"]=names[d["name"]]
        for b in q["stages"]:b["devices"]=[names[n] for n in b["devices"]]
        self.verify(q,2)
