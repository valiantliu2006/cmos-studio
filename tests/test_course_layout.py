"""Offline fixture smoke tests for the three course experiments.

The fixtures are representative / report-transcribed, NOT native Cadence exports.
"""
import json
import unittest
from pathlib import Path
from cmoslab.layout_planner import validate
from cmoslab.stage_planner import stage_plan
from cmoslab.elastic_layout import elastic_plan

FIXTURES=Path(__file__).resolve().parents[1]/"viewer"/"fixtures"

class CourseLayoutTests(unittest.TestCase):
    def test_all_course_fixtures(self):
        for name in ("exp1_common_source.json","exp2_two_stage_opamp.json",
                     "exp3_divider_blocks.json"):
            with self.subTest(name=name):
                spec=json.loads((FIXTURES/name).read_text(encoding="utf-8"))
                devices, ports=validate(spec)
                self.assertTrue(devices)
                p=stage_plan(spec)
                self.assertEqual(set(p["stage_columns"]),
                                 {s["id"] for s in spec["stages"]})
                e=elastic_plan(spec)
                self.assertEqual(len(e["stage_centers"]),len(spec["stages"]))
                self.assertEqual(e["verification"]["drc"],"NOT_RUN")
                self.assertEqual(e,elastic_plan(spec))
    def test_rail_aliases(self):
        spec=json.loads((FIXTURES/"exp2_two_stage_opamp.json").read_text())
        p=stage_plan(spec)
        self.assertNotIn("VSS",p["net_lanes"])
        self.assertNotIn("0",p["net_lanes"])

if __name__=="__main__":
    unittest.main()
