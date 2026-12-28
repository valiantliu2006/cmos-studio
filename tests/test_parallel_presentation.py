"""Complementary parallel switch pairs are not series paths."""
import unittest
from copy import deepcopy
from cmoslab.schematic import Device,placement
from cmoslab.stage_render import _intrastage_slots,plan
from stage_fixtures import spec,tg,inv
import test_stage_readability as readability

class ParallelPresentation(unittest.TestCase):
    def test_shared_different_sources_preserve_pairs(self):
        def mos(n,k,d,g,s,b):
            return Device(n,k,"",{"d":d,"g":g,"s":s,"b":b},{})
        # Deliberately reverse lexical order of NMOS partner names.
        ds=[mos("PA","pmos","X","C1B","A","VDD"),
            mos("PB","pmos","X","C2B","B","VDD"),
            mos("NA","nmos","X","C2","B","VSS"),
            mos("NB","nmos","X","C1","A","VSS")]
        slots=_intrastage_slots(ds,{"power":["VDD"],"ground":["VSS"],"inputs":["A","B","C1","C1B","C2","C2B"],"outputs":["X"]},2)
        d={m.name:(c,r) for m,c,r in slots}
        self.assertEqual(d["PA"][0],d["NB"][0]);self.assertEqual(d["PB"][0],d["NA"][0])
        self.assertLess(d["PA"][1],d["NB"][1]);self.assertLess(d["PB"][1],d["NA"][1])
    def test_reverse_channel_role_not_rewritten(self):
        group=tg("T","A","B","EN","ENB")
        n=next(d for d in group if d["kind"]=="nmos")
        n["pins"]["d"],n["pins"]["s"]=n["pins"]["s"],n["pins"]["d"]
        s=spec([("switch",group,["A","EN","ENB"],["B"])],["A","EN","ENB"],["B"])
        original=deepcopy(s)
        p,v=plan(s);readability.Readability().assert_islands(s,p,v)
        self.assertEqual(original,s)
        a,b=p["coordinates"]["TP"],p["coordinates"]["TN"]
        self.assertLess(a[1],b[1])
    def test_typical_tg_and_inverter(self):
        s=spec([("switch",tg("T","A","X","EN","ENB"),["A","EN","ENB"],["X"]),("inverter",inv("I","X","Y"),["X"],["Y"])],["A","EN","ENB"],["Y"])
        p,v=plan(s);readability.Readability().assert_islands(s,p,v)
        self.assertLess(p["coordinates"]["TP"][1],p["coordinates"]["TN"][1])
        self.assertLess(p["coordinates"]["IP"][1],p["coordinates"]["IN"][1])
