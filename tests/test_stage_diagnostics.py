import unittest
from stage_fixtures import chain
from cmoslab.stage_render import plan
class StageDiagnostics(unittest.TestCase):
    def test_external_gate_no_false_warning(self):
        r,v=plan(chain(2))
        self.assertFalse(any(f["code"]=="INTERNAL_GATE_ONLY_NET" for f in r["topology_diagnostics"]["findings"]))
    def test_bulk_warning_not_silent_repair(self):
        s=chain(2);s["devices"][0]["pins"]["b"]="VSS"
        r,v=plan(s)
        self.assertTrue(any(f["code"]=="PMOS_BULK_GROUND_RAIL_REVIEW" for f in r["topology_diagnostics"]["findings"]))
        self.assertIn({"device":"I0P","role":"b","net":"VSS"},[{k:p[k] for k in ("device","role","net")} for p in r["source_terminals"]])
