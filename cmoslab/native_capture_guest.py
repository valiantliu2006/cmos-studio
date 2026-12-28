"""Stage/fetch only the read-only export in a fresh VMware guest directory.

No GUI input, shell body, PDK access, VM startup, SKILL execution, or OA writes.
A user explicitly pastes the returned CIW expression on their saved source.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import uuid
from pathlib import Path, PurePosixPath

from .native_capture import CaptureError, inspect, need, name, _write_new, MAX_BYTES
from .native_schematic import digest
from .vmware import Vmware

EXPORTER=Path(__file__).resolve().parent.parent/"native"/"cmoslab_capture_ro.il"
TAG=re.compile(r"native_capture_[0-9a-f]{32}\Z")


def guest_base(vm):
    need(isinstance(vm.cfg.get("user"),str) and vm.cfg["user"].strip().lower() not in ("","root"),
         "Only a configured non-root guest user is allowed")
    path=vm.guest_dir
    p=PurePosixPath(path)
    need(p.is_absolute() and p!=PurePosixPath("/") and ".." not in p.parts and
         "<" not in path and ">" not in path and "\\" not in path and
         all(ord(c)>=32 and ord(c)!=127 for c in path),"Invalid configured guest directory")
    return str(p)


def skill_string(v):
    name(v,"CIW argument")
    # JSON's quoted form for simple UTF-8 strings, with explicit escape of
    # quote and backslash; control characters have already been rejected.
    return json.dumps(v,ensure_ascii=False)


def prepare(vm,lib,cell):
    source={"library":name(lib,"source library"),"cell":name(cell,"source cell"),"view":"schematic"}
    base=guest_base(vm)
    need(vm.is_running(),"VM must already be running; not starting it")
    tag="native_capture_"+uuid.uuid4().hex
    directory=base+"/"+tag
    # No existing guest folder is overwritten or removed. No use of
    # Vmware.shell, whose generic housekeeping deletes older logs.
    vm.vmrun("runProgramInGuest",vm.vmx,"/bin/mkdir","-m","700","--",directory,timeout=30)
    script=directory+"/cmoslab_capture_ro.il"
    capture=directory+"/capture.oa.txt"
    content=EXPORTER.read_bytes()
    vm.copy_to(str(EXPORTER),script)
    command="progn(load("+skill_string(script)+") cmosLabROCapture("+" ".join(
        skill_string(x) for x in (lib,cell,"schematic",capture))+"))"
    receipt={"schema":"cmos-native-guest-capture-v1","tag":tag,"source":source,
             "exporter_sha256":hashlib.sha256(content).hexdigest(),"native_write":False,
             "ciw_execution":"NOT_RUN"}
    receipt["receipt_sha256"]=digest(receipt)
    return receipt,command


def collect(vm,receipt,destination):
    need(isinstance(receipt,dict) and set(receipt)=={"schema","tag","source","exporter_sha256",
         "native_write","ciw_execution","receipt_sha256"},"Bad capture receipt")
    need(receipt["schema"]=="cmos-native-guest-capture-v1" and receipt["native_write"] is False
         and receipt["ciw_execution"]=="NOT_RUN","Unrecognized capture receipt")
    need(receipt["receipt_sha256"]==digest({k:v for k,v in receipt.items() if k!="receipt_sha256"}),
         "Capture receipt digest mismatch")
    need(isinstance(receipt["tag"],str) and TAG.fullmatch(receipt["tag"]),"Invalid guest capture tag")
    expected=receipt["source"]
    need(isinstance(expected,dict) and set(expected)=={"library","cell","view"} and
         expected["view"]=="schematic","Invalid receipt source")
    for v in expected.values():name(v,"source identity")
    need(vm.is_running(),"VM must already be running; not starting it")
    directory=guest_base(vm)+"/"+receipt["tag"]
    dest=Path(destination)
    dest.mkdir(parents=True,exist_ok=False)
    local=dest/"capture.oa.txt"
    vm.copy_from(directory+"/capture.oa.txt",str(local))
    with local.open("rb") as stream:raw=stream.read(MAX_BYTES+1)
    result=inspect(raw)
    need(result["capture"]["source"]==expected,"Captured source differs from staged request")
    _write_new(dest/"inspection.json",result)
    _write_new(dest/"mapping.template.json",result["mapping_template"])
    return {"scope":"CAPTURE_RECEIVED_NOT_LIVE_VERIFIED","native_write":False,
            "capture_sha256":result["capture_sha256"],"raw_sha256":result["raw_sha256"],
            "counts":result["capture"]["counts"],"source":expected,
            "capture":str(local),"inspection":str(dest/"inspection.json"),
            "mapping_template":str(dest/"mapping.template.json")}


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest="command",required=True)
    p=sub.add_parser("prepare");p.add_argument("--library",required=True);p.add_argument("--cell",required=True)
    p.add_argument("--receipt",required=True)
    p=sub.add_parser("collect");p.add_argument("receipt");p.add_argument("--out",required=True)
    args=cli.parse_args(argv)
    try:
        vm=Vmware()
        if args.command=="prepare":
            receipt_path=Path(args.receipt)
            need(not receipt_path.exists() and not receipt_path.is_symlink(),"Receipt already exists")
            receipt,command=prepare(vm,args.library,args.cell)
            _write_new(receipt_path,receipt)
            print("Paste into Virtuoso CIW after closing saved source from edit mode:")
            print(command)
        else:
            from .native_capture import _load_json
            print(json.dumps(collect(vm,_load_json(args.receipt),args.out),ensure_ascii=False,indent=2))
        return 0
    except (ValueError,OSError,RuntimeError,TypeError,KeyError) as exc:
        print(f"Native capture transfer rejected: {exc}")
        return 1


if __name__=="__main__":raise SystemExit(main())
