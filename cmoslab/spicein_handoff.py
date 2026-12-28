"""Prepare a frozen netlist for Cadence's own File > Import > SPICE importer.

No undocumented command-line switches, generated SKILL, fabricated device
map, or native OA creation. The actual installation and PDK must supply and
verify its mapping. Only a fresh guest staging directory may be created.
"""
from __future__ import annotations
from pathlib import Path, PurePosixPath
import json
import re
import uuid
import tempfile
from .native_schematic import digest

def handoff(frozen):
    spec=frozen["stage_spec"]
    # Flat SPICE has no parameter scope. Preserve symbolic drawings for
    # review, but never stage them as importable, even through a flat replay.
    symbols = sorted({v for d in spec["devices"]
                      for v in [d.get("value", ""), *d.get("parameters", {}).values()]
                      if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", v)})
    if symbols:
        return {"scope":"NOT_STAGEABLE", "unresolved_symbols":symbols,
                "reason":"Unresolved flat parameters: "+", ".join(symbols),
                "native_virtuoso":"NOT_RUN"},None
    # Virtuoso reports invalid '/' in source net names for some releases.
    # Never silently flatten or rename native identities.
    names=[d["name"] for d in spec["devices"]]+[n for d in spec["devices"] for n in d["pins"].values()]
    if any("/" in n for n in names):
        return {"scope":"NOT_STAGEABLE","reason":"Hierarchical slash names require an explicit reversible native mapping or original hierarchical netlist","native_virtuoso":"NOT_RUN"},None
    top="CMOS_DRAW_"+frozen["source_sha256"][:12]
    ports=spec["ports"];order=spec["port_order"]
    modes={n:("I" if k=="inputs" else "O" if k=="outputs" else "B") for k,ns in ports.items() for n in ns}
    lines=["* Frozen netlist handoff; verify device mapping and native readback.",
           ".SUBCKT "+top+(" "+" ".join(order) if order else "")]
    if order:lines.append("*.PININFO "+" ".join(n+":"+modes[n] for n in order))
    selectors={}
    for d in spec["devices"]:
        k=d["kind"];p=d["pins"];par=d.get("parameters",{})
        if k in ("nmos","pmos"):
            key=d["model"];line=" ".join([d["name"],*(p[r] for r in ("d","g","s","b")),key])
        else:
            key={"r":"resistor","c":"capacitor","l":"inductor","v":"voltage_source","i":"current_source"}[k]
            line=" ".join([d["name"],p["a"],p["b"],d["value"]])
        if par:line+=" "+" ".join(a+"="+b for a,b in par.items())
        lines.append(line)
        q=selectors.setdefault(key,{"kind":k,"instances":[],"source_roles":list(p),"source_parameter_keys":[]})
        if q["kind"]!=k:raise ValueError("Ambiguous SpiceIn device selector")
        q["instances"].append(d["name"]);q["source_parameter_keys"]=sorted(set(q["source_parameter_keys"])|set(par)|({"value"} if "value" in d else set()))
    lines.extend([".ENDS "+top,".END"])
    netlist="\n".join(lines)+"\n"
    # Independently reparse generated handoff; no loss of values or port order.
    from .confirmed_draw import parse_flat
    verify=parse_flat(netlist,frozen["source"]["model_types"],ports)
    if verify["devices"]!=spec["devices"] or verify["port_order"]!=order:
        raise ValueError("SpiceIn handoff changed netlist")
    report={"schema":"cmos-spicein-handoff-v1","scope":"STAGED_NETLIST_ONLY_MAPPING_REQUIRED",
            "source_sha256":frozen["source_sha256"],"stage_spec_sha256":frozen["stage_spec_sha256"],
            "netlist_sha256":digest(netlist),"top_cell":top,"ordered_ports":order,
            "source_selectors":selectors,"requires_ground_mapping":"0" in names,
            "native_virtuoso":"NOT_RUN","native_write":False,
            "required_native_preconditions":[
                "Use Cadence File > Import > SPICE; output schematic, a new disposable library/cell, no overwrite.",
                "Resolve every selector to a live PDK/analogLib symbol master with exact terminals, CDF values and units. Do not guess mappings.",
                "Check power/ground and PININFO directions on actual Virtuoso installation.",
                "Inspect SpiceIn log; require total instances and all source nets; stop on any unsupported/error.",
                "Use native schCheck and extract target netlist/terminal map; compare exact D/G/S/B, values, models and ordered ports before use."
            ]}
    return report,netlist

def stage_guest(vm,frozen,source_path,mapping_path):
    # Callers pass generated local paths only; recheck exact frozen bytes.
    report,text=handoff(frozen)
    if not text:raise ValueError(report["reason"])
    return stage_exact_files(vm,report,text,source_path,mapping_path)

def stage_exact_files(vm,report,text,source_path,mapping_path):
    """Transfer only generated frozen import files and read back bytes."""
    src=Path(source_path);mp=Path(mapping_path)
    if src.is_symlink() or mp.is_symlink() or src.read_text(encoding="utf-8")!=text or json.loads(mp.read_text(encoding="utf-8"))!=report:
        raise ValueError("SpiceIn files differ from frozen netlist")
    user=vm.cfg.get("user")
    if not isinstance(user,str) or user.strip().lower() in ("","root"):
        raise ValueError("Configured ordinary guest user required")
    p=PurePosixPath(vm.guest_dir)
    if not p.is_absolute() or p==PurePosixPath("/") or ".." in p.parts or any(ord(c)<32 or ord(c)==127 or c in "\\<>" for c in str(p)):
        raise ValueError("Invalid configured guest path")
    if not vm.is_running():raise ValueError("VM must already be running; no auto-start")
    target=str(p)+"/spicein_"+uuid.uuid4().hex
    vm.vmrun("runProgramInGuest",vm.vmx,"/bin/mkdir","-m","700","--",target,timeout=30)
    guest_spice=target+"/confirmed.spi";guest_report=target+"/mapping_request.json"
    vm.copy_to(str(src),guest_spice);vm.copy_to(str(mp),guest_report)
    # Read back only the two newly staged files, not unrelated guest files.
    with tempfile.TemporaryDirectory(prefix="cmos_spicein_readback_") as td:
        back_spice=Path(td)/"confirmed.spi";back_map=Path(td)/"mapping_request.json"
        vm.copy_from(guest_spice,str(back_spice));vm.copy_from(guest_report,str(back_map))
        if back_spice.read_bytes()!=src.read_bytes() or back_map.read_bytes()!=mp.read_bytes():
            raise ValueError("Guest staging byte readback mismatch; stop before native import")
    return {"guest_netlist":guest_spice,"guest_mapping_request":guest_report,
            "top_cell":report["top_cell"],"source_sha256":report["source_sha256"],
            "native_virtuoso":"NOT_RUN","native_write":False,"guest_file_readback":"EXACT_BYTES",
            "next":"Open the actual Cadence SPICE In form and inspect; map every source selector and import only to new working cell."}
