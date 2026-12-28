import unittest
from cmoslab.layout_planner import plan, svg, validate

class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.spec = {"devices": [
            {"name":"MP1","kind":"pmos","pins":{"d":"out","g":"in","s":"vdd","b":"vdd"}},
            {"name":"MN1","kind":"nmos","pins":{"d":"out","g":"in","s":"0","b":"0"}}],
            "ports":{"inputs":["in"],"outputs":["out"],"power":["vdd"],"ground":["0"]}}
    def test_rails_and_connectivity(self):
        r=plan(self.spec)
        self.assertLess(r["positions"]["MP1"][1],r["positions"]["MN1"][1])
        self.assertEqual(len(r["nets"]["out"]),2)
        self.assertEqual(r["verification"]["lvs"],"NOT_RUN")
        self.assertEqual({p["side"] for p in r["ports"]},{"inputs","outputs","power","ground"})
        self.assertIn("<svg",svg(r))
    def test_deterministic(self):
        self.assertEqual(svg(plan(self.spec)),svg(plan(self.spec)))
    def test_reject_incomplete_mos(self):
        del self.spec["devices"][0]["pins"]["b"]
        with self.assertRaises(ValueError): validate(self.spec)
    def test_reject_duplicate(self):
        self.spec["devices"][1]["name"]="MP1"
        with self.assertRaises(ValueError): validate(self.spec)

if __name__ == "__main__":
    unittest.main()
