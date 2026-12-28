"""Read-only native-source manifest. No SKILL eval or CAD writes occur here.

The export must contain a complete flattened cell instance-terminal listing,
including each master terminal and every stored parameter. It is not a
Spectre parser or replacement for a live source/target transaction.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .stage_render import plan

SCHEMA = "cmos-native-schematic-source-v1"
CELL_FIELDS = {"library", "cell", "view"}
PORT_SIDES = ("inputs", "outputs", "power", "ground")


def _text(v, field):
    if not isinstance(v, str) or not v or v.strip() != v or any(ord(c)<32 or ord(c)==127 for c in v):
        raise ValueError(f"Invalid {field}")
    return v


def _exact_keys(data, keys, field):
    if not isinstance(data, dict) or set(data)!=set(keys):
        raise ValueError(f"{field}: expected exact keys {sorted(keys)}")


def _cell(ref, field):
    _exact_keys(ref,CELL_FIELDS,field)
    return {k:_text(v,field+"."+k) for k,v in ref.items()}


def canonical(data):
    # Disallow NaN, Infinity, non-JSON objects and non-string mapping keys.
    def check(v):
        if isinstance(v, dict):
            for k,x in v.items():
                if not isinstance(k,str): raise ValueError("Non-string JSON key")
                check(x)
        elif isinstance(v,list):
            for x in v: check(x)
        elif v is not None and not isinstance(v,(bool,int,float,str)):
            raise ValueError("Non-JSON value")
    check(data)
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")


def digest(data):
    return hashlib.sha256(canonical(data)).hexdigest()


def source_spec(source, stages):
    _exact_keys(source,{"schema","source","instances","ports"},"source")
    if source["schema"]!=SCHEMA: raise ValueError("Unrecognized source schema")
    source_cell=_cell(source["source"],"source cell")
    if source_cell["view"]!="schematic": raise ValueError("Expected source schematic view")
    if not isinstance(source["instances"],list) or not source["instances"]:
        raise ValueError("Complete instance list required")
    ds=[]; names=set(); pins=[]
    for item in source["instances"]:
        _exact_keys(item,{"name","kind","master","terminals","parameters"},"instance")
        name=_text(item["name"],"instance name")
        if name in names: raise ValueError("Duplicate source instance")
        names.add(name)
        master=_cell(item["master"],"master")
        if not isinstance(item["parameters"],dict):
            raise ValueError("Exact parameter mapping required (empty only for parameterless master)")
        for k in item["parameters"]: _text(k,"parameter name")
        canonical(item["parameters"])
        if not isinstance(item["terminals"],list) or not item["terminals"]:
            raise ValueError("Complete native terminal list required")
        mapped={}; native=set()
        for t in item["terminals"]:
            _exact_keys(t,{"name","role","net"},"terminal")
            native_name=_text(t["name"],"native terminal")
            role=_text(t["role"],"canonical role")
            net=_text(t["net"],"native net")
            if role in mapped or native_name in native:
                raise ValueError(f"{name}: duplicate native terminal or role")
            native.add(native_name); mapped[role]=net
            pins.append({"instance":name,"master":master,"terminal":native_name,"role":role,"net":net})
        ds.append({"name":name,"kind":_text(item["kind"],"kind"),"pins":mapped,
                   "native_master":master,"native_parameters":item["parameters"]})
    _exact_keys(source["ports"],PORT_SIDES,"ports")
    # A native port name must be explicit; two ports on the same net may
    # occur on the source but the stage renderer presently cannot preserve
    # their distinct names. Reject rather than collapse them silently.
    ports={}; port_names=set(); port_nets=set()
    for side, entries in source["ports"].items():
        if not isinstance(entries,list): raise ValueError("Port list required")
        ports[side]=[]
        for e in entries:
            _exact_keys(e,{"name","net"},"port")
            n=_text(e["name"],"port name"); net=_text(e["net"],"port net")
            if n in port_names or net in port_nets:
                raise ValueError("Duplicate name or shared-net source ports not supported")
            port_names.add(n);port_nets.add(net);ports[side].append(net)
    spec={"devices":ds,"ports":ports,"stages":stages}
    return spec,pins


def build(source, stages, target, expected_source_sha256):
    if digest(source)!=expected_source_sha256:
        raise ValueError("Source snapshot digest mismatch")
    spec,pins=source_spec(source,stages)
    dst=_cell(target,"target cell")
    if dst["view"]!="schematic": raise ValueError("Target must be a schematic")
    if dst==source["source"]: raise ValueError("Target cannot be original source cellview")
    result,svg=plan(spec)
    # Full exact map from native terminal role/pin to actual planned grid pin.
    geometry={(p["device"],p["role"]):p for p in result["source_terminals"]}
    if len(geometry)!=len(pins): raise ValueError("Missing or duplicate planned native terminal")
    for p in pins:
        q=geometry[p["instance"],p["role"]]
        if q["net"]!=p["net"]: raise ValueError("Net identity changed")
        p["logical_grid_point"]=q["point"]
    manifest={
        "schema":"cmos-native-schematic-dry-run-v1",
        "scope":"CALLER_SUPPLIED_SNAPSHOT_NOT_LIVE_VERIFIED",
        "source":source["source"],"source_sha256":expected_source_sha256,
        "target":dst,"native_write":False,"native_status":"NOT_RUN",
        "native_source_snapshot":source,
        "stage_spec_sha256":digest(spec),"stage_spec":spec,
        "terminal_bindings":pins,"geometry_sha256":digest(result),
        "geometry":result,
        "required_native_preconditions":[
            "Re-export source from live Virtuoso and compare exact source digest",
            "Confirm target does not exist; never overwrite any view",
            "Resolve each exact master in its original library and compare full parameters and native terminals",
            "Obtain actual master origin, pin geometry, orientations and native drawing units; logical grid points are not OA coordinates",
            "Create work copy only; generate standard thin signal wires and actual net labels, not shapes or decorative text",
            "Read back target exact instance/master/parameter/terminal/net/port identities and compare with source (target cell identity excepted)",
            "Run native schCheck and netlist comparison before using target; on failure preserve source and stop",
        ],
        "verification":{"snapshot_digest":"EXACT","source_terminal_map":"EXACT_LOGICAL",
                        "live_source":"NOT_RUN","target_absence":"NOT_RUN",
                        "native_pin_geometry":"NOT_RUN","native_electrical_readback":"NOT_RUN",
                        "schCheck":"NOT_RUN","spectre":"NOT_RUN","drc":"NOT_RUN","lvs":"NOT_RUN","pex":"NOT_RUN"},
    }
    # Canonical JSON provides a non-executable immutable staging document.
    manifest["manifest_sha256"]=digest(manifest)
    return manifest,svg


def save(source, stages, target, expected_source_sha256, destination):
    manifest,svg=build(source,stages,target,expected_source_sha256)
    dest=Path(destination).resolve()
    dest.mkdir(parents=True,exist_ok=False)
    (dest/"native_dry_run.json").write_bytes(canonical(manifest))
    (dest/"logical_preview.svg").write_text(svg,encoding="utf-8")
    return {"manifest":str(dest/"native_dry_run.json"),"svg":str(dest/"logical_preview.svg"),
            "manifest_sha256":manifest["manifest_sha256"],"native_write":False,
            "verification":manifest["verification"]}
