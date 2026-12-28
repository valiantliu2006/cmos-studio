import unittest
from cmoslab.stage_planner import stage_plan

def inv(name, inn, out):
    return [
        {"name":name+"P","kind":"pmos","pins":{"d":out,"g":inn,"s":"vdd","b":"vdd"}},
        {"name":name+"N","kind":"nmos","pins":{"d":out,"g":inn,"s":"0","b":"0"}}]

def chain(n):
    ds, blocks = [], []
    for i in range(n):
        ds += inv("M"+str(i), "n"+str(i), "n"+str(i+1))
        blocks.append({"id":"s"+str(i),"devices":["M"+str(i)+"P","M"+str(i)+"N"],
                       "inputs":["n"+str(i)],"outputs":["n"+str(i+1)]})
    return {"devices":ds,"stages":blocks,"ports":{"inputs":["n0"],"outputs":["n"+str(n)]}}

class StageTests(unittest.TestCase):
    def test_long_chain(self):
        r=stage_plan(chain(24))
        self.assertEqual(len(r["columns"]),24)
        self.assertEqual(len(r["net_lanes"]),25)
        self.assertFalse(r["feedback_groups"])
    def test_memory(self):
        spec=chain(12)
        a=stage_plan(spec)
        b=stage_plan(spec,prior=a)
        self.assertEqual(a["net_lanes"],b["net_lanes"])
    def test_feedback(self):
        spec=chain(3)
        spec["devices"].append({"name":"RF","kind":"r","pins":{"a":"n3","b":"n0"}})
        spec["stages"][0]["devices"].append("RF")
        spec["stages"][0]["inputs"].append("n3")
        r=stage_plan(spec)
        self.assertEqual(len(r["columns"]),1)
        self.assertEqual(len(r["feedback_groups"][0]),3)
    def test_fanout(self):
        spec=chain(4)
        spec["devices"].append({"name":"RFF","kind":"r","pins":{"a":"n1","b":"n4"}})
        spec["stages"][3]["devices"].append("RFF")
        spec["stages"][3]["inputs"].append("n1")
        r=stage_plan(spec)
        self.assertIn("n1",r["net_lanes"])
        slots={(p["stage"],p["lane"]) for p in r["reservations"]}
        self.assertEqual(len(slots),len(r["reservations"]))
    def test_unassigned_rejected(self):
        spec=chain(2)
        spec["stages"][0]["devices"].pop()
        with self.assertRaises(ValueError): stage_plan(spec)

if __name__=="__main__":
    unittest.main()
