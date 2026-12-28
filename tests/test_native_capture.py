"""Authored raw record fixtures. No live OA/SKILL execution is claimed."""
from copy import deepcopy
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

from cmoslab.native_capture import (read_literals,parse_capture,inspect,compile_snapshot,
                                    compare,transform_bbox,digest,CaptureError)
from cmoslab.native_schematic import build
from cmoslab.native_capture_guest import prepare,collect
from stage_fixtures import chain,div

ROOT=Path(__file__).resolve().parents[1]

def literal(x):
    # Fixture encoder independent of parser; matches documented literal form.
    if isinstance(x,list):return "("+ " ".join(literal(v) for v in x)+")" if x else "nil"
    if x is None:return "nil"
    if x is True:return "t"
    if isinstance(x,str):return json.dumps(x,ensure_ascii=False)
    if type(x)is int:return str(x)
    raise ValueError(x)

def raw(records):
    return ("\n".join(literal(r) for r in records)+"\n").encode()

def fixture(spec=None,cell="original",shift=0,orientation="R0"):
    s=spec or chain(2)
    nets=sorted({n for d in s["devices"] for n in d["pins"].values()})
    ports=[(n,side) for side,ns in s["ports"].items() for n in ns]
    counts=[len(s["devices"])+len(ports),len(ports),len(nets)]
    rows=[["CMOS_OA_CAPTURE",1,"实验库",cell,"schematic","schematic","r",None,"inch",160,counts,
           [["note","string",["string",'A "quote" and \\ symbol']]]]]
    for n in nets:
        rows.append(["NET",n,"supply" if n in s["ports"]["power"] else "ground" if n in s["ports"]["ground"] else "signal",1,None])
    for n,side in ports:
        direction={"inputs":"input","outputs":"output","power":"inputOutput","ground":"inputOutput"}[side]
        rows.append(["PORT",n,direction,n,[["inst",[[shift,0],[shift+8,4]],None]],None,None])
        rows.append(["INSTANCE","PIN_"+n,"pin",["basic","iopin","symbol","schematicSymbol"],
                     "inch",160,[[0,0],[8,4]],[shift,0],"R0",["float","1"],
                     [[shift,0],[shift+8,4]],n,n,None,None,None,["absent",None],None,1])
    for j,d in enumerate(s["devices"]):
        x=100*j+shift;y=30
        terms=[]; conns=[]
        for idx,(role,n) in enumerate(sorted(d["pins"].items())):
            # Master DBU/UU=80; source DBU/UU=160. Independent known transforms.
            a=2*idx+1;b=idx+2;rect=[[a,b],[a+1,b+2]]
            if orientation=="R0":world=[[x+2*a,y+2*b],[x+2*(a+1),y+2*(b+2)]]
            elif orientation=="MXR90": world=[[x+2*b,y+2*a],[x+2*(b+2),y+2*(a+1)]]
            else:raise ValueError(orientation)
            terms.append([role.upper(),"inputOutput",[["rect",rect,world]],None,None])
            conns.append([role.upper(),role.upper(),n])
        rows.append(["INSTANCE",d["name"],"drawing",["mock_pdk",d["kind"],"symbol","schematicSymbol"],
                     "inch",80,[[0,0],[16,16]],[x,y],orientation,["float","1"],
                     [[x,y],[x+32,y+32]],None,None,terms,conns,
                     [["w","string",["string","1.1322u"]],["l","string",["string","180n"]],
                      ["m","int",["integer","1"]],["flag","boolean",["nil",None]],
                      ["real","float",["float","1.2345678901234567"]]],
                     ["present",[["m","int",["integer","1"],["integer","1"]],
                                 ["w","string",["string","1.1322u"],["string","1u"]]]],
                     [["geo","float",["float","1.2345678901234567"]]],1])
    rows.append(["END",counts])
    return rows,s

def explicit(data):
    from cmoslab.native_capture import mapping_template
    m=mapping_template(data)
    for row in m["masters"]:
        row["kind"]=row["master"]["cell"]
        row["roles"]={n:n.lower() for n in row["roles"]}
    for n,p in data["ports"].items():
        sig=data["nets"][p["net"]]["signal_type"]
        m["ports"][n]="power" if sig=="supply" else "ground" if sig=="ground" else "inputs" if p["direction"]=="input" else "outputs"
    return m

class NativeCapture(unittest.TestCase):
    def test_full_divider_capture_to_dryrun(self):
        rows,s=fixture(div())
        a=inspect(raw(rows))
        d=a["capture"]
        self.assertEqual(d["counts"],[29,4,13])
        self.assertEqual(len(a["mapping_template"]["masters"]),3)
        snap=compile_snapshot(d,explicit(d))
        self.assertEqual(len(snap["instances"]),25)
        self.assertEqual(sum(len(i["terminals"]) for i in snap["instances"]),98)
        self.assertEqual(snap["instances"][0]["parameters"]["stored_properties"]["real"]["stored"]["value"],"1.2345678901234567")
        target={"library":"实验库","cell":"working","view":"schematic"}
        result,svg=build(snap,s["stages"],target,digest(snap))
        self.assertEqual(len(result["terminal_bindings"]),98)
        self.assertFalse(result["native_write"])
        self.assertEqual(result["verification"]["schCheck"],"NOT_RUN")
    def test_no_inference_template(self):
        d=inspect(raw(fixture()[0]))
        self.assertTrue(all(v is None for v in d["mapping_template"]["ports"].values()))
        with self.assertRaises(ValueError):compile_snapshot(d["capture"],d["mapping_template"])
    def test_geometry_all_eight_orientations(self):
        # Hand-calculated transformed coordinates for asymmetric bbox, origin.
        expected={"R0":[[12,24],[16,28]],"R90":[[2,22],[6,26]],
                  "R180":[[4,12],[8,16]],"R270":[[14,14],[18,18]],
                  "MX":[[12,12],[16,16]],"MY":[[4,24],[8,28]],
                  "MXR90":[[14,22],[18,26]],"MYR90":[[2,14],[6,18]]}
        for k,v in expected.items():
            self.assertEqual(transform_bbox([[1,2],[3,4]],k,[10,20],80,160),v)
        with self.assertRaisesRegex(CaptureError,"off source DBU grid"):
            transform_bbox([[1,2],[3,4]],"R0",[0,0],160,80)
    def test_redraw_comparison_only_geometry(self):
        a=parse_capture(raw(fixture()[0]))
        b=parse_capture(raw(fixture(cell="working",shift=100,orientation="MXR90")[0]))
        result=compare(a,b,digest(a),b["source"])
        self.assertEqual(result["status"],"MATCH_CAPTURED_IDENTITIES")
        self.assertEqual(result["lvs"],"NOT_RUN")
        b["instances"]["I0P"]["cdf_properties"]["m"]["stored"]["value"]="2"
        self.assertEqual(compare(a,b,digest(a),b["source"])["status"],"MISMATCH")
        with self.assertRaisesRegex(CaptureError,"digest mismatch"):compare(a,b,"0"*64,b["source"])
        with self.assertRaisesRegex(CaptureError,"original source"):compare(a,a,digest(a),a["source"])
    def test_invalid_literals_and_truncated(self):
        for x in (b'(load "bad")',b'("a" #.(system "bad"))',b'("a" ',b'("a" "bad\\q")',b'\xff'):
            with self.subTest(x=x),self.assertRaises(CaptureError):read_literals(x)
        r,_=fixture()
        with self.assertRaises(CaptureError):parse_capture(raw(r[:-1]))
        with self.assertRaises(CaptureError):parse_capture(raw(r[:-2]+r[-1:]))
    def test_bad_source_records(self):
        r,_=fixture()
        idx=next(j for j,x in enumerate(r) if x[0]=="INSTANCE" and x[11] is None)
        mutations=[
          (lambda a:a[0].__setitem__(6,"a"),"saved read-only"),
          (lambda a:a[idx][14][0].__setitem__(2,None),"unconnected"),
          (lambda a:a[idx][14].pop(),"missing master"),
          (lambda a:a[idx][14].append(a[idx][14][0]),"duplicate instance terminal"),
          (lambda a:a[idx][13][0][2][0][2][0].__setitem__(0,999),"reversed bbox"),
          (lambda a:a[idx][13][0][2][0][2][0].__setitem__(0,0),"transform mismatch"),
          (lambda a:a[idx][15][0].__setitem__(2,["unsupported","dbObject"]),"native type unsupported"),
          (lambda a:a[idx].__setitem__(18,2),"iterated instance"),
          (lambda a:a[idx].__setitem__(9,["float","2"]),"magnification"),
          (lambda a:a[1].__setitem__(3,2),"bus/bundle"),
          (lambda a:a[idx][14][0].__setitem__(2,"unknown"),"unknown net"),
          (lambda a:a[idx].__setitem__(4,"micron"),"unit mismatch"),
          (lambda a:a[idx][13][0].__setitem__(3,"[@body:%:gnd!]"),"inherited terminal"),
          (lambda a:a[idx][15][0].__setitem__(1,"netSet"),"inherited netSet"),
        ]
        for mutate,msg in mutations:
            a=deepcopy(r);mutate(a)
            with self.subTest(msg=msg),self.assertRaisesRegex(CaptureError,msg):parse_capture(raw(a))
    def test_mapping_rejects_conflicts_and_digest(self):
        d=parse_capture(raw(fixture()[0]))
        for mutate in [
            lambda m:m.__setitem__("capture_sha256","0"*64),
            lambda m:m["masters"][0]["roles"].pop("B"),
            lambda m:m["masters"][0]["roles"].__setitem__("B","d"),
            lambda m:m["ports"].__setitem__("N0","outputs"),
            lambda m:m["ports"].__setitem__("VDD","ground"),
        ]:
            m=explicit(d);mutate(m)
            with self.assertRaises(ValueError):compile_snapshot(d,m)
    def test_cli_roundtrip_and_no_overwrite(self):
        rows,_=fixture()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp); (p/"raw.txt").write_bytes(raw(rows))
            cmd=[sys.executable,"-m","cmoslab.native_capture","inspect",str(p/"raw.txt"),"--out",str(p/"inspection.json")]
            subprocess.run(cmd,cwd=ROOT,check=True,capture_output=True)
            result=json.loads((p/"inspection.json").read_text())
            (p/"map.json").write_text(json.dumps(explicit(result["capture"])),encoding="utf-8")
            subprocess.run([sys.executable,"-m","cmoslab.native_capture","compile",str(p/"raw.txt"),str(p/"map.json"),"--out",str(p/"snapshot.json")],
                           cwd=ROOT,check=True,capture_output=True)
            snap=json.loads((p/"snapshot.json").read_text())
            self.assertEqual(snap["source_sha256"],digest(snap["source_snapshot"]))
            self.assertNotEqual(subprocess.run(cmd,cwd=ROOT,capture_output=True).returncode,0)
    def test_mock_vm_transfer_only_fresh_paths(self):
        class MockVM:
            guest_dir="/home/test/lab/cmoslab"
            cfg={"user":"test"}
            vmx="test.vmx"
            def __init__(self):self.calls=[];self.running=True
            def is_running(self):return self.running
            def vmrun(self,*args,**kwargs):self.calls.append(("vmrun",args));return 0,""
            def copy_to(self,host,guest):self.calls.append(("copy_to",host,guest))
            def copy_from(self,guest,host):
                self.calls.append(("copy_from",guest,host))
                Path(host).write_bytes(raw(fixture()[0]))
        vm=MockVM()
        receipt,command=prepare(vm,"实验库","original")
        self.assertTrue(command.startswith("progn(load("))
        self.assertEqual(vm.calls[0][1][2:6],("/bin/mkdir","-m","700","--"))
        self.assertEqual(len(vm.calls),2)
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)/"fresh"
            result=collect(vm,receipt,out)
            self.assertTrue(Path(result["mapping_template"]).exists())
            self.assertEqual(len(vm.calls),3)
            with self.assertRaises(FileExistsError):collect(vm,receipt,out)
            invalid=deepcopy(receipt);invalid["tag"]="../secret"
            invalid["receipt_sha256"]=digest({k:v for k,v in invalid.items() if k!="receipt_sha256"})
            with self.assertRaises(CaptureError):collect(vm,invalid,Path(tmp)/"another")
            self.assertEqual(len(vm.calls),3)
        vm.running=False
        with self.assertRaisesRegex(CaptureError,"already be running"):prepare(vm,"lab","cell")
        self.assertEqual(len(vm.calls),3)
    def test_skill_source_no_mutators(self):
        # Static guard is not a SKILL interpreter or native validation.
        text=(ROOT/"native/cmoslab_capture_ro.il").read_text()
        import re
        code="\n".join(l for l in text.splitlines() if not l.lstrip().startswith(";"))
        forbidden=r"\b(?:dbSave|dbCreate\w*|dbReplace\w*|dbDelete\w*|dbCopy\w*|schCreate\w*|schCheck|schSave|evalstring|system|ipcBeginProcess)\s*\("
        self.assertIsNone(re.search(forbidden,code))
        self.assertIn('dbOpenCellViewByType(lib cell view "schematic" "r")',code)
        self.assertIn("cmosLabROScalar",code)

    def test_real_mcp_capture_then_manifest(self):
        async def run():
            rows,s=fixture(chain(2)); data=raw(rows); mapping=explicit(parse_capture(data))
            with tempfile.TemporaryDirectory() as out:
                p=StdioServerParameters(command=sys.executable,args=[str(ROOT/"server/serve_mcp.py")],
                                        env={**os.environ,"CMOSLAB_OUT":out})
                async with stdio_client(p) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        args={"capture_text":data.decode(),"mapping":mapping,"output_name":"capture"}
                        reply=await session.call_tool("cmos_native_capture_from_text",args)
                        self.assertFalse(reply.isError)
                        payload=json.loads(reply.content[0].text)
                        snap=json.loads(Path(payload["snapshot"]).read_text())
                        reply=await session.call_tool("cmos_native_schematic_dry_run",
                           {"source":snap["source_snapshot"],"stages":s["stages"],
                            "target":{"library":"实验库","cell":"working","view":"schematic"},
                            "expected_source_sha256":snap["source_sha256"]})
                        self.assertFalse(reply.isError)
                        manifest=json.loads(reply.content[0].text)
                        self.assertFalse(manifest["native_write"])
                        self.assertTrue(Path(manifest["manifest"]).is_file())
                        # Never silently accept an overwrite or truncated input.
                        reply=await session.call_tool("cmos_native_capture_from_text",args)
                        self.assertIn("rejected",reply.content[0].text)
                        args["output_name"]="truncated";args["capture_text"]="(\"CMOS_OA_CAPTURE\""
                        reply=await session.call_tool("cmos_native_capture_from_text",args)
                        self.assertIn("rejected",reply.content[0].text)
        asyncio.run(run())
