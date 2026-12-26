"""Netlist-to-SVG regression tests, runnable without Spectre or ZCode."""
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from cmoslab import api, panel
from cmoslab.schematic import Drawing, Pin, schematic, validate, _components

NS = "{http://www.w3.org/2000/svg}"
ROOT = Path(__file__).resolve().parents[1]


def circuit(text=None, path=None):
    nl, proc, _ = api._load(str(path) if path else None, text, None)
    return api._circuit(nl, {}, proc)


def check(test, circ, tall=False, nodes=None):
    svg = schematic(circ, nodes or {}, tall)
    root = ET.fromstring(svg)
    test.assertEqual(root.tag, NS + "svg")
    expected = {(m["name"], role): m[role] for m in circ["moses"] for role in ("d", "g", "s", "b")}
    for e in circ["elems"]:
        roles = ("a", "b", "ctrl+", "ctrl-") if e["kind"] in ("E", "G") else ("a", "b")
        expected.update({(e["name"], r): n for r, n in zip(roles, e["nodes"])})
    expected = {k: "0" if n.lower() in ("0", "gnd") else n.lower() for k, n in expected.items()}
    ports = [g for g in root.iter(NS + "g") if "data-pin" in g.attrib]
    actual = {(p.get("data-device"), p.get("data-pin")): p.get("data-net") for p in ports}
    test.assertEqual(actual, expected)
    test.assertEqual(len(ports), len(expected))
    pins, labels = defaultdict(set), defaultdict(set)
    pos_owner = {}
    for p in ports:
        xy = (int(p.get("data-x")), int(p.get("data-y")))
        test.assertNotIn(xy, pos_owner)
        pos_owner[xy] = p.get("data-net")
        pins[p.get("data-net")].add(xy)
        if p.find(NS + "text") is not None:
            labels[p.get("data-net")].add(xy)
            test.assertIn(p.get("data-net"), p.find(NS + "text").text)
    edges = defaultdict(set)
    for line in root.iter(NS + "line"):
        if line.get("class") != "wire":
            continue
        a = (int(line.get("x1")), int(line.get("y1")))
        b = (int(line.get("x2")), int(line.get("y2")))
        n = line.get("data-net")
        test.assertEqual(abs(a[0]-b[0])+abs(a[1]-b[1]), 10)
        for p in (a, b):
            test.assertIn(pos_owner.get(p, n), [n])
            pos_owner[p] = n
        edge = tuple(sorted((a, b)))
        test.assertNotIn(edge, edges[n])
        edges[n].add(edge)
    for n, points in pins.items():
        for island in _components(points, edges[n]):
            test.assertEqual(len(island & labels[n]), 1, (n, island))
    # Each dot is on a same-net junction, not an unrelated crossing.
    for dot in root.iter(NS + "circle"):
        if dot.get("class") == "dot":
            xy = (int(dot.get("cx")), int(dot.get("cy")))
            n = dot.get("data-net")
            degree = sum(xy in e for e in edges[n]) + int(xy in pins[n])
            test.assertGreaterEqual(degree, 3)
    return root


class SchematicTests(unittest.TestCase):
    def test_two_stage_miller(self):
        circ = circuit(path=ROOT / "examples/two_stage_miller.sp")
        for tall in (False, True):
            figure = check(self, circ, tall)
            self.assertGreater(int(figure.get("data-routed-nets")), 0)
        # DC value changes may update tooltips, never the layout or wiring.
        a = check(self, circ, nodes={"out": 0.01})
        b = check(self, circ, nodes={"out": 1.79})
        self.assertEqual([l.attrib for l in a.iter(NS+"line")], [l.attrib for l in b.iter(NS+"line")])

    def test_common_source_gate_follower_cascode(self):
        for topology in (
            "M1 out in 0 0 NMOS W=10u L=1u\nR1 vdd out 10k",
            "M1 out bias in 0 NMOS W=10u L=1u\nR1 vdd out 10k",
            "M1 vdd in out 0 NMOS W=10u L=1u\nR1 out 0 10k",
            "M1 mid in 0 0 NMOS W=10u L=1u\nM2 out bias mid 0 NMOS W=10u L=1u\nR1 vdd out 10k",
        ):
            circ = circuit(text="* amp\nVDD vdd 0 1.8\nVIN in 0 0.8\nVB bias 0 1.2\n"+topology+"\n.out out\n.end")
            for tall in (False, True):
                check(self, circ, tall)

    def test_feedback_inverter_latch(self):
        circ = circuit(text="""* feedback latch
VDD vdd 0 1.8
M1 q qb vdd vdd PMOS W=20u L=1u
M2 q qb 0 0 NMOS W=10u L=1u
M3 qb q vdd vdd PMOS W=20u L=1u
M4 qb q 0 0 NMOS W=10u L=1u
C1 q 0 1p
C2 qb 0 1p
.out q
.end""")
        check(self, circ)
        check(self, circ, True)

    def test_controlled_sources_and_signed_value(self):
        circ = circuit(text="""* controls
V1 in 0 -1
E1 x 0 in 0 2
G1 out 0 in x 1m
F1 out 0 V1 2
H1 y 0 V1 100
R1 out 0 1k
L1 y out 1u
.out out
.end""")
        check(self, circ)
        legacy = json.loads(json.dumps(circ))
        for e in legacy["elems"]:
            e.pop("nodes")
        self.assertIn("未生成", schematic(legacy))

    def test_invalid_route_detected(self):
        d = Drawing(20, 20)
        d.pins = [Pin("A","a","n",(1,2),"left"), Pin("B","a","n",(3,2),"right"),
                  Pin("C","a","m",(2,1),"top"), Pin("D","a","m",(2,3),"bottom")]
        with self.assertRaisesRegex(ValueError, "intersection"):
            validate(d, {"n": {((1,2),(2,2)),((2,2),(3,2))},
                         "m": {((2,1),(2,2)),((2,2),(2,3))}})

    def test_old_sweep_does_not_borrow_unrelated_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/"analysis.json").write_text(json.dumps({"circuit":{"title":"other"}}))
            (path/"sweep.json").write_text(json.dumps({"meta":{"title":"sweep"}}))
            self.assertIsNone(panel.load("sweep", tmp)["circuit"])

    def test_long_names(self):
        circ = circuit(text="""* hierarchical names
VDD supply_very_long_hierarchical_node 0 1.8
VIN vin_extra_long_hierarchical_input 0 -0.5
R1 supply_very_long_hierarchical_node out 1k
M1 out vin_extra_long_hierarchical_input 0 0 NMOS W=10u L=1u
.out out
.end""")
        check(self, circ)
        check(self, circ, True)


if __name__ == "__main__":
    unittest.main()
