import unittest
from cmoslab.elastic_layout import NetSegment, elastic_plan
def chain(n):
    ds, blocks = [], []
    for i in range(n):
        a, b = "n"+str(i), "n"+str(i+1)
        ds += [{"name":f"M{i}P","kind":"pmos","pins":{"d":b,"g":a,"s":"vdd","b":"vdd"}},
               {"name":f"M{i}N","kind":"nmos","pins":{"d":b,"g":a,"s":"0","b":"0"}}]
        blocks.append({"id":f"s{i}","devices":[f"M{i}P",f"M{i}N"],
                       "inputs":[a],"outputs":[b]})
    return {"devices":ds,"stages":blocks,"ports":{"inputs":["n0"],"outputs":[f"n{n}"]}}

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
