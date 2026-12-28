"""Source-bound native control workflow tests, mock guest only."""
import unittest,time,asyncio
from copy import deepcopy
from unittest.mock import patch
from cmoslab import native_edit_cursor as edit, native_cursor as wire, virtuoso_gui as gui
from cmoslab.native_schematic import digest
from test_native_schematic import fixture
from test_virtuoso_gui import png

TITLE="Virtuoso Schematic Editing: mock_lab working_copy schematic"
DIALOG="Virtuoso Wire Name"
CANVAS=[10,30,185,140]
class Desktop:
    def __init__(self):self.commands=[];self.frame=gui.Frame.from_png(png(0,200,150),200,150,"42",TITLE)
    def capture(self):return self.frame
    def input(self,f,action,**kw):
        assert f.window_title==kw["expected_window_title"]
        self.commands.append(gui.input_argv(f,action,**kw))
        self.frame=gui.Frame.from_png(png(len(self.commands)%256,200,150),200,150,f.window,f.window_title)
    def close(self):pass
    def switch(self,title):
        self.frame=gui.Frame.from_png(png(len(self.commands)%256,200,150),200,150,"42" if title==TITLE else "43",title)

class EditCursor(unittest.TestCase):
    def setUp(self):
        self.src,_,self.dst=fixture()
        self.inst=self.src["instances"][0]["name"]
        self.term=self.src["instances"][0]["terminals"][0]["name"]
        self.b=Desktop();self.s=gui.Session(self.b)
    def create(self,op,geom,terminal=None,**updates):
        a=dict(source=self.src,expected_source_sha256=digest(self.src),target=self.dst,target_title=TITLE,
               width=200,height=150,canvas=CANVAS,operation=op,instance=self.inst,geometry=geom,terminal=terminal)
        a.update(updates);return edit.plan(**a)
    def observe(self):
        return self.s.observe()[0].split("frame_id=",1)[1].split(";",1)[0]
    def go(self,p,i,token=None,mode=None,**confirm):
        c=dict(confirm_work_copy=True,confirm_observed_geometry=True,confirm_identity=True);c.update(confirm)
        return edit.step(self.s,token or self.observe(),p,i,mode or p["steps"][i]["observed_mode"],**c)
    def move(self):return self.create("move_instance",{"control":[15,15],"anchor":[50,70],"drop":[80,90]})
    def label(self):
        return self.create("label_wire",{"dialog_title":DIALOG,"dialog_rect":[20,20,170,120],"field":[50,50],"accept":[120,100],"wire":[100,70]},self.term)
    def test_move_sequence_and_no_skip(self):
        p=self.move()
        with self.assertRaises(gui.GuiError):self.go(p,1)
        for i in range(3):self.go(p,i)
        self.assertEqual([c[1:3] for c in self.b.commands],[["15","15"],["50","70"],["80","90"]])
        self.assertEqual(edit.finish(self.s,p,self.observe(),"VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED")["native_electrical_readback"],"NOT_RUN")
    def test_place_identity_and_exact_original_source(self):
        p=self.create("place_instance",{"drop":[80,90]})
        self.assertEqual(p["identity"]["master"],self.src["instances"][0]["master"])
        self.assertEqual(p["identity"]["parameters"],self.src["instances"][0]["parameters"])
        self.go(p,0)
        self.assertEqual(self.b.commands[0],["mousemove","80","90","click","1"])
    def test_label_uses_exact_name_and_form_titles(self):
        p=self.label();self.assertEqual(p["identity"]["net"],self.src["instances"][0]["terminals"][0]["net"])
        with self.assertRaises(gui.GuiError): self.go(p,0) # not actually observed form
        self.b.switch(DIALOG)
        for i in range(3):self.go(p,i)
        self.assertEqual(self.b.commands[1][-1],p["identity"]["net"])
        self.assertEqual(self.b.commands[1][0],"type")
        with self.assertRaises(gui.GuiError):self.go(p,3) # must be back on actual schematic
        self.b.switch(TITLE);self.go(p,3)
        self.assertEqual(edit.finish(self.s,p,self.observe(),"VISUALLY_INSPECTED_NOT_NETLIST_VERIFIED")["native_electrical_readback"],"NOT_RUN")
    def test_reject_wrong_target_wrong_source_hash_bad_label(self):
        for kw in [{"target":self.src["source"]},{"expected_source_sha256":"00"*32},{"instance":"missing"},{"target_title":"Virtuoso schematic working_copy unrelated"}]:
            with self.assertRaises(gui.GuiError):self.create("place_instance",{"drop":[80,90]},**kw)
        with self.assertRaises(gui.GuiError):
            self.create("label_wire",{"dialog_title":"Terminal","dialog_rect":[20,20,170,120],"field":[50,50],"accept":[120,100],"wire":[100,70]},self.term)
        with self.assertRaises(gui.GuiError):
            self.create("label_wire",{"dialog_title":DIALOG,"dialog_rect":[20,20,170,120],"field":[50,50],"accept":[120,100],"wire":[100,70]},"missing")
        tamper=deepcopy(self.move());tamper["steps"][1]["point"]=[10,20]
        with self.assertRaises(gui.GuiError):edit.verify(tamper)
    def test_stale_input_is_uncertain_never_replayed(self):
        p=self.move();t=self.observe()
        self.b.frame=gui.Frame.from_png(png(99,200,150),200,150,"42",TITLE)
        with self.assertRaises(gui.GuiError):self.go(p,0,t)
        with self.assertRaises(gui.GuiError):self.go(p,0)
        self.assertFalse(self.b.commands)
    def test_cross_plan_and_raw_mcp_input_blocked(self):
        p=self.move();self.go(p,0)
        w=wire.plan(200,150,TITLE,"working_copy","original",CANVAS,[12,16],[[30,70],[80,70]])
        with self.assertRaises(gui.GuiError):wire.step(self.s,self.observe(),w,0,"thin_wire_control_visible",True,True)
        from server import serve_mcp
        with patch.object(gui,"_SESSION",self.s):
            async def run():
                r=await serve_mcp.mcp.call_tool("cmos_gui_input",{"frame_id":self.observe(),"action":"click","x":30,"y":40})
                if isinstance(r,tuple):r=r[0]
                self.assertIn("原生规划操作进行中",r[0].text)
            asyncio.run(run())
        self.assertEqual(len(self.b.commands),1)
    def test_mcp_image_step(self):
        from server import serve_mcp
        from mcp.types import ImageContent
        p=self.move()
        async def run():
            r=await serve_mcp.mcp.call_tool("cmos_cursor_edit_step",{"frame_id":self.observe(),"plan":p,"index":0,
                "observed_mode":"move_control_visible","confirm_work_copy":True,"confirm_observed_geometry":True,"confirm_identity":True})
            if isinstance(r,tuple):r=r[0]
            self.assertTrue(any(isinstance(x,ImageContent) for x in r))
        with patch.object(gui,"_SESSION",self.s):asyncio.run(run())
