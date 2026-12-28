"""R16: exact core, independently explicit test stimuli and measurement guards."""
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import numpy as np
from cmoslab import amplifier_measure as A, api, course as C, divider_measure as D


class CourseBenchTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        for k in ("project_dir","out_dir"):
            p=patch.object(api,k,return_value=str(self.root));p.start();self.addCleanup(p.stop)

    def save(self,name,header,a):
        np.savetxt(self.root/name,a,delimiter=",",header=header,comments="")
        return name

    def test_exp1_exact_core_and_independent_stimuli(self):
        r=C.course("exp1",search="off");root=Path(r["directory"])
        m=json.loads(Path(r["manifest"]).read_text());self.assertFalse(m["course_complete"])
        for j in m["cases"]:
            b=j["course_benches"];self.assertEqual(b["family"],j["family"])
            self.assertEqual(b["status"],"TEMPLATES_PREPARED_NOT_SIMULATED")
            core=(root/j["files"]["core.sp"]).read_bytes()
            folder=(root/j["files"]["course_bench_core.sp"]).parent
            self.assertEqual((folder/"core.sp").read_bytes(),core)
            self.assertEqual(hashlib.sha256(core).hexdigest(),b["core_sha256"])
            self.assertFalse((folder/"models.inc").exists())
            for name,sha in b["files"].items():
                self.assertEqual(hashlib.sha256((folder/name).read_bytes()).hexdigest(),sha)
            self.assertIn(".include models.inc",(folder/"dc_op.sp").read_text())
            self.assertIn("SIN(0.9 100u 1meg)",(folder/"transient.sp").read_text())
            self.assertIn("VINPROBE src vin 0",(folder/"ac_gain.sp").read_text())
            self.assertNotIn("RL out 0", (folder/"ac_gain.sp").read_text()) # RL is in core, not duplicated
            self.assertIn("RL out vss 5000",core.decode())
            if j["family"]=="cs":
                self.assertIn("ITEST 0 inject DC 0 AC 1\nVOUTPROBE inject out 0",(folder/"output_z.sp").read_text())
                self.assertIn("AC 0",(folder/"output_z.sp").read_text())

    def test_exact_rf_fixture_and_separate_powers(self):
        r=C.course("exp3",search="off");root=Path(r["directory"])
        m=json.loads(Path(r["manifest"]).read_text());self.assertFalse(m["course_complete"])
        for j in m["cases"]:
            b=j["course_benches"];folder=(root/j["files"]["course_bench_core.sp"]).parent
            self.assertEqual((folder/"core.sp").read_bytes(),(root/j["files"]["core.sp"]).read_bytes())
            self.assertFalse((folder/"models.inc").exists())
            if j["family"]=="tg":
                self.assertIn("VENB enb 0 PULSE(1.8 0",(folder/"transient.sp").read_text())
            if j["family"]!="div2":continue
            view=j["fixture_views"]["rf_network"]
            self.assertEqual(view["top_template"],"conventional_rf_network_fixture")
            self.assertEqual(view["source_terminals"],14)
            source=(root/j["files"]["rf_fixture/original.sp"]).read_bytes()
            self.assertTrue(source.startswith((folder/"core.sp").read_bytes()))
            if os.environ.get("CMOSLAB_TEST_XSCHEM"):
                self.assertEqual(view["native_xschem_hierarchy"],"EXACT_REAL_XSCHEM_HIERARCHY")
                self.assertEqual(view["expanded_readback"],"EXACT")
            dyn=(folder/"rf_dynamic.sp").read_text()
            self.assertEqual(dyn,(root/j["files"]["rf_bench.sp"]).read_text())
            self.assertIn("VPROBE supply vdd 0",dyn);self.assertIn("VBIAS bias 0 1.8",dyn)
            self.assertIn("RUP bias clk 100",dyn);self.assertIn("RDN clk 0 100",dyn)
            self.assertIn("RPORT src raw 50",dyn)
            self.assertAlmostEqual(b["settings"]["source_open_peak_v"],2*math.sqrt(.1))
            self.assertIn("PWL(",(folder/"static_hold_low.sp").read_text())
            self.assertNotIn("VBIAS",(folder/"static_hold_high.sp").read_text())
            self.assertNotEqual((folder/"static_hold_low.sp").read_text(),(folder/"static_hold_low_odd.sp").read_text())
            self.assertIn("VRF src 0 DC 0",(folder/"rf_idle.sp").read_text())
            self.assertNotIn(".include",(folder/"matching_passive.sp").read_text())

    def test_amplifier_gain_impedance_and_transient(self):
        f=np.logspace(1,10,901);z=1+0j*np.ones_like(f)
        gain=-8/(1+1j*f/1e8)
        name=self.save("a.csv",A.AC_HEADER,np.column_stack([f,z.real,z.imag,gain.real,gain.imag]))
        r=A.measure(name,"ac")
        self.assertAlmostEqual(r["gain_db"],20*math.log10(abs(-8/(1+.01j))),places=5)
        self.assertFalse(r["native_source_verified"])
        with self.assertRaises(ValueError):A.measure(name,"ac",1e11)
        with self.assertRaises(ValueError):A.measure("../escape.csv","ac")
        y=1/1000+1/5000+1j*2*np.pi*f*1e-12
        v=1/y
        name=self.save("z.csv",A.Z_HEADER,np.column_stack([f,v.real,v.imag,z.real,z.imag]))
        r=A.measure(name,"output_z",1e6,parallel_r_ohm=5000,parallel_c_f=1e-12)
        self.assertAlmostEqual(r["deembedded_impedance_ohm"]["real"],1000,places=6)
        self.assertLess(abs(r["deembedded_impedance_ohm"]["imag"]),1e-6)
        with self.assertRaises(ValueError):A.measure(name,"input_z",parallel_r_ohm=5000)
        t=np.linspace(0,10e-6,2001);u=1e-4*np.sin(2*np.pi*1e6*t);y=-8*u
        name=self.save("t.csv",A.TRAN_HEADER,np.column_stack([t,u,y]))
        r=A.measure(name,"transient",start_s=1e-6)
        self.assertAlmostEqual(r["fundamental_gain_db"],20*math.log10(8),places=4)

    def test_operating_point_exact_coverage_and_native_flags(self):
        p=self.root/"op.csv"
        header="device,id_a,vgs_v,vds_v,vdsat_v,on_sat\n"
        p.write_text(header+"M1,0.001,0.6,0.9,0.2,1\nM2,0.001,0.6,0.1,0.2,1\n")
        r=A.measure(p.name,"op",expected_mos=["M1","M2"])
        self.assertFalse(r["all_supplied_flags_on_saturated_consistent"])
        self.assertTrue(r["devices"]["M2"]["flag_consistency_warning"])
        with self.assertRaises(ValueError):A.measure(p.name,"op",expected_mos=["M1"])
        p.write_text(header+"M1,0.001,0.6,0.9,0.2,1\n")
        self.assertTrue(A.measure(p.name,"op",expected_mos=["M1"])["all_supplied_flags_on_saturated_consistent"])

    def test_static_power_separate_from_switching_and_invalid_states(self):
        t=np.arange(40000)*1e-12
        vin=.9+.3*np.sin(2*np.pi*1e9*t)
        y=.9+.9*np.clip(6*np.sin(2*np.pi*.5e9*t+.25),-1,1)
        dyn=np.column_stack([t,vin,y,np.full(len(t),.002)])
        name=self.save("dynamic.csv","time_s,vin_v,vout_v,icore_a",dyn)
        static=np.column_stack([t,np.full(len(t),.9),np.full(len(t),1.8),np.full(len(t),.001)])
        st=self.save("static.csv","time_s,vin_v,vout_v,icore_a",static)
        r=D.compare_power(name,st,4e-9,4e-9)
        self.assertTrue(r["measurement_pair_valid"])
        self.assertAlmostEqual(r["mean_total_switching_core_power_w"],.0036)
        self.assertAlmostEqual(r["mean_static_core_power_w"],.0018)
        self.assertAlmostEqual(r["switching_increment_vs_named_static_w"],.0018)
        self.assertFalse(r["max_frequency_verified"])
        self.assertEqual(r["static"]["observed_output_logic"],1)
        negative=static.copy();negative[:,3]=.003
        q=self.save("negative.csv","time_s,vin_v,vout_v,icore_a",negative)
        n=D.compare_power(name,q,4e-9,4e-9)
        self.assertLess(n["switching_increment_vs_named_static_w"],0)
        self.assertEqual(n["subtraction_interpretation"],"NEGATIVE_INCREMENT_NOT_DYNAMIC_POWER_CERTIFICATION")
        static[:,2]=.9
        st=self.save("bad.csv","time_s,vin_v,vout_v,icore_a",static)
        r=D.compare_power(name,st,4e-9,4e-9)
        self.assertFalse(r["static"]["output_steady_rail_ok"])
        self.assertIsNone(r["switching_increment_vs_named_static_w"])
        self.assertFalse(D.static_measure(st,4e-9,condition="held_low")["clock_condition_ok"])
        with self.assertRaises(ValueError):D.static_measure(st,39.9e-9)
