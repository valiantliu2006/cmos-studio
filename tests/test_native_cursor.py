import unittest
from copy import deepcopy
from unittest.mock import patch
from cmoslab import native_cursor as nc
from cmoslab import virtuoso_gui as gui
from test_virtuoso_gui import FakeVm, png
import base64

TITLE="Virtuoso Schematic Editing: lab copy_cs schematic"
class Desktop:
    def __init__(self):
        self.commands=[]
        self.frame=gui.Frame.from_png(png(0,200,150),200,150,"42",TITLE)
    def capture(self):return self.frame
    def input(self,f,action,**kw):
        assert kw["expected_window_title"]==TITLE
        self.commands.append(gui.input_argv(f,action,**kw))
        self.frame=gui.Frame.from_png(png(len(self.commands),200,150),200,150,"42",TITLE)
    def close(self):pass

class TestCursor(unittest.TestCase):
    def setUp(self):
        self.backend=Desktop();self.s=gui.Session(self.backend)
        self.p=nc.plan(200,150,TITLE,"copy_cs","original_cs",[10,30,185,140],[10,15],[[30,70],[80,70],[80,90],[130,90]])
    def obs(self):
        return self.s.observe()[0].split("frame_id=",1)[1].split(";",1)[0]
    def click(self,i,token=None):
        return nc.step(self.s,token or self.obs(),self.p,i,"thin_wire_control_visible" if i==0 else "thin_wire_active",True,True)
    def test_actual_click_sequence_mock(self):
        for i in range(5): self.click(i)
        self.assertEqual([c[1:3] for c in self.backend.commands],[["10","15"],["30","70"],["80","70"],["80","90"],["130","90"]])
        result=nc.finish(self.s,self.p,self.obs(),"VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED")
        self.assertEqual(result["native_electrical_readback"],"NOT_RUN")
        self.assertIsNone(self.s.cursor_wire_state)
    def test_no_replay_or_skip(self):
        with self.assertRaises(gui.GuiError):self.click(1)
        self.click(0)
        for i in (0,2):
            with self.assertRaises(gui.GuiError):self.click(i)
        self.assertEqual(len(self.backend.commands),1)
    def test_wrong_target_mode_and_confirm(self):
        t=self.obs()
        for mode,w,c in [("unknown",True,True),("thin_wire_control_visible",False,True),("thin_wire_control_visible",True,False)]:
            with self.assertRaises(gui.GuiError):nc.step(self.s,t,self.p,0,mode,w,c)
        self.backend.frame=gui.Frame.from_png(png(0,200,150),200,150,"42","Virtuoso original_cs schematic")
        with self.assertRaisesRegex(gui.GuiError,"实际前台标题"):self.click(0)
        self.assertFalse(self.backend.commands)
    def test_stale_or_failed_does_not_replay(self):
        t=self.obs();self.backend.frame=gui.Frame.from_png(png(255,200,150),200,150,"42",TITLE)
        with self.assertRaises(gui.GuiError):self.click(0,t)
        with self.assertRaises(gui.GuiError):self.click(0)
        self.assertFalse(self.backend.commands)
    def test_invalid_coordinates_title_and_plan(self):
        for path in [[[15,15],[50,100]],[[50,50],[60,60]],[[50,50],[50,50]],[[50,50],[50,200]]]:
            with self.assertRaises(gui.GuiError):nc.plan(200,150,TITLE,"copy_cs","orig",[10,30,185,140],[10,15],path)
        for title,a,b in [("other","copy_cs","orig"),(TITLE,"copy_cs","copy_cs")]:
            with self.assertRaises(gui.GuiError):nc.plan(200,150,title,a,b,[10,30,185,140],[10,15],[[30,70],[80,70]])
        tamper=deepcopy(self.p);tamper["steps"][0]["point"]=[100,100]
        with self.assertRaises(gui.GuiError):nc.verify(tamper)
    def test_guest_title_guard_and_capture(self):
        class TitleVm(FakeVm):
            def shell(self,body,**kwargs):
                if "CMOS_GUI_META" in body:
                    self.calls.append(body)
                    return 0,"CMOS_GUI_META 32 24 42\nCMOS_GUI_TITLE "+base64.b64encode((TITLE+"\n").encode()).decode()
                return super().shell(body,**kwargs)
        vm=TitleVm();b=gui.GuestDesktop(vm)
        f=b.capture()
        self.assertEqual(f.window_title,TITLE)
        b.input(f,"click",x=10,y=15,expected_window_title=TITLE)
        self.assertIn('xdotool getwindowname "$win"',vm.calls[-1])
        self.assertIn('Virtuoso Schematic Editing:',vm.calls[-1])
        self.assertLess(vm.calls[-1].index('getwindowname'),vm.calls[-1].index('mousemove'))
    def test_mcp_result_real_image_mock(self):
        import asyncio
        from server import serve_mcp
        from mcp.types import ImageContent
        async def run():
            result=await serve_mcp.mcp.call_tool("cmos_cursor_wire_step",{"frame_id":self.obs(),"plan":self.p,"index":0,"observed_mode":"thin_wire_control_visible","confirm_work_copy":True,"confirm_points_still_aligned":True})
            if isinstance(result,tuple): result=result[0]
            self.assertTrue(any(isinstance(x,ImageContent) for x in result))
        with patch.object(gui,"_SESSION",self.s):asyncio.run(run())
