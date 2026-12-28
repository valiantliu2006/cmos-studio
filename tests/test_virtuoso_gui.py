"""GUI bridge regression tests; no VMware, Cadence, display or credentials needed."""
import asyncio
import json
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zlib import compress, crc32

from cmoslab import virtuoso_gui as gui


def png(color=0, w=32, h=24):
    def chunk(kind, data):
        return struct.pack("!I", len(data)) + kind + data + struct.pack("!I", crc32(kind+data))
    raw = (b"\0"+bytes([color, 0, 0])*w)*h
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack("!IIBBBBB", w,h,8,2,0,0,0)) +
            chunk(b"IDAT", compress(raw)) + chunk(b"IEND", b""))


class FakeDesktop:
    def __init__(self):
        self.frame = gui.Frame.from_png(png(),32,24,"42")
        self.commands = []
        self.closed = False

    def check(self):
        pass

    def capture(self):
        if self.closed:
            raise gui.GuiError("closed")
        return self.frame

    def input(self, frame, action, **kwargs):
        self.commands.append(gui.input_argv(frame, action, **kwargs))
        self.frame = gui.Frame.from_png(png(len(self.commands)),32,24,"42")

    def close(self):
        self.closed = True


class FakeVm:
    def __init__(self):
        self.cfg = {"user":"student","gui_display":":1","gui_xauthority":"/home/student/.Xauthority"}
        self.guest_dir = "/home/student/lab/cmos lab"
        self.calls = []
        self.stale = False

    def is_running(self):
        return True

    def shell(self, body, **kwargs):
        self.calls.append(body)
        if "CMOS_GUI_META" in body:
            return 0, "CMOS_GUI_META 32 24 42"
        if "STALE_FRAME" in body and self.stale:
            return 1, "STALE_FRAME"
        return 0, ""

    def copy_from(self, remote, local):
        Path(local).write_bytes(png())


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.backend = FakeDesktop()
        self.s = gui.Session(self.backend, interval=30)
        self.url = self.s.start()

    def tearDown(self):
        self.s.stop()

    def token(self):
        text, f = self.s.observe()
        return text.split("frame_id=",1)[1].split(";",1)[0], f

    def test_observe_action_and_one_time_token(self):
        token, old = self.token()
        msg, new = self.s.input(token,"click",x=10,y=15)
        self.assertNotEqual(old.digest,new.digest)
        self.assertEqual(self.backend.commands,[["mousemove","10","15","click","1"]])
        self.assertIn("frame_id=",msg)
        with self.assertRaises(gui.GuiError):
            self.s.input(token,"click",x=10,y=15)
        self.assertEqual(len(self.backend.commands),1)

    def test_stale_frame_rejected_before_any_input(self):
        token,_ = self.token()
        self.backend.frame = gui.Frame.from_png(png(88),32,24,"42")
        with self.assertRaisesRegex(gui.GuiError,"未发送输入"):
            self.s.input(token,"click",x=10,y=12)
        self.assertFalse(self.backend.commands)

    def test_expired_frame_and_bounds(self):
        token,f = self.token()
        self.s.observed = (token,f,time.monotonic()-100)
        with self.assertRaisesRegex(gui.GuiError,"过期"):
            self.s.input(token,"click",x=1,y=1)
        token,_ = self.token()
        with self.assertRaisesRegex(gui.GuiError,"坐标"):
            self.s.input(token,"click",x=32,y=0)
        self.assertFalse(self.backend.commands)

    def test_no_shell_injection_and_input_shapes(self):
        f = self.backend.frame
        text = "x'; touch /tmp/NEVER; echo '"
        self.assertEqual(gui.input_argv(f,"text",text=text)[-1],text)
        self.assertEqual(gui.input_argv(f,"scroll",x=1,y=1,scroll=-2)[-1],"5")
        self.assertEqual(gui.input_argv(f,"key",key="ctrl+s")[-1],"ctrl+s")
        self.assertEqual(gui.input_argv(f,"drag",x=1,y=2,x2=3,y2=4)[-2:],["mouseup","1"])
        for action, kwargs in (("key",{"key":"Return; rm"}),("text",{"text":"a\nb"}),
                ("exec",{}),("click",{"x":1,"y":1,"button":5}),
                ("scroll",{"x":1,"y":1,"scroll":99})):
            with self.assertRaises(gui.GuiError):
                gui.input_argv(f,action,**kwargs)

    def test_http_read_only_and_token_required(self):
        with urlopen(self.url,timeout=3) as r:
            self.assertIn("Virtuoso",r.read().decode())
            self.assertEqual(r.headers["Cache-Control"],"no-store")
        with urlopen(self.url+"state",timeout=3) as r:
            state=json.load(r)
            self.assertEqual(state["width"],32)
        with urlopen(self.url+"frame.png",timeout=3) as r:
            self.assertEqual(r.read(),self.backend.frame.png)
        origin=self.url.split("/s/")[0]
        for req, code in ((origin+"/state",404),
                          (self.url+"../../config/cadence.local.json",404),
                          (Request(self.url+"input",data=b"{}",method="POST"),405),
                          (Request(self.url+"state",headers={"Host":"example.com"}),403)):
            with self.assertRaises(HTTPError) as cm:
                urlopen(req,timeout=3)
            self.assertEqual(cm.exception.code,code)
        self.assertFalse(self.backend.commands)

    def test_mcp_image_result(self):
        from mcp.types import ImageContent, TextContent
        from server import serve_mcp
        # FastMCP must deliver native image content, not a JSON string/path.
        with patch.object(gui,"_SESSION",self.s):
            result=asyncio.run(serve_mcp.mcp.call_tool("cmos_gui_observe",{}))
            if isinstance(result,tuple):
                result=result[0]
            self.assertTrue(any(isinstance(i,TextContent) for i in result))
            self.assertTrue(any(isinstance(i,ImageContent) and i.mimeType=="image/png" for i in result))
            token=self.s.observed[0]
            result=asyncio.run(serve_mcp.mcp.call_tool("cmos_gui_input",
                {"frame_id":token,"action":"click","x":2,"y":3}))
            if isinstance(result,tuple):
                result=result[0]
            self.assertTrue(any(isinstance(i,ImageContent) for i in result))
            self.assertEqual(len(self.backend.commands),1)


class BackendTests(unittest.TestCase):
    def test_guest_shell_quoted_and_window_guard(self):
        vm=FakeVm()
        backend=gui.GuestDesktop(vm)
        backend.check()
        f=backend.capture()
        backend.input(f,"text",text="a'; echo PWN; #")
        cmd=vm.calls[-1]
        self.assertIn("xdotool type --clearmodifiers",cmd)
        self.assertIn("STALE_FRAME",cmd)
        self.assertIn("\"$win\" = 42",cmd)
        self.assertIn("'\"'\"'",cmd)
        vm.stale=True
        with self.assertRaisesRegex(gui.GuiError,"未发送输入"):
            backend.input(f,"click",x=1,y=2)
        backend.close()
        self.assertIn("_gui_",vm.calls[-1])
        self.assertIn("rm -f",vm.calls[-1])

    def test_background_refresh_and_stop(self):
        backend=FakeDesktop()
        session=gui.Session(backend, interval=2)
        url=session.start()
        try:
            old=session.frame.digest
            backend.frame=gui.Frame.from_png(png(12),32,24,"42")
            deadline=time.monotonic()+5
            while session.frame.digest==old and time.monotonic()<deadline:
                time.sleep(.1)
            self.assertNotEqual(session.frame.digest,old)
            with urlopen(url+"frame.png",timeout=3) as r:
                self.assertEqual(r.read(),backend.frame.png)
        finally:
            session.stop()
        self.assertTrue(backend.closed)
        self.assertIsNone(session.frame)

    def test_png_metadata(self):
        self.assertEqual(gui.Frame.from_png(png(),32,24,"1").width,32)
        for data,w,h in [(b"fake",32,24),(png(),31,24)]:
            with self.assertRaises(gui.GuiError):
                gui.Frame.from_png(data,w,h,"1")

    def test_build_marketplace(self):
        from scripts.build_marketplace import build_marketplace
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/"market"
            build_marketplace(dest)
            market=json.loads((dest/"marketplace.json").read_text())
            plugin=dest/market["plugins"][0]["source"]
            self.assertTrue((plugin/"cmoslab/virtuoso_gui.html").is_file())
            self.assertTrue((plugin/".mcp.json").is_file())
            self.assertFalse((plugin/"config").exists())
            self.assertFalse((plugin/"out").exists())
            with self.assertRaises(FileExistsError):
                build_marketplace(dest)

    def test_marketplace_manifest(self):
        root=Path(__file__).resolve().parents[1]
        market=json.loads((root/"marketplace.json").read_text())
        entry=market["plugins"][0]
        source=entry["source"]
        if isinstance(source,dict):
            # Public online catalog points at this GitHub repo's root; the
            # fresh checkout of that root is the plugin source under test.
            self.assertEqual(source,{"source":"github","repo":"valiantliu2006/cmos-studio","ref":"main"})
            plugin_root=root
        else:
            plugin_root=root/source
        plugin=json.loads((plugin_root / ".zcode-plugin/plugin.json").read_text())
        self.assertEqual(entry["name"],plugin["name"])
        self.assertEqual(entry["version"],plugin["version"])
        mcp=json.loads((root/plugin["mcpServers"]).read_text())["mcpServers"]["cmos-studio"]
        self.assertEqual(mcp["command"],"${user_config.python_path}")
        self.assertIn("python_path",plugin["userConfig"])
        self.assertTrue((root/plugin["commands"]/"virtuoso.md").is_file())
        self.assertTrue((root/"cmoslab/virtuoso_gui.html").is_file())


if __name__ == "__main__":
    unittest.main()
