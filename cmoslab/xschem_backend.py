"""Emit an editable schematic using Xschem's installed standard symbols.

No GPL code/symbols are copied into the plugin; symbol interfaces are tested
with the genuine Xschem CLI. Exact pin identities are checked after netlisting.
The input is a verified logical geometry; adapter routes use real symbol pins.
"""
from __future__ import annotations
from collections import defaultdict,Counter
from pathlib import Path
import re
import shutil
import subprocess
import json
from .native_schematic import digest

# Standard devices/*.sym interface as verified on Xschem 3.4.4. Actual
# symbol pin coordinates are NOT the preview coordinates.
SYMBOLS={
 "nmos":("nmos4",{"d":(20,-30),"g":(-20,0),"s":(20,30),"b":(20,0)}),
 "pmos":("pmos4",{"d":(20,30),"g":(-20,0),"s":(20,-30),"b":(20,0)}),
 "r":("res",{"a":(0,-30),"b":(0,30)}),
 "c":("capa",{"a":(0,-30),"b":(0,30)}),
 "l":("ind",{"a":(0,-30),"b":(0,30)}),
 "v":("vsource",{"a":(0,-30),"b":(0,30)}),
 "i":("isource",{"a":(0,-30),"b":(0,30)}),
}
SCALE=1
UNIT=10*SCALE

def transform(p,r,f):
    x,y=p
    if f:x=-x
    for _ in range(r):x,y=-y,x
    return x,y

def dominant(p):
    x,y=p
    return ((1 if x>0 else -1),0) if abs(x)>abs(y) else (0,(1 if y>0 else -1))

def orientation(pins,wanted):
    for r in range(4):
        for f in (0,1):
            if all(dominant(transform(p,r,f))==dominant(wanted[k]) for k,p in pins.items()):
                return r,f
    raise ValueError("No exact orientation matches the actual symbol terminal roles")

def emit(spec,result):
    devices=spec["devices"]
    # source must have been strict-parsed before drawing. Avoid injecting
    # symbol/script syntax even if this function is called independently.
    from .confirmed_draw import atom,value
    mp={(p["device"],p["role"]):p for p in result["source_terminals"]}
    if {(d["name"],r) for d in devices for r in d["pins"]}!=set(mp):
        raise ValueError("Source geometry incomplete")
    lines=["v {xschem version=3.4.4 file_version=1.2}","G {}","K {}","V {}","S {}","E {}"]
    segments=defaultdict(set);bindings=[]
    def point(p):return tuple(int(x)*UNIT for x in p)
    def wire(n,a,b):
        if a==b:return
        if a[0]!=b[0] and a[1]!=b[1]:raise ValueError("Nonorthogonal Xschem adapter")
        segments[n].add(tuple(sorted((a,b))))
    for d in devices:
        name=atom(d["name"],"instance");kind=d["kind"]
        if kind not in SYMBOLS:raise ValueError(f"Unsupported native symbol {kind}")
        symbol,pins=SYMBOLS[kind]
        if set(pins)!=set(d["pins"]):raise ValueError("Exact native role set mismatch")
        cx,cy=(int(x)*SCALE for x in result["coordinates"][name])
        wanted={}
        for k,n in d["pins"].items():
            atom(n,"net")
            q=mp[name,k]
            if q["net"]!=n:raise ValueError("Logical net identity changed")
            px,py=point(q["point"]);wanted[k]=(px-cx,py-cy)
        r,f=orientation(pins,wanted)
        pp=d.get("parameters",{})
        for k,v in pp.items():atom(k,"parameter");value(v)
        if kind in ("pmos","nmos"):
            prop=f'name={name} model={atom(d["model"],"model")} w={value(pp["w"])} l={value(pp["l"])} m={value(pp.get("m","1"))}'
            extra=" ".join(f"{k}={v}" for k,v in sorted(pp.items()) if k not in ("w","l","m"))
            if extra:prop+=f' extra="{extra}"'
        else:
            prop=f'name={name} value={value(d["value"])}'
            if kind in "rcl":prop+=f' m={value(pp.get("m","1"))}'
        lines.append(f"C {{devices/{symbol}.sym}} {cx} {cy} {r} {f} {{{prop}}}")
        for k,n in d["pins"].items():
            dx,dy=transform(pins[k],r,f);native=(cx+dx,cy+dy)
            x,y=wanted[k];target=(cx+x,cy+y)
            # First travel outward from the real terminal, then turn only
            # in the reserved space outside the symbol body.
            bend=(target[0],native[1]) if abs(x)>abs(y) else (native[0],target[1])
            wire(n,native,bend);wire(n,bend,target)
            bindings.append({"instance":name,"role":k,"net":n,"native_pin":list(native),"logical_target":list(target)})
    for e in result["net_segments"]:wire(e["net"],point(e["a"]),point(e["b"]))
    # One native electrical label per conductive island, including separate
    # legitimate long-distance clock/bias/supply label islands.
    def intersects(a,b):
        (x1,y1),(x2,y2)=a;(u1,v1),(u2,v2)=b
        return max(x1,u1)<=min(x2,u2) and max(y1,v1)<=min(y2,v2)
    boundary={(p["net"],tuple(p["point"])):p["role"] for p in result["boundary_ports"]}
    adjacency=defaultdict(lambda:defaultdict(set))
    for e in result["net_segments"]:
        a,b=tuple(e["a"]),tuple(e["b"])
        adjacency[e["net"]][a].add(b);adjacency[e["net"]][b].add(a)
    centers=[tuple(int(x)*SCALE for x in xy) for xy in result["coordinates"].values()]
    pin_centers={tuple(mp[d["name"],k]["point"]):tuple(int(x)*SCALE for x in result["coordinates"][d["name"]])
                 for d in devices for k in d["pins"]}
    placements=[]
    order=spec["port_order"]
    if len(order)!=len(boundary) or set(order)!={n for n,p in boundary}:raise ValueError("Native boundary order mismatch")
    for (n,p),role in sorted(boundary.items(),key=lambda kv:order.index(kv[0][0])):
        x,y=point(p)
        neigh=adjacency[n].get(p,())
        # Orient boundary marker outward from its wire, including a right-side
        # differential input. Avoid drawing port text directly on the rail.
        dx=sum(q[0]-p[0] for q in neigh)
        sym={"inputs":"ipin","outputs":"opin","power":"iopin","ground":"iopin"}[role]
        if "native_port_directions" in spec:
            sym={"I":"ipin","O":"opin","B":"iopin"}[spec["native_port_directions"][n]]
        # Bidirectional signal ports may be displayed on the input side.
        # Orient by actual installed port symbol, never by geometric role.
        flip=int(dx<0) if sym=="ipin" else int(dx>0)
        placements.append((n,(x,y),sym,0,flip))
    for island in result["net_islands"]:
        n=island["net"];anchor=tuple(island["label"])
        if any((n,tuple(p)) in boundary for p in island["terminals"]):continue
        # Select a real internal wire point well away from symbol annotations,
        # using its actual conductive island (not an arbitrary nearby line).
        graph=adjacency[n];seen={anchor};stack=[anchor]
        while stack:
            u=stack.pop()
            for q in graph.get(u,()):
                if q not in seen:seen.add(q);stack.append(q)
        horizontal=[p for p in seen if any(q[1]==p[1] for q in graph.get(p,()))]
        if horizontal:
            def clearance(p):
                x,y=point(p)
                return min(abs(x-cx)+abs(y-cy) for cx,cy in centers)
            best=max(horizontal,key=lambda p:(clearance(p),p))
        else:best=anchor
        if horizontal and clearance(best)>=65:
            placements.append((n,point(best),"lab_wire",0,0))
        else:
            x,y=point(anchor);cx,cy=pin_centers.get(anchor,(x,y))
            # Named local pins (notably TG body and clocks) need space for
            # the mature editor's own W/L and instance text. Lengthen only
            # their exact same-net stubs if no foreign segment or pin is hit.
            if (x,y)!=(cx,cy) and len(seen)==1:
                dx,dy=dominant((x-cx,y-cy))
                for distance in (30,20,10):
                    q=(x+distance*dx,y+distance*dy)
                    candidate=tuple(sorted(((x,y),q)))
                    if any(intersects(candidate,edge) for nn,ss in segments.items() if nn!=n for edge in ss):continue
                    if any(b["net"]!=n and intersects(candidate,(tuple(b["native_pin"]),)*2) for b in bindings):continue
                    if any(abs(q[0]-cx2)+abs(q[1]-cy2)<55 for cx2,cy2 in centers):continue
                    if any(abs(q[0]-p2[0])+abs(q[1]-p2[1])<30 for _,p2,_,_,_ in placements):continue
                    wire(n,(x,y),q);x,y=q;break
            placements.append((n,(x,y),"lab_pin",0,int(x>=cx)))
    for j,(n,(x,y),sym,r,f) in enumerate(placements):
        atom(n,"label")
        pin_order=f" sim_pinnumber={order.index(n)+1}" if "native_port_directions" in spec and sym in ("ipin","opin","iopin") else ""
        lines.append(f"C {{devices/{sym}.sym}} {x} {y} {r} {f} {{name=__CMOS_PORT_{j} lab={n}{pin_order}}}")
    # Independent geometry check on all native orthogonal segments (including
    # adapters); reject ANY different-net meeting or overlap, not just endpoints.
    # Cell buckets limit pair checks. Bounding boxes of orthogonal segments
    # are exact, no crossing of vertical/horizontal bounding boxes is allowed.
    grid=defaultdict(list)
    for n,ss in segments.items():
        for a,b in sorted(ss):
            for x in range(a[0]//UNIT,b[0]//UNIT+1):
                for y in range(min(a[1],b[1])//UNIT,max(a[1],b[1])//UNIT+1):
                    for net,other in grid[x,y]:
                        if net!=n and intersects((a,b),other):raise ValueError(f"Native adapter short {net}/{n}")
                    grid[x,y].append((n,(a,b)))
            lines.append(f"N {a[0]} {a[1]} {b[0]} {b[1]} {{lab={n}}}")
    # Verify no other wire passes through a real symbol pin.
    for b in bindings:
        p=tuple(b["native_pin"])
        for net,edge in grid[p[0]//UNIT,p[1]//UNIT]:
            if net!=b["net"] and intersects((p,p),edge):raise ValueError("Foreign wire at native pin")
    text="\n".join(lines)+"\n"
    return text,{"schema":"cmos-xschem-drawing-v1","symbol_interface":"Xschem 3.4.4 standard devices",
                 "stage_spec_sha256":digest(spec),"geometry_sha256":digest(result),
                 "terminal_bindings":bindings,"verification":{"source_terminal_map":"EXACT_LOGICAL",
                 "native_adapter_wires":"NO_CROSS_NET_CONTACT","xschem_netlist":"NOT_RUN","native_virtuoso":"NOT_RUN",
                 "schCheck":"NOT_RUN","spectre":"NOT_RUN","drc":"NOT_RUN","lvs":"NOT_RUN","pex":"NOT_RUN"}}

def compare_spice(spec,readback):
    """Compare actual Xschem-generated electrical netlist; no D/S swaps.
    m=1 implicit standard symbol default, all other values exactly preserved."""
    from .confirmed_draw import parse_flat
    models={d["model"]:d["kind"] for d in spec["devices"] if d["kind"] in ("nmos","pmos")}
    actual=parse_flat(readback,models,spec["ports"])["devices"]
    def normal(dev):
        out={}
        for d in dev:
            pp=dict(d.get("parameters",{}))
            if d["kind"] in ("nmos","pmos","r","c","l"):pp.setdefault("m","1")
            out[d["name"]]={**d,"parameters":pp}
        return out
    if normal(actual)!=normal(spec["devices"]):
        raise ValueError("Xschem readback differs in exact device, D/G/S/B, parameters, or model")
    # Boundary port identity and kind independently checked from actual
    # Xschem SPICE comments. Supply pins are intentionally bidirectional.
    port_modes=defaultdict(list);headers=[]
    for line in readback.splitlines():
        m=re.match(r"\s*\*\.(ipin|opin|iopin)\s+(\S+)\s*$",line)
        if m:port_modes[m.group(1)].append(m.group(2))
        h=re.match(r"\s*\*\*\.subckt\s+\S+(?:\s+(.*))?$",line,re.IGNORECASE)
        if h:headers.append((h.group(1) or "").split())
    expected={"ipin":set(spec["ports"]["inputs"]),"opin":set(spec["ports"]["outputs"]),
              "iopin":set(spec["ports"]["power"]+spec["ports"]["ground"])}
    if any(Counter(port_modes[k])!=Counter(v) for k,v in expected.items()):raise ValueError("Readback boundary ports differ")
    if headers!=[spec["port_order"]]:raise ValueError("Readback subcircuit port order differs")
    return {"devices":len(actual),"terminals":sum(len(d["pins"]) for d in actual),
            "ports":sum(map(len,expected.values())),"xschem_netlist":"EXACT"}

def verify_directory(spec,destination,*,executable=None,rcfile=None,environment=None):
    """Run real Xschem if installed. Optional executable/rcfile are for
    local integration tests/admin, never supplied by the MCP caller."""
    dst=Path(destination).resolve()
    exe=executable or shutil.which("xschem")
    if not exe:return {"xschem_netlist":"NOT_RUN","reason":"Xschem executable not installed"}
    cmd=[str(exe),"-x","-q","-n","-s","-r","-o",str(dst)]
    if rcfile:cmd.extend(["--rcfile",str(rcfile)])
    cmd.append(str(dst/"schematic.sch"))
    if (dst/"schematic.spice").exists():raise ValueError("Refusing to reuse an existing readback file")
    result=subprocess.run(cmd,cwd=dst,env=environment,capture_output=True,text=True,timeout=60)
    log=dst/"xschem_netlist.log"
    log.write_text(result.stdout+"\n"+result.stderr,encoding="utf-8")
    rb=dst/"schematic.spice"
    if result.returncode!=0 or not rb.is_file():
        return {"xschem_netlist":"FAILED","reason":f"Xschem exit {result.returncode} or missing output","log":str(log)}
    try:
        check=compare_spice(spec,rb.read_text(encoding="utf-8"))
    except (ValueError,UnicodeError) as exc:
        return {"xschem_netlist":"FAILED","reason":str(exc),"readback":str(rb),"log":str(log)}
    return {**check,"readback":str(rb),"log":str(log),
            "qualification":"Exact SPICE electrical readback only, not ERC, performance, PDK or Virtuoso."}


def miller_presentation(spec, original, destination):
    """Optional name-only native presentation copy for the conventional
    eight-transistor Miller geometry. Keep the exact editable source intact.

    Xschem 3.4.4 supports hide_texts and dynamic @name floaters. Avoid
    static rounded parameter annotations or executable Tcl in the schematic.
    Full W/L and passive values remain in each instance's properties.
    """
    import hashlib
    from .confirmed_draw import atom
    source=Path(original).read_bytes()
    text=source.decode("utf-8")
    dst=Path(destination)
    expected={d["name"]:d["kind"] for d in spec["devices"]}
    if len(expected)!=10 or Counter(expected.values())!=Counter({"nmos":5,"pmos":3,"r":1,"c":1}):
        raise ValueError("Compact Miller presentation requires eight MOS and two passive devices")
    seen=set();lines=[];labels=[]
    pattern=re.compile(r"^(C \{devices/(nmos4|pmos4|res|capa)\.sym\} (-?\d+) (-?\d+) (\d+) (\d+) \{name=([^ ]+).*?)\}$")
    for line in text.splitlines():
        match=pattern.fullmatch(line)
        if match:
            name=atom(match[7],"presentation instance")
            if name not in expected or name in seen or SYMBOLS[expected[name]][0]!=match[2] or "hide_texts=" in line:
                raise ValueError("Unexpected presentation source instance")
            if int(match[5]) or len(name)>12:
                raise ValueError("Compact presentation supports this vertical short-ID template only")
            seen.add(name)
            x,y=int(match[3]),int(match[4])
            line=match[1]+" hide_texts=true}"
            labels.append(f"T {{@name}} {x+30} {y-23} 0 0 0.23 0.23 {{floater={name}}}")
        lines.append(line)
    if seen!=set(expected):
        raise ValueError("Presentation device inventory mismatch")
    dst.mkdir(parents=True,exist_ok=False)
    sch=dst/"schematic.sch"
    sch.write_text("\n".join(lines+labels)+"\n",encoding="utf-8")
    verified=verify_directory(spec,dst)
    # Path-based receipts are local; the two SHA-256 digests identify the
    # immutable copy and original. No visuals are asserted electrically safe
    # merely because the netlist comparison passed.
    if Path(original).read_bytes()!=source:
        raise ValueError("Original editable schematic changed")
    info={"scope":"native_name_only_presentation_copy","source_sha256":hashlib.sha256(source).hexdigest(),
          "presentation_sha256":hashlib.sha256(sch.read_bytes()).hexdigest(),
          "dynamic_instance_labels":sorted(seen),"verification":verified,
          "note":"Exact device properties preserved; name labels only. Original is the editable source. No Cadence signoff."}
    (dst/"presentation.json").write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf-8")
    return info


def compact_presentation(spec, original, destination):
    """Create a second native name-only view, not an edit to the source.

    Conservative world-coordinate obstacle boxes include actual wire segments,
    standard device bodies, existing net labels, and already placed names.
    No arbitrary source scripts, symbol modifications, or rounded values.
    The layout check is geometric estimation; actual native netlist and visual
    review remain separate evidence. Fail closed when no nearby clear box fits.
    """
    import hashlib
    from .confirmed_draw import atom
    source=Path(original).read_bytes();text=source.decode("utf-8")
    dst=Path(destination)
    expected={d["name"]:d["kind"] for d in spec["devices"]}
    if not expected or len(expected)>256:
        raise ValueError("Unsupported compact presentation inventory")
    component=re.compile(r"^(C \{devices/([A-Za-z0-9_]+)\.sym\} (-?\d+) (-?\d+) (\d+) (\d+) \{name=([^ ]+).*?)\}$")
    wire_pattern=re.compile(r"^N (-?\d+) (-?\d+) (-?\d+) (-?\d+) \{.*\}$")
    seen={};lines=[];obstacles=[]
    def rect(x1,y1,x2,y2,pad=0):
        return (min(x1,x2)-pad,min(y1,y2)-pad,max(x1,x2)+pad,max(y1,y2)+pad)
    def overlap(a,b):
        return max(a[0],b[0])<=min(a[2],b[2]) and max(a[1],b[1])<=min(a[3],b[3])
    for line in text.splitlines():
        m=component.fullmatch(line);w=wire_pattern.fullmatch(line)
        if m:
            sym=m[2];x,y,r,f=map(int,m.group(3,4,5,6));name=atom(m[7],"presentation instance")
            if r not in range(4) or f not in (0,1):
                raise ValueError("Unexpected native orientation")
            if name in expected:
                kind=expected[name]
                if name in seen or SYMBOLS[kind][0]!=sym or "hide_texts=" in line or len(name)>24:
                    raise ValueError("Unexpected primitive in compact view")
                seen[name]=(x,y)
                # Known native symbol footprint + terminal padding.
                half_width=24 if kind in ("nmos","pmos") else 18
                pts=[transform(q,r,f) for q in ((-half_width,-31),(half_width,31),(-half_width,31),(half_width,-31))]
                obstacles.append(rect(x+min(q[0] for q in pts),y+min(q[1] for q in pts),
                                      x+max(q[0] for q in pts),y+max(q[1] for q in pts),3))
                line=m[1]+" hide_texts=true}"
            elif sym in ("lab_pin","lab_wire","ipin","opin","iopin"):
                found=re.search(r"\blab=([^\s}]+)",line)
                if not found:
                    raise ValueError("Missing native label value")
                label=atom(found.group(1),"native net label")
                # Existing symbol labels are not modified. Use the actual
                # orientation of the native port and an oversized text box.
                width=12*len(label)+24
                if sym=="lab_wire":
                    # lab_wire label text is above the selected segment,
                    # with small rotation-dependent anchor inset.
                    raw=(-width-8,-28,8,4)
                else:
                    # lab_pin/ipin print leftward, opin/iopin rightward.
                    raw=(-width,-22,9,12) if sym in ("lab_pin","ipin") else (-9,-22,width,12)
                a,b,c,d=raw
                pts=[transform(q,r,f) for q in ((a,b),(a,d),(c,b),(c,d))]
                obstacles.append(rect(x+min(q[0] for q in pts),y+min(q[1] for q in pts),
                                      x+max(q[0] for q in pts),y+max(q[1] for q in pts),2))
            else:
                raise ValueError("Unknown symbol in compact view")
        elif w:
            obstacles.append(rect(*map(int,w.groups()),pad=3))
        elif line.startswith(("C ","N ","T ","L ","B ","A ","P ")):
            raise ValueError("Unknown native geometry in compact view")
        lines.append(line)
    if set(seen)!=set(expected):raise ValueError("Compact presentation inventory mismatch")
    labels=[];placed=[]
    # Give long names first access to the more constrained nearby boxes.
    for name,(x,y) in sorted(seen.items(),key=lambda item:(-len(item[0]),item[0])):
        width=max(18,8*len(name)+5);height=16
        candidates=[]
        for dx in range(-100,101,5):
            for dy in range(-100,101,5):
                u=x+dx;v=y+dy
                box=rect(u-2,v-4,u+width+2,v+height+4)
                # The label center should belong to this device rather than
                # a closer adjacent device. Avoid labels far from the symbol.
                mid=(u+width/2,v+height/2)
                dist=lambda z:abs(mid[0]-z[0])+abs(mid[1]-z[1])
                own=dist((x,y))
                if own>105 or any(dist(pos)<own-1 for other,pos in seen.items() if other!=name):
                    continue
                if not any(overlap(box,o) for o in obstacles):
                    candidates.append((own,abs(dy+23),abs(dx-30),u,v,box))
        if not candidates:
            raise ValueError("No clear native label box for "+name)
        _,_,_,u,v,box=min(candidates)
        obstacles.append(box);placed.append({"instance":name,"position":[u,v],"estimated_box":list(box)})
        labels.append(f"T {{@name}} {u} {v} 0 0 0.23 0.23 {{floater={name}}}")
    dst.mkdir(parents=True,exist_ok=False)
    sch=dst/"schematic.sch";sch.write_bytes(("\n".join(lines+labels)+"\n").encode("utf-8"))
    verified=verify_directory(spec,dst)
    if Path(original).read_bytes()!=source:raise ValueError("Original editable schematic changed")
    info={"scope":"native_name_only_presentation_copy","source_sha256":hashlib.sha256(source).hexdigest(),
        "presentation_sha256":hashlib.sha256(sch.read_bytes()).hexdigest(),"dynamic_instance_labels":sorted(seen),
        "geometric_layout":{"method":"conservative_native_world_coordinate_boxes","status":"ESTIMATED_CLEAR_BOXES",
                            "visual_review":"NOT_RUN","placements":placed},
        "verification":verified,"note":"Exact device properties preserved; name labels only. Original is the editable source. No Cadence signoff."}
    (dst/"presentation.json").write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf-8")
    return info


def native_presentation_svg(destination, names):
    """Actual Xschem print with explicit padded world bounds.

    If Inkscape is installed, measure actual rendered text/path boxes rather
    than trusting the layout heuristic. Certifies only label-box readability
    (and visible text inside the exported viewport), not electrical behavior.
    """
    import math
    import xml.etree.ElementTree as ET
    dst=Path(destination).resolve()
    exe=shutil.which("xschem")
    if not exe:return {"status":"NOT_RUN","reason":"Xschem is not installed"}
    content=(dst/"schematic.sch").read_text(encoding="utf-8")
    points=[]
    for m in re.finditer(r"(?m)^(?:C \{[^}]+\}|T \{[^}]+\}) (-?\d+) (-?\d+)",content):
        points.append(tuple(map(int,m.groups())))
    for m in re.finditer(r"(?m)^N (-?\d+) (-?\d+) (-?\d+) (-?\d+)",content):
        a,b,c,d=map(int,m.groups());points.extend(((a,b),(c,d)))
    if not points:return {"status":"FAILED","reason":"No native geometry for padded print"}
    x=min(a for a,b in points)-160;y=min(b for a,b in points)-120
    r=max(a for a,b in points)+160;b=max(b for a,b in points)+120
    # Fit aspect ratio exactly enough to avoid clipping the left input labels
    # as seen with old 1000x700 default SVG export.
    spanx,spany=r-x,b-y
    scale=min(1.4,3200/max(spanx,spany))
    width=max(400,math.ceil(spanx*scale));height=max(400,math.ceil(spany*scale))
    svg=dst/"presentation.svg"
    if svg.exists():raise ValueError("Refusing to reuse presentation SVG")
    command=f"xschem print svg presentation.svg {width} {height} {x} {y} {r} {b}"
    proc=subprocess.run([exe,"-x","-q","--tcl","set text_svg 1","--command",command,"schematic.sch"],
                        cwd=dst,check=False,capture_output=True,text=True,timeout=40)
    (dst/"presentation_render.log").write_text(proc.stdout+"\n"+proc.stderr,encoding="utf-8")
    if proc.returncode or not svg.is_file():
        return {"status":"FAILED","reason":"Native Xschem SVG export failed","exit_code":proc.returncode}
    root=ET.parse(svg);objects={};text_ids={}
    if root.getroot().get("width")!=str(width) or root.getroot().get("height")!=str(height):
        return {"status":"REVIEW","reason":"Native SVG viewport does not match requested padded print"}
    for i,e in enumerate(root.getroot().iter()):
        tag=e.tag.rsplit("}",1)[-1]
        if tag=="text" or (tag in ("path","rect","circle","line","polygon","polyline") and e.get("class") in ("l1","l4","l5")):
            key=f"cmos_review_{i}";e.set("id",key)
            objects[key]=(tag,e.get("class"),"".join(e.itertext()).strip() if tag=="text" else "")
            if tag=="text":text_ids.setdefault(objects[key][2],[]).append(key)
    missing=[n for n in names if len(text_ids.get(n,[]))!=1]
    if missing:return {"status":"REVIEW","reason":"Native SVG name inventory mismatch","missing_or_ambiguous":missing}
    inkscape=shutil.which("inkscape")
    if not inkscape:return {"status":"NAMES_RENDERED_BOXES_NOT_RUN","native_svg":"presentation.svg","name_count":len(names)}
    q=dst/"_presentation_bbox_query.svg"
    if q.exists():raise ValueError("Refusing to reuse SVG bbox query")
    root.write(q,encoding="utf-8",xml_declaration=True)
    try:
        result=subprocess.run([inkscape,"--query-all",q.name],cwd=dst,check=False,capture_output=True,text=True,timeout=40)
        if result.returncode:return {"status":"REVIEW","reason":"Inkscape bbox query failed","native_svg":"presentation.svg"}
        boxes={}
        for line in result.stdout.splitlines():
            tok=line.split(",")
            if len(tok)==5 and tok[0] in objects:
                a,b,w,h=map(float,tok[1:])
                if not all(math.isfinite(v) for v in (a,b,w,h)):raise ValueError("Nonfinite rendered bbox")
                boxes[tok[0]]=(a,b,a+w,b+h)
        def overlap(a,b):
            # Positive-area intersection; a touching boundary is not overlap.
            return min(a[2],b[2])-max(a[0],b[0])>.1 and min(a[3],b[3])-max(a[1],b[1])>.1
        wanted={text_ids[n][0] for n in names}
        missing_boxes=[objects[k][2] for k in wanted if k not in boxes]
        missing_objects=[k for k in objects if k not in boxes]
        overlaps=[]
        for k in sorted(wanted):
            if k not in boxes:continue
            a=boxes[k]
            for other,b in boxes.items():
                if other==k or (other in wanted and other<k):continue
                if overlap(a,b):
                    tag,layer,label=objects[other]
                    overlaps.append({"name":objects[k][2],"other":label if tag=="text" else tag+":"+str(layer)})
        clipped=[objects[k][2] for k,a in boxes.items() if objects[k][0]=="text" and
                 (a[0]<-.1 or a[1]<-.1 or a[2]>width+.1 or a[3]>height+.1)]
        text_pairs=[]
        text_keys=[k for k in boxes if objects[k][0]=="text"]
        for i,k in enumerate(text_keys):
            for other in text_keys[i+1:]:
                if overlap(boxes[k],boxes[other]):
                    text_pairs.append([objects[k][2],objects[other][2]])
        bad=bool(missing_boxes or missing_objects or overlaps or clipped or text_pairs)
        return {"status":"REVIEW" if bad else "RENDERED_NAME_BOXES_CLEAR",
            "scope":"ACTUAL_XSCHEM_SVG_AND_INKSCAPE_TEXT_WIRE_DEVICE_BOXES_ONLY",
            "native_svg":"presentation.svg","name_count":len(wanted),"missing_boxes":missing_boxes,
            "name_overlaps":overlaps,"all_text_overlaps":text_pairs,"clipped_text":clipped,
            "queried_object_count":len(boxes),"missing_rendered_objects":missing_objects,"viewport":[width,height],
            "world_area":[x,y,r,b],"electrical_signoff":"NOT_RUN"}
    finally:q.unlink(missing_ok=True)
