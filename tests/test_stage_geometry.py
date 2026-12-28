import json
import unittest
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET
from collections import defaultdict
from cmoslab.stage_render import plan, export
from cmoslab.schematic import label_extent
from stage_fixtures import amp,div,chain
NS="{http://www.w3.org/2000/svg}"
FIXTURES=Path(__file__).resolve().parents[1]/"viewer"/"fixtures"

def independent_audit(test, spec, result, svg):
    root=ET.fromstring(svg)
    expected={(d["name"],role):net for d in spec["devices"] for role,net in d["pins"].items()}
    terms=[x for x in root.iter(NS+"g") if x.get("data-pin") is not None]
    test.assertEqual(len(terms),len(expected))
    test.assertEqual({(x.get("data-device"),x.get("data-pin")):x.get("data-net") for x in terms},expected)
    boundary=[x for x in root.iter(NS+"g") if x.get("data-boundary") is not None]
    test.assertEqual({(x.get("data-boundary"),x.get("data-net")) for x in boundary},
                     {(r,n) for r,ns in spec["ports"].items() for n in ns})
    test.assertTrue(all(x.find(NS+"text") is not None for x in boundary))
    owner={}
    for p in terms+boundary:
        xy=(int(p.get("data-x")),int(p.get("data-y")))
        test.assertNotIn(xy,owner)
        owner[xy]=p.get("data-net")
    # Independent SVG geometry audit: actual unit length and intersections.
    for x in root.iter(NS+"line"):
        if x.get("class")!="wire": continue
        a=(int(x.get("x1")),int(x.get("y1")));b=(int(x.get("x2")),int(x.get("y2")))
        test.assertEqual(abs(a[0]-b[0])+abs(a[1]-b[1]),10)
        for xy in (a,b):
            test.assertIn(owner.get(xy,x.get("data-net")),[x.get("data-net")])
            owner[xy]=x.get("data-net")
    test.assertEqual(sum(1 for e in root.iter(NS+"line") if e.get("class")=="wire"),len(result["net_segments"]))
    # Visible labels: independently check conservative text bounding boxes.
    labels=[]
    for t in root.iter(NS+"text"):
        s=t.text or ""
        x,y=float(t.get("x")),float(t.get("y"))
        w=label_extent(s)
        anchor=t.get("text-anchor")
        l=x-(w if anchor=="end" else w/2 if anchor=="middle" else 0)
        labels.append((s,l,y-13,l+w,y+3))
    for i,a in enumerate(labels):
        for b in labels[i+1:]:
            test.assertFalse(a[1]<b[3] and b[1]<a[3] and a[2]<b[4] and b[2]<a[4],
                             f"Label overlap {a[0]} / {b[0]}")
    test.assertEqual(result["verification"]["physical_layout"],"NOT_GENERATED")
    test.assertEqual(result["verification"]["drc"],"NOT_RUN")
    test.assertLessEqual(result["metrics"]["final_alignment_cost"], result["metrics"]["initial_alignment_cost"])

class StageGeometry(unittest.TestCase):
    def test_course(self):
        for f in sorted(FIXTURES.glob("*.json")):
            with self.subTest(f=f.name):
                s=json.loads(f.read_text());r,v=plan(s); independent_audit(self,s,r,v)
    def test_reference_topologies(self):
        for s in [amp("cs"),amp("cg"),amp("sf"),amp("cascode"),div()]:
            with self.subTest(devices=len(s["devices"])):
                r,v=plan(s)
                independent_audit(self,s,r,v)
                self.assertGreater(r["metrics"]["wired_source_terminals"],0)
    def test_feedback_columns_and_scalability(self):
        for n,feedback in [(2,True),(8,True),(24,False),(64,False)]:
            with self.subTest(n=n,feedback=feedback):
                s=chain(n,feedback);r,v=plan(s);independent_audit(self,s,r,v)
                self.assertEqual(len(r["stage_order"]),n)
                stage_ranges=[(min(r["coordinates"][d][0] for d in b["devices"]), max(r["coordinates"][d][0] for d in b["devices"])) for sid in r["stage_order"] for b in s["stages"] if b["id"]==sid]
                self.assertTrue(all(a[1]<b[0] for a,b in zip(stage_ranges,stage_ranges[1:])))
                self.assertEqual(bool(r["feedback_groups"]),feedback)
    def test_parameters_do_not_move_geometry(self):
        s=div(); r,v=plan(s)
        for d in s["devices"]:d["w"]="900u";d["l"]="180n";d["value"]="1.1p"
        rr,vv=plan(s)
        self.assertEqual(r["coordinates"],rr["coordinates"])
        self.assertEqual(r["net_segments"],rr["net_segments"])
        self.assertEqual(v,vv)
    def test_false_rail_alias(self):
        s=chain(2);s["devices"][0]["pins"]["b"]="VSSA";s["ports"]["ground"].append("VSSA")
        r,v=plan(s);independent_audit(self,s,r,v)
        self.assertIn("VSSA",{p["net"] for p in r["source_terminals"]})
    def test_mismatched_stage_interface_fails_closed(self):
        s=chain(2);s["stages"][1]["inputs"]=[]
        with self.assertRaisesRegex(ValueError,"undeclared cross-stage"):plan(s)
    def test_export_quality_gate(self):
        s=amp("cascode")
        with tempfile.TemporaryDirectory() as d:
            paths=export(s,d);r=json.loads(Path(paths["plan"]).read_text())
            self.assertIsInstance(r["optimization"]["candidate_selected"],bool)
            k=lambda m:(m["logical_islands"],-m["wired_source_terminals"],m["wire_length_px"],m["final_alignment_cost"])
            self.assertLessEqual(k(r["metrics"]),k(r["baseline_metrics"]))
            self.assertTrue(Path(paths["review"]).is_file())
    def test_deterministic(self):
        s=div();self.assertEqual(plan(s),plan(s))
