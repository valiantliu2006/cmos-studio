"""Explicit-technology Manhattan metal planning; offline, no CAD write or signoff.

Coordinates are integer DBU supplied by the caller. An opaque legal master
must include its complete pin mapping and declared routing obstructions.
Connectivity is extracted from intersecting same-layer rectangles plus
explicit two-layer via landings, not from net labels.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from heapq import heappop, heappush
from html import escape
from itertools import count
import math
import json
from .layout_planner import validate

ORIENTATIONS = ("R0", "R180", "MX", "MY")
MAX_GRID_POINTS = 180_000
MAX_EXPANSIONS = 250_000


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _integer(x, msg, minimum=0):
    _require(type(x) is int and x >= minimum, msg)
    return x


def _rect(r):
    _require(isinstance(r, (list, tuple)) and len(r) == 4 and all(type(x) is int for x in r),
             "rectangle must have four integer DBU coordinates")
    x,y,u,v = r
    _require(x<u and y<v, "rectangle must have positive area")
    return tuple(r)


def _inside(r, bounds):
    return bounds[0]<=r[0] and bounds[1]<=r[1] and r[2]<=bounds[2] and r[3]<=bounds[3]


def _gap(a,b):
    return max(max(a[0]-b[2],b[0]-a[2],0),max(a[1]-b[3],b[1]-a[3],0))


def _touch(a,b):
    return _gap(a,b)==0


def _overlap(a,b):
    return a[0]<b[2] and b[0]<a[2] and a[1]<b[3] and b[1]<a[3]


def _square(x,y,size):
    _require(size%2==0,"widths and landings must be even integer DBU")
    h=size//2
    return x-h,y-h,x+h,y+h


def _transform(r, x, y, orientation):
    sx,sy = {"R0":(1,1),"R180":(-1,-1),"MX":(1,-1),"MY":(-1,1)}[orientation]
    a,b,c,d=r
    a,c=sorted((sx*a+x,sx*c+x)); b,d=sorted((sy*b+y,sy*d+y))
    return a,b,c,d


def _tech(tech):
    _require(isinstance(tech,dict) and tech.get("scope") in ("synthetic","user_technology"),
             "explicit technology scope required (synthetic/user_technology)")
    _require(isinstance(tech.get("name"),str) and bool(tech["name"].strip()),"technology identity required")
    _integer(tech.get("dbu_per_micron"),"positive explicit DBU per micron required",1)
    pitch=_integer(tech.get("pitch"),"positive grid pitch required",1)
    layers=tech.get("layers")
    _require(isinstance(layers,dict) and 1<=len(layers)<=8,"explicit routing layers required")
    for name,rule in layers.items():
        _require(isinstance(name,str) and name and isinstance(rule,dict),"invalid layer")
        w=_integer(rule.get("width"),"positive layer width required",2)
        s=_integer(rule.get("spacing"),"positive layer spacing required",1)
        _require(w%2==0 and w+s<=pitch,"layer width/spacing incompatible with grid")
        _require(rule.get("preferred") in ("H","V","any"),"layer preferred direction required")
    vias=tech.get("vias")
    _require(isinstance(vias,list),"explicit vias list required, even if empty")
    links=defaultdict(list); names=set(); cuts=set()
    for v in vias:
        _require(isinstance(v,dict) and isinstance(v.get("name"),str) and v["name"] and v["name"] not in names,"unique via name required")
        names.add(v["name"])
        pair=v.get("layers")
        _require(isinstance(pair,list) and len(pair)==2 and pair[0]!=pair[1] and all(k in layers for k in pair),"unknown/duplicate via layers")
        _require(isinstance(v.get("cut_layer"),str) and v["cut_layer"] and v["cut_layer"] not in layers,"explicit distinct cut layer required")
        cut=_integer(v.get("cut"),"positive via cut size required",2)
        cutspace=_integer(v.get("cut_spacing"),"positive cut spacing required",1)
        enc=v.get("enclosure")
        _require(isinstance(enc,dict) and set(enc)==set(pair),"via enclosure required on both routing layers")
        for l in pair:
            pad=cut+2*_integer(enc[l],"positive via enclosure required",1)
            _require(pad%2==0 and pad>=layers[l]["width"] and pad+layers[l]["spacing"]<=pitch,"via landing incompatible with grid")
        _require(cut%2==0 and cut+cutspace<=pitch,"via cut incompatible with grid")
        links[pair[0]].append((pair[1],v)); links[pair[1]].append((pair[0],v))
        cuts.add(v["cut_layer"])
    _require(isinstance(tech.get("masters"),dict) and bool(tech["masters"]),"explicit legal master/PCell metadata required")
    return pitch,layers,links,{v["name"]:v for v in vias},cuts


def _extract(spec, tech, placement, ports, bounds, rail_trunks=None):
    pitch,layers,links,vias,cuts=_tech(tech)
    devices, declared=validate(spec)
    _require(bool(devices),"empty physical circuit")
    bounds=_rect(bounds)
    _require(all(x%pitch==0 for x in bounds),"bounds must lie on routing grid")
    _require((1+(bounds[2]-bounds[0])//pitch)*(1+(bounds[3]-bounds[1])//pitch)*len(layers)<=MAX_GRID_POINTS,
             "routing grid exceeds bounded search budget")
    _require(isinstance(placement,dict) and set(placement)=={d["name"] for d in devices},"placement must cover exact source devices")
    required={(k,n) for k,ns in declared.items() for n in ns}
    _require(len(required)==sum(map(len,declared.values())),"duplicate declared port")
    source_nets={n for d in devices for n in d["pins"].values()}
    _require(all(n in source_nets for _,n in required),"boundary port not attached to a source net")
    _require(isinstance(ports,list) and len(ports)==len(required),"explicit boundary pin rectangles required")
    expected=set()
    pins=[]; obstacles=[]; bboxes={}; instances=[]
    def shape(layer,rect,net,kind,id,access=None):
        _require(layer in layers and _inside(rect,bounds),"unknown layer or geometry outside bounds")
        _require(min(rect[2]-rect[0],rect[3]-rect[1])>=layers[layer]["width"],"pin smaller than routing width")
        _require(isinstance(access,(list,tuple)) and len(access)==2 and all(type(i) is int and i%pitch==0 for i in access),"pin access must be on exact grid")
        _require(_inside(_square(*access,layers[layer]["width"]),rect),"access landing not enclosed by pin")
        pins.append(dict(layer=layer,rect=rect,net=net,kind=kind,id=id,access=(layer,*access)))
    for d in devices:
        item=placement[d["name"]]
        _require(isinstance(item,dict),"explicit placed master required")
        master=item.get("master"); m=tech["masters"].get(master)
        _require(isinstance(m,dict) and m.get("kind")==d["kind"],f"undefined/incompatible master for {d['name']}")
        # An adapter can use the exact original parameters to select a sized
        # master; never manufacture W/L or blindly infer a PCell variant.
        # Require all supplied attributes other than identity/pin roles to
        # be preserved by the explicitly selected master. Unknown parameters
        # may be legitimate in a real PDK and must not be dropped.
        for k in set(d)-{"name","kind","pins"}:
            _require(k in m.get("parameters",{}) and m["parameters"][k]==d[k],
                     f"{d['name']} master has no exact matching {k}")
        orient=item.get("orientation")
        _require(orient in ORIENTATIONS and orient in m.get("orientations",[]),"unsupported or illegal orientation")
        x=item.get("x");y=item.get("y")
        _require(type(x) is int and type(y) is int and x%pitch==y%pitch==0,"placement coordinates must be on grid")
        box=_transform(_rect(m.get("bbox")),x,y,orient)
        _require(_inside(box,bounds) and not any(_overlap(box,b) for b in bboxes.values()),"overlapping/out-of-bounds master bbox")
        bboxes[d["name"]]=box
        _require(isinstance(m.get("pins"),dict) and set(m["pins"])==set(d["pins"]),"master must expose exact source terminal roles")
        _require(isinstance(m.get("obstructions"),list),"explicit routing obstruction list required")
        for role,net in d["pins"].items():
            p=m["pins"][role]; r=_transform(_rect(p["rect"]),x,y,orient)
            local=p.get("access")
            _require(isinstance(local,list) and len(local)==2 and all(type(i) is int for i in local),"explicit pin access coordinate required")
            sx,sy={"R0":(1,1),"R180":(-1,-1),"MX":(1,-1),"MY":(-1,1)}[orient]
            _require(_inside(r,box),"pin outside declared master bbox")
            shape(p["layer"],r,net,"pin",(d["name"],role),(x+sx*local[0],y+sy*local[1]))
        for o in m["obstructions"]:
            r=_transform(_rect(o["rect"]),x,y,orient)
            _require(o["layer"] in layers|{k:{} for k in cuts} and _inside(r,box),"unknown layer or obstruction outside master")
            obstacles.append(dict(layer=o["layer"],rect=r,net=None,kind="obstruction"))
        instances.append(dict(device=deepcopy(d),master=master,orientation=orient,x=x,y=y,bbox=box))
    for p in ports:
        key=(p.get("side"),p.get("net"))
        _require(key in required and key not in expected,"unexpected/duplicate boundary port")
        expected.add(key)
        shape(p["layer"],_rect(p["rect"]),key[1],"port",key,p.get("access"))
    _require(expected==required,"incomplete boundary ports")
    for p in pins:
        _require(not any(o["layer"]==p["layer"] and _touch(o["rect"],p["rect"]) for o in obstacles),
                 "declared pin overlaps routing obstruction")
    ctx=dict(bounds=bounds,pitch=pitch,layers=layers,links=links,vias=vias,pins=pins,
             obstacles=obstacles,instances=instances,rail_trunks=[])
    rail_trunks=[] if rail_trunks is None else rail_trunks
    _require(isinstance(rail_trunks,list),"rail_trunks must be an explicit list")
    used=set()
    for w in rail_trunks:
        net=w.get("net"); layer=w.get("layer");a=w.get("a");b=w.get("b")
        _require(layer in layers and net not in used and isinstance(a,(list,tuple)) and isinstance(b,(list,tuple))
                 and len(a)==len(b)==2 and a[1]==b[1] and a[0]<b[0],
                 "rail trunk requires unique net and ordered horizontal endpoints")
        used.add(net)
        p=[p for p in pins if p["kind"]=="port" and p["net"]==net and p["id"][0] in ("power","ground")]
        _require(len(p)==1 and p[0]["access"][0]==layer and p[0]["access"][2]==a[1]
                 and a[0]<=p[0]["access"][1]<=b[0],"rail trunk must touch exact declared supply port")
        shape0=_wire(layer,a,b,net,ctx)
        _require(_inside(shape0["rect"],bounds),"rail trunk outside bounds")
        ctx["rail_trunks"].append(dict(net=net,layer=layer,a=tuple(a),b=tuple(b)))
    return ctx


def _wire(layer,a,b,net,ctx):
    pitch=ctx["pitch"]; w=ctx["layers"][layer]["width"]
    _require(all(type(i) is int and i%pitch==0 for i in (*a,*b)) and (a[0]==b[0])!=(a[1]==b[1]),"wire must be a nonzero grid Manhattan segment")
    h=w//2
    return dict(layer=layer,rect=(min(a[0],b[0])-h,min(a[1],b[1])-h,max(a[0],b[0])+h,max(a[1],b[1])+h),net=net,kind="wire")


def _via(name,x,y,net,ctx):
    _require(name in ctx["vias"] and all(type(i) is int and i%ctx["pitch"]==0 for i in (x,y)),"unknown or off-grid via")
    v=ctx["vias"][name]
    shapes=[dict(layer=l,rect=_square(x,y,v["cut"]+2*v["enclosure"][l]),net=net,kind="landing")
            for l in v["layers"]]
    return shapes+[dict(layer=v["cut_layer"],rect=_square(x,y,v["cut"]),net=net,kind="cut",spacing=v["cut_spacing"])]


def _spacing(s,t,ctx):
    if s["layer"] in ctx["layers"]:
        return ctx["layers"][s["layer"]]["spacing"]
    return max(s.get("spacing",0),t.get("spacing",0),1)


def _conflict(s,t,ctx):
    if s["layer"]!=t["layer"]:return False
    if s["kind"]=="cut" and t["kind"]=="cut":
        # Same-net cuts still require spacing; only the identical via is reused.
        return _gap(s["rect"],t["rect"])<_spacing(s,t,ctx)
    if s.get("net") is not None and s["net"]==t.get("net") and s["kind"]!="cut" and t["kind"]!="cut":
        return False
    return _gap(s["rect"],t["rect"])<_spacing(s,t,ctx)


class _Index:
    def __init__(self,ctx):
        self.ctx=ctx;self.bins=defaultdict(list)
        self.g=ctx["pitch"]

    def cells(self,r,expand=0):
        g=self.g
        for x in range((r[0]-expand)//g,(r[2]+expand)//g+1):
            for y in range((r[1]-expand)//g,(r[3]+expand)//g+1):
                yield x,y

    def add(self,s):
        for x,y in self.cells(s["rect"]):self.bins[s["layer"],x,y].append(s)

    def allowed(self,s):
        if not _inside(s["rect"],self.ctx["bounds"]):return False
        return not any(_conflict(s,t,self.ctx) for x,y in self.cells(s["rect"],self.g)
                       for t in self.bins.get((s["layer"],x,y),()))


def _path(start,tree,net,ctx,index,existing_vias):
    if start in tree:return [start],[]
    g=ctx["pitch"];x0,y0,x1,y1=ctx["bounds"]
    tx0=min(s[1] for s in tree);tx1=max(s[1] for s in tree)
    ty0=min(s[2] for s in tree);ty1=max(s[2] for s in tree)
    def heuristic(s):
        return max(tx0-s[1],s[1]-tx1,0)//g+max(ty0-s[2],s[2]-ty1,0)//g
    serial=count(); queue=[(heuristic(start),0,next(serial),start)]
    dist={start:0};prev={}; expanded=0
    while queue:
        _,d,_,s=heappop(queue)
        if d!=dist[s]:continue
        if s in tree:
            states=[s];moves=[]
            while s!=start:
                s,edge=prev[s];states.append(s);moves.append(edge)
            return states[::-1],moves[::-1]
        expanded+=1
        if expanded>MAX_EXPANSIONS:break
        l,x,y=s
        candidates=[]
        for dx,dy in ((g,0),(-g,0),(0,g),(0,-g)):
            u,v=x+dx,y+dy
            if not(x0<u<x1 and y0<v<y1):continue
            p=ctx["layers"][l]["preferred"];preferred=p=="any" or (p=="H" and dx) or (p=="V" and dy)
            edge=dict(net=net,layer=l,a=(x,y),b=(u,v))
            candidates.append(((l,u,v),1 if preferred else 2,edge,[_wire(l,(x,y),(u,v),net,ctx)]))
        for l2,v in ctx["links"].get(l,()):
            edge=dict(net=net,via=v["name"],x=x,y=y)
            k=(net,v["name"],x,y)
            candidates.append(((l2,x,y),4,edge,[] if k in existing_vias else _via(v["name"],x,y,net,ctx)))
        for t,c,e,shapes in candidates:
            nd=d+c
            if nd>=dist.get(t,math.inf) or not all(index.allowed(z) for z in shapes):continue
            dist[t]=nd;prev[t]=(s,e);heappush(queue,(nd+heuristic(t),nd,next(serial),t))
    raise ValueError(f"unroutable within provided grid/rules: {net}; no physical plan emitted")


def _audit(ctx,wires,vias):
    """Independent extraction from geometry, not the router's graph/tree."""
    metal=[dict(p) for p in ctx["pins"]];cuts=[]; bridges=[]
    known={p["net"] for p in metal}
    for w in wires:
        _require(w["net"] in known and w["layer"] in ctx["layers"],"unknown wire net/layer")
        metal.append(_wire(w["layer"],w["a"],w["b"],w["net"],ctx))
    seen=set()
    for v in vias:
        k=(v["via"],v["x"],v["y"]);_require(k not in seen,"duplicate via");seen.add(k)
        _require(v["net"] in known,"unknown via net")
        a,b,c=_via(v["via"],v["x"],v["y"],v["net"],ctx)
        bridges.append((len(metal),len(metal)+1));metal += [a,b];cuts.append(c)
    # A declared trunk is not a label or extra source pin: its complete
    # centerline must be covered by actual same-layer same-net metal wires.
    for rail in ctx.get("rail_trunks",[]):
        lo,hi=rail["a"][0],rail["b"][0]; y=rail["a"][1]
        intervals=sorted((min(w["a"][0],w["b"][0]),max(w["a"][0],w["b"][0]))
            for w in wires if w["net"]==rail["net"] and w["layer"]==rail["layer"] and w["a"][1]==w["b"][1]==y)
        for a,b in intervals:
            if a<=lo<=b:lo=max(lo,b)
        _require(lo>=hi,"declared power/ground trunk is missing actual continuous metal")
    shapes=metal+cuts
    parent=list(range(len(metal)))
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    def join(i,j):
        a,b=root(i),root(j)
        if a!=b:parent[b]=a
    # Independent bounding-box spacing and open/short extraction.
    for i,a in enumerate(shapes):
        _require(_inside(a["rect"],ctx["bounds"]),"conductor outside boundary")
        for o in ctx["obstacles"]:
            _require(not _conflict(a,o,ctx),"routing obstruction/spacing violation")
        for j,b in enumerate(shapes[:i]):
            if a["layer"]!=b["layer"]:continue
            _require(not _conflict(a,b,ctx),f"cross-net short or spacing violation: {a['net']} / {b['net']}")
            if i<len(metal) and j<len(metal) and _touch(a["rect"],b["rect"]):join(i,j)
    for i,j in bridges:join(i,j)
    groups=defaultdict(set)
    for i,s in enumerate(metal):groups[s["net"]].add(root(i))
    _require(all(len(components)==1 for components in groups.values()),"open net: disconnected physical islands")
    # Never let a detached wire/via masquerade as a routed net.
    terminals={root(i) for i in range(len(ctx["pins"]))}
    _require(all(root(i) in terminals for i in range(len(metal))),"orphan conductor")
    return {"known_nets":len(groups),"source_terminals":len(ctx["pins"]),
            "isolated_nets":0,"cross_net_conflicts":0,"obstruction_conflicts":0,
            "wire_count":len(wires),"via_count":len(vias),
            "rail_trunk_count":len(ctx.get("rail_trunks",[])),
            "wire_length_dbu":sum(abs(w["a"][0]-w["b"][0])+abs(w["a"][1]-w["b"][1]) for w in wires),
            "drc":"NOT_RUN","lvs":"NOT_RUN","pex":"NOT_RUN"}


def audit(spec,technology,placement,ports,bounds,result,rail_trunks=None):
    ctx=_extract(spec,technology,placement,ports,bounds,rail_trunks)
    def normalized(x):
        return json.dumps(x,sort_keys=True,separators=(",",":"))
    expected={"scope":technology["scope"],"technology":technology["name"],
              "dbu_per_micron":technology["dbu_per_micron"],"bounds":ctx["bounds"],
              "instances":ctx["instances"],"pins":ctx["pins"],"native_write":False}
    if ctx["rail_trunks"] or "rail_trunks" in result:
        expected["rail_trunks"]=ctx["rail_trunks"]
    for k,v in expected.items():
        _require(normalized(result.get(k))==normalized(v),f"preview source identity mismatch: {k}")
    return _audit(ctx,result["wires"],result["vias"])


def _connect(ctx, order):
    index=_Index(ctx)
    for s in ctx["obstacles"]:index.add(s)
    bynet=defaultdict(list)
    for p in ctx["pins"]:
        _require(index.allowed(p),"source pin/port obstruction or cross-net spacing violation")
        index.add(p); bynet[p["net"]].append(p["access"])
    wires=[];vias=[];existing=set()
    rail_nodes={}
    # Reserve all actual supply tracks before routing signal nets, including
    # every grid tap along the trunk (not merely its endpoints).
    for w in ctx["rail_trunks"]:
        shape=_wire(w["layer"],w["a"],w["b"],w["net"],ctx)
        _require(index.allowed(shape),"rail trunk conflicts with other net or obstruction")
        index.add(shape);wires.append(w)
        rail_nodes[w["net"]]={(w["layer"],x,w["a"][1])
                               for x in range(w["a"][0],w["b"][0]+1,ctx["pitch"])}
    for net in order:
        points=sorted(set(bynet[net]))
        tree=set(rail_nodes.get(net,[]))
        if not tree:tree={points.pop(0)}
        else:points=[p for p in points if p not in tree]
        while points:
            p=min(points,key=lambda s:(min(abs(s[1]-t[1])+abs(s[2]-t[2])+(s[0]!=t[0])*ctx["pitch"] for t in tree),s))
            points.remove(p)
            states,moves=_path(p,tree,net,ctx,index,existing)
            for e in moves:
                if "via" in e:
                    k=(net,e["via"],e["x"],e["y"])
                    if k in existing:continue
                    s=_via(e["via"],e["x"],e["y"],net,ctx)
                    for t in s:index.add(t)
                    existing.add(k);vias.append(e)
                else:
                    index.add(_wire(e["layer"],e["a"],e["b"],net,ctx));wires.append(e)
            tree.update(states)
    # Merge actual collinear connected intervals; do not use labels or
    # alter electrical endpoints. This also produces useful reusable segments.
    lines=defaultdict(list)
    for w in wires:
        x,y=w["a"];u,v=w["b"]
        horizontal=y==v
        lo,hi=sorted((x,u) if horizontal else (y,v))
        lines[w["net"],w["layer"],horizontal,y if horizontal else x].append((lo,hi))
    merged=[]
    for (net,layer,h,fixed),intervals in sorted(lines.items()):
        current=[]
        for x,y in sorted(intervals):
            if current and x<=current[-1][1]:current[-1]=(current[-1][0],max(current[-1][1],y))
            else:current.append((x,y))
        for x,y in current:
            a,b=((x,fixed),(y,fixed)) if h else ((fixed,x),(fixed,y))
            merged.append(dict(net=net,layer=layer,a=a,b=b))
    return merged,vias


def plan(spec,technology,placement,ports,bounds,rail_trunks=None):
    ctx=_extract(spec,technology,placement,ports,bounds,rail_trunks)
    groups=defaultdict(list)
    for p in ctx["pins"]:groups[p["net"]].append(p["access"])
    def span(n):
        pts=groups[n];return max(p[1] for p in pts)-min(p[1] for p in pts)+max(p[2] for p in pts)-min(p[2] for p in pts)
    # Bounded deterministic retries of net order, no silent partial output.
    orders=[sorted(groups,key=lambda n:(-len(groups[n]),-span(n),n)),
            sorted(groups,key=lambda n:(span(n),len(groups[n]),n))]
    errors=[]; candidates=[]; comparisons=[]
    for i,order in enumerate(orders):
        try:
            wires,vias=_connect(ctx,order)
            metrics=_audit(ctx,wires,vias)
            # All candidates first pass the same physical hard gate. Cost is
            # a transparent geometric surrogate, not predicted parasitics.
            cost=metrics["wire_length_dbu"]+4*ctx["pitch"]*metrics["via_count"]
            candidates.append((cost,metrics["wire_count"],i,wires,vias,metrics))
            comparisons.append({"order":i,"valid":True,"cost":cost,
                                "wire_length_dbu":metrics["wire_length_dbu"],
                                "via_count":metrics["via_count"],"wire_count":metrics["wire_count"]})
        except ValueError as e:
            errors.append(str(e));comparisons.append({"order":i,"valid":False,"reason":str(e)})
    if not candidates:raise ValueError("physical planning failed: "+"; ".join(errors))
    cost,_,i,wires,vias,metrics=min(candidates,key=lambda c:c[:3])
    return {"scope":technology["scope"],"technology":technology["name"],
            "dbu_per_micron":technology["dbu_per_micron"],"bounds":ctx["bounds"],
            "instances":ctx["instances"],"pins":ctx["pins"],"wires":wires,"vias":vias,
            "rail_trunks":ctx["rail_trunks"],
            "verification":metrics,"native_write":False,
            "optimization":{"objective":"wire_length_dbu + 4*pitch*via_count; tie: segment count",
                            "selected":i,"cost":cost,"candidates":comparisons},
            "limitations":"Abstract supplied-master metal plan; native PDK signoff and extraction not performed."}


def svg(spec,technology,placement,ports,bounds,result,rail_trunks=None):
    ctx=_extract(spec,technology,placement,ports,bounds,rail_trunks)
    audit(spec,technology,placement,ports,bounds,result,rail_trunks)
    l,t,r,b=ctx["bounds"]; w,h=r-l,b-t
    colors=dict(zip(ctx["layers"],("#377eb8","#e69f00","#009e73","#cc79a7","#984ea3","#56b4e9","#d55e00","#999")))
    out=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h+30}" viewBox="{l} {t-30} {w} {h+30}">',
         f'<rect x="{l}" y="{t-30}" width="{w}" height="{h+30}" fill="#fcfcfc"/>',
         f'<text x="{l+5}" y="{t-15}" font-size="9">{escape(technology["name"])} | ABSTRACT ONLY; DRC/LVS/PEX NOT RUN</text>']
    def draw(s,color,opacity=1,stroke="none",layer=None,net=None,kind=None):
        a,b,c,d=s
        attrs="".join(f' data-{k}="{escape(str(v),quote=True)}"' for k,v in
                      (("layer",layer),("net",net),("kind",kind)) if v is not None)
        title=escape(" | ".join(str(v) for v in (layer,net,kind) if v is not None))
        out.append(f'<rect x="{a}" y="{b}" width="{c-a}" height="{d-b}" fill="{color}" opacity="{opacity}" stroke="{stroke}" stroke-width="0.5"{attrs}><title>{title}</title></rect>')
    for i in ctx["instances"]:
        draw(i["bbox"],"#d8d8d8",.8,"#888")
        a,b,c,d=i["bbox"];out.append(f'<text x="{a+2}" y="{b+6}" font-size="5">{escape(i["device"]["name"])}</text>')
    for s in ctx["obstacles"]:draw(s["rect"],"#333",.65,layer=s["layer"],kind="obstruction")
    for w0 in result["wires"]:
        s=_wire(w0["layer"],w0["a"],w0["b"],w0["net"],ctx);draw(s["rect"],colors[s["layer"]],.85,layer=s["layer"],net=s["net"],kind="wire")
    for v in result["vias"]:
        for s in _via(v["via"],v["x"],v["y"],v["net"],ctx):draw(s["rect"],colors.get(s["layer"],"#201515"),.9,layer=s["layer"],net=s["net"],kind=s["kind"])
    for p in ctx["pins"]:
        draw(p["rect"],colors[p["layer"]],1,"#111",p["layer"],p["net"],p["kind"])
        if p["kind"]=="port":
            a,b,c,d=p["rect"];out.append(f'<text x="{a}" y="{b-2}" font-size="6">{escape(p["net"])}</text>')
    return "\n".join(out+["</svg>"])


def review_html(drawing,result,technology):
    """Self-contained local inspection of actual audited geometry."""
    def options(values):
        return "".join(f'<option value="{escape(x,quote=True)}">{escape(x)}</option>' for x in sorted(values))
    layer_options=options(set(technology["layers"])|{v["cut_layer"] for v in technology["vias"]})
    net_options=options({p["net"] for p in result["pins"]})
    v=result["verification"]
    header=f"""<!doctype html><html lang="en"><meta charset="utf-8">
<title>CMOS Studio metal routing preview</title>
<style>body{{font:16px system-ui;margin:20px;background:#f4f6f9;color:#172437}}
h1{{font-size:22px}} .tools{{display:flex;gap:16px;flex-wrap:wrap;align-items:center}}
select,input{{font:inherit}} .pane{{overflow:auto;background:white;border:1px solid #bbb;padding:12px}}
svg{{display:block;height:auto;width:100%;min-width:640px}} .warning{{background:#fff0c7;padding:12px}}
</style><h1>CMOS Studio • experimental metal preview</h1>
<p class="warning"><b>{escape(technology["name"])}</b>. Geometry only, no native write.
DRC, LVS and PEX NOT RUN. Not a fabrication layout.</p>
<p>Audited {v["source_terminals"]} pins and ports · {v["known_nets"]} nets ·
{v["wire_count"]} segments · {v["via_count"]} vias · no opens / cross-net or declared obstacle conflicts.</p>
<div class="tools"><label>Layer <select id="layer"><option value="">All layers</option>{layer_options}</select></label>
<label>Net <select id="net"><option value="">All nets</option>{net_options}</select></label>
<label>Zoom <input type="range" id="zoom" min="100" max="400" value="100"></label>
<label><input type="checkbox" id="obstructions" checked> Obstacles</label></div>
<p>Move over a conductor to identify its layer, exact net and type. Layer/net selection changes
display only; it does not change physical connectivity or the audited route.</p>
<div class="pane" id="drawing">{drawing}</div>"""
    return header+"""<script>
const layer=document.getElementById('layer'),net=document.getElementById('net'),
      zoom=document.getElementById('zoom'),obs=document.getElementById('obstructions');
function update(){
  for(const el of document.querySelectorAll('#drawing [data-layer]')){
    const obstruction=el.dataset.kind==='obstruction';
    el.style.display=((!layer.value||layer.value===el.dataset.layer)&&
      (!net.value||net.value===el.dataset.net||obstruction)&&(!obstruction||obs.checked))?'':'none';
  }
  document.querySelector('#drawing svg').style.width=zoom.value+'%';
}
for(const c of [layer,net,zoom,obs]) c.addEventListener('input',update);
update();
</script></html>"""
