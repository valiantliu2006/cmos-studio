from collections import defaultdict
from copy import deepcopy
from xml.etree import ElementTree as ET
import unittest
from stage_fixtures import amp,chain,div,inv,spec
from test_stage_geometry import independent_audit,NS
from cmoslab.stage_render import plan
from cmoslab.schematic import _components

class Readability(unittest.TestCase):
    def assert_islands(self,s,result,svg):
        independent_audit(self,s,result,svg)
        root=ET.fromstring(svg); groups=defaultdict(set);edges=defaultdict(set)
        labels=defaultdict(set)
        for e in root.iter(NS+"g"):
            if "data-pin" not in e.attrib and "data-boundary" not in e.attrib:continue
            n=e.get("data-net");p=(int(e.get("data-x"))//10,int(e.get("data-y"))//10)
            groups[n].add(p)
            text=e.find(NS+"text")
            if text is not None:
                self.assertEqual(text.text,n)
                labels[n].add(p)
        for e in root.iter(NS+"line"):
            if e.get("class")=="wire":
                a,b=tuple((int(e.get(f"x{i}"))//10,int(e.get(f"y{i}"))//10) for i in (1,2))
                edges[e.get("data-net")].add(tuple(sorted((a,b))))
        actual=[]
        for n,points in sorted(groups.items()):
            for c in _components(points,edges[n]):
                self.assertTrue(c & points)
                self.assertTrue(c & labels[n],"Unlabeled electrical island")
                actual.append((n,tuple(sorted(c & points))))
        self.assertEqual(sorted(actual),sorted((i["net"],tuple(map(tuple,i["terminals"]))) for i in result["net_islands"]))

    def test_short_vs_long_feedback(self):
        for count in (2,8):
            s=chain(count,True);r,v=plan(s)
            self.assert_islands(s,r,v)
            islands=[i for i in r["net_islands"] if i["net"]==f"N{count}"]
            self.assertEqual(len(islands),1 if count==2 else 2)
    def test_true_rail_and_exact_labels(self):
        s=chain(3);s["devices"][0]["pins"]["b"]="AGND";s["ports"]["ground"].append("AGND")
        s["devices"][1]["pins"]["b"]="0";s["ports"]["ground"].append("0")
        r,v=plan(s);self.assert_islands(s,r,v)
        self.assertLess(r["metrics"]["logical_islands"],plan(s,False)[0]["metrics"]["logical_islands"])
    def test_long_names_and_shuffled_inputs(self):
        s=chain(5,True)
        names={n:"前缀_长层级_0123456789abcdef_"+n for d in s["devices"] for n in d["pins"].values()}
        for d in s["devices"]:d["pins"]={k:names[n] for k,n in d["pins"].items()}
        for b in s["stages"]:
            for f in ("inputs","outputs"):b[f]=[names[n] for n in b[f]]
        for f in s["ports"]:s["ports"][f]=[names[n] for n in s["ports"][f]]
        r,v=plan(s);self.assert_islands(s,r,v)
        shuffled=deepcopy(s);shuffled["devices"].reverse()
        for b in shuffled["stages"]:b["devices"].reverse()
        rr,vv=plan(shuffled);self.assert_islands(shuffled,rr,vv)
        self.assertEqual(r["coordinates"],rr["coordinates"])
        self.assertEqual(r["net_segments"],rr["net_segments"])
        self.assertEqual(v,vv)
    def test_many_branches(self):
        groups=[(f"b{i}",inv(f"I{i}","IN",f"N{i}"),["IN"],[f"N{i}"]) for i in range(16)]
        s=spec(groups,["IN"],[f"N{i}" for i in range(16)])
        r,v=plan(s);self.assert_islands(s,r,v)
        self.assertGreater(sum(e["net"]=="IN" for e in r["net_segments"]),0)
    def test_capacitor_input_left_and_native_map(self):
        s=amp("cascode"); r,v=plan(s);self.assert_islands(s,r,v)
        self.assertLess(r["coordinates"]["CI"][0],r["coordinates"]["M1"][0])
        terminals={(p["device"],p["role"]):p for p in r["source_terminals"]}
        self.assertLess(terminals["CI","a"]["point"][0],terminals["CI","b"]["point"][0])
    def test_large_chain(self):
        s=chain(128)
        r,v=plan(s);self.assert_islands(s,r,v)
        self.assertGreaterEqual(r["metrics"]["wired_source_terminals"],1000)
        self.assertLess(r["metrics"]["logical_islands"],450)
    def test_divider_more_real_wires(self):
        s=div();r,v=plan(s);self.assert_islands(s,r,v)
        self.assertGreaterEqual(r["metrics"]["wired_source_terminals"],65)
        self.assertLessEqual(r["metrics"]["logical_islands"],58)

    def test_invalid_exact_names(self):
        s=chain(2)
        s["devices"][0]["name"]=" "+s["devices"][0]["name"]
        with self.assertRaisesRegex(ValueError,"exact instance"):plan(s)
        s=chain(2);s["devices"][0]["pins"]["g"]="x\x01"
        with self.assertRaisesRegex(ValueError,"exact instance"):plan(s)

    def test_shunt_load_stays_vertical(self):
        s=div();r,v=plan(s);self.assert_islands(s,r,v)
        p={x["role"]:x["point"] for x in r["source_terminals"] if x["device"]=="CL"}
        self.assertEqual(p["a"][0],p["b"][0])
        self.assertLess(p["a"][1],p["b"][1])
