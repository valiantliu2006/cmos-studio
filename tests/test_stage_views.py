from stage_fixtures import div, chain
from cmoslab.stage_views import cuts
from cmoslab.stage_render import plan, export
from test_stage_geometry import independent_audit
import unittest
import tempfile
import json
from pathlib import Path

class CutTests(unittest.TestCase):
    def test_divider_partition(self):
        s=div()
        g={'clock':['clock_1','clock_2','clock_3','clock_4'],
           'master':['master_switch','master_i1','master_i2'],
           'slave':['slave_switch','slave_i1','slave_i2'],'load':['output_load']}
        c=cuts(s,g)
        self.assertEqual(c["clock"]["ports"]["inputs"],["CLK_BIAS"])
        self.assertEqual(c["clock"]["ports"]["outputs"],["CK","CKN"])
        self.assertEqual(c["master"]["ports"]["inputs"],["CK","CKN","QBAR"])
        self.assertEqual(c["slave"]["ports"]["inputs"],["CK","CKN","QM"])
        self.assertEqual(sum(len(x["devices"]) for x in c.values()),len(s["devices"]))
        for cut in c.values():
            r,v=plan(cut);independent_audit(self,cut,r,v)
    def test_grouped_export(self):
        s=chain(2);s["display_groups"]={"first":["stage_0"],"second":["stage_1"]}
        with tempfile.TemporaryDirectory() as d:
            files=export(s,d);result=json.loads(Path(files["plan"]).read_text())
            self.assertEqual(len(result["views"]),2)
            self.assertTrue(all((Path(d)/v["svg"]).is_file() for v in result["views"]))
            self.assertIn("sheet_001.svg",Path(files["review"]).read_text())
    def test_wrong_partition_rejected(self):
        with self.assertRaises(ValueError):cuts(div(),{"incomplete":["clock_1"]})
