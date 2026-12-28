"""Build a separate, non-installing read-only capture utility ZIP."""
import argparse
import zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
FILES=["native/cmoslab_capture_ro.il","docs/NATIVE_CAPTURE_R5_CN.md","LICENSE",
       *[f"cmoslab/{n}.py" for n in ("__init__","native_capture","native_capture_guest",
          "native_schematic","stage_render","stage_planner","stage_diagnostics",
          "stage_views","layout_planner","schematic","units","vmware")]]
LAUNCHER='''"""Run in the existing CMOS Studio project; no plugin installation."""
import sys
if len(sys.argv)<2 or sys.argv[1] not in ("guest","local"):
    raise SystemExit("Usage: run_native_capture.py guest|local <command> --help")
mode=sys.argv[1]
if mode=="guest":
    from cmoslab.native_capture_guest import main
else:
    from cmoslab.native_capture import main
raise SystemExit(main(sys.argv[2:]))
'''

def build_pack(output):
    path=Path(output)
    with zipfile.ZipFile(path,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for rel in FILES:
            archive.write(ROOT/rel,rel)
        archive.writestr("run_native_capture.py",LAUNCHER)
        archive.writestr("README_CN.md",(ROOT/"docs/NATIVE_CAPTURE_R5_CN.md").read_text(encoding="utf-8"))
    return path


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("output")
    print(build_pack(p.parse_args().output))
