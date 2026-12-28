"""Stage-first automatic placement of caller-selected, exact legal masters.

No guessed transistor sizes, fabricated technology rules, or native writes.
All candidates are scored only after the full independent metal audit.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from math import ceil
from .layout_planner import validate
from .stage_render import validate as validate_stages
from .physical_plan import (_tech, _require, _rect, _transform, _square, ORIENTATIONS,
                            plan as route, audit, svg, review_html)

MAX_CANDIDATES=5


def _ceil(n,g): return -(-n//g)*g


def _stage_order(spec):
    _,_,blocks,_,graph=validate_stages(spec)
    supplied={b["id"]:i for i,b in enumerate(spec["stages"])}
    return [sid for group in graph["columns"] for sid in sorted(group,key=supplied.get)],blocks


def _master_options(devices,technology,choices):
    _require(isinstance(choices,dict) and set(choices)=={d["name"] for d in devices},
             "select an exact legal master for every original device")
    result={}
    for d in devices:
        name=d["name"]; c=choices[name]
        _require(isinstance(c,dict),"master choice must be a mapping")
        m=technology["masters"].get(c.get("master"))
        _require(isinstance(m,dict) and m.get("kind")==d["kind"],f"undefined/incompatible master for {name}")
        for k in set(d)-{"name","kind","pins"}:
            _require(k in m.get("parameters",{}) and m["parameters"][k]==d[k],f"{name} master has no exact matching {k}")
        _require(isinstance(m.get("pins"),dict) and set(m["pins"])==set(d["pins"]),"master must expose exact source terminal roles")
        allowed=c.get("orientations")
        _require(isinstance(allowed,list) and bool(allowed) and len(allowed)==len(set(allowed))
                 and all(o in ORIENTATIONS and o in m.get("orientations",[]) for o in allowed),"explicit legal orientation list required")
        _rect(m.get("bbox"))
        result[name]=(c["master"],m,allowed)
    return result


def _port_layer_map(declared,layers,port_layers):
    _require(isinstance(port_layers,dict) and set(port_layers)=={k for k,ns in declared.items() if ns},
             "port_layers must explicitly specify every nonempty port side")
    _require(all(v in layers for v in port_layers.values()),"port layer not supplied by technology")
    return port_layers


def _same_type_groups(ds):
    """Unambiguous device pair for aligned placement; not a matching claim."""
    groups=defaultdict(list)
    for d in ds:
        if d["kind"] in ("pmos","nmos"):
            pins=d["pins"]; groups[d["kind"],pins["s"],pins["b"]].append(d)
    paired=[]
    for v in groups.values():
        if len(v)==2 and v[0]["pins"]["g"]!=v[1]["pins"]["g"]:
            paired.append(tuple(sorted(d["name"] for d in v)))
    return sorted(paired)


def _rows(ds,style,options):
    kind=lambda d:0 if d["kind"]=="pmos" else 2 if d["kind"]=="nmos" else 1
    # Exact pin graph, not identifier semantics; tie by stable declaration name.
    ds=sorted(ds,key=lambda d:(kind(d),tuple(sorted(d["pins"].items())),d["name"]))
    if style=="column":return [[d] for d in ds],[]
    # Same-source/body MOS pairs with different gates: align in a common row;
    # this is a geometric matching hint, not common-centroid or analog signoff.
    pairs=_same_type_groups(ds)
    lookup={d["name"]:d for d in ds}; paired={n for p in pairs for n in p}; rows=[]
    for k in (0,1,2):
        # Pair equal master or identical declared bbox (never assume matching W/L).
        for a,b in pairs:
            if kind(lookup[a])==k:
                rows.append([lookup[a],lookup[b]])
        unpaired=[d for d in ds if kind(d)==k and d["name"] not in paired]
        if style=="paired":
            rows.extend([[d] for d in unpaired])
        elif style=="compact":
            rows.extend([unpaired[i:i+2] for i in range(0,len(unpaired),2)])
        else:raise ValueError("unknown placement style")
    return rows,pairs


def _orientation(d,master,allowed,block,rails,policy):
    if policy=="first":return allowed[0]
    # Score using actual transformed access coordinates and directed port roles.
    # This only proposes legal candidates; actual route cost decides.
    def score(o):
        m=_transform(_rect(master["bbox"]),0,0,o)
        xmin,ymin,xmax,ymax=m; cost=0
        for role,net in d["pins"].items():
            p=master["pins"][role]["access"]
            sx,sy={"R0":(1,1),"R180":(-1,-1),"MX":(1,-1),"MY":(-1,1)}[o]
            x,y=sx*p[0],sy*p[1]
            if net in rails["power"]:cost+=2*(y-ymin)
            elif net in rails["ground"]:cost+=2*(ymax-y)
            elif net in block["inputs"]:cost+=x-xmin
            elif net in block["outputs"]:cost+=xmax-x
        return cost,allowed.index(o)
    return min(allowed,key=score)


def _placement(spec,technology,choices,port_layers,style,policy,gap):
    g=technology["pitch"];layers=technology["layers"]
    devices,declared=validate(spec); order,blocks=_stage_order(spec)
    opts=_master_options(devices,technology,choices); byname={d["name"]:d for d in devices}
    # Reserve a separate horizontal track for each distinct power/ground port.
    top=max(1,len(declared["power"]))*g;bottom=max(1,len(declared["ground"]))*g
    x0=3*g; y0=top+3*g; placement={}; paired=[]
    max_bottom=y0
    for sid in order:
        block=blocks[sid]; ds=[byname[n] for n in block["devices"]]
        rows,pairs=_rows(ds,style,opts);paired.extend(pairs)
        y=y0; stage_width=0
        for row in rows:
            # Fit real transformed master bboxes on a grid; origin may be off-center.
            x=x0; row_height=0
            for d in row:
                n=d["name"];name,m,allowed=opts[n];o=_orientation(d,m,allowed,block,declared,policy)
                box=_transform(_rect(m["bbox"]),0,0,o)
                px=_ceil(x-box[0],g);py=_ceil(y-box[1],g)
                placement[n]={"master":name,"orientation":o,"x":px,"y":py}
                bb=_transform(_rect(m["bbox"]),px,py,o)
                x=_ceil(bb[2],g)+gap*g;row_height=max(row_height,bb[3]-y)
            stage_width=max(stage_width,x-x0-gap*g)
            y=_ceil(y+row_height,g)+gap*g
        max_bottom=max(max_bottom,y-gap*g)
        x0=_ceil(x0+stage_width,g)+2*g
    width=_ceil(x0+2*g,g)
    ny=max(len(declared["inputs"]),len(declared["outputs"]),1)
    height=_ceil(max(max_bottom+bottom+3*g,top+bottom+(ny+4)*g),g)
    bounds=[0,0,width,height]
    port_items=[];trunks=[]
    for side,ns in declared.items():
        if not ns:continue
        l=port_layers[side];w=layers[l]["width"]
        for i,n in enumerate(ns):
            if side=="power":x,y=g,(i+1)*g
            elif side=="ground":x,y=g,height-(i+1)*g
            elif side=="inputs":x,y=g,top+(i+2)*g
            else:x,y=width-g,top+(i+2)*g
            port_items.append({"net":n,"side":side,"layer":l,"access":[x,y],"rect":list(_square(x,y,w))})
            if side in ("power","ground"):
                trunks.append({"net":n,"layer":l,"a":[g,y],"b":[width-g,y]})
    return placement,port_items,bounds,trunks,order,paired


def _serial(obj):
    import json
    return json.dumps(obj,sort_keys=True,separators=(",",":"))


def _cost(r,bounds,g):
    # All three terms have DBU units. A full grid row of area has a small
    # conservative penalty; no capacitance/EM claims.
    a=(bounds[2]-bounds[0])*(bounds[3]-bounds[1])
    v=r["verification"]
    return v["wire_length_dbu"]+4*g*v["via_count"]+a/(16*g)


def plan(spec,technology,master_choices,port_layers,candidate_budget=MAX_CANDIDATES):
    """Produce an audited layout from explicit master variants (no x/y input)."""
    g,layers,*_=_tech(technology)
    devices,declared=validate(spec);_master_options(devices,technology,master_choices)
    _stage_order(spec);_port_layer_map(declared,layers,port_layers)
    _require(type(candidate_budget) is int and 1<=candidate_budget<=MAX_CANDIDATES,"candidate_budget must be 1..5")
    choices=[("column","first",2),("paired","port",2),("compact","port",2),
             ("compact","port",1)]
    comparison=[];best=None; seen=set()
    def try_candidate(p,ports,bounds,trunks,order,paired,label):
        nonlocal best
        key=_serial([p,ports,bounds,trunks])
        if key in seen:return
        seen.add(key)
        try:
            r=route(spec,technology,p,ports,bounds,trunks)
            _require(audit(spec,technology,p,ports,bounds,r,trunks)==r["verification"],"independent audit mismatch")
            v=r["verification"];cost=_cost(r,bounds,g)
            row={"candidate":label,"valid":True,"cost":cost,
                 "length_dbu":v["wire_length_dbu"],"vias":v["via_count"],"segments":v["wire_count"],
                 "area_dbu2":bounds[2]*bounds[3],"rail_trunks":v["rail_trunk_count"]}
            comparison.append(row)
            k=(cost,v["wire_count"],label)
            if best is None or k<best[0]:best=(k,r,deepcopy(p),ports,bounds,trunks,order,paired)
        except ValueError as e:comparison.append({"candidate":label,"valid":False,"reason":str(e)})
    for style,policy,gap in choices[:candidate_budget]:
        args=_placement(spec,technology,master_choices,port_layers,style,policy,gap)
        try_candidate(*args,f"{style}-{policy}-gap{gap}")
    if best is not None and candidate_budget>=5 and len(comparison)<candidate_budget:
        _,r,p,ports,bounds,trunks,order,paired=best
        # Identify the largest non-rail incident net span, then try a
        # one-device, one-grid height move toward its neighboring port/pin.
        rails=set(declared["power"]+declared["ground"])
        bynet=defaultdict(list)
        for x in r["pins"]:
            if x["net"] not in rails:bynet[x["net"]].append(x)
        shifts=[]
        for n,pins in bynet.items():
            for x in pins:
                if x["kind"]!="pin":continue
                ys=[q["access"][2] for q in pins if q["id"]!=x["id"]]
                if ys:
                    delta=sum(ys)/len(ys)-x["access"][2]
                    if abs(delta)>=g:shifts.append((-abs(delta),x["id"][0],g if delta>0 else -g))
        for _,name,dy in sorted(shifts):
            trial=deepcopy(p);trial[name]["y"]+=dy
            # Preserve inferred pair alignment and stage order for local move.
            if any(name in q for q in paired):continue
            before=len(comparison)
            try_candidate(trial,ports,bounds,trunks,order,paired,f"local-y:{name}:{dy:+}")
            if len(comparison)>before:break
    _require(best is not None,"no audited automatic placement candidate: "+"; ".join(x.get("reason","") for x in comparison))
    key,r,p,ports,bounds,trunks,order,paired=best
    result={"scope":technology["scope"],"native_write":False,"placement":p,"ports":ports,"bounds":bounds,
            "rail_trunks":trunks,"stage_order":order,"aligned_pair_hints":paired,"physical":r,
            "placement_optimization":{"selected":key[2],"cost":key[0],"objective":"length + 4*pitch*vias + area/(16*pitch)",
                                      "candidates":comparison,"budget":candidate_budget},
            "limitations":"Abstract explicit-master placement/metal; no native PDK verification or matching claim."}
    _require(audit_auto(spec,technology,master_choices,port_layers,result)==r["verification"],"auto placement independent verification mismatch")
    return result


def audit_auto(spec,technology,master_choices,port_layers,result):
    """Recompute authorization-independent source/placement/rail invariants."""
    g,layers,*_=_tech(technology)
    ds,declared=validate(spec);opts=_master_options(ds,technology,master_choices)
    order,blocks=_stage_order(spec);_port_layer_map(declared,layers,port_layers)
    _require(result.get("native_write") is False and result.get("scope")==technology["scope"] and order==result.get("stage_order"),"auto preview identity mismatch")
    p=result["placement"];b=result["bounds"];ports=result["ports"];trunks=result["rail_trunks"];r=result["physical"]
    _require(set(p)==set(opts),"auto placement must cover every original device")
    boxes={}
    for n,item in p.items():
        master,m,allowed=opts[n]
        _require(item["master"]==master and item["orientation"] in allowed,"auto preview changed chosen master or legal orientation")
        boxes[n]=_transform(_rect(m["bbox"]),item["x"],item["y"],item["orientation"])
    extents=[(min(boxes[n][0] for n in blocks[s]["devices"]),max(boxes[n][2] for n in blocks[s]["devices"])) for s in order]
    _require(all(a[1]<c[0] for a,c in zip(extents,extents[1:])),"stage columns violate left-to-right separation")
    y0=min(box[1] for box in boxes.values());y1=max(box[3] for box in boxes.values())
    for x in ports:
        side=x["side"];_require(x["layer"]==port_layers[side],"auto preview changed explicit port layer")
        xp,yp=x["access"]
        _require((side=="inputs" and xp==b[0]+g) or (side=="outputs" and xp==b[2]-g)
                 or (side=="power" and yp<y0) or (side=="ground" and yp>y1),
                 "auto preview port not on required side")
    want=set(declared["power"]+declared["ground"])
    _require(len(trunks)==len(want) and {x["net"] for x in trunks}==want,"auto preview lacks exact rail trunks")
    _require(len({x["a"][1] for x in trunks})==len(trunks),"auto preview supply tracks overlap vertically")
    for w in trunks:
        _require(w["a"][0]==b[0]+g and w["b"][0]==b[2]-g,"auto preview trunk not full-width")
        _require((w["net"] in declared["power"] and w["a"][1]<y0) or
                 (w["net"] in declared["ground"] and w["a"][1]>y1),"auto preview rail not outside device band")
    for a,c in result.get("aligned_pair_hints",[]):
        _require(a in boxes and c in boxes and abs(boxes[a][1]-boxes[c][1])<g,
                 "aligned pair hint no longer reflected in placement")
    return audit(spec,technology,p,ports,b,r,trunks)
