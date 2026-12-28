"""R15: exact core, independent fixture topology and measured dataset guards."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from cmoslab import design as D, course as C, api, opamp_measure as M


class OpampBench(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        for k in ("project_dir","out_dir"):
            q=patch.object(api,k,return_value=str(self.root));q.start();self.addCleanup(q.stop)

    def test_complete_independent_course_decks(self):
        run=C.course("exp2",search="off")
        manifest=json.loads(Path(run["manifest"]).read_text())
        self.assertFalse(manifest["course_complete"])
        case=manifest["cases"][0]
        self.assertEqual(case["status"],"MODEL_TARGETS_MET")
        bench=case["opamp_benches"];self.assertEqual(bench["status"],"TEMPLATES_PREPARED_NOT_SIMULATED")
        root=Path(run["directory"])
        core=(root/case["files"]["core.sp"]).read_bytes()
        actual=root/case["files"]["opamp_bench_core.sp"]
        self.assertEqual(actual.read_bytes(),core);self.assertEqual(bench["core_sha256"],hashlib.sha256(core).hexdigest())
        for name,sha in bench["files"].items():
            self.assertEqual(hashlib.sha256((actual.parent/name).read_bytes()).hexdigest(),sha)
        self.assertFalse((actual.parent/"models.inc").exists())
        self.assertFalse((actual.parent/"open_bias.inc").exists())
        text=(actual.parent/"open_ac.sp").read_text()
        self.assertIn("XDUT vinp vinn vb out vdd 0 cs_miller",text)
        self.assertIn("AC 0.5 0",text);self.assertIn("AC 0.5 180",text)
        self.assertIn("DC {VMINUS_DC}",text)
        self.assertIn("XDUT vinp out vb out vdd 0 cs_miller",(actual.parent/"bias_follower.sp").read_text())
        self.assertIn(".dc VCM 0.7 1.5 0.01",(actual.parent/"icmr_follower.sp").read_text())
        for x in ("ideal_closed_ac.sp","miller_closed_ac.sp"):
            txt=(actual.parent/x).read_text()
            self.assertIn("RN stim_n vinn 100",txt);self.assertIn("RF out vinn 100k",txt)
        self.assertIn("LINEAR_SINGLE_POLE",bench["ideal_reference"]["scope"])
        self.assertIn("VN stim_n 0 DC {VMINUS_DC}",(actual.parent/"miller_closed_ac.sp").read_text())
        self.assertNotIn("VMINUS_DC",(actual.parent/"miller_closed_untrimmed.sp").read_text())
        for name,template in (("open","conventional_opamp_open_test"),("closed","conventional_opamp_feedback")):
            view=case["fixture_views"][name]
            self.assertEqual(view["top_template"],template)
            self.assertEqual(view["core_sha256"],bench["core_sha256"])
            self.assertEqual(view["native_virtuoso"],"NOT_RUN")
            source=root/case["files"][f"opamp_fixture_{name}/original.sp"]
            self.assertTrue(source.read_bytes().startswith(core))
            if os.environ.get("CMOSLAB_TEST_XSCHEM"):
                self.assertEqual(view["native_xschem_hierarchy"],"EXACT_REAL_XSCHEM_HIERARCHY")
                self.assertEqual(view["expanded_readback"],"EXACT")


    def save(self,header,rows):
        p=self.root/"values.csv";np.savetxt(p,rows,delimiter=",",header=header,comments="")
        return p.name

    def acdata(self,tf,f):
        p=np.ones(len(f))*.5;n=-p
        return np.column_stack([f,p,np.zeros(len(f)),n,np.zeros(len(f)),tf.real,tf.imag])

    def test_ac_complex_normalization_and_crossings(self):
        f=np.logspace(1,10,901);tf=1000/(1+1j*f/1e6)
        p=self.save(M.AC_HEADER,self.acdata(tf,f))
        out=M.measure(p,"open_ac")
        self.assertAlmostEqual(out["low_frequency_gain_db"],60,places=3)
        self.assertAlmostEqual(out["bandwidth_3db_hz"]/1e6,1,places=4)
        self.assertAlmostEqual(out["unity_cross_hz"]/1e9,1,places=4)
        self.assertAlmostEqual(out["phase_margin_unity_feedback_estimate_deg"],90.0573,places=3)
        self.assertFalse(out["native_source_verified"]);self.assertEqual(out["signoff"],"NOT_RUN")
        self.assertIsNone(M.measure(p,"closed_ac")["phase_margin_unity_feedback_estimate_deg"])
        # Repeated unity crossing cannot produce a single trustworthy estimate.
        tf[840:850]*=50
        p=self.save(M.AC_HEADER,self.acdata(tf,f))
        self.assertIsNone(M.measure(p,"open_ac")["unity_cross_hz"])
        inv=self.acdata(-1000/(1+1j*f/1e6),f)
        p=self.save(M.AC_HEADER,inv)
        self.assertIsNone(M.measure(p,"open_ac")["phase_margin_unity_feedback_estimate_deg"])
        inv[:,3]=inv[:,1]
        p=self.save(M.AC_HEADER,inv)
        with self.assertRaises(ValueError):M.measure(p)
        with self.assertRaises(ValueError):M.measure("../other.csv")

    def test_transient_distortion(self):
        t=np.linspace(0,10e-6,2001);w=2*np.pi*1e6*t
        p=.9+1e-4*np.sin(w);n=.9-1e-4*np.sin(w)
        out=.9+.1*np.sin(w-.5)+.002*np.sin(2*w)
        path=self.save(M.TRAN_HEADER,np.column_stack([t,p,n,out]))
        r=M.measure(path,"transient",start_s=1e-6)
        self.assertAlmostEqual(r["fundamental_gain_db"],20*math.log10(500),places=2)
        self.assertAlmostEqual(r["fundamental_phase_deg"],-28.65,places=1)
        self.assertAlmostEqual(r["output_harmonic_2_to_5_thd_pct"],2,places=2)
        # Do not silently undersample/alias thousands of fitted cycles.
        with self.assertRaises(ValueError):
            M._tran(np.column_stack([t,p,n,out]),1e9,0)

    def test_icmr_contiguous_and_all_eight(self):
        x=np.linspace(.7,1.5,81);flags=np.ones((81,8))
        a=np.column_stack([x,x,flags])
        p=self.save(M.CM_HEADER,a);out=M.measure(p,"icmr")
        self.assertTrue(out["covers_0p7_to_1p5_sampled"])
        a[18,3]=0
        r=M.measure(self.save(M.CM_HEADER,a),"icmr")
        self.assertFalse(r["covers_0p7_to_1p5_sampled"])
        self.assertIn("M2",r["lower_limiter"])
        a[20,3]=0
        r=M.measure(self.save(M.CM_HEADER,a),"icmr")
        self.assertIsNone(r["verified_sampled_interval_v"])
        with self.assertRaises(ValueError):M.measure(self.save(M.CM_HEADER,a[::2]),"icmr")
