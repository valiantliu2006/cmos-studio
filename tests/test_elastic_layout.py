import unittest
from cmoslab.elastic_layout import NetSegment, elastic_plan
from tests.test_stage_planner import chain

class ElasticTests(unittest.TestCase):
    def test_interval_attachment(self):
        s=NetSegment("a","s0","out",100,20,40)
        self.assertEqual(s.attach(5),(100,20))
        self.assertEqual(s.attach(50),(100,40))
    def test_chain(self):
        r=elastic_plan(chain(12))
        self.assertEqual(len(r["stage_centers"]),12)
        self.assertTrue(all(c["status"]=="UNVERIFIED_GEOMETRY" for c in r["connections"]))
        self.assertEqual(r["verification"]["geometric_crossings"],"NOT_CHECKED")
    def test_repeatable(self):
        self.assertEqual(elastic_plan(chain(8)),elastic_plan(chain(8)))
    def test_invalid_iterations(self):
        with self.assertRaises(ValueError): elastic_plan(chain(2),iterations=0)

if __name__=="__main__": unittest.main()
