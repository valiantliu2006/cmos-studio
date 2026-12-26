"""Live workbench: genuine solver and concurrent edits, with no Cadence dependency."""
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from cmoslab import api as A, metrics as MT, tuning as T, optimize as OP

class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        nl, proc, src = A._load(path="examples/two_stage_miller.sp")
        cfg = T.initial_config(nl, proc, goals={"pm_deg":{"op":"range","lo":60,"hi":85}}, locked=["iss"])
        self.w = T.Workbench(nl, proc, src, cfg, {"n_scan":3,"n_seeds":1,"max_iter":2,"time_budget":20})
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"CMOSLAB_OUT": self.temp.name})
        self.env.start()

    def tearDown(self):
        self.w.close()
        if self.w.worker:
            self.w.worker.join(10)
        self.env.stop()
        self.temp.cleanup()

    def wait(self, pred, timeout=30):
        end = time.monotonic()+timeout
        while time.monotonic()<end:
            s=self.w.snapshot()
            if pred(s):
                return s
            time.sleep(.02)
        self.fail(str(self.w.snapshot(False)))

    def test_real_solver_events_and_result(self):
        self.w.start()
        s=self.wait(lambda s: s["status"] in ("finished","error"))
        self.assertEqual(s["status"],"finished",s["error"])
        stages={e["stage"] for e in s["events"]}
        self.assertTrue({"baseline","scan","seed","lm","verify","final"}.issubset(stages),stages)
        self.assertTrue(Path(s["result"]).is_file())
        self.assertTrue(all(e["values"]["iss"]==s["config"]["parameters"]["iss"]["value"]
                            for e in s["events"] if "values" in e))
        self.assertEqual(s["config"]["goals"]["pm_deg"]["lo"],60)
        self.assertIn("pm_deg",s["latest"]["goal_status"])
        self.assertIn("circuit",json.loads(Path(s["result"]).read_text()))

    def test_atomic_edit_and_conflict(self):
        old=self.w.snapshot()
        with self.assertRaises(T.TuneError):
            self.w.edit(1,{"pm_deg":{"op":"range","lo":85,"hi":60}},{"iss":{"locked":False}})
        self.assertEqual(old["config"],self.w.snapshot()["config"])
        s=self.w.edit(1,{"gain_db":{"op":"min","value":63}},{"iss":{"value":"110u","locked":True}})
        self.assertEqual(s["revision"],2)
        self.assertAlmostEqual(s["config"]["parameters"]["iss"]["value"],110e-6)
        with self.assertRaisesRegex(T.TuneError,"版本冲突"):
            self.w.edit(1,{"gain_db":{"op":"min","value":50}})
        self.assertEqual(self.w.snapshot()["config"]["goals"]["gain_db"]["value"],63)

    def test_run_edit_restarts_and_discards_stale_event(self):
        begun=threading.Event()
        calls=[]
        def fake(rev,cfg):
            calls.append(rev)
            if len(calls)==1:
                begun.set()
                end=time.monotonic()+5
                while not self.w._cancel(rev) and time.monotonic()<end:
                    time.sleep(.01)
                self.w.event(rev,"scan",{"note":"stale"})
                raise OP.OptimizationCancelled()
            self.w.event(rev,"final",{"note":"new"})
        with patch.object(self.w,"_run",side_effect=fake):
            self.w.start()
            self.assertTrue(begun.wait(5))
            rev=self.w.snapshot()["revision"]
            self.w.edit(rev,{"gain_db":{"op":"min","value":62}})
            s=self.wait(lambda s:s["status"]=="finished")
            self.assertEqual(calls,[rev,rev+1])
            self.assertEqual([e["note"] for e in s["events"]],["new"])

    def test_http_edit_requires_origin_and_token(self):
        url=self.w.start(False)
        origin=url.split("/s/")[0]
        with urlopen(url) as r:
            self.assertIn("实时调参工作台",r.read().decode())
        with urlopen(url+"state") as r:
            self.assertEqual(json.load(r)["revision"],1)
        data=json.dumps({"revision":1,"goals":{"gain_db":{"op":"min","value":63}}}).encode()
        for req,code in [(origin+"/state",404),(Request(url+"edit",data=data,headers={"Content-Type":"application/json"}),403)]:
            with self.assertRaises(HTTPError) as cm:
                urlopen(req)
            self.assertEqual(cm.exception.code,code)
        headers={"Content-Type":"application/json","Origin":origin}
        with urlopen(Request(url+"edit",data=data,headers=headers)) as r:
            self.assertEqual(json.load(r)["revision"],2)
        with self.assertRaises(HTTPError) as cm:
            urlopen(Request(url+"edit",data=data,headers=headers))
        self.assertEqual(cm.exception.code,409)
        self.assertEqual(self.w.snapshot()["edits"][-1]["actor"],"用户")

    def test_range_residual(self):
        for val,ok in [(59,False),(60,True),(70,True),(80,True),(81,False),(None,False)]:
            self.assertEqual(MT.goal_residual("pm_deg",val,"range",(60,80))[0],ok)

if __name__=="__main__":
    unittest.main()
