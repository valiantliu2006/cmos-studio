"""Course entry point, isolation, and synthetic CSV measurement checks."""
import json
import os
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from cmoslab import api, course, divider_measure, __version__


class LabTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for method in ("project_dir","out_dir"):
            p=patch.object(api,method,return_value=str(self.root))
            p.start()
            self.addCleanup(p.stop)

    def test_version_and_profiles(self):
        manifest=Path(__file__).resolve().parents[1]/".zcode-plugin/plugin.json"
        self.assertEqual(__version__,json.loads(manifest.read_text())["version"])
        self.assertIn(__version__,api.status()["text"])
        self.assertEqual(sum(map(len,course.GROUPS.values())),8)
        self.assertEqual(course.example("exp1","sf")["goals"]["ac_gain_db"],-3)
        self.assertIsNone(course.example("exp1","cg")["goals"])
        with self.assertRaises(ValueError):course.course("../../")
        with self.assertRaises(ValueError):course.course(search="unknown")

    def test_one_failed_case_does_not_claim_success(self):
        with patch.object(course,"design",side_effect=ValueError("refused <unknown>")):
            a=course.course("exp1")
            b=course.course("exp1")
        self.assertNotEqual(a["directory"],b["directory"])
        state=json.loads(Path(a["manifest"]).read_text())
        self.assertFalse(state["course_complete"])
        self.assertEqual([j["status"] for j in state["cases"]],["ERROR"]*4)
        self.assertIn("&lt;unknown&gt;",Path(a["review"]).read_text())

    def test_batch_divider(self):
        r=course.course("exp3",search="off")
        manifest=json.loads(Path(r["manifest"]).read_text())
        self.assertEqual(manifest["evidence"]["exp3"]["PEX"],"NOT_RUN")
        self.assertEqual([j["status"] for j in manifest["cases"]],["LOGIC_ONLY"]*3)
        for j in manifest["cases"]:
            self.assertIn("presentation.json",j["files"])
            if os.environ.get("CMOSLAB_TEST_XSCHEM"):
                self.assertEqual(j["verification"]["native_presentation"],"EXACT")
                self.assertIn("presentation.svg",j["files"])
                if shutil.which("inkscape"):
                    self.assertEqual(j["verification"]["native_presentation_visual"],"RENDERED_NAME_BOXES_CLEAR")
            for name in j["files"].values():
                self.assertTrue((Path(r["directory"])/name).is_file())
        self.assertEqual(Path(r["review"]).read_text().count("data:image/svg+xml"),3)
        div=next(x for x in manifest['cases'] if x['family']=='div2')
        self.assertEqual(div['hierarchy']['proof']['comparison'],'EXACT_ORIGINAL_FLAT_GRAPH')
        self.assertEqual(div['hierarchy']['proof']['terminal_count'],96)
        self.assertTrue((Path(r['directory'])/div['files']['hierarchy_equivalence.json']).is_file())


    def save_wave(self,ratio=2,current=True):
        t=np.arange(40000)*1e-12
        v=.9+.3*np.sin(2*np.pi*1e9*t)
        out=.9+.9*np.clip(6*np.sin(2*np.pi*1e9*t/ratio+.25),-1,1)
        fields=[t,v,out]
        header="time_s,vin_v,vout_v"
        if current:
            fields.append(.002+0.0005*np.sin(2*np.pi*1e9*t/ratio))
            header+=",icore_a"
        np.savetxt(self.root/"test.csv",np.stack(fields,axis=1),delimiter=",",header=header,comments="")

    def test_wave_ratio_edges_and_power(self):
        self.save_wave()
        r=divider_measure.measure("test.csv",4e-9)
        self.assertAlmostEqual(r["ratio"],2)
        self.assertTrue(r["divide_by_2_1pct"])
        self.assertTrue(r["edge_resolution_ok"])
        self.assertAlmostEqual(r["mean_core_power_w"],.0036)
        self.assertTrue(8e-11<r["tr_max_s"]<1e-10)
        self.assertTrue(8e-11<r["tf_max_s"]<1e-10)
        self.assertFalse(r["native_source_verified"])
        self.assertEqual(r["signoff"],"NOT_RUN")
        with self.assertRaises(ValueError):divider_measure.measure("test.csv",39e-9)

    def test_wrong_ratio_invalid_and_missing(self):
        self.save_wave(3,False)
        r=divider_measure.measure("test.csv",1e-9)
        self.assertFalse(r["divide_by_2_1pct"])
        self.assertIsNone(r["mean_core_power_w"])
        for path in ("../test.csv","bad.txt"):
            with self.assertRaises(ValueError):divider_measure.measure(path,0)
        for data in ("", "time_s,vin_v,vout_v\n0,0,0\n0,1,1\n1,0,0\n",
                     "time_s,vin_v,vout_v\n0,0,0\n1,1,1\n2,nan,0\n"):
            (self.root/"bad.csv").write_text(data)
            with self.assertRaises(ValueError):divider_measure.measure("bad.csv",0)
