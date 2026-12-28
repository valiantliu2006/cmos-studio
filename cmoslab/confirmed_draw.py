"""Strict netlist-first schematic handoff, with editable Xschem backend.

The assistant establishes the candidate electrical netlist internally, freezes
its exact digest, and asks the drawing engine to consume that same netlist.
No guessed PDK masters, omitted statements, model inference, or CAD writes.
Xschem is an optional independent editor/netlister, not a Virtuoso substitute.
"""
from __future__ import annotations
import hashlib
import json
import re
import subprocess
from pathlib import Path

from .stage_render import plan
from .native_schematic import digest

PORTS=("inputs","outputs","power","ground")
NAME=re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./]*\Z")
VALUE=re.compile(r"(?:[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?[A-Za-z]*|[A-Za-z_][A-Za-z0-9_]*)\Z")
MOS_PARAMS={"w","l","m","nf","ad","as","pd","ps","nrd","nrs"}
MAX_BYTES=200000
MAX_DEVICES=256

def atom(x,label):
    if not isinstance(x,str) or not NAME.fullmatch(x) or "//" in x or x.endswith("/"):
        raise ValueError(f"Invalid {label}: {x!r}")
    return x

def value(x):
    if not VALUE.fullmatch(x):raise ValueError(f"Unsupported parameter expression: {x!r}")
    return x

def params(tokens,allowed):
    out={}
    for t in tokens:
        if t.count("=")!=1:raise ValueError(f"Expected key=value: {t!r}")
        k,v=t.split("=")
        k=k.lower()
        if k not in allowed or k in out:raise ValueError(f"Unknown or duplicate parameter: {k}")
        out[k]=value(v)
    return out

def parse_flat(text,model_types,ports):
    """Exact, deliberately bounded SPICE subset. Fail closed on hierarchy,
    directives, waveform sources and unknown parameter syntax."""
    if not isinstance(text,str) or len(text.encode("utf-8"))>MAX_BYTES:
        raise ValueError("Netlist text too large or missing")
    if not isinstance(model_types,dict) or any(not isinstance(k,str) or not NAME.fullmatch(k) or v not in ("nmos","pmos") for k,v in model_types.items()):
        raise ValueError("Explicit MOS model-to-kind map required")
    if len({k.lower() for k in model_types})!=len(model_types):raise ValueError("Ambiguous model spelling")
    if not isinstance(ports,dict) or set(ports)!=set(PORTS):raise ValueError("Explicit four port lists required")
    for role,ns in ports.items():
        if not isinstance(ns,list):raise ValueError("Expected port list")
        for n in ns:atom(n,"port net")
    allports=sum((ports[k] for k in PORTS),[])
    if len(set(allports))!=len(allports):raise ValueError("Overlapping or duplicated boundary roles")
    logical=[]
    for line_no,raw in enumerate(text.splitlines(),1):
        s=raw.strip()
        if not s or s.startswith("*"):continue
        if s.startswith("+"):
            if not logical:raise ValueError("Orphan continuation")
            logical[-1]=(logical[-1][0],logical[-1][1]+" "+s[1:].strip())
        else:logical.append((line_no,s))
    # A single explicit .SUBCKT wrapper is accepted without silently dropping
    # other definitions or changing ports. Nested hierarchy remains rejected.
    wrapper=None;closed=False;port_order=allports[:]
    if logical and logical[0][1].split()[0].lower()==".subckt":
        header=logical.pop(0)[1].split()
        if len(header)<2:raise ValueError("Missing .subckt name")
        wrapper=atom(header[1],"subcircuit name");port_order=header[2:]
        if len(set(header[2:]))!=len(header[2:]) or set(header[2:])!=set(allports):
            raise ValueError("Explicit boundary does not match .subckt header")
    ds=[];names=set();ended=False
    for num,line in logical:
        tokens=line.split();name=tokens[0]
        try:
            if ended:raise ValueError("Content after .end")
            if name.lower()==".ends" and wrapper and not closed:
                if len(tokens)>2 or (len(tokens)==2 and tokens[1]!=wrapper):raise ValueError("Mismatching .ends")
                closed=True;continue
            if name.lower()==".end" and len(tokens)==1:
                if wrapper and not closed:raise ValueError("Unclosed subcircuit")
                ended=True;continue
            if closed:raise ValueError("Content outside single .subckt")
            atom(name,"instance")
            if name.lower() in names:raise ValueError("Duplicate instance name (SPICE case-insensitive)")
            names.add(name.lower())
            k=name[0].upper()
            if k=="M":
                if len(tokens)<8:raise ValueError("MOS must have four explicit terminals, model, w and l")
                nodes=tokens[1:5];model=tokens[5]
                atom(model,"model")
                if model not in model_types:raise ValueError("Unmapped MOS model: "+model)
                p=params(tokens[6:],MOS_PARAMS)
                if not {"w","l"}<=p.keys():raise ValueError("MOS missing w/l")
                d={"name":name,"kind":model_types[model],"pins":dict(zip(("d","g","s","b"),nodes)),"model":model,"parameters":p}
            elif k in "RCLVI":
                if len(tokens)<4:raise ValueError("Missing two terminals or value")
                nodes=tokens[1:3]
                if k in "VI" and tokens[3].lower()=="dc":
                    if len(tokens)!=5:raise ValueError("Only scalar DC independent source supported")
                    val=tokens[4];p={}
                else:
                    val=tokens[3];p=params(tokens[4:],{"m"} if k in "RCL" else set())
                d={"name":name,"kind":k.lower(),"pins":dict(zip(("a","b"),nodes)),"value":value(val),"parameters":p}
            else:
                raise ValueError("Unsupported element/directive; flatten a separate copy or use exact native source input")
            for n in nodes:atom(n,"net")
            ds.append(d)
        except ValueError as e:raise ValueError(f"Line {num}: {e}") from e
    if wrapper and not closed:raise ValueError("Unclosed subcircuit")
    if not ds or len(ds)>MAX_DEVICES:raise ValueError("Invalid device count")
    ns={n for d in ds for n in d["pins"].values()}
    # SPICE does not distinguish net case; do not silently merge aliases.
    if len({n.lower() for n in ns})!=len(ns):raise ValueError("Case-ambiguous net names")
    if not set(allports)<=ns:raise ValueError("Boundary absent from netlist")
    return {"devices":ds,"ports":ports,"port_order":port_order,"subckt_name":wrapper,"stages":[{"id":"confirmed_netlist","devices":[d["name"] for d in ds],
             "inputs":ports["inputs"][:],"outputs":ports["outputs"][:]}]}

def prepare(netlist,model_types,ports):
    source={"netlist":netlist,"model_types":model_types,"ports":ports}
    spec=parse_flat(netlist,model_types,ports)
    return {"schema":"cmos-confirmed-flat-spice-v1","source":source,"source_sha256":digest(source),
            "stage_spec":spec,"stage_spec_sha256":digest(spec),
            "verification":{"parsing":"STRICT_SUPPORTED_SUBSET","circuit_performance":"NOT_RUN",
                            "native_virtuoso":"NOT_RUN"}}

def build(netlist,model_types,ports,expected_source_sha256,destination,verify_xschem=True):
    frozen=prepare(netlist,model_types,ports)
    if frozen["source_sha256"]!=expected_source_sha256:raise ValueError("Confirmed netlist digest mismatch")
    result,svg=plan(frozen["stage_spec"])
    # Never fail open on a missing or changed terminal, even if the renderer
    # itself claims exactness.
    expected={(d["name"],r):n for d in frozen["stage_spec"]["devices"] for r,n in d["pins"].items()}
    actual={(p["device"],p["role"]):p["net"] for p in result["source_terminals"]}
    if actual!=expected or len(actual)!=len(result["source_terminals"]):raise ValueError("Drawing changed pin map")
    from .xschem_backend import emit
    native,receipt=emit(frozen["stage_spec"],result)
    dst=Path(destination).resolve()
    dst.mkdir(parents=True,exist_ok=False)
    files={"source":dst/"confirmed_source.json","netlist":dst/"confirmed.sp","plan":dst/"plan.json",
           "svg":dst/"schematic.svg","xschem":dst/"schematic.sch","receipt":dst/"xschem_receipt.json"}
    files["source"].write_text(json.dumps(frozen,ensure_ascii=False,indent=2),encoding="utf-8")
    files["netlist"].write_text(netlist,encoding="utf-8")
    files["plan"].write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    files["svg"].write_text(svg,encoding="utf-8");files["xschem"].write_text(native,encoding="utf-8")
    if verify_xschem:
        from .xschem_backend import verify_directory
        try:check=verify_directory(frozen["stage_spec"],dst)
        except (OSError,ValueError,subprocess.SubprocessError) as exc:
            check={"xschem_netlist":"FAILED","reason":str(exc)}
        receipt["verification"].update({"xschem_netlist":check["xschem_netlist"]})
        receipt["xschem_readback"]=check
    files["receipt"].write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding="utf-8")
    from .spicein_handoff import handoff
    spicein,spice_text=handoff(frozen)
    if spice_text:
        files["spicein"]=dst/"confirmed.spi";files["spicein_mapping"]=dst/"mapping_request.json"
        files["spicein"].write_text(spice_text,encoding="utf-8")
        files["spicein_mapping"].write_text(json.dumps(spicein,indent=2),encoding="utf-8")
    return {"files":{k:str(p) for k,p in files.items()},"source_sha256":frozen["source_sha256"],
            "conventional_audit":result.get("conventional_audit"),"verification":receipt["verification"],
            "xschem_readback":receipt.get("xschem_readback"),"spicein_handoff":spicein}
