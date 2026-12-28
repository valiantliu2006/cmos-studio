"""Verified logical schematic geometry for explicit stage and terminal netlists.

The canvas uses a rectangular 10px grid, not a process grid. Exact labels
join disconnected schematic islands; they never imply physical metal.
Stage ordering, coordinates and net segments are independent of W/L/value.
"""
from __future__ import annotations

from collections import defaultdict
from html import escape
from math import ceil
from pathlib import Path
from xml.etree import ElementTree as ET
import json

from .layout_planner import validate as validate_spec, _classify
from .stage_planner import stage_plan
from .stage_diagnostics import diagnose
from .schematic import Drawing, Device, Pin, STEP, label_extent, placement, route, validate as validate_wires, _components

RAIL = {"power", "ground"}


def validate(stage_spec):
    ds, ports = validate_spec(stage_spec)
    if not ds:
        raise ValueError("Empty circuit")
    for cat, values in ports.items():
        if len(set(values)) != len(values):
            raise ValueError(f"Duplicate {cat} port")
    if set(ports["power"]) & set(ports["ground"]):
        raise ValueError("A net is declared both power and ground")
    nets = {n for d in ds for n in d["pins"].values()}
    if set().union(*map(set, ports.values())) - nets:
        raise ValueError("Port absent from netlist")
    for d in ds:
        if d["kind"] in {"r", "c", "l", "v", "i", "diode"} and set(d["pins"]) != {"a", "b"}:
            raise ValueError(f"{d['name']}: expected exact a/b roles")
        if d["kind"] == "diode":
            raise ValueError(f"{d['name']}: diode symbol not implemented; no omission allowed")
    stages=stage_spec.get("stages")
    if not isinstance(stages,list) or not stages:
        raise ValueError("stages must be a nonempty list")
    for b in stages:
        if not isinstance(b,dict) or not isinstance(b.get("id"),str) or not b["id"].strip():
            raise ValueError("stage requires a nonempty string id")
        for field in ("devices","inputs","outputs"):
            value=b.get(field,[])
            if not isinstance(value,list) or not all(isinstance(x,str) and x and x==x.strip() for x in value):
                raise ValueError(f"stage {b['id']} requires string list {field}")
            if len(set(value))!=len(value):
                raise ValueError(f"stage {b['id']} has duplicate {field}")
        if not b.get("devices"):
            raise ValueError(f"stage {b['id']} contains no devices")
    graph = stage_plan(stage_spec)
    blocks = {str(b["id"]): b for b in stage_spec["stages"]}
    owner = {name: sid for sid, b in blocks.items() for name in b["devices"]}
    incidence = defaultdict(set)
    for d in ds:
        for n in d["pins"].values():
            incidence[n].add(owner[d["name"]])
    for n, stages in incidence.items():
        if len(stages) < 2 or _classify(n, ports) in RAIL:
            continue
        for sid in stages:
            b = blocks[sid]
            if n not in b.get("inputs", []) + b.get("outputs", []):
                raise ValueError(f"{sid}: undeclared cross-stage net {n}")
    return ds, ports, blocks, owner, graph


class StageDrawing(Drawing):
    """Extend original proven grid drawing with hierarchical and boundary ports."""
    def text(self, x, y, s, anchor="start", cls="sym-t", target=None):
        if s and not (cls == "sym-t" and s in {"NMOS", "PMOS"}):
            super().text(x, y, s, anchor, cls, target)

    def device(self, d, gx, gy):
        if d.kind != "subckt":
            return super().device(d, gx, gy)
        x, y = gx * STEP, gy * STEP
        block = self.blocks[self.owner[d.name]]
        left=[]; right=[]; top=[]; bottom=[]
        for role,n in d.ports.items():
            cat=_classify(n,self.ports)
            if cat=="power": top.append(role)
            elif cat=="ground": bottom.append(role)
            elif n in block.get("inputs",[]): left.append(role)
            else: right.append(role)
        half = max(2,len(left),len(right))
        height=10*(half+1)
        wid=max(3,2*max(len(top),len(bottom)))
        self.block(x - wid*STEP, y-height, x+wid*STEP,y+height)
        self.symbols.append(f'<g data-device="{escape(d.name, quote=True)}" data-kind="subckt">')
        self.symbols.append(f'<rect class="sym" x="{x-wid*STEP}" y="{y-height}" width="{2*wid*STEP}" height="{2*height}"/>')
        self.text(x,y,d.name,"middle")
        for roles,sign in ((left,-1),(right,1)):
            for i,role in enumerate(roles):
                off=2*i-(len(roles)-1)
                px=gx+sign*(wid+1)
                self.pin(d,role,px,gy+off,"left" if sign<0 else "right")
                self.line(x+sign*wid*STEP,y+off*STEP,px*STEP,y+off*STEP)
        for roles,sign in ((top,-1),(bottom,1)):
            for i,role in enumerate(roles):
                off=4*i-2*(len(roles)-1)
                py=gy+sign*(half+2)
                self.pin(d,role,gx+off,py,"top" if sign<0 else "bottom")
                self.line(x+off*STEP,y+sign*height,x+off*STEP,py*STEP)
        self.symbols.append("</g>")


def _intrastage_slots(devs, ports, columns):
    """Extract unambiguous series current paths before generic packing.
    
    A transistor channel or resistor is an edge, not its insulated gate.
    Branching paths stay separate; no invented source/drain swaps or
    arbitrary chain through a gate. Stack from supply toward ground.
    """
    top=defaultdict(list); bottom=defaultdict(list)
    for d in devs:
        pair={"nmos":("d","s"),"pmos":("s","d"),"R":("a","b")}.get(d.kind)
        if pair is None:
            continue
        a,b=(d.ports[r] for r in pair)
        top[a].append(d.name);bottom[b].append(d.name)
    nxt={};prior={}
    for n in set(top)&set(bottom):
        if _classify(n,ports) in RAIL:
            continue
        if len(top[n])==len(bottom[n])==1 and top[n][0]!=bottom[n][0]:
            a,b=bottom[n][0],top[n][0]
            if a not in nxt and b not in prior:
                nxt[a]=b;prior[b]=a
    dmap={d.name:d for d in devs}
    chains=[];claimed=set()
    for a in sorted(set(nxt)-set(prior)):
        line=[a]
        while line[-1] in nxt and nxt[line[-1]] not in line:
            line.append(nxt[line[-1]])
        if len(line)>1:
            chains.append(line);claimed.update(line)
    if not chains:
        return placement(devs,columns)
    # Bias/divider stacks stay on the left, transistor stacks next.
    chains.sort(key=lambda row:(not all(dmap[n].kind=="R" for n in row),row))
    result=[]
    for col,row in enumerate(chains):
        result.extend((dmap[n],col,i) for i,n in enumerate(row))
    remaining=[d for d in devs if d.name not in claimed]
    for d,col,row in placement(remaining,columns):
        result.append((d,col+len(chains),row))
    return result


def _plan_slots(ds, ports, blocks, owner, graph, optimize):
    # SCCs remain feedback metadata; each member gets a separate x interval.
    rank = {sid: i for i, sid in enumerate(blocks)}
    order = [sid for group in graph["columns"] for sid in sorted(group, key=rank.get)]
    by_stage = defaultdict(list)
    for d in ds:
        k = d["kind"] if d["kind"] in {"nmos", "pmos", "subckt"} else d["kind"].upper()
        by_stage[owner[d["name"]]].append(Device(d["name"], k, "", dict(d["pins"]), d))
    # A conservative tile accommodates the longest net name and instance name.
    extent = max([80] + [label_extent(n) for d in ds for n in [d["name"], *d["pins"].values()]] + [label_extent(sid) for sid in blocks])
    maxpins = max(len(d["pins"]) for d in ds)
    dx = max(18, ceil((2*extent + 100)/STEP), 4*maxpins+4 if any(d["kind"]=="subckt" for d in ds) else 0)
    dy = max(22, 4*ceil(maxpins/2)+18)
    lx = ceil((extent+60)/STEP)
    left = lx + 12
    starts, rows, slots = {}, {}, {}
    for sid in order:
        starts[sid] = left
        items = _intrastage_slots(by_stage[sid],ports,2 if len(by_stage[sid]) < 8 else 3)
        ww = (max(c for _,c,_ in items)+1)*dx
        rows[sid] = max(r for _,_,r in items)+1
        for dev, c, r in items:
            slots[dev.name] = (dev, left+c*dx+lx, 20+r*dy)
        left += ww + 6
    # Independent bounded y movement. Device envelopes are separated, so a
    # ±3 grid step move cannot overlap a neighboring tile; no X drift.
    base = {n: y for n, (_,_,y) in slots.items()}
    signal_nets = defaultdict(list)
    for dev, x, y in slots.values():
        for n in set(dev.ports.values()):
            if _classify(n, ports) not in RAIL:
                signal_nets[n].append(dev.name)
    def cost(name, y):
        dev, x, _ = slots[name]
        # Per-net median height, with a small motion penalty.
        return sum(abs(y-slots[p][2]) for n in set(dev.ports.values())
                   if n in signal_nets for p in signal_nets[n] if p != name) + 0.25*abs(y-base[name])
    initial_cost = sum(cost(n, y) for n,y in base.items())
    for _ in range(4 if optimize else 0):
        for name in sorted(slots):
            dev,x,y=slots[name]
            # Keep upper/lower MOS order and row envelopes; strict improving tie.
            ny=min(range(base[name]-3,base[name]+4),key=lambda t:(cost(name,t),abs(t-y),t))
            slots[name]=(dev,x,ny)
    final_cost=sum(cost(n,y) for n,(_,_,y) in slots.items())
    height=max(42, 23 + max(rows.values())*dy, 18+8*max(map(len,ports.values())))
    width=max(left+lx+4, 20+max(len(ports["power"]),len(ports["ground"]))*dx)
    return slots, order, starts, dx, dy, width, height, initial_cost,final_cost


def audit_labels(svg):
    """Conservative visible text overlap check (not font-metric/signoff)."""
    root=ET.fromstring(svg)
    ns="{http://www.w3.org/2000/svg}"
    labels=[]
    for t in root.iter(ns+"text"):
        s=t.text or ""
        x,y=float(t.get("x")),float(t.get("y"))
        width=label_extent(s)
        a=t.get("text-anchor")
        left=x-(width if a=="end" else width/2 if a=="middle" else 0)
        labels.append((left,left+width,y-13,y+3,s))
    active=[]
    for box in sorted(labels):
        active=[a for a in active if a[1]>box[0]]
        for a in active:
            if a[2]<box[3] and box[2]<a[3]:
                raise ValueError(f"Conservative label collision: {a[4]} / {box[4]}")
        active.append(box)
    return len(labels)


def plan(spec, optimize=True):
    ds, ports, blocks, owner, graph = validate(spec)
    slots, order, starts, dx, dy, width, height, initial_cost,final_cost = _plan_slots(ds,ports,blocks,owner,graph,optimize)
    drawing = StageDrawing(width,height,())
    drawing.blocks,drawing.owner,drawing.ports=blocks,owner,ports
    for name in sorted(slots):
        dev,x,y=slots[name]; drawing.device(dev,x,y)
    actual = {(p.device,p.role):p.net for p in drawing.pins}
    expected = {(d["name"],role):n for d in ds for role,n in d["pins"].items()}
    if actual != expected or len(drawing.pins) != len(expected):
        raise ValueError("Exact source terminal map mismatch")
    source_pins=list(drawing.pins)
    # Boundary ports are actual explicitly labeled schematic terminals, never
    # aliases or newly invented circuit devices. Reserve grid keepouts for names.
    boundary=[]
    for cat, ns in ports.items():
        for i,n in enumerate(ns):
            if cat=="power":
                x,y,side=10+i*dx,3,"right"
            elif cat=="ground":
                x,y,side=10+i*dx,height-4,"right"
            elif cat=="inputs":
                x,y,side=ceil((label_extent(n)+25)/STEP),14+i*8,"left"
            else:
                x,y,side=width-ceil((label_extent(n)+25)/STEP),14+i*8,"right"
            # Distinct identity outside the source device namespace.
            dummy=Device(f"@PORT:{cat}:{i}", "port", "", {cat:n}, {})
            p=drawing.pin(dummy,cat,x,y,side)
            boundary.append((p,cat,n))
    # Reserve title rows, not routing corridors between columns.
    for sid in order:
        drawing.text(starts[sid]*STEP+20,100,sid, "start","stage-name")
    rail_nets={p.net for p in drawing.pins if _classify(p.net,ports) in RAIL}
    # Route directly onto same-net islands, not an arbitrary fixed point.
    routed=route(drawing,rail_nets,max_distance=76,max_cost=100)
    validate_wires(drawing,routed)
    groups=defaultdict(set)
    for p in drawing.pins: groups[p.net].add(p.point)
    labels=set(); islands=[]
    for n,points in sorted(groups.items()):
        for component in _components(points,routed.get(n,set())):
            terms=component & points
            if not terms:
                raise ValueError("Net island with no terminal")
            labels.add((n,min(terms)))
            islands.append({"net":n,"terminals":[list(p) for p in sorted(terms)],"label":list(min(terms))})
    # Independently measure all unique unit segments (actual geometry).
    edges=[]; wires=[]; dots=[]
    for n,segs in sorted(routed.items()):
        degrees=defaultdict(int)
        for a,b in sorted(segs):
            degrees[a]+=1;degrees[b]+=1
            edges.append({"net":n,"a":list(a),"b":list(b)})
            wires.append(f'<line class="wire" data-net="{escape(n,quote=True)}" x1="{a[0]*STEP}" y1="{a[1]*STEP}" x2="{b[0]*STEP}" y2="{b[1]*STEP}"/>')
        for (x,y),degree in sorted(degrees.items()):
            if degree>=3 or (degree>=2 and (x,y) in groups[n]):
                dots.append(f'<circle class="dot" cx="{x*STEP}" cy="{y*STEP}" r="2.8"/>')
    ends=[]
    port_points={p.point for p,_,_ in boundary}
    for p in drawing.pins:
        x,y = p.point
        attr=(f'data-device="{escape(p.device,quote=True)}" data-pin="{escape(p.role,quote=True)}"' if p.point not in port_points
              else f'data-boundary="{escape(p.role,quote=True)}"')
        ends.append(f'<g {attr} data-net="{escape(p.net,quote=True)}" data-x="{x*STEP}" data-y="{y*STEP}">')
        ends.append(f'<circle class="terminal" cx="{x*STEP}" cy="{y*STEP}" r="2.5"/>')
        if (p.net,p.point) in labels or p.point in port_points:
            ends.append(drawing.port_labels[p])
        ends.append('</g>')
    svg=(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width*STEP} {height*STEP}" width="{width*STEP}" height="{height*STEP}">'
         '<style>.sym{stroke:#273c4e;stroke-width:1.5;fill:none}.sym-t,.net-t,.stage-name{font:13px monospace;fill:#26384b}.net-t{fill:#087c90}.stage-name{font-weight:bold;fill:#345b9a}.wire{stroke:#087c90;stroke-width:1.6;fill:none}.terminal,.dot{fill:#087c90}</style>'
         '<rect width="100%" height="100%" fill="#f7fbfe"/>'+"".join(wires+drawing.symbols+dots+drawing.labels+ends)+"</svg>")
    visible_labels=audit_labels(svg)
    result={"kind":"stage_schematic", "stage_order":order,"feedback_groups":graph["feedback_groups"],
            "coordinates":{n:[x*STEP,y*STEP] for n,(_,x,y) in slots.items()},
            "source_terminals":[{"device":p.device,"role":p.role,"net":p.net,"point":list(p.point)} for p in source_pins],
            "boundary_ports":[{"role":cat,"net":n,"point":list(p.point)} for p,cat,n in boundary],
            "source_devices":ds,"net_segments":edges,"net_islands":islands,"topology_diagnostics":diagnose(ds,ports),
            "routing_memory":{"stage_order":order,"net_lanes":graph["net_lanes"],"occupied_grid":[list(p) for p in sorted({tuple(e[k]) for e in edges for k in ("a","b")})]},
            "metrics":{"devices":len(ds),"source_terminals":len(source_pins),"boundary_ports":len(boundary),
                       "wire_segments":len(edges),"wire_length_px":STEP*len(edges),
                       "wired_source_terminals":sum(any(p.point in e for e in routed.get(p.net,())) for p in source_pins),
                       "logical_islands":len(islands),"visible_labels":visible_labels,"initial_alignment_cost":initial_cost,"final_alignment_cost":final_cost},
            "verification":{"source_terminal_map":"EXACT","grid_wires":"VALIDATED","cross_net_wire_intersections":0,"conservative_text_overlap":0,
                            "physical_layout":"NOT_GENERATED","drc":"NOT_RUN","lvs":"NOT_RUN","pex":"NOT_RUN"}}
    return result,svg


def report_html(result, svg, baseline, baseline_svg, view_links=""):
    """Standalone inspection of the actual same-engine outputs."""
    metrics = "".join(
        f"<tr><td>{escape(k)}</td><td>{baseline['metrics'][k]}</td><td>{v}</td></tr>"
        for k,v in result["metrics"].items())
    findings="".join(f"<li>{escape(f['severity'])}: {escape(f['code'])} {escape(str(f['device'] or ''))} {escape(str(f['net'] or ''))}</li>"
                     for f in result["topology_diagnostics"]["findings"])
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>CMOS Studio | 逐级几何检查</title><style>
body{font:15px system-ui;margin:18px;background:#0d192a;color:#edf5ff}main{max-width:1440px;margin:auto}header,p{max-width:950px}
button{font:inherit;background:#233e5c;color:inherit;border:1px solid #65819b;padding:7px 12px;border-radius:6px;cursor:pointer}
button[aria-pressed=true]{background:#126b69}#canvas{overflow:auto;background:#f7fbfe;border-radius:8px;max-height:72vh}
#canvas svg{display:block;width:auto;height:auto}table{border-collapse:collapse;margin:10px 0}td,th{border:1px solid #49627b;padding:5px 14px;text-align:left}
small{color:#b4cde5}</style><main><header><h1>逐级布局 · 实际 Python 求解结果</h1>
<p>仅原理图几何；同名标签连接逻辑网络，未生成物理金属，DRC / LVS / PEX 均未执行。</p></header>
<div style="display:flex;gap:8px;flex-wrap:wrap"><button id="opt" aria-pressed="true">优化后</button><button id="base" aria-pressed="false">优化前</button>
<button id="smaller">− 缩小</button><button id="larger">+ 放大</button><button id="fit">适应窗口</button></div>
<div id="canvas">"""+svg+"""</div><template id="before">"""+baseline_svg+"""</template><template id="after">"""+svg+"""</template>
"""+view_links+"""<h2>实际指标对照</h2><table><thead><tr><th>指标</th><th>优化前</th><th>优化后</th></tr></thead><tbody>"""+metrics+"""</tbody></table>
<h2>启发式电气诊断</h2><ul>"""+(findings or "<li>未发现本检查范围内的提示项（不等于电气签核）</li>")+"""</ul><small>精确端口映射及线路网格检查；不能替代真实 PDK 版图规则。</small></main>
<script>const canvas=document.querySelector('#canvas');let zoom=1;function change(name){canvas.replaceChildren(document.getElementById(name).content.cloneNode(true));zoom=1;resize();document.getElementById('base').setAttribute('aria-pressed',name==='before');document.getElementById('opt').setAttribute('aria-pressed',name==='after')}function resize(){const s=canvas.querySelector('svg');s.style.width=(Number(s.getAttribute('width'))*zoom)+'px'}document.getElementById('base').onclick=()=>change('before');document.getElementById('opt').onclick=()=>change('after');document.getElementById('smaller').onclick=()=>{zoom=Math.max(.1,zoom/1.25);resize()};document.getElementById('larger').onclick=()=>{zoom=Math.min(4,zoom*1.25);resize()};document.getElementById('fit').onclick=()=>{zoom=canvas.clientWidth/Number(canvas.querySelector('svg').getAttribute('width'));resize()};</script></html>"""


def export(spec,destination):
    baseline,baseline_svg=plan(spec,False)
    candidate,candidate_svg=plan(spec)
    # Hard topology/geometry requirements already passed. Choose actual
    # route quality lexicographically, not the alignment surrogate alone.
    def key(r):
        m=r["metrics"]
        return (m["logical_islands"], -m["wired_source_terminals"], m["wire_length_px"], m["final_alignment_cost"])
    selected = key(candidate) <= key(baseline)
    result,svg=(candidate,candidate_svg) if selected else (baseline,baseline_svg)
    result=dict(result,optimization={"candidate_selected":selected,
               "selection_order":["logical_islands","-wired_source_terminals","wire_length_px","final_alignment_cost"],
               "candidate_metrics":candidate["metrics"]})

    p=Path(destination).resolve()
    p.mkdir(parents=True,exist_ok=True)
    (p/"schematic.svg").write_text(svg,encoding="utf-8")
    (p/"baseline.svg").write_text(baseline_svg,encoding="utf-8")
    view_links=""
    if "display_groups" in spec:
        from .stage_views import cuts
        listed=[]
        for i,(name,cut) in enumerate(cuts(spec,spec["display_groups"]).items()):
            view,vsvg=plan(cut)
            filename=f"sheet_{i:03}.svg"
            (p/filename).write_text(vsvg,encoding="utf-8")
            (p/f"sheet_{i:03}.json").write_text(json.dumps(view,indent=2,ensure_ascii=False),encoding="utf-8")
            listed.append({"name":name,"svg":filename,"plan":f"sheet_{i:03}.json"})
        result["views"]=listed
        view_links="<h2>分组原理图（同一网名）</h2>"+"".join(
            f'<p><a style="color:#b6e2f7" href="{v["svg"]}">{escape(str(v["name"]))}</a></p>' for v in listed)
    (p/"review.html").write_text(report_html(result,svg,baseline,baseline_svg,view_links),encoding="utf-8")
    result["baseline_metrics"]=baseline["metrics"]
    (p/"layout_plan.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
    return {"svg":str(p/"schematic.svg"),"plan":str(p/"layout_plan.json"),"review":str(p/"review.html"),"verification":result["verification"],"metrics":result["metrics"]}


if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("spec",type=Path)
    cli.add_argument("--out",type=Path,required=True)
    args=cli.parse_args()
    print(json.dumps(export(json.loads(args.spec.read_text(encoding="utf-8")),args.out),ensure_ascii=False,indent=2))
