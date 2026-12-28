"""Topology heuristics only; no electrical simulation or PDK signoff."""
from collections import defaultdict
from .layout_planner import _classify

def diagnose(devices, ports):
    findings=[]
    incidences=defaultdict(list)
    externally_visible=set().union(*map(set,ports.values()))
    def add(severity,code,device=None,net=None):
        findings.append({"severity":severity,"code":code,"device":device,"net":net})
    for d in devices:
        p=d["pins"];name=d["name"];kind=d["kind"]
        for role,n in p.items():
            incidences[n].append((name,kind,role))
        if kind in ("nmos","pmos"):
            bulk=_classify(p["b"],ports)
            if kind=="nmos" and bulk=="power":
                add("warning","NMOS_BULK_POSITIVE_RAIL_REVIEW",name,p["b"])
            if kind=="pmos" and bulk=="ground":
                add("warning","PMOS_BULK_GROUND_RAIL_REVIEW",name,p["b"])
            if p["g"]==p["s"]:
                add("warning","GATE_SOURCE_SAME_NET_REVIEW",name,p["g"])
            if p["b"]!=p["s"]:
                add("info","BODY_BIAS_OR_SHARED_WELL_REVIEW",name,p["b"])
        if kind=="subckt":
            add("info","OPAQUE_HIERARCHICAL_BLOCK",name)
    for n,terms in sorted(incidences.items()):
        if n not in externally_visible and _classify(n,ports) not in ("power","ground"):
            if len(terms)==1:
                add("warning","SINGLE_INTERNAL_TERMINAL",terms[0][0],n)
            if all(k in ("nmos","pmos") and r=="g" for _,k,r in terms):
                add("warning","INTERNAL_GATE_ONLY_NET",net=n)
    return {"scope":"HEURISTIC_ONLY", "findings":findings,
            "warnings":sum(f["severity"]=="warning" for f in findings),
            "information":sum(f["severity"]=="info" for f in findings)}
