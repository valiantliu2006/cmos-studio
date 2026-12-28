"""Authored synthetic technology: deliberately NOT a foundry PDK."""
from copy import deepcopy
from cmoslab.layout_planner import validate

G=16

def synthetic(spec):
    devices,ports=validate(spec)
    def pin(x,y):
        return {"layer":"M1","rect":[x-2,y-2,x+2,y+2],"access":[x,y]}
    def master(kind,roles):
        o={"kind":kind,"bbox":[-G-3,-G-3,G+3,G+3],"orientations":["R0","MX","MY","R180"],
           "obstructions":[{"layer":"M1","rect":[-4,-4,4,4]}],
           "pins":{name:pin(*xy) for name,xy in zip(roles,[(-G,-G),(G,-G),(-G,G),(G,G)])}}
        return o
    # Geometry intentionally independent of actual PCell sizes. Refuse unknown
    # sizes rather than silently pretending a scaled PDK master was generated.
    tech={"name":"Synthetic technology r1 (not a PDK)","scope":"synthetic","dbu_per_micron":1000,"pitch":G,
          "layers":{"M1":{"width":2,"spacing":2,"preferred":"H"},
                    "M2":{"width":2,"spacing":2,"preferred":"V"},
                    "M3":{"width":2,"spacing":2,"preferred":"H"}},
          "vias":[{"name":"V12","layers":["M1","M2"],"cut_layer":"C12","cut":2,"cut_spacing":2,"enclosure":{"M1":1,"M2":1}},
                  {"name":"V23","layers":["M2","M3"],"cut_layer":"C23","cut":2,"cut_spacing":2,"enclosure":{"M2":1,"M3":1}}],
          "masters":{}}
    groups=spec.get("stages") or [{"devices":[d["name"] for d in devices]}]
    names={d["name"]:d for d in devices}
    maxrows=max(len(s["devices"]) for s in groups)
    positions={}
    for i,s in enumerate(groups):
        ds=[names[n] for n in s["devices"]]
        ds.sort(key=lambda d:(0 if d["kind"]=="pmos" else 2 if d["kind"]=="nmos" else 1,d["name"]))
        for j,d in enumerate(ds):
            k=d["kind"]+"_"+str(len(d["pins"]))
            roles=sorted(d["pins"])
            tech["masters"].setdefault(k,master(d["kind"],roles))
            positions[d["name"]]={"master":k,"orientation":"R0","x":G*(5+5*i),"y":G*(5+4*j)}
    height=G*(8+4*maxrows);width=G*(5+5*len(groups))
    boundary=[]
    for side,ns in ports.items():
        for i,n in enumerate(ns):
            x,y={"power":(G*(3+3*i),G),"ground":(G*(3+3*i),height-G),
                 "inputs":(G,G*(3+3*i)),"outputs":(width-G,G*(3+3*i))}[side]
            boundary.append({"side":side,"net":n,**pin(x,y)})
    return tech,positions,boundary,[0,0,width,height]
