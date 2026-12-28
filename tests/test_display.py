"""Unified display shell, independent of a real ZCode or VMware session."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from cmoslab import api as A, display as D, tuning as T, virtuoso_gui as G
from test_virtuoso_gui import FakeDesktop


class DisplayTests(unittest.TestCase):
    def setUp(self):
        D.control("close")
        rp = patch.object(D, "_REPORT", None)
        rp.start()
        self.addCleanup(rp.stop)
        self.tp = patch.object(T, "_CURRENT", None)
        self.gp = patch.object(G, "_SESSION", None)
        self.tp.start()
        self.gp.start()
        self.addCleanup(self.tp.stop)
        self.addCleanup(self.gp.stop)
        self.addCleanup(D.control, "close")

    def open(self, view="auto"):
        return D.control("open", view)["url"].split("#")[0]

    def get(self, url):
        with urlopen(url, timeout=3) as r:
            return json.load(r)

    def tuning(self):
        nl, proc, src = A._load(path="examples/two_stage_miller.sp")
        cfg = T.initial_config(nl, proc, locked=["iss"])
        w = T.Workbench(nl, proc, src, cfg)
        w.start(False)
        T._CURRENT = w
        self.addCleanup(w.close)
        return w

    def gui(self):
        g = G.Session(FakeDesktop(), interval=30)
        g.start()
        G._SESSION = g
        self.addCleanup(g.stop)
        return g

    def test_idle_no_solver_or_gui_and_stable_url(self):
        with patch.object(T, "start") as tune, patch.object(G, "control") as gui:
            u = self.open()
            self.assertEqual(u, self.open("home"))
            with urlopen(u, timeout=3) as r:
                self.assertIn("CMOS Studio", r.read().decode())
                self.assertIn("frame-ancestors 'none'", r.headers["Content-Security-Policy"])
            self.assertEqual(self.get(u+"state"), {"tuning":None,"virtuoso":None,"report":None})
            tune.assert_not_called()
            gui.assert_not_called()

    def test_shared_sessions_and_close_only_display(self):
        w, g = self.tuning(), self.gui()
        u = self.open()
        views = self.get(u+"state")
        self.assertEqual(views["tuning"]["id"], w.id)
        self.assertEqual(views["virtuoso"]["id"], g.token)
        tune_url = u+"tuning/"+w.id+"/"
        gui_url = u+"virtuoso/"+g.token+"/"
        with urlopen(tune_url, timeout=3) as r:
            self.assertIn("实时调参工作台", r.read().decode())
            self.assertIn("frame-ancestors 'self'",r.headers["Content-Security-Policy"])
        with urlopen(gui_url+"frame.png",timeout=3) as r:
            self.assertEqual(g.frame.png,r.read())
        D.control("close")
        self.assertFalse(w.closed)
        self.assertFalse(g.stop_event.is_set())

    def test_edit_same_revision_origin_and_pin(self):
        w = self.tuning()
        u = self.open()
        target = u+"tuning/"+w.id+"/edit"
        body = json.dumps({"revision":1,"goals":{"gain_db":{"op":"min","value":63}}}).encode()
        origin = u.split("/s/")[0]
        headers={"Content-Type":"application/json","Origin":origin}
        with self.assertRaises(HTTPError) as cm:
            urlopen(Request(target,data=body,headers={"Content-Type":"application/json","Origin":"https://example.com"}),timeout=3)
        self.assertEqual(cm.exception.code,403)
        with urlopen(Request(target,data=body,headers=headers),timeout=3) as r:
            self.assertEqual(json.load(r)["revision"],2)
        self.assertEqual(w.snapshot()["config"]["goals"]["gain_db"]["value"],63)
        with self.assertRaises(HTTPError) as cm:
            urlopen(Request(target,data=body,headers=headers),timeout=3)
        self.assertEqual(cm.exception.code,409)
        replacement = self.tuning()
        self.assertNotEqual(w.id,replacement.id)
        with self.assertRaises(HTTPError) as cm:
            urlopen(Request(target,data=body,headers=headers),timeout=3)
        self.assertEqual(cm.exception.code,404)
        self.assertEqual(replacement.snapshot()["revision"],1)

    def test_report_and_route_security(self):
        g = self.gui()
        u = self.open()
        D.publish_report(b"<html>generated report</html>")
        report = self.get(u+"state")["report"]["id"]
        with urlopen(u+"report/"+report+"/",timeout=3) as r:
            self.assertEqual(r.read(),b"<html>generated report</html>")
            self.assertIn("sandbox allow-scripts",r.headers["Content-Security-Policy"])
        origin = u.split("/s/")[0]
        for req in (origin+"/state",u+"../config/password.json",u+"report/"+report+"/secret",
                    Request(u+"state",headers={"Host":"example.com"}),
                    Request(u+"virtuoso/"+g.token+"/input",data=b'{}',headers={"Origin":origin,"Content-Type":"application/json"})):
            with self.assertRaises(HTTPError) as cm:
                urlopen(req,timeout=3)
            self.assertEqual(cm.exception.code,404)
        self.assertFalse(g.backend.commands)
        D.publish_report(b"<html>new</html>")
        with self.assertRaises(HTTPError) as cm:
            urlopen(u+"report/"+report+"/",timeout=3)
        self.assertEqual(cm.exception.code,404)
        D.control("close")
        u=self.open("report")
        report=self.get(u+"state")["report"]["id"]
        with urlopen(u+"report/"+report+"/",timeout=3) as r:
            self.assertEqual(r.read(),b"<html>new</html>")

    def test_default_and_manual_display(self):
        with patch.dict(os.environ,{"CMOSLAB_AUTO_EXPAND":"true"}):
            self.assertIn("CMOS_DISPLAY_OPEN: ",D.handoff("tuning"))
        D.control("close")
        with patch.dict(os.environ,{"CMOSLAB_AUTO_EXPAND":"false"}):
            self.assertEqual(D.handoff("virtuoso"),"")
            self.assertEqual(D.control("status")["status"],"closed")
            self.assertIn("CMOS_DISPLAY_OPEN: ",D.handoff("home",force=True))

    def test_mcp_registration_and_handoffs(self):
        from server import serve_mcp as S
        with patch.dict(os.environ,{"CMOSLAB_AUTO_EXPAND":"true"}):
            self.assertIn("CMOS_DISPLAY_OPEN: ",S.cmos_display())
            with patch.object(G,"control",return_value="已启动"):
                self.assertIn("#virtuoso",S.cmos_gui_control("start"))
                self.assertNotIn("CMOS_DISPLAY_OPEN",S.cmos_gui_control("status"))
        with patch.dict(os.environ,{"CMOSLAB_AUTO_EXPAND":"false"}):
            with patch.object(T,"start",return_value={"url":"http://127.0.0.1:1234/s/test/"}):
                self.assertNotIn("CMOS_DISPLAY_OPEN",S.cmos_tune_start())
            self.assertIn("CMOS_DISPLAY_OPEN",S.cmos_display())

    @unittest.skipUnless(shutil.which("node"),"Node not on PATH (context hook optional)")
    def test_context_hook(self):
        root=Path(__file__).resolve().parents[1]
        script=root/"hooks/display-context.mjs"
        def call(event):
            return subprocess.run(["node",str(script)],input=json.dumps(event),text=True,capture_output=True,check=True,timeout=5).stdout
        s=call({"hook_event_name":"SessionStart"})
        self.assertIn("cmos_display",json.loads(s)["hookSpecificOutput"]["additionalContext"])
        import re
        matcher=json.loads((root/"hooks/hooks.json").read_text())["hooks"]["PostToolUse"][0]["matcher"]
        for action in ("cmos_design","cmos_course"):
            tool="mcp__plugin__cmos-studio__"+action
            self.assertIsNotNone(re.search(matcher,tool))
            self.assertTrue(call({"hook_event_name":"PostToolUse","tool_name":tool,
                "tool_response":"CMOS_DISPLAY_OPEN: http://127.0.0.1:45678/s/test/#report"}))
            self.assertFalse(call({"hook_event_name":"PostToolUse","tool_name":tool,"tool_response":"{}"}))
        name="mcp__plugin__cmos-studio__cmos_tune_start"
        self.assertTrue(call({"hook_event_name":"PostToolUse","tool_name":name,"tool_response":"CMOS_DISPLAY_OPEN: http://127.0.0.1:45678/s/test/"}))
        self.assertFalse(call({"hook_event_name":"PostToolUse","tool_name":name,"tool_response":"error"}))
        self.assertFalse(call({"hook_event_name":"PostToolUse","tool_name":"unrelated","tool_response":"CMOS_DISPLAY_OPEN: http://127.0.0.1:45678/s/test/"}))


if __name__ == "__main__":
    unittest.main()
